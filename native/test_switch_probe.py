"""B15: exactly one self-routed test request right after each of BloomGauge's own starts.

Darkbloom routes deadline traffic only to Macs it measured in the last 2 minutes (PR #1230), and a
new session starts unmeasured (Sep 29: the first job came ~6 min after a switch). Once the session
BloomGauge started is warm and trusted, the stall ladder's probe goes out once (stall_control
switch_probe_due, Optimizer.switch_probe). The fake Mac records it (mac.stall_requests); nothing
reaches the real Keychain, Darkbloom's API or a provider on 127.0.0.1.
"""

import unittest

import stall_control
from model_readiness import session_key
from test_fixtures_demand import NOW

Q38 = 'EigenLabs/Qwen3.8-27B-4bit-mtp'
MINUTE = 60


class DueTests(unittest.TestCase):
    """Which provider session is owed its one test request."""

    raw = {
        'pid': 7,
        'started_at': NOW + 40,
        'advertised_models': [Q38],
        'attestation_public_key': 'se-key',
    }

    def due(self, state, raw=None, now=NOW + 300):
        return stall_control.switch_probe_due(state, raw or self.raw, now)

    def test_a_session_bloomgauge_started_is_probed_once(self):
        state = {'providerCommand': {'at': NOW, 'action': 'start', 'model': Q38}}
        key = self.due(state)
        self.assertEqual(key, session_key(self.raw))
        self.assertIsNone(self.due({**state, 'switchProbe': {'session': key, 'at': NOW + 100}}))
        # A new session (a restart) is owed its own.
        again = {**self.raw, 'pid': 8, 'started_at': NOW + 200}
        probed = {**state, 'switchProbe': {'session': key}}
        self.assertEqual(self.due(probed, again), session_key(again))

    def test_other_sessions_are_left_alone(self):
        start = {'at': NOW, 'action': 'start', 'model': Q38}
        self.assertIsNone(self.due({}))  # no BloomGauge command
        self.assertIsNone(self.due({'providerCommand': {**start, 'action': 'stop'}}))
        older = {**self.raw, 'started_at': NOW - 600}  # running before the command
        self.assertIsNone(self.due({'providerCommand': start}, older))
        later = {**self.raw, 'started_at': NOW + 21 * MINUTE}  # Darkbloom's own relaunch, later
        self.assertIsNone(self.due({'providerCommand': start}, later, now=NOW + 22 * MINUTE))
        self.assertIsNone(self.due({'providerCommand': start}, now=NOW + 31 * MINUTE))  # too late
        empty = {**self.raw, 'advertised_models': []}
        self.assertIsNone(self.due({'providerCommand': start}, empty))

    def test_a_test_optimizer_never_reaches_the_real_keychain(self):
        o = type('O', (), {'home': '/tmp/not-home', 'runner': None})()
        self.assertFalse(stall_control.StallControl(o).may_reach_real())
        stub = stall_control.StallControl(
            o, keychain=lambda: None, route=lambda *a: None, local=lambda *a, **k: None
        )
        self.assertTrue(stub.may_reach_real())
        # The real app's optimizer (its own HOME, the real runner) may.
        import pathlib
        import subprocess
        from types import SimpleNamespace

        real = SimpleNamespace(home=pathlib.Path.home(), runner=subprocess.run)
        self.assertTrue(stall_control.StallControl(real).may_reach_real())


class FakeMacTests(unittest.TestCase):
    """A simulated Mac (fake_darkbloom) on gemma: a pick in the model controls, then a relaunch."""

    def test_one_request_after_a_switch_never_repeated(self):
        from fake_darkbloom import GEMMA, QWEN, user_mac

        mac = user_mac(models=[GEMMA], preload=[GEMMA])
        self.addCleanup(mac.stop)
        mac.darkbloom.owner_api_key = 'owner-api-key'
        mac.launch()
        mac.run(10 * MINUTE)
        # Beta 54 (A5): Darkbloom came up with BloomGauge (started 5 minutes before it): that
        # session gets the one request too, as if BloomGauge had started it.
        self.assertEqual([r[1:] for r in mac.stall_requests], [('route', GEMMA)])
        self.assertIsNone(mac.ui_select(QWEN))
        on = lambda: mac.raw().get('advertised_models') == [QWEN] and mac.serving()
        self.assertTrue(mac.run(15 * MINUTE, until=on), mac.app.detail)
        warm = mac.clock.now
        mac.run(2 * MINUTE)
        self.assertEqual([r[1:] for r in mac.stall_requests], [('route', GEMMA), ('route', QWEN)])
        self.assertLess(mac.stall_requests[1][0] - warm, 60)  # right after warm and trusted
        probe = mac.darkbloom.probes[-1]
        self.assertTrue(probe[3])  # served through the fake coordinator, with a fresh prompt
        event = mac.events(('switch-probe',))[-1]
        # b57 names the model; a pick goes by `darkbloom switch` (same session), so it says "Switched to"
        self.assertRegex(event[3], r'^(New session on|Switched to) Qwen 3\.5 35B A3B: one test request')
        self.assertIn('was served', event[3])
        # Never repeated, never a keep-alive, and not again after BloomGauge relaunches (the
        # session started long before the relaunch).
        mac.run(40 * MINUTE)
        mac.launch()
        mac.run(10 * MINUTE)
        self.assertEqual(len(mac.stall_requests), 2)
        self.assertEqual(len(mac.events(('switch-probe',))), 2)
        self.assertEqual(mac.errors, [])

    def test_the_request_is_not_counted_as_network_work(self):
        # The daemon counts it as served; the stall ladder, the restart budget's paid work and the
        # spike lane's idle rule read this Mac's recorded jobs, which leave it out (Guardian
        # replay: a locked-out session must still look unworked).
        from fake_darkbloom import GEMMA, QWEN, user_mac

        mac = user_mac(models=[GEMMA], preload=[GEMMA], traffic_seconds=None)
        self.addCleanup(mac.stop)
        mac.darkbloom.owner_api_key = 'owner-api-key'
        mac.launch()
        mac.app.launched_at = None  # a switch's request only (the startup one: the test above)
        mac.run(5 * MINUTE)
        self.assertIsNone(mac.ui_select(QWEN))
        on = lambda: mac.raw().get('advertised_models') == [QWEN] and mac.serving()
        self.assertTrue(mac.run(15 * MINUTE, until=on), mac.app.detail)
        mac.run(5 * MINUTE)
        self.assertEqual(len(mac.stall_requests), 1)
        self.assertEqual(mac.raw()['stats']['requests_served'], 1)
        with mac.history.lock:
            ready, jobs = mac.history.db.execute(
                'SELECT SUM(seconds), SUM(jobs) FROM opt_ready_minutes WHERE model=?', (QWEN,)
            ).fetchone()
        self.assertGreater(ready, 120)  # its ready minutes are recorded ...
        self.assertEqual(jobs, 0)  # ... without the test request's job
        self.assertEqual(mac.errors, [])


if __name__ == '__main__':
    unittest.main()
