"""Anonymous feature counts (feature_counts.py): the allow-list (the same as the page's), the
payload contract and its size, the daily cap, US Central days, one report a day, answers and
the retry budget, consent (a new install's Agree, usage sharing for an updated install, the
switch, whose off always wins; the old build's card answers ignored), the file, the phone, and
the collector's routes and thread. Temporary folders only. Nothing reaches the network: every
test sends through a stub, and urllib's opener fails the test if anything tries the real one."""

from datetime import datetime, timedelta
import io
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

import feature_counts as fc
import activity_sharing
import one_time_cards
import site_post
import test_remote
import test_usage_http

ROOT = Path(__file__).resolve().parent.parent
CT = ZoneInfo('America/Chicago')
T0 = datetime(2026, 10, 2, 9, tzinfo=CT).timestamp()  # Fri Oct 2, 09:00 Central
DAY = 86400
TOKEN = 'a' * 36 + '-' + 'b' * 36


def at(*args):
    return datetime(*args, tzinfo=CT).timestamp()


def no_network(*args, **kwargs):
    raise AssertionError('feature counts tried the real network')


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

    def counts(self, n=-1):
        return self.requests[n]['body']['counts']


class Base(unittest.TestCase):
    def setUp(self):
        guard = mock.patch.object(urllib.request, 'build_opener', no_network)
        guard.start()
        self.addCleanup(guard.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.wall = T0
        self.site = Site()
        self.sharing = False  # optional usage sharing (its saved consent, enabled)

    def make(self, **kwargs):
        options = {
            'sharing': lambda: self.sharing,
            'transport': self.site,
            'now': lambda: self.wall,
            'version': '1.36.69',
        }
        options.update(kwargs)
        return fc.FeatureCounts(self.folder, **options)

    def seen(self, **kwargs):
        """Counting: a new install that agreed on the setup screen."""
        counts = self.make(**kwargs)
        counts.agree()
        return counts

    def saved(self):
        return json.loads((self.folder / fc.FILE).read_text())

    def next_day(self, hours=1):
        """Shortly after the next Central midnight."""
        day = datetime.fromtimestamp(self.wall, CT).date() + timedelta(days=1)
        self.wall = datetime(day.year, day.month, day.day, hours, tzinfo=CT).timestamp()


class AllowListTests(unittest.TestCase):
    def test_the_same_names_as_the_page_in_the_same_order(self):
        source = (ROOT / 'lib' / 'feature-events.ts').read_text()
        screens = re.findall(r"^\s+[\w'-]+: '(screen\.[a-z0-9_.]+)',$", source, re.M)
        actions = re.findall(r"^\s+'(action\.[a-z0-9_]+)',$", source, re.M)
        block = source[source.index('export const featureTasks') :]
        tasks = re.findall(r"^\s+'([a-z_]+)',$", block[: block.index('] as const')], re.M)
        steps = re.search(r"stepBuckets = \[([^\]]+)\]", source).group(1)
        self.assertEqual(fc.SCREENS, tuple(screens))
        self.assertEqual(fc.ACTIONS, tuple(actions))
        self.assertEqual(fc.TASKS, tuple(tasks))
        self.assertEqual(fc.STEPS, tuple(re.findall(r"'([^']+)'", steps)))
        self.assertEqual(len(fc.EVENTS), 20 + 23 + 6 * 6)  # 19 screens + the Advanced row

    def test_every_name_has_the_contracts_shape(self):
        self.assertEqual(len(set(fc.EVENTS)), len(fc.EVENTS))
        for name in fc.EVENTS:
            self.assertTrue(fc.NAME.fullmatch(name), name)
            self.assertLessEqual(len(name), 64, name)
        for task in fc.TASKS:
            self.assertEqual(
                [e for e in fc.EVENTS if e.startswith('task.%s.' % task)],
                [
                    'task.%s.%s' % (task, s)
                    for s in ('start', 'done', 'steps_1', 'steps_2', 'steps_3_4', 'steps_5_plus')
                ],
            )


class PayloadTests(Base):
    def test_the_body_is_exactly_the_contract(self):
        body = fc.payload(
            '1.36.69',
            {
                'task.switch_model.start': 2,
                'screen.earnings.overview': 12,
                'action.model_switch': 1,
                'task.switch_model.done': 1,
                'task.switch_model.steps_3_4': 1,
            },
        )
        self.assertEqual(
            body,
            b'{"version":"1.36.69","counts":{"action.model_switch":1,'
            b'"screen.earnings.overview":12,"task.switch_model.done":1,'
            b'"task.switch_model.start":2,"task.switch_model.steps_3_4":1}}',
        )
        self.assertEqual(set(json.loads(body)), {'version', 'counts'})

    def test_every_name_at_the_cap_fits_in_4_kb(self):
        body = fc.payload('999.999.9999', {name: 50 for name in fc.EVENTS})
        self.assertLessEqual(len(body), fc.MAX_BODY)
        self.assertEqual(len(json.loads(body)['counts']), len(fc.EVENTS))

    def test_only_known_names_and_counts_1_to_50(self):
        body = json.loads(
            fc.payload(
                '1.36.69',
                {
                    'screen.more': 70,
                    'screen.more.guide': 0,
                    'screen.secret': 3,
                    'action.model_switch': True,
                    'action.manager_on': 2.0,
                    'action.manager_off': 1,
                },
            )
        )
        self.assertEqual(body['counts'], {'screen.more': 50, 'action.manager_off': 1})

    def test_too_large_leaves_out_the_smallest_counts(self):
        counts = {name: 50 for name in fc.EVENTS[:20]}
        counts['screen.more.guide'] = 1
        with mock.patch.object(fc, 'MAX_BODY', 200):
            body = fc.payload('1.36.69', counts)
        self.assertLessEqual(len(body), 200)
        self.assertNotIn('screen.more.guide', json.loads(body)['counts'])

    def test_payload_refuses_a_bad_version_or_nothing_to_send(self):
        for version in (None, '', '1.36', '1.36.69 (beta)', 'v1.36.69'):
            with self.assertRaises(ValueError):
                fc.payload(version, {'screen.more': 1})
        for counts in ({}, None, {'screen.unknown': 1}, {'screen.more': 0}):
            with self.assertRaises(ValueError):
                fc.payload('1.36.69', counts)


OFF = {'available': True, 'on': False, 'counting': False}
ON = {'available': True, 'on': True, 'counting': True}
# The first beta 50 build's file (0ec7108) on Andrew's Mac: the card shown and kept on, a tally
# and a report waiting.
OLD_BUILD = {
    'schema': 1,
    'on': True,
    'noticed': True,
    'cardClosed': True,
    'day': '2026-10-02',
    'today': {'screen.more': 5},
    'report': {'day': '2026-10-01', 'counts': {'screen.macs': 2}, 'firstTry': None},
    'retryAt': None,
    'sentOn': None,
}


class ConsentTests(Base):
    def test_an_updated_install_without_usage_sharing_counts_and_sends_nothing(self):
        counts = self.make()
        self.assertEqual(counts.view(), OFF)
        counts.record({'screen.earnings.overview': 3})
        self.assertFalse((self.folder / fc.FILE).exists())  # nothing kept
        self.next_day()
        self.assertIsNone(counts.tick())
        self.assertEqual(self.site.requests, [])

    def test_a_new_installs_agree_on_the_setup_screen_turns_it_on(self):
        counts = self.make()
        self.assertEqual(counts.agree(), ON)
        counts.record({'screen.earnings.overview': 3})
        self.assertEqual(self.saved()['choice'], 'on')
        self.assertEqual(self.saved()['today'], {'screen.earnings.overview': 3})
        self.assertTrue(self.make().counting())  # after a relaunch too
        self.next_day()
        self.assertEqual(counts.tick(), 204)
        self.assertEqual(self.site.counts(), {'screen.earnings.overview': 3})

    def test_usage_sharing_on_counts_and_turned_off_deletes_what_isnt_sent(self):
        self.sharing = True
        counts = self.make()
        self.assertEqual(counts.view(), ON)
        counts.record({'screen.more': 1})
        self.next_day()
        self.site = counts.transport = Site(503)
        self.assertEqual(counts.tick(), 503)  # a report waiting
        counts.record({'screen.macs': 1})
        self.sharing = False  # More → Help → About: Turn off & delete reports
        self.assertEqual(counts.sync(), OFF)
        self.assertFalse((self.folder / fc.FILE).exists())
        self.assertEqual(counts.state, fc.fresh())
        self.wall += 2 * fc.site_post.RETRY_SECONDS
        self.assertIsNone(counts.tick())
        self.assertEqual(len(self.site.requests), 1)

    def test_usage_sharing_turned_on_starts_counting_from_then_on(self):
        counts = self.make()
        counts.record({'screen.more': 1})
        self.sharing = True
        counts.record({'screen.macs': 1})
        self.assertEqual(self.saved()['today'], {'screen.macs': 1})
        self.assertIsNone(self.saved()['choice'])  # usage sharing's, not a choice of its own

    def test_a_batch_or_tick_while_off_deletes_what_is_kept(self):
        self.sharing = True
        counts = self.make()
        counts.record({'screen.more': 1})
        self.sharing = False  # turned off elsewhere, without sync
        counts.record({'screen.macs': 1})
        self.assertFalse((self.folder / fc.FILE).exists())
        self.sharing = True
        counts.record({'screen.macs': 1})
        self.sharing = False
        self.assertIsNone(counts.tick())
        self.assertFalse((self.folder / fc.FILE).exists())

    def test_an_explicit_off_beats_usage_sharing_and_setup(self):
        self.sharing = True
        counts = self.make()
        counts.record({'screen.more': 1})
        self.assertEqual(counts.set_on(False), OFF)
        self.assertEqual(self.saved(), fc.fresh('off'))
        counts.record({'screen.more': 1})  # ignored
        self.assertEqual(counts.agree(), OFF)
        self.assertEqual(self.make().view(), OFF)  # after a relaunch too
        self.next_day()
        self.assertIsNone(counts.tick())
        self.assertEqual(self.site.requests, [])

    def test_the_switch_on_counts_without_usage_sharing(self):
        counts = self.make()
        self.assertEqual(counts.set_on(True), ON)
        counts.record({'screen.more': 1})
        self.assertEqual(self.saved()['today'], {'screen.more': 1})
        self.assertEqual(self.saved()['choice'], 'on')

    def test_the_old_builds_card_and_switch_answers_are_ignored(self):
        (self.folder / fc.FILE).write_text(json.dumps(OLD_BUILD))
        counts = self.make()  # Andrew's Mac, usage sharing off
        self.assertEqual(counts.view(), OFF)
        counts.record({'screen.more': 1})
        self.assertFalse((self.folder / fc.FILE).exists())  # its tally and report deleted
        self.next_day()
        self.assertIsNone(counts.tick())
        self.assertEqual(self.site.requests, [])
        # With usage sharing on it counts, but the old tally and report are never sent.
        (self.folder / fc.FILE).write_text(json.dumps(OLD_BUILD))
        self.sharing = True
        self.wall = T0
        counts = self.make()
        self.assertEqual(counts.view(), ON)
        counts.record({'action.model_switch': 1})
        self.assertEqual(self.saved()['schema'], 2)
        self.next_day()
        self.assertEqual(counts.tick(), 204)
        self.assertEqual(self.site.counts(), {'action.model_switch': 1})
        # Its "off" is kept, over usage sharing too.
        (self.folder / fc.FILE).write_text(json.dumps({**OLD_BUILD, 'on': False}))
        self.assertEqual(self.make().view(), OFF)

    def test_the_setup_preview_keeps_and_sends_nothing(self):
        self.sharing = True
        counts = self.make(enabled=False)
        self.assertEqual(
            counts.view(), {'available': False, 'on': False, 'counting': False}
        )
        for change in (counts.agree, lambda: counts.set_on(True)):
            change()
        counts.record({'screen.more': 1})
        self.assertIsNone(counts.tick())
        self.assertFalse((self.folder / fc.FILE).exists())
        stop = threading.Event()
        counts.loop(stop)  # returns at once
        self.assertEqual(self.site.requests, [])

    def test_a_failing_usage_sharing_check_is_off(self):
        def broken():
            raise RuntimeError('reporter unavailable')

        counts = self.make(sharing=broken)
        self.assertEqual(counts.view(), OFF)
        self.assertEqual(fc.FeatureCounts(None).view(), OFF)  # no usage sharing at all


class TallyTests(Base):
    def test_capped_at_50_a_day_per_name(self):
        counts = self.seen()
        for _ in range(4):
            counts.record({'screen.more': 20, 'action.manager_on': 1})
        self.assertEqual(self.saved()['today'], {'screen.more': 50, 'action.manager_on': 4})

    def test_unknown_names_are_left_out_and_malformed_batches_refused(self):
        counts = self.seen()
        counts.record({'screen.more': 1, 'screen.from_a_newer_page': 2})
        self.assertEqual(self.saved()['today'], {'screen.more': 1})
        for bad in (
            [],
            {},
            {'screen.more': 0},
            {'screen.more': 51},
            {'screen.more': True},
            {'screen.more': 1.5},
            {'screen.more': '1'},
            {'Screen.More': 1},
            {'screen': 1},
            {'model.gemma': 1},
            {'screen.more.a.b.c': 1},
            {'screen.' + 'x' * 41: 1},
            {'screen.more': 1, 3: 1},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                counts.record(bad)
        with self.assertRaises(ValueError):
            counts.record({'screen.n%d' % i: 1 for i in range(2 * len(fc.EVENTS) + 1)})

    def test_central_midnight_turns_today_into_the_report(self):
        counts = self.seen()
        self.wall = at(2026, 10, 2, 23, 59)
        counts.record({'screen.more': 2})
        # 00:30 Central is 05:30 UTC: still Oct 2 nowhere it matters but Central.
        self.wall = at(2026, 10, 3, 0, 30)
        counts.record({'screen.macs': 1})
        saved = self.saved()
        self.assertEqual(saved['report']['day'], '2026-10-02')
        self.assertEqual(saved['report']['counts'], {'screen.more': 2})
        self.assertEqual(saved['day'], '2026-10-03')
        self.assertEqual(saved['today'], {'screen.macs': 1})
        self.assertTrue(counts.wake.is_set())  # the collector's thread sends it now

    def test_utc_midnight_is_not_a_new_day(self):
        counts = self.seen()
        self.wall = at(2026, 10, 2, 18, 59)  # 23:59 UTC
        counts.record({'screen.more': 1})
        self.wall = at(2026, 10, 2, 19, 1)  # 00:01 UTC Oct 3, still Oct 2 in Central
        counts.record({'screen.more': 1})
        self.assertEqual(self.saved()['today'], {'screen.more': 2})
        self.assertIsNone(self.saved()['report'])

    def test_the_short_day_in_march_and_the_long_one_in_november(self):
        for day, hours in (((2027, 3, 14), 23), ((2026, 11, 1), 25)):
            with self.subTest(day=day):
                start = at(*day, 0, 0)
                name = '%d-%02d-%02d' % day
                self.assertEqual(fc.central_day(start + (hours - 0.01) * 3600), name)
                self.assertNotEqual(fc.central_day(start + hours * 3600), name)

    def test_a_newer_days_report_replaces_one_still_waiting(self):
        self.site = Site(*([503] * 5))
        counts = self.seen()
        counts.record({'screen.more': 1})
        self.next_day()
        self.assertEqual(counts.tick(), 503)
        counts.record({'screen.macs': 1})
        self.next_day()
        counts.record({'screen.more.guide': 1})
        self.assertEqual(self.saved()['report']['counts'], {'screen.macs': 1})
        self.assertEqual(self.saved()['report']['day'], '2026-10-03')

    def test_saved_across_launches(self):
        counts = self.seen()
        counts.record({'screen.more': 3})
        again = self.make()
        self.assertTrue(again.counting())
        again.record({'screen.more': 2})
        self.assertEqual(self.saved()['today'], {'screen.more': 5})


class SendTests(Base):
    def test_the_day_before_goes_once_the_next_day(self):
        counts = self.seen()
        counts.record({'screen.earnings.overview': 12, 'action.model_switch': 1})
        self.assertIsNone(counts.tick())  # nothing before midnight Central
        self.next_day()
        self.assertEqual(counts.tick(), 204)
        self.assertEqual(len(self.site.requests), 1)
        request = self.site.requests[0]
        self.assertEqual(request['url'], 'https://bloomformac.com/api/features/v1')
        self.assertEqual(request['headers'], {'Content-Type': 'application/json'})
        self.assertEqual(
            request['raw'],
            b'{"version":"1.36.69","counts":{"action.model_switch":1,'
            b'"screen.earnings.overview":12}}',
        )
        self.assertIsNone(self.saved()['report'])
        self.assertEqual(self.saved()['sentOn'], '2026-10-03')
        # The same day: nothing more, however much it counts and ticks.
        counts.record({'screen.more': 1})
        self.wall += 3600
        self.assertIsNone(counts.tick())
        self.next_day()
        self.assertEqual(counts.tick(), 204)
        self.assertEqual(self.site.counts(), {'screen.more': 1})
        self.assertEqual(len(self.site.requests), 2)

    def test_at_most_one_report_a_day_even_when_the_day_turns_during_a_send(self):
        counts = self.seen()
        counts.record({'screen.more': 1})
        self.next_day(hours=0)
        self.assertEqual(counts.tick(), 204)
        # A report for the day just sent is due tomorrow, not now.
        counts.state['report'] = {
            'day': '2026-10-03',
            'counts': {'screen.macs': 1},
            'firstTry': None,
        }
        self.assertIsNone(counts.tick())
        self.assertEqual(len(self.site.requests), 1)

    def test_no_report_after_a_quiet_day(self):
        counts = self.seen()
        self.next_day()
        self.assertIsNone(counts.tick())
        self.assertEqual(self.site.requests, [])

    def test_no_network_when_off_or_network_off_or_run_from_source(self):
        for kwargs in ({'network_enabled': False}, {'version': None}):
            with self.subTest(kwargs=kwargs):
                (self.folder / fc.FILE).unlink(missing_ok=True)
                self.wall = T0
                counts = self.seen(**kwargs)
                counts.record({'screen.more': 1})
                self.next_day()
                self.assertIsNone(counts.tick())
        self.assertEqual(self.site.requests, [])
        # A run from source has no Info.plist, so no version: it never sends.
        self.assertIsNone(fc.FeatureCounts(None).version)


class AnswerTests(Base):
    def queued(self, *answers):
        (self.folder / fc.FILE).unlink(missing_ok=True)
        self.wall = T0
        self.site = Site(*answers)
        counts = self.seen()
        counts.record({'screen.more': 4})
        self.next_day()
        return counts

    def test_204_and_any_2xx_count(self):
        for status in (204, 200):
            with self.subTest(status=status):
                counts = self.queued(status)
                self.assertEqual(counts.tick(), status)
                self.assertIsNone(self.saved()['report'])
                self.assertIsNone(self.saved()['retryAt'])

    def test_400_and_other_4xx_drop_it_for_good(self):
        for status in (400, 403, 413, 422):
            with self.subTest(status=status):
                counts = self.queued(status)
                self.assertEqual(counts.tick(), status)
                self.assertIsNone(self.saved()['report'])
                self.wall += 2 * DAY
                self.assertIsNone(counts.tick())
                self.assertEqual(len(self.site.requests), 1)

    def test_404_408_429_5xx_redirects_and_no_answer_wait_a_day(self):
        offline = (urllib.error.URLError('offline'), TimeoutError())
        for answer in (404, 408, 429, 500, 503, 302, *offline):
            with self.subTest(answer=answer):
                counts = self.queued(answer, 204)
                first = self.wall
                self.assertEqual(counts.tick(), answer if isinstance(answer, int) else None)
                self.assertEqual(self.saved()['report']['firstTry'], first)
                self.assertEqual(self.saved()['retryAt'], first + DAY)
                self.wall = first + DAY - 1
                self.assertIsNone(counts.tick())
                self.assertIsNone(self.make().tick())  # a relaunch too
                self.assertEqual(len(self.site.requests), 1)
                self.wall = first + DAY
                counts = self.make()
                self.assertEqual(counts.tick(), 204)
                self.assertEqual(self.site.counts(), {'screen.more': 4})
                self.assertIsNone(self.saved()['report'])

    def test_once_a_day_for_a_week_then_dropped(self):
        counts = self.queued(*([404] * 20))
        start, tries = self.wall, 0
        for day in range(10):
            self.wall = start + day * DAY
            if counts.tick() is not None:
                tries += 1
        self.assertEqual(tries, 7)  # days 0 to 6
        self.assertIsNone(self.saved()['report'])
        self.assertIsNone(self.saved()['retryAt'])

    def test_a_clock_set_back_waits_at_most_a_day(self):
        counts = self.queued(500, 204)
        counts.tick()
        self.wall -= 30 * DAY
        self.assertIsNone(counts.tick())
        self.assertEqual(self.saved()['retryAt'], self.wall + DAY)
        self.wall += DAY
        self.assertEqual(counts.tick(), 204)


class OffSwitchTests(Base):
    def test_off_clears_today_and_the_report_and_sends_nothing_more(self):
        self.site = Site(503)
        counts = self.seen()
        counts.record({'screen.more': 1})
        self.next_day()
        counts.tick()  # waiting a day
        counts.record({'screen.macs': 1})
        self.assertEqual(counts.set_on(False), OFF)
        saved = self.saved()
        self.assertEqual((saved['today'], saved['report'], saved['retryAt']), ({}, None, None))
        self.assertEqual(saved['choice'], 'off')
        counts.record({'screen.more': 1})  # ignored
        for _ in range(3):
            self.next_day()
            self.assertIsNone(counts.tick())
        self.assertEqual(len(self.site.requests), 1)
        self.assertEqual(self.make().view()['on'], False)  # after a relaunch too

    def test_on_again_in_more_counts_from_then_on(self):
        counts = self.seen()
        counts.set_on(False)
        self.assertEqual(counts.set_on(True), ON)
        counts.record({'screen.more': 1})
        self.assertEqual(self.saved()['today'], {'screen.more': 1})

    def test_off_while_a_report_is_on_its_way(self):
        counts = self.seen()
        counts.record({'screen.more': 1})
        self.next_day()

        def slow(url, body, headers, timeout):
            counts.set_on(False)
            raise urllib.error.URLError('offline')

        counts.transport = slow
        self.assertIsNone(counts.tick())
        self.assertIsNone(self.saved()['report'])
        self.assertEqual(self.saved()['choice'], 'off')

    def test_the_phone_may_count_and_turn_it_off_never_on(self):
        counts = self.make()
        with self.assertRaises(PermissionError):
            counts.action({'action': 'set', 'on': True}, remote=True)
        self.assertEqual(counts.view(), OFF)
        counts.agree()
        counts.action({'action': 'count', 'counts': {'screen.more': 1}}, remote=True)
        self.assertEqual(self.saved()['today'], {'screen.more': 1})
        self.assertFalse(counts.action({'action': 'set', 'on': False}, remote=True)['on'])
        with self.assertRaises(PermissionError):
            counts.action({'action': 'set', 'on': True}, remote=True)
        self.assertEqual(self.saved(), fc.fresh('off'))

    def test_strict_actions(self):
        counts = self.make()
        for data in (
            [],
            {},
            {'action': 'count'},
            {'action': 'count', 'counts': {'screen.more': 1}, 'id': 'x'},
            {'action': 'set', 'on': 1},
            {'action': 'set'},
            {'action': 'card', 'choice': 'shown'},
            {'action': 'card', 'choice': 'keep'},
            {'action': 'setup', 'on': True},
            {'action': 'send'},
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                counts.action(data)


class FileTests(Base):
    def test_written_atomically_and_privately(self):
        counts = self.seen()
        counts.record({'screen.more': 1})
        path = self.folder / fc.FILE
        self.assertEqual(oct(path.stat().st_mode & 0o777), '0o600')

        def leftovers():
            return [p.name for p in self.folder.iterdir() if p.name.startswith('.feature')]

        self.assertEqual(leftovers(), [])
        with mock.patch.object(fc.os, 'replace', side_effect=OSError('disk full')):
            counts.record({'screen.more': 1})
        self.assertEqual(self.saved()['today'], {'screen.more': 1})  # the old file stands
        self.assertEqual(leftovers(), [])
        self.assertEqual(counts.state['today'], {'screen.more': 2})  # kept in memory

    def test_a_damaged_file_is_off_never_on(self):
        self.sharing = True
        for raw in (b'{', b'[]', b'{"schema":3}', b'{"schema":2}', b'{"schema":2,"choice":"yes"}'):
            with self.subTest(raw=raw):
                (self.folder / fc.FILE).write_bytes(raw)
                counts = self.make()
                self.assertEqual(counts.view(), OFF)
                counts.record({'screen.more': 1})
                self.assertIsNone(counts.tick())
                self.assertEqual((self.folder / fc.FILE).read_bytes(), raw)  # left alone

    def test_a_saved_tally_keeps_only_known_names_and_counts(self):
        state = fc.fresh('on')
        state.update(
            day='2026-10-02',
            today={'screen.more': 70, 'screen.gone': 2, 'action.manager_on': -1},
            report={'day': 'yesterday', 'counts': {'screen.more': 1}},
        )
        (self.folder / fc.FILE).write_text(json.dumps(state))
        counts = self.make()
        self.assertEqual(counts.state['today'], {'screen.more': 50})
        self.assertIsNone(counts.state['report'])


class TransportTests(Base):
    def test_one_fixed_address_and_size(self):
        for url, body in (
            ('https://example.com/api/features/v1', b'{}'),
            ('http://bloomformac.com/api/features/v1', b'{}'),
            (fc.ENDPOINT, b'x' * 4097),
            (fc.ENDPOINT, '{}'),
        ):
            with self.assertRaises(ValueError):
                fc._transport(url, body, {}, 10)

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

        body = fc.payload('1.36.69', {'screen.more': 1})
        with mock.patch.object(urllib.request, 'build_opener', lambda *h: Opener(h)):
            self.assertEqual(
                fc._transport(fc.ENDPOINT, body, {'Content-Type': 'application/json'}, 10), 204
            )
        handlers, request, timeout = calls[0]
        self.assertEqual(
            (timeout, request.get_method(), request.full_url), (10, 'POST', fc.ENDPOINT)
        )
        self.assertEqual(request.data, body)
        self.assertEqual(
            {k.lower(): v for k, v in request.header_items()},
            {'content-type': 'application/json', 'user-agent': 'BloomFeatureCounts/1.0'},
        )
        proxy = next(h for h in handlers if isinstance(h, urllib.request.ProxyHandler))
        self.assertEqual(proxy.proxies, {})
        self.assertTrue(any(isinstance(h, site_post.NoRedirect) for h in handlers))

        class Refusing(Opener):
            def open(self, request, timeout=None):
                raise urllib.error.HTTPError(request.full_url, 429, 'busy', {}, io.BytesIO(b''))

        with mock.patch.object(urllib.request, 'build_opener', lambda *h: Refusing(h)):
            self.assertEqual(fc._transport(fc.ENDPOINT, body, {}, 10), 429)

    def test_what_an_answer_means(self):
        for status, kind in (
            (204, 'counted'),
            (200, 'counted'),
            (400, 'refused'),
            (422, 'refused'),
            (404, 'later'),
            (408, 'later'),
            (429, 'later'),
            (500, 'later'),
            (302, 'later'),
            (None, 'later'),
            (True, 'later'),
        ):
            self.assertEqual(site_post.outcome(status), kind, status)


class CollectorRouteTests(test_remote.RemoteHTTPBase):
    """The collector's routes: GET and POST /api/feature-counts on the Mac and the phone, the
    session cookie and action header, the preview, setup's Agree and usage sharing's choice. No
    route ever sends: only the collector's own thread does."""

    def setUp(self):
        super().setUp()
        self.c = self.local.RequestHandlerClass.collector
        self.c.history.cache('setup-v1', {'completed': True})
        self.site = mock.Mock(side_effect=AssertionError('a route sent feature counts'))
        self.c.feature_counts.transport = self.site
        # Usage sharing without its website: test_usage_http's stand-in reporter.
        self.c.usage.close()
        self.c.usage.reporter = test_usage_http.FakeReporter()
        self.write = {'Content-Type': 'application/json', 'X-Bloom-Action': 'feature-counts'}
        origin = {'Origin': 'https://' + self.headers['Host']}
        self.phone_write = {**self.headers, **self.write, **origin}

    def tearDown(self):
        self.local.RequestHandlerClass.session_token = ''
        self.local.RequestHandlerClass.setup_preview = False
        self.c.close()
        super().tearDown()
        self.c.history.close()

    def get(self, server, path='/api/feature-counts', headers=None):
        with self.read(server, path, headers) as response:
            return json.load(response)

    def post(self, data, server=None, headers=None, path='/api/feature-counts'):
        server = server or self.local
        headers = headers if headers is not None else self.write
        with self.read(server, path, headers, json.dumps(data).encode()) as r:
            return json.load(r)

    def switch(self):
        """GET on the Mac: the switch and whether the page counts (without the ask)."""
        view = self.get(self.local)
        self.assertIs(view.pop('ask'), bool(view.pop('askFor')))
        return view

    def share(self, enabled):
        """More → Help → About: Share optional usage, or Turn off & delete reports."""
        usage = {'Content-Type': 'application/json', 'X-Bloom-Action': 'usage'}
        data = {'action': 'consent', 'enabled': enabled}
        return self.post(data, headers=usage, path='/api/usage')

    def agree(self):
        """The setup screen's Agree."""
        setup = {'Content-Type': 'application/json', 'X-Bloom-Action': 'setup'}
        data = {'action': 'complete', 'understood': True}
        return self.post(data, headers=setup, path='/api/setup')

    def test_an_updated_install_counts_only_once_usage_sharing_is_on(self):
        self.assertEqual(self.switch(), OFF)
        self.post({'action': 'count', 'counts': {'screen.more': 1}})
        self.assertEqual(self.c.feature_counts.state['today'], {})  # not before consent
        self.agree()  # setup already finished: an update never agrees for the person
        self.assertEqual(self.switch(), OFF)
        self.share(True)
        self.assertEqual(self.switch(), ON)
        self.post({'action': 'count', 'counts': {'screen.more': 1, 'action.model_switch': 1}})
        self.post({'action': 'count', 'counts': {'screen.more': 2}}, self.phone, self.phone_write)
        self.assertEqual(
            self.c.feature_counts.state['today'], {'screen.more': 3, 'action.model_switch': 1}
        )
        self.assertEqual(self.get(self.phone, headers=self.headers)['counting'], True)
        # Turned off: what isn't sent is deleted at once.
        self.share(False)
        self.assertEqual(self.c.feature_counts.state, fc.fresh())
        self.assertEqual(self.switch(), OFF)
        self.site.assert_not_called()

    def test_a_new_installs_agree_turns_it_on(self):
        self.c.history.cache('setup-v1', {'completed': False})
        self.assertEqual(self.switch(), OFF)  # nothing before Agree
        self.agree()
        self.assertEqual(self.switch(), ON)
        self.assertEqual(self.c.feature_counts.state['choice'], 'on')
        # Its own choice: usage sharing turned on and off again leaves it on.
        self.share(True)
        self.share(False)
        self.assertEqual(self.switch(), ON)

    def test_the_switch_off_beats_usage_sharing(self):
        self.share(True)
        self.post({'action': 'count', 'counts': {'screen.more': 1}})
        self.assertEqual(self.post({'action': 'set', 'on': False}), OFF)
        self.assertEqual(self.c.feature_counts.state, fc.fresh('off'))
        self.post({'action': 'count', 'counts': {'screen.more': 1}})
        self.assertEqual(self.c.feature_counts.state['today'], {})
        self.assertEqual(self.post({'action': 'set', 'on': True}), ON)

    def test_changes_need_the_session_cookie_their_own_header_and_the_phones_origin(self):
        handler = self.local.RequestHandlerClass
        handler.session_token = TOKEN
        cookie = {'Cookie': 'bloom_session=' + TOKEN}
        off = json.dumps({'action': 'set', 'on': False}).encode()
        self.denied(self.local, '/api/feature-counts', self.write, off)
        plain = {'Content-Type': 'application/json', **cookie}
        self.denied(self.local, '/api/feature-counts', plain, off)
        self.denied(
            self.local,
            '/api/feature-counts',
            {**self.write, 'X-Bloom-Action': 'setup-counts', **cookie},
            off,
        )
        self.denied(self.phone, '/api/feature-counts', {**self.headers, **self.write}, off)
        for bad in (
            b'{"action":"set"}',
            b'{"action":"card","choice":"shown"}',
            b'{"action":"setup","on":true}',
            b'[]',
            b'{',
            b'{"action":"count","counts":{"screen.more":0}}',
            b'{"action":"count","counts":{"x":"' + b'1' * 8200 + b'"}}',
        ):
            with self.assertRaises(urllib.error.HTTPError) as invalid:
                self.read(self.local, '/api/feature-counts', {**self.write, **cookie}, bad)
            self.assertEqual(invalid.exception.code, 400)
        off_view = self.post({'action': 'set', 'on': False}, headers={**self.write, **cookie})
        self.assertEqual(off_view, OFF)

    def test_the_phone_can_turn_it_off_but_not_on(self):
        self.c.feature_counts.agree()
        off = self.post({'action': 'set', 'on': False}, self.phone, self.phone_write)
        self.assertIs(off['on'], False)
        with self.assertRaises(urllib.error.HTTPError) as refused:
            self.post({'action': 'set', 'on': True}, self.phone, self.phone_write)
        self.assertEqual(refused.exception.code, 403)
        self.assertEqual(json.load(refused.exception)['status'], 'mac_only')
        self.assertIs(self.get(self.local)['on'], False)

    def test_the_setup_preview_records_and_keeps_nothing(self):
        handler = self.local.RequestHandlerClass
        handler.setup_preview = True
        self.c.history.cache('setup-v1', {'completed': False})
        self.assertEqual(
            self.get(self.local),
            {'available': False, 'on': False, 'counting': False, 'ask': False, 'askFor': []},
        )
        self.denied(self.local, '/api/feature-counts', self.write, b'{"action":"set","on":true}')
        self.agree()
        self.assertIsNone(self.c.feature_counts.state['choice'])

    def test_the_preview_collector_keeps_nothing(self):
        from collector import Collector

        with tempfile.TemporaryDirectory() as folder:
            preview = Collector(
                self.root,
                data_path=Path(folder) / 'history.sqlite3',
                discovery_enabled=False,
                support_network_enabled=False,
            )
            try:
                self.assertEqual(preview.feature_counts.view()['available'], False)
                self.assertFalse(preview.feature_counts.network_enabled)
                preview.feature_counts.agree()
                preview.feature_counts.set_on(True)
                self.assertFalse((Path(folder) / fc.FILE).exists())
            finally:
                preview.close()
                preview.history.close()

    def test_kept_next_to_the_history_and_following_usage_sharing(self):
        from collector import Collector

        with tempfile.TemporaryDirectory() as folder:
            app = Collector(
                self.root, data_path=Path(folder) / 'history.sqlite3', usage_network_enabled=False
            )
            try:
                self.assertEqual(app.feature_counts.path, Path(folder) / fc.FILE)
                self.assertFalse(app.feature_counts.on())  # usage sharing starts off
                app.usage.reporter.set_consent(True)
                self.assertTrue(app.feature_counts.on())
                app.usage.reporter.set_consent(False)
                self.assertFalse(app.feature_counts.on())
                app.feature_counts.agree()
                self.assertEqual(
                    json.loads((Path(folder) / fc.FILE).read_text())['choice'], 'on'
                )
            finally:
                app.close()
                app.history.close()

    def test_the_payload_never_carries_the_usage_reporting_id(self):
        from usage_reporting import UsageReporter

        reporter = UsageReporter(
            None,
            '1.36.69',
            network_enabled=False,
            random_hex=lambda n: ('ab' if n == 16 else 'cd') * n,
        )
        reporter.set_consent(True)
        self.c.usage.reporter = reporter
        site = Site()
        counts = self.c.feature_counts
        wall = [T0]
        counts.transport, counts.version, counts.now = site, '1.36.69', lambda: wall[0]
        self.assertTrue(counts.counting())  # usage sharing on
        self.post({'action': 'count', 'counts': {'screen.more': 1}})
        wall[0] = at(2026, 10, 3, 1)
        self.assertEqual(counts.tick(), 204)
        request = site.requests[0]
        self.assertEqual(request['raw'], b'{"version":"1.36.69","counts":{"screen.more":1}}')
        self.assertEqual(request['headers'], {'Content-Type': 'application/json'})
        self.assertNotIn(b'abab', request['raw'])  # the random reporting ID
        self.assertNotIn(b'cdcd', request['raw'])  # nor its secret
        self.assertEqual(request['url'], 'https://bloomformac.com/api/features/v1')

    # -- the quiet ask on an updated Mac --------------------------------------------------------
    # Whether it asks about anonymous feature counts; pay summaries, which it asks about too,
    # have their state matrix in test_pay_sharing.py.

    def asks(self, server=None):
        server = server or self.local
        view = self.get(server, headers=self.headers if server is self.phone else None)
        self.assertIs(view['ask'], bool(view['askFor']))
        return 'counts' in view['askFor']

    def answer(self, on, parts=('counts',)):
        """The ask's Sure or No thanks, for what it showed."""
        return self.post({'action': 'answer', 'on': on, 'for': list(parts)})

    def test_the_ask_comes_before_the_star_and_add_another_mac_cards(self):
        # Andrew, Oct 7, on pay summaries: "fix the other cards from blocking it".
        order = one_time_cards.ORDER
        self.assertLess(order.index('feature_counts_ask'), order.index('star_prompt'))
        self.assertLess(order.index('feature_counts_ask'), order.index('add_another_mac'))
        self.assertIs(self.c.feature_counts_ask, getattr(self.c, 'feature_counts_ask'))
        # Detailed usage data's card (ahead of it since Oct 27) was answered on an earlier day.
        self.c.history.cache(
            activity_sharing.CACHE_KEY,
            {'schema': 1, 'choice': 'off', 'changedAt': time.time() - 2 * 86400, 'owed': []},
        )
        # The star and Add another Mac cards are still open on this Mac: the ask doesn't wait.
        self.assertFalse(one_time_cards.waiting(self.c, 'feature_counts_ask', time.time()))
        self.assertIs(self.asks(), True)
        # They wait for it instead, and for the rest of the day it was answered.
        self.assertTrue(one_time_cards.waiting(self.c, 'star_prompt', time.time()))
        self.answer(False)
        self.assertIs(self.asks(), False)
        self.assertTrue(one_time_cards.waiting(self.c, 'star_prompt', time.time()))
        self.assertFalse(
            one_time_cards.waiting(self.c, 'star_prompt', time.time() + 2 * 86400)
        )

    def test_an_updated_mac_is_asked_on_the_mac_only_and_sure_turns_it_on(self):
        with mock.patch.object(fc.one_time_cards, 'waiting', return_value=False):
            self.assertIs(self.asks(), True)
            self.assertIs(self.asks(self.phone), False)  # never on the phone
            self.assertEqual(self.switch(), OFF)  # nothing counted before Sure
            self.post({'action': 'count', 'counts': {'screen.more': 1}})
            self.assertEqual(self.c.feature_counts.state['today'], {})
            self.assertEqual(self.answer(True), ON)  # Sure
            self.assertIs(self.asks(), False)
            self.post({'action': 'count', 'counts': {'screen.more': 1}})
            self.assertEqual(self.c.feature_counts.state['today'], {'screen.more': 1})

    def test_no_thanks_is_off_and_never_asked_again(self):
        with mock.patch.object(fc.one_time_cards, 'waiting', return_value=False):
            self.assertEqual(self.answer(False), OFF)  # No thanks
            self.assertIs(self.asks(), False)
            self.share(True)  # an explicit off wins over usage sharing too
            self.assertEqual(self.switch(), OFF)
            self.assertIs(self.asks(), False)

    def test_not_asked_with_usage_sharing_on_a_new_install_or_after_saying_no(self):
        with mock.patch.object(fc.one_time_cards, 'waiting', return_value=False):
            self.share(True)
            self.assertIs(self.asks(), False)  # already sharing
            self.share(False)
            self.c.feature_counts.sync()
            self.c.history.cache(fc.USAGE_INVITATION_KEY, {'schema': 1, 'state': 'declined'})
            self.assertIs(self.asks(), False)  # "We won't ask again"
            self.c.history.cache(fc.USAGE_INVITATION_KEY, {'schema': 1, 'state': 'shown'})
            self.assertIs(self.asks(), True)  # shown and ignored: may ask
            self.c.history.cache('setup-v1', {'completed': False})
            self.assertIs(self.asks(), False)  # setup still showing
            self.agree()  # a new install agrees on the setup screen instead
            self.assertIs(self.asks(), False)
            self.assertEqual(self.switch(), ON)

    def test_not_asked_after_turning_usage_sharing_off_before(self):
        with tempfile.TemporaryDirectory() as folder:
            self.c.usage.invitation_path = Path(folder) / 'usage-reporting.json'
            with mock.patch.object(fc.one_time_cards, 'waiting', return_value=False):
                self.assertIs(self.asks(), True)
                self.c.usage.invitation_path.write_text('{}')  # a saved opt-out
                self.assertIs(self.asks(), False)

    def test_not_asked_in_the_setup_preview(self):
        handler = self.local.RequestHandlerClass
        with mock.patch.object(fc.one_time_cards, 'waiting', return_value=False):
            handler.setup_preview = True
            self.assertIs(self.asks(), False)
            preview = fc.Ask(self.c, fc.FeatureCounts(None, enabled=False))
            self.assertEqual(preview.show(), ())

    def test_the_collectors_thread_sends_after_midnight(self):
        site = Site()
        counts = self.c.feature_counts
        wall = [T0]
        counts.transport, counts.version, counts.now = site, '1.36.69', lambda: wall[0]
        counts.agree()
        self.post({'action': 'count', 'counts': {'screen.more': 1}})
        stop = threading.Event()
        thread = threading.Thread(target=counts.loop, args=(stop,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(counts.wake.set)
        self.addCleanup(stop.set)
        threading.Event().wait(0.1)
        self.assertEqual(site.requests, [])  # the same day: nothing
        wall[0] = at(2026, 10, 3, 0, 5)
        self.post({'action': 'count', 'counts': {'screen.macs': 1}})  # the new day's first batch
        for _ in range(500):
            if site.requests:
                break
            threading.Event().wait(0.01)
        self.assertEqual(site.counts(), {'screen.more': 1})


if __name__ == '__main__':
    unittest.main()
