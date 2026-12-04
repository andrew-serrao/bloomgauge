"""Test builds send nothing to the website's counters (installation.test_build, beta 51): no
anonymous setup counts, no anonymous usage data (feature counts, and pay summaries since beta 52),
no usage reports and no invitation to share them, and the setup screen and More → Help → About don't say
anything is shared.
Release builds (edition free) and personal builds (edition personal) are unchanged.

The marker is the bundle's product-config.json: `testBuild` (BLOOM_TEST_BUILD=1
./native/build-app.sh, written by release-manifest.py for local builds only) or `setupTest` (the
setup test build of the onb-testbuild branches). Here a temporary product-config.json stands in
for the bundle's. Temporary folders only; every sender goes through a stub."""

from datetime import datetime
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

from collector import Collector
import feature_counts as fc
from history import History
import installation
import pay_sharing
import setup_counts as sc
import test_remote

NATIVE = Path(__file__).resolve().parent
CT = ZoneInfo('America/Chicago')
T0 = datetime(2026, 10, 2, 9, tzinfo=CT).timestamp()  # Fri Oct 2, 09:00 Central
DAY = 86400
VERSION = '1.36.70'
NEW_INSTALL = {'completed': False, 'existingInstall': False, 'completedAt': None}

RELEASE = {'edition': 'free'}
PERSONAL = {'edition': 'personal'}
TEST = {'edition': 'personal', 'testBuild': True}  # BLOOM_TEST_BUILD=1
SETUP_TEST = {'edition': 'personal', 'setupTest': True}  # the onb-testbuild setup test build


def no_network(*args, **kwargs):
    raise AssertionError('a sender tried the real network')


class Site:
    """The stubbed website: 204 to everything, and every request it got, decoded."""

    def __init__(self):
        self.requests = []

    def __call__(self, url, body, headers, timeout):
        self.requests.append({'url': url, 'body': json.loads(body)})
        return 204


def use_build(case, product):
    """installation.test_build reads `product` as the bundle's product-config.json until the
    test ends (the real function and file reading, only its default path changed)."""
    folder = tempfile.mkdtemp(prefix='bloom-product-')
    case.addCleanup(shutil.rmtree, folder, True)
    config = Path(folder) / 'product-config.json'
    config.write_text(json.dumps(product))
    patcher = mock.patch.object(installation.test_build, '__defaults__', (config,))
    patcher.start()
    case.addCleanup(patcher.stop)


class Base(unittest.TestCase):
    def setUp(self):
        guard = mock.patch.object(urllib.request, 'build_opener', no_network)
        guard.start()
        self.addCleanup(guard.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def folder(self):
        return Path(tempfile.mkdtemp(dir=self.tmp.name))


class MarkerTests(unittest.TestCase):
    def test_only_test_build_or_setup_test_marks_a_test_build(self):
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / 'product-config.json'
            self.assertFalse(installation.test_build(config))  # no config: a run from source
            for text, expected in (
                (json.dumps(RELEASE), False),
                (json.dumps(PERSONAL), False),
                (json.dumps(TEST), True),
                (json.dumps(SETUP_TEST), True),
                ('{"edition": "free", "testBuild": true}', True),
                ('{"testBuild": "true"}', False),
                ('{"testBuild": 1}', False),
                ('{"testBuild": false, "setupTest": false}', False),
                ('[]', False),
                ('not json', False),
            ):
                with self.subTest(text=text):
                    config.write_text(text)
                    self.assertIs(installation.test_build(config), expected)

    def test_a_run_from_source_is_not_a_test_build(self):
        self.assertFalse((NATIVE / 'product-config.json').exists())
        self.assertIs(installation.test_build(), False)


class ManifestTests(unittest.TestCase):
    """release-manifest.py, which build-app.sh runs for every bundle, writes the marker only for
    BLOOM_TEST_BUILD=1, and only into a local build: a release can never be a test build."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='bloom-test-build-manifest-')
        self.addCleanup(self.tmp.cleanup)
        source = Path(self.tmp.name) / 'source'
        self.native = source / 'native'
        self.native.mkdir(parents=True)
        for name in (
            'release-manifest.py',
            'personal_data.py',
            'installation.py',
            'release-notes.json',
            'update-public.json',
        ):
            shutil.copy(NATIVE / name, self.native)
        self.app = source / '.build' / 'BloomGauge.app'
        (self.app / 'Contents' / 'Resources').mkdir(parents=True)

    def manifest(self, channel, test_build=None, maintainer='1', identity=None):
        drop = ('BLOOM_TEST_BUILD', 'BLOOM_MAINTAINER_BUILD', 'BLOOM_SIGN_IDENTITY')
        env = {k: v for k, v in os.environ.items() if k not in drop}
        env['BLOOM_PERSONAL_EMAILS'] = 'builder@bloom-demo.com'
        if maintainer is not None:
            env['BLOOM_MAINTAINER_BUILD'] = maintainer
        if identity is not None:
            env['BLOOM_SIGN_IDENTITY'] = identity
        if test_build is not None:
            env['BLOOM_TEST_BUILD'] = test_build
        return subprocess.run(
            [sys.executable, '-B', self.native / 'release-manifest.py', self.app, channel],
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
        )

    def product(self):
        return json.loads((self.app / 'Contents/Resources/product-config.json').read_text())

    def info(self):
        return plistlib.loads((self.app / 'Contents/Info.plist').read_bytes())

    def test_every_channel_is_the_same_app(self):
        """One app: the public id cannot change (Sparkle refuses an update to a new bundle id), so a
        personal build shares its bundle id, executable and data folder. Only the channel, the
        edition and the updater differ."""
        keys = ('CFBundleIdentifier', 'CFBundleExecutable', 'BloomDataDirectory')
        seen = {}
        for channel in ('beta', 'local'):
            self.assertEqual(self.manifest(channel).returncode, 0)
            info = self.info()
            seen[channel] = info
            self.assertEqual(info['BloomReleaseChannel'], channel)
        for key in keys:
            self.assertEqual(seen['beta'][key], seen['local'][key], key)
        self.assertEqual(seen['beta']['CFBundleIdentifier'], 'local.bloom.dashboard.beta')
        self.assertEqual(seen['beta']['BloomDataDirectory'], 'Bloom Dashboard Beta')
        self.assertIn('SUFeedURL', seen['beta'])
        self.assertNotIn('SUFeedURL', seen['local'])

    def test_release_and_personal_builds_have_no_marker(self):
        for channel, product in (('beta', RELEASE), ('local', PERSONAL)):
            with self.subTest(channel=channel):
                result = self.manifest(channel)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.product(), product)
                self.assertFalse(
                    installation.test_build(self.app / 'Contents/Resources/product-config.json')
                )
        result = self.manifest('local', '')  # set but empty: unset
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.product(), PERSONAL)

    def test_a_local_test_build_is_marked_and_has_no_updater(self):
        result = self.manifest('local', '1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.product(), TEST)
        self.assertTrue(
            installation.test_build(self.app / 'Contents/Resources/product-config.json')
        )
        # No update check can go out: Sparkle has no feed in a local build, and the app starts
        # it only in beta-channel builds (App.swift).
        info = self.info()
        self.assertEqual(info['BloomReleaseChannel'], 'local')
        self.assertFalse({k for k in info if k.startswith('SU')})
        self.assertRegex(
            (NATIVE / 'App.swift').read_text(),
            r'forInfoDictionaryKey:"BloomReleaseChannel"\) as\? String == "beta" \{\s*'
            r'updates = BloomUpdates\(\)',
        )

    def test_an_outside_build_is_a_test_build(self):
        """Open source: a bundle signed ad hoc without BLOOM_MAINTAINER_BUILD=1 (a contributor's
        own build) is marked, so its pay never reaches the shared figures. A Developer ID build
        or the maintainer's own install is not."""
        for channel in ('local', 'beta'):
            for identity in (None, '-', ''):
                with self.subTest(channel=channel, identity=identity):
                    result = self.manifest(channel, maintainer=None, identity=identity)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIs(self.product().get('testBuild'), True)
        for channel, product in (('beta', RELEASE), ('local', PERSONAL)):
            with self.subTest(channel=channel, identity='Developer ID'):
                result = self.manifest(channel, maintainer=None, identity='Developer ID Application: X')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.product(), product)
        for value in ('yes', '0'):
            with self.subTest(maintainer=value):
                result = self.manifest('local', maintainer=value)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('BLOOM_MAINTAINER_BUILD must be 1 or unset.', result.stderr)
        self.assertRegex(
            (NATIVE / 'release_check.py').read_text(),
            r"product-config.json'\)\.read_text\(\)\) == \{'edition': 'free'\}",
        )

    def test_a_release_can_never_be_a_test_build(self):
        result = self.manifest('beta', '1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('A test build (BLOOM_TEST_BUILD=1) is a local build only.', result.stderr)
        self.assertFalse((self.app / 'Contents/Resources/product-config.json').exists())
        for value in ('yes', 'true', '0'):
            with self.subTest(value=value):
                result = self.manifest('local', value)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('BLOOM_TEST_BUILD must be 1 or unset.', result.stderr)


class SetupCountsTests(Base):
    def make(self, product):
        use_build(self, product)
        history = History(self.folder() / 'history.sqlite3')
        self.addCleanup(history.close)
        history.cache('setup-v1', dict(NEW_INSTALL))
        site = Site()
        counts = sc.SetupCounts(history, transport=site, now=lambda: T0, version=VERSION)
        return counts, site, history

    @staticmethod
    def set_up_this_mac(counts):
        """The setup screen: first launch, checks passed, "Agree and set up" ticked; then the
        collector's thread."""
        counts.record('app_first_launch')
        counts.action({'action': 'checks', 'passed': True})
        counts.action({'action': 'press', 'button': 'agree-setup', 'on': True})
        return counts.tick()

    def test_a_test_build_keeps_and_sends_no_setup_counts(self):
        for product in (TEST, SETUP_TEST):
            with self.subTest(product=product):
                counts, site, history = self.make(product)
                self.assertFalse(counts.enabled)
                # Neither the setup screen's line nor the switch in More shows.
                self.assertEqual(counts.view(), {'available': False, 'on': False})
                self.assertIsNone(self.set_up_this_mac(counts))
                self.assertEqual(counts.set_on(True), {'available': False, 'on': False})
                self.assertFalse(counts.record('setup_finished'))
                self.assertIsNone(counts.tick(T0 + 2 * DAY))
                self.assertEqual(site.requests, [])
                self.assertIsNone(history.cache(sc.KEY))  # nothing kept either
                # Its thread has nothing to do.
                stop = threading.Event()
                thread = threading.Thread(target=counts.loop, args=(None, stop), daemon=True)
                thread.start()
                thread.join(2)
                stop.set()
                self.assertFalse(thread.is_alive())

    def test_release_and_personal_builds_send_as_before(self):
        for product in (RELEASE, PERSONAL):
            with self.subTest(product=product):
                counts, site, history = self.make(product)
                self.assertEqual(counts.view(), {'available': True, 'on': True})
                self.assertEqual(self.set_up_this_mac(counts), 204)
                self.assertEqual(
                    [r['body'] for r in site.requests],
                    [
                        {
                            'version': VERSION,
                            'events': [
                                {'event': 'app_first_launch'},
                                {'event': 'setup_check_passed'},
                                {'event': 'setup_agreed'},
                            ],
                        }
                    ],
                )
                self.assertEqual(
                    history.cache(sc.KEY)['sent'],
                    ['app_first_launch', 'setup_agreed', 'setup_check_passed'],
                )


class FeatureCountsTests(Base):
    def make(self, product):
        use_build(self, product)
        folder, site, wall = self.folder(), Site(), [T0]
        counts = fc.FeatureCounts(
            folder,
            sharing=lambda: True,  # even with optional usage sharing on
            transport=site,
            now=lambda: wall[0],
            version=VERSION,
        )
        return counts, site, wall, folder

    @staticmethod
    def use_the_app(counts, wall):
        """Agree on the setup screen, a day of use, then the next day's first batch and the
        collector's thread."""
        counts.agree()
        counts.set_on(True)
        counts.record({'screen.more': 2, 'action.model_switch': 1})
        wall[0] = T0 + DAY
        counts.record({'screen.macs': 1})
        return counts.tick()

    def test_a_test_build_keeps_and_sends_no_usage_data(self):
        for product in (TEST, SETUP_TEST):
            with self.subTest(product=product):
                counts, site, wall, folder = self.make(product)
                self.assertFalse(counts.enabled)
                self.assertIsNone(self.use_the_app(counts, wall))
                self.assertIsNone(counts.tick(T0 + 3 * DAY))
                self.assertEqual(site.requests, [])
                self.assertFalse((folder / fc.FILE).exists())
                self.assertEqual(counts.state, fc.fresh())
                # No switch in More, the page doesn't count, and the quiet ask never shows.
                self.assertEqual(
                    counts.view(), {'available': False, 'on': False, 'counting': False}
                )
                self.assertFalse(fc.Ask(None, counts).show())

    def test_release_and_personal_builds_send_as_before(self):
        for product in (RELEASE, PERSONAL):
            with self.subTest(product=product):
                counts, site, wall, folder = self.make(product)
                self.assertEqual(self.use_the_app(counts, wall), 204)
                self.assertEqual(
                    [r['body'] for r in site.requests],
                    [{'version': VERSION, 'counts': {'action.model_switch': 1, 'screen.more': 2}}],
                )
                self.assertEqual(json.loads((folder / fc.FILE).read_text())['choice'], 'on')
                self.assertTrue(counts.view()['available'])


class CollectorTests(Base):
    """The whole collector of each build: its senders, and optional usage sharing."""

    def make(self, product):
        use_build(self, product)
        folder = self.folder()
        c = Collector(home=folder, data_path=folder / 'history.sqlite3')
        self.addCleanup(c.history.close)
        self.addCleanup(c.close)
        sent = []
        c.usage.reporter._transport = lambda *args: sent.append(args) or 200
        c.history.cache('setup-v1', {'completed': True, 'completedAt': time.time() - 3600})
        return c, sent

    @staticmethod
    def drain(c):
        worker = c.usage.reporter._worker
        if worker:
            worker.join(timeout=2)

    def test_a_test_build_sends_no_usage_reports_and_never_asks(self):
        for product in (TEST, SETUP_TEST):
            with self.subTest(product=product):
                c, sent = self.make(product)
                self.assertIs(c.test_build, True)
                self.assertFalse(c.setup_counts.enabled)
                self.assertFalse(c.feature_counts.enabled)
                self.assertFalse(c.pay_sharing.enabled)
                status = c.usage.status()
                self.assertIs(status['testBuild'], True)
                self.assertIs(status['enabled'], False)
                self.assertIs(status['invitationEligible'], False)  # no invitation card
                offer = c.usage.action({'action': 'offer-invitation'})
                self.assertIs(offer['invitationOffered'], False)
                with self.assertRaises(PermissionError):  # More → Help → About can't turn it on
                    c.usage.action({'action': 'consent', 'enabled': True})
                self.assertIs(c.usage.status()['enabled'], False)
                # Even a consent saved some other way never reaches the website, and the
                # counts don't follow it.
                c.usage.reporter.set_consent(True)
                self.assertIs(c.usage.reporter.status()['enabled'], True)
                c.usage.observe()
                self.drain(c)
                self.assertEqual(sent, [])
                self.assertFalse(c.feature_counts.on())
                c.usage.action({'action': 'consent', 'enabled': False})  # off stays possible
                self.drain(c)
                self.assertEqual(sent, [])

    def test_release_and_personal_builds_are_unchanged(self):
        for product in (RELEASE, PERSONAL):
            with self.subTest(product=product):
                c, sent = self.make(product)
                self.assertIs(c.test_build, False)
                self.assertTrue(c.setup_counts.enabled)
                self.assertTrue(c.feature_counts.enabled)
                self.assertTrue(c.pay_sharing.enabled)
                status = c.usage.status()
                self.assertNotIn('testBuild', status)
                self.assertIs(status['invitationEligible'], True)
                c.usage.action({'action': 'consent', 'enabled': True})
                self.drain(c)
                self.assertIs(c.usage.status()['enabled'], True)
                self.assertTrue(sent)  # usage reports go out as before
                self.assertTrue(c.feature_counts.on())  # and the counts follow usage sharing


class TestBuildRouteTests(test_remote.RemoteHTTPBase):
    """A test build's routes, as the page sees them: no counts line or switch, no usage data
    sentence on the setup screen, usage sharing off in More → Help → About, and nothing kept or sent."""

    product = TEST

    def setUp(self):
        use_build(self, self.product)
        super().setUp()
        self.c = self.local.RequestHandlerClass.collector
        self.site = mock.Mock(side_effect=AssertionError('a test build sent counts'))
        self.c.setup_counts.transport = self.site
        self.c.feature_counts.transport = self.site
        self.c.pay_sharing.transport = self.site
        self.c.usage.reporter._transport = self.site

    def tearDown(self):
        self.c.close()
        super().tearDown()
        self.c.history.close()

    def get(self, path, server=None, headers=None):
        with self.read(server or self.local, path, headers) as response:
            return json.load(response)

    def post(self, path, action, data):
        headers = {'Content-Type': 'application/json', 'X-Bloom-Action': action}
        with self.read(self.local, path, headers, json.dumps(data).encode()) as response:
            return json.load(response)

    def test_the_setup_screen_offers_keeps_and_sends_nothing(self):
        setup = self.get('/api/setup')
        self.assertIs(setup['completed'], False)
        self.assertIs(setup['testBuild'], True)  # no "shares anonymous usage data" sentence
        self.assertEqual(self.get('/api/setup-counts'), {'available': False, 'on': False})
        none = {'available': False, 'on': False, 'counting': False, 'ask': False, 'askFor': []}
        self.assertIs(self.get('/api/pay-sharing')['available'], False)  # no switch
        self.assertEqual(self.get('/api/feature-counts'), none)
        self.assertEqual(
            self.post('/api/setup-counts', 'setup-counts', {'action': 'checks', 'passed': True}),
            {'available': False, 'on': False},
        )
        self.post(
            '/api/setup-counts',
            'setup-counts',
            {'action': 'press', 'button': 'agree-setup', 'on': True},
        )
        self.post('/api/setup', 'setup', {'action': 'complete', 'understood': True})
        self.post('/api/feature-counts', 'feature-counts', {'action': 'set', 'on': True})
        self.post(
            '/api/feature-counts',
            'feature-counts',
            {'action': 'count', 'counts': {'screen.more': 1}},
        )
        self.assertIsNone(self.c.history.cache(sc.KEY))
        self.assertEqual(self.c.feature_counts.state, fc.fresh())
        self.assertEqual(self.get('/api/feature-counts'), none)
        self.assertIsNone(self.c.history.cache(pay_sharing.CACHE_KEY))  # Agree: still nothing
        self.assertIs(self.get('/api/pay-sharing')['on'], False)
        self.assertIsNone(self.c.setup_counts.tick(time.time() + DAY))
        self.assertIsNone(self.c.feature_counts.tick(time.time() + DAY))
        self.c.pay_sharing.curves_source = lambda now: {'gemma': {'hours': 9}}
        self.c.pay_sharing.tick()
        self.site.assert_not_called()

    def test_more_about_shows_usage_sharing_off(self):
        usage = self.get('/api/usage')
        self.assertIs(usage['testBuild'], True)
        self.assertIs(usage['enabled'], False)
        self.assertIs(usage['invitationEligible'], False)
        with self.assertRaises(urllib.error.HTTPError) as refused:
            self.post('/api/usage', 'usage', {'action': 'consent', 'enabled': True})
        self.assertEqual(refused.exception.code, 403)
        self.assertIs(self.get('/api/usage')['enabled'], False)
        self.site.assert_not_called()


class ReleaseRouteTests(TestBuildRouteTests):
    """The same routes in a release build: as before (the counts line, the usage data sentence,
    usage sharing's button)."""

    product = RELEASE

    def test_the_setup_screen_offers_keeps_and_sends_nothing(self):
        setup = self.get('/api/setup')
        self.assertIs(setup['completed'], False)
        self.assertNotIn('testBuild', setup)
        self.assertEqual(self.get('/api/setup-counts'), {'available': True, 'on': True})
        self.assertIs(self.get('/api/feature-counts')['available'], True)
        self.assertIs(self.get('/api/pay-sharing')['available'], True)
        self.assertEqual(
            [sc.item_key(i) for i in self.c.history.cache(sc.KEY)['queue']], ['app_first_launch']
        )
        self.site.assert_not_called()  # routes never send; the collector's thread does

    def test_more_about_shows_usage_sharing_off(self):
        usage = self.get('/api/usage')
        self.assertNotIn('testBuild', usage)
        self.assertIs(usage['enabled'], False)


if __name__ == '__main__':
    unittest.main()
