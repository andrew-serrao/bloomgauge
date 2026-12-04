"""expected_log: each model's expected pay, once a minute, in a capped rotating file."""

import contextlib
import json
import logging
import os
import tempfile
import unittest
from unittest import mock

import expected_log
import expected_source

NOW = 1793000040
A, B, C = 'Example-7B', 'Other-9B', 'Third-27B'


def estimate(usd, tier='own', hours=None):
    basis = {'source': tier, 'windowMinutes': 180}
    if hours is not None:
        basis['factorHours'] = hours
    return {'usdPerHour': usd, 'low': usd / 2, 'high': usd * 2, 'tier': tier, 'basis': basis}


class LogTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        expected_log.reset(self.dir)
        self.addCleanup(expected_log.reset)

    def lines(self, name=expected_log.NAME):
        with open(os.path.join(self.dir, name)) as f:
            return [json.loads(x) for x in f]

    def test_one_line_per_snapshot_with_the_fields_a_replay_needs(self):
        own = estimate(0.0451234567)
        own['basis'].update(lastThreeHours=0.0612345, lastDay=0.0333, warmHours=4.204, lastHour=0.0451234567)
        shared = estimate(0.07, 'class')
        shared['basis']['source'] = 'shared'
        rows = {B: None, A: own, C: estimate(0.2, 'class', 1.5), 'Fourth-4B': shared}
        self.assertTrue(expected_log.record(rows, NOW + 0.7))
        (got,) = self.lines()
        self.assertEqual(got['t'], NOW)
        self.assertEqual(list(got['m']), [A, 'Fourth-4B', B, C])  # sorted
        # the step behind it, and the own tier's last 3 hours, last day, warm hours and last hour
        self.assertEqual(got['m'][A], [0.04512, 0.02256, 0.09025, 'own', None, 'own', [0.06123, 0.0333, 4.2, 0.04512]])
        self.assertIsNone(got['m'][B])  # no estimate
        self.assertEqual(got['m'][C], [0.2, 0.1, 0.4, 'class', 1.5, 'class', None])
        self.assertEqual(got['m']['Fourth-4B'], [0.07, 0.035, 0.14, 'class', None, 'shared', None])
        self.assertEqual(oct(os.stat(os.path.join(self.dir, expected_log.NAME)).st_mode & 0o777), '0o600')

    def test_at_most_once_a_minute(self):
        rows = {A: estimate(0.04)}
        self.assertTrue(expected_log.record(rows, NOW))
        self.assertFalse(expected_log.record(rows, NOW + 30))
        self.assertTrue(expected_log.record(rows, NOW + 60))
        self.assertEqual([x['t'] for x in self.lines()], [NOW, NOW + 60])

    def test_rotates_and_stays_under_the_cap(self):
        expected_log.reset(self.dir, max_bytes=300)
        rows = {A: estimate(0.04), B: estimate(0.05)}
        for k in range(40):
            expected_log.record(rows, NOW + 60 * k)
        names = sorted(os.listdir(self.dir))
        self.assertEqual(names, ['expected-pay.log', 'expected-pay.log.1', 'expected-pay.log.2', 'expected-pay.log.3'])
        self.assertTrue(all(os.path.getsize(os.path.join(self.dir, n)) <= 300 for n in names))
        self.assertEqual(self.lines()[-1]['t'], NOW + 60 * 39)  # newest in the live file

    def test_bad_values_never_raise_or_write_nan(self):
        rows = {A: {'usdPerHour': float('nan')}, B: {'usdPerHour': 0.1, 'low': float('inf'), 'tier': 'odd'}, 3: 1}
        self.assertTrue(expected_log.record(rows, NOW))
        self.assertEqual(self.lines()[0]['m'], {A: None, B: [0.1, None, None, None, None, None, None]})
        self.assertFalse(expected_log.record({}, NOW + 60))
        self.assertFalse(expected_log.record(None, NOW + 120))
        self.assertFalse(expected_log.record({A: estimate(0.1)}, float('nan')))

    def test_a_file_error_is_swallowed(self):
        with mock.patch.object(expected_log.os, 'open', side_effect=OSError('full')):
            self.assertFalse(expected_log.record({A: estimate(0.1)}, NOW))

    def test_ten_models_a_day_is_small(self):
        rows = {'mlx-community/Model-%d-9B-4bit' % k: estimate(0.012345 * k, 'class', 2.5) for k in range(10)}
        day = 1440 * (len(expected_log.line(rows, NOW)) + 1)
        self.assertLess(day, 1.6e6)  # bytes a day, so FILES x MAX_BYTES keeps 5+ days
        self.assertGreater(expected_log.FILES * expected_log.MAX_BYTES / day, 5)


class AutoFolderTests(unittest.TestCase):
    def tearDown(self):
        expected_log.reset()

    def test_writes_next_to_bloom_log_and_nowhere_without_it(self):
        expected_log.reset()
        # The Mac's release_check runs every module in one process, where another test can leave
        # a handler on the shared 'bloom' logger (pointing at a deleted bloom.log): start empty.
        logger = logging.getLogger('bloom')
        with mock.patch.object(logger, 'handlers', []):
            self.assertFalse(expected_log.record({A: estimate(0.1)}, NOW))  # tests, no bloom.log
            folder = tempfile.mkdtemp()
            logger.addHandler(logging.FileHandler(os.path.join(folder, 'bloom.log'), delay=True))
            self.assertTrue(expected_log.record({A: estimate(0.1)}, NOW))
            self.assertTrue(os.path.isfile(os.path.join(folder, expected_log.NAME)))


class GatherHookTests(unittest.TestCase):
    """expected_source.gather logs each fresh snapshot, not a reused one."""

    def test_fresh_reads_are_logged_reused_ones_are_not(self):
        expected_source.reset()
        self.addCleanup(expected_source.reset)
        folder = tempfile.mkdtemp()
        expected_log.reset(folder)
        self.addCleanup(expected_log.reset)

        class Pay:
            @staticmethod
            def gather(db, account, device, models, earned, until, pricing, network):
                return {m: estimate(0.03) for m in models}

        class Auto:
            @staticmethod
            def evidence(account, device, models, at):
                return {}, {}

        class O:
            demand_auto = Auto()
            store = object()
            expected_pay_inputs = staticmethod(lambda: (None, None))

        view = type('View', (), {'h': type('H', (), {'db': None})()})()
        with mock.patch.object(expected_source, 'expected_pay', Pay, create=True), mock.patch.object(
            expected_source, 'read_view', lambda store: contextlib.nullcontext(view), create=True
        ):
            expected_source.gather(O(), 'a', 'd', [A], NOW)
            expected_source.gather(O(), 'a', 'd', [A], NOW + 20)  # reused
            expected_source.gather(O(), 'a', 'd', [A, B], NOW + 61)  # fresh, both
        with open(os.path.join(folder, expected_log.NAME)) as f:
            got = [json.loads(x) for x in f]
        self.assertEqual([x['t'] for x in got], [NOW, NOW + 61])
        self.assertEqual(list(got[1]['m']), [A, B])

    def test_a_log_failure_never_reaches_the_reader(self):
        expected_source.reset()
        self.addCleanup(expected_source.reset)
        with mock.patch.object(expected_log, 'line', side_effect=RuntimeError('boom')):
            self.assertFalse(expected_log.record({A: estimate(0.1)}, NOW))


if __name__ == '__main__':
    unittest.main()


class HistoryTests(unittest.TestCase):
    """GET /api/expected-pay/history: the Overview chart's read of the log (display only)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        expected_log.reset(self.dir)
        self.addCleanup(expected_log.reset)

    def write(self, name, lines):
        with open(os.path.join(self.dir, name), 'w') as f:
            for line in lines:
                f.write((line if isinstance(line, str) else json.dumps(line)) + '\n')

    def test_averages_cents_an_hour_per_bucket_and_leaves_gaps(self):
        start = NOW - 3600
        self.write(expected_log.NAME, [
            {'t': start + 10, 'm': {A: [0.04, 0.02, 0.08, 'own', None], B: None}},
            {'t': start + 70, 'm': {A: [0.06, 0.03, 0.12, 'own', None]}},
            {'t': start + 1900, 'm': {A: [0.10, 0.05, 0.2, 'own', None], B: [0.01, 0, 0.02, 'class', 2]}},
        ])
        got = expected_log.history(start, NOW, NOW, points=6)  # 600 s buckets
        self.assertEqual(got['step'], 600)
        self.assertEqual(got['since'], start + 10)
        self.assertEqual([m['id'] for m in got['models']], [A, B])
        self.assertEqual(
            got['history'],
            [
                {'at': start, 'scores': {A: 5.0}},  # (4 + 6) / 2; B had no estimate
                {'at': start + 600, 'scores': {}},  # nothing logged: a gap
                {'at': start + 1200, 'scores': {}},
                {'at': start + 1800, 'scores': {A: 10.0, B: 1.0}},
                {'at': start + 2400, 'scores': {}},
                {'at': start + 3000, 'scores': {}},
                {'at': start + 3600, 'scores': {}},
            ],
        )

    def test_reads_rotated_files_oldest_first_and_skips_bad_lines(self):
        start = NOW - 600
        self.write(expected_log.NAME + '.1', [{'t': start + 5, 'm': {A: [0.02, 0, 0, 'own', None]}}])
        self.write(expected_log.NAME, ['not json', '{"t": "x"}', {'t': start + 65, 'm': {A: [0.04, 0, 0, 'own', None]}}])
        got = expected_log.history(start, NOW, NOW, points=10)
        self.assertEqual([h['scores'].get(A) for h in got['history'][:2]], [2.0, 4.0])

    def test_lines_outside_the_window_count_only_for_since(self):
        self.write(expected_log.NAME, [
            {'t': NOW - 90000, 'm': {A: [0.5, 0, 0, 'own', None]}},
            {'t': NOW - 30, 'm': {A: [0.03, 0, 0, 'own', None]}},
        ])
        got = expected_log.history(NOW - 3600, NOW, NOW)
        self.assertEqual(got['since'], NOW - 90000)
        self.assertEqual([h['scores'] for h in got['history'] if h['scores']], [{A: 3.0}])

    def test_no_log_yet_is_an_empty_report_never_an_error(self):
        got = expected_log.history(NOW - 3600, NOW, NOW)
        self.assertEqual(got['history'], [])
        self.assertIsNone(got['since'])
        expected_log.reset(None)
        self.assertEqual(expected_log.history(NOW - 3600, NOW, NOW)['history'], [])

    def test_the_manager_never_reads_the_history(self):
        here = os.path.dirname(os.path.abspath(__file__))
        for name in os.listdir(here):
            if name.endswith('.py') and not name.startswith('test_') and name != 'expected_log.py':
                with open(os.path.join(here, name), encoding='utf-8') as f:
                    text = f.read()
                if 'expected_log.history' in text:
                    self.assertEqual(name, 'collector.py', name + ' reads the history')
