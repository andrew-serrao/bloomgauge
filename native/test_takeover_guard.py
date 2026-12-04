"""Guardian review of the Manager takeover (b59-takeover 7edd31c): a takeover that is waiting for its
start must not outlive the Manager being on, must not hold an update forever, and must not leave a
dead start behind. On BK Main's fixture (test_manager_takeover)."""

import unittest

import test_manager_takeover as base
from update_guard import UpdateBlocked


class PendingTakeoverTests(base.TakeoverTests):
    # BK Main's own tests run in test_manager_takeover; this class only borrows its fixture.
    test_gemma_pair_manager_on_starts_gemma_alone_once = None
    test_a_pair_the_manager_holds_stays_held_with_no_restart = None
    test_work_in_flight_waits_then_starts = None
    test_a_failed_start_stays_in_manager_with_the_usual_recovery = None
    test_three_model_set_starts_the_target_once = None
    test_same_request_retried_sends_no_second_command = None
    test_manual_before_the_start_cancels_the_takeover = None
    test_no_takeover_target_keeps_the_button_disabled = None

    def held(self):
        try:
            self.o.update_guard._soft_holds()
        except UpdateBlocked as error:
            return error.args[0] if error.args else str(error)
        return None

    def test_a_waiting_takeover_holds_an_automatic_update_only_while_the_manager_is_on(self):
        self.turn_on(base.GEMMA)
        self.assertIsNotNone(self.held())
        self.o.state['mode'] = 'observe'  # however the mode left (account change, a Stop, ...)
        self.assertIsNone(self.held())

    def test_internal_pause_drops_a_waiting_takeover(self):
        # Manual provider control, a different Darkbloom account, Darkbloom removed: pause_internal.
        self.turn_on(base.GEMMA)
        self.o.pause_internal('Manual provider control paused automatic switching.')
        self.assertEqual(self.o.state['mode'], 'observe')
        self.assertNotIn('takeover', self.o.state['manager'])
        self.assertIsNone(self.held())
        self.at(15)
        self.assertEqual(self.starts(), [])

    def test_a_takeover_that_never_starts_is_dropped_after_an_hour_and_says_so(self):
        self.turn_on(base.GEMMA)
        self.o.raw['inference_active'] = True  # work in flight the whole time
        for offset in range(15, 3600, 15):
            self.at(offset)
        self.assertEqual(self.starts(), [])
        self.assertIn('takeover', self.o.state['manager'])
        self.assertIsNotNone(self.held())
        for offset in (3615, 3630, 3645):
            self.at(offset)
        self.assertNotIn('takeover', self.o.state['manager'])
        self.assertEqual(self.o.state['mode'], 'demand')  # the Manager stays on; nothing was sent
        self.assertEqual(self.starts(), [])
        self.assertIsNone(self.held())
        notices = self.events('manager-notice')
        self.assertEqual(len(notices), 1)
        self.assertIn('could not switch to Gemma 4 26B in an hour', notices[0])
        self.assertIn('what you had keeps running', notices[0])
        self.o.raw['inference_active'] = False  # idle now: still no start (it was dropped)
        for offset in (3660, 3675, 3690):
            self.at(offset)
        self.assertEqual(self.starts(), [])

    def test_a_takeover_that_starts_in_time_is_not_dropped(self):
        self.turn_on(base.GEMMA)
        self.o.raw['inference_active'] = True
        for offset in range(15, 1800, 15):
            self.at(offset)
        self.o.raw['inference_active'] = False
        for offset in (1815, 1830, 1845, 1860):
            self.at(offset)
        self.assertEqual(self.starts(), [base.GEMMA])
        self.assertEqual(self.events('manager-notice')[-1].split(':')[0], 'The Manager took over')

    def after_a_relaunch(self, advertised=None):
        """The app closed after `start --model gemma` went out and before restored() ran: the
        launch agent names the target, the pending marker is dropped at launch
        (Optimizer.__init__ -> manager.interrupted), the takeover and the old expected selection
        stay in the saved state (Fable pass, Oct 13)."""
        self.turn_on(base.GEMMA)
        pending = {
            'kind': 'manager-restore',
            'purpose': 'takeover',
            'model': base.GEMMA,
            'previous': self.o.state['expectedModel'],
            'at': self.now,
        }
        self.started(base.GEMMA, base.OPTIONS, {})
        if advertised is not None:
            self.o.raw['advertised_models'] = advertised
        base.manager.interrupted(self.o.state, pending, self.now)

    def test_a_relaunch_after_the_start_was_sent_does_not_pin_the_target(self):
        self.after_a_relaunch()
        for offset in (15, 30, 45):
            self.at(offset)
        home = self.o.state['manager'].get('home') or {}
        self.assertNotEqual(home.get('source'), 'external')  # "Holding it as your pick" is a pin
        self.assertFalse(
            [e for e in self.events('manager') if 'outside BloomGauge' in e], self.events('manager')
        )
        self.assertNotIn('takeover', self.o.state['manager'])
        self.assertEqual(self.starts(), [])

    def test_a_relaunch_while_the_new_session_has_not_advertised_yet_sends_no_second_start(self):
        self.after_a_relaunch(advertised=[])
        for offset in (15, 30, 45, 60, 75):
            self.at(offset)
        self.assertEqual(self.starts(), [])
        self.assertNotIn('takeover', self.o.state['manager'])

    def test_a_finished_start_does_not_end_a_newer_takeover(self):
        # Manual, then On again, while an earlier takeover's start was still being verified.
        self.turn_on(base.GEMMA)
        newer = self.o.state['manager']['takeover']
        self.o.state['pending'] = {
            'model': base.GEMMA, 'previous': None, 'at': self.now, 'kind': 'manager-restore',
            'purpose': 'takeover', 'takeoverId': 'an-earlier-one',
        }  # fmt: skip
        self.o.manager.restored(
            base.GEMMA, 'takeover', 'acct', 'dev', (self.now, self.now),
            (True, False, 'verify', 'readiness-timeout', ''),
        )  # fmt: skip
        self.assertEqual(self.o.state['manager']['takeover'], newer)
        self.o.state['pending'] = {
            'model': base.GEMMA, 'previous': None, 'at': self.now, 'kind': 'manager-restore',
            'purpose': 'takeover', 'takeoverId': newer['id'],
        }  # fmt: skip
        self.o.manager.restored(
            base.GEMMA, 'takeover', 'acct', 'dev', (self.now, self.now),
            (True, False, 'verify', 'readiness-timeout', ''),
        )  # fmt: skip
        self.assertNotIn('takeover', self.o.state['manager'])  # its own start: over

    # --- the home a takeover replaces comes back unless its start was sent (BK Main, Oct 13) ---

    def with_home(self, home):
        """The Manager's saved home before On: a Gemma + 9B pair (it can't hold one)."""
        self.o.state['manager'] = {'home': home} if home else {}

    def pair_home(self):
        return {'model': base.selection_key([base.GEMMA, 'b']), 'source': 'history', 'at': self.now - 5}

    def test_cancelling_before_the_start_gives_the_old_home_back(self):
        for before in (None, self.pair_home()):
            with self.subTest(home=bool(before)):
                self.tearDown()
                self.setUp()
                self.with_home(before)
                self.turn_on(base.GEMMA)
                home = self.o.state['manager']['home']
                self.assertEqual((home['model'], home['source']), (base.GEMMA, 'current'))
                self.control.action(self.request(False))  # Manual, before the start
                self.assertEqual(self.o.state['mode'], 'observe')
                self.assertEqual(self.o.state['manager'].get('home'), before)
                self.assertNotIn('takeover', self.o.state['manager'])

    def test_an_internal_pause_gives_the_old_home_back_but_not_over_a_pick(self):
        self.with_home(self.pair_home())
        self.turn_on(base.GEMMA)
        self.o.pause_internal('Manual provider control paused automatic switching.')
        self.assertEqual(self.o.state['manager'].get('home'), self.pair_home())
        self.tearDown()
        self.setUp()
        self.with_home(self.pair_home())
        self.turn_on(base.GEMMA)
        pick = base.manager.pin('b', self.now, 'external')  # a pick replaced the home meanwhile
        self.o.state['manager']['home'] = pick
        self.o.pause_internal('Manual provider control paused automatic switching.')
        self.assertEqual(self.o.state['manager'].get('home'), pick)

    def test_an_expired_takeover_gives_the_old_home_back(self):
        for before in (None, self.pair_home()):
            with self.subTest(home=bool(before)):
                self.tearDown()
                self.setUp()
                self.with_home(before)
                self.turn_on(base.GEMMA)
                self.o.raw['inference_active'] = True
                for offset in range(15, 3660, 15):
                    self.at(offset)
                self.assertEqual(self.starts(), [])
                self.assertNotIn('takeover', self.o.state['manager'])
                self.assertEqual(self.o.state['manager'].get('home'), before)

    def test_a_takeover_whose_start_was_sent_keeps_the_target_as_home(self):
        self.with_home(self.pair_home())
        self.turn_on(base.GEMMA)
        for offset in (15, 30, 45, 60):
            self.at(offset)
        self.assertEqual(self.starts(), [base.GEMMA])
        self.assertEqual(self.o.state['manager']['home']['model'], base.GEMMA)
        # A failed start was sent too: the watchdog's, with the target as home.
        self.tearDown()
        self.setUp()
        self.o.verify_started = base.Mock(return_value=False)
        self.with_home(self.pair_home())
        self.turn_on(base.GEMMA)
        self.at(15)
        self.assertEqual(self.starts(), [base.GEMMA])
        self.assertEqual(self.o.state['manager']['home']['model'], base.GEMMA)

    def test_a_relaunch_after_the_start_keeps_the_target_as_home(self):
        self.with_home(self.pair_home())
        self.after_a_relaunch()
        for offset in (15, 30, 45):
            self.at(offset)
        self.assertEqual(self.o.state['manager']['home']['model'], base.GEMMA)
        self.assertNotIn('takeover', self.o.state['manager'])


if __name__ == '__main__':
    unittest.main()
