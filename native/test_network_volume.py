import unittest
from datetime import datetime, timezone

import network_supply_demand as nsd
import network_volume as nv
from history import History
from test_network_supply_demand import point, reading

H = 3600
D = 86400
T0 = int(datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp())
PRICES = {'prices': [{'model': 'a', 'input_price': 100_000, 'output_price': 1_000_000}]}


def iso(at):
    return datetime.fromtimestamp(at, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


class VolumeTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')

    def tearDown(self):
        self.h.close()

    def series(self, start, seconds, values, prompt=10, completion=1):
        self.h.save_network_series(
            {
                'bucket_seconds': seconds,
                'time_series': [
                    {
                        'timestamp': iso(start + i * seconds),
                        'requests': v,
                        'prompt_tokens': v * prompt,
                        'completion_tokens': v * completion,
                    }
                    for i, v in enumerate(values)
                ],
            }
        )

    def test_buckets_are_local_and_end_with_the_open_one(self):
        now = T0 + 14 * D + 6 * H
        v = nv.view(self.h, None, now - 7 * D, offset=-5 * H, now=now)
        # the bucket holding the start (1 hour of it in the period) through the open one
        self.assertEqual(len(v['buckets']), 43)
        self.assertTrue(v['live'])
        last = v['buckets'][-1]
        self.assertTrue(last['open'])
        self.assertFalse(v['buckets'][-2]['open'])
        # local midnight 5 hours behind UTC: 4-hour buckets start at 05Z, 09Z, ...
        self.assertEqual((last['from'] - 5 * H) % (4 * H), 0)
        self.assertLessEqual(last['from'], now)
        self.assertGreater(last['to'], now)

    def test_index_is_against_the_week_before(self):
        # two weeks of hourly readings: 100 requests an hour, then 50 in the week shown
        now = T0 + 14 * D - 1
        self.series(T0, H, [100] * (7 * 24) + [50] * (7 * 24), completion=2)
        v = nv.view(self.h, None, now + 1 - 7 * D, now=now)
        self.assertEqual(v['usual']['requests'], {'value': 100, 'from': 'before'})
        self.assertTrue(all(b['index']['requests'] == 50 for b in v['buckets']))
        self.assertTrue(all(b['index']['completion'] == 50 for b in v['buckets']))
        self.assertEqual(v['buckets'][0]['values']['completion'], 100)

    def test_without_the_week_before_the_usual_level_is_the_week_shown(self):
        now = T0 + 7 * D - 1
        self.series(T0, H, [100] * (3 * 24) + [300] * (4 * 24))
        v = nv.view(self.h, None, now + 1 - 7 * D, now=now)
        self.assertEqual(v['usual']['requests']['from'], 'shown')
        self.assertAlmostEqual(v['usual']['requests']['value'], (3 * 100 + 4 * 300) / 7)

    def test_a_coarse_reading_is_shared_and_thin_buckets_are_empty(self):
        now = T0 + 2 * D - 1
        # one daily reading of 2400: 100 an hour in every hourly bucket of day 1
        self.series(T0, D, [2400])
        # day 2: only 20 minutes of the first hour
        self.series(T0 + D, 60, [1] * 20)
        v = nv.view(self.h, None, now + 1 - 2 * D, now=now)
        day1 = v['buckets'][:24]
        self.assertTrue(all(abs(b['values']['requests'] - 100) < 1e-6 for b in day1))
        self.assertIsNone(v['buckets'][24]['values']['requests'])

    def test_the_open_bucket_is_a_rate_over_the_time_covered(self):
        now = T0 + 7 * D + 30 * 60
        self.series(T0 + 7 * D, 60, [2] * 30)
        v = nv.view(self.h, None, now + 1 - 2 * D, now=now)
        self.assertTrue(v['buckets'][-1]['open'])
        self.assertAlmostEqual(v['buckets'][-1]['values']['requests'], 120)

    def test_pay_per_mac_is_list_price_tokens_over_loaded_macs(self):
        now = T0 + 2 * D - 1
        # 24 hours of model a: 1M prompt and 1M completion tokens on 4 loaded Macs
        nsd.save(
            self.h,
            reading(
                T0 + D,
                H,
                {'a': [point(10, prompt=1_000_000, completion=1_000_000, loaded=4, busy=1)] * 24},
            ),
        )
        v = nv.view(self.h, PRICES, now + 1 - 2 * D, now=now)
        # (1M x 0.1 + 1M x 1) / 1e6 dollars = $1.10 over 4 Macs
        self.assertAlmostEqual(v['buckets'][24]['values']['pay'], 0.275)
        self.assertIsNone(v['buckets'][0]['values']['pay'])
        self.assertEqual(v['buckets'][24]['index']['pay'], 100)
        # no prices: no pay line
        self.assertIsNone(
            nv.view(self.h, None, now + 1 - 2 * D, now=now)['buckets'][24]['values']['pay']
        )

    def test_bad_arguments(self):
        with self.assertRaises(ValueError):
            nv.view(self.h, None, T0 + D, T0, now=T0 + 2 * D)
        with self.assertRaises(ValueError):
            nv.view(self.h, None, T0, offset=20 * H, now=T0 + D)

    def test_bucket_size_follows_the_period(self):
        self.assertEqual(nv.bucket_size(D), H)
        self.assertEqual(nv.bucket_size(3 * D), 2 * H)
        self.assertEqual(nv.bucket_size(7 * D), 4 * H)
        self.assertEqual(nv.bucket_size(30 * D), 12 * H)
        self.assertEqual(nv.bucket_size(90 * D), D)

    def test_all_history_starts_at_the_first_reading_and_a_custom_end_is_not_live(self):
        self.series(T0, H, [100] * 72)
        now = T0 + 10 * D
        v = nv.view(self.h, None, now=now)
        self.assertEqual(v['buckets'][0]['from'], T0)
        self.assertEqual(v['usual']['requests']['from'], 'shown')
        c = nv.view(self.h, None, T0, T0 + D, now=now)
        self.assertFalse(c['live'])
        self.assertEqual(len(c['buckets']), 24)
        self.assertFalse(any(b['open'] for b in c['buckets']))

    def test_markers_known_events_dips_and_bursts(self):
        # 3 days of steady hours, then a dip (output tokens a quarter), then a burst of short calls
        base = 1792710000 - 3 * D  # three days before the routing shift
        values = [(100, 10, 1)] * 72 + [(100, 10, 0.25)] * 2 + [(100, 10, 1)] * 5 + [(1000, 1, 1)]
        self.h.save_network_series(
            {
                'bucket_seconds': H,
                'time_series': [
                    {
                        'timestamp': iso(base + i * H),
                        'requests': r,
                        'prompt_tokens': r * p,
                        'completion_tokens': r * c,
                    }
                    for i, (r, p, c) in enumerate(values)
                ],
            }
        )
        v = nv.view(self.h, None, base + 2 * D, now=base + len(values) * H + 30 * 60)
        kinds = [(m['kind'], (m['at'] - base) // H) for m in v['markers']]
        self.assertEqual(kinds, [('event', 72), ('dip', 72), ('burst', 79)])


class LowDemandTests(unittest.TestCase):
    """low_demand(): output tokens under their 10th percentile for the hour of day, 6 h running."""

    def setUp(self):
        self.h = History(':memory:')
        self.addCleanup(self.h.close)

    def hours(self, values, start=T0):
        """Hourly readings: values are output tokens; requests and prompts stay level."""
        self.h.save_network_series(
            {
                'bucket_seconds': H,
                'time_series': [
                    {
                        'timestamp': iso(start + i * H),
                        'requests': 100,
                        'prompt_tokens': 1000,
                        'completion_tokens': v,
                    }
                    for i, v in enumerate(values)
                ],
            }
        )

    def usual(self, days=14):
        # each hour of day varies 90-110 over the days, so the 10th percentile is about 92
        return [90 + (d * 7 % 21) for d in range(days) for _ in range(24)]

    def test_six_low_hours_in_a_row_alert(self):
        values = self.usual() + [100] * 4 + [40] * 6
        self.hours(values)
        now = T0 + len(values) * H + 60
        low = nv.low_demand(self.h, now)
        self.assertEqual(low['hours'], 6)
        self.assertEqual(low['start'], T0 + (len(values) - 6) * H)
        self.assertAlmostEqual(low['share'], 0.4, delta=0.03)

    def test_five_hours_or_a_normal_hour_is_not_enough(self):
        self.hours(self.usual() + [40] * 5)
        self.assertIsNone(nv.low_demand(self.h, T0 + (14 * 24 + 5) * H + 60))
        h = History(':memory:')
        self.addCleanup(h.close)
        self.h = h
        self.hours(self.usual() + [40] * 3 + [100] + [40] * 3)
        self.assertIsNone(nv.low_demand(self.h, T0 + (14 * 24 + 7) * H + 60))

    def test_too_few_days_to_judge(self):
        days = nv.LOW_MIN_DAYS - 1
        self.hours(self.usual(days) + [10] * 8)
        self.assertIsNone(nv.low_demand(self.h, T0 + (days * 24 + 8) * H + 60))


if __name__ == '__main__':
    unittest.main()
