"""Scoped private-note consolidation using the shared group merge contract."""
import asyncio
from contextlib import closing
import json
import re
import uuid

from fastapi import HTTPException, Request
from core.personal_memory import MAX_ENTRIES, MemoryConflict, _text
from llm.character_prompts import validate_character_id
from server.qq_memory_consolidation import CONTRACT, SCHEMA, fingerprint, merge_plan

DEFAULTS = {'enabled': False, 'threshold': 12, 'keep': 10, 'interval_minutes': 360, 'daily_limit': 2}


def ensure_origin_schema(db):
    db.execute('''CREATE TABLE IF NOT EXISTS qq_peer_memory_origins
        (entry_id TEXT PRIMARY KEY,character_id TEXT NOT NULL,text TEXT,updated_at REAL,sources TEXT)''')


def save_origin(db, role, note, sources):
    db.execute('INSERT INTO qq_peer_memory_origins VALUES (?,?,?,?,?)',
               (note['id'], role, note['text'], note['updated_at'], json.dumps(sources, ensure_ascii=False)))


def note_sources(db, role, notes):
    """Attach lineage only while the stable note still has the same wording."""
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    origins = {r['entry_id']: dict(r) for r in db.execute(
        'SELECT * FROM qq_peer_memory_origins WHERE character_id=?', (role,))} if 'qq_peer_memory_origins' in tables else {}
    native = {r['entry_id']: dict(r) for r in db.execute('''SELECT a.entry_id,c.text,c.source_quote,c.source_at,c.source_turn_id
        FROM qq_memory_autosaves a JOIN qq_memory_candidates c ON c.id=a.candidate_id WHERE c.character_id=?''',
        (role,))} if {'qq_memory_autosaves', 'qq_memory_candidates'} <= tables else {}
    enriched = []
    for note in notes:
        note = dict(note)
        origin = origins.get(note['id'])
        if origin and origin['text'] == note['text']:
            try:
                sources = json.loads(origin['sources'])
            except (ValueError, TypeError):
                sources = []
            if isinstance(sources, list):
                note['sources'] = [source for source in sources if isinstance(source, dict)]
        elif note['id'] in native and native[note['id']]['text'] == note['text']:
            note.update({k: v for k, v in native[note['id']].items() if k not in ('entry_id', 'text')})
        enriched.append(note)
    return enriched


def visible_note_sources(note, history, scope):
    from server.qq_backup_continuity import note_source_matches

    result = []
    for source in note.get('sources') or ([note] if note.get('source_quote') else []):
        excerpt = source.get('source_quote')
        if excerpt and not note_source_matches(history, scope, source):
            continue
        if isinstance(source.get('text'), str):
            result.append(source)
    return result


def note_for_display(note, history, scope):
    sources = visible_note_sources(note, history, scope)
    if sources == [note]:
        return note
    shown = {key:value for key,value in note.items() if key not in ('sources','source_at','source_quote','source_turn_id')}
    if sources:
        shown['sources'] = sources
    return shown


class QQPeerMemoryMaintainer:
    def __init__(self, private, bot, peer):
        self.private, self.bot, self.peer = private, bot, peer
        self.memory = private.peer_memory(bot, peer)
        if self.memory.path.exists():
            with closing(self.memory._connect(write=False)) as db:
                exists = db.execute("SELECT 1 FROM sqlite_master WHERE name='qq_peer_memory_runs'").fetchone()
                pending = exists and db.execute("SELECT 1 FROM qq_peer_memory_runs WHERE state='generating'").fetchone()
            if pending:
                with closing(self.memory._connect(write=True)) as db, db:
                    db.execute("UPDATE qq_peer_memory_runs SET state='interrupted',reason='上次整理被重启中断，未重试' WHERE state='generating'")

    @staticmethod
    def _schema(db):
        db.execute('''CREATE TABLE IF NOT EXISTS qq_peer_memory_maintenance_settings
            (character_id TEXT PRIMARY KEY,value TEXT NOT NULL,revision INTEGER NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS qq_peer_memory_runs
            (id TEXT PRIMARY KEY,character_id TEXT NOT NULL,started_at REAL,state TEXT,automatic INTEGER,
             memory_revision INTEGER,settings_revision INTEGER,binding_revision INTEGER,control_revision INTEGER,
             input_fingerprint TEXT,output_fingerprint TEXT,before_notes TEXT,after_notes TEXT,
             applied_revision INTEGER,reason TEXT)''')
        ensure_origin_schema(db)

    @staticmethod
    def _settings(db, role):
        row = db.execute('SELECT value,revision FROM qq_peer_memory_maintenance_settings WHERE character_id=?', (role,)).fetchone() if db else None
        return {**DEFAULTS, **(json.loads(row['value']) if row else {}), 'revision': row['revision'] if row else 0}

    def view(self, role):
        role = validate_character_id(role)
        memory = self.memory.snapshot(role)
        entries, cfg = [], {**DEFAULTS, 'revision': 0}
        if self.memory.path.exists():
            with closing(self.memory._connect(write=False)) as db:
                memory['entries'] = note_sources(db, role, memory['entries'])
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='qq_peer_memory_runs'").fetchone():
                    cfg = self._settings(db, role)
                    for row in db.execute('''SELECT id,started_at,state,automatic,before_notes,after_notes,applied_revision,reason
                        FROM qq_peer_memory_runs WHERE character_id=? ORDER BY started_at DESC,rowid DESC LIMIT 10''', (role,)):
                        entry = dict(row)
                        for key in ('before_notes', 'after_notes'): entry[key] = json.loads(entry[key])
                        entry['can_restore'] = entry['state'] == 'applied' and memory['revision'] == entry['applied_revision']
                        entries.append(entry)
            with closing(self.private.store.connect()) as history:
                scope = ('private', self.bot, self.peer, role)
                memory['entries'] = [note_for_display(note, history, scope) for note in memory['entries']]
                for entry in entries:
                    for key in ('before_notes', 'after_notes'):
                        entry[key] = [note_for_display(note, history, scope) for note in entry[key]]
        return {**cfg, 'character_id': role, 'entries': entries, 'memory_revision': memory['revision'],
            'active_count': sum(note['enabled'] and not note.get('pinned') for note in memory['entries']), 'memory': memory}

    def configure(self, role, revision, **values):
        role = validate_character_id(role)
        if (set(values) != set(DEFAULTS) or type(revision) is not int or revision < 0
                or type(values['enabled']) is not bool or any(type(values[k]) is not int for k in DEFAULTS if k != 'enabled')
                or not 2 <= values['threshold'] < MAX_ENTRIES or not 1 <= values['keep'] <= 10
                or not 30 <= values['interval_minutes'] <= 10080 or not 1 <= values['daily_limit'] <= 8):
            raise ValueError('整理设置无效：门槛2～19、保留1～10、间隔30～10080分钟、每日1～8次')
        with closing(self.memory._connect(write=True)) as db, db:
            self.memory._schema(db); self._schema(db); db.commit(); db.execute('BEGIN IMMEDIATE')
            if self._settings(db, role)['revision'] != revision: raise MemoryConflict('maintenance_conflict')
            db.execute('INSERT OR REPLACE INTO qq_peer_memory_maintenance_settings VALUES (?,?,?)',
                (role, json.dumps(values), revision + 1))
        return self.view(role)

    def automatic_ready(self, role):
        if not self.memory.path.is_file():
            return False
        with closing(self.memory._connect(write=False)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='qq_peer_memory_maintenance_settings'").fetchone():
                return False
            cfg = self._settings(db, role)
            if not cfg['enabled']:
                return False
            memory = self.memory._snapshot(db, role)
            return memory['enabled'] and sum(note['enabled'] and not note['pinned'] for note in memory['entries']) > cfg['threshold']

    def eligible(self, db, role, cfg, notes, now):
        if not cfg['enabled'] or len(notes) <= cfg['threshold']: return False
        last = db.execute('SELECT max(started_at) FROM qq_peer_memory_runs WHERE character_id=? AND automatic=1', (role,)).fetchone()[0]
        used = db.execute("SELECT count(*) FROM qq_peer_memory_runs WHERE character_id=? AND automatic=1 AND date(started_at,'unixepoch','localtime')=date(?,'unixepoch','localtime')", (role, now)).fetchone()[0]
        if (last is not None and now - last < cfg['interval_minutes'] * 60) or used >= cfg['daily_limit']: return False
        fp = fingerprint(notes)
        return not db.execute("SELECT 1 FROM qq_peer_memory_runs WHERE character_id=? AND state IN ('applied','unchanged','restored') AND (input_fingerprint=? OR output_fingerprint=?)", (role, fp, fp)).fetchone()

    def _valid(self, db, run, config):
        from server.qq_channel import quiet_now
        role = run['character_id']
        control = self.private.store.peer_control(self.bot, self.peer)
        if (not config.get('enabled') or self.peer not in config.get('allowed_users', []) or control['paused']
                or quiet_now(config, self.private.clock()) or self.private.identity(self.bot, self.peer)['character_id'] != role
                or self.private.store.binding(self.bot, self.peer)['revision'] != run['binding_revision']
                or control['revision'] != run['control_revision']): return False
        cfg = self._settings(db, role); memory = self.memory._snapshot(db, role)
        return (cfg['revision'] == run['settings_revision'] and memory['revision'] == run['memory_revision']
            and (not run['automatic'] or (cfg['enabled'] and memory['enabled'])))

    @staticmethod
    def _replace(db, role, removed, notes):
        for note in removed:
            db.execute('DELETE FROM memory_notes WHERE id=? AND character_id=?', (note['id'], role))
            db.execute('DELETE FROM qq_peer_memory_origins WHERE entry_id=? AND character_id=?', (note['id'], role))
        for note in notes:
            db.execute('INSERT INTO memory_notes(id,character_id,text,enabled,created_at,updated_at) VALUES (?,?,?,?,?,?)',
                (note['id'], role, note['text'], note['enabled'], note['created_at'], note['updated_at']))
            if note.get('sources'):
                save_origin(db, role, note, note['sources'])
        db.execute('UPDATE memory_settings SET revision=revision+1 WHERE character_id=?', (role,))

    def _apply(self, run, raw, config):
        before = json.loads(run['before_notes']); after = []
        for text, originals in merge_plan(raw, before, run['keep'], _text):
            if len(originals) == 1 and text == originals[0]['text']:
                after.append(originals[0]); continue
            origins = []
            for original in originals:
                for origin in original.get('sources') or [original]:
                    if origin not in origins: origins.append(origin)
            after.append({'id': originals[0]['id'], 'text': text, 'enabled': True,
                'created_at': min(n['created_at'] for n in originals), 'updated_at': self.private.clock(), 'sources': origins})
        role = run['character_id']
        with closing(self.memory._connect(write=True)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT state FROM qq_peer_memory_runs WHERE id=?', (run['id'],)).fetchone()
            if not current or current['state'] != 'generating': return 'cancelled'
            if not self._valid(db, run, config):
                db.execute("UPDATE qq_peer_memory_runs SET state='cancelled',reason='记忆、好友、角色或设置已变化，未覆盖' WHERE id=?", (run['id'],))
                return 'cancelled'
            if fingerprint(sorted(before, key=lambda n: n['id'])) == fingerprint(sorted(after, key=lambda n: n['id'])):
                state, revision = 'unchanged', run['memory_revision']
            else:
                self._replace(db, role, before, after); state, revision = 'applied', run['memory_revision'] + 1
            actual = note_sources(db, role, [n for n in self.memory._snapshot(db, role)['entries'] if n['enabled'] and not n.get('pinned')])
            db.execute('''UPDATE qq_peer_memory_runs SET state=?,after_notes=?,output_fingerprint=?,applied_revision=?,reason=? WHERE id=?''',
                (state, json.dumps(actual, ensure_ascii=False), fingerprint(actual), revision,
                 '已归档整理前记录' if state == 'applied' else '已有记忆无需改动', run['id']))
        return state

    async def run(self, role, config, *, automatic=False, current_config=None, idle_check=None):
        role = validate_character_id(role)
        if self.private.lock.locked(): return {'state': 'busy'}
        async with self.private.lock:
            if not self.memory.path.exists(): return {'state': 'empty'}
            with closing(self.memory._connect(write=True)) as db, db:
                self.memory._schema(db); self._schema(db); db.commit(); db.execute('BEGIN IMMEDIATE')
                cfg = self._settings(db, role); memory = self.memory._snapshot(db, role)
                notes = note_sources(db, role, [n for n in memory['entries'] if n['enabled'] and not n.get('pinned')])
                if len(notes) < 2: return {'state': 'empty'}
                if automatic and (not memory['enabled'] or not self.eligible(db, role, cfg, notes, self.private.clock())):
                    return {'state': 'idle'}
                ident = uuid.uuid4().hex
                run = {'id': ident, 'character_id': role, 'automatic': automatic, 'memory_revision': memory['revision'],
                    'settings_revision': cfg['revision'], 'binding_revision': self.private.store.binding(self.bot, self.peer)['revision'],
                    'control_revision': self.private.store.peer_control(self.bot, self.peer)['revision'],
                    'before_notes': json.dumps(notes, ensure_ascii=False), 'keep': cfg['keep']}
                if not self._valid(db, run, config): return {'state': 'paused'}
                db.execute('INSERT INTO qq_peer_memory_runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (ident, role, self.private.clock(), 'generating', int(automatic), memory['revision'], cfg['revision'],
                     run['binding_revision'], run['control_revision'], fingerprint(notes), '', run['before_notes'], '[]', 0, ''))
            try:
                payload = {'keep': cfg['keep'], 'notes': [{k: n[k] for k in ('id', 'text', 'updated_at')} for n in notes]}
                raw = await self.private.model_query([{'role': 'system', 'content': CONTRACT},
                    {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}], scope=('private',self.bot,self.peer,role), feature='private_memory', response_schema=SCHEMA)
                latest = current_config() if current_config else config
                if idle_check and not await idle_check():
                    with closing(self.memory._connect(write=True)) as db, db:
                        db.execute("UPDATE qq_peer_memory_runs SET state='cancelled',reason='桌面任务开始，本次未覆盖' WHERE id=?", (ident,))
                    return {'state': 'cancelled', 'id': ident}
                return {'state': self._apply(run, raw, latest), 'id': ident}
            except BaseException as error:
                state = 'interrupted' if isinstance(error, asyncio.CancelledError) else 'failed'
                with closing(self.memory._connect(write=True)) as db, db:
                    db.execute('UPDATE qq_peer_memory_runs SET state=?,reason=? WHERE id=?',
                        (state, '整理未完成（' + type(error).__name__ + '），原记忆保留', ident))
                if isinstance(error, asyncio.CancelledError): raise
                return {'state': state, 'id': ident}

    def restore(self, role, ident):
        role = validate_character_id(role)
        if not isinstance(ident, str) or not re.fullmatch(r'[a-f0-9]{32}', ident) or not self.memory.path.exists():
            raise ValueError('整理记录无效')
        with closing(self.memory._connect(write=True)) as db, db:
            self.memory._schema(db); self._schema(db); db.commit(); db.execute('BEGIN IMMEDIATE')
            run = db.execute('SELECT * FROM qq_peer_memory_runs WHERE id=? AND character_id=?', (ident, role)).fetchone()
            memory = self.memory._snapshot(db, role)
            if not run or run['state'] != 'applied' or memory['revision'] != run['applied_revision']:
                raise MemoryConflict('整理后已有修改，不能直接恢复')
            self._replace(db, role, json.loads(run['after_notes']), json.loads(run['before_notes']))
            db.execute("UPDATE qq_peer_memory_runs SET state='restored',reason='已恢复整理前记录' WHERE id=?", (ident,))
        return self.view(role)


async def tick(private, bot, config, **options):
    from server.qq_channel import quiet_now
    if not config.get('enabled') or quiet_now(config, private.clock()) or private.lock.locked(): return {'state': 'paused'}
    with closing(private.store.connect()) as db:
        peers = [r[0] for r in db.execute('SELECT DISTINCT user_id FROM qq_turns WHERE bot_id=? ORDER BY user_id', (bot,))]
    for peer in peers:
        if peer not in config.get('allowed_users', []) or private.store.peer_control(bot, peer)['paused']: continue
        manager = private.peer_maintenance(bot, peer)
        role = private.identity(bot, peer)['character_id']
        if not manager.automatic_ready(role): continue
        result = await manager.run(role, config, automatic=True, **options)
        if result['state'] not in ('idle', 'empty', 'paused'): return result
    return {'state': 'idle'}


def register_peer_maintenance_routes(app, authorize):
    def owner(request, bot, peer, role=None):
        config, service = authorize(request, administration=True, allow_paused=True)
        manager = service.peer_maintenance(bot, peer)
        current = service.identity(bot, peer)['character_id']
        if role is not None and role != current: raise HTTPException(409, '好友的回复角色已变化，请刷新')
        return config, manager, current

    @app.get('/qq/peer-memory/maintenance')
    async def view(request: Request, bot_id: str, user_id: str):
        try:
            if set(request.query_params) != {'bot_id', 'user_id'}: raise ValueError('整理查询无效')
            _, manager, role = owner(request, bot_id, user_id)
            return manager.view(role)
        except (ValueError, TypeError) as error: raise HTTPException(400, str(error)) from None

    @app.post('/qq/peer-memory/maintenance')
    async def change(request: Request):
        authorize(request, administration=True, allow_paused=True)
        if len(await request.body()) > 4096: raise HTTPException(413, '整理请求过长')
        try:
            body = await request.json()
            if not isinstance(body, dict): raise ValueError('整理操作无效')
            config, manager, role = owner(request, body.pop('bot_id'), body.pop('user_id'), body.pop('character_id'))
            operation = body.pop('operation'); result = {}
            if operation == 'configure': manager.configure(role, **body)
            elif operation == 'restore' and set(body) == {'id'}: manager.restore(role, body['id'])
            elif operation == 'run' and not body:
                from server.qq_reading import desktop_idle
                if not await desktop_idle(): raise HTTPException(409, '桌面聊天、播放或Work仍在进行，请空闲后再整理')
                result = await manager.run(role, config, current_config=lambda:authorize(request, administration=True, allow_paused=True)[0], idle_check=desktop_idle)
            else: raise ValueError('整理操作无效')
            return {**result, 'view': manager.view(role), 'review': manager.private.memory_review(manager.bot, manager.peer).view(role)}
        except MemoryConflict: raise HTTPException(409, '记忆或设置已有新修改，请刷新后重试') from None
        except (ValueError, KeyError, TypeError) as error: raise HTTPException(400, str(error)) from None

    @app.post('/qq/peer-memory/maintenance/tick')
    async def opportunity(request: Request):
        config, private = authorize(request, allow_paused=True)
        if len(await request.body()) > 1024: raise HTTPException(413, '调度请求过长')
        try:
            body = await request.json()
            if not isinstance(body, dict) or set(body) != {'bot_id'} or not isinstance(body['bot_id'], str) or not re.fullmatch(r'[1-9][0-9]{4,11}', body['bot_id']):
                raise ValueError('整理调度无效')
            from server.qq_reading import desktop_idle
            if not await desktop_idle(): return {'state': 'paused'}
            return await tick(private, body['bot_id'], config, current_config=lambda:authorize(request, allow_paused=True)[0], idle_check=desktop_idle)
        except (ValueError, KeyError, TypeError) as error: raise HTTPException(400, str(error)) from None
