"""An existing reflection call chooses one bounded follow-up; no new planner."""
import asyncio,json,uuid
from contextlib import closing
from unittest.mock import AsyncMock
import pytest
from fastapi import HTTPException
from test_qq_reflection import setup,seed,answer as opinion,scoped_seed,ROLE,SCOPE,NOTE
from test_qq_reading import subscription,due,page,ARTICLE
from test_qq_interests import answer as reading_answer

QUESTION='失败后的重试是否总能帮助理解机制，还是也有局限？'
CHANGE_IF='如果重试没有反馈仍帮助玩家理解机制，我会改变对反馈作用的看法。'
GOAL={'topic':'示例游戏','question':QUESTION,'change_if':CHANGE_IF,'terms':['重试','理解机制']}

def fixture(tmp_path,*,goal=GOAL,scope='',platform='heybox'):
 p,s,q,active,cfg,clock,r=setup(tmp_path)
 p.reading.interests.configure(ROLE,0,True,6)
 sub=subscription(p.reading.store,query='示例游戏',daily_limit=6,platform=platform)
 key=seed(p,clock,url=ARTICLE) if not scope else scoped_seed(p,clock,cfg)
 if not scope:
  with closing(s.connect()) as db,db:db.execute('UPDATE qq_reading_runs SET subscription_id=?,interest_topic=? WHERE id=?',(sub['id'],'示例游戏',key[2:]))
 value=opinion(key)
 if not scope:value['updates'][0]['exploration']=goal
 q.return_value=json.dumps(value,ensure_ascii=False)
 assert asyncio.run(r.tick(cfg))['state']=='saved'
 entry=r.view(ROLE,cfg)['entries'][0]
 p.web.lookup=AsyncMock(return_value={'state':'ready','sources':[{'url':ARTICLE+'?next=1'}]})
 p.reading.reader.read=AsyncMock(return_value=page(url=ARTICLE+'?next=1',text=NOTE*12))
 q.return_value=reading_answer(knowledge=NOTE)
 due(p.reading.store,sub['id'],clock[0])
 return p,s,q,active,cfg,clock,r,sub,entry

def read(p,cfg):return asyncio.run(p.reading.tick(cfg))

def test_reflection_uses_the_topic_at_the_time_of_reading(tmp_path):
 from test_qq_interests import setup as interest_setup, answer, decision, TOPIC
 p,s,q,_,cfg,now,sub=interest_setup(tmp_path)
 r=p.reading.reflection;store=p.reading.store
 q.return_value=answer([decision()]);assert read(p,cfg)['state']=='saved'

 with closing(s.connect()) as db:
  run=db.execute("SELECT id,subscription_query FROM qq_reading_runs WHERE state='saved'").fetchone()
  assert run['subscription_query']==sub['query']
  first={'id':'r:'+run['id'],'scope':''}
  assert r.exploration_options(db,ROLE,[first])['topics']==sorted([sub['query'],TOPIC])
 renamed=subscription(store,id=sub['id'],revision=sub['revision'],query='城市建造')
 with closing(s.connect()) as db,db:
  assert r.exploration_options(db,ROLE,[first]) is None
  db.execute('UPDATE qq_reading_runs SET subscription_query=? WHERE id=?',('',run['id']))
  assert r.exploration_options(db,ROLE,[first]) is None

 p.reading.interests.configure(ROLE,1,False,6)
 city_url=ARTICLE+'?city=1'
 p.web.lookup.return_value={'state':'ready','sources':[{'url':city_url}]}
 p.reading.reader.read.return_value=page(url=city_url,text='介绍城市建造和路网规划的公开内容。'*12)
 q.return_value=json.dumps({'action':None,'say':'よくわかった。','translation':'这段路网设计讲得挺清楚。'})
 due(store,renamed['id'],now);assert read(p,cfg)['state']=='saved'
 p.reading.interests.configure(ROLE,2,True,6)
 with closing(s.connect()) as db:
  current=db.execute('SELECT id,subscription_query,interest_topic FROM qq_reading_runs WHERE url=?',(city_url,)).fetchone()
  assert current['subscription_query']=='城市建造' and not current['interest_topic']
  assert r.exploration_options(db,ROLE,[first,{'id':'r:'+current['id'],'scope':''}])['topics']==['城市建造']


def test_question_is_chosen_in_original_reflection_then_guides_single_reading_call(tmp_path):
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path)
 assert entry['exploration']==GOAL
 assert read(p,cfg)['state']=='saved'
 assert q.await_count==2 and p.web.lookup.await_count==1
 query=p.web.lookup.call_args.args[0]
 assert query.startswith('示例游戏 "重试" "理解机制"') and query.endswith('site:xiaoheihe.cn')
 assert all(value in q.call_args.args[0][0]['content'] for value in (QUESTION,CHANGE_IF,entry['stance']))
 history=r.view(ROLE,cfg)['explorations'];assert len(history)==1 and history[0]['state']=='saved'
 assert history[0]['reflection_id']==entry['id'] and history[0]['question']==QUESTION
 assert p.reading.interests.view(ROLE)['used_today']==2  # seed was already a real reading attempt


def test_visual_taste_can_look_for_a_contrast_in_an_existing_art_subscription(tmp_path):
 from test_qq_reflection import ART_QUOTE, visual_note

 p,s,q,active,cfg,clock,r=setup(tmp_path)
 p.reading.interests.configure(ROLE,0,True,6)
 sub=subscription(p.reading.store,query='插画',daily_limit=6)
 key=seed(p,clock,url=ARTICLE,body=ART_QUOTE)
 with closing(s.connect()) as db,db:
  db.execute('UPDATE qq_reading_runs SET subscription_id=? WHERE id=?',(sub['id'],key[2:]))
 value=visual_note(key)
 question='画面很满时，有没有用亮光把视线拉向一个角落的插画？'
 value['updates'][0]['exploration']={'topic':'插画','question':question,
  'change_if':'如果密集画面照样能让光线引出重心，我想看看这种例外。','terms':['暖光']}
 q.return_value=json.dumps(value,ensure_ascii=False)
 assert asyncio.run(r.tick(cfg))['state']=='saved'
 assert 'specific visual contrast or worthwhile exception' in q.call_args.args[0][0]['content']

 target=ARTICLE+'?new=1'
 p.web.lookup=AsyncMock(return_value={'state':'ready','sources':[{'url':target}]})
 p.reading.reader.read=AsyncMock(return_value=page(url=target,text='密集的构图里，暖光成了视线的锚点。'*10))
 due(p.reading.store,sub['id'],clock[0])
 q.return_value=reading_answer(knowledge='作者用亮处牵引视线。')
 assert read(p,cfg)['state']=='saved'
 assert q.await_count==2 and p.web.lookup.await_count==1
 assert p.web.lookup.call_args.args[0]=='插画 "暖光" 无剧透 site:xiaoheihe.cn'
 assert question in q.call_args.args[0][0]['content']

def test_all_platform_guided_read_can_retry_the_same_question(tmp_path):
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path,platform='all')
 p.web.lookup.return_value={'state':'failed','sources':[]}
 assert read(p,cfg)=={'state':'failed'}
 (attempt,)=r.view(ROLE,cfg)['explorations']
 assert attempt['can_retry'] and attempt['diagnostics']['platform']=='all'
 assert attempt['diagnostics']['query'].split(' | ')==[call.args[0] for call in p.web.lookup.await_args_list]
 r.queue_retry(ROLE,attempt['run_id'],cfg)
 p.web.lookup.return_value={'state':'ready','sources':[{'url':ARTICLE+'?next=1'}]}
 assert read(p,cfg)=={'state':'saved'}
 assert r.view(ROLE,cfg)['explorations'][0]['retry']['state']=='saved'

def test_new_reading_can_revise_view_without_an_extra_planner_or_a_tool_chain(tmp_path):
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path)
 p.reading.reader.read.return_value=page(url=ARTICLE+'?next=1',text=(NOTE+'示例游戏的重试也需要有清楚的反馈。')*12)
 q.return_value=reading_answer(knowledge='示例游戏的重试也需要有清楚的反馈。')
 assert read(p,cfg)['state']=='saved'
 with closing(s.connect()) as db:
  source=db.execute("SELECT id FROM qq_reading_runs WHERE id<>? AND state='saved' ORDER BY rowid DESC LIMIT 1",(entry['sources'][0]['id'][2:],)).fetchone()['id']
 clock[0]+=3601
 value=opinion('r:'+source,uid=entry['id'],decision='revise',stance='我现在更看重重试后的反馈是否清楚。',quote='示例游戏的重试也需要有清楚的反馈。')
 value['updates'][0]['exploration']=None;q.return_value=json.dumps(value)
 assert asyncio.run(r.tick(cfg))['state']=='saved'
 assert q.await_count==3 and p.web.lookup.await_count==1
 updated=r.view(ROLE,cfg)['entries'][0]
 assert updated['revision']==2 and updated['stance']!=entry['stance'] and updated['exploration'] is None
 evidence=json.loads(q.call_args.args[0][-1]['content'])
 assert evidence['earlier_opinions'][0]['reading_attempts'][0]['state']=='saved'

@pytest.mark.parametrize('case',['topic','terms','quote_breakout'])
def test_invalid_exploration_does_not_authorize_search_or_discard_valid_opinion(tmp_path,case):
 goal={**GOAL,'terms':list(GOAL['terms'])}
 if case=='topic':goal['topic']='未允许的新游戏'
 if case=='terms':goal['terms']=['秘密昵称']
 if case=='quote_breakout':goal['terms']=['重试" OR site:foreign']
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path,goal=goal)
 assert entry['exploration'] is None
 assert read(p,cfg)['state']=='saved'
 assert QUESTION not in q.call_args.args[0][0]['content']
 assert p.web.lookup.call_args.args[0]=='示例游戏 无剧透 site:xiaoheihe.cn'

def test_private_opinion_never_guides_public_subscription(tmp_path):
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path,scope=SCOPE)
 assert entry['scope']==SCOPE and entry['exploration'] is None
 assert read(p,cfg)['state']=='saved'
 assert QUESTION not in q.call_args.args[0][0]['content'] and not r.view(ROLE,cfg)['explorations']

@pytest.mark.parametrize('case',['pause_view','disable_reflection','delete_source'])
def test_revoked_opinion_uses_unchanged_normal_reading_path(tmp_path,case):
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path)
 if case=='pause_view':r.pause(ROLE,entry['id'],entry['revision'],True)
 if case=='disable_reflection':r.configure(ROLE,1,False,2,60)
 if case=='delete_source':
  with closing(s.connect()) as db,db:db.execute('DELETE FROM qq_reading_runs WHERE id=?',(entry['sources'][0]['id'][2:],))
 assert read(p,cfg)['state']=='saved'
 assert p.web.lookup.call_args.args[0]=='示例游戏 无剧透 site:xiaoheihe.cn'
 assert not r.view(ROLE,cfg)['explorations']

@pytest.mark.parametrize('stage',['fetch','model'])
def test_pause_inflight_cancels_old_question_before_saving(tmp_path,stage):
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path)
 def pause():r.pause(ROLE,entry['id'],entry['revision'],True)
 if stage=='fetch':
  async def fetch(*args,**kwargs):pause();return page(url=ARTICLE+'?next=1',text=NOTE*12)
  p.reading.reader.read.side_effect=fetch
 else:
  async def generate(*args,**kwargs):pause();return reading_answer()
  q.side_effect=generate
 assert read(p,cfg)['state']=='cancelled'
 assert r.view(ROLE,cfg)['explorations'][0]['state']=='cancelled'
 assert q.await_count==(1 if stage=='fetch' else 2)

def test_failed_question_is_not_replayed_on_next_check_or_other_platform(tmp_path):
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path)
 p.reading.reader.read.return_value={'state':'unavailable','url':ARTICLE+'?next=1'}
 assert read(p,cfg)['state']=='unavailable' and q.await_count==1
 due(p.reading.store,sub['id'],clock[0]);read(p,cfg)
 assert QUESTION not in q.call_args.args[0][0]['content']
 assert p.web.lookup.call_args.args[0]=='示例游戏 无剧透 site:xiaoheihe.cn'
 assert len(r.view(ROLE,cfg)['explorations'])==1
 other=subscription(p.reading.store,query='示例游戏',platform='bilibili',daily_limit=6)
 due(p.reading.store,other['id'],clock[0])
 run=p.reading.store.claim(clock[0],other['id']);attempt=p.reading.interests.plan(run,cfg)
 assert not attempt['guided']

def test_an_open_question_gets_one_later_scheduled_read_with_a_broader_query(tmp_path):
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path)
 p.web.lookup.return_value={'state':'empty','sources':[]}
 assert read(p,cfg)=={'state':'no_new'}
 assert p.web.lookup.call_args.args[0].startswith('示例游戏 "重试" "理解机制"')
 clock[0]+=86401
 due(p.reading.store,sub['id'],clock[0])
 p.web.lookup.return_value={'state':'ready','sources':[{'url':ARTICLE+'?next=2'}]}
 p.reading.reader.read.return_value=page(url=ARTICLE+'?next=2',text=NOTE*12)
 assert read(p,cfg)=={'state':'saved'}
 assert p.web.lookup.call_args.args[0]=='示例游戏 无剧透 site:xiaoheihe.cn'
 assert all(value in q.call_args.args[0][0]['content'] for value in (QUESTION,CHANGE_IF))
 later,initial=r.view(ROLE,cfg)['explorations']
 assert later['diagnostics']['followup'] and later['question']==initial['question']==QUESTION

 clock[0]+=86401
 due(p.reading.store,sub['id'],clock[0])
 run=p.reading.store.claim(clock[0],sub['id'])
 assert not p.reading.interests.plan(run,cfg)['guided']

def test_failed_read_keeps_query_and_attempts_then_allows_one_manual_retry(tmp_path):
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path)
 page_url=ARTICLE+'1'
 p.reading.reader.read.return_value={'state':'unavailable','url':page_url,'render_reason':'verification_required'}
 p.web.lookup.return_value['sources']=[{'url':ARTICLE},{'url':page_url},{'url':page_url}]
 assert read(p,cfg)=={'state':'unavailable'} and q.await_count==1
 original=r.view(ROLE,cfg)['explorations'][0]
 query='示例游戏 "重试" "理解机制" 无剧透 site:xiaoheihe.cn'
 assert original['can_retry'] and original['question']==QUESTION
 assert original['diagnostics']=={'platform':'heybox','subscription_query':'示例游戏','query':query,
  'stage':'reading','attempts':[{'url':page_url,'state':'unavailable','kind':'','reason':'verification_required'}],
  'skipped':{'already_read':1,'duplicate':1},'search_state':'ready','source_count':3}
 r.queue_retry(ROLE,original['run_id'],cfg)
 queued=[row for row in p.reading.store.history(ROLE,q=sub['query'])['entries'] if row['state']=='retry_queued']
 assert len(queued)==1 and queued[0]['subscription_query']==sub['query']
 with pytest.raises(HTTPException,match='409'):
  r.queue_retry(ROLE,original['run_id'],cfg)
 assert asyncio.run(p.reading.tick(cfg,available=False))=={'state':'paused'}
 assert r.view(ROLE,cfg)['explorations'][0]['retry']['state']=='retry_queued' and p.web.lookup.await_count==1
 p.reading.reader.read.return_value=page(url=page_url,text=NOTE*12)
 before=p.reading.store.view(ROLE)['subscriptions'][0]['next_at']
 assert read(p,cfg)=={'state':'saved'}
 assert p.web.lookup.call_args.args[0]==query and q.await_count==2
 assert QUESTION in q.call_args.args[0][0]['content']
 assert p.reading.store.view(ROLE)['subscriptions'][0]['next_at']==before
 result,=r.view(ROLE,cfg)['explorations']
 assert result['state']=='unavailable' and not result['can_retry']
 assert result['retry']['state']=='saved' and result['retry']['diagnostics']['evidence']=='article'

def test_retry_waits_for_existing_budgets_and_rechecks_sources(tmp_path):
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path)
 p.web.lookup.return_value={'state':'empty','sources':[]}
 assert read(p,cfg)=={'state':'no_new'}
 original=r.view(ROLE,cfg)['explorations'][0]
 r.queue_retry(ROLE,original['run_id'],cfg)
 p.reading.interests.configure(ROLE,1,True,1)
 assert read(p,cfg)=={'state':'idle'}
 with closing(s.connect()) as db,db:
  db.execute('UPDATE qq_reading_subscriptions SET daily_limit=1 WHERE id=?',(sub['id'],))
 p.reading.interests.configure(ROLE,2,True,6)
 assert read(p,cfg)=={'state':'idle'}
 r.pause(ROLE,entry['id'],entry['revision'],True)
 assert read(p,cfg)=={'state':'idle'}
 assert r.view(ROLE,cfg)['explorations'][0]['retry']['state']=='cancelled'
 assert p.web.lookup.await_count==1 and q.await_count==1

def test_guided_reading_reports_share_maintenance_and_http_error_without_model_call(tmp_path):
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path)
 shares=['https://api.xiaoheihe.cn/maxnews/app/share/detail/123','https://api.xiaoheihe.cn/maxnews/app/share/detail/456']
 p.web.lookup.side_effect=[{'state':'ready','sources':[{'url':url} for url in shares]}, {'state':'empty','sources':[]}]
 p.reading.reader.read.side_effect=[
  {'state':'unavailable','url':shares[0],'kind':'article','read_reason':'maintenance'},
  {'state':'unavailable','url':shares[1],'read_reason':'http_error','http_status':404}]
 assert read(p,cfg)=={'state':'unavailable'} and q.await_count==1
 details=r.view(ROLE,cfg)['explorations'][0]['diagnostics']
 attempts=details['attempts']
 assert [(attempt['reason'],attempt.get('http_status')) for attempt in attempts]==[('maintenance',None),('http_error',404)]
 assert details['supplemental_search']['search_state']=='empty' and p.web.lookup.await_count==2

def test_guided_maintenance_uses_fresh_same_platform_article_before_excerpt(tmp_path):
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path)
 old='https://api.xiaoheihe.cn/maxnews/app/share/detail/123'
 new='https://xiaoheihe.cn/app/bbs/link/alternate'
 p.web.lookup.side_effect=[
  {'state':'ready','sources':[{'url':old,'title':'已有摘录'}],'text':f'Title: 已有摘录\nURL: {old}\nContent: '+NOTE*4},
  {'state':'ready','sources':[{'url':old},{'url':'https://www.bilibili.com/video/BVsynthetic'},{'url':new}]},
 ]
 p.reading.reader.read.side_effect=[{'state':'unavailable','url':old,'read_reason':'maintenance'},page(url=new,text=NOTE*10)]
 assert read(p,cfg)=={'state':'saved'} and q.await_count==2
 primary,supplemental=p.web.lookup.await_args_list
 assert supplemental.args[0]==primary.args[0]+'/app/bbs/link/'
 assert [call.args[0] for call in p.reading.reader.read.await_args_list]==[old,new]
 assert QUESTION in q.call_args.args[0][0]['content']
 saved=p.reading.store.view(ROLE)['entries'][0]
 assert saved['kind']=='article' and saved['url']==new and saved['impression']
 details=r.view(ROLE,cfg)['explorations'][0]['diagnostics']
 assert details['evidence']=='article' and details['supplemental_search']['query']==supplemental.args[0]
 assert details['supplemental_search']['skipped']=={'duplicate':1,'other_platform':1}

def test_guided_maintenance_supplement_skips_legacy_route_and_rejects_cross_platform_evidence(tmp_path):
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path)
 old='https://api.xiaoheihe.cn/maxnews/app/share/detail/123'
 old_alias='https://api.xiaoheihe.cn/maxnews/app/share/detail/124'
 new='https://xiaoheihe.cn/app/bbs/link/redirect'
 p.web.lookup.side_effect=[
  {'state':'ready','sources':[{'url':old}]},
  {'state':'ready','sources':[{'url':old_alias},{'url':new}]},
 ]
 p.reading.reader.read.side_effect=[
  {'state':'unavailable','url':old,'read_reason':'maintenance'},
  page(url='https://www.bilibili.com/video/BVsynthetic',text=NOTE*10),
 ]
 assert read(p,cfg)=={'state':'unavailable'} and q.await_count==1 and p.web.lookup.await_count==2
 assert [call.args[0] for call in p.reading.reader.read.await_args_list]==[old,new]
 supplement=r.view(ROLE,cfg)['explorations'][0]['diagnostics']['supplemental_search']
 assert supplement['skipped']=={'legacy_share':1}
 assert supplement['attempts'][0]['reason']=='cross_platform_redirect'

def test_search_excerpt_only_uses_the_result_with_the_exact_url_header():
 from server.qq_interest_sources import search_excerpt
 url='https://xiaoheihe.cn/app/bbs/link/123'
 wrong=f'Title: Similar URL\nURL: {url}4\nContent: '+('另一个帖子的内容。'*15)+f'\nURL: {url}'
 right=f'Title: Exact URL\nURL: {url}\nContent: '+NOTE*4
 result={'state':'ready','sources':[{'url':url,'title':'目标帖'}],'text':wrong}
 assert search_excerpt(result,'heybox') is None
 result['text']+='\n\n'+right
 assert search_excerpt(result,'heybox')['text']==NOTE*4


def test_supplemental_timeout_preserves_the_original_search_excerpt(tmp_path):
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path)
 old='https://api.xiaoheihe.cn/maxnews/app/share/detail/123'
 p.web.lookup.side_effect=[
  {'state':'ready','sources':[{'url':old,'title':'已有摘录'}],'text':f'Title: 已有摘录\nURL: {old}\nContent: '+NOTE*4},
  TimeoutError(),
 ]
 p.reading.reader.read.return_value={'state':'unavailable','url':old,'read_reason':'maintenance'}
 assert read(p,cfg)=={'state':'saved'} and q.await_count==2
 saved=p.reading.store.view(ROLE)['entries'][0]
 assert saved['kind']=='search_excerpt' and saved['url']==old
 assert r.view(ROLE,cfg)['explorations'][0]['diagnostics']['supplemental_search']['timed_out']

def test_regular_interest_reading_does_not_supplement_a_maintenance_page(tmp_path):
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path,goal=None)
 p.reading.reader.read.return_value={'state':'unavailable','url':ARTICLE,'read_reason':'maintenance'}
 assert read(p,cfg)=={'state':'unavailable'} and q.await_count==1
 assert p.web.lookup.await_count==1 and not r.view(ROLE,cfg)['explorations']

def test_revoking_guided_opinion_during_supplement_prevents_new_read_and_save(tmp_path):
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path)
 old='https://api.xiaoheihe.cn/maxnews/app/share/detail/123'
 async def lookup(query,config,*,limit):
  if query.endswith('/app/bbs/link/'):
   r.pause(ROLE,entry['id'],entry['revision'],True)
   return {'state':'ready','sources':[{'url':'https://xiaoheihe.cn/app/bbs/link/alternate'}]}
  return {'state':'ready','sources':[{'url':old}]}
 p.web.lookup.side_effect=lookup
 p.reading.reader.read.return_value={'state':'unavailable','url':old,'read_reason':'maintenance'}
 assert read(p,cfg)=={'state':'cancelled'} and q.await_count==1
 assert p.web.lookup.await_count==2 and p.reading.reader.read.await_count==1

def test_legacy_attempt_has_no_fabricated_details_and_changed_platform_cannot_retry(tmp_path):
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path)
 p.web.lookup.return_value={'state':'failed','sources':[]}
 assert read(p,cfg)=={'state':'failed'}
 original=r.view(ROLE,cfg)['explorations'][0]
 with closing(s.connect()) as db,db:
  db.execute("UPDATE qq_reading_runs SET diagnostics='' WHERE id=?",(original['run_id'],))
 old=r.view(ROLE,cfg)['explorations'][0]
 assert old['diagnostics'] is None and old['can_retry']
 with closing(s.connect()) as db,db:
  db.execute("UPDATE qq_reading_subscriptions SET platform='bilibili',revision=2 WHERE id=?",(sub['id'],))
 assert not r.view(ROLE,cfg)['explorations'][0]['can_retry']
 with pytest.raises(HTTPException,match='409'):
  r.queue_retry(ROLE,original['run_id'],cfg)

def test_role_budget_stops_before_network_and_does_not_spend_question(tmp_path):
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path)
 p.reading.interests.configure(ROLE,1,True,1)
 assert read(p,cfg)['state']=='budget' and not p.web.lookup.await_count
 assert not r.view(ROLE,cfg)['explorations']

def test_no_question_preserves_the_original_rotation_and_generation_budget(tmp_path):
 p,s,q,active,cfg,clock,r,sub,entry=fixture(tmp_path,goal=None)
 assert read(p,cfg)['state']=='saved' and q.await_count==2
 assert not r.view(ROLE,cfg)['explorations'] and p.web.lookup.call_args.args[0]=='示例游戏 无剧透 site:xiaoheihe.cn'

@pytest.mark.parametrize('choice',['deepen_root','paused_child'])
def test_model_choice_overrides_rotation_but_respects_paused_interest(tmp_path,choice):
 from test_qq_interests import setup as interest_setup,answer,decision,TOPIC
 p,s,q,active,cfg,now,sub=interest_setup(tmp_path);clock=[now];p.clock=lambda:clock[0]
 r=p.reading.reflection;r.configure(ROLE,0,True,2,60)
 q.return_value=answer([decision()]);assert read(p,cfg)['state']=='saved'
 with closing(s.connect()) as db:
  source=db.execute("SELECT id FROM qq_reading_runs WHERE state='saved' ORDER BY rowid DESC LIMIT 1").fetchone()['id']
 target='黑暗之魂' if choice=='deepen_root' else TOPIC
 value=opinion('r:'+source,topic='黑暗之魂',quote='资料介绍了黑暗之魂中的关卡结构。')
 value['updates'][0]['exploration']={'topic':target,'question':'这些关卡结构是否也有值得讨论的局限？',
  'change_if':'我会看看有没有关卡结构说明相反的例子。','terms':['关卡结构']}
 q.return_value=json.dumps(value);assert asyncio.run(r.tick(cfg))['state']=='saved'
 offered=json.loads(q.call_args.args[0][-1]['content'])['enabled_public_interest_topics']['topics']
 assert '黑暗之魂' in offered and TOPIC in offered
 if choice=='paused_child':
  item=p.reading.interests.view(ROLE)['items'][0];p.reading.interests.set_state(ROLE,item['id'],item['revision'],'paused')
 due(p.reading.store,sub['id'],clock[0]);run=p.reading.store.claim(clock[0],sub['id'])
 attempt=p.reading.interests.plan(run,cfg)
 if choice=='deepen_root':assert attempt['guided'] and attempt['topic']=='黑暗之魂' and '关卡结构' in attempt['query']
 else:assert not attempt['guided'] and TOPIC not in attempt['query']
