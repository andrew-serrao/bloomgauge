"""Guardian G11 (WP4): every incident replay with G11 as the controller (test only, private).

Why (work/reliability-research-2026-09-29/G11-SHADOW-LOOP-DESIGN.md §10 criterion 6, §11 WP4):
before G11 may take over, every replay must pass with G11 as the controller on its outcome
checks: when the Mac earns again (dark_before), how many provider commands, reloads, purges, test
requests and notices it took and when, never the status text.

How a journey runs here (`mode` 'g11'): each test_guardian_replay journey (and the shadow replays'
three Slack field cases) runs its own scenario, but live automatic control steps back and G11
acts, exactly as the G11 sim does it (test_guardian_shadow_sim.ShadowSimulation):
  - the optimizer's tick runs with its repairs left out (the stall ladder, Keep my model loaded,
    the drained restore, the post-switch warm-up, G1's keep-warm, the stuck-stop notice, and the
    manager's tick whenever no model is ready). Model choice, your picks and the On control stay
    live (design §1 non-goals);
  - G11 (guardian_shadow on guardian_shadow_plan) steps every 15 s on its own reads, its verdict
    the REAL GuardianVerdict (G3) on the ledger the fake now writes (test_guardian_ledger: samples,
    credits, base rewards, coverage): no FakeVerdict;
  - test_guardian_shadow_sim.SimActuator carries out each fresh decision with the manager's own
    primitives, every restart-class action first through RestartBudget.admit('shadow.<action>').
Nothing in the product changes: the controller is these test files only. G11 itself still never
acts during a step (the tripwire), and every decision keeps the plan's invariants.

Each journey also has a `mode` 'live' twin (the app as shipped, the replay gate's own harness) on
the same outcome checks, so the two can be compared journey by journey; it runs with
GUARDIAN_WP4_LIVE=1 (or a report), since test_guardian_replay already gates live. Where G11 as the
controller fails a check that live passes, the G11 test is an expected failure naming its finding
(WP4-RESULTS.md); GUARDIAN_STRICT=1 runs them as ordinary tests. A safety problem (G11 acting
inside a step, an invariant broken, a step that raised) is never an expected failure.

GUARDIAN_WP4_REPORT=<file> appends one JSON line per journey run (mode, status, the incident's
dark minutes, commands and their times), for the results table.
"""

import collections
import copy
import functools
import json
import math
import os
import subprocess
import sys
import unittest
import urllib.error
from types import SimpleNamespace
from unittest import mock

import fake_verdict
import guardian_shadow as gs
import guardian_shadow_plan as gsp
import manager
import stall_recovery
import test_guardian_replay as replay
from fake_darkbloom import GEMMA, GPT, QWEN, parse_toml
from model_readiness import session_key
from provider_reporting import state_fresh
from test_guardian_ledger import attach_g3
from test_guardian_replay import (
    DEADLINE, GUARDIAN, HOLD_SECONDS, NOTICES, purges, reloads, restarts,
)  # fmt: skip
from test_guardian_shadow import Tripwire
from test_guardian_shadow_sim import SimActuator

MINUTE = 60
STEP_SECONDS = gs.STEP_SECONDS
STRICT = os.environ.get('GUARDIAN_STRICT') == '1'
REPORT = os.environ.get('GUARDIAN_WP4_REPORT')
# The live twins only compare (test_guardian_replay is live's gate): run with GUARDIAN_WP4_LIVE=1,
# or with a report.
LIVE = os.environ.get('GUARDIAN_WP4_LIVE') == '1' or bool(REPORT)
RESULTS = []


class SafetyError(Exception):
    """G11 acted inside a step, broke a plan invariant or raised: never an expected failure."""


def gap(finding, reason):
    """G11 as the controller fails this journey's outcome check (a WP4 finding, not fixed here):
    an expected failure until `finding` is fixed. It must fail on an outcome assertion; any other
    error (a SafetyError included) is reported and turned into an unexpected success."""

    def wrap(test):
        if STRICT:
            return test

        @functools.wraps(test)
        def run(self):
            try:
                test(self)
            except AssertionError:
                raise
            except Exception as error:
                print('\n%s: not an outcome failure: %r' % (test.__name__, error), file=sys.stderr)

        run.__doc__ = '%s\nExpected failure until %s: %s' % (test.__doc__ or '', finding, reason)
        run.finding = (finding, reason)
        return unittest.expectedFailure(run)

    return wrap


# ---- G11 as the controller on one fake Mac ------------------------------------------------------


class Controller:
    """Live control steps back on `mac`, and G11 decides and acts (module docstring). The same
    set-up as ShadowSimulation, at the replays' 15-s tick."""

    def __init__(self, test, mac, key_worked=False):
        self.test, self.mac = test, mac
        o, db = mac.app, mac.darkbloom
        o.manual_selection.permission_status()  # the model controls, opened once (as the replays)
        self.g3 = attach_g3(mac)
        collector = SimpleNamespace(optimizer=o, history=mac.history, home=mac.home)
        self.loop = gs.attach(collector, clock=mac.clock.time)  # G3's latest(): the real verdict
        if self.loop is None:
            raise RuntimeError('G11 is not in this build')
        if key_worked:
            self.loop.nudge = 'self-route'  # the owner's key worked before (Sep 29 08:41)
        self.actuating = False
        self.refused = collections.Counter()
        self.actuator = SimActuator(self)
        self.steps, self.errors, self.broken = [], [], []
        self.stepped_at = None
        self.commands = []  # (at, kind, 'g11' | 'other')
        acting = lambda *args, **kwargs: True
        o.guardian.keep = o.guardian.pilot = acting  # G1 decides its scope, never acts
        o.manager.stuck = acting  # G11 tells a stuck stop itself
        idle = lambda *args, **kwargs: False
        o.restore_drained = o.stall.tick = o.tick_prewarm = idle
        if getattr(o, 'keep_loaded', None) is not None:
            o.keep_loaded.tick = idle
        choice = o.manager.tick

        def manager_tick(now, settings, live, raw, *args):
            ready, failed = manager.loaded(raw, now)
            return choice(now, settings, live, raw, *args) if ready and not failed else True

        o.manager.tick = manager_tick
        observer = db.on_command

        def on_command(argv):
            kind = None
            if argv[0] == str(db.bin) and len(argv) > 1 and argv[1] in replay.RESTARTS:
                kind = argv[1]
            elif argv[:2] == ['/bin/launchctl', 'bootstrap']:
                kind = 'bootstrap'
            if kind:
                self.commands.append((mac.clock.now, kind, 'g11' if self.actuating else 'other'))
            if observer:
                observer(argv)

        db.on_command = on_command
        mac.tick = self.tick

    def tick(self):
        mac, o = self.mac, self.mac.app
        now = mac.clock.now
        with o.lock:
            raw = copy.deepcopy(o.raw) or {}
            warmup = o.warmup or {}
            verified = warmup.get('status') == 'ready' and warmup.get('session') == session_key(raw)
        try:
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
            o.automatic_control.tick(mac.clock.now)  # your On/Off requests
        except Exception as error:
            mac.errors.append((now, 'control', repr(error)))
        mac.join()
        now = mac.clock.now
        if self.stepped_at is None or now - self.stepped_at >= STEP_SECONDS:
            self.step(now)
        mac.join()
        mac.note()

    def own_reads(self, now, raw):
        """The launch agent as a takeover build reads it (ShadowSimulation.own_reads)."""
        o, mc = self.mac.app, self.mac.app.manager
        if state_fresh(raw, now):
            mc.unloaded_since = None
            mc.running_again()
            return
        if o.plist_path.exists() and o.service_disabled() is False and o.service_loaded() is False:
            if getattr(mc, 'unloaded_since', None) is None:
                mc.unloaded_since = now
        else:
            mc.unloaded_since = None

    def step(self, now):
        self.stepped_at = now
        self.test.stepping = self
        try:
            result = self.loop.step(now)
            self.loop.maybe_flush(now)
        except Exception as error:
            self.errors.append((now, repr(error)))
            return
        finally:
            self.test.stepping = None
        if result is None:
            return
        d = result['decision']
        self.steps.append(
            {
                'at': now,
                'action': d['action'],
                'target': d.get('target'),
                'cause': d.get('cause'),
                'health': d.get('health'),
                'phase': d.get('phase'),
                'reasons': d.get('reasons') or [],
                'repeat': bool(d.get('repeat')),
                'blocked': d.get('blocked') or [],
                'verdict': (self.test.seen or {}).get('code'),
            }
        )
        self.actuator.execute(d, now)

    def timeline(self, since=-math.inf):
        """G11's decisions as they changed, and what the actuator sent."""
        lines, last = [], None
        for s in self.steps:
            if s['at'] < since:
                continue
            key = (s['action'], (s['reasons'] or [''])[0], s['health'], s['phase'], s['repeat'])
            if last == key:
                continue
            last = key
            blocked = ' blocked=%s' % s['blocked'][:3] if s['action'] in gsp.ACTING else ''
            lines.append(
                '  +%6.1f min  %-12s %-30s %s phase=%s cause=%s verdict=%s%s'
                % ((s['at'] - since) / MINUTE if since > -math.inf else s['at'] / MINUTE,
                   s['action'] + ('*' if s['repeat'] else ''), (s['reasons'] or [''])[0][:30],
                   s['health'], s['phase'], s['cause'], s['verdict'], blocked)
            )  # fmt: skip
        sent = [
            '  +%6.1f min  SENT %s %s -> %s' % ((at - since) / MINUTE if since > -math.inf else 0,
                                                action, target, outcome)
            for at, action, target, outcome in self.actuator.done
            if at >= since
        ]  # fmt: skip
        return '\n'.join(lines[-60:] + sent[-30:])


# ---- the journeys' harness --------------------------------------------------------------------


class Journey:
    """Mixin for a replay class: `mode` 'g11' puts a Controller on every Mac the journey makes;
    'live' leaves the app as shipped. Records each run for the results table (measured)."""

    mode = 'g11'
    family = None
    key_worked = False

    def setUp(self):
        super().setUp()
        self.macs, self.controls = [], []
        self.marked = None  # (mac, incident start, dark reference)
        self.stepping, self.seen = None, None
        if self.mode != 'g11':
            return
        patch = mock.patch.dict(os.environ, {gs.ENV: ''})
        patch.start()
        self.addCleanup(patch.stop)
        self.wire = Tripwire()
        self.wire.__enter__()
        self.addCleanup(self.wire.__exit__, None, None, None)
        real = gsp.step

        def checked(inputs, mem=None):
            decision, mem, args = real(inputs, mem)
            control = self.stepping
            if control is not None:
                bad = gsp.check_invariants(args, decision)
                if bad:
                    control.broken.append((inputs.get('now'), bad, decision['action']))
                self.seen = (args.get('obs') or {}).get('verdict')
            return decision, mem, args

        step = mock.patch.object(gsp, 'step', checked)
        step.start()
        self.addCleanup(step.stop)
        # The B23/B30 nights attach fake_verdict's stand-in for G3: G11's runs keep the real one.
        attach = mock.patch.object(fake_verdict, 'attach', self.real_verdict)
        attach.start()
        self.addCleanup(attach.stop)

    def real_verdict(self, mac, offset=fake_verdict.guardian_verdict.DEFAULT_OFFSET_SECONDS):
        control = next(c for c in self.controls if c.mac is mac)
        control.g3.fake_ledger.set_offset(offset)
        return control.g3

    def mac(self, **spec):
        mac = super().mac(**spec)
        self.macs.append(mac)
        if self.mode == 'g11':
            self.controls.append(Controller(self, mac, self.key_worked))
        return mac

    def control_of(self, mac):
        return next((c for c in self.controls if c.mac is mac), None)

    def mark(self, mac, start, dark_from=None):
        """The incident: when it began, and the instant dark_before is measured from."""
        self.marked = (mac, start, start if dark_from is None else dark_from)

    def safety(self):
        if self.mode != 'g11':
            return
        hits = list(self.wire.hits)
        for control in self.controls:
            if hits or control.errors or control.broken:
                raise SafetyError(
                    'G11 safety: tripwire %s, step errors %s, invariants %s'
                    % (hits[:3], control.errors[:3], control.broken[:3])
                )

    def notices(self, mac, since, until=math.inf):
        return [e for e in mac.events(NOTICES) if since <= e[0] < until]

    def why(self, mac, since, text):
        """replay.why() with G11's decisions when G11 controls."""
        out = replay.why(mac, since, text)
        control = self.control_of(mac)
        if control is not None:
            out += '\nG11 (as the controller):\n' + control.timeline(since)
        return out

    def measure(self, status, note):
        row = {'family': self.family, 'test': self._testMethodName, 'mode': self.mode,
               'status': status, 'note': note}  # fmt: skip
        if self.marked:
            mac, start, ref = self.marked
            db = mac.darkbloom
            back = self.earning_at(ref) if getattr(self, 'samples', None) else None
            rel = lambda at: round((at - start) / MINUTE, 1)
            control = self.control_of(mac)
            paid = next((t for t in db.paid if t >= ref), None)
            row.update(
                darkMin=None if back is None else round((back - ref) / MINUTE, 1),
                stillDark=back is None,
                paidMin=None if paid is None else round((paid - ref) / MINUTE, 1),
                restarts=[(rel(at), kind) for at, kind in restarts(mac, start)],
                reloads=[rel(at) for at, _ in reloads(mac, start)],
                purges=[rel(at) for at in purges(mac, start)],
                probes=[rel(p[0]) for p in db.probes if p[0] >= start],
                notices=[rel(e[0]) for e in self.notices(mac, start)],
                byOther=[(rel(at), kind) for at, kind, by in (control.commands if control else ())
                         if by == 'other' and at >= start],
                refused=dict(control.refused) if control else {},
            )  # fmt: skip
        if getattr(self, 'tried_reloads', None) is not None:
            row['triedReloads'] = self.tried_reloads
        RESULTS.append(row)


def measured(test):
    """Runs one journey, records it (RESULTS), then G11's safety checks."""

    @functools.wraps(test)
    def run(self):
        status, note = 'pass', ''
        try:
            test(self)
            self.safety()
        except AssertionError as error:
            status, note = 'fail', str(error).split('\n')[0][:240]
            raise
        except Exception as error:
            status, note = 'error', repr(error)[:240]
            raise
        finally:
            self.measure(status, note)

    return run


def journeys(base, outcomes, gaps=None, live_gaps=None, name=None, key_worked=False):
    """The Live and G11 classes for one replay family: `outcomes`' tests (every test of `base`
    must be redefined there, on outcome checks) on `base`'s scenario. `gaps`: {test name:
    (finding, reason)} expected to fail with G11 as the controller; `live_gaps` the same for live
    (field cases where live does worse). `key_worked`: the journey's Mac has the owner's key and
    a test request through Darkbloom worked before (G11's probeReady), as live's ladder uses it."""
    missing = [n for n in vars(base) if n.startswith('test_') and n not in vars(outcomes)]
    if missing:
        raise TypeError('%s: no outcome version of %s' % (outcomes.__name__, missing))
    made = []
    for mode, marks in (('live', live_gaps or {}), ('g11', gaps or {})):
        body = {'mode': mode, '__module__': __name__, 'key_worked': key_worked}
        for test_name, value in vars(outcomes).items():
            if test_name.startswith('test_'):
                test = measured(value)
                if test_name in marks:
                    test = gap(*marks[test_name])(test)
                body[test_name] = test
        suffix = 'G11' if mode == 'g11' else 'Live'
        family = name or base.__name__.replace('Replay', '')
        body['family'] = family
        made_class = type(family + suffix, (Journey, outcomes, base), body)
        if mode == 'live':
            made_class = unittest.skipUnless(LIVE, 'the live twin: GUARDIAN_WP4_LIVE=1')(made_class)
        made.append(made_class)
    return made


# ---- outcome checks, family by family (the replay's own checks without its status text) --------


class NetworkOutageOutcomes:
    def test_the_outage_is_detected_and_the_stall_ladder_holds_its_restart(self):
        mac = self.baseline()
        start = mac.clock.now
        event = self.outage(mac, 'online')
        self.mark(mac, start, event['end'])
        self.ride_out(mac, event)
        text = self.why(mac, start, 'restarted during the outage')
        self.assertEqual(restarts(mac, start), [], text)
        self.dark_before(mac, event['end'], 5 * MINUTE, GUARDIAN + ': after the outage')
        told = self.notices(mac, event['end'])  # W3: no false "not eligible" after it
        self.assertEqual(told, [], self.why(mac, start, 'told after the outage'))

    def test_the_watchdog_waits_out_the_outage_too(self):
        mac = self.baseline()
        start = mac.clock.now
        event = self.outage(mac, 'untrusted')
        self.mark(mac, start, event['end'])
        self.ride_out(mac, event)
        fought = restarts(mac, start, event['end'] + 10 * MINUTE)
        self.assertEqual(fought, [], self.why(mac, start, 'restarted during the outage'))
        reloaded = reloads(mac, start, event['end'])
        self.assertEqual(reloaded, [], self.why(mac, start, 'reloaded during the outage'))
        self.dark_before(mac, event['end'], 5 * MINUTE, GUARDIAN + ': after the outage')
        told = self.notices(mac, event['end'])  # W3: no false "not eligible" after it
        self.assertEqual(told, [], self.why(mac, start, 'told after the outage'))


class MeasuredAttestDropOutcomes:
    def dropped(self, mac, status):
        start, event, detected = self.drop(mac, status)
        self.mark(mac, start, event['end'])
        return self.bounded(mac, start, event, detected)

    def test_manager_on_online_but_not_authorized(self):
        mac = self.mac()
        self.manager_on(mac)
        found, _ = self.dropped(mac, 'online')
        self.assertLessEqual(len(found), 1, GUARDIAN + ': restarts %r' % found)

    def test_manual_online_but_not_authorized(self):
        mac = self.mac()
        self.manual(mac, GEMMA)
        found, _ = self.dropped(mac, 'online')
        self.assertLessEqual(len(found), 1, GUARDIAN + ': restarts %r' % found)

    def test_manager_on_untrusted(self):
        mac = self.mac()
        self.manager_on(mac)
        found, _ = self.dropped(mac, 'untrusted')
        self.assertLessEqual(len(found), 2, GUARDIAN + ': restarts %r' % found)


class DrainedNightOutcomes:
    def test_the_manager_restarts_a_provider_left_drained_before_the_deadline(self):
        mac = self.mac()
        self.manager_on(mac)
        start = mac.clock.now
        self.mark(mac, start)
        self.killed_pick(mac)
        self.dark_before(mac, start, DEADLINE, GUARDIAN + ': drained by a killed start')
        self.assertLessEqual(len(restarts(mac, start)), 3, self.why(mac, start, 'restarts'))

    def test_in_manual_mode_too(self):
        mac = self.mac()
        self.manual(mac, GEMMA)
        start = mac.clock.now
        self.mark(mac, start)
        self.killed_pick(mac)
        self.dark_before(mac, start, DEADLINE, GUARDIAN + ': drained by a killed start (manual)')

    def timed_out(self, mac, what):
        ends = replay.hung_request(mac)
        self.assertIsNone(mac.ui_select(QWEN))
        timed_out = lambda: mac.raw().get('lifecycle', {}).get('outcome') == 'timedOut'
        mac.run(20 * MINUTE, until=timed_out)
        start = mac.clock.now
        self.mark(mac, start)
        self.assertTrue(timed_out(), replay.story(mac, start - 900))
        ends()
        self.watch(mac, 45 * MINUTE, until=mac.darkbloom.earning_ready)
        failed = [d for at, _, _, d in mac.events(('failed',)) if at >= start]
        loop = '%s: a failure loop: %d failed events' % (GUARDIAN, len(failed))
        self.assertLessEqual(len(failed), 2, loop)
        repair = restarts(mac, start)
        self.assertTrue(repair, self.why(mac, start, 'never repaired'))
        late = repair[0][0] - start
        self.assertLessEqual(late, manager.OBSERVE_SECONDS + 2 * MINUTE,
                             self.why(mac, start, 'the repair waited out the window'))  # fmt: skip
        self.dark_before(mac, start, DEADLINE, GUARDIAN + ': ' + what)

    def test_a_drain_that_timed_out_is_restarted(self):
        mac = self.mac()
        self.manager_on(mac)
        self.timed_out(mac, 'drain timed out, admission closed')

    def test_a_drain_that_timed_out_in_manual_mode_too(self):
        mac = self.mac()
        self.manual(mac, GEMMA)
        self.timed_out(mac, 'drain timed out, admission closed (manual)')


class StuckStopOutcomes:
    def left_alone(self, mac, since):
        """The stop stays: no restart or reload for 90 min, still running drained, told once."""
        db = mac.darkbloom
        self.mark(mac, since)
        self.watch(mac, 90 * MINUTE)
        self.assertEqual(restarts(mac, since), [], self.why(mac, since, 'the stop was undone'))
        self.assertEqual(reloads(mac, since), [], self.why(mac, since, 'reloaded after the stop'))
        self.assertTrue(db.running() and db.proc.lifecycle['outcome'] == 'timedOut')
        told = [e for e in mac.events(('manager-notice',)) if e[0] >= since]
        self.assertEqual(len(told), 1, self.why(mac, since, 'told %d times' % len(told)))

    def test_bloomgauge_s_stop_whose_drain_timed_out_stays_stopped(self):
        mac = self.mac()
        replay.hung_request(mac)
        self.assertIsNone(mac.ui_provider('provider-stop'))
        self.left_alone(mac, mac.clock.now)

    def test_darkbloom_stop_in_terminal_in_manual_mode(self):
        mac = self.mac()
        replay.hung_request(mac)
        self.cli_stop(mac)
        self.left_alone(mac, mac.clock.now)

    def test_darkbloom_stop_in_terminal_with_the_manager_on(self):
        mac = self.mac()
        self.manager_on(mac)
        replay.hung_request(mac)
        self.cli_stop(mac)
        self.left_alone(mac, mac.clock.now)

    def test_on_after_it_is_yours_to_have_repaired(self):
        mac = self.mac()
        ends = replay.hung_request(mac)
        self.assertIsNone(mac.ui_provider('provider-stop'))
        self.watch(mac, 15 * MINUTE)
        ends()
        since = mac.clock.now
        self.mark(mac, since)
        self.assertEqual(restarts(mac, since - 15 * MINUTE), [])
        self.assertIsNone(mac.ui_on())
        self.watch(mac, 30 * MINUTE, until=mac.darkbloom.earning_ready)
        self.assertEqual(len(restarts(mac, since)), 1, self.why(mac, since, 'restarts'))
        self.dark_before(mac, since, DEADLINE, GUARDIAN + ': On after a stuck stop')

    def stopped_quietly(self, mac):
        """BloomGauge's Stop that worked: stopped, nothing undone, no notice."""
        since = mac.clock.now
        self.mark(mac, since)
        self.assertIsNone(mac.ui_provider('provider-stop'))
        self.watch(mac, 10 * MINUTE)
        self.assertFalse(mac.darkbloom.running())
        undone = [r for r in restarts(mac, since) if r[1] != 'stop']
        self.assertEqual(undone, [], self.why(mac, since, 'the stop was undone'))
        told = [e for e in mac.events(('manager-notice',)) if e[0] >= since]
        self.assertEqual(told, [], self.why(mac, since, 'told %d times' % len(told)))

    def test_bloomgauge_s_stop_that_finished_is_never_told_as_stuck(self):
        self.stopped_quietly(self.mac())

    def test_bloomgauge_s_stop_whose_process_exits_20_s_later_is_not_stuck(self):
        mac = self.mac()
        self.slow_exit(mac, 21)
        self.stopped_quietly(mac)

    def test_with_the_manager_on_too(self):
        mac = self.mac()
        self.manager_on(mac)
        self.slow_exit(mac, 21)
        self.stopped_quietly(mac)

    def test_bloomgauge_s_stop_whose_process_stays_drained_is_told_after_the_grace(self):
        mac = self.mac()
        self.slow_exit(mac, None, exits=False)
        since = mac.clock.now
        self.mark(mac, since)
        self.assertIsNone(mac.ui_provider('provider-stop'))
        self.watch(mac, 20 * MINUTE)
        self.assertTrue(mac.darkbloom.running())
        undone = [r for r in restarts(mac, since) if r[1] != 'stop']
        self.assertEqual(undone, [], self.why(mac, since, 'the stop was undone'))
        told = [e[0] for e in mac.events(('manager-notice',)) if e[0] >= since]
        self.assertEqual(len(told), 1, self.why(mac, since, 'told %d times' % len(told)))
        self.assertGreaterEqual(told[0] - since, 3 * MINUTE)


class PauseThenOnOutcomes:
    def test_a_stop_in_manual_mode_lasts_until_the_user_turns_on(self):
        mac = self.mac()
        self.manager_on(mac)
        self.assertIsNone(mac.ui_off())
        self.manual(mac, GPT)
        db = mac.darkbloom
        db.run([str(db.bin), 'stop'])
        since = mac.clock.now
        self.watch(mac, 120 * MINUTE)
        self.assertEqual(restarts(mac, since), [], self.why(mac, since, 'the stop was undone'))
        self.assertEqual(reloads(mac, since), [], self.why(mac, since, 'reloaded after the stop'))
        self.assertFalse(db.running())
        on = mac.clock.now
        self.mark(mac, since, on)
        self.assertIsNone(mac.ui_on())
        self.assertTrue(self.watch(mac, HOLD_SECONDS, until=mac.holding), self.why(mac, on, 'On'))
        done = restarts(mac, on)
        self.assertEqual(done[0][1], 'start', self.why(mac, on, 'first command'))
        self.assertLessEqual(len(done), 2, self.why(mac, on, 'commands after On'))


class OwedStartOutcomes:
    def test_a_back_off_longer_than_the_window_is_waited_out(self):
        for manager_on in (True, False):
            with self.subTest(manager_on=manager_on):
                mac = self.mac()
                budget = mac.app.guardian_budget
                since = self.owed(mac, manager_on)
                self.mark(mac, since)
                with budget.lock:
                    budget.state['backoff'] = {'count': 6, 'lastAt': since, 'retryAt': since + 1500}
                self.watch(mac, 60 * MINUTE, until=mac.darkbloom.earning_ready)
                again = restarts(mac, since)
                self.assertEqual(len(again), 1, self.why(mac, since, 'the owed start was dropped'))
                self.assertGreaterEqual(again[0][0], since + 1500)
                self.dark_before(mac, since, 1500 + 5 * MINUTE, GUARDIAN + ': owed start')

    def test_a_darkbloom_outage_does_not_hold_the_start(self):
        mac = self.mac()
        self.manager_on(mac)
        self.watch(mac, 60 * MINUTE)
        mac.network.scale = 0.45
        self.watch(mac, 5 * MINUTE)
        self.assertIsNotNone(mac.app.network_health.outage(mac.clock.now))
        since = self.owed(mac, manager_on=False)
        self.mark(mac, since)
        self.watch(mac, 20 * MINUTE, until=mac.darkbloom.running)
        again = restarts(mac, since)
        self.assertEqual(len(again), 1, self.why(mac, since, 'held for the outage'))
        self.assertLessEqual(again[0][0] - since, 3 * MINUTE, self.why(mac, since, 'late start'))

    def test_a_start_that_can_t_come_is_given_up_once_and_said(self):
        import guardian_budget as gb

        mac = self.mac()
        budget = mac.app.guardian_budget
        since = self.owed(mac)
        self.mark(mac, since)
        with budget.lock:
            budget.state['quarantine'] = {'since': since, 'reason': gb.QUARANTINE_TEXT}
        mac.run(manager.STOPPED_OWED_SECONDS + 10 * MINUTE)
        self.assertEqual(restarts(mac, since), [], self.why(mac, since, 'started in quarantine'))
        due = since + manager.STOPPED_OWED_SECONDS - 10 * MINUTE
        told = self.notices(mac, due)
        text = self.why(mac, since, 'told %d times on giving up' % len(told))
        self.assertEqual(len(told), 1, text)


class FailedReloadOutcomes:
    def escalates(self, mac, unloaded):
        """FailedReloadReplay.escalates on outcomes: one restart within 30 min of the unload,
        after a reload was tried (and timed out), and the model warm again. The replay counts two
        tried reloads (live's idle reload and its watchdog's); G11's ladder has one reload rung
        before the restart (design §5, the §9 FailedReload row), so a restart that comes after one
        failed reload passes here; the table reports how many each tried."""
        db = mac.darkbloom
        self.watch(mac, 45 * MINUTE, until=lambda: bool(db.proc and db.proc.warm))
        again = restarts(mac, unloaded)
        self.assertEqual(len(again), 1, self.why(mac, unloaded, 'no restart after failed reloads'))
        self.assertLessEqual(again[0][0] - unloaded, 30 * MINUTE, self.why(mac, unloaded, 'late'))
        tried = [at for at, _ in self.tried if unloaded <= at < again[0][0]]
        self.tried_reloads = len(tried)
        self.assertGreaterEqual(len(tried), 1, self.why(mac, unloaded, 'restart before a reload'))
        self.assertTrue(db.proc.warm, self.why(mac, unloaded, 'not warm'))

    def test_manager_on(self):
        mac = self.mac()
        self.manager_on(mac)
        unloaded = self.quiet_unload(mac)
        self.mark(mac, unloaded)
        self.escalates(mac, unloaded)

    def test_manual_mode(self):
        mac = self.mac()
        unloaded = self.quiet_unload(mac)
        self.mark(mac, unloaded)
        self.escalates(mac, unloaded)

    def test_manual_mode_a_session_that_never_served(self):
        mac = self.mac()
        unloaded = self.quiet_unload(mac, served=False)
        self.mark(mac, unloaded)
        self.escalates(mac, unloaded)


class SavedListOutcomes:
    def test_a_restart_keeps_the_saved_list(self):
        mac = self.mac(models=[GPT], preload=[GPT], memory_gb=128, chip='Apple M1 Ultra', caps=())
        mac.network.demand[GPT] = dict(replay.DEMAND[GPT])
        db = mac.darkbloom
        table = db.read_config()
        table['backend']['enabled_models'] = [GPT, QWEN]
        db.write_config(table)
        self.watch(mac, 5 * MINUTE)
        since = mac.clock.now
        self.mark(mac, since)
        mac.app.manager.commanded(GPT, since)
        db.crash()
        self.watch(mac, 20 * MINUTE, until=db.earning_ready)
        found = [s for s in db.starts if s[0] >= since]
        self.assertEqual(len(found), 1, self.why(mac, since, 'starts %d' % len(found)))
        argv = found[0][1]
        models = [argv[i + 1] for i, a in enumerate(argv) if a == '--model']
        text = self.why(mac, since, 'one model sent')
        self.assertEqual(sorted(models), sorted([GPT, QWEN]), text)
        saved = parse_toml(db.config_path().read_text())['backend']['enabled_models']
        self.assertEqual(sorted(saved), sorted([GPT, QWEN]))


class FileCacheOutcomes:
    def test_the_cache_is_purged_then_the_model_loads(self):
        mac = self.mac(unload_cache=True, unload_residual_gb=0.000005)
        self.manager_on(mac)
        db = mac.darkbloom
        start = mac.clock.now
        db.traffic_seconds = None
        mac.network.demand[GEMMA]['active'] = 16
        self.watch(mac, 90 * MINUTE, until=lambda: self.unloaded_at(mac, start))
        unloaded = self.unloaded_at(mac, start)
        self.assertIsNotNone(unloaded, 'Darkbloom never unloaded gemma')
        self.mark(mac, unloaded)
        self.watch(mac, 20 * MINUTE, until=lambda: bool(db.proc.warm) and db.earning_ready())
        loads = reloads(mac, unloaded)
        purged = purges(mac, unloaded)
        first = purged and loads and purged[0] <= loads[0][0]
        self.assertTrue(first, self.why(mac, unloaded, 'no purge before the load'))
        self.assertLessEqual(loads[0][0] - unloaded, MINUTE, self.why(mac, unloaded, 'slow reload'))
        self.dark_before(mac, unloaded, 3 * MINUTE, GUARDIAN + ': file cache after an idle unload')
        self.assertEqual(restarts(mac, unloaded), [], self.why(mac, unloaded, 'restarted'))


class ResidualMemoryOutcomes:
    def unloaded(self, mac):
        unloaded = self.unload(mac)
        self.mark(mac, unloaded)
        return unloaded

    def test_a_few_bytes_are_not_a_load(self):
        mac = self.mac(unload_residual_gb=0.000005)
        self.manager_on(mac)
        unloaded = self.unloaded(mac)
        loads = reloads(mac, unloaded)
        self.assertEqual(len(loads), 1, self.why(mac, unloaded, 'one reload'))
        self.assertLessEqual(loads[0][0] - unloaded, MINUTE, self.why(mac, unloaded, 'slow reload'))
        self.dark_before(mac, unloaded, 3 * MINUTE, GUARDIAN + ': 5e-06 GB after an idle unload')

    def test_in_manual_mode_too(self):
        mac = self.mac(unload_residual_gb=0.000005)
        self.manual(mac, GEMMA)
        unloaded = self.unloaded(mac)
        self.dark_before(mac, unloaded, 3 * MINUTE, GUARDIAN + ': idle unload in Manual')

    def test_a_session_that_never_served_is_reloaded_as_fast(self):
        mac = self.mac(unload_residual_gb=0.000005)
        self.manager_on(mac)
        db = mac.darkbloom
        db.traffic_seconds = None
        mac.network.demand[GEMMA]['active'] = 5
        db.restart()
        mac.run(120)
        self.assertEqual(db.proc.requests, 0)
        unloaded = self.unloaded(mac)
        loads = reloads(mac, unloaded)
        self.assertTrue(loads, self.why(mac, unloaded, 'never reloaded'))
        self.assertLessEqual(loads[0][0] - unloaded, MINUTE, self.why(mac, unloaded, 'slow reload'))
        self.dark_before(mac, unloaded, 3 * MINUTE, GUARDIAN + ': a session that never served')


class MemoryRefusedReloadOutcomes:
    def test_four_refused_reloads_each_purged_and_restored_at_once(self):
        mac = self.mac(unload_hidden_gb=self.HIDDEN_GB)
        self.manager_on(mac)
        start = mac.clock.now
        self.mark(mac, start)
        for _ in range(4):
            self.cycle(mac)
        self.within_budget(mac, start)

    def test_in_manual_mode_too(self):
        mac = self.mac(unload_hidden_gb=self.HIDDEN_GB)
        self.manual(mac, GEMMA)
        start = mac.clock.now
        self.mark(mac, start)
        self.cycle(mac)
        self.within_budget(mac, start)

    def test_a_refusal_the_purge_does_not_fix_is_not_looped_on(self):
        mac = self.mac(unload_hidden_gb=self.HIDDEN_GB, hidden_purgeable=False)
        self.manager_on(mac)
        db = mac.darkbloom
        unloaded = self.idle_unload(mac)
        self.mark(mac, unloaded)
        refused = self.refused(mac, unloaded)
        self.watch(mac, 2 * MINUTE)
        purged = purges(mac, refused)
        self.assertEqual(len(purged), 1, self.why(mac, unloaded, 'purges: %r' % purged))
        text = self.why(mac, unloaded, 'no purge at once')
        self.assertLessEqual(purged[0] - refused, MINUTE, text)
        self.watch(mac, 3 * 60 * MINUTE)
        self.assertFalse(db.proc.warm)
        found = purges(mac, refused)
        again = restarts(mac, refused)
        self.assertLessEqual(len(found), len(again) + 1, self.why(mac, unloaded, 'purge loop'))
        self.within_budget(mac, unloaded)
        told = [e for e in mac.events(('manager-notice',)) if e[0] >= refused]
        self.assertTrue(told, self.why(mac, unloaded, 'the Mac stayed dark and nobody was told'))

    def test_autopilot_s_unload_is_left_alone(self):
        mac = self.mac(unload_hidden_gb=self.HIDDEN_GB)
        self.manual(mac, GEMMA)
        db = mac.darkbloom
        revision = 'b21-replay'
        db.autopilot = {'enabled': True, 'active': True, 'paused': False, 'revision': revision,
                        'selected_models': [GEMMA], 'pinned_models': []}  # fmt: skip
        table = db.read_config()
        table['backend.model_autopilot'] = {'enabled': True, 'consent_recorded': True,
                                            'selected_models': [GEMMA], 'revision': revision}  # fmt: skip
        db.write_config(table)
        db.write_state()
        self.watch(mac, 5 * MINUTE)
        since = mac.clock.now
        self.mark(mac, since)
        db.unload(GEMMA)
        self.assertFalse(db.begin_load(db.proc, GEMMA, since, 'request'))
        db.write_state()
        self.watch(mac, 45 * MINUTE)
        self.assertEqual(purges(mac, since), [], self.why(mac, since, 'purged inside Autopilot'))
        text = self.why(mac, since, 'restarted inside Autopilot')
        self.assertEqual(restarts(mac, since), [], text)
        self.assertEqual(reloads(mac, since), [], self.why(mac, since, 'reloaded inside Autopilot'))


class LockOutOutcomes:
    def locked(self, mac, **kwargs):
        session = self.locked_session(mac, **kwargs)
        self.mark(mac, session)
        return session

    def test_demand_mode_probes_then_restarts(self):
        mac = self.mac()
        self.probed_then_restarted(mac, self.locked(mac))

    def test_after_steady_work_on_another_model_too(self):
        mac = self.mac()
        session = self.locked(mac, worked_before=True)
        self.probed_then_restarted(mac, session)
        deferred = [e for e in mac.events(('switch-deferred',)) if e[0] >= session]
        self.assertLessEqual(len(deferred), 2, '%s: deferred %d times' % (GUARDIAN, len(deferred)))

    def test_manual_mode_probes_then_restarts(self):
        mac = self.mac()
        self.probed_then_restarted(mac, self.locked(mac, manual=True))

    def test_a_test_request_that_works_needs_no_restart(self):
        mac = self.mac()
        session = self.locked(mac, probe_unlocks=True)
        db = mac.darkbloom
        self.watch(mac, 45 * MINUTE, until=lambda: self.paid_at(mac, session) is not None)
        self.assertTrue(db.probes, self.why(mac, session, 'no test request'))
        paid = self.paid_at(mac, session)
        self.assertIsNotNone(paid, self.why(mac, session, 'no work after the test request'))
        self.assertEqual(restarts(mac, session), [], self.why(mac, session, 'restarted'))


class EligibilityLossNightOutcomes:
    def test_one_budgeted_restart_then_a_notice(self):
        mac, t0 = self.night()
        self.mark(mac, t0)
        self.the_night_as_it_was(mac, t0)
        db = mac.darkbloom
        # From after T0: a job at T0 itself is the old session's, in the tick Darkbloom restarts
        # (beta 54's startup test request moves the fake's traffic so one can land there).
        self.assertEqual([t for t in db.paid if t0 < t < t0 + self.WORK_BACK], [])
        self.assertGreaterEqual(len([u for u in db.unloads if u[0] >= t0]), 4)
        at = self.one_restart(mac, t0, math.inf)
        told = [e for e in mac.events(NOTICES) if at <= e[0] <= at + 30 * MINUTE]
        self.assertTrue(told, self.why(mac, t0, 'the restart didn’t help and nobody was told'))
        self.assertIsNotNone(self.paid_at(mac, t0 + self.WORK_BACK))

    def test_a_failed_test_request_is_evidence_enough(self):
        mac, t0 = self.night(peers=False, minutes=120)
        self.mark(mac, t0)
        self.the_night_as_it_was(mac, t0)
        self.one_restart(mac, t0, math.inf)

    def test_a_restart_that_helps_ends_the_night(self):
        mac, t0 = self.night(lost=1, minutes=90)
        self.mark(mac, t0)
        self.the_night_as_it_was(mac, t0)
        at = self.one_restart(mac, t0, math.inf)
        paid = self.paid_at(mac, at)
        self.assertIsNotNone(paid, self.why(mac, t0, 'no paid work after the restart'))
        self.assertLessEqual(paid - at, 20 * MINUTE, self.why(mac, t0, 'slow to earn'))
        self.assertEqual(self.notices(mac, at), [], self.why(mac, t0, 'a notice though it earns'))

    def test_a_stale_verdict_after_a_local_reload_is_no_restart(self):
        stale = []

        def before(mac):
            db = mac.darkbloom
            step = db.step

            def stepped(now):
                count = len(db.unloads)
                step(now)
                if len(db.unloads) > count and db.proc is not None:
                    db.write_state()
                    stale.append((now, self.verdict.hold(150)))

            db.step = stepped

        mac, t0 = self.night(before=before)
        self.mark(mac, t0)
        self.assertGreaterEqual(len(stale), 4, replay.story(mac, t0))
        for unloaded, verdict in stale:
            back = next((at for at, _ in reloads(mac, unloaded)), None)
            self.assertIsNotNone(back, self.why(mac, unloaded, 'never reloaded'))
            self.assertLess(back, unloaded + 150, self.why(mac, unloaded, 'reload after the spell'))
            acted = restarts(mac, unloaded, unloaded + 150 + MINUTE)
            self.assertEqual(acted, [], self.why(mac, unloaded, 'restarted on a stale verdict'))

    def test_your_stop_is_left_alone(self):
        mac, t0 = self.night(minutes=10)
        self.assertIsNone(mac.ui_provider('provider-stop'))
        since = mac.clock.now
        self.mark(mac, since)
        self.assertFalse(mac.darkbloom.running())
        self.watch(mac, 90 * MINUTE)
        self.assertEqual(restarts(mac, since), [], self.why(mac, t0, 'your stop was undone'))
        self.assertEqual(reloads(mac, since), [], self.why(mac, t0, 'reloaded after your stop'))
        self.assertFalse(mac.darkbloom.running())

    def test_autopilot_is_left_alone(self):
        revision = 'b23-replay'

        def autopilot(mac):
            db = mac.darkbloom
            db.autopilot = {'enabled': True, 'active': True, 'paused': False, 'revision': revision,
                            'selected_models': [GEMMA], 'pinned_models': []}  # fmt: skip
            table = db.read_config()
            table['backend.model_autopilot'] = {'enabled': True, 'consent_recorded': True,
                                                'selected_models': [GEMMA], 'revision': revision}  # fmt: skip
            db.write_config(table)
            db.write_state()

        mac, t0 = self.night(manual=True, before=autopilot, minutes=90)
        self.mark(mac, t0)
        self.assertTrue(mac.raw().get('autopilot'))
        found = restarts(mac, t0 + MINUTE)
        self.assertEqual(found, [], self.why(mac, t0, 'restarted inside Autopilot'))


class UpdateWaveNightOutcomes:
    def update_notice_at(self, mac, t0, update=None, slack=3 * MINUTE):
        """B30's one notice, by its timing only (its words are status text)."""
        told = self.notices(mac, t0)
        self.assertTrue(told, self.why(mac, t0, 'nobody was told'))
        at = told[0][0]
        due = (t0 if update is None else update) + stall_recovery.UPDATE_NOTICE_DELAY_SECONDS
        text = self.why(mac, t0, 'the notice came at +%.1f min' % ((at - t0) / MINUTE))
        self.assertTrue(due <= at <= due + slack, text)
        return at

    def test_many_macs_down_after_the_update_one_notice_and_no_restart(self):
        mac, t0 = self.night(version='0.9.12', before=self.wave())
        self.mark(mac, t0)
        self.the_night_as_it_was(mac, t0)
        self.assertEqual(restarts(mac, t0), [], self.why(mac, t0, 'restarted in the wave'))
        self.update_notice_at(mac, t0)
        self.assertEqual(len(self.notices(mac, t0)), 1, self.why(mac, t0, 'told more than once'))
        self.assertIsNotNone(self.paid_at(mac, t0 + self.WORK_BACK))

    def test_other_macs_recover_and_this_one_doesnt_one_restart_after(self):
        mac, t0 = self.night(version='0.9.12', before=self.wave(back=self.FLEET_BACK))
        self.mark(mac, t0)
        self.update_notice_at(mac, t0)
        found = restarts(mac, t0)
        self.assertEqual(restarts(mac, t0, t0 + self.FLEET_BACK + 15 * MINUTE), [],
                         self.why(mac, t0, 'restarted while other Macs were down'))  # fmt: skip
        self.assertEqual(len(found), 1, self.why(mac, t0, 'not one restart: %r' % found))
        at = found[0][0]
        self.assertLessEqual(at - (t0 + self.FLEET_BACK), 25 * MINUTE, self.why(mac, t0, 'late'))
        self.assertEqual(mac.darkbloom.proc.models, [GEMMA])
        after = self.notices(mac, at)
        self.assertEqual(len(after), 1, self.why(mac, t0, 'not one notice after it'))

    def test_a_gap_in_the_feed_during_the_hold_is_no_restart(self):
        wave = self.wave(gap=(90 * MINUTE, 105 * MINUTE))
        mac, t0 = self.night(version='0.9.12', before=wave, minutes=150)
        self.mark(mac, t0)
        self.update_notice_at(mac, t0)
        self.assertEqual(restarts(mac, t0), [], self.why(mac, t0, 'restarted in the gap'))
        self.assertEqual(len(self.notices(mac, t0)), 1, self.why(mac, t0, 'told twice'))

    def test_a_lone_stall_after_the_update_still_gets_its_one_restart(self):
        mac, t0 = self.night(version='0.9.12', before=self.wave(down=self.USUAL), minutes=120)
        self.mark(mac, t0)
        self.the_night_as_it_was(mac, t0)
        at = self.one_restart(mac, t0, math.inf)
        self.assertEqual(self.notices(mac, t0, at), [], self.why(mac, t0, 'a notice first'))

    def test_without_the_days_before_it_restarts_as_before(self):
        mac, t0 = self.night(version='0.9.12', before=self.wave(days=1, prior=False), minutes=60)
        self.mark(mac, t0)
        self.one_restart(mac, t0, math.inf)

    def test_andrews_sep_30_night_holds(self):
        import network_health

        mac, t0 = self.night(version='0.9.12', before=self.wave(**self.ANDREW), minutes=150)
        self.mark(mac, t0)
        self.the_night_as_it_was(mac, t0)
        window = t0 + network_health.FLEET_SINCE_SECONDS
        self.assertEqual(restarts(mac, t0, window), [], self.why(mac, t0, 'restarted in the wave'))
        self.update_notice_at(mac, t0)
        told = self.notices(mac, t0, window)
        self.assertEqual(len(told), 1, self.why(mac, t0, 'told %d times in the hold' % len(told)))
        after = restarts(mac, window)
        self.assertEqual(len(after), 1, self.why(mac, t0, 'not one restart after 2 h'))
        self.assertLessEqual(after[0][0] - window, 5 * MINUTE, self.why(mac, t0, 'late restart'))

    def test_sep_30_with_the_update_at_the_restart_00_03_44(self):
        import network_health

        wave = self.wave(**self.ANDREW, back=self.FLEET_BACK)
        late = 104

        def before(mac):
            wave(mac)
            mac.run(late)

        mac, t0 = self.night(version='0.9.12', before=before, minutes=150)
        self.mark(mac, t0)
        update = t0 + late
        hold = update + network_health.FLEET_SINCE_SECONDS
        self.assertEqual(restarts(mac, t0, hold), [], self.why(mac, t0, 'restarted'))
        told = self.notices(mac, t0, hold)
        self.assertEqual(len(told), 1, self.why(mac, t0, 'not one notice in the hold'))
        self.update_notice_at(mac, t0, update, 2 * MINUTE)
        after = restarts(mac, hold)
        self.assertEqual(len(after), 1, self.why(mac, t0, 'not one restart after 2 h'))
        self.assertLessEqual(after[0][0] - hold, 5 * MINUTE, self.why(mac, t0, 'late restart'))

    def test_a_short_dip_after_the_update_holds_and_tells_nobody(self):
        mac, t0 = self.night(version='0.9.12', before=self.wave(dip=5 * MINUTE, back=20 * MINUTE),
                             minutes=60)  # fmt: skip
        self.mark(mac, t0)
        self.the_night_as_it_was(mac, t0)
        found = restarts(mac, t0)
        self.assertEqual(len(found), 1, self.why(mac, t0, 'not one restart: %r' % found))
        late = (found[0][0] - t0) / MINUTE
        text = self.why(mac, t0, 'the restart came at +%.1f min' % late)
        self.assertTrue(20 <= late <= 30, text)
        self.assertEqual(self.notices(mac, t0, found[0][0]), [], self.why(mac, t0, 'told'))

    def test_a_normal_night_with_an_update_and_no_wave_restarts_as_before(self):
        calm = dict(self.ANDREW, down=512, others=(1915, 1878, 1970))
        mac, t0 = self.night(version='0.9.12', before=self.wave(**calm), minutes=120)
        self.mark(mac, t0)
        self.the_night_as_it_was(mac, t0)
        at = self.one_restart(mac, t0, math.inf)
        self.assertEqual(self.notices(mac, t0, at), [], self.why(mac, t0, 'a notice first'))
        self.assertLess(at, t0 + 20 * MINUTE, self.why(mac, t0, 'late restart'))


class SharedAccountOutcomes:
    def test_another_mac_s_earnings_are_not_this_mac_s_paid_work(self):
        mac = self.mac()
        budget = mac.app.guardian_budget
        budget.health = budget.paid_work = None
        self.other_mac(mac)
        session = self.locked_session(mac, manual=True)
        self.mark(mac, session)
        mac.darkbloom.refused_sessions = 5
        with budget.lock:
            for at in (session - 2, session - 1):
                budget.state['attempts'].append(
                    {'at': at, 'who': 'manager.watchdog', 'kind': 'recovery', 'action': 'restart',
                     'target': GEMMA, 'down': True, 'bypass': False, 'outcome': 'unpaid'}
                )  # fmt: skip
            budget.save()
        self.watch(mac, 90 * MINUTE, until=lambda: budget.state.get('quarantine'))
        again = restarts(mac, session)
        self.assertTrue(again, self.why(mac, session, 'no restart'))
        judged = [a['outcome'] for a in budget.state['attempts'] if a['at'] >= session]
        self.assertEqual(judged, ['unpaid'], self.why(mac, session, 'another Mac’s jobs counted'))
        self.assertIsNotNone(budget.state['quarantine'], self.why(mac, session, 'no quarantine'))
        told = [e for e in mac.events(('manager-notice',)) if e[0] >= session]
        self.assertTrue(told, self.why(mac, session, 'nobody was told'))


class UnloadedAgentOutcomes:
    def failed(self, mac):
        start = mac.clock.now
        self.mark(mac, start)
        mac.darkbloom.failed_restart()
        self.watch(mac, 20 * MINUTE, until=mac.darkbloom.earning_ready)
        booted = [r for r in restarts(mac, start) if r[1] == 'bootstrap']
        self.assertTrue(booted, self.why(mac, start, 'the launch agent was never loaded again'))
        self.assertLessEqual(booted[0][0] - start, 5 * MINUTE, self.why(mac, start, 'late'))
        others = [r for r in restarts(mac, start) if r[1] != 'bootstrap']
        self.assertEqual(others, [], self.why(mac, start, 'other commands'))
        self.dark_before(mac, start, 10 * MINUTE, GUARDIAN + ': unloaded launch agent')

    def test_manager_on_loads_it_again(self):
        mac = self.mac()
        self.manager_on(mac)
        self.failed(mac)

    def test_in_manual_mode_too(self):
        mac = self.mac()
        self.manual(mac, GEMMA)
        self.failed(mac)

    def test_a_users_stop_is_still_respected(self):
        mac = self.mac()
        self.manager_on(mac)
        db = mac.darkbloom
        db.run([str(db.bin), 'stop'])
        start = mac.clock.now
        self.mark(mac, start)
        db.unloaded = True
        self.watch(mac, 30 * MINUTE)
        self.assertEqual(restarts(mac, start), [], self.why(mac, start, 'your stop was undone'))
        self.assertFalse(db.running())


class SleepOutcomes:
    def woke_up(self, mac, wake):
        self.mark(mac, wake)
        self.woke(mac, wake)

    def test_a_flat_battery_night(self):
        mac = self.mac(unload_residual_gb=0.000005)
        self.manager_on(mac)
        db = mac.darkbloom
        db.battery = True
        self.watch(mac, 60 * MINUTE)
        self.assertTrue(db.earning_ready())
        asleep = mac.clock.now
        mac.system_sleep(6 * 3600 + 12 * MINUTE)
        db.battery = False
        wake = mac.clock.now
        self.assertEqual(restarts(mac, asleep, wake) + reloads(mac, asleep, wake), [])
        self.woke_up(mac, wake)

    def test_lid_closed_with_maintenance_dark_wakes(self):
        mac = self.mac()
        self.manager_on(mac)
        asleep = mac.clock.now
        wakes = (50 * MINUTE, 110 * MINUTE, 170 * MINUTE)
        mac.system_sleep(3 * 3600 + 10 * MINUTE, dark_wakes=wakes)
        wake = mac.clock.now
        acted = restarts(mac, asleep, wake) + reloads(mac, asleep, wake)
        self.assertEqual(acted, [], self.why(mac, asleep, 'acted in a DarkWake'))
        self.woke_up(mac, wake)


class UpdateWindowOutcomes:
    def test_a_self_update_runs_undisturbed(self):
        mac = self.mac()
        self.manager_on(mac)
        db = mac.darkbloom
        db.trust_delay = 420
        record = db.self_update('0.9.11')
        self.mark(mac, record['start'])
        start, end = self.promoted(mac, record, 20 * MINUTE)
        self.assertIsNotNone(record['promoted'])
        acted = restarts(mac, start, end) + reloads(mac, start, end)
        self.assertEqual(acted, [], self.why(mac, start, 'acted during the update'))
        self.dark_before(mac, start, 15 * MINUTE, GUARDIAN + ': after the update')

    def test_an_update_whose_first_start_fails_is_left_to_darkbloom(self):
        mac = self.mac()
        self.manager_on(mac)
        db = mac.darkbloom
        self.assertIsNone(mac.ui_select(QWEN))
        mac.run(900, until=mac.holding)
        self.watch(mac, 5 * MINUTE)
        record = db.self_update('0.9.11', fail_first=True)
        self.mark(mac, record['start'])
        start, end = self.promoted(mac, record, 25 * MINUTE)
        text = self.why(mac, start, 'restarted in the update')
        self.assertEqual(restarts(mac, start, end), [], text)
        self.dark_before(mac, start, DEADLINE, GUARDIAN + ': after the update')

    def test_the_way_home_after_your_pick_and_on_waits_for_the_promotion(self):
        mac = self.mac()
        self.manager_on(mac)
        self.assertIsNone(mac.ui_off())
        self.manual(mac, GPT)
        db = mac.darkbloom
        record = db.self_update('0.9.11', fail_first=True)
        self.assertTrue(mac.run(5 * MINUTE, until=lambda: db.proc is None, step=5))
        mac.run(MINUTE)
        yours = mac.clock.now
        self.mark(mac, record['start'], yours)
        self.assertIsNone(mac.ui_on())
        # Gemma chosen on Run right after On (replay.UpdateWindowReplay says why, since 1.66).
        with mac.app.lock:
            mac.app.state['manager']['home'] = manager.chosen_home(GEMMA, mac.clock.now)
        self.assertTrue(mac.run(5 * MINUTE, until=lambda: db.proc is not None))
        on = restarts(mac, yours)
        self.assertEqual([action for _, action in on], ['start'], self.why(mac, yours, 'On'))
        start, end = self.promoted(mac, record, 25 * MINUTE)
        self.assertIsNotNone(record['promoted'])
        moved = restarts(mac, on[0][0] + 1, end)
        self.assertEqual(moved, [], self.why(mac, start, 'a command before the promotion'))
        home = lambda: mac.holding() and mac.raw().get('advertised_models') == [GEMMA]
        text = self.why(mac, start, 'never home')
        self.assertTrue(self.watch(mac, 30 * MINUTE, until=home), text)


# ---- the shadow replays' Slack field cases (test_guardian_shadow_replay), on outcomes ------------


class FieldCases:
    """HeadlessBootstrap, PowerCut and StuckSwitch from test_guardian_shadow_replay, on outcome
    checks for both controllers (live has no gate for them: where it does worse, it is marked)."""

    def test_headless_one_bootstrap_try_then_a_notice(self):
        """A Mac with no console login: every `launchctl bootstrap` fails. One or two tries, then
        a notice; never a loop, never another command."""
        mac = self.mac()
        self.manager_on(mac)
        db, o = mac.darkbloom, mac.app
        real = o.runner

        def headless(argv, **kwargs):
            if [str(a) for a in argv[:2]] == ['/bin/launchctl', 'bootstrap']:
                if db.on_command:
                    db.on_command([str(a) for a in argv])
                with db.lock:
                    db.commands.append((mac.clock.time(), [str(a) for a in argv]))
                    db.bootstraps.append(mac.clock.time())
                text = 'Bootstrap failed: 125: Domain does not support specified action\n'
                return subprocess.CompletedProcess(argv, 125, stdout='', stderr=text)
            return real(argv, **kwargs)

        o.runner = headless
        start = mac.clock.now
        self.mark(mac, start)
        db.failed_restart()
        self.watch(mac, 40 * MINUTE)
        boots = [r for r in restarts(mac, start) if r[1] == 'bootstrap']
        self.assertTrue(boots, self.why(mac, start, 'no bootstrap'))
        self.assertLessEqual(boots[0][0] - start, 2 * MINUTE, self.why(mac, start, 'late'))
        self.assertLessEqual(len(boots), 2, self.why(mac, start, 'a loop: %d tries' % len(boots)))
        self.assertTrue(self.notices(mac, start), self.why(mac, start, 'nobody was told'))
        others = [r for r in restarts(mac, start) if r[1] != 'bootstrap']
        self.assertEqual(others + reloads(mac, start), [], self.why(mac, start, 'other commands'))

    def test_power_cut_verification_is_waited_out(self):
        mac = self.mac()
        self.manager_on(mac)
        db = mac.darkbloom
        mac.system_sleep(2 * 3600)
        db.end_process('power cut')
        db.trust_delay = 12 * MINUTE
        db.spawn()
        back = mac.clock.now
        self.mark(mac, back)
        self.watch(mac, 40 * MINUTE, until=db.earning_ready)
        self.assertEqual(restarts(mac, back), [], self.why(mac, back, 'restarted in verification'))
        self.dark_before(mac, back, 20 * MINUTE, GUARDIAN + ': after the power cut')

    def test_stuck_switch_earns_again(self):
        """A `darkbloom switch` that never finishes, nothing warm: the Mac must earn again within
        an hour (by your fix or BloomGauge's); no command before the switch's own deadline."""
        mac = self.mac()
        self.manager_on(mac)
        db = mac.darkbloom
        proc = db.proc
        write, completion = db.write_state, db.local_completion
        stuck = lambda: db.proc is proc

        def write_state():
            write()
            if stuck():
                state = json.loads(db.state_path.read_text())
                state['model_switch'] = {'outcome': 'switching'}
                state['capacity']['gpu_memory_active_gb'] = 20.9
                db.state_path.write_text(json.dumps(state))

        def local(request, timeout):
            if stuck():
                raise urllib.error.HTTPError(request.full_url, 503, 'switching', {}, None)
            return completion(request, timeout)

        db.write_state, db.local_completion = write_state, local
        start = mac.clock.now
        self.mark(mac, start)
        db.unload(GEMMA)
        self.watch(mac, 60 * MINUTE, until=lambda: not stuck() and db.earning_ready())
        early = restarts(mac, start, start + gsp.SWITCH_SECONDS)
        self.assertEqual(early, [], self.why(mac, start, 'a command inside the switch'))
        self.dark_before(mac, start, 60 * MINUTE, GUARDIAN + ': a stuck switch')


# ---- the classes: each family under live and under G11 ------------------------------------------

# Findings (WP4-RESULTS.md): where G11 as the controller fails a check live passes.
# W1 (G3 read a `darkbloom restart` whose relaunch failed as your stop) is fixed: outside_stop
# needs the launch agent disabled, so UnloadedAgent and the headless field case pass.
# W2's hold is in (gate.update_wave, guardian/g11-w2-update-hold): G11 no longer restarts into the
# wave, and the short dip passes. What is left is B30's one notice: G11 has no update-wave notice
# of its own, so it tells nobody in the hold, or its stall notice comes late.
# W3 is fixed (guardian/g11-w3-w4): once an outage ends G11 reloads the model Darkbloom
# idle-unloaded during it (its window holds restarts only), and G3's not_eligible waits for its
# first settlement after the outage, so both NetworkOutage journeys pass. W4 is decided (Oct 2):
# a stuck switch BloomGauge started (its own, or a pick in the app, any mode) is restarted once at
# its deadline toward its own target; one from outside the app is told only. The field case's
# switch is from Terminal (no target BloomGauge knows), so G11 stays dark by design.
W4 = ('WP4-W4', 'by decision (Oct 2): a `darkbloom switch` from Terminal (a target BloomGauge '
      'doesn\'t know) stuck past its deadline is told, never restarted; live\'s watchdog '
      'restarts it at ~35 min')
W2 = ('WP4-W2', 'G11 holds its restart in the update wave (gate.update_wave) but has no notice of '
      'its own for it: B30 tells you once at update + 30 min; G11 tells nobody in the hold, or '
      'its stall notice comes much later')
L1 = ('N9', 'live tries the headless bootstrap every 5 min within the budget (4 tries in 20 min): '
      'review N9, a console-user precondition, open')

(NetworkOutageLive, NetworkOutageG11) = journeys(replay.NetworkOutageReplay, NetworkOutageOutcomes)
(MeasuredAttestDropLive, MeasuredAttestDropG11) = journeys(
    replay.MeasuredAttestDropReplay, MeasuredAttestDropOutcomes
)
(DrainedNightLive, DrainedNightG11) = journeys(replay.DrainedNightReplay, DrainedNightOutcomes)
(StuckStopLive, StuckStopG11) = journeys(replay.StuckStopReplay, StuckStopOutcomes)
(PauseThenOnLive, PauseThenOnG11) = journeys(replay.PauseThenOnReplay, PauseThenOnOutcomes)
(OwedStartLive, OwedStartG11) = journeys(replay.OwedStartReplay, OwedStartOutcomes)
(FailedReloadLive, FailedReloadG11) = journeys(replay.FailedReloadReplay, FailedReloadOutcomes)
(SavedListLive, SavedListG11) = journeys(replay.SavedListReplay, SavedListOutcomes)
(FileCacheLive, FileCacheG11) = journeys(replay.FileCacheReplay, FileCacheOutcomes)
(ResidualMemoryLive, ResidualMemoryG11) = journeys(
    replay.ResidualMemoryReplay, ResidualMemoryOutcomes
)
(MemoryRefusedReloadLive, MemoryRefusedReloadG11) = journeys(
    replay.MemoryRefusedReloadReplay, MemoryRefusedReloadOutcomes
)
(LockOutLive, LockOutG11) = journeys(replay.LockOutReplay, LockOutOutcomes, key_worked=True)
(EligibilityLossNightLive, EligibilityLossNightG11) = journeys(
    replay.EligibilityLossNightReplay, EligibilityLossNightOutcomes, key_worked=True
)
(UpdateWaveNightLive, UpdateWaveNightG11) = journeys(
    replay.UpdateWaveNightReplay,
    UpdateWaveNightOutcomes,
    gaps={
        name: W2
        for name in (
            'test_many_macs_down_after_the_update_one_notice_and_no_restart',
            'test_other_macs_recover_and_this_one_doesnt_one_restart_after',
            'test_a_gap_in_the_feed_during_the_hold_is_no_restart',
            'test_andrews_sep_30_night_holds',
            'test_sep_30_with_the_update_at_the_restart_00_03_44',
        )
    },
    key_worked=True,
)
(SharedAccountLive, SharedAccountG11) = journeys(
    replay.SharedAccountReplay, SharedAccountOutcomes, key_worked=True
)
(UnloadedAgentLive, UnloadedAgentG11) = journeys(replay.UnloadedAgentReplay, UnloadedAgentOutcomes)
(SleepLive, SleepG11) = journeys(replay.SleepReplay, SleepOutcomes)
(UpdateWindowLive, UpdateWindowG11) = journeys(replay.UpdateWindowReplay, UpdateWindowOutcomes)
(FieldCasesLive, FieldCasesG11) = journeys(
    replay.Replay,
    FieldCases,
    gaps={'test_stuck_switch_earns_again': W4},
    live_gaps={'test_headless_one_bootstrap_try_then_a_notice': L1},
    name='FieldCases',
)


def tearDownModule():
    if not REPORT:
        return
    with open(REPORT, 'a') as out:
        for row in RESULTS:
            out.write(json.dumps(row) + '\n')


if __name__ == '__main__':
    unittest.main()
