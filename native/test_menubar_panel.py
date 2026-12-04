"""The menu bar panel's read (menubar_panel.py, GET /api/menubar) and the glance's Today
(menubar_glance.today_usd): the same Today as Overview, the clock-hour bars, the one window
choice, Mac only, strict JSON; and the wiring that keeps it that way (collector route, bundle
list)."""

import calendar
import json
import os
import pathlib
import time
import types
import unittest
from unittest import mock

import menubar_glance as mg
import menubar_panel as mp

NATIVE = pathlib.Path(__file__).resolve().parent
HOUR = 3600
# Oct 16 2026, 12:40:20 in Chicago (UTC-5): local midnight is 05:00 UTC.
NOW = calendar.timegm((2026, 10, 16, 17, 40, 20))
MIDNIGHT = calendar.timegm((2026, 10, 16, 5, 0, 0))
THIS_HOUR = calendar.timegm((2026, 10, 16, 17, 0, 0))
CHICAGO = 'CST6CDT,M3.2.0,M11.1.0'


def setUpModule():
    global saved_tz
    saved_tz = os.environ.get('TZ')
    os.environ['TZ'] = CHICAGO
    time.tzset()


def tearDownModule():
    if saved_tz is None:
        os.environ.pop('TZ', None)
    else:
        os.environ['TZ'] = saved_tz
    time.tzset()


def rows(*amounts, end=THIS_HOUR, shift=0):
    """One monitor row per hour, the last at `end`: amounts oldest first."""
    return [
        {'at': end + shift - (len(amounts) - 1 - i) * HOUR, 'usd': usd, 'jobs': 1}
        for i, usd in enumerate(amounts)
    ]


def snapshot(hours=None, now=NOW, balance=75.82, rate=0.097, earnings='ok'):
    return {
        'at': now - 0.4,
        'provider': {'online': True},
        'earnings': {'status': earnings, 'balance': balance, 'lifetime': 200.0},
        'monitor': {'status': 'ok', 'hours': [] if hours is None else hours},
        'pulse': {
            'status': 'live',
            'windows': {'1800': {'ratePerHour': rate}, '300': {'ratePerHour': rate}},
        },
    }


class TodayTests(unittest.TestCase):
    def test_today_adds_the_confirmed_hours_since_local_midnight(self):
        hours = [
            {'at': MIDNIGHT - HOUR, 'usd': 9.0},  # 11 PM yesterday: not today's
            {'at': MIDNIGHT, 'usd': 0.25},  # the hour that starts at midnight
            {'at': MIDNIGHT + 6 * HOUR, 'usd': 0.5},
            {'at': THIS_HOUR, 'usd': 1.0},  # the hour under way counts, as on Overview
        ]
        self.assertAlmostEqual(mg.today_usd(snapshot(hours), NOW), 1.75)

    def test_hours_after_the_snapshots_own_clock_do_not_count(self):
        # lib/overview-summary.ts todayTotal: `h.at >= start && h.at <= now`.
        hours = rows(0.5, 0.5) + [{'at': THIS_HOUR + HOUR, 'usd': 4.0}]
        self.assertAlmostEqual(mg.today_usd(snapshot(hours), NOW), 1.0)

    def test_an_empty_ledger_is_zero_and_a_missing_one_is_unknown(self):
        self.assertEqual(mg.today_usd(snapshot([]), NOW), 0)
        for broken in (None, {}, {'at': NOW - 0.4}, {**snapshot(), 'monitor': {'hours': None}}):
            self.assertIsNone(mg.today_usd(broken, NOW))

    def test_a_stale_snapshot_is_unknown_not_zero(self):
        self.assertIsNone(mg.today_usd(snapshot(rows(1.0), now=NOW - 60), NOW))

    def test_rows_that_are_not_numbers_are_skipped(self):
        hours = rows(0.5) + [
            {'at': THIS_HOUR, 'usd': 'x'},
            {'at': float('nan'), 'usd': 1.0},
            'junk',
            {'usd': 3},
        ]
        self.assertAlmostEqual(mg.today_usd(snapshot(hours), NOW), 0.5)

    def test_the_glance_carries_today_as_the_dashboards_money_text(self):
        verdict = {'code': 'earning', 'reasons': [], 'minutes': None, 'lastJobAt': None}
        glance = mg.glance(verdict, snapshot(rows(1.84)), NOW)
        self.assertEqual(glance['today'], '$1.84')
        self.assertEqual(mg.glance(verdict, snapshot(rows(0.061)), NOW)['today'], '$0.061')
        self.assertEqual(mg.glance(verdict, snapshot([]), NOW)['today'], '$0.00')
        # No current snapshot: no Today (the icon then shows no text).
        self.assertIsNone(mg.glance(verdict, None, NOW)['today'])
        self.assertIsNone(mg.glance(verdict, snapshot(rows(1.0), now=NOW - 60), NOW)['today'])


class BarsTests(unittest.TestCase):
    def test_twelve_clock_hours_oldest_first_the_last_is_the_hour_under_way(self):
        hours = rows(*[round(0.01 * n, 2) for n in range(1, 13)])
        hour, got = mp.bars(snapshot(hours), NOW, 12)
        self.assertEqual(hour, THIS_HOUR)
        self.assertEqual(len(got), 12)
        self.assertEqual([b['at'] for b in got], [THIS_HOUR - (11 - i) * HOUR for i in range(12)])
        self.assertEqual([b['usd'] for b in got], [round(0.01 * n, 2) for n in range(1, 13)])

    def test_an_hour_the_ledger_lacks_is_null_never_zero(self):
        hours = [h for h in rows(0.1, 0.2, 0.3, 0.4) if h['at'] != THIS_HOUR - HOUR]
        _, got = mp.bars(snapshot(hours), NOW, 6)
        self.assertEqual([b['usd'] for b in got], [None, None, 0.1, 0.2, None, 0.4])

    def test_the_window_sets_the_number_of_bars(self):
        for count in mp.WINDOWS:
            self.assertEqual(len(mp.bars(snapshot(rows(0.1)), NOW, count)[1]), count)

    def test_rows_of_one_hour_add(self):
        hours = [{'at': THIS_HOUR, 'usd': 0.25}, {'at': THIS_HOUR, 'usd': 0.5}]
        self.assertAlmostEqual(mp.bars(snapshot(hours), NOW, 6)[1][-1]['usd'], 0.75)

    def test_half_hour_zones_use_monitors_own_hour_boundaries(self):
        # India: Monitor's hours start at :30 UTC, and a local bucket would miss them.
        now = THIS_HOUR + 40 * 60 + 20  # 18:20 in Monitor's terms: its hour began at 17:30
        hours = rows(0.1, 0.2, 0.3, end=THIS_HOUR + 1800)
        hour, got = mp.bars(snapshot(hours, now=now), now, 6)
        self.assertEqual(hour, THIS_HOUR + 1800)
        self.assertEqual([b['usd'] for b in got][-3:], [0.1, 0.2, 0.3])

    def test_no_current_snapshot_or_ledger_means_no_bars(self):
        self.assertEqual(mp.bars(snapshot(rows(1.0), now=NOW - 60), NOW, 12), (None, []))
        self.assertEqual(mp.bars({'at': NOW - 0.4}, NOW, 12), (None, []))
        self.assertEqual(mp.bars(None, NOW, 12), (None, []))


class WindowTests(unittest.TestCase):
    def test_twelve_is_the_default_and_six_and_twenty_four_are_the_overviews_other_choices(self):
        self.assertEqual(mp.window_from(''), 12)
        self.assertEqual(mp.window_from('hours=6'), 6)
        self.assertEqual(mp.window_from('hours=12'), 12)
        self.assertEqual(mp.window_from('hours=24'), 24)

    def test_anything_else_is_refused(self):
        for query in (
            'hours=5',
            'hours=',
            'hours=abc',
            'hours=12&hours=6',
            'hours=12&x=1',
            'x=1',
            'hours=-12',
            'hours=1e1',
        ):
            with self.assertRaises(ValueError, msg=query):
                mp.window_from(query)


class ViewTests(unittest.TestCase):
    def collector(self, snap):
        return types.SimpleNamespace(snapshot=snap)

    def test_network_counts_pass_through_and_never_break_the_reply(self):
        c = self.collector(snapshot(rows(0.5, 1.0)))
        c.network_counts = lambda now: {'feeds': 'type'}
        self.assertEqual(mp.view(c, NOW)['network'], {'feeds': 'type'})
        c.network_counts = lambda now: 1 / 0
        self.assertIsNone(mp.view(c, NOW)['network'])

    def test_the_reply_is_the_glance_and_the_earnings_block(self):
        got = mp.view(self.collector(snapshot(rows(0.5, 1.0))), NOW)
        self.assertEqual(set(got), {'at', 'glance', 'working', 'earnings', 'network'})
        self.assertIsNone(got['network'])  # a collector without the counts
        self.assertEqual(
            set(got['earnings']), {'status', 'today', 'balance', 'rate', 'hour', 'bars'}
        )
        self.assertAlmostEqual(got['earnings']['today'], 1.5)
        self.assertEqual(got['earnings']['balance'], 75.82)
        self.assertEqual(got['earnings']['rate'], 0.097)
        self.assertEqual(got['earnings']['status'], 'ok')
        self.assertEqual(len(got['earnings']['bars']), 12)
        self.assertEqual(got['glance']['today'], '$1.50')
        # Today is the same number the glance and the bars add.
        self.assertAlmostEqual(
            got['earnings']['today'], sum(b['usd'] or 0 for b in got['earnings']['bars'])
        )

    def test_nothing_is_a_number_before_the_collector_has_a_snapshot(self):
        got = mp.view(self.collector(None), NOW)
        self.assertEqual(
            got['earnings'],
            {
                'status': 'unknown',
                'today': None,
                'balance': None,
                'rate': None,
                'hour': None,
                'bars': [],
            },
        )
        self.assertIsNotNone(got['glance'])  # "Checking…": the words still show

    def test_balance_and_rate_are_unknown_when_they_are_not_numbers(self):
        got = mp.view(self.collector(snapshot(rows(1.0), balance=None, rate=None)), NOW)
        self.assertIsNone(got['earnings']['balance'])
        self.assertIsNone(got['earnings']['rate'])
        got = mp.view(self.collector(snapshot(rows(1.0), balance=float('nan'))), NOW)
        self.assertIsNone(got['earnings']['balance'])

    def test_a_stale_snapshot_shows_no_figures(self):
        got = mp.view(self.collector(snapshot(rows(1.0), now=NOW - 60)), NOW)
        self.assertIsNone(got['earnings']['today'])
        self.assertIsNone(got['earnings']['balance'])
        self.assertIsNone(got['earnings']['rate'])
        self.assertEqual(got['earnings']['bars'], [])

    def test_the_reply_is_strict_json(self):
        got = mp.view(self.collector(snapshot(rows(0.1, 0.2), rate=0.0)), NOW, 24)
        json.dumps(got, allow_nan=False)
        self.assertEqual(got['earnings']['rate'], 0.0)  # idle is 0, not unknown


class FakeHandler:
    def __init__(self, path, remote=False, preview=False, collector=None):
        self.path = path
        self.remote_view = remote
        self.setup_preview = preview
        self.collector = collector
        self.sent = None
        self.error = None
        self.failed = None

    def send_error(self, status):
        self.error = status

    def respond_json(self, data, status=200):
        self.sent = (status, json.loads(json.dumps(data, allow_nan=False)))

    def request_failed(self, path, error):
        self.failed = (path, type(error).__name__)


class RouteTests(unittest.TestCase):
    def test_other_paths_are_not_ours(self):
        handler = FakeHandler('/api/snapshot')
        self.assertFalse(mp.handle_get(handler, '/api/snapshot'))
        self.assertIsNone(handler.sent)

    def test_the_mac_gets_the_view(self):
        handler = FakeHandler(
            '/api/menubar?hours=6', collector=types.SimpleNamespace(snapshot=snapshot(rows(0.5)))
        )
        with mock.patch.object(mp.time, 'time', return_value=NOW):  # the fixture's own clock
            self.assertTrue(mp.handle_get(handler, '/api/menubar'))
        status, body = handler.sent
        self.assertEqual(status, 200)
        self.assertEqual(len(body['earnings']['bars']), 6)
        self.assertEqual(body['at'], NOW)

    def test_the_phone_and_the_setup_preview_get_nothing(self):
        for kwargs in ({'remote': True}, {'preview': True}):
            handler = FakeHandler(
                '/api/menubar', collector=types.SimpleNamespace(snapshot=None), **kwargs
            )
            self.assertTrue(mp.handle_get(handler, '/api/menubar'))
            self.assertEqual(handler.error, 404)
            self.assertIsNone(handler.sent)

    def test_a_bad_window_is_a_400_not_a_view(self):
        handler = FakeHandler(
            '/api/menubar?hours=7', collector=types.SimpleNamespace(snapshot=None)
        )
        self.assertTrue(mp.handle_get(handler, '/api/menubar'))
        self.assertEqual(handler.sent[0], 400)
        self.assertIn('error', handler.sent[1])

    def test_a_failure_goes_to_the_collectors_own_handler(self):
        handler = FakeHandler('/api/menubar', collector=None)  # no collector: view() raises
        handler.collector = types.SimpleNamespace()
        original = mp.view
        mp.view = lambda *args: (_ for _ in ()).throw(RuntimeError('boom'))
        try:
            self.assertTrue(mp.handle_get(handler, '/api/menubar'))
        finally:
            mp.view = original
        self.assertEqual(handler.failed, ('/api/menubar', 'RuntimeError'))
        self.assertIsNone(handler.sent)


class WiringTests(unittest.TestCase):
    def test_the_collector_serves_it_before_the_static_files(self):
        source = (NATIVE / 'collector.py').read_text()
        self.assertIn('import menubar_panel\n', source)
        self.assertIn('if menubar_panel.handle_get(self, path):', source)
        self.assertLess(
            source.index('if menubar_panel.handle_get(self, path):'),
            source.index('candidate = (self.static_root / unquote(path)'),
        )

    def test_the_module_is_in_the_bundle(self):
        listed = (NATIVE / 'bundle-resources.txt').read_text().split()
        self.assertIn('menubar_panel.py', listed)
        self.assertIn('menubar_glance.py', listed)
        self.assertIn('forecast.py', listed)

    def test_it_reads_only_what_the_collector_holds(self):
        # No request, command, lock or write of its own (the module's contract).
        source = (NATIVE / 'menubar_panel.py').read_text()
        for forbidden in (
            'subprocess',
            'urllib.request',
            'socket',
            'open(',
            'threading',
            'sqlite3',
            'Timer',
        ):
            self.assertNotIn(forbidden, source)


if __name__ == '__main__':
    unittest.main()
