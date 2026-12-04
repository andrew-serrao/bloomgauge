"""Offline notices (code name: outside alarm): the development endpoint override is for personal
builds and runs from source only, and beta/release packaging fails if it is enabled or reachable,
or if the bundled module would check in anywhere but bloomformac.com (BK Release, Sep 29; Review
W2-A B3, N1, N11).

Fake app bundles live in temporary folders; release-manifest.py runs on a copy of the few
files it needs, so nothing here builds, signs or installs an app or talks to any website.
"""

import hashlib
import json
import os
import pathlib
import plistlib
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

import guardian_heartbeat as gh
import release_check
from web_push import WebPush

NATIVE = pathlib.Path(__file__).resolve().parent
LOCAL_MOCK = 'http://127.0.0.1:8123/api/alarm/v1'
# BK Release's staging Worker: the bundled module keeps only its SHA-256 (Review A N1).
STAGING = 'https://bloomformac-alarm-staging.andrewsserrao.workers.dev/api/alarm/v1'
PRODUCTION = 'https://bloomformac.com/api/alarm/v1'


def bundle(root, channel, edition, name='BloomGauge Beta.app', module=True):
    app = pathlib.Path(root) / name
    resources = app / 'Contents' / 'Resources'
    resources.mkdir(parents=True)
    (app / 'Contents' / 'Info.plist').write_bytes(plistlib.dumps({'BloomReleaseChannel': channel}))
    (resources / 'product-config.json').write_text(json.dumps({'edition': edition}))
    if module:
        shutil.copy(NATIVE / 'guardian_heartbeat.py', resources)
    return app


def resources(app):
    return app / 'Contents' / 'Resources'


class GateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='bloom-alarm-release-')
        self.root = pathlib.Path(self.tmp.name)
        self.beta = bundle(self.root / 'b', 'beta', 'free')
        self.local = bundle(self.root / 'l', 'local', 'personal', name='BloomGauge.app')

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_personal_builds_and_source_runs_may_override(self):
        self.assertEqual(gh.build_channel(resources(self.beta)), 'beta')
        self.assertEqual(gh.build_channel(resources(self.local)), 'local')
        self.assertEqual(gh.build_channel(NATIVE), 'source')
        self.assertFalse(gh.override_allowed(resources(self.beta)))
        self.assertTrue(gh.override_allowed(resources(self.local)))
        self.assertTrue(gh.override_allowed(NATIVE))
        mixed = [
            bundle(self.root / 'x1', 'local', 'free', name='A.app'),
            bundle(self.root / 'x2', 'beta', 'personal', name='B.app'),
            bundle(self.root / 'x3', 'release', 'free', name='C.app'),
        ]
        for app in mixed:
            with self.subTest(app=app):
                self.assertFalse(gh.override_allowed(resources(app)))
        (self.beta / 'Contents' / 'Info.plist').write_text('not a plist')
        self.assertIsNone(gh.build_channel(resources(self.beta)))
        self.assertFalse(gh.override_allowed(resources(self.beta)))

    def test_the_override_names_only_the_staging_worker_or_a_local_mock(self):
        data = self.root / 'data'
        data.mkdir()
        path = data / gh.OVERRIDE_FILENAME
        self.assertIsNone(gh.endpoint_override(data, resources(self.local)))  # no file
        cases = {
            STAGING: STAGING,
            STAGING + '\n': STAGING,
            LOCAL_MOCK: LOCAL_MOCK,
            gh.ENDPOINT: None,
            STAGING + '/': None,
            STAGING.replace('https:', 'http:'): None,
            'https://evil.andrewsserrao.workers.dev/api/alarm/v1': None,
            STAGING.replace('.workers.dev/', '.workers.dev.evil.test/'): None,
            'http://localhost:8123/api/alarm/v1': None,
            '': None,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                path.write_text(text)
                self.assertEqual(gh.endpoint_override(data, resources(self.local)), expected)
                self.assertIsNone(gh.endpoint_override(data, resources(self.beta)))  # never
        path.unlink()
        target = self.root / 'elsewhere.txt'
        target.write_text(STAGING)
        os.symlink(target, path)
        self.assertIsNone(gh.endpoint_override(data, resources(self.local)))

    def test_the_bundle_keeps_only_a_hash_of_the_staging_worker(self):
        """Review A N1: the module is bundled even before offline notices ship, so it names
        the staging Worker only by the SHA-256 of its URL."""
        self.assertEqual(gh.STAGING_SHA256, hashlib.sha256(STAGING.encode()).hexdigest())
        self.assertTrue(gh.staging(STAGING))
        for other in (STAGING + '/', STAGING.upper(), PRODUCTION, LOCAL_MOCK, '', None, 42):
            with self.subTest(other=other):
                self.assertFalse(gh.staging(other))
        source = (NATIVE / 'guardian_heartbeat.py').read_text()
        self.assertNotIn('workers.dev', source)
        self.assertNotIn(STAGING.split('.')[1], source)

    def test_the_transport_refuses_staging_outside_personal_builds(self):
        with self.assertRaises(ValueError):
            gh.make_transport(STAGING, resources(self.beta))
        transport = gh.make_transport(STAGING, resources(self.local))
        with self.assertRaises(ValueError):  # still only the alarm's own routes
            transport('POST', gh.ENDPOINT + '/beat', b'{}', {}, 1)
        with self.assertRaises(ValueError):
            gh.make_transport('https://example.com/api/alarm/v1', resources(self.local))

    def test_a_source_run_with_the_override_checks_in_with_staging(self):
        data = self.root / 'data'
        push = WebPush(data)
        data.mkdir()
        (data / gh.OVERRIDE_FILENAME).write_text(STAGING)
        collector = SimpleNamespace(
            web_push=push,
            alerts=None,
            usage=SimpleNamespace(version='1.36.64'),
            stop=threading.Event(),
            account='',
        )
        alarm = gh.attach(collector)
        self.assertEqual(alarm.base, STAGING)
        self.assertEqual(alarm.routes['beat'], STAGING + '/beat')
        view = alarm.status()
        self.assertEqual(view['host'], 'bloomformac-alarm-staging.andrewsserrao.workers.dev')
        self.assertTrue(view['development'])
        (data / gh.OVERRIDE_FILENAME).unlink()
        alarm = gh.attach(collector)
        self.assertEqual(alarm.base, gh.ENDPOINT)
        self.assertFalse(alarm.status()['development'])

    def test_the_release_switch_keeps_the_alarm_out_of_beta_builds_until_it_ships(self):
        """RELEASE_ENABLED (BK Release): off, a beta or release build has no alarm at all (no
        card, no routes, no check-ins); personal builds and source runs keep it for testing.
        On, every build has it, still talking only to bloomformac.com in a beta build."""
        data = self.root / 'data'
        push = WebPush(data)
        data.mkdir()
        collector = SimpleNamespace(
            web_push=push,
            alerts=None,
            usage=SimpleNamespace(version='1.36.64'),
            stop=threading.Event(),
            account='',
        )
        with mock.patch.object(gh, 'RELEASE_ENABLED', False):
            self.assertIsNone(gh.attach(collector, resources=resources(self.beta)))
            self.assertIsNotNone(gh.attach(collector, resources=resources(self.local)))
            self.assertIsNotNone(gh.attach(collector))  # a run from source
        with mock.patch.object(gh, 'RELEASE_ENABLED', True):
            alarm = gh.attach(collector, resources=resources(self.beta))
            self.assertIsNotNone(alarm)
            self.assertEqual(alarm.base, gh.ENDPOINT)
        self.assertIs(gh.RELEASE_ENABLED, True)  # on for release 1 (BK Release, Sep 30)

    def test_a_release_build_uses_the_production_host_even_with_the_staging_override(self):
        """Release 1 ships with RELEASE_ENABLED: a beta or release build checks in with
        bloomformac.com only. A staging override left in the data folder (Andrew's iPhone test)
        is ignored there, never followed."""
        data = self.root / 'data'
        data.mkdir()
        (data / gh.OVERRIDE_FILENAME).write_text(STAGING + '\n')
        collector = SimpleNamespace(
            web_push=WebPush(data),
            alerts=None,
            usage=SimpleNamespace(version='1.36.64'),
            stop=threading.Event(),
            account='',
        )
        self.assertIs(gh.RELEASE_ENABLED, True)
        self.assertEqual(gh.ENDPOINT, 'https://bloomformac.com/api/alarm/v1')
        self.assertIsNone(gh.endpoint_override(data, resources=resources(self.beta)))
        alarm = gh.attach(collector, resources=resources(self.beta))
        self.assertIsNotNone(alarm)
        self.assertEqual(alarm.base, gh.ENDPOINT)
        self.assertFalse(alarm.status()['development'])

    def test_credentials_from_another_endpoint_register_again(self):
        data = self.root / 'data'
        data.mkdir()
        saved = {
            'schema': 1,
            'enabled': True,
            'id': 'a' * 32,
            'secret': 'b' * 64,
            'tag': 'c' * 24,
            'registered': True,
            'base': gh.ENDPOINT,
        }
        (data / gh.STATE_FILENAME).write_text(json.dumps(saved))
        self.assertTrue(gh.OutsideAlarm(data, transport=lambda *a: None).saved['registered'])
        staging = gh.OutsideAlarm(data, base=STAGING, transport=lambda *a: None)
        self.assertFalse(staging.saved['registered'])


class ReleaseGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='bloom-alarm-release-')
        self.root = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def guard(self, app):
        """release_check.py's check and the guard itself agree."""
        try:
            first = gh.release_guard(app, PRODUCTION)
        except AssertionError as error:
            self.assertIsInstance(error, gh.ReleaseGuardError)
            with self.assertRaises(gh.ReleaseGuardError):
                release_check.alarm_endpoint(app)
            return str(error)
        self.assertEqual(release_check.alarm_endpoint(app), first)
        return first

    def test_a_beta_bundle_passes_only_with_the_override_unreachable(self):
        beta = bundle(self.root / 'b', 'beta', 'free')
        self.assertEqual(
            self.guard(beta),
            {'channel': 'beta', 'endpointOverride': 'unreachable', 'endpoint': PRODUCTION},
        )
        with mock.patch.object(gh, 'override_allowed', return_value=True):
            self.assertIn('reachable in this beta build', self.guard(beta))
        (resources(beta) / gh.OVERRIDE_FILENAME).write_text(STAGING)
        self.assertIn('an endpoint override is bundled', self.guard(beta))
        (resources(beta) / gh.OVERRIDE_FILENAME).unlink()
        module = resources(beta) / 'guardian_heartbeat.py'
        module.write_text(module.read_text().replace(repr(gh.ENDPOINT), repr(STAGING), 1))
        self.assertIn('not bloomformac.com', self.guard(beta))

    def test_the_endpoint_check_can_fail(self):
        """Review A B3: the bundled module's ENDPOINT is compared, by value (ast), with the
        checker's own literal, never with the source tree's ENDPOINT (which a bad merge could
        change as well: release_check.artifact() makes the bundle equal the source)."""
        evil = 'https://evil.example/api/alarm/v1'
        line = 'ENDPOINT = %r' % PRODUCTION
        cases = {
            'the source and bundle both changed': (line, 'ENDPOINT = %r' % evil),
            'a commented line': (line, '# %s\nENDPOINT = %r' % (line, evil)),
            'set twice': (line, '%s\nENDPOINT = %r' % (line, STAGING)),
            'rebound later': (line, line + '\ndef _swap():\n    global ENDPOINT\n'),
            'not a fixed address': (line, "ENDPOINT = 'https://' + 'bloomformac.com/api/alarm/v1'"),
            'unreadable': (line, line + '\ndef broken(:\n'),
            'missing': (line, 'ENDPOINT_URL = %r' % PRODUCTION),
        }
        for name, (old, new) in cases.items():
            with self.subTest(name):
                beta = bundle(self.root / name.replace(' ', '-'), 'beta', 'free')
                module = resources(beta) / 'guardian_heartbeat.py'
                text = module.read_text()
                self.assertIn(old, text)
                module.write_text(text.replace(old, new, 1))
                with mock.patch.object(gh, 'ENDPOINT', evil):  # the source tree agrees
                    message = self.guard(beta)
                self.assertIsInstance(message, str)
                self.assertTrue(message.startswith('Outside alarm: the bundled '), message)
        self.assertEqual(release_check.ALARM_ENDPOINT, PRODUCTION)
        beta = bundle(self.root / 'caller', 'beta', 'free')
        with self.assertRaises(gh.ReleaseGuardError):
            gh.release_guard(beta, evil)  # the checker's own literal must be bloomformac.com
        with self.assertRaises(gh.ReleaseGuardError):
            gh.release_guard(beta, None)

    def test_the_guard_raises_under_python_o(self):
        """Explicit raises, not assert: python -O (or PYTHONOPTIMIZE) can't skip the check."""
        beta = bundle(self.root / 'o', 'beta', 'free')
        module = resources(beta) / 'guardian_heartbeat.py'
        module.write_text(module.read_text().replace(repr(gh.ENDPOINT), repr(STAGING), 1))
        code = (
            'import sys, guardian_heartbeat as gh\n'
            'assert False, "asserts are on"\n'
            'try:\n'
            '    gh.release_guard(sys.argv[1], %r)\n'
            'except gh.ReleaseGuardError as error:\n'
            '    print("refused:", error)\n' % PRODUCTION
        )
        result = subprocess.run(
            [sys.executable, '-O', '-B', '-c', code, str(beta)],
            cwd=str(NATIVE),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertIn('refused: Outside alarm: the bundled endpoint is not', result.stdout)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])

    def test_personal_or_unreadable_bundles_are_never_released(self):
        local = bundle(self.root / 'l', 'local', 'personal', name='BloomGauge.app')
        self.assertIn('never released', self.guard(local))
        broken = bundle(self.root / 'x', 'beta', 'free', name='X.app')
        (broken / 'Contents' / 'Info.plist').unlink()
        self.assertIn('not a readable app bundle', self.guard(broken))

    def test_the_release_gate_runs_the_check(self):
        text = (NATIVE / 'release_check.py').read_text()
        self.assertIn("checks.check('alarm-endpoint', lambda: alarm_endpoint(app))", text)
        self.assertIn('BLOOM_RELEASE_CHANNEL=beta', (NATIVE / 'package-beta.sh').read_text())
        self.assertIn(
            'release-manifest.py" "$app_dir" "$channel"', (NATIVE / 'build-app.sh').read_text()
        )


class BetaPackagingTests(unittest.TestCase):
    """release-manifest.py, which build-app.sh runs for every bundle (package-beta.sh builds with
    channel beta), stops the build when the override is enabled or reachable."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='bloom-alarm-packaging-')
        source = pathlib.Path(self.tmp.name) / 'source'
        self.native = source / 'native'
        self.native.mkdir(parents=True)
        for name in (
            'release-manifest.py',
            'personal_data.py',
            'guardian_heartbeat.py',
            'web_push.py',
            'installation.py',
            'release-notes.json',
            'update-public.json',
        ):
            shutil.copy(NATIVE / name, self.native)
        self.app = source / '.build' / 'beta' / 'BloomGauge Beta.app'
        (self.app / 'Contents' / 'Resources').mkdir(parents=True)
        shutil.copy(NATIVE / 'guardian_heartbeat.py', self.app / 'Contents' / 'Resources')

    def tearDown(self):
        self.tmp.cleanup()

    def manifest(self, channel, *flags):
        return subprocess.run(
            [sys.executable, '-B', *flags, self.native / 'release-manifest.py', self.app, channel],
            capture_output=True,
            text=True,
            timeout=60,
            env={**os.environ, 'BLOOM_PERSONAL_EMAILS': 'builder@bloom-demo.com'},
        )

    def test_beta_packaging_fails_when_the_override_is_enabled_or_reachable(self):
        result = self.manifest('beta')
        self.assertEqual(result.returncode, 0, result.stderr)
        info = plistlib.loads((self.app / 'Contents' / 'Info.plist').read_bytes())
        self.assertEqual(info['BloomReleaseChannel'], 'beta')
        planted = self.app / 'Contents' / 'Resources' / gh.OVERRIDE_FILENAME
        planted.write_text(STAGING)
        result = self.manifest('beta')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('an endpoint override is bundled', result.stderr)
        # Personal builds read it from the data folder, never from the bundle (Review A N11).
        result = self.manifest('local')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Private/runtime file found', result.stderr)
        planted.unlink()
        module = self.app / 'Contents' / 'Resources' / 'guardian_heartbeat.py'
        module.write_text(module.read_text().replace(repr(gh.ENDPOINT), repr(STAGING), 1))
        result = self.manifest('beta')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('not bloomformac.com', result.stderr)
        # "Reachable": a gate that would let this beta bundle use the staging Worker.
        shutil.copy(NATIVE / 'guardian_heartbeat.py', module)
        gate = (self.native / 'guardian_heartbeat.py').read_text()
        opened = gate.replace(
            "return channel == 'local' and personal_edition(",
            "return channel in ('local', 'beta') and not personal_edition(",
            1,
        )
        self.assertNotEqual(opened, gate)
        (self.native / 'guardian_heartbeat.py').write_text(opened)
        result = self.manifest('beta')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('reachable in this beta build', result.stderr)

    def test_a_changed_endpoint_in_the_source_stops_beta_packaging(self):
        """Review A B3's repro: the source's ENDPOINT set to another address (a test URL, a bad
        merge) and bundled as is. The manifest compares with its own literal, also under -O."""
        evil = 'https://evil.example/api/alarm/v1'
        for path in (
            self.native / 'guardian_heartbeat.py',
            self.app / 'Contents' / 'Resources' / 'guardian_heartbeat.py',
        ):
            path.write_text(path.read_text().replace(repr(gh.ENDPOINT), repr(evil), 1))
        for flags in ((), ('-O',)):
            with self.subTest(flags=flags):
                result = self.manifest('beta', *flags)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('not bloomformac.com', result.stderr)
                self.assertNotIn('Traceback', result.stderr)  # caught: a clear message
        manifest = (NATIVE / 'release-manifest.py').read_text()
        self.assertIn("ALARM_ENDPOINT = 'https://bloomformac.com/api/alarm/v1'", manifest)
        self.assertIn('release_guard(app, ALARM_ENDPOINT)', manifest)

    def test_the_offline_notice_state_never_ships(self):
        """Review A N11: outside-alarm.json holds the bearer secret; like web-push.json it is
        refused in any bundle, with its temporary files."""
        for name in ('outside-alarm.json', '.outside-alarm-x1y2.tmp'):
            for channel in ('beta', 'local'):
                with self.subTest(name=name, channel=channel):
                    planted = self.app / 'Contents' / 'Resources' / name
                    planted.write_text('{}')
                    result = self.manifest(channel)
                    planted.unlink()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('Private/runtime file found: ', result.stderr)
        self.assertEqual(self.manifest('beta').returncode, 0)


class JavascriptTestCommandTests(unittest.TestCase):
    def test_release_check_runs_node_tests_with_the_ts_resolver_like_npm_test(self):
        """Without --import tools/ts-resolve.mjs, 14 test files fail on imports with no extension."""
        source = (NATIVE / 'release_check.py').read_text()
        check = source[source.index("'javascript-tests'") :]
        check = check[: check.index('timeout=')]
        self.assertLess(check.index("'--import'"), check.index("'--test'"))
        self.assertIn('tools/ts-resolve.mjs', check)
        package = (NATIVE.parent / 'package.json').read_text()
        self.assertIn('node --import ./tools/ts-resolve.mjs --test', package)


if __name__ == '__main__':
    unittest.main()
