"""The log-only Kept busy ceiling check: peaks from the traffic history, counts from the rule's rows."""

import unittest

import ceiling_check as cc
from history import History
from test_pay_ceiling import QWEN, T0, session

NOW = T0 + 3600 * 12
BOARD = {
    'prices': {
        'models': [{'model': QWEN, 'inputUSDPerMillion': 0.035, 'outputUSDPerMillion': 2.2}]
    },
    'day': {'promptTokens': 6.7e9, 'outputTokens': 1e9},
}


def busy_answer():
    """Seven busy stretches of Qwen at 25 tokens a second (1,500 a minute), one session."""
    answers = {'sessions': [{'id': 1, 'models': [QWEN]}], 'samples': []}
    for k in range(7):
        a = session(1, [QWEN], T0 + 600 * k, [25] * 10)
        answers['samples'].extend(a['samples'])
    # one idle gap between stretches so each stretch has its first reading skipped
    return answers


def make(read=None, board=BOARD):
    h = History(':memory:')
    check = cc.CeilingCheck(
        h, read or (lambda a, b: None), lambda now: board, spawn=lambda fn: fn()
    )
    return h, check


def decision(model_usd, home_usd, gain, need, home='gemma'):
    return {
        'manager': {
            'rules': {
                'home': home,
                'rows': [
                    {
                        'model': QWEN,
                        'test': 'pay',
                        'payNow': {'model': model_usd, 'home': home_usd},
                        'gain': gain,
                        'need': need,
                    }
                ],
            }
        }
    }


class PeakTests(unittest.TestCase):
    def test_peaks_come_from_the_traffic_history_and_are_cached(self):
        calls = []

        def read(a, b):
            calls.append((a, b))
            return busy_answer() if len(calls) == 1 else None

        h, check = make(read)
        self.assertEqual(
            check.peaks(NOW), {}
        )  # the refresh runs inline; the answer is read next time
        self.assertEqual(check.peaks(NOW + 60), {QWEN: 1500})
        self.assertGreater(len(calls), 60)  # 30 days in 10-hour requests
        self.assertEqual(h.cache(cc.CACHE_PEAKS)['peaks'], {QWEN: 1500})
        before = len(calls)
        check.peaks(NOW + 3600)  # fresh for a day
        self.assertEqual(len(calls), before)
        check.peaks(NOW + 90000)  # a day old: refreshed
        self.assertGreater(len(calls), before)

    def test_no_answer_keeps_what_it_had_and_retries_later(self):
        h, check = make(lambda a, b: None)
        check.peaks(NOW)
        self.assertEqual(check.peaks(NOW + 60), {})
        self.assertIsNone(h.cache(cc.CACHE_PEAKS))
        self.assertEqual(check.retry_at, NOW + cc.RETRY_SECONDS)


class ObserveTests(unittest.TestCase):
    def ready(self):
        h, check = make(lambda a, b: busy_answer())
        check.peaks(NOW)
        return h, check

    def test_a_price_above_the_ceiling_is_counted_with_its_example(self):
        h, check = self.ready()
        ceiling = 1500 * 60 * (2.2 + 6.7 * 0.035) / 1e6
        check.observe(decision(ceiling * 2, 0.01, gain=ceiling * 2 - 0.01, need=0.03), NOW + 100)
        day = check.view()['days'][cc.day_of(NOW + 100)][QWEN]
        self.assertEqual((day['seen'], day['capped'], day['flips'], day['noPeak']), (1, 1, 0, 0))
        ex = check.view()['examples'][-1]
        self.assertAlmostEqual(ex['ceiling'], ceiling, places=5)
        self.assertEqual(ex['model'], QWEN)
        self.assertEqual(h.cache(cc.CACHE_LOG)['examples'][-1]['model'], QWEN)

    def test_capping_that_would_change_the_pass_counts_as_a_flip(self):
        _, check = self.ready()
        ceiling = 1500 * 60 * (2.2 + 6.7 * 0.035) / 1e6  # about $0.196/h
        # priced $0.30 over home $0.05: passes a $0.1 bar; capped to $0.196, lead $0.146: still passes
        check.observe(decision(0.30, 0.05, gain=0.25, need=0.10), NOW + 100)
        # next window: priced $0.30 over home $0.15: lead $0.15 passes; capped lead $0.046 fails
        check.observe(decision(0.30, 0.15, gain=0.15, need=0.10), NOW + 100 + cc.OBSERVE_SECONDS)
        day = check.view()['days'][cc.day_of(NOW + 100)][QWEN]
        self.assertEqual((day['seen'], day['capped'], day['flips']), (2, 2, 1))
        self.assertGreater(ceiling, 0.19)

    def test_a_model_without_a_peak_or_a_price_is_counted_and_never_capped(self):
        _, check = make(lambda a, b: None)
        check.observe(decision(0.3, 0.05, 0.25, 0.1), NOW)
        day = check.view()['days'][cc.day_of(NOW)][QWEN]
        self.assertEqual((day['seen'], day['capped'], day['noPeak']), (1, 0, 1))

    def test_one_note_per_window_and_only_pay_rows(self):
        _, check = self.ready()
        check.observe(decision(0.3, 0.05, 0.25, 0.1), NOW + 100)
        check.observe(decision(0.3, 0.05, 0.25, 0.1), NOW + 160)
        self.assertEqual(check.view()['days'][cc.day_of(NOW + 100)][QWEN]['seen'], 1)
        load_rows = {
            'manager': {'rules': {'home': 'gemma', 'rows': [{'model': QWEN, 'test': None}]}}
        }
        check.observe(load_rows, NOW + 1000)
        check.observe(None, NOW + 2000)
        self.assertEqual(check.view()['days'][cc.day_of(NOW + 100)][QWEN]['seen'], 1)


if __name__ == '__main__':
    unittest.main()
