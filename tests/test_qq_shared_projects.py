"""Exercise jointly maintained QQ projects through the normal reply and receipt path."""

import asyncio
from contextlib import closing
from datetime import datetime
import json
import sqlite3
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from server.qq_channel import register_qq_routes
from server.qq_shared_projects import CONTRACT, QQSharedProjects, entries, project_heads, public_suggestion_projects
from test_qq_channel import PEER, message
from test_qq_episode_followups import SCOPE, ready


TITLE = '独立游戏清单'
START = '咱俩一起做份独立游戏清单吧。'
AGREE = '好，我们一起做这份独立游戏清单。'


def update(operation, quote=START, reply_quote=AGREE, **choices):
    return {'operation': operation, 'project_id': None, 'entry_id': None, 'title': None,
            'by': None, 'text': None, 'quote': quote, 'reply_quote': reply_quote, **choices}


def say(private, model, config, clock, mid, user_text, response, proposal=None, *, peer=PEER,
        send=True, terminal='sent', reply_to='', expected=None):
    def model_reply(_messages, *, response_schema, **_options):
        result = dict.fromkeys(response_schema['required'])
        result.update(say=response, translation=response)
        if proposal is not None:
            assert 'shared_project' in result
            result['shared_project'] = proposal
        return json.dumps(result, ensure_ascii=False)

    model.side_effect = model_reply
    event = {**message(mid, text=user_text), 'user_id': peer, 'timestamp': int(clock[0]), 'reply_to': reply_to}
    result = asyncio.run(private.reply(event, config))
    assert result['state'] == 'generated' and result['reply'] == (expected or response)
    turn_id = result['id']
    if send:
        assert private.store.delivery(turn_id, 'sending')
        receipt = str(int(mid) + 1000) if terminal == 'sent' else ''
        assert private.store.delivery(turn_id, terminal, receipt, now=clock[0])
    return turn_id


def view(ledger, project=None, *, scope=SCOPE):
    with closing(ledger.connect()) as db:
        return entries(db, scope, project) if project else project_heads(db, scope)


def context(model):
    system = model.call_args.args[0][0]['content']
    return json.JSONDecoder().raw_decode(system.split(CONTRACT, 1)[1])[0]


def test_both_contribute_decide_edit_and_continue_on_another_day(tmp_path):
    private, ledger, model, config, clock = ready(tmp_path)
    config['context_turns'] = 1
    project = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE))

    user_item = '《雾线》音效很细。'
    request = '把我试玩的这一条加进去：' + user_item
    acknowledgment = '加上《雾线》，你提到的音效这点我也留下。'
    item = say(private, model, config, clock, '101', request, acknowledgment,
               update('add', request, acknowledgment, project_id=project, by='user', text=user_item))
    request = '我们的清单里，你想加哪一个？'
    candidate = '我想加《光帆》，它让移动本身也成了解谜。'
    own_item = say(private, model, config, clock, '102', request, candidate,
                   update('add', request, candidate, project_id=project, by='character', text=candidate))

    user_choice = '那我们定下来，只收入三小时内能通关的。'
    chosen = '只收入三小时内能通关的。'
    response = '行，' + chosen
    decision = say(private, model, config, clock, '103', user_choice, response,
                   update('decide', user_choice, response, project_id=project, text=chosen))
    assert [row['by'] for row in view(ledger, project).values()] == ['user', 'character', 'joint']

    correction = '把我那条改成《雾线》音效很细，但前三关节奏偏慢。'
    corrected = '《雾线》音效很细，但前三关节奏偏慢。'
    response = '把这条改成：' + corrected
    say(private, model, config, clock, '104', correction, response,
        update('replace', correction, response, project_id=project, entry_id=item, text=corrected))
    request = '把《光帆》从清单里去掉吧，前三关太慢了。'
    response = '好，先把《光帆》划掉。'
    say(private, model, config, clock, '105', request, response,
        update('remove', request, response, project_id=project, entry_id=own_item))

    clock[0] += 8 * 86400
    private.shared_projects = QQSharedProjects(private)
    say(private, model, config, clock, '106', '接着做上次那个。', '可以接着找开头更紧凑的。')
    current, = context(model)
    assert current['project_id'] == project and current['title'] == TITLE
    assert [row['entry_id'] for row in current['entries']] == [item, decision]
    assert [row['text'] for row in current['entries']] == [corrected, chosen]
    removal = current['recent_changes'][-1]
    assert removal['before'] == candidate and '前三关太慢了' in removal['user_words']
    assert removal['after'] is None and removal['at_beijing'].endswith('+08:00')
    assert private.shared_projects.view(SCOPE, project)['project']['changes'][-1]['user_words'] == request


def test_start_can_include_first_item_and_rename_keeps_all_earlier_versions(tmp_path):
    private, ledger, model, config, clock = ready(tmp_path)
    request = '一起做个独立游戏清单，第一款先写《雾线》。'
    reply = '好，独立游戏清单从《雾线》开始。'
    root = say(private, model, config, clock, '100', request, reply,
               update('start', request, reply, title=TITLE, by='user', text='《雾线》'))
    assert list(view(ledger, root)) == [root]
    words, reply = '把这份改名为周末试玩清单。', '行，名字改成周末试玩清单。'
    revision = say(private, model, config, clock, '101', words, reply,
                   update('rename', words, reply, project_id=root, title='周末试玩清单'), reply_to='1100')
    latest = private.shared_projects.view(SCOPE, root)['project']
    before = private.shared_projects.view(SCOPE, root, root)['project']
    assert (before['title'], latest['title'], latest['version']) == (TITLE, '周末试玩清单', revision)
    assert [event['operation'] for event in latest['changes']] == ['start', 'rename']
    assert latest['changes'][1]['before'] == TITLE
    assert before['entries'] == latest['entries']

    words, reply = '这份先收工吧。', '好，这版先做到这儿。'
    say(private, model, config, clock, '102', words, reply, update('finish', words, reply, project_id=root))
    words, reply = '继续弄吧，加上《光帆》。', '好，接着做，再放一款《光帆》。'
    resumed = say(private, model, config, clock, '103', words, reply,
                  update('resume', words, reply, project_id=root, by='user', text='《光帆》'))
    assert list(view(ledger, root)) == [root, resumed]
    assert private.shared_projects.view(SCOPE, root)['project']['status'] == 'active'


def test_undo_restores_the_latest_change_at_its_original_position(tmp_path):
    private, ledger, model, config, clock = ready(tmp_path)
    root = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE))
    first = '《雾线》'
    second = '《光帆》'
    for mid, item in (('101', first), ('102', second)):
        words = '把' + item + '加上。'
        item_id = say(private, model, config, clock, mid, words, words,
                      update('add', words, words, project_id=root, by='user', text=item))
        if item == first:
            first_id = item_id
    words, reply = '把第一款划掉。', '好，划掉《雾线》。'
    removed = say(private, model, config, clock, '103', words, reply,
                  update('remove', words, reply, project_id=root, entry_id=first_id))
    assert [item['text'] for item in view(ledger, root).values()] == [second]
    words, reply = '撤回清单最后一次修改。', '行，《雾线》放回原来的位置。'
    say(private, model, config, clock, '104', words, reply, update('undo', words, reply, project_id=root))
    latest = private.shared_projects.view(SCOPE, root)['project']
    earlier = private.shared_projects.view(SCOPE, root, removed)['project']
    assert [item['text'] for item in latest['entries']] == [first, second]
    assert [item['text'] for item in earlier['entries']] == [second]
    assert latest['changes'][-2]['undone'] and latest['changes'][-1]['operation'] == 'undo'

    words, reply = '项目现在叫周末清单吧。', '好，改名为周末清单。'
    say(private, model, config, clock, '105', words, reply,
        update('rename', words, reply, project_id=root, title='周末清单'))
    words, reply = '最后的改名撤回。', '好，还是叫独立游戏清单。'
    say(private, model, config, clock, '106', words, reply, update('undo', words, reply, project_id=root))
    assert private.shared_projects.view(SCOPE, root)['project']['title'] == TITLE


@pytest.mark.parametrize('outcome', ['failed', 'uncertain', 'receipt_missing_words', 'memory_disabled', 'ok'])
def test_only_confirmed_visible_reply_can_create_a_project(tmp_path, outcome):
    private, ledger, model, config, clock = ready(tmp_path)
    pending = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE), send=False)
    assert not view(ledger)
    assert ledger.delivery(pending, 'sending')
    if outcome == 'memory_disabled':
        private.episodes.change(SCOPE, 1, 'configure', enabled=True, automatic=False, capture=True)
    if outcome == 'receipt_missing_words':
        assert ledger.delivery(pending, 'sent', '1001', message_ids=['1002'],
                               message_parts=['嗯，知道了。', '晚点再聊。'], now=clock[0])
    else:
        state = outcome if outcome in ('failed', 'uncertain') else 'sent'
        assert ledger.delivery(pending, state, '1001' if state == 'sent' else '', now=clock[0])
    assert bool(view(ledger)) == (outcome == 'ok')


def test_confirmed_split_bubbles_can_preserve_one_project_acknowledgment(tmp_path):
    private, ledger, model, config, clock = ready(tmp_path)
    bubbles = ['好，我们可以一起做。', '这份就叫独立游戏清单。']
    response = '\n\n'.join(bubbles)
    pending = say(private, model, config, clock, '100', START, response,
                  update('start', START, response, title=TITLE), send=False)
    assert ledger.delivery(pending, 'sending')
    assert ledger.delivery(pending, 'sent', '1100', message_ids=['1101'], message_parts=bubbles, now=clock[0])
    assert view(ledger)[0]['project_id'] == pending


def test_concurrent_drafts_cannot_overwrite_a_confirmed_version(tmp_path):
    private, ledger, model, config, clock = ready(tmp_path)
    root = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE))
    first = '记上《雾线》。'
    second = '记上《光帆》。'
    draft_1 = say(private, model, config, clock, '101', first, first,
                  update('add', first, first, project_id=root, by='user', text='《雾线》'), send=False)
    draft_2 = say(private, model, config, clock, '102', second, second,
                  update('add', second, second, project_id=root, by='user', text='《光帆》'), send=False)
    assert ledger.delivery(draft_1, 'sending')
    assert not ledger.delivery(draft_2, 'sending')
    assert ledger.turn(draft_2)['state'] == 'cancelled'
    assert ledger.delivery(draft_1, 'sent', '1101', now=clock[0])
    assert list(view(ledger, root)) == [draft_1]


def test_failing_to_prepare_the_reply_rolls_back_the_pending_project_change(tmp_path):
    private, ledger, model, config, clock = ready(tmp_path)
    root = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE))
    words = '给清单加上《雾线》。'
    with closing(ledger.connect()) as db, db:
        db.execute("""CREATE TRIGGER fail_project_reply BEFORE UPDATE OF state ON qq_turns
            WHEN NEW.state='generated' BEGIN SELECT RAISE(ABORT,'synthetic reply failure'); END""")

    with pytest.raises(sqlite3.IntegrityError):
        say(private, model, config, clock, '101', words, words,
            update('add', words, words, project_id=root, by='user', text='《雾线》'))
    assert not view(ledger, root)
    with closing(ledger.connect()) as db:
        assert not db.execute("SELECT 1 FROM qq_shared_project_events WHERE state='pending'").fetchone()


def test_project_is_private_and_respects_withdrawn_source(tmp_path):
    private, ledger, model, config, clock = ready(tmp_path)
    root = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE))
    other = '111111111'
    config['allowed_users'].append(other)
    other_scope = ('private', SCOPE[1], other, SCOPE[3])
    private.episodes.change(other_scope, 0, 'configure', enabled=True, automatic=True, capture=True)
    say(private, model, config, clock, '101', '都有什么共同项目呀？', '想一起做点什么？', peer=other)
    assert not context(model) and not view(ledger, scope=other_scope)

    private.episodes.change(SCOPE, 1, 'exclude', id=root, excluded=True)
    say(private, model, config, clock, '102', '还记得上次吗？', '你说哪件？')
    assert not context(model) and not view(ledger)


def test_forged_contribution_is_not_treated_as_completed_work(tmp_path):
    private, ledger, model, config, clock = ready(tmp_path)
    root = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE))
    request = '我们的清单里，你想加哪一个？'
    response = '我还在想，晚一点再说。'
    say(private, model, config, clock, '101', request, response,
        update('add', request, response, project_id=root, by='character', text='《光帆》'),
        expected='这一步没改上，先按原来的版本聊。')
    assert not view(ledger, root)


def test_quoting_a_project_message_picks_the_right_project_and_can_resume_it(tmp_path):
    private, ledger, model, config, clock = ready(tmp_path)
    root = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE))
    request, response = '咱俩再一起写个跑团故事吧。', '好，再开一个跑团故事。'
    say(private, model, config, clock, '101', request, response, update('start', request, response, title='跑团故事'))
    request, response = '游戏清单先放一放。', '好，独立游戏清单先放一放。'
    say(private, model, config, clock, '102', request, response,
        update('pause', request, response, project_id=root))
    request = '把《光帆》加进去吧。'
    response = '这条先记着，等你想继续再加。'
    say(private, model, config, clock, '103', request, response,
        update('add', request, response, project_id=root, by='user', text='《光帆》'),
        expected='这一步没改上，先按原来的版本聊。')
    assert not view(ledger, root)

    clock[0] += 86400
    request, response = '那继续做这个吧。', '好，我们接着做独立游戏清单。'
    say(private, model, config, clock, '104', request, response,
        update('resume', request, response, project_id=root), reply_to='1100')
    assert json.dumps({'quoted_project_id': root}) in model.call_args.args[0][0]['content']
    project = next(row for row in view(ledger) if row['project_id'] == root)
    assert project['lifecycle'] == 'resume'


def test_quoting_an_older_project_entry_can_edit_it_outside_the_recent_selection(tmp_path, monkeypatch):
    private, ledger, model, config, clock = ready(tmp_path)
    root = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE))
    words = '把《雾线》列进去。'
    old = say(private, model, config, clock, '101', words, words,
              update('add', words, words, project_id=root, by='user', text='《雾线》'))
    words = '把《光帆》也列进去。'
    newest = say(private, model, config, clock, '102', words, words,
                 update('add', words, words, project_id=root, by='user', text='《光帆》'))
    monkeypatch.setattr('server.qq_shared_projects.ENTRY_LIMIT', 1)
    words, response = '这条可以划掉。', '好，《雾线》划掉。'
    say(private, model, config, clock, '103', words, response,
        update('remove', words, response, project_id=root, entry_id=old), reply_to='1101')
    system = model.call_args.args[0][0]['content']
    assert json.dumps({'quoted_project_id': root, 'quoted_entry_id': old}) in system
    assert [item['entry_id'] for item in context(model)[0]['entries']] == [old]
    assert list(view(ledger, root)) == [newest]


def test_confirmed_next_step_stays_separate_from_shared_work_and_follows_history(tmp_path):
    from server.qq_shared_moments import moment_view

    private, ledger, model, config, clock = ready(tmp_path)
    root = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE))
    say(private, model, config, clock, '101', '下次怎么接？', '可以先给清单分个类。')
    assert private.shared_projects.view(SCOPE, root)['project']['next_step'] is None
    task = '给清单按游玩时长分三类'
    words, answer = f'那下次就{task}吧。', '行，下次先分三类。'
    planned = update('plan', words, answer, project_id=root, text=task)
    say(private, model, config, clock, '102', words, answer, planned, terminal='uncertain')
    assert private.shared_projects.view(SCOPE, root)['project']['next_step'] is None
    committed = say(private, model, config, clock, '103', words, answer, planned)
    project = private.shared_projects.view(SCOPE, root)['project']
    assert project['next_step']['text'] == task and project['entries'] == []
    say(private, model, config, clock, '104', '下次从哪里接？', '先把清单按游玩时长分成三类。')
    assert context(model)[0]['next_step']['text'] == task
    assert any(item['id'] == committed and '约好下一步' in item['title'] for item in moment_view(private, SCOPE)['items'])

    words, answer = '时长已经分好了，这一步结束。', '好，这一步就到这里。'
    say(private, model, config, clock, '105', words, answer, update('clear_plan', words, answer, project_id=root))
    assert private.shared_projects.view(SCOPE, root)['project']['next_step'] is None
    earlier = private.shared_projects.view(SCOPE, root, committed)['project']
    assert not earlier['is_current'] and earlier['next_step']['text'] == task
    words, answer = '上一句弄错了，撤回完成。', '嗯，那就接着分时长。'
    say(private, model, config, clock, '106', words, answer, update('undo', words, answer, project_id=root))
    assert private.shared_projects.view(SCOPE, root)['project']['next_step']['text'] == task


def test_older_change_is_recalled_by_its_entry_or_quoted_historical_reply(tmp_path, monkeypatch):
    private, ledger, model, config, clock = ready(tmp_path)
    root = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE))
    words = '把《雾线》列进去。'
    entry = say(private, model, config, clock, '101', words, words,
                update('add', words, words, project_id=root, by='user', text='《雾线》'))
    words, answer = '划掉《雾线》，前三关太慢。', '前三关太慢，那我把《雾线》划掉。'
    removed = say(private, model, config, clock, '102', words, answer,
                  update('remove', words, answer, project_id=root, entry_id=entry))
    words = '改名叫周末游戏备选吧。'
    say(private, model, config, clock, '103', words, words,
        update('rename', words, words, project_id=root, title='周末游戏备选'))
    monkeypatch.setattr('server.qq_shared_projects.CHAT_CHANGE_LIMIT', 1)

    say(private, model, config, clock, '104', '以前独立游戏清单为什么删了《雾线》？', '你当时嫌前三关太慢。')
    record = context(model)[0]
    assert record['title'] == '周末游戏备选' and record['mentioned_prior_titles'] == [TITLE]
    change, = record['recent_changes']
    assert change['version'] == removed and change['your_reply'] == answer
    assert not record['entries']

    say(private, model, config, clock, '105', '这次为什么划掉它？', '你当时嫌前三关太慢。', reply_to='1102')
    record = context(model)[0]
    change, = record['recent_changes']
    assert change['quoted_exchange'] and change['version'] == removed and change['your_reply'] == answer
    assert not record['entries']


def test_only_a_requested_and_confirmed_copy_of_a_personal_result_enters_the_shared_project(tmp_path):
    from test_qq_character_projects import deliver as deliver_personal
    from test_qq_character_projects import propose, say as say_personal

    private, ledger, model, config, clock = ready(tmp_path)
    shared = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE))
    private.reading.reflection.configure(SCOPE[3], 0, True, 2, 60)
    opened = say_personal(private, model, config, clock, '101', proposal=propose())
    deliver_personal(ledger, opened, clock, receipt='1201')
    question = '你的那份入门建议整理好了吗？'
    decision = '我把入门建议整理好了。'
    passage = '先看敌人抬肩的动作，再等收势找反击时机。'
    finished = say_personal(private, model, config, clock, '102', text=question, words=decision+passage,
        proposal=propose('finish', source_quote=question, own_words=decision, progress='整理出一条练习建议。', result_excerpt=passage))
    deliver_personal(ledger, finished, clock, receipt='1202')

    say(private, model, config, clock, '103', '这段说得挺好。', '嗯，这两步好练一点。', reply_to='1202')
    assert passage in model.call_args.args[0][0]['content'] and not view(ledger, shared)
    request = f'把这段练习建议放进我们的{TITLE}吧。'
    invented = '先背下十种出招方式。'
    say(private, model, config, clock, '104', request, invented,
        update('add', request, invented, project_id=shared, by='character', text=invented),
        reply_to='1202', expected='这一步没改上，先按原来的版本聊。')
    assert not view(ledger, shared)
    reply = '我就留这句。'+passage
    pending = say(private, model, config, clock, '105', request, reply,
        update('add', request, reply, project_id=shared, by='character', text=passage), reply_to='1202', send=False)
    assert not view(ledger, shared)
    assert ledger.delivery(pending,'sending') and ledger.delivery(pending,'sent','1205',now=clock[0])
    copied, = view(ledger, shared).values()
    assert copied['text'] == passage and copied['by'] == 'character'
    version = view(ledger)[0]['turn_id']
    say(private, model, config, clock, '106', request, reply,
        update('add', request, reply, project_id=shared, by='character', text=passage),
        reply_to='1202', expected=f'这句已经在「{TITLE}」里了，我就留原来那条。')
    assert list(view(ledger, shared).values()) == [copied]
    assert view(ledger)[0]['turn_id'] == version


def test_ask_for_current_project_result_sends_exact_entries_without_new_revision(tmp_path, monkeypatch):
    private, ledger, model, config, clock = ready(tmp_path)
    root = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE))
    for mid, item in (('101', '《雾线》'), ('102', '《光帆》')):
        words = '把' + item + '列进去。'
        say(private, model, config, clock, mid, words, words,
            update('add', words, words, project_id=root, by='user', text=item))
    monkeypatch.setattr('server.qq_shared_projects.ENTRY_LIMIT', 1)
    revision = view(ledger)[0]['turn_id']
    question, lead = '把咱们的清单最新版发我看看。', '喏，这版给你。'

    def respond(_messages, *, response_schema, **_options):
        return json.dumps({**dict.fromkeys(response_schema['required']), 'say': lead, 'translation': lead,
                           'shared_project': update('show', question, lead, project_id=root)}, ensure_ascii=False)

    model.side_effect = respond
    result = asyncio.run(private.reply({**message('103', question), 'timestamp': int(clock[0])}, config))
    assert result['state'] == 'generated'
    assert len(context(model)[0]['entries']) == 1
    assert result['reply'] == lead + '\n\n独立游戏清单\n\n《雾线》\n\n《光帆》'
    assert ledger.turn(result['id'])['reply'] == result['reply']
    assert ledger.delivery(result['id'], 'sending')
    assert ledger.delivery(result['id'], 'sent', '1103', now=clock[0])
    assert view(ledger)[0]['turn_id'] == revision
    assert result['id'] not in {entry['id'] for entry in private.episodes.candidates(SCOPE)}
    with closing(ledger.connect()) as db:
        assert not db.execute('SELECT 1 FROM qq_shared_project_events WHERE turn_id=?', (result['id'],)).fetchone()


def test_console_only_reads_project_in_its_selected_private_scope(tmp_path):
    private, _, model, config, clock = ready(tmp_path)
    root = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE))
    words = '把《光帆》放进清单。'
    say(private, model, config, clock, '101', words, words,
        update('add', words, words, project_id=root, by='user', text='《光帆》'))
    settings_file = tmp_path / 'config.json'
    settings_file.write_text(json.dumps(config), encoding='utf-8')
    app = FastAPI()
    register_qq_routes(app, ready=lambda: True, active=lambda: None, persona=lambda _role: '',
                       config_path=settings_file, channel=private)

    async def check():
        transport = httpx.ASGITransport(app=app, client=('127.0.0.1', 2))
        async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1') as client:
            endpoint = '/qq/shared-projects'
            scope = {'bot_id': SCOPE[1], 'user_id': SCOPE[2]}
            headers = {'Authorization': 'Bearer ' + config['console_token']}
            assert (await client.get(endpoint, params=scope)).status_code in (401, 403)
            result = await client.get(endpoint, params=scope, headers=headers)
            assert result.status_code == 200
            project, = result.json()['projects']
            assert project['id'] == root and project['title'] == TITLE
            result = await client.get(endpoint, params={**scope, 'project_id': root}, headers=headers)
            latest = result.json()['project']
            assert result.status_code == 200 and latest['entries'][0]['text'] == '《光帆》' and latest['is_current']
            result = await client.get(endpoint, params={**scope, 'project_id': root, 'version': root}, headers=headers)
            original = result.json()['project']
            assert result.status_code == 200 and not original['entries'] and not original['is_current']
            assert original['version'] == root and [event['operation'] for event in original['changes']] == ['start', 'add']
            unrelated = {**scope, 'project_id': root, 'version': 'f' * 32}
            assert (await client.get(endpoint, params=unrelated, headers=headers)).status_code == 404
            wrong = {**scope, 'project_id': root, 'user_id': '111111111'}
            assert (await client.get(endpoint, params=wrong, headers=headers)).status_code == 404
            invalid = {**scope, 'project_id': 'invalid'}
            assert (await client.get(endpoint, params=invalid, headers=headers)).status_code == 400
            result = await client.get('/qq/episodes/moments', params=scope, headers=headers)
            assert result.status_code == 200
            moment, = result.json()['items']
            assert moment['project_id'] == root and moment['user_words'] == START
            history=await client.get('/qq/episodes/moments',params={**scope,'project_id':root},headers=headers)
            assert history.status_code==200 and history.json()['project_title']==TITLE
            assert any(item.get('after')=='《光帆》' for item in history.json()['items'])
            assert (await client.get('/qq/episodes/moments',params={**scope,'project_id':'f'*32},headers=headers)).status_code==404
            assert (await client.get('/qq/episodes/moments', params={**scope, 'period': '2026-02-29..2026-03-01'},
                                     headers=headers)).status_code == 400
            personal = '/qq/episodes/personal-projects'
            assert (await client.get(personal, params=scope)).status_code in (401, 403)
            result = await client.get(personal, params=scope, headers=headers)
            assert result.status_code == 200 and result.json()['projects'] == []
            assert (await client.get(personal, params={**scope, 'before': '1'}, headers=headers)).status_code == 400
            assert (await client.get(personal, params={**scope, 'character_id': 'other'}, headers=headers)).status_code == 400

    asyncio.run(check())


@pytest.mark.parametrize('automatic,outcome', [(False, 'ready'), (True, 'ready'), (True, 'unavailable')])
def test_a_confirmed_public_read_can_join_the_project_with_its_actual_source(tmp_path, automatic, outcome):
    from server.qq_public_reader import public_fetch_target
    from test_qq_reading import ARTICLE, page

    private, ledger, model, config, clock = ready(tmp_path)
    root = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE))
    config.update(auto_web=automatic, web_search=True)
    public = page() if outcome == 'ready' else {'state': 'unavailable', 'url': ARTICLE, 'text': ''}
    private.reading.reader.read = AsyncMock(return_value=public)
    request = '把这篇公开资料加进咱们的独立游戏清单。'
    response = '这篇说周末可以试玩，我想留给清单里需要再体验的游戏。'

    def respond(_messages, *, response_schema, **_options):
        result = dict.fromkeys(response_schema['required'])
        if 'web_request' in result:
            return json.dumps({**result, 'say': '', 'translation': '',
                               'web_request': {'kind': 'read', 'value': ARTICLE}})
        if outcome == 'ready':
            assert response_schema['properties']['shared_project']['anyOf'][1]['properties']['operation']['enum'] == ['cite']
            result['shared_project'] = update('cite', request, response, project_id=root, text=response)
        else:
            assert 'shared_project' not in result
        result.update(say=response, translation=response)
        return json.dumps(result, ensure_ascii=False)

    model.reset_mock()
    model.side_effect = respond
    incoming = {**message('101', request + ' ' + ARTICLE), 'timestamp': int(clock[0])}
    finished = asyncio.run(private.reply(incoming, config))
    assert finished['state'] == 'generated'
    assert not view(ledger, root)
    assert ledger.delivery(finished['id'], 'sending')
    assert ledger.delivery(finished['id'], 'sent', '1101', now=clock[0])
    private.reading.reader.read.assert_awaited_once()
    assert model.await_count == (2 if automatic else 1)
    if outcome == 'ready':
        source_item, = view(ledger, root).values()
        assert source_item['text'] == response
        assert source_item['source'] == {'url': public_fetch_target(ARTICLE), 'title': public['title']}
        with closing(ledger.connect()) as db:
            options = public_suggestion_projects(db, SCOPE, [public_fetch_target(ARTICLE), 'https://example.test/new'])
            assert options[root]['public_choices'] == [2]
            assert not public_suggestion_projects(db, SCOPE, [public_fetch_target(ARTICLE)])
    else:
        assert not view(ledger, root)


@pytest.mark.parametrize('opened,citation_source', [(True, 1), (True, 7), (False, None)])
def test_project_search_only_saves_an_actual_opened_page(tmp_path, opened, citation_source):
    from server.qq_web import QQWeb
    from test_qq_bounded_search import BILI, action
    from test_qq_reading import page

    private, ledger, model, config, clock = ready(tmp_path)
    root = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE))
    evidence = {'text': f'Title: 试玩对照\nURL: {BILI}\nContent: Public indie gameplay comparison.'}
    lookup = AsyncMock(return_value=evidence)
    private.web = QQWeb(lookup, bilibili_search=AsyncMock(return_value=[]))
    private.reading.read = AsyncMock(return_value=page(BILI, text='这段公开试玩对比了三种谜题的开场。'))
    config.update(auto_web=True, web_search=True)
    steps = [action(domains=['bilibili.com'], query='独立游戏 试玩开场')]
    if opened:
        steps.append(action('read', url=BILI))
    steps.append(action('finish'))
    request = '在 B 站找一下独立游戏试玩，看到合适的加到我们那份清单。'
    response = '我想留这段开场对照，三种谜题交代规则的方式很不一样。'

    def respond(_messages, *, response_schema, **_options):
        result = dict.fromkeys(response_schema['required'])
        if 'search_action' in result:
            return json.dumps(steps.pop(0))
        if 'web_request' in result:
            result.update(say='', translation='', web_request={'kind': 'search', 'value': '公开游戏试玩'})
        else:
            result.update(say=response, translation=response)
            if opened:
                field = response_schema['properties']['shared_project']['anyOf'][1]['properties']
                assert field['citation_source']['enum'] == [1]
                result['shared_project'] = update('cite', request, response, project_id=root, text=response,
                                                  citation_source=citation_source)
            else:
                assert 'shared_project' not in result
        return json.dumps(result, ensure_ascii=False)

    model.side_effect = respond
    incoming = {**message('101', request), 'timestamp': int(clock[0])}
    result = asyncio.run(private.reply(incoming, config))
    assert result['state'] == 'generated' and not steps
    assert ledger.delivery(result['id'], 'sending')
    assert ledger.delivery(result['id'], 'sent', '1101', now=clock[0])
    assert lookup.await_count == 1 and private.reading.read.await_count == int(opened)
    if citation_source == 1:
        saved, = view(ledger, root).values()
        assert saved['source']['url'] == BILI and saved['text'] == response
    else:
        assert not view(ledger, root)


@pytest.mark.parametrize('change', ['add_after_approval', 'project_paused'])
def test_proactive_project_suggestion_only_saves_after_user_asks(tmp_path, change):
    from server.qq_peer_proactive import DEFAULTS, TZ
    from server.qq_public_reader import public_fetch_target
    from test_qq_reading_shares import reading

    private, ledger, model, config, clock = ready(tmp_path)
    clock[0] = datetime(2026, 11, 28, 12, tzinfo=TZ).timestamp()
    root = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE))
    with closing(ledger.connect()) as db, db:
        db.execute('UPDATE qq_turns SET created_at=? WHERE id=?', (clock[0], root))
    private.peer_proactive.configure(SCOPE[1:], 0, **{**DEFAULTS, 'enabled': True, 'share_reading': True})
    private.reading.interests.configure(SCOPE[3], revision=0, enabled=True, daily_limit=6)
    clock[0] += 3 * 3600
    article = reading(private, title='独立游戏试玩对照', knowledge='演示了三种开局节奏。')
    text = '这篇把三个试玩开头放在一起比了，咱们的游戏清单可以留作参照。'
    model.side_effect = None
    model.return_value = json.dumps({'action': None, 'respond': True, 'say': text, 'translation': text,
                                     'share_choice': 1, 'shared_project_choice': root})
    suggestion = asyncio.run(private.peer_proactive.tick(SCOPE[1], config))
    assert suggestion['state'] == 'generated' and suggestion['reply'].endswith(article['url'])
    assert not view(ledger, root)
    assert model.call_args.kwargs['response_schema']['properties']['shared_project_choice']['enum'] == [None, root]

    if change == 'project_paused':
        wording, response = '游戏清单先不做了。', '好，这份清单先放一放。'
        say(private, model, config, clock, '101', wording, response,
            update('pause', wording, response, project_id=root))
        assert not private.peer_proactive.delivery(suggestion['id'], 'sending', config)
        return

    assert private.peer_proactive.delivery(suggestion['id'], 'sending', config)
    assert private.peer_proactive.delivery(suggestion['id'], 'sent', config, '390')
    say(private, model, config, clock, '101', '收到，谢谢。', '嗯，想到你可能会感兴趣。', reply_to='390')
    assert not view(ledger, root)
    request = '把你刚发这篇放进清单吧。'
    response = '我留它当三个开局节奏的对照。'
    say(private, model, config, clock, '102', request, response,
        update('cite', request, response, project_id=root, text=response), reply_to='390')
    saved, = view(ledger, root).values()
    assert saved['source']['url'] == public_fetch_target(article['url'])
    assert saved['text'] == response


def test_new_unreadable_link_never_reuses_the_earlier_project_suggestion(tmp_path):
    from test_qq_reading import ARTICLE

    private, ledger, model, config, clock = ready(tmp_path)
    root = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE))
    previous = {'shared_project_id': root, 'url': ARTICLE, 'title': '前一篇'}
    current = ARTICLE + '-next'
    incoming = {**message('101', '把新这篇也加进项目 ' + current), 'timestamp': int(clock[0])}
    turn, _ = ledger.claim(incoming, SCOPE[3])
    episode = private.episodes.learning.prepare(turn)
    offer = private.shared_projects.offer(turn, episode, shared_reference=previous)
    assert offer and not offer['source']
    assert private.shared_projects.offer(turn, None, {'state': 'unavailable', 'url': current}, previous) is None
