import json
import unittest

import network_board
import network_cells10m as nc
from history import History
from test_spot_price import FEED, GEMMA, GPT, NOW, bucket

QWEN = 'qwen3.8-27b'
BOARD_FEED = {
    **FEED,
    'data': {
        **FEED['data'],
        'prices': [
            *FEED['data']['prices'],
            {'model': QWEN, 'input_price': 35000, 'output_price': 2200000},
            {'model': 'twice', 'input_price': 1000, 'output_price': 1000},
            {'model': 'twice', 'input_price': 2000, 'output_price': 2000},
        ],
    },
}


def store(h, buckets):
    by_hour = {}
    for b in buckets:
        by_hour.setdefault(int(b['at']) // 3600 * 3600, {})[b['at']] = b
    for hour, rows in by_hour.items():
        h.db.execute(
            'INSERT INTO network_cell_10m(hour,buckets,data) VALUES(?,?,?)',
            (hour, len(rows), nc.encode(rows)),
        )
    h.db.commit()


class BoardTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        nc.NetworkCells10m(self.h)

    def tearDown(self):
        self.h.close()

    def test_every_listed_model_highest_output_first_never_a_fallback_or_zero(self):
        p = network_board.prices(BOARD_FEED, self.h, NOW)
        self.assertEqual([m['model'] for m in p['models']], [QWEN, GEMMA])
        self.assertAlmostEqual(p['models'][0]['outputUSDPerMillion'], 2.2)
        self.assertAlmostEqual(p['models'][1]['inputUSDPerMillion'], 0.042)
        # Malformed ('broken'), listed twice ('twice') and unlisted (GPT) are left out.
        self.assertNotIn(GPT, [m['model'] for m in p['models']])
        self.assertTrue(p['fresh'])
        self.assertIsNone(p['models'][0]['weekAgo'])

    def test_no_feed_is_an_empty_list(self):
        for feed in (None, {}, {'status': 'missing', 'data': None}):
            p = network_board.prices(feed, self.h, NOW)
            self.assertEqual(p['models'], [])
            self.assertFalse(p['fresh'])

    def test_price_a_week_ago_from_the_first_bucket_listing_the_model(self):
        start = int(NOW - network_board.WEEK) // 600 * 600 + 600
        store(
            self.h,
            [
                bucket(start, [[GEMMA, 10.0, None, 200000, None]]),
                bucket(start + 600, [[GEMMA, 10.0, 40000, 180000, None], [QWEN, 1.0, 30000, 2000000, None]]),
                bucket(start + 1200, [[GEMMA, 10.0, 41000, 190000, None]]),
            ],
        )
        p = {m['model']: m for m in network_board.prices(BOARD_FEED, self.h, NOW)['models']}
        self.assertAlmostEqual(p[GEMMA]['weekAgo']['outputUSDPerMillion'], 0.18)
        self.assertAlmostEqual(p[GEMMA]['weekAgo']['inputUSDPerMillion'], 0.04)
        self.assertAlmostEqual(p[QWEN]['weekAgo']['outputUSDPerMillion'], 2.0)

    def test_the_day_sums_counted_buckets_and_says_how_much_it_covers(self):
        at = int(NOW) // 600 * 600 - 3000
        counted = [{**bucket(at + 600 * k, []), 'requests': 100, 'prompt_tokens': 5000, 'completion_tokens': 2000} for k in range(3)]
        missing = {**bucket(at + 1800, []), 'requests': None}
        store(self.h, [*counted, missing])
        d = network_board.day(self.h, NOW)
        self.assertEqual(d['requests'], 300)
        self.assertEqual(d['promptTokens'], 15000)
        self.assertEqual(d['outputTokens'], 6000)
        self.assertEqual(d['coveredSeconds'], 1800)

    def test_no_rows_is_unknown_not_zero(self):
        d = network_board.day(self.h, NOW)
        self.assertIsNone(d['requests'])
        self.assertEqual(d['coveredSeconds'], 0)

    def test_report_is_json(self):
        json.dumps(network_board.report(BOARD_FEED, self.h, NOW), allow_nan=False)
        with self.assertRaises(ValueError):
            network_board.report(BOARD_FEED, self.h, float('nan'))


if __name__ == '__main__':
    unittest.main()
