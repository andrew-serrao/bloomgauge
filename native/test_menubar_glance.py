"""The menu bar glance (menubar_glance.py): Guardian's verdict → the icon's state, the idle "!"
threshold, and the menu's words and pace line. Real verdicts come from test_guardian_verdict's
synthetic Macs (the Sep 29 lockout, the Sep 26 drained night, a stop, a switch)."""

import json
import pathlib
import shutil
import subprocess
import types
import unittest

import menubar_glance as mg
from swift_harness import compile_swift

try:  # Guardian is private: the public build has neither the module nor its fixtures.
    import guardian_verdict as gv
    import test_guardian_verdict as tgv
except Exception:
    gv = tgv = None

NOW = 1_790_700_000


def verdict(code, *reasons, **fields):
    return {'code': code, 'reasons': list(reasons), 'minutes': None, 'lastJobAt': None, **fields}


def snapshot(now=NOW, online=True, rate=0.061, status='live', earnings='ok', quick=None):
    """`rate`: the steady 30-minute pace; `quick`: the 5-minute one (the same unless given)."""
    return {
        'at': now - 1,
        'provider': {'online': online},
        'earnings': {'status': earnings},
        'pulse': {
            'status': status,
            'windows': {
                '1800': {'ratePerHour': rate},
                '300': {'ratePerHour': rate if quick is None else quick},
            },
        },
    }


class MappingTests(unittest.TestCase):
    def view(self, v, snap=None, **kwargs):
        g = mg.glance(v, snapshot() if snap is None else snap, NOW, **kwargs)
        return g['state'], g['icon'], g['title']

    def test_every_verdict_maps_to_a_state_an_icon_and_words(self):
        cases = [
            (verdict('earning'), ('earning', 'plain', 'Serving')),
            (
                verdict('base_only', 'demand_held', 'no_paid_jobs', minutes=23),
                ('idle', 'alert', 'Waiting for paid jobs 23 min'),
            ),
            (
                verdict('base_only', 'peers_busy', 'no_paid_jobs', minutes=175),
                ('idle', 'alert', 'Waiting for paid jobs 2 h 55 min'),
            ),
            # A quiet network: the same words, no "!".
            (
                verdict('base_only', 'demand_fell', 'no_paid_jobs', minutes=23),
                ('idle', 'plain', 'Waiting for paid jobs 23 min'),
            ),
            # Macs under 24 GB get no base reward; a shared account can't use another Mac's:
            # nothing says the work is out there, so no "!" either.
            (
                verdict('unknown', 'model_not_loaded', 'no_base_reward', minutes=40),
                ('idle', 'plain', 'Waiting for paid jobs 40 min'),
            ),
            (
                verdict('unknown', 'account_shared', 'no_paid_jobs', minutes=16),
                ('idle', 'plain', 'Waiting for paid jobs 16 min'),
            ),
            (verdict('unknown', 'waiting'), ('idle', 'plain', 'Waiting for paid jobs')),
            (
                verdict('unknown', 'model_not_loaded', 'waiting'),
                ('idle', 'plain', 'Loading'),
            ),
            (
                verdict('not_eligible', 'epochs_missed', link='coordinator_offline'),
                ('problem', 'problem', 'Not earning · not connected'),
            ),
            (
                verdict('not_eligible', 'epochs_missed', link='memory_pressure'),
                ('problem', 'problem', 'Not earning · memory full'),
            ),
            (
                verdict('not_eligible', 'account_shared', 'not_ready', link='drained'),
                ('problem', 'problem', 'Not earning · Darkbloom paused'),
            ),
            (
                verdict('not_eligible', 'epochs_missed', link=None),
                ('problem', 'problem', 'Not earning · not counted'),
            ),
            (
                verdict('offline', 'provider_offline', link='provider_offline'),
                ('problem', 'problem', 'Not earning · not running'),
            ),
            (
                verdict('unknown', 'network_outage'),
                ('problem', 'problem', 'Not earning · Darkbloom side'),
            ),
            # Deliberate quiet is never an alarm (as Overview's callout).
            (
                verdict('paused', 'user_stopped'),
                ('paused', 'paused', 'Stopped · by you'),
            ),
            (
                verdict('paused', 'guardian_scope_stopped'),
                ('paused', 'paused', 'Stopped · by you'),
            ),
            # A pause on purpose says who holds Darkbloom (guardian_pause.py): Paused, not Stopped
            # (Andrew, Oct 27: "paused for power").
            (
                verdict('paused', 'guardian_paused_battery'),
                ('paused', 'paused', 'Paused for power'),
            ),
            (
                verdict('paused', 'guardian_paused_user'),
                ('paused', 'paused', 'Paused by you'),
            ),
            (
                verdict('paused', 'guardian_paused_addon'),
                ('paused', 'paused', 'Paused by an add-on'),
            ),
            (verdict('unknown', 'switching'), ('unknown', 'plain', 'Switching')),
            (
                verdict('unknown', 'autopilot_changing'),
                ('unknown', 'plain', 'Switching · Autopilot'),
            ),
            (
                verdict('unknown', 'darkbloom_updating'),
                ('unknown', 'plain', 'Stopped · update'),
            ),
            (verdict('unknown', 'no_account'), ('unknown', 'plain', 'Darkbloom isn’t set up yet')),
            (verdict('asleep', 'no_samples'), ('unknown', 'plain', 'Checking…')),
            (verdict('something_new'), ('unknown', 'plain', 'Checking…')),
        ]
        for v, expected in cases:
            with self.subTest(v=v):
                self.assertEqual(self.view(v), expected)
                self.assertIn(expected[0], mg.STATES)
                self.assertIn(expected[1], mg.ICONS)

    def test_the_problem_and_alert_marks_are_only_for_problems_and_long_quiet(self):
        """Only a problem draws the problem badge, only a long quiet spell the idle "!"."""
        for code in ('earning', 'paused', 'asleep'):
            self.assertNotIn(self.view(verdict(code))[1], ('alert', 'problem'))
        for reason in ('waiting', 'switching', 'autopilot_changing', 'darkbloom_updating'):
            self.assertEqual(self.view(verdict('unknown', reason))[1], 'plain')

    def test_stale_earnings_are_a_problem_only_when_the_collector_cannot_reach_darkbloom(self):
        stale = verdict('unknown', 'credits_stale')
        # The collector's own poll is current: the verdict is just a refresh behind.
        self.assertEqual(self.view(stale), ('unknown', 'plain', 'Checking…'))
        for status in ('stale', 'missing', 'connecting'):
            self.assertEqual(
                self.view(stale, snapshot(earnings=status)),
                ('problem', 'problem', 'Not earning · Darkbloom side'),
            )

    def test_no_verdict_yet_is_checking_and_the_public_build_reads_the_snapshot(self):
        self.assertEqual(self.view(None), ('unknown', 'plain', 'Checking…'))
        public = dict(guardian=False)
        self.assertEqual(self.view(None, **public), ('earning', 'plain', 'Serving'))
        self.assertEqual(
            self.view(None, snapshot(rate=0.0), **public), ('idle', 'plain', 'Waiting for paid jobs')
        )
        self.assertEqual(
            self.view(None, snapshot(status='stale'), **public),
            ('idle', 'plain', 'Waiting for paid jobs'),
        )
        self.assertEqual(
            self.view(None, snapshot(online=False, status='offline'), **public),
            ('problem', 'problem', 'Not earning · not running'),
        )
        old = snapshot(now=NOW - 60)
        self.assertEqual(self.view(None, old, **public), ('unknown', 'plain', 'Checking…'))
        self.assertEqual(self.view(None, {}, **public), ('unknown', 'plain', 'Checking…'))


class IdleThresholdTests(unittest.TestCase):
    @unittest.skipIf(gv is None, 'Guardian is private')
    def test_the_idle_threshold_is_guardians_base_only_minutes(self):
        """N is Guardian's own: 15 awake minutes (three settlement epochs), the quiet spell after
        which its verdict leaves 'earning'. No second constant."""
        self.assertIs(mg.IDLE_ALERT_MINUTES, gv.BASE_ONLY_MINUTES)
        self.assertEqual(mg.IDLE_ALERT_MINUTES, 15)

    def test_the_idle_mark_waits_for_n_quiet_minutes(self):
        def icon(minutes, n=15, code='base_only', reason='no_paid_jobs'):
            v = verdict(code, 'demand_held', reason, minutes=minutes)
            return mg.glance(v, {}, NOW, idle_minutes=n)

        self.assertEqual(icon(14)['icon'], 'plain')
        self.assertEqual(icon(14)['title'], 'Waiting for paid jobs')
        self.assertEqual(icon(15)['icon'], 'alert')
        self.assertEqual(icon(15)['title'], 'Waiting for paid jobs 15 min')
        self.assertEqual(icon(14, code='unknown', reason='no_base_reward')['icon'], 'plain')
        self.assertEqual(icon(30, n=45)['icon'], 'plain')  # the threshold is a parameter
        # Guardian says so, but without its minutes: the mark, in general words.
        self.assertEqual(icon(None)['icon'], 'alert')
        self.assertEqual(icon(None)['title'], 'Waiting for paid jobs')

    def test_the_idle_mark_needs_guardians_evidence_of_missed_work(self):
        """BK Main, Oct 2: the "!" only when Guardian says this Mac is missing work it should be
        getting: base_only with its high-confidence signal (the model's demand held, or Macs like
        this one busy). A quiet network keeps the plain flower and the same words."""

        def view(*reasons, code='base_only'):
            g = mg.glance(verdict(code, *reasons, minutes=23), snapshot(rate=0.0), NOW)
            return g['state'], g['icon'], g['title'], g['pace']

        quiet = ('idle', 'plain', 'Waiting for paid jobs 23 min', 'Now 0.00¢/h')
        missed = ('idle', 'alert', 'Waiting for paid jobs 23 min', 'Now 0.00¢/h')
        self.assertEqual(view('demand_held', 'no_paid_jobs'), missed)
        self.assertEqual(view('peers_busy', 'no_paid_jobs'), missed)
        self.assertEqual(view('demand_held', 'peers_busy', 'no_paid_jobs'), missed)
        self.assertEqual(view('model_not_loaded', 'peers_busy', 'no_paid_jobs'), missed)
        # Low demand on the model, peers idle too: no "!", the menu still says it.
        self.assertEqual(view('demand_fell', 'no_paid_jobs'), quiet)
        self.assertEqual(view('no_paid_jobs'), quiet)  # demand and peers not measured
        # Only a base-paid Mac can be passed by: other quiet verdicts never draw the mark.
        self.assertEqual(view('demand_held', 'no_base_reward', code='unknown'), quiet)
        self.assertEqual(view('account_shared', 'no_paid_jobs', code='unknown'), quiet)


class WordsTests(unittest.TestCase):
    def test_serving_turns_idle_after_ten_minutes_without_a_paid_job_like_everywhere_else(self):
        """The glossary's one test (machines.RECENT_JOBS_SECONDS): Guardian holds 'earning' for
        15 awake minutes, the flower used to say Serving until then while Home said Idle."""
        for age, state, title in (
            (5 * 60, 'earning', 'Serving'),
            (9 * 60 + 59, 'earning', 'Serving'),
            (10 * 60 + 1, 'idle', 'Waiting for paid jobs'),
            (14 * 60, 'idle', 'Waiting for paid jobs'),
        ):
            g = mg.glance(verdict('earning', lastJobAt=NOW - age), snapshot(), NOW)
            self.assertEqual((g['state'], g['title']), (state, title), age)
        # No paid-job time to judge by: Guardian's word stands.
        g = mg.glance(verdict('earning'), snapshot(), NOW)
        self.assertEqual(g['state'], 'earning')

    def test_the_pace_line(self):
        g = mg.glance(verdict('earning', lastJobAt=NOW - 130), snapshot(), NOW)
        self.assertEqual(g['pace'], 'Now 6.10¢/h · last job 2 min ago')
        g = mg.glance(verdict('earning', lastJobAt=NOW - 20), snapshot(status='stale'), NOW)
        self.assertEqual(g['pace'], 'last job just now')  # no live pace: the job alone
        g = mg.glance(verdict('unknown', 'waiting'), snapshot(rate=0.0), NOW)
        self.assertEqual(g['pace'], 'Now 0.00¢/h')
        g = mg.glance(verdict('paused', 'user_stopped'), snapshot(status='offline'), NOW)
        self.assertIsNone(g['pace'])
        g = mg.glance(verdict('earning', lastJobAt=NOW - 30), snapshot(now=NOW - 60), NOW)
        self.assertEqual(g['pace'], 'last job just now')  # an old snapshot's pace isn't shown
        for bad in (float('nan'), -1.0, None, '0.5', True):
            self.assertIsNone(mg.live_pace(snapshot(rate=bad), NOW), bad)
        self.assertIsNone(mg.pace_line(None, NOW + 600, NOW))  # a job from the future: no
        json.dumps(g, allow_nan=False)

    def test_the_pace_line_is_the_steady_half_hour_not_a_five_minute_burst(self):
        # JMe, Oct 3: three long requests finishing together read $1.08/hr on five minutes
        # while the hour came in near $0.30. The menu shows the same steady pace as the meter.
        busy = snapshot(rate=0.34, quick=1.08)
        g = mg.glance(verdict('earning', lastJobAt=NOW - 130), busy, NOW)
        self.assertEqual(g['pace'], 'Now 34.00¢/h · last job 2 min ago')
        self.assertEqual(mg.live_pace(busy, NOW, '300'), 1.08)
        # Without Guardian, "Earning" still means paid in the last five minutes.
        public = dict(guardian=False)
        quiet = mg.glance(None, snapshot(rate=0.34, quick=0.0), NOW, **public)
        self.assertEqual((quiet['state'], quiet['pace']), ('idle', 'Now 34.00¢/h'))
        paid = mg.glance(None, snapshot(rate=0.34, quick=1.08), NOW, **public)
        self.assertEqual(paid['state'], 'earning')

    def test_money_matches_the_dashboard(self):
        for value, text in (
            (0, '$0.00'),
            (0.0, '$0.00'),
            (0.1, '$0.10'),
            (0.25, '$0.25'),
            (1.5, '$1.50'),
            (1234.5, '$1,234.50'),
            (0.061, '$0.061'),
            (0.06, '$0.060'),
            (0.0034, '$0.0034'),
            (0.0999, '$0.10'),
            (0.00001, '$0.000010'),
        ):
            self.assertEqual(mg.money(value), text, value)

    def test_money_is_the_dashboards_on_every_shared_case(self):
        """lib/money-text.test.mjs holds the same cases against the dashboard's Intl formats: half
        cents round up ($6.385 is $6.39) and a minus sign leads (-$0.034)."""
        path = pathlib.Path(__file__).with_name('money_text_cases.json')
        for value, text in json.loads(path.read_text())['cases']:
            self.assertEqual(mg.money(value), text, value)

    def test_durations_and_ages_match_the_why_screen(self):
        for minutes, text in (
            (0.4, 'under 1 min'),
            (1, '1 min'),
            (59, '59 min'),
            (60, '1 h'),
            (125, '2 h 5 min'),
            (48 * 60, '2 d'),
            (50 * 60, '2 d 2 h'),
        ):
            self.assertEqual(mg.duration_text(minutes), text)
        for seconds, text in (
            (0, 'just now'),
            (89, 'just now'),
            (90, '2 min ago'),
            (3599, '60 min ago'),
            (3600, '1 h ago'),
            (47 * 3600, '47 h ago'),
            (3 * 86400, '3 days ago'),
            (-30, 'just now'),
        ):
            self.assertEqual(mg.ago_text(NOW - seconds, NOW), text)

    def test_lines_fit_the_menu(self):
        long = verdict('base_only', 'no_paid_jobs', minutes=10 ** 9, lastJobAt=NOW - 10 ** 9)
        g = mg.glance(long, snapshot(rate=10 ** 12), NOW)
        self.assertLessEqual(len(g['title']), mg.TEXT_LIMIT)
        self.assertLessEqual(len(g['pace']), mg.TEXT_LIMIT)
        self.assertEqual(set(g), {'state', 'icon', 'title', 'pace', 'today', 'at'})


class CollectorTests(unittest.TestCase):
    def collector(self, latest=None, snap=None, guardian=True):
        verdicts = types.SimpleNamespace(latest=lambda now: latest) if guardian else None
        return types.SimpleNamespace(guardian_verdict=verdicts, snapshot=snap)

    def test_it_reads_the_latest_verdict_and_never_raises(self):
        c = self.collector({'verdict': verdict('earning', lastJobAt=NOW - 200)}, snapshot())
        g = mg.for_collector(c, NOW)
        self.assertEqual((g['state'], g['pace']), ('earning', 'Now 6.10¢/h · last job 3 min ago'))
        checking = mg.for_collector(self.collector(None, snapshot()), NOW)
        self.assertEqual(checking['title'], 'Checking…')
        self.assertEqual(
            mg.for_collector(self.collector(snap=snapshot(), guardian=False), NOW)['state'],
            'earning',
        )

        def broken(now):
            raise RuntimeError('broken on purpose')

        c = types.SimpleNamespace(guardian_verdict=types.SimpleNamespace(latest=broken))
        with self.assertLogs('bloom.menubar_glance', 'ERROR'):
            self.assertIsNone(mg.for_collector(c, NOW))
        self.assertIsNone(mg.for_collector(c, NOW))  # logged once, quiet after

    @unittest.skipIf(gv is None, 'Guardian is private')
    def test_it_never_computes_a_verdict(self):
        """GuardianVerdict.latest(): an analysis more than 150 s old is no verdict, and none is
        computed for the glance (the guardian's own loop refreshes it every minute)."""
        guardian = gv.GuardianVerdict(None, clock=lambda: NOW)
        guardian.analyze = lambda now, ctx: self.fail('the glance computed a verdict')
        c = types.SimpleNamespace(guardian_verdict=guardian, snapshot=snapshot())
        self.assertEqual(mg.for_collector(c, NOW)['title'], 'Checking…')
        guardian.result = {'at': NOW - 100, 'verdict': verdict('offline', 'provider_offline')}
        self.assertEqual(mg.for_collector(c, NOW)['icon'], 'problem')
        self.assertEqual(mg.for_collector(c, NOW + 51)['title'], 'Checking…')


@unittest.skipIf(tgv is None, 'Guardian is private')
class RealVerdictTests(unittest.TestCase):
    """The mapping on verdicts GuardianVerdict computes from synthetic histories."""

    def setUp(self):
        self.fixture = tgv.VerdictTests('test_earning_while_jobs_flow')
        self.addCleanup(self.fixture.doCleanups)

    def glance(self, guardian, at, snap=None):
        snap = snap or {**snapshot(now=at), 'earnings': {'status': 'ok'}}
        return mg.glance(guardian.current(), snap, at)

    def test_jobs_flowing_is_earning(self):
        now = tgv.T0 + 2 * tgv.H
        mac = tgv.Mac(self.fixture)
        mac.covered(now - 86400, now - 20)
        mac.awake(now - 3 * tgv.H, now)
        mac.jobs(now - 3 * tgv.H, now - 25)
        mac.base(now - 3 * tgv.H, now)
        g = self.glance(mac.verdict(now, raw=tgv.daemon(now, now - 5 * tgv.H)), now)
        self.assertEqual((g['state'], g['icon'], g['title']), ('earning', 'plain', 'Serving'))
        self.assertEqual(g['pace'], 'Now 6.10¢/h · last job just now')

    def test_the_sep29_lockout_shows_the_idle_mark(self):
        """Base paid, no paid job for 3 h while the model's network demand held."""
        mac, now, restart = self.fixture.lockout()
        guardian = mac.verdict(now, raw=tgv.daemon(now, restart))
        v = guardian.current()
        self.assertGreaterEqual(v['minutes'], 175)
        self.assertEqual((v['code'], v['confidence']), ('base_only', 'high'))
        self.assertIn('demand_held', v['reasons'])
        g = self.glance(guardian, now)
        self.assertEqual((g['state'], g['icon']), ('idle', 'alert'))
        self.assertEqual(g['title'], 'Waiting for paid jobs 3 h')
        self.assertEqual(g['pace'], 'Now 6.10¢/h · last job 3 h ago')

    def test_the_same_quiet_on_a_quiet_network_has_no_mark(self):
        """The lockout, but the model's demand fell (test_guardian_verdict's own scenario):
        base_only at medium confidence. The menu says so; the icon stays the plain flower."""
        mac, now, restart = self.fixture.lockout()
        mac.sql('DELETE FROM opt_network WHERE at>=?', (now - 20 * tgv.M,))
        mac.network(now - 20 * tgv.M, now, active=2.0)
        guardian = mac.verdict(now, raw=tgv.daemon(now, restart))
        v = guardian.current()
        self.assertEqual((v['code'], v['confidence']), ('base_only', 'medium'))
        self.assertIn('demand_fell', v['reasons'])
        g = self.glance(guardian, now)
        self.assertEqual(
            (g['state'], g['icon'], g['title']), ('idle', 'plain', 'Waiting for paid jobs 3 h')
        )

    def test_a_new_session_waits_without_the_mark(self):
        mac, now, restart = self.fixture.lockout()
        now = restart + 5 * tgv.M
        g = self.glance(mac.verdict(now, raw=tgv.daemon(now, restart)), now)
        self.assertEqual(
            (g['state'], g['icon'], g['title']), ('idle', 'plain', 'Waiting for paid jobs')
        )

    def test_the_drained_night_and_a_stopped_darkbloom_are_problems(self):
        mac, now, raw, _ = self.fixture.drained()
        g = self.glance(mac.verdict(now, raw=raw), now)
        self.assertEqual(
            (g['state'], g['icon'], g['title']),
            ('problem', 'problem', 'Not earning · Darkbloom paused'),
        )
        mac, now, restart = self.fixture.lockout()
        g = self.glance(mac.verdict(now, raw={'written_at': now - 600}), now)
        self.assertEqual(
            (g['state'], g['icon'], g['title']),
            ('problem', 'problem', 'Not earning · not running'),
        )
        g = self.glance(mac.verdict(now, raw={'written_at': now - 600}, busy=True), now)
        self.assertEqual(
            (g['state'], g['icon'], g['title']), ('unknown', 'plain', 'Switching')
        )

    def test_a_stop_is_paused(self):
        now = tgv.T0 + 5 * tgv.H
        stop = now - 3 * tgv.H
        mac = tgv.Mac(self.fixture)
        mac.covered(now - 6 * tgv.H, now - 20)
        mac.awake(now - 6 * tgv.H, now)
        mac.jobs(now - 6 * tgv.H, stop)
        mac.base(now - 6 * tgv.H, stop)
        mac.event(stop + 20, 'user-stop', 'You paused Darkbloom.')
        g = self.glance(mac.verdict(now, raw={'written_at': stop}), now)
        self.assertEqual(
            (g['state'], g['icon'], g['title']),
            ('paused', 'paused', 'Stopped · by you'),
        )

    def test_stale_earnings(self):
        mac, now, restart = self.fixture.lockout()
        mac.awake(now, now + 5 * tgv.M)
        later = now + 5 * tgv.M
        guardian = mac.verdict(later, raw=tgv.daemon(later, restart))
        g = self.glance(guardian, later, {**snapshot(now=later), 'earnings': {'status': 'stale'}})
        self.assertEqual((g['state'], g['icon']), ('problem', 'problem'))


NATIVE = pathlib.Path(__file__).resolve().parent


class CollectorWiringTests(unittest.TestCase):
    def test_the_glance_rides_on_the_notification_poll(self):
        native = NATIVE
        source = (native / 'collector.py').read_text()
        route = source.split("if urlsplit(self.path).path == '/api/notifications/native':")[1]
        route = route.split('\n            return\n')[0]
        self.assertIn(
            "result['glance'] = menubar_glance.for_collector(self.collector, time.time())", route
        )
        self.assertIn('menubar_glance.py', (native / 'bundle-resources.txt').read_text().split())



@unittest.skipUnless(shutil.which('swiftc'), 'Swift compiler required')
class SwiftPolicyTests(unittest.TestCase):
    """App.swift's side of the contract: it reads exactly what menubar_glance.py sends."""

    def test_the_app_reads_every_glance_the_collector_sends(self):
        source = (NATIVE / 'App.swift').read_text()
        policy = source.split('// BEGIN menu bar glance policy')[1].split(
            '// END menu bar glance policy.'
        )[0]
        policy = policy[policy.index('\n') :]
        replies = [
            mg.glance(verdict('earning', lastJobAt=NOW - 130), snapshot(), NOW),
            mg.glance(
                verdict('base_only', 'demand_held', 'no_paid_jobs', minutes=23), snapshot(), NOW
            ),
            mg.glance(verdict('offline', 'provider_offline'), snapshot(status='stale'), NOW),
            mg.glance(verdict('paused', 'user_stopped'), snapshot(status='offline'), NOW),
        ]
        expected = [(r['icon'], r['title'], r['pace']) for r in replies]
        self.assertEqual(
            expected,
            [
                ('plain', 'Serving', 'Now 6.10¢/h · last job 2 min ago'),
                ('alert', 'Waiting for paid jobs 23 min', 'Now 6.10¢/h'),
                ('problem', 'Not earning · not running', None),
                ('paused', 'Stopped · by you', None),
            ],
        )
        harness = """
func parse(_ text: String) -> Any? { try? JSONSerialization.jsonObject(with: Data(text.utf8)) }
let replies = %s
let expected: [(String, String, String?)] = %s
precondition(BloomGlance.icons == %s)
for (reply, want) in zip(replies, expected) {
    let glance = BloomGlance(parse(reply))!
    precondition(glance.icon == want.0 && glance.title == want.1 && glance.pace == want.2, reply)
}
// Anything unexpected is no glance.
for bad in ["null", "[]", "{}", "{\\"icon\\":\\"red\\",\\"title\\":\\"x\\"}",
            "{\\"icon\\":\\"plain\\",\\"title\\":\\"  \\"}", "{\\"icon\\":\\"plain\\",\\"title\\":5}"] {
    precondition(BloomGlance(parse(bad)) == nil, bad)
}
precondition(BloomGlance(nil) == nil)
let long = BloomGlance(["icon": "alert", "title": " " + String(repeating: "x", count: 200) + " ",
                        "pace": "   ", "state": "idle", "extra": 1])!
precondition(long.title.count == 80 && long.pace == nil)
// A missed poll keeps the last glance for two more; the third drops it. A glance resets the count.
let earning = BloomGlance(parse(replies[0]))!
var state = bloomNextGlance(nil, misses: 0, reply: parse(replies[0]))
precondition(state.glance == earning && state.misses == 0)
state = bloomNextGlance(state.glance, misses: state.misses, reply: nil)
precondition(state.glance == earning && state.misses == 1)
state = bloomNextGlance(state.glance, misses: state.misses, reply: parse("{}"))
precondition(state.glance == earning && state.misses == 2)
state = bloomNextGlance(state.glance, misses: state.misses, reply: nil)
precondition(state.glance == nil && state.misses == 3 && bloomGlanceMissLimit == 3)
state = bloomNextGlance(state.glance, misses: state.misses, reply: parse(replies[1]))
precondition(state.glance?.icon == "alert" && state.misses == 0)
// Show Status on Icon off: the plain flower, whatever the state. The words stay.
let alert = BloomGlance(parse(replies[1]))!
precondition(bloomGlanceIcon(alert, enabled: true) == "alert" && bloomGlanceIcon(alert, enabled: false) == "plain")
precondition(bloomGlanceIcon(nil, enabled: true) == "plain")
precondition(bloomGlanceLabel(alert) == "BloomGauge: Waiting for paid jobs 23 min" && bloomGlanceLabel(nil) == "BloomGauge")
precondition(bloomGlanceToolTip(earning) == "BloomGauge: Serving · Now 6.10¢/h · last job 2 min ago")
precondition(bloomGlanceToolTip(BloomGlance(parse(replies[2]))) == "BloomGauge: Not earning · not running")
precondition(bloomGlanceToolTip(nil) == "BloomGauge")
precondition(menuBarGlanceDefaultsKey == "BloomMenuBarGlance")
print("Menu bar glance policy passed")
""" % (
            json.dumps([json.dumps(r, ensure_ascii=False) for r in replies], ensure_ascii=False),
            '[' + ', '.join(
                '(%s, %s, %s)' % (
                    json.dumps(i, ensure_ascii=False),
                    json.dumps(t, ensure_ascii=False),
                    'nil' if p is None else json.dumps(p, ensure_ascii=False),
                )
                for i, t, p in expected
            ) + ']',
            json.dumps(list(mg.ICONS)),
        )
        exe = compile_swift('import Foundation\n' + policy + harness)
        result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Menu bar glance policy passed', result.stdout)

    def test_the_app_wires_the_glance_to_the_relay_the_icon_and_the_menu(self):
        app = (NATIVE / 'App.swift').read_text()
        relay = (NATIVE / 'NotificationRelay.swift').read_text()
        mark = (NATIVE / 'BloomMark.swift').read_text()
        # No timer or request of its own: the relay's poll hands over its reply's glance.
        self.assertIn('self.glance?(code==200 ? result?["glance"] : nil)', relay)
        self.assertEqual(relay.count('Timer.scheduledTimer'), 1)
        self.assertIn(
            'notificationRelay?.glance={[weak self] reply in self?.receiveGlance(reply)}', app
        )
        self.assertIn('glance=nil;glanceMisses=0;showGlance()', app)  # the collector stopped
        show = app.split('func showGlance(){')[1].split('\n    }\n')[0]
        for check in (
            'UserDefaults.standard.bool(forKey:menuBarGlanceDefaultsKey)',
            'button.toolTip=bloomGlanceToolTip(glance)',
            'bloomMenuBarImage(badge:BloomMenuBarBadge(rawValue:icon) ?? .plain,description:label)',
        ):
            self.assertIn(check, show)
        # No tint (BK Main, Oct 2): the flower stays the native template image; shapes only.
        self.assertNotIn('contentTintColor', app)
        self.assertIn(
            'UserDefaults.standard.register(defaults:[menuBarGlanceDefaultsKey:true])', app
        )
        self.assertIn('"Show Status on Icon",action:#selector(toggleGlanceIcon)', app)
        # The icon's badges are the Python module's icons, one for one.
        self.assertIn(
            'enum BloomMenuBarBadge: String { case %s }' % ', '.join(mg.ICONS), mark
        )


if __name__ == '__main__':
    unittest.main()
