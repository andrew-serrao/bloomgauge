"""Typical Mac now (typical_mac.py): what the middle Mac of this Mac's class earned lately on a model.

- Built from the public file's hourly rows alone: the median Mac's requests an hour (req_h_median)
  x the file's price of a request that hour, the median of the hours at a similar load over the
  newest 24 hours (else the newest 48), and no figure under MIN_HOURS hours of them.
- An hour needs MIN_MACS Macs of this exact class, the file's 'loaded' count, and not to be a
  small-request wave hour; a model in a wave now, or with too little history to tell, gets none.
- A stale or broken file, or a class without a row of its own, says nothing.
- NetworkView.typical_now carries it to the Overview's zones view (Collector.typical_now).
"""

import json
import pathlib
import tempfile
import unittest
from unittest import mock

import network_view as nv
import typical_mac as tm
import wave_check as wc
from history import History
from test_network_view import Recorder, context

FIXTURE = pathlib.Path(__file__).with_name('wave_check_oct24_fixture.json')
CELL = 'M5 Pro|48'
GEMMA = 'gemma-4-26b-qat-4bit'
OSS = 'gpt-oss-20b'
NINE = 'Qwen3.5-9B'
PIN, POUT = 0.042, 0.22  # Gemma, $ per million tokens
PROMPT = 2400.0
HOURS = 72  # the newest is hour 71: the newest 48 are 24..71, the 24 before them set what is usual


def column(value, n):
    return list(value) if isinstance(value, (list, tuple)) else [value] * n


def ages(base, changes, n=HOURS):
    """`base` every hour, but `changes` {age in hours: value} (age 0 is the newest hour)."""
    out = [base] * n
    for age, value in changes.items():
        out[n - 1 - age] = value
    return out


def pay(median=200.0, completion=100.0):
    """What the middle Mac earned in an hour: its requests x the file's price of a request."""
    return round(median * (PROMPT * PIN + completion * POUT) / 1e6, 5)


def synthetic(
    n=HOURS,
    completion=100.0,
    pressure=0.3,
    req=600.0,
    req_med=200.0,
    macs=10,
    method='loaded',
    cls=0,
):
    """A one-class, one-model file of n hours, the newest last. Each of completion (tokens a
    request), pressure (the model's load), req (requests an hour a Mac, on average), req_med (the
    middle Mac's), macs and method is one value or a list with one per hour."""
    c, p, r, med, m, how = (
        column(v, n) for v in (completion, pressure, req, req_med, macs, method)
    )
    usd = [r[i] * (PROMPT * PIN + c[i] * POUT) / 1e6 for i in range(n)]
    return {
        'schema': 1,
        'generated_at': '2026-10-26T19:00:55Z',
        'time': {'hour_start': '2026-10-23T19:00:00Z', 'hours': n},
        'pricing': {'models': {GEMMA: [PIN, POUT]}},
        'classes': [CELL, 'M5 Pro|all'],
        'models': [GEMMA],
        'hourly': {
            'series': [
                {
                    'c': cls,
                    'm': 0,
                    't0': 0,
                    'macs': m,
                    'req_h': r,
                    'req_h_median': med,
                    'usd_h': usd,
                    'method': how,
                }
            ]
        },
        'network': {
            'prompt_tokens_per_request': [PROMPT] * n,
            'series': [{'m': 0, 't0': 0, 'pressure': p, 'warm': [30.0] * n}],
        },
    }


def made(blob, later=600):
    return wc.parse_time(blob['generated_at']) + later


def read(blob, cell=CELL, later=600):
    return tm.typical_now(blob, cell, made(blob, later))


def bins(blob):
    """Gemma's figure at each of the eight loads (None where there is none)."""
    return read(blob)['models'][GEMMA]


def shown(blob):
    return [i for i, b in enumerate(bins(blob)) if b]


class FigureTests(unittest.TestCase):
    def test_the_figure_is_the_middle_mac_not_the_average_one(self):
        # 600 requests an hour a Mac on average, 200 for the middle one: the old pooled figure
        # leaned to the busy end, this one is priced at the middle Mac's requests.
        blob = synthetic()
        self.assertEqual(shown(blob), [2])  # a load of 0.3 is the 0.25 to 0.5 bin
        self.assertEqual(bins(blob)[2], {'usd': 0.02456, 'hours': 24, 'macs': 10, 'window': 24})
        self.assertEqual(pay(200.0), 0.02456)
        self.assertEqual(round(600 * (PROMPT * PIN + 100 * POUT) / 1e6, 5), 0.07368)

    def test_it_is_the_middle_hour_not_the_average_one(self):
        busy = ages(
            100.0, {a: 5000.0 for a in range(5)}
        )  # five of the newest day's hours, one Mac took it all
        self.assertEqual(bins(synthetic(req_med=busy))[2]['usd'], pay(100.0))

    def test_each_load_has_its_own_figure(self):
        # Quiet and busy hours alternate: the middle Mac is paid twice as much at the higher load.
        pressure = [0.3 if i % 2 else 1.2 for i in range(HOURS)]
        med = [200.0 if i % 2 else 400.0 for i in range(HOURS)]
        got = bins(synthetic(pressure=pressure, req_med=med))
        self.assertEqual([i for i, b in enumerate(got) if b], [2, 5])
        self.assertEqual((got[2]['usd'], got[2]['hours']), (pay(200.0), 12))
        self.assertEqual((got[5]['usd'], got[5]['hours']), (pay(400.0), 12))

    def test_a_load_with_fewer_than_three_hours_has_no_figure(self):
        two = synthetic(pressure=ages(0.3, {2: 1.2, 4: 1.2}))
        self.assertEqual(shown(two), [2])
        three = synthetic(pressure=ages(0.3, {2: 1.2, 4: 1.2, 6: 1.2}))
        self.assertEqual(
            bins(three)[5], {'usd': pay(200.0), 'hours': tm.MIN_HOURS, 'macs': 10, 'window': 24}
        )

    def test_the_second_day_is_read_only_when_the_first_has_too_few_hours(self):
        # Two hours in the newest day and two in the day before: four hours over 48.
        load = {2: 1.2, 4: 1.2, 30: 1.2, 40: 1.2}
        med = {2: 100.0, 4: 200.0, 30: 300.0, 40: 400.0}
        got = bins(synthetic(pressure=ages(0.3, load), req_med=ages(200.0, med)))[5]
        self.assertEqual(got, {'usd': pay(250.0), 'hours': 4, 'macs': 10, 'window': 48})
        # Three in the newest day are enough: the day before is left alone, whatever it paid.
        load = {2: 1.2, 4: 1.2, 6: 1.2, 30: 1.2, 40: 1.2, 41: 1.2}
        med = {2: 100.0, 4: 200.0, 6: 300.0, 30: 900.0, 40: 900.0, 41: 900.0}
        got = bins(synthetic(pressure=ages(0.3, load), req_med=ages(200.0, med)))[5]
        self.assertEqual(got, {'usd': pay(200.0), 'hours': 3, 'macs': 10, 'window': 24})

    def test_hours_older_than_two_days_are_not_read(self):
        old = {a: 1.2 for a in (48, 49, 50, 51)}
        self.assertEqual(shown(synthetic(pressure=ages(0.3, old))), [2])
        edge = {a: 1.2 for a in (45, 46, 47)}  # the oldest hours still read
        self.assertEqual(bins(synthetic(pressure=ages(0.3, edge)))[5]['window'], 48)

    def test_hours_nobody_was_asked_anything_count_as_zero(self):
        idle = range(24)
        got = bins(
            synthetic(
                req=ages(600.0, {a: 0.0 for a in idle}), req_med=ages(200.0, {a: 0.0 for a in idle})
            )
        )
        self.assertEqual(got[2], {'usd': 0.0, 'hours': 24, 'macs': 10, 'window': 24})

    def test_the_answer_carries_nothing_but_the_figures(self):
        got = read(synthetic())
        self.assertEqual(set(got), {'at', 'edges', 'models'})
        self.assertEqual(set(bins(synthetic())[2]), {'usd', 'hours', 'macs', 'window'})
        self.assertEqual(got['edges'], list(tm.EDGES))
        self.assertEqual(
            got['at'], wc.parse_time('2026-10-26T19:00:00Z')
        )  # the end of the newest hour
        json.dumps(got, allow_nan=False)


class WaveTests(unittest.TestCase):
    def test_small_request_wave_hours_are_left_out(self):
        # Four hours the class was handed tiny requests (20 completion tokens against a usual 100),
        # which the file priced as ordinary and a few Macs took: each reads far too high.
        wave = [6, 7, 8, 9]
        blob = synthetic(
            completion=ages(100.0, {a: 20.0 for a in wave}),
            pressure=ages(0.3, {a: 1.2 for a in wave + [10, 12, 14]}),
            req_med=ages(200.0, {a: 5000.0 for a in wave}),
        )
        self.assertEqual(bins(blob)[5], {'usd': pay(200.0), 'hours': 3, 'macs': 10, 'window': 24})

    def test_an_hour_is_a_wave_hour_under_sixty_percent_of_usual(self):
        load = ages(0.3, {a: 1.2 for a in (6, 7, 8)})
        self.assertEqual(
            bins(synthetic(completion=ages(100.0, {a: 61.0 for a in (6, 7, 8)}), pressure=load))[5][
                'hours'
            ],
            3,
        )
        self.assertEqual(
            shown(synthetic(completion=ages(100.0, {a: 59.0 for a in (6, 7, 8)}), pressure=load)),
            [2],
        )

    def test_a_model_in_a_wave_now_has_no_figure_at_all(self):
        blob = synthetic(completion=ages(100.0, {0: 20.0, 1: 20.0, 2: 20.0}))
        self.assertTrue(wc.on(wc.waves(blob, CELL, made(blob)), GEMMA))
        got = read(blob)
        self.assertEqual(got['models'], {})  # every hour that would speak for now is a wave hour
        self.assertEqual(set(got), {'at', 'edges', 'models'})
        # One small hour is not a wave: the model keeps its figure, less that hour.
        one = synthetic(completion=ages(100.0, {0: 20.0}))
        self.assertFalse(wc.on(wc.waves(one, CELL, made(one)), GEMMA))
        self.assertEqual(bins(one)[2]['hours'], 23)

    def test_a_wave_that_is_over_leaves_the_hours_after_it(self):
        blob = synthetic(completion=ages(100.0, {a: 20.0 for a in range(30, 40)}))
        self.assertEqual(bins(blob)[2]['hours'], 24)

    def test_a_model_with_less_than_a_day_before_the_newest_day_has_no_figure(self):
        # A wave cannot be told from an ordinary hour without a usual level to compare with.
        self.assertEqual(read(synthetic(n=47))['models'], {})
        self.assertEqual(read(synthetic(n=48))['models'].get(GEMMA, [None] * 8)[2]['hours'], 24)


class HourTests(unittest.TestCase):
    def test_an_hour_needs_five_macs_of_the_class(self):
        self.assertEqual(read(synthetic(macs=4))['models'], {})
        got = bins(synthetic(macs=ages(4, {2: 5, 3: 7, 4: 9})))[2]
        self.assertEqual((got['hours'], got['macs']), (3, 5))  # the fewest Macs in any hour read
        self.assertEqual(bins(synthetic(macs=ages(10, {5: None})))[2]['hours'], 23)

    def test_only_the_files_loaded_count_is_used(self):
        self.assertEqual(read(synthetic(method='legacy'))['models'], {})
        undated = synthetic()
        del undated['hourly']['series'][0]['method']
        self.assertEqual(read(undated)['models'], {})
        part = synthetic(method=ages('legacy', {2: 'loaded', 3: 'loaded', 4: 'loaded'}))
        self.assertEqual(bins(part)[2]['hours'], 3)

    def test_a_class_the_file_did_not_price_is_left_out(self):
        blob = synthetic()
        blob['hourly']['series'][0]['priced'] = False
        self.assertIsNone(read(blob))

    def test_a_model_without_a_price_or_a_load_has_no_figure(self):
        blob = synthetic()
        blob['pricing'] = {'models': {}}
        self.assertEqual(read(blob)['models'], {})
        blob = synthetic()
        blob['network']['series'] = []
        self.assertEqual(read(blob)['models'], {})


class InputTests(unittest.TestCase):
    def test_a_stale_or_missing_file_says_nothing(self):
        blob = synthetic()
        self.assertIsNotNone(read(blob, later=wc.STALE_SECONDS))
        self.assertIsNone(read(blob, later=wc.STALE_SECONDS + 1))
        self.assertIsNone(tm.typical_now(None, CELL, made(blob)))
        self.assertIsNone(tm.typical_now([], CELL, made(blob)))
        self.assertIsNone(tm.typical_now(blob, CELL, None))
        self.assertIsNone(tm.typical_now({**blob, 'generated_at': 'yesterday'}, CELL, made(blob)))
        self.assertIsNone(tm.typical_now({**blob, 'network': {'series': []}}, CELL, made(blob)))

    def test_a_class_with_no_row_of_its_own_says_nothing_not_its_chips(self):
        blob = synthetic(cls=1)  # only 'M5 Pro|all' has rows
        self.assertIsNotNone(
            wc.waves(blob, 'M5 Pro|64', made(blob))
        )  # wave_check stands in the chip row
        self.assertIsNone(read(blob, cell='M5 Pro|64'))
        self.assertIsNone(read(blob))  # this class has none
        self.assertIsNone(read(synthetic(), cell='M9 Ultra|512'))
        self.assertIsNone(read(synthetic(), cell=None))
        self.assertIsNone(read(synthetic(), cell=48))

    def test_odd_columns_are_skipped_never_raised(self):
        def hourly(**over):
            b = synthetic()
            b['hourly']['series'][0].update(over)
            return b

        nan, text = float('nan'), 'x'
        for name, blob in {
            'nan medians': hourly(req_h_median=[nan] * HOURS),
            'text medians': hourly(req_h_median=[text] * HOURS),
            'short medians': hourly(req_h_median=[200.0] * 5),
            'short usd': hourly(usd_h=[0.1] * 5),
            'no usd': hourly(usd_h=None),
            'short macs': hourly(macs=[10] * 5),
            'short method': hourly(method=['loaded'] * 5),
            'overrun': hourly(t0=500),
            'negative start': hourly(t0=-1),
            'bad model': hourly(m=7),
            'bad class': hourly(c='x'),
            'series of junk': {**synthetic(), 'hourly': {'series': [None, 'x', 7, []]}},
            'no hourly': {**synthetic(), 'hourly': None},
            'no classes': {**synthetic(), 'classes': 'x'},
            'no models': {**synthetic(), 'models': None},
            'hours as text': {
                **synthetic(),
                'time': {'hour_start': '2026-10-23T19:00:00Z', 'hours': '72'},
            },
            'no start': {**synthetic(), 'time': {'hours': HOURS}},
            'prompts as text': {
                **synthetic(),
                'network': {'prompt_tokens_per_request': 'x', 'series': []},
            },
            'short prompts': {
                **synthetic(),
                'network': {'prompt_tokens_per_request': [PROMPT] * 5, 'series': []},
            },
            'bad prices': {**synthetic(), 'pricing': {'models': {GEMMA: ['x', None]}}},
            'prices as text': {**synthetic(), 'pricing': 'x'},
        }.items():
            with self.subTest(name):
                got = read(blob)
                self.assertTrue(got is None or got['models'] == {}, got)
        b = synthetic()
        b['network']['series'] = [
            None,
            'x',
            {'m': 0, 't0': 0, 'pressure': ['a'] * HOURS},
            {'m': 9, 't0': 0, 'pressure': [0.3] * HOURS},
        ]
        self.assertEqual(read(b)['models'], {})
        b = synthetic(
            pressure=ages(0.3, {2: nan, 3: -1.0, 4: 'x'})
        )  # a bad load costs its hour only
        self.assertEqual(bins(b)[2]['hours'], 21)

    def test_load_bins_are_the_files_and_the_apps(self):
        self.assertEqual(tm.EDGES, tuple(nv.ZONE_EDGES))
        self.assertEqual(tm.BINS, 8)
        for load, want in {
            0: 0,
            0.0999: 0,
            0.1: 1,
            0.249: 1,
            0.25: 2,
            0.86: 4,
            1: 5,
            1.99: 6,
            2: 7,
            40: 7,
        }.items():
            self.assertEqual(tm.bin_of(load), want, load)
        for bad in (None, -0.01, float('nan'), float('inf'), True, '0.3', [0.3]):
            self.assertIsNone(tm.bin_of(bad), bad)


class FileTests(unittest.TestCase):
    """The trimmed public file of Oct 24 (Gemma in a wave on M5 Pro 48 GB), with a load and the
    file's 'loaded' count added to each row (the trim dropped both)."""

    @staticmethod
    def blob():
        b = json.loads(FIXTURE.read_text())
        for s in b['hourly']['series']:
            s['method'] = ['loaded'] * len(s['macs'])
        n = b['time']['hours']
        b['network']['series'] = [
            {'m': m, 't0': 0, 'pressure': [0.3] * n} for m in range(len(b['models']))
        ]
        return b

    def test_a_model_in_a_wave_gets_no_figure_and_the_others_do(self):
        b = self.blob()
        got = tm.typical_now(b, 'M4 Pro|48', made(b))
        self.assertNotIn(GEMMA, got['models'])  # in a wave on this class (test_wave_check)
        self.assertEqual(set(got['models']), {NINE, OSS})
        for model in (NINE, OSS):
            at = got['models'][model][2]  # the 0.25 to 0.5 bin: where the rows put every hour
            self.assertGreaterEqual(at['hours'], tm.MIN_HOURS)
            self.assertGreaterEqual(at['macs'], tm.MIN_MACS)
            self.assertGreater(at['usd'], 0)
            self.assertEqual([i for i, x in enumerate(got['models'][model]) if x], [2])

    def test_a_class_whose_macs_are_few_has_no_figure_and_a_chip_is_no_stand_in(self):
        b = self.blob()
        self.assertEqual(
            tm.typical_now(b, 'M5 Pro|48', made(b))['models'], {}
        )  # 3 or 4 Macs an hour
        self.assertIsNone(tm.typical_now(b, 'M5 Pro|64', made(b)))


class ViewTests(unittest.TestCase):
    """NetworkView.typical_now: the current file, never a stale one, never an error."""

    def view(self, blob):
        return nv.NetworkView(
            History(':memory:'),
            pathlib.Path(tempfile.mkdtemp()),
            context=context,
            transport=Recorder((200, json.dumps(blob).encode())),
        )

    def test_the_view_reads_its_current_file_and_not_a_stale_one(self):
        blob = synthetic()
        now = made(blob)
        view = self.view(blob)
        self.assertIsNone(view.typical_now(CELL, now))  # no file yet
        self.assertTrue(view.refresh(now))
        got = view.typical_now(CELL, now)
        self.assertEqual(got, tm.typical_now(blob, CELL, now))
        self.assertEqual(got['models'][GEMMA][2]['usd'], pay(200.0))
        self.assertIsNone(view.typical_now(CELL, now + wc.STALE_SECONDS + 1))
        for bad in (None, '', 'M5 Pro', 'M5 Pro|48 ', 48, 'x' * 200):
            self.assertIsNone(view.typical_now(bad, now), bad)
        self.assertIsNone(view.typical_now('M5 Max|48', now))  # a class the file has no row for

    def test_an_error_reading_the_file_gives_nothing(self):
        blob = synthetic()
        view = self.view(blob)
        self.assertTrue(view.refresh(made(blob)))
        with mock.patch.object(nv.typical_mac, 'typical_now', side_effect=RuntimeError('boom')):
            self.assertIsNone(view.typical_now(CELL, made(blob)))


if __name__ == '__main__':
    unittest.main()


def band(blob, cell=CELL, later=600):
    return tm.typical_band(blob, cell, made(blob, later))


class BandTests(unittest.TestCase):
    """typical_band: the typical Mac's range on each model, at any load, for Pays now where this
    Mac has too few hours (Andrew, Oct 28)."""

    def test_the_range_holds_the_middle_eight_hours_in_ten_and_the_middle_one(self):
        # The newest 24 hours: the middle Mac's requests run 100, 110 .. 330.
        meds = ages(200.0, {a: 100.0 + 10 * a for a in range(24)})
        got = band(synthetic(req_med=meds))[GEMMA]
        hours = sorted(pay(100.0 + 10 * a) for a in range(24))
        # Order statistics at (n + 1) x 10% and 90%: the 2nd and 23rd of 24.
        self.assertAlmostEqual(got['low'], hours[1], places=5)
        self.assertAlmostEqual(got['high'], hours[22], places=5)
        self.assertAlmostEqual(got['mid'], (hours[11] + hours[12]) / 2, places=5)
        self.assertEqual((got['hours'], got['window'], got['group']), (24, 24, CELL))

    def test_it_reads_every_load_not_one_bin(self):
        loads = ages(0.3, {a: (0.05, 0.3, 0.8, 1.6)[a % 4] for a in range(24)})
        self.assertEqual(band(synthetic(pressure=loads))[GEMMA]['hours'], 24)

    def test_under_ten_hours_there_is_no_range(self):
        # Only 9 of the newest 48 hours have five Macs.
        macs = [3] * HOURS
        for a in range(9):
            macs[HOURS - 1 - a] = 10
        self.assertNotIn(GEMMA, band(synthetic(macs=macs)))
        macs[HOURS - 1 - 30] = 10  # a tenth, in the second day: read over 48 hours
        got = band(synthetic(macs=macs))[GEMMA]
        self.assertEqual((got['hours'], got['window']), (10, 48))

    def test_a_model_in_a_wave_now_has_no_range(self):
        small = ages(100.0, {a: 20.0 for a in range(6)})
        self.assertNotIn(GEMMA, band(synthetic(completion=small)))

    def test_a_type_without_a_row_reads_its_chip(self):
        got = band(synthetic(cls=1))[GEMMA]
        self.assertEqual(got['group'], 'M5 Pro|all')

    def test_the_exact_type_comes_before_its_chip(self):
        blob = synthetic()
        chip = json.loads(json.dumps(blob['hourly']['series'][0]))
        chip.update(c=1, req_h_median=[400.0] * HOURS)
        blob['hourly']['series'].append(chip)
        got = band(blob)[GEMMA]
        self.assertEqual(got['group'], CELL)
        self.assertAlmostEqual(got['mid'], pay(200.0), places=5)

    def test_a_stale_missing_or_odd_file_says_nothing(self):
        blob = synthetic()
        self.assertIsNone(band(blob, later=wc.STALE_SECONDS + 1))
        self.assertIsNone(tm.typical_band(None, CELL, made(blob)))
        self.assertIsNone(band(blob, cell=None))
        self.assertIsNone(band(blob, cell='M9 Ultra|512'))
        self.assertIsNone(tm.typical_band({**blob, 'network': {'series': []}}, CELL, made(blob)))

    def test_the_answer_carries_nothing_but_the_figures(self):
        got = band(synthetic())
        self.assertEqual(
            set(got[GEMMA]), {'low', 'mid', 'high', 'hours', 'macs', 'window', 'group'}
        )
        json.dumps(got, allow_nan=False)
