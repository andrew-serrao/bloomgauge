"""Work that stops abruptly: detection, the recovery ladder and its controls."""

import copy
import functools
import importlib.util
import io
import json
import unittest
import urllib.error
from types import SimpleNamespace
from unittest.mock import Mock, patch
import stall_recovery as sr
from stall_control import StallControl, self_route, api_key
from demand_optimizer import policy, DemandOptimizer
from history import History
from optimizer_store import OptimizerStore
import test_demand_controller as controller_tests
from test_fixtures_demand import NOW as DECISION_NOW
from model_combinations import selection_key

T0 = 1_800_000_000  # work stops here (a whole minute)


def flow(model='a', minutes=30, jobs=10, end=T0):
    return [
        {'at': end - (minutes - i) * 60, 'model': model, 'seconds': 60, 'jobs': jobs}
        for i in range(minutes)
    ]


def silent(model='a', start=T0, minutes=60):
    return [
        {'at': start + i * 60, 'model': model, 'seconds': 60, 'jobs': 0} for i in range(minutes)
    ]


def network(model='a', start=T0 - 1800, end=T0 + 3600, active=100, warm=100, drop_at=None):
    return {
        model: [
            {
                'at': at,
                'active': active / 4 if drop_at and at >= drop_at else active,
                'queued': 0,
                'warm': warm,
            }
            for at in range(start, end, 30)
        ]
    }


def check(now, attempts=(), switches=(), minutes=None, net=None, session=None, probe=True):
    rows = minutes if minutes is not None else flow() + silent()
    return sr.assess(
        [m for m in rows if m['at'] + 60 <= now],
        net or network(),
        list(attempts),
        list(switches),
        session,
        now,
        probe,
    )


ESCAPE_WAIT = sr.ESCAPE_UNMOVED_SECONDS
SESSION_PROBE = sr.SESSION_SILENCE_SECONDS  # the session trigger's test request
SESSION_RESTART = sr.SESSION_RESTART_SILENCE_SECONDS  # and its restart


class SessionTriggerTests(unittest.TestCase):
    """Sep 29 06:55-08:41: a new gemma session, warm and counting, got no job in 1.5 h while
    gemma's network demand was normal; the last work was gpt-oss at 00:27. No trigger fired
    (no steady work to compare against). One test request routed to the Mac brought work."""

    def rows(self, start, minutes, model='gemma'):
        old = flow('gpt', 30, 3, end=start - 6 * 3600)  # last night's work, hours ago
        return old + silent(model, start=start, minutes=minutes)

    def test_a_session_that_never_got_work_is_probed_then_restarted(self):
        # Andrew, Sep 29 ~10 PM: act faster after a restart or switch (was 10 and 20 minutes).
        self.assertEqual((SESSION_PROBE, SESSION_RESTART), (5 * 60, 15 * 60))
        start = T0
        net = network('gemma', start=T0 - 1800, end=T0 + 7200)
        kw = dict(minutes=self.rows(start, 120), net=net, session=start)
        self.assertIsNone(check(start + SESSION_PROBE - 1, **kw)['step'])
        r = check(start + SESSION_PROBE, **kw)
        self.assertEqual((r['step'], r['trigger'], r['model']), ('probe', 'session', 'gemma'))
        self.assertIn('no work since it started', r['reason'])
        attempts = [{'at': start + SESSION_PROBE, 'step': 'probe', 'model': 'gemma'}]
        # The restart waits for 15 silent minutes, then gives the session a fresh start.
        self.assertIsNone(check(start + SESSION_RESTART - 1, attempts, **kw)['step'])
        self.assertEqual(check(start + SESSION_RESTART, attempts, **kw)['step'], 'restart')

    def test_no_demand_for_the_model_is_not_a_stall(self):
        start = T0
        net = network('other', start=T0 - 1800, end=T0 + 7200)
        r = check(start + 1800, minutes=self.rows(start, 60), net=net, session=start)
        self.assertEqual((r['step'], r['status']), (None, 'quiet'))

    def test_the_chain_carries_over_the_sessions_its_restart_starts(self):
        # Production: minutes reach back ~3.5 h, so there is no earlier work at all.
        net = network('gemma', start=T0 - 1800, end=T0 + 9000)
        first = silent('gemma', start=T0, minutes=25)
        second_start = T0 + SESSION_RESTART + 60  # the ladder's restart started this session
        rows = first[: SESSION_RESTART // 60 + 1] + silent('gemma', start=second_start, minutes=90)
        attempts = [
            {'at': T0 + SESSION_PROBE, 'step': 'probe', 'model': 'gemma'},
            {'at': T0 + SESSION_RESTART, 'step': 'restart', 'model': 'gemma'},
        ]
        kw = dict(minutes=rows, net=net, session=second_start)
        self.assertIsNone(check(second_start + 299, attempts, **kw)['step'])
        r = check(second_start + 300, attempts, **kw)
        self.assertEqual((r['step'], r['trigger']), ('escape', 'session'))
        attempts.append({'at': second_start + 300, 'step': 'escape', 'model': 'gemma'})
        r = check(second_start + 300 + ESCAPE_WAIT, attempts, **kw)
        self.assertEqual(r['step'], 'hold')
        attempts.append({'at': second_start + 300 + ESCAPE_WAIT, 'step': 'hold', 'model': 'gemma'})
        self.assertIsNone(check(second_start + 3600, attempts, **kw)['step'])

    def test_steps_on_the_old_model_stay_in_its_episode(self):
        """Guardian replay (Sep 29 lock-out with G1): gpt's own-trigger steps (a test request,
        or a restart and a hold in Manual), then the manager's return home to gemma. The gemma
        session is its own episode: probed after 5 minutes, restarted after 15."""
        gpt_end = T0 - 1800
        rows = flow('gpt', 30, 6, end=gpt_end) + silent('gpt', start=gpt_end, minutes=29)
        rows += silent('gemma', start=T0, minutes=60)
        net = network('gemma', start=T0 - 1800, end=T0 + 7200)
        # Beta 54 (LADDER-B54.md, A1): gpt's own restart was before this gemma session's switch,
        # so it doesn't space gemma's restart (it still counts in the day's cap).
        for steps, then in (
            ([{'at': T0 - 11, 'step': 'probe', 'model': 'gpt'}], 'restart'),
            (
                [
                    {'at': gpt_end + 300, 'step': 'probe', 'model': 'gpt'},
                    {'at': gpt_end + 480, 'step': 'restart', 'model': 'gpt'},
                    {'at': gpt_end + 1380, 'step': 'hold', 'model': 'gpt'},
                ],
                'restart',
            ),
        ):
            with self.subTest(steps=[a['step'] for a in steps]):
                kw = dict(minutes=rows, net=net, session=T0, switches=[T0 - 9])
                r = check(T0 + SESSION_PROBE, steps, **kw)
                self.assertEqual((r['step'], r['trigger'], r['model']), ('probe', 'session', 'gemma'))
                self.assertEqual(r['episodeStart'], T0)
                probed = steps + [{'at': T0 + SESSION_PROBE, 'step': 'probe', 'model': 'gemma'}]
                self.assertEqual(check(T0 + SESSION_RESTART, probed, **kw)['step'], then)

    def test_the_session_chain_continues_after_its_own_restart_despite_older_work(self):
        # gpt worked 30 minutes before the gemma session; the session trigger's own restart
        # starts the next gemma session, which continues that chain (escape, then hold).
        gpt_end = T0 - 1800
        second = T0 + SESSION_RESTART + 60
        rows = flow('gpt', 30, 6, end=gpt_end)
        rows += silent('gemma', start=T0, minutes=SESSION_RESTART // 60 + 1)
        rows += silent('gemma', start=second, minutes=60)
        net = network('gemma', start=T0 - 1800, end=T0 + 7200)
        attempts = [
            {'at': T0 + SESSION_PROBE, 'step': 'probe', 'model': 'gemma'},
            {'at': T0 + SESSION_RESTART, 'step': 'restart', 'model': 'gemma'},
        ]
        r = check(second + 300, attempts, minutes=rows, net=net, session=second)
        self.assertEqual((r['step'], r['trigger'], r['model']), ('escape', 'session', 'gemma'))

    def test_a_restart_that_could_not_start_moves_on_and_keeps_the_daily_budget(self):
        net = network('gemma', start=T0 - 1800, end=T0 + 9000)
        rows = silent('gemma', start=T0, minutes=90)
        unstarted = T0 + SESSION_RESTART + 300  # refused for 5 minutes after it came due
        attempts = [
            {'at': T0 + SESSION_PROBE, 'step': 'probe', 'model': 'gemma'},
            {'at': unstarted, 'step': 'unstarted', 'model': 'gemma'},
        ]
        r = check(unstarted, attempts, minutes=rows, net=net, session=T0)
        self.assertEqual(r['step'], 'escape')
        self.assertIn('a restart that could not start', r['reason'])
        self.assertNotIn('unstarted', r['reason'])

    def test_one_job_split_over_two_minutes_is_work(self):
        rows = silent('gemma', start=T0, minutes=30)
        rows[3] = dict(rows[3], jobs=0.4)
        rows[4] = dict(rows[4], jobs=0.6)
        net = network('gemma', start=T0 - 1800, end=T0 + 7200)
        r = check(T0 + 1200, minutes=rows, net=net, session=T0)
        self.assertIsNone(r['step'])

    def test_a_switch_mid_minute_after_steady_work_starts_a_session_episode(self):
        # BK Guardian's replay: gpt-oss worked steadily; the manager switched to gemma at
        # T0+30, so gpt-oss's last worked minute [T0, T0+60) ends after the new session began.
        rows = flow('gpt', 30, 10, end=T0 + 60) + silent('gemma', start=T0 + 60, minutes=60)
        net = network('gemma', start=T0 - 1800, end=T0 + 7200)
        net.update(network('gpt', start=T0 - 1800, end=T0 + 7200))
        r = check(T0 + 60 + SESSION_PROBE, minutes=rows, net=net, session=T0 + 30)
        self.assertEqual((r['step'], r['model'], r['trigger']), ('probe', 'gemma', 'session'))

    def test_a_hold_ends_with_its_episode(self):
        """BK Main, Sep 29: after the ladder held (a test request, its restart, then a hold under
        the manager or the Guardian), a session something else started (you, Darkbloom, a
        pick) is a new episode and is probed again: the hold doesn't carry into it."""
        net = network('gemma', start=T0 - 1800, end=T0 + 5 * 3600)
        second = T0 + SESSION_RESTART + 60  # the ladder's own restart started this session
        held = second + 300
        third = second + 2400  # you restarted Darkbloom
        rows = silent('gemma', start=T0, minutes=SESSION_RESTART // 60 + 1)
        rows += silent('gemma', start=second, minutes=40)
        attempts = [
            {'at': T0 + SESSION_PROBE, 'step': 'probe', 'model': 'gemma'},
            {'at': T0 + SESSION_RESTART, 'step': 'restart', 'model': 'gemma'},
            {'at': held, 'step': 'hold', 'model': 'gemma'},
        ]
        r = check(held + 1200, attempts, minutes=rows, net=net, session=second)
        self.assertIsNone(r['step'])
        self.assertIn('stopped trying', r['reason'])
        rows += silent('gemma', start=third, minutes=40)
        kw = dict(minutes=rows, net=net, session=third)
        self.assertIsNone(check(third + SESSION_PROBE - 1, attempts, **kw)['step'])
        r = check(third + SESSION_PROBE, attempts, **kw)
        self.assertEqual((r['step'], r['trigger'], r['episodeStart']), ('probe', 'session', third))
        self.assertEqual(r['taken'], [])

    def test_a_held_own_trigger_episode_re_arms_on_new_work(self):
        """The own trigger's hold lasts while its episode does; work that resumes and stops
        again hours later is a new episode (the old steps are before its start)."""
        attempts = [
            {'at': T0 + 300, 'step': 'probe'},
            {'at': T0 + 480, 'step': 'restart'},
            {'at': T0 + 1100, 'step': 'hold'},
        ]
        self.assertIsNone(check(T0 + 3000, attempts)['step'])
        later = T0 + sr.EPISODE_LIMIT_SECONDS + 3600
        rows = flow(end=later) + silent(start=later)
        net = network(start=later - 1800, end=later + 3600)
        r = check(later + 300, attempts, minutes=rows, net=net, session=T0 - 9000)
        self.assertEqual((r['step'], r['trigger'], r['taken']), ('probe', 'own', []))

    def test_the_ladders_own_restart_keeps_its_episode(self):
        # Steady work stopped, the ladder restarted: the new session is that episode's.
        attempts = [{'at': T0 + 300, 'step': 'probe'}, {'at': T0 + 480, 'step': 'restart'}]
        r = check(T0 + 540 + 300, attempts, switches=[T0 + 485], session=T0 + 540)
        self.assertEqual((r['step'], r['trigger']), ('escape', 'own'))


class VerdictTriggerTests(unittest.TestCase):
    """Guardian's verdict (guardian_verdict.stall_signal): base reward paid, no paid job for
    15 awake minutes while demand held. Work below the steady bar (5 jobs a minute) in a
    session that had work before is otherwise quiet."""

    def verdict(self, silence, **kw):
        return {
            'code': 'base_only',
            'model': 'a',
            'basePaid': True,
            'demandHeld': True,
            'silenceSeconds': silence,
            **kw,
        }

    def check(self, now, verdict, attempts=(), rows=None, session=T0 - 3600):
        rows = rows if rows is not None else flow('a', 30, 2) + silent('a')
        return sr.assess(
            [m for m in rows if m['at'] + 60 <= now],
            network(),
            list(attempts),
            [],
            session,
            now,
            verdict=verdict,
        )

    def test_slow_work_that_stops_is_probed_then_the_next_step_is_only_recorded(self):
        """Review B1: during the Guardian soak the verdict trigger sends its test request and
        nothing more; the step it would take next is returned as 'shadow', never taken."""
        self.assertTrue(sr.VERDICT_PROBE_ONLY)
        self.assertEqual(self.check(T0 + 900, None)['status'], 'quiet')
        self.assertEqual(self.check(T0 + 900, self.verdict(840))['status'], 'quiet')
        r = self.check(T0 + 900, self.verdict(900))
        self.assertEqual((r['step'], r['trigger']), ('probe', 'verdict'))
        self.assertIn('base reward', r['reason'])
        self.assertIsNone(r['shadow'])
        # 2 jobs a minute at a load of 100: 30 jobs were due in these 15 minutes.
        self.assertEqual(r['verdictDueJobs'], 30.0)
        attempts = [{'at': T0 + 900, 'step': 'probe', 'model': 'a'}]
        self.assertIsNone(self.check(T0 + 1499, self.verdict(1499), attempts)['step'])
        r = self.check(T0 + 1500, self.verdict(1500), attempts)
        self.assertIsNone(r['step'])
        self.assertEqual(r['shadow'], 'restart')
        self.assertTrue(r['reason'].startswith(sr.SHADOW_NOTE))
        self.assertTrue(r['reason'].startswith(
            "Only a test request. BloomGauge doesn't restart for this reason yet (it is still "
            'being tested); it would restart Darkbloom now. '
        ))  # fmt: skip
        self.assertIn('would restart Darkbloom now', r['reason'])
        with patch.object(sr, 'VERDICT_PROBE_ONLY', False):  # after the soak, if Andrew agrees
            self.assertEqual(self.check(T0 + 1500, self.verdict(1500), attempts)['step'], 'restart')

    def test_never_on_battery(self):
        r = self.check(T0 + 900, self.verdict(900, onBattery=True))
        self.assertEqual(r['status'], 'quiet')

    def test_it_arms_only_when_this_mac_s_share_of_demand_says_a_job_was_due(self):
        """Review B1: network demand is almost always "held"; this Mac's own rate at that load
        is what makes a silence surprising. 0.1 jobs a minute at a load of 100 over the hour
        before: 1.5 jobs due in 15 quiet minutes, so no test request; 3 due after 30."""
        rows = [
            {**m, 'jobs': 1 if (60 - i) % 10 == 1 else 0} for i, m in enumerate(flow('a', 60, 0))
        ] + silent('a')  # one job every 10 minutes, the last in the minute before T0
        net = network(start=T0 - 3600)

        def assess(now, verdict):
            return sr.assess([m for m in rows if m['at'] + 60 <= now], net, [], [],
                             T0 - 7200, now, verdict=verdict)  # fmt: skip

        r = assess(T0 + 900, self.verdict(900))
        self.assertEqual((r['status'], r['verdictDueJobs']), ('quiet', 1.5))
        r = assess(T0 + 1800, self.verdict(1800))
        self.assertEqual((r['step'], r['trigger'], r['verdictDueJobs']), ('probe', 'verdict', 3.0))

    def test_without_its_own_history_the_demand_per_warm_mac_must_clear_the_restart_bar(self):
        rows = flow('a', 10, 2) + silent('a')  # 10 minutes of history: too little for a share
        for warm, expected in ((100, 'probe'), (1000, None)):  # 1.0 vs 0.1 requests per Mac
            r = sr.assess([m for m in rows if m['at'] + 60 <= T0 + 900], network(warm=warm), [],
                          [], T0 - 7200, T0 + 900, verdict=self.verdict(900))  # fmt: skip
            self.assertEqual((r['step'], r['verdictDueJobs']), (expected, None), warm)

    def test_no_trigger_without_base_demand_or_on_another_model(self):
        for verdict in (
            self.verdict(1200, basePaid=False, code='not_eligible'),
            self.verdict(1200, demandHeld=False),
            self.verdict(1200, model='b'),
            self.verdict(None),
        ):
            self.assertEqual(self.check(T0 + 1200, verdict)['status'], 'quiet')

    def test_the_other_triggers_come_first(self):
        # Steady work: the own trigger, at its own 5 minutes.
        r = self.check(T0 + 300, self.verdict(900), rows=flow('a', 30, 10) + silent('a'))
        self.assertEqual((r['step'], r['trigger']), ('probe', 'own'))
        # A session that never had a job stays the session trigger's (H1), with its timing.
        rows = silent('a', start=T0, minutes=60)
        r = self.check(T0 + SESSION_PROBE, self.verdict(900), rows=rows, session=T0)
        self.assertEqual((r['step'], r['trigger']), ('probe', 'session'))


class AssessTests(unittest.TestCase):
    def test_short_gaps_are_routine(self):
        self.assertIsNone(check(T0 + 299)['step'])
        r = check(T0 + 300)
        self.assertEqual(r['step'], 'probe')
        self.assertTrue(r['demandHeld'])
        self.assertAlmostEqual(r['baselineJobsPerMinute'], 10)

    def test_missing_demand_readings_are_unknown_not_a_collapse(self):
        for net in ({'b': []}, {'a': []}, network(start=T0 - 1800, end=T0 - 600)):
            r = check(T0 + 300, net=net)
            self.assertIsNone(r['demandHeld'])
            self.assertEqual(r['step'], 'probe')

    def test_sleep_or_a_closed_app_is_not_silence(self):
        # Work stops, the Mac sleeps 25 minutes, then wakes with the model warm.
        woke = T0 + 25 * 60
        rows = flow() + silent(start=woke, minutes=10)
        self.assertIsNone(check(woke + 60, minutes=rows)['step'])
        self.assertEqual(check(woke + 300, minutes=rows)['step'], 'probe')
        attempts = [{'at': woke + 300, 'step': 'probe'}]
        # Restart needs 8 observed minutes, not 8 wall minutes since work stopped.
        self.assertIsNone(check(woke + 479, attempts, minutes=rows)['step'])
        self.assertEqual(check(woke + 480, attempts, minutes=rows)['step'], 'restart')

    def test_a_restart_stamped_after_its_own_switch_keeps_the_ladder(self):
        attempts = [{'at': T0 + 300, 'step': 'probe'}, {'at': T0 + 488, 'step': 'restart'}]
        # The switch began 8 s before the restart was recorded (slow CLI check).
        r = check(T0 + 488 + 400, attempts, switches=[T0 + 480], session=T0 + 540)
        self.assertNotEqual(r['status'], 'switching')
        self.assertEqual(r['step'], 'escape')

    def test_slow_or_patchy_work_is_never_a_stall(self):
        self.assertEqual(check(T0 + 1800, minutes=flow(jobs=3) + silent())['status'], 'quiet')
        patchy = [{**m, 'jobs': 30 if i % 3 == 0 else 0} for i, m in enumerate(flow())]
        self.assertEqual(check(T0 + 1800, minutes=patchy + silent())['status'], 'quiet')

    def test_ladder_waits_between_steps(self):
        attempts = [{'at': T0 + 300, 'step': 'probe'}]
        self.assertIsNone(check(T0 + 479, attempts)['step'])
        self.assertEqual(check(T0 + 480, attempts)['step'], 'restart')
        attempts.append({'at': T0 + 480, 'step': 'restart'})
        # Five minutes from the moment the new session started, not the request.
        self.assertIsNone(
            check(T0 + 480 + 300, attempts, switches=[T0 + 485], session=T0 + 540)['step']
        )
        self.assertEqual(
            check(T0 + 540 + 300, attempts, switches=[T0 + 485], session=T0 + 540)['step'], 'escape'
        )
        attempts.append({'at': T0 + 840, 'step': 'escape'})
        self.assertIsNone(check(T0 + 840 + 299, attempts)['step'])
        # With no switch yet, the optimizer gets 20 minutes to move (its own
        # confirmation takes 5), not 5.
        self.assertIsNone(check(T0 + 840 + 1199, attempts)['step'])
        r = check(T0 + 840 + 1200, attempts)
        self.assertEqual(r['step'], 'hold')
        self.assertIn('stopped trying', r['reason'])
        # No switch followed the escape, so the notice must not claim one.
        self.assertIn('a chance to switch models', r['reason'])
        # A switch after the escape: 5 minutes on the new model, then hold.
        moved = dict(switches=[T0 + 1000], session=T0 + 1010)
        self.assertIsNone(check(T0 + 1010 + 299, attempts, **moved)['step'])
        r = check(T0 + 1010 + 300, attempts, **moved)
        self.assertEqual(r['step'], 'hold')
        self.assertIn('a switch to another model', r['reason'])
        attempts.append({'at': T0 + 2040, 'step': 'hold'})
        self.assertIsNone(check(T0 + 2400, attempts)['step'])

    def test_demand_drop_goes_straight_to_another_model(self):
        r = check(T0 + 300, net=network(drop_at=T0))
        self.assertFalse(r['demandHeld'])
        self.assertEqual(r['step'], 'escape')

    def test_probe_job_does_not_end_the_episode_but_real_work_does(self):
        rows = flow() + silent()
        attempts = [{'at': T0 + 300, 'step': 'probe'}]
        rows[30 + 5]['jobs'] = 1
        self.assertEqual(check(T0 + 480, attempts, minutes=rows)['step'], 'restart')
        rows[30 + 6]['jobs'] = 4
        self.assertEqual(check(T0 + 480, attempts, minutes=rows)['status'], 'ok')

    def test_another_switch_owns_its_own_quiet_time(self):
        r = check(T0 + 600, switches=[T0 + 200])
        self.assertEqual(r['status'], 'switching')
        self.assertIsNone(r['step'])

    def test_notices_name_the_steps_in_words(self):
        """Pushes and the stall card say "a test request", never "probe" (Review C N5)."""
        self.assertEqual(sr.steps_text(['probe']), 'a test request')
        self.assertEqual(sr.steps_text(['probe', 'restart']), 'a test request and a restart')
        self.assertEqual(
            sr.steps_text(['probe', 'restart', 'escape']),
            'a test request, a restart and a chance to switch models',
        )
        self.assertEqual(sr.steps_text(['unstarted']), 'a restart that could not start')
        earlier = [{'at': T0 - 3000, 'step': 'restart'}]
        r = check(T0 + 480, earlier + [{'at': T0 + 300, 'step': 'probe'}])
        self.assertEqual(r['step'], 'escape')
        self.assertIn('Still no work after a test request.', r['reason'])
        self.assertNotIn('probe', r['reason'].lower())
        self.assertNotIn('probe', sr.SHADOW_NOTE.lower())

    def test_restart_budget_and_missing_probe(self):
        self.assertEqual(
            check(T0 + 300, probe=False)['step'], None
        )  # a restart waits for 8 minutes
        self.assertEqual(check(T0 + 480, probe=False)['step'], 'restart')
        earlier = [{'at': T0 - 3000, 'step': 'restart'}]
        self.assertEqual(
            check(T0 + 480, earlier + [{'at': T0 + 300, 'step': 'probe'}])['step'], 'escape'
        )
        spaced = [{'at': T0 - 80000 + i * 4000, 'step': 'restart'} for i in range(3)]
        self.assertEqual(
            check(T0 + 480, spaced + [{'at': T0 + 300, 'step': 'probe'}])['step'], 'escape'
        )

    def test_hours_old_silence_is_ordinary_quiet(self):
        rows = flow() + silent(minutes=240)
        self.assertEqual(
            check(T0 + 4 * 3600, minutes=rows, net=network(end=T0 + 5 * 3600))['status'], 'quiet'
        )


def peer_windows(first_zero, until, model='gemma', rates=(336,) * 5):
    """This Mac's public-counter windows (network_evidence.own_windows), one every 5 minutes:
    three with work, then none from `first_zero` on while its peers got `rates` an hour."""

    def window(end, requests):
        return {
            'at': end,
            'start': end - 300,
            'model': model,
            'cell': 'M5 Pro|48',
            'dedicated': True,
            'requests': requests,
            'trusted': True,
            'peers': len(rates),
            'peer_rates': tuple(rates),
        }

    out = [window(first_zero - i * 300, 20) for i in (2, 1, 0)]
    at = first_zero + 300
    while at <= until:
        out.append(window(at, 0))
        at += 300
    return out


class PeerPressureGateTests(unittest.TestCase):
    """B22, Sep 30 00:02-01:02 on Andrew's Mac: steady gemma work (10-20 jobs a minute) stopped
    when Darkbloom began a new session at 00:02. The peer trigger's test request went out at
    00:14 ("5 similar Macs got a median of 336 requests an hour; none reached this one"), then
    at 00:24 its restart was skipped because gemma's pressure read 0.28 (< 0.33), and the
    manager turned the escape into a hold. No work came until 06:00. Macs like this one busy
    right now is direct demand for this hardware: the pressure gate doesn't skip their restart;
    the restart budget (3 a day, 1 h apart) still does, and the other triggers keep the gate."""

    LOW = 28  # active per 100 warm providers: gemma's 0.28 at 00:21-00:24

    def assess(self, now, attempts=(), minutes=None, peers=None, session=None, net=None):
        rows = minutes if minutes is not None else flow('gemma', 30, 12) + silent('gemma', minutes=90)
        return sr.assess(
            [m for m in rows if m['at'] + 60 <= now],
            net or network('gemma', end=T0 + 7200, active=self.LOW),
            list(attempts),
            [],
            session,
            now,
            peers=[w for w in peers if w['at'] <= now] if peers is not None else None,
        )

    def test_the_peer_trigger_restarts_while_the_models_pressure_is_low(self):
        # As on Sep 30: Darkbloom's new session began as the work stopped, so this Mac's own
        # history doesn't call it (the session is fresh); Macs like it do.
        kw = dict(peers=peer_windows(T0, T0 + 3600), session=T0 - 30)
        r = self.assess(T0 + 660, **kw)
        self.assertEqual((r['trigger'], r['step']), ('peers', 'probe'))
        probe = [{'at': T0 + 660, 'step': 'probe', 'model': 'gemma'}]
        self.assertIsNone(self.assess(T0 + 1199, probe, **kw)['step'])  # 20 silent minutes first
        r = self.assess(T0 + 1260, probe, **kw)
        self.assertEqual((r['trigger'], r['step']), ('peers', 'restart'))
        self.assertTrue(r['reason'].startswith(sr.PEER_NOTE))
        self.assertIn('low (0.28 requests per warm provider), but Macs like yours are serving', r['reason'])
        self.assertLess(r['recentDemand']['pressure'], sr.RESTART_MIN_PRESSURE)
        # No fresh demand readings at all: the peers' evidence stands as well.
        stale = network('gemma', end=T0 + 600, active=self.LOW)
        r = self.assess(T0 + 1260, probe, net=stale, **kw)
        self.assertEqual(r['step'], 'restart')
        self.assertIn('no fresh load readings for this model, but Macs like yours', r['reason'])

    def test_the_restart_budget_still_holds_the_peer_triggers_restart(self):
        kw = dict(peers=peer_windows(T0, T0 + 3600), session=T0 - 30)
        probe = [{'at': T0 + 660, 'step': 'probe', 'model': 'gemma'}]
        spent = [{'at': T0 - 7200 - i * 4000, 'step': 'restart'} for i in range(3)]  # 3 a day
        recent = [{'at': T0 - 1800, 'step': 'restart'}]  # 1 h apart
        r = self.assess(T0 + 1260, spent + probe, **kw)
        self.assertEqual(r['step'], 'escape', spent)
        self.assertNotIn('Restarting', r['reason'])
        # Beta 54 (A3): only the spacing holds it while the peers are busy: the ladder waits for
        # the restart (at T0 + 1800) instead of stopping, and says when.
        r = self.assess(T0 + 1260, recent + probe, **kw)
        self.assertIsNone(r['step'])
        self.assertEqual((r['waiting'], r['restartAt']), ('restart', T0 + 1800))
        self.assertIn('Restarting Darkbloom at', r['reason'])

    def test_own_and_session_triggers_keep_the_pressure_gate(self):
        probe = [{'at': T0 + 300, 'step': 'probe', 'model': 'gemma'}]
        # Own trigger (steady work stopped), no peer evidence: the restart is skipped.
        r = self.assess(T0 + 480, probe)
        self.assertEqual((r['trigger'], r['step']), ('own', 'escape'))
        self.assertIn('Not restarting: load for this model is low (0.28', r['reason'])
        # Peers there but idle too: not their evidence, so the gate applies.
        idle = peer_windows(T0, T0 + 3600, rates=(0,) * 5)
        r = self.assess(T0 + 480, probe, peers=idle)
        self.assertEqual((r['trigger'], r['step']), ('own', 'escape'))
        # Session trigger (a session that never got a job), no peer evidence.
        rows = flow('gpt', 30, 3, end=T0 - 6 * 3600) + silent('gemma', minutes=60)
        attempts = [{'at': T0 + sr.SESSION_SILENCE_SECONDS, 'step': 'probe', 'model': 'gemma'}]
        r = self.assess(T0 + sr.SESSION_RESTART_SILENCE_SECONDS, attempts, minutes=rows, session=T0)
        self.assertEqual((r['trigger'], r['step']), ('session', 'escape'))
        self.assertIn('Not restarting', r['reason'])

    def test_steady_work_stopping_while_peers_are_busy_restarts_too(self):
        # The own trigger comes first, but Macs like this one busy now are the same evidence.
        peers = peer_windows(T0, T0 + 3600)
        probe = [{'at': T0 + 300, 'step': 'probe', 'model': 'gemma'}]
        self.assertEqual(self.assess(T0 + 480, probe)['step'], 'escape')  # no peers yet
        r = self.assess(T0 + 660, probe, peers=peers)
        self.assertEqual((r['trigger'], r['step']), ('own', 'restart'))
        self.assertTrue(r['reason'].startswith(sr.PEER_NOTE))


class FakeStore:
    def __init__(self, h):
        self.h = h
        self.events = []

    def event(self, account, device, at, kind, model, detail, downtime=0):
        self.events.append((kind, model, detail))
        OptimizerStore.event(self, account, device, at, kind, model, detail, downtime)


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        OptimizerStore(self.h)
        self.store = FakeStore(self.h)
        self.o = SimpleNamespace(
            store=self.store,
            home='/tmp',
            lock=__import__('threading').RLock(),
            detail='',
            last_demand_decision=None,
            tracking=lambda raw, now, cleared=True: {'counting': True},
            dispatch_stall_restart=Mock(return_value=True),
        )
        for m in flow() + silent(minutes=20):
            self.h.db.execute(
                'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('acct', 'mac', m['at'], m['model'], 60, m['jobs'], 0, 0),
            )
        for row in network(end=T0 + 1200)['a']:
            self.h.db.execute(
                'INSERT OR REPLACE INTO opt_network VALUES(?,?,?,?,?,?)',
                (row['at'], 'a', row['active'], 0, row['warm'], 100),
            )
        self.settings = {'mode': 'demand'}
        self.live = {'account': 'acct', 'device': 'mac'}
        self.raw = {'started_at': T0 - 9000, 'pid': 1}

    def tearDown(self):
        self.h.close()

    def control(self, key='secret-key'):
        self.route = Mock(
            return_value={'kind': 'self-route', 'ok': True, 'code': 'served', 'httpStatus': 200}
        )
        self.local = Mock()
        return StallControl(self.o, keychain=lambda: key, route=self.route, local=self.local)

    def test_the_probe_only_verdict_trigger_records_its_next_step_once(self):
        """Review B1: the soak's shadow step is an opt_event ('stall-shadow') the ladder never
        counts as taken; one per episode and step, however many ticks it lasts."""
        # Slow work (2 jobs a minute) until T0, then silence: only the verdict trigger arms.
        self.h.db.execute('DELETE FROM opt_ready_minutes')
        for m in flow('a', 30, 2) + silent(minutes=40):
            self.h.db.execute(
                'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('acct', 'mac', m['at'], m['model'], 60, m['jobs'], 0, 0),
            )
        for row in network(end=T0 + 2400)['a']:
            self.h.db.execute(
                'INSERT OR REPLACE INTO opt_network VALUES(?,?,?,?,?,?)',
                (row['at'], 'a', row['active'], 0, row['warm'], 100),
            )
        signal = {'code': 'base_only', 'model': 'a', 'basePaid': True, 'demandHeld': True}
        self.o.guardian_verdict = SimpleNamespace(
            stall_signal=lambda now: {**signal, 'silenceSeconds': now - T0}
        )
        c = self.control()
        # No request leaves the test; the ladder records its probe once the slot is its own.
        c.start_nudge = Mock(side_effect=lambda *a, started=None, **k: started() or True)
        c.tick(T0 + 900, self.settings, self.live, self.raw, 'a', [], {})
        self.assertEqual([e[0] for e in self.store.events], ['stall-probe'])
        for at in range(T0 + 1500, T0 + 1800, 60):
            self.assertFalse(c.tick(at, self.settings, self.live, self.raw, 'a', [], {}))
        self.o.dispatch_stall_restart.assert_not_called()
        kinds = [e[0] for e in self.store.events]
        self.assertEqual(kinds, ['stall-probe', 'stall-shadow'])
        self.assertIn('would restart Darkbloom now', self.store.events[-1][2])
        # A relaunched app doesn't record it again.
        c = self.control()
        c.tick(T0 + 1860, self.settings, self.live, self.raw, 'a', [], {})
        self.assertEqual([e[0] for e in self.store.events], kinds)
        self.assertEqual(c.snapshot(T0 + 1860)['shadow'], 'restart')

    def test_an_own_probe_waits_while_darkbloom_s_counter_just_moved(self):
        """58 (Oct 8 05:35): work resumed 31 s before the own trigger's test request, but the
        paid record lagged (an earnings fetch timed out). Darkbloom's per-process requests_served
        moving within the minute holds the request; once it stops moving, the request goes."""
        c = self.control()
        c.start_nudge = Mock(side_effect=lambda *a, started=None, **k: started() or True)
        raw = lambda n: {**self.raw, 'stats': {'requests_served': n}}
        c.tick(T0 + 240, self.settings, self.live, raw(100), 'a', [], {})
        c.tick(T0 + 280, self.settings, self.live, raw(101), 'a', [], {})
        c.tick(T0 + 300, self.settings, self.live, raw(101), 'a', [], {})
        self.assertEqual([e[0] for e in self.store.events], [])
        status = c.snapshot(T0 + 300)
        self.assertEqual((status['step'], status['trigger']), (None, 'own'))
        self.assertIn('served a request in the last minute', status['reason'])
        for at in range(T0 + 320, T0 + 380, 20):
            c.tick(at, self.settings, self.live, raw(101), 'a', [], {})
        self.assertEqual([e[0] for e in self.store.events], ['stall-probe'])  # T0+360: past 60 s

    def test_a_stale_or_new_session_reading_never_holds_the_probe(self):
        c = self.control()
        c.start_nudge = Mock(side_effect=lambda *a, started=None, **k: started() or True)
        raw = lambda n, pid=1: {**self.raw, 'pid': pid, 'stats': {'requests_served': n}}
        self.assertFalse(c.served_lately(raw(5), T0))
        self.assertFalse(c.served_lately(raw(9), T0 + 200))  # no reading for 200 s: a new base
        self.assertTrue(c.served_lately(raw(10), T0 + 230))
        self.assertFalse(c.served_lately(raw(0, pid=2), T0 + 240))  # a new session starts over
        self.assertFalse(c.served_lately({**self.raw}, T0 + 250))  # no counter

    def test_an_escape_shadow_is_not_rewritten_after_an_app_restart(self):
        """Sep 30 review: the escape shadow says "would let the optimizer try another model
        now", which the old database check ('%would escape now%') never matched, so every
        relaunch wrote it again. The check now matches the words the detail is built from."""
        self.h.db.execute('DELETE FROM opt_ready_minutes')
        for m in flow('a', 30, 2) + silent(minutes=40):
            self.h.db.execute(
                'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('acct', 'mac', m['at'], m['model'], 60, m['jobs'], 0, 0),
            )
        for row in network(end=T0 + 2400)['a']:
            self.h.db.execute(
                'INSERT OR REPLACE INTO opt_network VALUES(?,?,?,?,?,?)',
                (row['at'], 'a', row['active'], 0, row['warm'], 100),
            )
        # A restart 10 minutes before this episode: the next one must wait, so after the
        # verdict trigger's test request the step it would take is the escape.
        self.store.event('acct', 'mac', T0 - 600, 'stall-restart', 'a', 'restart')
        signal = {'code': 'base_only', 'model': 'a', 'basePaid': True, 'demandHeld': True}
        self.o.guardian_verdict = SimpleNamespace(
            stall_signal=lambda now: {**signal, 'silenceSeconds': now - T0}
        )
        c = self.control()
        c.start_nudge = Mock(side_effect=lambda *a, started=None, **k: started() or True)
        c.tick(T0 + 900, self.settings, self.live, self.raw, 'a', [], {})
        c.tick(T0 + 1500, self.settings, self.live, self.raw, 'a', [], {})
        shadows = [e for e in self.store.events if e[0] == 'stall-shadow']
        self.assertEqual(len(shadows), 1)
        self.assertIn(sr.shadow_key('escape'), shadows[0][2])
        self.assertIn('would let the Manager try another model now', shadows[0][2])
        self.assertTrue(shadows[0][2].startswith(
            "Only a test request. BloomGauge doesn't switch models for this reason yet (it is "
            'still being tested); it would let the Manager try another model now. '
        ))  # fmt: skip
        for at in (T0 + 1560, T0 + 1620):  # two relaunches
            c = self.control()
            c.tick(at, self.settings, self.live, self.raw, 'a', [], {})
            self.assertEqual(c.snapshot(at)['shadow'], 'escape')
        self.assertEqual([e for e in self.store.events if e[0] == 'stall-shadow'], shadows)
        self.o.dispatch_stall_restart.assert_not_called()

    def test_evaluate_passes_guardians_verdict_when_there_is_one(self):
        c = self.control()
        with patch('stall_control.assess', return_value={'step': None}) as assess:
            c.evaluate('acct', 'mac', self.raw, T0 + 60)
            self.assertIsNone(assess.call_args.kwargs['verdict'])
            signal = {'code': 'base_only', 'basePaid': True}
            self.o.guardian_verdict = SimpleNamespace(stall_signal=Mock(return_value=signal))
            c.evaluate('acct', 'mac', self.raw, T0 + 60)
            self.assertIs(assess.call_args.kwargs['verdict'], signal)
            self.o.guardian_verdict.stall_signal.assert_called_once_with(T0 + 60)
            self.o.guardian_verdict.stall_signal.side_effect = RuntimeError('broken')
            c.evaluate('acct', 'mac', self.raw, T0 + 60)  # never breaks the ladder
            self.assertIsNone(assess.call_args.kwargs['verdict'])

    def test_a_recovery_that_worked_waits_for_quiet_hours_problems_do_not(self):
        """Andrew, Sep 29: a push saying a recovery worked (the manager's notice, written with
        its 'recovered' event at the same instant) waits for quiet hours to end; problems (two
        restores that didn't work, BloomGauge stopping) still come through them."""
        import time

        from alerts import Alerts
        from notify_settings import NotificationSettings

        at = T0 + 100
        good = 'Watchdog restored a after 5 min with no ready model. Automatic control continues.'
        bad = 'No model is ready and two restores did not work. BloomGauge tries again at 1 PM.'
        c = self.control()  # this build runs before the activity below is written
        self.store.event('acct', 'mac', at, 'recovered', 'a', good, 300)
        self.store.event('acct', 'mac', at, 'manager-notice', 'a', good)
        self.store.event('acct', 'mac', at + 60, 'manager-notice', 'a', bad)
        self.store.event('acct', 'mac', at + 120, 'stall-hold', 'a', 'No work after a test request.')
        now = at + 180
        settings = NotificationSettings(self.h)
        hhmm = lambda t: time.strftime('%H:%M', time.localtime(t))
        settings.save({'quietHours': {'enabled': True, 'start': hhmm(now - 3600),
                                      'end': hhmm(now + 3600)}})  # fmt: skip
        push = Mock()
        push.enqueue_notice.return_value = True
        push.has_event.return_value = False
        push.ready.return_value = True
        alerts = Alerts(self.h, settings, push, clock=lambda: now)
        c.send_pending('acct', 'mac', alerts.channel('problems'), now)
        bodies = [call.args[3] for call in push.enqueue_notice.call_args_list]
        self.assertEqual(bodies, [bad, 'No work after a test request.'])
        # After quiet hours (while the notice is fresh) the good news goes out too, once.
        settings.save({'quietHours': {'enabled': False}})
        c.send_pending('acct', 'mac', alerts.channel('problems'), now)
        c.send_pending('acct', 'mac', alerts.channel('problems'), now)
        bodies = [call.args[3] for call in push.enqueue_notice.call_args_list]
        self.assertEqual(bodies, [bad, 'No work after a test request.', good])

    def test_by_default_a_recovery_that_worked_goes_out_at_once_at_night(self):
        """Andrew, Sep 30: quiet hours are off unless the owner turns them on, so good news at
        night (T0 is 2 AM Central) goes out right away. A window the owner set still holds it."""
        import time

        from alerts import Alerts
        from notify_settings import NotificationSettings

        first = 'Watchdog restored a after 5 min with no ready model. Automatic control continues.'
        second = 'Darkbloom’s background service was started again.'
        c = self.control()  # this build runs before the activity below is written

        def recovered(at, body):
            self.store.event('acct', 'mac', at, 'recovered', 'a', body, 300)
            self.store.event('acct', 'mac', at, 'manager-notice', 'a', body)

        recovered(T0 + 100, first)
        clock = {'now': T0 + 160}
        settings = NotificationSettings(self.h)  # never saved: the defaults
        push = Mock()
        push.enqueue_notice.return_value = True
        push.has_event.return_value = False
        push.ready.return_value = True
        alerts = Alerts(self.h, settings, push, clock=lambda: clock['now'])
        c.send_pending('acct', 'mac', alerts.channel('problems'), clock['now'])
        bodies = [call.args[3] for call in push.enqueue_notice.call_args_list]
        self.assertEqual(bodies, [first])
        # The owner turns on quiet hours around now: the next one waits for them to end.
        recovered(T0 + 400, second)
        clock['now'] = T0 + 460
        hhmm = lambda t: time.strftime('%H:%M', time.localtime(t))
        settings.save({'quietHours': {'enabled': True, 'start': hhmm(clock['now'] - 3600),
                                      'end': hhmm(clock['now'] + 3600)}})  # fmt: skip
        c.send_pending('acct', 'mac', alerts.channel('problems'), clock['now'])
        self.assertEqual(push.enqueue_notice.call_count, 1)
        settings.save({'quietHours': {'enabled': False}})  # turned off again: it goes now
        c.send_pending('acct', 'mac', alerts.channel('problems'), clock['now'])
        bodies = [call.args[3] for call in push.enqueue_notice.call_args_list]
        self.assertEqual(bodies, [first, second])

    def test_good_news_held_through_long_quiet_hours_goes_out_when_they_end(self):
        """BK Main's review of 7a0a198: a recovery push held by quiet hours must go out when they
        end, hours later (it used to be scanned for 15 minutes only, so it was dropped). It says
        when it happened; one older than 12 hours is dropped, and a problem isn't sent late."""
        import time

        import stall_control
        from alerts import Alerts
        from notify_settings import NotificationSettings

        at = T0 + 100
        good = 'Watchdog restored a after 5 min with no ready model. Automatic control continues.'
        c = self.control()  # this build runs before the activity below is written
        self.store.event('acct', 'mac', at, 'recovered', 'a', good, 300)
        self.store.event('acct', 'mac', at, 'manager-notice', 'a', good)
        stale = at - stall_control.NOTICE_HELD_SECONDS - 60  # older than the 12-hour limit
        self.store.event('acct', 'mac', stale, 'recovered', 'a', 'Old news.', 300)
        self.store.event('acct', 'mac', stale, 'manager-notice', 'a', 'Old news.')
        now = at + 60
        settings = NotificationSettings(self.h)
        hhmm = lambda t: time.strftime('%H:%M', time.localtime(t))
        settings.save({'quietHours': {'enabled': True, 'start': hhmm(now - 3600),
                                      'end': hhmm(now + 7 * 3600)}})  # fmt: skip
        push = Mock()
        push.enqueue_notice.return_value = True
        push.has_event.return_value = False
        push.ready.return_value = True
        clock = {'now': now}
        alerts = Alerts(self.h, settings, push, clock=lambda: clock['now'])
        for step in range(0, 7 * 3600, 1800):  # held all night
            clock['now'] = now + step
            c.send_pending('acct', 'mac', alerts.channel('problems'), clock['now'])
        self.assertEqual(push.enqueue_notice.call_args_list, [])
        # A problem comes through quiet hours; one whose phone push kept failing is retried for
        # 15 minutes, never hours later.
        push.enqueue_notice.return_value = False
        bad = 'No model is ready and two restores did not work.'
        self.store.event('acct', 'mac', now + 6 * 3600, 'manager-notice', 'a', bad)
        clock['now'] = now + 6 * 3600 + 30
        c.send_pending('acct', 'mac', alerts.channel('problems'), clock['now'])
        push.enqueue_notice.return_value = True
        settings.save({'quietHours': {'enabled': False}})  # morning
        clock['now'] = now + 7 * 3600 + 60
        c.send_pending('acct', 'mac', alerts.channel('problems'), clock['now'])
        c.send_pending('acct', 'mac', alerts.channel('problems'), clock['now'] + 5)
        bodies = [call.args[3] for call in push.enqueue_notice.call_args_list]
        import manager

        self.assertEqual(bodies, [bad, '%s (at %s)' % (good, manager.clock(at))])

    def notices(self, settings, clock):
        """The 'problems' channel as the collector wires it, with a phone that gets pushes."""
        from alerts import Alerts

        push = Mock()
        push.enqueue_notice.return_value = True
        push.has_event.return_value = False
        push.ready.return_value = True
        return push, Alerts(self.h, settings, push, clock=lambda: clock['now'])

    def test_after_an_update_nothing_the_older_build_wrote_is_sent(self):
        """BK Main's review of Wave 2: the build before this one retried a notice for 15 minutes
        only, so it dropped recoveries held by quiet hours. After the update this build's
        12-hour retry must not send them hours late ("(at 3:14 AM)"): nothing written before it
        first ran on this Mac is sent, then or after a relaunch. Its own notices still go out."""
        import stall_control
        from notify_settings import NotificationSettings

        now = T0 + 12 * 3600
        good = 'Watchdog restored a after 5 min with no ready model. Automatic control continues.'
        for hours in (1, 3, 6, 10):  # the older build's, dropped overnight
            at = now - hours * 3600
            self.store.event('acct', 'mac', at, 'recovered', 'a', good, 300)
            self.store.event('acct', 'mac', at, 'manager-notice', 'a', good)
        self.store.event('acct', 'mac', now - 120, 'stall-hold', 'a', 'No work after a restart.')
        settings = NotificationSettings(self.h)
        settings.save({'quietHours': {'enabled': False}})
        clock = {'now': now}
        push, alerts = self.notices(settings, clock)
        c = self.control()  # the update: this build's first run on this Mac
        self.assertEqual(self.h.cache(stall_control.NOTICE_START_KEY), {'after': 9})
        for step in range(0, 3600, 300):
            clock['now'] = now + step
            c.send_pending('acct', 'mac', alerts.channel('problems'), clock['now'])
        c = self.control()  # a relaunch: the older rows stay unsent
        c.send_pending('acct', 'mac', alerts.channel('problems'), clock['now'] + 5)
        self.assertEqual(push.enqueue_notice.call_args_list, [])
        self.assertEqual(self.h.cache(stall_control.NOTICE_START_KEY), {'after': 9})
        at = clock['now'] + 10  # this build's own recovery
        self.store.event('acct', 'mac', at, 'recovered', 'a', good, 300)
        self.store.event('acct', 'mac', at, 'manager-notice', 'a', good)
        clock['now'] = at + 5
        c.send_pending('acct', 'mac', alerts.channel('problems'), clock['now'])
        self.assertEqual([call.args[3] for call in push.enqueue_notice.call_args_list], [good])

    def test_a_recovery_held_overnight_goes_out_once_after_a_relaunch(self):
        """BK Main's review of Wave 2: a recovery this build held for quiet hours still goes out
        when they end after BloomGauge restarted meanwhile (a Mac restart overnight): once, with
        the time it happened, and not again after another relaunch."""
        import time

        import manager
        from alerts import Alerts
        from notify_settings import NotificationSettings

        c = self.control()  # this build's first run on this Mac
        at = T0 + 100
        good = 'Watchdog restored a after 5 min with no ready model. Automatic control continues.'
        self.store.event('acct', 'mac', at, 'recovered', 'a', good, 300)
        self.store.event('acct', 'mac', at, 'manager-notice', 'a', good)
        now = at + 30
        settings = NotificationSettings(self.h)
        hhmm = lambda t: time.strftime('%H:%M', time.localtime(t))
        settings.save({'quietHours': {'enabled': True, 'start': hhmm(now - 3600),
                                      'end': hhmm(now + 6 * 3600)}})  # fmt: skip
        clock = {'now': now}
        push, alerts = self.notices(settings, clock)
        c.send_pending('acct', 'mac', alerts.channel('problems'), now)  # held
        clock['now'] = now + 3 * 3600  # the Mac restarts in the night: a new run
        c = self.control()
        alerts = Alerts(self.h, settings, push, clock=lambda: clock['now'])
        c.send_pending('acct', 'mac', alerts.channel('problems'), clock['now'])  # still held
        self.assertEqual(push.enqueue_notice.call_args_list, [])
        clock['now'] = now + 6 * 3600 + 120  # quiet hours are over
        c.send_pending('acct', 'mac', alerts.channel('problems'), clock['now'])
        c.send_pending('acct', 'mac', alerts.channel('problems'), clock['now'] + 5)
        c = self.control()  # another relaunch sends nothing again
        clock['now'] += 60
        c.send_pending('acct', 'mac', alerts.channel('problems'), clock['now'])
        bodies = [call.args[3] for call in push.enqueue_notice.call_args_list]
        self.assertEqual(bodies, ['%s (at %s)' % (good, manager.clock(at))])
        self.assertEqual(self.h.db.execute('SELECT COUNT(*) FROM alert_events').fetchone()[0], 1)

    def test_probe_uses_self_route_when_a_key_is_stored(self):
        c = self.control()
        self.assertFalse(c.tick(T0 + 300, self.settings, self.live, self.raw, 'a', [], {}))
        for _ in range(50):
            if not c.nudging:
                break
            __import__('time').sleep(0.02)
        self.route.assert_called_once_with('a', 'secret-key')
        self.local.assert_not_called()
        kinds = [e[0] for e in self.store.events]
        self.assertEqual(kinds, ['stall-probe', 'stall-nudge'])
        self.assertNotIn('secret-key', json.dumps(self.store.events))
        self.assertIn('test request', self.o.detail)
        self.assertEqual(self.store.events[-1][2], 'Test request through Darkbloom was served.')

    def test_no_probe_is_recorded_while_b15s_test_request_is_in_flight(self):
        """Spike-lane review (c): B15's test request is still in flight when the ladder's probe
        comes due, so start_nudge refuses. Recording the probe anyway had the ladder leave out
        one more job (the optimizer already leaves out B15's), hiding a real one. It records
        nothing and probes on a later tick, once the request is its own."""
        c = self.control()
        c.nudging = True  # B15's request (Optimizer.switch_probe)
        self.assertFalse(c.tick(T0 + 300, self.settings, self.live, self.raw, 'a', [], {}))
        self.assertEqual(self.store.events, [])
        self.route.assert_not_called()
        attempts = c.observations('acct', 'mac', T0 + 360)[2]
        self.assertEqual([a for a in attempts if a.get('step') == 'probe'], [])
        c.nudging = False  # B15's request is done
        self.assertFalse(c.tick(T0 + 360, self.settings, self.live, self.raw, 'a', [], {}))
        for _ in range(50):
            if not c.nudging:
                break
            __import__('time').sleep(0.02)
        self.route.assert_called_once_with('a', 'secret-key')
        self.assertEqual([e[0] for e in self.store.events], ['stall-probe', 'stall-nudge'])
        probes = [a for a in c.observations('acct', 'mac', T0 + 420)[2] if a['step'] == 'probe']
        self.assertEqual([a['at'] for a in probes], [T0 + 360])

    def test_probe_falls_back_to_the_local_engine_without_a_key(self):
        c = self.control(key=None)
        c.tick(T0 + 300, self.settings, self.live, self.raw, 'a', ['--local-endpoint'], {})
        for _ in range(50):
            if not c.nudging:
                break
            __import__('time').sleep(0.02)
        self.route.assert_not_called()
        self.local.assert_called_once()
        self.assertEqual(
            self.store.events[-1][2],
            'Test request to the local engine (no API key stored) was served.',
        )
        self.assertEqual(c.snapshot(T0 + 301)['nudge']['kind'], 'local')

    def test_restart_is_dispatched_then_confirmed_once(self):
        c = self.control()
        self.store.event('acct', 'mac', T0 + 300, 'stall-probe', 'a', 'probe')
        self.assertTrue(c.tick(T0 + 480, self.settings, self.live, self.raw, 'a', [], {}))
        self.o.dispatch_stall_restart.assert_called_once()
        decision = c.confirm_restart('acct', 'mac', self.raw, 'a', policy(), T0 + 485)
        self.assertEqual(decision['kind'], 'recovery')
        self.assertEqual(decision['target'], 'a')
        self.assertIsNone(c.confirm_restart('acct', 'mac', self.raw, 'a', policy(), T0 + 486))
        self.assertIsNone(c.confirm_restart('acct', 'mac', self.raw, 'b', policy(), T0 + 487))

    def test_inactive_outside_demand_mode_or_with_a_pending_switch(self):
        c = self.control()
        for settings in ({'mode': 'observe'}, {'mode': 'demand', 'pending': {'model': 'b'}}):
            self.assertFalse(c.tick(T0 + 600, settings, self.live, self.raw, 'a', [], {}))
            self.assertEqual(c.snapshot(T0 + 600)['status'], 'inactive')
        self.assertEqual(self.store.events, [])

    def test_hold_notice_goes_out_once(self):
        self.settings['demandPolicy'] = {'managerStrategy': 0}  # the legacy escape
        c = self.control()
        for at, step in ((T0 + 300, 'probe'), (T0 + 480, 'restart')):
            self.store.event('acct', 'mac', at, 'stall-' + step, 'a', step)
        c.tick(T0 + 1100, self.settings, self.live, self.raw, 'a', [], {})
        c.tick(T0 + 1100 + 300, self.settings, self.live, self.raw, 'a', [], {})
        c.tick(T0 + 1100 + 1200, self.settings, self.live, self.raw, 'a', [], {})
        push = Mock()
        push.enqueue_notice.return_value = True
        c.send_pending('acct', 'mac', push, T0 + 2350)
        c.send_pending('acct', 'mac', push, T0 + 2360)
        push.enqueue_notice.assert_called_once()
        self.assertIn('stopped trying', push.enqueue_notice.call_args[0][3])

    def test_a_hold_the_update_check_already_alerted_is_not_sent_again(self):
        """Review W2-B N3: the update check (guardian_release_guard, private builds) already sent
        this Mac a problem alert that still stands since this silence began, so the hold is the
        same incident: one alert. Without that module, or with no such alert, it goes out. A
        module that is there but can't load is logged once, and the hold goes out (BK Main's
        review of Wave 2)."""
        import logging
        import sys
        from types import ModuleType

        asked = []
        told = {'value': True}
        fake = ModuleType('guardian_release_guard')
        fake.problem_alerted = lambda h, since, until: asked.append((since, until)) or told['value']
        hold = 'No work after a test request.'
        self.control()  # this build runs before the activity below is written
        self.store.event('acct', 'mac', T0 + 2000, 'stall-hold', 'a', hold)
        self.store.event('acct', 'mac', T0 + 2000, 'manager-notice', 'a', 'Two restores failed.')
        push = Mock()
        push.enqueue_notice.return_value = True
        push.has_event.return_value = False
        stalled = {'status': 'stalled', 'episodeStart': T0, 'taken': ['probe', 'hold']}

        def send(status, module):
            push.reset_mock()
            c = self.control()
            c.status = dict(status)
            with patch.dict(sys.modules, {'guardian_release_guard': module}):
                c.send_pending('acct', 'mac', push, T0 + 2005)
                c.send_pending('acct', 'mac', push, T0 + 2010)  # decided once
            return [call.args[3] for call in push.enqueue_notice.call_args_list]

        records = []

        class Keep(logging.Handler):
            def emit(self, record):
                records.append(record)

        keep = Keep(level=logging.WARNING)
        logging.getLogger('bloom.stall_control').addHandler(keep)
        self.addCleanup(logging.getLogger('bloom.stall_control').removeHandler, keep)
        self.assertEqual(send(stalled, fake), ['Two restores failed.'])  # never the manager's
        self.assertEqual(asked, [(T0, T0 + 2000)])  # since the silence began, until the hold
        told['value'] = False
        self.assertEqual(len(send(stalled, fake)), 2)
        told['value'] = True
        self.assertEqual(len(send(stalled, None)), 2)  # a build without the module
        self.assertEqual(len(send({'status': 'inactive'}, fake)), 2)  # no episode to compare
        later = {**stalled, 'episodeStart': T0 + 3000}  # a newer spell than this hold's
        self.assertEqual(len(send(later, fake)), 2)
        fake.problem_alerted = Mock(side_effect=RuntimeError('broken'))
        self.assertEqual(len(send(stalled, fake)), 2)  # never breaks the notices
        self.assertEqual(records, [])  # a missing module (or a failing check) isn't logged
        broken = ModuleType('guardian_release_guard')

        def fail(name):
            if name == 'problem_alerted':
                raise RuntimeError('broken on purpose')
            raise AttributeError(name)  # e.g. __file__, which the traceback's formatting reads

        broken.__getattr__ = fail  # there, but it fails when used: a module that can't load
        self.assertEqual(len(send(stalled, broken)), 2)
        self.assertEqual(
            [(r.levelname, r.getMessage()) for r in records],
            [('ERROR', 'Hold notices skip the update check: guardian_release_guard could not load')],
        )
        self.assertEqual(str(records[0].exc_info[1]), 'broken on purpose')  # with the error


class VerdictAsideTests(unittest.TestCase):
    """Sep 30, 00:02-01:08 (LOCKOUT-2026-09-30.md): Darkbloom restarted its service right after
    steady work, so the new session had no job and the session, then the peer trigger owned
    the stall (Macs like this one stayed busy). Guardian's verdict went from unknown to
    not_eligible, but the verdict trigger stands aside while another trigger owns the episode,
    so nothing recorded it. Logging only: one 'stall-shadow' per episode and verdict code,
    and every step, wait, restart and notice stays exactly as without it."""

    MINUTES = 80

    def setUp(self):
        self.h = History(':memory:')
        OptimizerStore(self.h)
        self.store = FakeStore(self.h)
        # 10 jobs a minute until T0, then Darkbloom's own restart: a new session at T0, no job.
        for m in flow('a', 30, 10) + silent('a', minutes=self.MINUTES):
            self.h.db.execute(
                'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('acct', 'mac', m['at'], m['model'], 60, m['jobs'], 0, 0),
            )
        # Demand held, but at 0.28 requests per warm Mac: under the restart's bar.
        for row in network(end=T0 + self.MINUTES * 60, active=28)['a']:
            self.h.db.execute(
                'INSERT OR REPLACE INTO opt_network VALUES(?,?,?,?,?,?)',
                (row['at'], 'a', row['active'], 0, row['warm'], 100),
            )
        # 5 Macs like this one at a median of 336 requests an hour; this one gets none.
        self.windows = [
            {
                'at': at,
                'start': at - 300,
                'model': 'a',
                'requests': 0 if at > T0 else 20,
                'trusted': True,
                'peers': 5,
                'peer_rates': (300, 320, 336, 350, 380),
            }
            for at in range(T0 - 900, T0 + self.MINUTES * 60 + 1, 300)
        ]
        self.raw = {'started_at': T0, 'pid': 1}

    def tearDown(self):
        self.h.close()

    def optimizer(self, signal):
        o = SimpleNamespace(
            store=self.store,
            home='/tmp',
            lock=__import__('threading').RLock(),
            detail='',
            last_demand_decision=None,
            tracking=lambda raw, now, cleared=True: {'counting': True},
            dispatch_stall_restart=Mock(return_value=True),
            network_evidence=SimpleNamespace(
                own_windows=lambda now: [w for w in self.windows if w['at'] <= now]
            ),
        )
        if signal:
            o.guardian_verdict = SimpleNamespace(stall_signal=signal)
        return o

    def run_night(self, signal, until=None):
        """Tick every minute from T0; the events, the restarts asked for and each status."""
        self.h.db.execute('DELETE FROM opt_events')
        self.store.events = []
        self.o = self.optimizer(signal)
        c = StallControl(self.o, keychain=lambda: 'key', route=Mock(), local=Mock())
        c.start_nudge = Mock(side_effect=lambda *a, started=None, **k: started() or True)
        settings, live = {'mode': 'demand'}, {'account': 'acct', 'device': 'mac'}
        statuses = []
        for at in range(T0 + 60, until or T0 + self.MINUTES * 60, 60):
            c.tick(at, settings, live, self.raw, 'a', [], {})
            statuses.append(c.snapshot(at))
        return list(self.store.events), self.o.dispatch_stall_restart.call_args_list, statuses

    @staticmethod
    def verdict(turns_at, code='not_eligible'):
        """Guardian's stall_signal: unknown (the session is new), then `code` from `turns_at`."""
        return lambda now: {
            'code': code if now >= turns_at else 'unknown',
            'model': 'a',
            'basePaid': False,
            'demandHeld': True,
            'silenceSeconds': now - T0,
        }

    def assert_unchanged(self, night, bare):
        events, restarts, statuses = night
        self.assertEqual([e for e in events if e[0] != 'stall-shadow'], bare[0])
        aside = ('verdictAside', 'verdictAsideArmed')
        # The restarts asked for (B22's): the same calls; the result they carry holds the aside
        # too, which the restart path never reads (only its trigger and reason).
        self.assertEqual(
            [(c.args[:-1], {k: v for k, v in c.args[-1].items() if k not in aside}) for c in restarts],
            [(c.args[:-1], c.args[-1]) for c in bare[1]],
        )
        self.assertEqual(
            [{k: v for k, v in s.items() if k not in aside} for s in statuses], bare[2]
        )
        for s in statuses:
            self.assertNotIn('shadow', s.get('taken') or [])

    def test_the_sep_30_night_logs_one_not_eligible_shadow_and_changes_nothing(self):
        bare = self.run_night(None)
        # The ladder without the verdict: a test request (session trigger, 5 min), then the
        # peer trigger's restart at 20 min despite the low pressure (B22: Macs like this one are
        # busy). This stand-in has no switch preflight to confirm it (confirm_restart), so after
        # 5 min it counts as a restart that couldn't start; then the hold (the manager's home
        # model, no escape).
        self.assertEqual(
            [e[0] for e in bare[0]], ['stall-probe', 'stall-unstarted', 'stall-hold']
        )
        self.assertTrue(bare[1])
        self.assertEqual(bare[1][0].args[-1]['trigger'], 'peers')
        self.assertEqual([s['trigger'] for s in bare[2]][-1], 'peers')
        night = self.run_night(self.verdict(T0 + 18 * 60))
        self.assert_unchanged(night, bare)
        shadows = [e for e in night[0] if e[0] == 'stall-shadow']
        self.assertEqual(len(shadows), 1)
        self.assertTrue(shadows[0][2].startswith(sr.aside_key('not_eligible')))
        self.assertIn('The peers trigger owns this stall', shadows[0][2])
        self.assertNotIn('conditions held', shadows[0][2])
        at = self.h.db.execute(
            "SELECT at FROM opt_events WHERE kind='stall-shadow'"
        ).fetchone()[0]
        self.assertEqual(at, T0 + 18 * 60)  # the first tick the verdict said not_eligible
        # While it was unknown nothing was recorded, and the status carries the code aside.
        self.assertNotIn('verdictAside', night[2][16])
        self.assertEqual(night[2][-1]['verdictAside'], 'not_eligible')

    def test_it_is_logged_while_the_ladder_holds(self):
        bare = self.run_night(None)
        hold = next(i for i, e in enumerate(bare[0]) if e[0] == 'stall-hold')
        night = self.run_night(self.verdict(T0 + 40 * 60))  # well after the hold at 20 min
        self.assert_unchanged(night, bare)
        self.assertEqual([e[0] for e in night[0]][hold + 1:], ['stall-shadow'])
        self.assertEqual(night[2][39]['reason'], bare[2][39]['reason'])  # the hold's reason

    def test_base_only_during_another_trigger_s_stall_is_logged_too(self):
        bare = self.run_night(None)
        signal = self.verdict(T0 + 30 * 60, code='base_only')

        def paid(now):
            return {**signal(now), 'basePaid': signal(now)['code'] == 'base_only'}

        night = self.run_night(paid)
        self.assert_unchanged(night, bare)
        shadows = [e for e in night[0] if e[0] == 'stall-shadow']
        self.assertEqual(len(shadows), 1)
        self.assertTrue(shadows[0][2].startswith(sr.aside_key('base_only')))
        self.assertIn("the verdict's base-reward conditions held", shadows[0][2])

    def test_one_per_episode_and_code_across_app_restarts(self):
        self.o = self.optimizer(None)
        at = T0 + 1200
        result = {'episodeStart': T0, 'trigger': 'peers', 'model': 'a'}
        codes = ('not_eligible', 'not_eligible', 'base_only', 'not_eligible')
        for _ in range(2):  # the second pass is a relaunched app
            c = StallControl(self.o, keychain=lambda: None, route=Mock(), local=Mock())
            for code in codes:
                at += 60
                c.aside('acct', 'mac', at, {**result, 'verdictAside': code})
            # A later episode gets its own row.
            c.aside('acct', 'mac', T0 + 7260, {**result, 'episodeStart': T0 + 7200,
                                               'verdictAside': 'not_eligible'})  # fmt: skip
            rows = [e[2].split(' The ')[0] for e in self.store.events]
            self.assertEqual(
                rows,
                [sr.aside_key('not_eligible'), sr.aside_key('base_only'),
                 sr.aside_key('not_eligible')],
            )  # fmt: skip
        # Any other code, or the verdict trigger's own episode, records nothing.
        for code in ('unknown', 'waiting', 'earning'):
            self.assertIsNone(
                sr.assess(flow('a', 30, 10) + silent('a', minutes=20), network(), [], [], None,
                          T0 + 1200, verdict={'code': code, 'model': 'a'}).get('verdictAside')
            )  # fmt: skip


class RequestTests(unittest.TestCase):
    def opener(self, response=None, error=None):
        def open_(request, timeout):
            self.request = request
            if error:
                raise error
            return io.BytesIO(json.dumps(response).encode())

        return SimpleNamespace(open=open_)

    def test_self_route_request_and_reply_codes(self):
        result = self_route(
            'gemma', 'k', opener=self.opener({'choices': [{'message': {'content': 'hi'}}]})
        )
        self.assertEqual(
            result, {'kind': 'self-route', 'ok': True, 'httpStatus': 200, 'code': 'served'}
        )
        self.assertEqual(self.request.get_header('X-darkbloom-route'), 'self')
        self.assertEqual(json.loads(self.request.data)['max_tokens'], 5)
        body = io.BytesIO(b'{"error":{"code":"model_not_loaded","message":"stale"}}')
        error = urllib.error.HTTPError('u', 409, 'conflict', {}, body)
        self.assertEqual(
            self_route('gemma', 'k', opener=self.opener(error=error))['code'], 'model_not_loaded'
        )
        self.assertEqual(
            self_route('gemma', 'k', opener=self.opener(error=OSError()))['code'], 'unreachable'
        )
        self.assertEqual(
            self_route('gemma', 'k', opener=self.opener(error=__import__('socket').timeout()))[
                'code'
            ],
            'timeout',
        )
        wrapped = urllib.error.URLError(__import__('socket').timeout('timed out'))
        self.assertEqual(
            self_route('gemma', 'k', opener=self.opener(error=wrapped))['code'], 'timeout'
        )

    def test_default_opener_never_follows_redirects_or_uses_proxies(self):
        import stall_control

        built = []
        real = urllib.request.build_opener

        def capture(*handlers):
            built.extend(handlers)
            return self.opener(error=urllib.error.HTTPError('u', 302, 'found', {}, io.BytesIO(b'')))

        with unittest.mock.patch.object(stall_control.urllib.request, 'build_opener', capture):
            self.assertEqual(self_route('gemma', 'k')['code'], 'http-302')
        proxies = [h for h in built if isinstance(h, urllib.request.ProxyHandler)]
        self.assertEqual([h.proxies for h in proxies], [{}])
        redirect = next(h for h in built if isinstance(h, urllib.request.HTTPRedirectHandler))
        self.assertIsNone(
            redirect.redirect_request(None, None, 302, 'found', {}, 'https://elsewhere.example')
        )
        self.assertIs(urllib.request.build_opener, real)

    def test_keychain_lookup(self):
        ok = Mock(return_value=SimpleNamespace(returncode=0, stdout='abc123\n'))
        self.assertEqual(api_key(ok), 'abc123')
        self.assertEqual(ok.call_args[0][0][-2:], ['bloom-darkbloom-api-key', '-w'])
        self.assertIsNone(api_key(Mock(return_value=SimpleNamespace(returncode=44, stdout=''))))
        self.assertIsNone(api_key(Mock(side_effect=OSError())))


class DecisionTests(unittest.TestCase):
    def test_recovery_run_counts_toward_the_daily_budget(self):
        h = History(':memory:')
        try:
            d = DemandOptimizer(h, OptimizerStore(h))
            decision = {
                'at': T0,
                'kind': 'recovery',
                'target': 'a',
                'policy': policy({'maxSwitchesPerDay': 2}),
                'reason': 'x',
                'stall': {},
            }
            run = d.begin_recovery('acct', 'mac', decision, T0)
            d.finish(run, 'acct', 'mac', T0 + 60, 'switched', 50, None)
            self.assertEqual(d.runs('acct', 'mac', T0 + 60)[0]['decision']['kind'], 'recovery')
            d.begin_recovery('acct', 'mac', {**decision, 'at': T0 + 100}, T0 + 100)
            with self.assertRaises(ValueError):
                d.begin_recovery('acct', 'mac', {**decision, 'at': T0 + 200}, T0 + 200)
        finally:
            h.close()


class SwitchTests(unittest.TestCase):
    setUp = controller_tests.DemandControllerTests.setUp
    tearDown = controller_tests.DemandControllerTests.tearDown
    setup_demand = controller_tests.DemandControllerTests.setup_demand
    advance = controller_tests.DemandControllerTests.advance

    def restart_result(self):
        return {
            'step': 'restart',
            'model': 'a',
            'status': 'stalled',
            'reason': 'Still no work while network demand held.',
            'silenceSeconds': 600,
            'baselineJobsPerMinute': 12,
            'demandHeld': True,
            'episodeStart': self.now - 600,
            'taken': ['probe'],
        }

    def test_tick_dispatches_a_same_model_restart_before_any_demand_decision(self):
        self.setup_demand()
        self.o.switch = Mock()
        self.o.stall.evaluate = Mock(return_value=self.restart_result())
        self.advance(0)
        self.o.switch.assert_called_once_with('a', 'a', 'acct', self.live['device'])
        self.assertEqual(self.o.state['pending']['demandKind'], 'stall-restart')
        self.o.demand_decision.assert_not_called()

    def test_guarded_restart_runs_on_the_same_model_without_a_purge(self):
        self.setup_demand()
        self.o.state['pending'] = {
            'model': 'a',
            'previous': 'a',
            'kind': 'demand',
            'demandKind': 'stall-restart',
        }
        self.o.stall.evaluate = Mock(return_value=self.restart_result())
        self.o.purge_before_load = Mock(return_value=False)
        self.o.command = Mock()
        self.o.verify_started = Mock(return_value=True)
        self.o.switch('a', 'a', 'acct', self.live['device'])
        self.o.command.assert_called_once_with('a', ['--local-endpoint', '--port', '8000'], {})
        self.o.purge_before_load.assert_not_called()
        self.assertEqual(self.o.state['mode'], 'demand')
        runs = self.o.demand_auto.runs('acct', self.live['device'], self.now + 60)
        self.assertEqual(runs[0]['decision']['kind'], 'recovery')
        with self.h.lock:
            kinds = [r[0] for r in self.h.db.execute('SELECT kind FROM opt_events ORDER BY id')]
            detail = self.h.db.execute(
                "SELECT detail FROM opt_events WHERE kind='switching'"
            ).fetchone()[0]
        self.assertEqual(kinds[:3], ['stall-restart', 'switching', 'switched'])
        self.assertIn('same model', detail)

    def test_a_restart_keeps_every_downloaded_model_with_a_plain_restart(self):
        """B52 (Oct 3): provider.toml says `enabled_models = []` (every downloaded model). The
        stall restart on the same model is a plain `darkbloom restart`; `start --model a` would
        write enabled_models = ["a"] and stop serving models downloaded later."""
        self.setup_demand()
        toml = self.o.home / '.config/darkbloom/provider.toml'
        toml.parent.mkdir(parents=True, exist_ok=True)
        toml.write_text('[backend]\nenabled_models = []\n')
        before = toml.read_bytes()
        self.o.state['pending'] = {
            'model': 'a',
            'previous': 'a',
            'kind': 'demand',
            'demandKind': 'stall-restart',
        }
        self.o.stall.evaluate = Mock(return_value=self.restart_result())
        self.o.purge_before_load = Mock(return_value=False)
        self.o.command = Mock()
        self.o.restart_service = Mock()
        self.o.verify_started = Mock(return_value=True)
        self.o.switch('a', 'a', 'acct', self.live['device'])
        self.o.command.assert_not_called()
        self.o.restart_service.assert_called_once()
        self.assertEqual(self.o.restart_service.call_args.args[0], 'optimizer.demand')
        self.assertEqual(toml.read_bytes(), before)
        self.assertEqual(self.o.state['mode'], 'demand')

    def test_restart_is_dropped_when_work_resumed(self):
        self.setup_demand()
        self.o.state['pending'] = {
            'model': 'a',
            'previous': 'a',
            'kind': 'demand',
            'demandKind': 'stall-restart',
        }
        self.o.stall.evaluate = Mock(
            return_value={**self.restart_result(), 'step': None, 'status': 'ok'}
        )
        self.o.command = Mock()
        self.o.switch('a', 'a', 'acct', self.live['device'])
        self.o.command.assert_not_called()
        self.assertEqual(self.o.state['mode'], 'demand')
        self.assertNotIn('pending', self.o.state)


# ---- B23: Darkbloom stops paying the base reward (Sep 30 00:02-06:05) ------------------------

R = T0 + 120  # Darkbloom's own restart, 2 min into the first epoch after the last paid one
FAILED = (
    "Test request through Darkbloom failed (model_not_loaded). Darkbloom's record of this Mac "
    'is out of date.'
)
SERVED = 'Test request through Darkbloom was served.'


def lost_signal(now, **kw):
    """guardian_verdict.stall_signal() of Sep 30: not eligible, 3 epochs in a row without base
    while ready, from T0 (the last base row, at T0 + 80, paid the epoch before)."""
    return {
        'code': 'not_eligible',
        'model': 'gemma',
        'since': T0 + 300,
        'silenceSeconds': 900,
        'basePaid': False,
        'demandHeld': False,
        'peersBusy': None,
        'onBattery': False,
        'accountShared': False,
        'link': 'unknown',
        'at': now - 30,
        'reasons': ['epochs_missed'],
        'providerOnline': True,
        'lastBaseAt': T0 + 80,
        'baseMissedEpochs': 3,
        'baseSince': T0,
        **kw,
    }


def lost_minutes(now, extra=()):
    """Steady gemma work until Darkbloom's own restart at R, then warm and silent to `now`."""
    rows = flow('gemma', 30, 12, end=R) + silent('gemma', start=R, minutes=int((now - R) // 60) + 1)
    changed = {m['at']: m for m in extra}
    return [changed.get(m['at'], m) for m in rows if m['at'] <= now]


class LostBaseTests(unittest.TestCase):
    """B23 (stall_recovery.base_lost), Sep 30 on Andrew's Mac: Darkbloom's own restart at 00:02
    began a session its coordinator had lost. Warm and trusted locally, it got no base reward
    from the 00:00 epoch until 05:46; its test request came back model_not_loaded; 5 similar Macs
    were busy. Once Darkbloom's verdict says not eligible and 3 ready epochs in a row went without
    base, with evidence, one restart of the same model, the spell's only one; a notice ~25 min
    later if the base isn't back; nothing once it is."""

    NOW = T0 + 18 * 60  # 00:18: the third epoch without base (00:10-00:15) is visible

    def lost(self, now=None, signal=None, attempts=(), tests=None, peers=None, loaded=True,
             ready_from=R + 40, minutes=None, session=R, model='gemma', switches=()):  # fmt: skip
        now = self.NOW if now is None else now
        return sr.base_lost(
            lost_signal(now) if signal is None else signal,
            list(attempts),
            [(T0 + 9 * 60, 'stall-nudge', FAILED)] if tests is None else list(tests),
            peers,
            model,
            loaded,
            ready_from,
            lost_minutes(now) if minutes is None else minutes,
            session,
            now,
            switches,
        )

    def test_three_missed_epochs_and_a_failed_test_request_restart_once(self):
        r = self.lost()
        self.assertEqual(r['step'], 'restart')
        self.assertEqual((r['since'], r['missedEpochs']), (T0, 3))
        self.assertIn('no base reward for 3 epochs in a row', r['reason'])
        self.assertIn('a test request came back “model not loaded”', r['reason'])
        self.assertIn('Restarting Darkbloom on the same model once', r['reason'])
        # Missed epochs count, not how long the verdict has said not eligible: two are too few.
        self.assertIsNone(self.lost(signal=lost_signal(self.NOW, baseMissedEpochs=2)))
        # Only on Darkbloom's own not_eligible: never while it still judges a new session, or
        # during an outage, asleep, stopped or offline.
        for code, reason in (('unknown', 'waiting'), ('unknown', 'network_outage'),
                             ('unknown', 'credits_stale'), ('asleep', 'no_samples'),
                             ('paused', 'user_stopped'), ('offline', 'provider_offline')):  # fmt: skip
            signal = lost_signal(self.NOW, code=code, reasons=[reason])
            self.assertIsNone(self.lost(signal=signal), reason)
        # Recorded as the ladder's restart, it is this spell's one: the next tick does no other.
        done = [{'at': self.NOW + 5, 'step': 'restart', 'model': 'gemma'}]
        r = self.lost(self.NOW + 60, attempts=done)
        self.assertEqual((r['step'], r['blocked'], r['restartAt']), (None, True, self.NOW + 5))

    def test_no_evidence_no_restart(self):
        self.assertIsNone(self.lost(tests=()))
        # Failures that say nothing about Darkbloom's routing: a rejected key, a low balance, no
        # connection, the local engine.
        for detail in (
            'Test request through Darkbloom failed (invalid_api_key). The stored API key was rejected.',
            'Test request through Darkbloom failed (insufficient). The account has too little balance.',
            'Test request through Darkbloom failed (unreachable). Darkbloom could not be reached.',
            'Test request to the local engine (no API key stored) failed (timeout).',
        ):
            self.assertIsNone(self.lost(tests=[(T0 + 540, 'stall-nudge', detail)]), detail)
        # Routing failures: a timeout, no provider found, a 503.
        for code in ('timeout', 'no_available_provider', 'http-503'):
            detail = 'Test request through Darkbloom failed (%s).' % code
            self.assertEqual(self.lost(tests=[(T0 + 540, 'stall-nudge', detail)])['step'], 'restart')
        # A test request from the session before Darkbloom's own restart is not this one's.
        self.assertIsNone(self.lost(tests=[(R - 60, 'stall-nudge', FAILED)]))
        # Served, then no work for 5 minutes: unhelpful, so evidence (B15's own one too).
        for kind in ('stall-nudge', 'switch-probe'):
            detail = SERVED if kind == 'stall-nudge' else 'New session on gemma: one test ' \
                'request so Darkbloom measures this Mac right away. ' + SERVED
            r = self.lost(tests=[(self.NOW - 300, kind, detail)])
            self.assertEqual(r['step'], 'restart', kind)
            self.assertIn('was served but brought no work in 5 min', r['reason'])
            self.assertIsNone(self.lost(tests=[(self.NOW - 240, kind, detail)]), kind)  # too soon
        # The ladder's test request is one job; a second job after it is work.
        test = [(self.NOW - 420, 'stall-nudge', SERVED)]
        own = {'at': self.NOW - 420, 'model': 'gemma', 'seconds': 60, 'jobs': 1}
        self.assertEqual(self.lost(tests=test, minutes=lost_minutes(self.NOW, [own]))['step'], 'restart')
        more = {'at': self.NOW - 360, 'model': 'gemma', 'seconds': 60, 'jobs': 1}
        self.assertIsNone(self.lost(tests=test, minutes=lost_minutes(self.NOW, [own, more])))
        # Macs like this one busy for 20 minutes while none reached it (B22's evidence).
        self.assertIsNone(self.lost(tests=(), peers=peer_windows(T0, self.NOW)))  # 15 min
        now = T0 + 21 * 60
        r = self.lost(now, signal=lost_signal(now), tests=(), peers=peer_windows(T0, now))
        self.assertEqual(r['step'], 'restart')
        self.assertIn('5 similar Macs got a median of 336 requests an hour', r['reason'])

    def test_no_action_once_the_base_or_work_is_back(self):
        for code in ('earning', 'base_only'):
            self.assertIsNone(self.lost(signal=lost_signal(self.NOW, code=code)), code)
        # The restart helped: a base row after it, so it isn't this (over) spell's.
        done = [{'at': self.NOW, 'step': 'restart', 'model': 'gemma'}]
        now = self.NOW + 40 * 60
        back = lost_signal(now, code='base_only', lastBaseAt=self.NOW + 900, baseMissedEpochs=0,
                           baseSince=None)  # fmt: skip
        self.assertIsNone(self.lost(now, signal=back, attempts=done))
        # Base back, then gone again later that night: the count starts over from the new row.
        again = lost_signal(now, lastBaseAt=self.NOW + 900, baseMissedEpochs=2, baseSince=self.NOW + 780)
        self.assertIsNone(self.lost(now, signal=again, attempts=done))
        # Jobs in this Mac's own minutes since just before the verdict (<= 150 s old): work is
        # arriving whatever the verdict says. No restart, and after one no notice either.
        job = {'at': self.NOW - 120, 'model': 'gemma', 'seconds': 60, 'jobs': 3}
        self.assertIsNone(self.lost(minutes=lost_minutes(self.NOW, [job])))
        due = self.NOW + sr.BASE_NOTICE_SECONDS + 60
        job = {'at': due - 120, 'model': 'gemma', 'seconds': 60, 'jobs': 3}
        r = self.lost(due, signal=lost_signal(due), attempts=done, minutes=lost_minutes(due, [job]))
        self.assertEqual((r['step'], r['blocked']), (None, True))

    def test_a_fresher_local_reading_beats_a_stale_verdict(self):
        """G3's verdict can be 150 s old. At an idle unload it says not eligible, link
        model_not_loaded; BloomGauge reloads within a minute, while that verdict is still served.
        The Mac's own reading (loaded since the reload) wins: no restart on the stale verdict."""
        stale = lost_signal(self.NOW, at=self.NOW - 140, link='model_not_loaded')
        self.assertIsNone(self.lost(signal=stale, ready_from=self.NOW - 50))
        # Made while the model was still unloaded, even when its link read unknown.
        stale = lost_signal(self.NOW, at=self.NOW - 140)
        self.assertIsNone(self.lost(signal=stale, ready_from=self.NOW - 100))
        self.assertEqual(self.lost(signal=stale, ready_from=self.NOW - 200)['step'], 'restart')
        # Not loaded now, or no ready run in the Mac's own minutes.
        self.assertIsNone(self.lost(loaded=False))
        self.assertIsNone(self.lost(ready_from=None))
        # Another visible broken link is another path's to fix (trust, memory, heat, a drain).
        for link in ('trust', 'memory_pressure', 'thermal', 'drained', 'coordinator_offline'):
            self.assertIsNone(self.lost(signal=lost_signal(self.NOW, link=link)), link)

    def test_ready_since_reads_a_reload_from_the_minutes(self):
        now = T0 + 3600 + 30  # 30 s into a minute
        rows = silent('gemma', start=T0, minutes=40)  # ready until T0 + 40 min, then unloaded
        reload = {'at': T0 + 55 * 60, 'model': 'gemma', 'seconds': 25, 'jobs': 0}
        rows += [reload] + silent('gemma', start=T0 + 56 * 60, minutes=4)
        rows += [{'at': T0 + 3600, 'model': 'gemma', 'seconds': 12, 'jobs': 0}]  # in progress
        self.assertEqual(sr.ready_since(rows, 'gemma', now), T0 + 55 * 60 + 35)
        self.assertEqual(sr.ready_since(rows[:40], 'gemma', T0 + 40 * 60), T0)  # no gap: the first
        self.assertIsNone(sr.ready_since(rows[:40], 'gemma', T0 + 43 * 60))  # not ready now
        self.assertIsNone(sr.ready_since(rows, 'qwen', now))
        # Minutes recorded ahead of `now` are ignored.
        self.assertEqual(sr.ready_since(rows + silent('gemma', T0 + 3660, 5), 'gemma', now),
                         T0 + 55 * 60 + 35)  # fmt: skip

    def test_one_episode_with_the_peer_restart(self):
        """B22's peer restart came first (00:24): it is the spell's one restart. B23 adds none,
        and posts its notice 25 min after that one if the base is still missing."""
        b22 = [{'at': T0 + 660, 'step': 'probe', 'model': 'gemma'},
               {'at': T0 + 1440, 'step': 'restart', 'model': 'gemma'}]  # fmt: skip
        new = T0 + 1440 + 40  # the session B22's restart started
        now = T0 + 1440 + 600
        r = self.lost(now, signal=lost_signal(now, baseMissedEpochs=6), attempts=b22, session=new)
        self.assertEqual((r['step'], r['blocked']), (None, True))
        self.assertEqual(r['holds'], ('restart', 'escape', 'hold'))  # Darkbloom: not eligible
        self.assertIn('won’t restart it again tonight', r['reason'])
        # While G3 still judges B22's new session (waiting), only the ladder's restart waits: its
        # escape and hold go on as before B23.
        waiting = lost_signal(now, code='unknown', reasons=['waiting'])
        self.assertEqual(self.lost(now, signal=waiting, attempts=b22, session=new)['holds'],
                         ('restart',))  # fmt: skip
        now = T0 + 1440 + sr.BASE_NOTICE_SECONDS + 60
        r = self.lost(now, signal=lost_signal(now, baseMissedEpochs=8), attempts=b22, session=new)
        self.assertEqual(r['step'], 'hold')
        self.assertIn('26 min after BloomGauge restarted it', r['reason'])
        # A restart before the last base row belongs to an earlier spell, but its spacing holds.
        early = [{'at': T0 - 1200, 'step': 'restart', 'model': 'gemma'}]
        self.assertIsNone(self.lost(attempts=early))
        later = T0 - 1200 + sr.RESTART_SPACING_SECONDS
        self.assertEqual(self.lost(later, signal=lost_signal(later), attempts=early)['step'], 'restart')

    def test_every_gate_of_its_own_blocks_it(self):
        pair = selection_key(['gemma', 'qwen'])
        self.assertIsNone(self.lost(signal=lost_signal(self.NOW, accountShared=True)))
        self.assertIsNone(self.lost(signal=lost_signal(self.NOW, model='qwen')))
        self.assertIsNone(self.lost(signal=lost_signal(self.NOW, model=pair), model=pair))
        self.assertIsNone(self.lost(signal=lost_signal(self.NOW, providerOnline=False)))
        self.assertIsNone(self.lost(signal=lost_signal(self.NOW, lastBaseAt=None)))
        self.assertIsNone(sr.base_lost(None, [], [], None, 'gemma', True, R, [], R, self.NOW))
        # The ladder's caps: 3 restarts a day, 1 h apart.
        day = [{'at': T0 - 3 * 3600 - i * 4000, 'step': 'restart', 'model': 'gemma'} for i in range(3)]
        self.assertIsNone(self.lost(attempts=day))

    def test_a_notice_about_25_min_after_a_restart_that_did_not_help(self):
        done = [{'at': self.NOW, 'step': 'restart', 'model': 'gemma', 'base': True}]
        self.lost = functools.partial(self.lost, session=self.NOW + 40)  # the restart's session
        due = self.NOW + sr.BASE_NOTICE_SECONDS
        r = self.lost(due - 60, signal=lost_signal(due - 60), attempts=done)
        self.assertEqual((r['step'], r['blocked']), (None, True))
        self.assertIn('if the base reward isn’t back by', r['reason'])
        # B23's own restart holds the ladder's escape and hold back even while G3 still
        # judges the new session, so they don't pre-empt this notice.
        waiting = lost_signal(due - 60, code='unknown', reasons=['waiting'])
        r = self.lost(due - 60, signal=waiting, attempts=done)
        self.assertEqual(r['holds'], ('restart', 'escape', 'hold'))
        r = self.lost(due + 60, signal=lost_signal(due + 60), attempts=done)
        self.assertEqual(r['step'], 'hold')
        self.assertTrue(r['reason'].startswith('Darkbloom still pays this Mac no base reward, 26 '
                                               'min after BloomGauge restarted it at'))  # fmt: skip
        self.assertIn('won’t restart it again tonight; ask in Darkbloom’s Slack', r['reason'])
        self.assertNotIn('alarm', r['reason'].lower())
        # While the verdict still judges the new session (unknown, waiting) it goes out too.
        waiting = lost_signal(due + 60, code='unknown', reasons=['waiting'])
        self.assertEqual(self.lost(due + 60, signal=waiting, attempts=done)['step'], 'hold')
        # Not on a verdict made before it was due, with Darkbloom not running or the model not
        # loaded.
        for kw, loaded in (({'at': due - 10}, True), ({'providerOnline': False}, True), ({}, False)):
            r = self.lost(due + 60, signal=lost_signal(due + 60, **kw), attempts=done, loaded=loaded)
            self.assertEqual((r['step'], r['blocked']), (None, True), kw)
        # A verdict that can't say whether the base is missing (stale earnings, an outage,
        # BloomGauge's own command): no notice and no block; the ladder decides.
        for reason in ('credits_stale', 'network_outage', 'switching'):
            signal = lost_signal(due + 60, code='unknown', reasons=[reason])
            self.assertIsNone(self.lost(due + 60, signal=signal, attempts=done), reason)
        # Told once: no second notice, and no restart after it.
        told = done + [{'at': due + 60, 'step': 'hold', 'model': 'gemma'}]
        r = self.lost(due + 3600, signal=lost_signal(due + 3600, baseMissedEpochs=20), attempts=told)
        self.assertEqual((r['step'], r['blocked']), (None, True))
        self.assertIn('ask in Darkbloom’s Slack', r['reason'])
        # A restart that couldn't start is the spell's attempt too, with its own words.
        # It was waited on already (5 min of refusals, or BASE_HELD_SECONDS held back): the
        # notice goes out at once.
        unstarted = [{'at': self.NOW, 'step': 'unstarted', 'model': 'gemma'}]
        r = self.lost(self.NOW + 60, signal=lost_signal(self.NOW + 60), attempts=unstarted)
        self.assertEqual(r['step'], 'hold')
        self.assertIn('BloomGauge’s restart at', r['reason'])
        self.assertIn('couldn’t start', r['reason'])

    def test_a_recorded_restart_that_never_went_out_counts_as_one_that_couldnt_start(self):
        """The switch preflight records the restart, then a later check refuses it: no new
        session. 15 minutes on, that is a restart that couldn't start: the notice says so, and
        B23 still restarts no more that night."""
        done = [{'at': self.NOW, 'step': 'restart', 'model': 'gemma', 'base': True}]
        now = self.NOW + 14 * 60
        r = self.lost(now, signal=lost_signal(now), attempts=done)  # the session from before it
        self.assertEqual((r['step'], r['blocked']), (None, True))
        now = self.NOW + sr.BASE_RUN_SECONDS
        r = self.lost(now, signal=lost_signal(now), attempts=done)
        self.assertEqual(r['step'], 'hold')
        self.assertIn('couldn’t start', r['reason'])
        r = self.lost(now, signal=lost_signal(now), attempts=done, session=self.NOW + 40)
        self.assertEqual(r['step'], None)  # it did go out: the notice comes at 25 min

    def test_after_bloomgauges_own_switch_only_epochs_wholly_after_it_count(self):
        """The first base payment after BloomGauge's own switch or restart comes a median 7.9
        min after warm and ready (p90 11.8), and a served test request with no work follows many
        a new session. So after such a switch B23 needs Darkbloom's own count (missedEpochs, from
        the switch on) to reach 3, not the count from the last base row."""
        switch = [T0 + 100]  # BloomGauge's switch after the last base row (T0 + 80)
        served = [(self.NOW - 400, 'switch-probe', SERVED)]
        r = self.lost(tests=served, switches=switch, session=T0 + 130, ready_from=T0 + 160,
                      signal=lost_signal(self.NOW, missedEpochs=2))  # fmt: skip
        self.assertIsNone(r)
        now = T0 + 23 * 60
        r = self.lost(now, tests=served, switches=switch, session=T0 + 130, ready_from=T0 + 160,
                      signal=lost_signal(now, missedEpochs=3, baseMissedEpochs=4))  # fmt: skip
        self.assertEqual(r['step'], 'restart')
        # A switch before the last base row (the base came after it) changes nothing.
        r = self.lost(switches=[T0 - 600], signal=lost_signal(self.NOW, missedEpochs=2))
        self.assertEqual(r['step'], 'restart')

    def test_no_second_restart_that_night(self):
        done = [{'at': self.NOW, 'step': 'restart', 'model': 'gemma'}]
        told = done + [{'at': self.NOW + sr.BASE_NOTICE_SECONDS + 60, 'step': 'hold', 'model': 'gemma'}]
        for hours in (1.5, 4, 8, 11.9):  # more missed epochs, a new session, a fresh failed test
            now = self.NOW + int(hours * 3600)
            kw = dict(signal=lost_signal(now, baseMissedEpochs=int(hours * 12)),
                      tests=[(now - 600, 'stall-nudge', FAILED)], session=now - 1200,
                      ready_from=now - 1100)  # fmt: skip
            r = self.lost(now, attempts=told, **kw)
            self.assertEqual((r['step'], r['blocked']), (None, True), hours)
            self.assertEqual(self.lost(now, attempts=done, **kw)['step'], 'hold')  # never a restart
        # After BASE_NIGHT_SECONDS it is another night.
        now = self.NOW + sr.BASE_NIGHT_SECONDS
        r = self.lost(now, signal=lost_signal(now, baseMissedEpochs=150), attempts=done,
                      tests=[(now - 600, 'stall-nudge', FAILED)], session=now - 1200,
                      ready_from=now - 1100)  # fmt: skip
        self.assertEqual(r['step'], 'restart')

    def test_probe_outcomes_are_read_from_their_sentences(self):
        self.assertEqual(sr.probe_outcome(FAILED),
                         {'served': False, 'code': 'model_not_loaded', 'routed': True})  # fmt: skip
        self.assertEqual(sr.probe_outcome('New session on gemma: one test request so Darkbloom '
                                          'measures this Mac right away. ' + SERVED),
                         {'served': True, 'code': 'served', 'routed': True})  # fmt: skip
        local = 'Test request to the local engine (no API key stored) was served.'
        self.assertEqual(sr.probe_outcome(local)['routed'], False)
        self.assertIsNone(sr.probe_outcome('Restarting gemma on the same model.'))
        self.assertIsNone(sr.probe_outcome(None))

    def test_after_a_darkbloom_outage_it_waits_three_epochs(self):
        from network_health import after_wait

        ended = {'since': T0, 'end': T0 + 600}
        result = {'step': 'restart', 'trigger': 'base', 'episodeStart': T0}
        self.assertEqual(after_wait(result, ended), sr.BASE_OUTAGE_SECONDS)
        self.assertGreaterEqual(sr.BASE_OUTAGE_SECONDS, sr.BASE_MISSED_EPOCHS * 300)


def lost_raw(now, **kw):
    """daemon-state of the lost session: running, warm and trusted, serving gemma."""
    return {
        'started_at': R,
        'pid': 1,
        'written_at': now - 2,
        'advertised_models': ['gemma'],
        'current_model': 'gemma',
        'warm_models': ['gemma'],
        'trust': {'status': 'online'},
        'lifecycle': {'outcome': 'serving', 'remaining': 0},
        **kw,
    }


class LostBaseControlTests(unittest.TestCase):
    """B23 inside the ladder (StallControl) on a stand-in optimizer: the Sep 30 night with no
    network demand readings, so the ladder's own triggers stay quiet and only B23 acts."""

    def setUp(self):
        self.h = History(':memory:')
        OptimizerStore(self.h)
        self.store = FakeStore(self.h)
        self.o = SimpleNamespace(
            store=self.store,
            home='/tmp',
            lock=__import__('threading').RLock(),
            detail='',
            last_demand_decision=None,
            tracking=lambda raw, now, cleared=True: {'counting': True},
            dispatch_stall_restart=Mock(return_value=True),
        )
        for m in lost_minutes(T0 + 8 * 3600):
            self.h.db.execute(
                'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('acct', 'mac', m['at'], m['model'], 60, m['jobs'], 0, 0),
            )
        self.signal = {}  # overrides of lost_signal
        self.o.guardian_verdict = SimpleNamespace(
            stall_signal=lambda now: lost_signal(now, **self.signal)
        )
        self.settings = {'mode': 'demand'}
        self.live = {'account': 'acct', 'device': 'mac'}
        self.store.event('acct', 'mac', T0 + 540, 'stall-nudge', 'gemma', FAILED)

    def tearDown(self):
        self.h.close()

    def control(self):
        c = StallControl(self.o, keychain=lambda: 'key', route=Mock(), local=Mock())
        c.start_nudge = Mock(return_value=False)  # no test request leaves the test
        return c

    def tick(self, c, now, **raw):
        return c.tick(now, self.settings, self.live, lost_raw(now, **raw), 'gemma', [], {})

    def kinds(self):
        return [e[0] for e in self.store.events if e[0].startswith('stall-') and e[0] != 'stall-nudge']

    def test_one_restart_through_the_stall_path_then_one_notice(self):
        c = self.control()
        self.signal = {'baseMissedEpochs': 2}
        self.assertFalse(self.tick(c, T0 + 17 * 60))
        self.o.dispatch_stall_restart.assert_not_called()
        self.signal = {}
        at = T0 + 18 * 60
        self.assertTrue(self.tick(c, at))
        self.o.dispatch_stall_restart.assert_called_once()
        result = self.o.dispatch_stall_restart.call_args.args[-1]
        self.assertEqual((result['step'], result['trigger'], result['model']), ('restart', 'base', 'gemma'))
        # The switch preflight confirms it once, which records the ladder's restart.
        decision = c.confirm_restart('acct', 'mac', lost_raw(at + 5), 'gemma', policy(), at + 5)
        self.assertEqual((decision['kind'], decision['stall']['trigger']), ('recovery', 'base'))
        self.assertIsNone(c.confirm_restart('acct', 'mac', lost_raw(at + 6), 'gemma', policy(), at + 6))
        self.assertEqual(self.kinds(), ['stall-restart'])
        # The new session is lost too: no second restart, then one notice ~25 min later.
        for now in range(at + 60, at + 60 * 60, 60):
            self.tick(c, now, started_at=at + 40)
        self.o.dispatch_stall_restart.assert_called_once()
        self.assertEqual(self.kinds(), ['stall-restart', 'stall-hold'])
        told = next(e for e in mac_events(self.h) if e[1] == 'stall-hold')
        self.assertTrue(at + sr.BASE_NOTICE_SECONDS <= told[0] <= at + 27 * 60, told)
        self.assertIn('no base reward', told[3])
        push = Mock()
        push.enqueue_notice.return_value = True
        c.send_pending('acct', 'mac', push, told[0] + 30)
        push.enqueue_notice.assert_called_once()
        self.assertEqual(push.enqueue_notice.call_args.args[2], 'BloomGauge · no base reward')
        self.assertIn('no base reward', push.enqueue_notice.call_args.args[3])

    LADDER = {'step': 'restart', 'status': 'stalled', 'trigger': 'peers', 'model': 'gemma',
              'episodeStart': R, 'reason': sr.PEER_NOTE + ' Restarting.', 'taken': ['probe']}  # fmt: skip

    def test_after_b23s_restart_the_ladder_adds_no_restart_escape_or_hold(self):
        """B22 and B23 share one episode: after B23's restart the peer trigger's restart
        (B22) waits, and so do the ladder's escape and hold, for B23's notice."""
        ladder = self.LADDER
        c = self.control()
        self.store.event('acct', 'mac', T0 + 18 * 60, 'stall-restart', 'gemma', 'B23')
        with patch('stall_control.assess', return_value=dict(ladder)):
            self.assertFalse(self.tick(c, T0 + 24 * 60))
            for step in ('escape', 'hold'):
                with patch('stall_control.assess', return_value={**ladder, 'step': step}):
                    self.assertFalse(self.tick(c, T0 + 25 * 60))
        self.o.dispatch_stall_restart.assert_not_called()
        self.assertEqual(self.kinds(), ['stall-restart'])
        self.assertIn('won’t restart it again tonight', c.snapshot(T0 + 25 * 60)['reason'])

    def test_after_b22s_restart_b23_adds_none_and_posts_its_notice(self):
        """The other way round: B22's peer restart at 00:24 came first; then B23's conditions
        all hold, yet it adds no restart, only its notice ~25 min after B22's."""
        ladder = self.LADDER
        c = self.control()
        self.store.event('acct', 'mac', T0 + 24 * 60, 'stall-restart', 'gemma', 'B22')
        self.signal = {'baseMissedEpochs': 5}
        with patch('stall_control.assess', return_value={**ladder, 'step': None}):
            self.assertFalse(self.tick(c, T0 + 30 * 60, started_at=T0 + 24 * 60 + 40))
            self.assertEqual(self.kinds(), ['stall-restart'])
            now = T0 + 24 * 60 + sr.BASE_NOTICE_SECONDS + 60
            self.tick(c, now, started_at=T0 + 24 * 60 + 40)
        self.o.dispatch_stall_restart.assert_not_called()
        self.assertEqual(self.kinds(), ['stall-restart', 'stall-hold'])

    def test_its_own_command_in_flight_doesnt_undo_the_confirmation(self):
        """Between the dispatch and the switch preflight G3 may refresh while BloomGauge's own
        restart is pending: its verdict then says unknown (switching), with no count. The
        preflight reads the verdict that called for the restart (a few minutes at most)."""
        c = self.control()
        at = T0 + 18 * 60
        self.assertTrue(self.tick(c, at))
        self.signal = {'code': 'unknown', 'reasons': ['switching'], 'baseMissedEpochs': None,
                       'link': None}  # fmt: skip
        decision = c.confirm_restart('acct', 'mac', lost_raw(at + 5), 'gemma', policy(), at + 5)
        self.assertEqual(decision['stall']['trigger'], 'base')
        # Without that verdict (another app run, or too old) there is nothing to confirm.
        self.tearDown()
        self.setUp()
        c = self.control()
        self.signal = {'code': 'unknown', 'reasons': ['switching'], 'baseMissedEpochs': None}
        self.assertIsNone(c.confirm_restart('acct', 'mac', lost_raw(at + 5), 'gemma', policy(), at + 5))
        c.base_signal = lost_signal(at - 300)
        self.assertIsNone(c.confirm_restart('acct', 'mac', lost_raw(at + 5), 'gemma', policy(), at + 5))

    def test_a_restart_a_gate_keeps_holding_back_ends_in_a_notice(self):
        """The restart budget (or an update, a drain) refuses B23's restart every time: after
        BASE_HELD_SECONDS it counts as one that couldn't start and the notice goes out at once;
        no restart that night."""
        self.o.dispatch_stall_restart = Mock(return_value=False)  # refused (stall.held)
        self.o.detail = 'BloomGauge restarted Darkbloom 3 times in the last hour.'
        c = self.control()
        at = T0 + 18 * 60
        for now in range(at, at + sr.BASE_HELD_SECONDS + 120, 60):
            self.tick(c, now)
        self.assertEqual(self.kinds(), ['stall-unstarted', 'stall-hold'])
        events = mac_events(self.h)
        unstarted = next(e for e in events if e[1] == 'stall-unstarted')
        self.assertEqual(unstarted[0], at + sr.BASE_HELD_SECONDS)
        self.assertIn('held back for 25 minutes (BloomGauge restarted Darkbloom 3 times', unstarted[3])
        hold = next(e for e in events if e[1] == 'stall-hold')
        self.assertLessEqual(hold[0] - unstarted[0], 60)
        self.assertIn('couldn’t start', hold[3])
        tries = self.o.dispatch_stall_restart.call_count
        for now in range(at + 30 * 60, at + 3 * 3600, 60):
            self.tick(c, now)
        self.assertEqual(self.o.dispatch_stall_restart.call_count, tries)
        self.assertEqual(self.kinds(), ['stall-unstarted', 'stall-hold'])

    def test_the_ladders_earlier_tries_in_the_episode_dont_use_up_b23s_restart(self):
        """The ladder restarted an hour before in the same ladder episode (its tries are kept
        by episode): B23's restart is its spell's own and goes out, not 'couldn't start'. A
        confirmed restart clears the tries."""
        c = self.control()
        c.restart_tries = {'episode': R, 'first': T0 - 3000, 'last': T0 - 3000}
        at = T0 + 18 * 60
        self.assertTrue(self.tick(c, at))
        self.assertEqual(self.kinds(), [])
        self.o.dispatch_stall_restart.assert_called_once()
        self.assertIsNotNone(c.confirm_restart('acct', 'mac', lost_raw(at + 5), 'gemma', policy(), at + 5))
        self.assertEqual(c.restart_tries, {})
        attempts = c.observations('acct', 'mac', at + 60)[2]
        self.assertEqual([(a['step'], a.get('base')) for a in attempts], [('restart', True)])

    def test_autopilot_or_an_inactive_ladder_is_left_alone(self):
        c = self.control()
        self.assertFalse(self.tick(c, T0 + 18 * 60, autopilot={'enabled': True}))
        self.o.dispatch_stall_restart.assert_not_called()
        # Your Stop (or anything that leaves the Mac not counting) turns the ladder off.
        self.o.tracking = lambda raw, now, cleared=True: {'counting': False}
        self.assertFalse(self.tick(c, T0 + 19 * 60))
        self.assertEqual(c.snapshot(T0 + 19 * 60)['status'], 'inactive')
        self.o.dispatch_stall_restart.assert_not_called()
        self.assertEqual(self.kinds(), [])

    def test_a_darkbloom_outage_holds_it(self):
        health = SimpleNamespace(
            outage=lambda now, model=None: {'since': T0, 'scope': 'network', 'key': None,
                                            'dropPct': 70, 'detail': ''},  # fmt: skip
            signal=lambda now, model=None: 'warm',
            ended_outage=lambda now, model=None: None,
            jitter=0,
        )
        self.o.network_health = health
        c = self.control()
        self.assertFalse(self.tick(c, T0 + 18 * 60))
        self.o.dispatch_stall_restart.assert_not_called()
        self.assertIn('Waiting for Darkbloom to recover', c.snapshot(T0 + 18 * 60)['reason'])


# ---- B30: Darkbloom's own update left many Macs without work (Sep 30, 0.9.12) --------------

UPDATE = {'at': R, 'version': '0.9.12', 'previous': '0.9.11', 'change': 'update',
          'model': None, 'source': 'restart budget'}  # fmt: skip


def fleet(state='down', now=380, baseline=500, scope='model', models=('gemma',)):
    """network_health.fleet_drop() as B30 reads it (the Sep 30 gpt-oss wave: 500 -> 380)."""
    drop = round(1 - now / baseline, 3)
    return {'scope': scope, 'models': list(models), 'baseline': baseline, 'now': now,
            'drop': drop, 'sustained': drop, 'peak': drop, 'minutes': 15, 'state': state}  # fmt: skip


class UpdateHoldTests(unittest.TestCase):
    """B30 (stall_recovery.update_hold) over B23's restart: after Darkbloom updated itself
    within 6 h, many Macs down >= FLEET_DROP from the same hour on the days before for 15 min
    means a restart can't help: one notice naming the update instead. A dip just begun waits a
    little; a feed that can't tell, no update, or an old one: B23's restart as before."""

    NOW = LostBaseTests.NOW

    def lost(self, now=None, update=UPDATE, fleet=None, attempts=(), signal=None, tests=None):
        now = self.NOW if now is None else now
        return sr.base_lost(
            lost_signal(now) if signal is None else signal,
            list(attempts),
            [(T0 + 9 * 60, 'stall-nudge', FAILED)] if tests is None else tests,
            None,
            'gemma',
            True,
            R + 40,
            lost_minutes(now),
            R,
            now,
            (),
            update=update,
            fleet=fleet,
        )

    def told_at(self, now=None, **kw):
        """base_lost at `now` (default: UPDATE_NOTICE_DELAY_SECONDS after the update), B23's
        conditions met (the epochs missed by then)."""
        now = R + sr.UPDATE_NOTICE_DELAY_SECONDS if now is None else now
        missed = 3 + max(0, (now - self.NOW) // 300)
        return self.lost(now, signal=lost_signal(now, baseMissedEpochs=missed), **kw)

    def test_held_at_once_told_only_if_it_lasts_30_minutes(self):
        """BK Main, Oct 1: the hold starts the moment other Macs are down; its one notice goes
        out once the update is UPDATE_NOTICE_DELAY_SECONDS old and they still are."""
        self.assertEqual(sr.UPDATE_NOTICE_DELAY_SECONDS, 30 * 60)
        r = self.lost(fleet=fleet())  # 00:18, 16 min after the update
        self.assertEqual((r['step'], r['blocked'], r['update']), (None, True, True))
        self.assertEqual(r['holds'], ('restart', 'escape', 'hold'))
        self.assertIn('BloomGauge is waiting for Darkbloom', r['reason'])
        early = self.told_at(R + sr.UPDATE_NOTICE_DELAY_SECONDS - 60, fleet=fleet())
        self.assertEqual((early['step'], early['blocked']), (None, True))
        r = self.told_at(fleet=fleet())
        self.assertEqual((r['step'], r['update']), ('hold', True))
        self.assertEqual(r['reason'], sr.update_notice(UPDATE, fleet()))

    def test_a_short_dip_holds_and_tells_nobody(self):
        """(a) A re-verify dip right after the update (down at +5, clear by +20): held while it
        lasts, then B23's restart as before; no update notice at any point."""
        r = self.lost(fleet=fleet())
        self.assertEqual((r['step'], r['blocked']), (None, True))
        now = R + 21 * 60
        r = self.told_at(now, fleet=fleet('usual', now=495))
        self.assertEqual(r['step'], 'restart')
        self.assertNotIn('update', r)

    def test_a_wave_first_seen_after_30_minutes_is_told_at_once(self):
        """(c) Other Macs first down 45 min after the update (B23 waited for its own evidence
        till then, or the wave came late): the notice right away."""
        r = self.told_at(R + 45 * 60, fleet=fleet())
        self.assertEqual((r['step'], r['update']), ('hold', True))

    def test_many_macs_down_after_the_update_is_one_notice_not_a_restart(self):
        r = self.told_at(fleet=fleet())
        self.assertEqual((r['step'], r['update'], r['since']), ('hold', True, T0))
        self.assertEqual(
            r['reason'],
            'Darkbloom updated itself to 0.9.12 at %s and many Macs lost work too. Restarting '
            'won’t help; BloomGauge is waiting for Darkbloom. (Macs serving gemma: 380, usually '
            '500.)' % sr.clock(R),
        )
        self.assertNotIn('alarm', r['reason'].lower())
        # A thin model is judged by all models; a downgrade or rollback is named as one.
        whole = fleet(now=2300, baseline=2580, scope='all')
        for change in ('downgrade', 'rollback'):
            back = {**UPDATE, 'version': '0.9.11', 'previous': '0.9.12', 'change': change}
            r = self.told_at(update=back, fleet=whole)
            self.assertIn('Darkbloom went back to 0.9.11 at', r['reason'])
            self.assertIn('(Macs serving any model: 2,300, usually 2,580.)', r['reason'])

    def test_the_phone_push_keeps_the_whole_notice(self):
        """web_push cuts a body at 240 characters: the notice fits with the longest model ids in
        Darkbloom's catalog (and a longer one), a rollback's words and 5-digit counts."""
        import web_push

        update = {**UPDATE, 'version': '0.10.123', 'change': 'rollback', 'at': R + 11 * 3600}
        for model in ('gemma-4-26b-qat-4bit', 'qwen3.6-35b-a3b-vl-mtp-mxfp8',
                      'EigenLabs/Qwen3.8-27B-4bit-mtp', 'x' * 40):  # fmt: skip
            text = sr.update_notice(update, fleet(now=38000, baseline=50000, models=(model,)))
            self.assertLessEqual(len(text), 240, text)
            push = Mock()
            web_push.WebPush.enqueue_notice(push, 'acct', 'k', 'BloomGauge · Darkbloom update', text)
            self.assertEqual(push.enqueue_payload.call_args.args[2]['body'], text)
            self.assertTrue(text.endswith('.)'))
            self.assertIn(sr.UPDATE_HOLD_WORDS, text)

    def test_after_the_notice_it_holds_until_other_macs_recover_then_restarts_once(self):
        told = [{'at': self.NOW, 'step': 'hold', 'model': 'gemma', 'update': True}]
        for state in ('down', 'dipping', 'easing'):
            r = self.lost(self.NOW + 3600, fleet=fleet(state), attempts=told,
                          signal=lost_signal(self.NOW + 3600, baseMissedEpochs=15))  # fmt: skip
            self.assertEqual((r['step'], r['blocked']), (None, True), state)
            self.assertEqual(r['holds'], ('restart', 'escape', 'hold'))
            self.assertIn('BloomGauge is waiting for Darkbloom', r['reason'])
        # Every minute of the last 15 back above the line (Sep 30: the fleet at 04:40-04:45,
        # this Mac still unpaid): this Mac's own stall now, so B23's one restart.
        now = self.NOW + 4 * 3600
        r = self.lost(now, fleet=fleet('usual', now=498), attempts=told,
                      signal=lost_signal(now, baseMissedEpochs=55))  # fmt: skip
        self.assertEqual(r['step'], 'restart')
        self.assertIn('Restarting Darkbloom on the same model once', r['reason'])
        # The restart counts as the spell's one: B23's notice follows as before, no second one.
        done = told + [{'at': now + 5, 'step': 'restart', 'model': 'gemma', 'base': True}]
        r = self.lost(now + 60, fleet=fleet('down'), attempts=done,
                      signal=lost_signal(now + 60, baseMissedEpochs=55))  # fmt: skip
        self.assertEqual((r['step'], r['blocked'], r['restartAt']), (None, True, now + 5))

    def test_one_notice_per_version_even_after_a_paid_epoch(self):
        """S5: the base reward flickers back for one epoch after the notice (Sep 30 had
        zero-paying settlements at 04:41/04:46), then stops again with other Macs still down: a
        new spell, but no second notice for the same update, and after B23's one restart no
        second restart. A newer version change gets its own notice."""
        told = [{'at': self.NOW, 'step': 'hold', 'model': 'gemma', 'update': True}]
        now = self.NOW + 2 * 3600
        flicker = lost_signal(now, lastBaseAt=now - 1500, baseSince=now - 1500 - 80)
        tests = [(now - 600, 'stall-nudge', FAILED)]  # this spell's own evidence
        self.lost = functools.partial(self.lost, tests=tests)
        r = self.lost(now, fleet=fleet(), attempts=told, signal=flicker)
        self.assertEqual((r['step'], r['blocked']), (None, True))
        self.assertIn('BloomGauge is waiting for Darkbloom', r['reason'])
        # Other Macs recovered and B23 restarted once (the spell before the flicker): not again.
        done = told + [{'at': self.NOW + 3600, 'step': 'restart', 'model': 'gemma', 'base': True}]
        r = self.lost(now, fleet=fleet('usual', now=500), attempts=done, signal=flicker)
        self.assertEqual((r['step'], r['blocked']), (None, True))
        self.assertIn('restarted Darkbloom once at %s and won’t restart it again tonight'
                      % sr.clock(self.NOW + 3600), r['reason'])  # fmt: skip
        # Darkbloom updated itself again after the notice: that version's own notice.
        newer = {**UPDATE, 'at': self.NOW + 3000, 'version': '0.9.13'}
        r = self.lost(now, update=newer, fleet=fleet(), attempts=told, signal=flicker)
        self.assertEqual(r['step'], 'hold')
        self.assertIn('0.9.13', r['reason'])

    def test_after_the_notice_the_6_h_window_doesnt_end_the_hold(self):
        """S4: the update is over 6 h old and other Macs are still down: the notice promised
        to wait until they recover, so no restart then; once they do, B23's one restart. The
        night ends the hold (BASE_NIGHT_SECONDS after the notice)."""
        told = [{'at': self.NOW, 'step': 'hold', 'model': 'gemma', 'update': True}]
        now = R + sr.UPDATE_RECENT_SECONDS + 60
        late = lost_signal(now, baseMissedEpochs=72)
        r = self.lost(now, fleet=fleet(), attempts=told, signal=late)
        self.assertEqual((r['step'], r['blocked']), (None, True))
        self.assertIn('BloomGauge is waiting for Darkbloom', r['reason'])
        r = self.lost(now, fleet=fleet('usual', now=500), attempts=told, signal=late)
        self.assertEqual(r['step'], 'restart')
        # Never told: past 6 h the update explains nothing (as before).
        self.assertEqual(self.lost(now, fleet=fleet(), signal=late)['step'], 'restart')
        # The night is over: the old notice no longer holds anything.
        now = self.NOW + sr.BASE_NIGHT_SECONDS + 60
        late = lost_signal(now, baseMissedEpochs=150)
        self.assertEqual(self.lost(now, fleet=fleet(), attempts=told, signal=late)['step'],
                         'restart')  # fmt: skip

    def test_after_the_notice_a_gap_in_the_feed_keeps_the_hold_a_while(self):
        """S3: the capacity feed can't tell for a while (a sleep, capacity API errors in the same
        incident): after the notice that keeps the hold for UPDATE_UNKNOWN_SECONDS, then B23's
        restart as before. Before any notice, an unknown feed is B23 as before."""
        told = [{'at': self.NOW, 'step': 'hold', 'model': 'gemma', 'update': True}]
        now = self.NOW + 3600
        signal = lost_signal(now, baseMissedEpochs=15)
        gap = {'state': 'unknown', 'models': ['gemma'], 'unknownSince': now - 600}
        r = self.lost(now, fleet=gap, attempts=told, signal=signal)
        self.assertEqual((r['step'], r['blocked']), (None, True))
        self.assertIn('no fresh readings of other Macs right now', r['reason'])
        long_gap = {**gap, 'unknownSince': now - sr.UPDATE_UNKNOWN_SECONDS}
        self.assertEqual(self.lost(now, fleet=long_gap, attempts=told, signal=signal)['step'],
                         'restart')  # fmt: skip
        self.assertEqual(self.lost(fleet=gap)['step'], 'restart')  # never told
        r = self.lost(now, fleet=None, attempts=told, signal=signal)
        self.assertEqual(r['step'], 'restart')  # no idea since when: as before

    def test_when_the_ladder_restarted_first_its_notice_names_the_update(self):
        """S6: B22's peer restart (or the session trigger's) came before B23's third epoch, so B30
        was never asked. With other Macs down, the notice ~25 min later names the update and
        says BloomGauge waits (no "darkbloom doctor"); once told, no other notice for it."""
        ladder = [{'at': T0 + 14 * 60, 'step': 'restart', 'model': 'gemma'}]
        now = T0 + 14 * 60 + sr.BASE_NOTICE_SECONDS + 60
        signal = lost_signal(now, baseMissedEpochs=8)
        r = self.lost(now, fleet=fleet(), attempts=ladder, signal=signal)
        self.assertEqual((r['step'], r['update']), ('hold', True))
        self.assertEqual(r['reason'], sr.update_notice(UPDATE, fleet()))
        self.assertNotIn('doctor', r['reason'])
        # An update under UPDATE_NOTICE_DELAY_SECONDS old: neither notice yet.
        recent = {**UPDATE, 'at': now - 10 * 60}
        r = self.lost(now, update=recent, fleet=fleet(), attempts=ladder, signal=signal)
        self.assertEqual((r['step'], r['blocked']), (None, True))
        self.assertNotIn('doctor', r['reason'])
        # Other Macs as usual: the restart's own notice, as before.
        r = self.lost(now, fleet=fleet('usual', now=500), attempts=ladder, signal=signal)
        self.assertEqual(r['step'], 'hold')
        self.assertIn('ask in Darkbloom’s Slack about', r['reason'])
        # B30's notice already out for this update (an earlier spell): no second one.
        told = [{'at': T0 - 3000, 'step': 'hold', 'model': 'gemma', 'update': True}]
        early = {**UPDATE, 'at': T0 - 3600}
        r = self.lost(now, update=early, fleet=fleet(), attempts=told + ladder, signal=signal)
        self.assertEqual((r['step'], r['blocked']), (None, True))
        self.assertIn('BloomGauge is waiting for Darkbloom', r['reason'])

    def test_a_dip_that_has_just_begun_is_waited_for_briefly(self):
        r = self.lost(fleet=fleet('dipping'))
        self.assertEqual((r['step'], r['blocked']), (None, True))
        self.assertEqual(r['holds'], ('restart', 'escape', 'hold'))  # no ladder notice first
        self.assertIn('BloomGauge waits a few minutes before restarting', r['reason'])
        # At most 3 epochs past B23's own 3: then the restart as before.
        late = lost_signal(self.NOW + 900, baseMissedEpochs=6)
        self.assertEqual(self.lost(self.NOW + 900, fleet=fleet('dipping'), signal=late)['step'],
                         'restart')  # fmt: skip
        # A dip that is ending (the latest minute back above the line) is no reason to wait.
        self.assertEqual(self.lost(fleet=fleet('easing'))['step'], 'restart')

    def test_a_lone_stall_an_unknown_feed_or_no_recent_update_restarts_as_before(self):
        for label, update, value in (
            ('other Macs as usual', UPDATE, fleet('usual', now=495)),
            ('feed stale or days missing', UPDATE, None),
            ('no version change', None, fleet()),
            ('an update 6 h ago', {**UPDATE, 'at': self.NOW - sr.UPDATE_RECENT_SECONDS - 1},
             fleet()),
        ):  # fmt: skip
            r = self.lost(update=update, fleet=value)
            self.assertEqual(r['step'], 'restart', label)
            self.assertNotIn('update', r, label)
        # B23's own conditions still come first: no evidence, no restart and no notice either.
        signal = lost_signal(self.NOW, baseMissedEpochs=2)
        self.assertIsNone(self.lost(fleet=fleet(), signal=signal))


class UpdateHoldControlTests(unittest.TestCase):
    """B30 inside the ladder (StallControl): the version change from the restart budget's
    record (as guardian_report.darkbloom_change reads it) and the public capacity feed from
    opt_network, on the Sep 30 night shape (routable 500 -> 380 from 00:10, back at `back`)."""

    setUp = LostBaseControlTests.setUp
    tearDown = LostBaseControlTests.tearDown
    control = LostBaseControlTests.control
    tick = LostBaseControlTests.tick
    kinds = LostBaseControlTests.kinds

    def feed(self, back=None, days=3):
        """Routable gemma Macs: 500 on the days before (this hour +-9 h), 380 from R + 8 min
        until `back`, 500 again after it."""
        rows = []
        for k in range(1, days + 1):
            for at in range(T0 - k * 86400 - 3600, T0 - k * 86400 + 9 * 3600, 30):
                rows.append((at, 'gemma', 500))
        for at in range(T0 - 3600, T0 + 9 * 3600, 30):
            down = R + 480 <= at < (back or float('inf'))
            rows.append((at, 'gemma', 380 if down else 500))
        with self.h.lock:
            self.h.db.executemany(
                'INSERT INTO opt_network VALUES(?,?,0,0,?,?)', [(a, m, v, v) for a, m, v in rows]
            )
            self.h.db.commit()

    def updated(self, c, update=UPDATE):
        within = sr.UPDATE_RECENT_SECONDS + sr.BASE_NIGHT_SECONDS  # as StallControl reads it
        c.darkbloom_change = lambda now: update if 0 <= now - update['at'] <= within else None

    @unittest.skipIf(importlib.util.find_spec('guardian_report') is None, 'public tree')
    def test_the_update_record_as_the_app_reads_it(self):
        """G9's first-run record (guardian_release_events, 'recorded'), through
        guardian_report.darkbloom_change: found for the 6 h and a night after it, not later."""
        import guardian_release_guard

        guardian_release_guard.ensure_table(self.h)
        with self.h.lock:
            self.h.db.execute(
                'INSERT INTO guardian_release_events(at,kind,version,previous,status,detail) '
                'VALUES(?,?,?,?,?,?)',
                (R, 'darkbloom', '0.9.12', '0.9.11', 'recorded',
                 json.dumps({'change': 'update', 'firstRun': True})),
            )  # fmt: skip
            self.h.db.commit()
        c = self.control()
        found = c.darkbloom_change(R + sr.UPDATE_RECENT_SECONDS + 3600)
        self.assertEqual((found['at'], found['version'], found['change']), (R, '0.9.12', 'update'))
        gone = R + sr.UPDATE_RECENT_SECONDS + sr.BASE_NIGHT_SECONDS + 61
        self.assertIsNone(c.darkbloom_change(gone))
        # Through the ladder: the recorded update and other Macs down make B30's hold, and its
        # notice once the update is UPDATE_NOTICE_DELAY_SECONDS old.
        self.feed()
        at = T0 + 25 * 60
        self.assertFalse(self.tick(c, at))
        self.assertEqual(self.kinds(), [])
        self.signal = {'baseMissedEpochs': 7}
        self.assertFalse(self.tick(c, R + sr.UPDATE_NOTICE_DELAY_SECONDS))
        self.assertEqual(self.kinds(), ['stall-hold'])

    @unittest.skipIf(importlib.util.find_spec('guardian_report') is None, 'public tree')
    def test_a_failed_and_rolled_back_update_counts_from_its_first_sign(self):
        """Oct 1: 0.9.15 at 18:08 CDT failed three starts and was rolled back at 18:25 (no
        promotion). B30 dates it at 18:08 (guardian_report.update_moment), through the relaunch
        and the rollback, then follows 0.9.16 (19:31) and 0.9.17 (21:08)."""
        import guardian_release_guard
        from test_guardian_report import OCT_1, utc

        guardian_release_guard.ensure_table(self.h)
        with self.h.lock:
            for when, kind, version, previous, status, detail in OCT_1:
                self.h.db.execute(
                    'INSERT INTO guardian_release_events(at,kind,version,previous,status,detail) '
                    'VALUES(?,?,?,?,?,?)',
                    (utc(when), kind, version, previous, status, json.dumps(detail)),
                )
            self.h.db.commit()
        c = self.control()
        for now, at, version in (
            ('10-01 23:20:00', '10-01 23:08:56', '0.9.15'),
            ('10-01 23:30:00', '10-01 23:08:56', '0.9.15'),
            ('10-02 00:35:00', '10-02 00:31:18', '0.9.16'),
            ('10-02 02:10:00', '10-02 02:08:38', '0.9.17'),
        ):
            found = c.darkbloom_change(utc(now))
            self.assertEqual((found['at'], found['version'], found['change']),
                             (utc(at), version, 'update'), now)  # fmt: skip
        words = sr.update_words(c.darkbloom_change(utc('10-01 23:30:00')))
        self.assertTrue(words.startswith('Darkbloom updated itself to 0.9.15 at '), words)

    def test_a_dip_not_read_down_yet_waits(self):
        """Read every minute (network_health.FLEET_READING 'every'), a dip 9 of the last 15
        minutes old is only 'dipping' at B23's third missed epoch: B23 waits, then tells."""
        import network_health

        self.feed()
        c = self.control()
        self.updated(c)
        at = T0 + 18 * 60
        with patch.object(network_health, 'FLEET_READING', 'every'):
            self.assertFalse(self.tick(c, at))
            self.assertIn('BloomGauge waits a few minutes', c.snapshot(at)['reason'])
            self.assertEqual(self.kinds(), [])
            for now in range(at, R + sr.UPDATE_NOTICE_DELAY_SECONDS + 60, 60):
                self.signal = {'baseMissedEpochs': 3 + (now - at) // 300}
                self.tick(c, now)
        self.o.dispatch_stall_restart.assert_not_called()
        self.assertEqual(self.kinds(), ['stall-hold'])

    def test_the_sep_30_night_holds_and_tells_once(self):
        self.feed()
        c = self.control()
        self.updated(c)
        # B23's third missed epoch: the dip (380 against 500 in the half hour before the update)
        # is 9 of the last 15 minutes, a majority (FLEET_READING 'median'): held, and its notice
        # once the update is UPDATE_NOTICE_DELAY_SECONDS old with other Macs still down.
        at = T0 + 18 * 60
        self.assertFalse(self.tick(c, at))
        self.assertEqual(self.kinds(), [])
        self.assertIn('BloomGauge is waiting for Darkbloom', c.snapshot(at)['reason'])
        for now in range(at, at + 5 * 3600, 60):
            self.signal = {'baseMissedEpochs': 3 + (now - at) // 300}
            self.tick(c, now)
        self.o.dispatch_stall_restart.assert_not_called()
        self.assertEqual(self.kinds(), ['stall-hold'])
        told = next(e for e in mac_events(self.h) if e[1] == 'stall-hold')
        # At the update + UPDATE_NOTICE_DELAY_SECONDS, the first tick after it.
        notice = R + sr.UPDATE_NOTICE_DELAY_SECONDS
        self.assertTrue(notice <= told[0] <= notice + 60, told[0] - R)
        self.assertIn('Darkbloom updated itself to 0.9.12 at %s' % sr.clock(R), told[3])
        self.assertIn(sr.UPDATE_HOLD_WORDS, told[3])
        attempts = c.observations('acct', 'mac', told[0] + 60)[2]
        self.assertEqual([(a['step'], a.get('update')) for a in attempts], [('hold', True)])
        push = Mock()
        push.enqueue_notice.return_value = True
        c.send_pending('acct', 'mac', push, told[0] + 30)
        push.enqueue_notice.assert_called_once()
        self.assertEqual(push.enqueue_notice.call_args.args[2], 'BloomGauge · Darkbloom update')
        self.assertIn('Restarting won’t help', push.enqueue_notice.call_args.args[3])
        # N5: 5 h in (past the ladder's 3-h episode, and its own triggers never armed here) the
        # stall card still shows B30's hold and why.
        status = c.snapshot(now)
        self.assertEqual((status['status'], status['step'], status['trigger']), ('stalled', None, None))
        self.assertLessEqual(status['episodeStart'], T0)
        self.assertIn('BloomGauge is waiting for Darkbloom', status['reason'])
        self.assertTrue(status['base']['update'])

    def test_other_macs_recover_and_this_one_doesnt_one_restart(self):
        back = T0 + 3 * 3600
        self.feed(back=back)
        c = self.control()
        self.updated(c)
        start = T0 + 18 * 60
        for now in range(start, back + 30 * 60, 60):
            self.signal = {'baseMissedEpochs': 3 + (now - start) // 300}
            if self.tick(c, now):
                break
        self.assertEqual(self.kinds(), ['stall-hold'])
        self.o.dispatch_stall_restart.assert_called_once()
        self.assertTrue(back + 15 * 60 <= now <= back + 17 * 60, (now - back) / 60)
        result = self.o.dispatch_stall_restart.call_args.args[-1]
        self.assertEqual((result['step'], result['trigger']), ('restart', 'base'))

    def test_a_feed_gap_after_the_notice_holds_until_it_has_lasted_too_long(self):
        """S3 through StallControl: the capacity feed stops 40 min after the notice. The hold
        stays for UPDATE_UNKNOWN_SECONDS once the feed can't tell, then B23 restarts as before."""
        self.feed()
        c = self.control()
        self.updated(c)
        start, stop, restarted = T0 + 18 * 60, T0 + 60 * 60, None
        for now in range(start, stop + 60 * 60, 60):
            if now >= stop:
                with self.h.lock:  # no readings after the stop
                    self.h.db.execute('DELETE FROM opt_network WHERE at>?', (stop,))
                    self.h.db.commit()
            self.signal = {'baseMissedEpochs': 3 + (now - start) // 300}
            if self.tick(c, now):
                restarted = now
                break
        self.assertEqual(self.kinds(), ['stall-hold'])
        self.assertIsNotNone(restarted)
        # Unknown once the newest reading is 3 min old, then UPDATE_UNKNOWN_SECONDS more.
        unknown = stop + 180
        self.assertGreater(restarted - stop, 30 * 60)  # well past the old ~18 min
        self.assertTrue(unknown + sr.UPDATE_UNKNOWN_SECONDS <= restarted
                        <= unknown + sr.UPDATE_UNKNOWN_SECONDS + 120, (restarted - stop) / 60)  # fmt: skip

    def test_a_sleep_during_a_feed_gap_doesnt_use_up_the_allowance(self):
        """R1: the feed stopped telling 7 min before the Mac slept for 2 h, and still can't
        after the wake. Only awake time counts toward UPDATE_UNKNOWN_SECONDS: no restart at the
        wake, B23's restart once 30 min of awake time without readings have passed."""
        self.feed()
        c = self.control()
        self.updated(c)
        start, stop = T0 + 18 * 60, T0 + 60 * 60
        asleep, wake = stop + 10 * 60, stop + 2 * 3600 + 10 * 60
        restarted = None
        for now in list(range(start, asleep, 60)) + list(range(wake, wake + 40 * 60, 60)):
            if now >= stop:
                with self.h.lock:  # no readings after the stop, asleep or awake
                    self.h.db.execute('DELETE FROM opt_network WHERE at>?', (stop,))
                    self.h.db.commit()
            self.signal = {'baseMissedEpochs': 3 + (now - start) // 300}
            if self.tick(c, now):
                restarted = now
                break
        self.assertEqual(self.kinds(), ['stall-hold'])
        self.assertIsNotNone(restarted)
        before = asleep - 60 - (stop + 180)  # unknown and awake before the sleep: ~6 min
        due = wake + sr.UPDATE_UNKNOWN_SECONDS - before
        self.assertTrue(due - 120 <= restarted <= due + 120, (restarted - wake) / 60)
        self.assertGreater(restarted - wake, 20 * 60)

    def test_without_the_feed_or_guardian_b23_restarts_as_before(self):
        c = self.control()  # no opt_network rows: can't tell
        self.updated(c)
        self.assertTrue(self.tick(c, T0 + 18 * 60))
        self.tearDown()
        self.setUp()
        self.feed()
        c = self.control()
        with patch.dict('sys.modules', {'guardian_report': None}):  # the public build
            self.assertIsNone(c.darkbloom_change(T0 + 18 * 60))
            self.assertTrue(self.tick(c, T0 + 18 * 60))
        self.assertEqual(self.kinds(), [])


def mac_events(h):
    with h.lock:
        return [tuple(r) for r in h.db.execute('SELECT at,kind,model,detail FROM opt_events ORDER BY id')]

if __name__ == '__main__':
    unittest.main()
