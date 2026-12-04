"""Switch rules (beta 52, switch_rules.py): your own points for leaving home and coming back.

- Settings: a save is checked against the page's choices; a saved copy from another build is
  repaired (with a notice), never a reason to turn automatic control off.
- Arming: two 5-minute windows at or over the switch point arm a 10-minute hold, one doesn't; a
  20-minute hold needs four; stale or thin readings never arm.
- Too big for this Mac (model_fit): a 24 GB Mac never arms gpt-oss-20b and the page lists it as
  unavailable in the model controls' words, keeping its rule; never for a model this Mac holds,
  serves or has served.
- Every block reason, the rules' pauses (Manual, Autopilot, a Darkbloom list, a pin, a trial),
  lane order in "Manager + my rules" (evidence -> rules -> starved) and "Only my rules"
  (the Manager's lanes never propose, home frozen, the way home still works).
- Exits: back below only from 10 minutes after warm; the evidence lane's fade and pay exit never
  end a rule trip (the pay exit is recorded); the 24-hour cap; the rule turned off; re-arm holds.
- Bookkeeping: kind 'rule' in the ledger, outside the kill switch, lessons and the lanes' 3 a day,
  inside maxSwitchesPerDay; switch_cost_parts sums to switch_cost (and the shared
  switch_rules_cost_fixture.json the page tests against is current).
- No switch rules saved: every Manager decision is what it was (and rules all off decide the
  same); the confirmation scope is unchanged.
- The API (Mac and the owner's phone): headers, Origin, size, 409 on a stale revision, the setup
  preview; the week series; Go back now (end-excursion, end-trial as its alias).
- A replay of Sep 29 (spike_sep29_fixture.json) with a rule on Qwen3.8, and a fake-Darkbloom
  journey: rule -> switch -> paid work -> back below -> home, one test request per start.

Test data only: in-memory or temporary histories and the fake Darkbloom; nothing reads the
installed app's data or runs a real Darkbloom command.
"""

import copy
import json
import pathlib
import sys
import threading
import unittest
import urllib.error
import uuid
from types import SimpleNamespace
from unittest import mock

import excursions as ex
import first_request
import manager
import pay_calibration
import switch_rules as sr
import test_manager_excursions as tx
import test_capacity_feed as tsx
from demand_confirmation import scope as confirmation_scope
from demand_optimizer import policy
from history import History
from model_combinations import selection_key
from optimizer_store import OptimizerStore
from test_fixtures_demand import NOW

GEMMA = tx.GEMMA
Q38 = tsx.Q38
QWEN = tx.QWEN
MINUTE = 60
COST_FIXTURE = pathlib.Path(__file__).with_name('switch_rules_cost_fixture.json')


def rule(at=1.0, back=0.5, hold=10, allowed=True):
    return {'allowed': allowed, 'switchAt': at, 'backBelow': back, 'holdMinutes': hold}


def saved(rules=None, mode='custom', home=None, revision=1):
    return {
        'version': 1,
        'revision': revision,
        'mode': mode,
        'home': home,
        'rules': {Q38: rule()} if rules is None else rules,
        'savedAt': NOW - 100,
        'source': 'mac',
    }


def state(rules=None, mode='custom', rules_home=None, **m):
    """tx.state(**m) (the manager's state) with switch rules saved."""
    s = tx.state(**m)
    s['switchRules'] = saved(rules, mode, rules_home)
    return s


def flat(value, start, end, step=30):
    return [(start + k * step, value, value) for k in range(1, int((end - start) // step) + 1)]


def readings(now, pressure=1.2, since=20 * MINUTE, before=0.19, home=0.2, step=30, latest=None, **data):
    """RuleData.context's readings: gemma at `home`; Q38 at `before` until `since` ago, then at
    `pressure` (samples every `step` s, the newest `latest` s ago)."""
    end = now - (latest or 0)
    q = flat(before, now - 3600, now - since, step) + flat(pressure, now - since, end, step)
    g = flat(home, now - 3600, now)
    return {
        'at': now,
        'home': GEMMA,
        'models': {GEMMA: sr.reading(g, now), Q38: sr.reading(q, now)},
        'budget': {},
        'today': {'lanes': 0, 'all': 0},
        'environment': None,
        'autopilot': False,
        'manyModels': 0,
        **data,
    }


def context(now, data=None, current=GEMMA, row_list=None, **kw):
    """The manager's context with weak pay evidence for Q38 (the evidence-armed lane doesn't
    move), no starved readings, and the switch rules' readings."""
    ctx = tx.context(
        current=current,
        candidates=[tx.evidence(Q38, ratio=1.05)],
        rows=row_list or tsx.rows(),
        **kw,
    )
    ctx['switchRules'] = readings(now) if data is None else data
    return ctx


def decide(s, ctx, now=NOW):
    return manager.decide(tx.base_view(), s, ctx, now)


def row_of(d, model=Q38):
    return {r['model']: r for r in d['manager']['rules']['rows']}[model]


def on_rule(started, **changes):
    """A rule trip to Q38 that was warm at `started`."""
    excursion = {
        'target': Q38,
        'from': GEMMA,
        'startedAt': started,
        'leftAt': started - 120,
        'predictedUsdPerHour': tx.HOME_RATE,
        'reason': 'your switch rule for it is met.',
        'maxMinutes': 24 * 60,
        'kind': sr.KIND,
        'evidence': {'kind': sr.KIND, 'rule': rule(), 'homeUsdPerHour': tx.HOME_RATE},
        **changes,
    }
    return excursion


def away_state(started, rules=None, **changes):
    return state(rules, excursion=on_rule(started, **changes))


def away_context(now, pressure=0.3, since=15 * MINUTE, paid=None, **kw):
    """Readings while serving Q38: 1.2 until `since` ago, then `pressure`; its latest paid job."""
    data = readings(now, pressure=pressure, since=since, before=1.2)
    data['paid'] = {'model': Q38, 'since': now - 3600, 'lastAt': paid}
    return context(now, data, current=Q38, **kw)


# --- settings ------------------------------------------------------------------------------------


class SettingsTests(unittest.TestCase):
    def test_a_save_is_checked_against_the_page_choices(self):
        mode, home, rules = sr.validate({'mode': 'custom', 'home': GEMMA, 'rules': {Q38: rule(1.4, 1, 20)}})
        self.assertEqual((mode, home, rules), ('custom', GEMMA, {Q38: rule(1.4, 1.0, 20)}))
        # Standard ('manager') went with the home model in 1.66: a save can't choose it.
        with self.assertRaisesRegex(ValueError, 'Choose Off or Custom rules.'):
            sr.validate({'mode': 'manager', 'rules': {}})
        self.assertEqual(sr.GRID[0], 0.1)
        self.assertEqual(sr.GRID[-1], 4.0)
        self.assertEqual(len(sr.GRID), 20)
        self.assertEqual(sr.HOLDS, (10, 15, 20, 30, 60))  # decision 1: no 5 minutes
        bad = {
            'mode': {'mode': 'future', 'rules': {}},
            'pair home': {'mode': 'custom', 'home': selection_key([GEMMA, QWEN]), 'rules': {}},
            'only my rules (retired)': {'mode': 'mine', 'rules': {}},
            'both (retired)': {'mode': 'both', 'rules': {}},
            'no rules': {'mode': 'both'},
            'too many': {'mode': 'custom', 'rules': {'m%d' % i: rule() for i in range(17)}},
            'a pair': {'mode': 'custom', 'rules': {selection_key([QWEN, Q38]): rule()}},
            'off the grid': {'mode': 'custom', 'rules': {Q38: rule(1.1)}},
            'over 4': {'mode': 'custom', 'rules': {Q38: rule(5)}},
            'back over switch': {'mode': 'custom', 'rules': {Q38: rule(1.0, 1.2)}},
            '5 minutes': {'mode': 'custom', 'rules': {Q38: rule(hold=5)}},
            'a float hold': {'mode': 'custom', 'rules': {Q38: rule(hold=20.0)}},
            'allowed 1': {'mode': 'custom', 'rules': {Q38: {**rule(), 'allowed': 1}}},
            'an extra key': {'mode': 'custom', 'rules': {Q38: {**rule(), 'x': 1}}},
            'a missing key': {'mode': 'custom', 'rules': {Q38: {'allowed': True, 'switchAt': 1}}},
        }
        for name, data in bad.items():
            with self.subTest(name), self.assertRaises(ValueError):
                sr.validate(data)
        # A pair without gemma is a home the Manager can hold.
        pair = selection_key([QWEN, Q38])
        self.assertEqual(sr.validate({'mode': 'custom', 'home': pair, 'rules': {}})[1], pair)
        # Off is a choice too (beta 58, Andrew's Autopilot pivot): saved rules are kept.
        self.assertEqual(sr.validate({'mode': 'off', 'rules': {Q38: rule()}})[0], 'off')
        # The back point may equal the switch point.
        self.assertEqual(sr.validate({'mode': 'custom', 'rules': {Q38: rule(1, 1)}})[2][Q38]['backBelow'], 1.0)

    def test_a_saved_copy_from_another_build_is_repaired(self):
        value = {
            'version': 2,
            'revision': 3,
            'mode': 'future',
            'home': 'gemma-4-26b-qat-4bit',
            'rules': {
                Q38: {'allowed': True, 'switchAt': 1.05, 'backBelow': 1.3, 'holdMinutes': 25, 'new': 1},
                QWEN: {'allowed': 'yes', 'switchAt': 0.33, 'backBelow': 0.05, 'holdMinutes': 5},
                selection_key([QWEN, Q38]): rule(),
                'broken': 'x',
                **{'z%02d' % i: rule() for i in range(20)},
            },
            'savedAt': NOW,
            'source': 'watch',
        }
        fixed, keys = sr.repaired(value)
        self.assertEqual(keys, ['mode', 'rules', 'version'])
        self.assertEqual(fixed['mode'], 'off')  # a mode this build can't read: no rules
        self.assertEqual((fixed['revision'], fixed['home'], fixed['source']), (3, GEMMA, None))
        self.assertEqual(fixed['rules'][Q38], rule(1.0, 1.0, 20))  # nearest steps; back <= switch
        self.assertEqual(fixed['rules'][QWEN], rule(0.3, 0.1, 10, allowed=False))
        self.assertEqual(len(fixed['rules']), sr.MAX_RULES)
        self.assertNotIn('broken', fixed['rules'])
        # Read as saved: nothing to repair.
        self.assertEqual(sr.repaired(fixed), (fixed, []))
        with self.assertRaises(ValueError):
            sr.repaired('x')
        self.assertIsNone(sr.read({'switchRules': 'x'}))
        self.assertIsNone(sr.read({}))
        self.assertEqual(sr.read({'switchRules': fixed}), fixed)
        # Saves from before beta 58: 'both' with rules and 'mine' are Custom rules; 'both' without
        # any switched by no rule: off (Andrew's Autopilot pivot, Oct 8: switching off by default).
        # 'manager' (Standard, gone in 1.66) reads as off, also a rename.
        for mode, rules, want in (
            ('both', {Q38: rule()}, 'custom'),
            ('mine', {}, 'custom'),
            ('both', {}, 'off'),
            ('manager', {Q38: rule()}, 'off'),
        ):
            with self.subTest(mode=mode, rules=bool(rules)):
                fixed, keys = sr.repaired(saved(rules, mode))
                self.assertEqual(fixed['mode'], want)
                # A rename, not a repair: no "moved to the nearest allowed values" notice
                # (Andrew's Mac, Oct 9 08:05).
                self.assertEqual(keys, [])

    def test_the_summary_and_only_my_rules_retired(self):
        self.assertIsNone(sr.summary({}))
        s = state({Q38: rule(), QWEN: rule(allowed=False)}, mode='mine', rules_home=GEMMA)
        self.assertEqual(
            sr.summary(s),
            {'mode': 'custom', 'revision': 1, 'home': GEMMA, 'rules': 2, 'allowed': 1, 'savedAt': NOW - 100},
        )
        self.assertEqual(
            sr.summary(state({Q38: rule()}, mode='manager')),  # Standard, gone in 1.66: off
            {'mode': 'off', 'revision': 1, 'home': None, 'rules': 0, 'allowed': 0, 'savedAt': NOW - 100},
        )
        self.assertFalse(hasattr(sr, 'only_mine'))  # retired in 58

    def test_the_managers_defaults(self):
        defaults = sr.default_rules()
        self.assertEqual(defaults[Q38], rule(0.6, 0.4, 20))
        self.assertNotIn('gpt-oss-20b', defaults)  # None: never by rule
        # Nothing saved: off, no rules (Andrew's Autopilot pivot, Oct 8: switching off by default).
        self.assertEqual(sr.settings_of({})['mode'], 'off')
        self.assertEqual(sr.active(sr.settings_of({})), {})
        self.assertEqual(sr.active(saved({QWEN: rule()}, 'off')), {})  # saved rules kept, not used
        self.assertEqual(sr.active(saved({QWEN: rule()}, 'manager')), {})  # Standard: off now
        self.assertEqual(sr.active(saved({QWEN: rule()}, 'custom')), {QWEN: rule()})
        for model, value in sr.MANAGER_DEFAULTS.items():
            if value:
                self.assertEqual(sr.repaired(saved({model: rule(*value)}))[1], [], model)  # on the grid

    def test_ternary_bonsai_9b_has_no_default_rule_on_purpose(self):
        # Oct 15, launch day: no pay or demand history, and a new model has almost no warm Macs, so
        # load per warm Mac is a raw request count that would trip a default on every Mac at once.
        nine = 'EigenLabs/Ternary-Bonsai-2-9B-MLX-2bit'
        self.assertIn(nine, sr.MANAGER_DEFAULTS)  # a decision on record, not an oversight
        self.assertIsNone(sr.MANAGER_DEFAULTS[nine])
        self.assertNotIn(nine, sr.default_rules())
        # The 27B keeps Andrew's Oct 8 rule.
        self.assertEqual(sr.default_rules()['ternary-bonsai-2-27b'], rule(2.0, 1.0, 20))
        # A Custom rule can still name the 9B: its id is a solo model and the rule is kept as saved.
        self.assertTrue(sr.model_id(nine))
        kept, fixed = sr.repaired(saved({nine: rule(1.0, 0.75, 20)}, 'custom'))
        self.assertEqual((kept['rules'][nine], fixed), (rule(1.0, 0.75, 20), []))
        custom = saved({nine: rule(1.0, 0.75, 20)}, 'custom')
        self.assertEqual(sr.active(custom), {nine: rule(1.0, 0.75, 20)})

    def test_the_optimizer_repairs_a_saved_copy_with_a_notice_and_stays_on(self):
        import test_optimizer as fixtures
        from optimizer import Optimizer

        f = fixtures.ControllerTests('setUp')
        f.setUp()
        self.addCleanup(f.tearDown)
        f.o.state.update(mode='demand', demandPolicy=policy(), account='acct', device='mac')
        f.o.state['switchRules'] = {**saved({Q38: rule(1.05, 0.5)}), 'revision': 4}
        f.o.save()
        reopened = Optimizer(f.h, f.net, f.tmp.name, threading.Event(), mock.Mock())
        self.assertEqual(reopened.state['mode'], 'demand')  # never turned off
        self.assertEqual(reopened.state['switchRules']['rules'][Q38]['switchAt'], 1.0)
        self.assertEqual(reopened.state['switchRules']['revision'], 4)
        with f.h.lock:
            notes = [r[0] for r in f.h.db.execute("SELECT detail FROM opt_events WHERE kind='manager-notice'")]
        self.assertTrue(any('switch rules no longer fit' in n for n in notes), notes)
        # Unreadable: dropped with a notice; the Manager runs alone and stays on.
        f.o.state['switchRules'] = 'x'
        f.o.save()
        reopened = Optimizer(f.h, f.net, f.tmp.name, threading.Event(), mock.Mock())
        self.assertNotIn('switchRules', reopened.state)
        self.assertEqual(reopened.state['mode'], 'demand')
        # None saved: the state has no key and no notice is added.
        with f.h.lock:
            count = f.h.db.execute("SELECT COUNT(*) FROM opt_events WHERE kind='manager-notice'").fetchone()[0]
        Optimizer(f.h, f.net, f.tmp.name, threading.Event(), mock.Mock())
        with f.h.lock:
            self.assertEqual(
                f.h.db.execute("SELECT COUNT(*) FROM opt_events WHERE kind='manager-notice'").fetchone()[0], count
            )


# --- arming --------------------------------------------------------------------------------------


class ArmingTests(unittest.TestCase):
    def test_two_windows_at_the_switch_point_start_a_rule_trip(self):
        d = decide(state(), context(NOW))
        self.assertEqual((d['target'], d['kind'], d['manager']['action']), (Q38, 'excursion', 'excursion'))
        p = d['manager']['proposal']
        self.assertEqual((p['kind'], p['evidence']['kind']), ('rule', 'rule'))
        self.assertEqual(p['evidence']['rule'], rule())
        self.assertEqual(p['evidence']['windows'], [1.2, 1.2])
        self.assertEqual(p['maxMinutes'], 24 * 60)
        self.assertEqual(p['predictedUsdPerHour'], tx.HOME_RATE)  # judged against home's own rate
        self.assertEqual(
            d['reason'],
            'Excursion to Qwen 3.8 27B: your switch rule for it is met: 1.2 requests per warm Mac '
            'for 10 minutes, at or over your switch point 1. Back to Gemma 4 26B when load drops '
            'below 0.5.',
        )
        r = row_of(d)
        self.assertEqual((r['armed'], r['eligible'], r['passing'], r['needed']), (True, True, 2, 2))

    def test_one_window_is_watched_not_followed(self):
        d = decide(state(), context(NOW, readings(NOW, since=7 * MINUTE)))
        self.assertIsNone(d['target'])
        r = row_of(d)
        self.assertEqual((r['armed'], r['building'], r['why'], r['passing']), (False, True, 'building', 1))
        self.assertIn(
            'Your switch rule for Qwen 3.8 27B: 1.2 requests per warm Mac, at or over 1 for 5 of 10 minutes.',
            d['reason'],
        )

    def test_a_20_minute_hold_needs_four_windows(self):
        s = state({Q38: rule(hold=20)})
        self.assertEqual(sr.needed(20), 4)
        self.assertEqual([sr.needed(h) for h in sr.HOLDS], [2, 3, 4, 6, 12])
        d = decide(s, context(NOW, readings(NOW, since=17 * MINUTE)))
        self.assertIsNone(d['target'])
        self.assertEqual((row_of(d)['passing'], row_of(d)['needed']), (3, 4))
        d = decide(s, context(NOW, readings(NOW, since=20 * MINUTE)))
        self.assertEqual(d['target'], Q38)
        # The Manager's 5-minute confirmation and minimum run come after (optimizer.tick_demand).

    def test_stale_thin_or_missing_readings_never_arm(self):
        cases = {
            'stale': (readings(NOW, latest=150), 'stale'),
            'thin': (readings(NOW, step=90), 'thin data'),
            'none': ({**readings(NOW), 'models': {GEMMA: readings(NOW)['models'][GEMMA]}}, 'no readings'),
        }
        for name, (data, why) in cases.items():
            with self.subTest(name):
                d = decide(state(), context(NOW, data))
                self.assertIsNone(d['target'])
                self.assertEqual(row_of(d)['why'], why)
        # Under the switch point: 'below'.
        d = decide(state({Q38: rule(1.4)}), context(NOW))
        self.assertEqual(row_of(d)['why'], 'below')

    def test_several_armed_the_best_paid_first_else_the_biggest_margin(self):
        rows = tsx.rows() + [{**tx.row(QWEN), 'name': 'Qwen3.5 35B'}]
        data = readings(NOW)
        data['models'][QWEN] = sr.reading(flat(0.6, NOW - 3600, NOW), NOW)
        s = state({Q38: rule(1.0), QWEN: rule(0.3, 0.1)})
        d = decide(s, context(NOW, data, row_list=rows))
        # No pay estimate: the margin over the switch point (0.6 / 0.3 = 2 beats 1.2 / 1).
        self.assertEqual(d['target'], QWEN)
        self.assertEqual(d['manager']['rules']['rows'][0]['model'], QWEN)
        # With this Mac's pay estimate, the one that pays more now (Q38 at 1.2 over Qwen at 0.6).
        data['pay'] = tsx.calibration(NOW)
        d = decide(s, context(NOW, data, row_list=rows))
        self.assertEqual(d['target'], Q38)
        self.assertGreater(row_of(d, Q38)['payUsdPerHour'], row_of(d, QWEN)['payUsdPerHour'])


# --- what holds a rule ---------------------------------------------------------------------------


class BlockTests(unittest.TestCase):
    def check(self, why, s=None, ctx=None, target=None):
        d = decide(s or state(), ctx or context(NOW))
        self.assertEqual(d['target'], target, d['reason'])
        self.assertEqual(row_of(d)['why'], why, d['reason'])
        return d

    def test_every_reason_a_met_rule_waits(self):
        pair_home = selection_key([QWEN, Q38])
        low_memory = [{**tx.row(GEMMA, required=22), 'name': 'Gemma 4 26B'}, {**tx.row(Q38, after=20), 'name': 'Qwen 3.8 27B'}]
        cases = {
            'not allowed': (state({Q38: rule(allowed=False)}), None),
            'not downloaded': (state(), context(NOW, row_list=[tx.row(GEMMA, required=22)])),
            'not downloaded (flag)': (state(), context(NOW, row_list=[tx.row(GEMMA, required=22), {**tx.row(Q38), 'downloaded': False}])),
            'not available': (state(), context(NOW, row_list=[tx.row(GEMMA, required=22), tx.row(Q38, available=False)])),
            'memory': (state(), context(NOW, row_list=low_memory)),
            'blocked': (state(), context(NOW, blocked={Q38: NOW + 3600})),
            're-arm hold': (state(ruleHolds={Q38: NOW + 600}), None),
            'off': ({**state(), 'mode': 'observe'}, None),
            'autopilot': (state(), context(NOW, readings(NOW, autopilot=True))),
            'many-models': (state(), context(NOW, readings(NOW, manyModels=3))),
            'trial': (state(resume={'id': 'x', 'model': QWEN, 'trial': {'hours': 1}}), None),
            'min run': ({**state(), 'lastSwitchAt': NOW - 600}, None),
            'daily cap': (state(), context(NOW, readings(NOW, today={'lanes': 0, 'all': 12}))),
            'environment': (state(), context(NOW, readings(NOW, environment='The Mac is on battery power.'))),
            'restart budget': (state(), context(NOW, readings(NOW, budget={Q38: 'BloomGauge already restarted Darkbloom 4 times.'}))),
        }
        for name, (s, ctx) in cases.items():
            with self.subTest(name):
                self.check(name.split(' (')[0], s, ctx)
        # A rule for the home model, or for a model already in the home pair.
        d = decide(state({GEMMA: rule()}), context(NOW))
        self.assertEqual(row_of(d, GEMMA)['why'], 'home')
        ctx = context(NOW)
        ctx['home'] = {**ctx['home'], 'model': pair_home}
        d = decide(state(), {**ctx, 'current': pair_home, 'rows': {**ctx['rows'], pair_home: tx.row(pair_home)}})
        self.assertEqual(row_of(d)['why'], 'in home pair')
        # Another model serving (another excursion, or a return home pending).
        d = decide(state(), context(NOW, current=QWEN))
        self.assertEqual(row_of(d)['why'], 'away')

    def test_a_met_rule_that_waits_says_why(self):
        d = self.check('restart budget', ctx=context(NOW, readings(NOW, budget={Q38: 'BloomGauge already restarted Darkbloom 4 times in the last 24 hours. It can again at 9:00 PM.'})))
        self.assertIn(
            'Your switch rule for Qwen 3.8 27B is met (1.2 requests per warm Mac for 10 minutes), but '
            'BloomGauge already restarted Darkbloom 4 times',
            d['reason'],
        )
        d = self.check('min run', s={**state(), 'lastSwitchAt': NOW - 600})
        self.assertIn('but the last switch was under 30 minutes ago.', d['reason'])
        self.assertEqual(row_of(d)['until'], NOW - 600 + 30 * 60)
        d = self.check('re-arm hold', s=state(ruleHolds={Q38: NOW + 600}))
        self.assertEqual(row_of(d)['until'], NOW + 600)
        self.assertIn('its last trip ended early, so it waits an hour', d['reason'])
        d = self.check('off', s={**state(), 'mode': 'observe'})
        self.assertIn('Your switch rules wait: switch rules run while the Manager is on', d['reason'])

    def test_a_pinned_home_or_a_trial_holds_every_rule(self):
        ctx = context(NOW)
        ctx['home'] = manager.pin(GEMMA, NOW - 60)
        d = decide(state(), ctx)
        self.assertIsNone(d['target'])
        self.assertEqual((d['manager']['rules']['paused'], row_of(d)['why']), ('pinned', 'pinned'))
        self.assertIn('Holding your pick', d['reason'])
        trial = {**on_rule(NOW - 600), 'kind': manager.TRIAL_KIND, 'target': QWEN}
        d = decide(state(excursion=trial), context(NOW, current=QWEN))
        self.assertEqual(d['manager']['rules']['paused'], 'trial')
        self.assertEqual(d['manager']['action'], 'excursion')  # the trial goes on

    def test_a_retry_hold_waits(self):
        d = decide(state(retryAt=NOW + 60), context(NOW))
        self.assertIsNone(d['target'])
        d = decide(state(retryAt=NOW + 60, mode='mine'), context(NOW))
        self.assertIsNone(d['target'])


# --- lanes -----------------------------------------------------------------------------------------


def lane(model, kind, reason='a lane.'):
    return {'target': model, 'kind': kind, 'reason': reason, 'predictedUsdPerHour': 0.2, 'maxMinutes': 60, 'evidence': {}}


class LaneTests(unittest.TestCase):
    def rows(self):
        return tsx.rows() + [{**tx.row(QWEN), 'name': 'Qwen3.5 35B'}]

    def test_only_my_rules_saved_before_58_reads_as_custom_rules(self):
        d = decide(state(mode='mine'), context(NOW, row_list=self.rows()))
        self.assertEqual((d['target'], d['manager']['proposal']['kind']), (Q38, 'rule'))
        self.assertNotIn('spike', d['manager'])  # the spike lane: deleted in 58


# --- leaving ----------------------------------------------------------------------------------------


class ExitTests(unittest.TestCase):
    def test_back_below_only_from_10_minutes_after_warm(self):
        for warm, ends in ((9 * MINUTE, False), (10 * MINUTE, True)):
            with self.subTest(warm=warm):
                d = decide(away_state(NOW - warm), away_context(NOW, paid=NOW - 120))
                if ends:
                    self.assertEqual(d['manager']['excursionEnd']['code'], 'rule-back')
                    self.assertEqual((d['target'], d['kind']), (GEMMA, 'home'))
                    self.assertEqual(
                        d['reason'],
                        'Ending the excursion to Qwen 3.8 27B (load for it fell below your back '
                        'point 0.5 (0.3 requests per warm Mac for 10 minutes)). Returning to the '
                        'model it ran Gemma 4 26B.',
                    )
                else:
                    self.assertEqual(d['manager']['action'], 'excursion')
                    self.assertIn('Now 0.3 requests per warm Mac (back below 0.5).', d['reason'])

    def test_one_low_window_or_a_stale_feed_stays(self):
        d = decide(away_state(NOW - 3600), away_context(NOW, since=7 * MINUTE))
        self.assertEqual(d['manager']['action'], 'excursion')
        data = readings(NOW, pressure=0.3, since=15 * MINUTE, before=1.2, latest=150)
        d = decide(away_state(NOW - 3600), context(NOW, data, current=Q38))
        self.assertEqual(d['manager']['action'], 'excursion')

    def test_no_paid_job_on_it_ends_as_unpaid(self):
        d = decide(away_state(NOW - 3600), away_context(NOW, paid=None))
        self.assertEqual(d['manager']['excursionEnd']['code'], 'rule-unpaid')
        self.assertIn('and no paid job came on it', d['reason'])

    def test_the_evidence_lanes_exits_never_end_a_rule_trip_but_your_own_pay_does(self):
        def active(high):
            return {
                'model': Q38,
                'realizedUsdPerHour': 0.01,
                'realizedHigh': high,
                'readySeconds': 7200,
                'network': True,
                'latestRatio': 0.4,  # faded
                'home': {'usdPerHour': 0.1, 'low': 0.08},
            }

        rules = policy({'managerExcursions': 0})  # excursions turned off
        s = away_state(NOW - 3 * 3600)
        s['manager']['excursionsOff'] = {'reason': 'kill switch'}
        # Pay still fine (the upper bound reaches home's lower bound): only the rule decides.
        ctx = away_context(NOW, pressure=1.2, active=active(0.09), rules=rules)
        d = decide(s, ctx)
        self.assertEqual(d['manager']['action'], 'excursion')
        self.assertIsNone(d['manager']['excursionEnd'])
        self.assertIsNone(ex.end_check(s, s['manager']['excursion'], NOW, ctx))
        # Clearly under home after an hour past the ramp: the trip goes home on its own pay,
        # though demand is still high, and the rule waits an hour.
        ctx = away_context(NOW, pressure=1.2, active=active(0.02), rules=rules)
        d = decide(s, ctx)
        self.assertEqual(d['manager']['excursionEnd']['code'], 'rule-pay')
        self.assertIn('it paid $0.010/h after warming up; the model it left would likely have paid at least $0.080/h', d['reason'])
        self.assertEqual((d['target'], d['kind']), (GEMMA, 'home'))
        self.assertIsNone(ex.end_check(s, s['manager']['excursion'], NOW, ctx))
        m = {}
        sr.finished(m, {'kind': 'rule'}, {'target': Q38, 'endCode': 'rule-pay'}, NOW)
        self.assertEqual(m[sr.HOLDS_KEY], {Q38: NOW + sr.REARM_SECONDS})
        # A spike trip with the same numbers does go home (unchanged).
        spike = away_state(NOW - 3 * 3600, kind='spike')
        self.assertEqual(ex.end_check(spike, spike['manager']['excursion'], NOW, ctx)['code'], 'off')

    def test_the_24_hour_cap_and_the_rule_turned_off(self):
        d = decide(away_state(NOW - 24 * 3600), away_context(NOW, pressure=1.2))
        self.assertEqual(d['manager']['excursionEnd']['code'], 'max-duration')
        for rules, reason in (({Q38: rule(allowed=False)}, 'turned off'), ({}, 'removed')):
            with self.subTest(reason):
                d = decide(away_state(NOW - 120, rules=rules), away_context(NOW, pressure=1.2))
                self.assertEqual(d['manager']['excursionEnd']['code'], 'rule-off')
                self.assertIn('its switch rule was %s' % reason, d['reason'])
        # Off, nothing saved (off), or Standard (gone in 1.66, read as off): the trip goes home.
        for rules in (saved({Q38: rule()}, 'off'), None, saved({}, 'manager')):
            with self.subTest(rules=rules):
                s = away_state(NOW - 120)
                s.pop('switchRules')
                if rules:
                    s['switchRules'] = rules
                d = decide(s, away_context(NOW, pressure=1.2))
                self.assertEqual(d['manager']['excursionEnd']['code'], 'rule-off')
                self.assertIn('switch rules were turned off', d['reason'])

    def test_a_trip_that_ended_badly_or_by_go_back_now_holds_its_rule_an_hour(self):
        for code, held in (
            ('ended', True), ('idle', True), ('load-failed', True), ('changed', True),
            ('rule-unpaid', True), ('max-duration', True),
            ('rule-back', False), ('rule-off', False), ('manual', False), ('off', False), ('external', False),
        ):  # fmt: skip
            with self.subTest(code):
                m = {'excursion': on_rule(NOW - 3600, endCode=code, endReason='x')}
                manager.finish_excursion(m, NOW, 'x', code)
                self.assertEqual(m.get('ruleHolds'), {Q38: NOW + 3600} if held else None)
                self.assertEqual(m['lastExcursion']['endCode'], code)
        # A spike trip never holds a rule; old holds expire.
        m = {'excursion': {**on_rule(NOW - 3600), 'kind': 'spike'}, 'ruleHolds': {QWEN: NOW - 1, Q38: NOW + 5}}
        manager.finish_excursion(m, NOW, 'x', 'ended')
        self.assertEqual(m['ruleHolds'], {Q38: NOW + 5})
        m = {'excursion': {**on_rule(NOW - 3600), 'kind': 'spike'}}
        manager.finish_excursion(m, NOW, 'x', 'ended')
        self.assertNotIn('ruleHolds', m)


# --- bookkeeping -------------------------------------------------------------------------------------


class BookkeepingTests(unittest.TestCase):
    def test_the_switch_marks_a_rule_trip_and_the_ledger_keeps_the_kind(self):
        d = decide(state(), context(NOW))
        h = History(':memory:')
        self.addCleanup(h.close)
        o = SimpleNamespace(state={'mode': 'demand', 'demandPolicy': policy(), 'manager': {}}, lock=threading.RLock())
        control = manager.ManagerControl.__new__(manager.ManagerControl)
        control.o = o
        pending = {'demandKind': 'excursion', 'at': NOW - 120}
        self.assertTrue(control.switch_done('demand', None, pending, GEMMA, Q38, True, d, NOW))
        trip = o.state['manager']['excursion']
        self.assertEqual((trip['kind'], trip['evidence']['rule']), ('rule', rule()))
        summary = manager.control_summary(o.state, None, None, NOW)
        self.assertEqual(
            {k: summary['excursion'][k] for k in ('kind', 'from', 'rule', 'target')},
            {'kind': 'rule', 'from': GEMMA, 'rule': rule(), 'target': Q38},
        )
        self.assertNotIn('rules', summary)  # who decides: only with saved rules
        o.state['switchRules'] = saved(mode='mine')
        summary = manager.control_summary(o.state, None, None, NOW)
        self.assertEqual((summary['rules']['mode'], summary['rules']['allowed']), ('custom', 1))
        # The Manager's view of the trip carries its rule too (the card: "Your rule: ... at 1").
        d = decide(away_state(NOW - 600), away_context(NOW, pressure=1.2))
        self.assertEqual(d['manager']['excursion']['rule'], rule())
        self.assertEqual(
            {k: d['manager']['rules'][k] for k in ('mode', 'rules', 'allowed')},
            {'mode': 'custom', 'rules': {Q38: rule()}, 'allowed': 1},
        )
        trip = d['manager']['rules']['trip']
        self.assertEqual(
            {k: trip[k] for k in ('model', 'home', 'switchAt', 'backBelow', 'holdMinutes')},
            {'model': Q38, 'home': GEMMA, 'switchAt': 1.0, 'backBelow': 0.5, 'holdMinutes': 10},
        )
        # Other trips are unchanged.
        self.assertNotIn('rule', manager.excursion_view({'target': QWEN, 'kind': 'spike'}, {}))
        ledger = ex.Ledger(h)
        record = {
            'model': Q38, 'from': GEMMA, 'startedAt': NOW, 'endedAt': NOW + 3600, 'realizedUsdPerHour': 0.0,
            'homeCounterfactualUsdPerHour': 0.1, 'gainUsd': -0.1, 'endCode': 'rule-back', 'kind': 'rule',
        }  # fmt: skip
        for k in range(4):
            ledger.add('acct', 'mac', {**record, 'startedAt': NOW + k, 'endedAt': NOW + 3600 + k})
        self.assertEqual({r['kind'] for r in ledger.records('acct', 'mac', 0)}, {'rule'})
        # Outside the evidence lane's lessons (its kill switch went with it in 1.66).
        self.assertEqual(ex.lessons(ledger.records('acct', 'mac', 0), NOW + 7200), {})
        self.assertEqual(ex.KIND_TEXT['rule'], 'Your switch rule')
        self.assertIn('rule', ex.OWN_EXITS)

    def test_rule_trips_count_toward_max_switches_per_day_not_the_lanes_three(self):
        h = History(':memory:')
        self.addCleanup(h.close)
        from demand_optimizer import DemandOptimizer

        DemandOptimizer(h, OptimizerStore(h))
        with h.lock:
            for k, kind in enumerate(('rule', 'rule', 'spike', None)):
                payload = {'kind': 'excursion', 'manager': {'proposal': {'kind': kind} if kind else {}}}
                h.db.execute(
                    'INSERT INTO demand_switch_runs(account,device,at,payload) VALUES(?,?,?,?)',
                    ('acct', 'mac', NOW - 600 * k, json.dumps(payload)),
                )
            h.db.execute(
                'INSERT INTO demand_switch_runs(account,device,at,payload) VALUES(?,?,?,?)',
                ('acct', 'mac', NOW - 60, json.dumps({'kind': 'home'})),
            )
            h.db.commit()
        self.assertEqual(ex.excursion_starts(h, 'acct', 'mac', NOW), (2, 4))
        # The lanes' gate: 3 a day of their own, and maxSwitchesPerDay counting every start.
        gate = lambda today, every, cap=12: ex.evaluate(
            tx.state(), tx.context(rules=policy({'maxSwitchesPerDay': cap}), today=today, todayAll=every), NOW
        )['gate']
        self.assertIsNone(gate(2, 4))
        self.assertEqual(gate(3, 3), 'daily limit')
        self.assertEqual(gate(1, 4, cap=4), 'daily limit')
        self.assertIsNone(ex.evaluate(tx.state(), tx.context(today=2), NOW)['gate'])  # no todayAll: as before


# --- money: the switch cost ---------------------------------------------------------------------------


def cost_case(name, model, home, switch_at, home_pressure, pay, home_pay, dead, tails, memory, prior=False, required=None):
    """One switch-cost case in the page's shapes (lib/switch-rules.ts costFor(cost, costInputs,
    at)): the model's `cost` and the shared `costInputs` as GET /api/switch-rules gives them, `at`
    (pay there and at home, the demand at the switch point and home's now: their bands pick each
    leg's tail), and costFor's expected breakdown from excursions.switch_cost_parts."""
    band = first_request.band
    p = ex.failure_chance(model, required, memory, prior)
    p_home = ex.failure_chance(home, None, memory, True)
    tail = {model: tails[band(switch_at)], home: tails[band(home_pressure)]}
    parts = ex.switch_cost_parts(model, pay, home_pay, p, memory, home, dead, p_home, tail)
    return {
        'name': name,
        'cost': {
            'firstJobSeconds': ex.dead_seconds(model, dead),
            'rampMinutes': ex.ramp_minutes(model),
            'failureChance': p,
        },
        'costInputs': {
            'tails': dict(tails),
            'busyFrom': first_request.BUSY_PRESSURE,
            'homeFirstJobSeconds': ex.dead_seconds(home, dead),
            'homeRampMinutes': ex.ramp_minutes(home),
            'homeFailureChance': p_home,
            'floorUsdPerMonth': ex.floor_usd_per_month(memory),
            'epochsLost': ex.EPOCHS_LOST,
            'darkMinutes': ex.FAIL_DARK_MINUTES,
        },
        'at': {'pay': pay, 'homePay': home_pay, 'pressure': switch_at, 'homePressure': home_pressure},
        'expected': {
            'total': ex.switch_cost(model, pay, home_pay, p, memory, home, dead, p_home, tail),
            **{k: parts[k] for k in ex.COST_PARTS},
            'goMinutes': parts['goMinutes'],
            'backMinutes': parts['backMinutes'],
            'band': band(switch_at),
        },
    }


def cost_fixture():
    defaults = {b: first_request.tail_seconds(first_request.summarize([]), b) for b in first_request.BANDS}
    own = {'busy': 160.0, 'quiet': 410.5}
    return {
        'about': 'Switch rules (beta 52): lib/switch-rules.ts costFor(cost, costInputs, at) must equal '
        'expected, the Manager\'s round-trip switch cost (native excursions.switch_cost_parts), for '
        'models[].cost and costInputs as GET /api/switch-rules gives them. Each leg: its target\'s $/h '
        '(at.pay, at.homePay) over (first-job seconds + the tail of its demand band: busy at or over '
        'busyFrom requests per warm Mac, at.pressure for the way out, at.homePressure for the way home) '
        '/ 60 + ramp minutes; plus 2 x epochsLost x floorUsdPerMonth / 8640 periods a month; plus '
        '(failureChance + homeFailureChance) x darkMinutes / 60 x (at.homePay + floorUsdPerMonth / '
        '720). Generated by native/test_switch_rules.py (python3 test_switch_rules.py '
        '--write-cost-fixture); do not edit by hand.',
        'cases': [
            cost_case('Qwen3.8 busy, this Mac\'s defaults', Q38, GEMMA, 1.4, 0.9, 0.16, 0.085, {}, defaults, 48),
            cost_case('Qwen3.8 quiet home, own first jobs', Q38, GEMMA, 0.75, 0.3, 0.05, 0.085, {Q38: 732, GEMMA: 115}, own, 48),
            cost_case('gpt-oss reliable, 36 GB', 'gpt-oss-20b', GEMMA, 2.0, 0.42, 0.03, 0.06, {'gpt-oss-20b': 212}, defaults, 36),
            cost_case('a large first load, 64 GB', QWEN, GEMMA, 0.5, 0.6, 0.04, 0.1, {}, own, 64, required=48),
            cost_case('a quiet switch point at no pay', 'nvidia-nemotron-3.5-lightning', GEMMA, 0.1, 0.1, 0.0, 0.02, {}, defaults, 24),
        ],
    }


class CostTests(unittest.TestCase):
    def test_the_parts_sum_to_the_switch_cost_exactly(self):
        cases = (
            (Q38, 0.16, 0.085, 0.047, 48, GEMMA, {Q38: 179, GEMMA: 115}, 0.01, {Q38: 225}),
            (QWEN, 0.0, 0.0, 0.25, 128, GEMMA, None, None, None),
            ('gpt-oss-20b', 1.234567, 0.3333, 0.01, 24.4, QWEN, {}, 0.047, {QWEN: 375.0}),
        )
        for args in cases:
            parts = ex.switch_cost_parts(*args)
            total = parts['go'] + parts['back'] + parts['base'] + parts['fail']
            self.assertEqual(ex.switch_cost(*args), total)  # bit for bit: the same sum in order
            self.assertEqual(set(parts), {*ex.COST_PARTS, 'goMinutes', 'backMinutes', 'floorUsdPerMonth'})

    def test_the_shared_cost_fixture_is_current(self):
        """lib/switch-rules.test.mjs checks the page's costFor against this file."""
        self.assertEqual(json.loads(COST_FIXTURE.read_text()), json.loads(json.dumps(cost_fixture())))

    def test_a_proposal_records_cost_and_payback_at_todays_pay(self):
        data = readings(NOW)
        data['pay'] = tsx.calibration(NOW)
        d = decide(state(), context(NOW, data, deadSeconds={Q38: 179, GEMMA: 115}))
        e = d['manager']['proposal']['evidence']
        pay = pay_calibration.rate(data['pay'], Q38, 1.2)
        home = pay_calibration.rate(data['pay'], GEMMA, 0.2)
        self.assertAlmostEqual(e['payUsdPerHour'], pay, places=5)
        self.assertAlmostEqual(e['homePayUsdPerHour'], home, places=5)
        p = ex.failure_chance(Q38, None, 48, False)
        cost = ex.switch_cost(Q38, pay, home, p, 48, GEMMA, {Q38: 179, GEMMA: 115}, 0.01, {})
        self.assertAlmostEqual(e['costUsd'], cost, places=5)
        self.assertAlmostEqual(e['paybackMinutes'], cost / (pay - home) * 60, places=1)
        # No pay estimate: no cost or payback is guessed.
        e = decide(state(), context(NOW))['manager']['proposal']['evidence']
        self.assertEqual((e['costUsd'], e['paybackMinutes']), (None, None))


class StateTests(unittest.TestCase):
    def test_the_pages_one_word_state(self):
        on, off = rule(), rule(allowed=False)
        cases = (
            (None, {}, None, None, 'off'),
            (off, {'armed': True}, None, None, 'off'),
            (on, {}, 'away', Q38, 'away'),
            (on, {'armed': True}, None, None, 'armed'),
            (on, {'armed': True}, 'restart budget', None, 'blocked'),
            (on, {'building': True}, 'building', None, 'building'),
            (on, {}, 'memory', None, 'blocked'),
            (on, {}, 're-arm hold', None, 'blocked'),
            (on, {}, 'autopilot', None, 'blocked'),
            (on, {}, 'below', None, 'idle'),
            (on, {}, 'stale', None, 'idle'),
        )
        for r, row, why, away, want in cases:
            with self.subTest(why=why, want=want):
                self.assertEqual(sr.rule_state(Q38, r, row, why, away), want)
        self.assertEqual(sr.state_text('blocked', 'memory'), 'Waiting: it doesn’t fit in memory right now')
        self.assertEqual(sr.state_text('idle', 'below'), 'Waiting for load')


# --- no switch rules saved: the Manager alone, unchanged ----------------------------------------------


class NoRulesTests(unittest.TestCase):
    def contexts(self):
        yield 'holding', tx.state(), context(NOW)
        yield 'evidence', tx.state(arming={'model': QWEN, 'since': NOW - 3600, 'checks': 1, 'lastCheckAt': NOW - 3600}), tx.context()
        yield 'pinned', tx.state(), {**tx.context(), 'home': manager.pin(GEMMA, NOW)}

    def test_without_saved_rules_no_rule_applies(self):
        # Andrew's Autopilot pivot (Oct 8): switching is off by default. Standard ('manager', the
        # Manager's defaults) went with the home model in 1.66 and reads as off.
        for name, s, ctx in self.contexts():
            with self.subTest(name):
                ruling = sr.evaluate(s, ctx, None, NOW)
                self.assertEqual((ruling['mode'], ruling['rows'], ruling['eligible']), ('off', [], []))
                chosen = copy.deepcopy(s)
                chosen['switchRules'] = saved({Q38: rule()}, 'off', revision=0)
                d, same = decide(s, ctx), decide(chosen, ctx)
                self.assertEqual((d['target'], d['kind']), (same['target'], same['kind']))
                chosen['switchRules'] = saved({}, 'manager', revision=0)
                ruling = sr.evaluate(chosen, ctx, None, NOW)
                self.assertEqual((ruling['mode'], ruling['rows']), ('off', []))

    def test_rules_all_off_decide_as_the_manager_alone(self):
        for name, s, ctx in self.contexts():
            with self.subTest(name):
                s = {**s, 'switchRules': saved({})}  # Custom rules, none: the Manager's lanes only
                alone = decide(s, ctx)
                alone['manager'].pop('rules')
                alone['manager'].pop('standing')  # display only: a rule row adds a line
                ruled = copy.deepcopy(s)
                ruled['switchRules'] = saved({Q38: rule(allowed=False)})
                d = decide(ruled, ctx)
                self.assertIn('rules', d['manager'])
                d['manager'].pop('rules')
                d['manager'].pop('standing')
                self.assertEqual(json.dumps(d, sort_keys=True), json.dumps(alone, sort_keys=True))

    def test_the_confirmation_scope_is_unchanged_and_a_saved_edit_restarts_it(self):
        s = {'account': 'acct', 'device': 'mac', 'mode': 'demand', 'models': [GEMMA], 'demandPolicy': policy()}
        raw = {'started_at': 1, 'pid': 2}
        import hashlib
        from model_readiness import session_key

        values = {'session': session_key(raw), 'intent': None, **{k: s.get(k) for k in ('account', 'device', 'mode', 'models', 'demandPolicy', 'startedAt', 'expectedModel')}}
        before = hashlib.sha256(json.dumps(values, sort_keys=True, allow_nan=False).encode()).hexdigest()
        self.assertEqual(confirmation_scope(s, raw), before)
        one = confirmation_scope({**s, 'switchRules': saved(revision=1)}, raw)
        two = confirmation_scope({**s, 'switchRules': saved(revision=2)}, raw)
        self.assertEqual(len({before, one, two}), 3)

    def test_finishing_an_excursion_without_rule_holds_changes_nothing_new(self):
        m = {'excursion': {**on_rule(NOW - 3600), 'kind': 'spike'}}
        manager.finish_excursion(m, NOW, 'x', 'spike-faded')
        self.assertNotIn('ruleHolds', m)


# --- the engine's readings (RuleData) -------------------------------------------------------------------


class RuleDataTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        self.store = OptimizerStore(self.h)
        self.checks = []

        def check(who, kind, why='', target=None, raw=None, **context):
            self.checks.append((who, kind, target))
            return self.refusal

        self.refusal = None
        self.o = SimpleNamespace(
            h=self.h,
            store=self.store,
            home=pathlib.Path('/nonexistent-test-home'),
            lock=threading.RLock(),
            guardian_check=check,
            pay_calibration=SimpleNamespace(current=lambda a, d, home, now: tsx.calibration(now, home)),
            environment_reason=lambda live, now: None,
            read_options=mock.Mock(side_effect=OSError('no launch agent in tests')),
            local=[],
            discovery_at=0,
            discovery_error=None,
        )
        self.data = sr.RuleData(self.o)

    def feed(self, model, start, end, active, warm, step=30):
        with self.h.lock:
            self.h.db.executemany(
                'INSERT OR IGNORE INTO opt_network VALUES(?,?,?,?,?,?)',
                [(int(at), model, active, 0, warm, warm) for at in range(int(start), int(end), step)],
            )
            self.h.db.commit()

    def build(self, settings, current=GEMMA, raw=None):
        rows = [{'id': GEMMA, 'downloaded': True}, {'id': Q38, 'downloaded': True}, {'id': QWEN, 'downloaded': False}]
        return self.data.context(settings, {'account': 'acct', 'device': 'mac'}, raw or {}, rows, {'model': GEMMA}, current, NOW)

    def test_off_reads_nothing(self):
        self.feed(Q38, NOW - 1500, NOW, 120, 100)
        # Nothing saved is off (beta 58, switching off by default): no readings at all. Standard
        # ('manager', gone in 1.66) reads as off too.
        self.assertIsNone(self.build(tx.state()))
        self.assertIsNone(self.build({**tx.state(), 'switchRules': saved({Q38: rule()}, 'off')}))
        self.assertIsNone(self.build({**tx.state(), 'switchRules': saved({}, 'manager')}))

    def test_readings_budget_preview_and_paid_work(self):
        self.feed(Q38, NOW - 1500, NOW, 120, 100)  # 1.2 per warm Mac
        self.feed(GEMMA, NOW - 1500, NOW, 40, 200)
        s = state({Q38: rule(), QWEN: rule(0.1, 0.1)})
        data = self.build(s)
        self.assertEqual(sorted(data['models']), sorted([GEMMA, Q38, QWEN]))  # downloaded, ruled, home
        self.assertEqual(sr.newest(data['models'][Q38]), 1.2)
        self.assertEqual([w['samples'] for w in data['models'][Q38]['windows'][-2:]], [10, 9])
        self.assertEqual(data['today'], {'lanes': 0, 'all': 0})
        self.assertEqual((data['autopilot'], data['manyModels']), (False, 0))
        self.assertEqual(data['pay']['status'], 'ok')
        # Armed while serving home: the restart budget is asked (a preview) for Q38 only.
        self.assertEqual(self.checks, [('manager.rule', 'voluntary', Q38)])
        self.assertEqual(data['budget'], {Q38: None})
        self.assertEqual(data['usual'], {})  # read for the armed rule: no usual level here yet
        # On a rule trip: this Mac's latest paid job on it, no budget or pay.
        self.checks.clear()
        s['manager']['excursion'] = on_rule(NOW - 1200)
        data = self.build(s, current=Q38)
        self.assertEqual(data['paid'], {'model': Q38, 'since': NOW - 1200, 'lastAt': None})
        self.assertNotIn('pay', data)
        self.assertEqual(self.checks, [])

    def test_manual_asks_the_budget_nothing(self):
        self.feed(Q38, NOW - 1500, NOW, 120, 100)
        self.feed(GEMMA, NOW - 1500, NOW, 40, 200)
        data = self.build({**state(), 'mode': 'observe'})
        self.assertEqual((data['budget'], self.checks), ({}, []))

    def test_a_darkbloom_list_of_three_pauses_the_rules(self):
        s = state()
        self.assertEqual(self.build(s, raw={'advertised_models': [GEMMA, Q38, QWEN]})['manyModels'], 3)
        self.assertEqual(self.build(s, raw={'advertised_models': [GEMMA]})['manyModels'], 0)

    def test_the_week_series(self):
        o = self.o
        o.state = state({QWEN: rule()})
        o.live, o.raw = {'account': 'acct', 'device': 'mac'}, {'advertised_models': [GEMMA]}
        o.candidates = lambda *a: [{'id': Q38, 'downloaded': True}, {'id': 'x', 'downloaded': False}]
        end = int(NOW // 600) * 600
        self.feed(Q38, end - 1800, end, 60, 100)  # the last three 10-minute bins at 0.6
        self.feed(Q38, end - 7 * 86400 - 3600, end - 7 * 86400 + 600, 10, 100)  # one bin at its start
        week = self.data.week_series(NOW)
        self.assertEqual((week['from'], week['step']), (end - 1008 * 600, 600))
        self.assertEqual(sorted(week['models']), sorted({GEMMA, Q38, QWEN, *sr.default_rules()}))
        q = week['models'][Q38]
        self.assertEqual(len(q), 1008)
        self.assertEqual(q[-3:], [0.6, 0.6, 0.6])
        self.assertEqual(q[0], 0.1)
        self.assertEqual(q[1:-3], [None] * 1004)
        self.assertEqual(week['models'][GEMMA], [None] * 1008)
        # Cached for 10 minutes: a new sample shows up only after that.
        self.feed(Q38, end - 7 * 86400 + 600, end - 7 * 86400 + 1200, 20, 100)
        self.assertEqual(self.data.week_series(NOW + 1)['models'][Q38][1], None)
        # No Manager evidence here: no own hours.
        self.assertEqual(week['own'], {})

    def test_the_week_sends_own_hours(self):
        o = self.o
        o.state = state({QWEN: rule()})
        o.live, o.raw = {'account': 'acct', 'device': 'mac'}, {'advertised_models': [GEMMA]}
        o.candidates = lambda *a: [{'id': Q38, 'downloaded': True}]
        end = int(NOW // 600) * 600
        hour = int((end - 3 * 3600) // 3600) * 3600
        minute = lambda at, usd: {'at': at, 'usd': usd, 'seconds': 60}
        earned = {
            # A full hour, a 20-minute hour (under half: left out) and one from before the week.
            Q38: {'minutes': [minute(hour + 60 * i, 0.001) for i in range(60)]
                  + [minute(hour + 3600 + 60 * i, 0.001) for i in range(20)]
                  + [minute(end - 8 * 86400, 0.5)]},
        }
        calls = []
        o.demand_auto = SimpleNamespace(
            evidence=lambda a, d, models, now: (calls.append((a, d)) or (earned, {}))
        )
        own = self.data.week_series(NOW)['own']
        self.assertEqual(calls, [('acct', 'mac')])
        self.assertEqual(list(own), [Q38])
        self.assertEqual(len(own[Q38]), 1)
        at, usd, warm = own[Q38][0]
        self.assertEqual(at, hour)
        self.assertAlmostEqual(usd, 0.06)
        self.assertAlmostEqual(warm, 1.0)
        # Evidence that fails: the week still comes, without own hours.
        o.demand_auto = SimpleNamespace(evidence=mock.Mock(side_effect=RuntimeError('db')))
        self.data.week_cache = (None, None)
        with self.assertLogs('bloom.switch_rules', 'ERROR'):
            self.assertEqual(self.data.week_series(NOW)['own'], {})


# --- too big for this Mac (model_fit) --------------------------------------------------------------

GPT = 'gpt-oss-20b'
# The live catalog's row, Oct 3 (test_model_fit.CATALOG): it needs about 18 GB beyond the reserve.
GPT_ROW = {'id': GPT, 'display_name': 'GPT-OSS 20B', 'size_gb': 12.104215835, 'total_size_bytes': 12104215835, 'min_ram_gb': 24, 'status': 'active', 'active': True}
TOO_BIG = 'Too big for this Mac: loading it needs about 22 GB of free memory, and a 24 GB Mac never has that much free.'


def gpt_context(now, memory=24, proven=(), current=GEMMA, pressure=1.2):
    """A rule-armed reading for gpt-oss-20b on a Mac with `memory` GB, whose own budget check
    (manager.admission) passes: only model_fit can say it never loads."""
    data = readings(now)
    data['models'][GPT] = sr.reading(flat(pressure, now - 20 * MINUTE, now), now)
    data['fit'] = {'memoryGB': memory, 'weights': {GPT: 12104215835 / 2**30 * 1.2}, 'proven': list(proven)}
    rows = [*tsx.rows(), {**tx.row(GPT, after=40, required=20), 'name': 'GPT-OSS 20B'}]
    return context(now, data, current=current, row_list=rows)


class TooBigTests(unittest.TestCase):
    def test_a_24_gb_mac_never_arms_gpt_oss_and_says_the_model_controls_words(self):
        s = state({GPT: rule()})
        d = decide(s, gpt_context(NOW))
        r = row_of(d, GPT)
        self.assertEqual((r['why'], r['eligible'], r['whyText']), ('too big', False, TOO_BIG))
        self.assertIsNone(d['target'])
        self.assertNotIn('GPT-OSS', d['reason'])  # quiet: it never changes, the page says why
        # Never, however long demand holds.
        for t in (NOW + 600, NOW + 3600):
            self.assertIsNone(decide(s, gpt_context(t), t)['target'])
        # 32 GB fits it: the rule arms as any other.
        self.assertEqual(row_of(decide(s, gpt_context(NOW, memory=32)), GPT)['why'], None)
        # Unknown memory or size never hides a model.
        self.assertIsNone(row_of(decide(s, gpt_context(NOW, memory=None)), GPT)['why'])

    def test_a_24_gb_mac_that_serves_or_served_gpt_oss_is_not_too_big(self):
        s = state({GPT: rule()})
        # Proven here (advertised, loaded or served before: RuleData.fit): the rule arms.
        d = decide(s, gpt_context(NOW, proven=[GPT]))
        self.assertEqual((row_of(d, GPT)['why'], d['target']), (None, GPT))
        # Serving it now: another model serves (away), never "too big".
        d = decide(s, gpt_context(NOW, current=GPT))
        self.assertEqual(row_of(d, GPT)['why'], 'away')
        self.assertIsNone(sr.too_big(GPT, {}, {'memoryGB': 24, 'weights': {GPT: 13.5}}, GPT))
        self.assertEqual(sr.too_big(GPT, {}, {'memoryGB': 24, 'weights': {GPT: 13.5}}, GEMMA), TOO_BIG)
        # No catalog weight: the row's memoryGB stands in.
        self.assertEqual(sr.too_big(GPT, {'memoryGB': 13.5}, {'memoryGB': 24}), TOO_BIG)


class TooBigDataTests(unittest.TestCase):
    """RuleData.fit and the page (RuleData.view): the same exemption as the model controls."""

    build = RuleDataTests.build

    def setUp(self):
        RuleDataTests.setUp(self)
        o = self.o
        o.catalog = [GPT_ROW, {'id': Q38}]  # no size for Q38: never called too big
        o.state = state({GPT: rule()})
        o.live = {'account': 'acct', 'device': 'mac', 'hardware': {'memoryTotalGB': 24}, 'provider': {'model': GEMMA}}
        o.raw = {'advertised_models': [GEMMA], 'warm_models': [GEMMA]}
        rows = [
            {'id': GEMMA, 'name': 'Gemma 4 26B', 'downloaded': True, 'available': True, 'memoryGB': 15},
            {'id': GPT, 'name': 'GPT-OSS 20B', 'downloaded': True, 'available': True, 'memoryGB': 13.5},
        ]
        o.candidates = lambda *a: copy.deepcopy(rows)

        def decision(now, settings, live, raw):
            ctx = gpt_context(now)
            ctx['switchRules']['fit'] = self.data.fit(live, raw, rows, list(sr.read(settings)['rules']), GEMMA, now)
            ruling = sr.evaluate(settings, ctx, None, now)
            return {'currentModel': GEMMA, 'manager': {'home': {'model': GEMMA, 'source': 'history'}, 'rules': sr.view(ruling)}}

        o.demand_decision = decision

    def gpt(self):
        return {m['id']: m for m in self.data.view(now=NOW)['models']}[GPT]

    def test_the_page_lists_it_as_unavailable_with_the_reason_and_keeps_the_rule(self):
        m = self.gpt()
        self.assertEqual((m['available'], m['reason'], m['why'], m['whyText']), (False, TOO_BIG, 'too big', TOO_BIG))
        self.assertEqual(m['rule'], rule())  # kept, but it never arms
        self.assertEqual((m['eligible'], m['state']), (False, 'blocked'))
        self.assertEqual(m['stateText'], 'Never switches: it can’t load on this Mac')
        # The rule turned off: still unavailable for the same reason (not "the rule is off").
        self.o.state = state({GPT: rule(allowed=False)})
        m = self.gpt()
        self.assertEqual((m['available'], m['why'], m['whyText'], m['state']), (False, 'too big', TOO_BIG, 'off'))

    def test_fit_reads_the_catalog_and_this_macs_own_proof(self):
        o = self.o
        fit = self.data.fit(o.live, o.raw, o.candidates(), [GPT, Q38], GEMMA, NOW)
        self.assertEqual((fit['memoryGB'], fit['proven']), (24, []))
        self.assertAlmostEqual(fit['weights'][GPT], 13.53, places=2)
        self.assertNotIn(Q38, fit['weights'])
        # Advertised or loaded here, or the provider serving it: proven, so not too big.
        for raw, live in (
            ({'advertised_models': [GPT]}, o.live),
            ({'warm_models': [GEMMA, GPT]}, o.live),
            ({}, {**o.live, 'provider': {'model': GPT}}),
        ):
            with self.subTest(raw=raw, live=live['provider']):
                self.assertEqual(self.data.fit(live, raw, o.candidates(), [GPT], GEMMA, NOW)['proven'], [GPT])
        # Served here before (the fit hold's own records), asked only for a model that is too big.
        asked = []
        o.guardian_budget = SimpleNamespace(served_here=lambda a, d, m, now: asked.append(m) or True)
        self.assertEqual(self.data.fit(o.live, o.raw, o.candidates(), [GPT, Q38], GEMMA, NOW)['proven'], [GPT])
        self.assertEqual(asked, [GPT])
        m = self.gpt()
        self.assertEqual((m['available'], m['why']), (True, None))
        # The engine's readings carry it for evaluate.
        self.assertIn('fit', self.build(o.state))

    def test_the_memory_falls_back_to_darkbloom_and_unknown_is_never_too_big(self):
        o = self.o
        fit = self.data.fit({}, {'capacity': {'total_memory_gb': 24}}, o.candidates(), [GPT], GEMMA, NOW)
        self.assertEqual(fit['memoryGB'], 24)
        o.live = {'account': 'acct', 'device': 'mac'}
        self.assertTrue(self.gpt()['available'])


class BudgetWordsTests(unittest.TestCase):
    """The restart budget's own reason on the page (final review of beta 52, finding 4): the
    Guardian's fit hold said "the restart limit says wait"."""

    def setUp(self):
        import guardian_fit

        RuleDataTests.setUp(self)
        self.text = guardian_fit.doesnt_fit_text(
            {'model': Q38, 'memoryGB': 24, 'needGB': 18.0, 'ceilingGB': 16.0, 'fits': []}, short=True
        )
        o = self.o
        o.state = state()
        o.live = {'account': 'acct', 'device': 'mac'}
        o.raw = {'advertised_models': [GEMMA]}
        rows = [
            {'id': GEMMA, 'name': 'Gemma 4 26B', 'downloaded': True, 'available': True},
            {'id': Q38, 'name': 'Qwen 3.8 27B', 'downloaded': True, 'available': True},
        ]
        o.candidates = lambda *a: copy.deepcopy(rows)
        self.refused = self.text

        def decision(now, settings, live, raw):
            ruling = sr.evaluate(settings, context(now, readings(now, budget={Q38: self.refused})), None, now)
            return {'currentModel': GEMMA, 'manager': {'home': {'model': GEMMA, 'source': 'history'}, 'rules': sr.view(ruling)}}

        o.demand_decision = decision

    def q38(self):
        return {m['id']: m for m in self.data.view(now=NOW)['models']}[Q38]

    def test_the_engine_row_carries_the_budgets_own_words(self):
        self.assertIn('doesn’t fit in this Mac’s memory', self.text)
        d = decide(state(), context(NOW, readings(NOW, budget={Q38: self.text})))
        r = row_of(d)
        self.assertEqual((r['why'], r['whyText'], r['budget']), ('restart budget', self.text, self.text))
        self.assertIn('but %s' % self.text.split(' (')[0].replace(Q38, 'Qwen 3.8 27B'), d['reason'])  # the status line, as before
        # No words of its own: the generic line.
        self.assertEqual(sr.why_text('restart budget'), 'the restart limit says wait')
        self.assertEqual(sr.why_text('restart budget', budget=True), 'the restart limit says wait')

    def test_the_page_shows_the_guardians_fit_hold_not_the_restart_limit(self):
        m = self.q38()
        self.assertEqual((m['why'], m['state']), ('restart budget', 'blocked'))
        self.assertEqual(m['whyText'], self.text)
        self.assertEqual(m['stateText'], 'Waiting: ' + self.text)
        self.assertNotIn('restart limit', m['stateText'])
        # The budget's own count limit shows in its own words too.
        self.refused = 'BloomGauge already restarted Darkbloom 4 times in the last 24 hours. It can again at 9:00 PM.'
        m = self.q38()
        self.assertEqual((m['whyText'], m['stateText']), (self.refused, 'Waiting: ' + self.refused))


# --- Go back now ---------------------------------------------------------------------------------------


class GoBackTests(unittest.TestCase):
    def control(self, m, mode='demand'):
        o = SimpleNamespace(
            lock=threading.RLock(),
            save=mock.Mock(),
            store=mock.Mock(),
            status=None,
            detail=None,
            state={'mode': mode, 'demandPolicy': policy(), 'manager': m, 'account': 'acct', 'device': 'mac'},
            catalog=[],
        )
        c = manager.ManagerControl.__new__(manager.ManagerControl)
        c.o = o
        return c

    def test_go_back_now_ends_a_rule_trip_and_holds_its_rule(self):
        c = self.control({'excursion': on_rule(NOW - 600)})
        self.assertEqual(c.end_excursion_now(NOW), Q38)
        trip = c.o.state['manager']['excursion']
        self.assertEqual((trip['endCode'], trip['endReason']), ('ended', 'you ended it'))
        self.assertIn('that rule waits 60 minutes before it switches again', c.o.detail)
        manager.finish_excursion(c.o.state['manager'], NOW + 120, 'returned home', 'ended')
        self.assertEqual(c.o.state['manager']['ruleHolds'], {Q38: NOW + 120 + 3600})
        # end-trial, the older name, does the same for a rule trip.
        c = self.control({'excursion': on_rule(NOW - 600)})
        self.assertEqual(c.end_trial(NOW), Q38)
        self.assertEqual(c.o.state['manager']['excursion']['endCode'], 'ended')

    def test_nothing_to_end(self):
        for m in ({}, {'excursion': {**on_rule(NOW - 600), 'kind': 'spike'}}):
            with self.subTest(m=m):
                with self.assertRaises(ValueError) as caught:
                    self.control(m).end_excursion_now(NOW)
                self.assertTrue(str(caught.exception).startswith('No trial or switch-rule trip is running.'))
                with self.assertRaises(ValueError) as caught:
                    self.control(m).end_trial(NOW)
                self.assertEqual(str(caught.exception), 'No trial is running.')

    def test_the_control_endpoint_takes_end_excursion(self):
        import optimizer_control

        control = optimizer_control.OptimizerControl.__new__(optimizer_control.OptimizerControl)
        control.o = SimpleNamespace(lock=threading.RLock(), manager=mock.Mock())
        control.requests, control.cache_lock, control.view, control.wake = [], threading.Lock(), {}, threading.Event()
        control.save = mock.Mock()
        control.snapshot = mock.Mock(return_value={'ok': True})
        request = str(uuid.uuid4())
        self.assertEqual(control.action({'action': 'end-excursion', 'requestId': request}), {'ok': True})
        control.o.manager.end_excursion_now.assert_called_once()
        control.action({'action': 'end-excursion', 'requestId': request})  # answered again, not repeated
        control.o.manager.end_excursion_now.assert_called_once()
        control.action({'action': 'end-trial', 'requestId': str(uuid.uuid4())})
        control.o.manager.end_trial.assert_called_once()
        with self.assertRaises(ValueError):
            control.action({'action': 'end-excursion', 'requestId': request, 'x': 1})


# --- the API -------------------------------------------------------------------------------------------

import test_remote  # noqa: E402  (after the pure tests: it starts servers per test)


class HTTPTests(test_remote.RemoteHTTPBase):
    """The Mac window and the owner's phone, with the same checks as the model controls, on a
    collector over a temporary data folder (never the installed app's)."""

    def setUp(self):
        super().setUp()
        self.collector = self.local.RequestHandlerClass.collector
        self.addCleanup(self.collector.history.close)
        self.addCleanup(self.collector.close)
        self.write = {
            **self.headers,
            'Content-Type': 'application/json',
            'X-Bloom-Action': 'switch-rules',
            'Origin': 'https://' + test_remote.HOST + ':8443',
        }
        self.mac = {'Content-Type': 'application/json', 'X-Bloom-Action': 'switch-rules'}

    def body(self, revision=0, **over):
        return json.dumps({'action': 'save', 'expectedRevision': revision, 'mode': 'custom', 'rules': {Q38: rule(1.4, 1, 20)}, **over}).encode()

    def get(self, server, path=sr.PATH, headers=None):
        with self.read(server, path, headers) as response:
            return json.load(response)

    def test_get_on_the_mac_and_the_owners_phone(self):
        for server, headers, remote in ((self.local, {}, False), (self.phone, self.headers, True)):
            view = self.get(server, headers=headers)
            self.assertEqual((view['saved'], view['mode'], view['revision'], view['remote']), (False, 'off', 0, remote))
            self.assertEqual(view['defaults'], sr.default_rules())
            self.assertEqual(view['choices']['grid'], list(sr.GRID))
            self.assertEqual(view['choices']['holds'], list(sr.HOLDS))
            self.assertTrue(view['canManage'])
            self.assertEqual(view['reason'], 'off')  # a new install: the Optimizer is Manual
            for key in ('models', 'costInputs', 'budget', 'policy', 'trip', 'lastTrip', 'managerLanes', 'homeNow', 'managerHome', 'holds'):
                self.assertIn(key, view)
            # The page's names (lib/switch-rules.ts readSwitchRules) for the shared inputs.
            inputs = view['costInputs']
            self.assertEqual(inputs['tails'], {'busy': 225.0, 'quiet': 375.0})
            self.assertEqual((inputs['tailsSource'], inputs['busyFrom'], inputs['switchCount'], inputs['since']), ('default', 0.5, 0, None))
            for key in ('homeFirstJobSeconds', 'homeRampMinutes', 'homeFailureChance', 'floorUsdPerMonth', 'epochsLost', 'darkMinutes'):
                self.assertIn(key, inputs)
            self.assertEqual((view['holds'], view['managerHome'], view['trip']), ({}, None, None))
            self.assertEqual(view['policy'], {'minRunMinutes': 30, 'maxSwitchesPerDay': 12, 'confirmationMinutes': 5})
            week = self.get(server, sr.WEEK_PATH, headers)
            self.assertEqual(week['step'], 600)
        self.denied(self.phone, sr.PATH, {**self.headers, 'Tailscale-User-Login': 'other@example.com'})

    def test_save_on_the_mac_then_a_stale_save_is_409(self):
        with self.read(self.local, sr.PATH, self.mac, self.body()) as response:
            view = json.load(response)
        self.assertEqual((view['saved'], view['revision'], view['source']), (True, 1, 'mac'))
        self.assertEqual(view['rules'], {Q38: rule(1.4, 1.0, 20)})
        saved_rules = self.collector.optimizer.state['switchRules']
        self.assertEqual((saved_rules['mode'], saved_rules['revision']), ('custom', 1))
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.read(self.local, sr.PATH, self.mac, self.body(revision=0))
        self.assertEqual(caught.exception.code, 409)
        self.assertEqual(json.load(caught.exception)['code'], 'stale')
        # A refusal in plain words is a 400.
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.read(self.local, sr.PATH, self.mac, self.body(revision=1, rules={Q38: rule(hold=5)}))
        self.assertEqual(caught.exception.code, 400)
        self.assertEqual(json.load(caught.exception)['error'], 'Hold for 10, 15, 20, 30 or 60 minutes.')
        # Standard ('manager') went with the home model in 1.66: refused in plain words.
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.read(self.local, sr.PATH, self.mac, self.body(revision=1, mode='manager'))
        self.assertEqual(caught.exception.code, 400)
        self.assertEqual(json.load(caught.exception)['error'], 'Choose Off or Custom rules.')
        # Off: no rules apply; the custom rules are kept for later.
        with self.read(self.local, sr.PATH, self.mac, self.body(revision=1, mode='off')) as response:
            view = json.load(response)
        self.assertEqual((view['mode'], view['revision'], view['rules']), ('off', 2, {Q38: rule(1.4, 1.0, 20)}))

    def test_phone_post_needs_owner_origin_action_header_and_a_small_body(self):
        for change in (
            {'Origin': 'null'},
            {'Origin': 'https://foreign.example'},
            {'Tailscale-User-Login': 'foreign@example.com'},
            {'X-Bloom-Action': 'model-slots'},
        ):
            with self.subTest(change=change):
                self.denied(self.phone, sr.PATH, {**self.write, **change}, self.body())
        no_origin = {k: v for k, v in self.write.items() if k != 'Origin'}
        self.denied(self.phone, sr.PATH, no_origin, self.body())
        self.assertNotIn('switchRules', self.collector.optimizer.state)
        big = self.body(note='x' * 9000)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.read(self.phone, sr.PATH, self.write, big)
        self.assertEqual(caught.exception.code, 400)
        with self.read(self.phone, sr.PATH, self.write, self.body()) as response:
            self.assertEqual(json.load(response)['source'], 'phone')

    def test_mac_post_needs_the_window_session(self):
        handler = self.local.RequestHandlerClass
        handler.session_token = 'secret'
        try:
            self.denied(self.local, sr.PATH, self.mac, self.body())
            with self.read(self.local, sr.PATH, {**self.mac, 'Cookie': 'bloom_session=secret'}, self.body()) as response:
                self.assertEqual(json.load(response)['revision'], 1)
        finally:
            handler.session_token = ''

    def test_setup_preview_offers_nothing(self):
        handler = self.local.RequestHandlerClass
        handler.setup_preview = True
        try:
            view = self.get(self.local)
            self.assertEqual((view['available'], view['reason'], view['canManage']), (False, 'setup-preview', False))
            self.denied(self.local, sr.PATH, self.mac, self.body())
        finally:
            handler.setup_preview = False
        self.assertNotIn('switchRules', self.collector.optimizer.state)


# --- Sep 29 replay: a rule on Qwen3.8 --------------------------------------------------------------------


class Sep29RuleReplayTests(unittest.TestCase):
    """Sep 29 2026 on the real public capacity feed (spike_sep29_fixture.json): Qwen3.8 jumped
    from ~0.15 to ~1.0-1.5 requests per warm Mac at 19:28 and held past 20:54. A rule "switch at
    0.75 for 20 minutes, back below 0.4" follows it; the Manager's own lanes never did."""

    START = tsx.SEP29_START
    SPIKE = tsx.SEP29_SPIKE
    END = tsx.SEP29_END

    @classmethod
    def setUpClass(cls):
        cls.data, cls.samples, _ = tsx.load_fixture()
        cls.home, cls.model = cls.data['models']

    def rules_data(self, now, paid=None, started=None):
        out = readings(now)
        out['models'] = {
            m: sr.reading([s for s in self.samples[m] if now - sr.SPAN_SECONDS - 60 < s[0] <= now], now)
            for m in (self.home, self.model)
        }
        if started is not None:
            out['paid'] = {'model': self.model, 'since': started, 'lastAt': paid}
        return out

    def context(self, now, data, current=None, **kw):
        rows = [{**tx.row(self.home, required=22), 'name': 'Gemma 4 26B'}, {**tx.row(self.model), 'name': 'Qwen 3.8 27B'}]
        ctx = tx.context(current=current or self.home, candidates=[tx.evidence(self.model, ratio=1.05)], rows=rows, **kw)
        ctx['home']['model'] = self.home
        ctx['switchRules'] = data
        return ctx

    def test_the_rule_follows_the_spike_and_stays_while_it_holds(self):
        s = tx.state()
        s['switchRules'] = saved({self.model: rule(0.75, 0.4, 20)})
        armed = started = ended = None
        streak = None
        now = self.START + 20 * MINUTE
        while now <= self.END:
            if started is None:
                d = decide(s, self.context(now, self.rules_data(now)), now)
                if d['target'] == self.model:
                    armed = armed or now
                    streak = streak or now
                    if now - streak >= 5 * MINUTE:  # the Manager's confirmation on steady ticks
                        started = now + 2 * MINUTE
                        trip = d['manager']['proposal']
                        s['manager']['excursion'] = {**on_rule(started, target=self.model, leftAt=now), 'evidence': trip['evidence']}
                else:
                    streak = None
            elif now >= started:
                ctx = self.context(now, self.rules_data(now, paid=now - 60, started=started), current=self.model, lastSwitchAt=started)
                d = decide(s, ctx, now)
                if d['manager']['action'] == 'end-excursion':
                    ended = now
                    break
            now += 30
        # Four 5-minute medians at or over 0.75 after 19:28 (the oldest half in the spike): armed
        # at 19:45:30; the switch command after the 5-minute check, warm two minutes later. It
        # stays through 20:54 (0.7-1.4 per warm Mac, never under 0.4 for 10 minutes).
        self.assertEqual(armed, self.SPIKE + 17 * MINUTE + 30)
        self.assertEqual(started, armed + 7 * MINUTE)
        self.assertIsNone(ended)

    def test_a_rule_over_the_spike_never_arms(self):
        s = tx.state()
        s['switchRules'] = saved({self.model: rule(2.0, 1.0, 10)})
        now = self.START + 20 * MINUTE
        while now <= self.END:
            self.assertIsNone(decide(s, self.context(now, self.rules_data(now)), now)['target'])
            now += 60


# --- a fake-Darkbloom journey -------------------------------------------------------------------------------


class FakeJourneyTests(unittest.TestCase):
    """A simulated M5 Pro 48 GB on gemma (fake_darkbloom), Manager on, a rule on qwen3.5-35b
    ("switch at 0.75 for 10 minutes, back below 0.4"): demand rises, BloomGauge switches by the
    rule, gets paid work, and goes home once demand drops back; each start is probed once."""

    def test_rule_switch_paid_work_back_below_and_one_probe_per_start(self):
        from fake_darkbloom import GEMMA as G, GPT, QWEN as Q, user_mac

        mac = user_mac(models=[G], preload=[G], traffic_seconds=60)
        self.addCleanup(mac.stop)
        mac.darkbloom.owner_api_key = 'owner-api-key'
        mac.restart_budget = True
        usual = {G: (30, 150), Q: (10, 60), GPT: (20, 80)}
        mac.network.demand = dict(usual)
        mac.launch()
        mac.app.launched_at = None  # beta 54's startup test request (test_switch_probe) is not this journey's
        mac.run(120)
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(20 * MINUTE, until=mac.holding), mac.app.detail)
        mac.run(30 * MINUTE)
        self.assertEqual(mac.raw()['advertised_models'], [G])
        # Saved from the page (the Mac's Save), through the engine's own RuleData.
        view = mac.app.manager.rules.action(
            {'action': 'save', 'expectedRevision': 0, 'mode': 'custom', 'rules': {Q: rule(0.75, 0.4, 10)}}, 'mac'
        )
        self.assertEqual(view['revision'], 1)
        mac.run(15 * MINUTE)
        self.assertEqual(mac.raw()['advertised_models'], [G])  # under its switch point
        rise = mac.clock.now
        mac.network.demand[Q] = (60, 60)  # 1.0 per warm Mac
        on = lambda: mac.raw().get('advertised_models') == [Q] and mac.holding()
        self.assertTrue(mac.run(40 * MINUTE, until=on), mac.app.detail)
        # Two 5-minute medians at or over 0.75, then the 5-minute final check. A restart took a
        # minute and a half to show a model; a live switch (1.64) takes under one, so this
        # bounds the decision with room for the move: never on one median (under 10 minutes).
        self.assertGreaterEqual(mac.clock.now - rise, 12 * MINUTE)
        trip = mac.app.state['manager']['excursion']
        self.assertEqual((trip['target'], trip['kind'], trip['evidence']['rule']), (Q, 'rule', rule(0.75, 0.4, 10)))
        switched = mac.clock.now
        mac.run(10 * MINUTE)
        # The page while away: the trip, its rule and where demand is now.
        view = mac.app.manager.rules.view()
        self.assertEqual((view['trip']['model'], view['trip']['rule']), (Q, rule(0.75, 0.4, 10)))
        self.assertEqual(
            {k: view['trip'][k] for k in ('home', 'switchAt', 'backBelow', 'holdMinutes')},
            {'home': G, 'switchAt': 0.75, 'backBelow': 0.4, 'holdMinutes': 10},
        )
        self.assertEqual(view['managerHome'], G)
        self.assertEqual(view['trip']['backFrom'], trip['startedAt'] + sr.WARM_SECONDS)
        model = {m['id']: m for m in view['models']}[Q]
        self.assertEqual((model['pressureNow'], model['rule'], model['why']), (1.0, rule(0.75, 0.4, 10), 'away'))
        self.assertEqual((model['state'], model['stateText']), ('away', 'Serving it now, by your rule'))
        self.assertEqual(model['cost']['firstJobSource'], 'default')
        self.assertEqual(view['budget']['voluntaryPerDay'], 4)
        self.assertIn('Now 1 request per warm Mac (back below 0.4).', mac.app.detail)
        probes = mac.events(('switch-probe',))
        self.assertEqual([(e[2], 'served' in e[3]) for e in probes], [(Q, True)], probes)
        self.assertTrue(any(at > switched for at in mac.darkbloom.paid))
        mac.network.demand[Q] = usual[Q]  # back to ~0.17 per warm Mac
        home = lambda: mac.raw().get('advertised_models') == [G] and mac.holding()
        self.assertTrue(mac.run(60 * MINUTE, until=home), mac.app.detail)
        last = mac.app.state['manager']['lastExcursion']
        self.assertEqual((last['target'], last['kind'], last['endCode']), (Q, 'rule', 'rule-back'))
        self.assertGreaterEqual(last['endingAt'] - trip['startedAt'], sr.WARM_SECONDS)
        self.assertNotIn(Q, mac.app.state['manager'].get('ruleHolds') or {})  # it paid: no hold
        mac.run(10 * MINUTE)
        self.assertEqual([r[1:] for r in mac.stall_requests], [('route', Q), ('route', G)])
        self.assertEqual(len(mac.events(('switch-probe',))), 2)
        # Both moves went through the restart budget (it records the switch and the way home).
        with mac.history.lock:
            who = [r[0] for r in mac.history.db.execute('SELECT who FROM guardian_decisions WHERE allowed=1 ORDER BY id')]
        self.assertEqual(who, ['optimizer.switch:excursion', 'optimizer.switch:home'])
        self.assertEqual(mac.errors, [])


if __name__ == '__main__':
    if '--write-cost-fixture' in sys.argv:
        COST_FIXTURE.write_text(json.dumps(cost_fixture(), indent=2) + '\n')
        print('wrote', COST_FIXTURE)
    else:
        unittest.main()
