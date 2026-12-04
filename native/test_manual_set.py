"""Beta 59 Manual sets: 2 or more models started together (manual_selection.admit_set/run_set)."""

import copy
import time
import unittest
import uuid
from unittest.mock import Mock, patch

import autopilot
import manual_selection
import optimizer
from manual_selection import MAX_SET, manual_set_view, set_verified
from optimizer import session_key
import test_manual_selection


_S = test_manual_selection


class ManualSetTests(unittest.TestCase):
    tearDown = _S.SelectionTests.tearDown
    write_plist = _S.SelectionTests.write_plist
    provider_calls = _S.SelectionTests.provider_calls
    verified = _S.SelectionTests.verified
    stopped = _S.SelectionTests.stopped
    admit = _S.SelectionTests.admit
    payload = _S.SelectionTests.payload
    run_worker = _S.SelectionTests.run_worker

    def setUp(self):
        _S.SelectionTests.setUp(self)
        self.o.local.append(
            {'id': 'c', 'estimated_memory_gb': 10, 'size_bytes': 1000, 'template_render_ok': True}
        )
        self.o.catalog.append({'id': 'c', 'active': True, 'min_ram_gb': 16})
        self.verify = Mock(side_effect=self.set_ready)

    def set_ready(self, models, previous_session, timeout=None):
        self.raw.update(warm_models=[models[0]], started_at=time.time(), written_at=time.time())
        self.o.raw = copy.deepcopy(self.raw)
        return True

    def run_cli(self, args, **kw):
        result = test_manual_selection.test_provider_control.ProviderTests.run_cli(self, args, **kw)
        if args[1] == 'start':
            models = [args[i + 1] for i, a in enumerate(args) if a == '--model']
            self.raw.update(advertised_models=models, current_model=models[0], warm_models=[])
        return result

    def set_payload(self, models=('b', 'c'), verify=False):
        v = self.p.inspect()
        return {
            'action': 'select-set',
            'models': list(models),
            'requestId': str(uuid.uuid4()),
            'expectedProvider': v['version'],
            'expectedSession': session_key(v['raw']),
            'verifyRuntime': verify,
        }

    def run_set_worker(self):
        with patch.object(manual_selection.ManualSelection, 'verify_set', self.verify):
            return self.run_worker()

    def started(self):
        return [c for c in self.provider_calls() if 'start' in c]

    def test_a_running_mac_starts_the_whole_set_with_one_start_and_the_manager_off(self):
        self.o.state['mode'] = 'demand'
        self.admit(self.set_payload())
        self.assertEqual(self.o.state['mode'], 'observe')  # Manual: the Manager is off
        self.assertEqual(self.o.state['pending']['models'], ['b', 'c'])
        result = self.run_set_worker()
        calls = self.started()
        self.assertEqual(len(calls), 1)
        self.assertEqual([calls[0][i + 1] for i, a in enumerate(calls[0]) if a == '--model'], ['b', 'c'])
        self.assertEqual(result['selectionResult']['status'], 'completed')
        self.assertEqual(self.o.state['manualSet']['models'], ['b', 'c'])
        self.assertEqual(result['manualSet']['models'], ['b', 'c'])
        self.assertNotIn('pending', self.o.state)
        self.assertEqual(self.o.state['mode'], 'observe')

    def test_the_running_set_is_yours_not_an_outside_change(self):
        # Live test on Andrew's Mac (Oct 9): after the set started, every tick read it as a change
        # made outside the dashboard and paused again. Exactly your set: no pause, a plain line.
        for models in (('b', 'c'), ('a', 'b', 'c')):
            with self.subTest(models=models):
                self.o.state.pop('manualSet', None)
                self.stopped()
                self.admit(self.set_payload(models))
                self.run_set_worker()
                self.assertEqual(self.o.state['manualSet']['models'], list(models))
                self.raw.update(advertised_models=list(reversed(models)))  # any order
                self.o.raw = copy.deepcopy(self.raw)
                with patch.object(self.o, 'pause_internal', wraps=self.o.pause_internal) as pause:
                    self.o._tick(time.time())
                    self.o._tick(time.time())
                pause.assert_not_called()
                self.assertEqual(self.o.status, 'observing')
                self.assertEqual(self.o.detail, 'Manual: your %d models are running.' % len(models))
                self.assertEqual(self.o.state['mode'], 'observe')
                self.assertEqual(self.o.state['manualSet']['models'], list(models))
        # A pick you queue next (one model, waiting for an idle moment) still runs: the guard
        # never skips the queued request (live on Andrew's Mac, Oct 10).
        self.o.state['requestedModel'] = 'a'
        self.assertFalse(optimizer.runs_manual_set(self.o.state, self.raw))
        self.o.state['requestedModel'] = None
        self.o.state['pending'] = {'model': 'a'}
        self.assertFalse(optimizer.runs_manual_set(self.o.state, self.raw))
        self.o.state.pop('pending')
        # Darkbloom now runs something else (changed in Darkbloom itself): that is still yours
        # to have done outside the dashboard, and the tick pauses as before.
        self.raw.update(advertised_models=['a'])
        self.o.raw = copy.deepcopy(self.raw)
        with patch.object(self.o, 'pause_internal', wraps=self.o.pause_internal) as pause:
            self.o._tick(time.time())
        pause.assert_called()

    def test_a_single_pick_queued_while_the_set_runs_is_started(self):
        # Live on Andrew's Mac (Oct 10): the set ran, he picked Gemma alone, and the queued
        # switch never started because every tick returned at the running-set guard.
        self.admit(self.set_payload(('b', 'c')))
        self.run_set_worker()
        self.raw.update(advertised_models=['b', 'c'], warm_models=['b', 'c'])
        self.o.raw = copy.deepcopy(self.raw)
        # The set's session, verified as the running Mac's (the collector's identity check).
        self.o.identity_ok = True
        self.o.identity_at = time.time()
        self.o.identity_session = (self.raw.get('started_at'), self.raw.get('pid'))
        self.o.idle_since = None
        # One model, queued for an idle moment (the state a queued pick leaves).
        self.o.state.update(
            requestedModel='b', requestedKind='manual', requestedAt=time.time(), requestId='q1'
        )
        self.o.switch = Mock()
        self.o.idle_since = time.time() - 13
        self.o._tick(time.time())
        if self.o.worker:
            self.o.worker.join(2)
        self.o.switch.assert_called_once()

    def test_a_stopped_mac_starts_the_set_directly(self):
        self.stopped()
        self.admit(self.set_payload(('a', 'b', 'c')))
        self.run_set_worker()
        calls = self.started()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].count('--model'), 3)
        self.assertEqual(self.o.state['manualSet']['models'], ['a', 'b', 'c'])

    def test_a_set_that_never_becomes_ready_starts_nothing_else(self):
        self.verify.side_effect = None
        self.verify.return_value = False
        self.admit(self.set_payload())
        result = self.run_set_worker()
        self.assertEqual(len(self.started()), 1)  # the set's own start, nothing after it
        self.assertEqual(result['selectionResult']['status'], 'failed')
        self.assertIn('none of these models became ready', self.o.state['manualResult']['detail'])
        self.assertNotIn('manualSet', self.o.state)
        self.assertNotIn('pending', self.o.state)

    def test_the_set_already_running_sends_nothing(self):
        self.raw['advertised_models'] = ['b', 'c']
        self.o.raw = copy.deepcopy(self.raw)
        self.admit(self.set_payload(('c', 'b')))
        self.assertEqual(self.calls, [])  # no worker
        self.assertEqual(self.started(), [])
        self.assertEqual(self.o.state['manualResult']['status'], 'unchanged')
        self.assertEqual(self.o.state['manualSet']['models'], ['c', 'b'])
        self.assertEqual(self.o.manual_snapshot()['selectionResult']['status'], 'unchanged')

    def test_bad_requests_change_nothing(self):
        before = copy.deepcopy(self.o.state)
        for models in ([], ['b'], ['b', 'b'], ['b', 7], ['m%d' % i for i in range(MAX_SET + 1)]):
            with self.subTest(models=models):
                with self.assertRaises(ValueError):
                    self.admit(self.set_payload(models))
        extra = {**self.set_payload(), 'trialHours': 1}
        with self.assertRaises(ValueError):
            self.admit(extra)
        with self.assertRaises(ValueError):
            self.admit({**self.set_payload(), 'expectedSession': 'old'})
        with self.assertRaises(ValueError):
            self.admit(self.set_payload(('b', 'nope')))
        self.assertEqual(self.o.state, before)
        self.assertEqual(self.started(), [])

    def test_autopilot_refuses_before_anything_is_queued(self):
        refusal = autopilot.AutopilotOwns('Darkbloom Autopilot chooses this Mac’s models.')
        with patch.object(manual_selection.ManualSelection, 'autopilot_refusal', return_value=refusal):
            with self.assertRaises(autopilot.AutopilotOwns):
                self.admit(self.set_payload())
        self.assertNotIn('pending', self.o.state)
        self.assertEqual(self.started(), [])

    def test_a_request_id_replays_without_a_second_start(self):
        data = self.set_payload()
        self.admit(data)
        self.run_set_worker()
        self.admit(data)
        self.assertEqual(len(self.started()), 1)
        with self.assertRaises(ValueError):
            self.admit({**data, 'models': ['a', 'b']})

    def test_set_verified_needs_a_new_session_these_models_and_one_warm(self):
        now = time.time()
        raw = {
            'started_at': 2,
            'written_at': now,
            'advertised_models': ['c', 'b'],
            'warm_models': ['b'],
        }
        self.assertTrue(set_verified(raw, ['b', 'c'], 1, now))
        self.assertFalse(set_verified(raw, ['b', 'c'], 2, now))  # the old session
        self.assertFalse(set_verified({**raw, 'warm_models': []}, ['b', 'c'], 1, now))
        self.assertFalse(set_verified({**raw, 'advertised_models': ['b']}, ['b', 'c'], 1, now))
        self.assertFalse(set_verified({**raw, 'written_at': now - 60}, ['b', 'c'], 1, now))
        self.assertFalse(set_verified({**raw, 'last_model_load_error': 'x'}, ['b', 'c'], 1, now))
        self.assertEqual(manual_set_view({'manualSet': {'models': ['b'], 'at': 1}}), {'models': ['b'], 'at': 1})
        self.assertIsNone(manual_set_view({}))


if __name__ == '__main__':
    unittest.main()
