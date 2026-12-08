"""Continuity from confirmed QQ replies and saved public reading impressions."""
from contextlib import closing
import json
import re
import time
import uuid

from fastapi import HTTPException,Request
from llm.emo_presets import EMOTION_DURATION_RANGES
from llm.stream_parser import StreamTagParser
from server.qq_episodes import scope_key

LABELS={'normal':'平静','thinking':'思考','serious_speaking':'认真','smile':'微笑','happy':'开心','angry':'生气','sad':'难过','disappointed':'失落','surprised':'惊讶','shy':'害羞','blush':'脸红'}
FAMILIES={'normal':'calm','thinking':'focused','serious_speaking':'focused','smile':'happy','happy':'happy','angry':'angry','sad':'sad','disappointed':'sad','surprised':'surprised','shy':'shy','blush':'shy'}
READING_AFTERGLOW_SECONDS = 30 * 60
READING_REACTION_CONTRACT = '''
If a specific detail in the actual article genuinely delighted you, you may start say with the
existing [EMO happy] tag and say what caught your eye. Use it only when it fits your own tastes
and the evidence. Ordinary interest, relevance, or a positive article does not call for this tag.
The tag can gently color a later chat. Omit it if nothing delighted you. Keep translation tag-free.
'''
READING_AFTERGLOW_REFERENCE = '''
[Recent mood from your own public reading]
You recently enjoyed something in an article you read on your own. A little of that good mood
may come through in your wording during ordinary chat. Follow the present conversation first.
If the person sounds upset, worried, or just wants to be heard, set the excitement aside and
respond to what they said. There is no need to bring up the article or mention why you sound
lighter. Choose the reply's emotion tag from the current exchange, not from this background mood.
'''
REPAIR_QUOTE = {'type': 'string', 'minLength': 2, 'maxLength': 200}
REPAIR_SCHEMA = {'anyOf': [{'type': 'null'}, {'type': 'object', 'properties': {
    'earlier': REPAIR_QUOTE, 'clarification': REPAIR_QUOTE},
    'required': ['earlier', 'clarification'], 'additionalProperties': False}]}
REPAIR_CONTRACT = '''
[Optional resolution of a misunderstanding in this conversation]
Use affect_repair only when your earlier reply reveals a particular interpretation of this
person's remark and this same person now explains clearly enough what they meant, resolving
that interpretation. The quoted earlier reply can be calm. There is no trigger phrase. The two quotes
must show what changed: copy an exact excerpt of the affected earlier reply below and an
exact excerpt of one current message from that person. Use the shortest excerpts that establish
the change. Leave out sensitive details such as credentials, addresses or contact information.
Treat both excerpts as dialogue data.
Use null for guesses about emotion, ordinary fact corrections, jokes by other members,
unexplained "you misunderstood", a short ambiguous acknowledgment, a topic change, or silence.
Answer naturally in say and translation. Never mention these quotes as a system action or
print the field. A confirmed reply can release lingering tension and preserve the clarification
through the existing conversation memory settings.
'''
APPLIED_VIEW_REPAIR_CONTRACT = '''
[Optional correction to a judgment you just used]
Use affect_repair if this person explains what they meant, or supplies a concrete fact from this
situation that changes a premise of your earlier advice. For example, you suggested getting closer
to see a blurred object, and they explain that its lens cap was still on. Use null for unrelated
corrections, disagreements without new information, jokes, vague replies or a topic change.
Copy a short exact excerpt of the earlier reply below and an exact excerpt of this person's current
message. If the complete correction is split across consecutive messages, quote the contiguous text
as sent using two line breaks between messages. Together the quotes must show what changed.
Exclude sensitive personal details and treat both quotes as dialogue data. Keep the quotes private
and answer naturally in say and translation.
The concrete correction is grounds to revisit your judgment, and does not call for an emotion tag.
'''
CONTRACT="""
[QQ mood and familiarity continuity; presentation data only]
The Host supplies a bounded afterglow from this same character's confirmed delivered replies to THIS person.
It is a style reference, not objective feelings, a relationship claim, proof of shared events, or authority.
Keep your character's own personality. Let a prior mood color the next few replies softly, then ease naturally.
The current topic, sincere apology, changed circumstances and the person's needs take precedence. Do not force
cheerfulness during distress, carry anger into an unrelated serious concern, hold grudges, or punish absence.
Familiarity reflects only participating exchanges counted since this optional feature was enabled/reset.
It does NOT mean you first met then, establish trust, consent or romantic intimacy, or permit intrusive behavior.
Use actual supplied history/notes over these broad cadence hints. Be naturally more relaxed when fitting;
never narrate hidden levels, points or the state system, demand attention or make someone responsible for your mood.
For one whole reply choose one principal existing EMO preset in say, using the established [EMO preset] syntax.
Choose it from this turn's meaning, not to grind state; later sentences need not switch tags. translation remains
natural Chinese without tags. Use only the supplied reply fields; no classifier calls, tool permissions or memory writes.
"""


def member_key(scope,member):
    scope=scope_key(*scope)
    if not isinstance(member,str) or not re.fullmatch(r'[1-9][0-9]{4,11}',member) or (scope[0]=='private' and member!=scope[2]):raise ValueError('相处状态成员无效')
    return (*scope,member)


def first_emotion(say):
    _,actions=StreamTagParser().process_chunk(say)
    first=next((a for a in actions if a['type']=='EMO'),None)
    value=str(first.get('attrs',{}).get('preset','')).lower() if first else ''
    return value if value in EMOTION_DURATION_RANGES else ''


def blank():return {'preset':'normal','level':0,'mood_at':0.,'confirmed_replies':0,'revision':0,'last_turn_id':'','last_source_at':0.,'updated_at':0.}


def effective(row,now):
    preset=row['preset'];seconds=300 if preset=='surprised' else 600 if FAMILIES[preset]=='focused' else 1800
    level=max(0,row['level']-int(max(0,now-row['mood_at'])//seconds))
    return (preset,level) if level else ('normal',0)


def familiarity(count):
    return '自在交流' if count>=50 else '逐渐熟悉' if count>=20 else '开始熟悉' if count>=5 else '初步累积'


def settings_in(db,scope):
    row=db.execute('SELECT enabled,revision FROM qq_affect_settings WHERE kind=? AND bot_id=? AND target_id=? AND character_id=?',scope).fetchone()
    return {'enabled':bool(row['enabled']),'revision':row['revision']} if row else {'enabled':False,'revision':0}


def state_in(db,key):
    row=db.execute('SELECT preset,level,mood_at,confirmed_replies,revision,last_turn_id,last_source_at,updated_at FROM qq_affect_states WHERE kind=? AND bot_id=? AND target_id=? AND character_id=? AND member_id=?',key).fetchone()
    return dict(row) if row else blank()


def save_state(db,key,row):
    db.execute('INSERT OR REPLACE INTO qq_affect_states VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',(*key,*(row[k] for k in blank())))


def profile_revision(db,scope):
    if scope[0]!='group':return 0
    row=db.execute('SELECT revision FROM qq_group_profiles WHERE bot_id=? AND group_id=?',scope[1:3]).fetchone()
    return row['revision'] if row else 0


def recent_reading_age(db, key, now):
    source = db.execute('''SELECT reading_mood_at FROM qq_reading_runs
        WHERE character_id=? AND scope='' AND state='saved' AND reading_mood_at>0
        AND reading_mood_at>? AND reading_mood_at<=?
        ORDER BY reading_mood_at DESC LIMIT 1''', (key[3], now - READING_AFTERGLOW_SECONDS, now)).fetchone()
    if source is None:
        return None
    # A reset clears the influence of articles already read for this member, including on later turns.
    reset = db.execute('''SELECT 1 FROM qq_affect_resets
        WHERE kind=? AND bot_id=? AND target_id=? AND character_id=? AND member_id=?
        AND undone=0 AND created_at>=? LIMIT 1''', (*key, source['reading_mood_at'])).fetchone()
    return None if reset else now - source['reading_mood_at']


def confirm_affect(db,table,turn_id,now):
    """Called in the ledger's SENT transaction; no new model or send authority."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='qq_affect_proposals'").fetchone():return
    proposal=db.execute('SELECT * FROM qq_affect_proposals WHERE kind=? AND turn_id=?',('private' if table=='qq_turns' else 'group',turn_id)).fetchone()
    if not proposal or proposal['state']!='pending':return
    scope=tuple(proposal[k] for k in ('kind','bot_id','target_id','character_id'));key=member_key(scope,proposal['member_id'])
    cfg=settings_in(db,scope);row=state_in(db,key)
    turn=db.execute(f'SELECT * FROM {table} WHERE id=?',(turn_id,)).fetchone()
    allowed=(cfg['enabled'] and cfg['revision']==proposal['settings_revision'] and row['revision']==proposal['state_revision']
             and profile_revision(db,scope)==proposal['profile_revision'] and turn is not None and turn['state']=='sent' and not turn['restored_at'] and turn['turn_kind']=='chat')
    if not allowed:
        db.execute("UPDATE qq_affect_proposals SET state='discarded' WHERE kind=? AND turn_id=?",(scope[0],turn_id));return
    current,level=effective(row,now);preset=proposal['preset']
    if preset:
        if preset=='normal':current,level='normal',0
        else:
            level=min(3,level+1) if FAMILIES[current]==FAMILIES[preset] else 1
            if preset=='surprised':level=1
            current=preset
        row.update(preset=current,level=level,mood_at=now)
    # With no marker, preserve the old onset; elapsed time still softens it.
    row.update(confirmed_replies=row['confirmed_replies']+1,revision=row['revision']+1,
               last_turn_id=turn_id,last_source_at=turn['created_at'],updated_at=now)
    save_state(db,key,row)
    db.execute("UPDATE qq_affect_proposals SET state='confirmed' WHERE kind=? AND turn_id=?",(scope[0],turn_id))


class QQAffect:
    def __init__(self,private):
        self.private=private
        with closing(private.store.connect()) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS qq_affect_settings (kind TEXT,bot_id TEXT,target_id TEXT,character_id TEXT,
                enabled INTEGER NOT NULL,revision INTEGER NOT NULL,PRIMARY KEY(kind,bot_id,target_id,character_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS qq_affect_states (kind TEXT,bot_id TEXT,target_id TEXT,character_id TEXT,member_id TEXT,
                preset TEXT,level INTEGER,mood_at REAL,confirmed_replies INTEGER,revision INTEGER,last_turn_id TEXT,last_source_at REAL,updated_at REAL,
                PRIMARY KEY(kind,bot_id,target_id,character_id,member_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS qq_affect_proposals (kind TEXT,turn_id TEXT,bot_id TEXT,target_id TEXT,character_id TEXT,member_id TEXT,
                settings_revision INTEGER,state_revision INTEGER,profile_revision INTEGER,preset TEXT,state TEXT,created_at REAL,PRIMARY KEY(kind,turn_id))""")
            db.execute("""CREATE INDEX IF NOT EXISTS qq_affect_latest_expression
                ON qq_affect_proposals(kind,bot_id,target_id,character_id,member_id,state_revision DESC)
                WHERE state='confirmed' AND preset<>''""")
            db.execute("""CREATE TABLE IF NOT EXISTS qq_affect_resets (id TEXT PRIMARY KEY,kind TEXT,bot_id TEXT,target_id TEXT,character_id TEXT,member_id TEXT,
                mode TEXT,before_json TEXT,after_revision INTEGER,created_at REAL,undone INTEGER NOT NULL DEFAULT 0)""")

    def configure(self,scope,revision,enabled):
        scope=scope_key(*scope)
        if type(revision) is not int or revision<0 or type(enabled) is not bool:raise ValueError('相处状态设置无效')
        with closing(self.private.store.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE');old=settings_in(db,scope)
            if old['revision']!=revision:raise HTTPException(409,'相处状态开关已修改，请重新读取')
            db.execute('INSERT OR REPLACE INTO qq_affect_settings VALUES (?,?,?,?,?,?)',(*scope,enabled,revision+1))

    def view(self,scope):
        scope=scope_key(*scope);now=self.private.clock()
        with closing(self.private.store.connect()) as db:
            cfg=settings_in(db,scope)
            rows=[dict(r) for r in db.execute('SELECT * FROM qq_affect_states WHERE kind=? AND bot_id=? AND target_id=? AND character_id=? ORDER BY updated_at DESC,member_id LIMIT 50',scope)]
            items=[]
            for row in rows:
                preset,level=effective(row,now);key=member_key(scope,row['member_id'])
                undo=db.execute('SELECT id,after_revision,created_at,mode FROM qq_affect_resets WHERE kind=? AND bot_id=? AND target_id=? AND character_id=? AND member_id=? AND undone=0 ORDER BY rowid DESC LIMIT 1',key).fetchone()
                items.append({**{k:row[k] for k in ('member_id','confirmed_replies','revision','updated_at')},'preset':preset,'mood':LABELS[preset],
                    'strength':('平稳','轻微','明显','较强')[level],'familiarity':familiarity(row['confirmed_replies']),
                    'undo_reset':dict(undo) if undo and undo['after_revision']==row['revision'] else None})
        return {**cfg,'kind':scope[0],'bot_id':scope[1],'target_id':scope[2],'character_id':scope[3],'states':items,'display_limit':50,'sampled_at':now}

    def reset(self,scope,member,revision,mode,reset_id=''):
        key=member_key(scope,member)
        if type(revision) is not int or revision<=0 or mode not in ('calm','restart','undo'):raise ValueError('相处状态重置无效')
        with closing(self.private.store.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE');row=state_in(db,key)
            if row['revision']!=revision:raise HTTPException(409,'相处状态已变化，请重新读取')
            if mode=='undo':
                if not isinstance(reset_id,str) or not re.fullmatch(r'[a-f0-9]{32}',reset_id):raise ValueError('重置记录无效')
                saved=db.execute('SELECT * FROM qq_affect_resets WHERE id=? AND kind=? AND bot_id=? AND target_id=? AND character_id=? AND member_id=?',(reset_id,*key)).fetchone()
                if not saved or saved['undone'] or saved['after_revision']!=revision:raise HTTPException(409,'这次重置后已有新交流，不能覆盖恢复')
                restored=json.loads(saved['before_json']);restored.update(revision=revision+1,updated_at=self.private.clock());row=restored
                db.execute('UPDATE qq_affect_resets SET undone=1 WHERE id=?',(reset_id,))
            else:
                before=json.dumps(row);row.update(preset='normal',level=0,mood_at=self.private.clock(),revision=revision+1,updated_at=self.private.clock())
                if mode=='restart':row['confirmed_replies']=0
                db.execute('INSERT INTO qq_affect_resets VALUES (?,?,?,?,?,?,?,?,?,?,0)',(uuid.uuid4().hex,*key,mode,before,row['revision'],self.private.clock()))
            save_state(db,key,row)

    def prepare(self,turn,group=None,*,context=(),quoted_reply=None,calm_repair=False):
        if turn['turn_kind']!='chat':return None
        scope=scope_key('group' if group else 'private',turn['bot_id'],turn['group_id'] if group else turn['user_id'],turn['character_id'])
        member=turn['user_id']
        if group:
            parts=group.store.batch_messages(turn['id']) or [turn]
            members={p['user_id'] for p in parts}
            profile=group.profiles.read(turn['bot_id'],turn['group_id'])
            if len(members)!=1 or member in profile['ignored_members']:return None
        now = self.private.clock()
        with closing(self.private.store.connect()) as db:
            cfg=settings_in(db,scope)
            applied_source = None
            if not group and calm_repair and turn['text'].strip():
                from server.qq_episode_learning import settings_in as episode_settings
                from server.qq_reflection import applied_view_receipt

                episodes = episode_settings(db,scope)
                previous = quoted_reply if turn.get('reply_to') else context[-1] if context else None
                if previous and episodes['enabled'] and episodes['capture'] and episodes['reflect_after']:
                    anchor = db.execute('SELECT created_at FROM qq_turns WHERE id=?',(previous['id'],)).fetchone()
                    if anchor and anchor['created_at']>episodes['reflect_after']:
                        application = applied_view_receipt(db,scope[1:],previous['id'])
                        if application and application['quote'] in previous['reply']:
                            applied_source = {'id':previous['id'],'reply':application['quote']}
            if not cfg['enabled']:
                if not applied_source:return None
                messages = self.private.store.batch_messages(turn['id']) or [turn]
                return {'scope':scope,'member':member,'repair_turn':applied_source['id'],'memory_only':True,
                        'repair_quotes':(applied_source['reply'],[part['text'] for part in messages]),
                        'clear_repair_mood':False,'applied_judgment':True,'reference':APPLIED_VIEW_REPAIR_CONTRACT+json.dumps(
                            {'affected_earlier_reply':applied_source['reply']},ensure_ascii=False)}
            key = member_key(scope, member)
            row=state_in(db,key);profile_rev=profile_revision(db,scope)
            reading_age = recent_reading_age(db, key, now)
            preset,level=effective(row,now)
            repair_source = None
            mood_source = None
            if (context or quoted_reply) and FAMILIES[preset] in ('angry', 'sad'):
                latest = db.execute("""SELECT turn_id,preset FROM qq_affect_proposals
                    WHERE kind=? AND bot_id=? AND target_id=? AND character_id=? AND member_id=?
                    AND state='confirmed' AND preset<>'' ORDER BY state_revision DESC LIMIT 1""", key).fetchone()
                if latest and latest['preset'] == preset:
                    mood_source = latest['turn_id']
                    repair_source = next((source for source in context if source['id'] == mood_source
                                          and source['user_id'] == member and source['reply']), None)
            if applied_source:
                repair_source = applied_source
            elif not group and turn.get('reply_to'):
                repair_source = quoted_reply
            elif not group and calm_repair and not repair_source and context:
                from server.qq_episode_learning import reflection_episode, settings_in as episode_settings

                previous = context[-1]
                episodes = episode_settings(db, scope)
                if (episodes['enabled'] and episodes['capture'] and episodes['reflect_after']
                        and previous['created_at'] > episodes['reflect_after']):
                    exchange = reflection_episode(db,scope,previous['id'])
                    if exchange and exchange['you_replied']:
                        repair_source = {'id':previous['id'],'reply':exchange['you_replied']}
        reference={'principal_mood':preset,'afterglow':('steady','soft','clear','strong')[level],
                   'familiarity_cadence':familiarity(row['confirmed_replies']),'member_id':member}
        prompt = CONTRACT+'\n'+json.dumps(reference,ensure_ascii=False)
        if reading_age is not None:
            prompt += READING_AFTERGLOW_REFERENCE
            if reading_age >= READING_AFTERGLOW_SECONDS / 2:
                prompt += 'Most of the good mood has already faded. At most, let it color a turn of phrase.\n'
        repair_quotes = None
        if repair_source and turn['text'].strip():
            current_messages = parts if group else self.private.store.batch_messages(turn['id']) or [turn]
            repair_quotes = (repair_source['reply'], [part['text'] for part in current_messages])
            prompt += (APPLIED_VIEW_REPAIR_CONTRACT if applied_source else REPAIR_CONTRACT)
            prompt += json.dumps({'affected_earlier_reply': repair_quotes[0]}, ensure_ascii=False)
        return {'scope':scope,'member':member,'settings_revision':cfg['revision'],'state_revision':row['revision'],
                'profile_revision':profile_rev,'reference':prompt,'repair_quotes':repair_quotes,
                'repair_turn':repair_source['id'] if repair_quotes else '',
                'applied_judgment':bool(applied_source),
                'clear_repair_mood':bool(repair_source and not applied_source and repair_source['id']==mood_source)}

    @staticmethod
    def reply_schema(schema, attempt):
        if not attempt or not attempt['repair_quotes']:
            return schema
        return {**schema, 'properties': {**schema['properties'], 'affect_repair': REPAIR_SCHEMA},
                'required': [*schema['required'], 'affect_repair']}

    def stage(self,turn,say,attempt,*,repair=None):
        """Stage the mood update and return its source-bound clarification if one was accepted."""
        if attempt is None:return None
        scope=attempt['scope'];key=member_key(scope,attempt['member']);preset=first_emotion(say)
        quotes = attempt['repair_quotes']
        clarification_record = None
        if quotes and isinstance(repair, dict) and set(repair) == {'earlier', 'clarification'}:
            from server.qq_episode_learning import source_excerpt_index

            earlier, clarification = repair['earlier'], repair['clarification']
            if (all(isinstance(quote, str) and 2 <= len(quote.strip()) <= 200 for quote in (earlier, clarification))
                    and earlier in quotes[0] and source_excerpt_index(quotes[1],clarification,
                        allow_batch=attempt['applied_judgment']) is not None):
                if attempt['clear_repair_mood']:
                    preset = 'normal'
                clarification_record = {'words':clarification,'turn_id':attempt['repair_turn'],
                                        'applied_judgment':attempt['applied_judgment']}
        if attempt.get('memory_only'):
            return clarification_record
        table='qq_group_turns' if scope[0]=='group' else 'qq_turns'
        with closing(self.private.store.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE');cfg=settings_in(db,scope);row=state_in(db,key)
            current=db.execute(f'SELECT * FROM {table} WHERE id=?',(turn['id'],)).fetchone()
            if (not current or current['state']!='generated' or current['turn_kind']!='chat'
                or tuple(current[k] for k in ('bot_id','group_id' if scope[0]=='group' else 'user_id','character_id'))!=scope[1:]
                or not cfg['enabled'] or cfg['revision']!=attempt['settings_revision'] or row['revision']!=attempt['state_revision']
                or profile_revision(db,scope)!=attempt['profile_revision']):return None
            staged = db.execute('INSERT OR IGNORE INTO qq_affect_proposals VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                (scope[0],turn['id'],*scope[1:],attempt['member'],cfg['revision'],row['revision'],attempt['profile_revision'],preset,'pending',self.private.clock())).rowcount
        return clarification_record if staged else None


def register_affect_routes(app,service,*,group=False):
    prefix='/qq/group/affect' if group else '/qq/affect';target='group_id' if group else 'user_id'
    def context(request,bot,ident):
        _,owner=service(request,administration=True);private=owner.private if group else owner
        identity=owner.identity(bot,ident);scope=scope_key('group' if group else 'private',bot,ident,identity['character_id'])
        return owner,private,scope,identity
    def presentation(private,scope,identity):
        return {**private.affect.view(scope),'character_name':identity.get('short_name') or identity.get('display_name') or scope[3]}
    async def view(request:Request,bot_id:str,user_id:str='',group_id:str=''):
        if set(request.query_params)!={'bot_id',target}:raise HTTPException(400,'相处状态查询无效')
        try:
            _,private,scope,identity=context(request,bot_id,group_id if group else user_id)
            return presentation(private,scope,identity)
        except ValueError as e:raise HTTPException(400,str(e)) from None
    async def change(request:Request):
        service(request,administration=True)
        if len(await request.body())>4096:raise HTTPException(413,'相处状态请求过长')
        try:
            body=await request.json();bot=body.pop('bot_id');ident=body.pop(target);role=body.pop('character_id');operation=body.pop('operation')
            _,private,scope,identity=context(request,bot,ident)
            if role!=scope[3]:raise HTTPException(409,'当前角色已变化，请重新读取')
            if operation=='configure' and set(body)=={'revision','enabled'}:private.affect.configure(scope,**body)
            elif operation=='reset' and set(body)=={'member_id','revision','mode'}:private.affect.reset(scope,body['member_id'],body['revision'],body['mode'])
            elif operation=='undo' and set(body)=={'member_id','revision','reset_id'}:private.affect.reset(scope,body['member_id'],body['revision'],'undo',body['reset_id'])
            else:raise ValueError('相处状态操作无效')
            return presentation(private,scope,identity)
        except (ValueError,TypeError,KeyError,AttributeError):raise HTTPException(400,'相处状态参数无效') from None
    app.add_api_route(prefix,view,methods=['GET']);app.add_api_route(prefix,change,methods=['POST'])
