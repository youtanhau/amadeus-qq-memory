"""Read a public Heybox post using only the optional dedicated verification state."""
import asyncio
import ipaddress
import re
import socket
from urllib.parse import urljoin,urlsplit,unquote,parse_qs
from urllib.request import getproxies

from bs4 import BeautifulSoup
from server.qq_http_reader import public_url
from server.qq_diagnostics import measure

POST_HOSTS={'www.xiaoheihe.cn','xiaoheihe.cn','api.xiaoheihe.cn'}
RESOURCE_HOSTS=POST_HOSTS|{'static.max-c.com'}
POST_IMAGE_SELECTORS='.hb-bbs-post .post__content .hb-article img.img-item, .hb-bbs-image-text .header-image__item-image img'
HAS_IMAGE_ADDRESS="image => ['src','data-src','data-original'].some(key=>/^(?:https:)?\\/\\//i.test(image.getAttribute(key)||''))"

def render_target(url):
    url=public_url(url);parsed=urlsplit(url)
    if parsed.hostname not in POST_HOSTS or not re.fullmatch(r'/app/bbs/link/[A-Za-z0-9_-]{1,80}/?',parsed.path):
        raise ValueError('仅渲染小黑盒公开帖子')
    return url

def resource_allowed(url,method,resource_type):
    try:parsed=urlsplit(public_url(url))
    except ValueError:return False
    if resource_type=='document':
        try:render_target(url)
        except ValueError:return False
    return (method in ('GET','HEAD') and parsed.hostname in RESOURCE_HOSTS
        and resource_type not in ('image','media','font'))

def post_image_address(image,post_url):
    from server.qq_page_images import post_image_url
    if image is not None:
        for key in ('src','data-src','data-original'):
            value=image.get(key,'').strip()
            if not value:continue
            try:return post_image_url(urljoin(post_url,value))
            except ValueError:continue
    return ''


def extract_rendered_post(html,url,*,fallback=True):
    render_target(url)
    soup=BeautifulSoup(html,'html.parser');root=soup.select_one('.hb-bbs-image-text');games=[];pending=0
    if root is not None:
        content=root.select_one('.image-text__content');title=root.select_one('.section-title__content')
        pictures=[post_image_address(image,url) for image in root.select('.header-image__item-image img')]
    else:
        root=soup.select_one('.hb-bbs-post')
        content=root.select_one('.post__content .hb-article') if root else None
        title=root.select_one('.section-title__content') if root else None
        pictures=[]
        if content:
            for item in content.select('.com-game-card,img.img-item'):
                image=item.select_one('img.game-img') if 'com-game-card' in item.get('class',[]) else item
                pictures.append(post_image_address(image,url))
            for card in content.select('.com-game-card'):
                name=card.select_one('.game-info .line-1')
                name=name.get_text(' ',strip=True) if name else ''
                if not name or not post_image_address(card.select_one('img.game-img'),url):pending+=1
                if name and name not in games:games.append(name[:150])
                card.replace_with('\n'+name+'\n')  # Prices, sales counters and platform icons are UI, not article prose.
    if root is not None:
        if content is None or title is None:return None
        text=content.get_text('\n',strip=True);name=title.get_text(' ',strip=True)
        images=len(pictures)
        if not name or not (text or any(pictures)):return None
        image_only=not text
        if images:text+='\n\n【图集】本帖有'+str(images)+'张图片。'
        from server.qq_page_images import MAX_IMAGES
        return {'title':name[:200],'text':text[:9000],'kind':'article','rendered':True,
            'image_count':images,'images_read':False,'truncated':len(text)>9000,
            **({'image_only':True} if image_only else {}),
            **({'game_titles':games[:64]} if games else {}),
            **({'game_cards_pending':pending} if pending else {}),
            '_image_sources':[{'index':i+1,'url':src} for i,src in enumerate(pictures[:MAX_IMAGES])]}
    if not fallback:return None
    from server.qq_public_reader import extract_page
    result=extract_page(html,url)
    return {**result,'rendered':True} if result['text'] and result['title'] else None

def browser_proxy():
    proxies=getproxies();value=proxies.get('https') or proxies.get('http') or proxies.get('all')
    if not value:return None
    parsed=urlsplit(value)
    proxy={'server':f'{parsed.scheme}://{parsed.hostname}'+(f':{parsed.port}' if parsed.port else '')}
    if parsed.username is not None:proxy.update(username=unquote(parsed.username),password=unquote(parsed.password or ''))
    return proxy


async def requires_verification(response,post_url):
    """Recognize the platform's own result for this exact post, not HTTP status."""
    parsed=urlsplit(response.url)
    if (parsed.scheme!='https' or parsed.hostname!='api.xiaoheihe.cn'
            or parsed.path!='/bbs/app/link/tree' or response.request.method!='GET'
            or parse_qs(parsed.query).get('link_id')!=[urlsplit(post_url).path.rstrip('/').rsplit('/',1)[-1]]):return False
    try:data=await response.json()
    except (ValueError,TypeError):return False
    return isinstance(data,dict) and data.get('status')=='show_captcha'


async def wait_for_article(page,verification):
    """Stop waiting when the site explicitly requires a human safety check."""
    from playwright.async_api import TimeoutError as BrowserTimeout
    article=asyncio.create_task(page.wait_for_function("""selector => {
        const hasAddress="""+HAS_IMAGE_ADDRESS+""";
        const hasImages=[...document.querySelectorAll(selector)].some(hasAddress);
        const rich=document.querySelector('.hb-bbs-post .post__content .hb-article');
        const title=document.querySelector('.hb-bbs-image-text .section-title__content,.hb-bbs-post .section-title__content');
        const readyGallery=hasImages && !!title?.innerText.trim();
        if(rich) return (!!rich.innerText.trim() || readyGallery) && [...rich.querySelectorAll('.com-game-card')].every(card=>{
            const cover=card.querySelector('img.game-img');
            return card.querySelector('.game-info .line-1')?.innerText.trim() && cover && hasAddress(cover);
        });
        return readyGallery || [...document.querySelectorAll('.image-text__content,article,.article-content,.read-article-holder')].some(el=>el.innerText.trim());
    }""",arg=POST_IMAGE_SELECTORS,timeout=12000))
    blocked=asyncio.create_task(verification.wait())
    try:
        await asyncio.wait([article,blocked],return_when=asyncio.FIRST_COMPLETED)
        if verification.is_set():return False
        try:await article
        except BrowserTimeout:pass
        return True
    finally:
        for task in (article,blocked):
            if not task.done():task.cancel()
        await asyncio.gather(article,blocked,return_exceptions=True)

async def prepare_article_images(page,*,budget=6):
    """Reveal existing article images so the site's lazy loader supplies their src."""
    if budget<=0:return
    from playwright.async_api import TimeoutError as BrowserTimeout
    from server.qq_page_images import MAX_IMAGES
    try:
        async with asyncio.timeout(budget):
            await page.evaluate('''async ({selector,max}) => {
                const hasAddress='''+HAS_IMAGE_ADDRESS+''';
                const images=[...document.querySelectorAll(selector)].slice(0,max);
                const pending=images.filter(image=>!hasAddress(image));
                for(const image of pending){
                    image.scrollIntoView({block:'center',inline:'nearest'});
                    await new Promise(requestAnimationFrame);
                    await new Promise(requestAnimationFrame);
                }
            }''',{'selector':POST_IMAGE_SELECTORS,'max':MAX_IMAGES})
            await page.wait_for_function('''({selector,max}) => [...document.querySelectorAll(selector)].slice(0,max).every('''+HAS_IMAGE_ADDRESS+''')''',
                arg={'selector':POST_IMAGE_SELECTORS,'max':MAX_IMAGES},timeout=1500)
    except (TimeoutError,BrowserTimeout):pass  # Keep available prose and exact partial image positions.


async def render_heybox_post(url,*,storage_state=None,user_agent='',browser_options=None):
    processing = {}
    url=render_target(url)
    from playwright.async_api import async_playwright,Error as BrowserError
    async with asyncio.timeout(35) as deadline:
        async with async_playwright() as manager:
            browser=await manager.chromium.launch(headless=True,proxy=browser_proxy(),**(browser_options or {}))
            try:
                context=await browser.new_context(service_workers='block',accept_downloads=False,permissions=[],locale='zh-CN',
                    **({'storage_state':storage_state} if storage_state is not None else {}),
                    **({'user_agent':user_agent} if user_agent else {}))
                checked=set()
                async def route(route):
                    request=route.request
                    if not resource_allowed(request.url,request.method,request.resource_type):await route.abort();return
                    host=urlsplit(request.url).hostname
                    try:
                        if host not in checked:
                            addresses=await asyncio.get_running_loop().getaddrinfo(host,443,type=socket.SOCK_STREAM)
                            if not addresses or any(not ipaddress.ip_address(row[4][0]).is_global for row in addresses):await route.abort();return
                            checked.add(host)
                        await route.continue_()
                    except (OSError,ValueError):await route.abort()
                await context.route('**/*',route)
                await context.route_web_socket('**/*',lambda ws:ws.close())
                page=await context.new_page()
                verification=asyncio.Event()
                async def inspect_response(response):
                    try:
                        if await requires_verification(response,url):verification.set()
                    except BrowserError:pass  # The temporary page may close before an unrelated response body.
                page.on('response',inspect_response)
                async def close_popup(popup):
                    if popup!=page:await popup.close()
                context.on('page',close_popup)
                with measure(processing, 'navigation_ms'):
                    await page.goto(url,wait_until='domcontentloaded',timeout=20000)
                with measure(processing, 'dynamic_wait_ms'):
                    available = await wait_for_article(page,verification)
                if not available:
                    return {'state':'unavailable','render_reason':'verification_required','platform_status':'show_captcha','_processing':processing}
                with measure(processing, 'lazy_images_ms'):
                    await prepare_article_images(page,budget=min(6,max(0,deadline.when()-asyncio.get_running_loop().time()-1)))
                with measure(processing, 'render_extract_ms'):
                    final=render_target(page.url);html=await page.content()
                    if verification.is_set():
                        return {'state':'unavailable','render_reason':'verification_required','platform_status':'show_captcha','_processing':processing}
                    if len(html.encode('utf-8'))>2_000_000:raise ValueError('渲染网页超过2 MB限制')
                    result=extract_rendered_post(html,final)
                if not result:return {'state':'unavailable','render_reason':'dynamic_no_article','_processing':processing}
                return {**result,'url':final,'state':'ready','_processing':processing}
            finally:await browser.close()
