"""Removing the home model (Andrew, Oct 27; trial ended Oct 29): the one-time move of saved state
(Optimizer.recommend_by_default), what is refused now, and a failed move to Recommended's target."""

import unittest

import manager
import recommend
import switch_rules
import test_provider_control
from optimizer import HOME_REVISION, RETIRED_MANAGER_KEYS


class RecommendByDefaultTests(unittest.TestCase):
    setUp = test_provider_control.ProviderTests.setUp
    tearDown = test_provider_control.ProviderTests.tearDown
    write_plist = test_provider_control.ProviderTests.write_plist
    run_cli = test_provider_control.ProviderTests.run_cli

    def fresh(self, manager=None, rules=None):
        self.o.state['manager'] = manager if manager is not None else {}
        self.o.state.pop('homeRevision', None)
        if rules is not None:
            self.o.state[switch_rules.STATE_KEY] = rules

    def test_following_turns_on_once(self):
        self.fresh({'recommended': {'on': False, 'at': 5}})
        self.assertTrue(self.o.recommend_by_default(1000))
        self.assertEqual(
            self.o.state['manager']['recommended'], {'on': True, 'at': 1000, 'by': 'upgrade'}
        )
        self.assertEqual(self.o.state['homeRevision'], HOME_REVISION)
        # Once: a second run changes nothing.
        self.o.state['manager']['recommended'] = {'on': False, 'at': 2000}
        self.assertFalse(self.o.recommend_by_default(3000))
        self.assertEqual(self.o.state['manager']['recommended'], {'on': False, 'at': 2000})
        # And following holds whatever is saved: there is no off any more.
        self.assertTrue(recommend.following(self.o.state['manager']))

    def test_already_following_keeps_its_state(self):
        saved = {'on': True, 'at': 7, 'target': {'model': 'a', 'since': 7}}
        self.fresh({'recommended': dict(saved)})
        self.assertFalse(self.o.recommend_by_default(1000))
        self.assertEqual(self.o.state['manager']['recommended'], saved)

    def test_your_pick_stays_yours(self):
        home = {'model': 'a', 'source': 'chosen', 'at': 1}
        self.fresh({'home': dict(home)})
        self.assertTrue(self.o.recommend_by_default(1000))
        self.assertEqual(self.o.state['manager']['home'], home)
        # ... and stale_choice keeps it: the upgrade turned following on, not you (Andrew, Oct 29).
        self.assertFalse(manager.stale_choice(self.o.state['manager']))
        self.o.state['manager']['recommended'] = {'on': True, 'at': 1000}  # you turned it on
        self.assertTrue(manager.stale_choice(self.o.state['manager']))

    def test_a_new_mac_follows_from_the_start(self):
        self.o.state.pop('manager', None)
        self.o.state.pop('homeRevision', None)
        self.assertTrue(self.o.recommend_by_default(1000))
        self.assertEqual(
            self.o.state['manager']['recommended'], {'on': True, 'at': 1000, 'by': 'upgrade'}
        )

    def test_the_removed_lanes_saved_state_goes(self):
        saved = {key: {'x': 1} for key in RETIRED_MANAGER_KEYS}
        kept = {'blocked': {'b': 2000}, 'excursionHolds': {'c': 2000}, 'lastGood': {'model': 'a'}}
        self.fresh({**saved, **kept})
        self.o.recommend_by_default(1000)
        m = self.o.state['manager']
        for key in RETIRED_MANAGER_KEYS:
            self.assertNotIn(key, m)
        for key, value in kept.items():
            self.assertEqual(m[key], value)

    def test_standard_becomes_off_and_custom_rules_stay(self):
        rules = {'a': {'allowed': True, 'switchAt': 1.0, 'backBelow': 0.5, 'holdMinutes': 20}}
        self.fresh({}, {'version': 1, 'revision': 4, 'mode': 'manager', 'rules': dict(rules)})
        self.o.recommend_by_default(1000)
        saved = self.o.state[switch_rules.STATE_KEY]
        self.assertEqual((saved['mode'], saved['revision'], saved['rules']), ('off', 4, rules))
        self.fresh({}, {'version': 1, 'revision': 4, 'mode': 'custom', 'rules': dict(rules)})
        self.o.recommend_by_default(1000)
        self.assertEqual(self.o.state[switch_rules.STATE_KEY]['mode'], 'custom')

    def test_a_standard_save_from_an_older_build_reads_as_off(self):
        settings, fixed = switch_rules.repaired(
            {'version': 1, 'revision': 1, 'mode': 'manager', 'rules': {}}
        )
        self.assertEqual((settings['mode'], fixed), ('off', []))  # a rename, not a repair
        with self.assertRaisesRegex(ValueError, 'Choose Off or Custom rules.'):
            switch_rules.validate({'mode': 'manager', 'rules': {}})


class RefusedTests(unittest.TestCase):
    def test_turning_recommended_off_is_refused_with_the_way_to_keep_one_model(self):
        control = manager.ManagerControl.__new__(manager.ManagerControl)
        with self.assertRaisesRegex(ValueError, 'choose A model you pick'):
            control.set_following(False, 1000)


class FailedTargetTests(unittest.TestCase):
    def hold(self, home, model):
        m = {'home': dict(home)}
        manager.ManagerControl.hold_target(None, m, model, 1000)
        return m

    def test_a_failed_move_to_recommendeds_target_blocks_it(self):
        """The target is an automatic choice: blocked 24 h, so following gives way to what serves
        instead of trying it again as home every hour."""
        m = self.hold({'model': 'q', 'source': recommend.SOURCE, 'at': 1}, 'q')
        self.assertEqual(m['blocked'], {'q': 1000 + manager.BLOCK_SECONDS})
        self.assertNotIn('homeRetry', m)

    def test_your_pick_and_the_model_it_ran_still_retry_as_home(self):
        m = self.hold({'model': 'a', 'source': 'current', 'at': 1}, 'a')
        self.assertEqual(m['homeRetry']['model'], 'a')
        self.assertNotIn('blocked', m)
        m = self.hold({'model': 'a', 'source': 'manual', 'at': 1}, 'a')
        self.assertEqual(m['home']['failures'], 1)
        self.assertNotIn('blocked', m)


if __name__ == '__main__':
    unittest.main()
