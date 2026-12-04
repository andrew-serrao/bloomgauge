import json
import unittest
import urllib.error
from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import test_remote
from daily_earnings import report as daily
from day_detail import report, smooth, runs
from history import History
from optimizer_store import OptimizerStore

ZONE = 'America/Chicago'
PAIR = '@combo:["a","b"]'
AUTOMATIC = 'Restarting from a for a qualified automatic switch.'


class DayDetailTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.s = OptimizerStore(self.h)
        self.s.identity('mac', 'provider')
        self.start = self.at('2026-09-20')
        self.end = self.at('2026-09-21')
        self.now = self.end + 86400
        self.h.db.execute(
            'INSERT INTO opt_coverage VALUES(?,?,?)', ('owner', self.start - 86400, self.now)
        )
        self.h.db.executescript("""
            CREATE TABLE guardian_power_events(id INTEGER PRIMARY KEY,at REAL NOT NULL,
              kind TEXT NOT NULL,until REAL,percent REAL,earning INTEGER,detail TEXT);
            CREATE TABLE network_incidents(start REAL,end REAL,scope TEXT,key TEXT,before REAL,
              during REAL,detail TEXT);
            CREATE TABLE optimizer_decisions(id INTEGER PRIMARY KEY,account TEXT,device TEXT,
              at REAL,updated REAL,observed_seconds REAL,mode TEXT,model TEXT,target TEXT,
              phase TEXT,code TEXT,reason TEXT,payload TEXT);
            CREATE TABLE energy_minutes(account TEXT,device TEXT,at INTEGER,tariff INTEGER,
              power_source TEXT,seconds REAL,kwh REAL,cost REAL);
            CREATE TABLE manager_excursions(account TEXT,device TEXT,started_at REAL,ended_at REAL,
              model TEXT,home TEXT,predicted REAL,realized REAL,counterfactual REAL,gain REAL,
              predicted_gain REAL,end_code TEXT,end_reason TEXT,counterfactual_low REAL,
              counterfactual_high REAL,trial INTEGER,left_at REAL);
            CREATE TABLE guardian_decisions(id INTEGER PRIMARY KEY AUTOINCREMENT,at REAL NOT NULL,
              last_at REAL NOT NULL,repeats INTEGER NOT NULL DEFAULT 1,who TEXT,kind TEXT,
              action TEXT,target TEXT,allowed INTEGER,code TEXT,reason TEXT,why TEXT,evidence TEXT);
        """)
        self.h.db.commit()
        self.ids = 0

    def tearDown(self):
        self.h.close()

    def at(self, text):
        return datetime.fromisoformat(text).replace(tzinfo=ZoneInfo(ZONE)).timestamp()

    def hm(self, hour, minute=0):
        return int(self.start) + hour * 3600 + minute * 60

    def credit(self, at, micro, model='a', provider='provider', account='owner', tokens=100):
        self.ids += 1
        self.h.db.execute(
            'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
            (account, self.ids, provider, at, model, micro, tokens),
        )

    def ready(self, a, b, model='a', seconds=60):
        """Ready minutes [a, b) (timestamps on minute marks), awake too."""
        self.h.db.executemany(
            'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,0,0,0)',
            [('owner', 'mac', m, model, seconds) for m in range(int(a), int(b), 60)],
        )
        self.awake(a, b)

    def awake(self, a, b):
        self.h.db.executemany(
            'INSERT OR IGNORE INTO samples(at) VALUES(?)',
            [(t,) for t in range(int(a), int(b), 3)],
        )

    def event(self, at, kind, model=None, detail=''):
        self.s.event('owner', 'mac', at, kind, model, detail)

    def get(self, date='2026-09-20', **kw):
        self.h.db.commit()
        return report(
            self.s,
            kw.pop('account', 'owner'),
            kw.pop('device', 'mac'),
            date,
            kw.pop('now', self.now),
            kw.pop('timezone', ZONE),
        )

    def cause(self, r, hour, minute=0):
        at = self.hm(hour, minute)
        seg = next(s for s in r['segments'] if s['start'] <= at < s['end'])
        return seg

    def test_sandbox_and_other_pay_add_to_the_day_but_not_to_any_model(self):
        self.credit(self.start + 600, 200000)
        self.h.db.executemany(
            'INSERT INTO opt_other_credits VALUES(?,?,?,?,?,?)',
            [
                ('owner', 1, 'provider', self.start + 900, 'sandbox', 400000),
                ('owner', 2, '', self.start + 950, 'other', 1000),
                ('owner', 3, 'foreign', self.start + 990, 'sandbox', 9999999),
                ('owner', 4, 'provider', self.end + 10, 'sandbox', 9999999),
            ],
        )
        r = self.get()
        self.assertAlmostEqual(r['otherUsd'], 0.401)
        self.assertAlmostEqual(r['usd'], 0.601)
        self.assertAlmostEqual(r['inferenceUsd'], 0.2)
        self.assertEqual(r['jobs'], 1)
        self.assertEqual([m['model'] for m in r['models']], ['a'])

    def test_total_matches_the_calendar_cell_with_split_models_and_base(self):
        self.credit(self.start - 1, 5_000_000)  # the previous day
        self.credit(self.start, 1_000_000, tokens=250)
        self.credit(self.hm(8), 500_000, model='b', tokens=0)
        self.credit(self.hm(9), 200_000, model='b', tokens=0)
        self.credit(self.hm(10), 70_000, model='base_reward', provider='')
        self.credit(self.hm(10, 5), 30_000, model='base_reward', provider='')
        self.credit(self.hm(11), 9_000_000, provider='another-mac')
        self.credit(self.hm(11), 9_000_000, account='foreign')
        self.credit(self.end - 0.001, 300_000)
        self.credit(self.end, 8_000_000)
        r = self.get()
        cell = daily(self.s, 'owner', 'mac', self.start, self.end, self.now, ZONE)['days'][0]
        self.assertAlmostEqual(r['usd'], cell['usd'])
        self.assertAlmostEqual(r['usd'], 2.1)
        self.assertAlmostEqual(r['inferenceUsd'], cell['inferenceUsd'])
        self.assertAlmostEqual(r['baseUsd'], 0.1)
        self.assertEqual(r['basePeriods'], 2)
        self.assertEqual(r['status'], cell['status'])
        self.assertEqual(r['status'], 'complete')
        self.assertTrue(r['otherMacs'])
        self.assertEqual(r['jobs'], 4)
        models = {m['model']: m for m in r['models']}
        self.assertEqual(sorted(models), ['a', 'b'])
        self.assertAlmostEqual(models['a']['usd'], 1.3)
        self.assertEqual(models['a']['jobs'], 2)
        self.assertEqual(models['a']['tokens'], 350)
        self.assertIsNone(models['b']['tokens'])  # no token counts recorded
        self.assertEqual(r['models'][0]['model'], 'a')  # most dollars first

    def test_ready_hours_rate_pairs_and_typical_rate(self):
        self.ready(self.hm(0), self.hm(10), 'a')
        self.ready(self.hm(10), self.hm(12), PAIR)
        for h in range(10):
            self.credit(self.hm(h, 30), 100_000)
        self.credit(self.hm(11), 60_000, model='b')
        # The 30 days before: 'a' ready 5 h and paid $1 (0.20/h); 'b' too little to rate.
        self.ready(self.start - 86400 * 3, self.start - 86400 * 3 + 5 * 3600, 'a')
        self.credit(self.start - 86400 * 3 + 60, 1_000_000)
        r = self.get()
        models = {m['model']: m for m in r['models']}
        self.assertAlmostEqual(models['a']['readyHours'], 12)
        self.assertAlmostEqual(models['b']['readyHours'], 2)
        self.assertAlmostEqual(models['a']['usdPerReadyHour'], 1 / 12)
        self.assertAlmostEqual(models['a']['typicalUsdPerReadyHour'], 0.2)
        self.assertIsNone(models['b']['typicalUsdPerReadyHour'])
        self.assertAlmostEqual(r['hours']['ready'], 12)
        self.assertEqual([s['model'] for s in r['segments'] if s['state'] == 'ready'], ['a', PAIR])

    def test_switch_dark_time_and_short_gaps(self):
        self.ready(self.hm(0), self.hm(19, 30), 'a')
        # a two-minute gap in readings is not dark time
        self.h.db.execute(
            'DELETE FROM opt_ready_minutes WHERE at>=? AND at<?', (self.hm(5), self.hm(5, 2))
        )
        self.event(self.hm(19, 31), 'switching', 'q', AUTOMATIC)
        self.awake(self.hm(19, 30), self.hm(19, 45))
        self.event(self.hm(19, 44), 'switched', 'q', 'q is warm and ready.')
        self.ready(self.hm(19, 45), self.hm(24), 'q')
        r = self.get()
        states = [(s['state'], s.get('model')) for s in r['segments']]
        self.assertNotIn('model', r['segments'][1])
        self.assertEqual(states, [('ready', 'a'), ('dark', None), ('ready', 'q')])
        dark = self.cause(r, 19, 35)
        self.assertEqual(dark['cause'], 'switch')
        self.assertEqual(dark['target'], 'q')
        self.assertEqual(dark['endedBy']['kind'], 'switched')
        self.assertAlmostEqual(r['hours']['dark'], 0.25)
        self.assertEqual(
            [e['kind'] for e in r['events']], ['switching', 'switched']
        )

    def test_spike_restore_and_excursion_earnings(self):
        self.ready(self.hm(0), self.hm(19, 40), 'a')
        self.event(self.hm(19, 41), 'switching', 'q', AUTOMATIC)
        self.awake(self.hm(19, 40), self.hm(19, 45))
        self.ready(self.hm(19, 45), self.hm(20, 50), 'q')
        self.credit(self.hm(20), 40_000, model='q')
        self.credit(self.hm(20, 30), 20_000, model='q')
        self.event(self.hm(20, 50), 'switching', 'a', 'Restoring a (spike over).')
        self.awake(self.hm(20, 50), self.hm(21))
        self.ready(self.hm(21), self.hm(24), 'a')
        self.h.db.execute(
            'INSERT INTO manager_excursions(account,device,started_at,ended_at,model,home,gain,'
            'end_reason,trial,left_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
            ('owner', 'mac', self.hm(19, 40), self.hm(20, 50), 'q', 'a', 0.01, 'Spike over', 0,
             self.hm(19, 41)),
        )
        r = self.get()
        self.assertEqual(self.cause(r, 19, 42)['cause'], 'spike')
        self.assertEqual(self.cause(r, 20, 55)['cause'], 'restore')
        [trip] = r['excursions']
        self.assertEqual((trip['model'], trip['from']), ('q', 'a'))
        self.assertAlmostEqual(trip['usd'], 0.06)
        self.assertEqual(trip['jobs'], 2)
        self.assertEqual(trip['start'], self.hm(19, 41))

    def test_asleep_on_battery_with_the_sleep_reason(self):
        self.ready(self.hm(0), self.hm(1), 'a')
        self.h.db.executemany(
            'INSERT INTO energy_minutes VALUES(?,?,?,?,?,?,0,0)',
            [
                ('owner', 'mac', m, 1, 'Battery Power', 60)
                for m in range(self.hm(0, 50), self.hm(1), 60)
            ],
        )
        self.h.db.execute(
            "INSERT INTO guardian_power_events(at,kind,until,detail) VALUES(?,'sleep',?,?)",
            (self.hm(1), self.hm(3, 6), json.dumps({'reason': 'Low Power Sleep'})),
        )
        self.awake(self.hm(3, 6), self.hm(3, 10))
        self.ready(self.hm(3, 10), self.hm(24), 'a')
        r = self.get()
        asleep = self.cause(r, 2)
        self.assertEqual(asleep['state'], 'asleep')
        self.assertEqual(asleep['cause'], 'asleep')
        self.assertEqual(asleep['sleep'], 'battery')
        self.assertTrue(asleep['battery'])
        self.assertAlmostEqual(r['hours']['asleep'], 2.1)
        # the minutes after waking, before the model is back
        self.assertEqual(self.cause(r, 3, 7)['cause'], 'woke')

    def test_brief_wakes_fold_into_the_sleep(self):
        self.ready(self.hm(0), self.hm(21), 'a')
        for minute in (15, 40):  # maintenance wakes: awake a few minutes, no model
            self.awake(self.hm(21, minute), self.hm(21, minute + 5))
        self.awake(self.hm(23), self.hm(23, 30))  # a real wake, then ready again
        self.ready(self.hm(23, 30), self.hm(24), 'a')
        r = self.get()
        states = [(s['state'], s.get('cause')) for s in r['segments']]
        self.assertEqual(
            states, [('ready', None), ('asleep', 'asleep'), ('dark', 'woke'), ('ready', None)]
        )
        self.assertEqual(r['segments'][1]['wakes'], 2)
        self.assertEqual(r['segments'][1]['end'], self.hm(23))
        self.assertAlmostEqual(r['hours']['asleep'], 2)

    def test_mac_restart_and_jobs_without_records(self):
        self.ready(self.hm(0), self.hm(2), 'a')
        self.h.db.execute(
            "INSERT INTO guardian_power_events(at,kind,until) VALUES(?,'restart',?)",
            (self.hm(2, 30), self.hm(2, 35)),
        )
        self.ready(self.hm(3), self.hm(6), 'a')
        self.credit(self.hm(7), 10_000)  # BloomGauge closed, Darkbloom still paid
        self.ready(self.hm(8), self.hm(24), 'a')
        r = self.get()
        self.assertEqual(self.cause(r, 2, 10)['cause'], 'mac-restart')
        self.assertEqual(self.cause(r, 7)['cause'], 'not-recorded')

    def test_idle_unload_network_stop_and_unknown(self):
        self.ready(self.hm(0), self.hm(2), 'a')  # no paid job for 2 h, then unloaded
        self.awake(self.hm(2), self.hm(24))
        self.ready(self.hm(3), self.hm(6), 'a')
        for m in range(3 * 60, 6 * 60, 2):
            self.credit(self.start + m * 60 + 5, 1000)
        self.h.db.execute(
            "INSERT INTO network_incidents(start,end,scope,key) VALUES(?,?,'network','')",
            (self.hm(6), self.hm(7)),
        )
        self.ready(self.hm(7), self.hm(9), 'a')
        for m in range(7 * 60, 9 * 60, 2):
            self.credit(self.start + m * 60 + 5, 1000)
        self.h.db.execute(
            "INSERT INTO optimizer_decisions(account,device,at,updated,reason) VALUES(?,?,?,?,?)",
            ('owner', 'mac', self.hm(9), self.hm(9), 'Darkbloom stopped by you in BloomGauge.'),
        )
        self.ready(self.hm(11), self.hm(13), 'a')
        for m in range(11 * 60, 13 * 60, 2):
            self.credit(self.start + m * 60 + 5, 1000)
        self.h.db.execute(
            'INSERT INTO guardian_decisions(at,last_at,who,kind,action,allowed,code,reason) '
            "VALUES(?,?,'manager','recovery','restart',0,'hour-cap',?)",
            (self.hm(13, 30), self.hm(14), 'BloomGauge already restarted Darkbloom 3 times.'),
        )
        self.ready(self.hm(15), self.hm(24), 'a')
        r = self.get()
        self.assertEqual(self.cause(r, 2, 30)['cause'], 'idle-unload')
        self.assertEqual(self.cause(r, 6, 30)['cause'], 'network')
        self.assertEqual(self.cause(r, 10)['cause'], 'stopped')
        unknown = self.cause(r, 14)
        self.assertEqual(unknown['cause'], 'unknown')
        self.assertIn('3 times', unknown['held'])
        self.assertEqual(
            [(q['start'], q['end']) for q in r['quiet']],
            [(self.hm(0), self.hm(2)), (self.hm(15), self.hm(24))],
        )

    def test_failed_switch_and_your_pick(self):
        self.ready(self.hm(0), self.hm(1), 'a')
        self.event(self.hm(1, 1), 'switching', 'b', AUTOMATIC)
        self.event(self.hm(1, 8), 'failed', 'b', 'b did not load.')
        self.awake(self.hm(1), self.hm(3))
        self.ready(self.hm(3), self.hm(4), 'a')
        self.event(self.hm(4), 'manual-requested', 'c', 'You picked c.')
        self.awake(self.hm(4), self.hm(4, 20))
        self.ready(self.hm(4, 20), self.hm(24), 'c')
        r = self.get()
        self.assertEqual(self.cause(r, 2)['cause'], 'switch-failed')
        pick = self.cause(r, 4, 10)
        self.assertEqual((pick['cause'], pick['target']), ('your-pick', 'c'))

    def test_today_stops_at_the_last_complete_minute(self):
        now = self.hm(10, 30) + 20
        self.ready(self.hm(0), self.hm(10, 30), 'a')
        self.credit(self.hm(10, 29), 50_000)
        r = self.get(now=now)
        self.assertTrue(r['today'])
        self.assertEqual(r['status'], 'today')
        self.assertEqual(r['to'], now)
        self.assertEqual(r['through'], self.hm(10, 29))
        self.assertEqual(r['segments'][-1]['end'], self.hm(10, 29))
        self.assertAlmostEqual(r['usd'], 0.05)
        cell = daily(self.s, 'owner', 'mac', self.start, now, now, ZONE)['days'][0]
        self.assertAlmostEqual(r['usd'], cell['usd'])

    def test_missing_coverage_is_unknown_like_the_cell(self):
        self.h.db.execute('DELETE FROM opt_coverage')
        self.h.db.execute(
            'INSERT INTO opt_coverage VALUES(?,?,?)', ('owner', self.hm(6), self.now)
        )
        r = self.get()
        self.assertEqual(r['status'], 'unknown')
        self.assertFalse(r['covered'])
        self.assertAlmostEqual(r['uncoveredHours'], 6)
        cell = daily(self.s, 'owner', 'mac', self.start, self.end, self.now, ZONE)['days'][0]
        self.assertEqual(cell['status'], 'unknown')

    def test_daylight_saving_day_is_25_hours(self):
        start = self.at('2026-11-01')
        now = start + 3 * 86400
        self.h.db.execute('INSERT INTO opt_coverage VALUES(?,?,?)', ('owner', start - 60, now))
        self.ready(start, start + 25 * 3600, 'a')
        r = self.get('2026-11-01', now=now)
        self.assertEqual(r['end'] - r['start'], 25 * 3600)
        self.assertAlmostEqual(r['hours']['ready'], 25)

    def test_bounded_to_thirty_days_and_rejects_bad_input(self):
        today = datetime.fromtimestamp(self.now, ZoneInfo(ZONE)).date()
        oldest = (today - timedelta(days=30)).isoformat()
        self.get(oldest)
        for date, kw in [
            ((today - timedelta(days=31)).isoformat(), {}),
            ((today + timedelta(days=1)).isoformat(), {}),
            ('2026-9-20', {}),
            ('2026-02-30', {}),
            ('', {}),
            (None, {}),
            ('2026-09-20', {'timezone': 'invalid/zone'}),
            ('2026-09-20', {'timezone': '/etc/passwd'}),
            ('2026-09-20', {'timezone': ''}),
            ('2026-09-20', {'now': float('nan')}),
        ]:
            with self.assertRaises(ValueError, msg=(date, kw)):
                self.get(date, **kw)

    def test_read_only_and_empty_identity(self):
        self.ready(self.hm(0), self.hm(24), 'a')
        self.credit(self.hm(1), 10_000)
        self.h.db.commit()
        before = self.h.db.total_changes
        r = self.get()
        self.assertEqual(before, self.h.db.total_changes)
        self.assertTrue(r['identified'])
        json.dumps(r, allow_nan=False)
        empty = self.get(account='', device='')
        self.assertFalse(empty['identified'])
        self.assertEqual(empty['usd'], 0)
        self.assertEqual(empty['models'], [])

    def test_optional_tables_missing(self):
        for table in (
            'guardian_power_events',
            'network_incidents',
            'optimizer_decisions',
            'energy_minutes',
            'manager_excursions',
            'guardian_decisions',
        ):
            self.h.db.execute('DROP TABLE %s' % table)
        self.ready(self.hm(0), self.hm(12), 'a')
        r = self.get()
        self.assertEqual(r['segments'][-1]['state'], 'asleep')
        self.assertEqual(r['segments'][-1]['cause'], 'asleep')
        self.assertEqual(r['excursions'], [])

    def test_smoothing_joins_short_runs(self):
        parts = smooth(runs(list('aaaaabbaaaaccccccdcccc')))
        self.assertEqual([p[2] for p in parts], ['a', 'c'])
        self.assertEqual(parts[0][:2], [0, 11])
        self.assertEqual([p[2] for p in smooth(runs(list('ab')))], ['b'])


class DayDetailHTTPTests(test_remote.RemoteHTTPBase):
    def test_current_identity_and_phone_guard(self):
        c = self.local.RequestHandlerClass.collector
        c.account = 'current'
        c.optimizer.live = {'account': 'current', 'device': 'this-mac'}
        with patch('day_detail.report', return_value={'date': 'fixture'}) as build:
            for server, headers in ((self.local, {}), (self.phone, self.headers)):
                with self.read(
                    server,
                    '/api/earnings/day?date=2026-09-20&timezone=UTC&account=foreign',
                    headers,
                ) as response:
                    self.assertEqual(json.load(response)['date'], 'fixture')
                self.assertEqual(build.call_args.args[1:4], ('current', 'this-mac', '2026-09-20'))
                self.assertEqual(build.call_args.args[5], 'UTC')
            c.optimizer.live = {'account': 'previous', 'device': 'another-mac'}
            with self.read(self.local, '/api/earnings/day?date=2026-09-20') as response:
                response.read()
            self.assertEqual(build.call_args.args[1:3], ('', ''))
        with self.assertRaises(Exception):
            self.read(self.phone, '/api/earnings/day?date=2026-09-20', {})

    def test_bad_dates_are_400(self):
        for query in ('', '?date=yesterday', '?date=2020-01-01', '?date=2026-09-20&timezone=x/y'):
            with self.assertRaises(urllib.error.HTTPError) as result:
                self.read(self.local, '/api/earnings/day' + query)
            self.assertEqual(result.exception.code, 400)


if __name__ == '__main__':
    unittest.main()
