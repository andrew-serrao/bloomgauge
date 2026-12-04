import os
import threading
import time
import unittest
from datetime import datetime, timezone

import network
import network_model_requests as nmr
import network_supply_demand as nsd
from history import History

H = 3600
D = 86400
T0 = int(datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp())


_saved_zone = []


def setUpModule():
    # Set here, not at import (see test_network_model_requests.py).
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


def point(
    requests=None,
    served=None,
    no_free=0,
    too_slow=0,
    prompt=0,
    completion=0,
    loaded=None,
    busy=None,
):
    """One bucket in the public file's shape; requests None hides its demand, loaded None its
    supply."""
    demand = None
    if requests is not None:
        demand = {
            'requests': requests,
            'served': requests - no_free - too_slow if served is None else served,
            'turned_away': {
                'no_free_machine': no_free,
                'too_slow': too_slow,
                'timed_out': 0,
                'too_large': 0,
                'coordinator': 0,
            },
            'failed': 0,
            'cancelled': 0,
            'unknown': 0,
            'input_tokens': prompt,
            'output_tokens': completion,
        }
    supply = None if loaded is None else {'avg_loaded_machines': loaded, 'avg_busy_machines': busy}
    return {'demand': demand, 'supply': supply}


def reading(start, seconds, series, window=None, began=None, summary=None):
    """series: {model: [point(...) per bucket]}; summary: {model: model-level fields}."""
    data = {
        'window': window or {H: '24h', 6 * H: '7d', D: '30d'}.get(seconds),
        'start_at': iso(start),
        'end_at': iso(start + seconds * max(len(v) for v in series.values())),
        'bucket_seconds': seconds,
        'models': [
            {
                'model': model,
                **(summary or {}).get(model, {}),
                'time_series': [
                    {'timestamp': iso(start + i * seconds), **p} for i, p in enumerate(points)
                ],
            }
            for model, points in series.items()
        ],
    }
    if began is not None:
        data['collection_started_at'] = iso(began)
    return data


def old_reading(start, series):
    """The older model-demand file, hourly: series {model: [requests or None]}."""
    return {
        'bucket_seconds': H,
        'models': [
            {
                'model': model,
                'time_series': [
                    {
                        'timestamp': iso(start + i * H),
                        'counts': None if v is None else {'requests': v, 'completed': v},
                    }
                    for i, v in enumerate(values)
                ],
            }
            for model, values in series.items()
        ],
    }


class SaveTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')

    def tearDown(self):
        self.h.close()

    def cells(self):
        return {
            (m, hour): (res, requests, prompt, loaded)
            for m, hour, res, requests, prompt, loaded in self.h.db.execute(
                'SELECT model,hour,res,requests,input_tokens,loaded FROM network_supply_demand'
            )
        }

    def test_hourly_points_are_kept_hidden_ones_as_empty_cells_and_supply_on_its_own(self):
        nsd.save(
            self.h,
            reading(
                T0,
                H,
                {
                    'a': [point(100, prompt=1000, loaded=4, busy=1), point(loaded=5, busy=2)],
                    'b': [point(), point(30, prompt=300)],
                },
            ),
        )
        cells = self.cells()
        self.assertEqual(cells[('a', T0)], (H, 100, 1000, 4))
        self.assertEqual(cells[('a', T0 + H)], (H, None, None, 5))
        self.assertEqual(cells[('b', T0)], (H, None, None, None))
        self.assertEqual(cells[('b', T0 + H)], (H, 30, 300, None))

    def test_hours_before_recording_began_are_left_out(self):
        nsd.save(self.h, reading(T0, H, {'a': [point(9707), point(100)]}, began=T0 + 54 * 60))
        self.assertEqual(list(self.cells()), [('a', T0 + H)])
        nsd.save(self.h, reading(T0 - D + H, D, {'a': [point(2400)]}, began=T0 + 54 * 60))
        self.assertEqual(list(self.cells()), [('a', T0 + H)])

    def test_a_coarse_bucket_fills_only_open_hours_with_what_finer_cells_leave_unexplained(self):
        # 3 published hours, 1 hidden, 2 never read: the 6-hour bucket holds the published ones
        nsd.save(self.h, reading(T0, H, {'a': [point(100), point(200), point(), point(50)]}))
        nsd.save(self.h, reading(T0, 6 * H, {'a': [point(550, prompt=600, loaded=3, busy=1)]}))
        cells = self.cells()
        self.assertEqual(cells[('a', T0 + 3 * H)], (H, 50, 0, None))
        self.assertEqual(cells[('a', T0 + 2 * H)], (H, None, None, None))
        self.assertEqual(cells[('a', T0 + 4 * H)], (6 * H, 100, 300, 3))
        self.assertEqual(cells[('a', T0 + 5 * H)], (6 * H, 100, 300, 3))
        total = self.h.db.execute('SELECT SUM(requests) FROM network_supply_demand').fetchone()[0]
        self.assertEqual(total, 550)

    def test_finer_readings_replace_coarse_ones_coarse_never_overwrite_and_hours_are_revised(self):
        nsd.save(self.h, reading(T0, D, {'a': [point(2400)]}))
        self.assertEqual(self.cells()[('a', T0)], (D, 100, 0, None))
        nsd.save(self.h, reading(T0, 6 * H, {'a': [point(600), point(600), point(600), point(0)]}))
        self.assertEqual(self.cells()[('a', T0)], (6 * H, 100, 0, None))
        nsd.save(self.h, reading(T0, H, {'a': [point(30)] * 24}))
        nsd.save(self.h, reading(T0, D, {'a': [point(24000)]}))
        self.assertEqual(self.cells()[('a', T0 + 5 * H)], (H, 30, 0, None))
        nsd.save(self.h, reading(T0, H, {'a': [point(40)]}))
        self.assertEqual(self.cells()[('a', T0)][1], 40)
        # a hidden bucket fills its open hours as empty cells
        nsd.save(self.h, reading(T0 + D, 6 * H, {'a': [point(loaded=2)]}))
        self.assertEqual(self.cells()[('a', T0 + D + 5 * H)], (6 * H, None, None, 2))

    def test_a_shifted_coarse_bucket_fills_only_the_hour_it_adds(self):
        nsd.save(self.h, reading(T0, 6 * H, {'a': [point(600)]}))
        nsd.save(self.h, reading(T0 + H, 6 * H, {'a': [point(800)]}))
        cells = self.cells()
        self.assertEqual(cells[('a', T0 + 5 * H)], (6 * H, 100, 0, None))
        self.assertEqual(cells[('a', T0 + 6 * H)], (6 * H, 300, 0, None))

    def test_a_bad_reading_is_refused_and_odd_points_are_skipped(self):
        for bad in (
            {'bucket_seconds': 60, 'models': []},
            {'bucket_seconds': 5400, 'models': []},
            {'bucket_seconds': H},
        ):
            with self.assertRaises(ValueError):
                nsd.save(self.h, bad)
        data = reading(T0, H, {'a': [point(5, prompt=-1), point(-3)]})
        data['models'] += [7, {'model': 'b', 'time_series': ['x', {'timestamp': 'soon'}, {}]}]
        data['models'][0]['time_series'].append({'timestamp': iso(T0 + 2 * H + 60)})
        self.assertEqual(nsd.save(self.h, data), 2)
        cells = self.cells()
        self.assertEqual(cells[('a', T0)], (H, 5, None, None))
        self.assertEqual(cells[('a', T0 + H)], (H, None, None, None))


class SummaryTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')

    def tearDown(self):
        self.h.close()

    def test_none_before_the_first_day_reading(self):
        self.assertIsNone(nsd.summary(self.h))
        nsd.save(self.h, reading(T0, 6 * H, {'a': [point(10)]}))
        self.assertIsNone(nsd.summary(self.h))

    def test_each_model_s_day_with_its_label_reason_machines_tokens_and_lasting_shortage(self):
        # 'a' is short of machines in its last 10 hours (no free machine), 'b' never
        series = {
            'a': [point(100, loaded=4, busy=1)] * 14
            + [point(100, no_free=5, loaded=4, busy=1)] * 10,
            'b': [point(50, too_slow=1, prompt=2000, completion=100, loaded=10, busy=2)] * 24,
        }
        data = reading(
            T0,
            H,
            series,
            summary={
                'a': {
                    'status': 'needs_machines',
                    'demand': {
                        'requests': 2400,
                        'served': 2300,
                        'turned_away': {'no_free_machine': 50, 'too_slow': 30, 'timed_out': 20},
                        'input_tokens': 4_600_000,
                        'output_tokens': 230_000,
                    },
                    'supply': {
                        'avg_loaded_machines': 4.0,
                        'avg_busy_machines': 1.0,
                        'busy_share': 0.25,
                    },
                },
                'b': {'status': 'mystery', 'demand': None, 'supply': None},
            },
        )
        data['status_rules'] = {'needs_machines_no_free_machine_share': 0.04, 'unknown_rule': 1}
        nsd.save(self.h, data)
        s = nsd.summary(self.h)
        self.assertEqual((s['from'], s['to']), (T0, T0 + D))
        a = s['models']['a']
        self.assertEqual(a['label'], 'needs_machines')
        self.assertAlmostEqual(a['turnedAway'], 100 / 2400)
        self.assertEqual(a['reason'], 'no_free_machine')
        self.assertEqual((a['machines'], a['busy']), (4.0, 0.25))
        self.assertEqual((a['prompt'], a['completion']), (2000, 100))
        self.assertEqual(a['short'], {'hours': 10, 'of': 12})
        b = s['models']['b']
        self.assertEqual(
            (b['label'], b['requests'], b['turnedAway'], b['reason']), (None, None, None, None)
        )
        self.assertEqual(b['short'], {'hours': 0, 'of': 12})
        # the published rule is used: 5% no free machine is short at 4%, not at 6%
        data['status_rules'] = {'needs_machines_no_free_machine_share': 0.06}
        nsd.save(self.h, data)
        self.assertEqual(nsd.summary(self.h)['models']['a']['short'], {'hours': 0, 'of': 12})

    def test_a_model_s_usual_completion_tokens_come_from_hours_before_the_newest_day(self):
        # Two days saved: 100 out a request the first, 10 the second (a day of short calls).
        old = [point(100, prompt=200_000, completion=10_000)] * 24
        new = [point(100, prompt=60_000, completion=1_000)] * 24
        nsd.save(self.h, reading(T0, H, {'a': old + new}))
        data = reading(T0 + D, H, {'a': new}, summary={'a': {'demand': {'requests': 2400, 'served': 2400, 'input_tokens': 1_440_000, 'output_tokens': 24_000}}})
        nsd.save(self.h, data)
        a = nsd.summary(self.h)['models']['a']
        self.assertEqual(a['completion'], 10)
        self.assertEqual(a['completionUsual'], 100)
        # Under USUAL_MIN_HOURS hours before the newest day: no usual level.
        h = History(':memory:')
        try:
            nsd.save(h, reading(T0 + D - 10 * H, H, {'a': old[:10] + new}))
            nsd.save(h, data)
            self.assertIsNone(nsd.summary(h)['models']['a']['completionUsual'])
        finally:
            h.close()

    def test_an_old_reading_says_nothing_and_a_mac_s_ids_read_the_file_s(self):
        nsd.save(
            self.h,
            reading(
                T0,
                H,
                {'gemma-4-26b': [point(100)] * 24, 'b': [point(10)] * 24},
                summary={'gemma-4-26b': {'status': 'crowded'}},
            ),
        )
        fetched = self.h.cache(nsd.LATEST)['fetchedAt']
        found = nsd.facts(self.h, ['gemma-4-26b-qat-4bit', 'b', 'c'], fetched + 60)
        self.assertEqual(found['gemma-4-26b-qat-4bit']['label'], 'crowded')
        self.assertEqual(found['b']['short'], {'hours': 0, 'of': 12})
        self.assertIsNone(found['c'])
        later = fetched + nsd.FRESH_SECONDS + 1
        self.assertIsNone(nsd.summary(self.h, later))
        self.assertEqual(nsd.facts(self.h, ['b'], later), {})
        empty = History(':memory:')
        self.addCleanup(empty.close)
        self.assertEqual(nsd.facts(empty, ['b']), {})

    def test_the_rule_counts_busy_machines_and_demand_without_machines(self):
        rules = nsd.RULES
        self.assertTrue(nsd.short_of_machines(10, 0, 4, 3, rules))
        self.assertFalse(nsd.short_of_machines(10, 0, 4, 2, rules))
        self.assertTrue(nsd.short_of_machines(10, 0, 0.2, 0, rules))
        self.assertFalse(nsd.short_of_machines(10, 0, None, None, rules))
        self.assertFalse(nsd.short_of_machines(0, 0, 0, 0, rules))


class NeedsTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')

    def tearDown(self):
        self.h.close()

    def seed(self, series, labels):
        nsd.save(
            self.h,
            reading(T0, H, series, summary={m: {'status': s} for m, s in labels.items()}),
        )

    def short(self, hours):
        """24 hours, the last `hours` of them short of machines (5% turned away, no free machine)."""
        return [point(100, loaded=4, busy=1)] * (24 - hours) + [
            point(100, no_free=5, loaded=4, busy=1)
        ] * hours

    def test_a_model_is_news_only_when_labeled_and_short_in_enough_of_the_last_hours(self):
        self.seed(
            {'a': self.short(8), 'b': self.short(3), 'c': self.short(8), 'd': self.short(12)},
            {'a': 'needs_machines', 'b': 'needs_machines', 'c': 'balanced', 'd': 'needs_machines'},
        )
        found = nsd.needs(self.h, ['a', 'b', 'c', 'd', 'e'])
        # sorted by the hours it held; b is under the bar, c is not labeled, e is not in the file
        self.assertEqual([r['model'] for r in found], ['d', 'a'])
        self.assertEqual(found[1]['short'], {'hours': 8, 'of': 12})
        self.assertEqual(found[1]['at'], T0 + 24 * H)
        self.assertEqual(found[1]['label'], 'needs_machines')
        # only the models a Mac was asked about
        self.assertEqual([r['model'] for r in nsd.needs(self.h, ['a'])], ['a'])
        self.assertEqual(nsd.needs(self.h, []), [])

    def test_a_burst_of_short_requests_is_not_demand_and_a_stale_reading_says_nothing(self):
        normal = point(100, prompt=200_000, completion=10_000)
        burst = point(400, no_free=40, prompt=200_000, completion=40_000, loaded=4, busy=1)
        shortage = point(100, no_free=5, prompt=200_000, completion=10_000, loaded=4, busy=1)
        series = {
            'spam': [shortage] * 8 + [normal] * 14 + [burst] + [shortage],
            'real': [shortage] * 24,
        }
        self.seed(series, {'spam': 'needs_machines', 'real': 'needs_machines'})
        self.assertEqual([r['model'] for r in nsd.needs(self.h, ['spam', 'real'])], ['real'])
        fetched = self.h.cache(nsd.LATEST)['fetchedAt']
        self.assertEqual(nsd.needs(self.h, ['real'], fetched + nsd.FRESH_SECONDS + 1), [])
        empty = History(':memory:')
        self.addCleanup(empty.close)
        self.assertEqual(nsd.needs(empty, ['real']), [])

    def test_a_mac_s_own_id_reads_the_file_s_and_the_list_is_capped(self):
        series = {f'm{i}': self.short(10) for i in range(8)}
        series['gemma-4-26b'] = self.short(11)
        self.seed(series, {m: 'needs_machines' for m in series})
        mac = ['gemma-4-26b-qat-4bit'] + [f'm{i}' for i in range(8)]
        found = nsd.needs(self.h, mac)
        self.assertEqual(len(found), nsd.NEEDS_SHOWN)
        self.assertEqual(found[0]['model'], 'gemma-4-26b-qat-4bit')

    def test_a_mac_s_id_finds_the_file_s_by_case_prefix_and_build_words_never_by_guessing(self):
        ids = [
            'gemma-4-26b',
            'gemma-4-26b-8bit',
            'gpt-oss-20b',
            'Qwen3.5-9B',
            'EigenLabs/Qwen3.8-27B-4bit-mtp',
        ]
        for mac, feed in (
            ('gpt-oss-20b', 'gpt-oss-20b'),
            ('gpt-oss-20b-mxfp4', 'gpt-oss-20b'),
            ('openai/gpt-oss-20b', 'gpt-oss-20b'),
            ('qwen3.5-9b', 'Qwen3.5-9B'),
            ('Qwen3.5-9B-4bit', 'Qwen3.5-9B'),
            ('gemma-4-26b-qat-4bit', 'gemma-4-26b'),
            ('gemma-4-26b-8bit', 'gemma-4-26b-8bit'),
            ('Qwen/Qwen3.8-27B', 'EigenLabs/Qwen3.8-27B-4bit-mtp'),
            ('gemma-4-26b-4bit', None),  # base and 8-bit both fit: no guess
            ('mystery-7b', None),
        ):
            self.assertEqual(nsd.feed_id(mac, ids), feed, mac)

    def test_facts_and_needs_read_a_mac_s_build_named_id(self):
        self.seed(
            {'gpt-oss-20b': self.short(10), 'Qwen3.5-9B': self.short(9)},
            {'gpt-oss-20b': 'needs_machines', 'Qwen3.5-9B': 'needs_machines'},
        )
        found = nsd.facts(self.h, ['gpt-oss-20b-mxfp4', 'qwen3.5-9b'])
        self.assertEqual(
            {m: f['label'] for m, f in found.items()},
            {'gpt-oss-20b-mxfp4': 'needs_machines', 'qwen3.5-9b': 'needs_machines'},
        )
        self.assertEqual(
            [r['model'] for r in nsd.needs(self.h, ['gpt-oss-20b-mxfp4', 'qwen3.5-9b'])],
            ['gpt-oss-20b-mxfp4', 'qwen3.5-9b'],
        )

    def test_the_readout_has_every_model_under_the_file_s_id_and_a_mac_s(self):
        empty = nsd.readout(self.h)
        self.assertEqual((empty['models'], empty['fetchedAt']), ({}, None))
        self.seed(
            {'gemma-4-26b': [point(100)] * 24, 'b': [point(10)] * 24},
            {'gemma-4-26b': 'crowded', 'b': 'balanced'},
        )
        out = nsd.readout(self.h)
        self.assertEqual(sorted(out['models']), ['b', 'gemma-4-26b', 'gemma-4-26b-qat-4bit'])
        self.assertEqual(out['models']['gemma-4-26b-qat-4bit']['label'], 'crowded')
        self.assertEqual((out['from'], out['to']), (T0, T0 + D))


class ViewTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')

    def tearDown(self):
        self.h.close()

    def fill(self, days, per_hour, model='a', start=T0, prompt=0, completion=0):
        nsd.save(
            self.h,
            reading(
                start,
                H,
                {model: [point(per_hour, prompt=prompt, completion=completion)] * (days * 24)},
            ),
        )

    def test_empty_history_has_no_buckets(self):
        v = nsd.view(self.h, '30d')
        self.assertEqual(
            (v['buckets'], v['models'], v['week'], v['facts'], v['older']),
            ([], [], None, None, None),
        )
        self.assertEqual(v['measure'], 'tokens')

    def test_tokens_are_prompt_and_completion_and_rank_the_models(self):
        self.fill(2, 10, 'a', prompt=100, completion=20)
        self.fill(2, 1000, 'b', prompt=10, completion=1)
        v = nsd.view(self.h, '24h', 'tokens')
        self.assertEqual(v['unit'], 'hour')
        self.assertEqual(v['buckets'][0]['values'], {'a': 120, 'b': 11})
        self.assertEqual(v['models'], ['a', 'b'])
        v = nsd.view(self.h, '24h', 'requests')
        self.assertEqual(v['buckets'][0]['values'], {'a': 10, 'b': 1000})
        self.assertEqual(v['models'], ['b', 'a'])
        self.assertIsNone(v['older'])

    def test_requests_before_this_file_come_from_the_older_one_with_its_breaks(self):
        # the older file has 'a' right and 'big' at 1%; this file begins after 2 days
        nmr.save(self.h, old_reading(T0, {'a': [50] * 72, 'big': [10] * 72}))
        nsd.save(self.h, reading(T0 + 2 * D, H, {'a': [point(52)] * 24, 'big': [point(1000)] * 24}))
        v = nsd.view(self.h, '30d', 'requests')
        self.assertEqual((v['coverageStart'], v['modelsStart']), (T0, T0))
        self.assertEqual(v['older'], {'until': T0 + 2 * D, 'models': ['big'], 'all': True})
        days = [b['values'] for b in v['buckets'] if b['values']]
        self.assertEqual(
            days, [{'a': 1200, 'big': 240}, {'a': 1200, 'big': 240}, {'a': 1248, 'big': 24000}]
        )
        # tokens have no older hours
        t = nsd.view(self.h, '30d', 'tokens')
        self.assertEqual((t['coverageStart'], t['older']), (T0 + 2 * D, None))
        self.assertEqual(t['modelsStart'], T0 + 2 * D)

    def test_without_this_file_requests_are_the_older_file_alone(self):
        nmr.save(self.h, old_reading(T0, {'a': [50] * 24}))
        v = nsd.view(self.h, '24h', 'requests')
        self.assertEqual(v['buckets'][0]['values'], {'a': 50})
        self.assertIsNone(v['older'])
        self.assertEqual(nsd.view(self.h, '24h', 'tokens')['buckets'], [])

    def test_the_week_comes_from_this_file_with_a_token_threshold(self):
        nsd.save(
            self.h,
            reading(
                T0,
                H,
                {
                    'a': [point(10, prompt=10_000)] * 168 + [point(10, prompt=5_000)] * 168,
                    'b': [point(10, prompt=100)] * 336,
                },
            ),
        )
        week = nsd.view(self.h, '7d', 'tokens')['week']
        self.assertAlmostEqual(week['models']['a']['change'], -0.5)
        self.assertIsNone(week['models']['b']['change'])
        self.assertEqual(nsd.view(self.h, '7d', 'requests')['week']['models']['b']['change'], 0)

    def test_facts_ride_along_and_bad_choices_are_refused(self):
        nsd.save(self.h, reading(T0, H, {'a': [point(10)]}, summary={'a': {'status': 'crowded'}}))
        self.assertEqual(nsd.view(self.h, '24h')['facts']['models']['a']['label'], 'crowded')
        with self.assertRaises(ValueError):
            nsd.view(self.h, '90d')
        with self.assertRaises(ValueError):
            nsd.view(self.h, '24h', 'dollars')


class SignalTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')

    def tearDown(self):
        self.h.close()

    def test_a_burst_of_short_requests_and_a_network_dip(self):
        normal = point(100, prompt=200_000, completion=10_000)
        series = {
            'a': [normal] * 48 + [point(400, prompt=200_000, completion=40_000)] + [normal] * 2,
            'b': [point(100, prompt=100_000, completion=50_000)] * 50
            + [point(100, prompt=100_000, completion=5_000)],
            # more requests of the usual size: busy, not a burst
            'c': [point(10, prompt=1000)] * 48 + [point(50, prompt=5000)],
        }
        nsd.save(self.h, reading(T0, H, series))
        hours = nsd.signals(self.h, hours=3)
        self.assertEqual([h['hour'] for h in hours], [T0 + 48 * H, T0 + 49 * H, T0 + 50 * H])
        burst = hours[0]['models']['a']
        self.assertTrue(burst['burst'])
        self.assertEqual(
            (burst['prompt'], burst['usualPrompt'], burst['usualRequests']), (500, 2000, 100)
        )
        self.assertFalse(hours[0]['models']['c']['burst'])
        self.assertFalse(hours[1]['models']['a']['burst'])
        self.assertEqual([h['dip'] for h in hours], [False, False, True])

    def test_too_few_hours_give_no_verdict(self):
        self.assertEqual(nsd.signals(self.h), [])
        nsd.save(self.h, reading(T0, H, {'a': [point(100, prompt=100)] * 5}))
        last = nsd.signals(self.h)[-1]
        self.assertIsNone(last['dip'])
        self.assertIsNone(last['models']['a']['burst'])
        self.assertIsNone(last['models']['a']['usualRequests'])


class TotalsTests(unittest.TestCase):
    """The whole network's totals from the series this Mac saved (history.save_network_series)."""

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

    def test_without_a_saved_series_there_are_no_totals(self):
        nsd.save(self.h, reading(T0, H, {'a': [point(10)] * 24}))
        self.assertIsNone(nsd.view(self.h, '24h', 'requests')['totals'])

    def test_the_totals_alone_give_the_history_and_reach_back_before_both_files(self):
        self.series(T0, D, [1000] * 30)
        for measure, per in (('requests', 1000), ('tokens', 11000)):
            v = nsd.view(self.h, 'all', measure)
            self.assertEqual(v['models'], [])
            self.assertEqual(v['coverageStart'], T0)
            self.assertEqual(v['totals']['start'], T0)
            self.assertEqual([x for x in v['totals']['values'] if x is not None], [per] * 30)
        self.assertEqual(v['totals']['week'], {'last': 7 * 11000, 'before': 7 * 11000})

    def test_a_bar_is_unknown_where_its_hours_are_mostly_not_saved(self):
        self.series(T0, D, [2400] * 3)
        # day 4: only 8 of its 24 hours (the first and the last 4), in 4-hour readings
        self.series(T0 + 3 * D, 4 * H, [400])
        self.series(T0 + 3 * D + 20 * H, 4 * H, [400])
        v = nsd.view(self.h, 'all', 'requests')
        self.assertEqual(v['totals']['values'][:3], [2400, 2400, 2400])
        self.assertIsNone(v['totals']['values'][3])

    def test_readings_of_an_hour_or_finer_are_summed_and_a_coarse_bucket_is_shared(self):
        # 60 one-minute readings are one whole hour; 20 minutes are not enough to count
        self.series(T0 + 5 * H, 60, [10] * 60)
        self.series(T0 + 6 * H, 60, [10] * 20)
        self.series(T0 + 8 * H, 4 * H, [400])
        hours = nsd.network_hours(self.h.db, 'requests', T0, T0 + D)
        self.assertEqual(hours.get(T0 + 5 * H), 600)
        self.assertNotIn(T0 + 6 * H, hours)
        self.assertEqual([hours.get(T0 + (8 + i) * H) for i in range(5)], [100] * 4 + [None])

    def test_totals_run_beside_the_models_and_the_week_needs_both_weeks(self):
        self.series(T0, D, [5000] * 20)
        nsd.save(self.h, reading(T0 + 18 * D, H, {'a': [point(7)] * 48}))
        v = nsd.view(self.h, '30d', 'requests')
        self.assertEqual(v['week'], None)
        self.assertEqual(v['totals']['week'], {'last': 35000, 'before': 35000})
        shown = [b for b in v['buckets'] if b['values']]
        self.assertEqual(len(shown), 2)
        self.assertEqual(len(v['totals']['values']), len(v['buckets']))
        self.assertEqual(v['coverageStart'], T0)

    def test_a_partial_week_gives_no_change(self):
        self.series(T0, D, [5000] * 10)
        self.assertIsNone(nsd.view(self.h, 'all', 'requests')['totals']['week'])


class LoopTests(unittest.TestCase):
    def test_a_pass_reads_both_files_for_each_window_and_a_failure_skips_only_its_file(self):
        h = History(':memory:')
        stop = threading.Event()
        asked = []

        def fetch(path):
            asked.append(path)
            if '/model-demand' in path:
                raise ValueError('Invalid model demand')
            if path.endswith('24h'):
                stop.set()
            return reading(T0, H, {'a': [point(10)]})

        n = network.Network(h, stop)
        n.fetch = fetch
        n.model_requests()
        self.assertEqual(
            asked,
            [
                f'/v1/network/{name}?window={window}'
                for window in ('30d', '7d', '24h')
                for name in ('model-demand', 'models')
            ],
        )
        self.assertEqual(
            h.db.execute('SELECT COUNT(*) FROM network_supply_demand').fetchone()[0], 1
        )
        h.close()


class ScaleTests(unittest.TestCase):
    """scales(): a model's list-price pay per loaded Mac-hour as a rough curve (display only)."""

    NOW = T0 + 30 * H

    def setUp(self):
        self.h = History(':memory:')
        self.h.db.execute(
            'CREATE TABLE IF NOT EXISTS opt_network(at INTEGER,model TEXT,active REAL,queued REAL,'
            'warm REAL,routable REAL,PRIMARY KEY(model,at))'
        )

    def tearDown(self):
        self.h.close()

    def feed(self, model='new-model', hours=24, loaded=10, prompt=1_000_000, completion=100_000):
        nsd.save(
            self.h,
            reading(
                T0,
                H,
                {
                    model: [
                        point(requests=500, prompt=prompt, completion=completion, loaded=loaded)
                        for _ in range(hours)
                    ]
                },
            ),
        )

    def readings(self, model='new-model', hours=24, active=5, warm=10):
        self.h.db.executemany(
            'INSERT OR REPLACE INTO opt_network VALUES(?,?,?,?,?,?)',
            [
                (T0 + h * H + k * 600, model, active, 0, warm, warm)
                for h in range(hours)
                for k in range(6)
            ],
        )

    # $0.10 and $1.00 per million tokens (as /v1/pricing lists them, in millionths of a dollar).
    PRICING = {
        'prices': [{'model': 'new-model', 'input_price': 100_000, 'output_price': 1_000_000}]
    }

    def test_a_model_with_the_file_s_hours_and_this_mac_s_loads_gets_a_rough_curve(self):
        self.feed()
        self.readings()
        got = nsd.scales(self.h, self.PRICING, self.NOW)['new-model']
        # $0.20 an hour over 10 loaded Macs = $0.02 each, at a load of 0.5.
        self.assertAlmostEqual(got['level'], 0.02 / 0.51, places=6)
        self.assertEqual(got['exponent'], 1.0)
        self.assertEqual(
            (got['scale'], got['sameHardware'], got['thin'], got['paysRarely']),
            ('network', False, True, False),
        )
        self.assertEqual((got['macs'], got['days']), (10, 1))
        self.assertEqual(got['pressureSpan'], [0.5, 0.5])

    def test_a_mac_s_build_named_id_reads_the_file_s_hours(self):
        self.feed('gemma-4-26b')
        self.readings('gemma-4-26b-qat-4bit')
        pricing = {
            'prices': [{'model': 'gemma-4-26b', 'input_price': 100_000, 'output_price': 1_000_000}]
        }
        self.assertIn('gemma-4-26b-qat-4bit', nsd.scales(self.h, pricing, self.NOW))

    def test_a_sibling_build_is_never_read_as_the_file_s_other_model(self):
        # The file lists gemma-4-26b with hours and gemma-4-26b-8bit with none.
        nsd.save(
            self.h,
            reading(
                T0,
                H,
                {
                    'gemma-4-26b': [point(500, prompt=10**6, completion=10**5, loaded=10)] * 24,
                    'gemma-4-26b-8bit': [point()] * 24,
                },
            ),
        )
        self.readings('gemma-4-26b-8bit')
        pricing = {
            'prices': [{'model': 'gemma-4-26b', 'input_price': 1, 'output_price': 1}]
        }
        # The build with no price of its own gets nothing; gemma-4-26b is its own model's curve.
        self.assertEqual(list(nsd.scales(self.h, pricing, self.NOW)), ['gemma-4-26b'])

    def test_too_few_hours_or_no_price_give_nothing(self):
        self.feed(hours=11)
        self.readings(hours=11)
        self.assertEqual(nsd.scales(self.h, self.PRICING, self.NOW), {})
        self.feed()
        self.readings()
        self.assertEqual(nsd.scales(self.h, {}, self.NOW), {})
        self.assertEqual(nsd.scales(self.h, self.PRICING, self.NOW)['new-model']['days'], 1)

    def test_a_model_this_mac_never_loaded_is_read_at_the_file_s_busy_share(self):
        # No readings of its own (or too few): the file's busy Macs over its loaded ones.
        nsd.save(
            self.h,
            reading(
                T0,
                H,
                {
                    'new-model': [
                        point(500, prompt=1_000_000, completion=100_000, loaded=10, busy=5)
                    ]
                    * 24
                },
            ),
        )
        got = nsd.scales(self.h, self.PRICING, self.NOW)['new-model']
        # $0.20 an hour over 10 loaded Macs = $0.02 each, at a load (busy share) of 0.5.
        self.assertAlmostEqual(got['level'], 0.02 / 0.51, places=6)
        self.assertEqual(got['pressureSpan'], [0.5, 0.5])
        self.assertEqual(got['range'], [0.5, 2.0])
        # A few readings do not turn it to this Mac's own load.
        self.readings(hours=2, active=0)
        self.assertAlmostEqual(
            nsd.scales(self.h, self.PRICING, self.NOW)['new-model']['level'], 0.02 / 0.51, places=6
        )

    def test_hidden_hours_read_as_no_tokens_in_a_wider_range(self):
        # Demand published in 4 of 24 hours (the rest are under the file's floor): low, wide, there.
        series = [point(500, prompt=1_000_000, completion=100_000, loaded=10, busy=1)] * 4
        series += [point(None, loaded=10, busy=1)] * 20
        nsd.save(self.h, reading(T0, H, {'new-model': series}))
        got = nsd.scales(self.h, self.PRICING, self.NOW)['new-model']
        # $0.80 over 240 loaded Mac-hours, at a load of 0.1.
        self.assertAlmostEqual(got['level'], (0.8 / 240) / 0.11, places=6)
        self.assertEqual(got['range'], [0.25, 4.0])
        self.assertFalse(got['paysRarely'])

    def test_a_model_with_no_published_demand_rarely_earns(self):
        nsd.save(
            self.h, reading(T0, H, {'new-model': [point(None, loaded=3, busy=0)] * 24})
        )
        got = nsd.scales(self.h, self.PRICING, self.NOW)['new-model']
        self.assertTrue(got['paysRarely'])
        self.assertEqual(got['level'], 0)
        self.assertEqual(got['range'], [0.25, 4.0])

    def test_without_the_optimizer_table_or_the_file_it_is_empty(self):
        h = History(':memory:')
        self.assertEqual(nsd.scales(h, self.PRICING, self.NOW), {})
        nsd.save(h, reading(T0, H, {'new-model': [point(500, loaded=10, prompt=1, completion=1)] * 24}))
        self.assertEqual(list(nsd.scales(h, self.PRICING, self.NOW)), ['new-model'])
        self.assertEqual(nsd.scales(h, {}, self.NOW), {})
        h.close()


if __name__ == '__main__':
    unittest.main()
