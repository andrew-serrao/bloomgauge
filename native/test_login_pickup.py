"""A `darkbloom login` is picked up within seconds, not after a 15-minute backoff."""

import os
import pathlib
import tempfile
import threading
import time
import unittest
import urllib.error
from unittest import mock

import collector
from collector import Collector, login_signature
from live_earnings import retry_delay


def write_login(home, text='synthetic-secret'):
    token = pathlib.Path(home) / '.darkbloom/auth_token'
    token.parent.mkdir(parents=True, exist_ok=True)
    token.write_text(text)
    return token


class LoginSignatureTests(unittest.TestCase):
    def test_existence_and_identity_only(self):
        with tempfile.TemporaryDirectory() as home:
            path = pathlib.Path(home) / '.darkbloom/auth_token'
            self.assertIsNone(login_signature(path))
            write_login(home)
            real_open = open

            def guarded(file, *args, **kwargs):
                if os.fspath(file) == str(path):
                    raise AssertionError('the watch must not read the login')
                return real_open(file, *args, **kwargs)

            with mock.patch('builtins.open', guarded):
                first = login_signature(path)
            self.assertIsNotNone(first)
            self.assertNotIn('synthetic-secret', repr(first))
            os.utime(path, ns=(1, 1))
            self.assertNotEqual(login_signature(path), first)

    def test_backoff_for_a_missing_login_is_capped_at_a_minute(self):
        # The old path grew to 900 s; a missing file costs no network request.
        self.assertGreaterEqual(retry_delay(9, auth=True), 900)
        self.assertEqual(collector.MISSING_LOGIN_MAX_SECONDS, 60)
        self.assertLessEqual(collector.LOGIN_WATCH_SECONDS, 10)


class WaitTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.c = Collector(home=self.home.name)
        self.path = pathlib.Path(self.home.name) / '.darkbloom/auth_token'

    def tearDown(self):
        self.c.close()
        self.c.history.close()
        self.home.cleanup()

    def test_a_new_login_ends_a_long_wait(self):
        with mock.patch.object(collector, 'LOGIN_WATCH_SECONDS', 0.02):
            timer = threading.Timer(0.1, write_login, (self.home.name,))
            timer.start()
            started = time.monotonic()
            stopping = self.c.wait_for_login(900, login_signature(self.path))
            timer.join()
        self.assertFalse(stopping)
        self.assertLess(time.monotonic() - started, 5)

    def test_a_replaced_login_ends_the_wait_too(self):
        write_login(self.home.name, 'old')
        before = login_signature(self.path)
        with mock.patch.object(collector, 'LOGIN_WATCH_SECONDS', 0.02):
            threading.Timer(0.1, lambda: os.utime(self.path, ns=(5, 5))).start()
            started = time.monotonic()
            self.c.wait_for_login(900, before)
        self.assertLess(time.monotonic() - started, 5)

    def test_no_change_waits_the_full_delay_and_stop_still_wins(self):
        with mock.patch.object(collector, 'LOGIN_WATCH_SECONDS', 0.02):
            started = time.monotonic()
            self.assertFalse(self.c.wait_for_login(0.15, login_signature(self.path)))
            self.assertGreaterEqual(time.monotonic() - started, 0.14)
            self.c.stop.set()
            started = time.monotonic()
            self.assertTrue(self.c.wait_for_login(900, login_signature(self.path)))
            self.assertLess(time.monotonic() - started, 1)


class LoopTests(unittest.TestCase):
    def test_earnings_are_asked_for_within_seconds_of_signing_in(self):
        """The loop sees no login, backs off, then a login appears: the next request goes out
        right away instead of after the backoff."""
        with tempfile.TemporaryDirectory() as home:
            c = Collector(home=home)
            asked = threading.Event()

            class Opener:
                def open(self, request, timeout=None):
                    asked.set()
                    c.stop.set()
                    raise urllib.error.URLError('offline in tests')

            try:
                with mock.patch.object(collector, 'LOGIN_WATCH_SECONDS', 0.02), mock.patch(
                    'collector.urllib.request.build_opener', return_value=Opener()
                ), mock.patch('collector.retry_delay', return_value=900):
                    loop = threading.Thread(target=c.earnings_loop, daemon=True)
                    loop.start()
                    time.sleep(0.15)
                    self.assertFalse(asked.is_set())
                    self.assertIn('No Darkbloom login found', c.earnings['error'])
                    write_login(home)
                    self.assertTrue(asked.wait(5), 'the new login was not picked up')
                    loop.join(5)
                    self.assertFalse(loop.is_alive())
            finally:
                c.stop.set()
                c.close()
                c.history.close()


if __name__ == '__main__':
    unittest.main()
