"""Native update reservations, with synthetic state and no provider commands."""

import copy
import json
import pathlib
import threading
import time
from types import SimpleNamespace
import unittest
import urllib.error
import uuid
from unittest.mock import Mock, patch

from update_guard import NativeUpdateState, UpdateGuard, UpdateBlocked
import update_guard
from optimizer import Optimizer
import test_optimizer
import test_remote


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000
        self.o = SimpleNamespace(
            lock=threading.RLock(),
            command_lock=threading.Lock(),
            stop=threading.Event(),
            state={'mode': 'demand'},
            worker=None,
            warmup_worker=None,
        )
        self.guard = UpdateGuard(self.o, lambda: self.now)
        self.request_id = str(uuid.uuid4())

    def prepare(self):
        return self.guard.action({'action': 'prepare', 'requestId': self.request_id})

    def test_idle_reservation_commit_release_preserves_plan(self):
        original = copy.deepcopy(self.o.state)
        prepared = self.prepare()
        self.assertTrue(prepared['ready'])
        self.assertTrue(self.guard.active())
        committed = self.guard.action({'action': 'commit', 'lease': prepared['lease']})
        self.assertTrue(committed['ready'])
        self.assertEqual(committed['expiresInSeconds'], 30)
        self.assertEqual(
            self.guard.action({'action': 'release', 'lease': prepared['lease']}), {'released': True}
        )
        self.assertFalse(self.guard.active())
        self.assertEqual(self.o.state, original)

    def test_busy_operations_refuse_without_stopping_or_changing_state(self):
        for kind in ('pending', 'queued', 'switch-worker', 'warm-worker', 'command', 'stopping'):
            with self.subTest(kind=kind):
                self.setUp()
                if kind == 'pending':
                    self.o.state['pending'] = {'model': 'synthetic'}
                if kind == 'queued':
                    self.o.state['requestedModel'] = 'synthetic'
                if kind == 'switch-worker':
                    self.o.worker = Mock(is_alive=lambda: True)
                if kind == 'warm-worker':
                    self.o.warmup_worker = Mock(is_alive=lambda: True)
                if kind == 'command':
                    self.o.command_lock.acquire()
                if kind == 'stopping':
                    self.o.stop.set()
                before = copy.deepcopy(self.o.state)
                with self.assertRaises(UpdateBlocked):
                    self.prepare()
                self.assertFalse(self.guard.active())
                self.assertEqual(self.o.state, before)

    def test_lost_reply_cancellation_and_stale_lease_never_block_forever(self):
        prepared = self.prepare()
        self.now += 20
        repeated = self.prepare()
        self.assertEqual(repeated['lease'], prepared['lease'])
        self.assertEqual(repeated['expiresInSeconds'], 40)
        with self.assertRaises(UpdateBlocked):
            self.guard.action({'action': 'prepare', 'requestId': str(uuid.uuid4())})
        self.assertFalse(
            self.guard.action({'action': 'release', 'lease': str(uuid.uuid4())})['released']
        )
        self.now += 40
        self.assertFalse(self.guard.active())
        with self.assertRaises(UpdateBlocked):
            self.guard.action({'action': 'commit', 'lease': prepared['lease']})
        self.assertNotEqual(self.prepare()['lease'], prepared['lease'])

    def test_repeated_commit_does_not_extend_inhibition(self):
        lease = self.prepare()['lease']
        self.guard.action({'action': 'commit', 'lease': lease})
        self.now += 20
        self.assertEqual(
            self.guard.action({'action': 'commit', 'lease': lease})['expiresInSeconds'], 10
        )
        self.now += 10
        self.assertFalse(self.guard.active())

    def test_commit_rechecks_busy_state(self):
        lease = self.prepare()['lease']
        self.o.state['pending'] = {'model': 'unexpected'}
        with self.assertRaises(UpdateBlocked):
            self.guard.action({'action': 'commit', 'lease': lease})

    def test_payload_is_strict(self):
        for data in (
            None,
            [],
            {},
            {'action': 'prepare', 'requestId': 'x'},
            {'action': 'prepare', 'requestId': self.request_id, 'force': True},
            {'action': 'commit', 'lease': True},
            {'action': 'release', 'lease': '../x'},
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.guard.action(data)

    def automatic(self):
        return self.guard.action(
            {'action': 'prepare', 'requestId': self.request_id, 'automatic': True}
        )

    SOFT_HOLDS = (
        ('excursion', lambda o: o.state.update(manager={'excursion': {'target': 'big'}})),
        ('recovery', lambda o: o.state.update(manager={'recovery': {'attempts': 0}})),
        ('resume', lambda o: o.state.update(manager={'resume': {'id': 'r'}})),
    )

    def test_automatic_install_waits_for_manager_moves_a_person_does_not(self):
        for name, apply in self.SOFT_HOLDS:
            with self.subTest(hold=name):
                self.setUp()
                apply(self.o)
                before = copy.deepcopy(self.o.state)
                with self.assertRaises(UpdateBlocked) as blocked:
                    self.automatic()
                self.assertFalse(self.guard.active())
                self.assertEqual(self.o.state, before)
                self.assertIn(blocked.exception.reason, ('excursion', 'manager-recovery'))
                # Install and Relaunch chosen by a person is not held by these.
                self.assertTrue(self.prepare()['ready'])

    def test_automatic_install_ignores_an_idle_manager(self):
        self.o.state['manager'] = {'home': {'model': 'gemma'}, 'excursion': {'target': None}}
        # A finished excursion holds nothing.
        lease = self.automatic()['lease']
        self.assertTrue(self.guard.action({'action': 'commit', 'lease': lease})['ready'])

    def test_automatic_commit_rechecks_soft_holds(self):
        lease = self.automatic()['lease']
        self.o.state['manager'] = {'excursion': {'target': 'big'}}
        with self.assertRaises(UpdateBlocked):
            self.guard.action({'action': 'commit', 'lease': lease})
        # A person's lease is not held back by an excursion.
        self.guard.action({'action': 'release', 'lease': lease})
        self.request_id = str(uuid.uuid4())
        lease = self.prepare()['lease']
        self.assertTrue(self.guard.action({'action': 'commit', 'lease': lease})['ready'])

    def test_quiet_probe_reservation_carries_through_to_termination(self):
        # Updates.swift keeps the probe's lease and reuses its requestId for the
        # termination admission: prepare is idempotent, so the same lease comes back
        # and no model work can start in between.
        probe = self.automatic()
        self.now += 1
        with self.assertRaises(ValueError):
            self.guard.require_available()
        again = self.automatic()
        self.assertEqual(again['lease'], probe['lease'])
        self.assertTrue(self.guard.action({'action': 'commit', 'lease': probe['lease']})['ready'])

    def test_automatic_flag_is_strict(self):
        lease = None
        for data in (
            {'action': 'prepare', 'requestId': self.request_id, 'automatic': False},
            {'action': 'prepare', 'requestId': self.request_id, 'automatic': 1},
            {'action': 'prepare', 'requestId': self.request_id, 'automatic': 'true'},
            {'action': 'commit', 'lease': str(uuid.uuid4()), 'automatic': True},
            {'action': 'release', 'lease': str(uuid.uuid4()), 'automatic': True},
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.guard.action(data)
        self.assertFalse(self.guard.active())
        # A retried prepare cannot switch between automatic and manual.
        lease = self.automatic()['lease']
        with self.assertRaises(ValueError):
            self.prepare()
        self.guard.action({'action': 'release', 'lease': lease})
        self.assertFalse(self.guard.automatic)

    def test_reservation_and_worker_admission_share_one_lock(self):
        entered, finished = threading.Event(), threading.Event()
        outcome = []

        def reserve():
            entered.set()
            try:
                self.prepare()
            except UpdateBlocked as error:
                outcome.append(error.reason)
            finished.set()

        with self.o.lock:
            worker = threading.Thread(target=reserve)
            worker.start()
            self.assertTrue(entered.wait(1))
            self.assertFalse(finished.is_set())
            self.o.state['pending'] = {'model': 'new'}
        self.assertTrue(finished.wait(2))
        worker.join(2)
        self.assertEqual(outcome, ['model-switch'])
        self.assertFalse(self.guard.active())


class AdmissionTests(unittest.TestCase):
    tearDown = test_optimizer.ControllerTests.tearDown
    manual_payload = test_optimizer.ControllerTests.manual_payload

    def setUp(self):
        test_optimizer.ControllerTests.setUp(self)
        self.o.tick_prewarm = Optimizer.tick_prewarm.__get__(self.o)

    def prepare(self):
        return self.o.update_guard.action({'action': 'prepare', 'requestId': str(uuid.uuid4())})

    def test_reserved_update_blocks_new_manual_and_automatic_work(self):
        lease = self.prepare()['lease']
        before = copy.deepcopy(self.o.state)
        with self.assertRaisesRegex(ValueError, 'preparing an update'):
            self.o.manual_action(self.manual_payload(), 'phone')
        with self.assertRaisesRegex(ValueError, 'preparing an update'):
            self.o.control_action({'action': 'restore'})
        self.o.tick(self.now)
        self.assertFalse(self.o.tick_prewarm(self.now))
        self.assertEqual(
            [
                c.args[0]
                for c in self.o.runner.call_args_list
                if c.args[0] != ['/usr/bin/sudo', '-n', '-ll', '/usr/sbin/purge']
            ],
            [],
        )
        self.assertEqual(self.o.state, before)
        self.o.update_guard.action({'action': 'release', 'lease': lease})
        self.o.manual_action(self.manual_payload(), 'phone')
        self.assertEqual(self.o.state['requestedModel'], 'b')

    def test_final_prewarm_admission_rechecks_reservation(self):
        self.o.raw.update(warm_models=[], advertised_models=['a'])
        self.o.warmup = {}
        self.o.served_warm = Mock(return_value=False)
        self.o.idle_since = self.now - 30

        def during_readiness(*args, **kwargs):
            self.prepare()
            return None

        self.o.prewarm_reason = Mock(side_effect=during_readiness)
        with patch('optimizer.local_request'), patch('optimizer.threading.Thread') as thread:
            self.assertFalse(self.o.tick_prewarm(self.now))
            thread.assert_not_called()
        self.o.runner.assert_not_called()

    def test_demand_decision_in_flight_cannot_dispatch_after_reservation(self):
        self.o.state['mode'] = 'demand'
        self.o.tracking = Mock(return_value={'counting': True})

        def decision(*args):
            self.prepare()
            return {'target': 'b', 'policy': {}, 'reason': 'fixture'}

        self.o.demand_decision = Mock(side_effect=decision)
        with patch('optimizer.threading.Thread') as thread:
            self.o.tick_demand(
                self.now, copy.deepcopy(self.o.state), self.live, self.o.raw, 'a', [], {}
            )
            thread.assert_not_called()
        self.assertFalse(self.o.state.get('pending'))
        self.o.runner.assert_not_called()


NOW = 1_790_000_000


def state(**change):
    """What Updates.swift bloomUpdateStateBody sends (the app's update, for problem reports)."""
    return {
        'action': 'state',
        'status': 'ready-to-install',
        'automatic': True,
        'waitingSince': NOW - 30 * 3600,
        'lastRefusal': 'model-switch',
        'refusals': 12,
        'location': 'applications',
        'lastCheck': NOW - 31 * 3600,
        'blockingRule': 'idle',
        **change,
    }


class NativeUpdateStateTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.state = NativeUpdateState(lambda: self.now)

    def test_nothing_until_the_app_says_something(self):
        self.assertIsNone(self.state.report_field())

    def test_the_report_field_says_how_long_and_why_an_update_waits(self):
        self.assertEqual(self.state.receive(state()), {'ok': True})
        self.assertEqual(
            self.state.report_field(),
            {
                'status': 'ready-to-install',
                'automatic': True,
                'waitingHours': 30,
                'lastRefusal': 'model-switch',
                'refusals': 12,
                'location': 'applications',
            },
        )
        # Hours count on from the app's wall-clock start, rounded down, never negative.
        self.now += 3599
        self.assertEqual(self.state.report_field()['waitingHours'], 30)
        self.assertEqual(self.state.report_field(self.now + 1)['waitingHours'], 31)
        self.state.receive(state(waitingSince=self.now + 200))
        self.assertEqual(self.state.report_field()['waitingHours'], 0)
        self.state.receive(state(waitingSince=1))
        self.assertEqual(self.state.report_field()['waitingHours'], update_guard.MAX_WAITING_HOURS)
        # Nothing waiting, never refused: no hours and 'none'.
        self.state.receive(
            state(status='up-to-date', waitingSince=None, lastRefusal=None, refusals=0)
        )
        field = self.state.report_field()
        self.assertIsNone(field['waitingHours'])
        self.assertEqual((field['lastRefusal'], field['refusals']), ('none', 0))
        for location in sorted(update_guard.LOCATIONS):
            self.state.receive(state(location=location, automatic=False))
            self.assertEqual(self.state.report_field()['location'], location)
            self.assertFalse(self.state.report_field()['automatic'])

    def test_anything_else_is_refused_and_keeps_the_last_good_state(self):
        self.state.receive(state())
        good = self.state.report_field()
        for bad in (
            None,
            [],
            {**state(), 'version': '1.36.69'},
            {k: v for k, v in state().items() if k != 'location'},
            state(action='prepare'),
            state(status='downloading'),
            state(automatic=1),
            state(waitingSince='yesterday'),
            state(waitingSince=True),
            state(waitingSince=float('nan')),
            state(waitingSince=0),
            state(waitingSince=self.now + 301),
            state(lastRefusal='Model switch at /Users/private'),
            state(lastRefusal=''),
            state(refusals=-1),
            state(refusals=1.5),
            state(refusals=True),
            state(refusals=update_guard.MAX_REFUSALS + 1),
            state(location='/Volumes/BloomGauge'),
            {k: v for k, v in state().items() if k != 'blockingRule'},
            {k: v for k, v in state().items() if k != 'lastCheck'},
            state(blockingRule='front-app'),
            state(blockingRule=''),
            state(blockingRule=1),
            state(lastCheck=self.now + 301),
            state(lastCheck='an hour ago'),
            state(lastCheck=float('inf')),
            state(lastCheck=False),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.state.receive(bad)
        self.assertEqual(self.state.report_field(), good)

    def test_the_timing_field_says_when_it_last_checked_and_what_holds_it(self):
        self.assertIsNone(self.state.timing_field())
        self.state.receive(state())
        self.assertEqual(self.state.timing_field(), {'hoursSinceCheck': 31, 'blockingRule': 'idle'})
        self.assertEqual(self.state.timing_field(self.now + 3600)['hoursSinceCheck'], 32)
        for rule in sorted(update_guard.BLOCKING_RULES):
            self.state.receive(state(blockingRule=rule))
            self.assertEqual(self.state.timing_field()['blockingRule'], rule)
        # Never checked, nothing waiting: None and 'none'.
        self.state.receive(state(status='idle', waitingSince=None, lastCheck=None, blockingRule=None))
        self.assertEqual(self.state.timing_field(), {'hoursSinceCheck': None, 'blockingRule': 'none'})
        self.state.receive(state(lastCheck=1))
        self.assertEqual(self.state.timing_field()['hoursSinceCheck'], update_guard.MAX_WAITING_HOURS)
        self.state.receive(state(lastCheck=self.now + 200))
        self.assertEqual(self.state.timing_field()['hoursSinceCheck'], 0)
        # The report's updateState keeps its exact shape (the site checks it).
        self.assertEqual(
            set(self.state.report_field()),
            {'status', 'automatic', 'waitingHours', 'lastRefusal', 'refusals', 'location'},
        )

    def test_the_blocking_rules_are_the_apps(self):
        import re

        swift = (pathlib.Path(update_guard.__file__).parent / 'Updates.swift').read_text()
        cases = swift.split('enum BloomQuietRule: String, CaseIterable {', 1)[1].split('}', 1)[0]
        self.assertEqual(set(re.findall(r'[a-z]+', cases.replace('case', ''))), update_guard.BLOCKING_RULES)

    def test_every_collector_reason_is_a_refusal_code(self):
        """update_guard's own UpdateBlocked reasons are the first REFUSALS (Updates.swift keeps
        a code it knows; any other becomes 'other')."""
        import re

        source = pathlib.Path(update_guard.__file__).read_text()
        reasons = set(re.findall(r"UpdateBlocked\(\s*'([a-z-]+)'", source))
        self.assertGreaterEqual(len(reasons), 9)  # 'trial' went with demand following (beta 58)
        self.assertLessEqual(reasons, update_guard.REFUSALS)


class InstallRequestTests(unittest.TestCase):
    """The phone's Install now: asked here, handed to the app once in the reply to its next
    state, refused by the hard holds, lapsing after a few minutes."""

    def setUp(self):
        self.now = NOW
        self.state = NativeUpdateState(lambda: self.now)
        self.o = SimpleNamespace(
            lock=threading.RLock(),
            command_lock=threading.Lock(),
            stop=threading.Event(),
            state={'mode': 'demand'},
            worker=None,
            warmup_worker=None,
        )
        self.guard = UpdateGuard(self.o, lambda: self.now)

    def test_handed_over_once_while_an_update_waits(self):
        self.assertFalse(self.state.ask_install(self.guard))  # the app hasn't said anything
        self.state.receive(state(status='up-to-date', waitingSince=None))
        self.assertFalse(self.state.ask_install(self.guard))  # nothing waits
        self.state.receive(state())
        self.assertTrue(self.state.ask_install(self.guard))
        self.assertTrue(self.state.phone_view(True)['asked'])
        self.assertFalse(self.guard.active())  # asking reserves nothing
        self.assertEqual(self.state.receive(state()), {'ok': True, 'installNow': True})
        self.assertEqual(self.state.receive(state()), {'ok': True})  # once
        self.assertFalse(self.state.phone_view(True)['asked'])
        # 'blocked' (a person's install refused at restart) still waits: it may be asked again.
        self.state.receive(state(status='blocked'))
        self.assertTrue(self.state.ask_install(self.guard))
        self.assertEqual(self.state.receive(state(status='blocked'))['installNow'], True)

    def test_a_request_lapses_or_is_dropped_when_nothing_waits(self):
        self.state.receive(state())
        self.assertTrue(self.state.ask_install(self.guard))
        self.now += update_guard.INSTALL_REQUEST_SECONDS + 1
        self.assertFalse(self.state.phone_view(True)['asked'])
        self.assertEqual(self.state.receive(state()), {'ok': True})
        self.assertTrue(self.state.ask_install(self.guard))
        self.state.receive(state(status='installing'))  # already installing: dropped
        self.assertEqual(self.state.receive(state()), {'ok': True})
        self.assertTrue(self.state.ask_install(self.guard))
        self.now -= 1000  # a clock set back: no request from the future
        self.assertEqual(self.state.receive(state(waitingSince=self.now - 3600)), {'ok': True})

    def test_refused_by_the_hard_holds_in_plain_words(self):
        self.state.receive(state())
        for change, reason in (
            (lambda: self.o.state.update(pending={'model': 'x'}), 'model-switch'),
            (lambda: setattr(self.o, 'warmup_worker', SimpleNamespace(is_alive=lambda: True)), 'model-warmup'),
            (lambda: self.o.state.update(requestedModel='x'), 'queued-switch'),
            (lambda: self.o.command_lock.acquire(), 'provider-command'),
            (lambda: self.o.stop.set(), 'collector-stopping'),
        ):
            with self.subTest(reason=reason):
                self.setUp()
                self.state.receive(state())
                change()
                with self.assertRaises(UpdateBlocked) as caught:
                    self.state.ask_install(self.guard)
                self.assertEqual(caught.exception.reason, reason)
                self.assertNotIn('Terminal', str(caught.exception))
                self.assertFalse(self.state.phone_view(True)['asked'])
        # Another update's reservation (a quiet probe) is under way.
        self.setUp()
        self.state.receive(state())
        self.guard.action({'action': 'prepare', 'requestId': str(uuid.uuid4())})
        with self.assertRaises(UpdateBlocked) as caught:
            self.state.ask_install(self.guard)
        self.assertEqual(caught.exception.reason, 'update-in-progress')
        # Soft holds are not hard holds: a trial doesn't refuse it (the Mac's own check decides).
        self.setUp()
        self.state.receive(state())
        self.o.state['manager'] = {'excursion': {'target': 'big'}}
        self.assertTrue(self.state.ask_install(self.guard))

    def test_the_phone_view(self):
        self.assertEqual(
            self.state.phone_view(True),
            {'remote': True, 'waiting': False, 'status': None, 'waitingHours': None, 'asked': False},
        )
        self.state.receive(state())
        self.assertEqual(
            self.state.phone_view(False),
            {'remote': False, 'waiting': True, 'status': 'ready-to-install', 'waitingHours': 30, 'asked': False},
        )
        self.state.receive(state(status='installing'))
        view = self.state.phone_view(True)
        self.assertEqual((view['waiting'], view['status'], view['waitingHours']), (False, 'installing', None))


class UpdateHTTPTests(unittest.TestCase):
    setUp = test_remote.RemoteHTTPTests.setUp
    tearDown = test_remote.RemoteHTTPTests.tearDown
    read = test_remote.RemoteHTTPTests.read
    denied = test_remote.RemoteHTTPTests.denied

    def request(self, server, headers=None, data=None):
        return self.read(
            server,
            '/api/update/native',
            headers,
            json.dumps(data or {'action': 'prepare', 'requestId': str(uuid.uuid4())}).encode(),
        )

    def test_native_secret_local_origin_and_action_are_all_required(self):
        collector = self.local.RequestHandlerClass.collector
        collector.reputation.native_token = 'synthetic-native-token'
        headers = {
            'Content-Type': 'application/json',
            'X-Bloom-Action': 'update',
            'X-Bloom-Native': 'synthetic-native-token',
        }
        for server, denied in (
            (self.local, {k: v for k, v in headers.items() if k != 'X-Bloom-Native'}),
            (self.local, {**headers, 'X-Bloom-Action': 'optimizer'}),
            (self.local, {**headers, 'Origin': 'https://foreign.example'}),
            (
                self.phone,
                {**headers, **self.headers, 'Origin': 'https://' + test_remote.HOST + ':8443'},
            ),
        ):
            with self.assertRaises(urllib.error.HTTPError) as result:
                self.request(server, denied)
            self.assertEqual(result.exception.code, 403)
            self.assertFalse(collector.optimizer.update_guard.active())
        with self.request(self.local, headers) as response:
            reply = json.load(response)
            self.assertTrue(reply['ready'])
        with self.request(
            self.local, headers, {'action': 'commit', 'lease': reply['lease']}
        ) as response:
            self.assertTrue(json.load(response)['ready'])
        with self.request(
            self.local, headers, {'action': 'release', 'lease': reply['lease']}
        ) as response:
            self.assertTrue(json.load(response)['released'])

    def test_busy_and_invalid_requests_fail_closed_preview_only_reserves(self):
        collector = self.local.RequestHandlerClass.collector
        collector.reputation.native_token = 'synthetic-native-token'
        headers = {
            'Content-Type': 'application/json',
            'X-Bloom-Action': 'update',
            'X-Bloom-Native': 'synthetic-native-token',
        }
        collector.optimizer.state['pending'] = {'model': 'fixture'}
        with self.assertRaises(urllib.error.HTTPError) as result:
            self.request(self.local, headers)
        self.assertEqual(result.exception.code, 409)
        self.assertEqual(json.load(result.exception)['reason'], 'model-switch')
        collector.optimizer.state.pop('pending')
        with self.assertRaises(urllib.error.HTTPError) as result:
            self.request(
                self.local,
                headers,
                {'action': 'prepare', 'requestId': str(uuid.uuid4()), 'force': True},
            )
        self.assertEqual(result.exception.code, 400)
        self.local.RequestHandlerClass.setup_preview = True
        before = copy.deepcopy(collector.optimizer.state)
        with self.request(self.local, headers) as response:
            self.assertTrue(json.load(response)['ready'])
        self.assertEqual(collector.optimizer.state, before)
        self.assertFalse(collector.optimizer.stop.is_set())

    def test_the_app_tells_the_collector_its_update_state_without_reserving(self):
        collector = self.local.RequestHandlerClass.collector
        collector.reputation.native_token = 'synthetic-native-token'
        headers = {
            'Content-Type': 'application/json',
            'X-Bloom-Action': 'update',
            'X-Bloom-Native': 'synthetic-native-token',
        }
        body = state(waitingSince=int(time.time()) - 2 * 3600)
        with self.assertRaises(urllib.error.HTTPError) as result:
            unsigned = {k: v for k, v in headers.items() if k != 'X-Bloom-Native'}
            self.request(self.local, unsigned, body)
        self.assertEqual(result.exception.code, 403)
        self.assertIsNone(collector.update_state.report_field())
        with self.request(self.local, headers, body) as response:
            self.assertEqual(json.load(response), {'ok': True})
        self.assertEqual(collector.update_state.timing_field()['blockingRule'], 'idle')
        self.assertFalse(collector.optimizer.update_guard.active())
        field = collector.update_state.report_field()
        self.assertEqual((field['waitingHours'], field['lastRefusal']), (2, 'model-switch'))
        with self.assertRaises(urllib.error.HTTPError) as result:
            self.request(self.local, headers, state(status='anything'))
        self.assertEqual(result.exception.code, 400)
        self.assertEqual(collector.update_state.report_field(), field)
        # The longest state the app sends fits the route's 256-byte limit.
        longest = state(
            status='update-available',
            automatic=False,
            waitingSince=99_999_999_999,
            lastRefusal='reservation-expired',
            refusals=update_guard.MAX_REFUSALS,
            lastCheck=99_999_999_999,
            blockingRule='settle',
        )
        self.assertLessEqual(len(json.dumps(longest, separators=(',', ':'))), 240)

    def phone_headers(self):
        return {
            **self.headers,
            'Content-Type': 'application/json',
            'X-Bloom-Action': 'update-install',
            'Origin': 'https://' + test_remote.HOST + ':8443',
        }

    def install(self, server, headers, data=b'{"action":"install"}'):
        return self.read(server, '/api/update/install', headers, data)

    def test_the_phone_sees_a_waiting_update_and_asks_for_install_now(self):
        collector = self.local.RequestHandlerClass.collector
        native = {
            'Content-Type': 'application/json',
            'X-Bloom-Action': 'update',
            'X-Bloom-Native': 'synthetic-native-token',
        }
        collector.reputation.native_token = 'synthetic-native-token'
        # Nothing said yet: nothing waits, and Install now has nothing to install.
        with self.read(self.phone, '/api/update/install', self.headers) as response:
            self.assertEqual(json.load(response)['waiting'], False)
        with self.assertRaises(urllib.error.HTTPError) as result:
            self.install(self.phone, self.phone_headers())
        self.assertEqual(result.exception.code, 409)
        self.assertEqual(json.load(result.exception)['error'], 'No update is waiting on this Mac.')
        waiting = state(waitingSince=int(time.time()) - 3 * 3600, lastCheck=int(time.time()) - 3 * 3600)
        with self.request(self.local, native, waiting) as response:
            self.assertEqual(json.load(response), {'ok': True})
        with self.read(self.phone, '/api/update/install', self.headers) as response:
            view = json.load(response)
        self.assertEqual((view['remote'], view['waiting'], view['waitingHours'], view['asked']), (True, True, 3, False))
        with self.read(self.local, '/api/update/install') as response:
            self.assertEqual(json.load(response)['remote'], False)
        # The owner's phone, its Origin and this route's action header; never the Mac's page.
        for server, headers in (
            (self.phone, {**self.phone_headers(), 'Origin': 'https://foreign.example'}),
            (self.phone, {k: v for k, v in self.phone_headers().items() if k != 'Origin'}),
            (self.phone, {**self.phone_headers(), 'Tailscale-User-Login': 'other@example.com'}),
            (self.phone, {**self.phone_headers(), 'X-Bloom-Action': 'update'}),
            (self.local, {'Content-Type': 'application/json', 'X-Bloom-Action': 'update-install'}),
        ):
            with self.subTest(headers=headers):
                self.denied(server, '/api/update/install', headers, b'{"action":"install"}')
        for bad in (b'{"action":"check"}', b'{"action":"install","force":true}', b'[]', b'x' * 65):
            with self.subTest(bad=bad), self.assertRaises(urllib.error.HTTPError) as result:
                self.install(self.phone, self.phone_headers(), bad)
            self.assertEqual(result.exception.code, 400)
        self.assertFalse(collector.update_state.phone_view(True)['asked'])
        # A model switch: refused at once, in plain words, and nothing is asked.
        collector.optimizer.state['pending'] = {'model': 'fixture'}
        with self.assertRaises(urllib.error.HTTPError) as result:
            self.install(self.phone, self.phone_headers())
        self.assertEqual(result.exception.code, 409)
        refusal = json.load(result.exception)
        self.assertEqual(refusal['code'], 'model-switch')
        self.assertEqual(refusal['error'], 'A model switch is in progress. Let it finish, then try the update again.')
        self.assertFalse(refusal['asked'])
        collector.optimizer.state.pop('pending')
        with self.install(self.phone, self.phone_headers()) as response:
            self.assertTrue(json.load(response)['asked'])
        self.assertFalse(collector.optimizer.update_guard.active())
        # The app's next state carries it, once; the app runs Install Update Now.
        with self.request(self.local, native, waiting) as response:
            self.assertEqual(json.load(response), {'ok': True, 'installNow': True})
        with self.request(self.local, native, waiting) as response:
            self.assertEqual(json.load(response), {'ok': True})

    def test_the_setup_preview_and_an_app_without_updates_offer_nothing(self):
        self.local.RequestHandlerClass.setup_preview = True
        try:
            with self.assertRaises(urllib.error.HTTPError) as result:
                self.read(self.local, '/api/update/install')
            self.assertEqual(result.exception.code, 404)
        finally:
            self.local.RequestHandlerClass.setup_preview = False
        self.local.RequestHandlerClass.collector.update_state = None
        with self.assertRaises(urllib.error.HTTPError) as result:
            self.read(self.phone, '/api/update/install', self.headers)
        self.assertEqual(result.exception.code, 404)
        self.denied(self.phone, '/api/update/install', self.phone_headers(), b'{"action":"install"}')


if __name__ == '__main__':
    unittest.main()
