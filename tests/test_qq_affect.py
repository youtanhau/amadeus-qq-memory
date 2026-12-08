import asyncio
from contextlib import closing
import json
import pytest
import httpx
from server.qq_affect import READING_AFTERGLOW_SECONDS, first_emotion,effective,blank
from test_qq_channel import fixture,console_fixture,message,BOT,PEER
from test_qq_groups import complete_group_response,setup,event,GROUP,OTHER
from test_qq_auto_web import plan
from test_qq_reading import due, reading_fixture, subscription

ROLE='lou-codevein2';SCOPE=('private',BOT,PEER,ROLE);GSCOPE=('group',BOT,GROUP,ROLE)

def response(preset='happy'):
 return json.dumps({'action':None,'say':('[EMO '+preset+']' if preset else '')+'自然な返事です。','translation':'自然的回复。'})

def ready(tmp_path):
 p,store,q,_,role,cfg=fixture(tmp_path);now=[1800000000.];p.clock=lambda:now[0]
 p.affect.configure(SCOPE,0,True)
 return p,store,q,role,cfg,now

def send(p,store,q,cfg,now,mid='100',preset='happy'):
 q.return_value=response(preset);result=asyncio.run(p.reply({**message(mid),'timestamp':int(now[0])},cfg))
 assert store.delivery(result['id'],'sending');assert store.delivery(result['id'],'sent',str(int(mid)+1000),now=now[0]);return result


def test_default_off_preserves_reply_schema_and_does_not_create_state(tmp_path):
 p,store,q,_,_,cfg=fixture(tmp_path);q.return_value=response();result=asyncio.run(p.reply(message(),cfg))
 assert q.await_count==1 and 'QQ mood and familiarity continuity' not in q.call_args.args[0][0]['content']
 store.delivery(result['id'],'sending');store.delivery(result['id'],'sent','1100')
 assert not p.affect.view(SCOPE)['states'];assert '[EMO' not in result['reply']


@pytest.mark.parametrize('say,preset',[('[EMO happy]笑って。','happy'),('[EMO preset=sad]悲しい。','sad'),('[EMO smile]こんにちは[EMO angry]','smile'),('plain',''),('[EMO missing]x[EMO happy]',''),('<think>[EMO angry]thought</think>[EMO sad]talk','sad')])
def test_existing_expression_parser_selects_the_first_tag(say,preset):
 assert first_emotion(say)==preset


def test_state_commits_only_with_confirmed_delivery_and_duplicate_receipt_is_idempotent(tmp_path):
 p,store,q,_,cfg,now=ready(tmp_path);q.return_value=response('sad')
 result=asyncio.run(p.reply({**message(),'timestamp':int(now[0])},cfg))
 assert not p.affect.view(SCOPE)['states'] and q.await_count==1
 assert store.delivery(result['id'],'sending');assert not p.affect.view(SCOPE)['states']
 assert store.delivery(result['id'],'sent','1100',now=now[0])
 state=p.affect.view(SCOPE)['states'][0];assert state['preset']=='sad' and state['confirmed_replies']==1
 assert not store.delivery(result['id'],'sent','1100',now=now[0])
 assert p.affect.view(SCOPE)['states'][0]==state
 assert '[EMO' not in store.turn(result['id'])['original']


@pytest.mark.parametrize('state',['uncertain','failed'])
def test_unconfirmed_or_failed_delivery_does_not_change_mood_or_familiarity(tmp_path,state):
 p,store,q,_,cfg,now=ready(tmp_path);q.return_value=response('angry');result=asyncio.run(p.reply({**message(),'timestamp':int(now[0])},cfg))
 store.delivery(result['id'],'sending');store.delivery(result['id'],state,now=now[0]);assert not p.affect.view(SCOPE)['states']


def test_mood_strength_is_bounded_softens_with_time_and_missing_tag_does_not_refresh_it(tmp_path):
 p,store,q,_,cfg,now=ready(tmp_path)
 for i in range(4):send(p,store,q,cfg,now,str(100+i),'sad');now[0]+=1
 state=p.affect.view(SCOPE)['states'][0];assert state['strength']=='较强' and state['confirmed_replies']==4
 now[0]+=1800;assert p.affect.view(SCOPE)['states'][0]['strength']=='明显'
 send(p,store,q,cfg,now,'104','');now[0]+=3600
 state=p.affect.view(SCOPE)['states'][0];assert state['preset']=='normal' and state['confirmed_replies']==5 and state['familiarity']=='开始熟悉'
 send(p,store,q,cfg,now,'105','happy');assert p.affect.view(SCOPE)['states'][0]['strength']=='轻微'


def test_neutral_and_surprised_presets_do_not_linger_as_long_distress(tmp_path):
 p,store,q,_,cfg,now=ready(tmp_path);send(p,store,q,cfg,now,preset='surprised')
 now[0]+=301;assert p.affect.view(SCOPE)['states'][0]['preset']=='normal'
 send(p,store,q,cfg,now,'101','angry');send(p,store,q,cfg,now,'102','normal')
 assert p.affect.view(SCOPE)['states'][0]['strength']=='平稳'


def test_next_turn_contains_scoped_continuity_with_no_extra_generation(tmp_path):
 p,store,q,_,cfg,now=ready(tmp_path);send(p,store,q,cfg,now,preset='sad');send(p,store,q,cfg,now,'101','happy')
 prompt=q.call_args.args[0][0]['content'];assert 'principal_mood' in prompt and '"sad"' in prompt
 assert 'do not' in prompt.lower() and q.await_count==2
 assert 'mood' not in q.call_args.kwargs['response_schema']['properties']


def test_disable_or_reset_during_generation_rejects_stale_state_without_losing_text(tmp_path):
 p,store,q,_,cfg,now=ready(tmp_path)
 async def answer(*args,**kwargs):p.affect.configure(SCOPE,1,False);return response('angry')
 q.side_effect=answer;result=asyncio.run(p.reply({**message(),'timestamp':int(now[0])},cfg))
 assert result['reply'];store.delivery(result['id'],'sending');store.delivery(result['id'],'sent','1100',now=now[0])
 assert not p.affect.view(SCOPE)['states'] and not p.affect.view(SCOPE)['enabled']


def test_calm_and_restart_can_be_undone_only_before_new_participating_exchange(tmp_path):
 p,store,q,_,cfg,now=ready(tmp_path);send(p,store,q,cfg,now,preset='sad');before=p.affect.view(SCOPE)['states'][0]
 p.affect.reset(SCOPE,PEER,before['revision'],'calm');view=p.affect.view(SCOPE)['states'][0]
 assert view['preset']=='normal' and view['confirmed_replies']==1 and view['undo_reset']
 p.affect.reset(SCOPE,PEER,view['revision'],'undo',view['undo_reset']['id']);restored=p.affect.view(SCOPE)['states'][0]
 assert restored['preset']=='sad' and restored['confirmed_replies']==1
 p.affect.reset(SCOPE,PEER,restored['revision'],'restart');view=p.affect.view(SCOPE)['states'][0]
 assert view['confirmed_replies']==0 and view['undo_reset']
 reset_id=view['undo_reset']['id'];send(p,store,q,cfg,now,'101','happy');fresh=p.affect.view(SCOPE)['states'][0]
 assert fresh['undo_reset'] is None
 with pytest.raises(Exception):p.affect.reset(SCOPE,PEER,fresh['revision'],'undo',reset_id)
 assert p.affect.view(SCOPE)['states'][0]['preset']=='happy'


def test_reset_after_generation_before_ack_cannot_be_overwritten_by_old_proposal(tmp_path):
 p,store,q,_,cfg,now=ready(tmp_path);send(p,store,q,cfg,now,preset='sad');q.return_value=response('angry')
 result=asyncio.run(p.reply({**message('101'),'timestamp':int(now[0])},cfg));before=p.affect.view(SCOPE)['states'][0]
 p.affect.reset(SCOPE,PEER,before['revision'],'calm');store.delivery(result['id'],'sending');store.delivery(result['id'],'sent','1101',now=now[0])
 assert p.affect.view(SCOPE)['states'][0]['preset']=='normal' and p.affect.view(SCOPE)['states'][0]['confirmed_replies']==1


def test_group_members_and_private_scopes_are_independent_and_silent_does_not_commit(tmp_path):
 g,p,q,_,_,cfg,_=setup(tmp_path);p.affect.configure(GSCOPE,0,True)
 complete_group_response(q)
 for index,(member,preset) in enumerate([(PEER,'happy'),('444444444','sad')]):
  q.return_value=response(preset);result=asyncio.run(g.reply(event(str(100+index),user_id=member),cfg))
  g.store.delivery(result['id'],'sending');g.store.delivery(result['id'],'sent',str(1100+index),now=p.clock())
 states={s['member_id']:s for s in p.affect.view(GSCOPE)['states']}
 assert states[PEER]['preset']=='happy' and states['444444444']['preset']=='sad'
 assert not p.affect.view(SCOPE)['states'] and not p.affect.view(('group',BOT,OTHER,ROLE))['states']
 assert q.await_count==2


def test_group_ignored_members_do_not_accumulate_even_when_mentioned(tmp_path):
 g,p,q,_,_,cfg,_=setup(tmp_path);p.affect.configure(GSCOPE,0,True)
 profile=g.profiles.read(BOT,GROUP);g.profiles.save(BOT,GROUP,profile['character_id'],False,profile['revision'],ignored_members=[PEER])
 q.return_value=response('angry');result=asyncio.run(g.reply(event(),cfg));g.store.delivery(result['id'],'sending');g.store.delivery(result['id'],'sent','1100')
 assert not p.affect.view(GSCOPE)['states'] and q.await_count==1


def test_real_admin_boundary_keeps_message_token_out_and_role_revision_exact(tmp_path):
 app,store,q,role,cfg,file,notes=console_fixture(tmp_path)
 async def run():
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',2)),base_url='http://127.0.0.1') as c:
   url=f'/qq/affect?bot_id={BOT}&user_id={PEER}'
   assert (await c.get(url)).status_code==401
   c.headers['Authorization']='Bearer '+cfg['token'];assert (await c.get(url)).status_code==401
   c.headers['Authorization']='Bearer '+cfg['console_token'];view=await c.get(url);assert view.status_code==200 and not view.json()['enabled']
   body={'bot_id':BOT,'user_id':PEER,'character_id':ROLE,'operation':'configure','revision':0,'enabled':True}
   assert (await c.post('/qq/affect',json=body)).status_code==200
   assert (await c.post('/qq/affect',json=body)).status_code==409
   assert (await c.post('/qq/affect',json={**body,'character_id':'kurisu'})).status_code==409
   assert (await c.get(url+'&path=private')).status_code==400
 asyncio.run(run());q.assert_not_awaited()

def test_local_command_and_silent_group_reply_never_accumulate(tmp_path):
 p,store,q,_,cfg,now=ready(tmp_path)
 result=asyncio.run(p.reply({**message(text='/帮助'),'timestamp':int(now[0])},cfg));store.delivery(result['id'],'sending');store.delivery(result['id'],'sent','1100',now=now[0])
 assert not p.affect.view(SCOPE)['states'];q.assert_not_awaited()
 g,p,q,_,_,cfg,_=setup(tmp_path/'group');p.affect.configure(GSCOPE,0,True);cfg.update(group_response_tier=4)
 q.return_value=json.dumps({'action':None,'say':'','translation':'','respond':False})
 result=asyncio.run(g.reply(event(text='普通讨论',mentioned=False),cfg))
 assert not result['reply'] and not p.affect.view(GSCOPE)['states'] and q.await_count==1


def test_final_tool_reply_only_affects_state_once_without_changing_tool_call_count(tmp_path):
 p,store,q,_,cfg,now=ready(tmp_path);p.tools.configure(SCOPE,0,['calculate'])
 q.side_effect=[plan('calculate','0.1+0.2'),response('happy')]
 result=asyncio.run(p.reply({**message(text='帮我算0.1+0.2'),'timestamp':int(now[0])},cfg));store.delivery(result['id'],'sending');store.delivery(result['id'],'sent','1100',now=now[0])
 assert store.turn(result['id'])['search_state']=='local_ready'
 assert q.await_count==2 and p.affect.view(SCOPE)['states'][0]['confirmed_replies']==1
 assert p.affect.view(SCOPE)['states'][0]['preset']=='happy'


def test_old_late_receipt_does_not_override_newer_confirmed_state(tmp_path):
 p,store,q,_,cfg,now=ready(tmp_path);q.return_value=response('angry')
 old=asyncio.run(p.reply({**message(),'timestamp':int(now[0])},cfg));q.return_value=response('happy')
 new=asyncio.run(p.reply({**message('101'),'timestamp':int(now[0])},cfg))
 store.delivery(new['id'],'sending');store.delivery(new['id'],'sent','1101',now=now[0])
 store.delivery(old['id'],'sending');store.delivery(old['id'],'sent','1100',now=now[0])
 assert p.affect.view(SCOPE)['states'][0]['preset']=='happy' and p.affect.view(SCOPE)['states'][0]['confirmed_replies']==1


def test_two_roles_and_two_bots_do_not_share_familiarity_and_persistence_survives_restart(tmp_path):
 from server.qq_affect import QQAffect
 p,store,q,role,cfg,now=ready(tmp_path);send(p,store,q,cfg,now,preset='sad')
 other=('private','333333333',PEER,ROLE);p.affect.configure(other,0,True)
 assert not p.affect.view(other)['states'] and not p.affect.view(('private',BOT,PEER,'kurisu'))['states']
 p.affect=QQAffect(p);assert p.affect.view(SCOPE)['states'][0]['preset']=='sad'


def test_group_profile_revocation_after_stage_prevents_future_state_commit(tmp_path):
 g,p,q,_,_,cfg,_=setup(tmp_path);p.affect.configure(GSCOPE,0,True);q.return_value=response('angry')
 complete_group_response(q)
 result=asyncio.run(g.reply(event(),cfg));profile=g.profiles.read(BOT,GROUP)
 g.profiles.save(BOT,GROUP,profile['character_id'],False,profile['revision'],ignored_members=[PEER])
 g.store.delivery(result['id'],'sending');g.store.delivery(result['id'],'sent','1100')
 assert not p.affect.view(GSCOPE)['states']


def test_group_mixed_member_batch_does_not_assign_one_persons_mood_to_others(tmp_path):
 g,p,q,_,_,cfg,_=setup(tmp_path);p.affect.configure(GSCOPE,0,True);cfg.update(group_merge_window_seconds=2)
 q.return_value=response('angry')
 values=[event('100',user_id=PEER),event('101',user_id='444444444')]
 result=asyncio.run(g.reply({'messages':values},cfg));g.store.delivery(result['id'],'sending');g.store.delivery(result['id'],'sent','1100')
 assert not p.affect.view(GSCOPE)['states'] and q.await_count==1


def test_delight_from_saved_public_reading_carries_to_chat_and_expires_on_its_own(tmp_path):
    p, ledger, model, _, active, cfg, start = reading_fixture(tmp_path)
    now = [start]
    p.clock = lambda: now[0]
    p.affect.configure(SCOPE, 0, True)
    store = p.reading.store
    sub = subscription(store)
    due(store, sub['id'], start)

    model.return_value = json.dumps({'action': None, 'say': '[EMO happy]扉絵が素敵。', 'translation': '扉页的配色真漂亮。'})
    assert asyncio.run(p.reading.tick(cfg)) == {'state': 'saved'}
    entry, = store.view(ROLE)['entries']
    assert entry['reading_mood_at'] == start and entry['original'] == '扉絵が素敵。'
    assert model.await_count == 1 and not p.affect.view(SCOPE)['states']

    now[0] += 300
    model.return_value = json.dumps({'action': None, 'say': 'こんばんは。', 'translation': '来啦，今晚还挺安静。'})
    hello = asyncio.run(p.reply({**message('100', text='晚上好'), 'timestamp': int(now[0])}, cfg))
    assert 'Recent mood from your own public reading' in model.call_args.args[0][0]['content']
    assert hello['reply'] == '来啦，今晚还挺安静。'
    assert ledger.delivery(hello['id'], 'sending') and ledger.delivery(hello['id'], 'sent', '1100', now=now[0])

    now[0] = start + READING_AFTERGLOW_SECONDS / 2
    model.return_value = json.dumps({'action': None, 'say': '[EMO serious_speaking]聞いてるよ。', 'translation': '嗯，我在听。慢慢说。'})
    upset = asyncio.run(p.reply({**message('101', text='我刚碰上一件烦心事'), 'timestamp': int(now[0])}, cfg))
    prompt = model.call_args.args[0][0]['content']
    assert 'set the excitement aside' in prompt and 'Follow the present conversation first' in prompt
    assert 'Most of the good mood has already faded' in prompt
    assert upset['reply'] == '嗯，我在听。慢慢说。'
    assert ledger.delivery(upset['id'], 'sending') and ledger.delivery(upset['id'], 'sent', '1101', now=now[0])
    assert store.view(ROLE)['entries'][0]['reading_mood_at'] == start

    now[0] = start + READING_AFTERGLOW_SECONDS
    model.return_value = response('')
    asyncio.run(p.reply({**message('102'), 'timestamp': int(now[0])}, cfg))
    assert 'Recent mood from your own public reading' not in model.call_args.args[0][0]['content']
    assert model.await_count == 4


def test_public_reading_mood_obeys_role_switch_and_member_reset(tmp_path):
    p, ledger, model, _, _, cfg, now = reading_fixture(tmp_path)
    store = p.reading.store
    sub = subscription(store)
    due(store, sub['id'], now)
    p.reading.interests.configure(ROLE, 0, True, 2)
    reading_answer = json.loads(response())
    reading_answer['interest_learning'] = None
    model.return_value = json.dumps(reading_answer)
    assert asyncio.run(p.reading.tick(cfg)) == {'state': 'saved'}
    assert store.view(ROLE)['entries'][0]['reading_mood_at'] == now

    turn = {'turn_kind': 'chat', 'bot_id': BOT, 'user_id': PEER, 'character_id': ROLE}
    assert p.affect.prepare(turn) is None
    p.affect.configure(SCOPE, 0, True)
    other_scope = (*SCOPE[:3], 'kurisu')
    p.affect.configure(other_scope, 0, True)
    assert 'Recent mood from your own public reading' not in p.affect.prepare({**turn, 'character_id': 'kurisu'})['reference']

    model.return_value = response('')
    first = asyncio.run(p.reply(message(), cfg))
    assert ledger.delivery(first['id'], 'sending') and ledger.delivery(first['id'], 'sent', '1100', now=now)
    state, = p.affect.view(SCOPE)['states']
    p.affect.reset(SCOPE, PEER, state['revision'], 'calm')
    assert 'Recent mood from your own public reading' not in p.affect.prepare(turn)['reference']
    state, = p.affect.view(SCOPE)['states']
    p.affect.reset(SCOPE, PEER, state['revision'], 'undo', state['undo_reset']['id'])
    assert 'Recent mood from your own public reading' in p.affect.prepare(turn)['reference']


@pytest.mark.parametrize(('kind', 'preset', 'scope', 'state'), [
    ('article', '', '', 'saved'),
    ('metadata', 'happy', '', 'saved'),
    ('article', 'happy', f'{BOT}:private:{PEER}', 'saved'),
    ('article', 'happy', '', 'failed'),
])
def test_only_delight_from_successful_autonomous_public_articles_can_carry_over(tmp_path, kind, preset, scope, state):
    p, ledger, model, _, _, cfg, now = reading_fixture(tmp_path)
    store = p.reading.store
    sub = subscription(store)
    due(store, sub['id'], now)
    if scope:
        question = '作品的构图有什么特点'
        text = '下次读游戏活动时，能看看' + question + '吗？'
        model.return_value = json.dumps({'action': None, 'say': '', 'translation': '', 'reading_question_request': {
            'subscription_id': sub['id'], 'question': question, 'quote': text}})
        assert asyncio.run(p.reply(message(text=text), cfg))['state'] == 'generated'
    p.reading.reader.read.return_value['kind'] = kind
    model.return_value = response(preset) if state == 'saved' else 'invalid reading response'
    assert asyncio.run(p.reading.tick(cfg)) == {'state': state}
    entry, = store.view(ROLE)['entries']
    assert entry['reading_mood_at'] == 0 and entry['scope'] == scope


EARLIER_MISREAD = '你刚才是嫌我说得太多了吧？'
CASUAL_EXPLANATION = '我刚跑完步，打字有点赶。我还想听你接着讲。'


def mood_answer(text, *, preset='', repair=None):
    payload = {'action': None, 'say': f'[EMO {preset}]{text}' if preset else text, 'translation': text}
    if repair is not None:
        payload['affect_repair'] = repair
    return json.dumps(payload, ensure_ascii=False)


@pytest.mark.parametrize(('text', 'repair', 'delivery', 'expected'), [
    (CASUAL_EXPLANATION, {'earlier': EARLIER_MISREAD, 'clarification': '我还想听你讲下去'}, 'sent', 'sad'),
    (CASUAL_EXPLANATION, {'earlier': EARLIER_MISREAD, 'clarification': CASUAL_EXPLANATION}, 'failed', 'sad'),
    (CASUAL_EXPLANATION, {'earlier': EARLIER_MISREAD, 'clarification': CASUAL_EXPLANATION}, 'sent', 'normal'),
    ('哦。今晚还打游戏吗？', None, 'sent', 'sad'),
    ('你误会了。', {'earlier': EARLIER_MISREAD, 'clarification': CASUAL_EXPLANATION}, 'sent', 'sad'),
    (CASUAL_EXPLANATION, {'earlier': '这句只留在原文里', 'clarification': CASUAL_EXPLANATION}, 'sent', 'sad'),
])
def test_clarification_uses_the_delivered_misread_and_current_words(tmp_path, text, repair, delivery, expected):
    p, store, model, _, cfg, now = ready(tmp_path)
    p.episodes.change(SCOPE, 0, 'configure', enabled=True, automatic=False, capture=True)
    model.return_value = json.dumps({
        'action': None, 'say': f'[EMO sad]{EARLIER_MISREAD}这句只留在原文里。',
        'translation': EARLIER_MISREAD,
    }, ensure_ascii=False)
    initial = asyncio.run(p.reply({**message('90', text='行吧'), 'timestamp': int(now[0])}, cfg))
    assert store.delivery(initial['id'], 'sending') and store.delivery(initial['id'], 'sent', '1090', now=now[0])
    now[0] += 20
    reply_text = '哦，跑累了啊。那我慢慢讲。' if text == CASUAL_EXPLANATION else '好呀，晚上接着聊。'
    model.return_value = mood_answer(reply_text, repair=repair)
    followup = asyncio.run(p.reply({**message('91', text=text), 'timestamp': int(now[0])}, cfg))
    assert 'affect_repair' in model.call_args.kwargs['response_schema']['properties']
    assert followup['reply'] == reply_text and model.await_count == 2
    assert p.affect.view(SCOPE)['states'][0]['preset'] == 'sad'
    assert not any(entry.get('summary') for entry in p.episodes.candidates(SCOPE))
    assert store.delivery(followup['id'], 'sending')
    assert store.delivery(followup['id'], delivery, '1091' if delivery == 'sent' else '', now=now[0])
    assert p.affect.view(SCOPE)['states'][0]['preset'] == expected
    summaries = [entry for entry in p.episodes.candidates(SCOPE) if entry.get('summary')]
    if expected == 'normal':
        entry, = summaries
        assert entry['id'] == followup['id'] and entry['summary_origin'] == 'clarification'
        assert entry['source_quote'] == CASUAL_EXPLANATION and CASUAL_EXPLANATION in entry['summary']
        assert EARLIER_MISREAD not in entry['summary']
        with closing(store.connect()) as db:
            correction=p.episodes.linked_clarifications(db,SCOPE,[initial['id']])[initial['id']]
            assert correction['id']==followup['id'] and correction['source_quote']==CASUAL_EXPLANATION
        p.episodes.change(SCOPE, 1, 'exclude', id=followup['id'], excluded=True)
        assert all(entry['id'] != followup['id'] for entry in p.episodes.candidates(SCOPE))
    else:
        assert not summaries


@pytest.mark.parametrize('quote,delivery',[('1090','sent'),('1090','failed'),('9999','sent')])
def test_quoted_calm_misread_can_save_a_confirmed_clarification(tmp_path,quote,delivery):
    p,store,model,_,cfg,now=ready(tmp_path)
    p.episodes.change(SCOPE,0,'configure',enabled=True,automatic=False,capture=True)
    model.return_value=mood_answer(EARLIER_MISREAD)
    initial=asyncio.run(p.reply({**message('90',text='行吧'),'timestamp':int(now[0])},cfg))
    assert store.delivery(initial['id'],'sending') and store.delivery(initial['id'],'sent','1090',now=now[0])
    now[0]+=86400
    repair={'earlier':EARLIER_MISREAD,'clarification':CASUAL_EXPLANATION} if quote=='1090' else None
    model.return_value=mood_answer('哦，那我慢慢讲。',preset='smile',repair=repair)
    incoming={**message('91',text=CASUAL_EXPLANATION),'reply_to':quote,'timestamp':int(now[0])}
    result=asyncio.run(p.reply(incoming,cfg))
    fields=model.call_args.kwargs['response_schema']['properties']
    assert ('affect_repair' in fields)==bool(repair) and 'episode_summary' not in fields
    assert result['reply']=='哦，那我慢慢讲。'
    assert not any(entry.get('summary') for entry in p.episodes.candidates(SCOPE))
    assert store.delivery(result['id'],'sending')
    assert store.delivery(result['id'],delivery,'1091' if delivery=='sent' else '',now=now[0])
    summaries=[entry for entry in p.episodes.candidates(SCOPE) if entry.get('summary')]
    if repair and delivery=='sent':
        entry,=summaries
        assert entry['summary_origin']=='clarification' and entry['source_quote']==CASUAL_EXPLANATION
        assert EARLIER_MISREAD not in entry['summary']
        assert p.affect.view(SCOPE)['states'][0]['preset']=='smile'
    else:
        assert not summaries


def test_group_clarification_can_clear_only_the_same_members_tension(tmp_path):
    g, p, model, _, _, cfg, _ = setup(tmp_path)
    p.affect.configure(GSCOPE, 0, True)

    async def group_answer(*args, response_schema, **kwargs):
        # Group replies include the optional fields offered by the current schema.
        value = dict.fromkeys(response_schema['required'])
        value.update(json.loads(model.return_value))
        return json.dumps(value, ensure_ascii=False)

    model.side_effect = group_answer
    model.return_value = mood_answer(EARLIER_MISREAD, preset='sad')
    initial = asyncio.run(g.reply(event('90', text='行吧'), cfg))
    assert g.store.delivery(initial['id'], 'sending') and g.store.delivery(initial['id'], 'sent', '1090', now=p.clock())

    model.return_value = mood_answer('你也刚跑完呀。')
    other = asyncio.run(g.reply(event('91', user_id='444444444', text=CASUAL_EXPLANATION), cfg))
    assert 'affect_repair' not in model.call_args.kwargs['response_schema']['properties']
    assert g.store.delivery(other['id'], 'sending') and g.store.delivery(other['id'], 'sent', '1091', now=p.clock())
    assert next(s for s in p.affect.view(GSCOPE)['states'] if s['member_id'] == PEER)['preset'] == 'sad'

    response = '原来是跑累了啊。那我慢慢讲。'
    model.return_value = mood_answer(response, repair={'earlier': EARLIER_MISREAD, 'clarification': CASUAL_EXPLANATION})
    followup = asyncio.run(g.reply(event('92', text=CASUAL_EXPLANATION), cfg))
    assert 'affect_repair' in model.call_args.kwargs['response_schema']['properties']
    assert followup['reply'] == response and model.await_count == 3
    assert g.store.delivery(followup['id'], 'sending') and g.store.delivery(followup['id'], 'sent', '1092', now=p.clock())
    assert next(s for s in p.affect.view(GSCOPE)['states'] if s['member_id'] == PEER)['preset'] == 'normal'
