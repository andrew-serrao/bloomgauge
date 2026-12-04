"""Guardian G4 end to end: BloomGauge's real Optimizer and manager, with the restart budget
attached as the collector attaches it, against the fake Darkbloom (fake_darkbloom.py)."""

import math
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import Mock, patch

import guardian_budget as gb
from fake_darkbloom import GEMMA, QWEN, user_mac
from history import History
from optimizer import Optimizer

HOLD_SECONDS = 20 * 60


def drain_stuck(mac):
    """BloomGauge's own `darkbloom start` killed after its drain: running, serving nothing,
    agent disabled. Only BloomGauge's own drain is repaired (Review A1)."""
    mac.app.note_command('start', GEMMA)
    proc = mac.darkbloom.proc
    proc.lifecycle = {'outcome': 'drained', 'remaining': 0}
    proc.warm = {}
    mac.darkbloom.disabled = True


class Outage:
    """network_health with a Darkbloom-wide problem until `until`."""

    jitter = 0

    def __init__(self, since, until):
        self.since, self.until = since, until

    def outage(self, now=None, model=None):
        if now is None or now >= self.until:
            return None
        return {'since': self.since, 'scope': 'network', 'key': None, 'dropPct': 70, 'detail': ''}

    def signal(self, now=None, model=None):
        return 'warm' if self.outage(now, model) else None

    def ended_outage(self, now=None, model=None):
        return None

    def status_of(self, scope, key, since):
        return 'recovered'


class Journey(unittest.TestCase):
    def mac(self, **spec):
        mac = user_mac(**spec)
        self.addCleanup(mac.stop)
        mac.launch()
        mac.app.launched_at = None  # beta 54's startup test request (test_switch_probe) is not this journey's
        budget = gb.RestartBudget(mac.history, mac.app, rng=lambda: 1.0)
        mac.app.guardian_budget = budget  # as collector.py does
        mac.run(120)
        return mac, budget

    def managed(self, **spec):
        mac, budget = self.mac(**spec)
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        return mac, budget

    def prior_restarts(self, budget, times, bypass=False):
        with budget.lock:
            for at in times:
                budget.state['attempts'].append(
                    {'at': at, 'who': 'manager.watchdog', 'kind': 'recovery', 'action': 'restart',
                     'target': GEMMA, 'down': True, 'bypass': bypass, 'outcome': 'unknown'}
                )  # fmt: skip
            budget.save()


class WatchdogBudgetTests(Journey):
    def test_the_watchdog_waits_out_the_hourly_cap_then_restores(self):
        mac, budget = self.managed()
        now = mac.clock.now
        # Three restarts in the last half hour, the down Mac's pass already used.
        self.prior_restarts(budget, [now - 1800], bypass=True)
        self.prior_restarts(budget, [now - 1700, now - 1600])
        starts = len(mac.darkbloom.starts)
        drain_stuck(mac)
        mac.run(1500)  # the watchdog is due after ~14 min; the cap holds until now + 1800
        self.assertEqual(len(mac.darkbloom.starts), starts)
        self.assertIn('3 times in the last hour', mac.app.detail)
        refused = [d for d in budget.decisions() if d['code'] == 'hour-cap']
        self.assertTrue(refused)
        self.assertEqual(refused[0]['who'], 'manager.watchdog')
        self.assertGreater(refused[0]['repeats'], 1)  # one row while it lasts
        self.assertTrue(mac.run(1800, until=mac.holding))
        self.assertEqual(len(mac.darkbloom.starts), starts + 1)
        self.assertGreaterEqual(mac.darkbloom.starts[-1][0], now + 1800)
        allowed = [d for d in budget.decisions() if d['allowed'] and d['who'] == 'manager.watchdog']
        self.assertEqual(len(allowed), 1)
        self.assertEqual(budget.view(mac.clock.now)['hour'], 3)

    def test_a_down_mac_gets_one_repair_past_the_cap(self):
        mac, budget = self.managed()
        now = mac.clock.now
        self.prior_restarts(budget, [now - 1800, now - 1700, now - 1600])
        starts = len(mac.darkbloom.starts)
        drain_stuck(mac)
        self.assertTrue(mac.run(1500, until=mac.holding))
        self.assertEqual(len(mac.darkbloom.starts), starts + 1)
        self.assertTrue(budget.state['attempts'][-1]['bypass'])

    def test_no_restart_while_darkbloom_itself_is_down(self):
        mac, budget = self.managed()
        now = mac.clock.now
        mac.app.network_health = Outage(now - 60, now + 2400)
        starts = len(mac.darkbloom.starts)
        drain_stuck(mac)
        mac.run(2300)
        self.assertEqual(len(mac.darkbloom.starts), starts)
        # The readiness watchdog waits the outage out itself (manager.outage_wait), before it
        # would ask the budget, whose own outage gate backs up every other path.
        self.assertIn('Not restoring: nothing to fix on this Mac', mac.app.detail)
        self.assertTrue(mac.run(1800, until=mac.holding))
        self.assertEqual(len(mac.darkbloom.starts), starts + 1)
        self.assertGreaterEqual(mac.darkbloom.starts[-1][0], now + 2400)

    def test_a_pick_is_never_held_and_lifts_the_quarantine(self):
        mac, budget = self.managed()
        with budget.lock:
            budget.state['quarantine'] = {'since': mac.clock.now, 'reason': gb.QUARANTINE_TEXT}
        starts = len(mac.darkbloom.starts)
        self.assertIsNone(mac.ui_select(QWEN))
        mac.run(600)
        # the pick goes by `darkbloom switch` (no start, no restart), through the same budget
        self.assertEqual(len(mac.darkbloom.starts), starts)
        self.assertEqual(mac.raw()['advertised_models'], [QWEN])
        self.assertIsNone(budget.state['quarantine'])
        rows = [d for d in budget.decisions() if d['kind'] == 'manual']
        self.assertEqual([(d['who'], d['allowed']) for d in rows], [('optimizer.switch:manual', True)])
        self.assertEqual(budget.view(mac.clock.now)['hour'], 0)  # the user's own don't count


class DrainedRepairTests(Journey):
    def test_a_refused_restart_keeps_the_drained_repairs_one_attempt(self):
        mac, budget = self.mac(initial='drained')
        failure = {
            'model': GEMMA, 'stage': 'start', 'code': 'startup-timeout', 'recovery': 'not-attempted',
            'recoveryCode': 'none', 'at': mac.clock.now - 60,
        }  # fmt: skip
        with mac.app.lock:
            mac.app.state['lastSwitchFailure'] = failure
            mac.app.save()
        # BloomGauge reopens after its own start failed and left Darkbloom drained: the failure
        # in this provider session says the drain was its own (Review A1: only that is repaired).
        mac.launch()
        mac.app.launched_at = None  # beta 54's startup test request (test_switch_probe) is not this journey's
        budget = gb.RestartBudget(mac.history, mac.app, rng=lambda: 1.0)
        mac.app.guardian_budget = budget
        with budget.lock:
            budget.state['quarantine'] = {'since': mac.clock.now, 'reason': gb.QUARANTINE_TEXT}
        mac.run(600)
        self.assertEqual(mac.darkbloom.starts, [])
        self.assertNotIn('drainedRestartAt', mac.app.state['lastSwitchFailure'])
        self.assertTrue(any(d['who'] == 'optimizer.restore-drained' and d['code'] == 'quarantine'
                            for d in budget.decisions()))  # fmt: skip
        with budget.lock:
            budget.state['quarantine'] = None  # an hour of health (or the user) lifted it
        mac.run(300)
        self.assertEqual(len(mac.darkbloom.starts), 1)
        self.assertIn('drainedRestartAt', mac.app.state['lastSwitchFailure'])
        self.assertTrue(mac.serving())


    def test_every_downloaded_model_is_repaired_with_a_plain_restart(self):
        """B52 (Oct 3): provider.toml says `enabled_models = []` (every downloaded model, one
        here). The drained repair is `darkbloom restart`: `start --model` would write the model
        into the list and stop serving models downloaded later. provider.toml stays as it is."""
        mac, budget = self.mac(
            initial='drained', models=(), plist_models=(GEMMA,), downloaded=(GEMMA,)
        )
        path = mac.home / '.config/darkbloom/provider.toml'
        before = path.read_bytes()
        self.assertIn(b'enabled_models = []', before)
        failure = {
            'model': GEMMA, 'stage': 'start', 'code': 'startup-timeout', 'recovery': 'not-attempted',
            'recoveryCode': 'none', 'at': mac.clock.now - 60,
        }  # fmt: skip
        with mac.app.lock:
            mac.app.state['lastSwitchFailure'] = failure
            mac.app.save()
        mac.launch()
        mac.app.guardian_budget = gb.RestartBudget(mac.history, mac.app, rng=lambda: 1.0)
        mac.run(600)
        self.assertEqual(mac.darkbloom.starts, [])
        self.assertEqual(len(mac.darkbloom.restarts), 1)
        self.assertIn('drainedRestartAt', mac.app.state['lastSwitchFailure'])
        self.assertTrue(mac.serving())
        self.assertEqual(path.read_bytes(), before)


class LaunchAgentTests(Journey):
    def test_loading_darkbloom_s_launch_agent_again_goes_through_the_budget(self):
        """H2's repair (manager.unloaded) starts Darkbloom: a repair of a Mac that is down,
        under the budget and its gates (G4-offlimits-proposed.diff)."""
        mac, budget = self.managed()
        with budget.lock:
            budget.state['quarantine'] = {'since': mac.clock.now, 'reason': gb.QUARANTINE_TEXT}
        start = mac.clock.now
        mac.darkbloom.failed_restart()
        mac.run(600)
        bootstrap = ['/bin/launchctl', 'bootstrap']
        booted = [at for at, argv in mac.darkbloom.commands if at >= start and argv[:2] == bootstrap]
        self.assertEqual(booted, [])
        self.assertIn('stopped restarting it on its own', mac.app.detail)
        with budget.lock:
            budget.state['quarantine'] = None
        self.assertTrue(mac.run(900, until=mac.darkbloom.earning_ready))
        attempts = [a for a in budget.state['attempts'] if a['who'] == 'manager.unloaded']
        self.assertEqual([(a['action'], a['down']) for a in attempts], [('bootstrap', True)])


class StallHoldTests(Journey):
    def test_a_stall_restart_the_budget_holds_says_why_on_the_stall_card(self):
        mac, budget = self.managed()
        stall = mac.app.stall
        now = mac.clock.now
        with stall.lock:
            stall.status, stall.status_at = {'status': 'stalled', 'step': 'restart', 'reason': 'x'}, now
        with budget.lock:
            budget.state['quarantine'] = {'since': now, 'reason': gb.QUARANTINE_TEXT}
        result = {'reason': 'Still no work while network demand held.', 'episodeStart': now - 600}
        with patch.object(mac.app, 'environment_reason', return_value=None):
            started = mac.app.dispatch_stall_restart(
                now, mac.app.live, mac.raw(), GEMMA, [], {}, result
            )
        self.assertFalse(started)
        status = stall.snapshot(now)
        self.assertEqual((status['step'], status['held']), (None, True))
        self.assertIn('stopped restarting it on its own', status['reason'])


class LostBaseGateTests(Journey):
    """B23 on the fake Mac with the restart budget attached: Darkbloom's verdict (a stand-in for
    G3's stall_signal) says not eligible, 4 ready epochs without base, and a test request came
    back model_not_loaded; the session gets no work. Its one restart goes through the stall
    restart path, so every gate holds it: your Stop, Darkbloom Autopilot, Darkbloom updating
    itself (B19), a drain, the restart budget (no pass for a down Mac)."""

    FAILED = "Test request through Darkbloom failed (model_not_loaded). Darkbloom's record of this Mac is out of date."

    def lost(self, before=None):
        mac, budget = self.managed()
        db = mac.darkbloom
        db.lost_sessions = 9  # restarts' new sessions are lost too
        db.lost_until = (math.inf, math.inf)
        db.proc.lost = True
        start = mac.clock.now
        mac.app.guardian_verdict = types.SimpleNamespace(stall_signal=lambda now: {
            'code': 'not_eligible', 'model': GEMMA, 'at': now - 30, 'link': 'unknown',
            'reasons': ['epochs_missed'], 'providerOnline': True, 'accountShared': False,
            'lastBaseAt': start - 20 * 60, 'baseSince': start - 20 * 60, 'baseMissedEpochs': 4,
            'basePaid': False, 'demandHeld': False, 'onBattery': False, 'silenceSeconds': 0,
        })  # fmt: skip
        if before:
            before(mac, budget)
        mac.run(4 * 60)  # no work since: the Mac's own minutes agree with the verdict
        self.evidence(mac)
        return mac, budget

    def evidence(self, mac):
        live = mac.app.live
        mac.app.store.event(live['account'], live['device'], mac.clock.now, 'stall-nudge', GEMMA, self.FAILED)

    def acted(self, mac, since):
        restarts = [e for e in mac.events(('stall-restart',)) if e[0] >= since]
        return restarts, [s for s in mac.darkbloom.starts if s[0] >= since]

    def test_one_restart_then_one_notice(self):
        mac, budget = self.lost()
        since = mac.clock.now
        mac.run(45 * 60)
        restarts, starts = self.acted(mac, since)
        self.assertEqual(len(restarts), 1, mac.events())
        self.assertIn('no base reward for 4 epochs in a row', restarts[0][3])
        self.assertEqual(len(starts), 1)
        self.assertLess(starts[0][0] - since, 120)
        admitted = [a for a in budget.state['attempts'] if a['at'] >= since]
        self.assertEqual([(a['kind'], a['down'], a['bypass']) for a in admitted],
                         [('recovery', False, False)])  # fmt: skip
        held = [e for e in mac.events(('stall-hold', 'manager-notice')) if e[0] >= since]
        self.assertEqual([e[1] for e in held], ['stall-hold'], mac.events())
        self.assertTrue(24 * 60 <= held[0][0] - starts[0][0] <= 28 * 60, held)

    def test_your_stop_holds_it(self):
        mac, budget = self.lost()
        self.assertIsNone(mac.ui_provider('provider-stop'))
        since = mac.clock.now
        mac.run(20 * 60)
        self.assertFalse(mac.darkbloom.running())
        self.assertEqual(self.acted(mac, since), ([], []))

    def test_darkbloom_autopilot_holds_it(self):
        def autopilot(mac, budget):
            db = mac.darkbloom
            db.autopilot = {'enabled': True, 'active': True, 'paused': False, 'revision': 'b23',
                            'selected_models': [GEMMA], 'pinned_models': []}  # fmt: skip
            db.write_state()

        mac, budget = self.lost(before=autopilot)
        since = mac.clock.now
        mac.run(20 * 60)
        self.assertEqual(self.acted(mac, since), ([], []))

    def test_darkbloom_updating_itself_holds_it(self):
        mac, budget = self.lost()
        mac.darkbloom.self_update('0.9.11')
        since = mac.clock.now
        mac.run(5 * 60)  # drained, relaunched on 0.9.11 (a new session, lost too)
        self.assertEqual(mac.darkbloom.version, '0.9.11')
        self.evidence(mac)  # this session's own failed test request
        mac.run(8 * 60)  # before the watchdog's promotion (600 s), then its settle window
        self.assertEqual(self.acted(mac, since)[0], [])
        self.assertEqual([s for s in mac.darkbloom.starts if s[0] >= since + 60], [])
        refused = {d['code'] for d in budget.decisions() if d['who'] == 'stall.restart'
                   and not d['allowed']}  # fmt: skip
        self.assertIn('updating', refused)
        self.assertLessEqual(refused, {'draining', 'updating'})  # its 120-s drain first

    def test_a_drain_holds_it(self):
        def draining(mac, budget):
            db = mac.darkbloom
            step = db.step

            def still_draining(now):
                step(now)
                if db.proc is not None:
                    db.proc.lifecycle = {'outcome': 'draining', 'remaining': 1}
                    db.write_state()

            db.step = still_draining

        mac, budget = self.lost(before=draining)
        since = mac.clock.now
        mac.run(10 * 60)
        self.assertEqual(self.acted(mac, since), ([], []))
        refused = {d['code'] for d in budget.decisions() if d['who'] == 'stall.restart'}
        self.assertEqual(refused, {'draining'})

    def test_the_restart_budget_holds_it_with_no_pass_for_a_down_mac(self):
        def spent(mac, budget):
            now = mac.clock.now
            self.prior_restarts(budget, [now - 1800, now - 1700, now - 1600])  # the hour's 3

        mac, budget = self.lost(before=spent)
        since = mac.clock.now
        mac.run(10 * 60)
        self.assertEqual(self.acted(mac, since), ([], []))
        refused = [d for d in budget.decisions() if d['who'] == 'stall.restart' and not d['allowed']]
        self.assertEqual({d['code'] for d in refused}, {'hour-cap'})
        self.assertTrue(mac.app.stall.snapshot(mac.clock.now).get('held'))

    def test_a_restart_the_budget_keeps_holding_ends_in_one_notice(self):
        """The hour's 3 are used just now (there is no daily cap since 1.62.2): B23's restart is
        held back. After 25 min it counts as one that couldn't start, the notice says so, and
        nothing restarts."""
        def spent(mac, budget):
            now = mac.clock.now
            self.prior_restarts(budget, [now - 300 - i * 100 for i in range(3)])

        mac, budget = self.lost(before=spent)
        since = mac.clock.now
        mac.run(40 * 60)
        self.assertEqual(self.acted(mac, since), ([], []))
        kinds = [e[1] for e in mac.events(('stall-unstarted', 'stall-hold')) if e[0] >= since]
        self.assertEqual(kinds, ['stall-unstarted', 'stall-hold'])
        hold = mac.events(('stall-hold',))[-1]
        self.assertIn('couldn’t start', hold[3])
        self.assertTrue(24 * 60 <= hold[0] - since <= 28 * 60, hold)


class SettlementTimingTests(unittest.TestCase):
    """A voluntary move waits for the moment just after Darkbloom's base-reward check; a
    repair never waits."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        self.o = Optimizer(self.h, Mock(), self.tmp.name, threading.Event(), Mock())
        self.o.state.update(account='acct', mode='demand')  # the manager is on
        self.o.guardian_budget = gb.RestartBudget(self.h, self.o, rng=lambda: 1.0)
        self.now = 1790690400.0  # a 5-minute boundary
        with self.h.lock:
            for i, phase in enumerate((172.1, 178.1, 172.3)):
                at = self.now - 900 + 300 * i + phase
                self.h.db.execute('INSERT INTO credits VALUES(?,?,?,?,?,?)', ('acct', i, at, 'base_reward', 1852, 0))
            self.h.db.commit()

    def hold(self, at, counting=True):
        return self.hold_raw(at, {}, counting)

    def hold_raw(self, at, raw, counting=True):
        with patch.object(self.o, 'tracking', return_value={'counting': counting}):
            return self.o.guardian_hold(at, 'manager.excursion', QWEN, raw, 'A better model.')

    def test_a_voluntary_move_waits_for_the_quiet_window(self):
        # Settlement at ~172 s: the window runs 192-212 s past each boundary (a 100 s restart
        # can't end before the boundary, so it is the 20-second minimum).
        text, until = self.hold(self.now + 30)
        self.assertAlmostEqual(until, self.now + 172.3 + 20)
        self.assertIn('just after Darkbloom’s 5-minute base-reward check', text)
        self.assertIsNone(self.hold(self.now + 195))
        self.assertAlmostEqual(self.hold(self.now + 215)[1], self.now + 300 + 192.3)

    def live_raw(self, version='0.9.11'):
        return {'advertised_models': [GEMMA], 'version': version}

    def test_a_live_move_does_not_wait_for_the_quiet_window_and_says_nothing_of_a_period(self):
        # Gemma to Qwen on Darkbloom 0.9.11 goes by `darkbloom switch`: no reconnect gap to fit.
        raw = self.live_raw()
        with patch.object(self.o, 'tracking', return_value={'counting': True}):
            self.assertIsNone(self.o.guardian_hold(self.now + 30, 'manager.excursion', QWEN, raw, 'Better.'))
            held = self.o.voluntary_held(self.now + 30, 'manager.excursion', QWEN, raw, {'reason': 'Qwen pays 2.4x.'})
        self.assertFalse(held)
        self.assertEqual(self.o.guardian_budget.view(self.now)['hour'], 0)  # a preview counts nothing

    def test_a_move_that_restarts_still_waits(self):
        for raw in (
            self.live_raw('0.9.9'),  # no live switch before 0.9.10
            {'advertised_models': [QWEN], 'version': '0.9.11'},  # the same model again is a restart
        ):
            with self.subTest(raw=raw):
                text, until = self.hold_raw(self.now + 30, raw)
                self.assertIn('base-reward check', text)
                self.assertAlmostEqual(until, self.now + 172.3 + 20)

    def test_a_move_is_not_live_when_the_manager_is_off(self):
        self.assertTrue(self.o.live_move(self.live_raw(), QWEN))
        self.o.state['demandPolicy'] = {'managerStrategy': 0}  # the legacy strategy, not the Manager
        self.assertFalse(self.o.live_move(self.live_raw(), QWEN))
        text, until = self.hold_raw(self.now + 30, self.live_raw())
        self.assertIn('base-reward check', text)

    def test_the_setting_can_turn_the_live_shortcut_off(self):
        with patch('optimizer.LIVE_SKIPS_SETTLEMENT_WAIT', False):
            text, until = self.hold_raw(self.now + 30, self.live_raw())
        self.assertIn('base-reward check', text)

    def test_a_live_move_is_not_held_by_the_restart_cap(self):
        budget = self.o.guardian_budget
        now = time.time()  # guardian_check asks the budget for the real clock
        for i in range(3):
            self.assertTrue(budget.admit('manager.excursion', 'voluntary', target=QWEN, now=now - 3000 + i * 10)['allowed'])
            with budget.lock:
                budget.state['backoff'] = {'count': 0}
        self.assertEqual(budget.check('manager.excursion', 'voluntary', target=QWEN, now=now)['code'], 'hour-cap')
        with patch.object(self.o, 'tracking', return_value={'counting': True}):
            self.assertIsNone(self.o.guardian_hold(now, 'manager.excursion', QWEN, self.live_raw(), 'Better.'))
            held = self.o.guardian_hold(now, 'manager.excursion', QWEN, self.live_raw('0.9.9'), 'Better.')
        self.assertIn('3 times in the last hour', held[0])

    def test_a_dark_mac_goes_at_once(self):
        self.assertIsNone(self.hold(self.now + 30, counting=False))

    def test_the_demand_path_says_when_it_goes(self):
        with patch.object(self.o, 'tracking', return_value={'counting': True}):
            held = self.o.voluntary_held(self.now + 30, 'manager.excursion', QWEN, {}, {'reason': 'Qwen pays 2.4x.'})
        self.assertTrue(held)
        self.assertTrue(self.o.detail.startswith('Qwen pays 2.4x. Switching at '))
        self.assertAlmostEqual(self.o.next_switch, self.now + 192.3)

    def test_a_budget_refusal_holds_the_move_with_its_reason(self):
        budget = self.o.guardian_budget
        with budget.lock:
            budget.state['quarantine'] = {'since': self.now, 'reason': gb.QUARANTINE_TEXT}
        text, until = self.hold(self.now + 195)
        self.assertIsNone(until)
        self.assertIn('stopped restarting it on its own', text)

    def test_without_the_module_every_call_goes_ahead(self):
        self.o.guardian_budget = None
        self.assertIsNone(self.o.guardian_check('manager.watchdog', 'recovery', record=True))
        self.assertIsNone(self.o.guardian_purge('optimizer.switch-purge'))
        self.assertIsNone(self.hold(self.now + 30))

    def test_a_broken_budget_never_blocks_a_repair(self):
        self.o.guardian_budget = Mock(admit=Mock(side_effect=RuntimeError('boom')))
        with self.assertLogs('bloom.optimizer', 'ERROR'):
            self.assertIsNone(self.o.guardian_check('manager.watchdog', 'recovery', record=True))

    def test_the_collector_hook(self):
        self.assertIsInstance(gb.attach(self.h, self.o), gb.RestartBudget)
        with patch.object(gb, 'RestartBudget', side_effect=RuntimeError('boom')):
            with self.assertLogs('bloom.guardian_budget', 'ERROR'):
                self.assertIsNone(gb.attach(self.h, self.o))


if __name__ == '__main__':
    unittest.main()
