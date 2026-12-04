"""The one-time "Enjoying BloomGauge?" star card: its stored choice, its days of use and its
route. Temporary history only; no provider, network or GitHub traffic."""

from datetime import datetime
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
import urllib.error
import urllib.request

from history import History
from optimizer_store import OptimizerStore
from star_prompt import DAY_SECONDS, KEY, USED_DAYS, StarPrompt, days_used
import test_remote

TOKEN = 'a' * 36 + '-' + 'b' * 36


def noon(day, hour=12):
    """A local time on 2026-09-`day`, so each day is its own local calendar day in any zone."""
    return datetime(2026, 9, day, hour).timestamp()


class StarPromptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.history = History(Path(self.tmp.name) / 'history.sqlite3')
        self.store = OptimizerStore(self.history)
        self.wall, self.mono = noon(20), 1000.0
        self.c = SimpleNamespace(
            history=self.history,
            account='acct',
            optimizer=SimpleNamespace(
                lock=threading.RLock(),
                live={'account': 'acct', 'device': 'this-mac'},
                store=self.store,
            ),
        )
        self.store.identity('this-mac', 'provider-1')
        self.store.identity('this-mac', 'provider-2')  # an older Darkbloom key of this Mac
        self.store.identity('other-mac', 'provider-9')
        self.history.cache('setup-v1', {'completed': True, 'completedAt': noon(1, 8)})
        self.serial = 0

    def tearDown(self):
        self.history.close()
        self.tmp.cleanup()

    def make(self, **kwargs):
        return StarPrompt(self.c, now=lambda: self.wall, monotonic=lambda: self.mono, **kwargs)

    def credit(self, at, provider='provider-1', model='gemma', micro_usd=1200, account='acct'):
        self.serial += 1
        with self.history.lock:
            self.history.db.execute(
                'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                (account, self.serial, provider, at, model, micro_usd, 10),
            )
            self.history.db.commit()

    def test_seven_whole_days_of_use_since_setup_finished(self):
        self.assertEqual(USED_DAYS, 7)
        setup_at = noon(1, 8)
        self.history.cache('setup-v1', {'completed': True, 'completedAt': setup_at})
        # Six days and 23 hours in: not yet.
        self.wall = setup_at + 7 * DAY_SECONDS - 3600
        self.assertEqual(
            self.make().status(),
            {
                'schema': 1,
                'available': True,
                'setupComplete': True,
                'daysUsed': 6,
                'waiting': False,
                'closed': False,
            },
        )
        # Exactly seven days: due.
        self.wall = setup_at + 7 * DAY_SECONDS
        self.assertEqual(self.make().status()['daysUsed'], USED_DAYS)
        self.wall = setup_at + 40 * DAY_SECONDS
        self.assertEqual(self.make().status()['daysUsed'], USED_DAYS)  # capped
        # Earning (or not) doesn't change the count: paid days don't bring it forward.
        self.wall = setup_at + 2 * DAY_SECONDS
        for day in (2, 3, 4, 5):
            self.credit(noon(day))
        self.assertEqual(self.make().status()['daysUsed'], 2)

    def test_days_used_counts_whole_days_and_never_trusts_a_bad_date(self):
        self.assertEqual(days_used(100.0, 100.0 + 7 * DAY_SECONDS - 1), 6)
        self.assertEqual(days_used(100.0, 100.0 + 7 * DAY_SECONDS), 7)
        self.assertEqual(days_used(100.0, 100.0 + 9 * DAY_SECONDS), 7)
        self.assertEqual(days_used(100.0, 100.0 + 9 * DAY_SECONDS, limit=3), 3)
        # Unknown, missing or future setup time: no days, so the card stays away.
        for since in (0, None, 'yesterday', float('nan'), float('inf'), 10 ** 12):
            self.assertEqual(days_used(since, 100.0 + 9 * DAY_SECONDS), 0, since)
        self.assertEqual(days_used(100.0, float('nan')), 0)

    def test_nothing_is_counted_during_setup(self):
        self.history.cache('setup-v1', {'completed': False, 'completedAt': None})
        self.assertEqual(
            self.make().status(),
            {
                'schema': 1,
                'available': True,
                'setupComplete': False,
                'daysUsed': 0,
                'waiting': False,
                'closed': False,
            },
        )
        # Finished, but with no usable date (shouldn't happen): still not due.
        self.history.cache('setup-v1', {'completed': True, 'completedAt': None})
        self.assertEqual(self.make().status()['daysUsed'], 0)
        self.history.cache('setup-v1', {'completed': True, 'completedAt': noon(1, 8)})
        self.assertEqual(self.make().status()['daysUsed'], USED_DAYS)

    def test_a_click_or_a_dismissal_closes_it_for_good_across_restarts(self):
        for action in ('star', 'dismiss'):
            with self.subTest(action=action):
                with self.history.lock:
                    self.history.db.execute('DELETE FROM cache WHERE key=?', (KEY,))
                    self.history.db.commit()
                prompt = self.make()
                self.assertFalse(prompt.status()['closed'])
                self.assertTrue(prompt.action({'action': action})['closed'])
                self.assertEqual(
                    self.history.cache(KEY),
                    {'schema': 1, 'closed': True, 'closedBy': action, 'closedAt': self.wall},
                )
                # A new launch reads the same choice; nothing reopens it.
                restarted = self.make()
                self.assertEqual(
                    restarted.status(),
                    {
                        'schema': 1,
                        'available': True,
                        'setupComplete': True,
                        'daysUsed': 0,
                        'waiting': False,
                        'closed': True,
                    },
                )
                other = 'dismiss' if action == 'star' else 'star'
                restarted.action({'action': other})
                self.assertEqual(self.history.cache(KEY)['closedBy'], action)  # first one kept

    def test_strict_payload_preview_and_off(self):
        prompt = self.make()
        for data in (
            {},
            {'action': 'open'},
            {'action': 'star', 'extra': 1},
            {'action': ['star']},
            ['star'],
            'star',
            None,
        ):
            with self.assertRaises(ValueError):
                prompt.action(data)
        with self.assertRaises(PermissionError):
            prompt.action({'action': 'star'}, preview=True)
        quiet = {
            'schema': 1,
            'available': False,
            'setupComplete': False,
            'daysUsed': 0,
            'waiting': False,
            'closed': True,
        }
        self.assertEqual(prompt.status(preview=True), quiet)
        off = self.make(enabled=False)
        self.assertEqual(off.status(), quiet)
        with self.assertRaises(PermissionError):
            off.action({'action': 'dismiss'})
        self.assertIsNone(self.history.cache(KEY))

    def test_a_bad_saved_choice_is_kept_and_the_card_stays_away(self):
        for saved in (
            {'schema': 2},
            {'schema': 1, 'closed': False, 'closedBy': 'star', 'closedAt': None},
            {'schema': 1, 'closed': True, 'closedBy': None, 'closedAt': 1.0},
            {'schema': 1, 'closed': 'no', 'closedBy': None, 'closedAt': None},
        ):
            with self.subTest(saved=saved):
                self.history.cache(KEY, saved)
                prompt = self.make()
                self.assertFalse(prompt.status()['available'])
                self.assertTrue(prompt.status()['closed'])
                with self.assertRaises(RuntimeError):
                    prompt.action({'action': 'dismiss'})
                self.assertEqual(self.history.cache(KEY), saved)

    def test_a_failed_read_hides_the_card_instead_of_failing_the_request(self):
        prompt = self.make()

        def broken(key, *args):
            raise RuntimeError('history unreadable')

        self.c.history = SimpleNamespace(cache=broken)  # the setup record can't be read
        self.assertFalse(prompt.status()['available'])


class StarPromptHTTPTests(unittest.TestCase):
    read = test_remote.RemoteHTTPTests.read
    denied = test_remote.RemoteHTTPTests.denied

    def setUp(self):
        test_remote.RemoteHTTPTests.setUp(self)
        self.c = self.local.RequestHandlerClass.collector
        self.write = {'Content-Type': 'application/json', 'X-Bloom-Action': 'star-prompt'}
        self.body = json.dumps({'action': 'dismiss'}).encode()

    def tearDown(self):
        self.local.RequestHandlerClass.session_token = ''
        self.c.close()
        test_remote.RemoteHTTPTests.tearDown(self)
        self.c.history.close()

    def status(self, server, headers=None):
        with self.read(server, '/api/star-prompt', headers) as response:
            return json.load(response)

    def test_post_needs_the_session_cookie_and_its_own_action_header(self):
        self.local.RequestHandlerClass.session_token = TOKEN
        cookie = {'Cookie': 'bloom_session=' + TOKEN}
        # No cookie: refused as a change from outside the app window.
        with self.assertRaises(urllib.error.HTTPError) as refused:
            self.read(self.local, '/api/star-prompt', self.write, self.body)
        self.assertEqual(refused.exception.code, 403)
        self.assertEqual(json.load(refused.exception)['status'], 'session')
        self.denied(
            self.local,
            '/api/star-prompt',
            {**self.write, 'Cookie': 'bloom_session=wrong'},
            self.body,
        )
        # The cookie without this route's X-Bloom-Action (none, or another route's).
        self.denied(
            self.local,
            '/api/star-prompt',
            {'Content-Type': 'application/json', **cookie},
            self.body,
        )
        self.denied(
            self.local,
            '/api/star-prompt',
            {**self.write, 'X-Bloom-Action': 'discovery', **cookie},
            self.body,
        )
        self.assertFalse(self.status(self.local)['closed'])  # reads stay open
        for bad in (b'{"action":"open"}', b'[]', b'{', b'{"action":"star","x":' + b'1' * 64 + b'}'):
            with self.assertRaises(urllib.error.HTTPError) as invalid:
                self.read(self.local, '/api/star-prompt', {**self.write, **cookie}, bad)
            self.assertEqual(invalid.exception.code, 400)
        self.assertFalse(self.status(self.local)['closed'])
        with self.read(self.local, '/api/star-prompt', {**self.write, **cookie}, self.body) as r:
            self.assertTrue(json.load(r)['closed'])
        self.assertEqual(self.c.history.cache(KEY)['closedBy'], 'dismiss')

    def test_mac_and_phone_share_the_choice(self):
        self.assertFalse(self.status(self.local)['closed'])
        self.assertFalse(self.status(self.phone, self.headers)['closed'])
        # The phone listener: Tailscale owner, same-origin Origin and the action header.
        self.denied(self.phone, '/api/star-prompt', {**self.headers, **self.write}, self.body)
        self.denied(
            self.phone,
            '/api/star-prompt',
            {**self.headers, 'Content-Type': 'application/json'},
            self.body,
        )
        phone = {**self.headers, **self.write, 'Origin': 'https://' + self.headers['Host']}
        star = json.dumps({'action': 'star'}).encode()
        with self.read(self.phone, '/api/star-prompt', phone, star) as response:
            self.assertTrue(json.load(response)['closed'])
        self.assertTrue(self.status(self.local)['closed'])
        self.assertEqual(self.c.history.cache(KEY)['closedBy'], 'star')

    def test_setup_preview_refuses_changes_and_shows_nothing(self):
        handler = self.local.RequestHandlerClass
        handler.setup_preview = True
        self.addCleanup(setattr, handler, 'setup_preview', False)
        self.assertEqual(
            self.status(self.local),
            {
                'schema': 1,
                'available': False,
                'setupComplete': False,
                'daysUsed': 0,
                'waiting': False,
                'closed': True,
            },
        )
        self.denied(self.local, '/api/star-prompt', self.write, self.body)
        self.assertIsNone(self.c.history.cache(KEY))


if __name__ == '__main__':
    unittest.main()
