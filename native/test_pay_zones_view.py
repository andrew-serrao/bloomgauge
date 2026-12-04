"""GET /api/optimizer?view=zones (collector.zones_view, pay_curves): what the Model demand card
reads for its pay zones. The card computes $/h from these curves itself (lib/pay-zones.ts), so the
curves must give exactly what pay_calibration.rate() gives the Manager's lanes."""

import contextlib, json, math, threading, time, unittest
from unittest import mock

import demand_curves
import pay_calibration
import test_remote
import sqlite3

from collector import Collector, class_typicals, gemma_reference, mac_reference, pay_curves, pulse_ruler, zones_view
from datetime import datetime, timedelta
import live_earnings

HOME, QWEN, PAIR = 'gemma-4-26b-qat-4bit', 'qwen3.5-35b-a3b', '@combo:["a","b"]'


def calibration():
    curve = lambda level, exponent, xmin, xmax: {
        'level': level,
        'exponent': exponent,
        'hours': 12.345,
        'periods': 30,
        'xmin': xmin,
        'xmax': xmax,
    }
    return {
        'status': 'ok',
        'home': HOME,
        'rho': 0.6,
        'models': {QWEN: {'factor': 0.5, 'ratio': 0.5, 'hours': 9.0, 'periods': 20, 'home': False}},
        'curves': {
            HOME: curve(0.17, 0.65, math.log(0.02 + 0.01), math.log(1.6 + 0.01)),
            QWEN: curve(0.22, 0.57, math.log(0.05 + 0.01), math.log(3.0 + 0.01)),
            PAIR: curve(0.3, 0.5, 0.0, 0.0),
            'broken': curve(float('nan'), 0.5, 0.0, 0.0),
        },
    }


class PayCurvesTests(unittest.TestCase):
    def test_curves_carry_the_factor_and_match_rate(self):
        cal = calibration()
        out = pay_curves(cal)
        self.assertEqual(sorted(out['models']), [HOME, QWEN])  # no pair, no broken curve
        self.assertEqual(out['saturation'], demand_curves.SATURATION)
        self.assertEqual(out['floor'], demand_curves.PRESSURE_FLOOR)
        self.assertEqual(out['models'][HOME]['factor'], 1.0)  # the home is never scaled
        self.assertEqual(out['models'][QWEN]['factor'], 0.5)
        for model, row in out['models'].items():
            for p in (0.0, 0.1, 0.45, 1.0, 1.9, 2.5, 4.0):
                card = row['level'] * (min(p, out['saturation']) + out['floor']) ** row['exponent']
                self.assertAlmostEqual(card, pay_calibration.rate(cal, model, p), places=5)

    def test_fitted_pressure_range(self):
        out = pay_curves(calibration())['models']
        self.assertAlmostEqual(out[HOME]['minPressure'], 0.02, places=4)
        self.assertAlmostEqual(out[HOME]['maxPressure'], 1.6, places=4)
        self.assertAlmostEqual(out[QWEN]['maxPressure'], 3.0, places=4)
        self.assertEqual((out[QWEN]['hours'], out[QWEN]['periods']), (12.35, 30))
        older = calibration()
        del older['curves'][HOME]['xmax']  # a calibration from before the range was kept
        self.assertIsNone(pay_curves(older)['models'][HOME]['maxPressure'])

    def test_no_usable_calibration_gives_no_curves(self):
        for cal in (None, 'x', {'status': 'error'}, {**calibration(), 'status': 'no home'}):
            self.assertEqual(pay_curves(cal)['models'], {})

    def test_calibration_keeps_the_fitted_range(self):
        fitted = {HOME: {'level': 0.1, 'exponent': 0.6, 'hours': 1, 'periods': 2, 'xmin': -3, 'xmax': 0.4, 'range': (1, 2)}}
        cal = pay_calibration.calibration(None, None, 100.0, HOME, fits={50: fitted}, scored={})
        self.assertEqual(cal['curves'][HOME], {'level': 0.1, 'exponent': 0.6, 'hours': 1, 'periods': 2, 'xmin': -3, 'xmax': 0.4})


class ZonesViewTests(unittest.TestCase):
    def full(self, manager):
        return {
            'at': 10,
            'mode': 'demand',
            'currentModel': HOME,
            'models': [{'id': HOME, 'name': 'Gemma 4 26B', 'evidence': {'minutes': [0] * 5000}}],
            'events': [{'at': 1}] * 300,
            'demandAuto': {'history': [0] * 9000, **({'manager': manager} if manager else {})},
        }

    def test_manager_cell_and_curves_without_the_heavy_parts(self):
        manager = {
            'strategy': 'manager',
            'action': 'hold',
            'home': {'model': HOME, 'usdPerHour': 0.097},
            'arming': {'model': QWEN, 'checks': 1, 'needed': 2},
            'evidence': {'cell': 'M5 Pro|48', 'rows': [{'model': QWEN, 'usdPerHour': 0.05}]},
        }
        view = zones_view(self.full(manager), calibration(), 'M4 Max|64')
        self.assertEqual(view['manager'], manager)
        self.assertEqual(view['cell'], 'M5 Pro|48')  # the class the Manager's evidence used
        self.assertEqual((view['at'], view['mode'], view['currentModel']), (10, 'demand', HOME))
        self.assertEqual(sorted(view['payCurves']['models']), [HOME, QWEN])
        self.assertEqual(view['names'], {HOME: 'Gemma 4 26B'})
        self.assertNotIn('models', view)
        self.assertLess(len(json.dumps(view)), 2000)

    def test_recent_carries_the_lowering_ratio_and_the_ring_ratio(self):
        cal = calibration()
        cal['recent'] = {'ratio': 1.0, 'ring': 1.3, 'raw': 1.3, 'hours': 2.5, 'periods': 5}
        self.assertEqual(pay_curves(cal)['recent'], {'ratio': 1.0, 'ring': 1.3, 'hours': 2.5})
        cal['recent'] = {'ratio': 0.2, 'ring': 0.2, 'raw': 0.2, 'hours': 2.5, 'periods': 5}
        self.assertEqual(pay_curves(cal)['recent'], {'ratio': 0.2, 'ring': 0.2, 'hours': 2.5})
        del cal['recent']
        self.assertIsNone(pay_curves(cal)['recent'])

    def test_fallback_model_is_the_managers_last_resort_only(self):
        full = self.full(None)
        self.assertEqual(zones_view(full, None)['fallbackModel'], 'gpt-oss-20b')
        # An older decision's fallback block no longer counts (beta 58).
        full['demandAuto']['fallback'] = {'model': 'other', 'enabled': True}
        self.assertEqual(zones_view(full, None)['fallbackModel'], 'gpt-oss-20b')

    def test_legacy_strategy_still_has_a_class(self):
        view = zones_view(self.full(None), None, 'M4 Max|64')
        self.assertIsNone(view['manager'])
        self.assertEqual(view['cell'], 'M4 Max|64')
        self.assertEqual(view['payCurves']['models'], {})


NOW = 1_790_870_400.0  # on the hour


def hour(start, rate, minutes=60):
    """Paid ready minutes of one clock hour at `rate` $/h (the first `minutes` of it)."""
    return [{'at': start + 60 * i, 'usd': rate / 60, 'seconds': 60} for i in range(minutes)]


class GemmaReferenceTests(unittest.TestCase):
    def test_median_of_qualifying_hours_once_there_are_24(self):
        minutes = []
        for i in range(30):  # 30 full hours at 0.01 .. 0.30 $/h
            minutes += hour(NOW - 3600 * (i + 1), 0.01 * (i + 1))
        ref = gemma_reference(minutes, NOW)
        self.assertEqual(ref['hours'], 30)
        self.assertAlmostEqual(ref['usdPerHour'], 0.155)
        self.assertAlmostEqual(ref['p25'], 0.0825)
        self.assertAlmostEqual(ref['p75'], 0.2275)

    def test_short_hours_old_hours_and_too_few_hours_do_not_count(self):
        minutes = []
        for i in range(23):
            minutes += hour(NOW - 3600 * (i + 1), 0.08)
        minutes += hour(NOW - 3600 * 30, 5.0, minutes=29)  # under 30 ready minutes
        minutes += hour(NOW - 3600 * 80, 5.0)  # older than 72 h
        ref = gemma_reference(minutes, NOW)
        self.assertEqual(ref['hours'], 23)
        self.assertIsNone(ref['usdPerHour'])
        minutes += hour(NOW - 3600 * 40, 0.5, minutes=30)  # 30 minutes is enough
        ref = gemma_reference(minutes, NOW)
        self.assertEqual(ref['hours'], 24)
        self.assertAlmostEqual(ref['usdPerHour'], 0.08)
        self.assertEqual(gemma_reference(None, NOW)['hours'], 0)

    def test_hourly_rate_uses_ready_seconds_not_the_clock(self):
        # 40 ready minutes earning $0.04 in all: $0.06 per ready hour.
        minutes = [{'at': NOW - 3600 + 60 * i, 'usd': 0.001, 'seconds': 60} for i in range(40)]
        minutes = minutes * 1  # one hour
        many = []
        for k in range(24):
            many += [{**m, 'at': m['at'] - 3600 * k} for m in minutes]
        self.assertAlmostEqual(gemma_reference(many, NOW)['usdPerHour'], 0.06)

    def test_collector_reads_it_at_most_every_ten_minutes(self):
        c = Collector.__new__(Collector)
        c._reference, c._reference_lock = None, threading.Lock()
        c.optimizer = mock.Mock()
        reads = []

        def warm(view, account, device, models, start, end, now, deadline):
            reads.append((models, end - start))
            return {models[0]: {'minutes': hour(now - 3600, 0.1)}}

        with mock.patch('demand_baselines.read_view', lambda store: contextlib.nullcontext(store)), mock.patch(
            'model_insights.warm_evidence', warm
        ):
            first = c.gemma_reference('acct', 'mac', NOW)
            c.gemma_reference('acct', 'mac', NOW + 599)
            self.assertEqual(len(reads), 1)
            self.assertEqual(reads[0], (['gemma-4-26b-qat-4bit'], 72 * 3600))
            c.gemma_reference('acct', 'mac', NOW + 600)
            c.gemma_reference('acct', 'other-mac', NOW + 601)
            self.assertEqual(len(reads), 3)
        self.assertEqual(first['hours'], 1)
        self.assertIsNone(c.gemma_reference('', 'mac', NOW))

    def test_a_failed_read_is_retried_after_two_minutes(self):
        c = Collector.__new__(Collector)
        c._reference, c._reference_lock = None, threading.Lock()
        c.optimizer = mock.Mock()
        calls = []

        def broken(*args):
            calls.append(1)
            raise RuntimeError('locked')

        with mock.patch('demand_baselines.read_view', lambda store: contextlib.nullcontext(store)), mock.patch(
            'model_insights.warm_evidence', broken
        ), self.assertLogs('bloom.collector', 'ERROR'):
            self.assertIsNone(c.gemma_reference('acct', 'mac', NOW))
            self.assertIsNone(c.gemma_reference('acct', 'mac', NOW + 60))
            self.assertEqual(len(calls), 1)
            c.gemma_reference('acct', 'mac', NOW + 121)
            self.assertEqual(len(calls), 2)

    def test_zones_view_carries_the_reference(self):
        ref = {'model': 'gemma-4-26b-qat-4bit', 'hours': 60, 'usdPerHour': 0.0845, 'p25': 0.033, 'p75': 0.116}
        self.assertEqual(zones_view({'at': 1}, None, None, ref)['reference'], ref)
        self.assertIsNone(zones_view({'at': 1}, None)['reference'])
        mac = {'hours': 168, 'p50': 0.065, 'p75': 0.112, 'p90': 0.147, 'models': 7}
        self.assertEqual(zones_view({'at': 1}, None, None, ref, mac)['macReference'], mac)
        self.assertIsNone(zones_view({'at': 1}, None)['macReference'])

    def test_zones_view_carries_tiny_jobs(self):
        tiny = {'jobs': 226, 'tiny': 189, 'share': 0.836, 'seconds': 3600, 'on': True}
        self.assertEqual(zones_view({'at': 1}, None, None, None, None, tiny)['tiny'], tiny)
        self.assertIsNone(zones_view({'at': 1}, None)['tiny'])


def evidence(**hours_by_model):
    """warm_evidence's shape: {model: {'minutes': [...]}} from lists of hour() minutes."""
    return {model: {'minutes': minutes} for model, minutes in hours_by_model.items()}


class ReferencesAfterAPayChangeTests(unittest.TestCase):
    """Hours from before the hosted file's pay epoch are put on the pay since, per model, so the
    yardsticks do not keep reading the old pay for a week."""

    def setUp(self):
        self.addCleanup(demand_curves.set_pay_epoch_source, None)
        self.at = NOW - 3600 * 30
        # 40 full hours ending now: the older ones at 0.30 $/h, the last 30 at 0.10 $/h.
        self.old = [m for i in range(30, 40) for m in hour(NOW - 3600 * (i + 1), 0.30)]
        self.new = [m for i in range(30) for m in hour(NOW - 3600 * (i + 1), 0.10)]

    def source(self, models, default=None):
        demand_curves.set_pay_epoch_source(lambda: {'at': self.at, 'models': models, 'default': default})

    def test_without_an_epoch_the_old_hours_count(self):
        ref = gemma_reference(self.old + self.new, NOW)
        self.assertEqual(ref['hours'], 40)
        self.assertAlmostEqual(ref['p75'], 0.15)  # the old pay lifts the upper hours

    def test_the_gemma_reference_scales_hours_before_the_epoch(self):
        self.source({HOME: 1 / 3})
        ref = gemma_reference(self.old + self.new, NOW)
        self.assertEqual(ref['hours'], 40)
        self.assertAlmostEqual(ref['p75'], 0.1)
        self.assertAlmostEqual(ref['p25'], 0.1)

    def test_a_model_the_file_has_no_ratio_for_loses_its_old_hours(self):
        self.source({QWEN: 0.5})
        ref = gemma_reference(self.old + self.new, NOW)
        self.assertEqual(ref['hours'], 30)

    def test_the_mac_reference_scales_each_model_by_its_own_ratio(self):
        self.source({HOME: 1 / 3, QWEN: 1 / 6})
        home = [m for i in range(30, 35) for m in hour(NOW - 3600 * (i + 1), 0.30)]
        qwen = [m for i in range(35, 40) for m in hour(NOW - 3600 * (i + 1), 0.60)]
        ref = mac_reference(evidence(**{HOME: home + self.new, QWEN: qwen}), NOW)
        self.assertEqual((ref['hours'], ref['models']), (40, 2))
        self.assertAlmostEqual(ref['p90'], 0.1)
        self.assertAlmostEqual(ref['avg'], 0.1)
        self.assertAlmostEqual(ref['p99Hour'], 0.1)

    def test_an_epoch_in_the_future_changes_nothing(self):
        self.at = NOW + 3600
        self.source({HOME: 0.0}, default=0.0)
        plain = mac_reference(evidence(**{HOME: self.old + self.new}), NOW)
        demand_curves.set_pay_epoch_source(None)
        self.assertEqual(mac_reference(evidence(**{HOME: self.old + self.new}), NOW), plain)


class PayEpochSourceTests(unittest.TestCase):
    """The collector asks the hosted file about this Mac's cell ('M5 Pro|48'), not its memory band
    ('M5 Pro|33-64', hardware_class), which the file has no class for."""

    def test_the_source_uses_the_cell_not_the_memory_band(self):
        import threading
        from types import SimpleNamespace

        import network_view as nv
        from network_evidence import hardware_cell

        blob = {
            'classes': ['M5 Pro|48', 'M5 Pro|all'],
            'models': [HOME],
            'epoch': {'at': '2026-10-25T20:00:00Z', 'ratio': {'0': {'0': 0.4}}},
        }
        view = nv.NetworkView.__new__(nv.NetworkView)
        view.lock, view.blob = threading.Lock(), blob
        c = Collector.__new__(Collector)
        c.network_view = view
        c.network_evidence = SimpleNamespace(
            own_cell=lambda: hardware_cell({'chip': 'Apple M5 Pro', 'memoryTotalGB': 48.0})
        )
        c.usage = SimpleNamespace(metadata=lambda: {'chipFamily': 'M5 Pro', 'memoryBand': '33-64'})
        self.assertEqual(c.hardware_class(), 'M5 Pro|33-64')
        self.assertIsNone(nv.pay_rebase(blob, c.hardware_class()))
        found = c.pay_rebase()
        self.assertEqual(found['models'], {HOME: 0.4})
        c.network_evidence = SimpleNamespace(own_cell=lambda: None)
        self.assertIsNone(c.pay_rebase())


class MacReferenceTests(unittest.TestCase):
    """The Model demand card's yardstick since beta 56 (Andrew, Oct 7): this Mac's own warm hours
    over the last 7 days, whatever model it served; the card reads p50 / p75 / p90."""

    def test_percentiles_of_warm_hours_across_every_model(self):
        a, b = [], []
        for i in range(30):  # 30 full hours at 0.01 .. 0.30 $/h, alternating models
            (a if i % 2 else b).extend(hour(NOW - 3600 * (i + 1), 0.01 * (i + 1)))
        ref = mac_reference(evidence(**{HOME: a, QWEN: b}), NOW)
        self.assertEqual((ref['hours'], ref['models']), (30, 2))
        self.assertAlmostEqual(ref['p50'], 0.155)
        self.assertAlmostEqual(ref['p75'], 0.2275)
        self.assertAlmostEqual(ref['p90'], 0.271)

    def test_zero_pay_warm_hours_count_short_and_old_hours_do_not(self):
        minutes = []
        for i in range(20):
            minutes += hour(NOW - 3600 * (i + 1), 0.0)  # warm, paid nothing
        for i in range(20, 23):
            minutes += hour(NOW - 3600 * (i + 1), 0.2)
        minutes += hour(NOW - 3600 * 30, 5.0, minutes=29)  # under 30 ready minutes
        minutes += hour(NOW - 3600 * (7 * 24 + 1), 5.0)  # older than 7 days
        ref = mac_reference(evidence(**{HOME: minutes}), NOW)
        self.assertEqual(ref['hours'], 23)
        self.assertEqual([ref['p50'], ref['p75'], ref['p90']], [None, None, None])
        minutes += hour(NOW - 3600 * (6 * 24), 0.2, minutes=30)  # 6 days ago, 30 minutes: counts
        ref = mac_reference(evidence(**{HOME: minutes}), NOW)
        self.assertEqual(ref['hours'], 24)
        self.assertEqual(ref['p50'], 0.0)  # most warm hours paid nothing
        self.assertAlmostEqual(ref['p90'], 0.2)
        # Beta 57 added the Pulse's ruler fields (avg, p99Hour, p99Minute, hourNormals), empty here.
        empty = {
            'hours': 0,
            'models': 0,
            'p50': None,
            'p75': None,
            'p90': None,
            'p99Hour': None,
            'avg': None,
            'p99Minute': None,
            'hourNormals': {},
        }
        self.assertEqual(mac_reference(None, NOW), empty)

    def test_a_minute_two_models_were_ready_in_counts_once_with_both_pays(self):
        # A switch: both models ready in the same minutes; the hour is 60 ready minutes, not 120.
        a = hour(NOW - 3600, 0.06)
        b = hour(NOW - 3600, 0.03)
        many_a, many_b = [], []
        for k in range(24):
            many_a += [{**m, 'at': m['at'] - 3600 * k} for m in a]
            many_b += [{**m, 'at': m['at'] - 3600 * k} for m in b]
        ref = mac_reference(evidence(**{HOME: many_a, QWEN: many_b}), NOW)
        self.assertEqual(ref['hours'], 24)
        self.assertAlmostEqual(ref['p50'], 0.09)

    def test_collector_reads_every_model_ready_over_14_days_at_most_every_ten_minutes(self):
        # Beta 57: 14 days, not 7. The ruler's p50 … p99 still read the last 7 (mac_reference);
        # the Pulse's "× normal for 5 PM" line needs two weeks of each clock hour (hourNormals).
        db = sqlite3.connect(':memory:')
        db.execute(
            'CREATE TABLE opt_ready_minutes(account TEXT,device TEXT,at INTEGER,model TEXT,'
            'seconds REAL,jobs REAL,tokens REAL,busy REAL,PRIMARY KEY(account,device,at,model))'
        )
        rows = [
            ('acct', 'mac', NOW - 3600, HOME),
            ('acct', 'mac', NOW - 6 * 86400, QWEN),
            ('acct', 'mac', NOW - 60, PAIR),  # a pair: warm_evidence leaves pairs out
            ('acct', 'mac', NOW - 8 * 86400, 'last-week'),  # 8 days: read for hourNormals
            ('acct', 'mac', NOW - 15 * 86400, 'old-model'),  # older than 14 days
            ('acct', 'other-mac', NOW - 60, 'elsewhere'),  # another Mac's
        ]
        db.executemany('INSERT INTO opt_ready_minutes VALUES (?,?,?,?,60,0,0,0)', rows)
        c = Collector.__new__(Collector)
        c._mac_reference, c._mac_reference_lock = None, threading.Lock()
        c.optimizer = mock.Mock()
        c.optimizer.store.h.db = db
        reads = []

        def warm(view, account, device, models, start, end, now, deadline):
            reads.append((sorted(models), end - start))
            return {m: {'minutes': hour(now - 3600, 0.1)} for m in models}

        with mock.patch('demand_baselines.read_view', lambda store: contextlib.nullcontext(store)), mock.patch(
            'model_insights.warm_evidence', warm
        ):
            first = c.mac_reference('acct', 'mac', NOW)
            c.mac_reference('acct', 'mac', NOW + 599)
            self.assertEqual(reads, [(sorted([HOME, QWEN, 'last-week']), 14 * 86400)])
            c.mac_reference('acct', 'mac', NOW + 600)
            self.assertEqual(len(reads), 2)
        # The fake evidence gives every model it read minutes in the last hour: all three count
        # ('models' counts models with minutes in the last 7 days).
        self.assertEqual((first['hours'], first['models'], first['p75']), (1, 3, None))
        self.assertIsNone(c.mac_reference('', 'mac', NOW))

    def test_a_failed_read_is_retried_after_two_minutes(self):
        c = Collector.__new__(Collector)
        c._mac_reference, c._mac_reference_lock = None, threading.Lock()
        c.optimizer = mock.Mock()
        calls = []

        def broken(store):
            calls.append(1)
            raise RuntimeError('locked')

        with mock.patch('demand_baselines.read_view', broken), self.assertLogs(
            'bloom.collector', 'ERROR'
        ):
            self.assertIsNone(c.mac_reference('acct', 'mac', NOW))
            self.assertIsNone(c.mac_reference('acct', 'mac', NOW + 60))
            self.assertEqual(len(calls), 1)
            c.mac_reference('acct', 'mac', NOW + 121)
            self.assertEqual(len(calls), 2)


class PulseRulerTests(unittest.TestCase):
    """Beta 57 (Andrew, Oct 7 ~17:45): the Pulse's ¢/h meter and hour graph read ONE money ruler
    for the whole Mac, the same warm hours as Model demand's pay zones (mac_reference), plus
    avg, p99Hour, p99Minute and each clock hour's normal (hourNormals)."""

    def test_avg_p99_hour_and_p99_minute(self):
        minutes = []
        for i in range(100):  # 100 full hours at 0.01 .. 1.00 $/h
            minutes += hour(NOW - 3600 * (i + 1), 0.01 * (i + 1))
        # One request's lump in one minute: $0.05 in a minute of an otherwise 0.01 $/h hour,
        # 3.00 $/h for that minute alone.
        minutes[0]['usd'] = 0.05
        ref = mac_reference(evidence(**{HOME: minutes}), NOW)
        self.assertEqual(ref['hours'], 100)
        self.assertAlmostEqual(ref['p50'], 0.505)
        self.assertAlmostEqual(ref['p99Hour'], 0.9901, places=4)
        total_usd = sum(m['usd'] for m in minutes)
        self.assertAlmostEqual(ref['avg'], round(total_usd * 3600 / (100 * 3600), 6))
        paces = sorted(m['usd'] * 3600 / 60 for m in minutes)
        i = (len(paces) - 1) * 0.99
        lo = int(i)
        expected = paces[lo] + (paces[lo + 1] - paces[lo]) * (i - lo)
        self.assertAlmostEqual(ref['p99Minute'], round(expected, 6))
        # Not enough hours: no ruler numbers either, like p50 / p75 / p90.
        few = mac_reference(evidence(**{HOME: minutes[: 23 * 60]}), NOW)
        self.assertEqual([few['avg'], few['p99Hour'], few['p99Minute']], [None, None, None])

    def test_ruler_reads_the_last_7_days_of_a_14_day_read(self):
        minutes = []
        for i in range(30):
            minutes += hour(NOW - 3600 * (i + 1), 0.1)
        for i in range(30):  # ten days ago: hourNormals only, never the ruler
            minutes += hour(NOW - 10 * 86400 - 3600 * i, 9.0)
        ref = mac_reference(evidence(**{HOME: minutes}), NOW)
        self.assertEqual(ref['hours'], 30)
        self.assertAlmostEqual(ref['p99Hour'], 0.1)
        self.assertAlmostEqual(ref['avg'], 0.1)
        self.assertAlmostEqual(ref['p99Minute'], 0.1)

    def test_hour_normals_every_day_alike_three_dates_and_two_hours(self):
        # The same local clock hours (16:00-18:59) on 13 earlier days: 5 PM's normal is their
        # date-weighted rate, every day of the week alike.
        today = datetime.fromtimestamp(NOW).astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        minutes = []
        for d in range(1, 14):
            day = today - timedelta(days=d)
            for h, rate in ((16, 0.04), (17, 0.06), (18, 0.08)):
                minutes += hour(day.replace(hour=h).timestamp(), rate)
        # Today's own 5 PM never counts toward its normal.
        minutes += hour(today.replace(hour=17).timestamp() - 86400 * 0, 5.0)
        normals = mac_reference(evidence(**{HOME: minutes}), today.timestamp() + 86399)['hourNormals']
        self.assertAlmostEqual(normals[17]['ratePerHour'], 0.06)
        self.assertEqual(normals[17]['days'], 13)
        self.assertAlmostEqual(normals[17]['hours'], 39.0)
        # 3 PM sees 16:00-16:59 only (1 h a date) and 7 PM 18:00-18:59: each date holds 30+ minutes.
        self.assertAlmostEqual(normals[15]['ratePerHour'], 0.04)
        self.assertAlmostEqual(normals[19]['ratePerHour'], 0.08)
        self.assertNotIn(12, normals)  # nothing near noon

    def test_hour_normals_need_three_dates_and_two_hours_of_them(self):
        today = datetime.fromtimestamp(NOW).astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        two = []
        for d in (1, 2):
            two += hour((today - timedelta(days=d)).replace(hour=9).timestamp(), 0.1)
        self.assertEqual(live_earnings.hour_normals(two), {})
        # Three dates of 30 minutes each: 1.5 h in all, under the 2 h the rule needs.
        short = []
        for d in (1, 2, 3):
            short += hour((today - timedelta(days=d)).replace(hour=9).timestamp(), 0.1, minutes=30)
        self.assertEqual(live_earnings.hour_normals(short), {})
        short += hour((today - timedelta(days=4)).replace(hour=9).timestamp(), 0.1, minutes=30)
        self.assertAlmostEqual(live_earnings.hour_normals(short)[9]['ratePerHour'], 0.1)

    def test_historical_baseline_uses_the_same_rule(self):
        # The refactor kept the Pulse's model baseline as it was: one busy date can't set it.
        self.assertEqual(live_earnings.dated_rate({1: {'seconds': 3600, 'usd': 1.0}}), None)
        rate, seconds, days = live_earnings.dated_rate(
            {
                1: {'seconds': 7200, 'usd': 0.2},  # weighed as one hour
                2: {'seconds': 1800, 'usd': 0.05},
                3: {'seconds': 1800, 'usd': 0.05},
            }
        )
        self.assertEqual((seconds, days), (10800, 3))
        self.assertAlmostEqual(rate, (0.1 * 3600 + 0.1 * 1800 + 0.1 * 1800) / 7200)
        self.assertTrue(live_earnings.near_clock_hour(23, 0))
        self.assertTrue(live_earnings.near_clock_hour(0, 23))
        self.assertFalse(live_earnings.near_clock_hour(21, 23))

    def test_pulse_ruler_picks_this_clock_hour_and_carries_the_fallbacks(self):
        local = datetime.fromtimestamp(NOW).astimezone()
        mac = {
            'hours': 168,
            'models': 6,
            'p50': 0.0665,
            'p75': 0.1146,
            'p90': 0.1516,
            'p99Hour': 0.1992,
            'avg': 0.0776,
            'p99Minute': 0.2522,
            'hourNormals': {local.hour: {'ratePerHour': 0.0573, 'hours': 36.4, 'days': 13}},
        }
        gemma = {'model': HOME, 'hours': 60, 'usdPerHour': 0.0845, 'p25': 0.03, 'p75': 0.11}
        out = pulse_ruler(mac, gemma, 'M5 Pro|48', NOW)
        self.assertEqual(
            out,
            {
                'hours': 168,
                'models': 6,
                'p50': 0.0665,
                'p75': 0.1146,
                'p90': 0.1516,
                'p99Hour': 0.1992,
                'avg': 0.0776,
                'p99Minute': 0.2522,
                'normal': {'hour': local.hour, 'ratePerHour': 0.0573, 'hours': 36.4, 'days': 13},
                'gemma': {'hours': 60, 'usdPerHour': 0.0845, 'p25': 0.03, 'p75': 0.11},
                'cell': 'M5 Pro|48',
                'classTypicals': None,
                'levels': None,
            },
        )
        json.dumps(out)  # the snapshot carries it
        # The network's class typicals ride along (nightly check Oct 9), as classZones has them.
        typicals = class_typicals(
            {
                'generatedAt': NOW,
                'classes': {
                    'M5 Pro|48': {'models': {}, 'typical': 0.0947, 'typicalWindows': 400},
                    'M5 Pro|64': {'models': {}, 'typical': None, 'typicalWindows': 0},
                },
            }
        )
        self.assertEqual(typicals, {'M5 Pro|48': {'typical': 0.0947, 'typicalWindows': 400}})
        self.assertEqual(pulse_ruler(mac, gemma, 'M5 Pro|48', NOW, typicals)['classTypicals'], typicals)
        self.assertIsNone(class_typicals(None))
        # Another hour of the day has no normal yet: no line, the ruler unchanged.
        later = pulse_ruler(mac, gemma, 'M5 Pro|48', NOW + 3 * 3600)
        self.assertIsNone(later['normal'])
        self.assertEqual({k: later[k] for k in ('p50', 'p99Minute')}, {'p50': 0.0665, 'p99Minute': 0.2522})
        # Nothing read yet: zeros and None; the meter then learns (lib/pulse-ruler.ts).
        empty = pulse_ruler(None, None, None, NOW)
        self.assertEqual((empty['hours'], empty['p75'], empty['normal'], empty['gemma'], empty['cell']), (0, None, None, None, None))

    def test_the_sample_loop_never_waits_on_the_read(self):
        c = Collector.__new__(Collector)
        c._mac_reference, c._mac_reference_lock = None, threading.Lock()
        c._reference, c._reference_lock = None, threading.Lock()
        c._ruler_refreshing, c._ruler_cell, c._ruler_typicals = False, None, None
        c.demand_identity = lambda: ('acct', 'mac')
        c.hardware_class = lambda: 'M5 Pro|48'
        zones = {'classes': {'M5 Pro|48': {'models': {}, 'typical': 0.09, 'typicalWindows': 300}}}
        c.class_zones = lambda cell, now: zones if cell == 'M5 Pro|48' else None
        started = threading.Event()
        release = threading.Event()
        reads = []

        def slow_mac(account, device, now):
            reads.append(now)
            started.set()
            release.wait(5)
            c._mac_reference = ((account, device), now, {'hours': 168, 'p50': 0.06, 'hourNormals': {}}, 600)
            return c._mac_reference[2]

        def gemma(account, device, now):
            c._reference = ((account, device), now, {'hours': 30, 'usdPerHour': 0.08}, 600)
            return c._reference[2]

        c.mac_reference, c.gemma_reference = slow_mac, gemma
        t = time.time()
        first = c.pulse_ruler(t)
        self.assertTrue(started.wait(5))
        # Answered at once from nothing; the read runs on its own thread, one at a time.
        self.assertEqual((first['hours'], first['p50'], first['cell']), (0, None, None))
        c.pulse_ruler(t + 1)
        self.assertEqual(len(reads), 1)
        release.set()
        for _ in range(100):
            if not c._ruler_refreshing:
                break
            time.sleep(0.01)
        after = c.pulse_ruler(t + 2)
        self.assertEqual((after['hours'], after['p50'], after['cell']), (168, 0.06, 'M5 Pro|48'))
        self.assertEqual(after['gemma']['usdPerHour'], 0.08)
        self.assertEqual(after['classTypicals'], {'M5 Pro|48': {'typical': 0.09, 'typicalWindows': 300}})
        self.assertEqual(len(reads), 1)  # fresh: no second read
        c.demand_identity = lambda: ('', '')
        self.assertIsNone(c.pulse_ruler(t + 3))


class ZonesViewPhoneTests(test_remote.RemoteHTTPBase):
    """Andrew's iPhone (Oct 1 18:10) showed generic zones, no home or fallback role and short-id
    names: the card had dropped its zones view after a failed read. The phone listener must give
    the card exactly what the Mac's listener gives: the Manager (home, evidence), the class, pay
    curves, the gemma reference, the fallback model and catalog names, and no identity."""

    def setUp(self):
        super().setUp()
        self.c = self.local.RequestHandlerClass.collector
        self.c.account = 'acct'
        self.c.optimizer.live = {'account': 'acct', 'device': 'mac-1'}

    def tearDown(self):
        super().tearDown()
        self.c.close()
        self.c.history.close()

    def test_phone_gets_the_same_zones_as_the_mac(self):
        manager = {
            'strategy': 'manager',
            'action': 'hold',
            'home': {'model': HOME, 'usdPerHour': 0.08},
            'evidence': {'cell': 'M5 Pro|48', 'rows': [{'model': QWEN, 'usdPerHour': 0.05}]},
        }
        reference = {'model': HOME, 'hours': 60, 'usdPerHour': 0.079, 'p25': 0.019, 'p75': 0.107}
        mac = {'hours': 168, 'p50': 0.065, 'p75': 0.112, 'p90': 0.147, 'models': 7}
        decision = {'manager': manager, 'fallback': {'model': 'gpt-oss-20b', 'enabled': True}}
        now = int(time.time())
        path = f'/api/optimizer?view=zones&from={now - 3600}&to={now}'
        views = {}
        asked = []
        zones = {'generatedAt': now - 600, 'classes': {'M5 Pro|48': {'typical': None, 'typicalWindows': 0, 'models': {}}}}

        def class_zones(cell, at):
            asked.append(cell)
            return zones

        # What the middle Mac of the class earned lately on the model, by load (typical_mac).
        gemma_bin = {'usd': 0.0155, 'hours': 4, 'macs': 9, 'window': 24}
        typical = {
            'at': now - 600,
            'edges': [0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2],
            'models': {HOME: [None, None, gemma_bin, None, None, None, None, None]},
        }
        asked_typical = []

        def typical_now(cell, at):
            asked_typical.append(cell)
            return typical

        with mock.patch.object(self.c.network_view, 'class_zones', class_zones), mock.patch.object(
            self.c.network_view, 'typical_now', typical_now
        ), mock.patch.object(
            type(self.c.optimizer), 'demand_decision', lambda *a: decision
        ), mock.patch.object(
            type(self.c.optimizer), 'candidates', lambda *a: [{'id': HOME, 'name': 'Gemma 4 26B'}]
        ), mock.patch.object(Collector, 'pay_calibration', lambda *a: calibration()), mock.patch.object(
            Collector, 'gemma_reference', lambda *a: reference
        ), mock.patch.object(Collector, 'mac_reference', lambda *a: mac), mock.patch.object(
            Collector, 'hardware_class', lambda self: 'M5 Pro|48'
        ):
            for name, server, headers in (('mac', self.local, {}), ('phone', self.phone, self.headers)):
                with self.read(server, path, headers) as response:
                    views[name] = json.load(response)
        phone = views['phone']
        for key in (
            'manager',
            'cell',
            'payCurves',
            'reference',
            'macReference',
            'fallbackModel',
            'names',
            'currentModel',
            'classZones',
            'typicalNow',
        ):
            self.assertIn(key, phone)
            self.assertEqual(phone[key], views['mac'][key], key)
        self.assertEqual(phone['manager']['home']['model'], HOME)
        self.assertEqual(phone['cell'], 'M5 Pro|48')
        self.assertEqual(sorted(phone['payCurves']['models']), [HOME, QWEN])
        self.assertEqual(phone['reference'], reference)
        self.assertEqual(phone['macReference'], mac)
        self.assertEqual(phone['fallbackModel'], 'gpt-oss-20b')
        self.assertEqual(phone['names'], {HOME: 'Gemma 4 26B'})
        # The network view's class rows for the class the card uses (public aggregates).
        self.assertEqual(phone['classZones'], zones)
        self.assertEqual(asked, ['M5 Pro|48', 'M5 Pro|48'])
        # What the middle Mac of this class earned lately by load (display only): the same on both
        # listeners, asked for this Mac's class, and nothing about any one Mac in it.
        self.assertEqual(phone['typicalNow'], typical)
        self.assertEqual(asked_typical, ['M5 Pro|48', 'M5 Pro|48'])
        # This Mac's starting curves (display only, b52): the same on both listeners, and only
        # its own class's. M5 Pro|48 has no class in the bundled file: none, never the
        # all-hardware curves.
        self.assertEqual(phone['startingCurves'], views['mac']['startingCurves'])
        self.assertEqual(phone['startingCurves'], {})
        self.assertNotIn('pooledCurves', phone)  # replaced by typicalNow (Oct 26)
        with mock.patch.object(Collector, 'hardware_class', lambda self: 'M5 Pro|33-64'):
            own = self.c.starting_curves()
        self.assertTrue(own)
        for curve in own.values():
            self.assertTrue(curve['sameHardware'])
            self.assertEqual(
                set(curve),
                {
                    'level',
                    'exponent',
                    'range',
                    'sameHardware',
                    'thin',
                    'paysRarely',
                    'macs',
                    'days',
                    'pressureSpan',
                },
            )
        # A view that fails leaves the row without its figure, not the card without its zones.
        with mock.patch.object(
            self.c.network_view, 'typical_now', side_effect=RuntimeError('boom')
        ):
            self.assertIsNone(self.c.typical_now('M5 Pro|48', now))
        body = json.dumps(phone)
        for secret in ('acct', 'mac-1', self.remote.secret, test_remote.OWNER):
            self.assertNotIn(secret, body)
        self.assertLess(len(body), 4000)
        self.denied(self.phone, path, {**self.headers, 'Tailscale-User-Login': 'other@example.com'})

    def test_class_zones_that_fail_are_left_out_not_the_card(self):
        def broken(*a):
            raise RuntimeError('bad file')

        now = int(time.time())
        with mock.patch.object(self.c.network_view, 'class_zones', broken), self.assertLogs('bloom.collector', 'ERROR'):
            with self.read(self.phone, f'/api/optimizer?view=zones&from={now - 3600}&to={now}', self.headers) as r:
                view = json.load(r)
        self.assertIsNone(view['classZones'])
        self.assertIn('manager', view)
        # Without a hosted file (a new install, or before the site adds the field): none.
        self.assertIsNone(self.c.class_zones('M5 Pro|48', now))


if __name__ == '__main__':
    unittest.main()
