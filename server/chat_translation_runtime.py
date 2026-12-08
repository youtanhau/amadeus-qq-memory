"""Render-only translated subtitles for completed GUI Chat messages.

The source text remains the clean Main Chat response.  Translations are
requested on demand by the trusted GUI and are never projected into
conversation history, session storage, TTS, or Provider context.
Completed translations persist in a separate local presentation cache shared
with Wallpaper and VN captions; each surface still owns its enablement.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import sqlite3
import time
from collections.abc import Awaitable, Callable, Mapping
from contextlib import closing
from typing import Any

from config.asset_paths import PROJECT_ROOT
from config.catalog import configuration_field
from server.assistant_language import text_matches_assistant_language

logger = logging.getLogger(__name__)
SETTING_KEY = "chat_translation_subtitles_enabled"
MAX_SOURCE_CHARS = 16_000
_CACHE_PATH = PROJECT_ROOT / "runtime" / "chat-translations.sqlite3"
# The translator is stateless and always targets Simplified Chinese. Its
# completed output belongs to the source text, independent of session/provider.
_CACHE_VERSION = "japanese:zh-CN:v1"
_inflight: dict[tuple[asyncio.AbstractEventLoop, str], asyncio.Task[str]] = {}
# Ephemeral display progress only. Only completed translations go to SQLite.
_progress: dict[tuple[asyncio.AbstractEventLoop, str], dict[str, Any]] = {}


def _env_enabled(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in configuration_field(name)["true_values"]


_enabled = _env_enabled("AMADEUS_CHAT_TRANSLATION_SUBTITLES_ENABLED", configuration_field("AMADEUS_CHAT_TRANSLATION_SUBTITLES_ENABLED")["default"])


def is_enabled() -> bool:
    return _enabled


def get_config() -> dict[str, bool]:
    return {SETTING_KEY: _enabled}


def set_config(values: Mapping[str, object]) -> list[str]:
    global _enabled
    if SETTING_KEY not in values:
        return []
    enabled = values[SETTING_KEY]
    if not isinstance(enabled, bool):
        raise ValueError(f"{SETTING_KEY} must be a boolean")
    if enabled == _enabled:
        return []
    _enabled = enabled
    return [SETTING_KEY]


def _looks_like_japanese_source(text: str) -> bool:
    # Use the existing presentation-language contract instead of guessing
    # that an all-Han line is Japanese; that avoids retranslating a Chinese
    # Observer entry while Japanese remains the primary voice language.
    return text_matches_assistant_language(text, "japanese")


def _open_cache() -> sqlite3.Connection:
    _CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(_CACHE_PATH)
    try:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS translations "
            "(source_key TEXT PRIMARY KEY, translation TEXT NOT NULL)"
        )
    except BaseException:
        connection.close()
        raise
    return connection


def _read_translation(key: str) -> str:
    from server.wallpaper_subtitle_translator import _clean_translation
    with closing(_open_cache()) as connection:
        row = connection.execute(
            "SELECT translation FROM translations WHERE source_key = ?", (key,)
        ).fetchone()
        return _clean_translation(str(row[0])) if row else ""


def _write_translation(key: str, translation: str) -> None:
    with closing(_open_cache()) as connection, connection:
        connection.execute(
            "INSERT OR REPLACE INTO translations (source_key, translation) VALUES (?, ?)",
            (key, translation),
        )


def _translation_key(text: str) -> str:
    return hashlib.sha256(f"{_CACHE_VERSION}\0{text}".encode("utf-8")).hexdigest()


def read_saved_translations(texts: set[str]) -> dict[str, str]:
    """Read existing presentation cache only; never create it or translate.

    Callers own their display/search scope. The current subtitle visibility
    switch does not change which completed translations exist on disk.
    """
    from server.wallpaper_subtitle_translator import _clean_translation
    texts = {text.strip() for text in texts if text.strip() and len(text.strip()) <= MAX_SOURCE_CHARS}
    if not texts or not _CACHE_PATH.is_file():
        return {}
    with closing(sqlite3.connect(_CACHE_PATH.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        translations = {}
        for text in texts:
            row = connection.execute(
                "SELECT translation FROM translations WHERE source_key = ?",
                (_translation_key(text),),
            ).fetchone()
            if row and row[0]:
                translation = _clean_translation(str(row[0]))
                if translation:
                    translations[text] = translation
        return translations


async def read_cached_messages(values: object) -> dict[str, Any]:
    """Restore saved display text without waiting for any model request."""
    if not _enabled:
        return {"status": "disabled", "translations": {}}
    if not isinstance(values, list) or any(not isinstance(text, str) for text in values):
        raise ValueError("subtitle cache texts must be a list of strings")
    texts = {text.strip() for text in values if text.strip()}
    if any(len(text) > MAX_SOURCE_CHARS for text in texts):
        raise ValueError(f"subtitle source exceeds {MAX_SOURCE_CHARS} characters")
    translations = await asyncio.to_thread(read_saved_translations, texts) if texts else {}
    logger.info("chat subtitle history cache hits=%d candidates=%d", len(translations), len(texts))
    return {"status": "cached", "translations": translations}


async def save_generated_translation(source: str, translation: str) -> bool:
    """Save a completed same-generation caption through the display-only cache."""
    from server.assistant_language import text_matches_assistant_language
    from server.wallpaper_subtitle_translator import _clean_translation

    source, translation = source.strip(), _clean_translation(translation)
    if (not source or len(source) > MAX_SOURCE_CHARS or len(translation) > MAX_SOURCE_CHARS
            or not _looks_like_japanese_source(source)
            or not text_matches_assistant_language(translation, "chinese")):
        return False
    try:
        await asyncio.to_thread(_write_translation, _translation_key(source), translation)
        logger.info("chat subtitle generated cache saved chars_in=%d chars_out=%d", len(source), len(translation))
        return True
    except (OSError, sqlite3.Error):
        # The Japanese answer may already be audible. A display-cache failure
        # must not turn it into another generation or repeat a Host action.
        logger.warning("Could not save generated Chinese display caption")
        return False


async def _load_or_translate(text: str, key: str, translator: Callable[[str], Awaitable[str]] | None = None,
                             on_text: Callable[[str], None] | None = None) -> str:
    from server.wallpaper_subtitle_translator import _clean_translation
    cached = await asyncio.to_thread(_read_translation, key)
    if cached:
        logger.info("chat subtitle cache hit chars_in=%d", len(text))
        return cached

    if translator is None:
        from server.wallpaper_subtitle_translator import translate_presentation_subtitle
        result = (await translate_presentation_subtitle(text, on_text=on_text) if on_text
                  else await translate_presentation_subtitle(text))
    else:
        result = await translator(text)
    translation = _clean_translation(str(result or ""))
    if translation:
        # Persist before replying so an immediate window/backend restart can
        # reuse the completed translation. Disk work stays off the audio loop.
        await asyncio.to_thread(_write_translation, key, translation)
    return translation


async def translate_completed_message(value: object) -> dict[str, Any]:
    """Translate one clean completed assistant message for GUI display only."""

    if not _enabled:
        return {"status": "disabled", "translation": ""}

    text = str(value or "").strip()
    if not text:
        return {"status": "empty", "translation": ""}
    if len(text) > MAX_SOURCE_CHARS:
        raise ValueError(f"chat translation source exceeds {MAX_SOURCE_CHARS} characters")
    if not _looks_like_japanese_source(text):
        return {"status": "not_japanese", "translation": ""}

    translation = await translate_cached_presentation(text)
    return {
        "status": "translated" if translation else "unavailable",
        "translation": translation,
    }


async def translate_cached_presentation(value: object, *, translator: Callable[[str], Awaitable[str]] | None = None) -> str:
    """Reuse Chinese presentation text, keeping each surface's translator on a miss."""
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) > MAX_SOURCE_CHARS:
        raise ValueError(f"subtitle source exceeds {MAX_SOURCE_CHARS} characters")
    key = _translation_key(text)
    identity = (asyncio.get_running_loop(), key)
    task = _translation_task(text, key, identity, translator)
    # Reconnecting windows share the same in-flight work. A disconnected caller
    # must not cancel another caller's subtitle or discard its eventual cache.
    return str(await asyncio.shield(task) or "")


def _translation_task(text, key, identity, translator=None, *, stream=False):
    task = _inflight.get(identity)
    if task is None:
        loop = identity[0]

        def publish(snapshot: str) -> None:
            # The synchronous provider SDK streams from a worker thread.
            def update():
                state = _progress.get(identity)
                if state is not None and state["status"] == "translating":
                    state["text"] = snapshot
            loop.call_soon_threadsafe(update)

        task = asyncio.create_task(_load_or_translate(text, key, translator, publish if stream else None))
        _inflight[identity] = task

        def release(done: asyncio.Task[str]) -> None:
            _inflight.pop(identity, None)
            # Observe failures even if the only caller closed its window.
            if not done.cancelled() and (error := done.exception()) is not None:
                logger.warning("chat subtitle cache request failed: %s", error)
            state = _progress.get(identity)
            if state is not None:
                translation = "" if done.cancelled() or done.exception() else done.result()
                state.update(status="translated" if translation else "unavailable",
                             text=translation, expires=time.monotonic() + 60)

        task.add_done_callback(release)
    return task


async def translate_message_progress(value: object) -> dict[str, Any]:
    """Poll one shared translation, exposing completed sentences before EOF.

    Polling does not create a model request per sentence or per poll. Failed
    jobs briefly retain their terminal status to prevent automatic retry loops.
    """
    if not _enabled:
        return {"status": "disabled", "translation": ""}
    text = str(value or "").strip()
    if not text:
        return {"status": "empty", "translation": ""}
    if len(text) > MAX_SOURCE_CHARS:
        raise ValueError(f"chat translation source exceeds {MAX_SOURCE_CHARS} characters")
    if not _looks_like_japanese_source(text):
        return {"status": "not_japanese", "translation": ""}
    cached = await asyncio.to_thread(read_saved_translations, {text})
    if text in cached:
        return {"status": "translated", "translation": cached[text]}
    now = time.monotonic()
    for identity, state in list(_progress.items()):
        if state.get("expires", float("inf")) < now:
            _progress.pop(identity, None)
    key = _translation_key(text)
    identity = (asyncio.get_running_loop(), key)
    if identity not in _progress:
        _progress[identity] = {"status": "translating", "text": ""}
        _translation_task(text, key, identity, stream=True)
    state = _progress[identity]
    translation = state["text"]
    if state["status"] == "translating":
        from server.wallpaper_subtitle_translator import _clean_translation, _looks_like_valid_translation
        ends = list(re.finditer(r"[。！？!?\n]", translation))
        translation = _clean_translation(translation[:ends[-1].end()]) if ends else ""
        if not _looks_like_valid_translation(translation):
            translation = ""
    return {"status": state["status"], "translation": translation}
