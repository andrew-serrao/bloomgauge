"""b53, long requests: a model's normal quiet scales the timings that call a quiet spell a problem.

Andrew, Sat Oct 3 ~15:37: Overview said "Base reward only for 36 min · No paid jobs since 3:00 PM,
while Qwen3.8 has demand". Qwen3.8 gets fewer, longer requests (a 32,768-token job paid at 14:40
after a 23-minute gap); one 15-minute bar for every model called its ordinary quiet a stall.
guardian_quiet.py finds the model's normal quiet (this Mac's own spells, else Strategy Lab's
table: a stub in the agreed shape here), stall_recovery.quiet_seconds scales the timings once for
the verdict, the stall ladder and G11, and Macs like this one busy always mean today's timings."""

import pathlib
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import guardian_quiet as gq
import guardian_shadow as gs
import guardian_shadow_plan as gsp
import guardian_verdict as gv
import menubar_glance as mg
import serving_now as sn
import stall_recovery as sr
from history import History
from optimizer_store import OptimizerStore
from stall_control import USER_TEST_KIND, StallControl
from test_guardian_verdict import ACCOUNT, DEVICE, Mac, daemon
from test_serving_now import PID, run
from test_serving_now import daemon as serving_daemon
from test_stall_recovery import FakeStore, T0, network, silent

STUB = pathlib.Path(__file__).with_name('guardian_normal_quiet_stub.json')
QWEN = 'EigenLabs/Qwen3.8-27B-4bit-mtp'
GEMMA = 'gemma-4-26b-qat-4bit'
M, H = 60, 3600
NOW = 1_790_683_200 + 30 * 86400  # 30 days after test_guardian_verdict's T0, a whole epoch


class QuietSecondsTests(unittest.TestCase):
    def test_today_without_a_baseline_or_while_macs_like_this_one_are_busy(self):
        quiet = {'p50Min': 30, 'p95Min': 82}
        for rung in sr.QUIET_RUNGS:
            self.assertEqual(sr.quiet_seconds(900, None, rung), 900)
            self.assertEqual(sr.quiet_seconds(900, {}, rung), 900)
            self.assertEqual(sr.quiet_seconds(900, quiet, rung, peers_busy=True), 900)

    def test_the_test_request_moves_only_lightly(self):
        # min(today x 2, the median spell), never below today.
        self.assertEqual(sr.quiet_seconds(15 * M, {'p50Min': 7}, 'probe'), 15 * M)
        self.assertEqual(sr.quiet_seconds(15 * M, {'p50Min': 25}, 'probe'), 25 * M)
        self.assertEqual(sr.quiet_seconds(15 * M, {'p50Min': 300}, 'probe'), 30 * M)
        self.assertEqual(sr.quiet_seconds(5 * M, {'p50Min': 7}, 'probe'), 7 * M)

    def test_the_restart_and_the_warning_follow_the_95th_percentile_up_to_their_caps(self):
        qwen, gemma = {'p95Min': 82}, {'p95Min': 14.6}
        self.assertEqual(sr.quiet_seconds(15 * M, qwen, 'restart'), 45 * M)
        self.assertEqual(sr.quiet_seconds(15 * M, qwen, 'warn'), 60 * M)
        self.assertEqual(sr.quiet_seconds(25 * M, {'p95Min': 30}, 'restart'), 30 * M)
        self.assertEqual(sr.quiet_seconds(15 * M, {'p95Min': 41.5}, 'warn'), 41.5 * M)
        # gemma's normal quiet is shorter than today's bars: today's exactly.
        for today in (15 * M, 25 * M):
            for rung in ('restart', 'warn'):
                self.assertEqual(sr.quiet_seconds(today, gemma, rung), today)


class TableTests(unittest.TestCase):
    def setUp(self):
        self.table = gq.NormalQuiet(STUB).load_table()

    def test_the_stub_in_the_agreed_shape_is_read(self):
        self.assertEqual(self.table['bins'], (0, 0.1, 0.3, 1, 3))
        self.assertEqual(set(self.table['models']), {QWEN, GEMMA})
        cell, level, _ = gq.table_cell(self.table, QWEN, 'M3 Max|128', 3)
        self.assertEqual((cell['p95Min'], level), (35, 'class'))
        cell, level, _ = gq.table_cell(self.table, QWEN, 'M4 Pro|48', 3)
        self.assertEqual((cell['p95Min'], level), (30, 'all'))
        # A thin cell, a bin or a model the table doesn't have: today's timings.
        self.assertEqual(gq.table_cell(self.table, QWEN, None, 4), (None, None, None))
        self.assertEqual(gq.table_cell(self.table, QWEN, None, 0), (None, None, None))
        self.assertEqual(gq.table_cell(self.table, 'other', None, 2), (None, None, None))
        self.assertEqual(gq.table_cell(self.table, QWEN, None, None), (None, None, None))

    def test_demand_bins_with_or_without_a_zero_edge(self):
        self.assertEqual(gq.demand_bin((0, 0.1, 0.3, 1, 3), 0.05), 0)
        self.assertEqual(gq.demand_bin((0, 0.1, 0.3, 1, 3), 1.05), 3)
        self.assertEqual(gq.demand_bin((0, 0.1, 0.3, 1, 3), 9), 4)
        self.assertEqual(gq.demand_bin((0.1, 0.3, 1), 0.05), 0)  # cut points: 4 bins
        self.assertEqual(gq.demand_bin((0.1, 0.3, 1), 1.05), 3)
        self.assertIsNone(gq.demand_bin((0, 1), None))
        self.assertIsNone(gq.demand_bin((), 0.5))

    def test_malformed_parts_are_left_out_never_guessed(self):
        good = {'p50Min': 5, 'p90Min': 20, 'p95Min': 30, 'thin': False}
        data = {
            'version': 1,
            'demandBins': [0, 1],
            'models': {
                'a': {'*': [good, {**good, 'p50Min': 40}]},  # a list in bin order; 2nd unordered
                'b': {'*': {'0': {**good, 'p95Min': float('nan')}, 'x': good, '1': good}},
                'c': {'*': {'0': {**good, 'thin': 'few Macs'}}},
            },
        }
        t = gq.parse_table(data)
        self.assertEqual(sorted(t['models']['a']['*']), [0])
        self.assertEqual(sorted(t['models']['b']['*']), [1])
        self.assertEqual(gq.table_cell(t, 'c', None, 0), (None, None, None))  # thin: any non-false
        for bad in ({}, {'models': {}}, {'models': {}, 'demandBins': [1, 0]}, []):
            self.assertIsNone(gq.parse_table(bad))
        self.assertIsNone(gq.NormalQuiet('/nonexistent/table.json').load_table())


def qwen_history(
    mac, hours=12, end=NOW - 2 * H, every=H, gap=20 * M, test_jobs=False, test_kind='stall-nudge'
):
    """`hours` of Qwen3.8 on this Mac before `end`: a burst of jobs, a `gap`-minute spell, a
    second burst, then quiet until the hour's end (every 20 s in a burst, 5 min each)."""
    start = end - hours * H
    mac.ready(start, end, model=QWEN)
    mac.awake(start, end, per_minute=2)
    for hour in range(start, end, every):
        mac.jobs(hour, hour + 5 * M, model=QWEN)
        mac.jobs(hour + 5 * M + gap, hour + 10 * M + gap, model=QWEN)
        if test_jobs:  # a test request's one-token job in the middle of the long spell
            mac.event(hour + 40 * M - 20, test_kind, model=QWEN)
            mac.many(
                'INSERT INTO credits VALUES(?,?,?,?,?,?)',
                [(ACCOUNT, next(mac.ids), hour + 40 * M, QWEN, 8, 1)],
            )
    mac.network(start, end, active=100.0, warm=100.0, model=QWEN)
    return start


class RealTableTests(unittest.TestCase):
    """Strategy Lab's normal-quiet-v3.json (Oct 16, Oct 1-16 data; M5 Pro/Max/Ultra cells only
    from Oct 15 20:03 UTC, Darkbloom 0.9.22; bundled as guardian_normal_quiet.json, replacing v2
    of Oct 8)."""

    def setUp(self):
        self.q = gq.NormalQuiet()
        self.table = self.q.load_table()

    def base(self, model, hardware, pressure):
        return self.q.baseline(lambda *a: [], '', '', model, hardware, pressure, NOW)

    def test_qwen_on_an_m5_pro_48_widens_to_all_macs_and_hits_the_caps(self):
        self.assertEqual(gq.demand_bin(self.table['bins'], 0.2), 1)
        cell, level, floor = gq.table_cell(self.table, QWEN, 'M5 Pro|48', 1)
        # v4: M5 cells count only windows since Darkbloom 0.9.22 (Oct 15 20:03 UTC); this class
        # and the M5 family cell are still thin, so it widens to every Mac with it loaded (v2:
        # 'class', 117; v3: 'all', 138.3).
        self.assertEqual((level, cell['p95Min']), ('all', 148.3))
        # v4: the thin M5 family cell never reached p95 but has a 90th percentile (260 min), which
        # is the floor (v3: 120; the quiet_seconds checks below still cap what Guardian waits).
        self.assertEqual(floor, 260.0)
        base = self.base(QWEN, 'M5 Pro|48', 0.2)
        found = (base['source'], base['level'], base['peersLoadedP10'])
        self.assertEqual(found, ('Macs like yours', 'all', 3))
        self.assertIsNone(base['p50Min'])  # below the poll's resolution: today's test request
        self.assertEqual(sr.quiet_seconds(15 * M, base, 'probe'), 15 * M)
        self.assertEqual(sr.quiet_seconds(15 * M, base, 'restart'), 45 * M)
        self.assertEqual(sr.quiet_seconds(15 * M, base, 'warn'), 60 * M)

    def test_gemma_on_any_mac_and_a_thin_cells_tail_ignored(self):
        base = self.base(GEMMA, 'M2 Max|64', 0.2)
        # v4: the M-family cell (v3: p95 55.4, horizon 15; v2: p95 60, horizon 30; v1: 'all', p95 45.1, horizon 60).
        self.assertEqual((base['level'], base['p95Min'], base['horizonMin']), ('family', 52.7, 30))
        self.assertEqual(sr.quiet_seconds(25 * M, base, 'restart'), 45 * M)
        self.assertEqual(sr.quiet_seconds(15 * M, base, 'warn'), 52.7 * M)
        # M4 Max 128 GB: its own cell is thin and never reached p95; its 355-min longest gap may be
        # one stuck Mac, so only its 90th percentile (v4: 60.4 min; v3 had none, so no floor) counts
        # (review of 034f7ad).
        base = self.base(GEMMA, 'M4 Max|128', 0.2)
        self.assertEqual(base['floorMin'], 60.4)

    def test_every_class_gets_a_reading_or_today_s(self):
        for cell in ('M1 Pro|32', 'M2 Max|64', 'M4 Max|128', 'M4|24', 'M5 Ultra|256'):
            for model in (QWEN, GEMMA):
                base = self.base(model, cell, 0.6)
                if base is not None:
                    self.assertEqual(base['source'], 'Macs like yours')
                    self.assertGreaterEqual(sr.quiet_seconds(15 * M, base, 'warn'), 15 * M)
                    self.assertLessEqual(sr.quiet_seconds(15 * M, base, 'warn'), 60 * M)


class OwnHistoryTests(unittest.TestCase):
    def baseline(self, mac, model=QWEN, pressure=1.0, hardware=None, shared=False, now=NOW):
        quiet = gq.NormalQuiet(STUB)
        ledger = gv.Ledger(mac.h)
        return quiet.baseline(ledger.query, ACCOUNT, DEVICE, model, hardware, pressure, now, shared)

    def test_ten_hours_of_its_own_history_make_the_baseline(self):
        mac = Mac(self)
        qwen_history(mac, test_jobs=True)
        base = self.baseline(mac)
        self.assertEqual((base['source'], base['level']), ('this Mac', 'any'))
        # 12 hours: a 20-minute spell and a 30-minute one each hour (the test request's one-token
        # job doesn't split the second), less the last hour's open end.
        self.assertEqual(base['spells'], 23)
        self.assertEqual((base['p50Min'], base['p95Min']), (20.3, 30.3))
        self.assertEqual(base['bin'], 3)

    def test_test_my_mac_s_job_doesnt_split_a_spell_either(self):
        # Test my Mac records 'nudge-test' (stall_control.USER_TEST_KIND); its one-token job is
        # the test's own, not work, like the ladder's.
        mac = Mac(self)
        qwen_history(mac, test_jobs=True, test_kind='nudge-test')
        base = self.baseline(mac)
        self.assertEqual((base['spells'], base['p50Min'], base['p95Min']), (23, 20.3, 30.3))
        self.assertIn(USER_TEST_KIND, gq.TEST_EVENTS)

    def test_enough_spells_at_this_demand_make_their_own_baseline(self):
        mac = Mac(self)
        qwen_history(mac, hours=24)
        base = self.baseline(mac)
        self.assertEqual((base['level'], base['spells'], base['bin']), ('demand', 47, 3))
        self.assertEqual(self.baseline(mac, pressure=0.2)['level'], 'any')  # none at 0.1-0.3

    def test_fewer_hours_fall_back_to_macs_like_yours(self):
        mac = Mac(self)
        qwen_history(mac, hours=8)
        base = self.baseline(mac, hardware='M3 Max|128')
        found = (base['source'], base['level'], base['p95Min'])
        self.assertEqual(found, ('Macs like yours', 'class', 35))
        base = self.baseline(mac, pressure=0.5)
        found = (base['source'], base['level'], base['p95Min'])
        self.assertEqual(found, ('Macs like yours', 'all', 40))
        self.assertIsNone(self.baseline(mac, pressure=5.0))  # a thin cell: today's

    def test_never_from_an_account_another_mac_earns_on(self):
        mac = Mac(self)
        qwen_history(mac)
        self.assertEqual(self.baseline(mac, shared=True)['source'], 'Macs like yours')

    def test_spells_while_not_ready_on_the_model_dont_count(self):
        mac = Mac(self)
        qwen_history(mac, hours=24)
        # Every 30-minute spell spent mostly on another model or asleep (no ready minutes).
        start = NOW - 26 * H
        for hour in range(start, NOW - 2 * H, H):
            mac.sql(
                'DELETE FROM opt_ready_minutes WHERE at>=? AND at<?',
                (hour + 30 * M, hour + 55 * M),
            )
        base = self.baseline(mac)
        self.assertEqual((base['source'], base['spells'], base['p95Min']), ('this Mac', 24, 20.3))

    def test_only_history_before_now_counts(self):
        mac = Mac(self)
        qwen_history(mac, end=NOW + 20 * H)  # all of it in the future of NOW - 10 h
        quiet = gq.NormalQuiet(STUB)
        query = gv.Ledger(mac.h).query
        base = quiet.baseline(query, ACCOUNT, DEVICE, QWEN, None, 1.0, NOW - 10 * H)
        self.assertNotEqual((base or {}).get('source'), 'this Mac')


class VerdictTests(unittest.TestCase):
    """The verdict: base_only after 15 awake minutes as before (the ladder's verdict trigger and
    the starved-home notice read it), with quiet.normal while the spell is within the model's
    normal quiet, for Overview and Why not earning?."""

    def qwen_mac(self, last_job_ago):
        mac = Mac(self)
        qwen_history(mac, end=NOW - 3 * H)
        last = NOW - last_job_ago
        mac.covered(NOW - 30 * 86400, NOW - 20)
        mac.awake(NOW - 3 * H, NOW)
        mac.ready(NOW - 3 * H, NOW, model=QWEN)
        mac.jobs(NOW - 3 * H, last, every=30, model=QWEN)
        mac.base(NOW - 3 * H, NOW)
        mac.network(NOW - 3 * H, NOW, active=100.0, warm=100.0, model=QWEN)
        raw = {**daemon(NOW, NOW - 5 * H), 'advertised_models': [QWEN], 'warm_models': [QWEN]}
        raw['current_model'] = QWEN
        return mac, raw

    def test_andrews_1537_view_is_within_qwens_normal_quiet(self):
        mac, raw = self.qwen_mac(last_job_ago=25 * M)
        guardian = mac.verdict(NOW, raw=raw)
        verdict = guardian.current()
        self.assertEqual(verdict['code'], 'base_only')  # the ladder still reads base_only
        self.assertIn('demand_held', verdict['reasons'])
        quiet = verdict['quiet']
        self.assertTrue(quiet['normal'])
        self.assertEqual(
            (quiet['source'], quiet['usualGapMin'], quiet['warnMinutes']), ('this Mac', 30, 30.3)
        )
        self.assertIn('within Qwen 3.8 27B MTP’s usual idle gaps', verdict['detail'])
        self.assertEqual(guardian.stall_signal()['quiet']['p95Min'], 30.3)

    def test_past_its_normal_quiet_it_warns(self):
        mac, raw = self.qwen_mac(last_job_ago=35 * M)
        verdict = mac.verdict(NOW, raw=raw).current()
        self.assertEqual(verdict['code'], 'base_only')
        self.assertFalse(verdict['quiet']['normal'])
        self.assertIn('while Qwen 3.8 27B MTP has network demand', verdict['detail'])

    def test_macs_like_this_one_busy_override_it(self):
        mac, raw = self.qwen_mac(last_job_ago=25 * M)
        busy = {'busy': True, 'peers': 6, 'peerReqPerHour': 300.0, 'quietSeconds': 1800}
        with patch.object(gv.GuardianVerdict, 'peers', return_value=busy):
            verdict = mac.verdict(NOW, raw=raw).current()
        self.assertEqual(verdict['code'], 'base_only')
        self.assertFalse(verdict['quiet']['normal'])
        self.assertIn('peers_busy', verdict['reasons'])

    def test_without_a_baseline_today_s_15_minutes(self):
        """gemma with no history of its own and no table: base_only at 15 minutes and never
        'normal'."""
        mac = Mac(self)
        mac.covered(NOW - 86400, NOW - 20)
        mac.awake(NOW - 3 * H, NOW)
        mac.ready(NOW - 3 * H, NOW)
        mac.jobs(NOW - 3 * H, NOW - 16 * M)
        mac.base(NOW - 3 * H, NOW)
        mac.network(NOW - 3 * H, NOW)
        guardian = mac.verdict(NOW, raw=daemon(NOW, NOW - 5 * H))
        guardian.normal_quiet = gq.NormalQuiet('/nonexistent/table.json')
        verdict = guardian.current()
        self.assertEqual(verdict['code'], 'base_only')
        self.assertEqual(
            verdict['quiet'],
            {'normal': False, 'usualGapMin': None, 'source': None, 'warnMinutes': 15.0},
        )

    def test_the_bundled_table_is_well_formed(self):
        table = gq.NormalQuiet().load_table()
        self.assertIsNotNone(table)
        self.assertIn('guardian_normal_quiet.json', gq.TABLE_PATH.name)
        listed = (pathlib.Path(gq.__file__).with_name('bundle-resources.txt')).read_text()
        self.assertIn('guardian_normal_quiet.json\n', listed)
        self.assertIn('guardian_quiet.py\n', listed)
        self.assertNotIn('stub', listed)


class LadderTests(unittest.TestCase):
    """stall_recovery.assess: the session and verdict triggers' timings scale; the own and peer
    triggers keep today's."""

    QUIET = {'source': 'this Mac', 'p50Min': 7.0, 'p90Min': 61.0, 'p95Min': 82.0}

    def signal(self, silence=0, quiet=QUIET, code='unknown'):
        return {
            'code': code,
            'model': 'a',
            'basePaid': code == 'base_only',
            'demandHeld': True,
            'silenceSeconds': silence,
            'quiet': quiet,
        }

    def session(self, now, signal, attempts=()):
        rows = silent('a', start=T0, minutes=120)
        return sr.assess(
            [m for m in rows if m['at'] + 60 <= now],
            network('a', start=T0 - 1800, end=T0 + 7200),
            list(attempts),
            [],
            T0,
            now,
            verdict=signal,
        )

    def test_a_new_session_on_a_long_request_model_waits_for_its_normal_quiet(self):
        today = self.session(T0 + 5 * M, self.signal(quiet=None))
        self.assertEqual((today['step'], today['trigger']), ('probe', 'session'))
        self.assertIsNone(self.session(T0 + 7 * M - 1, self.signal())['step'])  # lightly: 7 min
        self.assertEqual(self.session(T0 + 7 * M, self.signal())['step'], 'probe')
        probe = [{'at': T0 + 7 * M, 'step': 'probe', 'model': 'a'}]
        r = self.session(T0 + 15 * M, self.signal(), probe)
        self.assertIsNone(r['step'])
        self.assertIn('Waiting for 45 minutes of silence', r['reason'])
        self.assertEqual(r['quietScaled']['restartSeconds'], 45 * M)
        self.assertEqual(self.session(T0 + 45 * M, self.signal(), probe)['step'], 'restart')
        # Without a baseline: today's 15 minutes.
        today = self.session(T0 + 15 * M, self.signal(quiet=None), probe)
        self.assertEqual(today['step'], 'restart')

    def test_another_model_s_quiet_never_applies(self):
        other = {**self.signal(), 'model': 'b'}
        self.assertEqual(self.session(T0 + 5 * M, other)['step'], 'probe')

    def test_the_verdict_trigger_s_test_request_moves_only_lightly(self):
        rows = [
            {'at': T0 - (30 - i) * 60, 'model': 'a', 'seconds': 60, 'jobs': 2} for i in range(30)
        ] + silent('a')

        def check(now, quiet):
            signal = self.signal(silence=now - T0, quiet=quiet, code='base_only')
            return sr.assess(
                [m for m in rows if m['at'] + 60 <= now], network(), [], [], T0 - H, now,
                verdict=signal,
            )  # fmt: skip

        self.assertEqual(check(T0 + 15 * M, self.QUIET)['step'], 'probe')  # p50 7: today's
        slow = {**self.QUIET, 'p50Min': 25.0}
        self.assertEqual(check(T0 + 15 * M, slow)['status'], 'quiet')
        self.assertEqual(check(T0 + 25 * M, slow)['step'], 'probe')


class InFlightTests(unittest.TestCase):
    """(g) A long request in flight while the model's demand is low: no test request and no
    restart. The serving-now guard (208d95b) holds every step the ladder would take (the session
    trigger here, its timings scaled for the model), and G11's busy gate holds its own probe and
    restart; W8's demand reading only feeds the ladder (and G11's restart gate)."""

    def setUp(self):
        self.h = History(':memory:')
        OptimizerStore(self.h)
        self.store = FakeStore(self.h)
        self.serving = sn.ServingNow()
        self.state = {}
        self.signal = {
            'code': 'base_only',
            'model': 'ternary-bonsai-2-27b',
            'basePaid': True,
            'demandHeld': True,
            'silenceSeconds': 0,
            'quiet': {'source': 'this Mac', 'p50Min': 7.0, 'p95Min': 82.0},
        }
        self.o = SimpleNamespace(
            store=self.store,
            home='/tmp',
            lock=threading.RLock(),
            detail='',
            last_demand_decision=None,
            tracking=lambda raw, now, cleared=True: {'counting': True},
            dispatch_stall_restart=Mock(return_value=True),
            serving_now=self.serving,
            guardian_budget=Mock(),
            guardian_verdict=SimpleNamespace(stall_signal=lambda now: self.signal),
            read_state=lambda: self.state['raw'],
        )
        model = 'ternary-bonsai-2-27b'
        self.start = T0 - 10 * M  # this session's start
        for i in range(int((T0 + 3600 - self.start) // 60)):
            self.h.db.execute(
                'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('acct', 'mac', self.start + i * 60, model, 60, 0, 0, 0),
            )
        # Low demand: 0.1 requests per warm provider, under the restart's 0.33 bar.
        for at in range(self.start - 1800, T0 + 3600, 30):
            self.h.db.execute(
                'INSERT OR REPLACE INTO opt_network VALUES(?,?,?,?,?,?)',
                (at, model, 10, 0, 100, 100),
            )
        self.route = Mock(return_value={'kind': 'self-route', 'ok': True, 'code': 'served'})
        self.local = Mock()
        self.control = StallControl(
            self.o, keychain=lambda: None, route=self.route, local=self.local
        )
        self.live = {'account': 'acct', 'device': 'mac'}

    def tearDown(self):
        self.h.close()

    def daemon(self, at, active=True):
        return serving_daemon(at, active=active, started_at=self.start)

    def tick(self, at, raw):
        self.signal['silenceSeconds'] = at - self.start
        model = 'ternary-bonsai-2-27b'
        return self.control.tick(at, {'mode': 'demand'}, self.live, raw, model, [], {})

    def test_a_long_request_in_flight_gets_no_test_request_and_no_restart(self):
        last = T0
        for at in range(T0 + 15, T0 + 50 * M + 1, 15):
            run(self.serving, last, at - last, raw=self.daemon, gpu={PID: 95.0})
            last = at
            raw = self.state['raw'] = self.daemon(at)
            self.assertFalse(self.tick(at, raw))
        self.assertEqual(self.control.snapshot(last)['status'], 'serving')
        self.assertEqual([e[0] for e in self.store.events], [])
        self.route.assert_not_called()
        self.local.assert_not_called()
        self.o.dispatch_stall_restart.assert_not_called()
        # G11: the same request holds its test request and restart (gate.busy) whatever the
        # demand reading says; W8's 'low' gate would hold only the restart.
        obs = {'serving': {'readAt': last, 'hold': sn.HOLD_CODE}}
        for action in ('probe', 'restart'):
            self.assertEqual(gsp.busy_held(action, obs, last), 'gate.busy')
        health = {'sub': 'verdict'}
        gate = {'verdict': {'code': 'base_only'}, 'stall': {'demandGate': 'low'}}
        self.assertIsNone(gsp.demand_gate('probe', 'stall', gate, health))
        self.assertEqual(gsp.demand_gate('restart', 'stall', gate, health), 'demand.low')

    def test_the_same_quiet_without_a_request_in_flight_is_probed(self):
        raw = None
        for at in range(T0 + 15, T0 + 10 * M + 1, 15):
            raw = self.state['raw'] = self.daemon(at, active=False)
            self.serving.observe(raw, {PID: 1.0}, at)
            self.tick(at, raw)
        self.assertIn('stall-probe', [e[0] for e in self.store.events])


class ShadowTests(unittest.TestCase):
    """G11 reads the same scaled times: the runtime passes them (stall.suspectSeconds and
    confirmSeconds from stall_recovery.quiet_seconds); the pure plan never goes below today's."""

    def obs(self, minutes, suspect=None, confirm=None, probe=None):
        verdict = {
            'code': 'base_only',
            'minutes': minutes,
            'since': NOW - minutes * M,
            'demand': {'present': True, 'held': True},
            'peers': {'busy': False},
            'lastJobAt': NOW - minutes * M,
        }
        stall = {'dueJobs': 5.0, 'suspectSeconds': suspect, 'confirmSeconds': confirm,
                 'lastProbeAt': probe}  # fmt: skip
        return verdict, {'warm': ['a'], 'authorized': True}, {'stall': stall, 'network': {}}

    def test_suspected_and_confirmed_at_the_scaled_times(self):
        probe = NOW - 20 * M
        v, local, obs = self.obs(30, probe=probe)
        self.assertEqual(gsp.stall_state(v, local, obs, NOW)['state'], 'stall_confirmed')
        quiet = {'p50Min': 7.0, 'p95Min': 82.0}
        suspect = sr.quiet_seconds(gsp.STALL_SUSPECT_SECONDS, quiet, 'probe')
        confirm = sr.quiet_seconds(gsp.STALL_CONFIRM_SECONDS, quiet, 'restart')
        self.assertEqual((suspect, confirm), (10 * M, 45 * M))
        v, local, obs = self.obs(30, suspect, confirm, probe=probe)
        self.assertEqual(gsp.stall_state(v, local, obs, NOW)['state'], 'stall_suspected')
        v, local, obs = self.obs(45, suspect, confirm, probe=probe)
        self.assertEqual(gsp.stall_state(v, local, obs, NOW)['state'], 'stall_confirmed')
        # Never below today's, whatever the runtime passes.
        v, local, obs = self.obs(5, 60, 60)
        self.assertIsNone(gsp.stall_state(v, local, obs, NOW))

    def test_the_runtime_passes_the_verdicts_quiet_on(self):
        result = {
            'verdict': {
                'at': NOW,
                'code': 'base_only',
                'quiet': {'normal': True, 'p50Min': 7.0, 'p95Min': 82.0, 'source': 'this Mac',
                          'usualGapMin': 60},  # fmt: skip
            }
        }
        quiet = gs.verdict_input(result)['quiet']
        want = {
            'normal': True,
            'p50Min': 7.0,
            'p95Min': 82.0,
            'horizonMin': None,
            'floorMin': None,
            'source': 'this Mac',
        }
        self.assertEqual(quiet, want)
        stated = {k: v for k, v in quiet.items() if v is not None}
        self.assertEqual(gsp.clean(quiet, gsp.SPEC['verdict']['quiet']), stated)
        self.assertIsNone(gs.verdict_input({'verdict': {'code': 'earning'}})['quiet'])


class MenuBarTests(unittest.TestCase):
    def test_no_alert_within_the_models_normal_quiet(self):
        verdict = {'code': 'base_only', 'minutes': 36, 'reasons': ['demand_held', 'no_paid_jobs']}
        self.assertEqual(mg.from_verdict(verdict, True, 15)[1], 'alert')
        verdict['quiet'] = {'normal': True, 'usualGapMin': 60, 'source': 'this Mac'}
        state, icon, words = mg.from_verdict(verdict, True, 15)
        self.assertEqual((state, icon), ('idle', 'plain'))
        self.assertEqual(words, 'Waiting for paid jobs 36 min')


if __name__ == '__main__':
    unittest.main()
