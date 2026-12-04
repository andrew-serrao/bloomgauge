"""The event log's hooks in the control flows: turning On, picking a model, the mode writes.

Each hook is one bloom_events call beside code that already existed (optimizer_control.py,
manual_selection.py, manager.py, mode_confirm.py). These tests drive the real flows from the
sibling tests' fixtures and read the log back through bloom_events.report_events(); the last
test of each file runs one scenario with logging working and again with the log broken, and
asks for the same result."""

import ast
import copy
import os
import tempfile
import time
import unittest
import uuid
from unittest.mock import Mock, patch

import bloom_events
import manager
import optimizer_control as control_module
import test_manual_selection as selection
import test_manual_set as sets
import test_mode_confirm as confirms
import test_optimizer as fixtures
import test_optimizer_control as controls
from fake_darkbloom import QWEN
from optimizer_control import OptimizerControl
from prewarm import WarmupError
from provider_control import Refusal
from test_switch_ux import HOLD_SECONDS


class FakeClock:
    """The time bloom_events sees: it moves only when a test says so."""

    def __init__(self, start=1790000000.0):
        self.now = start

    def __call__(self):
        return self.now

    def step(self, seconds):
        self.now += seconds


class Events:
    """For tests that read the event log: a temporary folder and a clock the test moves."""

    def start_events(self, clock=None):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(bloom_events.reset)  # runs first of the two, and after any clock patch
        self.log_dir = folder.name
        self.clock = clock or FakeClock()
        bloom_events.reset(log_dir=self.log_dir, clock=self.clock)

    def log(self, *names):
        """(event, fields) of what was written, oldest first; only the events named, if any."""
        written = [(e['event'], e['fields']) for e in reversed(bloom_events.report_events())]
        return [item for item in written if not names or item[0] in names]

    def twice(self, scenario):
        """What `scenario` gives with the log working and again, on a fresh fixture, with every
        check and write of the log failing: the two must be equal. Returns the first one and the
        names of the events the working log took."""
        normal = scenario()
        taken = {event for event, _ in self.log()}
        self.tearDown()
        self.doCleanups()
        self.setUp()
        failing = Mock(side_effect=RuntimeError('the log is broken'))
        with patch.multiple(bloom_events, _append=failing, _guard_event=failing):
            broken = scenario()
        self.assertTrue(failing.called)
        self.assertEqual(self.log(), [])
        self.assertEqual(broken, normal)
        return normal, taken


def step(name, status):
    return ('op.step', {'step': name, 'status': status})


def rid(number):
    """A request ID of our own, so two runs send the same words."""
    return str(uuid.UUID(int=number))


def kept(state):
    """What a Confirm or a pick may change, without the hashes that hold this run's folder."""
    kept = confirms.watched(state)
    kept['selectionRequests'] = [r['id'] for r in kept['selectionRequests'] or []]
    kept['modeConfirms'] = [
        {k: v for k, v in item.items() if k != 'signature'} for item in kept['modeConfirms'] or []
    ]
    return kept


class ControlEvents(Events, unittest.TestCase):
    setUp_fixture = fixtures.ControllerTests.setUp
    tearDown = fixtures.ControllerTests.tearDown
    provider = controls.ControlTests.provider
    request = controls.ControlTests.request
    enable = controls.ControlTests.enable
    legacy = controls.ControlTests.legacy

    def setUp(self):
        controls.ControlTests.setUp(self)
        self.start_events()

    def began(self):
        return self.control.operation['at']

    def wait_at(self, seconds, **raw):
        """One advance() `seconds` after On was asked for, with a fresh daemon-state reading."""
        now = self.began() + seconds
        self.o.raw.update(written_at=now, **raw)
        self.control.advance(now)

    def test_on_logs_pending_then_active_and_the_mode_change_names_the_person(self):
        bloom_events.note_mode(self.o.state['mode'])
        self.enable()
        self.control.tick()
        bloom_events.note_mode(self.o.state['mode'])
        self.assertEqual(
            self.log('op.step', 'mode.change'),
            [
                step('turn-on', 'pending'),
                step('turn-on', 'active'),
                ('mode.change', {'from': 'off', 'to': 'on', 'why': 'user-on'}),
            ],
        )

    def test_a_manual_pause_logs_the_cancelled_step(self):
        self.enable()
        self.control.action(self.request(False))
        self.assertEqual(
            self.log('op.step'), [step('turn-on', 'pending'), step('turn-on', 'cancelled')]
        )

    def test_a_busy_provider_wait_logs_its_reading_then_once_a_minute(self):
        self.enable()
        self.o.state['pending'] = {'kind': 'provider'}
        busy = {'capacity': {'model_activity': [{'model': 'a', 'running': 2, 'waiting': 1}]}}
        self.wait_at(7, **busy)
        self.clock.step(30)
        self.wait_at(37, **busy)  # inside the minute: not written again
        self.clock.step(31)
        self.wait_at(68, **busy)
        reading = {'step': 'provider-busy', 'running': 2, 'waiting': 1, 'admission': 'open'}
        self.assertEqual(
            self.log('op.step', 'op.wait'),
            [
                step('turn-on', 'pending'),
                step('provider-busy', 'waiting'),
                ('op.wait', {**reading, 'waited': 7}),
                ('op.wait', {**reading, 'waited': 68}),
            ],
        )

    def test_the_wait_reads_how_darkbloom_admits_work(self):
        self.enable()
        self.o.state['pending'] = {'kind': 'provider'}
        draining = {'lifecycle': {'outcome': 'draining'}}
        closed = {'model_switch': {'outcome': 'failed'}}
        readings = ((5, {}, 'open'), (70, draining, 'draining'), (140, closed, 'closed'))
        for seconds, extra, word in readings:
            with self.subTest(admission=word):
                self.clock.step(61)
                self.wait_at(seconds, **extra)
                self.assertEqual(self.log('op.wait')[-1][1]['admission'], word)
        self.clock.step(61)
        self.o.raw.update(written_at=self.began(), lifecycle=None, model_switch=None)
        self.control.advance(self.began() + 200)  # the reading is old: nothing is known
        self.assertEqual(self.log('op.wait')[-1][1]['admission'], 'unknown')

    def test_waiting_for_the_provider_status_logs_that_step(self):
        self.enable()
        self.provider_status = 'unknown'
        self.wait_at(3)
        self.assertEqual(
            self.log('op.step', 'op.wait'),
            [
                step('turn-on', 'pending'),
                step('provider-status', 'waiting'),
                (
                    'op.wait',
                    {'step': 'provider-status', 'waited': 3, 'admission': 'open'},
                ),
            ],
        )

    def test_a_stopped_provider_start_logs_the_start_then_its_wait(self):
        self.provider_status = 'stopped'
        self.o.live['provider']['online'] = False
        self.control.projection(time.time())

        def start(data, source, automatic_id=None):
            self.o.pause_internal('Explicit start', keep_automatic_intent=automatic_id)
            self.o.state['providerResult'] = {'id': data['requestId'], 'status': 'working'}

        self.o.provider_control.action = Mock(side_effect=start)
        self.enable(expectedProvider=self.control.snapshot()['providerVersion'])
        self.control.tick()
        self.assertEqual(  # the start is logged when it is sent, not a tick later
            self.log('op.step'), [step('turn-on', 'pending'), step('provider-start', 'starting')]
        )
        self.control.tick()
        steps = self.log('op.step', 'op.wait')
        self.assertEqual(
            steps[:2], [step('turn-on', 'pending'), step('provider-start', 'starting')]
        )
        name, fields = steps[2]
        self.assertEqual((name, fields['step']), ('op.wait', 'provider-start'))
        self.assertLess(fields['waited'], 5)
        self.assertEqual(len(steps), 3)
        self.o.provider_control.action.assert_called_once()

    def test_a_cold_model_wait_logs_the_readiness_step(self):
        self.legacy()
        self.o.warmup = {}
        self.o.raw['warm_models'] = []
        self.o.read_state.return_value = copy.deepcopy(self.o.raw)
        self.enable()
        self.o.raw['written_at'] = time.time()
        self.control.tick()
        steps = self.log('op.step', 'op.wait')
        self.assertEqual(steps[:2], [step('turn-on', 'pending'), step('readiness', 'waiting')])
        self.assertEqual(steps[2][1]['step'], 'readiness')
        self.assertEqual(self.o.state['mode'], 'observe')

    def test_a_model_check_that_says_wait_logs_the_readiness_step(self):
        self.enable()
        self.o.demand_resume_context = Mock(
            side_effect=Refusal('Waiting for the Mac to cool.', 'readiness', wait=True)
        )
        self.wait_at(4)
        self.assertEqual(
            self.log('op.step', 'op.wait'),
            [
                step('turn-on', 'pending'),
                step('readiness', 'waiting'),
                ('op.wait', {'step': 'readiness', 'waited': 4, 'admission': 'open'}),
            ],
        )

    def test_a_readiness_that_is_gone_by_the_second_look_logs_the_readiness_step(self):
        self.legacy()
        self.enable()
        real = self.o.tracking
        looks = []

        def tracking(raw, now, cleared=True):
            looks.append(now)
            result = real(raw, now, cleared=cleared)
            return result if len(looks) == 1 else {**result, 'counting': False}

        self.o.tracking = tracking
        self.o.raw['written_at'] = time.time()
        self.control.advance(time.time())  # tick() adds the projection's own look after it
        self.assertEqual(len(looks), 2)
        self.assertEqual(self.control.operation['status'], 'waiting')
        self.assertEqual(self.o.state['mode'], 'observe')
        steps = self.log('op.step', 'op.wait')
        self.assertEqual(steps[:2], [step('turn-on', 'pending'), step('readiness', 'waiting')])
        self.assertEqual(steps[2][1]['step'], 'readiness')

    def test_a_block_is_logged_once_a_minute_and_again_after_it(self):
        self.enable()
        for _ in range(2):
            self.control.block('The account changed.', 'plan-changed', 'configure')
            self.clock.step(30)
        self.control.block('Not this one.', 'verification')
        self.clock.step(31)
        self.control.block('The account changed.', 'plan-changed', 'configure')
        blocked = {'code': 'plan-changed', 'why': 'blocked', 'action': 'configure'}
        self.assertEqual(
            self.log('op.step', 'op.blocked'),
            [
                step('turn-on', 'pending'),
                ('op.blocked', blocked),
                step('turn-on', 'blocked'),
                ('op.blocked', {'code': 'verification', 'why': 'blocked', 'action': 'retry'}),
                ('op.blocked', blocked),
            ],
        )

    def test_a_check_that_fails_blocks_through_the_same_door(self):
        self.enable()
        with patch.object(self.control, 'advance', side_effect=RuntimeError('fixture')):
            self.control.tick()
        self.assertEqual(
            self.log('op.blocked'),
            [('op.blocked', {'code': 'verification', 'why': 'blocked', 'action': 'retry'})],
        )

    def test_a_refusal_that_is_not_a_wait_blocks_with_its_code_and_action(self):
        self.enable()
        self.o.demand_resume_context = Mock(
            side_effect=Refusal('Pick a model from the list.', 'model-selection', 'configure')
        )
        self.wait_at(2)
        self.assertEqual(
            self.log('op.blocked'),
            [('op.blocked', {'code': 'model-selection', 'why': 'blocked', 'action': 'configure'})],
        )

    def test_a_plain_error_from_the_model_check_blocks_as_a_readiness_problem(self):
        self.enable()
        self.o.demand_resume_context = Mock(side_effect=ValueError('Pick a model from the list.'))
        self.wait_at(2)
        self.assertEqual(
            self.log('op.blocked'),
            [('op.blocked', {'code': 'readiness', 'why': 'blocked', 'action': 'controller'})],
        )

    def test_the_deadline_logs_the_timeout_and_then_the_block(self):
        self.legacy()  # the 600 s limit ends a legacy On; the Manager's gets more rounds (below)
        self.enable()
        seconds = control_module.INTENT_SECONDS + 1
        self.control.advance(self.began() + seconds)
        self.assertEqual(
            self.log('op.step', 'op.timeout', 'op.blocked'),
            [
                step('turn-on', 'pending'),
                ('op.timeout', {'step': 'readiness', 'waited': seconds, 'code': 'timeout'}),
                (
                    'op.blocked',
                    {'code': 'timeout', 'why': 'readiness-timeout', 'action': 'retry'},
                ),
                step('turn-on', 'blocked'),
            ],
        )

    def test_a_clock_that_ran_ahead_times_out_the_same_way(self):
        self.legacy()
        self.enable()
        with patch('optimizer_control.time.monotonic', return_value=self.control.deadline + 1):
            self.control.tick()
        timeout = [fields for name, fields in self.log('op.timeout')]
        self.assertEqual([(f['step'], f['code']) for f in timeout], [('readiness', 'timeout')])
        self.assertLess(timeout[0]['waited'], 5)
        self.assertEqual(self.log('op.blocked')[0][1]['why'], 'readiness-timeout')

    def test_the_managers_on_waits_two_more_rounds_before_the_timeout_and_the_block(self):
        self.enable()
        self.o.demand_resume_context = Mock(
            side_effect=Refusal('The model catalog is old.', 'catalog', wait=True)
        )
        round_end = control_module.INTENT_SECONDS + 1
        for rounds in (1, 2):
            self.wait_at(rounds * round_end)
            self.assertEqual(self.control.operation['status'], 'waiting')
            self.assertEqual(self.control.operation['extended'], rounds)
        self.assertEqual(self.log('op.timeout', 'op.blocked'), [])
        self.wait_at(3 * round_end)
        self.assertEqual(
            self.log('op.timeout', 'op.blocked'),
            [
                ('op.timeout', {'step': 'readiness', 'waited': 3 * round_end, 'code': 'timeout'}),
                ('op.blocked', {'code': 'timeout', 'why': 'readiness-timeout', 'action': 'retry'}),
            ],
        )
        self.assertEqual(self.control.operation['status'], 'blocked')
        self.assertIn('The model catalog is old.', self.control.operation['detail'])

    def test_a_restart_before_on_was_ready_logs_the_interrupted_block(self):
        self.enable()
        self.control = self.o.automatic_control = OptimizerControl(self.o)
        self.assertEqual(
            self.log('op.step', 'op.blocked'),
            [
                step('turn-on', 'pending'),
                (
                    'op.blocked',
                    {'code': 'interrupted', 'why': 'operation-interrupted', 'action': 'retry'},
                ),
                step('turn-on', 'blocked'),
            ],
        )
        self.assertEqual(self.control.operation['status'], 'blocked')
        blocker = self.control.operation['blocker']
        self.assertEqual(blocker, {'code': 'interrupted', 'action': 'retry'})

    def test_logging_cannot_change_what_turning_on_does(self):
        def scenario():
            seen = []
            self.legacy()  # a timed-out On is the legacy one; the Manager's is the next test

            def look(label):
                op = self.control.operation or {}
                shown = (op.get('status'), op.get('detail'), op.get('blocker'))
                seen.append((label, *shown, self.o.state['mode']))

            self.enable()
            look('asked')
            self.o.state['pending'] = {'kind': 'provider'}
            busy = {'capacity': {'model_activity': [{'model': 'a', 'running': 2, 'waiting': 1}]}}
            self.wait_at(7, **busy)
            look('busy')
            self.control.advance(self.began() + control_module.INTENT_SECONDS + 1)
            look('timed out')
            self.o.state.pop('pending')
            self.o.raw['written_at'] = time.time()  # a legacy On goes through on a fresh reading
            self.control.projection(time.time())
            self.enable()
            self.control.tick()
            look('on')
            return seen

        seen, taken = self.twice(scenario)
        self.assertEqual(seen[-1][-1], 'demand')
        self.assertEqual(seen[2][1], 'blocked')
        self.assertTrue({'op.step', 'op.wait', 'op.timeout', 'op.blocked'} <= taken)


    def test_logging_cannot_change_how_the_managers_turn_on_waits_and_gives_up(self):
        def scenario():
            seen = []
            self.enable()
            self.o.demand_resume_context = Mock(
                side_effect=Refusal('The model catalog is old.', 'catalog', wait=True)
            )
            round_end = control_module.INTENT_SECONDS + 1
            for rounds in (1, 2, 3):
                self.wait_at(rounds * round_end)
                op = self.control.operation
                seen.append((op['status'], op.get('extended'), op.get('detail'), op.get('blocker')))
            return seen

        seen, taken = self.twice(scenario)
        self.assertEqual([item[0] for item in seen], ['waiting', 'waiting', 'blocked'])
        self.assertEqual([item[1] for item in seen], [1, 2, 2])
        self.assertTrue({'op.wait', 'op.timeout', 'op.blocked'} <= taken)


class CodeTable(unittest.TestCase):
    def test_every_block_code_in_the_sources_is_in_the_events_table(self):
        """A code the table does not list is written as 'other', and the timeline then cannot say
        what blocked a turn-on. A code added to a block or a refusal is added to
        bloom_events.CODES too."""
        here = os.path.dirname(os.path.abspath(__file__))
        code_argument = {'Refusal': 1, 'fail_operation': 2, 'block': 1}  # which argument is the code
        missing = {}
        for name in ('optimizer.py', 'optimizer_control.py'):
            with open(os.path.join(here, name)) as source:
                tree = ast.parse(source.read())
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                index = code_argument.get(getattr(node.func, 'id', None) or getattr(node.func, 'attr', None))
                if index is None or len(node.args) <= index:
                    continue
                code = node.args[index]
                if isinstance(code, ast.Constant) and isinstance(code.value, str):
                    if code.value not in bloom_events.CODES:
                        missing.setdefault(code.value, []).append('%s:%d' % (name, node.lineno))
        self.assertEqual(missing, {})


class PickEvents(Events, unittest.TestCase):
    tearDown = selection.SelectionTests.tearDown
    write_plist = selection.SelectionTests.write_plist
    provider_calls = selection.SelectionTests.provider_calls
    run_cli = selection.SelectionTests.run_cli
    verified = selection.SelectionTests.verified
    stopped = selection.SelectionTests.stopped
    payload = selection.SelectionTests.payload
    admit = selection.SelectionTests.admit
    run_worker = selection.SelectionTests.run_worker
    arm_switch = selection.SelectionTests.arm_switch

    def setUp(self):
        selection.SelectionTests.setUp(self)
        self.start_events()

    def sample(self):
        """What the tick does first: look at the Manager's mode."""
        bloom_events.note_mode(self.o.state['mode'])

    def received(self, data, source='mac', confirm='no'):
        fields = {'model': data['model'], 'from': source, 'confirm': confirm}
        return ('pick.received', {**fields, 'req': data['requestId'][:8]})

    def done(self, data, status, **extra):
        fields = {'model': data['model'], 'req': data['requestId'][:8], 'status': status}
        return ('pick.done', {**fields, **extra})

    def give_up(self, code):
        """A readiness check that ends the way verify_started does at its deadline."""

        def verify(*args, **kwargs):
            self.o.verification_failure = WarmupError('Fixture says no.', code=code)
            return False

        self.o.verify_started.side_effect = verify

    def test_a_pick_from_the_mac_is_received_with_its_model_and_request(self):
        data = self.payload()
        self.admit(data)
        self.assertEqual(self.log('pick.received'), [self.received(data)])

    def test_a_pick_from_the_phone_says_so(self):
        data = self.payload()
        self.admit(data, source='phone')
        self.assertEqual(self.log('pick.received'), [self.received(data, 'phone')])

    def test_a_pick_that_comes_with_a_confirm_says_so(self):
        data = self.payload()
        confirm = {'commit': lambda state, now: None, 'manager': False, 'then': None}
        self.o.manual_selection.admit(data, 'mac', confirm=confirm)
        self.assertEqual(self.log('pick.received'), [self.received(data, confirm='yes')])

    def test_a_request_sent_again_is_one_pick_not_two(self):
        data = self.payload()
        self.admit(data)
        self.admit(data)  # the reply was lost, so the page sent the same request again
        self.assertEqual(self.log('pick.received'), [self.received(data)])

    def test_a_request_id_used_for_another_pick_is_not_a_second_pick(self):
        data = self.payload()
        self.admit(data)
        with self.assertRaisesRegex(ValueError, 'different'):
            self.admit({**data, 'model': 'a'})
        self.assertEqual(self.log('pick.received'), [self.received(data)])

    def test_a_pick_the_checks_turn_away_is_not_a_received_pick(self):
        data = self.payload()
        for edit in (
            {'requestId': 'bad'},
            {'model': ['b']},
            {'model': 'b' * 201},
            {'expectedProvider': ''},
            {'expectedSession': 'x' * 129},
        ):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                self.admit({**data, **edit})
        self.assertEqual(self.log('pick.received'), [])

    def test_a_queued_switch_is_done_when_it_lands_and_the_manager_stays_off(self):
        self.sample()
        data = self.payload()
        self.admit(data)
        self.assertEqual(self.log('pick.done'), [])  # waiting for its turn
        self.arm_switch()
        self.o.switch('a', 'b', 'acct', self.o.live['device'])
        self.sample()
        self.assertEqual(
            self.log('pick.received', 'pick.done', 'mode.change'),
            [self.received(data), self.done(data, 'completed')],
        )

    def test_a_pick_under_the_manager_turns_it_off_then_hands_it_back(self):
        self.o.state['mode'] = 'demand'
        self.sample()
        data = self.payload()
        self.admit(data)
        self.sample()
        self.arm_switch()
        self.o.switch('a', 'b', 'acct', self.o.live['device'])
        self.sample()
        self.assertEqual(
            self.log('pick.received', 'pick.done', 'mode.change'),
            [
                self.received(data),
                ('mode.change', {'from': 'on', 'to': 'off', 'why': 'pick'}),
                self.done(data, 'completed'),
                ('mode.change', {'from': 'off', 'to': 'on', 'why': 'pick-done'}),
            ],
        )

    def test_a_start_on_a_stopped_mac_logs_the_same_way_from_its_worker(self):
        self.stopped()
        self.o.state['mode'] = 'demand'
        self.sample()
        data = self.payload()
        self.admit(data)
        self.sample()
        self.run_worker()
        self.sample()
        self.assertEqual(
            self.log('pick.received', 'pick.done', 'mode.change'),
            [
                self.received(data),
                ('mode.change', {'from': 'on', 'to': 'off', 'why': 'pick'}),
                self.done(data, 'completed'),
                ('mode.change', {'from': 'off', 'to': 'on', 'why': 'pick-done'}),
            ],
        )

    def test_a_start_with_the_manager_off_changes_no_mode(self):
        self.stopped()
        self.sample()
        data = self.payload()
        self.admit(data)
        self.run_worker()
        self.sample()
        self.assertEqual(
            self.log('pick.received', 'pick.done', 'mode.change'),
            [self.received(data), self.done(data, 'completed')],
        )

    def test_a_pick_of_what_already_runs_is_done_at_once_and_the_manager_stays_on(self):
        self.o.state['mode'] = 'demand'
        self.sample()
        data = self.payload(model='a')
        self.admit(data)
        self.sample()
        self.assertEqual(
            self.log('pick.received', 'pick.done', 'mode.change'),
            [self.received(data), self.done(data, 'unchanged')],
        )
        self.assertEqual(self.provider_calls(), [])

    def test_a_pick_of_what_already_runs_turns_off_a_manager_that_does_not_resume(self):
        self.o.state['mode'] = 'demand'
        self.o.state['demandPolicy'] = {**self.o.state['demandPolicy'], 'managerStrategy': 0}
        self.sample()
        data = self.payload(model='a')
        self.admit(data)
        self.sample()
        self.assertEqual(
            self.log('pick.received', 'pick.done', 'mode.change'),
            [
                self.received(data),
                self.done(data, 'unchanged'),
                ('mode.change', {'from': 'on', 'to': 'off', 'why': 'pick'}),
            ],
        )

    def test_a_start_that_gives_up_waiting_logs_the_timeout_before_the_failure(self):
        self.stopped()
        self.give_up('readiness-timeout')
        data = self.payload()
        self.admit(data)
        self.run_worker()
        timeout, done = self.log('op.timeout', 'pick.done')
        self.assertEqual(timeout[0], 'op.timeout')
        self.assertEqual(
            {k: v for k, v in timeout[1].items() if k != 'waited'},
            {'step': 'readiness', 'code': 'readiness-timeout'},
        )
        self.assertLess(timeout[1]['waited'], 5)
        self.assertEqual(done, self.done(data, 'failed'))
        self.assertEqual(self.o.state['manualResult']['status'], 'failed')

    def test_a_start_that_fails_for_another_reason_logs_no_timeout(self):
        self.stopped()
        self.give_up('load-failed')
        data = self.payload()
        self.admit(data)
        self.run_worker()
        self.assertEqual(self.log('op.timeout'), [])
        self.assertEqual(self.log('pick.done'), [self.done(data, 'failed')])

    def test_a_manager_turned_on_during_a_start_is_switched_off_by_the_end_of_the_pick(self):
        self.stopped()
        self.sample()
        data = self.payload()
        self.admit(data)

        def verify(*args, **kwargs):
            self.o.state['mode'] = 'demand'  # the person turned the Manager on meanwhile
            self.sample()
            return self.verified(*args, **kwargs)

        self.o.verify_started.side_effect = verify
        self.run_worker()
        self.sample()
        self.assertEqual(
            self.log('mode.change'),
            [
                ('mode.change', {'from': 'off', 'to': 'on'}),
                ('mode.change', {'from': 'on', 'to': 'off', 'why': 'pick-done'}),
            ],
        )

    def test_a_switch_cut_short_by_closing_the_app_says_why(self):
        request_id = str(uuid.uuid4())
        self.o.manager.manual_finished(request_id, 'b', 'interrupted')
        self.o.manager.manual_finished(request_id, 'b', 'failed')
        fields = {'model': 'b', 'req': request_id[:8]}
        self.assertEqual(
            self.log('pick.done'),
            [
                ('pick.done', {**fields, 'status': 'interrupted', 'why': 'operation-interrupted'}),
                ('pick.done', {**fields, 'status': 'failed'}),
            ],
        )

    def test_a_result_without_a_model_names_the_one_the_pick_recorded(self):
        self.o.state['manualResult'] = {'model': 'b', 'status': 'cancelled'}
        self.o.manager.manual_finished(str(uuid.uuid4()), None, 'cancelled')
        self.assertEqual(self.log('pick.done')[0][1]['model'], 'b')

    def test_the_manager_taking_over_again_is_the_pick_done(self):
        state = {'mode': 'observe', 'manager': {'resume': {'id': 'one', 'model': 'b'}}}
        bloom_events.note_mode(state['mode'])
        self.assertTrue(manager.resume_manual(state, 'one', 'b', 'completed'))
        bloom_events.note_mode(state['mode'])
        self.assertEqual(
            self.log('mode.change'),
            [('mode.change', {'from': 'off', 'to': 'on', 'why': 'pick-done'})],
        )

    def test_a_result_the_manager_was_not_waiting_for_leaves_no_hint_behind(self):
        state = {'mode': 'observe', 'manager': {'resume': {'id': 'one', 'model': 'b'}}}
        bloom_events.note_mode(state['mode'])
        self.assertFalse(manager.resume_manual(state, 'two', 'b', 'completed'))
        state['mode'] = 'demand'  # some other change, with nothing said about it
        bloom_events.note_mode(state['mode'])
        self.assertEqual(self.log('mode.change'), [('mode.change', {'from': 'off', 'to': 'on'})])

    def pick(self, number, **changes):
        return {**self.payload(), 'requestId': rid(number), **changes}

    def test_logging_cannot_change_what_a_pick_does(self):
        def scenario():
            seen = []

            def attempt(data):
                try:
                    self.admit(data)
                except ValueError as error:
                    seen.append(str(error))

            def hold(label):
                result = self.o.state.get('manualResult') or {}
                result = {k: v for k, v in result.items() if k not in ('at', 'id', 'session')}
                # the Darkbloom binary sits in this run's own folder; the arguments are what count
                calls = [call[1:] for call in self.provider_calls()]
                seen.append((label, self.o.state['mode'], result, calls))

            self.o.state['mode'] = 'demand'
            self.sample()
            attempt(self.pick(1, expectedProvider='other'))  # refused
            attempt(self.pick(2, model='a'))  # what runs already
            self.sample()
            hold('unchanged')
            self.stopped()
            self.give_up('readiness-timeout')
            attempt(self.pick(3))
            self.sample()
            self.run_worker()
            self.sample()
            hold('gave up')
            return seen

        seen, taken = self.twice(scenario)
        self.assertIn('changed', seen[0])
        self.assertEqual([item[2]['status'] for item in seen[1:]], ['unchanged', 'failed'])
        self.assertEqual(seen[1][1], 'demand')
        self.assertTrue({'pick.received', 'pick.done', 'op.timeout', 'mode.change'} <= taken)


class SetEvents(Events, unittest.TestCase):
    tearDown = sets.ManualSetTests.tearDown
    write_plist = sets.ManualSetTests.write_plist
    provider_calls = sets.ManualSetTests.provider_calls
    verified = sets.ManualSetTests.verified
    stopped = sets.ManualSetTests.stopped
    admit = sets.ManualSetTests.admit
    payload = sets.ManualSetTests.payload
    run_worker = sets.ManualSetTests.run_worker
    set_ready = sets.ManualSetTests.set_ready
    run_cli = sets.ManualSetTests.run_cli
    set_payload = sets.ManualSetTests.set_payload
    run_set_worker = sets.ManualSetTests.run_set_worker

    def setUp(self):
        sets.ManualSetTests.setUp(self)
        self.start_events()

    def sample(self):
        bloom_events.note_mode(self.o.state['mode'])

    def test_a_set_is_received_with_the_first_of_its_models(self):
        data = self.set_payload(('c', 'b'))
        self.admit(data)
        self.assertEqual(
            self.log('pick.received'),
            [
                (
                    'pick.received',
                    {'model': 'c', 'from': 'mac', 'confirm': 'no', 'req': data['requestId'][:8]},
                )
            ],
        )

    def test_a_set_sent_again_is_one_pick_not_two(self):
        data = self.set_payload(('c', 'b'))
        self.admit(data)
        self.admit(data)  # the reply was lost, so the page sent the same request again
        self.assertEqual(
            [fields['req'] for _, fields in self.log('pick.received')], [data['requestId'][:8]]
        )

    def test_a_set_the_checks_turn_away_is_not_a_received_pick(self):
        data = self.set_payload()
        for edit in (
            {'requestId': 'bad'},
            {'models': ['b']},  # one model is a pick, not a set
            {'models': ['b', 'b']},
            {'models': 'b,c'},
            {'expectedProvider': ''},
        ):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                self.admit({**data, **edit})
        self.assertEqual(self.log('pick.received'), [])

    def test_a_set_that_comes_up_is_done_and_leaves_the_manager_off(self):
        self.o.state['mode'] = 'demand'
        self.sample()
        data = self.set_payload()
        self.admit(data)
        self.sample()
        self.run_set_worker()
        self.sample()
        req = data['requestId'][:8]
        self.assertEqual(
            self.log('pick.done', 'mode.change'),
            [
                ('mode.change', {'from': 'on', 'to': 'off', 'why': 'pick'}),
                ('pick.done', {'model': 'b', 'req': req, 'status': 'completed'}),
            ],
        )

    def test_a_set_that_never_comes_up_is_done_as_failed(self):
        self.verify.side_effect = None
        self.verify.return_value = False
        data = self.set_payload()
        self.admit(data)
        self.run_set_worker()
        self.assertEqual(
            self.log('pick.done'),
            [('pick.done', {'model': 'b', 'req': data['requestId'][:8], 'status': 'failed'})],
        )

    def test_a_manager_turned_on_during_a_set_is_switched_off_by_the_end_of_the_pick(self):
        self.sample()
        self.admit(self.set_payload())

        def verify(*args, **kwargs):
            self.o.state['mode'] = 'demand'  # the person turned the Manager on meanwhile
            self.sample()
            return self.set_ready(*args, **kwargs)

        self.verify.side_effect = verify
        self.run_set_worker()
        self.sample()
        self.assertEqual(
            self.log('mode.change'),
            [
                ('mode.change', {'from': 'off', 'to': 'on'}),
                ('mode.change', {'from': 'on', 'to': 'off', 'why': 'pick-done'}),
            ],
        )

    def test_a_set_that_already_runs_is_done_at_once(self):
        self.raw['advertised_models'] = ['b', 'c']
        self.o.raw = copy.deepcopy(self.raw)
        data = self.set_payload(('c', 'b'))
        self.admit(data)
        req = data['requestId'][:8]
        self.assertEqual(
            self.log('pick.received', 'pick.done'),
            [
                ('pick.received', {'model': 'c', 'from': 'mac', 'confirm': 'no', 'req': req}),
                ('pick.done', {'model': 'c', 'req': req, 'status': 'unchanged'}),
            ],
        )

    def test_waiting_for_a_set_to_load_logs_the_timeout_only_at_the_deadline(self):
        select = self.o.manual_selection
        self.assertFalse(select.verify_set(['b', 'c'], 1, timeout=0))
        self.assertEqual(
            self.log('op.timeout'),
            [('op.timeout', {'step': 'readiness', 'waited': 0, 'code': 'readiness-timeout'})],
        )

    def test_a_set_that_loads_or_fails_to_load_is_no_timeout(self):
        select = self.o.manual_selection
        ready = {'started_at': 2, 'advertised_models': ['b', 'c'], 'warm_models': ['b']}
        self.raw.update(written_at=time.time(), **ready)
        self.assertTrue(select.verify_set(['b', 'c'], 1, timeout=5))
        self.raw.update(written_at=time.time(), last_model_load_error={'error': 'fixture'})
        self.assertFalse(select.verify_set(['b', 'c'], 1, timeout=5))
        self.assertEqual(self.log('op.timeout'), [])

    def test_logging_cannot_change_what_a_set_does(self):
        def scenario():
            self.o.state['mode'] = 'demand'
            self.sample()
            self.admit({**self.set_payload(), 'requestId': rid(1)})
            self.sample()
            stepped_aside = self.o.state['mode']
            result = self.run_set_worker()
            self.sample()
            # the binary is in this run's own folder; the arguments are what count
            calls = [call[1:] for call in self.provider_calls()]
            return (
                stepped_aside,
                result['selectionResult']['status'],
                result['manualSet']['models'],
                self.o.state['mode'],
                calls,
            )

        seen, taken = self.twice(scenario)
        self.assertEqual(seen[:4], ('observe', 'completed', ['b', 'c'], 'observe'))
        self.assertTrue({'pick.received', 'pick.done', 'mode.change'} <= taken)


class MacEvents(Events, confirms.ConfirmHarness):
    """The hooks on a whole fake Mac (fake_darkbloom): the Manager, the page's Confirm and the
    model controls, all on the virtual clock the Mac runs on."""

    def mac(self, **spec):
        self.start_events()  # whatever the launch logs goes to a folder of its own
        mac = super().mac(**spec)
        self.fresh(mac)
        return mac

    def fresh(self, mac):
        """An empty log on the Mac's own clock (so a hint runs out and a minute passes as they
        do in the app), with the Manager's mode now as the one to compare against."""
        self.start_events(mac.clock.time)
        bloom_events.note_mode(self.state(mac)['mode'])

    def manager_is_on(self, mac):
        self.manager_on(mac)
        mac.run(30)
        self.fresh(mac)

    def landed(self, mac, model=QWEN):
        """The pick has come up and the Manager has had time to take over again."""
        mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [model] and mac.serving())
        mac.run(60)

    def test_turning_the_manager_on_logs_the_steps_and_who_changed_the_mode(self):
        mac = self.mac()
        self.manager_on(mac)
        mac.run(30)
        self.assertEqual(
            self.log('op.step', 'mode.change'),
            [
                step('turn-on', 'pending'),
                step('turn-on', 'active'),
                ('mode.change', {'from': 'off', 'to': 'on', 'why': 'user-on'}),
            ],
        )
        self.assertEqual(mac.errors, [])

    def test_a_confirm_that_picks_by_hand_turns_the_manager_off_as_the_person(self):
        mac = self.mac()
        self.manager_is_on(mac)
        body = self.body(mac, 'manual', rid(1), models=[QWEN])
        self.assertIsNone(self.send(mac, body))
        mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN] and mac.serving())
        mac.run(30)
        fields = {'model': QWEN, 'req': body['requestId'][:8]}
        self.assertEqual(
            self.log('pick.received', 'pick.done', 'mode.change'),
            [
                ('pick.received', {**fields, 'from': 'mac', 'confirm': 'yes'}),
                ('mode.change', {'from': 'on', 'to': 'off', 'why': 'user-off'}),
                ('pick.done', {**fields, 'status': 'completed'}),
            ],
        )
        self.assertEqual(mac.errors, [])

    def test_a_pick_under_the_manager_turns_it_off_and_the_manager_takes_over_again(self):
        mac = self.mac()
        self.manager_is_on(mac)
        self.assertIsNone(self.select(mac, QWEN, requestId=rid(2)))
        self.landed(mac)
        fields = {'model': QWEN, 'req': rid(2)[:8]}
        self.assertEqual(
            self.log('pick.received', 'pick.done', 'mode.change'),
            [
                ('pick.received', {**fields, 'from': 'mac', 'confirm': 'no'}),
                ('mode.change', {'from': 'on', 'to': 'off', 'why': 'pick'}),
                ('pick.done', {**fields, 'status': 'completed'}),
                ('mode.change', {'from': 'off', 'to': 'on', 'why': 'pick-done'}),
            ],
        )
        self.assertEqual(self.state(mac)['mode'], 'demand')
        self.assertEqual(mac.errors, [])

    def test_a_pick_with_the_manager_off_changes_no_mode(self):
        mac = self.mac()
        self.assertIsNone(self.select(mac, QWEN, requestId=rid(3)))
        self.landed(mac)
        fields = {'model': QWEN, 'req': rid(3)[:8]}
        self.assertEqual(
            self.log('pick.received', 'pick.done', 'mode.change'),
            [
                ('pick.received', {**fields, 'from': 'mac', 'confirm': 'no'}),
                ('pick.done', {**fields, 'status': 'completed'}),
            ],
        )

    def test_a_confirm_that_turns_the_manager_on_with_a_pick_ends_with_the_manager_on(self):
        mac = self.mac()
        self.manager_on(mac)
        self.assertIsNone(mac.ui_off())
        mac.run(30)
        self.fresh(mac)
        body = self.body(mac, 'manager', rid(4), change=QWEN)
        self.assertIsNone(self.send(mac, body))
        self.landed(mac)
        fields = {'model': QWEN, 'req': rid(4)[:8]}
        self.assertEqual(
            self.log('pick.received', 'pick.done', 'mode.change'),
            [
                ('pick.received', {**fields, 'from': 'mac', 'confirm': 'yes'}),
                ('pick.done', {**fields, 'status': 'completed'}),
                ('mode.change', {'from': 'off', 'to': 'on', 'why': 'pick-done'}),
            ],
        )
        self.assertEqual(self.state(mac)['mode'], 'demand')

    def test_the_confirms_own_write_names_the_person_when_it_runs_on_its_own(self):
        mac = self.mac()
        self.manager_on(mac)
        self.assertIsNone(mac.ui_off())
        mac.run(30)
        self.fresh(mac)
        taken = {}

        def admit(data, source='mac', confirm=None):
            taken['confirm'] = confirm  # hold the Confirm's write back, as a pick would

        with patch.object(mac.app.manual_selection, 'admit', admit):
            self.assertIsNone(self.send(mac, self.body(mac, 'manager', rid(5), change=QWEN)))
        state = self.state(mac)
        self.assertEqual(state['mode'], 'observe')
        taken['confirm']['commit'](state, mac.clock.now)
        bloom_events.note_mode(state['mode'])
        self.assertEqual(
            self.log('mode.change'),
            [('mode.change', {'from': 'off', 'to': 'on', 'why': 'user-on'})],
        )

    def test_logging_cannot_change_what_a_confirm_does(self):
        def scenario():
            mac = self.mac()
            self.manager_on(mac)
            mac.run(30)
            since = mac.clock.now
            stale = self.body(mac, 'manual', rid(1), models=[QWEN], expectedControl='old')
            refusal = self.send(mac, stale)
            body = self.body(mac, 'manual', rid(2), models=[QWEN])
            sent = self.send(mac, body)
            mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN] and mac.serving())
            again = mac.app.automatic_control.action(body, 'mac')  # a lost reply, sent again
            mac.run(300)
            state = kept(self.state(mac))
            return refusal, sent, again['confirm'], state, self.commands(mac, since), mac.errors

        seen, taken = self.twice(scenario)
        self.assertIn('status changed', seen[0])
        self.assertEqual(seen[3]['mode'], 'observe')
        self.assertEqual(len(seen[4]), 1)
        self.assertEqual(seen[5], [])
        self.assertTrue({'pick.received', 'pick.done', 'mode.change'} <= taken)

    def test_logging_cannot_change_what_the_manager_does_after_a_pick(self):
        def scenario():
            mac = self.mac()
            self.manager_on(mac)
            mac.run(30)
            since = mac.clock.now
            refusal = self.select(mac, QWEN, requestId=rid(3), expectedProvider='other')
            accepted = self.select(mac, QWEN, requestId=rid(4))
            self.landed(mac)
            return refusal, accepted, kept(self.state(mac)), self.commands(mac, since), mac.errors

        seen, taken = self.twice(scenario)
        self.assertIsNotNone(seen[0])
        self.assertIsNone(seen[1])
        self.assertEqual(seen[2]['mode'], 'demand')
        self.assertEqual(len(seen[3]), 1)
        self.assertEqual(seen[4], [])
        self.assertTrue({'pick.received', 'pick.done', 'mode.change'} <= taken)


if __name__ == '__main__':
    unittest.main()
