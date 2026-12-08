"""Local invocation counters. Character counts are not tokens or subscription billing."""
from contextlib import closing
from datetime import datetime,timedelta,timezone
import asyncio,json,re,time,uuid,logging
from fastapi import HTTPException,Request

FEATURES={'document','chat','vision','tool_final','private_proactive','group_proactive','private_memory','group_memory','reading','reflection','continuity_rehearsal'}
class QQUsage:
    def __init__(self,private):
        self.private=private
        with closing(private.store.connect()) as db,db:
            db.execute('''CREATE TABLE IF NOT EXISTS qq_model_calls (id TEXT PRIMARY KEY,kind TEXT,bot_id TEXT,target_id TEXT,character_id TEXT,
                feature TEXT,turn_id TEXT,started_at REAL,elapsed_ms INTEGER,status TEXT,input_chars INTEGER,output_chars INTEGER,visual INTEGER)''')
            db.execute('CREATE INDEX IF NOT EXISTS qq_model_calls_time ON qq_model_calls(started_at)')
            columns = {row['name'] for row in db.execute('PRAGMA table_info(qq_model_calls)')}
            if 'visual_frames' not in columns:
                db.execute('ALTER TABLE qq_model_calls ADD COLUMN visual_frames INTEGER')
            if 'image_processing' not in columns:
                db.execute("ALTER TABLE qq_model_calls ADD COLUMN image_processing TEXT NOT NULL DEFAULT '{}'")
    async def call(self,messages,*,turn=None,scope=None,feature='chat',image_processing=None,**options):
        if feature not in FEATURES:raise ValueError('未知QQ调用分类')
        if turn:scope=('group' if turn.get('group_id') else 'private',turn['bot_id'],turn.get('group_id') or turn['user_id'],turn['character_id'])
        if scope is None:scope=('character','','','')
        uid=uuid.uuid4().hex;now=self.private.clock();start=time.monotonic()
        # Count serialized input and schema; retain no messages, prompts, raw output or URLs.
        size=len(json.dumps(messages,ensure_ascii=False))+len(json.dumps(options.get('response_schema'),ensure_ascii=False))
        recorded=False
        try:
            from server.qq_diagnostics import processing_facts
            visual = options.get('visual_context') or {}
            frames = len(visual['frames']) if visual.get('frames') else int(bool(visual.get('frame')))
            with closing(self.private.store.connect()) as db,db:
                db.execute('''INSERT INTO qq_model_calls
                    (id,kind,bot_id,target_id,character_id,feature,turn_id,started_at,elapsed_ms,status,input_chars,output_chars,visual,visual_frames,image_processing)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (uid,*scope,feature,turn['id'] if turn else '',now,0,'running',size,0,int(bool(visual)),frames,json.dumps(processing_facts(image_processing))))
            recorded=True
        except Exception:logging.getLogger(__name__).warning('QQ call statistics unavailable; normal request retained')
        status='failed';output=0
        try:
            result=await self.private.query(messages,**options);status='returned';output=len(result) if isinstance(result,str) else 0;return result
        except asyncio.CancelledError:status='cancelled';raise
        finally:
            if recorded:
                try:
                    with closing(self.private.store.connect()) as db,db:db.execute('UPDATE qq_model_calls SET elapsed_ms=?,status=?,output_chars=? WHERE id=?',(round((time.monotonic()-start)*1000),status,output,uid))
                except Exception:logging.getLogger(__name__).warning('QQ call statistics not finalized')
    def view(self,days=7,kind='',target='',feature=''):
        if type(days) is not int or not 1<=days<=90 or kind not in ('','private','group','character') or feature not in ('',*FEATURES) or (target and not re.fullmatch(r'[1-9][0-9]{4,11}',target)):raise ValueError('调用统计筛选无效')
        where='started_at>=?';args=[self.private.clock()-days*86400]
        for column,value in [('kind',kind),('target_id',target),('feature',feature)]:
            if value:where+=' AND '+column+'=?';args.append(value)
        with closing(self.private.store.connect()) as db:
            rows=[dict(row) for row in db.execute('SELECT kind,bot_id,target_id,character_id,feature,count(*) AS calls,sum(status=\'returned\') AS returned,sum(status=\'failed\') AS failed,sum(status=\'cancelled\') AS cancelled,sum(status=\'running\') AS unfinished,sum(input_chars) AS input_chars,sum(output_chars) AS output_chars,sum(visual) AS visual_calls,sum(elapsed_ms) AS elapsed_ms FROM qq_model_calls WHERE '+where+' GROUP BY kind,bot_id,target_id,character_id,feature ORDER BY calls DESC',args)]
            recent=[dict(row) for row in db.execute('SELECT kind,target_id,character_id,feature,started_at,elapsed_ms,status,input_chars,output_chars,visual FROM qq_model_calls WHERE '+where+' ORDER BY started_at DESC LIMIT 30',args)]
        keys=('calls','returned','failed','cancelled','unfinished','input_chars','output_chars','visual_calls','elapsed_ms')
        totals={key:sum(row[key] or 0 for row in rows) for key in keys}
        return {'days':days,'groups':rows,'recent':recent,'totals':totals,'features':sorted(FEATURES),'actual_tokens':None,'actual_subscription_remaining':None,'note':'统计本机实际发起的模型调用及输入/输出字符数；不是token、账单或ChatGPT会员剩余额度。返回成功不代表QQ投递成功。仅记录功能上线后的调用，未完成记录可能是进程中断。'}

def register_usage_routes(app,authorize):
    @app.get('/qq/model-usage')
    async def view(request:Request,days:int=7,kind:str='',target:str='',feature:str=''):
        _,private=authorize(request,administration=True,allow_paused=True)
        if set(request.query_params)-{'days','kind','target','feature'}:raise HTTPException(400,'统计筛选无效')
        try:return private.usage.view(days,kind,target,feature)
        except ValueError as error:raise HTTPException(400,str(error)) from None
