"""The stand-in class rule (similar_class.py): BK Strategy Lab's rule, its never-pairs, the
has-data threshold, bandwidth scaling and labels. The cases are shared with
lib/similar-class.test.mjs (similar_class_cases.json)."""

import json
import math
import unittest
from pathlib import Path

import similar_class as sc

CASES = json.loads((Path(__file__).resolve().parent / 'similar_class_cases.json').read_text())


class RuleTests(unittest.TestCase):
    def test_the_shared_cases(self):
        for case in CASES['choose']:
            got = sc.choose(case['cell'], case['candidates'], case.get('needGB'))
            want = case['expect']
            with self.subTest(case['why']):
                if want is None:
                    self.assertIsNone(got)
                else:
                    self.assertEqual((got['cell'], got['step'], got['for']), (want['cell'], want['step'], case['cell']))
                    self.assertEqual((got['low'], got['high']), (0.6, 1.7))
        for case in CASES['ratio']:
            with self.subTest(case):
                self.assertAlmostEqual(sc.ratio(case['cell'], case['standIn']), case['ratio'], places=4)
        for case in CASES['hasData']:
            with self.subTest(case):
                self.assertIs(sc.has_data(case['models']), case['expect'])
                self.assertEqual(sc.best_model(case['models']), case['best'])
        for case in CASES['modelOk']:
            with self.subTest(case):
                self.assertIs(sc.model_ok(case['model'], case['cell'], case['standIn']), case['expect'])
        for case in CASES['label']:
            self.assertEqual(sc.label(case['standIn']), case['expect'])

    def test_every_never_pair_holds_over_all_real_classes(self):
        classes = [
            'M1 Max|32', 'M1 Max|64', 'M1 Pro|32', 'M1 Ultra|64', 'M1 Ultra|128', 'M2|24',
            'M2 Max|32', 'M2 Max|64', 'M2 Max|96', 'M2 Pro|32', 'M2 Ultra|64', 'M2 Ultra|128',
            'M2 Ultra|192', 'M3|24', 'M3 Max|36', 'M3 Max|48', 'M3 Max|64', 'M3 Max|96',
            'M3 Max|128', 'M3 Pro|36', 'M3 Ultra|96', 'M3 Ultra|256', 'M3 Ultra|512', 'M4|16',
            'M4|24', 'M4|32', 'M4 Max|36', 'M4 Max|48', 'M4 Max|64', 'M4 Max|128', 'M4 Pro|24',
            'M4 Pro|48', 'M4 Pro|64', 'M5|24', 'M5|32', 'M5 Max|36', 'M5 Max|48', 'M5 Max|64',
            'M5 Max|128', 'M5 Pro|24', 'M5 Pro|48', 'M5 Pro|64', 'M5 Ultra|96', 'M5 Ultra|256',
            'M6|24', 'M6|32',
        ]  # fmt: skip
        for cell in classes:
            # Every subset that leaves this Mac out: here, all the others, and each one alone.
            for pool in [classes] + [[c] for c in classes]:
                s = sc.choose(cell, pool)
                if s is None:
                    continue
                me, it = sc.parse(cell), sc.parse(s['cell'])
                with self.subTest(cell=cell, stand_in=s['cell']):
                    self.assertNotEqual(it['cell'], cell)
                    self.assertGreater(me['gb'], 24)
                    self.assertGreater(it['gb'], 24)
                    self.assertEqual(me['gb'] <= 36, it['gb'] <= 36)
                    self.assertEqual(me['tier'] == 'Ultra', it['tier'] == 'Ultra')
                    same_side = [
                        c for c in pool
                        if c != cell and (sc.parse(c)['gen'] <= 2) == (me['gen'] <= 2)
                        and sc.parse(c)['gb'] > 24
                        and (sc.parse(c)['gb'] <= 36) == (me['gb'] <= 36)
                        and (sc.parse(c)['tier'] == 'Ultra') == (me['tier'] == 'Ultra')
                    ]  # fmt: skip
                    if same_side:
                        self.assertEqual(it['gen'] <= 2, me['gen'] <= 2)
                    if s['step'] == 3:  # never base <-> Ultra: neighbouring tiers only
                        self.assertEqual(abs(sc.TIERS.index(it['tier']) - sc.TIERS.index(me['tier'])), 1)

    def test_m3_max_64_never_gets_m1_max_64_while_a_newer_max_64_exists(self):
        for newer in ('M3 Max|128', 'M4 Max|64', 'M5 Max|64'):
            s = sc.choose('M3 Max|64', ['M1 Max|64', 'M2 Max|64', newer])
            self.assertEqual(s['cell'], newer)

    def test_the_rule_is_swappable(self):
        def nearest_bandwidth(mac, pool, need_gb=None):
            return min(pool, key=lambda o: sc._bw_distance(mac, o)), 9

        s = sc.choose('M3 Max|64', ['M4 Max|64', 'M3 Max|128'], rule=nearest_bandwidth)
        self.assertEqual((s['cell'], s['step']), ('M3 Max|128', 9))
        # The never-pairs hold whatever the rule.
        self.assertIsNone(sc.choose('M5 Max|48', ['M5 Max|36'], rule=nearest_bandwidth))
        old = sc.RULE
        try:
            sc.RULE = nearest_bandwidth
            self.assertEqual(sc.choose('M3 Max|64', ['M4 Max|64', 'M3 Max|128'])['step'], 9)
        finally:
            sc.RULE = old

    def test_scaled_figures_and_their_range(self):
        s = sc.choose('M3 Max|64', ['M4 Max|64'])
        self.assertEqual(s['ratio'], round(400 / 546, 4))
        low, high = sc.usd_range(0.1 * s['ratio'])
        self.assertTrue(math.isclose(low, 0.1 * 400 / 546 * 0.6, rel_tol=1e-3))
        self.assertTrue(math.isclose(high, 0.1 * 400 / 546 * 1.7, rel_tol=1e-3))
        self.assertEqual(sc.bandwidth('M3 Max|36'), 300)
        self.assertEqual(sc.bandwidth('M3 Max|64'), 400)
        self.assertIsNone(sc.bandwidth('M9 Max|64'))
        self.assertIsNone(sc.bandwidth('M3 Max|all'))

    def test_has_data_needs_one_model_with_fifty_windows_and_the_best_is_among_those(self):
        self.assertEqual(sc.HAS_DATA_WINDOWS, 50)
        # Live M3 Max 64 GB (Oct 2): gemma 6 windows at a high $/h, qwen3.6 66 windows.
        m3 = {sc.GEMMA: {'windows': 6, 'usdPerHour': 0.2}, 'qwen3.6': {'windows': 66, 'usdPerHour': 0.01}}
        self.assertTrue(sc.has_data(m3))
        self.assertEqual((sc.best_model(m3), sc.data_models(m3)), ('qwen3.6', ['qwen3.6']))
        data = {
            'M5 Max|64': {sc.GEMMA: {'windows': 50, 'usdPerHour': 0.1}},
            'M5 Max|48': {sc.GEMMA: {'windows': 48, 'usdPerHour': 0.1}},
            'M5 Max|all': {sc.GEMMA: {'windows': 500, 'usdPerHour': 0.1}},
        }
        self.assertEqual(sc.with_data(data), ['M5 Max|64'])
        self.assertFalse(sc.has_data(None))


if __name__ == '__main__':
    unittest.main()
