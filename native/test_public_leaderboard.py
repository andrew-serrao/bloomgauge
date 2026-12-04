import json
import unittest
import urllib.error
from pathlib import Path

import public_leaderboard as pl

# A shortened real answer of GET /v1/leaderboard?window=24h&limit=200 (Oct 17 2026).
REAL = {
    'metric': 'earnings',
    'updated_at': '2026-10-17T11:45:47Z',
    'window': '24h',
    'entries': [
        {
            'rank': 1,
            'pseudonym': 'meteoric-rabbit-2286',
            'earnings_micro_usd': 41285915,
            'work_earnings_micro_usd': 41285915,
            'reward_earnings_micro_usd': 0,
            'tokens': 813738786,
            'jobs': 327530,
        },
        {
            'rank': 2,
            'pseudonym': 'globular-deer-2789',
            'earnings_micro_usd': 18428036,
            'work_earnings_micro_usd': 18428036,
            'reward_earnings_micro_usd': 0,
            'tokens': 444632608,
            'jobs': 130517,
        },
    ],
}


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class Feed:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = 0

    def __call__(self):
        self.calls += 1
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


class ReadTest(unittest.TestCase):
    def test_reads_dollars_and_time(self):
        got = pl.read(REAL)
        self.assertEqual(got['entries'][0]['name'], 'meteoric-rabbit-2286')
        self.assertAlmostEqual(got['entries'][0]['earned'], 41.285915)
        self.assertEqual(got['entries'][1]['jobs'], 130517)
        self.assertEqual(got['updatedAt'], 1792237547.0)

    def test_rows_that_are_not_rows_are_left_out_never_zero(self):
        bad = json.loads(json.dumps(REAL))
        bad['entries'] += [
            'x',
            {'rank': 3, 'pseudonym': '', 'earnings_micro_usd': 1},
            {'rank': 4, 'pseudonym': 'a', 'earnings_micro_usd': -5},
            {'rank': 5, 'pseudonym': 'b', 'earnings_micro_usd': 'many'},
            {'rank': True, 'pseudonym': 'c', 'earnings_micro_usd': 1},
            {'rank': 6, 'pseudonym': 'd', 'earnings_micro_usd': 2_000_000, 'jobs': 'x'},
        ]
        got = pl.read(bad)['entries']
        self.assertEqual([e['rank'] for e in got], [1, 2, 6])
        self.assertIsNone(got[2]['jobs'])
        self.assertIsNone(got[2]['tokens'])

    def test_not_ours_is_none(self):
        for value in (None, [], {}, {'entries': []}, {**REAL, 'window': '7d'}, {**REAL, 'entries': 'x'}):
            self.assertIsNone(pl.read(value))

    def test_bad_time_is_none_not_an_error(self):
        self.assertIsNone(pl.read({**REAL, 'updated_at': 'soon'})['updatedAt'])


class SnapshotTest(unittest.TestCase):
    def test_reads_once_per_ten_minutes(self):
        clock, feed = Clock(), Feed(REAL)
        board = pl.PublicLeaderboard(feed, clock)
        self.assertEqual(board.snapshot()['status'], 'ok')
        clock.now += pl.CACHE_SECONDS - 1
        board.snapshot()
        self.assertEqual(feed.calls, 1)
        clock.now += 2
        board.snapshot()
        self.assertEqual(feed.calls, 2)

    def test_first_failure_is_missing_and_retries_after_a_pause(self):
        clock = Clock()
        feed = Feed(urllib.error.HTTPError('u', 503, 'x', {}, None), REAL)
        board = pl.PublicLeaderboard(feed, clock)
        first = board.snapshot()
        self.assertEqual((first['status'], first['error'], first['entries']), ('missing', 'HTTP 503', []))
        board.snapshot()
        self.assertEqual(feed.calls, 1)
        clock.now += pl.RETRY_SECONDS
        self.assertEqual(board.snapshot()['status'], 'ok')

    def test_a_failure_after_a_good_read_keeps_it_as_stale(self):
        clock = Clock()
        feed = Feed(REAL, OSError('down'))
        board = pl.PublicLeaderboard(feed, clock)
        board.snapshot()
        clock.now += pl.CACHE_SECONDS + 1
        got = board.snapshot()
        self.assertEqual((got['status'], got['error']), ('stale', 'Connection unavailable'))
        self.assertEqual(len(got['entries']), 2)

    def test_an_answer_that_is_not_a_leaderboard_is_a_failure(self):
        board = pl.PublicLeaderboard(Feed({'error': 'x'}), Clock())
        self.assertEqual(board.snapshot()['status'], 'missing')


class BundleTest(unittest.TestCase):
    def test_listed_for_the_app_bundle(self):
        listed = (Path(__file__).parent / 'bundle-resources.txt').read_text().split()
        self.assertIn('public_leaderboard.py', listed)


if __name__ == '__main__':
    unittest.main()
