"""Additive recovery of confirmed, source-bound QQ conversation memory."""
from hashlib import sha256
from itertools import groupby
import json
import re
import time


INTERACTION_TABLES = ('qq_interaction_members', 'qq_interaction_preferences')
IMAGE_TABLES = ('qq_image_memory_settings', 'qq_image_memories')
EXCLUSION_TABLES = ('qq_episode_settings', 'qq_episode_exclusions')
ARCHIVE_TABLE = 'qq_topic_archives'
SUBSCRIPTION_TABLE = 'qq_reading_subscriptions'
INTEREST_TABLE = 'qq_interest_items'
SHARED_PROJECT_TABLE = 'qq_shared_project_events'
CHARACTER_PROJECT_TABLE = 'qq_character_projects'
PROJECT_DISCUSSION_TABLE = 'qq_character_project_discussions'
PEER_QUESTION_ARCHIVE = 'qq_peer_question_archive'
PEER_QUESTION_REPLIES = 'qq_peer_question_replies'
PEER_ORIGINS = 'qq_peer_memory_origins'
CONTINUITY = ('qq_episode_summaries', 'qq_episode_followups', 'qq_reflection_notes',
              *INTERACTION_TABLES, *IMAGE_TABLES, *EXCLUSION_TABLES, ARCHIVE_TABLE, SUBSCRIPTION_TABLE, INTEREST_TABLE,
              SHARED_PROJECT_TABLE, CHARACTER_PROJECT_TABLE, PROJECT_DISCUSSION_TABLE,
              PEER_QUESTION_ARCHIVE, PEER_QUESTION_REPLIES)
SCOPE_FIELDS = ('kind', 'bot_id', 'target_id', 'character_id')
INTERACTION_KEY = (*SCOPE_FIELDS, 'member_id')


def confirmed_turn(db, scope, turn_id):
    kind, bot, target, role = scope
    turns, peer = ('qq_turns', 'user_id') if kind == 'private' else ('qq_group_turns', 'group_id')
    turn = db.execute(f"""SELECT * FROM {turns} WHERE id=? AND bot_id=? AND {peer}=?
        AND character_id=? AND state='sent' AND sent_message_id<>'' AND turn_kind='chat'""",
        (turn_id, bot, target, role)).fetchone()
    if not turn or db.execute("""SELECT 1 FROM qq_episode_exclusions
        WHERE kind=? AND bot_id=? AND target_id=? AND character_id=? AND turn_id=?""",
        (*scope, turn_id)).fetchone():
        return None
    return turn


def note_excerpt_matches(db, scope, turn_id, quote, *, allow_missing=False):
    if not isinstance(turn_id, str) or not re.fullmatch(r'[a-f0-9]{32}', turn_id):
        return False
    if not isinstance(quote, str) or not 2 <= len(quote) <= 200:
        return False
    if allow_missing and not db.execute('SELECT 1 FROM qq_turns WHERE id=?', (turn_id,)).fetchone():
        return not db.execute('''SELECT 1 FROM qq_episode_exclusions WHERE kind=? AND bot_id=?
            AND target_id=? AND character_id=? AND turn_id=?''', (*scope, turn_id)).fetchone()
    turn = confirmed_turn(db, scope, turn_id)
    return bool(turn and quote in turn['text'])


def note_excerpt_fingerprint(scope, origin):
    values = [*scope, *(origin.get(field) for field in ('source_turn_id', 'source_quote', 'source_at', 'text'))]
    return sha256(json.dumps(values, ensure_ascii=False).encode('utf-8')).hexdigest()


def note_source_matches(db, scope, origin):
    # A recovered note may be backed up again on a machine without the original turn.
    portable = origin.get('confirmed_excerpt') == note_excerpt_fingerprint(scope, origin)
    return note_excerpt_matches(db, scope, origin.get('source_turn_id'), origin.get('source_quote'), allow_missing=portable)


def saved_turn(db, scope, turn_id, row, member):
    turn = confirmed_turn(db, scope, turn_id)
    if not turn:
        return False
    batches = 'qq_batch_messages' if scope[0] == 'private' else 'qq_group_batch_messages'
    if 'source_message_id' not in row:
        # Existing interaction preferences are only learned from single messages.
        source = None if db.execute(f"SELECT 1 FROM {batches} WHERE turn_id=? LIMIT 1", (turn_id,)).fetchone() else turn
    else:
        source = db.execute(f"SELECT * FROM {batches} WHERE turn_id=? AND message_id=?",
                            (turn_id, row['source_message_id'])).fetchone()
        if source is None and turn['message_id'] == row['source_message_id']:
            source = turn
    return bool(source and source['user_id'] == member and row['source_quote'] in source['text'])


def merge_rows(db, table, rows):
    if rows:
        fields = tuple(rows[0])
        db.executemany(f"INSERT INTO {table} ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})",
                       [tuple(row[field] for field in fields) for row in rows])


def merge_peer_note_origins(source, target, original_history, current_history, bot, peer):
    from llm.character_prompts import validate_character_id
    from server.qq_peer_memory_maintenance import note_sources, save_origin

    counts = {'table': PEER_ORIGINS, 'new': 0, 'kept': 0, 'skipped': 0}
    original_tables = {row[0] for row in original_history.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not source.execute("SELECT 1 FROM sqlite_master WHERE name='memory_notes'").fetchone():
        return counts

    def verified_excerpt(scope, origin):
        if not {'qq_turns', 'qq_episode_exclusions'} <= original_tables:
            return False
        if not note_source_matches(original_history, scope, origin):
            return False
        return current_history is None or note_excerpt_matches(current_history, scope, origin.get('source_turn_id'),
                                                                origin.get('source_quote'), allow_missing=True)

    for group in source.execute('SELECT DISTINCT character_id FROM memory_notes'):
        try:
            role = validate_character_id(group['character_id'])
        except ValueError:
            continue
        scope = ('private', bot, peer, role)
        notes = source.execute('SELECT * FROM memory_notes WHERE character_id=?', (role,)).fetchall()
        retained = target.execute('SELECT * FROM memory_notes WHERE character_id=?', (role,)).fetchall()
        retained_by_id = {note['id']:note for note in note_sources(target,role,retained)}
        for note in note_sources(source, role, notes):
            origins = note.get('sources') or ([note] if note.get('source_quote') else [])
            if not origins:
                continue
            existing = retained_by_id.get(note['id'])
            if not existing or (existing['text'],existing['updated_at']) != (note['text'],note['updated_at']):
                counts['skipped'] += 1
                continue
            if existing.get('sources') or existing.get('source_quote') or target.execute(
                    'SELECT 1 FROM qq_peer_memory_origins WHERE entry_id=? AND character_id=?',(note['id'],role)).fetchone():
                counts['kept'] += 1
                continue
            verified = []
            for origin in origins:
                if not isinstance(origin,dict) or not isinstance(origin.get('text'),str):
                    continue
                source_fields = ('source_at', 'source_quote', 'source_turn_id')
                record = {field:value for field,value in origin.items() if field not in (*source_fields, 'confirmed_excerpt')}
                if verified_excerpt(scope, origin):
                    record.update({field:origin[field] for field in source_fields if field in origin})
                    record['confirmed_excerpt'] = note_excerpt_fingerprint(scope, record)
                elif len(origins)==1 and origin['text']==note['text']:
                    continue
                verified.append(record)
            if verified:
                save_origin(target,role,note,verified)
                counts['new'] += 1
            else:
                counts['skipped'] += 1
    return counts


def summary_state(src, dst, rows):
    from server.qq_episode_learning import summary_source_matches

    note = rows[0]
    scope = tuple(note[key] for key in ('kind', 'bot_id', 'target_id', 'character_id'))
    uid = note['turn_id']
    if dst.execute('SELECT 1 FROM qq_episode_summaries WHERE kind=? AND turn_id=?',
                   (scope[0], uid)).fetchone():
        return 'kept'
    if note['state'] != 'saved':return 'skipped'
    for db in (src, dst):
        turn=confirmed_turn(db,scope,uid)
        if not turn or not summary_source_matches(db,scope,turn,note):return 'skipped'
    if note.get('clarifies_turn_id'):
        if scope[0]!='private':return 'skipped'
        from server.qq_reflection import applied_view_receipt

        parent_id=note['clarifies_turn_id']
        for db in (src,dst):
            parent=confirmed_turn(db,scope,parent_id)
            if not parent and any(row['name']=='applied_reflection' for row in db.execute('PRAGMA table_info(qq_turns)')):
                if applied_view_receipt(db,scope[1:],parent_id):
                    parent=db.execute('SELECT created_at FROM qq_turns WHERE id=?',(parent_id,)).fetchone()
            correction=confirmed_turn(db,scope,uid)
            if not parent or not correction or parent['created_at']>correction['created_at']:return 'skipped'
    return 'new'


def followup_state(src, dst, rows):
    root = rows[0]
    scope = ('private', root['bot_id'], root['user_id'], root['character_id'])
    if dst.execute('SELECT 1 FROM qq_episode_followups WHERE root_id=?', (root['root_id'],)).fetchone():
        return 'kept'

    def topic(db):
        return db.execute("""SELECT started_at,revision FROM qq_topics
            WHERE bot_id=? AND user_id=? AND character_id=?""", scope[1:]).fetchone()

    old, current = topic(src), topic(dst)
    # A clean destination uses its initial topic. A later explicit topic reset
    # takes priority over the snapshot and must not bring an old task back.
    if current and (not old or current['started_at'] != old['started_at']):
        return 'skipped'
    old_revision = old['revision'] if old else 0
    previous = ''
    for row in rows:
        expected = ('update', 'resolve', 'close') if previous else ('open',)
        if (row['previous_id'] != previous or row['operation'] not in expected
                or (not previous and row['turn_id'] != root['root_id'])
                or tuple(row[key] for key in ('bot_id', 'user_id', 'character_id')) != scope[1:]
                or row['topic_revision'] != old_revision
                or not all(saved_turn(db, scope, row['turn_id'], row, scope[2]) for db in (src, dst))):
            return 'skipped'
        previous = row['turn_id']
    for row in rows:
        row['topic_revision'] = current['revision'] if current else 0
    return 'new'


def reflection_state(dst, rows, dst_tables):
    head = rows[-1]
    role, scope, topic = (head[key] for key in ('character_id', 'scope', 'topic'))
    head_refs = json.loads(head['sources'])
    experience = bool(head_refs) and all(ref['id'].startswith('e:') for ref in head_refs)
    local = dst.execute('SELECT * FROM qq_reflection_notes WHERE id=? ORDER BY revision DESC LIMIT 1',
                        (head['id'],)).fetchone()
    if local:
        if not experience or local['blocked'] or local['revision'] >= head['revision']:
            return 'kept'
        shared = next((row for row in rows if row['revision'] == local['revision']), None)
        if not shared or any(shared.get(field) != local[field] for field in local.keys() if field != 'restored_at'):
            return 'kept'
        candidates = [row for row in rows if row['revision'] > local['revision']]
        if any(row['revision'] != revision for revision, row in enumerate(candidates, local['revision']+1)):
            return 'kept'
    else:
        current = dst.execute('SELECT DISTINCT topic FROM qq_reflection_notes WHERE character_id=? AND scope=?',
                              (role, scope)).fetchall()
        if any(row['topic'].casefold() == topic.casefold() for row in current):
            return 'kept'
        if len(current) >= 20:
            return 'skipped'
        candidates = rows
    retained = []
    for revision, row in enumerate(candidates, 1):
        if ((not experience and row['revision'] != revision)
                or (row['character_id'], row['scope'], row['topic']) != (role, scope, topic)):
            return 'skipped'
        refs = json.loads(row['sources'])
        if experience:
            if not refs or not all(ref['id'].startswith('e:') for ref in refs):
                return 'skipped'
            available = all(reflection_evidence(dst, dst_tables, role, scope, ref['id'], ref['digest']) for ref in refs)
            if not available:
                if row is head:
                    return 'skipped'
                continue  # A withdrawn exchange cannot be reintroduced with a newer, independently supported view.
        elif not all(reflection_source_available(dst, dst_tables, role, scope, ref['id']) for ref in refs):
            return 'skipped'
        if 'exploration' in row:
            if experience:
                from server.qq_reflection import packed, saved_experience_question, saved_question_plan

                question=saved_experience_question(row)
                if question and (plan:=saved_question_plan(row)):
                    question['reading_plan']=plan
                row['exploration'] = packed(question)
            else:
                row['exploration'] = 'null'
        row['restored_at'] = time.time()
        retained.append(row)
    rows[:] = retained
    return 'new'


def reflection_source_available(db, tables, role, scope, key):
    return stored_reflection_source(db, tables, role, scope, key) is not None


def stored_reflection_source(db, tables, role, scope, key):
    from server.qq_reflection import scoped_source_turn

    if not re.fullmatch(r'[rv]:[a-f0-9]{32}', key):
        return None
    video = key.startswith('v:')
    if video:
        table, condition = 'qq_video_memories', "COALESCE(NULLIF(scope,'public'),'')=?"
    else:
        table, condition = 'qq_reading_runs', "scope=? AND state='saved'"
    if table not in tables:
        return None
    row = db.execute(f'SELECT * FROM {table} WHERE id=? AND character_id=? AND {condition}',
                     (key[2:], role, scope)).fetchone()
    if not row or not scope:
        return row
    turn = scoped_source_turn(db, role, scope, row, video=video)
    return row if turn and turn['sent_message_id'] else None


def reflection_evidence(db, tables, role, scope, key, digest):
    from server.qq_reflection import experience_source_record, reflection_source_record

    if re.fullmatch(r'e:[a-f0-9]{32}', key):
        required = {'qq_turns', 'qq_batch_messages', 'qq_episode_summaries', 'qq_episode_exclusions',
                    'qq_episode_followups', 'qq_interaction_preferences', PEER_QUESTION_ARCHIVE,
                    PEER_QUESTION_REPLIES, 'qq_peer_proactive_runs'}
        source = experience_source_record(db, role, scope, key, archived=True) if required <= tables else None
    else:
        row = stored_reflection_source(db, tables, role, scope, key)
        source = reflection_source_record(key, scope, row) if row else None
    return source if source and source['digest'] == digest else None


def restore_reflection_controls(src, dst, notes, common_tables):
    head = notes[-1]
    role = head['character_id']
    if 'qq_reflection_chat_controls' in common_tables:
        controls = src.execute("""SELECT * FROM qq_reflection_chat_controls
            WHERE note_id=? AND character_id=? AND public_blocked=1""", (head['id'], role))
        dst.executemany('INSERT OR IGNORE INTO qq_reflection_chat_controls VALUES (?,?,?,?,?,?)', controls)
    if 'qq_reflection_inputs' in common_tables:
        evidence = {(ref['id'], ref['digest']) for row in notes for ref in json.loads(row['sources'])}
        for key, digest in evidence:
            source = src.execute("""SELECT run_id FROM qq_reflection_inputs
                WHERE character_id=? AND source_id=? AND digest=?""", (role, key, digest)).fetchone()
            if source:
                dst.execute('INSERT OR IGNORE INTO qq_reflection_inputs VALUES (?,?,?,?)',
                            (role, key, digest, source['run_id']))


def merge_interaction_preferences(src, dst):
    from server.qq_affect import member_key
    from server.qq_interaction import PRIVATE_SLOTS, SLOTS

    members_table, prefs_table = INTERACTION_TABLES
    member_stats, pref_stats = ({'table':table, 'new':0, 'kept':0, 'skipped':0}
                                for table in INTERACTION_TABLES)
    pref_stats['needs_history']=0
    where = ' AND '.join(field+'=?' for field in INTERACTION_KEY)
    members = src.execute(f'SELECT * FROM {members_table} LIMIT 50001').fetchall()
    preferences = src.execute(f'SELECT * FROM {prefs_table} LIMIT 50001').fetchall()
    if max(len(members),len(preferences))>50000:
        raise ValueError('单表超过50000条，无法在面板恢复')
    by_member = {}
    for row in preferences:
        by_member.setdefault(tuple(row[field] for field in INTERACTION_KEY), []).append(dict(row))

    for head in members:
        key = tuple(head[field] for field in INTERACTION_KEY)
        notes = by_member.pop(key, [])
        live = dst.execute(f'SELECT revision FROM {members_table} WHERE {where}', key).fetchone()
        if live:
            # A member revision also records removals. An empty slot can be an explicit choice.
            member_stats['kept']+=1
            existing = {row['slot'] for row in dst.execute(f'SELECT slot FROM {prefs_table} WHERE {where}', key)}
            for note in notes:
                pref_stats['kept' if note['slot'] in existing else 'skipped']+=1
            continue
        try:
            member_key(key[:4], key[4])
            slots = PRIVATE_SLOTS if key[0]=='private' else SLOTS
            valid = type(head['revision']) is int and head['revision']>0 and all(
                note['slot'] in slots and isinstance(note['text'],str) and 1<=len(note['text'].strip())<=160
                and not any(ord(char)<32 for char in note['text'])
                and isinstance(note['source_quote'],str) and 2<=len(note['source_quote'])<=200
                and type(note['revision']) is int and 0<note['revision']<=head['revision']
                and saved_turn(src,key[:4],note['source_turn_id'],note,key[4])
                for note in notes)
        except ValueError:
            valid=False
        if valid:
            unmatched=[note for note in notes if not saved_turn(dst,key[:4],note['source_turn_id'],note,key[4])]
            if unmatched:
                valid=False
                turns='qq_turns' if key[0]=='private' else 'qq_group_turns'
                if all(not dst.execute(f'SELECT 1 FROM {turns} WHERE id=?',(note['source_turn_id'],)).fetchone()
                       for note in unmatched):
                    pref_stats['needs_history']+=len(notes)
        if not valid:
            member_stats['skipped']+=1
            pref_stats['skipped']+=len(notes)
            continue

        revision = head['revision']+1
        merge_rows(dst,members_table,[{**dict(head),'revision':revision}])
        merge_rows(dst,prefs_table,[{**note,'revision':revision} for note in notes])
        member_stats['new']+=1
        pref_stats['new']+=len(notes)
    pref_stats['skipped']+=sum(len(notes) for notes in by_member.values())
    return member_stats,pref_stats


def image_source(db, scope, note):
    turn = confirmed_turn(db, scope, note['turn_id'])
    if turn and turn['image_key'] and (turn['user_id'], turn['message_id']) == (note['source_user'], note['message_id']):
        return turn['image_key']
    return None


def merge_image_memories(src, dst):
    from server.qq_affect import member_key
    from server.qq_episodes import scope_key
    from server.qq_image_memory import FIELDS, LIMIT, note_fields

    settings_table, notes_table = IMAGE_TABLES
    stats = {'table': notes_table, 'new': 0, 'kept': 0, 'skipped': 0, 'needs_history': 0}
    versions = {'table': settings_table, 'new': 0, 'kept': 0, 'skipped': 0}
    where = ' AND '.join(field+'=?' for field in SCOPE_FIELDS)
    snapshots = src.execute(f'SELECT * FROM {settings_table} LIMIT 50001').fetchall()
    archived = src.execute(f'SELECT * FROM {notes_table} LIMIT 50001').fetchall()
    if max(len(snapshots), len(archived)) > 50000:
        raise ValueError('单表超过50000条，无法在面板恢复')

    by_scope = {}
    for note in archived:
        by_scope.setdefault(tuple(note[field] for field in SCOPE_FIELDS), []).append(dict(note))
    for snapshot in snapshots:
        scope = tuple(snapshot[field] for field in SCOPE_FIELDS)
        notes = by_scope.pop(scope, [])
        # The scope revision also reflects deletions, even when every note was removed.
        if dst.execute(f'SELECT 1 FROM {settings_table} WHERE {where}', scope).fetchone():
            existing = {row['id'] for row in dst.execute(f'SELECT id FROM {notes_table} WHERE {where}', scope)}
            versions['kept'] += 1
            for note in notes:
                stats['kept' if note['id'] in existing else 'skipped'] += 1
            continue
        try:
            scope_key(*scope)
            revision = snapshot['revision']
            if type(revision) is not int or revision <= 0 or len(notes) > LIMIT:
                raise ValueError('无效的图片记忆版本')
            for note in notes:
                member_key(scope, note['source_user'])
                note_fields({key: note[key] for key in FIELDS} | {'tags': json.loads(note['tags'])})
                if not (isinstance(note['id'], str) and re.fullmatch(r'[a-f0-9]{32}', note['id'])
                        and isinstance(note['image_hash'], str) and re.fullmatch(r'[a-f0-9]{64}', note['image_hash'])
                        and note['image_index'] in (1, 2, 3) and note['enabled'] in (0, 1)
                        and type(note['revision']) is int and 0 < note['revision'] <= revision):
                    raise ValueError('无效的图片记忆来源')
        except (TypeError, ValueError):
            versions['skipped'] += 1
            stats['skipped'] += len(notes)
            continue

        recoverable = []
        unavailable = []
        for note in notes:
            original_key = image_source(src, scope, note)
            if original_key and original_key == image_source(dst, scope, note):
                recoverable.append(note)
            elif original_key:
                unavailable.append(note['turn_id'])
        if unavailable or (notes and not recoverable):
            # Permit a later restore that includes the original chat.
            turns = 'qq_turns' if scope[0]=='private' else 'qq_group_turns'
            if unavailable and all(not dst.execute(f'SELECT 1 FROM {turns} WHERE id=?',(uid,)).fetchone()
                                   for uid in unavailable):
                stats['needs_history'] += len(recoverable) + len(unavailable)
            versions['skipped'] += 1
            stats['skipped'] += len(notes)
            continue
        merge_rows(dst, settings_table, [{**dict(snapshot), 'capture': 0, 'recall': 0, 'revision': revision+1}])
        merge_rows(dst, notes_table, recoverable)
        versions['new'] += 1
        stats['new'] += len(recoverable)
        stats['skipped'] += len(notes) - len(recoverable)
    stats['skipped'] += sum(map(len, by_scope.values()))
    return versions, stats


def merge_episode_exclusions(src, dst):
    from server.qq_episodes import scope_key

    settings_table, table = EXCLUSION_TABLES
    stats = {'table': table, 'new': 0, 'kept': 0, 'skipped': 0}
    where = ' AND '.join(field+'=?' for field in SCOPE_FIELDS)
    order = ','.join(SCOPE_FIELDS)
    rows = src.execute(f'SELECT * FROM {table} ORDER BY {order} LIMIT 50001').fetchall()
    if len(rows) > 50000:
        raise ValueError('单表超过50000条，无法在面板恢复')
    for scope, records in groupby(rows, lambda row: tuple(row[field] for field in SCOPE_FIELDS)):
        exclusions = list(records)
        if dst.execute(f'SELECT 1 FROM {settings_table} WHERE {where}', scope).fetchone():
            live = {row['turn_id'] for row in dst.execute(f'SELECT turn_id FROM {table} WHERE {where}', scope)}
            for row in exclusions:
                stats['kept' if row['turn_id'] in live else 'skipped'] += 1
            continue
        try:
            scope_key(*scope)
        except ValueError:
            stats['skipped'] += len(exclusions)
            continue
        snapshot = src.execute(f'SELECT revision FROM {settings_table} WHERE {where}', scope).fetchone()
        if not snapshot or type(snapshot['revision']) is not int or snapshot['revision'] <= 0:
            stats['skipped'] += len(exclusions)
            continue
        turns, peer = ('qq_turns', 'user_id') if scope[0]=='private' else ('qq_group_turns', 'group_id')
        valid = [
            dict(row) for row in exclusions
            if src.execute(f'SELECT 1 FROM {turns} WHERE id=? AND bot_id=? AND {peer}=? AND character_id=?',
                           (row['turn_id'], *scope[1:])).fetchone()
        ]
        if valid:
            # An exclusion can be restored before its chat. Import the user's restriction only.
            dst.execute(f"""INSERT INTO {settings_table}
                ({order},enabled,revision,automatic,capture) VALUES (?,?,?,?,0,?,0,0)""",
                (*scope, snapshot['revision']+1))
            merge_rows(dst, table, valid)
        stats['new'] += len(valid)
        stats['skipped'] += len(exclusions) - len(valid)
    return stats


def merge_topic_archives(src, dst):
    from server.qq_episodes import scope_key
    from server.qq_topic_archives import (
        LIMIT, archive_dependencies, content, saved_archive_sources, validate_source_ids,
    )

    stats = {'table': ARCHIVE_TABLE, 'new': 0, 'kept': 0, 'skipped': 0, 'needs_history': 0}
    # Automatic summaries are saved after their parent archives, even if the clock moved.
    rows = src.execute(f'SELECT * FROM {ARCHIVE_TABLE} ORDER BY rowid LIMIT 50001').fetchall()
    if len(rows)>50000:
        raise ValueError('单表超过50000条，无法在面板恢复')
    where = ' AND '.join(field+'=?' for field in SCOPE_FIELDS)
    changed = set()
    for saved in rows:
        archive = {'origin':'manual', **dict(saved)}
        uid = archive['id']
        scope = tuple(archive[field] for field in SCOPE_FIELDS)
        existing = dst.execute(f'SELECT * FROM {ARCHIVE_TABLE} WHERE id=?',(uid,)).fetchone()
        if existing:
            stats['kept' if tuple(existing[field] for field in SCOPE_FIELDS)==scope else 'skipped']+=1
            continue
        try:
            scope_key(*scope)
            validate_source_ids([uid])
            content(archive['title'],archive['summary'])
            if (archive['origin'] not in ('manual','automatic') or type(archive['revision']) is not int
                or archive['revision']<1):
                raise ValueError('档案版本无效')
            parents = archive_dependencies(src,scope,archive)
            if parents is None:
                raise ValueError('早期档案来源不完整')
            ids = {turn_id for entry in (archive,*parents.values())
                   for turn_id in validate_source_ids(json.loads(entry['source_ids']))}
        except (TypeError, ValueError):
            stats['skipped']+=1
            continue
        original = saved_archive_sources(src,scope,ids)
        if original.keys()!=ids:
            stats['skipped']+=1
            continue
        restored = saved_archive_sources(dst,scope,ids)
        mismatches = [turn_id for turn_id in ids if restored.get(turn_id)!=original[turn_id]]
        if mismatches:
            turns = 'qq_turns' if scope[0]=='private' else 'qq_group_turns'
            if all(not dst.execute(f'SELECT 1 FROM {turns} WHERE id=?',(turn_id,)).fetchone()
                   for turn_id in mismatches):
                stats['needs_history']+=1
            stats['skipped']+=1
            continue
        archive['continuity_parents']=json.dumps(list(parents))
        current_parents = archive_dependencies(dst,scope,archive)
        if (current_parents is None or
            any(dict(parent)!=dict(current_parents[parent_id]) for parent_id,parent in parents.items()) or
            dst.execute(f'SELECT count(*) FROM {ARCHIVE_TABLE} WHERE {where}',scope).fetchone()[0]>=LIMIT):
            stats['skipped']+=1
            continue
        merge_rows(dst,ARCHIVE_TABLE,[archive])
        changed.add(scope)
        stats['new']+=1
    for scope in changed:
        dst.execute('''INSERT INTO qq_topic_archive_state
            (kind,bot_id,target_id,character_id,selected_id,archive_revision,topic_revision,revision)
            VALUES (?,?,?,?,'',0,0,1) ON CONFLICT(kind,bot_id,target_id,character_id)
            DO UPDATE SET revision=revision+1''',scope)
    return stats


def merge_reading_subscriptions(src, dst):
    from llm.character_prompts import validate_character_id
    from server.qq_reading import SUBSCRIPTION_LIMIT, subscription_options

    table=SUBSCRIPTION_TABLE
    stats={'table':table,'new':0,'kept':0,'skipped':0}
    rows=src.execute(f'SELECT * FROM {table} ORDER BY rowid LIMIT 50001').fetchall()
    if len(rows)>50000:
        raise ValueError('单表超过50000条，无法在面板恢复')

    def topic(row):
        return row['platform'],row['query'].strip().casefold(),row['feed_url']

    topics={}
    for record in rows:
        row={'read_pictures':0,'feed_url':'',**dict(record)}
        uid,role=row['id'],row['character_id']
        current=dst.execute(f'SELECT character_id FROM {table} WHERE id=?',(uid,)).fetchone()
        if current:
            stats['kept' if current['character_id']==role else 'skipped']+=1
            continue
        try:
            validate_character_id(role)
            if (not isinstance(uid,str) or not re.fullmatch(r'[a-f0-9]{32}',uid)
                or type(row['revision']) is not int or not 0<row['revision']<2**63-1
                or row['read_pictures'] not in (0,1)):
                raise ValueError('兴趣订阅资料无效')
            row['query'],row['feed_url']=subscription_options(row['platform'],row['query'],
                row['interval_minutes'],row['daily_limit'],row['feed_url'],bool(row['read_pictures']))
        except (ValueError,TypeError):
            stats['skipped']+=1
            continue
        if role not in topics:
            existing=dst.execute(f'SELECT platform,query,feed_url FROM {table} WHERE character_id=?',(role,)).fetchall()
            topics[role]=(set(map(topic,existing)),len(existing))
        known,count=topics[role]
        identity=topic(row)
        if identity in known:
            stats['kept']+=1
        elif count>=SUBSCRIPTION_LIMIT:
            stats['skipped']+=1
        else:
            row.update(enabled=0,next_at=0,revision=row['revision']+1)
            merge_rows(dst,table,[row])
            known.add(identity)
            topics[role]=(known,count+1)
            stats['new']+=1
    return stats


def merge_learned_interests(src,dst):
    from server.qq_interests import MAX_DEPTH, MAX_ITEMS, interest_id, linked_items, normal, original_seed

    stats={'table':INTEREST_TABLE,'new':0,'kept':0,'skipped':0}
    rows=src.execute(f'SELECT * FROM {INTEREST_TABLE} ORDER BY depth,rowid LIMIT 50001').fetchall()
    if len(rows)>50000:
        raise ValueError('单表超过50000条，无法在面板恢复')
    seeds={}
    for record in rows:
        row=dict(record)
        uid,role,root_id=row['id'],row['character_id'],row['root_id']
        saved_root=src.execute(f'SELECT query FROM {SUBSCRIPTION_TABLE} WHERE id=? AND character_id=?',
                               (root_id,role)).fetchone()
        seed=original_seed(src,row,saved_root['query'] if saved_root else '',seeds.get((role,row['parent_id']),''))
        seeds[role,uid]=seed
        existing=dst.execute(f'SELECT character_id FROM {INTEREST_TABLE} WHERE id=?',(uid,)).fetchone()
        if existing:
            stats['kept' if existing['character_id']==role else 'skipped']+=1
            continue
        topic,reason,quote=row['topic'],row['reason'],row['source_quote']
        if (not seed or not all(isinstance(value,str) for value in (role,topic,reason,quote)) or
            not (1<=len(topic)<=60 and 1<=len(reason)<=160 and 2<=len(quote)<=200 and topic in quote)
            or any(ord(char)<32 for char in topic+reason) or normal(topic)==normal(seed)
            or row['source_kind'] not in ('content','comment','tag')
            or row['state'] not in ('follow','curious','drop','paused') or row['blocked']!=int(row['state']=='paused')
            or type(row['depth']) is not int or not 1<=row['depth']<=MAX_DEPTH
            or type(row['revision']) is not int or not 0<row['revision']<2**63-1):
            stats['skipped']+=1
            continue
        if row['depth']>1:
            parents=[db.execute(f'''SELECT topic,root_id FROM {INTEREST_TABLE}
                WHERE id=? AND character_id=? AND depth=?''',(row['parent_id'],role,row['depth']-1)).fetchone()
                     for db in (src,dst)]
            if parents[0] is None or parents[0]!=parents[1]:
                stats['skipped']+=1
                continue
        elif row['parent_id']:
            stats['skipped']+=1
            continue
        def reading_ids(db):
            return {entry['id'] for entry in db.execute("""SELECT id FROM qq_reading_runs
                WHERE character_id=? AND subscription_id=? AND url=? AND state='saved' AND scope=''""",
                (role,root_id,row['source_url']))}
        current_root=dst.execute(f'SELECT query FROM {SUBSCRIPTION_TABLE} WHERE id=? AND character_id=?',
                                 (root_id,role)).fetchone()
        linked=current_root is not None and interest_id(role,current_root['query'],topic)==uid
        if not reading_ids(src)&reading_ids(dst) or (linked and len(linked_items(dst,role))>=MAX_ITEMS):
            stats['skipped']+=1
            continue
        merge_rows(dst,INTEREST_TABLE,[{**row,'seed_query':seed,'revision':row['revision']+1}])
        stats['new']+=1
    return stats


def merge_shared_projects(src, dst):
    from server.qq_episodes import scope_key
    from server.qq_shared_projects import project_heads, quote_in_bubbles

    table = SHARED_PROJECT_TABLE
    stats = {'table': table, 'new': 0, 'kept': 0, 'skipped': 0}
    scope_fields = ('bot_id', 'user_id', 'character_id')
    rows = src.execute(f"""SELECT * FROM {table} WHERE state='saved'
        ORDER BY bot_id,user_id,character_id,project_id,rowid LIMIT 50001""").fetchall()
    if len(rows) > 50000:
        raise ValueError('单表超过50000条，无法在面板恢复')
    for key, batch in groupby(rows, lambda row: (*[row[field] for field in scope_fields], row['project_id'])):
        bot, peer, role, project = key
        records = [dict(row) for row in batch]
        try:
            scope = scope_key('private', bot, peer, role)
        except ValueError:
            stats['skipped'] += len(records)
            continue
        current = [dict(row) for row in dst.execute(f"""SELECT * FROM {table}
            WHERE bot_id=? AND user_id=? AND character_id=? AND project_id=? AND state='saved' ORDER BY rowid""", key)]
        shared = min(len(records), len(current))
        if current[:shared] != records[:shared]:
            stats['skipped'] += len(records)
            continue
        stats['kept'] += shared
        addition = records[shared:]
        if not addition:
            continue
        undone = {row['previous_id'] for row in records if row['operation'] == 'undo'}
        name = next((row['title'] for row in reversed(records)
                     if row['turn_id'] not in undone and row['title'] is not None), None)
        if not isinstance(name, str) or any(item['project_id'] != project and item['title'].casefold() == name.casefold()
                                           for item in project_heads(dst, scope)):
            stats['skipped'] += len(addition)
            continue
        previous = ''
        missing = False
        for row in records:
            if (row['previous_id'] != previous or (not previous and (row['operation'] != 'start' or row['turn_id'] != project))
                    or (previous and row['operation'] == 'start')):
                missing = True
                break
            if row['operation'] == 'plan' and (not row['text'] or row['author'] != 'joint'
                    or (row['text'] not in row['source_quote'] and row['text'] not in row['reply_quote'])):
                missing = True
                break
            for database in (src, dst):
                turn = confirmed_turn(database, scope, row['turn_id'])
                if (not turn or not saved_turn(database, scope, row['turn_id'], row, peer)
                        or not quote_in_bubbles(turn, row['reply_quote'])):
                    missing = True
                    break
            if missing:
                break
            previous = row['turn_id']
        if missing:
            stats['skipped'] += len(addition)
        else:
            merge_rows(dst, table, addition)
            stats['new'] += len(addition)
    return stats


def private_project_source(db, tables, scope, scope_text, row, consumed):
    from server.qq_character_projects import delivered_excerpt, scheduled_evidence

    role = scope[3]
    source = row['source_id']
    if source.startswith('q:'):
        from server.qq_reflection import question_project_source

        if 'qq_reflection_notes' not in tables:
            return None
        evidence = question_project_source(db, role, scope_text, source,
            lambda _note, refs: all(reflection_evidence(db, tables, role, scope_text, ref['id'], ref['digest'])
                                    for ref in refs))
        if evidence and evidence['digest'] == row['source_digest'] and evidence['quote'] == row['evidence_quote']:
            return evidence
        return None
    if source.startswith('p:'):
        run_id = source[2:]
        if 'qq_reading_runs' not in tables or run_id not in consumed:
            return None
        saved = db.execute('''SELECT url,title,kind,knowledge AS quote FROM qq_reading_runs
            WHERE id=? AND character_id=? AND scope=? AND state='saved' AND knowledge<>'' ''',
            (run_id, role, scope_text)).fetchone()
        if (saved and row['evidence_quote'] in saved['quote']
                and scheduled_evidence(scope_text, saved)['digest'] == row['source_digest']):
            return dict(saved)
        return None
    if row['source_digest']:
        evidence = reflection_evidence(db, tables, role, scope_text, source, row['source_digest'])
        if evidence and row['evidence_quote'] in evidence['text']:
            return evidence
        return None
    if not re.fullmatch(r'[a-f0-9]{32}', source):
        return None
    turn = confirmed_turn(db, scope, source)
    if (not turn or (row['result_excerpt'] and not delivered_excerpt(row['result_excerpt'], turn['reply']))
            or (row['evidence_quote'] and row['evidence_quote'] not in turn['text'])):
        return None
    return {key: turn[key] for key in ('text', 'reply', 'sent_message_id', 'sent_message_parts')}


PROJECT_RECORD_DEFAULTS = {'next_read': 'null', 'read_run_id': '', 'result_excerpt': '',
                           'written_conclusion': '', 'evidence_quote': ''}


def archived_project_steps(db, tables, scope, scope_text, records):
    consumed = set()
    steps = []
    root = records[0]['root_revision']
    for version, row in enumerate(records, root):
        if row['revision'] != version or (row['decision'] == 'start') != (version == root):
            return []
        source = private_project_source(db, tables, scope, scope_text, row, consumed)
        steps.append((row, source, source is not None))
        if row['read_run_id']:
            consumed.add(row['read_run_id'])
    return steps


def withdrawn_project_step(row):
    from server.qq_character_projects import WITHDRAWN_PROJECT_FIELDS, WITHDRAWN_READING

    # Preserve revision order and which run led to the next reading, with no withdrawn prose.
    return {**row, **WITHDRAWN_PROJECT_FIELDS,
            'source_id': WITHDRAWN_READING + row['source_id'].removeprefix(WITHDRAWN_READING)}


def project_reading_withdrawn(db, row):
    from server.qq_character_projects import WITHDRAWN_READING

    return db.execute(f'''SELECT 1 FROM {CHARACTER_PROJECT_TABLE}
        WHERE character_id=? AND scope=? AND source_id IN (?,?) LIMIT 1''',
        (row['character_id'], row['scope'], f"{WITHDRAWN_READING}p:{row['id']}",
         f"{WITHDRAWN_READING}r:{row['id']}")).fetchone() is not None


def prune_unattached_project_readings(src, dst, added_ids):
    readings = [row['read_run_id'] for row in src.execute(f'''SELECT read_run_id
        FROM {CHARACTER_PROJECT_TABLE} WHERE read_run_id IN (SELECT value FROM json_each(?))''',
        (json.dumps(sorted(added_ids)),))]
    if not readings:
        return 0
    # A rejected project must not turn its newly copied reading into a general diary entry.
    return dst.execute(f'''DELETE FROM qq_reading_runs WHERE id IN (SELECT value FROM json_each(?))
        AND NOT EXISTS (SELECT 1 FROM {CHARACTER_PROJECT_TABLE} project
            WHERE project.read_run_id=qq_reading_runs.id AND project.character_id=qq_reading_runs.character_id
            AND project.scope=qq_reading_runs.scope)''', (json.dumps(readings),)).rowcount


def merge_character_projects(src, dst, src_tables, dst_tables):
    from server.qq_character_projects import recorded_project_share, supported_reading_conclusion
    from server.qq_episodes import scope_key

    table = CHARACTER_PROJECT_TABLE
    stats = {'table': table, 'new': 0, 'kept': 0, 'skipped': 0}
    columns = {row['name'] for row in dst.execute(f'PRAGMA table_info({table})')}
    selected = src.execute(f'SELECT * FROM {table} ORDER BY character_id,scope,root_revision,revision LIMIT 50001').fetchall()
    if len(selected) > 50000:
        raise ValueError('单表超过50000条，无法在面板恢复')
    for key, batch in groupby(selected, lambda row: (row['character_id'], row['scope'], row['root_revision'])):
        role, scope_text, root = key
        runtime = {'restored_at', 'idle_run_id', 'archived_share'}
        source_rows = list(batch)
        records = [{**PROJECT_RECORD_DEFAULTS, **{field: row[field] for field in row.keys()
                    if field in columns and field not in runtime}} for row in source_rows]
        try:
            bot, kind, peer = scope_text.split(':')
            if kind != 'private' or type(root) is not int or root < 1:
                raise ValueError('invalid private scope')
            scope = scope_key(kind, bot, peer, role)
        except ValueError:
            stats['skipped'] += len(records)
            continue
        steps = archived_project_steps(src, src_tables, scope, scope_text, records)
        if not steps or (any(not valid for _, _, valid in steps) and not supported_reading_conclusion(steps)):
            stats['skipped'] += len(records)
            continue
        records = [row if valid else withdrawn_project_step(row) for row, _, valid in steps]
        target_rows = dst.execute(f'''SELECT * FROM {table} WHERE character_id=? AND scope=? AND root_revision=?
            ORDER BY revision''', key).fetchall()
        current = [{field: row[field] for field in row.keys() if field not in runtime} for row in target_rows]
        shared = min(len(records), len(current))
        if current[:shared] != records[:shared]:
            stats['skipped'] += len(records)
            continue
        stats['kept'] += shared
        addition = records[shared:]
        saved_shares = {}
        if 'archived_share' in columns:
            for index, row in enumerate(source_rows):
                if not records[index]['written_conclusion']:
                    continue
                saved = recorded_project_share(src, role, scope_text, row,
                                               has_deliveries='qq_peer_proactive_runs' in src_tables)
                if not saved or saved['state'] != 'sent':
                    continue
                if index < shared and recorded_project_share(dst, role, scope_text, target_rows[index],
                            has_deliveries='qq_peer_proactive_runs' in dst_tables):
                    continue
                saved_shares[records[index]['revision']] = json.dumps(
                    {field: saved[field] for field in ('reply', 'receipt', 'sent_at')}, ensure_ascii=False)
        if not addition and not saved_shares:
            continue
        used_revisions = {row['revision'] for row in dst.execute(f'SELECT revision FROM {table} WHERE character_id=? AND scope=?',
                                                                  (role, scope_text))}
        if any(row['revision'] in used_revisions for row in addition):
            stats['skipped'] += len(addition)
            continue
        restored = archived_project_steps(dst, dst_tables, scope, scope_text, records)
        if not restored or [source for _, source, _ in steps] != [source for _, source, _ in restored]:
            stats['skipped'] += len(addition)
            continue
        merge_rows(dst, table, [{**row, 'restored_at': time.time()} for row in addition])
        for revision, saved_share in saved_shares.items():
            dst.execute(f'UPDATE {table} SET archived_share=? WHERE character_id=? AND scope=? AND revision=?',
                        (saved_share, role, scope_text, revision))
        added_revisions = {row['revision'] for row in addition}
        recovered = len(saved_shares.keys() - added_revisions)
        stats['kept'] -= recovered
        stats['new'] += recovered + len(addition)
    return stats


def merge_project_discussions(src, dst):
    from server.qq_character_projects import head, project_discussion
    from server.qq_episodes import scope_key

    table = PROJECT_DISCUSSION_TABLE
    stats = {'table': table, 'new': 0, 'kept': 0, 'skipped': 0}
    rows = src.execute(f'SELECT * FROM {table} LIMIT 50001').fetchall()
    if len(rows) > 50000:
        raise ValueError('单表超过50000条，无法在面板恢复')
    for row in rows:
        role, scope, root = (row[key] for key in ('character_id', 'scope', 'root_revision'))
        try:
            bot, kind, peer = scope.split(':')
            identity = scope_key(kind, bot, peer, role)
            if kind != 'private':
                raise ValueError('invalid private scope')
        except ValueError:
            stats['skipped'] += 1
            continue
        if dst.execute(f'SELECT 1 FROM {table} WHERE character_id=? AND scope=? AND root_revision=?',
                       (role, scope, root)).fetchone():
            stats['kept'] += 1
            continue
        original = head(src, role, scope, root=root)
        restored = head(dst, role, scope, root=root)
        project_fields = ('revision', 'goal', 'source_id', 'source_digest', 'result_excerpt', 'written_conclusion')
        source = confirmed_turn(src, identity, row['turn_id'])
        target = confirmed_turn(dst, identity, row['turn_id'])
        if (not original or not restored or row['operation'] not in ('disagree', 'settle')
                or any(original[key] != restored[key] for key in project_fields)
                or not project_discussion(src, role, scope, original) or not source or not target
                or any(source[key] != target[key] for key in ('text', 'reply', 'sent_message_id', 'sent_message_parts'))):
            stats['skipped'] += 1
            continue
        merge_rows(dst, table, [dict(row)])
        stats['new'] += 1
    return stats


def peer_answer_successors(src, dst, latest, current, matches_answer):
    if latest['turn_id'] == current['turn_id'] or not matches_answer(current):
        return []
    path = []
    seen = set()
    answer = latest
    while answer and answer['turn_id'] != current['turn_id']:
        turn_id = answer['turn_id']
        if (turn_id in seen or not matches_answer(answer)
                or dst.execute(f'SELECT 1 FROM {PEER_QUESTION_REPLIES} WHERE turn_id=?', (turn_id,)).fetchone()):
            return []
        seen.add(turn_id)
        path.append(dict(answer))
        answer = src.execute(f'''SELECT * FROM {PEER_QUESTION_REPLIES} WHERE turn_id=? AND run_id=?
            AND state='superseded' ''', (answer['previous_turn'], latest['run_id'])).fetchone()
    if not answer or any(answer[field] != current[field] for field in ('operation', 'quote', 'previous_turn')):
        return []
    return list(reversed(path))


def merge_peer_questions(src, dst):
    from server.qq_episodes import scope_key
    from server.qq_peer_questions import RESPONSE_OPERATIONS, SENT_QUESTIONS, available_question, reflection_link
    from server.qq_proactive import re_message

    questions = {'table': PEER_QUESTION_ARCHIVE, 'new': 0, 'kept': 0, 'skipped': 0}
    replies = {'table': PEER_QUESTION_REPLIES, 'new': 0, 'kept': 0, 'skipped': 0}
    rows = src.execute(f'WITH delivered AS ({SENT_QUESTIONS}) SELECT * FROM delivered LIMIT 50001').fetchall()
    if len(rows) > 50000:
        raise ValueError('单表超过50000条，无法在面板恢复')
    has_links = any(row['name']=='reflection_question' for row in src.execute(f'PRAGMA table_info({PEER_QUESTION_ARCHIVE})'))

    def matches_turn(identity, turn_id):
        original, target = (confirmed_turn(db, identity, turn_id) for db in (src, dst))
        fields = ('text', 'reply', 'sent_message_id', 'extra_message_ids', 'sent_message_parts')
        return original if original and target and all(original[key] == target[key] for key in fields) else None

    for row in rows:
        scope = tuple(row[key] for key in ('bot_id', 'user_id', 'character_id'))
        try:
            identity = scope_key('private', *scope)
        except ValueError:
            questions['skipped'] += 1
            continue
        if (not re.fullmatch(r'[a-f0-9]{32}', row['id']) or not re_message(row['receipt'])
                or not available_question(src, scope, row) or not matches_turn(identity, row['anchor_turn_id'])):
            questions['skipped'] += 1
            continue
        local = dst.execute(f'''WITH delivered AS ({SENT_QUESTIONS}) SELECT * FROM delivered
            WHERE id=? OR (bot_id=? AND user_id=? AND character_id=? AND receipt=?) LIMIT 2''',
            (row['id'], *scope, row['receipt'])).fetchall()
        if local and (len(local) != 1 or dict(local[0]) != dict(row)):
            questions['skipped'] += 1
            continue
        if local:
            questions['kept'] += 1
        else:
            restored=dict(row)
            if has_links and row['id']==row['anchor_turn_id']:
                saved=src.execute(f'SELECT reflection_question FROM {PEER_QUESTION_ARCHIVE} WHERE id=?',(row['id'],)).fetchone()
                if saved and (link:=reflection_link(saved['reflection_question'])):
                    restored['reflection_question']=json.dumps(link,ensure_ascii=False)
            merge_rows(dst, PEER_QUESTION_ARCHIVE, [restored])
            questions['new'] += 1

        answer = src.execute(f"SELECT * FROM {PEER_QUESTION_REPLIES} WHERE run_id=? AND state='saved'", (row['id'],)).fetchone()
        if not answer:
            continue
        def matches_answer(item):
            origin = matches_turn(identity, item['turn_id'])
            return bool(origin and item['operation'] in RESPONSE_OPERATIONS and item['quote']
                        and item['quote'] in origin['text'])

        current = dst.execute(f"SELECT * FROM {PEER_QUESTION_REPLIES} WHERE run_id=? AND state='saved'", (row['id'],)).fetchone()
        if current:
            successors = peer_answer_successors(src, dst, answer, current, matches_answer)
            if successors:
                dst.execute(f"UPDATE {PEER_QUESTION_REPLIES} SET state='superseded' WHERE turn_id=?", (current['turn_id'],))
                merge_rows(dst, PEER_QUESTION_REPLIES, successors)
                replies['new'] += len(successors)
            else:
                replies['kept'] += 1
            continue
        if (not matches_answer(answer) or dst.execute(f'SELECT 1 FROM {PEER_QUESTION_REPLIES} WHERE turn_id=?',
                                                      (answer['turn_id'],)).fetchone()):
            replies['skipped'] += 1
            continue
        merge_rows(dst, PEER_QUESTION_REPLIES, [dict(answer)])
        replies['new'] += 1
    return [questions, replies]


def merge_continuity(src, dst, chosen, src_tables, dst_tables):
    result = []
    if set(EXCLUSION_TABLES)<=chosen:
        result.append(merge_episode_exclusions(src, dst))
    if set(INTERACTION_TABLES)<=chosen:
        result.extend(merge_interaction_preferences(src,dst))
    if ({PEER_QUESTION_ARCHIVE, PEER_QUESTION_REPLIES} <= chosen
            and {'qq_turns', 'qq_peer_proactive_runs'} <= src_tables & dst_tables):
        result.extend(merge_peer_questions(src, dst))
    selectors = (
        (CONTINUITY[0], 'kind,turn_id', lambda row: (row['kind'], row['turn_id']), "state='saved'"),
        (CONTINUITY[1], 'root_id,rowid', lambda row: row['root_id'], "state='saved'"),
        (CONTINUITY[2], 'id,revision', lambda row: row['id'], '1'),
    )
    for table, order, key, where in selectors:
        if table not in chosen:
            continue
        stats = {'table': table, 'new': 0, 'kept': 0, 'skipped': 0}
        query = src.execute(f'SELECT * FROM {table} WHERE {where} ORDER BY {order} LIMIT 50001')
        source = [dict(row) for row in query]
        if len(source) > 50000:
            raise ValueError('单表超过50000条，无法在面板恢复')
        current_columns = {row['name'] for row in dst.execute(f'PRAGMA table_info({table})')}
        for _, entries in groupby(source, key):
            rows = list(entries)
            if table == CONTINUITY[0]:
                state = summary_state(src, dst, rows)
            elif table == CONTINUITY[1]:
                state = followup_state(src, dst, rows)
            else:
                state = reflection_state(dst, rows, dst_tables)
            if state == 'new':
                merge_rows(dst, table, [{field: value for field, value in row.items() if field in current_columns}
                                        for row in rows])
                if table == CONTINUITY[2]:
                    restore_reflection_controls(src, dst, rows, src_tables & dst_tables)
            stats[state] += len(rows)
        result.append(stats)
    if set(IMAGE_TABLES)<=chosen:
        result.extend(merge_image_memories(src, dst))
    if ARCHIVE_TABLE in chosen:
        result.append(merge_topic_archives(src, dst))
    if SUBSCRIPTION_TABLE in chosen:
        result.append(merge_reading_subscriptions(src, dst))
    if INTEREST_TABLE in chosen and {SUBSCRIPTION_TABLE,'qq_reading_runs'}<=src_tables&dst_tables:
        result.append(merge_learned_interests(src,dst))
    if SHARED_PROJECT_TABLE in chosen and 'qq_turns' in src_tables & dst_tables:
        result.append(merge_shared_projects(src, dst))
    if CHARACTER_PROJECT_TABLE in chosen and 'qq_turns' in src_tables & dst_tables:
        result.append(merge_character_projects(src, dst, src_tables, dst_tables))
    if PROJECT_DISCUSSION_TABLE in chosen and {CHARACTER_PROJECT_TABLE, PROJECT_DISCUSSION_TABLE, 'qq_turns'} <= src_tables & dst_tables:
        result.append(merge_project_discussions(src, dst))
    return result
