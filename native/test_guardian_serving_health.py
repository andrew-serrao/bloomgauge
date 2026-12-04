"""Beta 54, G11's side of serving_health (private: Guardian G11): G11 makes the stall ladder's
decision while OpenRouter has the serving model marked degraded (guardian_shadow_plan's
gate.serving), and the window after an episode, from the same reader (serving_health.shadow_input).
The live side and the reader are test_serving_health."""

import copy
import unittest
from unittest import mock

import guardian_shadow_plan as gsp
import serving_health as sh
import test_guardian_w8_demand as w8
from test_serving_health import GEMMA, M, NOW, QWEN, unhealthy_reader


class G11Tests(unittest.TestCase):
    """G11 makes live's decision: Saturday's 04:17:22 would-restart (test_guardian_w8_demand,
    the gemma stall G11 restarted without the demand reading) waits under gate.serving while
    OpenRouter has gemma marked degraded, and restarts as logged when it is ok or unknown."""

    def run_with(self, reading):
        observed = w8.observed

        def with_reading(t, *a, **k):
            obs = observed(t, *a, **k)
            obs['network']['servingHealth'] = reading(t) if callable(reading) else reading
            return obs

        with mock.patch.object(w8, 'observed', with_reading):
            return w8.replay(reading=False, end=w8.T0 + 120)

    def restart_at(self, steps):
        return [
            w8.clock(t) for t, d, _ in steps if d['action'] == 'restart' and not d.get('repeat')
        ]

    def test_the_restart_waits_while_unhealthy(self):
        base = self.restart_at(self.run_with(None))
        self.assertEqual(base, [w8.clock(w8.T0)])  # as logged: the would-restart at 04:17:22
        for none in ({'state': 'ok'}, {'state': 'unknown'}, {}):
            self.assertEqual(self.restart_at(self.run_with(none)), base, none)
        marked = {'state': 'unhealthy', 'since': w8.T0 - 3600, 'end': None, 'jitter': 41.0}
        steps = self.run_with(marked)
        self.assertEqual(self.restart_at(steps), [])
        held = [d for t, d, _ in steps if t >= w8.T0]
        self.assertTrue(held)
        for d in held:
            self.assertEqual(d['action'], 'wait')
            self.assertEqual(d['reasons'][:2], [gsp.SERVING_GATE, 'serving.unhealthy'])
        # Before 04:17:22 G11 acted as logged (live's test request at 04:03 was its rung 1); its
        # waits for the restart's grounds now name the gate first.
        before = [d['action'] for t, d, _ in self.run_with(None) if t < w8.T0]
        self.assertEqual([d['action'] for t, d, _ in steps if t < w8.T0], before)

    def test_after_it_ended_the_restart_waits_ten_minutes_plus_jitter(self):
        end = w8.T0 - 5 * M
        steps = self.run_with({'state': 'ok', 'since': None, 'end': end, 'jitter': 41.0})
        self.assertEqual(self.restart_at(steps), [])
        d = [d for t, d, _ in steps if t >= w8.T0][0]
        self.assertEqual(d['reasons'][:2], [gsp.SERVING_GATE, 'serving.ended'])
        self.assertEqual((d['deadline'], d['next']), (end + 600 + 41.0, 'restart'))
        # Past the window: the restart goes.
        steps = self.run_with({'state': 'ok', 'since': None, 'end': w8.T0 - 700, 'jitter': 41.0})
        self.assertEqual(self.restart_at(steps), [w8.clock(w8.T0)])

    def test_the_contract_and_live_agree_on_the_window(self):
        self.assertEqual(gsp.SERVING_AFTER_SECONDS, sh.AFTER_SECONDS)
        self.assertIn('servingHealth', gsp.EXAMPLE_INPUTS['network'])
        reading = {'state': 'unhealthy', 'since': NOW, 'end': None, 'jitter': 3.0, 'extra': 1}
        inputs = copy.deepcopy(gsp.EXAMPLE_INPUTS)
        inputs['network']['servingHealth'] = reading
        cleaned = gsp.clean(inputs, gsp.SPEC)['network']['servingHealth']
        self.assertEqual(cleaned, {'state': 'unhealthy', 'since': NOW, 'jitter': 3.0})

    def test_which_rungs_and_causes_the_gate_holds(self):
        obs = {'network': {'servingHealth': {'state': 'unhealthy'}}}
        ep = {'since': NOW - 600}
        for action, cause, want in (
            ('restart', 'stall', 'serving.unhealthy'),
            ('notify', 'stall', 'serving.unhealthy'),  # live sends no hold notice meanwhile
            ('probe', 'stall', None),  # the test request goes
            ('restart', 'not_eligible', None),  # Darkbloom's eligibility, as live's B23
            ('restart', 'coordinator_offline', None),
            ('reload', 'model_not_loaded', None),
        ):
            with self.subTest(action=action, cause=cause):
                self.assertEqual(gsp.serving_gate(action, cause, obs, ep, NOW)[0], want)
        for reading in (None, {}, {'state': 'ok'}, {'state': 'unknown'}):
            obs = {'network': {'servingHealth': reading}}
            self.assertEqual(gsp.serving_gate('restart', 'stall', obs, ep, NOW), (None, None))

    def test_shadow_input(self):
        health = unhealthy_reader()
        self.assertEqual(
            sh.shadow_input(health, QWEN, NOW + 60),
            {'state': 'unhealthy', 'since': NOW, 'end': None, 'jitter': 0.0},
        )
        self.assertIsNone(sh.shadow_input(None, QWEN, NOW))
        self.assertEqual(sh.shadow_input(health, GEMMA, NOW)['state'], 'unknown')


if __name__ == '__main__':
    unittest.main()
