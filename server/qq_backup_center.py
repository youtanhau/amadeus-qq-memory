"""Host-created local snapshots and additive data recovery. No arbitrary file import."""
from contextlib import closing, nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import time
import uuid

from fastapi import HTTPException, Request
from server.qq_backup_continuity import (CHARACTER_PROJECT_TABLE, CONTINUITY, merge_continuity,
                                         project_reading_withdrawn, prune_unattached_project_readings)

CATEGORIES={'cards','history','memory','preferences'}
PREFERENCES={'quote_replies','context_turns','reply_interval_seconds','merge_window_seconds',
             'group_quote_replies','group_context_turns','group_reply_interval_seconds','group_merge_window_seconds'}
HISTORY=('qq_turns','qq_group_turns','qq_batch_messages','qq_group_batch_messages')
MEMORY=('qq_group_memories','qq_group_memory_origins','qq_video_memories','qq_reading_runs')
PERSONAL_MEMORY=('memory_note_deletions','memory_notes')
CHILDREN={'qq_batch_messages':('turn_id','qq_turns'),'qq_group_batch_messages':('turn_id','qq_group_turns'),
          'qq_group_memory_origins':('memory_id','qq_group_memories')}
BATCH_SCOPES={'qq_batch_messages':'user_id','qq_group_batch_messages':'group_id'}
MAX_FILES,MAX_BYTES,MAX_BACKUPS=128,64*1024*1024,50


class VersionBackupError(ValueError):
    """Controlled, payload-free archive diagnostic for the local administrator."""


def connect(path):
    db=sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=5)
    db.row_factory=sqlite3.Row
    return db


def tables(db):
    return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def quote(name):return '"'+name.replace('"','""')+'"'
def digest(data):return hashlib.sha256(data).hexdigest()


def matches_archived_batch(src,dst,table,parent,turn_id):
    peer=BATCH_SCOPES[table]
    fields=list(dict.fromkeys(('bot_id',peer,'user_id','character_id','message_id','text',
                              'reply_to','turn_kind','created_at')))
    original=src.execute(f'SELECT * FROM {parent} WHERE id=?',(turn_id,)).fetchone()
    current=dst.execute(f'SELECT * FROM {parent} WHERE id=?',(turn_id,)).fetchone()
    if not original or not current or not current['restored_at'] or any(original[field]!=current[field] for field in fields):
        return False
    parts={row['message_id']:tuple(row) for row in src.execute(f'SELECT * FROM {table} WHERE turn_id=?',(turn_id,))}
    where=f"bot_id=? AND {peer}=? AND message_id IN (SELECT value FROM json_each(?))"
    args=(current['bot_id'],current[peer],json.dumps(list(parts)))
    if dst.execute(f'SELECT 1 FROM {parent} WHERE {where} AND id<>?',(*args,turn_id)).fetchone():
        return False
    existing=dst.execute(f'SELECT * FROM {table} WHERE turn_id=? OR ({where})',(turn_id,*args))
    return all(parts.get(row['message_id'])==tuple(row) for row in existing)


class QQBackupCenter:
    def __init__(self,service,config_path,*,cards=None,shared_memory=None):
        from core.character_profiles import CharacterStore
        from core.personal_memory import get_personal_memory
        self.service=service;self.config_path=Path(config_path);self.runtime=self.config_path.parent
        self.cards=Path(cards) if cards is not None else CharacterStore().directory
        self.shared=Path(shared_memory) if shared_memory is not None else get_personal_memory().path
        self.root=self.runtime/'backup-center';self.plans={}
        with closing(self.service.store.connect()) as db,db:
            db.execute('''CREATE TABLE IF NOT EXISTS qq_backup_schedule (
                id INTEGER PRIMARY KEY CHECK(id=1),enabled INTEGER,interval_days INTEGER,revision INTEGER,
                next_at REAL,last_at REAL,last_state TEXT,last_backup TEXT,last_error TEXT)''')

    def schedule(self):
        with closing(self.service.store.connect()) as db:
            row=db.execute('SELECT * FROM qq_backup_schedule WHERE id=1').fetchone()
        return {**dict(row),'enabled':bool(row['enabled'])} if row else {'enabled':False,'interval_days':1,'revision':0,'next_at':0,'last_at':0,'last_state':'never','last_backup':'','last_error':''}

    def configure_schedule(self,enabled,interval_days,revision):
        if type(enabled) is not bool or type(interval_days) is not int or interval_days not in (1,7) or type(revision) is not int or revision<0:
            raise ValueError('定期备份请选择每天或每周，并检查开关和版本')
        with closing(self.service.store.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            old=self.schedule()
            if old['revision']!=revision:raise HTTPException(409,'定期备份已修改，请重新读取')
            next_at=(old['next_at'] if old['enabled'] and old['interval_days']==interval_days else time.time()+interval_days*86400) if enabled else 0
            db.execute('INSERT OR REPLACE INTO qq_backup_schedule VALUES (1,?,?,?,?,?,?,?,?)',
                (enabled,interval_days,revision+1,next_at,old['last_at'],old['last_state'],old['last_backup'],old['last_error']))
        return self.schedule()

    def scheduled_tick(self):
        now=time.time()
        with closing(self.service.store.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE');row=self.schedule()
            if not row['enabled']:return {'state':'disabled'}
            if row['next_at']>now:return {'state':'idle'}
            # One attempt per interval, including failures; never loop on a full disk.
            db.execute("UPDATE qq_backup_schedule SET next_at=?,last_at=?,last_state='running',last_error='' WHERE id=1",(now+row['interval_days']*86400,now))
        try:
            saved=self.create(uuid.uuid4().hex,purpose='scheduled');state='completed';error='';ident=saved['id']
        except (ValueError,OSError,sqlite3.Error):
            state='failed';error='定期备份未完成，请检查磁盘空间、备份容量和人物卡历史文件；下个周期前不自动重试。';ident=''
        with closing(self.service.store.connect()) as db,db:
            db.execute('UPDATE qq_backup_schedule SET last_state=?,last_backup=?,last_error=? WHERE id=1',(state,ident,error))
        return {'state':state,'backup_id':ident}

    def resources(self):
        result={'history':Path(self.service.store.path),'preferences':self.config_path}
        if self.shared.is_file():result['memory:shared']=self.shared
        for path in (self.runtime/'peer-memory').glob('*.sqlite3'):
            if re.fullmatch(r'[1-9][0-9]{4,11}-[1-9][0-9]{4,11}',path.stem):result['memory:peer:'+path.stem]=path
        from llm.character_prompts import validate_character_id
        for path in self.cards.glob('*.toml'):
            try:validate_character_id(path.stem)
            except ValueError:continue
            if path.stem!='kurisu':result['card:'+path.stem]=path
        from core.character_profiles import CharacterStore
        for role,revision,path in CharacterStore(self.cards).version_files():
            result['version:'+role+':'+revision]=path
            if len(result)>MAX_FILES:raise ValueError('资料文件超过128个，未完成备份')
        return result

    def target(self,key):
        if key=='history':return Path(self.service.store.path)
        if key=='preferences':return self.config_path
        if key=='memory:shared':return self.shared
        if re.fullmatch(r'memory:peer:[1-9][0-9]{4,11}-[1-9][0-9]{4,11}',key):
            return self.runtime/'peer-memory'/(key.split(':',2)[2]+'.sqlite3')
        if key.startswith('card:'):
            from llm.character_prompts import validate_character_id
            role=validate_character_id(key[5:])
            if role!='kurisu':return self.cards/(role+'.toml')
        if key.startswith('version:'):
            from core.character_profiles import CharacterStore
            parts=key.split(':')
            if len(parts)==3:return CharacterStore(self.cards).version_path(parts[1],parts[2])
        raise ValueError('备份资料类别无效')

    @staticmethod
    def category(key):
        return 'cards' if key.startswith(('card:','version:')) else 'memory' if key.startswith('memory:') else key

    @staticmethod
    def version_data(path,key):
        from core.character_profiles import CharacterStore,CharacterLoadError
        _,role,revision=key.split(':')
        try:
            if path.is_symlink() or path.resolve().parent!=path.parent.resolve() or path.stat().st_size>65536:
                raise ValueError('Invalid archive file')
            data=path.read_bytes()
            value=CharacterStore.validate_version(role,revision,json.loads(data.decode('utf-8')))
        except (ValueError,OSError,TypeError,KeyError,CharacterLoadError) as error:
            raise VersionBackupError(f'人物卡历史文件无法校验：{role} · {revision[:12]}。请保留原文件并检查；本次操作未完成。') from error
        return data,value

    @staticmethod
    def publish_missing(target,data):
        """Publish a complete file exclusively; a concurrent current file wins."""
        target.parent.mkdir(parents=True,exist_ok=True)
        temporary=None
        try:
            with tempfile.NamedTemporaryFile(prefix='qq-recover-',suffix='.tmp',dir=target.parent,delete=False) as file:
                temporary=Path(file.name);file.write(data);file.flush();os.fsync(file.fileno())
            try:
                if os.name == 'nt':
                    # Windows rename fails if the destination already exists.
                    os.rename(temporary, target)
                else:
                    os.link(temporary, target)
            except FileExistsError:
                return False
            return True
        finally:
            if temporary is not None:temporary.unlink(missing_ok=True)

    def prefs(self):
        from server.qq_channel import read_config,console_settings
        from server.qq_groups import group_settings
        cfg=read_config(self.config_path);values={**console_settings(cfg),**group_settings(cfg)}
        return {key:values[key] for key in sorted(PREFERENCES)}

    def load(self,ident,*,verify=False):
        if not isinstance(ident,str) or not re.fullmatch(r'b_[a-f0-9]{16}',ident):raise ValueError('备份编号无效')
        directory=self.root/ident
        if directory.is_symlink() or directory.resolve().parent!=self.root.resolve():raise ValueError('备份目录无效')
        manifest=json.loads((directory/'manifest.json').read_text(encoding='utf-8'))
        if manifest['id']!=ident or manifest.get('format')!=1 or not 1<=len(manifest['resources'])<=MAX_FILES:raise ValueError('备份清单无效')
        total=0;keys=set();files=set()
        for entry in manifest['resources']:
            self.target(entry['key'])
            pattern=(r'v[0-9]+\.json' if entry['key'].startswith('version:') else r'c[0-9]+\.toml' if entry['key'].startswith('card:')
                     else r'preferences\.json' if entry['key']=='preferences' else r'd[0-9]+\.sqlite3')
            if not re.fullmatch(pattern,entry['file']) or entry['key'] in keys or entry['file'] in files:raise ValueError('备份文件名或资料编号无效')
            keys.add(entry['key']);files.add(entry['file'])
            path=directory/entry['file']
            if path.is_symlink() or path.resolve().parent!=directory.resolve():raise ValueError('备份文件位置无效')
            if type(entry['size']) is not int or not 0<=entry['size']<=MAX_BYTES:raise ValueError('备份文件大小无效')
            total+=entry['size']
            if total>MAX_BYTES:raise ValueError('备份超过64MB')
            if verify and path.stat().st_size!=entry['size']:raise ValueError('备份文件大小已变化')
            if verify and (not path.is_file() or digest(path.read_bytes())!=entry['sha256']):raise ValueError('备份校验失败，请保留原文件并重新备份')
            if verify and entry['key'].startswith('version:'):self.version_data(path,entry['key'])
        return manifest,directory

    @staticmethod
    def summary(manifest):
        return {**{key:manifest[key] for key in ('id','created_at','resources','bytes','purpose')},
                'card_versions':manifest.get('card_versions') is True}

    def listing(self):
        entries=[];unreadable=0
        for path in self.root.glob('b_*'):
            try:
                manifest,_=self.load(path.name)
                entries.append(self.summary(manifest))
            except (ValueError,OSError,KeyError,TypeError):unreadable+=1
        return {'available':True,'card_versions_available':True,'scheduled_backup_available':True,
                'continuity_rehearsal_available':True,'schedule':self.schedule(),'directory':str(self.root),'entries':sorted(entries,key=lambda row:row['created_at'],reverse=True),
                'unreadable':unreadable,'limits':{'backups':MAX_BACKUPS,'bytes':MAX_BYTES},'categories':sorted(CATEGORIES)}

    def create(self,request_key,*,purpose='manual'):
        from core.character_profiles import CharacterStore
        with CharacterStore.authoring_lock():return self._create(request_key,purpose=purpose)

    def _create(self,request_key,*,purpose='manual'):
        if not isinstance(request_key,str) or not re.fullmatch(r'[a-f0-9]{32}',request_key):raise ValueError('备份请求编号无效')
        self.root.mkdir(parents=True,exist_ok=True)
        for path in self.root.glob('b_*'):
            try:
                old,_=self.load(path.name)
                if old['request_key']==request_key:return self.summary(old)
            except (ValueError,OSError,KeyError,TypeError):pass
        if len(list(self.root.glob('b_*')))>=MAX_BACKUPS:raise ValueError('本机备份已达50份，请先自行归档旧备份目录')
        ident='b_'+uuid.uuid4().hex[:16];directory=self.root/ident;directory.mkdir()
        manifest={'id':ident,'format':1,'card_versions':True,'created_at':time.time(),'request_key':request_key,'purpose':purpose,'resources':[],'bytes':0}
        try:
            for index,(key,source) in enumerate(sorted(self.resources().items())):
                if index>=MAX_FILES:raise ValueError('资料文件超过128个，未完成备份')
                if source.is_symlink():raise ValueError('资料包含链接文件，请先检查本机目录')
                counts={}
                if key=='preferences':
                    name='preferences.json';(directory/name).write_text(json.dumps(self.prefs(),ensure_ascii=False),encoding='utf-8')
                elif key.startswith('card:'):
                    if source.stat().st_size>512*1024:raise ValueError('单张人物卡超过512KB')
                    name=f'c{index}.toml';shutil.copyfile(source,directory/name)
                elif key.startswith('version:'):
                    data,_=self.version_data(source,key)
                    name=f'v{index}.json';(directory/name).write_bytes(data)
                else:
                    name=f'd{index}.sqlite3'
                    with closing(connect(source)) as db,closing(sqlite3.connect(directory/name)) as backup:
                        size=db.execute('PRAGMA page_count').fetchone()[0]*db.execute('PRAGMA page_size').fetchone()[0]
                        if manifest['bytes']+size>MAX_BYTES:raise ValueError('本次资料超过64MB，未完成备份')
                        db.backup(backup)
                        if backup.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('资料库快照校验失败')
                        counts={table:backup.execute('SELECT count(*) FROM '+quote(table)).fetchone()[0] for table in sorted(tables(backup))}
                data=(directory/name).read_bytes();manifest['bytes']+=len(data)
                if manifest['bytes']>MAX_BYTES:raise ValueError('本次资料超过64MB，未完成备份')
                manifest['resources'].append({'key':key,'file':name,'sha256':digest(data),'size':len(data),'rows':counts})
            (directory/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
        except BaseException:
            # Only discard this newly created, resolved child, never a caller path.
            assert directory.resolve().parent==self.root.resolve() and re.fullmatch(r'b_[a-f0-9]{16}',directory.name)
            shutil.rmtree(directory)
            raise
        return self.summary(manifest)

    def fingerprint(self,categories):
        value={'current_config':digest(self.config_path.read_bytes())}
        for key,path in sorted(self.resources().items()):
            relevant=self.category(key) in categories or key=='history' and bool({'history','memory'}&set(categories))
            if not relevant:continue
            if key=='preferences' or key.startswith(('card:','version:')):value[key]=digest(path.read_bytes());continue
            with closing(connect(path)) as db:
                selected=self.selected(key,categories)&tables(db)
                if key=='history' and 'memory' in categories:
                    selected|={*HISTORY,'qq_group_memory_settings','qq_video_settings','qq_reading_settings',
                               'qq_episode_settings','qq_episode_exclusions','qq_topics',
                               'qq_reflection_chat_controls','qq_reflection_inputs','qq_topic_archive_state',
                               'qq_auto_archive_runs','qq_group_profiles'}&tables(db)
                # Memory switches and revisions must also remain current.
                if key.startswith('memory:'):selected|=tables(db)
                value[key]={table:sorted([repr(tuple(row)) for row in db.execute('SELECT * FROM '+quote(table))]) for table in sorted(selected)}
        return digest(json.dumps(value,sort_keys=True,ensure_ascii=False).encode())

    @staticmethod
    def selected(key,categories):
        if key=='history':return (set(HISTORY) if 'history' in categories else set())|(set(MEMORY+CONTINUITY) if 'memory' in categories else set())
        return set(PERSONAL_MEMORY) if key.startswith('memory:') and 'memory' in categories else set()

    def compare_rows(self,source,target,key,categories,*,apply=False,rehearsal_scope=None,empty_rehearsal=False,
                     memory_rehearsal_role=None,archive_history=None):
        result=[];added_parents={}
        target.parent.mkdir(parents=True,exist_ok=True) if apply else None
        missing=not target.exists()
        bootstrap_group=False
        if key=='history' and not missing:
            group_tables={'qq_group_turns','qq_group_batch_messages','qq_group_profiles'}
            if 'memory' in categories:
                group_tables|={'qq_group_memory_settings','qq_group_memories','qq_group_memory_origins'}
            with closing(connect(target)) as current:
                if not group_tables<=tables(current):
                    with closing(connect(source)) as saved:
                        bootstrap_group='qq_group_turns' in tables(saved)
        # Simulate this write on an isolated copy so dependent memory records see the
        # same parents in the preview as in the transaction that actually restores them.
        personal_memory=key.startswith('memory:') and 'memory' in categories
        simulate=not apply and (personal_memory or key=='history' and ('memory' in categories or bootstrap_group) and not missing)
        write=apply or simulate
        with closing(connect(source)) as src,closing(sqlite3.connect(':memory:' if simulate or missing and not apply else target,timeout=5)) as dst,dst:
            dst.row_factory=sqlite3.Row
            if simulate and not missing:
                with closing(connect(target)) as current:
                    if empty_rehearsal:
                        # Recreate the application-owned schema without copying any local data.
                        schema = current.execute("""SELECT sql FROM sqlite_master WHERE sql IS NOT NULL
                            AND type IN ('table','index') AND name NOT GLOB 'sqlite_*'
                            ORDER BY CASE type WHEN 'table' THEN 0 ELSE 1 END""").fetchall()
                        for statement in schema:
                            dst.execute(statement['sql'])
                    else:
                        current.backup(dst)
            if missing or personal_memory:
                from core.personal_memory import PersonalMemoryStore
                PersonalMemoryStore._schema(dst);dst.commit()
            peer_origins=archive_history is not None and key.startswith('memory:peer:')
            if peer_origins:
                from server.qq_peer_memory_maintenance import ensure_origin_schema
                ensure_origin_schema(dst)
            if write:dst.execute('BEGIN IMMEDIATE')
            if bootstrap_group:
                from server.qq_group_profiles import QQGroupProfiles
                from server.qq_groups import QQGroupStore
                QQGroupStore.ensure_schema(dst)
                QQGroupProfiles.ensure_schema(dst)
                if 'memory' in categories:
                    from server.qq_group_memory import QQGroupMemory
                    QQGroupMemory.ensure_schema(dst)
            source_tables=tables(src)
            target_tables=tables(dst)
            chosen=self.selected(key,categories)&source_tables&target_tables
            project_attempts = 'qq_character_projects' in chosen and {'next_read', 'read_run_id'} <= {
                column['name'] for column in src.execute('PRAGMA table_info(qq_character_projects)')}
            ordered=[*HISTORY,*MEMORY,*PERSONAL_MEMORY]
            for table in ordered:
                if table not in chosen:continue
                metadata=dst.execute('PRAGMA table_info('+quote(table)+')').fetchall()
                source_columns={row['name'] for row in src.execute('PRAGMA table_info('+quote(table)+')')}
                columns=[row['name'] for row in metadata if row['name'] in source_columns]
                pk=[row['name'] for row in sorted(metadata,key=lambda r:r['pk']) if row['pk']]
                if not pk or not set(pk)<=set(columns):raise ValueError('备份资料表缺少主键')
                stats={'table':table,'new':0,'kept':0,'skipped':0};inserted=set();pending=[];changed_scopes=set()
                archived_batches={}
                rows=src.execute('SELECT '+','.join(map(quote,columns))+' FROM '+quote(table)).fetchall()
                if len(rows)>50000:raise ValueError('单表超过50000条，无法在面板恢复')
                for row in rows:
                    row=dict(row);where=' AND '.join(quote(k)+'=?' for k in pk)
                    existing=dst.execute('SELECT 1 FROM '+quote(table)+' WHERE '+where,[row[k] for k in pk]).fetchone()
                    if existing:stats['kept']+=1;continue
                    if table in CHILDREN:
                        field,parent=CHILDREN[table]
                        parent_id=row[field]
                        if parent_id not in added_parents.get(parent,set()):
                            if table in BATCH_SCOPES and parent_id not in archived_batches:
                                archived_batches[parent_id]=matches_archived_batch(src,dst,table,parent,parent_id)
                            if not archived_batches.get(parent_id):stats['skipped']+=1;continue
                    if table=='qq_reading_runs':
                        if row.get('scope') and CHARACTER_PROJECT_TABLE in target_tables and project_reading_withdrawn(dst, row):
                            stats['skipped'] += 1; continue
                        if row.get('state')!='saved':
                            from server.qq_character_projects import archived_project_attempt
                            if not project_attempts or not archived_project_attempt(src,row):
                                stats['skipped']+=1;continue
                            row.update(model_claimed=0, impression='', original='', knowledge='', sources='[]')
                        from server.qq_reading import recorded_subscription_query
                        topic=recorded_subscription_query(src,row,
                            interest_ledger={'qq_interest_reads','qq_interest_items'}<=source_tables)
                        row.update(restored_at=time.time(),reading_mood_at=0,subscription_query=topic)
                    if table=='qq_video_memories':
                        row['restored_at']=time.time()
                    if table in PERSONAL_MEMORY:
                        counterpart = 'memory_notes' if table=='memory_note_deletions' else 'memory_note_deletions'
                        if dst.execute(f'SELECT 1 FROM {counterpart} WHERE id=? AND character_id=?',
                                       (row['id'],row['character_id'])).fetchone():
                            stats['skipped']+=1;continue
                    if table=='memory_notes':
                        from core.personal_memory import MAX_ENTRIES
                        same=[r for r in dst.execute('SELECT text FROM memory_notes WHERE character_id=?',(row['character_id'],))]
                        same+=[r for r in pending if r['character_id']==row['character_id']]
                        if any(r['text']==row['text'] for r in same):stats['kept']+=1;continue
                        if len(same)>=MAX_ENTRIES:stats['skipped']+=1;continue
                    if table=='qq_group_memories':
                        scope=tuple(row[k] for k in ('bot_id','group_id','character_id'))
                        same=[dict(r) for r in dst.execute('SELECT user_id,text FROM qq_group_memories WHERE bot_id=? AND group_id=? AND character_id=?',scope)]
                        same+=[r for r in pending if tuple(r[k] for k in ('bot_id','group_id','character_id'))==scope]
                        if any(r['user_id']==row['user_id'] and r['text']==row['text'] for r in same):stats['kept']+=1;continue
                        if len(same)>=80 or sum(r['user_id']==row['user_id'] for r in same)>=10:stats['skipped']+=1;continue
                    if table in ('qq_turns','qq_group_turns'):
                        row['restored_at']=time.time()
                        if row.get('state') in ('generating','generated','held','sending'):
                            row.update(state='cancelled',error='restored_without_sending')
                        if 'voice_state' in row and row['voice_state'] in ('preparing','ready','sending'):
                            row.update(voice_state='cancelled',voice_error='恢复记录不发送语音')
                    if write:
                        keys=list(row)
                        changed=dst.execute('INSERT OR IGNORE INTO '+quote(table)+'('+','.join(map(quote,keys))+') VALUES ('+','.join('?' for _ in keys)+')',[row[k] for k in keys]).rowcount
                        if not changed:stats['kept']+=1;continue
                    else:
                        # Unique intake/source keys are authority-owned, not just the random row ID.
                        unique=[list(dst.execute('PRAGMA index_info('+quote(idx['name'])+')')) for idx in dst.execute('PRAGMA index_list('+quote(table)+')') if idx['unique']]
                        conflict=False
                        for index in unique:
                            fields=[r['name'] for r in index]
                            if fields and all(k in row and row[k] is not None for k in fields):
                                clause=' AND '.join(quote(k)+'=?' for k in fields)
                                if dst.execute('SELECT 1 FROM '+quote(table)+' WHERE '+clause,[row[k] for k in fields]).fetchone():conflict=True;break
                        if conflict:stats['kept']+=1;continue
                        pending.append(row)
                    stats['new']+=1
                    if 'id' in row:inserted.add(row['id'])
                    if table in PERSONAL_MEMORY:changed_scopes.add((row['character_id'],))
                    if table=='qq_group_memories':changed_scopes.add(tuple(row[k] for k in ('bot_id','group_id','character_id')))
                if write:
                    # Invalidate stale note editors while retaining current enable flags.
                    for scope in changed_scopes:
                        if table in PERSONAL_MEMORY:
                            dst.execute('''INSERT INTO memory_settings VALUES (?,0,1)
                                ON CONFLICT(character_id) DO UPDATE SET revision=revision+1''',scope)
                        elif table=='qq_group_memories':
                            dst.execute('''INSERT INTO qq_group_memory_settings VALUES (?,?,?,0,0,1)
                                ON CONFLICT(bot_id,group_id,character_id) DO UPDATE SET revision=revision+1''',scope)
                added_parents[table]=inserted;result.append(stats)
            if chosen.intersection(CONTINUITY):
                result.extend(merge_continuity(src,dst,chosen,source_tables,target_tables))
            if project_attempts and added_parents.get('qq_reading_runs'):
                unattached = prune_unattached_project_readings(src, dst, added_parents['qq_reading_runs'])
                readings = next(item for item in result if item['table'] == 'qq_reading_runs')
                readings['new'] -= unattached
                readings['skipped'] += unattached
            if memory_rehearsal_role is not None:
                from server.qq_continuity_rehearsal import personal_note_report
            if peer_origins:
                from server.qq_backup_continuity import merge_peer_note_origins

                bot, peer = key.removeprefix('memory:peer:').split('-')
                history_path = self.target('history')
                live = closing(connect(history_path)) if history_path.is_file() and not empty_rehearsal else nullcontext(None)
                with closing(connect(archive_history)) as original, live as current:
                    result.append(merge_peer_note_origins(src,dst,original,current,bot,peer))
                    if memory_rehearsal_role is not None and {'qq_turns', 'qq_episode_exclusions'}<=tables(original):
                        scope = ('private', bot, peer, memory_rehearsal_role)
                        return personal_note_report(src, dst, memory_rehearsal_role,
                            source_history=original, local_history=current, scope=scope)
            if rehearsal_scope is not None:
                from server.qq_continuity_rehearsal import continuity_report
                return continuity_report(src, dst, rehearsal_scope)
            if memory_rehearsal_role is not None:
                return personal_note_report(src, dst, memory_rehearsal_role)
        return result

    def rehearse(self, ident, selection, mode='current'):
        from llm.character_prompts import validate_character_id
        from server.qq_channel import read_config
        from server.qq_continuity_rehearsal import HISTORY_CHECKS, available_scopes, compare_check
        from server.qq_episodes import scope_key

        if mode not in ('current', 'empty') or (mode == 'empty' and selection is None):
            raise ValueError('连续性验收方式无效')
        manifest, directory = self.load(ident, verify=True)
        resources = {entry['key']:directory / entry['file'] for entry in manifest['resources']}
        snapshot = resources.get('history')
        keys = ('bot_id', 'user_id', 'character_id')
        if selection is not None and (not isinstance(selection, dict) or set(selection) != set(keys)):
            raise ValueError('连续性验收范围无效')
        scope = scope_key('private', *(selection[key] for key in keys)) if selection is not None else None
        scopes = {}
        if snapshot:
            with closing(connect(snapshot)) as db:
                scopes = {tuple(item[key] for key in keys): item['updated_at'] for item in available_scopes(db)}
        for key, path in resources.items():
            if not key.startswith('memory:peer:'):
                continue
            bot, peer = key.removeprefix('memory:peer:').split('-')
            if scope and scope[1:3] != (bot, peer):
                continue
            with closing(connect(path)) as db:
                if 'memory_notes' not in tables(db):
                    continue
                for row in db.execute('SELECT character_id,max(updated_at) AS updated_at FROM memory_notes GROUP BY character_id'):
                    try:
                        role = validate_character_id(row['character_id'])
                    except ValueError:
                        continue
                    uid = (bot, peer, role)
                    scopes[uid] = max(row['updated_at'], scopes.get(uid, 0))
        if selection is None:
            ordered = sorted(scopes, key=lambda uid: (scopes[uid], uid), reverse=True)[:200]
            return {'scopes': [{**dict(zip(keys, uid)), 'updated_at': scopes[uid]} for uid in ordered]}
        if not scopes and snapshot is None:
            return {'state': 'no_history'}
        if scope[1:] not in scopes:
            raise HTTPException(404, '这份备份里没有这个私聊范围')
        target = self.target('history')
        if not target.is_file():
            return {'state': 'no_local_history'}
        if snapshot:
            report = self.compare_rows(snapshot, target, 'history', ['history', 'memory'],
                                       rehearsal_scope=scope, empty_rehearsal=mode == 'empty')
        else:
            report = {'scope': selection, 'memory': dict.fromkeys(('enabled', 'automatic', 'capture'), False),
                      'interaction_enabled': False, 'checks': [compare_check(kind, {}, {}) for kind in HISTORY_CHECKS]}
        bot, peer, role = scope[1:]
        key = f'memory:peer:{bot}-{peer}'
        peer_notes = resources.get(key)
        notes = (self.compare_rows(peer_notes, self.target(key), key, ['memory'],
                                   empty_rehearsal=mode == 'empty', memory_rehearsal_role=role,
                                   archive_history=snapshot) if peer_notes else
                 {'enabled': False, 'check': compare_check('private_note', {}, {})})
        report['checks'].append(notes['check'])
        config = read_config(self.config_path)
        readiness = {'role': self.service.character_id(bot, peer), 'allowlisted': peer in config['allowed_users'],
                     'enabled': config['enabled'], 'paused': self.service.store.peer_control(bot, peer)['paused']}
        return {'state': 'ready', 'mode': mode, 'role_card': self.rehearsal_role_card(manifest, directory, role),
                'private_notes_enabled': notes['enabled'], 'current_conversation': readiness, **report}

    def rehearsal_role_card(self, manifest, directory, role):
        from core.character_profiles import CharacterLoadError, read_character_document
        from llm.character_prompts import DEFAULT_CHARACTER_ID, NAME_KEYS, parse_character_document

        if role == DEFAULT_CHARACTER_ID:
            return {'state': 'bundled'}
        key = 'card:' + role
        archived = next((entry for entry in manifest['resources'] if entry['key'] == key), None)
        if archived is None:
            return {'state': 'not_archived'}
        try:
            saved_document = read_character_document(directory / archived['file'])
            saved = parse_character_document(role, saved_document)
        except (ValueError, OSError, CharacterLoadError):
            return {'state': 'invalid_backup'}
        target = self.target(key)
        if not target.is_file() and not target.is_symlink():
            return {'state': 'missing_here', 'name': saved.name}
        try:
            current_document = read_character_document(target)
            current = parse_character_document(role, current_document)
        except (ValueError, OSError, CharacterLoadError):
            return {'state': 'invalid_here', 'name': saved.name}
        changes = []
        if saved.persona != current.persona or saved_document.get('texts', {}) != current_document.get('texts', {}):
            changes.append('persona')
        if saved.voice_lines != current.voice_lines:
            changes.append('voice_lines')
        if (saved.name != current.name or saved.ui_names != current.ui_names
                or any(saved.values[key] != current.values[key] for key in NAME_KEYS)):
            changes.append('names')
        return {'state': 'different' if changes else 'aligned', 'name': saved.name, 'changes': changes}

    async def rehearse_answer(self, ident, selection, kind, index, evidence_key):
        import asyncio
        from llm import client
        from server.cooperative_delivery import load_consistent_json
        from server.qq_channel import read_config
        from server.qq_continuity_rehearsal import (ANSWER_CONTRACT, ANSWER_SCHEMA, CHECKS, evidence_quotes,
                                                      rehearsal_question)
        from server.qq_interaction import interaction_settings
        from server.qq_work_gate import run_while_idle

        if (kind not in CHECKS or type(index) is not int or not 0 <= index < 3 or selection is None
                or not isinstance(evidence_key, str) or not re.fullmatch(r'[a-f0-9]{64}', evidence_key)):
            raise ValueError('试答请选择一条已有记录')
        report = await asyncio.to_thread(self.rehearse, ident, selection)
        if report['state'] != 'ready':
            raise HTTPException(409, '请先完成此私聊的恢复演练')
        personal_note = kind == 'private_note'
        if not personal_note and not all(report['memory'][key] for key in ('enabled', 'capture')):
            raise HTTPException(409, '请先为这个私聊开启情景回忆和经历摘要')
        if kind == 'interaction_preference' and not report['interaction_enabled']:
            raise HTTPException(409, '请先开启这个私聊的相处偏好')
        bot, peer, role = (report['scope'][key] for key in ('bot_id', 'user_id', 'character_id'))
        scope = ('private', bot, peer, role)

        def check_current_scope():
            config = read_config(self.config_path)
            if peer not in config['allowed_users'] or self.service.character_id(bot, peer) != role:
                raise HTTPException(409, '请确认该好友仍在白名单，并绑定到要试答的角色')
            if personal_note:
                if not self.service.peer_memory(bot, peer).snapshot(role)['enabled']:
                    raise HTTPException(409, '请先为这个私聊开启独立记忆')
                return
            memory = self.service.episodes.settings(scope)
            if not memory['enabled'] or not memory['capture']:
                raise HTTPException(409, '此私聊的情景回忆设置已变化，请重新演练')
            if kind == 'interaction_preference':
                with closing(self.service.store.connect()) as db:
                    if not interaction_settings(db, scope)['enabled']:
                        raise HTTPException(409, '请先开启这个私聊的相处偏好')

        check_current_scope()
        check = next(item for item in report['checks'] if item['kind'] == kind)
        if index >= len(check['examples']) or check['examples'][index].get('evidence_key') != evidence_key:
            raise HTTPException(409, '这条记录的依据已变化，请重新演练')
        evidence = check['examples'][index]['evidence']
        if personal_note and not evidence['note_enabled']:
            raise HTTPException(409, '这条独立记忆没有启用')
        question = rehearsal_question(kind, evidence)
        provider = str(client.LLM_PROVIDER)
        model = client.configured_message_model(provider)
        content = json.dumps({'question': question, 'record': evidence}, ensure_ascii=False)
        persona = self.service.persona(role)
        async with self.service.lock.idle_opportunity() as interrupted:
            if interrupted is None:
                raise HTTPException(409, 'QQ 正在处理消息，请稍后试答')
            try:
                async with asyncio.timeout(30):
                    raw = await run_while_idle(interrupted, self.service.model_query(
                        [{'role': 'system', 'content': persona + ANSWER_CONTRACT}, {'role': 'user', 'content': content}],
                        scope=scope, feature='continuity_rehearsal', response_schema=ANSWER_SCHEMA))
            except TimeoutError as error:
                raise HTTPException(504, '这次模型试答超时了') from error
            if interrupted.is_set():
                raise HTTPException(409, 'QQ 有新消息，本次试答已让位')
            check_current_scope()
        result = load_consistent_json(raw)
        if (not isinstance(result, dict) or result.keys() != {'answer', 'quote'}
                or not isinstance(result['answer'], str) or not 1 <= len(result['answer'].strip()) <= 600
                or len(result['answer']) > 600):
            raise ValueError('试答未获得有效回复')
        quote = result['quote']
        confirmed = isinstance(quote, str) and 2 <= len(quote.strip()) <= 200 and any(
            quote in source for source in evidence_quotes(evidence))
        return {'state': 'answered', 'provider': provider, 'model': model, 'question': question,
                'persona_revision': digest(persona.encode('utf-8'))[:12],
                'answer': result['answer'].strip(), 'quote': quote if confirmed else None}

    def analyze(self,manifest,directory,categories,*,apply=False,resources=None):
        result=[]
        archived_history = next((directory / entry['file'] for entry in manifest['resources'] if entry['key']=='history'), None)
        for entry in manifest['resources'] if resources is None else resources:
            key=entry['key'];category=self.category(key);source=directory/entry['file'];target=self.target(key)
            if key=='history':
                if not {'history','memory'}&set(categories):continue
            elif category not in categories:continue
            item={'key':key,'new':0,'kept':0,'skipped':0}
            if key.startswith('version:'):
                data,value=self.version_data(source,key)
                if digest(data)!=entry['sha256']:raise VersionBackupError('人物卡历史备份内容已变化，请重新预览；本次未写入该文件。')
                item.update(character_id=value['character_id'],revision=value['revision'],captured_at=value['captured_at'],name=value['document']['names'].get('name',value['character_id']))
                if target.exists() or target.is_symlink():
                    item.update(kept=1,note='保留当前已有的同编号历史版本')
                    try:self.version_data(target,key)
                    except VersionBackupError:item['note']='当前同编号历史文件无法校验，保留现状，未覆盖；请先检查原文件'
                else:
                    item.update(new=1,note='只补回历史存档，当前使用的人设不变')
                    if apply and not self.publish_missing(target,data):item.update(new=0,kept=1,note='历史版本已存在，保留当前文件')
            elif key.startswith('card:'):
                from core.character_profiles import read_character_document
                from llm.character_prompts import parse_character_document
                try:parse_character_document(key[5:],read_character_document(source))
                except Exception:item['skipped']=1;item['note']='人物卡无效，未恢复';result.append(item);continue
                if target.exists():item['kept']=1;item['note']='保留当前同名卡'
                else:
                    item['new']=1
                    if apply:
                        if not self.publish_missing(target,source.read_bytes()):item.update(new=0,kept=1,note='资料已存在，保留当前人物卡')
            elif key=='preferences':
                values=json.loads(source.read_text(encoding='utf-8'));current=self.prefs()
                if set(values)!=PREFERENCES:raise ValueError('偏好备份字段无效')
                from server.qq_channel import read_config,write_config,validate_chat_settings,CHAT_DEFAULTS
                from server.qq_groups import group_settings
                cfg=read_config(self.config_path);cfg.update(values)
                validate_chat_settings({**CHAT_DEFAULTS,**cfg});group_settings(cfg)
                item['changes']=[{'field':key,'current':current[key],'backup':values[key]} for key in sorted(PREFERENCES) if current[key]!=values[key]]
                item['new']=len(item['changes'])
                if apply and item['new']:
                    write_config(self.config_path,cfg)
            else:
                item['tables']=self.compare_rows(source,target,key,categories,apply=apply,archive_history=archived_history)
                for stat in item['tables']:
                    for field in ('new','kept','skipped'):item[field]+=stat[field]
            result.append(item)
        return result

    def preview(self,ident,categories):
        from core.character_profiles import CharacterStore
        with CharacterStore.authoring_lock():return self._preview(ident,categories)

    def _preview(self,ident,categories):
        if not isinstance(categories,list) or not categories or len(set(categories))!=len(categories) or set(categories)-CATEGORIES:raise ValueError('请选有效恢复类别')
        manifest,directory=self.load(ident,verify=True)
        rows=self.analyze(manifest,directory,categories)
        now=time.time();self.plans={key:value for key,value in self.plans.items() if value['expires_at']>now}
        if len(self.plans)>=10:self.plans.pop(next(iter(self.plans)))
        token=uuid.uuid4().hex
        self.plans[token]={'id':ident,'categories':categories,'expires_at':now+300,'fingerprint':self.fingerprint(categories),
                           'source_fingerprint':digest((directory/'manifest.json').read_bytes())}
        return {'plan_token':token,'expires_at':now+300,'entries':rows,'has_changes':any(row['new'] for row in rows)}

    def restore(self,token):
        from core.character_profiles import CharacterStore
        with CharacterStore.authoring_lock():return self._restore(token)

    def _restore(self,token):
        plan=self.plans.pop(token,None) if isinstance(token,str) else None
        if not plan or plan['expires_at']<=time.time():raise HTTPException(409,'预览已过期，请重新预览')
        if self.fingerprint(plan['categories'])!=plan['fingerprint']:raise HTTPException(409,'当前资料已变化，请重新预览；本次未恢复')
        manifest,directory=self.load(plan['id'],verify=True)
        if digest((directory/'manifest.json').read_bytes())!=plan['source_fingerprint']:
            raise HTTPException(409,'备份内容已变化，请重新预览；本次未恢复')
        if not any(row['new'] for row in self.analyze(manifest,directory,plan['categories'])):
            return {'state':'no_changes','entries':[],'before_backup':None}
        before=self.create(uuid.uuid4().hex,purpose='before_restore')
        result={'state':'completed','before_backup':before['id'],'entries':[]}
        # Each DB is transactional. On a component error, stop and report partial work.
        for entry in manifest['resources']:
            try:result['entries']+=self.analyze(manifest,directory,plan['categories'],apply=True,resources=(entry,))
            except (ValueError,OSError,sqlite3.Error):
                result.update(state='partial',failed_key=entry['key'],error='这一项恢复失败，后续已停止；恢复前备份已保留');break
        try:(self.root/('result_'+uuid.uuid4().hex+'.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        except OSError:result['warning']='资料已按上方结果处理，但操作记录未能写入磁盘；恢复前备份仍保留'
        return result


def register_backup_routes(app,*,authorize,config_path,memory=None):
    holder={}
    def owned(service):
        if 'center' not in holder:holder['center']=QQBackupCenter(service,config_path,shared_memory=memory.path if memory is not None else None)
        return holder['center']

    def center(request):
        _,service=authorize(request,administration=True,allow_paused=True)
        return owned(service),service

    @app.post('/qq/backups/tick')
    async def scheduled(request:Request):
        _,service=authorize(request,allow_paused=True)
        body=await request.body()
        if len(body)>1024:raise HTTPException(413,'定期备份检查过长')
        if body not in (b'{}',b''):raise HTTPException(400,'定期备份检查不接受参数')
        if service.lock.locked():return {'state':'busy'}
        from server.qq_reading import desktop_idle
        async with service.lock:
            if not await desktop_idle():return {'state':'busy'}
            return owned(service).scheduled_tick()

    @app.get('/qq/backups')
    async def listing(request:Request):
        backup,_=center(request)
        if request.query_params:raise HTTPException(400,'备份列表不接受路径参数')
        return backup.listing()

    @app.post('/qq/backups')
    async def action(request:Request):
        backup,service=center(request)
        if len(await request.body())>4096:raise HTTPException(413,'备份请求过长')
        if service.lock.locked():raise HTTPException(409,'QQ正在处理回复，请完成后再操作备份')
        try:
            value=await request.json()
            if (set(value) in ({'operation','id','scope'},{'operation','id','scope','mode'})
                    and value['operation']=='rehearse'):
                import asyncio
                return await asyncio.to_thread(backup.rehearse,value['id'],value['scope'],value.get('mode','current'))
            if set(value)=={'operation','id','scope','kind','index','evidence_key'} and value['operation']=='rehearse_answer':
                return await backup.rehearse_answer(value['id'],value['scope'],value['kind'],value['index'],value['evidence_key'])
            async with service.lock:
                if set(value)=={'operation','request_key'} and value['operation']=='create':return backup.create(value['request_key'])
                if set(value)=={'operation','enabled','interval_days','revision'} and value['operation']=='schedule':
                    return backup.configure_schedule(value['enabled'],value['interval_days'],value['revision'])
                if set(value)=={'operation','id','categories'} and value['operation']=='preview':return backup.preview(value['id'],value['categories'])
                if set(value)=={'operation','plan_token'} and value['operation']=='restore':return backup.restore(value['plan_token'])
                raise ValueError('备份操作参数无效')
        except VersionBackupError as error:
            raise HTTPException(400,str(error)) from error
        except (ValueError,TypeError,KeyError,OSError,sqlite3.Error) as error:
            raise HTTPException(400,'备份操作未完成，请检查本机资料或重新预览') from error
