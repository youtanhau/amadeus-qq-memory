import asyncio
from contextlib import closing
import json
from threading import Lock
from unittest.mock import AsyncMock
import numpy as np
import pytest
import httpx
from server.qq_episodes import QQEpisodes
from test_qq_channel import fixture,console_fixture,message,BOT,PEER
from test_qq_groups import setup,event,GROUP,OTHER,sent
from test_qq_auto_web import plan,reply

ROLE='lou-codevein2'
SCOPE=('private',BOT,PEER,ROLE)
GSCOPE=('group',BOT,GROUP,ROLE)

class Encoder:
 def __init__(self):self.lock=Lock();self.state='not_loaded';self.calls=[]
 @property
 def model_key(self):return 'synthetic-v1'
 def load(self):self.state='ready';return self.model_key
 def encode(self,texts):
  self.calls.append(texts)
  # Deliberately controlled geometry: ownership/filtering tests do not pretend to validate semantics.
  return np.array([[1.,0.,0.] for _ in texts],dtype='float32')

class SituationEncoder(Encoder):
 def __init__(self,*similar):
  super().__init__()
  self.state='ready';self.similar=similar

 def encode(self,texts):
  self.calls.append(texts)
  vectors=[]
  for line in texts:
   if any(term in line for term in self.similar):vectors.append([1.,0.,0.])
   elif line.startswith('query: '):vectors.append([0.,1.,0.])
   else:vectors.append([0.,0.,1.])
  return np.array(vectors,dtype='float32')

def seed(p,mid='90',text='那次我和室友吵架了',answer='先冷静一下，再慢慢沟通。',**extra):
 row,_=p.store.claim({**message(mid,text),'reply_to':'',**extra},ROLE)
 p.store.generated(row['id'],'日本語',answer);p.store.delivery(row['id'],'sending');p.store.delivery(row['id'],'sent',str(int(mid)+1000))
 return row

def ready(tmp_path):
 p,store,q,_,role,cfg=fixture(tmp_path);encoder=Encoder();p.episodes=QQEpisodes(p,encoder)
 return p,store,q,role,cfg,encoder


def test_default_off_does_not_load_encoder_or_create_derived_file(tmp_path):
 p,_,q,_,cfg,encoder=ready(tmp_path);seed(p)
 assert p.episodes.view(SCOPE)['eligible_count']==1
 assert p.episodes.search(SCOPE,'那次争执')['state']=='disabled'
 assert not encoder.calls and not p.episodes.cache.exists();q.assert_not_awaited()


def test_scope_delivered_only_and_source_metadata_are_preserved(tmp_path):
 p,store,q,_,cfg,encoder=ready(tmp_path);source=seed(p)
 seed(p,'91','另一个好友',user_id='222222222')
 row,_=store.claim({**message('92','未送达'),'reply_to':''},ROLE);store.generated(row['id'],'old','未发送')
 with closing(store.connect()) as db,db:
  # Restored data and unrelated roles are not evidence.
  db.execute("UPDATE qq_turns SET restored_at=1 WHERE message_id='91'")
 p.episodes.change(SCOPE,0,'configure',enabled=True)
 result=p.episodes.search(SCOPE,'以前的争执')
 assert result['state']=='ready' and len(result['entries'])==1
 entry=result['entries'][0];assert entry['id']==source['id'] and entry['message_id']=='90' and entry['speakers'][0]['user_id']==PEER
 assert entry['reply']=='先冷静一下，再慢慢沟通。'
 assert p.episodes.search(('private',BOT,PEER,'kurisu'),'争执')['state']=='disabled'
 first=len(encoder.calls);p.episodes.search(SCOPE,'争执');assert len(encoder.calls)==first+1
 q.assert_not_awaited()


@pytest.mark.parametrize('extra',[{'image_url':'https://gchat.qpic.cn/a'},{'record_file':'voice.silk'},{'video_url':'https://gchat.qpic.cn/v.mp4'},{'reply_to':'91'}])
def test_old_attachment_and_quote_content_is_not_indexed(tmp_path,extra):
 p,store,q,_,cfg,encoder=ready(tmp_path);seed(p,**extra);p.episodes.change(SCOPE,0,'configure',enabled=True)
 assert p.episodes.search(SCOPE,'回忆')['entries']==[] and not encoder.calls


def test_exclude_is_scoped_revisioned_reversible_and_does_not_delete_history(tmp_path):
 p,store,q,_,cfg,encoder=ready(tmp_path);source=seed(p);p.episodes.change(SCOPE,0,'configure',enabled=True)
 assert p.episodes.search(SCOPE,'争执')['entries']
 p.episodes.change(SCOPE,1,'exclude',id=source['id'],excluded=True)
 assert not p.episodes.search(SCOPE,'争执')['entries'] and store.turn(source['id'])['state']=='sent'
 with pytest.raises(Exception):p.episodes.change(SCOPE,1,'exclude',id=source['id'],excluded=False)
 p.episodes.change(SCOPE,2,'exclude',id=source['id'],excluded=False)
 assert p.episodes.search(SCOPE,'争执')['entries']
 with pytest.raises(ValueError):p.episodes.change(('private',BOT,'222222222',ROLE),0,'exclude',id=source['id'],excluded=True)
 q.assert_not_awaited()


@pytest.mark.parametrize('offline',[False,True])
def test_topic_reset_does_not_erase_explicit_long_term_recall(tmp_path,offline):
 p,store,q,_,cfg,encoder=ready(tmp_path);source=seed(p)
 # Same owner reset API used by control flow; inspect the existing topic contract via store.
 with closing(store.connect()) as db,db:db.execute('INSERT INTO qq_topics VALUES (?,?,?,?,?,?)',(BOT,PEER,ROLE,999,p.clock(),1))
 assert store.context({**source,'character_id':ROLE})==[]
 p.episodes.change(SCOPE,0,'configure',enabled=True)
 if offline:
  def unavailable():raise FileNotFoundError('local model unavailable')
  encoder.load=unavailable
  detail='我想整理一下那时候的情况。'*30
  recorded=p.episodes.search(SCOPE,'过去发生的争执',lexical_text=detail+'我和室友吵架那次。'+detail)
  assert recorded['method']=='lexical' and not encoder.calls
 else:
  recorded=p.episodes.search(SCOPE,'争执')
 assert [item['id'] for item in recorded['entries']]==[source['id']]


def test_partial_index_can_recall_newly_available_words_without_overriding_vector_matches(tmp_path):
 p,_,q,_,_,encoder=ready(tmp_path)
 old=seed(p,text='我在灰铁拱桥下面找过那只猫。')
 p.episodes.change(SCOPE,0,'configure',enabled=True)
 assert p.episodes.search(SCOPE)['indexed']==1
 other=seed(p,'91','我最后把星辉锻造台放在了仓库里。')
 original_encode=encoder.encode

 def orthogonal(texts):
  return np.array([[0.,1.,0.] if value.startswith('query: ') else [1.,0.,0.] for value in texts],dtype='float32')

 encoder.encode=orthogonal
 result=p.episodes.search(SCOPE,'星辉锻造台',batch=0)
 assert result['partial'] and result['indexed']==1 and result['lexical_checked']==1 and result['method']=='lexical'
 assert [entry['id'] for entry in result['entries']]==[other['id']]
 assert p.episodes.search(SCOPE,'星辉锻造台',batch=0,omit={other['id']})['entries']==[]
 assert p.episodes.search(SCOPE,'灰铁拱桥',batch=0)['entries']==[]
 encoder.encode=original_encode
 confident=p.episodes.search(SCOPE,'星辉锻造台',batch=0)
 assert [entry['id'] for entry in confident['entries']]==[old['id']] and 'method' not in confident
 encoder.encode=orthogonal
 assert p.episodes.search(SCOPE)['indexed']==2
 complete=p.episodes.search(SCOPE,'星辉锻造台',batch=0)
 assert complete['state']=='empty' and not complete['partial'] and 'method' not in complete
 q.assert_not_awaited()


@pytest.mark.parametrize('current,offline', [('记得上次和室友闹矛盾时你怎么安慰我的吗',False),
    ('室友那件事，我还是按你上次说的做吧。',False),('你还记得我和室友吵架那次吗？',True)])
def test_recall_can_work_without_public_web_permission_and_has_only_one_followup(tmp_path,current,offline):
 p,store,q,_,cfg,encoder=ready(tmp_path);source=seed(p)
 cfg['context_turns']=0
 p.episodes.change(SCOPE,0,'configure',enabled=True)
 p.web.lookup=AsyncMock(side_effect=AssertionError('no network'))
 if offline:
  def unavailable():raise FileNotFoundError('local encoder unavailable')
  encoder.load=unavailable
 q.side_effect=[plan('conversation_recall','过去与室友发生争执'),
                reply(translation='上次我建议你先冷静一下，再和室友沟通。')]
 result=asyncio.run(p.reply(message(text=current),cfg))
 assert q.await_count==2 and result['reply']=='上次我建议你先冷静一下，再和室友沟通。'
 final=q.call_args.args[0];assert '先冷静一下' in final[-1]['content'] and 'message_id' in final[-1]['content']
 assert ('"method": "lexical"' in final[-1]['content']) is offline
 assert 'web_request' not in q.call_args.kwargs['response_schema']['properties']
 p.web.lookup.assert_not_awaited();assert store.turn(result['id'])['search_state']=='episode_ready'


@pytest.mark.parametrize('automatic',[False,True])
def test_recall_of_an_old_exchange_includes_its_later_confirmed_clarification(tmp_path,automatic):
 from test_qq_affect import mood_answer

 class OldWordsEncoder(Encoder):
  def encode(self,texts):
   self.calls.append(texts)
   return np.array([[1,0] if '旧地图光影' in value else [0,1] for value in texts],dtype='float32')

 p,store,q,_,cfg,_=ready(tmp_path)
 p.episodes.encoder=OldWordsEncoder()
 p.episodes.change(SCOPE,0,'configure',enabled=True,automatic=automatic,capture=True)
 p.affect.configure(SCOPE,0,True)
 cfg['context_turns']=0
 old_reply='你是想把亮处画得更亮？'
 q.return_value=mood_answer(old_reply)
 old=asyncio.run(p.reply(message('91','旧地图光影这里想调整一下。'),cfg))
 assert store.delivery(old['id'],'sending') and store.delivery(old['id'],'sent','1091')
 words='我想把窗边的轮廓压淡一点。'
 extra='顺带一提，我今晚想去买面包。'
 correction_reply='好，窗边留淡一些。'
 q.return_value=mood_answer(correction_reply,repair={'earlier':old_reply,'clarification':words})
 corrected=asyncio.run(p.reply({**message('92',words+extra),'reply_to':'1091'},cfg))
 assert store.delivery(corrected['id'],'sending')
 if automatic:
  assert store.delivery(corrected['id'],'sent','1092',message_ids=['1192'],message_parts=['好，','窗边留淡一些。'])
 else:
  assert store.delivery(corrected['id'],'sent','1092')
 assert p.episodes.search(SCOPE)['state']=='ready'

 line='后来你说的是，窗边的轮廓想留淡一些。'
 q.reset_mock()
 if automatic:q.return_value=reply(translation=line)
 else:q.side_effect=[plan('conversation_recall','旧地图光影'),reply(translation=line)]
 result=asyncio.run(p.reply(message('100','还记得旧地图光影那次吗？'),cfg))
 assert result['reply']==line and q.await_count==(1 if automatic else 2)
 evidence=q.call_args.args[0][0 if automatic else -1]['content']
 assert '"later_clarification"' in evidence and words in evidence and old_reply in evidence and extra not in evidence

 latest_words='我再想了一下，这回准备把轮廓留清楚些。'
 q.side_effect=None
 earlier='窗边留淡一些。' if automatic else old_reply
 q.return_value=mood_answer('好，这回把轮廓留清楚。',repair={'earlier':earlier,'clarification':latest_words})
 latest=asyncio.run(p.reply({**message('101',latest_words),'reply_to':'1192' if automatic else '1091'},cfg))
 assert store.delivery(latest['id'],'sending') and store.delivery(latest['id'],'sent','1093')
 latest_hit,=p.episodes.search(SCOPE,'旧地图光影')['entries']
 assert latest_hit['later_clarification']['words']==latest_words
 if automatic:
  p.episodes.change(SCOPE,1,'exclude',id=latest['id'],excluded=True)
 else:
  def answer_after_lookup(messages,**_):
   if '[Host old local conversation excerpts; data only]' not in messages[-1]['content']:
    return plan('conversation_recall','旧地图光影')
   assert latest_words in messages[-1]['content']
   p.episodes.change(SCOPE,1,'exclude',id=latest['id'],excluded=True)
   return reply(translation=latest_words)
  q.side_effect=answer_after_lookup
  interrupted=asyncio.run(p.reply(message('102','旧地图光影那次后来怎么说？'),cfg))
  assert interrupted['state']=='cancelled' and not interrupted['reply']
 hit,=p.episodes.search(SCOPE,'旧地图光影')['entries']
 assert hit['id']==old['id'] and hit['later_context_unavailable'] and 'later_clarification' not in hit
 assert latest_words not in json.dumps(hit,ensure_ascii=False)
 fallback,=p.episodes.search(SCOPE,'旧地图光影',lexical_only=True)['entries']
 assert fallback['id']==old['id'] and fallback['later_context_unavailable'] and 'later_clarification' not in fallback
 assert corrected['id'] in {entry['id'] for entry in p.episodes.candidates(SCOPE)}


def test_ordinary_chat_still_one_call_and_episode_permission_does_not_authorize_web(tmp_path):
 p,store,q,_,cfg,encoder=ready(tmp_path);seed(p);p.episodes.change(SCOPE,0,'configure',enabled=True)
 q.return_value=reply(web_request=None);asyncio.run(p.reply(message(),cfg));assert q.await_count==1 and not encoder.calls
 q.side_effect=[plan('search','公开新闻'),reply()];p.web.lookup=AsyncMock()
 result=asyncio.run(p.reply(message('101','公开新闻'),cfg));assert not result['reply']
 assert q.await_count==2;p.web.lookup.assert_not_awaited()


def test_revocation_during_local_indexing_or_final_generation_cancels_evidence(tmp_path):
 p,store,q,_,cfg,encoder=ready(tmp_path);seed(p);p.episodes.change(SCOPE,0,'configure',enabled=True)
 original=encoder.encode
 def encode(texts):
  p.episodes.change(SCOPE,1,'configure',enabled=False)
  encoder.encode=original
  return original(texts)
 encoder.encode=encode;q.return_value=plan('conversation_recall','争执')
 result=asyncio.run(p.reply(message(text='以前争执那件事'),cfg));assert not result['reply'] and q.await_count==1


def test_group_scope_and_ignored_members_do_not_leak_to_recall(tmp_path):
 g,p,q,_,_,cfg,_=setup(tmp_path);p.episodes=QQEpisodes(p,Encoder())
 row,_=g.store.claim({**event('80',text='一起挑战首领'),'reply_to':''},ROLE,p.clock());g.store.finish(row['id'],'old','当时建议先休息。');g.store.delivery(row['id'],'sending');g.store.delivery(row['id'],'sent','1080')
 p.episodes.change(GSCOPE,0,'configure',enabled=True)
 assert p.episodes.search(GSCOPE,'挑战',group=g)['entries']
 profile=g.profiles.read(BOT,GROUP)
 g.profiles.save(BOT,GROUP,profile['character_id'],False,profile['revision'],ignored_members=[PEER])
 # Explicitly mentioned records retain the existing context rule. Non-mentioned ones disappear.
 with closing(g.store.connect()) as db,db:db.execute('UPDATE qq_group_turns SET mentioned=0 WHERE id=?',(row['id'],))
 assert not p.episodes.search(GSCOPE,'挑战',group=g)['entries']
 assert p.episodes.search(('group',BOT,OTHER,ROLE),'挑战',group=g)['state']=='disabled'


def test_admin_routes_require_admin_exact_scope_and_current_role(tmp_path):
 app,store,q,role,cfg,file,memory=console_fixture(tmp_path);p=None
 async def run():
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',2)),base_url='http://127.0.0.1') as c:
   path=f'/qq/episodes?bot_id={BOT}&user_id={PEER}'
   assert (await c.get(path)).status_code==401
   c.headers['Authorization']='Bearer '+cfg['console_token'];response=await c.get(path);assert response.status_code==200 and not response.json()['enabled']
   body={'bot_id':BOT,'user_id':PEER,'character_id':ROLE,'operation':'configure','revision':0,'enabled':True}
   assert (await c.post('/qq/episodes',json=body)).status_code==200
   assert (await c.post('/qq/episodes',json=body)).status_code==409
   assert (await c.post('/qq/episodes',json={**body,'character_id':'kurisu'})).status_code==409
   assert (await c.get(path+'&path=secret')).status_code==400
 asyncio.run(run());q.assert_not_awaited()

def test_group_explicit_mention_recall_uses_only_this_group_and_one_final_answer(tmp_path):
 g,p,q,_,_,cfg,_=setup(tmp_path);p.episodes=QQEpisodes(p,Encoder())
 old,_=g.store.claim({**event('80',text='昨天第一次挑战首领'),'reply_to':''},ROLE,p.clock());g.store.finish(old['id'],'old','当时说可以先休息。');g.store.delivery(old['id'],'sending');g.store.delivery(old['id'],'sent','1080')
 p.episodes.change(GSCOPE,0,'configure',enabled=True);q.side_effect=[plan('conversation_recall','以前挑战首领'),reply(translation='当时我说可以先休息。')]
 result=asyncio.run(g.reply(event(text='上次挑战首领后你说什么'),cfg))
 assert q.await_count==2 and result['reply']=='当时我说可以先休息。'
 assert '当时说可以先休息' in q.call_args.args[0][-1]['content']


def test_index_batches_report_partial_coverage_and_never_reencode_current_vectors(tmp_path):
 p,store,q,_,cfg,encoder=ready(tmp_path)
 for i in range(3):seed(p,str(80+i),'合成旧对话 '+str(i))
 p.episodes.change(SCOPE,0,'configure',enabled=True)
 first=p.episodes.search(SCOPE,'旧对话',batch=2);assert first['partial'] and first['indexed']==2 and first['eligible']==3
 second=p.episodes.search(SCOPE,'旧对话',batch=2);assert not second['partial'] and second['indexed']==3
 assert [len(batch) for batch in encoder.calls]==[2,1,1,1]
 with closing(store.connect()) as db,db:db.execute("UPDATE qq_turns SET reply='最新手动资料内容' WHERE message_id='80'")
 p.episodes.search(SCOPE,'旧对话',batch=2);assert len(encoder.calls[-2])==1
 q.assert_not_awaited()


def test_final_reply_is_cancelled_when_permission_changes_after_retrieval(tmp_path):
 p,store,q,_,cfg,encoder=ready(tmp_path);seed(p);p.episodes.change(SCOPE,0,'configure',enabled=True)
 async def generate(*args,**kwargs):
  if q.await_count==1:return plan('conversation_recall','争执')
  p.episodes.change(SCOPE,1,'configure',enabled=False)
  return reply()
 q.side_effect=generate;result=asyncio.run(p.reply(message(text='以前争执那件事'),cfg))
 assert not result['reply'] and q.await_count==2 and store.turn(result['id'])['state']=='cancelled'

def test_each_private_scope_dimension_filters_independently_before_vectors(tmp_path):
 p,store,q,_,cfg,encoder=ready(tmp_path);own=seed(p)
 seed(p,'91','其他好友的原话',user_id='222222222')
 seed(p,'92','其他机器人的原话',bot_id='333333333')
 other,_=store.claim({**message('93','另一个角色的原话'),'reply_to':''},'kurisu');store.generated(other['id'],'old','不应跨角色');store.delivery(other['id'],'sending');store.delivery(other['id'],'sent','1093')
 restored=seed(p,'94','同一范围恢复的归档')
 with closing(store.connect()) as db,db:db.execute('UPDATE qq_turns SET restored_at=1 WHERE id=?',(restored['id'],))
 p.episodes.change(SCOPE,0,'configure',enabled=True)
 result=p.episodes.search(SCOPE,'合成历史');assert [e['id'] for e in result['entries']]==[own['id']]
 corpus=''.join(encoder.calls[0]);assert all(text not in corpus for text in ('其他好友','其他机器人','另一个角色','恢复的归档'))
 for scope,mid in [(('private',BOT,'222222222',ROLE),'91'),(('private','333333333',PEER,ROLE),'92'),(('private',BOT,PEER,'kurisu'),'93')]:
  p.episodes.change(scope,0,'configure',enabled=True);assert p.episodes.search(scope,'合成历史')['entries'][0]['message_id']==mid
 q.assert_not_awaited()


def test_group_role_and_other_group_are_independently_scoped_when_both_enabled(tmp_path):
 g,p,q,_,_,cfg,_=setup(tmp_path);p.episodes=QQEpisodes(p,Encoder())
 for index,(target,role) in enumerate([(GROUP,ROLE),(OTHER,ROLE),(GROUP,'kurisu')]):
  old,_=g.store.claim({**event(str(80+index),text='合成群对话 '+str(index),group_id=target),'reply_to':''},role,p.clock())
  g.store.finish(old['id'],'old','各自独立的回答');g.store.delivery(old['id'],'sending');g.store.delivery(old['id'],'sent',str(1080+index))
  scope=('group',BOT,target,role);p.episodes.change(scope,0,'configure',enabled=True)
 for scope,mid in [(GSCOPE,'80'),(('group',BOT,OTHER,ROLE),'81'),(('group',BOT,GROUP,'kurisu'),'82')]:
  assert [e['message_id'] for e in p.episodes.search(scope,'合成群对话',group=g)['entries']]==[mid]
 q.assert_not_awaited()
