"""Bounded QQ voice decoding, local recognition, and output WAV packaging.

Audio stays in memory; no microphone, playback, desktop Session, or model turn.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import re
import wave

import httpx
import numpy as np

MAX_AUDIO_BYTES = 6 * 1024 * 1024
MAX_AUDIO_SECONDS = 60
MAX_SPEECH_CHARS = 300
RECORD_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,159}\Z')


def record_id(value):
    if not isinstance(value, str) or not RECORD_ID.fullmatch(value) or '..' in value:
        raise ValueError('QQ 语音文件标识无效')
    return value


def decode_wave(data):
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_AUDIO_BYTES:
        raise ValueError('语音为空或超过 6 MB')
    try:
        with wave.open(io.BytesIO(data), 'rb') as source:
            rate, channels, width, frames = source.getframerate(), source.getnchannels(), source.getsampwidth(), source.getnframes()
            if (source.getcomptype() != 'NONE' or not 8000 <= rate <= 48000 or channels not in (1, 2)
                    or width not in (1, 2, 3, 4) or not .2 <= frames / rate <= MAX_AUDIO_SECONDS):
                raise ValueError('仅支持 0.2～60 秒的 PCM 语音')
            raw = source.readframes(frames)
        if len(raw) != frames * channels * width:
            raise ValueError('语音文件不完整')
        if width == 1:
            audio = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128) / 128
        elif width == 3:
            parts = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
            values = parts[:, 0] | (parts[:, 1] << 8) | (parts[:, 2] << 16)
            audio = ((values ^ 0x800000) - 0x800000).astype(np.float32) / 8388608
        else:
            audio = np.frombuffer(raw, '<i2' if width == 2 else '<i4').astype(np.float32) / (2 ** (8 * width - 1))
        audio = audio.reshape(-1, channels).mean(axis=1)
        if rate != 16000:
            audio = np.interp(np.arange(round(len(audio) * 16000 / rate)) * rate / 16000,
                              np.arange(len(audio)), audio).astype(np.float32)
        if not np.isfinite(audio).all() or float(np.max(np.abs(audio))) < .001:
            raise ValueError('语音为空或没有可识别声音')
        return audio
    except (wave.Error, EOFError, OverflowError) as error:
        raise ValueError('语音不是有效的 WAV 音频') from error


def encode_wave(rate, audio):
    audio = np.asarray(audio)
    if audio.ndim != 1 or not 8000 <= rate <= 48000 or not .2 <= len(audio) / rate <= MAX_AUDIO_SECONDS:
        raise ValueError('角色语音为空或超过 60 秒')
    if not np.isfinite(audio).all():
        raise ValueError('角色语音数据无效')
    if np.issubdtype(audio.dtype, np.integer):
        audio = audio.astype(np.float32) / (2 ** (8 * audio.dtype.itemsize - 1))
    if float(np.max(np.abs(audio))) < .001:
        raise ValueError('角色语音没有有效声音')
    output = io.BytesIO()
    with wave.open(output, 'wb') as target:
        target.setnchannels(1); target.setsampwidth(2); target.setframerate(rate)
        target.writeframes((np.clip(audio, -1, 1) * 32767).astype('<i2').tobytes())
    data = output.getvalue()
    if len(data) > MAX_AUDIO_BYTES:
        raise ValueError('角色语音超过 6 MB')
    return base64.b64encode(data).decode('ascii')


def fetch_record(file, token):
    record_id(file)
    # Only the already admitted opaque QQ cache ID crosses this boundary.
    # Never pass an event-supplied URL/path/base64 source to the protocol.
    with httpx.Client(timeout=httpx.Timeout(90, connect=5), trust_env=False) as client:
        with client.stream('POST', 'http://127.0.0.1:3000/get_record',
                           headers={'Authorization': 'Bearer ' + token}, json={'file': file, 'out_format': 'wav'}) as response:
            response.raise_for_status()
            body = bytearray()
            for part in response.iter_bytes():
                body.extend(part)
                if len(body) > 8 * 1024 * 1024 + 4096:
                    raise ValueError('转换后的语音过大')
    result = json.loads(body)
    value = result.get('data') or {}
    if result.get('retcode') != 0 or not isinstance(value.get('base64'), str):
        raise ValueError('QQ 未能将本条语音转换为 WAV')
    raw = value['base64']
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError('转换后的语音过大')
    return base64.b64decode(raw, validate=True)


class QQVoice:
    def __init__(self, *, fetcher=fetch_record, recognizer=None, synthesizer=None):
        self.fetcher, self.recognizer, self.synthesizer = fetcher, recognizer, synthesizer
        self._backend = None
        self._backend_id = None

    def local_recognition_limit(self):
        if self.recognizer is not None:return ''
        from asr.registry import asr_backend_statuses
        from config import settings
        backend_id=self._backend_id or settings.ASR_BACKEND
        selected=next((row for row in asr_backend_statuses(backend_id) if row['id']==backend_id),None)
        if selected is None or selected['deployment']!='embedded':
            return '视频音轨仅使用本地识别器，当前识别器不是本地部署'
        if self._backend is None and not selected['available']:
            return f"本机的 {selected['label']} 运行环境或模型尚未就绪"
        return ''

    def _recognize(self, audio, *, local_only=False):
        if self.recognizer is not None:
            return self.recognizer(audio)
        from config import settings
        backend_id=self._backend_id or settings.ASR_BACKEND
        if local_only and (limit:=self.local_recognition_limit()):
            raise ValueError(limit)
        if self._backend is None:
            from asr.registry import create_asr_backend
            backend = create_asr_backend(backend_id)
            device = settings.QWEN3_ASR_DEVICE
            if device == 'auto':
                import torch
                device = 'cuda' if torch.cuda.is_available() else 'cpu'
            try:
                backend.load(device)
                set_language = getattr(backend, 'set_language', None)
                if callable(set_language):
                    set_language(settings.ASR_LANGUAGE)
            except BaseException:
                backend.close()
                raise
            self._backend = backend
            self._backend_id = backend_id
        # Qwen's existing shared backend serializes with the desktop recognizer.
        from asr.text_filter import is_asr_prompt_leak
        text = self._backend.transcribe(audio, 16000, context=settings.ASR_CONTEXT)
        if is_asr_prompt_leak(text or '', context=settings.ASR_CONTEXT):
            return None
        return text

    async def transcribe(self, file, config):
        data = await asyncio.to_thread(self.fetcher, record_id(file), config['onebot_token'])
        return await self.transcribe_wave(data)

    async def transcribe_wave(self, data, *, local_only=False):
        audio = await asyncio.to_thread(decode_wave, data)
        text = await asyncio.to_thread(self._recognize, audio, local_only=local_only)
        if not isinstance(text, str) or not text.strip() or len(text.strip()) > 2000:
            raise ValueError('语音没有识别出有效文字，请重发或改发文字')
        return text.strip()

    async def synthesize(self, original):
        if not isinstance(original, str) or not 1 <= len(original) <= MAX_SPEECH_CHARS:
            raise ValueError('日语回复超过 300 字，本次仅发送文字')
        if self.synthesizer is None:
            from tts.pipeline import synthesize_recording
            rate, audio = await synthesize_recording(original)
        else:
            rate, audio = await self.synthesizer(original)
        return await asyncio.to_thread(encode_wave, rate, audio)
