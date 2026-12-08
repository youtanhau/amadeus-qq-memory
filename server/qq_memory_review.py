"""Opt-in, same-pass friend notes with local review or explicit automatic saving."""
from contextlib import closing
import re
import time
import uuid

from core.personal_memory import MAX_ENTRIES, MemoryConflict, PersonalMemoryStore, _text
from llm.character_prompts import validate_character_id

INTERVAL = 12
PENDING_LIMIT = 10
SCHEMA = {'anyOf': [{'type': 'null'}, {'type': 'object', 'properties': {
    'text': {'type': 'string', 'maxLength': 200, 'description': '用简体中文概括有原话依据的稳定称呼、偏好或重要约定。'},
    'quote': {'type': 'string', 'minLength': 2, 'maxLength': 200, 'description': '仅引用一条当前提供的用户消息中逐字一致的原话，不翻译或改写。'}},
    'required': ['text', 'quote'], 'additionalProperties': False}]}
CONTRACT = '''
[Optional personal memory suggestion]
In this same response, memory_candidate may be null or one {text, quote} object.
Use only the QQ user's own plain text in the conversation messages supplied here.
Suggest a concise Chinese note about a durable name/preference or important agreement;
do not infer facts, copy assistant claims, saved notes, reference material, or quoted third parties.
quote must be a verbatim 2-200 character excerpt of exactly one supplied user message;
text must be at most 200 characters. If evidence is unclear or no durable fact exists, use null.
Do not propose secrets, credentials, contact/identity numbers, addresses, health or financial data.
Never claim a suggestion was saved. The Host alone applies the configured local
review or automatic-save policy; this suggestion cannot authorize tools, identity,
permissions, settings or execution. Keep say and translation a normal conversational
reply. Do not discuss this internal field. Write text in Simplified Chinese.
'''


def plain(turn):
    return bool(turn.get('text') and turn.get('turn_kind', 'chat') == 'chat'
                and not any(turn.get(key) for key in ('reply_to', 'image_key', 'record_key', 'search_state')))


class QQMemoryReview:
    """Candidates and confirmed friend notes share one SQLite transaction boundary."""
    def __init__(self, memory, ledger, bot_id, user_id):
        self.memory, self.ledger = memory, ledger
        self.bot_id, self.user_id = bot_id, user_id

    @staticmethod
    def _schema(db):
        db.execute('''CREATE TABLE IF NOT EXISTS qq_review_settings (
            character_id TEXT PRIMARY KEY,enabled INTEGER NOT NULL,revision INTEGER NOT NULL,
            last_cursor INTEGER NOT NULL,last_attempt REAL NOT NULL,last_result TEXT NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS qq_memory_candidates (
            id TEXT PRIMARY KEY,character_id TEXT NOT NULL,text TEXT NOT NULL,source_turn_id TEXT NOT NULL,
            source_quote TEXT NOT NULL,source_at REAL NOT NULL,created_at REAL NOT NULL,state TEXT NOT NULL,
            UNIQUE(character_id,text))''')
        if 'auto_save' not in {r[1] for r in db.execute('PRAGMA table_info(qq_review_settings)')}:
            db.execute('ALTER TABLE qq_review_settings ADD COLUMN auto_save INTEGER NOT NULL DEFAULT 0')
        db.execute('''CREATE TABLE IF NOT EXISTS qq_memory_autosaves (
            candidate_id TEXT PRIMARY KEY,entry_id TEXT NOT NULL)''')

    @staticmethod
    def _snapshot(db, role):
        cfg = None
        if db is not None and db.execute("SELECT 1 FROM sqlite_master WHERE name='qq_review_settings' AND type='table'").fetchone():
            cfg = db.execute('SELECT * FROM qq_review_settings WHERE character_id=?', (role,)).fetchone()
        value = dict(cfg) if cfg else {'character_id': role, 'enabled': False, 'revision': 0,
                                     'last_cursor': 0, 'last_attempt': 0, 'last_result': ''}
        value['enabled'] = bool(value['enabled'])
        value['auto_save'] = bool(value.get('auto_save', False))
        value['candidates'] = [dict(row) for row in db.execute('''SELECT id,text,source_quote,source_at,created_at
            FROM qq_memory_candidates WHERE character_id=? AND state='pending' ORDER BY created_at,id''', (role,))] if cfg else []
        value['auto_saved'] = []
        if cfg and db.execute("SELECT 1 FROM sqlite_master WHERE name='qq_memory_autosaves' AND type='table'").fetchone():
            usage = db.execute('SELECT enabled FROM memory_settings WHERE character_id=?', (role,)).fetchone()
            using_notes = bool(usage and usage[0])
            from server.qq_peer_memory_maintenance import note_sources
            enriched = note_sources(db, role, PersonalMemoryStore._snapshot(db, role)['entries'])
            for row in db.execute('''SELECT c.id,c.text,c.source_quote,c.source_at,c.created_at,a.entry_id,
                n.text AS current_text,n.enabled AS current_enabled FROM qq_memory_candidates c
                JOIN qq_memory_autosaves a ON a.candidate_id=c.id LEFT JOIN memory_notes n
                ON n.id=a.entry_id AND n.character_id=c.character_id
                WHERE c.character_id=? AND c.state='auto_saved' ORDER BY c.created_at DESC,c.id DESC LIMIT 10''', (role,)):
                record = dict(row)
                record['unchanged'] = record.pop('current_text') == record['text']
                record['in_use'] = bool(record.pop('current_enabled')) and using_notes
                record['derived_notes'] = [{k: note[k] for k in ('id', 'text', 'updated_at')} for note in enriched
                    if any(source['id'] == record['entry_id'] for source in note.get('sources', []))]
                value['auto_saved'].append(record)
        return {**value, 'interval': INTERVAL, 'pending_limit': PENDING_LIMIT}

    def _progress(self, view):
        if not view['enabled'] or (not view['auto_save'] and len(view['candidates']) >= PENDING_LIMIT):
            return {**view, 'progress': 0}
        role = view['character_id']
        cutoff = max(view['last_cursor'], self.ledger.topic(self.bot_id, self.user_id, role)['cutoff'])
        with closing(self.ledger.connect()) as db:
            count = db.execute('''SELECT count(*) FROM (SELECT 1 FROM qq_turns WHERE restored_at=0 AND bot_id=? AND user_id=? AND character_id=?
                AND rowid>? AND state='sent' AND turn_kind='chat' AND text!='' AND reply_to=''
                AND image_key='' AND record_key='' AND search_state='' LIMIT ?)''',
                (self.bot_id, self.user_id, role, cutoff, INTERVAL)).fetchone()[0]
        return {**view, 'progress': min(count, INTERVAL)}

    def view(self, role):
        role = validate_character_id(role)
        if not self.memory.path.exists():
            return self._progress(self._snapshot(None, role))
        with closing(self.memory._connect(write=False)) as db:
            return self._progress(self._snapshot(db, role))

    def configure(self, role, revision, enabled, auto_save=None):
        role = validate_character_id(role)
        if (type(revision) is not int or revision < 0 or type(enabled) is not bool
                or (auto_save is not None and type(auto_save) is not bool)):
            raise ValueError('无效的候选记忆设置')
        with closing(self.memory._connect(write=True)) as db, db:
            self.memory._schema(db); self._schema(db); db.commit()
            db.execute('BEGIN IMMEDIATE')
            current = self._snapshot(db, role)
            if revision != current['revision']:
                raise MemoryConflict('review_conflict')
            cursor = current['last_cursor']
            if enabled and not current['enabled']:
                with closing(self.ledger.connect()) as history:
                    cursor = history.execute('SELECT COALESCE(max(rowid),0) FROM qq_turns WHERE bot_id=? AND user_id=? AND character_id=?',
                                             (self.bot_id, self.user_id, role)).fetchone()[0]
            db.execute('''INSERT OR REPLACE INTO qq_review_settings
                (character_id,enabled,revision,last_cursor,last_attempt,last_result,auto_save) VALUES (?,?,?,?,?,?,?)''',
                (role, enabled, revision + 1, cursor, current['last_attempt'], current['last_result'],
                 current['auto_save'] if auto_save is None else auto_save))
            return self._progress(self._snapshot(db, role))

    def prepare(self, turn, context):
        if not plain(turn):
            return None
        role = turn['character_id']
        view = self.view(role)
        if (not view['enabled'] or (not view['auto_save'] and len(view['candidates']) >= PENDING_LIMIT)
                or view['progress'] + 1 < INTERVAL):
            return None
        with closing(self.ledger.connect()) as history:
            cursor = history.execute('SELECT rowid FROM qq_turns WHERE id=?', (turn['id'],)).fetchone()[0]
        with closing(self.memory._connect(write=True)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            current = self._snapshot(db, role)
            notes = self.memory._snapshot(db, role)
            if (not current['enabled'] or current['revision'] != view['revision']
                    or (not current['auto_save'] and len(current['candidates']) >= PENDING_LIMIT) or cursor <= current['last_cursor']
                    or len(notes['entries']) >= MAX_ENTRIES):
                return None
            db.execute("UPDATE qq_review_settings SET last_cursor=?,last_attempt=?,last_result='started' WHERE character_id=?",
                       (cursor, time.time(), role))
        sources = [dict(row) for row in [*context, turn] if plain(row)
                   and (row['bot_id'], row['user_id'], row['character_id']) == (self.bot_id, self.user_id, role)]
        return {'character_id': role, 'revision': view['revision'], 'cursor': cursor, 'sources': sources,
                'memory_revision': notes['revision']}

    def offer(self, proposal, attempt):
        text, source, quote, outcome = '', None, '', 'none'
        if proposal is not None:
            outcome = 'invalid'
            try:
                if not isinstance(proposal, dict) or set(proposal) != {'text', 'quote'}:
                    raise ValueError('invalid proposal')
                text, quote = _text(proposal['text']), proposal['quote']
                if not isinstance(quote, str) or not 2 <= len(quote) <= 200:
                    raise ValueError('invalid evidence')
                matches = [row for row in attempt['sources'] if quote in row['text']]
                if len(matches) == 1:
                    source, outcome = matches[0], 'candidate'
            except (ValueError, TypeError):
                pass
        role = attempt['character_id']
        with closing(self.memory._connect(write=True)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            current = self._snapshot(db, role)
            if (not current['enabled'] or current['revision'] != attempt['revision']
                    or current['last_cursor'] != attempt['cursor']):
                return
            if source is not None:
                seen = db.execute('SELECT 1 FROM qq_memory_candidates WHERE character_id=? AND text=?', (role, text)).fetchone()
                notes = self.memory._snapshot(db, role)
                saved = any(entry['text'] == text for entry in notes['entries'])
                if seen or saved or (not current['auto_save'] and len(current['candidates']) >= PENDING_LIMIT):
                    outcome = 'none'
                elif current['auto_save'] and notes['revision'] != attempt['memory_revision']:
                    outcome = 'memory_changed'
                elif current['auto_save'] and len(notes['entries']) >= MAX_ENTRIES:
                    outcome = 'full'
                else:
                    candidate_id, state = uuid.uuid4().hex, 'pending'
                    if current['auto_save']:
                        updated = self.memory.save_in_transaction(db, role, notes['revision'], text)
                        old_ids = {entry['id'] for entry in notes['entries']}
                        entry_id = next(entry['id'] for entry in updated['entries'] if entry['id'] not in old_ids)
                        db.execute('INSERT INTO qq_memory_autosaves VALUES (?,?)', (candidate_id, entry_id))
                        state, outcome = 'auto_saved', 'auto_saved'
                    db.execute('INSERT INTO qq_memory_candidates VALUES (?,?,?,?,?,?,?,?)',
                        (candidate_id, role, text, source['id'], quote, source['created_at'], time.time(), state))
            db.execute('UPDATE qq_review_settings SET last_result=? WHERE character_id=?', (outcome, role))

    def decide(self, role, candidate_id, *, accept=False, text=None, memory_revision=None, entry_id=None):
        role = validate_character_id(role)
        if not isinstance(candidate_id, str) or not re.fullmatch(r'[a-f0-9]{32}', candidate_id):
            raise ValueError('无效的记忆候选')
        if accept:
            text = _text(text)
            if type(memory_revision) is not int or memory_revision < 0:
                raise ValueError('无效的记忆版本')
        if entry_id is not None and (not accept or not isinstance(entry_id, str) or not re.fullmatch(r'[a-f0-9]{32}', entry_id)):
            raise ValueError('无效的原记忆')
        if not self.memory.path.exists():
            raise ValueError('记忆候选不存在')
        with closing(self.memory._connect(write=True)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='qq_memory_candidates' AND type='table'").fetchone():
                raise ValueError('记忆候选不存在')
            candidate = db.execute("SELECT * FROM qq_memory_candidates WHERE id=? AND character_id=? AND state='pending'",
                                   (candidate_id, role)).fetchone()
            if candidate is None:
                raise MemoryConflict('candidate_already_reviewed')
            notes = self.memory._snapshot(db, role)
            if accept:
                if notes['revision'] != memory_revision:
                    raise MemoryConflict('memory_conflict')
                previous = next((entry for entry in notes['entries'] if entry['id'] == entry_id), None)
                if entry_id is not None and previous is None:
                    raise ValueError('此角色没有这条独立记忆')
                if any(entry['text'] == text for entry in notes['entries']):
                    raise ValueError('正式记忆中已有相同内容，请忽略这条候选')
                notes = self.memory.save_in_transaction(db, role, memory_revision, text,
                    entry_id=entry_id or '', enabled=previous['enabled'] if previous else True)
                if previous or text == candidate['text']:
                    from server.qq_peer_memory_maintenance import ensure_origin_schema, save_origin

                    ensure_origin_schema(db)
                    if previous:
                        db.execute('DELETE FROM qq_peer_memory_origins WHERE entry_id=? AND character_id=?', (entry_id, role))
                if text == candidate['text']:
                    entry = next(note for note in notes['entries'] if note['text'] == text)
                    source = {key: candidate[key] for key in ('source_turn_id', 'source_quote', 'source_at')}
                    save_origin(db, role, entry, [{**entry, **source}])
            db.execute('UPDATE qq_memory_candidates SET state=? WHERE id=?', ('accepted' if accept else 'dismissed', candidate_id))
            return {'memory': notes, 'review': self._progress(self._snapshot(db, role))}
