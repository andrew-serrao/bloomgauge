"""Beta 54: the stall ladder on Andrew's real Oct 4 rows, and verdict.outside (LADDER-B54.md).

Sunday Oct 4 (M5 Pro 48 GB, the Manager on, home gemma-4-26b-qat-4bit): the ladder sent its test
request and then held for good, with no restart, three times while similar Macs kept getting work:
14:38 -> 14:41 (the 14:17 Qwen restart's spacing), 17:23 -> 17:38 and 19:40 -> 19:43 (the
restart's pressure gate, gemma at 0.05-0.12 requests per warm provider, with the peer reading
not 'busy'). The rows come from ladder_b54_oct4_fixture.json through ladder_b54_replay (this Mac's
public-counter windows rebuilt from the ten-minute public data; see its docstring)."""

import copy
import sqlite3
import time
import unittest
from types import SimpleNamespace

import guardian_verdict as gv
import ladder_b54_replay as R
import serving_health
import stall_control
import stall_recovery as sr

DOC = R.load()
GEMMA, QWEN = 'gemma-4-26b-qat-4bit', 'EigenLabs/Qwen3.8-27B-4bit-mtp'
STOPPED = 'BloomGauge has stopped trying'


def steps(run):
    return [(t, r['step']) for t, r in run if r['step']]


class Oct4LadderTests(unittest.TestCase):
    """A0-A2: the three holds of Oct 4 become restarts (or waits), never 'stopped trying'."""

    def test_14_41_the_qwen_restart_no_longer_spaces_gemma(self):
        # The 14:17 restart was the ladder's on Qwen; the Manager switched home to gemma at 14:31.
        restart = next(e for e in DOC['events'] if e[1] == 'stall-restart' and e[2] == QWEN)
        self.assertEqual((restart[2], time.strftime('%H:%M', time.localtime(restart[0]))),
                         (QWEN, '14:17'))  # fmt: skip
        run = R.simulate(DOC, sr.assess, R.at('2026-10-04 14:33'), R.at('2026-10-04 15:30'))
        taken = steps(run)
        self.assertEqual([s for _, s in taken], ['probe', 'restart'], taken)
        at, last = run[-1]
        self.assertEqual(last['step'], 'restart')
        self.assertLess(at, restart[0] + sr.RESTART_SPACING_SECONDS)  # before 15:17: A1
        self.assertEqual(last['trigger'], 'peers')
        # It still counts in the day's cap: two more restarts today and gemma's is the last.
        attempts, _ = R.observations(DOC, at)
        day = [a for a in attempts if a['step'] == 'restart' and at - 86400 < a['at']]
        self.assertEqual(len(day), 2)  # Oct 3 20:30 and 14:17 (Qwen)

    def test_14_41_before_the_peers_reading_the_ladder_waits_instead_of_stopping(self):
        # 14:41-14:44: this Mac's quiet run on gemma is one window old (its windows began after
        # the 14:32 switch), the peers getting work: no escape, a wait for the reading.
        run = R.simulate(DOC, sr.assess, R.at('2026-10-04 14:33'), R.at('2026-10-04 15:30'))
        for t, r in run:
            self.assertNotIn(r['step'], ('escape', 'hold'), time.ctime(t))
            self.assertNotIn(STOPPED, r['reason'] or '')

    def test_17_38_restarts_with_low_pressure_because_macs_like_this_one_get_work(self):
        run = R.simulate(DOC, sr.assess, R.at('2026-10-04 17:18'), R.at('2026-10-04 18:00'))
        self.assertEqual([s for _, s in steps(run)], ['probe', 'restart'])
        at, r = run[-1]
        self.assertLessEqual(at, R.at('2026-10-04 17:40'))
        self.assertLess(r['recentDemand']['pressure'], sr.RESTART_MIN_PRESSURE)
        self.assertTrue(r['peers']['working'])

    def test_19_43_restarts_once_the_peers_reading_is_in(self):
        # The live ladder held at 19:43:09: after the 19:24-19:30 outage this Mac's windows began
        # again, the 7-8 peers' median was 24 requests an hour (under PEER_MIN_REQ_H, so not
        # 'busy') while every one of them finished some (a mean of ~55): 'working'.
        run = R.simulate(DOC, sr.assess, R.at('2026-10-04 19:23'), R.at('2026-10-04 20:10'))
        taken = steps(run)
        self.assertEqual([s for _, s in taken], ['probe', 'restart'], taken)
        waits = [r for _, r in run if r.get('waiting') == 'peers']
        self.assertTrue(waits)
        self.assertIn('checks for a few more minutes before restarting', waits[0]['reason'])
        at, r = run[-1]
        self.assertFalse(r['peers']['busy'])
        self.assertTrue(r['peers']['working'])
        self.assertLess(r['peers']['peerReqPerHour'], sr.PEER_MIN_REQ_H)
        self.assertGreaterEqual(r['peers']['peerMeanReqPerHour'], sr.PEER_WORK_MIN_REQ_H)
        self.assertIn('but Macs like yours are getting work', r['reason'])
        self.assertLess(at, R.at('2026-10-04 19:55'))

    def test_quiet_peers_keep_the_gate(self):
        # The same 19:40 reading with the peers' work gone (every rate 0): no 'working', and the
        # pressure gate holds as before (escape, then the Manager's hold).
        doc = copy.deepcopy(DOC)
        for row in doc['cells10m'][GEMMA]['rows']:
            f = doc['cells10m'][GEMMA]['fields']
            d = dict(zip(f, row))
            if d['macs']:
                row[f.index('requests')], row[f.index('req_median')] = 0, 0
                row[f.index('zero')] = d['macs']
        run = R.simulate(doc, sr.assess, R.at('2026-10-04 19:23'), R.at('2026-10-04 20:10'))
        self.assertEqual([s for _, s in steps(run)][:2], ['probe', 'escape'])


class WaitTests(unittest.TestCase):
    """A3: only the spacing holds the restart while the peers work: wait, nudge, restart."""

    def variant(self, extra=(), quiet=False):
        # As if the 14:17 restart had been gemma's own: its spacing holds gemma's to 15:17.
        # quiet: as if the work that came back by itself at ~15:12 hadn't (no jobs 14:33-15:45).
        doc = copy.deepcopy(DOC)
        for e in doc['events']:
            if e[1] == 'stall-restart' and e[2] == QWEN:
                e[2] = GEMMA
        doc['events'] = sorted(doc['events'] + list(extra))
        if quiet:
            for m in doc['minutes']:
                if R.at('2026-10-04 14:33') <= m[0] < R.at('2026-10-04 15:45'):
                    m[3] = 0
        return doc

    def test_on_the_real_rows_it_waits_until_work_comes_back_by_itself(self):
        # Gemma's work came back at ~15:12, before the 15:17 restart: no hold, no restart.
        run = R.simulate(self.variant(), sr.assess, R.at('2026-10-04 14:33'), R.at('2026-10-04 15:14'))
        self.assertNotIn('escape', [s for _, s in steps(run)])
        self.assertNotIn('restart', [s for _, s in steps(run)])
        self.assertTrue([r for _, r in run if r.get('waiting') == 'restart'])

    def test_waits_nudges_at_most_every_15_minutes_then_restarts_when_allowed(self):
        doc = self.variant(quiet=True)
        restart = next(e[0] for e in doc['events'] if e[1] == 'stall-restart' and e[2] == GEMMA
                       and e[0] > R.at('2026-10-04 14:00'))  # fmt: skip
        run = R.simulate(doc, sr.assess, R.at('2026-10-04 14:33'), R.at('2026-10-04 15:40'))
        taken = steps(run)
        self.assertEqual(taken[-1][1], 'restart')
        self.assertGreaterEqual(taken[-1][0], restart + sr.RESTART_SPACING_SECONDS)
        probes = [t for t, s in taken if s == 'probe']
        self.assertGreaterEqual(len(probes), 3)  # the first, then the nudges while it waits
        for a, b in zip(probes[1:], probes[2:]):
            self.assertGreaterEqual(b - a, sr.NUDGE_REPEAT_SECONDS)
        self.assertNotIn('escape', [s for _, s in taken])
        waiting = [r for _, r in run if r.get('waiting') == 'restart']
        self.assertTrue(waiting)
        for r in waiting:
            self.assertEqual(r['restartAt'], restart + sr.RESTART_SPACING_SECONDS)
            self.assertIn('Restarting Darkbloom at', r['reason'])
            self.assertIn('(one restart an hour).', r['reason'])
            self.assertNotIn('alarm', r['reason'].lower())
            self.assertNotIn(STOPPED, r['reason'])
            self.assertIsNotNone(r['nextProbeAt'])
            self.assertIsNotNone(r['lastProbeAt'])
            self.assertEqual(r['probeCap'], {'count': 1, 'seconds': 900})

    def test_the_days_cap_is_still_a_dead_end(self):
        early = [[R.at('2026-10-04 10:00'), 'stall-restart', GEMMA, 'x'],
                 [R.at('2026-10-04 11:00'), 'stall-restart', GEMMA, 'x']]  # fmt: skip
        doc = self.variant(early, quiet=True)
        run = R.simulate(doc, sr.assess, R.at('2026-10-04 14:33'), R.at('2026-10-04 15:40'))
        self.assertEqual([s for _, s in steps(run)][:2], ['probe', 'escape'])
        self.assertFalse([r for _, r in run if r.get('waiting') == 'restart'])

    def test_openrouter_unhealthy_holds_the_waiting_ladder(self):
        doc = self.variant()
        t = R.at('2026-10-04 14:50')
        events = [e for e in doc['events'] if e[0] < R.at('2026-10-04 14:33') or not e[1].startswith('stall-')]
        events.append([R.at('2026-10-04 14:38'), 'stall-probe', GEMMA, ''])
        r = R.assess_at(dict(doc, events=sorted(events)), t, sr.assess)
        self.assertEqual(r['waiting'], 'restart')
        health = Health('unhealthy', since=t - 600)
        held = serving_health.stall_wait(r, health, t, holds_escape=True)
        self.assertIsNone(held['step'])
        self.assertIsNone(held['restartAt'])
        self.assertIn('OpenRouter', held['reason'])
        self.assertNotIn('Restarting Darkbloom at', held['reason'])
        # Its test request still goes; the restart itself stays held (as before).
        probe = serving_health.stall_wait({**r, 'step': 'probe'}, health, t, holds_escape=True)
        self.assertEqual(probe['step'], 'probe')
        restart = serving_health.stall_wait({**r, 'step': 'restart', 'waiting': None}, health, t)
        self.assertIsNone(restart['step'])
        # Healthy: unchanged.
        self.assertIs(serving_health.stall_wait(r, Health('ok'), t, holds_escape=True), r)


class Health:
    def __init__(self, state, since=None):
        self.state_value, self.since, self.jitter = state, since, 0

    def state(self, model, now=None):
        return self.state_value

    def view(self, model, now=None):
        if self.state_value != 'unhealthy':
            return None
        return {'state': 'unhealthy', 'status': 2, 'up30m': 61.0, 'degradedSince': self.since,
                'readAt': self.since, 'model': model}  # fmt: skip

    def ended_episode(self, model, now=None):
        return None


class UserRestartTests(unittest.TestCase):
    """A4: the restart you ask for never counts in the ladder's day or spacing."""

    def test_assess_leaves_the_users_restart_out(self):
        doc = copy.deepcopy(DOC)
        # A restart you asked for on gemma at 14:35, in the session (Why not earning?).
        doc['events'] = sorted(
            [e for e in doc['events'] if e[0] < R.at('2026-10-04 14:33') or not e[1].startswith('stall-')]
            + [[R.at('2026-10-04 14:35'), 'stall-restart', GEMMA, stall_control.USER_RESTART_REASON]]
        )
        t = R.at('2026-10-04 14:40')
        attempts, _ = R.observations(doc, t, stall_control.USER_RESTART_REASON)
        mine = [a for a in attempts if a['at'] == R.at('2026-10-04 14:35')]
        self.assertEqual(mine, [{'at': mine[0]['at'], 'step': 'restart', 'model': GEMMA, 'user': True}])
        found = sr.assess([], {}, attempts, [], None, t)  # no work: only the gates matter here
        self.assertEqual(found['status'], 'quiet')
        # The ladder's own restart count: the day's and the spacing leave it out.
        day = [a for a in attempts if a['step'] == 'restart' and not a.get('user')]
        self.assertEqual(len(day), 2)

    def test_observations_mark_it(self):
        o = fake_optimizer()
        db = o.store.h.db
        now = 2_000_000_000
        for at, detail in ((now - 600, stall_control.USER_RESTART_REASON),
                           (now - 300, 'Still no work while network demand held.')):  # fmt: skip
            db.execute("INSERT INTO opt_events VALUES ('a','d',?,?,?,?)",
                       (at, 'stall-restart', GEMMA, detail))  # fmt: skip
        control = stall_control.StallControl(o)
        _, _, attempts, _ = control.observations('a', 'd', now)
        self.assertEqual([a.get('user', False) for a in attempts], [True, False])

    def test_the_ladder_restarts_within_the_hour_of_your_restart(self):
        # Peer evidence after your restart an hour ago or less: the ladder's own restart is not
        # spaced by it (as before beta 54 it was, and the hold followed).
        t0 = 2_000_000_000
        net = {GEMMA: [{'at': t0 - 3600 + 30 * i, 'active': 50, 'queued': 0, 'warm': 100}
                       for i in range(240)]}  # fmt: skip
        minutes = [{'at': t0 - 3600 + 60 * i, 'model': GEMMA, 'seconds': 60,
                    'jobs': 8 if i < 30 else 0} for i in range(60)]  # fmt: skip
        attempts = [
            {'at': t0 - 1500, 'step': 'restart', 'model': GEMMA, 'user': True},
            {'at': t0 - 600, 'step': 'probe', 'model': GEMMA},
        ]
        r = sr.assess(minutes, net, attempts, [], None, t0)
        self.assertEqual(r['step'], 'escape')  # 'restart' taken: one restart an episode
        attempts[0].pop('user')
        attempts[0]['at'] = t0 - 4000  # before the work stopped: not this episode's
        r = sr.assess(minutes, net, attempts[1:], [], None, t0)
        self.assertEqual(r['step'], 'restart')
        r = sr.assess(minutes, net, [dict(attempts[0], at=t0 - 2500, user=True)] + attempts[1:],
                      [], None, t0)  # fmt: skip
        self.assertEqual(r['step'], 'restart')  # yours, 42 min ago: no spacing
        r = sr.assess(minutes, net, [dict(attempts[0], at=t0 - 2500)] + attempts[1:], [], None, t0)
        self.assertNotEqual(r['step'], 'restart')  # the ladder's own: spaced


def fake_optimizer():
    db = sqlite3.connect(':memory:', check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute('CREATE TABLE opt_ready_minutes(account,device,at,model,seconds,jobs)')
    db.execute('CREATE TABLE opt_network(at,model,active,queued,warm)')
    db.execute('CREATE TABLE opt_events(account,device,at,kind,model,detail)')
    import threading

    h = SimpleNamespace(db=db, lock=threading.RLock())
    return SimpleNamespace(store=SimpleNamespace(h=h), lock=threading.RLock())


class StartupProbeTests(unittest.TestCase):
    """A5: a session that came up with BloomGauge gets B15's one test request."""

    raw = {'started_at': 1000.0, 'pid': 7, 'advertised_models': [GEMMA]}

    def due(self, now, app, state=None, raw=None):
        return stall_control.switch_probe_due(state or {}, raw or self.raw, now, app)

    def test_startup_session_is_owed_one_request(self):
        self.assertIsNotNone(self.due(1300, 1100))  # Darkbloom first, BloomGauge right after
        self.assertIsNotNone(self.due(1300, 900))  # BloomGauge first, Darkbloom right after
        key = self.due(1300, 1100)
        self.assertIsNone(self.due(1400, 1100, {'switchProbe': {'session': key}}))  # once

    def test_not_a_long_running_session_or_a_late_one(self):
        start = stall_control.SWITCH_PROBE_START_SECONDS
        self.assertIsNone(self.due(1000 + 2 * start + 60, 1000 + start + 61))  # before the app
        self.assertIsNone(self.due(5000, 1000 - stall_control.SWITCH_PROBE_SECONDS - 1))  # later
        self.assertIsNone(self.due(1000 + stall_control.SWITCH_PROBE_SECONDS + 1, 900))  # too late
        self.assertIsNone(self.due(1300, None))  # no app start: B15 as before


class G11MirrorTests(unittest.TestCase):
    """A2 in G11: peers getting work lift restart_demand's gate only when sustained (W8b)."""

    def test_working_peers_lift_g11s_gate_after_20_minutes(self):
        t0 = 2_000_000_000
        low = [{'at': t0 - 3000 + 30 * i, 'active': 10, 'queued': 0, 'warm': 100} for i in range(100)]
        for seconds, gate in ((600, 'low'), (1199, 'low'), (1200, None)):
            peer = {'busy': False, 'working': True, 'seconds': seconds}
            self.assertEqual(sr.restart_demand(low, t0 - 1800, t0, peer)['gate'], gate, seconds)
        self.assertEqual(
            sr.restart_demand(low, t0 - 1800, t0, {'busy': False, 'working': False,
                                                    'seconds': 3000})['gate'], 'low')  # fmt: skip

    def test_g3_peers_carry_working(self):
        windows = R.windows(DOC, GEMMA, R.at('2026-10-04 19:50'))
        peers = gv.GuardianVerdict.peers(None, windows, GEMMA, R.at('2026-10-04 19:50'))
        self.assertTrue(peers['working'])
        self.assertFalse(peers['busy'])


def fixture_db():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE opt_network(at,model,active,queued,warm)')
    db.execute('CREATE TABLE network_cell_rates(hour,cell,model,dedicated,providers,windows,obs,'
               'req_h_median,req_h_mean,p_zero)')  # fmt: skip
    for m, rows in DOC['network'].items():
        db.executemany('INSERT INTO opt_network VALUES (?,?,?,?,?)', [(r[0], m, *r[1:]) for r in rows])
    db.executemany('INSERT INTO network_cell_rates VALUES (?,?,?,?,?,?,?,?,?,?)', DOC['cellRates'])
    return db


def fixture_usual(model, now):
    keys = sorted(int(k) for k in DOC['usual'])
    k = max((x for x in keys if x <= now), default=keys[0])
    return DOC['usual'][str(k)][model]['baselineLoad']


def outside_reader(db):
    query = lambda sql, args=(): db.execute(sql, args).fetchall()  # noqa: E731
    return gv.Outside(query, fixture_usual, gv.cell_usual(query))


# This Mac's test requests (verdict: test_requests over its events), which the counters count.
TESTS = [e[0] for e in DOC['events'] if e[1] in ('stall-probe', 'switch-probe', 'nudge-test')]


class OutsideTests(unittest.TestCase):
    """B: verdict.outside on the real rows, its priority, words and safety."""

    def test_qwen_1359_1431_macs_like_this_one_were_quiet_too(self):
        reader = outside_reader(fixture_db())
        seen = []
        for t in range(int(R.at('2026-10-04 14:12')), int(R.at('2026-10-04 14:32')), 60):
            ctx = {'peers': R.windows(DOC, QWEN, t)}
            seen.append(reader(t, QWEN, ctx, {}, TESTS))
        found = [s for s in seen if s]
        self.assertTrue(found, seen)
        for s in found:
            self.assertEqual(s['reason'], 'peers-quiet')
            self.assertEqual(s['model'], QWEN)
            self.assertTrue(s['words'].endswith('. Not your Mac.'))
            self.assertIn('Macs like yours on %s ' % serving_health.label(QWEN), s['words'])
            self.assertNotIn('nothing to fix', s['words'].lower())
            self.assertGreaterEqual(s['since'], R.at('2026-10-04 14:00'))

    def test_qwen_with_openrouter_unhealthy_names_openrouter(self):
        reader = outside_reader(fixture_db())
        t = R.at('2026-10-04 14:15')
        ctx = {'peers': R.windows(DOC, QWEN, t), 'servingHealth': Health('unhealthy', since=t - 960)}
        found = reader(t, QWEN, ctx, {}, TESTS)
        self.assertEqual(found['reason'], 'openrouter')
        self.assertEqual(found['since'], t - 960)
        self.assertIn('OpenRouter is sending fewer requests for', found['words'])
        self.assertTrue(found['words'].endswith('. Not your Mac.'))

    def test_gemma_1717_1757_peers_busy_so_it_was_this_mac(self):
        reader = outside_reader(fixture_db())
        for t in range(int(R.at('2026-10-04 17:17')), int(R.at('2026-10-04 17:58')), 60):
            ctx = {'peers': R.windows(DOC, GEMMA, t)}
            self.assertIsNone(reader(t, GEMMA, ctx, {}, TESTS), time.ctime(t))

    def test_outage_first(self):
        reader = outside_reader(fixture_db())
        t = R.at('2026-10-04 19:27')
        ctx = {'outage': {'since': R.at('2026-10-04 19:24'), 'scope': 'network'},
               'servingHealth': Health('unhealthy', since=t)}  # fmt: skip
        found = reader(t, GEMMA, ctx)
        self.assertEqual(found['reason'], 'network-outage')
        self.assertIn('Not your Mac', found['words'])

    def test_demand_low_sustained_with_hysteresis(self):
        t0 = 2_000_000_000
        db = sqlite3.connect(':memory:')
        db.execute('CREATE TABLE opt_network(at,model,active,queued,warm)')

        def load(start, end, value):
            db.executemany('INSERT INTO opt_network VALUES (?,?,?,?,?)',
                           [(t, GEMMA, value, 0, 300) for t in range(start, end, 30)])  # fmt: skip

        load(t0 - 3 * 3600, t0 - 1200, 40)  # usual (40)
        load(t0 - 1200, t0, 8)  # a fifth of it for 20 minutes
        query = lambda sql, args=(): db.execute(sql, args).fetchall()  # noqa: E731
        reader = gv.Outside(query, lambda m, now: 40.0)
        self.assertIsNone(reader(t0 - 600, GEMMA, {}))  # 10 minutes: not yet sustained
        found = reader(t0, GEMMA, {})
        self.assertEqual(found['reason'], 'demand-low')
        self.assertEqual(found['since'], t0 - 1200)
        self.assertIn('about a fifth of usual for', found['words'])
        self.assertTrue(found['words'].startswith('Load for %s is very low right now' % serving_health.label(GEMMA)))
        # Back to 30% of usual: still low (hysteresis); 40% clears it.
        load(t0, t0 + 300, 12)
        self.assertEqual(reader(t0 + 300, GEMMA, {})['reason'], 'demand-low')
        load(t0 + 300, t0 + 600, 16)
        self.assertIsNone(reader(t0 + 600, GEMMA, {}))
        # Peers getting work overrule it (the quiet is this Mac's own).
        shift = t0 - R.at('2026-10-04 17:38')
        busy = [dict(w, at=w['at'] + shift, start=w['start'] + shift)
                for w in R.windows(DOC, GEMMA, R.at('2026-10-04 17:38'))]  # fmt: skip
        self.assertIsNone(gv.Outside(query, lambda m, now: 40.0)(t0, GEMMA, {'peers': busy}))

    def test_drought_from_the_verdict(self):
        reader = gv.Outside(lambda sql, args=(): [], lambda m, now: None)
        found = reader(2e9, GEMMA, {}, {'drought': {'since': 2e9 - 1800}})
        self.assertEqual((found['reason'], found['since']), ('drought', 2e9 - 1800))
        self.assertIn('getting no work either since', found['words'])

    def test_exception_safe_and_absent_from_what_the_ladder_and_g11_read(self):
        def broken(sql, args=()):
            raise RuntimeError('db busy')

        reader = gv.Outside(broken, lambda m, now: 1 / 0)
        with self.assertRaises(RuntimeError):
            reader(2e9, GEMMA, {})  # the reader itself may raise ...
        import pathlib
        import tempfile
        from history import History

        with tempfile.TemporaryDirectory() as tmp:
            h = History(pathlib.Path(tmp) / 'h.sqlite3')
            g = gv.GuardianVerdict(h, context=lambda now: {'account': 'a', 'device': 'd'})
            g.outside = reader
            health = g.health(2e9)  # ... the analysis never does
            self.assertIn('outside', health['verdict'])
            self.assertIsNone(health['verdict']['outside'])
            self.assertNotIn('outside', g.stall_signal(2e9))
            h.close()
        for name in ('stall_recovery.py', 'stall_control.py', 'guardian_shadow.py',
                     'guardian_shadow_plan.py'):  # fmt: skip
            text = (pathlib.Path(__file__).with_name(name)).read_text()
            self.assertNotIn("'outside'", text, name)
            self.assertNotIn('.outside', text.replace('outside_', ''), name)


class PersonRestartBudgetTests(unittest.TestCase):
    """BK Guardian, Oct 5: the restart you ask for is yours in G4's budget ('manual', person):
    never refused by the caps, the back-off or the quarantine, never counted in them; the safety
    gates that hold every automatic restart still hold it."""

    def setUp(self):
        import test_guardian_budget as tgb

        self.tgb = tgb
        case = tgb.Case('setUp')
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.case, self.budget, self.o = case, case.budget, case.o

    def ask(self, at, **kw):
        return self.budget.admit('stall.restart', 'manual', why=stall_control.USER_RESTART_REASON,
                                 target='gemma', now=at, person=True, **kw)  # fmt: skip

    def test_caps_back_off_and_quarantine_never_refuse_it_and_it_never_counts(self):
        now = self.tgb.NOW
        for i in range(3):  # the hour's automatic restarts used up, then a back-off
            self.budget.state['backoff'] = {'count': 0}
            self.assertTrue(self.case.admit('recovery', at=now + i)['allowed'])
        self.assertFalse(self.case.admit('recovery', at=now + 10)['allowed'])  # back-off
        self.budget.state['backoff'] = {'count': 0}
        self.assertEqual(self.case.admit('recovery', at=now + 11)['code'], 'hour-cap')
        self.budget.state['quarantine'] = {'since': now, 'reason': 'q'}
        decision = self.ask(now + 20)
        self.assertTrue(decision['allowed'], decision)
        self.assertEqual((decision['kind'], decision['code'], decision.get('person')),
                         ('manual', 'manual', True))  # fmt: skip
        self.assertIsNone(self.budget.state['quarantine'])  # your action lifts it
        self.assertEqual(self.budget.view(now + 30)['hour'], 3)  # not counted
        mine = [a for a in self.budget.state['attempts'] if a['who'] == 'stall.restart']
        self.assertEqual([a['kind'] for a in mine], ['manual'])  # still logged, by who

    def test_the_safety_gates_still_hold_it(self):
        now = self.tgb.NOW
        draining = self.tgb.serving(lifecycle={'outcome': 'draining', 'remaining': 1})
        self.o.raw = draining
        self.assertEqual(self.ask(now)['code'], 'draining')
        self.o.raw = self.tgb.serving()
        self.o.network_health = self.tgb.Outage()
        self.assertEqual(self.ask(now)['code'], 'outage')
        self.o.network_health = None
        # A plain manual action (a pick, Stop) is unchanged: no gate at all.
        self.o.raw = draining
        plain = self.budget.admit('manual.pick', 'manual', target='gemma', now=now, action='switch')
        self.assertTrue(plain['allowed'])


class ReviewFixTests(unittest.TestCase):
    """The adversary review of 3f208c1/ab9beca (FIX FIRST), Oct 5."""

    def test_a_probe_only_trigger_never_waits_or_repeats(self):
        # repro_verdict_wait.py: the verdict trigger (VERDICT_PROBE_ONLY), the spacing holding
        # a restart, peers working: before, it showed "Restarting Darkbloom at" and probed again.
        from test_stall_recovery import T0, flow, silent, network, peer_windows

        self.assertTrue(sr.VERDICT_PROBE_ONLY)
        rows = flow('a', 30, 2) + silent('a')
        prior = {'at': T0 - 1200, 'step': 'restart', 'model': 'a'}
        att = [prior, {'at': T0 + 900, 'step': 'probe', 'model': 'a'}]
        for dt in (1500, 1800, 2100, 2400):
            now = T0 + dt
            r = sr.assess([m for m in rows if m['at'] + 60 <= now], network(), att, [], T0 - 3600,
                          now, peers=peer_windows(T0, now, model='a', rates=(40,) * 5),
                          verdict={'code': 'base_only', 'model': 'a', 'basePaid': True,
                                   'demandHeld': True, 'silenceSeconds': now - T0})  # fmt: skip
            self.assertEqual(r['trigger'], 'verdict')
            self.assertNotEqual(r['step'], 'probe', dt)
            self.assertIsNone(r['waiting'], dt)
            self.assertNotIn('Restarting Darkbloom at', r['reason'], dt)

    def test_the_time_shown_is_never_before_the_real_restart(self):
        doc = WaitTests().variant(quiet=True)
        run = R.simulate(doc, sr.assess, R.at('2026-10-04 14:33'), R.at('2026-10-04 15:40'))
        restart = next(t for t, r in run if r['step'] == 'restart')
        shown = [r['restartAt'] for _, r in run if r.get('waiting') == 'restart']
        self.assertTrue(shown)
        self.assertTrue(all(a <= restart + 60 and a >= restart - 60 for a in shown[-1:]))
        self.assertTrue(all(a <= restart for a in shown), (shown, restart))
        # every waiting reason names the same time as restartAt
        for _, r in run:
            if r.get('waiting') == 'restart':
                self.assertIn(sr.restart_words(r['restartAt']), r['reason'])

    def test_a_local_cause_never_reads_not_your_mac(self):
        # Drained at 2 AM with similar Macs idle and gemma's demand a fifth of usual: G3 says
        # not_eligible (or paused, offline, asleep): no demand-low or peers-quiet line.
        t0 = R.at('2026-10-05 02:00')
        db = sqlite3.connect(':memory:')
        db.execute('CREATE TABLE opt_network(at,model,active,queued,warm)')
        db.executemany('INSERT INTO opt_network VALUES (?,?,?,?,?)',
                       [(t, GEMMA, 8, 0, 300) for t in range(int(t0) - 3600, int(t0), 30)])  # fmt: skip
        query = lambda sql, args=(): db.execute(sql, args).fetchall()  # noqa: E731
        reader = gv.Outside(query, lambda m, now: 40.0)
        self.assertEqual(reader(t0, GEMMA, {}, {'code': 'base_only'})['reason'], 'demand-low')
        for code in ('not_eligible', 'paused', 'offline', 'asleep'):
            reader = gv.Outside(query, lambda m, now: 40.0)
            self.assertIsNone(reader(t0, GEMMA, {}, {'code': code}), code)
            self.assertIsNone(reader(t0, GEMMA, {}, {'code': code, 'drought': {'since': t0}}))
        # A network outage while drained is still the network's.
        found = reader(t0, GEMMA, {'outage': {'since': t0 - 600, 'scope': 'network'}},
                       {'code': 'not_eligible'})  # fmt: skip
        self.assertEqual(found['reason'], 'network-outage')
        self.assertIn('so Macs everywhere aren’t getting work. Not your Mac.', found['words'])

    def test_every_reason_reads_one_way(self):
        reader = gv.Outside(lambda sql, args=(): [], lambda m, now: None)
        lines = [
            reader(2e9, GEMMA, {'outage': {'since': 2e9 - 60, 'scope': s, 'key': GEMMA}})['words']
            for s in ('network', 'model', 'cell')
        ]
        lines.append(reader(2e9, QWEN, {'servingHealth': Health('unhealthy', since=2e9 - 60)})['words'])
        lines.append(reader(2e9, GEMMA, {}, {'drought': {'since': 2e9 - 60}})['words'])
        for line in lines:
            self.assertTrue(line.endswith('. Not your Mac.'), line)
            self.assertEqual(line.count('Not your Mac'), 1)
            self.assertNotIn(', not your Mac', line)

    def test_a_repeat_probe_is_excluded_in_g11s_soak(self):
        import guardian_shadow as gs
        from test_guardian_shadow import NOW, Script, earning

        first = gs.live_from_event((1, NOW - 5, 'stall-probe', GEMMA, 'Macs like yours. ' + sr.REPEAT_PROBE_WORDS))
        self.assertEqual((first['action'], first['kind'], first['who']),
                         ('probe', 'manual', 'stall.repeat-probe'))  # fmt: skip
        plain = gs.live_from_event((2, NOW - 5, 'stall-probe', GEMMA, 'Sending a test request.'))
        self.assertEqual((plain['kind'], plain['who']), ('recovery', 'stall.probe'))
        s = Script()
        result = s.step(earning(NOW), [first])
        self.assertEqual(result['compared'], ['excluded'])
        self.assertEqual(s.rows("category IN ('different', 'live_only')"), [])


class RestartFloorTests(unittest.TestCase):
    """The restart you ask for waits 5 minutes after a restart (anyone's) of that model."""

    def test_floor(self):
        raw = {'started_at': 1000.0, 'written_at': 1098.0}
        self.assertEqual(stall_control.restart_available_at(raw, 1100), 1300.0)
        self.assertIsNone(stall_control.restart_available_at({**raw, 'written_at': 1298.0}, 1300))
        self.assertIsNone(stall_control.restart_available_at({}, 1100))
        # 58: a stale reading's start may be a session that already ended: no floor.
        self.assertIsNone(stall_control.restart_available_at({**raw, 'written_at': 900.0}, 1100))
        words = stall_control.restart_floor_words(raw)
        self.assertTrue(words.startswith('Darkbloom restarted at '))
        self.assertTrue(words.endswith('Give it a few minutes to get work before restarting again.'))

    def test_ask_restart_refuses_then_allows_and_the_snapshot_says_when(self):
        import test_guardian_ask_restart as tar

        case = tar.AskRestartTests('setUp')
        case.setUp()
        self.addCleanup(case.doCleanups)
        raw = case.o.raw
        raw['started_at'] = tar.NOW - 120  # restarted 2 minutes ago
        case.tick(tar.NOW)
        answer = case.ask(tar.NOW + 5)
        self.assertFalse(answer['ok'])
        self.assertIn('Give it a few minutes to get work before restarting again.', answer['reason'])
        self.assertEqual(case.o.stall.snapshot(tar.NOW + 5)['restartAvailableAt'], tar.NOW + 180)
        raw['started_at'] = tar.NOW - 400
        case.tick(tar.NOW + 10)
        self.assertTrue(case.ask(tar.NOW + 15)['ok'])
        self.assertIsNone(case.o.stall.snapshot(tar.NOW + 15)['restartAvailableAt'])


if __name__ == '__main__':
    unittest.main()
