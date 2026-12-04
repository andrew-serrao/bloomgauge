"""Shadow pressure-curve estimator and its journal (optimizer redesign Phase 2)."""

import json
import unittest
from datetime import datetime
from history import History
from optimizer_store import OptimizerStore
import demand_curves as curves
from demand_curve_journal import CurveJournal

NOW = int(datetime(2026, 9, 25, 12, 0).timestamp()) // 1800 * 1800


def minute(at, usd=0.0, seconds=60):
    return {
        'at': at,
        'usd': usd,
        'seconds': seconds,
        'paidJobs': 1 if usd else 0,
        'requests': 1,
        'tokens': 60,
        'busy': 30,
    }


def signal(load, warm, pressure=None, age=30, status='normal'):
    return {
        'observedAt': NOW - age,
        'status': status,
        'coverage': 1,
        'load': load,
        'warmProviders': warm,
        'pressure': load / warm if pressure is None else pressure,
        'active': load,
    }


def history(pressures, rate, start, days=6):
    """Half-hour runs at each pressure on several days, paying rate(pressure) $/h."""
    minutes, network = [], {}
    for day in range(days):
        for i, pressure in enumerate(pressures):
            base = int(start + day * 86400 + i * 7200) // 1800 * 1800
            for k in range(30):
                at = base + k * 60
                minutes.append(minute(at, rate(pressure) / 60))
                network[at] = {'pressure': pressure}
    return {'minutes': minutes}, network


class SteadyTests(unittest.TestCase):
    def test_ramp_before_first_paid_minute_is_excluded(self):
        rows = [minute(i * 60) for i in range(5)] + [minute(i * 60, 0.01) for i in range(5, 10)]
        self.assertEqual([m['at'] for m in curves.steady(rows)], [i * 60 for i in range(5, 10)])

    def test_ramp_is_capped_at_fifteen_minutes(self):
        rows = [minute(i * 60) for i in range(20)]
        self.assertEqual([m['at'] for m in curves.steady(rows)], [i * 60 for i in range(15, 20)])

    def test_gap_over_five_minutes_starts_a_new_ramp(self):
        rows = [minute(0, 0.01), minute(60), minute(240), minute(700), minute(760, 0.01)]
        self.assertEqual([m['at'] for m in curves.steady(rows)], [0, 60, 240, 760])


class PeriodTests(unittest.TestCase):
    def test_half_hour_needs_ten_joined_minutes_and_settlement(self):
        rows = [minute(NOW - 3600 + i * 60, 0.002) for i in range(40)]
        network = {m['at']: {'pressure': 0.5} for m in rows[:9] + rows[30:39]}
        self.assertEqual(curves.periods(rows, network, NOW), [])
        network.update({m['at']: {'pressure': 1.0} for m in rows[9:12]})
        found = curves.periods(rows, network, NOW)
        self.assertEqual(len(found), 1)
        self.assertAlmostEqual(found[0]['usdPerHour'], 0.12)
        self.assertAlmostEqual(found[0]['pressure'], (9 * 0.5 + 3 * 1.0) / 12)
        # A minute inside the two-minute settlement lag never joins.
        network.update({m['at']: {'pressure': 0.5} for m in rows[39:]})
        self.assertEqual(len(curves.periods(rows, network, NOW)), 2)
        self.assertEqual(len(curves.periods(rows, network, rows[-1]['at'] + 60 + 119)), 1)


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.rate = lambda p: 0.1 * p**0.8
        a, na = history([0.2, 0.5, 1.0, 1.5], self.rate, NOW - 7 * 86400)
        b, nb = history([0.3, 0.6], lambda p: 0.03 * p, NOW - 7 * 86400 + 1800)
        self.evidence, self.network = {'a': a, 'b': b}, {'a': na, 'b': nb}

    def test_prediction_follows_pressure(self):
        low = curves.build(self.evidence, self.network, {'a': signal(4, 10)}, 'a', NOW)['a']
        high = curves.build(self.evidence, self.network, {'a': signal(12, 10)}, 'a', NOW)['a']
        self.assertEqual(low['basis'], 'measured')
        self.assertAlmostEqual(low['usdPerHour'], self.rate(0.4), delta=0.01)
        self.assertGreater(high['usdPerHour'], 2 * low['usdPerHour'])
        self.assertLessEqual(low['lower'], low['usdPerHour'])
        self.assertGreaterEqual(low['upper'], low['usdPerHour'])

    def test_model_not_serving_counts_this_mac_as_a_warm_provider(self):
        rows = curves.build(
            self.evidence, self.network, {'a': signal(9, 9), 'b': signal(9, 9)}, 'b', NOW
        )
        self.assertAlmostEqual(rows['a']['pressure'], 0.9)
        self.assertFalse(rows['a']['serving'])
        self.assertAlmostEqual(rows['b']['pressure'], 1.0)
        self.assertTrue(rows['b']['serving'])

    def test_never_run_model_gets_a_wide_prior(self):
        rows = curves.build(
            self.evidence, self.network, {'a': signal(5, 10), 'new': signal(5, 9)}, 'a', NOW
        )
        new = rows['new']
        self.assertEqual(new['basis'], 'prior')
        self.assertIsNotNone(new['usdPerHour'])
        self.assertGreater(
            new['upper'] / max(new['lower'], 1e-9), rows['a']['upper'] / rows['a']['lower']
        )

    def test_stale_or_missing_readings_give_no_prediction(self):
        for s in (
            signal(5, 10, age=200),
            signal(5, 10, status='stale'),
            {**signal(5, 10), 'coverage': 0.5},
            {},
        ):
            row = curves.build(self.evidence, self.network, {'a': s}, 'a', NOW)['a']
            self.assertIsNone(row['usdPerHour'])
            self.assertIsNone(row['pressure'])

    def test_extreme_pressure_saturates_and_is_flagged(self):
        spike = curves.build(self.evidence, self.network, {'a': signal(80, 10)}, 'a', NOW)['a']
        cap = curves.build(self.evidence, self.network, {'a': signal(20, 10)}, 'a', NOW)['a']
        self.assertTrue(spike['extrapolated'])
        self.assertAlmostEqual(spike['usdPerHour'], cap['usdPerHour'])
        self.assertGreater(spike['upper'], cap['upper'])

    def test_recent_pay_above_the_curve_carries_forward(self):
        base = curves.build(self.evidence, self.network, {'a': signal(5, 10)}, 'a', NOW)['a']
        start = int(NOW - 2000) // 60 * 60
        for k in range(25):
            self.evidence['a']['minutes'].append(minute(start + k * 60, 3 * self.rate(0.5) / 60))
            self.network['a'][start + k * 60] = {'pressure': 0.5}
        boosted = curves.build(self.evidence, self.network, {'a': signal(5, 10)}, 'a', NOW)['a']
        self.assertGreater(boosted['recentAdjustment'], 0)
        self.assertGreater(boosted['usdPerHour'], 1.5 * base['usdPerHour'])

    def test_pairs_are_not_estimated_and_empty_history_gives_nothing(self):
        combo = '@combo:["a","b"]'
        rows = curves.build(
            {**self.evidence, combo: self.evidence['a']},
            self.network,
            {'a': signal(5, 10)},
            combo,
            NOW,
        )
        self.assertNotIn(combo, rows)
        self.assertTrue(rows['a']['serving'])
        self.assertEqual(curves.build({}, {}, {'a': signal(5, 10)}, 'a', NOW), {})


class BandTests(unittest.TestCase):
    """The summary's `bins`: steady pay by demand band, on the public file's bands."""

    def test_pay_is_averaged_by_warm_hours_in_each_band_and_thin_bands_are_left_out(self):
        busy, net = history([0.5, 1.0, 1.5], lambda p: 0.05 * p, NOW - 6 * 86400, days=6)
        out = curves.summary({'a': busy}, {'a': net}, NOW)['a']['bins']
        self.assertEqual(len(out), 8)
        # 0.5 -> [0.5, 0.75), 1.0 -> [1, 1.5), 1.5 -> [1.5, 2): six half hours each, $/h = 0.05 * pressure.
        self.assertEqual([i for i, b in enumerate(out) if b], [3, 5, 6])
        for i, pressure in ((3, 0.5), (5, 1.0), (6, 1.5)):
            hours, usd = out[i]
            self.assertAlmostEqual(hours, 3.0, delta=0.2)
            self.assertAlmostEqual(usd, 0.05 * pressure, places=4)

    def test_bands_are_exact_edges_weighted_and_ignore_bad_points(self):
        points = [
            {'pressure': 0.1, 'hours': 1.0, 'usdPerHour': 0.2},  # the edge belongs to the band above
            {'pressure': 0.099, 'hours': 1.0, 'usdPerHour': 0.1},
            {'pressure': 0.2, 'hours': 0.5, 'usdPerHour': 0.3},
            {'pressure': 0.2, 'hours': 1.5, 'usdPerHour': 0.1},
            {'pressure': 5.0, 'hours': 0.5, 'usdPerHour': 1.0},  # past the last edge: the last band
            {'pressure': 0.3, 'hours': 0.4, 'usdPerHour': 0.5},  # under half an hour in its band
            {'pressure': float('nan'), 'hours': 1.0, 'usdPerHour': 1.0},
            {'pressure': 0.3, 'hours': 1.0, 'usdPerHour': -1.0},
            {'pressure': 0.3, 'hours': 0.0, 'usdPerHour': 1.0},
            {'hours': 1.0, 'usdPerHour': 1.0},
        ]
        self.assertEqual(
            curves.bands(points),
            [[1.0, 0.1], [3.0, 0.16667], None, None, None, None, None, [0.5, 1.0]],
        )
        self.assertEqual(curves.bands([]), [None] * 8)


class SummaryTests(unittest.TestCase):
    def test_a_model_that_paid_nothing_is_in_the_summary_with_a_small_level(self):
        """C3 (checked): a model that ran long enough and paid nothing is sent, its level pulled
        to a small value by the pooled curve, not left out. Only a model under the floors, or a
        Mac where nothing paid at all (no pooled curve), has no summary."""
        paid, paid_network = history([0.2, 0.5, 1.0, 1.5], lambda p: 0.1 * p**0.8, NOW - 7 * 86400)
        dead, dead_network = history([0.3, 0.6], lambda p: 0.0, NOW - 7 * 86400 + 1800)
        evidence = {'a': paid, 'z': dead}
        network = {'a': paid_network, 'z': dead_network}
        weekly = curves.summary(evidence, network, NOW)
        self.assertEqual(sorted(weekly), ['a', 'z'])
        self.assertGreater(weekly['z']['level'], 0)
        self.assertLess(weekly['z']['level'], weekly['a']['level'] / 3)
        self.assertEqual(weekly['z']['range'], [0.0, 0.0])
        self.assertEqual(curves.summary({'z': dead}, {'z': dead_network}, NOW), {})
        self.assertEqual(sorted(curves.summary(evidence, network, NOW, min_hours=4)), ['a'])


class PayEpochTests(unittest.TestCase):
    """A change in how Darkbloom pays (the hosted file's epoch): pay from before it is put on the
    pay since, so a curve fitted on 30 days does not keep reading the old pay."""

    def setUp(self):
        self.addCleanup(curves.set_pay_epoch_source, None)
        old = lambda p: 0.3 * (min(p, 2) + 0.01) ** 0.8
        new = lambda p: 0.1 * (min(p, 2) + 0.01) ** 0.8
        self.new = new
        start = NOW - 6 * 86400
        self.at = start + 4 * 86400
        before, n1 = history([0.2, 0.5, 1.0, 1.5], old, start, days=4)
        after, n2 = history([0.2, 0.5, 1.0, 1.5], new, self.at, days=2)
        self.evidence = {'a': {'minutes': before['minutes'] + after['minutes']}}
        self.network = {'a': {**n1, **n2}}
        self.signals = {'a': signal(5, 10)}

    def now(self):
        return curves.build(self.evidence, self.network, self.signals, 'a', NOW)['a']

    def source(self, models, default=None):
        curves.set_pay_epoch_source(lambda: {'at': self.at, 'models': models, 'default': default})

    def test_without_an_epoch_the_old_pay_still_counts(self):
        self.assertGreater(self.now()['usdPerHour'], 1.8 * self.new(0.5))
        self.source({'a': 1 / 3})
        curves.set_pay_epoch_source(None)
        self.assertGreater(self.now()['usdPerHour'], 1.8 * self.new(0.5))

    def test_a_ratio_puts_the_earlier_pay_on_the_new_pay(self):
        self.source({'a': 1 / 3})
        self.assertAlmostEqual(self.now()['usdPerHour'], self.new(0.5), delta=0.005)

    def test_a_model_with_no_ratio_keeps_only_the_pay_since(self):
        self.source({})
        self.assertAlmostEqual(self.now()['usdPerHour'], self.new(0.5), delta=0.005)

    def test_the_default_ratio_covers_a_model_the_file_has_no_figure_for(self):
        self.source({}, default=1 / 3)
        self.assertAlmostEqual(self.now()['usdPerHour'], self.new(0.5), delta=0.005)

    def test_pay_already_falling_before_the_epoch_is_not_scaled_again(self):
        e = {'at': 1000, 'models': {'a': 0.5}, 'default': None, 'scaleBefore': 800}
        rows = [minute(700, 0.4), minute(850, 0.4), minute(1000, 0.4)]
        self.assertEqual([m['usd'] for m in curves.rebase_minutes(rows, e, 'a', 2000)], [0.2, 0.4, 0.4])
        points = [{'at': a, 'usdPerHour': 1.0, 'pressure': 0.5, 'hours': 0.5} for a in (700, 850, 1000)]
        scaled, post = curves.rebase_points(points, e, 'a')
        self.assertEqual([p['usdPerHour'] for p in scaled], [0.5, 1.0, 1.0])
        self.assertEqual([p['at'] for p in post], [1000])
        self.assertIsNone(curves.epoch_signature(2000))  # no source
        curves.set_pay_epoch_source(lambda: e)
        one = curves.epoch_signature(2000)
        curves.set_pay_epoch_source(lambda: {**e, 'scaleBefore': 900})
        self.assertNotEqual(curves.epoch_signature(2000), one)

    def test_rebase_usd_scales_only_the_part_before_the_cut(self):
        e = {'at': 1000, 'models': {'a': 0.5}, 'default': None, 'scaleBefore': 800}

        def ledger(x, y):
            return (y - x) / 100  # $1 per 100 s

        self.assertAlmostEqual(curves.rebase_usd(e, 'a', ledger, 600, 1000), 2 * 0.5 + 2.0)
        self.assertAlmostEqual(curves.rebase_usd(e, 'a', ledger, 900, 1100), 2.0)
        self.assertAlmostEqual(curves.rebase_usd(e, 'a', ledger, 600, 700), 0.5)
        self.assertAlmostEqual(curves.rebase_usd(e, 'b', ledger, 600, 1000), 4.0)  # no ratio
        self.assertAlmostEqual(curves.rebase_usd(None, 'a', ledger, 600, 1000), 4.0)

    def test_epoch_moved_ignores_hourly_noise_and_sees_a_real_change(self):
        a = (1000, 800, (('a', 0.50), ('b', 0.30)), 0.5)
        self.assertFalse(curves.epoch_moved(a, (1000, 800, (('a', 0.52), ('b', 0.29)), 0.51)))
        self.assertTrue(curves.epoch_moved(a, (1000, 800, (('a', 0.60), ('b', 0.30)), 0.5)))
        self.assertTrue(curves.epoch_moved(a, (1000, 700, (('a', 0.50), ('b', 0.30)), 0.5)))
        self.assertTrue(curves.epoch_moved(a, (1000, 800, (('a', 0.50),), 0.5)))
        self.assertTrue(curves.epoch_moved(a, (1000, 800, (('a', 0.50), ('b', 0.30)), None)))
        self.assertTrue(curves.epoch_moved(None, a))
        self.assertTrue(curves.epoch_moved(a, None))
        self.assertFalse(curves.epoch_moved(None, None))

    def test_a_row_that_is_not_ours_to_read_is_left_for_its_reader(self):
        e = {'at': 1000, 'models': {'a': 0.5}, 'default': None}
        odd = [{'usd': 1}, {'at': 'x', 'usd': 1}, {'at': 100}, {'at': 100, 'usd': float('nan')}, 'x']
        self.assertEqual(curves.rebase_minutes(odd, e, 'a', 2000), odd)

    def test_an_epoch_not_yet_reached_or_a_failing_source_changes_nothing(self):
        plain = self.now()['usdPerHour']
        curves.set_pay_epoch_source(lambda: {'at': NOW + 10, 'models': {'a': 0.01}, 'default': 0.01})
        self.assertIsNone(curves.pay_epoch(NOW))
        self.assertEqual(self.now()['usdPerHour'], plain)

        def broken():
            raise RuntimeError('no file')

        curves.set_pay_epoch_source(broken)
        self.assertIsNone(curves.pay_epoch(NOW))
        self.assertEqual(self.now()['usdPerHour'], plain)
        curves.set_pay_epoch_source(lambda: {'at': float('nan'), 'models': {}})
        self.assertIsNone(curves.pay_epoch(NOW))

    def test_rebase_minutes_scales_earlier_minutes_and_drops_them_without_a_ratio(self):
        e = {'at': 1000, 'models': {'a': 0.5}, 'default': None}
        rows = [minute(900, 0.4), minute(1000, 0.4)]
        self.assertEqual([m['usd'] for m in curves.rebase_minutes(rows, e, 'a', 2000)], [0.2, 0.4])
        self.assertEqual([m['at'] for m in curves.rebase_minutes(rows, e, 'b', 2000)], [1000])
        self.assertEqual(curves.rebase_minutes(rows, None, 'a', 2000), rows)
        bad = {'at': 1000, 'models': {'a': -1}, 'default': float('inf')}
        self.assertIsNone(curves.epoch_ratio(bad, 'a'))
        zero = {'at': 1000, 'models': {'a': 0}, 'default': 0.25}
        self.assertEqual(curves.epoch_ratio(zero, 'a'), 0.25)  # a 0 is no ratio: the default stands
        self.assertIsNone(curves.epoch_ratio({'at': 1000, 'models': {'a': 0}, 'default': 0}, 'a'))

    def test_the_shared_summary_follows_the_rebased_curve(self):
        plain = curves.summary(self.evidence, self.network, NOW)['a']
        self.source({'a': 1 / 3})
        found = curves.summary(self.evidence, self.network, NOW)['a']
        self.assertAlmostEqual(found['level'], 0.1, delta=0.005)
        self.assertGreater(plain['level'], 0.2)
        self.assertEqual(found['periods'], plain['periods'])


class RebasedEvidenceTests(unittest.TestCase):
    """Readers of what to expect share one rebased copy of the evidence; scaling twice is impossible."""

    def setUp(self):
        self.addCleanup(curves.set_pay_epoch_source, None)
        self.at = NOW - 3600
        self.evidence = {
            'a': {'minutes': [minute(self.at - 600, 0.3), minute(self.at + 600, 0.1)], 'hours': 1},
            'b': {'minutes': [minute(self.at - 600, 0.3)]},
            '@combo:["a","b"]': {'minutes': [minute(self.at - 600, 0.3)]},
        }

    def source(self, models, default=None):
        curves.set_pay_epoch_source(lambda: {'at': self.at, 'models': models, 'default': default})

    def test_the_same_object_without_an_epoch(self):
        self.assertIs(curves.rebase_evidence(self.evidence, NOW), self.evidence)

    def test_earlier_minutes_are_scaled_marked_and_scaled_once(self):
        self.source({'a': 0.5})
        once = curves.rebase_evidence(self.evidence, NOW)
        a = once['a']['minutes']
        self.assertEqual([m['usd'] for m in a], [0.15, 0.1])
        self.assertTrue(a[0]['rebased'])
        self.assertNotIn('rebased', a[1])
        self.assertEqual(once['a']['hours'], 1)
        self.assertEqual(curves.rebase_evidence(once, NOW)['a']['minutes'], a)
        self.assertEqual(self.evidence['a']['minutes'][0]['usd'], 0.3)  # the original is untouched

    def test_a_model_with_no_ratio_and_a_pair_keep_their_minutes(self):
        self.source({'a': 0.5})
        once = curves.rebase_evidence(self.evidence, NOW)
        self.assertEqual(once['b'], self.evidence['b'])
        self.assertEqual(once['@combo:["a","b"]'], self.evidence['@combo:["a","b"]'])

    def test_rebased_minutes_give_the_same_curves_as_raw_ones(self):
        before, n1 = history([0.2, 0.5, 1.0, 1.5], lambda p: 0.3 * (min(p, 2) + 0.01) ** 0.8, NOW - 6 * 86400, days=4)
        after, n2 = history(
            [0.2, 0.5, 1.0, 1.5], lambda p: 0.1 * (min(p, 2) + 0.01) ** 0.8, NOW - 2 * 86400, days=2
        )
        evidence = {'a': {'minutes': before['minutes'] + after['minutes']}}
        network = {'a': {**n1, **n2}}
        at = NOW - 2 * 86400
        curves.set_pay_epoch_source(lambda: {'at': at, 'models': {'a': 1 / 3}, 'default': None})
        raw = curves.summary(evidence, network, NOW)
        marked = curves.summary(curves.rebase_evidence(evidence, NOW), network, NOW)
        self.assertEqual(raw, marked)


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.s = OptimizerStore(self.h)
        self.s.identity('mac', 'provider')
        self.h.db.execute('INSERT INTO opt_coverage VALUES(?,?,?)', ('owner', 0, NOW + 86400))
        self.journal = CurveJournal(self.s, enabled=True)
        self.credit = 0

    def tearDown(self):
        self.h.close()

    def run_model(self, start, count, usd_per_minute, model='a', pressure=(5, 0, 10)):
        for k in range(count):
            at = int(start) + k * 60
            self.h.db.execute(
                'INSERT OR REPLACE INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('owner', 'mac', at, model, 60, 1, 60, 30),
            )
            for offset in (5, 35):
                self.h.db.execute(
                    'INSERT OR REPLACE INTO opt_network VALUES(?,?,?,?,?,?)',
                    (at + offset, model, *pressure, 20),
                )
            if usd_per_minute:
                self.credit += 1
                self.h.db.execute(
                    'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                    (
                        'owner',
                        self.credit,
                        'provider',
                        at + 30,
                        model,
                        round(usd_per_minute * 1e6),
                        60,
                    ),
                )

    def seed(self):
        for day in range(1, 5):
            self.run_model(NOW - day * 86400, 60, 0.002)

    def test_records_once_per_checkpoint_with_the_matched_rate(self):
        self.seed()
        self.journal.record('owner', 'mac', NOW + 10, {'a': signal(5, 10, age=10)}, 'a', None)
        self.journal.record('owner', 'mac', NOW + 70, {'a': signal(50, 10)}, 'a', None)
        rows = self.h.db.execute('SELECT checkpoint,data FROM demand_curve_observations').fetchall()
        self.assertEqual(len(rows), 1)
        packet = json.loads(rows[0]['data'])
        self.assertEqual(packet['origin'], NOW + 60)
        self.assertEqual(packet['targetEnd'], NOW + 60 + 1800)
        row = packet['models']['a']
        self.assertAlmostEqual(row['usdPerHour'], 0.12, delta=0.01)
        self.assertAlmostEqual(row['matched']['usdPerHour'], 0.12, delta=0.001)
        self.assertEqual(self.journal.latest('owner', 'mac', NOW + 100)['checkpoint'], NOW)

    def test_scores_the_next_half_hour_of_steady_pay(self):
        self.seed()
        self.journal.record('owner', 'mac', NOW + 10, {'a': signal(5, 10, age=20)}, 'a', None)
        pending = self.journal.evaluation('owner', 'mac', NOW + 600)
        self.assertEqual(pending['models'][0]['pendingWindows'], 1)
        self.run_model(NOW + 60, 30, 0.003)
        result = self.journal.evaluation('owner', 'mac', NOW + 60 + 1800 + 121 + 300)
        self.assertEqual(result['overall']['windows'], 1)
        self.assertEqual(result['serving']['windows'], 1)
        self.assertAlmostEqual(
            result['overall']['curveMAE'],
            abs(
                0.18
                - json.loads(
                    self.h.db.execute('SELECT data FROM demand_curve_observations').fetchone()[0]
                )['models']['a']['usdPerHour']
            ),
            places=4,
        )
        self.assertEqual(result['overall']['pairedWindows'], 1)
        self.assertEqual(result['status'], 'collecting')

    def test_short_or_ramping_runs_are_not_scored(self):
        self.seed()
        self.journal.record('owner', 'mac', NOW + 10, {'a': signal(5, 10, age=20)}, 'a', None)
        self.run_model(NOW + 60, 15, 0)  # unpaid ramp
        self.run_model(NOW + 60 + 900, 15, 0.003)  # 15 steady minutes, below the 20 needed
        result = self.journal.evaluation('owner', 'mac', NOW + 4000)
        self.assertEqual(result['overall']['windows'], 0)

    def test_prunes_old_rows_and_disabled_journal_is_inert(self):
        self.seed()
        self.journal.record('owner', 'mac', NOW + 10, {'a': signal(5, 10, age=20)}, 'a', None)
        self.journal.record(
            'owner', 'mac', NOW + 310, {'a': signal(5, 10, age=20 - 300)}, 'a', None
        )
        self.assertEqual(
            self.h.db.execute('SELECT COUNT(*) FROM demand_curve_observations').fetchone()[0], 2
        )
        self.journal.prune(NOW + 2 * 86400)
        self.assertEqual(
            [r[0] for r in self.h.db.execute('SELECT checkpoint FROM demand_curve_observations')],
            [NOW],
        )
        self.journal.prune(NOW + 46 * 86400)
        self.assertEqual(
            self.h.db.execute('SELECT COUNT(*) FROM demand_curve_observations').fetchone()[0], 0
        )
        off = CurveJournal(self.s, enabled=False)
        off.record('owner', 'mac', NOW + 900, {'a': signal(5, 10)}, 'a', None)
        self.assertIsNone(off.latest('owner', 'mac', NOW + 900))
        self.assertEqual(off.evaluation('owner', 'mac', NOW + 900)['status'], 'disabled')


if __name__ == '__main__':
    unittest.main()
