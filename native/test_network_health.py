"""'It's not you': Darkbloom-wide outage detection, its effects, and real incident replays."""

import json
import math
import pathlib
import tempfile
import unittest
import urllib.error
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from types import SimpleNamespace
from unittest.mock import Mock

import network_health as nh
import optimizer
import retention
import support_reports as reports
import test_stall_recovery as ladder
from history import History
from network import Network
from network_health import NetworkHealth, stall_wait

CENTRAL = ZoneInfo('America/Chicago')

T = 1_790_000_000
FIXTURE = pathlib.Path(__file__).with_name('network_health_fixture.json')
KEYS = {'since', 'scope', 'key', 'dropPct', 'detail'}


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f') + '123Z'


def capacity(warm, active=300.0, models=None):
    """A /v1/models/capacity payload: `warm` split over two busy models unless given."""
    models = models or {'gemma': (warm * 0.6, active * 0.6), 'gpt': (warm * 0.4, active * 0.4)}
    return {
        'models': [
            {'id': m, 'warm_providers': w, 'active_requests': a, 'queued_requests': 0}
            for m, (w, a) in models.items()
        ]
    }


def noise(t, level):
    """Deterministic +-2% wobble, like the steady warm count (0.974-1.03 of its median)."""
    return level * (1 + 0.02 * math.sin(t / 97.0))


def stats(t, cells, requests=0, status='online'):
    """A /v1/stats payload with `n` providers per (family, tier, memory) cell."""
    providers = []
    for (family, tier, memory), n in cells.items():
        providers += [
            {
                'id': 'provider-%s-%s-%d-%d' % (family, tier, memory, i),
                'status': status,
                'chip_family': family,
                'chip_tier': tier,
                'memory_gb': memory,
                'requests_served': 7,
            }
            for i in range(n)
        ]
    return {'snapshot_at': iso(t), 'providers': providers, 'total_requests': requests}


class Base(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.context = ('M5 Pro|48', ['gemma'])
        self.health = NetworkHealth(self.h, context=lambda: self.context, clock=lambda: T)

    def tearDown(self):
        self.h.close()

    def feed(self, start, end, warm, step=30, active=300.0, models=None):
        """Capacity readings every `step` s; `warm(t)` gives the total."""
        for t in range(int(start), int(end), step):
            payload = capacity(warm(t) if warm else 0, active, models(t) if models else None)
            self.health.on_network('capacity', payload, t)

    def rows(self):
        return self.h.db.execute(
            'SELECT start,end,scope,key,before,during,detail FROM network_incidents ORDER BY start'
        ).fetchall()


class DetectionTests(Base):
    def test_too_little_data_is_none(self):
        self.feed(T, T + 600, lambda t: 1000)
        self.feed(T + 600, T + 900, lambda t: 50)
        self.assertIsNone(self.health.outage(T + 900))
        self.assertEqual(self.health.view(T + 900)['status'], 'learning')
        self.assertEqual(self.rows(), [])

    def test_a_collapse_counts_after_two_readings_and_a_blip_does_not(self):
        self.feed(T, T + 7200, lambda t: noise(t, 1000))
        self.health.on_network('capacity', capacity(60), T + 7200)  # one reading: a blip
        self.assertIsNone(self.health.outage(T + 7200))
        self.feed(T + 7230, T + 7290, lambda t: noise(t, 1000))
        self.feed(T + 7290, T + 7350, lambda t: 100)
        outage = self.health.outage(T + 7320)
        self.assertEqual(set(outage), KEYS)
        self.assertEqual(
            (outage['scope'], outage['key'], outage['since']), ('network', None, T + 7290)
        )
        self.assertAlmostEqual(outage['dropPct'], 90, delta=2)
        self.assertIn('Macs ready to serve', outage['detail'])
        view = self.health.view(T + 7320)
        self.assertEqual((view['status'], view['outage']), ('outage', None))  # banner: too young
        self.assertEqual(self.health.signal(T + 7320), 'warm')
        start, end, scope, key, before, during, _ = self.rows()[0]
        self.assertEqual((start, scope, key, during), (T + 7290, 'network', None, 100))
        self.assertAlmostEqual(before, 1000, delta=25)

    def test_a_sustained_partial_drop_counts_after_five_minutes_then_recovers(self):
        self.feed(T, T + 7200, lambda t: noise(t, 1000))
        self.feed(T + 7200, T + 7470, lambda t: 720)
        self.assertIsNone(self.health.outage(T + 7470))  # 4.5 minutes: not yet
        self.feed(T + 7470, T + 9000, lambda t: 720)
        outage = self.health.outage(T + 8990)
        self.assertEqual(outage['since'], T + 7200)
        self.assertAlmostEqual(outage['dropPct'], 28, delta=2)
        # Back to normal: over after two minutes above 0.85 of the level before.
        self.feed(T + 9000, T + 9090, lambda t: 1000)
        self.assertIsNotNone(self.health.outage(T + 9060))
        self.feed(T + 9090, T + 9300, lambda t: 1000)
        self.assertIsNone(self.health.outage(T + 9290))
        (start, end, scope, _, _, during, detail), = self.rows()
        self.assertEqual((start, end, during), (T + 7200, T + 8970, 720))
        # A later drop is a new incident measured against the pre-incident level.
        self.feed(T + 9300, T + 9400, lambda t: 1000)
        self.feed(T + 9400, T + 9460, lambda t: 300)
        self.assertEqual(self.health.outage(T + 9450)['since'], T + 9400)
        self.assertEqual(len(self.rows()), 2)

    def test_normal_nightly_dip_is_not_an_outage(self):
        # Warm Macs drift down a third over 8 hours and requests fall 70% at night:
        # neither is sharp against the last two hours.
        night = 8 * 3600
        self.feed(T, T + night, lambda t: noise(t, 1300 - 430 * (t - T) / night))
        cells = {('M5', 'Pro', 48): 60, ('M4', 'Max', 128): 300}
        for i, t in enumerate(range(T, T + night, 60)):
            share = 1 - 0.3 * (t - T) / night
            now = {c: int(n * share) for c, n in cells.items()}
            self.health.on_network('stats', stats(t, now, requests=int(i * 3000 * share)), t)
            self.assertIsNone(self.health.outage(t))
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.health.view(T + night)['status'], 'ok')

    def test_api_down_needs_darkbloom_replies_on_two_endpoints(self):
        self.feed(T, T + 7200, lambda t: noise(t, 1000))
        # This Mac offline: dropped connections say nothing about Darkbloom.
        for t in range(T + 7200, T + 7400, 30):
            self.health.on_error('capacity', 'Connection unavailable', t)
            self.health.on_error('stats', 'Connection unavailable', t)
        self.assertIsNone(self.health.outage(T + 7400))
        # One endpoint failing alone is not enough either.
        for t in range(T + 7400, T + 7500, 30):
            self.health.on_error('capacity', 'HTTP 503', t)
        self.assertIsNone(self.health.outage(T + 7500))
        self.health.on_error('stats', 'HTTP 503', T + 7500)
        outage = self.health.outage(T + 7500)
        self.assertEqual((outage['since'], outage['dropPct']), (T + 7400, 100.0))
        self.assertIn('HTTP 503', outage['detail'])
        self.assertEqual(self.health.signal(T + 7500), 'api')
        self.assertIn('servers stopped answering', nh.describe(outage, 'api'))
        # Answers again with a normal count: over.
        self.feed(T + 7530, T + 7560, lambda t: 1000)
        self.assertIsNone(self.health.outage(T + 7560))
        (start, end, *_), = self.rows()
        self.assertEqual((start, end), (T + 7400, T + 7500))  # the last 503 seen

    def test_old_evidence_is_not_a_current_outage(self):
        self.feed(T, T + 7200, lambda t: 1000)
        self.feed(T + 7200, T + 7260, lambda t: 100)
        self.assertIsNotNone(self.health.outage(T + 7260))
        self.assertIsNone(self.health.outage(T + 7260 + nh.STALE_SECONDS + 60))

    def test_seeded_from_saved_capacity_readings(self):
        self.h.db.execute(
            'CREATE TABLE opt_network(at INTEGER,model TEXT,active REAL,queued REAL,warm REAL,'
            'routable REAL,PRIMARY KEY(model,at))'
        )
        self.h.db.executemany(
            'INSERT INTO opt_network VALUES(?,?,?,?,?,?)',
            [(t, 'gemma', 200, 0, 1000, 1500) for t in range(T, T + 7200, 30)],
        )
        health = NetworkHealth(self.h, clock=lambda: T + 7200)
        for t in (T + 7230, T + 7260):
            health.on_network('capacity', capacity(0, models={'gemma': (80, 5)}), t)
        self.assertEqual(health.outage(T + 7260)['since'], T + 7230)


class DropTests(Base):
    """58: the sudden-drop rule (BK Strategy Lab's drop_rule.py): per-minute active requests
    and warm Macs against the medians of the half hour before; two low minutes at least 2 min
    apart within 10 min."""

    def steady(self, start, end):
        self.feed(start, end, lambda t: noise(t, 1000), active=300.0)

    def low(self, start, end):
        # Warm -20% (the warm rules need -50% or 5 min at -20%), active -50%.
        self.feed(start, end, lambda t: 800, active=150.0)

    def test_two_low_minutes_open_a_network_problem_that_holds_the_ladder(self):
        self.steady(T, T + 3600)
        self.low(T + 3600, T + 3660)  # one low minute: nothing yet
        self.steady(T + 3660, T + 3780)
        self.assertIsNone(self.health.outage(T + 3780))
        self.low(T + 3780, T + 3840)  # a second, 3 min after the first
        self.steady(T + 3840, T + 3870)  # its minute closes with the next reading
        outage = self.health.outage(T + 3870)
        first = (T + 3600) // 60 * 60  # the first low minute's start
        self.assertEqual((outage['scope'], outage['since']), ('network', first))
        self.assertIn('drop', self.health.incidents[('network', None)]['signals'])
        self.assertEqual(self.health.signal(T + 3870), 'warm')
        held = stall_wait({'step': 'restart', 'reason': 'r', 'model': 'gemma'}, self.health, T + 3870)
        self.assertIsNone(held['step'])
        self.assertIn('Darkbloom network problem since', held['reason'])
        # Back above 0.8 of the medians frozen at the first low minute: over.
        self.steady(T + 3870, T + 4000)
        self.assertIsNone(self.health.outage(T + 4000))
        self.assertIsNotNone(self.health.ended_outage(T + 4000))
        (start, end, scope, *_), = self.rows()
        self.assertEqual((start, scope), (first, 'network'))

    def test_low_minutes_too_close_or_too_far_apart_and_one_signal_alone_do_nothing(self):
        cases = {
            'consecutive within 2 min': [(3600, 3660)],
            'more than 10 min apart': [(3600, 3660), (4320, 4380)],
            'active only': [],
            'warm only': [],
        }
        for name, lows in cases.items():
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                self.steady(T, T + 3600)
                if name == 'active only':
                    self.feed(T + 3600, T + 4200, lambda t: noise(t, 1000), active=100.0)
                elif name == 'warm only':
                    self.feed(T + 3600, T + 4200, lambda t: 850, active=300.0)
                else:
                    end = T + 3600
                    for a, b in lows:
                        self.steady(end, T + a)
                        self.low(T + a, T + b)
                        end = T + b
                    self.steady(end, end + 60)
                self.assertEqual(self.rows(), [])

    def test_a_lone_low_minute_does_not_hold_a_problem_open(self):
        # 1.59: a coordinator restart collapses warm Macs for ~90 s. The warm rule opens the
        # problem; the drop rule sees low minutes too close together to pair. Kept forever,
        # they held the banner on for a day after everything recovered.
        self.feed(T, T + 7200, lambda t: noise(t, 1000))
        self.feed(T + 7200, T + 7290, lambda t: 100, active=10.0)
        self.assertEqual(self.health.outage(T + 7280)['since'], T + 7200)
        self.assertTrue(self.health.drop.run)
        self.feed(T + 7290, T + 7200 + nh.DROP_WINDOW_SECONDS + 180, lambda t: noise(t, 1000))
        now = T + 7200 + nh.DROP_WINDOW_SECONDS + 150
        self.assertIsNone(self.health.outage(now))
        self.assertEqual(self.health.view(now)['status'], 'ok')
        self.assertIsNotNone(self.health.ended_outage(now))
        (start, end, scope, *_), = self.rows()
        self.assertEqual((start, scope), (T + 7200, 'network'))
        self.assertLess(end, T + 7290)

    def test_a_low_run_that_can_no_longer_complete_does_not_hold_a_problem_open(self):
        # Capacity readings stop (its fetch failing) after a collapse that recovered on
        # /v1/stats: the leftover warm and drop runs can never complete.
        cells = {('M5', 'Pro', 48): 60, ('M4', 'Max', 128): 300}
        for t in range(T, T + 7200, 30):
            self.health.on_network('capacity', capacity(noise(t, 1000)), t)
            if t % 60 == 0:
                self.health.on_network('stats', stats(t, cells), t)
        self.feed(T + 7200, T + 7290, lambda t: 100, active=10.0)
        self.assertIsNotNone(self.health.outage(T + 7280))
        self.feed(T + 7290, T + 7440, lambda t: noise(t, 1000))
        self.health.on_network('capacity', capacity(100, active=10.0), T + 7440)  # a last low one
        for t in range(T + 7440, T + 9000, 60):
            self.health.on_network('stats', stats(t, cells), t)
        self.assertIsNone(self.health.outage(T + 8990))

    def test_seeded_readings_never_open_one(self):
        rows = []
        for t in range(T, T + 3600, 30):
            low = T + 3000 <= t < T + 3060 or T + 3240 <= t < T + 3300
            rows += [(t, 'gemma', (150 if low else 300) * 0.6, 0, (800 if low else 1000) * 0.6, 0),
                     (t, 'gpt', (150 if low else 300) * 0.4, 0, (800 if low else 1000) * 0.4, 0)]
        self.h.db.execute(
            'CREATE TABLE IF NOT EXISTS opt_network(at INTEGER,model TEXT,active REAL,'
            'queued REAL,warm REAL,routable REAL,PRIMARY KEY(model,at))'
        )
        self.h.db.executemany('INSERT INTO opt_network VALUES(?,?,?,?,?,?)', rows)
        health = NetworkHealth(self.h, clock=lambda: T + 3600)
        self.assertIsNone(health.drop.active)
        self.assertEqual(health.drop.run, [])
        self.assertGreaterEqual(len(health.drop.minutes), 30)  # the prior half hour, kept


class BannerTests(Base):
    """1.60: what the Overview banner gets (view()): live counts, this Mac, recovered, and the
    hedges (BANNER_MIN_SECONDS, BANNER_MAX_SECONDS)."""

    def collapse(self, minutes, level=100):
        self.feed(T, T + 7200, lambda t: noise(t, 1000))
        self.feed(T + 7200, T + 7200 + minutes * 60, lambda t: level)

    def test_a_blip_stays_off_the_banner_but_still_holds_the_ladder(self):
        self.collapse(2)
        self.assertIsNotNone(self.health.outage(T + 7290))
        self.assertIsNone(self.health.view(T + 7290)['outage'])
        self.feed(T + 7320, T + 7800, lambda t: noise(t, 1000))
        view = self.health.view(T + 7790)
        self.assertEqual((view['outage'], view['recovered']), (None, None))  # never shown
        self.assertEqual(len(self.rows()), 1)  # still recorded

    def test_the_banner_carries_the_count_now_and_whether_this_mac_works(self):
        self.collapse(10)
        self.feed(T + 7800, T + 7860, lambda t: 600)  # coming back
        view = self.health.view(T + 7850, mac_working=True)
        o = view['outage']
        self.assertEqual((o['scope'], o['since'], o['signal'], o['measure']),
                         ('network', T + 7200, 'warm', 'warm'))
        self.assertAlmostEqual(o['before'], 1000, delta=25)
        self.assertEqual((o['lowest'], o['current'], o['macWorking']), (100, 600, True))
        self.assertAlmostEqual(o['dropPct'], 90, delta=2)
        self.assertIsNone(self.health.view(T + 7850)['outage']['macWorking'])
        # The capacity feed goes quiet: no count to show rather than an old one.
        self.assertIsNone(self.health.view(T + 7850 + nh.GAP_SECONDS)['outage']['current'])

    def test_once_over_it_shows_as_recovered_for_a_while(self):
        self.collapse(10)
        self.feed(T + 7800, T + 8100, lambda t: noise(t, 1000))
        view = self.health.view(T + 8090)
        self.assertIsNone(view['outage'])
        r = view['recovered']
        self.assertEqual((r['scope'], r['since']), ('network', T + 7200))
        self.assertTrue(T + 7700 <= r['end'] <= T + 7800)
        self.assertIsNone(self.health.view(r['end'] + nh.RECOVERED_SECONDS + 30)['recovered'])

    def test_a_problem_older_than_every_signal_allows_is_not_shown(self):
        self.collapse(10)
        incident = self.health.incidents[('network', None)]
        incident['since'] = T + 7790 - nh.BANNER_MAX_SECONDS - 60  # a bookkeeping fault
        with self.assertLogs('bloom.network_health', 'WARNING'):
            self.assertIsNone(self.health.view(T + 7790)['outage'])
        self.assertEqual(self.health.view(T + 7790)['status'], 'outage')


class ScopeTests(Base):
    def models(self, gemma):
        return lambda t: {'gemma': (gemma(t), 60), 'gpt': (2000, 240)}

    def test_one_model_collapsing_concerns_macs_serving_it(self):
        self.feed(T, T + 7200, None, models=self.models(lambda t: noise(t, 200)))
        self.feed(T + 7200, T + 7800, None, models=self.models(lambda t: 30))
        outage = self.health.outage(T + 7800)
        self.assertEqual((outage['scope'], outage['key']), ('model', 'gemma'))
        self.assertAlmostEqual(outage['dropPct'], 85, delta=2)
        self.assertIn('Macs serving gemma', nh.describe(outage))
        self.context = ('M5 Pro|48', ['gpt'])
        self.assertIsNone(self.health.outage(T + 7800))

    def test_a_model_without_demand_swings_freely(self):
        # qwen3-vl-30b, Sep 2026: 4-55 warm Macs and no requests at all.
        def models(t):
            idle = 50 if t < T + 7200 else 5
            return {'idle': (idle, 0), 'gpt': (2000, 240)}

        self.context = ('M5 Pro|48', ['idle'])
        self.feed(T, T + 8400, None, models=models)
        self.assertIsNone(self.health.outage(T + 8400))
        self.assertEqual(self.rows(), [])

    def test_one_cell_dropping_concerns_macs_of_that_kind_and_no_ids_are_kept(self):
        cells = {('M5', 'Pro', 48): 40, ('M4', 'Max', 128): 400}
        for t in range(T, T + 7200, 60):
            self.health.on_network('stats', stats(t, cells), t)
        cells[('M5', 'Pro', 48)] = 10
        for t in range(T + 7200, T + 7400, 60):
            self.health.on_network('stats', stats(t, cells), t)
        outage = self.health.outage(T + 7380)
        self.assertEqual((outage['scope'], outage['key']), ('cell', 'M5 Pro|48'))
        self.assertAlmostEqual(outage['dropPct'], 75, delta=1)
        self.assertIn('of M5 Pro 48 GB Macs stopped', nh.describe(outage))
        self.context = ('M4 Max|128', [])
        self.assertIsNone(self.health.outage(T + 7380))
        # Provider ids are reduced to counts on arrival: none in memory or in the table.
        stored = json.dumps([list(r) for r in self.rows()]) + repr(vars(self.health))
        stored += repr([vars(w) for w in self.health.cells.values()])
        self.assertNotIn('provider-', stored)

    def test_macs_marked_untrusted_count_as_a_network_drop(self):
        cells = {('M5', 'Pro', 48): 200, ('M4', 'Max', 128): 400}
        for t in range(T, T + 7200, 60):
            self.health.on_network('stats', stats(t, cells), t)
        for t in range(T + 7200, T + 7400, 60):
            snapshot = stats(t, cells)
            for p in snapshot['providers'][:300]:
                p['status'] = 'untrusted'
            self.health.on_network('stats', snapshot, t)
        outage = self.health.outage(T + 7380)
        self.assertEqual(outage['scope'], 'network')
        self.assertAlmostEqual(outage['dropPct'], 50, delta=1)
        self.assertIn('Online Macs', outage['detail'])


class ReplayTests(unittest.TestCase):
    """Real public capacity readings (totals over models) from Andrew's history."""

    @classmethod
    def setUpClass(cls):
        cls.windows = {w['name']: w for w in json.loads(FIXTURE.read_text())['windows']}

    def replay(self, name, errors=None, checks=()):
        window = self.windows[name]
        h = History(':memory:')
        health = NetworkHealth(h, clock=lambda: window['start'])
        rows = [(window['start'] + dt, warm, active) for dt, warm, active in window['rows']]
        seen = []
        for i, (t, warm, active) in enumerate(rows):
            if errors and i and errors[0] <= t and rows[i - 1][0] < errors[0]:
                # What the app saw in the gap: Darkbloom's API answering 503.
                for e in range(int(errors[0]), int(t), 30):
                    health.on_error('capacity', 'HTTP 503', e)
                    if (e - errors[0]) % 60 == 0:
                        health.on_error('stats', 'HTTP 503', e + 5)
                    seen.append((e, health.outage(e + 5)))
            health.on_network('capacity', capacity(warm, models={'all': (warm, active)}), t)
            seen.append((t, health.outage(t)))
        incidents = h.db.execute(
            'SELECT start,end,scope,before,during FROM network_incidents ORDER BY start'
        ).fetchall()
        h.close()
        return seen, incidents

    @staticmethod
    def at(window, clock):
        """Chicago wall-clock 'HH:MM' on the window's last day -> epoch seconds.

        The fixtures were recorded in Central time; CI runs in UTC."""
        start = datetime.fromtimestamp(window['start'], CENTRAL)
        hour, minute = map(int, clock.split(':'))
        day = start.replace(hour=hour, minute=minute, second=0)
        end = datetime.fromtimestamp(window['start'] + window['rows'][-1][0], CENTRAL)
        if day < start:
            day = end.replace(hour=hour, minute=minute, second=0)
        return day.timestamp()

    def test_sep27_coordinator_down(self):
        w = self.windows['sep27-api-outage']
        gap = next(
            (w['start'] + a[0], w['start'] + b[0])
            for a, b in zip(w['rows'], w['rows'][1:])
            if b[0] - a[0] > 120 and w['start'] + a[0] >= self.at(w, '23:30')
        )
        seen, incidents = self.replay('sep27-api-outage', errors=(gap[0] + 30,))
        during = [o for t, o in seen if gap[0] + 60 <= t <= gap[1]]
        self.assertTrue(during and all(o and o['dropPct'] == 100 for o in during[1:]))
        self.assertIsNone(dict(seen)[max(t for t, _ in seen)])
        (start, end, scope, _, _), = incidents
        self.assertEqual((start, scope), (gap[0] + 30, 'network'))
        self.assertLess(end - start, 15 * 60)  # over within minutes of the API answering

    def test_sep11_partial_drop_this_mac_got_no_work_through(self):
        w = self.windows['sep11-partial-drop']
        seen, incidents = self.replay('sep11-partial-drop')
        (start, end, scope, before, during), = incidents
        self.assertLess(abs(start - self.at(w, '00:56')), 120)
        self.assertLess(abs(end - self.at(w, '01:34')), 120)
        self.assertAlmostEqual(1 - during / before, 0.35, delta=0.03)
        mid = min(seen, key=lambda s: abs(s[0] - self.at(w, '01:15')))[1]
        self.assertEqual(mid['scope'], 'network')

    def test_sep08_collapse(self):
        w = self.windows['sep08-collapse']
        seen, incidents = self.replay('sep08-collapse')
        start, end, scope, before, during = incidents[0]
        self.assertLess(abs(start - self.at(w, '19:32')), 60)
        self.assertLess(during / before, 0.05)
        self.assertGreater(end - start, 30 * 60)  # through the slow reconnection

    def test_sep26_drained_night_and_sep25_app_attest_are_not_network_outages(self):
        for name in ('sep26-drained-night', 'sep25-app-attest'):
            with self.subTest(name=name):
                seen, incidents = self.replay(name)
                self.assertEqual(incidents, [])
                self.assertFalse(any(o for _, o in seen))


class FakeHealth:
    def __init__(self, outage=None, signal='warm'):
        self.value, self.kind = outage, signal

    def outage(self, now=None, model=None):
        return self.value

    def signal(self, now=None, model=None):
        return self.kind if self.value else None


OUTAGE = {'since': T, 'scope': 'network', 'key': None, 'dropPct': 62.0, 'detail': 'x'}


class EffectTests(unittest.TestCase):
    def test_stall_ladder_waits_instead_of_restarting_or_escaping(self):
        health = FakeHealth(OUTAGE)
        for step in ('restart', 'escape'):
            result = stall_wait({'step': step, 'reason': 'r', 'model': 'a'}, health, T)
            self.assertIsNone(result['step'])
            self.assertIn('Darkbloom network problem since', result['reason'])
            self.assertIn('62% of Macs stopped getting work', result['reason'])
            self.assertEqual(result['networkOutage'], OUTAGE)
        for step in ('probe', 'hold', None):
            self.assertEqual(stall_wait({'step': step}, health, T), {'step': step})
        # A single model's problem: no restart, but moving to another model helps.
        model = FakeHealth({**OUTAGE, 'scope': 'model', 'key': 'a'})
        self.assertIsNone(stall_wait({'step': 'restart'}, model, T)['step'])
        self.assertEqual(stall_wait({'step': 'escape'}, model, T), {'step': 'escape'})
        self.assertEqual(stall_wait({'step': 'restart'}, FakeHealth(), T), {'step': 'restart'})
        self.assertEqual(stall_wait({'step': 'restart'}, None, T), {'step': 'restart'})

    def test_support_reports_hold_automatic_ones_only_during_an_outage(self):
        health = FakeHealth(OUTAGE)
        sent = []
        reporter = reports.SupportReports(
            SimpleNamespace(network_health=health),
            transport=lambda *a: (
                sent.append(a),
                (200, {'status': 'sent', 'reportId': json.loads(a[1])['id']}),
            )[1],
            now=lambda: T,
            capture=lambda remote: {},
            store=reports._MemoryStore(),
        )
        reporter.set_auto({'autoSend': True})
        data = {'category': 'connection', 'context': 'models', 'description': '', 'contact': ''}
        with self.assertRaises(reports.SupportError) as refused:
            reporter.preview({**data, 'automatic': True})
        self.assertEqual(refused.exception.response['error'], reports.AUTO_OUTAGE)
        manual = reporter.preview({**data, 'category': 'manual'})
        confirm = {
            'reportId': manual['report']['id'],
            'reviewToken': manual['reviewToken'],
            'confirmed': True,
        }
        self.assertEqual(reporter.send(confirm)['status'], 'sent')
        health.value = None
        automatic = reporter.preview({**data, 'automatic': True})
        self.assertTrue(automatic['report']['id'])

    def test_activity_log_notes_the_start_and_the_end_once(self):
        store = SimpleNamespace(events=[])
        store.event = lambda *a, **k: store.events.append(a)
        o = SimpleNamespace(network_health=FakeHealth(OUTAGE), outage_logged={}, store=store)
        for now in (T, T + 30, T + 60):
            optimizer.Optimizer.log_network_outage(o, 'acct', 'mac', now)
        o.network_health.value = None
        for now in (T + 90, T + 120):
            optimizer.Optimizer.log_network_outage(o, 'acct', 'mac', now)
        kinds = [e[3] for e in store.events]
        self.assertEqual(kinds, ['network-outage', 'network-recovered'])
        self.assertIn('Nothing to fix on this Mac', store.events[0][5])
        self.assertIn('is over', store.events[1][5])


class StallControlTests(unittest.TestCase):
    setUp = ladder.ControlTests.setUp
    tearDown = ladder.ControlTests.tearDown
    control = ladder.ControlTests.control

    def test_no_restart_while_the_network_is_down_and_the_ladder_resumes_after(self):
        self.o.network_health = FakeHealth(OUTAGE)
        c = self.control()
        self.store.event('acct', 'mac', ladder.T0 + 300, 'stall-probe', 'a', 'probe')
        self.assertFalse(c.tick(ladder.T0 + 480, self.settings, self.live, self.raw, 'a', [], {}))
        self.o.dispatch_stall_restart.assert_not_called()
        status = c.snapshot(ladder.T0 + 480)
        self.assertEqual((status['status'], status['step']), ('stalled', None))
        self.assertIn('Not restarting', status['reason'])
        self.assertIsNone(
            c.confirm_restart('acct', 'mac', self.raw, 'a', ladder.policy(), ladder.T0 + 485)
        )
        self.o.network_health.value = None  # recovered
        self.assertTrue(c.tick(ladder.T0 + 490, self.settings, self.live, self.raw, 'a', [], {}))
        decision = c.confirm_restart('acct', 'mac', self.raw, 'a', ladder.policy(), ladder.T0 + 495)
        self.assertEqual(decision['kind'], 'recovery')


DAY = 86400
GPT_OSS, GEMMA = 'gpt-oss-20b', 'gemma-4-26b-qat-4bit'


def feed(rows, start, end, routable, step=30):
    """opt_network readings (at, model, routable) every `step` s in [start, end)."""
    for at in range(int(start), int(end), step):
        rows += [(at, model, count) for model, count in routable.items()]
    return rows


def usual_days(now, routable, days=3):
    """The same hour +-40 min on each of the `days` days before `now`, at `routable`."""
    rows = []
    for k in range(1, days + 1):
        feed(rows, now - k * DAY - 2400, now - k * DAY + 2400, routable)
    return rows


class FleetDropTests(unittest.TestCase):
    """B30's "similar Macs lost work too": routable Macs in the public capacity feed against
    the same hour on the 3 days before (network_health.fleet_drop, FLEET_DROP)."""

    now = T + 3 * DAY

    def test_the_sep_30_wave_on_gpt_oss(self):
        rows = usual_days(self.now, {GPT_OSS: 500, GEMMA: 525})
        feed(rows, self.now - 1200, self.now + 1, {GPT_OSS: 380, GEMMA: 480})
        fleet = nh.fleet_drop(rows, [GPT_OSS], self.now)
        self.assertEqual(
            {k: fleet[k] for k in ('scope', 'baseline', 'now', 'drop', 'sustained', 'peak')},
            {'scope': 'model', 'baseline': 500, 'now': 380, 'drop': 0.24, 'sustained': 0.24,
             'peak': 0.24},
        )  # fmt: skip
        self.assertGreaterEqual(fleet['sustained'], nh.FLEET_DROP)
        self.assertEqual(fleet['state'], 'down')
        # gemma on the same night: 525 -> 480 is 8.6%, inside its normal days' noise.
        gemma = nh.fleet_drop(rows, [GEMMA], self.now)
        self.assertEqual((gemma['scope'], gemma['sustained']), ('model', 0.086))
        self.assertLess(gemma['sustained'], nh.FLEET_DROP)
        self.assertEqual(gemma['state'], 'usual')

    def test_a_steady_feed_and_a_dip_that_just_began(self):
        rows = usual_days(self.now, {GPT_OSS: 500})
        steady = feed(list(rows), self.now - 1200, self.now + 1, {GPT_OSS: 505})
        fleet = nh.fleet_drop(steady, [GPT_OSS], self.now)
        self.assertEqual((fleet['drop'], fleet['sustained'], fleet['peak']), (-0.01, -0.01, -0.01))
        self.assertEqual(fleet['state'], 'usual')
        feed(rows, self.now - 1200, self.now - 300, {GPT_OSS: 500})
        feed(rows, self.now - 300, self.now + 1, {GPT_OSS: 380})
        fleet = nh.fleet_drop(rows, [GPT_OSS], self.now)
        self.assertEqual((fleet['drop'], fleet['sustained'], fleet['peak']), (0.24, 0.0, 0.24))
        self.assertEqual(fleet['state'], 'dipping')
        easing = usual_days(self.now, {GPT_OSS: 500})
        feed(easing, self.now - 1200, self.now - 600, {GPT_OSS: 500})
        feed(easing, self.now - 600, self.now - 300, {GPT_OSS: 380})
        feed(easing, self.now - 300, self.now + 1, {GPT_OSS: 470})
        fleet = nh.fleet_drop(easing, [GPT_OSS], self.now)
        self.assertEqual((fleet['state'], fleet['drop'], fleet['peak']), ('easing', 0.06, 0.24))

    def test_a_thin_model_or_one_missing_from_the_feed_is_judged_by_all_models(self):
        rows = usual_days(self.now, {GPT_OSS: 500, 'thin': 80})
        feed(rows, self.now - 1200, self.now + 1, {GPT_OSS: 380, 'thin': 80})
        for models in (['thin'], ['absent'], []):
            fleet = nh.fleet_drop(rows, models, self.now)
            self.assertEqual((fleet['scope'], fleet['baseline'], fleet['now']), ('all', 580, 460))
            self.assertEqual(fleet['sustained'], 0.207)

    def test_b30_holds_through_a_gap_as_long_as_the_feed_takes_to_tell_again(self):
        import stall_recovery

        # A 15-minute gap: stale after FLEET_FRESH_SECONDS, then the gap, then refilled.
        gap = 15 * 60
        unknown = nh.FLEET_FRESH_SECONDS + (gap - nh.FLEET_FRESH_SECONDS) + nh.FLEET_MIN_MINUTES * 60
        self.assertGreaterEqual(stall_recovery.UPDATE_UNKNOWN_SECONDS, unknown)

    def test_the_same_local_hour_across_a_daylight_saving_change(self):
        """N7: Nov 1, 2026 (CDT -> CST). At noon on Nov 2 the days before are noon on Nov 1
        (24 h back) and noon on Oct 31 and Oct 30 (49 and 73 h back)."""
        import os
        import time

        saved = os.environ.get('TZ')
        os.environ['TZ'] = 'America/Chicago'
        time.tzset()
        try:
            noon = datetime(2026, 11, 2, 12, tzinfo=CENTRAL).timestamp()
            self.assertEqual(
                [noon + 0.5 - m for m in nh.baseline_middles(noon + 0.5)],
                [24 * 3600, 49 * 3600, 73 * 3600],
            )
            usual = []
            for back in (24, 49, 73):
                feed(usual, noon - back * 3600 - 2400, noon - back * 3600 + 2400, {GPT_OSS: 500})
            feed(usual, noon - 1200, noon + 1, {GPT_OSS: 380})
            self.assertEqual(nh.fleet_drop(usual, [GPT_OSS], noon)['baseline'], 500)
        finally:
            if saved is None:
                os.environ.pop('TZ', None)
            else:
                os.environ['TZ'] = saved
            time.tzset()

    def test_unknown_without_a_fresh_feed_or_the_days_before(self):
        rows = usual_days(self.now, {GPT_OSS: 500})
        self.assertIsNone(nh.fleet_drop([], [GPT_OSS], self.now))
        self.assertIsNone(nh.fleet_drop(rows, [GPT_OSS], self.now))  # nothing recent
        stale = feed(list(rows), self.now - 1200, self.now - 600, {GPT_OSS: 380})
        self.assertIsNone(nh.fleet_drop(stale, [GPT_OSS], self.now))  # 10 min old
        gaps = feed(list(rows), self.now - 1200, self.now + 1, {GPT_OSS: 380}, step=120)
        self.assertIsNone(nh.fleet_drop(gaps, [GPT_OSS], self.now))  # 8 minutes of 15
        one_day = usual_days(self.now, {GPT_OSS: 500}, days=1)
        feed(one_day, self.now - 1200, self.now + 1, {GPT_OSS: 380})
        self.assertIsNone(nh.fleet_drop(one_day, [GPT_OSS], self.now))
        later = feed(list(rows), self.now - 1200, self.now + 600, {GPT_OSS: 380})
        self.assertEqual(nh.fleet_drop(later, [GPT_OSS], self.now)['now'], 380)  # none after now


OTHERS = 'all-other-models'


def update_feed(update, before, after, days_before=None, start=-3600, end=2 * 3600 + 600):
    """opt_network around a Darkbloom version change at `update`: {model: routable} readings
    every 30 s, `before` until the change, then after(minute since it) -> {model: routable}, and
    `days_before` (default `before`) at these hours on each of the 3 days before."""
    rows = []
    for k in range(1, 4):
        feed(rows, update - k * DAY - 3600, update - k * DAY + 4 * 3600, days_before or before)
    for at in range(int(update + start), int(update + end), 30):
        values = before if at < update else after(int((at - update) // 60))
        rows += [(at, model, v) for model, v in values.items()]
    return rows


def first_down(rows, models, update, reading=None, minutes=range(0, 120)):
    """The first minute after `update` fleet_drop reads 'down' (its second reading), or None."""
    for m in minutes:
        fleet = nh.fleet_drop(rows, models, update + m * 60 + 30, update, reading)
        if fleet and fleet['state'] == 'down':
            return m
    return None


def gemma_mac(gemma, rest):
    return {GEMMA: gemma, OTHERS: rest}


# The gemma Mac's Sep 30 0.9.12 shape (BK Strategy Lab, from its per-minute check; synthetic
# here): promoted at 00:13; all models 2,580 in the half hour before, ~7% down for 70 min with
# single-minute spikes past 10% at +30 and +50, then two minutes in three at 11.2% and one at
# 9.3% (a 12.0% peak at +85); gemma 525 -> 490, then 472-485. The days before read 2,480.
SEP30_BEFORE = gemma_mac(525, 2055)
SEP30_DAYS = gemma_mac(510, 1970)


def sep30(m):
    if m == 85:
        return gemma_mac(470, 1800)  # 2,270: 12.0%
    if m >= 70:
        return gemma_mac(485, 1855) if (m - 70) % 3 == 2 else gemma_mac(472, 1818)  # 9.3% / 11.2%
    if m in (30, 50):
        return gemma_mac(490, 1820)  # 2,310: 10.5%
    return gemma_mac(490, 1910)  # 2,400: 7.0%


# 0.9.10 (Sep 27 02:20): all models 6-8% down for an hour, three single minutes past 10%
# within a quarter hour (+20, +24, +28) and one stretch of 4 (+60-63). Synthetic.
def sep27(m):
    if m in (20, 24, 28) or 60 <= m <= 63:
        return gemma_mac(470, 1840)  # 2,310: 10.5%
    return gemma_mac(488, 1920) if m < 70 else gemma_mac(520, 2030)  # 6.7%, then back


# 0.9.13 (Sep 30 13:56): the afternoon; all models 3-5% down, gemma alone 9.5% for 20 min.
def sep30_afternoon(m):
    return gemma_mac(475, 1995) if 30 <= m < 50 else gemma_mac(505, 1985 + (m % 5) * 5)


class UpdateBaselineTests(unittest.TestCase):
    """B30 within 2 h of a Darkbloom version change (PROPOSAL-B30-SIGNAL.md, BK Main Oct 1):
    the worse of this model's and all models' drop against the median of the half hour before
    the change, the 15 minutes read as FLEET_READING (the median)."""

    update = T + 3 * DAY + 13 * 60  # "00:13"

    def test_the_constants(self):
        import stall_recovery

        self.assertEqual((nh.FLEET_DROP, nh.FLEET_SINCE_SECONDS, nh.FLEET_READING),
                         (0.10, 2 * 3600, 'median'))  # fmt: skip
        self.assertLessEqual(nh.FLEET_SINCE_SECONDS, stall_recovery.UPDATE_RECENT_SECONDS)

    def test_sep_30_fires_at_01_33_and_how_each_reading_would_read_it(self):
        rows = update_feed(self.update, SEP30_BEFORE, sep30, SEP30_DAYS)
        fired = {how: first_down(rows, [GEMMA], self.update, how)
                 for how in ('median', 'any', 'every', 1, 3, 5, 15)}  # fmt: skip
        # median: 01:33 (80 min after 00:13); any minute: the first spike, 00:43; every minute:
        # never (one minute in three is 9.3%); at least 5 minutes: 01:29.
        self.assertEqual(fired, {'median': 80, 'any': 30, 'every': None, 1: 30, 3: 73, 5: 76,
                                 15: None})  # fmt: skip
        fleet = nh.fleet_drop(rows, [GEMMA], self.update + 80 * 60 + 30, self.update)
        self.assertEqual(
            {k: fleet[k] for k in ('state', 'scope', 'basis', 'baseline', 'now', 'level')},
            {'state': 'down', 'scope': 'all', 'basis': 'update', 'baseline': 2580, 'now': 2290,
             'level': 0.112},
        )  # fmt: skip
        peak = nh.fleet_drop(rows, [GEMMA], self.update + 85 * 60 + 30, self.update)
        self.assertEqual(peak['peak'], 0.12)
        # The same-hour rule as shipped (no version change): 2,290 against 2,480 is 7.7%.
        self.assertEqual(nh.fleet_drop(rows, [GEMMA], self.update + 80 * 60 + 30)['state'],
                         'usual')  # fmt: skip

    def test_a_15_percent_line_would_miss_sep_30(self):
        rows = update_feed(self.update, SEP30_BEFORE, sep30, SEP30_DAYS)
        saved = nh.FLEET_DROP
        nh.FLEET_DROP = 0.15
        try:
            self.assertIsNone(first_down(rows, [GEMMA], self.update))
        finally:
            nh.FLEET_DROP = saved

    def test_0_9_10_and_0_9_13_do_not_fire(self):
        for name, shape in (('0.9.10', sep27), ('0.9.13', sep30_afternoon)):
            rows = update_feed(self.update, SEP30_BEFORE, shape)
            self.assertIsNone(first_down(rows, [GEMMA], self.update), name)
        # Under 'any minute' 0.9.10's single minutes would have fired; 3 minutes too.
        rows = update_feed(self.update, SEP30_BEFORE, sep27)
        self.assertEqual(first_down(rows, [GEMMA], self.update, 'any'), 20)
        self.assertEqual(first_down(rows, [GEMMA], self.update, 3), 28)
        self.assertIsNone(first_down(rows, [GEMMA], self.update, 5))
        afternoon = nh.fleet_drop(update_feed(self.update, SEP30_BEFORE, sep30_afternoon),
                                  [GEMMA], self.update + 45 * 60, self.update)  # fmt: skip
        self.assertEqual((afternoon['scope'], afternoon['level']), ('model', 0.095))

    def test_ten_percent_holds_and_9_9_does_not(self):
        for after, state in ((900, 'down'), (901, 'usual')):
            rows = update_feed(self.update, {GEMMA: 1000}, lambda m, a=after: {GEMMA: a})
            fleet = nh.fleet_drop(rows, [GEMMA], self.update + 30 * 60, self.update)
            self.assertEqual((fleet['state'], fleet['level']), (state, round(1 - after / 1000, 3)))

    def test_one_minute_past_10_percent_and_the_rest_at_8_is_not_down(self):
        rows = update_feed(self.update, {GEMMA: 1000},
                           lambda m: {GEMMA: 890 if m == 25 else 920})  # fmt: skip
        now = self.update + 30 * 60
        self.assertEqual(nh.fleet_drop(rows, [GEMMA], now, self.update)['state'], 'easing')
        self.assertEqual(nh.fleet_drop(rows, [GEMMA], now, self.update, 'any')['state'], 'down')

    def test_a_majority_of_the_minutes_with_a_reading(self):
        """12 of the 15 minutes have a reading: 7 past 10% is down, 6 is not (the lower median,
        so an even count needs a majority, not the average of the middle two)."""
        now = self.update + 30 * 60 + 30
        last = int(now // 60)
        for high, state in ((7, 'down'), (6, 'easing')):
            rows = update_feed(self.update, {GEMMA: 1000}, lambda m: {GEMMA: 1000}, end=0)
            present = [last - 14 + i for i in range(15) if i not in (2, 5, 8)]  # 12 minutes
            for i, minute in enumerate(present):
                value = 880 if i < high else 920  # the oldest `high` minutes 12%, the rest 8%
                rows += [(minute * 60, GEMMA, value), (minute * 60 + 30, GEMMA, value)]
            fleet = nh.fleet_drop(rows, [GEMMA], now, self.update)
            self.assertEqual((fleet['minutes'], fleet['state']), (12, state), high)

    def test_the_worse_of_this_model_and_all_models(self):
        mine = update_feed(self.update, gemma_mac(525, 2055), lambda m: gemma_mac(462, 2100))
        fleet = nh.fleet_drop(mine, [GEMMA], self.update + 30 * 60, self.update)
        self.assertEqual((fleet['state'], fleet['scope'], fleet['level']), ('down', 'model', 0.12))
        every = update_feed(self.update, gemma_mac(525, 2055), lambda m: gemma_mac(510, 1790))
        fleet = nh.fleet_drop(every, [GEMMA], self.update + 30 * 60, self.update)
        self.assertEqual((fleet['state'], fleet['scope'], fleet['now']), ('down', 'all', 2300))
        self.assertIn('Macs serving any model: 2,300, usually 2,580',
                      __import__('stall_recovery').fleet_words(fleet))  # fmt: skip

    def test_a_thin_model_is_judged_by_all_models_only(self):
        rows = update_feed(self.update, {'thin': 100, OTHERS: 2400},
                           lambda m: {'thin': 40, OTHERS: 2400})  # fmt: skip
        fleet = nh.fleet_drop(rows, ['thin'], self.update + 30 * 60, self.update)
        self.assertEqual((fleet['scope'], fleet['state'], fleet['basis']),
                         ('all', 'usual', 'update'))  # fmt: skip

    def test_the_2_hour_window(self):
        """The same 10.9% drop: at 1 h 59 against the half hour before the change; at 2 h 01
        the same hour on the days before (here at today's level: usual), as before B30-signal."""
        rows = update_feed(self.update, gemma_mac(525, 2055), lambda m: gemma_mac(472, 1828),
                           days_before=gemma_mac(472, 1828), end=3 * 3600)  # fmt: skip
        inside = nh.fleet_drop(rows, [GEMMA], self.update + 119 * 60, self.update)
        self.assertEqual((inside['basis'], inside['state']), ('update', 'down'))
        outside = nh.fleet_drop(rows, [GEMMA], self.update + 121 * 60, self.update)
        self.assertEqual((outside['basis'], outside['state']), ('days', 'usual'))
        # A change after now (darkbloom_change allows 60 s) or none: as before.
        for since in (self.update + 30 * 60 + 60, None, math.nan):
            fleet = nh.fleet_drop(rows, [GEMMA], self.update + 30 * 60, since)
            self.assertEqual(fleet['basis'], 'days', since)

    def test_without_readings_before_the_change_as_before(self):
        after = lambda m: gemma_mac(472, 1828)  # noqa: E731
        for start in (0, -10 * 60):  # none, or 20 readings (FLEET_BEFORE_READINGS: 30)
            rows = update_feed(self.update, gemma_mac(525, 2055), after,
                               days_before=gemma_mac(472, 1828), start=start)  # fmt: skip
            fleet = nh.fleet_drop(rows, [GEMMA], self.update + 30 * 60, self.update)
            self.assertEqual((fleet['basis'], fleet['state']), ('days', 'usual'), start)
        rows = update_feed(self.update, gemma_mac(525, 2055), after, start=0)
        rows = [r for r in rows if r[0] >= self.update]  # nor the days before: can't tell
        self.assertIsNone(nh.fleet_drop(rows, [GEMMA], self.update + 30 * 60, self.update))

    def test_fleet_now_reads_the_half_hour_before_the_change(self):
        import sqlite3

        db = sqlite3.connect(':memory:')
        db.execute('CREATE TABLE opt_network(at INTEGER,model TEXT,routable REAL)')
        db.executemany('INSERT INTO opt_network VALUES(?,?,?)',
                       update_feed(self.update, SEP30_BEFORE, sep30, SEP30_DAYS))  # fmt: skip
        query = lambda sql, args: db.execute(sql, args).fetchall()  # noqa: E731
        now = self.update + 80 * 60 + 30
        fleet = nh.fleet_now(query, [GEMMA], now, self.update)
        self.assertEqual((fleet['basis'], fleet['state'], fleet['baseline']),
                         ('update', 'down', 2580))  # fmt: skip
        self.assertEqual(nh.fleet_now(query, [GEMMA], now)['basis'], 'days')
        self.assertTrue(nh.others_affected(fleet))


def listed(t, ids):
    """A /v1/stats payload listing providers with these ids."""
    providers = [{'id': i, 'status': 'online', 'chip_family': 'M4', 'chip_tier': 'Max',
                  'memory_gb': 128} for i in ids]  # fmt: skip
    return {'snapshot_at': iso(t), 'providers': providers, 'total_requests': 0}


class CoordinatorRestartTests(Base):
    """B30 (WILT-CROSSCHECK sections 1, 4): Darkbloom gives every Mac a new /v1/stats id when it
    reconnects, so a snapshot keeping fewer than half of the last one's ids (or listing none) is
    a coordinator restart. Only its moments are kept, and B30 leaves the readings it touched out
    of the half hour before an update."""

    def snapshots(self, sets, start=T, step=60):
        for k, ids in enumerate(sets):
            self.health.on_network('stats', listed(start + k * step, ids), start + k * step)

    def test_a_new_set_of_ids_in_one_step_is_a_restart_a_wave_s_churn_is_not(self):
        old = ['old-%d' % i for i in range(400)]
        new = ['new-%d' % i for i in range(400)]
        self.snapshots([old, old, new, new])
        self.assertEqual(self.health.restart_spans(T + 200),
                         [(T + 60, T + 120 + nh.RESTART_SETTLE_SECONDS)])  # fmt: skip
        # An update wave: a tenth of the Macs reconnect each minute; never half in one step.
        self.health.restarts.clear()
        churn = [['%s-%d' % ('b' if k > i // 40 else 'a', i) for i in range(400)]
                 for k in range(12)]  # fmt: skip
        self.snapshots(churn, start=T + 600)
        self.assertEqual(self.health.restart_spans(T + 2000), [])
        # An empty list right after a full one is a restart too.
        self.snapshots([[]], start=T + 600 + 12 * 60)
        self.assertEqual(len(self.health.restart_spans(T + 2000)), 1)

    def test_a_gap_a_small_list_or_an_old_restart_says_nothing(self):
        old = ['old-%d' % i for i in range(400)]
        new = ['new-%d' % i for i in range(400)]
        self.snapshots([old, new], step=nh.RESTART_GAP_SECONDS + 1)  # a sleep churns ids too
        self.snapshots([old[:50], new[:50]], start=T + 3600)  # under RESTART_MIN_IDS
        self.assertEqual(self.health.restart_spans(T + 4000), [])
        self.snapshots([old, new], start=T + 7200)
        self.assertEqual(len(self.health.restart_spans(T + 7300)), 1)
        self.assertEqual(self.health.restart_spans(T + 7260 + nh.RESTART_KEEP_SECONDS + 1), [])
        # Only times are kept: no id in what restart_spans returns.
        self.assertNotIn('new-', repr(self.health.restart_spans(T + 7300)))

    def test_b30_leaves_a_restart_out_of_the_half_hour_before_the_update(self):
        update = T + 3 * DAY
        high, low, wave = gemma_mac(525, 2055), gemma_mac(380, 1500), gemma_mac(472, 1828)
        rows = update_feed(update, high, lambda m: wave)
        # A coordinator restart 20 min before the update; most Macs back only at -4 min.
        rows = [(at, model, low[model] if update - 20 * 60 <= at < update - 4 * 60 else v)
                for at, model, v in rows]  # fmt: skip
        now = update + 30 * 60
        fleet = nh.fleet_drop(rows, [GEMMA], now, update)
        self.assertEqual((fleet['basis'], fleet['state']), ('update', 'usual'))  # 1,880: hidden
        spans = [(update - 20 * 60 - 30, update - 20 * 60 + nh.RESTART_SETTLE_SECONDS)]
        fleet = nh.fleet_drop(rows, [GEMMA], now, update, skip=spans)
        # Too little left of that half hour: the same hour on the days before (gemma 525 -> 472).
        self.assertEqual((fleet['basis'], fleet['state'], fleet['baseline']), ('days', 'down', 525))
        # A restart whose settling only reaches into the half hour leaves enough of it.
        early = [(update - 36 * 60 - 30, update - 36 * 60 + nh.RESTART_SETTLE_SECONDS)]
        clean = update_feed(update, high, lambda m: wave)
        fleet = nh.fleet_drop(clean, [GEMMA], now, update, skip=early)
        self.assertEqual((fleet['basis'], fleet['state'], fleet['baseline']),
                         ('update', 'down', 2580))  # fmt: skip

    def test_one_reading_for_b30_why_not_earning_and_g11(self):
        self.assertEqual(nh.restart_spans(None, T), [])
        broken = SimpleNamespace(restart_spans=Mock(side_effect=RuntimeError('x')))
        self.assertEqual(nh.restart_spans(broken, T), [])
        self.assertEqual(nh.restart_spans(self.health, T), [])


class WiringTests(unittest.TestCase):
    def test_this_mac_working_comes_from_its_own_traffic(self):
        import collector

        def traffic(status, rate):
            return {'status': status, 'windows': {'300': {'requestsPerMinute': rate}}}

        self.assertIs(collector.mac_working(traffic('live', 2.5)), True)
        self.assertIs(collector.mac_working(traffic('live', 0)), False)
        self.assertIsNone(collector.mac_working(traffic('live', None)))
        self.assertIsNone(collector.mac_working(traffic('stale', 2.5)))
        self.assertIsNone(collector.mac_working(None))
        self.assertIsNone(collector.mac_working({'status': 'live'}))

    def test_network_passes_failures_to_error_listeners(self):
        net = Network(History(':memory:'), SimpleNamespace(is_set=lambda: False))
        calls = []
        net.error_listeners.append(lambda *a: calls.append(a[:2]))
        net.fetch = Mock(side_effect=urllib.error.HTTPError('u', 503, 'x', {}, None))
        stop = SimpleNamespace(n=0)

        def is_set():
            stop.n += 1
            return stop.n > 1

        net.stop = SimpleNamespace(is_set=is_set, wait=lambda s: None)
        net.loop('capacity', '/v1/models/capacity', 30)
        self.assertEqual(calls, [('capacity', 'HTTP 503')])

    def test_collector_feeds_it_shares_it_and_puts_it_in_the_snapshot(self):
        from collector import Collector

        with tempfile.TemporaryDirectory() as root:
            c = Collector(root)
            self.assertIn(c.network_health.on_network, c.network.listeners)
            self.assertIn(c.network_health.on_error, c.network.error_listeners)
            self.assertIs(c.optimizer.network_health, c.network_health)
            c.collect(500)
            self.assertEqual(c.snapshot['networkHealth']['status'], 'learning')
            self.assertIsNone(c.snapshot['networkHealth']['outage'])
            c.optimizer.raw = {'advertised_models': ['gemma']}
            self.assertEqual(c.network_health_context()[1], ['gemma'])

    def test_incidents_are_kept_90_days(self):
        h = History(':memory:')
        NetworkHealth(h)
        now = 200 * 86400
        h.db.executemany(
            'INSERT INTO network_incidents(start,end,scope,key,before,during,detail) '
            'VALUES(?,?,?,?,?,?,?)',
            [(d * 86400, d * 86400 + 600, 'network', None, 1000, 100, 'x') for d in range(200)],
        )
        retention.prune(h, now, pause=0)
        oldest = h.db.execute('SELECT MIN(start) FROM network_incidents').fetchone()[0]
        self.assertEqual(oldest, 110 * 86400)
        h.close()


if __name__ == '__main__':
    unittest.main()
