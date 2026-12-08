"""Verify unfinished QQ threads through ordinary replies and delivery receipts."""

import asyncio
from contextlib import closing
from datetime import datetime
import json

import pytest

from server.qq_episode_followups import CONTRACT, RECENT_SECONDS
from server.qq_peer_proactive import DEFAULTS, TZ
from test_qq_channel import BOT, PEER, fixture, message


ROLE = 'lou-codevein2'
SCOPE = ('private', BOT, PEER, ROLE)
PLAN = '我明天再试试二阶段会偷袭的那个 Boss。'
PROGRESS = '还在挑战二阶段会偷袭的 Boss，准备明天再试。'
CONTINUE = '我又试了几次，现在卡在最后一下。'


def choice(operation, quote, *, item_id=None, progress=''):
    return {'operation': operation, 'item_id': item_id, 'progress': progress, 'quote': quote}


def ready(tmp_path, *, automatic=True):
    private, ledger, query, _, _, config = fixture(tmp_path)
    now = [1800000000.0]
    private.clock = lambda: now[0]
    private.episodes.change(SCOPE, 0, 'configure', enabled=True, automatic=automatic, capture=True)
    return private, ledger, query, config, now


def reply(private, query, config, now, mid, text, *, followup=None, say='嗯，接着聊。', reply_to=''):
    answer = {'action': None, 'say': say, 'translation': say}
    if not reply_to:
        answer['episode_summary'] = None
    if followup is not None or not reply_to:
        answer['episode_followup'] = followup
    query.return_value = json.dumps(answer, ensure_ascii=False)
    result = asyncio.run(private.reply({**message(mid, text=text), 'timestamp': int(now), 'reply_to': reply_to}, config))
    assert result['state'] == 'generated' and result['reply'] == say
    return result


def deliver(ledger, result, state='sent', *, now, receipt='200'):
    assert ledger.delivery(result['id'], 'sending')
    assert ledger.delivery(result['id'], state, receipt if state == 'sent' else '', now=now)


def state(ledger, turn_id):
    with closing(ledger.connect()) as db:
        row = db.execute('SELECT state FROM qq_episode_followups WHERE turn_id=?', (turn_id,)).fetchone()
        return row['state'] if row else None


def offered(query):
    system = query.call_args.args[0][0]['content']
    return json.JSONDecoder().raw_decode(system.split(CONTRACT, 1)[1])[0]


def test_next_day_continues_and_retires_the_right_topic(tmp_path):
    private, ledger, query, config, now = ready(tmp_path)
    opened = reply(private, query, config, now[0], '100', PLAN, followup=choice('open', PLAN, progress=PROGRESS))
    assert state(ledger, opened['id']) == 'pending'
    deliver(ledger, opened, now=now[0])

    now[0] += 86400
    updated = reply(private, query, config, now[0], '101', CONTINUE, followup=choice('update', CONTINUE,
        item_id=opened['id'], progress='二阶段会偷袭的 Boss，现在卡在最后一下。'))
    assert [item['progress'] for item in offered(query)] == [PROGRESS]
    deliver(ledger, updated, now=now[0])

    now[0] += 3600
    finished = reply(private, query, config, now[0], '102', '终于过了', followup=choice('close', '终于过了',
        item_id=updated['id']), say='成了？最后那一下也稳住了！')
    item, = offered(query)
    assert item['item_id'] == updated['id'] and '现在卡在最后一下' in item['progress']
    deliver(ledger, finished, now=now[0])

    now[0] += 3600
    reply(private, query, config, now[0], '103', '晚上好', say='来啦。')
    assert offered(query) == []
    assert query.await_count == 4


@pytest.mark.parametrize('delivery_state', ['sent', 'failed'])
def test_normal_reply_can_use_the_confirmed_clarification_outside_recent_dialogue(tmp_path, delivery_state):
    from test_qq_affect import mood_answer

    private, ledger, query, config, now = ready(tmp_path)
    config['context_turns'] = 1
    private.affect.configure(SCOPE, 0, True)
    earlier = '好，二阶段的偷袭我记得。'
    opened = reply(private, query, config, now[0], '100', PLAN, say=earlier,
                   followup=choice('open', PLAN, progress=PROGRESS))
    deliver(ledger, opened, now=now[0])

    now[0] += 3600
    corrected_words = '我说的是第三段加速，还是同一个 Boss。'
    query.return_value = mood_answer('懂了，是第三段加速。',
                                     repair={'earlier': earlier, 'clarification': corrected_words})
    correction = asyncio.run(private.reply({**message('101', text=corrected_words + '我今天还买了面包。'),
                                            'reply_to': '200', 'timestamp': int(now[0])}, config))
    deliver(ledger, correction, delivery_state, now=now[0], receipt='201')
    later = reply(private, query, config, now[0], '102', '我先去吃饭。')
    deliver(ledger, later, now=now[0], receipt='202')

    now[0] += 86400
    reply(private, query, config, now[0], '103', '接着昨天那个 Boss 聊。')
    item, = offered(query)
    assert item['item_id'] == opened['id']
    if delivery_state == 'sent':
        assert item['later_clarification']['words'] == corrected_words
        progress = '那一段试过了，现在卡在收尾。'
        quoted = reply(private, query, config, now[0], '104', progress, reply_to='201',
                       followup=choice('update', progress, item_id=opened['id'], progress=progress))
        assert [item['item_id'] for item in offered(query)] == [opened['id']]
        assert state(ledger, quoted['id']) == 'pending'
        private.episodes.change(SCOPE, 1, 'exclude', id=correction['id'], excluded=True)
        reply(private, query, config, now[0], '105', '接着说。')
        item, = offered(query)
    assert 'later_clarification' not in item


def test_ambiguous_update_preserves_both_topics_and_explicit_stop_closes_one(tmp_path):
    private, ledger, query, config, now = ready(tmp_path)
    first = reply(private, query, config, now[0], '100', PLAN, followup=choice('open', PLAN, progress=PROGRESS))
    deliver(ledger, first, now=now[0])
    second_plan = '明天我也要继续打空洞骑士的竞技场。'
    second_progress = '空洞骑士的竞技场还没打完，明天继续。'
    second = reply(private, query, config, now[0], '101', second_plan, followup=choice('open', second_plan,
        progress=second_progress))
    deliver(ledger, second, now=now[0])
    now[0] += 86400

    vague = reply(private, query, config, now[0], '102', '终于过了', say='漂亮！这下能松口气了。')
    assert {item['progress'] for item in offered(query)} == {PROGRESS, second_progress}
    assert state(ledger, vague['id']) is None
    deliver(ledger, vague, now=now[0])

    stopped_text = '二阶段那个 Boss 我先不玩了。'
    stopped = reply(private, query, config, now[0], '103', stopped_text,
                    followup=choice('close', stopped_text, item_id=first['id']))
    deliver(ledger, stopped, now=now[0])
    reply(private, query, config, now[0], '104', '今天还有什么好玩的')
    assert [item['progress'] for item in offered(query)] == [second_progress]


def test_next_day_ordinal_recovers_a_delivered_option_outside_recent_context(tmp_path):
    private, ledger, query, config, now = ready(tmp_path)
    config['context_turns'] = 1
    now[0] = datetime(2026, 11, 28, 23, 40, tzinfo=TZ).timestamp()
    plan = '这俩方案先留着，明天我再选。'
    options = '第一种是每天问一句。第二种是碰到新进展再接着聊，这样有话可说。'
    delivered_options = ['第一种，每天问一句。', '第二种，有新进展再聊。这样每次开口都有事可说。']
    progress = '续聊的两个方案还没定。'
    opened = reply(private, query, config, now[0], '100', plan, say=options,
                   followup=choice('open', plan, progress=progress))

    def date_turn(result):
        with closing(ledger.connect()) as db, db:
            db.execute('UPDATE qq_turns SET created_at=? WHERE id=?', (now[0], result['id']))

    def confirm(result):
        date_turn(result)
        deliver(ledger, result, now=now[0])

    date_turn(opened)
    assert ledger.delivery(opened['id'], 'sending')
    assert ledger.delivery(opened['id'], 'sent', '200', message_ids=['201'],
                           message_parts=delivered_options, now=now[0])
    now[0] += 120
    next_words = '先看看我有没有漏掉什么，两个都还可以。'
    updated = reply(private, query, config, now[0], '101', next_words,
                    followup=choice('update', next_words, item_id=opened['id'], progress=progress))
    assert offered(query)[0]['your_last_delivered_reply_excerpt'] == '\n'.join(delivered_options)
    confirm(updated)
    now[0] += 120
    unrelated = reply(private, query, config, now[0], '102', '外面有点冷。', say='回来暖和暖和。')
    assert 'your_last_delivered_reply_excerpt' not in offered(query)[0]
    confirm(unrelated)
    now[0] += 1500
    current = '还是昨天第二个吧。'
    final_say = '好，有新进展再接着聊。这样每次开口都有点东西可说。'

    def answer(messages, **_):
        system = messages[0]['content']
        item, = json.JSONDecoder().raw_decode(system.split(CONTRACT, 1)[1])[0]
        assert item['item_id'] == updated['id'] and item['last_words'] == next_words
        assert item['earlier_words'] == plan
        assert item['your_earlier_delivered_reply_excerpt'] == '\n'.join(delivered_options)
        assert item['earlier_at_beijing'] == '2026-11-28T23:40+08:00'
        assert 'Current QQ message time in Beijing: 2026-11-29T00:09+08:00' in system
        assert all(options not in message['content'] for message in messages[1:])
        return json.dumps({'action': None, 'say': final_say, 'translation': final_say, 'episode_summary': None,
                           'episode_followup': choice('close', current, item_id=item['item_id'])})

    query.side_effect = answer
    result = asyncio.run(private.reply({**message('103', text=current), 'timestamp': int(now[0])}, config))
    assert result['reply'] == final_say
    confirm(result)
    assert state(ledger, result['id']) == 'saved' and query.await_count == 4


@pytest.mark.parametrize('quoted_id', ['100', '201'])
def test_ordinary_qq_quote_selects_the_current_version_of_its_unfinished_topic(tmp_path, quoted_id):
    private, ledger, query, config, now = ready(tmp_path)
    config['context_turns'] = 0
    opening = '先试闪避，第二种是等它打完再接近。'
    opened = reply(private, query, config, now[0], '100', PLAN, say=opening,
                   followup=choice('open', PLAN, progress=PROGRESS))
    assert ledger.delivery(opened['id'], 'sending')
    assert ledger.delivery(opened['id'], 'sent', '200', message_ids=['201'],
                           message_parts=['先试闪避。', '第二种是等它打完再接近。'], now=now[0])
    now[0] += 120
    updated = reply(private, query, config, now[0], '101', CONTINUE, followup=choice('update', CONTINUE,
        item_id=opened['id'], progress='二阶段会偷袭的 Boss，现在卡在最后一下。'))
    deliver(ledger, updated, now=now[0], receipt='211')
    other_words = '晚上还想试试空洞骑士竞技场。'
    other = reply(private, query, config, now[0], '102', other_words,
                  followup=choice('open', other_words, progress='空洞骑士竞技场还没打。'))
    deliver(ledger, other, now=now[0], receipt='212')

    now[0] += 86400
    result = reply(private, query, config, now[0], '103', '这样试真的过了！', reply_to=quoted_id,
                   followup=choice('close', '真的过了', item_id=updated['id']), say='终于过啦！')
    assert [item['item_id'] for item in offered(query)] == [updated['id']]
    assert 'episode_summary' not in query.await_args.kwargs['response_schema']['properties']
    assert state(ledger, result['id']) == 'pending'
    deliver(ledger, result, now=now[0], receipt='213')

    ignored = reply(private, query, config, now[0], '104', '这一条说得真对。', reply_to=quoted_id)
    assert state(ledger, ignored['id']) is None
    assert 'episode_followup' not in query.await_args.kwargs['response_schema']['properties']
    reply(private, query, config, now[0], '105', '晚上好。')
    assert [item['item_id'] for item in offered(query)] == [other['id']]


def test_settled_choice_can_be_recalled_after_the_active_topic_ends(tmp_path):
    from server.qq_episode_followups import open_items
    from test_qq_auto_web import plan, reply as tool_reply
    from test_qq_episodes import Encoder

    private, ledger, query, config, now = ready(tmp_path)
    private.episodes.encoder = Encoder()
    config['context_turns'] = 0
    opening = '先把两种续聊方式放着，明天再选。'
    alternatives = '第一种是每天定时问。第二种是有新进展再聊，聊起来也有内容。'
    opened = reply(private, query, config, now[0], '100', opening, say=alternatives,
                   followup=choice('open', opening, progress='续聊方式有两个候选。'))
    deliver(ledger, opened, now=now[0], receipt='200')
    now[0] += 86400
    reason = '我做事正专心的时候不喜欢被打断。'
    revised = reply(private, query, config, now[0], '101', reason,
                    followup=choice('update', reason, item_id=opened['id'], progress='还在选续聊方式。'))
    deliver(ledger, revised, now=now[0], receipt='201')
    now[0] += 60
    words = '就定第二种吧。'
    picked = reply(private, query, config, now[0], '102', words, reply_to='200', say='好，有新进展再聊。',
                   followup=choice('resolve', words, item_id=revised['id'], progress='有新进展再接着聊。'))
    assert all(item['id'] != picked['id'] for item in private.episodes.candidates(SCOPE, include_decisions=True))
    deliver(ledger, picked, now=now[0], receipt='202')
    with closing(ledger.connect()) as db:
        assert open_items(db, SCOPE, 0, now[0]) == []
    ledger.new_topic(*SCOPE[1:], 0)
    now[0] += RECENT_SECONDS + 1

    answer = '你说专心做事时不想被打断。第二种等有新进展才开口，正好合适。'

    def recall(messages, **_):
        if query.await_count == 4:
            return plan('conversation_recall', '上次定下的续聊方式和选择原因')
        evidence = messages[-1]['content']
        assert all(value in evidence for value in (picked['id'], words, alternatives, reason, '有新进展再接着聊。'))
        return tool_reply(translation=answer)

    query.side_effect = recall
    result = asyncio.run(private.reply({**message('103', text='那两种续聊方式，当时为什么选第二种？'),
                                        'timestamp': int(now[0])}, config))
    assert result['reply'] == answer and query.await_count == 5
    passive = private.episodes.search(SCOPE, '续聊方式', batch=0, include_decisions=False)
    assert all(item['id'] != picked['id'] for item in passive['entries'])
    private.episodes.change(SCOPE, 1, 'exclude', id=opened['id'], excluded=True)
    recalled = private.episodes.search(SCOPE, '续聊方式', batch=0)
    assert all(item['id'] != picked['id'] for item in recalled['entries'])


@pytest.mark.parametrize('delivery_state', ['failed', 'uncertain'])
def test_bad_quotes_foreign_items_and_unconfirmed_delivery_cannot_change_the_record(tmp_path, delivery_state):
    private, ledger, query, config, now = ready(tmp_path)
    bad_quote = reply(private, query, config, now[0], '100', '今天挺累的',
                      followup=choice('open', PLAN, progress=PROGRESS))
    assert state(ledger, bad_quote['id']) is None
    deliver(ledger, bad_quote, now=now[0])

    failed = reply(private, query, config, now[0], '101', PLAN, followup=choice('open', PLAN, progress=PROGRESS))
    if delivery_state == 'uncertain':
        assert ledger.delivery(failed['id'], 'sending')
        assert ledger.delivery(failed['id'], 'uncertain', '201', message_ids=[],
                               message_parts=['嗯，接着聊。'], now=now[0])
    else:
        deliver(ledger, failed, 'failed', now=now[0])
    shutdown = reply(private, query, config, now[0], '102', '不打了',
                     followup=choice('close', '不打了', item_id=failed['id']))
    assert offered(query) == [] and state(ledger, shutdown['id']) is None


def test_exclusion_and_new_topic_remove_earlier_context(tmp_path):
    private, ledger, query, config, now = ready(tmp_path)
    opened = reply(private, query, config, now[0], '100', PLAN, followup=choice('open', PLAN, progress=PROGRESS))
    deliver(ledger, opened, now=now[0])
    private.episodes.change(SCOPE, 1, 'exclude', id=opened['id'], excluded=True)

    next_plan = '明天接着打空洞骑士竞技场。'
    next_progress = '空洞骑士竞技场还在打。'
    second = reply(private, query, config, now[0], '101', next_plan, followup=choice('open', next_plan, progress=next_progress))
    assert offered(query) == []
    deliver(ledger, second, now=now[0])
    ledger.new_topic(*SCOPE[1:], 0)

    reply(private, query, config, now[0], '102', '终于过了')
    assert offered(query) == []


def test_expired_plan_is_not_offered_or_changed_by_a_vague_reply(tmp_path):
    private, ledger, query, config, now = ready(tmp_path)
    opened = reply(private, query, config, now[0], '100', PLAN, followup=choice('open', PLAN, progress=PROGRESS))
    deliver(ledger, opened, now=now[0])
    now[0] += RECENT_SECONDS + 1
    followup = reply(private, query, config, now[0], '101', '终于过了',
                     followup=choice('close', '终于过了', item_id=opened['id']))
    assert offered(query) == [] and state(ledger, followup['id']) is None


def test_capture_without_automatic_recall_does_not_offer_unfinished_topics(tmp_path):
    private, ledger, query, config, now = ready(tmp_path, automatic=False)
    query.return_value = '{"action":null,"say":"先休息吧。","translation":"先休息吧。","episode_summary":null}'
    asyncio.run(private.reply({**message('100', text=PLAN), 'timestamp': int(now[0])}, config))
    assert 'episode_followup' not in query.call_args.kwargs['response_schema']['properties']


def proactive_ready(tmp_path, *, share_reading=False, days_before_latest=1):
    private, ledger, query, config, now = ready(tmp_path)
    now[0] = datetime(2026, 11, 27, 12, tzinfo=TZ).timestamp()

    def send(mid, text, followup=None, *, reply_to=''):
        result = reply(private, query, config, now[0], mid, text, followup=followup, reply_to=reply_to)
        with closing(ledger.connect()) as db, db:
            db.execute('UPDATE qq_turns SET created_at=? WHERE id=?', (now[0], result['id']))
        deliver(ledger, result, now=now[0])
        return result

    invitation = '我明天再打二阶段会偷袭的那个 Boss，明天可以问我。'
    opened = send('100', invitation, choice('open', invitation, progress=PROGRESS))
    private.peer_proactive.configure(SCOPE[1:], 0, **{
        **DEFAULTS, 'enabled': True, 'share_reading': share_reading, 'daily_limit': 3,
    })
    now[0] += days_before_latest*86400
    latest = send('101', '刚刚去喝了杯茶。')
    now[0] += 3*3600
    return private, ledger, query, config, now, send, opened, latest


def choose_proactive(query, selected, text):
    query.return_value = json.dumps({'action': None, 'respond': selected is not None,
        'say': text, 'translation': text, 'share_choice': selected}, ensure_ascii=False)


def test_proactive_can_pick_up_an_older_unfinished_topic_once_per_progress(tmp_path):
    private, ledger, query, config, now, send, opened, latest = proactive_ready(tmp_path)
    line = '二阶段会偷袭的那个 Boss，后来打过了吗？'
    choose_proactive(query, 1, line)
    result = asyncio.run(private.peer_proactive.tick(BOT, config))
    assert result['state'] == 'generated' and result['reply'] == line
    system = query.await_args.args[0][0]['content']
    assert '明天可以问我' in system and '喝了杯茶' in system
    assert query.await_args.kwargs['response_schema']['properties']['share_choice']['enum'] == [None, 0, 1]
    assert private.peer_proactive.delivery(result['id'], 'sending', config)
    assert private.peer_proactive.delivery(result['id'], 'sent', config, '300')
    rows = ledger.context(ledger.turn(latest['id']), 6)
    assert private.peer_proactive.context_messages(ledger.turn(latest['id']), rows)[-1]['content'] == line

    now[0] += 3*3600
    assert asyncio.run(private.peer_proactive.tick(BOT, config))['state'] == 'idle'
    new_progress = '又试了一次，目前卡在最后一刀。'
    send('102', new_progress, choice('update', new_progress, item_id=opened['id'], progress='Boss 打到最后一刀。'))
    now[0] = datetime(2026, 11, 29, 12, tzinfo=TZ).timestamp()
    choose_proactive(query, 1, '最后一刀那次打得怎么样？')
    assert asyncio.run(private.peer_proactive.tick(BOT, config))['state'] == 'generated'
    assert '明天可以问我' in query.await_args.args[0][0]['content']


def test_silence_can_defer_an_unfinished_topic_until_a_later_day(tmp_path):
    private, _, query, config, now, _, _, _ = proactive_ready(tmp_path, days_before_latest=0)
    # One unanswered contact doubles this gap, leaving both attempts inside today's contact window.
    settings=private.peer_proactive.settings(SCOPE[1:])
    private.peer_proactive.configure(SCOPE[1:],settings.pop('revision'),**(settings|{'idle_minutes':90}))
    choose_proactive(query, 0, '那杯茶香不香？')
    regular = asyncio.run(private.peer_proactive.tick(BOT, config))
    assert regular['state']=='generated'
    assert private.peer_proactive.delivery(regular['id'], 'sending', config)
    assert private.peer_proactive.delivery(regular['id'], 'sent', config, '300')

    now[0] += 3*3600
    choose_proactive(query, None, '')
    assert asyncio.run(private.peer_proactive.tick(BOT, config))['state']=='silent'
    assert query.await_args.kwargs['response_schema']['properties']['share_choice']['enum']==[None,1]
    assert asyncio.run(private.peer_proactive.tick(BOT, config))['state']=='idle'

    now[0] = datetime(2026, 11, 28, 12, tzinfo=TZ).timestamp()
    choose_proactive(query, 1, '昨天说要再打的 Boss，后来过了吗？')
    assert asyncio.run(private.peer_proactive.tick(BOT, config))['state']=='generated'


@pytest.mark.parametrize('change', ['finished', 'put_aside', 'memory_off'])
def test_followup_becomes_unavailable_if_the_friend_closes_it_or_disables_recall(tmp_path, change):
    private, _, query, config, now, send, opened, _ = proactive_ready(tmp_path)
    choose_proactive(query, 1, '那个 Boss 后来过了吗？')
    result = asyncio.run(private.peer_proactive.tick(BOT, config))
    assert result['state'] == 'generated'
    if change == 'memory_off':
        rev = private.episodes.settings(SCOPE)['revision']
        private.episodes.change(SCOPE, rev, 'configure', enabled=True, automatic=False, capture=True)
    else:
        line = '二阶段那个 Boss 已经过了。' if change == 'finished' else '那个 Boss 先不碰了，暂时也别提了。'
        send('102', line, choice('close', line, item_id=opened['id']))
    assert not private.peer_proactive.delivery(result['id'], 'sending', config)
    with closing(private.store.connect()) as db:
        status = private.peer_proactive.eligibility(db, SCOPE[1:], config)
    assert not status['unfinished']


@pytest.mark.parametrize('selected', [1, 2, None])
def test_role_can_choose_reading_an_older_topic_or_silence(tmp_path, selected):
    from test_qq_reading_shares import reading

    private, _, query, config, now, _, _, _ = proactive_ready(tmp_path, share_reading=True)
    private.reading.interests.configure(ROLE,revision=0,enabled=True,daily_limit=6)
    article = reading(private)
    line = {1: '那篇文章的明暗处理有意思。', 2: '那个会偷袭的 Boss 后来怎么样了？', None: ''}[selected]
    choose_proactive(query, selected, line)
    result = asyncio.run(private.peer_proactive.tick(BOT, config))
    assert query.await_args.kwargs['response_schema']['properties']['share_choice']['enum'] == [None, 0, 1, 2]
    assert query.await_args.kwargs['response_schema']['properties']['unfinished_choice']['enum'] == [None, 2]
    if selected is None:
        assert result['state']=='silent' and result['reply']==''
        now[0] += 3*3600
        assert asyncio.run(private.peer_proactive.tick(BOT, config))['state']=='idle'
    else:
        expected = line+'\n\n'+article['url'] if selected == 1 else line
        assert result['state']=='generated' and result['reply']==expected


@pytest.mark.parametrize('quoted',[False,True])
def test_reading_can_add_a_relevant_tip_to_an_unfinished_topic(tmp_path,quoted):
    from test_qq_reading_shares import reading

    private,ledger,model,config,now,send,opened,_=proactive_ready(tmp_path,share_reading=True)
    private.reading.interests.configure(ROLE,revision=0,enabled=True,daily_limit=6)
    article=reading(private,title='二阶段出招分析',knowledge='偷袭前会先收刀，可以从这时开始等翻滚。')
    line='你说的二阶段偷袭，我在这篇里看到一个小提示。它出招前会先收刀，可以看那一下。'
    model.return_value=json.dumps({'action':None,'respond':True,'say':line,'translation':line,
                                   'share_choice':1,'unfinished_choice':2})
    sent=asyncio.run(private.peer_proactive.tick(BOT,config))
    assert sent['state']=='generated' and sent['reply']==line+'\n\n'+article['url']
    assert private.peer_proactive.delivery(sent['id'],'sending',config)
    assert private.peer_proactive.delivery(sent['id'],'sent',config,'300')
    with closing(ledger.connect()) as db:
        record=db.execute('SELECT reading_source FROM qq_peer_proactive_runs WHERE id=?',(sent['id'],)).fetchone()
        assert json.loads(record['reading_source'])['unfinished_anchor']=='unfinished:'+opened['id']
        assert not private.peer_proactive.eligibility(db,SCOPE[1:],config)['unfinished']

    now[0]+=60
    if quoted:
        question=send('102','这篇里的动作有截图吗？',reply_to='300')
        assert state(ledger,question['id']) is None
        now[0]+=60
    words='试过了，还是只差最后一刀。'
    mid='103' if quoted else '102'
    updated=send(mid,words,choice('update',words,item_id=opened['id'],progress='Boss 二阶段只差最后一刀。'),
                 reply_to='300' if quoted else '')
    assert [item['item_id'] for item in offered(model)]==[opened['id']]
    assert state(ledger,updated['id'])=='saved'

    now[0]+=60
    words='总算打完了。'
    closed=send('104',words,choice('close',words,item_id=updated['id']),reply_to='300')
    assert [item['item_id'] for item in offered(model)]==[updated['id']]
    assert state(ledger,closed['id'])=='saved'
    now[0]+=60
    reply(private,model,config,now[0],'105','这一篇叫什么？',reply_to='300')
    assert 'episode_followup' not in model.await_args.kwargs['response_schema']['properties']


@pytest.mark.parametrize('closed_at',['drafting','before_send'])
def test_reading_with_a_tip_for_a_closed_topic_is_cancelled(tmp_path,closed_at):
    from test_qq_reading_shares import reading

    private,ledger,model,config,_,_,opened,_=proactive_ready(tmp_path,share_reading=True)
    private.reading.interests.configure(ROLE,revision=0,enabled=True,daily_limit=6)
    reading(private,title='二阶段出招分析')
    line='二阶段这里有个收刀的破绽，想起你上次卡的地方。'
    draft=json.dumps({'action':None,'respond':True,'say':line,'translation':line,
                      'share_choice':1,'unfinished_choice':2})

    def close_topic():
        with closing(ledger.connect()) as db,db:
            db.execute("UPDATE qq_episode_followups SET operation='close' WHERE turn_id=?",(opened['id'],))

    if closed_at=='drafting':
        def compose(*args,**kwargs):
            close_topic()
            return draft
        model.side_effect=compose
    else:
        model.return_value=draft
    result=asyncio.run(private.peer_proactive.tick(BOT,config))
    if closed_at=='drafting':
        assert result['state']=='cancelled' and not result['reply']
    else:
        assert result['state']=='generated'
        close_topic()
        assert not private.peer_proactive.delivery(result['id'],'sending',config)


def test_public_share_can_stand_on_its_own_after_related_topic_closes(tmp_path):
    from test_qq_reading_shares import reading

    private,ledger,model,config,now,send,opened,_=proactive_ready(tmp_path,share_reading=True)
    private.reading.interests.configure(ROLE,revision=0,enabled=True,daily_limit=6)
    finished='二阶段那个 Boss 已经过了。'
    closed=send('102',finished,choice('close',finished,item_id=opened['id']))
    assert state(ledger,closed['id'])=='saved'
    now[0]+=60
    send('103','我要去泡杯茶。')
    now[0]+=3*3600
    article=reading(private,title='二阶段',interest_topic='二阶段',knowledge='文章把几个翻滚时机解释得很清楚。')

    line='这篇把几种翻滚时机解释得挺清楚。'
    choose_proactive(model,1,line)
    draft=asyncio.run(private.peer_proactive.tick(BOT,config))
    assert draft['state']=='generated' and draft['reply'].endswith(article['url'])
    prompt=model.await_args.args[0][0]['content']
    assert finished not in prompt and '"related_dialogue":' not in prompt
    assert 'unfinished_choice' not in model.await_args.kwargs['response_schema']['properties']


def test_second_reading_stands_on_its_own_until_the_friend_updates_the_topic(tmp_path):
    from test_qq_reading_shares import reading

    private, ledger, model, config, now, send, opened, _ = proactive_ready(tmp_path, share_reading=True)
    private.reading.interests.configure(ROLE, revision=0, enabled=True, daily_limit=6)
    first = reading(private, title='二阶段', interest_topic='二阶段')
    line = '这篇二阶段的拆招，有一处可以从收刀时机试起。'
    model.return_value = json.dumps({'action': None, 'respond': True, 'say': line, 'translation': line,
                                     'share_choice': 1, 'unfinished_choice': 2})
    paired = asyncio.run(private.peer_proactive.tick(BOT, config))
    assert paired['state'] == 'generated' and paired['reply'].endswith(first['url'])
    assert private.peer_proactive.delivery(paired['id'], 'sending', config)
    assert private.peer_proactive.delivery(paired['id'], 'sent', config, '300')

    now[0] += 60
    send('102', '我今天刚泡了杯茶。')
    now[0] += 3 * 3600
    second = reading(private, 'b' * 32, title='二阶段', interest_topic='二阶段', url=first['url'] + '-2')
    choose_proactive(model, 1, '这篇值得看的是对几种起手的对照。')
    independent = asyncio.run(private.peer_proactive.tick(BOT, config))
    assert independent['state'] == 'generated' and independent['reply'].endswith(second['url'])
    system = model.await_args.args[0][0]['content']
    assert '明天可以问我' not in system and '"related_dialogue"' not in system
    assert 'unfinished_choice' not in model.await_args.kwargs['response_schema']['properties']
    assert private.peer_proactive.delivery(independent['id'], 'sending', config)
    assert private.peer_proactive.delivery(independent['id'], 'sent', config, '301')

    now[0] += 60
    revised = '那个 Boss 我打到最后一招了。'
    advanced = send('103', revised, choice('update', revised, item_id=opened['id'], progress=revised), reply_to='300')
    assert state(ledger, advanced['id']) == 'saved'
    now[0] += 86400
    third = reading(private, 'c' * 32, title='最后一招', interest_topic='二阶段', url=first['url'] + '-3')
    line = '你说的最后一招，这篇有拆得比较清楚的起手。'
    model.return_value = json.dumps({'action': None, 'respond': True, 'say': line, 'translation': line,
                                     'share_choice': 1, 'unfinished_choice': 2})
    new_tip = asyncio.run(private.peer_proactive.tick(BOT, config))
    assert new_tip['state'] == 'generated' and new_tip['reply'].endswith(third['url'])
    assert revised in model.await_args.args[0][0]['content']


def test_closed_topic_does_not_trigger_or_leak_into_a_regular_proactive_message(tmp_path):
    private, ledger, model, config, now, send, opened, _ = proactive_ready(tmp_path)
    now[0] -= 3600
    finished = '二阶段那个 Boss 已经过了，这件事不用再提。'
    closed = send('102', finished, choice('close', finished, item_id=opened['id']))
    assert state(ledger, closed['id']) == 'saved'
    now[0] += 3 * 3600
    model.reset_mock()
    assert asyncio.run(private.peer_proactive.tick(BOT, config)) == {'state': 'idle'}
    model.assert_not_awaited()

    send('103', '今天喝了朋友送的桂花茶。')
    now[0] += 3 * 3600
    line = '桂花茶闻着是不是特别香？'
    model.return_value = json.dumps({'action': None, 'respond': True, 'say': line, 'translation': line})
    draft = asyncio.run(private.peer_proactive.tick(BOT, config))
    assert draft['state'] == 'generated' and draft['reply'] == line
    prompt = model.await_args.args[0][0]['content']
    assert '桂花茶' in prompt and finished not in prompt and '明天可以问我' not in prompt


@pytest.mark.parametrize('closed_at', ['drafting', 'before_send', 'after_send'])
def test_share_with_related_dialogue_drops_that_link_when_topic_closes(tmp_path, closed_at):
    from test_qq_reading_shares import reading

    private, ledger, model, config, _, _, opened, _ = proactive_ready(tmp_path, share_reading=True)
    private.reading.interests.configure(ROLE, revision=0, enabled=True, daily_limit=6)
    article = reading(private, title='二阶段', interest_topic='二阶段')
    line = '这篇二阶段的拆招还挺清楚。'

    def close_topic():
        with closing(ledger.connect()) as db, db:
            db.execute("UPDATE qq_episode_followups SET operation='close' WHERE turn_id=?", (opened['id'],))

    def compose(messages, **_):
        assert '"related_dialogue"' in messages[0]['content'] and '明天可以问我' in messages[0]['content']
        if closed_at == 'drafting':
            close_topic()
        return json.dumps({'action': None, 'respond': True, 'say': line, 'translation': line,
                           'share_choice': 1, 'unfinished_choice': None})

    model.side_effect = compose
    draft = asyncio.run(private.peer_proactive.tick(BOT, config))
    if closed_at == 'drafting':
        assert draft['state'] == 'cancelled' and not draft['reply']
    elif closed_at == 'before_send':
        assert draft['state'] == 'generated'
        close_topic()
        assert not private.peer_proactive.delivery(draft['id'], 'sending', config)
    else:
        assert draft['state'] == 'generated'
        assert private.peer_proactive.delivery(draft['id'], 'sending', config)
        assert private.peer_proactive.delivery(draft['id'], 'sent', config, '300')
        turn = {**message('110', '你刚说的是哪篇？'), 'reply_to': '300',
                'character_id': ROLE, 'turn_kind': 'chat'}
        assert 'related_dialogue' in private.peer_proactive.followup_source(turn, [], config)
        close_topic()
        source = private.peer_proactive.followup_source(turn, [], config)
        assert source['url'] == article['url'] and 'related_dialogue' not in source


@pytest.mark.parametrize('share_index,topic_index',[(0,2),(1,99)])
def test_proactive_topic_pairing_requires_a_public_item_and_an_offered_topic(tmp_path,share_index,topic_index):
    from test_qq_reading_shares import reading

    private,_,model,config,_,_,_,_=proactive_ready(tmp_path,share_reading=True)
    private.reading.interests.configure(ROLE,revision=0,enabled=True,daily_limit=6)
    reading(private)
    model.return_value=json.dumps({'action':None,'respond':True,'say':'我有个建议。','translation':'我有个建议。',
                                   'share_choice':share_index,'unfinished_choice':topic_index})
    draft=asyncio.run(private.peer_proactive.tick(BOT,config))
    assert draft['state']=='failed' and not private.peer_proactive.delivery(draft['id'],'sending',config)


def test_topic_clarification_is_used_while_open_and_dropped_after_closing(tmp_path,monkeypatch):
    from test_qq_affect import mood_answer
    from test_qq_episodes import Encoder
    from test_qq_reading_shares import reading

    private,ledger,model,config,now=ready(tmp_path)
    now[0]=datetime(2026,11,27,12,tzinfo=TZ).timestamp()
    private.affect.configure(SCOPE,0,True)
    invitation='二阶段的偷袭想再试试，明天可以来问。'
    assumption='好，二阶段的偷袭我记得。'
    opened=reply(private,model,config,now[0],'100',invitation,say=assumption,
                 followup=choice('open',invitation,progress=PROGRESS))
    deliver(ledger,opened,now=now[0])
    private.peer_proactive.configure(SCOPE[1:],0,**{**DEFAULTS,'enabled':True,'share_reading':True,'daily_limit':3})
    private.reading.interests.configure(ROLE,revision=0,enabled=True,daily_limit=6)

    now[0]+=86400
    clarification='我说的是第三段加速那下，还是要练同一个 Boss。'
    extra='我今天还买了面包。'
    model.return_value=mood_answer('懂了，是第三段加速。',repair={'earlier':assumption,'clarification':clarification})
    corrected=asyncio.run(private.reply({**message('101',clarification+extra),'reply_to':'200',
                                         'timestamp':int(now[0])},config))
    with closing(ledger.connect()) as db,db:
        db.execute('UPDATE qq_turns SET created_at=CASE WHEN id=? THEN ? ELSE ? END WHERE id IN (?,?)',
                   (opened['id'],now[0]-86400,now[0],opened['id'],corrected['id']))
    deliver(ledger,corrected,now=now[0],receipt='201')
    assert state(ledger,corrected['id']) is None
    now[0]+=3*3600
    article=reading(private,title='第三段加速的起手',knowledge='刀尖朝下时就是第一下。')
    line='你说的第三段加速，我在这篇看到了刀尖朝下这个起手动作。'
    model.return_value=json.dumps({'action':None,'respond':True,'say':line,'translation':line,
                                   'share_choice':1,'unfinished_choice':2})
    draft=asyncio.run(private.peer_proactive.tick(BOT,config))
    assert draft['state']=='generated' and draft['reply'].endswith(article['url'])
    prompt=model.await_args.args[0][0]['content']
    assert '"later_clarification"' in prompt and clarification in prompt and extra not in prompt
    assert private.peer_proactive.delivery(draft['id'],'sending',config)
    assert private.peer_proactive.delivery(draft['id'],'sent',config,'300')

    now[0]+=60
    words='试过后已经打完了。'
    closed=reply(private,model,config,now[0],'102',words,followup=choice('close',words,item_id=opened['id']),
                 reply_to='300')
    deliver(ledger,closed,now=now[0],receipt='202')
    assert state(ledger,closed['id'])=='saved'
    now[0]+=60
    latest=reply(private,model,config,now[0],'103','我要去泡杯茶。')
    with closing(ledger.connect()) as db,db:
        db.execute('UPDATE qq_turns SET created_at=? WHERE id=?',(now[0],latest['id']))
    deliver(ledger,latest,now=now[0],receipt='203')
    now[0]+=3*3600

    current=next(entry for entry in private.episodes.candidates(SCOPE) if entry['id']==corrected['id'])
    private.episodes.encoder=Encoder()
    private.episodes.encoder.load()
    recalled_ids = []

    def stale_match(*args, source_ids, **kwargs):
        recalled_ids.extend(source_ids)
        # A cached semantic match must also be discarded if it points back to the closed topic.
        return {'state':'ready','entries':[current]}

    monkeypatch.setattr(private.episodes,'search',stale_match)
    new=reading(private,'b'*32,title='动作节奏',interest_topic='出招分析',url=article['url']+'-timing')
    choose_proactive(model,1,'这篇对几个动作节奏拆得挺清楚。')
    independent=asyncio.run(private.peer_proactive.tick(BOT,config))
    assert independent['state']=='generated' and independent['reply'].endswith(new['url'])
    assert latest['id'] in recalled_ids
    assert not {opened['id'], corrected['id'], closed['id']}.intersection(recalled_ids)
    followup_prompt=model.await_args.args[0][0]['content']
    assert clarification not in followup_prompt and '"related_dialogue":' not in followup_prompt


@pytest.mark.parametrize('quoted', [False, True])
def test_answer_to_a_confirmed_proactive_question_updates_only_its_topic(tmp_path, quoted):
    private, ledger, query, config, now, send, opened, _ = proactive_ready(tmp_path)
    other = '明天也想再打一次空洞骑士竞技场。'
    other_turn = send('102', other, choice('open', other, progress='空洞骑士竞技场还没打完。'))
    now[0] += 3*3600
    line = '你上次说二阶段会偷袭的那个 Boss，后来过了吗？'
    choose_proactive(query, 2, line)
    result = asyncio.run(private.peer_proactive.tick(BOT, config))
    assert result['state'] == 'generated'
    assert private.peer_proactive.delivery(result['id'], 'sending', config)
    assert private.peer_proactive.delivery(result['id'], 'sent', config, '300')

    if quoted:
        now[0] += 60
        send('103', '刚给窗台的植物浇了水。')
    now[0] += 60
    config['context_turns'] = 0
    ended = reply(private, query, config, now[0], '104', '过了！', say='过了？漂亮！',
                  reply_to='300' if quoted else '', followup=choice('close', '过了', item_id=opened['id']))
    assert [item['item_id'] for item in offered(query)] == [opened['id']]
    assert line in query.await_args.args[0][0]['content']
    if quoted:
        fields = query.await_args.kwargs['response_schema']['properties']
        assert 'episode_summary' not in fields and 'project_update' not in fields
    assert state(ledger, ended['id']) == 'pending'
    deliver(ledger, ended, now=now[0])

    now[0] += 60
    reply(private, query, config, now[0], '105', '晚上好。')
    assert [item['item_id'] for item in offered(query)] == [other_turn['id']]


@pytest.mark.parametrize('intervening', ['user_message', 'reading_update'])
def test_intervening_conversation_releases_the_implicit_focus(tmp_path, intervening):
    private, ledger, query, config, now, send, opened, _ = proactive_ready(tmp_path)
    other = '明天再试试空洞骑士的竞技场。'
    second = send('102', other, choice('open', other, progress='空洞骑士竞技场还在打。'))
    now[0] += 3*3600
    choose_proactive(query, 2, '二阶段那个 Boss 过了吗？')
    result = asyncio.run(private.peer_proactive.tick(BOT, config))
    assert result['state']=='generated'
    assert private.peer_proactive.delivery(result['id'], 'sending', config)
    assert private.peer_proactive.delivery(result['id'], 'sent', config, '300')
    now[0] += 60
    if intervening == 'user_message':
        send('103', '我找到一个新的装备搭配。')
    else:
        with closing(ledger.connect()) as db, db:
            db.execute("""INSERT INTO qq_reading_watches (id,bot_id,user_id,character_id,state,receipt,sent_at)
                VALUES (?, ?, ?, ?, 'sent', '301', ?)""", ('b'*32, *SCOPE[1:], now[0]))
    now[0] += 60
    reply(private, query, config, now[0], '104', '过了！', say='你是说 Boss 还是竞技场？')
    assert {item['item_id'] for item in offered(query)} == {second['id'], opened['id']}


def test_quoting_an_older_proactive_question_can_finish_its_current_open_version(tmp_path):
    private, ledger, query, config, now, send, opened, _ = proactive_ready(tmp_path)
    choose_proactive(query, 1, '二阶段那个 Boss 打得怎么样了？')
    result = asyncio.run(private.peer_proactive.tick(BOT, config))
    assert result['state']=='generated'
    assert private.peer_proactive.delivery(result['id'], 'sending', config)
    assert private.peer_proactive.delivery(result['id'], 'sent', config, '300')
    now[0] += 60
    update = send('102', '只剩最后一刀了。', choice('update', '只剩最后一刀', item_id=opened['id'],
                                                      progress='Boss 打到了最后一刀。'))
    now[0] += 60
    finish = send('103', '总算过了！', choice('close', '总算过了', item_id=update['id']), reply_to='300')
    assert [item['item_id'] for item in offered(query)] == [update['id']]
    assert state(ledger, finish['id']) == 'saved'
    now[0] += 60
    reply(private, query, config, now[0], '104', '再跟你说一声，已经打完了。', reply_to='300')
    assert 'episode_followup' not in query.await_args.kwargs['response_schema']['properties']
