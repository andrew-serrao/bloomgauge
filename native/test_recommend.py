"""Recommended (recommend.py): which model it names, the switch cost that keeps the serving model
on a tie, its steadiness, what the view carries and what events.log says. Step 1 only shows it:
DecisionTests checks the Manager decides the same with and without it."""

import json
import contextlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import bloom_events
import expected_source
import recommend

NOW = 1793000000.0
GEMMA = 'gemma-4-26b-qat-4bit'
QWEN9 = 'Qwen3.5-9B'
QWEN36 = 'qwen3.6-35b-a3b-vl-mtp-mxfp8'
BONSAI = 'EigenLabs/Ternary-Bonsai-2-9B-MLX-2bit'
PAIR = '@combo:["Qwen3.5-9B","gemma-4-26b-qat-4bit"]'
GATHER = recommend.gather  # the real one (expected_source's): RecommenderTests patches the module's


def row(model, available=True, downloaded=True, retired=False):
    return {'id': model, 'available': available, 'downloaded': downloaded, 'retired': retired}


def est(usd, tier='own'):
    return {
        'usdPerHour': usd,
        'low': usd / 3,
        'high': usd * 3,
        'tier': tier,
        'label': {'own': 'Your recent pay', 'class': 'Macs like yours'}.get(tier, 'Rough estimate'),
        'switchable': tier != 'network',
        'asOf': NOW - 300,
    }


ROWS = [row(GEMMA), row(QWEN9), row(QWEN36)]


def pick(estimates, current=GEMMA, home=GEMMA, rows=ROWS, selected=(), previous=None, x=None):
    return recommend.pick(estimates, rows, current, home, selected, previous, x, NOW)


class EligibleTests(unittest.TestCase):
    def test_only_loadable_downloaded_single_models_in_the_plan(self):
        rows = [
            row(GEMMA),
            row(QWEN9, downloaded=False),  # decision 3: never one that isn't downloaded
            row(QWEN36, available=False),  # the Manager's fit rule says it never loads here
            row(BONSAI, retired=True),
            row(PAIR),
        ]
        self.assertEqual(recommend.eligible(rows, None, ()), {GEMMA})
        self.assertEqual(recommend.eligible([row(GEMMA), row(QWEN9)], None, [QWEN9]), {QWEN9})

    def test_the_serving_model_always_counts(self):
        rows = [row(GEMMA), row(QWEN9, downloaded=False)]
        self.assertEqual(recommend.eligible(rows, QWEN9, [GEMMA]), {GEMMA, QWEN9})
        self.assertEqual(recommend.eligible(rows, PAIR, ()), {GEMMA, PAIR})


class PickTests(unittest.TestCase):
    def test_the_best_paying_model_is_recommended(self):
        r = pick({GEMMA: est(0.008), QWEN9: est(0.020), QWEN36: est(0.004)})
        self.assertEqual(r['model'], QWEN9)
        self.assertFalse(r['agrees'])
        self.assertEqual(r['home']['model'], GEMMA)
        self.assertEqual(r['home']['usdPerHour'], 0.008)
        self.assertEqual(r['currentModel'], GEMMA)
        self.assertEqual(r['gainPercent'], 150)
        self.assertGreater(r['costUsd'], 0)
        self.assertGreater(r['paybackMinutes'], 0)
        self.assertEqual([x['model'] for x in r['ranked']], [QWEN9, GEMMA, QWEN36])
        self.assertTrue(r['ranked'][1]['serving'])
        self.assertEqual(r['since'], NOW)
        self.assertEqual(r['tier'], 'own')

    def test_serving_wins_a_near_tie_because_moving_costs(self):
        r = pick({GEMMA: est(0.0100), QWEN9: est(0.0101)})
        self.assertEqual(r['model'], GEMMA)
        self.assertTrue(r['agrees'])
        self.assertIsNone(r['gainPercent'])
        self.assertIsNone(r['costUsd'])
        self.assertIsNone(r['paybackMinutes'])
        self.assertTrue(r['serving'])

    def test_a_network_estimate_is_never_a_reason_to_switch(self):
        r = pick({GEMMA: est(0.005), QWEN36: est(0.5, 'network')})
        self.assertEqual(r['model'], GEMMA)
        self.assertNotIn(QWEN36, [x['model'] for x in r['ranked']])
        # ...but it stands while that model serves
        r = pick({GEMMA: est(0.005), QWEN36: est(0.02, 'network')}, current=QWEN36)
        self.assertEqual(r['model'], QWEN36)
        self.assertEqual(r['tier'], 'network')

    def test_a_model_not_weighed_that_pays_more_says_why(self):
        # Oct 30: Qwen 3.5 35B A3B showed 15¢/h Rough and wasn't in the list, with no reason given
        rows = ROWS + [row(BONSAI, downloaded=False), row(PAIR)]
        r = pick(
            {
                GEMMA: est(0.002),
                QWEN36: est(0.15, 'network'),
                QWEN9: est(0.001, 'network'),  # pays less than what serves: not listed
                BONSAI: est(0.03),
                PAIR: est(0.5, 'network'),  # a pair is never one to switch to
            },
            rows=rows,
        )
        self.assertEqual(
            [(s['model'], s['why'], s['label']) for s in r['skipped']],
            [(QWEN36, 'rough', 'Rough estimate'), (BONSAI, 'download', 'Your recent pay')],
        )
        self.assertEqual(r['skipped'][0]['usdPerHour'], 0.15)

    def test_a_wave_or_held_model_says_so_not_rough(self):
        waves = {QWEN9: {**est(0.05), 'switchable': False, 'skip': 'wave'}}
        held = {QWEN36: {**est(0.04, 'network'), 'switchable': False, 'skip': 'held'}}
        r = pick({GEMMA: est(0.002), **waves, **held})
        self.assertEqual([(s['model'], s['why']) for s in r['skipped']], [(QWEN9, 'wave'), (QWEN36, 'held')])
        self.assertEqual(pick({GEMMA: est(0.002), QWEN9: est(0.05)})['skipped'], [])

    def test_a_class_estimate_can_be_recommended(self):
        r = pick({GEMMA: est(0.005), QWEN36: est(0.03, 'class')})
        self.assertEqual(r['model'], QWEN36)
        self.assertEqual(r['label'], 'Macs like yours')

    def test_none_without_an_estimate_it_may_name(self):
        self.assertIsNone(pick({}))
        self.assertIsNone(pick({GEMMA: None, QWEN9: {'usdPerHour': float('nan')}}))
        self.assertIsNone(pick({BONSAI: est(1.0)}, current=None))  # not a row here
        self.assertIsNone(pick(None))

    def test_no_serving_model_means_no_switch_cost(self):
        r = pick({GEMMA: est(0.010), QWEN9: est(0.0101)}, current=None)
        self.assertEqual(r['model'], QWEN9)
        self.assertIsNone(r['currentModel'])
        self.assertIsNone(r['gainPercent'])

    def test_home_is_shown_beside_it_even_without_its_own_estimate(self):
        r = pick({QWEN9: est(0.02)}, current=QWEN9, home=GEMMA)
        self.assertEqual(r['home'], {'model': GEMMA})
        self.assertFalse(r['agrees'])
        self.assertIsNone(pick({QWEN9: est(0.02)}, current=QWEN9, home=None)['home'])

    def test_it_stays_until_a_challenger_scores_sticky_times_as_much(self):
        first = pick({GEMMA: est(0.010), QWEN9: est(0.030)})
        self.assertEqual(first['model'], QWEN9)
        previous = {'model': QWEN9, 'since': NOW - 600}
        # QWEN36 now pays a little more than QWEN9: not enough to take over
        r = pick({GEMMA: est(0.010), QWEN9: est(0.030), QWEN36: est(0.033)}, previous=previous)
        self.assertEqual(r['model'], QWEN9)
        self.assertEqual(r['since'], NOW - 600)
        self.assertEqual([x['model'] for x in r['ranked']][:2], [QWEN36, QWEN9])
        # ...clearly more takes over, and its clock starts now
        r = pick({GEMMA: est(0.010), QWEN9: est(0.030), QWEN36: est(0.050)}, previous=previous)
        self.assertEqual(r['model'], QWEN36)
        self.assertEqual(r['since'], NOW)

    def test_a_thin_class_challenger_needs_the_standard_guards_bigger_lead(self):
        # #143's expected_source.lead: Recommended asks the same lead as Standard and the veto
        previous = {'model': QWEN9, 'since': NOW - 600}
        lead = lambda e: 1.875 if e.get('tier') == 'class' else 1.25
        with mock.patch.object(expected_source, 'lead', lead, create=True):
            thin = {GEMMA: est(0.010), QWEN9: est(0.030), QWEN36: est(0.050, 'class')}
            self.assertEqual(pick(thin, previous=previous)['model'], QWEN9)
            r = pick({GEMMA: est(0.010), QWEN9: est(0.030), QWEN36: est(0.050)}, previous=previous)
            self.assertEqual(r['model'], QWEN36)

    def test_a_first_look_asks_the_same_lead_against_what_serves(self):
        # lane 6's repro: no standing pick (right after an install) and a thin class challenger
        lead = lambda e: 1.875 if e.get('tier') == 'class' else 1.25
        with mock.patch.object(expected_source, 'lead', lead, create=True):
            r = pick({GEMMA: est(0.030), QWEN36: est(0.038, 'class')})
            self.assertEqual(r['model'], GEMMA)
            gone = {'model': QWEN9, 'since': NOW - 600}  # the standing pick dropped out
            r = pick({GEMMA: est(0.030), QWEN36: est(0.038, 'class')}, previous=gone)
            self.assertEqual(r['model'], GEMMA)
            r = pick({GEMMA: est(0.030), QWEN36: est(0.080, 'class')})
            self.assertEqual(r['model'], QWEN36)

    def test_nothing_is_recommended_while_what_serves_has_no_estimate(self):
        self.assertIsNone(pick({QWEN9: est(0.030), QWEN36: est(0.050)}, current=GEMMA))
        self.assertEqual(pick({QWEN9: est(0.030)}, current=None)['model'], QWEN9)
        # a pair serving has no estimate of its own (they are per single model): silent too
        rows = ROWS + [row(PAIR)]
        self.assertIsNone(pick({GEMMA: est(0.010), QWEN9: est(0.030)}, current=PAIR, rows=rows))

    def test_a_standing_recommendation_that_no_longer_qualifies_gives_way(self):
        previous = {'model': QWEN9, 'since': NOW - 600}
        rows = [row(GEMMA), row(QWEN9, available=False), row(QWEN36)]
        r = pick(
            {GEMMA: est(0.010), QWEN9: est(0.5), QWEN36: est(0.011)}, rows=rows, previous=previous
        )
        self.assertEqual(r['model'], GEMMA)
        self.assertEqual(r['since'], NOW)

    def test_a_pair_serving_is_compared_but_never_recommended_when_not_serving(self):
        rows = ROWS + [row(PAIR)]
        r = pick({PAIR: est(0.02), GEMMA: est(0.01)}, current=GEMMA, rows=rows)
        self.assertEqual(r['model'], GEMMA)
        r = pick({PAIR: est(0.02), GEMMA: est(0.01)}, current=PAIR, rows=rows)
        self.assertEqual(r['model'], PAIR)

    def test_the_view_is_json_safe(self):
        import json

        r = pick({GEMMA: est(0.008), QWEN9: est(0.020)})
        json.dumps(r, allow_nan=False)


class MoveCostTests(unittest.TestCase):
    def test_nothing_is_lost_without_a_serving_model_or_its_pay(self):
        self.assertEqual(recommend.move_cost(QWEN9, 0.02, None, None, None), 0.0)
        self.assertEqual(recommend.move_cost(QWEN9, 0.02, GEMMA, None, None), 0.0)

    def test_the_way_there_of_the_round_trip(self):
        x = {'memoryGB': 48, 'deadSeconds': {QWEN9: 60}, 'firstJobTailSeconds': {QWEN9: 0}}
        quick = recommend.move_cost(QWEN9, 0.02, GEMMA, 0.01, x)
        slow = recommend.move_cost(QWEN9, 0.02, GEMMA, 0.01, {**x, 'deadSeconds': {QWEN9: 900}})
        self.assertGreater(quick, 0)
        self.assertGreater(slow, quick)
        import excursions

        parts = excursions.switch_cost_parts(
            QWEN9, 0.02, 0.01, excursions.failure_chance(QWEN9, None, 48, False), 48, GEMMA,
            {QWEN9: 60}, 0.0, {QWEN9: 0},
        )  # fmt: skip
        self.assertAlmostEqual(quick, parts['go'] + parts['base'] / 2 + parts['fail'])
        # one way only: less than the Standard rule's round trip
        self.assertLess(quick, sum(parts[k] for k in excursions.COST_PARTS))


class DecisionTests(unittest.TestCase):
    def test_the_manager_decides_the_same_with_or_without_it(self):
        import json

        import manager
        import test_manager as tm

        state = {'mode': 'demand', 'demandPolicy': tm.policy()}
        for current in ('a', 'b', None):  # holding home, going home, nothing serving
            plain = manager.decide(tm.base_view(), state, tm.context(current), NOW)
            shown = tm.context(current)
            shown['recommended'] = {'model': 'b', 'usdPerHour': 0.5}
            d = manager.decide(tm.base_view(), state, shown, NOW)
            self.assertEqual(d['manager']['recommended'], shown['recommended'])
            d['manager']['recommended'] = None
            self.assertEqual(json.dumps(d, sort_keys=True), json.dumps(plain, sort_keys=True))


class FakeOptimizer:
    pass


class RecommenderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        bloom_events.reset(log_dir=self.dir, clock=lambda: NOW)
        self.addCleanup(bloom_events.reset)
        expected_source.reset()
        self.addCleanup(expected_source.reset)
        self.calls = []
        self.estimates = {GEMMA: est(0.008), QWEN9: est(0.020)}
        original = recommend.gather
        self.addCleanup(setattr, recommend, 'gather', original)
        recommend.gather = lambda o, a, d, models, now: (
            self.calls.append((a, d, tuple(models), now)) or self.estimates
        )
        self.r = recommend.Recommender()

    def lines(self):
        path = Path(self.dir) / 'events.log'
        return path.read_text().splitlines() if path.exists() else []

    def look(self, now=NOW, current=GEMMA):
        return self.r.look(FakeOptimizer(), 'acct', 'dev', ROWS, current, GEMMA, (), None, now)

    def test_keeps_the_standing_model(self):
        first = self.look()
        self.assertEqual(first['model'], QWEN9)
        self.assertEqual(self.calls[0][2], tuple(sorted([GEMMA, QWEN9, QWEN36])))
        self.estimates = {GEMMA: est(0.008), QWEN9: est(0.020), QWEN36: est(0.022)}
        again = self.look(NOW + 61)
        self.assertEqual(again['model'], QWEN9)
        self.assertEqual(again['since'], NOW)

    def test_the_call_comes_with_advice_and_is_kept_once_per_window(self):
        found = self.look()
        self.assertEqual(found['advice']['kind'], 'switch')
        self.assertEqual(found['advice']['model']['model'], QWEN9)
        self.assertEqual(found['advice']['other']['model'], GEMMA)
        self.assertIn(found['advice']['label'], ('likely', 'leaning', 'tossup'))
        self.assertEqual(len(found['calls']), 1)
        self.assertTrue(self.r.book.dirty)
        again = self.look(NOW + 61)
        self.assertEqual(len(again['calls']), 1)
        json.dumps(again)
        calls = [l for l in self.lines() if ' advice.call ' in l]
        self.assertEqual(len(calls), 1)
        self.assertIn('kind=switch', calls[0])
        self.assertIn('mine=200 theirs=80', calls[0])  # 2.0¢/h and 0.8¢/h in hundredths
        self.assertIn('held=no', calls[0])

    def test_recommended_skips_a_model_the_manager_holds_back(self):
        # Oct 30: Recommended named a held-back Qwen 3.6 35B A3B, the Manager would not move to
        # it, and the Mac sat on Gemma at 0.2¢/h while Nemotron paid 1.2¢/h.
        self.estimates = {GEMMA: est(0.008), QWEN9: est(0.020), QWEN36: est(0.030)}
        found = self.r.look(
            FakeOptimizer(), 'acct', 'dev', ROWS, GEMMA, GEMMA, (), None, NOW,
            blocked={QWEN36: NOW + 3600, QWEN9: NOW - 1},
        )  # fmt: skip
        self.assertEqual(found['model'], QWEN9)
        self.assertNotIn(QWEN36, [r['model'] for r in found['ranked']])
        self.assertEqual(found['advice']['kind'], 'switch')
        self.assertEqual(found['advice']['model']['model'], QWEN9)

    def test_a_graded_call_is_logged_once(self):
        self.look()
        pending = self.r.book.pending()

        def grade(own, peers, now):
            for c in pending:
                c['grade'] = {'right': False, 'netUsd': -0.0012, 'pay': [0.009, 0.0107]}

        self.r.book.grade = grade
        own_hours = recommend.own_hours
        self.addCleanup(setattr, recommend, 'own_hours', own_hours)
        recommend.own_hours = lambda *a: {}
        self.look(NOW + 5 * 3600)
        self.look(NOW + 5 * 3600 + 61)
        grades = [l for l in self.lines() if ' advice.grade ' in l]
        self.assertEqual(len(grades), 1)
        self.assertIn('result=wrong', grades[0])
        self.assertIn('net=12', grades[0])

    def test_held_advice_says_so(self):
        found = self.r.look(FakeOptimizer(), 'acct', 'dev', ROWS, GEMMA, GEMMA, (), None, NOW, held=True)
        self.assertTrue(found['advice']['held'])

    def test_a_model_in_a_pay_wave_is_not_named_the_next_best_is(self):
        # Oct 29: Qwen 3.5 9B was named while in a near-zero pay wave, and the Manager held the
        # Mac on a model paying far less instead of moving to the next best.
        self.estimates = {GEMMA: est(0.003), QWEN9: est(0.042), QWEN36: est(0.040)}
        waves = {'models': {QWEN9: {'on': True, 'completion': 312, 'usual': 2400}}}
        found = self.r.look(
            FakeOptimizer(), 'acct', 'dev', ROWS, GEMMA, GEMMA, (), None, NOW, waves=waves
        )
        self.assertEqual(found['model'], QWEN36)
        self.assertNotIn(QWEN9, [r['model'] for r in found['ranked'] if r['switchable']])
        # The serving model in a wave is still priced (there is nothing to move off it for).
        found = self.r.look(
            FakeOptimizer(), 'acct', 'dev', ROWS, QWEN9, GEMMA, (), None, NOW + 61, waves=waves
        )
        self.assertIsNotNone(found)
        # Once the wave ends it can be named again.
        self.r = recommend.Recommender()
        found = self.r.look(FakeOptimizer(), 'acct', 'dev', ROWS, GEMMA, GEMMA, (), None, NOW)
        self.assertEqual(found['model'], QWEN9)

    def test_reads_expected_pay_once_a_minute_through_the_shared_snapshot(self):
        recommend.gather = GATHER  # expected_source's snapshot, shared with the Standard guard
        reads = []

        class Pay:
            @staticmethod
            def gather(db, account, device, models, earned, until, pricing, network):
                reads.append(list(models))
                return {m: est(0.020 if m == QWEN9 else 0.008) for m in models}

        class Auto:
            @staticmethod
            def evidence(account, device, models, at):
                return {}, {}

        o = FakeOptimizer()
        o.demand_auto, o.store = Auto(), object()
        o.expected_pay_inputs = lambda: (None, None)
        view = type('View', (), {'h': type('H', (), {'db': None})()})()
        with (
            mock.patch.object(expected_source, 'expected_pay', Pay),
            mock.patch.object(
                expected_source, 'read_view', lambda store: contextlib.nullcontext(view)
            ),
        ):
            look = lambda now: self.r.look(o, 'acct', 'dev', ROWS, GEMMA, GEMMA, (), None, now)
            self.assertEqual(look(NOW)['model'], QWEN9)
            look(NOW + 30)
            self.assertEqual(len(reads), 1)
            look(NOW + expected_source.LOOK_SECONDS + 1)
            self.assertEqual(len(reads), 2)

    def test_events_say_when_it_changes_and_once_an_hour(self):
        self.look()
        self.look(NOW + 61)
        lines = self.lines()
        change = [line for line in lines if ' recommend.change ' in line]
        hour = [line for line in lines if ' recommend.hour ' in line]
        self.assertEqual(len(change), 1)
        self.assertEqual(len(hour), 1)
        self.assertIn(f'model={QWEN9} tier=own home={GEMMA} agree=no', change[0])
        self.assertIn(f'serving={GEMMA}', hour[0])
        self.assertIn('gain=150', hour[0])
        self.assertNotIn('$', '\n'.join(lines))
        self.assertNotIn('0.02', '\n'.join(lines))  # never an amount

    def test_no_inputs_no_recommendation(self):
        recommend.gather = lambda *a: None
        self.assertIsNone(
            recommend.Recommender().look(
                FakeOptimizer(), 'a', 'd', ROWS, GEMMA, GEMMA, (), None, NOW
            )
        )

    def test_gather_needs_the_collectors_inputs(self):
        o = FakeOptimizer()
        self.assertIsNone(GATHER(o, 'acct', 'dev', [GEMMA], NOW))
        o.expected_pay_inputs = lambda: (None, None)
        self.assertIsNone(GATHER(o, '', 'dev', [GEMMA], NOW))
        self.assertIsNone(GATHER(o, 'acct', '', [GEMMA], NOW))


if __name__ == '__main__':
    unittest.main()


class SourceTagTests(unittest.TestCase):
    """Each listed estimate carries the ladder step behind it for the app's source tag
    (lib/estimate-source.ts): `paid` for Macs like yours' real pay, `ownWeight` for a blend."""

    def test_paid_and_blend_ride_along_with_the_tier(self):
        own = {**est(0.05), 'basis': {'source': 'own', 'ownWeight': 0.7}}
        shared = {**est(0.04, 'class'), 'basis': {'source': 'shared'}}
        listed = {**est(0.03, 'class'), 'basis': {'source': 'class'}}
        found = pick({GEMMA: own, QWEN9: shared, QWEN36: listed})
        by = {r['model']: r for r in found['ranked']}
        self.assertEqual((by[GEMMA]['paid'], by[GEMMA]['ownWeight']), (False, 0.7))
        self.assertEqual(by[QWEN9]['paid'], True)
        self.assertEqual(by[QWEN36]['paid'], False)
        self.assertNotIn('ownWeight', by[QWEN9])
