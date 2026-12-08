"""Read-only local fault facts; never expose message bodies or attachment URLs."""
from contextlib import closing, contextmanager
import json
import math
import re
import time

from fastapi import HTTPException, Request

PROCESSING_TIMES = {'fetch_ms', 'extract_ms', 'render_ms', 'navigation_ms', 'dynamic_wait_ms',
                    'lazy_images_ms', 'render_extract_ms', 'download_ms', 'decode_ms'}
PROCESSING_COUNTS = {'image_discovered', 'image_downloaded', 'image_prepared'}


@contextmanager
def measure(processing, key, *, clock=None):
    """Accumulate local, monotonic durations, including failed attempts."""
    clock = clock or time.monotonic
    start = clock()
    try:
        yield
    finally:
        processing[key] = processing.get(key, 0) + max(0, round((clock() - start) * 1000))


def processing_facts(value):
    """Only fixed numerical facts may enter admin metadata, never page content."""
    if not isinstance(value, dict):
        return {}
    return {key: number for key, number in value.items()
            if (key in PROCESSING_TIMES and type(number) in (int, float) and math.isfinite(number) and number >= 0)
            or (key in PROCESSING_COUNTS and type(number) is int and number >= 0)}

FACTS={
    'model_failed':('角色处理失败','检查聊天连接和模型服务；先核对原消息，不自动重试。'),
    'model_timeout':('角色处理超时','检查网络或代理与模型连接；已开始的请求可能仍使用额度。'),
    'send_uncertain':('QQ发送结果未确认','先到QQ核对是否已收到，避免重复发送；系统不会自动重发。'),
    'image_failed':('图片读取失败','尝试重新发送较小的图片，检查代理或QQ临时图片地址是否失效。'),
    'web_failed':('联网读取失败','检查网络、代理和目标页面是否可访问，必要时换链接或提供文字。'),
    'sticker_failed':('表情附件未取得','文字回复保留，可检查表情库文件及当前发送开关。')}


def history(service):
    entries=[]
    with closing(service.store.connect()) as db:
        names={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ('qq_turns','qq_group_turns'):
            if table not in names:continue
            rows=db.execute('SELECT * FROM '+table+' ORDER BY rowid DESC LIMIT 100').fetchall()
            for source in rows:
                row=dict(source);codes=[]
                if row['state']=='uncertain':codes.append('send_uncertain')
                elif row['state']=='failed':codes.append('model_timeout' if any(k in row.get('error','').lower() for k in ('timeout','timedout')) else 'model_failed')
                if row.get('image_state')=='failed':codes.append('image_failed')
                if row.get('search_state') in ('failed','unavailable'):codes.append('web_failed')
                if row.get('media_error'):codes.append('sticker_failed')
                for code in codes:
                    title,advice=FACTS[code]
                    entries.append({k:row.get(k,'') for k in ('id','bot_id','user_id','group_id','character_id','message_id','created_at')}|
                        {'code':code,'title':title,'advice':advice,'scope':'group' if table=='qq_group_turns' else 'private'})
    return sorted(entries,key=lambda r:r['created_at'],reverse=True)[:30]


def turn_details(service, *, kind, bot_id, target_id, character_id, id, config=None):
    """Project existing ledgers only. No model, media fetch, replay or new storage."""
    from llm.character_prompts import validate_character_id
    if (kind not in ('private', 'group') or not re.fullmatch(r'[1-9][0-9]{4,11}', bot_id)
            or not re.fullmatch(r'[1-9][0-9]{4,11}', target_id) or not re.fullmatch(r'[a-f0-9]{32}', id)):
        raise ValueError('处理详情的会话范围无效')
    validate_character_id(character_id)
    table, target = ('qq_turns', 'user_id') if kind == 'private' else ('qq_group_turns', 'group_id')
    application=None
    with closing(service.store.connect()) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            raise HTTPException(404, '记录不存在或不属于当前会话')
        row = db.execute(f'''SELECT id,bot_id,{target} AS target_id,character_id,message_id,state,created_at,
            turn_kind,restored_at,image_state,search_state,sent_message_id,search_sources,search_details FROM {table}
            WHERE id=? AND bot_id=? AND {target}=? AND character_id=?''',
            (id, bot_id, target_id, character_id)).fetchone()
        if row is None:
            raise HTTPException(404, '记录不存在或不属于当前会话')
        calls = [dict(call) for call in db.execute('''SELECT feature,started_at,elapsed_ms,status,input_chars,
            output_chars,visual,visual_frames,image_processing FROM qq_model_calls WHERE turn_id=? AND kind=? AND bot_id=?
            AND target_id=? AND character_id=? ORDER BY started_at,id''',
            (id, kind, bot_id, target_id, character_id))]
        if kind=='private' and config:
            from server.qq_reflection import applied_view_receipt

            scope=f'{bot_id}:private:{target_id}'
            reflection=service.reading.reflection
            if reflection.settings(db,character_id)['enabled']:
                proof=applied_view_receipt(db,(bot_id,target_id,character_id),id)
                if proof:
                    note=db.execute('''SELECT * FROM qq_reflection_notes WHERE id=? AND revision=?
                        AND character_id=? AND scope=?''',(proof['id'],proof['revision'],character_id,scope)).fetchone()
                    current=next((head for head in reflection.heads(db,character_id,scope)
                                  if head['id']==proof['id']),None)
                    if (note and current and reflection.visible_in_chat(db,current,scope)
                            and reflection.live_sources(db,note,config)):
                        application={field:note[field] for field in ('revision','created_at')}
    turn = dict(row)
    search_steps=json.loads(turn.pop('search_details') or '{}')
    sources = json.loads(turn.pop('search_sources') or '[]')
    if (turn['search_state'] or '').startswith('recall_'):
        selection = search_steps.get('reading_recall', {'order':'relevant'})
        search_steps['reading_recall'] = {**selection, 'records': [
            {key:source[key] for key in ('title','date','kind') if key in source}
            for source in sources if isinstance(source, dict) and source.get('title')]}
    page_processing = [{'source': index + 1, 'processing': processing_facts(source.get('processing'))}
                       for index, source in enumerate(sources) if isinstance(source, dict) and processing_facts(source.get('processing'))]
    for call in calls:
        call['image_processing'] = processing_facts(json.loads(call['image_processing']))
    submitted = (None if not calls or any(call['visual'] and call['visual_frames'] is None for call in calls)
                 else sum(call['visual_frames'] or 0 for call in calls))
    # Select ledger facts only; search steps contain public queries/URLs, not prompts or reply bodies.
    return {'turn': {**turn, 'kind': kind}, 'model_calls': calls, 'page_processing': page_processing,'search_steps':search_steps,
            **({'reflection_application':application} if application else {}),
            'submitted_image_frames': submitted,
            'model_elapsed_ms': sum(call['elapsed_ms'] for call in calls if call['status'] != 'running'),
            'model_running': any(call['status'] == 'running' for call in calls),
            'visual_calls': sum(bool(call['visual']) for call in calls),
            'note': '只读取已有台账；模型请求与后台等待属于重叠统计，不能重复相加，超时后后台可能仍在执行。未记录的环节不估算。字符数不是 token 或会员额度；含图请求次数不是图片张数。'}


def register_diagnostic_routes(app, authorize):
    @app.get('/qq/turn-details')
    async def details(request: Request, kind: str, bot_id: str, target_id: str, character_id: str, id: str):
        config, service = authorize(request, administration=True, allow_paused=True)
        keys = ('kind', 'bot_id', 'target_id', 'character_id', 'id')
        if set(request.query_params) != set(keys) or len(request.query_params.multi_items()) != len(keys):
            raise HTTPException(400, '处理详情字段无效')
        try:
            return turn_details(service, kind=kind, bot_id=bot_id, target_id=target_id,
                                character_id=character_id, id=id, config=config)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
