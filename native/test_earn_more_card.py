"""The one-time "Earn more on this Mac?" card for existing providers (earn_more_card.py).
Temporary history only; no provider or network traffic."""

from datetime import datetime
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
import urllib.error

from earn_more_card import EARNING_DAYS, KEY, EarnMoreCard
from history import History
from one_time_cards import ORDER, waiting
from optimizer_store import OptimizerStore
import test_remote


def noon(day, hour=12):
    return datetime(2026, 9, day, hour).timestamp()


class EarnMoreCardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.history = History(Path(self.tmp.name) / 'history.sqlite3')
        self.store = OptimizerStore(self.history)
        self.wall, self.mono = noon(20), 1000.0
        self.manager_status = 'declined'
        self.automatic_mode = 'off'
        self.turned_on = []
        self.keep_loaded_requests = []
        control = SimpleNamespace(
            snapshot=lambda: {'automatic': {'mode': self.automatic_mode}},
            action=lambda data, who: self.keep_loaded_requests.append((data, who)),
        )
        self.c = SimpleNamespace(
            history=self.history,
            account='acct',
            optimizer=SimpleNamespace(
                lock=threading.RLock(),
                live={'account': 'acct', 'device': 'this-mac'},
                store=self.store,
                keep_loaded=SimpleNamespace(memory={'enabled': False}),
                automatic_control=control,
            ),
            setup_manager=SimpleNamespace(status=lambda: self.manager_status, control=control),
            setup_manager_choice=lambda wanted, act=True, again=False: self.turned_on.append(
                (wanted, again)
            ),
        )
        self.store.identity('this-mac', 'provider-1')
        self.history.cache(
            'setup-v1', {'completed': True, 'completedAt': noon(1, 8), 'flow': 'existing'}
        )
        self.serial = 0

    def tearDown(self):
        self.history.close()
        self.tmp.cleanup()

    def make(self, **kwargs):
        return EarnMoreCard(self.c, now=lambda: self.wall, monotonic=lambda: self.mono, **kwargs)

    def credit(self, at, provider='provider-1'):
        self.serial += 1
        with self.history.lock:
            self.history.db.execute(
                'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                ('acct', self.serial, provider, at, 'gemma', 1200, 10),
            )
            self.history.db.commit()

    def test_shows_after_the_first_earning_day_for_an_existing_provider_only(self):
        self.assertEqual(EARNING_DAYS, 1)
        self.assertEqual(ORDER[0], 'earn_more_card')
        card = self.make()
        status = card.status()
        self.assertTrue(status['available'])
        self.assertEqual(status['earningDays'], 0)
        self.assertFalse(status['closed'])
        self.credit(noon(2))
        self.mono += 1000
        self.assertEqual(card.status()['earningDays'], 1)
        self.assertFalse(card.retired())
        # A new provider (flow 'new') or an older setup without a flow: never.
        for state in (
            {'completed': True, 'completedAt': noon(1, 8), 'flow': 'new'},
            {'completed': True, 'completedAt': noon(1, 8)},
            {'completed': False, 'completedAt': None, 'flow': 'existing'},
        ):
            self.history.cache('setup-v1', state)
            card = self.make()
            self.assertFalse(card.status()['available'], state)
            self.assertTrue(card.retired())
            self.assertFalse(waiting(self.c, 'star_prompt', self.wall))

    def test_never_while_the_manager_is_on_already(self):
        self.credit(noon(2))
        card = self.make()
        self.assertTrue(card.status()['available'])
        self.automatic_mode = 'on'
        self.assertFalse(card.status()['available'])
        self.assertTrue(card.retired())
        self.automatic_mode = 'off'
        self.manager_status = 'pending'  # setup's own choice is on its way
        self.assertFalse(card.status()['available'])

    def test_turn_on_goes_through_setups_own_paths_once(self):
        self.credit(noon(2))
        card = self.make()
        status = card.action({'action': 'turn-on'})
        self.assertTrue(status['closed'])
        self.assertEqual(self.turned_on, [(True, True)])  # Manager on, replacing "declined"
        self.assertEqual(len(self.keep_loaded_requests), 1)
        data, who = self.keep_loaded_requests[0]
        self.assertEqual((data['action'], data['enabled'], who), ('keep-loaded', True, 'mac'))
        self.assertEqual(self.history.cache(KEY)['closedBy'], 'turn-on')
        # The first choice is kept: a second press changes nothing more.
        card.action({'action': 'turn-on'})
        card.action({'action': 'dismiss'})
        self.assertEqual(len(self.turned_on), 1)
        self.assertEqual(self.history.cache(KEY)['closedBy'], 'turn-on')

    def test_not_now_closes_it_for_good_and_turns_nothing_on(self):
        self.credit(noon(2))
        card = self.make()
        card.action({'action': 'dismiss'})
        self.assertEqual(self.turned_on, [])
        self.assertEqual(self.keep_loaded_requests, [])
        again = self.make()  # a restart reads the saved choice
        self.assertTrue(again.status()['closed'])
        for bad in ({'action': 'star'}, {'action': 'turn-on', 'x': 1}, 'turn-on', None):
            with self.assertRaises((ValueError, TypeError)):
                again.action(bad)
        with self.assertRaises(PermissionError):
            again.action({'action': 'dismiss'}, preview=True)

    def test_a_bad_saved_state_keeps_the_card_away(self):
        self.history.cache(KEY, {'schema': 1, 'closed': 'yes'})
        card = self.make()
        self.assertFalse(card.status()['available'])
        with self.assertRaises(RuntimeError):
            card.action({'action': 'dismiss'})


class EarnMoreRouteTests(test_remote.RemoteHTTPBase):
    def test_the_mac_only_and_the_exact_action_header(self):
        c = self.local.RequestHandlerClass.collector
        c.history.cache(
            'setup-v1', {'completed': True, 'completedAt': noon(1, 8), 'flow': 'existing'}
        )
        with self.read(self.local, '/api/earn-more') as response:
            status = json.load(response)
        self.assertEqual(
            set(status), {'schema', 'available', 'earningDays', 'waiting', 'closed'}
        )
        self.assertTrue(status['available'])
        # The phone reads the quiet status: the card is Mac-only.
        with self.read(self.phone, '/api/earn-more', self.headers) as response:
            quiet = json.load(response)
        self.assertEqual((quiet['available'], quiet['closed']), (False, True))
        headers = {'Content-Type': 'application/json', 'X-Bloom-Action': 'earn-more'}
        body = json.dumps({'action': 'dismiss'}).encode()
        # The phone never changes this Mac's settings: no route for it there.
        with self.assertRaises(urllib.error.HTTPError) as refused:
            self.read(self.phone, '/api/earn-more', {**self.headers, **headers}, body)
        self.assertIn(refused.exception.code, (403, 404))
        self.denied(self.local, '/api/earn-more', {'Content-Type': 'application/json'}, body)
        with self.read(self.local, '/api/earn-more', headers, body) as response:
            self.assertTrue(json.load(response)['closed'])
        bad = json.dumps({'action': 'star'}).encode()
        with self.assertRaises(urllib.error.HTTPError) as refused:
            self.read(self.local, '/api/earn-more', headers, bad)
        self.assertEqual(refused.exception.code, 400)


if __name__ == '__main__':
    unittest.main()
