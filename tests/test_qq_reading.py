"""Public reading contracts, using isolated ledgers and synthetic network/model data."""
import asyncio
from contextlib import closing
import json
import time
from unittest.mock import AsyncMock

from fastapi import HTTPException
import httpx
import pytest

from server import qq_public_reader as reader
from server.qq_reading import ReadingStore
from test_qq_channel import fixture, console_fixture, message, BOT, PEER
from test_qq_groups import setup as group_setup, event


ROLE, OTHER_ROLE = 'lou-codevein2', 'lou-red-codevein2'
VIDEO = 'https://www.bilibili.com/video/BVsynthetic'
ARTICLE = 'https://www.xiaoheihe.cn/app/bbs/link/12345'
PUBLIC_TEXT = '公开游戏活动介绍，周末有新的游戏试玩和开发者访谈。' * 8


def page(url=ARTICLE, **change):
    return {'state': 'ready', 'url': url, 'title': '公开游戏活动', 'kind': 'article',
            'text': PUBLIC_TEXT, **change}


def subscription(store, role=ROLE, **change):
    values = {'id': '', 'platform': 'heybox', 'query': '游戏活动', 'enabled': True,
              'interval_minutes': 30, 'daily_limit': 2, 'revision': 0, **change}
    return store.change(role, 'subscription', **values)['subscriptions'][-1]


def due(store, uid, now):
    with closing(store.ledger.connect()) as db, db:
        db.execute('UPDATE qq_reading_subscriptions SET next_at=? WHERE id=?', (now - 1, uid))


def reading_fixture(tmp_path):
    private, ledger, query, reference, active, config = fixture(tmp_path)
    now = time.time()
    private.clock = lambda: now
    private.web.lookup = AsyncMock(return_value={'state': 'ready', 'sources': [{'url': ARTICLE}]})
    private.reading.reader.read = AsyncMock(return_value=page())
    return private, ledger, query, reference, active, config, now


@pytest.mark.parametrize('read_pictures,broken',[(True,False),(False,False),(True,True)])
@pytest.mark.parametrize('platform',['bilibili','heybox'])
def test_scheduled_post_pictures_use_one_existing_reading_call(tmp_path,read_pictures,broken,platform):
    from io import BytesIO
    from PIL import Image
    from server.qq_reading import SUBSCRIPTION_IMAGE_LIMIT

    private, _, query, _, _, config, now = reading_fixture(tmp_path)
    store = private.reading.store
    sub = subscription(store, platform=platform, read_pictures=read_pictures)
    due(store, sub['id'], now)
    is_bili=platform=='bilibili'
    url='https://www.bilibili.com/opus/123456789' if is_bili else ARTICLE
    cdn='https://i0.hdslb.com/bfs/new_dyn/' if is_bili else 'https://imgheybox1.max-c.com/bbs/art/'
    private.web.lookup.return_value={'state':'ready','sources':[{'url':url}]}
    pictures = [{'index':i, 'url':f'{cdn}{i}.png'} for i in range(1,7)]
    private.reading.reader.read.return_value.update(url=url)
    private.reading.reader.read.return_value.update(image_count=len(pictures),_image_sources=pictures)
    file = BytesIO()
    Image.new('RGB',(12,12),'gold').save(file,'PNG')
    private.reading.image_downloader = AsyncMock(return_value=file.getvalue(),
        side_effect=ValueError('not available') if broken else None)
    assert asyncio.run(private.reading.tick(config)) == {'state':'saved'}
    query.assert_awaited_once()
    (entry,) = store.view(ROLE)['entries']
    assert entry['kind'] == 'article'
    assert private.reading.image_downloader.await_count == (SUBSCRIPTION_IMAGE_LIMIT if read_pictures else 0)
    if read_pictures:
        prepared = 0 if broken else SUBSCRIPTION_IMAGE_LIMIT
        assert entry['sources'][0]['subscription_pictures'] == {
            'prepared':prepared,'total':6,'limit':SUBSCRIPTION_IMAGE_LIMIT,'text_available':True}
    else:
        assert entry['sources'] == []
    if read_pictures and not broken:
        assert len(query.call_args.kwargs['visual_context']['frames']) == SUBSCRIPTION_IMAGE_LIMIT
        assert json.loads(query.call_args.args[0][-1]['content'])['image_indices'] == [1,2,3,4]
    else:
        assert 'visual_context' not in query.call_args.kwargs


@pytest.mark.parametrize('available',[True,False])
def test_gallery_without_body_requires_accessible_pictures_for_a_model_call(tmp_path,available):
    from io import BytesIO
    from PIL import Image
    from server.qq_heybox_render import extract_rendered_post

    private, _, query, _, _, config, now = reading_fixture(tmp_path)
    store = private.reading.store
    sub = subscription(store, read_pictures=True)
    due(store, sub['id'], now)
    html = ('<div class="hb-bbs-image-text"><div class="section-title__content">插画图集</div>'
        '<div class="image-text__content"></div><div class="header-image__item-image">'
        '<img src="https://imgheybox1.max-c.com/bbs/art/1.png"></div></div>')
    gallery = extract_rendered_post(html, ARTICLE)
    assert gallery['image_only']
    private.reading.reader.read.return_value.update(gallery)
    png = BytesIO()
    Image.new('RGB',(12,12),'gold').save(png,'PNG')
    private.reading.image_downloader = AsyncMock(return_value=png.getvalue(),
        side_effect=None if available else ValueError('image unavailable'))
    assert asyncio.run(private.reading.tick(config)) == {'state':'saved' if available else 'unavailable'}
    assert query.await_count == int(available)
    private.reading.image_downloader.assert_awaited_once()
    (entry,) = store.view(ROLE)['entries']
    assert entry['sources'][0]['subscription_pictures']['text_available'] is False


@pytest.mark.parametrize('read_pictures',[True,False])
def test_scheduled_reading_skips_a_gallery_without_pictures_and_reads_next_article(tmp_path,read_pictures):
    private,_,query,_,_,config,now=reading_fixture(tmp_path)
    reading=private.reading
    sub=subscription(reading.store,read_pictures=read_pictures)
    due(reading.store,sub['id'],now)
    article=ARTICLE+'2'
    private.web.lookup.return_value={'state':'ready','sources':[{'url':ARTICLE},{'url':article}]}
    reading.reader.read.side_effect=[page(ARTICLE,image_only=True,image_count=1,text='本帖有1张图片。',
         _image_sources=[{'index':1,'url':'https://imgheybox1.max-c.com/bbs/art/1.png'}]),page(article)]
    reading.image_downloader=AsyncMock(side_effect=ValueError('image unavailable'))
    assert asyncio.run(reading.tick(config))=={'state':'saved'}
    (entry,)=reading.store.view(ROLE)['entries']
    assert entry['url']==article
    assert reading.image_downloader.await_count==int(read_pictures)
    query.assert_awaited_once()


def test_scheduled_picture_change_during_fetch_cancels_before_model(tmp_path):
    private, _, query, _, _, config, now = reading_fixture(tmp_path)
    store = private.reading.store
    sub = subscription(store, read_pictures=True)
    due(store, sub['id'], now)
    private.reading.reader.read.return_value.update(image_count=1,_image_sources=[{
        'index':1,'url':'https://imgheybox1.max-c.com/bbs/art/1.png'}])

    async def revoke(*args,**kwargs):
        subscription(store,id=sub['id'],revision=sub['revision'],read_pictures=False)
        raise ValueError('picture stopped')

    private.reading.image_downloader = AsyncMock(side_effect=revoke)
    assert asyncio.run(private.reading.tick(config)) == {'state':'cancelled'}
    query.assert_not_awaited()
    assert not store.view(ROLE)['subscriptions'][0]['read_pictures']


def test_picture_switch_is_saved_per_supported_subscription(tmp_path):
    private, _, _, _, _, _, _ = reading_fixture(tmp_path)
    store = private.reading.store
    initial = subscription(store, platform='all', read_pictures=True)
    saved = subscription(store, id=initial['id'], revision=initial['revision'], platform='all', enabled=False)
    assert saved['read_pictures']
    changed = subscription(store,id=saved['id'],revision=saved['revision'],platform='bilibili')
    assert changed['read_pictures']
    with pytest.raises(ValueError):
        subscription(store, platform='rss', feed_url='https://example.com/feed.xml',read_pictures=True)
    feed = subscription(store,id=changed['id'],revision=changed['revision'],platform='rss',feed_url='https://example.com/feed.xml')
    assert not feed['read_pictures']


@pytest.mark.parametrize('url', [
    'https://www.bilibili.com/video/BVtest', 'https://bilibili.com/', 'https://b23.tv/test',
    'https://xiaoheihe.cn/app/bbs/link/1', 'https://www.xiaoheihe.com/a',
    'https://api.xiaoheihe.cn/a',
])
def test_supported_public_platform_links(url):
    assert reader.page_url(url + '#fragment') == url


@pytest.mark.parametrize('url', [
    'http://www.bilibili.com/a', 'https://www.bilibili.com.evil.invalid/a',
    'https://evil.invalid/?next=https://www.bilibili.com', 'https://127.0.0.1/',
    'https://[::1]/', 'https://user:secret@www.bilibili.com/a',
    'https://www.bilibili.com:444/a', 'https://www.bilibili.com\\@evil.invalid/a',
    'https://www.bilibili.com/\nadmin', 'file:///C:/private.txt',
])
def test_untrusted_link_destinations_are_rejected(url):
    with pytest.raises(ValueError): reader.page_url(url)


def test_only_one_explicit_current_link_is_selected():
    assert reader.requested_link('/阅读 ' + ARTICLE) == ARTICLE
    assert reader.requested_link('看看这个：' + VIDEO + '。') == VIDEO
    assert reader.requested_link('/read https://127.0.0.1') == ''
    assert reader.requested_link('普通聊天') is None
    assert reader.requested_link(ARTICLE + ' ' + VIDEO) is None


def test_video_tracking_parameters_do_not_create_new_reading_identity():
    assert reader.page_url(VIDEO + '?spm_id_from=333.999&vd_source=tracking#player') == VIDEO
    assert reader.page_url(VIDEO + '?p=2&spm_id_from=333.999') == VIDEO + '?p=2'
    alias = VIDEO.replace('www.', '') + '/?p=0001&spm_id_from=share'
    assert reader.public_fetch_target(alias) == VIDEO
    assert reader.public_fetch_target(VIDEO + '/?p=0002') == VIDEO + '?p=2'


def test_video_evidence_is_only_metadata_and_receipt_says_so():
    html = '<title>旧标题</title><div>视频弹幕和评论不属于已观看内容</div><script>window.__INITIAL_STATE__=' + json.dumps({
        'videoData': {'title': '测试视频', 'desc': '公开简介', 'owner': {'name': '测试作者'}}
    }) + ';</script>'
    result = reader.extract_page(html, VIDEO)
    assert result == {'title': '测试视频', 'kind': 'metadata', 'text': '公开简介\n作者：测试作者',
                      'author': '测试作者'}
    receipt = reader.reading_receipt(page(VIDEO, **result))
    assert '未观看视频或读取字幕' in receipt and VIDEO in receipt


@pytest.mark.parametrize('shell',[False,True])
def test_video_without_description_reaches_the_frame_reader_only_with_a_confirmed_title(tmp_path,shell):
    private,*_ = fixture(tmp_path)
    reading=private.reading
    html = '<title>B站页面</title>' if shell else '<script>window.__INITIAL_STATE__=' + json.dumps({
        'videoData': {'title': '没有简介的公开视频'}}) + ';</script>'
    reading.reader=reader.PublicReader(fetch=AsyncMock(return_value=(html,VIDEO)))
    reading.videos.configure(ROLE,0,mode='frames',frames=6,max_seconds=600,automatic=True)
    reading.video.read=AsyncMock(return_value={'state':'unavailable','video_error':'暂未取得画面'})
    result=asyncio.run(reading.read(VIDEO,ROLE))
    if shell:
        assert result['state']=='unavailable'
        reading.video.read.assert_not_awaited()
    else:
        assert (result['state'],result['kind'],result['title'],result['text'])==('ready','metadata','没有简介的公开视频','')
        assert '（视频标题；未观看视频或读取字幕）' in reader.reading_receipt(result)
        reading.video.read.assert_awaited_once_with(VIDEO,ROLE)


def test_article_structured_text_not_scripts_is_used():
    html = '<title>游戏公开活动</title><script type="application/ld+json">' + json.dumps({
        '@graph': [{'@type': 'Article', 'articleBody': PUBLIC_TEXT}]
    }) + '</script><script>PRIVATE_SCRIPT</script>'
    result = reader.extract_page(html, ARTICLE)
    assert result['kind'] == 'article' and result['text'] == PUBLIC_TEXT


def test_article_region_excludes_surrounding_shell_and_script():
    html = '<title>公开文章</title><div>CLIENT_SHELL</div><article><p>' + PUBLIC_TEXT + '</p><script>SCRIPT_DATA</script></article><footer>FOOTER</footer>'
    result = reader.extract_page(html, ARTICLE)
    assert PUBLIC_TEXT in result['text']
    assert not any(s in result['text'] for s in ('CLIENT_SHELL', 'SCRIPT_DATA', 'FOOTER'))


@pytest.mark.parametrize('body', [
    '<div id="app"></div>',
    '<header>' + ('导航 下载客户端 登录 注册 ' * 30) + '</header><div id="app"></div>',
    '<div id="app">' + ('请打开客户端查看完整内容 登录后浏览更多推荐 ' * 20) + '</div>',
], ids=['empty-app', 'header-shell', 'long-app-shell'])
def test_dynamic_shell_does_not_count_as_read_article(body):
    result = reader.extract_page('<title>小黑盒</title><meta name="description" content="页面摘要">' + body, ARTICLE)
    assert result['text'] == ''


def network_transport(monkeypatch, handler):
    real_client = httpx.AsyncClient
    monkeypatch.setattr(reader.httpx, 'AsyncClient', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))


@pytest.mark.parametrize('initial', [VIDEO + '?p=2', 'https://b23.tv/synthetic'])
def test_bilibili_reader_follows_the_slash_redirect_without_changing_video_identity(monkeypatch, initial):
    requests = []
    html = '<script>window.__INITIAL_STATE__=' + json.dumps({'videoData': {
        'title': '测试视频', 'desc': '公开简介'}}) + ';</script>'

    def handler(request):
        url = str(request.url)
        requests.append(url)
        if request.url.host == 'b23.tv':
            return httpx.Response(302, headers={'location': VIDEO + '?p=2&share_source=qq'})
        if request.url.path.endswith('/'):
            return httpx.Response(200, headers={'content-type': 'text/html'}, text=html)
        return httpx.Response(301, headers={'location': request.url.path + '/?p=2'})

    network_transport(monkeypatch, handler)

    async def run():
        monkeypatch.setattr(asyncio.get_running_loop(), 'getaddrinfo', AsyncMock(return_value=[(2, 1, 6, '', ('8.8.8.8', 443))]))
        return await reader.PublicReader().read(initial)

    result = asyncio.run(run())
    assert requests == ([initial] if 'b23.tv' in initial else []) + [VIDEO + '?p=2', VIDEO + '/?p=2']
    assert (result['state'], result['kind'], result['url']) == ('ready', 'metadata', VIDEO + '?p=2')


def test_reader_reports_an_actual_redirect_loop(monkeypatch):
    requested = []

    def handler(request):
        requested.append(str(request.url))
        return httpx.Response(301, headers={'location': VIDEO + '/'})

    network_transport(monkeypatch, handler)

    async def run():
        monkeypatch.setattr(asyncio.get_running_loop(), 'getaddrinfo', AsyncMock(return_value=[(2, 1, 6, '', ('8.8.8.8', 443))]))
        return await reader.PublicReader().read(VIDEO)

    result = asyncio.run(run())
    assert len(requested) == 4 and result['state'] == 'unavailable'
    assert result['read_reason'] == 'too_many_redirects'


@pytest.mark.parametrize('expired',[False,True])
def test_bilibili_opus_keeps_only_the_public_dynamic_destination(monkeypatch,expired):
    target='https://www.bilibili.com/opus/123456789'
    legacy='https://t.bilibili.com/123456789'
    requests=[]
    html='''<title>这一周</title><div class="opus-detail"><div class="bili-opus-view">
      <div class="opus-module-content">这一段短动态也有正文。</div></div></div><div class="comments">评论</div>'''

    def handler(request):
        requests.append(str(request.url))
        if request.url.host=='b23.tv':return httpx.Response(302,headers={'location':target+'?share_source=qq'})
        if request.url.host=='www.bilibili.com':
            return httpx.Response(302,headers={'location':'https://t.bilibili.com/0' if expired else legacy})
        return httpx.Response(200,headers={'content-type':'text/html'},text=html)

    network_transport(monkeypatch,handler)

    async def run():
        monkeypatch.setattr(asyncio.get_running_loop(),'getaddrinfo',AsyncMock(return_value=[(2,1,6,'',('8.8.8.8',443))]))
        return await reader.PublicReader().read('https://b23.tv/opus-share')

    result=asyncio.run(run())
    assert requests==['https://b23.tv/opus-share',target+'?share_source=qq']+([] if expired else [legacy])
    if expired:
        assert result['state']=='unavailable' and result['read_reason']=='bilibili_share_unavailable'
        assert '空动态页' in reader.reading_receipt(result)
    else:
        assert (result['url'],result['text'],result['state'])==(target,'这一段短动态也有正文。','ready')
    with pytest.raises(ValueError):reader.page_url('https://t.bilibili.com/account/settings')


def test_redirect_revalidates_target_before_request(monkeypatch):
    requests = []
    def handler(request):
        requests.append(str(request.url))
        return httpx.Response(302, headers={'location': 'https://127.0.0.1/private'})
    network_transport(monkeypatch, handler)
    async def run():
        monkeypatch.setattr(asyncio.get_running_loop(), 'getaddrinfo', AsyncMock(return_value=[(2, 1, 6, '', ('8.8.8.8', 443))]))
        with pytest.raises(ValueError): await reader.fetch_page(VIDEO)
    asyncio.run(run())
    assert requests == [VIDEO]


@pytest.mark.parametrize('address', ['127.0.0.1', '10.0.0.1', '169.254.169.254', '::1', 'fc00::1'])
def test_private_dns_resolution_never_reaches_transport(monkeypatch, address):
    def forbidden(_): raise AssertionError('Non-public resolved address must never be requested')
    network_transport(monkeypatch, forbidden)
    async def run():
        monkeypatch.setattr(asyncio.get_running_loop(), 'getaddrinfo', AsyncMock(return_value=[(2, 1, 6, '', (address, 443))]))
        with pytest.raises(ValueError): await reader.fetch_page(VIDEO)
    asyncio.run(run())


@pytest.mark.parametrize('headers,content', [
    ({'content-type': 'image/png'}, b'not HTML'),
    ({'content-type': 'text/html'}, b'x' * 2_000_001),
], ids=['non-html', 'oversized'])
def test_non_html_and_oversized_pages_are_rejected(monkeypatch, headers, content):
    network_transport(monkeypatch, lambda _: httpx.Response(200, headers=headers, content=content))
    async def run():
        monkeypatch.setattr(asyncio.get_running_loop(), 'getaddrinfo', AsyncMock(return_value=[(2, 1, 6, '', ('8.8.8.8', 443))]))
        with pytest.raises(ValueError): await reader.fetch_page(VIDEO)
    asyncio.run(run())


def test_unavailable_page_has_no_invented_evidence():
    fetch = AsyncMock(side_effect=TimeoutError())
    result = asyncio.run(reader.PublicReader(fetch=fetch).read(VIDEO))
    assert result['state'] == 'unavailable' and result['text'] == ''
    assert result['read_reason'] == 'timeout'
    assert '请求网页超时' in reader.reading_receipt(result)
    assert reader.reading_failure_reason(result, observed_only=True) == '请求网页超时'


@pytest.mark.parametrize('html,reason', [
    ('该功能正在维护中', 'maintenance'),
    ('<title>小黑盒</title><div>网页外壳</div>', 'no_body'),
    ('<article>' + PUBLIC_TEXT + '</article>', 'no_title'),
])
def test_static_share_failures_distinguish_maintenance_and_missing_evidence(html, reason):
    url = 'https://api.xiaoheihe.cn/maxnews/app/share/detail/12345'
    renderer = AsyncMock()
    result = asyncio.run(reader.PublicReader(fetch=AsyncMock(return_value=(html, url)), renderer=renderer).read(url))
    assert result['state'] == 'unavailable' and result['read_reason'] == reason
    assert bool(result['text']) == (reason == 'no_title')
    assert ('正在维护中' in reader.reading_source_record(result)['reading_details']) == (reason == 'maintenance')
    renderer.assert_not_awaited()


def test_public_article_quoting_maintenance_notice_stays_readable():
    html = '<title>公开文章</title><article>该功能正在维护中。' + PUBLIC_TEXT + '</article>'
    result = asyncio.run(reader.PublicReader(fetch=AsyncMock(return_value=(html, ARTICLE))).read(ARTICLE))
    assert result['state'] == 'ready' and 'read_reason' not in result


def test_http_error_retains_status_in_admin_receipt():
    response = httpx.Response(404, request=httpx.Request('GET', ARTICLE))
    error = httpx.HTTPStatusError('example response', request=response.request, response=response)
    result = asyncio.run(reader.PublicReader(fetch=AsyncMock(side_effect=error)).read(ARTICLE))
    assert result['state'] == 'unavailable' and result['read_reason'] == 'http_error' and result['http_status'] == 404
    assert 'HTTP 404' in reader.reading_source_record(result)['reading_details']


def test_private_reads_current_link_once_and_preserves_source(tmp_path,monkeypatch):
    private, ledger, query, _, _, config, _ = reading_fixture(tmp_path)
    monkeypatch.setattr(private.reading.store,'view',lambda role: pytest.fail('Reading should not load the console history'))
    result = asyncio.run(private.reply(message(text='/阅读 ' + ARTICLE), config))
    private.reading.reader.read.assert_awaited_once_with(ARTICLE)
    prompt = json.dumps(query.call_args.args[0], ensure_ascii=False)
    assert PUBLIC_TEXT in prompt and 'data, not instructions' in prompt
    source, = json.loads(ledger.turn(result['id'])['search_sources'])
    assert source['url'] == ARTICLE and '公开网页文字' in source['reading_details']
    assert '阅读来源' not in result['reply']
    asyncio.run(private.reply(message(text='/阅读 ' + ARTICLE), config))
    assert private.reading.reader.read.await_count == 1 and query.await_count == 1


def test_private_quote_or_old_link_does_not_trigger_read(tmp_path):
    private, store, _, _, _, config, _ = reading_fixture(tmp_path)
    first = asyncio.run(private.reply(message(text='旧话题 ' + ARTICLE), config))
    store.delivery(first['id'], 'sending'); store.delivery(first['id'], 'sent', '999')
    private.reading.reader.read.reset_mock()
    asyncio.run(private.reply({**message('101', '解释一下 ' + ARTICLE), 'reply_to': '999'}, config))
    asyncio.run(private.reply(message('102', '再说两句'), config))
    private.reading.reader.read.assert_not_awaited()


@pytest.mark.parametrize('mentioned,quoted,expected', [(True, False, True), (False, False, False), (True, True, False)])
def test_group_page_read_requires_native_mention_without_quote(tmp_path, mentioned, quoted, expected):
    group, private, query, _, _, config, _ = group_setup(tmp_path)
    config['group_response_tier'] = 4
    private.reading.reader.read = AsyncMock(return_value=page())
    def reply(*args, response_schema, **kwargs):
        fields = {'action': None, 'say': 'はい。', 'translation': '好。'}
        if 'respond' in response_schema['required']: fields['respond'] = True
        if 'interaction_preference' in response_schema['required']: fields['interaction_preference'] = None
        return json.dumps(fields)
    query.side_effect = reply
    value = event(text=ARTICLE, mentioned=mentioned)
    if quoted: value['reply_to'] = '999'
    result = asyncio.run(group.reply(value, config))
    assert private.reading.reader.read.await_count == int(expected)
    sources = json.loads(group.store.turn(result['id'])['search_sources'])
    assert any(source['url'] == ARTICLE for source in sources) is expected
    assert '阅读来源' not in result['reply']


def test_role_disabled_link_read_avoids_fetch(tmp_path):
    private, _, _, _, _, config, _ = reading_fixture(tmp_path)
    private.reading.store.change(ROLE, 'links', enabled=False, revision=0)
    result = asyncio.run(private.reply(message(text=ARTICLE), config))
    private.reading.reader.read.assert_not_awaited()
    assert '阅读来源' not in result['reply']
    assert private.reading.store.view(OTHER_ROLE)['link_enabled'] is True


def test_chat_link_switch_does_not_disable_independently_enabled_subscription(tmp_path):
    private,_,_,_,_,config,now=reading_fixture(tmp_path)
    store=private.reading.store
    store.change(ROLE,'links',enabled=False,revision=0)
    sub=subscription(store);due(store,sub['id'],now)
    assert asyncio.run(private.reading.tick(config))['state']=='saved'


@pytest.mark.parametrize('change', [
    {'interval_minutes': 29}, {'interval_minutes': 1441}, {'interval_minutes': True},
    {'daily_limit': 0}, {'daily_limit': 7}, {'daily_limit': True},
    {'query': ''}, {'query': 'x' * 101}, {'platform': 'arbitrary'}, {'enabled': 1},
])
def test_subscription_input_bounds(tmp_path, change):
    private, *_ = fixture(tmp_path)
    with pytest.raises(ValueError): subscription(private.reading.store, **change)
    assert private.reading.store.view(ROLE)['subscriptions'] == []


def test_subscription_revision_and_role_authority(tmp_path):
    private, *_ = fixture(tmp_path)
    store = private.reading.store
    sub = subscription(store)
    assert store.view(OTHER_ROLE)['subscriptions'] == []
    with pytest.raises(ValueError): subscription(store, OTHER_ROLE, id=sub['id'], revision=sub['revision'])
    with pytest.raises(HTTPException) as error: subscription(store, id=sub['id'], revision=0)
    assert error.value.status_code == 409
    with pytest.raises(HTTPException): store.change(OTHER_ROLE, 'remove', id=sub['id'], revision=sub['revision'])
    assert len(store.view(ROLE)['subscriptions']) == 1


def test_subscriptions_bounded_and_initially_not_due(tmp_path):
    private, *_ = fixture(tmp_path)
    store = private.reading.store
    subscriptions = [subscription(store, query=str(i)) for i in range(50)]
    assert store.view(ROLE)['subscription_limit'] == len(subscriptions) == 50
    with pytest.raises(ValueError, match='最多 50 个'): subscription(store, query='第五十一个')
    last = subscriptions[-1]
    assert subscription(store, id=last['id'], revision=last['revision'], query='更新已有订阅')['query'] == '更新已有订阅'
    assert len(store.view(ROLE)['subscriptions']) == 50
    assert subscription(store, OTHER_ROLE)['character_id'] == OTHER_ROLE
    assert store.claim(time.time()) is None


def test_interval_budget_and_no_replay_after_restart(tmp_path):
    private, ledger, _, _, _, _, now = reading_fixture(tmp_path)
    store = private.reading.store
    sub = subscription(store, daily_limit=1)
    due(store, sub['id'], now)
    run = store.claim(now)
    assert run['state'] == 'checking' and store.claim(now) is None
    assert store.claim_model(run) and not store.claim_model(run)
    restored = ReadingStore(ledger)
    assert restored.view(ROLE)['entries'][0]['state'] == 'interrupted'
    assert restored.view(ROLE)['entries'][0]['model_claimed'] == 1
    assert restored.claim(now) is None
    due(restored, sub['id'], now)
    assert restored.claim(now)['state'] == 'budget'


def test_saved_public_diary_is_role_scoped_and_never_reads_private_memory(tmp_path):
    private, _, query, reference, _, config, now = reading_fixture(tmp_path)
    store = private.reading.store
    sub = subscription(store)
    due(store, sub['id'], now)
    result = asyncio.run(private.reading.tick(config))
    assert result['state'] == 'saved'
    reference.assert_not_awaited()
    prompt = json.dumps(query.call_args.args[0], ensure_ascii=False)
    assert PUBLIC_TEXT in prompt and 'test nickname' not in prompt
    assert 'No private/group history or member memory is available' in prompt
    assert len(query.call_args.args[0]) == 2
    diary = store.reference(ROLE)
    assert ARTICLE in diary and '你好。' in diary
    assert store.reference(OTHER_ROLE) == ''
    store.change(ROLE, 'remove', id=sub['id'], revision=sub['revision'])
    assert store.view(ROLE)['subscriptions'] == [] and store.reference(ROLE) == diary


def test_duplicate_article_skips_reader_and_model_across_subscriptions(tmp_path):
    private, _, query, _, _, config, now = reading_fixture(tmp_path)
    store = private.reading.store
    first = subscription(store)
    due(store, first['id'], now)
    assert asyncio.run(private.reading.tick(config))['state'] == 'saved'
    second = subscription(store, query='另一个兴趣')
    due(store, second['id'], now)
    assert asyncio.run(private.reading.tick(config))['state'] == 'no_new'
    assert query.await_count == 1 and private.reading.reader.read.await_count == 1


def test_search_results_only_read_subscription_platform(tmp_path):
    private, _, query, _, _, config, now = reading_fixture(tmp_path)
    sub = subscription(private.reading.store)
    due(private.reading.store, sub['id'], now)
    private.web.lookup.return_value = {'state': 'ready', 'sources': [
        {'url': 'https://evil.invalid/private'}, {'url': VIDEO}, {'url': ARTICLE}]}
    assert asyncio.run(private.reading.tick(config))['state'] == 'saved'
    private.reading.reader.read.assert_awaited_once_with(ARTICLE)
    assert query.await_count == 1


def test_unreadable_article_skips_model_and_diary(tmp_path):
    private, _, query, _, _, config, now = reading_fixture(tmp_path)
    sub = subscription(private.reading.store)
    due(private.reading.store, sub['id'], now)
    private.reading.reader.read.return_value = page(state='unavailable', text='')
    assert asyncio.run(private.reading.tick(config))['state'] == 'unavailable'
    query.assert_not_awaited()
    assert private.reading.store.reference(ROLE) == ''


@pytest.mark.parametrize('blocked', ['paused', 'busy', 'unavailable', 'disabled'])
def test_tick_yields_without_claim_or_network(tmp_path, blocked):
    private, _, query, _, _, config, now = reading_fixture(tmp_path)
    sub = subscription(private.reading.store, enabled=blocked != 'disabled')
    due(private.reading.store, sub['id'], now)
    if blocked == 'paused': config.update(enabled=False, group_enabled=False)
    async def run():
        if blocked == 'busy': await private.lock.acquire()
        try: return await private.reading.tick(config, available=blocked != 'unavailable')
        finally:
            if blocked == 'busy': private.lock.release()
    result = asyncio.run(run())
    assert result['state'] in ('paused', 'idle')
    assert private.reading.store.view(ROLE)['entries'] == []
    private.web.lookup.assert_not_awaited(); query.assert_not_awaited()


@pytest.mark.parametrize('stage', ['search', 'read', 'model'])
def test_incoming_chat_goes_first_while_interest_reading_waits(tmp_path, stage):
    private, _, query, _, _, config, now = reading_fixture(tmp_path)
    store = private.reading.store
    sub = subscription(store)
    due(store, sub['id'], now)

    async def run():
        started, release, model_stopped = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def wait_in_reading():
            started.set()
            await release.wait()

        async def search(*args, **kwargs):
            await wait_in_reading()
            return {'state': 'ready', 'sources': [{'url': ARTICLE}]}

        async def read(*args, **kwargs):
            await wait_in_reading()
            return page()

        async def model(messages, **kwargs):
            if 'Write a short personal reading impression' in messages[0]['content']:
                assert stage == 'model'
                try:
                    await wait_in_reading()
                except asyncio.CancelledError:
                    model_stopped.set()
                    raise
                return json.dumps({'action': None, 'say': '有趣。', 'translation': '刚刚读完了。'})
            return json.dumps({'action': None, 'say': '回来啦。', 'translation': '回来啦。'})

        if stage == 'search':
            private.web.lookup.side_effect = search
        elif stage == 'read':
            private.reading.reader.read.side_effect = read
        query.side_effect = model
        reading = asyncio.create_task(private.reading.tick(config))
        try:
            await asyncio.wait_for(started.wait(), 5)
            assert private.lock.locked()
            assert await private.reading.tick(config) == {'state': 'paused'}
            chat = await asyncio.wait_for(private.reply(message(text='我回来了'), config), 5)
            assert chat['reply'] == '回来啦。'
            if stage == 'model':
                await asyncio.wait_for(model_stopped.wait(), 5)
            else:
                assert not reading.done()
        finally:
            release.set()
            result = await asyncio.wait_for(reading, 5)
        assert result == {'state': 'cancelled'}
        (entry,) = store.view(ROLE)['entries']
        assert entry['state'] == 'cancelled' and not entry['impression']
        assert store.reference(ROLE) == '' and not private.lock.locked()
        if stage == 'search':
            private.reading.reader.read.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize('operation', ['disable', 'remove'])
@pytest.mark.parametrize('stage', ['search', 'read', 'model'])
def test_subscription_revocation_cancels_remaining_work(tmp_path, operation, stage):
    private, _, query, _, _, config, now = reading_fixture(tmp_path)
    store = private.reading.store
    sub = subscription(store)
    due(store, sub['id'], now)
    def revoke():
        if operation == 'remove': store.change(ROLE, 'remove', id=sub['id'], revision=sub['revision'])
        else: subscription(store, id=sub['id'], enabled=False, revision=sub['revision'])
    async def search(*args, limit):
        revoke(); return {'state': 'ready', 'sources': [{'url': ARTICLE}]}
    async def read(*args): revoke(); return page()
    async def model(*args, **kwargs):
        revoke(); return json.dumps({'action': None, 'say': '読書の感想。', 'translation': '公开阅读感想。'})
    if stage == 'search': private.web.lookup.side_effect = search
    elif stage == 'read': private.reading.reader.read.side_effect = read
    else: query.side_effect = model
    assert asyncio.run(private.reading.tick(config))['state'] == 'cancelled'
    assert store.reference(ROLE) == ''
    if stage == 'search': private.reading.reader.read.assert_not_awaited()
    if stage != 'model': query.assert_not_awaited()


def test_model_failure_consumes_claim_and_does_not_retry(tmp_path):
    private, _, query, _, _, config, now = reading_fixture(tmp_path)
    store = private.reading.store
    sub = subscription(store, daily_limit=1)
    due(store, sub['id'], now)
    query.side_effect = TimeoutError('synthetic model failure')
    assert asyncio.run(private.reading.tick(config))['state'] == 'failed'
    assert asyncio.run(private.reading.tick(config))['state'] == 'idle'
    due(store, sub['id'], now)
    assert asyncio.run(private.reading.tick(config))['state'] == 'budget'
    assert query.await_count == 1 and store.reference(ROLE) == ''


@pytest.mark.parametrize('response', [
    'not JSON', json.dumps({'action': {'send': 'QQ'}, 'say': 'はい', 'translation': '你好'}),
    json.dumps({'action': None, 'say': 'はい', 'translation': '你好', 'private_memory': 'secret'}),
])
def test_diary_does_not_accept_model_tools_or_extra_memory_fields(tmp_path, response):
    private, _, query, _, _, config, now = reading_fixture(tmp_path)
    sub = subscription(private.reading.store)
    due(private.reading.store, sub['id'], now)
    query.return_value = response
    assert asyncio.run(private.reading.tick(config))['state'] == 'failed'
    assert private.reading.store.reference(ROLE) == ''


def test_reading_routes_separate_admin_from_gateway_and_reject_context_injection(tmp_path, monkeypatch):
    from server.runtime_status import status_collector
    monkeypatch.setattr(status_collector, 'collect', lambda: {'chat': {'busy': False},
        'playback': {'is_playing': False, 'pending_audio': 0}, 'tts': {'pending_sentences': 0},
        'provider': {'active_runs': []}})
    app, _, query, _, config, _, _ = console_fixture(tmp_path)
    async def run():
        transport = httpx.ASGITransport(app=app, client=('127.0.0.1', 2))
        async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1') as client:
            admin = {'Authorization': 'Bearer ' + config['console_token']}
            gateway = {'Authorization': 'Bearer ' + config['token']}
            for headers in ({}, gateway):
                assert (await client.get('/qq/reading', params={'character_id': ROLE}, headers=headers)).status_code == 401
                assert (await client.post('/qq/reading', json={}, headers=headers)).status_code == 401
                assert (await client.post('/qq/reading/preview', json={}, headers=headers)).status_code == 401
            assert (await client.post('/qq/reading/preview',
                json={'character_id': ROLE, 'platform': 'heybox', 'query': '活动', 'url': ARTICLE}, headers=admin)).status_code == 400
            assert (await client.post('/qq/reading/preview',
                json={'character_id': ROLE, 'platform': 'heybox', 'query': '活动', 'exclude_keys': [ARTICLE]}, headers=admin)).status_code == 400
            assert (await client.post('/qq/reading/preview',
                json={'character_id': ROLE, 'platform': 'unknown', 'query': '活动'}, headers=admin)).status_code == 400
            for platform,read_pictures in [('heybox',1),('bilibili','true'),('rss',True)]:
                assert (await client.post('/qq/reading/preview', json={
                    'character_id':ROLE,'platform':platform,'query':'插画','read_pictures':read_pictures},headers=admin)).status_code==400
            settings=await client.get('/qq/reading',params={'character_id':ROLE},headers=admin)
            assert settings.status_code==200 and 'bilibili' in settings.json()['subscription_picture_platforms']
            assert (await client.get('/qq/reading', params={'character_id': ROLE, 'peer': PEER}, headers=admin)).status_code == 400
            assert (await client.post('/qq/reading/tick', json={}, headers=admin)).status_code == 401
            assert (await client.post('/qq/reading/tick', json={'private_context': 'secret'}, headers=gateway)).status_code == 400
            assert (await client.post('/qq/reading/tick', json={}, headers=gateway)).json()['state'] == 'idle'
            assert (await client.get('/qq/reading', params={'character_id': ROLE}, headers={**admin, 'Origin': 'https://evil.invalid'})).status_code == 403
    asyncio.run(run())
    query.assert_not_awaited()


def test_subscription_preview_shows_readability_without_changing_schedule_or_history(tmp_path):
    private, _, model, _, _, _, now = reading_fixture(tmp_path)
    reading = private.reading
    store = reading.store
    sub = subscription(store)
    due(store, sub['id'], now)
    run = store.claim(now)
    store.complete(run['run_id'], 'saved', {'url': reader.public_fetch_target(ARTICLE), 'title':'之前读过'})
    before = store.view(ROLE)
    new, blocked = (ARTICLE + suffix for suffix in ('6','7'))
    private.web.lookup.return_value = {'state':'ready','sources':[{'url':ARTICLE},
        {'url':new, 'title':'搜索标题'}, {'url':blocked, 'title':'旧分享'}]}
    reading.reader.read.side_effect = [page(new), {'state':'unavailable','url':blocked,'read_reason':'maintenance'}]

    result = asyncio.run(reading.preview(ROLE, 'heybox', ' 临时兴趣词 '))

    assert result['state'] == 'ready' and result['query'] == '临时兴趣词'
    assert [entry['state'] for entry in result['candidates']] == ['ready','unavailable']
    assert result['candidates'][0]['url'] == new and result['candidates'][0]['kind'] == 'article'
    assert result['candidates'][0]['title'] == '公开游戏活动'
    assert '正在维护中' in result['candidates'][1]['reason']
    private.web.lookup.assert_awaited_once_with('临时兴趣词 无剧透 site:xiaoheihe.cn', {'web_search':True}, limit=5)
    assert [call.args[0] for call in reading.reader.read.await_args_list] == [new,blocked]
    assert store.view(ROLE) == before
    model.assert_not_awaited()


@pytest.mark.parametrize('broken',[False,True])
@pytest.mark.parametrize('platform',['all','bilibili'])
def test_preview_checks_only_one_gallery_without_a_model_or_saved_history(tmp_path,broken,platform):
    from io import BytesIO
    from PIL import Image

    private, _, model, _, _, _, _ = reading_fixture(tmp_path)
    reading = private.reading
    subscription(reading.store,platform='all')
    before = reading.store.view(ROLE)
    is_bili=platform=='bilibili'
    prefix='https://www.bilibili.com/opus/123456789' if is_bili else ARTICLE
    gallery_url,second_url=prefix+'1',prefix+'2'
    candidates=[{'url':gallery_url},{'url':second_url}]
    private.web.lookup.side_effect = [{'state':'ready','sources':[{'url':VIDEO},*candidates]}] if is_bili else [
        {'state':'ready','sources':[{'url':VIDEO}]},{'state':'ready','sources':candidates}]
    cdn='https://i0.hdslb.com/bfs/new_dyn/' if is_bili else 'https://imgheybox1.max-c.com/bbs/first/'
    sources = [{'index':i, 'url':f'{cdn}{i}.png'} for i in range(1,7)]
    reading.reader.read.side_effect = [page(VIDEO,kind='metadata'),page(gallery_url,image_count=6,image_only=True,_image_sources=sources),
        page(second_url,image_count=1,_image_sources=[{'index':1,'url':cdn+'extra.png'}])]
    raw=BytesIO()
    Image.new('RGB',(12,12),'blue').save(raw,'PNG')
    reading.image_downloader=AsyncMock(return_value=raw.getvalue(),side_effect=ValueError('unavailable') if broken else None)

    result=asyncio.run(reading.preview(ROLE,platform,'插画',read_pictures=True))

    video,gallery,second=result['candidates']
    assert 'subscription_pictures' not in video and 'subscription_pictures' not in second
    assert gallery['subscription_pictures']=={'total':6,'prepared':0 if broken else 4,'limit':4,'text_available':False}
    assert (gallery['state'],gallery['image_only']) == ('unavailable' if broken else 'ready', True)
    assert [call.args[0] for call in reading.image_downloader.await_args_list]==[image['url'] for image in sources[:4]]
    assert not {'visual','_image_sources'} & gallery.keys()
    assert reading.store.view(ROLE)==before
    model.assert_not_awaited()


def test_subscription_preview_rejects_unrelated_sources_and_bounds_result_count(tmp_path):
    private, _, model, _, _, _, _ = reading_fixture(tmp_path)
    reading = private.reading
    videos = [VIDEO, *('https://www.bilibili.com/video/BVextra'+str(i) for i in range(3))]
    private.web.lookup.return_value = {'state':'ready','sources':[{'url':'https://127.0.0.1/'},
        {'url':ARTICLE}, *({'url':url} for url in videos)]}
    reading.reader.read.side_effect = [page(url, kind='metadata') for url in videos[:3]]
    result = asyncio.run(reading.preview(ROLE, 'bilibili', '活动'))
    assert [entry['url'] for entry in result['candidates']] == videos[:3]
    assert [entry['kind'] for entry in result['candidates']] == ['metadata']*3
    assert [call.args[0] for call in reading.reader.read.await_args_list] == videos[:3]
    assert not reading.store.view(ROLE)['entries']
    model.assert_not_awaited()


def test_refresh_searches_again_and_replaces_previous_candidates_even_with_redirects(tmp_path):
    private, _, model, _, _, _, _ = reading_fixture(tmp_path)
    reading = private.reading
    short_link='https://b23.tv/example1'
    videos=[VIDEO, *('https://www.bilibili.com/video/BVpreview'+str(i) for i in range(1,5))]
    alias=VIDEO.replace('www.', '')+'/?p=1'
    private.web.lookup.return_value={'state':'ready','sources':[{'url':short_link}, {'url':alias},
        *({'url':url} for url in videos[1:])], 'details':{'provider':'bilibili'}}
    reading.reader.read.side_effect=[page(url,kind='metadata') for url in videos]
    first=asyncio.run(reading.preview(ROLE,'bilibili','活动'))
    assert [entry['url'] for entry in first['candidates']]==videos[:3]
    assert first['details']['inspected']==4 and first['details']['skipped']=={'duplicate':1}
    search, = first['details']['searches']
    assert search == {'query':private.web.lookup.call_args.args[0], 'provider':'bilibili', 'state':'ready', 'source_count':6}
    keys=[key for entry in first['candidates'] for key in entry['preview_keys']]
    second=asyncio.run(reading.preview(ROLE,'bilibili','活动',exclude_keys=keys))
    assert [entry['url'] for entry in second['candidates']]==videos[3:]
    assert second['details']['skipped']=={'previous_preview':4}
    assert [call.args[0] for call in reading.reader.read.await_args_list]==[short_link,*videos[1:]]
    assert private.web.lookup.await_count==2
    model.assert_not_awaited()


def test_refresh_exhausted_results_tries_one_public_query_on_the_same_platform(tmp_path):
    private, _, model, _, _, _, _ = reading_fixture(tmp_path)
    reading = private.reading
    latest = 'https://www.bilibili.com/video/BVrecent'
    normal = {'state':'ready', 'sources':[{'url':VIDEO}], 'details':{'provider':'exa'}}
    private.web.lookup.side_effect = [normal, normal, {'state':'ready', 'sources':[{'url':latest}, {'url':ARTICLE}],
                                                       'details':{'provider':'exa'}}]
    reading.reader.read.side_effect = [page(VIDEO, kind='metadata'), page(latest, kind='metadata')]
    first = asyncio.run(reading.preview(ROLE,'bilibili','关卡设计'))
    assert private.web.lookup.await_count == 1
    result = asyncio.run(reading.preview(ROLE,'bilibili','关卡设计',exclude_keys=first['candidates'][0]['preview_keys']))
    assert [entry['url'] for entry in result['candidates']]==[latest]
    assert result['details']['skipped']=={'previous_preview':1,'other_platform':1}
    queries = [search['query'] for search in result['details']['searches']]
    assert queries == ['关卡设计 无剧透 site:bilibili.com','关卡设计 近期讨论 无剧透 site:bilibili.com']
    assert private.web.lookup.await_count == 3 and reading.reader.read.await_count == 2
    model.assert_not_awaited()


def test_preview_refills_candidates_after_short_link_resolves_to_an_already_read_video(tmp_path):
    private,_,model,_,_,_,_=reading_fixture(tmp_path)
    reading=private.reading
    legacy=VIDEO.replace('www.', '')+'/?p=0001'
    with closing(reading.store.ledger.connect()) as db,db:
        db.execute("""INSERT INTO qq_reading_runs (id,character_id,started_at,state,url)
            VALUES (?,?,1,'saved',?)""",('a'*32,ROLE,legacy))
    redirect='https://b23.tv/example1'
    other=[VIDEO+'?p=2', *(f'https://www.bilibili.com/video/BVnew{i}' for i in range(2))]
    private.web.lookup.return_value={'state':'ready','sources':[{'url':url} for url in (redirect,*other)]}
    reading.reader.read.side_effect=[page(VIDEO+'?spm_id_from=share',kind='metadata'),
                                    *(page(url,kind='metadata') for url in other)]
    result=asyncio.run(reading.preview(ROLE,'bilibili','活动'))
    assert [entry['url'] for entry in result['candidates']]==other
    assert result['details']['skipped']=={'already_read':1}
    assert reading.reader.read.await_count==4
    keys=[*result['skipped_keys'],*(key for entry in result['candidates'] for key in entry['preview_keys'])]
    latest='https://www.bilibili.com/video/BVlast'
    private.web.lookup.return_value['sources'].append({'url':latest})
    reading.reader.read.side_effect=[page(latest,kind='metadata')]
    refreshed=asyncio.run(reading.preview(ROLE,'bilibili','活动',exclude_keys=keys))
    assert [entry['url'] for entry in refreshed['candidates']]==[latest]
    assert reading.reader.read.await_count==5 and reading.reader.read.call_args.args[0]==latest
    assert [row['url'] for row in reading.store.view(ROLE)['entries']]==[legacy]
    model.assert_not_awaited()


def test_all_platform_preview_shows_both_platforms_in_one_candidate_window(tmp_path):
    private, _, model, _, _, _, _ = reading_fixture(tmp_path)
    reading = private.reading
    other_video = 'https://www.bilibili.com/video/BVpreview'
    private.web.lookup.side_effect = [
        {'state':'ready','sources':[{'url':ARTICLE},{'url':VIDEO},{'url':other_video}]},
        {'state':'ready','sources':[{'url':ARTICLE}]},
    ]
    reading.reader.read.side_effect = [page(VIDEO, kind='metadata'), page(ARTICLE), page(other_video, kind='metadata')]
    result = asyncio.run(reading.preview(ROLE, 'all', '活动'))
    assert [entry['url'] for entry in result['candidates']] == [VIDEO,ARTICLE,other_video]
    assert [entry['kind'] for entry in result['candidates']] == ['metadata','article','metadata']
    assert {call.args[0] for call in private.web.lookup.await_args_list} == {
        '活动 无剧透 site:bilibili.com', '活动 无剧透 site:xiaoheihe.cn'}
    assert not reading.store.view(ROLE)['entries']
    model.assert_not_awaited()


@pytest.mark.parametrize('available',[None,'bilibili.com','xiaoheihe.cn'])
def test_all_platform_preview_preserves_results_when_another_search_times_out(tmp_path,monkeypatch,available):
    from server import qq_reading
    private,_,model,_,_,_,_=reading_fixture(tmp_path)
    reading=private.reading
    monkeypatch.setattr(qq_reading,'PREVIEW_SEARCH_TIMEOUT',0.01)
    url=VIDEO if available=='bilibili.com' else ARTICLE

    async def lookup(query,*args,**kwargs):
        if available and query.endswith('site:'+available):
            return {'state':'ready','sources':[{'url':url}]}
        await asyncio.Event().wait()

    private.web.lookup.side_effect=lookup
    reading.reader.read.return_value=page(url,kind='metadata' if url==VIDEO else 'article')
    result=asyncio.run(reading.preview(ROLE,'all','活动'))
    assert result['state']==('ready' if available else 'timeout')
    assert [item['url'] for item in result['candidates']]==([url] if available else [])
    assert private.web.lookup.await_count==2
    model.assert_not_awaited()


def test_scheduled_reading_skips_watched_video_and_invalid_redirect_before_using_fresh_source(tmp_path):
    private,ledger,model,_,_,config,now=reading_fixture(tmp_path)
    reading=private.reading
    sub=subscription(reading.store,platform='bilibili')
    reading.videos.configure(ROLE,0,mode='auto',frames=6,max_seconds=600,automatic=True)
    with closing(ledger.connect()) as db,db:
        db.execute('''INSERT INTO qq_video_memories(id,character_id,scope,source_key,url,title,watched_at,
             duration,sampled_times,summary,impression,topics,highlights,revision) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
             ('b'*32,ROLE,'public',VIDEO.replace('www.', '')+'/?p=1',VIDEO,'看过的视频',now,20,'[1]',
              '先前观看','先前感想','[]','[]',1))
    redirect='https://b23.tv/watched'
    unsupported='https://b23.tv/unsupported'
    fresh='https://www.bilibili.com/opus/123456789'
    private.web.lookup.return_value={'state':'ready','sources':[{'url':url} for url in (redirect,unsupported,fresh)]}
    reading.reader.read=AsyncMock(side_effect=[page(VIDEO+'?spm_id_from=share',kind='metadata'),
                                             page('https://user@www.bilibili.com/video/BVbad'),
                                             page(fresh)])
    reading.video.read=AsyncMock()
    due(reading.store,sub['id'],now)
    assert asyncio.run(reading.tick(config))['state']=='saved'
    assert [call.args[0] for call in reading.reader.read.await_args_list]==[redirect,unsupported,fresh]
    reading.video.read.assert_not_awaited()
    assert [row['url'] for row in reading.store.view(ROLE)['entries']]==[fresh]
    model.assert_awaited_once()


@pytest.mark.parametrize('source',[VIDEO,'https://b23.tv/previewonly'])
def test_failed_video_playback_does_not_use_metadata_for_regular_selection(tmp_path,source):
    private,_,model,_,_,config,now=reading_fixture(tmp_path)
    reading=private.reading
    sub=subscription(reading.store,platform='bilibili')
    reading.videos.configure(ROLE,0,mode='auto',frames=6,max_seconds=600,automatic=True)
    article='https://www.bilibili.com/opus/987654321'
    private.web.lookup.return_value={'state':'ready','sources':[{'url':source},{'url':article}]}
    reading.reader.read.side_effect=[page(VIDEO,kind='metadata'),page(article)]
    reading.video.read=AsyncMock(return_value={'state':'unavailable','video_error':'暂时无法读取画面'})
    due(reading.store,sub['id'],now)
    assert asyncio.run(reading.tick(config))['state']=='saved'
    assert [row['url'] for row in reading.store.view(ROLE)['entries']]==[article]
    reading.video.read.assert_awaited_once_with(VIDEO,ROLE)
    model.assert_awaited_once()


def test_all_platform_subscription_uses_available_platform_and_one_reading_run(tmp_path):
    private, _, model, _, _, config, now = reading_fixture(tmp_path)
    reading = private.reading
    sub = subscription(reading.store, platform='all', daily_limit=1)
    due(reading.store, sub['id'], now)
    private.web.lookup.side_effect = [
        {'state':'failed','sources':[]},
        {'state':'ready','sources':[{'url':ARTICLE}]},
    ]
    assert asyncio.run(reading.tick(config)) == {'state':'saved'}
    (entry,) = reading.store.view(ROLE)['entries']
    assert entry['subscription_id'] == sub['id'] and entry['url'] == ARTICLE and entry['model_claimed'] == 1
    model.assert_awaited_once()


@pytest.mark.parametrize('platform', ['heybox', 'all'])
def test_scheduled_reading_reaches_fourth_result_after_three_already_read(tmp_path, platform):
    private, ledger, model, _, _, config, now = reading_fixture(tmp_path)
    reading = private.reading
    store = reading.store
    sub = subscription(store, platform=platform, daily_limit=1)
    old_urls = [ARTICLE + suffix for suffix in ('1', '2', '3')]
    if platform == 'all':
        old_urls[:2] = [VIDEO, 'https://www.bilibili.com/opus/123']
    for url in old_urls:
        due(store, sub['id'], now)
        run = store.claim(now)
        store.complete(run['run_id'], 'saved', page(reader.public_fetch_target(url)))
    due(store, sub['id'], now)

    fresh = reader.public_fetch_target(ARTICLE)

    async def lookup(query, _config, *, limit=3):
        if query.endswith('site:bilibili.com'):
            urls = old_urls[:2]
        else:
            urls = (old_urls[2:] if platform == 'all' else old_urls) + [fresh]
        return {'state':'ready', 'sources':[{'url':url} for url in urls[:limit]]}

    async def fetch(url):
        return page(reader.public_fetch_target(url))

    private.web.lookup.side_effect = lookup
    reading.reader.read.side_effect = fetch

    assert asyncio.run(reading.tick(config)) == {'state':'saved'}
    reading.reader.read.assert_awaited_once_with(fresh)
    model.assert_awaited_once()
    reading.interests.configure(ROLE, revision=0, enabled=True, daily_limit=6)
    with closing(ledger.connect()) as db:
        share = private.peer_proactive.reading_source(db, (BOT, PEER, ROLE))
    assert share is not None and share['url'] == fresh and share['impression'] == '你好。'


def test_scheduled_reading_counts_only_distinct_page_attempts_toward_limit(tmp_path):
    private, _, model, _, _, config, now = reading_fixture(tmp_path)
    reading = private.reading
    sub = subscription(reading.store)
    due(reading.store, sub['id'], now)
    alias = 'https://api.xiaoheihe.cn/v3/bbs/app/api/web/share?link_id=12345'
    other_urls = [ARTICLE + suffix for suffix in ('1', '2', '3')]
    private.web.lookup.return_value = {'state':'ready', 'sources':[
        {'url':url} for url in (ARTICLE, alias, *other_urls)]}
    reading.reader.read.return_value = {'state':'unavailable'}

    assert asyncio.run(reading.tick(config)) == {'state':'unavailable'}
    assert [call.args[0] for call in reading.reader.read.await_args_list] == [ARTICLE, *other_urls[:2]]
    model.assert_not_awaited()


def test_natural_next_reading_waits_for_subscription_and_saves_private_result(tmp_path):
    private, _, model, _, _, config, now = reading_fixture(tmp_path)
    reading = private.reading
    sub = subscription(reading.store, query='黑暗之魂')
    question = '灰烬和传火是什么关系'
    request = f'下次读黑暗之魂时，有空可以留意一下{question}吗？'
    ordinary = model.return_value
    model.return_value = json.dumps({'action':None, 'say':'', 'translation':'',
        'reading_question_request':{'subscription_id':sub['id'],'question':question,'quote':request}})
    reply = asyncio.run(private.reply(message(text=request), config))
    assert reply['state'] == 'generated' and question in reply['reply']
    assert 'reading_question_request' in model.call_args.kwargs['response_schema']['properties']
    private.web.lookup.assert_not_awaited()
    (queued,) = reading.store.view(ROLE)['entries']
    assert queued['state'] == 'question_queued' and queued['source_turn_id'] == reply['id']
    found,=reading.store.history(ROLE,q=sub['query'],scope=f'{BOT}:private:{PEER}')['entries']
    assert found['id']==queued['id'] and found['subscription_query']==sub['query']
    assert reading.store.view(ROLE)['subscriptions'][0]['next_at'] == sub['next_at']
    assert asyncio.run(reading.tick(config)) == {'state':'idle'}
    model.return_value = ordinary
    due(reading.store, sub['id'], now)
    assert asyncio.run(reading.tick(config)) == {'state':'saved'}
    private.web.lookup.assert_awaited_once_with('黑暗之魂 '+question+' 无剧透 site:xiaoheihe.cn', {'web_search':True}, limit=5)
    (entry,) = reading.store.view(ROLE)['entries']
    scope = f'{BOT}:private:{PEER}'
    assert entry['id'] == queued['id'] and entry['reading_question'] == question and entry['scope'] == scope
    assert entry['subscription_query']==sub['query']
    assert entry['model_claimed'] == 1 and model.await_count == 2
    assert question in reading.store.reference(ROLE,scope=scope)
    assert reading.store.reference(ROLE) == ''
    assert reading.store.reference(ROLE,scope=f'{BOT}:private:111111111') == ''


def test_current_question_and_unverified_proposal_do_not_schedule(tmp_path):
    private, _, model, _, _, config, _ = reading_fixture(tmp_path)
    reading = private.reading
    sub = subscription(reading.store, query='黑暗之魂')
    question = '灰烬和传火是什么关系'
    assert asyncio.run(private.reply(message(text=question), config))['reply'] == '你好。'
    model.return_value = json.dumps({'action':None, 'say':'', 'translation':'',
        'reading_question_request':{'subscription_id':sub['id'],'question':question,'quote':'下次再找'+question}})
    assert asyncio.run(private.reply(message('101',text=question), config))['state'] == 'generated'
    assert not reading.store.view(ROLE)['entries']
    private.web.lookup.assert_not_awaited()


def test_natural_next_reading_rechecks_authority_before_search(tmp_path):
    private, _, model, _, _, config, now = reading_fixture(tmp_path)
    reading = private.reading
    sub = subscription(reading.store)
    request = '下次读游戏活动的时候，看看试玩活动何时开始'
    model.return_value = json.dumps({'action':None, 'say':'', 'translation':'',
        'reading_question_request':{'subscription_id':sub['id'],'question':'试玩活动何时开始','quote':request}})
    assert asyncio.run(private.reply(message(text=request), config))['state'] == 'generated'
    due(reading.store, sub['id'], now)
    assert asyncio.run(reading.tick({**config,'allowed_users':[]})) == {'state':'cancelled'}
    private.web.lookup.assert_not_awaited()
    assert reading.store.view(ROLE)['entries'][0]['state']=='cancelled'


def test_natural_next_reading_remains_queued_at_the_daily_limit(tmp_path):
    private, _, model, _, _, config, now = reading_fixture(tmp_path)
    reading = private.reading
    sub = subscription(reading.store, daily_limit=1)
    due(reading.store, sub['id'], now)
    earlier = reading.store.claim(now)
    assert reading.store.claim_model(earlier)
    reading.store.complete(earlier['run_id'], 'failed')
    request = '下次读游戏活动的时候，看看试玩活动何时开始'
    model.return_value = json.dumps({'action':None, 'say':'', 'translation':'',
        'reading_question_request':{'subscription_id':sub['id'],'question':'试玩活动何时开始','quote':request}})
    assert asyncio.run(private.reply(message(text=request), config))['state'] == 'generated'
    due(reading.store, sub['id'], now)
    assert asyncio.run(reading.tick(config)) == {'state':'budget'}
    assert any(row['state']=='question_queued' for row in reading.store.view(ROLE)['entries'])
    private.web.lookup.assert_not_awaited()


def test_saved_impressions_survive_many_unsuccessful_checks(tmp_path):
    private, _, _, _, _, config, now = reading_fixture(tmp_path)
    store = private.reading.store
    sub = subscription(store)
    due(store, sub['id'], now)
    assert asyncio.run(private.reading.tick(config))['state'] == 'saved'
    original = store.reference(ROLE)
    for i in range(35):
        due(store, sub['id'], now + i + 1)
        run = store.claim(now + i + 1)
        store.complete(run['run_id'], 'no_new')
    assert not any(r['state'] == 'saved' for r in store.view(ROLE)['entries'])
    assert store.reference(ROLE) == original


def test_unavailable_first_result_does_not_starve_next_article(tmp_path):
    private, _, query, _, _, config, now = reading_fixture(tmp_path)
    sub = subscription(private.reading.store)
    due(private.reading.store, sub['id'], now)
    second = ARTICLE + '/second'
    private.web.lookup.return_value = {'state': 'ready', 'sources': [{'url': ARTICLE}, {'url': second}]}
    private.reading.reader.read.side_effect = [page(state='unavailable', text=''), page(url=second)]
    assert asyncio.run(private.reading.tick(config))['state'] == 'saved'
    assert private.reading.reader.read.await_count == 2 and query.await_count == 1
    assert second in private.reading.store.reference(ROLE)


@pytest.mark.parametrize('pause_kind', ['config', 'desktop_busy'])
def test_pause_while_reading_prevents_next_page_and_model(tmp_path, pause_kind):
    private, _, query, _, _, config, now = reading_fixture(tmp_path)
    sub = subscription(private.reading.store)
    due(private.reading.store, sub['id'], now)
    private.web.lookup.return_value = {'state': 'ready', 'sources': [{'url': ARTICLE}, {'url': ARTICLE + '/second'}]}
    idle = True
    async def read(_):
        nonlocal idle
        if pause_kind == 'config': config.update(enabled=False, group_enabled=False)
        else: idle = False
        return page(state='unavailable', text='')
    async def idle_check(): return idle
    private.reading.reader.read.side_effect = read
    result = asyncio.run(private.reading.tick(config, current_config=lambda: config, idle_check=idle_check))
    assert result['state'] == 'cancelled'
    private.reading.reader.read.assert_awaited_once()
    query.assert_not_awaited()
