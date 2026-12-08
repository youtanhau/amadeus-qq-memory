import asyncio
import json
from contextlib import closing
from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from server.qq_character_projects import REFERENCE, head, recorded_project_share
from server.qq_peer_proactive import DEFAULTS as CONTACT_DEFAULTS, TZ
from server.qq_reading import subscription_queries
from server.qq_reflection import QQReflection
from test_qq_channel import BOT, PEER, message
from test_qq_reading import ARTICLE, due, page, subscription
from test_qq_reflection import ROLE, SCOPE, answer, scoped_seed, setup, tick


EPISODE_SCOPE = ('private', BOT, PEER, ROLE)
GOAL = '整理真正帮到魂类新手的入门材料'
REASON = '第一次接触的人很难从老玩家的攻略看出该练什么。'
USER_TEXT = '有些魂类攻略越看越不懂，连新手为什么卡住都没说。'
OWN_WORDS = '我想攒几篇真正讲清楚新手卡在哪里的攻略。'


def prepare(tmp_path):
    private, ledger, query, _, config, clock, reflection = setup(tmp_path)
    private.episodes.change(EPISODE_SCOPE, 0, 'configure', enabled=True, automatic=False, capture=True)
    return private, ledger, query, config, clock, reflection


def propose(decision='start', **changes):
    return {'decision': decision, 'goal': GOAL, 'reason': REASON, 'progress': '刚有整理的想法。',
            'source_quote': USER_TEXT, 'own_words': OWN_WORDS, **changes}


def say(private, query, config, clock, mid, *, text=USER_TEXT, words=OWN_WORDS, proposal=None, peer=PEER, reply_to='',
        project_conversation=None, episode_summary=None):
    def answer(_messages, *, response_schema, **_options):
        reply = dict.fromkeys(response_schema['required'])
        reply.update(say=words, translation=words)
        if proposal is not None:
            assert 'project_update' in reply
            reply['project_update'] = proposal
        if project_conversation is not None:
            assert 'project_conversation' in reply
            reply['project_conversation'] = project_conversation
        if episode_summary:
            assert 'episode_summary' in reply
            reply['episode_summary'] = {'summary': episode_summary, 'quote': episode_summary}
        return json.dumps(reply, ensure_ascii=False)
    query.side_effect = answer
    event = {**message(mid, text=text), 'user_id': peer, 'timestamp': int(clock[0]), 'reply_to': reply_to}
    result = asyncio.run(private.reply(event, config))
    assert result['state'] == 'generated' and result['reply'] == words
    return result['id']


def deliver(ledger, turn_id, clock, state='sent', receipt='300'):
    assert ledger.delivery(turn_id, 'sending')
    assert ledger.delivery(turn_id, state, receipt if state == 'sent' else '', now=clock[0])


def current(ledger):
    with closing(ledger.connect()) as db:
        row = head(db, ROLE, SCOPE)
        return dict(row) if row else None


def test_project_survives_days_and_reading_can_change_its_direction(tmp_path, monkeypatch):
    private, ledger, query, config, clock, reflection = prepare(tmp_path)
    turn_id = say(private, query, config, clock, '100', proposal=propose())
    assert current(ledger) is None
    deliver(ledger, turn_id, clock)
    assert current(ledger)['motivation'] == REASON

    clock[0] += 12 * 86400
    reflection = QQReflection(private.reading)
    private.reading.reflection = reflection
    quote = '把练习分成看起手、找出手时机，比按游戏列攻略更管用。'
    revised_goal = '按新手卡住的问题整理入门材料'
    source_id = scoped_seed(private, clock, config, body=quote)

    def reflect(messages, *, response_schema, **_options):
        assert 'project_update' in response_schema['properties']
        assert json.loads(messages[-1]['content'])['your_project']['goal'] == GOAL
        return json.dumps({'updates': [], 'project_update': {
            'decision': 'revise', 'goal': revised_goal, 'reason': quote,
            'progress': '读到一篇按具体练习拆解问题的材料，改用问题分组。',
            'source_quote': quote, 'source_id': source_id, 'conclusion': None}}, ensure_ascii=False)

    query.side_effect = reflect
    assert tick(reflection, config) == {'state': 'saved'}
    assert private.usage.view(feature='reflection')['totals']['calls'] == 1
    project = current(ledger)
    assert (project['goal'], project['motivation'], project['source_id'], project['revision']) == (
        revised_goal, REASON, source_id, 2)

    text = '现在那份入门推荐打算怎么整理？'
    words = '我想先按新手遇到的问题分，最先补怎么读招。'
    turn_id = say(private, query, config, clock, '102', text=text, words=words, proposal=propose(
        'advance', goal=revised_goal, source_quote=text, own_words=words,
        reason='读招是目前最适合先说明白的部分。', progress='决定把读招列为第一项。'))
    assert revised_goal in query.call_args.args[0][0]['content']
    deliver(ledger, turn_id, clock)
    assert current(ledger)['progress'] == '决定把读招列为第一项。'

    text = '那我们今天改聊别的？'
    say(private, query, config, clock, '103', text=text, words='行，今天想聊什么？')
    assert current(ledger)['revision'] == 3 and query.await_count == 4
    monkeypatch.setattr('server.qq_character_projects.PROJECT_HISTORY_PAGE', 2)
    projects = reflection.projects
    first = projects.view(EPISODE_SCOPE, config, project=1)
    assert [entry['decision'] for entry in first['steps']] == ['advance', 'revise']
    assert first['steps'][1]['evidence']['quote'] == quote
    second = projects.view(EPISODE_SCOPE, config, project=1, before=first['next_before'])
    assert [entry['decision'] for entry in second['steps']] == ['start'] and second['next_before'] is None
    with pytest.raises(HTTPException, match='404'):
        projects.view(EPISODE_SCOPE, config, project=1, before=9999)
    assert query.await_count == 4


def test_only_confirmed_character_decisions_change_the_project(tmp_path):
    private, ledger, query, config, clock, reflection = prepare(tmp_path)
    forged = say(private, query, config, clock, '100', words='这种攻略确实不好读。', proposal=propose())
    deliver(ledger, forged, clock)
    uncertain = say(private, query, config, clock, '101', proposal=propose())
    deliver(ledger, uncertain, clock, state='uncertain')
    assert current(ledger) is None

    turn_id = say(private, query, config, clock, '102', proposal=propose())
    deliver(ledger, turn_id, clock)
    second = say(private, query, config, clock, '103', proposal=propose(goal='另一件事'))
    deliver(ledger, second, clock)
    assert current(ledger)['goal'] == GOAL and current(ledger)['revision'] == 1

    words = '这件事我想先放一放。'
    drop = say(private, query, config, clock, '104', words=words, proposal=propose(
        'set_aside', own_words=words, reason='现在还没有足够合适的材料。'))
    deliver(ledger, drop, clock)
    assert current(ledger)['decision'] == 'set_aside'
    fresh_words = '我更想收集几篇讲怪物设计的访谈。'
    fresh = say(private, query, config, clock, '105', words=fresh_words,
                proposal=propose(goal='收集怪物设计访谈', own_words=fresh_words))
    deliver(ledger, fresh, clock)
    assert current(ledger)['goal'] == '收集怪物设计访谈'


def test_reading_and_recall_respect_the_origin_conversation_and_exclusion(tmp_path):
    private, ledger, query, config, clock, reflection = prepare(tmp_path)
    turn_id = say(private, query, config, clock, '100', proposal=propose())
    deliver(ledger, turn_id, clock)
    other = '111111111'
    config['allowed_users'].append(other)
    private.episodes.change(('private', BOT, other, ROLE), 0, 'configure', enabled=True, automatic=False, capture=True)
    say(private, query, config, clock, '101', peer=other)
    assert GOAL not in query.call_args.args[0][0]['content']

    scoped_seed(private, clock, config, peer=other)
    query.side_effect = None
    query.return_value = json.dumps({'updates': []})
    assert tick(reflection, config) == {'state': 'saved'}
    assert json.loads(query.call_args.args[0][-1]['content'])['your_project'] is None
    assert GOAL not in query.call_args.args[0][-1]['content']

    with closing(ledger.connect()) as db, db:
        db.execute('INSERT INTO qq_episode_exclusions(kind,bot_id,target_id,character_id,turn_id,created_at) VALUES(?,?,?,?,?,?)',
                   (*EPISODE_SCOPE, turn_id, clock[0]))
    say(private, query, config, clock, '103')
    assert GOAL not in query.call_args.args[0][0]['content']


@pytest.mark.parametrize('outcome', ['useful', 'unrelated', 'unverified_quote', 'permission_changed', 'unconfirmed',
                                     'cadence_changed', 'retargeted'])
def test_project_uses_one_existing_reading_slot_and_keeps_the_focus_private(tmp_path, outcome):
    private, ledger, query, config, clock, reflection = prepare(tmp_path)
    reading = private.reading
    sub = subscription(reading.store, query='魂类攻略')
    focus = '找能解释新手怎么看起手的材料'
    turn_id = say(private, query, config, clock, '100',
                  proposal=propose(next_read={'subscription_id': sub['id'], 'focus': focus}))
    assert current(ledger) is None
    deliver(ledger, turn_id, clock, state='uncertain' if outcome == 'unconfirmed' else 'sent')
    assert reading.store.view(ROLE)['entries'] == []
    search_topic = '魂类攻略'
    if outcome in ('cadence_changed', 'retargeted'):
        if outcome == 'retargeted':
            search_topic = '机甲游戏'
        sub = subscription(reading.store, id=sub['id'], revision=sub['revision'], query=search_topic,
                           interval_minutes=90, daily_limit=1)
        shown = reflection.projects.view(EPISODE_SCOPE,config)['projects'][0]
        assert ('planned_reading' in shown) == (outcome == 'cadence_changed')

    passage = '先看敌人抬肩的动作，再决定要不要翻滚。'
    candidates = [{'url': ARTICLE, 'title': '新手怎么看起手，两个练习建议'}]
    if outcome == 'useful':
        candidates.insert(0, {'url': 'https://www.xiaoheihe.cn/app/bbs/link/99999', 'title': '新的武器排行'})
    private.web.lookup = AsyncMock(return_value={'state': 'ready', 'sources': candidates, 'details': {'provider':'exa'}})
    reading.lookup_subscription = AsyncMock(wraps=reading.lookup_subscription)
    reading.reader.read = AsyncMock(return_value=page(text='魂类游戏练习建议。'+passage))
    private_read = outcome not in ('unconfirmed', 'retargeted')

    def reflect(messages, *, response_schema, **_options):
        prompt = messages[0]['content']
        assert (focus in prompt) == private_read
        assert USER_TEXT not in prompt
        reply = dict.fromkeys(response_schema['required'])
        if not private_read:
            reply.update(say='起手的例子值得看。', translation='起手的例子值得看。')
        assert ('project_update' in reply) == private_read
        if outcome in ('useful', 'unverified_quote', 'permission_changed'):
            reply['project_update'] = {
                'goal': GOAL, 'decision': 'advance', 'next_read': None, 'conclusion': None,
                'reason': '它给了练读招时可以观察的具体动作。',
                'progress': '找到一篇有具体读招示例的攻略。',
                'source_quote': '这句话只出现在模型回复里。' if outcome == 'unverified_quote' else passage,
            }
        if outcome == 'permission_changed':
            config['allowed_users'].clear()
        return json.dumps(reply, ensure_ascii=False)

    query.side_effect = reflect
    due(reading.store, sub['id'], clock[0])
    assert asyncio.run(reading.tick(config)) == {'state': 'cancelled' if outcome == 'permission_changed' else 'saved'}
    reading.lookup_subscription.assert_awaited_once_with(subscription_queries(search_topic, 'heybox'))
    if outcome == 'useful':
        assert reading.reader.read.await_args.args[0] == ARTICLE
    (entry,) = reading.store.view(ROLE)['entries']
    assert entry['model_claimed'] == 1
    assert entry['scope'] == (SCOPE if private_read else '')
    assert entry['knowledge'] == (passage if outcome == 'useful' else '')
    if private_read:
        diagnostics = json.loads(entry['diagnostics'])
        actual, = diagnostics['searches']
        assert actual['provider'] == 'exa' and actual['query'] == subscription_queries('魂类攻略', 'heybox')[0]
        assert focus not in entry['diagnostics']
        assert ARTICLE not in reading.store.reference(ROLE)
        with closing(ledger.connect()) as db:
            assert reflection.source(db, ROLE, 'r:'+entry['id'], config) is None
        project = current(ledger)
        assert project['revision'] == (2 if outcome == 'useful' else 1)
        if outcome == 'useful':
            assert project['source_id'] == 'p:'+entry['id']
            say(private, query, config, clock, '101', text='你找的那篇攻略讲了什么？')
            prompt = query.call_args.args[0][0]['content']
            assert passage in prompt and ARTICLE in prompt
    else:
        if outcome == 'retargeted':
            assert current(ledger)['decision'] == 'start' and not current(ledger)['read_run_id']
        else:
            assert current(ledger) is None
        assert ARTICLE in reading.store.reference(ROLE)
    assert private.usage.view(feature='reading')['totals']['calls'] == 1
    if outcome == 'unrelated':
        say(private, query, config, clock, '101', text='那次找入门攻略有发现吗？')
        prompt = query.call_args.args[0][0]['content']
        assert focus in prompt and 'material_checked_without_a_new_finding' in prompt
        reading.lookup_subscription.return_value = {'state': 'empty', 'sources': []}
        clock[0] += 3600
        assert asyncio.run(reading.tick(config)) == {'state': 'no_new'}
        assert reading.store.view(ROLE)['entries'][0]['scope'] == ''
        assert private.usage.view(feature='reading')['totals']['calls'] == 1


@pytest.mark.parametrize('phase', ['discovery', 'page', 'feed', 'model', 'disabled'])
def test_a_new_friend_message_defers_only_unstarted_project_reading(tmp_path, phase):
    from server.qq_character_projects import SCHEDULED_CONTRACT

    private, ledger, query, config, clock, _ = prepare(tmp_path)
    reading = private.reading
    feed_options = {'platform': 'rss', 'feed_url': 'https://example.com/feed.xml'} if phase == 'feed' else {}
    sub = subscription(reading.store, query='魂类攻略', **feed_options)
    focus = '新手怎么看出攻击起手？'
    opened = say(private, query, config, clock, '100', proposal=propose(
        next_read={'subscription_id': sub['id'], 'focus': focus}))
    deliver(ledger, opened, clock)
    passage = '攻击开始前会先抬肩。'
    can_defer = phase in ('discovery', 'page', 'feed')

    async def run():
        working, release = asyncio.Event(), asyncio.Event()

        async def wait_at(step):
            if (step == phase or step == 'discovery' and phase == 'disabled') and not working.is_set():
                working.set()
                await release.wait()

        async def lookup(_queries):
            await wait_at('discovery')
            return {'state': 'ready', 'sources': [{'url': ARTICLE}]}

        async def read_article(*_args, **_options):
            await wait_at('page')
            return page(text=passage)

        async def read_feed(*_args, **_options):
            await wait_at('feed')
            return page(text=passage), ''

        async def respond(messages, *, response_schema, **_options):
            if SCHEDULED_CONTRACT not in messages[0]['content']:
                words = '嗯，你说。'
                return json.dumps({**dict.fromkeys(response_schema['required']), 'say': words, 'translation': words})
            await wait_at('model')
            assert focus in messages[0]['content']
            return json.dumps({'project_update': {'decision': 'advance', 'goal': GOAL,
                'reason': '找到了起手的线索。', 'progress': '先练习看怪物抬肩。', 'source_quote': passage,
                'next_read': None, 'conclusion': None}}, ensure_ascii=False)

        reading.lookup_subscription = AsyncMock(side_effect=lookup)
        reading.reader.read = AsyncMock(side_effect=read_article)
        if phase == 'feed':
            reading.read_feed = AsyncMock(side_effect=read_feed)
        query.side_effect = respond
        due(reading.store, sub['id'], clock[0])
        job = asyncio.create_task(reading.tick(config))
        await asyncio.wait_for(working.wait(), timeout=5)
        clock[0] += 10
        try:
            if phase == 'disabled':
                subscription(reading.store,id=sub['id'],revision=sub['revision'],query='魂类攻略',enabled=False)
            turn = await private.reply({**message('101', '我回来了，有件别的事想说。'), 'timestamp': int(clock[0])}, config)
            assert turn['state'] == 'generated'
            deliver(ledger, turn['id'], clock, receipt='1101')
            outcome = await asyncio.wait_for(job, timeout=5)
        finally:
            release.set()
        assert outcome == {'state': 'yielded' if can_defer else 'cancelled'}
        attempt, = reading.store.view(ROLE)['entries']
        assert attempt['model_claimed'] == int(phase == 'model')
        assert current(ledger)['read_run_id'] == ('' if can_defer else attempt['id'])
        if can_defer:
            assert await reading.tick(config) == {'state': 'idle'}
            clock[0] += 86400
            assert await reading.tick(config) == {'state': 'saved'}
            assert current(ledger)['progress'] == '先练习看怪物抬肩。'
            attempts = reading.read_feed if phase == 'feed' else reading.lookup_subscription
            assert attempts.await_count == 2
        if phase == 'disabled':
            clock[0] += 86400
            assert await reading.tick(config) == {'state': 'idle'}

    asyncio.run(run())


def test_project_answers_from_multiple_readings_and_rechecks_removed_material(tmp_path):
    private, ledger, query, config, clock, _ = prepare(tmp_path)
    reading = private.reading
    sub = subscription(reading.store, query='魂类攻略')
    first_plan = {'subscription_id': sub['id'], 'focus': '新手怎么观察怪物起手'}
    turn_id = say(private, query, config, clock, '100', proposal=propose(next_read=first_plan))
    deliver(ledger, turn_id, clock)

    def read_finding(url, quote, takeaway, goal=GOAL):
        reading.lookup_subscription = AsyncMock(return_value={'state': 'ready', 'sources': [{'url': url}]})
        reading.reader.read = AsyncMock(return_value=page(url, title=takeaway, text=quote))
        query.side_effect = None
        query.return_value = json.dumps({'project_update': {
            'goal': goal, 'decision': 'advance', 'next_read': None, 'conclusion': None,
            'reason': '材料给了一个实际可练的动作。', 'progress': takeaway, 'source_quote': quote,
        }}, ensure_ascii=False)
        due(reading.store, sub['id'], clock[0])
        assert asyncio.run(reading.tick(config)) == {'state': 'saved'}
        return current(ledger)['source_id'][2:]

    first_quote = '先看肩膀有没有抬起来，再决定躲不躲。'
    first_id = read_finding(ARTICLE, first_quote, '找到一个观察攻击起手的例子。')
    clock[0] += 86400
    revised_goal = '按新手能动手练的问题整理攻略'
    reason = '比起按游戏分，先练一种具体动作更容易用上。'
    text = '要不要换成按练习问题来整理？'
    words = '我想按练习问题来分，先练看起手，再练找反击空档。'
    turn_id = say(private, query, config, clock, '101', text=text, words=words, proposal=propose(
        'revise', goal=revised_goal, reason=reason, progress='确定按练习问题分组。',
        source_quote=text, own_words=words,
        next_read={'subscription_id': sub['id'], 'focus': '怎么发现可以反击的空档'}))
    deliver(ledger, turn_id, clock)

    second_url = 'https://www.xiaoheihe.cn/app/bbs/link/12346'
    second_quote = '看完一整套连招，等最后一击收势再上前反打。'
    read_finding(second_url, second_quote, '找到一个观察反击空档的例子。', revised_goal)
    clock[0] += 86400
    ask = '你找到的攻略现在能先告诉我哪几条？'
    reply = '先看肩膀读起手。想反击的话，得等最后一击收势。'
    before = query.await_count
    say(private, query, config, clock, '102', text=ask, words=reply)
    assert query.await_count == before + 1
    prompt = query.call_args.args[0][0]['content']
    context = json.JSONDecoder().raw_decode(prompt.split(REFERENCE, 1)[1])[0]
    assert context['initial_goal'] == GOAL and context['goal'] == revised_goal
    assert context['changes_of_direction'][0]['reason'] == reason
    assert [(item['url'], item['quote']) for item in context['findings']] == [
        (ARTICLE, first_quote), (second_url, second_quote),
    ]
    assert context['findings'][0]['order'] < context['changes_of_direction'][0]['order'] < context['findings'][1]['order']

    def after_removal(_messages, *, response_schema, **_options):
        reading.store.change(ROLE, 'remove_note', id=first_id)
        fields = dict.fromkeys(response_schema['required'])
        fields.update(say=reply, translation=reply)
        return json.dumps(fields, ensure_ascii=False)

    query.side_effect = after_removal
    event = {**message('103', text=ask), 'timestamp': int(clock[0])}
    result = asyncio.run(private.reply(event, config))
    assert result['state'] == 'cancelled' and result['reply'] == ''
    say(private, query, config, clock, '104', text=ask, words='我得再核对一下手头的资料。')
    system = query.call_args.args[0][0]['content']
    assert first_quote not in system
    assert json.JSONDecoder().raw_decode(system.split(REFERENCE, 1)[1])[0] is None


@pytest.mark.parametrize('second_decision', ['advance', 'finish', 'set_aside'])
def test_reading_can_choose_its_next_question_then_draw_a_conclusion_without_a_new_chat(tmp_path, second_decision):
    private, ledger, query, config, clock, _ = prepare(tmp_path)
    reading = private.reading
    sub = subscription(reading.store, query='魂类攻略')
    first_focus, next_focus = '怎么观察敌人起手', '长连招结束后有哪些反击空档'
    opened = say(private, query, config, clock, '100',
                 proposal=propose(next_read={'subscription_id': sub['id'], 'focus': first_focus}))
    deliver(ledger, opened, clock)
    first_quote = '抬肩以后，攻击方向就基本定了。'
    second_quote = '等敌人收刀再出手，重武器也能赶上。'
    next_goal = '按怪物动作判断什么时候躲、什么时候反击'
    second_url = ARTICLE + '2'
    reading.lookup_subscription = AsyncMock(side_effect=[
        {'state': 'ready', 'sources': [{'url': ARTICLE}]},
        {'state': 'ready', 'sources': [{'url': second_url}]},
    ])
    reading.reader.read = AsyncMock(side_effect=[page(text=first_quote), page(second_url, text=second_quote)])

    def advance(messages, **_options):
        assert first_focus in messages[0]['content']
        return json.dumps({'project_update': {'decision': 'revise', 'goal': next_goal,
            'reason': '这篇把实战练习变成了观察动作。', 'progress': '先确认了怎么看起手。', 'source_quote': first_quote,
            'next_read': {'subscription_id': sub['id'], 'focus': next_focus}, 'conclusion': None}}, ensure_ascii=False)

    query.side_effect = advance
    due(reading.store, sub['id'], clock[0])
    assert asyncio.run(reading.tick(config)) == {'state': 'saved'}
    assert json.loads(current(ledger)['next_read'])['focus'] == next_focus

    written = '我会把练习拆成两步。先看抬肩判断方向，再等敌人收刀找反击时机。'

    def conclude(messages, **_options):
        prompt = messages[0]['content']
        assert next_focus in prompt and first_quote in prompt and next_goal in prompt
        return json.dumps({'project_update': {'decision': second_decision, 'goal': next_goal,
            'reason': '这一篇给出了接起手后如何反击的例子。', 'progress': '补上了收刀后的反击时机。',
            'source_quote': second_quote,
            'next_read': {'subscription_id': sub['id'], 'focus': '怎么观察 敌人起手？'}, 'conclusion': written}}, ensure_ascii=False)

    clock[0] += 86400
    query.side_effect = conclude
    due(reading.store, sub['id'], clock[0])
    assert asyncio.run(reading.tick(config)) == {'state': 'saved'}
    project = current(ledger)
    assert project['revision'] == 3 and project['decision'] == second_decision and project['goal'] == next_goal
    assert project['next_read'] == 'null' and not project['result_excerpt']
    assert project['written_conclusion'] == (written if second_decision == 'finish' else '')
    assert [call.args for call in reading.lookup_subscription.await_args_list] == [
        (subscription_queries('魂类攻略', 'heybox'),),
        (subscription_queries('魂类攻略', 'heybox'),),
    ]
    assert private.usage.view(feature='reading')['totals']['calls'] == 2
    if second_decision == 'finish':
        ask = '你最后想出来的东西，现在说说？'
        spoken = '整理好了。' + written
        uid = say(private, query, config, clock, '101', text=ask, words=spoken, proposal=propose(
            'present', goal=next_goal, progress='给出练习思路。', source_quote=ask, own_words=spoken, result_excerpt=written))
        context = json.JSONDecoder().raw_decode(query.call_args.args[0][0]['content'].split(REFERENCE, 1)[1])[0]
        assert context['written_conclusion']['text'] == written and 'last_completed_result' not in context
        deliver(ledger, uid, clock)
        say(private, query, config, clock, '102', text='刚刚那个结论能再说一遍吗？', words=written)
        context = json.JSONDecoder().raw_decode(query.call_args.args[0][0]['content'].split(REFERENCE, 1)[1])[0]
        assert context['last_completed_result']['text'] == written and 'written_conclusion' not in context
        assert 'conclusion_history' not in context  # Presenting an existing conclusion didn't change it.


def test_quoted_result_keeps_the_basis_of_a_version_outside_the_recent_history(tmp_path):
    private, ledger, _, _, clock, reflection = prepare(tmp_path)
    history = []
    for number in range(1, 7):
        at = clock[0] + 86400 * number
        row = {'revision': number, 'created_at': at, 'restored_at': at, 'result_excerpt': '',
               'written_conclusion': f'第{number}次读完后写下的看法。', 'reason': f'第{number}份材料给的理由。',
               'evidence_quote': f'第{number}份资料的原话。',
               'archived_share': json.dumps({'receipt': str(200+number), 'reply': f'当时实际发出去的第{number}句。',
                                             'sent_at': at+60})}
        source = {'title': f'第{number}次阅读', 'kind': 'article', 'quote': row['evidence_quote']}
        history.append((row, source))
    with closing(ledger.connect()) as db:
        projects = reflection.projects
        overview = projects.conclusion_history(db, ROLE, SCOPE, history)
        _, deliveries = projects.conclusion_versions(db, ROLE, SCOPE, history)
    assert 2 not in {item['order'] for item in overview}
    assert deliveries[2]['basis']['quote'] == '第2份资料的原话。'
    assert deliveries[2]['said_to_user'] == '当时实际发出去的第2句。'


@pytest.mark.parametrize('outcome', ['revised', 'already_told', 'unchanged', 'same_passage', 'held', 'no_material',
                                     'withdraw_prior_reading', 'withdraw_prior_after_delivery', 'withdraw_project_origin'])
def test_a_first_conclusion_can_use_one_subscription_slot_to_check_itself(tmp_path, outcome):
    private, ledger, query, config, clock, reflection = prepare(tmp_path)
    reading = private.reading
    sub = subscription(reading.store, query='魂类攻略')
    opened = say(private, query, config, clock, '100', proposal=propose(
        next_read={'subscription_id': sub['id'], 'focus': '怎么观察敌人起手'}))
    deliver(ledger, opened, clock)

    first_quote = '固定连段可以通过计数提前认出收势。'
    new_url = ARTICLE + '2'
    focus = '找同一起手接出不同招数的实际例子'
    first_conclusion = '我会先教新手数完连段，再练找反击空当。'
    reading.lookup_subscription = AsyncMock(return_value={'state': 'ready', 'sources': [{'url': ARTICLE}]})
    reading.reader.read = AsyncMock(return_value=page(text=first_quote))
    query.side_effect = None
    query.return_value = json.dumps({'project_update': {
        'goal': GOAL, 'decision': 'finish', 'reason': '先给固定连段一个可以练习的办法。',
        'progress': '写下数完连段再找反击时机的建议。', 'source_quote': first_quote,
        'conclusion': first_conclusion, 'next_read': {'subscription_id': sub['id'], 'focus': focus},
    }}, ensure_ascii=False)
    due(reading.store, sub['id'], clock[0])
    assert asyncio.run(reading.tick(config)) == {'state': 'saved'}
    assert current(ledger)['written_conclusion'] == first_conclusion
    first_reading = current(ledger)['source_id'].removeprefix('p:')
    assert reflection.projects.view(EPISODE_SCOPE, config)['projects'][0]['planned_reading'] == focus

    clock[0] += 86400
    if outcome in ('already_told', 'held', 'withdraw_prior_after_delivery'):
        question = '你觉得现在可以怎么练？'
        result_bubble = '我刚理出一个办法。' + first_conclusion
        other_bubble = '啊，窗外下雨了。' if outcome == 'already_told' else ''
        words = result_bubble + other_bubble
        presented = say(private, query, config, clock, '101', text=question, words=words,
                        proposal=propose('present', own_words=words, source_quote=question,
                                         result_excerpt=first_conclusion, next_read=None))
        if other_bubble:
            assert ledger.delivery(presented, 'sending')
            assert ledger.delivery(presented, 'sent', '701', now=clock[0], message_ids=['702'],
                                   message_parts=[result_bubble, other_bubble])
            say(private, query, config, clock, '111', text='你当时怎么得出这句的？', reply_to='701')
            quoted = json.JSONDecoder().raw_decode(query.call_args.args[0][0]['content'].split(REFERENCE,1)[1])[0]
            assert quoted['quoted_conclusion']['basis']['quote'] == first_quote
            assert quoted['quoted_conclusion']['conclusion'] == first_conclusion
            assert quoted['quoted_project_words'] == first_conclusion
            say(private, query, config, clock, '112', text='记得把窗关上。', reply_to='702')
            assert REFERENCE not in query.call_args.args[0][0]['content']
        else:
            deliver(ledger, presented, clock, receipt='701')
        assert json.loads(current(ledger)['next_read'])['focus'] == focus

    if outcome == 'held':
        text = '这个话题先放放。'
        ack = say(private, query, config, clock, '102', text=text, words='好，先放放。', reply_to='701',
                  project_conversation={'action': 'hold', 'quote': text, 'condition': '', 'author': '', 'subject': ''})
        deliver(ledger, ack, clock)

    if outcome in ('held', 'no_material'):
        reading.lookup_subscription.return_value = {'state': 'empty', 'sources': []}
        query.reset_mock()
        due(reading.store, sub['id'], clock[0])
        assert asyncio.run(reading.tick(config)) == {'state': 'no_new'}
        query.assert_not_awaited()
        latest = reading.store.view(ROLE)['entries'][0]
        assert latest['scope'] == ('' if outcome == 'held' else SCOPE)
        assert bool(current(ledger)['read_run_id']) == (outcome == 'no_material')
        if outcome == 'no_material':
            return
        clock[0] += 86400
        text = '这个话题可以接着聊了。'
        ack = say(private, query, config, clock, '103', text=text, words='好，那我们接着聊。', reply_to='701',
                  project_conversation={'action': 'resume', 'quote': text, 'condition': '', 'author': '', 'subject': ''})
        deliver(ledger, ack, clock)
        reading.lookup_subscription.reset_mock()

    quote = first_quote if outcome == 'same_passage' else '相同的抬手有时接两击，有时接四击。'
    updated = '固定连段可以数刀，带分支的要等最后一次收势再反击。'
    new_title = '同一起手如何接出分支连段'
    reading.lookup_subscription.return_value = {'state': 'ready', 'sources': [{'url': new_url}]}
    reading.reader.read.return_value = page(new_url, title=new_title, text=quote)

    def check(messages, *, response_schema, **_options):
        prompt = messages[0]['content']
        assert all(text in prompt for text in (first_conclusion, focus, first_quote))
        fields = response_schema['properties']['project_update']['anyOf'][1]['properties']
        assert fields['decision']['enum'] == ['finish'] and 'next_read' not in fields
        return json.dumps({'project_update': {'goal': GOAL, 'decision': 'finish',
            'reason': '分支连段听起手后不能只数固定次数。', 'progress': '找到了同一个抬手后的两种长度。',
            'source_quote': quote, 'conclusion': first_conclusion if outcome == 'unchanged' else updated,
        }}, ensure_ascii=False)

    query.side_effect = check
    due(reading.store, sub['id'], clock[0])
    assert asyncio.run(reading.tick(config)) == {'state': 'saved'}
    expected = subscription_queries('魂类攻略', 'heybox')
    expected_lookups = 1 if outcome == 'held' else 2
    assert [call.args for call in reading.lookup_subscription.await_args_list] == [(expected,)] * expected_lookups
    latest = reading.store.view(ROLE)['entries'][0]
    assert latest['scope'] == SCOPE and quote not in reading.store.reference(ROLE)
    if outcome.startswith('withdraw_'):
        finished = current(ledger)
        assert finished['written_conclusion'] == updated
        written_day = datetime.fromtimestamp(finished['created_at'], TZ).date()
        spoken='遇到能变招的敌人，我会等最后一下收势再反击。'
        if outcome == 'withdraw_prior_after_delivery':
            clock[0] += 86400
            question='你后来给新手的建议是什么？'
            shared=say(private,query,config,clock,'117',text=question,words=spoken,
                       proposal=propose('present',source_quote=question,own_words=spoken,result_excerpt=spoken))
            deliver(ledger,shared,clock,receipt='1117')
        if outcome == 'withdraw_project_origin':
            private.episodes.change(EPISODE_SCOPE,private.episodes.settings(EPISODE_SCOPE)['revision'],
                                    'exclude',id=opened,excluded=True)
        else:
            reading.store.change(ROLE,'remove_note',id=first_reading)
        clock[0] += 86400

        response='我手上的依据已经不全了。' if outcome=='withdraw_project_origin' else updated
        say(private,query,config,clock,'112',text='你最后怎么想的？',words=response)
        prompt = query.call_args.args[0][0]['content']
        assert first_quote not in prompt and first_conclusion not in prompt
        assert reading.store.recall(ROLE,quote,scope=SCOPE)['state']=='empty'
        if outcome == 'withdraw_project_origin':
            assert updated not in prompt and quote not in prompt
            assert not reflection.projects.dated_work(EPISODE_SCOPE, (written_day, written_day), config)
            return
        context = json.JSONDecoder().raw_decode(prompt.split(REFERENCE,1)[1])[0]
        supported = context['latest_supported_conclusion']
        assert supported['text']==updated and supported['basis']['quote']==quote
        if outcome == 'withdraw_prior_after_delivery':
            assert supported['said_to_user']==spoken
            say(private, query, config, clock, '120', text='你那时怎么想的？', words=response, reply_to='701')
            earlier_prompt = query.call_args.args[0][0]['content']
            earlier_context = json.JSONDecoder().raw_decode(earlier_prompt.split(REFERENCE, 1)[1])[0]
            assert earlier_context['latest_supported_conclusion'] == supported
            assert 'quoted_project_words' not in earlier_context and 'quoted_conclusion' not in earlier_context
            assert first_quote not in earlier_prompt

            say(private, query, config, clock, '121', text='你那时怎么想的？', words=response, reply_to='1117')
            later_prompt = query.call_args.args[0][0]['content']
            later_context = json.JSONDecoder().raw_decode(later_prompt.split(REFERENCE, 1)[1])[0]
            assert later_context['quoted_project_words'] == spoken and later_context['latest_supported_conclusion'] == supported
        dated, = reflection.projects.dated_work(EPISODE_SCOPE, (written_day, written_day), config)
        assert dated['written_conclusion'] == updated and dated['finding'] == supported['basis']
        assert dated['reason'] == supported['reason'] and 'shared_words' not in dated
        assert 'conclusion_history' not in context and 'planned_reading' not in context
        with closing(ledger.connect()) as db:
            assert not reflection.projects.shareable_conclusion(db,ROLE,SCOPE,config)

        new_project = say(private,query,config,clock,'113',text='说到游戏，我还想看看地图设计。',
                          words='我想找找那些容易错过的地图捷径。',proposal=propose(goal='找容易错过的地图捷径',
                              source_quote='说到游戏，我还想看看地图设计。',own_words='我想找找那些容易错过的地图捷径。'))
        deliver(ledger,new_project,clock,receipt='1113')
        question='我想再听听「'+new_title+'」那条发现。'
        say(private,query,config,clock,'114',text=question,words=updated)
        prompt=query.call_args.args[0][0]['content']
        context=json.JSONDecoder().raw_decode(prompt.split(REFERENCE,1)[1])[0]
        assert context['goal']=='找容易错过的地图捷径'
        assert context['named_earlier_project']['latest_supported_conclusion']==supported

        if outcome == 'withdraw_prior_reading':
            from test_qq_episodes import SituationEncoder

            indirect = '我换了款游戏，对手一抬手我就急着反击，结果总被多补一刀。'
            header = '[Your earlier judgments that may help in this situation]'
            settings = private.episodes.settings(EPISODE_SCOPE)
            private.episodes.change(EPISODE_SCOPE, settings['revision'], 'configure',
                                    enabled=True, capture=True, automatic=True, reflect=True)
            private.episodes.encoder = SituationEncoder(indirect, updated)
            say(private, query, config, clock, '122', text=indirect, words=updated)
            situation_prompt = query.call_args.args[0][0]['content']
            situation_context = json.JSONDecoder().raw_decode(situation_prompt.split(REFERENCE, 1)[1])[0]
            assert header in situation_prompt
            assert situation_context['named_earlier_project']['latest_supported_conclusion'] == supported
            assert first_quote not in situation_prompt and first_conclusion not in situation_prompt

            say(private, query, config, clock, '123', text='我刚买了个倒茶的杯子。', words='是什么颜色的？')
            unrelated_prompt = query.call_args.args[0][0]['content']
            assert header not in unrelated_prompt and quote not in unrelated_prompt

        def withdraw_latest_reading():
            reading.store.change(ROLE, 'remove_note', id=finished['source_id'].removeprefix('p:'))

        withdraw_during_review = False

        def recall_written_day(messages, *, response_schema, **_options):
            reply = dict.fromkeys(response_schema['required'])
            if 'web_request' in reply:
                reply.update(say='', translation='', web_request={
                    'kind': 'conversation_timeline', 'value': f'{written_day}..{written_day}', 'perspective': 'own'})
            else:
                timeline = messages[-1]['content']
                assert updated in timeline and quote in timeline and first_quote not in timeline
                assert 'shared_words' not in timeline and spoken not in timeline
                if withdraw_during_review:
                    withdraw_latest_reading()
                reply.update(say=updated, translation=updated)
            return json.dumps(reply, ensure_ascii=False)

        query.side_effect = recall_written_day
        date_question = f'{written_day} 那天，你自己读完想到什么？'
        event = {**message('118', date_question), 'timestamp': int(clock[0])}
        retrospective = asyncio.run(private.reply(event, config))
        assert retrospective['reply'] == updated
        assert ledger.turn(retrospective['id'])['search_state'] == 'episode_timeline_ready'

        if outcome == 'withdraw_prior_after_delivery':
            withdraw_during_review = True
            event = {**message('119', date_question), 'timestamp': int(clock[0])}
            result = asyncio.run(private.reply(event, config))
            assert result['state'] == 'cancelled' and not result['reply']
            return

        def remove_current_basis(messages,*,response_schema,**_options):
            assert header in messages[0]['content'] and quote in messages[0]['content']
            withdraw_latest_reading()
            return json.dumps({**dict.fromkeys(response_schema['required']),'say':updated,'translation':updated},ensure_ascii=False)

        query.side_effect=remove_current_basis
        event={**message('115',indirect),'timestamp':int(clock[0])}
        result=asyncio.run(private.reply(event,config))
        assert result['state']=='cancelled' and not result['reply']
        assert not asyncio.run(reflection.find_situations(ROLE, SCOPE, indirect, config))
        return
    if outcome in ('revised', 'already_told', 'held'):
        project = current(ledger)
        assert project['root_revision'] == 1 and project['written_conclusion'] == updated
        assert project['next_read'] == 'null' and latest['knowledge'] == quote
        with closing(ledger.connect()) as db:
            assert reflection.projects.shareable_conclusion(db, ROLE, SCOPE, config)['written_conclusion'] == updated
    else:
        assert current(ledger)['written_conclusion'] == first_conclusion and not latest['knowledge']

    reading.lookup_subscription.return_value = {'state': 'empty', 'sources': []}
    clock[0] += 86400
    due(reading.store, sub['id'], clock[0])
    assert asyncio.run(reading.tick(config)) == {'state': 'no_new'}
    assert reading.store.view(ROLE)['entries'][0]['scope'] == ''


def test_private_reflection_can_decide_what_to_read_next_using_a_real_earlier_note(tmp_path):
    private, ledger, query, config, clock, reflection = prepare(tmp_path)
    sub = subscription(private.reading.store, query='魂类攻略')
    opened = say(private, query, config, clock, '100', proposal=propose())
    deliver(ledger, opened, clock)
    earlier = '练习出招时可以先只数攻击的次数。'
    source = scoped_seed(private, clock, config, body=earlier)
    focus = '长连招里怎么看最后一次攻击'

    def reflect(messages, **_options):
        prompt = json.loads(messages[-1]['content'])
        assert prompt['your_project']['goal'] == GOAL
        assert {item['id'] for item in prompt['project_reading_options']} == {sub['id']}
        return json.dumps({'updates': [], 'project_update': {'decision': 'advance', 'goal': GOAL,
            'reason': '这个练习可以降低第一次读招的难度。', 'progress': '先从数攻击次数练起。',
            'source_quote': earlier, 'source_id': source, 'conclusion': None,
            'next_read': {'subscription_id': sub['id'], 'focus': focus}}}, ensure_ascii=False)

    query.side_effect = reflect
    assert tick(reflection, config) == {'state': 'saved'}
    record = current(ledger)
    assert record['evidence_quote'] == earlier and json.loads(record['next_read'])['focus'] == focus

    reading = private.reading
    reading.lookup_subscription = AsyncMock(return_value={'state': 'ready', 'sources': [{'url': ARTICLE}]})
    passage = '最后一次攻击通常会接一个收势动作。'
    reading.reader.read = AsyncMock(return_value=page(text=passage))
    written = '我会先数清攻击次数，再观察最后一下有没有收势，练熟了再判断能不能反击。'

    def read(messages, **_options):
        assert earlier in messages[0]['content'] and focus in messages[0]['content']
        return json.dumps({'project_update': {'decision': 'finish', 'goal': GOAL,
            'reason': '现在有了明确的第二步。', 'progress': '找到了辨认最后一击的线索。',
            'source_quote': passage, 'conclusion': written, 'next_read': None}}, ensure_ascii=False)

    clock[0] += 86400
    query.side_effect = read
    due(reading.store, sub['id'], clock[0])
    assert asyncio.run(reading.tick(config)) == {'state': 'saved'}
    assert current(ledger)['written_conclusion'] == written
    reading.lookup_subscription.assert_awaited_once_with(subscription_queries('魂类攻略', 'heybox'))


@pytest.mark.parametrize('outcome', ['share', 'set_aside', 'leave_open', 'withdraw', 'no_material', 'situational',
                                     'situational_discussion', 'situational_missing_bubble', 'situational_qualify',
                                     'queued', 'queued_withdrawn', 'queued_restored', 'queued_cadence', 'queued_retargeted'])
def test_her_reflection_question_can_lead_to_reading_and_a_later_conversation(tmp_path, outcome):
    private, ledger, query, config, clock, reflection = prepare(tmp_path)
    private.episodes.change(EPISODE_SCOPE, 1, 'configure', enabled=True, capture=True, reflect=True)
    reading = private.reading
    sub = subscription(reading.store, query='魂类攻略')
    queued=outcome.startswith('queued')
    if queued:
        earlier = say(private,query,config,clock,'100',proposal=propose(next_read=None))
        deliver(ledger,earlier,clock,receipt='1100')
    experience = [
        '这只头目重击之前会停一拍，我就是在那一瞬间看懂了。',
        '前两次错过了停顿，后来我就能跟上它的动作了。',
    ]
    turns = []
    for index, words in enumerate(experience, 1):
        clock[0] += 10
        turn = say(private, query, config, clock, str(100+index), text=words, words='你说的那一下我记住了。',
                   episode_summary=words)
        deliver(ledger, turn, clock, receipt=str(1000+index))
        turns.append(turn)

    question = '那一下停顿为什么能让我看懂头目的重击？'
    focus = '想看攻击预兆和实际留给玩家的反应时间是不是一回事。'
    stance = '帮人理解读招时，我想先弄清他看见的是哪个动作。'
    reason = '两次谈话都提到了看懂动作的那个瞬间。'
    passage = '设计师先画出明显的抬手轮廓，再留出一拍给玩家判断方向。'
    conclusion = '我原以为停顿只是放慢出招。抬手的轮廓先告诉你往哪躲，那一拍才给你时间行动。'

    def reflect(messages, *, response_schema, **_options):
        options = json.loads(messages[-1]['content'])['question_reading_options']
        assert [option['id'] for option in options] == [sub['id']]
        field = response_schema['properties']['updates']['items']['properties']['open_question']['anyOf'][1]
        assert field['properties']['reading_subscription']['enum'] == [None, sub['id']]
        result = answer('e:'+turns[0], stance=stance, topic='停顿', quote=experience[0])
        proposal = result['updates'][0]
        proposal['reason'] = reason
        proposal['basis'].append({'source_id': 'e:'+turns[1], 'quote': experience[1]})
        proposal['open_question'] = {'question': question, 'change_if': focus,
                                     'reading_subscription': None if outcome == 'leave_open' else sub['id']}
        return json.dumps(result, ensure_ascii=False)

    query.side_effect = reflect
    assert tick(reflection, config) == {'state': 'saved'}
    assert private.usage.view(feature='reflection')['totals']['calls'] == 1
    assert reading.store.view(ROLE)['entries'] == []
    assert reflection.view(ROLE,config)['entries'][0]['exploration']['question'] == question
    if outcome == 'leave_open':
        assert current(ledger) is None
        return
    project = current(ledger)
    if queued:
        assert project['goal']==GOAL and project['decision']=='start'
        assert reflection.view(ROLE,config)['entries'][0]['waiting_reading']=='魂类攻略'
        if outcome in ('queued_cadence','queued_retargeted'):
            sub=subscription(reading.store,id=sub['id'],revision=sub['revision'],interval_minutes=90,daily_limit=1,
                             query='魂类攻略' if outcome=='queued_cadence' else '机甲游戏')
            pending=reflection.view(ROLE,config)['entries'][0]
            assert pending['exploration']['question']==question
            assert ('waiting_reading' in pending)==(outcome=='queued_cadence')
        if outcome=='queued_restored':
            from server.qq_backup_center import QQBackupCenter
            config_path=tmp_path/'waiting-reading.json'
            config_path.write_text(json.dumps(config),encoding='utf-8')
            cards=tmp_path/'waiting-reading-cards';cards.mkdir()
            backup=QQBackupCenter(private,config_path,cards=cards,shared_memory=tmp_path/'waiting-reading.sqlite3')
            saved=backup.create('a'*32)
            with closing(ledger.connect()) as db,db:
                db.execute('DELETE FROM qq_reflection_notes')
            plan=backup.preview(saved['id'],['history','memory'])
            assert backup.restore(plan['plan_token'])['state']=='completed'
            archived,=reflection.view(ROLE,config)['entries']
            assert archived['archived_reading_plan'] and 'waiting_reading' not in archived
            assert archived['exploration']['question']==question
        reading.lookup_subscription=AsyncMock(return_value={'state':'empty','sources':[]})
        clock[0]+=86400
        due(reading.store,sub['id'],clock[0])
        assert asyncio.run(reading.tick(config))=={'state':'no_new'}
        assert current(ledger)==project
        purpose='先把这份新手指南读给你看。'
        text='好，你做的那份新手指南快完成了吗？'
        result='遇到新招时，可以先只练一次观察起手，下一次再试着反击。'
        clock[0]+=10
        done=say(private,query,config,clock,'103',text=text,words=purpose+result,
            proposal=propose('finish',source_quote=text,own_words=purpose,next_read=None,result_excerpt=result))
        deliver(ledger,done,clock,receipt='1103')
        assert current(ledger)['goal']==GOAL and current(ledger)['decision']=='finish'
        if outcome=='queued':
            other='222222222'
            config['allowed_users'].append(other)
            private.episodes.change(('private',BOT,other,ROLE),0,'configure',enabled=True,capture=True)
            clock[0]+=86400
            existing=say(private,query,config,clock,'109',peer=other,proposal=propose(next_read={
                'subscription_id':sub['id'],'focus':'想知道新手容易看漏什么。'}))
            deliver(ledger,existing,clock,receipt='1309')
            due(reading.store,sub['id'],clock[0])
            assert asyncio.run(reading.tick(config))=={'state':'no_new'}
            assert current(ledger)['goal']==GOAL
            assert reflection.view(ROLE,config)['entries'][0]['waiting_reading']=='魂类攻略'
    else:
        assert project['goal'] == question and json.loads(project['next_read'])['focus'] == focus
    clock[0] = datetime.fromtimestamp(clock[0] + 2*86400, TZ).replace(hour=16, minute=0, second=0).timestamp()
    reading.reflection = reflection = QQReflection(reading)
    if outcome in ('withdraw','queued_withdrawn','queued_restored','queued_retargeted','no_material'):
        if outcome in ('withdraw','queued_withdrawn'):
            revision = private.episodes.settings(EPISODE_SCOPE)['revision']
            private.episodes.change(EPISODE_SCOPE, revision, 'exclude', id=turns[0], excluded=True)
        reading.lookup_subscription = AsyncMock(return_value={'state': 'empty', 'sources': []})
        due(reading.store, sub['id'], clock[0])
        assert asyncio.run(reading.tick(config)) == {'state': 'no_new'}
        if outcome in ('withdraw','queued_withdrawn','queued_restored','queued_retargeted'):
            assert not current(ledger)['read_run_id']
            visible=reflection.projects.view(EPISODE_SCOPE,config)['projects']
            assert [item['goal'] for item in visible]==([GOAL] if queued else [])
            if outcome=='queued_restored':
                assert reflection.view(ROLE,config)['entries'][0]['archived_reading_plan']
        else:
            def reconsider(messages, **_options):
                assert json.loads(messages[-1]['content'])['last_confirmed_excerpt'] == question
                return json.dumps({'project_update': {'decision': 'finish', 'goal': question,
                    'reason': '想要一个结论。', 'progress': '准备收尾。', 'source_quote': question,
                    'conclusion': conclusion, 'next_read': None}},ensure_ascii=False)
            query.side_effect = reconsider
            assert tick(reflection,config) == {'state': 'saved'}
            assert current(ledger)['decision'] == 'start'
            assert reflection.view(ROLE,config)['entries'][0]['exploration']['question'] == question
        return

    reading.lookup_subscription = AsyncMock(return_value={'state': 'ready', 'sources': [{'url': ARTICLE}]})
    reading.reader.read = AsyncMock(return_value=page(text=passage))

    def read(messages, **_options):
        prompt = messages[0]['content']
        assert question in prompt and focus in prompt
        assert all(words not in prompt for words in experience)
        return json.dumps({'project_update': {
            'decision': 'set_aside' if outcome == 'set_aside' else 'finish', 'goal': question,
            'reason': '这段把动作提示和反应时间讲清楚了。', 'progress': '分别考虑看懂和来得及反应。',
            'source_quote': passage, 'conclusion': None if outcome == 'set_aside' else conclusion,
            'next_read': None}}, ensure_ascii=False)

    query.side_effect = read
    due(reading.store, sub['id'], clock[0])
    assert asyncio.run(reading.tick(config)) == {'state': 'saved'}
    reading.lookup_subscription.assert_awaited_once_with(subscription_queries('魂类攻略', 'heybox'))
    scope = (BOT, PEER, ROLE)
    proactive = private.peer_proactive
    with closing(ledger.connect()) as db:
        assert not reflection.chat_open_questions(db,scope,config)
    assert reflection.view(ROLE,config)['entries'][0]['exploration'] is None
    if queued:
        projects=reflection.projects.view(EPISODE_SCOPE,config)['projects']
        assert [(item['goal'],item['decision']) for item in projects]==[(question,'finish'),(GOAL,'finish')]
        assert projects[0]['written_conclusion']==conclusion
        assert 'waiting_reading' not in reflection.view(ROLE,config)['entries'][0]
        return
    if outcome == 'set_aside':
        assert current(ledger)['decision'] == 'set_aside'
        with closing(ledger.connect()) as db:
            assert proactive.project_result(db,scope,config,clock[0]) is None
        return
    assert current(ledger)['written_conclusion'] == conclusion
    if outcome == 'situational':
        from test_qq_episodes import SituationEncoder

        unfamiliar_game = '换了个游戏，这次我明明看见它举剑，手还是慢了一拍。'
        ordinary = '我今天换了一个杯子。'
        private.episodes.change(EPISODE_SCOPE, 2, 'configure', enabled=True, capture=True, reflect=True, automatic=True)
        private.episodes.encoder = SituationEncoder(unfamiliar_game, conclusion)
        header = '[Your earlier judgments that may help in this situation]'
        calls = query.await_count

        def chat(messages, *, response_schema, **_options):
            system = messages[0]['content']
            body = dict.fromkeys(response_schema['required'])
            if unfamiliar_game in messages[-1]['content']:
                payload = next(line for line in system.split(header, 1)[1].splitlines() if line.startswith('[{'))
                item, = json.loads(payload)
                assert item['basis_kind'] == 'article' and item['stance'] == conclusion
                response = '你看见它举剑的时候，自己前一个动作收完了吗？'
            else:
                assert header not in system
                response = '换成什么颜色了？'
            body.update(say=response, translation=response)
            return json.dumps(body, ensure_ascii=False)

        query.side_effect = chat
        ledger.new_topic(BOT, PEER, ROLE, 0)
        first = asyncio.run(private.reply({**message('104', unfamiliar_game), 'timestamp': int(clock[0])}, config))
        assert first['reply'] == '你看见它举剑的时候，自己前一个动作收完了吗？'
        deliver(ledger, first['id'], clock, receipt='1104')
        clock[0] += 10
        other = asyncio.run(private.reply({**message('105', ordinary), 'timestamp': int(clock[0])}, config))
        assert other['reply'] == '换成什么颜色了？'
        deliver(ledger, other['id'], clock, receipt='1105')
        private.episodes.encoder.state = 'unavailable'
        clock[0] += 10
        no_match = asyncio.run(private.reply({**message('106', ordinary), 'timestamp': int(clock[0])}, config))
        assert no_match['reply'] == other['reply']
        deliver(ledger, no_match['id'], clock, receipt='1106')
        clock[0] += 10
        followup = unfamiliar_game + '我想弄清动作提示和反应时间是什么关系。'
        fallback = asyncio.run(private.reply({**message('107', followup), 'timestamp': int(clock[0])}, config))
        assert fallback['reply'] == first['reply']
        assert query.await_count == calls+4
        return
    proactive.configure(scope, 0, **{**CONTACT_DEFAULTS, 'enabled': True, 'share_project_results': True})
    spoken = '我后来才想通，你能躲开那下，是因为抬手告诉你往哪躲，停的那一拍才够你动。'

    def share(messages, *, response_schema, **_options):
        assert conclusion in messages[0]['content']
        assert response_schema['properties']['share_choice']['enum'] == [None, 0, 1]
        body = dict.fromkeys(response_schema['required'])
        body.update(respond=True, say=spoken, translation=spoken, share_choice=1)
        return json.dumps(body, ensure_ascii=False)

    query.side_effect = share
    draft = asyncio.run(proactive.tick(BOT, config))
    assert draft['state'] == 'generated' and draft['reply'] == spoken
    assert proactive.delivery(draft['id'], 'sending', config)
    assert proactive.delivery(draft['id'], 'sent', config, '9999')
    project, = reflection.projects.view(EPISODE_SCOPE, config)['projects']
    assert project['starting_question'] == question and project['shared_words'] == spoken
    assert project['findings'][0]['quote'] == passage

    if outcome in ('situational_discussion','situational_missing_bubble','situational_qualify'):
        from test_qq_episodes import SituationEncoder

        fresh_goal = '看看动作游戏的音效设计'
        fresh_words = '接下来我想了解音效怎么提示玩家。'
        clock[0] += 10
        fresh = say(private, query, config, clock, '107', words=fresh_words, proposal=propose(
            goal=fresh_goal, own_words=fresh_words, next_read=None))
        deliver(ledger, fresh, clock, receipt='1107')
        fresh_result = current(ledger)
        private.episodes.change(EPISODE_SCOPE, 2, 'configure', enabled=True, capture=True,
                                reflect=True, automatic=True)
        ledger.new_topic(BOT, PEER, ROLE, 0)
        counterexample = '我试了另一款游戏，镜头贴墙的时候，举剑的方向根本看不出来。'
        private.episodes.encoder = SituationEncoder(counterexample, conclusion)
        qualify = outcome == 'situational_qualify'
        qualification = '对，镜头挡住时先想办法看清动作，再看有没有空当。'
        reply = qualification if qualify else '镜头挡住是另一回事。我还是觉得看得到抬手时，那一拍有用。'
        clock[0] += 10
        changed = say(private, query, config, clock, '108', text=counterexample, words=reply, proposal=propose(
            'settle' if qualify else 'disagree', goal=question, source_quote=counterexample, own_words=reply,
            progress='要先确认镜头能不能让人看清抬手。', result_excerpt=None, next_read=None))
        context = json.JSONDecoder().raw_decode(query.call_args.args[0][0]['content'].split(REFERENCE, 1)[1])[0]
        assert context['goal'] == fresh_goal and context['named_earlier_project']['conclusion'] == conclusion
        before = {item['goal']: item for item in reflection.projects.view(EPISODE_SCOPE, config)['projects']}
        assert 'open_difference' not in before[question]
        if outcome == 'situational_missing_bubble':
            assert ledger.delivery(changed,'sending')
            assert ledger.delivery(changed,'sent','1108',message_ids=['1208'],
                                   message_parts=['我明白你说镜头的问题了。',None],now=clock[0])
            after = {item['goal']: item for item in reflection.projects.view(EPISODE_SCOPE, config)['projects']}
            assert 'open_difference' not in after[question]
            return
        deliver(ledger, changed, clock, receipt='1108')
        after = {item['goal']: item for item in reflection.projects.view(EPISODE_SCOPE, config)['projects']}
        state = 'settled_difference' if qualify else 'open_difference'
        assert after[question][state]['their_words'] == counterexample
        assert state not in after[fresh_goal] and current(ledger) == fresh_result
        if not qualify:
            agreement = '我懂了，得看得见抬手，那一拍才真有用。'
            clock[0] += 10
            settled = say(private, query, config, clock, '109', text=agreement, words=qualification, proposal=propose(
                'settle', goal=question, source_quote=agreement, own_words=qualification,
                progress='能看见动作才判断反应时间。', result_excerpt=None, next_read=None))
            deliver(ledger, settled, clock, receipt='1109')
        ledger.new_topic(BOT, PEER, ROLE, 1)
        again = '换到一个更窄的房间，当它出招时能先拉开一点吗？'
        private.episodes.encoder = SituationEncoder(again,qualification)
        clock[0] += 10
        say(private, query, config, clock, '110', text=again, words='可以，先让镜头把它的动作露出来。')
        prompt = query.call_args.args[0][0]['content']
        section = prompt.split('[Your earlier judgments that may help in this situation]',1)[1]
        item, = json.loads(next(line for line in section.splitlines() if line.startswith('[{')))
        assert item['stance'] == conclusion and item['later_agreement'] == qualification
        return

    from server.qq_backup_center import QQBackupCenter
    config_path = tmp_path/'question-reading.json'
    config_path.write_text(json.dumps(config),encoding='utf-8')
    cards = tmp_path/'question-reading-cards'
    cards.mkdir()
    backup = QQBackupCenter(private,config_path,cards=cards,shared_memory=tmp_path/'question-reading.sqlite3')
    snapshot = backup.create('a'*32)
    with closing(ledger.connect()) as db, db:
        db.execute('DELETE FROM qq_character_projects')
        db.execute('DELETE FROM qq_reflection_notes')
    plan = backup.preview(snapshot['id'],['history','memory'])
    assert backup.restore(plan['plan_token'])['state'] == 'completed'
    restored, = reflection.projects.view(EPISODE_SCOPE,config)['projects']
    assert restored['starting_question'] == question and restored['shared_words'] == spoken
    assert reflection.view(ROLE,config)['entries'][0]['exploration'] is None


@pytest.mark.parametrize('outcome', ['start', 'stay', 'unverified', 'capture_disabled'])
def test_private_reading_can_spark_her_own_new_project(tmp_path, outcome):
    private, ledger, query, config, clock, reflection = prepare(tmp_path)
    sub = subscription(private.reading.store, query='魂类攻略')
    quote = '先看攻击前的肩部动作，熟悉起手比背攻击表容易。'
    source = scoped_seed(private, clock, config, body=quote)
    focus = '不同武器的预备动作有什么区别'
    counts = ledger.counts()

    def consider(messages, *, response_schema, **_options):
        data = json.loads(messages[-1]['content'])
        assert data['your_project'] is None and data['reading_notes'][0]['id'] == source
        assert response_schema['properties']['project_update']['anyOf'][1]['properties']['decision']['enum'] == ['start']
        if outcome == 'capture_disabled':
            private.episodes.change(EPISODE_SCOPE, 1, 'configure', enabled=True, automatic=False, capture=False)
        proposal = {'decision': 'start', 'goal': GOAL, 'reason': '我想找到容易观察的动作，让攻略具体一点。',
                    'progress': '发现了一种用抬肩动作帮助辨认起手的说法。', 'source_id': source,
                    'source_quote': '我已经实际打赢了。' if outcome == 'unverified' else quote,
                    'next_read': {'subscription_id': sub['id'], 'focus': focus}, 'conclusion': None}
        return json.dumps({'updates': [], 'project_update': None if outcome == 'stay' else proposal}, ensure_ascii=False)

    query.side_effect = consider
    assert tick(reflection, config) == {'state': 'saved'}
    assert ledger.counts() == counts
    if outcome != 'start':
        assert current(ledger) is None
        return
    started = current(ledger)
    assert started['decision'] == 'start' and started['source_id'] == source and started['evidence_quote'] == quote
    assert json.loads(started['next_read'])['focus'] == focus
    shown, = reflection.projects.view(EPISODE_SCOPE, config)['projects']
    assert shown['findings'][0]['quote'] == quote and shown['planned_reading'] == focus
    greeting = say(private, query, config, clock, '100', text='你最近在琢磨什么？')
    prompt = query.call_args.args[0][0]['content']
    assert quote in prompt and focus in prompt
    deliver(ledger, greeting, clock)

    private.reading.lookup_subscription = AsyncMock(return_value={'state': 'empty', 'sources': []})
    due(private.reading.store, sub['id'], clock[0])
    assert asyncio.run(private.reading.tick(config)) == {'state': 'no_new'}
    alternate = '能不能先找一种最容易观察的预备动作'

    def reconsider(messages, **_options):
        data = json.loads(messages[-1]['content'])
        assert data['reading_notes'] == [] and data['last_confirmed_excerpt'] == quote
        attempt = data['your_project']['last_reading_attempt']
        assert attempt['question'] == focus and attempt['what_happened'] == 'no_new_candidate_in_that_search'
        return json.dumps({'project_update': {'decision': 'advance', 'goal': GOAL,
            'reason': '先把比较范围缩小，找最容易看出的那个动作。', 'progress': '想继续查。',
            'source_quote': quote, 'conclusion': None, 'next_read': {'subscription_id': sub['id'], 'focus': alternate}}},
            ensure_ascii=False)

    clock[0] += 86400
    query.side_effect = reconsider
    assert tick(reflection, config) == {'state': 'saved'}
    assert current(ledger)['progress'] == started['progress']
    assert json.loads(current(ledger)['next_read'])['focus'] == alternate
    due(private.reading.store, sub['id'], clock[0])
    assert asyncio.run(private.reading.tick(config)) == {'state': 'no_new'}
    clock[0] += 86400
    assert tick(reflection, config) == {'state': 'idle'}


@pytest.mark.parametrize('goal_matches', [False, True])
def test_new_material_can_resume_a_shelved_project_without_losing_its_origin(tmp_path, goal_matches):
    private, ledger, query, config, clock, reflection = prepare(tmp_path)
    first = say(private, query, config, clock, '100', proposal=propose())
    deliver(ledger, first, clock)
    words = '找不到能演示动作的例子，我先不整理了。'
    stopped = say(private, query, config, clock, '101', words=words,
                  proposal=propose('set_aside', own_words=words, reason=words))
    deliver(ledger, stopped, clock)
    quote = '肩先往下一沉，然后才把剑向外送。'
    source = scoped_seed(private, clock, config, body=quote)

    def reflect(messages, *, response_schema, **_options):
        material = json.loads(messages[-1]['content'])
        assert material['your_project']['reason'] == words
        assert response_schema['properties']['project_update']['anyOf'][1]['properties']['decision']['enum'] == ['start', 'resume']
        return json.dumps({'updates': [], 'project_update': {'decision': 'resume',
            'goal': GOAL if goal_matches else '改做地图合集', 'reason': '终于有人把手和肩的动作分开讲了。',
            'progress': '找到了一段可以用来讲起手的示例。', 'source_id': source,
            'source_quote': quote, 'conclusion': None}}, ensure_ascii=False)

    query.side_effect = reflect
    assert tick(reflection, config) == {'state': 'saved'}
    project = current(ledger)
    if goal_matches:
        assert project['decision'] == 'resume' and project['root_revision'] == 1 and project['motivation'] == REASON
        assert project['source_id'] == source
        shown, = reflection.projects.view(EPISODE_SCOPE, config)['projects']
        assert [change['decision'] for change in shown['changes_of_direction']] == ['set_aside','resume']
    else:
        assert project['decision'] == 'set_aside' and project['revision'] == 2


@pytest.mark.parametrize('outcome', ['stay', 'finish', 'plan', 'cancelled'])
def test_one_quiet_check_uses_existing_evidence_and_does_not_send_or_repeat(tmp_path, outcome):
    private, ledger, query, config, clock, reflection = prepare(tmp_path)
    sub = subscription(private.reading.store, query='魂类攻略')
    opened = say(private, query, config, clock, '100', proposal=propose())
    deliver(ledger, opened, clock)
    original = '先数攻击次数，熟悉以后再观察收势。'
    source = scoped_seed(private, clock, config, body=original)
    query.side_effect = None
    query.return_value = json.dumps({'updates': [], 'project_update': {'decision': 'advance', 'goal': GOAL,
        'reason': '这个练习不需要马上判断各种出招。', 'progress': '记下一种数攻击次数的练法。',
        'source_quote': original, 'source_id': source, 'conclusion': None, 'next_read': None}}, ensure_ascii=False)
    assert tick(reflection, config) == {'state': 'saved'}
    counts = ledger.counts()
    baseline = current(ledger)['progress']
    final = '我会先让新手只数连击次数。熟悉节奏后，再去看哪一个动作表示可以反击。'
    private.reading.lookup_subscription = AsyncMock(return_value={'state': 'empty', 'sources': []})

    def think(messages, **_options):
        data = json.loads(messages[-1]['content'])
        assert data['reading_notes'] == [] and data['last_confirmed_excerpt'] == original
        if outcome == 'cancelled':
            config['allowed_users'].clear()
        proposal = None
        if outcome == 'finish':
            proposal = {'decision': 'finish', 'goal': GOAL, 'reason': '目前发现已经能整理成一个具体练习。',
                        'progress': '把两步练习写成了短说明。', 'source_quote': original,
                        'conclusion': final, 'next_read': None}
        if outcome == 'plan':
            proposal = {'decision': 'advance', 'goal': GOAL, 'reason': '接下来还想确认不同敌人的收势。',
                        'progress': '我刚去查到了新攻略。', 'source_quote': original, 'conclusion': None,
                        'next_read': {'subscription_id': sub['id'], 'focus': '不同敌人的收势有什么区别'}}
        return json.dumps({'project_update': proposal}, ensure_ascii=False)

    clock[0] += 86400
    query.side_effect = think
    assert tick(reflection, config) == {'state': 'cancelled' if outcome == 'cancelled' else 'saved'}
    private.reading.lookup_subscription.assert_not_awaited()
    assert ledger.counts() == counts
    current_project = current(ledger)
    if outcome == 'finish':
        assert current_project['decision'] == 'finish' and current_project['written_conclusion'] == final
    if outcome == 'plan':
        assert current_project['progress'] == baseline
        assert json.loads(current_project['next_read'])['focus'] == '不同敌人的收势有什么区别'
        due(private.reading.store, sub['id'], clock[0])
        assert asyncio.run(private.reading.tick(config)) == {'state': 'no_new'}
        assert current(ledger)['read_run_id']
    clock[0] += 86400
    attempts = query.await_count
    assert tick(reflection, config) == {'state': 'idle'}
    assert query.await_count == attempts


@pytest.mark.parametrize('outcome', ['sent', 'silent', 'revoked', 'disabled', 'hold', 'wait', 'unnamed', 'cancel_ready'])
def test_proactive_personal_conclusion_uses_confirmed_scope_and_receipt(tmp_path, outcome):
    private, ledger, query, config, clock, reflection = prepare(tmp_path)
    turn = say(private, query, config, clock, '100', proposal=propose())
    deliver(ledger, turn, clock)
    quote = '先数攻击次数，熟悉以后再观察收势。'
    source = scoped_seed(private, clock, config, body=quote)
    conclusion = '我会先让新手只数连击次数，熟悉节奏后再学怎么看收招。'
    query.side_effect = None
    query.return_value = json.dumps({'updates': [], 'project_update': {
        'decision': 'finish', 'goal': GOAL, 'reason': '这个发现已经能写成一个练习。',
        'progress': '整理出一个两步练习。', 'source_quote': quote, 'source_id': source,
        'conclusion': conclusion}}, ensure_ascii=False)
    assert tick(reflection, config) == {'state': 'saved'}
    clock[0] = datetime.fromtimestamp(clock[0] + 86400, TZ).replace(hour=16, minute=0, second=0).timestamp()
    turn = say(private, query, config, clock, '101', text='今天先休息一下。', words='好，晚点聊。')
    deliver(ledger, turn, clock)
    with closing(ledger.connect()) as db, db:
        db.execute('UPDATE qq_turns SET created_at=? WHERE id=?', (clock[0] - 4 * 3600, turn))
    proactive = private.peer_proactive
    scope = (BOT, PEER, ROLE)
    proactive.configure(scope, proactive.settings(scope)['revision'], **{
        **CONTACT_DEFAULTS, 'enabled': True, 'share_reading': outcome == 'disabled',
        'share_project_results': outcome != 'disabled', 'daily_limit': 2,
    })
    spoken = '我想明白怎么教人看出招了：先数几连击，习惯那个节奏以后再去找反击的空当。'

    def choose(messages, *, response_schema, **_options):
        if outcome == 'disabled':
            assert 'share_choice' not in response_schema['properties']
            assert all(conclusion not in message['content'] for message in messages)
            return json.dumps({'respond': False, 'action': None, 'say': '', 'translation': ''})
        assert any(conclusion in message['content'] for message in messages)
        assert response_schema['properties']['share_choice']['enum'] == [None, 0, 1]
        respond = outcome != 'silent'
        return json.dumps({'respond': respond, 'action': None, 'say': spoken if respond else '',
                           'translation': spoken if respond else '', 'share_choice': 1 if respond else None},
                          ensure_ascii=False)

    query.side_effect = choose
    draft = asyncio.run(proactive.tick(BOT, config))
    if outcome in ('silent', 'disabled'):
        assert draft['state'] == 'silent'
        return
    assert draft['state'] == 'generated' and draft['reply'] == spoken
    projects = reflection.projects
    with closing(ledger.connect()) as db:
        project = projects.shareable_conclusion(db, ROLE, SCOPE, config)
        assert project['written_conclusion'] == conclusion and not recorded_project_share(db, ROLE, SCOPE, project)
    if outcome == 'revoked':
        config['allowed_users'].clear()
        assert not proactive.delivery(draft['id'], 'sending', config)
        return
    assert proactive.delivery(draft['id'], 'sending', config)
    assert proactive.delivery(draft['id'], 'sent', config, '9999')
    assert proactive.view(scope, config)['entries'][0]['kind'] == 'project_result'
    shown, = projects.view(EPISODE_SCOPE, config)['projects']
    assert shown['goal'] == GOAL and shown['written_conclusion'] == conclusion and shown['shared_words'] == spoken
    assert shown['findings'][0]['quote'] == quote
    assert not projects.view(('private', BOT, '111111111', ROLE), config)['projects']
    if outcome in ('hold','wait','unnamed','cancel_ready'):
        verify_project_conversation(outcome, private, ledger, query, config, clock, projects, proactive)
        return
    with closing(ledger.connect()) as db:
        assert projects.shareable_conclusion(db, ROLE, SCOPE, config) is None
        assert recorded_project_share(db, ROLE, SCOPE, project)['reply'] == spoken
    later = say(private, query, config, clock, '102', text='还记得你那次教我怎么练吗？', words='记得，先数几连击。')
    reference = query.call_args.args[0][0]['content']
    assert 'actually_shared' in reference and spoken in reference
    deliver(ledger, later, clock)

    from server.qq_backup_center import QQBackupCenter

    config_path = tmp_path / 'backup-config.json'
    config_path.write_text(json.dumps(config), encoding='utf-8')
    cards = tmp_path / 'backup-cards'
    cards.mkdir()
    backup = QQBackupCenter(private, config_path, cards=cards, shared_memory=tmp_path / 'backup-memory.sqlite3')
    snapshot = backup.create('e'*32)
    example = backup.rehearse(snapshot['id'], {'bot_id': BOT, 'user_id': PEER, 'character_id': ROLE}, 'empty')
    verified = next(check for check in example['checks'] if check['kind'] == 'character_project')
    assert verified['matched'] == 1 and verified['examples'][0]['evidence']['delivered'] == spoken
    with closing(ledger.connect()) as db, db:
        db.execute('DELETE FROM qq_peer_proactive_runs WHERE id=?', (draft['id'],))
    plan = backup.preview(snapshot['id'], ['history', 'memory'])
    assert backup.restore(plan['plan_token'])['state'] == 'completed'
    assert not backup.preview(snapshot['id'], ['history', 'memory'])['has_changes']
    with closing(ledger.connect()) as db:
        assert recorded_project_share(db, ROLE, SCOPE, head(db, ROLE, SCOPE))['receipt'] == '9999'
        assert not projects.shareable_conclusion(db, ROLE, SCOPE, config)
    say(private, query, config, clock, '103', text='你那时提到的两步是什么？', words=spoken, reply_to='9999')
    assert 'actually_shared' in query.call_args.args[0][0]['content']
    schema = query.call_args.kwargs['response_schema']['properties']['project_update']
    assert schema['anyOf'][1]['properties']['decision']['enum'] == ['finish', 'disagree', 'settle']
    objection = '我试的时候，同一个起手后面可以只砍两刀，也可以连砍四刀。'
    revised = '那我会把数刀限定在固定连段。碰到有分支的，还得等收势。'
    correction = say(private, query, config, clock, '104', text=objection, words=revised, reply_to='9999',
                     proposal=propose('finish', source_quote=objection, own_words=revised, result_excerpt=revised,
                                      reason='同一次起手有不同的连段长度，数刀的建议得加条件。'))
    deliver(ledger, correction, clock, receipt='10000')
    assert current(ledger)['result_excerpt'] == revised and current(ledger)['evidence_quote'] == objection


@pytest.mark.parametrize('change_kind', ['new_finding', 'old_passage', 'old_conclusion', 'on_hold',
                                         'prior_delivery_changed_in_draft', 'prior_delivery_changed_before_send'])
def test_a_finished_project_can_come_back_with_a_changed_view(tmp_path, change_kind):
    private, ledger, query, config, clock, reflection = prepare(tmp_path)
    turn = say(private, query, config, clock, '100', proposal=propose())
    deliver(ledger, turn, clock)
    first_quote = '固定连段可以通过计数提前认出收势。'
    source = scoped_seed(private, clock, config, body=first_quote)
    first_conclusion = '我会先教新手数完连段，再练找反击空当。'
    choice = {'decision':'finish','goal':GOAL,'reason':'固定连段有明确收势。',
              'progress':'整理出数连段的练法。','source_quote':first_quote,'source_id':source,
              'conclusion':first_conclusion}
    query.side_effect = None
    query.return_value = json.dumps({'updates':[],'project_update':choice}, ensure_ascii=False)
    assert tick(reflection, config) == {'state':'saved'}
    first_revision = current(ledger)['revision']

    proactive = private.peer_proactive
    scope = (BOT, PEER, ROLE)
    proactive.configure(scope, proactive.settings(scope)['revision'], **{
        **CONTACT_DEFAULTS, 'enabled':True, 'share_reading':False, 'share_project_results':True, 'daily_limit':2,
    })
    clock[0] = datetime.fromtimestamp(clock[0]+86400,TZ).replace(hour=12,minute=0,second=0).timestamp()
    turn = say(private,query,config,clock,'101',text='我先去吃饭。',words='好，回头聊。')
    deliver(ledger,turn,clock)
    with closing(ledger.connect()) as db, db:
        db.execute('UPDATE qq_turns SET created_at=? WHERE id=?', (clock[0],turn))
    clock[0] += 4*3600
    first_spoken = '遇上固定连段，可以先数几刀，数熟了再看反击的空当。'

    def draft_words(words):
        return json.dumps({'respond':True,'action':None,'say':words,'translation':words,'share_choice':1},
                          ensure_ascii=False)

    def first_share(messages, **_options):
        prompt = '\n'.join(item['content'] for item in messages)
        assert json.dumps(first_quote,ensure_ascii=False) in prompt and '"new_finding"' in prompt
        return draft_words(first_spoken)

    query.side_effect = first_share
    first_draft = asyncio.run(proactive.tick(BOT,config))
    assert first_draft['state'] == 'generated'
    assert proactive.delivery(first_draft['id'],'sending',config)
    assert proactive.delivery(first_draft['id'],'sent',config,'9999')

    clock[0] += 60
    if change_kind=='on_hold':
        text = '这件事先放放。'
        ack = say(private,query,config,clock,'104',text=text,words='好，先放放。',reply_to='9999',
                  project_conversation={'action':'hold','quote':text,'condition':'','author':'','subject':''})
        deliver(ledger,ack,clock)
    new_quote = '敌人有分支连招时，同一个起手会接出不同次数。'
    final = '分支连招先看肩膀有没有重新蓄力，固定连段才适合数。'
    quote = first_quote if change_kind=='old_passage' else new_quote
    source = scoped_seed(private,clock,config,body=quote,search_query='示例游戏连段的新发现')

    def reconsider(messages, *, response_schema, **_options):
        context = json.loads(messages[-1]['content'])['your_project']
        assert context['previous_conclusion'] == first_conclusion
        assert 'finish' in response_schema['properties']['project_update']['anyOf'][1]['properties']['decision']['enum']
        updated = {**choice,'reason':'分支连段推翻了只数招的办法。','progress':'发现分支连段的起手可能一样。',
                   'source_quote':quote,'source_id':source,
                   'conclusion':first_conclusion if change_kind=='old_conclusion' else final}
        return json.dumps({'updates':[],'project_update':updated},ensure_ascii=False)

    query.side_effect = reconsider
    assert tick(reflection,config) == {'state':'saved'}
    project = current(ledger)
    if change_kind in ('old_passage','old_conclusion'):
        assert project['revision']==first_revision
        with closing(ledger.connect()) as db:
            assert not reflection.projects.shareable_conclusion(db,ROLE,SCOPE,config)
        return
    assert project['root_revision']==1 and project['revision']==first_revision+1
    assert project['written_conclusion']==final
    shown, = reflection.projects.view(EPISODE_SCOPE,config)['projects']
    assert shown['shared_words']==first_spoken and shown['written_conclusion']==final
    if change_kind=='on_hold':
        assert shown['conversation']['state']=='hold'
        with closing(ledger.connect()) as db:
            assert not reflection.projects.shareable_conclusion(db,ROLE,SCOPE,config)
        return

    turn = say(private,query,config,clock,'102',text='我回来啦。',words='回来啦，今天怎么样？')
    prompt = query.call_args.args[0][0]['content']
    assert first_spoken in prompt and final in prompt
    deliver(ledger,turn,clock)
    with closing(ledger.connect()) as db, db:
        db.execute('UPDATE qq_turns SET created_at=? WHERE id=?', (clock[0],turn))
    clock[0] += 4*3600
    revised_spoken = '我又想了一下，数刀只适合固定连段。会中途变招的，还是看肩膀有没有重新蓄力靠谱。'

    def withdraw_previous_delivery():
        with closing(ledger.connect()) as db,db:
            db.execute("UPDATE qq_peer_proactive_runs SET receipt='' WHERE id=?",(first_draft['id'],))
            remaining=proactive.project_result(db,scope,config,clock[0])
            assert remaining['anchor_id']==f"project-result:{project['revision']}"
            assert remaining['text']==final and 'previously_shared' not in remaining

    def want_to_share(messages, **_options):
        prompt = '\n'.join(item['content'] for item in messages)
        assert all(text in prompt for text in (first_spoken, final, new_quote))
        if change_kind=='prior_delivery_changed_in_draft':
            withdraw_previous_delivery()
        return draft_words(revised_spoken)

    query.side_effect = want_to_share
    revision_draft = asyncio.run(proactive.tick(BOT,config))
    if change_kind=='prior_delivery_changed_in_draft':
        assert revision_draft['state']=='cancelled' and not revision_draft['reply']
        return
    assert revision_draft['state']=='generated' and revision_draft['reply']==revised_spoken
    if change_kind=='prior_delivery_changed_before_send':
        withdraw_previous_delivery()
        with closing(ledger.connect()) as db:
            draft=dict(db.execute('SELECT * FROM qq_peer_proactive_runs WHERE id=?',(revision_draft['id'],)).fetchone())
            assert proactive.eligibility(db,scope,config,run=draft)['reason']=='project_result_changed'
        assert not proactive.delivery(revision_draft['id'],'sending',config)
        return
    assert proactive.delivery(revision_draft['id'],'sending',config)
    assert proactive.delivery(revision_draft['id'],'sent',config,'9998')
    shown, = reflection.projects.view(EPISODE_SCOPE,config)['projects']
    assert shown['shared_words']==revised_spoken
    original, changed = shown['conclusion_history']
    assert original['conclusion']==first_conclusion and original['said_to_user']==first_spoken
    assert changed['conclusion']==final and changed['said_to_user']==revised_spoken
    assert changed['basis']['kind']=='reading' and changed['basis']['quote']==new_quote
    say(private,query,config,clock,'103',text='这句是你之前说的，后来为什么改了？',words=revised_spoken,reply_to='9999')
    context = json.JSONDecoder().raw_decode(query.call_args.args[0][0]['content'].split(REFERENCE,1)[1])[0]
    assert context['quoted_project_words']==first_spoken and context['conclusion_history']==[original,changed]
    assert context['quoted_conclusion']==original
    say(private,query,config,clock,'105',text='你后来这句话的依据是什么？',words=revised_spoken,reply_to='9998')
    current_quote=json.JSONDecoder().raw_decode(query.call_args.args[0][0]['content'].split(REFERENCE,1)[1])[0]
    assert current_quote['quoted_project_words']==revised_spoken and current_quote['quoted_conclusion']==changed
    with closing(ledger.connect()) as db:
        assert not reflection.projects.shareable_conclusion(db,ROLE,SCOPE,config)


def test_a_result_already_spoken_in_chat_does_not_hide_a_new_conclusion(tmp_path):
    private, ledger, query, config, clock, reflection = prepare(tmp_path)
    turn = say(private,query,config,clock,'100',proposal=propose())
    deliver(ledger,turn,clock)
    original = '选一个固定连段，先数完再找反击时机。'
    turn = say(private,query,config,clock,'101',words=original,
               proposal=propose('finish',own_words=original,result_excerpt=original))
    deliver(ledger,turn,clock)
    assert current(ledger)['result_excerpt']==original

    clock[0] += 60
    quote = '会改变刀数的分支需要通过抬肩来看出后续。'
    source = scoped_seed(private,clock,config,body=quote)
    revised = '碰到会变刀数的敌人，优先看抬肩，固定连段才从数刀练起。'
    query.side_effect = None
    query.return_value = json.dumps({'updates':[],'project_update':{
        'decision':'finish','goal':GOAL,'reason':'分支让固定刀数的练法不再普遍适用。',
        'progress':'读到用抬肩辨认分支的做法。','source_id':source,'source_quote':quote,
        'conclusion':revised}},ensure_ascii=False)
    assert tick(reflection,config)=={'state':'saved'}
    with closing(ledger.connect()) as db:
        candidate = private.peer_proactive.project_result(db,(BOT,PEER,ROLE),config,clock[0])
    assert candidate['previously_shared']==original and candidate['text']==revised


def verify_project_conversation(outcome, private, ledger, query, config, clock, projects, proactive):
    from test_qq_reading_watch import watches

    config['web_search'] = True
    author = '原木河'
    condition = '看到作者原话'
    words = ('这个话题先放放。' if outcome=='hold' else
             ('等看到作者原话再跟我聊。' if outcome=='unnamed' else f'等看到作者原话再跟我聊。作者是{author}。'))

    def conversation(action, text, *, mid, reference='', author='', subject='', condition=''):
        def answer(messages, *, response_schema, **_options):
            result = dict.fromkeys(response_schema['required'])
            assert 'project_conversation' in result
            assert GOAL in messages[0]['content']
            result.update(say='好，这个先放放。',translation='好，这个先放放。',
                          project_conversation={'action':action,'quote':text,'condition':condition,
                                                'author':author,'subject':subject})
            return json.dumps(result,ensure_ascii=False)
        query.side_effect = answer
        return asyncio.run(private.reply({**message(mid,text),'timestamp':int(clock[0]),'reply_to':reference},config))

    action = 'hold' if outcome=='hold' else 'wait'
    named_author = outcome in ('wait','cancel_ready')
    ack = conversation(action,words,mid='102',reference='' if outcome=='hold' else '9999',
        author=author if named_author else '', subject='示例游戏' if outcome!='hold' else '',
        condition=condition if outcome!='hold' else '')
    assert ack['state']=='generated'
    project, = projects.view(EPISODE_SCOPE,config)['projects']
    assert project['conversation']['state']==action
    with closing(ledger.connect()) as db:
        assert projects.conversation_links(db,ROLE,SCOPE,config)=={'https://example.com/article'}
        assert not projects.conversation_links(db,ROLE,BOT+':private:111111111',config)
    all_watches = watches(private)
    assert len(all_watches)==int(named_author)
    deliver(ledger,ack['id'],clock)

    if outcome=='unnamed':
        assert '哪位作者' in ack['reply']
        return
    if outcome=='hold':
        clock[0]+=10
        resumed = conversation('resume','现在可以继续聊这件事了。',mid='103',reference='9999')
        assert resumed['state']=='generated' and 'conversation' not in projects.view(EPISODE_SCOPE,config)['projects'][0]
        return

    assert all_watches[0]['source_author']==author and all_watches[0]['topic']=='示例游戏'
    article = ARTICLE+'-original'
    direct_quote = '我设计连击停顿，就是想让新玩家能自己找到反击的时机。'
    private.web.lookup = AsyncMock(return_value={'state':'ready','sources':[{'url':article}],
        'text':f'Title: 示例游戏开发手记\nURL: {article}\n{direct_quote}'})
    private.reading.reader.read = AsyncMock(return_value=page(url=article,text=direct_quote,author='另一位作者'))
    query.reset_mock()
    clock[0]+=86400
    assert asyncio.run(proactive.tick(BOT,config))=={'state':'watch_waiting'}
    query.assert_not_awaited()
    assert watches(private)[0]['last_result']=='author_unverified'
    assert private.web.lookup.call_args.args[0]==f'示例游戏 {author} 原文'
    private.reading.reader.read.return_value=page(url=article,text=direct_quote,author=author)
    query.side_effect=None
    natural = '我找到原木河自己的说法了。“'+direct_quote+'”'
    query.return_value=json.dumps({'respond':True,'action':None,'source':1,'quote':'另一段正文没有这样说过。',
                                   'say':'我找到了。','translation':'我找到了。'},ensure_ascii=False)
    clock[0]+=86400
    assert asyncio.run(proactive.tick(BOT,config))=={'state':'watch_waiting'}
    assert 'conversation' in projects.view(EPISODE_SCOPE,config)['projects'][0]
    query.return_value=json.dumps({'respond':True,'action':None,'source':1,'quote':direct_quote,'say':natural,
                                   'translation':natural},ensure_ascii=False)
    clock[0]+=86400
    actual = asyncio.run(proactive.tick(BOT,config))
    assert actual['state']=='generated' and direct_quote in actual['reply'] and actual['reply'].endswith(article)
    assert 'conversation' in projects.view(EPISODE_SCOPE,config)['projects'][0]
    if outcome=='cancel_ready':
        paused = conversation('hold','这件事先别查了。',mid='103',reference='9999')
        assert paused['state']=='generated'
        assert watches(private)[0]['state']=='cancelled'
        assert not proactive.delivery(actual['id'],'sending',config)
        assert projects.view(EPISODE_SCOPE,config)['projects'][0]['conversation']['state']=='hold'
        return
    assert proactive.delivery(actual['id'],'sending',config) and proactive.delivery(actual['id'],'sent',config,'9998')
    assert 'conversation' not in projects.view(EPISODE_SCOPE,config)['projects'][0]


@pytest.mark.parametrize('present_later', [False, True])
def test_delivered_result_can_be_recalled_after_starting_a_different_project(tmp_path, present_later):
    private, ledger, query, config, clock, _ = prepare(tmp_path)
    started = say(private, query, config, clock, '100', proposal=propose())
    deliver(ledger, started, clock)

    result_text = '新手先练两件事。看肩膀读起手，等最后一击收势再找反击空档。'
    decision = '我把入门推荐收尾了。'
    question = '那份推荐整理好了吗？'
    finished = say(private, query, config, clock, '101', text=question,
                   words=decision if present_later else decision + result_text,
                   proposal=propose('finish', source_quote=question, own_words=decision,
                                    progress='完成一份两条建议的短指南。',
                                    result_excerpt=None if present_later else result_text))
    assert current(ledger)['result_excerpt'] == ''
    deliver(ledger, finished, clock, receipt='1301')
    if present_later:
        assert current(ledger)['result_excerpt'] == ''
        question = '那你能讲讲这份指南吗？'
        decision = '我把整理好的两条给你。'
        finished = say(private, query, config, clock, '102', text=question, words=decision + result_text,
                       proposal=propose('present', source_quote=question, own_words=decision, result_excerpt=result_text))
        deliver(ledger, finished, clock, receipt='1302')
    assert current(ledger)['result_excerpt'] == result_text
    assert current(ledger)['progress'] == '完成一份两条建议的短指南。'

    fresh_goal = '整理几篇关于怪物设计的访谈'
    fresh_words = '接下来我想找几篇谈怪物设计的访谈。'
    fresh = say(private, query, config, clock, '103', words=fresh_words,
                proposal=propose(goal=fresh_goal, own_words=fresh_words))
    deliver(ledger, fresh, clock)
    ledger.new_topic(BOT, PEER, ROLE, 0)
    question = '上次那份整理能再给我看看吗？'
    say(private, query, config, clock, '104', text=question, words=result_text)
    messages = query.call_args.args[0]
    context = json.JSONDecoder().raw_decode(messages[0]['content'].split(REFERENCE, 1)[1])[0]
    assert context['goal'] == fresh_goal
    assert context['last_completed_result']['goal'] == GOAL
    assert context['last_completed_result']['text'] == result_text
    assert all(result_text not in row['content'] for row in messages[1:])

    named_question = '你以前做的「' + GOAL + '」是什么结论？'
    say(private, query, config, clock, '106', text=named_question, words=result_text)
    context = json.JSONDecoder().raw_decode(query.call_args.args[0][0]['content'].split(REFERENCE, 1)[1])[0]
    assert context['goal'] == fresh_goal and context['named_earlier_project']['shared_words'] == result_text
    say(private, query, config, clock, '108', text='你那时为什么这么说？', words=result_text,
        reply_to='1302' if present_later else '1301')
    context = json.JSONDecoder().raw_decode(query.call_args.args[0][0]['content'].split(REFERENCE, 1)[1])[0]
    assert context['named_earlier_project']['shared_words'] == result_text
    schema = query.call_args.kwargs['response_schema']['properties']['project_update']
    assert schema['anyOf'][1]['properties']['decision']['enum'] == ['disagree', 'settle']

    with closing(ledger.connect()) as db, db:
        db.execute('INSERT INTO qq_episode_exclusions(kind,bot_id,target_id,character_id,turn_id,created_at) VALUES(?,?,?,?,?,?)',
                   (*EPISODE_SCOPE, finished, clock[0]))
    say(private, query, config, clock, '107', text=named_question, words='我现在手头这件还在做。')
    context = json.JSONDecoder().raw_decode(query.call_args.args[0][0]['content'].split(REFERENCE, 1)[1])[0]
    assert context['goal'] == fresh_goal and 'last_completed_result' not in context
    assert 'named_earlier_project' not in context


@pytest.mark.parametrize('route', ['named_then_bare', 'quoted_then_quoted', 'wrong_target'])
def test_an_old_discussion_can_continue_without_moving_the_current_project(tmp_path, route):
    private, ledger, query, config, clock, reflection = prepare(tmp_path)
    sub = subscription(private.reading.store, query='魂类游戏')
    start = say(private, query, config, clock, '100', proposal=propose(next_read=None))
    deliver(ledger, start, clock, receipt='800')
    first_result = '新手可以先数固定连段，再练找反击空当。'
    finish = say(private, query, config, clock, '101', words=first_result, proposal=propose(
        'finish', own_words=first_result, next_read=None, result_excerpt=first_result))
    deliver(ledger, finish, clock, receipt='801')
    old_project = current(ledger)

    fresh_goal = '整理怪物设计师谈动画的访谈'
    focus = '找设计师解释不同起手动作的文章'
    plan = {'subscription_id': sub['id'], 'focus': focus}
    words = '我准备找几篇讲怪物动画设计的访谈。'
    start = say(private, query, config, clock, '102', words=words,
                proposal=propose(goal=fresh_goal, own_words=words, next_read=plan))
    deliver(ledger, start, clock, receipt='802')
    fresh_project = current(ledger)
    ledger.new_topic(BOT, PEER, ROLE, 0)

    objection = '我的问题是数刀时会顾不上收势，所以我宁愿先观察动作。'
    reference = '801' if route == 'quoted_then_quoted' else ''
    text = objection if reference else '说回「'+GOAL+'」。'+objection
    words = '我懂你看收势的理由。对还跟不上节奏的人，我仍会先用固定连段。'
    choice_goal = fresh_goal if route == 'wrong_target' else GOAL
    opened = say(private, query, config, clock, '103', text=text, words=words, reply_to=reference,
                 proposal=propose('disagree', goal=choice_goal, own_words=words, source_quote=objection,
                                  progress='先练节奏还是先练观察收势。'))
    field = query.call_args.kwargs['response_schema']['properties']['project_update']['anyOf'][1]['properties']
    assert field['decision']['enum'] == ['disagree', 'settle'] and 'next_read' not in field

    def projects():
        return {item['id']: item for item in reflection.projects.view(EPISODE_SCOPE, config)['projects']}

    assert 'open_difference' not in projects()[old_project['root_revision']]
    deliver(ledger, opened, clock, receipt='803')
    assert current(ledger) == fresh_project
    if route == 'wrong_target':
        assert all('open_difference' not in item for item in projects().values())
        return
    assert projects()[old_project['root_revision']]['open_difference']['their_words'] == objection
    assert 'open_difference' not in projects()[fresh_project['root_revision']]

    if route == 'quoted_then_quoted':
        ledger.new_topic(BOT, PEER, ROLE, 1)
    agreement = '那确实，跟不上节奏时先数固定连段也好。'
    words = '对，跟得上以后再把注意力挪到收势上。'
    reply_to = '803' if route == 'quoted_then_quoted' else ''
    settled = say(private, query, config, clock, '104', text=agreement, words=words, reply_to=reply_to,
                  proposal=propose('settle', own_words=words, source_quote=agreement,
                                   progress='刚入门时可以先用固定连段练节奏。'))
    context = json.JSONDecoder().raw_decode(query.call_args.args[0][0]['content'].split(REFERENCE, 1)[1])[0]
    assert context['named_earlier_project']['open_difference']['their_words'] == objection
    if route == 'named_then_bare':
        text = '换个话题，手头那份访谈先找这两位设计师吧。'
        words = '好，我先留意这两位的文章。'
        new_step = say(private, query, config, clock, '105', text=text, words=words,
                       proposal=propose('advance', goal=fresh_goal, source_quote=text, own_words=words,
                                        progress='有了两位想了解的设计师。', next_read=plan))
        deliver(ledger, new_step, clock, receipt='805')
    before_receipt = current(ledger)
    deliver(ledger, settled, clock, receipt='804')
    assert current(ledger) == before_receipt
    assert projects()[fresh_project['root_revision']]['planned_reading'] == focus
    old = projects()[old_project['root_revision']]
    assert 'open_difference' not in old and old['settled_difference']['their_words'] == agreement
    assert old['shared_words'] == first_result


@pytest.mark.parametrize('outcome', ['plain', 'quote', 'bare_disagreement', 'repeated_result', 'invented_source', 'uncertain'])
def test_a_concrete_counterexample_can_change_a_completed_project_in_chat(tmp_path, outcome):
    private, ledger, query, config, clock, reflection = prepare(tmp_path)
    started = say(private, query, config, clock, '100', proposal=propose())
    deliver(ledger, started, clock)
    initial = '我会先教新手数完连段，再练找反击空当。'
    finished = say(private, query, config, clock, '101', words=initial,
                   proposal=propose('finish', own_words=initial, result_excerpt=initial))
    deliver(ledger, finished, clock, receipt='1401')
    prior = current(ledger)

    counterexample = '我昨天试过，同一个抬手有时接两刀，有时接四刀。'
    text = '我不同意。' if outcome == 'bare_disagreement' else counterexample
    changed = '这样的话，我只建议数固定连段。遇到会变招的，等最后一次收势。'
    reason = '她说同一个抬手后有两种刀数，数连段的练法要加条件。'
    source_quote = '这个例子只存在于模型的提案里。' if outcome == 'invented_source' else text
    words = ('哪种情况最容易数错？' if outcome == 'bare_disagreement' else
             initial if outcome == 'repeated_result' else changed)
    update = None if outcome == 'bare_disagreement' else propose(
        'finish', source_quote=source_quote, own_words=words, result_excerpt=words,
        reason=reason, progress='把数连段的方法限定在没有分支的敌人上。')
    uid = say(private, query, config, clock, '102', text=text, words=words, proposal=update,
              reply_to='1401' if outcome == 'quote' else '')
    assert initial in query.call_args.args[0][0]['content']
    assert 'Reconsidering your conclusion' in query.call_args.args[0][0]['content']
    assert current(ledger)['revision'] == prior['revision']
    deliver(ledger, uid, clock, state='uncertain' if outcome == 'uncertain' else 'sent', receipt='1402')
    latest = current(ledger)
    if outcome not in ('plain', 'quote'):
        assert latest['revision'] == prior['revision'] and latest['result_excerpt'] == initial
        return

    assert latest['root_revision'] == prior['root_revision'] and latest['revision'] == prior['revision'] + 1
    assert latest['evidence_quote'] == counterexample and latest['result_excerpt'] == changed
    assert latest['decision'] == 'finish' and not latest['source_digest']
    say(private, query, config, clock, '103', text='后来是怎么改主意的？', words=changed)
    context = json.JSONDecoder().raw_decode(query.call_args.args[0][0]['content'].split(REFERENCE, 1)[1])[0]
    assert context['last_completed_result']['text'] == changed
    assert context['conversation_evidence'] == {
        'their_words': counterexample, 'your_reason': reason, 'your_conclusion': changed,
    }
    first, second = context['conclusion_history']
    assert first['conclusion'] == initial and second['reason'] == reason
    assert second['basis'] == {'kind': 'conversation', 'quote': counterexample}
    project, = reflection.projects.view(EPISODE_SCOPE, config)['projects']
    assert project['shared_words'] == changed and project['conversation_evidence']['their_words'] == counterexample
    assert not reflection.projects.view(('private', BOT, '111111111', ROLE), config)['projects']
    with closing(ledger.connect()) as db:
        assert not reflection.projects.shareable_conclusion(db, ROLE, SCOPE, config)


@pytest.mark.parametrize('outcome', ['invented_excerpt', 'delivery_uncertain', 'changed_before_delivery', 'still_in_progress'])
def test_only_an_actual_confirmed_result_is_saved(tmp_path, outcome):
    private, ledger, query, config, clock, _ = prepare(tmp_path)
    started = say(private, query, config, clock, '100', proposal=propose())
    deliver(ledger, started, clock)
    words = '先聊聊我整理出来的这两条。'
    actual = '观察抬肩识别起手，等收势再反击。'
    proposed = '这是模型想写但没有发出去的一段。' if outcome == 'invented_excerpt' else actual
    finished = say(private, query, config, clock, '101', words=words + actual,
                   proposal=propose('advance' if outcome == 'still_in_progress' else 'finish',
                                    own_words=words, progress='整理出两条。', result_excerpt=proposed))
    if outcome == 'changed_before_delivery':
        with closing(ledger.connect()) as db, db:
            db.execute('UPDATE qq_turns SET reply=? WHERE id=?', (words, finished))
    deliver(ledger, finished, clock, state='uncertain' if outcome == 'delivery_uncertain' else 'sent')
    assert current(ledger)['result_excerpt'] == ''


@pytest.mark.parametrize('outcome', ['keeps_view', 'uncertain', 'settled', 'revised'])
def test_a_genuine_difference_can_be_recalled_without_changing_the_conclusion(tmp_path, outcome):
    private, ledger, query, config, clock, reflection = prepare(tmp_path)
    turn = say(private, query, config, clock, '100', proposal=propose())
    deliver(ledger, turn, clock)
    initial = '新手先数固定连段的刀数，再找反击空当。'
    turn = say(private, query, config, clock, '101', words=initial,
               proposal=propose('finish', own_words=initial, result_excerpt=initial))
    deliver(ledger, turn, clock, receipt='801')
    prior = current(ledger)
    their_words = '我每次数到一半就顾不上看动作了，直接看收势对我更轻松。'
    her_words = '对你来说看收势更轻松。我还是会让完全没节奏的新手先试试数固定连段。'
    point = '入门先练节奏，还是直接看收势。'
    reason = '完全不熟悉节奏时，固定连段还是可以用来练计数。'
    turn = say(private, query, config, clock, '102', text=their_words, words=her_words, reply_to='801',
               proposal=propose('disagree', source_quote=their_words, own_words=her_words,
                                reason=reason, progress=point, result_excerpt=None))
    projects = reflection.projects
    assert 'open_difference' not in projects.view(EPISODE_SCOPE, config)['projects'][0]
    deliver(ledger, turn, clock, state='uncertain' if outcome == 'uncertain' else 'sent')
    assert current(ledger) == prior

    def view():
        project, = projects.view(EPISODE_SCOPE, config)['projects']
        return project

    if outcome == 'uncertain':
        assert 'open_difference' not in view()
        return
    expected = {'their_words': their_words, 'your_words': her_words, 'your_reason': reason, 'point': point}
    assert view()['open_difference'] == expected
    assert not projects.view(('private', BOT, '111111111', ROLE), config)['projects']
    with closing(ledger.connect()) as db:
        assert not projects.shareable_conclusion(db, ROLE, SCOPE, config)

    if outcome == 'settled':
        from server.qq_backup_center import QQBackupCenter

        config_path = tmp_path / 'discussion-config.json'
        config_path.write_text(json.dumps(config), encoding='utf-8')
        cards = tmp_path / 'discussion-cards'
        cards.mkdir()
        backup = QQBackupCenter(private, config_path, cards=cards, shared_memory=tmp_path / 'discussion-memory.sqlite3')
        snapshot = backup.create('d'*32)
        with closing(ledger.connect()) as db, db:
            db.execute('DELETE FROM qq_character_project_discussions')
        plan = backup.preview(snapshot['id'], ['history', 'memory'])
        assert backup.restore(plan['plan_token'])['state'] == 'completed'
        assert view()['open_difference'] == expected

        agreed = '我同意刚入门可以先数固定连段。我说的是已经能看出收势的时候。'
        reply = '那我们想的一样，分开看刚入门和已经能读招的时候。'
        turn = say(private, query, config, clock, '103', text=agreed, words=reply,
                   proposal=propose('settle', source_quote=agreed, own_words=reply, result_excerpt=None,
                                    progress='刚入门可以从数固定连段开始。'))
        deliver(ledger, turn, clock)
        assert view()['settled_difference']['their_words'] == agreed and 'open_difference' not in view()
        assert current(ledger) == prior
        assert not backup.preview(snapshot['id'], ['history', 'memory'])['has_changes']
    elif outcome == 'revised':
        evidence = '我试了你说的那只怪，它有两个分支，虽然每个分支里面刀数固定。'
        reply = '那我会让他们先分清它接的是哪一支，再去数刀。'
        turn = say(private, query, config, clock, '103', text=evidence, words=reply,
                   proposal=propose('finish', source_quote=evidence, own_words=reply, result_excerpt=reply))
        deliver(ledger, turn, clock)
        assert view()['shared_words'] == reply and 'open_difference' not in view()
    else:
        say(private, query, config, clock, '103', text='上次练连段，我们分歧在哪里？', words=her_words)
        context = json.JSONDecoder().raw_decode(query.call_args.args[0][0]['content'].split(REFERENCE, 1)[1])[0]
        assert context['open_difference'] == expected and context['last_completed_result']['text'] == initial
