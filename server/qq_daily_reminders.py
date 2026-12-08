"""Fixed Beijing clock series; each dated occurrence owns its own send claim."""
from datetime import datetime, timedelta
from calendar import monthrange
import json
import re
import uuid

from server.qq_reminders import GRACE, ZONE

SERIES_ID = re.compile(r's_[a-f0-9]{16}')


def weekly_days(value):
    if (not isinstance(value, list) or not 1 <= len(value) <= 7
            or any(type(day) is not int or not 1 <= day <= 7 for day in value)
            or len(set(value)) != len(value)):
        raise ValueError('每周提醒请选择不重复的周一至周日（1～7），至少一天')
    return sorted(value)


def series_days(row):
    value = row.get('weekdays', [])
    return json.loads(value) if isinstance(value, str) else value


def monthly_day(value):
    if type(value) is not int or not 0<=value<=31:
        raise ValueError('每月提醒请选择1～31日，或0表示每月最后一天；无此日期的月份跳过')
    return value


def yearly_date(month,day):
    monthly_day(day)
    if type(month) is not int or not 1<=month<=12 or (day and day>monthrange(2000,month)[1]):
        raise ValueError('年度提醒请选择有效月日；2月29日跳过非闰年')
    return month


def end_time(value):
    if not value:return None
    if not isinstance(value,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):raise ValueError('截止日期请使用YYYY-MM-DD')
    try:return datetime.strptime(value,'%Y-%m-%d').replace(hour=23,minute=59,second=59,tzinfo=ZONE).timestamp()
    except ValueError:raise ValueError('截止日期无效') from None


def limits(schedule):
    result={}
    if 'end_date' in schedule:
        value=schedule['end_date']
        if value is None:value=''
        if not isinstance(value,str):raise ValueError('截止日期无效')
        end_time(value);result['end_date']=value
    if 'max_occurrences' in schedule:
        value=schedule['max_occurrences']
        if type(value) is not int or not 0<=value<=1000:raise ValueError('发送次数上限请选择0～1000，0表示不限')
        result['max_occurrences']=value
    return result


class QQDailyReminders:
    def __init__(self, ledger): self.ledger = ledger

    @staticmethod
    def schema(db):
        db.execute('''CREATE TABLE IF NOT EXISTS qq_daily_reminders (
            id TEXT PRIMARY KEY,bot_id TEXT NOT NULL,user_id TEXT NOT NULL,group_id TEXT NOT NULL,
            character_id TEXT NOT NULL,text TEXT NOT NULL,daily_at TEXT NOT NULL,next_at REAL NOT NULL,
            created_at REAL NOT NULL,updated_at REAL NOT NULL,state TEXT NOT NULL,request_key TEXT NOT NULL,
            request_hash TEXT NOT NULL,source_turn_id TEXT NOT NULL,source_quote TEXT NOT NULL,
            UNIQUE(bot_id,user_id,request_key))''')
        if 'weekdays' not in {r[1] for r in db.execute('PRAGMA table_info(qq_daily_reminders)')}:
            db.execute("ALTER TABLE qq_daily_reminders ADD COLUMN weekdays TEXT NOT NULL DEFAULT '[]'")
        if 'month_day' not in {r[1] for r in db.execute('PRAGMA table_info(qq_daily_reminders)')}:
            db.execute('ALTER TABLE qq_daily_reminders ADD COLUMN month_day INTEGER DEFAULT NULL')
        columns={r[1] for r in db.execute('PRAGMA table_info(qq_daily_reminders)')}
        for column,definition in (('year_month','INTEGER DEFAULT NULL'),('end_date',"TEXT NOT NULL DEFAULT ''"),('max_occurrences','INTEGER NOT NULL DEFAULT 0')):
            if column not in columns:db.execute('ALTER TABLE qq_daily_reminders ADD COLUMN '+column+' '+definition)
        if 'series_id' not in {r[1] for r in db.execute('PRAGMA table_info(qq_reminders)')}:
            db.execute("ALTER TABLE qq_reminders ADD COLUMN series_id TEXT NOT NULL DEFAULT ''")

    @staticmethod
    def count(db, where, params):
        return (db.execute("SELECT count(*) FROM qq_reminders WHERE series_id='' AND state IN ('pending','claimed','sending','paused') AND " + where, params).fetchone()[0]
            + db.execute("SELECT count(*) FROM qq_daily_reminders WHERE state IN ('active','paused') AND " + where, params).fetchone()[0])

    @staticmethod
    def first(clock, now, weekdays=(), *, inclusive=False, month_day=None,year_month=None):
        if not isinstance(clock, str) or not re.fullmatch(r'\d{2}:\d{2}', clock): raise ValueError('每日提醒请使用北京时间 HH:MM')
        try:
            time = datetime.strptime(clock, '%H:%M')
        except ValueError:
            raise ValueError('重复提醒请使用有效的北京时间 HH:MM') from None
        current = datetime.fromtimestamp(now, ZONE)
        if year_month is not None:
            yearly_date(year_month,month_day)
            if weekdays:raise ValueError('年度提醒不能同时指定每周星期')
            for year in range(current.year,current.year+9):
                last=monthrange(year,year_month)[1];day=month_day or last
                if day>last:continue
                target=current.replace(year=year,month=year_month,day=1,hour=time.hour,minute=time.minute,second=0,microsecond=0).replace(day=day)
                if target.timestamp()>now or (inclusive and target.timestamp()==now):return target.timestamp()
        if month_day is not None:
            monthly_day(month_day)
            if weekdays:raise ValueError('每月日期与每周星期不能同时指定')
            for offset in range(13):
                year,month=divmod(current.year*12+current.month-1+offset,12);month+=1
                last=monthrange(year,month)[1];day=month_day or last
                if day>last:continue
                target=current.replace(year=year,month=month,day=1,hour=time.hour,minute=time.minute,second=0,microsecond=0).replace(day=day)
                if target.timestamp()>now or (inclusive and target.timestamp()==now):return target.timestamp()
        target = current.replace(hour=time.hour, minute=time.minute, second=0, microsecond=0)
        if target.timestamp() < now or (not inclusive and target.timestamp() == now):
            target += timedelta(days=1)
        while weekdays and target.isoweekday() not in weekdays:
            target += timedelta(days=1)
        return target.timestamp()

    def create(self, db, bot, peer, role, text, clock, due, key, digest, source, quote, group, *, weekdays=(),month_day=None,year_month=None,end_date='',max_occurrences=0):
        now = self.ledger.private.clock(); ident = 's_' + uuid.uuid4().hex[:16]
        db.execute('''INSERT INTO qq_daily_reminders
            (id,bot_id,user_id,group_id,character_id,text,daily_at,next_at,created_at,updated_at,state,request_key,request_hash,source_turn_id,source_quote,weekdays,month_day,year_month,end_date,max_occurrences)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (ident,bot,peer,group,role,text,clock,due,now,now,'active',key,digest,source,quote,json.dumps(list(weekdays)),month_day,year_month,end_date,max_occurrences))
        row = dict(db.execute('SELECT * FROM qq_daily_reminders WHERE id=?',(ident,)).fetchone())
        self.spawn(db,row,due)
        return {**row,'weekdays':list(weekdays),'due_at':due}

    def spawn(self, db, row, due):
        if not self.permitted(db,row,self.ledger.private.clock(),due):return
        key='daily:'+row['id']+':'+str(int(due))
        if row.get('revision',0): key+=':v'+str(row['revision'])
        self.ledger._insert(db,row['bot_id'],row['user_id'],row['character_id'],row['text'],due,
            key,row['request_hash'],row['source_turn_id'],row['source_quote'],row['group_id'],series_id=row['id'])
        next_at = self.first(row['daily_at'], due, series_days(row),month_day=row.get('month_day'),year_month=row.get('year_month'))
        db.execute('UPDATE qq_daily_reminders SET next_at=?,updated_at=? WHERE id=?',(next_at,self.ledger.private.clock(),row['id']))

    def materialize(self, db, bot, now):
        for row in db.execute("SELECT * FROM qq_daily_reminders WHERE bot_id=? AND state='active'",(bot,)).fetchall():
            row=dict(row)
            if not self.permitted(db,row,now):continue
            if db.execute("SELECT 1 FROM qq_reminders WHERE series_id=? AND state IN ('pending','claimed','sending') LIMIT 1",(row['id'],)).fetchone(): continue
            row = dict(row)
            due = row['next_at']
            if due < now-GRACE: due = self.first(row['daily_at'], now-GRACE, series_days(row), inclusive=True,month_day=row.get('month_day'),year_month=row.get('year_month'))
            self.spawn(db,row,due)

    @staticmethod
    def permitted(db,row,now,due=None):
        used=db.execute("SELECT count(*) FROM qq_reminders WHERE series_id=? AND state IN ('sending','sent','uncertain')",(row['id'],)).fetchone()[0]
        end=end_time(row.get('end_date',''))
        if (end is not None and (now>end or due is not None and due>end)) or (row.get('max_occurrences',0) and used>=row['max_occurrences']):
            db.execute("UPDATE qq_daily_reminders SET state='completed',updated_at=? WHERE id=?",(now,row['id']))
            db.execute("UPDATE qq_reminders SET state='cancelled',reason='重复计划已达到结束条件',claim_token='',claim_until=0 WHERE series_id=? AND state IN ('pending','claimed')",(row['id'],))
            return False
        return row['state']=='active'

    @staticmethod
    def view(db, bot, peer=None, group='', role=None):
        where='bot_id=? AND group_id=?'; params=[bot,group]
        if peer is not None: where+=' AND user_id=?';params.append(peer)
        if role is not None: where+=' AND character_id=?';params.append(role)
        rows=db.execute('''SELECT s.*,coalesce((SELECT min(r.due_at) FROM qq_reminders r
            WHERE r.series_id=s.id AND r.state IN ('pending','claimed','sending')),s.next_at) AS due_at,
            (SELECT count(*) FROM qq_reminders r WHERE r.series_id=s.id AND r.state='sent') AS sent_count,
            (SELECT count(*) FROM qq_reminders r WHERE r.series_id=s.id AND r.state IN ('sending','sent','uncertain')) AS attempted_count
            FROM qq_daily_reminders s WHERE '''+where+" ORDER BY CASE WHEN state='active' THEN 0 WHEN state='paused' THEN 1 ELSE 2 END,updated_at DESC,id LIMIT 35",params).fetchall()
        return [{**dict(r),'weekdays':series_days(dict(r))} for r in rows]

    @staticmethod
    def cancel(db, bot, peer, ident, now, group):
        changed=db.execute("UPDATE qq_daily_reminders SET state='cancelled',updated_at=? WHERE id=? AND bot_id=? AND group_id=? AND (? IS NULL OR user_id=?) AND state IN ('active','paused')",(now,ident,bot,group,peer,peer)).rowcount==1
        if changed:db.execute("UPDATE qq_reminders SET state='cancelled',updated_at=?,reason='重复提醒已停止',claim_token='',claim_until=0 WHERE series_id=? AND state IN ('pending','claimed')",(now,ident))
        return changed


def reminder_when(item):
    from server.qq_reminders import when
    if not item.get('daily_at'): return when(item['due_at'])
    days = series_days(item)
    day=item.get('month_day')
    month=item.get('year_month')
    repeat=(f'每年{month}月'+('最后一天' if day==0 else f'{day}日（无此日则跳过）')) if month is not None else ('每月最后一天' if day==0 else f'每月{day}日（无此日则跳过）') if day is not None else '每周'+ '、'.join('一二三四五六日'[day-1] for day in days) if days else '每天'
    suffix=(f" · 截至{item['end_date']}" if item.get('end_date') else '')+(f" · 最多尝试发送{item['max_occurrences']}次" if item.get('max_occurrences') else '')
    return repeat+' '+item['daily_at']+'（北京时间）'+suffix


def created_receipt(item):
    from server.qq_reminders import when
    return '已创建 '+item['id']+'\n'+reminder_when(item)+('\n下次 '+when(item['due_at']) if item.get('daily_at') else '')+'\n'+item['text']


def cancelled_receipt(ident):
    return '已停止重复提醒 '+ident+'；已进入发送的这一条可能仍会送达。' if SERIES_ID.fullmatch(ident) else '已取消 '+ident
