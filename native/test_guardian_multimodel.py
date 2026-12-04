"""A Mac where Darkbloom serves four models (JMe's M5 Ultra, Oct 2; work/reliability-research-
2026-09-29/MULTIMODEL-KEEP-EARNING.md): four models selected in Darkbloom (provider.toml's
[backend] enabled_models and four --model picks in its launch agent), the Manager off (Manual,
mode observe), Keep this Mac earning (G1) and Keep my model loaded (G2) on. Darkbloom keeps three
of the four loaded (max_model_slots) and swaps out the least recently used one.

BloomGauge runs one model or a pair, so the list is the user's: over six hours nothing may send
`darkbloom start --model` (which would replace it) or change provider.toml or the launch agent,
and the Guardian card says plainly that Darkbloom runs the list itself.

Everything runs against fake_darkbloom (a temporary HOME, a virtual clock and fake commands):
nothing reaches the real ~/.darkbloom, launchd or the network."""

import unittest
import uuid

import guardian_modes as gm
from fake_darkbloom import GEMMA, GPT, QWEN, QWEN38, parse_toml, user_mac
from test_guardian_idle import idle_command
from test_guardian_modes import quiet_stall

FOUR = [GEMMA, QWEN, GPT, QWEN38]
SLOTS = 3  # Darkbloom's max_model_slots default: three of the four stay loaded
HOURS = 6
ROTATE_SECONDS = 15 * 60


def rotate(mac):
    """Darkbloom's own slot cap: three of the four loaded; the least recently used one makes
    way for the cold one (JME-WARM-SLOTS.md). Not a stall, an idle unload or a switch."""
    db = mac.darkbloom
    now = mac.clock.time()
    with db.lock:
        proc = db.proc
        if proc is None:
            return
        while len(proc.warm) > SLOTS:  # the startup preload loaded all four
            oldest = min(proc.warm, key=proc.warm.get)
            del proc.warm[oldest]
            db.unloads.append((now, oldest))
        cold = [m for m in proc.models if m not in proc.warm]
        if cold and len(proc.warm) == SLOTS:
            oldest = min(proc.warm, key=proc.warm.get)
            del proc.warm[oldest]
            db.unloads.append((now, oldest))
            proc.warm[cold[0]] = now
            proc.current = cold[0]
        db.loaded_store = sorted(proc.warm)
        db.write_state()


class FourModelMacTests(unittest.TestCase):
    def mac(self, version, plist_models=None):
        mac = idle_command(
            user_mac(
                models=FOUR,
                plist_models=plist_models,
                memory_gb=256,
                chip='Apple M5 Ultra',
                version=version,
            )
        )
        self.addCleanup(mac.stop)
        mac.launch()
        quiet_stall(mac.app)
        mac.run(120)
        return mac

    def keep_loaded_on(self, mac):
        o = mac.app
        o.automatic_control.action(
            {'action': 'keep-loaded', 'requestId': str(uuid.uuid4()), 'enabled': True}, 'mac'
        )
        o.keep_loaded.applier.join(10)
        mac.run(60)
        return o.keep_loaded.view()

    def model_starts(self, mac):
        """Every `darkbloom start` argv with a --model, from anyone."""
        return [a for _, a in mac.darkbloom.commands if 'start' in a[1:2] and '--model' in a]

    def test_six_hours_send_no_model_command_and_change_no_setting(self):
        # The launch agent with the four picks, or with one stale --model (the model controls
        # then read that one model as the selection: Optimizer.read_options).
        for version, plist_models in (('0.9.11', None), ('0.9.16', None), ('0.9.16', [GEMMA])):
            with self.subTest(version=version, plist_models=plist_models):
                self.six_hours(version, plist_models)

    def six_hours(self, version, plist_models):
        mac = self.mac(version, plist_models)
        db = mac.darkbloom
        o = mac.app
        listed = parse_toml(db.config_path().read_text())['backend']['enabled_models']
        self.assertEqual(listed, FOUR)
        self.assertEqual(db.plist_args().count('--model'), len(plist_models or FOUR))
        plist = db.plist_path.read_bytes()
        self.assertEqual(sorted(mac.raw()['advertised_models']), sorted(FOUR))
        with o.lock:
            self.assertEqual(o.state.get('mode') or 'observe', 'observe')  # the Manager off
        self.assertTrue(gm.enabled(o.state))  # Keep this Mac earning on (the default)
        # Keep my model loaded on: Darkbloom's own `darkbloom idle keep-loaded` changes only
        # idle_timeout_mins; its one restart (`start --model`) waits for 1-2 models.
        self.keep_loaded_on(mac)
        self.assertTrue(o.keep_loaded.memory['enabled'])
        toml = db.config_path().read_bytes()
        self.assertEqual(parse_toml(toml.decode())['backend']['enabled_models'], FOUR)
        rotations = len(db.unloads)
        steps = HOURS * 3600 // ROTATE_SECONDS
        for step in range(steps):
            if step == steps // 2:
                # A relaunch that fails halfway (launchctl bootstrap error 5): the Guardian's one
                # repair loads the same launch agent again, which keeps every model.
                db.failed_restart()
            rotate(mac)
            mac.run(ROTATE_SECONDS)
        rotate(mac)
        mac.run(60)
        self.assertEqual(mac.errors, [])
        self.assertGreaterEqual(len(db.unloads) - rotations, steps)
        self.assertEqual(len(mac.raw()['warm_models']), SLOTS)
        self.assertEqual(len(db.bootstraps), 1)
        self.assertTrue(db.running())
        # No model command from anyone, no restart or switch of any kind.
        self.assertEqual(self.model_starts(mac), [])
        self.assertEqual((db.starts, db.switches, db.restarts), ([], [], []))
        # The user's list is untouched: provider.toml and the launch agent byte for byte.
        self.assertEqual(db.config_path().read_bytes(), toml)
        self.assertEqual(db.plist_path.read_bytes(), plist)
        self.assertEqual(sorted(mac.raw()['advertised_models']), sorted(FOUR))
        # Keep my model loaded never restarted Darkbloom for its setting.
        restarted = [e for e in mac.events(['keep-loaded']) if 'restarted Darkbloom' in e[3]]
        self.assertEqual(restarted, [])
        # The card: Darkbloom's own list in plain words, On, nothing to fix.
        view = mac.control_view()['keepEarning']
        self.assertEqual(
            view['detail'],
            'Darkbloom runs your 4 models itself. BloomGauge watches and won’t change the list.',
        )
        self.assertIsNone(view['attention'])
        seen = (view['scope'], view['enabled'], view['keepWarm'])
        self.assertEqual(seen, ('manual', True, False))
        # Its one action: the launch agent loaded again, in the list's own words.
        [repair] = mac.events(['guardian'])
        self.assertIsNone(repair[2])  # no one model of the list
        self.assertIn('your 4 models (Manual)', repair[3])
        self.assertEqual(view['last']['action'], 'bootstrap')


if __name__ == '__main__':
    unittest.main()
