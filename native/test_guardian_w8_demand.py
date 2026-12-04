"""Guardian G11 W8 (Oct 3): G11 reads the stall ladder's own demand reading before a restart.

Saturday Oct 3 on Andrew's Mac (beta 50, Manager on, gemma-4-26b-qat-4bit): paid work stopped at
03:57:53 and came back at 05:11:18 on its own while gemma's network demand sank (load 68 before,
27-49 after; 0.08-0.12 requests per warm provider). Live's ladder sent its test request at 04:03,
then skipped the restart for low demand and held. G11 would have restarted at 04:17:22: a
'different' row. The fixture (g11_w8_saturday_fixture.json) is a read-only extract of that night:
G11's rows 165-172 (169 keeps plan()'s arguments), live's stall events and gemma's opt_network.

The replay rebuilds each 15-s step from row 169's arguments. Only the readings that moved that
night move: G3's verdict (earning until it first said base_only at 04:12:37, its minutes, earning
again at 05:12:40), the read times, and live's probe and hold as live rows. Without the new
reading it gives the logged timeline step for step (the first test), so with the reading it shows
what G11 would have logged instead. Assumption: G3's peers stay as logged at 04:17:22 (busy, this
Mac quiet 300 s in its windows); G11 keeps no other reading of them.
"""

import copy
import json
import math
import pathlib
import time
import unittest
from types import SimpleNamespace

import guardian_shadow as gs
import guardian_shadow_plan as gsp
import stall_recovery as sr
from history import History

FIXTURE = json.loads(
    (pathlib.Path(__file__).resolve().parent / 'g11_w8_saturday_fixture.json').read_text()
)
MODEL = FIXTURE['model']
ROW = next(r for r in FIXTURE['rows'] if r['inputs'])  # 04:17:22, the 'different' row
ARGS = ROW['inputs']
T0 = ARGS['now']  # 04:17:22.354
LAST = FIXTURE['lastJobAt']  # 03:57:53.6, the verdict's last paid job
BACK = FIXTURE['firstJobBack']  # 05:11:18.0
BASE_ONLY_AT = 1791018757.091321  # row 168: G3's first base_only step (04:12:37)
EARNING_AT = 1791022360.017129  # row 172: earning again (05:12:40)
START, END = T0 - 89 * 15, 1791022500.0  # 03:55:07 .. 05:15
SAMPLES = [{'at': a, 'active': b, 'queued': c, 'warm': d} for a, b, c, d in FIXTURE['network']]
LIVE = [
    {'at': at, 'action': 'probe', 'target': [MODEL], 'who': 'stall.probe', 'kind': 'recovery'}
    if kind == 'stall-probe'
    else {'at': at, 'action': 'notify', 'target': None, 'who': 'stall.hold', 'kind': 'recovery',
          'cause': 'stall'}  # fmt: skip
    for at, kind, _, _ in FIXTURE['events']
    if kind in ('stall-probe', 'stall-hold')
]  # gs.live_from_event's rows for live's 04:03:15 test request and 04:06:21 hold


def clock(t):
    return time.strftime('%H:%M:%S', time.localtime(t))


def peer(verdict):
    p = verdict.get('peers') or {}
    return {'busy': p.get('busy'), 'seconds': p.get('quietSeconds')}


def observed(t, samples=SAMPLES, reading=True, peers=None):
    """Row 169's observation as it stood at `t` (module docstring)."""
    obs = copy.deepcopy(ARGS['obs'])
    obs['now'] = t
    v = obs['verdict']
    v['at'] = t - 15
    if peers is not None:
        v['peers'] = dict(peers)
    if t < BASE_ONLY_AT - 1:
        v.update(code='earning', minutes=math.ceil((v['at'] - LAST) / 60), reasons=['paid_jobs'])
    elif t >= EARNING_AT - 1:
        v.update(code='earning', minutes=1, reasons=['paid_jobs'], since=BACK, lastJobAt=BACK)
    else:
        v['minutes'] = math.ceil((v['at'] - LAST) / 60)  # G3's, as logged at 15, 20 and 50
    obs['local']['seenAt'] = t - 0.3
    obs['serving']['readAt'] = t
    if reading and v['code'] == 'base_only':
        # What the runtime adds (ShadowLoop.restart_demand): the ladder's reading since the
        # verdict's last job, Macs like this one from G3's peers.
        found = sr.restart_demand(samples, v['lastJobAt'], t, peer(v))
        obs['stall'].update(demandHeld=found['held'], demandGate=found['gate'])
    return obs


def replay(samples=SAMPLES, reading=True, peers=None, end=END):
    """[(t, decision, args)] every 15 s from 03:55, as step() runs (assess, phases, expire,
    absorb live's rows, plan), G11's memory carried from step to step."""
    mem = gsp.normal_mem({'purgedAt': ARGS['mem']['purgedAt']})
    desired, out, t, prev = ARGS['desired'], [], START, START - 15
    while t <= end:
        obs = observed(t, samples, reading, peers)
        health = gsp.assess(desired, obs, t)
        phase, mem = gsp.phases(desired, obs, health, mem, t)
        health = gsp.expire(health, phase, obs)
        live = [x for x in LIVE if prev < x['at'] <= t]
        mem = gsp.absorb(mem, live, gsp.cause_of(desired, obs, health, phase), obs, t)
        args = {
            'desired': desired, 'obs': obs, 'health': health, 'phase': phase, 'mem': mem,
            'limits': ARGS['limits'], 'record': ARGS['record'], 'now': t,
        }  # fmt: skip
        decision, mem = gsp.plan(**copy.deepcopy(args))
        out.append((t, decision, args))
        prev, t = t, t + 15
    return out


def timeline(steps):
    """(clock, action, first reason, verified outcome) at each change."""
    out, last = [], None
    for t, d, _ in steps:
        key = (d['action'], d['reasons'][0], (d.get('verified') or {}).get('outcome'))
        if key != last:
            out.append((clock(t),) + key)
        last = key
    return out


def categories(steps):
    """The comparison categories the runtime decides for these steps (ShadowLoop.compare, live's
    probe and hold fed in at the step after them), and its settled rows."""
    history = History(':memory:')
    home = pathlib.Path('/nonexistent-g11-home')
    collector = SimpleNamespace(optimizer=SimpleNamespace(home=home), history=history, home=home)
    loop = gs.ShadowLoop(collector, lambda now: None, lambda: START, None)
    found, prev = [], None
    for t, decision, args in steps:
        live = [x for x in LIVE if prev is not None and prev < x['at'] <= t]
        with loop.lock:
            found += loop.compare(t, decision, args, live)
        prev = t
    loop.flush(steps[-1][0])
    rows = history.db.execute(
        'SELECT category, action, live_action, evidence FROM guardian_shadow '
        'WHERE category IS NOT NULL'
    ).fetchall()
    return found, [tuple(r) for r in rows]


def steady(load=150.0, warm=380.0):
    """Saturday's sample times with demand that held all night at `load` (pressure load/warm)."""
    return [{'at': s['at'], 'active': load, 'queued': 0.0, 'warm': warm} for s in SAMPLES]


class RestartDemandTests(unittest.TestCase):
    """stall_recovery.restart_demand: the ladder's own reading (assess() uses the same parts)."""

    def samples(self, before, after, warm=400.0):
        return [{'at': LAST - 1200 + 30 * i, 'active': before, 'queued': 0, 'warm': warm}
                for i in range(40)] + [  # fmt: skip
            {'at': LAST + 30 * i, 'active': after, 'queued': 0, 'warm': warm} for i in range(60)
        ]

    def test_the_three_readings(self):
        now = LAST + 25 * 60
        fell = sr.restart_demand(self.samples(200, 60), LAST, now)
        self.assertEqual((fell['held'], fell['gate']), (False, 'fell'))
        low = sr.restart_demand(self.samples(60, 50), LAST, now)
        self.assertEqual((low['held'], low['gate']), (True, 'low'))  # 0.125 per warm provider
        held = sr.restart_demand(self.samples(200, 180), LAST, now)
        self.assertEqual((held['held'], held['gate']), (True, None))  # 0.45
        self.assertAlmostEqual(held['pressure'], 0.45)

    def test_macs_like_this_one_busy_for_twenty_minutes_overrule_it(self):
        """W8b: the peer trigger's restart point (the ladder's 10 minutes flapped G11's gate)."""
        now = LAST + 25 * 60
        busy = {'busy': True, 'seconds': sr.PEER_RESTART_SILENCE_SECONDS}
        self.assertIsNone(sr.restart_demand(self.samples(200, 60), LAST, now, busy)['gate'])
        self.assertIsNone(sr.restart_demand(self.samples(60, 50), LAST, now, busy)['gate'])
        ten = {'busy': True, 'seconds': sr.PEER_SILENCE_SECONDS}
        self.assertEqual(sr.restart_demand(self.samples(200, 60), LAST, now, ten)['gate'], 'fell')
        self.assertEqual(sr.restart_demand(self.samples(60, 50), LAST, now, ten)['gate'], 'low')
        young = {'busy': True, 'seconds': sr.PEER_RESTART_SILENCE_SECONDS - 1}
        self.assertEqual(sr.restart_demand(self.samples(60, 50), LAST, now, young)['gate'], 'low')

    def test_without_readings_demand_never_fell_and_no_restart_is_due_as_in_the_ladder(self):
        found = sr.restart_demand([], LAST, LAST + 25 * 60)
        self.assertEqual((found['held'], found['pressure'], found['gate']), (None, None, 'low'))

    def test_it_is_assess_s_own_reading_on_saturday(self):
        """At 04:06:21 the ladder held for low demand (held, 0.12); at 04:22 demand fell."""
        for at, held, gate in ((1791018381.04, True, 'low'), (1791018120 + 22 * 60, False, 'fell')):
            with self.subTest(at=clock(at)):
                found = sr.restart_demand(SAMPLES, LAST, at)
                self.assertEqual((found['held'], found['gate']), (held, gate))
                self.assertEqual(sr.demand_held(SAMPLES, LAST, at)[0], held)
        hold = 1791018381.04  # live's stall-hold
        minute = LAST // 60 * 60  # opt_ready_minutes: whole minutes, the last job's 03:57
        worked = [{'at': minute - 60 * i, 'model': MODEL, 'seconds': 60, 'jobs': 40} for i in range(20)]
        quiet = [{'at': minute + 60 * i, 'model': MODEL, 'seconds': 60, 'jobs': 0}
                 for i in range(1, 9)]  # fmt: skip
        ladder = sr.assess(
            worked + quiet,
            {MODEL: SAMPLES},
            [{'at': 1791018195.852895, 'step': 'probe', 'model': MODEL}],
            [],
            1790957054.0,
            hold,
        )
        self.assertEqual((ladder['demandHeld'], ladder['step']), (True, 'escape'))
        self.assertIn('load for this model is low', ladder['reason'])


class RuntimeReadingTests(unittest.TestCase):
    """ShadowLoop.restart_demand reads opt_network itself and gives the ladder's reading."""

    def loop(self, models=(MODEL,)):
        history = History(':memory:')
        history.db.execute(  # optimizer_store's table
            'CREATE TABLE IF NOT EXISTS opt_network(at INTEGER,model TEXT,active REAL,queued REAL,'
            'warm REAL,routable REAL,PRIMARY KEY(model,at))'
        )
        for m in models:
            history.db.executemany(
                'INSERT INTO opt_network(at,model,active,queued,warm,routable) VALUES(?,?,?,?,?,?)',
                [(s['at'], m, s['active'], s['queued'], s['warm'], 500) for s in SAMPLES],
            )
        history.db.commit()
        home = pathlib.Path('/nonexistent-g11-home')
        collector = SimpleNamespace(optimizer=SimpleNamespace(home=home), history=history, home=home)
        return gs.ShadowLoop(collector, lambda now: None, lambda: T0, None)

    def test_the_reading_is_the_ladder_s(self):
        loop = self.loop()
        verdict = ARGS['obs']['verdict']
        for at in (T0, 1791018120 + 22 * 60, 1791021900):
            with self.subTest(at=clock(at)):
                loop.held['at'] = None  # a new read each time
                got = loop.restart_demand([MODEL], LAST, verdict['peers'], at)
                want = sr.restart_demand(SAMPLES, LAST, at, peer(verdict))
                self.assertEqual(got, {'held': want['held'], 'gate': want['gate']})

    def test_a_pair_holds_only_while_none_of_its_models_allows_a_restart(self):
        other = 'qwen3.5-35b'
        loop = self.loop((MODEL, other))
        got = loop.restart_demand([MODEL, other], LAST, None, T0)
        self.assertEqual(got, {'held': True, 'gate': 'low'})  # the same readings for both
        self.assertIsNone(loop.restart_demand([MODEL], LAST, None, LAST + 4 * 3600))  # too old

    def test_the_plan_keeps_the_two_fields_and_an_older_row_has_neither(self):
        inputs = copy.deepcopy(gsp.EXAMPLE_INPUTS)
        inputs['stall'].update(demandHeld=False, demandGate='fell')
        obs = gsp.observe(inputs)
        self.assertEqual((obs['stall']['demandHeld'], obs['stall']['demandGate']), (False, 'fell'))
        self.assertNotIn('demandGate', ARGS['obs']['stall'])


class SaturdayReplayTests(unittest.TestCase):
    """Sat Oct 3 03:55-05:15 (module docstring)."""

    @classmethod
    def setUpClass(cls):
        cls.before = replay(reading=False)
        cls.after = replay()

    def test_the_logged_row_replays_as_it_was(self):
        decision, _ = gsp.plan(**copy.deepcopy(ARGS))
        self.assertEqual((decision['action'], decision['reasons']), (ROW['action'], ROW['reasons']))

    def test_without_the_reading_the_rebuilt_night_is_the_logged_one(self):
        self.assertEqual(
            timeline(self.before),
            [
                ('03:55:07', 'none', 'health.earning', None),
                ('04:03:22', 'wait', 'phase.probation.open', None),  # live's 04:03:15 probe
                ('04:08:22', 'none', 'health.earning', 'not_fixed'),  # row 166, 04:08:21
                ('04:08:37', 'none', 'health.earning', None),
                ('04:12:37', 'wait', 'ladder.await_verdict', None),  # row 168
                ('04:17:22', 'restart', 'health.stall_confirmed', None),  # row 169
                # row 171 at 04:47:38: the app had no step at 04:47:23 that night
                ('04:47:22', 'wait', 'ladder.exhausted', 'not_fixed'),
                ('04:47:37', 'wait', 'ladder.exhausted', None),
                ('05:12:52', 'none', 'health.earning', None),  # row 172, 05:12:40
            ],
        )
        (restart,) = [d for t, d, _ in self.before if d['action'] == 'restart' and not d['repeat']]
        self.assertEqual(restart['reasons'], ROW['reasons'])

    def test_with_the_reading_g11_waits_where_live_held_and_never_restarts(self):
        acts = [(clock(t), d['action']) for t, d, _ in self.after if d['action'] in gsp.ACTING]
        self.assertEqual(acts, [])
        confirmed = [(t, d) for t, d, a in self.after if a['health']['state'] == 'stall_confirmed']
        self.assertEqual(clock(confirmed[0][0]), '04:17:22')  # confirmed as before
        for t, d, args in self.after:
            with self.subTest(at=clock(t)):
                self.assertEqual(gsp.check_invariants(args, d), [])
                if args['health']['state'] in gsp.STALL_STATES:
                    self.assertEqual(d['action'], 'wait')
                    self.assertEqual(d['reasons'][0], 'gate.demand')
                    self.assertIn(d['reasons'][1], ('demand.fell', 'demand.low'))
                    self.assertEqual((d['cause'], d['rung']), ('stall', 2))
        self.assertEqual(
            [x[1:3] for x in timeline(self.after)],
            [
                ('none', 'health.earning'),
                ('wait', 'phase.probation.open'),
                ('none', 'health.earning'),
                ('none', 'health.earning'),
                ('wait', 'gate.demand'),  # 04:12:37 to 05:12:37: one row
                ('none', 'health.earning'),
            ],
        )
        fell = sum(1 for _, d, _ in self.after if 'demand.fell' in d['reasons'])
        low = sum(1 for _, d, _ in self.after if 'demand.low' in d['reasons'])
        self.assertTrue(fell and low, (fell, low))

    def test_no_different_row_now(self):
        before, rows_before = categories(self.before)
        self.assertEqual(before, ['different'])  # G11's restart against live's probe, as logged
        after, rows = categories(self.after)
        self.assertNotIn('different', after)
        # Live's 04:03 test request is still live's own: G3 said earning until 04:12 (it needs
        # 15 quiet minutes; live's own trigger 5), so G11 had nothing to test then. Not W8's.
        self.assertEqual(after, ['live_only'])
        self.assertEqual(
            [(r[0], r[1], r[2], json.loads(r[3])['subtype']) for r in rows],
            [('live_only', 'none', 'probe', 'none:health.earning')],
        )

    def test_once_demand_comes_back_and_work_still_doesn_t_g11_restarts(self):
        """From 04:30 the readings hold again (load 150 at 0.39 per warm provider): G11 restarts
        at the first step whose reading allows it (W8b: both 5-minute readings of the last 10 at
        the bar, and the ladder's 3-minute one), the stall confirmed long before."""
        back_at = 1791019800  # 04:30:00
        back = [dict(s, active=150.0, queued=0.0, warm=380.0) if s['at'] >= back_at else s
                for s in SAMPLES]  # fmt: skip
        steps = replay(back, end=back_at + 600)
        acts = [(t, d['action'], d['reasons'][0]) for t, d, _ in steps
                if d['action'] in gsp.ACTING and not d['repeat']]  # fmt: skip
        allowed = next(
            t for t, _, _ in steps
            if t >= back_at and sr.restart_demand(back, LAST, t, peer(ARGS['obs']['verdict']))['gate'] is None
        )  # fmt: skip
        self.assertEqual(acts, [(allowed, 'restart', 'health.stall_confirmed')])
        self.assertGreater(allowed - back_at, 300)  # one 5-minute reading is not enough (W8b)
        self.assertLess(allowed - back_at, 600)  # two of them are
        self.assertEqual(clock(allowed), '04:38:37')


class GenuineStallTests(unittest.TestCase):
    """A stall while demand holds escalates exactly as before W8."""

    def first_act(self, steps):
        return next((clock(t), d) for t, d, _ in steps if d['action'] in gsp.ACTING)

    def test_steady_demand_restarts_at_the_same_step_as_without_the_reading(self):
        samples = steady()  # 0.39 requests per warm provider all night
        at, with_reading = self.first_act(replay(samples))
        at_before, without = self.first_act(replay(samples, reading=False))
        self.assertEqual((at, with_reading['action']), ('04:17:22', 'restart'))
        self.assertEqual(at_before, at)
        self.assertEqual(with_reading['reasons'], without['reasons'])
        self.assertEqual(with_reading['reasons'], ROW['reasons'])

    def test_macs_like_this_one_busy_for_twenty_minutes_overrule_low_demand(self):
        busy = {'busy': True, 'quietSeconds': sr.PEER_RESTART_SILENCE_SECONDS, 'peers': 6}
        at, decision = self.first_act(replay(peers=busy))
        self.assertEqual((at, decision['action']), ('04:17:22', 'restart'))

    def test_busy_for_ten_minutes_no_longer_lifts_the_low_hold(self):
        """W8b: the ladder's 10 minutes earn a test request there, not a restart."""
        busy = {'busy': True, 'quietSeconds': sr.PEER_SILENCE_SECONDS, 'peers': 6}
        acts = [d['action'] for _, d, _ in replay(peers=busy) if d['action'] in gsp.ACTING]
        self.assertEqual(acts, [])

    def test_the_low_reading_can_be_turned_off(self):
        original = gsp.DEMAND_LOW_HOLDS
        gsp.DEMAND_LOW_HOLDS = False
        try:
            at, decision = self.first_act(replay(end=T0 + 60))
        finally:
            gsp.DEMAND_LOW_HOLDS = original
        self.assertEqual((at, decision['action']), ('04:17:22', 'restart'))  # 0.62: not a fall


class GateRuleTests(unittest.TestCase):
    """Which acts and stalls the reading holds, and the invariant."""

    def args(self, gate='fell', sub='verdict', code='base_only'):
        args = copy.deepcopy(ARGS)
        args['obs']['stall'].update(demandHeld=gate != 'fell', demandGate=gate)
        args['obs']['verdict']['code'] = code
        args['health']['sub'] = sub
        return args

    def test_only_a_restart_class_act_for_a_base_only_stall(self):
        args = self.args()
        for action in ('restart', 'start', 'reload', 'purge_reload'):
            self.assertEqual(
                gsp.demand_gate(action, 'stall', args['obs'], args['health']), 'demand.fell'
            )
        for action in ('probe', 'notify', 'bootstrap'):
            self.assertIsNone(gsp.demand_gate(action, 'stall', args['obs'], args['health']))
        self.assertIsNone(gsp.demand_gate('restart', 'trust', args['obs'], args['health']))
        session = self.args(sub='session')
        self.assertIsNone(gsp.demand_gate('restart', 'stall', session['obs'], session['health']))
        earning = self.args(code='earning')
        self.assertIsNone(gsp.demand_gate('restart', 'stall', earning['obs'], earning['health']))
        unknown = self.args(gate=None)
        self.assertIsNone(gsp.demand_gate('restart', 'stall', unknown['obs'], unknown['health']))

    def test_the_test_request_still_goes(self):
        """Live's ladder sends none once demand fell (own-evidence 4.6 #2b); G11 still does."""
        args = self.args()
        args['mem'] = gsp.normal_mem({'purgedAt': ARGS['mem']['purgedAt']})
        args['obs']['stall']['lastProbeAt'] = None
        args['record'] = {}  # no failed test requests that day
        decision, _ = gsp.plan(**args)
        self.assertEqual(decision['action'], 'probe', decision['reasons'])
        self.assertEqual(gsp.check_invariants(args, decision), [])

    def test_i13_a_restart_while_demand_fell_breaks_it(self):
        logged = gsp.plan(**copy.deepcopy(ARGS))[0]  # the logged restart, without the reading
        self.assertEqual(gsp.check_invariants(ARGS, logged), [])
        for gate in ('fell', 'low'):
            with self.subTest(gate=gate):
                self.assertEqual(gsp.check_invariants(self.args(gate), logged), ['I13'])
        decision, _ = gsp.plan(**self.args('fell'))
        self.assertEqual(decision['reasons'][:2], ['gate.demand', 'demand.fell'])
        self.assertEqual(gsp.check_invariants(self.args('fell'), decision), [])


if __name__ == '__main__':
    unittest.main()
