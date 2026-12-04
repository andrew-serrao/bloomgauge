"""The "Finish setting up Darkbloom" card: live ticks, read-only, and it leaves once serving.
Its model is in-app setup's default pick (darkbloom_setup.pick_order), never a second rule."""

import json
import os
import pathlib
import tempfile
import time
import unittest
from unittest import mock

from collector import Collector
from darkbloom_card import KEY, DarkbloomCard, downloaded, steps
import darkbloom_card
import darkbloom_setup
from history import History

AUTHORIZED = {'status': 'online', 'trust_level': 'hardware'}
VERIFYING = {
    'status': 'online',
    'trust_level': 'self_signed',
    'authorization': {'path': 'app_attest', 'reason': 'app_attest_qualification_required'},
}


def install(home):
    binary = pathlib.Path(home) / '.darkbloom/bin/darkbloom'
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_text('#!/bin/sh\nexit 1\n')
    binary.chmod(0o755)


def sign_in(home):
    token = pathlib.Path(home) / '.darkbloom/auth_token'
    token.parent.mkdir(parents=True, exist_ok=True)
    token.write_text('synthetic-secret')
    token.chmod(0o600)


def daemon_state(home, now, trust, model='mlx-community/gemma-4-26b'):
    path = pathlib.Path(home) / '.darkbloom/daemon-state.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                'written_at': now,
                'started_at': now - 60,
                'pid': 4242,
                'version': '0.9.12',
                'current_model': model,
                'advertised_models': [model],
                'trust': trust,
                'stats': {'tokens_generated': 0, 'requests_served': 0},
            }
        )
    )


class StepTests(unittest.TestCase):
    def test_each_tick_comes_from_its_own_source(self):
        self.assertEqual(
            steps(False, False, [], {}, False),
            dict.fromkeys(
                ('installed', 'signedIn', 'modelDownloaded', 'started', 'approved'), False
            ),
        )
        half = steps(True, True, [], {}, False)
        self.assertEqual([k for k, v in half.items() if v], ['installed', 'signedIn'])
        rows = [{'id': 'mlx-community/gemma-4-26b', 'size_bytes': 15_600_000_000}]
        self.assertTrue(steps(True, True, rows, {}, False)['modelDownloaded'])

    def test_serving_implies_install_and_model_but_not_sign_in(self):
        ticks = steps(False, False, [], {'current_model': 'm', 'trust': AUTHORIZED}, True)
        self.assertTrue(ticks['installed'])
        self.assertTrue(ticks['modelDownloaded'])
        self.assertTrue(ticks['started'])
        self.assertTrue(ticks['approved'])
        # Darkbloom can serve unlinked; the sign-in step stays its own.
        self.assertFalse(ticks['signedIn'])

    def test_verifying_is_started_not_approved(self):
        ticks = steps(True, True, [], {'current_model': 'm', 'trust': VERIFYING}, True)
        self.assertTrue(ticks['started'])
        self.assertFalse(ticks['approved'])
        # A stale file (not running) is never approved, whatever its trust says.
        self.assertFalse(steps(True, True, [], {'trust': AUTHORIZED}, False)['approved'])

    def test_only_rows_with_files_count_as_downloaded(self):
        self.assertFalse(downloaded(None))
        self.assertFalse(downloaded([{'id': 'm', 'size_bytes': 0}]))
        self.assertFalse(downloaded([{'id': '', 'size_bytes': 9}]))
        self.assertFalse(downloaded([{'id': 'm', 'size_bytes': float('nan')}]))
        self.assertFalse(downloaded(['m', 7]))
        self.assertTrue(downloaded([{'id': 'm', 'size_bytes': 9}]))


class CardTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.h = History(':memory:')

    def tearDown(self):
        self.h.close()
        self.home.cleanup()

    def test_new_install_shows_until_first_served_then_never_again(self):
        card = DarkbloomCard(self.h, self.home.name, 1000)
        self.assertEqual(card.observe({}, False, [], 1001)['show'], True)
        install(self.home.name)
        sign_in(self.home.name)
        view = card.observe({}, False, [], 1002)
        self.assertTrue(view['show'])
        self.assertTrue(view['steps']['installed'])
        self.assertTrue(view['steps']['signedIn'])
        verifying = {'current_model': 'm', 'trust': VERIFYING}
        self.assertTrue(card.observe(verifying, True, [], 1003)['show'])
        serving = {'current_model': 'm', 'trust': AUTHORIZED}
        self.assertFalse(card.observe(serving, True, [], 1004)['show'])
        self.assertEqual(self.h.cache(KEY)['servedAt'], 1004)
        # Stopped later, or on the next launch: still gone.
        self.assertFalse(card.observe({}, False, [], 1005)['show'])
        again = DarkbloomCard(self.h, self.home.name, 2000)
        self.assertFalse(again.observe({}, False, [], 2001)['show'])

    def test_finished_mac_with_darkbloom_counts_as_set_up_on_upgrade(self):
        install(self.home.name)
        sign_in(self.home.name)
        self.h.cache('setup-v1', {'completed': True, 'existingInstall': False})
        card = DarkbloomCard(self.h, self.home.name, 1000)
        # Darkbloom paused or restarting: no setup card for a Mac that was already set up.
        self.assertFalse(card.observe({}, False, [], 1001)['show'])

    def test_finished_mac_without_darkbloom_still_gets_the_card(self):
        self.h.cache('setup-v1', {'completed': True, 'existingInstall': False})
        install(self.home.name)  # installed but never signed in
        card = DarkbloomCard(self.h, self.home.name, 1000)
        self.assertTrue(card.observe({}, False, [], 1001)['show'])

    def test_the_view_carries_this_macs_macos_version(self):
        version = ('26.6', ('', '', ''), '')
        with mock.patch('darkbloom_card.platform.mac_ver', return_value=version):
            card = DarkbloomCard(self.h, self.home.name, 1000)
        self.assertEqual(card.observe({}, False, [], 1001)['macOS'], '26.6')

    def test_unreadable_saved_state_starts_over(self):
        self.h.cache(KEY, {'schema': 1, 'servedAt': 'yesterday'})
        card = DarkbloomCard(self.h, self.home.name, 1000)
        self.assertEqual(self.h.cache(KEY), {'schema': 1, 'servedAt': None})
        self.assertTrue(card.observe({}, False, [], 1001)['show'])

    def test_login_is_checked_for_existence_only(self):
        sign_in(self.home.name)
        card = DarkbloomCard(self.h, self.home.name, 1000)
        token = str(pathlib.Path(self.home.name) / '.darkbloom/auth_token')
        real_open = open

        def guarded(path, *args, **kwargs):
            if os.fspath(path) == token:
                raise AssertionError('the card must not read the login')
            return real_open(path, *args, **kwargs)

        with mock.patch('builtins.open', guarded), mock.patch.object(
            pathlib.Path, 'read_text', side_effect=AssertionError('no reads')
        ), mock.patch.object(pathlib.Path, 'read_bytes', side_effect=AssertionError('no reads')):
            self.assertTrue(card.observe({}, False, [], 1001)['steps']['signedIn'])

    def test_never_writes_inside_darkbloom(self):
        install(self.home.name)
        sign_in(self.home.name)
        folder = pathlib.Path(self.home.name) / '.darkbloom'
        before = {p: p.stat().st_mtime_ns for p in folder.rglob('*')}
        card = DarkbloomCard(self.h, self.home.name, 1000)
        card.observe({'current_model': 'm', 'trust': AUTHORIZED}, True, [], 1001)
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in folder.rglob('*')})


class SnapshotTests(unittest.TestCase):
    def test_snapshot_carries_the_card_for_a_mac_without_darkbloom(self):
        with tempfile.TemporaryDirectory() as home:
            c = Collector(home=home)
            try:
                c.collect(time.time())
                view = c.snapshot['darkbloomSetup']
                self.assertEqual(view['show'], True)
                self.assertEqual(
                    set(view['steps']),
                    {'installed', 'signedIn', 'modelDownloaded', 'started', 'approved'},
                )
                self.assertFalse(any(view['steps'].values()))
                self.assertNotIn('synthetic-secret', json.dumps(c.snapshot, default=str))
            finally:
                c.close()
                c.history.close()

    def test_snapshot_ticks_live_and_the_card_leaves_once_serving(self):
        with tempfile.TemporaryDirectory() as home:
            c = Collector(home=home)
            try:
                install(home)
                sign_in(home)
                now = time.time()
                c.collect(now)
                steps_now = c.snapshot['darkbloomSetup']['steps']
                self.assertTrue(steps_now['installed'] and steps_now['signedIn'])
                self.assertFalse(steps_now['started'])
                daemon_state(home, now + 1, VERIFYING)
                c.collect(now + 1)
                view = c.snapshot['darkbloomSetup']
                self.assertTrue(view['show'])
                self.assertTrue(view['steps']['started'])
                self.assertTrue(view['steps']['modelDownloaded'])
                self.assertFalse(view['steps']['approved'])
                daemon_state(home, now + 2, AUTHORIZED)
                c.collect(now + 2)
                self.assertFalse(c.snapshot['darkbloomSetup']['show'])
                self.assertNotIn('synthetic-secret', json.dumps(c.snapshot, default=str))
            finally:
                c.close()
                c.history.close()


GIB = 1024**3
GEMMA = 'gemma-4-26b-qat-4bit'
QWEN = 'qwen3.5-35b-a3b'
CATALOG = [
    {'id': 'Qwen3.5-9B', 'display_name': 'Qwen 3.5 9B', 'status': 'active', 'size_gb': 6.1, 'min_ram_gb': 24},
    {'id': 'gpt-oss-20b', 'display_name': 'GPT-OSS 20B', 'status': 'active', 'size_gb': 12.1, 'min_ram_gb': 24},
    {'id': GEMMA, 'display_name': 'Gemma 4 26B', 'status': 'active', 'size_gb': 15.64, 'min_ram_gb': 36},
    {'id': QWEN, 'display_name': 'Qwen3.5 35B A3B', 'status': 'active', 'size_gb': 20.9, 'min_ram_gb': 36},
    {'id': 'qwen3-235b-a22b-4bit', 'status': 'active', 'size_gb': 132.0, 'min_ram_gb': 192},
]


class ModelTests(unittest.TestCase):
    """The card's one command uses the same default as in-app setup: pick_order's first."""

    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.c = Collector(home=self.home.name)
        setup = self.c.darkbloom_setup
        setup.facts = {'arch': 'arm64', 'memoryBytes': 48 * GIB, 'macOS': '27.0', 'freeDiskBytes': None}
        setup.hardware = lambda: {'chip': 'Apple M4 Max'}

    def tearDown(self):
        self.c.close()
        self.c.history.close()
        self.home.cleanup()

    def load(self, catalog=CATALOG, figures=None, cell=None):
        with self.c.darkbloom_setup.lock:
            self.c.darkbloom_setup.remote.update(catalog=catalog, figures=figures or {}, cellPick=cell)

    def model(self, rows=()):
        with self.c.optimizer.lock:
            self.c.optimizer.local = list(rows)
        self.c.collect(time.time())
        return self.c.snapshot['darkbloomSetup']['model']

    def test_no_catalog_yet_no_model(self):
        self.assertIsNone(self.model())

    def test_the_card_names_setup_s_default(self):
        self.load()
        self.assertEqual(
            self.model(),
            {'id': GEMMA, 'name': 'Gemma 4 26B', 'sizeGB': 15.6, 'downloaded': False},
        )
        offered, _ = self.c.darkbloom_setup.offered()
        self.assertEqual(offered[0]['id'], GEMMA)
        self.assertTrue(offered[0]['recommended'])

    def test_a_better_typical_day_needs_three_days_for_both(self):
        for days, expected in ((2, GEMMA), (3, QWEN)):
            with self.subTest(days=days):
                figures = {GEMMA: {'usdPerHour': 0.05, 'days': 13}, QWEN: {'usdPerHour': 0.2, 'days': days}}
                self.load(figures=figures)
                self.assertEqual(self.model()['id'], expected)
                rows, _ = self.c.darkbloom_setup.offered()
                self.assertEqual(rows[0]['id'], expected)  # the setup screen's default too

    def test_macs_like_this_one_then_disk_win(self):
        self.load(cell='gpt-oss-20b')
        self.assertEqual(self.model()['id'], 'gpt-oss-20b')
        # A fitting model the optimizer sees on disk wins over everything.
        disk = [{'id': 'Qwen3.5-9B', 'size_bytes': 6_100_000_000}]
        self.assertEqual(
            self.model(disk),
            {'id': 'Qwen3.5-9B', 'name': 'Qwen 3.5 9B', 'sizeGB': 6.1, 'downloaded': True},
        )

    def test_unsafe_or_empty_disk_rows_are_ignored(self):
        self.load()
        for rows in (
            [{'id': 'x; rm -rf ~', 'size_bytes': 5}],
            [{'id': 'Qwen3.5-9B', 'size_bytes': 0}],
            [{'id': '../Qwen3.5-9B', 'size_bytes': 5}],
            ['Qwen3.5-9B'],
        ):
            with self.subTest(rows=rows):
                self.assertEqual(self.model(rows)['id'], GEMMA)

    def test_nothing_fits_no_model(self):
        self.c.darkbloom_setup.facts['memoryBytes'] = 16 * GIB
        self.load()
        self.assertIsNone(self.model())

    def test_a_served_mac_s_card_names_no_model(self):
        self.load()
        with self.c.darkbloom_card.lock:
            self.c.darkbloom_card.state = {'schema': 1, 'servedAt': 1}
        self.c.collect(time.time())
        self.assertEqual(self.c.snapshot['darkbloomSetup']['show'], False)
        self.assertIsNone(self.c.snapshot['darkbloomSetup']['model'])

    def test_a_failing_pick_never_hides_the_card(self):
        with mock.patch.object(self.c.darkbloom_setup, 'recommended', side_effect=RuntimeError):
            self.c.collect(time.time())
        view = self.c.snapshot['darkbloomSetup']
        self.assertTrue(view['show'])
        self.assertIsNone(view['model'])


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.c = Collector(home=self.home.name)

    def tearDown(self):
        self.c.close()
        self.c.history.close()
        self.home.cleanup()

    def loop_wait(self, fresh):
        waits = []

        def wait(seconds):
            waits.append(seconds)
            self.c.stop.set()
            return True

        with mock.patch.object(self.c.darkbloom_setup, 'refresh_pick', side_effect=fresh) as refresh, \
                mock.patch.object(self.c.stop, 'wait', side_effect=wait):
            self.c.darkbloom_card_loop()
        self.c.stop.clear()
        return waits[0], refresh.call_count

    def test_the_pick_is_read_while_the_card_shows_and_never_once_served(self):
        self.assertEqual(self.loop_wait(lambda: True), (darkbloom_card.CATALOG_REFRESH_SECONDS, 1))
        self.assertEqual(self.loop_wait(lambda: False), (darkbloom_card.CATALOG_RETRY_SECONDS, 1))

        def broken():
            raise RuntimeError('database busy')

        self.assertEqual(self.loop_wait(broken), (darkbloom_card.CATALOG_RETRY_SECONDS, 1))
        with self.c.darkbloom_card.lock:
            self.c.darkbloom_card.state = {'schema': 1, 'servedAt': 1}
        self.assertEqual(self.loop_wait(lambda: True), (darkbloom_card.IDLE_SECONDS, 0))

    def test_refresh_pick_reads_only_the_catalog_and_evidence(self):
        setup = self.c.darkbloom_setup
        asked = []
        setup.fetch_catalog = lambda: asked.append('catalog') or CATALOG
        with mock.patch.object(darkbloom_setup.installer, 'fetch_release', side_effect=AssertionError('no release')):
            self.assertTrue(setup.refresh_pick())
        self.assertEqual(asked, ['catalog'])
        self.assertEqual(setup.remote['catalog'], CATALOG)

        def offline():
            raise OSError('offline')

        setup.fetch_catalog = offline
        self.assertFalse(setup.refresh_pick())
        self.assertEqual(setup.remote['catalog'], CATALOG)  # the last good one stays


class KeyTests(unittest.TestCase):
    def test_the_card_and_in_app_setup_keep_separate_state(self):
        self.assertNotEqual(KEY, darkbloom_setup.CACHE_KEY)

    def test_setup_s_manager_line_has_one_owner_in_the_app(self):
        with tempfile.TemporaryDirectory() as home:
            c = Collector(home=home)
            try:
                self.assertIs(c.darkbloom_setup.manager_owner, c.setup_manager)
            finally:
                c.close()
                c.history.close()


if __name__ == '__main__':
    unittest.main()
