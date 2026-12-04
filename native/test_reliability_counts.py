"""Daily reliability counts (reliability_counts.py, beta 55, DAILY-ONLY v1): nothing kept or sent
while the "Share anonymous usage data" switch is off; one send per US Central day, for the day
before; `dedupe` is the HMAC of the daily code, never the code; the day's windows summed per
model (0-144, eligible <= online, serving <= eligible, at most 11 rows, "none" among them), from
each window's two ends with public-field eligibility; 409 is never retried; 429 waits with
backoff; the payload's keys are exactly the wire format's (reliability_wire_fixture.json, copied
from work/reliability/WIRE-FORMAT.md) with no hours or install age anywhere; 400 and 413; the
file keeps sums and one open window only. Temporary folders only. Nothing reaches the network:
every test sends through a stub, and urllib's opener fails the test if anything tries the real
one."""

from datetime import datetime
import hmac
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.request
from zoneinfo import ZoneInfo

import reliability_counts as rc

CT = ZoneInfo('America/Chicago')
FIXTURE = json.loads(
    (Path(__file__).resolve().parent / 'reliability_wire_fixture.json').read_text()
)
CODE = '0123456789abcdef0123456789abcdef'
MODEL = 'gemma-4-26b-qat-4bit'
META = {'chipFamily': 'M4 Max', 'memoryBand': '33-64'}


def at(*args, **kwargs):
    return datetime(*args, tzinfo=CT, **kwargs).timestamp()


T0 = at(2026, 10, 5, 9, 0)  # Mon Oct 5, 09:00 Central
MIDNIGHT = at(2026, 10, 6)  # Tue Oct 6, 00:00 Central


def no_network(*args, **kwargs):
    raise AssertionError('reliability counts tried the real network')


class Site:
    """The stubbed website: answers in order (the last one repeats; an exception means no
    answer), and every request it got, decoded."""

    def __init__(self, *answers):
        self.answers = list(answers) or [201]
        self.requests = []

    def __call__(self, url, body, headers, timeout):
        self.requests.append(
            {'url': url, 'body': json.loads(body), 'raw': body, 'headers': headers}
        )
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


def row(**extra):
    base = {
        'id': 'p1',
        'status': 'online',
        'current_model': MODEL,
        'requests_served': 100,
        'failed_challenges': 0,
        'trust_level': 'hardware',
        'runtime_verified': True,
    }
    base.update(extra)
    return base


def rows_of(counts, when):
    """The day's rows with its open window closed, as the report would have them."""
    state = json.loads(json.dumps(counts.state['days'].get(rc.central_day(when), rc._empty_day())))
    rc.close_window(state)
    return rc.model_rows(state)


class Base(unittest.TestCase):
    def setUp(self):
        guard = mock.patch.object(urllib.request, 'build_opener', no_network)
        guard.start()
        self.addCleanup(guard.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.wall = T0
        self.sharing = True
        self.site = Site()
        self.mode = 'manager'

    def make(self, **kwargs):
        options = {
            'sharing': lambda: self.sharing,
            'self_ids': lambda: {'p1', 'p0'},
            'mode': lambda: self.mode,
            'metadata': lambda: dict(META),
            'transport': self.site,
            'now': lambda: self.wall,
            'version': '1.36.74',
            'daily_code': lambda day: CODE,
            'random_delay': lambda: 900,
        }
        options.update(kwargs)
        return rc.ReliabilityCounts(self.tmp.name, **options)

    def path(self):
        return Path(self.tmp.name) / rc.FILE

    def feed(self, counts, start, minutes, served_every=None, **extra):
        """`minutes` readings a minute apart from `start`; a request finishes every
        `served_every` minutes (None: never)."""
        served = 100
        for i in range(minutes):
            if served_every and i % served_every == 0:
                served += 1
            counts.on_network(
                'stats', {'providers': [row(requests_served=served, **extra)]}, start + 60 * i
            )

    def day_of(self, counts, when):
        return counts.state['days'].get(rc.central_day(when), rc._empty_day())

    def send(self, counts):
        self.wall = MIDNIGHT + 900
        counts.tick()
        return self.site.requests[-1]['body']


class ConsentTests(Base):
    def test_nothing_kept_or_sent_while_usage_data_is_off(self):
        self.sharing = False
        counts = self.make()
        self.feed(counts, T0, 30, served_every=5)
        self.assertEqual(counts.state, rc.fresh())
        self.assertFalse(self.path().exists())
        self.wall = MIDNIGHT + 3600
        self.assertIsNone(counts.tick())
        self.assertEqual(self.site.requests, [])

    def test_turning_the_switch_off_deletes_the_day_and_anything_waiting(self):
        counts = self.make()
        self.feed(counts, T0, 30, served_every=5)
        self.assertTrue(self.path().exists())
        self.assertTrue(self.day_of(counts, T0)['models'])
        self.sharing = False
        counts.sync()  # the switch, or usage_integration after its choice
        self.assertEqual(counts.state, rc.fresh())
        self.assertFalse(self.path().exists())
        self.wall = MIDNIGHT + 3600
        self.assertIsNone(counts.tick())
        self.assertEqual(self.site.requests, [])
        # Off at the next reading or minute, without sync, too.
        self.sharing = True
        self.feed(counts, MIDNIGHT + 3600, 5)
        self.assertTrue(self.path().exists())
        self.sharing = False
        counts.on_network('stats', {'providers': [row()]}, MIDNIGHT + 4000)
        self.assertFalse(self.path().exists())

    def test_the_setup_preview_and_a_test_build_keep_nothing(self):
        counts = self.make(enabled=False)
        self.feed(counts, T0, 30)
        self.assertEqual(counts.state, rc.fresh())
        self.assertFalse(self.path().exists())
        with mock.patch.object(rc.installation, 'test_build', lambda: True):
            counts = self.make()
            self.feed(counts, T0, 30)
            self.wall = MIDNIGHT + 3600
            self.assertIsNone(counts.tick())
        self.assertEqual(self.site.requests, [])

    def test_network_off_keeps_counts_and_sends_nothing(self):
        counts = self.make(network_enabled=False)
        self.feed(counts, T0, 30)
        self.assertTrue(rows_of(counts, T0))
        self.wall = MIDNIGHT + 3600
        self.assertIsNone(counts.tick())
        self.assertEqual(self.site.requests, [])


class SendingTests(Base):
    def test_one_send_per_day_for_the_day_before(self):
        counts = self.make()
        self.feed(counts, T0, 70, served_every=7)
        # Still Monday: nothing goes out for Monday.
        self.wall = at(2026, 10, 5, 23, 59)
        self.assertIsNone(counts.tick())
        # Tuesday, before this Mac's random moment (SEND_DELAY): not yet.
        self.wall = MIDNIGHT + 899
        self.assertIsNone(counts.tick())
        self.wall = MIDNIGHT + 900
        self.assertEqual(counts.tick(), 201)
        body = self.site.requests[0]['body']
        self.assertEqual(body['day'], '2026-10-05')
        self.assertEqual(
            body['models'], [{'model': MODEL, 'online': 7, 'eligible': 7, 'serving': 7}]
        )
        self.assertEqual(self.site.requests[0]['url'], FIXTURE['endpoint'])
        self.assertEqual(counts.state['sentFor'], '2026-10-05')
        self.assertNotIn('2026-10-05', counts.state['days'])
        # Nothing more that day, however often the loop asks.
        for step in (60, 3600, 12 * 3600):
            self.wall = MIDNIGHT + 900 + step
            self.assertIsNone(counts.tick())
        self.assertEqual(len(self.site.requests), 1)
        # Tuesday's counts go on Wednesday, once.
        self.feed(counts, at(2026, 10, 6, 14), 20)
        self.wall = at(2026, 10, 7, 0, 15)
        self.assertEqual(counts.tick(), 201)
        self.assertEqual(self.site.requests[1]['body']['day'], '2026-10-06')
        self.wall += 3600
        self.assertIsNone(counts.tick())
        self.assertEqual(len(self.site.requests), 2)

    def test_the_last_window_of_a_day_is_counted_before_it_is_sent(self):
        counts = self.make()
        self.feed(counts, at(2026, 10, 5, 23, 50), 10, served_every=3)  # 23:50-23:59, open
        self.assertIsNotNone(self.day_of(counts, T0)['open'])
        body = self.send(counts)
        self.assertEqual(
            body['models'], [{'model': MODEL, 'online': 1, 'eligible': 1, 'serving': 1}]
        )

    def test_a_day_with_nothing_counted_sends_nothing(self):
        counts = self.make()
        self.wall = MIDNIGHT + 3600
        self.assertIsNone(counts.tick())
        self.assertEqual(self.site.requests, [])

    def test_a_late_report_goes_the_day_after_and_an_older_day_is_dropped(self):
        counts = self.make()
        self.feed(counts, T0, 10)  # Monday
        # Asleep over Tuesday: Wednesday still sends Monday's (the site accepts the day before
        # yesterday), after the day's random moment.
        self.wall = at(2026, 10, 7, 0, 5)
        self.assertIsNone(counts.tick())
        self.wall = at(2026, 10, 7, 0, 15)
        self.assertEqual(counts.tick(), 201)
        self.assertEqual(self.site.requests[0]['body']['day'], '2026-10-05')
        counts2 = self.make()
        self.feed(counts2, at(2026, 10, 8, 9), 10)  # Thursday
        self.wall = at(2026, 10, 11, 0, 15)  # Sunday: too old
        self.assertIsNone(counts2.tick())
        self.assertEqual(len(self.site.requests), 1)
        self.assertNotIn('2026-10-08', counts2.state['days'])

    def test_dedupe_is_the_hmac_of_the_daily_code_never_the_code(self):
        counts = self.make()
        self.feed(counts, T0, 10)
        body = self.send(counts)
        expected = hmac.new(CODE.encode(), b'reliability-v1', 'sha256').hexdigest()
        self.assertEqual(body['dedupe'], expected)
        self.assertNotEqual(body['dedupe'], CODE)
        self.assertNotIn(CODE, self.site.requests[0]['raw'].decode())
        self.assertRegex(body['dedupe'], r'^[0-9a-f]{64}$')
        # The code asked for is the sending day's (the app makes a new one each Central day).
        asked = []
        counts2 = self.make(daily_code=lambda day: asked.append(day) or CODE)
        self.feed(counts2, at(2026, 10, 6, 9), 10)
        self.wall = at(2026, 10, 7, 0, 15)
        counts2.tick()
        self.assertEqual(asked, ['2026-10-07'])

    def test_without_the_apps_code_a_random_one_of_its_own_repeats_within_the_day(self):
        self.site = Site(429, 429, 201)
        counts = self.make(daily_code=lambda day: None)
        self.feed(counts, T0, 10)
        self.wall = MIDNIGHT + 900
        self.assertEqual(counts.tick(), 429)
        self.wall += rc.RETRY_DELAYS[0]
        self.assertEqual(counts.tick(), 429)
        self.wall += rc.RETRY_DELAYS[1]
        self.assertEqual(counts.tick(), 201)
        dedupes = {r['body']['dedupe'] for r in self.site.requests}
        self.assertEqual(len(dedupes), 1)
        self.assertEqual(counts.state['codes'], {})  # done: the code goes with the day

    def test_dedupe_stays_the_same_across_retries_whatever_the_code_does(self):
        # The app's code appears only after the first try (an update check ran), and the
        # retry after that crosses midnight: the same dedupe every time, so the site's 409
        # catches a report whose answer was lost, and the day is never stored twice.
        codes = {'2026-10-06': None}
        self.site = Site(OSError('timed out'), 429, 201)
        counts = self.make(daily_code=lambda day: codes.get(day))
        self.feed(counts, T0, 10)
        self.wall = at(2026, 10, 6, 23, 0)
        self.assertIsNone(counts.tick())  # no answer
        own = counts.state['codes']['2026-10-05']
        self.assertRegex(own, r'^[0-9a-f]{32}$')
        codes['2026-10-06'] = CODE  # an update check ran meanwhile
        self.wall += rc.RETRY_DELAYS[0]
        self.assertEqual(counts.tick(), 429)
        codes['2026-10-07'] = 'f' * 32
        self.wall = at(2026, 10, 7, 0, 30)  # past midnight: still 2026-10-05's report
        self.assertEqual(counts.tick(), 201)
        bodies = [r['body'] for r in self.site.requests]
        self.assertEqual({b['day'] for b in bodies}, {'2026-10-05'})
        self.assertEqual({b['dedupe'] for b in bodies}, {rc.dedupe(own)})
        self.assertNotIn(own, self.site.requests[0]['raw'].decode())
        self.assertEqual(counts.state['codes'], {})
        # Two days sent on one sending day carry different dedupes.
        counts2 = self.make(daily_code=lambda day: CODE)
        self.feed(counts2, at(2026, 10, 8, 9), 5)
        self.feed(counts2, at(2026, 10, 9, 9), 5)
        self.wall = at(2026, 10, 10, 0, 15)
        self.assertEqual(counts2.tick(), 201)
        self.assertEqual(counts2.tick(), 201)
        a, b = self.site.requests[-2]['body'], self.site.requests[-1]['body']
        self.assertEqual((a['day'], b['day']), ('2026-10-08', '2026-10-09'))
        self.assertNotEqual(a['dedupe'], b['dedupe'])
        self.assertEqual(b['dedupe'], rc.dedupe(CODE))  # the app's code, at its first try

    def test_409_is_done_and_never_retried(self):
        self.site = Site(409)
        counts = self.make()
        self.feed(counts, T0, 10)
        self.wall = MIDNIGHT + 900
        self.assertEqual(counts.tick(), 409)
        self.assertEqual(counts.state['sentFor'], '2026-10-05')
        for step in (1, 300, 3600, 86400):
            self.wall = MIDNIGHT + 900 + step
            counts.tick()
        self.assertEqual(len(self.site.requests), 1)

    def test_429_and_no_answer_wait_with_backoff_then_daily(self):
        self.site = Site(429, 503, OSError('down'), 429, 429, 201)
        counts = self.make()
        self.feed(counts, T0, 10)
        self.wall = MIDNIGHT + 900
        self.assertEqual(counts.tick(), 429)
        self.assertEqual(len(self.site.requests), 1)
        self.wall += rc.RETRY_DELAYS[0] - 1
        self.assertIsNone(counts.tick())
        self.wall += 1
        self.assertEqual(counts.tick(), 503)
        self.wall += rc.RETRY_DELAYS[1] - 1
        self.assertIsNone(counts.tick())
        self.wall += 1
        self.assertIsNone(counts.tick())  # no answer
        self.assertEqual(len(self.site.requests), 3)
        self.wall += rc.RETRY_DELAYS[2] - 1
        self.assertIsNone(counts.tick())
        self.wall += 1
        self.assertEqual(counts.tick(), 429)
        # Then once a day, while the site still accepts the day (Wednesday).
        self.wall += 3600
        self.assertIsNone(counts.tick())
        self.wall += rc.RETRY_DAILY - 3600
        self.assertEqual(counts.tick(), 429)
        self.wall += rc.RETRY_DAILY
        # Thursday: Monday is too old; dropped without a request.
        self.assertIsNone(counts.tick())
        self.assertEqual(len(self.site.requests), 5)
        self.assertNotIn('2026-10-05', counts.state['days'])

    def test_400_is_dropped_without_retry(self):
        self.site = Site(400)
        counts = self.make()
        self.feed(counts, T0, 10)
        self.wall = MIDNIGHT + 900
        with self.assertLogs('bloom.reliability_counts', level='WARNING'):
            self.assertEqual(counts.tick(), 400)
        self.assertNotIn('2026-10-05', counts.state['days'])
        self.assertIsNone(counts.state['sentFor'])
        self.wall += rc.RETRY_DELAYS[0]
        self.assertIsNone(counts.tick())
        self.assertEqual(len(self.site.requests), 1)

    def test_413_trims_once_then_drops_the_day(self):
        self.site = Site(413)
        counts = self.make()
        self.feed(counts, T0, 10, served_every=3)
        self.feed(counts, T0 + 600, 10, current_model='other', runtime_verified=False)
        self.wall = MIDNIGHT + 900
        self.assertEqual(counts.tick(), 413)
        self.assertTrue(counts.state['trimmed'])
        self.wall += rc.RETRY_DELAYS[0]
        self.assertEqual(counts.tick(), 413)
        first, second = (r['body']['models'] for r in self.site.requests)
        self.assertEqual(len(first), 2)
        self.assertEqual([r['model'] for r in second], [MODEL])
        self.assertNotIn('2026-10-05', counts.state['days'])
        self.wall += rc.RETRY_DELAYS[0]
        self.assertIsNone(counts.tick())
        self.assertEqual(len(self.site.requests), 2)

    def test_no_version_sends_nothing(self):
        counts = self.make(version=None)
        self.feed(counts, T0, 10)
        self.wall = MIDNIGHT + 900
        self.assertIsNone(counts.tick())
        self.assertEqual(self.site.requests, [])


class PayloadTests(Base):
    def test_keys_are_exactly_the_wire_formats_with_no_hours_or_install_age(self):
        counts = self.make()
        self.feed(counts, T0, 10, served_every=4)
        self.feed(counts, T0 + 600, 10, current_model=None)
        body = self.send(counts)
        self.assertEqual(list(body), FIXTURE['keys'])
        self.assertEqual(list(body['class']), FIXTURE['classKeys'])
        self.assertEqual(body['schema'], FIXTURE['schema'])
        self.assertIn(body['mode'], FIXTURE['modes'])
        self.assertIn(body['class']['memoryBand'], FIXTURE['memoryBands'])
        self.assertEqual(body['appVersion'], '1.36.74')
        self.assertRegex(body['day'], r'^\d{4}-\d{2}-\d{2}$')
        self.assertLessEqual(len(body['models']), FIXTURE['maxRows'])
        for entry in body['models']:
            self.assertEqual(list(entry), FIXTURE['modelKeys'])
            self.assertIsInstance(entry['model'], str)
            for key in ('online', 'eligible', 'serving'):
                self.assertIsInstance(entry[key], int)
                self.assertTrue(0 <= entry[key] <= FIXTURE['maxCount'])
        raw = self.site.requests[-1]['raw'].decode()
        for key in FIXTURE['forbiddenKeys']:
            self.assertNotIn('"%s"' % key, raw)
        self.assertLessEqual(len(raw), FIXTURE['maxBodyBytes'])

    def test_counts_keep_eligible_within_online_and_serving_within_eligible(self):
        counts = self.make()
        start = at(2026, 10, 5, 12)
        # 12:00-12:09 online and eligible, a request finished; 12:10-12:19 online but not
        # verified (not eligible) though requests finish; 12:20-12:29 listed offline;
        # 12:30-12:39 not listed at all; 12:40-12:49 a failed challenge; 12:50 nothing loaded.
        self.feed(counts, start, 10, served_every=3)
        self.feed(counts, start + 600, 10, served_every=3, runtime_verified=False)
        self.feed(counts, start + 1200, 10, served_every=3, status='offline')
        for i in range(10):
            counts.on_network('stats', {'providers': [{'id': 'other'}]}, start + 1800 + 60 * i)
        counts.on_network('stats', {'providers': [row(failed_challenges=0)]}, start + 2400)
        counts.on_network(
            'stats', {'providers': [row(failed_challenges=1, requests_served=500)]}, start + 2460
        )
        self.feed(counts, start + 3000, 10, current_model=None)
        # 12:20 and 12:30 are dropped (not live at both ends); 12:10 and 12:40 are online but
        # not eligible; 12:50 is online under "none".
        self.assertEqual(
            rows_of(counts, start),
            [
                {'model': MODEL, 'online': 3, 'eligible': 1, 'serving': 1},
                {'model': 'none', 'online': 1, 'eligible': 0, 'serving': 0},
            ],
        )
        body = self.send(counts)
        for entry in body['models']:
            self.assertLessEqual(entry['eligible'], entry['online'])
            self.assertLessEqual(entry['serving'], entry['eligible'])

    def test_a_day_of_windows_sums_to_144_at_most(self):
        counts = self.make()
        start = at(2026, 10, 5, 0)
        for w in range(144):
            self.feed(counts, start + w * 600, 2, served_every=1)
        self.assertEqual(
            rows_of(counts, start),
            [{'model': MODEL, 'online': 144, 'eligible': 144, 'serving': 144}],
        )
        # A saved file claiming more is clamped.
        saved = {'schema': 1, 'days': {'2026-10-05': {'models': {MODEL: [500, 600, 700]}}}}
        self.assertEqual(rc.clean(saved)['days']['2026-10-05']['models'], {MODEL: [0, 0, 0]})
        saved['days']['2026-10-05']['models'] = {MODEL: [144, 10, 20], 'none': [3, 2, 1]}
        self.assertEqual(
            rc.clean(saved)['days']['2026-10-05']['models'],
            {MODEL: [144, 10, 10], 'none': [3, 0, 0]},
        )

    def test_a_model_switch_at_a_window_edge_gives_each_model_its_own_windows(self):
        counts = self.make()
        start = at(2026, 10, 5, 9)
        self.feed(counts, start, 30, served_every=5, current_model='model-a')
        self.feed(counts, start + 1800, 30, served_every=5, current_model='model-b')
        self.feed(counts, start + 3600, 5, served_every=5, current_model='model-b')  # 10:00-04
        self.feed(counts, start + 3900, 5, served_every=5, current_model='model-c')  # 10:05-09
        self.assertEqual(
            rows_of(counts, start),
            [
                {'model': 'model-a', 'online': 3, 'eligible': 3, 'serving': 3},
                {'model': 'model-b', 'online': 3, 'eligible': 3, 'serving': 3},
            ],
        )  # 10:00's window changed model mid-window: dropped, both sides

    def test_a_window_whose_model_changed_is_dropped_from_all_counts(self):
        counts = self.make()
        start = at(2026, 10, 5, 9)
        self.feed(counts, start, 5, served_every=2, current_model='model-a')  # 09:00-09:04
        self.feed(counts, start + 300, 5, served_every=2, current_model='model-b')  # 09:05-09:09
        self.feed(counts, start + 600, 10, served_every=2, current_model='model-b')  # 09:10-19
        # 09:20: loaded at the start, nothing at the end; 09:30: not listed, then listed.
        self.feed(counts, start + 1200, 5, current_model='model-b')
        self.feed(counts, start + 1500, 5, current_model=None)
        counts.on_network('stats', {'providers': [{'id': 'other'}]}, start + 1800)
        self.feed(counts, start + 2100, 5, current_model='model-b')
        rows = rows_of(counts, start)
        self.assertEqual(rows, [{'model': 'model-b', 'online': 1, 'eligible': 1, 'serving': 1}])
        self.assertNotIn('model-a', json.dumps(rows))

    def test_an_online_window_with_nothing_loaded_is_the_none_row_online_only(self):
        counts = self.make()
        self.feed(counts, at(2026, 10, 5, 8), 10, current_model=None)  # 08: online, nothing loaded
        self.feed(counts, at(2026, 10, 5, 9), 10, served_every=2)  # 09: loaded and serving
        # A "none" window where requests finish and the row says serving is still online only.
        self.feed(
            counts, at(2026, 10, 5, 9, 10), 10, served_every=2, current_model=None, status='serving'
        )
        self.assertEqual(
            rows_of(counts, T0),
            [
                {'model': MODEL, 'online': 1, 'eligible': 1, 'serving': 1},
                {'model': FIXTURE['noneModel'], 'online': 2, 'eligible': 0, 'serving': 0},
            ],
        )
        body = self.send(counts)
        none_rows = [r for r in body['models'] if r['model'] == 'none']
        self.assertEqual(none_rows, [{'model': 'none', 'online': 2, 'eligible': 0, 'serving': 0}])

    def test_generation_errors_failed_challenges_or_untrusted_make_a_window_ineligible(self):
        counts = self.make()
        start = at(2026, 10, 5, 9)
        self.feed(counts, start, 5, served_every=2, generation_errors_after_output=3)
        self.feed(counts, start + 300, 5, served_every=2, generation_errors_after_output=4)
        self.feed(counts, start + 600, 10, served_every=2, generation_errors_after_output=4)
        self.feed(counts, start + 1200, 10, served_every=2, trust_level='untrusted')
        # No trust level at all, or any other level, is fine: only public fields decide.
        no_trust = row()
        del no_trust['trust_level']
        counts.on_network('stats', {'providers': [no_trust]}, start + 1800)
        counts.on_network('stats', {'providers': [row(trust_level='self_signed')]}, start + 2400)
        counts.on_network(
            'stats',
            {'providers': [row(trust_level='self_signed', failed_challenges=2)]},
            start + 2460,
        )
        self.assertEqual(
            rows_of(counts, start), [{'model': MODEL, 'online': 5, 'eligible': 2, 'serving': 1}]
        )

    def test_rows_are_capped_at_eleven_with_none_among_the_candidates(self):
        counts = self.make()
        start = at(2026, 10, 5, 0)
        for i in range(14):  # fourteen models in turn, the first the most eligible
            model = None if i == 0 else 'model-%02d' % i
            for w in range(4 if i == 1 else 1):
                self.feed(counts, start + (i * 4 + w) * 600, 2, current_model=model)
        for i in range(14, 17):  # three not eligible (each one window)
            self.feed(
                counts, start + i * 4 * 600, 2, current_model='zz-%d' % i, runtime_verified=False
            )
        rows = rows_of(counts, start)
        self.assertEqual(len(rows), FIXTURE['maxRows'])
        self.assertEqual(rows[0]['model'], 'model-01')
        self.assertEqual(len({r['model'] for r in rows}), len(rows))  # each model once
        # 13 eligible models beat "none" (eligible 0) and the three not eligible ones.
        self.assertNotIn('none', [r['model'] for r in rows])
        body = self.send(counts)
        self.assertLessEqual(len(body['models']), FIXTURE['maxRows'])
        # Fewer eligible models: "none" is kept ahead of the ones that weren't eligible.
        state = {'models': {'none': [5, 0, 0]}}
        state['models'].update({'model-%02d' % i: [1, 1, 0] for i in range(8)})
        state['models'].update({'zz-%d' % i: [1, 0, 0] for i in range(4)})
        rows = rc.model_rows(state)
        self.assertEqual(len(rows), FIXTURE['maxRows'])
        self.assertIn('none', [r['model'] for r in rows])
        self.assertEqual(sum(r['eligible'] for r in rows), 8)

    def test_the_body_stays_under_8_kb(self):
        # Eleven rows with the longest model ids fit; should the cap ever bite, the rows with
        # the fewest eligible windows are left out first.
        state = {'models': {('m' * 198 + '%02d') % i: [144, 144 - i, 144 - i] for i in range(11)}}
        rows = rc.model_rows(state)
        body = rc.payload('2026-10-05', CODE, '1.36.74', META, 'managed', rows)
        self.assertLessEqual(len(body), FIXTURE['maxBodyBytes'])
        self.assertEqual(len(json.loads(body)['models']), 11)
        with mock.patch.object(rc, 'MAX_BODY', 1024):
            body = rc.payload('2026-10-05', CODE, '1.36.74', META, 'managed', rows)
        kept = json.loads(body)['models']
        self.assertLessEqual(len(body), 1024)
        self.assertLess(len(kept), 11)
        self.assertEqual(min(r['eligible'] for r in kept), 144 - len(kept) + 1)

    def test_mode_is_managed_when_a_managed_mode_ran_most_of_the_day(self):
        self.assertEqual(FIXTURE['modes'], list(rc.WIRE_MODES))
        for mode in FIXTURE['managedFrom']:
            self.assertEqual(rc.wire_mode(mode), 'managed')
        for mode in FIXTURE['unmanagedFrom']:
            self.assertEqual(rc.wire_mode(mode), 'unmanaged')
        counts = self.make()
        self.mode = 'rules'
        self.feed(counts, at(2026, 10, 5, 9), 30)
        self.mode = 'manual'
        self.feed(counts, at(2026, 10, 5, 10), 20)
        self.assertEqual(self.day_of(counts, T0)['modes'], {'rules': 3, 'manual': 2})
        self.assertEqual(self.send(counts)['mode'], 'managed')
        counts2 = self.make()
        self.mode = 'autopilot'
        self.feed(counts2, at(2026, 10, 6, 9), 10)
        self.mode = 'manual'
        self.feed(counts2, at(2026, 10, 6, 10), 30)
        self.wall = at(2026, 10, 7, 0, 15)
        counts2.tick()
        self.assertEqual(self.site.requests[-1]['body']['mode'], 'unmanaged')
        self.assertEqual(rc.day_mode({'modes': {}}), 'unmanaged')
        self.assertEqual(rc.mode_of('manager'), 'manager')  # 'rules' retired in beta 58
        # Beta 59 (Andrew, Oct 9): Manual with Keep this Mac earning keeping the model is managed.
        self.assertEqual(rc.mode_of('manual', True), 'kept')
        self.assertEqual(rc.wire_mode('kept'), 'managed')
        self.assertEqual(rc.mode_of('manual'), 'manual')
        self.assertEqual(rc.wire_mode('manual'), 'unmanaged')
        self.assertEqual(rc.mode_of('stopped', True), 'manual')  # only Manual can be 'kept'
        self.assertEqual(rc.mode_of('autopilot', True), 'autopilot')
        self.assertEqual(rc.mode_of('autopilot'), 'autopilot')
        for scope in ('manual', 'schedule', 'stopped', None):
            self.assertEqual(rc.mode_of(scope), 'manual')

    def test_class_is_the_pay_summaries_chip_family_and_memory_band(self):
        counts = self.make(metadata=lambda: {'chipFamily': 'M5 Pro', 'memoryBand': '65-128'})
        self.feed(counts, T0, 5)
        body = self.send(counts)
        self.assertEqual(body['class'], {'chipFamily': 'M5 Pro', 'memoryBand': '65-128'})
        # A class not known yet (no reading, an error, or the fallbacks): nothing is sent
        # until it is; the fallbacks 'Other' / 'unknown' never go out.
        meta = {'value': None}
        asked = []
        counts2 = self.make(
            metadata=lambda: meta['value'], daily_code=lambda day: asked.append(day) or CODE
        )
        self.feed(counts2, at(2026, 10, 6, 9), 5)
        self.wall = at(2026, 10, 7, 0, 15)
        for value in (
            None,
            {'chipFamily': 'Other', 'memoryBand': '33-64'},
            {'chipFamily': 'M5', 'memoryBand': 'unknown'},
            (_ for _ in ()),
        ):
            meta['value'] = value
            self.assertIsNone(counts2.tick())
        self.assertEqual(len(self.site.requests), 1)
        self.assertEqual(counts2.state['attempts'], 0)
        self.assertEqual(asked, [])  # no `defaults export` before the class is known
        meta['value'] = {'chipFamily': 'M5', 'memoryBand': '33-64'}
        self.assertEqual(counts2.tick(), 201)
        self.assertEqual(
            self.site.requests[-1]['body']['class'], {'chipFamily': 'M5', 'memoryBand': '33-64'}
        )

    def test_model_ids_go_out_as_the_public_row_has_them(self):
        counts = self.make()
        start = at(2026, 10, 5, 9)
        for i, model in enumerate(FIXTURE['exampleModelIds']):
            self.feed(counts, start + i * 600, 5, served_every=2, current_model=model)
        body = self.send(counts)
        self.assertEqual([r['model'] for r in body['models']], sorted(FIXTURE['exampleModelIds']))
        for r in body['models']:
            self.assertEqual(r, {**r, 'online': 1, 'eligible': 1, 'serving': 1})

    def test_nothing_per_hour_per_minute_per_request_or_per_id_leaves(self):
        counts = self.make()
        self.feed(counts, T0, 10, served_every=2)
        self.send(counts)
        raw = self.site.requests[-1]['raw'].decode()
        for secret in ('p1', 'p0', 'requests_served', 'failed_challenges', str(int(T0)), '"h"'):
            self.assertNotIn(secret, raw)


class ThreadTests(Base):
    def test_the_stats_thread_and_the_opportunity_loop_never_deadlock(self):
        # The collector's reliability_mode takes the optimizer's lock; the opportunity loop
        # used to hold that lock while ticking. Both orders at once, many times: no deadlock.
        optimizer_lock = threading.RLock()
        wall = {'now': T0}

        def mode():
            with optimizer_lock:
                time.sleep(0.001)
                return 'manager'

        def metadata():
            with optimizer_lock:
                return dict(META)

        counts = self.make(mode=mode, metadata=metadata, now=lambda: wall['now'])
        stop = threading.Event()
        failures = []

        def stats_thread():
            i = 0
            while not stop.is_set():
                providers = [row(requests_served=100 + i)]
                counts.on_network('stats', {'providers': providers}, T0 + i * 60)
                i += 1

        def loop_thread():
            while not stop.is_set():
                # The old opportunity loop ticked under the optimizer's lock; whichever order
                # the collector uses, the sender itself must take that lock before its own.
                with optimizer_lock:
                    try:
                        wall['now'] = MIDNIGHT + 900
                        counts.tick()
                    except Exception as error:  # pragma: no cover
                        failures.append(error)
                time.sleep(0.001)

        threads = [threading.Thread(target=t, daemon=True) for t in (stats_thread, loop_thread)]
        for t in threads:
            t.start()
        time.sleep(0.5)
        stop.set()
        for t in threads:
            t.join(timeout=5)
        self.assertFalse([t for t in threads if t.is_alive()], 'deadlocked')
        self.assertEqual(failures, [])
        self.assertTrue(self.site.requests)  # Monday's report went out meanwhile

    def test_turning_feature_counts_off_deletes_the_file_at_once(self):
        import feature_counts as fc

        switch = fc.FeatureCounts(self.tmp.name, sharing=lambda: False, transport=no_network)
        switch.set_on(True)
        counts = self.make(sharing=switch.on)
        switch.on_change = counts.sync  # as the collector wires it
        self.feed(counts, T0, 10)
        self.assertTrue(self.path().exists())
        switch.set_on(False)
        self.assertFalse(self.path().exists())
        self.assertEqual(counts.state, rc.fresh())


class FileTests(Base):
    def test_the_file_keeps_sums_and_one_open_window_only(self):
        counts = self.make()
        self.feed(counts, T0, 25, served_every=3)  # 09:00-09:24: two closed windows, one open
        saved = json.loads(self.path().read_text())
        day = saved['days']['2026-10-05']
        self.assertEqual(day['models'], {MODEL: [2, 2, 2]})
        self.assertEqual(day['open']['k'], '9-2')
        self.assertEqual(set(day), {'models', 'modes', 'open'})
        raw = self.path().read_text()
        for secret in ('9-0', '9-1', 'p1', str(int(T0))):
            self.assertNotIn(secret, raw)
        self.assertLess(len(raw), 1024)
        # Over a day of readings the file stays small: sums, not readings.
        for w in range(144):
            self.feed(counts, T0 + 3600 + w * 600, 3, served_every=2)
        self.assertLess(len(self.path().read_text()), 1024)

    def test_the_file_round_trips_and_a_bad_file_starts_over(self):
        counts = self.make()
        self.feed(counts, T0, 10, served_every=3)
        self.wall = MIDNIGHT + 900
        self.site.answers = [429]
        counts.tick()
        saved = json.loads(self.path().read_text())
        again = self.make()
        self.assertEqual(again.state, counts.state)
        self.assertEqual(rc.clean(saved), counts.state)
        self.assertEqual(oct(os.stat(self.path()).st_mode & 0o777), oct(0o600))
        self.path().write_text('{"schema": 1, "days": "no"}')
        self.assertEqual(self.make().state['days'], {})
        self.path().write_text('not json')
        with self.assertLogs('bloom.reliability_counts', level='WARNING'):
            self.assertEqual(self.make().state, rc.fresh())

    def test_an_open_window_survives_a_restart(self):
        counts = self.make()
        self.feed(counts, T0, 5, served_every=2)
        again = self.make()  # BloomGauge reopened mid-window
        self.feed(again, T0 + 300, 5, served_every=2)
        self.feed(again, T0 + 600, 1)
        self.assertEqual(
            rows_of(again, T0), [{'model': MODEL, 'online': 2, 'eligible': 2, 'serving': 1}]
        )

    def test_only_two_or_three_days_are_kept_and_their_codes_with_them(self):
        counts = self.make()
        for day in range(5):
            self.feed(counts, at(2026, 10, 1 + day, 9), 3)
        self.assertEqual(sorted(counts.state['days']), ['2026-10-03', '2026-10-04', '2026-10-05'])
        self.site.answers = [429]
        self.wall = at(2026, 10, 6, 0, 15)
        counts.tick()  # 2026-10-04's report: its code pinned
        self.assertEqual(list(counts.state['codes']), ['2026-10-04'])
        self.feed(counts, at(2026, 10, 8, 9), 3)  # two days later: that day is gone, so is its code
        self.assertEqual(counts.state['codes'], {})
        self.assertNotIn('2026-10-04', counts.state['days'])

    def test_windows_are_central_and_ten_minutes(self):
        self.assertEqual(rc.window_of(at(2026, 10, 5, 23, 59)), ('2026-10-05', 23, 5))
        self.assertEqual(rc.window_of(at(2026, 10, 6, 0, 0)), ('2026-10-06', 0, 0))
        self.assertEqual(rc.window_of(at(2026, 10, 6, 0, 10)), ('2026-10-06', 0, 1))
        self.assertEqual(rc.central_day(MIDNIGHT - 1), '2026-10-05')
        self.assertEqual(rc.day_start('2026-10-06'), MIDNIGHT)
        # The night DST ends (Nov 1 2026): hour 1 comes twice; its windows still count once
        # each per key, so the day never exceeds 144 windows.
        self.assertEqual(rc.window_of(at(2026, 11, 1, 1, 30, fold=0))[1], 1)
        self.assertEqual(rc.window_of(at(2026, 11, 1, 1, 30, fold=1))[1], 1)


class DailyCodeTests(unittest.TestCase):
    def test_the_apps_code_is_read_only_for_the_same_day(self):
        import plistlib

        def export(day, code):
            record = {rc.DAILY_CODE_KEY: {'day': day, 'code': code}}
            return mock.Mock(stdout=plistlib.dumps(record))

        today = export('2026-10-06', CODE)
        with mock.patch.object(rc.subprocess, 'run', return_value=today) as run:
            self.assertEqual(rc.app_daily_code('2026-10-06', domain='local.bloom.dashboard'), CODE)
            self.assertIsNone(rc.app_daily_code('2026-10-07', domain='local.bloom.dashboard'))
            self.assertEqual(
                run.call_args[0][0][:3], ['/usr/bin/defaults', 'export', 'local.bloom.dashboard']
            )
        with mock.patch.object(rc.subprocess, 'run', return_value=export('2026-10-06', 'XYZ')):
            self.assertIsNone(rc.app_daily_code('2026-10-06', domain='local.bloom.dashboard'))
        with mock.patch.object(rc.subprocess, 'run', side_effect=OSError()):
            self.assertIsNone(rc.app_daily_code('2026-10-06', domain='local.bloom.dashboard'))
        self.assertIsNone(rc.app_daily_code('2026-10-06', domain=''))  # from source: none

    def test_dedupe(self):
        self.assertEqual(
            rc.dedupe(CODE), hmac.new(CODE.encode('ascii'), b'reliability-v1', 'sha256').hexdigest()
        )


if __name__ == '__main__':
    unittest.main()
