"""Beta 59 Manual · Manager · Autopilot: the pin → Manual move and the mode-change quiet window
(BK Guardian's asks, Oct 9)."""

import unittest

import test_provider_control
import test_stall_recovery as sf
from optimizer import MODES_REVISION
from stall_control import MODE_CHANGE_QUIET_SECONDS


class PinToManualTests(unittest.TestCase):
    setUp = test_provider_control.ProviderTests.setUp
    tearDown = test_provider_control.ProviderTests.tearDown
    write_plist = test_provider_control.ProviderTests.write_plist
    run_cli = test_provider_control.ProviderTests.run_cli

    def pinned(self, keep=None):
        self.o.state.update(mode='demand', demandPolicy={**self.o.state['demandPolicy'], 'managerStrategy': 1})
        self.o.state['manager'] = {'home': {'model': 'a', 'source': 'manual', 'at': 1, 'failures': 0}}
        if keep is not None:
            self.o.state['keepEarning'] = {'enabled': keep, 'at': 1, 'source': 'mac'}
        self.o.state.pop('modesRevision', None)

    def test_a_pin_becomes_manual_with_keep_earning_on_and_no_pin_left(self):
        self.pinned(keep=False)  # set False in Manager-off days: still True after the move
        self.assertTrue(self.o.pin_to_manual(1000))
        self.assertEqual(self.o.state['mode'], 'observe')
        self.assertEqual(self.o.state['manualSet']['models'], ['a'])
        self.assertNotIn('home', self.o.state['manager'])
        self.assertIs(self.o.state['keepEarning']['enabled'], True)
        self.assertEqual(self.o.state['modeChangedAt'], 1000)
        self.assertEqual(self.o.state['modesRevision'], MODES_REVISION)
        self.assertFalse(self.o.pin_to_manual(2000))  # once
        self.assertEqual(self.o.state['modeChangedAt'], 1000)

    def test_an_off_user_keeps_their_keep_earning_setting(self):
        self.o.state['mode'] = 'observe'
        self.o.state['keepEarning'] = {'enabled': False, 'at': 1, 'source': 'mac'}
        self.o.state.pop('modesRevision', None)
        self.assertFalse(self.o.pin_to_manual(1000))
        self.assertIs(self.o.state['keepEarning']['enabled'], False)
        self.assertEqual(self.o.state['mode'], 'observe')
        self.assertNotIn('manualSet', self.o.state)
        self.assertNotIn('modeChangedAt', self.o.state)

    def test_the_manager_without_a_pin_stays_the_manager(self):
        self.pinned()
        self.o.state['manager']['home']['source'] = 'history'
        self.assertFalse(self.o.pin_to_manual(1000))
        self.assertEqual(self.o.state['mode'], 'demand')
        self.assertEqual(self.o.state['manager']['home']['model'], 'a')


class QuietWindowTests(unittest.TestCase):
    setUp = sf.ControlTests.setUp
    tearDown = sf.ControlTests.tearDown
    control = sf.ControlTests.control

    def test_the_constant_is_two_minutes(self):
        self.assertEqual(MODE_CHANGE_QUIET_SECONDS, 120)

    def test_no_ladder_restart_within_two_minutes_of_a_named_mode_change(self):
        c = self.control()
        self.store.event('acct', 'mac', sf.T0 + 300, 'stall-probe', 'a', 'probe')
        settings = {**self.settings, 'modeChangedAt': sf.T0 + 400}
        self.assertFalse(c.tick(sf.T0 + 480, settings, self.live, self.raw, 'a', [], {}))
        self.o.dispatch_stall_restart.assert_not_called()
        self.assertTrue(c.snapshot(sf.T0 + 480).get('quiet'))
        self.assertTrue(c.tick(sf.T0 + 530, settings, self.live, self.raw, 'a', [], {}))
        self.o.dispatch_stall_restart.assert_called_once()

    def test_a_scope_blink_alone_never_starts_the_window(self):
        c = self.control()
        self.store.event('acct', 'mac', sf.T0 + 300, 'stall-probe', 'a', 'probe')
        c.tick(sf.T0 + 470, self.settings, self.live, self.raw, 'a', [], {}, scope={'scope': 'manual'})
        self.assertFalse(c.mode_quiet(self.settings, None, sf.T0 + 480))

    def test_a_mode_change_the_ladder_sees_starts_the_window_too(self):
        c = self.control()
        self.store.event('acct', 'mac', sf.T0 + 300, 'stall-probe', 'a', 'probe')
        c.tick(sf.T0 + 200, {**self.settings, 'mode': 'observe'}, self.live, self.raw, 'a', [], {})
        self.assertFalse(c.tick(sf.T0 + 480, self.settings, self.live, self.raw, 'a', [], {}))
        self.o.dispatch_stall_restart.assert_not_called()
        self.assertTrue(c.tick(sf.T0 + 601, self.settings, self.live, self.raw, 'a', [], {}))


if __name__ == '__main__':
    unittest.main()
