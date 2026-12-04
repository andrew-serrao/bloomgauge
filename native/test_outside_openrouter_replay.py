"""Beta 57: verdict.outside 'openrouter' and the stall ladder's OpenRouter wait, replayed on a real
episode (serving_health_or_20261006_fixture.json: Darkbloom's rows of BK Strategy Lab's OpenRouter
poll, Tue Oct 6 22:22-23:22 CDT).

What happened: OpenRouter marked Darkbloom's endpoints degraded 22:32-23:02 (6 of 9 models at
22:32, 8 of 9 at 22:42-22:52, up5m ~50% at 22:32) and cleared them by 23:12. Darkbloom itself kept
serving (~1,160 Macs, 300-650 active requests): the dip was OpenRouter's routing, not the Macs.
Gemma (gemma-4-26b-qat-4bit) was degraded 22:32-22:52, healthy at 23:02 and 23:12, so the app's
hysteresis (two healthy readings) clears it at 23:12. Bonsai (ternary-bonsai-2-27b) was never
degraded (status 0 throughout, up30m null: OpenRouter gives no uptime for it).

The feed is rebuilt at each 10-minute poll the way the site builds it (bloom-storefront
lib/serving-health.ts nextFile, ported in site_file below: read_at = the poll, ok = status 0 and
up30m null or >= 95, degraded_since kept from the first unhealthy poll of a run), and the app reads
it every minute. Nothing reaches the network.

  a. A Mac on gemma with no paid jobs since 22:00: verdict.outside reads 'openrouter' from the
     first degraded reading to the all clear, since 22:32 with gemma's display name; the stall
     ladder's restart and escape wait (serving_health.stall_wait, StallControl.tick) and never
     fire; G11's plan holds them (gate.serving, serving.unhealthy).
     23:02-23:12 (held only by the two-healthy-readings rule) the words say the mark ended and
     BloomGauge waits a few minutes, never 'answering only 99%'.
  b. The same window with paid jobs arriving (paid in the last 10 minutes = earning, BK Main
     43ace25): no outside line at all (PaidRuleTests: each of the five lines, 9:59 vs none).
  c. After the all clear (23:12): ok again, the ended episode is remembered, the restart waits
     AFTER_SECONDS plus jitter and then goes under the ladder's normal rules; G11 the same.
  d. Bonsai, never degraded: never 'openrouter', never held.

Helpers come from test_serving_health (reader, result, TickTests' StallControl stand-in) and
test_guardian_verdict (the synthetic Mac and Darkbloom's daemon-state)."""

import json
import pathlib
import unittest
from datetime import datetime, timezone

import guardian_shadow_plan as gsp
import guardian_verdict as gv
import serving_health as sh
import test_guardian_verdict as tgv
import test_serving_health as tsh

FIXTURE = json.loads(
    (pathlib.Path(__file__).resolve().parent / 'serving_health_or_20261006_fixture.json').read_text()
)
GEMMA = 'gemma-4-26b-qat-4bit'
BONSAI = 'ternary-bonsai-2-27b'
QWEN35 = 'qwen3.5-35b-a3b'
M = 60
POLLS = [row[0] for row in FIXTURE['rows'][GEMMA]]
START, END = POLLS[0], POLLS[-1]  # 22:22 and 23:22 CDT
MARK = 1791343920  # 22:32: OpenRouter's first -2
FIRST_OK = 1791345720  # 23:02: gemma's first healthy poll
CLEAR = 1791346320  # 23:12: the second, so the app's latch lifts
QUIET = 1791342000  # 22:00: the quiet Mac's last paid job
JITTER = 90.0  # this install's after-episode jitter (0-AFTER_JITTER_SECONDS)
DUE = CLEAR + sh.AFTER_SECONDS + JITTER  # 23:23:30: a restart for the quiet spell may go
CATALOG = [{'id': GEMMA, 'display_name': 'Gemma 4 26B'}]
SETTLING = (  # % the step BloomGauge holds
    'OpenRouter marked Darkbloom’s Gemma 4 26B as degraded from %s until %s; BloomGauge is '
    'waiting a few minutes to be sure it’s back before %%s.'
    % (sh.clock_time(MARK), sh.clock_time(FIRST_OK))
)
LIVE = {'account': 'acct', 'device': 'mac'}
NAME = 'Gemma 4 26B'


def iso(t):
    """The site's times (lib/serving-health.ts iso)."""
    return datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def ok_of(status, up30m):
    """lib/serving-health.ts okOf."""
    if status is None:
        return None
    return status == 0 and (up30m is None or up30m >= sh.UP30M_MIN)


def site_file(prev, poll):
    """lib/serving-health.ts nextFile for one poll of every model (none failed)."""
    models = {}
    for model, slug in FIXTURE['orSlug'].items():
        row = next(r for r in FIXTURE['rows'][model] if r[0] == poll)
        _, status, up5m, up30m, up1d = row
        old = ((prev or {}).get('models') or {}).get(model)
        ok = ok_of(status, up30m)
        since = None
        if ok is False:
            kept = old and old.get('ok') is False and old.get('degraded_since')
            since = old['degraded_since'] if kept else iso(poll)
        models[model] = {
            'or_slug': slug,
            'status': status,
            'up5m': up5m,
            'up30m': up30m,
            'up1d': up1d,
            'read_at': iso(poll),
            'degraded_since': since,
            'ok': ok,
        }
    return {'schema': 1, 'read_at': iso(poll), 'source': 'openrouter', 'models': models}


def build_files():
    files, prev = [], None
    for poll in POLLS:
        prev = site_file(prev, poll)
        files.append((poll, prev))
    return files


FILES = build_files()


def file_at(t):
    """The file the site serves at t: the newest poll at or before it."""
    served = [f for poll, f in FILES if poll <= t]
    return served[-1] if served else None


def minutes(start=START + M, end=END + 14 * M, step=M):
    return range(int(start), int(end) + 1, step)


def replay(step=M, start=START + M, end=END + 14 * M):
    """(t, reader) after the app's read at t, in time order (one reader for the whole night)."""
    r = tsh.reader()
    r.jitter = JITTER
    for t in minutes(start, end, step):
        r.ingest(file_at(t), t)
        yield t, r


def in_episode(t):
    return MARK <= t < CLEAR


class FeedTests(unittest.TestCase):
    """The fixture, rebuilt into the site's file, reads as the night did."""

    def test_the_site_file_parses_and_keeps_degraded_since(self):
        r = tsh.reader()
        for poll, f in FILES:
            self.assertTrue(r.ingest(f, poll), sh.clock_time(poll))
        g = [f['models'][GEMMA] for _, f in FILES]
        self.assertEqual([e['status'] for e in g], [0, -2, -2, -2, 0, 0, 0])
        self.assertEqual([e['degraded_since'] for e in g],
                         [None, iso(MARK), iso(MARK), iso(MARK), None, None, None])  # fmt: skip
        # Qwen 3.5 35B: -2, -2, -5 (up5m null), -2: one run, one degraded_since.
        q = [f['models'][QWEN35]['degraded_since'] for _, f in FILES]
        self.assertEqual(q, [None] + [iso(MARK)] * 4 + [None, None])

    def test_how_many_models_the_app_holds_at_each_poll(self):
        counts = {}
        for t, r in replay():
            if t in POLLS:
                counts[t] = sum(r.state(m, t) == 'unhealthy' for m in FIXTURE['orSlug'])
        # 6 of 9 at 22:32, 8 of 9 at 22:42-22:52, still latched at 23:02 (one healthy poll),
        # Qwen 3.5 35B alone at 23:12 (it was -2 at 23:02), none at 23:22.
        self.assertEqual([counts[t] for t in POLLS[1:]], [6, 8, 8, 8, 1, 0])


class QuietGemmaTests(unittest.TestCase):
    """a. A gemma Mac with base rewards but no paid job since 22:00."""

    def mac(self, t, jobs_until):
        mac = tgv.Mac(self)
        mac.covered(t - 3 * 3600, t - 20)
        mac.awake(t - 3 * 3600, t)
        mac.power(t - 3 * 3600, t, 'AC Power')
        mac.base(t - 3 * 3600, t)
        mac.ready(t - 3 * 3600, t)
        mac.network(t - 3 * 3600, t)  # Darkbloom kept serving: demand held
        mac.jobs(t - 3 * 3600, min(jobs_until, t - 25))
        return mac

    def verdicts(self, jobs_until):
        out = []
        for t, r in replay(step=5 * M):
            mac = self.mac(t, jobs_until)
            raw = tgv.daemon(t, t - 5 * 3600)
            v = mac.verdict(t, raw=raw, servingHealth=r, catalog=CATALOG).health()['verdict']
            out.append((t, v))
        return out

    def test_outside_reads_openrouter_since_2232_until_the_all_clear(self):
        seen = self.verdicts(QUIET)
        self.assertTrue(any(in_episode(t) for t, _ in seen))
        words = 'OpenRouter is sending fewer requests for %s since %s. Not your Mac.' % (
            NAME, gv.outside_clock(MARK))
        for t, v in seen:
            with self.subTest(at=sh.clock_time(t)):
                self.assertNotEqual(v['code'], 'earning')
                outside = v['outside']
                if in_episode(t):
                    self.assertEqual(
                        outside,
                        {'reason': 'openrouter', 'since': MARK, 'model': GEMMA, 'words': words},
                    )
                else:
                    self.assertIsNone(outside)  # nothing else outside this Mac that night

    def test_the_display_name_without_a_catalog(self):
        r = tsh.reader()
        r.ingest(file_at(MARK + 10 * M), MARK + 10 * M)
        found = gv.Outside(lambda sql, args=(): [])(MARK + 11 * M, GEMMA, {'servingHealth': r},
                                                    {'code': 'base_only'})  # fmt: skip
        self.assertEqual(found['reason'], 'openrouter')
        self.assertIn('fewer requests for Gemma 4 26B since ', found['words'])  # id_label
        self.assertNotIn(GEMMA, found['words'])

    def test_this_macs_own_state_wins_over_openrouter(self):
        """Fable review (Oct 7): an asleep, offline, paused or ineligible Mac never reads
        'OpenRouter ... Not your Mac.'; a Darkbloom outage still shows (it can be the cause)."""
        r = tsh.reader()
        r.ingest(file_at(MARK + 10 * M), MARK + 10 * M)
        out = gv.Outside(lambda sql, args=(): [])
        for code in gv.LOCAL_CODES:
            self.assertIsNone(out(MARK + 11 * M, GEMMA, {'servingHealth': r}, {'code': code}), code)
            found = out(MARK + 11 * M, GEMMA, {'servingHealth': r, 'outage': {'since': MARK}},
                        {'code': code})  # fmt: skip
            self.assertNotEqual((found or {}).get('reason'), 'openrouter', code)

    def test_since_stays_2232_across_the_episode_and_a_relaunch(self):
        for t, r in replay():
            if in_episode(t):
                self.assertEqual(r.view(GEMMA, t)['degradedSince'], MARK, sh.clock_time(t))
        # BloomGauge relaunched at 22:47: a new reader, its first reading mid-episode. The site's
        # degraded_since dates it from 22:32, not from the relaunch.
        late = tsh.reader()
        late.ingest(file_at(MARK + 15 * M), MARK + 15 * M)
        self.assertEqual(late.view(GEMMA, MARK + 15 * M)['degradedSince'], MARK)
        self.assertEqual(
            sh.describe(late.view(GEMMA, MARK + 15 * M), CATALOG),
            'OpenRouter has marked Darkbloom’s %s as degraded since %s, so it is sending fewer '
            'requests.' % (NAME, sh.clock_time(MARK)),
        )

    def test_the_ladder_waits_and_never_restarts_or_escapes_in_the_episode(self):
        held = []
        for t, r in replay():
            restart = sh.stall_wait(tsh.result('restart', model=GEMMA, start=QUIET), r, t,
                                    holds_escape=True, catalog=CATALOG)  # fmt: skip
            escape = sh.stall_wait(tsh.result('escape', model=GEMMA, start=QUIET), r, t,
                                   holds_escape=True, catalog=CATALOG)  # fmt: skip
            probe = tsh.result('probe', model=GEMMA, start=QUIET)
            self.assertEqual(sh.stall_wait(probe, r, t, holds_escape=True), probe)  # it still goes
            if in_episode(t):
                for step, out in (('restart', restart), ('escape', escape)):
                    self.assertIsNone(out['step'], (step, sh.clock_time(t)))
                    self.assertEqual(out['servingHealth']['degradedSince'], MARK)
                    if t < FIRST_OK:
                        self.assertTrue(out['reason'].startswith(
                            'OpenRouter has marked Darkbloom’s %s as degraded since %s'
                            % (NAME, sh.clock_time(MARK))), out['reason'])  # fmt: skip
                    else:  # 23:02-23:12: OpenRouter's reading is healthy, the app settles
                        self.assertEqual(out['servingHealth']['clearedAt'], FIRST_OK)
                        self.assertEqual(out['reason'], SETTLING % (
                            'restarting anything' if step == 'restart' else 'switching models'))
                if t < FIRST_OK:
                    self.assertIn('Not restarting: nothing to fix on this Mac.', restart['reason'])
                    self.assertIn('Not switching models', escape['reason'])
                held.append(t)
        self.assertEqual(held, [t for t in minutes() if in_episode(t)])
        self.assertEqual(held[0], MARK)

    def test_the_words_while_latched_on_a_healthy_reading(self):
        """23:02-23:12 gemma is held by the hysteresis on a healthy reading (status 0, up30m
        99.99): the settling sentence, never 'answering only 99%' (beta 57 fix)."""
        for t, r in replay(end=FIRST_OK + M):
            pass
        self.assertEqual(r.state(GEMMA, t), 'unhealthy')
        view = r.view(GEMMA, t)
        self.assertEqual((view['status'], view['clearedAt']), (0, FIRST_OK))
        text = sh.describe(view, CATALOG)
        self.assertEqual(text, SETTLING % 'restarting anything')
        self.assertNotIn('answering only', text)
        self.assertNotIn('alarm', text.lower())
        self.assertEqual(sh.notice_text(view, CATALOG), text + ' Nothing on this Mac needs fixing.')
        # Before the first healthy reading there is no settle.
        for t, r in replay(end=FIRST_OK - M):
            pass
        self.assertIsNone(r.view(GEMMA, t)['clearedAt'])

    def test_stall_control_never_dispatches_a_restart_until_after_the_window(self):
        case = tsh.TickTests('test_without_a_reader_nothing_changes')
        case.setUp()
        self.addCleanup(case.tearDown)
        case.next = tsh.result('restart', model=GEMMA, start=QUIET)
        raw = {'advertised_models': [GEMMA], 'started_at': QUIET - 3600}
        dispatched = None
        for t, r in replay():
            if t < MARK:
                continue  # before OpenRouter's mark the ladder's restart is its own business
            case.o.serving_health = r
            if case.control.tick(t, {'mode': 'demand'}, LIVE, raw, GEMMA, [], {}):
                dispatched = t
                break
            case.o.dispatch_stall_restart.assert_not_called()
        # The first restart goes at the first tick past the window after the all clear.
        self.assertEqual(dispatched, min(t for t in minutes() if t >= DUE))
        case.o.dispatch_stall_restart.assert_called_once()
        # One calm notice for the episode, no hold.
        kinds = [e[0] for e in case.store.events]
        self.assertEqual(kinds.count(sh.EVENT_KIND), 1)
        self.assertNotIn('stall-hold', kinds)

    def test_g11_holds_the_restart_under_gate_serving(self):
        for t, r in replay():
            obs = {'network': {'servingHealth': sh.shadow_input(r, GEMMA, t)}}
            ep = {'since': QUIET}
            gate = gsp.serving_gate('restart', 'stall', obs, ep, t)
            with self.subTest(at=sh.clock_time(t)):
                if in_episode(t):
                    self.assertEqual(gate, ('serving.unhealthy', None))
                    self.assertEqual(obs['network']['servingHealth']['since'], MARK)
                    self.assertEqual(gsp.serving_gate('notify', 'stall', obs, ep, t)[0],
                                     'serving.unhealthy')  # fmt: skip
                elif CLEAR <= t < DUE:
                    self.assertEqual(gate, ('serving.ended', DUE))
                else:
                    self.assertEqual(gate, (None, None))
                self.assertEqual(gsp.serving_gate('probe', 'stall', obs, ep, t), (None, None))


class EarningGemmaTests(unittest.TestCase):
    """b. The same window on a gemma Mac that keeps getting paid jobs: the dip is OpenRouter's,
    but this Mac is earning, so there is no 'openrouter' line (BK Guardian handoff, Tue 23:20:
    "expect 'openrouter' IF his Mac had no paid jobs; if jobs kept flowing, 'outside' should NOT
    fire")."""

    def test_no_openrouter_line_while_paid_jobs_arrive(self):
        """A Mac paid in the last 10 minutes (verdict.lastJobAt) is earning: no 'openrouter'
        (beta 57; BK Main 43ace25)."""
        quiet = QuietGemmaTests('test_outside_reads_openrouter_since_2232_until_the_all_clear')
        quiet.addCleanup = self.addCleanup
        seen = quiet.verdicts(END + 3600)  # jobs every 20 s through the night
        self.assertTrue(any(in_episode(t) for t, _ in seen))
        for t, v in seen:
            with self.subTest(at=sh.clock_time(t)):
                self.assertEqual(v['code'], 'earning')
                self.assertLess(t - v['lastJobAt'], gv.OUTSIDE_PAID_SECONDS)
                self.assertNotEqual((v['outside'] or {}).get('reason'), 'openrouter')

    def test_the_ten_minute_edge_and_the_outage_line(self):
        r = tsh.reader()
        t = MARK + 10 * M
        r.ingest(file_at(t), t)
        outside = gv.Outside(lambda sql, args=(): [])
        ctx = {'servingHealth': r, 'catalog': CATALOG}
        for ago, want in ((60, None), (gv.OUTSIDE_PAID_SECONDS - 1, None),
                          (gv.OUTSIDE_PAID_SECONDS, 'openrouter'), (3600, 'openrouter')):  # fmt: skip
            found = outside(t, GEMMA, ctx, {'code': 'base_only', 'lastJobAt': t - ago})
            self.assertEqual((found or {}).get('reason'), want, ago)
        self.assertEqual(outside(t, GEMMA, ctx, {'lastJobAt': None})['reason'], 'openrouter')
        # A Darkbloom outage is the same soft verdict (machines.UNBACKED 'darkbloom-side'):
        # left out for a Mac paid in the last 10 minutes, shown otherwise.
        down = dict(ctx, outage={'since': t - 600, 'scope': 'network'})
        self.assertIsNone(outside(t, GEMMA, down, {'lastJobAt': t - 60}))
        self.assertEqual(outside(t, GEMMA, down, {'lastJobAt': t - 3600})['reason'],
                         'network-outage')  # fmt: skip

    def test_the_rule_matches_bk_mains(self):
        import machines

        self.assertEqual(gv.OUTSIDE_PAID_SECONDS, machines.RECENT_JOBS_SECONDS)


class PaidRuleTests(unittest.TestCase):
    """Every outside line is a soft verdict: a Mac paid in the last OUTSIDE_PAID_SECONDS shows
    none (hard state > paid jobs in the last 10 min > soft verdict > pace; BK Main, Oct 7)."""

    EDGE = gv.OUTSIDE_PAID_SECONDS - 1  # 9:59 ago

    def check(self, make, t, model, ctx, verdict, reason):
        """make() -> a fresh Outside. Paid 9:59 ago: None; no paid job, or 10 min ago: shown."""
        self.assertIsNone(make()(t, model, ctx, dict(verdict, lastJobAt=t - self.EDGE)), reason)
        for last in (None, t - gv.OUTSIDE_PAID_SECONDS):
            found = make()(t, model, ctx, dict(verdict, lastJobAt=last))
            self.assertEqual((found or {}).get('reason'), reason, last)

    def test_openrouter_and_network_outage(self):
        r = tsh.reader()
        t = MARK + 10 * M
        r.ingest(file_at(t), t)
        make = lambda: gv.Outside(lambda sql, args=(): [])  # noqa: E731
        self.check(make, t, GEMMA, {'servingHealth': r}, {'code': 'base_only'}, 'openrouter')
        down = {'servingHealth': r, 'outage': {'since': t - 600, 'scope': 'network'}}
        self.check(make, t, GEMMA, down, {'code': 'base_only'}, 'network-outage')

    def test_demand_low(self):
        import sqlite3

        t0 = 2_000_000_000
        db = sqlite3.connect(':memory:')
        db.execute('CREATE TABLE opt_network(at,model,active,queued,warm)')
        db.executemany('INSERT INTO opt_network VALUES (?,?,?,?,?)',
                       [(t, GEMMA, 40 if t < t0 - 1200 else 8, 0, 300)
                        for t in range(t0 - 3 * 3600, t0, 30)])  # fmt: skip
        query = lambda sql, args=(): db.execute(sql, args).fetchall()  # noqa: E731
        make = lambda: gv.Outside(query, lambda m, now: 40.0)  # noqa: E731
        self.check(make, t0, GEMMA, {}, {'code': 'base_only'}, 'demand-low')
        # Paid again while it was low: its hysteresis is dropped, not kept for later.
        reader = make()
        self.assertEqual(reader(t0, GEMMA, {}, {'code': 'base_only'})['reason'], 'demand-low')
        self.assertIsNone(reader(t0 + 30, GEMMA, {}, {'lastJobAt': t0 + 20}))
        self.assertNotIn(GEMMA, reader.low)

    def test_drought(self):
        make = lambda: gv.Outside(lambda sql, args=(): [])  # noqa: E731
        t = 2e9
        self.check(make, t, GEMMA, {}, {'code': 'base_only', 'drought': {'since': t - 1800}},
                   'drought')  # fmt: skip
        found = make()(t, GEMMA, {}, {'drought': {'since': t - 1800}})
        self.assertIn('are getting no work either since', found['words'])

    def test_peers_quiet(self):
        import ladder_b54_replay as R
        import test_ladder_b54 as tlb

        db = tlb.fixture_db()
        t = R.at('2026-10-04 14:20')  # peers-quiet 14:15-14:24 on the real rows
        ctx = {'peers': R.windows(tlb.DOC, tlb.QWEN, t)}
        make = lambda: tlb.outside_reader(db)  # noqa: E731
        self.assertIsNone(make()(t, tlb.QWEN, ctx, {'lastJobAt': t - self.EDGE}, tlb.TESTS))
        for last in (None, t - gv.OUTSIDE_PAID_SECONDS):
            found = make()(t, tlb.QWEN, ctx, {'lastJobAt': last}, tlb.TESTS)
            self.assertEqual((found or {}).get('reason'), 'peers-quiet', last)

    def test_a_local_cause_still_wins_and_shows_nothing(self):
        make = lambda: gv.Outside(lambda sql, args=(): [])  # noqa: E731
        t = 2e9
        for code in gv.LOCAL_CODES:
            self.assertIsNone(make()(t, GEMMA, {}, {'code': code, 'drought': {'since': t - 60}}))


class AllClearTests(unittest.TestCase):
    """c. From 23:12: ok again, the wait lifts after its window, the ladder acts as usual."""

    def test_state_is_unhealthy_exactly_from_the_mark_to_the_all_clear(self):
        for t, r in replay():
            want = 'unhealthy' if in_episode(t) else 'ok'
            self.assertEqual(r.state(GEMMA, t), want, sh.clock_time(t))
            if FIRST_OK <= t < CLEAR:  # one healthy poll: still latched
                self.assertEqual(r.view(GEMMA, t)['status'], 0)

    def test_the_episode_is_remembered_and_the_wait_lifts(self):
        for t, r in replay():
            if t < CLEAR:
                continue
            self.assertEqual(r.ended_episode(GEMMA, t), {'model': GEMMA, 'since': MARK, 'end': CLEAR})
            quiet = tsh.result('restart', model=GEMMA, start=QUIET)
            out = sh.stall_wait(quiet, r, t, holds_escape=True, catalog=CATALOG)
            if t < DUE:
                self.assertIsNone(out['step'], sh.clock_time(t))
                self.assertEqual(out['restartAt'], DUE)
                self.assertEqual(out['servingEnded']['end'], CLEAR)
                self.assertIn('OpenRouter sent fewer requests to Darkbloom’s %s from %s to %s. '
                              'Not restarting yet' % (NAME, sh.clock_time(MARK), sh.clock_time(CLEAR)),
                              out['reason'])  # fmt: skip
            else:
                self.assertIs(out, quiet)  # the ladder's own rules again
                escape = tsh.result('escape', model=GEMMA, start=QUIET)
                self.assertIs(sh.stall_wait(escape, r, t, holds_escape=True), escape)
            # A silence that began after the all clear is the ladder's from the start.
            later = tsh.result('restart', model=GEMMA, start=CLEAR + 60)
            self.assertIs(sh.stall_wait(later, r, t, holds_escape=True), later)
        self.assertGreater(t, DUE)

    def test_the_ladder_waiting_for_its_restart_shows_the_after_window(self):
        # Beta 54: a ladder waiting for its restart (step None, waiting, restartAt) is held as the
        # restart would be; restartAt moves to the window's end, never earlier.
        r = None
        for t, r in replay(end=CLEAR + 2 * M):
            pass
        waiting = dict(tsh.result(None, model=GEMMA, start=QUIET), waiting='restart',
                       restartAt=CLEAR + 60)  # fmt: skip
        out = sh.stall_wait(waiting, r, CLEAR + 2 * M, holds_escape=True)
        self.assertEqual(out['restartAt'], DUE)


class NeverDegradedTests(unittest.TestCase):
    """d. Bonsai: status 0 all night (up30m null), never 'openrouter', never held."""

    def test_bonsai_is_never_openrouter(self):
        outside = gv.Outside(lambda sql, args=(): [])
        statuses = {row[1] for row in FIXTURE['rows'][BONSAI]}
        self.assertEqual(statuses, {0})
        self.assertEqual({row[3] for row in FIXTURE['rows'][BONSAI]}, {None})
        for t, r in replay():
            with self.subTest(at=sh.clock_time(t)):
                self.assertEqual(r.state(BONSAI, t), 'ok')
                self.assertIsNone(r.ended_episode(BONSAI, t))
                self.assertIsNone(outside(t, BONSAI, {'servingHealth': r}, {'code': 'base_only'}))
                quiet = tsh.result('restart', model=BONSAI, start=QUIET)
                self.assertIs(sh.stall_wait(quiet, r, t, holds_escape=True), quiet)
                obs = {'network': {'servingHealth': sh.shadow_input(r, BONSAI, t)}}
                self.assertEqual(gsp.serving_gate('restart', 'stall', obs, {'since': QUIET}, t),
                                 (None, None))  # fmt: skip


if __name__ == '__main__':
    unittest.main()
