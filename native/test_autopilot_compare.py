"""Is Autopilot earning this Mac more? The same-minutes comparison, its recorder and its route."""

import json
import statistics
import threading
import unittest
import urllib.error
from datetime import date, datetime, timedelta
from unittest.mock import patch

import autopilot
import autopilot_compare as ac
import autopilot_floor as floor
import demand_curves as curves
from demand_targets import GEMMA
from history import History
from optimizer_store import OptimizerStore, device_id

import test_remote

QWEN = 'qwen3.5-35b-a3b'
D0 = date(2026, 10, 10)  # the joining day
FLAT = {'level': 0.0625, 'exponent': 0.0, 'hours': 100.0, 'xmin': -5.0, 'xmax': 1.0}  # $1.50/day


def midnight(day):
    return int(floor.day_start(day))


def noon(day):
    return int(datetime(day.year, day.month, day.day, 12).timestamp())


def day(k):
    return D0 + timedelta(days=k)


def enrolled(last, resident=(GEMMA,), since=None):
    """Every minute from joining (noon on D0) to the end of day `last`, ready all of it. The
    first 15 minutes after joining are a restart window, which falls on the joining day."""
    first = noon(D0) if since is None else since
    return [(at, 60.0, list(resident)) for at in range(first, midnight(day(last + 1)), 60)]


def flat_network(minutes, model=GEMMA, load=10.0, warm=10.0):
    reading = {'load': load, 'warm': warm, 'pressure': load / warm}
    return {model: {at: dict(reading) for at, _, _ in minutes}}


def paid(minutes, per_day):
    """{minute: $} spreading each day's $ evenly over 1440 minutes (per_day: {offset: $})."""
    out = {}
    for at, _, _ in minutes:
        k = (date.fromtimestamp(at) - D0).days
        if k in per_day:
            out[at] = per_day[k] / 1440
    return out


ONE = {GEMMA: {'ratio': 1.0}, QWEN: {'ratio': 1.0}}


def run(minutes, credits, days_to, picks=(), curve_set=None, network=None, small=False, base=None,
        ratios=ONE, base_per_hour=None):  # fmt: skip
    return ac.compare(
        minutes,
        credits,
        base or {},
        list(picks),
        GEMMA,
        {GEMMA: FLAT} if curve_set is None else curve_set,
        flat_network(minutes) if network is None else network,
        noon(D0),
        noon(day(days_to)),
        small,
        ratios,
        base_per_hour,
    )


def on(c, k):
    """The daily row of day `k`."""
    return next(d for d in c['daily'] if d['date'] == day(k).isoformat())


class PureTests(unittest.TestCase):
    def test_ready_means_running_cleared_and_admitting_work(self):
        now = 1_790_000_000
        raw = {
            'written_at': now - 2,
            'trust': {'status': 'online', 'trust_level': 'hardware'},
            'lifecycle': {'outcome': 'serving'},
        }
        self.assertTrue(ac.ready_to_serve(raw, now))
        self.assertFalse(ac.ready_to_serve({**raw, 'written_at': now - 60}, now))  # not running
        self.assertFalse(ac.ready_to_serve({**raw, 'trust': {'status': 'offline'}}, now))
        verifying = {'status': 'online', 'trust_level': 'self_signed', 'authorization': {}}
        self.assertFalse(ac.ready_to_serve({**raw, 'trust': verifying}, now))
        self.assertFalse(ac.ready_to_serve({**raw, 'lifecycle': {'outcome': 'drained'}}, now))
        # an update or restart drains first: no new work is admitted
        self.assertFalse(ac.ready_to_serve({**raw, 'lifecycle': {'outcome': 'draining'}}, now))
        self.assertFalse(ac.ready_to_serve({**raw, 'startup_preload_pending_models': [GEMMA]}, now))
        self.assertTrue(ac.ready_to_serve({**raw, 'warm_models': []}, now))  # nothing loaded: ready
        self.assertFalse(ac.ready_to_serve(None, now))

    def test_resident_models_from_the_detector_else_warm_models(self):
        st = {'resident': [{'model': QWEN}, {'model': GEMMA}, {'model': None}]}
        self.assertEqual(ac.resident_models(st, {'warm_models': ['x']}), [GEMMA, QWEN])
        self.assertEqual(ac.resident_models({}, {'warm_models': [QWEN]}), [QWEN])
        self.assertEqual(ac.resident_models({}, None), [])

    def test_estimate_uses_the_networks_pressure_when_serving_the_home(self):
        c = {'level': 1.0, 'exponent': 1.0, 'hours': 50, 'xmin': -3.0, 'xmax': 1.0}
        net = {'load': 4.0, 'warm': 3.0, 'pressure': 4 / 3}
        self.assertAlmostEqual(ac.estimate(c, net, True)[0], (4 / 3 + 0.01) / 60)
        # not serving it: this Mac would be one more warm provider
        self.assertAlmostEqual(ac.estimate(c, net, False)[0], (4 / 4 + 0.01) / 60)
        self.assertIsNone(ac.estimate(c, None, True))
        self.assertIsNone(ac.estimate(c, {'load': None, 'warm': 3.0}, False))
        # far below the pressures the curve was fitted on
        self.assertTrue(ac.estimate(c, {'pressure': 0.0001}, True)[1])
        self.assertFalse(ac.estimate(c, net, True)[1])

    def test_a_curve_needs_a_day_and_a_half_of_warm_time(self):
        self.assertTrue(ac.curve_usable(FLAT))
        self.assertFalse(ac.curve_usable({**FLAT, 'hours': 24.0}))  # Sep 10: -45% in validation
        self.assertFalse(ac.curve_usable({**FLAT, 'level': float('nan')}))
        self.assertFalse(ac.curve_usable(None))

    def test_the_pick_in_force_is_the_last_at_or_before_the_minute(self):
        picks = [(100, 'a'), (200, 'b')]
        times = [100, 200]
        self.assertEqual(ac.home_at(picks, times, 50, 'start'), 'start')
        self.assertEqual(ac.home_at(picks, times, 100, 'start'), 'a')
        self.assertEqual(ac.home_at(picks, times, 199, 'start'), 'a')
        self.assertEqual(ac.home_at(picks, times, 500, 'start'), 'b')

    def test_restart_and_wake_windows_are_the_first_fifteen_minutes_of_each_run(self):
        ats = list(range(0, 1800, 60)) + list(range(2400, 3600, 60))  # a 10-minute gap
        keep = ac.settled(ats)
        self.assertEqual(min(keep), 900)
        self.assertNotIn(2400, keep)
        self.assertNotIn(2400 + 840, keep)
        self.assertIn(2400 + 900, keep)
        # a gap of up to five minutes (a partial minute, a short blip) isn't a restart
        self.assertIn(1800 + 240, ac.settled(list(range(0, 1800, 60)) + [1800 + 240]))
        self.assertEqual(ac.settled([]), set())

    def test_calibration_is_real_pay_over_the_curve_on_the_homes_own_minutes(self):
        start = midnight(day(-3))
        minutes = [{'at': at, 'usd': 1.2 * 0.0625 / 60, 'seconds': 60}
                   for at in range(start, start + 2 * 86400, 60)]  # fmt: skip
        network = {m['at']: {'load': 5.0, 'warm': 5.0, 'pressure': 1.0} for m in minutes}
        c = ac.calibrate(minutes, network, FLAT)
        self.assertAlmostEqual(c['ratio'], 1.2)
        self.assertAlmostEqual(c['hours'], 48 - 0.25)  # its first 15 minutes are a restart window
        self.assertEqual(c['days'], 2)
        # minutes with no network reading don't count, and under a day of them is too little
        few = ac.calibrate(minutes[: 20 * 60], network, FLAT)
        self.assertIsNone(few['ratio'])
        self.assertAlmostEqual(few['hours'], 20 - 0.25)
        self.assertIsNone(ac.calibrate(minutes, {}, FLAT)['ratio'])

    def test_interval_is_repeatable_holds_the_mean_and_widens_for_the_allowance(self):
        diffs = [0.1, -0.2, 0.05, 0.3, -0.1, 0.0, 0.15]
        a = ac.interval(diffs, 1.5)
        self.assertEqual(a, ac.interval(diffs, 1.5))
        mean = sum(diffs) / len(diffs)
        self.assertLess(a[0], mean)
        self.assertGreater(a[1], mean)
        narrow = ac.interval(diffs, 1.5, systematic=0.0)
        self.assertLess(a[0], narrow[0])
        self.assertGreater(a[1], narrow[1])
        # with no allowance it is at least the Student-t interval
        half = ac.t95(6) * statistics.stdev(diffs) / 7**0.5
        self.assertLessEqual(narrow[0], mean - half + 1e-12)
        self.assertGreaterEqual(narrow[1], mean + half - 1e-12)
        self.assertIsNone(ac.interval([0.1], 1.5))
        self.assertEqual(ac.SYSTEMATIC, 0.12)  # the null test's (docstring)


class CompareTests(unittest.TestCase):
    def test_too_early_then_an_early_estimate_then_a_verdict(self):
        minutes = enrolled(14)
        credits = paid(minutes, {k: 1.95 + (0.05 if k % 2 else -0.05) for k in range(1, 15)})
        early = run(minutes, credits, 7)  # days 1-6 complete, day 7 is today
        self.assertEqual((early['status'], early['days'], early['range']), ('too-early', 6, None))
        self.assertAlmostEqual(early['managerUsdPerDay'], 1.5)
        tentative = run(minutes, credits, 8)
        self.assertEqual((tentative['status'], tentative['days']), ('tentative', 7))
        self.assertEqual(run(minutes, credits, 14)['status'], 'tentative')  # 13 days
        verdict = run(minutes, credits, 15)
        self.assertEqual(
            (verdict['status'], verdict['days'], verdict['daysNeeded']), ('verdict', 14, 14)
        )
        self.assertEqual(verdict['direction'], 'autopilot')
        self.assertAlmostEqual(verdict['autopilotUsdPerDay'], 1.95)
        self.assertAlmostEqual(verdict['differenceUsdPerDay'], 0.45)
        self.assertGreater(verdict['range']['low'], 0)
        self.assertAlmostEqual(verdict['readyHoursPerDay'], 24.0)
        self.assertEqual(verdict['coverage'], 1.0)
        self.assertEqual(verdict['homes'], [GEMMA])
        self.assertEqual(verdict['tentativeDays'], 7)

    def test_a_small_mac_waits_three_weeks(self):
        minutes = enrolled(14)
        c = run(minutes, paid(minutes, {k: 0.3 for k in range(1, 15)}), 15, small=True)
        self.assertEqual((c['status'], c['daysNeeded'], c['small']), ('tentative', 21, True))

    def test_the_manager_ahead_and_no_clear_difference(self):
        minutes = enrolled(14)
        worse = paid(minutes, {k: 1.05 + 0.04 * (k % 3) for k in range(1, 15)})
        self.assertEqual(run(minutes, worse, 15)['direction'], 'manager')
        close = paid(minutes, {k: 1.55 + (0.3 if k % 2 else -0.3) for k in range(1, 15)})
        c = run(minutes, close, 15)
        self.assertEqual((c['status'], c['direction']), ('verdict', 'even'))
        self.assertLess(c['range']['low'], 0)
        self.assertGreater(c['range']['high'], 0)

    def test_this_macs_calibration_scales_the_manager_side(self):
        minutes = enrolled(14)
        credits = paid(minutes, {k: 1.8 + (0.02 if k % 2 else -0.02) for k in range(1, 15)})
        # the curve ran 20% low on this Mac before it joined: $1.80 is what the Manager makes
        c = run(minutes, credits, 15, ratios={GEMMA: {'ratio': 1.2}})
        self.assertAlmostEqual(c['managerUsdPerDay'], 1.8)
        self.assertAlmostEqual(c['calibrationRatio'], 1.2)
        self.assertEqual(c['direction'], 'even')
        # uncalibrated, the same days would wrongly read as Autopilot ahead
        self.assertEqual(run(minutes, credits, 15)['direction'], 'autopilot')

    def test_no_calibration_or_no_curve_means_no_comparison(self):
        minutes = enrolled(14)
        credits = paid(minutes, {k: 1.0 for k in range(1, 15)})
        none = run(minutes, credits, 15, ratios={GEMMA: {'ratio': None, 'hours': 3.0}})
        self.assertEqual((none['status'], none['reason'], none['range']),
                         ('unavailable', 'no-calibration', None))  # fmt: skip
        self.assertIsNone(none['autopilotUsdPerDay'])
        nocurve = run(minutes, credits, 15, curve_set={})
        self.assertEqual((nocurve['status'], nocurve['reason']), ('unavailable', 'no-curve'))

    def test_joining_day_today_short_days_and_thin_coverage_dont_count(self):
        minutes = enrolled(4)
        short = midnight(day(2))
        minutes = [m for m in minutes if not short <= m[0] < short + 86400 - 1800]  # day 2: 30 min
        network = flat_network(minutes)
        for at in range(midnight(day(3)), midnight(day(3)) + 3 * 3600, 60):  # day 3: 12.5% missing
            network[GEMMA].pop(at, None)
        c = run(minutes, paid(minutes, {k: 1.5 for k in range(5)}), 4, network=network)
        counted = {d['date']: d['counted'] for d in c['daily']}
        self.assertEqual(
            counted,
            {day(0).isoformat(): False, day(1).isoformat(): True, day(2).isoformat(): False,
             day(3).isoformat(): False, day(4).isoformat(): False},
        )  # fmt: skip
        # day 2 came back after a gap: its first 15 minutes are a restart window
        self.assertAlmostEqual(on(c, 2)['readyHours'], 15 / 60)
        self.assertAlmostEqual(on(c, 3)['coverage'], 21 / 24)
        # day 3's realized $ on the minutes without an estimate stays out of both sides
        self.assertAlmostEqual(on(c, 3)['autopilotUsd'], 1.5 * 21 / 24)
        self.assertAlmostEqual(on(c, 3)['paidUsd'], 1.5)

    def test_restart_windows_count_on_neither_side(self):
        minutes = enrolled(1)
        gap = noon(day(1))
        minutes = [m for m in minutes if not gap <= m[0] < gap + 600]  # 10 min down at noon
        credits = paid(minutes, {1: 1.5})
        for at in range(gap + 600, gap + 1500, 60):
            credits[at] = 1.0  # a burst right after the restart: not counted
        c = run(minutes, credits, 2)
        self.assertAlmostEqual(on(c, 1)['readyHours'], (1440 - 10 - 15) / 60)
        self.assertAlmostEqual(on(c, 1)['autopilotUsd'], 1.5 * (1440 - 25) / 1440)
        self.assertAlmostEqual(on(c, 1)['managerUsd'], 1.5 * (1440 - 25) / 1440)

    def test_partial_minutes_and_the_settlement_tail_count_on_neither_side(self):
        minutes = enrolled(1)
        i = next(i for i, m in enumerate(minutes) if m[0] == midnight(day(1)) + 6000)
        at = minutes[i][0]
        minutes[i] = (at, 40.0, [GEMMA])
        credits = paid(minutes, {1: 1.5})
        credits[at] = 10.0
        c = run(minutes, credits, 2)
        self.assertAlmostEqual(on(c, 1)['autopilotUsd'], 1.5 * 1439 / 1440)
        self.assertAlmostEqual(on(c, 1)['readyHours'], 1439 / 60)
        # at noon that day, minutes ending in the last two minutes are still settling
        now = noon(day(1))
        tail = ac.compare(minutes, credits, {}, [], GEMMA, {GEMMA: FLAT}, flat_network(minutes),
                          noon(D0), now, False, ONE)  # fmt: skip
        settled = sum(1 for m, r, _ in minutes
                      if r >= 59 and midnight(day(1)) <= m and m + 60 <= now - 120)  # fmt: skip
        self.assertEqual(settled, 717)
        self.assertAlmostEqual(on(tail, 1)['readyHours'], settled / 60)

    def test_the_managers_pick_changes_which_curve_and_pressure_count(self):
        minutes = enrolled(1)
        switch = noon(day(1))
        qwen = {'level': 1.0, 'exponent': 1.0, 'hours': 50.0, 'xmin': -5.0, 'xmax': 2.0}
        network = flat_network(minutes)
        network[QWEN] = {at: {'load': 4.0, 'warm': 3.0, 'pressure': 4 / 3} for at, _, _ in minutes}
        ratios = {GEMMA: {'ratio': 1.0}, QWEN: {'ratio': 0.5}}
        c = run(minutes, {}, 2, picks=[(switch, QWEN)], curve_set={GEMMA: FLAT, QWEN: qwen},
                network=network, ratios=ratios)  # fmt: skip
        morning = (switch - midnight(day(1))) // 60
        # gemma served all day, so qwen (the pick after noon) gets this Mac as one more warm Mac,
        # at qwen's own calibration
        expected = morning * 0.0625 / 60 + (1440 - morning) * 0.5 * (1.0 + 0.01) / 60
        self.assertAlmostEqual(on(c, 1)['managerUsd'], expected)
        self.assertEqual(c['homes'], [GEMMA, QWEN])
        self.assertEqual(c['emptyShare'], 0.0)
        # a pick whose curve is too thin, or that has no calibration, gives no estimate
        thin_set = {GEMMA: FLAT, QWEN: {**qwen, 'hours': 10.0}}
        thin = run(minutes, {}, 2, picks=[(switch, QWEN)], curve_set=thin_set, network=network)
        self.assertAlmostEqual(on(thin, 1)['coverage'], morning / 1440)
        unmatched = run(minutes, {}, 2, picks=[(switch, QWEN)], network=network,
                        curve_set={GEMMA: FLAT, QWEN: qwen},
                        ratios={GEMMA: {'ratio': 1.0}})  # fmt: skip
        self.assertAlmostEqual(on(unmatched, 1)['coverage'], morning / 1440)

    def test_time_with_nothing_loaded_counts_against_autopilot_and_loses_base_rewards(self):
        minutes = enrolled(3)
        # Autopilot left the Mac empty for the first 6 hours of every day
        minutes = [(at, r, [] if (at - midnight(date.fromtimestamp(at))) < 6 * 3600 else res)
                   for at, r, res in minutes]  # fmt: skip
        credits = {at: 1.5 / 1080 for at, _, res in minutes if res}
        tier = 16 / 720  # 48 GB: $16 a month
        c = run(minutes, credits, 4, base_per_hour=tier)
        self.assertAlmostEqual(c['emptyShare'], (3 * 360) / (3 * 1440 + 720 - 15))
        # the Manager side still earns on those minutes (gemma not loaded: one more warm Mac)
        self.assertAlmostEqual(c['managerUsdPerDay'], 1.5)
        self.assertAlmostEqual(c['autopilotUsdPerDay'], 1.5)
        self.assertAlmostEqual(c['baseLostUsdPerDay'], 6 * tier)
        self.assertAlmostEqual(on(c, 1)['emptyHours'], 6.0)
        self.assertIsNone(run(minutes, credits, 4)['baseLostUsdPerDay'])

    def test_gemma_sharing_memory_and_its_estimated_cost(self):
        minutes = enrolled(1)
        first = midnight(day(1))
        shared = [(at, r, [GEMMA, QWEN]) if first <= at < first + 7200 else (at, r, res)
                  for at, r, res in minutes]  # fmt: skip
        c = run(shared, paid(minutes, {1: 1.5}), 2, ratios={GEMMA: {'ratio': 1.1}})
        s = c['shared']
        self.assertEqual(s['model'], GEMMA)
        self.assertAlmostEqual(s['hours'], 2.0)
        alone = 120 * 0.0625 * 1.1 / 60  # gemma alone, at this Mac's calibration
        self.assertAlmostEqual(s['gemmaAloneUsd'], alone)
        self.assertAlmostEqual(s['costLow'], (1 - 0.53) * alone)
        self.assertAlmostEqual(s['costHigh'], (1 - 0.46) * alone)
        self.assertAlmostEqual(s['realizedUsd'], 1.5 * 120 / 1440)
        self.assertIsNone(run(minutes, {}, 2)['shared'])

    def test_base_rewards_are_shown_on_their_own(self):
        minutes = enrolled(3)
        base = {day(k): 0.4 for k in range(0, 4)}
        c = run(minutes, paid(minutes, {k: 1.5 for k in range(1, 4)}), 4, base=base)
        self.assertAlmostEqual(c['baseUsdPerDay'], 0.4)
        self.assertAlmostEqual(c['autopilotUsdPerDay'], 1.5)  # no base in either side

    def test_view_is_json_safe_and_rounded(self):
        minutes = enrolled(3)
        v = ac.compare_view(run(minutes, paid(minutes, {k: 1.23456789 for k in range(1, 4)}), 4))
        json.dumps(v)
        self.assertEqual(v['autopilotUsdPerDay'], 1.2346)
        self.assertEqual(v['tentativeDays'], 7)
        self.assertEqual(v['calibrationRatio'], 1.0)
        self.assertEqual([d['date'] for d in v['daily']], [day(k).isoformat() for k in range(4)])


# ---- the recorder ------------------------------------------------------------------------------

KEY = 'attestation-key'
DEVICE = device_id({'attestation_public_key': KEY})
T0 = noon(D0)


def reading(now, enrolled=True, warm=(GEMMA,), online=True, phase='shadow'):
    return {
        'written_at': now - 1,
        'version': '0.9.16',
        'attestation_public_key': KEY,
        'pid': 42,
        'started_at': now - 3600,
        'advertised_models': [GEMMA, QWEN, 'gpt-oss-20b'] if enrolled else [GEMMA],
        'warm_models': list(warm),
        'trust': {'status': 'online' if online else 'offline', 'trust_level': 'hardware'},
        'lifecycle': {'outcome': 'serving'},
        'autopilot_phase': phase if enrolled else 'off',
        'autopilot_state': {
            'enabled': enrolled,
            'observe_only': enrolled,
            'active': False,
            'paused': False,
            'resident_models': [{'model_id': m, 'resident_seconds': 60} for m in warm],
        },
    }


class Recorder(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.store = OptimizerStore(self.h)
        self.raw = None
        self.picks = []
        self.curve_calls = []
        self.earnings = ac.AutopilotEarnings(
            self.h,
            self.store,
            lambda raw, now: autopilot.state(raw, None, (), now=now),
            read_raw=lambda: self.raw,
            account=lambda: 'acct',
            pick=self.pick,
            curves_at=self.curves,
            macos=lambda: '27.0',
            memory=lambda: 48.0,
        )

    def pick(self, now, resident):
        self.picks.append((now, list(resident)))
        return {'model': GEMMA, 'source': 'history'}

    def curves(self, account, device, home, now):
        self.curve_calls.append((account, device, home))
        return {'status': 'ok', 'method': 'oos-ratio-v1', 'curvesFrom': now - 3600,
                'curves': {GEMMA: dict(FLAT)}}  # fmt: skip

    def verify_device(self):
        self.h.db.execute("INSERT INTO opt_identity VALUES(?, 'provider-1')", (DEVICE,))

    def history_before(self, joined, hours, usd_per_minute):
        """`hours` of verified gemma minutes up to `joined`, paid `usd_per_minute`, with the
        network readings and credit-poll coverage the calibration reads."""
        db = self.h.db
        ats = list(range(joined - int(hours * 3600), joined - 120, 60))
        db.executemany(
            "INSERT INTO opt_ready_minutes VALUES('acct',?,?,?,60,0,0,0)",
            [(DEVICE, at, GEMMA) for at in ats],
        )
        db.executemany(
            'INSERT INTO opt_network VALUES(?,?,?,?,?,?)',
            [(at + s, GEMMA, 6.0, 4.0, 10.0, 10.0) for at in ats for s in (5, 35)],
        )
        db.executemany(
            "INSERT INTO opt_credits VALUES('acct',?, 'provider-1', ?, ?, ?, 0)",
            [(5 * 10**6 + i, at + 10, GEMMA, round(usd_per_minute * 1e6))
             for i, at in enumerate(ats)],
        )  # fmt: skip
        db.execute(
            "INSERT INTO opt_coverage VALUES('acct', ?, ?)", (joined - 40 * 86400, joined + 9e6)
        )

    def step(self, now, **kw):
        self.raw = reading(now, **kw)
        self.earnings.sample(now)

    def enrollments(self):
        return [tuple(r) for r in self.h.db.execute(
            'SELECT joined,ended FROM autopilot_enrollments ORDER BY joined')]  # fmt: skip

    def minutes(self):
        return [tuple(r) for r in self.h.db.execute(
            'SELECT at,ready,seen,resident,phase FROM autopilot_minutes ORDER BY at')]  # fmt: skip

    def test_ready_and_seen_seconds_per_minute_with_resident_models(self):
        self.verify_device()
        for t in range(T0, T0 + 150, 15):
            self.step(t)
        rows = self.minutes()
        self.assertEqual([r[0] for r in rows], [T0, T0 + 60])  # the minute in progress waits
        self.assertEqual(rows[0][1:3], (60.0, 60.0))
        self.assertEqual(json.loads(rows[0][3]), [GEMMA])
        self.assertEqual(rows[0][4], 'shadow')

    def test_gaps_and_unready_time_count_only_as_far_as_known(self):
        self.verify_device()
        times = [T0, T0 + 15, T0 + 30, T0 + 100, T0 + 115, T0 + 130]  # 70 s gap: not seen
        for t in times:
            self.step(t, online=t < T0 + 110)
        self.step(T0 + 190)  # closes the second minute
        rows = {r[0]: r for r in self.minutes()}
        self.assertEqual(rows[T0][1:3], (30.0, 30.0))
        # [100,115) and [115,130) are seen but not ready (offline at one end); [30,100) and
        # [130,190) are gaps longer than CONTINUITY_SECONDS: not seen at all
        self.assertEqual(rows[T0 + 60][1:3], (0.0, 20.0))
        self.assertEqual(rows[T0 + 120][1:3], (0.0, 10.0))

    def test_a_mac_not_enrolled_records_nothing(self):
        self.verify_device()
        for t in range(T0, T0 + 300, 15):
            self.step(t, enrolled=False)
        self.assertEqual(self.minutes(), [])
        self.assertEqual(self.enrollments(), [])
        self.earnings.downloaded = lambda: 2
        v = self.earnings.view(T0 + 300)
        self.assertEqual((v['enrolled'], v['at']), (False, T0 + 300))
        q = v['qualify']  # Autopilot off: the floor's checks still show, uptime not measured
        self.assertEqual((q['qualifies'], q['missing']), (False, ['autopilot']))
        self.assertEqual(
            [(c['key'], c['ok']) for c in q['checks']],
            [('macos', True), ('uptime', None), ('autopilot', False), ('models', True)],
        )

    def test_joining_waits_for_a_verified_device_then_keeps_a_snapshot(self):
        self.step(T0)
        self.step(T0 + 15)
        self.assertEqual(self.enrollments(), [])
        self.verify_device()
        self.step(T0 + 30)
        row = self.h.db.execute('SELECT * FROM autopilot_enrollments').fetchone()
        self.assertEqual((row['account'], row['device'], row['joined'], row['ended']),
                         ('acct', DEVICE, T0 + 30, None))  # fmt: skip
        data = json.loads(row['data'])
        self.assertEqual(data['home'], {'model': GEMMA, 'source': 'history'})
        self.assertEqual(data['calibration']['curves'][GEMMA]['level'], FLAT['level'])
        self.assertEqual(data['floor']['joinedAt'], T0 + 30)
        self.assertFalse(data['floor']['exact'])  # never seen not enrolled
        self.assertIsNone(data['calibration']['ratios'][GEMMA]['ratio'])  # no history before
        self.assertAlmostEqual(data['baseUsdPerHour'], 16 / 720)  # a 48 GB Mac's tier
        self.assertEqual(self.curve_calls, [('acct', DEVICE, GEMMA)])
        picks = self.h.db.execute('SELECT model,source,shadow FROM autopilot_picks').fetchall()
        self.assertEqual([tuple(p) for p in picks], [(GEMMA, 'history', 1)])

    def test_joining_keeps_this_macs_calibration_from_the_fourteen_days_before(self):
        self.verify_device()
        # 48 h of gemma before joining, paid 20% more than the curve says
        self.history_before(T0, 48, 1.2 * 0.0625 / 60)
        db = self.h.db
        old = T0 - 20 * 86400  # outside the 14 days: ignored
        db.execute(
            "INSERT INTO opt_ready_minutes VALUES('acct',?,?,?,60,0,0,0)", (DEVICE, old, GEMMA)
        )
        self.step(T0)
        ratio = json.loads(db.execute('SELECT data FROM autopilot_enrollments').fetchone()[0])[
            'calibration'
        ]['ratios'][GEMMA]
        self.assertAlmostEqual(ratio['ratio'], 1.2, places=3)
        self.assertAlmostEqual(ratio['hours'], (48 * 60 - 2 - 15) / 60, places=2)
        self.assertEqual(ratio['days'], 3)

    def test_joining_is_exact_when_seen_not_enrolled_within_the_hour(self):
        self.verify_device()
        self.step(T0, enrolled=False)
        self.step(T0 + 1800)
        data = json.loads(self.h.db.execute('SELECT data FROM autopilot_enrollments').fetchone()[0])
        self.assertTrue(data['floor']['exact'])

    def test_the_managers_pick_every_five_minutes_flagged_shadow(self):
        self.verify_device()
        for t in range(T0, T0 + 901, 15):
            self.step(t)
        rows = self.h.db.execute('SELECT at,shadow FROM autopilot_picks ORDER BY at').fetchall()
        self.assertEqual([r[0] - T0 for r in rows], [0, 300, 600, 900])
        self.assertTrue(all(r[1] == 1 for r in rows))
        self.assertEqual(self.picks[0][1], [GEMMA])

    def test_an_hour_not_enrolled_ends_it_and_a_new_joining_starts_another(self):
        self.verify_device()
        for t in range(T0, T0 + 120, 15):
            self.step(t)
        self.step(T0 + 1000, enrolled=False)
        self.assertEqual(self.enrollments(), [(T0, None)])
        self.step(T0 + 120 + ac.END_SECONDS, enrolled=False)
        ended = self.h.db.execute('SELECT ended FROM autopilot_enrollments').fetchone()[0]
        self.assertEqual(ended, T0 + 120)  # its last enrolled minute
        self.step(T0 + 2 * ac.END_SECONDS)
        self.assertEqual(self.enrollments(), [(T0, T0 + 120), (T0 + 2 * ac.END_SECONDS, None)])

    def test_after_a_device_key_merge_the_oldest_open_enrollment_stands(self):
        self.verify_device()
        for joined in (T0 - 86400, T0 - 3600):
            self.h.db.execute(
                'INSERT INTO autopilot_enrollments VALUES(?,?,?,?,NULL,?)',
                ('acct', DEVICE, joined, joined + 60, json.dumps({'home': {'model': GEMMA}})),
            )
        self.step(T0)
        self.assertEqual(self.enrollments(), [(T0 - 86400, None), (T0 - 3600, T0 - 3540)])
        self.assertEqual(self.earnings.episode, ('acct', DEVICE, T0 - 86400))

    def test_never_runs_a_command(self):
        self.verify_device()
        with patch('subprocess.run') as run_, patch('subprocess.Popen') as popen:
            for t in range(T0, T0 + 400, 15):
                self.step(t)
            self.earnings.view(T0 + 400)
        run_.assert_not_called()
        popen.assert_not_called()

    def test_the_view_compares_recorded_days_end_to_end(self):
        self.verify_device()
        db = self.h.db
        self.history_before(T0, 48, 1.2 * 0.0625 / 60)  # the curve ran 20% low here
        self.step(T0)  # joins at noon on D0
        db.execute('DELETE FROM autopilot_minutes')
        start, end = T0, midnight(day(4))
        db.executemany(
            'INSERT INTO autopilot_minutes VALUES(?,?,?,?,?,?,?)',
            [('acct', DEVICE, at, 60.0, 60.0, json.dumps([GEMMA]), 'shadow')
             for at in range(start, end, 60)],
        )  # fmt: skip
        db.executemany(
            'INSERT INTO opt_network VALUES(?,?,?,?,?,?)',
            [
                (at + s, GEMMA, 6.0, 4.0, 10.0, 10.0)
                for at in range(start, end, 60)
                for s in (5, 35)
            ],
        )
        db.executemany(
            "INSERT INTO opt_credits VALUES('acct',?, 'provider-1', ?, ?, ?, 0)",
            [(i, at + 10, GEMMA, 1650) for i, at in enumerate(range(start, end, 60))]
            + [(10**6 + k, noon(day(k)), 'base_reward', 400000) for k in range(1, 4)],
        )
        now = noon(day(4))
        self.raw = reading(now)
        v = self.earnings.view(now)
        self.assertEqual(
            (v['enrolled'], v['phase'], v['since'], v['exact']), (True, 'shadow', T0, False)
        )
        c = v['compare']
        self.assertEqual((c['status'], c['days'], c['range']), ('too-early', 3, None))
        self.assertAlmostEqual(c['calibrationRatio'], 1.2, places=3)
        self.assertAlmostEqual(c['managerUsdPerDay'], 1.8, places=3)  # FLAT x 1.2
        self.assertAlmostEqual(c['autopilotUsdPerDay'], 1440 * 0.00165, places=3)
        self.assertAlmostEqual(c['baseUsdPerDay'], 0.4)
        self.assertEqual(c['baseLostUsdPerDay'], 0.0)
        f = v['floor']
        self.assertEqual(f['sinceJoining']['days'], 3)
        self.assertAlmostEqual(f['sinceJoining']['usdPerDay'], 1440 * 0.00165, places=3)
        self.assertEqual(f['macos'], {'version': '27.0', 'major': 27, 'meets': True})
        self.assertAlmostEqual(f['readyShare'], 3.5 / 4, places=3)  # ready from joining on
        self.assertIs(self.earnings.view(now + 10), v)  # cached for a minute
        # Autopilot floor today: ready seconds since the UTC day began (or joining), over that
        q = {c['key']: c for c in v['qualify']['checks']}
        start = max(now // 86400 * 86400, T0)
        share = max(0, midnight(day(4)) - start) / (now - start)
        self.assertAlmostEqual(q['uptime']['value'], round(share, 3), places=3)
        self.assertEqual(q['uptime']['ok'], share >= 0.9)
        self.assertEqual((q['macos']['ok'], q['autopilot']['ok']), (True, True))
        self.assertIsNone(q['models']['ok'])  # no downloaded count in this test
        self.assertEqual(v['qualify']['measuredSeconds'], now - start)

    def test_a_failing_qualify_reading_leaves_the_rest_and_logs_once(self):
        self.verify_device()
        self.earnings.macos = lambda: 1 / 0
        with self.assertLogs('bloom.autopilot_earnings', 'ERROR') as logs:
            self.assertIsNone(self.earnings.qualify({'enrolled': False}, T0))
            self.assertIsNone(self.earnings.qualify({'enrolled': False}, T0))
        self.assertEqual(len(logs.records), 1)


class ManagerPickTests(unittest.TestCase):
    def test_the_managers_own_home_call_with_copies_of_its_state(self):
        calls = []

        class Manager:
            def home(self, settings, live, current, now):
                calls.append((settings, live, current, now))
                if settings.get('manager'):
                    settings['manager']['home']['model'] = 'changed'  # a copy: the real one stays
                return {'model': GEMMA, 'source': 'history'}

        class Optimizer:
            lock = threading.Lock()
            state = {'manager': {'home': {'model': GEMMA}}}
            live = {'account': 'acct'}
            manager = Manager()

        o = Optimizer()
        self.assertEqual(ac.manager_pick(o, 5.0, [QWEN, 'x'])['model'], GEMMA)
        self.assertEqual(calls[0][2], GEMMA)
        self.assertEqual(o.state['manager']['home']['model'], GEMMA)
        o.state = {}
        ac.manager_pick(o, 6.0, [QWEN])
        self.assertEqual(calls[1][2], QWEN)  # no saved home: the one model loaded
        ac.manager_pick(o, 7.0, [QWEN, GEMMA])
        self.assertIsNone(calls[2][2])


class RouteTests(test_remote.RemoteHTTPBase):
    def test_the_earnings_route_on_the_mac_and_the_phone(self):
        collector = self.local.RequestHandlerClass.collector
        self.assertIsInstance(collector.autopilot_earnings, ac.AutopilotEarnings)
        with self.read(self.local, '/api/autopilot/earnings') as response:
            self.assertEqual(json.load(response)['enrolled'], False)  # no Darkbloom here

        class Stub:
            def view(self):
                return {'enrolled': True, 'at': 1}

        collector.autopilot_earnings = Stub()
        for server, headers in ((self.local, {}), (self.phone, self.headers)):
            with self.read(server, '/api/autopilot/earnings', headers) as response:
                self.assertEqual(json.load(response), {'enrolled': True, 'at': 1})
        collector.autopilot_earnings = None
        with self.assertRaises(urllib.error.HTTPError) as result:
            self.read(self.local, '/api/autopilot/earnings')
        self.assertEqual(result.exception.code, 404)
        self.assertEqual(curves.PRESSURE_FLOOR, 0.01)  # the curve shape estimate() relies on


if __name__ == '__main__':
    unittest.main()
