"""Host-owned admission budget for unmentioned group observation batches."""
from contextlib import closing
import math

DEFAULTS = {'group_observation_budget_enabled': False,
            'group_observation_hourly_limit': 20, 'group_observation_daily_limit': 100}
KEYS = set(DEFAULTS)


class QQObservationBudget:
    def __init__(self, store):
        self.store = store
        with closing(store.connect()) as db, db:
            if 'observation_started_at' not in {row['name'] for row in db.execute('PRAGMA table_info(qq_group_turns)')}:
                db.execute('ALTER TABLE qq_group_turns ADD COLUMN observation_started_at REAL NOT NULL DEFAULT 0')
            db.execute('CREATE INDEX IF NOT EXISTS qq_group_observation_budget ON qq_group_turns(bot_id,observation_started_at)')

    @staticmethod
    def windows(now):
        # Fixed Beijing calendar windows, not rolling limits and not the OS timezone.
        return tuple(math.floor((now + 8 * 3600) / size) * size - 8 * 3600 for size in (3600, 86400))

    def _view(self, db, bot_id, settings, now):
        hour, day = self.windows(now)
        hourly, daily = db.execute('''SELECT COALESCE(SUM(observation_started_at>=? AND observation_started_at<?),0), COUNT(*)
            FROM qq_group_turns WHERE bot_id=? AND observation_started_at>0
            AND observation_started_at>=? AND observation_started_at<?''',
            (hour, hour+3600, bot_id, day, day+86400)).fetchone()
        hlimit, dlimit = settings['group_observation_hourly_limit'], settings['group_observation_daily_limit']
        blocked = [reset for used, limit, reset in ((hourly,hlimit,hour+3600),(daily,dlimit,day+86400)) if used>=limit]
        enabled = settings['group_observation_budget_enabled']
        return {'enabled': enabled, 'hour_used': hourly, 'day_used': daily,
                'hour_limit': hlimit, 'day_limit': dlimit,
                'hour_remaining': max(0,hlimit-hourly), 'day_remaining': max(0,dlimit-daily),
                'hour_resets_at': hour+3600, 'day_resets_at': day+86400,
                'blocked_until': max(blocked) if enabled and blocked else None}

    def view(self, bot_id, settings, now):
        with closing(self.store.connect()) as db:
            return self._view(db, bot_id, settings, now)

    def admit(self, uid, settings, now):
        # Reserve once before costly attachment/model work; failures are not refunded.
        # Count while disabled too, so toggling or changing roles cannot reset a window.
        with closing(self.store.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            turn = db.execute('SELECT * FROM qq_group_turns WHERE id=?', (uid,)).fetchone()
            if not turn or turn['state']!='generating':
                raise ValueError('Observation batch is no longer generating')
            if turn['mentioned'] or turn['trigger_reason']=='role_reply' or turn['turn_kind']!='chat' or turn['observation_started_at']>0:
                return True
            view = self._view(db, turn['bot_id'], settings, now)
            if view['blocked_until'] is not None:
                return False
            db.execute('UPDATE qq_group_turns SET observation_started_at=? WHERE id=?', (now,uid))
            return True
