"""What BloomGauge shows about each model (view), paid-rate estimates, the saved policy and the
run ledger. The Manager's decisions are tested in test_manager*.py."""

import unittest
import network_supply_demand
from history import History
from optimizer_store import OptimizerStore
from demand_optimizer import (
    DemandOptimizer,
    POLICY,
    RETIRED,
    policy,
    repaired_policy,
    view,
    estimate,
    switch_seconds,
)
from demand_optimizer import FIRST_JOB_DEFAULT_SECONDS, FIRST_JOB_SECONDS
from test_fixtures_demand import NOW, minutes, summary, candidate, decision


def row(d, model):
    return next(r for r in d['opportunities'] if r['model'] == model)


class DemandViewTests(unittest.TestCase):
    def test_view_picks_nothing(self):
        d = decision(0.15, 0.5)
        self.assertIsNone(d['target'])
        self.assertIsNone(d['kind'])
        self.assertEqual(d['currentModel'], 'a')
        self.assertEqual(d['policy'], policy())

    def test_gain_charges_only_the_next_load(self):
        r = row(decision(), 'b')
        self.assertEqual(r['outboundSeconds'], 120)
        self.assertEqual(r['returnSeconds'], 120)
        # G4: the load (120 s) and then the wait for the first job. R6 (Oct 2): the wait in the
        # model's demand band (first_request); without one, the quiet default (8 min, was the
        # pooled ~683 s).
        self.assertEqual(FIRST_JOB_DEFAULT_SECONDS, 480)
        self.assertLess(FIRST_JOB_DEFAULT_SECONDS, FIRST_JOB_SECONDS)
        cost = 0.5 * 0.85 * (120 + FIRST_JOB_DEFAULT_SECONDS) / 3600
        self.assertAlmostEqual(r['switchCostUsd'], cost)
        self.assertAlmostEqual(r['netGainUsd'], 0.5 * 0.85 - 0.15 * 1.15 - cost)
        self.assertGreater(r['paybackMinutes'], 0)
        self.assertIsNone(row(decision(), 'a')['netGainUsd'])  # the current model

    def test_the_first_job_wait_is_the_targets_own(self):
        """R6 (Oct 2): each model is charged the wait it is given (first_request.waits)."""
        rows = [candidate('a'), candidate('b')]
        estimates = {'a': summary(0.15), 'b': summary(0.5)}
        for wait in (330, 480, 1200):
            with self.subTest(wait=wait):
                d = view(rows, 'a', estimates, [], [], policy(), NOW, first_job={'b': wait})
                self.assertAlmostEqual(row(d, 'b')['switchCostUsd'], 0.5 * 0.85 * (120 + wait) / 3600)
        for waits in (None, {}, {'b': None}, {'b': -5}, {'b': float('nan')}):
            with self.subTest(waits=waits):
                d = view(rows, 'a', estimates, [], [], policy(), NOW, first_job=waits)
                self.assertAlmostEqual(
                    row(d, 'b')['switchCostUsd'],
                    0.5 * 0.85 * (120 + FIRST_JOB_DEFAULT_SECONDS) / 3600,
                )

    def test_why_a_model_is_held(self):
        cases = (
            ({'selected': False}, 'Not selected'),
            ({'available': False}, 'not locally available'),
            ({'loadBudget': None}, 'Memory admission is not known'),
            ({'loadBudget': {'afterUnloadGB': 30.5, 'requiredGB': 30}}, 'more memory'),
        )
        for change, words in cases:
            with self.subTest(change=change):
                r = row(decision(changes=change), 'b')
                self.assertFalse(r['eligible'])
                self.assertIn(words, r['reason'])
        self.assertTrue(row(decision(), 'b')['eligible'])
        self.assertEqual(row(decision(), 'a')['reason'], 'Currently serving.')

    def test_fresh_sustained_nonzero_warm_demand_is_shown(self):
        for change in (
            {'status': 'watching'},
            {'status': 'stale'},
            {'observedAt': NOW - 91},
            {'observedAt': NOW + 1},
            {'coverage': 0.7},
            {'load': 0},
            {'pressure': None},
        ):
            with self.subTest(change=change):
                r = row(decision(changes={'signal': {**candidate('b')['signal'], **change}}), 'b')
                self.assertFalse(r['eligible'])

    def test_failure_retry_guard_is_cleared_by_later_success(self):
        bad = {'at': NOW - 120, 'model': 'b', 'kind': 'recovered', 'downtime': 200}
        r = row(decision(events=[bad]), 'b')
        self.assertIn('15 minutes', r['reason'])
        self.assertEqual(r['failureCooldownUntil'], NOW - 120 + 900)
        good = {'at': NOW - 60, 'model': 'b', 'kind': 'switched', 'downtime': 90}
        self.assertTrue(row(decision(events=[bad, good]), 'b')['eligible'])
        self.assertTrue(row(decision(events=[{**bad, 'at': NOW - 21601}]), 'b')['eligible'])

    def test_limits_count_the_last_24_hours(self):
        d = decision(runs=[{'at': NOW - 100, 'downtime': 600}, {'at': NOW - 86401, 'downtime': 60}])
        self.assertEqual(d['limits']['switchesUsed'], 1)
        self.assertEqual(d['limits']['downtimeMinutesUsed'], 10)
        self.assertEqual(d['limits']['switchLimit'], POLICY['maxSwitchesPerDay'])
        self.assertEqual(row(d, 'a')['daysSinceMeasured'], None)

    def test_live_paid_pace_guards_the_current_rate(self):
        rows = [candidate('a'), candidate('b')]
        estimates = {'a': summary(0.15), 'b': summary(0.5)}
        d = view(rows, 'a', estimates, [], [], policy(), NOW,
                 live_paid={'fresh': True, 'rate': 0.9, 'asOf': NOW - 5})  # fmt: skip
        self.assertEqual(d['baseline']['upper'], 0.9)
        self.assertEqual(d['baseline']['liveGuardRate'], 0.9)
        self.assertLess(row(d, 'b')['netGainUsd'], 0)

    def test_measured_cost_never_uses_future_events(self):
        events = [
            {'at': NOW - i - 1, 'kind': 'switched', 'model': 'b', 'downtime': s}
            for i, s in enumerate((50, 80, 100))
        ]
        seconds, scope = switch_seconds(events, 'b', NOW)
        self.assertEqual(scope, 'measured')
        self.assertEqual(seconds, 90)
        self.assertEqual(
            switch_seconds(
                events + [{'at': NOW + 60, 'kind': 'switched', 'model': 'b', 'downtime': 900}],
                'b',
                NOW,
            ),
            (seconds, scope),
        )
        self.assertEqual(switch_seconds(events[:1], 'b', NOW), (50, 'limited_history'))


class DemandPolicyTests(unittest.TestCase):
    def test_control_bounds(self):
        self.assertEqual(policy(), POLICY)
        for rules in (
            {'minRunMinutes': 1},
            {'maxSwitchesPerDay': True},
            {'memoryHeadroomGB': 0},
            {'maxDowntimeMinutes': float('nan')},
            {'ignoreIdle': True},
            {'managerStrategy': 0},
            [],
        ):
            with self.subTest(rules=rules), self.assertRaises(ValueError):
                policy(rules)
        self.assertEqual(policy({'minRunMinutes': 30})['minRunMinutes'], 30)

    def test_retired_keys_are_dropped_not_refused(self):
        """Beta 58: an older page's request or saved policy with demand-following keys loads."""
        old = {k: 1 for k in RETIRED}
        self.assertEqual(policy({**old, 'minRunMinutes': 45}), {**POLICY, 'minRunMinutes': 45})
        self.assertEqual(repaired_policy({**old, 'minRunMinutes': 45}, 3), (policy({'minRunMinutes': 45}), []))

    def test_the_removed_strategy_loads_as_the_manager(self):
        saved = {**POLICY, 'managerStrategy': 0, 'trialMinutes': 20, 'confirmationMinutes': 10}
        rules, repaired = repaired_policy(saved, 3)
        self.assertEqual(rules['managerStrategy'], 1)
        self.assertEqual(rules['confirmationMinutes'], 10)  # the user's own values stay
        self.assertEqual(repaired, [])
        # A revision-5 save never has it; if one does, it is an ordinary repair.
        self.assertEqual(repaired_policy(saved, 4)[1], [])  # a beta 57 save (revision 4) may
        self.assertEqual(repaired_policy(saved, 5), ({**rules}, ['managerStrategy']))


class DemandEstimateTests(unittest.TestCase):
    def test_fast_paid_burst_protects_current_model_before_thirty_minute_average_catches_up(self):
        e = {
            'hours': 7,
            'jobs': 200,
            'minutes': minutes(0.1, NOW - 86400)
            + minutes(0.1, NOW - 1920, 25)
            + minutes(0.8, NOW - 420, 5),
        }
        r = estimate(e, {}, {}, NOW, NOW - 3600)
        self.assertGreaterEqual(r['upper'], 0.8 * 1.15 - 0.000001)
        self.assertAlmostEqual(r['recentGuardRate'], 0.8)
        rows = [candidate('a'), candidate('b')]
        b = row(view(rows, 'a', {'a': r, 'b': summary(0.5)}, [], [], policy(), NOW), 'b')
        self.assertLess(b['netGainUsd'], 0)  # the burst protects the current model

    def test_pressure_never_multiplies_or_extrapolates_earnings(self):
        e = {'hours': 6, 'jobs': 20, 'minutes': minutes(0.1, NOW - 86400)}
        a = estimate(e, {}, {'pressure': 1, 'load': 1}, NOW)
        b = estimate(e, {}, {'pressure': 10000, 'load': 10000}, NOW)
        self.assertEqual(a, b)
        self.assertAlmostEqual(a['rate'], 0.1)
        self.assertFalse(b['demandMatched'])

    def test_current_session_burst_overrides_old_average(self):
        e = {
            'hours': 6.5,
            'jobs': 200,
            'minutes': minutes(0.1, NOW - 86400) + minutes(0.6, NOW - 1920, 30),
        }
        r = estimate(e, {}, {}, NOW, NOW - 3600)
        self.assertTrue(r['recent'])
        self.assertAlmostEqual(r['rate'], 0.6)
        self.assertGreater(r['upper'], 0.6)
        self.assertFalse(estimate(e, {}, {}, NOW, NOW - 600)['recent'])

    def test_future_unpaid_minutes_never_inflate_estimate(self):
        e = {
            'hours': 6,
            'jobs': 100,
            'minutes': minutes(0.1, NOW - 86400) + minutes(1000, NOW - 60, 60),
        }
        r = estimate(e, {}, {}, NOW, NOW - 3600)
        self.assertAlmostEqual(r['rate'], 0.1)
        self.assertFalse(r['recent'])

    def test_measured_idle_current_session_does_not_inherit_old_paid_rate(self):
        e = {
            'hours': 7,
            'jobs': 100,
            'minutes': minutes(0.8, NOW - 86400) + minutes(0, NOW - 1920, 30),
        }
        r = estimate(e, {}, {}, NOW, NOW - 3600)
        self.assertTrue(r['recent'])
        self.assertEqual(r['upper'], 0)

    def test_time_and_observed_demand_matching(self):
        matching = minutes(0.4, NOW - 7 * 86400 - 3600, 120) + minutes(
            0.4, NOW - 14 * 86400 - 3600, 120
        )
        other = minutes(0.05, NOW - 2 * 86400 - 8 * 3600, 360)
        n = {int(m['at'] // 60) * 60: {'pressure': 2, 'load': 10, 'warm': 5} for m in matching}
        e = {'hours': 10, 'jobs': 200, 'minutes': sorted(matching + other, key=lambda m: m['at'])}
        r = estimate(e, n, {'pressure': 2, 'load': 10}, NOW)
        self.assertEqual(r['scope'], 'weekday_time')
        self.assertTrue(r['demandMatched'])
        self.assertAlmostEqual(r['rate'], 0.4)


class DemandStorageTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.store = OptimizerStore(self.h)
        self.auto = DemandOptimizer(self.h, self.store)

    def tearDown(self):
        self.h.close()

    def home(self, at=NOW):
        return {**decision(), 'at': at, 'target': 'b', 'kind': 'home', 'reason': 'Home.'}

    def test_durable_scoped_attempt_and_single_completion(self):
        run = self.auto.begin_manager('account', 'device', self.home(), NOW)
        self.assertEqual(len(self.auto.runs('account', 'device', NOW)), 1)
        self.assertEqual(self.auto.runs('other', 'device', NOW), [])
        self.assertEqual(self.auto.runs('account', 'other', NOW), [])
        self.auto.finish(run, 'other', 'device', NOW + 70, 'switched', 70)
        self.assertEqual(self.auto.runs('account', 'device', NOW + 100)[0]['result'], 'starting')
        self.auto.finish(run, 'account', 'device', NOW + 80, 'switched', 80, 'session-1')
        self.auto.finish(run, 'account', 'device', NOW + 90, 'failed', 90)
        r = DemandOptimizer(self.h, self.store).runs('account', 'device', NOW + 100)[0]
        self.assertEqual(r['result'], 'switched')
        self.assertEqual(r['downtime'], 80)
        self.assertEqual(r['decision']['kind'], 'home')
        self.assertEqual(r['decision']['providerSession'], 'session-1')
        with self.assertRaises(ValueError):
            self.auto.begin_manager('account', 'device', self.home(), NOW + 31)

    def test_each_model_carries_darkbloom_s_last_day_and_nothing_else_changes(self):
        rows = [candidate('a'), candidate('gemma-4-26b-qat-4bit')]
        before = self.auto.evaluate('account', 'device', rows, 'a', {}, policy(), NOW)
        self.assertEqual([r['darkbloom'] for r in before['opportunities']], [None, None])
        self.h.cache(
            network_supply_demand.LATEST,
            {
                'models': [{'model': 'gemma-4-26b', 'status': 'needs_machines'}],
                'fetchedAt': NOW - 600,
            },
        )
        after = self.auto.evaluate('account', 'device', rows, 'a', {}, policy(), NOW)
        self.assertEqual(row(after, 'gemma-4-26b-qat-4bit')['darkbloom']['label'], 'needs_machines')
        self.assertIsNone(row(after, 'a')['darkbloom'])
        for r in after['opportunities']:
            r['darkbloom'] = None
        self.assertEqual(after, before)

    def test_the_evidence_the_estimates_and_the_manager_read_is_on_the_pay_since_the_epoch(self):
        import demand_curves

        self.addCleanup(demand_curves.set_pay_epoch_source, None)
        self.store.identity('device', 'provider')
        start = NOW - 2 * 86400
        with self.h.lock:
            self.h.db.execute('INSERT INTO opt_coverage VALUES(?,?,?)', ('account', start, NOW))
            self.h.db.executemany(
                'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                [('account', 'device', start + i * 60, 'a', 60, 1, 10, 1) for i in range(360)],
            )
            self.h.db.execute(
                'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                ('account', 1, 'provider', start + 1, 'a', 100000, 10),
            )
            self.h.db.commit()

        def paid():
            e, _ = self.auto.evidence('account', 'device', ['a'], NOW)
            return sum(m['usd'] for m in e['a']['minutes'])

        self.assertAlmostEqual(paid(), 0.1)
        demand_curves.set_pay_epoch_source(lambda: {'at': NOW - 86400, 'models': {'a': 0.5}, 'default': None})
        self.auto.cached = None  # the 60-second cache holds the read above
        self.assertAlmostEqual(paid(), 0.05)

    def test_actual_qualified_evidence_ignores_other_devices_and_cold_minutes(self):
        self.store.identity('device', 'provider')
        start = NOW - 2 * 86400
        with self.h.lock:
            self.h.db.execute('INSERT INTO opt_coverage VALUES(?,?,?)', ('account', start, NOW))
            for model, device, seconds in [
                ('a', 'device', 60),
                ('b', 'foreign', 60),
                ('c', 'device', 30),
            ]:
                self.h.db.executemany(
                    'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                    [
                        ('account', device, start + i * 60, model, seconds, 1, 10, 1)
                        for i in range(360)
                    ],
                )
            self.h.db.execute(
                'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                ('account', 1, 'provider', start + 1, 'a', 100000, 10),
            )
            self.h.db.execute(
                'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                ('account', 2, 'foreign-provider', start + 1, 'a', 999000000, 10),
            )
            self.h.db.commit()
        e, _ = self.auto.evidence('account', 'device', ['a', 'b', 'c'], NOW)
        self.assertAlmostEqual(e['a']['usd'], 0.1)
        self.assertNotIn('b', e)
        self.assertNotIn('c', e)
        self.assertEqual(self.auto.evidence('foreign-account', 'device', ['a'], NOW)[0], {})


if __name__ == '__main__':
    unittest.main()
