"""Versioned edits share the reminder transaction; send claims remain authoritative."""
import json
import uuid
from contextlib import closing

from fastapi import HTTPException


class ReminderConflict(ValueError):
    pass


class QQReminderManagement:
    def __init__(self, ledger):
        self.ledger = ledger

    @staticmethod
    def schema(db):
        for table in ('qq_reminders', 'qq_daily_reminders'):
            if 'revision' not in {row[1] for row in db.execute('PRAGMA table_info('+table+')')}:
                db.execute('ALTER TABLE '+table+' ADD COLUMN revision INTEGER NOT NULL DEFAULT 0')
        db.execute('''CREATE TABLE IF NOT EXISTS qq_reminder_changes (
            id TEXT PRIMARY KEY, bot_id TEXT NOT NULL, user_id TEXT NOT NULL, group_id TEXT NOT NULL,
            character_id TEXT NOT NULL, reminder_id TEXT NOT NULL, operation TEXT NOT NULL,
            revision INTEGER NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL,
            created_at REAL NOT NULL, source_turn_id TEXT NOT NULL,
            UNIQUE(reminder_id,revision))''')

    @staticmethod
    def row(db, bot, peer, ident, group):
        from server.qq_reminders import IDENT
        from server.qq_daily_reminders import SERIES_ID
        series = isinstance(ident, str) and SERIES_ID.fullmatch(ident)
        if not series and (not isinstance(ident, str) or not IDENT.fullmatch(ident)):
            raise ValueError('提醒编号无效，请先查看列表')
        table = 'qq_daily_reminders' if series else 'qq_reminders'
        row = db.execute('SELECT * FROM '+table+''' WHERE id=? AND bot_id=? AND group_id=?
            AND (? IS NULL OR user_id=?)''', (ident, bot, group, peer, peer)).fetchone()
        if not row: raise ValueError('当前会话没有这项提醒')
        row = dict(row)
        if not series and row['series_id']:
            raise ValueError('请用重复计划编号 '+row['series_id']+' 管理整项')
        if series:
            from server.qq_daily_reminders import series_days
            row['weekdays'] = series_days(row)
            occurrence = db.execute("SELECT min(due_at) FROM qq_reminders WHERE series_id=? AND state IN ('pending','claimed','sending')", (ident,)).fetchone()[0]
            row['due_at'] = occurrence or row['next_at']
        return table, row

    @staticmethod
    def summary(row):
        result = {key:row[key] for key in ('id','text','state','revision')}
        if 'daily_at' in row:
            result.update(daily_at=row['daily_at'], weekdays=row['weekdays'],month_day=row.get('month_day'),year_month=row.get('year_month'),end_date=row.get('end_date',''),max_occurrences=row.get('max_occurrences',0))
            if row['state'] == 'active': result['due_at'] = row['due_at']
        else:
            result['due_at'] = row['due_at']
        return result

    def change(self, db, bot, peer, ident, operation, revision, *, group='', text=None, schedule=None, source=''):
        from server.qq_reminders import canonical_schedule, reminder_text, schedule_time
        if operation not in ('edit','pause','resume') or type(revision) is not int or revision < 0:
            raise ValueError('提醒管理操作或版本无效')
        table, row = self.row(db,bot,peer,ident,group)
        if row['revision'] != revision:
            raise ReminderConflict('提醒已被修改，请重新读取后操作')
        series = table == 'qq_daily_reminders'
        if row['state'] not in (('active','paused') if series else ('pending','claimed','paused')):
            raise ReminderConflict('提醒已进入发送或结束阶段，请刷新后核对')
        if series and db.execute("SELECT 1 FROM qq_reminders WHERE series_id=? AND state='sending'", (ident,)).fetchone():
            raise ReminderConflict('这项提醒正在发送，请等待发送结果后再修改或暂停')
        if operation == 'pause' and row['state'] == 'paused':
            return {'changed':False, 'item':row}
        if operation == 'resume' and row['state'] != 'paused':
            return {'changed':False, 'item':row}

        before = self.summary(row)
        now = self.ledger.private.clock()
        new = {**row, 'revision':revision+1}
        if operation == 'edit':
            new['text'] = reminder_text(text)
            if schedule is not None:
                normalized, days = canonical_schedule(schedule)
                if series != (days is not None):
                    raise ValueError('单次与重复提醒不能互换；请分别创建和停止')
                if series:
                    new.update(daily_at=normalized['daily_at'], weekdays=days,month_day=normalized.get('month_day'),year_month=normalized.get('year_month'),end_date=normalized.get('end_date',row.get('end_date','')),max_occurrences=normalized.get('max_occurrences',row.get('max_occurrences',0)))
                else:
                    new['due_at'] = schedule_time(normalized,now)
            if series:
                # A saved clock change applies to future occurrences. A paused
                # series stays paused; old occurrences retain their old content.
                new['next_at'] = self.ledger.daily.first(new['daily_at'],now,new['weekdays'],month_day=new.get('month_day'),year_month=new.get('year_month'))
            elif new['state'] == 'claimed':
                new['state'] = 'pending'
            same_schedule = (new['daily_at']==row['daily_at'] and new['weekdays']==row['weekdays'] and new.get('month_day')==row.get('month_day') and all(new.get(k)==row.get(k) for k in ('year_month','end_date','max_occurrences'))) if series else new['due_at']==row['due_at']
            if new['text']==row['text'] and same_schedule:
                return {'changed':False,'item':row}
        elif operation == 'pause':
            new['state'] = 'paused'
        else:
            if not series and row['due_at'] <= now:
                raise ValueError('原单次提醒时间已过，请先修改为未来时间再恢复')
            new['state'] = 'active' if series else 'pending'
            if series: new['next_at'] = self.ledger.daily.first(row['daily_at'],now,row['weekdays'],month_day=row.get('month_day'),year_month=row.get('year_month'))

        if series:
            db.execute("UPDATE qq_reminders SET state='cancelled',updated_at=?,reason=?,claim_token='',claim_until=0 WHERE series_id=? AND state IN ('pending','claimed')",
                       (now, '计划已'+{'edit':'修改','pause':'暂停','resume':'恢复'}[operation], ident))
            db.execute('''UPDATE qq_daily_reminders SET text=?,daily_at=?,weekdays=?,month_day=?,year_month=?,end_date=?,max_occurrences=?,next_at=?,state=?,revision=?,updated_at=? WHERE id=?''',
                (new['text'],new['daily_at'],json.dumps(new['weekdays']),new.get('month_day'),new.get('year_month'),new.get('end_date',''),new.get('max_occurrences',0),new['next_at'],new['state'],new['revision'],now,ident))
            if new['state'] == 'active': self.ledger.daily.spawn(db,new,new['next_at'])
        else:
            db.execute("UPDATE qq_reminders SET text=?,due_at=?,state=?,revision=?,updated_at=?,claim_token='',claim_until=0 WHERE id=?",
                       (new['text'],new['due_at'],new['state'],new['revision'],now,ident))
        _, saved = self.row(db,bot,peer,ident,group)
        db.execute('INSERT INTO qq_reminder_changes VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
            (uuid.uuid4().hex,bot,row['user_id'],group,row['character_id'],ident,operation,saved['revision'],
             json.dumps(before,ensure_ascii=False),json.dumps(self.summary(saved),ensure_ascii=False),now,source))
        return {'changed':True, 'item':saved}

    def console_change(self, bot, peer, ident, operation, revision, config, *, group='', text=None, schedule=None):
        if group:
            from server.qq_group_reminders import QQGroupReminders
            QQGroupReminders.scope(bot,group)
            permitted = group in config.get('allowed_groups',[])
        else:
            self.ledger.scope(bot,peer)
            permitted = peer in config.get('allowed_users',[])
        if operation != 'pause' and not permitted:
            raise ValueError('此会话已不在白名单，仍可暂停或停止，不能修改或恢复')
        with closing(self.ledger.private.store.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            try:
                return self.change(db,bot,peer,ident,operation,revision,group=group,text=text,schedule=schedule)['changed']
            except ReminderConflict as error:
                raise HTTPException(409,str(error)) from None

    @staticmethod
    def history(db,bot,peer=None,group=''):
        rows = db.execute('''SELECT reminder_id,operation,revision,before_json,after_json,created_at,character_id
            FROM qq_reminder_changes WHERE bot_id=? AND group_id=? AND (? IS NULL OR user_id=?)
            ORDER BY rowid DESC LIMIT 20''', (bot,group,peer,peer)).fetchall()
        return [{**{key:row[key] for key in ('reminder_id','operation','revision','created_at','character_id')},
                 'before':json.loads(row['before_json']), 'after':json.loads(row['after_json'])} for row in rows]


def management_receipt(result, operation):
    from server.qq_daily_reminders import reminder_when
    from server.qq_reminders import when
    item = result['item']
    action = {'edit':'修改','pause':'暂停','resume':'恢复'}[operation]
    if not result['changed']:
        return ('内容和时间没有变化：' if operation=='edit' else '当前已经是'+('暂停' if item['state']=='paused' else '运行')+'状态：')+item['id']
    text = '已'+action+' '+item['id']+'\n'+reminder_when(item)+'\n'+item['text']
    if item['state'] == 'paused': return text+'\n当前已暂停，保留计划和名额，恢复后才继续；过时单次需先改为未来时间。'
    return text+'\n下次 '+when(item['due_at'])
