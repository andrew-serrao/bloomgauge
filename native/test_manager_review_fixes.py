"""Regressions from the beta 41 control-path review (Sep 27 2026): deferred moves and
reloads, resting pairs, battery-exempt cache recovery, the stall ladder, the watchdog's
early retry, Start's memory check, idle-timeout settings and the restore grace. Every
provider command is mocked.
"""

import copy
import itertools
import time
import unittest
from unittest.mock import Mock, patch

import manager
import stall_recovery as sr
import test_demand_controller as controller
import test_manager as tm
import test_optimizer as fixtures
import test_provider_control as pc
import test_prewarm as warm_fixtures
from model_combinations import selection_key
from optimizer import DemandDeferred, NothingSent, Optimizer
from prewarm import WarmupDeferred
from test_fixtures_demand import decision as base_view
from test_manager_control_path import NEMOTRON, idle_policy

PAIR = selection_key(['a', 'b'])


class ManagerDecisionHarness(tm.Harness):
    """The real demand tick and switch path, with the legacy evaluation stubbed."""

    def setUp(self):
        super().setUp()
        del self.o.tick_demand
        self.o.demand_auto.evaluate = Mock(side_effect=self.legacy)
        self.o.demand_auto.evidence = Mock(return_value=({}, {}))

    def legacy(self, account, device, rows, current, raw, rules, now, *args, **kwargs):
        d = base_view()
        d.update(at=now, currentModel=current, policy=rules, target=None, kind=None)
        return d


# --- 1: a deferred return home is not retried every tick ------------------------------


class DeferredHomeTests(ManagerDecisionHarness):
    def setUp(self):
        super().setUp()
        # current is a (warm, counting); the saved home is b (a pin, so it stays home)
        self.o.state['manager']['home'] = manager.pin('b', self.now - 7200)
        self.o.state['lastSwitchAt'] = self.now - 4000
        self.o.purge_before_load = Mock(return_value=False)

    def test_a_deferred_return_home_waits_a_growing_time(self):
        self.o.verify_local_target = Mock(
            side_effect=DemandDeferred('The selected model’s local files could not be verified.')
        )
        dispatched = []
        for offset in range(0, 901, 15):
            before = self.o.verify_local_target.call_count
            self.at(offset)
            if self.o.verify_local_target.call_count > before:
                dispatched.append(offset)
        # 1, 2, 4 and 8 minutes apart (was every 15-s tick: 21 in the first 5 minutes)
        self.assertEqual(dispatched, [0, 60, 180, 420, 900])
        self.assertEqual(len(self.events('switch-deferred')), 5)
        self.assertEqual(self.o.state['manager']['deferred']['count'], 5)
        self.assertEqual(self.o.state['mode'], 'demand')
        # A move that goes through clears the wait.
        self.o.verify_local_target = Mock()
        self.at(1800)
        self.assertEqual([c.args[0] for c in self.o.command.call_args_list], ['b'])
        self.assertNotIn('deferred', self.o.state['manager'])
        self.assertNotIn('retryAt', self.o.state['manager'])

    def test_a_home_whose_template_failed_is_never_dispatched(self):
        self.o.verify_local_target = Mock()
        for row in self.o.local:
            if row['id'] == 'b':
                row['template_render_ok'] = False
        self.ticks(0, 300, 15)
        self.o.verify_local_target.assert_not_called()
        self.o.purge_before_load.assert_not_called()
        self.assertIn('chat template failed', self.o.detail)
        # The serving model is never marked unavailable for it.
        rows = self.o.candidates({}, {}, self.o.live, {})
        self.assertTrue(next(r for r in rows if r['id'] == 'a')['available'])


# --- 2 and 9: a reload that sent nothing is not an attempt ----------------------------


class DeferredReloadTests(tm.Harness):
    def test_a_deferred_watchdog_reload_is_not_a_failed_restore(self):
        self.o.perform_prewarm = Mock(
            side_effect=[
                WarmupDeferred('Waiting for fresh local readings.', code='readiness-changed'),
                True,
            ]
        )
        self.dark()
        self.ticks(0, 600)
        m = self.o.state['manager']
        self.assertEqual(self.loads(), ['a'])
        self.assertEqual(m['watchdog'].get('attempts', 0), 0)
        for key in ('homeRetry',):
            self.assertNotIn(key, m)
        self.assertNotIn('lastSwitchFailure', self.o.state)
        self.assertNotIn('lastSwitchResult', self.o.state)
        self.assertEqual(self.events('failed'), [])
        self.assertNotIn('never loaded after the switch', self.o.detail)
        self.at(630)  # the 60-second retry wait
        self.assertEqual(self.loads(), ['a'])
        self.at(660)
        # Retried as a reload (not escalated to a restart), and it worked.
        self.assertEqual((self.restores(), self.loads()), ([], ['a', 'a']))
        self.assertEqual(self.o.state['lastSwitchResult']['outcome'], 'recovered')

    def test_reloads_deferred_again_and_again_fall_back_to_a_restart(self):
        self.o.perform_prewarm = Mock(
            side_effect=WarmupDeferred('Waiting for supported models.', code='readiness-changed')
        )
        self.dark()
        self.ticks(0, 1200)
        self.assertEqual(len(self.loads()), manager.RELOAD_DEFERRALS)
        self.assertEqual(self.restores(), ['a'])
        self.assertEqual(self.events('failed'), [])

    def test_a_watchdog_reload_without_a_local_endpoint_is_a_restart(self):
        self.o.read_options.return_value = ('a', ['--port', '8000'], {})
        self.dark()
        self.ticks(0, 600)
        self.assertEqual((self.restores(), self.loads()), (['a'], []))

    # --- G4 (Oct 14): a reload Darkbloom turns away again and again, with room to spare ---

    @staticmethod
    def turned_away():
        """The endpoint's 429/503: Darkbloom itself would not admit the warm-up."""
        return WarmupDeferred(
            'Darkbloom temporarily could not admit the warm-up.', code='warmup-capacity'
        )

    def test_reloads_darkbloom_turns_away_with_room_fall_back_to_a_restart_sooner(self):
        self.o.perform_prewarm = Mock(side_effect=self.turned_away())
        self.dark()
        self.ticks(0, 1200)
        self.assertEqual(len(self.loads()), manager.RELOAD_REFUSALS)
        self.assertEqual(self.restores(), ['a'])
        self.assertEqual(self.events('failed'), [])
        # Said once, with the restart it started, so the history shows why it came early.
        said = [e for e in self.events('manager') if 'turned the reload of a away' in e]
        self.assertEqual(len(said), 1, self.events('manager'))
        self.assertIn('away 2 times', said[0])
        self.assertIn('restarts it instead of trying again', said[0])

    def test_refusals_without_room_keep_all_the_tries(self):
        # The model fits only with the file-cache cleanup's credit: a retry may still help.
        real = self.o.selection_budget
        self.o.selection_budget = Mock(
            side_effect=lambda *a, **k: {**real(*a, **k), 'afterUnloadGB': 18.0}
        )
        self.o.purge_credit = Mock(return_value=10)
        self.o.perform_prewarm = Mock(side_effect=self.turned_away())
        self.dark()
        self.ticks(0, 1200)
        self.assertEqual(len(self.loads()), manager.RELOAD_DEFERRALS)

    def test_one_refusal_among_the_apps_own_readiness_waits_is_not_enough(self):
        self.o.perform_prewarm = Mock(
            side_effect=[self.turned_away()]
            + [WarmupDeferred('Waiting for supported models.', code='readiness-changed')] * 20
        )
        self.dark()
        self.ticks(0, 600)  # the 10-minute window, then the first reload, refused
        tries = self.o.state['manager']['watchdog']
        self.assertEqual((tries['deferred'], tries['refused']), (1, 1))
        self.ticks(660, 1200)
        self.assertEqual(len(self.loads()), manager.RELOAD_DEFERRALS)
        self.assertEqual(self.restores(), ['a'])
        self.assertEqual([e for e in self.events('manager') if 'turned the reload' in e], [])

    def test_refusals_are_counted_over_the_dark_spell_in_the_watchdog_record(self):
        self.o.perform_prewarm = Mock(side_effect=self.turned_away())
        self.dark()
        self.ticks(0, 600)  # the 10-minute window, then the first reload, refused
        tries = self.o.state['manager']['watchdog']
        self.assertEqual((tries['deferred'], tries['refused']), (1, 1))
        self.ticks(660, 660)  # the 60-second wait, then the second, refused
        tries = self.o.state['manager']['watchdog']
        self.assertEqual((tries['deferred'], tries['refused']), (2, 2))
        self.assertEqual(self.restores(), [])
        self.ticks(720, 720)  # a third try is not made: Darkbloom has refused twice
        self.assertEqual(len(self.loads()), 2)
        self.assertEqual(self.restores(), ['a'])

    def test_refusals_between_the_apps_own_readiness_waits_still_add_up(self):
        self.o.perform_prewarm = Mock(
            side_effect=[
                self.turned_away(),
                WarmupDeferred('Waiting for supported models.', code='readiness-changed'),
                self.turned_away(),
            ]
        )
        self.dark()
        self.ticks(0, 1200)
        self.assertEqual(len(self.loads()), 3)
        self.assertEqual(self.restores(), ['a'])

    def test_the_early_restart_is_said_once_even_when_it_is_held_and_tried_again(self):
        self.o.perform_prewarm = Mock(side_effect=self.turned_away())
        # Asked twice per try (when it is dispatched, then just before the command): yes, then no.
        self.o.guardian_check = Mock(side_effect=itertools.cycle([None, 'Held for the test.']))
        self.dark()
        self.ticks(0, 1800)
        self.assertEqual(self.restores(), [])
        self.assertGreaterEqual(self.o.guardian_check.call_count, 6)  # tried again and again
        self.assertEqual(len([e for e in self.events('manager') if 'turned the reload' in e]), 1)

    def test_a_held_early_restart_leaves_the_reloads_going_as_before(self):
        # The restart budget holds the restart: Darkbloom's refusals do not end the reloads early
        # then. They go on up to RELOAD_DEFERRALS, and the restart that follows is held as ever.
        self.o.perform_prewarm = Mock(side_effect=self.turned_away())
        self.o.guardian_check = Mock(return_value='The next restart is allowed at 9:00 PM.')
        self.dark()
        self.ticks(0, 1200)
        self.assertEqual(len(self.loads()), manager.RELOAD_DEFERRALS)
        self.assertEqual(self.restores(), [])
        self.assertIn('The next restart is allowed at 9:00 PM.', self.o.detail)
        self.assertEqual([e for e in self.events('manager') if 'turned the reload' in e], [])

    def test_a_reload_darkbloom_admits_after_a_held_early_restart_recovers_the_mac(self):
        self.o.perform_prewarm = Mock(side_effect=[self.turned_away(), self.turned_away(), True])
        self.o.guardian_check = Mock(return_value='The next restart is allowed at 9:00 PM.')
        self.dark()
        self.ticks(0, 780)
        self.assertEqual((self.loads(), self.restores()), (['a', 'a', 'a'], []))
        self.assertEqual(self.o.state['lastSwitchResult']['outcome'], 'recovered')
        self.assertEqual([e for e in self.events('manager') if 'turned the reload' in e], [])

    def test_a_held_restart_after_the_early_one_waits_instead_of_reloading(self):
        # The early restart went, and so did the next; neither brought the model back. The one
        # after the back-off is held: the reloads that remain are not used in its place (the
        # restarts are what the budget bounds, and the Guardian's replays count a purge for each
        # reload that follows a restart).
        self.o.perform_prewarm = Mock(side_effect=self.turned_away())
        self.o.verify_started = Mock(return_value=False)
        self.dark()
        self.ticks(0, 3000)
        self.assertEqual((len(self.loads()), len(self.restores())), (2, 4))
        self.o.guardian_check = Mock(return_value='The next restart is allowed at 9:00 PM.')
        said = set()
        for offset in range(3060, 9001, 60):
            self.at(offset)
            said.add(self.o.detail)
        self.assertEqual((len(self.loads()), len(self.restores())), (2, 4))
        self.assertTrue(any('The next restart is allowed at 9:00 PM.' in d for d in said), said)

    def test_the_early_restart_waits_for_the_budget_to_reopen_then_goes(self):
        self.o.perform_prewarm = Mock(side_effect=self.turned_away())
        held = Mock(return_value='The next restart is allowed at 9:00 PM.')
        self.o.guardian_check = held
        self.dark()
        self.ticks(0, 720)  # the third try would be the restart: held, so a reload instead
        self.assertEqual((len(self.loads()), self.restores()), (3, []))
        held.return_value = None  # the budget reopens
        self.ticks(780, 900)
        self.assertEqual(self.restores(), ['a'])
        self.assertEqual(len([e for e in self.events('manager') if 'turned the reload' in e]), 1)

    def test_the_early_restart_also_serves_the_recovery_after_a_failed_switch(self):
        self.o.state['manager']['recovery'] = {
            'failedTarget': 'b', 'previous': 'a', 'at': self.now - 10, 'attempts': 0,
        }  # fmt: skip
        self.o.perform_prewarm = Mock(side_effect=self.turned_away())
        self.dark()
        self.ticks(0, 300, 30)  # the grace for b, reloads at 180 and 240, the restart at 300
        self.assertEqual((self.loads(), self.restores()), (['a', 'a'], ['a']))
        said = [e for e in self.events('manager') if 'turned the reload of a away' in e]
        self.assertEqual(len(said), 1, self.events('manager'))
        self.assertIn('Restored a after the switch to b failed', self.events('manager-notice')[0])

    def test_the_early_restart_needs_readings_room_and_nothing_loaded(self):
        ask = self.o.manager.refused_with_room
        raw, tries = copy.deepcopy(self.o.raw), {'refused': manager.RELOAD_REFUSALS}
        raw['warm_models'] = []
        self.assertTrue(ask(tries, 'a', raw, self.o.live))
        # A model that is serving (one of a pair) is not taken down for it.
        self.assertFalse(ask(tries, 'a', {**raw, 'warm_models': ['a']}, self.o.live))
        self.assertFalse(ask(tries, 'a', raw, None))  # no readings to check
        self.assertFalse(ask({'refused': manager.RELOAD_REFUSALS - 1}, 'a', raw, self.o.live))
        self.assertFalse(ask({}, 'a', raw, self.o.live))
        self.o.selection_budget = Mock(return_value=None)  # a model that is not available
        self.assertFalse(ask(tries, 'a', raw, self.o.live))
        self.o.selection_budget = Mock(side_effect=RuntimeError('no readings'))
        self.assertFalse(ask(tries, 'a', raw, self.o.live))  # a check that fails keeps reloading

    def test_the_early_restart_keeps_the_fast_path_a_memory_refusal_started(self):
        # Oct 14: Darkbloom refused the load for memory, then turned the reloads away. The first
        # reload went a few minutes in (the 30-second wait, after the observation floor); the
        # restart that follows the second refusal is not another 10-minute window.
        self.o.manual_selection.permission_status = Mock(return_value={'status': 'ready'})
        self.o.perform_prewarm = Mock(side_effect=self.turned_away())
        self.dark(last_model_load_error={**self.REFUSED, 'at': self.now + 1})
        self.ticks(0, 330, 30)  # reloads at 210 and 270, the restart at 330 (not at 600)
        self.assertEqual((self.loads(), self.restores()), (['a', 'a'], ['a']))
        self.assertEqual(len([e for e in self.events('manager') if 'turned the reload' in e]), 1)

    # --- G4 and drains (Darkbloom 0.9.22): the 503 a drain gives is the same 503 ---

    def drain(self, shape='lifecycle', on=True):
        """Darkbloom's own drain (an update, a reconnect: `lifecycle`; a model switch:
        `model_switch`) as its state shows it, or over."""
        self.o.raw.pop('lifecycle', None)
        self.o.raw.pop('model_switch', None)
        if on:
            self.o.raw[shape] = {'outcome': 'draining', 'remaining': 0}

    def tries(self, key='watchdog'):
        return self.o.state['manager'][key]

    def test_a_drain_time_503_does_not_make_the_next_try_a_restart(self):
        # A reload turned away, then Darkbloom's update closes admission and the second gets the
        # same 503 before its state shows the drain. Once the drain shows, the two do not add up.
        self.o.perform_prewarm = Mock(side_effect=self.turned_away())
        self.dark()
        self.ticks(0, 660)  # reloads at 600 and 660, both turned away
        self.assertEqual((self.tries()['deferred'], self.tries()['refused']), (2, 2))
        self.drain()
        self.at(675)
        # The refusals start over; the retries (RELOAD_DEFERRALS) are counted as before.
        self.assertEqual((self.tries()['deferred'], self.tries()['refused']), (2, 0))
        self.at(720)  # nothing is sent into a drain that shows
        self.assertEqual((len(self.loads()), self.restores()), (2, []))
        self.assertIn('Darkbloom is draining', self.o.detail)
        self.drain(on=False)
        self.ticks(735, 800, 15)  # the next try is a reload again (3rd and 4th), not a restart
        self.assertEqual((len(self.loads()), self.restores()), (4, []))
        self.assertEqual(self.tries()['refused'], 2)
        # Two refusals outside a drain still end the reloads: G4 is as it was.
        self.ticks(815, 860, 15)
        self.assertEqual((len(self.loads()), self.restores()), (4, ['a']))
        said = [e for e in self.events('manager') if 'turned the reload of a away' in e]
        self.assertEqual(len(said), 1, self.events('manager'))

    def test_a_drain_that_shows_voids_the_recoverys_refusals_too(self):
        self.o.state['manager']['recovery'] = {
            'failedTarget': 'b', 'previous': 'a', 'at': self.now - 10, 'attempts': 0,
        }  # fmt: skip
        self.o.perform_prewarm = Mock(side_effect=self.turned_away())
        self.dark()
        self.ticks(0, 240, 30)  # the grace for b, reloads at 180 and 240, both turned away
        self.assertEqual((len(self.loads()), self.tries('recovery')['refused']), (2, 2))
        self.drain('model_switch')  # a model switch's drain is Darkbloom's too
        self.at(255)
        self.assertEqual(self.tries('recovery')['refused'], 0)
        self.drain(on=False)
        self.ticks(270, 390, 30)  # reloads at 300 and 360 (the 3rd and 4th), not a restart
        self.assertEqual((len(self.loads()), self.restores()), (4, []))
        self.ticks(420, 420)
        self.assertEqual(self.restores(), ['a'])

    def test_a_drain_that_shows_leaves_a_dark_spells_other_records_alone(self):
        self.o.perform_prewarm = Mock(side_effect=self.turned_away())
        self.dark()
        self.ticks(0, 660)
        before = copy.deepcopy(self.o.state['manager'])
        self.drain()
        self.at(675)
        after = copy.deepcopy(self.o.state['manager'])
        self.assertEqual(after['watchdog'].pop('refused'), 0)
        self.assertEqual(before['watchdog'].pop('refused'), 2)
        for kept in (before, after):
            kept.pop('lastAction', None)
        self.assertEqual(after, before)

    # --- G5 (Oct 14): the 30-second fast path follows the refusal, not the target ---

    REFUSED = {
        'model': 'a',
        'message': 'Insufficient memory (13.5 GB free, need 18.0 GB) to load without evicting '
        'resident models',
    }

    def refused_dark(self, home='b', credit=6.0, after=20.0, **refusal):
        """Darkbloom (serving a) refused a's load for memory while the Manager's home is `home`,
        which fits only with the file-cache cleanup: `after` GB once a is unloaded, `credit` more
        from the cleanup, and the whole of it (34 GB) once the cleanup has run."""
        real = self.o.selection_budget
        cleaned = []
        self.o.purge_before_load = Mock(side_effect=lambda model: cleaned.append(model) or True)
        self.o.selection_budget = Mock(
            side_effect=lambda *a, **k: {**real(*a, **k), 'afterUnloadGB': 34 if cleaned else after}
        )
        self.target(home)
        self.o.purge_credit = Mock(return_value=credit)
        self.dark(last_model_load_error={**self.REFUSED, 'at': self.now + 1, **refusal})
        return cleaned

    def test_a_memory_refusal_of_what_darkbloom_serves_keeps_the_fast_path_for_another_home(self):
        cleaned = self.refused_dark()
        self.ticks(0, manager.OBSERVE_SECONDS - 60, 30)
        self.assertEqual(self.restores(), [])
        self.assertIn('refused for memory that clearing the macOS file cache frees', self.o.detail)
        self.at(manager.OBSERVE_SECONDS + 15)
        # Home is b: a restart onto it after the cleanup, not the 10-minute window (the test below).
        self.assertEqual((self.restores(), self.loads()), (['b'], []))
        self.assertEqual(cleaned, ['b'])

    def test_without_the_refusal_another_home_waits_the_window(self):
        self.refused_dark(model='c')  # Darkbloom's error is about a model nobody serves
        self.ticks(0, 540, 30)
        self.assertEqual(self.restores(), [])
        self.assertNotIn('file cache', self.o.detail)
        self.at(600)
        self.assertEqual(self.restores(), ['b'])

    def test_the_fast_path_for_another_home_needs_the_cleanup_to_have_something_to_free(self):
        self.refused_dark(credit=0)
        self.ticks(0, 540, 30)
        self.assertEqual(self.restores(), [])
        self.assertNotIn('file cache', self.o.detail)

    def test_the_fast_path_for_another_home_needs_the_home_to_fit_with_the_cleanup(self):
        self.refused_dark(after=5.0, credit=6.0)  # 5 + 6 < 23.3 GB
        self.ticks(0, 540, 30)
        self.assertEqual(self.restores(), [])
        self.assertNotIn('file cache', self.o.detail)

    def test_a_home_that_never_loads_here_is_not_hurried_by_another_models_refusal(self):
        # G2's guard: no restore to hurry for a home the Mac can never load; its status line
        # keeps the fit story for the whole wait.
        self.refused_dark()
        with patch('manager.never_home', return_value='Too big for this Mac.'):
            self.ticks(0, 540, 30)
        self.assertEqual(self.restores(), [])
        self.assertNotIn('file cache', self.o.detail)

    def test_a_home_that_fits_without_the_cleanup_is_not_hurried(self):
        # Oct 14: 20 of 48 GB in use, nothing for a cleanup to free. That is G4's case.
        self.refused_dark(after=34.0, credit=6.0)
        self.ticks(0, 540, 30)
        self.assertEqual(self.restores(), [])
        self.assertNotIn('file cache', self.o.detail)

    def test_an_old_refusal_does_not_hurry_another_home(self):
        # The error is from before this provider session started: not this dark spell's.
        self.refused_dark(at=self.now - 600)
        self.ticks(0, 540, 30)
        self.assertEqual(self.restores(), [])
        self.assertNotIn('file cache', self.o.detail)

    def test_a_launchctl_failure_before_the_warm_up_is_not_an_idle_reload_attempt(self):
        # Optimizer.perform_prewarm: a failed launchctl read (None) before anything was sent.
        o = self.o
        o.service_disabled = Mock(return_value=None)
        with patch('optimizer.time.time', return_value=self.now):
            with self.assertRaises(NothingSent):
                Optimizer.perform_prewarm(
                    o, 'a', copy.deepcopy(o.raw), ['--local-endpoint', '--port', '8000']
                )
        o.service_disabled = Mock(return_value=False)
        self.o.perform_prewarm = Mock(side_effect=[NothingSent('Provider changed.'), True])
        self.o.raw.update(warm_models=[], stats={'requests_served': 5, 'tokens_generated': 50})
        self.at(0)
        m = self.o.state['manager']
        self.assertNotIn('idleReload', m)  # not the hourly attempt
        self.assertEqual(self.events('manager'), [])
        self.at(30)
        self.assertEqual(len(self.loads()), 1)
        self.at(60)
        self.assertEqual(len(self.loads()), 2)
        self.assertEqual(self.o.state['manager']['idleReload']['at'], self.now + 60)


# --- 3: resting pairs and Macs without the local endpoint -------------------------------


class RestingSelectionTests(tm.Harness):
    def rest(self):
        self.o.raw.update(warm_models=[], stats={'requests_served': 5, 'tokens_generated': 50})

    def test_an_idle_unloaded_pair_is_loaded_again(self):
        self.o.read_options.return_value = (PAIR, ['--local-endpoint', '--port', '8000'], {})
        self.o.state['expectedModel'] = PAIR
        self.o.state['manager']['home'] = {'model': PAIR, 'source': 'current', 'at': self.now}
        self.o.raw.update(advertised_models=['a', 'b'], current_model='a', warm_models=['a', 'b'])
        self.o.live['hardware']['memoryAvailableGB'] = 40
        self.at(0)
        self.rest()
        self.at(60)
        self.assertEqual((self.restores(), self.loads()), ([], [PAIR]))
        self.assertEqual(self.o.perform_prewarm.call_args.kwargs['move'], 'restore')
        self.assertEqual(self.o.state['manager']['idleReload']['model'], PAIR)

    def test_a_resting_model_without_a_local_endpoint_counts_as_dark(self):
        self.o.read_options.return_value = ('a', ['--port', '8000'], {})
        self.rest()
        self.ticks(0, 540)
        self.assertIsNotNone(self.o.manager.dark_since)
        self.assertEqual((self.restores(), self.loads()), ([], []))
        self.at(600)
        self.assertEqual((self.restores(), self.loads()), (['a'], []))

    def test_a_resting_model_the_user_chose_to_free_still_rests(self):
        self.o.read_options.return_value = ('a', ['--port', '8000'], {})
        idle_policy(self, '[backend]\nidle_timeout_mins = 30\n')
        self.rest()
        self.ticks(0, 900)
        self.assertIsNone(self.o.manager.dark_since)
        self.assertEqual((self.restores(), self.loads()), ([], []))


# --- 4: cache recovery for a battery-exempt move ----------------------------------------


class CacheRecoveryOnBatteryTests(unittest.TestCase):
    def setUp(self):
        self.f = warm_fixtures.WarmupControllerTests()
        self.f.setUp()
        self.addCleanup(self.f.tearDown)
        self.o, self.raw = self.f.o, self.f.raw
        self.raw.update(
            advertised_models=[NEMOTRON],
            current_model=NEMOTRON,
            warm_models=[],
            capacity={'gpu_memory_active_gb': 0, 'gpu_memory_cache_gb': 0},
        )
        self.o.raw = copy.deepcopy(self.raw)
        self.o.local = [{'id': NEMOTRON, 'estimated_memory_gb': 12}]
        self.o.catalog = [{'id': NEMOTRON, 'active': True, 'min_ram_gb': 24}]
        self.o.read_options.return_value = (NEMOTRON, ['--local-endpoint'], {})
        self.o.warmup = {}
        # a cold model blocked by 24 GB of file cache, on battery
        self.o.live['hardware'].update(memoryAvailableGB=10, cachedFilesGB=24)
        self.o.on_ac_power = Mock(return_value=False)
        self.o.cache_permission_ready = Mock(return_value=True)
        self.o.stop.wait.side_effect = self.collect

    def collect(self, seconds):
        self.f.now += seconds
        self.o.live['at'] = self.o.identity_at = self.f.now
        return False

    def test_a_restore_on_battery_clears_the_file_cache(self):
        self.assertTrue(self.o.cache_recovery_needed(self.raw))
        with patch('optimizer.clear_file_cache') as purge, patch('optimizer.prewarm'):
            self.o.verify_started(NEMOTRON, self.raw['started_at'] - 100, 360, move='restore')
        purge.assert_called_once()
        self.assertLess(self.f.now - warm_fixtures.NOW, 360)  # no wait for the deadline

    def test_a_voluntary_move_on_battery_still_waits(self):
        with patch('optimizer.clear_file_cache') as purge, patch('optimizer.prewarm'):
            self.o.verify_started(NEMOTRON, self.raw['started_at'] - 100, 60)
        purge.assert_not_called()


# --- 5: the stall ladder goes on when the restart gate vetoes a restart ----------------


class StallLadderTests(unittest.TestCase):
    def test_a_vetoed_restart_leads_to_the_escape_and_then_the_hold(self):
        import test_stall_recovery as stall

        low = stall.network(active=20, warm=100)
        attempts = [{'at': stall.T0 + 300, 'step': 'probe'}]
        r = stall.check(stall.T0 + 480, attempts, net=low)
        self.assertEqual(r['step'], 'escape')
        attempts.append({'at': stall.T0 + 480, 'step': 'escape'})
        r = stall.check(stall.T0 + 480 + sr.ESCAPE_UNMOVED_SECONDS, attempts, net=low)
        self.assertEqual(r['step'], 'hold')
        self.assertIn('check Darkbloom', r['reason'])
        # With no demand readings at all, the same.
        r = stall.check(stall.T0 + 480, attempts[:1], net={'x': []})
        self.assertEqual(r['step'], 'escape')


# --- 7: the user's Start uses provider.toml's reserve and is not a voluntary move ------


class StartMemoryTests(unittest.TestCase):
    setUp = pc.ProviderTests.setUp
    tearDown = pc.ProviderTests.tearDown
    write_plist = pc.ProviderTests.write_plist
    run_cli = pc.ProviderTests.run_cli
    payload = pc.ProviderTests.payload
    dispatch = pc.ProviderTests.dispatch
    provider_calls = pc.ProviderTests.provider_calls

    def stopped(self):
        self.process.return_value = False
        self.o.service_disabled.return_value = True
        self.o.live['provider']['online'] = False

    def test_start_uses_the_configured_memory_reserve(self):
        self.stopped()
        self.o.live['hardware']['memoryAvailableGB'] = 25  # 22.9 GB needed with the default
        toml = self.o.home / '.config/darkbloom/provider.toml'
        toml.parent.mkdir(parents=True, exist_ok=True)
        toml.write_text('[provider]\nmemory_reserve_gb = 12\n')  # 28.5 GB needed
        self.assertEqual(self.dispatch(self.payload('provider-start'))['status'], 'failed')
        self.assertEqual(self.provider_calls(), [])
        toml.write_text('[provider]\nmemory_reserve_gb = 4\n')
        self.assertEqual(self.dispatch(self.payload('provider-start'))['status'], 'completed')

    def test_a_pair_start_is_not_refused_for_knobs_that_hold_voluntary_moves(self):
        self.stopped()
        self.args += ['--model', 'b']
        self.o.plist_path.write_bytes(
            pc.plistlib.dumps(
                {
                    'ProgramArguments': [str(self.o.binary), 'start', *self.args],
                    'EnvironmentVariables': {'DARKBLOOM_MEM_CAP_FRACTION': '0.8'},
                }
            )
        )
        self.raw['advertised_models'] = ['a', 'b']
        self.o.local.append(
            {'id': 'b', 'estimated_memory_gb': 10, 'size_bytes': 1000, 'template_render_ok': True}
        )
        self.o.catalog.append({'id': 'b', 'active': True, 'min_ram_gb': 16})
        self.assertEqual(self.dispatch(self.payload('provider-start'))['status'], 'completed')


# --- 8: a pair restore or pick warms up despite knobs for voluntary moves --------------


class PairPrewarmConfigTests(tm.Harness):
    def test_pair_prewarm_uses_the_voluntary_check_only_for_voluntary_moves(self):
        self.o.combo_config_error = Mock(
            side_effect=lambda voluntary=True: 'knob' if voluntary else None
        )
        self.o.raw.update(advertised_models=['a', 'b'], warm_models=['a', 'b'])
        raw = copy.deepcopy(self.o.raw)
        with patch('optimizer.time.time', return_value=self.now):
            self.assertEqual(self.o.prewarm_reason(raw, self.now), 'knob')
            for move in ('restore', 'home', 'manual'):
                self.assertNotEqual(self.o.prewarm_reason(raw, self.now, move=move), 'knob')


# --- 10: the result text follows the manager's state when the switch ends -------------


class TurnedOffMidSwitchTests(ManagerDecisionHarness):
    def test_turning_the_manager_off_during_preflight_reads_as_paused(self):
        self.o.state['manager']['home'] = manager.pin('b', self.now - 7200)
        self.o.state['lastSwitchAt'] = self.now - 4000
        self.o.purge_before_load = Mock(return_value=False)
        self.o.verify_local_target = Mock(
            side_effect=lambda *a, **k: self.o.state.update(mode='observe')
        )
        self.at(0)
        self.o.command.assert_not_called()
        self.assertIn('paused', self.o.detail)
        self.assertNotIn('Automatic control continues', self.o.detail)


# --- 11: idle-timeout settings as Darkbloom reads them ---------------------------------


class IdleTimeoutSettingTests(tm.Harness):
    def test_the_config_path_falls_back_like_darkbloom(self):
        home, options = self.o.home, ['--local-endpoint']
        app = home / 'Library/Application Support/darkbloom/provider.toml'
        app.parent.mkdir(parents=True, exist_ok=True)
        app.write_text('[backend]\nenabled_models = [ "b" ]\nidle_timeout_mins = 30\n')
        self.assertEqual(manager.config_path(home, options), app)
        self.assertTrue(manager.idle_unload_chosen(home, options))
        self.assertEqual(manager.toml_selection(home, options), 'b')
        legacy = home / '.config/eigeninference/provider.toml'
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text('[backend]\nidle_timeout_mins = 0\n')
        self.assertEqual(manager.config_path(home, options), app)  # the earlier path wins
        idle_policy(self, '[backend]\nidle_timeout_mins = 60\n')  # ~/.config/darkbloom first
        self.assertFalse(manager.idle_unload_chosen(home, options))

    def test_provider_toml_wins_over_the_launch_agent_flag(self):
        home, options = self.o.home, ['--local-endpoint']
        idle_policy(self, '[backend]\nidle_timeout_mins = 60\n')
        self.assertFalse(manager.idle_unload_chosen(home, options + ['--idle-timeout', '20']))
        idle_policy(self, '[backend]\nidle_timeout_mins = 20\n')
        self.assertTrue(manager.idle_unload_chosen(home, options + ['--idle-timeout', '0']))
        # The flag counts only when the TOML doesn't set the key.
        idle_policy(self, '[backend]\nenabled_models = [ "a" ]\n')
        self.assertTrue(manager.idle_unload_chosen(home, options + ['--idle-timeout', '20']))
        self.assertFalse(manager.idle_unload_chosen(home, options + ['--idle-timeout', '60']))


# --- 12: the restore grace uses load time without the drain ---------------------------


class LoadTimeTests(unittest.TestCase):
    setUp = fixtures.ControllerTests.setUp
    tearDown = fixtures.ControllerTests.tearDown
    setup_demand = controller.DemandControllerTests.setup_demand

    def test_a_switch_records_its_load_time_without_the_drain(self):
        self.setup_demand()
        real = time.time
        offset = [0]

        def drain(*args):  # `darkbloom start` on 0.9.9+ returns after a 500-s drain
            offset[0] += 500

        def load(*args, **kwargs):
            offset[0] += 100
            return True

        self.o.command = Mock(side_effect=drain)
        self.o.verify_started = Mock(side_effect=load)
        self.o.state['pending'] = {'model': 'b', 'kind': 'demand'}
        with patch('optimizer.time.time', side_effect=lambda: real() + offset[0]):
            self.o.switch('a', 'b', 'acct', self.live['device'])
        self.o.command.assert_called_once()
        (at, seconds), = self.o.state['manager']['loadSeconds']['b']
        self.assertAlmostEqual(seconds, 100, delta=5)
        downtime = self.h.db.execute(
            "SELECT downtime FROM opt_events WHERE kind='switched' AND model='b'"
        ).fetchone()[0]
        self.assertGreaterEqual(downtime, 600)  # the event keeps the whole downtime


if __name__ == '__main__':
    unittest.main()
