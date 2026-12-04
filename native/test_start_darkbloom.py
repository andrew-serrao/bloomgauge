"""Start Darkbloom from BloomGauge after a stop that survived a reboot (Andrew, Nov 6).

Nov 5 Darkbloom got a clean `darkbloom stop`: it drained, and its launch agents were disabled
(`launchctl disable`) and unloaded. The Mac rebooted Nov 6 and nothing brought Darkbloom back,
which is right for a stop. Andrew then had no clear way to start it again without Terminal.
The app's banner and the menu bar's Start both send the model controls' `provider-start`: this
checks that it brings Darkbloom back from that state (re-enabled, loaded, serving) and leaves
the Manager as it was.
"""

import unittest
import uuid

import manager
from fake_darkbloom import user_mac

HOLD_SECONDS = 20 * 60


def stop_and_reboot(mac):
    """`darkbloom stop` (drain, disable, bootout), as on Nov 5, and the reboot after it."""
    db = mac.darkbloom
    db.user_run('stop')
    db.disabled = True
    db.unloaded = True
    mac.run(600)
    return mac.clock.now


def start(mac):
    """What the banner and the menu bar send: the model controls' Start, by its version."""
    mac.refresh_ui()
    view = mac.app.provider_control.snapshot()
    body = {
        'action': 'provider-start',
        'requestId': str(uuid.uuid4()),
        'expectedProvider': view.get('version') or '',
    }
    return view, mac.act('provider-start', lambda: mac.app.manual_action(body, 'mac'))


class StartAfterStopTests(unittest.TestCase):
    def mac(self, **spec):
        mac = user_mac(**spec)
        self.addCleanup(mac.stop)
        mac.launch()
        mac.run(120)
        return mac

    def test_start_brings_back_a_stopped_disabled_unloaded_darkbloom(self):
        mac = self.mac()
        mac.ui_on()
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        since = stop_and_reboot(mac)
        self.assertFalse(mac.darkbloom.running())
        view, refused = start(mac)
        # Darkbloom is off, and the status offers Start (what shows the banner and the button).
        self.assertEqual(view['status'], 'stopped')
        self.assertTrue(view['canStart'], view.get('detail'))
        self.assertIsNone(refused)
        mac.run(600)
        db = mac.darkbloom
        self.assertTrue(db.running(), mac.app.detail)
        self.assertFalse(db.disabled)  # launchd starts it again at the next login
        self.assertFalse(db.unloaded)
        self.assertTrue([s for s in db.starts if s[0] >= since])
        result = mac.app.state.get('providerResult') or {}
        self.assertEqual(result.get('status'), 'completed', result)

    def test_start_keeps_the_manager_on_when_it_was_on(self):
        mac = self.mac()
        mac.ui_on()
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        # Darkbloom's own Pause / a stop outside BloomGauge leaves the Manager on.
        stop_and_reboot(mac)
        with mac.app.lock:
            on = manager.active(mac.app.state)
        if not on:
            self.skipTest('the stop turned the Manager off on this path')
        _, refused = start(mac)
        self.assertIsNone(refused)
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding), mac.app.detail)

    def test_start_is_offered_only_while_darkbloom_is_off(self):
        mac = self.mac()
        mac.ui_on()
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        mac.refresh_ui()
        view = mac.app.provider_control.snapshot()
        self.assertEqual(view['status'], 'running')
        self.assertFalse(view['canStart'])


if __name__ == '__main__':
    unittest.main()
