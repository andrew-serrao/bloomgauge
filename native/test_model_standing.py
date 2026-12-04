"""The model-by-model standing (model_standing.py): both lanes' verdicts and this Mac's own pay in
a few words, display only."""

import unittest

import excursions as ex
import test_manager_excursions as tx
import test_switch_rules as ts
from test_switch_rules import GEMMA, Q38, NOW, MINUTE

OWN = {Q38: {'usdPerHour': 0.061, 'hours': 3.2}, GEMMA: {'usdPerHour': 0.076, 'hours': 120.0}}


def standing(d):
    return {r['model']: r for r in d['manager']['standing']['rows']}


class RowTests(unittest.TestCase):
    def test_demand_over_its_point_switches_soon_by_rule_and_shows_own_pay(self):
        d = ts.decide(ts.state(), ts.context(NOW, own=OWN))
        row = standing(d)[Q38]
        self.assertEqual((row['state'], row['by'], row['text']), ('switching', 'rule', 'Switching soon'))
        self.assertEqual((row['ownUsdPerHour'], row['ownHours']), (0.061, 3.2))
        self.assertEqual(standing(d)[GEMMA]['state'], 'home')
        self.assertEqual(standing(d)[GEMMA]['ownUsdPerHour'], 0.076)

    def test_load_under_the_point_says_both_numbers(self):
        data = ts.readings(NOW, pressure=0.3, since=15 * MINUTE, before=0.3)
        d = ts.decide(ts.state(), ts.context(NOW, data))
        row = standing(d)[Q38]
        self.assertEqual(row['state'], 'waiting')
        self.assertIn('Load 0.30 of 1', row['text'])
        self.assertEqual((row['load'], row['switchAt']), (0.3, 1.0))

    def test_a_thin_model_says_how_few_macs_run_it(self):
        # Four Macs like this one run it: the pay test sees nothing (needs 5 at every check), the
        # standing says so instead of "no evidence".
        cand = tx.evidence(Q38, ratio=3.0, macs=4, peerUsdPerHour=0.05, peerMacs=4)
        ctx = ts.context(NOW, ts.readings(NOW, pressure=0.2, before=0.2, since=15 * MINUTE))
        ctx['excursions']['candidates'] = [cand]
        d = ts.decide(ts.state(mode='off'), ctx)
        row = standing(d)[Q38]
        self.assertEqual(d['manager']['evidence']['rows'][1]['why'], 'no evidence')
        self.assertEqual(row['text'], '4 Macs like yours run it (needs 5)')
        self.assertEqual((row['peerUsdPerHour'], row['peerMacs']), (0.05, 4))

    def test_a_trip_is_serving_and_names_who_moved_it(self):
        d = ts.decide(ts.away_state(NOW - 3600), ts.away_context(NOW, pressure=1.2, own=OWN))
        row = standing(d)[Q38]
        self.assertEqual((row['state'], row['by'], row['text']), ('serving', 'rule', 'Serving now'))
        self.assertEqual(d['manager']['standing']['rows'][0]['model'], Q38)  # serving first

    def test_a_model_the_mac_cannot_run_is_blocked_in_plain_words(self):
        d = ts.decide(
            ts.state(),
            ts.context(NOW, row_list=[ts.tsx.rows()[0]]),  # Q38 not in the Mac's list
        )
        row = standing(d)[Q38]
        self.assertEqual((row['state'], row['text']), ('blocked', 'Not downloaded'))

    def test_the_pay_lane_being_held_is_said_on_the_row_not_hidden(self):
        ctx = ts.context(NOW, ts.readings(NOW, pressure=0.2, before=0.2, since=15 * MINUTE))
        ctx['excursions']['candidates'] = [tx.evidence(Q38, ratio=3.0)]
        ctx['excursions']['environment'] = 'On battery.'
        d = ts.decide(ts.state(mode='off'), ctx)
        row = standing(d)[Q38]
        self.assertEqual((row['state'], row['text']), ('waiting', 'On battery.'))
        self.assertEqual(d['manager']['standing']['note'], 'On battery.')


class FirstJobTests(unittest.TestCase):
    def test_a_model_with_three_switches_shows_this_macs_median_else_the_default(self):
        ctx = ts.context(NOW)
        ctx['excursions']['deadSeconds'] = {Q38: 180.0}
        rows = standing(ts.decide(ts.state(), ctx))
        self.assertEqual((rows[Q38]['firstJobSeconds'], rows[Q38]['firstJobOwn']), (180.0, True))
        self.assertEqual(
            (rows[GEMMA]['firstJobSeconds'], rows[GEMMA]['firstJobOwn']),
            (ex.DEAD_FALLBACK_SECONDS, False),
        )


class PureTests(unittest.TestCase):
    def test_own_rates_need_an_hour_of_ready_time_in_seven_days(self):
        earned = {
            Q38: {'minutes': [{'at': NOW - 600 - i * 60, 'seconds': 60, 'usd': 0.001} for i in range(30)]},
            GEMMA: {'minutes': [{'at': NOW - 600 - i * 60, 'seconds': 60, 'usd': 0.002} for i in range(90)]},
            'old': {'minutes': [{'at': NOW - 8 * 86400, 'seconds': 7200, 'usd': 1.0}]},
        }
        out = ex.own_rates(earned, NOW)
        self.assertNotIn(Q38, out)  # 30 minutes
        self.assertNotIn('old', out)  # older than 7 days
        self.assertEqual(out[GEMMA], {'usdPerHour': 0.12, 'hours': 1.5})

    def test_peer_reading_counts_the_macs_even_when_the_rule_cannot(self):
        series = tx.window([2.0] * 6, Q38, NOW, (), macs={Q38: 3})
        r = ex.peer_reading(series, Q38, GEMMA, tx.CELL, NOW)
        self.assertEqual(r['macs'], 3)
        self.assertGreater(r['usdPerHour'], 0)
        self.assertIsNone(ex.window_evidence(series, Q38, GEMMA, tx.CELL, NOW)['ratio'])  # the rule: none


if __name__ == '__main__':
    unittest.main()
