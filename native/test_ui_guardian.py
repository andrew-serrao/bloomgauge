"""Guardian review of the 59 Confirm (b59-ui 0d7d717): Manager + Home model from a selection the
Manager can't hold (a Gemma pair) is a takeover whose target is the home you chose. On the fake
Darkbloom of test_mode_confirm."""

import unittest

import manager
from fake_darkbloom import GEMMA, GPT, QWEN
from test_mode_confirm import ConfirmHarness
from test_switch_ux import HOLD_SECONDS


class TakeoverWithHomeChoiceTests(ConfirmHarness):
    def gemma_pair(self, mac):
        self.manager_on(mac)
        self.assertIsNone(self.send(mac, self.body(mac, 'manual', models=[GEMMA, GPT])))
        self.assertTrue(
            mac.run(HOLD_SECONDS, until=lambda: sorted(self.serving(mac)) == sorted([GEMMA, GPT]))
        )
        self.assertEqual(self.state(mac)['mode'], 'observe')

    def test_another_home_model_is_the_takeover_target_and_starts_once(self):
        mac = self.mac()
        self.gemma_pair(mac)
        starts = self.starts(mac)
        self.assertIsNone(self.send(mac, self.body(mac, 'manager', home=QWEN)))
        self.assertTrue(
            mac.run(HOLD_SECONDS * 2, until=lambda: self.serving(mac) == [QWEN] and mac.holding())
        )
        state = self.state(mac)
        home = state['manager']['home']
        self.assertEqual((home['model'], home['source']), (QWEN, manager.CHOSEN_SOURCE))
        self.assertFalse(manager.pinned(home))
        self.assertEqual(state['mode'], 'demand')
        self.assertNotIn('takeover', state['manager'])  # done
        self.assertEqual(len(starts), 1)  # the takeover's one start
        mac.run(600)
        self.assertEqual(len(starts), 1)
        self.assertEqual(self.state(mac)['manager']['home']['model'], QWEN)
        self.assertEqual(mac.errors, [])

    def test_the_home_the_manager_would_take_over_with_anyway(self):
        mac = self.mac()
        self.gemma_pair(mac)
        starts = self.starts(mac)
        self.assertIsNone(self.send(mac, self.body(mac, 'manager', home=GEMMA)))
        self.assertTrue(
            mac.run(HOLD_SECONDS * 2, until=lambda: self.serving(mac) == [GEMMA] and mac.holding())
        )
        state = self.state(mac)
        self.assertEqual(state['manager']['home']['model'], GEMMA)
        self.assertEqual(state['mode'], 'demand')
        self.assertNotIn('takeover', state['manager'])
        self.assertEqual(len(starts), 1)
        self.assertEqual(mac.errors, [])

    def test_no_home_choice_keeps_the_usual_takeover(self):
        mac = self.mac()
        self.gemma_pair(mac)
        starts = self.starts(mac)
        self.assertIsNone(self.send(mac, self.body(mac, 'manager')))
        self.assertTrue(
            mac.run(HOLD_SECONDS * 2, until=lambda: len(self.serving(mac)) == 1 and mac.holding())
        )
        self.assertEqual(self.state(mac)['mode'], 'demand')
        self.assertEqual(len(starts), 1)
        self.assertEqual(mac.errors, [])


if __name__ == '__main__':
    unittest.main()
