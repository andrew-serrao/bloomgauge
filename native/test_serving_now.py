"""Serving now: no automatic restart or switch while Darkbloom works on a request (Oct 2 hotfix)."""

import json
import pathlib
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import menubar_glance as mg
import serving_now as sn
import stall_control
import stall_recovery
from demand_optimizer import policy
from history import History
from manager import DEFER_RETRY_SECONDS, REPAIR_QUIET_SECONDS, RETRY_SECONDS
from model_combinations import selection_key
from optimizer import Optimizer
from optimizer_store import OptimizerStore
from prewarm import WarmupError
from stall_control import StallControl
from test_stall_recovery import FakeStore, T0, flow, network, silent

PID = 4242
OTHER = 999  # another app on the GPU
MIN = 60


def daemon(now, active=True, served=7, version='0.9.17', pid=PID, **extra):
    """daemon-state.json as Darkbloom 0.9.14-0.9.17 write it (schema 1; 0.9.12 added
    request_work_pending; inference_active is in every version since 0.9.9)."""
    raw = {
        'schema': 1,
        'pid': pid,
        'version': version,
        'started_at': T0 - 9000,
        'written_at': now - 1,
        'current_model': 'ternary-bonsai-2-27b',
        'warm_models': ['ternary-bonsai-2-27b'],
        'advertised_models': ['ternary-bonsai-2-27b'],
        'inference_active': active,
        'request_work_pending': active,
        'stats': {'requests_served': served, 'tokens_generated': served * 100, 'usage_gaps': 0},
        'trust': {'status': 'online', 'trust_level': 'self_signed'},
    }
    raw.update(extra)
    return raw


def run(tracker, start, seconds, raw=None, gpu=None, step=1, own=False):
    """Observe once a second from `start` for `seconds`, as the collector does."""
    spell = None
    for at in range(start, start + seconds + 1, step):
        spell = tracker.observe(
            raw(at) if callable(raw) else daemon(at),
            gpu(at) if callable(gpu) else gpu,
            at,
            own=own,
        )
    return spell


class TrackerTests(unittest.TestCase):
    def test_a_request_making_progress_holds_repairs(self):
        t = sn.ServingNow()
        run(t, T0, 30, gpu={PID: 96.0})
        spell = sn.busy(daemon(T0 + 30), t.latest(T0 + 30), T0 + 30)
        self.assertEqual(
            (spell['basis'], spell['since'], spell['progressAt']), ('exact', T0, T0 + 30)
        )
        self.assertIn('working on a request', sn.reason(spell, T0 + 30))
        self.assertIsNone(sn.busy(daemon(T0 + 30, active=False), t.latest(T0 + 30), T0 + 30))

    def test_the_cap_counts_from_the_last_progress_not_the_start(self):
        """A 33K-token request on a 27B model can run 25-35 min; this one runs 50, progressing."""
        t = sn.ServingNow()
        run(t, T0, 50 * MIN, gpu={PID: 90.0}, step=5)
        now = T0 + 50 * MIN
        self.assertIsNotNone(sn.busy(daemon(now), t.latest(now), now))

    def test_a_hung_engine_holds_only_until_the_cap(self):
        """In flight, but Darkbloom's process does no GPU work: its last sign of progress is the
        request starting, and the hold ends NO_PROGRESS_SECONDS after it."""
        t = sn.ServingNow()
        idle = {PID: 0.0, OTHER: 80.0}  # another app busy on the GPU doesn't count
        run(t, T0, sn.NO_PROGRESS_SECONDS - 5, gpu=idle, step=5)
        at = T0 + sn.NO_PROGRESS_SECONDS - 5
        self.assertIsNotNone(sn.busy(daemon(at), t.latest(at), at))
        run(t, at + 5, 0, gpu=idle)
        at += 5
        self.assertIsNone(sn.busy(daemon(at), t.latest(at), at))
        # Without GPU readings the start is the only sign: the same cap.
        t = sn.ServingNow()
        run(t, T0, sn.NO_PROGRESS_SECONDS, gpu=None, step=5)
        at = T0 + sn.NO_PROGRESS_SECONDS
        self.assertIsNone(sn.busy(daemon(at), t.latest(at), at))

    def test_bloomgauges_own_request_is_no_progress(self):
        """A failed local test request never extends the hold: our own request starting isn't
        a sign of progress, and a hung engine shows no GPU work."""
        t = sn.ServingNow()
        run(t, T0, 60, gpu={PID: 0.0}, own=True)
        self.assertIsNone(sn.busy(daemon(T0 + 60), t.latest(T0 + 60), T0 + 60))
        # Nor is our own request's GPU work (BK Guardian, Oct 2).
        t = sn.ServingNow()
        run(t, T0, 60, gpu={PID: 90.0}, own=True)
        self.assertIsNone(sn.busy(daemon(T0 + 60), t.latest(T0 + 60), T0 + 60))
        # A real request with GPU work behind it does hold.
        run(t, T0 + 61, 10, gpu={PID: 70.0})
        self.assertIsNotNone(sn.busy(daemon(T0 + 71), t.latest(T0 + 71), T0 + 71))

    def test_a_hang_that_spins_the_gpu_is_released_at_the_hard_cap(self):
        """inference_active stuck true, GPU at 70%, counters frozen: every second looks like
        progress, so only MAX_REQUEST_SECONDS lets it go."""
        t = sn.ServingNow()
        run(t, T0, sn.MAX_REQUEST_SECONDS - 10, gpu={PID: 70.0}, step=10)
        at = T0 + sn.MAX_REQUEST_SECONDS - 10
        self.assertIsNotNone(sn.busy(daemon(at), t.latest(at), at))
        run(t, at + 10, 0, gpu={PID: 70.0})
        at += 10
        self.assertIsNone(sn.busy(daemon(at), t.latest(at), at))
        self.assertEqual(sn.check(daemon(at), t.latest(at), at)[1], 'busy-cap')
        # A Mac that keeps finishing requests is unaffected: each finish starts the clock again.
        t = sn.ServingNow()
        finishing = lambda at: daemon(at, served=7 + (at - T0) // 1200)  # one every 20 min
        run(t, T0, 2 * sn.MAX_REQUEST_SECONDS, raw=finishing, gpu={PID: 70.0}, step=10)
        at = T0 + 2 * sn.MAX_REQUEST_SECONDS
        self.assertIsNotNone(sn.busy(finishing(at), t.latest(at), at))

    def test_a_stale_daemon_state_holds_nothing(self):
        """inference_active counts only in a fresh daemon-state (state_fresh: written in the
        last 15 s, 45 s while it preloads), in the tick's reading and the collector's."""
        t = sn.ServingNow()
        run(t, T0, 60, gpu={PID: 90.0})
        stale = daemon(T0 + 60, written_at=T0 + 60 - 20)
        self.assertIsNone(sn.busy(stale, t.latest(T0 + 60), T0 + 60))
        run(t, T0 + 61, 5, raw=lambda at: daemon(at, written_at=T0 + 40), gpu={PID: 90.0})
        self.assertIsNone(t.latest(T0 + 66))

    def test_a_voluntary_move_waits_only_for_a_long_request(self):
        """A busy Mac's short requests keep finishing: switches go on as before (the drain lets
        them finish). One request with nothing finished for 2 minutes holds a move too."""
        t = sn.ServingNow()
        served = lambda at: daemon(at, served=7 + (at - T0) // 20)  # one finishes every 20 s
        run(t, T0, 600, raw=served, gpu={PID: 80.0})
        at = T0 + 600
        self.assertIsNotNone(sn.busy(served(at), t.latest(at), at))  # a repair waits
        self.assertIsNone(sn.busy(served(at), t.latest(at), at, voluntary=True))
        t = sn.ServingNow()
        run(t, T0, sn.VOLUNTARY_LONG_SECONDS, gpu={PID: 80.0})
        at = T0 + sn.VOLUNTARY_LONG_SECONDS
        self.assertIsNotNone(sn.busy(daemon(at), t.latest(at), at, voluntary=True))

    def test_darkbloom_0_9_14_and_0_9_17_both_say_so(self):
        for version, extra in (('0.9.14', {}), ('0.9.17', {'autopilot_phase': 'off'})):
            t = sn.ServingNow()
            raw = lambda at: daemon(at, version=version, **extra)
            run(t, T0, 60, raw=raw, gpu={PID: 88.0})
            self.assertEqual(sn.busy(raw(T0 + 60), t.latest(T0 + 60), T0 + 60)['basis'], 'exact')

    def test_the_gpu_proxy_without_the_field(self):
        """A daemon-state without inference_active: Darkbloom's own process busy on the GPU for
        a minute stands in; another app on the GPU never counts."""

        def raw(at):
            r = daemon(at)
            del r['inference_active'], r['request_work_pending']
            return r

        t = sn.ServingNow()
        run(t, T0, 120, raw=raw, gpu={PID: 0.0, OTHER: 97.0})
        self.assertIsNone(t.latest(T0 + 120))
        run(t, T0 + 121, sn.PROXY_MIN_SECONDS, raw=raw, gpu={PID: 85.0})
        at = T0 + 121 + sn.PROXY_MIN_SECONDS
        self.assertEqual(sn.busy(raw(at), t.latest(at), at)['basis'], 'proxy')

    def test_offline_or_stale_is_never_busy(self):
        for raw in (lambda at: {}, lambda at: daemon(at, written_at=at - 120)):
            t = sn.ServingNow()
            self.assertIsNone(run(t, T0, 60, raw=raw, gpu={PID: 90.0}))

    def test_watched_since_is_the_start_of_the_unbroken_readings(self):
        """What a spell's clock can't say: a sleep or an app restart keeps the spell but breaks the
        readings. A pause up to LATEST_SECONDS is the same run; a longer one begins a new run."""
        t = sn.ServingNow()
        self.assertIsNone(t.watched_since(T0))  # nothing read yet
        run(t, T0, 60, gpu={PID: 90.0}, step=5)
        self.assertEqual(t.watched_since(T0 + 60), T0)
        again = T0 + 60 + sn.LATEST_SECONDS
        run(t, again, 30, gpu={PID: 90.0}, step=5)
        self.assertEqual(t.watched_since(again + 30), T0)
        back = again + 30 + sn.LATEST_SECONDS + 1
        run(t, back, 30, gpu={PID: 90.0}, step=5)
        self.assertEqual(t.watched_since(back + 30), back)
        self.assertEqual(t.latest(back + 30)['since'], T0)  # the spell's own clock is not touched

    def test_watched_since_is_none_unless_the_last_reading_is_current(self):
        t = sn.ServingNow()
        run(t, T0, 30, gpu={PID: 90.0}, step=5)
        self.assertEqual(t.watched_since(T0 + 30 + sn.LATEST_SECONDS), T0)
        self.assertIsNone(t.watched_since(T0 + 30 + sn.LATEST_SECONDS + 1))
        self.assertIsNone(t.watched_since(T0 + 30 - 6))  # a clock that went back


class GuardianCheckTests(unittest.TestCase):
    """Optimizer.guardian_check: every automatic restart, restore, repair and switch."""

    def setUp(self):
        import guardian_budget as gb

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        net = Mock()
        net.snapshot.return_value = {}
        self.o = Optimizer(self.h, net, self.tmp.name, threading.Event(), Mock())
        self.o.guardian_budget = gb.RestartBudget(self.h, self.o)
        self.o.serving_now = sn.ServingNow()
        self.now = time.time()
        start = int(self.now) - 20 * MIN
        run(self.o.serving_now, start, int(self.now) - start, gpu={PID: 92.0}, step=15)
        self.raw = daemon(self.now)

    def check(self, who, kind, **kw):
        return self.o.guardian_check(who, kind, 'test', target='bonsai', raw=self.raw, **kw)

    def test_restarts_repairs_and_long_request_switches_wait(self):
        for who, kind, action in (
            ('stall.restart', 'recovery', 'restart'),  # the ladder, B23, a restart you ask for
            ('guardian.autopilot-stall', 'recovery', 'restart'),  # Keep this Mac earning
            ('manager.restore', 'recovery', 'restart'),
            ('optimizer.restore-drained', 'recovery', 'switch'),
            ('manager.spike', 'voluntary', 'switch'),  # an excursion
            ('optimizer.switch:demand', 'voluntary', 'switch'),
        ):
            words = self.check(who, kind, action=action)
            self.assertIn('working on a request (20 min so far)', words, who)
        rows = self.h.db.execute(
            'SELECT who,allowed,code,evidence FROM guardian_decisions ORDER BY id'
        ).fetchall()
        self.assertEqual({r[0] for r in rows}, {
            'stall.restart', 'guardian.autopilot-stall', 'manager.restore',
            'optimizer.restore-drained', 'manager.spike', 'optimizer.switch:demand',
        })  # fmt: skip
        self.assertTrue(all(r[1] == 0 and r[2] == 'busy' for r in rows))
        evidence = json.loads(rows[0][3])['busy']
        self.assertEqual((evidence['basis'], evidence['gpu']), ('exact', 92.0))
        self.assertLessEqual(evidence['sinceProgress'], 30)

    def test_a_live_switch_waits_at_most_30_minutes_then_goes(self):
        """Nov 4: GPT-OSS 20B was never idle, so the Manager's live switch to Gemma waited behind
        it for good. The wait now ends LIVE_SWITCH_GIVE_UP_SECONDS after its first hold, says when,
        and logs one 'busy-give-up' row; a switch to another model waits afresh."""
        tracker, now = self.o.serving_now, int(self.now)
        first = sn.live_switch_wait(self.o, self.raw, now, target='gemma')
        self.assertIn('at the latest', first)
        self.assertIn(sn.clock_text(now + sn.LIVE_SWITCH_GIVE_UP_SECONDS), first)
        for start, end in ((now, now + 15 * MIN), (now + 15 * MIN, now + 29 * MIN)):
            run(tracker, start, end - start, gpu={PID: 92.0}, step=60)  # retries <= 15 min apart
            self.assertIsNotNone(sn.live_switch_wait(self.o, daemon(end), end, target='gemma'))
        run(tracker, now + 29 * MIN, MIN, gpu={PID: 92.0}, step=60)
        at = now + 30 * MIN
        self.assertIsNone(sn.live_switch_wait(self.o, daemon(at), at, target='gemma'))
        rows = self.h.db.execute(
            'SELECT allowed, code, target FROM guardian_decisions'
        ).fetchall()
        self.assertEqual([tuple(r) for r in rows], [(1, 'busy-give-up', 'gemma')])
        # The switch went: a later one waits afresh.
        self.assertIsNotNone(sn.live_switch_wait(self.o, daemon(at), at, target='gemma'))

    def test_a_held_live_switch_nobody_retried_for_20_minutes_starts_afresh(self):
        tracker, now = self.o.serving_now, int(self.now)
        self.assertEqual(tracker.live_wait_began('gemma', now), now)
        self.assertEqual(tracker.live_wait_began('gemma', now + 15 * MIN), now)
        later = now + 15 * MIN + sn.LIVE_SWITCH_GAP_SECONDS + 1
        self.assertEqual(tracker.live_wait_began('gemma', later), later)
        # Another target is a new hold: its own 30 minutes.
        self.assertEqual(tracker.live_wait_began('qwen', later + MIN), later + MIN)

    def test_a_live_switch_waits_unless_idle_or_the_request_is_young(self):
        """live_switch_wait: a request in flight with nothing finished for 30 s makes a live
        `darkbloom switch` wait for the next tick (its drain would close admission behind it)."""
        self.assertIn('working on a request', sn.live_switch_wait(self.o, self.raw, self.now))
        idle = daemon(self.now, active=False)
        self.assertIsNone(sn.live_switch_wait(self.o, idle, self.now))
        young = sn.ServingNow()
        run(young, int(self.now) - 10, 10, gpu={PID: 92.0}, step=5)
        self.o.serving_now = young
        self.assertIsNone(sn.live_switch_wait(self.o, daemon(self.now), self.now))
        self.assertIn(
            'working on a request',
            sn.live_switch_wait(self.o, daemon(self.now + 60), self.now + 60),
        )
        self.o.serving_now = None  # the public build: as before
        self.assertIsNone(sn.live_switch_wait(self.o, self.raw, self.now))
        rows = self.h.db.execute('SELECT COUNT(*) FROM guardian_decisions').fetchone()[0]
        self.assertEqual(rows, 0)  # a wait is no held decision and no budget attempt

    def test_your_own_stop_start_or_pick_never_waits(self):
        for who, action in (('provider.stop', 'stop'), ('manual.start', 'switch'),
                            ('provider.start', 'start')):  # fmt: skip
            self.assertIsNone(self.check(who, 'manual', action=action, record=True), who)

    def test_the_restart_you_ask_for_is_never_held(self):
        """BK Guardian and BK Main, Oct 2: Restart in Why not earning? goes even while a request
        runs: its request, the ladder's step for it and the switch or restore that sends it."""
        reason = stall_control.USER_RESTART_REASON
        self.assertIsNone(self.o.guardian_check(
            'stall.restart', 'recovery', reason, target='bonsai', raw=self.raw
        ))  # fmt: skip
        self.assertIsNone(self.check('stall.restart', 'recovery', plain='user'))  # Autopilot's
        # Confirmed by the ladder, its switch worker asks again in its own words.
        self.o.stall.user_confirmed = {'at': self.now - 30, 'model': 'bonsai'}
        self.assertIsNone(self.o.guardian_check(
            'optimizer.switch:stall-restart', 'recovery', 'You asked for a restart.',
            target='bonsai', raw=self.raw, record=True,
        ))  # fmt: skip
        self.o.stall.user_confirmed = {'at': self.now - 3600, 'model': 'bonsai'}
        self.assertIn('working on a request', self.check('manager.stall', 'recovery'))

    def test_idle_or_without_the_reading_as_before(self):
        self.raw = daemon(self.now, active=False)
        self.assertNotIn('working on a request', self.check('stall.restart', 'recovery') or '')
        self.raw = daemon(self.now)
        del self.o.serving_now
        self.assertNotIn('working on a request', self.check('stall.restart', 'recovery') or '')


class LadderBase(unittest.TestCase):
    """The stall ladder with the collector's serving-now tracker (no tests of its own)."""

    def setUp(self):
        self.h = History(':memory:')
        OptimizerStore(self.h)
        self.store = FakeStore(self.h)
        self.serving = sn.ServingNow()
        self.state = {}
        self.o = SimpleNamespace(
            store=self.store,
            home='/tmp',
            lock=threading.RLock(),
            detail='',
            last_demand_decision=None,
            tracking=lambda raw, now, cleared=True: {'counting': True},
            dispatch_stall_restart=Mock(return_value=True),
            serving_now=self.serving,
            guardian_budget=Mock(),  # its decision log
            read_state=lambda: self.state['raw'],
        )
        for m in flow(model='a') + silent(model='a', minutes=60):
            self.h.db.execute(
                'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('acct', 'mac', m['at'], m['model'], 60, m['jobs'], 0, 0),
            )
        for row in network(end=T0 + 3600)['a']:
            self.h.db.execute(
                'INSERT OR REPLACE INTO opt_network VALUES(?,?,?,?,?,?)',
                (row['at'], 'a', row['active'], 0, row['warm'], 100),
            )
        self.settings = {'mode': 'demand'}
        self.live = {'account': 'acct', 'device': 'mac'}
        self.route = Mock(return_value={'kind': 'self-route', 'ok': True, 'code': 'served'})
        self.local = Mock()
        self.control = StallControl(
            self.o, keychain=lambda: None, route=self.route, local=self.local
        )

    def tearDown(self):
        self.h.close()

    def until(self, end, start, gpu=95.0, **raw):
        """The collector's view each second from `start` to `end` (a request in flight)."""
        run(self.serving, start, end - start, raw=lambda at: daemon(at, **raw), gpu={PID: gpu})
        self.state['raw'] = daemon(end, **raw)
        return self.state['raw']

    def tick(self, at, raw):
        return self.control.tick(at, self.settings, self.live, raw, 'a', [], {})

    def kinds(self):
        return [e[0] for e in self.store.events]


class LadderTests(LadderBase):
    """The stall ladder through the live timeline (Oct 2, M6 32 GB, Darkbloom 0.9.14, bonsai,
    Manager on): steady work until 8:50, then one long request (13.7K of 33.2K tokens by 9:07);
    no credits; the ladder's local test request failed at 8:57 against the busy engine and it
    restarted Darkbloom at 9:07, killing the paid request."""

    def test_the_live_timeline_no_test_request_no_restart_then_paid_no_action(self):
        start = T0  # 8:50
        last = start
        for at in range(start + 15, start + 30 * MIN + 1, 15):  # 8:50 to 9:20, every 15 s
            raw = self.until(at, last)
            last = at
            self.assertFalse(self.tick(at, raw))
            if at >= T0 + 300:  # the own trigger's test request was due at 8:55
                self.assertEqual(self.control.snapshot(at)['status'], 'serving')
        self.assertEqual(self.kinds(), [])  # no stall-probe, -nudge, -restart or -hold
        self.local.assert_not_called()
        self.route.assert_not_called()
        self.o.dispatch_stall_restart.assert_not_called()
        self.assertIn('working on a request (30 min so far)', self.o.detail)
        # Logged as held, the step it would have taken (steps never skip: still the probe).
        held = {c.args[0]['who'] for c in self.o.guardian_budget.log.call_args_list}
        self.assertEqual(held, {'stall.probe'})
        logged = self.o.guardian_budget.log.call_args_list[-1].args[0]
        self.assertEqual((logged['code'], logged['allowed']), ('busy', False))
        self.assertEqual(
            set(logged['evidence']['busy']), {'basis', 'seconds', 'sinceProgress', 'gpu'}
        )
        # 9:20: the request finishes; its credit lands in the 9:20 minute: work, no action.
        end = T0 + 30 * MIN
        self.h.db.execute('UPDATE opt_ready_minutes SET jobs=1 WHERE at=?', (end,))
        done = daemon(end + 30, active=False, served=8)
        self.serving.observe(done, {PID: 1.0}, end + 30)
        self.tick(end + 75, done)
        self.assertEqual(self.kinds(), [])
        self.assertNotEqual(self.control.snapshot(end + 75)['status'], 'stalled')

    def test_a_test_request_that_fails_while_darkbloom_is_busy_says_busy(self):
        """Sent just before the long request began (8:57 in the live case): the local engine
        was busy and the request timed out. That is 'busy', never a routing failure."""
        def busy_meanwhile(*args, **kwargs):
            self.until(T0 + 400, T0 + 300)  # the long request starts while ours waits
            raise WarmupError('did not finish', code='warmup-transport')

        self.local.side_effect = busy_meanwhile
        self.state['raw'] = daemon(T0 + 300, active=False)
        self.control.clock = lambda: T0 + 400
        self.tick(T0 + 300, self.state['raw'])
        for _ in range(100):
            if not self.control.nudging:
                break
            time.sleep(0.02)
        nudges = [e for e in self.store.events if e[0] == 'stall-nudge']
        self.assertEqual(len(nudges), 1)
        self.assertIn('failed (busy)', nudges[0][2])
        self.assertIn('says nothing about routing', nudges[0][2])
        self.assertEqual(stall_recovery.probe_outcome(nudges[0][2])['code'], 'busy')
        # ...and its probe is no ladder step: the next one is still the probe.
        attempts = self.control.observations('acct', 'mac', T0 + 420)[2]
        self.assertEqual([a for a in attempts if a['step'] == 'probe'], [])

    def test_a_hung_engine_past_the_cap_gets_the_ladder_back(self):
        start = T0 + 60
        self.until(start + sn.NO_PROGRESS_SECONDS - 60, start, gpu=0.0)
        at = start + sn.NO_PROGRESS_SECONDS - 60
        self.tick(at, self.state['raw'])
        self.assertEqual(self.control.snapshot(at)['status'], 'serving')
        raw = self.until(start + sn.NO_PROGRESS_SECONDS, at, gpu=0.0)
        self.tick(start + sn.NO_PROGRESS_SECONDS, raw)
        self.assertEqual(self.kinds()[:1], ['stall-probe'])
        # Its restart comes due after the probe's wait, and nothing holds it any more.
        self.store.event('acct', 'mac', start + sn.NO_PROGRESS_SECONDS, 'stall-nudge', 'a', 'x')
        at = start + sn.NO_PROGRESS_SECONDS + 200
        raw = self.until(at, start + sn.NO_PROGRESS_SECONDS, gpu=0.0)
        self.assertTrue(self.tick(at, raw))
        self.o.dispatch_stall_restart.assert_called_once()

    def test_a_stuck_flag_with_a_spinning_gpu_gets_the_ladder_back_at_the_hard_cap(self):
        start = T0 + 60 - sn.MAX_REQUEST_SECONDS + 300  # the ladder's probe is due at T0 + 300
        self.until(T0 + 299, start, gpu=70.0)
        self.tick(T0 + 299, self.state['raw'])
        self.assertEqual(self.kinds(), [])
        raw = self.until(T0 + 360, T0 + 299, gpu=70.0)
        self.tick(T0 + 360, raw)
        self.assertEqual(self.kinds()[:1], ['stall-probe'])
        logged = [c.args[0] for c in self.o.guardian_budget.log.call_args_list]
        caps = [d for d in logged if d['code'] == 'busy-cap']
        self.assertEqual([(d['who'], d['allowed']) for d in caps], [('stall.probe', True)])

    def test_the_ladder_resumes_after_a_request_that_ends_unpaid(self):
        raw = self.until(T0 + 600, T0 + 120)
        self.tick(T0 + 600, raw)
        self.assertEqual(self.kinds(), [])
        idle = daemon(T0 + 660, active=False, served=8)
        self.serving.observe(idle, {PID: 1.0}, T0 + 660)
        self.state['raw'] = idle
        self.tick(T0 + 660, idle)
        # 58: the request's end moved Darkbloom's served counter, so the own trigger's test
        # request waits out SERVED_LATELY_SECONDS (its pay may still be on the way), then goes.
        self.assertEqual(self.kinds(), [])
        later = daemon(T0 + 721, active=False, served=8)
        self.serving.observe(later, {PID: 1.0}, T0 + 721)
        self.state['raw'] = later
        self.tick(T0 + 721, later)
        self.assertEqual(self.kinds()[:1], ['stall-probe'])

    def test_a_restart_already_under_way_is_not_confirmed_once_a_request_runs(self):
        self.store.event('acct', 'mac', T0 + 300, 'stall-probe', 'a', 'probe')
        self.state['raw'] = daemon(T0 + 480, active=False)
        self.assertTrue(self.tick(T0 + 480, self.state['raw']))
        raw = self.until(T0 + 500, T0 + 481)
        self.assertIsNone(self.control.confirm_restart('acct', 'mac', raw, 'a', policy(), T0 + 500))
        with patch.object(stall_control, 'SERVING_NOW_HOLDS_LADDER', False):
            decision = self.control.confirm_restart('acct', 'mac', raw, 'a', policy(), T0 + 501)
        self.assertEqual(decision['kind'], 'recovery')

    def test_the_switch_off_and_a_stand_in_optimizer_keep_the_ladder(self):
        raw = self.until(T0 + 300, T0 + 120)
        with patch.object(stall_control, 'SERVING_NOW_HOLDS_LADDER', False):
            self.tick(T0 + 300, raw)
        self.assertEqual(self.kinds()[:1], ['stall-probe'])


def own_windows(first_zero=T0, until=T0 + 4 * 3600, rates=(336,) * 5, serving=True):
    """This Mac's public-counter windows on model 'a' (network_evidence.own_windows), every 5 min:
    three with work up to `first_zero`, then none finished while its status says serving (the
    request in flight) and its 5 peers got `rates` an hour."""

    def window(end, requests, busy):
        return {'at': end, 'start': end - 300, 'model': 'a', 'cell': 'M5 Pro|48',
                'dedicated': True, 'requests': requests, 'trusted': True, 'peers': len(rates),
                'peer_rates': tuple(rates), 'serving': busy}  # fmt: skip

    out = [window(first_zero - i * 300, 20, False) for i in (2, 1, 0)]
    out += [window(at, 0, serving) for at in range(first_zero + 300, until + 1, 300)]
    return out


class StuckProbeTests(LadderBase):
    """Beta 57 (Oct 7, BK Main): while a request in flight shows no progress for 10 min, this Mac
    has had no paid job for 10 min and Macs like this one are busy, the ladder sends its test
    request (at most one per 15 min); the restart still waits exactly as before. A request with
    GPU progress is never probed (Oct 7 15:58:19-16:09:13 on Andrew's Mac: one legitimate gemma
    request of 32,768 tokens, busy every second, paid when it finished)."""

    START = T0 + 60  # the request begins a minute after the last paid job

    def setUp(self):
        super().setUp()
        self.windows = own_windows()
        self.o.network_evidence = SimpleNamespace(
            own_windows=lambda now: [w for w in self.windows if w['at'] <= now]
        )

    def settle(self):
        for _ in range(200):
            if not self.control.nudging:
                return
            time.sleep(0.01)

    def walk(self, end, gpu=0.0, start=None, every=15):
        """Tick every 15 s from the request's start to `end`; True when a restart went."""
        last = start or self.START
        self.until(last, last - 1, gpu=gpu)
        restarted = False
        for at in range(last + every, end + 1, every):
            raw = self.until(at, last, gpu=gpu)
            last = at
            self.control.clock = lambda at=at: at
            restarted = self.tick(at, raw) or restarted
            self.settle()
        return restarted

    def probes(self):
        return [e for e in self.store.events if e[0] == 'stall-probe']

    def probe_times(self):
        rows = self.h.db.execute("SELECT at FROM opt_events WHERE kind='stall-probe' ORDER BY at")
        return [r[0] for r in rows]

    def test_no_progress_10_min_no_paid_job_peers_busy_sends_the_probe_not_the_restart(self):
        self.assertFalse(self.walk(self.START + sn.STUCK_SECONDS + 30))
        times = self.probe_times()
        self.assertEqual(len(times), 1)
        self.assertGreaterEqual(times[0], self.START + sn.STUCK_SECONDS)
        self.assertLess(times[0], self.START + sn.STUCK_SECONDS + 15)
        detail = self.probes()[0][2]
        self.assertIn('Darkbloom is working on a request (10 min so far)', detail)
        self.assertIn('no progress for 10 min', detail)
        self.assertIn('no paid job has come in for 1', detail)
        self.assertIn('Macs like yours are busy: sending one test request.', detail)
        self.assertIn('BloomGauge waits for the request before restarting.', detail)
        self.assertNotIn(stall_recovery.REPEAT_PROBE_WORDS, detail)  # G11 compares this one
        for word in ('pace', 'optimizer', 'alarm'):
            self.assertNotIn(word, detail.lower())
        self.local.assert_called_once()  # the test request went out (no key: the local engine)
        self.o.dispatch_stall_restart.assert_not_called()
        snap = self.control.snapshot(self.START + sn.STUCK_SECONDS + 30)
        self.assertEqual(snap['status'], 'serving')
        # The probe that went is no held decision; nothing else was let go.
        logged = [c.args[0] for c in self.o.guardian_budget.log.call_args_list]
        self.assertTrue(all(d['allowed'] is False for d in logged))
        self.assertIsNone(snap.get('peers'))  # the triggers read the run as before
        self.assertTrue(self.control.stuck_reading(self.START + sn.STUCK_SECONDS + 30))

    def test_nine_minutes_without_progress_sends_nothing(self):
        self.assertFalse(self.walk(self.START + sn.STUCK_SECONDS - 60))
        self.assertEqual(self.probes(), [])
        self.local.assert_not_called()
        self.route.assert_not_called()
        self.o.dispatch_stall_restart.assert_not_called()
        self.assertEqual(self.control.stuck_reading(self.START + sn.STUCK_SECONDS - 60), False)

    def test_peers_quiet_sends_nothing(self):
        self.windows = own_windows(rates=(0,) * 5)
        self.assertFalse(self.walk(self.START + sn.STUCK_SECONDS + 120))
        self.assertEqual(self.probes(), [])
        self.local.assert_not_called()
        self.o.dispatch_stall_restart.assert_not_called()

    def test_a_paid_job_within_10_min_sends_nothing(self):
        # The request began before the last paid job's minute ended: 9 min of silence when the
        # spell has shown no progress for 10 (and the peers busy). No probe until the 10th.
        self.h.db.execute(
            'UPDATE opt_ready_minutes SET jobs=1 WHERE at=?', (T0 + 60,)
        )
        self.walk(self.START + sn.STUCK_SECONDS + 30)
        self.assertEqual(self.probes(), [])
        self.walk(self.START + sn.STUCK_SECONDS + 90, start=self.START + sn.STUCK_SECONDS + 30)
        self.assertEqual(len(self.probes()), 1)

    def test_the_spacing_holds_and_the_restart_waits_for_45_min_without_progress(self):
        first = self.START + sn.STUCK_SECONDS
        repeat = first + stall_recovery.NUDGE_REPEAT_SECONDS
        self.assertFalse(self.walk(repeat - 30))
        self.assertEqual(len(self.probe_times()), 1)  # one per 15 min
        self.assertFalse(self.walk(repeat + 30, start=repeat - 30))
        times = self.probe_times()
        self.assertEqual(len(times), 2)
        self.assertGreaterEqual(times[1] - times[0], stall_recovery.NUDGE_REPEAT_SECONDS)
        # The second carries the repeat words (G11 excludes it, as the ladder's other repeats).
        self.assertIn(stall_recovery.REPEAT_PROBE_WORDS, self.probes()[1][2])
        # The restart was due long ago (the own trigger's 8 min) and still waits for the
        # request: until 45 min without progress, every tick.
        release = self.START + sn.NO_PROGRESS_SECONDS
        self.assertFalse(self.walk(release - 15, start=repeat + 30))
        self.o.dispatch_stall_restart.assert_not_called()
        self.assertEqual(len(self.probe_times()), 3)  # 40 min: one more, still spaced
        self.assertTrue(self.walk(release + 200, start=release - 15))
        first = self.o.dispatch_stall_restart.call_args_list[0].args[0]
        self.assertGreaterEqual(first, release)

    def test_the_restart_waits_the_90_min_cap_with_the_gpu_spinning(self):
        # GPU progress all along: never stuck, never probed, the restart only at the hard cap.
        self.windows = own_windows(until=T0 + 3 * 3600)
        cap = self.START + sn.MAX_REQUEST_SECONDS
        self.assertFalse(self.walk(cap - 15, gpu=70.0, every=60))
        self.assertEqual(self.probes(), [])
        self.o.dispatch_stall_restart.assert_not_called()
        # At the cap the ladder is back: its first test request, then its restart.
        self.assertTrue(self.walk(cap + 300, gpu=70.0, start=cap - 15))
        self.assertGreaterEqual(self.probe_times()[0], cap)
        self.assertGreaterEqual(self.o.dispatch_stall_restart.call_args_list[0].args[0], cap)

    def test_oct_7_a_busy_request_with_gpu_progress_is_never_probed_then_pays(self):
        """15:58:19-16:09:13: one gemma request of 32,768 output tokens, busy 60 s every minute
        with jobs 0, GPU working; the peers busy (gemma ~200-320 active on ~383 warm). 11 min in:
        no test request, no restart. Then it finished and paid: no action."""
        end = self.START + 11 * MIN
        self.h.db.execute('UPDATE opt_ready_minutes SET busy=60 WHERE at>=?', (T0,))
        self.assertFalse(self.walk(end, gpu=40.0))
        self.assertEqual(self.probes(), [])
        self.local.assert_not_called()
        self.route.assert_not_called()
        self.o.dispatch_stall_restart.assert_not_called()
        self.assertEqual(self.control.snapshot(end)['status'], 'serving')
        self.assertIn('working on a request (11 min so far)', self.o.detail)
        self.assertEqual(self.control.stuck_reading(end), False)
        # It finishes ($0.008141): the credit lands in its last minute; work, no action.
        self.h.db.execute('UPDATE opt_ready_minutes SET jobs=1 WHERE at=?', (end - 60,))
        done = daemon(end + 30, active=False, served=8)
        self.serving.observe(done, {PID: 1.0}, end + 30)
        self.state['raw'] = done
        self.tick(end + 75, done)
        self.assertEqual(self.kinds(), [])
        self.assertNotEqual(self.control.snapshot(end + 75)['status'], 'stalled')

    def test_without_a_gpu_reading_progress_cannot_be_told_so_nothing_is_stuck(self):
        spell = {'basis': 'exact', 'since': 0, 'progressAt': 0, 'gpu': None}
        self.assertFalse(sn.stuck(spell, sn.STUCK_SECONDS + 1))
        self.assertTrue(sn.stuck(dict(spell, gpu=1.0), sn.STUCK_SECONDS))
        self.assertFalse(sn.stuck(dict(spell, gpu=1.0), sn.STUCK_SECONDS - 1))
        self.assertFalse(sn.stuck(dict(spell, gpu=sn.PROGRESS_GPU_PERCENT), sn.STUCK_SECONDS))
        self.assertFalse(sn.stuck(dict(spell, gpu=1.0, basis='proxy'), sn.STUCK_SECONDS))


class StuckProbeOutcomeTests(StuckProbeTests):
    """Fable review (Oct 7) of c46d53c: the test request's real outcomes. A failed one ('busy'
    while Darkbloom works) stays a step, so the 15-min spacing holds; a served one moves
    Darkbloom's counters, which is never progress, so the restart still comes at 45 min."""

    def setUp(self):
        super().setUp()
        self.served = 7

    def until(self, end, start, gpu=95.0, **raw):
        # As the collector does: our own request (in flight, or its counter move just after it
        # ended) is no progress.
        for at in range(start, end + 1):
            nudging, ended = self.control.own_request()
            self.serving.observe(
                daemon(at, served=self.served, **raw), {PID: gpu}, at,
                own=nudging, own_ended_at=ended,
            )  # fmt: skip
        self.state['raw'] = daemon(end, served=self.served, **raw)
        return self.state['raw']

    def test_a_failed_probe_keeps_its_spacing(self):
        self.local.side_effect = WarmupError('engine timed out', code='timeout')
        self.assertFalse(self.walk(self.START + sn.STUCK_SECONDS + 5 * 60))
        self.assertEqual(len(self.probe_times()), 1)  # not one per 15-s tick

    def test_a_served_probe_does_not_renew_the_hold(self):
        def serve(*a, **k):
            self.served += 1  # the engine answered: Darkbloom's counters move

        self.local.side_effect = serve
        restarted = self.walk(self.START + sn.NO_PROGRESS_SECONDS + 60)
        self.assertTrue(restarted)  # the restart came at 45 min, as before beta 57
        self.assertGreaterEqual(len(self.probe_times()), 2)
        self.assertLessEqual(len(self.probe_times()), 3)

    def test_a_real_request_finishing_still_counts_as_progress(self):
        self.walk(self.START + 5 * 60)
        self.served += 1  # someone else's request finished, no test request near
        self.walk(self.START + 9 * 60, start=self.START + 5 * 60)
        spell = self.serving.latest(self.START + 9 * 60)
        self.assertGreaterEqual(spell['progressAt'], self.START + 5 * 60 - 1)


class OwnGraceTests(unittest.TestCase):
    def test_a_paid_request_starting_just_after_our_own_one_is_held_at_once(self):
        """Fable re-review: the grace covers only our request's counter move, never a real
        request's start or GPU work (a restart then would kill a paid request)."""
        t = sn.ServingNow()
        run(t, T0, 10, raw=lambda at: daemon(at, active=False), gpu={PID: 0.0})
        spell = None
        for at in range(T0 + 15, T0 + 30):
            spell = t.observe(daemon(at), {PID: 90.0}, at, own_ended_at=T0 + 10)
        self.assertEqual(spell['progressAt'], T0 + 29)
        self.assertIsNotNone(sn.busy(daemon(T0 + 29), t.latest(T0 + 29), T0 + 29))

    def test_a_counter_move_just_after_our_own_request_is_no_progress(self):
        t = sn.ServingNow()
        run(t, T0, 30, gpu={PID: 0.0})
        run(t, T0 + 31, 10, gpu={PID: 0.0}, own=True)
        spell = run(t, T0 + 42, 5, raw=lambda at: daemon(at, served=8), gpu={PID: 0.0})
        self.assertEqual(spell['progressAt'], T0)  # unchanged since the spell began
        later = T0 + 42 + sn.OWN_GRACE_SECONDS + 5
        spell = run(t, later, 2, raw=lambda at: daemon(at, served=9), gpu={PID: 0.0})
        self.assertEqual(spell['progressAt'], later)  # outside the grace: real progress


class StuckGroundsTests(unittest.TestCase):
    """stall_recovery.stuck_grounds / stuck_probe_due: the ladder's own part of the rule."""

    BASE = {'trigger': 'own', 'model': 'a', 'silenceSeconds': 600, 'peersBusyThrough': True,
            'taken': ['probe'], 'recentProbeAt': None}  # fmt: skip

    def test_the_grounds(self):
        self.assertTrue(stall_recovery.stuck_grounds(self.BASE))
        for change in ({'silenceSeconds': 540}, {'peersBusyThrough': False},
                       {'trigger': 'drought'}, {'trigger': 'user'}, {'taken': ['probe', 'hold']},
                       {'model': None}, {'silenceSeconds': None}):  # fmt: skip
            with self.subTest(change=change):
                self.assertFalse(stall_recovery.stuck_grounds({**self.BASE, **change}))

    def test_the_spacing(self):
        due = stall_recovery.stuck_probe_due
        now = 10_000
        self.assertTrue(due(self.BASE, now))
        spaced = stall_recovery.NUDGE_REPEAT_SECONDS
        self.assertFalse(due({**self.BASE, 'recentProbeAt': now - spaced + 1}, now))
        self.assertTrue(due({**self.BASE, 'recentProbeAt': now - spaced}, now))

    def test_the_peer_reading_through_this_mac_s_own_request(self):
        windows = own_windows(until=T0 + 900)
        self.assertIsNone(stall_recovery.peer_stall(windows, 'a', T0 + 900))  # as before
        through = stall_recovery.peer_stall(windows, 'a', T0 + 900, through=True)
        self.assertTrue(stall_recovery.peers_busy(through))
        # A finished request still ends the run.
        windows[-1]['requests'] = 1
        self.assertIsNone(stall_recovery.peer_stall(windows, 'a', T0 + 900, through=True))

    def test_the_repeat_words_are_the_ladder_s(self):
        spell = {'basis': 'exact', 'since': 0, 'progressAt': 0, 'gpu': 0.0}
        text = sn.stuck_text(spell, 1500, 1500, repeat=True)
        self.assertIn(stall_recovery.REPEAT_PROBE_WORDS, text)
        self.assertNotIn(stall_recovery.REPEAT_PROBE_WORDS, sn.stuck_text(spell, 1500, 1500))


class DisplayTests(unittest.TestCase):
    """What the person sees (benb, Oct 2): working on a request, never a bare $0 or "no paid
    job" during one, from the same signal the hold uses."""

    def view(self, tracker, at, raw=None, watts=None):
        raw = raw or daemon(at)
        return sn.view(raw, tracker.latest(at), at, watts)

    def test_a_request_in_flight_shows_after_a_short_wait(self):
        t = sn.ServingNow()
        run(t, T0, sn.EXACT_MIN_SECONDS - 1, gpu={PID: 90.0})
        self.assertIsNone(self.view(t, T0 + sn.EXACT_MIN_SECONDS - 1))
        run(t, T0 + sn.EXACT_MIN_SECONDS, 0, gpu={PID: 90.0})
        v = self.view(t, T0 + sn.EXACT_MIN_SECONDS)
        self.assertEqual((v['basis'], v['since'], v['model']), ('exact', T0, 'ternary-bonsai-2-27b'))
        self.assertEqual(v['text'], 'Working on a request now · paid when it finishes')

    def test_a_twenty_minute_job_says_how_long_and_never_no_paid_job(self):
        t = sn.ServingNow()
        run(t, T0, 20 * MIN, gpu={PID: 96.0}, step=5)
        at = T0 + 20 * MIN
        v = self.view(t, at, watts=48.25)
        self.assertEqual(v['text'], 'Working on a request for 20 min · paid when it finishes')
        self.assertEqual((v['gpuPercent'], v['watts'], v['seconds']), (96, 48.2, 1200))
        # The menu bar: Guardian says base reward only for 18 min with demand held (the "!"),
        # but the glance says the Mac is working.
        verdict = {'code': 'base_only', 'minutes': 18, 'reasons': ['demand_held']}
        snap = {'at': at, 'provider': {'online': True, 'servingNow': v}}
        g = mg.glance(verdict, snap, at, idle_minutes=15)
        self.assertEqual((g['state'], g['icon']), ('serving', 'plain'))
        self.assertEqual(g['title'], 'Serving · request running')
        # It finishes: nothing shows any more.
        done = daemon(at + 1, active=False, served=8)
        t.observe(done, {PID: 2.0}, at + 1)
        self.assertIsNone(self.view(t, at + 1, raw=done))

    def test_a_drain_waiting_on_the_request_is_in_the_view_and_the_glance(self):
        t = sn.ServingNow()
        run(t, T0, 4 * MIN, gpu={PID: 90.0})
        at = T0 + 4 * MIN
        raw = daemon(at)
        v = self.view(t, at, raw=raw)
        self.assertEqual((v['draining'], v['remaining']), (False, None))
        raw['lifecycle'] = {'outcome': 'draining', 'remaining': 1}
        v = self.view(t, at, raw=raw)
        self.assertEqual((v['draining'], v['remaining']), (True, 1))
        snap = {'at': at, 'provider': {'online': True, 'servingNow': v}}
        self.assertEqual(
            mg.working_of(snap, at),
            {
                'basis': 'exact',
                'since': T0,
                'draining': True,
                'closed': True,
                'remaining': 1,
                'mayBeStuck': False,
                'stuckFor': None,
                'gpuPercent': 90,
                'autoForceAt': None,
            },
        )
        # A drain that finished (nothing left) is not a drain waiting on a request.
        raw['lifecycle'] = {'outcome': 'drained', 'remaining': 0}
        self.assertEqual(self.view(t, at, raw=raw)['draining'], False)
        # No request, no working field.
        idle = {'at': at, 'provider': {'online': True, 'servingNow': None}}
        self.assertIsNone(mg.working_of(idle, at))

    def test_idle_own_or_hung_shows_nothing(self):
        t = sn.ServingNow()
        run(t, T0, 300, raw=lambda at: daemon(at, active=False), gpu={PID: 0.0})
        self.assertIsNone(self.view(t, T0 + 300, raw=daemon(T0 + 300, active=False)))
        verdict = {'code': 'base_only', 'minutes': 23, 'reasons': ['demand_held']}
        snap = {'at': T0 + 300, 'provider': {'online': True, 'servingNow': None}}
        g = mg.glance(verdict, snap, T0 + 300, idle_minutes=15)
        self.assertEqual((g['state'], g['icon'], g['title']),
                         ('idle', 'alert', 'Waiting for paid jobs 23 min'))  # fmt: skip
        t = sn.ServingNow()
        run(t, T0, 120, gpu={PID: 0.0}, own=True)  # BloomGauge's own test request
        self.assertIsNone(self.view(t, T0 + 120))
        t = sn.ServingNow()
        run(t, T0, sn.NO_PROGRESS_SECONDS, gpu={PID: 0.0}, step=10)  # hung past the cap
        # Oct 20: still a request Darkbloom says it works on, so the Overview keeps saying so and
        # offers the Force restart; the hold no longer applies (`held`), so the menu bar keeps its
        # Idle alert.
        v = self.view(t, T0 + sn.NO_PROGRESS_SECONDS)
        self.assertEqual((v['mayBeStuck'], v['held']), (True, False))
        self.assertEqual(v['stuckFor'], sn.NO_PROGRESS_SECONDS)  # quiet chip: a proven hang

    def test_the_gpu_proxy_says_likely(self):
        def raw(at):
            r = daemon(at)
            del r['inference_active'], r['request_work_pending']
            return r

        t = sn.ServingNow()
        run(t, T0, sn.PROXY_MIN_SECONDS + 30, raw=raw, gpu={PID: 85.0})
        at = T0 + sn.PROXY_MIN_SECONDS + 30
        v = self.view(t, at, raw=raw(at))
        self.assertEqual(v['text'], 'Likely working on a request now · paid when it finishes')

    def test_the_same_words_as_the_dashboard(self):
        """lib/serving-now.test.mjs checks lib/serving-now.ts against the same table."""
        table = json.loads((pathlib.Path(__file__).parent / 'serving_now_words.json').read_text())
        for case in table:
            v = {'basis': case['basis'], 'since': 1000}
            self.assertEqual(sn.line(v, 1000 + case['seconds']), case['line'], case)


class MayBeStuckTests(unittest.TestCase):
    """Oct 20 (TheSilverSmurfer): a Qwen 3.5 9B looped for 16 minutes, GPU full, $0. Past
    MAY_BE_STUCK_SECONDS the Overview says so and offers a Force restart (`darkbloom restart
    --force`), which only a person starts."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        net = Mock()
        net.snapshot.return_value = {}
        self.o = Optimizer(self.h, net, self.tmp.name, threading.Event(), Mock())
        self.o.serving_now = sn.ServingNow()
        self.now = int(time.time())
        self.start = self.now - 16 * MIN
        run(self.o.serving_now, self.start, 16 * MIN, gpu={PID: 92.0}, step=15)
        self.o.raw = daemon(self.now)

    def tracker_view(self, minutes, **kw):
        t = sn.ServingNow()
        run(t, T0, minutes * MIN, gpu={PID: 92.0}, step=15, **kw)
        at = T0 + minutes * MIN
        return sn.view(daemon(at), t.latest(at), at)

    def test_the_notice_starts_at_twelve_minutes(self):
        self.assertFalse(self.tracker_view(11)['mayBeStuck'])
        self.assertTrue(self.tracker_view(13)['mayBeStuck'])
        self.assertTrue(self.tracker_view(13)['held'])

    def test_stuck_for_is_only_a_hang_the_chip_confirms(self):
        """Oct 24: "Looks stuck" needs the graphics chip quiet and nothing finished for STUCK_SECONDS
        (stuckFor); a long request on a busy chip, like a full Qwen 9B answer, never has it."""

        def view(minutes, gpu):
            t = sn.ServingNow()
            run(t, T0, minutes * MIN, gpu=gpu, step=15)
            at = T0 + minutes * MIN
            return sn.view(daemon(at), t.latest(at), at)

        busy = view(16, {PID: 92.0})
        self.assertEqual((busy['mayBeStuck'], busy['stuckFor']), (True, None))
        unread = view(16, None)  # the chip was not read: nothing is proven
        self.assertEqual((unread['mayBeStuck'], unread['stuckFor']), (True, None))
        hung = view(16, {PID: 0.0})
        self.assertEqual((hung['mayBeStuck'], hung['stuckFor']), (True, 16 * MIN))
        early = view(11, {PID: 0.0})  # quiet 11 minutes, but not yet a 12-minute request
        self.assertEqual((early['mayBeStuck'], early['stuckFor']), (False, 11 * MIN))
        self.assertIsNone(view(9, {PID: 0.0})['stuckFor'])
        # The menu bar panel's header line gets the same two readings.
        snap = {'at': T0 + 16 * MIN, 'provider': {'online': True, 'servingNow': hung}}
        working = mg.working_of(snap, T0 + 16 * MIN)
        self.assertEqual((working['stuckFor'], working['gpuPercent']), (16 * MIN, 0))

    def test_the_gpu_proxy_never_says_stuck(self):
        def raw(at):
            r = daemon(at)
            del r['inference_active'], r['request_work_pending']
            return r

        t = sn.ServingNow()
        run(t, T0, 20 * MIN, raw=raw, gpu={PID: 90.0}, step=15)
        at = T0 + 20 * MIN
        v = sn.view(raw(at), t.latest(at), at)
        self.assertFalse(v and v['mayBeStuck'])
        self.assertEqual(sn.force_ok(raw(at), t.latest(at), at)[0], False)

    def test_force_ok_needs_darkbloom_to_say_so(self):
        t = self.o.serving_now
        spell, now = t.latest(self.now), self.now
        self.assertEqual(sn.force_ok(daemon(now), spell, now), (True, None))
        self.assertEqual(sn.force_ok(daemon(now, active=False), spell, now), (False, sn.FORCE_NOT_WORKING))
        self.assertEqual(sn.force_ok(daemon(now - 60), spell, now), (False, sn.FORCE_NOT_WORKING))  # stale
        self.assertEqual(sn.force_ok(daemon(now), None, now), (False, sn.FORCE_NOT_WORKING))
        early = sn.ServingNow()
        run(early, T0, 5 * MIN, gpu={PID: 92.0}, step=15)
        self.assertEqual(
            sn.force_ok(daemon(T0 + 5 * MIN), early.latest(T0 + 5 * MIN), T0 + 5 * MIN),
            (False, sn.FORCE_TOO_SOON),
        )

    def test_force_ok_holds_past_the_holds_limits(self):
        """A hung engine (GPU idle) shows no progress for 45 min and a request past 90 min lets
        every automatic restart go: the person's Force restart still may."""
        t = sn.ServingNow()
        run(t, T0, sn.MAX_REQUEST_SECONDS + 60, gpu={PID: 0.0}, step=30)
        at = T0 + sn.MAX_REQUEST_SECONDS + 60
        self.assertEqual(sn.busy(daemon(at), t.latest(at), at), None)
        self.assertEqual(sn.force_ok(daemon(at), t.latest(at), at), (True, None))

    def sync_threads(self):
        class Inline:
            def __init__(self, target, args=(), daemon=None):
                self.target, self.args = target, args

            def start(self):
                self.target(*self.args)

        return patch('optimizer.threading.Thread', Inline)

    def test_force_restart_sends_restart_force_once(self):
        self.o.restart_service = Mock()
        self.o.autopilot_state = Mock(return_value={})
        with self.sync_threads():
            first = self.o.force_restart('req-1', self.now)
            again = self.o.force_restart('req-1', self.now)
        self.assertEqual(first, {'ok': True, 'forced': True})
        self.assertEqual(again, first)
        self.o.restart_service.assert_called_once()
        self.assertTrue(self.o.restart_service.call_args.kwargs['force'])

    def test_force_restart_refuses_a_young_request(self):
        self.o.restart_service = Mock()
        self.o.serving_now = sn.ServingNow()
        run(self.o.serving_now, self.now - 5 * MIN, 5 * MIN, gpu={PID: 92.0}, step=15)
        with self.sync_threads():
            answer = self.o.force_restart('req-2', self.now)
        self.assertEqual(answer, {'ok': False, 'reason': sn.FORCE_TOO_SOON})
        self.o.restart_service.assert_not_called()

    def test_force_restart_is_logged_as_its_own_action(self):
        import guardian_budget as gb

        self.o.guardian_budget = gb.RestartBudget(self.h, self.o)
        self.o.restart_service = Mock()
        self.o.autopilot_state = Mock(return_value={})
        with self.sync_threads():
            self.o.force_restart('req-3', self.now)
        rows = [
            tuple(r)
            for r in self.h.db.execute(
                'SELECT who,kind,action,code,allowed FROM guardian_decisions'
            ).fetchall()
        ]
        self.assertEqual(rows, [('person', 'person', 'force-restart', 'force-restart', 1)])

    def test_the_control_action_takes_only_a_request_id(self):
        import uuid

        from optimizer_control import OptimizerControl

        control = Mock()
        control.snapshot.return_value = {'view': 1}
        control.o.force_restart.return_value = {'ok': True, 'forced': True}
        rid = str(uuid.uuid4())
        for bad in ({'action': 'force-restart-darkbloom'}, {'action': 'force-restart-darkbloom',
                     'requestId': rid, 'model': 'x'}, {'action': 'force-restart-darkbloom',
                     'requestId': 'nope'}):
            with self.assertRaises(ValueError):
                OptimizerControl.force_restart_action(control, bad)
        out = OptimizerControl.force_restart_action(
            control, {'action': 'force-restart-darkbloom', 'requestId': rid}
        )
        self.assertEqual(out, {'view': 1, 'restart': {'ok': True, 'forced': True}})
        control.o.force_restart.assert_called_once_with(rid)


def running_models(*names, current=None):
    """The daemon-state fields that name the models Darkbloom is running (capacity.model_activity)."""
    return {
        'current_model': current or names[0],
        'capacity': {
            'model_activity': [
                {'state': 'running', 'model': n, 'running': 1, 'waiting': 0} for n in names
            ]
        },
    }


class LongRequestLineTests(unittest.TestCase):
    """Andrew, Oct 25: "per-model yes". Where a request counts as long ("Working on a long request",
    a person's Force restart) is MAY_BE_STUCK_SECONDS (12 minutes), or the model's own: 18 for Qwen
    3.5 9B, whose normal full-length answer takes about 12 minutes alone (11 to 16), and 24 for Qwen
    3.8 27B, whose takes about 21 at the slow end (32,768 tokens at 26 tokens a second; Andrew, Oct
    25: "adjust the looks stuck message and logic for longer requests from larger models like
    3.8"). A request that stuck() proves hung (nothing finished, the chip quiet) keeps the 12 on
    every model."""

    def at(self, minutes, model=None, gpu=None, raw_of=None):
        """(raw, spell, now) `minutes` into one request, the chip busy (92%) or reading `gpu`."""
        raw_of = raw_of or (lambda at: daemon(at, current_model=model))
        t = sn.ServingNow()
        run(t, T0, minutes * MIN, raw=raw_of, gpu={PID: 92.0} if gpu is None else gpu, step=15)
        now = T0 + minutes * MIN
        return raw_of(now), t.latest(now), now

    def long_for(self, minutes, model):
        return sn.view(*self.at(minutes, model))['mayBeStuck']

    def test_every_other_model_keeps_twelve_minutes(self):
        """Only the models in MAY_BE_STUCK_MODEL_SECONDS differ; 'qwen3.8-flash' is not Qwen 3.8 27B."""
        for model in (
            'ternary-bonsai-2-27b', 'gemma-3-27b-it', 'gpt-oss-20b', 'qwen3.8-flash',
            'qwen3.5-35b', 'qwen3.6-35b', 'qwen3.5-27b', None,
        ):
            self.assertEqual(sn.may_be_stuck_seconds({'current_model': model}), 12 * MIN, model)
            self.assertFalse(self.long_for(11, model), model)
            self.assertTrue(self.long_for(13, model), model)

    def test_qwen_9b_is_long_at_eighteen_minutes(self):
        for model in ('Qwen3.5-9B', 'qwen3.5-9b', 'mlx-community/Qwen3.5-9B-4bit'):
            self.assertEqual(sn.may_be_stuck_seconds({'current_model': model}), 18 * MIN, model)
            for minutes in (12, 13, 16, 17):
                self.assertFalse(self.long_for(minutes, model), (model, minutes))
            for minutes in (18, 19, 25):
                self.assertTrue(self.long_for(minutes, model), (model, minutes))

    def test_qwen_3_8_27b_is_long_at_twenty_four_minutes(self):
        """Its slowest normal full-length answer takes about 21 minutes (11 long replies, 26 tokens
        a second at the 10th percentile), so 12 minutes was calling a working request long."""
        for model in ('Qwen3.8-27B', 'qwen3.8-27b', 'EigenLabs/Qwen3.8-27B-4bit-mtp'):
            self.assertEqual(sn.may_be_stuck_seconds({'current_model': model}), 24 * MIN, model)
            for minutes in (12, 13, 21, 23):
                self.assertFalse(self.long_for(minutes, model), (model, minutes))
            for minutes in (24, 25, 40):
                self.assertTrue(self.long_for(minutes, model), (model, minutes))

    def test_a_hung_request_keeps_the_twelve_minute_line_on_every_model(self):
        """The page says "Looks stuck" on mayBeStuck and stuckFor together. A quiet chip with nothing
        finished for 10 minutes proves a hang, not a long answer, so Qwen 3.5 9B and Qwen 3.8 27B do
        not wait for their 18 and 24 minutes to say so, and a person's Force restart is offered at
        12 as before."""
        quiet = {PID: 0.0}
        for model in ('Qwen3.5-9B', 'Qwen3.8-27B', 'gemma-3-27b-it'):
            early = sn.view(*self.at(11, model, gpu=quiet))
            self.assertEqual((early['mayBeStuck'], early['stuckFor']), (False, 11 * MIN), model)
            late = sn.view(*self.at(13, model, gpu=quiet))
            self.assertEqual((late['mayBeStuck'], late['stuckFor']), (True, 13 * MIN), model)
            self.assertEqual(sn.force_ok(*self.at(11, model, gpu=quiet)), (False, sn.FORCE_TOO_SOON), model)
            self.assertEqual(sn.force_ok(*self.at(13, model, gpu=quiet)), (True, None), model)

    def test_a_busy_or_unreadable_chip_cannot_prove_a_hang(self):
        """Without a quiet reading Qwen 3.5 9B may still be writing, so its line holds."""
        for gpu in ({PID: 92.0}, {}, {OTHER: 0.0}):
            view = sn.view(*self.at(15, 'Qwen3.5-9B', gpu=gpu))
            self.assertEqual((view['mayBeStuck'], view['stuckFor']), (False, None), gpu)
            self.assertEqual(sn.force_ok(*self.at(15, 'Qwen3.5-9B', gpu=gpu)), (False, sn.FORCE_TOO_SOON), gpu)
            view = sn.view(*self.at(19, 'Qwen3.5-9B', gpu=gpu))
            self.assertTrue(view['mayBeStuck'], gpu)
            self.assertEqual(sn.force_ok(*self.at(19, 'Qwen3.5-9B', gpu=gpu)), (True, None), gpu)

    def test_a_busy_or_unreadable_chip_cannot_prove_a_hang_on_qwen_3_8_either(self):
        for gpu in ({PID: 92.0}, {}, {OTHER: 0.0}):
            for minutes in (13, 23):
                view = sn.view(*self.at(minutes, 'Qwen3.8-27B', gpu=gpu))
                self.assertEqual((view['mayBeStuck'], view['stuckFor']), (False, None), (gpu, minutes))
                want = (False, sn.FORCE_TOO_SOON)
                self.assertEqual(sn.force_ok(*self.at(minutes, 'Qwen3.8-27B', gpu=gpu)), want, (gpu, minutes))
            view = sn.view(*self.at(25, 'Qwen3.8-27B', gpu=gpu))
            self.assertEqual((view['mayBeStuck'], view['stuckFor']), (True, None), gpu)
            self.assertEqual(sn.force_ok(*self.at(25, 'Qwen3.8-27B', gpu=gpu)), (True, None), gpu)

    def test_long_request_seconds_is_the_lower_of_the_two_once_hung(self):
        raw, spell, now = self.at(13, 'Qwen3.5-9B', gpu={PID: 0.0})
        self.assertTrue(sn.stuck(spell, now))
        self.assertEqual(sn.long_request_seconds(raw, spell, now), 12 * MIN)
        raw, spell, now = self.at(13, 'Qwen3.5-9B')
        self.assertFalse(sn.stuck(spell, now))
        self.assertEqual(sn.long_request_seconds(raw, spell, now), 18 * MIN)
        raw, spell, now = self.at(13, 'Qwen3.8-27B', gpu={PID: 0.0})
        self.assertTrue(sn.stuck(spell, now))
        self.assertEqual(sn.long_request_seconds(raw, spell, now), 12 * MIN)
        raw, spell, now = self.at(13, 'Qwen3.8-27B')
        self.assertFalse(sn.stuck(spell, now))
        self.assertEqual(sn.long_request_seconds(raw, spell, now), 24 * MIN)
        raw, spell, now = self.at(13, 'gemma-3-27b-it', gpu={PID: 0.0})
        self.assertEqual(sn.long_request_seconds(raw, spell, now), 12 * MIN)
        # A table line shorter than the default is never raised by a hang.
        with patch.object(sn, 'MAY_BE_STUCK_MODEL_SECONDS', (('qwen3.5-9b', 8 * MIN),)):
            raw, spell, now = self.at(13, 'Qwen3.5-9B', gpu={PID: 0.0})
            self.assertEqual(sn.long_request_seconds(raw, spell, now), 8 * MIN)
        for bad in (None, {}, {'basis': 'proxy', 'gpu': 0.0, 'progressAt': 0}):
            self.assertEqual(sn.long_request_seconds({'current_model': 'Qwen3.5-9B'}, bad, 99999), 18 * MIN)

    def test_two_models_use_the_longer_line(self):
        both = running_models('gemma-3-27b-it', 'Qwen3.5-9B')
        self.assertEqual(sn.may_be_stuck_seconds(both), 18 * MIN)
        self.assertEqual(sn.may_be_stuck_seconds(running_models('gemma-3-27b-it', 'gpt-oss-20b')), 12 * MIN)
        self.assertEqual(sn.may_be_stuck_seconds(running_models('gemma-3-27b-it', 'Qwen3.8-27B')), 24 * MIN)
        self.assertEqual(sn.may_be_stuck_seconds(running_models('Qwen3.5-9B', 'Qwen3.8-27B')), 24 * MIN)

        def raw_of(at):
            return daemon(at, **both)

        self.assertFalse(sn.view(*self.at(15, raw_of=raw_of))['mayBeStuck'])
        self.assertTrue(sn.view(*self.at(19, raw_of=raw_of))['mayBeStuck'])

    def test_only_a_busy_model_counts(self):
        """An idle entry is not running; work waiting for a model is."""
        raw = running_models('Qwen3.5-9B', 'gemma-3-27b-it')
        entry = raw['capacity']['model_activity'][0]
        entry['running'] = 0
        self.assertEqual(sn.may_be_stuck_seconds(raw), 12 * MIN)
        entry['waiting'] = 2
        self.assertEqual(sn.may_be_stuck_seconds(raw), 18 * MIN)
        # The current model only stands in when no activity list names one.
        self.assertEqual(sn.may_be_stuck_seconds(running_models('gemma-3-27b-it', current='Qwen3.5-9B')), 12 * MIN)
        self.assertEqual(sn.may_be_stuck_seconds({'current_model': 'Qwen3.5-9B'}), 18 * MIN)

    def test_no_model_name_means_twelve_minutes(self):
        for raw in (
            None, [], {}, {'current_model': None}, {'current_model': 7}, {'capacity': 'x'},
            {'capacity': {'model_activity': 'x'}},
            {'capacity': {'model_activity': [None, {'model': 5, 'running': 1}, {'running': 1}]}},
        ):
            self.assertEqual(sn.may_be_stuck_seconds(raw), sn.MAY_BE_STUCK_SECONDS, raw)

    def test_force_ok_follows_the_same_line(self):
        """A person's Force restart and the Restart now offer wait for the model's line while the
        chip is busy (a quiet chip: test_a_hung_request_keeps_the_twelve_minute_line_on_every_model)."""
        for minutes, want in ((13, (False, sn.FORCE_TOO_SOON)), (17, (False, sn.FORCE_TOO_SOON)), (19, (True, None))):
            self.assertEqual(sn.force_ok(*self.at(minutes, 'Qwen3.5-9B')), want, minutes)
        self.assertEqual(sn.force_ok(*self.at(13, 'gemma-3-27b-it')), (True, None))

    def test_the_tables_are_sound(self):
        """Fragments are matched against the lower-case name, and a line past the hold's limits
        would leave view() with nothing to show between the hold letting go and the line."""
        tables = (sn.MAY_BE_STUCK_MODEL_SECONDS, sn.AUTO_FORCE_MODEL_SECONDS, sn.RUNAWAY_MODEL_SECONDS)
        for table in tables:
            for fragment, seconds in table:
                self.assertEqual(fragment, fragment.lower())
                self.assertGreater(seconds, 0)
        for fragment, seconds in sn.MAY_BE_STUCK_MODEL_SECONDS + sn.AUTO_FORCE_MODEL_SECONDS:
            self.assertLessEqual(seconds, sn.NO_PROGRESS_SECONDS, fragment)
            self.assertLessEqual(seconds, sn.MAX_REQUEST_SECONDS, fragment)
        self.assertLessEqual(sn.MAY_BE_STUCK_SECONDS, sn.NO_PROGRESS_SECONDS)
        self.assertLessEqual(sn.AUTO_FORCE_SECONDS, sn.NO_PROGRESS_SECONDS)

    def test_automatic_restarts_ignore_the_models_line(self):
        """auto_force_at and runaway_force_at keep the 12-minute floor: a model's longer line holds
        back the notice and a person's Force restart, never the countdown or the restart."""
        drain = lambda at: daemon(at, current_model='Qwen3.5-9B', lifecycle=TIMED_OUT)
        open_ = lambda at: daemon(at, current_model='Qwen3.5-9B', lifecycle=OPEN, model_switch=SWITCHED)
        for minutes, goes in ((11, False), (13, True)):
            raw, spell, now = self.at(minutes, raw_of=drain)
            want = spell['since'] + sn.AUTO_FORCE_SECONDS if goes else None
            self.assertEqual(sn.auto_force_at(raw, spell, now, True), want, minutes)
            self.assertFalse(sn.force_ok(raw, spell, now)[0])  # the person's tap still waits for 18
            raw, spell, now = self.at(minutes, raw_of=open_)
            want = spell['since'] + sn.RUNAWAY_FORCE_SECONDS if goes else None
            self.assertEqual(sn.runaway_force_at(raw, spell, now, True), want, minutes)
        # Qwen 3.8 27B: the notice waits for 24, a person's tap for 24, the countdown is there at 13.
        big = lambda at: daemon(at, current_model='Qwen3.8-27B', lifecycle=TIMED_OUT)
        raw, spell, now = self.at(13, raw_of=big)
        self.assertEqual(sn.auto_force_at(raw, spell, now, True), spell['since'] + 26 * MIN)
        self.assertFalse(sn.force_ok(raw, spell, now)[0])


class _Inline:
    def __init__(self, target, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


TIMED_OUT = {'outcome': 'timedOut', 'remaining': 1}


class ForceCase(unittest.TestCase):
    """An Optimizer with a tracker and a mocked restart_service, for auto_force_tick's tests."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        net = Mock()
        net.snapshot.return_value = {}
        self.o = Optimizer(self.h, net, self.tmp.name, threading.Event(), Mock())
        self.o.serving_now = sn.ServingNow()
        self.now = int(time.time())
        self.o.restart_service = Mock()
        self.o.autopilot_state = Mock(return_value={})
        self.o.manager.repairable = Mock(return_value=True)

    def spell(self, minutes, lifecycle=TIMED_OUT, active=True, gpu=None, **extra):
        """`minutes` of one request, the chip busy (95%) or reading `gpu`; the daemon-state at `now`."""

        def raw(at):
            return daemon(at, active=active, lifecycle=lifecycle, **extra)

        start = self.now - minutes * MIN
        run(self.o.serving_now, start, minutes * MIN, raw=raw, gpu={PID: 95.0} if gpu is None else gpu, step=15)
        return daemon(self.now, active=active, lifecycle=lifecycle, **extra)

    def tick(self, raw, now=None):
        threads = patch('optimizer.threading.Thread', _Inline)
        with threads:
            return self.o.auto_force_tick(self.now if now is None else now, raw)


class AutoForceTests(ForceCase):
    """Oct 21 (Andrew's Mac): a Manager switch's 10-minute drain timed out on one looping Qwen 3.5 9B
    request and Darkbloom took no work for 30+ minutes. After serving_now.AUTO_FORCE_SECONDS
    BloomGauge sends the one `restart --force`, only for a closed admission that is its own."""

    def test_it_goes_after_the_time_with_a_timed_out_drain(self):
        raw = self.spell(21)
        self.assertTrue(self.tick(raw))
        self.o.restart_service.assert_called_once()
        self.assertTrue(self.o.restart_service.call_args.kwargs['force'])
        self.assertEqual(self.o.restart_service.call_args.args[0], 'bloomgauge')

    def test_not_before_the_time_and_it_says_when(self):
        raw = self.spell(15)
        self.assertFalse(self.tick(raw))
        self.o.restart_service.assert_not_called()
        want = self.o.serving_now.latest(self.now)['since'] + sn.AUTO_FORCE_SECONDS
        self.assertEqual(self.o.auto_force['at'], want)
        view = sn.view(raw, self.o.serving_now.latest(self.now), self.now, auto=self.o.auto_force)
        self.assertEqual(view['autoForceAt'], want)

    def test_not_while_the_drain_is_still_waiting(self):
        raw = self.spell(60, lifecycle={'outcome': 'draining', 'remaining': 1})
        self.assertFalse(self.tick(raw))
        self.assertIsNone(self.o.auto_force)
        self.o.restart_service.assert_not_called()

    def test_open_admission_is_not_this_case_and_never_says_a_drain_is_why(self):
        """Oct 23's runaway (RunawayForceTests) restarts with admission open, but the Overview's and
        the menu bar's words ("takes no new work, restarts in N min") are about a drain."""
        raw = self.spell(60, lifecycle={})
        self.tick(raw)
        self.assertIsNone(self.o.auto_force)

    def test_never_for_a_stop_that_is_not_ours_to_repair(self):
        self.o.manager.repairable = Mock(return_value=False)
        raw = self.spell(60)
        self.assertFalse(self.tick(raw))
        self.assertIsNone(self.o.auto_force)
        self.o.restart_service.assert_not_called()

    def test_not_when_darkbloom_says_it_is_idle(self):
        raw = self.spell(60, active=False)
        self.assertFalse(self.tick(raw))
        self.o.restart_service.assert_not_called()

    def test_once_per_request_and_not_again_within_half_an_hour(self):
        raw = self.spell(25)
        self.assertTrue(self.tick(raw))
        self.assertFalse(self.tick(raw))
        self.assertEqual(self.o.restart_service.call_count, 1)

    def test_logged_as_its_own_action(self):
        import guardian_budget as gb

        self.o.guardian_budget = gb.RestartBudget(self.h, self.o)
        raw = self.spell(25)
        self.tick(raw)
        rows = [
            tuple(r)
            for r in self.h.db.execute(
                'SELECT who,kind,action,code,allowed FROM guardian_decisions'
            ).fetchall()
        ]
        self.assertEqual(rows, [('bloomgauge', 'automatic', 'force-restart', 'force-auto', 1)])

    def test_a_running_autopilot_command_holds_it(self):
        self.o.autopilot_state = Mock(return_value={'commandRunning': True, 'phase': 'active'})
        raw = self.spell(60)
        self.assertFalse(self.tick(raw))
        self.o.restart_service.assert_not_called()


class AutoForceByModelTests(ForceCase):
    """Andrew, Oct 25: "this should adjust per model running based on how long we expect their
    longest requests to be". The automatic restart goes AUTO_FORCE_SECONDS (20 minutes) into one
    request, or at the model's own time (AUTO_FORCE_MODEL_SECONDS): 26 for Qwen 3.8 27B, whose
    normal full-length answer takes about 21 minutes at the slow end (32,768 tokens at 26 tokens a
    second). A request stuck() proves hung (nothing finished, the chip quiet) keeps the 20 on every
    model: the bigger model's later time is for a request that may still be writing."""

    def at(self, minutes, model=None, gpu=None, **extra):
        """(raw, spell, now) `minutes` into one request whose drain timed out; the chip busy (92%)
        or reading `gpu`. `extra`: more daemon-state fields (running_models(...))."""
        fields = {'current_model': model, **extra}

        def raw_of(at):
            return daemon(at, lifecycle=TIMED_OUT, **fields)

        t = sn.ServingNow()
        run(t, T0, minutes * MIN, raw=raw_of, gpu={PID: 92.0} if gpu is None else gpu, step=15)
        now = T0 + minutes * MIN
        return raw_of(now), t.latest(now), now

    def seconds(self, minutes, model=None, gpu=None, **extra):
        return sn.auto_force_seconds(*self.at(minutes, model, gpu, **extra))

    def test_every_model_but_qwen_3_8_27b_keeps_twenty_minutes(self):
        self.assertEqual(sn.AUTO_FORCE_SECONDS, 20 * MIN)
        for model in (
            'gemma-3-27b-it', 'Qwen3.5-9B', 'gpt-oss-20b', 'qwen3.6-35b-vl', 'qwen3.8-flash',
            'ternary-bonsai-2-27b', None,
        ):
            self.assertEqual(self.seconds(14, model), 20 * MIN, model)

    def test_qwen_3_8_27b_goes_at_twenty_six_minutes(self):
        for model in ('Qwen3.8-27B', 'qwen3.8-27b', 'EigenLabs/Qwen3.8-27B-4bit-mtp'):
            raw, spell, now = self.at(14, model)
            self.assertEqual(sn.auto_force_seconds(raw, spell, now), 26 * MIN, model)
            self.assertEqual(sn.auto_force_at(raw, spell, now, True), spell['since'] + 26 * MIN, model)

    def test_a_hung_request_keeps_twenty_minutes_on_every_model(self):
        quiet = {PID: 0.0}
        for model in ('Qwen3.8-27B', 'Qwen3.5-9B', 'gemma-3-27b-it'):
            raw, spell, now = self.at(14, model, gpu=quiet)
            self.assertTrue(sn.stuck(spell, now), model)
            self.assertEqual(sn.auto_force_seconds(raw, spell, now), 20 * MIN, model)
            self.assertEqual(sn.auto_force_at(raw, spell, now, True), spell['since'] + 20 * MIN, model)

    def test_a_busy_or_unreadable_chip_cannot_shorten_it(self):
        for gpu in ({PID: 92.0}, {}, {OTHER: 0.0}):
            raw, spell, now = self.at(14, 'Qwen3.8-27B', gpu=gpu)
            self.assertFalse(sn.stuck(spell, now), gpu)
            self.assertEqual(sn.auto_force_seconds(raw, spell, now), 26 * MIN, gpu)

    def test_a_time_shorter_than_the_default_is_never_raised_by_a_hang(self):
        with patch.object(sn, 'AUTO_FORCE_MODEL_SECONDS', (('qwen3.5-9b', 15 * MIN),)):
            self.assertEqual(self.seconds(14, 'Qwen3.5-9B', gpu={PID: 0.0}), 15 * MIN)
            self.assertEqual(self.seconds(14, 'Qwen3.5-9B'), 15 * MIN)

    def test_two_models_use_the_longer_time(self):
        self.assertEqual(self.seconds(14, **running_models('gemma-3-27b-it', 'Qwen3.8-27B')), 26 * MIN)
        self.assertEqual(self.seconds(14, **running_models('gemma-3-27b-it', 'Qwen3.5-9B')), 20 * MIN)

    def test_the_times_stay_in_order_and_inside_the_repair_cap(self):
        """Per model: the long-request notice comes no later than the automatic restart, that no
        later than the runaway restart (a Mac taking no work should not wait longer than one taking
        work), and all of them no later than the Manager's repair cap (Andrew, Oct 25: "30 min
        cap"), which counts from the failed drain and so stays the last resort."""
        tables = (sn.MAY_BE_STUCK_MODEL_SECONDS, sn.AUTO_FORCE_MODEL_SECONDS, sn.RUNAWAY_MODEL_SECONDS)
        for fragment in [None] + [name for table in tables for name, _ in table]:
            raw = {'current_model': fragment}
            notice = sn.may_be_stuck_seconds(raw)
            auto = sn.model_seconds(raw, sn.AUTO_FORCE_MODEL_SECONDS, sn.AUTO_FORCE_SECONDS)
            runaway = sn.runaway_seconds(raw)
            self.assertLessEqual(notice, auto, fragment)
            self.assertLessEqual(auto, runaway, fragment)
            self.assertLessEqual(runaway, REPAIR_QUIET_SECONDS, fragment)

    def test_qwen_3_8_is_left_alone_at_twenty_five_minutes_and_it_says_when(self):
        raw = self.spell(25, current_model='Qwen3.8-27B')
        self.assertFalse(self.tick(raw))
        self.o.restart_service.assert_not_called()
        spell = self.o.serving_now.latest(self.now)
        self.assertEqual(self.o.auto_force['at'], spell['since'] + 26 * MIN)
        view = sn.view(raw, spell, self.now, auto=self.o.auto_force)
        self.assertEqual(view['autoForceAt'] - view['since'], 26 * MIN)
        self.assertEqual((view['mayBeStuck'], view['stuckFor']), (True, None))

    def test_qwen_3_8_goes_after_twenty_six_minutes(self):
        raw = self.spell(27, current_model='Qwen3.8-27B')
        self.assertTrue(self.tick(raw))
        self.o.restart_service.assert_called_once()
        self.assertTrue(self.o.restart_service.call_args.kwargs['force'])
        self.assertEqual(self.o.restart_service.call_args.args[0], 'bloomgauge')

    def test_a_hung_qwen_3_8_goes_at_twenty_minutes(self):
        raw = self.spell(21, current_model='Qwen3.8-27B', gpu={PID: 0.0})
        self.assertTrue(self.tick(raw))
        self.o.restart_service.assert_called_once()

    def test_the_time_drops_to_twenty_when_the_chip_goes_quiet(self):
        """A 27B answer keeps the chip busy the whole way. Once it reads quiet for 10 minutes the
        request is hung, and the restart does not wait out the rest of the 26."""
        model = {'current_model': 'Qwen3.8-27B'}
        raw = self.spell(13, **model)
        spell = self.o.serving_now.latest(self.now)
        self.assertFalse(self.tick(raw))
        self.assertEqual(self.o.auto_force['at'], spell['since'] + 26 * MIN)
        later = self.now + 630  # 23.5 minutes in, the chip quiet for the last 10.5
        run(
            self.o.serving_now, self.now + 15, later - self.now - 15, step=15, gpu={PID: 0.0},
            raw=lambda at: daemon(at, lifecycle=TIMED_OUT, **model),
        )
        self.assertTrue(self.tick(daemon(later, lifecycle=TIMED_OUT, **model), now=later))
        self.o.restart_service.assert_called_once()


OPEN = {'outcome': 'serving', 'remaining': 0}  # daemon-state while Darkbloom 0.10.1 takes work
SWITCHED = {'outcome': 'switched', 'remaining': 0}


class RunawayForceTests(ForceCase):
    """Oct 23 (Andrew's Mac, 10:44 to 11:16 PM CDT): Qwen 3.5 9B looped for 30+ minutes with no drain.
    Four requests at once, none finished, nothing was paid and nothing fired; a restart was typed by
    hand. With admission open, after serving_now.RUNAWAY_FORCE_SECONDS with no request finished,
    BloomGauge sends the same `restart --force`."""

    def spell(self, minutes, lifecycle=OPEN, active=True, **extra):
        extra.setdefault('model_switch', SWITCHED)
        return super().spell(minutes, lifecycle=lifecycle, active=active, **extra)

    def watch(self, start, end, served=lambda at: 7):
        """The collector and the Guardian as they tick (every 15 s from `start` to `end`, admission
        open): observe, then auto_force_tick. Returns the times (epoch seconds) a restart went.
        `served(at)`: Darkbloom's requests_served then."""
        sent = []
        for at in range(start, end + 1, 15):
            raw = daemon(at, served=served(at), lifecycle=OPEN, model_switch=SWITCHED)
            self.o.serving_now.observe(raw, {PID: 95.0}, at)
            before = self.o.restart_service.call_count
            self.tick(raw, now=at)
            if self.o.restart_service.call_count > before:
                sent.append(at)
        return sent

    def live(self, minutes, served=lambda seconds: 7):
        """watch() for `minutes` up to now: the seconds into the run at which a restart went.
        `served(seconds)`: Darkbloom's requests_served that long into the run."""
        start = self.now - minutes * MIN
        return [at - start for at in self.watch(start, self.now, lambda at: served(at - start))]

    def test_it_goes_after_the_time_with_admission_open(self):
        raw = self.spell(sn.RUNAWAY_FORCE_SECONDS // MIN + 1)
        self.assertTrue(self.tick(raw))
        self.o.restart_service.assert_called_once()
        self.assertTrue(self.o.restart_service.call_args.kwargs['force'])
        self.assertEqual(self.o.restart_service.call_args.args[0], 'bloomgauge')

    def test_not_before_the_time_and_not_a_word_on_screen_about_it(self):
        raw = self.spell(sn.RUNAWAY_FORCE_SECONDS // MIN - 1)
        self.assertFalse(self.tick(raw))
        self.o.restart_service.assert_not_called()
        spell = self.o.serving_now.latest(self.now)
        self.assertEqual(
            sn.runaway_force_at(raw, spell, self.now, True), spell['since'] + sn.RUNAWAY_FORCE_SECONDS
        )
        # The Overview's and the menu bar's wording is about a drain, so nothing is announced.
        self.assertIsNone(self.o.auto_force)
        self.assertIsNone(sn.view(raw, spell, self.now, auto=self.o.auto_force)['autoForceAt'])

    def test_the_time_itself_goes(self):
        raw = self.spell(sn.RUNAWAY_FORCE_SECONDS // MIN)
        self.assertTrue(self.tick(raw))

    def test_limit_per_model(self):
        """Gemma 20 min, every other model (Qwen 3.5 9B included) 30; two running: the longer."""
        def running(*names, current=None):
            return {'current_model': current or names[0], 'capacity': {'model_activity': [
                {'state': 'running', 'model': n, 'running': 1, 'waiting': 0} for n in names]}}
        for raw, minutes in (
            (running('gemma-3-27b-it'), 20),
            (running('mlx-community/Gemma-4-12B'), 20),
            (running('Qwen3.5-9B'), 30),
            (running('gpt-oss-20b'), 30),
            (running('ternary-bonsai-2-27b'), 30),
            (running('gemma-3-27b-it', 'Qwen3.5-9B'), 30),
            ({'current_model': 'gemma-3-27b-it'}, 20),  # no activity list: the current model
            ({'current_model': None}, 30),
            ({}, 30),
        ):
            self.assertEqual(sn.runaway_seconds(raw), minutes * MIN, raw)
        # an idle entry is not running: only the busy model counts
        idle = running('Qwen3.5-9B', current='gemma-3-27b-it')
        idle['capacity']['model_activity'][0]['running'] = 0
        self.assertEqual(sn.runaway_seconds(idle), 20 * MIN)

    def test_gemma_goes_at_twenty_minutes_and_qwen_does_not(self):
        for model, goes in (('gemma-3-27b-it', True), ('Qwen3.5-9B', False)):
            raw = self.spell(21, current_model=model)
            self.assertEqual(self.tick(raw), goes, model)

    def test_the_whole_night_four_requests_none_finishing(self):
        """The Oct 23 log: 30 minutes in, nothing finished. One restart at the time, then no more
        (once per request, and not within half an hour) for the next 45 minutes of the same spell."""
        self.assertEqual(self.live(75), [sn.RUNAWAY_FORCE_SECONDS])

    def test_a_finishing_request_moves_the_clock_so_a_busy_mac_is_left_alone(self):
        """One request loops while others finish every 20 minutes: nothing is ever 30 minutes old."""
        self.assertEqual(self.live(120, served=lambda seconds: 7 + seconds // (20 * MIN)), [])

    def test_the_time_counts_from_the_last_finish(self):
        """A request finished 25 minutes in: the 30 minutes start there, not at the beginning."""
        sent = self.live(70, served=lambda seconds: 7 + (seconds >= 25 * MIN))
        self.assertEqual(sent, [(25 + sn.RUNAWAY_FORCE_SECONDS // MIN) * MIN])

    def test_a_sleep_does_not_age_a_request(self):
        """The Mac slept with a request in flight and Darkbloom's flag still says so on waking. The
        hours asleep are not time BloomGauge watched, so nothing goes at once: only 30 minutes
        after it woke, if still nothing has finished."""
        start = self.now - 9 * 3600
        self.assertEqual(self.watch(start, start + 10 * MIN), [])
        woke = self.now - 40 * MIN
        self.assertEqual(self.watch(woke, self.now), [woke + sn.RUNAWAY_FORCE_SECONDS])

    def test_a_short_pause_in_the_readings_is_not_a_break(self):
        start = self.now - 40 * MIN
        back = start + 5 * MIN + 105  # under sn.LATEST_SECONDS since the last reading
        sent = self.watch(start, start + 5 * MIN) + self.watch(back, self.now)
        self.assertEqual(sent, [start + sn.RUNAWAY_FORCE_SECONDS])

    def test_a_longer_gap_in_the_readings_starts_the_30_minutes_again(self):
        start = self.now - 50 * MIN
        back = start + 10 * MIN + 150  # more than sn.LATEST_SECONDS: asleep, paused or just started
        sent = self.watch(start, start + 10 * MIN) + self.watch(back, self.now)
        self.assertEqual(sent, [back + sn.RUNAWAY_FORCE_SECONDS])

    def test_an_app_that_just_started_has_watched_nothing_yet(self):
        """The first reading of a new run (the app restarted mid-request, the spell restored):
        the 30 minutes begin there."""
        start = self.now - 60 * MIN
        self.watch(start, start + 20 * MIN)
        saved = self.o.serving_now.export()
        self.assertIsNotNone(saved)
        self.o.serving_now = sn.ServingNow()
        self.o.serving_now.restore(saved)
        back = start + 21 * MIN
        sent = self.watch(back, self.now)
        self.assertEqual(sent, [back + sn.RUNAWAY_FORCE_SECONDS])

    def test_a_failed_drain_does_not_wait_for_the_watch(self):
        """Admission shut and timed out earns nothing, asleep or not: that case keeps its own clock
        (spell age), as in the drain's tests."""
        start = self.now - 9 * 3600
        times = list(range(start, start + 10 * MIN + 1, 15)) + list(range(self.now - 60, self.now + 1, 15))
        for at in times:
            raw = daemon(at, lifecycle=TIMED_OUT, model_switch=SWITCHED)
            self.o.serving_now.observe(raw, {PID: 95.0}, at)
        self.assertTrue(self.tick(raw))
        self.assertIsNotNone(self.o.auto_force)

    def test_a_slow_request_that_ends_before_the_time_is_left_alone(self):
        """A long 27B request finishing at 28 minutes, nothing else running: no restart."""
        self.assertEqual(self.live(28), [])
        self.o.restart_service.assert_not_called()

    def test_not_while_a_drain_or_a_stop_has_admission_shut(self):
        """A drain still waiting or finished (a Stop of yours, a switch) is not a runaway."""
        for key, outcome in (
            ('lifecycle', 'draining'),
            ('lifecycle', 'drained'),
            ('model_switch', 'draining'),
        ):
            self.setUp()
            shut = {'outcome': outcome, 'remaining': 1}
            lifecycle = shut if key == 'lifecycle' else OPEN
            extra = {'model_switch': shut} if key == 'model_switch' else {}
            raw = self.spell(90, lifecycle=lifecycle, **extra)
            self.assertFalse(self.tick(raw), (key, outcome))
            self.o.restart_service.assert_not_called()

    def test_a_drain_or_switch_that_failed_stays_the_drain_case(self):
        import guardian_budget as gb

        for lifecycle, extra in (
            (TIMED_OUT, {}),
            (OPEN, {'model_switch': {'outcome': 'timedOut', 'remaining': 1}}),
            (OPEN, {'model_switch': {'outcome': 'failed', 'remaining': 0}}),
        ):
            self.setUp()
            self.o.guardian_budget = gb.RestartBudget(self.h, self.o)
            raw = self.spell(sn.RUNAWAY_FORCE_SECONDS // MIN + 1, lifecycle=lifecycle, **extra)
            self.assertTrue(self.tick(raw))
            rows = self.h.db.execute('SELECT code FROM guardian_decisions').fetchall()
            self.assertEqual([tuple(r) for r in rows], [('force-auto',)])
            self.assertIsNotNone(self.o.auto_force)

    def test_never_when_it_is_not_ours_to_repair(self):
        self.o.manager.repairable = Mock(return_value=False)
        raw = self.spell(90)
        self.assertFalse(self.tick(raw))
        self.o.restart_service.assert_not_called()

    def test_not_when_darkbloom_says_it_is_idle_or_is_unreadable(self):
        self.assertFalse(self.tick(self.spell(90, active=False)))
        self.setUp()
        stale = self.spell(90)
        stale['written_at'] = self.now - 120
        self.assertFalse(self.tick(stale))
        self.setUp()
        # An older Darkbloom without the flag: the GPU proxy alone never force restarts.
        self.assertFalse(self.tick(self.spell(90, inference_active=None)))
        self.o.restart_service.assert_not_called()

    def test_not_within_half_an_hour_of_another_automatic_force_restart(self):
        raw = self.spell(40)
        self.o.auto_force_sent = self.now - 10 * MIN
        self.assertFalse(self.tick(raw))
        self.o.auto_force_sent = self.now - 31 * MIN
        self.assertTrue(self.tick(raw))

    def test_logged_as_its_own_code_in_plain_words(self):
        import guardian_budget as gb

        self.o.guardian_budget = gb.RestartBudget(self.h, self.o)
        raw = self.spell(sn.RUNAWAY_FORCE_SECONDS // MIN + 5)
        self.tick(raw)
        rows = [
            tuple(r)
            for r in self.h.db.execute(
                'SELECT who,kind,action,code,allowed,reason FROM guardian_decisions'
            ).fetchall()
        ]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][:5], ('bloomgauge', 'automatic', 'force-restart', 'force-runaway', 1))
        self.assertIn('no request finished', rows[0][5])
        self.assertIn('cancelled', rows[0][5])

    def test_a_running_autopilot_command_holds_it(self):
        self.o.autopilot_state = Mock(return_value={'commandRunning': True, 'phase': 'active'})
        raw = self.spell(90)
        self.assertFalse(self.tick(raw))
        self.o.restart_service.assert_not_called()


class ModelLineLeavesAutoRestartsAloneTests(ForceCase):
    """Oct 25: Qwen 3.5 9B's long-request line is 18 minutes (MAY_BE_STUCK_MODEL_SECONDS), not 12.
    That line is for the notice and a person's Force restart: the automatic restarts keep their
    own times and their wording on this model too."""

    QWEN = dict(current_model='Qwen3.5-9B')

    def test_the_drain_case_announces_from_twelve_minutes_and_goes_at_twenty(self):
        raw = self.spell(15, **self.QWEN)  # past 12, before the model's 18
        self.assertFalse(self.tick(raw))
        spell = self.o.serving_now.latest(self.now)
        due = spell['since'] + sn.AUTO_FORCE_SECONDS
        self.assertEqual(self.o.auto_force['at'], due)
        view = sn.view(raw, spell, self.now, auto=self.o.auto_force)
        self.assertEqual((view['autoForceAt'], view['mayBeStuck']), (due, False))
        self.o.restart_service.assert_not_called()

    def test_the_drain_case_goes_after_twenty_minutes(self):
        self.assertTrue(self.tick(self.spell(21, **self.QWEN)))
        self.o.restart_service.assert_called_once()
        self.assertTrue(self.o.restart_service.call_args.kwargs['force'])

    def test_the_runaway_case_is_not_early(self):
        self.assertFalse(self.tick(self.spell(29, lifecycle=OPEN, model_switch=SWITCHED, **self.QWEN)))
        self.o.restart_service.assert_not_called()

    def test_the_runaway_case_goes_after_thirty_minutes(self):
        self.assertTrue(self.tick(self.spell(31, lifecycle=OPEN, model_switch=SWITCHED, **self.QWEN)))
        self.o.restart_service.assert_called_once()


class ShutAdmissionKeepsTheClockTests(unittest.TestCase):
    """Oct 21 (live test): other requests finishing while one loops must not restart its clock when
    a drain holds admission shut, but still do while admission is open (the old rule)."""

    def spell(self, lifecycle):
        tracker = sn.ServingNow()
        start = 1_800_000_000

        def raw(at):
            return daemon(at, served=7 + (at - start) // 120, lifecycle=lifecycle)

        return tracker, start, run(tracker, start, 20 * MIN, raw=raw, gpu={PID: 95.0}, step=15)

    def test_open_admission_restarts_the_clock_when_a_request_finishes(self):
        _, start, spell = self.spell({})
        self.assertGreater(spell['since'], start + 17 * MIN)

    def test_a_draining_or_timed_out_drain_keeps_it(self):
        for lifecycle in ({'outcome': 'draining', 'remaining': 1}, TIMED_OUT):
            _, start, spell = self.spell(lifecycle)
            self.assertEqual(spell['since'], start)

    def test_a_model_switch_drain_keeps_it_too(self):
        tracker = sn.ServingNow()
        start = 1_800_000_000

        def raw(at):
            return daemon(at, served=7 + (at - start) // 120, model_switch={'outcome': 'timedOut'})

        spell = run(tracker, start, 20 * MIN, raw=raw, gpu={PID: 95.0}, step=15)
        self.assertEqual(spell['since'], start)


class PersonHomeTests(unittest.TestCase):
    """Oct 21 (Andrew's Mac): ending a trial (End now, Go back now) sent the Manager home as a
    voluntary move, and the restart caps refused it for hours. The way home you ask for is yours."""

    def setUp(self):
        import guardian_budget as gb

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        net = Mock()
        net.snapshot.return_value = {}
        self.o = Optimizer(self.h, net, self.tmp.name, threading.Event(), Mock())
        self.o.guardian_budget = gb.RestartBudget(self.h, self.o)
        self.now = int(time.time())
        # Three automatic restarts this hour: the hourly cap is full.
        for i in range(3):
            self.o.guardian_budget.state['attempts'].append(
                {'at': self.now - 600 - i * 60, 'who': 'x', 'kind': 'voluntary', 'action': 'switch',
                 'target': 'a', 'down': False, 'bypass': False, 'outcome': None}
            )  # fmt: skip

    def test_ending_a_trial_marks_the_way_home_as_yours(self):
        self.assertFalse(self.o.home_by_person())
        self.o.state['manager'] = {'excursion': {'kind': 'trial', 'endCode': 'ended'}}
        self.assertTrue(self.o.home_by_person())
        self.o.state['manager'] = {'excursion': {'kind': 'trial', 'endCode': 'faded'}}
        self.assertFalse(self.o.home_by_person())

    def test_a_return_you_asked_for_is_checked_as_a_manual_action(self):
        self.o.guardian_check = Mock(return_value=None)
        self.o.guardian_hold(self.now, 'manager.home', 'gemma', {}, 'why', True)
        self.assertEqual(self.o.guardian_check.call_args.args[1], 'voluntary')
        self.o.guardian_hold(self.now, 'manager.home', 'gemma', {}, 'why', True, True)
        self.assertEqual(self.o.guardian_check.call_args.args[1], 'manual')

    def test_the_budget_counts_a_manual_action_as_yours_at_the_hourly_cap(self):
        raw = daemon(self.now)
        manual = self.o.guardian_budget.check('manager.home', 'manual', 'why', target='gemma', raw=raw,
                                              action='switch', returning=True)  # fmt: skip
        self.assertEqual((manual['allowed'], manual['code']), (True, 'manual'))

class KeepTheClockTests(unittest.TestCase):
    """Oct 21: an install restarted BloomGauge five minutes into a stuck drain, the request's clock
    began again and the 12-minute Force restart was hidden for 12 more minutes. The spell is saved
    (ServingNow.export) and the next start finds it (restore) when it is the same request."""

    def spell(self, minutes=15, **kw):
        t = sn.ServingNow()
        run(t, T0, minutes * MIN, gpu={PID: 95.0}, step=15, **kw)
        return t

    def test_the_same_request_keeps_its_clock_across_an_app_restart(self):
        old = self.spell()
        kept = old.export()
        self.assertEqual(kept['since'], T0)
        fresh = sn.ServingNow()
        fresh.restore(json.loads(json.dumps(kept)))  # through the saved JSON
        at = T0 + 20 * MIN
        spell = fresh.observe(daemon(at), {PID: 95.0}, at)
        self.assertEqual(spell['since'], T0)
        self.assertTrue(sn.force_ok(daemon(at), spell, at)[0])

    def test_a_request_that_finished_meanwhile_does_not(self):
        kept = self.spell().export()
        fresh = sn.ServingNow()
        fresh.restore(kept)
        at = T0 + 20 * MIN
        spell = fresh.observe(daemon(at, served=8), {PID: 95.0}, at)  # one more served
        self.assertEqual(spell['since'], at)

    def test_another_darkbloom_session_does_not(self):
        kept = self.spell().export()
        fresh = sn.ServingNow()
        fresh.restore(kept)
        at = T0 + 20 * MIN
        spell = fresh.observe(daemon(at, pid=PID + 1), {PID + 1: 95.0}, at)
        self.assertEqual(spell['since'], at)

    def test_nothing_to_keep_without_a_request_and_bad_saves_are_ignored(self):
        self.assertIsNone(sn.ServingNow().export())
        fresh = sn.ServingNow()
        for bad in (None, {}, {'session': [1], 'counters': [1, 2], 'since': 1},
                    {'session': [1, 2], 'counters': [1, 2], 'since': 'x'}):
            fresh.restore(bad)
            self.assertIsNone(fresh.saved)


class KeepSpellInStateTests(unittest.TestCase):
    """Collector.keep_serving_spell: the saved spell lands in the optimizer's state, rarely, and goes
    when the request ends."""

    def setUp(self):
        from collector import Collector

        self.keep = Collector.keep_serving_spell
        saves = []
        self.me = SimpleNamespace(
            optimizer=SimpleNamespace(
                lock=threading.RLock(), state={}, save=lambda: saves.append(1)
            ),
            serving_now=sn.ServingNow(),
            serving_kept=None,
            serving_kept_at=0,
        )
        self.saves = saves

    def feed(self, minutes, step=15):
        for at in range(T0, T0 + minutes * MIN + 1, step):
            spell = self.me.serving_now.observe(daemon(at), {PID: 95.0}, at)
            self.keep(self.me, spell, at)

    def test_a_long_request_is_saved_about_once_a_minute_and_a_short_one_never(self):
        self.feed(1)
        self.assertEqual(self.saves, [])
        self.feed(10)
        self.assertEqual(self.me.optimizer.state['servingSpell']['since'], T0)
        self.assertEqual(len(self.saves), 1)  # the spell never changed: one write

    def test_it_is_cleared_when_the_request_ends(self):
        self.feed(5)
        self.assertIn('servingSpell', self.me.optimizer.state)
        at = T0 + 6 * MIN
        spell = self.me.serving_now.observe(daemon(at, active=False), None, at)
        self.assertIsNone(spell)
        self.keep(self.me, spell, at)
        self.assertNotIn('servingSpell', self.me.optimizer.state)


def deferral_gaps():
    """How long the Manager waits before each try at a deferred live switch
    (Manager.switch_deferred): 1, 2, 4, 8 minutes, then every 15."""
    return [min(RETRY_SECONDS, DEFER_RETRY_SECONDS * 2**n) for n in range(7)]


class QwenBase(unittest.TestCase):
    """A Mac serving Qwen 3.5 9B beside short requests: one finishes every 20 seconds, so the request
    clock keeps restarting and nothing ever looks old (ServingNow.track)."""

    QWEN = 'Qwen3.5-9B'
    GEMMA = 'gemma-4-26b-qat-4bit'
    WHO = 'optimizer.switch:demand'

    def setUp(self):
        self.tracker = sn.ServingNow()
        self.now = T0
        self.served = 7
        self.ticks = 0

    def qwen(self, active=True, now=None, **extra):
        """daemon-state.json while Darkbloom serves Qwen, with a request running or none."""
        activity = [{'model': self.QWEN, 'running': int(active), 'waiting': 0, 'state': 'ready'}]
        return daemon(
            self.now if now is None else now, active=active, served=self.served,
            current_model=self.QWEN, warm_models=[self.QWEN], advertised_models=[self.QWEN],
            capacity={'model_activity': activity}, **extra,
        )  # fmt: skip

    def watch(self, seconds, active=True, step=5, every=20):
        """The collector's readings every `step` seconds; busy, a short request finishes every
        `every` seconds."""
        for _ in range(seconds // step):
            self.now += step
            self.ticks += 1
            if active and self.ticks % (every // step) == 0:
                self.served += 1
            self.tracker.observe(self.qwen(active), {PID: 92.0 if active else 2.0}, self.now)


class LeavingQwenTests(QwenBase):
    """Oct 24 (Andrew's Mac): a Qwen 3.5 9B request ran 15 to 25 minutes for a few cents beside short
    ones, never looked old, and a switch to Gemma began behind it. Its drain sat there with admission
    shut and timed out (twice in a day: the live route off for 24 hours). A move that leaves Qwen now
    waits for the request in flight first (serving_now.quiet_wait)."""

    def setUp(self):
        super().setUp()
        self.o = SimpleNamespace(serving_now=self.tracker, guardian_budget=None)
        self.watch(5 * MIN)

    def ask(self, target=None, active=True, **kw):
        """The optimizer's ask when a move is ready to go: the sentence, or None."""
        raw = self.qwen(active)
        return sn.quiet_wait(self.o, self.WHO, raw, target or self.GEMMA, 'why', now=self.now, **kw)

    def tick(self, active=True, **kw):
        """Fifteen seconds on (the optimizer asks that often), then the ask."""
        self.watch(15, active)
        return self.ask(active=active, **kw)

    def test_a_young_request_is_waited_for_though_the_older_rules_let_the_switch_go(self):
        raw, spell = self.qwen(), self.tracker.latest(self.now)
        self.assertLess(self.now - spell['since'], sn.LIVE_SWITCH_YOUNG_SECONDS)
        self.assertIsNone(sn.live_switch_wait(self.o, raw, self.now))  # the live switch's 30 s rule
        self.assertEqual(sn.check(raw, spell, self.now, voluntary=True), (None, None))  # the 120 s
        words = self.ask()
        self.assertIn('before leaving Qwen', words)
        self.assertIn('up to 30 min', words)

    def test_it_waits_until_darkbloom_is_idle_and_what_comes_after_is_not_waited_for(self):
        self.assertTrue(self.tick())
        self.assertTrue(self.tick())
        self.assertIsNone(self.tick(active=False))  # idle: the requests it waited for are done
        self.assertIsNone(self.tick())  # another request began: not waited for
        self.assertIsNone(self.tick())

    def test_an_idle_moment_between_two_asks_counts_too(self):
        self.assertTrue(self.ask())
        self.watch(10)
        self.watch(5, active=False)  # the collector saw it between two asks
        self.watch(10)  # and another request began
        self.assertIsNone(self.ask())

    def test_after_ten_minutes_it_skips_the_move_while_a_request_still_runs(self):
        self.assertIn('waits for it to finish', self.ask())  # the wait begins
        for _ in range(39):
            self.assertIn('waits for it to finish', self.tick())
        words = self.tick()  # ten minutes since it began: the move is skipped, asked again next tick
        self.assertIn('still working on a request', words)
        self.assertIn('keeps holding off leaving Qwen', words)
        self.assertIn('after 30 min of waiting it switches anyway', words)
        for _ in range(79):
            self.assertIn('keeps holding off leaving Qwen', self.tick())
        self.assertIsNone(self.tracker.hold['over'])  # still holding at 29:45

    def test_a_skipped_move_goes_the_moment_darkbloom_is_idle(self):
        self.assertTrue(self.ask())
        for _ in range(60):  # fifteen minutes in: skipping
            self.assertTrue(self.tick())
        self.assertIn('keeps holding off', self.tick())
        self.assertIsNone(self.tick(active=False))  # idle: the request it waited for is done
        self.assertEqual(self.tracker.hold['over'], 'idle')
        self.assertIsNone(self.tick())  # another request began: not waited for
        self.assertIsNone(self.tick())

    def test_it_goes_anyway_after_thirty_minutes_if_darkbloom_is_never_idle(self):
        self.assertTrue(self.ask())  # the wait begins
        for _ in range(119):
            self.assertTrue(self.tick())
        self.assertIsNone(self.tick())  # thirty minutes since it began: the move goes, as before
        self.assertEqual(self.tracker.hold['over'], 'cap')
        self.assertIsNone(self.tick())  # and it stays over while the move is still asked about
        self.assertIsNone(self.tick())

    def test_the_cap_is_one_named_constant(self):
        self.assertGreaterEqual(sn.QUIET_GIVE_UP_SECONDS, sn.QUIET_WAIT_SECONDS)
        with patch.object(sn, 'QUIET_GIVE_UP_SECONDS', 15 * MIN):
            first = self.ask()
            self.assertIn('up to 15 min', first)
            for _ in range(39):
                self.tick()
            self.assertIn('after 15 min of waiting it switches anyway', self.tick())  # skipping
            for _ in range(19):
                self.assertTrue(self.tick())
            self.assertIsNone(self.tick())  # fifteen minutes: the move goes
            self.assertEqual(self.tracker.hold['over'], 'cap')

    def test_a_move_that_keeps_the_running_model_is_not_held(self):
        for target in (
            self.QWEN, self.QWEN.lower(), 'mlx-community/' + self.QWEN,
            selection_key([self.QWEN, self.GEMMA]),
        ):  # fmt: skip
            self.assertIsNone(self.ask(target), target)
        self.assertIsNone(self.tracker.hold)
        for target in (
            self.GEMMA, 'qwen3.5-35b-a3b', selection_key([self.GEMMA, 'ternary-bonsai-2-27b'])
        ):  # fmt: skip
            self.assertTrue(self.ask(target), target)

    def test_only_a_qwen_model_that_leaves_is_waited_for(self):
        gemma = self.qwen()
        gemma.update(
            current_model=self.GEMMA,
            capacity={'model_activity': [{'model': self.GEMMA, 'running': 1, 'waiting': 0}]},
        )
        ask = lambda raw, target: sn.quiet_wait(self.o, self.WHO, raw, target, 'why', now=self.now)  # noqa: E731
        self.assertIsNone(ask(gemma, self.QWEN))
        self.assertIsNone(ask(daemon(self.now), self.GEMMA))  # Bonsai is running
        pair = self.qwen()
        pair['capacity'] = {
            'model_activity': [
                {'model': m, 'running': 1, 'waiting': 0} for m in (self.QWEN, self.GEMMA)
            ]
        }  # fmt: skip
        self.assertTrue(ask(pair, self.GEMMA))  # the pair goes back to Gemma: Qwen's side leaves
        self.assertIsNone(ask(pair, self.QWEN))  # Gemma leaves, and it is not a slow one

    def test_a_move_you_ask_for_is_never_held(self):
        self.assertIsNone(self.ask(person=True))
        self.assertIsNone(self.tracker.hold)

    def test_nothing_waits_while_darkbloom_takes_no_work(self):
        """A drain or switch under way or given up starts no new request: waiting for the request
        still running would only hold up the repair (a timed out switch keeps the old model)."""
        for key, outcome in (
            ('model_switch', 'draining'), ('model_switch', 'timedOut'), ('model_switch', 'failed'),
            ('lifecycle', 'draining'), ('lifecycle', 'timedOut'),
        ):  # fmt: skip
            raw = self.qwen(**{key: {'outcome': outcome}})
            held = sn.quiet_wait(self.o, self.WHO, raw, self.GEMMA, 'why', now=self.now)
            self.assertIsNone(held, (key, outcome))
        self.assertIsNone(self.tracker.hold)  # none of it started a wait
        self.assertTrue(self.ask())  # the same Mac with admission open still waits

    def test_a_wait_nobody_asks_about_starts_afresh(self):
        self.assertTrue(self.ask())
        began = self.tracker.hold['began']
        self.watch(3 * MIN)  # the move went, or was called off: nobody asked
        self.assertTrue(self.ask())
        self.assertGreater(self.tracker.hold['began'], began)
        for _ in range(121):
            self.tick()
        self.assertIsNone(self.ask())  # over...
        self.watch(sn.QUIET_GIVE_UP_SECONDS + 5)  # (a capped one is kept longer: its retries)
        self.assertTrue(self.ask())  # ...and a later move waits for its own request

    def test_a_stale_or_missing_reading_does_not_hold_like_the_other_rules(self):
        stale = self.qwen(now=self.now - 2 * MIN)
        ask = lambda raw: sn.quiet_wait(self.o, self.WHO, raw, self.GEMMA, 'why', now=self.now)  # noqa: E731
        self.assertIsNone(ask(stale))
        self.assertIsNone(ask({}))
        self.assertIsNone(self.tracker.hold)  # nothing to wait for
        self.assertTrue(self.ask())
        self.assertIsNone(ask(stale))  # the file stopped updating: no sign of a request
        self.assertEqual(self.tracker.hold['over'], 'idle')

    def test_without_the_collectors_reading_as_before(self):
        self.o.serving_now = None
        self.assertIsNone(self.ask())
        bare = SimpleNamespace()
        self.assertIsNone(sn.quiet_wait(bare, self.WHO, self.qwen(), self.GEMMA, 'why', now=self.now))
        sn.quiet_release(self.o)  # nothing to release
        sn.quiet_release(bare)

    def test_it_is_logged_as_a_held_decision(self):
        self.o.guardian_budget = Mock()
        self.assertTrue(self.ask())
        decision, at = self.o.guardian_budget.log.call_args.args
        self.assertEqual(
            (decision['who'], decision['kind'], decision['action'], decision['target']),
            (self.WHO, 'voluntary', 'switch', self.GEMMA),
        )
        self.assertEqual((decision['allowed'], decision['code'], at), (False, 'busy', self.now))
        self.assertEqual(decision['evidence']['busy']['basis'], 'exact')

    def test_each_skip_and_the_give_up_are_logged_with_their_reason(self):
        self.o.guardian_budget = Mock()
        calls = lambda: self.o.guardian_budget.log.call_args_list  # noqa: E731
        self.assertTrue(self.ask())
        for _ in range(39):
            self.tick()
        self.assertEqual({c.args[0]['code'] for c in calls()}, {'busy'})  # ten minutes of waiting
        self.tick()
        decision, at = calls()[-1].args
        self.assertEqual((decision['code'], decision['allowed'], at), ('busy-skip', False, self.now))
        self.assertIn('still working on a request', decision['reason'])
        self.assertIn('tries again in a moment', decision['reason'])
        self.assertEqual(decision['evidence']['busy']['basis'], 'exact')
        for _ in range(79):
            self.tick()
        self.assertEqual(calls()[-1].args[0]['code'], 'busy-skip')
        self.assertEqual(len(calls()), 120)  # a row for each ask
        self.tick()  # thirty minutes: the move goes
        give_up = [c.args[0] for c in calls() if c.args[0]['code'] == 'busy-give-up']
        self.assertEqual(len(give_up), 1)
        self.assertTrue(give_up[0]['allowed'])
        self.assertIn('after 30 min of waiting', give_up[0]['reason'])
        self.assertIn('switches anyway', give_up[0]['reason'])
        for _ in range(3):
            self.tick()
        self.assertEqual(len(calls()), 121)  # one row for the give-up, and nothing after it

    def test_only_darkbloom_s_own_fresh_flag_counts_as_idle(self):
        proxy = sn.ServingNow()
        raw = self.qwen(active=False)
        del raw['inference_active']
        proxy.observe(raw, None, self.now)
        self.assertIsNone(proxy.idle_at)  # a guess from the GPU
        old = sn.ServingNow()
        old.observe(self.qwen(active=False, now=self.now - 2 * MIN), None, self.now)
        self.assertIsNone(old.idle_at)  # a stale file
        exact = sn.ServingNow()
        exact.observe(self.qwen(active=False), None, self.now)
        exact.observe(self.qwen(), {PID: 92.0}, self.now + 5)
        self.assertEqual(exact.idle_at, self.now)  # kept when it is busy again

    def test_running_models(self):
        self.assertEqual(sn.running_models(self.qwen()), [self.QWEN])
        self.assertEqual(sn.running_models(self.qwen(active=False)), [self.QWEN])  # current_model
        waiting = self.qwen(active=False)
        waiting['capacity']['model_activity'][0]['waiting'] = 2
        self.assertEqual(sn.running_models(waiting), [self.QWEN])
        two = {
            'current_model': 'a',
            'capacity': {'model_activity': [
                {'model': 'a', 'running': 0, 'waiting': 0}, {'model': 'b', 'running': 1},
            ]},
        }  # fmt: skip
        self.assertEqual(sn.running_models(two), ['b'])
        junk = {
            'current_model': 'd',
            'capacity': {'model_activity': [None, {'model': 5}, {'model': 'c', 'running': 'x'}]},
        }
        self.assertEqual(sn.running_models(junk), ['d'])
        self.assertEqual((sn.running_models(None), sn.running_models({})), ([], []))

    def test_a_try_after_the_move_went_waits_afresh(self):
        """Optimizer.dispatch_demand ends the wait (quiet_release): a deferred switch tries again in
        a minute, and a long request that began meanwhile is waited for like the first."""
        self.assertTrue(self.ask())  # the wait begins
        began = self.tracker.hold['began']
        self.watch(5, active=False)
        self.assertIsNone(self.ask(active=False))  # Darkbloom is idle: the move goes
        sn.quiet_release(self.o)
        self.watch(30)  # the retry is due, and another request has begun
        self.assertTrue(self.ask())
        self.assertGreater(self.tracker.hold['began'], began)
        self.assertIsNone(self.tracker.hold['over'])

    def reach_the_cap(self):
        """Asks every 15 seconds until the hold ends at its cap and the move goes: when it began."""
        self.assertTrue(self.ask())
        began = self.tracker.hold['began']
        for _ in range(sn.QUIET_GIVE_UP_SECONDS // 15):
            self.tick()
        self.assertEqual(self.tracker.hold['over'], 'cap')
        return began

    def test_a_try_after_the_cap_goes_at_once_but_a_move_long_after_waits_afresh(self):
        """A hold that ended at its cap survives the move going (quiet_release): the deferred
        switch's retry goes at once instead of waiting another 30 minutes. Once nobody has asked
        for that long, a later move is a new one."""
        began = self.reach_the_cap()
        sn.quiet_release(self.o)  # the move went
        self.assertEqual(self.tracker.hold['over'], 'cap')
        self.watch(30)  # the retry is due, and a request is still running
        self.assertIsNone(self.ask())
        sn.quiet_release(self.o)
        self.watch(sn.QUIET_GIVE_UP_SECONDS + 5)  # the move was called off: nobody asks
        self.assertIn('before leaving Qwen', self.ask())
        self.assertGreater(self.tracker.hold['began'], began)
        self.assertIsNone(self.tracker.hold['over'])

    def test_every_try_of_a_deferred_move_goes_at_once_after_the_cap(self):
        """The Manager tries a deferred live switch again after 1, 2, 4, 8 minutes, then every 15
        (Manager.switch_deferred). The cap is for the move, not for each try: a Qwen that never goes
        idle must not hold the Mac for 30 minutes again at the second try, and the third..."""
        began = self.reach_the_cap()
        for gap in deferral_gaps():
            sn.quiet_release(self.o)  # the move went, and is deferred
            self.watch(gap + 15)  # the retry is due, the optimizer's next tick asks: still busy
            self.assertIsNone(self.ask(), gap)
            self.assertEqual(self.tracker.hold['began'], began, gap)
            self.assertEqual(self.tracker.hold['over'], 'cap', gap)

    def test_the_longest_wait_between_tries_fits_in_the_time_a_capped_move_is_remembered(self):
        self.assertLess(max(deferral_gaps()) + 15, sn.QUIET_GIVE_UP_SECONDS)

    def test_a_try_just_inside_the_time_a_capped_move_is_remembered_is_still_that_move(self):
        began = self.reach_the_cap()
        sn.quiet_release(self.o)
        self.watch(sn.QUIET_GIVE_UP_SECONDS - 5)
        self.assertIsNone(self.ask())
        self.assertEqual(self.tracker.hold['began'], began)

    def test_a_capped_move_is_forgotten_once_darkbloom_has_been_seen_idle(self):
        """Idle ends the requests the hold was for: a move after that waits afresh for what is
        running then, however soon it comes."""
        began = self.reach_the_cap()
        sn.quiet_release(self.o)
        self.watch(5, active=False)
        self.watch(30)  # and another request has begun
        self.assertIn('before leaving Qwen', self.ask() or '')
        self.assertGreater(self.tracker.hold['began'], began)
        self.assertIsNone(self.tracker.hold['over'])

    def test_a_capped_move_is_forgotten_when_the_clock_goes_back(self):
        self.reach_the_cap()
        sn.quiet_release(self.o)
        self.assertEqual(self.tracker.quiet_hold(self.now - 5 * MIN, True), (sn.QUIET_WAIT, False))

    def test_a_move_you_ask_for_is_not_held_while_it_skips_either(self):
        self.assertTrue(self.ask())
        for _ in range(45):
            self.tick()
        self.assertIn('keeps holding off', self.ask())
        self.assertIsNone(self.ask(person=True))

    def test_a_closed_darkbloom_during_the_skips_goes_at_once(self):
        self.assertTrue(self.ask())
        for _ in range(45):
            self.tick()
        raw = self.qwen(model_switch={'outcome': 'timedOut'})  # admission shut: the repair goes
        self.assertIsNone(sn.quiet_wait(self.o, self.WHO, raw, self.GEMMA, 'why', now=self.now))

    def test_leaves(self):
        self.assertTrue(sn.leaves('Qwen3.5-9B', ['gemma-4-26b-qat-4bit']))
        self.assertFalse(sn.leaves('Qwen3.5-9B', ['qwen3.5-9b']))
        self.assertFalse(sn.leaves('mlx-community/Qwen3.5-9B', ['qwen3.5-9b']))
        self.assertFalse(sn.leaves('Qwen3.5-9B', ['mlx-community/qwen3.5-9b']))
        self.assertTrue(sn.leaves('Qwen3.5-9B', ['qwen3.5-9b-4bit']))  # another build of it
        self.assertTrue(sn.leaves('Qwen/Qwen3.5-9B', ['qwen3.5-35b-a3b']))
        self.assertFalse(sn.leaves('gemma-4-26b-qat-4bit', ['qwen3.5-9b']))  # not a slow one
        self.assertFalse(sn.leaves('Qwen/gemma-4-26b-qat-4bit', ['qwen3.5-9b']))  # its name decides


class LeavingQwenHoldTests(QwenBase):
    """Optimizer.guardian_hold: a voluntary move out of Qwen waits after the restart budget has its
    say, a move you ask for never does."""

    def setUp(self):
        import guardian_budget as gb

        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        net = Mock()
        net.snapshot.return_value = {}
        self.o = Optimizer(self.h, net, self.tmp.name, threading.Event(), Mock())
        self.o.guardian_budget = gb.RestartBudget(self.h, self.o)
        self.o.serving_now = self.tracker
        self.o.state['mode'] = 'demand'  # automatic switching on
        self.now = int(time.time()) - 6 * MIN
        self.watch(5 * MIN)

    def hold(self, who=None, returning=False, person=False, active=True):
        return self.o.guardian_hold(
            self.now, who or self.WHO, self.GEMMA, self.qwen(active), 'why', returning, person
        )

    def test_every_voluntary_move_out_of_qwen_waits(self):
        # The pair return (manager.pair) never asks while Darkbloom is busy: it goes only when idle.
        for who, returning in ((self.WHO, False), ('manager.home', True), ('manager.rule', False)):
            text, until = self.hold(who, returning)
            self.assertIn('before leaving Qwen', text, who)
            self.assertIsNone(until, who)  # no time to wait until: it asks again next tick

    def test_a_retry_after_the_move_went_waits_afresh(self):
        """dispatch_demand lets the move go and ends the wait: when the switch is deferred (a
        request began within its 30 s) and tries again, that request is waited for too."""
        self.assertIn('before leaving Qwen', self.hold()[0])
        self.watch(5, active=False)
        after = self.hold(active=False)  # Darkbloom is idle: the move goes
        self.assertNotIn('before leaving Qwen', after[0] if after else '')
        live = {'account': 'acct', 'device': 'dev', 'pulse': {}, 'provider': {}}
        decision = {'reason': 'Gemma pays more.', 'kind': 'earnings'}
        with patch.object(self.o, 'switch'):
            self.o.dispatch_demand(
                self.now, self.GEMMA, decision, live, self.qwen(False), self.QWEN, {}, {}
            )
            self.o.worker.join(5)
        self.assertIsNone(self.tracker.hold)
        self.o.state.pop('pending', None)  # the deferred switch gives the move back
        self.watch(30)  # and a request has begun by the time it asks again
        self.assertIn('before leaving Qwen', self.hold()[0])

    def asks(self, seconds):
        """The optimizer asks every 15 seconds while a move is held: each answer in turn."""
        out = []
        for _ in range(seconds // 15):
            out.append(self.hold())
            self.watch(15)
        return out

    def test_the_move_waits_then_is_skipped_then_goes_after_thirty_minutes(self):
        words = [(h[0] if h else '') for h in self.asks(31 * MIN)]  # asks at 0:00 to 30:45
        self.assertEqual(len(words), 124)
        self.assertTrue(all('waits for it to finish' in w for w in words[:40]))  # the first 10 min
        self.assertTrue(all('keeps holding off' in w for w in words[40:120]))  # then skipped
        self.assertFalse(any('Qwen' in w for w in words[120:]))  # 30 min: the move goes on as before
        rows = self.h.db.execute(
            'SELECT who,allowed,code,repeats FROM guardian_decisions ORDER BY id'
        ).fetchall()
        self.assertEqual(
            [tuple(r) for r in rows],
            [(self.WHO, 0, 'busy', 40), (self.WHO, 0, 'busy-skip', 80), (self.WHO, 1, 'busy-give-up', 1)],
        )

    def test_a_skipped_move_shows_on_the_status_line(self):
        self.asks(10 * MIN)
        reason = {'reason': 'Gemma pays more.'}
        self.assertTrue(self.o.voluntary_held(self.now, self.WHO, self.GEMMA, self.qwen(), reason))
        self.assertEqual(self.o.status, 'waiting')
        self.assertTrue(
            self.o.detail.startswith('Gemma pays more. Darkbloom is still working on a request.')
        )
        self.assertIn('after 30 min of waiting it switches anyway', self.o.detail)

    def dispatch(self):
        """Optimizer.dispatch_demand lets the move go; the switch itself is deferred (stubbed): it
        gives the move back for a later try."""
        live = {'account': 'acct', 'device': 'dev', 'pulse': {}, 'provider': {}}
        decision = {'reason': 'Gemma pays more.', 'kind': 'earnings'}
        with patch.object(self.o, 'switch'):
            self.o.dispatch_demand(
                self.now, self.GEMMA, decision, live, self.qwen(), self.QWEN, {}, {}
            )
            self.o.worker.join(5)
        self.o.state.pop('pending', None)

    def quiet(self, raw=None):
        """The wait on its own (serving_now.quiet_wait): the sentence, or exactly None."""
        raw = self.qwen() if raw is None else raw
        return sn.quiet_wait(self.o, self.WHO, raw, self.GEMMA, 'why', False, self.now)

    def assert_not_held(self, held):
        """The answer is not the wait for the request (it may be the settlement wait)."""
        self.assertNotIn('working on a request', held[0] if held else '')

    def test_a_retry_after_the_cap_goes_at_once(self):
        """The cap is for the move, not for each try at it: a deferred switch that asks again soon
        after going doesn't wait another 30 minutes behind the same Qwen."""
        self.asks(31 * MIN)
        self.assertEqual(self.tracker.hold['over'], 'cap')
        self.dispatch()
        self.assertEqual(self.tracker.hold['over'], 'cap')
        self.watch(30)
        self.assert_not_held(self.hold())
        self.assertIsNone(self.quiet())

    def test_every_retry_after_the_cap_goes_at_once(self):
        """The Manager tries a deferred live switch again after 1, 2, 4, 8 minutes, then every 15
        (Manager.switch_deferred); the second and later tries come more than two minutes after the
        move went, and none of them waits behind the same Qwen again."""
        self.asks(31 * MIN)
        began = self.tracker.hold['began']
        rows = self.h.db.execute('SELECT COUNT(*) FROM guardian_decisions').fetchone()[0]
        for gap in deferral_gaps():
            self.dispatch()
            self.watch(gap + 15)  # the retry is due, the optimizer's next tick asks
            self.assert_not_held(self.hold())
            self.assertIsNone(self.quiet(), gap)
            self.assertEqual(self.tracker.hold['began'], began, gap)
        self.assertEqual(
            self.h.db.execute('SELECT COUNT(*) FROM guardian_decisions').fetchone()[0], rows
        )

    def test_a_closed_darkbloom_is_not_held_while_the_move_is_skipped_either(self):
        self.asks(12 * MIN)
        raw = self.qwen(model_switch={'outcome': 'timedOut'})
        held = self.o.guardian_hold(self.now, self.WHO, self.GEMMA, raw, 'why', False, False)
        self.assert_not_held(held)
        self.assertIsNone(self.quiet(raw))

    def test_the_restart_budget_has_its_say_first(self):
        self.o.guardian_check = Mock(return_value='The restart cap is full.')
        self.assertEqual(self.hold(), ('The restart cap is full.', None))
        self.assertIsNone(self.tracker.hold)  # the wait never began

    def test_both_routes_wait(self):
        self.o.guardian_check = Mock(return_value=None)
        for live in (False, True):
            self.o.live_move = Mock(return_value=live)
            self.assertIn('before leaving Qwen', self.hold()[0], live)
            self.assertEqual(self.o.guardian_check.call_args.kwargs.get('live', False), live)

    def test_your_own_pick_is_never_waited_for(self):
        held = self.hold(person=True)
        self.assertNotIn('before leaving Qwen', held[0] if held else '')
        self.assertIsNone(self.tracker.hold)

    def test_a_closed_darkbloom_is_not_held_so_its_repair_goes_at_once(self):
        """A switch that timed out keeps the old model with admission shut (Oct 24): the move that
        follows is the repair, and it doesn't wait for the request still running on it."""
        raw = self.qwen(model_switch={'outcome': 'timedOut'})
        held = self.o.guardian_hold(self.now, self.WHO, self.GEMMA, raw, 'why', False, False)
        self.assertNotIn('before leaving Qwen', held[0] if held else '')
        self.assertIsNone(self.tracker.hold)

    def test_it_shows_on_the_status_line(self):
        reason = {'reason': 'Gemma pays more.'}
        self.assertTrue(self.o.voluntary_held(self.now, self.WHO, self.GEMMA, self.qwen(), reason))
        self.assertEqual(self.o.status, 'waiting')
        self.assertTrue(self.o.detail.startswith('Gemma pays more. Darkbloom is working on a request.'))
        self.assertIn('before leaving Qwen', self.o.detail)

    def test_one_decision_row_however_often_it_is_asked(self):
        for _ in range(4):
            self.assertTrue(self.hold())
            self.watch(15)
        rows = self.h.db.execute(
            'SELECT who,allowed,code,repeats FROM guardian_decisions'
        ).fetchall()
        self.assertEqual([r[:3] for r in rows], [(self.WHO, 0, 'busy')])
        self.assertGreaterEqual(rows[0][3], 4)

    def test_once_darkbloom_is_idle_the_move_goes_on_as_before(self):
        self.assertIn('before leaving Qwen', self.hold()[0])
        self.watch(5, active=False)
        after = self.hold(active=False)
        self.assertNotIn('before leaving Qwen', after[0] if after else '')


if __name__ == '__main__':
    unittest.main()
