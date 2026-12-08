import asyncio
from contextlib import closing
import json
import sqlite3
import httpx
import pytest
from server.qq_image_memory import QQImageMemory
from test_qq_media import fixture as media_fixture,png,URL
from test_qq_group_media import fixture as group_fixture
from test_qq_channel import message,console_fixture,BOT,PEER
from test_qq_groups import event,GROUP,OTHER
from test_qq_episodes import Encoder
from test_qq_auto_web import plan

ROLE='lou-codevein2';SCOPE=('private',BOT,PEER,ROLE);GSCOPE=('group',BOT,GROUP,ROLE)
NOTE={'image':1,'title':'黑猫与红围巾','summary':'一只黑猫戴着红色围巾，坐在窗边。','visible_text':'','tags':['猫','红围巾']}
MISSING=object()


def response(notes=MISSING,*,group=False,respond=True):
 data={'action':None,'say':'かわいいね。' if respond else '','translation':'很可爱。' if respond else ''}
 if group:data['respond']=respond
 if notes is not MISSING:data['image_memories']=notes
 return json.dumps(data,ensure_ascii=False)


def ready(path):
 p,media,q,downloads,cfg=media_fixture(path);cfg.update(enabled=True)
 p.config_provider=lambda:cfg;p.image_memory=QQImageMemory(p,Encoder())
 return p,media,q,downloads,cfg


def enable(p,scope=SCOPE,**change):
 cfg=p.image_memory.settings(scope);p.image_memory.change(scope,cfg['revision'],'configure',capture=True,recall=True,**change) if not change else p.image_memory.change(scope,cfg['revision'],'configure',**({'capture':True,'recall':True}|change))


def capture(p,q,cfg,mid='100',notes=None,**extra):
 q.return_value=response([NOTE] if notes is None else notes)
 return asyncio.run(p.reply({**message(mid,text='看看这张图'),'image_url':URL,**extra},cfg))


def test_default_off_does_not_add_note_field_or_save_and_uses_existing_one_vision(tmp_path):
 p,_,q,downloads,cfg=ready(tmp_path);q.return_value=response()
 result=asyncio.run(p.reply({**message(text=''),'image_url':URL},cfg))
 assert q.await_count==1 and downloads==[URL] and 'image_memories' not in q.call_args.kwargs['response_schema']['properties']
 assert p.image_memory.rows(SCOPE)==[] and not p.image_memory.settings(SCOPE)['capture']
 assert 'image text-memory capabilities' in q.call_args.args[0][0]['content']


def test_current_image_saved_once_as_text_with_host_source_and_no_pixels_or_url(tmp_path):
 p,_,q,downloads,cfg=ready(tmp_path);enable(p)
 result=capture(p,q,cfg);rows=p.image_memory.rows(SCOPE);assert len(rows)==1
 row=rows[0];assert row['title']==NOTE['title'] and row['message_id']=='100' and row['image_index']==1 and row['source_user']==PEER
 assert result['reply']=='很可爱。' and p.store.turn(result['id'])['reply']==result['reply']
 assert q.await_count==1 and downloads==[URL]
 frame=q.call_args.kwargs['visual_context']['frame']['dataBase64']
 assert URL.encode() not in p.store.path.read_bytes() and frame[:80].encode() not in p.store.path.read_bytes()
 before=p.image_memory.settings(SCOPE);assert asyncio.run(p.reply({**message(text='看看这张图'),'image_url':URL},cfg))['duplicate']
 assert q.await_count==1 and len(p.image_memory.rows(SCOPE))==1 and p.image_memory.settings(SCOPE)==before


def test_multi_image_indices_keep_actual_attachment_order_and_one_query(tmp_path):
 p,media,q,downloads,cfg=ready(tmp_path);enable(p)
 urls=[URL+'&image='+str(i) for i in (1,2,3)]
 def download(url):downloads.append(url);return png((30+urls.index(url),30))
 media.downloader=download
 q.return_value=response([{**NOTE,'image':3,'title':'第三张'},{**NOTE,'image':1,'title':'第一张'}])
 result=asyncio.run(p.reply({**message(text='这三张图'),'image_urls':urls},cfg))
 assert q.await_count==1 and downloads==urls and len(q.call_args.kwargs['visual_context']['frames'])==3
 assert {(row['image_index'],row['title']) for row in p.image_memory.rows(SCOPE)}=={(1,'第一张'),(3,'第三张')}
 assert result['reply']=='很可爱。'


@pytest.mark.parametrize('notes',[[{**NOTE,'image':2}],[NOTE,NOTE],[{**NOTE,'title':''}],[{**NOTE,'url':'https://example.com'}],[{**NOTE,'visible_text':123}]])
def test_bad_note_proposal_keeps_ordinary_reply_and_never_claims_saved(tmp_path,notes):
 p,_,q,_,cfg=ready(tmp_path);enable(p);result=capture(p,q,cfg,notes=notes)
 assert result['reply']=='很可爱。' and not p.image_memory.rows(SCOPE) and p.image_memory.settings(SCOPE)['revision']==1


@pytest.mark.parametrize('condition',['capture_off','vision_off','decode_failure','empty_proposal'])
def test_no_actual_vision_or_no_consent_never_saves(tmp_path,condition):
 p,media,q,downloads,cfg=ready(tmp_path);enable(p,capture=condition!='capture_off')
 if condition=='vision_off':cfg['receive_images']=False
 if condition=='decode_failure':media.downloader=lambda url:b'not an image'
 q.return_value=response([]) if condition=='empty_proposal' else response()
 result=asyncio.run(p.reply({**message(text=''),'image_url':URL},cfg))
 assert not p.image_memory.rows(SCOPE) and '已保存' not in result['reply']


@pytest.mark.parametrize('change',['switch','role','peer'])
def test_revocation_during_generation_discards_note_without_losing_text(tmp_path,change):
 p,_,q,_,cfg=ready(tmp_path);enable(p)
 async def generated(*args,**kwargs):
  if change=='switch':enable(p,capture=False)
  elif change=='role':p.active()['character_id']='kurisu'
  else:p.store.set_peer_control(BOT,PEER,True,0)
  return response([NOTE])
 q.side_effect=generated
 result=asyncio.run(p.reply({**message(),'image_url':URL},cfg))
 assert result['reply']=='很可爱。' and not p.image_memory.rows(SCOPE)


def test_dedup_preserves_manual_edits_and_disabled_records_on_repost(tmp_path):
 p,_,q,_,cfg=ready(tmp_path);enable(p);capture(p,q,cfg);row=p.image_memory.rows(SCOPE)[0]
 p.image_memory.change(SCOPE,p.image_memory.settings(SCOPE)['revision'],'edit',id=row['id'],note_revision=row['revision'],title='修订标题',summary='修订后的画面说明',visible_text='确切文字',tags=['修订'])
 row=p.image_memory.rows(SCOPE)[0];assert row['edited'] and row['revision']==2
 p.image_memory.change(SCOPE,p.image_memory.settings(SCOPE)['revision'],'toggle',id=row['id'],note_revision=row['revision'],enabled=False)
 q.return_value=response();asyncio.run(p.reply({**message('101'),'image_url':URL},cfg))
 assert len(p.image_memory.rows(SCOPE))==1 and p.image_memory.rows(SCOPE)[0]['title']=='修订标题' and not p.image_memory.rows(SCOPE)[0]['enabled']
 assert 'image_memories' not in q.call_args.kwargs['response_schema']['properties']
 assert p.image_memory.search(SCOPE,'修订')['entries']==[]


def test_scope_limits_and_persistence_do_not_change_sticker_library(tmp_path,monkeypatch):
 monkeypatch.setattr('server.qq_image_memory.LIMIT',1)
 p,media,q,downloads,cfg=ready(tmp_path);enable(p);before=media.stickers.snapshot();capture(p,q,cfg)
 q.return_value=response();media.downloader=lambda url:png((60,60));asyncio.run(p.reply({**message('101'),'image_url':URL+'&new=1'},cfg))
 assert len(p.image_memory.rows(SCOPE))==1 and media.stickers.snapshot()==before
 assert p.image_memory.view(SCOPE)['limit']==1
 assert QQImageMemory(p,Encoder()).rows(SCOPE)==p.image_memory.rows(SCOPE)
 for scope in [('private',BOT,OTHER,ROLE),('private',BOT,PEER,'kurisu'),GSCOPE,('private','888888888',PEER,ROLE)]:assert p.image_memory.rows(scope)==[]


def test_local_semantic_recall_uses_two_calls_and_returns_only_old_text_sources(tmp_path):
 p,_,q,_,cfg=ready(tmp_path);enable(p);capture(p,q,cfg)
 q.reset_mock();q.side_effect=[plan('image_recall','戴围巾的猫'),json.dumps({'action':None,'say':'赤いマフラーの黒猫だったね。','translation':'我记得是那只戴红围巾的黑猫。'})]
 result=asyncio.run(p.reply(message('101','我之前那张猫的照片里有什么'),cfg))
 assert q.await_count==2 and result['reply']=='我记得是那只戴红围巾的黑猫。'
 final=q.call_args;assert '红色围巾' in final.args[0][-1]['content'] and 'dataBase64' not in json.dumps(final.args) and 'visual_context' not in final.kwargs
 assert 'web_request' not in final.kwargs['response_schema']['properties']
 assert p.store.turn(result['id'])['search_state']=='image_ready'


def test_recall_off_and_ordinary_chat_do_not_run_local_index_or_extra_calls(tmp_path):
 p,_,q,_,cfg=ready(tmp_path);enable(p,recall=False);capture(p,q,cfg);q.return_value=response();q.reset_mock()
 asyncio.run(p.reply(message('101','你好'),cfg));assert q.await_count==1 and not p.image_memory.encoder.calls
 assert 'web_request' not in q.call_args.kwargs['response_schema']['properties']
 enable(p,capture=False,recall=True);q.return_value=json.dumps({'action':None,'say':'はい。','translation':'好的。','web_request':None})
 asyncio.run(p.reply(message('102','随便聊聊'),cfg));assert q.await_count==2 and not p.image_memory.encoder.calls


def test_long_notes_index_in_chunks_but_recall_returns_distinct_pictures(tmp_path):
 p,media,q,_,cfg=ready(tmp_path);enable(p)
 long={**NOTE,'summary':'蓝色游戏长剑，'*80,'visible_text':'画面文字。'*80}
 capture(p,q,cfg,notes=[long]);media.downloader=lambda url:png((80,50));capture(p,q,cfg,'101',notes=[{**NOTE,'title':'另一张'}],image_url=URL+'&second=1')
 result=p.image_memory.search(SCOPE,'长剑与小猫')
 assert result['state']=='ready' and len(result['entries'])==2 and len({entry['note_id'] for entry in result['entries']})==2
 assert result['eligible']>2


@pytest.mark.parametrize('phase',['index','final'])
def test_disable_or_delete_during_recall_cancels_old_evidence(tmp_path,phase):
 p,_,q,_,cfg=ready(tmp_path);enable(p);capture(p,q,cfg);row=p.image_memory.rows(SCOPE)[0]
 if phase=='index':
  original=p.image_memory.encoder.encode
  def encode(texts):
   p.image_memory.change(SCOPE,p.image_memory.settings(SCOPE)['revision'],'remove',id=row['id'],note_revision=row['revision']);p.image_memory.encoder.encode=original;return original(texts)
  p.image_memory.encoder.encode=encode
  assert p.image_memory.search(SCOPE,'猫')['state']=='cancelled'
 else:
  q.reset_mock()
  async def generate(*args,**kwargs):
   if q.await_count==1:return plan('image_recall','猫')
   enable(p,recall=False);return response()
  q.side_effect=generate;result=asyncio.run(p.reply(message('101','还记得猫的照片吗'),cfg));assert not result['reply']


def test_capture_transaction_failure_preserves_text_without_false_receipt(tmp_path):
 p,_,q,_,cfg=ready(tmp_path);enable(p)
 with closing(p.store.connect()) as db,db:db.execute("CREATE TRIGGER reject_image_note BEFORE INSERT ON qq_image_memories BEGIN SELECT RAISE(ABORT,'synthetic disk failure'); END")
 result=capture(p,q,cfg);assert result['reply']=='很可爱。' and not p.image_memory.rows(SCOPE)


def test_group_notes_are_group_scoped_and_current_ignored_sources_stop_participating(tmp_path):
 group,p,q,_,_,cfg,downloads,media=group_fixture(tmp_path);cfg['group_receive_images']=True;p.image_memory=QQImageMemory(p,Encoder());enable(p,GSCOPE)
 q.return_value=response([NOTE]);result=asyncio.run(group.reply(event(text='',image_url=URL),cfg))
 assert result['reply']=='很可爱。' and len(p.image_memory.rows(GSCOPE))==1
 assert p.image_memory.rows(SCOPE)==[] and p.image_memory.rows(('group',BOT,OTHER,ROLE))==[]
 profile=group.profiles.read(BOT,GROUP);group.profiles.save(BOT,GROUP,profile['character_id'],False,profile['revision'],ignored_members=[PEER])
 assert p.image_memory.search(GSCOPE,'猫',group=group)['entries']==[]
 q.return_value=response();asyncio.run(group.reply(event('101',text='',image_url=URL+'&other=1',timestamp=int(p.clock())+1),cfg))
 assert 'image_memories' not in q.call_args.kwargs['response_schema']['properties'] and len(p.image_memory.rows(GSCOPE))==1


def test_group_silence_does_not_create_picture_notes(tmp_path):
 group,p,q,_,_,cfg,_,_=group_fixture(tmp_path);cfg['group_receive_images']=True;p.image_memory=QQImageMemory(p,Encoder());enable(p,GSCOPE)
 cfg['group_response_tier']=4
 q.return_value=response([NOTE],group=True,respond=False)
 result=asyncio.run(group.reply(event(text='',image_url=URL,mentioned=False),cfg));assert result['state']=='silent' and not p.image_memory.rows(GSCOPE)


def test_admin_routes_require_current_role_scope_revision_and_no_arbitrary_image_import(tmp_path):
 app,store,q,role,cfg,file,memory=console_fixture(tmp_path)
 async def run():
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',1)),base_url='http://127.0.0.1') as client:
   path=f'/qq/image-memory?bot_id={BOT}&user_id={PEER}'
   assert (await client.get(path)).status_code==401
   client.headers['Authorization']='Bearer '+cfg['token'];assert (await client.get(path)).status_code==401
   client.headers['Authorization']='Bearer '+cfg['console_token'];view=(await client.get(path)).json();assert not view['capture'] and not view['recall'] and view['stored']==0
   body={'bot_id':BOT,'user_id':PEER,'character_id':ROLE,'operation':'configure','revision':0,'capture':True,'recall':False}
   assert (await client.post('/qq/image-memory',json=body)).status_code==200
   assert (await client.post('/qq/image-memory',json=body)).status_code==409
   assert (await client.post('/qq/image-memory',json={**body,'character_id':'kurisu'})).status_code==409
   assert (await client.get(path+'&file=C:/secret')).status_code==400
   assert (await client.post('/qq/image-memory',json={**body,'operation':'import','url':'https://example.com/photo'})).status_code==400
   assert (await client.post('/qq/image-memory',json={**body,'revision':1,'capture':False,'q':{}})).status_code==400
   assert (await client.get(path)).json()['capture'] is True
   assert (await client.post('/qq/image-memory',content='x'*16385)).status_code==413
 asyncio.run(run());q.assert_not_awaited()


def test_same_pixels_from_different_friends_or_group_members_do_not_merge_identity(tmp_path):
 p,_,q,_,cfg=ready(tmp_path);enable(p);capture(p,q,cfg)
 other='222222222';cfg['allowed_users'].append(other);other_scope=('private',BOT,other,ROLE);enable(p,other_scope)
 capture(p,q,cfg,'101',user_id=other)
 assert len(p.image_memory.rows(SCOPE))==len(p.image_memory.rows(other_scope))==1
 assert p.image_memory.rows(other_scope)[0]['source_user']==other


def test_manual_edits_refresh_vectors_and_stale_editor_cannot_overwrite(tmp_path):
 p,_,q,_,cfg=ready(tmp_path);enable(p);capture(p,q,cfg);entry=p.image_memory.rows(SCOPE)[0]
 p.image_memory.search(SCOPE,'猫');revision=p.image_memory.settings(SCOPE)['revision']
 fields={'id':entry['id'],'note_revision':entry['revision'],'title':'管理员更正','summary':'画面是红色的游戏菜单，不是猫。','visible_text':'LP 120','tags':['更正']}
 p.image_memory.change(SCOPE,revision,'edit',**fields)
 with pytest.raises(Exception) as error:p.image_memory.change(SCOPE,revision,'edit',**fields)
 assert error.value.status_code==409
 result=p.image_memory.search(SCOPE,'游戏菜单');assert result['entries'][0]['edited'] and result['entries'][0]['visible_text']=='LP 120'
 assert any('游戏菜单' in text for batch in p.image_memory.encoder.calls for text in batch)


def test_picture_recall_permission_cannot_enable_public_search(tmp_path):
 p,_,q,_,cfg=ready(tmp_path);enable(p,capture=False,recall=True)
 q.return_value=plan('search','公开天气');result=asyncio.run(p.reply(message(text='公开天气'),cfg))
 assert q.await_count==1 and not result['reply']


def test_group_profile_change_during_cpu_recall_cancels_old_sources(tmp_path):
 group,p,q,_,_,cfg,_,_=group_fixture(tmp_path);cfg['group_receive_images']=True;p.image_memory=QQImageMemory(p,Encoder());enable(p,GSCOPE)
 q.return_value=response([NOTE]);asyncio.run(group.reply(event(text='',image_url=URL),cfg))
 original=p.image_memory.encoder.encode
 def encode(texts):
  profile=group.profiles.read(BOT,GROUP);group.profiles.save(BOT,GROUP,profile['character_id'],False,profile['revision'],ignored_members=[PEER]);p.image_memory.encoder.encode=original;return original(texts)
 p.image_memory.encoder.encode=encode
 result=p.image_memory.search(GSCOPE,'猫',group=group);assert result['state']=='cancelled' and result['entries']==[]


@pytest.mark.parametrize('kind',['photo','meme'])
def test_image_notes_and_shared_sticker_learning_remain_independent_in_one_vision_call(tmp_path,kind):
 from test_qq_sticker_learning import NOTE as STICKER_NOTE
 p,_,q,_,cfg=ready(tmp_path);cfg['auto_collect_stickers']=True;enable(p)
 data=json.loads(response([NOTE] if kind=='photo' else []));data['sticker_collect']=None if kind=='photo' else STICKER_NOTE
 q.return_value=json.dumps(data,ensure_ascii=False)
 asyncio.run(p.reply({**message(),'image_url':URL},cfg))
 assert q.await_count==1 and len(p.image_memory.rows(SCOPE))==(1 if kind=='photo' else 0)
 assert len(p.sticker_learning.view()['entries'])==(0 if kind=='photo' else 1)
