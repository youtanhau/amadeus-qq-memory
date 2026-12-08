import asyncio,json,uuid
from contextlib import closing
from unittest.mock import AsyncMock
import pytest
from fastapi import HTTPException
from test_qq_channel import fixture,message,BOT,PEER
from server.qq_reflection import QQReflection, VISUAL_TASTE_TOPIC

ROLE='lou-codevein2';SCOPE=BOT+':private:'+PEER
NOTE='示例游戏通过失败后的重试帮助玩家逐渐理解机制。'
STANCE='我更喜欢让失败带来可理解反馈的设计。'

def setup(tmp_path,limit=2):
 p,s,q,_,active,cfg=fixture(tmp_path);clock=[1800000000.]
 p.clock=lambda:clock[0];r=p.reading.reflection;r.configure(ROLE,0,True,limit,60);clock[0]+=10
 return p,s,q,active,cfg,clock,r

def seed(p,clock,*,scope='',url='https://example.com/article',body=NOTE,role=ROLE):
 uid=uuid.uuid4().hex
 with closing(p.store.connect()) as db,db:
  db.execute('''INSERT INTO qq_reading_runs(id,subscription_id,character_id,started_at,state,url,title,kind,original,impression,model_claimed,scope)
   VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',(uid,'',role,clock[0],'saved',url,'示例游戏','article','過去の感想',body,1,scope))
 return 'r:'+uid

def scoped_seed(p,clock,cfg,*,peer=PEER,body=NOTE,search_query='示例游戏'):
 cfg['allowed_users']=list(set(cfg['allowed_users'])|{peer});p.reading.store.change(ROLE,'memory',revision=p.reading.store.view(ROLE)['revision'],enabled=True)
 turn,_=p.store.claim({**message(uuid.uuid4().hex,text='示例游戏 '+body),'user_id':peer},ROLE)
 with closing(p.store.connect()) as db,db:
  p.reading.store.save_search_note(db,turn,{'state':'ready','query':search_query,'sources':[{'title':'示例游戏','url':'https://example.com/article'}]},body,BOT+':private:'+peer,p.reading.store.view(ROLE)['revision'],'感想')
 p.store.generated(turn['id'],'感想','原来的回复');p.store.delivery(turn['id'],'sending');p.store.delivery(turn['id'],'sent','sent-'+turn['id'])
 with closing(p.store.connect()) as db,db:
  db.execute('UPDATE qq_reading_runs SET started_at=? WHERE source_turn_id=?',(clock[0],turn['id']))
  uid=db.execute('SELECT id FROM qq_reading_runs WHERE source_turn_id=?',(turn['id'],)).fetchone()[0]
 return 'r:'+uid

def answer(source,*,uid=None,decision='form',stance=STANCE,quote=NOTE,topic='示例游戏'):
 return {'updates':[{'id':uid,'topic':topic,'decision':decision,'stance':stance,'reason':'阅读中的失败反馈使我更在意学习过程。','basis':[{'source_id':source,'quote':quote}]}]}

def tick(r,cfg,**options):return asyncio.run(r.tick(cfg,**options))


@pytest.mark.parametrize('case',['direct','exclude','continued','unrelated','new_topic','after_contact','overview','spoken','unspoken',
                                 'clarification','clarification_revise','clarification_single','clarification_unsent',
                                 'clarification_changed','clarification_plain','transfer','situational_transfer',
                                 'situational_applied','situational_unspoken','situational_restored','situational_offline',
                                 'situational_partial','situational_partial_restored','situational_fact','situational_fact_split',
                                 'situational_without_affect','situational_explain'])
def test_private_experiences_can_change_how_the_character_sees_herself(tmp_path,case):
 p,store,q,_,cfg,clock,reflection=setup(tmp_path)
 from server.qq_backup_center import QQBackupCenter,tables
 from server.qq_backup_continuity import reflection_evidence
 from server.qq_peer_proactive import DEFAULTS

 other='222222222'
 cfg['allowed_users']=[PEER,other]
 scope=('private',BOT,PEER,ROLE)
 p.episodes.change(scope,0,'configure',enabled=True,capture=True)

 def exchange(mid,words,reply,*,peer=PEER):
  def respond(_messages,*,response_schema,**_options):
   body=dict.fromkeys(response_schema['required'])
   body.update(say=reply,translation=reply,episode_summary={'summary':words,'quote':words})
   return json.dumps(body,ensure_ascii=False)
  q.side_effect=respond
  clock[0]+=10
  turn=asyncio.run(p.reply({**message(str(mid),words),'user_id':peer,'timestamp':int(clock[0])},cfg))
  assert store.delivery(turn['id'],'sending') and store.delivery(turn['id'],'sent',str(mid+1000),now=clock[0])
  return turn['id'],words

 private_older=exchange(101,'上周我提过一件私事。','这件事我听到了。')
 assert tick(reflection,cfg)=={'state':'idle'}
 p.episodes.change(scope,1,'configure',enabled=True,capture=True,reflect=True)
 p.episodes.change(('private',BOT,other,ROLE),0,'configure',enabled=True,capture=True,reflect=True)
 first=exchange(102,'昨晚加班后很累。','听起来很累，后来怎么样了？')
 outside=exchange(103,'我在另一个聊天窗口说的话。','我听到了。',peer=other)
 assert tick(reflection,cfg)=={'state':'idle'}
 second=exchange(104,'我讲课时卡住了，先听我说完。','好，你慢慢说。')
 initial='我有时习惯用追问来表达关心。'
 changed='我愿意先听对方把事情讲完，留一点空白再接话。'
 uncertainty={'question':'我怎么分辨什么时候多问一句有用？','change_if':'留意对方讲完以后，有没有主动转向具体问题。'}

 def reflect(sources,stance,*,previous=None,earlier=initial,open_question=uncertainty):
  def consider(messages,*,response_schema,**_options):
   data=json.loads(messages[-1]['content'])
   assert 'reflection on your own way' in messages[0]['content']
   notes=data['conversation_experiences']
   assert [note['id'] for note in notes]==['e:'+source[0] for source in sources]
   assert all(note['friend_said']==source[1] for note,source in zip(notes,sources,strict=True))
   assert notes[0]['you_replied'] and 'project_update' not in response_schema['properties']
   if previous:
    assert data['earlier_opinions'][0]['stance']==earlier
    expected_question={**open_question,'kind':'experience_question'} if open_question else None
    assert data['earlier_opinions'][0]['open_question']==expected_question
   value=answer('e:'+sources[0][0],uid=previous,decision='revise' if previous else 'form',
                stance=stance,topic='先听',quote=sources[0][1])
   next_quote=sources[1][1] if previous else notes[1]['you_replied']
   value['updates'][0]['basis'].append({'source_id':'e:'+sources[1][0],'quote':next_quote})
   value['updates'][0]['reason']='前两次的回应让我留意，晚一点接话也能让谈话继续。'
   value['updates'][0]['open_question']=None if previous else uncertainty
   return json.dumps(value,ensure_ascii=False)
  q.side_effect=consider
  assert tick(reflection,cfg)=={'state':'saved'}
  return reflection.view(ROLE,cfg)['entries'][0]

 initial_note=reflect([first,second],initial)
 assert initial_note['exploration']['question']==uncertainty['question']
 assert len(initial_note['sources'])==2 and all(not source['urls'] for source in initial_note['sources'])
 assert [source['speaker'] for source in initial_note['sources']]==['friend','character']
 assert all('e:'+item[0] not in {bank['id'] for bank in initial_note['sources']} for item in (private_older,outside))
 if case.startswith('clarification'):
  p.affect.configure(scope,0,True)
  plain=case=='clarification_plain'
  words=('我只是想先说完那一句。等我真的卡住了，你就问一句。' if plain
         else '当时是跑回家太累了，还想跟你说完，不是在嫌你问得多。')

  def repair(messages,*,response_schema,**_options):
   body=dict.fromkeys(response_schema['required'])
   assert 'affect_repair' in body
   body.update(say='我还以为我问得太多了。你慢慢说，我在。',translation='我还以为我问得太多了。你慢慢说，我在。',
               affect_repair={'earlier':'好，你慢慢说' if plain else '听起来很累','clarification':words})
   return json.dumps(body,ensure_ascii=False)

  q.side_effect=repair
  clock[0]+=10
  reply=asyncio.run(p.reply({**message('119',words),'reply_to':'' if plain else '1102','timestamp':int(clock[0])},cfg))
  assert '"later_clarifications":' not in reflection.reference(ROLE,'先听',SCOPE,cfg)
  assert store.delivery(reply['id'],'sending')
  if case=='clarification_unsent':
   assert store.delivery(reply['id'],'uncertain',now=clock[0])
   clock[0]+=61*60
   calls=q.await_count
   assert tick(reflection,cfg)=={'state':'idle'} and q.await_count==calls
   return
  assert store.delivery(reply['id'],'sent','1119',now=clock[0])
  with_repair=reflection.reference(ROLE,'先听',SCOPE,cfg)
  assert '"later_clarifications":' in with_repair and words in with_repair
  assert 'What you have been thinking' not in reflection.reference(ROLE,'最近想些什么？',SCOPE,cfg,recent_experiences=True)
  if case in ('clarification_single','clarification_changed','clarification_plain','clarification_revise'):
   clock[0]+=61*60
   repaired='e:'+reply['id']
   if case=='clarification_revise':
    exchange(120,'早上换了个蓝色花盆。','它现在放在哪儿？')
   retained,replaced=(first,second) if plain else (second,first)
   support='e:'+retained[0]
   updated='我会照对方说的原因理解，再看什么时候接话合适。'

   def reconsider_single(messages,**_options):
    assert '[A clarification of an exchange you had relied on]' in messages[0]['content']
    data=json.loads(messages[-1]['content'])
    assert [entry['id'] for entry in data['conversation_experiences']]==[support,repaired]
    assert data['conversation_experiences'][1]['friend_said']==words
    assert data['earlier_opinions']==[{'id':initial_note['id'],'revision':1,'topic':'先听'}]
    assert initial not in messages[-1]['content'] and replaced[1] not in messages[-1]['content']
    if case=='clarification_changed':
     p.episodes.change(scope,2,'exclude',id=reply['id'],excluded=True)
    result=answer(support,uid=initial_note['id'],decision='revise',stance=updated,topic='先听',quote=retained[1])
    result['updates'][0]['basis'].append({'source_id':repaired,'quote':words})
    result['updates'][0]['open_question']=None
    return json.dumps(result,ensure_ascii=False)

   q.side_effect=reconsider_single
   outcome=tick(reflection,cfg)
   note,=reflection.view(ROLE,cfg)['entries']
   if case=='clarification_changed':
    assert outcome=={'state':'cancelled'} and note['revision']==1
    assert not reflection.reference(ROLE,'先听',SCOPE,cfg)
    return
   assert outcome=={'state':'saved'} and note['id']==initial_note['id'] and note['revision']==2
   assert note['stance']==updated and {item['id'] for item in note['sources']}=={support,repaired}
   with closing(store.connect()) as db:
    fresh=db.execute('SELECT source_id FROM qq_reflection_inputs ORDER BY rowid').fetchall()
    assert [item['source_id'] for item in fresh]==['e:'+first[0],'e:'+second[0],repaired]
   return
  config_path=tmp_path/'clarified-config.json'
  config_path.write_text(json.dumps(cfg),encoding='utf-8')
  cards=tmp_path/'clarified-cards';cards.mkdir()
  backup=QQBackupCenter(p,config_path,cards=cards,shared_memory=tmp_path/'clarified-memory.sqlite3')
  snapshot=backup.create('a'*32)
  with closing(store.connect()) as db,db:
   db.execute('DELETE FROM qq_episode_summaries WHERE turn_id=?',(reply['id'],))
   db.execute('DELETE FROM qq_turns WHERE id=?',(reply['id'],))
  assert words not in reflection.reference(ROLE,'先听',SCOPE,cfg)
  plan=backup.preview(snapshot['id'],['history','memory'])
  assert backup.restore(plan['plan_token'])['state']=='completed'
  assert words in reflection.reference(ROLE,'先听',SCOPE,cfg)
  p.episodes.change(scope,p.episodes.settings(scope)['revision'],'exclude',id=reply['id'],excluded=True)
  assert not reflection.reference(ROLE,'先听',SCOPE,cfg)
  return
 if case=='overview':
  heading='[What you have been thinking about lately in this private conversation]'
  question='你最近心里还有什么没想明白的吗？'
  response='我还在想，什么时候该追问一句，什么时候等你说完就好。'
  calls=q.await_count

  def reply(words,expected,*,peer=PEER,available=True,withdraw=False):
   def respond(messages,*,response_schema,**_options):
    system=messages[0]['content']
    assert (heading in system) is available
    if available:
     prompt=system.split(heading,1)[1]
     data=json.loads(next(line for line in prompt.splitlines() if line.startswith('[{')))
     assert len(data)==1 and data[0]['stance']==initial and data[0]['open_question']==uncertainty['question']
     assert 'current_basis' not in data[0] and first[1] not in json.dumps(data,ensure_ascii=False)
    if withdraw:p.episodes.change(scope,2,'exclude',id=first[0],excluded=True)
    body=dict.fromkeys(response_schema['required'])
    body.update(say=expected,translation=expected)
    return json.dumps(body,ensure_ascii=False)

   q.side_effect=respond
   clock[0]+=10
   turn=asyncio.run(p.reply({**message(str(int(clock[0])),words),'user_id':peer,'timestamp':int(clock[0])},cfg))
   assert turn['state']==('cancelled' if withdraw else 'generated')
   assert turn['reply']==('' if withdraw else expected)

  reply(question,response)
  reply('我刚换了一个蓝色的杯子。','什么样的蓝？')
  reply(question,'我还想看看有什么新鲜事。',peer=other,available=False)
  reply(question,response,withdraw=True)
  reply(question,'一时还真没想起来。',available=False)
  assert q.await_count==calls+5
  return
 if case=='direct':
  cfg_path=tmp_path/'reflection-config.json'
  cfg_path.write_text(json.dumps(cfg),encoding='utf-8')
  cards=tmp_path/'reflection-cards';cards.mkdir()
  backup=QQBackupCenter(p,cfg_path,cards=cards,shared_memory=tmp_path/'reflection-memory.sqlite3')
  older=backup.create('a'*32)
 clock[0]+=61*60
 third=exchange(105,'今天我先讲完，后来就没那么烦了。','嗯，我跟着听就够了。')
 fourth=exchange(106,'我想完了才继续聊，感觉轻松些。','行，刚才那会儿我等得住。')
 p.peer_proactive.configure((BOT,PEER,ROLE),0,**(DEFAULTS|{'enabled':True,'idle_minutes':30,'daily_limit':3}))
 if case=='after_contact':
  clock[0]+=31*60
  q.side_effect=None
  q.return_value=json.dumps({'respond':True,'action':None,'say':'刚刚聊得挺自在。','translation':'刚刚聊得挺自在。','own_question':None})
  before=asyncio.run(p.peer_proactive.tick(BOT,cfg))
  assert before['state']=='generated' and p.peer_proactive.delivery(before['id'],'sending',cfg)
  assert p.peer_proactive.delivery(before['id'],'sent',cfg,'1999')
 current=reflect([third,fourth],changed,previous=initial_note['id'])
 assert current['revision']==2 and [item['stance'] for item in current['history']]==[changed,initial]
 assert current['exploration'] is None and current['history'][1]['open_question']['question']==uncertainty['question']
 assert [item['quote'] for item in current['history'][1]['exchanges']]==[first[1],'好，你慢慢说。']
 if case.startswith('situational_'):
  from test_qq_episodes import SituationEncoder
  p.episodes.change(scope,2,'configure',enabled=True,automatic=True,capture=True,reflect=True)
  p.episodes.change(('private',BOT,other,ROLE),1,'configure',enabled=True,automatic=True,capture=True,reflect=True)
  store.new_topic(BOT,PEER,ROLE,0)
  offline=case=='situational_offline'
  rehearsal=('换到排练这件事，我想先把事情讲完再讨论。' if offline
             else '今天排练的时候，鼓手忽然把节拍器关了。这事还有后半段。')
  off_topic='我换了一个新杯子。'
  header='[Your earlier judgments that may help in this situation]'
  p.episodes.encoder=SituationEncoder(rehearsal,changed)
  assert p.episodes.search(scope)['indexed']>0
  if not offline:
   warmed=reflection.index_situations(scope,cfg)
   assert warmed['indexed']==warmed['eligible']==1
   assert reflection.index_situations(scope,cfg) is None
  if offline:
   p.episodes.encoder.state='unavailable'
   with closing(store.connect()) as db,db:
    older=dict(db.execute('SELECT * FROM qq_reflection_notes WHERE id=? AND revision=2',(current['id'],)).fetchone())
    for title in ('花瓶','晚饭'):
     reflection.insert(db,{**older,'id':uuid.uuid4().hex,'revision':1,'decision':'form',
       'topic':title,'stance':'我还想慢慢挑选合自己口味的。','reason':'看起来各有选择。','created_at':clock[0]+5})
  encoded=len(p.episodes.encoder.calls)

  def check(mid,words,expected,*,peer=PEER,available=True,withdraw=False,apply=False,missing=False,partial=False,sad=False):
   def respond(messages,*,response_schema,**_options):
    system=messages[0]['content']
    assert (header in system) is available
    if available:
     payload=next(line for line in system.split(header,1)[1].splitlines() if line.startswith('[{'))
     item,=json.loads(payload)
     assert item['stance']==changed and item['basis_kind']=='private_exchange'
     assert third[1] not in system and fourth[1] not in system
    if withdraw:
     revision=p.episodes.settings(scope)['revision']
     p.episodes.change(scope,revision,'exclude',id=third[0],excluded=True)
    body=dict.fromkeys(response_schema['required'])
    body.update(say='[EMO sad]'+expected if sad else expected,translation=expected)
    if apply:
     assert item['application_choice']==1 and 'applied_view' in body
     body['applied_view']={'choice':1,'quote':expected}
    return json.dumps(body,ensure_ascii=False)

   q.side_effect=respond
   clock[0]+=10
   result=asyncio.run(p.reply({**message(str(mid),words),'user_id':peer,'timestamp':int(clock[0])},cfg))
   if withdraw:
    assert result['state']=='cancelled' and not result['reply']
   else:
    assert result['state']=='generated' and result['reply']==expected
    assert store.delivery(result['id'],'sending')
    if partial:receipts={'message_ids':[],'message_parts':[expected]}
    else:receipts={'message_ids':['2201'],'message_parts':['另外一句内容。',None]} if missing else {}
    assert store.delivery(result['id'],'uncertain' if partial else 'sent',str(mid+1000),now=clock[0],**receipts)
   return result['id']

  calls=q.await_count
  if case!='situational_transfer':
   from server.qq_reflection import applied_view_receipt
   without_affect=case=='situational_without_affect'
   split=case=='situational_fact_split'
   factual=without_affect or case=='situational_fact' or split
   if not without_affect:p.affect.configure(scope,0,True)
   advice='我先听你讲完，再问鼓手为什么关了节拍器。' if factual else '好，我先等你把后半段讲完。'
   missing=case=='situational_unspoken'
   partial=case.startswith('situational_partial')
   application=check(121,rehearsal,advice,apply=True,missing=missing,partial=partial,sad=case=='situational_fact')
   if offline:assert len(p.episodes.encoder.calls)==encoded
   with closing(store.connect()) as db:
    proof=applied_view_receipt(db,(BOT,PEER,ROLE),application)
    candidate=reflection.experience_for_exchange(db,ROLE,SCOPE,cfg,store.turn(fourth[0]),cutoff=0)
   from server.qq_diagnostics import turn_details
   details=turn_details(p,kind='private',bot_id=BOT,target_id=PEER,character_id=ROLE,id=application,config=cfg)
   if missing:assert proof is None and candidate is not None
   else:
    assert proof['id']==initial_note['id'] and proof['revision']==2
    assert candidate is None or candidate['id']!=initial_note['id']
   if missing:assert 'reflection_application' not in details
   else:assert details['reflection_application']=={'revision':2,'created_at':current['created_at']}
   assert advice not in json.dumps(details,ensure_ascii=False)
   if case=='situational_explain':
    from server.qq_reflection import REPLIED_VIEW_REFERENCE,day

    def ask_why(mid,*,quote_id='',available=True):
     def respond(messages,*,response_schema,**_options):
      system=messages[0]['content']
      assert (REPLIED_VIEW_REFERENCE in system)==available
      if available:
       recorded=json.JSONDecoder().raw_decode(system.split(REPLIED_VIEW_REFERENCE,1)[1])[0]
       assert recorded['said']==advice
       view=recorded['view_at_the_time']
       assert view['stance']==changed and view['date']==day(current['created_at'])
       assert view['basis']['quote'] in (third[1],fourth[1])
      words='我记得有一回你还没说完，我已经急着替你出主意了。'
      return json.dumps({**dict.fromkeys(response_schema['required']),'say':words,'translation':words},ensure_ascii=False)

     q.side_effect=respond
     clock[0]+=10
     event={**message(str(mid),'你刚才怎么想到这么说的？'),'reply_to':quote_id,'timestamp':int(clock[0])}
     turn=asyncio.run(p.reply(event,cfg))
     assert turn['state']=='generated'
     assert store.delivery(turn['id'],'sending') and store.delivery(turn['id'],'sent',str(mid+1000),now=clock[0])

    ask_why(122)
    ask_why(123,quote_id='1121')
    p.episodes.change(scope,p.episodes.settings(scope)['revision'],'exclude',id=fourth[0],excluded=True)
    ask_why(124,quote_id='1121',available=False)
    return
   restored=case.endswith('restored')
   if restored:
    config_path=tmp_path/'applied-config.json'
    config_path.write_text(json.dumps(cfg),encoding='utf-8')
    cards=tmp_path/'applied-cards';cards.mkdir()
    backup=QQBackupCenter(p,config_path,cards=cards,shared_memory=tmp_path/'applied-memory.sqlite3')
    snapshot=backup.create('a'*32)
    with closing(store.connect()) as db,db:
     db.execute('DELETE FROM qq_turns WHERE id=?',(application,))
    plan=backup.preview(snapshot['id'],['history','memory'])
    assert backup.restore(plan['plan_token'])['state']=='completed'
    # A fresh channel and model connection have only the restored ledger to work from.
    p,store,q,_,_,_=fixture(tmp_path)
    p.clock=lambda:clock[0]
    reflection=p.reading.reflection
    with closing(store.connect()) as db:
     assert applied_view_receipt(db,(BOT,PEER,ROLE),application)==proof
   fact_parts=['后来重新接了耳机才发现，鼓手没关节拍器。','是监听线松了。']
   clarification=(('\n\n' if split else '').join(fact_parts) if factual
                  else '我刚提到还有后半段，是想让你先问怎么突然停了。')

   def respond_to_correction(messages,*,response_schema,**_options):
    body=dict.fromkeys(response_schema['required'])
    assert ('affect_repair' in body) is not missing
    assert ('[Optional correction to a judgment you just used]' in messages[0]['content']) is not missing
    assert ('[What led to the advice you gave]' in messages[0]['content']) is not missing
    reply='原来是监听断了，我刚刚先入为主了。' if factual else '啊，原来你是想直接聊停下来的原因。'
    body.update(say=reply,translation=reply)
    if not missing:body['affect_repair']={'earlier':advice,'clarification':clarification}
    return json.dumps(body,ensure_ascii=False)

   q.side_effect=respond_to_correction
   clock[0]+=10
   if split:
    value={'messages':[{**message(str(126+i),part),'timestamp':int(clock[0])+i} for i,part in enumerate(fact_parts)]}
   else:
    value={**message('126',clarification),'timestamp':int(clock[0]),'reply_to':'1121' if restored else ''}
   fixed=asyncio.run(p.reply(value,cfg))
   assert store.delivery(fixed['id'],'sending') and store.delivery(fixed['id'],'sent','1126',now=clock[0])
   if without_affect:
    with closing(store.connect()) as db:
     assert not db.execute('SELECT 1 FROM qq_affect_proposals WHERE turn_id=?',(fixed['id'],)).fetchone()
   if factual:
    with closing(store.connect()) as db:
     summary=db.execute('SELECT summary,source_message_id,source_batch FROM qq_episode_summaries WHERE turn_id=? AND state=?',(fixed['id'],'saved')).fetchone()
     assert summary['summary']=='对方补充了会影响当时判断的细节：「'+' '.join(clarification.split())+'」'
     assert summary['source_message_id']=='126'
     assert summary['source_batch']==int(split)
     if case=='situational_fact':
      assert db.execute('SELECT preset FROM qq_affect_states WHERE target_id=?',(PEER,)).fetchone()['preset']=='sad'
      observed=reflection.replied_view(db,ROLE,SCOPE,{'id':application,'reply':advice},cfg,quoted=True)
      assert observed['later_correction']['words']==clarification and 'current_view' not in observed
   if restored and partial:
    snapshot=backup.create('b'*32)
    with closing(store.connect()) as db,db:
     assert db.execute("DELETE FROM qq_episode_summaries WHERE turn_id=? AND state='saved'",(fixed['id'],)).rowcount==1
    plan=backup.preview(snapshot['id'],['history','memory'])
    assert backup.restore(plan['plan_token'])['state']=='completed'
   clock[0]+=86400
   if missing:
    count=q.await_count
    assert tick(reflection,cfg)=={'state':'idle'} and q.await_count==count
    return
   new_view=('听完以后也要先弄清设备是否有问题，再问是谁关了节拍器。' if factual
             else '即使对方说还有后半段，也要听他是否在邀请我问下一句。')

   def use_correction(messages,**_options):
    data=json.loads(messages[-1]['content'])
    assert '[A clarification of an exchange you had relied on]' in messages[0]['content']
    support,correction=data['conversation_experiences']
    assert support['id']=='e:'+fourth[0] and correction['friend_said']==clarification
    assert correction['id']=='e:'+fixed['id']
    result=answer(support['id'],uid=initial_note['id'],decision='revise',stance=new_view,topic='先听',quote=fourth[1])
    result['updates'][0]['basis'].append({'source_id':correction['id'],'quote':clarification})
    result['updates'][0]['open_question']=None
    return json.dumps(result,ensure_ascii=False)

   q.side_effect=use_correction
   assert tick(reflection,cfg)=={'state':'saved'}
   updated=next(note for note in reflection.view(ROLE,cfg)['entries'] if note['id']==initial_note['id'])
   assert updated['revision']==3 and updated['stance']==new_view
   with closing(store.connect()) as db:
    fresh=reflection.experience_for_exchange(db,ROLE,SCOPE,cfg,store.turn(fixed['id']),cutoff=0)
   assert fresh['revision']==3 and fresh['stance']==new_view
   if case=='situational_fact':
    from server.qq_reflection import REPLIED_VIEW_REFERENCE

    def explain_after_reconsidering(messages,*,response_schema,**_options):
     system=messages[0]['content']
     recorded=json.JSONDecoder().raw_decode(system.split(REPLIED_VIEW_REFERENCE,1)[1])[0]
     assert recorded['said']==advice
     assert recorded['view_at_the_time']['stance']==changed
     assert recorded['current_view']['stance']==new_view
     assert recorded['later_correction']['words']==clarification
     words='我那时候先想听你讲完，也信了节拍器是被关掉的。现在知道是监听线，第一步得先查设备。'
     return json.dumps({**dict.fromkeys(response_schema['required']),'say':words,'translation':words},ensure_ascii=False)

    q.side_effect=explain_after_reconsidering
    ask={**message('130','回头看，你当时为什么这么说？'),'reply_to':'1121','timestamp':int(clock[0])}
    assert asyncio.run(p.reply(ask,cfg))['state']=='generated'
   if split:
    revision=p.episodes.settings(scope)['revision']
    edited='原来是监听线松了。'
    p.episodes.learning.revise(scope,fixed['id'],revision,1,edited)
    entry=p.episodes.candidates(scope,source_ids=[fixed['id']])[0]
    assert entry['summary']==edited and entry['summary_origin']=='manual' and entry['source_quote']==clarification
    config_path=tmp_path/'split-config.json'
    config_path.write_text(json.dumps(cfg),encoding='utf-8')
    cards=tmp_path/'split-cards';cards.mkdir()
    backup=QQBackupCenter(p,config_path,cards=cards,shared_memory=tmp_path/'split-memory.sqlite3')
    snapshot=backup.create('c'*32)
    with closing(store.connect()) as db,db:
     assert db.execute('DELETE FROM qq_episode_summaries WHERE turn_id=?',(fixed['id'],)).rowcount==1
    plan=backup.preview(snapshot['id'],['memory'])
    assert backup.restore(plan['plan_token'])['state']=='completed'
    with closing(store.connect()) as db,db:
     from server.qq_episode_learning import reflection_episode
     assert reflection_episode(db,scope,fixed['id'],archived=True)['friend_said']==clarification
     db.execute('UPDATE qq_batch_messages SET text=? WHERE turn_id=? AND position=1',('我换了一个新杯子。',fixed['id']))
     assert reflection_episode(db,scope,fixed['id'],archived=True) is None
     db.execute('DELETE FROM qq_batch_messages WHERE turn_id=?',(fixed['id'],))
     assert reflection_episode(db,scope,fixed['id'],archived=True) is None
     from server.qq_episodes import QQEpisodes
     link=QQEpisodes.linked_clarifications(db,scope,[application],include_restored=True)[application]
     assert link['id']==fixed['id'] and link['source_quote'] is None
     db.execute('DELETE FROM qq_episode_summaries WHERE turn_id=?',(fixed['id'],))
    check_plan=backup.preview(snapshot['id'],['memory'])
    stats=next(stat for entry in check_plan['entries'] for stat in entry.get('tables',[])
               if stat['table']=='qq_episode_summaries')
    assert stats['skipped']==1 and not stats['new']
   return
  check(121,rehearsal,'好，接着讲，我在听。')
  assert p.episodes.encoder.calls.count(['query: '+rehearsal])==1
  assert all(changed not in passage for batch in p.episodes.encoder.calls[encoded:] for passage in batch)
  check(122,off_topic,'是什么颜色？',available=False)
  check(123,rehearsal,'还有后半段？你说。',peer=other,available=False)
  check(124,rehearsal,'嗯，我在听。',withdraw=True)
  check(125,rehearsal,'听起来出了点岔子。',available=False)
  assert q.await_count==calls+5
  return
 if case=='transfer':
  store.new_topic(BOT,PEER,ROLE,0)
  approach='[What you have learned about how to talk with this person]'
  overview='[What you have been thinking about lately in this private conversation]'
  calls=q.await_count

  def talk(mid,words,expected,*,peer=PEER,available=True):
   def respond(messages,*,response_schema,**_options):
    system=messages[0]['content']
    assert (approach in system) is available
    assert words in messages[-1]['content']
    if available:
     assert 'Follow what the person asks for now' in system and 'A short reply' in system
     data=json.loads(next(line for line in system.split(overview,1)[1].splitlines() if line.startswith('[{')))
     active,=data
     assert active['from_private_experience'] is True and active['stance']==changed
     assert active['earlier_stance']==initial
     assert third[1] not in system and fourth[1] not in system
    else:
     assert changed not in system
    body=dict.fromkeys(response_schema['required'])
    body.update(say=expected,translation=expected)
    return json.dumps(body,ensure_ascii=False)

   q.side_effect=respond
   clock[0]+=10
   result=asyncio.run(p.reply({**message(str(mid),words),'user_id':peer,'timestamp':int(clock[0])},cfg))
   assert result['state']=='generated' and result['reply']==expected
   assert store.delivery(result['id'],'sending') and store.delivery(result['id'],'sent',str(mid+1000),now=clock[0])

  rehearsal='今天排练的时候，鼓手忽然把节拍器关了。这事还有后半段。'
  talk(121,rehearsal,'好，接着讲，我在听。')
  talk(122,'嗯','我在。')
  talk(123,'下次排练开场要怎么提醒大家跟节拍？给我一句能直接说的。','可以说「咱们跟着节拍器慢走一遍，再按原速来。」')
  talk(124,rehearsal,'还有后半段？你说。',peer=other,available=False)
  p.episodes.change(scope,2,'exclude',id=third[0],excluded=True)
  talk(125,rehearsal,'听起来出了点岔子。',available=False)
  assert q.await_count==calls+5
  return
 note=reflection.reference(ROLE,'你现在怎么看先听？',SCOPE,cfg)
 assert all(value in note for value in (initial,changed,third[1],fourth[1],first[1],'好，你慢慢说。','"speaker":"character"'))
 assert not reflection.reference(ROLE,'先听',f'{BOT}:private:{other}',cfg)
 assert not reflection.recall_formation(ROLE,'先听',SCOPE,cfg,from_date=None,through_date=None)
 with closing(store.connect()) as db:
  assert not list(reflection.public_changes(db,ROLE,cfg,now=clock[0]))
  source=current['sources'][0]
  assert reflection_evidence(db,tables(db),ROLE,SCOPE,source['id'],source['digest'])
  assert not reflection_evidence(db,tables(db),ROLE,SCOPE,source['id'],'wrong-digest')
 if case=='new_topic':store.new_topic(BOT,PEER,ROLE,0)
 if case in ('continued','unrelated','new_topic'):
  later='今天我换了蓝色的杯子。' if case=='unrelated' else '今天我还是想让人先听我把话说完。'
  exchange(107,later,'嗯，我知道了。')
 clock[0]+=31*60
 words='上回等你说完之后，我也松了口气。原来我可以少催自己说点什么。'
 spoken_line='原来我可以少催自己说点什么。'
 reference='[Something you noticed about yourself after these exchanges]'

 def share(messages,**_options):
  prompt=messages[0]['content']
  if case in ('unrelated','new_topic'):
   assert reference not in prompt
   return json.dumps({'respond':False,'action':None,'say':'','translation':'','own_question':None},ensure_ascii=False)
  prompt=prompt.split(reference,1)[1]
  assert initial in prompt and changed in prompt and fourth[1] in prompt
  return json.dumps({'respond':True,'action':None,'say':words,'translation':words,'own_question':None,
                     'experience_quote':spoken_line if case!='unspoken' else '这句没有出现在发出的文字里。'},ensure_ascii=False)

 q.side_effect=share
 if case=='after_contact':
  assert asyncio.run(p.peer_proactive.tick(BOT,cfg))['state']=='idle'
  clock[0]+=30*60
 draft=asyncio.run(p.peer_proactive.tick(BOT,cfg))
 if case in ('unrelated','new_topic'):
  assert draft['state']=='silent'
  return
 assert draft['state']=='generated' and draft['reply']==words
 if case in ('spoken','unspoken'):
  unresolved_quote={'bot_id':BOT,'user_id':PEER,'character_id':ROLE,'reply_to':'2000'}
  assert not p.peer_proactive.experience_reply_reference(unresolved_quote,int(clock[0]),cfg)
 if case=='exclude':
  p.episodes.change(scope,2,'exclude',id=third[0],excluded=True)
  assert not reflection.reference(ROLE,'先听',SCOPE,cfg)
 assert p.peer_proactive.delivery(draft['id'],'sending',cfg) is (case!='exclude')
 if case=='exclude':return
 assert p.peer_proactive.delivery(draft['id'],'sent',cfg,'2000')

 if case in ('spoken','unspoken'):
  heading='[Your thought in an earlier confirmed QQ message]'

  def ask_about_it(mid,*,quoted=False,available=True,current_stance=None):
   def respond(messages,*,response_schema,**_options):
    prompt=messages[0]['content']
    assert (heading in prompt) is available
    if available:
     payload=json.loads(next(line for line in prompt.split(heading,1)[1].splitlines() if line.startswith('{')))
     assert payload['quoted'] is quoted
     assert payload['where_you_expressed_it']==spoken_line and payload['your_delivered_message']==words
     assert payload['view_when_you_sent_it']['stance']==changed
     assert payload.get('later_view',{}).get('stance')==current_stance
    body=dict.fromkeys(response_schema['required'])
    body.update(say='那会儿我只是想多听你说一会儿。',translation='那会儿我只是想多听你说一会儿。')
    return json.dumps(body,ensure_ascii=False)

   q.side_effect=respond
   clock[0]+=10
   event={**message(str(mid),'你刚才为什么这么说？'),'timestamp':int(clock[0]),'reply_to':'2000' if quoted else ''}
   result=asyncio.run(p.reply(event,cfg))
   assert result['state']=='generated' and result['reply']=='那会儿我只是想多听你说一会儿。'
   assert store.delivery(result['id'],'sending') and store.delivery(result['id'],'sent',str(mid+2100),now=clock[0])

  assert not p.peer_proactive.experience_reply_reference({**unresolved_quote,'user_id':other},int(clock[0]),cfg)
  ask_about_it(111,available=case=='spoken')
  if case=='unspoken':return
  clock[0]+=25*3600
  new_turn=exchange(112,'我想听听你的看法，不用等我把什么都讲全。','好，我也来掺一嘴。')
  another_turn=exchange(113,'你问了一句，我才想到漏了一个重要细节。','看来有些地方还是值得多问一句。')
  later='我会留出让对方说完的空隙，也愿意在对方想听的时候接一句。'
  assert reflect([new_turn,another_turn],later,previous=current['id'],earlier=changed,open_question=None)['revision']==3
  store.new_topic(BOT,PEER,ROLE,0)
  ask_about_it(114,quoted=True,current_stance=later)
  p.episodes.change(scope,2,'exclude',id=third[0],excluded=True)
  ask_about_it(115,quoted=True,available=False)
  return

 if case=='after_contact':
  assert p.peer_proactive.view((BOT,PEER,ROLE),cfg)['entries'][0]['kind']=='experience_reflection'
  clock[0]+=121*60
  assert asyncio.run(p.peer_proactive.tick(BOT,cfg))['state']=='idle'
  return

 if case=='continued':
  exchange(108,'今天还是想先听听对方说什么。','可以，等他说完再聊。')
  clock[0]+=31*60

  def after_share(messages,**_options):
   assert reference not in messages[0]['content']
   return json.dumps({'respond':False,'action':None,'say':'','translation':'','own_question':None})

  q.side_effect=after_share
  assert asyncio.run(p.peer_proactive.tick(BOT,cfg))['state']=='silent'
  return

 snapshot=backup.create('b'*32)
 with closing(store.connect()) as db,db:
  db.execute('DELETE FROM qq_reflection_notes WHERE id=? AND revision>1',(current['id'],))
  db.execute('DELETE FROM qq_episode_summaries WHERE turn_id=?',(third[0],))
  db.execute('DELETE FROM qq_turns WHERE id=?',(third[0],))
 plan=backup.preview(snapshot['id'],['history','memory'])
 assert backup.restore(plan['plan_token'])['state']=='completed'
 restored=reflection.reference(ROLE,'先听',SCOPE,cfg)
 assert initial in restored and changed in restored and third[1] in restored
 assert reflection.view(ROLE,cfg)['entries'][0]['history'][1]['open_question']['question']==uncertainty['question']
 assert not backup.preview(older['id'],['history','memory'])['has_changes']

 store.new_topic(BOT,PEER,ROLE,0)
 words='你现在还是这么想的吗？'

 def revisit(messages,*,response_schema,**_options):
  prompt=messages[0]['content']
  assert 'reflection_of_quoted_exchange' in prompt and initial in prompt and changed in prompt
  assert '听起来很累，后来怎么样了？' in '\n'.join(item['content'] for item in messages)
  body=dict.fromkeys(response_schema['required'])
  body.update(say='那会儿我急着问，后来我更愿意等你讲完。',translation='那会儿我急着问，后来我更愿意等你讲完。')
  return json.dumps(body,ensure_ascii=False)

 q.side_effect=revisit
 revisit_reply=asyncio.run(p.reply({**message('109',words),'timestamp':int(clock[0]),'reply_to':'1102'},cfg))
 assert revisit_reply['reply']=='那会儿我急着问，后来我更愿意等你讲完。'
 assert store.delivery(revisit_reply['id'],'sending') and store.delivery(revisit_reply['id'],'sent','1109',now=clock[0])
 p.episodes.change(scope,p.episodes.settings(scope)['revision'],'exclude',id=first[0],excluded=True)

 def without_reflection(messages,*,response_schema,**_options):
  assert 'reflection_of_quoted_exchange' not in messages[0]['content']
  body=dict.fromkeys(response_schema['required'])
  body.update(say='我记得你现在引用的这句话。',translation='我记得你现在引用的这句话。')
  return json.dumps(body,ensure_ascii=False)

 q.side_effect=without_reflection
 assert asyncio.run(p.reply({**message('110',words),'timestamp':int(clock[0]),'reply_to':'1102'},cfg))['state']=='generated'


def test_confirmed_conversation_feedback_can_change_a_reflection_and_be_withdrawn(tmp_path):
 from server.qq_backup_center import QQBackupCenter

 p,store,q,_,cfg,clock,reflection=setup(tmp_path)
 scope=('private',BOT,PEER,ROLE)
 p.episodes.change(scope,0,'configure',enabled=True,capture=True,reflect=True)

 def exchange(mid,words,reply,*,feedback=False):
  def respond(_messages,*,response_schema,**_options):
   body=dict.fromkeys(response_schema['required'])
   body.update(say=reply,translation=reply)
   if feedback:
    body['interaction_preference']={'slot':'questions','text':'想吐槽时先听他说完。','quote':words}
   else:
    body['episode_summary']={'summary':words,'quote':words}
   return json.dumps(body,ensure_ascii=False)
  q.side_effect=respond
  clock[0]+=10
  turn=asyncio.run(p.reply({**message(str(mid),words),'timestamp':int(clock[0])},cfg))
  assert store.delivery(turn['id'],'sending') and store.delivery(turn['id'],'sent',str(mid+1000),now=clock[0])
  return 'e:'+turn['id'],words

 first=exchange(101,'昨天我在台上忘了下一句。','怎么卡住的，然后呢？')
 second=exchange(102,'以后我吐槽时，先听我说完就好。','行，你慢慢讲。',feedback=True)
 prior='我意识到连着追问也可能让人想停下来。'
 next_stance='我愿意等对方讲完，之后再挑一件值得问的事。'
 pending_question={'question':'我什么时候能更好地听清对方是不是在求助？','change_if':'他说完后主动问起具体做法。'}

 def consider(items,stance,*,old_id=None):
  def model(messages,**_options):
   data=json.loads(messages[-1]['content'])
   notes=data['conversation_experiences']
   assert [n['id'] for n in notes]==[item[0] for item in items]
   if old_id:
    assert data['earlier_opinions']==[]
    assert prior not in messages[-1]['content']
   else:
    assert notes[1]['feedback'] is True and notes[1]['friend_said']==second[1]
   value=answer(items[0][0],stance=stance,topic='先听',quote=items[0][1])
   value['updates'][0]['basis'].append({'source_id':items[1][0],'quote':items[1][1]})
   value['updates'][0]['reason']='我留意到自己的追问时机可以更自然。'
   value['updates'][0]['open_question']=None if old_id else pending_question
   return json.dumps(value,ensure_ascii=False)
  q.side_effect=model
  assert tick(reflection,cfg)=={'state':'saved'}
  return reflection.view(ROLE,cfg)['entries'][0]

 original=consider([first,second],prior)
 config_path=tmp_path/'feedback-config.json'
 config_path.write_text(json.dumps(cfg),encoding='utf-8')
 cards=tmp_path/'feedback-cards';cards.mkdir()
 backup=QQBackupCenter(p,config_path,cards=cards,shared_memory=tmp_path/'feedback-memory.sqlite3')
 snapshot=backup.create('a'*32)
 with closing(store.connect()) as db,db:
  db.execute('DELETE FROM qq_reflection_notes')
  db.execute('DELETE FROM qq_interaction_preferences')
  db.execute('DELETE FROM qq_interaction_members')
 plan=backup.preview(snapshot['id'],['history','memory'])
 assert backup.restore(plan['plan_token'])['state']=='completed'
 assert prior in reflection.reference(ROLE,'你为什么先听？',SCOPE,cfg)
 assert pending_question['question'] in reflection.reference(ROLE,'你为什么先听？',SCOPE,cfg)

 preference,=p.interaction.view(scope)['entries']
 p.interaction.remove(scope,PEER,preference['slot'],preference['revision'])
 assert prior not in reflection.reference(ROLE,'你为什么先听？',SCOPE,cfg)
 clock[0]+=61*60
 third=exchange(103,'昨天聊完我才发现，先听我说完挺有用。','我当时也听明白了。')
 fourth=exchange(104,'今天我把烦心事讲完后，发现有件事可以问你。','那我们从那件事聊。')
 current=consider([third,fourth],next_stance,old_id=original['id'])
 assert current['id']==original['id'] and current['revision']==2
 assert next_stance in reflection.reference(ROLE,'你为什么先听？',SCOPE,cfg)
 assert not current['history'][1]['exchanges']

 newer=backup.create('b'*32)
 with closing(store.connect()) as db,db:
  db.execute('DELETE FROM qq_reflection_notes WHERE id=?',(current['id'],))
 plan=backup.preview(newer['id'],['history','memory'])
 assert backup.restore(plan['plan_token'])['state']=='completed'
 restored=reflection.view(ROLE,cfg)['entries'][0]
 assert [version['revision'] for version in restored['history']]==[2]
 assert next_stance in reflection.reference(ROLE,'你为什么先听？',SCOPE,cfg)


@pytest.mark.parametrize('decline',[False,True])
def test_an_actual_answer_to_her_own_question_can_inform_later_reflection(tmp_path,decline):
 from server.qq_backup_center import QQBackupCenter

 p,store,q,_,cfg,clock,reflection=setup(tmp_path)
 p.episodes.change(('private',BOT,PEER,ROLE),0,'configure',enabled=True,capture=True,reflect=True)
 question='你觉得我什么时候先听一会儿比较好？'
 first_words='昨天说到这件事时我有点急。'
 their_answer='这题今天先跳过吧。' if decline else '我猜是我还在回想的时候，先听一会儿会比较舒服。'

 def reply(messages,*,response_schema,**_options):
  body=dict.fromkeys(response_schema['required'])
  if 'own_question_reply' in body:
   words='好，那就先放下。' if decline else '我懂了，你还在想的时候先别打断。'
   body.update(say=words,translation=words,own_question_reply={
       'operation':'decline' if decline else 'tentative','quote':their_answer})
  else:
   body.update(say=question,translation=question,own_question=question,
               episode_summary={'summary':first_words,'quote':first_words})
  return json.dumps(body,ensure_ascii=False)

 q.side_effect=reply
 clock[0]+=10
 first=asyncio.run(p.reply({**message('101',first_words),'timestamp':int(clock[0])},cfg))
 assert store.delivery(first['id'],'sending') and store.delivery(first['id'],'sent','3001',now=clock[0])
 clock[0]+=10
 answered=asyncio.run(p.reply({**message('102',their_answer),'timestamp':int(clock[0]),'reply_to':'3001'},cfg))
 assert store.delivery(answered['id'],'sending') and store.delivery(answered['id'],'sent','3002',now=clock[0])
 if decline:
  assert tick(reflection,cfg)=={'state':'idle'} and q.await_count==2
  return

 stance='我想给正在回想的人多留一点空白。'

 def reflect(messages,**_options):
  first_note,second_note=json.loads(messages[-1]['content'])['conversation_experiences']
  assert second_note['id']=='e:'+answered['id'] and second_note['your_question']==question
  assert second_note['friend_said']==their_answer and second_note['answer_outcome']=='tentative'
  result=answer(first_note['id'],stance=stance,topic='先听',quote=first_words)
  result['updates'][0]['basis'].append({'source_id':second_note['id'],'quote':their_answer})
  result['updates'][0]['open_question']=None
  return json.dumps(result,ensure_ascii=False)

 q.side_effect=reflect
 assert tick(reflection,cfg)=={'state':'saved'}
 initial,=reflection.view(ROLE,cfg)['entries']
 assert initial['stance']==stance
 config_path=tmp_path/'answered-reflection-config.json'
 config_path.write_text(json.dumps(cfg),encoding='utf-8')
 cards=tmp_path/'answered-reflection-cards';cards.mkdir()
 backup=QQBackupCenter(p,config_path,cards=cards,shared_memory=tmp_path/'answered-memory.sqlite3')
 snapshot=backup.create('a'*32)
 with closing(store.connect()) as db,db:
  db.execute('DELETE FROM qq_reflection_notes')
  db.execute('DELETE FROM qq_peer_question_replies')
  db.execute('DELETE FROM qq_peer_question_archive')
 plan=backup.preview(snapshot['id'],['history','memory'])
 assert backup.restore(plan['plan_token'])['state']=='completed'
 remembered=reflection.reference(ROLE,'你现在怎么看先听？',SCOPE,cfg)
 assert stance in remembered and their_answer in remembered


@pytest.mark.parametrize('case',['exact','different','tentative','paraphrase','unlinked_paraphrase','undelivered_paraphrase',
                                 'ordinary_link','ordinary_invalid','ordinary_unsent','ordinary_with_summary','ordinary_backup',
                                 'ordinary_withdrawn','ordinary_prioritized','ordinary_check_view','ordinary_check_stale','ordinary_check_backup',
                                 'ordinary_correction','ordinary_correction_batched',
                                 'ordinary_correction_unsent','ordinary_correction_withdrawn',
                                 'ordinary_correction_delayed','ordinary_correction_competing'])
def test_a_confirmed_answer_can_clear_an_open_reflection_with_an_earlier_exchange(tmp_path,case):
 p,store,q,_,cfg,clock,reflection=setup(tmp_path)
 scope=('private',BOT,PEER,ROLE)
 p.episodes.change(scope,0,'configure',enabled=True,capture=True,reflect=True)
 question='我什么时候问你一个具体问题会更合适？'
 initial='我可以先听一会儿，等聊天到一个可以接话的地方。'
 correcting=case.startswith('ordinary_correction')
 prioritized=case=='ordinary_prioritized'
 checking=case.startswith('ordinary_check')
 rehearsal='整个排练最麻烦的是第三首，我一会儿再讲细节。'
 settled='我更愿意让她把一小段讲完，停下来时才问。' if correcting or checking else initial

 def talk(mid,words,speech,*,quote='',delivery='sent',**fields):
  def respond(messages,*,response_schema,**_options):
   body=dict.fromkeys(response_schema['required'])
   assert set(fields)<=set(body)
   if isinstance(fields.get('own_question'),dict):
    if checking:assert '"existing_view": '+json.dumps(initial,ensure_ascii=False) in messages[0]['content']
    else:assert question in messages[0]['content']
    choices=response_schema['properties']['own_question']['anyOf'][1]['properties']['reflection_choice']['enum']
    assert choices==([1,2] if prioritized else [1])
   choice=(fields.get('own_question_reply') or {}).get('question_choice')
   if choice:
    choices=response_schema['properties']['own_question_reply']['anyOf'][1]['properties']['question_choice']['enum']
    assert choices==list(range(1,choice+1)) and '"previous_response":' in messages[0]['content']
    assert asked in messages[0]['content']
   body.update(say=speech,translation=speech,**fields)
   return json.dumps(body,ensure_ascii=False)
  q.side_effect=respond
  clock[0]+=10
  turn=asyncio.run(p.reply({**message(str(mid),words),'timestamp':int(clock[0]),'reply_to':quote},cfg))
  assert store.delivery(turn['id'],'sending')
  assert store.delivery(turn['id'],delivery,str(mid+1000) if delivery=='sent' else '',now=clock[0])
  return 'e:'+turn['id']

 one='昨天那件事里，我想先听完对方的解释。'
 two='今天我说话说到一半突然忘了后面要讲什么。'
 first=talk(101,one,'这会儿先听一会儿也挺好。',episode_summary={'summary':one,'quote':one})
 second=talk(102,two,'你慢慢想。',episode_summary={'summary':two,'quote':two})
 original=answer(first,stance=initial,topic='先听',quote=one)
 original['updates'][0]['basis'].append({'source_id':second,'quote':two})
 original['updates'][0]['open_question']=None if checking else {
     'question':question,'change_if':'他说清楚什么时候愿意聊到一个具体点。'}
 q.side_effect=None;q.return_value=json.dumps(original,ensure_ascii=False)
 assert tick(reflection,cfg)=={'state':'saved'}
 note,=reflection.view(ROLE,cfg)['entries']
 clock[0]+=61*60
 if prioritized or checking:
  from test_qq_episodes import SituationEncoder
  p.episodes.change(scope,1,'configure',enabled=True,automatic=True,capture=True,reflect=True)
  p.episodes.encoder=SituationEncoder(rehearsal,initial)
 if prioritized:
  with closing(store.connect()) as db,db:
   origin=dict(db.execute('SELECT * FROM qq_reflection_notes WHERE id=?',(note['id'],)).fetchone())
   for title in ('晚饭','花瓶'):
    reflection.insert(db,{**origin,'id':uuid.uuid4().hex,'created_at':clock[0]-1,'topic':title,
            'stance':'我还没有拿定主意。','exploration':json.dumps({
             'kind':'experience_question','question':'我为什么会在意'+title+'？','change_if':'有更具体的理由。'})})
 asked='你之后还想聊游戏吗？' if case=='different' else question
 receipt='1103'
 if case.startswith('ordinary_'):
  store.new_topic(BOT,PEER,ROLE,0)
  asked='你讲到哪儿时，我岔一句比较合适？'
  asking=talk(103,rehearsal,asked,
       delivery='uncertain' if case=='ordinary_unsent' else 'sent',
       own_question={'question':asked,'reflection_choice':99 if case=='ordinary_invalid' else 1})
  with closing(store.connect()) as db:
   saved=db.execute('SELECT question,reflection_question FROM qq_peer_question_archive WHERE id=?',(asking[2:],)).fetchone()
  if case=='ordinary_unsent':assert saved is None
  else:
   assert saved['question']==asked
   assert bool(saved['reflection_question'])==(case!='ordinary_invalid')
   if prioritized:
    assert json.loads(saved['reflection_question'])['id']==note['id']
   if checking:
    assert json.loads(saved['reflection_question'])=={
        'id':note['id'],'revision':1,'open_question':asked,'check_view':True}
  if case=='ordinary_withdrawn':
   p.episodes.change(scope,p.episodes.settings(scope)['revision'],'exclude',id=first[2:],excluded=True)
 elif case.endswith('paraphrase'):
  from server.qq_peer_proactive import DEFAULTS
  p.peer_proactive.configure((BOT,PEER,ROLE),0,**(DEFAULTS|{'enabled':True,'idle_minutes':30}))
  asked='你说到哪儿时，我追问一句会比较顺？'

  def ask_naturally(messages,*,response_schema,**_options):
   assert 'revisits_open_question' in response_schema['properties'] and question in messages[0]['content']
   body=dict.fromkeys(response_schema['required'])
   body.update(respond=True,say=asked,translation=asked,own_question=asked,
               revisits_open_question=case!='unlinked_paraphrase')
   return json.dumps(body,ensure_ascii=False)

  q.side_effect=ask_naturally
  draft=asyncio.run(p.peer_proactive.tick(BOT,cfg))
  assert draft['state']=='generated' and draft['reply']==asked
  assert p.peer_proactive.delivery(draft['id'],'sending',cfg)
  if case=='undelivered_paraphrase':
   assert p.peer_proactive.delivery(draft['id'],'uncertain',cfg)
  else:
   assert p.peer_proactive.delivery(draft['id'],'sent',cfg,receipt)
 else:
  talk(103,'嗯，我也想听听你有什么想问的。',asked,own_question=asked)
 words='我说完一个小段停下来时，你就可以问具体一点。'
 outcome='tentative' if case=='tentative' else 'answer'
 fields={} if case in ('undelivered_paraphrase','ordinary_unsent') else {'own_question_reply':{'operation':outcome,'quote':words}}
 if case=='ordinary_with_summary':fields['episode_summary']={'summary':'对方解释了排练聊到哪一段再问。','quote':'说完一个小段'}
 reply_id=talk(104,words,'那我留意你讲完一段的时候。',quote='' if case=='ordinary_with_summary' else receipt,**fields)
 if case=='ordinary_with_summary':
  with closing(store.connect()) as db:
   summary=db.execute('SELECT state,source_quote FROM qq_episode_summaries WHERE turn_id=?',(reply_id[2:],)).fetchone()
   assert tuple(summary)==('saved','说完一个小段')
 resolved=correcting or case in ('exact','paraphrase','ordinary_link','ordinary_with_summary','ordinary_backup',
                                'ordinary_prioritized','ordinary_check_view','ordinary_check_backup')
 if case=='ordinary_check_stale':
  with closing(store.connect()) as db,db:
   earlier=dict(db.execute('SELECT * FROM qq_reflection_notes WHERE id=?',(note['id'],)).fetchone())
   reflection.insert(db,{**earlier,'revision':2,'created_at':clock[0],'decision':'revise',
         'stance':'我已经有了新的看法，想先问对方需不需要停一停。'})
 if case in ('ordinary_backup','ordinary_check_backup'):
  from server.qq_backup_center import QQBackupCenter
  config_path=tmp_path/'question-config.json'
  config_path.write_text(json.dumps(cfg),encoding='utf-8')
  cards=tmp_path/'question-cards';cards.mkdir()
  backup=QQBackupCenter(p,config_path,cards=cards,shared_memory=tmp_path/'question-memory.sqlite3')
  snapshot=backup.create('a'*32)
  with closing(store.connect()) as db,db:
   db.execute('DELETE FROM qq_peer_question_archive WHERE id=?',(asking[2:],))
   db.execute('DELETE FROM qq_peer_question_replies WHERE turn_id=?',(reply_id[2:],))
  plan=backup.preview(snapshot['id'],['history','memory'])
  assert backup.restore(plan['plan_token'])['state']=='completed'
  with closing(store.connect()) as db:
   restored=db.execute('SELECT reflection_question FROM qq_peer_question_archive WHERE id=?',(asking[2:],)).fetchone()
   link=json.loads(restored['reflection_question'])
   assert link['id']==note['id']
   assert bool(link.get('check_view'))==checking

 def use_answer(messages,**_options):
  assert resolved and 'answer to your own open question' in messages[0]['content']
  data=json.loads(messages[-1]['content'])
  assert [source['id'] for source in data['conversation_experiences']]==[second,reply_id]
  assert data['conversation_experiences'][1]['friend_said']==words
  assert data['earlier_opinions'][0]['id']==note['id']
  result=answer(second,uid=note['id'],decision='revise' if correcting or checking else 'reinforce',
                stance=settled,topic='先听',quote=two)
  result['updates'][0]['basis'].append({'source_id':reply_id,'quote':words})
  result['updates'][0]['open_question']=None
  return json.dumps(result,ensure_ascii=False)

 q.side_effect=use_answer
 calls=q.await_count
 if not resolved:
  assert tick(reflection,cfg)=={'state':'idle'} and q.await_count==calls
  return
 assert tick(reflection,cfg)=={'state':'saved'} and q.await_count==calls+1
 current=next(n for n in reflection.view(ROLE,cfg)['entries'] if n['id']==note['id'])
 assert current['revision']==2 and current['exploration'] is None and current['stance']==settled
 with closing(store.connect()) as db:
  rows=db.execute('SELECT source_id FROM qq_reflection_inputs ORDER BY rowid').fetchall()
  assert [row['source_id'] for row in rows]==[first,second,reply_id]
 if not correcting:return

 clock[0]+=86400
 correction='我是说昨天排练那次。平时如果没听懂，你直接问一句就好。'
 corrected='聊排练时可以等停顿，平时有不懂的就自然问一句。'
 assert settled in reflection.reference(ROLE,'你现在怎么看先听？',SCOPE,cfg)
 repair={}
 correction_reply={'operation':'answer','quote':correction}
 quote='' if case=='ordinary_correction' else '1104'
 if case=='ordinary_correction_batched':
  p.affect.configure(scope,0,True)
  other='刚才我在找第三首曲子的谱子。'
  talk(105,other,'找到了吗？',episode_summary={'summary':other,'quote':other})
  repair={'affect_repair':{'earlier':'那我留意你讲完一段的时候。','clarification':correction}}
 if case in ('ordinary_correction_delayed','ordinary_correction_competing'):
  question_about_tea='要不要加点桂花？'
  competing=case=='ordinary_correction_competing'
  talk(105,'我想泡杯茶。',question_about_tea if competing else '我也觉得喝点热的舒服。',
       own_question=question_about_tea if competing else None)
  correction_reply['question_choice']=2 if competing else 1
  quote=''
 new_reply=talk(106,correction,'哦，你刚才说的是排练那次。',quote=quote,
                delivery='uncertain' if case=='ordinary_correction_unsent' else 'sent',
                own_question_reply=correction_reply,**repair)
 if repair:
  with closing(store.connect()) as db:
   summary=db.execute('SELECT state,origin,clarifies_turn_id FROM qq_episode_summaries WHERE turn_id=?',
                     (new_reply[2:],)).fetchone()
   assert tuple(summary)==('saved','clarification',reply_id[2:])
 if case=='ordinary_correction_unsent':
  assert settled in reflection.reference(ROLE,'你现在怎么看先听？',SCOPE,cfg)
  assert tick(reflection,cfg)=={'state':'idle'}
  return
 assert settled not in reflection.reference(ROLE,'你现在怎么看先听？',SCOPE,cfg)

 def reconsider(messages,**_options):
  assert 'correction to an answer you had relied on' in messages[0]['content']
  data=json.loads(messages[-1]['content'])
  assert [source['id'] for source in data['conversation_experiences']]==[second,new_reply]
  assert data['conversation_experiences'][1]['friend_said']==correction
  assert data['earlier_opinions']==[{'id':note['id'],'revision':2,'topic':'先听'}]
  assert words not in messages[-1]['content'] and settled not in messages[-1]['content']
  if case=='ordinary_correction_withdrawn':
   p.episodes.change(scope,p.episodes.settings(scope)['revision'],'exclude',id=second[2:],excluded=True)
  result=answer(second,uid=note['id'],decision='revise',stance=corrected,topic='先听',quote=two)
  result['updates'][0]['basis'].append({'source_id':new_reply,'quote':correction})
  result['updates'][0]['open_question']=None
  return json.dumps(result,ensure_ascii=False)

 q.side_effect=reconsider
 calls=q.await_count
 outcome=tick(reflection,cfg)
 assert q.await_count==calls+1
 current,=reflection.view(ROLE,cfg)['entries']
 if case=='ordinary_correction_withdrawn':
  assert outcome=={'state':'cancelled'} and current['revision']==2
  assert not reflection.reference(ROLE,'你现在怎么看先听？',SCOPE,cfg)
  return
 assert outcome=={'state':'saved'}
 assert current['id']==note['id'] and current['revision']==3 and current['stance']==corrected
 assert {ref['id'] for ref in current['sources']}=={second,new_reply}
 remembered=reflection.reference(ROLE,'你现在怎么看先听？',SCOPE,cfg)
 assert corrected in remembered and settled not in remembered and words not in remembered
 assert '"reconsidered_on":' in remembered and '"new_evidence":' in remembered and correction in remembered
 recent=reflection.reference(ROLE,'你最近在想什么？',SCOPE,cfg,recent_experiences=True)
 assert '"reconsidered_on":' in recent and corrected in recent and settled not in recent and words not in recent
 with closing(store.connect()) as db:
  rows=db.execute('SELECT source_id FROM qq_reflection_inputs ORDER BY rowid').fetchall()
  assert [row['source_id'] for row in rows]==[first,second,reply_id,new_reply]


def test_reflection_without_a_provider_call_releases_the_source_for_a_later_idle_slot(tmp_path):
 p,_,q,_,cfg,clock,reflection=setup(tmp_path)
 source=seed(p,clock)

 async def activity_arrived():
  p.lock.interrupt_idle()
  return False

 assert tick(reflection,cfg,idle_check=activity_arrived)=={'state':'cancelled'}
 q.assert_not_awaited()
 assert reflection.view(ROLE,cfg)['used_today']==0
 clock[0]+=61*60
 q.return_value=json.dumps(answer(source))
 assert tick(reflection,cfg)=={'state':'saved'}
 assert reflection.view(ROLE,cfg)['used_today']==1 and q.await_count==1


@pytest.mark.parametrize('interrupt_again', [False, True])
def test_a_new_qq_message_cancels_inflight_reflection_and_allows_one_idle_reconsideration(tmp_path, interrupt_again):
 p,_,q,_,cfg,clock,reflection=setup(tmp_path)
 source=seed(p,clock)

 async def scenario(mid):
  started,stopped=asyncio.Event(),asyncio.Event()

  async def model(messages,*,response_schema,**_options):
   if '[Local character reflection;' in messages[0]['content']:
    started.set()
    try:
     await asyncio.Event().wait()
    finally:
     stopped.set()
   result=dict.fromkeys(response_schema['required'])
   result.update(say='嗯，我在。',translation='嗯，我在。')
   return json.dumps(result,ensure_ascii=False)

  q.side_effect=model
  worker=asyncio.create_task(reflection.tick(cfg))
  await asyncio.wait_for(started.wait(),3)
  foreground=await asyncio.wait_for(p.reply({**message(mid,'换个话题吧。'),'timestamp':int(clock[0])},cfg),3)
  assert foreground['reply']=='嗯，我在。'
  assert await asyncio.wait_for(worker,3)=={'state':'cancelled'}
  assert stopped.is_set()

 asyncio.run(scenario('100'))
 assert not reflection.view(ROLE,cfg)['entries']
 assert not p.lock.locked()
 assert p.usage.view(feature='reflection')['totals']['cancelled']==1
 assert reflection.view(ROLE,cfg)['used_today']==1 and tick(reflection,cfg)=={'state':'idle'}

 clock[0]+=61*60
 if interrupt_again:
  asyncio.run(scenario('101'))
  assert not reflection.view(ROLE,cfg)['entries']
  assert p.usage.view(feature='reflection')['totals']['cancelled']==2
 else:
  q.side_effect=None
  q.return_value=json.dumps(answer(source),ensure_ascii=False)
  assert tick(reflection,cfg)=={'state':'saved'}
  assert len(reflection.view(ROLE,cfg)['entries'])==1

 clock[0]+=86400
 assert tick(reflection,cfg)=={'state':'idle'}


ART_QUOTE = '大片留白把窗边那一点暖光衬了出来。'
ART_TASTE = '我常喜欢用大片留白衬出一点光的画面。'
ART_URL = 'https://gchat.qpic.cn/artwork'


def visual_note(source, **changes):
 return answer(source,**({'topic':VISUAL_TASTE_TOPIC,'stance':ART_TASTE,'quote':ART_QUOTE}|changes))


def test_repeated_taste_reaches_the_model_with_the_current_picture(tmp_path):
 from io import BytesIO
 from PIL import Image, ImageDraw
 from llm.visual_context import attach_openai_chat_image, visual_notice_text
 from server.qq_media import visual_image
 from server.qq_groups import QQGroupChannel
 from test_qq_groups import GROUP, event

 p,s,q,active,cfg,clock,r=setup(tmp_path)
 first=seed(p,clock,url='https://example.com/drawing-one',body=ART_QUOTE)
 q.return_value=json.dumps(visual_note(first))
 assert tick(r,cfg)['state']=='saved'
 note,=r.view(ROLE,cfg)['entries']
 assert note['state']=='tentative' and VISUAL_TASTE_TOPIC in q.call_args.args[0][0]['content']
 assert ART_TASTE not in r.visual_taste_reference(ROLE,SCOPE,cfg)

 clock[0]+=86400
 second_art='整片暗色只留下肩头一圈亮边，人物一下就立住了。'
 second=seed(p,clock,url='https://example.org/drawing-two',body=second_art)
 q.return_value=json.dumps(visual_note(second,uid=note['id'],decision='reinforce',quote=second_art))
 assert tick(r,cfg)['state']=='saved' and r.view(ROLE,cfg)['entries'][0]['state']=='sustained'

 image=BytesIO()
 drawing=Image.new('RGB',(48,48),'navy')
 lines=ImageDraw.Draw(drawing)
 for x in range(2,48,4):lines.line((x,0,48-x,48),fill='purple')
 lines.ellipse((4,5,12,13),fill='gold')
 drawing.save(image,'PNG')
 p.media.visual=AsyncMock(return_value=visual_image(image.getvalue()))
 speech='这张画得挺满，但左上那一点光一下就把我拉过去了。'

 async def visual_reply(messages, *, response_schema, **options):
  value=dict.fromkeys(response_schema['required'])
  value.update(say=speech,translation=speech)
  return json.dumps(value,ensure_ascii=False)

 q.side_effect=visual_reply
 turn={**message(text='这张你喜欢哪里？'),'timestamp':int(clock[0]),'image_url':ART_URL}
 assert asyncio.run(p.reply(turn,cfg))['reply']==speech
 messages=q.call_args.args[0];context=q.call_args.kwargs['visual_context']
 assert ART_TASTE not in messages[0]['content']
 transmitted=attach_openai_chat_image(messages,context)[-1]['content']
 assert ART_TASTE in transmitted[0]['text'] and 'an exception can appeal' in transmitted[0]['text']
 assert transmitted[1]['type']=='image_url' and ART_TASTE not in visual_notice_text('',context,supported=False)

 cfg.update(group_enabled=True,allowed_groups=[GROUP],group_receive_images=True)
 group=QQGroupChannel(p,reference=AsyncMock(return_value=''),config=lambda:cfg)
 group_turn=event('101',text='也看看这张',timestamp=int(clock[0]),image_url=ART_URL)
 assert asyncio.run(group.reply(group_turn,cfg))['reply']==speech
 assert ART_TASTE in q.call_args.kwargs['visual_context']['character_taste']

 p.media.visual.side_effect=ValueError('image unavailable')
 asyncio.run(p.reply({**turn,'message_id':'102'},cfg))
 assert 'character_taste' not in q.call_args.kwargs['visual_context']

 live=r.view(ROLE,cfg)['entries'][0]
 r.pause(ROLE,live['id'],live['revision'],True)
 assert ART_TASTE not in r.visual_taste_reference(ROLE,SCOPE,cfg)
 assert q.await_count==5


@pytest.mark.parametrize('coverage',['metadata','search_excerpt','title_only','private'])
def test_visual_taste_needs_public_content_and_a_quote_from_its_body(tmp_path,coverage):
 p,s,q,active,cfg,clock,r=setup(tmp_path)
 if coverage=='private':
  source=scoped_seed(p,clock,cfg,body=ART_QUOTE)
 else:
  source=seed(p,clock,body='正文只介绍了发布日期。' if coverage=='title_only' else ART_QUOTE)
  if coverage=='title_only':
   with closing(s.connect()) as db,db:
    db.execute('UPDATE qq_reading_runs SET title=? WHERE id=?',(ART_QUOTE,source[2:]))
  else:
   with closing(s.connect()) as db,db:
    db.execute('UPDATE qq_reading_runs SET kind=? WHERE id=?',(coverage,source[2:]))
 q.return_value=json.dumps(visual_note(source))
 assert tick(r,cfg)['state']=='saved'
 assert not r.view(ROLE,cfg)['entries'] and ART_TASTE not in r.visual_taste_reference(ROLE,SCOPE,cfg)

def test_source_bound_opinion_survives_reload_and_is_recalled_without_another_model(tmp_path):
 from server.qq_reflection import REFERENCE, day
 p,s,q,active,cfg,clock,r=setup(tmp_path);key=seed(p,clock);q.return_value=json.dumps(answer(key),ensure_ascii=False)
 assert tick(r,cfg)['state']=='saved' and q.await_count==1
 assert q.call_args.kwargs['response_schema']['properties'].keys()=={'updates'}
 entry=r.view(ROLE,cfg)['entries'][0];assert entry['state']=='tentative' and entry['sources'][0]['quote']==NOTE
 restored=QQReflection(p.reading);assert restored.view(ROLE,cfg)['entries'][0]['stance']==STANCE
 reference=restored.reference(ROLE,'示例游戏的失败反馈呢',SCOPE,cfg)
 assert STANCE in reference and not restored.reference(ROLE,'你好呀',SCOPE,cfg)
 first,=json.loads(reference.removeprefix(REFERENCE))
 assert first['first_view']['date']==day(clock[0]) and first['first_view']['reason']==entry['reason']
 assert first['first_view']['basis']['urls']==['https://example.com/article']
 q.return_value=json.dumps({'action':None,'say':'そう思う。','translation':'我也在意失败的反馈。'})
 result=asyncio.run(p.reply({**message(text='示例游戏的失败反馈呢'),'timestamp':int(clock[0])},cfg))
 assert q.await_count==2 and STANCE in q.call_args.args[0][0]['content']
 assert '反思已保存' not in result['reply']

def test_revision_keeps_history_and_reinforcement_needs_different_sources_and_dates(tmp_path):
 from server.qq_reflection import day
 p,s,q,active,cfg,clock,r=setup(tmp_path);first=seed(p,clock);q.return_value=json.dumps(answer(first));tick(r,cfg)
 entry=r.view(ROLE,cfg)['entries'][0];clock[0]+=86400
 second_words='示例游戏在每次失败之后，会指出刚才漏看了哪个攻击提示。'
 second=seed(p,clock,url='https://example.org/second',body=second_words)
 q.return_value=json.dumps(answer(second,uid=entry['id'],decision='reinforce',quote=second_words));tick(r,cfg)
 newer=r.view(ROLE,cfg)['entries'][0];assert newer['state']=='sustained' and len(newer['history'])==2
 recalled=r.reference(ROLE,'示例游戏',SCOPE,cfg)
 assert '"new_evidence":' in recalled and '"earlier_stance":' not in recalled
 clock[0]+=86400;third=seed(p,clock,url='https://example.net/third')
 q.return_value=json.dumps(answer(third,uid=entry['id'],decision='revise',stance='我现在更看重失败反馈与叙事节奏的平衡。'));tick(r,cfg)
 newer=r.view(ROLE,cfg)['entries'][0];assert newer['revision']==3 and newer['state']=='tentative'
 assert len(newer['sources'])==1 and newer['history'][-1]['stance']==STANCE
 change=r.recall_change(ROLE,'示例游戏',SCOPE,cfg,[],timeline=True,detailed=True)
 assert change['before_date']==day(entry['created_at']) and change['first_view']['basis']['quote']==NOTE

def test_reinforcement_preserves_when_and_why_the_stance_originally_changed(tmp_path):
 from server.qq_reflection import REFERENCE, day

 p,_,q,_,cfg,clock,reflection=setup(tmp_path)
 original=seed(p,clock)
 q.return_value=json.dumps(answer(original))
 assert tick(reflection,cfg)=={'state':'saved'}
 note=reflection.view(ROLE,cfg)['entries'][0]
 clock[0]+=86400
 changed_on=day(clock[0])
 first_reason='太早出现的提示会打断玩家自己试出规律的过程。'
 changed_stance='我更喜欢让提示等到玩家连续失败之后。'
 first_quote='连续失败后才出现提示，留给玩家探索的空间更大。'
 first_source=seed(p,clock,url='https://example.org/change',body=first_quote)
 proposal=answer(first_source,uid=note['id'],decision='revise',stance=changed_stance,quote=first_quote)
 proposal['updates'][0]['reason']=first_reason
 q.return_value=json.dumps(proposal)
 assert tick(reflection,cfg)=={'state':'saved'}
 clock[0]+=86400
 second_quote='在另一款游戏里，晚些提示也让人更愿意多试几次。'
 second_source=seed(p,clock,url='https://example.net/support',body=second_quote)
 q.return_value=json.dumps(answer(second_source,uid=note['id'],decision='reinforce',
                                  stance=changed_stance,quote=second_quote))
 assert tick(reflection,cfg)=={'state':'saved'}
 item,=json.loads(reflection.reference(ROLE,'示例游戏',SCOPE,cfg).removeprefix(REFERENCE))
 assert item['state']=='sustained' and item['earlier_stance']==STANCE
 assert item['change_reason']==first_reason and item['change_evidence']['quote']==first_quote
 assert item['new_evidence']['quote']==second_quote
 assert item['first_view']['reason']==note['reason'] and item['first_view']['date']==day(note['created_at'])
 assert item['change_date']==changed_on
 change=reflection.recall_change(ROLE,'示例游戏',SCOPE,cfg,[],timeline=True,
                                from_date=changed_on,through_date=changed_on,detailed=True)
 assert change['date']==changed_on and change['reason']==first_reason
 assert change['after']==changed_stance and change['basis']['quote']==first_quote
 assert not reflection.recall_change(ROLE,'示例游戏',SCOPE,cfg,[],timeline=True,from_date=day(clock[0]))
 with closing(p.store.connect()) as db,db:
  share,=reflection.public_changes(db,ROLE,cfg,now=clock[0])
  assert share['revision']==2 and share['reason']==first_reason and share['basis'][0]['quote']==first_quote
 reflection.pause(ROLE,note['id'],3,True)
 assert not reflection.reference(ROLE,'示例游戏',SCOPE,cfg)
 reflection.pause(ROLE,note['id'],4,False)
 resumed,=json.loads(reflection.reference(ROLE,'示例游戏',SCOPE,cfg).removeprefix(REFERENCE))
 assert resumed['first_view']==item['first_view'] and resumed['change_date']==changed_on
 assert resumed['change_evidence']['quote']==first_quote and resumed['new_evidence']['quote']==second_quote
 with closing(p.store.connect()) as db,db:
  db.execute("UPDATE qq_reading_runs SET impression='已撤回观察' WHERE id=?",(first_source[2:],))
 assert not reflection.recall_change(ROLE,'示例游戏',SCOPE,cfg,[],timeline=True)
 assert not reflection.reference(ROLE,'示例游戏',SCOPE,cfg)


def test_current_view_can_cite_its_own_source_after_the_first_basis_is_removed(tmp_path):
 from server.qq_reflection import REFERENCE

 p,store,q,_,cfg,clock,reflection=setup(tmp_path)
 first=seed(p,clock)
 q.return_value=json.dumps(answer(first))
 assert tick(reflection,cfg)['state']=='saved'
 initial=reflection.view(ROLE,cfg)['entries'][0]
 clock[0]+=86400
 new='另一轮试玩更强调提示该在遇到困难以后出现。'
 second=seed(p,clock,url='https://example.org/later-record',body=new)
 q.return_value=json.dumps(answer(second,uid=initial['id'],decision='revise',stance=new,quote=new))
 assert tick(reflection,cfg)['state']=='saved'
 with closing(store.connect()) as db,db:
  db.execute("UPDATE qq_reading_runs SET state='forgotten' WHERE id=?",(first[2:],))
 item,=json.loads(reflection.reference(ROLE,'示例游戏',SCOPE,cfg).removeprefix(REFERENCE))
 assert item['stance']==new and item['current_basis']['quote']==new
 assert 'first_view' not in item and 'earlier_stance' not in item and 'change_date' not in item


def test_new_evidence_can_revise_an_opinion_without_repeating_its_original_topic(tmp_path):
 p,s,q,active,cfg,clock,r=setup(tmp_path)
 first=seed(p,clock)
 q.return_value=json.dumps(answer(first))
 assert tick(r,cfg)['state']=='saved'
 initial=r.view(ROLE,cfg)['entries'][0]
 clock[0]+=86401
 url='https://example.org/interview';quote='反复失败以后才出现提示，有些玩家更愿意自己探索。'
 second=seed(p,clock,url=url,body=quote)
 with closing(s.connect()) as db,db:
  db.execute('UPDATE qq_reading_runs SET title=? WHERE id=?',('开发者访谈',second[2:]))
 q.return_value=json.dumps(answer(second,uid=initial['id'],decision='revise',quote=quote,
  stance='应该等玩家连续失败后再给提示。'))

 assert tick(r,cfg)['state']=='saved'
 reference=r.reference(ROLE,'你怎么看示例游戏的失败反馈',SCOPE,cfg)
 assert all(item in reference for item in ('earlier_stance','new_evidence',STANCE,quote,url))
 assert not r.reference(ROLE,'晚上吃什么',SCOPE,cfg)

def test_private_reply_can_explain_a_changed_opinion_without_repeating_the_topic(tmp_path):
 from server.qq_reflection import REFERENCE

 p,s,q,_,cfg,clock,r=setup(tmp_path)
 first=seed(p,clock)
 q.return_value=json.dumps(answer(first))
 assert tick(r,cfg)['state']=='saved'
 initial=r.view(ROLE,cfg)['entries'][0]
 clock[0]+=86401
 evidence='访谈里说，连续失败几次才出现提示，有些玩家会更愿意自己探索。'
 newer=seed(p,clock,url='https://example.org/interview',body=evidence)
 updated='我更喜欢等玩家反复失败后再给提示。'
 q.return_value=json.dumps(answer(newer,uid=initial['id'],decision='revise',stance=updated,quote=evidence))
 assert tick(r,cfg)['state']=='saved'

 def chat(mid,words,response):
  q.return_value=json.dumps({'action':None,'say':response,'translation':response})
  result=asyncio.run(p.reply({**message(mid,text=words),'timestamp':int(clock[0])},cfg))
  assert result['reply']==response
  assert s.delivery(result['id'],'sending') and s.delivery(result['id'],'sent',str(1000+int(mid)))
  return q.call_args.args[0][0]['content']

 chat('100','示例游戏，你现在怎么想？','我后来改了一点看法。')
 system=chat('101','那后来为什么改主意呢？','读了那段访谈，我才觉得提示早点出来也会打断探索。')
 assert all(value in system for value in ('"topic_from_previous_message":true','earlier_stance',STANCE,updated,evidence))
 assert REFERENCE not in chat('102','晚上吃什么？','想吃点热的。')
 assert q.await_count==5

def test_quoting_a_delivered_old_reply_recalls_the_view_at_that_time(tmp_path):
 from server.qq_reflection import REFERENCE, day

 p,store,q,_,cfg,clock,reflection=setup(tmp_path)
 cfg['context_turns']=1
 initial=seed(p,clock)
 q.return_value=json.dumps(answer(initial))
 assert tick(reflection,cfg)['state']=='saved'
 note=reflection.view(ROLE,cfg)['entries'][0]
 first_day=day(clock[0])

 def chat(mid,words,reply_to=''):
  q.return_value=json.dumps({'action':None,'say':'我想了一下。','translation':'我想了一下。'})
  turn={**message(mid,text=words),'reply_to':reply_to,'timestamp':int(clock[0])}
  result=asyncio.run(p.reply(turn,cfg))
  assert result['state']=='generated'
  assert store.delivery(result['id'],'sending') and store.delivery(result['id'],'sent',str(1000+int(mid)))
  with closing(store.connect()) as db,db:
   db.execute('UPDATE qq_turns SET created_at=? WHERE id=?',(clock[0],result['id']))
  return q.call_args.args[0][0]['content']

 chat('100','你喜欢示例游戏哪一点？')
 clock[0]+=2*86400
 later='这份访谈让我更喜欢等待玩家自己试出答案的设计。'
 later_key=seed(p,clock,url='https://example.org/after-the-chat',body=later)
 q.return_value=json.dumps(answer(later_key,uid=note['id'],decision='revise',stance=later,quote=later))
 assert tick(reflection,cfg)['state']=='saved'
 chat('101','晚上吃什么？')
 system=chat('102','那你当时为什么这样想？','1100')
 item,=json.JSONDecoder().raw_decode(system.split(REFERENCE,1)[1])[0]
 assert item['stance']==later and item['topic_from_quoted_message']
 assert item['at_quoted_exchange']['stance']==STANCE and item['at_quoted_exchange']['date']==first_day
 assert item['at_quoted_exchange']['basis']['quote']==NOTE

 store.new_topic(BOT,PEER,ROLE,0)
 assert REFERENCE not in chat('103','那你当时为什么这样想？','1100')


@pytest.mark.parametrize('change',['quote','source','topic','foreign_id','reinforce_change','extra_field'])
def test_forged_basis_and_unauthorized_updates_never_enter_memory(tmp_path,change):
 p,s,q,active,cfg,clock,r=setup(tmp_path);key=seed(p,clock);value=answer(key)
 update=value['updates'][0]
 if change=='quote':update['basis'][0]['quote']='完全没有提供的句子'
 if change=='source':update['basis'][0]['source_id']='r:'+uuid.uuid4().hex
 if change=='topic':update['topic']='未出现的主题'
 if change=='foreign_id':update.update(id=uuid.uuid4().hex,decision='revise')
 if change=='reinforce_change':update.update(id=uuid.uuid4().hex,decision='reinforce',stance='偷偷改变原立场')
 if change=='extra_field':update['group_id']='333333333'
 q.return_value=json.dumps(value);assert tick(r,cfg)['state']=='failed'
 assert not r.view(ROLE,cfg)['entries'] and q.await_count==1

@pytest.mark.parametrize('repeat', ['same_url', 'same_quote_elsewhere', 'same_body_elsewhere', 'official_alias'])
def test_same_source_repetition_does_not_form_a_sustained_view(tmp_path, repeat):
 p,s,q,active,cfg,clock,r=setup(tmp_path)
 original='https://www.bilibili.com/video/BVexample?p=1' if repeat=='official_alias' else 'https://example.com/article'
 second_quote='示例游戏也会在重试前指出玩家哪里可以多看一眼。'
 body=NOTE+second_quote if repeat=='same_body_elsewhere' else NOTE
 key=seed(p,clock,url=original,body=body);q.return_value=json.dumps(answer(key));tick(r,cfg)
 entry=r.view(ROLE,cfg)['entries'][0];clock[0]+=86400
 other_url={'same_url':original,'official_alias':'https://bilibili.com/video/BVexample/?spm_id_from=share'}.get(repeat,'https://example.org/copied')
 words=second_quote if repeat in ('official_alias','same_body_elsewhere') else (
     NOTE[:-1]+'！' if repeat=='same_quote_elsewhere' else NOTE)
 newer=seed(p,clock,url=other_url,body=body if repeat=='same_body_elsewhere' else words)
 q.return_value=json.dumps(answer(newer,uid=entry['id'],decision='reinforce',quote=words));tick(r,cfg)
 assert r.view(ROLE,cfg)['entries'][0]['state']=='tentative'
 with closing(s.connect()) as db,db:
  db.execute("UPDATE qq_reflection_notes SET state='sustained' WHERE id=? AND revision=2",(entry['id'],))
 assert r.view(ROLE,cfg)['entries'][0]['state']=='tentative'

def test_titles_alone_do_not_make_a_sustained_view(tmp_path):
 p,s,q,_,cfg,clock,r=setup(tmp_path)
 first=seed(p,clock,body='提到新手练习的节奏。')
 q.return_value=json.dumps(answer(first,quote='示例游戏'))
 assert tick(r,cfg)['state']=='saved'
 entry,=r.view(ROLE,cfg)['entries']
 clock[0]+=86400
 second=seed(p,clock,url='https://example.org/comment',body='分享失败后想调整的地方。')
 with closing(s.connect()) as db,db:
  db.execute("UPDATE qq_reading_runs SET title=? WHERE id=?",('示例游戏随手谈',second[2:]))
 q.return_value=json.dumps(answer(second,uid=entry['id'],decision='reinforce',quote='随手谈'))
 assert tick(r,cfg)['state']=='saved'
 current,=r.view(ROLE,cfg)['entries']
 assert current['state']=='tentative' and current['source_available']


def test_scoped_notes_cannot_leak_to_another_peer_group_or_character(tmp_path):
 p,s,q,active,cfg,clock,r=setup(tmp_path);key=scoped_seed(p,clock,cfg);q.return_value=json.dumps(answer(key));tick(r,cfg)
 assert STANCE in r.reference(ROLE,'示例游戏',SCOPE,cfg)
 assert not r.reference(ROLE,'示例游戏',BOT+':private:345678901',cfg)
 assert not r.reference(ROLE,'示例游戏',BOT+':group:222222222',cfg)
 assert not r.reference('lou-red-codevein2','示例游戏',SCOPE,cfg)
 cfg['allowed_users']=[];assert not r.reference(ROLE,'示例游戏',SCOPE,cfg)

@pytest.mark.parametrize('change',['delete','edit','disable_summary','pause_peer'])
def test_source_deletion_correction_or_revocation_stops_recall(tmp_path,change):
 p,s,q,active,cfg,clock,r=setup(tmp_path);key=scoped_seed(p,clock,cfg);q.return_value=json.dumps(answer(key));tick(r,cfg)
 if change=='disable_summary':p.reading.store.change(ROLE,'memory',revision=p.reading.store.view(ROLE)['revision'],enabled=False)
 elif change=='pause_peer':
  with closing(s.connect()) as db,db:db.execute('INSERT OR REPLACE INTO qq_peer_controls VALUES(?,?,?,?)',(BOT,PEER,1,1))
 else:
  with closing(s.connect()) as db,db:
   if change=='delete':db.execute('DELETE FROM qq_reading_runs WHERE id=?',(key[2:],))
   else:db.execute('UPDATE qq_reading_runs SET impression=? WHERE id=?',('修订后的摘要',key[2:]))
 assert not r.reference(ROLE,'示例游戏',SCOPE,cfg)

def test_manual_pause_is_revisioned_and_not_automatically_reenabled(tmp_path):
 p,s,q,active,cfg,clock,r=setup(tmp_path);key=seed(p,clock);q.return_value=json.dumps(answer(key));tick(r,cfg)
 entry=r.view(ROLE,cfg)['entries'][0];r.pause(ROLE,entry['id'],entry['revision'],True)
 assert not r.reference(ROLE,'示例游戏',SCOPE,cfg)
 with pytest.raises(HTTPException):r.pause(ROLE,entry['id'],entry['revision'],False)
 clock[0]+=3601;new=seed(p,clock,url='https://example.org/new');q.return_value=json.dumps(answer(new));tick(r,cfg)
 assert len(r.view(ROLE,cfg)['entries'])==1 and r.view(ROLE,cfg)['entries'][0]['blocked']

def test_only_new_sources_are_claimed_and_no_new_material_means_no_model(tmp_path):
 p,s,q,active,cfg,clock,r=setup(tmp_path);key=seed(p,clock);q.return_value=json.dumps(answer(key));tick(r,cfg)
 clock[0]+=3601;assert tick(r,cfg)['state']=='idle' and q.await_count==1
 with closing(s.connect()) as db,db:db.execute('UPDATE qq_reading_runs SET started_at=? WHERE id=?',(clock[0],key[2:]))
 assert tick(r,cfg)['state']=='idle' and q.await_count==1

def test_failed_attempt_uses_budget_and_is_not_retried_after_reload(tmp_path):
 p,s,q,active,cfg,clock,r=setup(tmp_path,limit=1);seed(p,clock);q.side_effect=TimeoutError
 assert tick(r,cfg)['state']=='failed' and q.await_count==1
 clock[0]+=3601;restored=QQReflection(p.reading)
 assert tick(restored,cfg)['state']=='budget' and q.await_count==1

@pytest.mark.parametrize('change',['settings','source','role'])
def test_inflight_changes_cancel_the_write(tmp_path,change):
 p,s,q,active,cfg,clock,r=setup(tmp_path);key=seed(p,clock)
 async def generate(*args,**kwargs):
  if change=='settings':r.configure(ROLE,1,False,2,60)
  if change=='source':
   with closing(s.connect()) as db,db:db.execute('DELETE FROM qq_reading_runs WHERE id=?',(key[2:],))
  if change=='role':active['character_id']='lou-red-codevein2'
  return json.dumps(answer(key))
 q.side_effect=generate;assert tick(r,cfg)['state']=='cancelled' and not r.view(ROLE,cfg)['entries']

def test_idle_and_no_new_opinion_paths_do_not_force_generation_or_a_memory(tmp_path):
 p,s,q,active,cfg,clock,r=setup(tmp_path);seed(p,clock)
 assert tick(r,cfg,available=False)['state']=='paused' and not q.await_count
 q.return_value=json.dumps({'updates':[]});assert tick(r,cfg)['state']=='saved'
 assert not r.view(ROLE,cfg)['entries']

def test_disabling_stops_injection_and_retains_history(tmp_path):
 p,s,q,active,cfg,clock,r=setup(tmp_path);key=seed(p,clock);q.return_value=json.dumps(answer(key));tick(r,cfg)
 r.configure(ROLE,1,False,2,60)
 assert not r.reference(ROLE,'示例游戏',SCOPE,cfg) and len(r.view(ROLE,cfg)['entries'])==1

def test_unsent_reading_note_is_not_reflected(tmp_path):
 p,s,q,active,cfg,clock,r=setup(tmp_path);key=scoped_seed(p,clock,cfg)
 with closing(s.connect()) as db,db:
  turn=db.execute('SELECT source_turn_id FROM qq_reading_runs WHERE id=?',(key[2:],)).fetchone()[0]
  db.execute("UPDATE qq_turns SET state='failed',sent_message_id='' WHERE id=?",(turn,))
 assert tick(r,cfg)['state']=='idle' and not q.await_count

def test_group_sources_and_group_reply_use_only_the_original_group(tmp_path):
 from test_qq_groups import setup as group_setup,event,GROUP
 from test_qq_bounded_search import action,scripted
 from server.qq_web import QQWeb
 group,p,q,_,_,cfg,_=group_setup(tmp_path);clock=[1800000000.];p.clock=lambda:clock[0]
 r=p.reading.reflection;r.configure(ROLE,0,True,2,60);clock[0]+=10
 cfg.update(group_auto_web=True,group_web_search=True)
 p.reading.store.change(ROLE,'memory',revision=0,enabled=True)
 p.web=QQWeb(AsyncMock(return_value={'text':'Title: 示例游戏\nURL: https://example.com/article\nContent: '+NOTE}))
 pending=scripted(q,[action(query='示例游戏'),action('finish')],note=NOTE)
 result=asyncio.run(group.reply({**event(text='请查示例游戏'),'timestamp':int(clock[0])},cfg))
 assert not pending
 group.store.delivery(result['id'],'sending');group.store.delivery(result['id'],'sent','200')
 with closing(p.store.connect()) as db,db:
  row=db.execute('SELECT id FROM qq_reading_runs WHERE source_turn_id=?',(result['id'],)).fetchone()
  db.execute('UPDATE qq_reading_runs SET started_at=? WHERE id=?',(clock[0],row['id']))
 q.side_effect=None;q.return_value=json.dumps(answer('r:'+row['id']));assert tick(r,cfg)['state']=='saved'
 group_scope=BOT+':group:'+GROUP
 assert STANCE in r.reference(ROLE,'示例游戏',group_scope,cfg) and not r.reference(ROLE,'示例游戏',SCOPE,cfg)
 async def normal_reply(messages,**options):
  fields={key:None for key in options['response_schema']['required']}
  fields.update(action=None,say='そう思う。',translation='我更在意反馈。')
  return json.dumps(fields)
 q.side_effect=normal_reply;result=asyncio.run(group.reply({**event('101',text='示例游戏的反馈呢'),'timestamp':int(clock[0])},cfg))
 assert STANCE in q.call_args.args[0][0]['content']

def test_public_video_memory_and_diary_duplicate_share_one_reflection_source(tmp_path):
 p,s,q,active,cfg,clock,r=setup(tmp_path)
 p.reading.videos.configure(ROLE,0,mode='auto',frames=6,max_seconds=600,automatic=True)
 key=seed(p,clock,url='https://www.bilibili.com/video/BVsynthetic')
 video_id=uuid.uuid4().hex
 with closing(s.connect()) as db,db:
  db.execute("UPDATE qq_reading_runs SET kind='video_frames' WHERE id=?",(key[2:],))
  db.execute('''INSERT INTO qq_video_memories(id,character_id,scope,source_key,url,title,watched_at,duration,
   sampled_times,summary,impression,topics,highlights,revision,text_basis) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
   (video_id,ROLE,'public','public-video','https://www.bilibili.com/video/BVsynthetic','示例游戏',clock[0],20,'[1,10]',NOTE,'我更在意反馈','[]','[]',1,'{}'))
 q.return_value=json.dumps(answer('v:'+video_id));assert tick(r,cfg)['state']=='saved'
 content=json.loads(q.call_args.args[0][-1]['content']);assert len(content['reading_notes'])==1
 assert 'sampled video' in content['reading_notes'][0]['coverage']

def test_enable_is_prospective_and_no_old_source_is_silently_processed(tmp_path):
 p,s,q,active,cfg,clock,r=setup(tmp_path)
 with closing(s.connect()) as db,db:db.execute('DELETE FROM qq_reflection_settings')
 seed(p,clock);clock[0]+=100;r.configure(ROLE,0,True,2,60)
 assert tick(r,cfg)['state']=='idle' and not q.await_count

def test_midflight_manual_pause_prevents_a_stale_revision(tmp_path):
 p,s,q,active,cfg,clock,r=setup(tmp_path);key=seed(p,clock);q.return_value=json.dumps(answer(key));tick(r,cfg)
 old=r.view(ROLE,cfg)['entries'][0];clock[0]+=3601;new=seed(p,clock,url='https://example.org/new')
 async def update(*args,**kwargs):
  r.pause(ROLE,old['id'],old['revision'],True)
  return json.dumps(answer(new,uid=old['id'],decision='reinforce'))
 q.side_effect=update;assert tick(r,cfg)['state']=='cancelled'
 latest=r.view(ROLE,cfg)['entries'][0];assert latest['blocked'] and latest['revision']==2

def test_exploration_history_pages_and_filters_preserve_public_run_and_retry(tmp_path):
 p,s,q,active,cfg,clock,r=setup(tmp_path)
 def add(db,uid,*,role=ROLE,state='saved',scope='',title='',retry_of='',diagnostics=''):
  db.execute('''INSERT INTO qq_reading_runs
   (id,subscription_id,character_id,started_at,state,scope,title,url,kind,retry_of,diagnostics)
   VALUES (?,'root',?,100,?,?,?,?,?,?,?)''',
   (uid,role,state,scope,title,'https://www.xiaoheihe.cn/app/bbs/link/'+uid,'article',retry_of,diagnostics))
  if not retry_of:
   db.execute('''INSERT INTO qq_interest_reads
    (run_id,character_id,root_id,item_id,selected_topic,settings_revision,item_revision,started_at,
     reflection_id,reflection_revision,question) VALUES (?,?,'root','','示例游戏',1,0,100,'note',1,?)''',
    (uid,role,'原问题 '+uid))
 ids=[format(i,'032x') for i in range(1,9)]
 with closing(s.connect()) as db,db:
  for n,uid in enumerate(ids):
   state={0:'unavailable',1:'interrupted',2:'failed'}.get(n,'saved')
   add(db,uid,state=state,title='原文章 '+uid)
  add(db,'f'*32,role='lou-red-codevein2',title='原文章 其他角色')
  add(db,'e'*32,scope=SCOPE,title='原文章 私聊')
 first=r.exploration_history(ROLE,cfg)
 assert first['total']==8 and first['has_more']
 assert [row['run_id'] for row in first['entries']]==ids[:2:-1]
 assert r.view(ROLE,cfg)['explorations']==first['entries']
 evidence={'evidence':'search_excerpt','supplemental_search':{'query':'同平台补搜','attempts':[]}}
 with closing(s.connect()) as db,db:
  add(db,'a'*32,title='补读文章 100%_正文',retry_of=ids[0],diagnostics=json.dumps(evidence))
  db.execute("UPDATE qq_reading_runs SET kind='search_excerpt' WHERE id=?",('a'*32,))
  add(db,'b'*32,title='后来新增')
 older=r.exploration_history(ROLE,cfg,before=int(first['next_before']))
 assert [row['run_id'] for row in older['entries']]==ids[2::-1] and not older['has_more']
 item=older['entries'][-1]
 assert item['state']=='unavailable' and item['retry']['state']=='saved'
 assert item['retry']['title']=='补读文章 100%_正文' and item['retry']['kind']=='search_excerpt'
 assert item['retry']['diagnostics']==evidence and item['diagnostics'] is None
 assert r.exploration_history(ROLE,cfg,q=' 100%_ ',status='saved')['entries']==[item]
 assert r.exploration_history(ROLE,cfg,status='unavailable')['total']==0
 assert r.exploration_history(ROLE,cfg,status='failed')['total']==2
 assert r.exploration_history(ROLE,cfg,q='示例游戏')['total']==9
 assert r.exploration_history(ROLE,cfg,q='原问题 '+ids[0])['entries']==[item]
 assert r.exploration_history('lou-red-codevein2',cfg)['total']==1
 assert q.await_count==0

def test_routes_separate_admin_settings_from_fixed_idle_tick(tmp_path,monkeypatch):
 import httpx
 from fastapi import FastAPI
 from server.qq_reflection import register_reflection_routes
 p,s,q,active,cfg,clock,r=setup(tmp_path);app=FastAPI();auth=[]
 def authorize(request,**options):auth.append(options);return cfg,p
 monkeypatch.setattr('llm.character_prompts.character_identity',lambda role:{'character_id':role})
 register_reflection_routes(app,authorize)
 async def check():
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
   response=await client.get('/qq/reflection',params={'character_id':ROLE});assert response.status_code==200 and auth[-1]['administration']
   assert (await client.get('/qq/reflection',params={'character_id':ROLE,'scope':'foreign'})).status_code==400
   history='/qq/reflection/history'
   response=await client.get(history,params={'character_id':ROLE,'status':'saved','q':'主题','before':20})
   assert response.status_code==200 and auth[-1]=={'administration':True,'allow_paused':True}
   assert response.json()=={'entries':[],'total':0,'q':'主题','status':'saved','has_more':False,'next_before':None}
   for params in ({'status':'foreign'},{'before':'0'},{'q':'a'*101},{'scope':'foreign'}):
    assert (await client.get(history,params={'character_id':ROLE,**params})).status_code==400
   assert (await client.get(history,params=[('character_id',ROLE),('character_id',ROLE)])).status_code==400
   assert (await client.post(history,json={'character_id':ROLE})).status_code==405
   assert (await client.post('/qq/reflection/tick',json={'source':'forged','character_id':ROLE})).status_code==400
   response=await client.post('/qq/reflection',json={'character_id':ROLE,'operation':'configure','revision':1,'enabled':False,'daily_limit':2,'interval_minutes':60})
   assert response.status_code==200 and not response.json()['enabled'] and auth[-1]['administration']
   assert not q.await_count
 asyncio.run(check())
