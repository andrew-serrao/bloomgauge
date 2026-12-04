"""Pay now (1.63, pay_now.py): the number the page graphs. Standard (switch_rules.pay_signal, the
rule that decided on it) went with the home model in 1.66; its tests went with it.

- Pricing: this Mac's own curve once it has steady half-hours, else the class row at the load;
  a model priced from Macs like yours is scaled by how this Mac's own pay compares at home.
- The test: pay ahead of home by the switch's cost over 2 hours plus $0.01 plus 40% of home's pay,
  held for the rule's minutes; where home pays well that is about 1.4x, where it pays little the
  cost decides.
- Standard decides on it (Custom still on load points); the trip is recorded with the numbers; it
  goes home when pay is no longer ahead; no estimate says so instead of arming.
- Small-request waves (1.64, wave_check): with the serving model in a wave on this Mac's class and
  the Mac paid under its estimate, another model is priced at its own level, not the shortfall.

Test data only: no history, no Darkbloom.
"""

import unittest

import manager
import pay_now as pn
import test_manager_excursions as tx
from test_switch_rules import GEMMA, Q38, NOW

CELL = tx.CELL
# Bins: 0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2. Home sits at 0.2 (bin 1), Q38 at 1.2 (bin 5).
HOME_BIN, MODEL_BIN = 1, 5


def table(home_usd, model_usd):
    def row(at, usd):
        bins = [None] * 8
        bins[at] = usd
        return {'usd': bins}

    return {CELL: {'models': {'gemma': row(HOME_BIN, home_usd), 'qwen3.8': row(MODEL_BIN, model_usd)}}}


def estimate(usd, tier='own', **kw):
    """One expected_pay estimate (own and class carry x/÷3 around it, network x/÷4)."""
    spread = 4 if tier == 'network' else 3
    return {
        'usdPerHour': usd, 'low': usd / spread, 'high': usd * spread, 'tier': tier,
        'switchable': tier != 'network', **kw,
    }  # fmt: skip


class PricingTests(unittest.TestCase):
    def test_class_pay_reads_the_bin_at_the_load_and_nothing_without_one(self):
        t = table(0.03, 0.09)
        self.assertEqual(pn.class_pay(t, CELL, GEMMA, 0.2), 0.03)
        self.assertEqual(pn.class_pay(t, CELL, GEMMA, 0.19), 0.03)  # inside bin 1 (0.1 to 0.25)
        self.assertIsNone(pn.class_pay(t, CELL, GEMMA, 0.6))  # a bin with no figure
        self.assertIsNone(pn.class_pay(t, 'M1|8', GEMMA, 0.2))  # another class
        self.assertIsNone(pn.class_pay(t, CELL, GEMMA, -1))

    def test_a_class_row_needs_twelve_windows_in_the_bin(self):
        zones = {
            'classes': {
                CELL: {
                    'models': {GEMMA: [[20, 0.01]] * 8, Q38: [[11, 0.2]] + [[20, 0.05]] * 7},
                    'typical': 0.05,
                    'typicalWindows': 600,
                    'methods': {},
                }
            }
        }
        t = pn.class_table(zones)
        self.assertEqual(pn.class_pay(t, CELL, GEMMA, 0.05), 0.01)
        self.assertIsNone(pn.class_pay(t, CELL, Q38, 0.05))  # 11 windows: not enough
        self.assertEqual(pn.class_pay(t, CELL, Q38, 0.3), 0.05)

    def test_a_model_priced_from_the_class_is_scaled_by_homes_own_pay_over_the_classs(self):
        cal = {
            'status': 'ok',
            'home': GEMMA,
            'curves': {GEMMA: {'level': 0.06, 'exponent': 1.0, 'periods': 20, 'hours': 100}},
        }
        own_home = pn.own_pay(cal, GEMMA, 0.2)
        self.assertGreater(own_home, 0)
        t = table(own_home / 2, 0.04)  # this Mac earns twice the class at home
        pair = pn.compare(GEMMA, 0.2, Q38, 1.2, cal, t, CELL)
        self.assertEqual(pair['basis'], 'class')
        self.assertAlmostEqual(pair['home'], own_home)
        self.assertAlmostEqual(pair['model'], 0.08)  # 0.04 x 2

    def test_the_scale_is_held_to_what_r3_trusts(self):
        cal = {'status': 'ok', 'home': GEMMA, 'curves': {GEMMA: {'level': 1.0, 'exponent': 1.0, 'periods': 20}}}
        t = table(0.001, 0.04)  # own pay would be a huge multiple of the class's
        pair = pn.compare(GEMMA, 0.2, Q38, 1.2, cal, t, CELL)
        self.assertAlmostEqual(pair['model'], 0.04 * pn.SCALE_MAX)

    def test_a_curve_with_too_few_half_hours_is_not_an_own_estimate(self):
        cal = {'status': 'ok', 'home': GEMMA, 'curves': {Q38: {'level': 0.06, 'exponent': 1.0, 'periods': 7}}}
        self.assertIsNone(pn.own_pay(cal, Q38, 1.0))
        cal['curves'][Q38]['periods'] = 8
        self.assertGreater(pn.own_pay(cal, Q38, 1.0), 0)

    def test_two_own_curves_compare_directly(self):
        cal = {
            'status': 'ok',
            'home': GEMMA,
            'curves': {
                GEMMA: {'level': 0.06, 'exponent': 1.0, 'periods': 20},
                Q38: {'level': 0.2, 'exponent': 1.0, 'periods': 20},
            },
        }
        pair = pn.compare(GEMMA, 0.2, Q38, 1.2, cal, {}, None)
        self.assertEqual(pair['basis'], 'own')
        self.assertGreater(pair['model'], pair['home'])

    def test_a_quiet_market_scales_both_prices_by_the_recent_ratio(self):
        cal = {
            'status': 'ok',
            'home': GEMMA,
            'curves': {
                GEMMA: {'level': 0.06, 'exponent': 1.0, 'periods': 20},
                Q38: {'level': 0.2, 'exponent': 1.0, 'periods': 20},
            },
        }
        usual = pn.compare(GEMMA, 0.2, Q38, 1.2, cal, {}, None)
        self.assertNotIn('ratio', usual)  # nothing recent to say: the pair stands as it was
        quiet = pn.compare(GEMMA, 0.2, Q38, 1.2, {**cal, 'recent': {'ratio': 0.2}}, {}, None)
        self.assertAlmostEqual(quiet['home'], usual['home'] * 0.2)
        self.assertAlmostEqual(quiet['model'], usual['model'] * 0.2)
        self.assertEqual((quiet['ratio'], quiet['basis']), (0.2, 'own'))
        busy = pn.compare(GEMMA, 0.2, Q38, 1.2, {**cal, 'recent': {'ratio': 3.0}}, {}, None)
        self.assertEqual(busy, usual)  # never raised

    def test_the_class_path_and_the_bound_scale_the_same_way(self):
        t = table(0.04, 0.10)
        cal = {'status': 'ok', 'home': GEMMA, 'recent': {'ratio': 0.5}}
        pair = pn.compare(GEMMA, 0.2, Q38, 1.2, cal, t, CELL, bound=True)
        self.assertEqual(pair['basis'], 'class')
        self.assertAlmostEqual(pair['home'], 0.02)
        self.assertAlmostEqual(pair['model'], 0.05)

    def test_a_candidate_curve_far_above_the_class_is_capped_when_a_switch_is_weighed(self):
        # Oct 20: GPT-OSS read 8 cents an hour on a curve from a few hours, where Macs like this one
        # earned under 2. A switch to it may not claim more than SCALE_MAX times the class.
        cal = {
            'status': 'ok',
            'home': GEMMA,
            'curves': {
                GEMMA: {'level': 0.06, 'exponent': 1.0, 'periods': 20},
                Q38: {'level': 0.2, 'exponent': 1.0, 'periods': 20},
            },
        }
        t = table(0.02, 0.04)
        free = pn.compare(GEMMA, 0.2, Q38, 1.2, cal, t, CELL)
        held = pn.compare(GEMMA, 0.2, Q38, 1.2, cal, t, CELL, bound=True)
        self.assertGreater(free['model'], 0.2)
        self.assertNotIn('capped', free)  # a model being served is priced on its own earnings
        self.assertAlmostEqual(held['model'], 0.04 * pn.SCALE_MAX)
        self.assertTrue(held['capped'])
        self.assertEqual((held['basis'], held['home']), ('own', free['home']))  # home never capped
        # Under the cap, or with no class bin, nothing changes.
        near = pn.compare(GEMMA, 0.2, Q38, 1.2, cal, table(0.02, 0.2), CELL, bound=True)
        self.assertAlmostEqual(near['model'], free['model'])
        self.assertNotIn('capped', near)
        # No class data to corroborate the curve: no comparison, so nothing to act on.
        self.assertIsNone(pn.compare(GEMMA, 0.2, Q38, 1.2, cal, {}, None, bound=True))

    def test_without_a_pair_on_one_footing_there_is_no_comparison(self):
        self.assertIsNone(pn.compare(GEMMA, 0.2, Q38, 1.2, None, {}, CELL))
        half = {CELL: {'models': {'gemma': {'usd': [None, 0.02] + [None] * 6}}}}
        self.assertIsNone(pn.compare(GEMMA, 0.2, Q38, 1.2, None, half, CELL))

    def test_the_allowance_is_a_share_of_homes_pay(self):
        self.assertAlmostEqual(pn.allowance(0.08), 0.032)
        self.assertAlmostEqual(pn.allowance(0.08, 0.25), 0.02)
        self.assertEqual(pn.allowance(None), 0.0)
        self.assertEqual(pn.allowance(0), 0.0)
        self.assertEqual(pn.allowance(0.08, None), 0.0)

    def test_the_share_is_measured_on_this_mac_only_for_a_pair_priced_on_its_own_curves(self):
        cal = {'status': 'ok', 'margin': {'share': 0.27, 'measured': 0.25, 'hours': 40.0, 'blocks': 20}}
        self.assertEqual(pn.margin_share({'basis': 'own'}, cal), (0.27, 'measured'))
        # Macs like yours price the pair: this Mac's own error says nothing about that estimate.
        self.assertEqual(pn.margin_share({'basis': 'class'}, cal), (pn.NOISE_SHARE, 'default'))
        # Nothing scored yet (blocks 0), no calibration or an unusable one: the default.
        none = {'status': 'ok', 'margin': {'share': 0.4, 'measured': None, 'hours': 0.0, 'blocks': 0}}
        for c in (none, None, {'status': 'error', 'margin': cal['margin']}, {'status': 'ok'}):
            self.assertEqual(pn.margin_share({'basis': 'own'}, c), (pn.NOISE_SHARE, 'default'))
        self.assertEqual(pn.NOISE_SHARE, 0.4)


def wave(**factors):
    """A wave_check.waves result: {model: factor} for models in a wave."""
    return {'at': NOW, 'models': {m: {'on': True, 'factor': f} for m, f in factors.items()}}


class WaveTests(unittest.TestCase):
    CAL = {
        'status': 'ok',
        'home': GEMMA,
        'recent': {'ratio': 0.2},
        'curves': {
            GEMMA: {'level': 0.06, 'exponent': 1.0, 'periods': 20},
            Q38: {'level': 0.2, 'exponent': 1.0, 'periods': 20},
        },
    }

    def test_with_home_in_a_wave_the_other_model_keeps_its_own_price(self):
        usual = pn.compare(GEMMA, 0.2, Q38, 1.2, {**self.CAL, 'recent': None}, {}, None)
        pair = pn.compare(GEMMA, 0.2, Q38, 1.2, self.CAL, {}, None, waves=wave(**{GEMMA: 0.1}), serving=GEMMA)
        self.assertAlmostEqual(pair['home'], usual['home'] * 0.1)  # its wave, under the ratio
        self.assertAlmostEqual(pair['model'], usual['model'])
        self.assertEqual(pair['ratio'], 0.2)
        self.assertEqual(pair['wave'], {'serving': GEMMA, 'own': 0.1, 'other': 1.0})

    def test_a_home_in_a_wave_is_priced_at_its_wave_even_before_this_mac_measures_it(self):
        # Just back on Gemma: the Mac's last hours were on another model and paid in full.
        usual = pn.compare(GEMMA, 0.2, Q38, 1.2, {**self.CAL, 'recent': None}, {}, None)
        pair = pn.compare(GEMMA, 0.2, Q38, 1.2, {**self.CAL, 'recent': None}, {}, None, waves=wave(**{GEMMA: 0.05}), serving=GEMMA)
        self.assertAlmostEqual(pair['home'], usual['home'] * 0.05)
        self.assertAlmostEqual(pair['model'], usual['model'])
        self.assertNotIn('ratio', pair)
        self.assertEqual(pair['wave'], {'serving': GEMMA, 'own': 0.05, 'other': 1.0})
        # This Mac paid even less than the wave says: its own pay stands.
        low = pn.compare(GEMMA, 0.2, Q38, 1.2, {**self.CAL, 'recent': {'ratio': 0.1}}, {}, None, waves=wave(**{GEMMA: 0.4}), serving=GEMMA)
        self.assertAlmostEqual(low['home'], usual['home'] * 0.1)

    def test_without_a_wave_the_pair_is_as_before(self):
        before = pn.compare(GEMMA, 0.2, Q38, 1.2, self.CAL, {}, None)
        for w in (None, {}, {'models': {}}, wave(**{'other-model': 0.1})):
            self.assertEqual(pn.compare(GEMMA, 0.2, Q38, 1.2, self.CAL, {}, None, waves=w, serving=GEMMA), before)
        # Nothing said about which model serves: as before too.
        self.assertEqual(pn.compare(GEMMA, 0.2, Q38, 1.2, self.CAL, {}, None, waves=wave(**{GEMMA: 0.1})), before)

    def test_a_candidate_in_a_wave_is_priced_no_higher_than_its_wave(self):
        usual = pn.compare(GEMMA, 0.2, Q38, 1.2, {**self.CAL, 'recent': None}, {}, None)
        cal = {**self.CAL, 'recent': {'ratio': 0.5}}
        pair = pn.compare(GEMMA, 0.2, Q38, 1.2, cal, {}, None, waves=wave(**{Q38: 0.1}), serving=GEMMA)
        self.assertAlmostEqual(pair['home'], usual['home'] * 0.5)
        self.assertAlmostEqual(pair['model'], usual['model'] * 0.1)
        self.assertEqual(pair['wave'], {'serving': GEMMA, 'own': 0.5, 'other': 0.1})
        # A Mac paid as estimated: the candidate's wave still lowers it, home stands.
        paid = pn.compare(GEMMA, 0.2, Q38, 1.2, {**self.CAL, 'recent': None}, {}, None, waves=wave(**{Q38: 0.1}), serving=GEMMA)
        self.assertAlmostEqual(paid['home'], usual['home'])
        self.assertAlmostEqual(paid['model'], usual['model'] * 0.1)
        self.assertNotIn('ratio', paid)

class WaveHomeTests(unittest.TestCase):
    """Oct 24 04:19Z: after a restart the Mac served another model and the Manager moved it back
    to Gemma, home, in a wave (14 tokens out a request against a usual 112). The decision replays
    went with Standard (1.66); the hold's own rule stays."""

    def test_a_pinned_home_is_returned_to_whatever_its_wave(self):
        home = {'model': GEMMA, 'source': 'manual'}
        ctx = {'waves': wave(**{GEMMA: 0.05})}  # ManagerControl.decide reads them (network_view)
        self.assertIsNone(manager.wave_hold(ctx, home, Q38))
        self.assertIsNotNone(manager.wave_hold(ctx, {'model': GEMMA, 'source': 'recommended'}, Q38))
        self.assertIsNone(manager.wave_hold(ctx, {'model': GEMMA, 'source': 'recommended'}, None))
        self.assertIsNone(manager.wave_hold({}, {'model': GEMMA, 'source': 'recommended'}, Q38))

class SourceTests(unittest.TestCase):
    """expected_source.gather: one snapshot for every reader (the guard and Recommended)."""

    def setUp(self):
        import expected_source

        expected_source.reset()
        self.es = expected_source
        self.reads = []
        self.fail = False

        class Pay:
            @staticmethod
            def gather(db, account, device, models, earned, until, pricing, network):
                reads.append(list(models))
                if fail[0]:
                    raise RuntimeError('busy')
                return {m: estimate(0.01 * (len(reads))) for m in models}

        reads, fail = self.reads, [False]
        self.failing = fail

        class Auto:
            @staticmethod
            def evidence(account, device, models, at):
                return {}, {}

        class O:
            demand_auto = Auto()
            store = object()
            expected_pay_inputs = staticmethod(lambda: (None, None))

        self.o = O()
        view = type('View', (), {'h': type('H', (), {'db': None})()})()
        import contextlib
        from unittest import mock

        self.patches = [
            mock.patch.object(expected_source, 'expected_pay', Pay, create=True),
            mock.patch.object(expected_source, 'read_view', lambda store: contextlib.nullcontext(view), create=True),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.es.reset()

    def test_a_second_reader_within_a_minute_gets_the_same_numbers_without_a_read(self):
        first = self.es.gather(self.o, 'a', 'd', [GEMMA, Q38], NOW)  # the guard
        again = self.es.gather(self.o, 'a', 'd', [Q38], NOW + 30)  # Recommended: a subset
        self.assertEqual(len(self.reads), 1)
        self.assertEqual(again, {Q38: first[Q38]})

    def test_a_model_the_snapshot_lacks_widens_it_for_both_readers(self):
        self.es.gather(self.o, 'a', 'd', [GEMMA], NOW)
        self.es.gather(self.o, 'a', 'd', [Q38], NOW + 10)  # reads the union
        self.assertEqual(self.reads[-1], sorted([GEMMA, Q38]))
        before = len(self.reads)
        both = self.es.gather(self.o, 'a', 'd', [GEMMA, Q38], NOW + 20)
        self.assertEqual(len(self.reads), before)  # now one snapshot holds both
        self.assertEqual(both[GEMMA], self.es.gather(self.o, 'a', 'd', [GEMMA], NOW + 25)[GEMMA])

    def test_after_a_minute_it_reads_again(self):
        self.es.gather(self.o, 'a', 'd', [GEMMA], NOW)
        self.es.gather(self.o, 'a', 'd', [GEMMA], NOW + self.es.LOOK_SECONDS + 1)
        self.assertEqual(len(self.reads), 2)

    def test_a_failed_read_gives_the_snapshot_until_it_is_stale_then_raises(self):
        first = self.es.gather(self.o, 'a', 'd', [GEMMA], NOW)
        self.failing[0] = True
        later = NOW + self.es.LOOK_SECONDS + 1
        self.assertEqual(self.es.gather(self.o, 'a', 'd', [GEMMA], later), first)
        with self.assertRaises(RuntimeError):  # a model it never held: nothing to give
            self.es.gather(self.o, 'a', 'd', [Q38], later)
        with self.assertRaises(RuntimeError):
            self.es.gather(self.o, 'a', 'd', [GEMMA], NOW + self.es.STALE_SECONDS + 1)

    def test_another_mac_or_account_never_sees_the_snapshot(self):
        self.es.gather(self.o, 'a', 'd', [GEMMA], NOW)
        self.es.gather(self.o, 'b', 'd', [GEMMA], NOW + 1)
        self.assertEqual(len(self.reads), 2)

    def test_without_the_collectors_inputs_there_is_nothing(self):
        import expected_source

        class Bare:
            pass

        self.assertIsNone(expected_source.gather(Bare(), 'a', 'd', [GEMMA], NOW))

        class Inputs(Bare):
            expected_pay_inputs = staticmethod(lambda: (None, None))

        self.assertIsNone(expected_source.gather(Inputs(), '', 'd', [GEMMA], NOW))  # no account
        self.assertIsNone(expected_source.gather(Inputs(), 'a', '', [GEMMA], NOW))  # no Mac


class RealSourceTests(unittest.TestCase):
    """expected_source.gather over the real expected_pay (Projections' #126)."""

    def test_gather_reads_this_macs_own_pay_through_expected_pay(self):
        import contextlib
        import sqlite3
        from unittest import mock

        import expected_pay
        import expected_source

        expected_source.reset()
        self.addCleanup(expected_source.reset)
        now = expected_pay.EPOCH + 6 * 3600
        minutes = [  # three warm hours at $0.06 an hour, a few hours ago
            {'at': now - 5 * 3600 + k * 60, 'usd': 0.001, 'seconds': 60, 'requests': 1}
            for k in range(180)
        ]
        view = type('View', (), {'h': type('H', (), {'db': sqlite3.connect(':memory:')})()})()
        seen = {}

        class Auto:
            def evidence(self, account, device, models, at):
                seen['models'] = list(models)
                return {GEMMA: {'minutes': minutes}}, {}

        class O:
            demand_auto = Auto()
            store = object()
            expected_pay_inputs = staticmethod(lambda: (None, None))

        with mock.patch.object(expected_source, 'read_view', lambda store: contextlib.nullcontext(view)):
            rows = expected_source.gather(O(), 'a', 'd', [GEMMA, Q38], now)
        self.assertEqual(seen['models'], sorted([GEMMA, Q38]))
        self.assertEqual(rows[GEMMA]['tier'], 'own')
        self.assertTrue(rows[GEMMA]['switchable'])
        self.assertGreater(rows[GEMMA]['usdPerHour'], 0)
        self.assertIsNone(rows[Q38])  # nothing to stand on


if __name__ == '__main__':
    unittest.main()
