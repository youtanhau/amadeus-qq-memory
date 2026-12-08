import asyncio,json
from contextlib import closing
import httpx
import pytest
from server.qq_interaction import QQInteraction
from test_qq_channel import fixture,console_fixture,message,BOT,PEER
from test_qq_groups import setup,event,GROUP,OTHER
from test_qq_auto_web import plan

ROLE='lou-codevein2';SCOPE=('private',BOT,PEER,ROLE);GSCOPE=('group',BOT,GROUP,ROLE)
TEXT='以后我吐槽游戏时，先陪我聊，等我问再给攻略。'
def choice(text='吐槽游戏时先陪聊，等本人询问再给攻略。',slot='support',quote=TEXT):return {'slot':slot,'text':text,'quote':quote}
def answer(pref=None,**extra):return json.dumps({'action':None,'say':'わかった。','translation':'好，之后先陪你聊。','interaction_preference':pref,**extra},ensure_ascii=False)
def sent(store,result):assert store.delivery(result['id'],'sending');assert store.delivery(result['id'],'sent','200')

def test_default_on_intent_and_preference_judgment_share_one_call(tmp_path):
 p,s,q,_,_,cfg=fixture(tmp_path)
 q.return_value=answer()
 asyncio.run(p.reply(message(text='又死在Boss了'),cfg))
 assert q.await_count==1
 assert 'interaction_preference' in q.call_args.kwargs['response_schema']['properties']
 assert 'venting' in q.call_args.args[0][0]['content']
 assert p.interaction.view(SCOPE)['enabled'] is True

def test_preference_commits_only_on_sent_and_is_used_after_reopening(tmp_path):
 p,s,q,_,_,cfg=fixture(tmp_path);p.interaction.configure(SCOPE,0,True);q.return_value=answer(choice())
 result=asyncio.run(p.reply(message(text=TEXT),cfg));assert not p.interaction.view(SCOPE)['entries']
 assert s.delivery(result['id'],'sending');assert not p.interaction.view(SCOPE)['entries']
 assert s.delivery(result['id'],'sent','200');entry=p.interaction.view(SCOPE)['entries'][0]
 assert entry['source_quote']==TEXT and entry['member_id']==PEER and entry['slot']=='support'
 assert not s.delivery(result['id'],'sent','200')
 assert len(QQInteraction(p).view(SCOPE)['entries'])==1
 q.return_value=answer();asyncio.run(p.reply(message('101','刚才那个Boss又让我翻车了'),cfg))
 assert q.await_count==2 and '等本人询问再给攻略' in q.call_args.args[0][0]['content']

def test_new_feedback_replaces_only_its_slot_and_explicit_forget_removes_it(tmp_path):
 p,s,q,_,_,cfg=fixture(tmp_path);p.interaction.configure(SCOPE,0,True)
 for mid,text,pref in [('100',TEXT,choice()),('101','以后回复简短一点',choice('回复偏简短','length','以后回复简短一点')),('102','以后我吐槽游戏时直接给我攻略',choice('吐槽游戏时直接给攻略','support','以后我吐槽游戏时直接给我攻略'))]:
  q.return_value=answer(pref);result=asyncio.run(p.reply(message(mid,text),cfg));sent(s,result)
 entries=p.interaction.view(SCOPE)['entries'];assert len(entries)==2
 assert next(e for e in entries if e['slot']=='support')['text']=='吐槽游戏时直接给攻略'
 q.return_value=answer(choice(None,quote='忘记我对攻略的交流偏好'))
 sent(s,asyncio.run(p.reply(message('103','忘记我对攻略的交流偏好'),cfg)))
 assert [e['slot'] for e in p.interaction.view(SCOPE)['entries']]==['length']

def test_temporary_request_or_ordinary_chat_does_not_force_a_saved_preference(tmp_path):
 p,s,q,_,_,cfg=fixture(tmp_path);p.interaction.configure(SCOPE,0,True);q.return_value=answer()
 sent(s,asyncio.run(p.reply(message(text='这次先别给建议'),cfg)))
 assert p.interaction.view(SCOPE)['entries']==[] and q.await_count==1

@pytest.mark.parametrize('pref',[choice(quote='并不存在的新原话'),choice(slot='permissions'),{'slot':'tone','text':'x','quote':TEXT,'user_id':OTHER},choice(text='x'*161)])
def test_invalid_or_foreign_proposal_keeps_reply_without_writing(tmp_path,pref):
 p,s,q,_,_,cfg=fixture(tmp_path);p.interaction.configure(SCOPE,0,True);q.return_value=answer(pref)
 result=asyncio.run(p.reply(message(text=TEXT),cfg));sent(s,result)
 assert result['reply'] and not p.interaction.view(SCOPE)['entries']

def test_disabled_or_changed_setting_discards_pending_feedback(tmp_path):
 p,s,q,_,_,cfg=fixture(tmp_path);p.interaction.configure(SCOPE,0,True);q.return_value=answer(choice())
 result=asyncio.run(p.reply(message(text=TEXT),cfg));p.interaction.configure(SCOPE,1,False);sent(s,result)
 assert not p.interaction.view(SCOPE)['entries']

def test_admin_removal_during_generation_cannot_be_undone_by_old_model_result(tmp_path):
 p,s,q,_,_,cfg=fixture(tmp_path);p.interaction.configure(SCOPE,0,True);q.return_value=answer(choice())
 sent(s,asyncio.run(p.reply(message(text=TEXT),cfg)));entry=p.interaction.view(SCOPE)['entries'][0]
 async def generate(*args,**kwargs):
  p.interaction.remove(SCOPE,PEER,'support',entry['revision']);return answer(choice())
 q.side_effect=generate;result=asyncio.run(p.reply(message('101',TEXT),cfg));sent(s,result)
 assert not p.interaction.view(SCOPE)['entries']

def test_failed_or_uncertain_delivery_does_not_save_preferences(tmp_path):
 p,s,q,_,_,cfg=fixture(tmp_path);p.interaction.configure(SCOPE,0,True);q.return_value=answer(choice())
 result=asyncio.run(p.reply(message(text=TEXT),cfg));assert s.delivery(result['id'],'sending');assert s.delivery(result['id'],'uncertain')
 assert not p.interaction.view(SCOPE)['entries']

def test_group_preferences_are_per_member_and_private_role_scopes_do_not_leak(tmp_path):
 g,p,q,_,active,cfg,_=setup(tmp_path);p.interaction.configure(GSCOPE,0,True)
 q.return_value=answer(choice());result=asyncio.run(g.reply(event(text=TEXT),cfg));sent(g.store,result)
 entries=p.interaction.view(GSCOPE)['entries'];assert len(entries)==1 and entries[0]['member_id']==PEER
 assert not p.interaction.view(SCOPE)['entries']
 q.return_value=answer();asyncio.run(g.reply(event('101',text='你好',user_id=OTHER),cfg))
 assert '等本人询问再给攻略' not in q.call_args.args[0][0]['content']
 assert 'interaction_preference' in q.call_args.kwargs['response_schema']['properties']
 assert not p.interaction.view(('group',BOT,OTHER,ROLE))['entries']

def test_group_cannot_save_the_private_sharing_slot(tmp_path):
 g,p,q,_,_,cfg,_=setup(tmp_path)
 text='以后多发点角色玩法。'
 q.return_value=answer(choice('多分享角色玩法。','sharing',text))
 result=asyncio.run(g.reply(event(text=text),cfg));sent(g.store,result)
 fields=q.call_args.kwargs['response_schema']['properties']['interaction_preference']
 assert 'sharing' not in fields['anyOf'][1]['properties']['slot']['enum']
 assert 'sharing' not in p.interaction.view(GSCOPE)['slots']
 assert p.interaction.view(GSCOPE)['entries']==[]


def test_quoted_media_and_unmentioned_messages_never_offer_learning(tmp_path):
 p,s,q,_,_,cfg=fixture(tmp_path);p.interaction.configure(SCOPE,0,True)
 asyncio.run(p.reply({**message(text=TEXT),'reply_to':'1000'},cfg))
 assert 'interaction_preference' not in q.call_args.kwargs['response_schema']['properties']
 g,p,q,_,_,cfg,_=setup(tmp_path/'group');p.interaction.configure(GSCOPE,0,True);cfg['group_response_tier']=4
 q.return_value=json.dumps({'action':None,'say':'こんにちは。','translation':'你好。','respond':True})
 asyncio.run(g.reply(event(text=TEXT,mentioned=False),cfg))
 assert 'interaction_preference' not in q.call_args.kwargs['response_schema']['properties']

def test_group_silence_or_mixed_batch_never_saves_feedback(tmp_path):
 g,p,q,_,_,cfg,_=setup(tmp_path);p.interaction.configure(GSCOPE,0,True)
 cfg['group_response_tier']=4
 q.return_value=json.dumps({'action':None,'say':'','translation':'','respond':False})
 asyncio.run(g.reply(event(text=TEXT,mentioned=False),cfg))
 assert not p.interaction.view(GSCOPE)['entries']

def test_lookup_final_drops_feedback_proposal_and_does_not_run_extra_classifier(tmp_path):
 from test_qq_bounded_search import action
 from server.qq_web import QQWeb
 from unittest.mock import AsyncMock
 p,s,q,_,_,cfg=fixture(tmp_path);p.interaction.configure(SCOPE,0,True);cfg.update(auto_web=True,web_search=True)
 p.web=QQWeb(AsyncMock(return_value={'text':'Title: Public\nURL: https://example.com\nContent: Test'}))
 q.side_effect=[json.dumps({'action':None,'say':'','translation':'','interaction_preference':None,'web_request':{'kind':'search','value':'VAE'}}),
                json.dumps(action(query='VAE')),json.dumps(action('finish')),
                json.dumps({'action':None,'say':'確認した。','translation':'查到了。'})]
 result=asyncio.run(p.reply(message(text='VAE是什么'),cfg));sent(s,result)
 assert q.await_count==4 and 'interaction_preference' not in q.call_args.kwargs['response_schema']['properties']
 assert not p.interaction.view(SCOPE)['entries']

def test_admin_routes_default_on_require_role_revision_and_cannot_delete_foreign_person(tmp_path):
 app,s,q,active,cfg,file,_=console_fixture(tmp_path)
 async def run():
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',2)),base_url='http://127.0.0.1') as c:
   fields={'bot_id':BOT,'user_id':PEER};route='/qq/interaction'
   assert (await c.get(route,params=fields)).status_code==401
   c.headers['Authorization']='Bearer '+cfg['token'];assert (await c.get(route,params=fields)).status_code==401
   c.headers['Authorization']='Bearer '+cfg['console_token'];view=(await c.get(route,params=fields)).json();assert view['enabled']
   body={**fields,'character_id':active['character_id'],'operation':'configure','revision':0,'enabled':True}
   assert (await c.post(route,json={**body,'character_id':'kurisu'})).status_code==409
   assert (await c.post(route,json=body)).status_code==200
   assert (await c.post(route,json=body)).status_code==409
   assert (await c.post(route,json={**fields,'character_id':active['character_id'],'operation':'remove','member_id':OTHER,'slot':'tone','revision':1})).status_code==400
 asyncio.run(run());q.assert_not_awaited()

def test_existing_preferences_guide_quoted_reply_without_learning_from_quote(tmp_path):
 p,s,q,_,_,cfg=fixture(tmp_path);p.interaction.configure(SCOPE,0,True);q.return_value=answer(choice())
 sent(s,asyncio.run(p.reply(message(text=TEXT),cfg)))
 q.return_value=json.dumps({'action':None,'say':'うん。','translation':'嗯。'})
 asyncio.run(p.reply({**message('101','这次想聊聊刚才那句话'),'reply_to':'200'},cfg))
 assert '等本人询问再给攻略' in q.call_args.args[0][0]['content']
 assert 'interaction_preference' not in q.call_args.kwargs['response_schema']['properties']

def test_duplicate_event_and_admin_delete_do_not_recreate_preferences(tmp_path):
 p,s,q,_,_,cfg=fixture(tmp_path);p.interaction.configure(SCOPE,0,True);q.return_value=answer(choice())
 value=message(text=TEXT);result=asyncio.run(p.reply(value,cfg));sent(s,result)
 entry=p.interaction.view(SCOPE)['entries'][0];p.interaction.remove(SCOPE,PEER,'support',entry['revision'])
 assert asyncio.run(p.reply(value,cfg))['duplicate'] and q.await_count==1
 assert not p.interaction.view(SCOPE)['entries']

def test_stated_preference_saves_by_default_without_remember_command_or_settings_row(tmp_path):
 p,s,q,_,_,cfg=fixture(tmp_path)
 text='我不喜欢聊天时被连续追问'
 q.return_value=answer(choice('聊天时减少连续追问','questions',text))
 result=asyncio.run(p.reply(message(text=text),cfg));sent(s,result)
 assert p.interaction.view(SCOPE)['entries'][0]['source_quote']==text and q.await_count==1
 with closing(s.connect()) as db:
  assert db.execute("SELECT count(*) FROM qq_fun_settings WHERE feature='interaction'").fetchone()[0]==0

def test_explicit_off_is_preserved_after_reopening_and_other_features_stay_default_off(tmp_path):
 p,s,q,_,_,cfg=fixture(tmp_path);p.interaction.configure(SCOPE,0,False)
 assert QQInteraction(p).settings(SCOPE)=={'enabled':False,'revision':1}
 q.return_value=json.dumps({'action':None,'say':'うん。','translation':'嗯。'})
 result=asyncio.run(p.reply(message(text=TEXT),cfg));sent(s,result)
 assert 'interaction_preference' not in q.call_args.kwargs['response_schema']['properties']
 assert not p.interaction.view(SCOPE)['entries']
 assert not p.games.settings(SCOPE)['enabled'] and not p.memes.settings(SCOPE)['enabled']

def test_group_default_learning_commits_without_creating_settings_and_stays_member_scoped(tmp_path):
 g,p,q,_,_,cfg,_=setup(tmp_path)
 q.return_value=answer(choice());sent(g.store,asyncio.run(g.reply(event(text=TEXT),cfg)))
 assert p.interaction.view(GSCOPE)['entries'][0]['member_id']==PEER
 assert p.interaction.view(SCOPE)['entries']==[]
