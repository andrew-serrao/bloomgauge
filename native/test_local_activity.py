"""This Mac's verified idle and work intervals (local_activity): genuine idle only."""

import unittest
from history import History
from optimizer_store import OptimizerStore, device_id
from local_activity import LocalActivity
from test_fixtures_demand import NOW


class LocalActivityTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.store = OptimizerStore(self.h)
        self.t = LocalActivity(self.h)
        self.raw = {
            'pid': 12,
            'started_at': NOW - 600,
            'advertised_models': ['nemotron'],
            'warm_models': ['nemotron'],
            'attestation_public_key': 'test-device',
            'inference_active': False,
            'written_at': NOW,
            'stats': {'requests_served': 1, 'tokens_generated': 4},
        }
        self.device = device_id(self.raw)
        self.store.identity(self.device, 'provider')

    def tearDown(self):
        self.h.close()

    def record(self, at, ready=True):
        self.raw['written_at'] = at
        self.t.observe('a', self.device, self.raw, at, ready, NOW - 1)

    def activity(self, at=NOW):
        return self.t.activity('a', self.device, self.raw, at)

    def warm(self, start, end):
        for at in range(start, end + 1, 3):
            self.record(at)

    def test_fresh_continuous_idle_and_duplicate_source(self):
        self.warm(int(NOW), int(NOW + 1200))
        self.assertEqual(self.activity(NOW + 1200)['idleSeconds'], 1200)
        self.record(NOW + 1200)
        self.assertEqual(self.activity(NOW + 1200)['idleSeconds'], 1200)
        self.assertFalse(self.activity(NOW + 1220)['fresh'])

    def test_work_and_changed_counters_cannot_look_idle(self):
        self.record(NOW)
        self.record(NOW + 3)
        self.raw['stats']['tokens_generated'] += 1
        self.assertFalse(self.activity(NOW + 3)['fresh'])
        self.record(NOW + 6)
        self.assertEqual(self.activity(NOW + 6)['idleSeconds'], 0)
        self.record(NOW + 9)
        self.assertEqual(self.activity(NOW + 9)['idleSeconds'], 3)
        self.raw['inference_active'] = True
        self.record(NOW + 12)
        self.assertEqual(self.activity(NOW + 12)['idleSeconds'], 0)

    def test_long_gaps_cold_new_session_account_and_restart_never_bridge(self):
        self.record(NOW)
        self.record(NOW + 3)
        self.record(NOW + 45)
        self.assertEqual(self.activity(NOW + 45)['idleSeconds'], 0)
        self.record(NOW + 48, False)
        self.record(NOW + 51)
        self.assertEqual(self.activity(NOW + 51)['idleSeconds'], 0)
        self.raw['pid'] = 20
        self.record(NOW + 54)
        self.assertEqual(self.activity(NOW + 54)['idleSeconds'], 0)
        self.record(NOW + 57)
        self.assertFalse(self.t.activity('other', self.device, self.raw, NOW + 57)['fresh'])
        self.assertFalse(LocalActivity(self.h).activity('a', self.device, self.raw, NOW + 57)['fresh'])

    def test_a_late_reading_within_the_same_session_stays_continuous(self):
        # Readings are ~15 s apart but can run late; counters are cumulative, so no work hides in the gap.
        self.record(NOW)
        self.record(NOW + 27)
        self.assertEqual(self.activity(NOW + 27)['idleSeconds'], 27)

    def test_live_counters_can_advance_during_history_read_in_either_order(self):
        self.record(NOW)
        self.record(NOW + 3)
        import copy

        old = copy.deepcopy(self.raw)
        self.raw['stats']['tokens_generated'] += 10
        self.raw['written_at'] = NOW + 6
        a = self.activity(NOW + 6)
        self.assertTrue(a['fresh'])
        self.assertTrue(a['busy'])
        self.assertEqual(a['idleSeconds'], 0)
        self.record(NOW + 6)
        a = self.t.activity('a', self.device, old, NOW + 6)
        self.assertTrue(a['fresh'])
        self.assertEqual(a['idleSeconds'], 0)
        self.raw['stats']['tokens_generated'] = 0
        self.raw['written_at'] = NOW + 9
        self.assertFalse(self.activity(NOW + 9)['fresh'])


if __name__ == '__main__':
    unittest.main()
