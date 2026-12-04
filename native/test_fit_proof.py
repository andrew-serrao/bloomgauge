"""Memory fit proven by serving (fit_proof.py, Oct 30): a model this Mac served with N GB in the
pool needs no more than N GB, and no Manager headroom on top."""

import time
import unittest

import fit_proof
import manager
from optimizer import memory_budget

NOW = 1_793_367_000.0
HW = {'memoryTotalGB': 48, 'memoryAvailableGB': 20.0}


class FitProofTests(unittest.TestCase):
    def setUp(self):
        fit_proof.load({}, 'mac')

    tearDown = setUp

    def test_records_the_smallest_pool_while_serving_with_resident_memory(self):
        self.assertTrue(fit_proof.record('q', HW, {'memoryGB': 13.3}, NOW))
        self.assertEqual(fit_proof.proven('q', NOW), 33.3)
        self.assertFalse(fit_proof.record('q', HW, {'memoryGB': 13.35}, NOW + 60))  # under 0.1 GB
        self.assertTrue(fit_proof.record('q', HW, {'memoryGB': 12.0}, NOW + 120))
        self.assertEqual(fit_proof.proven('q', NOW + 120), 32.0)
        self.assertFalse(fit_proof.record('q', HW, {'memoryGB': 20.0}, NOW + 180))  # bigger: kept
        self.assertEqual(fit_proof.proven('q', NOW + 180), 32.0)

    def test_no_proof_without_resident_memory_reported(self):
        self.assertFalse(fit_proof.record('q', HW, {'memoryGB': 0}, NOW))
        self.assertFalse(fit_proof.record('q', HW, {}, NOW))
        self.assertIsNone(fit_proof.proven('q', NOW))

    def test_proofs_expire_and_are_per_device(self):
        fit_proof.record('q', HW, {'memoryGB': 13.3}, NOW)
        self.assertIsNone(fit_proof.proven('q', NOW + fit_proof.WINDOW_SECONDS))
        saved = {'mac': fit_proof.snapshot()}
        fit_proof.load(saved, 'other')
        self.assertIsNone(fit_proof.proven('q', NOW))
        fit_proof.load(saved, 'mac')
        self.assertEqual(fit_proof.proven('q', NOW), 33.3)

    def test_budget_never_asks_more_than_the_mac_served_it_in(self):
        # Oct 30, Andrew's 48 GB M5 Pro: Qwen 3.5 35B A3B (23.3 GB) served with 33.3 GB in the pool,
        # while the estimate asked 34.6 GB.
        hw = {'memoryTotalGB': 48, 'memoryAvailableGB': 22.0}
        before = memory_budget(hw, {'memoryGB': 12.05}, 'q', 23.32)
        self.assertAlmostEqual(before['requiredGB'], 34.62, places=2)
        self.assertNotIn('provenGB', before)
        fit_proof.proofs['q'] = {'gb': 33.3, 'since': time.time(), 'at': time.time()}
        after = memory_budget(hw, {'memoryGB': 12.05}, 'q', 23.32)
        self.assertEqual((after['requiredGB'], after['provenGB']), (33.3, 33.3))
        # The Manager's headroom is not added on top of a proven fit
        rules = {'memoryHeadroomGB': 1}
        row = {'available': True, 'loadBudget': after}
        self.assertIsNone(manager.admission(row, rules))
        row = {'available': True, 'loadBudget': before}
        self.assertIn('waiting for enough free memory', manager.admission(row, rules))
        # Never above the estimate, and other models are unaffected
        fit_proof.proofs['q']['gb'] = 40.0
        self.assertAlmostEqual(
            memory_budget(hw, {'memoryGB': 12.05}, 'q', 23.32)['requiredGB'], 34.62, places=2
        )
        self.assertNotIn('provenGB', memory_budget(hw, {'memoryGB': 12.05}, 'other', 23.32))


if __name__ == '__main__':
    unittest.main()
