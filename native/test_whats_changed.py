"""Temporary history only; no provider or network traffic."""

import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest

from history import History
from whats_changed import KEY, SEEN_LIMIT, WhatsChanged
import test_remote


class WhatsChangedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.history = History(Path(self.tmp.name) / 'history.sqlite')
        self.c = SimpleNamespace(
            history=self.history,
            optimizer=SimpleNamespace(lock=threading.RLock(), state={'startedAt': None}),
        )

    def tearDown(self):
        self.history.close()
        self.tmp.cleanup()

    def make(self, version='1.36.72', **kwargs):
        return WhatsChanged(
            self.c, now=lambda: 1_800_000_000.0, version=lambda: version, **kwargs
        )

    def set_up_on(self, version):
        # What setup.Setup.complete saves on a new install since 1.36.64.
        self.history.cache(
            'setup-v1',
            {
                'completed': True,
                'existingInstall': False,
                'completedAt': 1_799_000_000.0,
                'completedVersion': version,
            },
        )

    def test_brand_new_install_is_not_returning_and_stays_that_way(self):
        notes = self.make()
        self.assertEqual(
            notes.status(),
            {'schema': 1, 'available': True, 'returning': False, 'seen': [], 'setupVersion': None},
        )
        # Finishing setup later does not turn a new install into an upgrade.
        self.set_up_on('1.36.72')
        self.assertEqual(
            self.make().status(),
            {
                'schema': 1,
                'available': True,
                'returning': False,
                'seen': [],
                'setupVersion': '1.36.72',
            },
        )

    def test_a_new_install_gets_the_card_after_its_first_update(self):
        self.make('1.36.72')
        self.set_up_on('1.36.72')
        self.make('1.36.72').action({'action': 'seen', 'id': 'note-a'})
        # Day one, and every restart on the same version: no card.
        self.assertFalse(self.make('1.36.72').status()['returning'])
        updated = self.make('1.36.73').status()
        self.assertTrue(updated['returning'])
        self.assertEqual(updated['setupVersion'], '1.36.72')
        self.assertEqual(updated['seen'], ['note-a'])
        # Saved, so it stays an updated Mac (and Guardian's notice reads the same answer).
        saved = self.history.cache(KEY)
        self.assertTrue(saved['returning'])
        self.assertEqual(saved['firstSeenAt'], 1_800_000_000.0)
        self.assertTrue(self.make('1.36.73').status()['returning'])
        self.assertTrue(self.make('1.36.72').status()['returning'])

    def test_beta_55_card_reaches_macs_set_up_on_beta_53_or_earlier(self):
        # Beta 55's card (lib/whats-changed.ts lighter-dashboard-2026-10) is news to any Mac
        # that finished setup on 1.36.72 or earlier and then updated, including one that
        # skipped beta 53 (1.36.71 straight to 1.36.73). The page keeps beta 53's section
        # for a Mac set up on 1.36.71 or earlier, from `setupVersion`.
        for since in ('1.36.72', '1.36.71', '1.36.66'):
            with self.history.lock:
                self.history.db.execute('DELETE FROM cache WHERE key=?', (KEY,))
            self.history.cache('setup-v1', {'completed': False})
            self.make(since)
            self.set_up_on(since)
            self.assertFalse(self.make(since).status()['returning'], since)
            status = self.make('1.36.73').status()
            self.assertTrue(status['returning'], since)
            self.assertEqual(status['setupVersion'], since)
        # A fresh install on beta 55 stays day one until its own first update.
        with self.history.lock:
            self.history.db.execute('DELETE FROM cache WHERE key=?', (KEY,))
        self.history.cache('setup-v1', {'completed': False})
        self.make('1.36.73')
        self.set_up_on('1.36.73')
        self.assertFalse(self.make('1.36.73').status()['returning'])
        self.assertTrue(self.make('1.36.74').status()['returning'])

    def test_a_mac_that_skipped_versions_counts_by_number(self):
        self.make('1.36.9')
        self.set_up_on('1.36.9')
        self.assertFalse(self.make('1.36.9').status()['returning'])
        # 1.36.10 is newer than 1.36.9 although it sorts first as text.
        self.assertTrue(self.make('1.36.10').status()['returning'])
        with self.history.lock:
            self.history.db.execute('DELETE FROM cache WHERE key=?', (KEY,))
        self.history.cache('setup-v1', {'completed': False})
        self.make('1.36.70')
        self.set_up_on('1.36.70')
        self.assertTrue(self.make('1.37.0').status()['returning'])

    def test_no_update_means_no_card(self):
        self.make('1.36.72')
        self.set_up_on('1.36.72')
        # An older build, a source run and an unreadable version are not updates.
        for version in ('1.36.71', 'development', 'unknown', None, '1.36', '1.36.72-beta'):
            self.assertFalse(self.make(version).status()['returning'], version)
        self.assertFalse(self.history.cache(KEY)['returning'])

    def test_an_update_before_setup_is_finished_is_still_day_one(self):
        # Installed, left at the setup screen, updated silently: setup is the first look.
        self.make('1.36.70')
        self.assertFalse(self.make('1.36.72').status()['returning'])
        self.set_up_on('1.36.72')
        self.assertFalse(self.make('1.36.72').status()['returning'])
        self.assertTrue(self.make('1.36.73').status()['returning'])

    def test_setup_finished_before_versions_were_saved_counts_as_updated(self):
        # Setup on 1.36.59-1.36.63 (Sep 27-30) saved no completedVersion.
        self.make('1.36.60')
        self.history.cache(
            'setup-v1', {'completed': True, 'existingInstall': False, 'completedAt': 1.0}
        )
        self.assertFalse(self.make('development').status()['returning'])
        self.assertFalse(self.make('1.36.63').status()['returning'])
        status = self.make('1.36.72').status()
        self.assertTrue(status['returning'])
        self.assertIsNone(status['setupVersion'])

    def test_old_installs_are_unchanged(self):
        self.history.cache('setup-v1', {'completed': True, 'existingInstall': True})
        self.make('1.36.60').action({'action': 'seen', 'id': 'optimizer-manager-2026-09'})
        before = self.history.cache(KEY)
        for version in ('1.36.60', '1.36.72', 'development'):
            self.assertEqual(
                self.make(version).status(),
                {
                    'schema': 1,
                    'available': True,
                    'returning': True,
                    'seen': ['optimizer-manager-2026-09'],
                    'setupVersion': None,
                },
            )
        self.assertEqual(self.history.cache(KEY), before)

    def test_finished_setup_or_earlier_optimizer_use_means_an_earlier_version(self):
        self.history.cache('setup-v1', {'completed': True})
        self.assertTrue(self.make().status()['returning'])
        with self.history.lock:
            self.history.db.execute('DELETE FROM cache WHERE key=?', (KEY,))
        self.history.cache('setup-v1', {'completed': False})
        self.c.optimizer.state['startedAt'] = 1_700_000_000
        self.assertTrue(self.make().status()['returning'])

    def test_seen_is_saved_once_bounded_and_shared(self):
        notes = self.make()
        self.assertEqual(
            notes.action({'action': 'seen', 'id': 'optimizer-manager-2026-09'})['seen'],
            ['optimizer-manager-2026-09'],
        )
        notes.action({'action': 'seen', 'id': 'optimizer-manager-2026-09'})
        self.assertEqual(self.make().status()['seen'], ['optimizer-manager-2026-09'])
        for n in range(SEEN_LIMIT + 3):
            notes.action({'action': 'seen', 'id': f'note-{n}'})
        self.assertEqual(len(self.history.cache(KEY)['seen']), SEEN_LIMIT)

    def test_strict_payload_and_preview(self):
        notes = self.make()
        for data in (
            {'action': 'seen'},
            {'action': 'unseen', 'id': 'a'},
            {'action': 'seen', 'id': 'A B'},
            {'action': 'seen', 'id': 'x' * 65},
            {'action': 'seen', 'id': 'a', 'extra': 1},
            ['seen'],
        ):
            with self.assertRaises(ValueError):
                notes.action(data)
        with self.assertRaises(PermissionError):
            notes.action({'action': 'seen', 'id': 'a'}, preview=True)
        self.assertFalse(notes.status(preview=True)['available'])
        self.assertIsNone(notes.status(preview=True)['setupVersion'])
        self.assertFalse(self.make(enabled=False).status()['available'])

    def test_bad_saved_state_is_kept_and_reported_unavailable(self):
        self.history.cache(KEY, {'schema': 99})
        self.set_up_on('1.36.70')
        notes = self.make('1.36.72')
        self.assertFalse(notes.status()['available'])
        with self.assertRaises(RuntimeError):
            notes.action({'action': 'seen', 'id': 'a'})
        self.assertEqual(self.history.cache(KEY), {'schema': 99})


class WhatsChangedHTTPTests(unittest.TestCase):
    read = test_remote.RemoteHTTPTests.read
    denied = test_remote.RemoteHTTPTests.denied

    def setUp(self):
        test_remote.RemoteHTTPTests.setUp(self)
        self.c = self.local.RequestHandlerClass.collector
        self.write = {'Content-Type': 'application/json', 'X-Bloom-Action': 'whats-changed'}

    def tearDown(self):
        self.c.close()
        test_remote.RemoteHTTPTests.tearDown(self)
        self.c.history.close()

    def test_mac_and_phone_share_seen_notes(self):
        body = json.dumps({'action': 'seen', 'id': 'optimizer-manager-2026-09'}).encode()
        self.denied(self.local, '/api/whats-changed', {'Content-Type': 'application/json'}, body)
        self.denied(self.phone, '/api/whats-changed', {**self.headers, **self.write}, body)
        phone = {**self.headers, **self.write, 'Origin': 'https://' + self.headers['Host']}
        with self.read(self.phone, '/api/whats-changed', phone, body) as response:
            self.assertEqual(json.load(response)['seen'], ['optimizer-manager-2026-09'])
        with self.read(self.local, '/api/whats-changed') as response:
            self.assertEqual(json.load(response)['seen'], ['optimizer-manager-2026-09'])


if __name__ == '__main__':
    unittest.main()
