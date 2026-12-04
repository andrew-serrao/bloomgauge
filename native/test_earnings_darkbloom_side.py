"""When Darkbloom's earnings feed fails on Darkbloom's side, BloomGauge says so and sends no
automatic "connection · earnings" report (Oct 7 03:23 UTC: five Macs reported one Darkbloom
outage within a second). The local snapshot never waits on Darkbloom."""

import email.message
import io
import json
import pathlib
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
from types import SimpleNamespace
from unittest import mock

import support_reports as reports
from collector import Collector

GOOD = {
    'account_id': 'account',
    'available_balance_micro_usd': 1_000_000,
    'total_micro_usd': 2_000_000,
    'count': 0,
    'earnings': [],
}


def http_error(code):
    return urllib.error.HTTPError(
        'https://api.darkbloom.dev/v1/provider/account-earnings',
        code,
        'synthetic',
        email.message.Message(),
        io.BytesIO(b'{}'),
    )


class EarningsSideTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.tmp.name)
        token = self.home / '.darkbloom/auth_token'
        token.parent.mkdir(parents=True)
        token.write_text('synthetic-secret')
        self.c = Collector(home=self.home)
        # Earnings read fine once, so a failure leaves them stale (not missing).
        self.c.accept_earnings(dict(GOOD), time.time())

    def tearDown(self):
        self.c.stop.set()
        self.c.close()
        self.c.history.close()
        self.tmp.cleanup()

    def fail_once(self, error):
        """One pass of the real earnings loop, its request failing with `error`."""
        c = self.c
        c.stop.clear()

        class Opener:
            def open(self, request, timeout=None):
                c.stop.set()  # the loop ends after handling this failure
                raise error

        with mock.patch('collector.urllib.request.build_opener', return_value=Opener()):
            c.earnings_loop()

    def test_failure_kinds(self):
        cases = [
            (http_error(503), 'darkbloom', True),
            (http_error(502), 'darkbloom', True),
            (http_error(401), 'login', False),
            (http_error(403), 'login', False),
            (http_error(404), 'other', False),
            (http_error(429), 'other', False),
            (urllib.error.URLError('synthetic'), 'no-reply', False),
            (socket.timeout('timed out'), 'no-reply', False),
            (ValueError('unreadable'), 'other', False),
        ]
        for error, kind, darkbloom in cases:
            with self.subTest(error=repr(error)):
                self.c.earnings_failure = None
                self.fail_once(error)
                self.assertEqual(self.c.earnings['status'], 'stale')
                self.assertEqual(self.c.earnings_failure['kind'], kind)
                self.assertIs(self.c.earnings_on_darkbloom(), darkbloom)

    def test_missing_login_is_never_darkbloom(self):
        def missing(opener, login):
            self.c.stop.set()
            raise FileNotFoundError(login)

        self.c.stop.clear()
        with mock.patch.object(self.c, 'fetch_earnings', missing):
            self.c.earnings_loop()
        self.assertEqual(self.c.earnings_failure['kind'], 'login')
        # Not even during a Darkbloom-wide problem: only the person can sign in.
        self.c.network_health.outage = lambda now=None: {'scope': 'network'}
        self.assertFalse(self.c.earnings_on_darkbloom())

    def test_no_reply_is_darkbloom_once_its_public_api_answered_after_it_began(self):
        self.fail_once(socket.timeout('timed out'))
        since = self.c.earnings_failure['since']
        # Darkbloom answered before the failure: this Mac's internet may have gone since.
        self.c.note_darkbloom_answer('capacity', {}, since - 1)
        self.assertFalse(self.c.earnings_on_darkbloom())
        # It answered after, while a later earnings attempt still failed: this Mac reaches
        # Darkbloom, its earnings feed doesn't.
        self.c.earnings_failure = {**self.c.earnings_failure, 'last': since + 10}
        self.c.note_darkbloom_answer('capacity', {}, since + 5)
        self.assertTrue(self.c.earnings_on_darkbloom())
        # A later failure keeps the streak's start.
        self.fail_once(socket.timeout('timed out'))
        self.assertEqual(self.c.earnings_failure['since'], since)

    def test_an_answer_after_the_last_failed_attempt_is_no_proof(self):
        # Fable, Oct 8: Wi-Fi back after this Mac's own outage; the public API answers before
        # the backed-off earnings retry. Not Darkbloom's side until an attempt fails after it.
        self.fail_once(socket.timeout('timed out'))
        failure = self.c.earnings_failure
        self.assertLessEqual(failure['since'], failure['last'])
        self.c.note_darkbloom_answer('capacity', {}, failure['last'] + 30)
        self.assertFalse(self.c.earnings_on_darkbloom())

    def test_public_answers_are_noted_from_the_network_fetches(self):
        self.assertIn(self.c.note_darkbloom_answer, self.c.network.listeners)

    def test_a_darkbloom_wide_outage_puts_other_failures_on_darkbloom(self):
        self.fail_once(http_error(404))
        self.assertFalse(self.c.earnings_on_darkbloom())
        self.c.network_health.outage = lambda now=None: {'scope': 'network'}
        self.assertTrue(self.c.earnings_on_darkbloom())

        def broken(now=None):
            raise RuntimeError('synthetic')

        self.c.network_health.outage = broken
        self.assertFalse(self.c.earnings_on_darkbloom())

    def test_a_model_or_cell_incident_is_not_a_darkbloom_wide_outage(self):
        # Fable, Oct 8: a routing stall on this Mac's model says nothing about the account's
        # earnings request; only a network-wide incident puts it on Darkbloom's side.
        self.fail_once(http_error(404))
        for scope in ('model', 'cell'):
            self.c.network_health.outage = lambda now=None, scope=scope: {'scope': scope}
            self.assertFalse(self.c.earnings_on_darkbloom(), scope)

    def test_a_failed_mac_reference_read_keeps_the_last_good_value(self):
        # Fable, Oct 8: a failed read used to cache None for 2 minutes, so the Pulse's scale fell
        # back to Gemma's and jumped back. The last good value stands until the retry.
        c = self.c
        key = ('account', 'device')
        good = {'hours': 168, 'p50': 0.066, 'p75': 0.114, 'p90': 0.151}
        c._mac_reference = (key, time.time() - 10_000, good, 1)
        with mock.patch('demand_baselines.read_view', side_effect=RuntimeError('synthetic')):
            self.assertEqual(c.mac_reference('account', 'device', time.time()), good)
        self.assertEqual(c._mac_reference[2], good)

    def test_reading_fine_again_clears_it(self):
        self.fail_once(http_error(503))
        self.assertTrue(self.c.earnings_on_darkbloom())
        self.c.accept_earnings(dict(GOOD), time.time())
        self.assertIsNone(self.c.earnings_failure)
        self.assertFalse(self.c.earnings_on_darkbloom())
        self.assertEqual(self.c.earnings['status'], 'ok')

    def test_snapshot_carries_the_flag_and_keeps_the_last_values(self):
        self.c.collect(time.time())
        self.assertIs(self.c.snapshot['earnings']['darkbloomSide'], False)
        self.fail_once(http_error(503))
        self.c.collect(time.time())
        earnings = self.c.snapshot['earnings']
        self.assertIs(earnings['darkbloomSide'], True)
        self.assertEqual(earnings['status'], 'stale')
        self.assertEqual(earnings['balance'], 1)
        self.assertIn('HTTP 503', earnings['error'])
        # The flag is the snapshot's alone: the earnings kept for reports are unchanged.
        self.assertNotIn('darkbloomSide', self.c.earnings)

    def test_snapshot_never_waits_on_a_hanging_earnings_request(self):
        c = self.c
        c.stop.clear()
        started, release = threading.Event(), threading.Event()

        class Hanging:
            def open(self, request, timeout=None):
                started.set()
                release.wait(10)
                c.stop.set()
                raise socket.timeout('timed out')

        with mock.patch('collector.urllib.request.build_opener', return_value=Hanging()):
            loop = threading.Thread(target=c.earnings_loop, daemon=True)
            loop.start()
            try:
                self.assertTrue(started.wait(5))
                began = time.monotonic()
                c.collect(time.time())
                self.assertTrue(c.lock.acquire(timeout=1))
                c.lock.release()
                self.assertLess(time.monotonic() - began, 5)
                self.assertEqual(c.snapshot['earnings']['status'], 'ok')
            finally:
                release.set()
                loop.join(5)
        self.assertFalse(loop.is_alive())
        self.assertEqual(c.earnings_failure['kind'], 'no-reply')

    def test_setup_screen_flags_darkbloom_side_on_its_stale_line(self):
        self.c.earnings['updatedAt'] = time.time() - 600  # out of date
        self.fail_once(http_error(503))
        connection = self.c.setup.status(self.c)['earningsConnection']
        self.assertEqual(connection['status'], 'stale')
        self.assertIs(connection['darkbloomSide'], True)
        self.fail_once(http_error(404))
        connection = self.c.setup.status(self.c)['earningsConnection']
        self.assertIs(connection['darkbloomSide'], False)
        self.assertIn('internet connection', connection['detail'])


class AutomaticReportTests(unittest.TestCase):
    def reporter(self, darkbloom):
        sent = []
        state = SimpleNamespace(
            network_health=None, earnings_on_darkbloom=lambda: darkbloom['value']
        )
        reporter = reports.SupportReports(
            state,
            transport=lambda *a: (
                sent.append(a),
                (200, {'status': 'sent', 'reportId': json.loads(a[1])['id']}),
            )[1],
            now=lambda: 1_800_000_000,
            capture=lambda remote: {},
            store=reports._MemoryStore(),
        )
        reporter.set_auto({'autoSend': True})
        return reporter, sent

    def test_automatic_earnings_reports_wait_while_darkbloom_is_the_cause(self):
        darkbloom = {'value': True}
        reporter, sent = self.reporter(darkbloom)
        data = {'category': 'connection', 'context': 'earnings', 'description': '', 'contact': ''}
        with self.assertRaises(reports.SupportError) as refused:
            reporter.preview({**data, 'automatic': True})
        self.assertEqual(refused.exception.response['error'], reports.AUTO_DARKBLOOM_EARNINGS)
        # Anything else is reported as before, and the person can still send this one.
        self.assertTrue(
            reporter.preview({**data, 'context': 'overview', 'automatic': True})['report']['id']
        )
        self.assertTrue(reporter.preview({**data, 'category': 'manual'})['report']['id'])
        self.assertTrue(reporter.preview(dict(data))['report']['id'])
        self.assertEqual(sent, [])

    def test_automatic_earnings_reports_go_when_the_cause_is_not_darkbloom(self):
        reporter, _ = self.reporter({'value': False})
        data = {'category': 'connection', 'context': 'earnings', 'description': '', 'contact': ''}
        self.assertTrue(reporter.preview({**data, 'automatic': True})['report']['id'])

    def test_a_failing_check_never_blocks_a_report(self):
        def broken():
            raise RuntimeError('synthetic')

        reporter = reports.SupportReports(
            SimpleNamespace(network_health=None, earnings_on_darkbloom=broken),
            transport=lambda *a: (200, {}),
            now=lambda: 1_800_000_000,
            capture=lambda remote: {},
            store=reports._MemoryStore(),
        )
        reporter.set_auto({'autoSend': True})
        data = {'category': 'connection', 'context': 'earnings', 'description': '', 'contact': ''}
        self.assertTrue(reporter.preview({**data, 'automatic': True})['report']['id'])


if __name__ == '__main__':
    unittest.main()
