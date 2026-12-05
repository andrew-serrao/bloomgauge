"""Phone lockouts leave a trace (Oct 1, "Daily earnings could not be refreshed" once on the
phone): trust lost and regained, refused phone requests, failed earnings reads and closed
connections are noted in bloom.log; one failed Tailscale check no longer locks the phone out."""

import email.message
import json
import pathlib
import tempfile
import time
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler
from unittest.mock import Mock, patch

import bloom_log
import collector
from collector import Handler
from remote import TRUST_SECONDS, Remote
from test_remote import HOST, OWNER, STATUS, TARGET, RemoteHTTPBase, serve_for


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class PhoneTrustTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = pathlib.Path(self.tmp.name) / 'remote-access.json'
        self.serve, self.status, self.failure = {}, STATUS, None

        def runner(args):
            if self.failure is not None:
                return self.failure, '', 'failed'
            if args == ['status', '--json']:
                return 0, json.dumps(self.status), ''
            if args == ['serve', 'status', '--json']:
                return 0, json.dumps(self.serve), ''
            if args[-1] == 'off':
                self.serve = {}
                return 0, '', ''
            if args[-1].startswith(TARGET + '/'):
                self.serve = serve_for(args[-1])
                return 0, '', ''
            raise AssertionError(args)

        self.remote = Remote(self.path, runner=runner, binary=lambda: '/fake/tailscale')
        self.remote.action('enable')
        self.assertTrue(self.remote.authorize(self.headers()))

    def headers(self, owner=OWNER, host=HOST + ':8443'):
        h = email.message.Message()
        h['Host'] = host
        h['X-Forwarded-Proto'] = 'https'
        h['Tailscale-User-Login'] = owner
        return h

    def test_one_failed_check_keeps_trust_until_35_s_after_the_last_good_one(self):
        self.failure = 124  # the CLI timed out
        with self.assertLogs('bloom.remote', 'INFO') as logs:
            state = self.remote.refresh()
        self.assertEqual(state['status'], 'enabled')
        self.assertTrue(self.remote.authorize(self.headers()))
        self.assertIn('tailscale status --json timed out', logs.output[0])
        self.assertIn('continues for up to', logs.output[0])
        # Kept trust still ends 35 s after the last good check, never later.
        self.remote.checked -= TRUST_SECONDS + 1
        self.assertFalse(self.remote.authorize(self.headers()))

    def test_a_second_failed_check_in_a_row_drops_trust_and_a_good_one_restores_it(self):
        self.failure = 1
        self.remote.refresh()
        with self.assertLogs('bloom.remote', 'WARNING') as logs:
            self.assertEqual(self.remote.refresh()['status'], 'disconnected')
        self.assertFalse(self.remote.authorize(self.headers()))
        self.assertIn('Phone access paused: tailscale status --json exited 1', logs.output[0])
        self.assertIn('second failed check in a row', logs.output[0])
        self.failure = None
        with self.assertLogs('bloom.remote', 'INFO') as logs:
            self.assertEqual(self.remote.refresh()['status'], 'enabled')
        self.assertTrue(self.remote.authorize(self.headers()))
        self.assertEqual(len(logs.output), 1)
        self.assertIn('Phone access trusted again after', logs.output[0])
        # A good check resets the count: the next single failure is forgiven again.
        self.failure = 1
        self.remote.refresh()
        self.assertTrue(self.remote.authorize(self.headers()))

    def test_a_failed_check_over_35_s_after_the_last_good_one_drops_trust(self):
        self.remote.checked -= TRUST_SECONDS + 1
        self.failure = 1
        with self.assertLogs('bloom.remote', 'WARNING') as logs:
            self.remote.refresh()
        self.assertIsNone(self.remote.trusted)
        self.assertFalse(self.remote.authorize(self.headers()))
        self.assertIn('no good check for', logs.output[0])

    def test_a_definite_answer_drops_trust_at_once(self):
        self.status = {**STATUS, 'BackendState': 'Stopped'}
        with self.assertLogs('bloom.remote', 'WARNING') as logs:
            self.remote.refresh()
        self.assertFalse(self.remote.authorize(self.headers()))
        self.assertIn('Phone access paused: status disconnected, Tailscale Stopped', logs.output[0])

    def test_a_failed_check_never_trusts_a_phone_that_was_not_trusted(self):
        # A restart: nothing is trusted until a good check, whatever the saved settings say.
        restarted = Remote(self.path, runner=self.remote.runner, binary=self.remote.binary)
        self.failure = 1
        restarted.refresh()
        self.assertIsNone(restarted.trusted)
        self.assertFalse(restarted.authorize(self.headers()))
        # Tailscale reported another account, then its Serve check failed: not kept either.
        self.failure = None
        self.status = {**STATUS, 'User': {'42': {'LoginName': 'new@example.com'}}}
        runner = self.remote.runner

        def serve_fails(args):
            return (1, '', 'busy') if args[0] == 'serve' else runner(args)

        self.remote.runner = serve_fails
        self.remote.refresh()
        self.assertIsNone(self.remote.trusted)
        self.assertFalse(self.remote.authorize(self.headers()))
        self.assertFalse(self.remote.authorize(self.headers('new@example.com')))
        # Turned off: a failed check right after keeps nothing.
        self.remote.runner = runner
        self.status = STATUS
        self.remote.refresh()
        self.remote.action('disable')
        self.failure = 1
        self.remote.refresh()
        self.assertFalse(self.remote.authorize(self.headers()))

    def test_refused_phone_requests_are_noted_at_most_once_a_minute(self):
        clock = Clock()
        self.remote.refusals = bloom_log.Throttle(clock=clock)
        with self.assertLogs('bloom.remote', 'WARNING') as logs:
            self.assertFalse(
                self.remote.authorize(self.headers('friend@example.com'), '/api/earnings-daily')
            )
            self.assertFalse(self.remote.authorize(self.headers(host='other:8443'), '/api/x'))
            clock.now += 59
            self.assertFalse(self.remote.authorize(self.headers('friend@example.com'), '/a'))
            clock.now += 2
            self.remote.checked -= TRUST_SECONDS
            self.assertFalse(self.remote.authorize(self.headers(), '/api/snapshot?x=1'))
        self.assertEqual(len(logs.output), 2)
        self.assertIn(
            'Refused a phone request to /api/earnings-daily: not the owner.', logs.output[0]
        )
        self.assertIn(
            'Refused a phone request to /api/snapshot: no good Tailscale check in the last 35 s '
            '(2 more since the last note).',
            logs.output[1],
        )
        for line in logs.output:
            self.assertNotIn('example.com', line)
            self.assertNotIn(self.remote.secret, line)
        # The owner's own requests are never noted.
        self.remote.checked = time.monotonic()
        clock.now += 61
        with patch('remote.log') as fake:
            self.assertTrue(self.remote.authorize(self.headers(), '/api/snapshot'))
        fake.warning.assert_not_called()

    def test_the_check_loop_survives_an_unexpected_error(self):
        calls = []

        def broken():
            calls.append(1)
            raise RuntimeError('unexpected')

        self.remote.refresh = broken
        # Two rounds, then stop (after the second error is logged). The loop sleeps on
        # `wake`, so that is the wait to replace: replacing `stop.wait` left the real 5 s
        # wait in place, and a busy CI runner could count extra rounds.
        self.remote.wake.wait = lambda seconds: len(calls) > 1 and self.remote.stop.set()
        with self.assertLogs('bloom.remote', 'ERROR'):
            self.remote.start()
            for _ in range(200):
                if self.remote.stop.is_set():
                    break
                time.sleep(0.01)
        self.assertEqual(len(calls), 2)


class PhoneRequestLogTests(RemoteHTTPBase):
    def setUp(self):
        super().setUp()
        notes = patch.object(collector, 'request_notes', bloom_log.Throttle())
        notes.start()
        self.addCleanup(notes.stop)

    def test_a_failed_earnings_read_is_logged_once_a_minute_and_answered_503_json(self):
        query = '/api/earnings-daily?from=0&to=100&timezone=UTC'
        with patch('daily_earnings.report', side_effect=RuntimeError('database is locked')):
            with self.assertLogs('bloom.collector', 'ERROR') as logs:
                for _ in range(2):
                    with self.assertRaises(urllib.error.HTTPError) as result:
                        self.read(self.phone, query, self.headers)
                    self.assertEqual(result.exception.code, 503)
                    self.assertEqual(
                        result.exception.headers['Content-Type'], 'application/json'
                    )
                    body = json.loads(result.exception.read())
                    self.assertIs(body['retry'], True)
                    self.assertTrue(body['error'])
        self.assertEqual(len(logs.records), 1)  # once a minute per endpoint
        self.assertEqual(logs.records[0].getMessage(), 'Request failed: /api/earnings-daily')
        self.assertIs(logs.records[0].exc_info[0], RuntimeError)

    def test_a_refused_phone_request_is_noted_without_the_secret(self):
        self.remote.checked = time.monotonic() - 60
        with self.assertLogs('bloom.remote', 'WARNING') as logs:
            self.denied(self.phone, '/api/earnings-daily?from=0', self.headers)
        self.assertEqual(len(logs.output), 1)
        self.assertIn('/api/earnings-daily: no good Tailscale check', logs.output[0])
        self.assertNotIn(self.remote.secret, logs.output[0])
        # Another site's page on the phone is refused and noted too.
        self.remote.checked = time.monotonic()
        self.remote.refusals = bloom_log.Throttle()
        with self.assertLogs('bloom.remote', 'WARNING') as logs:
            self.denied(
                self.phone, '/api/snapshot', {**self.headers, 'Origin': 'https://foreign.example'}
            )
        self.assertIn('/api/snapshot: another site’s Origin', logs.output[0])


class ClientGoneTests(unittest.TestCase):
    def handler(self):
        class PhoneHandler(Handler):
            remote_view = True

        h = PhoneHandler.__new__(PhoneHandler)
        h.request_version, h.command, h.path = 'HTTP/1.1', 'GET', '/api/earnings-daily?from=0'
        h.headers, h.wfile = email.message.Message(), Mock()
        h.wfile.write.side_effect = BrokenPipeError(32, 'Broken pipe')
        h.requestline, h.client_address = 'GET /', ('127.0.0.1', 0)
        return h

    def setUp(self):
        notes = patch.object(collector, 'request_notes', bloom_log.Throttle())
        notes.start()
        self.addCleanup(notes.stop)

    def test_a_closed_connection_is_one_short_line_without_a_traceback(self):
        h = self.handler()
        with self.assertLogs('bloom.collector', 'INFO') as logs:
            h.respond_json({'usd': 1})  # the route's own error handling never sees it
            h.respond_json({'usd': 1})  # at most once a minute
        self.assertTrue(h.close_connection)
        self.assertEqual(len(logs.records), 1)
        self.assertIsNone(logs.records[0].exc_info)
        self.assertEqual(
            logs.records[0].getMessage(),
            'The phone closed the connection before GET /api/earnings-daily was answered '
            '(BrokenPipeError).',
        )

    def test_a_reset_anywhere_else_in_the_request_is_one_short_line(self):
        h = self.handler()
        with patch.object(BaseHTTPRequestHandler, 'handle', side_effect=ConnectionResetError()):
            with self.assertLogs('bloom.collector', 'INFO') as logs:
                h.handle()
        self.assertEqual(len(logs.records), 1)
        self.assertIsNone(logs.records[0].exc_info)
        self.assertIn('(ConnectionResetError)', logs.records[0].getMessage())


if __name__ == '__main__':
    unittest.main()
