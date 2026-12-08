"""QQ attachments and reactions, using Amadeus' existing visual/sticker contracts."""
from __future__ import annotations

import asyncio
import base64
import io
import hashlib
import json
import sqlite3
import time
from collections import OrderedDict
from urllib.parse import urljoin, urlsplit

import httpx
from PIL import Image, ImageOps

from server.chat_stickers import MAX_BYTES, StickerStore, _download, short_text, web_search

MAX_INPUT_BYTES = 6 * 1024 * 1024
QQ_IMAGE_HOSTS = {'multimedia.nt.qq.com.cn', 'gchat.qpic.cn', 'c2cpicdw.qpic.cn', 'p.qpic.cn'}
CROP_FIELDS = ('left','top','right','bottom')


def image_sources(value):
    if 'image_url' in value and 'image_urls' in value:
        raise ValueError('单图和多图字段不能同时使用')
    if 'image_urls' in value:
        urls=value['image_urls']
        if not isinstance(urls,list) or not 2<=len(urls)<=3:
            raise ValueError('同一条QQ消息支持2～3张图片')
        return [image_url(url) for url in urls]
    return [image_url(value['image_url'])] if 'image_url' in value else []


def attachment_image_key(value):
    urls=image_sources(value)
    if not urls:return ''
    source=urls[0] if len(urls)==1 else json.dumps(urls,ensure_ascii=True,separators=(',',':'))
    return hashlib.sha256(source.encode()).hexdigest()


def image_url(value):
    if not isinstance(value, str) or len(value) > 8192:
        raise ValueError('QQ 图片地址无效')
    try:
        url = urlsplit(value)
        if (url.scheme != 'https' or url.hostname not in QQ_IMAGE_HOSTS or url.username
                or url.password or url.port not in (None, 443)):
            raise ValueError('只接受 QQ 图片服务器的 HTTPS 图片')
    except (ValueError, TypeError):
        raise ValueError('只接受 QQ 图片服务器的 HTTPS 图片') from None
    return value


async def onebot_attachment(action,params,token,*,max_bytes=256*1024,timeout=6,transport=None):
    if action not in ('get_msg','get_forward_msg'):
        raise ValueError('不支持的 QQ 附件读取操作')
    async with httpx.AsyncClient(timeout=timeout,trust_env=False,follow_redirects=False,transport=transport) as client:
        async with client.stream('POST','http://127.0.0.1:3000/'+action,
                                 headers={'Authorization':'Bearer '+token},json=params) as response:
            response.raise_for_status()
            raw=bytearray()
            async for chunk in response.aiter_bytes():
                raw.extend(chunk)
                if len(raw)>max_bytes:
                    raise ValueError('QQ 附件消息过大')
    payload=json.loads(raw)
    result=payload.get('data') if isinstance(payload,dict) and payload.get('retcode')==0 else None
    if not isinstance(result,dict):
        raise ValueError('QQ 未返回附件信息')
    return result


async def private_protocol_message(message_id,bot_id,user_id,token,*,transport=None):
    """Read one exact, already-admitted private message from the local QQ account."""
    result=await onebot_attachment('get_msg',{'message_id':int(message_id)},token,transport=transport)
    if result.get('message_type')!='private' or result.get('sub_type') not in (None,'friend'):
        raise ValueError('QQ 未返回原私聊消息')
    sender=result.get('sender')
    nested_id=sender.get('user_id') if isinstance(sender,dict) else None
    reported_ids=[str(uid) for uid in (result.get('user_id'),nested_id) if uid is not None]
    if (str(result.get('message_id',result.get('real_id'))) != message_id
            or not reported_ids or any(uid!=user_id for uid in reported_ids)
            or str(result.get('self_id',bot_id))!=bot_id or str(result.get('target_id',bot_id))!=bot_id):
        raise ValueError('QQ 消息不属于当前私聊')
    return result


async def quoted_image_url(source, bot_id, user_id, token, *, transport=None):
    result=await private_protocol_message(source['message_id'],bot_id,user_id,token,transport=transport)
    parts=result.get('message')
    if not isinstance(parts,list) or any(not isinstance(part,dict) or part.get('type') not in ('text','reply','image') for part in parts):
        raise ValueError('QQ 引用消息没有可选的单张图片')
    images=[part.get('data') for part in parts if part['type']=='image']
    if len(images)!=1 or not isinstance(images[0],dict):
        raise ValueError('QQ 引用消息没有可选的单张图片')
    return image_url(images[0].get('url'))


def download_image(url):
    with httpx.Client(timeout=httpx.Timeout(30, connect=10), follow_redirects=False) as client:
        for _ in range(4):
            image_url(url)
            with client.stream('GET', url) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers.get('location', ''))
                    continue
                response.raise_for_status()
                data = bytearray()
                for part in response.iter_bytes():
                    data.extend(part)
                    if len(data) > MAX_INPUT_BYTES:
                        raise ValueError('图片超过 6 MB')
                return bytes(data)
    raise ValueError('QQ 图片重定向过多')


def jpeg_frame(original, size):
    image = ImageOps.exif_transpose(original).convert('RGB')
    image.thumbnail((size, size))
    out = io.BytesIO()
    image.save(out, 'JPEG', quality=85)
    return {'mime': 'image/jpeg', 'dataBase64': base64.b64encode(out.getvalue()).decode('ascii')}


def crop_lookup_frame(jpeg, crop, region):
    """Crop the exact frame shown to the model, inside the requested area."""
    limits = {
        'left':(0,0,650,1000), 'right':(350,0,1000,1000), 'center':(200,0,800,1000),
        'upper':(0,0,1000,650), 'lower':(0,350,1000,1000),
        'upper_left':(0,0,650,650), 'upper_right':(350,0,1000,650),
        'lower_left':(0,350,650,1000), 'lower_right':(350,350,1000,1000),
    }
    if not isinstance(crop,dict) or crop.keys()!=set(CROP_FIELDS) or any(type(crop[key]) is not int for key in CROP_FIELDS):
        raise ValueError('搜图选区无效')
    x1,y1,x2,y2=(crop[key] for key in CROP_FIELDS)
    left,top,right,bottom=limits[region]
    if not (left <= x1 < x2 <= right and top <= y1 < y2 <= bottom):
        raise ValueError('选区不在指定部分')
    try:
        with Image.open(io.BytesIO(base64.b64decode(jpeg,validate=True))) as image:
            box=((x1*image.width+999)//1000,(y1*image.height+999)//1000,
                 x2*image.width//1000,y2*image.height//1000)
            if box[2]-box[0]<min(24,image.width) or box[3]-box[1]<min(24,image.height):
                raise ValueError('搜图选区太小')
            return jpeg_frame(image.crop(box),896)
    except (OSError,Image.DecompressionBombError) as error:
        raise ValueError('搜图选区无法处理') from error


def visual_image(data, *, frame_limit=6):
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_INPUT_BYTES:
        raise ValueError('图片为空或超过 6 MB')
    try:
        with Image.open(io.BytesIO(data)) as original:
            if original.format not in {'JPEG', 'PNG', 'WEBP', 'GIF'} or original.width * original.height > 24_000_000:
                raise ValueError('图片格式或尺寸不支持')
            frame = jpeg_frame(original, 1280)
            frames = []
            name = 'QQ 图片'
            if original.format == 'GIF' and original.is_animated:
                # Pillow walks GIF disposal/composition in order. Bound that work even
                # for a small compressed file with a very long or high-resolution loop.
                scan = min(160, max(1, 48_000_000 // (original.width * original.height)))
                count = 1
                for index in range(1, scan + 1):
                    try:
                        original.seek(index)
                    except EOFError:
                        break
                    count += 1
                covered = min(count, scan)
                limit = min(frame_limit, covered)
                if limit > 1:
                    sampled = [n * (covered - 1) // (limit - 1) for n in range(limit)]
                    for position in sampled:
                        original.seek(position)
                        frames.append(jpeg_frame(original, 640))
                coverage = '；仅覆盖开头' if count > scan else ''
                name = f'QQ GIF（{len(frames) or 1} 张画面，按播放顺序采样{coverage}）'
    except (OSError, Image.DecompressionBombError) as error:
        raise ValueError('图片无法解码') from error
    return {'reason': 'attachment', 'scope': 'user_image', 'attachment': {'name': name},
            'frame': frame, 'memory_frames': [frame], **({'frames': frames} if frames else {})}


class QQMedia:
    def __init__(self, stickers=None, downloader=download_image, search=web_search, sticker_download=_download):
        self.stickers = stickers or StickerStore()
        self.downloader, self.search, self.sticker_download = downloader, search, sticker_download
        self.source_images = OrderedDict()

    def recent_source_image(self, scope, actor_id, turn, visual=None, original=None, *, remember=True):
        """Keep one eligible recent image per actor in this conversation for follow-up requests."""
        now = time.monotonic()
        while self.source_images and next(iter(self.source_images.values()))['expires'] <= now:
            self.source_images.popitem(last=False)
        key = (*scope, actor_id)
        if turn.get('image_key'):
            if remember:
                self.source_images.pop(key, None)
            entry = self.source_image_entry(turn['id'], turn['message_id'], visual, original)
            if entry and remember:
                self.source_images[key] = entry
                if len(self.source_images) > 12:
                    self.source_images.popitem(last=False)
                asyncio.get_running_loop().call_later(300, self.expire_source_image, key, entry['id'])
            return entry
        entry = self.source_images.get(key)
        return entry if entry and (not turn.get('reply_to') or turn['reply_to'] == entry['message_id']) else None

    @staticmethod
    def source_image_entry(turn_id, message_id, visual, original=None):
        frame = (visual or {}).get('frame', {})
        jpeg = frame.get('dataBase64')
        if (visual or {}).get('reason') != 'attachment' or frame.get('mime') != 'image/jpeg' or not isinstance(jpeg, str):
            return None
        entry = {'id': turn_id, 'message_id': message_id, 'jpeg': jpeg, 'expires': time.monotonic() + 300}
        if isinstance(original, bytes) and len(original) <= MAX_INPUT_BYTES:
            entry['original'] = original
        return entry

    def expire_source_image(self, key, turn_id):
        if self.source_images.get(key, {}).get('id') == turn_id:
            self.source_images.pop(key)

    @staticmethod
    def source_image_visual(entry):
        return {'reason':'attachment','scope':'user_image',
                'attachment':{'name':'当前请求所指的 QQ 图片（单张画面）'},
                'frame':{'mime':'image/jpeg','dataBase64':entry['jpeg']}}

    async def quoted_portrait_visual(self, sticker_id):
        def load():
            image = self.stickers.image(sticker_id)
            visual = visual_image(base64.b64decode(image.partition(',')[2], validate=True))
            visual['attachment']['name'] = '你引用的那张插画'
            return visual

        try:
            return await asyncio.to_thread(load)
        except (OSError, ValueError, sqlite3.Error):
            return None

    async def visual(self, url, *, retain=False, processing=None):
        from server.qq_diagnostics import measure
        processing = processing if processing is not None else {}
        processing.update(image_discovered=1,image_downloaded=0,image_prepared=0)
        def read():
            with measure(processing, 'download_ms'):
                data=self.downloader(image_url(url))
            processing['image_downloaded']=1
            with measure(processing, 'decode_ms'):
                visual=visual_image(data)
            processing['image_prepared']=1
            return (visual,data) if retain else visual
        return await asyncio.to_thread(read)

    async def visual_many(self, urls, *, processing=None):
        from server.qq_diagnostics import measure
        urls=image_sources({'image_urls':urls})
        processing = processing if processing is not None else {}
        processing.update(image_discovered=len(urls),image_downloaded=0,image_prepared=0)
        def read():
            frames=[];memory_frames=[];labels=[];total=0
            for url in urls:
                with measure(processing, 'download_ms'):
                    data=self.downloader(url)
                total+=len(data);processing['image_downloaded']+=1
                if total>12*1024*1024:raise ValueError('同一条消息的图片合计超过12 MB')
                with measure(processing, 'decode_ms'):
                    visual=visual_image(data, frame_limit=3)
                    samples=visual.get('frames') or [visual['frame']]
                    frames.extend(samples)
                    memory_frames.append(visual['frame'])
                    labels.append(f"第 {len(labels)+1} 个附件：{visual['attachment']['name']}")
                processing['image_prepared']+=1
            return {'reason':'attachment','scope':'user_image',
                    'attachment':{'name':'，'.join(labels)},'frames':frames,'memory_frames':memory_frames}
        return await asyncio.to_thread(read)

    async def catalog(self, config):
        catalog = await asyncio.to_thread(self.stickers.snapshot)
        return {**catalog, 'enabled': config.get('send_stickers', False), 'online': config.get('sticker_online', False)}

    async def resolve(self, choice, catalog):
        if choice is None:
            return '', '', ''
        try:
            if (not catalog['enabled'] or not isinstance(choice, dict) or set(choice) != {'kind', 'value'}
                    or not isinstance(choice['value'], str)):
                raise ValueError('表情包选择无效')
            kind, value = choice['kind'], choice['value']
            if kind == 'library':
                if value not in {row['id'] for row in catalog['items']}:
                    raise ValueError('表情包不在本次提供的库中')
                asset = await asyncio.to_thread(self.stickers.asset, value)
                if not asset['favorite'] and not (catalog.get('_qq_learning') and catalog['_qq_learning'].allowed(value,catalog['_qq_scope'])):
                    raise ValueError('表情包已移出库')
            elif kind == 'search' and catalog['online']:
                query = short_text(value, 80)
                results = await asyncio.to_thread(self.search, query)
                first = results[0]
                data = await asyncio.to_thread(self.sticker_download, first['url'], image=True)
                asset = await asyncio.to_thread(self.stickers.import_image, data, first['title'] or query,
                                               query, first['source_url'], False)
            else:
                raise ValueError('QQ 联网找图未开启')
            return asset['id'], kind, ''
        except (ValueError, OSError, httpx.HTTPError, IndexError):
            # Reaction failure must not discard a completed conversational reply.
            return '', '', '表情包未取得，已保留文字回复'

    async def delivery(self, turn, config, *, learning=None, memes=None, tools=None):
        if not turn['sticker_id'] or not config.get('send_stickers', False):
            return None
        try:
            from server.qq_fun import turn_scope
            from server.qq_tools import CREATIVE_TOOLS
            kind, _, revision = turn['sticker_kind'].partition(':')
            if kind in CREATIVE_TOOLS:
                settings = tools.settings(turn_scope(turn)) if tools else {}
                if kind not in settings.get('enabled_tools', []) or str(settings['revision']) != revision:
                    return None
            if turn['sticker_kind']=='meme' and (not memes or not memes.delivery_allowed(turn)):return None
            asset = await asyncio.to_thread(self.stickers.asset, turn['sticker_id'])
            from server.qq_sticker_learning import scope_of
            if learning and learning.blocked(asset['id'],scope_of(turn)):return None
            if ((turn['sticker_kind'] == 'meme' and not asset['favorite'])
                    or (turn['sticker_kind'] == 'library' and not asset['favorite'] and not (learning and learning.allowed(asset['id'],scope_of(turn))))
                    or (turn['sticker_kind'] == 'search' and not config.get('sticker_online', False))):
                return None
            return await asyncio.to_thread(self.stickers.image, asset['id'])
        except (ValueError, OSError):
            return None

    async def manage(self, value):
        operation = value.get('operation')
        if operation == 'image' and set(value) == {'operation', 'id'}:
            return {'image': await asyncio.to_thread(self.stickers.image, value['id'])}
        if operation == 'import' and set(value) == {'operation', 'data', 'title', 'tags'}:
            raw = value['data']
            if not isinstance(raw, str) or len(raw) > (MAX_BYTES + 2) // 3 * 4:
                raise ValueError('表情包超过 3 MB')
            data = base64.b64decode(raw, validate=True)
            return {'asset': await asyncio.to_thread(self.stickers.import_image, data, value['title'], value['tags'])}
        if operation == 'update' and set(value) == {'operation', 'id', 'title', 'tags', 'favorite'}:
            return {'asset': await asyncio.to_thread(self.stickers.update, value['id'], title=value['title'],
                                                   tags=value['tags'], favorite=value['favorite'])}
        if operation == 'search' and set(value) == {'operation', 'query'}:
            results = await asyncio.to_thread(self.search, short_text(value['query'], 80))
            items = []
            for result in results[:3]:
                data = await asyncio.to_thread(self.sticker_download, result['url'], image=True)
                asset = await asyncio.to_thread(self.stickers.import_image, data, result['title'] or value['query'],
                                               value['query'], result['source_url'], False)
                items.append(asset)
            return {'items': items}
        raise ValueError('无效的表情包管理操作')
