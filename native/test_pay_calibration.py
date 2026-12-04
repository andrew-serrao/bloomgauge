"""R3 (pay_calibration.py): out-of-sample calibration of predicted pay for every model but home.

- The factor: c = (h r + 4 rho) / (h + 4), rho pooled over non-home models (1.0 with nothing
  scored), a model never run here gets rho, home stays 1, at most MAX_FACTOR.
- Scoring: each half-hour of the last 30 days against the curve fitted before its local day
  (a day's own pay never moves its own prediction); caches give the same numbers as a fresh run.
- PayCalibration: this Mac's history, recomputed at most every 30 minutes, the last factors kept
  when a read fails.
- Where it applies: the curve (demand_curves.build) and the evidence lane's predicted $/h, band,
  gain test and switch cost (excursions.evaluate); the public-evidence tests don't change.
- A replay: a Nemotron-like model whose estimate ran ~1.55x too high on this Mac. Public data puts
  it at 2.4x gemma for hours: without R3 the manager arms it and leaves home after two hourly
  checks; with R3 it predicts ~1.5x home, 'gain too small', and holds gemma.
"""

import copy
import math
import unittest
from datetime import datetime
from unittest.mock import Mock, patch

import demand_curves as curves
import excursions as ex
import pay_calibration as pc
import test_manager as tm
import test_manager_excursions as tme
from demand_targets import GEMMA
from history import History
from network_evidence import NetworkEvidence
from optimizer import session_key
from optimizer_store import OptimizerStore
from test_network_evidence import PRICING

DAY = 86400
HOME = GEMMA
NEMO = 'nvidia-nemotron-3.5-lightning'
NOW = int(datetime(2026, 9, 30, 18, 0).timestamp())
MIDNIGHT = int(datetime(2026, 9, 30).timestamp())


def run(evidence, network, model, start, minutes, usd_per_hour, pressure=0.5):
    """`minutes` paid steady minutes of `model` from `start`, at `pressure`."""
    rows = evidence.setdefault(model, {'minutes': []})['minutes']
    net = network.setdefault(model, {})
    for k in range(minutes):
        at = int(start) + k * 60
        rows.append({'at': at, 'usd': usd_per_hour / 60, 'seconds': 60})
        net[at] = {'pressure': pressure}
    rows.sort(key=lambda x: x['at'])


def days_of(evidence, network, model, first, last, hours, usd_per_hour, at_hour=8, pressure=0.5):
    """`hours` a day of `model` on local days first..last (negative: days before NOW's)."""
    for d in range(first, last + 1):
        start = int(datetime.fromtimestamp(MIDNIGHT + d * DAY + 12 * 3600).replace(hour=at_hour).timestamp())
        run(evidence, network, model, start, int(hours * 60), usd_per_hour, pressure)


def scored(realized, predicted, hours, periods=1):
    return {'realized': realized, 'predicted': predicted, 'hours': hours, 'periods': periods}


class FactorTests(unittest.TestCase):
    def test_own_ratio_is_shrunk_toward_the_pooled_one_with_four_hours(self):
        s = {HOME: scored(30.0, 30.0, 300.0), 'b': scored(1.0, 2.0, 4.0), 'c': scored(3.0, 4.0, 12.0)}
        f = pc.factors(s, HOME)
        rho = (1.0 + 3.0) / (2.0 + 4.0)  # non-home models only
        self.assertAlmostEqual(f['rho'], rho)
        self.assertAlmostEqual(f['rhoHours'], 16.0)
        self.assertAlmostEqual(f['models']['b']['factor'], (4 * 0.5 + 4 * rho) / 8)
        self.assertAlmostEqual(f['models']['c']['factor'], (12 * 0.75 + 4 * rho) / 16)
        self.assertAlmostEqual(f['models']['b']['ratio'], 0.5)
        # More own hours: closer to its own ratio (rho moves with it: it pools every hour).
        many = pc.factors({**s, 'b': scored(50.0, 100.0, 200.0)}, HOME)['models']['b']['factor']
        rho = (50.0 + 3.0) / (100.0 + 4.0)
        self.assertAlmostEqual(many, (200 * 0.5 + 4 * rho) / 204)

    def test_nothing_scored_is_one_and_a_model_never_run_here_gets_rho(self):
        cal = pc.calibration({}, {}, NOW, HOME)
        self.assertEqual((cal['status'], cal['rho'], cal['models']), ('ok', 1.0, {}))
        self.assertEqual(pc.factor(cal, NEMO), 1.0)
        cal = pc.calibration(None, None, NOW, HOME, scored={'b': scored(2.0, 4.0, 10.0)})
        self.assertAlmostEqual(cal['rho'], 0.5)
        self.assertAlmostEqual(pc.factor(cal, 'never-run-here'), 0.5)
        self.assertEqual(pc.describe(cal, 'never-run-here')['basis'], 'pooled')
        self.assertEqual(pc.describe(cal, 'b')['basis'], 'own')

    def test_home_is_never_scaled_and_stays_out_of_rho(self):
        s = {HOME: scored(10.0, 40.0, 300.0), 'b': scored(3.0, 4.0, 8.0)}
        cal = pc.calibration(None, None, NOW, HOME, scored=s)
        self.assertEqual(pc.factor(cal, HOME), 1.0)  # its own ratio is 0.25 here
        self.assertAlmostEqual(cal['rho'], 0.75)
        self.assertEqual(pc.describe(cal, HOME), {'factor': 1.0, 'hours': 300.0, 'ratio': 0.25, 'basis': 'home'})
        # A new home: the old one is calibrated like any other model, the new one isn't.
        other = pc.calibration(None, None, NOW, 'b', scored=s)
        self.assertEqual(pc.factor(other, 'b'), 1.0)
        self.assertAlmostEqual(other['rho'], 0.25)
        self.assertAlmostEqual(pc.factor(other, HOME), (300 * 0.25 + 4 * 0.25) / 304)

    def test_no_home_an_error_a_pair_or_nothing_at_all_scale_nothing(self):
        s = {'b': scored(1.0, 4.0, 10.0)}
        self.assertEqual(pc.calibration(None, None, NOW, None, scored=s)['status'], 'no home')
        self.assertEqual(pc.factor(pc.calibration(None, None, NOW, None, scored=s), 'b'), 1.0)
        self.assertEqual(pc.factor({'status': 'error', 'rho': 0.2}, 'b'), 1.0)
        self.assertEqual(pc.factor(None, 'b'), 1.0)
        cal = pc.calibration(None, None, NOW, HOME, scored=s)
        self.assertEqual(pc.factor(cal, '@combo:["%s","b"]' % HOME), 1.0)
        self.assertIsNone(pc.describe(None, 'b'))

    def test_a_factor_never_exceeds_the_cap(self):
        cal = pc.calibration(None, None, NOW, HOME, scored={'b': scored(50.0, 5.0, 40.0)})
        self.assertEqual(pc.factor(cal, 'b'), pc.MAX_FACTOR)
        self.assertEqual(pc.factor(cal, 'never-run-here'), pc.MAX_FACTOR)  # rho is 10
        self.assertEqual(pc.MAX_FACTOR, 2.0)

    def test_constants_from_the_spec(self):
        self.assertEqual(pc.PRIOR_HOURS, 4.0)
        self.assertEqual(pc.WINDOW_SECONDS, 30 * DAY)
        self.assertEqual(pc.REFRESH_SECONDS, 1800)


def block(realized, predicted, hours):
    return {'blocks': {0: [realized, predicted, hours]}}


class MarginTests(unittest.TestCase):
    """The estimate's usual error on this Mac, as a share of its pay (module docstring, Margin)."""

    def margin(self, scored_, home=HOME):
        return pc.calibration(None, None, NOW, home, scored=scored_)['margin']

    def test_nothing_scored_is_the_default_share(self):
        m = self.margin({})
        self.assertEqual((m['share'], m['measured'], m['blocks']), (pc.MARGIN_DEFAULT, None, 0))
        self.assertIsNone(pc.margin_share(pc.calibration(None, None, NOW, HOME, scored={})))
        # Totals without blocks (older callers) say nothing either.
        self.assertEqual(self.margin({HOME: scored(3.0, 4.0, 10.0)})['blocks'], 0)

    def test_the_share_is_the_dollar_weighted_error_shrunk_toward_the_default(self):
        s = {HOME: {**scored(0, 0, 0), 'blocks': {0: [0.30, 0.20, 2.0], 1: [0.10, 0.20, 2.0]}}}
        m = self.margin(s)
        self.assertAlmostEqual(m['measured'], (0.10 + 0.10) / 0.40)  # |0.30-0.20| + |0.10-0.20| over 0.40
        self.assertEqual((m['hours'], m['blocks']), (4.0, 2))
        self.assertAlmostEqual(m['share'], (4 * 0.5 + 12 * 0.4) / 16)
        cal = pc.calibration(None, None, NOW, HOME, scored=s)
        self.assertAlmostEqual(pc.margin_share(cal), m['share'])
        # Plenty of hours: it follows the measurement.
        many = {HOME: {**scored(0, 0, 0), 'blocks': {i: [0.30, 0.20, 2.0] for i in range(100)}}}
        self.assertAlmostEqual(self.margin(many)['share'], (200 * 0.5 + 12 * 0.4) / 212)

    def test_it_is_bounded(self):
        wild = {HOME: {**scored(0, 0, 0), 'blocks': {i: [1.0, 0.1, 2.0] for i in range(100)}}}
        calm = {HOME: {**scored(0, 0, 0), 'blocks': {i: [0.1, 0.1, 2.0] for i in range(100)}}}
        self.assertEqual(self.margin(wild)['share'], pc.MARGIN_MAX)
        self.assertEqual(self.margin(calm)['share'], pc.MARGIN_MIN)

    def test_a_short_block_is_left_out(self):
        s = {HOME: {**scored(0, 0, 0), 'blocks': {0: [1.0, 0.1, 0.9], 1: [0.2, 0.2, 1.0]}}}
        m = self.margin(s)
        self.assertEqual((m['blocks'], m['measured']), (1, 0.0))

    def test_another_model_is_compared_with_the_estimate_the_manager_uses(self):
        # b earned half its curve: factor ~0.5 (shrunk), so the estimate it is judged on is c x curve.
        s = {HOME: scored(0, 0, 0), 'b': {**scored(1.0, 2.0, 40.0), 'blocks': {0: [0.5, 1.0, 2.0]}}}
        cal = pc.calibration(None, None, NOW, HOME, scored=s)
        c = cal['models']['b']['factor']
        self.assertLess(c, 1.0)
        self.assertAlmostEqual(cal['margin']['measured'], abs(0.5 - c * 1.0) / (c * 1.0))

    def test_the_view_carries_it(self):
        s = {HOME: {**scored(0, 0, 0), 'blocks': {0: [0.30, 0.20, 2.0]}}}
        v = pc.view(pc.calibration(None, None, NOW, HOME, scored=s))
        self.assertEqual(v['margin'], {'share': round((2 * 0.5 + 12 * 0.4) / 14, 4), 'measured': 0.5, 'hours': 2.0, 'blocks': 1})

    def test_scores_sum_half_hours_into_two_hour_blocks(self):
        evidence, network = {}, {}
        days_of(evidence, network, HOME, -12, -1, 4, 0.10)
        s = pc.scores(evidence, network, NOW)[HOME]
        self.assertAlmostEqual(sum(b[2] for b in s['blocks'].values()), s['hours'])
        self.assertAlmostEqual(sum(b[0] for b in s['blocks'].values()), s['realized'])
        self.assertTrue(all(b[2] <= 2.0 + 1e-9 for b in s['blocks'].values()))
        # A steady Mac's estimate is close: a small measured share, and well under the default.
        m = pc.calibration(evidence, network, NOW, HOME)['margin']
        self.assertGreater(m['blocks'], 5)
        self.assertLess(m['measured'], 0.15)
        self.assertLess(m['share'], pc.MARGIN_DEFAULT)


class ScoreTests(unittest.TestCase):
    def setUp(self):
        self.evidence, self.network = {}, {}
        days_of(self.evidence, self.network, HOME, -12, -1, 4, 0.10)

    def test_each_day_is_scored_against_the_curve_fitted_before_it(self):
        days_of(self.evidence, self.network, 'b', -12, -2, 1, 0.05, at_hour=14)
        days_of(self.evidence, self.network, 'b', -1, -1, 1, 0.15, at_hour=14)  # 3x, yesterday only
        day = MIDNIGHT - DAY
        items = [i for i in pc.day_scores(self.evidence, self.network, day, NOW, {}) if i[1] == 'b']
        realized, predicted = sum(i[2] for i in items), sum(i[3] for i in items)
        self.assertAlmostEqual(realized, 0.15, places=6)
        # Its prediction came from the days before it (about $0.05/h), never from its own pay.
        fitted = pc.fit(self.evidence, self.network, day)['b']
        self.assertAlmostEqual(predicted, fitted['level'] * curves.shape(0.5, fitted['exponent']))
        self.assertAlmostEqual(realized / predicted, 3.0, delta=0.35)
        inside = pc.fit(self.evidence, self.network, NOW)['b']  # a fit that saw yesterday
        self.assertGreater(inside['level'] * curves.shape(0.5, inside['exponent']), predicted * 1.2)

    def test_in_sample_ratios_would_fix_nothing(self):
        # The model's pay halves over the window: curves fitted beforehand were too high on the
        # later days. Scored in sample, the same half-hours look about right.
        days_of(self.evidence, self.network, 'b', -12, -7, 1, 0.06, at_hour=14)
        days_of(self.evidence, self.network, 'b', -6, -1, 1, 0.03, at_hour=14)
        s = pc.scores(self.evidence, self.network, NOW)['b']
        out = s['realized'] / s['predicted']
        c = pc.fit(self.evidence, self.network, NOW)['b']
        periods = curves.periods(self.evidence['b']['minutes'], self.network['b'], NOW)
        inside = sum(p['usdPerHour'] * p['hours'] for p in periods) / sum(
            c['level'] * curves.shape(p['pressure'], c['exponent']) * p['hours'] for p in periods
        )
        self.assertLess(out, 0.85)
        self.assertLess(abs(inside - 1), abs(out - 1) / 2)
        self.assertAlmostEqual(s['hours'], 11.0)  # its first day had no curve before it

    def test_only_the_last_thirty_days_count(self):
        days_of(self.evidence, self.network, HOME, -45, -13, 4, 0.10)
        days_of(self.evidence, self.network, 'old', -40, -32, 1, 0.02, at_hour=14)
        days_of(self.evidence, self.network, 'edge', -31, -29, 1, 0.02, at_hour=14)
        s = pc.scores(self.evidence, self.network, NOW)
        self.assertNotIn('old', s)  # every one of its half-hours is older than 30 days
        # 'edge': day -31 has no curve before it, day -30 begins before the window (18:00 cut).
        self.assertAlmostEqual(s['edge']['hours'], 1.0)
        cal = pc.calibration(None, None, NOW, HOME, scored=s)
        self.assertEqual(pc.factor(cal, 'old'), cal['rho'])

    def test_a_model_first_run_today_is_scored_from_tomorrow(self):
        run(self.evidence, self.network, 'new', MIDNIGHT + 8 * 3600, 120, 0.02)
        cal = pc.calibration(self.evidence, self.network, NOW, HOME)
        self.assertNotIn('new', cal['models'])  # no curve before today: nothing was predicted
        self.assertEqual(pc.factor(cal, 'new'), cal['rho'])
        later = pc.calibration(self.evidence, self.network, NOW + DAY, HOME)
        self.assertNotIn('new', later['models'])  # still today's half-hours: no curve before them
        run(self.evidence, self.network, 'new', MIDNIGHT + DAY + 8 * 3600, 60, 0.02)
        later = pc.calibration(self.evidence, self.network, NOW + DAY, HOME)
        self.assertAlmostEqual(later['models']['new']['hours'], 1.0)

    def test_cached_fits_and_days_give_the_same_numbers_as_a_fresh_run(self):
        days_of(self.evidence, self.network, 'b', -12, -1, 1, 0.04, at_hour=14)
        run(self.evidence, self.network, 'b', MIDNIGHT + 9 * 3600, 90, 0.03)
        fits, done = {}, {}
        for now in (NOW - 6 * 3600, NOW, NOW + 7 * 3600, NOW + 20 * 3600):
            cached = pc.scores(self.evidence, self.network, now, fits, done)
            fresh = pc.scores(self.evidence, self.network, now)
            self.assertEqual(cached.keys(), fresh.keys())
            for m in fresh:
                for k in ('realized', 'predicted', 'hours', 'periods'):
                    self.assertAlmostEqual(cached[m][k], fresh[m][k], places=12)
        # Only days over by an hour are kept for good; today's half-hours are rescored.
        self.assertNotIn(MIDNIGHT + DAY, done)
        self.assertIn(MIDNIGHT - DAY, done)

    def test_local_days_follow_daylight_saving(self):
        start = int(datetime(2026, 11, 1).timestamp())  # US clocks go back that night
        self.assertEqual(pc.local_day(start + 23 * 3600), start)
        self.assertEqual(datetime.fromtimestamp(pc.next_day(start)).hour, 0)
        self.assertEqual(pc.local_day(pc.next_day(start) - 1), start)


class Store:
    """An in-memory history with this Mac's minutes, credits and the public pressure feed."""

    def __init__(self):
        self.h = History(':memory:')
        self.s = OptimizerStore(self.h)
        self.s.identity('mac', 'p')
        self.h.db.execute('INSERT INTO opt_coverage VALUES(?,?,?)', ('acct', 0, NOW + 10 * DAY))
        self.credit = 0

    def run(self, model, start, minutes, usd_per_hour, pressure=(5, 0, 10), jobs=1):
        for k in range(minutes):
            at = int(start) + k * 60
            self.h.db.execute(
                'INSERT OR REPLACE INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('acct', 'mac', at, model, 60, jobs, 60, 30),
            )
            for offset in (5, 35):
                self.h.db.execute(
                    'INSERT OR REPLACE INTO opt_network VALUES(?,?,?,?,?,?)',
                    (at + offset, model, *pressure, 10),
                )
            for j in range(jobs):
                self.credit += 1
                self.h.db.execute(
                    'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                    ('acct', self.credit, 'p', at + 10 + j, model, round(usd_per_hour / 60 / jobs * 1e6), 60),
                )
        self.h.db.commit()

    def days(self, model, first, last, hours, usd_per_hour, at_hour=8, **kw):
        for d in range(first, last + 1):
            start = datetime.fromtimestamp(MIDNIGHT + d * DAY + 12 * 3600).replace(hour=at_hour)
            self.run(model, start.timestamp(), int(hours * 60), usd_per_hour, **kw)


class PayCalibrationTests(unittest.TestCase):
    def setUp(self):
        self.db = Store()
        self.db.days(HOME, -6, -1, 3, 0.10)
        self.db.days(NEMO, -6, -1, 0.5, 0.04, at_hour=15)
        self.cal = pc.PayCalibration(self.db.s)

    def tearDown(self):
        self.db.h.close()

    def test_reads_this_macs_history_and_recomputes_at_most_every_thirty_minutes(self):
        reads = []
        real = pc.read_paid_evidence

        def counted(view, account, device, start, end, now):
            reads.append((start, now))
            return real(view, account, device, start, end, now)

        with patch('pay_calibration.read_paid_evidence', side_effect=counted):
            first = self.cal.current('acct', 'mac', HOME, NOW)
            self.assertEqual(first['status'], 'ok')
            self.assertLess(first['models'][NEMO]['factor'], 0.9)  # a thin model pulled up by gemma
            self.assertEqual(first['models'][HOME]['factor'], 1.0)
            # The first read covers the window and the month before its first day.
            self.assertLessEqual(reads[0][0], pc.local_day(NOW - 30 * DAY) - 30 * DAY)
            again = self.cal.current('acct', 'mac', HOME, NOW + 29 * 60)
            self.assertEqual(len(reads), 1)
            self.assertEqual(again['at'], NOW)
            self.db.run(NEMO, NOW + 60, 40, 0.01, pressure=(5, 0, 10))
            later = self.cal.current('acct', 'mac', HOME, NOW + 31 * 60)
            self.assertEqual(len(reads), 2)
            self.assertEqual(reads[1][0], MIDNIGHT)  # past days were kept: only today is read
            self.assertGreater(later['models'][NEMO]['hours'], first['models'][NEMO]['hours'])
            fresh = pc.PayCalibration(self.db.s).current('acct', 'mac', HOME, NOW + 31 * 60)
            self.assertAlmostEqual(later['models'][NEMO]['factor'], fresh['models'][NEMO]['factor'])
        # The home is applied on each call; the scores are shared.
        other = self.cal.current('acct', 'mac', NEMO, NOW + 31 * 60)
        self.assertEqual(other['models'][NEMO]['factor'], 1.0)
        self.assertLess(other['models'][HOME]['factor'], 2.0)

    def test_fits_made_before_the_pay_epoch_was_known_are_not_kept(self):
        """The first refresh can run before the hosted file loads; its curves must not stand."""
        self.addCleanup(curves.set_pay_epoch_source, None)
        reads = []
        real = pc.read_paid_evidence

        def counted(view, account, device, start, end, now):
            reads.append(start)
            return real(view, account, device, start, end, now)

        epoch = {'at': MIDNIGHT - 3 * DAY, 'models': {HOME: 0.5, NEMO: 0.5}, 'default': 0.5}
        with patch('pay_calibration.read_paid_evidence', side_effect=counted):
            plain = self.cal.current('acct', 'mac', HOME, NOW)
            curves.set_pay_epoch_source(lambda: epoch)
            self.cal.current('acct', 'mac', HOME, NOW + 29 * 60)  # from the cache: not due
            self.assertEqual(len(reads), 1)
            later = self.cal.current('acct', 'mac', HOME, NOW + 31 * 60)
            self.assertEqual(len(reads), 2)
            self.assertLess(reads[1], MIDNIGHT)  # read again from the month before, not just today
            self.assertNotAlmostEqual(  # refitted under the epoch, not the plain curves kept
                later['curves'][HOME]['level'], plain['curves'][HOME]['level'], places=3
            )
            same = self.cal.current('acct', 'mac', HOME, NOW + 62 * 60)  # unchanged: kept
            self.assertEqual(reads[2], MIDNIGHT)
            self.assertAlmostEqual(same['curves'][HOME]['level'], later['curves'][HOME]['level'], places=3)

    def test_a_small_move_of_the_hourly_ratios_keeps_the_cached_fits(self):
        self.addCleanup(curves.set_pay_epoch_source, None)
        reads = []
        real = pc.read_paid_evidence

        def counted(view, account, device, start, end, now):
            reads.append(start)
            return real(view, account, device, start, end, now)

        ratio = [0.50]
        curves.set_pay_epoch_source(
            lambda: {'at': MIDNIGHT - 3 * DAY, 'models': {HOME: ratio[0], NEMO: 0.5}, 'default': 0.5}
        )
        with patch('pay_calibration.read_paid_evidence', side_effect=counted):
            self.cal.current('acct', 'mac', HOME, NOW)
            ratio[0] = 0.52  # the site's next hourly measure
            self.cal.current('acct', 'mac', HOME, NOW + 31 * 60)
            self.assertEqual(reads[1], MIDNIGHT)  # only today read again
            ratio[0] = 0.30
            self.cal.current('acct', 'mac', HOME, NOW + 62 * 60)
            self.assertLess(reads[2], MIDNIGHT)  # a real move: refit from the month before

    def test_slow_drift_is_compared_with_where_the_cached_fits_started(self):
        self.addCleanup(curves.set_pay_epoch_source, None)
        reads = []
        real = pc.read_paid_evidence

        def counted(view, account, device, start, end, now):
            reads.append(start)
            return real(view, account, device, start, end, now)

        ratio = [0.50]
        curves.set_pay_epoch_source(
            lambda: {'at': MIDNIGHT - 3 * DAY, 'models': {HOME: ratio[0], NEMO: 0.5}, 'default': 0.5}
        )
        with patch('pay_calibration.read_paid_evidence', side_effect=counted):
            self.cal.current('acct', 'mac', HOME, NOW)
            for step, r in enumerate((0.54, 0.58, 0.62, 0.68), start=1):  # under 10% a step
                ratio[0] = r
                self.cal.current('acct', 'mac', HOME, NOW + step * 31 * 60)
            # 0.50 -> 0.68 is 26% from where the fits were made: refit somewhere along the way.
            self.assertTrue(any(start < MIDNIGHT for start in reads[1:]))

    def test_half_hours_since_the_epoch_are_not_scored_against_a_curve_fitted_before_it(self):
        self.addCleanup(curves.set_pay_epoch_source, None)
        at = MIDNIGHT + 9 * 3600  # inside today, the epoch day (its pay runs 8:00 to 11:00)
        curves.set_pay_epoch_source(lambda: {'at': at, 'models': {HOME: 0.5}, 'default': 0.5})
        evidence, network = {}, {}
        days_of(evidence, network, HOME, -6, 0, 3, 0.10)
        fits = {}
        rows = pc.day_scores(evidence, network, MIDNIGHT, NOW, fits)
        self.assertTrue(rows)
        self.assertTrue(all(p[0] < at for p in rows))
        curves.set_pay_epoch_source(None)
        every = pc.day_scores(evidence, network, MIDNIGHT, NOW, {})
        self.assertGreater(len(every), len(rows))

    def test_a_failed_read_keeps_the_last_factors_and_retries_after_five_minutes(self):
        good = self.cal.current('acct', 'mac', HOME, NOW)
        with patch('pay_calibration.read_paid_evidence', side_effect=OSError('busy')) as broken:
            stale = self.cal.current('acct', 'mac', HOME, NOW + 1900)
            self.assertEqual(stale['error'], 'OSError')
            self.assertEqual(stale['models'], good['models'])
            self.cal.current('acct', 'mac', HOME, NOW + 1900 + 200)
            self.assertEqual(broken.call_count, 1)
            self.cal.current('acct', 'mac', HOME, NOW + 1900 + 301)
            self.assertEqual(broken.call_count, 2)
        back = self.cal.current('acct', 'mac', HOME, NOW + 1900 + 602)
        self.assertNotIn('error', back)
        # A first read that fails: an error status, and nothing is scaled.
        with patch('pay_calibration.read_paid_evidence', side_effect=OSError('busy')):
            failed = pc.PayCalibration(self.db.s).current('acct', 'mac', HOME, NOW)
        self.assertEqual(failed['status'], 'error')
        self.assertEqual(pc.factor(failed, NEMO), 1.0)

    def test_no_account_or_device_and_a_new_device(self):
        self.assertEqual(self.cal.current('', 'mac', HOME, NOW)['status'], 'unavailable')
        self.assertEqual(pc.factor(self.cal.current('acct', '', HOME, NOW), NEMO), 1.0)
        self.assertIn(NEMO, self.cal.current('acct', 'mac', HOME, NOW)['models'])
        self.assertEqual(self.cal.current('acct', 'other', HOME, NOW + 60)['models'], {})

    def test_the_view_is_rounded_and_json_safe(self):
        import json

        v = pc.view(self.cal.current('acct', 'mac', HOME, NOW))
        json.dumps(v, allow_nan=False)
        self.assertEqual(v['method'], pc.METHOD)
        self.assertEqual([r['model'] for r in v['models']], sorted([HOME, NEMO]))
        nemo = next(r for r in v['models'] if r['model'] == NEMO)
        self.assertEqual(set(nemo), {'model', 'factor', 'ratio', 'hours', 'periods', 'home'})
        self.assertEqual(nemo['hours'], round(nemo['hours'], 2))


class CurveTests(unittest.TestCase):
    """demand_curves.build: the curve and its range scaled for every model but home."""

    def setUp(self):
        self.evidence, self.network = {}, {}
        days_of(self.evidence, self.network, HOME, -6, -1, 3, 0.10)
        days_of(self.evidence, self.network, NEMO, -6, -1, 1, 0.04, at_hour=15)
        self.cal = pc.calibration(None, None, NOW, HOME, scored={NEMO: scored(2.0, 4.0, 6.0)})
        self.signals = {
            m: {'observedAt': NOW - 30, 'status': 'normal', 'coverage': 1, 'load': 5,
                'warmProviders': 10, 'pressure': 0.5}
            for m in (HOME, NEMO, 'never-run-here')
        }  # fmt: skip

    def test_every_model_but_home_is_scaled_and_says_by_how_much(self):
        plain = curves.build(self.evidence, self.network, self.signals, HOME, NOW)
        scaled = curves.build(self.evidence, self.network, self.signals, HOME, NOW, None, self.cal)
        c = pc.factor(self.cal, NEMO)
        self.assertAlmostEqual(c, 0.5)
        for k in ('usdPerHour', 'lower', 'upper'):
            self.assertAlmostEqual(scaled[NEMO][k], c * plain[NEMO][k])
            self.assertAlmostEqual(scaled[HOME][k], plain[HOME][k])
            self.assertAlmostEqual(scaled['never-run-here'][k], 0.5 * plain['never-run-here'][k])
        self.assertEqual(scaled[NEMO]['calibration'], {'factor': 0.5, 'hours': 6.0, 'ratio': 0.5, 'basis': 'own'})
        self.assertEqual(scaled[HOME]['calibration']['basis'], 'home')
        self.assertEqual(scaled['never-run-here']['calibration']['basis'], 'pooled')
        self.assertIsNone(plain[NEMO]['calibration'])

    def test_the_last_half_hour_is_compared_with_the_calibrated_curve(self):
        # Nemotron is serving and its last half hour paid what the calibrated curve expects:
        # no carry-forward on top of the factor.
        start = int(NOW - 2000) // 60 * 60
        expected = 0.5 * curves.build(self.evidence, self.network, self.signals, NEMO, NOW)[NEMO]['usdPerHour']
        run(self.evidence, self.network, NEMO, start, 30, expected)
        row = curves.build(self.evidence, self.network, self.signals, NEMO, NOW, None, self.cal)[NEMO]
        self.assertTrue(row['serving'])
        self.assertAlmostEqual(row['recentAdjustment'], 0.0, delta=0.05)
        plain = curves.build(self.evidence, self.network, self.signals, NEMO, NOW)[NEMO]
        self.assertLess(plain['recentAdjustment'], -0.2)  # uncalibrated, it reads as a shortfall


class RateTests(unittest.TestCase):
    """R4: a calibration carries the curves it scores today against (fitted at the start of this
    local day), and rate() = factor() x that curve is the one $ estimate a $ test reads."""

    def setUp(self):
        self.evidence, self.network = {}, {}
        days_of(self.evidence, self.network, HOME, -12, -1, 4, 0.10)
        days_of(self.evidence, self.network, NEMO, -12, -1, 1, 0.05, at_hour=14, pressure=0.8)

    def test_todays_curves_are_the_ones_fitted_before_today_and_rate_scales_them(self):
        fits = {}
        cal = pc.calibration(self.evidence, self.network, NOW, HOME, fits)
        self.assertEqual(cal['curvesFrom'], MIDNIGHT)
        before = pc.fit(self.evidence, self.network, MIDNIGHT)
        self.assertEqual(sorted(cal['curves']), sorted(before))
        for m in (HOME, NEMO):
            self.assertEqual(
                {k: cal['curves'][m][k] for k in ('level', 'exponent')},
                {k: before[m][k] for k in ('level', 'exponent')},
            )
        c = pc.factor(cal, NEMO)
        self.assertLess(c, 1.0)
        for p in (0.0, 0.3, 1.2, 5.0):
            want = c * before[NEMO]['level'] * curves.shape(p, before[NEMO]['exponent'])
            self.assertAlmostEqual(pc.rate(cal, NEMO, p), want)
            home = before[HOME]['level'] * curves.shape(p, before[HOME]['exponent'])
            self.assertAlmostEqual(pc.rate(cal, HOME, p), home)  # home: factor 1
        # Pay run today doesn't move today's curve (it is scored against it).
        run(self.evidence, self.network, NEMO, MIDNIGHT + 9 * 3600, 60, 0.50, pressure=0.8)
        again = pc.calibration(self.evidence, self.network, NOW, HOME)
        self.assertEqual(again['curves'][NEMO]['level'], cal['curves'][NEMO]['level'])

    def test_no_estimate_without_a_usable_calibration_a_curve_or_a_pressure(self):
        cal = pc.calibration(self.evidence, self.network, NOW, HOME)
        self.assertIsNone(pc.rate(cal, 'never-run-here', 0.5))  # no curve: no estimate
        self.assertEqual(pc.factor(cal, 'never-run-here'), cal['rho'])  # (its factor would be rho)
        self.assertIsNone(pc.rate(cal, '@combo:["%s","%s"]' % (HOME, NEMO), 0.5))
        for p in (None, -0.1, float('nan')):
            self.assertIsNone(pc.rate(cal, NEMO, p))
        for broken in (None, {**cal, 'status': 'error'}, {**cal, 'status': 'no home'}, {**cal, 'curves': None}):
            self.assertIsNone(pc.rate(broken, NEMO, 0.5))
        odd = copy.deepcopy(cal)
        odd['curves'][NEMO]['level'] = float('nan')
        self.assertIsNone(pc.rate(odd, NEMO, 0.5))
        # Scores given without fits (an older caller): factors, no curves.
        bare = pc.calibration(None, None, NOW, HOME, scored={NEMO: scored(1.0, 2.0, 4.0)})
        self.assertEqual((bare['curves'], bare['curvesFrom']), ({}, None))
        self.assertIsNone(pc.rate(bare, NEMO, 0.5))

    def test_the_cached_calibration_carries_the_same_curves(self):
        db = Store()
        self.addCleanup(db.h.close)
        db.days(HOME, -6, -1, 3, 0.10)
        db.days(NEMO, -6, -1, 0.5, 0.04, at_hour=15)
        cached = pc.PayCalibration(db.s)
        cal = cached.current('acct', 'mac', HOME, NOW)
        self.assertEqual(cal['curvesFrom'], MIDNIGHT)
        self.assertEqual(sorted(cal['curves']), sorted([HOME, NEMO]))
        later = cached.current('acct', 'mac', HOME, NOW + 29 * 60)  # from the cache
        self.assertEqual(later['curves'], cal['curves'])
        later['curves'][NEMO]['level'] = 9.0  # a copy: the cache can't be changed through it
        self.assertNotEqual(cached.current('acct', 'mac', HOME, NOW + 29 * 60)['curves'][NEMO]['level'], 9.0)
        self.assertAlmostEqual(
            pc.rate(cal, NEMO, 0.5),
            cal['models'][NEMO]['factor'] * cal['curves'][NEMO]['level'] * curves.shape(0.5, cal['curves'][NEMO]['exponent']),
        )
        # After midnight, until the next refresh: yesterday's curves, then the new day's.
        tomorrow = MIDNIGHT + DAY
        self.assertEqual(pc.day_curves(cached.fits, tomorrow + 60)[0], MIDNIGHT)
        self.assertEqual(cached.current('acct', 'mac', HOME, tomorrow + 3600)['curvesFrom'], tomorrow)


class EvidenceLaneTests(unittest.TestCase):
    """excursions.evaluate: for evidence that isn't from peers the candidate's predicted $/h here,
    the gain test and the switch cost use the factor; the one rule's peer evidence (Macs of this
    class or chip, Oct 6) does not, since the class's level is already in its ratio (BK Main's
    review: k on top asked ~2.6x instead of 1.5x). The public-evidence tests read the network as
    before."""

    def ctx(self, factor, **kw):
        cal = pc.calibration(None, None, tme.NOW, GEMMA, scored={tme.QWEN: scored(factor * 8, 8.0, 8.0)})
        cal['models'][tme.QWEN]['factor'] = factor  # exactly this factor for the arithmetic below
        return tme.context(calibration=cal, **kw)

    def test_peer_evidence_is_not_scaled_twice(self):
        s = tme.state()
        plain = ex.evaluate(s, tme.context(), tme.NOW)['byModel'][tme.QWEN]
        joined = 2.4 * tme.JOIN  # the window's average after this Mac joins (excursions.py, Oct 6)
        for source in ex.PEER_SOURCES:
            with self.subTest(source=source):
                c = tme.evidence(source=source)
                r = ex.evaluate(s, self.ctx(0.6, candidates=[c]), tme.NOW)['byModel'][tme.QWEN]
                self.assertEqual((r['why'], r['calibration']), (None, 1.0))
                self.assertAlmostEqual(r['usdPerHour'], tme.HOME_RATE * joined, places=4)
                self.assertEqual(r['costUsd'], plain['costUsd'])

    def test_the_gain_test_and_the_switch_cost_use_the_calibrated_prediction(self):
        s = tme.state()
        other = [tme.evidence(source='network')]  # evidence that isn't from this class's peers
        plain = ex.evaluate(s, tme.context(candidates=other), tme.NOW)['byModel'][tme.QWEN]
        self.assertIsNone(plain['why'])  # 2.4x a $0.108 home clears the bar
        self.assertEqual(plain['calibration'], 1.0)
        scaled = ex.evaluate(s, self.ctx(0.6, candidates=other), tme.NOW)
        r = scaled['byModel'][tme.QWEN]
        self.assertEqual(r['why'], 'gain too small')
        self.assertEqual(r['calibration'], 0.6)
        joined = 2.4 * tme.JOIN
        self.assertAlmostEqual(r['usdPerHour'], tme.HOME_RATE * joined * 0.6, places=4)
        self.assertAlmostEqual(r['gainUsdPerHour'], tme.HOME_RATE * (joined * 0.6 - 1), places=4)
        self.assertLess(r['costUsd'], plain['costUsd'])  # the model's ramp is priced at its own rate
        self.assertAlmostEqual(scaled['predicted'][tme.QWEN], tme.HOME_RATE * joined * 0.6)
        # The public ratio is evidence about the network, shown as it is.
        self.assertEqual((r['ratio'], r['latestRatio'], r['ahead']), (2.4, 2.4, 6))
        self.assertEqual(scaled['passing'], [])

    def test_public_evidence_tests_are_unchanged(self):
        # A factor over 1 never lifts a model over the public tests: the 1.5x bar, every check.
        s = tme.state()
        under = ex.evaluate(s, self.ctx(1.5, candidates=[tme.evidence(ratio=1.4)]), tme.NOW)
        self.assertEqual(under['byModel'][tme.QWEN]['why'], 'under 1.5× what runs')
        behind = ex.evaluate(s, self.ctx(1.5, candidates=[tme.evidence(checks=[3, 3, 0.9, 3, 3, 3])]), tme.NOW)
        self.assertEqual(behind['byModel'][tme.QWEN]['why'], 'not ahead at every check')

    def test_the_evidence_view_carries_rho_and_home_is_not_scaled(self):
        s = tme.state()
        ctx = self.ctx(0.6)
        view = tme.decide(s, ctx, tme.NOW)['manager']['evidence']
        self.assertEqual(view['calibration']['status'], 'ok')
        self.assertAlmostEqual(view['calibration']['rho'], 0.6)
        home = view['rows'][0]
        self.assertEqual((home['model'], home['usdPerHour']), (GEMMA, tme.HOME_RATE))
        self.assertIsNone(tme.decide(s, tme.context(), tme.NOW)['manager']['evidence']['calibration'])


class NemotronReplayTests(tm.Harness):
    """The manager's real path (Optimizer, ExcursionData, NetworkEvidence, PayCalibration reading
    this Mac's history), as in test_manager_excursions' Sep 9 replay. Andrew's M5 Pro 48 GB holds
    gemma (~$0.108 per ready hour). On each of the last four days this Mac also served a
    Nemotron-like model for half an hour, paying ~$0.038/h at the pressure gemma paid $0.108/h:
    a thin history pulled toward gemma's level, so on the days after, the curve predicted ~1.55x
    what it paid (on Andrew's Mac, Sep 11-30: +58%). Its jobs paid list price, so its $/request is
    calibrated and the public bound is tight. Now public data shows it paying 2.4x gemma for
    hours (public ten-minute checks, network_cells10m, as excursions.py reads since Oct 6). With R3
    its factor is still measured (~0.65), but the one rule's peer evidence (Macs like this one) is
    not scaled by it (Oct 6 review: the class's level is already in the peer ratio). The lane that
    moved on it went with the home model (1.66)."""

    CELL = 'M5 Pro|48'
    RATIO = 2.4
    JOB = 106  # micro-USD: list price x the network's tokens for both models

    def setUp(self):
        super().setUp()
        self.o.local = [
            {'id': m, 'estimated_memory_gb': gb, 'size_bytes': 1, 'template_render_ok': True}
            for m, gb in ((GEMMA, 15.6), (NEMO, 18.0))
        ]
        self.o.catalog = [{'id': m, 'active': True, 'min_ram_gb': 36} for m in (GEMMA, NEMO)]
        self.o.read_options.return_value = (GEMMA, tm.OPTIONS, {})
        self.o.raw.update(
            advertised_models=[GEMMA],
            current_model=GEMMA,
            warm_models=[GEMMA],
            version='0.9.10',
            lifecycle={'outcome': 'serving', 'remaining': 0},
            capacity={'total_memory_gb': 48, 'gpu_memory_active_gb': 17, 'gpu_memory_cache_gb': 0},
            stats={'requests_served': 7946, 'tokens_generated': 900000},
        )
        self.o.live['provider'].update(model=GEMMA, memoryGB=17)
        self.o.live['hardware'].update(memoryTotalGB=48, memoryAvailableGB=24)
        self.o.state.update(expectedModel=GEMMA, models=[GEMMA, NEMO], lastSwitchAt=self.now - 86400)
        self.o.state['manager'] = {
            'home': {'model': GEMMA, 'source': 'history', 'at': self.now - 90000}
        }
        self.o.read_state.return_value = copy.deepcopy(self.o.raw)
        self.o.warmup = {
            'session': session_key(self.o.raw),
            'model': GEMMA,
            'status': 'ready',
            'verifiedAt': self.now - 1,
        }
        self.o.verify_local_target = Mock()
        self.o.tracking = Mock(return_value={'counting': True})
        del self.o.tick_demand  # the real demand tick, confirmation and switch path
        self.commands = []
        self.o.command = Mock(side_effect=self.started)
        # The Manager's change of models is `darkbloom switch` on this provider (1.64): the replay
        # records the move the same way.
        self.o.command_switch = Mock(
            side_effect=lambda models, options, environment, note, target=None: self.started(
                note, options, environment
            )
        )
        self.o.verify_started = Mock(return_value=True)
        self.o.demand_auto.evaluate = Mock(side_effect=self.legacy)
        # Own home $/h for the excursions (72 h at $0.108), as in the Sep 9 replay.
        self.o.demand_auto.evidence = Mock(
            return_value=({GEMMA: {'minutes': tm.minutes(0.108, 72, self.now), 'seconds': 72 * 3600}}, {})
        )
        self.ne = NetworkEvidence(
            self.h, lambda: {'p'}, lambda: {'chip': 'Apple M5 Pro', 'memoryTotalGB': 48.0}
        )
        self.ne.set_pricing(
            {
                **PRICING,
                'prices': PRICING['prices']
                + [{'model': NEMO, 'input_price': 42000, 'output_price': 220000}],
            }
        )
        self.o.network_evidence = self.ne
        self.device = self.live['device']
        self.o.store.identity(self.device, 'p')
        self.h.cache('account', 'acct')
        self.credit = 0
        midnight = pc.local_day(self.now)
        with self.h.lock:
            self.h.db.execute(
                'INSERT INTO opt_coverage VALUES(?,?,?)', ('acct', self.now - 40 * DAY, self.now + DAY)
            )
            for back in range(4, 0, -1):
                day = datetime.fromtimestamp(midnight - back * DAY + 12 * 3600)
                self.serve(GEMMA, day.replace(hour=8).timestamp(), 120, jobs=17)  # $0.108/h
                self.serve(NEMO, day.replace(hour=15).timestamp(), 30, jobs=6)  # $0.038/h
            self.h.db.commit()
        # Public evidence, hourly per cell: Nemotron boxes earn 2.4x dedicated gemma, for hours.
        hour0 = int(self.now // 3600) * 3600
        for hour in range(hour0 - 80 * 3600, hour0 + 6 * 3600, 3600):
            self.put(hour, GEMMA, 300.0, providers=8)
            self.put(hour, NEMO, 300.0 * self.RATIO, providers=6)
            self.put(hour, '*', 100000.0, providers=500, dedicated=0, prompt=2000.0)
        # The same in the ten-minute checks the one rule reads: 6 other Macs at 2.4x gemma's pay.
        base = self.ne.estimate(GEMMA, self.CELL, hours=72, now=self.now, basis='list')['usd_per_h']
        slot = int(self.now // 600) * 600
        tme.cells10m(
            self.h,
            {at: {GEMMA: (9, base), NEMO: (6, base * self.RATIO)} for at in range(slot - 2 * 3600, slot + 6 * 3600, 600)},
            self.CELL,
        )  # fmt: skip

    def serve(self, model, start, minutes, jobs):
        """This Mac ready on `model` with `jobs` paid jobs a minute at list price (pressure 0.5)."""
        for k in range(minutes):
            at = int(start) + k * 60
            self.h.db.execute(
                'INSERT OR REPLACE INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('acct', self.device, at, model, 60, jobs, 600, 40),
            )
            for offset in (5, 35):
                self.h.db.execute(
                    'INSERT OR REPLACE INTO opt_network VALUES(?,?,?,?,?,?)',
                    (at + offset, model, 5, 0, 10, 10),
                )
            for j in range(jobs):
                self.credit += 1
                self.h.db.execute(
                    'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                    ('acct', 50_000_000 + self.credit, 'p', at + 1 + j, model, self.JOB, 100),
                )

    def put(self, hour, model, mean, providers, dedicated=1, prompt=None):
        cell = '*' if model == '*' else self.CELL
        with self.h.lock:
            self.h.db.execute(
                'INSERT OR REPLACE INTO network_cell_rates VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (hour, cell, model, dedicated, providers, 12, providers * 12, mean, mean, 20.0, 0.0, prompt, 100.0),
            )
            self.h.db.commit()

    def legacy(self, account, device, rows, current, raw, rules, now, *args, **kwargs):
        d = tme.base_view()
        d.update(at=now, currentModel=current, policy=rules, target=None, kind=None)
        return d

    def started(self, target, options, environment):
        self.commands.append((target, self.o.state.get('pending', {}).get('at')))
        self.o.read_options.return_value = (target, tm.OPTIONS, {})
        self.o.raw.update(
            advertised_models=[target],
            current_model=target,
            warm_models=[],
            started_at=self.o.raw['written_at'] - 1,
            pid=self.o.raw['pid'] + 1,
            stats={'requests_served': 0, 'tokens_generated': 0},
        )
        self.o.live['provider']['model'] = target
        self.o.identity_session = (self.o.raw['started_at'], self.o.raw['pid'])

    def nemotron_row(self):
        view = self.o.last_demand_decision['manager']
        return {r['model']: r for r in view['evidence']['rows']}[NEMO], view

    def test_its_estimate_ran_about_one_and_a_half_times_too_high_here(self):
        cal = self.o.pay_calibration.current('acct', self.device, GEMMA, self.now)
        nemo = cal['models'][NEMO]
        self.assertAlmostEqual(nemo['hours'], 1.5)  # days 2-4: day 1 had no curve before it
        self.assertAlmostEqual(1 / nemo['ratio'], 1.55, delta=0.1)
        self.assertAlmostEqual(cal['rho'], nemo['ratio'])  # the only model besides home
        self.assertAlmostEqual(nemo['factor'], nemo['ratio'])
        self.assertEqual(cal['models'][GEMMA]['factor'], 1.0)
        # The public evidence alone is strong and calibrated: no lesson, no trial margin needed.
        wide = self.ne.relative(NEMO, GEMMA, hours=2, now=self.now, basis='list')
        self.assertTrue(wide['calibrated'])
        self.assertAlmostEqual(wide['ratio'], self.RATIO, places=3)
        self.assertGreater(wide['low'], 1.5)

    def test_with_r3_peer_evidence_is_not_scaled_again(self):
        # The evidence lane that moved on it went with the home model (1.66); the Manager card's
        # evidence rows still show it, unscaled.
        factor = self.o.pay_calibration.current('acct', self.device, GEMMA, self.now)['models'][NEMO]['factor']
        self.assertLess(factor, 0.75)  # still measured: it would have asked ~2.6x on top
        self.at(0)
        row, view = self.nemotron_row()
        self.assertEqual((row['why'], row['calibration'], row['source']), (None, 1.0, 'cell'))
        self.assertAlmostEqual(row['usdPerHour'], 0.108 * self.RATIO * 6 / 7, places=3)
        self.assertAlmostEqual(row['ratio'], self.RATIO, places=2)  # the public ratio as it is
        self.assertEqual((row['ahead'], row['needed']), (6, 6))
        self.assertAlmostEqual(view['evidence']['calibration']['rho'], factor, places=3)


class RecentRatioTests(unittest.TestCase):
    """1.63.1 (Andrew, Oct 23): what this Mac was paid over the last 3 hours against what its
    estimate said scales the estimates that mean "now", and only downward."""

    def setUp(self):
        self.evidence, self.network = {}, {}
        days_of(self.evidence, self.network, HOME, -12, -1, 4, 0.10, pressure=0.4)

    def today(self, usd_per_hour, start_hour=15, minutes=150, model=HOME):
        run(self.evidence, self.network, model, MIDNIGHT + start_hour * 3600, minutes, usd_per_hour, pressure=0.4)

    def ratio(self):
        return pc.calibration(self.evidence, self.network, NOW, HOME)['recent']

    def test_a_usual_evening_reads_one(self):
        self.today(0.10)
        r = self.ratio()
        self.assertAlmostEqual(r['raw'], 1.0, delta=0.1)
        self.assertLessEqual(r['ratio'], 1.0)
        self.assertGreater(r['ratio'], 0.9)

    def test_a_night_of_tiny_jobs_reads_the_fraction_it_paid(self):
        # Oct 22: the same load paid about a fifth of the curve for hours.
        self.today(0.02)
        r = self.ratio()
        self.assertAlmostEqual(r['raw'], 0.2, delta=0.04)
        self.assertEqual(r['ratio'], r['raw'])
        self.assertGreaterEqual(r['hours'], pc.RECENT_MIN_HOURS)

    def test_it_only_lowers_estimates(self):
        self.today(0.40)
        r = self.ratio()
        self.assertGreater(r['raw'], 2.0)
        self.assertEqual(r['ratio'], pc.RECENT_MAX)
        self.assertEqual(pc.RECENT_MAX, 1.0)
        # The rings may rise (to 1.5); the switch rules read 'ratio' and never see it.
        self.assertEqual(r['ring'], pc.RING_MAX)
        self.assertEqual(pc.RING_MAX, 1.5)

    def test_the_ring_ratio_follows_the_raw_ratio_between_the_floor_and_1_5(self):
        self.today(0.02)
        r = self.ratio()
        self.assertEqual(r['ring'], r['raw'])

    def test_the_ring_ratio_has_the_same_floor_and_the_helper_reads_it(self):
        self.today(0.0001)
        self.assertEqual(self.ratio()['ring'], pc.RECENT_MIN)
        cal = {'status': 'ok', 'recent': {'ratio': 1.0, 'ring': 1.3}}
        self.assertEqual(pc.ring_ratio(cal), 1.3)
        self.assertEqual(pc.recent_ratio(cal), 1.0)
        self.assertEqual(pc.ring_ratio({'status': 'ok', 'recent': {'ring': 9}}), pc.RING_MAX)
        self.assertEqual(pc.ring_ratio({'status': 'ok', 'recent': {'ring': 0.0}}), pc.RECENT_MIN)
        for bad in (None, {}, {'status': 'error', 'recent': {'ring': 0.2}}, {'status': 'ok'}, {'status': 'ok', 'recent': {'ring': 'x'}}):
            self.assertEqual(pc.ring_ratio(bad), 1.0)

    def test_it_never_goes_under_the_floor(self):
        self.today(0.0001)
        r = self.ratio()
        self.assertLess(r['raw'], 0.1)
        self.assertEqual(r['ratio'], pc.RECENT_MIN)

    def test_under_an_hour_of_recent_pay_says_nothing(self):
        self.today(0.02, start_hour=17, minutes=45)  # 45 minutes: one steady half-hour only
        self.assertIsNone(self.ratio())
        self.assertEqual(pc.recent_ratio(pc.calibration(self.evidence, self.network, NOW, HOME)), 1.0)

    def test_pay_older_than_three_hours_is_forgotten(self):
        self.today(0.02, start_hour=8, minutes=180)  # 08:00 to 11:00, long before 15:00
        self.assertIsNone(self.ratio())

    def test_every_model_counts_with_the_factor_its_estimate_carries(self):
        pooled = {
            HOME: {**scored(0, 0, 0), 'recent': [[NOW - 3600, 0.5, 1.0, 1.0]]},
            'b': {**scored(1.0, 1.0, 10.0), 'recent': [[NOW - 1800, 0.5, 1.0, 1.0]]},
        }
        r = pc.recent(pooled, lambda m: 1.0 if m == HOME else 0.5, NOW)
        self.assertAlmostEqual(r['raw'], 1.0 / (1.0 + 0.5))
        self.assertEqual(r['periods'], 2)

    def test_the_view_and_the_factor_helper(self):
        self.today(0.02)
        cal = pc.calibration(self.evidence, self.network, NOW, HOME)
        self.assertEqual(pc.view(cal)['recent']['ratio'], round(cal['recent']['ratio'], 4))
        self.assertEqual(pc.recent_ratio(cal), cal['recent']['ratio'])
        for bad in (None, {}, {'status': 'error', 'recent': {'ratio': 0.2}}, {'status': 'ok'}, {'status': 'ok', 'recent': {'ratio': 'x'}}):
            self.assertEqual(pc.recent_ratio(bad), 1.0)
        self.assertEqual(pc.recent_ratio({'status': 'ok', 'recent': {'ratio': 7}}), 1.0)
        self.assertEqual(pc.recent_ratio({'status': 'ok', 'recent': {'ratio': 0.0}}), pc.RECENT_MIN)

    def test_scores_keep_only_the_recent_half_hours(self):
        self.today(0.02, start_hour=15, minutes=150)
        run(self.evidence, self.network, HOME, MIDNIGHT + 8 * 3600, 90, 0.10, pressure=0.4)
        s = pc.scores(self.evidence, self.network, NOW)[HOME]
        self.assertTrue(s['recent'])
        self.assertTrue(all(at >= NOW - pc.RECENT_SPAN for at, *_ in s['recent']))
        self.assertGreater(s['periods'], len(s['recent']))


class ReplayOct22Tests(unittest.TestCase):
    """The night of Oct 22 on Andrew's Mac (hourly paid dollars from history.sqlite3, Gemma at
    about load 0.35 all night): the recent ratio follows the dip down within a couple of hours,
    and the figure a ring would show lands within about twice of what the Mac was paid, not 15x."""

    # (local hour, day, warm minutes, dollars paid that hour)
    NIGHT = (
        (20, 22, 26, 0.0341),
        (21, 22, 59, 0.0655),
        (22, 22, 60, 0.0081),
        (23, 22, 60, 0.0021),
        (0, 23, 58, 0.0003),
        (1, 23, 60, 0.0056),
        (2, 23, 33, 0.0025),
    )

    def setUp(self):
        self.evidence, self.network = {}, {}
        base = int(datetime(2026, 10, 22).timestamp())
        for k in range(1, 13):
            run(self.evidence, self.network, HOME, base - k * DAY + 8 * 3600, 240, 0.075, pressure=0.35)
        for hour, day, minutes, usd in self.NIGHT:
            start = int(datetime(2026, 10, day, hour).timestamp())
            run(self.evidence, self.network, HOME, start, minutes, usd / (minutes / 60), pressure=0.35)

    def at(self, day, hour, minute=0):
        cal = pc.calibration(self.evidence, self.network, int(datetime(2026, 10, day, hour, minute).timestamp()), HOME)
        return cal['recent']

    def test_the_ratio_follows_the_dip_down(self):
        self.assertIsNone(self.at(22, 21, 30))  # under an hour of the evening yet: it says nothing
        ratios = [self.at(22, 22, 30)['ratio'], self.at(22, 23, 30)['ratio'], self.at(23, 0, 30)['ratio'], self.at(23, 1, 30)['ratio']]
        self.assertTrue(0.6 < ratios[0] < 0.85, ratios)
        self.assertTrue(0.3 < ratios[1] < 0.5, ratios)
        self.assertTrue(0.12 < ratios[2] < 0.28, ratios)
        self.assertEqual(ratios[3], pc.RECENT_MIN)
        self.assertEqual(ratios, sorted(ratios, reverse=True))

    def test_a_ring_lands_near_what_the_mac_was_paid(self):
        recent = self.at(23, 1, 30)
        curve_says = 0.0885  # the Manager's home price that night, load 0.39
        paid = 0.0056  # 01Z
        self.assertGreater(curve_says / paid, 10)  # the mismatch Andrew saw
        self.assertLess(curve_says * recent['ratio'] / paid, 2.0)
        self.assertGreater(recent['raw'], 0)


if __name__ == '__main__':
    unittest.main()
