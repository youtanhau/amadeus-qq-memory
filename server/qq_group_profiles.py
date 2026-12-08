"""Local per-robot/group role and pause controls; never private-peer settings."""
from contextlib import closing
import json
import math
import re
import time

from fastapi import HTTPException

_UNCHANGED=object()


def ignored_members(db,bot_id,group_id):
    row=db.execute('SELECT ignored_members FROM qq_group_profiles WHERE bot_id=? AND group_id=?',(bot_id,group_id)).fetchone()
    return set(json.loads(row['ignored_members'])) if row else set()

class QQGroupProfiles:
    def __init__(self,store):
        self.store=store
        with closing(store.connect()) as db,db:
            self.ensure_schema(db)

    @staticmethod
    def ensure_schema(db):
        db.execute('''CREATE TABLE IF NOT EXISTS qq_group_profiles (
            bot_id TEXT NOT NULL, group_id TEXT NOT NULL, character_id TEXT NOT NULL DEFAULT '',
            paused INTEGER NOT NULL DEFAULT 0, revision INTEGER NOT NULL DEFAULT 0,
            accept_after INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(bot_id,group_id))''')
        columns={row['name'] for row in db.execute('PRAGMA table_info(qq_group_profiles)')}
        for column in ('context_turns','reply_interval_seconds'):
            if column not in columns:db.execute(f'ALTER TABLE qq_group_profiles ADD COLUMN {column} INTEGER DEFAULT NULL')
        if 'ignored_members' not in columns:
            db.execute("ALTER TABLE qq_group_profiles ADD COLUMN ignored_members TEXT NOT NULL DEFAULT '[]'")

    def read(self,bot_id,group_id):
        if any(not isinstance(v,str) or not re.fullmatch(r'[1-9][0-9]{4,11}',v) for v in (bot_id,group_id)):
            raise ValueError('群或机器人编号无效')
        with closing(self.store.connect()) as db:
            row=db.execute('SELECT character_id,paused,revision,accept_after,context_turns,reply_interval_seconds,ignored_members FROM qq_group_profiles WHERE bot_id=? AND group_id=?',(bot_id,group_id)).fetchone()
        return {'bot_id':bot_id,'group_id':group_id,**(dict(row) if row else {'character_id':'','paused':False,'revision':0,'accept_after':0,'context_turns':None,'reply_interval_seconds':None}),
                'ignored_members':json.loads(row['ignored_members']) if row else [],
                'paused':bool(row['paused']) if row else False}

    @staticmethod
    def effective(defaults,profile):
        return {**defaults,**{setting:profile[field] for field,setting in (
            ('context_turns','group_context_turns'),('reply_interval_seconds','group_reply_interval_seconds')) if profile[field] is not None}}

    def save(self,bot_id,group_id,character_id,paused,revision,*,now=None,context_turns=_UNCHANGED,reply_interval_seconds=_UNCHANGED,ignored_members=_UNCHANGED):
        current=self.read(bot_id,group_id)
        if type(paused) is not bool or type(revision) is not int or revision<0 or not isinstance(character_id,str):
            raise ValueError('群角色或暂停设置无效')
        for value,maximum in ((context_turns,8),(reply_interval_seconds,300)):
            if value is not _UNCHANGED and value is not None and (type(value) is not int or not 0<=value<=maximum):
                raise ValueError('此群上下文须为 0～8 轮，冷却须为 0～300 秒；也可选择跟随群默认值')
        if ignored_members is not _UNCHANGED:
            if (not isinstance(ignored_members,list) or len(ignored_members)>50
                    or any(not isinstance(uid,str) or not re.fullmatch(r'[1-9][0-9]{4,11}',uid) for uid in ignored_members)
                    or len(set(ignored_members))!=len(ignored_members) or bot_id in ignored_members):
                raise ValueError('忽略名单最多50个不同的QQ号（5～12位），不能填写机器人自己')
            ignored_members=sorted(ignored_members)
        from llm.character_prompts import validate_character_id, character_identity
        from core.character_profiles import CharacterLoadError
        if character_id:
            validate_character_id(character_id)
            if character_id!=current['character_id']:
                try:character_identity(character_id)
                except (CharacterLoadError,ValueError):raise ValueError('所选角色不可用，请重新读取角色列表') from None
        with closing(self.store.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            scope=(bot_id,group_id)
            row=db.execute('SELECT * FROM qq_group_profiles WHERE bot_id=? AND group_id=?',scope).fetchone()
            if revision!=(row['revision'] if row else 0):raise HTTPException(409,'此群设置已被其他窗口修改，请重新读取')
            changed_role=character_id!=(row['character_id'] if row else '')
            if changed_role and db.execute("SELECT 1 FROM qq_group_turns WHERE bot_id=? AND group_id=? AND state IN ('generating','sending') LIMIT 1",scope).fetchone():
                raise HTTPException(409,'此群还有回复正在生成或发送，请完成后再切换角色；也可先单独暂停此群')
            cutoff=row['accept_after'] if row else 0
            if paused!=bool(row['paused'] if row else False):
                # QQ source timestamps have whole-second precision: discard queued pre-resume events.
                cutoff=math.ceil(time.time() if now is None else now)
            limits=[(row[key] if row else None) if value is _UNCHANGED else value for key,value in (
                ('context_turns',context_turns),('reply_interval_seconds',reply_interval_seconds))]
            previous=json.loads(row['ignored_members']) if row else []
            ignored=previous if ignored_members is _UNCHANGED else ignored_members
            db.execute('''INSERT OR REPLACE INTO qq_group_profiles
                (bot_id,group_id,character_id,paused,revision,accept_after,context_turns,reply_interval_seconds,ignored_members)
                VALUES (?,?,?,?,?,?,?,?,?)''',(*scope,character_id,paused,revision+1,cutoff,*limits,json.dumps(ignored)))
            if ignored!=previous:
                # An already-built reply may contain newly excluded historical context.
                # Leave committed commands and sends already in progress untouched.
                db.execute("UPDATE qq_group_turns SET state='cancelled',error='ignored_members_changed' WHERE bot_id=? AND group_id=? AND turn_kind='chat' AND state IN ('generating','generated')",scope)
            db.execute("UPDATE qq_group_active_topics SET topic='',until=0,version=version+1 WHERE bot_id=? AND group_id=?",scope)
            db.execute("UPDATE qq_group_turns SET state='cancelled',error='active_topic_ended' WHERE bot_id=? AND group_id=? AND trigger_reason='active_topic' AND state IN ('generating','generated')",scope)
            if paused or changed_role:
                states="('generating','generated')" if paused else "('generated')"
                db.execute(f"UPDATE qq_group_turns SET state='cancelled',error=? WHERE bot_id=? AND group_id=? AND state IN {states}",
                           ('group_paused' if paused else 'group_role_changed',*scope))
        return self.read(bot_id,group_id)
