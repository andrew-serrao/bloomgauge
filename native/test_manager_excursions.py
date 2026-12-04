"""Evidence-armed excursions under the manager: the one rule (Oct 6), caps, exits, ledger and kill
switch."""

import copy
import math
import statistics
import threading
import unittest
import uuid
from unittest import mock
from unittest.mock import Mock

import excursions as ex
import manager
import network_cells10m
import test_manager as tm
from demand_optimizer import policy
from demand_targets import GEMMA
from history import History
from model_combinations import selection_key
from network_evidence import NetworkEvidence
from optimizer import Optimizer, session_key
from optimizer_store import OptimizerStore
from test_fixtures_demand import NOW, decision as base_view
from test_network_evidence import PRICING

QWEN = 'qwen3.5-35b-a3b'
BIG = 'Qwen3.8-27B-MTP'
HOME_RATE = 0.108


def row(model, available=True, after=40, required=30, selected=True):
    return {
        'id': model,
        'available': available,
        'selected': selected,
        'memoryGB': required * 0.7,
        'reason': None if available else 'Not active in the network catalog',
        'loadBudget': {'afterUnloadGB': after, 'requiredGB': required},
    }


CELL = 'M5 Pro|48'
OUT_PRICE = 1_000_000  # micro-$ per million output tokens in the test buckets ($1 per million)
HOME_PAY = 0.09  # home's public $ per Mac-hour at every check
NETWORK = 24  # Macs on the candidate network-wide: joining dilutes it by 24/25
JOIN = NETWORK / (NETWORK + 1)


def bucket(pay, macs=None, network=None, chip=None):
    """One public ten-minute check as public_checks reads it: `pay` {model: $ per Mac-hour} in
    this class (CELL), dedicated Macs (`macs`: 9 on gemma, 6 on others), the same chip at any
    memory (`chip`: Macs per model there, default as in the class)."""
    b = {'seconds': 600, 'ppr': 0.0, 'prices': {}, 'cell': {}, 'chip': {}, 'all': {}}
    for model, usd in pay.items():
        n = (macs or {}).get(model, 9 if model == GEMMA else 6)
        c = (chip or {}).get(model, n)
        b['prices'][model] = (0, OUT_PRICE)
        if n:
            b['cell'][model] = [n, 10 * n, usd * n * 600 / 3600 * 1e12 / OUT_PRICE]
        if c:
            b['chip'][model] = [c, 10 * c, usd * c * 600 / 3600 * 1e12 / OUT_PRICE]
        b['all'][model] = (network or {}).get(model, NETWORK if model != GEMMA else 40)
    return b


def window(ratios, model=QWEN, now=NOW, missing=(), **kw):
    """public_checks-shaped series: the newest len(ratios) checks before `now` (oldest first),
    `model` paying ratio x home's HOME_PAY at each; `missing` check indexes have no bucket."""
    slots = ex.check_slots({}, now + ex.CHECK_GRACE_SECONDS, len(ratios))
    return {
        at: bucket({GEMMA: HOME_PAY, model: HOME_PAY * r}, **kw)
        for i, (at, r) in enumerate(zip(slots, ratios))
        if i not in missing
    }


def evidence(model=QWEN, ratio=2.4, checks=None, missing=(), now=NOW, macs=None, chip=None, **kw):
    """A candidate as ExcursionData.build makes it: window_evidence over the last hour of public
    checks (`checks`: each one's ratio to home, oldest first; default `ratio` at all six)."""
    checks = [ratio] * 6 if checks is None else checks
    m = {model: macs} if isinstance(macs, int) else macs
    c = {m: n for m, n in (chip or {}).items()} if chip else None
    series = window(checks, model, now, missing, macs=m, chip=c)
    return {
        'model': model,
        'priorSuccess': True,
        'openRouter': 'ok',
        **ex.window_evidence(series, model, GEMMA, CELL, now),
        **kw,
    }


def context(
    current=GEMMA,
    candidates=None,
    rows=None,
    rules=None,
    source='history',
    blocked=None,
    active=None,
    **data,
):
    rows = rows or [row(GEMMA, required=22), row(QWEN), row(BIG)]
    return {
        'current': current,
        'home': {'model': GEMMA, 'source': source, 'at': NOW - 90000, 'usdPerHour': HOME_RATE},
        'rows': {r['id']: r for r in rows},
        'rules': rules or policy(),
        'blocked': blocked or {},
        'excursions': {
            'cell': CELL,
            'updatedAt': NOW - 60,
            'homeUsdPerHour': HOME_RATE,
            'homeBasis': '72h',
            'homeNetwork': {
                'usdPerHour': 0.09, 'spread': 0.3, 'source': 'cell', 'providers': 9, 'dedicated': True
            },
            'memoryGB': 48,
            'today': 0,
            'lastSwitchAt': NOW - 7200,
            'environment': None,
            'candidates': [evidence()] if candidates is None else candidates,
            'active': active,
            'ledger': {},
            **data,
        },
    }


def state(**m):
    return {'mode': 'demand', 'demandPolicy': policy(), 'manager': m}


def decide(s, ctx, now):
    return manager.decide(base_view(), s, ctx, now)


def rows_by_model(d):
    return {r['model']: r for r in d['manager']['evidence']['rows']}


class RuleTests(unittest.TestCase):
    """The one rule (Andrew, Oct 6; SWITCH-WINDOW-BACKTEST.md): over the last 60 min the model
    paid more than home at every ten-minute check, its average (after this Mac joins) is >= 1.5x
    home's, >= 5 other Macs on each model (class, else chip) and the expected 2-hour gain beats
    the round trip + $0.01/h."""

    def test_the_rule_and_its_named_constants(self):
        self.assertEqual(
            (ex.WINDOW_MINUTES, ex.MIN_WINDOW_MINUTES, ex.RATIO_BAR, ex.MIN_PEERS, ex.CHECK_SECONDS),
            (120, 45, 1.5, 5, 600),
        )
        # Strategy Lab's Thu Oct 8 rerun: an hour on M5 Max (any memory) and M5 Pro 48 GB, two
        # hours on every other class, a class without a known cell included.
        self.assertEqual(ex.CLASS_WINDOW_MINUTES, {'M5 Max': 60, 'M5 Pro|48': 60})
        self.assertEqual((ex.window_minutes(CELL), ex.window_checks(CELL)), (60, 6))
        for cell in ('M5 Max|64', 'M5 Max|128', 'M5 Max|36'):
            self.assertEqual(ex.window_minutes(cell), 60, cell)
        for cell in ('M5 Pro|64', 'M4 Max|64', 'M4 Max|128', 'M4 Pro|48', 'M1 Max|64', 'M5|32',
                     'unknown', None):  # fmt: skip
            self.assertEqual((ex.window_minutes(cell), ex.window_checks(cell)), (120, 12), cell)
        # A class's own window is one line, and never under 45 minutes (5 checks: 50 min); the
        # exact class wins over its chip.
        for minutes, checks in ((120, 12), (90, 9), (45, 5), (30, 5), (10, 5)):
            with self.subTest(minutes=minutes), mock.patch.dict(ex.CLASS_WINDOW_MINUTES, {CELL: minutes}):
                self.assertEqual(ex.window_checks(CELL), checks)
                self.assertEqual(ex.window_checks('M5 Max|64'), 6)
        with mock.patch.dict(ex.CLASS_WINDOW_MINUTES, {'M5 Max|64': 90}):
            self.assertEqual((ex.window_minutes('M5 Max|64'), ex.window_minutes('M5 Max|128')), (90, 60))
        # The old stack's numbers are gone.
        for name in ('CHECKS_NEEDED', 'EVIDENCE_HOURS', 'MIN_RATIO_LOW', 'MIN_GAIN_SHARE', 'FADE_RATIO',
                     'TRIAL_DEMAND_RATIO', 'STALE_SECONDS'):  # fmt: skip
            self.assertFalse(hasattr(ex, name), name)

    def test_one_check_behind_home_anywhere_in_the_hour_holds_home(self):
        for i in range(6):
            with self.subTest(check=i):
                checks = [3.0] * 6
                checks[i] = 1.0  # level with home is not ahead
                d = decide(state(), context(candidates=[evidence(checks=checks)]), NOW)
                self.assertIsNone(d['target'])
                self.assertEqual(rows_by_model(d)[QWEN]['why'], 'not ahead at every check')

    def test_joining_dilutes_the_average_by_the_macs_already_on_it(self):
        series = window([2.0] * 6, network={QWEN: 4})
        c = ex.window_evidence(series, QWEN, GEMMA, CELL, NOW)
        self.assertAlmostEqual(c['joining'], 0.8)
        self.assertAlmostEqual(c['ratio'], 2.0)
        r = rows_by_model(decide(state(), context(candidates=[{'model': QWEN, 'priorSuccess': True, **c}]), NOW))[QWEN]
        self.assertAlmostEqual(r['usdPerHour'], HOME_RATE * 1.6, places=4)

    def test_the_gain_must_beat_the_round_trip_plus_a_cent_an_hour(self):
        self.assertEqual((ex.TAU_USD_PER_HOUR, ex.AMORTIZE_HOURS), (0.01, 2))
        # No longer also home's own $/h (ratio >= 2): the round trip and the cent decide.
        self.assertAlmostEqual(ex.required_gain(0.108, 0.10), 0.06)
        self.assertAlmostEqual(ex.required_gain(0.015, 0.022), 0.021)
        dead = {QWEN: 179, GEMMA: 115}  # this Mac's command -> first paid job
        r = rows_by_model(decide(state(), context(candidates=[evidence(ratio=1.6, joining=1.0)], deadSeconds=dead), NOW))[QWEN]
        self.assertIsNone(r['why'])
        self.assertAlmostEqual(r['gainUsdPerHour'], HOME_RATE * 0.6, places=4)
        # Out: 1.6 x 0.108 x (179 s + the first job's measured tail + 5 min ramp); back:
        # 0.108 x (115 s + tail + 5 min ramp); 2 x 1 base epoch; (4.7% + 1%) x 9 min dark.
        tail = 26 / 146 * (3353 - 105) / 60
        cost = (
            0.1728 * (179 / 60 + tail + 5) / 60
            + 0.108 * (115 / 60 + tail + 5) / 60
            + 2 * 1.0 * 16 / 8640
            + (0.047 + 0.01) * 9 / 60 * (0.108 + 16 / 720)
        )
        self.assertAlmostEqual(r['costUsd'], cost, places=4)
        self.assertAlmostEqual(r['needUsdPerHour'], cost / 2 + 0.01, places=4)
        # R3's factor (x0.6 here: realized over the network-wide demand curve's prediction) is not
        # applied to peer evidence: Macs of this class or chip already carry the class's level, so
        # 1.5x on their ratio is the backtest's bar, not ~2.6x (Oct 6 review).
        cal = {'status': 'ok', 'home': GEMMA, 'rho': 0.6, 'rhoHours': 8.0,
               'models': {QWEN: {'factor': 0.6, 'ratio': 0.6, 'hours': 8.0, 'periods': 16, 'home': False}}}  # fmt: skip
        for source in ex.PEER_SOURCES:
            with self.subTest(source=source):
                c = evidence(ratio=1.6, joining=1.0, source=source)
                ctx = context(candidates=[c], deadSeconds=dead, calibration=cal)
                r = rows_by_model(decide(state(), ctx, NOW))[QWEN]
                self.assertEqual((r['why'], r['calibration'], r['ratio']), (None, 1.0, 1.6))
                self.assertAlmostEqual(r['usdPerHour'], HOME_RATE * 1.6, places=4)
        # Evidence from anything but peers is still scaled: 1.6x is 0.96x home here, a loss.
        ctx = context(candidates=[evidence(ratio=1.6, joining=1.0, source='network')], deadSeconds=dead, calibration=cal)
        r = rows_by_model(decide(state(), ctx, NOW))[QWEN]
        self.assertEqual((r['why'], r['calibration'], r['ratio']), ('gain too small', 0.6, 1.6))
        self.assertAlmostEqual(r['usdPerHour'], HOME_RATE * 1.6 * 0.6, places=4)
        # On a slow home the round trip binds: $0.02/h home, 1.6x is $0.012/h more.
        slow = context(candidates=[evidence(ratio=1.6, joining=1.0)], homeUsdPerHour=0.02)
        self.assertEqual(rows_by_model(decide(state(), slow, NOW))[QWEN]['why'], 'gain too small')


class WindowDataTests(unittest.TestCase):
    """The checks come from B33's ten-minute table (network_cells10m): other Macs with the model
    loaded, dedicated boxes, at list price, as the backtest's poll."""

    def setUp(self):
        self.h = History(':memory:')
        self.addCleanup(self.h.close)

    def test_public_checks_read_the_class_the_chip_and_the_network(self):
        cells10m(self.h, {
            NOW - 1200: {GEMMA: (9, 0.09), QWEN: (6, 0.2), ('M5 Pro|24', QWEN, 1): (3, 0.1),
                         ('M5 Max|64', QWEN, 1): (10, 0.5), (CELL, QWEN, 0): (4, 0.05)},
            NOW - 600: {GEMMA: (9, 0.09), QWEN: (6, 0.2), 'seconds': None},  # no counter window
        })  # fmt: skip
        data = network_cells10m.rows(self.h, NOW - 3600, NOW + 1, max_seconds=None)
        series = ex.public_checks(data, CELL)
        self.assertEqual(sorted(series), [NOW - 1200])
        b = series[NOW - 1200]
        self.assertEqual((b['seconds'], b['ppr'], b['prices'][QWEN]), (600, 0.0, (0, OUT_PRICE)))
        self.assertEqual(b['cell'][QWEN][0], 6)  # dedicated boxes of this class only
        self.assertEqual(b['chip'][QWEN][0], 9)  # + the 24 GB M5 Pro, never the M5 Max
        self.assertEqual(b['all'][QWEN], 19)  # every dedicated Mac on it
        macs, usd = ex.level_pay(b, 'cell', QWEN, b['prices'][QWEN], b['ppr'])
        self.assertEqual(macs, 6)
        self.assertAlmostEqual(usd, 0.2)
        macs, usd = ex.level_pay(b, 'chip', QWEN, b['prices'][QWEN], b['ppr'])
        self.assertAlmostEqual(usd, (6 * 0.2 + 3 * 0.1) / 9)
        self.assertEqual(ex.level_pay(b, 'cell', 'none', None, 0.0), (0, None))
        # ExcursionData reads the same; without B33's table it reads nothing.
        o = type('O', (), {'h': self.h})()
        self.assertEqual(ex.ExcursionData(o).public_checks(CELL, NOW), series)
        self.assertEqual(ex.ExcursionData(o).public_checks(None, NOW), None)
        empty = History(':memory:')
        self.addCleanup(empty.close)
        self.assertIsNone(ex.ExcursionData(type('O', (), {'h': empty})()).public_checks(CELL, NOW))
        self.assertEqual(ex.public_checks(None, CELL), {})

    def test_the_newest_check_waits_a_moment_for_its_bucket(self):
        series = window([2.0] * 6)  # ends with the bucket NOW - 600
        self.assertEqual(ex.check_slots(series, NOW + 60, 6)[-1], NOW - 600)
        late = {at: b for at, b in series.items() if at != NOW - 600}
        # Within CHECK_GRACE_SECONDS of NOW its bucket may not be written yet: one bucket earlier.
        self.assertEqual(ex.check_slots(late, NOW + 60, 6)[-1], NOW - 1200)
        # After that it is missing: the window is incomplete.
        self.assertEqual(ex.check_slots(late, NOW + 200, 6)[-1], NOW - 600)
        c = ex.window_evidence(late, QWEN, GEMMA, CELL, NOW + 200)
        self.assertEqual((len(c['checks']), c['complete'], c['everyCheck']), (5, False, False))
        self.assertEqual(c['present'], 5)
        # A stale feed (nothing in the last hour) is no evidence at all.
        stale = ex.window_evidence(series, QWEN, GEMMA, CELL, NOW + 4 * 3600)
        self.assertEqual((stale['source'], stale['present']), ('none', 0))


class GateTests(unittest.TestCase):

    def test_never_a_gemma_pair_a_model_that_does_not_fit_or_one_not_selected(self):
        pair = selection_key([GEMMA, QWEN])
        rows = [
            row(GEMMA, required=22),
            row(QWEN, after=20),  # 30 GB needed, 20 available after unloading
            row(BIG, selected=False),
            row(pair),
            row('blocked-model'),
            row('gone', available=False),
        ]
        candidates = [evidence(m, ratio=3.0) for m in (QWEN, BIG, pair, 'blocked-model', 'gone')]
        ctx = context(candidates=candidates, rows=rows, blocked={'blocked-model': NOW + 60})
        d = decide(state(), ctx, NOW)
        self.assertIsNone(d['target'])
        self.assertIsNone(d['manager']['arming'])
        why = rows_by_model(d)
        self.assertEqual(
            {m: why[m]['why'] for m in (QWEN, BIG, pair, 'blocked-model', 'gone')},
            {QWEN: 'memory', BIG: 'not selected', pair: 'gemma pair', 'blocked-model': 'blocked',
             'gone': 'not available'},  # fmt: skip
        )


class SafetyTests(unittest.TestCase):
    """Every safety rule the old stack had still holds the one rule back (Andrew, Oct 6)."""

    def test_open_router_reads_serving_health_and_never_fails_the_rule(self):
        health = Mock()
        health.state.return_value = 'unhealthy'
        self.assertEqual(ex.ExcursionData.open_router(health, QWEN, NOW), 'unhealthy')
        health.state.side_effect = RuntimeError
        self.assertIsNone(ex.ExcursionData.open_router(health, QWEN, NOW))
        self.assertIsNone(ex.ExcursionData.open_router(None, QWEN, NOW))

    def test_failed_loads_cooldowns_and_the_allowed_list_still_hold(self):
        cases = {
            'blocked': ({}, context(blocked={QWEN: NOW + 3600})),
            'cooling down': ({'excursionHolds': {QWEN: {'until': NOW + 60, 'code': 'faded'}}}, context()),
            'not selected': ({}, context(rows=[row(GEMMA, required=22), row(QWEN, selected=False), row(BIG)])),
            'away': ({}, context(current=BIG)),
        }
        for why, (m, ctx) in cases.items():
            with self.subTest(why):
                d = decide(state(**m), ctx, NOW)
                self.assertNotEqual((d['target'], d['kind']), (QWEN, 'excursion'))
                self.assertEqual(rows_by_model(d)[QWEN]['why'], why)

    def test_a_thin_home_base_or_no_home_rate_is_no_evidence(self):
        thin = {'usdPerHour': 0.0004, 'spread': 0.9, 'requests': 5, 'source': 'cell', 'dedicated': True}
        d = decide(state(), context(homeNetwork=thin), NOW)
        self.assertEqual((d['target'], rows_by_model(d)[QWEN]['why']), (None, 'no evidence'))
        d = decide(state(), context(homeUsdPerHour=None), NOW)
        self.assertEqual((d['target'], rows_by_model(d)[QWEN]['why']), (None, 'no home rate'))
        # Home paid $0 at every check and nothing caps the move: no evidence to price it by.
        series = window([1.0] * 6)
        for b in series.values():
            b['cell'][GEMMA][2] = 0
            b['cell'][GEMMA][1] = 0
        c = {'model': QWEN, 'priorSuccess': True, **ex.window_evidence(series, QWEN, GEMMA, CELL, NOW)}
        self.assertEqual(c['ratio'], math.inf)
        # A base from mixed boxes can't cap dedicated peers: nothing to price the move by.
        other = {'usdPerHour': 0.09, 'spread': 0.3, 'source': 'cell', 'providers': 9, 'dedicated': False}
        r = rows_by_model(decide(state(), context(candidates=[c], homeNetwork=other), NOW))[QWEN]
        self.assertEqual((r['why'], r['ratio']), ('no evidence', None))
        # With home's dedicated base the move is priced by it (the cap), and judged.
        r = rows_by_model(decide(state(), context(candidates=[c]), NOW))[QWEN]
        self.assertAlmostEqual(r['usdPerHour'], HOME_RATE * JOIN, places=4)
        self.assertEqual(r['why'], 'gain too small')


def ledger_row(ended, realized=0.04, cf=0.108, code='faded', model=QWEN, started=None):
    return {
        'model': model,
        'from': GEMMA,
        'startedAt': ended - 3 * 3600 if started is None else started,
        'endedAt': ended,
        'realizedUsdPerHour': realized,
        'homeCounterfactualUsdPerHour': cf,
        'endCode': code,
    }


# ledger_row's 3-hour trip: the share of it after qwen's ramp (pay is judged from there).
WARM_SHARE = (3 * 3600 - ex.ramp_seconds(QWEN, None)) / (3 * 3600)


class LessonTests(unittest.TestCase):
    def test_a_losing_row_raises_the_bar_by_its_shortfall_up_to_x2_fading_over_fourteen_days(self):
        self.assertEqual((ex.LESSON_SECONDS, ex.LESSON_MAX), (14 * 86400, math.log(2)))
        end = NOW - 3600
        # Paid $0.04/h over 3 h ($0.042/h once warm) against $0.108/h: the shortfall (x2.55) is
        # capped at one ledger noise, x2.
        self.assertAlmostEqual(ex.lessons([ledger_row(end)], end)[QWEN]['factor'], 2.0)
        self.assertAlmostEqual(ex.lessons([ledger_row(end)], end + 7 * 86400)[QWEN]['factor'], 2 ** 0.5)
        self.assertEqual(ex.lessons([ledger_row(end)], end + 14 * 86400), {})
        # A small shortfall moves the bar a little; an early exit always the full x2.
        self.assertAlmostEqual(
            ex.lessons([ledger_row(end, 0.09 * WARM_SHARE, 0.10)], end)[QWEN]['factor'], 0.10 / 0.09
        )
        self.assertAlmostEqual(ex.lessons([ledger_row(end, 0.2, 0.1, 'early-exit')], end)[QWEN]['factor'], 2.0)
        # No lesson from a win or from an excursion the user, an outside change or a failed load ended.
        for r in (
            ledger_row(end, 0.2, 0.1),
            ledger_row(end, code='manual'),
            ledger_row(end, code='external'),
            ledger_row(end, code='changed'),
            ledger_row(end, code='off'),
            ledger_row(end, code='paused'),  # the kill switch ended it
            ledger_row(end, cf=None),
        ):
            self.assertEqual(ex.lessons([r], end), {}, r['endCode'])

    def test_the_switch_cost_and_short_trips_teach_nothing(self):
        end = NOW - 3600
        ramp = ex.ramp_seconds(QWEN, None)
        # Faded 30 min in: mostly the ramp, no hour of warm pay to judge (early exit waits for one).
        self.assertEqual(ex.lessons([ledger_row(end, 0.0, started=end - 1800)], end), {})
        self.assertEqual(
            ex.lessons([ledger_row(end, 0.0, started=end - ramp - ex.EARLY_EXIT_SECONDS + 60)], end), {}
        )
        # Paid home's rate once warm: the ramp's zero pay is the switch's cost, not a lesson.
        # (+1e-12: with a 10-minute ramp, 17/18 of the trip, 0.108 x share / share rounds a hair
        # below 0.108; at the old 30-minute ramp, 5/6, it came back exact.)
        self.assertEqual(ex.lessons([ledger_row(end, 0.108 * WARM_SHARE + 1e-12)], end), {})
        # A longer measured dead time on this Mac lengthens the ramp it discounts.
        slow = {QWEN: 3000}
        self.assertEqual(ex.lessons([ledger_row(end, started=end - 5400)], end, dead=slow), {})
        # Pay and the ramp count from the switch command (leftAt), not from its end.
        row = ledger_row(end, started=end - ramp - ex.EARLY_EXIT_SECONDS + 60)
        self.assertEqual(ex.lessons([row], end), {})
        self.assertIn(QWEN, ex.lessons([dict(row, leftAt=row['startedAt'] - 120)], end))

    def test_lessons_are_against_the_current_home(self):
        end = NOW - 3600
        self.assertIn(QWEN, ex.lessons([ledger_row(end)], end, home=GEMMA))
        self.assertEqual(ex.lessons([ledger_row(end)], end, home=BIG), {})
        # Losses add up; the latest one describes the lesson; other models are untouched.
        two = ex.lessons([ledger_row(end - 86400), ledger_row(end), ledger_row(end, model=BIG, realized=0.2)], end)
        self.assertEqual(set(two), {QWEN})
        self.assertAlmostEqual(two[QWEN]['factor'], 2 * 2 ** (1 - 1 / 14))
        self.assertEqual((two[QWEN]['endedAt'], two[QWEN]['until']), (end, end + 14 * 86400))

    def test_the_evidence_view_names_each_lesson_in_plain_words(self):
        from datetime import datetime

        started = datetime(2026, 9, 28, 10, 0).timestamp()
        rows = [ledger_row(started + 3 * 3600, started=started)]
        now = started + 5 * 3600
        view = decide(state(), context(lessons=ex.lessons(rows, now)), now)['manager']['evidence']
        self.assertNotIn('trialDemandRatio', view)  # no trials since Oct 6
        (lesson,) = view['lessons']
        self.assertEqual(
            lesson['text'],
            '%s: tried Sep 28, paid less than %s; needs stronger evidence until Oct 12.' % (QWEN, GEMMA),
        )
        self.assertEqual(
            {k: lesson[k] for k in ('model', 'home', 'code', 'realizedUsdPerHour', 'homeUsdPerHour')},
            {'model': QWEN, 'home': GEMMA, 'code': 'faded', 'realizedUsdPerHour': 0.04, 'homeUsdPerHour': 0.108},
        )
        self.assertEqual((lesson['triedAt'], lesson['until']), (started, started + 3 * 3600 + 14 * 86400))
        early = [ledger_row(started + 3 * 3600, started=started, code='early-exit')]
        view = decide(state(), context(lessons=ex.lessons(early, now)), now)['manager']['evidence']
        self.assertIn('tried Sep 28, ended early, paying less than %s;' % GEMMA, view['lessons'][0]['text'])
        self.assertEqual(decide(state(), context(), now)['manager']['evidence']['lessons'], [])


def away(started, predicted=HOME_RATE * 2.4, **changes):
    excursion = {
        'target': QWEN,
        'from': GEMMA,
        'startedAt': started,
        'leftAt': started - 120,
        'predictedUsdPerHour': predicted,
        'reason': 'public data',
        'maxMinutes': 24 * 60,
        'evidence': {'homeUsdPerHour': HOME_RATE, 'homeNetworkUsdPerHour': 0.09},
        **changes,
    }
    return state(excursion=excursion)


def active(realized=0.19, ahead=(1.8,) * 6, network=True, low=0.1, high=None, ready=3600, missing=(),
           macs=None):  # fmt: skip
    """ExcursionData.active: pay per ready hour since the ramp (with its 90% upper bound), what
    home would have paid meanwhile, and the window's public pay for the way back (`ahead`: the
    model's ratio to home at each check, oldest first; None: no public data)."""
    series = window(list(ahead), missing=missing, macs=macs) if ahead is not None else {}
    return {
        'model': QWEN,
        'realizedUsdPerHour': realized,
        'realizedHigh': realized if high is None else high,
        'realizedSeconds': ready + 300,
        'readySeconds': ready,
        'network': network,
        'window': ex.window_evidence(series, QWEN, GEMMA, CELL, NOW, peers=1, strict=False),
        'home': {'usdPerHour': HOME_RATE, 'low': low, 'high': 0.117, 'basis': 'network-scaled'},
    }


class CollapseTests(unittest.TestCase):
    """The collapse exit (Strategy Lab's addendum, Oct 6 ~22:40): home at once, inside the 30-min
    dwell too, when the model paid under 0.5x home at 2 straight ten-minute checks; the 60-min way
    back stays. A dead model empties within ~20 minutes; a dip inside a long surge doesn't exit."""

    def end(self, s, act, now):
        return decide(s, context(current=QWEN, active=act), now)

    def test_the_constants_and_the_hold(self):
        self.assertEqual((ex.COLLAPSE_RATIO, ex.COLLAPSE_CHECKS), (0.5, 2))
        self.assertEqual(ex.HOLDS['collapsed'], ex.COOLDOWN_SECONDS)
        self.assertEqual(ex.COOLDOWN_SECONDS, 3600)

    def test_its_lanes_own_trips_are_not_its_business(self):
        for kind in ('rule', 'spike', 'starved-home', 'manual-trial'):
            with self.subTest(kind=kind):
                s = away(NOW - 3 * 3600, kind=kind)
                end = ex.end_check(s, s['manager']['excursion'], NOW, context(current=QWEN, active=active(ahead=[3.0] * 4 + [0.4, 0.3])))
                self.assertIsNone(end)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        self.store = OptimizerStore(self.h)
        self.store.identity('mac', 'p')
        self.ledger = ex.Ledger(self.h)
        self.o = type('O', (), {'network_evidence': None})()

    def credits(self, start, end, usd_per_hour):
        with self.h.lock:
            for i, at in enumerate(range(int(start), int(end), 60)):
                self.h.db.execute(
                    'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                    ('acct', int(at), 'p', at + 1, QWEN, round(usd_per_hour / 60 * 1e6), 10),
                )
            self.h.db.commit()

    def excursion(self, start, hours, realized, m, **changes):
        entry = {
            'target': QWEN,
            'from': GEMMA,
            'startedAt': start + 120,
            'leftAt': start,
            'endedAt': start + hours * 3600,
            'predictedUsdPerHour': 0.2,
            'endCode': 'faded',
            'endReason': 'public evidence faded',
            'homeUsdPerHour': HOME_RATE,
            'homeNetworkUsdPerHour': 0.09,
            **changes,
        }
        self.credits(start, start + hours * 3600, realized)
        return ex.book(self.o, self.ledger, entry, 'acct', 'mac')

    # Not in the credits: base periods lost by both switches (base rewards are left out on
    # both sides) and home's 5-minute ramp after the return.
    # R6: 1 measured base period per restart (excursions.EPOCHS_LOST), net of background.
    UNSEEN = 2 * 1.0 * 16 / 8640 + HOME_RATE * 5 / 60

    def test_booking_compares_realized_pay_with_the_home_counterfactual(self):
        r = self.excursion(NOW, 2, 0.19, {})
        self.assertAlmostEqual(r['realizedUsdPerHour'], 0.19, places=3)
        self.assertEqual(r['homeCounterfactualUsdPerHour'], HOME_RATE)
        self.assertEqual(r['counterfactualBasis'], 'trailing')
        self.assertAlmostEqual(r['unseenCostUsd'], self.UNSEEN)
        self.assertAlmostEqual(r['gainUsd'], (0.19 - HOME_RATE) * 2 - self.UNSEEN, places=3)
        self.assertAlmostEqual(r['predictedGainUsd'], (0.2 - HOME_RATE) * 2, places=4)
        s = self.ledger.summary('acct', 'mac', NOW + 3 * 3600)
        self.assertEqual(s['count'], 1)
        self.assertAlmostEqual(s['gainUsd'], r['gainUsd'])
        self.assertIn('+$0.151 against staying', ex.booked_text(r))  # R6: 1 period a restart
        # A move the user made ends it without a return trip: one switch's base periods only.
        r = self.excursion(NOW + 3 * 3600, 1, 0.19, {}, endCode='manual')
        self.assertAlmostEqual(r['unseenCostUsd'], 1.0 * 16 / 8640)  # R6: measured EPOCHS_LOST

    def test_counterfactual_follows_the_network_without_a_clamp_and_keeps_its_interval(self):
        # Saturday night to Sunday morning moved dedicated gemma 5.3x in Andrew's cell (gap-2);
        # the old 0.5-2x clamp would have said 2x.
        during = {'usd_per_h': 0.09 * 5.3, 'req_spread': 0.2, 'source': 'cell', 'dedicated_only': True}
        self.o.network_evidence = type('NE', (), {'estimate': lambda self, *a, **k: during})()
        r = self.excursion(
            NOW, 1, 0.19, {}, homeNetworkSpread=0.1, homeNetworkSource='cell', homeNetworkDedicated=True
        )
        self.assertEqual(r['counterfactualBasis'], 'network-scaled')
        self.assertAlmostEqual(r['homeCounterfactualUsdPerHour'], HOME_RATE * 5.3)
        spread = math.hypot(0.1, 0.2)
        self.assertAlmostEqual(r['homeCounterfactualLow'], HOME_RATE * 5.3 * math.exp(-spread))
        self.assertAlmostEqual(r['homeCounterfactualHigh'], HOME_RATE * 5.3 * math.exp(spread))
        saved = self.ledger.records('acct', 'mac', 0)[-1]
        self.assertAlmostEqual(saved['homeCounterfactualLow'], r['homeCounterfactualLow'])
        self.assertAlmostEqual(saved['homeCounterfactualHigh'], r['homeCounterfactualHigh'])
        # A different evidence level (mixed boxes now) is not comparable: trailing only.
        during.update(dedicated_only=False)
        r = self.excursion(
            NOW + 7200, 1, 0.19, {}, homeNetworkSpread=0.1, homeNetworkSource='cell', homeNetworkDedicated=True
        )
        self.assertEqual(
            (r['counterfactualBasis'], r['homeCounterfactualUsdPerHour']), ('trailing', HOME_RATE)
        )
        self.assertEqual(ex.counterfactual(None, {}, {}), None)

    def test_the_ledger_part_before_the_pay_epoch_is_scaled_like_the_minutes(self):
        """Credits are the old pay; read as they are they would outvote the rebased minutes and
        keep the home counterfactual at the old pay (a trip would then read as a loss)."""
        import demand_curves

        self.addCleanup(demand_curves.set_pay_epoch_source, None)
        data = ex.ExcursionData(type('O', (), {'h': self.h})())
        old = [NOW - 20 * 3600 + i * 60 for i in range(600)]
        new = [NOW - 5 * 3600 + i * 60 for i in range(120)]
        minutes = [{'at': at, 'seconds': 60, 'usd': 0.108 / 60} for at in old + new]
        with self.h.lock:
            for i, x in enumerate(minutes):
                self.h.db.execute(
                    'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                    ('acct', 60_000_000 + i, 'p', x['at'] + 1, GEMMA, round(x['usd'] * 1e6), 10),
                )
            self.h.db.commit()
        earned = {GEMMA: {'minutes': minutes}}
        plain = data.wall_rate('acct', 'mac', earned, GEMMA, '72h', NOW)
        demand_curves.set_pay_epoch_source(
            lambda: {'at': NOW - 8 * 3600, 'models': {GEMMA: 0.5}, 'default': None}
        )
        rebased = data.wall_rate('acct', 'mac', demand_curves.rebase_evidence(earned, NOW), GEMMA, '72h', NOW)
        self.assertAlmostEqual(rebased, 0.108 * (0.5 * 600 + 120) / 720, places=4)
        self.assertLess(rebased, 0.8 * plain)

    def test_home_counterfactual_in_the_ledger_is_per_clock_hour_like_realized_pay(self):
        # Home's own rate is per ready hour; the ledger's realized pay is every credit per clock
        # hour. Home's minutes around restarts and dark spells paid nothing: $0.108 per ready
        # hour is $0.099 per clock hour over its stints (the 4 h between them do not count).
        data = ex.ExcursionData(type('O', (), {'h': self.h})())
        span = [NOW - 20 * 3600 + i * 60 for i in range(600)]  # a 10-hour stint
        ready = [at for i, at in enumerate(span) if i % 10 != 5]  # 540 ready minutes
        minutes = [{'at': at, 'seconds': 60, 'usd': 0.108 / 60} for at in ready]
        minutes += [{'at': NOW - 5 * 3600 + i * 60, 'seconds': 60, 'usd': 0.108 / 60} for i in range(120)]
        with self.h.lock:
            for i, x in enumerate(minutes):
                self.h.db.execute(
                    'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                    ('acct', 50_000_000 + i, 'p', x['at'] + 1, GEMMA, round(x['usd'] * 1e6), 10),
                )
            self.h.db.commit()
        earned = {GEMMA: {'minutes': minutes}}
        wall = data.wall_rate('acct', 'mac', earned, GEMMA, '72h', NOW)
        self.assertAlmostEqual(wall, 0.108 * (540 + 120) / (600 + 120), places=4)
        self.assertIsNone(data.wall_rate('acct', 'mac', earned, GEMMA, 'saved', NOW))
        # Credits never below those of its ready minutes (a gap in the credit history).
        self.assertAlmostEqual(data.wall_rate('other', 'mac', earned, GEMMA, '72h', NOW), wall, places=4)
        r = self.excursion(NOW + 3600, 2, 0.19, {}, homeWallUsdPerHour=0.0972)
        self.assertEqual(r['homeCounterfactualUsdPerHour'], 0.0972)
        # R6: 1 measured base period per restart (excursions.EPOCHS_LOST); home's 5-minute ramp.
        self.assertAlmostEqual(r['gainUsd'], (0.19 - 0.0972) * 2 - (2 * 1.0 * 16 / 8640 + 0.0972 / 12), places=3)
        self.assertAlmostEqual(r['predictedGainUsd'], (0.2 - HOME_RATE) * 2, places=4)  # ready basis
        m = {}
        ex.finished(m, {'evidence': {'homeUsdPerHour': HOME_RATE, 'homeWallUsdPerHour': 0.0972}},
                    {'target': QWEN, 'startedAt': NOW, 'endedAt': NOW + 60}, NOW + 60)  # fmt: skip
        self.assertEqual(m['unbooked'][0]['homeWallUsdPerHour'], 0.0972)

    def test_ledger_rows_from_before_the_interval_columns_still_load(self):
        h = History(':memory:')
        self.addCleanup(h.close)
        with h.lock:
            h.db.execute(
                'CREATE TABLE manager_excursions(account TEXT,device TEXT,'
                'started_at REAL,ended_at REAL,model TEXT,home TEXT,predicted REAL,realized REAL,'
                'counterfactual REAL,gain REAL,predicted_gain REAL,end_code TEXT,end_reason TEXT,'
                'PRIMARY KEY(account,device,started_at))'
            )
            h.db.execute(
                'INSERT INTO manager_excursions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                ('acct', 'mac', 1.0, 2.0, QWEN, GEMMA, 0.2, 0.1, 0.108, -0.01, 0.1, 'faded', 'x'),
            )
            h.db.commit()
        rows = ex.Ledger(h).records('acct', 'mac', 0)
        self.assertEqual(
            (rows[0]['gainUsd'], rows[0]['homeCounterfactualLow'], rows[0]['homeCounterfactualHigh']),
            (-0.01, None, None),
        )
        self.assertIsNone(rows[0]['trial'])  # rows from before trials were recorded
        self.assertIsNone(rows[0]['leftAt'])

    def test_dead_times_come_from_this_macs_switch_history(self):
        self.store.identity('other-mac', 'q')
        data = ex.ExcursionData(type('O', (), {'h': self.h})())
        now = NOW

        def event(at, kind, model, device='mac'):
            self.store.event('acct', device, now - 86400 + at, kind, model, 'x')

        def paid(at, model, provider='p'):
            with self.h.lock:
                self.h.db.execute(
                    'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                    ('acct', int(at * 10) + len(provider), provider, now - 86400 + at, model, 90, 10),
                )
                self.h.db.commit()

        def switch(command, ready, first, model):
            event(command, 'switching', model)
            event(ready, 'switched', model)
            if first:
                paid(first, model)

        switch(1000, 1072, 1115, GEMMA)  # 115 s
        switch(5000, 5080, 5179, QWEN)  # 179 s
        switch(9000, 9070, 9100, GEMMA)  # 100 s
        paid(9010, GEMMA, provider='q')  # another Mac on the account: not this Mac's job
        switch(12000, 12080, None, QWEN)  # not paid before the next command: >= 1000 s
        switch(13000, 13070, 13200, GEMMA)  # 200 s
        # A restart of the model already serving: its drain tail is no first paid job.
        switch(13500, 13560, 13505, GEMMA)
        # A deferred switch leaves gemma serving, so this is a restart too.
        event(14000, 'switching', QWEN)
        event(14005, 'switch-deferred', QWEN)
        switch(14500, 14560, 14520, GEMMA)
        # A failed switch is no dead time; what serves after it is unknown.
        event(16000, 'switching', BIG)
        event(16200, 'failed', BIG)
        switch(17000, 17070, 17130, GEMMA)  # 130 s
        switch(20000, 20080, 20250, QWEN)  # 250 s
        switch(22000, 22070, 22110, GEMMA)  # 110 s
        switch(30000, 30080, None, QWEN)  # open and not paid yet: not counted
        # Another Mac's switches and anything older than 30 days do not count.
        event(24000, 'switching', 'gpt-oss-20b', device='other')
        event(24070, 'switched', 'gpt-oss-20b', device='other')
        self.store.event('acct', 'mac', now - 31 * 86400, 'switching', 'gpt-oss-20b', 'x')
        self.store.event('acct', 'mac', now - 31 * 86400 + 60, 'switched', 'gpt-oss-20b', 'x')
        dead = data.dead_seconds('acct', 'mac', now)
        self.assertEqual(dead, {GEMMA: 115, QWEN: 250})  # medians of 5 and of 3
        # Cached for an hour; then the open episode counts once paid.
        paid(30500, QWEN)
        self.assertEqual(data.dead_seconds('acct', 'mac', now + 60), dead)
        self.assertEqual(data.dead_seconds('acct', 'mac', now + 3601)[QWEN], (250 + 500) / 2)

    def test_pay_is_judged_after_the_models_ramp_against_what_home_would_have_paid(self):
        left = NOW - 5400
        excursion = {'target': QWEN, 'leftAt': left, 'startedAt': left + 80}
        # Nothing for the first 10 minutes (dead time and ramp), then $0.24/h.
        minutes = [
            {'at': left + i * 60, 'seconds': 60, 'usd': 0.0 if i < 10 else 0.24 / 60}
            for i in range(90)
        ]
        earned = {QWEN: {'minutes': minutes}}
        before = {'usdPerHour': 0.09, 'spread': 0.1, 'source': 'cell', 'dedicated': True}
        ramp = ex.ramp_seconds(QWEN, {QWEN: 300})  # 5 + 5 min (R6; was 5 + 25)
        judge = ex.ExcursionData.active
        a = judge(None, earned, excursion, QWEN, GEMMA, 'M5 Pro|48', NOW, ramp, 0.108, before)
        self.assertEqual(a['rampSeconds'], 600)
        # Per ready hour, like home's trailing rate: 78 settled ready minutes at $0.24/h.
        self.assertEqual((a['readySeconds'], a['realizedSeconds']), (78 * 60, 5400 - 120 - 600))
        self.assertAlmostEqual(a['realizedUsdPerHour'], 0.24)
        self.assertAlmostEqual(a['realizedHigh'], 0.24)  # steady 20-minute blocks
        # Without network evidence, home's counterfactual is its trailing rate, x/÷ 2.
        self.assertEqual(
            a['home'], {'usdPerHour': 0.108, 'low': 0.054, 'high': 0.216, 'basis': 'trailing'}
        )
        # With it, home's network rate doubled since leaving: the bar doubles, with an interval.
        level = {'source': 'cell', 'dedicated_only': True}
        ne = type(
            'NE',
            (),
            {
                'relative': lambda self, *a, **k: {'ratio': 2.5, **level},
                'estimate': lambda self, *a, **k: {'usd_per_h': 0.18, 'req_spread': 0.1, **level},
            },
        )()
        a = judge(ne, earned, excursion, QWEN, GEMMA, 'M5 Pro|48', NOW, ramp, 0.108, before)
        self.assertAlmostEqual(a['home']['usdPerHour'], 0.216)
        self.assertAlmostEqual(a['home']['low'], 0.216 * math.exp(-math.hypot(0.1, 0.1)))
        # The way back reads the window's public checks (any number of peers); none read: none.
        self.assertEqual((a['network'], a['window']['source'], a['window']['checks']), (False, 'none', []))
        a = judge(ne, earned, excursion, QWEN, GEMMA, CELL, NOW, ramp, 0.108, before,
                  series=window([2.5] * 6, macs={QWEN: 2}))  # fmt: skip
        self.assertEqual((a['network'], a['window']['source'], len(a['window']['checks'])), (True, 'cell', 6))
        self.assertAlmostEqual(a['window']['ratio'], 2.5)
        # Under 10 judged minutes there is no figure yet (8 here: ramp, then 8 min, then settling).
        short = judge(
            None, earned, excursion, QWEN, GEMMA, 'M5 Pro|48', left + 1200, ramp, 0.108, before
        )
        self.assertIsNone(short['realizedUsdPerHour'])

    def test_policy_key_defaults_on_and_accepts_only_zero_or_one(self):
        self.assertEqual(policy()['managerExcursions'], 1)
        saved = policy()
        saved.pop('managerExcursions')  # a revision-3 policy saved before this key existed
        self.assertEqual(policy(saved)['managerExcursions'], 1)
        self.assertEqual(policy({'managerExcursions': 0})['managerExcursions'], 0)
        for bad in (2, True, 'on', 0.5, None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                policy({'managerExcursions': bad})


class HomeBaseTests(unittest.TestCase):
    """Home's network rate is a base only over the own home rate's window and when firm; the
    prediction cannot exceed the candidate's network $/h over that base."""

    def test_home_network_base_is_read_over_the_window_of_the_own_home_rate(self):
        h = History(':memory:')
        self.addCleanup(h.close)
        OptimizerStore(h).identity('mac', 'p')
        calls = []
        point = {'usd_per_h': 0.09, 'req_spread': 0.3, 'requests': 500, 'source': 'cell',
                 'dedicated_only': True, 'providers': 8}  # fmt: skip

        class NE:
            lock = threading.Lock()
            last_window = None

            def own_cell(self):
                return 'M5 Pro|48'

            def estimate(self, model, cell=None, hours=2, now=None, basis=None):
                calls.append((model, hours))
                return point

            def relative(self, *a, **k):
                return {'estimate': point, 'home_estimate': point}

        o = type('O', (), {})()
        o.h, o.network_evidence = h, NE()
        o.environment_reason = Mock(return_value=None)
        o.demand_auto = Mock()
        data = ex.ExcursionData(o)
        live = {'account': 'acct', 'device': 'mac', 'hardware': {'memoryTotalGB': 48}}
        rows = [{'id': GEMMA, 'available': True}]
        cases = (
            ('72h', tm.minutes(0.108, 10, NOW), 72),
            ('14d', tm.minutes(0.108, 10, NOW - 5 * 86400), 14 * 24),
            ('saved', [], None),
        )
        for basis, minutes, hours in cases:
            with self.subTest(basis):
                calls.clear()
                data.invalidate()
                o.demand_auto.evidence = Mock(return_value=({GEMMA: {'minutes': minutes}}, {}))
                home = {'model': GEMMA, 'usdPerHour': 0.1}
                x = data.context({'manager': {}}, live, {}, rows, home, GEMMA, NOW)
                self.assertEqual(x['homeBasis'], basis)
                if hours:
                    self.assertEqual(calls, [(GEMMA, hours)])
                    self.assertEqual(x['homeNetwork']['requests'], 500)
                else:  # no window: no base, so no excursion (evaluate: 'no evidence')
                    self.assertEqual((calls, x['homeNetwork']), ([], {}))

    def test_a_thin_home_base_arms_nothing_and_scales_nothing(self):
        # Review case: six dedicated gemma boxes at 0.4 req/h (a near-silent night), six
        # candidate boxes at 40 req/h. The proposal said "about $36.92/h vs $0.106/h".
        h = History(':memory:')
        self.addCleanup(h.close)
        ne = NetworkEvidence(h, lambda: set(), lambda: {'chip': 'Apple M5 Pro', 'memoryTotalGB': 48})
        ne.set_pricing(
            {**PRICING, 'prices': PRICING['prices'] + [{'model': QWEN, 'input_price': 150000, 'output_price': 700000}]}
        )
        hour, cell = int(NOW // 3600) * 3600, 'M5 Pro|48'
        rows = []
        for hr in (hour - 7200, hour - 3600, hour):
            rows.append((hr, cell, GEMMA, 1, 6, 12, 72, 0.0, 0.4, 2.0, 0.97, None, 220))
            rows.append((hr, cell, QWEN, 1, 6, 12, 72, 38.0, 40.0, 12.0, 0.0, None, 500))
            rows.append((hr, '*', '*', 0, 1000, 12, 12, 3e5, 3e5, 1e4, 0.0, 2557, 400))
        with h.lock:
            h.db.executemany('INSERT INTO network_cell_rates VALUES(%s)' % ','.join('?' * 13), rows)
            h.db.commit()
        base = ne.estimate(GEMMA, cell, hours=72, now=NOW, basis='list')
        self.assertLess(base['requests'], ex.MIN_BASE_REQUESTS)
        self.assertGreater(base['req_spread'], ex.MAX_BASE_SPREAD)
        # The window says 100x home at every check (a near-silent home): no firm base, no move.
        candidate = evidence(ratio=100.0)
        network = {**ex.network_point(base), 'providers': base['providers']}
        for home_network in (network, {**network, 'spread': 0.3, 'requests': 5}):
            with self.subTest(base=home_network['spread']):
                d = decide(state(), context(candidates=[candidate], homeNetwork=home_network), NOW)
                self.assertIsNone(d['target'])
                self.assertEqual(rows_by_model(d)[QWEN]['why'], 'no evidence')
        # Nor does a thin base scale home's counterfactual: the trailing rate, x/÷ 2.
        before = {'usdPerHour': 0.0004, 'spread': 0.9, 'requests': 5, 'source': 'cell', 'dedicated': True}
        during = {'usdPerHour': 0.012, 'spread': 0.3, 'requests': 400, 'source': 'cell', 'dedicated': True}
        cf = ex.counterfactual(0.106, before, during)
        self.assertEqual((cf['basis'], cf['usdPerHour']), ('trailing', 0.106))
        self.assertAlmostEqual(cf['low'], 0.053)
        cf = ex.counterfactual(0.106, {**before, 'requests': 50, 'spread': 1.0}, during)
        self.assertEqual(cf['basis'], 'trailing')  # a 100% error is no base
        cf = ex.counterfactual(0.106, {**before, 'requests': 50, 'spread': 0.5}, during)
        self.assertEqual(cf['basis'], 'network-scaled')
        self.assertAlmostEqual(cf['usdPerHour'], 0.106 * 30)


class ReviewRuleTests(unittest.TestCase):

    def test_realized_pay_bound_comes_from_its_block_rates(self):
        # An hour after the ramp: $0.30/h, then nothing for 40 minutes. The mean is $0.10/h but
        # 20-minute blocks that uneven leave its 90% upper bound at ~$0.29/h.
        minutes = [{'at': NOW + i * 60, 'seconds': 60, 'usd': (0.30 if i < 20 else 0.0) / 60} for i in range(60)]
        high = ex.realized_high(minutes, 0.10)
        self.assertAlmostEqual(high, 0.10 + 1.886 * statistics.stdev([0.3, 0, 0]) / math.sqrt(3))
        self.assertIsNone(ex.realized_high(minutes[:39], 0.10))  # fewer than two blocks


def fresh_decision(test):
    from optimizer import Optimizer

    test.o.demand_auto.evaluate = Mock(side_effect=test.legacy)
    return Optimizer.demand_decision(test.o, test.now)


def cells10m(h, buckets, cell=CELL):
    """Public ten-minute buckets stored as network_cells10m stores them: {at: {model: (Macs, $ per
    Mac-hour)}}, dedicated Macs of `cell` with the model loaded (no prompt tokens: the output
    tokens carry the pay at OUT_PRICE). A key (cell, model, dedicated) sets the row's cell and
    box type; a bucket with seconds None ({'seconds': None} in it) has no counter window."""
    network_cells10m.NetworkCells10m(h)  # its table
    hours = {}
    for at, pay in buckets.items():
        pay = dict(pay)
        seconds = pay.pop('seconds', 600)
        keys = {k: k if isinstance(k, tuple) else (cell, k, 1) for k in pay}
        cells = [
            [*keys[k][:2], keys[k][2], 20 * n, n, 0, 0, n, 10 * n, 0, 10, 10, usd * n * 600 / 3600 * 1e12 / OUT_PRICE, 0, 0, 0, 0]
            for k, (n, usd) in pay.items()
        ]  # fmt: skip
        hours.setdefault(at // 3600 * 3600, {})[at] = {
            'at': at, 'polls': 10, 'seconds': seconds, 'providers': 500, 'utilization': None,
            'warm_utilization': None, 'capacity_tps': None, 'active': None, 'queued': None,
            'bottleneck': None, 'requests': 1000, 'prompt_tokens': 0, 'completion_tokens': 0,
            'cells': cells, 'models': [[m, 20, 0, OUT_PRICE, None] for m in {keys[k][1] for k in pay}],
        }  # fmt: skip
    with h.lock:
        for hour, found in hours.items():
            h.db.execute(
                'INSERT OR REPLACE INTO network_cell_10m(hour,buckets,data) VALUES(?,?,?)',
                (hour, len(found), network_cells10m.encode(found)),
            )
        h.db.commit()


class ReplayTests(tm.Harness):
    """Andrew's M5 Pro 48 GB on gemma (~$0.108 per ready hour), through the real decision,
    confirmation and switch path. Public ten-minute data (network_cells10m) shows 8 other Macs
    like his earning 4.5x gemma on qwen3.5-35b for hours, then the regime ends. Expected: no move
    after 50 minutes ahead, one move once the sixth check is in (and the 5-minute confirmation),
    pay tracked against what home would have paid, a return home once gemma has paid as much
    over a whole hour again, a ledger row, and no second excursion."""

    CELL = CELL
    REGIME = 4.5
    MACS = 8  # other Macs like this one on qwen: joining dilutes it by 8/9

    def setUp(self):
        super().setUp()
        self.o.local = [
            {'id': m, 'estimated_memory_gb': gb, 'size_bytes': 1, 'template_render_ok': True}
            for m, gb in ((GEMMA, 15.6), (QWEN, 20.9))
        ]
        self.o.catalog = [{'id': m, 'active': True, 'min_ram_gb': 36} for m in (GEMMA, QWEN)]
        self.o.read_options.return_value = (GEMMA, tm.OPTIONS, {})
        self.o.raw.update(
            advertised_models=[GEMMA],
            current_model=GEMMA,
            warm_models=[GEMMA],
            version='0.9.10',
            lifecycle={'outcome': 'serving', 'remaining': 0},
            capacity={'total_memory_gb': 48, 'gpu_memory_active_gb': 17, 'gpu_memory_cache_gb': 0},
            stats={'requests_served': 7946, 'tokens_generated': 900000},
        )
        self.o.live['provider'].update(model=GEMMA, memoryGB=17)
        self.o.live['hardware'].update(memoryTotalGB=48, memoryAvailableGB=24)
        self.o.state.update(expectedModel=GEMMA, models=[GEMMA, QWEN], lastSwitchAt=self.now - 86400)
        self.o.state['manager'] = {
            'home': {'model': GEMMA, 'source': 'history', 'at': self.now - 90000}
        }
        self.o.read_state.return_value = copy.deepcopy(self.o.raw)
        self.o.warmup = {
            'session': session_key(self.o.raw),
            'model': GEMMA,
            'status': 'ready',
            'verifiedAt': self.now - 1,
        }
        self.o.verify_local_target = Mock()
        self.o.tracking = Mock(return_value={'counting': True})
        del self.o.tick_demand  # the real demand tick, confirmation and switch path
        self.commands = []
        self.o.command = Mock(side_effect=self.started)
        # The Manager's change of models is `darkbloom switch` on this provider (1.64): the replay
        # records the move the same way.
        self.o.command_switch = Mock(
            side_effect=lambda models, options, environment, note, target=None: self.started(
                note, options, environment
            )
        )
        self.o.verify_started = Mock(side_effect=self.verified)
        self.o.demand_auto.evaluate = Mock(side_effect=self.legacy)
        self.o.demand_auto.evidence = Mock(side_effect=self.earned)
        # Public evidence: hourly aggregates for this cell, as network_evidence writes them.
        self.ne = NetworkEvidence(
            self.h, lambda: {'p'}, lambda: {'chip': 'Apple M5 Pro', 'memoryTotalGB': 48.0}
        )
        self.ne.set_pricing(
            {
                **PRICING,
                'prices': PRICING['prices']
                + [{'model': QWEN, 'input_price': 42000, 'output_price': 220000}],
            }
        )
        self.o.network_evidence = self.ne
        self.o.store.identity(self.live['device'], 'p')
        self.h.cache('account', 'acct')
        with self.h.lock:  # yesterday's gemma jobs at list x the network's tokens (106 micro-USD)
            self.h.db.executemany(
                'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                [('acct', 20_000_000 + i, 'p', self.now - 86400, GEMMA, 106, 10) for i in range(60)],
            )
            self.h.db.commit()
        self.hour0 = int(self.now // 3600) * 3600
        # Home's network base (network_evidence, hourly) for the cap and the ledger.
        for hour in range(self.hour0 - 80 * 3600, self.hour0 + 9 * 3600, 3600):
            self.put(hour, GEMMA, 300.0, providers=8)
            self.put(hour, '*', 100000.0, providers=500, dedicated=0, prompt=2000.0)
        # Gemma's public pay per Mac-hour in the ten-minute data is that same base: no cap binds.
        self.base = self.ne.estimate(GEMMA, self.CELL, hours=72, now=self.now, basis='list')['usd_per_h']
        self.slot0 = int(self.now // 600) * 600  # the bucket open now
        # Ahead from five checks before now: 50 minutes when the replay starts.
        self.regime_starts = self.slot0 - 5 * 600
        self.regime_ends = self.slot0 + 3 * 3600
        self.regime(self.REGIME)

    def regime(self, ratio):
        buckets = {}
        for at in range(self.slot0 - 4 * 3600, self.slot0 + 9 * 3600, 600):
            during = self.regime_starts <= at < self.regime_ends
            buckets[at] = {GEMMA: (9, self.base), QWEN: (self.MACS, self.base * (ratio if during else 0.9))}
        cells10m(self.h, buckets, self.CELL)

    def put(self, hour, model, mean, providers, dedicated=1, prompt=None):
        cell = '*' if model == '*' else self.CELL
        with self.h.lock:
            self.h.db.execute(
                'INSERT OR REPLACE INTO network_cell_rates VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (hour, cell, model, dedicated, providers, 12, providers * 12, mean, mean, 20.0, 0.0, prompt, 100.0),
            )
            self.h.db.commit()

    def legacy(self, account, device, rows, current, raw, rules, now, *args, **kwargs):
        d = base_view()
        d.update(at=now, currentModel=current, policy=rules, target=None, kind=None)
        return d

    def earned(self, account, device, models, now):
        """Gemma's 72 h at $0.108 per ready hour, and qwen at $0.19 while it serves."""
        out = {GEMMA: {'minutes': tm.minutes(0.108, 72, self.now), 'seconds': 72 * 3600}}
        start = self.qwen_since
        if start is not None:
            count = int((min(now, self.qwen_until or now) - start) // 60)
            out[QWEN] = {
                'minutes': [
                    {'at': start + i * 60, 'seconds': 60, 'usd': self.qwen_rate / 60}
                    for i in range(count)
                ],
                'seconds': count * 60,
            }
        return out, {}

    qwen_since = qwen_until = None
    qwen_rate = 0.19

    def started(self, target, options, environment):
        self.commands.append((target, self.o.state.get('pending', {}).get('at')))
        self.o.read_options.return_value = (target, tm.OPTIONS, {})
        self.o.raw.update(
            advertised_models=[target],
            current_model=target,
            warm_models=[],
            started_at=self.o.raw['written_at'] - 1,
            pid=self.o.raw['pid'] + 1,
            stats={'requests_served': 0, 'tokens_generated': 0},
        )
        self.o.live['provider']['model'] = target
        self.o.identity_session = (self.o.raw['started_at'], self.o.raw['pid'])

    def verified(self, target, *args, **kwargs):
        self.o.raw['warm_models'] = [target]
        self.o.raw['stats'] = {'requests_served': 5, 'tokens_generated': 500}
        self.o.read_state.return_value = copy.deepcopy(self.o.raw)
        self.o.warmup = {
            'session': session_key(self.o.raw),
            'model': target,
            'status': 'ready',
            'verifiedAt': self.o.raw['written_at'],
        }
        return True

    def credits(self, start, end, usd_per_hour):
        with self.h.lock:
            for i, at in enumerate(range(int(start), int(end), 60)):
                self.h.db.execute(
                    'INSERT OR REPLACE INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                    ('acct', 10_000_000 + i, 'p', at + 1, QWEN, round(usd_per_hour / 60 * 1e6), 10),
                )
            self.h.db.commit()

    def run_for(self, hours, pay=0.19):
        """Tick every minute; returns when the Mac armed, left and came back."""
        seen = {}
        for offset in range(0, int(hours * 3600), 60):
            now = self.at(offset)
            m = self.o.state['manager']
            view = (self.o.last_demand_decision or {}).get('manager') or {}
            if view.get('arming') and 'armed' not in seen:
                seen['armed'] = (now, view['arming']['checks'])
            if m.get('excursion') and 'left' not in seen:
                seen['left'] = now
                self.qwen_since = m['excursion']['startedAt']
            if m.get('excursion') and now - m['excursion']['startedAt'] >= 5400:
                seen.setdefault('realized', (view.get('excursion') or {}).get('realizedUsdPerHour'))
            if 'left' in seen and not m.get('excursion') and 'back' not in seen:
                seen['back'] = now
                self.qwen_until = m['lastExcursion']['endedAt']
                self.credits(m['lastExcursion']['leftAt'], self.qwen_until, pay)
        return seen

    def test_a_1_4x_regime_does_not_arm(self):
        self.regime(1.4)  # 1.4 x 8/9 = 1.24x home after joining
        view = fresh_decision(self)['manager']
        row = {r['model']: r for r in view['evidence']['rows']}[QWEN]
        self.assertAlmostEqual(row['ratio'], 1.4 * 5 / 6 + 0.9 / 6, places=3)
        self.assertEqual(row['why'], 'under 1.5× what runs')
        self.assertIsNone(view['arming'])
        self.run_for(2.5)
        self.assertEqual(self.commands, [])

    def test_four_other_macs_like_this_one_do_not_arm(self):
        self.MACS = 4
        self.regime(self.REGIME)
        row = {r['model']: r for r in fresh_decision(self)['manager']['evidence']['rows']}[QWEN]
        self.assertEqual((row['why'], row['source']), ('no evidence', 'none'))
        self.run_for(2.5)
        self.assertEqual(self.commands, [])

    def policy_request(self, changes):
        self.at(0)
        return {
            'action': 'update-policy',
            'expectedControl': self.o.control_version(),
            'demandPolicy': changes,
        }


class ControlEndpointTests(tm.Harness):
    """The 3-second control poll: manager summary, pin release and bound warm-up."""

    def setUp(self):
        super().setUp()
        self.provider_status = 'running'
        self.o.provider_control.inspect = Mock(side_effect=self.provider)
        self.control = self.o.automatic_control

    def provider(self):
        model, options, environment = self.o.read_options()
        return {
            'status': self.provider_status,
            'version': '0.9.10',
            'model': model,
            'options': options,
            'environment': environment,
            'raw': copy.deepcopy(self.o.raw),
            'disabled': False,
        }

    def project(self):
        return self.control.projection(self.now)

    def decision(self, at=None, **view):
        self.o.last_demand_decision = {
            'at': self.now if at is None else at,
            'currentModel': 'a',
            'manager': {'action': 'hold', 'reason': 'Holding home model a.', **view},
        }

    def test_summary_carries_what_the_manager_card_needs(self):
        arming = {'model': 'b', 'checks': 1, 'needed': 2, 'checkSeconds': 3600, 'neededSeconds': 3600, 'since': self.now - 60, 'ratio': 1.9}
        self.decision(arming=arming)
        summary = self.project()['manager']
        self.assertEqual(
            summary,
            {
                'at': self.now,
                'active': True,
                'home': 'a',
                'homeSource': 'history',
                'homeNotice': None,
                'pinned': False,
                'pick': None,
                'action': 'hold',
                'reason': 'Holding home model a.',
                'watchdog': None,
                'recovery': None,
                'excursion': None,
                'explore': {'on': True, 'nextAt': None, 'trial': None},
                'arming': {k: v for k, v in arming.items() if k != 'ratio'},
            },
        )
        self.assertEqual(self.control.snapshot()['manager'], summary)
        # A decision more than a minute old says nothing about now.
        self.decision(at=self.now - 120, arming=arming)
        summary = self.project()['manager']
        self.assertEqual((summary['action'], summary['reason'], summary['arming']), (None, None, None))

    def test_summary_reports_the_excursion_with_running_pay_recovery_and_watchdog(self):
        m = self.o.state['manager']
        m['excursion'] = {'target': 'b', 'from': 'a', 'startedAt': self.now - 4000, 'predictedUsdPerHour': 0.2}
        m['recovery'] = {'failedTarget': 'c', 'previous': 'a', 'at': self.now - 30, 'attempts': 0, 'interrupted': True}
        self.decision(excursion={'target': 'b', 'realizedUsdPerHour': 0.17}, action='excursion')
        summary = self.project()['manager']
        self.assertEqual(
            summary['excursion'],
            {'target': 'b', 'startedAt': self.now - 4000, 'predictedUsdPerHour': 0.2, 'realizedUsdPerHour': 0.17, 'endReason': None},
        )
        self.assertEqual(summary['recovery'], {'failedTarget': 'c', 'previous': 'a', 'at': self.now - 30, 'attempts': 0})
        self.o.manager.dark_since = self.now - 700
        self.o.manager.dark_text = 'a has not been ready since 1:00 PM'
        summary = self.project()['manager']
        self.assertEqual(summary['watchdog'], {'darkSince': self.now - 700, 'reason': 'a has not been ready since 1:00 PM'})
        self.assertEqual((summary['action'], summary['reason']), ('recover', 'a has not been ready since 1:00 PM'))

    def test_warm_up_is_shown_only_for_the_serving_model_and_session(self):
        self.assertEqual(self.project()['warmup'], {'status': 'ready'})
        # Another session's or model's result is never shown. Darkbloom's own reading stands in
        # (optimizer_control.outside_warmup; B57, Oct 8): warm and online reads ready, marked
        # passive, and with the model unloaded it waits for Darkbloom, never an old 'ready'.
        passive = {
            'status': 'ready',
            'detail': 'Loaded · Darkbloom reports the model warm.',
            'passive': True,
        }
        loading = {'status': 'waiting', 'detail': 'Waiting for Darkbloom to load the model.'}
        warm = copy.deepcopy(self.o.warmup)
        loaded = copy.deepcopy(self.o.raw['warm_models'])
        self.o.warmup = {**warm, 'session': 'an-older-session'}
        self.assertEqual(self.project()['warmup'], passive)
        self.o.warmup = {**warm, 'model': 'b'}
        self.assertEqual(self.project()['warmup'], passive)
        self.o.raw['warm_models'] = []
        self.assertEqual(self.project()['warmup'], loading)
        self.o.raw['warm_models'] = loaded
        self.o.warmup = warm
        self.o.raw['warm_models'] = []  # unloaded after warm-up
        self.assertEqual(self.project()['warmup']['status'], 'cold')
        self.provider_status = 'stopped'
        self.assertEqual(self.project()['warmup'], {})

    def release(self, **changes):
        view = self.control.snapshot()
        data = {'action': 'release-pin', 'requestId': str(uuid.uuid4()), 'expectedControl': view['controlVersion'], **changes}
        return data, self.control.action(data)

    def test_a_decision_from_before_the_release_does_not_bring_the_pick_back(self):
        # Oct 29 23:33 CT: the release from the phone was accepted, yet the pick held all night.
        self.o.state['manager']['home'] = manager.chosen_home('b', self.now - 600)
        self.o.raw.update(advertised_models=['b'])
        legacy = base_view()
        legacy['currentModel'] = 'b'
        self.o.demand_auto.evaluate = Mock(return_value=legacy)
        d = Optimizer.demand_decision(self.o, self.now)  # the tick under way read the pick
        self.assertEqual((d['manager']['home'] or {}).get('source'), manager.CHOSEN_SOURCE)
        self.project()
        self.release()
        self.assertNotIn('home', self.o.state['manager'])
        self.o.manager.remember(d, self.now)  # ... and finishes after the release
        self.assertFalse(manager.held_home(self.o.state['manager'].get('home')))

    def test_release_pin_returns_control_of_the_home_to_the_manager(self):
        self.o.state['manager']['home'] = manager.pin('b', self.now - 600)
        self.project()
        self.assertTrue(self.control.snapshot()['manager']['pinned'])
        with self.assertRaisesRegex(ValueError, 'status changed'):
            self.release(expectedControl='stale')
        data, result = self.release()
        self.assertNotIn('home', self.o.state['manager'])
        self.assertEqual(self.o.state['mode'], 'demand')
        self.assertEqual(result['lastRequestId'], data['requestId'])
        self.assertFalse(result['manager']['pinned'])
        self.assertIn('Your pick b is released', self.events('manager')[-1])
        self.assertEqual(self.control.action(data)['lastRequestId'], data['requestId'])  # a retry
        with self.assertRaisesRegex(ValueError, 'already used'):
            self.control.action({**data, 'expectedControl': 'other'})
        self.project()
        with self.assertRaisesRegex(ValueError, 'No model is your pick'):
            self.release()
        with self.assertRaisesRegex(ValueError, 'only a request ID'):
            self.release(models=['a'])
        # Released, the Manager runs Recommended, which starts from what serves: nothing moves
        # at once, whatever b's own history says (the home ladder went in 1.66).
        legacy = base_view()
        legacy['currentModel'] = 'b'
        self.o.demand_auto.evaluate = Mock(return_value=legacy)
        self.o.demand_auto.evidence = Mock(
            return_value=({'a': {'minutes': tm.minutes(0.108, 96, self.now)}, 'b': {'minutes': tm.minutes(0.02, 96, self.now)}}, {})
        )
        self.o.raw.update(advertised_models=['b'])
        d = Optimizer.demand_decision(self.o, self.now)
        self.assertIsNone(d['target'])
        self.assertEqual(d['manager']['home']['model'], 'b')

    def test_release_needs_the_manager_on_and_no_change_in_flight(self):
        self.o.state['manager']['home'] = manager.pin('b', self.now - 600)
        self.o.state['manager']['resume'] = {'id': 'x', 'model': 'b'}
        self.project()
        with self.assertRaisesRegex(ValueError, 'Wait for the current model change'):
            self.release()
        self.o.state['manager'].pop('resume')
        self.o.state['mode'] = 'observe'
        self.project()
        with self.assertRaisesRegex(ValueError, 'Turn the manager on'):
            self.release()
        self.assertEqual(self.o.state['manager']['home']['source'], 'manual')

    def test_a_change_in_flight_is_a_busy_refusal_even_with_an_older_control_version(self):
        # B26: the Manager's switch also changes the control version, so Release or Keep sent
        # from the last reading said "The control status changed" (reported as a problem).
        self.o.state['manager']['home'] = manager.pin('b', self.now - 600)
        self.project()
        view = self.control.snapshot()
        self.o.state['pending'] = {'kind': 'demand', 'model': 'a', 'previous': 'b', 'at': self.now}
        data = {
            'action': 'release-pin',
            'requestId': str(uuid.uuid4()),
            'expectedControl': view['controlVersion'],
        }
        with self.assertRaises(manager.Busy) as refused:
            self.control.action({**data, 'expectedControl': 'an-older-version'})
        self.assertEqual(refused.exception.code, 'busy')
        self.assertEqual(
            str(refused.exception),
            'Wait for the current model change to finish, then release the pin.',
        )
        self.o.state.pop('pending')
        # A pick made under the manager is in the summary until it lands (the page shows the pin).
        self.o.state['manager']['resume'] = {'id': 'x', 'model': 'a'}
        self.o.state['mode'] = 'observe'
        self.assertEqual(self.project()['manager']['pick'], 'a')
        self.o.state['manager'].pop('resume')
        self.assertIsNone(self.project()['manager']['pick'])


if __name__ == '__main__':
    unittest.main()
