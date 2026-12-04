"""Detailed usage data (activity_sharing.py): consent, what a batch holds, the cursors, and
deletion on off. Nothing here touches the network: every test injects the transport."""

import json
import tempfile
import threading
import urllib.error
from types import SimpleNamespace
import unittest
from unittest import mock

import activity_sharing as acts
import bloom_events
from history import History
from optimizer_store import OptimizerStore
import test_remote
import test_usage_http

NOW = 1_793_000_000  # an hour start plus some: see HOUR_START
HOUR_START = (NOW // 3600) * 3600


class Collector:
    def __init__(self):
        self.history = History(':memory:')
        self.optimizer = SimpleNamespace(store=OptimizerStore(self.history))
        self.lock = threading.Lock()
        self.hardware = {'chip': 'Apple M5 Pro', 'memoryTotalGB': 48.0}
        self.usage = SimpleNamespace(version='1.65.0')
        self.pay_sharing = SimpleNamespace(darkbloom_version=lambda: '0.10.3')
        self.history.cache('setup-v1', {'completed': True})

    def demand_identity(self):
        return 'acct', 'dev'


class Transport:
    def __init__(self, *statuses):
        self.statuses = list(statuses)
        self.calls = []

    def __call__(self, method, url, body, headers, timeout):
        self.calls.append((method, url, json.loads(body), headers))
        return self.statuses.pop(0) if self.statuses else 200


MACHINE = {'modelId': 'Mac17,8', 'gpuCores': 20, 'formFactor': 'laptop'}


def make(transport=None, events=None, hours=None, clock=None, enabled=True, paid_hour=None, live=None):
    collector = Collector()
    clock = clock or [NOW]
    sharing = acts.ActivitySharing(
        collector,
        enabled=enabled,
        transport=transport or Transport(),
        now=lambda: clock[0],
        events=events or (lambda after, until, limit: []),
        hours=hours or (lambda hour_from, cursor, limit: []),
        machine=lambda: MACHINE,
        paid_hour=paid_hour or (lambda: None),
        live=live or (lambda now: None),
    )
    collector.activity_sharing = sharing
    return sharing, collector, clock


class Consent(unittest.TestCase):
    def test_nothing_read_or_sent_before_setup_and_the_default(self):
        sharing, collector, _ = make(events=lambda *a: self.fail('read before consent'))
        collector.history.cache('setup-v1', {'completed': False})
        self.assertIsNone(sharing.choice())
        sharing.tick()
        self.assertEqual(sharing.transport.calls, [])

    def test_new_install_agree_turns_it_on_and_retires_the_card(self):
        sharing, _, _ = make()
        status = sharing.agree()
        self.assertTrue(status['on'])
        self.assertFalse(status['ask'])
        self.assertTrue(sharing.retired())

    def test_card_answer_never_changes_an_earlier_choice(self):
        sharing, _, _ = make()
        sharing.answer(False)
        self.assertFalse(sharing.answer(True)['on'])
        self.assertFalse(sharing.agree()['on'])
        self.assertTrue(sharing.set_on(True)['on'])  # only the switch can

    def test_phone_may_only_turn_it_off(self):
        sharing, _, _ = make()
        with self.assertRaises(acts.SharingError):
            sharing.action({'enabled': True}, remote=True)
        with self.assertRaises(acts.SharingError):
            sharing.action({'answer': False}, remote=True)
        sharing.set_on(True)
        self.assertFalse(sharing.action({'enabled': False}, remote=True)['on'])
        self.assertFalse(sharing.status(remote=True)['ask'])
        for bad in ({}, {'enabled': 'yes'}, {'enabled': True, 'answer': True}, {'other': True}, []):
            with self.assertRaises(ValueError):
                sharing.action(bad)

    def test_setup_preview_keeps_and_sends_nothing(self):
        sharing, _, _ = make(enabled=False)
        self.assertFalse(sharing.agree()['on'])
        with self.assertRaises(acts.SharingError):
            sharing.set_on(True)
        self.assertFalse(sharing.status()['available'])

    def test_an_updated_install_is_on_and_sends_at_once_then_is_told(self):
        read = []
        sharing, _, clock = make(events=lambda after, until, limit: read.append(after) or [])
        status = sharing.status()
        self.assertEqual((status['on'], status['ask'], status['noticeKind']), (True, True, 'new'))
        sharing.tick()
        self.assertEqual(read, [NOW])  # from the moment it turned on, not before
        clock[0] = NOW + 600
        status = sharing.action({'notice': True})
        self.assertEqual((status['on'], status['ask']), (True, False))
        self.assertTrue(sharing.retired())
        self.assertFalse(sharing.set_on(False)['on'])  # its Turn off is the switch
        sharing.apply_default()
        self.assertFalse(sharing.on())  # and the default never turns it back on
        for bad in ({'notice': False}, {'notice': 'yes'}):
            with self.assertRaises(ValueError):
                sharing.action(bad)
        with self.assertRaises(acts.SharingError):
            sharing.action({'notice': True}, remote=True)

    def test_nothing_on_by_default_before_setup_finishes(self):
        sharing, collector, _ = make()
        collector.history.cache('setup-v1', {'completed': False})
        self.assertFalse(sharing.status()['on'])
        self.assertIsNone(sharing.choice())

    def test_an_earlier_no_to_sharing_is_on_too_with_a_changed_notice(self):
        for said_no in (
            lambda c: setattr(c, 'feature_counts', SimpleNamespace(state={'choice': 'off'})),
            lambda c: setattr(c.pay_sharing, 'choice', lambda: 'off'),
            lambda c: c.history.cache(acts.feature_counts.USAGE_INVITATION_KEY, {'state': 'declined'}),
        ):
            sharing, collector, _ = make()
            said_no(collector)
            self.assertTrue(sharing.declined_before())
            status = sharing.status()
            self.assertEqual((status['on'], status['ask'], status['noticeKind']), (True, True, 'changed'))
            self.assertIs(status['past'], False)
            sharing.events = lambda *a: self.fail('read before its notice')
            sharing.tick()
            self.assertEqual(sharing.transport.calls, [])
            read, hours_from = [], []
            sharing.events = lambda after, until, limit: read.append(after) or []
            sharing.hours = lambda hour_from, cursor, limit: hours_from.append(hour_from) or []
            sharing.now = lambda: NOW + 900
            sharing.notice()
            sharing.tick()
            self.assertEqual(read, [NOW + 900])  # only what happens after its notice
            self.assertEqual(hours_from, [HOUR_START + 3600])  # never the week before it

    def test_with_default_after_no_off_an_earlier_no_stays_off(self):
        with mock.patch.object(acts, 'DEFAULT_AFTER_NO', False):
            sharing, collector, _ = make()
            collector.feature_counts = SimpleNamespace(state={'choice': 'off'})
            status = sharing.status()
            self.assertEqual((status['on'], status['ask']), (False, False))
            self.assertTrue(sharing.retired())
            self.assertTrue(sharing.set_on(True)['on'])  # the person's own switch still can

    def test_a_yes_elsewhere_does_not_count_as_a_no(self):
        sharing, collector, _ = make()
        collector.feature_counts = SimpleNamespace(state={'choice': 'on'})
        collector.pay_sharing.choice = lambda: None
        self.assertFalse(sharing.declined_before())
        self.assertEqual(sharing.status()['noticeKind'], 'new')

    def test_card_waits_for_setup_and_its_turn(self):
        sharing, collector, _ = make()
        collector.history.cache('setup-v1', {'completed': False})
        self.assertFalse(sharing.show())
        collector.history.cache('setup-v1', {'completed': True})
        earn = SimpleNamespace(enabled=True, available=True, lock=threading.Lock(),
                               state={'closed': False, 'closedAt': None})
        collector.earn_more_card = earn
        self.assertFalse(sharing.show())  # Earn more is ahead of it and still open
        earn.state = {'closed': True, 'closedAt': NOW - 3 * 86400}
        self.assertTrue(sharing.show())


class Sending(unittest.TestCase):
    def events(self, rows):
        seen = []

        def read(after, until, limit):
            seen.append((after, until, limit))
            return [r for r in rows if after < r[0] <= until][:limit]

        read.seen = seen
        return read

    def test_first_batch_has_only_events_after_the_yes_and_the_mac_class(self):
        rows = [(NOW - 10, 'mode.change', {'from': 'off', 'to': 'on'}),
                (NOW + 30, 'manager.decide', {'action': 'hold', 'gain': 12}),
                (NOW + 30, 'manager.weigh', {'model': 'qwen3.6-35b', 'pay': 41}),
                (NOW + 58, 'alert.sent', {'kind': 'switch'})]  # not settled yet at NOW + 60
        sharing, _, clock = make(events=self.events(rows))
        sharing.agree()
        clock[0] = NOW + 60
        sharing.tick()
        (method, url, body, headers), = sharing.transport.calls
        self.assertEqual((method, url), ('POST', acts.ENDPOINT))
        self.assertTrue(headers['Authorization'].startswith('Bearer '))
        self.assertNotIn(headers['Authorization'][7:], json.dumps(body))
        self.assertEqual([(e['t'], e['n'], e['e']) for e in body['events']],
                         [(NOW + 30, 0, 'manager.decide'), (NOW + 30, 1, 'manager.weigh')])
        self.assertEqual(body['mac'], {**MACHINE, 'chip': 'M5 Pro', 'memoryGb': 48,
                                       'osMajor': body['mac']['osMajor'], 'appVersion': '1.65.0',
                                       'darkbloomVersion': '0.10.3', 'test': False})
        self.assertEqual(set(body), {'schema', 'activityId', 'mac', 'events', 'hours'})
        # The next send starts after the settled moment, so the 58 s event goes then.
        clock[0] = NOW + 60 + acts.SEND_SECONDS
        sharing.tick()
        self.assertEqual([e['e'] for e in sharing.transport.calls[1][2]['events']], ['alert.sent'])

    def test_a_newly_paid_hour_goes_as_soon_as_it_is_built(self):
        built = {}  # hour -> (built, paid_micro)
        newest = [None]

        def hours(hour_from, cursor, limit):
            rows = sorted((b, h, p) for h, (b, p) in built.items() if h >= hour_from and (b, h) > tuple(cursor))
            return [(b, {'hour': h, 'schema': 1, 'paid_micro': p, 'models': []}) for b, h, p in rows][:limit]

        sharing, collector, clock = make(hours=hours, paid_hour=lambda: newest[0])
        sharing.agree()
        built[HOUR_START] = (NOW + 10, 900)
        newest[0] = HOUR_START
        clock[0] = NOW + 30
        sharing.tick()
        self.assertEqual(len(sharing.transport.calls), 1)
        self.assertEqual(collector.history.cache(acts.CACHE_KEY)['paidHourSent'], HOUR_START)
        # The next hour is built with its pay not covered yet: it waits for the hourly send.
        built[HOUR_START + 3600] = (NOW + 400, None)
        clock[0] = NOW + 500
        sharing.tick()
        self.assertEqual(len(sharing.transport.calls), 1)
        # Its pay is covered on a rebuild: it goes at once, not at NOW + 30 + SEND_SECONDS.
        built[HOUR_START + 3600] = (NOW + 1000, 1200)
        newest[0] = HOUR_START + 3600
        clock[0] = NOW + 1010
        sharing.tick()
        self.assertEqual(len(sharing.transport.calls), 2)
        self.assertEqual([h['hour'] for h in sharing.transport.calls[1][2]['hours']], [HOUR_START + 3600])
        self.assertEqual(collector.history.cache(acts.CACHE_KEY)['nextAt'], NOW + 1010 + acts.SEND_SECONDS)
        # The same hour rebuilt again is not new: nothing until the hourly send.
        built[HOUR_START + 3600] = (NOW + 1600, 1250)
        clock[0] = NOW + 1700
        sharing.tick()
        self.assertEqual(len(sharing.transport.calls), 2)

    def test_a_new_paid_hour_waits_out_the_gap_and_a_failure(self):
        built = {HOUR_START: NOW + 10}
        newest = [HOUR_START]

        def hours(hour_from, cursor, limit):
            rows = sorted((b, h) for h, b in built.items() if (b, h) > tuple(cursor))
            return [(b, {'hour': h, 'schema': 1, 'paid_micro': 5, 'models': []}) for b, h in rows][:limit]

        sharing, collector, clock = make(transport=Transport(200, 503, 200), hours=hours,
                                         paid_hour=lambda: newest[0])
        sharing.agree()
        clock[0] = NOW + 30
        sharing.tick()
        built[HOUR_START + 3600] = NOW + 40
        newest[0] = HOUR_START + 3600
        clock[0] = NOW + 30 + acts.EARLY_GAP_SECONDS - 1
        sharing.tick()
        self.assertEqual(len(sharing.transport.calls), 1)  # under the gap
        clock[0] += 1
        sharing.tick()
        self.assertEqual(len(sharing.transport.calls), 2)  # 503
        clock[0] += 30
        sharing.tick()
        self.assertEqual(len(sharing.transport.calls), 2)  # a failure keeps its own retry wait
        clock[0] += 30
        sharing.tick()
        self.assertEqual(len(sharing.transport.calls), 3)
        self.assertEqual(collector.history.cache(acts.CACHE_KEY)['paidHourSent'], HOUR_START + 3600)

    def test_live_pay_every_5_minutes_once_the_service_knows_the_id(self):
        rows = [(NOW + 1, 'mode.change', {'from': 'off', 'to': 'on'})]
        window = {'model': 'qwen3.6-35b', 'loaded_min': 45, 'paid_micro': 900, 'paid_jobs': 3, 'max_job_micro': 5000}
        asked = []
        sharing, _, clock = make(transport=Transport(200, 200, 200, 404, 200), events=self.events(rows),
                                 live=lambda now: asked.append(now) or (int(now) - 120, [window]))
        sharing.agree()
        clock[0] = NOW + 30
        sharing.tick_live()
        self.assertEqual(asked, [])  # no batch has made the ID known yet
        sharing.tick()
        sharing.tick_live()
        (method, url, body, headers) = sharing.transport.calls[1]
        self.assertEqual((method, url), ('POST', acts.LIVE_ENDPOINT))
        self.assertEqual(body['until'], NOW + 30 - 120)
        self.assertEqual(body['models'], [{**window, 'max_job_micro': 900}])  # never over the total
        self.assertEqual(set(body), {'schema', 'activityId', 'mac', 'until', 'models'})
        clock[0] += acts.LIVE_SECONDS - 1
        sharing.tick_live()
        self.assertEqual(len(sharing.transport.calls), 2)
        clock[0] += 1
        sharing.tick_live()
        self.assertEqual(len(sharing.transport.calls), 3)
        clock[0] += acts.LIVE_SECONDS
        sharing.tick_live()  # 404: a service without it yet waits an hour
        clock[0] += acts.LIVE_SECONDS
        sharing.tick_live()
        self.assertEqual(len(sharing.transport.calls), 4)
        sharing.set_on(False)
        clock[0] += acts.LIVE_UNKNOWN_SECONDS
        sharing.tick_live()
        self.assertEqual([c[1] for c in sharing.transport.calls].count(acts.LIVE_ENDPOINT), 3)

    def test_own_shared_leaves_out_hours_from_before_this_mac_started_sending(self):
        # Nov 9: a Mac that started "from now on" (an earlier no, on by default, notice seen) never
        # sent its earlier hours, yet they were taken out of Macs like yours' rows.
        import activity_hours

        sharing, collector, clock = make()
        collector.activity_hours = activity_hours.ActivityHours(
            collector.optimizer.store, lambda: ('acct', 'dev'), clock=lambda: clock[0]
        )
        db = collector.history.db

        def add(hour, micro):
            db.execute('INSERT INTO activity_hours(hour,built,schema,paid_micro) VALUES(?,?,?,?)',
                       (hour, hour + 4200, 1, micro))  # fmt: skip
            db.execute('INSERT INTO activity_hour_models(hour,model,ready_min,loaded_min,paid_micro) '
                       'VALUES(?,?,?,?,?)', (hour, 'm', 60, 60, micro))  # fmt: skip
            db.commit()

        old = HOUR_START - 5 * 3600
        add(old, 50_000)
        collector.history.cache(acts.feature_counts.USAGE_INVITATION_KEY, {'state': 'declined'})
        sharing.apply_default()
        sharing.notice()
        new = sharing._record()['hoursAfter']
        self.assertGreater(new, old)
        add(new, 70_000)
        clock[0] = new + 4300
        with sharing.lock:  # as after a send that carried the new hour
            sharing._save({**sharing._record(), 'hoursCursor': [new + 4200, new], 'lastSentAt': clock[0]})
        self.assertEqual(sharing.own_shared('m', None)[0], {new: (0.07, 1.0)})

    def test_own_shared_names_the_live_send_a_file_used_and_nothing_while_off(self):
        rows = [(NOW + 1, 'mode.change', {'from': 'off', 'to': 'on'})]
        window = {'model': 'm', 'loaded_min': 45, 'paid_micro': 900, 'paid_jobs': 3, 'max_job_micro': 500}
        sharing, _, clock = make(events=self.events(rows), live=lambda now: (int(now) - 45, [window]))
        sharing.agree()
        clock[0] = NOW + 30
        sharing.tick()
        sharing.tick_live()  # sent at NOW + 30
        clock[0] += acts.LIVE_SECONDS
        window['paid_micro'] = 1200
        sharing.tick_live()  # sent at NOW + 330
        self.assertEqual(sharing.own_shared('m', NOW + 100), ({}, (0.0009, 0.75)))  # built before the second
        self.assertEqual(sharing.own_shared('m', NOW + 400)[1], (0.0012, 0.75))
        self.assertIsNone(sharing.own_shared('m', NOW + 30 + acts.LIVE_MAX_AGE + 400)[1])  # too old for that file
        self.assertIsNone(sharing.own_shared('other', NOW + 400)[1])
        sharing.set_on(False)
        self.assertEqual(sharing.own_shared('m', NOW + 400), ({}, None))

    def test_failure_keeps_the_cursor_and_retries_sooner(self):
        rows = [(NOW + 1, 'mode.change', {'from': 'off', 'to': 'on'})]
        sharing, _, clock = make(transport=Transport(503, None, 200), events=self.events(rows))
        sharing.agree()
        clock[0] = NOW + 30
        sharing.tick()
        clock[0] += 59
        sharing.tick()  # not yet: 60 s after the first failure
        self.assertEqual(len(sharing.transport.calls), 1)
        clock[0] += 1
        sharing.tick()
        clock[0] += 300
        sharing.tick()
        self.assertEqual(len(sharing.transport.calls), 3)
        self.assertEqual(sharing.transport.calls[2][2]['events'], sharing.transport.calls[0][2]['events'])

    def test_refused_batch_moves_on_and_unknown_id_gets_a_new_one(self):
        rows = [(NOW + 1, 'mode.change', {'from': 'off', 'to': 'on'}),
                (NOW + 4000, 'mode.change', {'from': 'on', 'to': 'off'})]
        sharing, collector, clock = make(transport=Transport(400, 403, 200), events=self.events(rows))
        sharing.agree()
        first = collector.history.cache(acts.CACHE_KEY)['id']
        clock[0] = NOW + 30
        sharing.tick()  # 400: dropped, not sent again
        clock[0] = NOW + 4100
        sharing.tick()  # 403: the service doesn't know the ID
        second = collector.history.cache(acts.CACHE_KEY)['id']
        self.assertNotEqual(first, second)
        clock[0] += acts.SEND_SECONDS
        sharing.tick()
        self.assertEqual(len(sharing.transport.calls), 2)  # both were given up: nothing to resend
        self.assertTrue(sharing.on())

    def test_long_backlog_ends_between_seconds(self):
        rows = [(NOW + 1 + i // 3, 'request.watch', {'running': i}) for i in range(acts.MAX_EVENTS + 5)]
        sharing, _, clock = make(events=self.events(rows))
        sharing.agree()
        clock[0] = NOW + 1000
        sharing.tick()
        body = sharing.transport.calls[0][2]
        last = body['events'][-1]['t']
        self.assertLess(len(body['events']), acts.MAX_EVENTS)
        self.assertEqual(sum(1 for e in body['events'] if e['t'] == last), 3)
        clock[0] += 60  # a backlog sends again after a minute
        sharing.tick()
        self.assertEqual(sharing.transport.calls[1][2]['events'][0]['t'], last + 1)

    def test_body_stays_under_the_limit(self):
        rows = [(NOW + 1 + i, 'manager.weigh', {'model': 'm' * 90, 'why': 'other'}) for i in range(399)]
        sharing, _, clock = make(events=self.events(rows))
        sharing.agree()
        clock[0] = NOW + 1000
        with mock.patch.object(acts, 'MAX_BODY', 8000):
            sharing.tick()
        body = sharing.transport.calls[0][2]
        self.assertLessEqual(len(acts.ActivitySharing._encode(body)), 8000)
        clock[0] += 60
        sharing.tick()
        self.assertEqual(sharing.transport.calls[1][2]['events'][0]['t'], body['events'][-1]['t'] + 1)

    def test_snapshots_go_from_the_week_before_the_yes_and_again_when_rebuilt(self):
        asked = []
        built = {}  # hour -> built

        def hours(hour_from, cursor, limit):
            asked.append((hour_from, tuple(cursor)))
            rows = sorted((b, h) for h, b in built.items() if h >= hour_from and (b, h) > tuple(cursor))
            return [(b, {'hour': h, 'schema': 1, 'models': []}) for b, h in rows][:limit]

        sharing, _, clock = make(hours=hours)
        built.update({acts.PAST_EPOCH - 3600: NOW - 90000, HOUR_START - 3600: NOW - 2000})  # before the yes
        sharing.agree()
        self.assertIs(sharing.status()['past'], True)  # the notice says so
        built.update({HOUR_START: NOW + 100, HOUR_START + 3600: NOW + 4000, HOUR_START + 7200: NOW + 7600})
        clock[0] = NOW + 8000
        sharing.tick()
        # NOW is under a week past the pay epoch: the past goes back to the epoch, not before.
        self.assertEqual(asked, [(acts.PAST_EPOCH, (0, 0))])
        self.assertEqual([h['hour'] for h in sharing.transport.calls[0][2]['hours']],
                         [HOUR_START - 3600, HOUR_START, HOUR_START + 3600, HOUR_START + 7200])
        built[HOUR_START + 3600] = NOW + 8100  # rebuilt: late credits
        clock[0] += acts.SEND_SECONDS
        sharing.tick()
        self.assertEqual(asked[-1], (acts.PAST_EPOCH, (NOW + 7600, HOUR_START + 7200)))
        self.assertEqual([h['hour'] for h in sharing.transport.calls[1][2]['hours']], [HOUR_START + 3600])

    def test_a_mac_sharing_from_before_sends_the_week_before_once(self):
        asked = []
        sharing, collector, clock = make(hours=lambda f, c, l: asked.append((f, tuple(c))) or [])
        sharing.agree()
        old = {k: v for k, v in collector.history.cache(acts.CACHE_KEY).items() if k != 'past'}
        old.update(hoursAfter=HOUR_START + 3600, hoursCursor=[NOW + 50, HOUR_START + 3600])  # 1.65.0/1.65.1
        collector.history.cache(acts.CACHE_KEY, old)
        clock[0] = NOW + 30
        sharing.tick()
        self.assertEqual(asked[-1], (acts.PAST_EPOCH, (0, 0)))
        self.assertIs(collector.history.cache(acts.CACHE_KEY)['past'], True)
        clock[0] += acts.SEND_SECONDS
        sharing.tick()
        self.assertEqual(asked[-1][1], (0, 0))  # nothing came, so the cursor stays; it never starts over again
        self.assertEqual(len([a for a in asked if a[0] == acts.PAST_EPOCH]), 2)
        # After an earlier no: stays forward-only.
        collector.history.cache(acts.CACHE_KEY, {**old, 'afterNo': True, 'noticedAt': NOW})
        clock[0] += acts.SEND_SECONDS
        sharing.tick()
        self.assertEqual(asked[-1], (HOUR_START + 3600, (NOW + 50, HOUR_START + 3600)))
        self.assertIs(collector.history.cache(acts.CACHE_KEY)['past'], False)

    def test_the_past_reaches_a_week_back_at_most(self):
        later = acts.PAST_EPOCH + 30 * 86400 + 1234
        self.assertEqual(acts.ActivitySharing._past_from(later), acts.PAST_EPOCH + 23 * 86400)
        self.assertEqual(acts.ActivitySharing._past_from(acts.PAST_EPOCH + 3 * 86400), acts.PAST_EPOCH)

    def test_a_long_past_goes_over_sends_a_minute_apart(self):
        built = {acts.PAST_EPOCH + i * 3600: NOW - 50000 + i for i in range(30)}

        def hours(hour_from, cursor, limit):
            rows = sorted((b, h) for h, b in built.items() if h >= hour_from and (b, h) > tuple(cursor))
            return [(b, {'hour': h, 'schema': 1, 'models': []}) for b, h in rows][:limit]

        sharing, collector, clock = make(hours=hours)
        sharing.agree()
        clock[0] = NOW + 30
        sharing.tick()
        self.assertEqual(len(sharing.transport.calls[0][2]['hours']), acts.MAX_HOURS)
        self.assertEqual(collector.history.cache(acts.CACHE_KEY)['nextAt'], NOW + 30 + 60)
        clock[0] += 60
        sharing.tick()
        self.assertEqual(len(sharing.transport.calls[1][2]['hours']), 30 - acts.MAX_HOURS)
        self.assertEqual(collector.history.cache(acts.CACHE_KEY)['nextAt'], clock[0] + acts.SEND_SECONDS)

    def test_hours_past_the_services_week_are_skipped_after_a_long_time_offline(self):
        asked = []

        def hours(hour_from, cursor, limit):
            asked.append(hour_from)
            return []

        sharing, _, clock = make(hours=hours)
        sharing.agree()
        clock[0] = NOW + 10 * 86400
        sharing.tick()
        self.assertEqual(asked, [acts.ActivitySharing._past_from(NOW + 10 * 86400)])

    def test_test_build_sends_marked_as_test(self):
        with mock.patch('installation.test_build', return_value=True):
            sharing, _, clock = make(events=self.events([(NOW + 1, 'mode.change', {'to': 'on'})]))
        sharing.agree()  # its setup screen has no usage line: on by default with the notice
        sharing.notice()
        clock[0] = NOW + 30
        sharing.tick()
        self.assertIs(sharing.transport.calls[0][2]['mac']['test'], True)


class Off(unittest.TestCase):
    def test_off_stops_at_once_and_deletes_until_confirmed(self):
        rows = [(NOW + 1, 'mode.change', {'to': 'on'})]
        transport = Transport(200, None, 503, 204)
        sharing, collector, clock = make(transport=transport, events=lambda a, u, l: [r for r in rows if a < r[0] <= u])
        sharing.agree()
        ident = collector.history.cache(acts.CACHE_KEY)['id']
        clock[0] = NOW + 30
        sharing.tick()
        sharing.set_on(False)
        self.assertFalse(sharing.on())
        for _ in range(3):
            clock[0] += 60
            sharing.tick()
        methods = [(c[0], c[2].get('activityId')) for c in transport.calls]
        self.assertEqual(methods, [('POST', ident)] + [('DELETE', ident)] * 3)
        self.assertEqual(sharing._owed(collector.history.cache(acts.CACHE_KEY)), [])
        clock[0] += 60
        sharing.tick()
        self.assertEqual(len(transport.calls), 4)  # confirmed: nothing more

    def test_off_before_any_send_owes_nothing_and_on_again_is_a_new_id(self):
        sharing, collector, _ = make()
        sharing.agree()
        first = collector.history.cache(acts.CACHE_KEY)['id']
        sharing.set_on(False)
        self.assertEqual(collector.history.cache(acts.CACHE_KEY)['owed'], [])
        sharing.set_on(True)
        self.assertNotEqual(collector.history.cache(acts.CACHE_KEY)['id'], first)

    def test_off_after_a_send_with_no_answer_still_deletes(self):
        # Nov 9: the first send timed out (the service may have stored it), then Turn off: no
        # deletion was owed because none had been confirmed.
        rows = [(NOW + 1, 'mode.change', {'to': 'on'})]
        transport = Transport(None, 204)
        sharing, collector, clock = make(transport=transport, events=lambda a, u, l: [r for r in rows if a < r[0] <= u])
        sharing.agree()
        ident = collector.history.cache(acts.CACHE_KEY)['id']
        clock[0] = NOW + 30
        sharing.tick()
        sharing.set_on(False)
        self.assertEqual([o['id'] for o in collector.history.cache(acts.CACHE_KEY)['owed']], [ident])
        clock[0] += 60
        sharing.tick()
        self.assertEqual([(c[0], c[2].get('activityId')) for c in transport.calls], [('POST', ident), ('DELETE', ident)])
        self.assertEqual(sharing._owed(collector.history.cache(acts.CACHE_KEY)), [])

    def test_a_send_that_lands_after_off_is_deleted_too(self):
        rows = [(NOW + 1, 'mode.change', {'to': 'on'})]
        holder = {}

        class Racing(Transport):
            def __call__(self, method, url, body, headers, timeout):
                if method == 'POST' and 'off' not in holder:
                    holder['off'] = True
                    holder['sharing'].set_on(False)  # the switch, while the POST is out
                return super().__call__(method, url, body, headers, timeout)

        transport = Racing(200, 204)
        sharing, collector, clock = make(transport=transport, events=lambda a, u, l: [r for r in rows if a < r[0] <= u])
        holder['sharing'] = sharing
        sharing.agree()
        clock[0] = NOW + 30
        sharing.tick()
        self.assertEqual(len(sharing._owed(collector.history.cache(acts.CACHE_KEY))), 1)
        clock[0] += 60
        sharing.tick()
        self.assertEqual(transport.calls[-1][0], 'DELETE')


class Readers(unittest.TestCase):
    def test_events_between_leaves_out_request_ids(self):
        with tempfile.TemporaryDirectory() as folder:
            bloom_events.reset(folder, clock=lambda: NOW)
            bloom_events.emit('pick.received', model='Example-7B', **{'from': 'mac'}, confirm='yes', req='83df8202')
            found = bloom_events.events_between(NOW - 1, NOW)
            bloom_events.reset(None)
        (seconds, name, fields), = found
        self.assertEqual((seconds, name), (NOW, 'pick.received'))
        self.assertNotIn('req', fields)
        self.assertEqual(fields['model'], 'Example-7B')

    def test_snapshot_rows_send_the_snapshot_columns_in_build_order(self):
        import activity_hours

        collector = Collector()
        store = collector.optimizer.store
        activity_hours.ActivityHours(store, lambda: ('', ''))
        def hour_row(hour, built):
            values = {n: None for n in activity_hours.HOUR_FIELDS}
            values.update(hour=hour, built=built, schema=1, ready_min=58, paid_micro=1500, chip='M5 Pro',
                          memory_gb=48, app_version='1.65.0')
            return tuple(values[n] for n in activity_hours.HOUR_FIELDS)

        def model_row(hour, model):
            values = {n: None for n in activity_hours.MODEL_FIELDS}
            values.update(hour=hour, model=model, ready_min=58, loaded_min=60, paid_jobs=11, paid_micro=1500)
            return tuple(values[n] for n in activity_hours.MODEL_FIELDS)

        db = store.h.db
        marks = lambda n: ','.join('?' * n)
        for hour, built in ((HOUR_START - 7200, NOW + 20), (HOUR_START - 3600, NOW + 10), (HOUR_START, NOW + 20)):
            db.execute('INSERT INTO activity_hours VALUES(%s)' % marks(len(activity_hours.HOUR_FIELDS)), hour_row(hour, built))
            db.execute('INSERT INTO activity_hour_models VALUES(%s)' % marks(len(activity_hours.MODEL_FIELDS)),
                       model_row(hour, 'qwen3.6-35b'))
        db.execute('INSERT INTO activity_hour_models VALUES(%s)' % marks(len(activity_hours.MODEL_FIELDS)),
                   model_row(HOUR_START, 'bad model name'))
        found = acts.snapshot_rows(store, HOUR_START - 3600, [0, 0], 10)
        self.assertEqual([(b, h['hour']) for b, h in found], [(NOW + 10, HOUR_START - 3600), (NOW + 20, HOUR_START)])
        first = found[0][1]
        self.assertEqual(set(first) - {'hour', 'schema', 'models'}, set(acts.HOUR_SENT))
        for gone in ('built', 'chip', 'memory_gb', 'app_version'):
            self.assertNotIn(gone, first)
        self.assertEqual((first['ready_min'], first['paid_micro'], first['cpu_avg']), (58, 1500, None))
        self.assertEqual(first['models'], [{'model': 'qwen3.6-35b', **{n: None for n in acts.MODEL_SENT},
                                            'ready_min': 58, 'loaded_min': 60, 'paid_jobs': 11, 'paid_micro': 1500}])
        self.assertEqual([m['model'] for m in found[1][1]['models']], ['qwen3.6-35b'])
        self.assertEqual([h['hour'] for _, h in acts.snapshot_rows(store, 0, [NOW + 20, HOUR_START - 7200], 10)], [HOUR_START])
        self.assertEqual(acts.snapshot_rows(SimpleNamespace(h=None), 0, [0, 0], 10), [])


class Routes(test_remote.RemoteHTTPBase):
    """GET and POST /api/activity-sharing on the Mac and the phone, and the setup screen's Agree."""

    def setUp(self):
        super().setUp()
        self.c = self.local.RequestHandlerClass.collector
        self.local.RequestHandlerClass.session_token = ''
        self.c.usage.close()
        self.c.usage.reporter = test_usage_http.FakeReporter()
        self.site = Transport()
        self.c.activity_sharing.transport = self.site
        self.c.feature_counts.transport = mock.Mock(side_effect=AssertionError('counts sent'))
        self.c.pay_sharing.transport = mock.Mock(side_effect=AssertionError('pay sent'))
        turn = mock.patch.object(acts.one_time_cards, 'waiting', return_value=False)
        turn.start()
        self.addCleanup(turn.stop)
        self.write = {'Content-Type': 'application/json', 'X-Bloom-Action': 'activity-sharing'}
        self.origin = {'Origin': 'https://' + self.headers['Host']}

    def tearDown(self):
        self.local.RequestHandlerClass.setup_preview = False
        self.c.close()
        super().tearDown()
        self.c.history.close()

    def get(self, phone=False):
        server, headers = (self.phone, self.headers) if phone else (self.local, None)
        with self.read(server, acts.ACTION_PATH, headers) as response:
            return json.load(response)

    def post(self, data, phone=False, path=acts.ACTION_PATH, headers=None):
        server = self.phone if phone else self.local
        headers = {**(headers or self.write), **({**self.headers, **self.origin} if phone else {})}
        with self.read(server, path, headers, json.dumps(data).encode()) as response:
            return json.load(response)

    def test_a_new_installs_agree_turns_it_on_and_sends_nothing_yet(self):
        self.c.history.cache('setup-v1', {'completed': False})
        self.assertFalse(self.get()['on'])
        setup = {'Content-Type': 'application/json', 'X-Bloom-Action': 'setup'}
        self.post({'action': 'complete', 'understood': True}, path='/api/setup', headers=setup)
        view = self.get()
        self.assertEqual((view['on'], view['ask']), (True, False))
        self.assertEqual(self.site.calls, [])

    def test_the_notice_is_seen_from_the_mac_only(self):
        self.c.history.cache('setup-v1', {'completed': True})
        view = self.get()
        self.assertEqual((view['on'], view['ask']), (True, True))
        with self.assertRaises(urllib.error.HTTPError) as refused:
            self.post({'notice': True}, phone=True)
        self.assertEqual(refused.exception.code, 403)
        self.assertFalse(self.get(phone=True)['ask'])
        view = self.post({'notice': True})
        self.assertEqual((view['on'], view['ask']), (True, False))

    def test_the_switch_needs_its_action_header_and_the_phone_may_only_turn_it_off(self):
        self.denied(self.local, acts.ACTION_PATH, {'Content-Type': 'application/json'}, b'{"enabled":true}')
        self.assertTrue(self.post({'enabled': True})['on'])
        with self.assertRaises(urllib.error.HTTPError) as refused:
            self.post({'enabled': True}, phone=True)
        self.assertEqual(refused.exception.code, 403)
        self.assertFalse(self.post({'enabled': False}, phone=True)['on'])
        with self.assertRaises(urllib.error.HTTPError) as bad:
            self.post({'enabled': 'yes'})
        self.assertEqual(bad.exception.code, 400)

    def test_the_setup_preview_has_no_switch(self):
        self.local.RequestHandlerClass.setup_preview = True
        view = self.get()
        self.assertEqual((view['available'], view['on'], view['ask']), (False, False, False))
        self.denied(self.local, acts.ACTION_PATH, self.write, b'{"enabled":true}')


if __name__ == '__main__':
    unittest.main()
