"""The advisor (advice.py): Switch and Stay in pick()'s words, the chance from bands and from
graded calls, and next-day grading against this Mac's pay or Macs like yours'."""

import unittest

import advice

NOW = 1793000400.0
H = 3600
GEMMA = 'gemma-4-26b-qat-4bit'
QWEN9 = 'Qwen3.5-9B'
GPT = 'gpt-oss-20b'
QWEN27 = 'Qwen3.6-27B'


def r(model, usd, spread=2.0, tier='own', serving=False, paid=False, cost=0.0, switchable=True):
    return {
        'model': model,
        'usdPerHour': usd,
        'low': usd / spread,
        'high': usd * spread,
        'tier': tier,
        'paid': paid,
        'serving': serving,
        'switchable': switchable,
        'costUsd': cost,
    }


def found(best, ranked, current, cost=None):
    return {**best, 'currentModel': current, 'costUsd': cost, 'ranked': ranked}


class VerdictTests(unittest.TestCase):
    def test_switch_when_recommended_names_another_model(self):
        g = r(GEMMA, 0.031, tier='class', paid=True, cost=0.003)
        q = r(QWEN9, 0.022, serving=True)
        v = advice.verdict(found(g, [g, q], QWEN9, cost=0.003))
        self.assertEqual(v['kind'], 'switch')
        self.assertEqual((v['model']['model'], v['other']['model']), (GEMMA, QWEN9))
        self.assertAlmostEqual(v['gainUsdPerHour'], 0.031 - 0.022 - 0.0015)
        self.assertGreater(v['chance'], 0.5)
        self.assertEqual(v['basis'], 'bands')
        self.assertTrue(v['bucket'].startswith('switch|2|1|'))

    def test_stay_names_the_closest_switchable_model_and_its_cost(self):
        q = r(QWEN9, 0.022, serving=True)
        net = r(QWEN27, 0.05, tier='network', switchable=False)
        g = r(GEMMA, 0.023, cost=0.003)
        v = advice.verdict(found(q, [net, q, g], QWEN9))
        self.assertEqual(v['kind'], 'stay')
        self.assertEqual(v['other']['model'], GEMMA)  # a network figure is never a reason to move
        self.assertAlmostEqual(v['gainUsdPerHour'], 0.022 - (0.023 - 0.0015))
        self.assertEqual(v['costUsd'], 0.003)

    def test_a_held_back_model_is_never_the_call_nor_the_closest(self):
        # Oct 30 test build: a Stay named Qwen 3.6 35B A3B as closest while it was held back.
        q = r(QWEN9, 0.022, serving=True)
        g = r(GEMMA, 0.031, cost=0.003)
        b = r(QWEN27, 0.025, cost=0.003)
        v = advice.verdict(found(g, [g, b, q], QWEN9, cost=0.003), blocked=[GEMMA])
        self.assertEqual((v['kind'], v['model']['model']), ('stay', QWEN9))
        self.assertEqual(v['other']['model'], QWEN27)
        v = advice.verdict(found(q, [g, q], QWEN9), blocked=[GEMMA])
        self.assertEqual((v['kind'], v['other']), ('stay', None))

    def test_stay_with_nothing_else_has_no_chance(self):
        q = r(QWEN9, 0.022, serving=True)
        v = advice.verdict(found(q, [q], QWEN9))
        self.assertEqual((v['kind'], v['other'], v['label']), ('stay', None, None))

    def test_wider_bands_mean_less_certainty(self):
        q = r(QWEN9, 0.02, serving=True)
        narrow = advice.verdict(found(r(GEMMA, 0.03, spread=1.3), [r(GEMMA, 0.03, 1.3), q], QWEN9))
        wide = advice.verdict(found(r(GEMMA, 0.03, spread=11), [r(GEMMA, 0.03, 11), q], QWEN9))
        self.assertGreater(narrow['chance'], wide['chance'])
        self.assertEqual(narrow['label'], 'likely')

    def test_a_lopsided_band_does_not_move_the_estimate(self):
        # Andrew's Mac, Oct 30 test build: a Stay on Gemma 2.8c [0.6, 9.9] against Qwen 3.1c
        # [1.2, 57] with a 1.0c switch read "2 in 10" because the band midpoints were the medians.
        g = {'model': GEMMA, 'usdPerHour': 0.028, 'low': 0.006, 'high': 0.099}
        q = {'model': QWEN9, 'usdPerHour': 0.031, 'low': 0.012, 'high': 0.57}
        stay = 1 - advice.chance_ahead(q, g, 0.005)
        self.assertGreater(stay, 0.5)
        self.assertLess(stay, 0.6)

    def test_a_rough_estimate_is_never_more_than_a_toss_up(self):
        q = r(QWEN9, 0.16, spread=5, tier='network', serving=True)
        g = r(GEMMA, 0.01, cost=0.003)
        v = advice.verdict(found(q, [q, g], QWEN9))
        self.assertEqual((v['kind'], v['label']), ('stay', 'tossup'))
        self.assertLessEqual(v['chance'], 0.59)
        track = {v['bucket']: (20, 22)}
        self.assertEqual(advice.verdict(found(q, [q, g], QWEN9), track=track)['label'], 'likely')

    def test_one_other_macs_pay_is_never_more_than_leaning(self):
        # QA b6324f57 #3 (Oct 30): GPT-OSS 20B read Likely 10 in 10 on "1 Mac like yours".
        g = {**r(GPT, 0.039, spread=1.2, tier='class', paid=True, cost=0.001), 'macs': 1}
        q = r(QWEN9, 0.001, spread=1.2, serving=True)
        v = advice.verdict(found(g, [g, q], QWEN9, cost=0.001))
        self.assertEqual((v['kind'], v['label']), ('switch', 'leaning'))
        self.assertLessEqual(v['chance'], 0.69)
        two = {**g, 'macs': 2}
        self.assertEqual(advice.verdict(found(two, [two, q], QWEN9, cost=0.001))['label'], 'likely')

    def test_graded_calls_replace_the_bands_from_twenty(self):
        g = r(GEMMA, 0.031, cost=0.003)
        q = r(QWEN9, 0.022, serving=True)
        f = found(g, [g, q], QWEN9, cost=0.003)
        key = advice.verdict(f)['bucket']
        few = advice.verdict(f, track={key: (2, 19)})
        self.assertEqual((few['basis'], few['n']), ('bands', 19))
        v = advice.verdict(f, track={key: (10, 20)})
        self.assertEqual((v['basis'], v['n'], v['chance'], v['label']), ('track', 20, 0.5, 'tossup'))

    def test_labels(self):
        self.assertEqual(advice.label(0.7), 'likely')
        self.assertEqual(advice.label(0.65), 'leaning')
        self.assertEqual(advice.label(0.51), 'tossup')
        self.assertIsNone(advice.label(None))

    def test_held_is_passed_through(self):
        g = r(GEMMA, 0.031, cost=0.003)
        q = r(QWEN9, 0.022, serving=True)
        self.assertTrue(advice.verdict(found(g, [g, q], QWEN9, cost=0.003), held=True)['held'])


def switch_call(at=NOW, cost=0.003):
    g = r(GEMMA, 0.031, cost=cost)
    q = r(QWEN9, 0.022, serving=True)
    return advice.verdict(found(g, [g, q], QWEN9, cost=cost)), g, q


class BookTests(unittest.TestCase):
    def test_one_call_per_verdict_and_window(self):
        b = advice.Book()
        v, _, _ = switch_call()
        self.assertIsNotNone(b.record(v, NOW))
        self.assertIsNone(b.record(v, NOW + 600))  # the same call standing
        self.assertIsNotNone(b.record(v, NOW + advice.WINDOW))  # a new window
        self.assertTrue(b.dirty)

    def test_switch_graded_right_on_own_pay_against_macs_like_yours(self):
        b = advice.Book()
        v, _, _ = switch_call()
        b.record(v, NOW)
        h0 = int(NOW // H) * H
        own = {GEMMA: {h: [0.037, 1.0] for h in (h0, h0 + H, h0 + 2 * H)}}
        peers = {QWEN9: {h: (0.0245, 3, 3.0) for h in (h0, h0 + H, h0 + 2 * H)}}
        b.grade(own, peers.get, NOW + advice.WINDOW + advice.SETTLE - 1)
        self.assertNotIn('grade', b.calls[0])  # too soon
        b.grade(own, peers.get, NOW + advice.WINDOW + advice.SETTLE)
        g = b.calls[0]['grade']
        self.assertTrue(g['right'])
        self.assertAlmostEqual(g['netUsd'], (0.037 - 0.0245) * 2 - 0.003, places=6)
        self.assertEqual(b.track(), {v['bucket']: (1, 1)})

    def test_mac_ratio_scales_macs_like_yours(self):
        h0 = int(NOW // H) * H
        own = {QWEN9: {h0 - H: [0.02, 1.0]}}
        peers = {QWEN9: {h0 - H: (0.01, 3, 3.0)}}
        self.assertAlmostEqual(advice.mac_factor(own, peers.get, NOW), 2.0)

    def test_stay_wrong_when_the_other_paid_more_than_the_move(self):
        b = advice.Book()
        q = r(QWEN9, 0.022, serving=True)
        g = r(GEMMA, 0.023, cost=0.003)
        b.record(advice.verdict(found(q, [q, g], QWEN9)), NOW)
        h0 = int(NOW // H) * H
        hours = (h0, h0 + H, h0 + 2 * H)
        own = {QWEN9: {h: [0.02, 1.0] for h in hours}}
        peers = {GEMMA: {h: (0.04, 3, 3.0) for h in hours}}
        b.grade(own, peers.get, NOW + advice.WINDOW + advice.SETTLE)
        grade = b.calls[0]['grade']
        self.assertFalse(grade['right'])
        self.assertAlmostEqual(grade['netUsd'], (0.02 - 0.04) * 2 + 0.003, places=6)

    def test_no_figure_waits_then_stays_ungraded(self):
        b = advice.Book()
        v, _, _ = switch_call()
        b.record(v, NOW)
        h0 = int(NOW // H) * H
        own = {GEMMA: {h: [0.03, 1.0] for h in (h0, h0 + H, h0 + 2 * H)}}
        b.grade(own, {}.get, NOW + advice.WINDOW + advice.SETTLE)
        self.assertNotIn('grade', b.calls[0])
        b.grade(own, {}.get, NOW + advice.WINDOW + advice.GIVE_UP)
        self.assertEqual(b.calls[0]['grade']['none'], QWEN9)
        self.assertEqual(b.track(), {})

    def test_view_is_newest_first_and_two_days(self):
        b = advice.Book()
        v, _, _ = switch_call()
        b.record(v, NOW - 3 * 86400)
        b.record(v, NOW)
        self.assertEqual([c['at'] for c in b.view(NOW)], [NOW])


if __name__ == '__main__':
    unittest.main()
