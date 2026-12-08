"""Bounded post images as transient evidence for the existing reply model."""
import asyncio
from hashlib import sha256
from functools import partial
import http.client
import ipaddress
import socket
from urllib.parse import urljoin,urlsplit

import httpx

from server.qq_http_reader import fetch_public_image, public_url
from server.qq_media import MAX_INPUT_BYTES,visual_image
from server.qq_diagnostics import measure

MAX_IMAGES=64
TOTAL_BYTES=96*1024*1024
MAX_ENCODED_BYTES=24*1024*1024
POST_UPLOAD_PATHS=('/bbs/','/web/bbs/')
POST_IMAGE_PATHS={
    'imgheybox1.max-c.com':POST_UPLOAD_PATHS,
    'imgheybox.max-c.com':(*POST_UPLOAD_PATHS,'/gameimg/steam_item_assets/','/oa/'),
    'heyboxbj.max-c.com':('/gameimg/steam_item_assets/',),
}
BILIBILI_IMAGE_PATHS={'i0.hdslb.com':('/bfs/new_dyn/',)}


def post_image_url(value,*,platform='heybox'):
    url=public_url(value);parsed=urlsplit(url)
    # Fixed CDN paths observed in gallery and rich-article DOM; never arbitrary image URLs.
    paths=(BILIBILI_IMAGE_PATHS if platform=='bilibili' else POST_IMAGE_PATHS).get(parsed.hostname)
    if not paths or not parsed.path.startswith(paths):
        raise ValueError('不支持的帖子图片来源')
    return url


async def download_post_image(url,*,max_bytes=MAX_INPUT_BYTES,platform='heybox'):
    referer='https://www.bilibili.com/' if platform=='bilibili' else 'https://www.xiaoheihe.cn/'
    async with httpx.AsyncClient(timeout=httpx.Timeout(8,connect=4),follow_redirects=False,
            headers={'User-Agent':'Mozilla/5.0','Referer':referer}) as client:
        for _ in range(3):
            url=post_image_url(url,platform=platform)
            addresses=await asyncio.get_running_loop().getaddrinfo(urlsplit(url).hostname,443,type=socket.SOCK_STREAM)
            if not addresses or any(not ipaddress.ip_address(row[4][0]).is_global for row in addresses):
                raise ValueError('图片地址不是公网地址')
            async with client.stream('GET',url) as response:
                if response.is_redirect:
                    url=urljoin(url,response.headers.get('location',''));continue
                response.raise_for_status()
                if response.headers.get('content-type','').split(';')[0].lower() not in ('image/jpeg','image/png','image/webp','image/gif'):
                    raise ValueError('图片响应格式不支持')
                raw=bytearray()
                async for chunk in response.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw)>max_bytes:raise ValueError('图片超过本次大小限制')
                return bytes(raw)
    raise ValueError('图片重定向过多')


def gallery_asset_keys(sources,*,platform='heybox'):
    keys = {}
    for source in sources:
        try:
            parsed = urlsplit(post_image_url(source['url'],platform=platform))
        except ValueError:
            continue
        # CDN query parameters can change without changing the image in the post.
        keys[str(source['index'])] = sha256((parsed.hostname + parsed.path).encode()).hexdigest()[:24]
    return keys


def missing_gallery_indices(basis):
    return [n for n in range(1, min(basis['total'], MAX_IMAGES) + 1) if n not in basis['covered']]


async def attach_post_images(result,*,enabled=False,downloader=None,image_limit=MAX_IMAGES,timeout=60,gallery_retry=None):
    """Consume only Host-extracted article images; never follow model-produced URLs."""
    from server.qq_public_reader import bilibili_post_target,public_fetch_target
    platform='bilibili' if bilibili_post_target(result.get('url','')) else 'heybox'
    result=dict(result);sources=result.pop('_image_sources',[])
    basis = None
    if gallery_retry or (result.get('kind') == 'article' and result.get('image_count') and sources):
        url = public_fetch_target(result['url']) if result.get('url') else ''
        keys = gallery_asset_keys(sources,platform=platform)
        basis = gallery_retry or {'url': url, 'total': result['image_count'], 'covered': [], 'asset_keys': keys}
        result['_gallery_basis'] = basis
        if gallery_retry:
            requested = missing_gallery_indices(basis)[:image_limit]
            result['gallery_retry'] = {'requested': requested, 'status': 'unavailable'}
            if not basis['asset_keys']:
                result['gallery_retry']['positions_only'] = True
            if result.get('state') != 'ready':
                return result
            changed = (url != basis['url'] or result.get('image_count') != basis['total']
                       or any(key in keys and keys[key] != digest for key,digest in basis['asset_keys'].items()))
            if changed:
                result['gallery_retry']['status'] = 'changed'
                return result
            sources = [source for source in sources if source['index'] in requested]
            result['gallery_retry']['status'] = 'not_obtained'
            basis = {**basis, 'asset_keys': {**basis['asset_keys'], **keys}}
            result['_gallery_basis'] = basis
    sources=sources[:image_limit]
    if not sources:return result
    processing=dict(result.get('_processing') or {})
    result['_processing']=processing
    processing.update(image_discovered=result.get('image_count',len(sources)),image_downloaded=0,image_prepared=0)
    result.update(image_indices=[],image_failed_indices=[],images_read=False,image_state='disabled')
    if not enabled or result.get('state')!='ready':return result
    download=downloader or partial(download_post_image,platform=platform)
    frames=[];indices=[];total=0;encoded=0;limit='';failures={}
    try:
        async with asyncio.timeout(timeout):
            for source in sources:
                index=source['index']
                stage='source_rejected' if source.get('url') else 'source_pending'
                try:
                    url=post_image_url(source['url'],platform=platform)
                    stage='download_failed'
                    with measure(processing, 'download_ms'):
                        data=await download(url,max_bytes=min(MAX_INPUT_BYTES,TOTAL_BYTES-total))
                    total+=len(data);processing['image_downloaded']+=1
                    if total>TOTAL_BYTES:raise ValueError('帖子图片合计超过96 MB')
                    stage='decode_failed'
                    with measure(processing, 'decode_ms'):
                        frame=(await asyncio.to_thread(visual_image,data))['frame']
                    if encoded+len(frame['dataBase64'])>MAX_ENCODED_BYTES:
                        limit='图片请求容量已达24 MB';break
                    encoded+=len(frame['dataBase64'])
                    frames.append(frame);indices.append(index)
                except (ValueError,OSError,httpx.HTTPError) as error:
                    if isinstance(error,httpx.HTTPStatusError):stage='download_http_error'
                    elif isinstance(error,httpx.TimeoutException):stage='download_timeout'
                    failures[stage]=failures.get(stage,0)+1
                if total>=TOTAL_BYTES:limit='图片下载总量已达96 MB';break
    except TimeoutError:limit=f'图片下载超过{timeout}秒'
    if not gallery_retry and result.get('image_count',0)>image_limit and not limit:limit=f'单次图片容量为{image_limit}张'
    failed=[s['index'] for s in sources if s['index'] not in indices]
    processing['image_prepared']=len(frames)
    result.update(image_indices=indices,image_failed_indices=failed,images_read=bool(frames),image_failure_counts=failures,
        image_limit_reason=limit,image_state='partial' if frames and (failed or len(indices)<result['image_count']) else 'ready' if frames else 'unavailable')
    if frames:
        label='B 站动态配图' if platform=='bilibili' else '小黑盒帖子图片'
        result['visual']={'reason':'attachment','scope':'user_image',
            'attachment':{'name':label+'：第'+','.join(map(str,indices))+'张（共'+str(result['image_count'])+'张；动图仅首帧）'},'frames':frames}
        if basis:
            result['_gallery_basis'] = {**basis, 'covered': sorted(set(basis['covered']).union(indices))}
        if gallery_retry:
            result['gallery_retry']['status'] = 'obtained'
    return result


async def comparison_picture(page, *, timeout):
    """Get one verifiable public picture from a page the planner already selected."""
    try:
        async with asyncio.timeout(timeout):
            for url in page.get('_comparison_sources',[])[:2]:
                try:
                    data=await fetch_public_image(url)
                    return (await asyncio.to_thread(visual_image,data,frame_limit=1))['frame']
                except (ValueError,OSError,http.client.HTTPException):
                    continue
    except TimeoutError:
        pass
    return None


def image_coverage(result):
    if not result.get('image_count'):return ''
    count=result['image_count'];indices=result.get('image_indices',[])
    labels={'source_pending':'图片地址尚未加载','source_rejected':'图片来源路径不受支持','download_failed':'图片下载或响应检查失败',
        'download_http_error':'图片服务器返回错误','download_timeout':'图片下载超时','decode_failed':'图片处理失败'}
    details='；'.join(str(n)+'张'+labels[key] for key,n in result.get('image_failure_counts',{}).items() if key in labels and n)
    if indices:
        coverage=('图片范围：已提供全部'+str(count)+'张图片；动图仅看首帧。' if len(indices)==count else
            '图片范围：已提供第'+'、'.join(map(str,indices))+'张／共'+str(count)+'张；其余图片未读取。')
        return coverage+('（'+details+'）' if details else '')+('（'+result['image_limit_reason']+'）' if result.get('image_limit_reason') else '')
    reason='图片识别开关未开启' if result.get('image_state')=='disabled' else details or '图片未取得或未送入识图模型'
    return '图片范围：共'+str(count)+'张，'+reason+'，本次仅有文字。'


def gallery_read_facts(result):
    """Record gallery coverage without retaining image files or URLs."""
    count = result.get('image_count')
    if result.get('kind') != 'article' or not count:
        return {}
    visual = (result.get('visual') or {}) if result['state'] == 'ready' else {}
    facts = {'total': count, 'attached_indices': result.get('image_indices', [])[:len(visual.get('frames') or [])]}
    downloaded = (result.get('_processing') or {}).get('image_downloaded')
    if type(downloaded) is int:
        facts['downloaded'] = downloaded
    if result.get('image_failure_counts'):
        facts['failures'] = result['image_failure_counts']
    if result.get('image_limit_reason'):
        facts['limit'] = result['image_limit_reason']
    if result.get('image_state') == 'disabled':
        facts['download_skipped'] = True
    return facts


def keep_image_reply(result,private,turn,config,*,group=None):
    """Recheck the corresponding image and reading switches across reply awaits."""
    if not result or not result.get('images_read'):return True
    provider=group.config if group else private.config_provider
    current=provider() if provider else config
    if (current.get('group_receive_images' if group else 'receive_images',False if group else True)
            and private.reading.store.settings(turn['character_id'])['link_enabled']):return True
    from contextlib import closing
    store=group.store if group else private.store
    table='qq_group_turns' if group else 'qq_turns'
    with closing(store.connect()) as db,db:
        db.execute(f"UPDATE {table} SET state='cancelled',error='page_image_permission_changed' WHERE id=? AND state='generating'",(turn['id'],))
    return False
