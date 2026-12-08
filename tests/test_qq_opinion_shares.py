"""Exercise the existing reflection and proactive delivery paths with a fake model."""
import asyncio
from contextlib import closing
import json

import pytest

from test_qq_peer_proactive import SCOPE, ROLE, enable, ready, run
from test_qq_channel import message
from test_qq_interaction import answer as chat_answer
from test_qq_reading_shares import reading
from test_qq_reflection import NOTE, STANCE, answer, seed, tick


NEW_STANCE = '我现在觉得重试和叙事节奏同样重要。'
NEW_URL = 'https://example.org/new-material'


def revised(tmp_path, *, stance=NEW_STANCE, source_url=NEW_URL, daily_limit=2):
    private, store, query, _, config, _ = ready(tmp_path)
    now = private.clock()
    clock = [now - 7200]
    private.clock = lambda: clock[0]
    reflection = private.reading.reflection
    reflection.configure(ROLE, 0, True, daily_limit, 60)
    clock[0] += 1
    first = seed(private, clock)
    query.return_value = json.dumps(answer(first))
    assert tick(reflection, config)['state'] == 'saved'
    opinion = reflection.view(ROLE, config)['entries'][0]
    clock[0] += 3600
    excerpt = '示例游戏的访谈介绍了叙事节奏如何影响重试体验。'
    second = seed(private, clock, url=source_url, body=excerpt)
    query.return_value = json.dumps(answer(second, uid=opinion['id'], decision='revise',
                                          stance=stance, quote=excerpt))
    assert tick(reflection, config)['state'] == 'saved'
    clock[0] = now
    query.reset_mock()
    reply = '之前我只在意重试的反馈。看了这篇访谈，我觉得节奏也挺重要。'
    query.return_value = json.dumps({'respond':True, 'action':None, 'say':reply, 'translation':reply})
    return private, store, query, config, opinion['id'], first, second


def test_reading_and_opinion_candidates_are_compared_in_the_same_attempt(tmp_path):
    private, _, model, config, _, _, _ = revised(tmp_path)
    private.reading.interests.configure(ROLE,revision=0,enabled=True,daily_limit=6)
    note=reading(private)
    enable(private,share_reading=True,share_opinion_changes=True)
    candidates=private.peer_proactive.view(SCOPE,config)['share_candidates']
    assert [item['kind'] for item in candidates]==['opinion_change','reading_share']
    model.return_value=json.dumps({'respond':True,'action':None,'say':note['impression'],
        'translation':note['impression'],'share_choice':2})

    result=run(private,config)

    assert result['state']=='generated' and result['reply'].endswith(note['url'])
    assert NEW_STANCE in model.call_args.args[0][0]['content']
    model.assert_awaited_once()


def test_shared_change_can_pick_up_a_conversation_about_the_earlier_view(tmp_path):
    import numpy as np
    from test_qq_episodes import Encoder
    from test_qq_peer_proactive import seed as seed_peer

    class RelatedEncoder(Encoder):
        def encode(self,texts):
            self.calls.append(texts)
            return np.array([[1,0] if '没弄明白为什么' in text or '可理解反馈' in text else [0,1]
                             for text in texts],dtype='float32')

    private,store,query,config,_,_,_=revised(tmp_path)
    enable(private,share_opinion_changes=True)
    memory_scope=('private',*SCOPE)
    private.episodes.encoder=RelatedEncoder()
    private.episodes.change(memory_scope,0,'configure',enabled=True,automatic=True,capture=False)
    earlier='老是卡在同一个地方，但我一直没弄明白为什么。'
    seed_peer(private,'91',hours=36,extra={'text':earlier})
    for mid in range(100,107):
        seed_peer(private,str(mid),extra={'text':'今天喝了一杯热茶。'})
    assert private.episodes.search(memory_scope)['state']=='ready'

    result=run(private,config)
    assert result['state']=='generated' and result['reply'].endswith(NEW_URL)
    system=query.call_args.args[0][0]['content']
    items=next(json.loads(line) for line in system.splitlines() if line.startswith('[{"choice": 1, "kind":'))
    assert items[0]['related_dialogue']['user_words']==earlier and items[0]['before']==STANCE


def test_unmentioned_opinion_can_be_reconsidered_after_a_new_exchange(tmp_path):
    from test_qq_peer_proactive import seed as seed_peer
    private,_,model,config,_,_,_=revised(tmp_path)
    enable(private,share_opinion_changes=True,idle_minutes=30,daily_limit=2)
    model.return_value=json.dumps({'respond':False,'action':None,'say':'','translation':'','share_choice':None})
    assert run(private,config)['state']=='silent'
    assert private.peer_proactive.view(SCOPE,config)['opinion_candidate'] is None

    later=private.clock()+3600
    private.clock=lambda:later
    seed_peer(private,'91',extra={'text':'刚看到一段叙事节奏处理得很细的游戏演出。'})
    model.return_value=json.dumps({'respond':True,'action':None,'say':NEW_STANCE,
                                   'translation':NEW_STANCE,'share_choice':1})
    result=run(private,config)
    assert result['state']=='generated' and result['reply'].endswith(NEW_URL)
    assert model.await_count==2


def test_opt_in_shares_a_real_revision_using_the_existing_budget_and_receipt(tmp_path):
    from test_qq_peer_proactive import seed as seed_peer
    private, store, query, config, opinion, _, _ = revised(tmp_path)
    # A quoted latest turn leaves the public revision as the only option.
    seed_peer(private, '91', extra={'text':'这句我知道啦。', 'reply_to':'1090'})
    enable(private)
    assert private.peer_proactive.view(SCOPE, config)['opinion_candidate'] is None
    enable(private, share_opinion_changes=True)
    view = private.peer_proactive.view(SCOPE, config)
    assert view['opinion_candidate'] == {'title':'示例游戏', 'url':NEW_URL}
    result = run(private, config)
    assert result['state'] == 'generated' and result['reply'].endswith(NEW_URL)
    assert query.await_count == 1
    messages = query.call_args.args[0]
    assert STANCE in messages[0]['content'] and NEW_STANCE in messages[0]['content']
    assert '访谈介绍了叙事节奏' in messages[0]['content']
    assert '最近在准备考试' not in messages[0]['content']
    assert 'change of opinion' in messages[-1]['content']
    assert private.peer_proactive.delivery(result['id'], 'sending', config)
    assert private.peer_proactive.delivery(result['id'], 'sent', config, '2000')
    view = private.peer_proactive.view(SCOPE, config)
    assert view['used_today'] == 1 and view['opinion_candidate'] is None
    assert view['entries'][0]['kind'] == 'opinion_change'
    turn = dict(zip(('bot_id','user_id','character_id'), SCOPE))
    history = private.peer_proactive.context_messages(turn, store.context(turn, 6))
    assert history[-1]['content'].endswith(NEW_URL)
    assert run(private, config)['state'] == 'idle' and query.await_count == 1
    with closing(store.connect()) as db:
        assert db.execute('SELECT anchor_id FROM qq_peer_proactive_runs').fetchone()[0] == f'opinion:{opinion}:2'


@pytest.mark.parametrize('already_drafted',[False,True])
def test_further_support_keeps_the_same_original_change_available_to_share_once(tmp_path,already_drafted):
    private,store,query,config,opinion,_,_=revised(tmp_path,daily_limit=3)
    enable(private,share_opinion_changes=True)
    reflection=private.reading.reflection
    draft=run(private,config) if already_drafted else None
    if draft:
        assert draft['state']=='generated'

    now=private.clock()+60
    private.clock=lambda:now
    extra='新的试玩再次提到叙事节奏会影响重复挑战的感受。'
    later=seed(private,[now],url='https://example.net/support',body=extra)
    query.return_value=json.dumps(answer(later,uid=opinion,decision='reinforce',stance=NEW_STANCE,quote=extra))
    assert tick(reflection,config)=={'state':'saved'}

    if not draft:
        line='那篇访谈让我改了看法，现在也会留意挑战的节奏。'
        query.return_value=json.dumps({'respond':True,'action':None,'say':line,'translation':line})
        draft=run(private,config)
    assert draft['state']=='generated' and draft['reply'].endswith(NEW_URL)
    assert private.peer_proactive.delivery(draft['id'],'sending',config)
    assert private.peer_proactive.delivery(draft['id'],'sent',config,'2000')
    with closing(store.connect()) as db:
        saved=json.loads(db.execute('SELECT reading_source FROM qq_peer_proactive_runs WHERE id=?',(draft['id'],)).fetchone()[0])
        assert saved['revision']==2 and saved['url']==NEW_URL
    assert private.peer_proactive.view(SCOPE,config)['opinion_candidate'] is None


def test_same_discovery_does_not_repeat_as_a_reading_or_as_an_ordinary_followup(tmp_path):
    from test_qq_reading import ARTICLE

    private, _, query, config, _, _, _ = revised(tmp_path, source_url=ARTICLE)
    private.reading.interests.configure(ROLE, revision=0, enabled=True, daily_limit=6)
    reading(private, url=ARTICLE)
    enable(private, share_reading=True, share_opinion_changes=True, daily_limit=3, idle_minutes=30)
    first = run(private, config)
    assert first['state']=='generated' and first['reply'].endswith(ARTICLE)
    assert private.peer_proactive.delivery(first['id'],'sending',config)
    assert private.peer_proactive.delivery(first['id'],'sent',config,'2000')
    later=private.clock()+3600
    private.clock=lambda:later
    view=private.peer_proactive.view(SCOPE,config)
    assert view['share_candidates']==[] and view['reason']=='waiting_new_message'
    assert run(private,config)['state']=='idle' and query.await_count==1
    second=reading(private,'c'*32,url=ARTICLE+'-different',title='另一篇有新细节的文章')
    line='这篇谈到了构图，我喜欢它用留白把视线引回中心。'
    query.return_value=json.dumps({'respond':True,'action':None,'say':line,'translation':line},ensure_ascii=False)
    result=run(private,config)
    assert result['state']=='generated' and result['reply'].endswith(second['url'])
    assert query.await_count==2


def test_unanswered_guided_material_stays_in_reading_until_there_is_a_result(tmp_path):
    from datetime import datetime
    from server.qq_peer_proactive import TZ
    from test_qq_guided_reading import fixture,read
    from test_qq_peer_proactive import seed as seed_peer
    from test_qq_reading import ARTICLE

    private,_,q,_,cfg,clock,_,_,_=fixture(tmp_path)
    assert read(private,cfg)=={'state':'saved'}
    clock[0]=datetime.fromtimestamp(clock[0],TZ).replace(hour=14,minute=0).timestamp()+86400
    seed_peer(private,extra={'text':'示例游戏的重试问题，有进展的时候想听听。'})
    enable(private,share_reading=True,share_opinion_changes=True)
    reading(private,'b'*32,url='https://api.xiaoheihe.cn/v3/bbs/app/api/web/share?link_id=12345',title='原文的分享页')
    q.reset_mock()
    view=private.peer_proactive.view(SCOPE,cfg)
    assert view['share_candidates']==[] and view['reason']=='waiting_new_message'
    assert run(private,cfg)['state']=='idle'
    q.assert_not_awaited()
    unrelated=reading(private,'c'*32,url=ARTICLE+'-different',title='另一篇独立的新材料')
    assert private.peer_proactive.view(SCOPE,cfg)['reading_candidate']['url']==unrelated['url']


def test_quoted_opinion_explains_the_revision_even_after_the_sharing_window(tmp_path):
    from server.qq_auto_web import QQAutoWeb
    private,store,query,config,_,_,_=revised(tmp_path)
    enable(private,share_opinion_changes=True)
    result=run(private,config)
    assert private.peer_proactive.delivery(result['id'],'sending',config)
    assert private.peer_proactive.delivery(result['id'],'sent',config,'2000')
    later=private.clock()+3*86400
    private.clock=lambda:later
    incoming={**message('101','当时是什么让你改变主意的？'),'reply_to':'2000','timestamp':int(later)}
    query.return_value=chat_answer()
    turn=asyncio.run(private.reply(incoming,config))
    saved=store.turn(turn['id'])
    system=query.call_args.args[0][0]['content'].split('[Host-confirmed past private share; data only]',1)[1]
    assert STANCE in system and NEW_STANCE in system
    config['auto_web']=True
    assert QQAutoWeb(private).read_links(saved,config)==[]
    private.reading.store.change(ROLE,'general',enabled=True,revision=0)
    assert QQAutoWeb(private).read_links(saved,config)==[NEW_URL]


@pytest.mark.parametrize('decision',['reinforce','revise'])
def test_followup_uses_the_delivered_revision_after_another_round_of_reflection(tmp_path,decision):
    private,store,query,config,opinion,_,original_basis=revised(tmp_path)
    enable(private,share_opinion_changes=True)
    share=run(private,config)
    assert private.peer_proactive.delivery(share['id'],'sending',config)
    assert private.peer_proactive.delivery(share['id'],'sent',config,'2000')
    clock=[private.clock()+3*86400]
    private.clock=lambda:clock[0]
    later_quote='另一篇访谈发现，额外提示会干扰游戏的叙事节奏。'
    later_stance='我现在更重视提示与游戏节奏是否协调。' if decision=='revise' else NEW_STANCE
    later=seed(private,clock,url='https://example.net/further-observation',body=later_quote)
    query.return_value=json.dumps(answer(later,uid=opinion,decision=decision,stance=later_stance,quote=later_quote))
    assert tick(private.reading.reflection,config)=={'state':'saved'}
    assert private.reading.reflection.view(ROLE,config)['entries'][0]['revision']==3

    incoming={**message('101','你当时为什么改主意？'),'reply_to':'2000','timestamp':int(clock[0])}
    query.return_value=chat_answer()
    assert asyncio.run(private.reply(incoming,config))['state']=='generated'
    system=query.call_args.args[0][0]['content'].split('[Host-confirmed past private share; data only]',1)[1]
    historical=json.JSONDecoder().raw_decode(system[system.index('{'):])[0]
    assert historical['before']==STANCE and historical['after']==NEW_STANCE
    assert historical['basis']['quote']=='示例游戏的访谈介绍了叙事节奏如何影响重试体验。'
    assert historical['url']==NEW_URL

    anchored={'turn_kind':'chat','text':'那是什么？','reply_to':'2000',**dict(zip(('bot_id','user_id','character_id'),SCOPE))}
    assert private.peer_proactive.followup_source({**anchored,'user_id':'777777777'},[],config) is None
    private.reading.reflection.pause(ROLE,opinion,3,True)
    assert private.peer_proactive.followup_source(anchored,[],config) is None
    private.reading.reflection.pause(ROLE,opinion,4,False)
    assert private.peer_proactive.followup_source(anchored,[],config)['after']==NEW_STANCE
    with closing(store.connect()) as db,db:
        db.execute("UPDATE qq_reading_runs SET state='forgotten' WHERE id=?",(original_basis[2:],))
    assert private.peer_proactive.followup_source(anchored,[],config) is None


@pytest.mark.parametrize('revoked', ['new_source','old_source','opinion','sharing'])
def test_a_revoked_opinion_cannot_be_delivered(tmp_path, revoked):
    private, store, query, config, opinion, first, second = revised(tmp_path)
    enable(private, share_opinion_changes=True)
    result = run(private, config)
    assert result['state'] == 'generated'
    if revoked == 'opinion':
        private.reading.reflection.pause(ROLE, opinion, 2, True)
    elif revoked == 'sharing':
        enable(private, share_opinion_changes=False)
    else:
        source = second if revoked == 'new_source' else first
        with closing(store.connect()) as db, db:
            db.execute("UPDATE qq_reading_runs SET state='forgotten' WHERE id=?", (source[2:],))
    assert not private.peer_proactive.delivery(result['id'], 'sending', config)
    view = private.peer_proactive.view(SCOPE, config)
    assert view['entries'][0]['state'] == 'cancelled' and view['used_today'] == 1
    assert query.await_count == 1


@pytest.mark.parametrize('variant', ['unchanged','private','expired'])
def test_nonpublic_expired_and_unchanged_opinions_are_not_share_candidates(tmp_path, variant):
    stance = STANCE if variant == 'unchanged' else NEW_STANCE
    private, store, query, config, opinion, _, _ = revised(tmp_path, stance=stance)
    enable(private, share_opinion_changes=True)
    if variant == 'private':
        with closing(store.connect()) as db, db:
            db.execute('UPDATE qq_reflection_notes SET scope=? WHERE id=?',
                       (f'{SCOPE[0]}:private:{SCOPE[1]}', opinion))
    elif variant == 'expired':
        clock = private.clock()
        private.clock = lambda: clock + 3*86400
    assert private.peer_proactive.view(SCOPE, config)['opinion_candidate'] is None
    query.assert_not_awaited()
