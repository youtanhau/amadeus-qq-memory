"""Bounded public Bilibili captions; no login, browser cookies or danmaku."""
import asyncio
import json
import math
import re
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

import httpx

MAX_TEXT_CHARS = 4000
MAX_CUES = 200
MAX_SUBTITLE_TRACKS = 2
MAX_SEGMENT_SECONDS = 120
TEXT_SOURCE_CONTRACT = '''
Use the evidence kind to name the text source. Only `subtitles` means a platform
caption track. Text visible in the sampled frames can be described as on-screen
text or lyrics. `local_asr` is automatic transcription of an audio excerpt.
Report the spoken language only from independent evidence. The characters in
an automatic transcript can come from recognition errors. If the transcript
is garbled, rely on the sampled frames and explain the uncertainty if it matters.
'''


def caption_url(value):
    if isinstance(value,str) and value.startswith('//'):value='https:'+value
    if not isinstance(value,str) or len(value)>8192 or re.search(r'[\s\\\x00-\x1f]',value):raise ValueError('字幕地址无效')
    p=urlsplit(value)
    if (p.scheme!='https' or not p.hostname or not p.hostname.endswith('.hdslb.com')
            or not p.path.startswith('/bfs/') or p.username is not None or p.password is not None or p.port not in (None,443)):
        raise ValueError('字幕不是受支持的公开B站地址')
    return value


async def fetch_json(url):
    api=urlsplit(url).hostname=='api.bilibili.com'
    async with asyncio.timeout(20):
        async with httpx.AsyncClient(timeout=10,follow_redirects=False,headers={
                'Referer':'https://www.bilibili.com/','User-Agent':'Mozilla/5.0'}) as client:
            for _ in range(4):
                if api:
                    p=urlsplit(url)
                    if p.scheme!='https' or p.netloc!='api.bilibili.com' or p.path not in ('/x/web-interface/view','/x/player/wbi/v2'):
                        raise ValueError('字幕接口重定向无效')
                else:url=caption_url(url)
                async with client.stream('GET',url) as response:
                    if response.is_redirect:
                        url=urljoin(url,response.headers.get('location',''));continue
                    response.raise_for_status();body=bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body)>1_000_000:raise ValueError('字幕响应超过1MB')
                    return json.loads(body)
    raise ValueError('字幕重定向过多')


def valid_subtitle_window(start, end):
    return (type(start) in (int, float) and type(end) in (int, float)
            and 0 <= start < end < math.inf and end-start <= MAX_SEGMENT_SECONDS)


def bounded_cues(body,duration,*,kind='subtitles',language='',automatic=False,window=None):
    if not isinstance(body,list):raise ValueError('字幕内容无效')
    cues=[];used=0;truncated=False
    for item in body:
        if not isinstance(item,dict):continue
        start,end,text=item.get('from'),item.get('to'),item.get('content')
        if (type(start) not in (int,float) or type(end) not in (int,float)
                or not 0<=start<end<math.inf
                or start>=duration or not isinstance(text,str)):
            continue
        if window and (end<=window[0] or start>=window[1]):continue
        text=' '.join(text.split())
        if not text:continue
        if len(cues)>=MAX_CUES or used>=MAX_TEXT_CHARS:truncated=True;break
        limit=MAX_TEXT_CHARS-used
        if len(text)>limit:text=text[:limit];truncated=True
        cues.append({'start':start,'end':min(end,duration),'text':text});used+=len(text)
    cues.sort(key=lambda cue:cue['start'])
    if not cues:return {'state':'empty','kind':kind,'cues':[],
        'reason':'这一段没有可用的时间轴字幕' if window else '没有可用的时间轴字幕'}
    return {'state':'ready','kind':kind,'language':language[:30],'automatic':automatic,
            'truncated':truncated,'cues':cues}


def basis(value):
    if not value or value.get('state')!='ready':return {}
    cues=value['cues']
    return {'kind':value['kind'],'language':value.get('language',''),
            'automatic':value.get('automatic',False),'truncated':value.get('truncated',False),'excerpt':value.get('excerpt',False),
            'cue_count':len(cues),'start':min(cue['start'] for cue in cues),'end':max(cue['end'] for cue in cues)}


class BiliSubtitles:
    def __init__(self,fetch=None):self.fetch=fetch or fetch_json

    async def read_tracks(self, tracks, duration, *, window=None):
        def rank(track):
            lang=track['lan'].lower().removeprefix('ai-')
            return (0 if lang.startswith('zh') else 1 if lang.startswith('ja') else 2 if lang.startswith('en') else 3,
                    track['lan'].startswith('ai-'),track['lan'])

        attempted=set()
        result={'state':'unavailable','kind':'subtitles','cues':[],'reason':'字幕读取失败或受平台限制，未读取'}
        for track in sorted(tracks,key=rank):
            if len(attempted)>=MAX_SUBTITLE_TRACKS:
                break
            try:
                url=caption_url(track['subtitle_url'])
            except ValueError:
                continue
            if url in attempted:
                continue
            attempted.add(url)
            try:
                captions=await self.fetch(url)
                result=bounded_cues(captions.get('body') if isinstance(captions,dict) else None,duration,
                                    language=track['lan'],automatic=track['lan'].startswith('ai-'),window=window)
            except httpx.HTTPStatusError as error:
                # Other statuses include access restrictions and rate limits.
                if error.response.status_code not in (404, 410):
                    raise
                continue
            if result['state']=='ready':
                return result
        return result

    async def read(self,url,duration=None,*,window=None):
        from server.qq_video import bili_url
        url=bili_url(url);p=urlsplit(url);video=p.path.rstrip('/').split('/')[-1]
        query={'bvid':video} if video.startswith('BV') else {'aid':video[2:]}
        empty={'state':'unavailable','kind':'subtitles','cues':[]}
        segment={}
        if window is not None:
            if not valid_subtitle_window(*window):
                return {**empty,'state':'invalid','reason':'请给出有效的起止时间，单次最多两分钟'}
            segment['window']=list(window)
        try:
            async with asyncio.timeout(35):
                view=await self.fetch('https://api.bilibili.com/x/web-interface/view?'+urlencode(query))
                data=view.get('data') if isinstance(view,dict) else None
                if not isinstance(data,dict):raise ValueError('视频信息不可读')
                pages=data.get('pages',[]);part=int(parse_qs(p.query).get('p',['1'])[0])
                if not isinstance(pages,list) or not 1<=part<=len(pages):raise ValueError('分P不存在')
                selected=pages[part-1]
                cid,aid=selected.get('cid'),data.get('aid')
                if type(cid) is not int or cid<=0 or type(aid) is not int or aid<=0:raise ValueError('视频编号无效')
                if window is not None:
                    start,end=window
                    length=selected.get('duration')
                    if type(length) in (int,float) and 0<length<math.inf:
                        duration=length
                        segment['duration']=length
                        if start>=length:
                            return {**empty,**segment,'state':'empty','reason':'起点已超过这一分P的时长'}
                        window=(start,min(end,length))
                    segment['effective_window']=list(window)
                    title=data.get('title')
                    if isinstance(title,str):segment['title']=title[:200]
                player=await self.fetch('https://api.bilibili.com/x/player/wbi/v2?'+urlencode({'aid':aid,'cid':cid}))
                data=player.get('data') if isinstance(player,dict) else None
                if not isinstance(data,dict):raise ValueError('字幕信息不可读')
                tracks=(data.get('subtitle') or {}).get('subtitles',[])
                tracks=[track for track in tracks if isinstance(track,dict) and isinstance(track.get('lan'),str) and track.get('subtitle_url')]
                if not tracks:
                    return {**empty,**segment,'state':'unavailable' if data.get('need_login_subtitle') else 'empty',
                            'reason':'字幕需要平台登录，未读取' if data.get('need_login_subtitle') else '平台未返回可用字幕'}
                text=await self.read_tracks(tracks,duration if duration is not None else math.inf,window=window)
                return {**text,**segment}
        except (ValueError,TypeError,AttributeError,IndexError,OSError,TimeoutError,httpx.HTTPError):
            return {**empty,**segment,'reason':'字幕读取失败或受平台限制，未读取'}
