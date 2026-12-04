"""Guardian under Darkbloom 0.9.15 Autopilot: the phase map (guardian_modes.AUTOPILOT_POLICY),
what each Guardian part does per phase, and the no-work recovery (Guardian.unstick: a test
request, then in shadow or waiting one same-model `darkbloom restart`, never a model command).

work/reliability-research-2026-09-29/AUTOPILOT-GUARDIAN.md has the map with its sources.
"""

import json
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import guardian_budget as gb
import guardian_modes as gm
import guardian_verdict as gv
import test_stall_recovery as ladder
from fake_darkbloom import GPT, user_mac
from history import History
from optimizer_store import OptimizerStore
from stall_control import StallControl
from test_guardian_modes import demand_for, details, enroll, quiet_stall

MANUAL = {'mode': 'observe'}
DEMAND = {'mode': 'demand', 'demandPolicy': {}}
PHASES = ('shadow', 'waiting', 'active', 'paused', 'transitioning', 'recovering')


def daemon(phase, **snapshot):
    """daemon-state as Darkbloom 0.9.15 writes it while enrolled (DaemonStateFile.swift)."""
    flags = {
        'enabled': True,
        'active': phase in ('active', 'transitioning'),
        'observe_only': phase == 'shadow',
        'paused': phase == 'paused',
        **snapshot,
    }
    return {'autopilot': flags, 'autopilot_phase': phase, 'written_at': time.time() - 2}


class PhaseMapTests(unittest.TestCase):
    def test_every_phase_maps_to_who_owns_the_models(self):
        want = {
            'off': 'off',
            'shadow': 'ordinary',
            'waiting': 'ordinary',
            'active': 'owns',
            'paused': 'frozen',
            'transitioning': 'settling',
            'recovering': 'settling',
        }
        for phase, policy in want.items():
            raw = {} if phase == 'off' else daemon(phase)
            self.assertEqual(gm.autopilot_phase(raw), phase, phase)
            self.assertEqual(gm.autopilot_policy(raw), policy, phase)

    def test_enrolled_in_any_phase_is_autopilot_for_the_model_command_ban(self):
        for phase in PHASES:
            self.assertTrue(gm.autopilot(daemon(phase)), phase)
        self.assertFalse(gm.autopilot({'autopilot_phase': 'off'}))
        self.assertFalse(gm.autopilot({'autopilot': {'enabled': False}, 'autopilot_phase': 'shadow'}))

    def test_flags_stand_in_for_a_missing_phase_and_an_unknown_phase_waits(self):
        fresh = lambda **raw: {**raw, 'written_at': time.time() - 2}
        self.assertEqual(gm.autopilot_phase(fresh(autopilot={'enabled': True, 'observe_only': True})), 'shadow')
        self.assertEqual(gm.autopilot_phase(fresh(autopilot={'enabled': True, 'active': True})), 'active')
        self.assertEqual(gm.autopilot_phase(fresh(autopilot={'enabled': True, 'paused': True})), 'paused')
        self.assertEqual(gm.autopilot_phase(fresh(autopilot={'enabled': True})), 'waiting')
        self.assertEqual(gm.autopilot_phase(fresh(autopilot=True)), 'waiting')
        # An Autopilot command in flight, from the snapshot alone.
        running = fresh(autopilot={'enabled': True, 'active': True, 'active_command_id': 'c1'})
        self.assertEqual(gm.autopilot_phase(running), 'transitioning')
        # No daemon writing (stale): what it will be when it runs, never 'off' while enrolled.
        self.assertEqual(gm.autopilot_phase({'autopilot': {'enabled': True, 'active': True}}), 'waiting')
        odd = fresh(autopilot={'enabled': True}, autopilot_phase='rebalancing')
        self.assertEqual((gm.autopilot_phase(odd), gm.autopilot_policy(odd)), ('unknown', 'settling'))

    def test_scope_and_words_per_phase(self):
        for settings in (MANUAL, DEMAND):
            for phase in PHASES:
                s = gm.decide(settings, True, False, GPT, phase)
                self.assertEqual((s['scope'], s['owner']), ('autopilot', 'autopilot'), phase)
                self.assertFalse(s['keepWarm'], phase)  # never the manager's --model restore
                self.assertTrue(s['repairs'], phase)
                self.assertEqual(s['autopilotPhase'], phase)
        words = {p: gm.decide(MANUAL, True, False, GPT, p)['reason'] for p in PHASES}
        self.assertIn('shadow mode', words['shadow'])
        self.assertIn('doesn’t change your models yet', words['shadow'])
        self.assertIn('restart of the same model', words['waiting'])
        self.assertIn('manages which models are loaded', words['active'])
        self.assertIn('test request', words['active'])
        self.assertIn('leaves them alone', words['paused'])
        for phase in ('transitioning', 'recovering'):
            self.assertIn('changing the models', words[phase])
        # A bool (an older caller) is enrolled with an unknown phase: wait.
        self.assertEqual(gm.decide(MANUAL, True, False, GPT, True)['autopilotPolicy'], 'settling')
        self.assertEqual(gm.decide(MANUAL, True, False, GPT, False)['scope'], 'manual')

    def test_holds_every_model_command_in_every_phase(self):
        s = gm.decide(DEMAND, True, False, GPT, 'shadow')
        for kind in ('voluntary', 'recovery'):
            self.assertTrue(gm.holds(s, kind))
        self.assertFalse(gm.holds(s, 'repair'))


def daemon_0916(phase, **snapshot):
    """daemon-state as Darkbloom 0.9.16 writes it: the snapshot is `autopilot_state`
    (DaemonState+Coding.swift:16,48-49); the phase and operation keep their names."""
    raw = daemon(phase, **snapshot)
    raw['autopilot_state'] = raw.pop('autopilot')
    return raw


class NoModelCommandTests(unittest.TestCase):
    """Darkbloom 0.9.16 no longer refuses `start --model` on an enrolled Mac (it rewrites the
    enrolled models and drops the lease), so BloomGauge's own checks are the only guard: every
    Guardian path that could send one sees Autopilot in both daemon-state shapes."""

    def test_both_daemon_state_shapes_are_read(self):
        for shape in (daemon, daemon_0916):
            for phase in PHASES:
                raw = shape(phase)
                self.assertTrue(gm.autopilot(raw), (shape.__name__, phase))
                self.assertEqual(gm.autopilot_phase(raw), phase, shape.__name__)
            snapshot_only = {
                'autopilot_state': {'enabled': True, 'observe_only': True},
                'written_at': time.time() - 2,
            }
            self.assertEqual(gm.autopilot_phase(snapshot_only), 'shadow')

    def test_g1_scope_and_its_restore(self):
        raw = daemon_0916('shadow')
        s = gm.decide(MANUAL, True, False, GPT, gm.autopilot_phase(raw))
        self.assertEqual((s['scope'], s['keepWarm']), ('autopilot', False))  # no keep(): no restore
        self.assertTrue(gm.holds(s, 'recovery'))

    def test_the_budget_refuses_a_model_command_without_any_scope(self):
        for phase in PHASES:
            for action in ('restart', 'start', 'switch'):
                code = gb.gate('recovery', daemon_0916(phase), time.time(), action=action)
                self.assertEqual(code[0], 'autopilot', (phase, action))

    def test_keep_my_model_loaded_never_restarts_with_model(self):
        import guardian_idle

        keep = object.__new__(guardian_idle.KeepLoaded)
        keep.o = SimpleNamespace()
        for shape in (daemon, daemon_0916):
            for phase in PHASES:
                why = keep.hold({'mode': 'observe'}, {}, shape(phase), 1000.0)
                self.assertIn('Darkbloom Autopilot is on', why, (shape.__name__, phase))

    def test_the_stall_ladder_and_g11_see_it(self):
        import guardian_shadow as gs
        import guardian_shadow_plan as gsp

        stall = StallControl(SimpleNamespace(store=None), keychain=lambda: None)
        for phase in PHASES:
            raw = daemon_0916(phase)
            self.assertTrue(stall.autopilot(raw), phase)  # B23 and the starved notice step back
            self.assertTrue(gs.autopilot(raw), phase)  # G11's local.autopilot
        obs = {'local': {'autopilot': True}, 'host': {'awake': True}}
        for action in ('restart', 'start', 'reload', 'purge_reload'):
            self.assertEqual(gsp.gate(action, {'run': True}, obs, 1000.0), 'gate.autopilot', action)


class BudgetGateTests(unittest.TestCase):
    """guardian_budget.gate: under Autopilot only the launch agent's load, and a plain
    `darkbloom restart` while Autopilot changes nothing (shadow, waiting)."""

    def gate(self, phase, action='restart', plain=False, policy=None):
        raw = daemon(phase)
        scope = {'scope': 'autopilot', 'autopilotPolicy': policy or gm.autopilot_policy(raw)}
        return gb.gate('recovery', raw, time.time(), scope=scope, action=action, plain=plain)

    def test_a_plain_restart_passes_only_in_shadow_and_waiting(self):
        for phase in ('shadow', 'waiting'):
            self.assertIsNone(self.gate(phase, plain=True), phase)
        for phase in ('active', 'paused', 'transitioning', 'recovering'):
            self.assertEqual(self.gate(phase, plain=True)[0], 'autopilot', phase)

    def test_a_model_command_never_passes(self):
        for phase in PHASES:
            for action in ('restart', 'start', 'switch'):
                self.assertEqual(self.gate(phase, action)[0], 'autopilot', (phase, action))
            # 'plain' is for `darkbloom restart` only.
            self.assertEqual(self.gate(phase, 'start', plain=True)[0], 'autopilot', phase)

    def test_scope_and_daemon_state_must_both_say_ordinary(self):
        self.assertEqual(self.gate('active', plain=True, policy='ordinary')[0], 'autopilot')
        self.assertEqual(self.gate('shadow', plain=True, policy='owns')[0], 'autopilot')

    def test_the_launch_agent_load_passes_in_every_phase(self):
        for phase in PHASES:
            self.assertIsNone(self.gate(phase, 'bootstrap'), phase)


class BrokenCliTests(unittest.TestCase):
    """Darkbloom 0.9.15 (PR #1305, issue #1306): its CLI can't read its own daemon-state, so
    start/restart/stop need --force; BloomGauge sends no CLI command to it (never --force), and
    says so once. The test request (HTTP) and the launch agent's load (launchctl) still go."""

    def setUp(self):
        import tempfile
        from test_guardian_budget import ACCOUNT, NOW, FakeOptimizer, serving

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        self.now = NOW
        self.raw = serving(version='0.9.15')
        self.o = FakeOptimizer(tmp.name, raw=self.raw, mode='observe')
        self.budget = gb.RestartBudget(self.h, self.o, rng=lambda: 1.0)
        self.budget.paid_work = lambda start, end, account: None
        self.budget.awake = lambda start, end: True
        self.budget.health = lambda at, account: None
        self.account = ACCOUNT

    def test_every_cli_command_waits_on_0_9_15_only(self):
        for action in ('start', 'restart', 'switch'):
            code = gb.gate('recovery', self.raw, self.now, action=action)
            self.assertEqual(code[0], 'cli-broken', action)
            self.assertIn('Darkbloom 0.9.15 can’t take commands from other apps. 0.9.16 fixes '
                          'this and installs automatically.', code[1])  # fmt: skip
        self.assertIsNone(gb.gate('recovery', self.raw, self.now, action='bootstrap'))
        for version in ('0.9.14', '0.9.16', 'v0.9.16', None):
            raw = {**self.raw, 'version': version}
            self.assertIsNone(gb.gate('recovery', raw, self.now, action='restart'), version)
        self.assertEqual(gb.cli_broken({'version': 'v0.9.15'}), '0.9.15')
        # Under Autopilot in shadow, the plain restart waits too.
        shadow = {**self.raw, **daemon('shadow')}
        scope = {'scope': 'autopilot', 'autopilotPolicy': 'ordinary'}
        code = gb.gate('recovery', shadow, self.now, scope=scope, action='restart', plain=True)
        self.assertEqual(code[0], 'cli-broken')

    def test_one_notice_per_version_and_a_status_line_every_time(self):
        for _ in range(3):
            decision = self.budget.check('guardian.stall', 'recovery', 'x', raw=self.raw, now=self.now)
            self.assertFalse(decision['allowed'])
            self.assertEqual(decision['code'], 'cli-broken')
        notices = [e for e in self.o.store.events if e[3] == 'manager-notice']
        self.assertEqual(len(notices), 1)
        self.assertIn('Darkbloom 0.9.15 can’t take commands from other apps', notices[0][5])
        # A user's own command is never blocked by the budget.
        self.assertTrue(self.budget.check('you', 'manual', 'x', raw=self.raw, now=self.now)['allowed'])


class VerdictTests(unittest.TestCase):
    def test_an_autopilot_change_is_neither_a_stall_nor_dark(self):
        for phase in ('transitioning', 'recovering'):
            self.assertTrue(gv.autopilot_changing(daemon(phase)), phase)
        for phase in ('shadow', 'waiting', 'active', 'paused'):
            self.assertFalse(gv.autopilot_changing(daemon(phase)), phase)
        self.assertTrue(gv.autopilot_changing(daemon('active', active_command_id='c1')))
        self.assertFalse(gv.autopilot_changing({}))


class UnstickTests(unittest.TestCase):
    """Guardian.unstick on the stall ladder's fixture (test_stall_recovery: steady work on 'a'
    until T0, then none while its demand holds): a probe is due at T0+5 min, a restart at
    T0+8 min."""

    def setUp(self):
        base = ladder.ControlTests
        base.setUp(self)
        self.runner = Mock(return_value=None)
        self.checks = []
        self.toml = ['a']

        def guardian_check(who, kind, why='', target=None, raw=None, record=False, **context):
            self.checks.append({'who': who, 'record': record, 'raw': raw, **context})
            decision = gb.gate('recovery', raw, 0, scope=self.scope_view(), **{
                k: v for k, v in context.items() if k in ('action', 'plain')})  # fmt: skip
            return decision[1] if decision else None

        o = self.o
        o.h = SimpleNamespace(cache=lambda *a: None)
        o.state = {'mode': 'observe'}
        o.worker = o.warmup_worker = None
        o.command_lock = threading.Lock()
        o.stop = threading.Event()
        o.update_guard = SimpleNamespace(active=lambda: False)
        o.save = lambda: None
        o.guardian_check = guardian_check
        o.runner = self.runner
        o.binary = '/fake/darkbloom'
        o.note_command = Mock()
        # Optimizer.restart_service (BK Main's contract): `darkbloom restart`, no --model.
        o.restart_service = Mock(
            side_effect=lambda who, why, **k: self.runner([o.binary, 'restart'])
        )
        o.status = 'observing'
        o.read_options = lambda: ('a', ['--model', 'a'], {})
        self.stall = self.control()
        self.stall.start_nudge = Mock(side_effect=lambda *a, started=None, **k: started() or True)
        o.stall = self.stall
        self.guardian = gm.Guardian(o)
        self.patch_toml()

    def patch_toml(self):
        original = gm.manager.toml_models
        gm.manager.toml_models = lambda home, options: list(self.toml) if self.toml else None
        self.addCleanup(setattr, gm.manager, 'toml_models', original)
        backend = gm.backend_list
        gm.backend_list = lambda home, options, key: None
        self.addCleanup(setattr, gm, 'backend_list', backend)

    control = ladder.ControlTests.control

    def tearDown(self):
        ladder.ControlTests.tearDown(self)

    def scope_view(self):
        s = self.s
        return {'scope': s['scope'], 'autopilotPolicy': s['autopilotPolicy']}

    def raw_at(self, now, phase):
        return {
            **daemon(phase),
            'started_at': ladder.T0 - 9000,
            'pid': 1,
            'written_at': now - 2,
            'advertised_models': ['a', 'b', 'c'],  # enrolled: every selected model
            'warm_models': ['a'],
            'trust': {'status': 'online', 'trust_level': 'hardware'},
            'inference_active': False,
        }

    def tick(self, now, phase, settings=MANUAL):
        raw = self.raw_at(now, phase)
        self.o.read_state = lambda: dict(raw)
        self.s = gm.decide(settings, True, False, 'a', phase)
        live = {'account': 'acct', 'device': 'mac', 'provider': {'online': True}}
        text = self.guardian.unstick(now, settings, live, raw, self.s)
        worker = self.o.worker
        if worker is not None:
            worker.join(5)
        return text

    def kinds(self):
        return [e[0] for e in self.store.events]

    def test_active_no_work_gets_test_requests_never_a_restart(self):
        for row in ladder.network(end=ladder.T0 + 7200)['a']:  # demand holds for two hours
            self.h.db.execute(
                'INSERT OR REPLACE INTO opt_network VALUES(?,?,?,?,?,?)',
                (row['at'], 'a', row['active'], 0, row['warm'], 100),
            )
        text = self.tick(ladder.T0 + 300, 'active')
        self.assertIn('BloomGauge sent Darkbloom a test request to get work flowing again', text)
        self.assertEqual(self.stall.start_nudge.call_count, 1)
        self.assertEqual(self.stall.start_nudge.call_args.args[2], 'a')
        # The restart step comes due: under Autopilot's ownership another test request at most
        # every 30 min, never `darkbloom restart` and never a model command.
        for at in range(ladder.T0 + 480, ladder.T0 + 300 + 1800, 60):
            self.tick(at, 'active')
        self.assertEqual(self.stall.start_nudge.call_count, 1)
        self.tick(ladder.T0 + 300 + 1800, 'active')
        self.assertEqual(self.stall.start_nudge.call_count, 2)
        self.runner.assert_not_called()
        self.o.dispatch_stall_restart.assert_not_called()
        self.assertNotIn('stall-restart', self.kinds())
        self.assertEqual([c for c in self.checks if c.get('record')], [])
        guardian = [e[2] for e in self.store.events if e[0] == 'guardian']
        self.assertEqual(len(guardian), 2)
        self.assertIn('Darkbloom Autopilot’s models (Autopilot): BloomGauge sent Darkbloom a test request', guardian[0])

    def test_paused_autopilot_is_left_alone(self):
        for at in range(ladder.T0 + 300, ladder.T0 + 1200, 60):
            text = self.tick(at, 'paused')
        self.assertIn('Autopilot is paused', text)
        self.stall.start_nudge.assert_not_called()
        self.runner.assert_not_called()

    def test_shadow_no_work_gets_a_test_request_then_one_same_model_restart(self):
        self.tick(ladder.T0 + 300, 'shadow')
        self.assertEqual(self.kinds()[:1], ['stall-probe'])
        text = self.tick(ladder.T0 + 480, 'shadow')
        self.assertIn('Restarting Darkbloom on the same models (Autopilot shadow)', text)
        self.runner.assert_called_once()
        argv = self.runner.call_args.args[0]
        self.assertEqual(argv, ['/fake/darkbloom', 'restart'])  # never --model
        self.assertIn('stall-restart', self.kinds())
        recorded = [c for c in self.checks if c.get('record')]
        self.assertEqual(len(recorded), 1)
        self.assertEqual((recorded[0]['action'], recorded[0]['plain']), ('restart', True))
        self.assertEqual(self.o.restart_service.call_args.args[0], 'guardian.autopilot-stall')
        self.assertIsNone(self.o.state.get('pending'))
        self.assertTrue(any('restarted Darkbloom on the same models' in e[2] for e in self.store.events))

    def test_a_restart_darkbloom_refuses_up_front_is_nothing_sent(self):
        from autopilot import AutopilotOwns, DarkbloomCantTakeCommands

        for error in (DarkbloomCantTakeCommands('0.9.15'), AutopilotOwns(phase='shadow', running=True)):
            self.o.restart_service = Mock(side_effect=error)
            self.store.events.clear()
            self.tick(ladder.T0 + 300, 'shadow')
            self.tick(ladder.T0 + 480, 'shadow')
            self.o.restart_service.assert_called_once()
            self.assertFalse(any('restart failed' in e[2] or 'did not work' in e[2] for e in self.store.events))
            self.assertIsNone(self.o.state.get('pending'))
            self.assertIn(str(error), self.o.detail)
            self.h.db.execute("DELETE FROM opt_events")

    def test_restart_darkbloom_from_why_not_earning_under_autopilot(self):
        # Why not earning?'s Restart (StallControl.ask_restart) under Autopilot: BloomGauge's own
        # `darkbloom restart` (restart_service), which keeps Autopilot on: no Terminal.
        now = ladder.T0 + 60
        for phase in ('active', 'paused', 'shadow'):
            with self.subTest(phase):
                self.o.restart_service.reset_mock()
                self.o.raw = self.raw_at(now, phase)
                self.s = gm.decide(MANUAL, True, False, 'a', phase)
                self.o.guardian = self.guardian
                answer = self.stall.ask_restart('id-' + phase, 'a', now)
                self.assertTrue(answer['ok'], answer)
                self.tick(now + 15, phase)
                self.o.restart_service.assert_called_once()
                self.assertEqual(self.o.restart_service.call_args.args[0], 'stall.restart')
                plain = [c['plain'] for c in self.checks if c.get('record')][-1]
                self.assertEqual(plain, 'user')
                now += 3 * 3600
        # Not while Autopilot is moving models, and never on 0.9.15.
        self.o.raw = self.raw_at(now, 'transitioning')
        self.s = gm.decide(MANUAL, True, False, 'a', 'transitioning')
        answer = self.stall.ask_restart('id-t', 'a', now)
        self.assertFalse(answer['ok'])
        self.assertIn('changing the models', answer['reason'])
        self.o.raw = {**self.raw_at(now, 'active'), 'version': '0.9.15'}
        self.s = gm.decide(MANUAL, True, False, 'a', 'active')
        answer = self.stall.ask_restart('id-15', 'a', now)
        self.assertFalse(answer['ok'])
        self.assertIn('0.9.15 can’t take commands from other apps', answer['reason'])

    def test_waiting_restarts_like_shadow(self):
        self.tick(ladder.T0 + 300, 'waiting')
        self.tick(ladder.T0 + 480, 'waiting')
        self.assertEqual(self.runner.call_args.args[0], ['/fake/darkbloom', 'restart'])

    def test_no_restart_when_it_could_load_other_models(self):
        # Enrolled with no enabled_models (or another list), a start loads up to three of
        # Autopilot's models (StartupPreload.swift:122-140): hold, say why.
        self.tick(ladder.T0 + 300, 'shadow')  # the test request first
        for toml in (None, ['a', 'b'], ['b']):
            with self.subTest(toml=toml):
                self.toml = toml
                self.runner.reset_mock()
                text = self.tick(ladder.T0 + 480, 'shadow')
                self.runner.assert_not_called()
                self.assertIn('doesn’t restart Darkbloom under Autopilot here', text)

    def test_autopilot_changing_models_is_waited_out(self):
        for phase in ('transitioning', 'recovering'):
            with self.subTest(phase=phase):
                text = self.tick(ladder.T0 + 600, phase)
                self.assertIn('changing the models', text)
                self.stall.start_nudge.assert_not_called()
                self.runner.assert_not_called()
                self.assertEqual(self.stall.snapshot(ladder.T0 + 600)['status'], 'inactive')

    def test_nothing_loaded_is_not_a_stall(self):
        raw = {**self.raw_at(ladder.T0 + 300, 'active'), 'warm_models': []}
        s = gm.decide(MANUAL, True, False, 'a', 'active')
        live = {'account': 'acct', 'device': 'mac'}
        self.assertIsNone(self.guardian.unstick(ladder.T0 + 300, MANUAL, live, raw, s))
        self.stall.start_nudge.assert_not_called()

    def outside_session(self, now, **identity):
        """58: Darkbloom restarted itself and the session never served, so tracking() never
        counts (no pre-warm proof of BloomGauge's own); identity verified for this session."""
        self.o.tracking = lambda raw, now, cleared=True: {'counting': False}
        session = (ladder.T0 - 9000, 1)
        self.o.identity_ok = identity.get('ok', True)
        self.o.identity_at = identity.get('at', now - 30)
        self.o.identity_session = identity.get('session', session)
        self.o.warmup = identity.get('warmup', {})
        raw_at = self.raw_at
        self.raw_at = lambda at, phase: {
            **raw_at(at, phase), 'attestation_public_key': 'pk', **identity.get('raw', {})}

    def test_an_unserved_outside_session_still_gets_the_ladder(self):
        self.outside_session(ladder.T0 + 300)
        self.tick(ladder.T0 + 300, 'shadow')
        self.assertEqual(self.kinds()[:1], ['stall-probe'])
        self.o.identity_at = ladder.T0 + 450  # re-verified every minute while it runs
        self.tick(ladder.T0 + 480, 'shadow')
        self.assertEqual(self.runner.call_args.args[0], ['/fake/darkbloom', 'restart'])

    def test_the_outside_gate_needs_a_live_verified_session(self):
        now = ladder.T0 + 300
        cases = {
            'identity not verified': {'ok': False},
            'identity stale': {'at': now - 600},
            'identity of another session': {'session': (ladder.T0 - 9000, 2)},
            'own warm-up running': {'warmup': {'status': 'warming'}},
            'stale daemon-state': {'raw': {'written_at': now - 120}},
            'no device key': {'raw': {'attestation_public_key': ''}},
            'not online': {'raw': {'trust': {'status': 'connecting'}}},
            'admission closed': {'raw': {'model_switch': {'outcome': 'failed'}}},
        }
        for i, (name, identity) in enumerate(cases.items()):
            with self.subTest(name):
                if i:
                    self.tearDown()
                    self.setUp()
                self.outside_session(now, **identity)
                self.tick(now, 'shadow')
                self.stall.start_nudge.assert_not_called()
                self.assertEqual(self.stall.snapshot(now)['status'], 'inactive')

    def test_keep_this_mac_earning_off_in_manual_does_nothing(self):
        settings = {**MANUAL, gm.SETTING: {'enabled': False}}
        self.s = gm.decide(settings, True, False, 'a', 'active')
        self.assertFalse(self.s['repairs'])
        raw = self.raw_at(ladder.T0 + 300, 'active')
        live = {'account': 'acct', 'device': 'mac'}
        self.assertIsNone(self.guardian.unstick(ladder.T0 + 300, settings, live, raw, self.s))
        self.stall.start_nudge.assert_not_called()

    def test_the_manager_on_steps_back_and_the_guardian_still_nudges(self):
        text = self.tick(ladder.T0 + 300, 'active', settings=DEMAND)
        self.assertIn('test request', text)
        self.o.dispatch_stall_restart.assert_not_called()


class KeepSavedTests(unittest.TestCase):
    """Shadow and waiting: Darkbloom's ordinary idle unload leaves nothing loaded; one local
    request loads the saved selection again (no CLI, no --model, nothing evicted)."""

    setUp = UnstickTests.setUp
    tearDown = UnstickTests.tearDown
    control = UnstickTests.control
    patch_toml = UnstickTests.patch_toml
    raw_at = UnstickTests.raw_at

    def keep(self, now, phase, **changes):
        chosen = gm.manager.idle_unload_chosen
        gm.manager.idle_unload_chosen = lambda home, options: self.chosen
        self.addCleanup(setattr, gm.manager, 'idle_unload_chosen', chosen)
        raw = {**self.raw_at(now, phase), 'warm_models': [], 'started_at': now - 3600, **changes}
        self.o.read_state = lambda: dict(raw)
        self.o.darkbloom_updating = lambda now: None
        s = gm.decide(MANUAL, True, False, 'a', phase)
        live = {'account': 'acct', 'device': 'mac'}
        text = self.guardian.keep_saved(now, MANUAL, live, raw, s)
        if self.o.worker is not None:
            self.o.worker.join(5)
        return text

    chosen = False

    def test_shadow_and_waiting_load_the_saved_model_again_locally(self):
        for phase in ('shadow', 'waiting'):
            self.guardian.reload_at = None
            self.local.reset_mock()
            text = self.keep(ladder.T0, phase)
            self.assertIn('Loading it again with one local request', text)
            self.local.assert_called_once()
            self.assertEqual(self.local.call_args.args[3], 'a')
        self.runner.assert_not_called()  # no CLI
        self.assertTrue(any('Loaded a again with a local request' in e[2] for e in self.store.events))

    def test_without_a_local_endpoint_the_test_request_loads_it(self):
        from prewarm import WarmupError

        self.local.side_effect = WarmupError('no endpoint', code='endpoint-configuration')
        self.keep(ladder.T0, 'shadow')
        self.route.assert_called_once_with('a', 'secret-key')
        self.assertTrue(any('through Darkbloom' in e[2] for e in self.store.events))

    def test_at_most_every_15_minutes(self):
        self.keep(ladder.T0, 'shadow')
        self.assertIsNone(self.keep(ladder.T0 + 600, 'shadow'))
        self.assertEqual(self.local.call_count, 1)
        self.keep(ladder.T0 + gm.RELOAD_GAP_SECONDS, 'shadow')
        self.assertEqual(self.local.call_count, 2)

    def test_never_where_it_could_change_models_or_isn_t_wanted(self):
        cases = {
            'active': ('active', {}),
            'paused': ('paused', {}),
            'transitioning': ('transitioning', {}),
            'another model loaded': ('shadow', {'warm_models': ['b']}),
            'just started': ('shadow', {'started_at': ladder.T0 - 60}),
            'loading': ('shadow', {'load_transition_active': True}),
            'not trusted': ('shadow', {'trust': {'status': 'verifying'}}),
        }
        for name, (phase, changes) in cases.items():
            with self.subTest(name):
                self.guardian.reload_at = None
                self.assertIsNone(self.keep(ladder.T0, phase, **changes))
        self.toml = ['a', 'b', 'c']
        self.assertIsNone(self.keep(ladder.T0, 'shadow'))
        self.toml = ['a']
        self.chosen = True  # you chose "free when idle" in Darkbloom
        self.assertIsNone(self.keep(ladder.T0, 'shadow'))
        self.local.assert_not_called()


class PeerTriggerTests(unittest.TestCase):
    """The headline case: Macs like this one get work on the same model, this one none, under
    Autopilot: the ladder's peer evidence (cell, then chip, then network) arms the test request."""

    import test_peer_stall as peer

    setUp = peer.ControlTests.setUp
    tearDown = peer.ControlTests.tearDown

    def test_peers_busy_and_no_work_gets_the_test_request(self):
        from test_peer_stall import GEMMA, T0

        o = self.o
        o.h = SimpleNamespace(cache=lambda *a: None)
        o.state = {'mode': 'observe'}
        o.read_options = lambda: (GEMMA, [], {})
        stall = self.control
        stall.start_nudge = Mock(side_effect=lambda *a, started=None, **k: started() or True)
        o.stall = stall
        g = gm.Guardian(o)
        now = T0 + 660
        raw = {
            **daemon('active'), 'started_at': T0 - 9000, 'written_at': now - 2,
            'advertised_models': [GEMMA, GPT], 'warm_models': [GEMMA],
            'trust': {'status': 'online'}, 'inference_active': False,
        }  # fmt: skip
        s = gm.decide(MANUAL, True, False, GEMMA, 'active')
        text = g.unstick(now, MANUAL, {'account': 'acct', 'device': 'mac'}, raw, s)
        self.assertIn('while 6 similar Macs got work', text)
        self.assertEqual(stall.start_nudge.call_count, 1)
        self.assertEqual(stall.start_nudge.call_args.args[2], GEMMA)
        probe = [e for e in self.store.events if e[0] == 'stall-probe']
        self.assertTrue(probe[0][2].startswith("Macs like yours are getting work; this one isn't."))
        # Transitioning: Darkbloom refuses work meanwhile, so no test request.
        stall.start_nudge.reset_mock()
        s = gm.decide(MANUAL, True, False, GEMMA, 'transitioning')
        g.unstick(now + 1800, MANUAL, {'account': 'acct', 'device': 'mac'},
                  {**raw, **daemon('transitioning'), 'written_at': now + 1798}, s)  # fmt: skip
        stall.start_nudge.assert_not_called()


def enrolled_cli(fake, refuse=True):
    """Darkbloom 0.9.15's CLI while enrolled, on the fake (BK Main's S1b models it in
    fake_darkbloom itself): `start --model` refused before any drain (StartCommand+Autopilot.swift
    :18-19), `restart` drains and relaunches from the same plist and config (RestartCommand)."""
    import subprocess

    run = fake.run

    def patched(argv, **kwargs):
        argv = [str(a) for a in argv]
        if argv[0] == str(fake.bin) and argv[1:2] == ['restart']:
            with fake.lock:
                fake.commands.append((fake.mac.clock.time(), argv))
            if fake.on_command:
                fake.on_command(argv)
            fake.restart()
            return subprocess.CompletedProcess(argv, 0, stdout='', stderr='')
        if refuse and argv[0] == str(fake.bin) and argv[1:2] == ['start'] and '--model' in argv:
            with fake.lock:
                fake.commands.append((fake.mac.clock.time(), argv))
            raise subprocess.CalledProcessError(
                1, argv, stderr='Autopilot advertises downloaded network models; use '
                '--no-autopilot with --model for a manual selection.')  # fmt: skip
        return run(argv, **kwargs)

    fake.run = patched
    if getattr(fake.mac, 'app', None) is not None and getattr(fake.mac.app, 'runner', None) == run:
        fake.mac.app.runner = patched


class ReplayTests(unittest.TestCase):
    """The fake Darkbloom, a session locked out of paid work while its model has demand (Sep 29
    06:55-08:41), enrolled in Autopilot."""

    def mac(self, phase, settings='manual'):
        mac = user_mac(models=[GPT], refused_sessions=1)
        self.addCleanup(mac.stop)
        demand_for(mac, GPT)
        mac.launch()
        quiet_stall(mac.app)
        if settings == 'demand':
            # On while enrolled is refused (the command-path guard), so the Manager was on first:
            # a Manager that is already on stays on and steps back.
            self.assertIsNone(mac.ui_on())
        enroll(mac, phase)
        enrolled_cli(mac.darkbloom)
        return mac

    def restarts(self, mac):
        return [c for c in mac.darkbloom.commands if c[1][1:2] == ['restart']]

    def model_commands(self, mac):
        return [c for c in mac.darkbloom.commands if c[1][1:2] in (['start'], ['switch'])]

    def test_active_locked_out_gets_test_requests_and_no_command(self):
        mac = self.mac('active')
        mac.run(2 * 3600)
        nudges = mac.events(('stall-probe',))
        self.assertGreaterEqual(len(nudges), 2, mac.app.stall.snapshot(mac.clock.now))
        gaps = [b[0] - a[0] for a, b in zip(nudges, nudges[1:])]
        self.assertTrue(all(g >= gm.AUTOPILOT_NUDGE_GAP_SECONDS for g in gaps), gaps)
        self.assertEqual(self.model_commands(mac), [])
        self.assertEqual(self.restarts(mac), [])
        self.assertEqual(mac.events(('stall-restart',)), [])
        self.assertTrue(any('test request to get work flowing again' in d for d in details(mac, 'guardian')))
        self.assertEqual(mac.errors, [])

    def test_shadow_locked_out_gets_a_test_request_then_one_same_model_restart(self):
        mac = self.mac('shadow')
        done = lambda: bool(self.restarts(mac)) and mac.darkbloom.proc.requests > 0
        self.assertTrue(mac.run(2 * 3600, until=done), mac.app.stall.snapshot(mac.clock.now))
        probe, restart = mac.events(('stall-probe',)), mac.events(('stall-restart',))
        self.assertEqual(len(restart), 1)
        self.assertLess(probe[0][0], restart[0][0])
        self.assertEqual(self.model_commands(mac), [])  # never `start --model`
        self.assertEqual(len(self.restarts(mac)), 1)
        self.assertEqual(self.restarts(mac)[0][1][1:], ['restart'])
        self.assertEqual(mac.raw()['advertised_models'], [GPT])
        mac.run(3600)  # work flows: no second restart
        self.assertEqual(len(self.restarts(mac)), 1)
        self.assertEqual(mac.errors, [])

    def test_shadow_with_the_manager_on_never_switches(self):
        mac = self.mac('shadow', settings='demand')
        mac.run(2 * 3600)
        self.assertEqual(self.model_commands(mac), [])
        self.assertEqual(mac.app.state['mode'], 'demand')
        self.assertLessEqual(len(self.restarts(mac)), 1)
        self.assertEqual(mac.errors, [])

    def test_transitioning_is_waited_out(self):
        mac = self.mac('transitioning')
        mac.run(3600)
        self.assertEqual(mac.events(('stall-probe',)), [])
        self.assertEqual(self.model_commands(mac), [])
        self.assertEqual(self.restarts(mac), [])
        self.assertIn('changing the models', mac.app.detail)

    def test_0_9_16_shape_idle_unload_and_the_manager_send_no_model_command(self):
        # 0.9.16 renamed the snapshot and accepts `start --model` while enrolled (rewriting the
        # enrolled models): any leak would show as a start here.
        for settings in ('manual', 'demand'):
            with self.subTest(settings):
                mac = user_mac(models=[GPT])
                self.addCleanup(mac.stop)
                demand_for(mac, GPT)
                mac.launch()
                quiet_stall(mac.app)
                if settings == 'demand':
                    self.assertIsNone(mac.ui_on())  # on before enrolling (On is refused after)
                enroll(mac, 'shadow', key='autopilot_state')
                enrolled_cli(mac.darkbloom, refuse=False)  # 0.9.16 takes `start --model`
                if settings == 'manual':
                    # Turning the Manager on while enrolled is refused, with nothing sent.
                    self.assertIn('Autopilot', mac.ui_on() or '')
                mac.darkbloom.traffic_seconds = None  # idle: Darkbloom unloads it after an hour
                mac.run(3 * 3600)
                self.assertEqual(self.model_commands(mac), [], settings)
                self.assertEqual(mac.control_view()['keepEarning']['scope'], 'autopilot')
                self.assertEqual(mac.errors, [])

    def test_off_is_unchanged(self):
        mac = user_mac(models=[GPT], refused_sessions=1)
        self.addCleanup(mac.stop)
        demand_for(mac, GPT)
        mac.launch()
        quiet_stall(mac.app)
        restarted = lambda: bool(mac.events(('stall-restart',)))
        self.assertTrue(mac.run(2 * 3600, until=restarted))
        self.assertEqual(len(mac.darkbloom.starts), 1)  # Manual's own restore, --model as before
        self.assertEqual(self.restarts(mac), [])


if __name__ == '__main__':
    unittest.main()


class NoTerminalTests(unittest.TestCase):
    """Andrew, Oct 1 19:25: users aren't asked to type commands. No Guardian or stall-ladder
    sentence a user reads names a `darkbloom` subcommand, Terminal or sudo (docstrings, log
    lines and argv lists aside): an in-app action, or plain words."""

    PATTERN = __import__('re').compile(
        r'\bdarkbloom (start|stop|restart|update|doctor|idle|switch|autoupdate|unenroll|enroll|'
        r'status|autopilot|models|login|logout|beta|fan|schedule)\b|\bTerminal\b|\bsudo '
    )

    @staticmethod
    def strings(path):
        import ast

        tree = ast.parse(open(path, encoding='utf-8').read())
        skip = set()
        for node in ast.walk(tree):
            body = getattr(node, 'body', None)
            if (
                isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                and body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
            ):
                skip.add(id(body[0].value))  # a docstring
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in ('log', 'logging', 'logger')
            ):
                skip.update(id(sub) for sub in ast.walk(node))  # a log line
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
                yield node.lineno, node.value

    def test_python_guardian_and_stall_strings(self):
        import glob

        found = [
            (path, line, text[:120])
            for path in sorted(glob.glob('guardian_*.py') + glob.glob('stall_*.py'))
            if not path.startswith('test_')
            for line, text in self.strings(path)
            if self.PATTERN.search(text)
        ]
        self.assertEqual(found, [])

    def test_the_manager_s_stuck_texts(self):
        import manager

        raws = ({}, {'lifecycle': {'outcome': 'drained', 'remaining': 0}, 'inference_active': False})
        for owner in ('stop', None):
            for raw in raws:
                text = manager.stuck_text(owner, raw)
                self.assertIsNone(self.PATTERN.search(text), text)
                self.assertIn('model controls', text)

    def test_why_screen_strings(self):
        import pathlib
        import re

        for name in ('guardian-why.ts', 'guardian-keep-earning.ts'):
            text = (pathlib.Path(__file__).resolve().parent.parent / 'lib' / name).read_text()
            code = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
            code = '\n'.join(line.split('//')[0] if line.lstrip().startswith('//') else line
                             for line in code.splitlines())  # fmt: skip
            found = [m.group(0) for m in self.PATTERN.finditer(code)]
            self.assertEqual(found, [], name)

    def test_0_9_15_fixes_say_only_bk_main_s_sentence(self):
        import guardian_release_guard as rg

        raw = {'version': '0.9.15'}
        want = 'Darkbloom 0.9.15 can’t take commands from other apps. 0.9.16 fixes this and installs automatically.'
        self.assertEqual(rg.no_command(raw, 'Restart Darkbloom (Stop, then Start in Model controls).'), want)
        self.assertEqual(rg.no_command({'version': '0.9.16'}, 'x'), 'x')
        self.assertIsNone(rg.no_command(raw, None))
        self.assertIn('Restart Darkbloom in Why not earning?', rg.restart_words(True))
