import asyncio
import base64
from contextlib import closing
import io
import json
import sqlite3
from unittest.mock import AsyncMock

import httpx
from PIL import Image
import pytest

from server.chat_stickers import StickerStore
from server.qq_channel import QQChatChannel, QQTurnStore, incoming, console_settings
from server.qq_media import QQMedia, image_url, visual_image, download_image
from test_qq_channel import message, PEER, BOT, console_fixture

URL = 'https://multimedia.nt.qq.com.cn/download?token=synthetic'


def png(size=(40, 30)):
    output = io.BytesIO()
    Image.new('RGB', size, 'red').save(output, 'PNG')
    return output.getvalue()


def fixture(tmp_path):
    store = QQTurnStore(tmp_path / 'qq.sqlite3')
    stickers = StickerStore(tmp_path / 'stickers')
    calls = []
    media = QQMedia(stickers, downloader=lambda url: calls.append(url) or png())
    query = AsyncMock(return_value=json.dumps({'action': None, 'say': '赤い画像です。', 'translation': '这是一张红色图片。'}))
    role = {'character_id': 'lou-codevein2'}
    channel = QQChatChannel(store, active=lambda: role, persona=lambda _role: 'Lou', reference=AsyncMock(return_value=''), query=query, media=media)
    return channel, media, query, calls, {'allowed_users': [PEER], 'receive_images': True}


@pytest.mark.parametrize('url', ['file:///secret.png', 'http://127.0.0.1/a', 'https://localhost/a',
    'https://gchat.qpic.cn.evil.test/a', 'https://u:p@gchat.qpic.cn/a', 'https://gchat.qpic.cn:8080/a',
    'https://gchat.qpic.cn@127.0.0.1/a', None])
def test_image_sources_are_qq_https_only_before_any_model_or_network(url):
    with pytest.raises(ValueError):
        incoming({**message(), 'image_url': url}, [PEER], message()['timestamp'])


def test_only_current_image_reaches_one_model_call_and_duplicate_does_not_download(tmp_path):
    channel, _, query, downloads, config = fixture(tmp_path)
    value = {**message(text=''), 'image_url': URL}
    first = asyncio.run(channel.reply(value, config))
    visual = query.call_args.kwargs['visual_context']
    assert visual['scope'] == 'user_image' and visual['frame']['mime'] == 'image/jpeg'
    assert 'image_url' not in query.call_args.args[0][-1]['content']
    assert URL not in json.dumps(query.call_args.args)
    assert downloads == [URL] and query.await_count == 1
    assert asyncio.run(channel.reply(value, config))['duplicate'] is True
    assert downloads == [URL] and query.await_count == 1
    with pytest.raises(ValueError):
        asyncio.run(channel.reply({**value, 'image_url': URL + 'changed'}, config))
    channel.store.delivery(first['id'], 'sending'); channel.store.delivery(first['id'], 'sent', '200')
    asyncio.run(channel.reply(message('101', '这是什么颜色？'), config))
    assert 'visual_context' not in query.call_args.kwargs
    history = query.call_args.args[0]
    assert 'historical image pixels' in history[1]['content']
    assert URL not in json.dumps(history) and 'dataBase64' not in json.dumps(history)
    page = channel.store.browse(BOT, PEER, 'lou-codevein2')
    assert page['turns'][1]['image_state'] == 'ready'
    assert URL.encode() not in channel.store.path.read_bytes()


def test_unauthorized_image_and_disabled_visual_never_download(tmp_path):
    channel, _, query, downloads, config = fixture(tmp_path)
    value = {**message(), 'image_url': URL}
    with pytest.raises(PermissionError):
        asyncio.run(channel.reply({**value, 'user_id': '222222222'}, config))
    query.assert_not_awaited(); assert not downloads
    result = asyncio.run(channel.reply(value, {**config, 'receive_images': False}))
    assert 'disabled' in query.call_args.kwargs['visual_context']['error']
    assert not downloads and result['reply']


def test_image_failure_is_explicit_and_does_not_invent_attachment(tmp_path):
    channel, media, query, _, config = fixture(tmp_path)
    media.downloader = lambda url: b'not an image'
    result = asyncio.run(channel.reply({**message(), 'image_url': URL}, config))
    assert 'error' in query.call_args.kwargs['visual_context']
    assert 'frame' not in query.call_args.kwargs['visual_context']
    assert result['state'] == 'generated'
    assert channel.store.browse(BOT, PEER, 'lou-codevein2')['turns'][0]['image_state'] == 'failed'


def gif():
    output = io.BytesIO()
    Image.new('RGB', (40,40), 'blue').save(output,'GIF',save_all=True,
        append_images=[Image.new('RGB',(40,40), color) for color in ('green','red')],duration=[100,120,140])
    return output.getvalue()


def test_visual_is_scaled_and_animation_frames_have_their_original_order():
    visual = visual_image(png((2560, 1440)))
    image = Image.open(io.BytesIO(base64.b64decode(visual['frame']['dataBase64'])))
    assert image.size == (1280, 720)
    frame = visual_image(gif())
    assert frame['frame']['mime'] == 'image/jpeg' and frame['memory_frames'] == [frame['frame']]
    colors = [Image.open(io.BytesIO(base64.b64decode(p['dataBase64']))).getpixel((10,10)) for p in frame['frames']]
    assert [max(range(3),key=lambda channel: rgb[channel]) for rgb in colors] == [2,1,0]
    with pytest.raises(ValueError): visual_image(b'')
    with pytest.raises(ValueError): visual_image(b'x' * (6 * 1024 * 1024 + 1))


def test_gif_look_and_reverse_use_original_frames_and_existing_qq_delivery(tmp_path):
    from server.qq_tools import GIF_EDIT
    channel,media,query,_,config=fixture(tmp_path)
    config.update(enabled=True,send_stickers=True)
    media.downloader=lambda _:gif()
    scope=('private',BOT,PEER,'lou-codevein2')
    channel.tools.configure(scope,0,[GIF_EDIT])

    async def exchange():
        await channel.reply({**message(text=''), 'image_url':URL},config)
        assert query.await_count==1 and len(query.call_args.kwargs['visual_context']['frames'])==3
        query.side_effect=[json.dumps({'action':None,'say':'','translation':'', 'web_request':{'kind':GIF_EDIT,'value':'save reverse'}}),
                           json.dumps({'action':None,'say':'逆再生だよ。','translation':'倒着看更好笑。'})]
        result=await channel.reply(message('101','把刚才那张图倒放一下，不要保存。'),config)
        turn=channel.store.turn(result['id'])
        assert result['reply']=='倒着看更好笑。' and query.await_count==3
        data=await media.delivery(turn,config,tools=channel.tools)
        assert data.startswith('data:image/gif;base64,') and not media.stickers.snapshot()['items']
        with Image.open(io.BytesIO(base64.b64decode(data.split(',')[1]))) as animation:
            assert animation.n_frames==3 and animation.convert('RGB').getpixel((10,10))==(255,0,0)
        channel.tools.configure(scope,1,[])
        assert await media.delivery(turn,config,tools=channel.tools) is None

    asyncio.run(exchange())


def test_download_revalidates_redirect_and_bounds_bytes(monkeypatch):
    responses = []
    class Response:
        is_redirect = True
        headers = {'location': 'http://127.0.0.1/private'}
        def __enter__(self): return self
        def __exit__(self, *args): pass
    class Client:
        def __init__(self, **kwargs): assert kwargs['follow_redirects'] is False
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def stream(self, method, url): responses.append(url); return Response()
    monkeypatch.setattr('server.qq_media.httpx.Client', Client)
    with pytest.raises(ValueError): download_image(URL)
    assert responses == [URL]
    Response.is_redirect = False
    Response.raise_for_status = lambda self: None
    Response.iter_bytes = lambda self: iter([b'x' * (6 * 1024 * 1024), b'x'])
    with pytest.raises(ValueError, match='6 MB'): download_image(URL)


def test_model_selects_only_offered_sticker_and_delivery_rechecks_removal_and_policy(tmp_path):
    channel, media, query, _, config = fixture(tmp_path)
    asset = media.stickers.import_image(png(), '开心', 'happy')
    query.return_value = json.dumps({'action': None, 'say': 'こんにちは', 'translation': '你好',
                                    'sticker': {'kind': 'library', 'value': asset['id']}})
    config = {**config, 'send_stickers': True}
    result = asyncio.run(channel.reply(message(), config))
    assert query.await_count == 1
    assert 'sticker' in query.call_args.kwargs['response_schema']['required']
    with closing(channel.store.connect()) as db:
        turn = dict(db.execute('SELECT * FROM qq_turns WHERE id=?', (result['id'],)).fetchone())
    assert turn['sticker_id'] == asset['id']
    assert asyncio.run(media.delivery(turn, config)).startswith('data:image/png;base64,')
    assert asyncio.run(media.delivery(turn, {**config, 'send_stickers': False})) is None
    media.stickers.update(asset['id'], favorite=False)
    assert asyncio.run(media.delivery(turn, config)) is None
    catalog = {'enabled': True, 'online': False, 'items': []}
    assert asyncio.run(media.resolve({'kind': 'library', 'value': asset['id']}, catalog))[2]
    assert asyncio.run(media.resolve({'kind': 'search', 'value': 'cat'}, catalog))[2]


def test_unavailable_or_invalid_sticker_keeps_text_and_has_observable_failure(tmp_path):
    channel, media, query, _, config = fixture(tmp_path)
    media.stickers.import_image(png(), '猫')
    query.return_value = json.dumps({'action': None, 'say': 'はい', 'translation': '好呀',
                                    'sticker': {'kind': 'library', 'value': 'https://evil.test/a.png'}})
    reply = asyncio.run(channel.reply(message(), {**config, 'send_stickers': True}))
    row = channel.store.browse(BOT, PEER, 'lou-codevein2')['turns'][0]
    assert reply['reply'] == '好呀' and not row['sticker_id'] and row['media_error']


def test_search_uses_actual_bounded_result_not_model_url_and_does_not_favorite(tmp_path):
    media = QQMedia(StickerStore(tmp_path / 'stickers'), search=lambda q: [{'url': 'trusted-result', 'title': '猫', 'source_url': 'source'}],
                    sticker_download=lambda url, image: png())
    catalog = {'enabled': True, 'online': True, 'items': []}
    asset_id, kind, error = asyncio.run(media.resolve({'kind': 'search', 'value': 'happy cat'}, catalog))
    assert asset_id and kind == 'search' and not error
    assert not media.stickers.asset(asset_id)['favorite']
    assert not media.stickers.snapshot()['items']


def test_existing_sqlite_rows_survive_media_migration(tmp_path):
    path = tmp_path / 'old.sqlite3'
    store = QQTurnStore(path)
    row, _ = store.claim(message(), 'lou-codevein2')
    store.generated(row['id'], 'はい', '好'); store.delivery(row['id'], 'sending'); store.delivery(row['id'], 'sent', '200')
    with closing(store.connect()) as db, db:
        for column in ('image_key', 'image_state', 'sticker_id', 'sticker_kind', 'media_error'):
            db.execute(f'ALTER TABLE qq_turns DROP COLUMN {column}')
    restored = QQTurnStore(path)
    assert restored.claim(message(), 'lou-codevein2')[1] is False
    assert restored.counts() == {'sent': 1}


def test_media_console_uses_admin_only_and_does_not_call_models(tmp_path):
    app, store, query, active, config, file, _ = console_fixture(tmp_path)
    # The fixture channel has no live shared assets: inject the already-owned service through the route closure.
    from server.qq_channel import register_qq_routes
    from fastapi import FastAPI
    channel, media, query, _, _ = fixture(tmp_path / 'isolated')
    app = FastAPI()
    register_qq_routes(app, ready=lambda: True, active=lambda: active, persona=lambda _role: '', config_path=file, channel=channel)
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=('127.0.0.1', 2)), base_url='http://127.0.0.1') as c:
            assert (await c.get('/qq/stickers', headers={'Authorization': 'Bearer ' + config['token']})).status_code == 401
            c.headers['Authorization'] = 'Bearer ' + config['console_token']
            assert (await c.get('/qq/stickers')).status_code == 200
            assert (await c.post('/qq/stickers', json={'operation': 'search', 'query': 'cat'})).status_code == 400
            value = {'operation': 'import', 'data': base64.b64encode(png()).decode(), 'title': '<script>bad</script>', 'tags': '开心'}
            imported = (await c.post('/qq/stickers', json=value)).json()['asset']
            assert imported['favorite'] == 1
            assert (await c.post('/qq/stickers', json={'operation': 'image', 'id': imported['id']})).json()['image'].startswith('data:image/png;base64,')
            assert (await c.post('/qq/stickers', json={'operation': 'image', 'id': '../../secret'})).status_code == 400
            assert (await c.post('/qq/stickers', json={**value, 'data': 'invalid!'})).status_code == 400
            updated = (await c.post('/qq/stickers', json={'operation': 'update', 'id': imported['id'], 'favorite': False, 'title': '猫', 'tags': ''})).json()
            assert not updated['asset']['favorite']
            assert not (await c.get('/qq/stickers')).json()['items']
            settings = console_settings(config)
            saved = await c.post('/qq/settings', json={**settings, 'send_stickers': True, 'sticker_online': True})
            assert saved.status_code == 200 and saved.json()['send_stickers'] is True
            assert media.stickers.snapshot()['enabled'] is True
    asyncio.run(run())
    query.assert_not_awaited()
