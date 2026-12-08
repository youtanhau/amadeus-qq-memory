"""Read-only chronology of confirmed private QQ experiences and decisions."""

from contextlib import closing
from datetime import date, datetime
import re

from fastapi import HTTPException

from server.qq_delivery_receipts import quoted_bubble
from server.qq_episode_followups import BEIJING, REPLY_EXCERPT, reply_excerpt, resolved_choices
from server.qq_episode_learning import settings_in
from server.qq_shared_projects import enabled, project_contents, project_heads


PAGE_SIZE = 30
TIMELINE = 'conversation_timeline'
DATE_RANGE = r'[0-9]{4}-[0-9]{2}-[0-9]{2}\.\.[0-9]{4}-[0-9]{2}-[0-9]{2}'
CONTRACT = '''
[Optional shared history]
When the person explicitly asks for a broad recap of what you have done together, or how
your shared experiences unfolded, you may use web_request with kind conversation_timeline.
Use value recent for a general recap or YYYY-MM-DD..YYYY-MM-DD for a period they specify.
Resolve relative dates using the supplied Beijing date. The range includes both days.
This reads confirmed saved moments from this private conversation.
For a recap specifically about one shared project, include its project_id from the
supplied shared-project reference. Keep value set to the requested period or recent.
For one identifiable older topic, use regular conversation recall or the supplied context.
Normal chat, public research, and a vague reference with no request for a recap do not need this.
'''
OWN_WORK_CONTRACT = '''
If the person asks what you yourself worked on, discovered or changed your mind
about in an earlier period, set perspective to own and use that date range or
recent. This recalls your own recorded project steps in this private conversation.
'''
EVIDENCE_CONTRACT = '''
[Recent shared experiences]
The supplied moments are dated records from this private conversation. Use two or three relevant
ones to answer the question naturally. Earlier suggestions and the person's eventual decision
are different pieces of the story. An undone change is history. The selection is a recent portion
of confirmed experiences. Do not infer an emotion, a cause or a relationship milestone that the
actual words do not support. If the recap is about a single project, follow the recorded
changes and their reasons. Use events within the requested dates. If the supplied range
has no confirmed moments, acknowledge the gap without filling in the missing days.
No source numbers, search report or further call.
'''
OWN_WORK_EVIDENCE = '''
Use only recorded project steps within the dates requested. An idea or a new
direction is still an intention. A quoted finding is something you read, a
written conclusion is something you worked out, and shared_words were already
said here. If the record only has the later conclusion and its basis, explain
what you learned from that passage and why it mattered to your judgment.
A reading attempt shows what happened that day; it can say you found
no suitable material or couldn't finish. Connect relevant steps in your own voice. If no steps are available,
say what you can recall without inventing work, reporting a tool, or making a plan.
'''
TURNING_POINTS = {'start': '一起开工', 'decide': '定下决定', 'rename': '改了名字', 'plan': '约好下一步',
                  'pause': '先放一放', 'resume': '接着做', 'finish': '做完了', 'undo': '撤回改动'}
PROJECT_EVENTS = {**TURNING_POINTS, 'add': '加了条目', 'cite': '加了资料', 'replace': '改了条目',
                  'remove': '划掉条目', 'clear_plan': '结束这一步'}


def chat_reference(now, *, own_work=False):
    current = 'Current Beijing date: ' + datetime.fromtimestamp(now, BEIJING).date().isoformat() + '\n'
    return CONTRACT + (OWN_WORK_CONTRACT if own_work else '') + current


def date_window(value):
    if not isinstance(value, str) or not re.fullmatch(DATE_RANGE, value):
        raise ValueError('日期范围格式无效')
    try:
        first, last = map(date.fromisoformat, value.split('..'))
    except ValueError:
        raise ValueError('日期范围包含无效日期') from None
    if first > last:
        raise ValueError('开始日期应早于或等于结束日期')
    return first, last


def moment_view(private, scope, before=None, window=None, project_id=None):
    """Build one page from the owner ledgers without writing or calling a model."""
    with closing(private.store.connect()) as db:
        db.execute('BEGIN')
        settings = settings_in(db, scope)
        result = {'enabled': bool(settings['enabled'] and settings['capture']), 'character_id': scope[3],
                  'items': [], 'next_before': None}
        if not result['enabled']:
            return result
        project = None
        if project_id is not None:
            if enabled(settings):
                project = next((row for row in project_heads(db, scope) if row['project_id'] == project_id), None)
            if project is None:
                raise HTTPException(404, '该共同项目在当前会话中不可查看')
            result['project_title'] = project['title']
        moments = confirmed_moments(db, scope, include_projects=enabled(settings), project=project)
    if window:
        first, last = window
        moments = {uid: item for uid, item in moments.items()
                   if first <= datetime.fromtimestamp(item['at'], BEIJING).date() <= last}
    if before is not None and before not in moments:
        raise HTTPException(404, '共同经历已变化，请从最新记录查看')
    ordered = sorted(moments.values(), key=lambda item: (item['at'], item['id']), reverse=True)
    if before is not None:
        cursor = (moments[before]['at'], before)
        ordered = [item for item in ordered if (item['at'], item['id']) < cursor]
    page = ordered[:PAGE_SIZE]
    return {**result, 'items': page, 'next_before': page[-1]['id'] if len(ordered) > len(page) else None}


def confirmed_moments(db, scope, *, include_projects=True, project=None):
    tables = {item[0] for item in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {'qq_turns', 'qq_batch_messages', 'qq_episode_exclusions'} <= tables:
        return {}
    moments = {}
    if project is None and 'qq_episode_summaries' in tables:
        for note in db.execute('''SELECT summary.turn_id,summary.summary,summary.source_quote,summary.origin,turn.reply_to,
                turn.rowid AS cursor,
                coalesce(part.timestamp,turn.created_at) AS spoken_at,substr(turn.reply,1,?) AS reply,turn.sent_message_parts
            FROM qq_episode_summaries summary JOIN qq_turns turn ON turn.id=summary.turn_id
                AND turn.bot_id=summary.bot_id AND turn.user_id=summary.target_id AND turn.character_id=summary.character_id
                AND turn.state='sent' AND turn.sent_message_id<>''
            LEFT JOIN qq_batch_messages part ON part.turn_id=turn.id AND part.message_id=summary.source_message_id
            WHERE summary.kind=? AND summary.bot_id=? AND summary.target_id=? AND summary.character_id=?
                AND summary.state='saved'
                AND NOT EXISTS (SELECT 1 FROM qq_episode_exclusions ex WHERE ex.kind=summary.kind
                    AND ex.bot_id=summary.bot_id AND ex.target_id=summary.target_id
                    AND ex.character_id=summary.character_id AND ex.turn_id=summary.turn_id)''', (REPLY_EXCERPT, *scope)):
            moments[note['turn_id']] = {'id': note['turn_id'], 'at': note['spoken_at'],
                'kind': 'clarification' if note['origin'] == 'clarification' else 'experience',
                'title': note['summary'], 'user_words': note['source_quote'],
                'character_words': reply_excerpt(note['reply'], note['sent_message_parts'])}
            if note['origin'] == 'clarification' and note['reply_to']:
                earlier = earlier_quoted_reply(db, scope, note['reply_to'], note['cursor'])
                if earlier:
                    moments[note['turn_id']]['earlier_reply'] = earlier
    if project is None and 'qq_episode_followups' in tables:
        for uid, decision in resolved_choices(db, scope, include_timestamp=True).items():
            moments[uid] = {'id': uid, 'at': decision['decided_at'],
                'kind': 'decision', 'title': decision['agreed'], 'user_words': decision['confirmed_words'],
                'earlier_words': decision['opening_words'], 'before': decision['topic_before'],
                'earlier_reply': '\n'.join(decision['earlier_delivered_replies'])}
    if include_projects and 'qq_shared_project_events' in tables:
        labels = PROJECT_EVENTS if project is not None else TURNING_POINTS
        for item in (project,) if project is not None else project_heads(db, scope):
            _, changes = project_contents(db, scope, item['project_id'], with_changes=True)
            title = item['title']
            previous = None
            for event in changes:
                if event['title'] is not None:
                    title = event['title']
                operation = event['operation']
                if operation == 'undo' and previous and previous['operation'] == 'rename':
                    title = previous['before']
                previous = event
                if operation not in labels:
                    continue
                uid = event['version']
                moments[uid] = {'id': uid, 'at': event['at'], 'kind': 'project',
                    'title': title + ' · ' + labels[operation], 'user_words': event['user_words'],
                    'character_words': event['your_reply'], 'before': event['before'],
                    'undone': event['undone'], 'project_id': item['project_id']}
                if project is not None and event['after'] is not None:
                    moments[uid]['after'] = event['after']
    return moments


def earlier_quoted_reply(db, scope, receipt, before):
    candidates = db.execute('''SELECT turn.reply,turn.sent_message_id,turn.extra_message_ids,turn.sent_message_parts
        FROM qq_turns turn WHERE turn.bot_id=? AND turn.user_id=? AND turn.character_id=? AND turn.state='sent' AND turn.rowid<?
        AND (turn.sent_message_id=? OR ? IN (SELECT value FROM json_each(turn.extra_message_ids)))
        AND NOT EXISTS (SELECT 1 FROM qq_episode_exclusions ex WHERE ex.kind='private'
            AND ex.bot_id=turn.bot_id AND ex.target_id=turn.user_id
            AND ex.character_id=turn.character_id AND ex.turn_id=turn.id) LIMIT 2''',
        (*scope[1:], before, receipt, receipt)).fetchall()
    if len(candidates) != 1:
        return None
    return quoted_bubble(candidates[0], receipt)['text'][:REPLY_EXCERPT]


def moments_for_chat(private, scope, period, project_id=None, *, own_work_config=None):
    try:
        window = None if period == 'recent' else date_window(period)
    except ValueError:
        return {'state': 'invalid', 'entries': []}
    if own_work_config is not None:
        entries = private.reading.reflection.projects.dated_work(scope, window, own_work_config)
        return {'state': 'ready' if entries else 'empty', 'entries': entries,
                'period_beijing': [day.isoformat() for day in window] if window else None}
    try:
        view = moment_view(private, scope, window=window, project_id=project_id)
    except HTTPException as error:
        if error.status_code != 404:
            raise
        return {'state': 'empty', 'entries': []}
    entries = []
    for moment in reversed(view['items'][:8]):
        entries.append({**{key: value for key, value in moment.items() if key not in ('id', 'at', 'project_id')},
                        'date': datetime.fromtimestamp(moment['at'], BEIJING).isoformat(timespec='minutes')})
    return {'state': 'ready' if entries else 'empty', 'entries': entries,
            **({'project_title': view['project_title']} if 'project_title' in view else {}),
            'period_beijing': [day.isoformat() for day in window] if window else None,
            'more_confirmed_moments': bool(view['next_before'] or len(view['items']) > len(entries))}
