"""Guardian G11 W8b (Oct 4): the low-demand hold lifts only on sustained evidence.

Sunday Oct 4 on Andrew's Mac (beta 51 = 1980635, with W8; Manager on, gemma-4-26b-qat-4bit): paid
work ~10 a minute until 05:26, a trickle to 05:31:03, none 05:32-05:55, back in the 05:56 minute
on its own. gemma's requests per warm provider stayed 0.07-0.28 throughout (never the restart's
0.33). Live's own trigger sent its test request at 05:37:05 and held at 05:40:10 (low demand).
G11 held its restart for demand.low from 05:46:55, then at 05:50:56 the gate was gone and it
restarted at 05:51:41: a 'different' row. Row 251's inputs say why: G3's peers busy with this
Mac quiet for 600 s in its windows (the run began after the window with live's test request),
which overrules the low gate in restart_demand (stall_recovery.peers_busy, the ladder's 10
minutes). The ten-minute public buckets agree that the 10 dedicated M5 Pro 48 GB Macs on gemma
were busy from 05:40 (median ~120 finished requests an hour each, after ~12 in 05:30-05:40), so
the reading was right; the ladder asks once and then holds, but G11 asks every 15 s, and a gate
that lifts on the first reading that allows it flaps (W8b).

The replay rebuilds each 15-s step from row 251's arguments (as test_guardian_w8_demand does for
Saturday). Only the readings that moved move: G3's verdict (earning until 05:46:55, base_only to
05:56:56, its minutes), its peers (none before the window that closed 05:45:30, then busy with
300 s more quiet at each 5-minute window: 600 s from 05:50:30, as logged at 05:51:28), the read
times, and live's probe and hold. The first job back is taken as 05:56:30 (its minute is 05:56).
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
    (pathlib.Path(__file__).resolve().parent / 'g11_w8b_sunday_fixture.json').read_text()
)
MODEL = FIXTURE['model']
ROW = next(r for r in FIXTURE['rows'] if r['inputs'])  # 05:51:41, the 'different' row
ARGS = ROW['inputs']
T0 = ARGS['now']
LAST = FIXTURE['lastJobAt']  # 05:31:03
SUSPECT_AT = FIXTURE['rows'][3]['at']  # row 249, 05:46:55: G3's first base_only step
LIFTED_AT = FIXTURE['rows'][4]['at']  # row 250, 05:50:56: the gate gone
EARNING_AT = FIXTURE['rows'][6]['at']  # row 252, 05:56:56
BACK = FIXTURE['firstJobMinute'] + 30
WINDOW_AT = SUSPECT_AT + 214.17  # 05:50:30: the window that made G3's quiet run 600 s
RUN_START = WINDOW_AT - 600
START, END = T0 - 87 * 15, T0 + 14 * 60  # 05:29:56 .. 06:05:41
SAMPLES = [{'at': a, 'active': b, 'queued': c, 'warm': d} for a, b, c, d in FIXTURE['network']]
LIVE = [
    {'at': at, 'action': 'probe', 'target': [MODEL], 'who': 'stall.probe', 'kind': 'recovery'}
    if kind == 'stall-probe'
    else {'at': at, 'action': 'notify', 'target': None, 'who': 'stall.hold', 'kind': 'recovery',
          'cause': 'stall'}  # fmt: skip
    for at, kind, _, _ in FIXTURE['events']
    if kind in ('stall-probe', 'stall-hold')
]


def clock(t):
    return time.strftime('%H:%M:%S', time.localtime(t))


def peers_at(at):
    """G3's peers at `at`: busy, this Mac quiet 300 s more at each window from 05:45:30."""
    windows = int((at - RUN_START) // 300)
    return {'busy': True, 'quietSeconds': 300.0 * windows} if windows >= 1 else None


def w8_reading(samples, last, now, peer=None):
    """restart_demand as beta 51 shipped it (W8 70cdc76): one reading, peers after 10 minutes."""
    held, _, recent = sr.demand_held(samples, last, now)
    gate = (
        None if sr.peers_busy(peer)
        else 'fell' if held is False
        else 'low' if sr.demand_low(recent)
        else None
    )  # fmt: skip
    return {'held': held, 'gate': gate}


def observed(t, samples, reading, back):
    obs = copy.deepcopy(ARGS['obs'])
    obs['now'] = t
    v = obs['verdict']
    v['at'] = t - 15
    peers = peers_at(v['at'])
    if peers is None:
        v.pop('peers', None)
    else:
        v['peers'] = peers
    if t < SUSPECT_AT - 1:
        v.update(code='earning', minutes=math.floor((v['at'] - LAST) / 60), reasons=['paid_jobs'])
    elif back and t >= EARNING_AT - 1:
        v.update(code='earning', minutes=1, reasons=['paid_jobs'], since=BACK, lastJobAt=BACK)
    else:
        v['minutes'] = math.floor((v['at'] - LAST) / 60)  # G3's, as logged at 15, 19 and 20
    obs['local']['seenAt'] = t - 0.3
    obs['serving']['readAt'] = t
    obs['stall'].pop('demandHeld', None)
    if reading and v['code'] == 'base_only':
        p = v.get('peers') or {}
        found = reading(samples, v['lastJobAt'], t, {'busy': p.get('busy'), 'seconds': p.get('quietSeconds')})
        obs['stall'].update(demandHeld=found['held'], demandGate=found['gate'])
    return obs


def replay(samples=SAMPLES, reading=sr.restart_demand, back=True, end=END):
    """[(t, decision, args)] every 15 s from 05:29:56, as the runtime's step() runs."""
    mem = gsp.normal_mem({'purgedAt': ARGS['mem']['purgedAt']})
    desired, out, t, prev = ARGS['desired'], [], START, START - 15
    while t <= end:
        obs = observed(t, samples, reading, back)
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
    out, last = [], None
    for t, d, _ in steps:
        key = (d['action'], d['reasons'][0])
        if key != last:
            out.append((clock(t),) + key)
        last = key
    return out


def acts(steps):
    return [(clock(t), d['action']) for t, d, _ in steps
            if d['action'] in gsp.ACTING and not d.get('repeat')]  # fmt: skip


def categories(steps):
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
    return found


class SundayFactsTests(unittest.TestCase):
    def test_demand_never_reached_the_restart_bar(self):
        worst = max(
            sr.demand(SAMPLES, t - 180, t)['pressure'] for t in range(int(LAST) + 180, int(BACK), 30)
        )
        self.assertLess(worst, sr.RESTART_MIN_PRESSURE)
        self.assertGreater(worst, 0.15)  # 3-minute readings at most 0.18 (single samples 0.28)

    def test_the_logged_row_lifted_the_gate_through_the_peers(self):
        stall, verdict = ARGS['obs']['stall'], ARGS['obs']['verdict']
        self.assertTrue(stall['demandHeld'])
        self.assertNotIn('demandGate', stall)  # None: the gate gone
        self.assertEqual((verdict['peers']['busy'], round(verdict['peers']['quietSeconds'])), (True, 600))
        peer = {'busy': True, 'seconds': verdict['peers']['quietSeconds']}
        self.assertIsNone(w8_reading(SAMPLES, LAST, T0, peer)['gate'])  # beta 51's reading
        self.assertEqual(w8_reading(SAMPLES, LAST, T0)['gate'], 'low')  # without the peers
        self.assertEqual(sr.restart_demand(SAMPLES, LAST, T0, peer)['gate'], 'low')  # W8b
        decision, _ = gsp.plan(**copy.deepcopy(ARGS))
        self.assertEqual((decision['action'], decision['reasons']), (ROW['action'], ROW['reasons']))


class SundayReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.w8 = replay(reading=w8_reading)
        cls.w8b = replay()

    def test_beta_51_s_reading_replays_the_logged_morning(self):
        self.assertEqual(
            timeline(self.w8),
            [
                ('05:29:56', 'none', 'health.earning'),
                ('05:37:11', 'wait', 'phase.probation.open'),  # row 246, 05:37:25
                ('05:42:11', 'none', 'health.earning'),  # rows 247-248, 05:42:10
                ('05:46:56', 'wait', 'gate.demand'),  # row 249, 05:46:55
                ('05:50:56', 'wait', 'ladder.await_verdict'),  # row 250: the gate gone
                ('05:51:26', 'restart', 'health.stall_confirmed'),  # row 251, 05:51:41
                ('05:56:56', 'none', 'health.earning'),  # row 252
            ],
        )
        self.assertEqual(categories(self.w8), ['different'])

    def test_with_w8b_g11_waits_through_05_56_and_never_restarts(self):
        self.assertEqual(acts(self.w8b), [])
        self.assertEqual(
            timeline(self.w8b),
            [
                ('05:29:56', 'none', 'health.earning'),
                ('05:37:11', 'wait', 'phase.probation.open'),
                ('05:42:11', 'none', 'health.earning'),
                ('05:46:56', 'wait', 'gate.demand'),  # one row to 05:56:41
                ('05:56:56', 'none', 'health.earning'),
            ],
        )
        confirmed = [t for t, _, a in self.w8b if a['health']['state'] == 'stall_confirmed']
        self.assertEqual(clock(confirmed[0]), '05:51:26')  # confirmed as before
        for t, d, args in self.w8b:
            with self.subTest(at=clock(t)):
                self.assertEqual(gsp.check_invariants(args, d), [])
                if args['health']['state'] in gsp.STALL_STATES:
                    self.assertEqual(d['reasons'][:2], ['gate.demand', 'demand.low'])
        self.assertNotIn('different', categories(self.w8b))


class GenuineStallTests(unittest.TestCase):
    """A real stall still restarts on time."""

    def first_act(self, steps):
        return next(((clock(t), d['action']) for t, d, _ in steps if d['action'] in gsp.ACTING), None)

    def test_demand_above_the_bar_restarts_at_the_same_step_as_without_the_gate(self):
        steady = [dict(s, active=150.0, queued=0.0, warm=380.0) for s in SAMPLES]  # 0.39
        self.assertEqual(self.first_act(replay(steady)), ('05:51:26', 'restart'))
        self.assertEqual(self.first_act(replay(steady, reading=None)), ('05:51:26', 'restart'))

    def test_macs_like_this_one_busy_for_twenty_minutes_restart_it(self):
        """Had the work not come back: G3's quiet run reaches 20 minutes at the 06:00:30 window."""
        steps = replay(back=False)
        self.assertEqual(acts(steps), [('06:00:56', 'restart')])  # G3's verdict 15 s behind
        self.assertEqual(clock(WINDOW_AT + 600), '06:00:30')

    def test_demand_back_for_two_readings_restarts_it(self):
        """Demand at 0.39 from 05:45: the gate lifts once both 5-minute readings are at the bar."""
        at = SUSPECT_AT - 120
        back = [dict(s, active=150.0, queued=0.0, warm=380.0) if s['at'] >= at else s
                for s in SAMPLES]  # fmt: skip
        found = acts(replay(back, back=False))
        self.assertEqual([a for _, a in found], ['restart'])
        lifted = next(t for t, _, _ in replay(back, back=False, end=T0 + 600)
                      if t > SUSPECT_AT and sr.restart_demand(back, LAST, t)['gate'] is None)  # fmt: skip
        self.assertGreater(lifted - at, 300)
        self.assertLess(lifted - at, 600 + 30)
        self.assertEqual(found[0][0], clock(max(lifted, T0 - 15)))


if __name__ == '__main__':
    unittest.main()
