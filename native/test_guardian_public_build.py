"""Guardian is private (native/guardian_*.py): the shared code the public build ships must run
without every one of those modules. Each check runs in a separate interpreter with all of them
blocked (reloading modules in this process would replace classes under later tests).
"""

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

NATIVE = pathlib.Path(__file__).resolve().parent
ROOT = NATIVE.parent
PRIVATE = sorted(p.stem for p in NATIVE.glob('guardian_*.py'))
# Private Guardian modules that aren't bundled: development scripts.
UNBUNDLED = ['guardian_alarm_e2e']
# The UI's private paths (work/open-source-2026-09-25/private-paths.txt): the public sync drops
# them.
PRIVATE_UI = ('lib/guardian-', 'components/dashboard/guardian-')


def without_guardian(code, timeout=300):
    """Run `code` in a fresh interpreter where importing any guardian_* module fails."""
    head = 'import sys\nfor name in %r:\n    sys.modules[name] = None\n' % (PRIVATE,)
    return subprocess.run(
        [sys.executable, '-c', head + code],
        cwd=NATIVE,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


class PublicBuildTests(unittest.TestCase):
    def test_the_private_modules_are_the_ones_the_bundle_lists(self):
        listed = (NATIVE / 'bundle-resources.txt').read_text().split()
        self.assertEqual(
            PRIVATE,
            [
                'guardian_alarm_e2e',  # the alarm's staging end-to-end script (never bundled)
                'guardian_budget',
                'guardian_fit',
                'guardian_heartbeat',
                'guardian_idle',
                'guardian_modes',
                'guardian_pause',  # Pause on battery (the optimizer attaches it)
                'guardian_ports',
                'guardian_power',
                'guardian_quiet',  # b53: the model's normal quiet (the verdict imports it)
                'guardian_release_guard',
                'guardian_report',
                'guardian_shadow',  # G11's runtime (the collector attaches it)
                'guardian_shadow_plan',  # G11's pure plan (guardian_shadow imports it)
                'guardian_verdict',
            ],
        )
        self.assertEqual([m for m in PRIVATE if m + '.py' not in listed], UNBUNDLED)
        self.assertEqual([m for m in UNBUNDLED if m + '.py' in listed], [])

    def test_every_shared_module_imports_and_falls_back(self):
        result = without_guardian(
            'import alerts, collector, manager, notify_settings, optimizer, optimizer_control\n'
            'import stall_control, stall_recovery, fake_darkbloom\n'
            'assert optimizer.Guardian is None and optimizer.KeepLoaded is None\n'
            'assert optimizer.PauseOnBattery is None\n'
            'assert collector.guardian_budget is None and collector.guardian_verdict is None\n'
            'assert collector.GuardianPower is None\n'
            'assert collector.guardian_release_guard is None and collector.guardian_fit is None\n'
            'assert collector.guardian_report is None and collector.guardian_heartbeat is None\n'
            'assert collector.guardian_shadow is None\n'
            'import importlib.util, release_check\n'
            "spec = importlib.util.spec_from_file_location('manifest', 'release-manifest.py')\n"
            'assert spec is not None\n'
            "assert release_check.alarm_endpoint(None) == {'outsideAlarm': 'not in this build'}\n"
            "assert 'power' not in notify_settings.KINDS and 'power' not in notify_settings.URGENT\n"
            '# Offline notices (G7) exist only with guardian_heartbeat, as power alerts with\n'
            '# guardian_power: no Offline switch or default without it.\n'
            "assert 'offline' not in notify_settings.KINDS\n"
            "assert 'offline' not in notify_settings.DEFAULTS['kinds']\n"
            "assert 'offline' not in notify_settings.URGENT\n"
            '# The menu bar glance: no verdict and no idle threshold, the snapshot alone.\n'
            'import menubar_glance\n'
            'assert menubar_glance.IDLE_ALERT_MINUTES is None\n'
            'import bloom_log\n'
            'bloom_log.setup()  # as the app does after its imports: writes what was left out\n'
            "print('ok')\n"
        )
        self.assertEqual(result.stdout.strip(), 'ok', result.stderr[-3000:])
        self.assertNotIn('could not load', result.stderr)  # absent modules are left out quietly

    def with_broken(self, broken, checks):
        """Run `checks` in a fresh interpreter where the modules in `broken` ({name: source})
        are there but fail to load; then set up logging as the app does after its imports.
        Returns (stderr before logging was set up, stderr after it)."""
        with tempfile.TemporaryDirectory() as temp:
            for name, text in broken.items():
                (pathlib.Path(temp) / (name + '.py')).write_text(text)
            code = (
                'import sys\n'
                'sys.path.insert(0, %r)\n'
                'import bloom_log, collector, optimizer\n'
                '%s'
                "sys.stderr.write('logging set up\\n')\n"
                'bloom_log.setup()\n'
                "print('ok')\n" % (temp, checks)
            )
            result = subprocess.run(
                [sys.executable, '-c', code],
                cwd=NATIVE,
                capture_output=True,
                text=True,
                timeout=300,
                env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'},
            )
        self.assertEqual(result.stdout.strip().splitlines()[-1:], ['ok'], result.stderr[-3000:])
        before, _, after = result.stderr.partition('logging set up\n')
        self.assertNotIn('could not load', before)  # nothing is lost before logging starts
        return before, after

    def test_a_module_that_is_there_but_cannot_load_is_logged_and_left_out(self):
        """BK Main's review of Wave 2: an optional Guardian module that fails to load for any
        reason other than being absent (an error while it loads, a broken import of its own)
        is left out as the public build leaves it out, so the collector still starts. It is
        logged with the error once logging is set up (imports come first). The restart budget
        also starts without a broken G1 or G3."""
        _, after = self.with_broken(
            {
                'guardian_fit': "raise RuntimeError('guardian_fit broken on purpose')\n",
                'guardian_release_guard': 'def broken(:\n',  # a syntax error
                'guardian_report': 'from notify_settings import no_such_name\n',
                'guardian_heartbeat': 'import guardian_no_such_helper\n',  # its own import
                'guardian_verdict': "raise RuntimeError('guardian_verdict broken on purpose')\n",
                'guardian_power': "raise OSError('guardian_power broken on purpose')\n",
                'guardian_modes': "raise ValueError('guardian_modes broken on purpose')\n",
                'guardian_idle': 'from manager import no_such_name\n',
                'guardian_pause': "raise RuntimeError('guardian_pause broken on purpose')\n",
                'guardian_shadow': "raise RuntimeError('guardian_shadow broken on purpose')\n",
            },
            'import guardian_budget\n'
            "for name in ('guardian_fit', 'guardian_release_guard', 'guardian_report',\n"
            "             'guardian_heartbeat', 'guardian_verdict', 'GuardianPower',\n"
            "             'guardian_shadow'):\n"
            '    assert getattr(collector, name) is None, name\n'
            'assert optimizer.Guardian is None and optimizer.KeepLoaded is None\n'
            'assert optimizer.PauseOnBattery is None\n'
            'assert collector.guardian_budget is guardian_budget  # without G1 and G3:\n'
            'assert guardian_budget.scope_holds is guardian_budget.autopilot_on is None\n'
            'assert guardian_budget.account_shared is None\n',
        )
        for line in (
            'Fit advice is off: guardian_fit could not load',
            'The update check is off: guardian_release_guard could not load',
            'The reliability report is off: guardian_report could not load',
            'Offline notices are off: guardian_heartbeat could not load',
            'Guardian health is off: guardian_verdict could not load',
            'Power alerts are off: guardian_power could not load',
            'Keep this Mac earning is off: guardian_modes could not load',
            'Keep my model loaded is off: guardian_idle could not load',
            'Pause on battery is off: guardian_pause could not load',
            'The restart budget runs without Keep this Mac earning: guardian_modes could not load',
            'The restart budget counts this account as one Mac: guardian_verdict could not load',
            'The shadow loop is off: guardian_shadow could not load',
        ):
            self.assertEqual(after.count(line), 1, line)
        for error in (
            'RuntimeError: guardian_shadow broken on purpose',
            'RuntimeError: guardian_fit broken on purpose',
            'SyntaxError',
            "cannot import name 'no_such_name' from 'notify_settings'",
            "No module named 'guardian_no_such_helper'",
            'RuntimeError: guardian_verdict broken on purpose',
            'OSError: guardian_power broken on purpose',
            'ValueError: guardian_modes broken on purpose',
            'RuntimeError: guardian_pause broken on purpose',
            "cannot import name 'no_such_name' from 'manager'",
        ):
            self.assertIn(error, after)  # with the error

    def test_a_broken_restart_budget_is_left_out_as_in_the_public_build(self):
        """Left out, the restart budget's absence is the public build's: every provider command
        goes through the limits it always had (Optimizer.guardian_check allows it), and Keep
        this Mac earning runs as it did before the budget ("permissive without it")."""
        _, after = self.with_broken(
            {'guardian_budget': "raise RuntimeError('guardian_budget broken on purpose')\n"},
            'assert collector.guardian_budget is None\n'
            'assert optimizer.Guardian is not None  # the other modules are unaffected\n',
        )
        line = 'The restart budget is off: guardian_budget could not load'
        self.assertEqual(after.count(line), 1)
        self.assertIn('RuntimeError: guardian_budget broken on purpose', after)

    def test_a_simulated_mac_is_managed_and_repaired_without_guardian(self):
        """The manager, its watchdog and the stall ladder as the public build runs them: On, a
        drain of BloomGauge's own that timed out (repaired with a restart), someone else's that
        did (never repaired: Review A1), no budget attached, no loop error."""
        result = without_guardian(
            'from fake_darkbloom import GEMMA, user_mac\n'
            'mac = user_mac(models=[GEMMA], preload=[GEMMA], traffic_seconds=10)\n'
            'mac.restart_budget = True  # asked for; absent, so skipped\n'
            'mac.launch()\n'
            'mac.run(120)\n'
            'assert mac.ui_on() is None, mac.log[-3:]\n'
            'assert mac.run(1200, until=mac.holding), mac.app.detail\n'
            'o = mac.app\n'
            'assert o.guardian is None and o.keep_loaded is None and o.guardian_budget is None\n'
            'assert o.keep_loaded_first_start() is None  # no setting, nothing written\n'
            'db = mac.darkbloom\n'
            "o.note_command('start', GEMMA)  # BloomGauge's own start, whose drain timed out\n"
            "db.proc.lifecycle = {'outcome': 'timedOut', 'remaining': 1}\n"
            'db.disabled = True\n'
            'db.write_state()\n'
            'assert not db.earning_ready()  # repaired at once from here (Darkbloom says so)\n'
            'assert mac.run(1800, until=db.earning_ready), o.detail\n'
            'mac.run(600)\n'
            'starts = len(db.starts)\n'
            "db.proc.lifecycle = {'outcome': 'timedOut', 'remaining': 1}  # `darkbloom stop`\n"
            'db.disabled = True\n'
            'db.write_state()\n'
            'mac.run(3600)\n'
            'assert len(db.starts) == starts, db.starts[starts:]\n'
            "assert 'Stop Darkbloom in the model controls' in o.detail, o.detail\n"
            'o.automatic_control.projection(mac.clock.now)\n'
            'view = o.automatic_control.snapshot()\n'
            "assert 'keepEarning' not in view and 'keepLoaded' not in view\n"
            'assert mac.errors == [], mac.errors\n'
            'mac.stop()\n'
            "print('ok')\n"
        )
        self.assertEqual(result.stdout.strip().splitlines()[-1:], ['ok'], result.stderr[-3000:])

    def test_the_collector_serves_no_guardian_routes_without_guardian(self):
        """The Guardian routes answer 404 in the public build (the UI hides what 404s), and the
        alarm's lifecycle route from the Swift app is harmless there."""
        result = without_guardian(
            'import test_remote, unittest, json, urllib.request, urllib.error\n'
            'class T(test_remote.RemoteHTTPBase):\n'
            '    def test(self):\n'
            "        for path in ('/api/guardian/health', '/api/guardian/updates',\n"
            "                     '/api/guardian/fit', '/api/guardian/report',\n"
            "                     '/api/guardian/alarm', '/api/guardian/shadow'):\n"
            '            with self.assertRaises(urllib.error.HTTPError) as caught:\n'
            '                self.read(self.local, path)\n'
            '            self.assertEqual(caught.exception.code, 404, path)\n'
            '        c = self.local.RequestHandlerClass.collector\n'
            "        headers = {'X-Bloom-Native': c.reputation.native_token or 'x',\n"
            "                   'X-Bloom-Action': 'lifecycle', 'Content-Type': 'application/json'}\n"
            '        with self.assertRaises(urllib.error.HTTPError) as caught:\n'
            "            self.read(self.local, '/api/lifecycle/native', headers,\n"
            "                      json.dumps({'event': 'will-sleep'}).encode())\n"
            '        self.assertIn(caught.exception.code, (403, 404, 501))\n'
            '        c.close()\n'
            '        c.history.close()\n'
            'suite = unittest.defaultTestLoader.loadTestsFromTestCase(T)\n'
            'result = unittest.TextTestRunner(verbosity=0).run(suite)\n'
            "print('ok' if result.wasSuccessful() else 'failed')\n"
        )
        self.assertEqual(result.stdout.strip().splitlines()[-1:], ['ok'], result.stderr[-3000:])

    def test_the_public_tree_typechecks_without_the_private_ui(self):
        """BK Main's review of 7a0a198: a copy of the tree without lib/guardian-* and
        components/dashboard/guardian-* (what the public sync drops) still type-checks. Shared
        code reaches the private cards and screens only through optional-parts.tsx
        (import.meta.glob), never with a static import."""
        tsc = ROOT / 'node_modules' / 'typescript' / 'bin' / 'tsc'
        node = shutil.which('node')
        if not tsc.is_file() or not node:
            self.skipTest('node or TypeScript is not installed in this checkout')
        with tempfile.TemporaryDirectory() as temp:
            out = pathlib.Path(temp)
            copied = dropped = 0
            for folder, dirs, files in os.walk(ROOT):
                dirs[:] = [
                    d for d in dirs if d not in ('node_modules', '.git', '.build', 'dist')
                ]
                for name in files:
                    path = pathlib.Path(folder) / name
                    rel = path.relative_to(ROOT).as_posix()
                    if not (
                        rel in ('tsconfig.json', 'package.json')
                        or name.endswith(('.ts', '.tsx', '.mts', '.css'))
                    ):
                        continue
                    if rel.startswith(PRIVATE_UI):
                        dropped += 1
                        continue
                    (out / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, out / rel)
                    copied += 1
            self.assertGreater(dropped, 5)
            self.assertTrue((out / 'components/dashboard/optional-parts.tsx').is_file())
            (out / 'node_modules').symlink_to(ROOT / 'node_modules')
            result = subprocess.run(
                [node, str(tsc), '--noEmit', '-p', str(out / 'tsconfig.json')],
                cwd=out,
                capture_output=True,
                text=True,
                timeout=600,
            )
            self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-3000:])
            leaks = []
            for path in out.rglob('*.ts*'):
                if 'node_modules' in path.parts:
                    continue
                text = path.read_text(errors='replace')
                if "from './guardian-" in text or "from '@/components/dashboard/guardian-" in text:
                    leaks.append(path.relative_to(out).as_posix())
                if "from '@/lib/guardian-" in text or "from './lib/guardian-" in text:
                    leaks.append(path.relative_to(out).as_posix())
            self.assertEqual(leaks, [])
            self.assertGreater(copied, 100)


if __name__ == '__main__':
    unittest.main()
