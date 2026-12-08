"""Bounded public platform context. No cookies, login, pagination or arbitrary endpoints."""
import re
from urllib.parse import urlsplit
import httpx
from server.qq_public_reader import page_url,HOSTS
from server.qq_web import sources

async def api_json(client,path,params):
 try:
  async with client.stream('GET','https://api.bilibili.com'+path,params=params) as response:
   response.raise_for_status();data=bytearray()
   async for part in response.aiter_bytes():
    data.extend(part)
    if len(data)>262144:return None
  import json
  value=json.loads(data)
  return value.get('data') if isinstance(value,dict) and value.get('code')==0 else None
 except (ValueError,OSError,httpx.HTTPError,TimeoutError):return None

async def bilibili_context(url):
 url=page_url(url);p=urlsplit(url)
 match=re.fullmatch(r'/video/(BV[0-9A-Za-z]+|av[0-9]+)/?',p.path)
 if HOSTS[p.hostname]!='bilibili' or not match:return None
 vid=match[1];params={'bvid':vid} if vid.startswith('BV') else {'aid':int(vid[2:])}
 async with httpx.AsyncClient(timeout=8,follow_redirects=False,headers={'User-Agent':'Mozilla/5.0 AmadeusPublicReader/1.0','Referer':'https://www.bilibili.com/'}) as client:
  info=await api_json(client,'/x/web-interface/view',params)
  tags=await api_json(client,'/x/tag/archive/tags',params)
  aid=info.get('aid') if isinstance(info,dict) else params.get('aid')
  comments=await api_json(client,'/x/v2/reply',{'type':1,'oid':aid,'pn':1,'ps':3,'sort':2}) if type(aid) is int and aid>0 else None
 return {'title':str(info.get('title') or '')[:200] if isinstance(info,dict) else '',
  'description':str(info.get('desc') or '')[:4000] if isinstance(info,dict) else '',
  'tags':[r['tag_name'][:60] for r in tags[:12] if isinstance(r,dict) and isinstance(r.get('tag_name'),str)] if isinstance(tags,list) else [],
  'comments':[r['content']['message'][:500] for r in comments.get('replies',[])[:3] if isinstance(r,dict) and isinstance(r.get('content'),dict) and isinstance(r['content'].get('message'),str)] if isinstance(comments,dict) and isinstance(comments.get('replies'),list) else [],
  'tags_status':'ready' if isinstance(tags,list) else 'unavailable',
  'comments_status':'ready' if isinstance(comments,dict) and isinstance(comments.get('replies'),list) else 'unavailable'}

async def enrich(evidence):
 context=await bilibili_context(evidence['url'])
 if context is None:return evidence
 available=dict(evidence.get('public_context',{}))
 for name in ('tags','comments'):
  if context[name+'_status']=='ready' or not available.get(name):
   available[name]=context[name];available[name+'_status']=context[name+'_status']
 result={**evidence,'public_context':available}
 if context['title'] and context['description']:
  if result.get('state')!='ready':result.update(state='ready',kind='metadata',title=context['title'],text=context['description'])
  elif result.get('kind')=='video_frames':result['text']+='\n公开视频简介：'+context['description']
 return result

def search_excerpt(result,platform):
 """Only an actual search block for an allowed platform URL, never pretend it is a page."""
 if result.get('state')!='ready':return None
 for source in result.get('sources',[])[:3]:
  try:url=page_url(source['url'])
  except (ValueError,KeyError,TypeError):continue
  if platform!='all' and HOSTS[urlsplit(url).hostname]!=platform:continue
  for block in re.split(r'(?=^Title: )',result.get('text',''),flags=re.M):
   found=re.search(r'^Content:[ \t]*',block,re.M)
   if not found:continue
   header=sources(block[:found.start()],limit=1)
   if not header or header[0]['url']!=source['url']:continue
   body=block[found.end():].strip()
   if len(body)>=40:
    return {'state':'ready','kind':'search_excerpt','url':url,'title':source.get('title') or url,
            'text':body[:3000],'checked_at':result.get('checked_at','')}
 return None
