import asyncio
from contextlib import closing
from datetime import datetime,timedelta
import json
import time
from unittest.mock import AsyncMock
import httpx
import pytest
from server.qq_peer_proactive import QQPeerProactive,DEFAULTS,TZ,in_window
from test_qq_channel import fixture,console_fixture,message,BOT,PEER

ROLE='lou-codevein2';SCOPE=(BOT,PEER,ROLE)


def prefer_first_share(raw,schema):
 if 'share_choice' not in (schema or {}).get('properties',{}):
  return raw
 payload=json.loads(raw)
 if isinstance(payload,dict) and 'respond' in payload:
  payload.setdefault('share_choice',1 if payload['respond'] else None)
 return json.dumps(payload,ensure_ascii=False)


def seed(private,mid='90',*,hours=4,extra=None):
 value={**message(mid,'最近在准备考试，想慢慢复习。'),'reply_to':'',**(extra or {})}
 row,_=private.store.claim(value,ROLE);private.store.generated(row['id'],'ゆっくりでいいよ。','慢慢来就好。')
 private.store.delivery(row['id'],'sending');private.store.delivery(row['id'],'sent',str(int(mid)+1000))
 with closing(private.store.connect()) as db,db:db.execute('UPDATE qq_turns SET created_at=? WHERE id=?',(private.clock()-hours*3600,row['id']))
 return row


def ready(tmp_path):
 p,store,q,ref,role,cfg=fixture(tmp_path)
 moment=datetime.now(TZ).replace(hour=16,minute=0,second=0,microsecond=0).timestamp();p.clock=lambda:moment
 row=seed(p)
 q.return_value=json.dumps({'respond':True,'action':None,'say':'勉強はどう？無理しないでね。','translation':'最近复习还顺利吗？别太勉强自己。'},ensure_ascii=False)
 q.side_effect=lambda *args,**kwargs:prefer_first_share(q.return_value,kwargs.get('response_schema'))
 return p,store,q,role,cfg,row


def enable(private,**change):
 private.peer_proactive.configure(SCOPE,private.peer_proactive.settings(SCOPE)['revision'],**(DEFAULTS|{'enabled':True}|change))


def run(private,cfg,**kwargs):return asyncio.run(private.peer_proactive.tick(BOT,cfg,**kwargs))


def test_default_off_tick_does_not_create_attempt_or_request(tmp_path):
 p,_,q,_,cfg,_=ready(tmp_path)
 assert p.peer_proactive.view(SCOPE,cfg)['reason']=='disabled'
 assert run(p,cfg)['state']=='idle';q.assert_not_awaited()
 assert p.peer_proactive.view(SCOPE,cfg)['entries']==[]


def test_idle_contact_does_not_repeat_the_delivered_chat_reply(tmp_path):
 p,_,q,_,cfg,_=ready(tmp_path);enable(p)
 q.return_value=json.dumps({'respond':True,'action':None,'say':'慢慢来就好。','translation':'慢慢来就\n 好。'},ensure_ascii=False)
 result=run(p,cfg)
 assert result['state']=='cancelled' and result['reply']==''
 assert not p.peer_proactive.delivery(result['id'],'sending',cfg)
 assert run(p,cfg)['state']=='idle' and q.await_count==1


def test_idle_contact_does_not_repeat_a_previous_proactive_message(tmp_path):
 p,_,q,_,cfg,_=ready(tmp_path);enable(p,daily_limit=2)
 first=run(p,cfg)
 assert first['state']=='generated'
 assert p.peer_proactive.delivery(first['id'],'sending',cfg)
 assert p.peer_proactive.delivery(first['id'],'sent',cfg,'2000')
 seed(p,'91')
 result=run(p,cfg)
 assert result['state']=='cancelled' and result['reply']==''
 assert not p.peer_proactive.delivery(result['id'],'sending',cfg)
 assert q.await_count==2


def test_one_generation_per_new_exchange_and_sent_only_quote_and_resume(tmp_path):
 p,store,q,_,cfg,anchor=ready(tmp_path);enable(p)
 result=run(p,cfg);assert result['state']=='generated' and q.await_count==1
 messages=q.call_args.args[0]
 assert '最近在准备考试' in messages[0]['content'] and '最近在准备考试' not in messages[-1]['content']
 assert 'No new QQ message arrived' in messages[0]['content']
 view=p.peer_proactive.view(SCOPE,cfg);assert view['used_today']==1 and view['reason']=='pending'
 turn={'bot_id':BOT,'user_id':PEER,'character_id':ROLE,'reply_to':'2000'}
 assert store.quote(turn) is None
 assert p.peer_proactive.delivery(result['id'],'sending',cfg)
 assert not p.peer_proactive.delivery(result['id'],'sending',cfg)
 assert p.peer_proactive.delivery(result['id'],'sent',cfg,'2000')
 assert not p.peer_proactive.delivery(result['id'],'sent',cfg,'2000')
 assert store.quote(turn)=={'speaker':'assistant','text':result['reply']}
 assert store.quote({**turn,'user_id':'222222222'}) is None
 assert store.quote({**turn,'character_id':'kurisu'}) is None
 rows=store.context(turn,6);history=p.peer_proactive.context_messages(turn,rows)
 assert history[-1]['role']=='assistant' and '勉強はどう' in history[-1]['content']
 assert len(history)==3 and p.peer_proactive.context_messages(turn,[])==[]
 assert run(p,cfg)['state']=='idle' and q.await_count==1
 assert p.peer_proactive.view(SCOPE,cfg)['reason']=='waiting_new_message'


@pytest.mark.parametrize('outcome', ['answer', 'decline', 'unrelated', 'not_delivered', 'false_question', 'lost_receipt',
                                     'return_after_decline', 'correct_answer'])
def test_her_own_question_accepts_only_the_right_reply_and_remembers_it(tmp_path, outcome):
 p,store,q,_,cfg,_=ready(tmp_path)
 p.episodes.change(('private',*SCOPE),0,'configure',enabled=True,automatic=False,capture=True)
 enable(p,daily_limit=2)
 question='你试过先做一套题再回头看错在哪吗？'
 shown='想到你那天在复习，我有点好奇。'+question
 q.return_value=json.dumps({'respond':True,'action':None,'say':shown,'translation':shown,
                            'own_question':'你今天考了多少分？' if outcome=='false_question' else question},ensure_ascii=False)
 draft=run(p,cfg)
 assert draft['state']=='generated' and draft['reply']==shown
 assert 'own_question' in q.call_args.kwargs['response_schema']['properties']
 if outcome!='not_delivered':
  assert p.peer_proactive.delivery(draft['id'],'sending',cfg)
  assert p.peer_proactive.delivery(draft['id'],'sent',cfg,'2000')

 declining=outcome in ('decline','return_after_decline')
 words='这个先跳过吧。' if declining else '晚饭我吃了面。' if outcome=='unrelated' else '我试过，回头看错题时才发现老是在读题上掉分。'
 response='好，换个话题。' if declining else '原来如此。'
 has_offer=outcome not in ('not_delivered','false_question')

 def answer(messages,*,response_schema,**_options):
  body=dict.fromkeys(response_schema['required'])
  body.update(say=response,translation=response)
  assert ('own_question_reply' in body)==has_offer
  if has_offer:
   assert question in messages[0]['content']
   assert shown in messages[0]['content']
   if outcome!='unrelated':
    body['own_question_reply']={'operation':'decline' if declining else 'answer','quote':words}
  return json.dumps(body,ensure_ascii=False)

 q.side_effect=answer
 reply_to='2000' if declining or outcome=='not_delivered' else ''
 event={**message('91',words),'timestamp':int(p.clock())+1,'reply_to':reply_to}
 result=asyncio.run(p.reply(event,cfg))
 assert result['reply']==response and 'own_question' not in result['reply']
 assert store.delivery(result['id'],'sending')
 assert store.delivery(result['id'],'uncertain' if outcome=='lost_receipt' else 'sent',
                       '' if outcome=='lost_receipt' else '2001')
 with closing(store.connect()) as db:
  saved=db.execute("SELECT operation,quote FROM qq_peer_question_replies WHERE state='saved'").fetchall()
 visible=p.peer_proactive.view(SCOPE,cfg)['question_history']
 if outcome in ('not_delivered','false_question'):
  assert not visible
 else:
  assert visible[0]['question']==question
  assert visible[0]['your_words_when_asking']==shown
  assert visible[0].get('their_words')==(words if saved else None)
 if outcome not in ('answer','decline','return_after_decline','correct_answer'):
  assert not saved
  return
 assert len(saved)==1 and saved[0]['quote']==words and saved[0]['operation']==('decline' if declining else 'answer')

 if outcome in ('return_after_decline','correct_answer'):
  correction=('现在可以说了。做一套题后，我会先看计算步骤。' if declining else
              '刚才说错了，我其实是在计算步骤上扣分，不是读题。')

  def revise(messages,*,response_schema,**_options):
   assert 'previous_response' in messages[0]['content'] and words in messages[0]['content']
   body=dict.fromkeys(response_schema['required'])
   body.update(say='明白了。',translation='明白了。',own_question_reply={'operation':'answer','quote':correction})
   return json.dumps(body,ensure_ascii=False)

  q.side_effect=revise
  if declining:
   store.new_topic(BOT,PEER,ROLE,0)
  event={**message('92',correction),'timestamp':int(p.clock())+2,'reply_to':'2000' if declining else ''}
  revised=asyncio.run(p.reply(event,cfg))
  with closing(store.connect()) as db:
   assert db.execute("SELECT quote FROM qq_peer_question_replies WHERE state='saved'").fetchone()['quote']==words
  assert store.delivery(revised['id'],'sending') and store.delivery(revised['id'],'sent','2002')
  with closing(store.connect()) as db:
   assert db.execute("SELECT quote FROM qq_peer_question_replies WHERE state='superseded'").fetchone()['quote']==words
   assert db.execute("SELECT quote FROM qq_peer_question_replies WHERE state='saved'").fetchone()['quote']==correction
  assert p.peer_proactive.view(SCOPE,cfg)['question_history'][0]['their_words']==correction
  words=correction

 def recall(messages,*,response_schema,**_options):
  assert 'own_question_reply' in response_schema['properties']
  assert 'previous_response' in messages[0]['content']
  assert question in messages[0]['content'] and words in messages[0]['content']
  body=dict.fromkeys(response_schema['required'])
  body.update(say=response,translation=response)
  return json.dumps(body,ensure_ascii=False)

 q.side_effect=recall
 assert asyncio.run(p.reply({**message('94','还记得刚才那个问题吗？'),'timestamp':int(p.clock())+3,
                             'reply_to':'2000'},cfg))['reply']==response
 if outcome=='decline':
  observed=p.clock()
  p.clock=lambda:observed+4*3600
  seed(p,'93')
  repeated='想再问你一件事。'+question

  def try_again(messages,**_options):
   assert 'Questions you already sent' in messages[0]['content'] and '"decline"' in messages[0]['content']
   return json.dumps({'respond':True,'action':None,'say':repeated,'translation':repeated,'own_question':question},
                     ensure_ascii=False)

  q.side_effect=try_again
  second=run(p,cfg)
  assert second['state']=='cancelled' and not p.peer_proactive.delivery(second['id'],'sending',cfg)


@pytest.mark.parametrize('variant', ['exact', 'rewritten', 'duplicate_first'])
def test_she_takes_several_batched_messages_as_one_answer(tmp_path, variant):
 p,store,q,_,cfg,anchor=ready(tmp_path)
 exact=variant!='rewritten'
 cfg['merge_window_seconds']=2
 p.episodes.change(('private',*SCOPE),0,'configure',enabled=True,automatic=False,capture=True)
 enable(p)
 question='你一般是怎么确认自己把这一章学会了？'
 q.return_value=json.dumps({'respond':True,'action':None,'say':question,'translation':question,'own_question':question},
                           ensure_ascii=False)
 draft=run(p,cfg)
 assert p.peer_proactive.delivery(draft['id'],'sending',cfg) and p.peer_proactive.delivery(draft['id'],'sent',cfg,'2000')
 first='我先盖住笔记，自己把推导写一遍。'
 second='再挑一道没见过的题做。'
 combined=first+'\n\n'+second

 def answer(messages,*,response_schema,**_options):
  assert messages[-1]['content']==combined and question in messages[0]['content']
  body=dict.fromkeys(response_schema['required'])
  assert 'own_question_reply' in body
  body.update(say='原来你还会拿一道新题试试。',translation='原来你还会拿一道新题试试。',
              own_question_reply={'operation':'answer','quote':combined if exact else first+second})
  return json.dumps(body,ensure_ascii=False)

 q.side_effect=answer
 values=[{**message('91',first),'timestamp':int(p.clock())+1},{**message('92',second),'timestamp':int(p.clock())+2}]
 if variant=='duplicate_first':
  cfg['merge_window_seconds']=3
  values.insert(0,{**message('90',anchor['text']),'timestamp':int(p.clock())-1})
 reply=asyncio.run(p.reply({'messages':values},cfg))
 assert reply['state']=='generated' and q.await_count==2
 assert store.delivery(reply['id'],'sending') and store.delivery(reply['id'],'sent','2001')
 with closing(store.connect()) as db:
  saved=db.execute("SELECT quote FROM qq_peer_question_replies WHERE state='saved'").fetchone()
 assert (saved['quote'] if saved else None)==(combined if exact else None)


@pytest.mark.parametrize('mode', ['plain', 'quoted', 'uncertain', 'right_bubble', 'wrong_bubble', 'question_missing'])
def test_a_question_she_asks_in_normal_chat_can_have_a_real_followup(tmp_path, mode):
 p,store,q,_,cfg,_=ready(tmp_path)
 p.episodes.change(('private',*SCOPE),0,'configure',enabled=True,automatic=False,capture=True)
 first='你后来是怎么把读招练熟的？'
 second='那你第一次专门练这个动作，用的是哪只怪？'
 split=mode in ('right_bubble','wrong_bubble','question_missing')
 lead='能看见它抬手，确实是进步。'
 shown=lead+'\n'+first if split else first
 offered=mode not in ('uncertain','wrong_bubble','question_missing')

 def say(messages,*,response_schema,**_options):
  assert 'own_question' in response_schema['properties']
  body=dict.fromkeys(response_schema['required'])
  body.update(say=shown,translation=shown,own_question=first)
  return json.dumps(body,ensure_ascii=False)

 q.side_effect=say
 sent=asyncio.run(p.reply({**message('91','最近我能看懂它抬手了。'),'timestamp':int(p.clock())},cfg))
 assert sent['reply']==shown and not p.peer_proactive.settings(SCOPE)['enabled']
 assert store.turn(sent['id'])['created_at']==p.clock()
 with closing(store.connect()) as db:
  assert not db.execute('SELECT 1 FROM qq_peer_question_archive WHERE id=?',(sent['id'],)).fetchone()
 assert store.delivery(sent['id'],'sending')
 actual_lead='这次能看见它抬手，是进步。'
 receipts={'message_ids':['2090'],'message_parts':[actual_lead,'回头再聊。' if mode=='question_missing' else first]} if split else {}
 assert store.delivery(sent['id'],'uncertain' if mode=='uncertain' else 'sent',
                       '' if mode=='uncertain' else '2000',now=p.clock(),**receipts)
 their_words='我专门盯着肩膀有没有沉下去，练了几次就会了。'

 def answer(messages,*,response_schema,**_options):
  body=dict.fromkeys(response_schema['required'])
  assert ('own_question_reply' in body)==offered
  body.update(say='原来你是盯着肩膀练的。',translation='原来你是盯着肩膀练的。')
  if offered:
   assert first in messages[0]['content']
   if split:
    assert actual_lead in messages[0]['content']
   body.update(say=second,translation=second,own_question=second,
               own_question_reply={'operation':'answer','quote':their_words})
  return json.dumps(body,ensure_ascii=False)

 q.side_effect=answer
 quote={'quoted':'2000','wrong_bubble':'2000','right_bubble':'2090','question_missing':'2090'}.get(mode,'')
 reply=asyncio.run(p.reply({**message('92',their_words),'timestamp':int(p.clock())+1,'reply_to':quote},cfg))
 assert store.delivery(reply['id'],'sending') and store.delivery(reply['id'],'sent','2001',now=p.clock()+1)
 if not offered:
  with closing(store.connect()) as db:
   assert not db.execute('SELECT 1 FROM qq_peer_question_replies WHERE run_id=?',(sent['id'],)).fetchone()
  return
 with closing(store.connect()) as db:
  assert db.execute("SELECT quote FROM qq_peer_question_replies WHERE run_id=? AND state='saved'",(sent['id'],)).fetchone()['quote']==their_words
  assert db.execute('SELECT question FROM qq_peer_question_archive WHERE id=?',(reply['id'],)).fetchone()['question']==second

 def continue_chat(messages,*,response_schema,**_options):
  field=response_schema['properties']['own_question_reply']['anyOf'][1]
  assert field['properties']['question_choice']['enum']==[1,2]
  prompt=messages[0]['content']
  assert '"choice": 1, "question": "'+second+'"' in prompt
  body=dict.fromkeys(response_schema['required'])
  body.update(say='懂了。',translation='懂了。',
              own_question_reply={'operation':'answer','quote':'先练了狼。','question_choice':1})
  return json.dumps(body,ensure_ascii=False)

 q.side_effect=continue_chat
 last=asyncio.run(p.reply({**message('93','先练了狼。'),'timestamp':int(p.clock())+2},cfg))
 assert store.delivery(last['id'],'sending') and store.delivery(last['id'],'sent','2002',now=p.clock()+2)
 with closing(store.connect()) as db:
  assert db.execute("SELECT quote FROM qq_peer_question_replies WHERE run_id=? AND state='saved'",(reply['id'],)).fetchone()['quote']=='先练了狼。'


@pytest.mark.parametrize('quoted,change', [(False,'keep'),(False,'exclude'),(True,'keep'),(True,'exclude'),(True,'new_topic'),(True,'decline')])
def test_idle_contact_can_build_a_new_thought_on_their_answer(tmp_path, quoted, change):
 p,store,q,_,cfg,_=ready(tmp_path)
 scope=('private',*SCOPE)
 p.episodes.change(scope,0,'configure',enabled=True,automatic=False,capture=True)
 enable(p,idle_minutes=30)
 question='你第一次看清它出刀，是先看手还是先看脚？'
 words='这题我先跳过吧。' if change=='decline' else '我猜是先看前脚落地，不过我只打过两次。'
 operation='decline' if change=='decline' else 'tentative'

 def discuss(_messages,*,response_schema,**_options):
  body=dict.fromkeys(response_schema['required'])
  if 'own_question_reply' not in body:
   body.update(say=question,translation=question,own_question=question)
  else:
   ack='好，先聊别的。' if change=='decline' else '原来你先注意到了脚。'
   body.update(say=ack,translation=ack,own_question_reply={'operation':operation,'quote':words})
  return json.dumps(body,ensure_ascii=False)

 q.side_effect=discuss
 asked=asyncio.run(p.reply({**message('91','我比之前会躲这一招了。'),'timestamp':int(p.clock())},cfg))
 assert store.delivery(asked['id'],'sending') and store.delivery(asked['id'],'sent','2000',now=p.clock())
 if change=='new_topic':
  store.new_topic(BOT,PEER,ROLE,0)
 event={**message('92',words),'timestamp':int(p.clock())+1,'reply_to':'2000' if quoted else ''}
 answered=asyncio.run(p.reply(event,cfg))
 assert store.delivery(answered['id'],'sending') and store.delivery(answered['id'],'sent','2001',now=p.clock()+1)
 with closing(store.connect()) as db,db:
  db.execute('UPDATE qq_turns SET created_at=? WHERE id=?',(p.clock()-31*60,answered['id']))
  assert db.execute("SELECT operation FROM qq_peer_question_replies WHERE turn_id=? AND state='saved'",(answered['id'],)).fetchone()['operation']==operation

 thought='你说的落脚让我多想了一下。盯着刀尖可能已经晚了，下回我想先留意它怎么迈步。'

 def revisit(messages,**_options):
  prompt=messages[0]['content'].split('[An answer this friend actually gave to your own question]',1)[1]
  assert question in prompt and words in prompt and '"outcome": "tentative"' in prompt
  return json.dumps({'respond':True,'action':None,'say':thought,'translation':thought,'own_question':None},ensure_ascii=False)

 q.side_effect=revisit
 draft=run(p,cfg)
 if change in ('new_topic','decline'):
  assert draft['state']=='idle' and q.await_count==2
  return
 assert draft['state']=='generated' and draft['reply']==thought
 if change=='exclude':
  p.episodes.change(scope,1,'exclude',id=asked['id'],excluded=True)
 assert p.peer_proactive.delivery(draft['id'],'sending',cfg) is (change=='keep')


@pytest.mark.parametrize('changed', [False, True])
def test_proactive_opportunity_uses_confirmed_question_style_and_rechecks_it_on_delivery(tmp_path, changed):
 p,store,q,_,cfg,_=ready(tmp_path)
 p.interaction.configure(('private',*SCOPE),0,True)
 user_words='以后我吐槽复习时，先听我讲就好，别连着问。'
 preference='吐槽复习时先听，不连续追问。'

 def feedback(messages,*,response_schema,**_options):
  body=dict.fromkeys(response_schema['required'])
  body.update(say='好，我听着。',translation='好，我听着。',
              interaction_preference={'slot':'questions','text':preference,'quote':user_words})
  return json.dumps(body,ensure_ascii=False)

 q.side_effect=feedback
 note=asyncio.run(p.reply({**message('91',user_words),'timestamp':int(p.clock())},cfg))
 assert store.delivery(note['id'],'sending') and store.delivery(note['id'],'sent','2001')
 with closing(store.connect()) as db,db:
  db.execute('UPDATE qq_turns SET created_at=? WHERE id=?',(p.clock()-4*3600,note['id']))
 enable(p)

 def listen(messages,**_options):
  assert "confirmed preference about follow-up questions" in messages[0]['content']
  assert preference in messages[0]['content']
  words='那段复习听着确实挺累的，今天歇一会也好。'
  return json.dumps({'respond':True,'action':None,'say':words,'translation':words},ensure_ascii=False)

 q.side_effect=listen
 draft=run(p,cfg)
 assert draft['state']=='generated' and preference not in draft['reply']
 if changed:
  p.interaction.configure(('private',*SCOPE),1,False)
 assert p.peer_proactive.delivery(draft['id'],'sending',cfg) is (not changed)


@pytest.mark.parametrize('outcome', ['named_subject', 'ambiguous', 'invented_choice', 'new_topic', 'tentative_then_confirmed',
                                     'returns_after_skip', 'skips_again', 'recalls_answer', 'ambiguous_after_answer',
                                     'new_topic_after_answer', 'excluded_answer'])
def test_a_question_can_be_picked_back_up_after_an_unrelated_exchange(tmp_path, outcome):
 p,store,q,_,cfg,_=ready(tmp_path)
 p.episodes.change(('private',*SCOPE),0,'configure',enabled=True,automatic=False,capture=True)
 first='那个配乐里，你最喜欢哪一段？'
 second='你第一次练那个动作，用的是哪只怪？'

 def chat(mid, user, reply, *, question=None, answer=None):
  def generate(messages,*,response_schema,**_options):
   body=dict.fromkeys(response_schema['required'])
   body.update(say=reply,translation=reply,own_question=question)
   if answer:
    body['own_question_reply']=answer
   return json.dumps(body,ensure_ascii=False)
  q.side_effect=generate
  result=asyncio.run(p.reply({**message(str(mid),user),'timestamp':int(p.clock())+mid-91},cfg))
  assert store.delivery(result['id'],'sending') and store.delivery(result['id'],'sent',str(mid+2000),now=p.clock()+mid-91)
  return result['id']

 why_asked='你上次还哼过开头，我当时就记住了。'
 first_id=chat(91,'我昨天重听了一遍配乐。',why_asked+first,question=first)
 guess='好像是前面那段，但我现在记不清。'
 skipped=outcome in ('returns_after_skip','skips_again')
 skipping_words='配乐这题我先跳过吧。'
 previous='我喜欢开头那段鼓声。'
 answered=outcome in ('recalls_answer','ambiguous_after_answer','new_topic_after_answer','excluded_answer')
 if answered:
  answered_id=chat(92,previous,'鼓点确实很抓耳。',answer={'operation':'answer','quote':previous})
 if outcome=='tentative_then_confirmed':
  chat(92,guess,'等你再听听。',answer={'operation':'tentative','quote':guess})
  with closing(store.connect()) as db:
   row=db.execute("SELECT operation,quote FROM qq_peer_question_replies WHERE run_id=? AND state='saved'",(first_id,)).fetchone()
   assert row['operation']=='tentative' and row['quote']==guess
 if skipped:
  chat(92,skipping_words,'好，先聊别的。',answer={'operation':'decline','quote':skipping_words})
 second_id=chat(93,'我还练会一个动作。',second,question=second)
 chat(94,'我先去倒水。','行，慢慢来。')
 if outcome in ('new_topic','new_topic_after_answer'):
  store.new_topic(BOT,PEER,ROLE,0)
 if outcome=='excluded_answer':
  scope=('private',*SCOPE)
  p.episodes.change(scope,p.episodes.settings(scope)['revision'],'exclude',id=answered_id,excluded=True)
 words='你之前问那个配乐，我最喜欢开头的鼓声。' if outcome!='ambiguous' else '就是开头那个。'
 if outcome=='skips_again':
  words='配乐还是改天说吧。'
 if outcome=='recalls_answer':
  words='我之前说最喜欢哪段来着？'
 if outcome=='ambiguous_after_answer':
  words='好像还是那个。'

 def pick(messages,*,response_schema,**_options):
  fields=response_schema['properties']
  body=dict.fromkeys(response_schema['required'])
  body.update(say='开头那段我也印象很深。',translation='开头那段我也印象很深。')
  if outcome in ('new_topic','new_topic_after_answer'):
   assert 'own_question_reply' not in fields
  elif outcome=='excluded_answer':
   prompt=messages[0]['content']
   assert '"previous_response":' not in prompt
   assert '"choice": 1, "question": "'+second+'"' in prompt
   assert fields['own_question_reply']['anyOf'][1]['properties']['question_choice']['enum']==[1]
  else:
   prompt=messages[0]['content']
   assert first in prompt and second in prompt and 'return to one of your earlier questions' in prompt
   assert why_asked+first in prompt
   if outcome=='tentative_then_confirmed':
    assert 'tentative_words' in prompt and guess in prompt
   if skipped:
    assert '"previously_skipped": true' in prompt
   if answered:
    assert '"previous_response":' in prompt and previous in prompt
   assert fields['own_question_reply']['anyOf'][1]['properties']['question_choice']['enum']==[1,2]
   if outcome!='ambiguous' and not answered:
    body['own_question_reply']={'operation':'decline' if outcome=='skips_again' else 'answer',
                               'quote':words,'question_choice':99 if outcome=='invented_choice' else 2}
  return json.dumps(body,ensure_ascii=False)

 q.side_effect=pick
 responded=asyncio.run(p.reply({**message('95',words),'timestamp':int(p.clock())+4},cfg))
 assert store.delivery(responded['id'],'sending') and store.delivery(responded['id'],'sent','2095',now=p.clock()+4)
 with closing(store.connect()) as db:
  saved={row['run_id']:row['quote'] for row in db.execute("SELECT run_id,quote FROM qq_peer_question_replies WHERE state='saved'")}
 expected={first_id:words} if outcome in ('named_subject','tentative_then_confirmed','returns_after_skip') else {}
 if outcome=='skips_again':
  expected={first_id:skipping_words}
 if answered:
  expected={first_id:previous}
 assert saved==expected and second_id not in saved


@pytest.mark.parametrize('state',['silent','failed','uncertain'])
def test_silent_failed_uncertain_count_and_do_not_repeat_without_new_input(tmp_path,state):
 p,_,q,_,cfg,_=ready(tmp_path);enable(p)
 if state=='silent':q.return_value=json.dumps({'respond':False,'action':None,'say':'','translation':''})
 elif state=='failed':q.side_effect=RuntimeError('synthetic model failure')
 result=run(p,cfg)
 if state=='uncertain':
  assert p.peer_proactive.delivery(result['id'],'sending',cfg);assert p.peer_proactive.delivery(result['id'],'uncertain',cfg)
 assert p.peer_proactive.view(SCOPE,cfg)['used_today']==1
 assert run(p,cfg)['state']=='idle' and q.await_count==1


@pytest.mark.parametrize('restore_answer', [True, False])
def test_backup_recalls_a_delivered_question_without_restoring_a_send(tmp_path, restore_answer):
 from server.qq_backup_center import QQBackupCenter

 p,store,q,_,cfg,_=ready(tmp_path)
 p.episodes.change(('private',*SCOPE),0,'configure',enabled=True,automatic=False,capture=True)
 enable(p)
 question='你一般是先写一遍，还是直接开始做题？'
 q.return_value=json.dumps({'respond':True,'action':None,'say':question,'translation':question,'own_question':question},
                           ensure_ascii=False)
 draft=run(p,cfg)
 assert p.peer_proactive.delivery(draft['id'],'sending',cfg)
 assert p.peer_proactive.delivery(draft['id'],'sent',cfg,'2000')
 initial='我原来会把内容先写一遍。'

 def answer(messages,*,response_schema,**_options):
  assert question in messages[0]['content']
  body=dict.fromkeys(response_schema['required'])
  body.update(say='懂了。',translation='懂了。',own_question_reply={'operation':'answer','quote':initial})
  return json.dumps(body,ensure_ascii=False)

 q.side_effect=answer
 first=asyncio.run(p.reply({**message('91',initial),'timestamp':int(p.clock())+1,'reply_to':'2000'},cfg))
 assert store.delivery(first['id'],'sending')
 assert store.delivery(first['id'],'sent' if restore_answer else 'uncertain','2001' if restore_answer else '')
 config_path=tmp_path/'question-config.json'
 config_path.write_text(json.dumps(cfg),encoding='utf-8')
 cards=tmp_path/'question-cards';cards.mkdir()
 backup=QQBackupCenter(p,config_path,cards=cards,shared_memory=tmp_path/'question-memory.sqlite3')
 snapshot=backup.create('f'*32)
 with closing(store.connect()) as db,db:
  db.execute('DELETE FROM qq_peer_question_replies WHERE run_id=?',(draft['id'],))
  db.execute('DELETE FROM qq_peer_proactive_runs WHERE id=?',(draft['id'],))
 plan=backup.preview(snapshot['id'],['history','memory'])
 assert backup.restore(plan['plan_token'])['state']=='completed'
 with closing(store.connect()) as db:
  assert not db.execute('SELECT 1 FROM qq_peer_proactive_runs WHERE id=?',(draft['id'],)).fetchone()
  archive=db.execute('SELECT * FROM qq_peer_question_archive WHERE id=?',(draft['id'],)).fetchone()
  assert archive and archive['receipt']=='2000' and archive['question']==question
  saved=db.execute("SELECT quote FROM qq_peer_question_replies WHERE run_id=? AND state='saved'",(draft['id'],)).fetchone()
  assert (saved['quote'] if saved else None)==(initial if restore_answer else None)
 assert store.quote({'bot_id':BOT,'user_id':PEER,'character_id':ROLE,'reply_to':'2000'})=={'speaker':'assistant','text':question}

 update='我现在会先做一遍题，再去记卡住的地方。'

 def later(messages,*,response_schema,**_options):
  assert question in messages[0]['content']
  assert ('previous_response' in messages[0]['content'])==restore_answer
  body=dict.fromkeys(response_schema['required'])
  body.update(say='记下你的新做法了。',translation='记下你的新做法了。',own_question_reply={'operation':'answer','quote':update})
  return json.dumps(body,ensure_ascii=False)

 q.side_effect=later
 latest=asyncio.run(p.reply({**message('92',update),'timestamp':int(p.clock())+2,'reply_to':'2000'},cfg))
 assert store.delivery(latest['id'],'sending') and store.delivery(latest['id'],'sent','2002')
 assert not backup.preview(snapshot['id'],['history','memory'])['has_changes']
 with closing(store.connect()) as db:
  assert db.execute("SELECT quote FROM qq_peer_question_replies WHERE run_id=? AND state='saved'",(draft['id'],)).fetchone()['quote']==update
 if not restore_answer:
  return

 final='现在我会把卡住的地方写下来，再对照错题。'

 def finish(messages,*,response_schema,**_options):
  assert update in messages[0]['content']
  body=dict.fromkeys(response_schema['required'])
  body.update(say='这个办法我懂了。',translation='这个办法我懂了。',own_question_reply={'operation':'answer','quote':final})
  return json.dumps(body,ensure_ascii=False)

 q.side_effect=finish
 revised=asyncio.run(p.reply({**message('93',final),'timestamp':int(p.clock())+3,'reply_to':'2000'},cfg))
 assert store.delivery(revised['id'],'sending') and store.delivery(revised['id'],'sent','2003')
 newer=backup.create('e'*32)
 with closing(store.connect()) as db,db:
  db.execute('DELETE FROM qq_peer_question_replies WHERE turn_id IN (?,?)',(latest['id'],revised['id']))
  db.execute("UPDATE qq_peer_question_replies SET state='saved' WHERE turn_id=?",(first['id'],))
 plan=backup.preview(newer['id'],['history','memory'])
 assert next(row for entry in plan['entries'] for row in entry.get('tables',[])
             if row['table']=='qq_peer_question_replies')['new']==2
 assert backup.restore(plan['plan_token'])['state']=='completed'
 assert not backup.preview(newer['id'],['history','memory'])['has_changes']
 assert not backup.preview(snapshot['id'],['history','memory'])['has_changes']
 with closing(store.connect()) as db:
  rows={item['turn_id']:(item['state'],item['quote']) for item in db.execute(
      'SELECT turn_id,state,quote FROM qq_peer_question_replies WHERE run_id=?',(draft['id'],))}
 assert rows=={first['id']:('superseded',initial),latest['id']:('superseded',update),revised['id']:('saved',final)}

 with closing(store.connect()) as db,db:
  db.execute('DELETE FROM qq_peer_question_replies WHERE turn_id IN (?,?)',(latest['id'],revised['id']))
  db.execute("UPDATE qq_peer_question_replies SET state='saved' WHERE turn_id=?",(first['id'],))
 local_words='我现在先找一道类似的例题，再去做题。'

 def answer_here(messages,*,response_schema,**_options):
  assert initial in messages[0]['content']
  body=dict.fromkeys(response_schema['required'])
  body.update(say='那先从例题开始。',translation='那先从例题开始。',own_question_reply={'operation':'answer','quote':local_words})
  return json.dumps(body,ensure_ascii=False)

 q.side_effect=answer_here
 local=asyncio.run(p.reply({**message('94',local_words),'timestamp':int(p.clock())+4,'reply_to':'2000'},cfg))
 assert store.delivery(local['id'],'sending') and store.delivery(local['id'],'sent','2004')
 assert not backup.preview(newer['id'],['history','memory'])['has_changes']
 assert p.peer_proactive.view(SCOPE,cfg)['question_history'][0]['their_words']==local_words


@pytest.mark.parametrize('change,reason',[
 ({'enabled':False},'paused'),({'allowed_users':[]},'paused'),
 ({'quiet_enabled':True,'quiet_start':'15:00','quiet_end':'17:00'},'paused'),
])
def test_global_pause_allowlist_and_quiet_block_before_generation(tmp_path,change,reason):
 p,_,q,_,cfg,_=ready(tmp_path);enable(p);cfg.update(change)
 assert p.peer_proactive.view(SCOPE,cfg)['reason']==reason
 assert run(p,cfg)['state'] in ('idle','paused');q.assert_not_awaited()


def test_friend_pause_contact_window_idle_and_old_source_block(tmp_path):
 p,store,q,_,cfg,anchor=ready(tmp_path);enable(p)
 store.set_peer_control(BOT,PEER,True,0);assert run(p,cfg)['state']=='idle'
 store.set_peer_control(BOT,PEER,False,1)
 enable(p,start='18:00',end='20:00');assert p.peer_proactive.view(SCOPE,cfg)['reason']=='outside_window'
 enable(p,idle_minutes=300);assert p.peer_proactive.view(SCOPE,cfg)['reason']=='waiting_idle'
 with closing(store.connect()) as db,db:db.execute('UPDATE qq_turns SET created_at=? WHERE id=?',(p.clock()-8*86400,anchor['id']))
 assert p.peer_proactive.view(SCOPE,cfg)['reason']=='no_recent_conversation';q.assert_not_awaited()


@pytest.mark.parametrize('column,value',[('restored_at',1),('reply_to','900'),('image_key','image'),('record_key','voice'),('video_key','video'),('search_state','ready'),('turn_kind','command'),('state','failed')])
def test_restored_attachments_commands_and_unanswered_latest_message_are_not_sources(tmp_path,column,value):
 p,store,q,_,cfg,anchor=ready(tmp_path);enable(p)
 with closing(store.connect()) as db,db:db.execute('UPDATE qq_turns SET '+column+'=? WHERE id=?',(value,anchor['id']))
 assert run(p,cfg)['state']=='idle';q.assert_not_awaited()


def test_new_topic_and_role_change_prevent_old_source_and_history(tmp_path):
 p,store,q,role,cfg,anchor=ready(tmp_path);enable(p)
 store.new_topic(BOT,PEER,ROLE,0);assert run(p,cfg)['state']=='idle'
 assert store.context({'bot_id':BOT,'user_id':PEER,'character_id':ROLE},6)==[]
 role['character_id']='kurisu';assert p.peer_proactive.view(SCOPE,cfg)['reason']=='role_changed';q.assert_not_awaited()


@pytest.mark.parametrize('change',['settings','peer','role','new_message','topic','desktop'])
def test_changes_during_generation_cancel_stale_outgoing_message(tmp_path,change):
 p,store,q,role,cfg,anchor=ready(tmp_path);enable(p)
 async def generating(*args,**kwargs):
  if change=='settings':enable(p,enabled=False)
  elif change=='peer':store.set_peer_control(BOT,PEER,True,0)
  elif change=='role':role['character_id']='kurisu'
  elif change=='new_message':seed(p,'91',hours=0)
  elif change=='topic':store.new_topic(BOT,PEER,ROLE,0)
  return json.dumps({'respond':True,'action':None,'say':'どう？','translation':'最近怎么样？'})
 q.side_effect=generating;calls=0
 async def idle():
  nonlocal calls;calls+=1;return not(change=='desktop' and calls>1)
 result=run(p,cfg,idle_check=idle)
 assert result['state']=='cancelled' and not result['reply'] and q.await_count==1
 assert not p.peer_proactive.delivery(result['id'],'sending',cfg)


def test_delivery_claim_rechecks_changes_and_sent_receipt_still_acknowledges_after_pause(tmp_path):
 p,_,q,_,cfg,_=ready(tmp_path);enable(p)
 first=run(p,cfg);cfg['enabled']=False;assert not p.peer_proactive.delivery(first['id'],'sending',cfg)
 cfg['enabled']=True;seed(p,'91',hours=4);enable(p,daily_limit=2)
 second=run(p,cfg);assert p.peer_proactive.delivery(second['id'],'sending',cfg)
 cfg['enabled']=False;assert p.peer_proactive.delivery(second['id'],'sent',cfg,'2001')
 assert p.peer_proactive.view(SCOPE,cfg)['entries'][0]['state']=='sent'


@pytest.mark.parametrize('sender',[PEER,'222222222'])
def test_fresh_chat_cancels_an_active_proactive_draft(tmp_path,sender):
 p,store,query,_,config,_=ready(tmp_path);enable(p)
 config['allowed_users']=list({PEER,sender})

 async def exchange():
  started, stopped = asyncio.Event(), asyncio.Event()

  async def model(_messages, *, response_schema, **_):
   if 'respond' in response_schema['properties']:
    started.set()
    try:await asyncio.Future()
    except asyncio.CancelledError:
     stopped.set()
     raise
   return json.dumps({'action':None,'say':'回来啦。','translation':'回来啦。'})

  query.side_effect=model
  background=asyncio.create_task(p.peer_proactive.tick(BOT,config))
  try:
   await asyncio.wait_for(started.wait(),5)
   incoming={**message('91','我回来了'),'timestamp':int(p.clock()),'user_id':sender}
   reply=await asyncio.wait_for(p.reply(incoming,config),5)
   assert reply['reply']=='回来啦。'
   await asyncio.wait_for(stopped.wait(),5)
   draft=await asyncio.wait_for(background,5)
   assert draft['state']=='cancelled' and not draft['reply']
   assert not p.peer_proactive.delivery(draft['id'],'sending',config)
   with closing(store.connect()) as db:
    assert tuple(db.execute('SELECT state,reply FROM qq_peer_proactive_runs WHERE id=?',(draft['id'],)).fetchone())==('cancelled','')
  finally:
   if not background.done():
    background.cancel()
    await asyncio.gather(background,return_exceptions=True)

 asyncio.run(exchange())


def test_unattempted_proactive_claim_is_released_without_a_delivery_receipt(tmp_path):
 p,_,_,_,config,_=ready(tmp_path);enable(p)
 draft=run(p,config)
 service=p.peer_proactive
 assert draft['state']=='generated' and not service.delivery(draft['id'],'not_attempted',config)
 assert service.delivery(draft['id'],'sending',config)
 with pytest.raises(ValueError):
  service.delivery(draft['id'],'not_attempted',config,'2001')
 assert service.delivery(draft['id'],'not_attempted',config)
 assert not service.delivery(draft['id'],'sent',config,'2001')
 entry=service.view(SCOPE,config)['entries'][0]
 assert entry['state']=='cancelled' and not entry['receipt']


def test_budget_persists_across_new_message_restart_and_disable_reenable(tmp_path):
 p,_,q,_,cfg,_=ready(tmp_path);enable(p)
 result=run(p,cfg);assert p.peer_proactive.delivery(result['id'],'sending',cfg);assert p.peer_proactive.delivery(result['id'],'sent',cfg,'2000')
 seed(p,'91',hours=4);assert p.peer_proactive.view(SCOPE,cfg)['reason']=='daily_budget'
 enable(p,enabled=False);enable(p);p.peer_proactive=QQPeerProactive(p)
 assert run(p,cfg)['state']=='idle' and q.await_count==1


def test_restart_marks_interrupted_attempt_uncertain_without_replaying(tmp_path):
 p,_,q,_,cfg,_=ready(tmp_path);enable(p);run(p,cfg)
 p.peer_proactive=QQPeerProactive(p)
 assert p.peer_proactive.view(SCOPE,cfg)['entries'][0]['state']=='uncertain'
 assert run(p,cfg)['state']=='idle' and q.await_count==1


def test_two_friends_have_separate_scoped_history_and_role_permissions(tmp_path):
 p,_,q,_,cfg,_=ready(tmp_path);other='222222222';seed(p,'91',hours=5,extra={'user_id':other,'text':'只属于另一好友的内容'})
 enable(p);cfg['allowed_users'].append(other)
 result=run(p,cfg);assert result['user_id']==PEER and '只属于另一好友' not in str(q.call_args.args[0])
 assert p.peer_proactive.settings((BOT,other,ROLE))['enabled'] is False
 assert p.peer_proactive.settings((BOT,PEER,'kurisu'))['enabled'] is False


def test_preflight_busy_and_invalid_model_structure_have_no_fallback_request(tmp_path):
 p,_,q,_,cfg,_=ready(tmp_path);enable(p)
 assert run(p,cfg,idle_check=AsyncMock(return_value=False))['state']=='paused';q.assert_not_awaited()
 q.return_value=json.dumps({'respond':True,'action':'read_file','say':'x','translation':'x'})
 assert run(p,cfg)['state']=='failed' and q.await_count==1


def test_overnight_contact_window_and_beijing_daily_reset(tmp_path):
 assert in_window(datetime(2026,10,27,23,tzinfo=TZ).timestamp(),'22:00','02:00')
 assert in_window(datetime(2026,10,28,1,tzinfo=TZ).timestamp(),'22:00','02:00')
 assert not in_window(datetime(2026,10,28,12,tzinfo=TZ).timestamp(),'22:00','02:00')
 p,_,q,_,cfg,_=ready(tmp_path);enable(p)
 result=run(p,cfg);p.peer_proactive.delivery(result['id'],'sending',cfg);p.peer_proactive.delivery(result['id'],'sent',cfg,'2000')
 old=p.clock();p.clock=lambda:old+86400
 assert p.peer_proactive.view(SCOPE,cfg)['used_today']==0
 assert p.peer_proactive.view(SCOPE,cfg)['reason']=='waiting_new_message'
 assert run(p,cfg)['state']=='idle' and q.await_count==1


def test_regular_reply_context_remembers_sent_proactive_without_faking_new_user(tmp_path):
 p,store,q,_,cfg,_=ready(tmp_path);enable(p);result=run(p,cfg)
 p.peer_proactive.delivery(result['id'],'sending',cfg);p.peer_proactive.delivery(result['id'],'sent',cfg,'2000')
 q.return_value=json.dumps({'action':None,'say':'よかった。','translation':'那就好。'})
 incoming={**message('100','你刚才问我的复习，现在还不错。'),'timestamp':int(p.clock())}
 asyncio.run(p.reply(incoming,cfg));messages=q.call_args.args[0]
 assert any(m['role']=='assistant' and '勉強はどう' in m['content'] for m in messages)
 assert sum('最近在准备考试' in m['content'] for m in messages if m['role']=='user')==1


def test_admin_management_default_off_and_message_only_tick_delivery(tmp_path,monkeypatch):
 app,store,q,role,cfg,file,memory=console_fixture(tmp_path)
 monkeypatch.setattr('server.qq_reading.desktop_idle',AsyncMock(return_value=True))
 async def test():
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',1)),base_url='http://127.0.0.1') as client:
   path=f'/qq/peer-proactive?bot_id={BOT}&user_id={PEER}'
   assert (await client.get(path)).status_code==401
   client.headers['Authorization']='Bearer '+cfg['console_token'];assert (await client.get(path)).json()['enabled'] is False
   assert (await client.post('/qq/peer-proactive/tick',json={'bot_id':BOT})).status_code==401
   assert (await client.get(path+'&force=1')).status_code==400
   # Management is permitted before usable delivered history, but requires an existing conversation.
   row,_=store.claim(message('90'),ROLE);store.generated(row['id'],'old','旧回复');store.delivery(row['id'],'sending');store.delivery(row['id'],'sent','1090')
   body={'bot_id':BOT,'user_id':PEER,'character_id':ROLE,'revision':0,**DEFAULTS}
   assert (await client.post('/qq/peer-proactive',json=body)).status_code==200
   assert (await client.post('/qq/peer-proactive',json=body)).status_code==409
   assert (await client.post('/qq/peer-proactive',json={**body,'character_id':'kurisu'})).status_code==409
   assert (await client.post('/qq/peer-proactive',json={**body,'revision':1,'send_now':True})).status_code==400
   client.headers['Authorization']='Bearer '+cfg['token'];assert (await client.get(path)).status_code==401
   assert (await client.post('/qq/peer-proactive/tick',json={'bot_id':BOT})).json()['state']=='idle'
   assert (await client.post('/qq/peer-proactive/delivery',json={'id':'x','state':'sending'})).status_code==400
   assert (await client.post('/qq/peer-proactive/tick',content='x'*4097)).status_code==413
 asyncio.run(test());q.assert_not_awaited()


def test_console_resumes_only_current_temporary_pause_without_model_call(tmp_path):
 app,store,q,_,cfg,_,_=console_fixture(tmp_path)
 row,_=store.claim(message('90'),ROLE)
 store.generated(row['id'],'在呢。','在呢。')
 assert store.delivery(row['id'],'sending')
 assert store.delivery(row['id'],'sent','1090')
 settings=DEFAULTS|{'enabled':True,'idle_minutes':75,'daily_limit':2,'start':'09:00','share_reading':True}
 scope={'bot_id':BOT,'user_id':PEER,'character_id':ROLE}
 admin={'Authorization':'Bearer '+cfg['console_token']}
 bridge={'Authorization':'Bearer '+cfg['token']}
 route='/qq/peer-proactive'

 async def exercise():
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',1)),
                               base_url='http://127.0.0.1') as client:
   configured=await client.post(route,json={**scope,**settings,'revision':0},headers=admin)
   assert configured.status_code==200 and configured.json()['can_resume_pause'] is False
   text='先别主动找我，两个小时后再说'
   until=(datetime.now(TZ)+timedelta(hours=2)).strftime('%Y-%m-%d %H:%M')
   q.return_value=json.dumps({
      'action':None,'say':'好。','translation':'好。',
      'peer_proactive_request':{'operation':'stop','quote':text,'until':until},
   })
   paused=await client.post('/qq/reply',json=message('101',text),headers=bridge)
   assert paused.status_code==200 and paused.json()['state']=='generated'
   q.assert_awaited_once()
   q.reset_mock()
   view=await client.get(route,params={'bot_id':BOT,'user_id':PEER},headers=admin)
   paused_view=view.json()
   assert view.status_code==200 and paused_view['reason']=='temporarily_paused' and paused_view['can_resume_pause']
   request={**scope,'operation':'resume_pause','revision':paused_view['revision']}
   assert (await client.post(route,json=request,headers=bridge)).status_code==401
   assert (await client.post(route,json={**request,'character_id':'kurisu'},headers=admin)).status_code==409
   assert (await client.post(route,json={**request,'revision':request['revision']-1},headers=admin)).status_code==409
   assert (await client.post(route,json={**request,'enabled':True},headers=admin)).status_code==400
   resumed=await client.post(route,json=request,headers=admin)
   assert resumed.status_code==200
   active=resumed.json()
   assert active['can_resume_pause'] is False and active['reason']!='temporarily_paused' and 'pause_until' not in active
   assert {key:active[key] for key in DEFAULTS}==settings
   assert active['used_today']==paused_view['used_today'] and active['revision']==paused_view['revision']+1
   assert (await client.post(route,json=request,headers=admin)).status_code==409
   disabled=await client.post(route,json={**scope,**settings,'enabled':False,'revision':active['revision']},headers=admin)
   assert disabled.status_code==200 and disabled.json()['can_resume_pause'] is False
   assert (await client.post(route,json={**request,'revision':disabled.json()['revision']},headers=admin)).status_code==409
   q.assert_not_awaited()

 asyncio.run(exercise())


def test_console_sets_and_changes_beijing_pause_without_qq_or_model(tmp_path):
 app,store,q,_,cfg,_,_=console_fixture(tmp_path)
 store.claim(message('90'),ROLE)
 scope={'bot_id':BOT,'user_id':PEER,'character_id':ROLE}
 headers={'Authorization':'Bearer '+cfg['console_token']}
 route='/qq/peer-proactive'
 settings=DEFAULTS|{'enabled':True,'idle_minutes':75,'share_reading':True}
 deadline=(datetime.now(TZ)+timedelta(hours=4)).replace(second=0,microsecond=0)
 body={**scope,'operation':'pause_until','revision':0,'until':deadline.strftime('%Y-%m-%dT%H:%M')}

 async def exercise():
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',1)),
                               base_url='http://127.0.0.1',headers=headers) as client:
   disabled=await client.get(route,params={'bot_id':BOT,'user_id':PEER})
   assert disabled.json()['can_schedule_pause'] is False
   assert (await client.post(route,json=body)).status_code==409
   configured=await client.post(route,json={**scope,**settings,'revision':0})
   assert configured.status_code==200 and configured.json()['can_schedule_pause'] is True
   request={**body,'revision':configured.json()['revision']}
   for invalid in (None,'08:00','2000-01-01T00:00',(deadline+timedelta(days=31)).strftime('%Y-%m-%dT%H:%M')):
    assert (await client.post(route,json={**request,'until':invalid})).status_code==400
   paused=await client.post(route,json=request)
   assert paused.status_code==200
   first=paused.json()
   assert first['can_resume_pause'] and first['reason']=='temporarily_paused' and first['pause_until']==deadline.timestamp()
   assert first['used_today']==0
   new_deadline=deadline+timedelta(hours=2)
   moved=await client.post(route,json={**request,'revision':first['revision'],
                                      'until':new_deadline.strftime('%Y-%m-%dT%H:%M')})
   assert moved.status_code==200 and moved.json()['pause_until']==new_deadline.timestamp()
   assert {key:moved.json()[key] for key in DEFAULTS}==settings
   assert (await client.post(route,json=request)).status_code==409
  q.assert_not_awaited()

 asyncio.run(exercise())


@pytest.mark.parametrize('state',['generated','sending'])
def test_lost_response_expires_without_replay_and_does_not_block_new_exchange(tmp_path,state):
 p,store,q,_,cfg,_=ready(tmp_path);enable(p,daily_limit=2)
 first=run(p,cfg)
 if state=='sending':assert p.peer_proactive.delivery(first['id'],'sending',cfg)
 old=p.clock();p.clock=lambda:old+601
 seed(p,'91',hours=4)
 second=run(p,cfg);assert second['state']=='generated' and second['id']!=first['id'] and q.await_count==2
 with closing(store.connect()) as db:assert db.execute('SELECT state FROM qq_peer_proactive_runs WHERE id=?',(first['id'],)).fetchone()[0]=='uncertain'
 assert not p.peer_proactive.delivery(first['id'],'sending',cfg)


@pytest.mark.parametrize('change',[{'enabled':'yes'},{'idle_minutes':29},{'idle_minutes':1441},{'daily_limit':4},{'start':'9:00'},{'end':'10:00'}])
def test_invalid_contact_preferences_do_not_write_or_call_model(tmp_path,change):
 p,_,q,_,_,_=ready(tmp_path)
 with pytest.raises(ValueError):p.peer_proactive.configure(SCOPE,0,**(DEFAULTS|change))
 assert p.peer_proactive.settings(SCOPE)['revision']==0;q.assert_not_awaited()


def test_stop_command_is_scoped_atomic_and_not_reapplied_on_duplicate(tmp_path):
 p,store,q,_,cfg,_=ready(tmp_path);enable(p)
 p.peer_proactive.configure((BOT,PEER,'kurisu'),0,**(DEFAULTS|{'enabled':True}))
 source={**message('101','/停止主动私聊'),'timestamp':int(p.clock())}
 result=asyncio.run(p.reply(source,cfg));assert result['kind']=='command' and '已关闭' in result['reply']
 assert p.peer_proactive.settings(SCOPE)['enabled'] is False
 assert p.peer_proactive.settings((BOT,PEER,'kurisu'))['enabled'] is True
 revision=p.peer_proactive.settings(SCOPE)['revision']
 assert asyncio.run(p.reply(source,cfg))['duplicate'] and p.peer_proactive.settings(SCOPE)['revision']==revision
 assert cfg['enabled'] is True;q.assert_not_awaited()


def test_quoted_or_parameterized_stop_does_not_change_preference_and_prompt_has_host_facts(tmp_path):
 from server.qq_peer_proactive import requested_peer_proactive
 p,_,q,_,cfg,_=ready(tmp_path);enable(p)
 assert requested_peer_proactive({**message(text='/停止主动私聊'),'reply_to':'1090'}) is None
 source={**message('101','/停止主动私聊 其他好友'),'timestamp':int(p.clock())}
 result=asyncio.run(p.reply(source,cfg));assert result['kind']=='command' and '未修改' in result['reply']
 assert p.peer_proactive.settings(SCOPE)['enabled'] is True;q.assert_not_awaited()
 q.return_value=json.dumps({'action':None,'say':'そう。','translation':'是的。'})
 quoted={**message('102','/停止主动私聊'),'timestamp':int(p.clock()),'reply_to':'1090'}
 result=asyncio.run(p.reply(quoted,cfg));assert result['kind']=='chat' and q.await_count==1
 assert p.peer_proactive.settings(SCOPE)['enabled'] is True
 assert 'Host private proactive facts' in q.call_args.args[0][0]['content'] and '"enabled": true' in q.call_args.args[0][0]['content']


def test_stop_and_confirmation_roll_back_together_on_storage_failure(tmp_path):
 import sqlite3
 p,store,q,_,cfg,_=ready(tmp_path);enable(p)
 with closing(store.connect()) as db,db:db.execute("CREATE TRIGGER reject_stop BEFORE UPDATE OF reply ON qq_turns WHEN NEW.turn_kind='command' BEGIN SELECT RAISE(ABORT,'synthetic disk failure'); END")
 with pytest.raises(sqlite3.IntegrityError):asyncio.run(p.reply({**message('101','/停止主动私聊'),'timestamp':int(p.clock())},cfg))
 assert p.peer_proactive.settings(SCOPE)['enabled'] is True and p.peer_proactive.settings(SCOPE)['revision']==1;q.assert_not_awaited()


def test_natural_stop_cancels_unsent_contact_and_keeps_normal_chat(tmp_path):
 p,store,q,_,cfg,_=ready(tmp_path)
 enable(p,share_reading=True,share_opinion_changes=True)
 other_scope=(BOT,PEER,'kurisu')
 p.peer_proactive.configure(other_scope,0,**(DEFAULTS|{'enabled':True}))
 pending=run(p,cfg)
 assert pending['state']=='generated'
 q.reset_mock()
 text='先别主动给我发消息了'
 q.return_value=json.dumps({'action':None,'say':'还没改设置。','translation':'还没改设置。',
                            'peer_proactive_request':{'operation':'stop','quote':text,'until':None}})
 ts=int(p.clock())
 batch={'messages':[{**message('101','我最近想安静一点。'),'timestamp':ts},
                    {**message('102',text),'timestamp':ts}]}
 result=asyncio.run(p.reply(batch,cfg))
 assert result['kind']=='chat' and result['state']=='generated' and '不主动找你' in result['reply']
 assert store.turn(result['id'])['reply']==result['reply']
 assert q.await_count==1 and 'peer_proactive_request' in q.call_args.kwargs['response_schema']['properties']
 assert p.peer_proactive.settings(SCOPE)==DEFAULTS|{'share_reading':True,'share_opinion_changes':True,'revision':2}
 assert p.peer_proactive.settings(other_scope)['enabled']
 with closing(store.connect()) as db:
  assert db.execute('SELECT state FROM qq_peer_proactive_runs WHERE id=?',(pending['id'],)).fetchone()[0]=='cancelled'
 assert not p.peer_proactive.delivery(pending['id'],'sending',cfg)
 assert asyncio.run(p.reply(batch,cfg))['duplicate']
 q.return_value=json.dumps({'action':None,'say':'在呢。','translation':'在呢。'})
 followup=asyncio.run(p.reply({**message('103','在吗？'),'timestamp':ts},cfg))
 assert followup['state']=='generated' and followup['reply']=='在呢。'
 offered=q.call_args.kwargs['response_schema']['properties']['peer_proactive_request']['anyOf'][1]['properties']
 assert offered['operation']['enum']==['status']


@pytest.mark.parametrize('text',[
 '今天先不看这种。','以后这类少发一点。','从明晚开始先别主动联系我。','我要怎么关掉主动私聊？',
])
def test_natural_stop_ignores_non_stop_intent(tmp_path,text):
 p,_,q,_,cfg,_=ready(tmp_path);enable(p)
 q.return_value=json.dumps({'action':None,'say':'好。','translation':'好。','peer_proactive_request':None})
 result=asyncio.run(p.reply({**message('101',text),'timestamp':int(p.clock())},cfg))
 assert result['state']=='generated' and result['reply']=='好。'
 assert p.peer_proactive.settings(SCOPE)['enabled']
 assert p.peer_proactive.settings(SCOPE)['revision']==1


def test_natural_stop_rejects_words_only_in_the_quoted_message(tmp_path):
 p,_,q,_,cfg,_=ready(tmp_path);enable(p)
 q.return_value=json.dumps({'action':None,'say':'好。','translation':'好。',
                            'peer_proactive_request':{'operation':'stop','quote':'最近在准备考试','until':None}})
 result=asyncio.run(p.reply({**message('101','这句是什么意思？'),'timestamp':int(p.clock()),'reply_to':'90'},cfg))
 assert '最近在准备考试' in q.call_args.args[0][-1]['content']
 assert result['state']=='generated' and result['reply'].endswith('吗？')
 assert p.peer_proactive.settings(SCOPE)['enabled']


def test_natural_stop_preserves_concurrent_setting_change(tmp_path):
 p,_,q,_,cfg,_=ready(tmp_path);enable(p)
 text='先别主动联系我了'
 async def change_settings(*args,**kwargs):
  enable(p,idle_minutes=90)
  return json.dumps({'action':None,'say':'好。','translation':'好。','peer_proactive_request':{'operation':'stop','quote':text,'until':None}})
 q.side_effect=change_settings
 result=asyncio.run(p.reply({**message('101',text),'timestamp':int(p.clock())},cfg))
 assert result['state']=='generated' and '设置变了' in result['reply']
 assert p.peer_proactive.settings(SCOPE)==DEFAULTS|{'enabled':True,'idle_minutes':90,'revision':2}


def test_temporary_stop_survives_restart_and_expires_without_changing_opt_in(tmp_path):
 p,store,q,_,cfg,_=ready(tmp_path)
 now=[p.clock()]
 p.clock=lambda:now[0]
 enable(p,start='22:00',end='21:00',idle_minutes=30)
 old=run(p,cfg)
 assert old['state']=='generated'
 midnight=datetime.fromtimestamp(now[0],TZ).replace(hour=0)+timedelta(days=1)
 deadline=midnight.timestamp()
 text='今天先别主动找我'
 q.return_value=json.dumps({'action':None,'say':'好。','translation':'好。',
                            'peer_proactive_request':{'operation':'stop','quote':text,'until':midnight.strftime('%Y-%m-%d %H:%M')}})
 result=asyncio.run(p.reply({**message('101',text),'timestamp':int(now[0])},cfg))
 assert result['state']=='generated' and '今天' in result['reply']
 assert not p.peer_proactive.delivery(old['id'],'sending',cfg)
 p.peer_proactive=QQPeerProactive(p)
 view=p.peer_proactive.view(SCOPE,cfg)
 assert view['reason']=='temporarily_paused' and view['enabled'] and view['pause_until']==deadline

 enable(p,start='22:00',end='21:00',idle_minutes=40)
 assert p.peer_proactive.settings(SCOPE)['pause_until']==deadline
 q.return_value=json.dumps({'action':None,'say':'在呢。','translation':'在呢。'})
 fresh=asyncio.run(p.reply({**message('102','在吗？'),'timestamp':int(now[0])},cfg))
 assert fresh['state']=='generated' and fresh['reply']=='在呢。'
 assert store.delivery(fresh['id'],'sending')
 assert store.delivery(fresh['id'],'sent','1102')
 with closing(store.connect()) as db,db:
  db.execute('UPDATE qq_turns SET created_at=? WHERE id=?',(now[0],fresh['id']))

 now[0]=deadline-1
 q.reset_mock()
 assert run(p,cfg)['state']=='idle'
 q.assert_not_awaited()
 now[0]=deadline
 assert p.peer_proactive.view(SCOPE,cfg)['reason']=='eligible'
 q.return_value=json.dumps({'respond':True,'action':None,'say':'最近好吗？','translation':'最近好吗？'})
 assert run(p,cfg)['state']=='generated'
 assert p.peer_proactive.settings(SCOPE)['idle_minutes']==40


def test_invalid_temporary_stop_does_not_become_permanent(tmp_path):
 p,_,q,_,cfg,_=ready(tmp_path);enable(p)
 text='今晚先别主动给我发消息'
 q.return_value=json.dumps({'action':None,'say':'好。','translation':'好。',
                            'peer_proactive_request':{'operation':'stop','quote':text,'until':'2026-02-30 24:00'}})
 result=asyncio.run(p.reply({**message('101',text),'timestamp':int(p.clock())},cfg))
 assert result['state']=='generated' and result['reply'].endswith('什么时候？')
 assert p.peer_proactive.settings(SCOPE)==DEFAULTS|{'enabled':True,'revision':1}


def pause_today(private,model,cfg):
 text='今天先别主动找我'
 midnight=datetime.fromtimestamp(private.clock(),TZ).replace(hour=0)+timedelta(days=1)
 model.return_value=json.dumps({
    'action':None,'say':'好。','translation':'好。',
    'peer_proactive_request':{'operation':'stop','quote':text,'until':midnight.strftime('%Y-%m-%d %H:%M')},
 })
 result=asyncio.run(private.reply({**message('101',text),'timestamp':int(private.clock())},cfg))
 assert result['state']=='generated'
 assert private.peer_proactive.view(SCOPE,cfg)['reason']=='temporarily_paused'
 return private.peer_proactive.settings(SCOPE)


def test_resume_requires_explicit_intent_and_keeps_original_contact_rules(tmp_path):
 p,store,q,_,cfg,_=ready(tmp_path);enable(p,idle_minutes=90,daily_limit=2,share_reading=True,end='20:00')
 paused=pause_today(p,q,cfg)
 ts=int(p.clock())
 q.return_value=json.dumps({'action':None,'say':'回来啦。','translation':'回来啦。','peer_proactive_request':None})
 greeting=asyncio.run(p.reply({**message('102','我回来啦'),'timestamp':ts},cfg))
 assert greeting['state']=='generated' and greeting['reply']=='回来啦。'
 assert p.peer_proactive.settings(SCOPE)==paused
 assert p.peer_proactive.view(SCOPE,cfg)['reason']=='temporarily_paused'

 text='可以像平时一样主动找我了'
 q.return_value=json.dumps({
    'action':None,'say':'好。','translation':'好。',
    'peer_proactive_request':{'operation':'resume','quote':text,'until':None},
 })
 source={**message('103',text),'timestamp':ts}
 resumed=asyncio.run(p.reply(source,cfg))
 assert resumed['state']=='generated' and '照常' in resumed['reply']
 expected={key:value for key,value in paused.items() if key!='pause_until'}
 expected['revision']+=1
 assert p.peer_proactive.settings(SCOPE)==expected
 assert store.delivery(resumed['id'],'sending')
 assert store.delivery(resumed['id'],'sent','1103')
 with closing(store.connect()) as db,db:
  db.execute('UPDATE qq_turns SET created_at=? WHERE id=?',(p.clock(),resumed['id']))
 assert p.peer_proactive.view(SCOPE,cfg)['reason']=='waiting_idle'
 assert asyncio.run(p.reply(source,cfg))['duplicate']
 assert p.peer_proactive.settings(SCOPE)==expected
 assert asyncio.run(p.reply({**source,'message_id':'104'},cfg))['state']=='generated'
 assert p.peer_proactive.settings(SCOPE)==expected


@pytest.mark.parametrize('still_enabled',[True,False])
def test_resume_preserves_contact_settings_changed_during_reply(tmp_path,still_enabled):
 p,_,q,_,cfg,_=ready(tmp_path);enable(p)
 paused=pause_today(p,q,cfg)
 text='解除临时暂停吧'
 async def change_settings(*args,**kwargs):
  enable(p,enabled=still_enabled,idle_minutes=120)
  return json.dumps({
     'action':None,'say':'好。','translation':'好。',
     'peer_proactive_request':{'operation':'resume','quote':text,'until':None},
  })
 q.side_effect=change_settings
 result=asyncio.run(p.reply({**message('102',text),'timestamp':int(p.clock())},cfg))
 assert result['state']=='generated'
 assert ('设置变了' if still_enabled else '控制台') in result['reply']
 expected=DEFAULTS|{'enabled':still_enabled,'idle_minutes':120,'revision':paused['revision']+1}
 if still_enabled:
  expected['pause_until']=paused['pause_until']
 assert p.peer_proactive.settings(SCOPE)==expected


@pytest.mark.parametrize('mode',['disabled','paused','enabled'])
def test_contact_status_answers_from_settings_without_changing_them(tmp_path,mode):
 p,store,q,_,cfg,_=ready(tmp_path)
 if mode!='disabled':
  enable(p,start='20:00',end='08:30')
 text='主动联系现在开着吗？'
 if mode=='paused':
  pause_today(p,q,cfg)
  text='还暂停到几点？'
 q.reset_mock()
 q.return_value=json.dumps({
    'action':None,'say':'我九点会准时找你。','translation':'我九点会准时找你。',
    'peer_proactive_request':{'operation':'status','quote':text,'topic':'overview'},
 })
 before=p.peer_proactive.settings(SCOPE)
 result=asyncio.run(p.reply({**message('110',text),'timestamp':int(p.clock())},cfg))
 assert result['state']=='generated' and result['reply']==store.turn(result['id'])['reply']
 assert '准时' not in result['reply']
 if mode=='paused':
  due=datetime.fromtimestamp(before['pause_until'],TZ)
  assert f'{due.month}月{due.day}日 00:00（北京时间）' in result['reply']
 elif mode=='enabled':
  assert '开着呢' in result['reply'] and '20:00' not in result['reply']
 else:
  assert '主动联系现在关着' in result['reply']
 assert p.peer_proactive.settings(SCOPE)==before
 assert q.await_count==1


def test_contact_status_reflects_console_change_while_generating(tmp_path):
 p,_,q,_,cfg,_=ready(tmp_path);enable(p)
 paused=pause_today(p,q,cfg)
 text='还暂停到几点？'
 async def change_settings(*args,**kwargs):
  enable(p,enabled=False)
  return json.dumps({
     'action':None,'say':'暂停到明天。','translation':'暂停到明天。',
     'peer_proactive_request':{'operation':'status','quote':text,'topic':'overview'},
  })
 q.side_effect=change_settings
 result=asyncio.run(p.reply({**message('110',text),'timestamp':int(p.clock())},cfg))
 assert result['state']=='generated' and '主动联系现在关着' in result['reply']
 assert p.peer_proactive.settings(SCOPE)==DEFAULTS|{'revision':paused['revision']+1}


@pytest.mark.parametrize('topic,text,expected,unrelated',[
 ('daily_limit','我设的是一天最多几次？',('2 次',),('2 小时','22:00')),
 ('idle_minutes','我多久没发消息你才会考虑找我？',('2 小时',),('2 次','22:00')),
 ('window','我设的主动联系时段是几点到几点？',('22:00 到 次日 02:00',),('2 小时','2 次')),
 ('frequency','我设的空闲时间和每天上限各是多少？',('2 小时','2 次'),('22:00',)),
])
def test_contact_status_answers_only_the_saved_settings_requested(tmp_path,topic,text,expected,unrelated):
 p,_,q,_,cfg,_=ready(tmp_path)
 enable(p,enabled=topic=='daily_limit',start='22:00',end='02:00',idle_minutes=120,daily_limit=2)
 if topic=='daily_limit':
  pause_today(p,q,cfg)
 q.reset_mock()
 q.return_value=json.dumps({
    'action':None,'say':'每天五次，等三分钟。','translation':'每天五次，等三分钟。',
    'peer_proactive_request':{'operation':'status','quote':text,'topic':topic},
 })
 before=p.peer_proactive.settings(SCOPE)
 result=asyncio.run(p.reply({**message('110',text),'timestamp':int(p.clock())},cfg))
 assert result['state']=='generated'
 assert all(value in result['reply'] for value in expected)
 assert all(value not in result['reply'] for value in (*unrelated,'五次','三分钟'))
 assert p.peer_proactive.settings(SCOPE)==before
 q.assert_awaited_once()


def remaining_answer(text):
 return json.dumps({
    'action':None,'say':'还有九次。','translation':'还有九次。',
    'peer_proactive_request':{'operation':'status','quote':text,'topic':'remaining'},
 })


def test_contact_remaining_counts_silent_attempt_and_rolls_over_at_beijing_midnight(tmp_path):
 p,_,q,_,cfg,_=ready(tmp_path);enable(p)
 now=[p.clock()]
 p.clock=lambda:now[0]
 q.return_value=json.dumps({'respond':False,'action':None,'say':'','translation':''})
 assert run(p,cfg)['state']=='silent'
 assert p.peer_proactive.view(SCOPE,cfg)['used_today']==1
 saved=p.peer_proactive.settings(SCOPE)
 text='今天还剩几次主动联系？'
 q.return_value=remaining_answer(text)
 today=asyncio.run(p.reply({**message('110',text),'timestamp':int(now[0])},cfg))
 assert today['state']=='generated' and '用完啦' in today['reply'] and '九次' not in today['reply']

 midnight=datetime.fromtimestamp(now[0],TZ).replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=1)
 now[0]=midnight.timestamp()
 tomorrow=asyncio.run(p.reply({**message('111',text),'timestamp':int(now[0])},cfg))
 assert tomorrow['state']=='generated' and '还剩一次' in tomorrow['reply']
 assert p.peer_proactive.view(SCOPE,cfg)['used_today']==0
 assert p.peer_proactive.settings(SCOPE)==saved


@pytest.mark.parametrize('restriction',['disabled','paused'])
def test_contact_remaining_explains_restrictions_without_changing_them(tmp_path,restriction):
 p,_,q,_,cfg,_=ready(tmp_path);enable(p,enabled=restriction=='paused',daily_limit=2)
 if restriction=='paused':
  pause_today(p,q,cfg)
 before=p.peer_proactive.settings(SCOPE)
 text='今天还能主动找我几次？'
 q.return_value=remaining_answer(text)
 result=asyncio.run(p.reply({**message('110',text),'timestamp':int(p.clock())},cfg))
 assert result['state']=='generated' and '还剩两次' in result['reply']
 assert ('安静一阵' if restriction=='paused' else '现在关着') in result['reply']
 assert p.peer_proactive.settings(SCOPE)==before


def test_open_invitation_preserves_persona_reply_and_leaves_outgoing_choice_to_role(tmp_path):
 p,store,q,_,cfg,_=ready(tmp_path);enable(p)
 saved=p.peer_proactive.settings(SCOPE)
 text='有想跟我说的就来找我'
 role_reply='上次你说在准备考试，我倒想听听哪一门最难啃。'
 q.return_value=json.dumps({'action':None,'say':role_reply,'translation':role_reply,'peer_proactive_request':None})
 result=asyncio.run(p.reply({**message('110',text),'timestamp':int(p.clock())},cfg))
 assert result['state']=='generated' and result['reply']==role_reply
 assert 'open invitations' in q.call_args.args[0][0]['content']
 assert p.peer_proactive.view(SCOPE,cfg)['used_today']==0
 assert p.peer_proactive.settings(SCOPE)==saved

 assert store.delivery(result['id'],'sending')
 assert store.delivery(result['id'],'sent','1110')
 with closing(store.connect()) as db,db:
  db.execute('UPDATE qq_turns SET created_at=? WHERE id=?',(p.clock()-4*3600,result['id']))
 q.return_value=json.dumps({'respond':False,'action':None,'say':'','translation':''})
 opportunity=run(p,cfg)
 assert opportunity['state']=='silent' and not opportunity['reply']
 prompt=q.call_args.args[0][0]['content']
 assert text in prompt and 'Decide what you personally want to tell this friend' in prompt
 assert p.peer_proactive.settings(SCOPE)==saved


def window_answer(text,start,end):
 return json.dumps({
    'action':None,'say':'好。','translation':'好。',
    'peer_proactive_request':{'operation':'set_window','quote':text,'start':start,'end':end},
 })


def test_natural_contact_window_keeps_temporary_pause_and_other_settings(tmp_path):
 p,store,q,_,cfg,_=ready(tmp_path)
 enable(p,idle_minutes=75,daily_limit=2,share_reading=True,share_opinion_changes=True)
 paused=pause_today(p,q,cfg)
 other_scope=(BOT,PEER,'kurisu')
 p.peer_proactive.configure(other_scope,0,**(DEFAULTS|{'enabled':True}))
 other=p.peer_proactive.settings(other_scope)
 text='以后晚上十点到次日凌晨两点再主动找我'
 q.return_value=window_answer(text,'22:00','02:00')
 source={**message('110',text),'timestamp':int(p.clock())}
 result=asyncio.run(p.reply(source,cfg))
 assert result['state']=='generated' and '22:00 到 次日 02:00' in result['reply']
 assert store.turn(result['id'])['reply']==result['reply']
 expected=paused|{'start':'22:00','end':'02:00','revision':paused['revision']+1}
 assert p.peer_proactive.settings(SCOPE)==expected
 assert p.peer_proactive.settings(other_scope)==other
 assert p.peer_proactive.view(SCOPE,cfg)['reason']=='temporarily_paused'
 assert asyncio.run(p.reply(source,cfg))['duplicate']
 assert p.peer_proactive.settings(SCOPE)==expected


def test_natural_contact_window_can_be_saved_without_enabling_contact(tmp_path):
 p,_,q,_,cfg,_=ready(tmp_path)
 text='以后晚上八点到十点再主动找我'
 q.return_value=window_answer(text,'20:00','22:00')
 result=asyncio.run(p.reply({**message('110',text),'timestamp':int(p.clock())},cfg))
 assert result['state']=='generated' and '还关着' in result['reply']
 assert p.peer_proactive.settings(SCOPE)==DEFAULTS|{'start':'20:00','end':'22:00','revision':1}
 assert run(p,cfg)['state']=='idle'
 q.assert_awaited_once()


@pytest.mark.parametrize('end',['24:00','20:00',None])
def test_natural_contact_window_rejects_invalid_boundaries(tmp_path,end):
 p,_,q,_,cfg,_=ready(tmp_path);enable(p)
 text='以后晚上八点到十点再主动找我'
 q.return_value=window_answer(text,'20:00',end)
 before=p.peer_proactive.settings(SCOPE)
 result=asyncio.run(p.reply({**message('110',text),'timestamp':int(p.clock())},cfg))
 assert result['state']=='generated' and '几点到几点' in result['reply']
 assert p.peer_proactive.settings(SCOPE)==before


def test_natural_contact_window_keeps_concurrent_console_changes(tmp_path):
 p,_,q,_,cfg,_=ready(tmp_path)
 text='以后晚上八点到十点再主动找我'
 async def change_settings(*args,**kwargs):
  enable(p,enabled=False,idle_minutes=110)
  return window_answer(text,'20:00','22:00')
 q.side_effect=change_settings
 result=asyncio.run(p.reply({**message('110',text),'timestamp':int(p.clock())},cfg))
 assert result['state']=='generated' and '设置变了' in result['reply']
 assert p.peer_proactive.settings(SCOPE)==DEFAULTS|{'idle_minutes':110,'revision':1}


def frequency_answer(text,idle_minutes=None,daily_limit=None):
 return json.dumps({
    'action':None,'say':'好。','translation':'好。',
    'peer_proactive_request':{'operation':'set_frequency','quote':text,
                              'idle_minutes':idle_minutes,'daily_limit':daily_limit},
 })


def test_contact_frequency_preserves_window_pause_and_unspecified_values(tmp_path):
 p,_,q,_,cfg,_=ready(tmp_path)
 enable(p,start='18:30',end='02:00',idle_minutes=75,daily_limit=3,share_reading=True)
 paused=pause_today(p,q,cfg)
 text='以后我两个小时没发消息，再考虑主动找我，一天最多两次'
 q.return_value=frequency_answer(text,idle_minutes=120,daily_limit=2)
 result=asyncio.run(p.reply({**message('110',text),'timestamp':int(p.clock())},cfg))
 assert result['state']=='generated' and '2 小时' in result['reply'] and '2 次' in result['reply']
 expected=paused|{'idle_minutes':120,'daily_limit':2,'revision':paused['revision']+1}
 assert p.peer_proactive.settings(SCOPE)==expected
 assert p.peer_proactive.view(SCOPE,cfg)['reason']=='temporarily_paused'

 text='以后至少等我三小时没发消息再主动找我'
 q.return_value=frequency_answer(text,idle_minutes=180)
 result=asyncio.run(p.reply({**message('111',text),'timestamp':int(p.clock())},cfg))
 assert result['state']=='generated' and '3 小时' in result['reply']
 assert p.peer_proactive.settings(SCOPE)==expected|{'idle_minutes':180,'revision':expected['revision']+1}


def test_contact_frequency_lower_cap_preserves_attempts_already_used_today(tmp_path):
 p,_,q,_,cfg,_=ready(tmp_path)
 enable(p,daily_limit=3)
 attempted=run(p,cfg)
 assert attempted['state']=='generated'
 assert p.peer_proactive.delivery(attempted['id'],'sending',cfg)
 assert p.peer_proactive.delivery(attempted['id'],'sent',cfg,'2000')

 text='以后一天最多主动找我一次'
 q.return_value=frequency_answer(text,daily_limit=1)
 result=asyncio.run(p.reply({**message('110',text),'timestamp':int(p.clock())},cfg))
 assert result['state']=='generated'
 seed(p,'111')
 view=p.peer_proactive.view(SCOPE,cfg)
 assert view['reason']=='daily_budget' and view['used_today']==view['daily_limit']==1
 assert p.peer_proactive.settings(SCOPE)['idle_minutes']==DEFAULTS['idle_minutes']


def test_contact_frequency_can_be_saved_with_proactive_contact_disabled(tmp_path):
 p,_,q,_,cfg,_=ready(tmp_path)
 text='以后一天最多主动找我两次'
 q.return_value=frequency_answer(text,daily_limit=2)
 result=asyncio.run(p.reply({**message('110',text),'timestamp':int(p.clock())},cfg))
 assert result['state']=='generated' and '还关着' in result['reply']
 assert p.peer_proactive.settings(SCOPE)==DEFAULTS|{'daily_limit':2,'revision':1}
 assert run(p,cfg)['state']=='idle'


@pytest.mark.parametrize('idle,limit',[(None,None),(60,4),(25,2),(120,True)])
def test_contact_frequency_invalid_values_leave_both_settings_intact(tmp_path,idle,limit):
 p,_,q,_,cfg,_=ready(tmp_path);enable(p)
 text='调整一下以后主动找我的频率'
 q.return_value=frequency_answer(text,idle,limit)
 before=p.peer_proactive.settings(SCOPE)
 result=asyncio.run(p.reply({**message('110',text),'timestamp':int(p.clock())},cfg))
 assert result['state']=='generated' and result['reply'].endswith('？')
 assert p.peer_proactive.settings(SCOPE)==before
