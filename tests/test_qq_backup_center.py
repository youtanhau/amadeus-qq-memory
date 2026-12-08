"""Local snapshot/recovery contracts, isolated data and mocked role model."""
import asyncio
from contextlib import closing
import json
from pathlib import Path
from shutil import copytree
import sqlite3
import time

from fastapi import HTTPException
import httpx
import pytest

from server.qq_backup_center import QQBackupCenter,PREFERENCES
from server.qq_channel import read_config
from server.qq_member_discovery import recent_messages
from server.qq_proactive import QQProactive
from core.personal_memory import PersonalMemoryStore,MemoryConflict
from test_qq_groups import setup,event,BOT,PEER,GROUP
from test_qq_channel import console_fixture,message

ROLE='lou-codevein2'


def fixture(tmp_path):
    group,private,query,_,_,cfg,_=setup(tmp_path)
    config=tmp_path/'config.json';config.write_text(json.dumps(cfg),encoding='utf-8')
    cards=tmp_path/'characters';cards.mkdir()
    (cards/'backup-role.toml').write_text('persona="合成角色资料"\n[names]\ncharacter_id="backup-role"\nname="合成角色"\n',encoding='utf-8')
    shared=tmp_path/'shared.sqlite3';notes=PersonalMemoryStore(shared)
    notes.change(ROLE,0,'save',enabled=True,text='合成旧记忆')
    backup=QQBackupCenter(private,config,cards=cards,shared_memory=shared)
    return backup,group,private,query,cfg,notes


def seed(private,group,mid='100',state='sent'):
    v={**message(mid),'reply_to':''}
    row,_=private.store.claim(v,ROLE)
    private.store.generated(row['id'],'元の返答','合成旧回复')
    if state=='sent':private.store.delivery(row['id'],'sending');private.store.delivery(row['id'],'sent','200')
    g,_=group.store.claim({**event(mid),'reply_to':''},ROLE,private.clock()-4000)
    group.store.observe(g['id'])
    return row['id'],g['id']


def remove_rows(private,*tables):
    with closing(private.store.connect()) as db,db:
        for table in tables:db.execute('DELETE FROM '+table)


def test_snapshot_hashes_sqlite_consistency_and_no_login_credentials(tmp_path):
    backup,group,private,query,cfg,_=fixture(tmp_path);seed(private,group)
    before=backup.config_path.read_bytes();created=backup.create('a'*32)
    assert backup.create('a'*32)['id']==created['id'] and len(backup.listing()['entries'])==1
    manifest,folder=backup.load(created['id'],verify=True)
    assert {'history','preferences','memory:shared','card:backup-role'}=={r['key'] for r in manifest['resources']}
    for entry in manifest['resources']:
        data=(folder/entry['file']).read_bytes()
        assert cfg['token'].encode() not in data and cfg['console_token'].encode() not in data
        if entry['file'].endswith('.sqlite3'):
            with sqlite3.connect(folder/entry['file']) as db:assert db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
    assert backup.config_path.read_bytes()==before;query.assert_not_awaited()


def test_missing_cards_restore_keeps_current_card_and_creates_before_backup(tmp_path):
    backup,_,_,query,_,_=fixture(tmp_path);saved=backup.create('b'*32)
    (backup.cards/'backup-role.toml').unlink()
    plan=backup.preview(saved['id'],['cards']);assert plan['has_changes']
    result=backup.restore(plan['plan_token']);assert result['state']=='completed' and result['before_backup']
    restored=(backup.cards/'backup-role.toml').read_bytes()
    assert b'persona' in restored
    assert not backup.publish_missing(backup.cards/'backup-role.toml', b'concurrent recovery')
    assert (backup.cards/'backup-role.toml').read_bytes() == restored
    plan=backup.preview(saved['id'],['cards']);assert not plan['has_changes']
    assert backup.restore(plan['plan_token'])['state']=='no_changes';query.assert_not_awaited()
    (backup.cards/'backup-role.toml').write_text('current edited content',encoding='utf-8')
    plan=backup.preview(saved['id'],['cards']);assert not plan['has_changes']
    assert (backup.cards/'backup-role.toml').read_text()=='current edited content'


@pytest.mark.parametrize('state', ['generated', 'held'])
def test_history_is_archived_not_replayed_or_used_as_new_context(tmp_path, state):
    backup,g,p,query,_,_=fixture(tmp_path);old,gid=seed(p,g,state='generated')
    if state == 'held':
        with closing(p.store.connect()) as db, db:
            db.execute("UPDATE qq_turns SET state='held',portrait_hold=1 WHERE id=?", (old,))
    saved=backup.create('c'*32)
    remove_rows(p,'qq_turns','qq_group_turns')
    new,_=p.store.claim({**message('101'),'reply_to':''},ROLE);p.store.generated(new['id'],'新','new current')
    p.store.delivery(new['id'],'sending');p.store.delivery(new['id'],'sent','201')
    plan=backup.preview(saved['id'],['history']);assert plan['has_changes']
    result=backup.restore(plan['plan_token']);assert result['state']=='completed'
    restored=p.store.turn(old);assert restored['state']=='cancelled' and restored['restored_at']>0
    assert not p.store.delivery(old,'sending')
    assert p.store.turn(new['id'])['reply']=='new current'
    turn={'bot_id':BOT,'user_id':PEER,'character_id':ROLE}
    assert [r['id'] for r in p.store.context(turn,12)]==[new['id']]
    fresh,_=g.store.claim({**event('102'),'reply_to':''},ROLE,p.clock())
    assert g.store.context_turns(fresh,8,observations=True)==[]
    with closing(g.store.connect()) as db:assert recent_messages(db,(BOT,GROUP,ROLE))==[]
    rows=p.store.browse(BOT,PEER,ROLE)['turns'];assert len(rows)==2 and any(r['restored_at'] for r in rows)
    query.assert_not_awaited()


def test_restored_sent_status_preserved_but_does_not_start_proactive_model(tmp_path):
    backup,g,p,query,cfg,_=fixture(tmp_path);old,_=seed(p,g);saved=backup.create('d'*32)
    remove_rows(p,'qq_turns','qq_group_turns')
    plan=backup.preview(saved['id'],['history']);backup.restore(plan['plan_token'])
    assert p.store.turn(old)['state']=='sent' and p.store.context({'bot_id':BOT,'user_id':PEER,'character_id':ROLE})==[]
    proactive=QQProactive(g,chance=lambda:0)
    proactive.configure(BOT,0,enabled=True,min_minutes=30,max_minutes=90,idle_minutes=5,probability=100,daily_limit=1)
    with closing(g.store.connect()) as db,db:db.execute('UPDATE qq_proactive_settings SET next_at=0')
    assert asyncio.run(proactive.tick(BOT,cfg))['state']=='idle';query.assert_not_awaited()


def test_older_snapshot_does_not_reverse_episode_exclusion_or_completed_followup(tmp_path):
    from server.qq_episode_followups import open_items
    from test_qq_episode_followups import choice, deliver, reply

    backup,_,private,query,cfg,_=fixture(tmp_path)
    scope=('private',BOT,PEER,ROLE)
    now=private.clock()
    private.episodes.change(scope,0,'configure',enabled=True,automatic=True,capture=True)
    plan_text='明天继续画右下角。'
    opened=reply(private,query,cfg,now,'100',plan_text,followup=choice('open',plan_text,progress='右下角还差倒影'))
    deliver(private.store,opened,now=now)
    with closing(private.store.connect()) as db,db:
        db.execute("""INSERT INTO qq_episode_summaries
            (kind,bot_id,target_id,character_id,turn_id,source_message_id,member_id,summary,source_quote,state,created_at)
            VALUES (?,?,?,?,?,?,?,?,?,'saved',?)""",(*scope,opened['id'],'100',PEER,'正在画图',plan_text,now))
    saved=backup.create('6'*32)
    finished=reply(private,query,cfg,now,'101','倒影终于画完了',followup=choice(
        'close','倒影终于画完了',item_id=opened['id']))
    deliver(private.store,finished,now=now)
    remove_rows(private,'qq_episode_summaries')
    review=backup.preview(saved['id'],['history','memory'])
    private.episodes.change(scope,1,'exclude',id=opened['id'],excluded=True)
    with pytest.raises(HTTPException) as stale:
        backup.restore(review['plan_token'])
    assert stale.value.status_code==409
    review=backup.preview(saved['id'],['history','memory'])
    stats={row['table']:row for entry in review['entries'] for row in entry.get('tables',[])}
    assert stats['qq_episode_summaries']['skipped']==1
    assert stats['qq_episode_followups']['kept']==1
    assert not review['has_changes']
    with closing(private.store.connect()) as db:
        assert open_items(db,scope,0,now)==[]


def test_newer_exclusion_archive_blocks_older_memory_against_original_chat(tmp_path):
    backup, group, private, query, _, _ = fixture(tmp_path)
    scope = ('private', BOT, PEER, ROLE)
    turn_id, _ = seed(private, group)
    private.episodes.change(scope, 0, 'configure', enabled=True, automatic=True, capture=True)
    with closing(private.store.connect()) as db,db:
        db.execute("""INSERT INTO qq_episode_summaries
            (kind,bot_id,target_id,character_id,turn_id,source_message_id,member_id,summary,source_quote,state,created_at)
            VALUES (?,?,?,?,?,?,?,?,?,'saved',?)""",
            (*scope,turn_id,'100',PEER,'打过招呼','你好',private.clock()))
    older = backup.create('94'*16)
    private.episodes.change(scope, 1, 'exclude', id=turn_id, excluded=True)
    newer = backup.create('95'*16)
    remove_rows(private, 'qq_episode_summaries', 'qq_episode_exclusions', 'qq_episode_settings',
                'qq_turns', 'qq_group_turns')

    plan = backup.preview(newer['id'], ['memory'])
    assert backup.restore(plan['plan_token'])['state']=='completed'
    settings = private.episodes.settings(scope)
    assert not any(settings[key] for key in ('enabled','automatic','capture'))
    plan = backup.preview(older['id'], ['history','memory'])
    tables = {row['table']:row for entry in plan['entries'] for row in entry.get('tables',[])}
    assert tables['qq_episode_summaries']['skipped']==1
    assert backup.restore(plan['plan_token'])['state']=='completed'
    assert private.episodes.candidates(scope)==[]

    private.episodes.change(scope, settings['revision'], 'exclude', id=turn_id, excluded=False)
    current_plan = backup.preview(newer['id'], ['memory'])
    exclusions = next(row for entry in current_plan['entries'] for row in entry.get('tables',[])
                      if row['table']=='qq_episode_exclusions')
    assert exclusions['skipped']==1 and not current_plan['has_changes']
    plan = backup.preview(older['id'], ['memory'])
    assert backup.restore(plan['plan_token'])['state']=='completed'
    assert [row['id'] for row in private.episodes.candidates(scope)]==[turn_id]
    query.assert_not_awaited()


def test_restored_settled_choice_is_available_for_recall_without_reopening(tmp_path):
    from server.qq_episode_followups import open_items
    from test_qq_episode_followups import choice, deliver, reply

    backup, _, private, query, cfg, _ = fixture(tmp_path)
    scope = ('private', BOT, PEER, ROLE)
    now = private.clock()
    private.episodes.change(scope, 0, 'configure', enabled=True, automatic=True, capture=True)
    words = '画面的配色明天再定。'
    suggestion = '银白会显得冷一点，红金更暖。'
    opened = reply(private, query, cfg, now, '100', words, say=suggestion,
                   followup=choice('open', words, progress='配色还没定。'))
    deliver(private.store, opened, now=now, receipt='200')
    confirmed = '配色就定红金吧。'
    decided = reply(private, query, cfg, now, '101', confirmed, reply_to='200',
                    followup=choice('resolve', confirmed, item_id=opened['id'], progress='配色采用红金。'))
    deliver(private.store, decided, now=now, receipt='201')
    saved = backup.create('8'*32)
    remove_rows(private, 'qq_episode_followups', 'qq_turns')
    plan = backup.preview(saved['id'], ['history', 'memory'])
    assert backup.restore(plan['plan_token'])['state'] == 'completed'

    rows = private.episodes.candidates(scope, include_decisions=True)
    evidence, = [row['decision'] for row in rows if row['id'] == decided['id']]
    assert evidence['confirmed_words'] == confirmed and evidence['earlier_delivered_replies'] == [suggestion]
    assert private.episodes.candidates(scope) == []
    with closing(private.store.connect()) as db:
        assert open_items(db, scope, 0, now) == []


def test_shared_project_restore_requires_source_dialogue_and_keeps_newer_edits(tmp_path):
    from test_qq_shared_projects import AGREE, SCOPE, START, TITLE, say, update

    backup, _, private, model, config, _ = fixture(tmp_path)
    clock = [private.clock()]
    private.episodes.change(SCOPE, 0, 'configure', enabled=True, automatic=True, capture=True)
    root = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE))
    words = '把《雾线》列进去。'
    original = say(private, model, config, clock, '101', words, words,
                   update('add', words, words, project_id=root, by='user', text='《雾线》'))
    snapshot = backup.create('d1'*16)
    words = '《雾线》这条改成暂时待定。'
    say(private, model, config, clock, '102', words, words,
        update('replace', words, words, project_id=root, entry_id=original, text='暂时待定'))
    edited_snapshot = backup.create('d2'*16)

    def counts(plan):
        return next(row for resource in plan['entries'] for row in resource.get('tables', [])
                    if row['table'] == 'qq_shared_project_events')

    plan = backup.preview(snapshot['id'], ['history', 'memory'])
    assert counts(plan)['kept'] == 2
    assert private.shared_projects.view(SCOPE, root)['project']['entries'][0]['text'] == '暂时待定'
    scope_input = dict(zip(('bot_id', 'user_id', 'character_id'), SCOPE[1:]))
    scopes = backup.rehearse(snapshot['id'], None)['scopes']
    assert len(scopes) == 1 and all(scopes[0][key] == value for key, value in scope_input.items())
    comparison = backup.rehearse(snapshot['id'], scope_input)
    project_check = next(item for item in comparison['checks'] if item['kind'] == 'shared_project')
    assert project_check['different'] == 1 and project_check['matched'] == project_check['missing'] == 0

    remove_rows(private, 'qq_shared_project_events', 'qq_turns')
    no_sources = backup.preview(edited_snapshot['id'], ['memory'])
    assert counts(no_sources)['skipped'] == 3 and not no_sources['has_changes']
    restore = backup.preview(edited_snapshot['id'], ['history', 'memory'])
    assert counts(restore)['new'] == 3
    assert backup.restore(restore['plan_token'])['state'] == 'completed'
    assert private.shared_projects.view(SCOPE, root)['project']['entries'][0]['text'] == '暂时待定'

    with closing(private.store.connect()) as db, db:
        db.execute("DELETE FROM qq_shared_project_events WHERE project_id=? AND operation='replace'", (root,))
    restore = backup.preview(edited_snapshot['id'], ['history', 'memory'])
    assert counts(restore)['new'] == 1 and counts(restore)['kept'] == 2
    assert backup.restore(restore['plan_token'])['state'] == 'completed'
    assert private.shared_projects.view(SCOPE, root)['project']['entries'][0]['text'] == '暂时待定'


def test_character_project_restore_keeps_grounded_conclusions_without_restarting_old_reading(tmp_path):
    from datetime import datetime
    from unittest.mock import AsyncMock
    from test_qq_character_projects import EPISODE_SCOPE, GOAL, REFERENCE, current, deliver, propose, say
    from test_qq_reading import ARTICLE, due, page, subscription
    from server.qq_peer_proactive import DEFAULTS, TZ

    backup, _, private, model, config, _ = fixture(tmp_path)
    clock = [1800000000.0]
    private.clock = lambda: clock[0]
    private.reading.reflection.configure(ROLE, 0, True, 3, 60)
    private.episodes.change(EPISODE_SCOPE, 0, 'configure', enabled=True, automatic=True, capture=True)
    reading = private.reading
    sub = subscription(reading.store, query='魂类攻略')
    draft = say(private, model, config, clock, '100',
                proposal=propose(next_read={'subscription_id': sub['id'], 'focus': '新手怎么读起手'}))
    deliver(private.store, draft, clock)
    passage = '看到敌人抬肩时，先看接下来的武器走向。'
    text = '先看抬肩，再顺着武器走向判断。这个练习比一开始就背招式更容易做。'
    reading.lookup_subscription = AsyncMock(return_value={'state': 'ready', 'sources': [{'url': ARTICLE}]})
    reading.reader.read = AsyncMock(return_value=page(text=passage))
    model.side_effect = None
    model.return_value = json.dumps({'project_update': {'decision': 'finish', 'goal': GOAL,
        'reason': '这篇给了具体练法。', 'progress': '找到了观察起手的方法。', 'source_quote': passage,
        'conclusion': text, 'next_read': None}}, ensure_ascii=False)
    due(reading.store, sub['id'], clock[0])
    assert asyncio.run(reading.tick(config)) == {'state': 'saved'}
    assert current(private.store)['written_conclusion'] == text
    supporting_reading = current(private.store)['source_id'].removeprefix('p:')

    peer = private.peer_proactive
    peer.configure(EPISODE_SCOPE[1:], 0, **{**DEFAULTS, 'enabled': True, 'share_project_results': True})
    clock[0] = datetime.fromtimestamp(clock[0]+86400,TZ).replace(hour=12,minute=0,second=0).timestamp()
    pause = say(private, model, config, clock, '109', text='我先去吃饭。', words='好，回头聊。')
    deliver(private.store, pause, clock, receipt='1109')
    clock[0] += 4*3600
    spoken = '先看抬肩，然后跟着武器走向练一次。'
    model.side_effect = None
    model.return_value = json.dumps({'respond':True,'action':None,'say':spoken,'translation':spoken,'share_choice':1},
                                    ensure_ascii=False)
    share = asyncio.run(peer.tick(BOT,config))
    assert share['state']=='generated'
    assert peer.delivery(share['id'],'sending',config) and peer.delivery(share['id'],'sent',config,'9860')

    another = '找几篇讲地图层次的攻略'
    draft = say(private, model, config, clock, '101', words='我又想找点地图设计的资料。',
        proposal=propose(goal=another, own_words='我又想找点地图设计的资料。',
                         next_read={'subscription_id': sub['id'], 'focus': '地图捷径如何设计'}))
    deliver(private.store, draft, clock)
    saved = backup.create('d3'*16)

    def counts(plan):
        return next(row for resource in plan['entries'] for row in resource.get('tables', [])
                    if row['table'] == 'qq_character_projects')

    remove_rows(private, 'qq_character_projects', 'qq_turns', 'qq_reading_runs', 'qq_peer_proactive_runs')
    assert counts(backup.preview(saved['id'], ['memory']))['skipped'] == 3
    scope_input = dict(zip(('bot_id', 'user_id', 'character_id'), EPISODE_SCOPE[1:]))
    report = backup.rehearse(saved['id'], scope_input)
    own = next(item for item in report['checks'] if item['kind'] == 'character_project')
    assert own['matched'] == own['expected'] == 2
    assert text in [example['evidence']['written'] for example in own['examples']]
    assert current(private.store) is None
    restore = backup.preview(saved['id'], ['history', 'memory'])
    assert counts(restore)['new'] == 3
    assert backup.restore(restore['plan_token'])['state'] == 'completed'
    assert counts(backup.preview(saved['id'], ['history', 'memory']))['kept'] == 3

    say(private, model, config, clock, '102', text='之前找的攻略，最后有什么结论？', words=text)
    prompt = model.call_args.args[0][0]['content']
    context = json.JSONDecoder().raw_decode(prompt.split(REFERENCE, 1)[1])[0]
    assert context['goal'] == another and context['written_conclusion']['text'] == text
    assert context['written_conclusion']['basis']['quote'] == passage
    assert context['written_conclusion']['reason'] == '这篇给了具体练法。'
    assert 'findings' not in context
    assert context['archived_reading'] == '地图捷径如何设计'
    assert 'planned_reading' not in context
    say(private, model, config, clock, '112', text='你当时怎么得出这个看法的？', words=text, reply_to='9860')
    context = json.JSONDecoder().raw_decode(model.call_args.args[0][0]['content'].split(REFERENCE,1)[1])[0]
    assert context['quoted_project_words']==spoken
    assert context['quoted_conclusion']['conclusion']==text and context['quoted_conclusion']['basis']['quote']==passage
    clock[0] += 86400
    reading.lookup_subscription.return_value = {'state': 'empty', 'sources': []}
    due(reading.store, sub['id'], clock[0])
    assert asyncio.run(reading.tick(config)) == {'state': 'no_new'}
    assert reading.store.view(ROLE)['entries'][0]['scope'] == ''
    assert current(private.store)['read_run_id'] == ''

    request = '上回你想找地图捷径的设计，后来还想看看吗？'
    choice = '想，我还挺想知道怎么让玩家自己发现那条路。'
    draft = say(private, model, config, clock, '103', text=request, words=choice, proposal=propose(
        'advance', goal=another, source_quote=request, own_words=choice, progress=current(private.store)['progress'],
        reason='想看看关卡怎么给暗示。', next_read={'subscription_id': sub['id'], 'focus': '地图捷径如何设计'}))
    assert current(private.store)['restored_at'] > 0
    deliver(private.store, draft, clock)
    assert current(private.store)['restored_at'] == 0
    clock[0] += 86400
    due(reading.store, sub['id'], clock[0])
    assert asyncio.run(reading.tick(config)) == {'state': 'no_new'}
    assert reading.store.view(ROLE)['entries'][0]['scope'] == f'{BOT}:private:{PEER}'
    assert current(private.store)['read_run_id']

    def withdraw_during_reply(messages, *, response_schema, **_options):
        assert passage in messages[0]['content']
        reading.store.change(ROLE,'remove_note',id=supporting_reading)
        return json.dumps({**dict.fromkeys(response_schema['required']),'say':text,'translation':text},ensure_ascii=False)

    model.side_effect=withdraw_during_reply
    quote={**message('113','能再说说这条建议的根据吗？'),'reply_to':'9860','timestamp':int(clock[0])}
    invalidated=asyncio.run(private.reply(quote,config))
    assert invalidated['state']=='cancelled' and not invalidated['reply']


@pytest.mark.parametrize('revocation', ['reading', 'legacy', 'origin'])
def test_cold_restore_preserves_only_the_independently_supported_project_conclusion(tmp_path, revocation):
    from unittest.mock import AsyncMock
    from server.qq_reading import reading_day
    from server.qq_shared_moments import moments_for_chat
    from test_qq_character_projects import EPISODE_SCOPE, GOAL, REFERENCE, current, deliver, propose, say
    from test_qq_episodes import SituationEncoder
    from test_qq_reading import ARTICLE, due, page, subscription

    backup, _, private, model, config, _ = fixture(tmp_path)
    clock = [1800000000.0]
    private.clock = lambda: clock[0]
    reflection = private.reading.reflection
    reflection.configure(ROLE, 0, True, 3, 60)
    private.episodes.change(EPISODE_SCOPE, 0, 'configure', enabled=True, automatic=True, capture=True)
    reading = private.reading
    sub = subscription(reading.store, query='魂类攻略')
    opened = say(private, model, config, clock, '100',
                 proposal=propose(next_read={'subscription_id': sub['id'], 'focus': '新手如何观察收势'}))
    deliver(private.store, opened, clock)
    focus = {'subscription_id': sub['id'], 'focus': '同一起手有没有不同的追击'}
    earlier_quote = '固定连段数够三次之后就会收势。'
    earlier_words = '初学者可以先数三下，再等反击。'
    later_quote = '同一起手有时接两次，有时接四次。'
    later_words = '遇到变招的敌人，我会等最后一次收势。'
    reading.lookup_subscription = AsyncMock()
    reading.reader.read = AsyncMock()

    def read_conclusion(url, quote, words, **extra):
        reading.lookup_subscription.return_value = {'state': 'ready', 'sources': [{'url': url}]}
        reading.reader.read.return_value = page(url, text=quote)
        model.side_effect = None
        model.return_value = json.dumps({'project_update': {'decision': 'finish', 'goal': GOAL,
            'reason': '这篇找到了不同的出招例子。', 'progress': '写下了怎么选反击时机。',
            'source_quote': quote, 'conclusion': words, **extra}}, ensure_ascii=False)
        due(reading.store, sub['id'], clock[0])
        assert asyncio.run(reading.tick(config)) == {'state': 'saved'}
        row = current(private.store)
        assert row['written_conclusion'] == words
        return row

    earlier = read_conclusion(ARTICLE, earlier_quote, earlier_words, next_read=focus)
    clock[0] += 86400
    written = read_conclusion(ARTICLE + '2', later_quote, later_words)
    clock[0] += 86400
    question = '你后来怎么想的？'
    spoken = '我还是会看最后一下有没有收势。'
    draft = say(private, model, config, clock, '101', text=question, words=spoken,
                proposal=propose('present', source_quote=question, own_words=spoken, result_excerpt=spoken))
    deliver(private.store, draft, clock, receipt='1101')

    older = backup.create('a1'*16)
    old_reading_id = earlier['source_id'].removeprefix('p:')
    if revocation == 'legacy':
        with closing(private.store.connect()) as db, db:
            db.execute('DELETE FROM qq_reading_runs WHERE id=?', (old_reading_id,))
    else:
        reading.store.change(ROLE, 'remove_note', id=old_reading_id)
    withdraw_origin = revocation == 'origin'
    if withdraw_origin:
        private.episodes.change(EPISODE_SCOPE, private.episodes.settings(EPISODE_SCOPE)['revision'],
                                'exclude', id=opened, excluded=True)
    saved = backup.create('a2'*16)
    _, folder = backup.load(saved['id'], verify=True)

    cold_path = tmp_path/'fresh'
    cold_path.mkdir()
    fresh, _, target, model, config, _ = fixture(cold_path)
    target.clock = lambda: clock[0]
    target.episodes.change(EPISODE_SCOPE, 0, 'configure', enabled=True, automatic=True, capture=True)
    target.reading.reflection.configure(ROLE, 0, True, 3, 60)
    fresh.root.mkdir()
    copytree(folder, fresh.root/folder.name)
    _, old_folder = backup.load(older['id'], verify=True)
    copytree(old_folder, fresh.root/old_folder.name)

    scope = dict(zip(('bot_id', 'user_id', 'character_id'), EPISODE_SCOPE[1:]))
    report = fresh.rehearse(saved['id'], scope, 'empty')
    check = next(row for row in report['checks'] if row['kind'] == 'character_project')
    assert check['expected'] == check['matched'] == (0 if withdraw_origin else 1)
    if not withdraw_origin:
        sample = check['examples'][0]['evidence']
        assert sample['basis']['quote'] == later_quote and sample['written'] == later_words
        assert sample['delivered'] == spoken

    memory_only = fresh.preview(saved['id'], ['memory'])
    assert next(row for resource in memory_only['entries'] for row in resource.get('tables', [])
                if row['table'] == 'qq_reading_runs')['new'] == 0
    plan = fresh.preview(saved['id'], ['history', 'memory'])
    assert fresh.restore(plan['plan_token'])['state'] == 'completed'
    assert not fresh.preview(saved['id'], ['history', 'memory'])['has_changes']
    if withdraw_origin:
        assert current(target.store) is None
        assert not target.reading.store.view(ROLE)['entries']
        return

    stale_restore = fresh.preview(older['id'], ['history', 'memory'])
    assert next(row for resource in stale_restore['entries'] for row in resource.get('tables', [])
                if row['table'] == 'qq_reading_runs')['new'] == 0
    with closing(target.store.connect()) as db:
        redacted = db.execute('SELECT * FROM qq_character_projects WHERE revision=?', (earlier['revision'],)).fetchone()
        assert redacted['source_id'].startswith('withdrawn:')
        assert redacted['read_run_id'] == written['source_id'].removeprefix('p:')
        assert not any(redacted[key] for key in ('reason', 'written_conclusion', 'evidence_quote'))
    say(target, model, config, clock, '102', text='之前的攻略最后想到什么了？', words=later_words)
    prompt = model.call_args.args[0][0]['content']
    assert earlier_words not in prompt and earlier_quote not in prompt
    context = json.JSONDecoder().raw_decode(prompt.split(REFERENCE, 1)[1])[0]
    assert context['latest_supported_conclusion']['said_to_user'] == spoken
    written_day = reading_day(written['created_at'])
    dated = moments_for_chat(target, EPISODE_SCOPE, f'{written_day}..{written_day}', own_work_config=config)
    entry, = dated['entries']
    assert entry['written_conclusion'] == later_words and entry['finding']['quote'] == later_quote
    assert 'shared_words' not in entry

    # A backup created after the migration still carries the same grounded result.
    resaved = fresh.create('a3'*16)
    report = fresh.rehearse(resaved['id'], scope, 'empty')
    check = next(row for row in report['checks'] if row['kind'] == 'character_project')
    assert check['matched'] == check['expected'] == 1
    model.side_effect = None
    model.return_value = json.dumps({'answer': later_words, 'quote': later_quote}, ensure_ascii=False)
    rehearsal = asyncio.run(fresh.rehearse_answer(
        resaved['id'], scope, 'character_project', 0, check['examples'][0]['evidence_key']))
    assert rehearsal['answer'] == later_words and rehearsal['quote'] == later_quote

    new_topic = '我最近想找些地图捷径设计的例子。'
    new_goal = '了解地图里的捷径怎么设计'
    new_project = say(target, model, config, clock, '103', text=new_topic, words=new_topic,
                      proposal=propose(goal=new_goal, source_quote=new_topic, own_words=new_topic))
    deliver(target.store, new_project, clock, receipt='1103')
    indirect = '我换了款游戏，敌人抬手的动作一样，后面却有时多砍一下。'
    target.episodes.encoder = SituationEncoder(indirect, later_words)
    say(target, model, config, clock, '104', text=indirect, words=later_words)
    prompt = model.call_args.args[0][0]['content']
    context = json.JSONDecoder().raw_decode(prompt.split(REFERENCE, 1)[1])[0]
    assert context['goal'] == new_goal
    assert context['named_earlier_project']['latest_supported_conclusion']['basis']['quote'] == later_quote
    assert earlier_quote not in prompt and earlier_words not in prompt


def test_project_reading_without_a_candidate_survives_a_cold_restore(tmp_path):
    from unittest.mock import AsyncMock
    from server.qq_reading import reading_day
    from server.qq_shared_moments import moments_for_chat
    from test_qq_character_projects import EPISODE_SCOPE, deliver, propose, say
    from test_qq_reading import due, subscription

    backup, _, private, model, config, _ = fixture(tmp_path)
    clock = [1800000000.0]
    private.clock = lambda: clock[0]
    private.reading.reflection.configure(ROLE, 0, True, 3, 60)
    private.episodes.change(EPISODE_SCOPE, 0, 'configure', enabled=True, automatic=True, capture=True)
    reading = private.reading
    sub = subscription(reading.store, query='魂类攻略')
    focus = '新手怎么判断攻击前摇'
    opened = say(private, model, config, clock, '100',
                 proposal=propose(next_read={'subscription_id': sub['id'], 'focus': focus}))
    deliver(private.store, opened, clock)
    clock[0] += 86400
    due(reading.store, sub['id'], clock[0])
    reading.lookup_subscription = AsyncMock(return_value={'state': 'empty', 'sources': []})
    assert asyncio.run(reading.tick(config)) == {'state': 'no_new'}
    saved = backup.create('d7'*16)
    scope = dict(zip(('bot_id', 'user_id', 'character_id'), EPISODE_SCOPE[1:]))
    report = backup.rehearse(saved['id'], scope, 'empty')
    own = next(item for item in report['checks'] if item['kind'] == 'character_project')
    assert own['matched'] == own['expected'] == 1
    attempt = own['examples'][0]['evidence']['reading_attempt']
    assert attempt['question'] == focus and attempt['what_happened'] == 'no_new_candidate_in_that_search'

    remove_rows(private, 'qq_reading_runs', 'qq_character_projects')
    plan = backup.preview(saved['id'], ['history', 'memory'])
    assert backup.restore(plan['plan_token'])['state'] == 'completed'
    restored_entry, = reading.store.view(ROLE)['entries']
    assert restored_entry['state'] == 'no_new' and restored_entry['model_claimed'] == 0
    day, = reading.reflection.projects.view(EPISODE_SCOPE, config)['projects']
    shown = day['last_reading_attempt']
    assert shown['what_happened'] == attempt['what_happened'] and 'planned_reading' not in day
    assert shown['diagnostics']['search_state'] == 'empty' and focus not in json.dumps(shown['diagnostics'], ensure_ascii=False)
    attempted_day = reading_day(clock[0])
    history = moments_for_chat(private, EPISODE_SCOPE, f'{attempted_day}..{attempted_day}', own_work_config=config)
    dated, = history['entries']
    assert dated['date'] == attempted_day and dated['reading_attempt'] == attempt
    assert 'diagnostics' not in dated['reading_attempt'] and 'written_conclusion' not in dated


def test_rehearsal_requires_matching_opinion_evidence_and_leaves_current_database_alone(tmp_path):
    from test_qq_reflection import answer, seed as reading_seed, tick

    backup, _, private, model, config, _ = fixture(tmp_path)
    clock = [1800000000.0]
    private.clock = lambda: clock[0]
    reflection = private.reading.reflection
    reflection.configure(ROLE, 0, True, 3, 60)
    turn, _ = private.store.claim(message('100', '看完了，我们再想想怎么设计。'), ROLE)
    private.store.generated(turn['id'], '我再想想。', '我再想想。')
    assert private.store.delivery(turn['id'], 'sending') and private.store.delivery(turn['id'], 'sent', '200')
    clock[0] += 10
    first = reading_seed(private, clock, url='https://example.com/first-opinion')
    model.return_value = json.dumps(answer(first, stance='我更喜欢及时告诉玩家哪里做错了。'))
    assert tick(reflection, config) == {'state': 'saved'}
    with closing(private.store.connect()) as db:
        opinion, = reflection.heads(db, ROLE)
    clock[0] += 86400
    changed_text = '把尝试的空间留给玩家，可以先不说明每一步。'
    second = reading_seed(private, clock, url='https://example.com/second-opinion', body=changed_text)
    changed = '我更喜欢先留一点探索空间，卡住时再给提示。'
    model.return_value = json.dumps(answer(second, uid=opinion['id'], decision='revise', stance=changed,
                                          quote=changed_text))
    assert tick(reflection, config) == {'state': 'saved'}
    saved = backup.create('d4'*16)
    scope = {'bot_id': BOT, 'user_id': PEER, 'character_id': ROLE}
    remove_rows(private, 'qq_reflection_notes')

    def evidence(report):
        return next(check for check in report['checks'] if check['kind'] == 'opinion_change')

    acceptable = evidence(backup.rehearse(saved['id'], scope))
    assert acceptable['expected'] == acceptable['matched'] == 1
    assert acceptable['examples'][0]['evidence']['after'] == changed
    with closing(private.store.connect()) as db, db:
        assert reflection.heads(db, ROLE) == []
        db.execute('UPDATE qq_reading_runs SET impression=? WHERE id=?', ('同一编号，但正文已经不同。', second[2:]))
    mismatch = evidence(backup.rehearse(saved['id'], scope))
    assert mismatch['expected'] == mismatch['missing'] == 1 and not mismatch['matched']
    empty_report = backup.rehearse(saved['id'], scope, 'empty')
    assert empty_report['mode'] == 'empty' and evidence(empty_report)['matched'] == 1
    assert not any(empty_report['memory'].values())
    with closing(private.store.connect()) as db:
        assert reflection.heads(db, ROLE) == []
        assert db.execute('SELECT impression FROM qq_reading_runs WHERE id=?', (second[2:],)).fetchone()[0] == '同一编号，但正文已经不同。'
    with pytest.raises(HTTPException, match='404'):
        backup.rehearse(saved['id'], {**scope, 'character_id': 'kurisu'})


def test_private_note_rehearsal_compares_only_the_selected_friend_and_role(tmp_path):
    backup, group, private, model, config, _ = fixture(tmp_path)
    seed(private, group)
    notes = private.peer_memory(BOT, PEER)
    notes.change(ROLE, 0, 'configure', enabled=True)
    original = '希望被叫作云尾。'
    first = notes.change(ROLE, 1, 'save', text=original, enabled=True)['entries'][0]
    notes.change(ROLE, 2, 'pin', pinned=True, id=first['id'])
    notes.change(ROLE, 3, 'save', text='暂存的旧称呼。', enabled=False)
    notes.change('kurisu', 0, 'save', text='另一角色的独立记忆。', enabled=True)
    other = PersonalMemoryStore(notes.path.with_name(f'{BOT}-111111111.sqlite3'))
    other.change(ROLE, 0, 'save', text='另一好友的独立记忆。', enabled=True)
    saved = backup.create('d8'*16)
    selection = {'bot_id': BOT, 'user_id': PEER, 'character_id': ROLE}

    def check(mode):
        report = backup.rehearse(saved['id'], selection, mode)
        return report, next(item for item in report['checks'] if item['kind'] == 'private_note')

    report, cold = check('empty')
    assert cold['matched'] == cold['expected'] == 2 and not report['private_notes_enabled']
    assert {item['evidence']['memory_words'] for item in cold['examples']} == {original, '暂存的旧称呼。'}
    report, current = check('current')
    assert current['matched'] == 2 and report['private_notes_enabled'] and not report['memory']['enabled']
    assert report['current_conversation']['role'] == ROLE and report['current_conversation']['allowlisted']
    sample = next(index for index, item in enumerate(current['examples']) if item['evidence']['pinned'])
    paused = next(index for index, item in enumerate(current['examples']) if not item['evidence']['note_enabled'])
    model.return_value = json.dumps({'answer': '叫你云尾，对吧？', 'quote': '云尾'}, ensure_ascii=False)
    selected_key = current['examples'][sample]['evidence_key']
    response = asyncio.run(backup.rehearse_answer(saved['id'], selection, 'private_note', sample, selected_key))
    assert response['quote'] == '云尾' and model.await_count == 1
    with pytest.raises(HTTPException, match='这条独立记忆没有启用'):
        asyncio.run(backup.rehearse_answer(saved['id'], selection, 'private_note', paused, current['examples'][paused]['evidence_key']))
    with pytest.raises(HTTPException, match='这条记录的依据已变化'):
        asyncio.run(backup.rehearse_answer(saved['id'], selection, 'private_note', paused, selected_key))
    assert model.await_count == 1

    notes.change(ROLE, 4, 'save', text='现在更想被叫作阿云。', enabled=True, id=first['id'])
    difference = check('current')[1]
    assert difference['different'] == 1
    changed = next(item for item in difference['examples'] if item['status'] == 'different')
    assert changed['evidence']['memory_words'] == original and changed['current']['memory_words'] == '现在更想被叫作阿云。'
    assert notes.snapshot(ROLE)['entries'][0]['text'] == '现在更想被叫作阿云。'


@pytest.mark.parametrize('excluded', [False, True])
def test_reviewed_friend_note_keeps_its_confirmed_source_across_recovery(tmp_path, excluded):
    from server.qq_peer_memory_maintenance import note_sources

    backup, group, private, _, _, _ = fixture(tmp_path)
    turn, _ = seed(private, group)
    source = private.store.turn(turn)
    review = private.memory_review(BOT, PEER)
    review.configure(ROLE, 0, True)
    candidate = 'c'*32
    text = '审核通过的称呼。'
    with closing(review.memory._connect(write=True)) as db, db:
        db.execute('INSERT INTO qq_memory_candidates VALUES (?,?,?,?,?,?,?,?)',
            (candidate, ROLE, text, turn, source['text'], source['created_at'], source['created_at'], 'pending'))
    accepted = review.decide(ROLE, candidate, accept=True, text=text, memory_revision=0)['memory']
    entry, = accepted['entries']
    review.memory.change(ROLE, 1, 'pin', pinned=True, id=entry['id'])
    saved = backup.create('db'*16)
    if excluded:
        private.episodes.change(('private',BOT,PEER,ROLE), 0, 'exclude', id=turn, excluded=True)
    managed, = private.peer_maintenance(BOT, PEER).view(ROLE)['memory']['entries']
    assert bool(managed.get('sources')) == (not excluded)
    review.memory.path.unlink()
    selection = {'bot_id': BOT, 'user_id': PEER, 'character_id': ROLE}
    for mode, count in [('current', int(not excluded)), ('empty', 1)]:
        note = next(check for check in backup.rehearse(saved['id'], selection, mode)['checks']
                    if check['kind'] == 'private_note')
        assert note['matched'] == note['expected'] == 1
        assert note['source_quotes'] == {'expected': 1, 'matched': count}
    restored = backup.preview(saved['id'], ['memory'])
    stats = next(row for item in restored['entries'] for row in item.get('tables', []) if row['table']=='qq_peer_memory_origins')
    assert stats['new'] == int(not excluded) and not review.memory.path.exists()
    assert backup.restore(restored['plan_token'])['state']=='completed'
    result, = review.memory.snapshot(ROLE)['entries']
    assert result['text'] == text and result['pinned']
    with closing(review.memory._connect(write=False)) as db:
        enriched, = note_sources(db,ROLE,[result])
    if excluded:
        assert 'sources' not in enriched
    else:
        origin, = enriched['sources']
        assert origin['source_quote'] == source['text'] and origin['source_turn_id'] == turn
    assert not backup.preview(saved['id'], ['memory'])['has_changes']
    if excluded:
        return

    # A second backup on a machine with only the restored notes carries the same verified excerpt.
    remove_rows(private, 'qq_turns')
    second = backup.create('dc'*16)
    review.memory.path.unlink()
    discovered, = backup.rehearse(second['id'], None)['scopes']
    assert {key: discovered[key] for key in selection} == selection
    check = next(check for check in backup.rehearse(second['id'], selection, 'empty')['checks']
                 if check['kind'] == 'private_note')
    assert check['source_quotes'] == {'expected': 1, 'matched': 1}
    plan = backup.preview(second['id'], ['memory'])
    assert backup.restore(plan['plan_token'])['state']=='completed'
    note, = private.peer_maintenance(BOT, PEER).view(ROLE)['memory']['entries']
    copied, = note['sources']
    assert copied['source_quote'] == source['text'] and copied['source_turn_id'] == turn
    with closing(review.memory._connect(write=True)) as db, db:
        db.execute('UPDATE qq_peer_memory_origins SET sources=? WHERE entry_id=?',
                   (json.dumps([{**copied, 'source_quote': '这句被修改过。'}]), note['id']))
    note, = private.peer_maintenance(BOT, PEER).view(ROLE)['memory']['entries']
    assert not note.get('sources')


def test_newer_deletion_survives_migration_and_blocks_an_old_note(tmp_path):
    backup, group, private, _, _, _ = fixture(tmp_path)
    seed(private, group)
    notes = private.peer_memory(BOT, PEER)
    original = '曾经的称呼。'
    note, = notes.change(ROLE, 0, 'save', text=original, enabled=True)['entries']
    older = backup.create('d9'*16)
    notes.change(ROLE, 1, 'delete', id=note['id'])
    newer = backup.create('da'*16)
    selection = {'bot_id': BOT, 'user_id': PEER, 'character_id': ROLE}

    def compare_old():
        rehearsal = backup.rehearse(older['id'], selection)
        return next(item for item in rehearsal['checks'] if item['kind'] == 'private_note')

    check = compare_old()
    assert check['removed'] == 1 and check['missing'] == 0 and check['examples'][0]['status'] == 'removed'
    assert original not in json.dumps(check, ensure_ascii=False)
    assert not backup.preview(older['id'], ['memory'])['has_changes']

    notes.path.unlink()
    plan = backup.preview(newer['id'], ['memory'])
    assert plan['has_changes'] and not notes.path.exists()
    assert backup.restore(plan['plan_token'])['state'] == 'completed'
    assert notes.snapshot(ROLE)['entries'] == [] and compare_old()['removed'] == 1
    assert not backup.preview(older['id'], ['memory'])['has_changes']


def test_rehearsal_answer_uses_one_current_model_call_without_creating_a_qq_turn(tmp_path):
    from test_qq_shared_projects import AGREE, SCOPE, START, TITLE, say, update

    backup, _, private, model, config, _ = fixture(tmp_path)
    clock = [private.clock()]
    private.episodes.change(SCOPE, 0, 'configure', enabled=True, automatic=True, capture=True)
    root = say(private, model, config, clock, '100', START, AGREE, update('start', title=TITLE))
    words = '把走完第一张地图的体验放进清单。'
    say(private, model, config, clock, '101', words, words,
        update('add', words, words, project_id=root, by='user', text='走完第一张地图的体验'))
    card = backup.cards / (ROLE + '.toml')
    card_source = f'persona="原来的语气"\n[names]\ncharacter_id="{ROLE}"\nname="旧名字"\n'
    card.write_text(card_source, encoding='utf-8')
    saved = backup.create('d5'*16)
    selection = dict(zip(('bot_id', 'user_id', 'character_id'), SCOPE[1:]))
    assert backup.rehearse(saved['id'], selection)['role_card']['state'] == 'aligned'
    card.write_text(card_source.replace('原来的语气', '现在的语气'), encoding='utf-8')
    comparison = backup.rehearse(saved['id'], selection)
    assert comparison['role_card'] == {'state': 'different', 'name': '旧名字', 'changes': ['persona']}
    checked = next(check for check in comparison['checks'] if check['kind'] == 'shared_project')
    assert checked['matched'] == 1
    evidence_key = checked['examples'][0]['evidence_key']
    counts = private.store.counts()
    model.reset_mock()
    model.side_effect = None
    model.return_value = json.dumps({'answer': '我们已经放进去一条试玩体验。', 'quote': '走完第一张地图的体验'})
    result = asyncio.run(backup.rehearse_answer(saved['id'], selection, 'shared_project', 0, evidence_key))
    assert result['quote'] == '走完第一张地图的体验' and result['answer'] == '我们已经放进去一条试玩体验。'
    assert '走完第一张地图的体验' in model.call_args.args[0][-1]['content']
    assert private.store.counts() == counts and model.await_count == 1
    assert private.usage.view(feature='continuity_rehearsal')['totals']['calls'] == 1

    model.return_value = json.dumps({'answer': '我还需要回想一下。', 'quote': '从未记录过的引文'})
    assert asyncio.run(backup.rehearse_answer(saved['id'], selection, 'shared_project', 0, evidence_key))['quote'] is None

    async def interrupted_trial():
        started = asyncio.Event()

        async def slow_answer(*_args, **_kwargs):
            started.set()
            await asyncio.Event().wait()

        model.side_effect = slow_answer
        task = asyncio.create_task(backup.rehearse_answer(saved['id'], selection, 'shared_project', 0, evidence_key))
        await asyncio.wait_for(started.wait(), 3)
        async with private.lock.dialogue(SCOPE):
            private.lock.interrupt_idle()
        with pytest.raises(HTTPException, match='本次试答已让位'):
            await asyncio.wait_for(task, 3)

    asyncio.run(interrupted_trial())
    private.episodes.change(SCOPE, 1, 'configure', enabled=True, automatic=False, capture=False)
    with pytest.raises(HTTPException, match='409'):
        asyncio.run(backup.rehearse_answer(saved['id'], selection, 'shared_project', 0, evidence_key))
    assert model.await_count == 3 and private.store.counts() == counts


@pytest.mark.parametrize('kind', ['private', 'group'])
def test_restore_confirmed_interaction_preferences_with_their_original_conversation(tmp_path, kind):
    from test_qq_interaction import TEXT, answer, choice, sent

    backup, group, private, query, cfg, _ = fixture(tmp_path)
    scope = (kind, BOT, PEER if kind=='private' else GROUP, ROLE)
    channel, incoming = (private, message(text=TEXT)) if kind=='private' else (group, event(text=TEXT))
    original = choice()
    query.return_value = answer(original)
    confirmed = asyncio.run(channel.reply(incoming, cfg))
    sent(channel.store, confirmed)
    saved = backup.create('91'*16)
    private.interaction.configure(scope, 0, False)
    remove_rows(private, 'qq_interaction_preferences', 'qq_interaction_members', 'qq_interaction_proposals',
                'qq_turns', 'qq_group_turns')

    def stats(plan):
        return {row['table']:row for item in plan['entries'] for row in item.get('tables', [])}

    memory_only = backup.preview(saved['id'], ['memory'])
    assert not memory_only['has_changes'] and stats(memory_only)['qq_interaction_preferences']['skipped']==1
    assert stats(memory_only)['qq_interaction_preferences']['needs_history']==1
    plan = backup.preview(saved['id'], ['memory', 'history'])
    assert stats(plan)['qq_interaction_preferences']['new']==1
    query.reset_mock()
    assert backup.restore(plan['plan_token'])['state'] == 'completed'
    restored = private.interaction.view(scope)
    entry, = restored['entries']
    assert entry['text']==original['text'] and entry['source_quote']==TEXT and entry['member_id']==PEER
    assert entry['revision']>1 and not restored['enabled']
    assert not private.interaction.view(('private',BOT,'345678901',ROLE))['entries']
    stored = channel.store.turn(confirmed['id'])
    assert stored['restored_at']>0 and stored['state']=='sent'
    query.assert_not_awaited()

    # The record can be backed up again without reviving its original pending proposal.
    copied = backup.create('92'*16)
    remove_rows(private, 'qq_interaction_preferences', 'qq_interaction_members')
    assert stats(backup.preview(copied['id'], ['memory']))['qq_interaction_preferences']['new']==1
    private.episodes.change(scope, 0, 'exclude', id=confirmed['id'], excluded=True)
    filtered = stats(backup.preview(copied['id'], ['memory', 'history']))['qq_interaction_preferences']
    assert filtered['skipped']==1 and filtered['needs_history']==0


def test_restore_interaction_history_keeps_later_corrections_and_deletions(tmp_path):
    from test_qq_interaction import TEXT, answer, choice, sent

    backup, _, p, query, cfg, _ = fixture(tmp_path)
    scope = ('private',BOT,PEER,ROLE)
    query.return_value = answer(choice())
    sent(p.store, asyncio.run(p.reply(message('100',TEXT),cfg)))
    older = backup.create('93'*16)

    words = '以后我吐槽游戏时，直接给我攻略。'
    updated = choice('吐槽游戏时直接给攻略。', quote=words)
    query.return_value = answer(updated)
    sent(p.store, asyncio.run(p.reply(message('101',words),cfg)))
    assert not backup.preview(older['id'], ['memory'])['has_changes']
    choice_scope = dict(zip(('bot_id', 'user_id', 'character_id'), scope[1:]))

    def check_preference(report):
        return next(item for item in report['checks'] if item['kind'] == 'interaction_preference')

    merged = check_preference(backup.rehearse(older['id'], choice_scope))
    assert merged['different'] == 1 and merged['examples'][0]['evidence']['user_words'] == TEXT
    fresh = check_preference(backup.rehearse(older['id'], choice_scope, 'empty'))
    assert fresh['matched'] == 1 and fresh['examples'][0]['evidence']['preference'] == choice()['text']
    entry, = p.interaction.view(scope)['entries']
    assert entry['text']==updated['text']
    p.interaction.remove(scope, PEER, entry['slot'], entry['revision'])
    assert not backup.preview(older['id'], ['memory'])['has_changes']

    # The newer snapshot can carry the deletion even to a clean member record.
    newer = backup.create('94'*16)
    remove_rows(p, 'qq_interaction_members')
    plan = backup.preview(newer['id'], ['memory'])
    assert backup.restore(plan['plan_token'])['state']=='completed'
    assert not backup.preview(older['id'], ['memory'])['has_changes']
    assert not p.interaction.view(scope)['entries']


@pytest.mark.parametrize('kind', ['private', 'group'])
def test_restore_image_notes_for_confirmed_original_attachments(tmp_path, kind):
    from test_qq_episodes import Encoder
    from test_qq_image_memory import NOTE, response
    from test_qq_interaction import sent
    from test_qq_media import URL, png
    from server.qq_media import QQMedia

    backup, group, private, query, cfg, _ = fixture(tmp_path)
    private.media = QQMedia(downloader=lambda url: png((32 if url==URL else 48, 32)))
    memory = private.image_memory
    memory.encoder = Encoder()
    scope = (kind, BOT, PEER if kind=='private' else GROUP, ROLE)
    channel = private if kind=='private' else group
    group_arg = {'group':group} if kind=='group' else {}
    cfg.update(receive_images=True, group_receive_images=True)
    memory.change(scope, 0, 'configure', capture=True, recall=True)

    for index, url in enumerate((URL, URL+'&second=1')):
        mid = str(100+index)
        incoming = {**message(mid,text='看看这张图'),'image_url':url} if kind=='private' else event(
            mid,text='看看这张图',image_url=url,timestamp=int(private.clock())+index)
        query.return_value = response([NOTE])
        result = asyncio.run(channel.reply(incoming, cfg))
        if index==0:
            sent(channel.store, result)

    assert len(memory.rows(scope))==2
    saved = backup.create('93'*16)
    keep = min(memory.rows(scope),key=lambda row: row['message_id'])
    remove_rows(private, 'qq_image_memories', 'qq_image_memory_settings', 'qq_turns', 'qq_group_turns')
    def image_stats(plan):
        return next(row for item in plan['entries'] for row in item.get('tables',[])
                    if row['table']=='qq_image_memories')

    memory_only = backup.preview(saved['id'], ['memory'])
    assert not memory_only['has_changes'] and image_stats(memory_only)['needs_history']==1
    plan = backup.preview(saved['id'], ['history','memory'])
    assert (image_stats(plan)['new'],image_stats(plan)['skipped'])==(1,1)
    query.reset_mock()
    assert backup.restore(plan['plan_token'])['state']=='completed'
    assert memory.rows(scope)==[keep]
    assert memory.rows(('private',BOT,'345678901',ROLE))==[]
    assert memory.search(scope,'猫',**group_arg)['state']=='disabled'
    current = memory.settings(scope)
    assert not current['capture'] and not current['recall']
    memory.change(scope,current['revision'],'configure',capture=False,recall=True)
    match, = memory.search(scope,'戴红围巾的猫',**group_arg)['entries']
    assert match['note_id']==keep['id'] and match['summary']==NOTE['summary']

    private.episodes.change(scope,0,'exclude',id=keep['turn_id'],excluded=True)
    assert not memory.search(scope,'戴红围巾的猫',**group_arg)['entries']
    assert channel.store.turn(keep['turn_id'])['restored_at']>0
    memory.change(scope,memory.settings(scope)['revision'],'remove',id=keep['id'],note_revision=keep['revision'])
    assert not backup.preview(saved['id'], ['history','memory'])['has_changes']
    query.assert_not_awaited()


@pytest.mark.parametrize('kind', ['private', 'group'])
def test_topic_archives_restore_with_original_sources_and_explicit_selection(tmp_path, kind):
    from test_qq_episodes import seed as seed_text
    from test_qq_interaction import sent
    from test_qq_topic_archives import add, answer_group_schema, use

    backup, group, private, query, cfg, _ = fixture(tmp_path)
    scope = (kind,BOT,PEER if kind=='private' else GROUP,ROLE)
    group_arg = {'group':group} if kind=='group' else {}
    original = '先从长剑和盾牌练起'
    if kind=='group':
        answer_group_schema(query)
        turn = asyncio.run(group.reply(event('90',text=original),cfg))
        sent(group.store,turn)
        source = group.store.turn(turn['id'])
    else:
        source = seed_text(private,'90',text=original)
    archive = add(private,source,scope,**group_arg,summary='上次已经选定了配装，今天看打法。')
    use(private,archive,scope,**group_arg)
    saved = backup.create('96'*16)

    other_path = tmp_path/'new-install'
    other_path.mkdir()
    target, group, private, query, cfg, _ = fixture(other_path)
    copytree(backup.root/saved['id'],target.root/saved['id'])
    group_arg = {'group':group} if kind=='group' else {}
    def archives_stat(plan):
        return next(stat for item in plan['entries'] for stat in item.get('tables',[])
                    if stat['table']=='qq_topic_archives')

    memory_only = target.preview(saved['id'],['memory'])
    assert archives_stat(memory_only)['needs_history']==1
    plan = target.preview(saved['id'],['history','memory'])
    assert archives_stat(plan)['new']==1
    if kind=='group':
        profile = group.profiles.read(BOT,GROUP)
        group.profiles.save(BOT,GROUP,profile['character_id'],False,profile['revision'],ignored_members=[PEER])
        with pytest.raises(HTTPException) as stale:
            target.restore(plan['plan_token'])
        assert stale.value.status_code==409
        filtered = archives_stat(target.preview(saved['id'],['history','memory']))
        assert filtered['skipped']==1 and filtered['needs_history']==0
        profile = group.profiles.read(BOT,GROUP)
        group.profiles.save(BOT,GROUP,profile['character_id'],False,profile['revision'],ignored_members=[])
        plan = target.preview(saved['id'],['history','memory'])
    assert target.restore(plan['plan_token'])['state']=='completed'
    view = private.topic_archives.view(scope,**group_arg)
    assert view['active_state']=='none' and view['source_choices']==[]
    restored, = view['entries']
    assert restored['usable'] and restored['sources'][0]['speakers'][0]['text']==original
    assert not private.topic_archives.view(('private',BOT,'345678901',ROLE))['entries']
    assert not target.preview(saved['id'],['history','memory'])['has_changes']
    query.assert_not_awaited()

    use(private,restored,scope,**group_arg)
    if kind=='group':
        answer_group_schema(query)
        reply = asyncio.run(group.reply(event('101',text='接着我们上次的讨论吧'),cfg))
        sent(group.store,reply)
    else:
        reply = asyncio.run(private.reply(message('101',text='接着我们上次的讨论吧'),cfg))
        sent(private.store,reply)
    model_context = query.call_args.args[0]
    assert query.await_count==1 and restored['summary'] in model_context[0]['content']
    assert original not in str(model_context)
    private.episodes.change(scope,0,'exclude',id=source['id'],excluded=True)
    assert private.topic_archives.view(scope,**group_arg)['active_state']=='source_unavailable'
    assert private.topic_archives.prepare(source,**group_arg) is None


def test_group_archive_recovery_can_bootstrap_a_private_only_database(tmp_path):
    from server.qq_groups import QQGroupChannel
    from test_qq_channel import fixture as private_fixture
    from test_qq_interaction import sent
    from test_qq_topic_archives import add, answer_group_schema

    backup, group, private, query, config, _ = fixture(tmp_path)
    scope = ('group',BOT,GROUP,ROLE)
    answer_group_schema(query)
    turn = asyncio.run(group.reply(event('90',text='选好配装了'),config))
    sent(group.store,turn)
    archive = add(private,group.store.turn(turn['id']),scope,group=group)
    group.memory.change(*scope[1:],0,'put',id='',user_id=PEER,text='这个群喜欢聊配装。')
    saved = backup.create('9a'*16)

    path = tmp_path/'private-only'
    path.mkdir()
    private, store, query, _, _, config = private_fixture(path)
    config_path = path/'config.json'
    config_path.write_text(json.dumps(config),encoding='utf-8')
    settings_before = config_path.read_bytes()
    target = QQBackupCenter(private,config_path,cards=path/'characters',shared_memory=path/'shared.sqlite3')
    copytree(backup.root/saved['id'],target.root/saved['id'])

    assert target.preview(saved['id'],['history'])['has_changes']
    memory_only = target.preview(saved['id'],['memory'])
    archive_stat = next(stat for item in memory_only['entries'] for stat in item.get('tables',[])
                        if stat['table']=='qq_topic_archives')
    assert archive_stat['new']==0 and archive_stat['needs_history']==1
    plan = target.preview(saved['id'],['history','memory'])
    with closing(store.connect()) as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='qq_group_turns'").fetchone()
    assert target.restore(plan['plan_token'])['state']=='completed'
    assert config_path.read_bytes()==settings_before
    group = QQGroupChannel(private,config=lambda:config)
    assert group.store.turn(turn['id'])['restored_at']>0
    restored, = private.topic_archives.view(scope,group=group)['entries']
    assert restored['id']==archive['id'] and restored['usable']
    notes = group.memory.view(*scope[1:])
    assert notes['notes'][0]['text']=='这个群喜欢聊配装。' and not notes['enabled']
    query.assert_not_awaited()


def test_rolling_archives_keep_legacy_lineage_without_restoring_pending_work(tmp_path):
    from test_qq_episodes import seed as seed_text
    from test_qq_selected_pack import rolling_reply, send_rolling
    from test_qq_topic_archives import use

    backup, _, private, query, cfg, _ = fixture(tmp_path)
    scope = ('private',BOT,PEER,ROLE)
    private.auto_archives.configure(scope,0,True,4,3,continuity=True)
    early = [seed_text(private,str(80+i)) for i in range(4)]
    first = rolling_reply(private,query,cfg,'100','确定讨论方向',summary='先检查第一段对话的结论。')
    send_rolling(private,private.store,first)
    for i in range(4):
        seed_text(private,str(101+i))
    second = rolling_reply(private,query,cfg,'105','接着比较方案',summary='补充了第二批对话才确定的判断。')
    send_rolling(private,private.store,second)
    newer, older = private.topic_archives.view(scope)['entries']
    with closing(private.store.connect()) as db,db:
        # Before the archive column existed, the only lineage was on its saved run.
        db.execute('UPDATE qq_topic_archives SET continuity_parents=NULL')
        db.execute('UPDATE qq_topic_archives SET created_at=? WHERE id=?',(older['created_at']-60,newer['id']))
    saved = backup.create('97'*16)
    remove_rows(private,'qq_topic_archives','qq_topic_archive_state','qq_auto_archive_runs','qq_auto_archive_settings',
                'qq_turns')
    query.reset_mock()
    plan = backup.preview(saved['id'],['history','memory'])
    assert backup.restore(plan['plan_token'])['state']=='completed'
    archives = {entry['id']:entry for entry in private.topic_archives.view(scope)['entries']}
    assert {entry['id'] for entry in archives.values() if entry['usable']}=={older['id'],newer['id']}
    assert not private.auto_archives.settings(scope)['enabled']
    assert private.auto_archives.view(scope)['recent']==[]
    resaved = backup.create('99'*16)
    remove_rows(private,'qq_topic_archives','qq_topic_archive_state')
    assert backup.restore(backup.preview(resaved['id'],['memory'])['plan_token'])['state']=='completed'
    assert all(entry['usable'] for entry in private.topic_archives.view(scope)['entries'])
    use(private,archives[newer['id']],scope)
    private.episodes.change(scope,0,'exclude',id=early[0]['id'],excluded=True)
    assert private.topic_archives.view(scope)['active_state']=='source_unavailable'
    query.assert_not_awaited()


def test_restore_reading_subscriptions_as_paused_preferences_without_repeating_existing(tmp_path):
    from test_qq_reading import due, subscription

    backup, _, private, query, _, _ = fixture(tmp_path)
    reading = private.reading.store
    all_sites = subscription(reading,platform='all',query='黑暗之魂',read_pictures=True,
                             interval_minutes=180,daily_limit=1)
    rss = subscription(reading,platform='rss',query='独游公告',feed_url='https://example.com/releases.xml')
    edited = subscription(reading,platform='bilibili',query='旧兴趣')
    repeated = subscription(reading,platform='bilibili',query='Steam')
    due(reading,all_sites['id'],time.time())
    interrupted = reading.claim(time.time(),all_sites['id'])
    assert interrupted['state']=='checking'
    saved = backup.create('9b'*16)
    for row in (all_sites,rss,repeated):
        reading.change(ROLE,'remove',id=row['id'],revision=row['revision'])
    reading.change(ROLE,'subscription',id=edited['id'],revision=edited['revision'],query='改好的兴趣词',
                   platform='bilibili',enabled=True,interval_minutes=120,daily_limit=3)
    current_version = next(row for row in reading.view(ROLE)['subscriptions'] if row['id']==edited['id'])
    live_duplicate = subscription(reading,platform='bilibili',query='steam',enabled=False)
    remove_rows(private,'qq_reading_runs')

    plan = backup.preview(saved['id'],['memory'])
    stats = next(row for item in plan['entries'] for row in item.get('tables',[])
                 if row['table']=='qq_reading_subscriptions')
    assert (stats['new'],stats['kept'],stats['skipped'])==(2,2,0)
    assert backup.restore(plan['plan_token'])['state']=='completed'
    restored = {row['id']:row for row in reading.view(ROLE)['subscriptions']}
    assert set(restored)=={all_sites['id'],rss['id'],edited['id'],live_duplicate['id']}
    assert restored[edited['id']]==current_version and restored[live_duplicate['id']]==live_duplicate
    assert restored[rss['id']]['feed_url']=='https://example.com/releases.xml'
    for row in (all_sites,rss):
        recovered = restored[row['id']]
        assert not recovered['enabled'] and recovered['next_at']==0
        assert recovered['read_pictures']==row['read_pictures']
        assert (recovered['interval_minutes'],recovered['daily_limit'])==(row['interval_minutes'],row['daily_limit'])
        assert reading.claim(time.time()+300,row['id']) is None
    with closing(private.store.connect()) as db:
        assert not db.execute('SELECT 1 FROM qq_reading_runs WHERE id=?',(interrupted['run_id'],)).fetchone()
    assert not backup.preview(saved['id'],['memory'])['has_changes']
    query.assert_not_awaited()


def test_subscription_restore_respects_role_capacity_and_skips_invalid_feed(tmp_path,monkeypatch):
    from test_qq_reading import subscription

    backup, _, private, _, _, _ = fixture(tmp_path)
    reading = private.reading.store
    subscription(reading,platform='all',query='备份的兴趣')
    subscription(reading,'kurisu',platform='all',query='另一角色的兴趣')
    unsafe = subscription(reading,'kurisu',platform='rss',query='无效来源',feed_url='https://example.com/feed')
    with closing(private.store.connect()) as db,db:
        db.execute("UPDATE qq_reading_subscriptions SET feed_url='https://127.0.0.1/feed' WHERE id=?",(unsafe['id'],))
    saved = backup.create('9c'*16)
    remove_rows(private,'qq_reading_subscriptions')
    subscription(reading,query='本地兴趣')
    monkeypatch.setattr('server.qq_reading.SUBSCRIPTION_LIMIT',1)
    plan = backup.preview(saved['id'],['memory'])
    stats = next(row for item in plan['entries'] for row in item.get('tables',[])
                 if row['table']=='qq_reading_subscriptions')
    assert (stats['new'],stats['skipped'])==(1,2)
    assert backup.restore(plan['plan_token'])['state']=='completed'
    assert [row['query'] for row in reading.view(ROLE)['subscriptions']]==['本地兴趣']
    assert [row['query'] for row in reading.view('kurisu')['subscriptions']]==['另一角色的兴趣']


def test_restore_discovered_interests_with_public_sources_and_saved_pause(tmp_path):
    from test_qq_interests import setup as interest_fixture, decision, answer, tick, TOPIC
    from test_qq_reading import due

    private, _, query, _, config, now, root = interest_fixture(tmp_path)
    reading = private.reading.store
    interests = private.reading.interests
    query.return_value=answer([decision(),decision('类魂','类魂',source='tag')])
    assert tick(private,config)['state']=='saved'
    original={row['topic']:row for row in interests.view(ROLE)['items']}
    interests.set_state(ROLE,original[TOPIC]['id'],original[TOPIC]['revision'],'paused')
    child='匹诺曹的谎言'
    url=original['类魂']['source_url']+'?related=1'
    private.web.lookup.return_value={'state':'ready','sources':[{'url':url}]}
    article=private.reading.reader.read.return_value
    private.reading.reader.read.return_value={**article,'url':url,'public_context':{'comments':[child]}}
    query.return_value=answer([decision(child,child)])
    due(reading,root['id'],now)
    assert tick(private,config)['state']=='saved'
    with closing(private.store.connect()) as db,db:
        db.execute("UPDATE qq_reading_runs SET subscription_query='' WHERE url=?",(url,))
    config_path=tmp_path/'config.json'
    config_path.write_text(json.dumps(config),encoding='utf-8')
    backup=QQBackupCenter(private,config_path,cards=tmp_path/'characters',shared_memory=tmp_path/'shared.sqlite3')
    saved=backup.create('9d'*16)
    remove_rows(private,'qq_interest_items','qq_interest_reads','qq_reading_subscriptions','qq_reading_runs')
    query.reset_mock()

    plan=backup.preview(saved['id'],['memory'])
    assert backup.restore(plan['plan_token'])['state']=='completed'
    recovered={row['topic']:row for row in interests.view(ROLE)['items']}
    assert set(recovered)=={'类魂',TOPIC,child}
    assert recovered[child]['parent_id']==recovered['类魂']['id'] and recovered[child]['depth']==2
    assert recovered[TOPIC]['blocked'] and recovered[TOPIC]['state']=='paused'
    assert recovered['类魂']['source_url']==original['类魂']['source_url']
    child_reading=next(row for row in reading.view(ROLE)['entries'] if row['url']==url)
    assert child_reading['interest_topic']=='类魂' and child_reading['subscription_query']==root['query']
    assert '类魂' not in interests.reference(ROLE)
    sub,=reading.view(ROLE)['subscriptions']
    reading.change(ROLE,'subscription',**{field:sub[field] for field in (
        'id','platform','query','interval_minutes','daily_limit','revision')},enabled=True)
    assert '类魂' in interests.reference(ROLE) and TOPIC not in interests.reference(ROLE)
    assert sub['id']==root['id']
    with closing(private.store.connect()) as db,db:
        assert db.execute('SELECT count(*) FROM qq_interest_reads').fetchone()[0]==0
        db.execute("UPDATE qq_reading_runs SET state='forgotten',knowledge='' WHERE url=?",
                   (original['类魂']['source_url'],))
    remove_rows(private,'qq_interest_items')
    assert not backup.preview(saved['id'],['memory'])['has_changes']
    query.assert_not_awaited()


def test_restore_old_interest_with_original_seed_after_subscription_rename(tmp_path,monkeypatch):
    from server.qq_interests import QQInterests
    from server.qq_reading import ReadingStore
    from test_qq_interests import setup as interest_fixture, decision, answer, tick, TOPIC
    from test_qq_reading import due, subscription

    monkeypatch.setattr('server.qq_interests.MAX_ITEMS',1)
    private,_,query,_,config,now,root=interest_fixture(tmp_path)
    reading=private.reading.store
    interests=private.reading.interests
    query.return_value=answer([decision()])
    assert tick(private,config)['state']=='saved'
    item,=interests.view(ROLE)['items']
    with closing(private.store.connect()) as db,db:
        # Simulate a discovery written by the older schema.
        db.execute("UPDATE qq_interest_items SET seed_query='' WHERE id=?",(item['id'],))
    renamed=subscription(reading,id=root['id'],revision=root['revision'],query='城市建造')
    old,=interests.view(ROLE)['items']
    assert (old['seed_query'],old['subscription_state'])==('黑暗之魂','changed')
    next_topic='道路规划'
    url=old['source_url']+'?city=1'
    private.web.lookup.return_value={'state':'ready','sources':[{'url':url}]}
    article=private.reading.reader.read.return_value
    private.reading.reader.read.return_value={**article,'url':url,'public_context':{'comments':[next_topic]}}
    query.return_value=answer([decision(next_topic,next_topic)])
    due(reading,renamed['id'],now)
    assert tick(private,config)['state']=='saved'
    config_path=tmp_path/'config.json'
    config_path.write_text(json.dumps(config),encoding='utf-8')
    backup=QQBackupCenter(private,config_path,cards=tmp_path/'characters',shared_memory=tmp_path/'shared.sqlite3')
    with closing(private.store.connect()) as db,db:
        db.execute('ALTER TABLE qq_interest_items DROP COLUMN seed_query')
        db.execute('ALTER TABLE qq_reading_runs DROP COLUMN subscription_query')
    saved=backup.create('9e'*16)
    remove_rows(private,'qq_interest_items','qq_interest_reads','qq_reading_subscriptions','qq_reading_runs')
    private.reading.interests=interests=QQInterests(private)
    with closing(private.store.connect()) as db,db:
        ReadingStore.schema(db)
    query.reset_mock()

    assert backup.restore(backup.preview(saved['id'],['memory'])['plan_token'])['state']=='completed'
    recovered={row['topic']:row for row in interests.view(ROLE)['items']}
    assert {topic:(row['seed_query'],row['subscription_state']) for topic,row in recovered.items()}=={
        TOPIC:('黑暗之魂','changed'),next_topic:('城市建造','paused')}
    assert {row['subscription_query'] for row in reading.view(ROLE)['entries']}=={'黑暗之魂','城市建造'}
    sub,=reading.view(ROLE)['subscriptions']
    subscription(reading,id=sub['id'],revision=sub['revision'],query=sub['query'])
    assert next_topic in interests.reference(ROLE) and TOPIC not in interests.reference(ROLE)
    query.assert_not_awaited()


def test_restored_reading_stays_searchable_without_becoming_a_new_share_or_mood(tmp_path):
    from test_qq_reading_shares import SCOPE, reading, share_ready

    private,store,query,_,config,_=share_ready(tmp_path)
    note=reading(private,title='备份里的游戏绘画',reading_mood_at=private.clock()-60)
    with closing(store.connect()) as db:
        assert private.peer_proactive.reading_source(db,SCOPE)['id']==note['id']
    config_path=tmp_path/'config.json'
    config_path.write_text(json.dumps(config),encoding='utf-8')
    backup=QQBackupCenter(private,config_path,cards=tmp_path/'characters',shared_memory=tmp_path/'shared.sqlite3')
    saved=backup.create('9f'*16)
    remove_rows(private,'qq_reading_runs')

    assert backup.restore(backup.preview(saved['id'],['memory'])['plan_token'])['state']=='completed'
    restored,=private.reading.store.view(ROLE)['entries']
    assert (restored['title'],restored['id'])==(note['title'],note['id'])
    with closing(store.connect()) as db:
        row=db.execute('SELECT restored_at,reading_mood_at FROM qq_reading_runs WHERE id=?',(note['id'],)).fetchone()
        assert row['restored_at']>0 and row['reading_mood_at']==0
        assert private.peer_proactive.reading_source(db,SCOPE) is None
    fresh=reading(private,'b'*32,url=note['url']+'?fresh=1',title='刚读过的新文章')
    with closing(store.connect()) as db:
        assert private.peer_proactive.reading_source(db,SCOPE)['id']==fresh['id']
    query.assert_not_awaited()


def test_restored_opinion_remains_visible_without_announcing_the_old_change(tmp_path):
    from test_qq_opinion_shares import NEW_STANCE, SCOPE, revised

    private,store,query,config,uid,_,_=revised(tmp_path)
    with closing(store.connect()) as db:
        assert private.peer_proactive.opinion_source(db,SCOPE,config)['id']==uid
    config_path=tmp_path/'config.json'
    config_path.write_text(json.dumps(config),encoding='utf-8')
    backup=QQBackupCenter(private,config_path,cards=tmp_path/'characters',shared_memory=tmp_path/'shared.sqlite3')
    saved=backup.create('a0'*16)
    remove_rows(private,'qq_reflection_notes','qq_reflection_inputs','qq_reading_runs')

    assert backup.restore(backup.preview(saved['id'],['memory'])['plan_token'])['state']=='completed'
    reflection=private.reading.reflection
    assert reflection.view(ROLE,config)['entries'][0]['stance']==NEW_STANCE
    with closing(store.connect()) as db:
        assert private.peer_proactive.opinion_source(db,SCOPE,config) is None
        older,=reflection.public_changes(db,ROLE,config,now=private.clock(),recent_only=False)
        assert older['after']==NEW_STANCE
    query.assert_not_awaited()


def test_restoring_reading_and_video_does_not_requeue_them_for_reflection(tmp_path):
    from test_qq_reflection import setup as reflection_fixture, seed as seed_reading, NOTE

    private,store,query,_,config,clock,reflection=reflection_fixture(tmp_path)
    private.reading.videos.configure(ROLE,0,mode='auto',frames=6,max_seconds=600,automatic=True)
    old_read=seed_reading(private,clock)
    old_video='b'*32
    url='https://www.bilibili.com/video/BVsynthetic'
    with closing(store.connect()) as db,db:
        db.execute('''INSERT INTO qq_video_memories(id,character_id,scope,source_key,url,title,watched_at,duration,
          sampled_times,summary,impression,topics,highlights,revision) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
          (old_video,ROLE,'public',url,url,'旧视频',clock[0],60,'[1,10]',NOTE,'喜欢这个设计。','[]','[]',1))
        assert reflection.source(db,ROLE,old_read,config) and reflection.source(db,ROLE,'v:'+old_video,config)
    config_path=tmp_path/'config.json'
    config_path.write_text(json.dumps(config),encoding='utf-8')
    backup=QQBackupCenter(private,config_path,cards=tmp_path/'characters',shared_memory=tmp_path/'shared.sqlite3')
    saved=backup.create('a1'*16)
    remove_rows(private,'qq_reading_runs','qq_video_memories')

    assert backup.restore(backup.preview(saved['id'],['memory'])['plan_token'])['state']=='completed'
    assert reflection.claim(ROLE,config) is None
    with closing(store.connect()) as db:
        assert reflection.source(db,ROLE,old_read,config) and reflection.source(db,ROLE,'v:'+old_video,config)
    clock[0]+=60
    fresh=seed_reading(private,clock,url='https://example.org/fresh-reading')
    run=reflection.claim(ROLE,config)
    assert [row['id'] for row in run['sources']]==[fresh]
    query.assert_not_awaited()


def test_scoped_reflection_can_reuse_archived_evidence_from_same_conversation(tmp_path):
    from test_qq_reflection import answer, scoped_seed, tick

    backup,_,private,query,cfg,_=fixture(tmp_path)
    reflection=private.reading.reflection
    clock=[private.clock()]
    private.clock=lambda:clock[0]
    reflection.configure(ROLE,0,True,2,60)
    clock[0]+=10
    source=scoped_seed(private,clock,cfg)
    query.return_value=json.dumps(answer(source),ensure_ascii=False)
    assert tick(reflection,cfg)=={'state':'saved'}
    saved=backup.create('7'*32)
    remove_rows(private,'qq_reflection_notes','qq_reading_runs','qq_turns')
    memory_only=backup.preview(saved['id'],['memory'])
    notes=next(row for entry in memory_only['entries'] for row in entry.get('tables',[])
               if row['table']=='qq_reflection_notes')
    assert notes['new']==0 and notes['skipped']==1
    review=backup.preview(saved['id'],['history','memory'])
    assert backup.restore(review['plan_token'])['state']=='completed'
    scope=BOT+':private:'+PEER
    assert '可理解反馈' in reflection.reference(ROLE,'聊聊示例游戏',scope,cfg)
    assert not reflection.reference(ROLE,'聊聊示例游戏',BOT+':private:333333333',cfg)
    assert not backup.preview(saved['id'],['history','memory'])['has_changes']
    with closing(private.store.connect()) as db,db:
        assert reflection.source(db,ROLE,source,cfg) is None
        db.execute("UPDATE qq_reflection_notes SET id=?, stance='我有了新的看法' WHERE character_id=?",('9'*32,ROLE))
    assert not backup.preview(saved['id'],['history','memory'])['has_changes']
    assert '我有了新的看法' in reflection.reference(ROLE,'聊聊示例游戏',scope,cfg)


def test_memory_restore_preserves_flags_increments_editor_revision_and_honors_limits(tmp_path):
    backup,_,_,_,_,notes=fixture(tmp_path);saved=backup.create('e'*32)
    with closing(notes._connect(write=True)) as db, db:
        db.execute('DELETE FROM memory_notes WHERE character_id=?', (ROLE,))
    current=notes.snapshot(ROLE)
    plan=backup.preview(saved['id'],['memory']);backup.restore(plan['plan_token'])
    restored=notes.snapshot(ROLE);assert len(restored['entries'])==1 and not restored['enabled']
    assert restored['revision']>current['revision']
    with pytest.raises(MemoryConflict):notes.change(ROLE,current['revision'],'save',enabled=True,text='stale editor')
    # A fresh current note with the same text is retained without duplicating old IDs.
    with closing(sqlite3.connect(notes.path)) as db,db:db.execute("UPDATE memory_notes SET id='current-id'")
    plan=backup.preview(saved['id'],['memory']);assert not plan['has_changes']


def test_missing_memory_file_is_created_disabled_and_preview_writes_nothing(tmp_path):
    backup,_,_,_,_,notes=fixture(tmp_path);saved=backup.create('f'*32);notes.path.unlink()
    plan=backup.preview(saved['id'],['memory']);assert not notes.path.exists() and plan['has_changes']
    result=backup.restore(plan['plan_token']);assert result['state']=='completed'
    assert not notes.snapshot(ROLE)['enabled'] and notes.snapshot(ROLE)['revision']==1


def test_preferences_preview_only_safe_fields_and_preserves_permissions_credentials(tmp_path):
    backup,_,_,_,cfg,_=fixture(tmp_path);saved=backup.create('1'*32)
    current=read_config(backup.config_path);current.update(quote_replies=True,group_observation_budget_enabled=False)
    backup.config_path.write_text(json.dumps(current),encoding='utf-8')
    plan=backup.preview(saved['id'],['preferences']);assert plan['has_changes']
    assert all(c['field'] in PREFERENCES for r in plan['entries'] for c in r.get('changes',[]))
    assert backup.restore(plan['plan_token'])['state']=='completed'
    after=read_config(backup.config_path)
    for key,value in current.items():
        if key not in PREFERENCES:assert after[key]==value
    assert not after['quote_replies'] and not after['group_observation_budget_enabled']


@pytest.mark.parametrize('change',['config','notes','cards'])
def test_changed_target_invalidates_preview_before_any_restore(tmp_path,change):
    backup,_,_,_,_,notes=fixture(tmp_path);saved=backup.create('2'*32)
    plan=backup.preview(saved['id'],['cards','memory','history'])
    if change=='config':backup.config_path.write_text(backup.config_path.read_text()+'\n')
    if change=='notes':notes.change(ROLE,1,'save',enabled=True,text='new note')
    if change=='cards':(backup.cards/'backup-role.toml').write_text('new current')
    with pytest.raises(HTTPException) as conflict:backup.restore(plan['plan_token'])
    assert conflict.value.status_code==409 and len(backup.listing()['entries'])==1


def test_hash_tamper_path_and_expired_plan_are_rejected(tmp_path):
    backup,_,_,_,_,_=fixture(tmp_path);saved=backup.create('3'*32)
    plan=backup.preview(saved['id'],['cards']);backup.plans[plan['plan_token']]['expires_at']=0
    with pytest.raises(HTTPException):backup.restore(plan['plan_token'])
    manifest,folder=backup.load(saved['id']);(folder/manifest['resources'][0]['file']).write_bytes(b'corrupt')
    with pytest.raises(ValueError):backup.preview(saved['id'],['cards'])
    with pytest.raises(ValueError):backup.preview('../config.json',['cards'])


def test_batches_restore_with_parent_and_never_overwrite_current_unique_intake(tmp_path):
    backup,g,p,_,_,_=fixture(tmp_path)
    config={**read_config(backup.config_path),'merge_window_seconds':2}
    values=[{**message(str(mid)),'reply_to':''} for mid in (100,101)]
    turn,_=p.store.claim_messages(values,ROLE);p.store.generated(turn['id'],'old','old batch')
    saved=backup.create('4'*32);remove_rows(p,'qq_batch_messages','qq_turns')
    plan=backup.preview(saved['id'],['history']);backup.restore(plan['plan_token'])
    assert len(p.store.batch_messages(turn['id']))==2
    plan=backup.preview(saved['id'],['history']);assert not plan['has_changes']


def test_restore_repairs_partial_archived_group_batch_and_preserves_live_intake(tmp_path):
    from server.qq_groups import incoming_group
    from test_qq_interaction import sent
    from test_qq_topic_archives import add, answer_group_schema

    backup, group, private, query, cfg, _ = fixture(tmp_path)
    scope = ('group',BOT,GROUP,ROLE)
    coauthor = '345678901'
    parts = [event('100',text='用长剑试一下'),event('101',user_id=coauthor,text='我用盾守住')]
    answer_group_schema(query)
    result = asyncio.run(group.reply({'messages':parts},cfg))
    sent(group.store,result)
    turn_id = result['id']
    archive = add(private,group.store.turn(turn_id),scope,group=group)
    saved = backup.create('98'*16)
    remove_rows(private,'qq_topic_archives','qq_topic_archive_state','qq_group_batch_messages','qq_group_turns')
    plan = backup.preview(saved['id'],['history'])
    assert backup.restore(plan['plan_token'])['state']=='completed'
    with closing(private.store.connect()) as db,db:
        db.execute("DELETE FROM qq_group_batch_messages WHERE turn_id=? AND message_id='101'",(turn_id,))
    query.reset_mock()

    plan = backup.preview(saved['id'],['history','memory'])
    assert backup.restore(plan['plan_token'])['state']=='completed'
    recovered, = private.topic_archives.view(scope,group=group)['entries']
    assert recovered['id']==archive['id'] and recovered['usable']
    assert [speaker['user_id'] for speaker in recovered['sources'][0]['speakers']]==[PEER,coauthor]
    query.assert_not_awaited()

    with closing(private.store.connect()) as db,db:
        db.execute("DELETE FROM qq_group_batch_messages WHERE turn_id=? AND message_id='101'",(turn_id,))
    live_message = incoming_group(event('101',user_id=coauthor,text='一条新的本地对话'),cfg,private.clock())
    current,_ = group.store.claim(live_message,ROLE,private.clock())
    result = backup.preview(saved['id'],['history'])
    assert not result['has_changes']
    assert not private.topic_archives.view(scope,group=group)['entries'][0]['usable']
    assert [part['message_id'] for part in group.store.batch_messages(turn_id)]==['100']
    assert group.store.turn(current['id'])['text']=='一条新的本地对话'


def test_component_failure_reports_partial_and_retains_before_backup(tmp_path,monkeypatch):
    backup,_,_,_,_,notes=fixture(tmp_path);saved=backup.create('5'*32)
    (backup.cards/'backup-role.toml').unlink();notes.path.unlink()
    plan=backup.preview(saved['id'],['cards','memory']);original=backup.analyze
    def fail(manifest,directory,categories,*,apply=False,resources=None):
        if apply and resources[0]['key'].startswith('memory:'):raise OSError('synthetic disk failure')
        return original(manifest,directory,categories,apply=apply,resources=resources)
    monkeypatch.setattr(backup,'analyze',fail)
    result=backup.restore(plan['plan_token']);assert result['state']=='partial' and result['before_backup']
    assert (backup.cards/'backup-role.toml').exists() and not notes.path.exists()
    assert len(backup.listing()['entries'])==2


def test_snapshot_limit_fails_without_removing_existing_backup(tmp_path,monkeypatch):
    backup,_,_,_,_,_=fixture(tmp_path);saved=backup.create('6'*32)
    monkeypatch.setattr('server.qq_backup_center.MAX_BACKUPS',1)
    with pytest.raises(ValueError):backup.create('7'*32)
    assert backup.listing()['entries'][0]['id']==saved['id']


def test_admin_api_rejects_message_token_paths_and_busy_restore(tmp_path,monkeypatch):
    app,_,query,_,cfg,file,memory=console_fixture(tmp_path)
    monkeypatch.setattr('core.character_profiles.user_character_directory',lambda:tmp_path/'cards')
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',2)),base_url='http://127.0.0.1') as client:
            admin={'Authorization':'Bearer '+cfg['console_token']};gateway={'Authorization':'Bearer '+cfg['token']}
            assert (await client.get('/qq/backups',headers=gateway)).status_code==401
            assert (await client.get('/qq/backups?path=../config.json',headers=admin)).status_code==400
            assert (await client.get('/qq/backups',headers=admin)).json()['entries']==[]
            made=await client.post('/qq/backups',headers=admin,json={'operation':'create','request_key':'8'*32});assert made.status_code==200
            invalid={'operation':'rehearse','id':made.json()['id'],'scope':None,'mode':'empty'}
            assert (await client.post('/qq/backups',headers=admin,json=invalid)).status_code==400
            view=await client.post('/qq/backups',headers=admin,json={'operation':'preview','id':made.json()['id'],'categories':['history']});assert not view.json()['has_changes']
            assert (await client.post('/qq/backups',headers=admin,json={'operation':'restore','plan_token':view.json()['plan_token'],'path':'evil'})).status_code==400
            assert (await client.get('/qq/backups',headers={**admin,'Origin':'http://evil.invalid'})).status_code==403
    asyncio.run(run());query.assert_not_awaited()


def test_full_personal_memory_skips_excess_without_increasing_existing_limit(tmp_path):
    backup,_,_,_,_,notes=fixture(tmp_path);saved=backup.create('9'*32)
    with closing(notes._connect(write=True)) as db, db:
        db.execute('DELETE FROM memory_notes WHERE character_id=?', (ROLE,))
    for index in range(20):notes.change(ROLE,notes.snapshot(ROLE)['revision'],'save',enabled=True,text='current '+str(index))
    plan=backup.preview(saved['id'],['memory']);assert not plan['has_changes']
    entry=next(row for row in plan['entries'] if row['key']=='memory:shared')
    assert entry['skipped']==1 and len(notes.snapshot(ROLE)['entries'])==20


def test_protected_controls_and_authorization_are_not_replaced_from_old_snapshot(tmp_path):
    backup,g,p,query,cfg,_=fixture(tmp_path);seed(p,g);saved=backup.create('a1'*16)
    current=read_config(backup.config_path);current['allowed_users']=['555555555'];current['enabled']=False
    backup.config_path.write_text(json.dumps(current));before=backup.config_path.read_bytes()
    with closing(p.store.connect()) as db,db:
        db.execute('INSERT INTO qq_peer_controls VALUES (?,?,1,1)',(BOT,PEER))
        db.execute('INSERT INTO qq_bindings VALUES (?,?,?,1)',(BOT,PEER,'kurisu'))
        db.execute('DELETE FROM qq_turns')
    plan=backup.preview(saved['id'],['history','memory']);backup.restore(plan['plan_token'])
    assert backup.config_path.read_bytes()==before
    with closing(p.store.connect()) as db:
        assert db.execute('SELECT paused FROM qq_peer_controls').fetchone()[0]==1
        assert db.execute('SELECT character_id FROM qq_bindings').fetchone()[0]=='kurisu'
    query.assert_not_awaited()


def test_one_database_rolls_back_all_its_rows_on_insert_failure(tmp_path):
    backup,g,p,_,_,_=fixture(tmp_path);seed(p,g);saved=backup.create('a2'*16)
    remove_rows(p,'qq_turns','qq_group_turns')
    with closing(p.store.connect()) as db,db:
        db.execute("CREATE TRIGGER synthetic_failure BEFORE INSERT ON qq_group_turns BEGIN SELECT RAISE(ABORT,'fake'); END")
    plan=backup.preview(saved['id'],['history']);result=backup.restore(plan['plan_token'])
    assert result['state']=='partial' and result['before_backup']
    with closing(p.store.connect()) as db:assert db.execute('SELECT count(*) FROM qq_turns').fetchone()[0]==0


def test_no_restore_occurs_if_required_before_snapshot_fails(tmp_path,monkeypatch):
    backup,_,_,_,_,_=fixture(tmp_path);saved=backup.create('a3'*16);target=backup.cards/'backup-role.toml';target.unlink()
    plan=backup.preview(saved['id'],['cards'])
    def refuse(*args,**kwargs):raise ValueError('no disk space')
    monkeypatch.setattr(backup,'create',refuse)
    with pytest.raises(ValueError):backup.restore(plan['plan_token'])
    assert not target.exists()


def test_new_normal_group_messages_still_reach_discovery_while_archived_ones_do_not(tmp_path):
    backup,g,p,query,_,_=fixture(tmp_path);seed(p,g);saved=backup.create('a4'*16);remove_rows(p,'qq_group_turns')
    backup.restore(backup.preview(saved['id'],['history'])['plan_token'])
    fresh,_=g.store.claim({**event('102'),'reply_to':''},ROLE,p.clock());g.store.observe(fresh['id'])
    with closing(g.store.connect()) as db:rows=recent_messages(db,(BOT,GROUP,ROLE))
    assert [row['message_id'] for row in rows]==['102'];query.assert_not_awaited()


def test_group_notes_restore_origins_and_editor_version_without_enabling_or_exceeding_member_limit(tmp_path):
    backup,g,p,_,_,_=fixture(tmp_path);scope=(BOT,GROUP,ROLE)
    old=g.memory.change(*scope,0,'put',id='',user_id=PEER,text='合成群记忆')
    ident=old['notes'][0]['id']
    with closing(p.store.connect()) as db,db:db.execute('INSERT INTO qq_group_memory_origins VALUES (?,?)',(ident,'[]'))
    saved=backup.create('a5'*16);removed=g.memory.change(*scope,old['revision'],'remove',id=ident)
    backup.restore(backup.preview(saved['id'],['memory'])['plan_token'])
    restored=g.memory.view(*scope)
    assert restored['revision']>removed['revision'] and not restored['enabled'] and len(restored['notes'])==1
    with closing(p.store.connect()) as db:assert db.execute('SELECT count(*) FROM qq_group_memory_origins WHERE memory_id=?',(ident,)).fetchone()[0]==1
    g.memory.change(*scope,restored['revision'],'remove',id=ident)
    for index in range(10):
        current=g.memory.view(*scope)
        g.memory.change(*scope,current['revision'],'put',id='',user_id=PEER,text='current member '+str(index))
    plan=backup.preview(saved['id'],['memory']);assert not plan['has_changes']
    assert next(row for row in plan['entries'] if row['key']=='history')['skipped']>=1


def test_busy_reply_refuses_snapshot_and_paused_channel_still_allows_backup(tmp_path,monkeypatch):
    app,_,query,_,cfg,file,_=console_fixture(tmp_path)
    monkeypatch.setattr('core.character_profiles.user_character_directory',lambda:tmp_path/'cards')
    async def run():
        started=asyncio.Event();release=asyncio.Event()
        async def answer(*args,**kwargs):
            started.set();await release.wait();return json.dumps({'action':None,'say':'はい。','translation':'好的。'})
        query.side_effect=answer
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',2)),base_url='http://127.0.0.1') as client:
            admin={'Authorization':'Bearer '+cfg['console_token']};gateway={'Authorization':'Bearer '+cfg['token']}
            task=asyncio.create_task(client.post('/qq/reply',headers=gateway,json=message('123')))
            await started.wait()
            try:assert (await client.post('/qq/backups',headers=admin,json={'operation':'create','request_key':'f1'*16})).status_code==409
            finally:release.set()
            assert (await task).status_code==200
            cfg['enabled']=False;file.write_text(json.dumps(cfg))
            assert (await client.post('/qq/backups',headers=admin,json={'operation':'create','request_key':'f2'*16})).status_code==200
    asyncio.run(run())


def test_even_rehashed_backup_changes_require_a_new_review(tmp_path):
    from server.qq_backup_center import digest
    backup,_,_,_,_,_=fixture(tmp_path);saved=backup.create('a6'*16)
    target=backup.cards/'backup-role.toml';target.unlink()
    plan=backup.preview(saved['id'],['cards']);manifest,folder=backup.load(saved['id'])
    entry=next(row for row in manifest['resources'] if row['key']=='card:backup-role')
    path=folder/entry['file'];data=path.read_bytes()+b'\n# changed after review\n';path.write_bytes(data)
    entry.update(sha256=digest(data),size=len(data));(folder/'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(HTTPException) as conflict:backup.restore(plan['plan_token'])
    assert conflict.value.status_code==409 and not target.exists() and len(backup.listing()['entries'])==1


def test_card_disk_failure_never_leaves_half_written_card(tmp_path,monkeypatch):
    backup,_,_,_,_,_=fixture(tmp_path);saved=backup.create('b1'*16);target=backup.cards/'backup-role.toml';target.unlink()
    plan=backup.preview(saved['id'],['cards'])
    def refuse(*args):raise OSError('synthetic disk full')
    monkeypatch.setattr('server.qq_backup_center.os.fsync',refuse)
    result=backup.restore(plan['plan_token'])
    assert result['state']=='partial' and result['failed_key']=='card:backup-role'
    assert not target.exists() and not list(backup.cards.glob('qq-recover-*'))


def test_receipt_failure_reports_completed_data_instead_of_hiding_the_restore(tmp_path,monkeypatch):
    backup,_,_,_,_,_=fixture(tmp_path);saved=backup.create('b2'*16);target=backup.cards/'backup-role.toml';target.unlink()
    plan=backup.preview(saved['id'],['cards']);original=Path.write_text
    def refuse(path,*args,**kwargs):
        if path.name.startswith('result_'):raise OSError('synthetic receipt failure')
        return original(path,*args,**kwargs)
    monkeypatch.setattr(Path,'write_text',refuse)
    result=backup.restore(plan['plan_token'])
    assert result['state']=='completed' and result['warning'] and target.exists()
    assert '合成角色资料' in target.read_text(encoding='utf-8') and not list(backup.cards.glob('qq-recover-*'))
