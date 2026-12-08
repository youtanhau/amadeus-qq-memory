"""A user-operated Heybox verification window and site-scoped local session."""
import asyncio
import json
import os
import re
from pathlib import Path
import socket
import ipaddress
import time
import uuid
from urllib.parse import urlsplit,parse_qs,urlunsplit

from server.qq_heybox_render import POST_HOSTS,render_target,render_heybox_post,browser_proxy,extract_rendered_post
from server.qq_http_reader import public_url


def verification_target(value):
    if not isinstance(value,str):raise ValueError('请填写小黑盒帖子链接')
    from server.qq_public_reader import public_fetch_target
    url=public_fetch_target(value.strip())
    url=render_target(url);p=urlsplit(url)
    return urlunsplit(('https',p.hostname,p.path.rstrip('/'),'',''))


def site_state(value):
    """Never copy other websites' cookies or storage into the read-only worker."""
    if not isinstance(value,dict):raise ValueError('验证会话格式无效')
    cookies=[c for c in value.get('cookies',[]) if isinstance(c,dict)
        and isinstance(c.get('domain'),str) and c['domain'].lstrip('.') in POST_HOSTS]
    origins=[]
    for row in value.get('origins',[]):
        if not isinstance(row,dict):continue
        p=urlsplit(row.get('origin',''))
        if p.scheme=='https' and p.hostname in POST_HOSTS and p.netloc==p.hostname:
            origins.append({'origin':row['origin'],'localStorage':row.get('localStorage',[])})
    return {'cookies':cookies,'origins':origins}


def visible_browser_options():
    # The installed headless shell cannot display a human verification window.
    if os.name=='nt':
        for root in (os.environ.get('ProgramFiles(x86)'),os.environ.get('ProgramFiles')):
            if root:
                executable=Path(root)/'Microsoft/Edge/Application/msedge.exe'
                if executable.is_file():return {'executable_path':str(executable)}
    return {}  # Playwright's full Chromium, when installed.


class HeyboxSession:
    def __init__(self,root,*,renderer=None):
        self.root=Path(root);self.path=self.root/'session.json'
        self.renderer=renderer or render_heybox_post
        self.task=None;self.commands=None;self.window='closed';self.error='';self.target='';self.last_blocked=''

    def snapshot(self):
        if not self.path.exists():return None
        if self.path.stat().st_size>1_000_000:raise ValueError('验证会话文件过大，请清除后重新验证')
        value=json.loads(self.path.read_text(encoding='utf-8'))
        if not isinstance(value,dict) or not isinstance(value.get('revision'),str):raise ValueError('验证会话损坏，请清除后重新验证')
        value['storage_state']=site_state(value['storage_state'])
        return value

    def active(self):return self.task is not None and not self.task.done()

    def status(self):
        try:
            saved=self.snapshot();invalid=False
        except (ValueError,KeyError,TypeError,OSError):saved=None;invalid=True
        return {'available':True,'window':self.window if self.active() else 'closed',
            'saved':saved is not None,'saved_at':saved.get('saved_at') if saved else None,
            'saved_post':saved.get('post_url','') if saved else '',
            'target':self.target or self.last_blocked,'invalid':invalid,'error':self.error}

    def save(self,storage,url,user_agent=''):
        value={'revision':uuid.uuid4().hex,'saved_at':time.time(),'post_url':verification_target(url),
            'storage_state':site_state(storage),'user_agent':user_agent[:512]}
        raw=json.dumps(value,ensure_ascii=False)
        if len(raw.encode('utf-8'))>1_000_000:raise ValueError('验证会话过大，未保存')
        self.root.mkdir(parents=True,exist_ok=True)
        temporary=self.root/('session-'+uuid.uuid4().hex+'.tmp')
        try:temporary.write_text(raw,encoding='utf-8');temporary.replace(self.path)
        finally:temporary.unlink(missing_ok=True)

    def clear(self):
        if self.active():raise ValueError('请先关闭验证窗口，再清除会话')
        self.path.unlink(missing_ok=True);self.error=''
        return self.status()

    async def render(self,url):
        if self.active():return {'state':'unavailable','render_reason':'verification_in_progress'}
        try:saved=self.snapshot()
        except (ValueError,KeyError,TypeError,OSError):return {'state':'unavailable','render_reason':'verification_session_invalid'}
        result=await self.renderer(url,**({'storage_state':saved['storage_state'],'user_agent':saved.get('user_agent',''),
            'browser_options':visible_browser_options()} if saved else {}))
        try:current=self.snapshot()
        except (ValueError,KeyError,TypeError,OSError):current=None
        if (saved or {}).get('revision')!=(current or {}).get('revision'):
            return {'state':'unavailable','render_reason':'verification_session_changed'}
        if result.get('render_reason')=='verification_required':self.last_blocked=verification_target(url)
        return result

    async def open(self,url):
        target=verification_target(url or self.last_blocked)
        if self.active():raise ValueError('验证窗口已打开，请先在该窗口完成验证或关闭它')
        self.window='opening';self.error='';self.target=target;self.commands=asyncio.Queue()
        self.task=asyncio.create_task(self.run_window(target))
        return self.status()

    def command(self,operation):
        if not self.active():raise ValueError('验证窗口未打开')
        if operation=='save' and self.window!='open':raise ValueError('请等待验证窗口加载')
        if operation=='save':self.window='saving'
        self.commands.put_nowait(operation)
        return self.status()

    async def run_window(self,target):
        from playwright.async_api import async_playwright
        try:
            async with asyncio.timeout(900),async_playwright() as manager:
                browser=await manager.chromium.launch(headless=False,proxy=browser_proxy(),**visible_browser_options())
                try:
                    saved=self.snapshot()
                    context=await browser.new_context(service_workers='block',accept_downloads=False,permissions=[],locale='zh-CN',
                        **({'storage_state':saved['storage_state']} if saved else {}))
                    page=await context.new_page();checked=set()
                    async def route(route):
                        request=route.request
                        try:
                            # Only the human window permits interactive challenge requests.
                            # Worker rendering retains its fixed GET/HEAD/domain restrictions.
                            url=public_url(request.url);host=urlsplit(url).hostname
                            if request.method not in ('GET','HEAD','POST','OPTIONS'):raise ValueError()
                            if request.is_navigation_request() and request.frame==page.main_frame and verification_target(url)!=target:raise ValueError()
                            if host not in checked:
                                addresses=await asyncio.get_running_loop().getaddrinfo(host,443,type=socket.SOCK_STREAM)
                                if not addresses or any(not ipaddress.ip_address(row[4][0]).is_global for row in addresses):raise ValueError()
                                checked.add(host)
                            await route.continue_()
                        except (ValueError,OSError):await route.abort()
                    await context.route('**/*',route)
                    await context.route_web_socket('**/*',lambda ws:ws.close())
                    async def close_popup(popup):
                        if popup!=page:await popup.close()
                    context.on('page',close_popup)
                    await page.goto(target,wait_until='domcontentloaded',timeout=30000)
                    self.window='open'
                    while browser.is_connected() and not page.is_closed():
                        try:operation=await asyncio.wait_for(self.commands.get(),1)
                        except TimeoutError:continue
                        if operation=='close':return
                        if operation=='save':
                            html=await page.content()
                            if len(html.encode('utf-8'))>2_000_000:raise ValueError('页面超过2 MB，未保存会话')
                            if verification_target(page.url)!=target or not extract_rendered_post(html,target):
                                self.error='尚未看到帖子正文。请手动完成安全验证并确认正文出现后，再保存。';self.window='open';continue
                            self.save(await context.storage_state(),target,await page.evaluate('navigator.userAgent'));self.error='';return
                finally:await browser.close()
        except asyncio.CancelledError:raise
        except TimeoutError:self.error='验证窗口已超时关闭，未保存新会话'
        except Exception as error:self.error=str(error) if isinstance(error,ValueError) else '验证窗口未能打开或已关闭；未保存新会话'
        finally:self.window='closed'
