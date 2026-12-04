"""The event log's hooks in the Manager's modules (optimizer, serving_now, provider_control and
autopilot_view), and the proof that logging changes nothing else.

Each hook has a test on that module's own fixture: bloom_events writes to a temporary folder under
a clock the test moves, and report_events() is what the diagnostic report would show. Each module
also has a test that runs one scenario four times, as it is, with the log's file write raising,
with its guard raising and with both, and asserts the same results each time: a hook that leaked
into behavior would show there.

Run from native/: python3 -m unittest test_event_hooks_manager
"""

import contextlib
import copy
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import autopilot
import autopilot_view
import bloom_events
import fake_darkbloom
import manager
import optimizer
import provider_control
import serving_now as sn
import test_autopilot
import test_autopilot_view
import test_launchctl_disabled
import test_mode_confirm
import test_optimizer
import test_provider_control
import test_serving_now
import test_switch_ux


class Clock:
    """The log's clock: whole seconds, moved by the test."""

    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


class Logged:
    """TestCase mixin: bloom_events writes to a temporary folder, under a clock of the test's own.
    start_log() again starts a new, empty log in a folder of its own."""

    clock = None

    def start_log(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(bloom_events.reset)  # runs first: the folder goes after it
        self.clock = self.clock or Clock()
        bloom_events.reset(log_dir=folder.name, clock=self.clock)


def logged(name=None):
    """The fields of the events named `name`, oldest first; every (event, fields) without one."""
    events = list(reversed(bloom_events.report_events()))
    if name is None:
        return [(e['event'], e['fields']) for e in events]
    return [e['fields'] for e in events if e['event'] == name]


def stopwatch(module, start, end):
    """The module's command stopwatch reads `start`, then `end`."""
    return patch.object(module, '_monotonic', Mock(side_effect=[start, end]))


class Bench:
    """Stands in for a TestCase, so a test can build a fixture's state more than once."""

    def __init__(self):
        self.cleanups = []

    def addCleanup(self, function, *args, **kwargs):
        self.cleanups.append((function, args, kwargs))

    def close(self):
        while self.cleanups:
            function, args, kwargs = self.cleanups.pop()
            function(*args, **kwargs)


@contextlib.contextmanager
def borrowed(case, bench=None):
    """The state `case` (a TestCase class) builds in setUp, on a bare bench, until its tearDown."""
    bench = Bench() if bench is None else bench
    case.setUp(bench)
    try:
        yield bench
    finally:
        case.tearDown(bench)
        bench.close()


def outcome(call):
    """What a call returned or raised, as something two runs can be compared by."""
    try:
        return ('returned', repr(call()))
    except Exception as error:
        return ('raised', type(error).__name__, str(error))


@contextlib.contextmanager
def broken_log():
    """bloom_events with its file write and its guard raising on every event."""
    disk = patch.object(bloom_events, '_append', side_effect=RuntimeError('disk'))
    guard = patch.object(bloom_events, '_guard_event', side_effect=RuntimeError('guard'))
    with disk, guard:
        yield


def failing_log(name):
    """One of bloom_events' two inner steps raising on every event."""
    return patch.object(bloom_events, name, side_effect=RuntimeError(name))


def same_results(test, fixture, scenario, bench=Bench):
    """Runs `scenario(bench)` on a fresh `fixture` four times: as it is, with the log's file write
    raising, with its guard raising and with both. The same results each time. The first run wrote
    events and the last wrote none, so the patches were really in force."""
    with borrowed(fixture, bench()) as stand_in:
        plain = scenario(stand_in)
    test.assertTrue(logged())
    for patched in (failing_log('_append'), failing_log('_guard_event'), broken_log()):
        test.start_log()
        with patched, borrowed(fixture, bench()) as stand_in:
            test.assertEqual(scenario(stand_in), plain)
    test.assertEqual(logged(), [])


def command_scenario(case):
    """Every sort of command the optimizer fixture's Mac can send or turn away, and what came of
    each: what each returned or raised, what went to the runner and the command it noted."""
    o, home = case.o, case.home
    home.write('[backend]\nmodel = "a"\n')
    results = [
        outcome(lambda: o.command('b', ['--local-endpoint'], {})),
        outcome(lambda: o.command_models(['a', 'b'], [], {}, 'a+b')),
        outcome(lambda: o.command_switch(['b'], [], {}, 'b')),
        outcome(lambda: o.restart_service('guardian.keep-loaded', 'why')),
        outcome(lambda: o.command('b', ['--force'], {})),
    ]
    case.runner.side_effect = subprocess.CalledProcessError(1, ['x'])
    results.append(outcome(lambda: o.command('b', [], {})))
    case.runner.side_effect = subprocess.TimeoutExpired(['x'], 5)
    results.append(outcome(lambda: o.restart_service('test', 'why')))
    case.runner.side_effect = None
    home.enrolled()
    case.raw = test_autopilot.daemon('active', written=case.now, active=True)
    results.append(outcome(lambda: o.command('b', [], {})))
    results.append(outcome(lambda: o.restart_service('test', 'why', force=True)))
    case.raw = test_autopilot.daemon('off', version='0.9.15', enabled=False, written=case.now)
    results.append(outcome(lambda: o.restart_service('test', 'why')))
    sent = [call.args[0] for call in case.runner.call_args_list]
    noted = {k: v for k, v in o.state['providerCommand'].items() if k != 'at'}
    return repr((results, sent, noted)).replace(str(home.path), '<home>')


class CommandLogTests(Logged, unittest.TestCase):
    """darkbloom.cmd from the Optimizer's three senders of a Darkbloom command."""

    def setUp(self):
        fixture = test_autopilot.OptimizerCommandTests
        fixture.setUp(self)
        self.addCleanup(fixture.tearDown, self)
        self.start_log()
        self.raw = self.o.raw = {**self.raw, 'current_model': 'a'}
        self.home.write('[backend]\nmodel = "a"\n')

    def sent(self):
        return logged('darkbloom.cmd')

    def argvs(self):
        return [call.args[0] for call in self.runner.call_args_list]

    def test_a_start_is_one_event_with_its_model_reason_and_time(self):
        self.o.state['pending'] = {'kind': 'manual', 'model': 'b'}
        with stopwatch(optimizer, 100.0, 107.4):
            self.o.command('b', ['--local-endpoint'], {})
        self.assertEqual(
            self.sent(),
            [{'kind': 'start', 'model': 'b', 'why': 'pick', 'result': 'ok', 'seconds': 7}],
        )
        self.assertEqual(self.argvs()[0][1:], ['start', '--local-endpoint', '--model', 'b'])

    def test_the_reason_is_what_the_pending_marker_says_or_nothing(self):
        for pending, why in (
            ({'kind': 'manual'}, 'pick'),
            ({'kind': 'provider'}, 'user-start'),
            ({'kind': 'demand', 'demandKind': 'earnings'}, 'manager'),
            ({'kind': 'demand', 'demandKind': 'excursion'}, 'excursion'),
            ({'kind': 'manager-restore', 'purpose': 'recovery'}, 'recovery'),
            ({'kind': 'manual-trial-return'}, 'return-home'),
            ({'kind': 'something-new'}, None),
            (None, None),
        ):
            with self.subTest(pending=pending):
                self.o.state.pop('pending', None)
                if pending is not None:
                    self.o.state['pending'] = pending
                self.o.command('b', [], {})
                self.assertEqual(self.sent()[-1].get('why'), why)

    def test_a_set_of_models_names_none_of_them(self):
        self.o.command_models(['a', 'b'], [], {}, 'a+b')
        [event] = self.sent()
        self.assertEqual((event['kind'], event['result']), ('start', 'ok'))
        self.assertNotIn('model', event)

    def test_a_live_switch_is_its_own_kind(self):
        self.o.state['pending'] = {'kind': 'demand', 'model': 'b', 'demandKind': 'earnings'}
        with stopwatch(optimizer, 5.0, 5.2):
            self.o.command_switch(['b'], [], {}, 'b')
        self.assertEqual(
            self.sent(),
            [{'kind': 'switch', 'model': 'b', 'why': 'manager', 'result': 'ok', 'seconds': 0}],
        )
        self.assertEqual(
            self.argvs(), [[str(self.o.binary), 'switch', '--model', 'b', '--timeout', '300']]
        )

    def answer(self, code, text):
        self.runner.side_effect = lambda *args, **kwargs: subprocess.CompletedProcess(
            [], code, stdout=None, stderr=text.encode()
        )

    def test_what_darkbloom_answers_to_a_switch_is_the_result(self):
        owns = 'Error: Autopilot owns model selection. Use darkbloom autopilot models.'
        busy = 'Error: A model switch is already in progress.'
        no_identity = 'Error: No fresh live provider identity is available. Nothing was changed.'
        for text, error, result in (
            (owns, autopilot.AutopilotOwns, 'refused-autopilot'),
            (busy, autopilot.DarkbloomBusy, 'refused-busy'),
            (no_identity, optimizer.LiveSwitchUnavailable, 'refused'),
        ):
            with self.subTest(result=result):
                self.answer(64, text)
                with self.assertRaises(error):
                    self.o.command_switch(['b'], [], {}, 'b')
                self.assertEqual(
                    {k: self.sent()[-1][k] for k in ('kind', 'result')},
                    {'kind': 'switch', 'result': result},
                )

    def test_a_switch_that_needs_two_tries_is_one_event(self):
        self.answer(64, 'Error: Model-switch drain deadline expired. Admission remains closed.')
        with self.assertRaises(subprocess.CalledProcessError):
            self.o.command_switch(['b'], [], {}, 'b')
        self.assertEqual(len(self.argvs()), 2)
        [event] = self.sent()
        self.assertEqual((event['kind'], event['result']), ('switch', 'failed'))

    def test_a_restart_names_who_asked_for_it_and_the_model(self):
        for who, why in (
            ('provider.start', 'user-start'),
            ('darkbloom.signin', 'setup'),
            ('guardian.keep-loaded', 'idle'),
            ('stall.restart', 'stall'),
            ('manual.set-recover', 'recovery'),
            ('model-slots', 'user-restart'),
            ('optimizer.restore', 'recovery'),
            ('optimizer.demand', 'manager'),
            ('nobody.knows', None),
        ):
            with self.subTest(who=who):
                with stopwatch(optimizer, 10.0, 12.6):
                    self.o.restart_service(who, 'any words')
                want = {'kind': 'restart', 'model': 'a', 'result': 'ok', 'seconds': 3}
                self.assertEqual(self.sent()[-1], {**want, **({'why': why} if why else {})})

    def test_a_force_restart_is_the_persons_or_bloomgauges_own(self):
        self.home.enrolled()
        self.raw = {**self.raw, **test_autopilot.daemon('active', written=self.now, active=True)}
        drain = 'automatic force restart: the drain timed out and one request ran 21 min'
        runaway = 'automatic force restart: work in flight and no request finished for 31 min'
        for who, text, why in (
            ('person', 'force restart of a request that may be stuck', 'user-force'),
            ('bloomgauge', drain, 'drain-timeout-20min'),
            ('bloomgauge', runaway, 'no-finish-30min'),
            ('bloomgauge', 'something else', None),
        ):
            with self.subTest(who=who, why=text):
                self.o.restart_service(who, text, force=True)
                event = self.sent()[-1]
                self.assertEqual((event['kind'], event.get('why')), ('restart-force', why))
        self.assertEqual(self.argvs(), [[str(self.o.binary), 'restart', '--force']] * 4)

    def test_a_command_turned_away_before_it_is_sent_has_no_time(self):
        with stopwatch(optimizer, 1.0, 1.1), self.assertRaises(ValueError):
            self.o.command('b', ['--force'], {})
        self.home.enrolled()
        self.raw = test_autopilot.daemon('shadow', observe_only=True, written=self.now)
        with stopwatch(optimizer, 1.0, 1.1), self.assertRaises(autopilot.AutopilotOwns):
            self.o.command('b', [], {})
        self.raw = test_autopilot.daemon('off', version='0.9.15', enabled=False, written=self.now)
        with stopwatch(optimizer, 1.0, 1.1), self.assertRaises(autopilot.DarkbloomCantTakeCommands):
            self.o.restart_service('provider.start', 'why')
        self.assertEqual(
            self.sent(),
            [
                {'kind': 'start', 'model': 'b', 'result': 'refused', 'seconds': 0},
                {'kind': 'start', 'model': 'b', 'result': 'refused-autopilot', 'seconds': 0},
                {
                    'kind': 'restart',
                    'model': 'a',
                    'why': 'user-start',
                    'result': 'refused-version',
                    'seconds': 0,
                },
            ],
        )
        self.assertEqual(self.argvs(), [])

    def test_a_command_that_fails_or_times_out_says_so_and_raises_as_before(self):
        for error, result in (
            (subprocess.CalledProcessError(1, ['x'], stderr='Error: a path /Users/x'), 'failed'),
            (subprocess.TimeoutExpired(['x'], 5), 'timeout'),
        ):
            with self.subTest(result=result):
                self.runner.side_effect = error
                with self.assertRaises(type(error)) as caught:
                    self.o.command('b', [], {})
                self.assertIs(caught.exception, error)
                self.assertEqual(self.sent()[-1]['result'], result)

    def test_what_darkbloom_refuses_after_the_send_is_a_refusal(self):
        for stderr, error, result in (
            (test_autopilot.ENROLLED_ERROR, autopilot.AutopilotOwns, 'refused-autopilot'),
            (
                test_autopilot.DRAIN_ERROR.encode(),
                autopilot.DarkbloomCantTakeCommands,
                'refused-version',
            ),
        ):
            with self.subTest(result=result):
                self.runner.side_effect = subprocess.CalledProcessError(64, ['x'], stderr=stderr)
                with self.assertRaises(error):
                    self.o.command('b', [], {})
                self.assertEqual(self.sent()[-1]['result'], result)

    def test_a_log_that_raises_changes_nothing_a_command_does(self):
        same_results(self, test_autopilot.OptimizerCommandTests, command_scenario)


class ForceBench(Bench):
    """A bench that can spell and tick like test_serving_now.ForceCase."""

    spell = test_serving_now.ForceCase.spell
    tick = test_serving_now.ForceCase.tick


def force_scenario(case):
    """auto_force_tick on a drain that timed out, minute by minute: too early, turned away by an
    Autopilot command (twice), sent, and not again. What each tick returned and left in
    auto_force, and what restart_service was asked, in seconds from the start."""
    o, start = case.o, case.now - 25 * 60
    refusing = {'commandRunning': True, 'phase': 'active'}
    found = []
    for minute, state in ((0, {}), (16, {}), (21, refusing), (21, refusing), (22, {}), (23, {})):
        o.autopilot_state = Mock(return_value=state)
        now = start + minute * 60
        raw = test_serving_now.daemon(
            now, lifecycle=test_serving_now.TIMED_OUT, current_model='a'
        )
        o.serving_now.observe(raw, {test_serving_now.PID: 95.0}, now)
        sent = case.tick(raw, now=now)
        auto = {k: v - start for k, v in (o.auto_force or {}).items()}
        found.append((minute, sent, auto, o.restart_service.call_count))
    return found, [(c.args[:2], c.kwargs['force']) for c in o.restart_service.call_args_list]


class AutoForceLogTests(Logged, test_serving_now.ForceCase):
    """request.watch and the automatic force restart's darkbloom.cmd, on auto_force_tick's own
    fixture (test_serving_now.ForceCase)."""

    def setUp(self):
        super().setUp()
        self.start_log()

    def watched(self):
        return logged('request.watch')

    def sent(self):
        return logged('darkbloom.cmd')

    def later(self, seconds, lifecycle=test_serving_now.TIMED_OUT, **extra):
        """Both clocks `seconds` on, then a Guardian tick on a reading of Darkbloom."""
        self.clock.now += seconds
        self.now += seconds
        raw = test_serving_now.daemon(self.now, lifecycle=lifecycle, **extra)
        self.o.serving_now.observe(raw, {test_serving_now.PID: 95.0}, self.now)
        return self.tick(raw)

    def test_a_request_in_flight_is_watched(self):
        self.tick(self.spell(12, current_model='a'))
        self.assertEqual(
            self.watched(),
            [{'model': 'a', 'oldest': 720, 'gpu': 95, 'finished': 0, 'admission': 'closed'}],
        )

    def test_the_busiest_model_is_the_one_named_with_its_queue(self):
        busy = {'capacity': {'model_activity': [
            {'state': 'running', 'model': 'a', 'running': 1, 'waiting': 0},
            {'state': 'running', 'model': 'b', 'running': 3, 'waiting': 2},
        ]}}  # fmt: skip
        self.tick(self.spell(12, current_model='a', **busy))
        [event] = self.watched()
        self.assertEqual((event['model'], event['running'], event['waiting']), ('b', 3, 2))

    def test_the_requests_that_finished_since_it_began_are_counted(self):
        start = self.now - 12 * 60

        def raw(at):
            served = 7 + (at - start) // 300  # one finishes every five minutes
            return test_serving_now.daemon(
                at, served=served, lifecycle=test_serving_now.TIMED_OUT, current_model='a'
            )

        run, gpu = self.o.serving_now, {test_serving_now.PID: 95.0}
        test_serving_now.run(run, start, 12 * 60, raw=raw, gpu=gpu, step=15)
        self.tick(raw(self.now))
        [event] = self.watched()
        self.assertEqual((event['finished'], event['oldest']), (2, 720))

    def test_it_says_when_admission_is_open_or_draining(self):
        for lifecycle, word in (
            (test_serving_now.OPEN, 'open'),
            ({'outcome': 'draining', 'remaining': 1}, 'draining'),
        ):
            with self.subTest(admission=word):
                self.start_log()
                self.o.serving_now.reset(None)
                self.tick(self.spell(5, lifecycle=lifecycle, current_model='a'))
                self.assertEqual([e['admission'] for e in self.watched()], [word])

    def test_every_five_minutes_and_not_between(self):
        self.tick(self.spell(5, current_model='a'))
        self.later(60, current_model='a')
        self.later(239, current_model='a')
        self.assertEqual([e['oldest'] for e in self.watched()], [300])
        self.later(1, current_model='a')
        self.later(299, current_model='a')
        self.assertEqual([e['oldest'] for e in self.watched()], [300, 600])

    def test_nothing_is_watched_while_no_request_is_in_flight(self):
        raw = self.spell(12, active=False, current_model='a')
        self.tick(raw)
        self.assertEqual(self.watched(), [])

    def test_the_force_restart_goes_down_in_the_log_with_its_reason(self):
        del self.o.restart_service
        done = subprocess.CompletedProcess([], 0, stdout=None, stderr=b'')
        self.o.runner = Mock(return_value=done)
        with stopwatch(optimizer, 30.0, 33.2):
            self.assertTrue(self.tick(self.spell(21, current_model='a')))
        self.assertEqual(
            self.sent(),
            [{
                'kind': 'restart-force', 'model': 'a', 'why': 'drain-timeout-20min',
                'result': 'ok', 'seconds': 3,
            }],
        )  # fmt: skip
        self.assertEqual(self.o.runner.call_args.args[0][1:], ['restart', '--force'])

    def test_a_runaway_is_restarted_for_its_own_reasons(self):
        del self.o.restart_service
        done = subprocess.CompletedProcess([], 0, stdout=None, stderr=b'')
        self.o.runner = Mock(return_value=done)
        open_spell = {
            'lifecycle': test_serving_now.OPEN, 'model_switch': test_serving_now.SWITCHED,
        }  # fmt: skip
        for model, minutes, why in (
            (fake_darkbloom.QWEN, 31, 'no-finish-30min'),
            (fake_darkbloom.GEMMA, 21, 'runaway-gemma-20min'),
        ):
            with self.subTest(model=model):
                self.start_log()
                self.o.serving_now.reset(None)
                self.o.auto_force_sent = 0
                self.o.auto_force_sent_for = None
                self.assertTrue(self.tick(self.spell(minutes, current_model=model, **open_spell)))
                self.assertEqual(
                    [(e['kind'], e['model'], e['why'], e['result']) for e in self.sent()],
                    [('restart-force', model, why, 'ok')],
                )

    def test_a_restart_turned_away_by_autopilot_is_noted_once_in_five_minutes(self):
        self.o.autopilot_state = Mock(return_value={'commandRunning': True, 'phase': 'active'})
        self.assertFalse(self.tick(self.spell(21, current_model='a')))
        self.assertFalse(self.later(60, current_model='a'))
        want = {
            'kind': 'restart-force', 'model': 'a', 'why': 'drain-timeout-20min',
            'result': 'refused-autopilot', 'seconds': 0,
        }  # fmt: skip
        self.assertEqual(self.sent(), [want])
        self.assertFalse(self.later(240, current_model='a'))
        self.assertEqual(self.sent(), [want, want])
        self.o.restart_service.assert_not_called()

    def test_a_runaway_that_autopilot_turns_away_names_its_limit(self):
        self.o.autopilot_state = Mock(return_value={'cantTakeCommands': True, 'version': '0.9.15'})
        open_spell = {
            'lifecycle': test_serving_now.OPEN, 'model_switch': test_serving_now.SWITCHED,
        }  # fmt: skip
        spell = self.spell(21, current_model=fake_darkbloom.GEMMA, **open_spell)
        self.assertFalse(self.tick(spell))
        [event] = self.sent()
        want = ('runaway-gemma-20min', 'refused-version')
        self.assertEqual((event['why'], event['result']), want)

    def test_a_log_that_raises_changes_nothing_auto_force_does(self):
        same_results(self, test_serving_now.ForceCase, force_scenario, ForceBench)


class ProviderMethods:
    """What test_provider_control.ProviderTests gives its tests, for a fixture built on a bench."""

    write_plist = test_provider_control.ProviderTests.write_plist
    run_cli = test_provider_control.ProviderTests.run_cli
    payload = test_provider_control.ProviderTests.payload
    dispatch = test_provider_control.ProviderTests.dispatch
    provider_calls = test_provider_control.ProviderTests.provider_calls


class ProviderBench(ProviderMethods, Bench):
    pass


AUTOPILOT_RUNNING = {'commandRunning': True, 'phase': 'active'}
OLD_VERSION = {'cantTakeCommands': True, 'version': '0.9.15'}


def provider_scenario(case):
    """The model controls as the phone sends them: Stop, Start, a Stop the CLI fails, and all three
    turned away by Autopilot or an old version. What each answered, what went to the CLI and
    the Manager's mode in the end."""
    o, answers, cli = case.o, [], case.run_cli

    def send(action, source='phone'):
        try:
            result = case.dispatch(case.payload(action), source)
            answers.append((action, result['status'], result['detail']))
        except Exception as error:
            answers.append((action, type(error).__name__, str(error)))

    def refuse(args, **kwargs):
        if args[1] == 'stop':
            raise subprocess.CalledProcessError(1, args, stderr=b'refused')
        return cli(args, **kwargs)

    o.state['mode'] = 'demand'
    send('provider-stop')
    send('provider-start')
    o.runner.side_effect = refuse
    send('provider-stop')
    o.runner.side_effect = cli
    for state in (AUTOPILOT_RUNNING, OLD_VERSION):
        o.autopilot_state = Mock(return_value=state)
        send('provider-stop')
        send('provider-start')
        send('provider-endpoint', 'mac')
    return answers, [argv[1:] for argv in case.provider_calls()], o.state['mode']


class ProviderLogTests(ProviderMethods, Logged, unittest.TestCase):
    """darkbloom.cmd from the model controls' own commands: the Stop they send, and every command
    they turn away. (Start goes through the optimizer's logged commands.)"""

    def setUp(self):
        fixture = test_provider_control.ProviderTests
        fixture.setUp(self)
        self.addCleanup(fixture.tearDown, self)
        self.start_log()

    def sent(self):
        return logged('darkbloom.cmd')

    def refused(self, action, state, source='phone', **kwargs):
        self.o.autopilot_state = Mock(return_value=state)
        with self.assertRaises(autopilot.REFUSED):
            self.p.action(self.payload(action), source, **kwargs)

    def test_a_stop_is_one_event_with_its_model_and_time(self):
        self.o.state['mode'] = 'demand'
        with stopwatch(provider_control, 40.0, 42.6):
            result = self.dispatch(self.payload('provider-stop'))
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(
            self.sent(),
            [{'kind': 'stop', 'model': 'a', 'why': 'user-stop', 'result': 'ok', 'seconds': 3}],
        )

    def test_a_start_is_the_optimizers_event_with_the_persons_reason(self):
        self.process.return_value = False
        self.o.service_disabled.return_value = True
        self.o.live['provider']['online'] = False
        self.assertEqual(self.dispatch(self.payload('provider-start'))['status'], 'completed')
        [event] = self.sent()
        self.assertEqual(
            (event['kind'], event['model'], event['why'], event['result']),
            ('start', 'a', 'user-start', 'ok'),
        )

    def test_a_stop_that_fails_says_so_and_still_fails(self):
        def fail(args, **kwargs):
            if args[1] == 'stop':
                raise subprocess.CalledProcessError(1, args, stderr=b'boom')
            return self.run_cli(args, **kwargs)

        self.o.runner.side_effect = fail
        self.assertEqual(self.dispatch(self.payload('provider-stop'))['status'], 'failed')
        [event] = self.sent()
        self.assertEqual((event['kind'], event['result']), ('stop', 'failed'))

    def test_a_command_turned_away_before_it_is_sent_has_no_time(self):
        for action, source, kind, why in (
            ('provider-stop', 'phone', 'stop', 'user-stop'),
            ('provider-start', 'phone', 'start', 'user-start'),
            ('provider-endpoint', 'mac', 'start', 'setup'),
        ):
            with self.subTest(action=action):
                self.start_log()
                self.refused(action, AUTOPILOT_RUNNING, source)
                self.assertEqual(
                    self.sent(),
                    [{'kind': kind, 'why': why, 'result': 'refused-autopilot', 'seconds': 0}],
                )
        self.assertEqual(self.provider_calls(), [])

    def test_an_old_darkbloom_is_a_refusal_of_its_own(self):
        self.refused('provider-start', OLD_VERSION)
        self.assertEqual([e['result'] for e in self.sent()], ['refused-version'])

    def test_a_start_the_manager_asked_for_is_the_persons_on(self):
        self.refused('provider-start', AUTOPILOT_RUNNING, automatic_id='request')
        self.assertEqual([e['why'] for e in self.sent()], ['user-on'])

    def test_a_log_that_raises_changes_nothing_the_model_controls_do(self):
        same_results(self, test_provider_control.ProviderTests, provider_scenario, ProviderBench)


class AutopilotViewMethods:
    """What test_autopilot_view.AutopilotViewTests gives its tests, for a fixture built on a
    bench, and Darkbloom's side of Join."""

    write = test_autopilot_view.AutopilotViewTests.write
    rows = test_autopilot_view.AutopilotViewTests.rows
    disable = test_autopilot_view.AutopilotViewTests.disable
    settle = test_autopilot_view.AutopilotViewTests.settle
    leave = test_autopilot_view.AutopilotViewTests.leave
    not_enrolled = test_autopilot_view.AutopilotViewTests.not_enrolled
    join = test_autopilot_view.AutopilotViewTests.join
    long_request = test_autopilot_view.AutopilotViewTests.long_request

    def enroll(self):
        """What `darkbloom start --autopilot` does: the settings gain a revision and the daemon
        runs with Autopilot."""

        def effect():
            self.config.write_text(test_autopilot_view.toml(revision='rev-9'))
            self.write(phase='shadow')

        return effect


class AutopilotViewBench(AutopilotViewMethods, Bench):
    pass


def slow_darkbloom():
    raise subprocess.TimeoutExpired('darkbloom', 30)


def autopilot_view_scenario(case):
    """Turn off and Join as the Mac and the phone send them, with the requests Autopilot's view
    turns away, a command that fails and one that never answers. What each answered or raised,
    what went to the runner and the journal's rows."""
    answers, requests = [], iter(range(1, 99))

    def ask(action, source='mac'):
        request = '%08x-0000-4000-8000-000000000000' % next(requests)
        try:
            case.view.action({'action': action, 'requestId': request}, source)
        except Exception as error:
            answers.append((action, type(error).__name__, str(error)))
        else:
            done = case.settle()
            answers.append((action, done['status'], done['detail']))

    case.write()
    case.runner.effect = case.leave()
    ask('disable')
    ask('disable')
    ask('enable', 'browser')
    case.runner.effect = case.enroll()
    ask('enable', 'phone')
    ask('enable')
    case.runner.code = 1
    ask('disable')
    case.runner.code, case.runner.effect = 0, slow_darkbloom
    ask('disable')
    case.not_enrolled(version='0.9.15')
    ask('enable')
    case.not_enrolled()
    case.o.state['pending'] = {'kind': 'manager', 'model': 'gemma'}
    ask('enable')
    case.o.state = {}
    ask('enable')
    case.runner.effect, case.runner.code = None, 1
    case.runner.stderr = b'Error: something new\n'
    ask('enable')
    calls = [argv[1:] for argv in case.runner.calls]
    return repr((answers, calls, case.rows())).replace(str(case.home), '<home>')


class AutopilotViewLogTests(AutopilotViewMethods, Logged, unittest.TestCase):
    """darkbloom.cmd from Turn off and Join Darkbloom Autopilot: the commands they send, how each
    ended, and every one they turn away."""

    def setUp(self):
        fixture = test_autopilot_view.AutopilotViewTests
        fixture.setUp(self)
        self.addCleanup(fixture.tearDown, self)
        self.start_log()

    def sent(self):
        return logged('darkbloom.cmd')

    def away(self, call, *args, **kwargs):
        """The one event a call logged by being refused, which also left the log empty."""
        with self.assertRaises((autopilot_view.Refused, manager.Busy)):
            call(*args, **kwargs)
        self.assertEqual(self.runner.calls, [])
        [event] = self.sent()
        self.start_log()
        return event

    def test_turning_off_is_one_event_with_its_reason_and_time(self):
        self.write()
        self.runner.effect = self.leave()
        with stopwatch(autopilot_view, 100.0, 102.7):
            self.disable()
            self.assertEqual(self.settle()['status'], 'done')
        self.assertEqual(
            self.sent(),
            [{'kind': 'autopilot-off', 'why': 'user-off', 'result': 'ok', 'seconds': 3}],
        )

    def test_a_turn_off_that_fails_or_never_answers_says_so(self):
        self.write()
        self.runner.code = 1
        self.disable()
        self.assertEqual(self.settle()['status'], 'failed')
        self.runner.code, self.runner.effect = 0, slow_darkbloom
        self.disable(test_autopilot_view.OTHER)
        self.assertEqual(self.settle()['status'], 'unconfirmed')
        self.assertEqual([e['result'] for e in self.sent()], ['failed', 'timeout'])
        self.assertEqual({e['kind'] for e in self.sent()}, {'autopilot-off'})

    def test_a_turn_off_that_loses_the_command_lock_is_busy_and_has_no_time(self):
        self.write()
        self.o.command_lock = Mock(**{'locked.return_value': False, 'acquire.return_value': False})
        self.disable()
        self.assertEqual(self.settle()['status'], 'failed')
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(
            self.sent(),
            [{'kind': 'autopilot-off', 'why': 'user-off', 'result': 'busy', 'seconds': 0}],
        )

    def test_a_join_is_one_event_with_the_one_model_it_keeps(self):
        self.not_enrolled()
        self.runner.effect = self.enroll()
        with stopwatch(autopilot_view, 5.0, 8.4):
            self.join()
            self.assertEqual(self.settle()['status'], 'done')
        self.assertEqual(
            self.sent(),
            [{'kind': 'autopilot-on', 'model': 'gemma-4-26b-qat-4bit', 'why': 'user-on',
              'result': 'ok', 'seconds': 3}],
        )  # fmt: skip

    def test_a_join_of_several_models_names_none_of_them(self):
        pair = test_autopilot_view.toml(enabled=False, revision='').replace(
            'model = "gemma-4-26b-qat-4bit"\n',
            'model = "gemma-4-26b-qat-4bit"\n'
            'enabled_models = ["gemma-4-26b-qat-4bit", "qwen3.5-27b-8bit"]\n',
        )
        self.config.write_text(pair)
        self.write(phase='off', enabled=False)
        self.runner.effect = self.enroll()
        self.join()
        self.assertEqual(self.settle()['status'], 'done')
        self.assertIn('qwen3.5-27b-8bit', self.runner.calls[0])
        [event] = self.sent()
        self.assertEqual((event['kind'], event['result']), ('autopilot-on', 'ok'))
        self.assertNotIn('model', event)

    def test_a_join_that_fails_or_never_answers_says_so(self):
        self.not_enrolled()
        self.runner.code = 1
        self.join()
        self.assertEqual(self.settle()['status'], 'failed')
        self.runner.code, self.runner.effect = 0, slow_darkbloom
        self.join(test_autopilot_view.OTHER)
        self.assertEqual(self.settle()['status'], 'unconfirmed')
        self.assertEqual([e['result'] for e in self.sent()], ['failed', 'timeout'])
        self.assertEqual({e['why'] for e in self.sent()}, {'user-on'})

    def test_a_turn_off_with_nothing_to_turn_off_is_refused(self):
        self.write(phase='off', enabled=False)
        self.config.write_text(test_autopilot_view.toml(enabled=False))
        self.assertEqual(
            self.away(self.disable),
            {'kind': 'autopilot-off', 'why': 'user-off', 'result': 'refused', 'seconds': 0},
        )

    def test_a_request_from_anywhere_but_the_mac_or_phone_is_refused(self):
        self.write()
        self.assertEqual(self.away(self.disable, source='browser')['result'], 'refused')
        self.not_enrolled()
        event = self.away(self.join, source='browser')
        self.assertEqual(
            (event['kind'], event['why'], event['result']), ('autopilot-on', 'user-on', 'refused')
        )

    def test_a_darkbloom_too_old_to_join_is_a_refusal_of_its_own(self):
        for version in ('0.9.15', '0.9.13'):
            with self.subTest(version=version):
                self.not_enrolled(version=version)
                self.assertEqual(self.away(self.join)['result'], 'refused-version')

    def test_a_join_when_autopilot_is_already_on_is_refused(self):
        self.write()
        self.assertEqual(self.away(self.join)['result'], 'refused')

    def test_a_mac_busy_with_another_command_is_busy(self):
        self.not_enrolled()
        self.o.state['pending'] = {'kind': 'manager', 'model': 'gemma'}
        self.assertEqual(self.away(self.join)['result'], 'busy')
        self.o.state = {}
        with self.o.command_lock:
            self.assertEqual(self.away(self.join, test_autopilot_view.OTHER)['result'], 'busy')
        self.o.updating = 'Darkbloom is updating itself.'
        event = self.away(self.join, test_autopilot_view.OTHER)
        self.assertEqual((event['kind'], event['result']), ('autopilot-on', 'busy'))
        self.write()
        self.config.write_text(test_autopilot_view.toml())
        self.o.state['pending'] = {'kind': 'manager', 'model': 'gemma'}
        event = self.away(self.disable)
        self.assertEqual((event['kind'], event['result']), ('autopilot-off', 'busy'))

    def test_a_request_that_is_no_command_is_not_logged(self):
        self.not_enrolled()
        request = test_autopilot_view.REQUEST
        for data in ('join', {'action': 'bogus', 'requestId': request},
                     {'action': 'cancel', 'requestId': request}):  # fmt: skip
            with self.subTest(data=data), self.assertRaises(autopilot_view.Refused):
                self.view.action(data, 'mac')
        self.assertEqual(self.sent(), [])

    def test_a_join_given_up_on_after_a_long_wait_is_busy(self):
        self.not_enrolled()
        self.long_request(self.now - 400)

        def give_up(seconds):
            self.now += 5 * 60  # the request shows progress all the while
            self.o.raw['written_at'] = self.now
            return False

        self.o.stop.wait = give_up
        self.join()
        self.assertEqual(self.settle()['detail'], autopilot_view.JOIN_WAIT_GAVE_UP)
        self.assertEqual(
            self.sent(),
            [{'kind': 'autopilot-on', 'why': 'user-on', 'result': 'busy', 'seconds': 0}],
        )
        self.assertEqual(self.runner.calls, [])

    def test_a_cancelled_join_is_cancelled(self):
        self.not_enrolled()
        self.long_request(self.now - 400)

        def cancel(seconds):
            request = {'action': 'cancel', 'requestId': test_autopilot_view.REQUEST}
            self.view.action(request, 'phone')
            return False

        self.o.stop.wait = cancel
        self.join()
        self.assertEqual(self.settle()['status'], 'cancelled')
        self.assertEqual([e['result'] for e in self.sent()], ['cancelled'])
        self.assertEqual(self.runner.calls, [])

    def test_a_join_that_found_the_mac_on_autopilot_already_is_skipped(self):
        self.not_enrolled()
        self.long_request(self.now - 400)

        def joined_meanwhile(seconds):
            self.config.write_text(test_autopilot_view.toml())
            self.write()
            self.o.busy = False
            return False

        self.o.stop.wait = joined_meanwhile
        self.join()
        self.assertEqual(self.settle()['detail'], autopilot_view.ALREADY_ENROLLED)
        self.assertEqual([e['result'] for e in self.sent()], ['skipped'])
        self.assertEqual(self.runner.calls, [])

    def test_a_join_with_no_model_left_to_keep_is_refused(self):
        self.not_enrolled()
        self.long_request(self.now - 400)

        def emptied(seconds):
            saved = test_autopilot_view.toml(enabled=False, revision='')
            self.config.write_text(saved.replace('model = "gemma-4-26b-qat-4bit"\n', ''))
            self.write(phase='off', enabled=False, resident=())
            self.o.busy = False
            return False

        self.o.stop.wait = emptied
        self.join()
        self.assertEqual(self.settle()['detail'], autopilot_view.NO_MODEL)
        self.assertEqual([e['result'] for e in self.sent()], ['refused'])
        self.assertEqual(self.runner.calls, [])

    def test_a_log_that_raises_changes_nothing_turn_off_and_join_do(self):
        same_results(
            self, test_autopilot_view.AutopilotViewTests, autopilot_view_scenario,
            AutopilotViewBench,
        )  # fmt: skip


def mode_scenario(case):
    """The Manager started from the phone, ticked, paused and ticked again, then started from the
    Mac and run through the pause for a reason of its own: the mode and status after each step
    and every command that went to the runner."""
    o = case.o
    o.snapshot.return_value.update(controlError=None, identityVerified=True)
    seen = []

    def tick():
        o.tick(case.now)
        seen.append((o.state['mode'], o.status))

    tick()
    started = {'action': 'start', 'mode': 'demand', 'models': ['a', 'b']}
    o.control_action({**started, 'expectedControl': o.control_version()}, 'phone')
    tick()
    o.control_action({'action': 'pause', 'expectedControl': o.control_version()}, 'phone')
    tick()
    o.action({**started, 'models': ['b', 'a']})
    tick()
    o.pause_internal('Paused for a reason of its own.')
    tick()
    o.trial_then_manager_now({'model': 'b'}, case.now, 'time is up', 'acct', o.live['device'])
    tick()
    return repr((seen, [call.args[0] for call in o.runner.call_args_list]))


class ModeLogTests(Logged, unittest.TestCase):
    """mode.change from the Optimizer's tick, with the reason the hint before each mode write
    gives. A tick later than the write is what notices it, so each test ticks after the action."""

    def setUp(self):
        fixture = test_optimizer.ControllerTests
        fixture.setUp(self)
        self.addCleanup(fixture.tearDown, self)
        self.start_log()
        self.o.snapshot.return_value.update(controlError=None, identityVerified=True)
        self.o.tick(self.now)  # the first tick only notes the mode
        self.assertEqual(logged('mode.change'), [])

    manual_payload = test_optimizer.ControllerTests.manual_payload

    def changes(self):
        return logged('mode.change')

    def phone(self, action):
        payload = {'action': action, 'expectedControl': self.o.control_version()}
        if action == 'start':
            payload.update(mode='demand', models=['a', 'b'])
        self.o.control_action(payload, 'phone')

    def test_the_first_tick_and_the_ticks_after_it_with_the_same_mode_note_nothing(self):
        self.o.tick(self.now)
        self.o.tick(self.now)
        self.assertEqual(self.changes(), [])

    def test_the_phone_turning_the_manager_on_and_off_says_why(self):
        self.phone('start')
        self.o.tick(self.now)
        self.assertEqual(self.changes(), [{'from': 'off', 'to': 'on', 'why': 'user-on'}])
        self.phone('pause')
        self.o.tick(self.now)
        self.assertEqual(self.changes()[1:], [{'from': 'on', 'to': 'off', 'why': 'user-off'}])

    def test_the_mac_turning_the_manager_on_and_off_says_why(self):
        self.o.action({'action': 'start', 'mode': 'demand', 'models': ['b', 'a']})
        self.o.tick(self.now)
        self.assertEqual(self.changes(), [{'from': 'off', 'to': 'on', 'why': 'user-on'}])
        self.o.action({'action': 'pause'})
        self.o.tick(self.now)
        self.assertEqual(self.changes()[1:], [{'from': 'on', 'to': 'off', 'why': 'user-off'}])

    def test_a_change_nobody_gave_a_reason_for_has_none(self):
        self.o.state['mode'] = 'demand'
        self.o.tick(self.now)
        self.o.state['mode'] = 'observe'
        self.o.tick(self.now)
        self.assertEqual(self.changes(), [{'from': 'off', 'to': 'on'}, {'from': 'on', 'to': 'off'}])

    def test_the_manager_pausing_itself_is_blocked(self):
        self.phone('start')
        self.o.tick(self.now)
        self.o.pause_internal('Paused for a reason of its own.')
        self.o.tick(self.now)
        self.assertEqual(self.changes()[1:], [{'from': 'on', 'to': 'off', 'why': 'blocked'}])

    def test_a_pick_while_the_manager_is_on_turns_it_off_for_the_pick(self):
        self.phone('start')
        self.o.tick(self.now)
        self.o.manual_action(self.manual_payload(), 'phone')
        self.o.tick(self.now)
        self.assertEqual(self.changes()[1:], [{'from': 'on', 'to': 'off', 'why': 'pick'}])

    def test_a_pick_with_the_manager_off_leaves_no_reason_for_a_later_change(self):
        self.o.manual_action(self.manual_payload(), 'phone')  # nothing to turn off
        self.o.tick(self.now)
        self.o.state['mode'] = 'demand'  # some other change, with nothing said about it
        self.o.tick(self.now)
        self.assertEqual(self.changes(), [{'from': 'off', 'to': 'on'}])

    def end_trial(self, at_the_lock):
        """manual_trial_tick for a trial you ended: the settings copy it works from says the
        Manager is off, and the state itself says `at_the_lock` by the time the return is queued."""
        trial = {'model': 'b', 'from': 'a', 'hours': 1, 'startedAt': 1.0, 'until': 2.0, 'ended': True}
        self.o.state.update(expectedModel='b', manualTrial=trial)
        settings = {**copy.deepcopy(self.o.state), 'mode': 'observe'}
        self.o.state['mode'] = at_the_lock
        with patch.object(self.o, 'candidates', return_value=[{'id': 'a', 'available': True}]):
            return self.o.manual_trial_tick(self.now, settings, self.o.live)

    def test_a_trial_return_with_the_manager_off_leaves_no_reason_for_a_later_change(self):
        self.assertTrue(self.end_trial('observe'))  # the Manager is off already: nothing flips
        bloom_events.note_mode(self.o.state['mode'])
        self.o.state['mode'] = 'demand'  # some other change, with nothing said about it
        bloom_events.note_mode(self.o.state['mode'])
        self.assertEqual(self.changes(), [{'from': 'off', 'to': 'on'}])

    def test_a_trial_return_that_turns_the_manager_off_says_why(self):
        self.o.state['mode'] = 'demand'
        bloom_events.note_mode(self.o.state['mode'])
        self.assertTrue(self.end_trial('demand'))  # the Manager came on after the tick took its copy
        bloom_events.note_mode(self.o.state['mode'])
        self.assertEqual(
            self.changes(),
            [{'from': 'off', 'to': 'on'}, {'from': 'on', 'to': 'off', 'why': 'return-home'}],
        )

    def test_the_end_of_a_trial_hands_the_mac_back_to_the_manager(self):
        self.o.trial_then_manager_now({'model': 'b'}, self.now, 'time is up', 'acct', 'dev')
        self.o.tick(self.now)
        self.assertEqual(self.changes(), [{'from': 'off', 'to': 'on', 'why': 'recovery'}])

    def test_a_pin_made_manual_when_the_app_starts_is_a_startup_change(self):
        policy = {**self.o.state['demandPolicy'], 'managerStrategy': 1}
        self.o.state.update(mode='demand', demandPolicy=policy)
        self.o.tick(self.now)
        home = {'model': 'a', 'source': 'manual', 'at': 1, 'failures': 0}
        self.o.state['manager'] = {'home': home}
        self.o.state.pop('modesRevision', None)
        self.assertTrue(self.o.pin_to_manual(self.now))
        self.o.tick(self.now)
        self.assertEqual(self.changes()[1:], [{'from': 'on', 'to': 'off', 'why': 'startup'}])

    def test_a_reason_is_for_the_next_change_only(self):
        self.phone('start')
        self.o.tick(self.now)
        self.o.state['mode'] = 'observe'
        self.o.tick(self.now)
        self.assertEqual([c.get('why') for c in self.changes()], ['user-on', None])

    def test_an_update_holding_the_tick_does_not_hold_back_the_mode(self):
        self.o.update_guard.active = Mock(return_value=True)
        self.o.state['mode'] = 'demand'
        self.o.tick(self.now)
        self.assertEqual(self.changes(), [{'from': 'off', 'to': 'on'}])

    def test_a_log_that_raises_changes_nothing_the_mode_changes_do(self):
        same_results(self, test_optimizer.ControllerTests, mode_scenario)


class MacLogTests(Logged, test_mode_confirm.ConfirmHarness):
    """mode.change on a whole fake Mac (fake_darkbloom), under the clock the Mac runs on: the end of
    a timed run, which hands the Mac back to the Manager once its way home has landed."""

    def mac(self, **spec):
        self.start_log()  # whatever the launch logs goes to a folder of its own
        mac = super().mac(**spec)
        self.fresh(mac)
        return mac

    def fresh(self, mac):
        """An empty log on the Mac's own clock (a hint runs out and a minute passes as they do in
        the app), with the Manager's mode now as the one to compare against."""
        self.clock = mac.clock.time
        self.start_log()
        bloom_events.note_mode(self.state(mac)['mode'])

    def timed_run(self, mac, then):
        """A one-hour run of Qwen, ending in `then`, is under way and its clock is running."""
        qwen = fake_darkbloom.QWEN
        body = self.body(mac, 'manual', models=[qwen], runFor=1, then=then)
        self.assertIsNone(self.send(mac, body))
        hold = test_switch_ux.HOLD_SECONDS
        self.assertTrue(mac.run(hold, until=lambda: self.trial_runs(mac, qwen)))
        return self.state(mac)['manualTrial']

    def test_the_end_of_a_timed_run_that_goes_back_to_the_manager_says_recovery(self):
        mac = self.mac()
        self.manager_on(mac)
        home = self.serving(mac)[0]
        self.assertIsNone(self.send(mac, self.body(mac, 'manager', home=home)))
        trial = self.timed_run(mac, 'manager')
        self.fresh(mac)  # the end of the run alone
        mac.run(trial['until'] - mac.clock.now + 30)
        hold = test_switch_ux.HOLD_SECONDS
        self.assertTrue(mac.run(hold + 120, until=lambda: self.state(mac)['mode'] == 'demand'))
        mac.run(60)
        self.assertEqual(logged('mode.change'), [{'from': 'off', 'to': 'on', 'why': 'recovery'}])
        self.assertEqual(self.serving(mac), [home])
        self.assertEqual(mac.errors, [])


class ServiceLogTests(Logged, unittest.TestCase):
    """service.state from the tick: Darkbloom's admission and model, noted when they change."""

    def setUp(self):
        fixture = test_optimizer.ControllerTests
        fixture.setUp(self)
        self.addCleanup(fixture.tearDown, self)
        self.start_log()

    def states(self):
        return logged('service.state')

    def note(self, **fields):
        """The tick's note of a reading of Darkbloom written now with `fields`."""
        sn.note_service({'written_at': self.now, 'current_model': 'a', **fields}, self.now)
        return self.states()

    def test_the_tick_notes_the_admission_and_the_model(self):
        self.o.tick(self.now)
        self.assertEqual(self.states(), [{'admission': 'open', 'model': 'a'}])

    def test_a_tick_that_sees_the_same_says_nothing_more(self):
        self.o.tick(self.now)
        self.o.tick(self.now)
        self.assertEqual(len(self.states()), 1)

    def test_a_tick_that_sees_another_model_notes_it(self):
        self.o.tick(self.now)
        self.o.raw['current_model'] = 'b'
        self.o.tick(self.now)
        self.assertEqual(
            self.states(),
            [{'admission': 'open', 'model': 'a'}, {'admission': 'open', 'model': 'b'}],
        )

    def test_a_tick_that_sees_a_drain_notes_it(self):
        self.o.tick(self.now)
        self.o.raw['lifecycle'] = {'outcome': 'draining'}
        self.o.tick(self.now)
        self.assertEqual(self.states()[1:], [{'admission': 'draining', 'model': 'a'}])

    def test_each_way_darkbloom_can_be_shut_has_its_word(self):
        for fields, word in (
            ({}, 'open'),
            ({'lifecycle': {'outcome': 'draining'}}, 'draining'),
            ({'model_switch': {'outcome': 'draining'}}, 'draining'),
            ({'lifecycle': {'outcome': 'timedOut'}}, 'closed'),
            ({'lifecycle': {'outcome': 'drained'}}, 'closed'),
            ({'model_switch': {'outcome': 'failed'}}, 'closed'),
        ):
            with self.subTest(fields=fields):
                self.start_log()
                self.assertEqual(self.note(**fields), [{'admission': word, 'model': 'a'}])

    def test_a_reading_that_is_not_fresh_is_unknown_and_names_no_model(self):
        self.assertEqual(self.note(written_at=self.now - 60), [{'admission': 'unknown'}])

    def test_a_reading_that_is_no_reading_is_unknown(self):
        for raw in ({}, None, 'not a reading'):
            with self.subTest(raw=raw):
                self.start_log()
                sn.note_service(raw, self.now)
                self.assertEqual(self.states(), [{'admission': 'unknown'}])

    def test_a_model_darkbloom_has_not_named_is_left_out(self):
        sn.note_service({'written_at': self.now}, self.now)
        self.assertEqual(self.states(), [{'admission': 'open'}])


LABEL = 'io.darkbloom.provider'


class LaunchAgent:
    """A bare Optimizer whose runner answers launchctl as a test says."""

    def setUp(self):
        self.o = optimizer.Optimizer.__new__(optimizer.Optimizer)
        self.o.runner = Mock()

    def tearDown(self):
        pass


def launchctl(stdout='', code=0, stderr=''):
    return subprocess.CompletedProcess([], code, stdout=stdout, stderr=stderr)


def launch_agent_scenario(case):
    """service_disabled and service_loaded over every answer launchctl can give: what each returned
    and every command that went to the runner."""
    listed = test_launchctl_disabled.listing
    o = case.o
    o.runner.side_effect = [
        launchctl(listed((LABEL, 'enabled'))),
        launchctl(listed((LABEL, 'disabled'))),
        subprocess.TimeoutExpired('launchctl', 5),
        launchctl(),
        launchctl(code=113, stderr='Could not find service "%s"' % LABEL),
        launchctl(code=1, stderr='launchctl said something else'),
        OSError('no launchctl'),
    ]
    results = [o.service_disabled() for _ in range(3)] + [o.service_loaded() for _ in range(4)]
    return repr((results, [call.args[0] for call in o.runner.call_args_list]))


class LaunchAgentLogTests(Logged, unittest.TestCase):
    """service.state's loaded and disabled: launchctl's answers, noted when they change and only
    when launchctl could tell."""

    def setUp(self):
        LaunchAgent.setUp(self)
        self.start_log()

    def states(self):
        return logged('service.state')

    def disabled(self, word):
        self.o.runner.return_value = launchctl(test_launchctl_disabled.listing((LABEL, word)))
        return self.o.service_disabled()

    def loaded(self, code, stderr=''):
        self.o.runner.return_value = launchctl(code=code, stderr=stderr)
        return self.o.service_loaded()

    def test_a_launch_agent_that_is_stopped_or_running_is_noted_when_it_changes(self):
        self.assertIs(self.disabled('enabled'), False)
        self.assertIs(self.disabled('enabled'), False)
        self.assertIs(self.disabled('disabled'), True)
        self.assertEqual(self.states(), [{'disabled': 'no'}, {'disabled': 'yes'}])

    def test_a_launch_agent_launchd_has_or_has_not_loaded_is_noted_when_it_changes(self):
        self.assertIs(self.loaded(0), True)
        self.assertIs(self.loaded(0), True)
        self.assertIs(self.loaded(113, 'Could not find service "%s"' % LABEL), False)
        self.assertEqual(self.states(), [{'loaded': 'yes'}, {'loaded': 'no'}])

    def test_the_two_are_noted_apart(self):
        self.disabled('enabled')
        self.loaded(0)
        self.disabled('enabled')
        self.loaded(0)
        self.assertEqual(self.states(), [{'disabled': 'no'}, {'loaded': 'yes'}])

    def test_launchctl_that_cannot_tell_is_not_noted(self):
        for error in (
            subprocess.CalledProcessError(1, 'launchctl'),
            subprocess.TimeoutExpired('launchctl', 5),
            OSError('no launchctl'),
        ):
            with self.subTest(error=type(error).__name__):
                self.o.runner.side_effect = error
                self.assertIsNone(self.o.service_disabled())
                self.assertIsNone(self.o.service_loaded())
        self.o.runner.side_effect = None
        self.assertIsNone(self.loaded(1, 'launchctl said something else'))
        self.o.runner.return_value = launchctl(stdout=None)
        self.assertIsNone(self.o.service_disabled())
        self.assertEqual(self.states(), [])

    def test_a_log_that_raises_changes_nothing_the_launchctl_reads_do(self):
        same_results(self, LaunchAgent, launch_agent_scenario)


class TrackerFixture:
    """A bare tracker for a scenario that reads it by hand."""

    def setUp(self):
        self.tracker = sn.ServingNow()

    def tearDown(self):
        pass


# (request in flight, requests served, lifecycle) once a minute
READINGS = [
    (False, 7, test_serving_now.OPEN),
    (True, 7, test_serving_now.OPEN),
    (True, 8, test_serving_now.OPEN),
    (False, 9, test_serving_now.OPEN),
    (True, 9, test_serving_now.TIMED_OUT),
    (True, 9, test_serving_now.TIMED_OUT),
]


def tracker_scenario(case):
    """A request that runs, sees another finish, ends and is followed by one under a drain that
    gave up, read once a minute as the collector reads it: each reading's spell, what the tick's
    two notes returned and the count the tracker kept."""
    tracker, found = case.tracker, []
    gpu = {test_serving_now.PID: 95.0}
    for minute, (active, served, lifecycle) in enumerate(READINGS):
        now = test_serving_now.T0 + minute * 60
        raw = test_serving_now.daemon(
            now, active=active, served=served, lifecycle=lifecycle, current_model='a'
        )
        spell = tracker.observe(raw, gpu, now)
        noted = (sn.note_service(raw, now), sn.note_watch(tracker, raw, spell or {}, now))
        found.append((spell, noted, tracker.served_at_start))
    return found


class TrackerLogTests(Logged, unittest.TestCase):
    """The count the tracker keeps for request.watch's `finished`, and the proof that the two notes
    serving_now makes change nothing it does."""

    def setUp(self):
        TrackerFixture.setUp(self)
        self.start_log()

    def read(self, minute, active=True, served=7, **extra):
        now = test_serving_now.T0 + minute * 60
        raw = test_serving_now.daemon(now, active=active, served=served, **extra)
        return self.tracker.observe(raw, {test_serving_now.PID: 95.0}, now)

    def test_the_count_is_the_one_the_request_began_at(self):
        self.read(0, active=False, served=6)
        self.assertIsNone(self.tracker.served_at_start)
        self.read(1, served=7)
        self.read(2, served=8)
        self.assertEqual(self.tracker.served_at_start, 7)
        self.read(3, served=9)
        self.assertEqual(self.tracker.served_at_start, 7)

    def test_the_count_goes_when_the_request_does(self):
        self.read(0, served=7)
        self.read(1, active=False, served=8)
        self.assertIsNone(self.tracker.served_at_start)
        self.read(2, served=8)
        self.assertEqual(self.tracker.served_at_start, 8)

    def test_the_count_starts_again_with_another_darkbloom(self):
        self.read(0, served=7)
        self.read(1, served=3, pid=test_serving_now.OTHER)
        self.assertEqual(self.tracker.served_at_start, 3)

    def test_a_log_that_raises_changes_nothing_the_tracker_does(self):
        same_results(self, TrackerFixture, tracker_scenario)


if __name__ == '__main__':
    unittest.main()
