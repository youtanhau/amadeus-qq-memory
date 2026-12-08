"""Read-only QQ ledger summaries. Counts are not model usage or billing."""
from datetime import date, timedelta
import re


def date_range(start='', end='', *, default=False):
    if not start and not end:
        if not default:
            return '', ''
        today = date.today()
        return (today - timedelta(days=6)).isoformat(), today.isoformat()
    try:
        if not all(re.fullmatch(r'\d{4}-\d{2}-\d{2}', v) for v in (start, end)):
            raise ValueError
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        if not 0 <= (last - first).days < 366:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError('请选择有效的起止日期，范围最多 366 天') from None
    return first.isoformat(), last.isoformat()


def ledger_report(db, *, start='', end='', bot_id='', user_id=''):
    start, end = date_range(start, end, default=True)
    if (bot_id or user_id) and not all(re.fullmatch(r'[1-9]\d{4,11}', v) for v in (bot_id, user_id)):
        raise ValueError('请选择完整的机器人和好友身份')
    where = "date(t.created_at,'unixepoch','localtime') BETWEEN ? AND ?"
    args = [start, end]
    if bot_id:
        where += ' AND t.bot_id=? AND t.user_id=?'
        args.extend((bot_id, user_id))
    sums = """count(*) AS turns,
        sum(CASE WHEN (SELECT count(*) FROM qq_batch_messages b WHERE b.turn_id=t.id)>0
            THEN (SELECT count(*) FROM qq_batch_messages b WHERE b.turn_id=t.id) ELSE 1 END) AS messages,
        sum(t.original!='') AS generated, sum(t.turn_kind='command') AS commands,
        sum(t.state='sent') AS sent, sum(t.state IN ('failed','uncertain')) AS attention,
        sum(t.state IN ('generating','generated','sending')) AS pending"""
    # One read snapshot keeps the total, daily and conversation views consistent.
    db.execute('BEGIN')
    days = {row['day']: dict(row) for row in db.execute(f"""SELECT
        date(t.created_at,'unixepoch','localtime') AS day,{sums}
        FROM qq_turns t WHERE {where} GROUP BY day""", args)}
    rows = db.execute(f"""SELECT t.bot_id,t.user_id,t.character_id,{sums}
        FROM qq_turns t WHERE {where} GROUP BY t.bot_id,t.user_id,t.character_id
        ORDER BY turns DESC,t.bot_id,t.user_id,t.character_id LIMIT 201""", args).fetchall()
    fields = ('turns', 'messages', 'generated', 'commands', 'sent', 'attention', 'pending')
    daily = []
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    for i in range((last - first).days + 1):
        day = (last - timedelta(days=i)).isoformat()
        daily.append(days.get(day, {'day': day, **dict.fromkeys(fields, 0)}))
    return {'range': {'start': start, 'end': end, 'timezone': 'server_local'},
            'peer': {'bot_id': bot_id, 'user_id': user_id},
            'totals': {key: sum(row[key] for row in daily) for key in fields},
            'days': daily, 'conversations': [dict(row) for row in rows[:200]],
            'conversations_truncated': len(rows) > 200, 'token_usage': None, 'cost': None}
