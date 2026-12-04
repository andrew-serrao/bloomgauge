"""Explicit On intent, idempotent requests, cancellation and cached controls."""

import copy
import threading
import time
import unittest
import uuid
from unittest.mock import Mock, patch
import optimizer_control as control_module
from optimizer_control import OptimizerControl, PLAN_FIELDS
from model_readiness import session_key
from model_combinations import selection_key
from demand_targets import GEMMA
import test_optimizer as fixtures


class ControlTests(unittest.TestCase):
    setUp_fixture = fixtures.ControllerTests.setUp
    tearDown = fixtures.ControllerTests.tearDown

    def setUp(self):
        self.setUp_fixture()
        self.o.state.update(mode='observe', endsAt=None)
        self.o.save()
        self.control = self.o.automatic_control
        self.provider_status = 'running'
        self.o.provider_control.inspect = Mock(side_effect=self.provider)
        self.control.projection(time.time())
        self.o.snapshot.side_effect = AssertionError('Controls must not read analytics')
        self.o.store.summary = Mock(
            side_effect=AssertionError('History is deliberately unavailable')
        )

    def provider(self):
        model, options, environment = self.o.read_options()
        return {
            'status': self.provider_status,
            'version': self.o.control_version(),
            'controlVersion': self.o.control_version(),
            'model': model,
            'options': options,
            'environment': environment,
            'raw': copy.deepcopy(self.o.raw),
            'disabled': self.provider_status == 'stopped',
        }

    def request(self, enabled=True, **changes):
        view = self.control.snapshot()
        return {
            'action': 'set-automatic',
            'enabled': enabled,
            'requestId': str(uuid.uuid4()),
            'expectedControl': view['controlVersion'],
            **changes,
        }

    def enable(self, **changes):
        data = self.request(**changes)
        self.control.action(data)
        return data

    def test_cached_get_and_post_never_run_analytics_network_or_provider_checks(self):
        with patch.object(
            self.o.provider_control, 'inspect', side_effect=AssertionError('No inspection in HTTP')
        ):
            start = time.monotonic()
            for _ in range(100):
                self.control.snapshot()
            data = self.enable()
            result = self.control.snapshot()
            self.assertLess(time.monotonic() - start, 0.5)
        self.assertEqual(result['lastRequestId'], data['requestId'])
        self.assertEqual(result['automatic']['phase'], 'waiting')
        self.assertEqual(self.o.state['mode'], 'observe')
        self.o.store.summary.assert_not_called()
        self.o.snapshot.assert_not_called()
        self.o.runner.assert_not_called()
        self.net.fetch.assert_not_called()

    def test_warm_saved_plan_enables_without_changing_pool_policy_dates_or_history(self):
        before = copy.deepcopy(self.o.state)
        data = self.enable()
        self.control.tick()
        self.assertEqual(self.o.state['mode'], 'demand')
        for key in PLAN_FIELDS:
            self.assertEqual(self.o.state.get(key), before.get(key), key)
        result = self.control.snapshot()
        self.assertEqual(result['automatic']['phase'], 'active')
        self.assertEqual(result['actualMode'], 'demand')
        self.assertEqual(result['operation']['id'], data['requestId'])
        self.o.runner.assert_not_called()
        self.o.snapshot.assert_not_called()

    def test_manual_revokes_pending_on_and_old_post_never_replays(self):
        data = self.enable()
        self.control.action(self.request(False))
        self.control.tick()
        self.control.action(data)
        self.control.tick()
        self.assertEqual(self.o.state['mode'], 'observe')
        self.assertEqual(self.control.snapshot()['automatic']['mode'], 'manual')
        self.assertEqual(self.control.operation['status'], 'cancelled')
        self.o.runner.assert_not_called()

    def test_same_id_different_payload_and_stale_version_cannot_mutate(self):
        data = self.enable()
        with self.assertRaisesRegex(ValueError, 'already used'):
            self.control.action({**data, 'enabled': False})
        self.control.cancel('Cancelled fixture')
        with self.assertRaisesRegex(ValueError, 'status changed'):
            self.control.action(self.request(expectedControl='stale'))
        self.assertEqual(self.o.state['mode'], 'observe')

    def test_status_names_the_effective_strategy(self):
        # A saved policy without the key runs the manager (the default); the On card reads this.
        self.o.state['demandPolicy'].pop('managerStrategy', None)
        self.control.projection(time.time())
        self.assertEqual(self.control.snapshot()['strategy'], 'manager')
        self.legacy()
        self.assertEqual(self.control.snapshot()['strategy'], 'legacy')
        self.assertEqual(OptimizerControl(self.o).snapshot()['strategy'], 'legacy')

    def legacy(self):
        # Legacy demand following waits for a warm model before On; the manager does not
        # (test_manager.AndrewSep27Tests).
        self.o.state['demandPolicy'] = {**self.o.state['demandPolicy'], 'managerStrategy': 0}
        self.o.save()
        self.control.projection(time.time())

    def test_cold_readiness_waits_then_manual_prevents_late_enable(self):
        self.legacy()
        self.o.warmup = {}
        self.o.raw['warm_models'] = []
        self.o.read_state.return_value = copy.deepcopy(self.o.raw)
        self.enable()
        self.control.tick()
        self.assertEqual(self.control.snapshot()['automatic']['phase'], 'waiting')
        self.assertEqual(self.o.state['mode'], 'observe')
        self.control.action(self.request(False))
        self.o.raw['warm_models'] = ['a']
        self.o.read_state.return_value = copy.deepcopy(self.o.raw)
        self.o.warmup = {
            'session': session_key(self.o.raw),
            'model': 'a',
            'status': 'ready',
            'verifiedAt': self.now - 1,
        }
        self.control.tick()
        self.assertEqual(self.o.state['mode'], 'observe')

    def test_stopped_start_is_once_then_verified_warmth_resumes_same_plan(self):
        self.provider_status = 'stopped'
        self.o.live['provider']['online'] = False
        self.control.projection(time.time())
        before = copy.deepcopy(self.o.state)

        def start(data, source, automatic_id=None):
            self.assertTrue(self.control.intent_current(automatic_id))
            self.o.pause_internal('Explicit start', keep_automatic_intent=automatic_id)
            self.o.state['providerResult'] = {'id': data['requestId'], 'status': 'working'}

        self.o.provider_control.action = Mock(side_effect=start)
        data = self.enable(expectedProvider=self.control.snapshot()['providerVersion'])
        self.control.tick()
        self.control.tick()
        self.o.provider_control.action.assert_called_once()
        self.assertEqual(self.control.snapshot()['automatic']['phase'], 'starting')
        self.provider_status = 'running'
        self.o.live['provider']['online'] = True
        self.o.raw.update(pid=2, started_at=self.now - 3)
        self.o.read_state.return_value = copy.deepcopy(self.o.raw)
        self.o.identity_session = (self.o.raw['started_at'], self.o.raw['pid'])
        self.o.warmup = {
            'session': session_key(self.o.raw),
            'model': 'a',
            'status': 'ready',
            'verifiedAt': self.now - 1,
        }
        self.o.state['providerResult'] = {'id': data['requestId'], 'status': 'completed'}
        self.control.tick()
        self.control.action(data)
        self.control.tick()
        self.assertEqual(self.o.state['mode'], 'demand')
        for key in PLAN_FIELDS:
            self.assertEqual(self.o.state.get(key), before.get(key), key)
        self.o.provider_control.action.assert_called_once()

    def test_expiry_and_changes_revoke_intent_without_enable(self):
        for kind in ('expired', 'account', 'device', 'plan', 'launch', 'session'):
            with self.subTest(kind=kind):
                case = ControlTests()
                case.setUp()
                self.addCleanup(case.tearDown)
                if kind == 'expired':
                    case.legacy()  # the Manager's On over a running Darkbloom waits on (below)
                case.enable()
                if kind == 'expired':
                    case.control.operation['expiresAt'] = time.time() - 1
                elif kind == 'account':
                    case.o.live['account'] = 'other'
                elif kind == 'device':
                    case.o.live['device'] = 'other'
                elif kind == 'plan':
                    case.o.state['models'] = ['a', 'c']
                elif kind == 'launch':
                    case.o.read_options.return_value = (
                        'a',
                        ['--local-endpoint', '--port', '9000'],
                        {},
                    )
                else:
                    case.o.raw['pid'] = 2
                case.control.tick()
                self.assertEqual(case.control.snapshot()['automatic']['phase'], 'blocked')
                self.assertEqual(case.o.state['mode'], 'observe')
                case.o.runner.assert_not_called()

    def queue_manual(self):
        data = {
            'action': 'switch',
            'model': 'b',
            'requestId': str(uuid.uuid4()),
            'expectedSession': session_key(self.o.raw),
        }
        self.o.manual_action(data)
        return data

    def test_real_manual_selection_then_cancel_never_revives_on(self):
        self.enable()
        data = self.queue_manual()
        self.assertEqual(self.control.operation['status'], 'cancelled')
        self.o.manual_action({'action': 'cancel', 'requestId': data['requestId']})
        self.control.tick()
        self.assertEqual(self.o.state['mode'], 'observe')
        self.assertIsNone(self.o.state.get('requestedModel'))
        self.assertEqual(
            [
                c.args[0]
                for c in self.o.runner.call_args_list
                if c.args[0] != ['/usr/bin/sudo', '-n', '-ll', '/usr/sbin/purge']
            ],
            [],
        )

    def test_manual_selection_during_readiness_prevents_final_enable(self):
        self.enable()
        original = self.o.demand_resume_context

        def admitted(*args):
            result = original(*args)
            self.queue_manual()
            return result

        self.o.demand_resume_context = admitted
        self.control.tick()
        self.assertEqual(self.control.operation['status'], 'cancelled')
        self.assertEqual(self.o.state['mode'], 'observe')
        self.assertEqual(self.o.state['requestedModel'], 'b')
        self.assertEqual(self.o.state['requestedKind'], 'manual')
        self.assertEqual(
            [
                c.args[0]
                for c in self.o.runner.call_args_list
                if c.args[0] != ['/usr/bin/sudo', '-n', '-ll', '/usr/sbin/purge']
            ],
            [],
        )

    def test_new_pending_command_or_lost_warm_proof_is_rechecked_at_commit(self):
        for change in ('pending', 'warm'):
            with self.subTest(change=change):
                case = ControlTests()
                case.setUp()
                self.addCleanup(case.tearDown)
                if change == 'warm':
                    case.legacy()
                case.enable()
                original = case.o.demand_resume_context

                def admitted(*args):
                    result = original(*args)
                    if change == 'pending':
                        case.o.state['pending'] = {'kind': 'provider'}
                    else:
                        case.o.warmup = {}
                        case.o.raw['warm_models'] = []
                    return result

                case.o.demand_resume_context = admitted
                case.control.tick()
                self.assertEqual(case.o.state['mode'], 'observe')
                self.assertNotEqual(case.control.operation['status'], 'active')
                case.o.runner.assert_not_called()

    def test_stale_cache_still_allows_bound_manual_and_async_refresh(self):
        self.enable()
        with self.control.cache_lock:
            self.control.view['at'] = time.time() - 16
        self.control.action(self.request(False))
        self.assertEqual(self.control.operation['status'], 'cancelled')
        refresh = {
            'action': 'refresh',
            'requestId': str(uuid.uuid4()),
            'expectedControl': 'older-view',
        }
        self.control.action(refresh)
        self.assertEqual(self.o.next_identity, 0)
        self.assertEqual(self.o.next_discovery, 0)
        self.control.tick()
        self.assertEqual(self.o.state['mode'], 'observe')
        self.o.runner.assert_not_called()

    def test_old_manual_token_cannot_cancel_a_new_on(self):
        old_manual = self.request(False)
        self.enable()
        with self.assertRaisesRegex(ValueError, 'status changed'):
            self.control.action(old_manual)
        self.assertEqual(self.control.operation['status'], 'pending')

    def test_real_manual_inspection_does_not_hold_optimizer_lock(self):
        entered = threading.Event()
        release = threading.Event()
        original = self.o.provider_control.inspect

        def slow():
            entered.set()
            release.wait(2)
            return original()

        self.o.provider_control.inspect = slow
        worker = threading.Thread(target=self.queue_manual)
        worker.start()
        try:
            self.assertTrue(entered.wait(1))
            self.assertTrue(self.o.lock.acquire(timeout=0.2))
            self.o.lock.release()
            self.control.snapshot()
        finally:
            release.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(self.o.state['requestedModel'], 'b')
        self.assertEqual(
            [
                c.args[0]
                for c in self.o.runner.call_args_list
                if c.args[0] != ['/usr/bin/sudo', '-n', '-ll', '/usr/sbin/purge']
            ],
            [],
        )

    def test_clock_change_cannot_extend_the_bounded_intent(self):
        self.legacy()
        self.enable()
        with patch('optimizer_control.time.monotonic', return_value=self.control.deadline + 1):
            self.control.tick()
        self.assertEqual(self.control.snapshot()['automatic']['phase'], 'blocked')
        self.assertEqual(self.o.state['mode'], 'observe')

    def test_manager_on_over_a_running_darkbloom_outlives_the_intent_limit(self):
        # Oct 24: the 600 s limit is a provider Start's; the Manager's On over a Darkbloom that
        # runs is never blocked by it ('timeout' read as Manual on Andrew's Mac).
        self.enable()
        self.control.operation['expiresAt'] = time.time() - 1
        with patch('optimizer_control.time.monotonic', return_value=self.control.deadline + 1):
            self.control.tick()
        self.assertEqual(self.o.state['mode'], 'demand', self.control.operation)

    def test_manager_on_wait_that_never_clears_ends_in_a_plain_blocker(self):
        # Review Oct 24: a wait refusal that repeats (a catalog that keeps failing) gets
        # MANAGER_ON_ROUNDS more windows, then a blocker naming why, never 'waiting' for ever.
        from provider_control import Refusal

        def catalog(*args):
            raise Refusal('The model catalog could not be read.', 'catalog', 'retry', wait=True)

        self.enable()
        self.o.demand_resume_context = catalog
        self.control.tick()
        self.assertEqual(self.control.operation['status'], 'waiting')
        for _ in range(control_module.MANAGER_ON_ROUNDS + 1):
            self.control.operation['expiresAt'] = time.time() - 1
            with patch('optimizer_control.time.monotonic', return_value=self.control.deadline + 1):
                self.control.tick()
        self.assertEqual(self.control.operation['extended'], control_module.MANAGER_ON_ROUNDS)
        self.assertEqual(self.control.snapshot()['automatic']['phase'], 'blocked')
        self.assertIn('The model catalog could not be read.', self.control.operation['detail'])
        self.assertNotIn('waiting: Waiting', self.control.operation['detail'])
        self.assertEqual(self.o.state['mode'], 'observe')

    def test_restart_receipt_blocks_pending_intent_and_replay(self):
        data = self.enable()
        self.control = self.o.automatic_control = OptimizerControl(self.o)
        self.control.projection(time.time())
        self.assertEqual(self.control.snapshot()['automatic']['phase'], 'blocked')
        self.control.action(data)
        self.control.tick()
        self.assertEqual(self.o.state['mode'], 'observe')
        self.o.runner.assert_not_called()

    def run_out_the_clock(self):
        # A Manager On over a running Darkbloom waits MANAGER_ON_ROUNDS more windows before it
        # blocks, and only while something keeps it waiting (here a catalog that never reads).
        from provider_control import Refusal

        def catalog(*args):
            raise Refusal('The model catalog could not be read.', 'catalog', 'retry', wait=True)

        self.o.demand_resume_context = catalog
        self.control.tick()
        self.assertEqual(self.control.operation['status'], 'waiting')
        for _ in range(control_module.MANAGER_ON_ROUNDS + 1):
            self.control.operation['expiresAt'] = time.time() - 1
            with patch('optimizer_control.time.monotonic', return_value=self.control.deadline + 1):
                self.control.tick()
        self.assertEqual(self.control.operation['status'], 'blocked')

    def test_a_blocked_on_stops_showing_after_thirty_minutes(self):
        self.enable()
        self.run_out_the_clock()
        blocked_at = self.control.operation['blockedAt']
        self.assertAlmostEqual(blocked_at, time.time(), delta=60)
        self.control.projection(blocked_at + 5)
        shown = self.control.snapshot()['automatic']
        self.assertEqual(shown['blocker']['code'], 'timeout')
        self.assertIs(shown.get('failedOn'), True)
        self.assertEqual(shown['intentId'], self.control.operation['id'])
        # Later the failed On is gone; any blocker left is a live one (a stale catalog here).
        self.control.projection(blocked_at + control_module.BLOCKED_SECONDS + 5)
        shown = self.control.snapshot()['automatic']
        self.assertNotEqual((shown.get('blocker') or {}).get('code'), 'timeout')
        self.assertNotIn('timed out', shown['detail'])
        self.assertNotIn('failedOn', shown)

    def test_only_a_failed_on_is_flagged_not_a_live_blocker(self):
        # The Control tab lands on a failed turn-on (failedOn). A live problem, a model catalog
        # that won't read, reads phase 'blocked' as well and must not open that screen.
        fresh = self.o.discovery_at
        self.o.discovery_at = 0
        live = self.control.projection(time.time())['automatic']
        self.assertEqual((live['phase'], live['blocker']['code']), ('blocked', 'catalog'))
        self.assertNotIn('failedOn', live)
        self.assertNotIn('intentId', live)
        self.o.discovery_at = fresh
        self.control.projection(time.time())
        self.enable()
        self.run_out_the_clock()
        failed = self.control.projection(time.time())['automatic']
        self.assertEqual(failed['phase'], 'blocked')
        self.assertIs(failed.get('failedOn'), True)

    def test_a_blocked_on_saved_without_a_time_ages_from_its_request(self):
        self.enable()
        self.run_out_the_clock()
        del self.control.operation['blockedAt']
        at = self.control.operation['at']
        self.control.projection(at + control_module.BLOCKED_SECONDS + 5)
        shown = self.control.snapshot()['automatic']
        self.assertNotEqual((shown.get('blocker') or {}).get('code'), 'timeout')

    def test_first_plan_is_reviewed_once_and_saved_plan_rejects_replacement(self):
        self.o.state.update(startedAt=None, models=[], originalModel=None)
        self.control.projection(time.time())
        with self.assertRaisesRegex(ValueError, 'Review one'):
            self.enable()
        self.enable(models=['a', 'b'], demandPolicy={'targetUsdPerHour': 0.15})
        self.control.tick()
        self.assertEqual(self.o.state['mode'], 'demand')
        self.assertEqual(self.o.state['models'], ['a', 'b'])
        self.o.pause_automatic()
        self.control.projection(time.time())
        with self.assertRaisesRegex(ValueError, 'without replacing'):
            self.enable(models=['a', 'b'])
        self.o.snapshot.assert_not_called()

    def test_slow_service_and_readiness_do_not_hold_optimizer_lock_or_allow_late_enable(self):
        self.enable()
        entered = threading.Event()
        release = threading.Event()
        original = self.o.demand_resume_context

        def slow(*args):
            entered.set()
            release.wait(2)
            return original(*args)

        self.o.demand_resume_context = slow
        worker = threading.Thread(target=self.control.advance, args=(time.time(),))
        worker.start()
        try:
            self.assertTrue(entered.wait(1))
            self.assertTrue(self.o.lock.acquire(timeout=0.2))
            self.o.lock.release()
            self.assertEqual(self.control.snapshot()['automatic']['mode'], 'on')
            self.control.action(self.request(False))
        finally:
            release.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(self.o.state['mode'], 'observe')

    def test_unavailable_on_always_explains_identity_scope_or_catalog(self):
        cases = ('identity', 'model-scope', 'catalog', 'saved-pool')
        for code in cases:
            with self.subTest(code=code):
                case = ControlTests()
                case.setUp()
                self.addCleanup(case.tearDown)
                if code == 'identity':
                    case.o.live['account'] = ''
                elif code == 'model-scope':
                    # The manager holds a pair without gemma; gemma is served alone. With no
                    # takeover target (test_manager_takeover: On takes over when there is one).
                    patcher = patch('manager.takeover_target', return_value=None)
                    patcher.start()
                    self.addCleanup(patcher.stop)
                    case.o.read_options.return_value = (
                        selection_key([GEMMA, 'b']),
                        ['--local-endpoint'],
                        {},
                    )
                    # Darkbloom serves what the launch agent names (the control view reads
                    # what Darkbloom advertises first).
                    case.o.raw['advertised_models'] = [GEMMA, 'b']
                elif code == 'catalog':
                    case.o.discovery_at = 0
                else:
                    case.o.state['models'] = ['b']
                view = case.control.projection(time.time())
                self.assertFalse(view['automatic']['canEnable'])
                self.assertEqual(view['automatic']['blocker']['code'], code)
                self.assertNotIn('failedOn', view['automatic'])  # live, not a failed On
                self.assertNotEqual(
                    view['automatic']['detail'], 'Manual mode. The current model keeps serving.'
                )

    def test_manager_turns_on_with_one_model(self):
        self.o.state.update(startedAt=None, models=[], originalModel=None)
        self.control.projection(time.time())
        self.enable(models=['a'])
        self.control.tick()
        self.assertEqual(self.o.state['mode'], 'demand')
        self.assertEqual(self.o.state['models'], ['a'])
        self.assertNotIn('failedOn', self.control.projection(time.time())['automatic'])

    def test_manager_turns_on_and_holds_a_pair_without_gemma(self):
        pair = selection_key(['a', 'b'])
        self.o.read_options.return_value = (pair, ['--local-endpoint', '--port', '8000'], {})
        self.o.raw.update(advertised_models=['a', 'b'], warm_models=['a', 'b'])
        self.o.read_state.return_value = copy.deepcopy(self.o.raw)
        view = self.control.projection(time.time())
        self.assertTrue(view['automatic']['canEnable'], view['automatic'])
        self.enable()
        self.control.tick()
        self.assertEqual(self.o.state['mode'], 'demand', self.control.operation)
        self.assertEqual(self.o.state['expectedModel'], pair)
        decision = self.o.demand_decision(time.time())
        self.assertIsNone(decision['controlError'])
        self.assertIsNone(decision['target'])
        # Following starts from what serves (1.66: no home model), the pair included.
        self.assertTrue(decision['reason'].startswith('Running '), decision['reason'])
        self.assertIn('a + b', decision['reason'])

    def test_knobs_bloomkeeper_cannot_model_stop_automatic_moves_not_on(self):
        options = ['--local-endpoint', '--port', '8000']
        self.o.read_options.return_value = ('a', options, {'DARKBLOOM_MEM_CAP_FRACTION': '0.8'})
        self.control.projection(time.time())
        self.enable()
        self.control.tick()
        # The manager turns on and holds: its watchdog and restores keep working.
        self.assertEqual(self.o.state['mode'], 'demand', self.control.operation)
        decision = self.o.demand_decision(time.time())
        self.assertIn('DARKBLOOM_MEM_CAP_FRACTION', decision['controlError'])
        self.assertIsNone(decision['target'])
        # What Darkbloom's installer itself writes into the launch agent is fine.
        self.o.read_options.return_value = ('a', options, {'DARKBLOOM_PREFIX_CACHE': '0'})
        self.assertIsNone(self.o.demand_decision(time.time())['controlError'])

    def test_legacy_on_is_still_refused_when_moves_cannot_be_modelled(self):
        self.legacy()
        self.o.read_options.return_value = (
            'a',
            ['--local-endpoint', '--port', '8000'],
            {'DARKBLOOM_ACTIVATION_RESERVE_GB': '8'},
        )
        self.control.projection(time.time())
        # Oct 24: On's own admission refuses it for good, so the card blocks On before it starts.
        automatic = self.control.snapshot()['automatic']
        self.assertFalse(automatic['canEnable'])
        self.assertEqual(automatic['blocker']['code'], 'provider-config')
        with self.assertRaisesRegex(ValueError, 'DARKBLOOM_ACTIVATION_RESERVE_GB'):
            self.enable()
        self.assertEqual(self.o.state['mode'], 'observe')
        self.assertIsNone(self.control.operation)

    def test_failed_intent_persistence_dispatches_nothing(self):
        with patch.object(self.control, 'save', side_effect=OSError('fixture failure')):
            with self.assertRaises(OSError):
                self.enable()
        self.assertIsNone(self.control.operation)
        self.assertEqual(self.control.requests, [])
        self.o.runner.assert_not_called()

    def test_manual_save_failure_is_not_acknowledged_as_an_accepted_request(self):
        self.enable()
        self.control.tick()
        before = self.control.snapshot()['lastRequestId']
        data = self.request(False)
        with patch.object(self.o, 'save', side_effect=OSError('fixture disk failure')):
            with self.assertRaises(OSError):
                self.control.action(data)
        self.assertEqual(self.control.snapshot()['lastRequestId'], before)
        self.assertEqual(self.o.state['mode'], 'demand')

    def test_update_change_prevents_late_enable(self):
        self.enable()
        with patch.object(
            self.o.update_guard,
            'require_available',
            side_effect=ValueError('Fixture admission denied'),
        ):
            self.control.tick()
        self.assertEqual(self.o.state['mode'], 'observe')
        self.assertEqual(self.control.snapshot()['automatic']['phase'], 'blocked')
        self.o.runner.assert_not_called()

    def test_slow_service_projection_leaves_cached_get_and_optimizer_lock_available(self):
        entered = threading.Event()
        release = threading.Event()
        original = self.o.provider_control.inspect

        def slow():
            entered.set()
            release.wait(2)
            return original()

        self.o.provider_control.inspect = slow
        worker = threading.Thread(target=self.control.projection, args=(time.time(),))
        worker.start()
        try:
            self.assertTrue(entered.wait(1))
            self.assertTrue(self.o.lock.acquire(timeout=0.2))
            self.o.lock.release()
            before = time.monotonic()
            self.control.snapshot()
            self.assertLess(time.monotonic() - before, 0.1)
        finally:
            release.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())

    def test_legacy_response_analytics_does_not_hold_optimizer_lock(self):
        entered = threading.Event()
        release = threading.Event()

        def slow():
            entered.set()
            release.wait(2)
            return {}

        self.o.snapshot.side_effect = slow
        worker = threading.Thread(
            target=self.o.control_action,
            args=({'action': 'pause', 'expectedControl': self.o.control_version()},),
        )
        worker.start()
        try:
            self.assertTrue(entered.wait(1))
            self.assertTrue(self.o.lock.acquire(timeout=0.2))
            self.o.lock.release()
            self.assertEqual(self.control.snapshot()['automatic']['mode'], 'manual')
        finally:
            release.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())


class OutsideRestartWarmupTests(unittest.TestCase):
    """B57 report (Oct 8): Darkbloom 0.9.18 restarted itself, BloomGauge's warm-up result stayed
    on the old session, and Models read "Waiting to check the serving model's warm-up" and "Not
    earning since 10:51 PM" all night on a Mac that was serving. The page now reads Darkbloom's
    own daemon-state for such a session; optimizer.warmup (Guardian, the ladder) is untouched."""

    setUp_fixture = fixtures.ControllerTests.setUp
    tearDown = fixtures.ControllerTests.tearDown
    setUp = ControlTests.setUp
    provider = ControlTests.provider

    def restart(self, **changes):
        # A new provider session BloomGauge didn't make: new pid and start time.
        self.o.raw.update(pid=2, started_at=time.time() - 60, written_at=time.time(), **changes)
        self.o.read_state.return_value = copy.deepcopy(self.o.raw)

    def views(self):
        self.control.projection(time.time())
        return self.control.snapshot()['warmup'], self.o.warmup_snapshot()

    def test_restart_with_the_model_warm_reads_ready_from_darkbloom(self):
        before = copy.deepcopy(self.o.warmup)
        self.restart()
        view, snap = self.views()
        self.assertEqual(
            view,
            {'status': 'ready', 'detail': control_module.PASSIVE_WARM, 'passive': True},
        )
        self.assertEqual(snap['status'], 'ready')
        self.assertTrue(snap['passive'])
        self.assertEqual(snap['model'], 'a')
        # What Guardian, the stall ladder and statistics read is unchanged: no new 'ready'.
        self.assertEqual(self.o.warmup, before)
        self.assertNotEqual(self.o.warmup['session'], session_key(self.o.raw))

    def test_restart_with_the_model_not_loaded_waits_in_true_words(self):
        self.restart(warm_models=[])
        for value in self.views():
            self.assertEqual(value['status'], 'waiting')
            self.assertEqual(value['detail'], 'Waiting for Darkbloom to load the model.')
        self.restart(warm_models=['a'], trust={'status': 'offline'})
        for value in self.views():
            self.assertEqual(value['detail'], 'Waiting for Darkbloom to come online.')
        self.restart(
            trust={
                'status': 'online',
                'trust_level': 'self_signed',
                'authorization': {'path': 'none', 'reason': 'app_attest_qualification_required'},
            }
        )
        for value in self.views():
            self.assertEqual(value['status'], 'waiting')
            self.assertIn('still clearing this Mac', value['detail'])

    def test_a_stale_reading_or_bloomgauges_own_change_keeps_the_old_wait(self):
        unchecked = 'Waiting to check the serving model’s warm-up.'
        self.restart()
        stale = {**self.o.raw, 'written_at': time.time() - 60}
        provider = {'status': 'running', 'raw': stale}
        self.assertEqual(
            control_module.warmup_view(self.o.warmup, provider, stale, 'a')['detail'], unchecked
        )
        # BloomGauge's own switch, start or warm-up: its own check follows, so no passive word.
        fresh = {'status': 'running', 'raw': copy.deepcopy(self.o.raw)}
        self.assertEqual(
            control_module.warmup_view(self.o.warmup, fresh, self.o.raw, 'a', own=True),
            {'status': 'waiting', 'detail': unchecked},
        )
        self.o.state['pending'] = {'model': 'a', 'previous': 'a', 'at': time.time()}
        snap = self.o.warmup_snapshot()
        self.assertEqual((snap['status'], snap['detail']), ('waiting', unchecked))

    def test_never_warming_from_the_passive_reading(self):
        for changes in (
            {},
            {'warm_models': []},
            {'trust': {'status': 'offline'}},
            {'inference_active': True, 'warm_models': []},
        ):
            with self.subTest(changes=changes):
                self.restart(**changes)
                for value in self.views():
                    self.assertNotEqual(value.get('status'), 'warming')

    def test_the_record_matches_what_darkbloom_serves_not_the_launch_agent(self):
        # BloomGauge's ready result for this session and the advertised model stays shown when
        # the launch agent names another model, or 3+ (provider 'model' None).
        provider = {'status': 'running', 'raw': copy.deepcopy(self.o.raw)}
        for named in ('b', None):
            with self.subTest(named=named):
                view = control_module.warmup_view(self.o.warmup, provider, self.o.raw, named)
                self.assertEqual(view['status'], 'ready')
                self.assertNotIn('passive', view)
        # BloomGauge's own switch with the launch agent already naming its target: still waits.
        view = control_module.warmup_view(self.o.warmup, provider, self.o.raw, 'b', own=True)
        self.assertEqual(view['status'], 'waiting')

    def test_same_session_results_are_unchanged(self):
        # BloomGauge's own ready check for this session: ready, without the passive mark.
        view, snap = self.views()
        self.assertEqual(view['status'], 'ready')
        self.assertNotIn('passive', view)
        self.assertNotIn('passive', snap)
        # Its own wait for this session keeps its own words, even with the model warm.
        self.o.warmup = {
            'session': session_key(self.o.raw),
            'model': 'a',
            'status': 'waiting',
            'detail': 'Waiting for an idle period before pre-warming.',
        }
        view, snap = self.views()
        self.assertEqual(view, {'status': 'waiting', 'detail': self.o.warmup['detail']})
        self.assertEqual(snap['detail'], 'Waiting for an idle period before pre-warming.')
        # Its ready check, then an idle unload: cold, as before.
        self.o.warmup = {**self.o.warmup, 'status': 'ready', 'detail': 'Loaded.'}
        self.o.raw['warm_models'] = []
        view, snap = self.views()
        self.assertEqual(view['status'], 'cold')
        self.assertEqual(snap['status'], 'cold')


class ServedModelTests(unittest.TestCase):
    """Oct 21: the launch agent's --model stayed on Qwen3.5-9B while Darkbloom served Gemma from
    provider.toml, so the control view's currentModel said Qwen and the Manager card read
    "Waiting to return to Gemma 4 26B" with Gemma serving."""

    setUp_fixture = fixtures.ControllerTests.setUp
    tearDown = fixtures.ControllerTests.tearDown
    setUp = ControlTests.setUp
    provider = ControlTests.provider

    def view(self, launch, advertised):
        options = self.o.read_options()[1:]
        self.o.read_options = Mock(return_value=(launch, *options))
        self.o.raw['advertised_models'] = advertised
        self.control.projection(time.time())
        return self.control.snapshot()

    def test_the_model_darkbloom_serves_wins_over_a_stale_launch_agent(self):
        self.assertEqual(self.view('stale-launch', ['served'])['currentModel'], 'served')

    def test_the_launch_agent_names_it_only_while_none_is_advertised(self):
        for advertised in ([], None):
            with self.subTest(advertised=advertised):
                self.assertEqual(self.view('launch', advertised)['currentModel'], 'launch')

    def test_three_models_advertised_leave_the_launch_agents_model(self):
        self.assertEqual(self.view('launch', ['a', 'b', 'c'])['currentModel'], 'launch')


if __name__ == '__main__':
    unittest.main()
