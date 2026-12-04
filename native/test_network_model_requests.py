import os
import time
import unittest
from datetime import datetime, timezone

from history import History
import network_model_requests as nmr

H = 3600
D = 86400
T0 = int(datetime(2026, 10, 1, tzinfo=timezone.utc).timestamp())


_saved_zone = []


def setUpModule():
    # Set here, not at import: unittest discover imports every test module first, so a zone set at
    # import time would change the clock for the whole run (and for modules that already read it).
    _saved_zone.append(os.environ.get('TZ'))
    os.environ['TZ'] = 'UTC'
    time.tzset()


def tearDownModule():
    zone = _saved_zone.pop()
    if zone is None:
        os.environ.pop('TZ', None)
    else:
        os.environ['TZ'] = zone
    time.tzset()


def iso(at):
    return datetime.fromtimestamp(at, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def reading(start, seconds, series):
    """series: {model: [requests or None per bucket]} in the public file's shape."""
    return {
        'bucket_seconds': seconds,
        'models': [
            {
                'model': model,
                'time_series': [
                    {
                        'timestamp': iso(start + i * seconds),
                        'counts': None
                        if v is None
                        else {'requests': v, 'completed': int(v * 0.9)},
                    }
                    for i, v in enumerate(values)
                ],
            }
            for model, values in series.items()
        ],
    }


class NetworkModelRequestsTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')

    def tearDown(self):
        self.h.close()

    def rows(self):
        return {
            (m, hour): (r, res)
            for m, hour, r, res in self.h.db.execute(
                'SELECT model,hour,requests,res FROM network_model_requests'
            )
        }

    def test_a_daily_bucket_is_shared_over_its_hours_and_hidden_hours_are_skipped(self):
        nmr.save(self.h, reading(T0, D, {'a': [2400, None], 'b': [None, 480]}))
        rows = self.rows()
        self.assertEqual(len(rows), 48)
        self.assertEqual(rows[('a', T0)], (100, D))
        self.assertEqual(rows[('b', T0 + D + 23 * H)], (20, D))
        self.assertNotIn(('a', T0 + D), rows)

    def test_a_bucket_that_began_before_recording_is_shared_over_the_hours_after_it(self):
        data = reading(T0, D, {'a': [1200]})
        data['collection_started_at'] = iso(T0 + 12 * H + 1800)
        nmr.save(self.h, data)
        rows = self.rows()
        self.assertEqual(min(h for _, h in rows), T0 + 13 * H)
        self.assertEqual(len(rows), 11)
        self.assertAlmostEqual(sum(r for r, _ in rows.values()), 1200)

    def test_finer_readings_replace_coarse_ones_and_coarse_never_overwrite_finer(self):
        nmr.save(self.h, reading(T0, D, {'a': [2400]}))
        nmr.save(self.h, reading(T0, 6 * H, {'a': [600, 600, 600, 0]}))
        rows = self.rows()
        self.assertEqual(rows[('a', T0)], (100, 6 * H))
        self.assertEqual(rows[('a', T0 + 18 * H)], (0, 6 * H))
        nmr.save(self.h, reading(T0, H, {'a': [30] * 24}))
        self.assertEqual(self.rows()[('a', T0 + 5 * H)], (30, H))
        nmr.save(self.h, reading(T0, D, {'a': [24000]}))
        self.assertEqual(self.rows()[('a', T0 + 5 * H)], (30, H))
        self.assertEqual(sum(r for r, _ in self.rows().values()), 720)

    def test_hourly_readings_are_revised_but_a_shifted_day_is_not(self):
        nmr.save(self.h, reading(T0, H, {'a': [10, 10]}))
        nmr.save(self.h, reading(T0, H, {'a': [12, None]}))
        self.assertEqual(self.rows()[('a', T0)][0], 12)
        self.assertEqual(self.rows()[('a', T0 + H)][0], 10)
        nmr.save(self.h, reading(T0 + 10 * D, D, {'b': [2400]}))
        nmr.save(self.h, reading(T0 + 10 * D + H, D, {'b': [4800]}))
        self.assertEqual(self.rows()[('b', T0 + 10 * D + H)], (100, D))
        self.assertEqual(self.rows()[('b', T0 + 11 * D)], (200, D))

    def test_a_bad_reading_is_refused_and_odd_buckets_are_skipped(self):
        for bad in ({'bucket_seconds': 60, 'models': []}, {'bucket_seconds': 5400, 'models': []}):
            with self.assertRaises(ValueError):
                nmr.save(self.h, bad)
        data = reading(T0, H, {'a': [5]})
        data['models'].append({'model': 7, 'time_series': []})
        data['models'][0]['time_series'][0]['counts']['completed'] = 99
        nmr.save(self.h, data)
        self.assertEqual(self.h.db.execute('SELECT completed FROM network_model_requests').fetchone()[0], None)

    def fill(self, days, per_hour, model='a', start=T0):
        nmr.save(self.h, reading(start, H, {model: [per_hour] * (days * 24)}))

    def test_empty_history_has_no_buckets(self):
        v = nmr.view(self.h, '30d', T0)
        self.assertEqual((v['buckets'], v['models'], v['week'], v['coverageStart']), ([], [], None, None))

    def test_views_bucket_by_hour_and_by_local_day(self):
        self.fill(10, 10)
        self.fill(10, 1, 'b', T0)
        hourly = nmr.view(self.h, '24h')
        self.assertEqual(len(hourly['buckets']), 24)
        self.assertEqual(hourly['unit'], 'hour')
        self.assertEqual(hourly['buckets'][-1]['to'], T0 + 10 * D)
        self.assertEqual(hourly['buckets'][0]['values'], {'a': 10, 'b': 1})
        week = nmr.view(self.h, '7d')
        self.assertEqual(len(week['buckets']), 28)
        self.assertEqual(week['unit'], '6h')
        self.assertEqual([b['values'] for b in week['buckets'][:1]], [{'a': 60, 'b': 6}])
        self.assertEqual({b['to'] - b['from'] for b in week['buckets']}, {6 * H})
        self.assertEqual(week['buckets'][0]['from'], T0 + 3 * D)
        self.assertEqual(week['models'], ['a', 'b'])
        self.assertFalse(any(b['partial'] for b in week['buckets']))
        month = nmr.view(self.h, '30d')
        self.assertEqual(len(month['buckets']), 30)
        self.assertEqual(sum(1 for b in month['buckets'] if b['values']), 10)
        everything = nmr.view(self.h, 'all')
        self.assertEqual(len(everything['buckets']), 10)
        self.assertEqual(everything['coverageStart'], T0)
        self.assertEqual(everything['coverageEnd'], T0 + 10 * D)

    def test_the_last_week_is_cut_at_local_slots_even_on_a_day_the_clock_changes(self):
        zone = os.environ['TZ']
        os.environ['TZ'] = 'America/Chicago'
        time.tzset()
        try:
            # Nov 1 2026 has 25 hours: 02:00 CDT went back to 01:00 CST
            start = int(datetime(2026, 10, 27, 5, tzinfo=timezone.utc).timestamp())
            self.fill(9, 10, start=start)
            week = nmr.view(self.h, '7d')
            buckets = week['buckets']
            self.assertEqual(week['unit'], '6h')
            self.assertEqual([datetime.fromtimestamp(b['from']).hour for b in buckets[:5]], [0, 6, 12, 18, 0])
            self.assertTrue(all(a['to'] == b['from'] for a, b in zip(buckets, buckets[1:])))
            self.assertEqual(sorted({(b['to'] - b['from']) // H for b in buckets}), [6, 7])
            long = [b for b in buckets if b['to'] - b['from'] == 7 * H]
            self.assertEqual([datetime.fromtimestamp(b['from']).strftime('%m-%d %H') for b in long], ['11-01 00'])
            self.assertEqual(round(sum(b['values'].get('a', 0) for b in buckets)), 168 * 10)
            self.assertTrue(buckets[-1]['partial'])
        finally:
            os.environ['TZ'] = zone
            time.tzset()

    def test_the_first_and_the_unfinished_day_are_partial(self):
        nmr.save(self.h, reading(T0 + 6 * H, H, {'a': [10] * 30}))
        buckets = nmr.view(self.h, 'all')['buckets']
        self.assertEqual([b['partial'] for b in buckets], [True, True])

    def test_long_histories_are_shown_by_the_week(self):
        nmr.save(self.h, reading(T0, D, {'a': [2400] * 130}))
        v = nmr.view(self.h, 'all')
        self.assertEqual(v['unit'], 'week')
        self.assertEqual(sum(b['values'].get('a', 0) for b in v['buckets']), 130 * 2400)
        self.assertEqual(datetime.fromtimestamp(v['buckets'][0]['from']).weekday(), 0)

    def test_the_week_is_compared_with_the_week_before(self):
        nmr.save(self.h, reading(T0, H, {'a': [10] * 168 + [5] * 168, 'b': [5] * 336, 'c': [0.01] * 336}))
        week = nmr.view(self.h, '7d')['week']
        self.assertEqual((week['last'], week['before']), (168 * 5 + 168 * 5 + 2, 168 * 10 + 168 * 5 + 2))
        self.assertAlmostEqual(week['models']['a']['change'], -0.5)
        self.assertAlmostEqual(week['models']['b']['change'], 0.0)
        self.assertIsNone(week['models']['c']['change'])

    def test_no_week_comparison_without_enough_recorded_hours(self):
        self.fill(10, 10)
        self.assertIsNone(nmr.view(self.h, '7d')['week'])
        self.setUp()
        self.fill(14, 10)
        self.assertIsNotNone(nmr.view(self.h, '7d')['week'])
        self.setUp()
        self.fill(6, 10, start=T0)
        self.fill(7, 10, start=T0 + 6 * D)
        self.assertIsNotNone(nmr.view(self.h, '7d')['week'])
        self.setUp()
        self.fill(3, 10, start=T0)
        self.fill(10, 10, start=T0 + 6 * D)
        self.assertIsNone(nmr.view(self.h, '7d')['week'])

    def test_bad_range_is_refused(self):
        with self.assertRaises(ValueError):
            nmr.view(self.h, '90d')


if __name__ == '__main__':
    unittest.main()
