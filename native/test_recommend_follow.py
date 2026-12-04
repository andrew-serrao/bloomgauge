"""The Manager runs Recommended (recommend.follow, ManagerControl.follow / set_following, decide
with a 'recommended' home): the target starts as what serves, moves only after Recommended has
named another model for 15 minutes, at most twice an hour and never straight back; your pick holds;
a move is kind 'recommend', so it gets every voluntary check and never the home return's fast
lane; and with it off nothing changes."""

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import bloom_events
import manager
import recommend
import switch_rules
import test_manager as tm

NOW = 1793000000.0
LEAD = recommend.LEAD_SECONDS


def found(model, usd=0.02, home=None):
    """recommend.pick's result naming `model`."""
    return {
        'model': model,
        'usdPerHour': usd,
        'low': usd / 3,
        'high': usd * 3,
        'label': 'Your recent pay',
        'tier': 'own',
        'home': home,
        'ranked': [],
    }


def follow(saved, best, current='a', usable=('a', 'b', 'c'), now=NOW, **kw):
    return recommend.follow(saved, found(best) if best else None, current, set(usable), now, **kw)


class FollowTests(unittest.TestCase):
    def test_turning_it_on_moves_nothing(self):
        s, moved = follow({'on': True, 'at': NOW}, 'b')
        self.assertFalse(moved)
        self.assertEqual(s['target'], {'model': 'a', 'since': NOW})
        self.assertEqual(s['lead'], {'model': 'b', 'since': NOW})  # its clock starts now
        self.assertTrue(s['on'])

    def test_with_nothing_serving_the_target_is_recommended_only_if_it_may_be_moved_to(self):
        s, moved = follow({'on': True}, 'b', current=None)
        self.assertFalse(moved)
        self.assertEqual(s['target'], {'model': 'b', 'since': NOW})
        s, _ = follow({'on': True}, 'b', current=None, usable=('a',))  # blocked: today's home
        self.assertNotIn('target', s)

    def test_moves_once_recommended_holds_for_the_lead_time(self):
        s, _ = follow({'on': True}, 'a')
        s, moved = follow(s, 'b', now=NOW + 60)
        self.assertFalse(moved)
        self.assertEqual(s['lead'], {'model': 'b', 'since': NOW + 60})
        s, moved = follow(s, 'b', now=NOW + 60 + LEAD - 1)
        self.assertFalse(moved)
        s, moved = follow(s, 'b', now=NOW + 60 + LEAD)
        self.assertTrue(moved)
        self.assertEqual(s['target'], {'model': 'b', 'since': NOW + 60 + LEAD})
        self.assertNotIn('lead', s)
        self.assertEqual(s['moves'], [{'from': 'a', 'to': 'b', 'at': NOW + 60 + LEAD}])

    def test_a_lead_that_changes_hands_or_lapses_starts_again(self):
        s, _ = follow({'on': True}, 'a')
        s, _ = follow(s, 'b', now=NOW + 60)
        s, _ = follow(s, 'c', now=NOW + 600)
        self.assertEqual(s['lead'], {'model': 'c', 'since': NOW + 600})
        s, _ = follow(s, 'a', now=NOW + 700)  # back to the target: no lead
        self.assertNotIn('lead', s)
        s, moved = follow(s, 'c', now=NOW + 600 + LEAD)
        self.assertFalse(moved)

    def test_never_more_than_two_moves_an_hour_nor_straight_back(self):
        s = {'on': True, 'target': {'model': 'b', 'since': NOW}, 'moves': [
            {'from': 'a', 'to': 'b', 'at': NOW - 600},
        ]}  # fmt: skip
        s, _ = follow(s, 'a', current='b', now=NOW)
        s, moved = follow(s, 'a', current='b', now=NOW + LEAD)
        self.assertFalse(moved)  # it left a 25 minutes ago
        self.assertEqual(recommend.follow_view(s, NOW + LEAD)['lead']['waiting'], 'back')
        s, moved = follow(s, 'a', current='b', now=NOW + 1200)
        self.assertTrue(moved)  # 30 minutes after it left
        s, _ = follow(s, 'c', current='a', now=NOW + 1300)
        s, moved = follow(s, 'c', current='a', now=NOW + 1300 + LEAD)
        self.assertFalse(moved)  # two moves in the last hour
        self.assertEqual(recommend.follow_view(s, NOW + 1300 + LEAD)['lead']['waiting'], 'limit')
        s, moved = follow(s, 'c', current='a', now=NOW + 3000)
        self.assertTrue(moved)  # the first move is an hour old

    def test_your_pick_holds_and_a_released_pick_starts_from_what_serves(self):
        s = {
            'on': True,
            'target': {'model': 'a', 'since': NOW},
            'lead': {'model': 'b', 'since': NOW},
        }
        s, moved = follow(s, 'b', current='c', held=True)
        self.assertFalse(moved)
        self.assertNotIn('target', s)
        self.assertNotIn('lead', s)
        s, moved = follow(s, 'b', current='c', now=NOW + 60)
        self.assertEqual(s['target'], {'model': 'c', 'since': NOW + 60})
        self.assertFalse(moved)

    def test_a_trip_or_repair_freezes_the_target(self):
        s = {
            'on': True,
            'target': {'model': 'a', 'since': NOW},
            'lead': {'model': 'b', 'since': NOW},
        }
        s, moved = follow(s, 'b', current='c', now=NOW + LEAD, frozen=True)
        self.assertFalse(moved)
        self.assertEqual(s['target']['model'], 'a')
        self.assertNotIn('lead', s)
        s, _ = follow({'on': True}, 'b', current='c', frozen=True)
        self.assertNotIn('target', s)  # the trip ends as it began

    def test_a_target_it_may_no_longer_move_to_gives_way_to_what_serves(self):
        s = {'on': True, 'target': {'model': 'b', 'since': NOW - 60}}
        s, moved = follow(s, 'b', current='a', usable=('a', 'c'))
        self.assertFalse(moved)
        self.assertEqual(s['target'], {'model': 'a', 'since': NOW})
        # ...but the serving model stays the target whatever its row says
        s, _ = follow({'on': True, 'target': {'model': 'a', 'since': NOW}}, 'a', usable=('c',))
        self.assertEqual(s['target']['since'], NOW)

    def test_no_lead_for_a_model_it_may_not_move_to_or_without_a_recommendation(self):
        s = {
            'on': True,
            'target': {'model': 'a', 'since': NOW},
            'lead': {'model': 'b', 'since': NOW},
        }
        self.assertNotIn('lead', follow(s, 'b', usable=('a',))[0])
        self.assertNotIn('lead', follow(s, None)[0])

    def test_home_of_carries_the_targets_estimate(self):
        s = {'on': True, 'target': {'model': 'b', 'since': NOW}}
        self.assertEqual(
            recommend.home_of(s),
            {'model': 'b', 'source': recommend.SOURCE, 'at': NOW},
        )
        home = recommend.home_of(s, found('a', home={'model': 'b', 'usdPerHour': 0.01}))
        self.assertEqual(home['usdPerHour'], 0.01)
        self.assertIsNone(recommend.home_of({'on': True}))


def follow_context(current, target='b', lead=None, usd=0.0204):
    c = tm.context(current, target)
    c['home'] = {
        'model': target,
        'source': recommend.SOURCE,
        'at': tm.NOW - 600,
        'usdPerHour': usd,
        'label': 'Your recent pay',
    }
    state = {'on': True, 'target': {'model': target, 'since': tm.NOW - 600}}
    if lead:
        state['lead'] = {'model': lead, 'since': tm.NOW - 60}
    c['following'] = {'state': state, 'moved': False}
    return c


class FollowDecideTests(unittest.TestCase):
    def decide(self, current, mode='off', **kw):
        original = switch_rules.settings_of
        with (
            patch.object(switch_rules, 'settings_of', lambda st: {**original(st), 'mode': mode}),
            patch.object(switch_rules, 'propose', Mock(return_value=None)) as propose,
        ):
            state = {'mode': 'demand', 'demandPolicy': tm.policy()}
            d = manager.decide(tm.base_view(), state, follow_context(current, **kw), tm.NOW)
        return d, propose

    def test_running_it_starts_no_trip_without_custom_rules(self):
        # The evidence lane and Standard went with the home model (1.66): nothing else proposes.
        d, propose = self.decide('b')
        self.assertIsNone(d['target'])
        self.assertEqual(d['manager']['action'], 'hold')
        self.assertTrue(d['reason'].startswith('Running the recommended model b'), d['reason'])
        self.assertIn('about $0.020/h here: your recent pay', d['reason'])
        propose.assert_not_called()
        self.assertEqual(d['followState']['target']['model'], 'b')
        self.assertEqual(d['manager']['following']['target'], 'b')
        self.assertNotIn('home model', d['reason'])

    def test_your_own_switch_rules_still_leave_from_it(self):
        _, propose = self.decide('b', mode='custom')
        propose.assert_called_once()

    def test_a_move_to_it_is_kind_recommend_never_the_fast_lane(self):
        d, _ = self.decide('a')
        self.assertEqual((d['target'], d['kind']), ('b', recommend.KIND))
        self.assertEqual(d['manager']['action'], 'move')
        self.assertTrue(d['reason'].startswith('Moving to the recommended model b'), d['reason'])

    def test_the_lead_is_told(self):
        d, _ = self.decide('b', lead='c')
        self.assertIn('c is now recommended. If it stays ahead until', d['reason'])
        self.assertEqual(d['manager']['following']['lead']['model'], 'c')

    def test_without_a_look_it_reads_on_with_no_target(self):
        # Following is always on since the home model went (1.66).
        state = {'mode': 'demand', 'demandPolicy': tm.policy()}
        d = manager.decide(tm.base_view(), state, tm.context('a'), tm.NOW)
        self.assertEqual(d['manager']['following'], {
            'on': True, 'target': None, 'since': None, 'lead': None, 'moves': 0,
        })  # fmt: skip
        self.assertNotIn('followState', d)
        json.dumps(d['manager'], allow_nan=False)


class ManagerFollowTests(tm.Harness):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log_dir = tmp.name
        bloom_events.reset(log_dir=self.log_dir, clock=lambda: self.now)
        self.addCleanup(bloom_events.reset)
        self.estimates = {'a': est(0.008), 'b': est(0.020)}
        original = recommend.gather
        self.addCleanup(setattr, recommend, 'gather', original)
        recommend.gather = lambda *a: copy.deepcopy(self.estimates)
        earned = {'a': {'minutes': tm.minutes(0.108, 96, self.now)}}
        self.o.demand_auto.evidence = Mock(return_value=(earned, {}))
        self.rows = [dict(tm.row('a'), downloaded=True), dict(tm.row('b'), downloaded=True)]

    def decide(self, offset, current='a'):
        now = self.now + offset
        raw = {**self.o.raw, 'advertised_models': [current]}
        view = {**tm.base_view(), 'currentModel': current, 'policy': tm.policy()}
        d = self.o.manager.decide(
            view, copy.deepcopy(self.o.state), self.o.live, raw, self.rows, now
        )
        self.o.manager.remember(d, now)
        return d

    def lines(self):
        path = Path(self.log_dir) / 'events.log'
        return path.read_text().splitlines() if path.exists() else []

    def test_on_it_moves_to_recommended_after_the_lead_and_by_the_checked_lane(self):
        d = self.decide(0)  # always on: the first look starts from what serves
        self.assertIsNone(d['target'])
        self.assertIn('b is now recommended', d['reason'])
        self.assertEqual(self.o.state['manager']['recommended']['target']['model'], 'a')
        self.assertEqual(self.o.state['manager']['home']['model'], 'a')  # today's, kept
        d = self.decide(LEAD - 60)
        self.assertIsNone(d['target'])
        d = self.decide(LEAD + 60)
        self.assertEqual((d['target'], d['kind']), ('b', recommend.KIND))
        saved = self.o.state['manager']
        self.assertEqual(saved['recommended']['target']['model'], 'b')
        self.assertEqual((saved['home']['model'], saved['home']['source']), ('b', recommend.SOURCE))
        self.assertTrue(any('The recommended model is now b' in e for e in self.events('manager')))
        self.assertTrue(any(' recommend.move model=b previous=a' in x for x in self.lines()))
        # A failed move restores what served first, then the target (recover's order).
        home = self.o.manager.home(self.o.state, self.o.live, 'a', self.now + LEAD + 60)
        self.assertEqual((home['model'], home['source']), ('b', recommend.SOURCE))
        # The 3-second poll shows the target too, so the card doesn't flip back to today's home.
        summary = manager.control_summary(self.o.state, None, None, self.now + LEAD + 60)
        self.assertEqual((summary['home'], summary['homeSource']), ('b', recommend.SOURCE))

    def test_a_recommend_decision_waits_for_the_confirmation(self):
        self.o.manager.set_following(True, self.now)
        self.decide(0)
        d = self.decide(LEAD + 60)
        self.assertEqual(d['kind'], recommend.KIND)
        self.o.state['lastSwitchAt'] = self.now - 4000
        self.o.demand_decision = Mock(
            side_effect=lambda now, *a, **k: {**copy.deepcopy(d), 'at': now, 'sourceAt': now}
        )
        del self.o.tick_demand
        self.o.tracking = Mock(return_value={'counting': True})
        self.o.switch = Mock()
        self.at(LEAD + 120)
        self.o.switch.assert_not_called()  # unlike a return home: confirmation first
        self.assertEqual(self.o.state['demandProposal']['model'], 'b')

    def test_a_battery_pause_restarts_the_lead_and_the_card_says_paused(self):
        # #136's Pause on battery: its tick is off, so the lead's clock must not run through it.
        self.o.manager.set_following(True, self.now)
        self.decide(0)
        self.assertEqual(self.o.state['manager']['recommended']['lead']['model'], 'b')
        pause = Mock(holds=Mock(return_value=True), ended_lately=Mock(return_value=True))
        self.o.pause_on_battery = pause
        summary = self.o.manager.summary(self.o.state, self.o.raw, self.now + 60)
        self.assertEqual(summary['followPaused'], 'paused')  # who holds it can't be told
        words = {'battery': 'On battery.', 'user': 'By you.'}
        pause.pick_refusal = Mock(return_value='By you.')
        with patch.dict(sys.modules, {'guardian_pause': Mock(PICK_REFUSAL=words)}):
            summary = self.o.manager.summary(self.o.state, self.o.raw, self.now + 60)
        self.assertEqual(summary['followPaused'], 'user')  # Pause now, not the battery
        d = self.decide(LEAD + 60)  # the first look after a long pause: no move, the lead restarts
        self.assertIsNone(d['target'])
        self.assertNotIn('lead', self.o.state['manager']['recommended'])
        pause.holds.return_value = pause.ended_lately.return_value = False
        self.assertNotIn('followPaused', self.o.manager.summary(self.o.state, self.o.raw, self.now))
        self.decide(LEAD + 120)
        self.assertEqual(
            self.o.state['manager']['recommended']['lead']['since'], self.now + LEAD + 120
        )
        pause.holds.side_effect = RuntimeError('unreadable')  # never stops the Manager
        self.assertNotIn('followPaused', self.o.manager.summary(self.o.state, self.o.raw, self.now))

    def test_your_pick_holds_while_it_is_on(self):
        self.o.manager.set_following(True, self.now)
        self.decide(0)
        self.o.state['manager']['home'] = manager.pin('a', self.now)
        self.decide(60)
        d = self.decide(LEAD + 120)
        self.assertIsNone(d['target'])
        self.assertTrue(d['reason'].startswith('Holding your pick a'), d['reason'])
        self.assertNotIn('target', self.o.state['manager']['recommended'])

    def test_a_home_chosen_before_following_was_turned_on_lets_go(self):
        # Oct 29, 582d15c9: a 1.65 "Home model" (chosen Oct 27) outlived Follow Recommended
        # turned on, so following never had a target and the Mac stayed on it.
        m = self.o.state.setdefault('manager', {})
        m['home'] = manager.chosen_home('a', self.now - 86400)
        m['recommended'] = {'on': True, 'at': self.now - 600}
        d = self.decide(0)
        self.assertNotIn('home', self.o.state['manager'])  # let go once, by remember()
        self.assertEqual(self.o.state['manager']['lastAction']['action'], 'unpin')
        self.assertTrue(any(' recommend.release model=a' in x for x in self.lines()))
        self.decide(60)
        d = self.decide(LEAD + 120)
        self.assertEqual((d['target'], d['kind']), ('b', recommend.KIND))

    def test_a_model_chosen_after_following_was_turned_on_still_holds(self):
        m = self.o.state.setdefault('manager', {})
        m['recommended'] = {'on': True, 'at': self.now - 600}
        m['home'] = manager.chosen_home('a', self.now - 60)
        self.decide(0)
        d = self.decide(LEAD + 120)
        self.assertIsNone(d['target'])
        self.assertEqual(self.o.state['manager']['home']['source'], manager.CHOSEN_SOURCE)

    def test_turning_the_manager_off_keeps_the_choice_but_not_the_target(self):
        self.o.manager.set_following(True, self.now)
        self.decide(0)
        manager.release(self.o.state)
        self.assertEqual(self.o.state['manager']['recommended'], {'on': True})

    def test_turning_it_off_is_refused_and_it_keeps_following(self):
        self.decide(0)
        with self.assertRaisesRegex(ValueError, 'choose A model you pick'):
            self.o.manager.set_following(False, self.now + 60)
        d = self.decide(LEAD + 60)
        self.assertEqual((d['target'], d['kind']), ('b', recommend.KIND))

def est(usd):
    return {
        'usdPerHour': usd,
        'low': usd / 3,
        'high': usd * 3,
        'tier': 'own',
        'label': 'Your recent pay',
        'switchable': True,
        'asOf': NOW,
    }


class FailedTargetTests(unittest.TestCase):
    """A move to Recommended's target that fails is an automatic choice like any other: blocked
    24 h (then 48, 96), so following gives way to what serves instead of retrying it as home."""

    def hold(self, home, model):
        m = {'home': dict(home)}
        manager.ManagerControl.hold_target(None, m, model, 1000)
        return m

    def test_a_failed_move_to_the_target_blocks_it(self):
        m = self.hold({'model': 'q', 'source': recommend.SOURCE, 'at': 1}, 'q')
        self.assertEqual(m['blocked'], {'q': 1000 + manager.BLOCK_SECONDS})
        self.assertNotIn('homeRetry', m)

    def test_a_home_and_a_pin_still_retry_as_before(self):
        m = self.hold({'model': 'a', 'source': 'history', 'at': 1}, 'a')
        self.assertEqual(m['homeRetry']['model'], 'a')
        self.assertNotIn('blocked', m)
        m = self.hold({'model': 'a', 'source': 'manual', 'at': 1}, 'a')
        self.assertEqual(m['home']['failures'], 1)
        self.assertNotIn('blocked', m)


class FollowControlTests(unittest.TestCase):
    def test_the_request_takes_on_or_off(self):
        from optimizer_control import OptimizerControl

        control = OptimizerControl.__new__(OptimizerControl)
        for bad in (
            {'action': 'follow-recommended', 'on': 1, 'requestId': 'x', 'expectedControl': 'v'},
            {'action': 'follow-recommended', 'on': True, 'requestId': 'x'},
            {
                'action': 'follow-recommended',
                'on': True,
                'requestId': 'not-a-uuid',
                'expectedControl': 'v',
            },
        ):
            with self.assertRaises(ValueError):
                control.follow_action(bad)


if __name__ == '__main__':
    unittest.main()
