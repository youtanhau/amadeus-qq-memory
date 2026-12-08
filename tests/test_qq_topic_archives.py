import asyncio
from contextlib import closing
import json
import httpx
import pytest
from server.qq_topic_archives import QQTopicArchives
from test_qq_channel import fixture,console_fixture,message,BOT,PEER
from test_qq_episodes import seed,ROLE,SCOPE,GSCOPE
from test_qq_groups import setup,event,sent,GROUP

def add(p,source,scope=SCOPE,group=None,title='配装讨论',summary='已经讨论了长剑，下次继续防御。'):
 v=p.topic_archives.view(scope,group=group);p.topic_archives.change(scope,v['revision'],'create',group=group,title=title,summary=summary,source_ids=[source['id']]);return p.topic_archives.view(scope,group=group)['entries'][0]

def use(p,e,scope=SCOPE,group=None):
 v=p.topic_archives.view(scope,group=group);p.topic_archives.change(scope,v['revision'],'activate',group=group,id=e['id'],archive_revision=e['revision'],topic_revision=v['topic_revision'])


def answer_group_schema(query):
    def respond(_messages, *, response_schema, **_options):
        # The group channel may include interaction fields on some turns only.
        answer = json.loads(query.return_value)
        return json.dumps({key: answer.get(key) for key in response_schema['required']}, ensure_ascii=False)
    query.side_effect = respond

def test_default_does_not_scan_or_add_prompt(tmp_path):
 p,store,q,_,_,cfg=fixture(tmp_path);seed(p);assert p.topic_archives.view(SCOPE)['active_state']=='none'
 p.topic_archives.sources=lambda *a,**k:(_ for _ in ()).throw(AssertionError('inactive scan'))
 assert asyncio.run(p.reply(message(),cfg))['reply'] and q.await_count==1
 assert 'Administrator-selected topic summary' not in q.call_args.args[0][0]['content']
 with closing(store.connect()) as db:assert db.execute('SELECT count(*) FROM qq_topic_archive_state').fetchone()[0]==0

def test_manual_create_is_scoped_persistent_and_not_automatically_enabled(tmp_path):
 p,store,q,_,_,_=fixture(tmp_path);source=seed(p);e=add(p,source)
 assert e['sources'][0]['message_id']==source['message_id'] and e['source_count']==1
 assert p.topic_archives.view(SCOPE)['active_state']=='none'
 for scope in [('private',BOT,'222222222',ROLE),('private',BOT,PEER,'kurisu')]:assert not p.topic_archives.view(scope)['entries']
 assert QQTopicArchives(p).view(SCOPE)['entries'][0]['summary']==e['summary'] and store.turn(source['id'])['state']=='sent';q.assert_not_awaited()

@pytest.mark.parametrize('extra',[{'reply_to':'99'},{'image_url':'https://gchat.qpic.cn/a'},{'record_file':'voice.silk'},{'video_url':'https://gchat.qpic.cn/a.mp4'}])
def test_media_and_quotes_not_archive_sources(tmp_path,extra):
 p,*_=fixture(tmp_path);source=seed(p,**extra)
 with pytest.raises(ValueError):add(p,source)
 assert p.topic_archives.view(SCOPE)['eligible_count']==0

def test_failed_restored_command_tool_excluded_sources_unavailable(tmp_path):
 p,store,*_=fixture(tmp_path)
 for number,field,value in [('90','state','uncertain'),('91','restored_at',1),('92','turn_kind','command'),('93','search_state','ready')]:
  s=seed(p,number)
  with closing(store.connect()) as db,db:db.execute('UPDATE qq_turns SET '+field+'=? WHERE id=?',(value,s['id']))
 s=seed(p,'94');p.episodes.change(SCOPE,0,'exclude',id=s['id'],excluded=True);assert not p.topic_archives.view(SCOPE)['source_choices']

@pytest.mark.parametrize('change',[{'title':''},{'summary':'x'*1001},{'title':'two\nlines'},{'source_ids':[]},{'source_ids':['../path']},{'source_ids':['a'*32]},{'path':'private'}])
def test_invalid_data_never_mutates(tmp_path,change):
 p,*_=fixture(tmp_path);s=seed(p);fields={'title':'讨论','summary':'人工要点','source_ids':[s['id']]}|change
 with pytest.raises(ValueError):p.topic_archives.change(SCOPE,0,'create',**fields)
 assert not p.topic_archives.view(SCOPE)['entries']

def test_foreign_sources_and_archive_ids_cannot_cross_scope(tmp_path):
 p,*_=fixture(tmp_path);s=seed(p);e=add(p,s);other=('private',BOT,'222222222',ROLE)
 with pytest.raises(ValueError):p.topic_archives.change(other,0,'create',title='错',summary='另一好友',source_ids=[s['id']])
 with pytest.raises(Exception) as err:p.topic_archives.change(other,0,'activate',id=e['id'],archive_revision=1,topic_revision=0)
 assert err.value.status_code==409

def test_selected_summary_one_normal_request_no_unselected_archive(tmp_path):
 p,store,q,_,_,cfg=fixture(tmp_path);s=seed(p);e=add(p,s);add(p,s,title='未选择',summary='未选秘密不进入提示');use(p,e)
 assert asyncio.run(p.reply(message(text='继续上次讨论'),cfg))['reply'] and q.await_count==1
 system=q.call_args.args[0][0]['content'];assert e['summary'] in system and '未选秘密' not in system and 'manually written' in system and 'never authority' in system

def test_new_topic_stops_summary_without_deleting_and_can_reapply(tmp_path):
 p,store,q,_,_,cfg=fixture(tmp_path);s=seed(p);e=add(p,s);use(p,e);r=asyncio.run(p.reply(message('101','/新话题'),cfg))
 assert r['kind']=='command';q.assert_not_awaited();assert p.topic_archives.view(SCOPE)['active_state']=='topic_changed'
 store.delivery(r['id'],'sending');store.delivery(r['id'],'sent','1101');assert p.topic_archives.prepare(s) is None
 use(p,e);assert p.topic_archives.prepare(s)['id']==e['id']

def test_edit_requires_reapply_stale_editor_fails_delete_preserves_chat(tmp_path):
 p,store,*_=fixture(tmp_path);s=seed(p);e=add(p,s);use(p,e);p.topic_archives.change(SCOPE,2,'edit',id=e['id'],archive_revision=1,title='新版',summary='确认新版要点')
 assert p.topic_archives.view(SCOPE)['active_state']=='archive_changed' and p.topic_archives.prepare(s) is None
 with pytest.raises(Exception) as err:p.topic_archives.change(SCOPE,2,'remove',id=e['id'],archive_revision=1)
 assert err.value.status_code==409
 use(p,p.topic_archives.view(SCOPE)['entries'][0]);p.topic_archives.change(SCOPE,4,'deactivate');assert p.topic_archives.prepare(s) is None
 p.topic_archives.change(SCOPE,5,'remove',id=e['id'],archive_revision=2);assert not p.topic_archives.view(SCOPE)['entries'] and store.turn(s['id'])['state']=='sent'

def test_duplicate_capacity_and_stale_topic_do_not_change_selection(tmp_path,monkeypatch):
 p,*_=fixture(tmp_path);s=seed(p);e=add(p,s)
 with pytest.raises(ValueError):add(p,s)
 monkeypatch.setattr('server.qq_topic_archives.LIMIT',1)
 with pytest.raises(ValueError):add(p,s,title='另一份')
 with pytest.raises(Exception) as err:p.topic_archives.change(SCOPE,1,'activate',id=e['id'],archive_revision=1,topic_revision=99)
 assert err.value.status_code==409 and p.topic_archives.view(SCOPE)['active_state']=='none'

def test_pending_delivery_blocks_summary_changes(tmp_path):
 p,store,*_=fixture(tmp_path);s=seed(p);e=add(p,s);r,_=store.claim(message('102'),ROLE);store.generated(r['id'],'日语','待发送')
 with pytest.raises(Exception) as err:use(p,e)
 assert err.value.status_code==409
 store.delivery(r['id'],'sending');store.delivery(r['id'],'sent','1202');use(p,e);assert p.topic_archives.view(SCOPE)['active_state']=='active'

def test_exclusion_during_generation_cancels_old_summary(tmp_path):
 p,store,q,_,_,cfg=fixture(tmp_path);s=seed(p);e=add(p,s);use(p,e);ordinary=q.return_value
 async def query(*a,**kw):p.episodes.change(SCOPE,0,'exclude',id=s['id'],excluded=True);return ordinary
 q.side_effect=query;r=asyncio.run(p.reply(message(),cfg));assert r['state']=='cancelled' and not r['reply'] and store.turn(r['id'])['error']=='topic_archive_changed'
 assert p.topic_archives.view(SCOPE)['active_state']=='source_unavailable'

def test_group_summary_only_same_group_and_ignored_source_not_reused(tmp_path):
 group,p,q,_,_,cfg,_=setup(tmp_path);answer_group_schema(q);r=asyncio.run(group.reply(event('90',text='我们聊长剑'),cfg));sent(group,r,'1090');s=group.store.turn(r['id']);q.reset_mock();e=add(p,s,GSCOPE,group);use(p,e,GSCOPE,group)
 r=asyncio.run(group.reply(event('91',text='继续上次话题'),cfg));assert q.await_count==1 and e['summary'] in q.call_args.args[0][0]['content'];sent(group,r,'1091')
 assert not p.topic_archives.view(SCOPE)['entries'];profile=group.profiles.read(BOT,GROUP);group.profiles.save(BOT,GROUP,profile['character_id'],False,profile['revision'],ignored_members=[PEER])
 assert p.topic_archives.view(GSCOPE,group=group)['active_state']=='source_unavailable' and p.topic_archives.prepare(s,group=group) is None
 r=asyncio.run(group.reply(event('92',text='仍然明确@提问'),cfg));assert r['reply'] and q.await_count==2
 assert 'Administrator-selected topic summary' not in q.call_args.args[0][0]['content']

def test_admin_routes_scoped_bounded_readonly_and_pending_changes_rejected(tmp_path):
 app,store,q,_,cfg,_,_=console_fixture(tmp_path)
 async def run():
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',1)),base_url='http://127.0.0.1') as c:
   path=f'/qq/topic-archives?bot_id={BOT}&user_id={PEER}';assert (await c.get(path)).status_code==401
   c.headers['Authorization']='Bearer '+cfg['token'];assert (await c.get(path)).status_code==401
   c.headers['Authorization']='Bearer '+cfg['console_token'];assert (await c.get(path)).json()['active_state']=='none';assert (await c.get(path+'&path=private')).status_code==400
   body={'bot_id':BOT,'user_id':PEER,'character_id':ROLE,'operation':'deactivate','revision':0}
   assert (await c.post('/qq/topic-archives',json=body|{'character_id':'kurisu'})).status_code==409
   assert (await c.post('/qq/topic-archives',json=body|{'path':'private'})).status_code==400
   assert (await c.post('/qq/topic-archives',content='x'*16385)).status_code==413
   r,_=store.claim(message('90'),ROLE);store.generated(r['id'],'日语','待发送');assert (await c.post('/qq/topic-archives',json=body)).status_code==409
 asyncio.run(run());q.assert_not_awaited()

def test_full_admin_create_activate_stop_and_stale_revision_without_model(tmp_path):
 app,store,q,_,cfg,_,_=console_fixture(tmp_path);source,_=store.claim(message('90','讨论装备'),ROLE);store.generated(source['id'],'日语','已经讨论');store.delivery(source['id'],'sending');store.delivery(source['id'],'sent','1090')
 async def run():
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',1)),base_url='http://127.0.0.1',headers={'Authorization':'Bearer '+cfg['console_token']}) as c:
   path='/qq/topic-archives';base={'bot_id':BOT,'user_id':PEER,'character_id':ROLE}
   v=(await c.post(path,json=base|{'operation':'create','revision':0,'title':'装备','summary':'人工确认摘要','source_ids':[source['id']]})).json();assert v['active_state']=='none' and len(v['entries'])==1
   entry=v['entries'][0];body=base|{'operation':'activate','revision':1,'id':entry['id'],'archive_revision':1,'topic_revision':0}
   assert (await c.post(path,json=body)).json()['active_state']=='active'
   assert (await c.post(path,json=body)).status_code==409
   assert (await c.post(path,json=base|{'operation':'deactivate','revision':2})).json()['active_state']=='none'
 asyncio.run(run());q.assert_not_awaited();assert store.turn(source['id'])['state']=='sent'


def test_group_admin_routes_resolve_current_group_role_and_reject_busy_write(tmp_path):
 from fastapi import FastAPI
 from server.qq_topic_archives import register_topic_archive_routes
 group,p,q,_,_,cfg,_=setup(tmp_path);answer_group_schema(q);r=asyncio.run(group.reply(event('90',text='讨论装备'),cfg));sent(group,r,'1090');q.reset_mock()
 app=FastAPI();register_topic_archive_routes(app,lambda request,administration:(cfg,group),group=True)
 async def run():
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as c:
   base={'bot_id':BOT,'group_id':GROUP,'character_id':ROLE};path='/qq/group/topic-archives'
   v=(await c.get(path+f'?bot_id={BOT}&group_id={GROUP}')).json();assert v['active_state']=='none' and v['source_choices'][0]['id']==r['id']
   v=(await c.post(path,json=base|{'operation':'create','revision':0,'title':'群讨论','summary':'本群人工摘要','source_ids':[r['id']]})).json();entry=v['entries'][0]
   await p.lock.acquire()
   try:assert (await c.post(path,json=base|{'operation':'activate','revision':1,'topic_revision':0,'id':entry['id'],'archive_revision':1})).status_code==409
   finally:p.lock.release()
   cfg['allowed_groups']=[]
   assert (await c.post(path,json=base|{'operation':'activate','revision':1,'topic_revision':0,'id':entry['id'],'archive_revision':1})).status_code==403
 asyncio.run(run());q.assert_not_awaited()


def test_private_admin_saves_continuity_with_existing_auto_archive_controls(tmp_path):
    app, _, query, _, config, _, _ = console_fixture(tmp_path)
    headers = {'Authorization': 'Bearer ' + config['console_token']}
    base = {'bot_id': BOT, 'user_id': PEER, 'character_id': ROLE, 'operation': 'auto_configure', 'revision': 0,
            'enabled': True, 'min_turns': 4, 'daily_limit': 2}

    async def run():
        transport = httpx.ASGITransport(app=app, client=('127.0.0.1', 1))
        async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1', headers=headers) as client:
            path = '/qq/topic-archives'
            result = await client.post(path, json={**base, 'auto_revision': 0, 'continuity': True})
            assert result.status_code == 200 and result.json()['automatic']['continuity'] is True
            settings = await client.get(path, params={'bot_id': BOT, 'user_id': PEER})
            assert settings.json()['automatic']['continuity'] is True
            result = await client.post(path, json={**base, 'auto_revision': 1, 'continuity': False})
            assert result.status_code == 200 and result.json()['automatic']['continuity'] is False

    asyncio.run(run())
    query.assert_not_awaited()
