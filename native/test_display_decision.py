"""Optimizer.display_decision: the page's reads share one Manager decision for a few seconds
(Oct 30: each GET ran the whole decision and the phone's Manager card timed out)."""

import threading
import unittest
from types import SimpleNamespace

import optimizer
from optimizer import Optimizer


def fake():
    calls = []

    def decide(now, settings, live, raw):
        calls.append(now)
        return {'target': None, 'n': len(calls)}

    o = SimpleNamespace(display_lock=threading.Lock(), display_cache=None, demand_decision=decide)
    return o, calls


class DisplayDecisionTests(unittest.TestCase):
    def read(self, o, now, settings):
        return Optimizer.display_decision(o, now, settings, {}, {})

    def test_reads_within_the_window_share_one_decision(self):
        o, calls = fake()
        self.assertEqual(self.read(o, 100, {'mode': 'demand'})['n'], 1)
        self.assertEqual(self.read(o, 100 + optimizer.DISPLAY_DECISION_SECONDS - 1, {'mode': 'demand'})['n'], 1)
        self.assertEqual(len(calls), 1)

    def test_a_settings_change_or_an_old_decision_is_computed_again(self):
        o, calls = fake()
        self.read(o, 100, {'mode': 'demand'})
        self.assertEqual(self.read(o, 101, {'mode': 'observe'})['n'], 2)
        self.assertEqual(self.read(o, 101 + optimizer.DISPLAY_DECISION_SECONDS, {'mode': 'observe'})['n'], 3)
        self.assertEqual(self.read(o, 50, {'mode': 'observe'})['n'], 4)  # clock went back

    def test_a_caller_cannot_change_the_shared_decision(self):
        o, _ = fake()
        self.read(o, 100, {})['target'] = 'x'
        self.assertIsNone(self.read(o, 101, {})['target'])


if __name__ == '__main__':
    unittest.main()
