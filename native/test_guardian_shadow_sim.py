"""Guardian G11 (WP3): the fault simulation with G11 as the controller (test only, private).

Why (work/reliability-research-2026-09-29/G11-SHADOW-LOOP-DESIGN.md §9, §10 criterion 5, §11).
test_guardian_sim's Mac, fault schedule, six invariants and W/R/D/X minute counter run
unchanged, but live automatic control steps back:
  - the optimizer's own tick every minute with its repairs left out: the stall ladder, Keep my
    model loaded, the drained restore, the post-switch warm-up, G1's keep-warm, Autopilot and
    stuck-stop actions, and the manager's tick whenever no model is ready (its watchdog,
    recovery, idle reload and stopped/unloaded repairs). Model choice stays with the manager
    (design §1 non-goals): home, switches and their rollback, pair returns, your picks and the
    On control run as live. The optimizer's served_warm verifies a session that served work
    without a request, so its statistics and ready minutes count as the warm-up would have;
  - the takeover path's own reads (G11 reads no launch agent today, design §3): launchctl
    through the fake's runner and the plist, for "enabled but not loaded" and since when;
  - G11 (guardian_shadow on guardian_shadow_plan, verdict from the replays' FakeVerdict) steps
    every simulated minute, and SimActuator carries out its fresh decisions with the manager's
    own primitives under o.command_lock: perform_prewarm (after purge_before_load for a purge),
    command + verify_started, bootstrap_service, and stall_control.self_route with the fake's
    API. Each restart-class action first passes RestartBudget.admit('shadow.<action>', ...). It
    reports them as a takeover build would: the budget's decision rows, the activity log's test
    request, notice and recovery lines, a reload through note_live.
GUARDIAN_SIM_G3=real (WP4): G3's verdict is the real GuardianVerdict on the ledger the fake writes
(test_guardian_ledger: samples, credits, base rewards, coverage), for both controllers (live's stall
ladder reads it too, as the collector attaches it); the default keeps WP3's FakeVerdict for G11 and
no verdict for live.
GUARDIAN_SIM_CONTROLLER=shadow (the default), live, or both: both runs each seed under each
controller and prints them side by side (paid, base only, dark, not recoverable, paid as a
share of the recoverable minutes, restarts and notices a day, violations). The faults are
seeded, but some branch on the state the controller leaves (an extra Autopilot window or memory
hog), so the pairing is approximate: compare paid/rec. The fast timings make restarts nearly free:
GUARDIAN_SIM_REALISTIC=1 is the run that counts (design §9).

The default is one seed for one day (about 8 s). A measurement:
GUARDIAN_SIM_CONTROLLER=both GUARDIAN_SIM_SEEDS=4 GUARDIAN_SIM_DAYS=3 [GUARDIAN_SIM_REALISTIC=1].
The four safety invariants (restarts an hour and a day, none in a window, no model command
under Autopilot) hold whichever controllers ran; under G11 a command in a window that the
manager's model choice sent (not G11's actuator) is printed instead (on_command). The two
outcome ones (a recovery counts only when paid work resumes, no recoverable dark run over 20
min) hold for live and are measured for G11. G11 must also step every tick, never raise, and
keep its plan's invariants on every decision. Your own On counts as yours under G11 (as_user,
and the model controls' start that follows it on their worker thread). What the budget refused
G11 (its own gates, a safety net under the plan's) is printed with the summary.
"""

import collections
import copy
import os
import sys
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import guardian_shadow as gs
import guardian_shadow_plan as gsp
import manager
import stall_control
import test_guardian_sim as sim
from model_combinations import selection_key
from model_readiness import session_key
from optimizer import ExternalChange
from prewarm import WarmupDeferred, WarmupError
from provider_reporting import state_fresh
from test_guardian_ledger import attach_g3
from test_guardian_shadow_replay import FakeVerdict

MINUTE, HOUR, DAY = 60, 3600, 86400
CONTROLLER = os.environ.get('GUARDIAN_SIM_CONTROLLER', 'shadow')
CONTROLLERS = {'shadow': ('shadow',), 'live': ('live',), 'both': ('live', 'shadow')}.get(
    CONTROLLER, ('shadow',)
)
SEEDS = range(1, int(os.environ.get('GUARDIAN_SIM_SEEDS', '1')) + 1)
DAYS = float(os.environ.get('GUARDIAN_SIM_DAYS', '1'))
REAL_G3 = os.environ.get('GUARDIAN_SIM_G3') == 'real'
# Restarts that go back to a Mac that is down (the budget's pass once an hour); a stall's never.
# The invariants a command of the manager's model choice can break (ShadowSimulation.on_command).
CHOICE_CHECKS = ('restart-in-window', 'autopilot-command')
DOWN_CAUSES = ('closed', 'owed_start', 'agent_unloaded', 'model_not_loaded', 'memory', 'runtime',
               'trust', 'coordinator_offline', 'unexplained_stop')  # fmt: skip


class SimActuator:
    """Carries out G11's fresh decisions on the fake Mac (module docstring). Repeats, waits and
    the log-only start are never sent. `done`: (at, action, target, outcome)."""

    def __init__(self, run):
        self.run, self.mac = run, run.mac
        self.done = []

    @property
    def o(self):
        return self.mac.app

    def identity(self):
        with self.o.lock:
            live = self.o.live or {}
            return live.get('account') or '', live.get('device') or ''

    def event(self, kind, model, text, at=None):
        account, device = self.identity()
        if account:
            at = time.time() if at is None else at
            self.o.store.event(account, device, at, kind, model, text)

    def execute(self, decision, now):
        action = decision.get('action')
        if action == 'wait' and decision.get('cause') == 'owed_start':
            if (decision.get('reasons') or [''])[0].startswith('budget.'):
                self.o.manager.owe(now, 'the restart budget')  # the start stays owed (A2)
        if action not in gsp.ACTING or decision.get('repeat') or decision.get('logOnly'):
            return
        target = selection_key(decision.get('target'))
        self.run.actuating = True
        try:
            if action in ('reload', 'purge_reload'):
                outcome = self.reload(decision, target, now, purge=action == 'purge_reload')
            elif action in ('restart', 'start'):
                outcome = self.start(decision, target, now, action)
            elif action == 'bootstrap':
                outcome = self.bootstrap(decision, now)
            elif action == 'probe':
                outcome = self.probe(decision, now)
            else:
                outcome = self.notify(decision, now)
        except Exception as error:  # a primitive that failed: logged, never a crashed sim
            outcome = 'error:%s' % type(error).__name__
        finally:
            self.run.actuating = False
        self.done.append((now, action, target, str(outcome)))

    def reload(self, decision, target, now, purge):
        o = self.o
        with o.command_lock:
            selection, options, _ = o.read_options()
            raw = o.read_state()
            if purge:
                o.purge_before_load(target)
            try:
                ok = bool(o.perform_prewarm(target, raw, options, time.time() + 240, 'restore'))
            except (WarmupDeferred, ExternalChange):
                return 'deferred'  # nothing sent
            except WarmupError:
                ok = False
        self.run.loop.note_live(
            [
                {
                    'at': now,
                    'action': 'reload',
                    'target': decision.get('target'),
                    'who': 'shadow.' + decision['action'],
                    'kind': 'recovery',
                    'cause': decision.get('cause'),
                }
            ]
        )
        if ok:
            self.event('manager', target, 'Loaded %s again (G11).' % target)
        return 'loaded' if ok else 'failed'

    def start(self, decision, target, now, action):
        o, budget = self.o, self.o.guardian_budget
        if not target:
            return 'no-target'
        with o.command_lock:
            selection, options, environment = o.read_options()
            raw = o.read_state()
            disabled = o.service_disabled()
            verdict = budget.admit(
                'shadow.' + action,
                'recovery',
                'G11: %s for %s.' % (action, decision.get('cause')),
                target=target,
                raw=raw,
                action=action,
                down=decision.get('cause') in DOWN_CAUSES,
                service_disabled=disabled,
            )
            if not verdict.get('allowed'):
                self.run.refused[verdict.get('code')] += 1
                return 'refused:%s' % verdict.get('code')
            if action == 'restart':
                o.manager.commanded(target, now)
            o.command(target, options, environment)
            ok = o.verify_started(
                target,
                raw.get('started_at'),
                360,
                o.started_launch(options, environment),
                manager.MEMORY_WAIT_SECONDS,
                move='restore',
            )
        if ok:
            cause = decision.get('cause')
            self.event('recovered', target, 'G11 started %s (%s).' % (target, cause))
        return 'started' if ok else 'not-ready'

    def bootstrap(self, decision, now):
        o, budget = self.o, self.o.guardian_budget
        with o.command_lock:
            verdict = budget.admit(
                'shadow.bootstrap',
                'recovery',
                'G11: the launch agent is enabled but not loaded.',
                action='bootstrap',
                down=True,
                service_disabled=False,
            )
            if not verdict.get('allowed'):
                self.run.refused[verdict.get('code')] += 1
                return 'refused:%s' % verdict.get('code')
            o.manager.bootstrap_at = now
            loaded = o.bootstrap_service()
        if loaded:
            self.event('recovered', None, 'G11 loaded Darkbloom’s launch agent again.')
        return 'loaded' if loaded else 'failed'

    def probe(self, decision, now):
        db = self.mac.darkbloom
        model = (decision.get('target') or [None])[0]
        key = db.owner_api_key  # the fake's stand-in for the Keychain
        if not model or not key:
            return 'no-key'
        self.event('stall-probe', model, 'G11: a test request through Darkbloom.', now)
        outcome = stall_control.self_route(model, key, opener=db.api_opener())
        self.event('stall-nudge', model, stall_control.describe(outcome))
        return outcome.get('code')

    def notify(self, decision, now):
        text = 'G11: %s needs you (%s).' % (decision.get('cause'), decision['reasons'][0])
        self.event('manager-notice', None, text, now)
        return 'told'


class DarkMinutes:
    """Counts each dark (D) minute by the episode it followed (the run's tag at its start), for
    the paired summary: where one controller's extra dark time comes from."""

    def check(self):
        super().check()
        if not hasattr(self, 'dark_by'):
            self.dark_by = collections.Counter()
        if self.dark is not None:
            self.dark_by[self.dark[1].split('+')[0]] += 1


class ShadowSimulation(DarkMinutes, sim.Simulation):
    """test_guardian_sim.Simulation with G11 as the controller (module docstring). The set-up
    (the manager On, holding gemma) runs as the user would; then live control steps back."""

    controller = 'shadow'

    def __init__(self, seed, days):
        self.actuating, self.choice = False, []
        super().__init__(seed, days)
        mac, o = self.mac, self.mac.app
        o.manual_selection.permission_status()  # the model controls, opened once (as the replays)
        if REAL_G3:  # WP4: the real G3 on the fake's ledger; G11 reads its latest()
            self.verdict, source = None, None
            attach_g3(mac)
        else:
            self.verdict = source = FakeVerdict(mac)
        collector = SimpleNamespace(optimizer=o, history=mac.history, home=mac.home)
        self.loop = gs.attach(collector, verdict_source=source, clock=mac.clock.time)
        if self.loop is None:
            raise RuntimeError('G11 is not in this build')
        self.loop.nudge = 'self-route'  # the owner's key worked before (Sep 29 08:41)
        self.actuator = SimActuator(self)
        self.g11 = {'steps': 0, 'errors': [], 'broken': [], 'slow': 0}
        self.ticks = 0
        self.refused = collections.Counter()
        acting = lambda *args, **kwargs: True
        o.guardian.keep = o.guardian.pilot = acting  # G1 decides its scope, never acts
        o.manager.stuck = acting  # G11 tells a stuck stop itself
        idle = lambda *args, **kwargs: False
        o.restore_drained = o.stall.tick = o.tick_prewarm = idle
        if getattr(o, 'keep_loaded', None) is not None:
            o.keep_loaded.tick = idle
        choice = o.manager.tick

        def manager_tick(now, settings, live, raw, *args):
            # A ready model: the manager's model choice (settle, pair return). None ready: it
            # owns the tick as live does, and its repairs are G11's.
            ready, failed = manager.loaded(raw, now)
            return choice(now, settings, live, raw, *args) if ready and not failed else True

        o.manager.tick = manager_tick
        mac.tick = self.tick

    def tick(self):
        mac, o = self.mac, self.mac.app
        now = mac.clock.now
        self.ticks += 1
        with o.lock:
            raw = copy.deepcopy(o.raw) or {}
            verified = (o.warmup or {}).get('status') == 'ready' and (o.warmup or {}).get(
                'session'
            ) == session_key(raw)
        try:
            # The session's serving output proves its decode path (Optimizer.served_warm, the
            # check tick_prewarm makes before any request, once a session): statistics and
            # ready minutes count.
            if raw and not verified:
                o.served_warm(raw, now)
            self.own_reads(now, raw)
        except Exception as error:
            mac.errors.append((now, 'observe-tick', repr(error)))
        try:
            o.tick(now)  # its repairs left out (__init__)
        except Exception as error:
            mac.errors.append((now, 'tick', repr(error)))
        mac.join()
        try:
            # Your own On/Off requests: their start is your command, whoever runs it (a
            # takeover build would still run the On control; live's run counts it as its own).
            self.as_user(lambda: o.automatic_control.tick(mac.clock.now))
        except Exception as error:
            mac.errors.append((now, 'control', repr(error)))
        mac.join()
        if self.verdict is not None:
            self.verdict.sample(mac.clock.now)
        self.step(mac.clock.now)
        mac.join()
        mac.note()

    def on_command(self, argv):
        """The base's check, with two changes. The model controls' own start (your On or
        Start: pending 'provider', run on their worker thread after your click) is yours. And a
        command in a window, or under Autopilot, that G11's actuator didn't send is the
        manager's model choice (a home switch, a pair return), which stays live code: it is
        moved to `choice` and printed, so the invariant tests judge G11's own commands. Every
        restart still counts toward the hour and the day."""
        pending = (self.mac.app.state.get('pending') or {}) if self.mac.app else {}
        if pending.get('kind') == 'provider':
            return self.as_user(lambda: super(ShadowSimulation, self).on_command(argv))
        if not hasattr(self, 'violations'):  # the set-up, before the checks begin
            return super().on_command(argv)
        seen = {name: len(self.violations[name]) for name in CHOICE_CHECKS}
        super().on_command(argv)
        if self.actuating:
            return
        for name in CHOICE_CHECKS:
            moved = self.violations[name][seen[name]:]
            del self.violations[name][seen[name]:]
            self.choice += [(name, pending.get('kind')) + tuple(v) for v in moved]

    def own_reads(self, now, raw):
        """The launch agent as a takeover build reads it (G11 reads none today): enabled but not
        loaded, and since when (ManagerControl.unloaded's check, without its bootstrap)."""
        o, mc = self.mac.app, self.mac.app.manager
        if state_fresh(raw, now):
            mc.unloaded_since = None
            mc.running_again()  # a start G11 owed is settled
            return
        if o.plist_path.exists() and o.service_disabled() is False and o.service_loaded() is False:
            if getattr(mc, 'unloaded_since', None) is None:
                mc.unloaded_since = now
        else:
            mc.unloaded_since = None

    def step(self, now):
        CHECKED.run = self
        try:
            started = time.thread_time()  # slow is CPU time, as the loop judges it
            result = self.loop.step(now)
            self.loop.maybe_flush(now)
            self.g11['slow'] += 1000 * (time.thread_time() - started) > gs.SLOW_STEP_MS
        except Exception as error:
            self.g11['errors'].append((now, repr(error)))
            return
        finally:
            CHECKED.run = None
        if result is not None:
            self.g11['steps'] += 1
            self.actuator.execute(result['decision'], now)

    def finish(self):
        self.loop.flush(self.mac.clock.now, final=True)
        unsent = ('refused', 'deferred', 'no-', 'error')
        self.actions = collections.Counter(
            action for _, action, _, outcome in self.actuator.done if not outcome.startswith(unsent)
        )
        super().finish()


class LiveSimulation(DarkMinutes, sim.Simulation):
    """test_guardian_sim.Simulation, with the real G3 attached after the set-up when
    GUARDIAN_SIM_G3=real (as the collector attaches it: live's stall ladder reads it)."""

    def __init__(self, seed, days):
        super().__init__(seed, days)
        if REAL_G3:
            attach_g3(self.mac)


class Checked:
    """gsp.step with the plan's invariants checked on every decision of the running sim."""

    run = None

    def __init__(self, real):
        self.real = real

    def __call__(self, inputs, mem=None):
        decision, mem, args = self.real(inputs, mem)
        if self.run is not None:
            bad = gsp.check_invariants(args, decision)
            if bad:
                self.run.g11['broken'].append((inputs.get('now'), bad, decision['action']))
        return decision, mem, args


CHECKED = Checked(gsp.step)


class ShadowControllerSimulation(unittest.TestCase):
    """One run of every seed under each controller asked for, shared by the tests below."""

    runs = None
    wall = 0.0

    @classmethod
    def setUpClass(cls):
        if ShadowControllerSimulation.runs is not None:
            return
        runs = {name: [] for name in CONTROLLERS}
        started = time.perf_counter()
        with mock.patch.dict(os.environ, {gs.ENV: ''}), mock.patch.object(gsp, 'step', CHECKED):
            for seed in SEEDS:
                for name in CONTROLLERS:
                    kind = ShadowSimulation if name == 'shadow' else LiveSimulation
                    runs[name].append(kind(seed, DAYS).run())
        ShadowControllerSimulation.runs = runs
        ShadowControllerSimulation.wall = time.perf_counter() - started
        paired(runs, ShadowControllerSimulation.wall)

    def all_runs(self):
        return [run for found in self.runs.values() for run in found]

    def check(self, name, outcome=False):
        """The safety invariants hold for every run; the outcome ones (paid work after a
        recovery, no long dark run) for live's, while G11's are measured and printed with the
        summary (the design's takeover criterion 5 compares them)."""
        runs = self.runs.get('live', []) if outcome else self.all_runs()
        found = [
            '%s seed %d day %.2f after %s: %s'
            % (controller(run), run.seed, (at - run.start_at) / DAY, label, detail)
            for run in runs
            for at, label, detail in run.violations[name]
        ]
        self.assertEqual(found, [], '%s: %s\n%s' % (sim.GUARDIAN, name, '\n'.join(found[:5])))

    def test_the_app_loops_never_raised(self):
        self.assertEqual([run.errors for run in self.all_runs()], [[] for _ in self.all_runs()])

    def test_g11_as_the_controller_never_raised_and_kept_its_invariants(self):
        for run in self.runs.get('shadow', []):
            self.assertEqual(run.g11['errors'], [], 'seed %d' % run.seed)
            self.assertEqual(run.g11['broken'], [], 'seed %d' % run.seed)
            self.assertEqual(run.g11['steps'], run.ticks, 'seed %d: a step every tick' % run.seed)

    def test_at_most_3_restarts_an_hour(self):
        self.check('restarts-per-hour')

    def test_at_most_6_restarts_a_day(self):
        self.check('restarts-per-day')

    def test_no_restart_during_an_outage_drain_verification_update_or_pause(self):
        self.check('restart-in-window')

    def test_no_model_command_under_autopilot(self):
        self.check('autopilot-command')

    def test_a_recovery_counts_only_when_paid_work_resumes(self):
        self.check('unpaid-recovery', outcome=True)

    def test_no_recoverable_dark_run_over_20_minutes(self):
        self.check('dark-run', outcome=True)


def controller(run):
    return getattr(run, 'controller', 'live')


def numbers(runs):
    """(paid, base only, dark, not recoverable) shares, paid as a share of the recoverable
    minutes (the fault schedule branches on state, so the not-recoverable time differs between
    controllers), restarts and notices a day, and the violations, over `runs`."""
    minutes = collections.Counter()
    for run in runs:
        minutes.update(run.minutes)
    total = sum(minutes.values()) or 1
    days = sum(run.days for run in runs) or 1e-9
    restarts = sum(len(run.restarts) for run in runs)
    notices = sum(run.pushes for run in runs)
    violations = sum(len(v) for run in runs for v in run.violations.values())
    shares = tuple(100.0 * minutes[k] / total for k in 'WRDX')
    recoverable = sum(minutes[k] for k in 'WRD') or 1
    paid = 100.0 * minutes['W'] / recoverable
    return shares + (paid, restarts / days, notices / days, violations)


def paired(runs, wall):
    names = list(runs)
    span = next((found[0].days for found in runs.values() if found), 0)
    out = [
        '',
        'Guardian simulation, G11 as the controller: %d seed(s) x %g day(s), %s timings, G3 %s, '
        '%.0f s'
        % (len(SEEDS), span, 'realistic' if sim.REALISTIC else 'fast',
           'real (ledger)' if REAL_G3 else 'stand-in', wall),
        '  seed  controller   paid%   base%   dark%  notrec%  paid/rec%  restarts/d  notices/d'
        '  violations',
    ]
    row = '  %4s  %-10s %6.1f  %6.1f  %6.1f  %7.1f  %9.1f  %10.1f  %9.1f  %10d'
    for i, seed in enumerate(SEEDS):
        for name in names:
            out.append(row % ((seed, name) + numbers([runs[name][i]])))
    for name in names:
        out.append(row % (('all', name) + numbers(runs[name])))
    for name in names:
        found = collections.Counter()
        for run in runs[name]:
            for key, items in run.violations.items():
                for _, label, _ in items:
                    found['%s after %s' % (key, label)] += 1
        out.append('  %s violations: %s' % (name, dict(found.most_common()) or 'none'))
    for name in names:
        found = collections.Counter()
        for run in runs[name]:
            found.update(getattr(run, 'dark_by', {}))
        out.append('  %s dark minutes by episode: %s' % (name, dict(found.most_common()) or 'none'))
    for run in runs.get('shadow', []):
        out.append(
            '  shadow seed %d: G11 %d steps, sent %s, budget refused %s'
            % (run.seed, run.g11['steps'], dict(run.actions), dict(run.refused) or 'nothing')
        )
        for name, kind, at, label, detail in run.choice:
            out.append(
                '    the manager\'s model choice (pending %s), not G11: %s day %.2f after %s: %s'
                % (kind, name, (at - run.start_at) / DAY, label, detail)
            )
    print('\n'.join(out), file=sys.stderr)


if __name__ == '__main__':
    unittest.main()
