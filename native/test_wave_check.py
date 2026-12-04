"""Small-request waves (wave_check.py): when Macs like this one are handed mostly tiny requests.

- The public file of Oct 24 01Z (trimmed, wave_check_oct24_fixture.json): Gemma on M5 Pro 48 GB is
  in a wave (about 13 completion tokens a request against a usual 113), Qwen 3.5 9B on the same
  class is not.
- The rule on made-up hours: a wave needs 2 of the newest 3 published hours under 60% of usual;
  the factor re-prices those hours at the median Mac's requests and the shrunken prompt.
- A class with no row reads its chip's; a stale or broken file says nothing.
- other_scale: what a model the Mac is not serving is scaled by.
- The Overview (collector.waves_view) and the Network demand card (collector.class_answer_sizes).
"""

import json
import pathlib
import unittest

import collector
import wave_check as wc

FIXTURE = pathlib.Path(__file__).with_name('wave_check_oct24_fixture.json')
GEMMA = 'gemma-4-26b-qat-4bit'
NINE = 'Qwen3.5-9B'
OSS = 'gpt-oss-20b'


def fixture():
    return json.loads(FIXTURE.read_text())


def made_now(blob, later=600):
    return wc.parse_time(blob['generated_at']) + later


def synthetic(completion, hours=48, req=600.0, req_med=200.0, prompt=2400.0, macs=10):
    """A one-class, one-model file: `completion` tokens a request per hour (a list, newest last)."""
    pin, pout = 0.042, 0.22  # Gemma, $ per million tokens
    usd = [req * (prompt * pin + c * pout) / 1e6 for c in completion]
    n = len(completion)
    return {
        'schema': 1,
        'generated_at': '2026-10-24T01:00:55Z',
        'time': {'hour_start': '2026-10-22T02:00:00Z', 'hours': max(hours, n)},
        'pricing': {'models': {GEMMA: [pin, pout]}},
        'classes': ['M5 Pro|48'],
        'models': [GEMMA],
        'hourly': {
            'series': [
                {
                    'c': 0,
                    'm': 0,
                    't0': max(hours, n) - n,
                    'macs': [macs] * n,
                    'req_h': [req] * n,
                    'req_h_median': [req_med] * n,
                    'usd_h': usd,
                }
            ]
        },
        'network': {'prompt_tokens_per_request': [prompt] * max(hours, n)},
    }


class PublicFileTests(unittest.TestCase):
    def test_gemma_on_m5_pro_48_is_in_a_wave_and_qwen_9b_is_not(self):
        blob = fixture()
        w = wc.waves(blob, 'M5 Pro|48', made_now(blob))
        g, q = w['models'][GEMMA], w['models'][NINE]
        self.assertTrue(g['on'])
        self.assertEqual(g['basis'], 'class')
        self.assertLess(g['completion'], 20)  # 13.4 tokens a request
        self.assertGreater(g['usual'], 100)  # 112.8 the days before
        self.assertLess(g['ratio'], wc.WAVE_RATIO)
        self.assertEqual(g['factor'], wc.FACTOR_MIN)  # priced near nothing, as the Mac was paid
        self.assertFalse(q['on'])
        self.assertEqual(q['factor'], 1.0)
        self.assertEqual(wc.factor(w, GEMMA), wc.FACTOR_MIN)
        self.assertEqual(wc.factor(w, NINE), 1.0)
        self.assertEqual(w['at'], wc.parse_time('2026-10-24T00:00:00Z'))

    def test_a_class_without_a_row_reads_its_chip_and_another_chip_says_nothing_of_it(self):
        blob = fixture()
        w = wc.waves(blob, 'M5 Pro|64', made_now(blob))
        self.assertTrue(w['models'])
        self.assertEqual({e['basis'] for e in w['models'].values()}, {'chip'})
        # M4 Pro 48 GB: its own rows only (gpt-oss is there, M5 Pro's are not).
        m4 = wc.waves(blob, 'M4 Pro|48', made_now(blob))
        self.assertEqual({e['basis'] for e in m4['models'].values()}, {'class'})
        self.assertTrue(m4['models'][GEMMA]['on'])
        self.assertFalse(m4['models'][OSS]['on'])

    def test_a_stale_or_broken_file_says_nothing(self):
        blob = fixture()
        self.assertIsNone(wc.waves(blob, 'M5 Pro|48', made_now(blob, wc.STALE_SECONDS + 1)))
        self.assertIsNone(wc.waves(None, 'M5 Pro|48', made_now(blob)))
        self.assertIsNone(wc.waves(blob, None, made_now(blob)))
        self.assertIsNone(wc.waves({**blob, 'generated_at': 'yesterday'}, 'M5 Pro|48', made_now(blob)))
        self.assertIsNone(wc.waves({**blob, 'network': {}}, 'M5 Pro|48', made_now(blob)))
        self.assertIsNone(wc.waves(blob, 'M9 Ultra|512', made_now(blob)))
        # No price for a model: nothing said about it.
        bare = {**blob, 'pricing': {'models': {NINE: blob['pricing']['models'][NINE]}}}
        self.assertEqual(set(wc.waves(bare, 'M5 Pro|48', made_now(bare))['models']), {NINE})


class RuleTests(unittest.TestCase):
    def wave(self, recent, usual=100.0, **kw):
        blob = synthetic([usual] * 45 + list(recent), **kw)
        return wc.waves(blob, 'M5 Pro|48', made_now(blob))['models'][GEMMA]

    def test_two_of_the_newest_three_hours_under_sixty_percent_make_a_wave(self):
        self.assertTrue(self.wave([20, 30, 100])['on'])
        self.assertTrue(self.wave([100, 59, 20])['on'])
        self.assertFalse(self.wave([20, 100, 100])['on'])  # one hour is not a wave
        self.assertFalse(self.wave([60, 61, 100])['on'])  # at 60% of usual it is not one
        self.assertEqual(self.wave([20, 100, 100])['factor'], 1.0)

    def test_the_factor_is_the_hours_repriced_at_the_median_mac_and_the_shrunken_prompt(self):
        e = self.wave([20, 20, 20])
        r = 0.2
        file_usd = 600 * (2400 * 0.042 + 20 * 0.22) / 1e6
        adjusted = 200 * (2400 * r * 0.042 + 20 * 0.22) / 1e6
        self.assertAlmostEqual(e['factor'], round(adjusted / file_usd, 4), places=4)
        self.assertAlmostEqual(e['ratio'], 0.2, places=3)
        self.assertEqual((e['completion'], e['usual'], e['hours'], e['waveHours']), (20.0, 100.0, 3, 3))
        # An hour that is not a wave hour counts as 1 in the median.
        mixed = self.wave([20, 20, 100])
        self.assertAlmostEqual(mixed['factor'], e['factor'], places=4)
        self.assertEqual(self.wave([20, 100, 20])['waveHours'], 2)

    def test_the_factor_never_leaves_its_bounds(self):
        self.assertEqual(self.wave([0, 0, 0])['factor'], wc.FACTOR_MIN)
        # A median Mac busier than the mean (cannot be, but the file is not ours): never above 1.
        self.assertEqual(self.wave([50, 50, 50], req_med=5000.0)['factor'], 1.0)

    def test_the_newest_day_never_sets_the_usual_level(self):
        # A wave two days old: the newest 24 hours are left out of usual, so it still shows.
        blob = synthetic([100] * 30 + [20] * 30)
        e = wc.waves(blob, 'M5 Pro|48', made_now(blob))['models'][GEMMA]
        self.assertEqual(e['usual'], 100.0)
        self.assertTrue(e['on'])
        # Too little history before the newest day: nothing said.
        short = synthetic([100] * 10 + [20] * 3)
        self.assertEqual(wc.waves(short, 'M5 Pro|48', made_now(short))['models'], {})

    def test_hours_with_fewer_than_three_macs_are_left_out(self):
        blob = synthetic([100] * 45 + [20, 20, 20], macs=2)
        self.assertIsNone(wc.waves(blob, 'M5 Pro|48', made_now(blob)))

    def test_old_hours_do_not_speak_for_now(self):
        # The model's newest published hours are more than RECENT_SPAN_HOURS behind the file's.
        blob = synthetic([100] * 45 + [20, 20, 20])
        blob['models'].append(wc.__name__)  # a second row that is newer
        s = dict(blob['hourly']['series'][0])
        blob['hourly']['series'][0] = {**s, 't0': 0, **{k: v[:-10] for k, v in s.items() if isinstance(v, list)}}
        blob['hourly']['series'].append({**s, 'm': 1})
        blob['pricing']['models'][wc.__name__] = [0.042, 0.22]
        w = wc.waves(blob, 'M5 Pro|48', made_now(blob))
        self.assertNotIn(GEMMA, w['models'])
        self.assertTrue(w['models'][wc.__name__]['on'])


class ScaleTests(unittest.TestCase):
    W = {'models': {GEMMA: {'on': True, 'factor': 0.1}, OSS: {'on': True, 'factor': 0.4}, NINE: {'on': False, 'factor': 1.0}}}

    def test_with_the_serving_model_in_a_wave_another_is_priced_on_its_own(self):
        self.assertEqual(wc.other_scale(self.W, GEMMA, NINE, 0.2), 1.0)
        self.assertEqual(wc.other_scale(self.W, GEMMA, OSS, 0.2), 0.4)
        self.assertEqual(wc.other_scale(self.W, GEMMA, 'unknown', 0.2), 1.0)

    def test_without_one_the_ratio_stands_never_above_the_others_wave(self):
        self.assertEqual(wc.other_scale(self.W, NINE, GEMMA, 0.5), 0.1)
        self.assertEqual(wc.other_scale(self.W, NINE, OSS, 0.2), 0.2)
        self.assertEqual(wc.other_scale(None, GEMMA, NINE, 0.3), 0.3)
        self.assertEqual(wc.other_scale({}, GEMMA, NINE, 1.0), 1.0)

    def test_a_mac_paid_as_estimated_has_nothing_to_attribute(self):
        self.assertEqual(wc.other_scale(self.W, GEMMA, NINE, 1.0), 1.0)
        self.assertEqual(wc.other_scale(self.W, GEMMA, OSS, 1.0), 0.4)

    def test_odd_entries_read_as_no_wave(self):
        w = {'models': {GEMMA: {'on': True, 'factor': 'x'}, NINE: 'nope'}}
        self.assertEqual(wc.factor(w, GEMMA), 1.0)
        self.assertFalse(wc.on(w, NINE))
        self.assertFalse(wc.on({'models': []}, GEMMA))


class OverviewTests(unittest.TestCase):
    def test_the_card_gets_the_serving_model_and_the_factors_of_models_in_a_wave(self):
        blob = fixture()
        w = wc.waves(blob, 'M5 Pro|48', made_now(blob))
        v = collector.waves_view(w, GEMMA)
        self.assertEqual(v, {'serving': GEMMA, 'servingOn': True, 'models': {GEMMA: wc.FACTOR_MIN}})
        self.assertFalse(collector.waves_view(w, NINE)['servingOn'])
        self.assertIsNone(collector.waves_view(None, GEMMA))
        self.assertEqual(collector.waves_view(w, None)['serving'], None)

    def test_the_network_card_gets_what_macs_like_yours_are_handed_under_the_file_s_id(self):
        blob = fixture()
        w = wc.waves(blob, 'M5 Pro|48', made_now(blob))
        facts = {'models': {'gemma-4-26b': {'completion': 60}, NINE: {'completion': 2800}, 'other': None}}
        out = collector.class_answer_sizes(facts, w)
        self.assertEqual(out['models']['gemma-4-26b']['classWave'], {'completion': 13.4, 'usual': 112.8})
        self.assertNotIn('classWave', out['models'][NINE])  # not in a wave
        self.assertEqual(facts['models']['gemma-4-26b'], {'completion': 60})  # never changed in place
        self.assertIs(collector.class_answer_sizes(facts, None), facts)
        self.assertIsNone(collector.class_answer_sizes(None, w))


if __name__ == '__main__':
    unittest.main()
