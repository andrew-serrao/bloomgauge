"""Darkbloom's own load-admission figures in the load budget (model_combinations.provider_room and
constrain; PR #10's live capacity gate): they can only make a load wait, never admit one
BloomGauge's estimate refuses. Without a room to read (an older provider, a load under way, odd
figures) the estimate stands alone, as before, so a stuck reading never strands a restore."""

import math
import unittest

import model_combinations as mc
from optimizer import memory_budget

HW = {'memoryTotalGB': 256.0, 'memoryAvailableGB': 150.0}
PROVIDER = {'memoryGB': 40.0}
RESERVE = 25.6  # 10% of 256 GB


def cap(**kw):
    return {
        'load_usable_gb': 120.0,
        'free_for_load_gb': 140.0,
        'load_headroom_gb': 6.0,
        'gpu_memory_active_gb': 40.0,
        'gpu_memory_cache_gb': 2.0,
        **kw,
    }


class ProviderRoomTests(unittest.TestCase):
    def room(self, capacity, resident=40.0, cache=2.0):
        return mc.provider_room(capacity, 256.0, RESERVE, resident, cache)

    def test_usable_room_plus_what_the_switch_unloads_plus_the_reserve(self):
        self.assertEqual(self.room(cap()), 120.0 + 40.0 + 2.0 + RESERVE)

    def test_over_committed_usable_room_still_counts_what_the_switch_unloads(self):
        self.assertAlmostEqual(self.room(cap(load_usable_gb=-10.0)), -10.0 + 42.0 + RESERVE)
        self.assertEqual(self.room(cap(load_usable_gb=-90.0)), RESERVE)  # never below nothing

    def test_without_usable_room_free_plus_headroom(self):
        self.assertAlmostEqual(self.room(cap(load_usable_gb=None)), 140.0 + 6.0 + RESERVE)

    def test_never_more_than_memory_less_the_reserve(self):
        self.assertEqual(self.room(cap(load_usable_gb=900.0)), 256.0)

    def test_no_room_to_read_leaves_the_estimate_alone(self):
        for capacity in (
            None,
            {},
            'odd',
            {'gpu_memory_cache_gb': 2.0},  # an older provider
            cap(load_transition_active=True),  # mid-load figures
            cap(load_usable_gb='a lot', free_for_load_gb=None),
            cap(load_usable_gb=None, free_for_load_gb=-1.0),
            cap(load_usable_gb=math.nan, free_for_load_gb=math.inf),
        ):
            self.assertIsNone(self.room(capacity), capacity)
        self.assertIsNone(self.room(cap(), resident=None))


class ConstrainTests(unittest.TestCase):
    BUDGET = {'afterUnloadGB': 190.0, 'requiredGB': 120.0, 'reserveGB': RESERVE}

    def constrain(self, capacity):
        return mc.constrain(dict(self.BUDGET), capacity, 256.0, 40.0, 2.0)

    def test_the_smaller_room_wins_and_required_stays(self):
        out = self.constrain(cap(load_usable_gb=60.0))
        self.assertAlmostEqual(out['afterUnloadGB'], 60.0 + 42.0 + RESERVE)
        self.assertEqual(out['requiredGB'], 120.0)
        self.assertEqual(out['estimatedAfterUnloadGB'], 190.0)

    def test_more_room_by_darkbloom_never_raises_the_estimate(self):
        out = self.constrain(cap(load_usable_gb=200.0))
        self.assertEqual(out['afterUnloadGB'], 190.0)
        self.assertGreater(out['providerAfterUnloadGB'], 190.0)

    def test_without_a_room_the_budget_is_unchanged_and_none_stays_none(self):
        self.assertEqual(self.constrain(None), self.BUDGET)
        self.assertEqual(self.constrain(cap(load_transition_active=True)), self.BUDGET)
        self.assertIsNone(mc.constrain(None, cap(), 256.0, 40.0, 2.0))


class BudgetTests(unittest.TestCase):
    def test_a_model_budget_takes_the_smaller_room(self):
        alone = memory_budget(HW, PROVIDER, 'm', 30.0, 2.0, 0, RESERVE)
        tight = memory_budget(HW, PROVIDER, 'm', 30.0, 2.0, 0, RESERVE, cap(load_usable_gb=10.0))
        self.assertEqual(alone['afterUnloadGB'], 150.0 + 40.0 + 2.0)
        self.assertAlmostEqual(tight['afterUnloadGB'], 10.0 + 42.0 + RESERVE)
        self.assertEqual(tight['requiredGB'], alone['requiredGB'])
        self.assertEqual(memory_budget(HW, PROVIDER, 'm', 30.0, 2.0, 0, RESERVE, None), alone)

    def test_a_pair_budget_takes_the_smaller_room(self):
        args = (HW, PROVIDER, ['a', 'b'], [30.0, 40.0], 2.0, RESERVE)
        alone = mc.pair_budget(*args)
        tight = mc.pair_budget(*args, cap(load_usable_gb=10.0))
        self.assertAlmostEqual(tight['afterUnloadGB'], 10.0 + 42.0 + RESERVE)
        self.assertEqual(tight['requiredGB'], alone['requiredGB'])
        self.assertEqual(mc.pair_budget(*args, cap(load_transition_active=True)), alone)


if __name__ == '__main__':
    unittest.main()
