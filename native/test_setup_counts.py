"""Anonymous setup counts (setup_counts.py): consent gating, existing installs, once-per-install
markers, the off switch, the payload contract, answers and the retry budget, option (b), and
the collector's routes. Temporary history only. Nothing reaches the network: every test sends
through a stub, and urllib's opener fails the test if anything tries the real one."""

from datetime import datetime
import io
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock
import urllib.error
import urllib.request

import setup_counts as sc
from history import History
from optimizer_store import OptimizerStore
import test_darkbloom_setup
import test_remote

T0 = datetime(2026, 10, 2, 9).timestamp()
DAY = 86400
TOKEN = 'a' * 36 + '-' + 'b' * 36
NEW = {'completed': False, 'existingInstall': False, 'completedAt': None}


def no_network(*args, **kwargs):
    raise AssertionError('setup counts tried the real network')


class Site:
    """The stubbed website: answers in order (an exception means no answer), and every
    request it got, decoded."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def __call__(self, url, body, headers, timeout):
        self.requests.append(
            {
                'url': url,
                'body': json.loads(body),
                'raw': body,
                'headers': headers,
                'timeout': timeout,
            }
        )
        answer = self.answers.pop(0) if self.answers else 204
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def events(self, n=-1):
        return self.requests[n]['body']['events']


class Base(unittest.TestCase):
    def setUp(self):
        guard = mock.patch.object(urllib.request, 'build_opener', no_network)
        guard.start()
        self.addCleanup(guard.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.history = History(Path(self.tmp.name) / 'history.sqlite3')
        self.addCleanup(self.history.close)
        self.history.cache('setup-v1', dict(NEW))
        self.wall = T0
        self.site = Site()

    def make(self, **kwargs):
        options = {'transport': self.site, 'now': lambda: self.wall, 'version': '1.36.65'}
        options.update(kwargs)
        return sc.SetupCounts(self.history, **options)

    def finish_setup(self, at=None):
        self.history.cache(
            'setup-v1',
            {
                'completed': True,
                'existingInstall': False,
                'completedAt': at or self.wall,
                'completedVersion': '1.36.65',
            },
        )

    def saved(self):
        return self.history.cache(sc.KEY)


class ConsentTests(Base):
    def test_nothing_is_sent_before_a_ticked_press(self):
        counts = self.make()
        self.assertEqual(counts.view(), {'available': True, 'on': True})  # pre-ticked
        self.assertTrue(counts.record('app_first_launch'))
        counts.action({'action': 'checks', 'failed': ['memory']})
        for _ in range(3):
            self.assertIsNone(counts.tick())
            self.wall += 2 * DAY
        self.assertEqual(self.site.requests, [])
        self.assertEqual(
            [sc.item_key(i) for i in self.saved()['queue']],
            ['app_first_launch', 'setup_check_failed:memory'],
        )
        self.assertIs(self.saved()['released'], False)

    def test_agree_and_set_up_sends_the_queue_with_setup_agreed_in_one_request(self):
        counts = self.make()
        counts.record('app_first_launch')
        counts.action({'action': 'checks', 'passed': True})
        counts.action({'action': 'press', 'button': 'agree-setup', 'on': True})
        self.assertTrue(counts.wake.is_set())  # the collector's thread sends it now
        self.assertEqual(counts.tick(), 204)
        self.assertEqual(len(self.site.requests), 1)
        self.assertEqual(
            self.site.requests[0]['raw'],
            b'{"version":"1.36.65","events":[{"event":"app_first_launch"},'
            b'{"event":"setup_check_passed"},{"event":"setup_agreed"}]}',
        )
        self.assertEqual(self.saved()['queue'], [])
        self.assertEqual(
            self.saved()['sent'], ['app_first_launch', 'setup_agreed', 'setup_check_passed']
        )
        self.assertIsNone(counts.tick())  # nothing left
        self.assertEqual(len(self.site.requests), 1)

    def test_agree_and_open_dashboard_sends_the_queue_and_adds_nothing(self):
        counts = self.make()
        counts.record('app_first_launch')
        counts.action({'action': 'press', 'button': 'agree', 'on': True})
        counts.tick()
        self.assertEqual(self.site.events(), [{'event': 'app_first_launch'}])

    def test_unticked_never_sends(self):
        for untick_first in (True, False):
            with self.subTest(untick_first=untick_first):
                self.history.db.execute('DELETE FROM cache WHERE key=?', (sc.KEY,))
                self.history.db.commit()
                self.site = Site()
                counts = self.make()
                counts.record('app_first_launch')
                if untick_first:  # the box, unticked before the press
                    self.assertEqual(
                        counts.action({'action': 'set', 'on': False}),
                        {'available': True, 'on': False},
                    )
                for button in sc.AGREE_BUTTONS + sc.OTHER_BUTTONS:
                    counts.action({'action': 'press', 'button': button, 'on': False})
                self.assertEqual(self.saved()['queue'], [])
                self.assertIs(self.saved()['on'], False)
                self.assertIs(self.saved()['released'], False)
                self.finish_setup()
                for event in ('setup_finished', 'first_paid_job', 'setup_agreed'):
                    self.assertFalse(counts.record(event))
                for _ in range(8):
                    self.assertIsNone(counts.tick())
                    self.wall += DAY
                self.assertEqual(self.site.requests, [])
                self.history.cache('setup-v1', dict(NEW))

    def test_after_the_press_new_counts_go_on_their_own(self):
        counts = self.make()
        counts.action({'action': 'press', 'button': 'agree-setup', 'on': True})
        counts.tick()
        counts.wake.clear()
        self.finish_setup()
        self.assertTrue(counts.record('setup_finished'))
        self.assertTrue(counts.wake.is_set())
        counts.tick()
        self.assertEqual(self.site.events(), [{'event': 'setup_finished'}])

    def test_the_setup_preview_keeps_and_sends_nothing(self):
        counts = self.make(enabled=False)
        self.assertEqual(counts.view(), {'available': False, 'on': False})
        self.assertFalse(counts.record('app_first_launch'))
        counts.action({'action': 'press', 'button': 'agree-setup', 'on': True})
        self.assertIsNone(counts.tick())
        self.assertIsNone(self.saved())
        self.assertEqual(self.site.requests, [])


class OtherPrimaryTests(Base):
    """Option (b): Andrew chose on (Sep 30). "Open Software Update" and "Continue" send what is
    queued and add no event of their own."""

    def test_option_b_is_on_by_default(self):
        self.assertIs(sc.FLUSH_ON_OTHER_PRIMARY, True)

    def test_open_software_update_and_continue_send_the_queue(self):
        for button in sc.OTHER_BUTTONS:
            with self.subTest(button=button):
                self.history.db.execute('DELETE FROM cache WHERE key=?', (sc.KEY,))
                self.history.db.commit()
                self.site = Site()
                counts = self.make()
                counts.record('app_first_launch')
                counts.action({'action': 'checks', 'failed': ['macos']})
                self.assertIsNone(counts.tick())  # nothing before the press
                counts.action({'action': 'press', 'button': button, 'on': True})
                self.assertEqual(counts.tick(), 204)
                self.assertEqual(
                    self.site.events(),
                    [
                        {'event': 'app_first_launch'},
                        {'event': 'setup_check_failed', 'reason': 'macos'},
                    ],
                )
                self.assertNotIn('setup_agreed', self.saved()['sent'])

    def test_after_the_update_the_passed_check_and_agree_follow(self):
        counts = self.make()
        counts.record('app_first_launch')
        counts.action({'action': 'checks', 'failed': ['macos']})
        counts.action({'action': 'press', 'button': 'update', 'on': True})
        counts.tick()
        # macOS 27 after the restart: the same screen, the checks pass, then Agree and set up.
        counts = self.make()
        counts.record('app_first_launch')  # sent already: never again
        counts.action({'action': 'checks', 'passed': True})
        counts.action({'action': 'press', 'button': 'agree-setup', 'on': True})
        counts.tick()
        self.assertEqual(
            self.site.events(), [{'event': 'setup_check_passed'}, {'event': 'setup_agreed'}]
        )

    def test_with_option_b_off_only_agree_sends(self):
        with mock.patch.object(sc, 'FLUSH_ON_OTHER_PRIMARY', False):
            counts = self.make()
            counts.record('app_first_launch')
            counts.action({'action': 'checks', 'failed': ['memory']})
            for button in sc.OTHER_BUTTONS:
                counts.action({'action': 'press', 'button': button, 'on': True})
                self.assertIsNone(counts.tick())
            self.assertEqual(self.site.requests, [])
            self.assertIs(self.saved()['released'], False)
            counts.action({'action': 'press', 'button': 'agree-setup', 'on': True})
            counts.tick()
            self.assertEqual(
                self.site.events(),
                [
                    {'event': 'app_first_launch'},
                    {'event': 'setup_check_failed', 'reason': 'memory'},
                    {'event': 'setup_agreed'},
                ],
            )


class ExistingInstallTests(Base):
    def test_a_mac_that_finished_setup_before_this_build_never_counts(self):
        for record in (
            {'completed': True, 'existingInstall': True, 'completedAt': 1_758_000_000},
            {'completed': True, 'existingInstall': False, 'completedAt': 1_758_000_000},
        ):
            with self.subTest(record=record):
                self.history.db.execute('DELETE FROM cache WHERE key=?', (sc.KEY,))
                self.history.db.commit()
                self.history.cache('setup-v1', record)
                counts = self.make()
                self.assertEqual(self.saved(), {'schema': 1, 'eligible': False})
                self.assertEqual(counts.view(), {'available': False, 'on': False})
                for event in ('app_first_launch', 'setup_finished', 'first_paid_job'):
                    self.assertFalse(counts.record(event))
                for data in (
                    {'action': 'set', 'on': True},
                    {'action': 'press', 'button': 'agree-setup', 'on': True},
                    {'action': 'checks', 'passed': True},
                ):
                    self.assertEqual(counts.action(data), {'available': False, 'on': False})
                self.assertIsNone(counts.tick())
                self.assertEqual(self.saved(), {'schema': 1, 'eligible': False})
                # Its loop thread has nothing to do and ends at once.
                done = threading.Event()
                counts.loop(SimpleNamespace(), done)
                self.assertEqual(self.site.requests, [])

    def test_a_new_install_stays_one_after_it_finishes_setup(self):
        counts = self.make()
        counts.action({'action': 'press', 'button': 'agree', 'on': True})
        self.finish_setup()
        again = self.make()  # the next launch: setup-v1 says completed now
        self.assertEqual(again.view(), {'available': True, 'on': True})
        self.assertTrue(again.record('setup_finished'))

    def test_a_state_that_cant_be_read_counts_nothing(self):
        for saved in (
            {'schema': 2},
            {'schema': 1, 'eligible': 'yes'},
            ['x'],
            {'schema': 1, 'eligible': True},
        ):
            with self.subTest(saved=saved):
                self.history.cache(sc.KEY, saved)
                counts = self.make()
                self.assertEqual(counts.view(), {'available': False, 'on': False})
                self.assertFalse(counts.record('app_first_launch'))
                self.assertEqual(self.saved(), saved)  # left as it was


class MarkerTests(Base):
    def released(self):
        counts = self.make()
        counts.action({'action': 'press', 'button': 'agree', 'on': True})
        return counts

    def test_each_count_is_sent_once_per_install_even_across_launches(self):
        counts = self.released()
        counts.record('app_first_launch')
        self.assertFalse(counts.record('app_first_launch'))  # already queued
        self.assertEqual(len(self.saved()['queue']), 1)
        counts.tick()
        self.assertFalse(counts.record('app_first_launch'))
        restarted = self.make()
        self.assertFalse(restarted.record('app_first_launch'))
        self.assertIsNone(restarted.tick())
        self.assertEqual(len(self.site.requests), 1)

    def test_a_failed_check_is_once_per_reason(self):
        counts = self.released()
        counts.action({'action': 'checks', 'failed': ['memory', 'macos']})
        counts.tick()
        counts.action({'action': 'checks', 'failed': ['memory']})
        self.assertIsNone(counts.tick())
        counts.action({'action': 'checks', 'failed': ['memory', 'disk']})
        counts.tick()
        self.assertEqual(self.site.events(), [{'event': 'setup_check_failed', 'reason': 'disk'}])
        self.assertEqual(
            self.saved()['sent'],
            ['setup_check_failed:disk', 'setup_check_failed:macos', 'setup_check_failed:memory'],
        )

    def test_checks_count_only_while_the_setup_screen_shows(self):
        counts = self.released()
        self.finish_setup()
        counts.action({'action': 'checks', 'passed': True})
        self.assertEqual(self.saved()['queue'], [])


class OffSwitchTests(Base):
    def test_turning_it_off_clears_the_queue_and_stops_everything(self):
        counts = self.make()
        counts.record('app_first_launch')
        counts.action({'action': 'press', 'button': 'agree-setup', 'on': True})
        self.finish_setup()
        counts.record('setup_finished')
        # More → Help, before the collector's thread sent anything.
        self.assertEqual(
            counts.action({'action': 'set', 'on': False}), {'available': True, 'on': False}
        )
        self.assertEqual(self.saved()['queue'], [])
        self.assertIsNone(self.saved()['retryAt'])
        self.assertFalse(counts.record('first_paid_job'))
        for _ in range(8):
            self.assertIsNone(counts.tick())
            self.wall += DAY
        self.assertEqual(self.site.requests, [])
        # On again later, from the Mac: only what happens from then on.
        counts.action({'action': 'set', 'on': True})
        counts.record('first_paid_job')
        counts.tick()
        self.assertEqual(self.site.events(), [{'event': 'first_paid_job'}])

    def test_on_in_more_after_setup_counts_from_then_on(self):
        counts = self.make()
        counts.action({'action': 'press', 'button': 'agree-setup', 'on': False})  # unticked
        self.finish_setup()
        counts.action({'action': 'set', 'on': True})
        self.assertIs(self.saved()['released'], True)
        counts.record('setup_finished')
        counts.tick()
        self.assertEqual(self.site.events(), [{'event': 'setup_finished'}])

    def test_ticking_the_box_again_on_the_setup_screen_still_waits_for_a_press(self):
        counts = self.make()
        counts.action({'action': 'set', 'on': False})
        counts.action({'action': 'set', 'on': True})
        counts.record('app_first_launch')
        self.assertIs(self.saved()['released'], False)
        self.assertIsNone(counts.tick())
        self.assertEqual(self.site.requests, [])

    def test_off_while_a_request_is_on_its_way(self):
        counts = self.make()
        counts.record('app_first_launch')
        counts.action({'action': 'press', 'button': 'agree', 'on': True})

        def site(url, body, headers, timeout):
            counts.action({'action': 'set', 'on': False})  # the person turns it off meanwhile
            return 204

        counts.transport = site
        self.assertEqual(counts.tick(), 204)
        self.assertEqual(self.saved()['sent'], ['app_first_launch'])  # the site counted it
        self.assertEqual(self.saved()['queue'], [])
        self.assertIs(self.saved()['on'], False)

    def test_the_phone_may_only_turn_it_off(self):
        counts = self.make()
        with self.assertRaises(PermissionError):
            counts.action({'action': 'set', 'on': True}, remote=True)
        for data in (
            {'action': 'press', 'button': 'agree', 'on': True},
            {'action': 'checks', 'passed': True},
        ):
            with self.assertRaises(PermissionError):
                counts.action(data, remote=True)
        self.assertEqual(counts.action({'action': 'set', 'on': False}, remote=True)['on'], False)


class PayloadTests(Base):
    def test_the_body_is_exactly_the_contract(self):
        counts = self.make()
        for event in ('app_first_launch', 'setup_finished', 'first_paid_job'):
            counts.record(event)
        counts.action({'action': 'checks', 'failed': ['chip', 'memory', 'macos', 'disk']})
        counts.action({'action': 'checks', 'passed': True})
        counts.action({'action': 'press', 'button': 'agree-setup', 'on': True})
        counts.tick()
        counts.tick()
        self.assertEqual(len(self.site.requests), 2)  # 9 counts: 8, then 1
        seen = []
        for request in self.site.requests:
            self.assertEqual(request['url'], 'https://bloomformac.com/api/setup-counts/v1')
            self.assertEqual(request['headers'], {'Content-Type': 'application/json'})
            self.assertEqual(request['timeout'], 10)
            self.assertLessEqual(len(request['raw']), 4096)
            body = request['body']
            self.assertEqual(list(body), ['version', 'events'])
            self.assertEqual(body['version'], '1.36.65')
            self.assertTrue(1 <= len(body['events']) <= 8)
            for item in body['events']:
                self.assertIn(item['event'], sc.EVENTS)
                if item['event'] == 'setup_check_failed':
                    self.assertEqual(set(item), {'event', 'reason'})
                    self.assertIn(item['reason'], sc.REASONS)
                else:
                    self.assertEqual(set(item), {'event'})
                seen.append(sc.item_key(item))
        self.assertEqual(len(seen), len(set(seen)))  # no count twice
        self.assertEqual(set(seen), sc.KEYS)
        self.assertEqual(len(self.site.requests[0]['body']['events']), 8)

    def test_payload_refuses_anything_outside_the_contract(self):
        ok = [{'event': 'app_first_launch'}]
        self.assertEqual(
            json.loads(sc.payload('1.36.65', ok)), {'version': '1.36.65', 'events': ok}
        )
        for version, events in (
            ('1.36.65', []),
            ('1.36.65', [{'event': 'app_first_launch'}] * 2),
            ('1.36.65', [{'event': 'setup_check_failed', 'reason': r} for r in sc.REASONS] * 3),
            ('1.36.65', [{'event': 'app_first_launch', 'reason': 'memory'}]),
            ('1.36.65', [{'event': 'setup_check_failed'}]),
            ('1.36.65', [{'event': 'setup_check_failed', 'reason': 'gpu'}]),
            ('1.36.65', [{'event': 'download_started'}]),
            ('1.36.65', ['app_first_launch']),
            ('development', ok),
            ('1.36', ok),
            (None, ok),
        ):
            with self.subTest(version=version, events=events):
                with self.assertRaises(ValueError):
                    sc.payload(version, events)
        nine = [{'event': e} for e in sc.EVENTS if e != 'setup_check_failed'] + [
            {'event': 'setup_check_failed', 'reason': r} for r in sc.REASONS
        ]
        self.assertEqual(len(nine), 9)
        with self.assertRaises(ValueError):
            sc.payload('1.36.65', nine)
        self.assertEqual(len(json.loads(sc.payload('1.36.65', nine[:8]))['events']), 8)

    def test_the_version_is_the_apps_own_and_a_run_from_source_sends_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            contents = Path(folder) / 'Contents'
            resources = contents / 'Resources'
            resources.mkdir(parents=True)
            self.assertIsNone(sc.app_version(resources))
            import plistlib

            (contents / 'Info.plist').write_bytes(
                plistlib.dumps({'CFBundleShortVersionString': '1.36.65', 'CFBundleVersion': '99'})
            )
            self.assertEqual(sc.app_version(resources), '1.36.65')
            (contents / 'Info.plist').write_bytes(
                plistlib.dumps({'CFBundleShortVersionString': '1.36.65 (beta)'})
            )
            self.assertIsNone(sc.app_version(resources))
        counts = self.make(version=None)
        counts.record('app_first_launch')
        counts.action({'action': 'press', 'button': 'agree', 'on': True})
        self.assertIsNone(counts.tick())
        self.assertEqual(self.site.requests, [])

    def test_strict_actions(self):
        counts = self.make()
        for data in (
            {},
            None,
            [],
            {'action': 'set'},
            {'action': 'set', 'on': 'yes'},
            {'action': 'set', 'on': True, 'x': 1},
            {'action': 'press', 'button': 'agree', 'on': 1},
            {'action': 'press', 'button': 'download', 'on': True},
            {'action': 'press', 'button': 'agree'},
            {'action': 'checks'},
            {'action': 'checks', 'passed': False},
            {'action': 'checks', 'failed': []},
            {'action': 'checks', 'failed': ['memory', 'memory']},
            {'action': 'checks', 'failed': ['gpu']},
            {'action': 'checks', 'failed': [['memory']]},
            {'action': 'checks', 'passed': True, 'failed': ['memory']},
            {'action': 'record', 'event': 'first_paid_job'},
        ):
            with self.subTest(data=data):
                with self.assertRaises(ValueError):
                    counts.action(data)
        with self.assertRaises(ValueError):
            counts.record('download_started')
        self.assertEqual(self.saved()['queue'], [])


class AnswerTests(Base):
    def queued(self, *answers):
        self.site = Site(*answers)
        counts = self.make()
        counts.record('app_first_launch')
        counts.action({'action': 'checks', 'failed': ['memory']})
        counts.action({'action': 'press', 'button': 'agree', 'on': True})
        return counts

    def test_204_and_any_2xx_count(self):
        for status in (204, 200):
            with self.subTest(status=status):
                self.history.db.execute('DELETE FROM cache WHERE key=?', (sc.KEY,))
                self.history.db.commit()
                counts = self.queued(status)
                self.assertEqual(counts.tick(), status)
                self.assertEqual(
                    self.saved()['sent'], ['app_first_launch', 'setup_check_failed:memory']
                )
                self.assertEqual(self.saved()['queue'], [])
                self.assertIsNone(self.saved()['retryAt'])

    def test_400_drops_them_for_good(self):
        for status in (400, 403, 413, 422):
            with self.subTest(status=status):
                self.history.db.execute('DELETE FROM cache WHERE key=?', (sc.KEY,))
                self.history.db.commit()
                counts = self.queued(status)
                self.assertEqual(counts.tick(), status)
                self.assertEqual(self.saved()['queue'], [])
                self.assertEqual(
                    self.saved()['dropped'], ['app_first_launch', 'setup_check_failed:memory']
                )
                self.assertEqual(self.saved()['sent'], [])
                self.assertFalse(counts.record('app_first_launch'))  # never queued again
                self.wall += 2 * DAY
                self.assertIsNone(counts.tick())
                self.assertEqual(len(self.site.requests), 1)

    def test_404_429_5xx_and_no_answer_wait_a_day(self):
        for answer in (
            404,
            408,
            429,
            500,
            503,
            302,
            urllib.error.URLError('offline'),
            TimeoutError(),
        ):
            with self.subTest(answer=answer):
                self.history.db.execute('DELETE FROM cache WHERE key=?', (sc.KEY,))
                self.history.db.commit()
                self.wall = T0
                counts = self.queued(answer, 204)
                self.assertEqual(counts.tick(), answer if isinstance(answer, int) else None)
                self.assertEqual(len(self.saved()['queue']), 2)
                self.assertEqual(self.saved()['retryAt'], T0 + DAY)
                self.assertTrue(all(i['firstTry'] == T0 for i in self.saved()['queue']))
                # A new count, a press, a relaunch: still at most one try a day.
                counts.record('setup_agreed')
                counts.action({'action': 'press', 'button': 'agree', 'on': True})
                self.wall = T0 + DAY - 1
                self.assertIsNone(counts.tick())
                self.assertIsNone(self.make().tick())
                self.assertEqual(len(self.site.requests), 1)
                self.wall = T0 + DAY
                self.assertEqual(counts.tick(), 204)
                self.assertEqual(len(self.site.requests), 2)
                self.assertEqual(
                    self.site.events(),
                    [
                        {'event': 'app_first_launch'},
                        {'event': 'setup_check_failed', 'reason': 'memory'},
                        {'event': 'setup_agreed'},
                    ],
                )
                self.assertEqual(self.saved()['queue'], [])

    def test_once_a_day_for_a_week_then_dropped(self):
        counts = self.queued(*([404] * 20))
        tries = 0
        for day in range(10):
            self.wall = T0 + day * DAY
            if counts.tick() is not None:
                tries += 1
        self.assertEqual(tries, 7)  # days 0 to 6
        self.assertEqual(len(self.site.requests), 7)
        self.assertEqual(self.saved()['queue'], [])
        self.assertEqual(self.saved()['dropped'], ['app_first_launch', 'setup_check_failed:memory'])
        self.assertIsNone(self.saved()['retryAt'])
        self.assertFalse(counts.record('app_first_launch'))
        # A later count has its own week.
        counts.record('setup_agreed')
        self.site.answers = [204]
        counts.tick()
        self.assertEqual(self.site.events(), [{'event': 'setup_agreed'}])

    def test_a_clock_set_back_waits_at_most_a_day(self):
        counts = self.queued(500, 204)
        counts.tick()
        self.wall = T0 - 30 * DAY
        self.assertIsNone(counts.tick())
        self.assertEqual(self.saved()['retryAt'], self.wall + DAY)
        self.wall += DAY
        self.assertEqual(counts.tick(), 204)


class TransportTests(Base):
    def test_one_fixed_address_and_size(self):
        for url, body in (
            ('https://example.com/api/setup-counts/v1', b'{}'),
            ('http://bloomformac.com/api/setup-counts/v1', b'{}'),
            (sc.ENDPOINT, b'x' * 4097),
            (sc.ENDPOINT, '{}'),
        ):
            with self.assertRaises(ValueError):
                sc._transport(url, body, {}, 10)

    def test_one_post_without_proxy_or_redirects_and_only_the_status_read(self):
        calls = []

        class Response:
            status = 204

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, *args):
                raise AssertionError('the answer body is never read')

        class Opener:
            def __init__(self, handlers):
                self.handlers = handlers

            def open(self, request, timeout=None):
                calls.append((self.handlers, request, timeout))
                return Response()

        with mock.patch.object(urllib.request, 'build_opener', lambda *h: Opener(h)):
            body = sc.payload('1.36.65', [{'event': 'app_first_launch'}])
            self.assertEqual(
                sc._transport(sc.ENDPOINT, body, {'Content-Type': 'application/json'}, 10), 204
            )
        handlers, request, timeout = calls[0]
        self.assertEqual(timeout, 10)
        self.assertEqual(request.get_method(), 'POST')
        self.assertEqual(request.full_url, sc.ENDPOINT)
        self.assertEqual(request.data, body)
        self.assertEqual(
            {k.lower(): v for k, v in request.header_items()},
            {'content-type': 'application/json', 'user-agent': 'BloomSetupCounts/1.0'},
        )
        proxy = next(h for h in handlers if isinstance(h, urllib.request.ProxyHandler))
        self.assertEqual(proxy.proxies, {})
        self.assertTrue(any(isinstance(h, sc._NoRedirect) for h in handlers))

        class Refusing(Opener):
            def open(self, request, timeout=None):
                raise urllib.error.HTTPError(request.full_url, 429, 'busy', {}, io.BytesIO(b''))

        with mock.patch.object(urllib.request, 'build_opener', lambda *h: Refusing(h)):
            self.assertEqual(sc._transport(sc.ENDPOINT, body, {}, 10), 429)


class ObserveTests(Base):
    """setup_finished when BloomGauge's own setup steps complete (never waiting for Darkbloom's
    approval or a first serve), first_paid_job at this Mac's first paid job after setup."""

    def setUp(self):
        super().setUp()
        self.store = OptimizerStore(self.history)
        self.store.identity('this-mac', 'provider-1')
        self.store.identity('other-mac', 'provider-9')
        self.own_done, self.served, self.signed_in = False, False, False
        self.c = SimpleNamespace(
            history=self.history,
            account='acct',
            lock=threading.RLock(),
            snapshot={'provider': {'online': False, 'model': None}},
            darkbloom_setup=SimpleNamespace(own_steps_done=lambda: self.own_done),
            darkbloom_card=SimpleNamespace(
                served=lambda: self.served, signed_in=lambda: self.signed_in
            ),
            optimizer=SimpleNamespace(
                lock=threading.RLock(),
                live={'account': 'acct', 'device': 'this-mac'},
                store=self.store,
            ),
        )
        self.serial = 0

    def credit(self, at, provider='provider-1', model='gemma', micro_usd=1200):
        self.serial += 1
        with self.history.lock:
            self.history.db.execute(
                'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                ('acct', self.serial, provider, at, model, micro_usd, 10),
            )
            self.history.db.commit()

    def queue(self):
        return [sc.item_key(i) for i in self.saved()['queue']]

    def test_setup_finished_with_bloomgauges_own_last_step_not_approval_or_serving(self):
        counts = self.make()
        self.own_done = True
        counts.observe(self.c)
        self.assertEqual(self.queue(), [])  # still at the setup screen
        self.finish_setup()
        self.own_done = False
        self.served = True  # approved and serving alone isn't BloomGauge's step
        counts.observe(self.c)
        self.assertEqual(self.queue(), [])  # Getting ready still working
        self.own_done, self.served = True, False  # started; not approved, not serving yet
        counts.observe(self.c)
        self.assertEqual(self.queue(), ['setup_finished'])

    def test_with_darkbloom_already_running_setup_finishes_at_the_press(self):
        counts = self.make()
        self.c.snapshot = {'provider': {'online': True, 'model': 'gemma'}}
        self.signed_in = True
        counts.observe(self.c)
        self.assertEqual(self.queue(), [])  # before "Agree and open dashboard"
        self.finish_setup()
        for provider, signed_in in (
            ({'online': True, 'model': 'gemma'}, False),  # running, not signed in
            ({'online': True, 'model': None}, True),  # no model
            ({'online': False, 'model': 'gemma'}, True),  # not running
        ):
            self.c.snapshot, self.signed_in = {'provider': provider}, signed_in
            counts.observe(self.c)
            self.assertEqual(self.queue(), [])
        self.c.snapshot, self.signed_in = {'provider': {'online': True, 'model': 'gemma'}}, True
        counts.observe(self.c)
        self.assertEqual(self.queue(), ['setup_finished'])

    def test_first_paid_job_is_this_macs_paid_work_after_setup(self):
        counts = self.make()  # a new install...
        self.finish_setup(at=T0)  # ...that finished setup
        self.credit(T0 - 60)  # before setup finished
        self.credit(T0 + 60, model='base_reward')  # account-wide, not this Mac's job
        self.credit(T0 + 60, provider='provider-9')  # another Mac
        self.credit(T0 + 60, micro_usd=0)
        with mock.patch('time.monotonic', return_value=1000.0):
            counts.observe(self.c)
        self.assertEqual(self.queue(), [])
        self.credit(T0 + 120)
        with mock.patch('time.monotonic', return_value=1000.0 + sc.PAID_RECHECK_SECONDS - 1):
            counts.observe(self.c)
        self.assertEqual(self.queue(), [])  # looked again at most every ten minutes
        with mock.patch('time.monotonic', return_value=1000.0 + sc.PAID_RECHECK_SECONDS):
            counts.observe(self.c)
        self.assertEqual(self.queue(), ['first_paid_job'])

    def test_nothing_without_this_macs_identity_or_with_counts_off(self):
        counts = self.make()
        self.finish_setup(at=T0)
        self.credit(T0 + 60)
        self.own_done = True
        self.c.optimizer.live = None
        counts.observe(self.c)
        self.assertEqual(self.queue(), ['setup_finished'])
        counts.action({'action': 'set', 'on': False})
        self.c.optimizer.live = {'account': 'acct', 'device': 'this-mac'}
        counts.paid_checked = None
        counts.observe(self.c)
        self.assertEqual(self.queue(), [])


class SetupFinishedInAppTests(test_darkbloom_setup.Harness):
    """In-app setup with the fake Darkbloom (no network, no real ~/.darkbloom): setup_finished
    is counted once `darkbloom start` succeeded, while Darkbloom hasn't approved this Mac."""

    def test_counted_at_start_before_darkbloom_approves(self):
        self.make('not-installed')
        self.mac.approve_on_start = False  # Darkbloom approves this Mac later
        self.history.cache('setup-v1', dict(NEW))
        counts = sc.SetupCounts(self.history, transport=Site(), version='1.36.65')
        counts.action({'action': 'press', 'button': 'agree-setup', 'on': True})
        self.history.cache(
            'setup-v1', {'completed': True, 'existingInstall': False, 'completedAt': time.time()}
        )
        collector = SimpleNamespace(
            darkbloom_setup=self.setup,
            lock=threading.RLock(),
            snapshot={'provider': {}},
            darkbloom_card=SimpleNamespace(signed_in=lambda: False, served=lambda: False),
            account='',
            optimizer=SimpleNamespace(lock=threading.RLock(), live=None, store=None),
        )

        def queued():
            return [sc.item_key(i) for i in self.history.cache(sc.KEY)['queue']]

        self.settle()
        self.assertFalse(self.setup.own_steps_done())
        counts.observe(collector)
        self.assertEqual(queued(), ['setup_agreed'])
        self.agree(model=test_darkbloom_setup.GEMMA)
        deadline = time.monotonic() + 15
        while self.setup.state()['phase'] != 'waiting-approval':
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        steps = {s['id']: s['status'] for s in self.setup.state()['steps']}
        self.assertEqual(
            [steps[k] for k in ('install', 'signin', 'download', 'start')], ['done'] * 4
        )
        self.assertEqual(steps['approval'], 'waiting')
        self.assertTrue(self.setup.own_steps_done())
        counts.observe(collector)
        self.assertEqual(queued(), ['setup_agreed', 'setup_finished'])
        self.mac.write_state(test_darkbloom_setup.GEMMA, approved=True)
        self.assertEqual(self.finish()['phase'], 'done')
        self.assertTrue(self.setup.own_steps_done())

    def test_a_failed_step_is_not_finished(self):
        self.make('not-installed')
        self.mac.start_fail = 'Error: could not start'
        self.settle()
        self.agree(model=test_darkbloom_setup.GEMMA)
        view = self.finish()
        self.assertEqual(view['phase'], 'failed')
        self.assertFalse(self.setup.own_steps_done())


class CollectorRouteTests(test_remote.RemoteHTTPBase):
    """The collector's routes on a new install (a fresh history): GET /api/setup queues the
    first launch, the setup screen's box and buttons, More's switch, the phone and the
    preview. No route ever sends: only the collector's own thread does."""

    def setUp(self):
        super().setUp()
        self.c = self.local.RequestHandlerClass.collector
        self.site = mock.Mock(side_effect=AssertionError('a route sent setup counts'))
        self.c.setup_counts.transport = self.site
        self.write = {'Content-Type': 'application/json', 'X-Bloom-Action': 'setup-counts'}

    def tearDown(self):
        self.local.RequestHandlerClass.session_token = ''
        self.local.RequestHandlerClass.setup_preview = False
        self.c.close()
        super().tearDown()
        self.c.history.close()

    def get(self, server, path, headers=None):
        with self.read(server, path, headers) as response:
            return json.load(response)

    def post(self, data, server=None, headers=None):
        server = server or self.local
        headers = {**self.write, **(headers or {})}
        with self.read(server, '/api/setup-counts', headers, json.dumps(data).encode()) as r:
            return json.load(r)

    def queue(self):
        return [sc.item_key(i) for i in self.c.history.cache(sc.KEY)['queue']]

    def test_the_setup_screen_queues_and_its_press_releases_without_sending_in_the_request(self):
        self.assertEqual(self.get(self.local, '/api/setup-counts'), {'available': True, 'on': True})
        self.assertIs(self.get(self.local, '/api/setup')['completed'], False)
        self.get(self.local, '/api/setup')  # polled every 5 s: still one
        self.assertEqual(self.queue(), ['app_first_launch'])
        self.assertEqual(
            self.post({'action': 'checks', 'failed': ['memory']}), {'available': True, 'on': True}
        )
        self.post({'action': 'press', 'button': 'continue', 'on': True})
        self.assertEqual(self.queue(), ['app_first_launch', 'setup_check_failed:memory'])
        self.assertTrue(self.c.history.cache(sc.KEY)['released'])
        self.site.assert_not_called()
        # The collector's thread sends it.
        self.c.setup_counts.transport = Site()
        self.c.setup_counts.version = '1.36.65'
        self.assertEqual(self.c.setup_counts.tick(), 204)
        self.assertEqual(self.c.setup_counts.transport.events(), [
            {'event': 'app_first_launch'},
            {'event': 'setup_check_failed', 'reason': 'memory'},
        ])

    def test_the_phone_and_a_finished_setup_add_no_first_launch(self):
        self.get(self.phone, '/api/setup', self.headers)
        self.assertEqual(self.queue(), [])
        self.c.setup.complete({'action': 'complete', 'understood': True})
        self.get(self.local, '/api/setup')
        self.assertEqual(self.queue(), [])

    def test_changes_need_the_session_cookie_and_their_own_action_header(self):
        handler = self.local.RequestHandlerClass
        handler.session_token = TOKEN
        cookie = {'Cookie': 'bloom_session=' + TOKEN}
        off = json.dumps({'action': 'set', 'on': False}).encode()
        self.denied(self.local, '/api/setup-counts', self.write, off)
        self.denied(
            self.local, '/api/setup-counts', {'Content-Type': 'application/json', **cookie}, off
        )
        self.denied(
            self.local,
            '/api/setup-counts',
            {**self.write, 'X-Bloom-Action': 'support', **cookie},
            off,
        )
        for bad in (
            b'{"action":"set"}',
            b'[]',
            b'{',
            b'{"action":"set","on":false,"x":"' + b'1' * 256 + b'"}',
        ):
            with self.assertRaises(urllib.error.HTTPError) as invalid:
                self.read(self.local, '/api/setup-counts', {**self.write, **cookie}, bad)
            self.assertEqual(invalid.exception.code, 400)
        self.assertTrue(self.get(self.local, '/api/setup-counts')['on'])
        self.assertEqual(
            self.post({'action': 'set', 'on': False}, headers=cookie),
            {'available': True, 'on': False},
        )

    def test_the_phone_can_turn_it_off_but_not_on(self):
        phone = {**self.headers, 'Origin': 'https://' + self.headers['Host']}
        self.assertEqual(
            self.get(self.phone, '/api/setup-counts', self.headers),
            {'available': True, 'on': True},
        )
        off = b'{"action":"set","on":false}'
        self.denied(self.phone, '/api/setup-counts', {**self.headers, **self.write}, off)
        self.assertEqual(self.post({'action': 'set', 'on': False}, self.phone, phone)['on'], False)
        with self.assertRaises(urllib.error.HTTPError) as refused:
            self.post({'action': 'set', 'on': True}, self.phone, phone)
        self.assertEqual(refused.exception.code, 403)
        self.assertEqual(json.load(refused.exception)['status'], 'mac_only')
        self.assertIs(self.get(self.local, '/api/setup-counts')['on'], False)

    def test_the_collectors_thread_sends_right_after_the_press(self):
        site = Site()
        self.c.setup_counts.transport = site
        self.c.setup_counts.version = '1.36.65'
        stop = threading.Event()
        thread = threading.Thread(target=self.c.setup_counts.loop, args=(self.c, stop), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.c.setup_counts.wake.set)
        self.addCleanup(stop.set)
        self.get(self.local, '/api/setup')
        self.post({'action': 'checks', 'passed': True})
        self.assertEqual(site.requests, [])  # nothing before the press
        self.post({'action': 'press', 'button': 'agree-setup', 'on': True})
        for _ in range(500):
            if site.requests:
                break
            threading.Event().wait(0.01)
        self.assertEqual(
            site.events(),
            [
                {'event': 'app_first_launch'},
                {'event': 'setup_check_passed'},
                {'event': 'setup_agreed'},
            ],
        )

    def test_the_preview_collector_keeps_nothing(self):
        from collector import Collector

        preview = Collector(self.root, discovery_enabled=False, support_network_enabled=False)
        try:
            self.assertEqual(preview.setup_counts.view(), {'available': False, 'on': False})
            self.assertFalse(preview.setup_counts.network_enabled)
            self.assertIsNone(preview.history.cache(sc.KEY))
        finally:
            preview.close()
            preview.history.close()

    def test_the_setup_preview_shows_the_line_and_keeps_nothing(self):
        handler = self.local.RequestHandlerClass
        handler.setup_preview = True
        self.c.history.db.execute('DELETE FROM cache WHERE key=?', (sc.KEY,))
        self.c.history.db.commit()
        self.assertEqual(self.get(self.local, '/api/setup-counts'), {'available': True, 'on': True})
        self.assertIs(self.get(self.local, '/api/setup')['preview'], True)
        press = b'{"action":"press","button":"agree","on":true}'
        self.denied(self.local, '/api/setup-counts', self.write, press)
        self.assertIsNone(self.c.history.cache(sc.KEY))


if __name__ == '__main__':
    unittest.main()
