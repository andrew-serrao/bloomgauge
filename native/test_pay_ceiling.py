"""The Kept busy ceiling in Python: the same cases as lib/pay-estimate.test.mjs."""

import unittest

import pay_ceiling as pc

QWEN = 'EigenLabs/Qwen3.8-27B-4bit-mtp'
T0 = 1_760_000_400  # a UTC ten-minute boundary


def session(sid, models, start, rates):
    """One session of one-minute samples from `start`, each at the given tokens a second."""
    return {
        'sessions': [{'id': sid, 'models': models}],
        'samples': [
            {'at': start + i * 60, 'rate60': r, 'sessionId': sid} for i, r in enumerate(rates)
        ],
    }


class StretchTests(unittest.TestCase):
    def test_a_busy_stretch_is_ten_minutes_of_one_model_with_output_every_minute(self):
        into = {}
        # The first reading of the session is left out; then nine busy minutes at 20 tokens a second.
        pc.collect_stretches(session(1, [QWEN], T0, [20] * 10), into)
        self.assertEqual(into[QWEN], [1200])
        # A minute with no output: not a busy stretch.
        pc.collect_stretches(session(2, [QWEN], T0, [20, 20, 20, 0, 20, 20, 20, 20, 20, 20]), into)
        # Two models loaded at once share the Mac: left out.
        pc.collect_stretches(session(3, [QWEN, 'gemma-4-26b'], T0, [40] * 10), into)
        # Too few readings in the stretch (a hole): left out.
        pc.collect_stretches(session(4, [QWEN], T0, [20] * 5 + [None] * 5), into)
        self.assertEqual(into[QWEN], [1200])
        self.assertEqual(len(into), 1)
        for bad in (None, {}, {'samples': 'x'}):
            pc.collect_stretches(bad, into)
        self.assertEqual(into[QWEN], [1200])

    def test_the_peak_needs_an_hour_of_busy_stretches_and_is_their_90th_percentile(self):
        rates = [800, 900, 1000, 1100, 1200, 3000]
        self.assertEqual(pc.model_peaks({QWEN: rates[:5]}), {})
        # Nearest rank: the 90th percentile of six is the sixth.
        self.assertEqual(pc.model_peaks({QWEN: rates}), {QWEN: 3000})
        self.assertEqual(pc.model_peaks({QWEN: [1000] * 9 + [9000]}), {QWEN: 1000})


class CeilingTests(unittest.TestCase):
    def test_output_an_hour_at_the_list_price_with_prompts_at_the_networks_ratio(self):
        usd = pc.ceiling_usd(1500, 0.035, 2.2, 6.7)
        self.assertAlmostEqual(usd, 90000 * (2.2 + 6.7 * 0.035) / 1e6, places=12)
        for args in (
            (None, 0.035, 2.2, 6.7),
            (0, 0.035, 2.2, 6.7),
            (1500, None, 2.2, 6.7),
            (1500, 0.035, 2.2, -1),
        ):
            self.assertIsNone(pc.ceiling_usd(*args))

    def test_prompt_tokens_per_output_token(self):
        self.assertAlmostEqual(pc.prompt_per_output(15.95e9, 2.37e9), 6.73, places=2)
        self.assertIsNone(pc.prompt_per_output(5, 0))
        self.assertIsNone(pc.prompt_per_output(None, 5))


if __name__ == '__main__':
    unittest.main()
