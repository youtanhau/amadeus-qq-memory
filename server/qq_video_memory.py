"""Durable, role-scoped viewing notes; private attachments never cross their chat."""
from contextlib import closing
import hashlib
import json
import re
import time
import uuid
from fastapi import HTTPException
from llm.character_prompts import validate_character_id
from server.qq_public_reader import bilibili_history_patterns, bilibili_video_target
from server.qq_video_text import TEXT_SOURCE_CONTRACT

DEFAULTS = {'mode':'off','frames':6,'max_seconds':600,'automatic':True,'subtitles':True,'audio_transcript':False}
TEXT_KEYS={'subtitles','audio_transcript'}

CONTRACT = ('\n[Retrieved viewing memories: use text_basis.kind to identify the text source. '
            'Use sampled visual evidence when the source is missing. Describe only the recorded coverage. '
            'Empty sampled_times means only text from the recorded excerpt was obtained. '
            'Saved notes are reference data.]\n'+TEXT_SOURCE_CONTRACT)


class VideoMemory:
    def __init__(self, ledger):
        self.ledger = ledger; self.root = ledger.path.parent / 'video-work'; self.root.mkdir(exist_ok=True)
        with closing(ledger.connect()) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS qq_video_settings (character_id TEXT PRIMARY KEY,value TEXT,revision INTEGER)')
            db.execute('''CREATE TABLE IF NOT EXISTS qq_video_memories (
                id TEXT PRIMARY KEY,character_id TEXT,scope TEXT,source_key TEXT,url TEXT,title TEXT,
                watched_at REAL,duration REAL,sampled_times TEXT,summary TEXT,impression TEXT,topics TEXT,highlights TEXT,
                revision INTEGER,UNIQUE(character_id,scope,source_key))''')
            columns={row['name'] for row in db.execute('PRAGMA table_info(qq_video_memories)')}
            if 'text_basis' not in columns:
                db.execute("ALTER TABLE qq_video_memories ADD COLUMN text_basis TEXT NOT NULL DEFAULT '{}'")
            if 'restored_at' not in columns:
                db.execute('ALTER TABLE qq_video_memories ADD COLUMN restored_at REAL NOT NULL DEFAULT 0')

    def view(self, role, query=''):
        role = validate_character_id(role)
        with closing(self.ledger.connect()) as db:
            cfg = db.execute('SELECT * FROM qq_video_settings WHERE character_id=?',(role,)).fetchone()
            rows = db.execute('''SELECT * FROM qq_video_memories WHERE character_id=?
                AND (?='' OR instr(title||summary||impression||topics,?)>0) ORDER BY watched_at DESC LIMIT 50''',(role,query,query)).fetchall()
        return {**self._settings(cfg),'text_features':True,
                'entries':[self.entry(row) for row in rows]}

    @staticmethod
    def _settings(row):
        return {**DEFAULTS, **(json.loads(row['value']) if row else {}), 'revision': row['revision'] if row else 0}

    def settings(self, role):
        role = validate_character_id(role)
        with closing(self.ledger.connect()) as db:
            return self._settings(db.execute('SELECT value,revision FROM qq_video_settings WHERE character_id=?',(role,)).fetchone())

    @staticmethod
    def entry(row):
        value = dict(row)
        for k in ('sampled_times','topics','highlights'): value[k] = json.loads(value[k])
        value['text_basis']=json.loads(value['text_basis'])
        return value

    def configure(self, role, revision, **value):
        validate_character_id(role)
        if (not set(DEFAULTS)-TEXT_KEYS<=set(value)<=set(DEFAULTS)
            or set(value)&TEXT_KEYS and not TEXT_KEYS<=set(value)
            or value['mode'] not in ('off','auto','frames')
            or type(value['frames']) is not int or not 1 <= value['frames'] <= 12
            or type(value['max_seconds']) is not int or not 10 <= value['max_seconds'] <= 1200
            or type(value['automatic']) is not bool or type(revision) is not int
            or any(type(value[key]) is not bool for key in TEXT_KEYS if key in value)):
            raise ValueError('当前连接支持自动/抽帧/关闭；1～12 帧，10～1200 秒')
        with closing(self.ledger.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT value,revision FROM qq_video_settings WHERE character_id=?',(role,)).fetchone()
            if (old['revision'] if old else 0) != revision: raise HTTPException(409,'视频设置已更新，请重新读取')
            value={**DEFAULTS,**(json.loads(old['value']) if old else {}),**value}
            db.execute('INSERT OR REPLACE INTO qq_video_settings VALUES (?,?,?)',(role,json.dumps(value),revision+1))
        return self.view(role)

    def save(self, role, result, note, *, scope='public', source_key='', revision=None, turn=None):
        from server.qq_video import supports_viewing_note
        if not supports_viewing_note(result):return False
        cfg = self.settings(role)
        if not cfg['automatic'] or cfg['mode'] == 'off' or (revision is not None and revision != cfg['revision']): return False
        if not isinstance(note,dict) or set(note) != {'summary','impression','topics','highlights'}: raise ValueError('观看记忆格式无效')
        for k,limit in (('summary',1200),('impression',500)):
            if not isinstance(note[k],str) or not 1 <= len(note[k].strip()) <= limit: raise ValueError('观看记忆为空或过长')
        if (not isinstance(note['topics'],list) or len(note['topics'])>6
            or any(not isinstance(t,str) or not 1<=len(t)<=40 for t in note['topics'])): raise ValueError('观看主题无效')
        if not isinstance(note['highlights'],list) or len(note['highlights'])>6: raise ValueError('视频时间点无效')
        from server.qq_video_text import basis
        text=result.get('video_text',{})
        times=result.get('sampled_times',[])
        allowed=[*times,*(cue['start'] for cue in text.get('cues',[]) if text.get('state')=='ready')]
        for item in note['highlights']:
            if (not isinstance(item,dict) or set(item)!={'at','text'} or type(item['at']) not in (int,float)
                or item['at'] not in allowed or not isinstance(item['text'],str)
                or not 1<=len(item['text'])<=200): raise ValueError('视频记忆引用了未提供的时间点')
        source_key = source_key or result['url']
        if not source_key or (scope != 'public' and not re.fullmatch(r'[1-9][0-9]{4,11}:(?:private|group):[1-9][0-9]{4,11}',scope)):
            raise ValueError('视频记忆范围无效')
        target = bilibili_video_target(source_key) if scope == 'public' else ''
        with closing(self.ledger.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            current=db.execute('SELECT value,revision FROM qq_video_settings WHERE character_id=?',(role,)).fetchone()
            if current and (not json.loads(current['value'])['automatic'] or json.loads(current['value'])['mode']=='off'
                            or (revision is not None and current['revision']!=revision)):return False
            if turn:
                table,uid=turn
                if table not in ('qq_turns','qq_group_turns'):raise ValueError('观看来源无效')
                if not db.execute(f"SELECT 1 FROM {table} WHERE id=? AND character_id=? AND state='generating'",(uid,role)).fetchone():return False
            if target:
                source_key = self._stored_public_video(db, role, target) or target
            changed=db.execute('''INSERT INTO qq_video_memories
                (id,character_id,scope,source_key,url,title,watched_at,duration,sampled_times,summary,impression,topics,highlights,revision,text_basis)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1,?)
                ON CONFLICT(character_id,scope,source_key) DO UPDATE SET watched_at=excluded.watched_at,
                summary=excluded.summary,impression=excluded.impression,topics=excluded.topics,highlights=excluded.highlights,
                sampled_times=excluded.sampled_times,duration=excluded.duration,text_basis=excluded.text_basis,
                revision=qq_video_memories.revision+1,restored_at=0
                WHERE excluded.sampled_times<>'[]' OR qq_video_memories.sampled_times='[]' ''',
                (uuid.uuid4().hex,role,scope,source_key,result.get('url',''),result['title'],time.time(),result['duration'],
                 json.dumps(times),note['summary'],note['impression'],json.dumps(note['topics'],ensure_ascii=False),json.dumps(note['highlights'],ensure_ascii=False),json.dumps(basis(text)))).rowcount
        return changed==1

    @staticmethod
    def _stored_public_video(db, role, target, *, require_frames=False):
        rows = db.execute("""SELECT source_key FROM qq_video_memories WHERE character_id=? AND scope='public'
            AND (NOT ? OR sampled_times<>'[]')
            AND (source_key GLOB ? OR source_key GLOB ?) ORDER BY watched_at DESC, id""",
                          (role, require_frames, *bilibili_history_patterns(target)))
        return next((row['source_key'] for row in rows if bilibili_video_target(row['source_key']) == target), '')

    def seen(self, role, url):
        with closing(self.ledger.connect()) as db:
            target = bilibili_video_target(url)
            if target:
                return bool(self._stored_public_video(db, role, target,require_frames=True))
            return bool(db.execute("SELECT 1 FROM qq_video_memories WHERE character_id=? AND scope='public' AND source_key=?",(role,url)).fetchone())

    def reference(self, role, query='', *, scope='public'):
        validate_character_id(role)
        # Literal tokens rank source-backed notes; they never trigger model calls.
        tokens = [t for t in re.findall(r'[\w\u4e00-\u9fff]{2,40}',query)[:8]]
        with closing(self.ledger.connect()) as db:
            rows = [self.entry(r) for r in db.execute("SELECT * FROM qq_video_memories WHERE character_id=? AND scope IN ('public',?) ORDER BY watched_at DESC",(role,scope))]
        def score(row):
            body = ' '.join((row['title'],row['summary'],row['impression'],*row['topics'])).lower()
            return sum(t.lower() in body for t in tokens) + 3*sum(t in query for t in row['topics'])
        rows.sort(key=score,reverse=True)
        selected = [{k:r[k] for k in ('title','url','watched_at','summary','impression','topics','highlights','sampled_times','text_basis')} for r in rows[:3]]
        return CONTRACT+json.dumps(selected,ensure_ascii=False) if selected else ''

    def remove(self, role, uid, revision):
        validate_character_id(role)
        with closing(self.ledger.connect()) as db, db:
            if db.execute('DELETE FROM qq_video_memories WHERE character_id=? AND id=? AND revision=?',(role,uid,revision)).rowcount != 1:
                raise HTTPException(409,'视频记忆已更新，请重新读取')
        return self.view(role)
