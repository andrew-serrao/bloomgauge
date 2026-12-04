import math
import sqlite3
import unittest
from datetime import datetime, timezone
from unittest import mock
import expected_pay as ep
from expected_pay import EPOCH, HOUR

UNTIL = EPOCH + 30 * HOUR
PRICING = {'prices': [{'model': 'm', 'input_price': 80000, 'output_price': 130000}]}
# 100 requests an hour of 1000 prompt and 500 output tokens: $0.0145 an hour, $0.000145 a request
PER_REQUEST = (1000 * 80000 + 500 * 130000) / 1e12


def minutes(start, end, usd=0.001, seconds=60):
    return [{'at': at, 'seconds': seconds, 'usd': usd} for at in range(int(start), int(end), 60)]


def feed(rows):
    db = sqlite3.connect(':memory:')
    db.execute(
        'CREATE TABLE network_supply_demand(model TEXT,hour INTEGER,requests REAL,'
        'served REAL,input_tokens REAL,output_tokens REAL,loaded REAL,PRIMARY KEY(model,hour))'
    )
    db.executemany(
        'INSERT INTO network_supply_demand(model,hour,requests,served,input_tokens,output_tokens,'
        'loaded) VALUES (?,?,?,?,?,?,?)',
        rows,
    )
    return db


def hours_of(model, prompt=1000, served=100, loaded=10, count=2):
    return [
        (model, UNTIL - k * HOUR, served, served, served * prompt, served * 500, loaded)
        for k in range(count, 0, -1)
    ]


def view(req=(20, 30), usd=(None, None), ct=None):
    entry = {'id': 'm', 'fits': True, 'reqH': list(req), 'usdH': list(usd)}
    if ct is not None:
        entry['ctReq'] = list(ct)
    return {'start': UNTIL - len(req) * HOUR, 'models': [entry]}


class OwnTierTests(unittest.TestCase):
    def test_under_an_hour_warm_is_no_estimate(self):
        self.assertIsNone(ep.own_tier(minutes(UNTIL - 3000, UNTIL), UNTIL))

    def test_the_running_model_is_its_last_hour(self):
        # Andrew, Oct 29: the model running now is priced at what its last hour paid.
        rows = minutes(UNTIL - HOUR, UNTIL, 0.0005) + minutes(
            UNTIL - 12 * HOUR, UNTIL - HOUR, 0.002
        )
        r = ep.own_tier(rows, UNTIL)
        self.assertAlmostEqual(r['usdPerHour'], 0.03)
        self.assertAlmostEqual(r['basis']['lastHour'], 0.03)
        self.assertAlmostEqual(r['basis']['lastDay'], (0.03 + 11 * 0.12) / 12)

    def test_geometric_mean_of_the_last_3_and_24_hours_when_not_running(self):
        # 20 warm minutes in the last hour: under LAST_HOUR_MIN_WARM, so the 3 h + 24 h mean.
        rows = minutes(UNTIL - 3 * HOUR, UNTIL - 2400, 0.002) + minutes(
            UNTIL - 12 * HOUR, UNTIL - 9 * HOUR, 0.0005
        )
        r = ep.own_tier(rows, UNTIL)
        self.assertIsNone(r['basis']['lastHour'])
        self.assertAlmostEqual(r['usdPerHour'], math.sqrt(0.12 * (0.28 + 0.09) / (320 / 60)))
        self.assertEqual(r['tier'], 'own')
        self.assertTrue(r['switchable'])
        # Hours -11, -10, -3 and -2 each had an hour warm in the day before them: scored (-1 has
        # under half an hour warm).
        low, high, scored = ep.band_of(ep.past_ratios(rows, UNTIL))
        self.assertEqual(r['scored'], scored)
        self.assertEqual(scored, 4)
        self.assertAlmostEqual(r['low'], r['usdPerHour'] * low)
        self.assertEqual(r['mid'], r['usdPerHour'])
        self.assertAlmostEqual(r['high'], r['usdPerHour'] * high)
        self.assertEqual(r['basis']['warmHours'], 5.33)
        self.assertEqual(r['basis']['windowMinutes'], 1440)
        self.assertEqual(r['asOf'], UNTIL - 2400)

    def test_only_the_day_when_the_last_3_hours_were_not_warm(self):
        r = ep.own_tier(minutes(UNTIL - 12 * HOUR, UNTIL - 10 * HOUR), UNTIL)
        self.assertAlmostEqual(r['usdPerHour'], 0.06)
        self.assertIsNone(r['basis']['lastThreeHours'])

    def test_pay_before_the_epoch_never_counts(self):
        until = EPOCH + 2 * HOUR
        rows = minutes(EPOCH - 6 * HOUR, EPOCH, 0.1) + minutes(EPOCH, until)
        r = ep.own_tier(rows, until)
        self.assertAlmostEqual(r['usdPerHour'], 0.06)
        self.assertEqual(r['basis']['windowMinutes'], 120)

    def test_idle_is_zero_and_a_jump_is_only_labelled(self):
        self.assertEqual(ep.own_tier(minutes(UNTIL - 2 * HOUR, UNTIL, 0), UNTIL)['usdPerHour'], 0)
        rows = minutes(UNTIL - 3 * HOUR, UNTIL, 0.01) + minutes(
            UNTIL - 20 * HOUR, UNTIL - 3 * HOUR, 0.0001
        )
        r = ep.own_tier(rows, UNTIL)
        self.assertEqual(r['change'], 'up')
        self.assertLess(r['usdPerHour'], r['basis']['lastThreeHours'])
        self.assertGreater(r['usdPerHour'], r['basis']['lastDay'])

    def test_long_plans_get_a_narrower_range(self):
        r = ep.own_tier(minutes(UNTIL - 2 * HOUR, UNTIL), UNTIL, horizon=6 * HOUR)
        self.assertAlmostEqual(r['high'], r['usdPerHour'] * 2)
        self.assertEqual(r['scored'], 0)


class BandTests(unittest.TestCase):
    def test_no_scored_hours_is_the_prior(self):
        self.assertEqual(ep.band_of([]), (*ep.BAND_PRIOR, 0))

    def test_many_hours_hold_8_in_10_and_lean_on_their_own_spread(self):
        ratios = [0.1 * k for k in range(1, 101)]  # 0.1 .. 10
        low, high, n = ep.band_of(ratios)
        self.assertEqual(n, 100)
        w = 100 / (100 + ep.BAND_HOURS)
        self.assertAlmostEqual(low, math.exp(w * math.log(1.0) + (1 - w) * math.log(0.18)))
        self.assertAlmostEqual(high, math.exp(w * math.log(9.1) + (1 - w) * math.log(2.4)))
        # Without the prior: hours 10 to 91 of 100.
        with mock.patch.object(ep, 'BAND_HOURS', 0):
            low, high, _ = ep.band_of(ratios)
        self.assertEqual(sum(low <= r <= high for r in ratios), 82)

    def test_few_hours_stay_near_the_prior_and_hold_the_estimate(self):
        for ratios in ([1.0], [0.02, 50.0], [0.5] * 5, [3.0, 4.0, 5.0]):
            low, high, _ = ep.band_of(ratios)
            self.assertLessEqual(low, 1.0)
            self.assertLessEqual(1.0, high)
            # Under 9 hours its 10% and 90% points are not measured: no narrower than the prior.
            self.assertLessEqual(low, ep.BAND_PRIOR[0] + 1e-12)
            self.assertGreaterEqual(high, ep.BAND_PRIOR[1] - 1e-12)

    def test_past_ratios_replay_the_estimate_at_each_hour(self):
        # Two steady hours at 6c, then one at 18c: the second is scored against the first, the
        # third against 6c.
        rows = minutes(EPOCH, EPOCH + 2 * HOUR) + minutes(EPOCH + 2 * HOUR, EPOCH + 3 * HOUR, 0.003)
        self.assertEqual([round(x, 9) for x in ep.past_ratios(rows, EPOCH + 3 * HOUR)], [1, 3])
        # An hour not yet complete, or with under half an hour warm, is not scored.
        self.assertEqual(len(ep.past_ratios(rows, EPOCH + 3 * HOUR - 60)), 1)
        thin = minutes(EPOCH, EPOCH + 2 * HOUR) + minutes(EPOCH + 2 * HOUR, EPOCH + 2 * HOUR + 1200)
        self.assertEqual(len(ep.past_ratios(thin, EPOCH + 3 * HOUR)), 1)
        # An idle hour is clipped, not zero.
        idle = minutes(EPOCH, EPOCH + 2 * HOUR) + minutes(EPOCH + 2 * HOUR, EPOCH + 3 * HOUR, 0)
        self.assertEqual(ep.past_ratios(idle, EPOCH + 3 * HOUR)[-1], ep.BAND_RATIO[0])

    def test_the_band_always_holds_the_figure_its_dot_shows(self):
        # Andrew, Oct 29: the dot is the Manager's figure, so every hour paying under it still
        # leaves the figure on the bar.
        low, high, _ = ep.band_of([0.3] * 100)
        self.assertLess(low, 0.5)
        self.assertEqual(high, 1.0)
        self.assertEqual(ep.band_of([4.0] * 100)[0], 1.0)

    def test_own_tier_band_is_measured_but_its_figure_is_not_moved(self):
        rows = []
        for k in range(30):  # 3c, 6c, 12c, 6c hours: each half or twice the hour before
            usd = (0.0005, 0.001, 0.002, 0.001)[k % 4]
            rows += minutes(EPOCH + k * HOUR, EPOCH + (k + 1) * HOUR, usd)
        until = EPOCH + 30 * HOUR
        r = ep.own_tier(rows, until)
        self.assertAlmostEqual(r['usdPerHour'], 0.06)  # the last hour: running
        self.assertEqual(r['scored'], 29)
        self.assertLessEqual(r['low'], r['mid'])
        self.assertLessEqual(r['mid'], r['high'])
        self.assertNotAlmostEqual(r['low'], r['usdPerHour'] * ep.BAND_PRIOR[0])
        ratios = ep.past_ratios(rows, until)
        held = sum(r['low'] <= x * r['usdPerHour'] <= r['high'] for x in ratios)
        self.assertGreaterEqual(held / len(ratios), 0.8)


class RateBandTests(unittest.TestCase):
    """Andrew, Oct 29: the screens' bar is a pay rate over this Mac's next RATE_HOURS, not one hour."""

    def test_stretches_are_scored_against_the_figure_at_their_start(self):
        # Two steady hours at 6c, then 18c, 6c, 6c: the stretches from hours 1 and 2 each paid
        # (6+18+6)/3 or (18+6+6)/3 = 10c against 6c; hour 0 has no figure yet, and the stretches
        # from hours 3 and 4 are not complete.
        rows = minutes(EPOCH, EPOCH + 2 * HOUR)
        rows += minutes(EPOCH + 2 * HOUR, EPOCH + 3 * HOUR, 0.003)
        rows += minutes(EPOCH + 3 * HOUR, EPOCH + 5 * HOUR)
        until = EPOCH + 5 * HOUR
        ten = round(10 / 6, 9)
        self.assertEqual([round(x, 9) for x in ep.past_ratios(rows, until, 3)], [ten, ten])
        self.assertEqual(len(ep.past_ratios(rows, until)), 4)
        # A stretch under half warm is not scored: hours 1-3 have 80 minutes.
        thin = minutes(EPOCH, EPOCH + 2 * HOUR) + minutes(EPOCH + 2 * HOUR, EPOCH + 2 * HOUR + 1200)
        self.assertEqual(ep.past_ratios(thin, EPOCH + 5 * HOUR, 3), [])

    def test_the_rate_band_is_narrower_and_the_figure_is_not_moved(self):
        rows = []
        for k in range(40):  # 3c and 12c hours in turn: one hour swings, three hours less
            usd = 0.0005 if k % 2 else 0.002
            rows += minutes(EPOCH + k * HOUR, EPOCH + (k + 1) * HOUR, usd)
        until = EPOCH + 40 * HOUR
        hour, rate = ep.own_tier(rows, until), ep.own_tier(rows, until, span=3)
        self.assertAlmostEqual(rate['usdPerHour'], hour['usdPerHour'])
        self.assertLess(rate['high'] / rate['low'], hour['high'] / hour['low'])
        self.assertEqual(rate['basis']['bandHours'], 3)
        self.assertEqual(hour['basis']['bandHours'], 1)
        self.assertEqual(rate['scored'], 37)

    def test_no_stretches_yet_is_the_rate_prior(self):
        rows = minutes(EPOCH, EPOCH + 2 * HOUR)
        r = ep.own_tier(rows, EPOCH + 2 * HOUR, span=3)
        self.assertAlmostEqual(r['low'], r['usdPerHour'] * ep.RATE_PRIOR[0])
        self.assertAlmostEqual(r['high'], r['usdPerHour'] * ep.RATE_PRIOR[1])
        self.assertEqual(r['scored'], 0)

    def test_long_plans_keep_their_fixed_range(self):
        rows = minutes(EPOCH, EPOCH + 30 * HOUR)
        r = ep.own_tier(rows, EPOCH + 30 * HOUR, 12 * HOUR, 3)
        self.assertAlmostEqual(r['high'] / r['usdPerHour'], ep.LONG_PLAN_SPREAD)
        self.assertNotIn('bandHours', r['basis'])

    def test_gather_gives_the_screens_the_rate_band(self):
        rows = minutes(EPOCH, EPOCH + 30 * HOUR)
        with mock.patch.object(ep.bloom_events, 'emit_throttled'):
            out = ep.gather(feed([]), 'a', 'd', ['m'], {'m': {'minutes': rows}}, EPOCH + 30 * HOUR)
        self.assertEqual(out['m']['basis']['bandHours'], ep.RATE_HOURS)


class EpochTests(unittest.TestCase):
    """Nothing paid or published before Darkbloom's spam fix counts, in any part of the estimate.
    Other code pins its own copy of this hour (the app's PAY_EPOCH): change them together."""

    def test_epoch_is_the_first_whole_hour_after_the_spam_fix(self):
        self.assertEqual(ep.EPOCH, 1792958400)
        self.assertEqual(
            datetime.fromtimestamp(ep.EPOCH, timezone.utc).isoformat(), '2026-10-25T20:00:00+00:00'
        )
        self.assertEqual(ep.EPOCH % HOUR, 0)

    def test_hours_before_it_are_never_scored_nor_history_for_a_band(self):
        # Steady 6c hours before the fix, then three hours at 6c, 6c and 18c after it.
        rows = minutes(EPOCH - 6 * HOUR, EPOCH, 0.001) + minutes(EPOCH, EPOCH + 2 * HOUR)
        rows += minutes(EPOCH + 2 * HOUR, EPOCH + 3 * HOUR, 0.003)
        ratios = ep.past_ratios(rows, EPOCH + 3 * HOUR)
        # The first hour after it has no history (the hours before don't count): not scored.
        self.assertEqual([round(x, 9) for x in ratios], [1, 3])
        r = ep.own_tier(rows, EPOCH + 3 * HOUR)
        self.assertEqual(r['scored'], 2)
        self.assertEqual(r['basis']['windowMinutes'], 180)

    def test_own_pay_before_it_never_sets_this_macs_factor(self):
        until = EPOCH + 2 * HOUR  # the factor's 3 days reach back past the fix
        db = feed(
            [
                ('m', h, 100, 100, 100 * 1000, 100 * 500, 10)
                for h in range(EPOCH - 6 * HOUR, until, HOUR)
            ]
        )
        v = {
            'start': EPOCH - 6 * HOUR,
            'models': [{'id': 'm', 'fits': True, 'reqH': [25] * 8, 'usdH': [None] * 8}],
        }
        ref = 25 * PER_REQUEST * ep.REALIZE_PRIOR
        # Four warm hours at ten times the class, all before the fix; none after.
        own = {'m': {'minutes': minutes(EPOCH - 5 * HOUR, EPOCH - HOUR, 10 * ref / 60)}}
        r = ep.gather(db, 'a', 'd', ['m'], own, until, PRICING, v)['m']
        self.assertEqual(r['tier'], 'class')
        self.assertEqual(r['basis']['ownFactor'], 1.0)
        self.assertEqual(r['basis']['factorHours'], 0.0)

    def test_file_hours_before_it_never_price_a_request(self):
        # One published hour since the fix and a huge-prompt hour just before it: the newest 2
        # hours a request is priced on are only the one after.
        until = EPOCH + 2 * HOUR
        db = feed(
            [
                ('m', EPOCH - HOUR, 100, 100, 100 * 50000, 100 * 500, 10),
                ('m', EPOCH, 100, 100, 100 * 1000, 100 * 500, 10),
            ]
        )
        r = ep.gather(db, 'a', 'd', ['m'], {}, until, PRICING, None)['m']
        self.assertEqual(r['tier'], 'network')
        self.assertAlmostEqual(r['basis']['usdPerRequest'], PER_REQUEST)


class PartTests(unittest.TestCase):
    def test_realize_shrinks_little_evidence_toward_the_prior(self):
        self.assertEqual(ep.realize(0, 0), ep.REALIZE_PRIOR)
        self.assertAlmostEqual(ep.realize(0.00005, 0.0001), 0.95, delta=0.002)
        self.assertAlmostEqual(ep.realize(5.8, 10), 0.58, places=2)
        self.assertEqual(ep.realize(100, 1), ep.REALIZE_RANGE[1])

    def test_own_factor_shrinks_and_clamps(self):
        self.assertEqual(ep.own_factor([]), (1.0, 0.0))
        f, hours = ep.own_factor([(2.0, 1.0, 3.0)])
        self.assertAlmostEqual(f, 2**0.5)
        self.assertEqual(hours, 3.0)
        self.assertAlmostEqual(ep.own_factor([(100.0, 1.0, 1000.0)])[0], 4 ** (1000 / 1003))

    def test_class_rows_need_a_fitting_entry(self):
        v = view()
        self.assertEqual(
            ep.class_hours(v, 'm'),
            {UNTIL - 2 * HOUR: (20, None, None), UNTIL - HOUR: (30, None, None)},
        )
        sized = ep.class_hours(view(ct=(250, 0)), 'm')
        self.assertEqual((sized[UNTIL - 2 * HOUR][2], sized[UNTIL - HOUR][2]), (250, None))
        v['models'][0]['fits'] = False
        self.assertEqual(ep.class_hours(v, 'm'), {})
        self.assertEqual(ep.class_hours(None, 'm'), {})

    def test_no_per_mac_value_under_one_loaded_mac(self):
        price = (80000, 130000)
        hours = ep.worth({UNTIL: (100, 1e5, 5e4, 0.5), UNTIL + HOUR: (100, 1e5, 5e4, 1)}, price)
        self.assertIsNone(hours[UNTIL][3])
        self.assertAlmostEqual(hours[UNTIL + HOUR][3], 100 * PER_REQUEST)

    def test_credits_without_tokens_are_left_out(self):
        db = sqlite3.connect(':memory:')
        db.executescript(
            'CREATE TABLE opt_identity(device TEXT,provider TEXT);'
            'CREATE TABLE opt_credits(account TEXT,id INTEGER,provider TEXT,at REAL,model TEXT,'
            'micro_usd INTEGER,tokens INTEGER);'
            'CREATE TABLE workload_tokens(account TEXT,id INTEGER,prompt_tokens INTEGER,'
            'output_tokens INTEGER);'
            "INSERT INTO opt_identity VALUES('d','p');"
        )
        for i, (usd, prompt, output) in enumerate([(100, 1000, 500), (900, 0, 0)]):
            db.execute("INSERT INTO opt_credits VALUES('a',?,'p',?,'m',?,0)", (i, UNTIL - 60, usd))
            db.execute("INSERT INTO workload_tokens VALUES('a',?,?,?)", (i, prompt, output))
        self.assertEqual(ep.own_tokens(db, 'a', 'd', EPOCH, UNTIL), {'m': (0.0001, 1000, 500)})

    def test_stale_hours_are_not_newest(self):
        hours = {UNTIL - 2 * HOUR: 1, UNTIL - HOUR: 1, UNTIL: 1}
        self.assertEqual(ep.newest(hours, UNTIL, 2, HOUR), [UNTIL - 2 * HOUR, UNTIL - HOUR])
        self.assertEqual(ep.newest(hours, UNTIL + 5 * HOUR, 2, HOUR), [])


class GatherTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(ep.bloom_events, 'emit_throttled')
        self.events = patcher.start()
        self.addCleanup(patcher.stop)

    def test_macs_like_yours_priced_by_this_models_tokens(self):
        db = feed(hours_of('m'))
        r = ep.gather(db, 'a', 'd', ['m'], {}, UNTIL, PRICING, view())['m']
        self.assertEqual(r['tier'], 'class')
        self.assertTrue(r['switchable'])
        self.assertAlmostEqual(r['usdPerHour'], 25 * PER_REQUEST * ep.REALIZE_PRIOR)
        self.assertEqual(r['basis']['requestsPerMacHour'], 25)
        self.assertAlmostEqual(r['basis']['usdPerRequest'], PER_REQUEST)
        self.assertEqual(r['basis']['windowMinutes'], 120)
        self.assertEqual(r['asOf'], UNTIL)

    def test_a_class_request_is_sized_by_its_own_output_tokens(self):
        db = feed(hours_of('m'))  # the model's requests average 500 output tokens
        r = ep.gather(db, 'a', 'd', ['m'], {}, UNTIL, PRICING, view(ct=(100, 300)))['m']
        self.assertAlmostEqual(r['basis']['requestSize'], 0.4)
        self.assertAlmostEqual(r['usdPerHour'], 25 * PER_REQUEST * 0.4 * ep.REALIZE_PRIOR)
        # Hours without a count (the file's) leave it at 1; a wild count stays within SIZE_RANGE.
        r = ep.gather(db, 'a', 'd', ['m'], {}, UNTIL, PRICING, view(ct=(None, None)))['m']
        self.assertEqual(r['basis']['requestSize'], 1.0)
        self.assertEqual(ep.size({0: (1, None, 1e9)}, [0], 500), ep.SIZE_RANGE[1])

    def test_this_macs_factor_compares_3_days_not_1(self):
        db = feed(hours_of('m', count=30))
        start = UNTIL - 72 * HOUR
        v = {
            'start': start,
            'models': [{'id': 'm', 'fits': True, 'reqH': [25] * 72, 'usdH': [None] * 72}],
        }
        ref = 25 * PER_REQUEST * ep.REALIZE_PRIOR
        # Two warm hours at twice the class, 26-28 hours ago; nothing in the last day.
        own = {'m': {'minutes': minutes(UNTIL - 28 * HOUR, UNTIL - 26 * HOUR, 2 * ref / 60)}}
        r = ep.gather(db, 'a', 'd', ['m'], own, UNTIL, PRICING, v)['m']
        self.assertEqual(r['tier'], 'class')
        self.assertEqual(r['basis']['factorHours'], 2.0)
        self.assertAlmostEqual(r['basis']['ownFactor'], 2 ** (2 / (2 + ep.FACTOR_HOURS)))

    def test_this_macs_share_of_the_class_scales_it(self):
        db = feed(hours_of('m'))
        ref = 30 * PER_REQUEST * ep.REALIZE_PRIOR  # this class's hour before UNTIL
        # half an hour warm at twice the class's pay
        own = {'m': {'minutes': minutes(UNTIL - HOUR, UNTIL - HOUR / 2, 2 * ref / 60)}}
        r = ep.gather(db, 'a', 'd', ['m'], own, UNTIL, PRICING, view())['m']
        self.assertEqual(r['tier'], 'class')
        factor = 2 ** (0.5 / (0.5 + ep.FACTOR_HOURS))
        self.assertAlmostEqual(r['basis']['ownFactor'], factor)
        self.assertAlmostEqual(r['usdPerHour'], 25 * PER_REQUEST * ep.REALIZE_PRIOR * factor)

    def test_without_the_class_a_rough_network_estimate_that_cannot_switch(self):
        db = feed(hours_of('m'))
        r = ep.gather(db, 'a', 'd', ['m'], {}, UNTIL, PRICING, None)['m']
        self.assertEqual(r['tier'], 'network')
        self.assertFalse(r['switchable'])
        self.assertEqual(r['label'], 'Rough estimate')
        self.assertAlmostEqual(r['usdPerHour'], 100 * PER_REQUEST / 10 * ep.REALIZE_PRIOR)
        self.assertAlmostEqual(r['low'], r['usdPerHour'] / ep.SPREAD['network'])
        self.assertEqual(r['scored'], 0)
        self.assertAlmostEqual(r['mid'], r['usdPerHour'])

    def test_own_pay_wins_and_nothing_without_a_price_or_file(self):
        db = feed(hours_of('m'))
        own = {'m': {'minutes': minutes(UNTIL - 2 * HOUR, UNTIL)}}
        out = ep.gather(db, 'a', 'd', ['m', 'x'], own, UNTIL, PRICING, view())
        self.assertEqual(out['m']['tier'], 'own')
        self.assertIsNone(out['x'])
        self.assertIsNone(ep.gather(db, 'a', 'd', ['m'], {}, UNTIL, None, view())['m'])
        empty = sqlite3.connect(':memory:')
        self.assertIsNone(ep.gather(empty, 'a', 'd', ['m'], {}, UNTIL, PRICING, view())['m'])

    def test_long_prompts_raise_the_prompt_flag(self):
        rows = hours_of('m', prompt=10000) + hours_of('other', served=1000)
        r = ep.gather(feed(rows), 'a', 'd', ['m'], {}, UNTIL, PRICING, view())['m']
        self.assertIn('prompt', r['flags'])
        r = ep.gather(feed(hours_of('m')), 'a', 'd', ['m'], {}, UNTIL, PRICING, view())['m']
        self.assertEqual(r['flags'], [])

    def test_request_priced_class_pay_far_off_raises_estgap(self):
        db = feed(hours_of('m', count=3))
        priced = 20 * PER_REQUEST
        low = view((20, 20, 20), (priced / 3,) * 3)
        r = ep.gather(db, 'a', 'd', ['m'], {}, UNTIL, PRICING, low)
        self.assertIn('estgap', r['m']['flags'])
        self.assertIn('flag.estgap', [c.args[2] for c in self.events.call_args_list])
        r = ep.gather(db, 'a', 'd', ['m'], {}, UNTIL, PRICING, view((20, 20, 20), (priced,) * 3))
        self.assertNotIn('estgap', r['m']['flags'])


class SharedTierTests(unittest.TestCase):
    """The class tier from what Macs of this type were really paid (shared_pay.py)."""

    def setUp(self):
        patcher = mock.patch.object(ep.bloom_events, 'emit_throttled')
        patcher.start()
        self.addCleanup(patcher.stop)

    def shared(self, newest=UNTIL - HOUR, usd=(0.02, 0.03)):
        hours = {newest - k * HOUR: (u, 5 + k, 1.5) for k, u in enumerate(reversed(usd))}
        return lambda model: hours if model == 'm' else {}

    def test_shared_pay_wins_over_list_prices(self):
        db = feed(hours_of('m'))
        r = ep.gather(db, 'a', 'd', ['m'], {}, UNTIL, PRICING, view(), shared=self.shared())['m']
        self.assertEqual(r['tier'], 'class')
        self.assertTrue(r['switchable'])
        self.assertEqual(r['basis']['source'], 'shared')
        self.assertAlmostEqual(r['usdPerHour'], 0.025)
        self.assertEqual(r['basis']['macs'], 5)
        self.assertEqual(r['basis']['loadedHours'], 3.0)
        self.assertEqual(r['basis']['windowMinutes'], 120)
        self.assertEqual(r['asOf'], UNTIL)

    def test_an_estimate_on_the_shared_figure_logs_which_part(self):
        emit = ep.bloom_events.emit_throttled
        ep.gather(feed(hours_of('m')), 'a', 'd', ['m'], {}, UNTIL, PRICING, view(), shared=self.shared())
        calls = [c for c in emit.call_args_list if c.args[2] == 'estimate.shared']
        self.assertEqual(len(calls), 1)
        self.assertEqual(
            calls[0].kwargs,
            {'model': 'm', 'live': False, 'macs': 5, 'loaded': 180, 'hours': 2, 'minutes': 0, 'weight': 100, 'factor': 100},
        )

    def test_shared_inputs_mark_the_live_part_and_its_age(self):
        start = UNTIL - HOUR - 600 + 1  # live 60 minutes, keyed off the hour, ended 10 min before
        paid_by = {start: (0.03, 2, 1.0), UNTIL - 3 * HOUR: (0.02, 4, 2.5)}
        got = ep.shared_inputs(paid_by, UNTIL, 40, 1.37)
        self.assertEqual(got['live'], True)
        self.assertEqual(got['macs'], 2)
        self.assertEqual(got['minutes'], 10)
        self.assertEqual(got['weight'], 40)
        self.assertEqual(got['factor'], 137)
        self.assertEqual(ep.shared_inputs({}, UNTIL, 100, 1.0), {})

    def test_list_priced_estimates_log_no_shared_part(self):
        emit = ep.bloom_events.emit_throttled
        ep.gather(feed(hours_of('m')), 'a', 'd', ['m'], {}, UNTIL, PRICING, view())
        self.assertFalse([c for c in emit.call_args_list if c.args[2] == 'estimate.shared'])

    def test_it_needs_no_price_file_or_view(self):
        empty = sqlite3.connect(':memory:')
        r = ep.gather(empty, 'a', 'd', ['m', 'x'], {}, UNTIL, None, None, shared=self.shared())
        self.assertAlmostEqual(r['m']['usdPerHour'], 0.025)
        self.assertIsNone(r['x'])

    def test_stale_shared_hours_fall_back_to_list_prices(self):
        db = feed(hours_of('m'))
        old = self.shared(newest=UNTIL - HOUR - ep.SHARED_AGE - 60)
        r = ep.gather(db, 'a', 'd', ['m'], {}, UNTIL, PRICING, view(), shared=old)['m']
        self.assertEqual(r['basis']['source'], 'class')
        self.assertAlmostEqual(r['usdPerHour'], 25 * PER_REQUEST * ep.REALIZE_PRIOR)

    def test_this_macs_factor_against_shared_pay(self):
        # half an hour warm at twice what the shared Macs were paid that hour
        own = {'m': {'minutes': minutes(UNTIL - HOUR, UNTIL - HOUR / 2, 2 * 0.03 / 60)}}
        r = ep.gather(feed([]), 'a', 'd', ['m'], own, UNTIL, None, None, shared=self.shared())['m']
        factor = 2 ** (0.5 / (0.5 + ep.FACTOR_HOURS))
        self.assertAlmostEqual(r['basis']['ownFactor'], factor)
        self.assertAlmostEqual(r['usdPerHour'], 0.025 * factor)

    def test_own_pay_still_wins_and_a_failing_lookup_is_ignored(self):
        own = {'m': {'minutes': minutes(UNTIL - 2 * HOUR, UNTIL)}}
        r = ep.gather(feed([]), 'a', 'd', ['m'], own, UNTIL, None, None, shared=self.shared())
        self.assertEqual(r['m']['tier'], 'own')

        def broken(model):
            raise RuntimeError('no file')

        db = feed(hours_of('m'))
        r = ep.gather(db, 'a', 'd', ['m'], {}, UNTIL, PRICING, view(), shared=broken)['m']
        self.assertEqual(r['basis']['source'], 'class')

    def test_the_live_60_minutes_lead_and_the_hours_they_overlap_are_left_out(self):
        hours = {UNTIL - k * HOUR: (u, 5, 1.0) for k, u in ((1, 0.03), (2, 0.02), (3, 0.01))}
        start = UNTIL - HOUR - 600  # live 60 minutes ending 10 minutes ago
        hours[start] = (0.05, 2, 1.5)
        usd, used = ep.shared_figure(hours, UNTIL)
        self.assertEqual(used, [start, UNTIL - 3 * HOUR])  # the 2 whole hours it overlaps go
        self.assertAlmostEqual(usd, (0.05 * 1.5 + 0.01 * 1.0) / 2.5)
        # Replayed an hour back (own_weight), the live row isn't complete: whole hours as before.
        self.assertEqual(ep.shared_figure(hours, UNTIL - HOUR)[1], [UNTIL - 2 * HOUR, UNTIL - 3 * HOUR])

    def test_the_shared_figure_reaches_back_until_enough_mac_hours(self):
        busy = {UNTIL - k * HOUR: (u, 9, 2.0) for k, u in ((1, 0.03), (2, 0.02), (3, 0.01))}
        usd, used = ep.shared_figure(busy, UNTIL)
        self.assertAlmostEqual(usd, 0.025)  # 4 loaded hours reach SHARED_MAC_HOURS: 2 hours
        self.assertEqual(used, [UNTIL - HOUR, UNTIL - 2 * HOUR])
        thin = {h: (u, 5, 0.5) for h, (u, _, _) in busy.items()}
        usd, used = ep.shared_figure(thin, UNTIL)
        self.assertAlmostEqual(usd, 0.02)  # 1.5 loaded hours: every hour in the file
        self.assertEqual(len(used), 3)
        self.assertEqual(ep.shared_figure(thin, UNTIL + ep.SHARED_AGE + 2 * HOUR), (None, []))
        r = ep.gather(feed([]), 'a', 'd', ['m'], {}, UNTIL, None, None, shared=lambda m: thin)['m']
        self.assertEqual(r['basis']['windowMinutes'], 180)
        self.assertEqual(r['basis']['loadedHours'], 1.5)

    def test_own_pay_keeps_all_the_weight_until_shared_pay_proves_better(self):
        self.assertEqual(ep.own_weight([], {}, 1.0, UNTIL), (1.0, 0))
        own = {'m': {'minutes': minutes(UNTIL - 3 * HOUR, UNTIL - HOUR)}}  # not running now
        alone = ep.own_tier(own['m']['minutes'], UNTIL, span=ep.RATE_HOURS)
        r = ep.gather(feed([]), 'a', 'd', ['m'], own, UNTIL, None, None, shared=self.shared())['m']
        self.assertEqual(r['tier'], 'own')
        self.assertEqual(r['label'], 'Your recent pay')
        self.assertEqual(r['basis']['ownWeight'], 1.0)
        self.assertAlmostEqual(r['usdPerHour'], alone['usdPerHour'])
        self.assertAlmostEqual(r['high'], alone['high'])

    def test_shared_pay_earns_weight_where_it_missed_less_on_this_mac(self):
        # 30 past hours: the shared figure as the file held it was right each time, own pay's
        # figure 3x off either way
        past = [(UNTIL - k * HOUR, 0.06, 0.06 * (3 if k % 2 else 1 / 3)) for k in range(1, 31)]
        paid_by = {h - 2 * HOUR: (paid, 9, 1000.0) for h, paid, _ in past}
        with mock.patch.object(ep, 'past_figures', return_value=past):
            w, n = ep.own_weight([], paid_by, 1.0, UNTIL)
        self.assertEqual(n, 30)
        self.assertLess(w, 0.2)
        self.assertGreater(w, 0.0)
        # blended in logs, band multipliers kept
        result = {'usdPerHour': 0.1, 'low': 0.05, 'high': 0.4, 'mid': 0.1, 'basis': {}}
        paid_by[UNTIL - HOUR] = (0.02, 9, 1000.0)
        mine = {'shared': []}
        with mock.patch.object(ep, 'own_weight', return_value=(0.25, 30)):
            fields = ep.mix_shared(result, [], paid_by, mine, mine, UNTIL)
        usd = math.exp(0.25 * math.log(0.1) + 0.75 * math.log(0.02))
        self.assertAlmostEqual(result['usdPerHour'], usd)
        self.assertAlmostEqual(result['high'], 4 * usd)
        self.assertEqual(result['basis']['ownWeight'], 0.25)
        self.assertEqual(fields['shared'], 75)
        self.assertEqual(fields['inputs']['weight'], 75)

    def test_the_running_models_last_hour_is_not_blended(self):
        own = {'m': {'minutes': minutes(UNTIL - 2 * HOUR, UNTIL)}}
        alone = ep.own_tier(own['m']['minutes'], UNTIL, span=ep.RATE_HOURS)
        shared = self.shared()
        with mock.patch.object(ep, 'own_weight', return_value=(0.25, 30)):
            r = ep.gather(feed([]), 'a', 'd', ['m'], own, UNTIL, None, None, shared=shared)['m']
        self.assertEqual(r['label'], 'Your last hour')
        self.assertNotIn('ownWeight', r['basis'])
        self.assertAlmostEqual(r['usdPerHour'], alone['usdPerHour'])
        self.assertAlmostEqual(r['usdPerHour'], r['basis']['lastHour'])

    def test_use_shared_is_the_default_lookup(self):
        self.addCleanup(ep.use_shared, None)
        ep.use_shared(self.shared(), lambda model: 2.5)
        r = ep.gather(feed([]), 'a', 'd', ['m'], {}, UNTIL)['m']
        self.assertEqual(r['basis']['source'], 'shared')
        self.assertEqual(r['basis']['spread'], 2.5)

    def test_the_files_spread_sizes_the_range(self):
        r = ep.gather(
            feed([]), 'a', 'd', ['m'], {}, UNTIL, None, None, shared=self.shared(),
            spread=lambda model: 2.5,
        )['m']  # fmt: skip
        self.assertAlmostEqual(r['low'], 0.025 / 2.5)
        self.assertAlmostEqual(r['high'], 0.025 * 2.5)
        self.assertAlmostEqual(r['mid'], 0.025)
        self.assertEqual(r['scored'], 0)  # not measured on this Mac: still drawn rough
        self.assertEqual(r['basis']['spread'], 2.5)
        self.assertAlmostEqual(r['usdPerHour'], 0.025)  # what the Manager switches on: unchanged

    def test_the_files_range_sizes_the_band_unevenly(self):
        r = ep.gather(
            feed([]), 'a', 'd', ['m'], {}, UNTIL, None, None, shared=self.shared(),
            spread=lambda model: (0.1, 3.0),
        )['m']  # fmt: skip
        self.assertAlmostEqual(r['low'], 0.025 * 0.1)
        self.assertAlmostEqual(r['high'], 0.025 * 3.0)
        self.assertAlmostEqual(r['usdPerHour'], 0.025)  # what the Manager switches on: unchanged
        self.assertEqual(r['basis']['range'], [0.1, 3.0])
        self.assertEqual(r['basis']['bandHours'], ep.RATE_HOURS)
        self.assertEqual(r['basis']['spread'], round((3.0 / 0.1) ** 0.5, 2))
        for bad in ((2.0, 3.0), (0.1, 0.5), (0.0, 3.0), (0.1, float('nan')), (0.1,)):
            r = ep.gather(
                feed([]), 'a', 'd', ['m'], {}, UNTIL, None, None, shared=self.shared(),
                spread=lambda model, bad=bad: bad,
            )['m']  # fmt: skip
            self.assertAlmostEqual(r['high'], 0.025 * ep.SPREAD['class'])
            self.assertNotIn('range', r['basis'])

    def test_without_a_spread_the_fixed_width_and_long_plans_keep_theirs(self):
        def gather(spread, horizon=HOUR):
            return ep.gather(
                feed([]), 'a', 'd', ['m'], {}, UNTIL, None, None, horizon, self.shared(),
                spread,
            )['m']  # fmt: skip

        for spread in (None, lambda model: None, lambda model: 1.0, lambda model: float('nan')):
            r = gather(spread)
            self.assertAlmostEqual(r['high'], 0.025 * ep.SPREAD['class'])
            self.assertNotIn('spread', r['basis'])

        def broken(model):
            raise RuntimeError('no file')

        self.assertAlmostEqual(gather(broken)['high'], 0.025 * ep.SPREAD['class'])
        r = gather(lambda model: 2.5, ep.LONG_PLAN_SECONDS)
        self.assertAlmostEqual(r['high'], 0.025 * ep.LONG_PLAN_SPREAD)

    def test_a_spread_never_touches_the_list_priced_tier(self):
        db = feed(hours_of('m'))
        old = self.shared(newest=UNTIL - HOUR - ep.SHARED_AGE - 60)
        r = ep.gather(
            db, 'a', 'd', ['m'], {}, UNTIL, PRICING, view(), shared=old, spread=lambda m: 2.5
        )
        self.assertEqual(r['m']['basis']['source'], 'class')
        self.assertAlmostEqual(r['m']['high'], r['m']['usdPerHour'] * ep.SPREAD['class'])


if __name__ == '__main__':
    unittest.main()
