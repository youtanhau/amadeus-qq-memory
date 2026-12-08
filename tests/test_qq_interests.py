import asyncio,json
from contextlib import closing
from unittest.mock import AsyncMock
import pytest
from server.qq_public_reader import extract_page
from server.qq_interest_sources import search_excerpt
from test_qq_reading import reading_fixture,subscription,due,page,ARTICLE,ROLE,OTHER_ROLE
from test_qq_peer_proactive import ready,enable,run

TOPIC='明末：渊虚之羽';QUOTE='明末：渊虚之羽也有类魂设计，可以了解一下。'
BODY='本文介绍黑暗之魂中的关卡结构与类魂讨论。'*12
def decision(topic=TOPIC,quote=QUOTE,source='comment',state='curious'):
 return {'topic':topic,'decision':state,'reason':'与已有类魂兴趣有关，先了解实际介绍。','source':source,'quote':quote}
def answer(updates=None,knowledge='资料介绍了黑暗之魂中的关卡结构。'):
 return json.dumps({'action':None,'say':'面白いね。','translation':'这个设计挺有意思。',
  'interest_learning':{'knowledge':knowledge,'interests':updates or []}},ensure_ascii=False)
def setup(tmp_path,limit=6):
 p,s,q,ref,active,cfg,now=reading_fixture(tmp_path)
 sub=subscription(p.reading.store,query='黑暗之魂',daily_limit=6)
 p.reading.interests.configure(ROLE,0,True,limit)
 p.reading.reader.read=AsyncMock(return_value=page(text=BODY,public_context={'tags':['类魂'],'comments':[QUOTE]}))
 due(p.reading.store,sub['id'],now)
 return p,s,q,active,cfg,now,sub
def tick(p,cfg):return asyncio.run(p.reading.tick(cfg))

def test_actual_discovery_and_knowledge_share_the_existing_single_reading_call(tmp_path):
 p,s,q,active,cfg,now,sub=setup(tmp_path);q.return_value=answer([decision()])
 assert tick(p,cfg)['state']=='saved' and q.await_count==1 and p.web.lookup.await_count==1
 state=p.reading.interests.view(ROLE);item=state['items'][0]
 assert item['topic']==TOPIC and item['depth']==1 and item['source_quote']==QUOTE and item['source_kind']=='comment'
 assert item['source_url']==ARTICLE and item['state']=='curious'
 entry=p.reading.store.view(ROLE)['entries'][0]
 assert entry['knowledge'] and entry['interest_topic']=='黑暗之魂'
 assert '关卡结构' in p.reading.store.recall(ROLE,'关卡结构',scope='987654321:private:123456789')['entries'][0]['knowledge']
 assert not p.reading.interests.view(OTHER_ROLE)['items']

def test_new_topic_rotates_inside_the_same_subscription_and_budget(tmp_path):
 p,s,q,active,cfg,now,sub=setup(tmp_path);q.return_value=answer([decision()]);tick(p,cfg)
 next_url=ARTICLE+'?article=next';p.web.lookup.return_value={'state':'ready','sources':[{'url':next_url}]}
 p.reading.reader.read.return_value=page(url=next_url,text=BODY)
 due(p.reading.store,sub['id'],now);q.return_value=answer();tick(p,cfg)
 assert TOPIC in p.web.lookup.call_args.args[0] and '黑暗之魂' in p.web.lookup.call_args.args[0]
 assert len(p.reading.store.view(ROLE)['subscriptions'])==1 and q.await_count==2
 assert p.reading.interests.view(ROLE)['used_today']==2

def test_edited_subscription_does_not_reuse_interests_from_previous_topic(tmp_path,monkeypatch):
 monkeypatch.setattr('server.qq_interests.MAX_ITEMS',1)
 p,_,q,_,cfg,now,sub=setup(tmp_path);q.return_value=answer([decision()])
 assert tick(p,cfg)['state']=='saved'
 interests,store=p.reading.interests,p.reading.store
 assert TOPIC in interests.reference(ROLE)
 assert interests.view(ROLE)['items'][0]['subscription_state']=='active'
 edited=subscription(store,id=sub['id'],revision=sub['revision'],query='城市建造')
 assert TOPIC not in interests.reference(ROLE)
 item,=interests.view(ROLE)['items']
 assert item['topic']==TOPIC and item['subscription_state']=='changed'
 assert item['seed_query']=='黑暗之魂'
 new_topic='道路规划'
 next_url=ARTICLE+'?article=city';p.web.lookup.return_value={'state':'ready','sources':[{'url':next_url}]}
 body='这是一篇城市建造和道路规划的公开介绍。'
 p.reading.reader.read.return_value=page(url=next_url,text=body*12)
 q.return_value=answer([decision(new_topic,body,source='content')])
 due(store,edited['id'],now);assert tick(p,cfg)['state']=='saved'
 assert '城市建造' in p.web.lookup.call_args.args[0] and TOPIC not in p.web.lookup.call_args.args[0]
 assert {item['topic']:item['subscription_state'] for item in interests.view(ROLE)['items']}=={
  TOPIC:'changed',new_topic:'active'}
 restored=subscription(store,id=edited['id'],revision=edited['revision'],query=sub['query'])
 assert TOPIC in interests.reference(ROLE) and new_topic not in interests.reference(ROLE)
 paused=subscription(store,id=restored['id'],revision=restored['revision'],query=sub['query'],enabled=False)
 assert {item['topic']:item['subscription_state'] for item in interests.view(ROLE)['items']}=={
  TOPIC:'paused',new_topic:'changed'}
 store.change(ROLE,'remove',id=paused['id'],revision=paused['revision'])
 assert {item['subscription_state'] for item in interests.view(ROLE)['items']}=={'removed'}


def test_model_can_choose_no_new_interest_without_forced_adoption(tmp_path):
 p,s,q,active,cfg,now,sub=setup(tmp_path);q.return_value=answer([])
 assert tick(p,cfg)['state']=='saved' and not p.reading.interests.view(ROLE)['items']

@pytest.mark.parametrize('update',[decision(topic='并未出现的游戏'),decision(quote='捏造的原话'),decision(source='tag'),{**decision(),'parent_id':'foreign'}])
def test_unseen_topic_forged_quote_wrong_source_or_extra_authority_is_not_saved(tmp_path,update):
 p,s,q,active,cfg,now,sub=setup(tmp_path);q.return_value=answer([update])
 assert tick(p,cfg)['state']=='saved' and not p.reading.interests.view(ROLE)['items']

def test_depth_is_bounded_at_two_levels(tmp_path):
 p,s,q,active,cfg,now,sub=setup(tmp_path)
 for index,(topic,quote) in enumerate([(TOPIC,QUOTE),('匹诺曹的谎言','匹诺曹的谎言也被放在类魂讨论里。'),('剑星','剑星也出现在这个讨论里。')]):
  url=ARTICLE+'?article='+str(index);p.web.lookup.return_value={'state':'ready','sources':[{'url':url}]}
  p.reading.reader.read.return_value=page(url=url,text=BODY,public_context={'tags':[],'comments':[quote]})
  q.return_value=answer([decision(topic,quote)]);due(p.reading.store,sub['id'],now);assert tick(p,cfg)['state']=='saved'
 items=p.reading.interests.view(ROLE)['items'];assert len(items)==2 and max(i['depth'] for i in items)==2
 assert not any(i['topic']=='剑星' for i in items)

def test_manual_pause_is_not_reenabled_by_the_model(tmp_path):
 p,s,q,active,cfg,now,sub=setup(tmp_path);q.return_value=answer([decision()]);tick(p,cfg)
 item=p.reading.interests.view(ROLE)['items'][0];p.reading.interests.set_state(ROLE,item['id'],item['revision'],'paused')
 due(p.reading.store,sub['id'],now);tick(p,cfg)
 after=p.reading.interests.view(ROLE)['items'][0];assert after['blocked'] and after['state']=='paused'

def test_global_role_budget_stops_before_another_network_or_model_attempt(tmp_path):
 p,s,q,active,cfg,now,sub=setup(tmp_path,limit=1);q.return_value=answer();tick(p,cfg)
 due(p.reading.store,sub['id'],now);assert tick(p,cfg)['state']=='budget'
 assert q.await_count==1 and p.web.lookup.await_count==1

def test_failed_generation_counts_towards_role_budget_and_is_not_retried(tmp_path):
 p,s,q,active,cfg,now,sub=setup(tmp_path,limit=1);q.side_effect=RuntimeError('fixture')
 assert tick(p,cfg)['state']=='failed'
 due(p.reading.store,sub['id'],now);assert tick(p,cfg)['state']=='budget' and q.await_count==1

def test_revocation_during_reading_cancels_the_pending_update(tmp_path):
 p,s,q,active,cfg,now,sub=setup(tmp_path)
 async def generate(*args,**kwargs):p.reading.interests.configure(ROLE,1,False,6);return answer([decision()])
 q.side_effect=generate;assert tick(p,cfg)['state']=='cancelled'
 assert not p.reading.interests.view(ROLE)['items']
 assert all(not e['knowledge'] for e in p.reading.store.view(ROLE)['entries'])

def test_interest_updates_and_knowledge_commit_atomically(tmp_path):
 p,s,q,active,cfg,now,sub=setup(tmp_path);q.return_value=answer([decision()])
 with closing(s.connect()) as db,db:
  db.execute("CREATE TRIGGER fail_learning BEFORE UPDATE ON qq_reading_runs WHEN NEW.state='saved' BEGIN SELECT RAISE(ABORT,'fixture'); END")
 assert tick(p,cfg)['state']=='failed' and not p.reading.interests.view(ROLE)['items']

def test_search_only_fallback_is_explicit_and_uses_only_an_actual_platform_block(tmp_path):
 p,s,q,active,cfg,now,sub=setup(tmp_path);q.return_value=answer()
 p.reading.reader.read.return_value=page(state='unavailable',text='')
 p.web.lookup.return_value={'state':'ready','sources':[{'url':ARTICLE,'title':'公开搜索结果'}],
  'text':'Title: 公开搜索结果\nURL: '+ARTICLE+'\nContent: '+BODY}
 assert tick(p,cfg)['state']=='saved'
 assert p.reading.store.view(ROLE)['entries'][0]['kind']=='search_excerpt'
 assert 'search_excerpt' in q.call_args.args[0][-1]['content']
 assert search_excerpt({'state':'ready','sources':[{'url':'https://evil.example.com/a','title':'wrong'}],'text':'Content: '+BODY},'heybox') is None

def test_html_comments_are_bounded_separate_and_not_article_facts():
 html='<title>公开文章</title><meta name="keywords" content="类魂,动作游戏"><article><p>'+BODY+'</p>'
 html+=''.join('<div class="comment-content">评论'+str(i)+'明末<script>not text</script></div>' for i in range(5))+'</article>'
 parsed=extract_page(html,ARTICLE)
 assert '评论' not in parsed['text'] and len(parsed['public_context']['comments'])==3
 assert '评论3' not in str(parsed['public_context']) and 'not text' not in str(parsed['public_context'])
 assert '类魂' in parsed['public_context']['tags']

def test_ordinary_proactive_chat_does_not_offer_reading_when_sharing_is_off(tmp_path):
 p,s,q,active,cfg,anchor=ready(tmp_path);enable(p);p.reading.interests.configure(ROLE,0,True,6)
 with closing(s.connect()) as db,db:
  for uid,role,scope,text in [('a'*32,ROLE,'','OWN_PUBLIC_KNOWLEDGE'),('b'*32,OTHER_ROLE,'','OTHER_ROLE_SECRET'),('c'*32,ROLE,'987654321:private:111111111','PRIVATE_SECRET')]:
   db.execute('INSERT INTO qq_reading_runs (id,character_id,started_at,state,url,title,kind,knowledge,scope,impression) VALUES (?,?,?,\'saved\',\'https://example.com/source\',\'公开来源\',\'article\',?,?,\'阅读感想\')',(uid,role,p.clock()-600,text,scope))
 result=run(p,cfg);assert result['state']=='generated' and q.await_count==1
 prompt=q.call_args.args[0][0]['content']
 assert all(text not in prompt for text in ('OWN_PUBLIC_KNOWLEDGE','PRIVATE_SECRET','OTHER_ROLE_SECRET'))
 assert 'respond' in q.call_args.kwargs['response_schema']['properties']
 assert run(p,cfg)['state']=='idle' and q.await_count==1

def test_existing_manual_reading_is_unchanged_when_interest_learning_is_off(tmp_path):
 p,s,q,ref,active,cfg,now=reading_fixture(tmp_path);sub=subscription(p.reading.store)
 due(p.reading.store,sub['id'],now)
 assert tick(p,cfg)['state']=='saved' and q.await_count==1
 assert 'interest_learning' not in q.call_args.kwargs['response_schema']['properties']

def test_already_read_url_does_not_spend_another_model_call(tmp_path):
 p,s,q,active,cfg,now,sub=setup(tmp_path);q.return_value=answer([decision()]);tick(p,cfg)
 due(p.reading.store,sub['id'],now);assert tick(p,cfg)['state']=='no_new' and q.await_count==1

def test_duplicate_search_excerpt_is_skipped_but_an_unread_excerpt_is_eligible(tmp_path):
 p,s,q,active,cfg,now,sub=setup(tmp_path);q.return_value=answer();tick(p,cfg)
 old={'url':ARTICLE,'title':'已读'};fresh={'url':ARTICLE+'1','title':'未读'}
 redirect={'url':'https://api.xiaoheihe.cn/maxnews/app/share/detail/123','title':'旧分享链接'}
 async def unavailable(url):
  return page(url=ARTICLE if url==redirect['url'] else url,state='unavailable',text='')
 p.reading.reader.read.side_effect=unavailable
 def result(sources):
  return {'state':'ready','sources':sources,'text':'\n'.join('Title: '+r['title']+'\nURL: '+r['url']+'\nContent: '+BODY for r in sources)}
 p.web.lookup.return_value=result([old]);due(p.reading.store,sub['id'],now)
 assert tick(p,cfg)['state']=='no_new' and q.await_count==1
 p.web.lookup.return_value=result([old,redirect,fresh]);due(p.reading.store,sub['id'],now)
 assert tick(p,cfg)['state']=='saved' and q.await_count==2
 assert p.reading.store.view(ROLE)['entries'][0]['url']==fresh['url']

def test_same_seed_on_two_platforms_shares_discovered_topics_and_role_budget(tmp_path):
 p,s,q,active,cfg,now,sub=setup(tmp_path,limit=2);q.return_value=answer([decision()]);tick(p,cfg)
 other=subscription(p.reading.store,query='黑暗之魂',platform='bilibili',daily_limit=2)
 # Use an actual allowed Bilibili article path, with a mocked reader and no context API.
 url='https://www.bilibili.com/opus/123456789';p.web.lookup.return_value={'state':'ready','sources':[{'url':url}]}
 p.reading.reader.read.return_value=page(url=url,text=BODY,public_context={'tags':[],'comments':[QUOTE]})
 due(p.reading.store,other['id'],now);assert tick(p,cfg)['state']=='saved'
 assert len(p.reading.interests.view(ROLE)['items'])==1 and q.await_count==2
 due(p.reading.store,other['id'],now);assert tick(p,cfg)['state']=='budget' and q.await_count==2

def test_cross_platform_seed_matches_despite_case_and_spacing(tmp_path):
 p,_,q,_,cfg,now,initial=setup(tmp_path)
 store=p.reading.store
 root=subscription(store,id=initial['id'],revision=initial['revision'],query='Dark Souls')
 q.return_value=answer([decision()])
 due(store,root['id'],now);assert tick(p,cfg)['state']=='saved'
 other=subscription(store,query='dark  SOULS',platform='bilibili')
 # Give the second subscription one completed selection before the next rotation.
 due(store,other['id'],now);run=store.claim(now,other['id'])
 first=p.reading.interests.plan(run,cfg);assert first['topic']==other['query']
 store.complete(run['run_id'],'no_new')
 due(store,other['id'],now);run=store.claim(now,other['id'])
 assert p.reading.interests.plan(run,cfg)['topic']==TOPIC


def test_pausing_discovery_source_stops_an_inflight_read_on_another_platform(tmp_path):
 p,_,q,_,cfg,now,sub=setup(tmp_path);q.return_value=answer([decision()])
 assert tick(p,cfg)['state']=='saved'
 store=p.reading.store
 other=subscription(store,query=sub['query'],platform='bilibili')
 initial='https://www.bilibili.com/opus/123456789'
 p.web.lookup.return_value={'state':'ready','sources':[{'url':initial}]}
 p.reading.reader.read.return_value=page(url=initial,text=BODY)
 q.return_value=answer([])
 due(store,other['id'],now)
 assert tick(p,cfg)['state']=='saved'
 p.reading.reader.read.reset_mock()
 q.reset_mock()

 async def pause_discovery_source(query,_config,**_options):
  assert TOPIC in query
  subscription(store,id=sub['id'],revision=sub['revision'],query=sub['query'],enabled=False)
  return {'state':'ready','sources':[{'url':initial+'?round=2'}]}

 p.web.lookup.side_effect=pause_discovery_source
 due(store,other['id'],now)
 assert tick(p,cfg)['state']=='cancelled'
 q.assert_not_awaited()
 p.reading.reader.read.assert_not_awaited()
 subscriptions={row['id']:row for row in store.view(ROLE)['subscriptions']}
 assert not subscriptions[sub['id']]['enabled'] and subscriptions[other['id']]['enabled']


def test_learning_stops_at_item_capacity_without_discarding_followed_topics(tmp_path,monkeypatch):
 from server import qq_interests
 monkeypatch.setattr(qq_interests,'MAX_ITEMS',1)
 p,s,q,active,cfg,now,sub=setup(tmp_path);q.return_value=answer([decision()]);tick(p,cfg)
 next_topic='匹诺曹的谎言';next_quote='匹诺曹的谎言也在类魂讨论里。';url=ARTICLE+'1'
 p.web.lookup.return_value={'state':'ready','sources':[{'url':url}]};p.reading.reader.read.return_value=page(url=url,text=BODY,public_context={'tags':[],'comments':[next_quote]})
 q.return_value=answer([decision(next_topic,next_quote)]);due(p.reading.store,sub['id'],now);tick(p,cfg)
 assert q.await_count==2 and [r['topic'] for r in p.reading.interests.view(ROLE)['items']]==[TOPIC]

def test_full_interests_preserve_dropped_parent_until_its_child_is_gone(tmp_path,monkeypatch):
 monkeypatch.setattr('server.qq_interests.MAX_ITEMS',2)
 p,s,q,_,cfg,now,sub=setup(tmp_path);q.return_value=answer([decision()])
 assert tick(p,cfg)['state']=='saved'
 child='匹诺曹的谎言';second_url=ARTICLE+'?child=1'
 p.web.lookup.return_value={'state':'ready','sources':[{'url':second_url}]}
 p.reading.reader.read.return_value=page(url=second_url,text=BODY,public_context={'comments':[child]})
 q.return_value=answer([decision(child,child)]);due(p.reading.store,sub['id'],now)
 assert tick(p,cfg)['state']=='saved'
 items={row['topic']:row for row in p.reading.interests.view(ROLE)['items']}
 assert items[child]['parent_id']==items[TOPIC]['id']
 with closing(s.connect()) as db,db:
  db.execute("UPDATE qq_interest_items SET state='drop' WHERE id=?",(items[TOPIC]['id'],))
 other=subscription(p.reading.store,query='城市建造')
 new_topic='道路规划';third_url=ARTICLE+'?child=2'
 p.web.lookup.return_value={'state':'ready','sources':[{'url':third_url}]}
 p.reading.reader.read.return_value=page(url=third_url,text=BODY,public_context={'comments':[new_topic]})
 q.return_value=answer([decision(new_topic,new_topic)]);due(p.reading.store,other['id'],now)
 assert tick(p,cfg)['state']=='saved'
 assert {row['topic'] for row in p.reading.interests.view(ROLE)['items']}=={TOPIC,child}


def test_public_api_block_is_reported_without_retry_or_cookies():
 import httpx
 from server.qq_interest_sources import api_json
 requests=[]
 def respond(request):requests.append(request);return httpx.Response(200,json={'code':-352,'message':'blocked'})
 async def check():
  async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as c:
   assert await api_json(c,'/x/tag/archive/tags',{'bvid':'BVtest'}) is None
 asyncio.run(check());assert len(requests)==1 and 'cookie' not in requests[0].headers

def test_api_response_size_is_bounded():
 import httpx
 from server.qq_interest_sources import api_json
 async def check():
  async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(200,content=b'x'*262145))) as c:
   assert await api_json(c,'/x/tag/archive/tags',{'bvid':'BVtest'}) is None
 asyncio.run(check())

def test_interests_admin_scope_revision_and_knowledge_optout(tmp_path):
 import httpx
 from test_qq_channel import console_fixture
 app,s,q,active,cfg,_,_=console_fixture(tmp_path)
 async def check():
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',2)),base_url='http://127.0.0.1') as c:
   assert (await c.get('/qq/interests',params={'character_id':ROLE})).status_code==401
   c.headers['Authorization']='Bearer '+cfg['token'];assert (await c.get('/qq/interests',params={'character_id':ROLE})).status_code==401
   c.headers['Authorization']='Bearer '+cfg['console_token']
   r=await c.get('/qq/interests',params={'character_id':ROLE});assert r.status_code==200 and not r.json()['enabled']
   body={'character_id':ROLE,'operation':'configure','enabled':True,'daily_limit':6,'revision':0}
   assert (await c.post('/qq/interests',json=body)).status_code==200
   assert (await c.post('/qq/interests',json=body)).status_code==409
   assert (await c.post('/qq/interests',json={**body,'revision':1,'daily_limit':99})).status_code==400
   uid='e'*32
   with closing(s.connect()) as db,db:
    db.execute("INSERT INTO qq_reading_runs (id,character_id,started_at,state,scope,knowledge,model_claimed) VALUES (?, ?,1,'saved','','PUBLIC KNOWLEDGE',1)",(uid,ROLE))
   assert (await c.post('/qq/interests',json={'character_id':OTHER_ROLE,'operation':'forget_knowledge','id':uid})).status_code==200
   with closing(s.connect()) as db:assert db.execute('SELECT knowledge FROM qq_reading_runs WHERE id=?',(uid,)).fetchone()[0]=='PUBLIC KNOWLEDGE'
   assert (await c.post('/qq/interests',json={'character_id':ROLE,'operation':'forget_knowledge','id':uid})).status_code==200
   with closing(s.connect()) as db:
    row=db.execute('SELECT state,knowledge,model_claimed FROM qq_reading_runs WHERE id=?',(uid,)).fetchone();assert tuple(row)==('forgotten','',1)
 asyncio.run(check());q.assert_not_awaited()
