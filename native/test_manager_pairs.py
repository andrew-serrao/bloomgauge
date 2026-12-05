"""Exact pairs in Recommended (PR #10, ported from the old home choice): a pair is weighed only on
this Mac's own proven pay for that exact pair (manager.pair_proven), never on its members' figures
added, and only while the restore's own memory check admits it now (ManagerControl.pair_rows). A
move to it is kind 'recommend', with every voluntary check."""

import copy
import json
import tempfile
import unittest
from unittest.mock import Mock, patch

import bloom_events
import manager
import optimizer
import recommend
import unpaid_builds
import test_manager as tm

LEAD = recommend.LEAD_SECONDS
PAIR = '@combo:["a","b"]'
GEMMA_PAIR = '@combo:["a","%s"]' % manager.GEMMA


def proof(**kw):
    """OptimizerStore.evidence's record for a pair that passes pair_proven."""
    return {
        'tested': True,
        'eligible': True,
        'bothWarmPercent': 97.0,
        'hours': 9.0,
        'jobs': 40,
        'days': 3,
        'blocks': 4,
        **kw,
    }


def est(usd, tier='own'):
    return {
        'usdPerHour': usd,
        'low': usd / 3,
        'high': usd * 3,
        'tier': tier,
        'label': 'Your recent pay' if tier == 'own' else 'Macs like yours',
        'switchable': tier != 'network',
        'asOf': tm.NOW - 300,
    }


FITS = {'afterUnloadGB': 200.0, 'requiredGB': 120.0, 'reserveGB': 25.6, 'weightsGB': 89.0}
SHORT = {'afterUnloadGB': 100.0, 'requiredGB': 120.0, 'reserveGB': 25.6, 'weightsGB': 89.0}


class PairProvenTests(unittest.TestCase):
    def test_tested_eligible_and_mostly_both_warm(self):
        self.assertTrue(manager.pair_proven(proof()))
        self.assertTrue(manager.pair_proven(proof(bothWarmPercent=90)))

    def test_anything_less_or_odd_is_not_proof(self):
        for bad in (
            proof(tested=False),
            proof(eligible=False),
            proof(eligible=1),  # not the store's True
            proof(bothWarmPercent=89.9),
            proof(bothWarmPercent=None),
            proof(bothWarmPercent=True),
            proof(bothWarmPercent=float('nan')),
            {k: v for k, v in proof().items() if k != 'bothWarmPercent'},
            None,
            [],
        ):
            self.assertFalse(manager.pair_proven(bad), bad)


class PickPairTests(unittest.TestCase):
    """recommend.pick and eligible with an admitted pair row."""

    ROWS = [
        {'id': 'a', 'available': True, 'downloaded': True},
        {'id': 'b', 'available': True, 'downloaded': True},
        {'id': PAIR, 'available': True, 'downloaded': True, 'pair': True},
    ]

    def pick(self, estimates, rows=None, current='a', selected=()):
        rows = self.ROWS if rows is None else rows
        return recommend.pick(estimates, rows, current, current, selected, None, None, tm.NOW)

    def test_an_admitted_pair_with_its_own_pay_can_be_recommended(self):
        r = self.pick({'a': est(0.010), 'b': est(0.012), PAIR: est(0.030)})
        self.assertEqual(r['model'], PAIR)
        self.assertIn(PAIR, [x['model'] for x in r['ranked']])

    def test_a_pair_is_never_priced_by_anything_but_its_own_pay(self):
        for tier in ('class', 'network'):
            r = self.pick({'a': est(0.010), 'b': est(0.012), PAIR: est(0.5, tier)})
            self.assertNotEqual(r['model'], PAIR, tier)
            self.assertNotIn(PAIR, [x['model'] for x in r['ranked']])

    def test_a_pair_key_without_an_admitted_row_is_not_weighed(self):
        rows = [*self.ROWS[:2], {'id': PAIR, 'available': True, 'downloaded': True}]
        r = self.pick({'a': est(0.010), 'b': est(0.012), PAIR: est(0.5)}, rows=rows)
        self.assertNotEqual(r['model'], PAIR)
        self.assertEqual(recommend.eligible(rows, 'a', ()), {'a', 'b'})

    def test_a_pair_needs_both_its_models_in_the_plan(self):
        self.assertIn(PAIR, recommend.eligible(self.ROWS, 'a', ['a', 'b']))
        self.assertNotIn(PAIR, recommend.eligible(self.ROWS, 'a', ['a']))

    def test_without_a_pair_figure_nothing_adds_its_members(self):
        # Two members paying 1.0¢ and 1.2¢ alone say nothing about the pair: no pair figure, no pair.
        r = self.pick({'a': est(0.010), 'b': est(0.012)})
        self.assertNotEqual(r['model'], PAIR)
        self.assertNotIn(PAIR, [x['model'] for x in r['ranked']])


class ManagerPairTests(tm.Harness):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        bloom_events.reset(log_dir=tmp.name, clock=lambda: self.now)
        self.addCleanup(bloom_events.reset)
        self.estimates = {'a': est(0.008), 'b': est(0.010), PAIR: est(0.030)}
        original = recommend.gather
        self.addCleanup(setattr, recommend, 'gather', original)
        self.gathered = []

        def gather(o, account, device, models, now):
            self.gathered.append(list(models))
            return {m: copy.deepcopy(self.estimates.get(m)) for m in models}

        recommend.gather = gather
        self.earned = {
            'a': {'minutes': tm.minutes(0.108, 96, self.now)},
            'b': {'minutes': tm.minutes(0.12, 96, self.now)},
            PAIR: proof(),
        }
        self.o.demand_auto.evidence = Mock(side_effect=lambda *a: (self.earned, {}))
        self.o.selection_budget = Mock(return_value=dict(FITS))
        self.o.purge_credit = Mock(return_value=0)
        self.o.combo_config_error = Mock(return_value=None)
        self.rows = [dict(tm.row('a'), downloaded=True), dict(tm.row('b'), downloaded=True)]

    def decide(self, offset, current='a', state=None):
        now = self.now + offset
        raw = {**self.o.raw, 'advertised_models': [current]}
        view = {**tm.base_view(), 'currentModel': current, 'policy': tm.policy()}
        d = self.o.manager.decide(
            view, copy.deepcopy(state or self.o.state), self.o.live, raw, self.rows, now
        )
        self.o.manager.remember(d, now)
        return d

    def pairs(self, settings=None):
        return self.o.manager.pair_rows(
            settings or self.o.state, self.o.live, self.o.raw, self.rows, 'a', tm.policy(), tm.NOW
        )

    def test_a_proven_pair_that_fits_moves_by_the_checked_lane_after_the_lead(self):
        d = self.decide(0)
        self.assertIsNone(d['target'])
        self.assertIn('%s is now recommended' % manager.readable(PAIR), d['reason'])
        self.assertIsNone(self.decide(LEAD - 60)['target'])
        d = self.decide(LEAD + 60)
        self.assertEqual((d['target'], d['kind']), (PAIR, recommend.KIND))
        self.assertEqual(d['manager']['action'], 'move')
        saved = self.o.state['manager']
        self.assertEqual(saved['recommended']['target']['model'], PAIR)
        # Recommended weighed the pair from its own estimate, in the same read as the models.
        self.assertTrue(any(PAIR in models for models in self.gathered))
        json.dumps(d['manager'], allow_nan=False)

    def test_serving_it_reads_as_the_recommended_model(self):
        self.decide(0)
        self.decide(LEAD + 60)
        d = self.decide(LEAD + 120, current=PAIR)
        self.assertIsNone(d['target'])
        self.assertTrue(d['reason'].startswith('Running the recommended model'), d['reason'])

    def test_the_rows_are_admitted_like_a_restore(self):
        rows = self.pairs()
        self.assertEqual([r['id'] for r in rows], [PAIR])
        self.assertTrue(rows[0]['pair'])
        self.assertIsNone(manager.admission(rows[0], tm.policy()))
        self.o.selection_budget.assert_called_with(PAIR, self.o.live, self.o.raw)

    def test_no_pair_without_its_own_proof(self):
        for record in (proof(tested=False), proof(eligible=False), proof(bothWarmPercent=60)):
            self.earned[PAIR] = record
            self.assertEqual(self.pairs(), [], record)
        del self.earned[PAIR]
        self.assertEqual(self.pairs(), [])  # members' own pay alone never makes one

    def test_no_pair_that_does_not_fit_now(self):
        self.o.selection_budget.return_value = dict(SHORT)
        self.assertEqual(self.pairs(), [])
        self.o.selection_budget.return_value = None  # memory can't be read: none either
        self.assertEqual(self.pairs(), [])

    def test_the_file_cache_credit_counts_as_it_does_for_a_restore(self):
        self.o.selection_budget.return_value = {**SHORT, 'afterUnloadGB': 117.0}
        self.assertEqual(self.pairs(), [])
        self.o.purge_credit.return_value = 8.0
        rows = self.pairs()
        self.assertEqual([r['id'] for r in rows], [PAIR])
        self.assertTrue(rows[0]['loadBudget']['fitsAfterClearing'])

    def test_no_credit_when_dispatch_would_withhold_it(self):
        # Optimizer.credit_budget, as every row's: the pressure after the load, or Darkbloom's
        # own memory figures disagreeing (G10), leave the move to clearing out.
        self.o.selection_budget.return_value = {**SHORT, 'afterUnloadGB': 117.0}
        self.o.purge_credit.return_value = 8.0
        with patch.object(optimizer, 'credit_fits', return_value=False):
            self.assertEqual(self.pairs(), [])
        self.o.memory_disputed = Mock(return_value=True)
        self.assertEqual(self.pairs(), [])

    def test_no_pair_holding_a_model_held_back_or_unpaid(self):
        state = copy.deepcopy(self.o.state)
        state.setdefault('manager', {})['blocked'] = {'a': tm.NOW + 600}  # its last load failed
        self.assertEqual(self.pairs(state), [])
        with patch.object(unpaid_builds, 'of', return_value=frozenset({'b'})):
            self.assertEqual(self.pairs(), [])
        with patch.object(unpaid_builds, 'of', side_effect=RuntimeError('feed')):
            with self.assertLogs('bloom.manager', 'ERROR'):
                self.assertEqual(self.pairs(), [])

    def test_no_pair_the_manager_could_not_hold_or_holds_back(self):
        self.earned[GEMMA_PAIR] = proof()
        self.rows.append(dict(tm.row(manager.GEMMA), downloaded=True))
        state = {**copy.deepcopy(self.o.state), 'models': ['a', 'b', manager.GEMMA]}
        self.assertEqual([r['id'] for r in self.pairs(state)], [PAIR])  # Gemma serves alone
        state.setdefault('manager', {})['blocked'] = {PAIR: tm.NOW + 600}
        self.assertEqual(self.pairs(state), [])

    def test_no_pair_the_provider_settings_cannot_hold(self):
        self.o.combo_config_error.return_value = 'Models held at once is 1.'
        self.assertEqual(self.pairs(), [])

    def test_no_pair_outside_the_plan_or_with_a_member_not_downloaded(self):
        state = {**copy.deepcopy(self.o.state), 'models': ['a']}
        self.assertEqual(self.pairs(state), [])
        self.rows[1]['downloaded'] = False
        self.assertEqual(self.pairs(), [])

    def test_a_failed_read_leaves_pairs_out(self):
        self.o.demand_auto.evidence = Mock(side_effect=RuntimeError('db locked'))
        with self.assertLogs('bloom.manager', 'ERROR'):
            self.assertEqual(self.pairs(), [])
        self.o.demand_auto.evidence = Mock(return_value=(self.earned, {}))
        self.o.selection_budget.side_effect = RuntimeError('odd reading')
        with self.assertLogs('bloom.manager', 'ERROR'):
            self.assertEqual(self.pairs(), [])

    def test_without_proven_pairs_it_decides_as_before(self):
        self.earned.pop(PAIR)
        self.estimates['b'] = est(0.020)  # the pair's estimate is still there: never read
        self.decide(0)
        d = self.decide(LEAD + 60)
        self.assertEqual((d['target'], d['kind']), ('b', recommend.KIND))
        self.o.selection_budget.assert_not_called()


if __name__ == '__main__':
    unittest.main()
