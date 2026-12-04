import json
import unittest
import zlib

import network_cells10m as nc
import spot_price
from history import History

NOW = 1800000000.0
GEMMA = 'gemma-4-26b-8bit'
GPT = 'gpt-oss-120b'
FEED = {
    'status': 'ok',
    'updatedAt': NOW - 60,
    'data': {
        'fallback_input_price': 50000,
        'fallback_output_price': 200000,
        'prices': [
            {'model': GEMMA, 'input_price': 42000, 'output_price': 220000, 'cache_read_price': 21000},
            {'model': 'broken', 'input_price': 'x', 'output_price': 220000},
        ],
    },
}


def bucket(at, models):
    return {
        'at': at,
        'polls': 10,
        'seconds': 600,
        'providers': 1,
        'utilization': 0,
        'warm_utilization': 0,
        'capacity_tps': 0,
        'active': 0,
        'queued': 0,
        'bottleneck': None,
        'requests': 0,
        'prompt_tokens': 0,
        'completion_tokens': 0,
        'models': models,
        'cells': [],
    }


class CurrentPriceTests(unittest.TestCase):
    def test_listed_model_reads_usd_per_million(self):
        c = spot_price.current(FEED, GEMMA, NOW)
        self.assertEqual(c['status'], 'current')
        self.assertTrue(c['fresh'])
        self.assertAlmostEqual(c['inputUSDPerMillion'], 0.042)
        self.assertAlmostEqual(c['outputUSDPerMillion'], 0.22)

    def test_unlisted_model_has_no_price_not_zero_and_no_fallback(self):
        c = spot_price.current(FEED, GPT, NOW)
        self.assertEqual(c['status'], 'unlisted')
        self.assertIsNone(c['inputUSDPerMillion'])
        self.assertIsNone(c['outputUSDPerMillion'])

    def test_malformed_price_is_unknown(self):
        c = spot_price.current(FEED, 'broken', NOW)
        self.assertEqual(c['status'], 'invalid')
        self.assertIsNone(c['inputUSDPerMillion'])
        self.assertIsNone(c['outputUSDPerMillion'])

    def test_old_feed_is_stale_but_still_priced(self):
        c = spot_price.current({**FEED, 'updatedAt': NOW - 3600}, GEMMA, NOW)
        self.assertEqual(c['status'], 'stale')
        self.assertFalse(c['fresh'])
        self.assertAlmostEqual(c['outputUSDPerMillion'], 0.22)

    def test_no_feed_at_all(self):
        for feed in (None, {}, {'status': 'missing', 'data': None}):
            c = spot_price.current(feed, GEMMA, NOW)
            self.assertIsNone(c['inputUSDPerMillion'], feed)
            self.assertEqual(c['status'], 'unlisted')


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        nc.NetworkCells10m(self.h)  # creates the table
        hour = int(NOW) // 3600 * 3600 - 3600
        b0, b1, b2 = hour, hour + 600, hour + 1200
        buckets = {
            b0: bucket(b0, [[GEMMA, 10.0, 42000, 220000, 21000], [GPT, 3.0, 50000, 200000, None]]),
            b1: bucket(b1, [[GEMMA, 11.0, 40000, 210000, 20000]]),
            b2: bucket(b2, [[GEMMA, 12.0, None, 210000, 20000]]),
        }
        self.h.db.execute(
            'INSERT INTO network_cell_10m(hour,buckets,data) VALUES(?,?,?)',
            (hour, 3, nc.encode(buckets)),
        )
        self.h.db.commit()
        self.b = (b0, b1, b2)

    def tearDown(self):
        self.h.close()

    def test_one_models_prices_in_usd_per_million_with_gaps_as_none(self):
        b0, b1, b2 = self.b
        rows = spot_price.history(self.h, GEMMA, NOW - 86400, NOW)
        self.assertEqual(
            rows, [[b0, 0.042, 0.22], [b1, 0.04, 0.21], [b2, None, 0.21]]
        )
        self.assertEqual(spot_price.history(self.h, GPT, NOW - 86400, NOW), [[b0, 0.05, 0.2]])
        self.assertEqual(spot_price.history(self.h, 'never', NOW - 86400, NOW), [])

    def test_report_carries_now_and_the_day(self):
        r = spot_price.report(FEED, self.h, GEMMA, NOW)
        self.assertEqual(r['model'], GEMMA)
        self.assertEqual(r['fields'], ['at', 'inputUSDPerMillion', 'outputUSDPerMillion'])
        self.assertEqual(r['current']['status'], 'current')
        self.assertEqual(len(r['history']), 3)
        self.assertEqual(r['until'], NOW)
        self.assertEqual(r['since'], NOW - 86400)
        json.dumps(r, allow_nan=False)

    def test_report_rejects_bad_input(self):
        for model in ('', None, 'x' * 513, 5):
            with self.assertRaises(ValueError):
                spot_price.report(FEED, self.h, model, NOW)
        for hours in (0, -1, 24 * 8, float('nan'), 'a'):
            with self.assertRaises(ValueError):
                spot_price.report(FEED, self.h, GEMMA, NOW, hours)
        with self.assertRaises(ValueError):
            spot_price.report(FEED, self.h, GEMMA, float('inf'))

    def test_unreadable_row_is_skipped(self):
        self.h.db.execute(
            'INSERT INTO network_cell_10m(hour,buckets,data) VALUES(?,?,?)',
            (int(NOW) // 3600 * 3600, 1, zlib.compress(b'garbage')),
        )
        self.h.db.commit()
        self.assertEqual(len(spot_price.history(self.h, GEMMA, NOW - 86400, NOW)), 3)


if __name__ == '__main__':
    unittest.main()
