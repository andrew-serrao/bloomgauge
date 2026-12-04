"""Activity log: the event feed, its filters and paging, and the CSV exports."""

import csv
import io
import tempfile
import types
import unittest

import activity_log
import bloom_events
from activity_hours import ActivityHours
from history import History
from optimizer_store import OptimizerStore

START = 1_790_000_000.0
PENDING = frozenset({'recommend.follow', 'recommend.move', 'nomodel.alert', 'nomodel.clear'})


class Clock:
    def __init__(self, now=START):
        self.now = now

    def __call__(self):
        return self.now


class LogCase(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        bloom_events.reset(self.folder.name, clock=self.clock)
        activity_log.reset()
        self.addCleanup(bloom_events.reset)
        self.addCleanup(activity_log.reset)

    def tick(self, seconds=60):
        self.clock.now += seconds

    def emit_some(self):
        bloom_events.emit(
            'darkbloom.cmd',
            kind='switch',
            model='Example-7B',
            why='manager',
            result='ok',
            seconds=41,
        )
        self.tick()
        bloom_events.emit('manager.decide', action='excursion', to='Example-7B', gain=38)
        bloom_events.emit('manager.weigh', model='Example-7B', pay=120, ratio=138)
        self.tick()
        bloom_events.emit('alert.sent', kind='switch', where='mac', result='sent')
        self.tick()
        bloom_events.emit('setting.change', name='notifications', result='ok')


class FeedTests(LogCase):
    def test_newest_first_with_times_and_families(self):
        self.emit_some()
        self.tick()
        data = activity_log.feed(self.clock.now)
        self.assertTrue(data['available'])
        self.assertEqual(
            [e['event'] for e in data['events']],
            ['setting.change', 'alert.sent', 'manager.decide', 'darkbloom.cmd'],
        )
        first = data['events'][-1]
        self.assertEqual(first['kind'], 'models')
        self.assertEqual(first['at'], START)
        self.assertEqual(first['fields']['model'], 'Example-7B')
        self.assertEqual(first['fields']['seconds'], 41)
        self.assertEqual(data['keepDays'], 30)
        self.assertTrue(data['logging'])

    def test_detail_events_wait_until_asked_for(self):
        self.emit_some()
        quiet = activity_log.feed(self.clock.now)
        self.assertNotIn('manager.weigh', [e['event'] for e in quiet['events']])
        activity_log.reset()
        full = activity_log.feed(self.clock.now, detail=True)
        self.assertIn('manager.weigh', [e['event'] for e in full['events']])
        self.assertEqual(full['total'], quiet['total'] + 1)

    def test_a_family_filter_and_counts_for_every_family(self):
        self.emit_some()
        data = activity_log.feed(self.clock.now, kind='manager')
        self.assertEqual([e['event'] for e in data['events']], ['manager.decide'])
        self.assertEqual(
            data['counts'],
            {'models': 1, 'manager': 1, 'stalls': 0, 'alerts': 1, 'app': 1, 'estimates': 0},
        )
        self.assertEqual(
            [f['key'] for f in data['families']],
            ['models', 'manager', 'stalls', 'alerts', 'app', 'estimates'],
        )

    def test_paging_goes_backward_from_the_oldest_shown(self):
        for i in range(7):
            bloom_events.emit('app.action', what='restart', result='ok', seconds=i)
            self.tick()
        first = activity_log.feed(self.clock.now, limit=3)
        self.assertEqual([e['fields']['seconds'] for e in first['events']], [6, 5, 4])
        self.assertTrue(first['more'])
        rest = activity_log.feed(self.clock.now, limit=10, before=first['events'][-1]['at'])
        self.assertEqual([e['fields']['seconds'] for e in rest['events']], [3, 2, 1, 0])
        self.assertFalse(rest['more'])

    def test_paging_goes_on_inside_a_second_with_several_events(self):
        # Nov 9: a page that ended inside a second lost the rest of that second's events.
        for second in range(3):
            for i in range(4):
                bloom_events.emit('app.action', what='restart', result='ok', seconds=second * 4 + i)
            self.tick()
        seen = []
        page = activity_log.feed(self.clock.now, limit=5)
        seen += page['events']
        while page['more']:
            last = seen[-1]['at']
            shown = len([e for e in seen if e['at'] == last])
            page = activity_log.feed(self.clock.now, limit=5, before=last, skip=shown)
            seen += page['events']
        got = [e['fields']['seconds'] for e in seen]
        self.assertEqual(sorted(got), list(range(12)))
        self.assertEqual(len(got), 12)  # each once
        self.assertEqual([e['at'] for e in seen], sorted((e['at'] for e in seen), reverse=True))

    def test_events_older_than_the_keep_are_not_listed(self):
        bloom_events.emit('app.action', what='restart', result='ok', seconds=1)
        self.clock.now += 31 * 86400
        bloom_events.emit('app.action', what='restart', result='ok', seconds=2)
        data = activity_log.feed(self.clock.now)
        self.assertEqual([e['fields']['seconds'] for e in data['events']], [2])

    def test_a_page_is_capped(self):
        data = activity_log.feed(self.clock.now, limit=10**6)
        self.assertEqual(data['events'], [])
        self.assertFalse(data['more'])

    def test_the_read_is_reused_for_a_few_seconds(self):
        bloom_events.emit('app.action', what='restart', result='ok', seconds=1)
        self.assertEqual(activity_log.feed(self.clock.now)['total'], 1)
        bloom_events.emit('app.action', what='restart', result='ok', seconds=2)
        self.assertEqual(activity_log.feed(self.clock.now + 1)['total'], 1)
        self.assertEqual(activity_log.feed(self.clock.now + 30)['total'], 2)

    def test_every_event_in_the_table_has_a_family(self):
        # PENDING: events whose own PR (#130, #131) is not in this branch yet; their wording and
        # family already are, since this branch owns the Activity log's words. Remove from here as
        # each lands (an event on the Mac with no family still fails above).
        known = set(bloom_events.EVENTS) | PENDING
        self.assertEqual(set(bloom_events.EVENTS) - set(activity_log.FAMILY_OF), set())
        self.assertEqual(set(activity_log.FAMILY_OF) - known, set())
        self.assertLessEqual(activity_log.DETAIL, known)

    def test_the_answer_holds_only_what_the_log_guard_allows(self):
        bloom_events.emit('darkbloom.cmd', kind='switch', model='LEAK@example.com', why='x')
        data = activity_log.feed(self.clock.now)
        self.assertNotIn('LEAK', repr(data))
        self.assertEqual(data['events'][0]['fields'], {'kind': 'switch', 'why': 'other'})


class CsvTests(LogCase):
    def rows(self, text):
        return list(csv.reader(io.StringIO(text)))

    def test_the_log_csv_has_everything_oldest_first(self):
        self.emit_some()
        out = activity_log.log_csv(self.clock.now, 'UTC')
        rows = self.rows(out['csv'])
        self.assertEqual(rows[0], ['time', 'family', 'event', 'details'])
        self.assertEqual(out['rows'], 5)  # detail events included
        self.assertEqual(rows[1][1:3], ['models', 'darkbloom.cmd'])
        self.assertIn('model=Example-7B', rows[1][3])
        self.assertIn('seconds=41', rows[1][3])
        self.assertEqual(rows[2][2], 'manager.decide')
        self.assertTrue(rows[1][0].startswith('2026-'))
        self.assertTrue(out['filename'].endswith('.csv'))

    def test_the_csv_time_follows_the_time_zone(self):
        bloom_events.emit('app.action', what='restart', result='ok')
        utc = self.rows(activity_log.log_csv(self.clock.now, 'UTC')['csv'])[1][0]
        la = self.rows(activity_log.log_csv(self.clock.now, 'America/Los_Angeles')['csv'])[1][0]
        self.assertNotEqual(utc, la)
        self.assertTrue(la.endswith(('-07:00', '-08:00')))

    def test_a_bad_time_zone_is_refused(self):
        with self.assertRaises(ValueError):
            activity_log.log_csv(self.clock.now, 'Not/AZone')
        with self.assertRaises(ValueError):
            activity_log.log_csv(self.clock.now, 5)

    def test_the_hours_csv_has_one_row_per_hour_and_model(self):
        history = History(':memory:')
        store = types.SimpleNamespace(h=history)
        hours = ActivityHours(store, lambda: ('a', 'd'), clock=self.clock)
        hour = int(START // 3600) * 3600 - 3600
        with history.lock:
            history.db.execute(
                'INSERT INTO activity_hours(hour,built,ready_min,paid_micro) VALUES(?,?,?,?)',
                (hour, 1, 55, 14500),
            )
            history.db.execute(
                'INSERT INTO activity_hour_models(hour,model,ready_min,paid_micro) '
                'VALUES(?,?,?,?),(?,?,?,?)',
                (hour, 'Example-7B', 50, 14500, hour, 'Other-3B', 5, 0),
            )
            history.db.execute(
                'INSERT INTO activity_hours(hour,built,ready_min) VALUES(?,?,?)',
                (hour + 3600, 1, 0),
            )
            history.db.commit()
        out = activity_log.hours_csv(hours, START + 7200, 'UTC')
        rows = self.rows(out['csv'])
        header = rows[0]
        self.assertEqual(header[0], 'hour')
        self.assertIn('model', header)
        self.assertIn('model_paid_micro', header)
        self.assertEqual(len(set(header)), len(header))  # no column twice
        self.assertEqual(len(rows), 4)  # header, two models of the first hour, the empty hour
        self.assertEqual(out['rows'], 2)
        by = lambda row, name: row[header.index(name)]  # noqa: E731
        self.assertEqual(by(rows[1], 'model'), 'Example-7B')
        self.assertEqual(by(rows[1], 'paid_micro'), '14500')
        self.assertEqual(by(rows[1], 'model_paid_micro'), '14500')
        self.assertEqual(by(rows[3], 'model'), '')


class RouteTests(unittest.TestCase):
    def test_the_collector_serves_the_three_routes(self):
        source = (activity_log.__file__).replace('activity_log.py', 'collector.py')
        text = open(source, encoding='utf-8').read()
        for route in ('/api/activity/log', '/api/activity/hours', '/api/activity/export'):
            self.assertIn("'%s'" % route, text)


if __name__ == '__main__':
    unittest.main()
