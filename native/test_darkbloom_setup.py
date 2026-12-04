"""BloomGauge sets up Darkbloom (darkbloom_setup.py; SPEC-DARKBLOOM-SETUP §1-§5, §8-§10, §12).

Every test uses fake_darkbloom.SetupDarkbloom: a temporary HOME, fake Darkbloom/codesign/spctl/
launchctl/Trash commands and a fake opener. Nothing reaches the network, the real ~/.darkbloom,
the real launchd domain or the real Trash."""

import copy
import json
import os
import pathlib
import signal
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import uuid
from unittest import mock

import darkbloom_install as di
import darkbloom_setup as ds
from fake_darkbloom import (
    GEMMA,
    LOGIN_CODE,
    LOGIN_URL,
    QWEN,
    SETUP_CATALOG,
    FakeOpener,
    FakeOptimizer,
    SetupDarkbloom,
    make_bundle,
)
from history import History

GIB = 1024**3
CHOICES = {'openAtLogin': True, 'manager': True, 'keepLoaded': True, 'notifications': True}
# What reading the state may run: nothing that changes anything.
READ_ONLY = (
    ['/usr/bin/sw_vers', '-productVersion'],
    ['/usr/bin/codesign', '--verify', '--deep', '--strict'],
    ['models', 'list', '--json'],
)


def rid():
    return str(uuid.uuid4())


class Harness(unittest.TestCase):
    def make(self, state='not-installed', optimizer=True, keep_loaded=True, default=False, **fake):
        mac = SetupDarkbloom(state, **{k: v for k, v in fake.items() if k in ('macos', 'model', 'login', 'memory_gb')})
        self.addCleanup(mac.close)
        data, release = make_bundle(mac.home.parent / 'src', **fake.get('bundle', {}))
        opener = FakeOpener(release, data)
        history = History(':memory:')
        self.addCleanup(history.close)
        opt = FakeOptimizer(mac, keep_loaded=keep_loaded, default=default) if optimizer else None
        setup = self.build(mac, history, opt, opener)
        self.mac, self.setup, self.opener, self.release, self.opt, self.history = (
            mac, setup, opener, release, opt, history,
        )
        return setup

    def build(self, mac, history, opt, opener, **kwargs):
        setup = ds.DarkbloomSetup(
            history,
            mac.home,
            optimizer=opt,
            runner=mac.run,
            popen=mac.popen,
            opener=opener,
            catalog=lambda: copy.deepcopy(SETUP_CATALOG),
            hardware=lambda: {'chip': 'Apple M5 Pro'},
            hardware_class=lambda: 'M5 Pro|33-64',
            real_home=mac.home,
            poll_seconds=0.02,
            handoff_poll=0.02,
            **kwargs,
        )
        setup.facts = {
            'arch': 'arm64',
            'memoryBytes': mac.memory_gb * GIB,
            'macOS': mac.macos,
            'freeDiskBytes': None,
        }
        self.addCleanup(setup.close)
        return setup

    def settle(self, setup=None):
        """Let the background readers (codesign, models list, prefetch) finish."""
        setup = setup or self.setup
        for _ in range(200):
            setup.state()
            threads = [setup.refresher, setup.fetcher]
            if all(t is None or not t.is_alive() for t in threads) and setup.installed() != 'checking':
                return setup.state()
            time.sleep(0.01)
        self.fail('the state never settled')

    def finish(self, setup=None, timeout=20):
        setup = setup or self.setup
        deadline = time.monotonic() + timeout
        while setup.busy():
            if time.monotonic() > deadline:
                self.fail('setup did not finish: %s' % json.dumps(setup.state()['steps']))
            time.sleep(0.02)
        return setup.state()

    def agree(self, model=GEMMA, choices=CHOICES, release='current'):
        view = self.setup.consent_view()
        if release == 'current':
            release = (view['release'] or {}).get('bundleHash')
        return self.setup.action(
            {'action': 'agree', 'requestId': rid(), 'model': model, 'release': release, 'choices': dict(choices)}
        )

    def events(self):
        return [what for _, what in self.mac.events]

    def cli(self):
        return [c[1:] for c in self.mac.commands if c[0] == str(self.mac.bin)]


class RuleTests(unittest.TestCase):
    facts = {'arch': 'arm64', 'memoryBytes': 48 * GIB, 'macOS': '27.0', 'freeDiskBytes': 100e9}

    def test_requirements_and_their_order(self):
        self.assertIsNone(ds.requirements(self.facts, 15.6)['blocker'])
        cases = [
            ({'arch': 'x86_64'}, 'intel'),
            ({'memoryBytes': 32 * GIB}, 'memory'),
            ({'macOS': '26.6'}, 'macos'),
            ({'macOS': None}, 'macos'),
            ({'freeDiskBytes': 20e9}, 'disk'),  # 15.6 GB model + 5 GB
        ]
        for change, blocker in cases:
            checks = ds.requirements({**self.facts, **change}, 15.6)
            self.assertEqual(checks['blocker'], blocker, change)
        self.assertEqual(ds.requirements({**self.facts, 'freeDiskBytes': 20.7e9}, 15.6)['blocker'], None)
        self.assertIsNone(ds.requirements({**self.facts, 'freeDiskBytes': 1e9}, None)['blocker'])
        checks = ds.requirements({**self.facts, 'macOS': '26.6'})
        self.assertEqual(checks['macOS']['updateUrl'], ds.SOFTWARE_UPDATE_URL)
        memory = ds.requirements({**self.facts, 'memoryBytes': 32 * GIB})['memory']
        self.assertEqual(
            (memory['ok'], memory['moreUrl'], memory['moreLabel']),
            (False, 'https://console.darkbloom.dev/earn', 'Open the earnings calculator'),
        )

    def test_the_fit_rule(self):
        ids = lambda memory, chip: [r['id'] for r in ds.offer(SETUP_CATALOG, memory, chip)]
        self.assertEqual(sorted(ids(48, 'Apple M4 Max')), sorted(['gpt-oss-20b', GEMMA, QWEN]))
        self.assertIn('EigenLabs/Qwen3.8-27B-4bit-mtp', ids(48, 'Apple M5 Pro'))  # capabilities
        # Beta 52 (model_fit): never a model the Mac never has room to load. QWEN needs 29.9 GB
        # beyond the reserve, more than a 36 GB Mac's 28; GPT-OSS needs 18.0, a 24 GB Mac has 16.
        self.assertEqual(sorted(ids(36, 'Apple M5')), sorted(['gpt-oss-20b', GEMMA, 'EigenLabs/Qwen3.8-27B-4bit-mtp']))
        self.assertEqual(ids(24, 'Apple M4'), [])  # Darkbloom's rule alone offered gpt-oss-20b
        self.assertIn('gemma-4-26b-8bit', ids(64, 'Apple M4 Max'))  # min_ram_gb 64
        self.assertNotIn('old-model', ids(512, 'Apple M4 Ultra'))  # deprecated status
        self.assertNotIn('mimo-v2.6-flash-mopd', ids(128, 'Apple M4 Max'))  # 172.9 > 124

    def test_min_ram_hides_only_models_not_downloaded_yet(self):
        # gemma-4-26b-8bit: 28 GB, min_ram_gb 64. On a 48 GB Mac: hidden unless already on disk.
        ids = lambda downloaded: [r['id'] for r in ds.offer(SETUP_CATALOG, 48, 'Apple M4 Max', downloaded=downloaded)]
        self.assertNotIn('gemma-4-26b-8bit', ids(()))
        self.assertIn('gemma-4-26b-8bit', ids({'gemma-4-26b-8bit'}))
        # Too big for this Mac: never offered, downloaded or not (28 > 24 - 4).
        small = [r['id'] for r in ds.offer(SETUP_CATALOG, 24, 'Apple M4 Max', downloaded={'gemma-4-26b-8bit'})]
        self.assertNotIn('gemma-4-26b-8bit', small)
        # Status and capabilities still apply to a downloaded model.
        self.assertNotIn('old-model', ids({'old-model'}))
        self.assertNotIn('EigenLabs/Qwen3.8-27B-4bit-mtp', ids({'EigenLabs/Qwen3.8-27B-4bit-mtp'}))

    def test_the_pick_rule_lives_in_one_function(self):
        row = lambda id, downloaded=False, size=10, status='active', order=0: {
            'id': id, 'downloaded': downloaded, 'sizeGB': size, 'status': status, 'order': order}
        rows = [row('a', order=0), row('b', downloaded=True, order=1), row(GEMMA, order=2), row('d', order=3)]
        figures = {'a': {'usdPerHour': 0.2, 'days': 5}, 'd': {'usdPerHour': 0.3, 'days': 5}}
        self.assertEqual([r['id'] for r in ds.pick_order(rows, figures)], ['b', 'd', 'a', GEMMA])

    def test_unknown_capabilities_and_bad_rows_are_never_offered(self):
        rows = [
            {'id': 'a', 'size_gb': 1, 'min_ram_gb': 8, 'status': 'active', 'required_provider_capabilities': ['apple_m6']},
            {'id': 'b', 'size_gb': 1, 'min_ram_gb': 8, 'status': 'active', 'required_provider_capabilities': 'apple_m5'},
            {'id': '-rf', 'size_gb': 1, 'min_ram_gb': 8, 'status': 'active'},
            {'id': '../x', 'size_gb': 1, 'min_ram_gb': 8, 'status': 'active'},
            {'id': 'c', 'size_gb': float('nan'), 'min_ram_gb': 8, 'status': 'active'},
            {'id': 'd', 'size_gb': 1, 'min_ram_gb': 8, 'status': 'active', 'active': False},
            {'id': 'ok', 'size_gb': 1, 'min_ram_gb': 8, 'status': 'beta'},
        ]
        self.assertEqual([r['id'] for r in ds.offer(rows, 48, 'Apple M5 Max')], ['ok'])

    # The pick: a typical day, not a burst (fact-check, Sep 30).
    SPIKY = {  # gemma pays steadily; Qwen's curve was built in a burst (Sep 9-10)
        GEMMA: {'level': 0.16691, 'exponent': 0.65},
        QWEN: {'level': 0.21125, 'exponent': 0.5884},
        'gpt-oss-20b': {'level': 0.03263, 'exponent': 0.5214},
    }

    def series(self, days, demand, now):
        """(at, model, active, queued, warm) every 30 s, 10:00-13:00 local on each of the last
        `days` days before today: {model: (load, warm)} per model, the same all along."""
        import datetime

        today = datetime.date.fromtimestamp(now)
        rows = []
        for day in range(1, days + 1):
            date = today - datetime.timedelta(days=day)
            start = datetime.datetime(date.year, date.month, date.day, 10).timestamp()
            for i in range(0, 3 * 3600, 30):
                for model, (load, warm) in demand.items():
                    rows.append((start + i, model, load, 0, warm))
        return rows

    def test_the_typical_day_picks_gemma_over_a_burst_built_curve(self):
        now = time.time()
        # Qwen's demand per warm Mac is tiny on a typical day; gemma's is steady.
        samples = self.series(13, {GEMMA: (60, 120), QWEN: (1, 60), 'gpt-oss-20b': (5, 50)}, now)
        figures = ds.typical_days(samples, self.SPIKY, now)
        self.assertEqual(figures[GEMMA]['days'], 13)
        self.assertGreater(figures[GEMMA]['usdPerHour'], figures[QWEN]['usdPerHour'])
        rows = ds.offer(SETUP_CATALOG, 48, 'Apple M5 Pro', figures)
        self.assertEqual(rows[0]['id'], GEMMA)
        self.assertEqual(sum(r['recommended'] for r in rows), 1)
        self.assertEqual(rows[0]['evidenceDays'], 13)
        # Read at one shared pressure (the old rule), the burst-built curve looked best.
        self.assertGreater(ds.estimate(self.SPIKY[QWEN], 0.5), ds.estimate(self.SPIKY[GEMMA], 0.5))

    def test_a_challenger_needs_three_days_to_beat_the_leader(self):
        now = time.time()
        busy = {GEMMA: (5, 120), QWEN: (200, 60)}  # Qwen really pays more here
        for days, expected in ((2, GEMMA), (3, QWEN)):
            with self.subTest(days=days):
                samples = self.series(13, {GEMMA: busy[GEMMA]}, now) + self.series(days, {QWEN: busy[QWEN]}, now)
                figures = ds.typical_days(samples, self.SPIKY, now)
                self.assertEqual(figures[QWEN]['days'], days)
                self.assertEqual(ds.offer(SETUP_CATALOG, 48, 'Apple M4 Max', figures)[0]['id'], expected)

    def test_a_day_needs_an_hour_and_only_the_last_14_days_count(self):
        now = time.time()
        short = [(now - 86400 + i * 60, GEMMA, 10, 0, 10) for i in range(59)]  # 59 minutes
        old = [(now - 20 * 86400 + i * 60, GEMMA, 10, 0, 10) for i in range(120)]
        self.assertEqual(ds.typical_days(short + old, self.SPIKY, now), {})

    def test_the_pick_ranks_only_by_this_class_curves_that_pay(self):
        # Strategy Lab, Oct 3: an all-hardware curve would overstate a smaller Mac's pay several
        # times, and a curve whose hours mostly earned $0 must never lead.
        curve = {'level': 0.1, 'exponent': 0.5, 'range': None}
        curves = {
            'own': {**curve, 'sameHardware': True},
            'other': {**curve, 'sameHardware': False},
            'rare': {**curve, 'sameHardware': True, 'paysRarely': True},
            'unsure': {**curve},
        }
        self.assertEqual(set(ds.ranking_curves(curves)), {'own'})
        self.assertEqual(ds.ranking_curves(None), {})

        seen = []
        setup = object.__new__(ds.DarkbloomSetup)
        setup.clock, setup.h, setup.network_evidence = (lambda: 1e9), None, None
        asked = []

        def class_curves(hardware):
            asked.append(hardware)
            return {m: c for m, c in curves.items() if c.get('sameHardware')} if hardware else {}

        with mock.patch.object(ds.shared_priors, 'class_curves', class_curves), \
                mock.patch.object(ds, 'typical_days', lambda s, c, now: seen.append(c) or {}):
            setup.hardware_class = lambda: 'M4|17-32'
            setup.evidence([])
            # An unknown class ranks by no curve at all.
            setup.hardware_class = lambda: None
            setup.evidence([])
        self.assertEqual([set(c) for c in seen], [{'own'}, set()])
        self.assertEqual(asked, ['M4|17-32', None])

    def test_with_no_evidence_gemma_else_the_smallest_active_model(self):
        rows = ds.offer(SETUP_CATALOG, 48, 'Apple M4 Max')
        self.assertEqual(rows[0]['id'], GEMMA)
        self.assertIsNone(rows[0]['usdPerHour'])
        without = [r for r in SETUP_CATALOG if r['id'] != GEMMA]
        self.assertEqual(ds.offer(without, 48, 'Apple M4 Max')[0]['id'], 'gpt-oss-20b')  # 12.1 GB
        # On a 32 GB Mac gemma doesn't fit: the smallest fitting active model.
        self.assertEqual(ds.offer(SETUP_CATALOG, 32, 'Apple M4')[0]['id'], 'gpt-oss-20b')
        # On 24 GB nothing here ever loads (model_fit, beta 52): nothing offered, no default.
        self.assertEqual(ds.offer(SETUP_CATALOG, 24, 'Apple M4'), [])

    def test_a_downloaded_model_still_wins(self):
        rows = ds.offer(SETUP_CATALOG, 48, 'Apple M4 Max', {QWEN: {'usdPerHour': 1.0, 'days': 9}}, downloaded={'gpt-oss-20b'})
        self.assertEqual(rows[0]['id'], 'gpt-oss-20b')

    def test_macs_like_this_one_are_preferred_when_fresh(self):
        now = time.time()
        estimate = lambda low, **kw: {
            'low': low, 'usd_per_h': low * 2, 'source': 'cell', 'dedicated_only': True,
            'providers': 6, 'windows': 30, 'hours_seen': 22, **kw}
        table = {'cell': 'M5 Pro|48', 'updatedAt': now - 60, 'models': {GEMMA: estimate(0.02), 'gpt-oss-20b': estimate(0.03)}, 'neighbours': {}}
        allowed = {GEMMA, 'gpt-oss-20b', QWEN}
        self.assertEqual(ds.cell_pick(table, allowed, now), 'gpt-oss-20b')
        rows = ds.offer(SETUP_CATALOG, 48, 'Apple M4 Max', cell='gpt-oss-20b')
        self.assertEqual(rows[0]['id'], 'gpt-oss-20b')
        for change in (
            {'updatedAt': now - 7200},  # stale
            {'models': {'gpt-oss-20b': estimate(0.03, providers=4)}},  # too few Macs
            {'models': {'gpt-oss-20b': estimate(0.03, hours_seen=10)}},  # under a day
            {'models': {'gpt-oss-20b': estimate(0.03, dedicated_only=False)}},  # mixed boxes
            {'neighbours': {QWEN: estimate(0.05, source='neighbour')}},  # a better neighbour
        ):
            with self.subTest(change=change):
                self.assertIsNone(ds.cell_pick({**table, **change}, allowed, now))

    @staticmethod
    def login_block(code, dots=3, url='https://console.darkbloom.dev/link'):
        """LoginCommand.swift's stdout, verbatim: each line followed by a blank line, 2- and
        4-space indents, a "." per poll with no newline."""
        return (
            '  To link this machine, open this URL in your browser:\n\n'
            '    %s\n\n'
            '  Then enter this code:\n\n'
            '    %s\n\n'
            '  Waiting for approval (expires in 15 minutes)...%s' % (url, code, '.' * dots)
        )

    def test_login_output_parser_on_darkbloom_s_words(self):
        """The code is the line after "Then enter this code:", whatever its shape."""
        for code in ('WDJB-MJHT', 'WDJBMJHT', '483920', 'abcd-1234'):
            with self.subTest(code=code):
                parsed = ds.parse_login(self.login_block(code))
                self.assertEqual(
                    (parsed['status'], parsed['url'], parsed['code'], parsed['expiresMinutes']),
                    ('waiting', 'https://console.darkbloom.dev/link', code, 15),
                )
        waiting = self.login_block('WDJBMJHT')
        linked = waiting + (
            '.\n\n  Account linked successfully!\n\n'
            '  Your provider will now be connected to your account.\n\n'
            '  Earnings will be credited to your account wallet.\n\n'
            '  Start serving with: darkbloom start\n\n'
        )
        parsed = ds.parse_login(linked, 0)
        self.assertEqual((parsed['status'], parsed['code']), ('linked', 'WDJBMJHT'))
        already = "Already logged in (token: eigeninference-pt-0a1b2c...). Run 'darkbloom logout' first to unlink.\n"
        parsed = ds.parse_login(already, 1)
        self.assertEqual(parsed['status'], 'linked')
        self.assertNotIn('eigeninference', json.dumps(parsed))
        self.assertEqual(ds.scrub(already).count('token hidden'), 1)
        cases = [
            ("Device code expired. Run 'darkbloom login' again.\n", 'expired'),
            ('Authorization failed: access_denied\n', 'denied'),
            ('Failed to reach coordinator: The Internet connection appears to be offline.\n', 'unreachable'),
            ('Error: something new\n', 'failed'),
        ]
        for tail, status in cases:
            for joined in (waiting + '\n' + tail, waiting + tail):  # stderr after the polls
                parsed = ds.parse_login(joined, 1)
                self.assertEqual(parsed['status'], status, tail)
                self.assertEqual(parsed['code'], 'WDJBMJHT')
                if status != 'failed':
                    self.assertEqual(parsed['error'], tail.strip())
            self.assertEqual(ds.parse_login(waiting + '\n' + tail, 1)['error'], tail.strip())
        self.assertEqual(ds.parse_login('', None)['status'], 'waiting')
        # Before the first poll flushes stdout there is nothing yet: still waiting, no code.
        self.assertEqual(ds.parse_login('', None)['code'], None)

    def test_a_bad_code_line_falls_back_to_the_patterns(self):
        block = self.login_block('not a code!!')
        self.assertIsNone(ds.parse_login(block)['code'])
        self.assertEqual(ds.parse_login(block + '\n  code: WDJB-MJHT\n')['code'], 'WDJB-MJHT')

    def test_only_darkbloom_addresses_are_offered_to_open_again(self):
        parsed = ds.parse_login('visit https://evil.example/link?code=ABCD-EFGH\ncode ABCD-EFGH\n')
        self.assertIsNone(parsed['url'])
        self.assertEqual(parsed['code'], 'ABCD-EFGH')
        for url in ('https://darkbloom.dev/link.', 'https://console.darkbloom.dev/link?code=X)'):
            self.assertTrue(ds.darkbloom_url(url).startswith('https://'))
        for url in ('http://darkbloom.dev/link', 'https://darkbloom.dev.evil.com/x', 'https://x@darkbloom.dev/'):
            self.assertIsNone(ds.darkbloom_url(url), url)

    def test_download_line_progress(self):
        self.assertEqual(ds.shard_fraction('Downloading gemma: shard 3/4'), 0.75)
        self.assertEqual(ds.shard_fraction('file 2 of 8'), 0.25)
        self.assertEqual(ds.shard_fraction('42.5%'), 0.425)
        self.assertIsNone(ds.shard_fraction('Resolving model'))
        self.assertIsNone(ds.shard_fraction('5/0'))


class StateTests(Harness):
    """§1 state derivation and §10 modes against fake homes (§12's states)."""

    def test_each_state(self):
        expected = {
            'not-installed': ('full', 'consent', {'install': True, 'signin': True, 'download': True, 'start': True}),
            'installed-no-token': ('start-only', 'consent', {'install': False, 'signin': True, 'download': True, 'start': True}),
            'no-model': ('start-only', 'consent', {'install': False, 'signin': False, 'download': True, 'start': True}),
            'no-plist': ('start-only', 'consent', {'install': False, 'signin': False, 'download': False, 'start': True}),
            'running': ('keep-earning', 'consent', {'install': False, 'signin': False, 'download': False, 'start': False}),
        }
        for state, (mode, phase, needs) in expected.items():
            with self.subTest(state=state):
                self.make(state)
                view = self.settle()
                self.assertEqual((view['mode'], view['phase']), (mode, phase))
                self.assertEqual(view['needs'], needs)
                self.assertIsNone(view['requirements']['blocker'])
                self.assertEqual(self.mac.spawned, [])

    def test_a_dev_build_is_left_alone_but_not_a_dead_end(self):
        self.make('dev-build')
        (self.mac.dark / 'daemon-state.json').unlink()  # installed, not running
        before = self.mac.tree()
        view = self.settle()
        self.assertEqual((view['mode'], view['phase']), ('leave-alone', 'leave-alone'))
        self.assertIn('leaves it alone', view['leaveAlone'])
        # Plain words, never a Terminal command (Andrew, Oct 1): Darkbloom's own site.
        self.assertIn(di.INSTALL_ELSEWHERE, view['leaveAlone'])
        self.assertNotRegex(view['leaveAlone'], r'Terminal|darkbloom |commands')
        self.assertEqual(view['darkbloom']['installed'], 'unverified')
        self.assertIsNone(view['darkbloom']['models'])  # never ran it
        self.assertEqual(
            view['checklist'],
            [
                {'id': 'install', 'done': True},
                {'id': 'signin', 'done': True},
                {'id': 'start', 'done': False},
                {'id': 'approval', 'done': False},
            ],
        )
        self.assertTrue(view['can']['agree'])  # the keep-earning settings still apply
        consent = self.setup.consent_view()
        self.assertEqual((consent['mode'], consent['release'], consent['models']), ('leave-alone', None, []))
        with self.assertRaises(ValueError):
            self.agree(model=GEMMA, release=None)  # no model: nothing is set up through it
        self.agree(model=None, release=None, choices={**CHOICES, 'manager': False})
        view = self.finish()
        self.assertEqual(view['phase'], 'leave-alone')
        self.assertEqual(len(self.opt.keep_loaded.actions), 1)  # the setting, through Guardian
        self.assertEqual(self.opt.keep_loaded.first_starts, 0)
        self.assertFalse([c for c in self.cli() if c[:1] in (['start'], ['login'], ['stop'], ['logout'])])
        self.assertEqual(self.mac.spawned, [])
        self.assertEqual(self.mac.tree(), before)

    def test_a_dev_build_that_runs_and_is_linked_keeps_earning(self):
        self.make('dev-build')
        self.assertEqual(self.settle()['mode'], 'keep-earning')

    def test_macos_below_27_is_sent_to_update_first(self):
        self.make('not-installed', macos='26.6')
        view = self.settle()
        self.assertEqual((view['phase'], view['requirements']['blocker']), ('blocked', 'macos'))
        with self.assertRaises(ValueError) as caught:
            self.agree()
        self.assertIn('macOS', str(caught.exception))

    def test_a_running_mac_on_macos_26_is_already_set_up(self):
        self.make('running', macos='26.6', memory_gb=32)
        view = self.settle()
        self.assertEqual((view['mode'], view['phase'], view['requirements']['blocker']), ('keep-earning', 'consent', None))

    def test_memory_and_disk(self):
        self.make('not-installed', memory_gb=32)
        self.assertEqual(self.settle()['requirements']['blocker'], 'memory')
        self.make('not-installed')
        with mock.patch.object(ds.shutil, 'disk_usage', return_value=mock.Mock(free=10e9)):
            view = self.settle()
        self.assertEqual((view['phase'], view['requirements']['blocker']), ('blocked', 'disk'))
        self.assertGreater(view['requirements']['disk']['needGB'], 20)

    def test_the_consent_has_everything_the_screen_shows(self):
        self.make('not-installed')
        view = self.setup.consent_view()
        self.assertEqual(view['release']['version'], '0.9.12')
        self.assertEqual(view['release']['bundleHash'], self.release['bundle_hash'])
        self.assertEqual(view['release']['team'], 'SLDQ2GJ6TL')
        self.assertTrue(view['release']['url'].startswith('https://'))
        self.assertEqual(view['termsUrl'], 'https://darkbloom.dev/terms.html')
        self.assertIn(view['model'], [m['id'] for m in view['models']])
        # Everything pre-ticked, the Manager too (Andrew, Sep 30): no decision is left.
        self.assertEqual(view['choices'], CHOICES)
        self.assertTrue(view['available']['manager'])
        self.assertFalse(view['adminPassword'])
        self.assertNotIn('fallbackCommand', view)  # no command to paste, ever
        est = view['estimates']
        self.assertEqual(est['totalSeconds'], est['install'] + max(est['signin'], est['download']) + est['start'] + est['approval'])
        self.assertGreater(est['download'], 0)

    def test_no_model_to_offer_says_whether_the_list_was_read(self):
        # Read, but nothing in it fits this Mac (8 GB): not a connection problem.
        self.make('not-installed', memory_gb=8)
        view = self.setup.consent_view()
        self.assertEqual((view['models'], view['model']), ([], None))
        self.assertEqual(view['catalogError'], 'No model in Darkbloom’s list fits this Mac.')
        # Never read: the connection.
        self.make('not-installed')
        self.setup.fetch_catalog = mock.Mock(side_effect=OSError('offline'))
        view = self.setup.consent_view()
        self.assertEqual(view['models'], [])
        self.assertEqual(
            view['catalogError'],
            'Darkbloom’s model list could not be read. Check the internet connection.',
        )
        self.assertIsNone(ds.catalog_error([{'id': GEMMA}], None))
        self.assertIsNone(self.make('running').consent_view()['catalogError'])  # nothing to pick

    def test_the_consent_is_prefetched_while_the_screen_shows(self):
        self.make('not-installed')
        self.settle()
        self.assertIn(di.RELEASE_URL, self.opener.calls)  # fetched by the state poll...
        calls = len(self.opener.calls)
        self.setup.consent_view()
        self.assertEqual(len(self.opener.calls), calls)  # ...so the consent loads nothing
        self.make('running')
        self.settle()
        self.assertEqual(self.opener.calls, [])  # an earning Mac never fetches a release


class NothingWithoutConsentTests(Harness):
    def test_reading_never_changes_anything(self):
        for state in ('not-installed', 'installed-no-token', 'no-model', 'no-plist', 'running'):
            with self.subTest(state=state):
                self.make(state)
                before = self.mac.tree()
                for _ in range(3):
                    self.settle()
                    self.setup.consent_view()
                    self.setup.removal_view()
                self.setup.start()  # a launch without a consent
                time.sleep(0.05)
                self.assertFalse(self.setup.busy())
                self.assertEqual(self.mac.spawned, [])
                self.assertEqual(self.mac.tree(), before)
                for argv in self.mac.commands:
                    ok = any(argv[: len(p)] == p for p in READ_ONLY[:2]) or (
                        argv[0] == str(self.mac.bin) and argv[1:4] == ['models', 'list', '--json']
                    )
                    self.assertTrue(ok, argv)
                for url in self.opener.calls:
                    self.assertIn(url, (di.RELEASE_URL, 'https://api.darkbloom.dev/v1/models/catalog'))

    def test_a_refused_consent_runs_nothing(self):
        self.make('not-installed')
        self.settle()
        bad = [
            {'action': 'agree', 'requestId': rid(), 'model': GEMMA, 'release': '0' * 64, 'choices': CHOICES},
            {'action': 'agree', 'requestId': rid(), 'model': 'mimo-v2.6-flash-mopd', 'release': self.release['bundle_hash'], 'choices': CHOICES},
            {'action': 'agree', 'requestId': rid(), 'model': GEMMA, 'release': self.release['bundle_hash'], 'choices': {'openAtLogin': True}},
            {'action': 'agree', 'requestId': 'nope', 'model': GEMMA, 'release': self.release['bundle_hash'], 'choices': CHOICES},
            {'action': 'agree', 'requestId': rid(), 'model': GEMMA, 'release': self.release['bundle_hash'], 'choices': CHOICES, 'skipChecks': True},
            {'action': 'retry', 'requestId': rid()},
            {'action': 'install', 'requestId': rid()},
        ]
        for data in bad:
            with self.assertRaises(ValueError, msg=data):
                self.setup.action(data)
        self.assertFalse(self.setup.busy())
        self.assertEqual(self.mac.spawned, [])
        self.assertFalse((self.mac.home / '.darkbloom').exists())


class FlowTests(Harness):
    def test_a_new_mac_end_to_end(self):
        self.make('not-installed')
        self.mac.approve.clear()  # the user hasn't approved in the browser yet
        self.settle()
        self.agree(model=GEMMA)
        # While the user signs in, the model downloads (Andrew, Sep 30).
        deadline = time.monotonic() + 10
        while True:
            steps = {s['id']: s for s in self.setup.state()['steps']}
            if steps['signin'].get('code') and 'download end' in self.events():
                break
            self.assertLess(time.monotonic(), deadline, steps)
            time.sleep(0.02)
        self.assertEqual((steps['signin']['code'], steps['signin']['url']), (LOGIN_CODE, LOGIN_URL))
        self.assertEqual(steps['signin']['status'], 'active')
        self.assertEqual(self.setup.state()['phase'], 'working')
        self.mac.approve.set()  # approved in the browser; nothing else to press
        view = self.finish()
        self.assertEqual(view['phase'], 'done')
        statuses = {s['id']: s['status'] for s in view['steps']}
        self.assertEqual(statuses, dict.fromkeys(ds.STEP_IDS, 'done'))
        order = self.events()
        self.assertLess(order.index('enclave'), order.index('login start'))
        self.assertLess(order.index('enclave'), order.index('download start'))
        self.assertLess(order.index('download end'), order.index('login end'))  # in parallel
        self.assertLess(order.index('darkbloom idle keep-loaded'), order.index('darkbloom start --model ' + GEMMA))
        self.assertLess(order.index('keep-loaded first start'), order.index('darkbloom start --model ' + GEMMA))
        self.assertLess(order.index('darkbloom start --model ' + GEMMA), order.index('manager on'))
        self.assertIn(['start', '--model', GEMMA], self.cli())
        self.assertEqual(self.mac.unexpected, [])
        self.assertIn(('command', 'start', GEMMA), self.opt.notes)
        # The Manager's normal allowed set, as the Optimizer screen's own "Manager on" builds it:
        # never only the setup's model, so it can move later.
        request = self.opt.automatic_control.actions[0][0]
        self.assertEqual(request['models'], [GEMMA, 'gpt-oss-20b', QWEN])
        self.assertEqual((request['expectedProvider'], request['demandPolicy']), ('p1', {'managerStrategy': 1}))
        self.assertEqual(len(self.opt.keep_loaded.actions), 1)
        self.assertFalse([p for p in (self.mac.home / '.darkbloom').iterdir() if p.name.startswith('.bloomgauge')])
        self.assertIsNone(view['failure'])

    def test_a_failed_check_stops_with_the_official_command(self):
        self.make('not-installed', bundle={'team': 'ABCDE12345'})
        self.settle()
        self.agree()
        view = self.finish()
        self.assertEqual(view['phase'], 'failed')
        failure = view['failure']
        self.assertEqual((failure['step'], failure['code'], failure['fallback']), ('install', 'signature', True))
        self.assertNotIn('fallbackCommand', failure)
        self.assertEqual(failure['fallbackText'], di.FALLBACK)
        # Try again or report it: never Terminal, and not darkbloom.dev (a Terminal installer).
        self.assertIn('Press Try again. If it keeps failing, press Send report.', di.FALLBACK)
        self.assertNotRegex(di.FALLBACK, r'Terminal|curl|installer|darkbloom\.dev')
        # The page's own copy (lib/getting-ready.ts INSTALL_FAILED) says the same.
        page = pathlib.Path(__file__).resolve().parent.parent / 'lib/getting-ready.ts'
        self.assertIn("'%s'" % di.FALLBACK, page.read_text())
        self.assertEqual(failure['report'], {'category': 'setup', 'context': 'setup'})
        self.assertEqual(self.mac.spawned, [])  # no login, no download
        self.assertFalse(os.path.lexists(self.mac.home / '.darkbloom/Darkbloom.app'))

    def test_the_code_expired_then_a_new_code(self):
        self.make('not-installed', login='expire')
        self.settle()
        self.agree()
        view = self.finish()
        self.assertEqual((view['phase'], view['failure']['code']), ('failed', 'expired'))
        self.assertIn('expired', view['failure']['detail'])
        self.assertIn(GEMMA, view['darkbloom']['models'])  # the download went on meanwhile
        self.mac.login = 'approve'
        self.setup.action({'action': 'new-code', 'requestId': rid()})
        view = self.finish()
        self.assertEqual(view['phase'], 'done')
        downloads = [a for a in self.mac.spawned if a[1:3] == ['models', 'download']]
        self.assertEqual(len(downloads), 1)  # not downloaded again
        self.assertEqual(self.opener.calls.count(self.release['url']), 1)  # nor installed again

    def test_an_expired_code_shows_at_once_and_a_new_code_keeps_the_download_going(self):
        self.make('not-installed', login='expire')
        self.mac.download_hold.clear()  # a long download
        self.settle()
        self.agree()
        deadline = time.monotonic() + 10
        while not self.setup.state()['can']['newCode']:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        view = self.setup.state()
        signin = next(s for s in view['steps'] if s['id'] == 'signin')
        self.assertEqual((view['phase'], signin['status'], signin['error']), ('working', 'failed', 'expired'))
        self.assertEqual(next(s for s in view['steps'] if s['id'] == 'download')['status'], 'active')
        self.mac.login = 'approve'
        self.setup.action({'action': 'new-code', 'requestId': rid()})
        deadline = time.monotonic() + 10
        while 'login end' not in self.events()[self.events().index('login end') + 1:]:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        self.assertNotIn('download end', self.events())  # the download never stopped
        self.mac.download_hold.set()
        self.assertEqual(self.finish()['phase'], 'done')
        self.assertEqual(len([a for a in self.mac.spawned if a[1:3] == ['models', 'download']]), 1)
        self.assertEqual(len([a for a in self.mac.spawned if a[1:] == ['login']]), 2)

    def test_already_logged_in_counts_as_signed_in_and_its_token_is_never_kept(self):
        self.make('not-installed', login='already')
        self.settle()
        self.agree()
        view = self.finish()
        self.assertEqual(view['phase'], 'done')
        kept = json.dumps(view) + json.dumps(self.history.cache(ds.CACHE_KEY))
        self.assertNotIn('eigeninference-pt', kept)
        self.assertNotIn('0a1b2c3d', kept)

    def test_codes_of_any_shape_reach_the_screen(self):
        for code in ('WDJBMJHT', '483920'):
            with self.subTest(code=code):
                self.make('not-installed')
                self.mac.login_code = code
                self.mac.approve.clear()
                self.settle()
                self.agree()
                deadline = time.monotonic() + 10
                while True:
                    signin = next(s for s in self.setup.state()['steps'] if s['id'] == 'signin')
                    if signin.get('code'):
                        break
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.02)
                self.assertEqual((signin['code'], signin['url']), (code, LOGIN_URL))
                self.assertGreater(signin['expiresAt'], time.time() + 14 * 60)
                self.mac.approve.set()
                self.assertEqual(self.finish()['phase'], 'done')

    def test_a_denied_or_unreachable_sign_in_says_why(self):
        for mode, code in (('deny', 'denied'), ('unreachable', 'unreachable')):
            with self.subTest(mode=mode):
                self.make('no-model', login=mode)
                (self.mac.dark / 'auth_token').unlink()
                self.settle()
                self.agree(release=None)
                view = self.finish()
                self.assertEqual((view['failure']['step'], view['failure']['code']), ('signin', code))
                self.assertTrue(view['can']['newCode'])

    def test_a_failed_start_shows_darkbloom_s_error(self):
        self.make('no-plist')
        self.mac.start_fail = 'Error: App Attest is unavailable for token eigeninference-pt-' + 'b' * 64 + '\n'
        self.settle()
        self.agree(release=None)
        view = self.finish()
        self.assertEqual((view['failure']['step'], view['failure']['code']), ('start', 'failed'))
        self.assertIn('App Attest is unavailable', view['failure']['detail'])
        self.assertNotIn('eigeninference-pt-', view['failure']['detail'])
        self.assertFalse(view['failure']['fallback'])
        self.mac.start_fail = None
        self.setup.action({'action': 'retry', 'requestId': rid()})
        self.assertEqual(self.finish()['phase'], 'done')

    def test_a_download_failure_can_be_retried(self):
        self.make('no-model')
        self.mac.download_fail = True
        self.settle()
        self.agree(release=None)
        view = self.finish()
        self.assertEqual((view['failure']['step'], view['failure']['code']), ('download', 'failed'))
        self.assertIn('network connection was lost', view['failure']['detail'])
        self.mac.download_fail = False
        self.setup.action({'action': 'retry', 'requestId': rid()})
        self.assertEqual(self.finish()['phase'], 'done')

    def test_step_1_says_who_installed_darkbloom_even_after_a_retry(self):
        """BK Onboarding (Sep 30): "already installed" only for a Darkbloom that was there."""
        self.make('not-installed')
        self.mac.download_fail = True
        self.settle()
        self.agree()
        view = self.finish()
        install = next(s for s in view['steps'] if s['id'] == 'install')
        wanted = 'Installed and verified: Darkbloom 0.9.12, signed by Eigen Labs.'
        self.assertEqual((install['status'], install['detail']), ('done', wanted))
        self.mac.download_fail = False
        self.setup.action({'action': 'retry', 'requestId': rid()})
        view = self.finish()
        self.assertEqual(view['phase'], 'done')
        install = next(s for s in view['steps'] if s['id'] == 'install')
        self.assertEqual((install['status'], install['detail']), ('done', wanted))
        # And after a restart (the saved state).
        again = self.build(self.mac, self.history, self.opt, self.opener)
        self.assertEqual(again.memory['installedVersion'], '0.9.12')
        # A Darkbloom that was already there says so.
        self.make('no-plist')
        self.settle()
        self.agree(release=None)
        install = next(s for s in self.finish()['steps'] if s['id'] == 'install')
        self.assertEqual((install['status'], install['detail']), ('skipped', 'Darkbloom is already installed.'))
        self.assertEqual(ds.installed_detail('not a version'), 'Installed and verified: Darkbloom, signed by Eigen Labs.')

    def test_installed_but_never_started_only_starts(self):
        self.make('no-plist')
        self.settle()
        view = self.setup.consent_view()
        self.assertEqual((view['mode'], view['release'], view['model']), ('start-only', None, GEMMA))
        self.assertTrue(next(m for m in view['models'] if m['id'] == GEMMA)['downloaded'])
        self.agree(model=GEMMA, release=None)
        self.assertEqual(self.finish()['phase'], 'done')
        self.assertEqual(self.mac.spawned, [])  # no login, no download
        self.assertNotIn(di.RELEASE_URL, self.opener.calls[1:])
        self.assertIn(['start', '--model', GEMMA], self.cli())

    def test_a_mac_that_already_earns_is_left_as_it_is(self):
        """§10: never reinstall, update, log out, sign in again or restart a running provider."""
        self.make('running')
        before = self.mac.tree()
        self.settle()
        self.agree(model=None, release=None)
        view = self.finish()
        self.assertEqual(view['phase'], 'done')
        cli = self.cli()
        for forbidden in (['start'], ['stop'], ['logout'], ['login'], ['models', 'download']):
            self.assertFalse([c for c in cli if c[: len(forbidden)] == forbidden], forbidden)
        self.assertEqual(self.mac.spawned, [])
        self.assertEqual(self.opener.calls, [])  # no release fetched, nothing downloaded
        self.assertEqual(self.mac.tree(), before)
        self.assertEqual(len(self.opt.keep_loaded.actions), 1)  # the ticked settings only
        self.assertEqual(self.opt.keep_loaded.first_starts, 0)  # no start here: its own rules
        self.assertEqual(len(self.opt.automatic_control.actions), 1)

    def test_the_pre_ticked_manager_goes_on_after_approval_and_unticked_stays_off(self):
        self.make('no-plist')
        self.settle()
        view = self.setup.consent_view()
        self.assertTrue(view['choices']['manager'])
        self.agree(release=None, choices=view['choices'])  # the screen's defaults
        done = self.finish()
        self.assertEqual(done['phase'], 'done')
        self.assertEqual(len(self.opt.automatic_control.actions), 1)
        self.assertEqual(next(s for s in done['steps'] if s['id'] == 'manager')['status'], 'done')
        self.make('no-plist')
        self.settle()
        self.agree(release=None, choices={**self.setup.consent_view()['choices'], 'manager': False})
        done = self.finish()
        self.assertEqual(self.opt.automatic_control.actions, [])
        self.assertEqual(next(s for s in done['steps'] if s['id'] == 'manager')['status'], 'skipped')

    def test_the_manager_waits_until_darkbloom_serves(self):
        self.make('no-plist')
        self.settle()
        run = self.mac.run

        def approved_but_idle(argv, **kwargs):
            result = run(argv, **kwargs)
            if argv[1:2] == ['start']:  # approved, but serving nothing yet
                state = json.loads((self.mac.dark / 'daemon-state.json').read_text())
                state['advertised_models'] = []
                (self.mac.dark / 'daemon-state.json').write_text(json.dumps(state))
            return result

        self.opt.runner = self.setup.runner = approved_but_idle
        self.agree(release=None)
        deadline = time.monotonic() + 10
        while self.setup.state()['phase'] != 'done':
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        time.sleep(0.1)
        self.assertEqual(self.opt.automatic_control.actions, [])  # not before it serves
        self.mac.write_state(GEMMA, approved=True)
        self.finish()
        self.assertEqual(len(self.opt.automatic_control.actions), 1)

    def test_unticked_choices_are_left_off(self):
        self.make('no-plist')
        self.settle()
        self.agree(release=None, choices={'openAtLogin': False, 'manager': False, 'keepLoaded': False, 'notifications': False})
        view = self.finish()
        self.assertEqual(self.opt.keep_loaded.actions, [])
        self.assertEqual(self.opt.automatic_control.actions, [])
        statuses = {s['id']: s['status'] for s in view['steps']}
        self.assertEqual((statuses['keepLoaded'], statuses['manager']), ('skipped', 'skipped'))

    def test_on_by_default_for_a_new_install_it_is_written_before_the_first_start(self):
        self.make('no-plist', default=True)
        self.settle()
        self.agree(release=None)
        self.assertEqual(self.finish()['phase'], 'done')
        self.assertEqual(self.opt.keep_loaded.actions, [])  # already on: nothing to send
        self.assertEqual(self.opt.keep_loaded.first_starts, 1)
        order = self.events()
        self.assertLess(order.index('darkbloom idle keep-loaded'), order.index('darkbloom start --model ' + GEMMA))

    def test_unticked_it_is_turned_off_before_the_start(self):
        self.make('no-plist', default=True)
        self.settle()
        self.agree(release=None, choices={**CHOICES, 'keepLoaded': False})
        view = self.finish()
        self.assertEqual(view['phase'], 'done')
        self.assertEqual([a[0]['enabled'] for a in self.opt.keep_loaded.actions], [False])
        self.assertEqual(self.opt.keep_loaded.first_starts, 0)
        self.assertNotIn('darkbloom idle keep-loaded', self.events())
        self.assertEqual(next(s for s in view['steps'] if s['id'] == 'keepLoaded')['status'], 'skipped')

    def test_without_guardian_keep_loaded_is_not_offered(self):
        self.make('no-plist', keep_loaded=False)
        view = self.setup.consent_view()
        self.assertFalse(view['choices']['keepLoaded'])
        self.agree(release=None)
        self.assertEqual(self.finish()['phase'], 'done')

    def test_waiting_for_approval(self):
        self.make('no-plist')
        self.mac.approve_on_start = False
        self.settle()
        self.agree(release=None)
        deadline = time.monotonic() + 10
        while self.setup.state()['phase'] != 'waiting-approval':
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        steps = {s['id']: s for s in self.setup.state()['steps']}
        self.assertEqual((steps['approval']['status'], steps['manager']['status']), ('waiting', 'waiting'))
        self.assertEqual(self.opt.automatic_control.actions, [])  # not before approval
        self.mac.write_state(GEMMA, approved=True)
        self.assertEqual(self.finish()['phase'], 'done')
        self.assertEqual(len(self.opt.automatic_control.actions), 1)

    def test_a_newer_release_needs_a_new_agreement(self):
        self.make('not-installed')
        self.settle()
        view = self.setup.consent_view()
        data, release = make_bundle(self.mac.home.parent / 'src2', version='0.9.13')
        self.opener.routes[di.RELEASE_URL] = json.dumps(release).encode()
        self.setup.action(
            {'action': 'agree', 'requestId': rid(), 'model': GEMMA, 'release': view['release']['bundleHash'], 'choices': CHOICES}
        )
        view = self.finish()
        self.assertEqual(view['phase'], 'consent')
        self.assertEqual(view['failure']['code'], 'new-release')
        self.assertIsNone(view['consent'])
        self.assertEqual(self.mac.spawned, [])

    def test_cancel_stops_the_login_and_the_download(self):
        self.make('not-installed')
        self.mac.approve.clear()
        self.mac.download_hold.clear()
        self.settle()
        self.agree()
        deadline = time.monotonic() + 10
        while len(self.mac.spawned) < 2:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        self.setup.action({'action': 'cancel', 'requestId': rid()})
        view = self.finish()
        self.assertEqual(self.history.cache(ds.CACHE_KEY)['job']['status'], 'stopped')
        self.assertEqual(view['phase'], 'paused')
        self.assertNotIn('login end', self.events())
        self.assertNotIn('download end', self.events())
        # Try again continues where it left off.
        self.mac.approve.set()
        self.mac.download_hold.set()
        self.setup.action({'action': 'retry', 'requestId': rid()})
        self.assertEqual(self.finish()['phase'], 'done')

    def test_a_finished_setup_is_not_paused_when_darkbloom_is_stopped_later(self):
        self.make('no-plist')
        self.settle()
        self.agree(release=None)
        self.assertEqual(self.finish()['phase'], 'done')
        (self.mac.dark / 'daemon-state.json').unlink()  # the user stopped Darkbloom
        view = self.setup.state()
        self.assertEqual((view['phase'], view['mode']), ('consent', 'continue'))
        self.assertFalse(self.setup.busy())

    def test_a_request_id_answers_once(self):
        self.make('no-plist')
        self.settle()
        data = {'action': 'agree', 'requestId': rid(), 'model': GEMMA, 'release': None, 'choices': CHOICES}
        self.setup.action(data)
        self.finish()
        starts = len([c for c in self.cli() if c[:1] == ['start']])
        self.setup.action(dict(data))  # a lost response, sent again
        self.assertFalse(self.setup.busy())
        self.assertEqual(len([c for c in self.cli() if c[:1] == ['start']]), starts)
        with self.assertRaises(ValueError):
            self.setup.action({**data, 'model': QWEN})


class ManagerOwnerTests(Harness):
    """In the app, setup's "Manager on" line has one owner, setup_manager.SetupManager: the
    consent's tick is the choice, and the owner turns the Manager on at the first serve."""

    def owned(self, state='no-plist'):
        from setup_manager import SetupManager

        self.make(state)
        owner = SetupManager(self.history, self.opt.automatic_control)
        self.setup.manager_owner = owner
        stop = threading.Event()

        def collector_loop():  # the collector's setup_manager_loop, fast
            while not stop.is_set():
                seen = self.setup.observe(wait=False)
                serving = bool(seen['running'] and seen['serving'])
                owner.tick(time.time(), serving, bool(seen['approved']))
                stop.wait(0.02)

        thread = threading.Thread(target=collector_loop, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(stop.set)
        return owner

    def test_the_owner_turns_the_manager_on_once(self):
        owner = self.owned()
        self.settle()
        self.agree(release=None)
        done = self.finish()
        self.assertEqual(done['phase'], 'done')
        self.assertEqual(next(s for s in done['steps'] if s['id'] == 'manager')['status'], 'done')
        self.assertEqual(owner.status(), 'sent')
        self.assertEqual(len(self.opt.automatic_control.actions), 1)  # the owner's, only
        request = self.opt.automatic_control.actions[0][0]
        self.assertEqual(request['demandPolicy'], {'managerStrategy': 1})

    def test_a_mode_chosen_in_optimizer_meanwhile_wins(self):
        import types

        owner = self.owned()
        self.mac.approve_on_start = False
        self.settle()
        self.agree(release=None)
        deadline = time.monotonic() + 10
        while self.setup.state()['phase'] != 'waiting-approval':
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        # The person picks Manual in Optimizer while Darkbloom approves the Mac.
        self.opt.automatic_control.o = types.SimpleNamespace(chosen_at=time.time() + 1)
        self.mac.write_state(GEMMA, approved=True)
        done = self.finish()
        self.assertEqual(owner.status(), 'superseded')
        self.assertEqual(self.opt.automatic_control.actions, [])
        manager = next(s for s in done['steps'] if s['id'] == 'manager')
        self.assertEqual(manager['status'], 'skipped')
        self.assertIn('Models', manager['detail'])

    def test_unticked_at_the_consent_the_owner_declines(self):
        owner = self.owned()
        self.settle()
        self.agree(release=None, choices={**CHOICES, 'manager': False})
        done = self.finish()
        self.assertEqual(owner.status(), 'declined')
        self.assertEqual(self.opt.automatic_control.actions, [])
        self.assertEqual(next(s for s in done['steps'] if s['id'] == 'manager')['status'], 'skipped')

    def test_the_consent_replaces_only_a_choice_still_waiting(self):
        from setup_manager import SetupManager

        history = History(':memory:')
        self.addCleanup(history.close)
        owner = SetupManager(history, None)
        owner.choose(False, False, 1)
        owner.choose(True, False, 2)  # a second first-launch Agree changes nothing
        self.assertEqual(owner.status(), 'declined')
        owner.choose(True, False, 3, again=True)  # the consent's visible tick does
        self.assertEqual((owner.status(), owner.state['when']), ('pending', 'first-serve'))
        for kept in ('sent', 'superseded'):
            owner.state = {**owner.state, 'status': kept}
            owner.choose(False, False, 4, again=True)
            self.assertEqual(owner.status(), kept)

    def test_the_state_names_the_model_it_downloads(self):
        self.make('not-installed')
        view = self.settle()
        self.assertEqual(view['model']['id'], GEMMA)
        self.assertEqual(set(view['model']), {'id', 'name', 'sizeGB', 'downloaded'})
        self.assertFalse(view['model']['downloaded'])


class RecoveryTests(Harness):
    def test_an_install_interrupted_between_its_renames_is_finished(self):
        from fake_darkbloom import fake_app

        self.make('not-installed')
        fake_app(self.mac.dark / 'Darkbloom.app')  # moved in; the links never made
        view = self.settle()
        self.assertEqual((view['darkbloom']['installed'], view['mode']), ('unlinked', 'full'))
        self.agree(release=None)
        view = self.finish()
        self.assertEqual(view['phase'], 'done')
        self.assertTrue((self.mac.dark / 'bin/darkbloom').resolve().is_file())
        self.assertNotIn(self.release['url'], self.opener.calls)  # nothing downloaded again
        self.assertIn('enclave', self.events())

    def test_a_dev_build_without_links_is_still_left_alone(self):
        from fake_darkbloom import fake_app

        self.make('not-installed')
        fake_app(self.mac.dark / 'Darkbloom.app', team='ABCDE12345')
        view = self.settle()
        self.assertEqual((view['darkbloom']['installed'], view['mode']), ('unverified', 'leave-alone'))

    def test_the_install_holds_the_command_lock_so_an_update_waits(self):
        self.make('not-installed')
        held = []
        run = self.mac.run

        def spy(argv, **kwargs):
            if argv[-1:] == ['runtime-smoke'] or argv[1:3] == ['-R=' + di.REQUIREMENT] or 'runtime-smoke' in argv:
                held.append(self.opt.command_lock.locked())
            return run(argv, **kwargs)

        self.opt.runner = spy
        self.setup.runner = spy
        self.settle()
        self.agree()
        self.assertEqual(self.finish()['phase'], 'done')
        self.assertEqual(held, [True])
        self.assertFalse(self.opt.command_lock.locked())

    def test_a_failed_prefetch_is_tried_again_soon(self):
        self.make('not-installed')
        route = self.opener.routes.pop(di.RELEASE_URL)
        view = self.setup.consent_view()
        self.assertIsNone(view['release'])
        self.assertTrue(view['releaseError'])
        self.opener.routes[di.RELEASE_URL] = route
        with mock.patch.object(ds, 'PREFETCH_RETRY_SECONDS', 0):
            view = self.setup.consent_view()
        self.assertEqual(view['release']['bundleHash'], self.release['bundle_hash'])


class RealKeepLoadedTests(Harness):
    """Guardian's own KeepLoaded (guardian_idle.py, private; skipped without it) on a Mac with no
    launch agent yet: turned on through its on-path before the first start, so the start that
    follows applies it and it needs no restart of its own."""

    def test_keep_my_model_loaded_goes_on_before_the_first_start(self):
        try:
            from guardian_idle import KeepLoaded
        except ImportError:
            self.skipTest('guardian_idle is not in this tree')
        from optimizer_store import OptimizerStore

        self.make('no-plist')
        opt = self.opt
        opt.h = self.history
        opt.home = self.mac.home
        opt.binary = self.mac.bin
        opt.stop = threading.Event()
        opt.raw = {}
        opt.live = {}
        opt.worker = opt.warmup_worker = None
        opt.store = OptimizerStore(self.history)

        def read_agent():
            raise FileNotFoundError('no launch agent yet')

        opt.read_agent = read_agent
        opt.keep_loaded = KeepLoaded(opt)
        self.settle()
        self.agree(release=None)
        view = self.finish()
        self.assertEqual(view['phase'], 'done')
        order = self.events()
        self.assertLess(order.index('darkbloom idle keep-loaded'), order.index('darkbloom start --model ' + GEMMA))
        memory = opt.keep_loaded.memory
        self.assertTrue(memory['enabled'])
        self.assertEqual(memory['result']['status'], 'done')
        self.assertEqual(memory['previous'], {'minutes': 60, 'pinned': False})  # remembered
        self.assertEqual(self.mac.idle, {'idleTimeoutMins': 0, 'pinned': True})
        step = next(s for s in view['steps'] if s['id'] == 'keepLoaded')
        self.assertEqual(step['status'], 'done')

    def test_a_brand_new_install_s_default_is_written_by_first_start(self):
        try:
            from guardian_idle import KeepLoaded
        except ImportError:
            self.skipTest('guardian_idle is not in this tree')
        from optimizer_store import OptimizerStore

        self.make('no-plist')
        if not hasattr(KeepLoaded, 'first_start'):
            self.skipTest('Guardian without the new-install default (bb4210f)')
        opt = self.opt
        self.history.fresh = True
        self.history.cache('setup-v1', {'completed': False, 'existingInstall': False, 'completedAt': None})
        opt.h, opt.home, opt.binary = self.history, self.mac.home, self.mac.bin
        opt.stop = threading.Event()
        opt.raw, opt.live, opt.worker, opt.warmup_worker = {}, {}, None, None
        opt.store = OptimizerStore(self.history)
        opt.read_agent = lambda: (_ for _ in ()).throw(FileNotFoundError('no launch agent yet'))
        opt.keep_loaded = KeepLoaded(opt)
        self.assertTrue(opt.keep_loaded.memory['enabled'])  # on by default
        self.assertIsNone(opt.keep_loaded.memory['changedAt'])  # not written yet
        self.settle()
        self.agree(release=None)
        self.assertEqual(self.finish()['phase'], 'done')
        order = self.events()
        self.assertEqual(order.count('darkbloom idle keep-loaded'), 1)
        self.assertLess(order.index('darkbloom idle keep-loaded'), order.index('darkbloom start --model ' + GEMMA))
        self.assertIsNotNone(opt.keep_loaded.memory['changedAt'])


class ResumeTests(Harness):
    def saved(self, status, age=60):
        self.make('not-installed')
        self.settle()
        self.agree()
        self.finish()
        memory = self.history.cache(ds.CACHE_KEY)
        memory['job']['status'] = status
        memory['consent']['at'] = time.time() - age
        memory['failure'] = None
        self.history.cache(ds.CACHE_KEY, memory)
        # This Mac restarted in the middle: the token and the model are there, not started.
        (self.mac.dark / 'daemon-state.json').unlink()
        self.mac.plist.unlink()
        return self.build(self.mac, self.history, self.opt, self.opener)

    def test_an_agreed_setup_continues_after_a_restart(self):
        for status in ('working', 'interrupted'):
            with self.subTest(status=status):
                setup = self.saved(status)
                spawned = len(self.mac.spawned)
                setup.start()
                self.assertTrue(setup.busy())
                self.assertEqual(self.finish(setup)['phase'], 'done')
                self.assertEqual(len(self.mac.spawned), spawned)  # linked and downloaded: skipped

    def test_a_failed_stopped_or_old_setup_waits_for_the_user(self):
        for status, age in (('failed', 60), ('stopped', 60), ('working', 8 * 86400)):
            with self.subTest(status=status, age=age):
                setup = self.saved(status, age)
                setup.start()
                self.assertFalse(setup.busy())

    def test_orphans_are_stopped_only_when_their_command_line_matches(self):
        self.make('not-installed')
        argv = [str(self.mac.bin), 'models', 'download', GEMMA]
        memory = self.history.cache(ds.CACHE_KEY) or {}
        memory['children'] = [
            {'pid': 4321, 'argv': argv},
            {'pid': 4322, 'argv': argv},
            {'pid': 1, 'argv': argv},
            {'pid': 4323, 'argv': ['/bin/sh', '-c', 'x']},
        ]
        self.history.cache(ds.CACHE_KEY, memory)
        self.mac.ps = {4321: ' '.join(argv), 4322: '/usr/bin/something-else', 1: ' '.join(argv)}
        setup = self.build(self.mac, self.history, self.opt, self.opener)
        with mock.patch.object(ds.os, 'kill') as kill:
            setup.start()
        kill.assert_called_once_with(4321, signal.SIGTERM)
        self.assertEqual(self.history.cache(ds.CACHE_KEY)['children'], [])

    def test_old_staging_is_cleaned_at_launch(self):
        self.make('not-installed')
        staging = di.make_staging(self.mac.home)
        past = time.time() - 2 * 86400
        os.utime(staging, (past, past))
        self.setup.start()
        self.assertFalse(staging.exists())


class RemoveTests(Harness):
    def prepared(self, state='running'):
        self.make(state)
        watchdog = self.mac.home / 'Library/LaunchAgents/io.darkbloom.watchdog.plist'
        watchdog.write_text('<plist/>')
        folder = self.mac.cache / ('models--' + GEMMA)
        (folder / 'blobs/x').parent.mkdir(parents=True, exist_ok=True)
        (folder / 'blobs/x').write_bytes(b'w' * 4096)
        self.settle()
        return folder

    def remove(self, models=()):
        return self.setup.remove({'action': 'remove', 'requestId': rid(), 'confirm': True, 'models': list(models)})

    def test_remove_moves_everything_to_the_trash_and_deletes_nothing(self):
        folder = self.prepared()
        view = self.setup.removal_view()
        self.assertEqual(
            view['trash'],
            ['~/Library/LaunchAgents/io.darkbloom.provider.plist', '~/Library/LaunchAgents/io.darkbloom.watchdog.plist', '~/.darkbloom'],
        )
        self.assertEqual([m['name'] for m in view['models']], ['models--' + GEMMA])
        self.assertGreater(view['models'][0]['bytes'], 0)
        # Named the way Darkbloom names it (BK Onboarding, Sep 30), with the id alongside.
        self.assertEqual((view['models'][0]['displayName'], view['models'][0]['model']), ('Gemma 4 26B', GEMMA))
        self.remove(['models--' + GEMMA])
        self.finish()
        order = self.events()
        uid = os.getuid()
        self.assertEqual(
            order,
            [
                'darkbloom models list --json --all',
                'darkbloom stop',
                'darkbloom logout',
                'launchctl bootout gui/%d/io.darkbloom.provider' % uid,
                'launchctl bootout gui/%d/io.darkbloom.watchdog' % uid,
                'trash Library/LaunchAgents/io.darkbloom.provider.plist',
                'trash Library/LaunchAgents/io.darkbloom.watchdog.plist',
                'trash .darkbloom',
                'trash .cache/huggingface/hub/models--' + GEMMA,
            ][-len(order):],
        )
        trash = self.mac.home / '.Trash-fake'
        self.assertEqual(
            sorted(os.listdir(trash)),
            sorted(['.darkbloom', 'io.darkbloom.provider.plist', 'io.darkbloom.watchdog.plist', 'models--' + GEMMA]),
        )
        self.assertTrue((trash / '.darkbloom/Darkbloom.app').is_dir())  # moved whole, not deleted
        self.assertFalse(folder.exists())
        self.assertEqual(self.opt.paused, ['Darkbloom was removed from this Mac.'])
        view = self.setup.state()
        self.assertEqual((view['removal']['status'], view['mode'], view['consent']), ('done', 'full', None))

    def test_models_stay_unless_ticked(self):
        folder = self.prepared()
        self.remove()
        self.finish()
        self.assertTrue(folder.exists())

    def test_launchctl_only_for_the_real_user_s_own_home(self):
        self.prepared()
        self.setup.real_home = '/Users/somebody-else'
        self.remove()
        self.finish()
        self.assertFalse([c for c in self.mac.commands if c[0] == '/bin/launchctl'])

    def test_an_unverified_darkbloom_is_never_run_to_remove_it(self):
        self.prepared('dev-build')
        self.remove()
        self.finish()
        self.assertEqual([c for c in self.cli() if c[:1] in (['stop'], ['logout'])], [])
        self.assertIn('Darkbloom could not be verified', ' '.join(self.setup.state()['removal']['notes']))
        self.assertTrue((self.mac.home / '.Trash-fake/.darkbloom').is_dir())

    def test_remove_needs_a_confirmation_and_listed_models(self):
        self.prepared()
        for data in (
            {'action': 'remove', 'requestId': rid(), 'models': []},
            {'action': 'remove', 'requestId': rid(), 'confirm': False, 'models': []},
            {'action': 'remove', 'requestId': rid(), 'confirm': True, 'models': ['../../Documents']},
            {'action': 'remove', 'requestId': rid(), 'confirm': True, 'models': ['models--not-offered']},
            {'action': 'remove', 'requestId': rid(), 'confirm': True, 'models': [''], 'extra': 1},
        ):
            with self.assertRaises(ValueError, msg=data):
                self.setup.remove(data)
        self.assertFalse(self.setup.busy())
        self.assertFalse((self.mac.home / '.Trash-fake').exists())

    def test_the_trash_takes_only_guarded_paths(self):
        self.prepared()
        home = self.mac.home
        refused = [
            pathlib.Path(''),
            pathlib.Path('/'),
            home,
            home / 'Library',
            home / 'Library/LaunchAgents',
            home / '.cache/huggingface/hub',
            home / '.cache/huggingface/hub/other-folder',
            home / '.darkbloom/../Documents',
            pathlib.Path('.darkbloom'),
            home / '.darkbloom/Darkbloom.app',
        ]
        (home / 'Documents').mkdir()
        (home / '.cache/huggingface/hub/other-folder').mkdir()
        for path in refused:
            self.assertFalse(self.setup.trashable(path), path)
            with self.assertRaises(ValueError):
                self.setup.trash(path)
        self.assertTrue(self.setup.trashable(home / '.darkbloom'))
        self.setup.home = pathlib.Path('')  # an empty home never reaches the Trash
        self.assertFalse(self.setup.trashable(pathlib.Path('/.darkbloom')))


class RouteTests(unittest.TestCase):
    """The routes through the collector's Handler: Mac-only, session cookie, action headers."""

    def setUp(self):
        from collector import Collector, Handler
        from http.server import ThreadingHTTPServer

        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        (root / 'index.html').write_text('dashboard')
        self.mac = SetupDarkbloom('no-plist')
        self.addCleanup(self.mac.close)
        Handler.collector = self.c = Collector(root)
        Handler.static_root = root
        Handler.session_token, Handler.dev, Handler.setup_preview = '', False, False
        data, release = make_bundle(self.mac.home.parent / 'src')
        self.opt = FakeOptimizer(self.mac)
        self.c.darkbloom_setup = ds.DarkbloomSetup(
            self.c.history,
            self.mac.home,
            optimizer=self.opt,
            runner=self.mac.run,
            popen=self.mac.popen,
            opener=FakeOpener(release, data),
            catalog=lambda: copy.deepcopy(SETUP_CATALOG),
            hardware=lambda: {'chip': 'Apple M5 Pro'},
            real_home=self.mac.home,
            poll_seconds=0.02,
            handoff_poll=0.02,
        )
        self.c.darkbloom_setup.facts = {'arch': 'arm64', 'memoryBytes': 48 * GIB, 'macOS': '27.0', 'freeDiskBytes': None}
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = 'http://127.0.0.1:%d' % self.server.server_port

    def tearDown(self):
        from collector import Handler

        Handler.session_token, Handler.setup_preview = '', False
        self.c.darkbloom_setup.close()
        self.server.shutdown()
        self.server.server_close()
        self.c.close()
        self.tmp.cleanup()

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=10) as response:
            return response.status, json.load(response)

    def post(self, path, body, **headers):
        request = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode(),
            headers={'Content-Type': 'application/json', **headers},
            method='POST',
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read() or b'null')
        except urllib.error.HTTPError as error:
            payload = error.read()
            try:
                return error.code, json.loads(payload)
            except ValueError:
                return error.code, None

    def agree_body(self):
        return {'action': 'agree', 'requestId': rid(), 'model': GEMMA, 'release': None, 'choices': CHOICES}

    def settled(self):
        for _ in range(500):
            status, view = self.get('/api/darkbloom-setup')
            if view['mode'] != 'checking':
                return status, view
            time.sleep(0.01)
        self.fail('never settled')

    def test_reads_are_open_and_changes_need_the_action_header(self):
        status, view = self.settled()
        self.assertEqual((status, view['mode']), (200, 'start-only'))
        self.assertEqual(self.get('/api/darkbloom-setup/consent')[1]['mode'], 'start-only')
        self.assertIn('trash', self.get('/api/darkbloom-setup/remove')[1])
        for headers in ({}, {'X-Bloom-Action': 'setup'}, {'X-Bloom-Action': 'darkbloom-remove'}):
            self.assertEqual(self.post('/api/darkbloom-setup', self.agree_body(), **headers)[0], 403)
        remove = {'action': 'remove', 'requestId': rid(), 'confirm': True, 'models': []}
        self.assertEqual(self.post('/api/darkbloom-setup/remove', remove, **{'X-Bloom-Action': 'darkbloom-setup'})[0], 403)
        self.assertEqual(self.post('/api/darkbloom-setup', self.agree_body(), **{'X-Bloom-Action': 'darkbloom-setup', 'Origin': 'https://evil.example'})[0], 403)
        self.assertFalse(self.c.darkbloom_setup.busy())
        self.assertEqual(self.mac.spawned, [])
        self.assertFalse([c for c in self.mac.commands if c[1:2] == ['start']])
        status, reply = self.post('/api/darkbloom-setup', {'action': 'agree'}, **{'X-Bloom-Action': 'darkbloom-setup'})
        self.assertEqual(status, 400)
        status, reply = self.post('/api/darkbloom-setup', self.agree_body(), **{'X-Bloom-Action': 'darkbloom-setup'})
        self.assertEqual(status, 200, reply)
        deadline = time.monotonic() + 20
        while self.c.darkbloom_setup.busy():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        self.assertEqual(self.get('/api/darkbloom-setup')[1]['phase'], 'done')

    def test_changes_need_the_window_cookie(self):
        from collector import Handler

        Handler.session_token = 'a' * 36 + '-' + 'b' * 36
        action = {'X-Bloom-Action': 'darkbloom-setup'}
        status, reply = self.post('/api/darkbloom-setup', self.agree_body(), **action)
        self.assertEqual((status, reply['status']), (403, 'session'))
        status, reply = self.post('/api/darkbloom-setup/remove', {}, **{'X-Bloom-Action': 'darkbloom-remove'})
        self.assertEqual(status, 403)
        self.assertFalse(self.c.darkbloom_setup.busy())
        cookie = {'Cookie': 'bloom_session=' + Handler.session_token}
        self.settled()
        self.assertEqual(self.post('/api/darkbloom-setup', self.agree_body(), **action, **cookie)[0], 200)
        self.assertEqual(self.get('/api/darkbloom-setup')[0], 200)  # reads stay open

    def test_the_sign_in_code_is_only_for_the_app_window(self):
        """Other local programs and macOS accounts can read the dashboard; a device code they
        could approve first must not be in what they read."""
        from collector import Handler

        setup = self.c.darkbloom_setup
        setup.memory['consent'] = {'at': time.time(), 'model': GEMMA, 'release': None, 'choices': CHOICES}
        setup.memory['job'] = {'status': 'working'}
        setup.memory['steps'] = {'signin': {'status': 'active', 'code': LOGIN_CODE, 'url': LOGIN_URL}}
        Handler.session_token = 'a' * 36 + '-' + 'b' * 36
        signin = lambda view: next(s for s in view['steps'] if s['id'] == 'signin')
        status, view = self.get('/api/darkbloom-setup')
        self.assertEqual(status, 200)
        self.assertNotIn('code', signin(view))
        self.assertNotIn('url', signin(view))
        self.assertNotIn(LOGIN_CODE, json.dumps(view))
        request = urllib.request.Request(
            self.base + '/api/darkbloom-setup', headers={'Cookie': 'bloom_session=' + Handler.session_token}
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            view = json.load(response)
        self.assertEqual((signin(view)['code'], signin(view)['url']), (LOGIN_CODE, LOGIN_URL))

    def test_the_setup_preview_can_t_change_anything(self):
        from collector import Handler

        Handler.setup_preview = True
        self.assertEqual(self.post('/api/darkbloom-setup', self.agree_body(), **{'X-Bloom-Action': 'darkbloom-setup'})[0], 403)
        self.assertFalse(self.c.darkbloom_setup.busy())

    def test_the_phone_gets_nothing(self):
        class Stub:
            remote_view = True
            setup_preview = False
            path = '/api/darkbloom-setup'
            collector = self.c

            def __init__(self):
                self.errors = []

            def send_error(self, code):
                self.errors.append(code)

        stub = Stub()
        self.assertTrue(ds.handle_get(stub, '/api/darkbloom-setup'))
        self.assertTrue(ds.handle_post(stub))
        self.assertEqual(stub.errors, [404, 403])

    def test_the_collector_attaches_setup_and_nothing_runs_at_construction(self):
        from collector import Collector

        with tempfile.TemporaryDirectory() as tmp:
            # Collector reads the Mac's hardware id (ioreg) for the install id; that is not the setup code.
            with mock.patch('collector.mac_host', return_value='test-host'):
                with mock.patch.object(ds.subprocess, 'run') as run, mock.patch.object(ds.subprocess, 'Popen') as popen:
                    c = Collector(pathlib.Path(tmp))
                    try:
                        self.assertIsInstance(c.darkbloom_setup, ds.DarkbloomSetup)
                        self.assertEqual(str(c.darkbloom_setup.home), tmp)
                    finally:
                        c.close()
                run.assert_not_called()
                popen.assert_not_called()


if __name__ == '__main__':
    unittest.main()


class ManagerCardDownloadTests(Harness):
    """One more model from the Manager's model list (Andrew, Nov 5): setup's download step, its
    own record, setup's steps and job left as they were."""

    def wait_fetch(self, timeout=20):
        deadline = time.monotonic() + timeout
        while self.setup.busy():
            self.assertLess(time.monotonic(), deadline, self.setup.fetch_view())
            time.sleep(0.02)
        return self.setup.fetch_view()

    def test_downloads_one_model_without_touching_setup(self):
        self.make('no-model')
        before = self.settle()
        steps = copy.deepcopy(self.setup.memory['steps'])
        view = self.setup.fetch_action({'action': 'start', 'requestId': rid(), 'model': GEMMA})
        self.assertEqual(view['run']['model'], GEMMA)
        view = self.wait_fetch()
        self.assertEqual((view['run']['status'], view['run']['progress']), ('done', 1))
        self.assertIn('download start', self.events())
        after = self.setup.state()
        self.assertEqual(after['phase'], before['phase'])
        # Setup's own record is untouched (its screen reads the model as on disk now).
        self.assertEqual(self.setup.memory['steps'], steps)
        self.assertIsNone(self.setup.memory['job'])
        self.assertEqual(self.mac.unexpected, [])

    def test_a_failed_download_says_why_and_can_start_again(self):
        self.make('no-model')
        self.mac.download_fail = True
        self.settle()
        self.setup.fetch_action({'action': 'start', 'requestId': rid(), 'model': GEMMA})
        run = self.wait_fetch()['run']
        self.assertEqual((run['status'], run['error']), ('failed', 'failed'))
        self.mac.download_fail = False
        self.setup.fetch_action({'action': 'start', 'requestId': rid(), 'model': GEMMA})
        self.assertEqual(self.wait_fetch()['run']['status'], 'done')

    def test_refuses_bad_requests_and_a_second_job(self):
        self.make('no-model')
        self.settle()
        with self.assertRaises(ValueError):
            self.setup.fetch_action({'action': 'start', 'requestId': rid(), 'model': '../x'})
        with self.assertRaises(ValueError):
            self.setup.fetch_action({'action': 'start', 'requestId': rid(), 'model': 'not-offered'})
        with self.assertRaises(ValueError):
            self.setup.fetch_action({'action': 'start', 'requestId': rid()})
        self.setup.fetch_action({'action': 'start', 'requestId': rid(), 'model': GEMMA})
        with self.setup.lock:
            busy = self.setup.busy()
        if busy:  # the fake download is quick; only checked while it still runs
            with self.assertRaises(ds.Busy):
                self.setup.fetch_action({'action': 'start', 'requestId': rid(), 'model': QWEN})
        self.wait_fetch()

    def test_route_names_its_own_action(self):
        self.assertEqual(ds.DOWNLOAD_PATH, '/api/darkbloom-setup/download')
        self.assertEqual(ds.DOWNLOAD_ACTION, 'darkbloom-download')
