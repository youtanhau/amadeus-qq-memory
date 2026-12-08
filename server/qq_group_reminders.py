"""Native-mentioned group commands backed by the existing reminder ledger."""
from contextlib import closing
from datetime import datetime

from fastapi import HTTPException, Request

from server.qq_reminders import UIN, HELP, LIMIT, GRACE, MAX_DAYS, ZONE, command_schedule, when

_UNCHANGED = object()

GROUP_HELP = '用法：原生 @ 机器人并单独发送 /提醒 20分钟 内容、/提醒 18:30 内容、/提醒 YYYY-MM-DD HH:MM 内容、/提醒列表 或 /取消提醒 r_编号。北京时间、1分钟～30天；每成员2条、每群5条。支持每天（/提醒 每天 18:30 内容）或每周（/提醒 每周 一,三,五 18:30 内容）固定时间提醒，也支持 /提醒 每月 15日 18:30 内容 或 /提醒 每月 月末 18:30 内容；无对应日期的月份跳过，也支持 /提醒 每年 5月20日 20:00 生日祝福；重复提醒在时刻后可加 共3次 或 截至2026-12-31。停止整项用s_日程编号；不调用模型。'


def group_settings(db, bot, group):
    row = db.execute('SELECT enabled,natural_enabled,revision FROM qq_group_reminder_settings WHERE bot_id=? AND group_id=?', (bot, group)).fetchone()
    return {'enabled': bool(row['enabled']) if row else False, 'natural_enabled': bool(row['natural_enabled']) if row else False, 'revision': row['revision'] if row else 0}


def group_reminders_allowed(private, row, config):
    from server.qq_channel import quiet_now
    if (not config.get('group_enabled') or row['group_id'] not in config.get('allowed_groups', [])
            or quiet_now(config, private.clock())): return False
    with closing(private.store.connect()) as db:
        if not group_settings(db, row['bot_id'], row['group_id'])['enabled']: return False
        profile = db.execute('SELECT paused FROM qq_group_profiles WHERE bot_id=? AND group_id=?', (row['bot_id'], row['group_id'])).fetchone()
    return not (profile and profile['paused'])


class QQGroupReminders:
    def __init__(self, group):
        self.group = group
        self.ledger = group.private.reminders

    @staticmethod
    def scope(bot, group):
        if any(not isinstance(v, str) or not UIN.fullmatch(v) for v in (bot, group)): raise ValueError('群或机器人编号无效')

    def view(self, bot, group):
        self.scope(bot, group)
        with closing(self.group.store.connect()) as db:
            cfg = group_settings(db, bot, group)
            rows = db.execute('''SELECT id,user_id,character_id,text,due_at,created_at,state,sent_message_id,reason,source_quote,series_id,revision
                FROM qq_reminders WHERE bot_id=? AND group_id=?
                ORDER BY CASE WHEN state IN ('pending','claimed','sending','paused') THEN 0 ELSE 1 END,
                CASE WHEN state IN ('pending','claimed','sending','paused') THEN due_at ELSE -updated_at END,id LIMIT 35''', (bot, group)).fetchall()
            series=self.ledger.daily.view(db,bot,group=group)
            active_count=self.ledger.daily.count(db,'bot_id=? AND group_id=?',(bot,group))
            changes=self.ledger.management.history(db,bot,group=group)
        return {**cfg, 'bot_id': bot, 'group_id': group, 'series':series,'changes':changes,'active_count':active_count,'entries': [dict(r) for r in rows],
            'pending_limit': LIMIT, 'member_limit': 2, 'grace_seconds': GRACE, 'max_days': MAX_DAYS}

    def configure(self, bot, group, enabled, revision, config, *, natural_enabled=_UNCHANGED):
        self.scope(bot, group)
        if type(enabled) is not bool or type(revision) is not int or revision < 0: raise ValueError('群提醒设置无效')
        if natural_enabled is not _UNCHANGED and type(natural_enabled) is not bool: raise ValueError('群自然语言提醒设置无效')
        if group not in config.get('allowed_groups', []): raise ValueError('请先保存群白名单')
        with closing(self.group.store.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            current = group_settings(db, bot, group)
            if current['revision'] != revision: raise HTTPException(409, '群提醒设置已变化，请刷新后重试')
            natural = current['natural_enabled'] if natural_enabled is _UNCHANGED else natural_enabled
            db.execute('INSERT OR REPLACE INTO qq_group_reminder_settings (bot_id,group_id,enabled,revision,natural_enabled) VALUES (?,?,?,?,?)', (bot, group, enabled, revision + 1, natural))
        return self.view(bot, group)

    def cancel(self, bot, group, ident):
        self.scope(bot, group)
        with closing(self.group.store.connect()) as db, db:
            return self.ledger._cancel(db, bot, None, ident, self.group.private.clock(), group_id=group)

    def prepare(self, turn):
        if (turn['turn_kind'] != 'chat' or not turn['mentioned'] or not turn['text'].strip()
                or turn['text'].lstrip().startswith('/') or self.group.store.batch_messages(turn['id'])
                or any(turn[k] for k in ('reply_to','image_key','video_key','search_state'))): return None
        with closing(self.group.store.connect()) as db:
            cfg = group_settings(db, turn['bot_id'], turn['group_id'])
            if not cfg['enabled'] or not cfg['natural_enabled']: return None
            pending=self.ledger.pending(db,turn['bot_id'],turn['user_id'],turn['character_id'],group_id=turn['group_id'])
        return {**{k:turn[k] for k in ('id','bot_id','group_id','user_id','character_id','text')},
            'revision':cfg['revision'],'profile_revision':self.group.profiles.read(turn['bot_id'],turn['group_id'])['revision'],
            'now':datetime.fromtimestamp(self.group.private.clock(),ZONE).strftime('%Y-%m-%d %H:%M:%S'),'pending':pending}

    def complete_chat(self, turn, original, reply, proposal, attempt, config, **media):
        with closing(self.group.store.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT * FROM qq_group_turns WHERE id=?', (turn['id'],)).fetchone()
            if not current or current['state'] != 'generating': return None
            try:
                cfg = group_settings(db,turn['bot_id'],turn['group_id'])
                profile = self.group.profiles.read(turn['bot_id'],turn['group_id'])
                if (not cfg['natural_enabled'] or cfg['revision'] != attempt['revision']
                        or profile['revision'] != attempt['profile_revision'] or not current['mentioned']
                        or current['turn_kind'] != 'chat' or any(current[k] != attempt[k] for k in ('id','bot_id','group_id','user_id','character_id','text'))
                        or any(current[k] for k in ('reply_to','image_key','video_key','search_state'))
                        or self.group.identity(turn['bot_id'],turn['group_id'])['character_id'] != attempt['character_id']
                        or not group_reminders_allowed(self.group.private,current,config)):
                    raise ValueError('群提醒开关、角色或当前消息已变化，本次未执行')
                receipt = self.ledger.apply_request(db,turn,proposal,attempt['pending'],group_id=turn['group_id'])
            except ValueError as error: receipt = '未执行：' + str(error)
            reply += '\n\n【群提醒结果】\n' + receipt
            self.group.store.finish_in_transaction(db,turn['id'],original,reply,**media)
        return reply

    def command(self, turn, name, args, config):
        bot, group, member = turn['bot_id'], turn['group_id'], turn['user_id']
        with closing(self.group.store.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            current = db.execute("SELECT * FROM qq_group_turns WHERE id=? AND turn_kind='command' AND state='generating'", (turn['id'],)).fetchone()
            if not current: raise ValueError('此群指令已处理或取消')
            try:
                if (not current['mentioned'] or any(current[k] for k in ('reply_to', 'image_key', 'video_key'))
                        or any(current[k] != turn[k] for k in ('bot_id', 'group_id', 'user_id', 'text', 'character_id'))):
                    raise ValueError('只接受当前群内原生 @ 的单独纯文字提醒指令')
                if name == 'reminder_create':
                    if not group_reminders_allowed(self.group.private, turn, config):
                        raise ValueError('本群提醒未开启或当前已暂停；请在 QQ 控制台 → 定时提醒 → 群聊提醒 中检查')
                    text, schedule = command_schedule(args)
                    item = self.ledger._create(db, bot, member, turn['character_id'], text, schedule,
                        'group-command:' + turn['id'], turn['id'], group_id=group)
                    from server.qq_daily_reminders import created_receipt
                    reply = created_receipt(item) + '\n到点在本群 @ 发起人；电脑和QQ需运行。'
                elif name == 'reminder_list' and not args:
                    from server.qq_daily_reminders import reminder_when
                    rows=self.ledger.pending(db,bot,member,group_id=group)
                    reply='\n'.join(r['id']+' · '+reminder_when(r)+' · '+r['text'] for r in rows) if rows else '你在本群没有待办提醒。'
                elif name == 'reminder_cancel':
                    changed = self.ledger._cancel(db, bot, member, args, self.group.private.clock(), group_id=group)
                    from server.qq_daily_reminders import cancelled_receipt
                    reply = cancelled_receipt(args) if changed else '你在本群没有这条可取消的提醒，或已进入发送阶段。'
                else: raise ValueError(GROUP_HELP)
            except ValueError as error: reply = GROUP_HELP if str(error) == HELP else str(error)
            reply = '【群提醒】' + reply
            db.execute("UPDATE qq_group_turns SET state='generated',reply=? WHERE id=? AND state='generating'", (reply, turn['id']))
        return reply


def register_group_reminder_routes(app, service):
    @app.get('/qq/group/reminders')
    async def view(request: Request, bot_id: str, group_id: str):
        _, group = service(request, True)
        try:
            if set(request.query_params) != {'bot_id', 'group_id'}: raise ValueError('群提醒查询无效')
            return group.reminders.view(bot_id, group_id)
        except ValueError as error: raise HTTPException(400, str(error)) from None

    @app.post('/qq/group/reminders')
    async def change(request: Request):
        config, group = service(request, True)
        if len(await request.body()) > 4096: raise HTTPException(413, '群提醒请求过长')
        try:
            body = await request.json(); operation = body.pop('operation'); bot = body.pop('bot_id'); gid = body.pop('group_id')
            if operation == 'configure' and set(body) in ({'enabled', 'revision'}, {'enabled','revision','natural_enabled'}):
                return {'view': group.reminders.configure(bot, gid, config=config, **body)}
            if operation == 'cancel' and set(body) == {'id'}:
                return {'cancelled': group.reminders.cancel(bot, gid, body['id']), 'view': group.reminders.view(bot, gid)}
            if (operation in ('pause','resume') and set(body)=={'id','revision'}) or (operation=='edit' and set(body)=={'id','revision','text','schedule'}):
                changed=group.private.reminders.management.console_change(bot,None,body['id'],operation,body['revision'],config,
                    group=gid,text=body.get('text'),schedule=body.get('schedule'))
                return {'changed':changed,'view':group.reminders.view(bot,gid)}
            raise ValueError('群提醒操作无效')
        except (ValueError, TypeError, KeyError, AttributeError) as error: raise HTTPException(400, str(error)) from None
