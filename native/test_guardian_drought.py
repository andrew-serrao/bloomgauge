"""b53 add-on, class drought (Andrew Oct 3 ~16:20: "qwen 3.8 got no jobs for a long time even
though load/warm provider was ideal and demand was 6x+ above normal ... we should have something
built in for situations like this"), and the normal-quiet table on every Mac class.

15:00:37-16:25 no paid job on Qwen3.8 while its demand held at ~1 request per warm Mac and the 5
dedicated M5 Pro 48 GB Macs on it got none either; the verdict trigger only sent its test request,
so nothing moved until the Manager went home at 16:25. Now: Macs like this one loaded on the
model and idle too (>= 3 of them in this cell, else on this chip at any memory; never zero), for
>= 6 windows and 30 minutes, while demand per warm Mac is high, mean the ladder skips the test
request and restart and takes the escape; the Manager ends its trip on that model, and where
BloomGauge may not pick the model there is one notice. Every chip and memory size the same way."""

import pathlib
import threading
import unittest
import unittest.mock
from types import SimpleNamespace
from unittest.mock import Mock

import guardian_quiet as gq
import guardian_shadow as gs
import guardian_shadow_plan as gsp
import guardian_verdict as gv
import manager
import serving_now as sn
import stall_control
import stall_recovery as sr
from history import History
from optimizer_store import OptimizerStore
from stall_control import StallControl
from test_guardian_quiet import NOW, QWEN, qwen_history
from test_guardian_verdict import ACCOUNT, DEVICE, Mac, daemon
from test_serving_now import PID, run
from test_serving_now import daemon as serving_daemon
from test_stall_recovery import FakeStore, T0, flow, network, silent

STUB = pathlib.Path(__file__).with_name('guardian_normal_quiet_stub.json')
M, H = 60, 3600
CLASSES = ('M2 Max|64', 'M1 Pro|32', 'M4 Max|128', 'M5 Pro|48', 'M4|24')


def windows(start, end, model='a', cell='M5 Pro|48', cell_rates=(0,) * 5, chip_rates=None):
    """This Mac's 5-minute public windows (network_evidence.own_windows): work before `start`,
    none from then to `end`, its cell's peers at `cell_rates` and its chip's at `chip_rates`
    requests an hour (callable: by window end)."""

    def rates(value, at):
        return tuple(value(at) if callable(value) else value)

    def window(at, requests):
        cell_now = rates(cell_rates, at)
        return {
            'at': at,
            'start': at - 300,
            'model': model,
            'cell': cell,
            'dedicated': True,
            'requests': requests,
            'trusted': True,
            'peers': len(cell_now),
            'peer_rates': cell_now,
            'chip_rates': rates(chip_rates if chip_rates is not None else cell_rates, at),
            'all_rates': cell_now,
        }

    out = [window(start - i * 300, 20) for i in (2, 1, 0)]
    at = start + 300
    while at <= end:
        out.append(window(at, 0))
        at += 300
    return out


class TableWideningTests(unittest.TestCase):
    """Strategy Lab's table per class: 'M5 Pro|48' / 'M5 Pro|33-64' -> 'family:M5|33-64' -> '*'
    -> today's; past this Mac's own class the percentiles grow with a slower Mac's requests."""

    def setUp(self):
        self.q = gq.NormalQuiet(STUB)

    def base(self, hardware, pressure=1.0):
        return self.q.baseline(lambda *a: [], '', '', QWEN, hardware, pressure, NOW)

    def test_every_class_reads_the_table_its_own_way(self):
        found = {c: self.base(c) for c in CLASSES + ('M3 Max|128',)}
        level = lambda c: (found[c]['level'], found[c]['p95Min'])  # noqa: E731
        self.assertEqual(level('M3 Max|128'), ('class', 35))
        self.assertEqual(level('M5 Pro|48'), ('family', 33.0))
        # The all-Macs cell (600 GB/s Macs, 2 min a request) on slower Macs: + 2 x (600/bw - 1).
        self.assertEqual(level('M2 Max|64'), ('all', 31.0))
        self.assertEqual(found['M1 Pro|32']['p95Min'], 34.0)  # its family cell is thin
        self.assertEqual(found['M4 Max|128']['p95Min'], 30.2)
        self.assertEqual(found['M4|24']['p95Min'], 38.0)  # 120 GB/s
        self.assertEqual(found['M5 Pro|48']['peersLoadedP10'], 3)
        self.assertEqual(found['M2 Max|64']['peersLoadedP10'], 12)
        self.assertIsNone(self.base('M2 Max|64', pressure=9.0))  # thin everywhere: today's

    def test_keys_widen_narrowest_first(self):
        self.assertEqual(
            [k for k, _ in gq.table_keys('M1 Pro|32')],
            ['M1 Pro|32', 'M1 Pro|17-32', 'family:M1|17-32', '*'],
        )
        self.assertEqual([k for k, _ in gq.table_keys('M5 Ultra|256')][2], 'family:M5|over-128')
        self.assertEqual(gq.table_keys(None), [('*', 'all')])


class ClassDroughtTests(unittest.TestCase):
    def test_idle_peers_in_this_cell_for_30_minutes_on_every_class(self):
        for cell in CLASSES:
            w = windows(T0, T0 + 30 * M, cell=cell, cell_rates=(0,) * 4)
            d = sr.class_drought(w, 'a', T0 + 30 * M)
            self.assertEqual((d['level'], d['peers'], d['windows']), ('cell', 4, 6), cell)
            self.assertEqual(d['since'], T0)
            self.assertIsNone(sr.class_drought(w, 'a', T0 + 25 * M), cell)  # 5 windows

    def test_a_thin_cell_widens_to_its_chip_and_never_to_zero_peers(self):
        w = windows(T0, T0 + 30 * M, cell='M2 Max|64', cell_rates=(0,) * 2, chip_rates=(0,) * 3)
        d = sr.class_drought(w, 'a', T0 + 30 * M)
        self.assertEqual((d['level'], d['peers']), ('chip', 3))
        self.assertIn('M2 Max Macs at any memory', sr.drought_text('a', d))
        for cell_rates, chip_rates in (((0, 0), (0, 0)), ((), ()), ((0,), ())):
            w = windows(
                T0, T0 + 30 * M, cell='M1 Pro|32', cell_rates=cell_rates, chip_rates=chip_rates
            )
            self.assertIsNone(sr.class_drought(w, 'a', T0 + 30 * M))

    def test_busy_peers_a_late_request_or_the_tables_few_macs_are_no_drought(self):
        busy = windows(T0, T0 + 30 * M, cell_rates=(120, 0, 0, 0, 0, 90))
        self.assertIsNone(sr.class_drought(busy, 'a', T0 + 30 * M))
        # Long requests: most windows empty, but each peer paid ~24 requests an hour on average.
        lumpy = windows(T0, T0 + 35 * M, cell_rates=lambda at: (0,) * 4 if at % 600 else (48,) * 4)
        self.assertIsNone(sr.class_drought(lumpy, 'a', T0 + 35 * M))
        with unittest.mock.patch.object(sr, 'DROUGHT_MAX_MEAN_REQ_H', 1e9):
            self.assertIsNotNone(sr.class_drought(lumpy, 'a', T0 + 35 * M))  # the median alone
        just_now = lambda at: (12,) * 4 if at == T0 + 1800 else (0,) * 4  # noqa: E731
        late = windows(T0, T0 + 30 * M, cell_rates=just_now)
        self.assertIsNone(sr.class_drought(late, 'a', T0 + 30 * M))  # one got work just now
        idle = windows(T0, T0 + 30 * M, cell_rates=(0,) * 4)
        self.assertIsNone(sr.class_drought(idle, 'a', T0 + 30 * M, table_peers=2))
        self.assertIsNotNone(sr.class_drought(idle, 'a', T0 + 30 * M, table_peers=3))

    def test_demand_must_be_high_and_not_fallen(self):
        self.assertTrue(sr.drought_demand(True, 1.0))
        self.assertTrue(sr.drought_demand(None, 0.4))
        self.assertFalse(sr.drought_demand(True, 0.1))
        self.assertFalse(sr.drought_demand(False, 2.0))
        self.assertFalse(sr.drought_demand(True, None))


def qwen_afternoon(now, peers=True, active=100, cell='M5 Pro|48'):
    """Oct 3: slow work until T0 (15:00:37), then none; Qwen3.8's demand ~1 request per warm Mac,
    the verdict's base_only (probe-only), its test request at T0 + 15 min already taken."""
    rows = flow('a', 30, 2) + silent('a', minutes=120)
    signal = {
        'code': 'base_only',
        'model': 'a',
        'basePaid': True,
        'demandHeld': True,
        'silenceSeconds': now - T0,
        'quiet': {'p50Min': 6.6, 'p95Min': 94.0, 'normal': now - T0 < 60 * M},
    }
    return sr.assess(
        [m for m in rows if m['at'] + 60 <= now],
        network('a', end=T0 + 3 * H, active=active, warm=100),
        [{'at': T0 + 15 * M, 'step': 'probe', 'model': 'a'}],
        [],
        T0 - H,
        now,
        peers=windows(T0, now, cell=cell, cell_rates=(0,) * 5) if peers else None,
        verdict=signal,
    )


class AssessTests(unittest.TestCase):
    def test_andrews_afternoon_escapes_at_30_minutes_not_85(self):
        r = qwen_afternoon(T0 + 29 * M)
        self.assertIsNone(r['step'])
        r = qwen_afternoon(T0 + 30 * M)
        self.assertEqual((r['step'], r['trigger'], r['shadow']), ('escape', 'drought', None))
        self.assertTrue(sr.VERDICT_PROBE_ONLY)  # the escape goes anyway
        self.assertIn('Macs like yours on A are getting no work either', r['reason'])
        self.assertIn('5 similar Macs, none in 30 min', r['reason'])
        self.assertEqual(r['drought']['level'], 'cell')

    def test_without_the_peers_or_with_low_demand_the_verdict_trigger_as_before(self):
        r = qwen_afternoon(T0 + 30 * M, peers=False)
        self.assertEqual((r['trigger'], r['step']), ('verdict', None))  # waiting for its restart
        r = qwen_afternoon(T0 + 30 * M, active=10)  # 0.1 per warm Mac: a quiet network
        self.assertNotEqual(r['trigger'], 'drought')

    def test_after_the_escape_the_ladder_holds(self):
        attempts = [
            {'at': T0 + 15 * M, 'step': 'probe', 'model': 'a'},
            {'at': T0 + 30 * M, 'step': 'escape', 'model': 'a'},
        ]
        rows = flow('a', 30, 2) + silent('a', minutes=120)
        now = T0 + 30 * M + sr.ESCAPE_UNMOVED_SECONDS
        r = sr.assess(
            [m for m in rows if m['at'] + 60 <= now], network('a', end=T0 + 3 * H), attempts, [],
            T0 - H, now, peers=windows(T0, now, cell_rates=(0,) * 5),
            verdict={'code': 'base_only', 'model': 'a', 'basePaid': True, 'demandHeld': True,
                     'silenceSeconds': now - T0},
        )  # fmt: skip
        self.assertEqual((r['trigger'], r['step']), ('drought', 'hold'))


class ControlTests(unittest.TestCase):
    """StallControl.tick: the Manager's own trip ends (escape), its home or the Guardian's model
    gets one notice, Manager off gets one notice, and never while a request is in flight."""

    def setUp(self):
        self.h = History(':memory:')
        OptimizerStore(self.h)
        self.store = FakeStore(self.h)
        self.serving = sn.ServingNow()
        self.model = 'ternary-bonsai-2-27b'
        self.start = T0 - 2 * H
        self.now = T0 + 31 * M
        self.signal = {
            'code': 'base_only',
            'model': self.model,
            'basePaid': True,
            'demandHeld': True,
            'silenceSeconds': self.now - T0,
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
            network_evidence=SimpleNamespace(
                own_windows=lambda now: windows(T0, now, model=self.model, cell_rates=(0,) * 4)
            ),
            read_state=lambda: serving_daemon(self.now, active=False, started_at=self.start),
        )
        for i in range(int((T0 + 3 * H - self.start) // 60)):
            at = self.start + i * 60
            self.h.db.execute(
                'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('acct', 'mac', at, self.model, 60, 2 if at < T0 else 0, 0, 0),
            )
        for at in range(self.start - 1800, T0 + 3 * H, 30):
            self.h.db.execute(
                'INSERT OR REPLACE INTO opt_network VALUES(?,?,?,?,?,?)',
                (at, self.model, 100, 0, 100, 100),
            )
        self.control = StallControl(self.o, keychain=lambda: None, route=Mock(), local=Mock())
        self.live = {'account': 'acct', 'device': 'mac'}

    def tearDown(self):
        self.h.close()

    def tick(self, settings, scope=None, active=False):
        raw = serving_daemon(self.now, active=active, started_at=self.start)
        if active:
            run(self.serving, self.now - 120, 120, raw=lambda t: serving_daemon(
                t, started_at=self.start), gpu={PID: 95.0})  # fmt: skip
        else:
            self.serving.observe(raw, {PID: 1.0}, self.now)
        tick = self.control.tick
        return tick(self.now, settings, self.live, raw, self.model, [], {}, scope=scope)

    def kinds(self):
        # 'stall-shadow': the verdict's aside, logged while another trigger owns the episode.
        return [e[0] for e in self.store.events if e[0] != 'stall-shadow']

    def notice(self):
        return next(e[-1] for e in self.store.events if e[0] == 'stall-hold')

    def test_the_managers_own_trip_on_the_model_ends(self):
        trip = {'target': self.model, 'startedAt': T0 - H, 'kind': 'evidence'}
        settings = {'mode': 'demand', 'manager': {'excursion': trip}}
        self.tick(settings)
        self.assertEqual(self.kinds(), ['stall-escape'])
        found = self.control.drought(self.now)
        self.assertEqual((found['model'], found['level'], found['peers']), (self.model, 'cell', 4))
        self.o.dispatch_stall_restart.assert_not_called()
        end = manager.excursion_end(settings, trip, self.now, {'drought': found})
        self.assertEqual(end[0], 'class-drought')
        self.assertIn('no work on it either', end[1])
        # Your trial never ends this way.
        mine = {**trip, 'kind': manager.TRIAL_KIND, 'maxMinutes': 600}
        self.assertIsNone(manager.excursion_end(settings, mine, self.now, {'drought': found}))
        self.assertIsNone(manager.drought_end({**trip, 'target': 'other'}, {'drought': found}))

    def test_the_managers_home_or_the_guardians_model_gets_one_notice(self):
        for settings, scope in (({'mode': 'demand'}, None), ({'mode': 'manual'}, 'manual')):
            self.store.events.clear()
            self.h.db.execute('DELETE FROM opt_events')
            self.control.status = {}
            # Each case is its own Mac: no Manager on → off change between them (59's quiet window).
            self.control.mode_seen = None
            self.tick(settings, scope=scope)
            self.assertEqual(self.kinds(), ['stall-hold'])
            text = self.notice()
            self.assertIn('getting no work either', text)
            self.assertTrue(text.endswith(stall_control.DROUGHT_MOVE_WORDS))
            self.assertNotIn('darkbloom ', text.lower().replace('darkbloom’', ''))
            self.o.dispatch_stall_restart.assert_not_called()

    def test_a_24_gb_mac_where_nothing_else_fits_gets_the_notice_only(self):
        self.o.network_evidence = SimpleNamespace(
            own_windows=lambda now: windows(T0, now, model=self.model, cell='M4|24',
                                            cell_rates=(0,) * 3)  # fmt: skip
        )
        self.tick({'mode': 'demand'})
        self.assertEqual(self.kinds(), ['stall-hold'])
        self.assertIn('3 similar Macs', self.notice())

    def test_manager_off_one_notice_and_never_a_command(self):
        settings = {'mode': 'observe'}
        self.tick(settings)
        self.assertEqual(self.kinds(), ['stall-hold'])
        self.now += 120
        self.tick(settings)
        self.assertEqual(self.kinds(), ['stall-hold'])  # once per drought
        self.o.dispatch_stall_restart.assert_not_called()

    def test_never_while_a_request_is_in_flight(self):
        for settings in ({'mode': 'demand'}, {'mode': 'observe'}):
            self.store.events.clear()
            self.control.drought_at = -1e18
            self.tick(settings, active=True)
            self.assertEqual(self.kinds(), [], settings)


class VerdictAndShadowTests(unittest.TestCase):
    def test_the_verdict_reads_the_drought_and_g11_takes_no_repair(self):
        mac = Mac(self)
        qwen_history(mac, end=NOW - 3 * H)
        last = NOW - 35 * M
        mac.covered(NOW - 30 * 86400, NOW - 20)
        mac.awake(NOW - 3 * H, NOW)
        mac.ready(NOW - 3 * H, NOW, model=QWEN)
        mac.jobs(NOW - 3 * H, last, every=30, model=QWEN)
        mac.base(NOW - 3 * H, NOW)
        mac.network(NOW - 3 * H, NOW, active=100.0, warm=100.0, model=QWEN)
        raw = {**daemon(NOW, NOW - 5 * H), 'advertised_models': [QWEN], 'warm_models': [QWEN]}
        peers = windows(last + 60, NOW - 60, model=QWEN, cell_rates=(0,) * 5)
        v = mac.verdict(NOW, raw=raw, peers=peers).current()
        self.assertEqual(v['code'], 'base_only')
        self.assertEqual((v['drought']['level'], v['drought']['peers']), ('cell', 5))
        self.assertFalse(v['quiet']['normal'])  # a drought is no normal quiet
        vin = gs.verdict_input({'verdict': v})
        self.assertEqual(vin['drought'], {'active': True, 'level': 'cell', 'peers': 5})
        self.assertEqual(gsp.clean(vin['drought'], gsp.SPEC['verdict']['drought']), vin['drought'])
        local = {'warm': [QWEN], 'authorized': True}
        obs = {'stall': {'dueJobs': 9.0, 'lastProbeAt': NOW - 20 * M}, 'network': {}}
        self.assertIsNone(gsp.stall_state(vin, local, obs, NOW))
        vin['drought'] = None
        self.assertEqual(gsp.stall_state(vin, local, obs, NOW)['state'], 'stall_confirmed')


if __name__ == '__main__':
    unittest.main()


class InFlightPeerTests(unittest.TestCase):
    """Oct 3 15:00-16:25: the public counter (requests_served) moves only when a request finishes,
    so the 5 dedicated M5 Pro 48 GB peers on Qwen3.8 read a median of 0 requests an hour while
    2.5-4.4 of them were serving a request at every poll. Peers in flight are busy: the peer trigger (test
    request, then restart at today's 10/20 min), never a drought."""

    def windows(self, serving, cell='M5 Pro|48', mine=False):
        w = windows(T0, T0 + 25 * M, cell=cell, cell_rates=(0, 0, 0, 12, 24))
        for x in w:
            x.update(peer_serving=serving, chip_serving=serving, all_serving=serving)
            x['serving'] = mine and x['requests'] == 0
        return w

    def test_the_counter_reads_idle_the_status_reads_busy(self):
        idle_by_count = sr.peer_stall(self.windows(None), 'a', T0 + 25 * M)
        self.assertFalse(idle_by_count['busy'])  # the old reading (median 0 req/h)
        peer = sr.peer_stall(self.windows(3), 'a', T0 + 25 * M)
        self.assertTrue(peer['busy'])
        self.assertEqual(peer['servingShare'], 0.6)
        self.assertIn('were working on requests 60% of the time', sr.peer_sentence(peer, 1500))
        self.assertFalse(sr.peer_stall(self.windows(1), 'a', T0 + 25 * M)['busy'])  # 20%

    def test_peers_in_flight_are_no_drought(self):
        w = windows(T0, T0 + 30 * M, cell='M2 Max|64', cell_rates=(0,) * 4)
        self.assertIsNotNone(sr.class_drought(w, 'a', T0 + 30 * M))
        for x in w:
            x['peer_serving'] = 2
        self.assertIsNone(sr.class_drought(w, 'a', T0 + 30 * M))

    def test_this_macs_own_request_in_flight_is_not_quiet(self):
        self.assertEqual(sr.quiet_run(self.windows(3, mine=True), 'a', T0 + 25 * M), [])

    def test_network_evidence_counts_peers_serving(self):
        import network_evidence as ne

        def snap(served, status):
            return {
                'id': 'p%d' % i, 'status': status, 'current_model': 'a', 'models': ['a'],
                'requests_served': served, 'tokens_generated': served * 100,
                'chip_family': 'M5', 'chip_tier': 'Pro', 'memory_gb': 48,
            }  # fmt: skip

        prev, cur = [], []
        for i in range(5):
            prev.append(snap(10, 'online'))
            cur.append(snap(10, 'serving' if i < 3 else 'online'))
        i = 9
        prev.append(snap(5, 'online'))
        cur.append(snap(5, 'online'))
        groups, own = ne.diff(ne.compact(prev), ne.compact(cur), 300, {'p9'})
        self.assertEqual(groups[('M5 Pro|48', 'a', True)][3], 3)
        self.assertFalse(own[4])


class ReviewFixTests(unittest.TestCase):
    """Adversary review of 034f7ad (Oct 3): one test per fix."""

    def test_1_a_cell_usable_only_by_its_horizon_never_breaks_the_verdict(self):
        base = {'source': 'Macs like yours', 'level': 'all', 'p50Min': None, 'p90Min': None,
                'p95Min': None, 'horizonMin': 40, 'floorMin': None}  # fmt: skip
        view = gv.quiet_view(base)
        self.assertEqual((view['usualGapMin'], view['warnMinutes']), (40, 40.0))
        self.assertIsInstance(gv.quiet_view(dict(base, p90Min=33.4))['usualGapMin'], int)
        mac = Mac(self)
        mac.covered(NOW - 86400, NOW - 20)
        mac.awake(NOW - 3 * H, NOW)
        mac.ready(NOW - 3 * H, NOW)
        mac.jobs(NOW - 3 * H, NOW - 25 * M)
        mac.base(NOW - 3 * H, NOW)
        mac.network(NOW - 3 * H, NOW)
        guardian = mac.verdict(NOW, raw=daemon(NOW, NOW - 5 * H))
        guardian.normal_quiet = SimpleNamespace(baseline=lambda *a, **k: dict(base))
        v = guardian.current()  # raised TypeError (%d of None) before
        self.assertEqual(v['code'], 'base_only')
        self.assertTrue(v['quiet']['normal'])
        self.assertIn('gaps up to about 40 min', v['detail'])

    def own(self, minutes, peers_busy=True):
        """This Mac's status 'serving' for `minutes` with nothing finished; its peers working."""
        w = windows(T0, T0 + minutes * M, cell_rates=(0, 0, 30, 30, 30))
        for x in w:
            x.update(serving=x['requests'] == 0, peer_serving=4 if peers_busy else 0,
                     chip_serving=4 if peers_busy else 0, all_serving=4 if peers_busy else 0)
        return w

    def test_2_this_macs_own_serving_status_stops_masking_at_the_cap(self):
        self.assertEqual(sr.OWN_SERVING_CAP_SECONDS, sn.MAX_REQUEST_SECONDS)
        self.assertEqual(sr.quiet_run(self.own(60), 'a', T0 + 60 * M), [])
        run = sr.quiet_run(self.own(95), 'a', T0 + 95 * M)
        self.assertEqual(len(run), 19)
        self.assertTrue(sr.peer_stall(self.own(95), 'a', T0 + 95 * M)['busy'])

    def test_3_peers_stuck_serving_with_nothing_finished_are_not_busy(self):
        w = windows(T0, T0 + 40 * M, cell_rates=(0,) * 5)
        for x in w:
            x.update(peer_serving=5, chip_serving=5, all_serving=5)
        self.assertFalse(sr.peer_stall(w, 'a', T0 + 40 * M)['busy'])
        w[-1]['peer_rates'] = (0, 0, 0, 0, 12)  # one finished in the last 30 min
        self.assertTrue(sr.peer_stall(w, 'a', T0 + 40 * M)['busy'])

    def test_4_no_trip_back_to_the_model_within_the_cooldown(self):
        import excursions

        trip = {'target': 'q', 'from': 'g', 'startedAt': T0 - H, 'kind': 'evidence'}
        m = {'excursion': trip}
        end = manager.excursion_end({'manager': m}, trip, T0, {'drought': {'model': 'q'}})
        manager.end_excursion_in(m, end[1], T0, end[0])
        manager.finish_excursion(m, T0, end[1])
        self.assertEqual(m['excursionHolds']['q']['code'], 'class-drought')
        self.assertIn('q', excursions.holds(m, T0 + excursions.COOLDOWN_SECONDS - 1))
        self.assertNotIn('q', excursions.holds(m, T0 + excursions.COOLDOWN_SECONDS + 1))

    def test_5_a_thin_cells_longest_gap_never_raises_the_tail(self):
        # Strategy Lab's v1 table (Oct 3), which had the case: v2 (58) has enough Qwen gaps on
        # M5 Pro 48 for a class cell.
        q = gq.NormalQuiet(pathlib.Path(__file__).with_name('normal_quiet_v1_fixture.json'))
        cell, level, floor = gq.table_cell(q.load_table(), QWEN, 'M5 Pro|48', 1)
        self.assertEqual((level, floor), ('family', 60.0))  # the thin cell's p90, not 1,375
        _, _, floor = gq.table_cell(q.load_table(), 'gemma-4-26b-qat-4bit', 'M4 Max|128', 1)
        self.assertIsNone(floor)  # thin, no p90: nothing (it had seen 190)

    def test_7_a_cell_below_resolution_is_todays_timing_not_missing(self):
        good = {'p50Min': 10.0, 'p90Min': 10.0, 'p95Min': 10.0, 'thin': False,
                'belowResolution': True}  # fmt: skip
        wide = {'p50Min': 20.0, 'p90Min': 50.0, 'p95Min': 70.0, 'thin': False}
        cells = {'family:M2|33-64': {'0': good}, '*': {'0': wide}}
        t = gq.parse_table({'demandBins': [0, 1], 'resolutionMin': 10.0, 'models': {'a': cells}})
        cell, level, _ = gq.table_cell(t, 'a', 'M2 Max|64', 0)
        self.assertEqual((level, cell['p95Min'], cell['todays']), ('family', None, True))
        q = gq.NormalQuiet(STUB)
        q.load_table = lambda: t
        base = q.baseline(lambda *a: [], '', '', 'a', 'M2 Max|64', 0.5, NOW)
        for rung, today in (('probe', 15 * M), ('restart', 25 * M), ('warn', 15 * M)):
            self.assertEqual(sr.quiet_seconds(today, base, rung), today)


class FakeAndFinishedRateTests(unittest.TestCase):
    def test_6_the_fake_says_serving_only_while_a_request_is_in_flight(self):
        import fake_darkbloom as fd

        model = fd.GEMMA
        now = [T0]
        proc = SimpleNamespace(registered_at=T0 - H, models=[model], trusted_at=T0 - H,
                               warm={model: T0}, active_until=0, untrusted_until=None)  # fmt: skip
        catalog = SimpleNamespace(catalog=[{'id': model, 'active': True}])
        clock = SimpleNamespace(time=lambda: now[0])
        mac = SimpleNamespace(name='m', clock=clock, network=catalog)
        fake = SimpleNamespace(proc=proc, asleep=False, offline=False, mac=mac, key='k',
                               runtime_caps=set(fd.MODELS[model].caps), trust_events=None,
                               attest_only=False, holds={})  # fmt: skip
        fake.busy = lambda p: fd.FakeDarkbloom.busy(fake, p)
        self.assertEqual(fd.FakeDarkbloom.roster_row(fake)['status'], 'online')
        proc.active_until = T0 + 2
        self.assertEqual(fd.FakeDarkbloom.roster_row(fake)['status'], 'serving')

    def test_6_a_run_through_network_evidence_finished_requests_still_make_peers_busy(self):
        """Short requests, none in flight at the snapshots: the finished-rate path alone."""
        import network_evidence as ne
        from datetime import datetime, timezone

        h = History(':memory:')
        self.addCleanup(h.close)
        evidence = ne.NetworkEvidence(h, self_ids=lambda: ['me'])

        def provider(pid, served):
            return {'id': pid, 'status': 'online', 'current_model': 'a', 'models': ['a'],
                    'requests_served': served, 'tokens_generated': served * 50,
                    'chip_family': 'M5', 'chip_tier': 'Pro', 'memory_gb': 48,
                    'trust_level': 'hardware'}  # fmt: skip

        start = T0 - 10 * M
        for i in range(10):
            at = start + i * 300
            stamp = datetime.fromtimestamp(at, timezone.utc).isoformat().replace('+00:00', 'Z')
            mine = 5  # this Mac: nothing finished in any window
            peers = [provider('p%d' % k, 100 + i * 10) for k in range(5)]  # 120 req/h each
            snapshot = {'snapshot_at': stamp, 'providers': peers + [provider('me', mine)]}
            evidence.observe(snapshot, at)
        w = evidence.own_windows(start + 9 * 300)
        self.assertTrue(w and all(x['peer_serving'] == 0 for x in w))
        peer = sr.peer_stall(w, 'a', start + 9 * 300)
        self.assertTrue(peer['busy'])
        self.assertEqual(peer['servingShare'], 0.0)
        self.assertEqual(peer['peerReqPerHour'], 120.0)
