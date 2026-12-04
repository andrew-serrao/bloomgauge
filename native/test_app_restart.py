"""Restart BloomGauge from the Mac's page or the phone (1.60; app_restart.py)."""

import json
import unittest
import urllib.error
from types import SimpleNamespace

import app_restart
import test_remote
from app_restart import LAPSED, WAIT_SECONDS, AppRestart
from update_guard import UpdateBlocked

ID = '6f1c1a0e-0000-4000-8000-000000000001'
OTHER = '6f1c1a0e-0000-4000-8000-000000000002'


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Guard:
    def __init__(self):
        self.reason = None

    def hard_holds(self):
        if self.reason:
            raise UpdateBlocked(self.reason, 'held')


class UpdateState:
    def __init__(self, waiting=False):
        self.is_waiting = waiting
        self.asked = []

    def waiting(self):
        return self.is_waiting

    def ask_install(self, guard):
        guard.hard_holds()
        self.asked.append(True)
        return self.is_waiting


class AppRestartTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.guard = Guard()
        self.update = UpdateState()
        self.r = AppRestart(SimpleNamespace(update_guard=self.guard), self.update, self.clock)

    def ask(self, request_id=ID, source='phone'):
        return self.r.ask({'action': 'restart', 'requestId': request_id}, source)

    def test_a_plain_restart_goes_to_the_app_once(self):
        self.assertEqual(self.ask()['state'], 'restarting')
        self.assertEqual(self.r.native(), {'ok': True, 'relaunch': True})
        self.assertEqual(self.r.native(), {'ok': True})  # once
        # A retried request (a lost reply) is the same restart, not another.
        self.assertEqual(self.ask()['state'], 'restarting')
        self.assertEqual(self.r.native(), {'ok': True})
        self.assertEqual(self.update.asked, [])

    def test_it_waits_for_a_model_change_and_says_why(self):
        self.guard.reason = 'model-switch'
        view = self.ask()
        self.assertEqual(
            (view['state'], view['detail']),
            ('waiting', 'Restarts after the model change finishes.'),
        )
        self.assertEqual(self.r.native(), {'ok': True})
        self.guard.reason = 'provider-command'
        self.assertEqual(self.r.view()['detail'], 'Restarts after the Darkbloom command finishes.')
        self.guard.reason = None
        self.clock.now += 60
        self.assertEqual(self.r.native(), {'ok': True, 'relaunch': True})

    def test_a_held_ask_lapses_after_15_minutes_and_never_restarts_late(self):
        self.guard.reason = 'queued-switch'
        self.ask()
        self.clock.now += WAIT_SECONDS + 1
        self.guard.reason = None
        self.assertEqual(self.r.native(), {'ok': True})
        view = self.r.view()
        self.assertEqual((view['state'], view['detail']), ('lapsed', LAPSED))
        self.assertEqual(self.r.native(), {'ok': True})
        # A new ask starts over.
        self.assertEqual(self.ask(OTHER)['state'], 'restarting')

    def test_a_waiting_update_goes_through_install_now_instead(self):
        self.update.is_waiting = True
        view = self.ask(source='mac')
        self.assertEqual((view['state'], view['updateWaiting']), ('restarting', True))
        self.assertEqual(self.update.asked, [True])
        self.assertEqual(self.r.native(), {'ok': True})  # the update path relaunches it

    def test_the_update_path_also_waits_for_the_holds(self):
        self.update.is_waiting = True
        self.guard.reason = 'model-warmup'
        self.assertEqual(self.ask()['state'], 'waiting')
        self.assertEqual(self.update.asked, [])
        self.guard.reason = None
        self.r.native()
        self.assertEqual(self.update.asked, [True])

    def test_refuses_malformed_asks_and_strangers(self):
        for bad in (
            None,
            [],
            {'action': 'restart'},
            {'action': 'restart', 'requestId': 'nope'},
            {'action': 'quit', 'requestId': ID},
            {'action': 'restart', 'requestId': ID, 'force': True},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.r.ask(bad, 'mac')
        with self.assertRaises(ValueError):
            self.ask(source='browser')
        self.assertEqual(self.r.view()['state'], 'idle')
        self.assertEqual(self.r.native(), {'ok': True})


class AppRestartHTTPTests(test_remote.RemoteHTTPBase):
    def setUp(self):
        super().setUp()
        self.c = self.local.RequestHandlerClass.collector
        self.write = {'Content-Type': 'application/json', 'X-Bloom-Action': 'app-restart'}
        self.body = json.dumps({'action': 'restart', 'requestId': ID}).encode()
        self.c.optimizer.update_guard = Guard()
        self.c.app_restart.update_state = UpdateState()
        self.c.reputation.native_token = 'native-only'
        self.addCleanup(setattr, self.c.reputation, 'native_token', '')

    def tearDown(self):
        self.local.RequestHandlerClass.session_token = ''
        self.c.close()
        super().tearDown()
        self.c.history.close()

    def native(self, headers=None, server=None):
        token = self.c.reputation.native_token
        with self.read(
            server or self.local,
            app_restart.NATIVE_PATH,
            headers or {**self.write, 'X-Bloom-Native': token},
            b'{}',
        ) as response:
            return json.load(response)

    def test_the_phone_restarts_bloomgauge_with_its_own_origin_only(self):
        phone = {**self.headers, **self.write, 'Origin': 'https://' + self.headers['Host']}
        for headers in (
            {**phone, 'Origin': 'https://evil.example'},
            {k: v for k, v in phone.items() if k != 'Origin'},
            {**phone, 'X-Bloom-Action': 'update-install'},
        ):
            self.denied(self.phone, app_restart.PATH, headers, self.body)
        with self.read(self.phone, app_restart.PATH, self.headers) as response:
            self.assertEqual(json.load(response)['state'], 'idle')
        with self.read(self.phone, app_restart.PATH, phone, self.body) as response:
            self.assertEqual(json.load(response)['state'], 'restarting')
        self.assertEqual(self.native(), {'ok': True, 'relaunch': True})
        self.assertEqual(self.native(), {'ok': True})

    def test_the_mac_page_needs_its_session_cookie(self):
        handler = self.local.RequestHandlerClass
        handler.session_token = 'session-token-for-test'
        with self.assertRaises(urllib.error.HTTPError) as refused:
            self.read(self.local, app_restart.PATH, self.write, self.body)
        self.assertEqual(refused.exception.code, 403)
        cookie = {'Cookie': 'bloom_session=session-token-for-test'}
        with self.read(self.local, app_restart.PATH, {**self.write, **cookie}, self.body) as r:
            self.assertEqual(json.load(r)['state'], 'restarting')

    def test_only_the_app_s_token_polls_and_never_from_the_phone(self):
        self.denied(self.local, app_restart.NATIVE_PATH, {**self.write, 'X-Bloom-Native': 'x'}, b'{}')
        self.denied(self.local, app_restart.NATIVE_PATH, self.write, b'{}')
        token = self.c.reputation.native_token
        phone = {**self.headers, **self.write, 'X-Bloom-Native': token,
                 'Origin': 'https://' + self.headers['Host']}  # fmt: skip
        self.denied(self.phone, app_restart.NATIVE_PATH, phone, b'{}')
        self.assertEqual(self.native(), {'ok': True})


if __name__ == '__main__':
    unittest.main()
