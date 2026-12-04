"""Serving verification (hotfix, Oct 8): after Darkbloom 0.9.18 updated and restarted itself,
some Macs stayed "Serving verification pending" for a day with no work. The stall ladder's
verify restart (stall_recovery.verify_due, StallControl.verify_check): restarts of the same model
for a fresh session (two, 15 minutes apart, for a stalled App Attest call, a check outside the
login session or runtime_verified false; up to four for plain pending, 1 h, 2 h and 4 h apart:
Oct 11 user report), then one ordinary notice and none for a day. In every mode: the Manager's
stall restart path, and Darkbloom Autopilot's `darkbloom restart` (no --model)."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import guardian_modes as gm
import guardian_shadow as gs
import stall_recovery as sr
import test_guardian_autopilot as pilot_tests
import test_stall_recovery as ladder
from stall_control import VERIFY_NOTICE_TITLE
from test_stall_recovery import T0

MIN = 60
S1, S2, S3 = 'session-1', 'session-2', 'session-3'
STARTED = T0 - 16 * MIN  # Darkbloom's own restart after its update, 16 min before T0


def row(now, session=S1, trust='self_signed', attest='pending', runtime=True, strikes=2, since=None):
    """ReleaseGuard.verify_reading(): this Mac's fresh /v1/stats row with its streaks."""
    pending = trust == 'self_signed' and attest != 'verified'
    return {
        'at': now - 20,
        'id': session,
        'status': 'online',
        'trustLevel': trust,
        'appAttest': attest,
        'legacy': None,
        'runtimeVerified': runtime,
        'runtimeStrikes': strikes if runtime is False else 0,
        'pendingStrikes': strikes if pending else 0,
        'since': since,
        'macos': 27,
    }


def rejected_attest(at):
    """daemon-state app_attest after Apple rejected the key at `at` (Darkbloom 0.9.22+)."""
    return {'launch_session': 'gui', 'last_apple_failure': {
        'observed_at': at, 'action': 'attestation', 'result': 'apple_invalid_key',
        'native_error_chain': [{'domain': 'devicecheck', 'code': 3}]}}


class VerifyDueTests(unittest.TestCase):
    """The pure decision, branch by branch (d-inference e3575b9's pending, BK Guardian's spec)."""

    def due(self, now=T0, seen=None, attest=None, started=STARTED, paid=None, restarts=()):
        seen = row(now) if seen is None else seen
        return sr.verify_due(seen, attest or {'launch_session': 'gui'}, S1, started, paid,
                             list(restarts), now)  # fmt: skip

    def test_pending_16_min_no_paid_work_restarts_first(self):  # (a)
        verify = self.due()
        self.assertEqual((verify['step'], verify['cause'], verify['count']), ('restart', 'pending', 1))
        self.assertTrue(verify['reason'].startswith(sr.VERIFY_RESTART_NOTE))
        self.assertIn('so it gets no work. Restarting Darkbloom for a fresh session.', verify['reason'])

    def test_pending_gets_four_restarts_with_a_backoff_then_the_notice(self):
        """Oct 11 user report: one restart, then the notice and 11 hours without work. Now 1 h,
        2 h, 4 h apart (from the previous restart's command), then the notice, a day's pause."""
        H = 3600
        done = []
        at = T0
        for count, gap in ((1, 0), (2, 1 * H), (3, 2 * H), (4, 4 * H)):
            if done:
                # The new session is old enough, the row still pending, but the wait isn't over.
                for early in (done[-1] + 16 * MIN, done[-1] + gap - 60):
                    verify = self.due(early, row(early), started=done[-1] + 40, restarts=done)
                    self.assertEqual(verify['step'], 'wait', (count, early - done[-1]))
                    self.assertEqual((verify['count'], verify['next']), (count - 1, done[-1] + gap))
                    self.assertIn('the next try is at', verify['reason'])
                at = done[-1] + gap
            verify = self.due(at, row(at), started=(done[-1] + 40) if done else STARTED, restarts=done)
            self.assertEqual((verify['step'], verify['count']), ('restart', count), count)
            done.append(at + 30)  # the command goes out a few seconds into the tick
        # The four are spent: the notice (names the count), for a day after the last.
        for later in (done[-1] + 16 * MIN, done[-1] + 5 * H, done[-1] + sr.VERIFY_DAY - 60):
            verify = self.due(later, row(later), started=done[-1] + 40, restarts=done)
            self.assertEqual(verify['step'], 'notice', later - done[-1])
            self.assertIn('restarted Darkbloom 4 times and will leave it now. Not BloomGauge.', verify['reason'])
            self.assertNotIn('Not your Mac', verify['reason'])
        after = done[-1] + sr.VERIFY_DAY
        verify = self.due(after, row(after), started=done[-1] + 40, restarts=done)
        self.assertEqual((verify['step'], verify['count']), ('restart', 1))  # a new episode

    def test_a_mac_that_stays_unverified_for_36_hours(self):
        """A 36 h walk in 5-minute steps: the restarts land at +0, +1 h, +3 h, +7 h (the backoff),
        then the notice and a day's pause, then a new episode starts again: never more than 4 in
        24 h, never closer than the backoff says."""
        H = 3600
        restarts, notices, started = [], 0, STARTED
        for now in range(T0, T0 + 36 * H, 5 * MIN):
            verify = self.due(now, row(now), started=started, restarts=restarts)
            if verify and verify['step'] == 'restart':
                restarts.append(now + 20)  # the command goes out a few seconds into the tick
                started = now + 60  # the new session
            elif verify and verify['step'] == 'notice':
                notices += 1
        gaps = [b - a for a, b in zip(restarts, restarts[1:])]
        self.assertGreaterEqual(len(restarts), 5, restarts)
        for gap, wait in zip(gaps, (1 * H, 2 * H, 4 * H)):  # on the 5-minute step after the wait
            self.assertTrue(wait <= gap <= wait + 10 * MIN, (gap, wait))
        self.assertGreaterEqual(gaps[3], sr.VERIFY_DAY)  # the day's pause after the 4th
        self.assertTrue(notices > 0)
        for t in restarts:
            self.assertLessEqual(sum(1 for u in restarts if t <= u < t + sr.VERIFY_DAY), 4)

    def test_a_mac_that_verifies_after_the_second_restart_stops_there(self):
        H = 3600
        restarts, started = [], STARTED
        for now in range(T0, T0 + 6 * H, 5 * MIN):
            seen = row(now) if len(restarts) < 2 or now < restarts[1] + 20 * MIN else row(now, attest='verified')
            verify = self.due(now, seen, started=started, restarts=restarts)
            if verify and verify['step'] == 'restart':
                restarts.append(now + 20)
                started = now + 60
        self.assertEqual(len(restarts), 2)  # the 2nd one worked: nothing after it

    def test_the_notice_counts_what_was_done(self):
        for restarts, words in ((1, 'once'), (2, '2 times'), (3, '3 times'), (4, '4 times')):
            self.assertIn('restarted Darkbloom %s and' % words, sr.verify_notice_words('pending', restarts))
        # The other causes' notices don't count.
        self.assertEqual(sr.verify_notice_words('runtime', 2), sr.VERIFY_NOTICE['runtime'])
        self.assertEqual(sr.verify_notice_words('attest', 2), sr.VERIFY_NOTICE['attest'])

    def test_a_restart_that_verifies_the_session_ends_the_episode(self):
        done = [T0 + 30]
        at = T0 + 40 * MIN
        self.assertEqual(self.due(at, row(at), started=T0 + 60, restarts=done)['step'], 'wait')
        self.assertIsNone(self.due(at, row(at, attest='verified'), started=T0 + 60, restarts=done))

    def test_the_other_causes_keep_their_two_restarts_15_minutes_apart(self):
        # No backoff for them: a restart from BloomGauge's own login session is their cure.
        self.assertNotIn('runtime', sr.VERIFY_BACKOFF)
        self.assertNotIn('stalled', sr.VERIFY_BACKOFF)
        self.assertNotIn('session', sr.VERIFY_BACKOFF)
        self.assertEqual({k: v for k, v in sr.VERIFY_LIMITS.items() if k != 'pending'},
                         {'stalled': 2, 'session': 2, 'runtime': 2})  # fmt: skip

    def test_a_paid_job_in_the_last_15_min_does_nothing(self):  # (b)
        self.assertIsNone(self.due(paid=T0 - 14 * MIN))
        self.assertEqual(self.due(paid=T0 - 16 * MIN)['step'], 'restart')

    def test_a_session_younger_than_15_min_does_nothing(self):  # (d)
        self.assertIsNone(self.due(started=T0 - 14 * MIN))
        self.assertIsNone(self.due(started=None))

    def test_verified_or_stale_or_another_session_does_nothing(self):  # (h)
        self.assertIsNone(self.due(seen=row(T0, attest='verified')))
        self.assertIsNone(self.due(seen=row(T0, trust='hardware')))
        self.assertIsNone(self.due(seen={**row(T0), 'at': T0 - sr.VERIFY_STATS_FRESH - 1}))
        self.assertIsNone(self.due(seen=row(T0, session=S2)))
        self.assertIsNone(self.due(seen=row(T0, strikes=1)))  # one fetch is not enough
        self.assertIsNone(sr.verify_due(None, {}, S1, STARTED, None, [], T0))

    def test_the_setup_stands_down(self):  # (c), (d) of the spec's branches: no restart
        self.assertIsNone(self.due(attest={'availability_reason': 'is_supported_false'}))
        self.assertIsNone(self.due(attest={'availabilityReason': 'is_supported_false'}))
        self.assertIsNone(self.due(seen={**row(T0), 'macos': 26}))
        # runtime_verified false isn't App Attest: it restarts on macOS 26 too.
        seen = {**row(T0, trust='hardware', runtime=False), 'macos': 26}
        self.assertEqual(self.due(seen=seen)['cause'], 'runtime')

    def test_the_setup_wins_over_runtime_unverified_and_untrusted_stands_down(self):
        """Fable review (Oct 8): live rows with App Attest unsupported or macOS 26 are often
        runtime_verified false too; a restart can't change either, nor revoked keys."""
        for seen, attest in (
            ({**row(T0, runtime=False), 'macos': 26}, None),
            (row(T0, runtime=False, attest='unsupported'), {'availability_reason': 'is_supported_false'}),
            ({**row(T0), 'status': 'untrusted'}, None),
            ({**row(T0, runtime=False), 'trustLevel': 'untrusted'}, None),
        ):
            with self.subTest(seen=seen, attest=attest):
                self.assertEqual(sr.verify_cause(seen, attest or {'launch_session': 'gui'}), 'setup')
                self.assertIsNone(self.due(seen=seen, attest=attest))
        # macOS 27, App Attest fine here, runtime_verified false: still its two restarts.
        self.assertEqual(sr.verify_cause(row(T0, runtime=False), {'launch_session': 'gui'}), 'runtime')

    def test_a_stalled_apple_call_or_another_session_gets_two_restarts(self):
        for attest, cause in (
            ({'operation_stalled_seconds': 95, 'launch_session': 'gui'}, 'stalled'),
            ({'operationStalledSeconds': 95}, 'stalled'),
            ({'launch_session': 'background'}, 'session'),
            ({'launchSession': 'Background'}, 'session'),
        ):
            with self.subTest(attest):
                first = self.due(attest=attest)
                self.assertEqual((first['step'], first['cause']), ('restart', cause))
                later = T0 + 40 * MIN
                second = self.due(later, row(later), attest, T0 + 60, restarts=[T0 + 30])
                self.assertEqual((second['step'], second['count']), ('restart', 2))
                last = T0 + 80 * MIN
                notice = self.due(last, row(last), attest, T0 + 41 * MIN,
                                  restarts=[T0 + 30, T0 + 40 * MIN + 30])  # fmt: skip
                self.assertEqual(notice['step'], 'notice')
                self.assertIn('App Attest pending', notice['reason'])
                self.assertNotIn('Not your Mac', notice['reason'])
        self.assertEqual(self.due(attest={'launch_session': 'Aqua'})['cause'], 'pending')

    def test_the_second_restart_15_min_after_the_first_ones_new_session(self):  # (e)
        seen = lambda now: row(now, trust='hardware', runtime=False)
        first = T0 + 30
        new = first + 40  # the restart's new session
        for at in range(new + MIN, new + 15 * MIN, MIN):  # still unverified, but too soon
            self.assertIsNone(self.due(at, seen(at), started=new, restarts=[first]))
        at = new + 15 * MIN
        second = self.due(at, seen(at), started=new, restarts=[first])
        self.assertEqual((second['step'], second['count']), ('restart', 2))
        # A restart that didn't start a new session isn't followed within 15 min of its own.
        self.assertIsNone(self.due(first + 10 * MIN, seen(first + 10 * MIN), restarts=[first]))
        # No third within a day of the second; the notice instead.
        done = [first, at + 30]
        for later in range(at + 17 * MIN, at + 30 + sr.VERIFY_DAY, 3600):
            verify = self.due(later, seen(later), started=at + 70, restarts=done)
            self.assertEqual(verify['step'], 'notice', later)
            self.assertIn('Press Check serving verification', verify['reason'])
        # A day after the last restart, a new episode.
        after = at + 30 + sr.VERIFY_DAY
        self.assertEqual(self.due(after, seen(after), started=at + 70, restarts=done)['step'], 'restart')

    def test_apple_rejecting_the_key_gets_the_notice_at_once_and_no_restart(self):
        """Darkbloom 0.9.22+ app_attest.last_apple_failure: Apple rejected this session's key
        (apple_invalid_key on an attestation). Every restart makes Darkbloom generate another key
        and raises Apple's risk metric, so no restart at all, only the notice."""
        rejected = rejected_attest(STARTED + 5 * MIN)
        verify = self.due(attest=rejected)
        self.assertEqual((verify['step'], verify['cause'], verify['last']), ('notice', 'rejected', STARTED + 5 * MIN))
        self.assertEqual(verify['reason'], sr.VERIFY_REJECTED_NOTICE)
        self.assertTrue(sr.verify_notice_text(verify['reason']))
        # Mid-episode too: no further restart once the rejection shows up.
        verify = self.due(T0 + 2 * 3600, row(T0 + 2 * 3600), attest=rejected, restarts=[T0 + 30])
        self.assertEqual((verify['step'], verify['cause']), ('notice', 'rejected'))
        # camelCase names read too.
        camel = {'launchSession': 'gui', 'lastAppleFailure': {
            'observedAt': STARTED + 60, 'action': 'attestation', 'result': 'apple_invalid_key'}}
        self.assertEqual(self.due(attest=camel)['cause'], 'rejected')

    def test_other_or_older_apple_failures_keep_the_restarts(self):
        for failure in (
            {'observed_at': STARTED - 3600, 'action': 'attestation', 'result': 'apple_invalid_key'},  # earlier session
            {'observed_at': STARTED + 60, 'action': 'assertion', 'result': 'apple_invalid_key'},
            {'observed_at': STARTED + 60, 'action': 'attestation', 'result': 'apple_error'},
            {'observed_at': STARTED + 60, 'action': 'attestation', 'result': 'operation_timeout'},
            {'action': 'attestation', 'result': 'apple_invalid_key'},  # no time
            'apple_invalid_key',
        ):
            with self.subTest(failure=failure):
                verify = self.due(attest={'launch_session': 'gui', 'last_apple_failure': failure})
                self.assertEqual((verify['step'], verify['cause']), ('restart', 'pending'))

    def test_a_rejection_does_not_hide_a_local_cause_or_the_gates(self):
        # A stalled Apple call or the wrong session keeps its own cure (a restart).
        stalled = {**rejected_attest(STARTED + 60), 'operation_stalled_seconds': 600}
        self.assertEqual(self.due(attest=stalled)['cause'], 'stalled')
        # Verified, a recent paid job or a young session: nothing, as before.
        self.assertIsNone(self.due(seen=row(T0, attest='verified'), attest=rejected_attest(STARTED + 60)))
        self.assertIsNone(self.due(attest=rejected_attest(STARTED + 60), paid=T0 - 5 * MIN))
        self.assertIsNone(self.due(attest=rejected_attest(T0 - 5 * MIN), started=T0 - 10 * MIN))

    def test_words_are_plain(self):
        texts = list(sr.VERIFY_NOTICE.values()) + [self.due()['reason'], sr.VERIFY_REJECTED_NOTICE]
        for text in texts:
            for word in ('alarm', 'optimizer', 'darkbloom status', 'Terminal', '`'):
                self.assertNotIn(word, text)


class GuardianPathTests(unittest.TestCase):
    """Keep this Mac earning's Guardian (Guardian.tick -> Guardian.verify) on test_guardian_autopilot's
    stand-in optimizer (the ladder's fixture: paid work on 'a' until T0, none after), with
    Optimizer.tracking() saying "not counting" throughout, as it does for a session Darkbloom
    restarted itself (BK Main, Oct 8): the restart must not depend on it."""

    setUp_base = pilot_tests.UnstickTests.setUp
    patch_toml = pilot_tests.UnstickTests.patch_toml
    control = pilot_tests.UnstickTests.control
    tearDown = pilot_tests.UnstickTests.tearDown
    scope_view = pilot_tests.UnstickTests.scope_view

    def setUp(self):
        self.setUp_base()
        o = self.o
        o.tracking = lambda raw, now, cleared=True: {'counting': False, 'status': 'paused'}
        o.home = '/nonexistent-bloom-test-home'
        o.state = {'mode': 'observe'}
        o.service_disabled = lambda: False
        o.manager = SimpleNamespace(
            stuck_owner=lambda raw: False, stop_finishing=lambda raw, now: False,
            stuck=lambda now, live, raw: True, dark_since=None, dark_text=None,
            offline_since=None,
        )  # fmt: skip
        o.guardian = self.guardian
        # What the Guardian does after the verify restart's turn (keep-warm, Autopilot's no-work
        # steps) is other tests'; here the tick is True only when the verify restart went.
        self.guardian.keep = Mock(return_value=False)
        self.guardian.pilot = Mock(return_value=False)
        self.row = None
        o.release_guard = SimpleNamespace(verify_reading=lambda now: self.row)
        self.now = T0 + 3600

    def raw_at(self, now, phase=None, session=S1, started=None, **kw):
        raw = {
            **(pilot_tests.daemon(phase) if phase else {}),
            'started_at': now - 20 * MIN if started is None else started,
            'pid': 1,
            'written_at': now - 2,
            'advertised_models': ['a', 'b', 'c'] if phase else ['a'],
            'current_model': 'a',
            'warm_models': ['a'],
            'inference_active': False,
            'trust': {'status': 'online', 'trust_level': 'self_signed',
                      'authorization': {'session_id': session, 'path': 'app_attest'}},  # fmt: skip
            'app_attest': {'launch_session': 'gui'},
        }
        raw.update(kw)
        return raw

    def tick(self, now, phase=None, settings=pilot_tests.MANUAL, session=S1, started=None,
             seen=None, **kw):  # fmt: skip
        raw = self.raw_at(now, phase, session, started, **kw)
        self.row = row(now, session=session) if seen is None else seen
        self.o.read_state = lambda: dict(raw)
        self.o.raw = raw
        self.s = gm.decide(settings, True, False, 'a', phase or False)
        live = {'account': 'acct', 'device': 'mac', 'provider': {'online': True}}
        owned = self.guardian.tick(now, dict(settings), live, raw)
        worker = self.o.worker
        if worker is not None:
            worker.join(5)
            self.o.worker = None
        return owned

    def restarts(self):
        return [e for e in self.store.events if e[0] == 'stall-restart']

    def assertRestarted(self, who, times=1):
        self.assertEqual(self.o.restart_service.call_count, times)
        self.assertEqual(self.o.restart_service.call_args.args[0], who)
        self.assertEqual(self.runner.call_args.args[0], ['/fake/darkbloom', 'restart'])  # no --model
        self.o.dispatch_stall_restart.assert_not_called()
        self.assertEqual(len(self.restarts()), times)
        self.assertTrue(self.restarts()[-1][2].startswith(sr.VERIFY_RESTART_NOTE))
        recorded = [c for c in self.checks if c.get('record')]
        self.assertEqual((recorded[-1]['who'], recorded[-1]['plain']), (who, 'verify'))

    def test_manager_and_manual_restart_with_a_backoff_while_not_counting(self):  # (a)
        for settings in (pilot_tests.DEMAND, pilot_tests.MANUAL):
            with self.subTest(settings['mode']):
                self.tearDown()
                self.setUp()
                self.o.state = dict(settings)
                self.assertTrue(self.tick(self.now, settings=settings))
                self.assertRestarted('guardian.verify')
                self.assertIsNone(self.o.state.get('pending'))
                done = [e[2] for e in self.store.events if e[0] == 'guardian']
                self.assertIn('for a fresh session, so Darkbloom verifies this Mac again.', done[-1])
                # Plain pending: its new session, still pending 15 min on: waiting, not the notice
                # (Oct 11: it used to give up here after one restart).
                new = self.now + 45
                for at in range(new + MIN, new + 40 * MIN, MIN):
                    self.assertFalse(self.tick(at, settings=settings, session=S2, started=new))
                self.assertEqual(self.o.restart_service.call_count, 1)
                self.assertEqual([e for e in self.store.events if e[0] == 'manager-notice'], [])
                # The 2nd, 3rd and 4th restarts 1 h, 2 h and 4 h after the previous one, each in
                # the new session, then the notice (it names the count).
                last, sessions = self.now, (S2, S3, 'session-4', 'session-5')
                for count, wait in ((2, 3600), (3, 7200), (4, 14400)):
                    previous, last = last, last + wait + MIN
                    self.assertTrue(self.tick(last, settings=settings, session=sessions[count - 2],
                                              started=previous + 45), count)  # fmt: skip
                    self.assertEqual(self.o.restart_service.call_count, count)
                at = last + 20 * MIN
                self.assertFalse(self.tick(at, settings=settings, session=sessions[3], started=last + 45))
                self.assertEqual(self.o.restart_service.call_count, 4)
                notices = [e[2] for e in self.store.events if e[0] == 'manager-notice']
                self.assertEqual(len(notices), 1)
                self.assertIn('restarted Darkbloom 4 times and will leave it now. Not BloomGauge.', notices[0])
                push = Mock()
                push.enqueue_notice.return_value = True
                self.stall.send_pending('acct', 'mac', push, at + 3 * 3600)  # past quiet hours
                args, kwargs = push.enqueue_notice.call_args
                self.assertEqual((args[2], kwargs), (VERIFY_NOTICE_TITLE, {'urgent': False}))

    def test_not_while_the_managers_takeover_is_about_to_restart(self):  # 59 takeover
        settings = {**pilot_tests.DEMAND, 'manager': {'takeover': {'id': 'x', 'target': 'a', 'at': self.now}}}
        self.o.state = dict(settings)
        self.assertFalse(self.tick(self.now, settings=settings))
        self.o.restart_service.assert_not_called()
        # Gone (done, dropped, or the Manager off): the verification restart goes as before.
        settings = dict(pilot_tests.DEMAND)
        self.o.state = dict(settings)
        self.assertTrue(self.tick(self.now, settings=settings))
        self.assertRestarted('guardian.verify')

    def test_a_paid_job_in_the_last_15_min_does_nothing(self):  # (b)
        self.h.db.execute(
            'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
            ('acct', 'mac', self.now - 10 * MIN, 'a', 60, 1, 0, 0),
        )
        self.assertFalse(self.tick(self.now))
        self.o.restart_service.assert_not_called()
        self.assertTrue(self.tick(self.now + 6 * MIN))  # 16 min after that minute's job

    def test_a_paid_credit_holds_it_while_no_minutes_are_written(self):  # (b), Fable
        """After Darkbloom restarts itself tracking() doesn't count, so no ready minutes are
        written; the account's paid credits still say this Mac earned."""
        self.h.db.execute(
            'CREATE TABLE IF NOT EXISTS opt_credits(account TEXT,id INTEGER,provider TEXT,at REAL,'
            'model TEXT,micro_usd INTEGER,tokens INTEGER,PRIMARY KEY(account,id))'
        )
        self.h.db.execute(
            "INSERT INTO opt_credits VALUES('acct',1,'p-1',?,'a',150,90)", (self.now - 5 * MIN,)
        )
        self.h.db.execute(
            "INSERT INTO opt_credits VALUES('acct',2,'',?,'a',1700,0)", (self.now - 1 * MIN,)
        )  # a base reward is no paid job
        self.assertFalse(self.tick(self.now))
        self.o.restart_service.assert_not_called()
        self.assertTrue(self.tick(self.now + 11 * MIN))  # 16 min after that paid job

    def test_another_mac_s_credit_on_a_shared_account_doesn_t_hold_it(self):  # 58
        """This session served nothing (daemon-state's per-process requests_served 0): a paid
        credit on the account since it started is another Mac's. Served work, or no counter,
        keeps the credit as this Mac's."""
        self.h.db.execute(
            'CREATE TABLE IF NOT EXISTS opt_credits(account TEXT,id INTEGER,provider TEXT,at REAL,'
            'model TEXT,micro_usd INTEGER,tokens INTEGER,PRIMARY KEY(account,id))'
        )
        self.h.db.execute(
            "INSERT INTO opt_credits VALUES('acct',1,'p-2',?,'a',150,90)", (self.now - 5 * MIN,)
        )
        served = lambda n: {'requests_served': n, 'tokens_generated': 40 * n, 'usage_gaps': 0}
        for stats in (served(3), None, {}):
            with self.subTest(stats=stats):
                extra = {} if stats is None else {'stats': stats}
                self.assertFalse(self.tick(self.now, **extra))
                self.o.restart_service.assert_not_called()
        self.assertTrue(self.tick(self.now, stats=served(0)))
        self.assertRestarted('guardian.verify')

    def test_serving_now_holds_it(self):  # (c)
        spell = {'basis': 'exact', 'since': self.now - 120, 'progressAt': self.now - 10, 'gpu': 80}
        self.o.serving_now = SimpleNamespace(latest=lambda now: dict(spell))
        self.assertFalse(self.tick(self.now, inference_active=True))
        self.o.restart_service.assert_not_called()
        self.assertEqual(self.restarts(), [])

    def test_a_young_session_does_nothing(self):  # (d)
        self.assertFalse(self.tick(self.now, started=self.now - 14 * MIN))
        self.o.restart_service.assert_not_called()

    def test_apple_rejected_key_no_restart_one_notice(self):
        """Apple rejected the key in this session: no restart, one ordinary notice for it, not
        repeated on later ticks; a later rejection in a new session is told again."""
        started = self.now - 20 * MIN
        rejected = rejected_attest(started + 2 * MIN)
        for at in range(self.now, self.now + 3 * 3600, 10 * MIN):
            self.assertFalse(self.tick(at, started=started, app_attest=rejected))
        self.o.restart_service.assert_not_called()
        self.assertEqual(self.restarts(), [])
        notices = [e[2] for e in self.store.events if e[0] == 'manager-notice']
        self.assertEqual(notices, [sr.VERIFY_REJECTED_NOTICE])
        push = Mock()
        push.enqueue_notice.return_value = True
        self.stall.send_pending('acct', 'mac', push, self.now + 4 * 3600)  # past quiet hours
        args, kwargs = push.enqueue_notice.call_args
        self.assertEqual((args[2], kwargs), (VERIFY_NOTICE_TITLE, {'urgent': False}))

    def test_runtime_unverified_restarts_twice_then_stops_for_a_day(self):  # (e)
        bad = lambda now, session: row(now, session=session, trust='hardware', runtime=False)
        now = self.now
        self.assertTrue(self.tick(now, seen=bad(now, S1)))
        new = now + 45
        for at in range(new + MIN, new + 15 * MIN, MIN):  # its new session: too soon
            self.assertFalse(self.tick(at, session=S2, started=new, seen=bad(at, S2)))
        second = new + 15 * MIN
        self.assertTrue(self.tick(second, session=S2, started=new, seen=bad(second, S2)))
        self.assertRestarted('guardian.verify', 2)
        newer = second + 45
        for at in range(newer + MIN, second + sr.VERIFY_DAY - 60, 20 * MIN):
            self.tick(at, session=S3, started=newer, seen=bad(at, S3))
        self.assertEqual(self.o.restart_service.call_count, 2)
        notices = [e[2] for e in self.store.events if e[0] == 'manager-notice']
        self.assertEqual(len(notices), 1)
        self.assertIn('Press Check serving verification', notices[0])
        self.assertNotIn('Not your Mac', notices[0])

    def test_autopilot_restarts_without_a_model_change(self):  # (f)
        for phase in ('active', 'paused', 'shadow'):
            with self.subTest(phase):
                self.tearDown()
                self.setUp()
                self.assertTrue(self.tick(self.now, phase))
                self.assertRestarted('guardian.autopilot-verify')
                done = [e[2] for e in self.store.events if e[0] == 'guardian']
                self.assertIn('Darkbloom Autopilot stays on', done[-1])
        for phase in ('transitioning', 'recovering'):  # Autopilot moving models: never
            self.tearDown()
            self.setUp()
            self.tick(self.now, phase)
            self.o.restart_service.assert_not_called()

    def test_not_when_you_stopped_darkbloom_or_turned_keep_earning_off(self):  # (g)
        # A stop whose drain timed out (running, admission closed, its agent disabled).
        self.o.manager.stuck_owner = lambda raw: True
        self.o.service_disabled = lambda: True
        self.tick(self.now)
        self.assertEqual(self.guardian.current['scope'], 'stopped')
        self.o.manager.stuck_owner = lambda raw: False
        self.o.service_disabled = lambda: False
        off = {'mode': 'observe', gm.SETTING: {'enabled': False}}
        self.o.state = off
        self.assertFalse(self.tick(self.now + 60, settings=off))
        self.o.restart_service.assert_not_called()
        self.o.state = {'mode': 'observe'}
        self.assertTrue(self.tick(self.now + 120))

    def test_verified_or_stale_or_no_reading_does_nothing(self):  # (h)
        self.assertFalse(self.tick(self.now, seen=row(self.now, attest='verified')))
        self.assertFalse(self.tick(self.now, seen={**row(self.now), 'at': self.now - 400}))
        self.assertFalse(self.tick(self.now, seen=row(self.now, runtime=True, trust='hardware')))
        self.o.release_guard = None  # the public build: no reading
        self.assertFalse(self.tick(self.now))
        self.o.restart_service.assert_not_called()

    def test_never_where_the_restart_could_bring_back_another_model(self):
        self.o.read_options = lambda: ('b', ['--model', 'b'], {})
        self.assertFalse(self.tick(self.now))
        self.o.restart_service.assert_not_called()
        self.assertIn('launch settings name b', self.stall.snapshot(self.now)['reason'])
        # 58: verified again, the held line goes (in Manual nothing else replaces it).
        self.assertFalse(self.tick(self.now + 60, seen=row(self.now + 60, attest='verified')))
        snap = self.stall.snapshot(self.now + 60)
        self.assertEqual((snap['status'], snap.get('reason')), ('inactive', None))

    def test_the_restart_counts_neither_in_the_ladders_cap_nor_its_spacing(self):
        self.tick(self.now)
        attempts = self.stall.observations('acct', 'mac', self.now + 60)[2]
        self.assertEqual([(a['step'], a.get('verify')) for a in attempts], [('restart', True)])


class BudgetTests(unittest.TestCase):
    def test_the_verify_restart_passes_the_autopilot_gate_where_yours_does(self):
        import guardian_budget as gb

        for phase, ok in (('shadow', True), ('active', True), ('paused', True),
                          ('transitioning', False)):  # fmt: skip
            raw = pilot_tests.daemon(phase)
            scope = {'scope': 'autopilot', 'autopilotPolicy': gm.autopilot_policy(phase)}
            self.assertIs(gb.plain_restart_allowed(scope, raw, 'restart', 'verify'), ok, phase)
            self.assertFalse(gb.plain_restart_allowed(scope, raw, 'switch', 'verify'))
        # The no-work restart stays shadow-and-waiting only.
        raw = pilot_tests.daemon('active')
        scope = {'scope': 'autopilot', 'autopilotPolicy': 'owns'}
        self.assertFalse(gb.plain_restart_allowed(scope, raw, 'restart', True))


class ShadowTests(unittest.TestCase):
    def test_g11_excludes_the_verify_restart(self):
        for who in ('guardian.verify', 'guardian.autopilot-verify'):
            live = gs.live_from_decision((1, T0, who, 'recovery', 'restart', 'gemma', 1))
            self.assertEqual(live['kind'], 'manual', who)
        live = gs.live_from_decision((1, T0, 'optimizer.switch:stall-restart', 'recovery',
                                      'restart', 'gemma', 1))  # fmt: skip
        self.assertEqual(live['kind'], 'recovery')


if __name__ == '__main__':
    unittest.main()
