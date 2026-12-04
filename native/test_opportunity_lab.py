import copy
import json
import unittest
from history import History
from optimizer_store import OptimizerStore
from decision_journal import DecisionJournal
from demand_optimizer import DemandOptimizer
from model_pricing import quote, comparison, enrich_workload
from opportunity_lab import (
    SCORE_READINGS,
    VERSION,
    OpportunityLab,
    factors,
    recent_mix,
    coverage,
    outcome_inputs,
    observed_outcome,
)
from demand_detail import detail
from workload import aggregate
from test_optimizer import AT, entry


def feed(at=AT):
    return {
        'status': 'ok',
        'updatedAt': at,
        'data': {
            'prices': [
                {'model': 'a', 'input_price': 42000, 'output_price': 220000},
                {'model': 'b', 'input_price': 80000, 'output_price': 130000},
            ]
        },
    }


def pressure(at=AT, n=30, warm=100):
    return [
        {'at': at - i * 30, 'active': 200, 'queued': 50, 'warm': warm} for i in reversed(range(n))
    ]


class PriceTests(unittest.TestCase):
    def test_price_units_and_no_fallback_or_alias(self):
        p = quote(feed(), 'a', AT)
        self.assertEqual(p['inputUSDPerMillion'], 0.042)
        self.assertEqual(p['outputUSDPerMillion'], 0.22)
        self.assertTrue(p['fresh'])
        for model in ('A', 'a-qat-4bit', 'unknown'):
            self.assertIsNone(quote(feed(), model, AT)['inputUSDPerMillion'])

    def test_missing_components_zero_future_and_stale(self):
        for bad in (None, True, -1, float('nan'), '42000'):
            d = feed()
            d['data']['prices'][0]['input_price'] = bad
            self.assertFalse(quote(d, 'a', AT)['fresh'])
            self.assertIsNone(quote(d, 'a', AT)['inputUSDPerMillion'])
        d = feed()
        d['data']['prices'][0]['input_price'] = 0
        self.assertEqual(quote(d, 'a', AT)['inputUSDPerMillion'], 0)
        self.assertFalse(quote(feed(), 'a', AT + 1801)['fresh'])
        self.assertFalse(quote(feed(), 'a', AT - 1)['fresh'])
        d = feed()
        d['status'] = 'stale'
        self.assertFalse(quote(d, 'a', AT)['fresh'])

    def test_same_job_mix_not_unmatched_means(self):
        stats = aggregate(
            [
                {'at': AT, 'micro_usd': 100, 'prompt': 900, 'output': 100},
                {'at': AT, 'micro_usd': 9000, 'prompt': None, 'output': 99000},
                {'at': AT, 'micro_usd': -10, 'prompt': 10000, 'output': 10000},
            ]
        )
        p = comparison(stats, quote(feed(), 'a', AT))
        self.assertEqual(p['inputFraction'], 0.9)
        self.assertAlmostEqual(p['blendUSDPerMillion'], 0.0598)
        self.assertEqual(p['realizedUSDPerMillion'], 0.1)
        self.assertEqual(p['completeJobs'], 1)
        self.assertEqual(p['totalJobs'], 2)

    def test_assumed_and_measured_scores_are_indices(self):
        p = quote(feed(), 'a', AT)
        a = factors(pressure(), p, {}, AT)
        self.assertAlmostEqual(a['score'], 2.5 * (0.042 * 0.85 + 0.22 * 0.15))
        self.assertEqual(a['pressure'], 2.5)  # Active + queued per warm Mac, as the pay curves.
        mix = {
            'completeTokenSamples': 50,
            'requests': 60,
            'measuredMinutes': 30,
            'lastMeasuredAt': AT - 200,
            'measuredPromptTokens': 9500,
            'measuredOutputTokens': 500,
        }
        b = factors(pressure(), p, mix, AT)
        self.assertEqual(b['mixBasis'], 'measured')
        self.assertAlmostEqual(b['score'], 2.5 * (0.042 * 0.95 + 0.22 * 0.05))
        for field, value in [
            ('completeTokenSamples', 49),
            ('measuredMinutes', 29),
            ('lastMeasuredAt', AT - 86401),
        ]:
            self.assertEqual(
                factors(pressure(), p, {**mix, field: value}, AT)['mixBasis'], 'assumed'
            )

    def test_thin_repeated_no_supply_and_stale_demand_not_zero_scores(self):
        p = quote(feed(), 'a', AT)
        for rows in (pressure(n=23), pressure(n=1) * 30, pressure(warm=0), pressure(AT - 100), []):
            self.assertIsNone(factors(rows, p, {}, AT)['score'])
        self.assertIsNotNone(factors(pressure(n=24), p, {}, AT)['score'])
        rows = pressure()
        for r in rows:
            r['active'] = r['queued'] = 0
        self.assertEqual(factors(rows, p, {}, AT)['score'], 0)


class LabTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.s = OptimizerStore(self.h)
        self.s.identity('mac', 'p')
        DecisionJournal(self.h)
        DemandOptimizer(self.h, self.s)
        self.lab = OpportunityLab(self.s)

    def tearDown(self):
        self.h.close()

    def warm(self, start=AT, minutes=60, model='a', seconds=60):
        for at in range(start, start + minutes * 60, 60):
            self.h.db.execute(
                'INSERT OR REPLACE INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('acct', 'mac', at, model, seconds, 2, 10, 30),
            )

    def network(self, now=AT):
        for m in ('a', 'b'):
            self.h.db.executemany(
                'INSERT OR REPLACE INTO opt_network VALUES(?,?,?,?,?,?)',
                [(r['at'], m, r['active'], r['queued'], r['warm'], 100) for r in pressure(now)],
            )
        self.h.db.commit()
        return {'capacity': {'status': 'ok', 'updatedAt': now}, 'pricing': feed(now)}

    def pay(self, rows, now=AT + 7200):
        self.s.credits('acct', [entry(999999, AT - 4000, amount=0)] + rows, now)

    def saved(self, at, score=2.0, load=20.0):
        """A saved reading holding only what the chart reads from it (record() freezes far more)."""
        payload = {
            'at': at,
            'version': VERSION,
            'selected': ['a'],
            'ready': True,
            'mode': 'observe',
            'leader': 'b',
            'fixedLeader': 'b',
            'decision': None,
            'models': [
                {'id': m, 'available': True, 'score': s, 'pressure': p, 'blend': 0.1}
                for m, s, p in (('a', score, load), ('b', score * 1.5, load * 1.5))
            ],
        }
        self.h.db.execute(
            'INSERT OR IGNORE INTO opportunity_observations VALUES(?,?,?,?,?,?)',
            ('acct', 'mac', at, at - 5, VERSION, json.dumps(payload)),
        )

    def test_record_is_prospective_idempotent_scoped_and_read_only(self):
        network = self.network()
        self.lab.record('acct', 'mac', AT, network, ['a'], True, 'demand', ['a', 'b'])
        self.lab.record('acct', 'mac', AT + 10, network, ['b'], True, 'demand', ['b'])
        d = self.lab.report('acct', 'mac', AT - 86400, AT + 1, AT + 1)
        self.assertEqual(d['observations'], 1)
        self.assertEqual(d['coverageStart'], AT)
        self.assertEqual(d['latest']['selected'], ['a'])
        self.assertEqual(d['latest']['leader'], 'b')
        self.assertEqual(d['latest']['version'], 'price-pressure-v1')
        self.assertTrue(d['passive'])
        self.assertTrue(d['fresh'])
        self.assertEqual(
            self.h.db.execute('SELECT COUNT(*) FROM demand_switch_runs').fetchone()[0], 0
        )
        for account, device in [('other', 'mac'), ('acct', 'other')]:
            self.assertIsNone(self.lab.report(account, device, AT - 1, AT + 1, AT + 1)['latest'])
        self.assertNotIn('acct', json.dumps(d))
        self.assertNotIn('"mac"', json.dumps(d))

    def test_report_carries_what_the_model_scores_page_reads(self):
        # Analysis > Network & time slots > Model scores (lib/model-scores.ts readScores) reads
        # these fields; renaming one here would blank that block without an error.
        for at in (AT, AT + 60):
            self.lab.record('acct', 'mac', at, self.network(at), ['a'], True, 'observe', ['a'])
        d = self.lab.report('acct', 'mac', AT - 3600, AT + 121, AT + 121)
        self.assertEqual(d['at'], AT + 121)
        self.assertEqual(d['latest']['selected'], ['a'])
        models = {m['id']: m for m in d['latest']['models']}
        self.assertEqual(sorted(models), ['a', 'b'])
        self.assertIs(models['a']['available'], True)
        self.assertIs(models['b']['available'], False)
        # 0.042 x 0.85 + 0.22 x 0.15: the blended list price per million tokens behind the score.
        self.assertAlmostEqual(models['a']['blend'], 0.0687)
        self.assertAlmostEqual(models['a']['score'], models['a']['pressure'] * 0.0687)
        # One row per bucket, oldest first; a bucket with no reading has no scores (a gap).
        self.assertEqual([r['at'] for r in d['history']], [AT, AT + 60, AT + 120])
        for row in d['history'][:2]:
            self.assertEqual(sorted(row['scores']), ['a', 'b'])
            self.assertTrue(all(isinstance(v, float) and v >= 0 for v in row['scores'].values()))
        self.assertEqual(d['history'][2]['scores'], {})

    def test_scores_report_is_the_charts_slice_of_the_report(self):
        # The pay chart (components/dashboard/model-scores.tsx) asks GET /api/opportunities
        # ?view=scores: the same fields and buckets readScores takes from the whole report, plus
        # the mean load behind each score, and none of the study the page never reads.
        for at in (AT, AT + 60):
            self.lab.record('acct', 'mac', at, self.network(at), ['a'], True, 'observe', ['a'])
        full = self.lab.report('acct', 'mac', AT - 3600, AT + 121, AT + 121)
        light = self.lab.scores('acct', 'mac', AT - 3600, AT + 121, AT + 121)
        for key in (
            'at',
            'version',
            'passive',
            'from',
            'to',
            'bucketSeconds',
            'coverageStart',
            'coverageEnd',
            'observations',
            'fresh',
            'latest',
        ):
            self.assertEqual(light[key], full[key], key)
        for key in ('evaluations', 'switches', 'smoothing'):
            self.assertNotIn(key, light)
        self.assertEqual(
            [(r['at'], r['scores']) for r in light['history']],
            [(r['at'], r['scores']) for r in full['history']],
        )
        # Active 200 + queued 50 over 100 warm Macs, for every model, at both readings.
        self.assertEqual(light['history'][0]['loads'], {'a': 2.5, 'b': 2.5})
        self.assertEqual(light['history'][2]['loads'], {})
        self.assertEqual(light['readings'], 2)

    def test_scores_report_means_each_bucket_and_starts_where_the_mac_does(self):
        # Six hours of one reading a minute is two readings a bucket: each bucket is their mean.
        for k in range(360):
            self.saved(AT + 60 * k, score=float(k), load=10.0 * k)
        d = self.lab.scores('acct', 'mac', AT - 30 * 86400, AT + 21600, AT + 21600)
        self.assertEqual(d['coverageStart'], AT)
        self.assertEqual(d['history'][0]['at'], AT)  # Cut to the first reading, not 30 days back.
        self.assertEqual(d['bucketSeconds'], 120)
        self.assertEqual(d['readings'], 360)
        for bucket in (0, 1, 7, 179):
            self.assertEqual(d['history'][bucket]['at'], AT + 120 * bucket)
            self.assertEqual(d['history'][bucket]['scores']['a'], 2 * bucket + 0.5)
            self.assertEqual(d['history'][bucket]['loads']['a'], 10 * (2 * bucket + 0.5))
            self.assertEqual(d['history'][bucket]['scores']['b'], 1.5 * (2 * bucket + 0.5))

    def test_scores_report_reads_a_bounded_number_of_readings_and_keeps_gaps(self):
        day = 86400
        for at in range(AT, AT + 5 * day, 60):
            if not AT + 2 * day <= at < AT + 3 * day:  # A day this Mac saved nothing.
                self.saved(at)
        self.h.db.commit()
        end = AT + 5 * day
        d = self.lab.scores('acct', 'mac', AT, end, end)
        self.assertEqual(d['observations'], 4 * day // 60)
        self.assertGreater(d['readings'], 1000)
        self.assertLessEqual(d['readings'], SCORE_READINGS)
        step = d['bucketSeconds']
        self.assertEqual(step, 1440)
        self.assertEqual(len(d['history']), 5 * day // step + 1)
        for row in d['history'][:-1]:
            if row['at'] + step <= AT + 2 * day or row['at'] >= AT + 3 * day:
                # The same reading all day, so the mean is exact however few of them are read.
                self.assertEqual(row['scores'], {'a': 2.0, 'b': 3.0})
                self.assertEqual(row['loads'], {'a': 20.0, 'b': 30.0})
            elif AT + 2 * day <= row['at'] and row['at'] + step <= AT + 3 * day:
                self.assertEqual((row['scores'], row['loads']), ({}, {}))
        self.assertEqual(d['history'][-1]['scores'], {})

    def test_scores_report_of_a_mac_with_nothing_saved(self):
        d = self.lab.scores('other', 'mac', AT - 3600, AT + 1, AT + 1)
        self.assertIsNone(d['latest'])
        self.assertIsNone(d['coverageStart'])
        self.assertEqual((d['history'], d['readings'], d['fresh']), ([], 0, False))

    def test_prices_frozen_no_repricing_older_observations(self):
        n = self.network()
        self.lab.record('acct', 'mac', AT, n, ['a'], True, 'observe', ['a'])
        old = self.lab.report('acct', 'mac', AT, AT + 1, AT + 1)['latest']['models']
        n['pricing']['data']['prices'][0]['input_price'] = 999999
        self.assertEqual(
            self.lab.report('acct', 'mac', AT, AT + 1, AT + 1)['latest']['models'], old
        )

    def test_mix_filters_account_identity_solo_warm_coverage_and_time(self):
        self.warm(minutes=1)
        self.warm(AT + 60, 1, seconds=30)
        self.warm(AT + 120, 1, model='@combo:["a","b"]')
        rows = []
        for i, at, provider in [
            (1, AT + 10, 'p'),
            (2, AT + 20, 'other'),
            (3, AT + 70, 'p'),
            (4, AT + 130, 'p'),
            (5, AT + 400, 'p'),
        ]:
            r = entry(i, at, provider=provider, amount=100)
            r.update(prompt_tokens=900, completion_tokens=100)
            rows.append(r)
        self.pay(rows)
        mix = recent_mix(self.s, 'acct', 'mac', AT + 1000)
        self.assertEqual(mix['a']['completeTokenSamples'], 1)
        self.assertEqual(mix['a']['measuredMinutes'], 1)
        self.assertEqual(recent_mix(self.s, 'other', 'mac', AT + 1000), {})
        self.assertEqual(recent_mix(self.s, 'acct', 'mac', AT + 120), {})

    def test_clock_outcome_keeps_quiet_and_signed_pay_excludes_other_devices_base(self):
        self.warm(minutes=15)
        self.pay(
            [
                entry(1, AT + 10, amount=40000),
                entry(2, AT + 100, amount=-10000),
                entry(3, AT + 20, amount=999999, provider='other'),
                entry(4, AT + 50, model='base_reward'),
            ]
        )
        inputs = outcome_inputs(self.s, 'acct', 'mac', AT, AT + 3600)
        o = observed_outcome(inputs, 'a', AT, 1800, AT + 4000)
        self.assertAlmostEqual(o['inferenceUSD'], 0.03)
        self.assertAlmostEqual(o['usdPerClockHour'], 0.06)
        self.assertAlmostEqual(o['warmUSDPerHour'], 0.12)
        self.assertFalse(o['comparable'])
        self.assertEqual(o['warmMinutes'], 15)
        self.assertIsNone(observed_outcome(inputs, 'a', AT, 1800, AT + 1900)['usdPerClockHour'])

    def test_missing_credit_coverage_is_not_zero_and_changed_model_not_comparable(self):
        self.warm(minutes=15)
        self.warm(AT + 900, 15, model='b')
        self.pay([entry(1, AT + 20, amount=4000)])
        inputs = outcome_inputs(self.s, 'acct', 'mac', AT, AT + 1800)
        o = observed_outcome(inputs, 'a', AT, 1800, AT + 4000)
        self.assertTrue(o['selectionChanged'])
        self.assertFalse(o['comparable'])
        inputs['intervals'] = [(AT, AT + 900)]
        o = observed_outcome(inputs, 'a', AT, 1800, AT + 4000)
        self.assertEqual(o['status'], 'partial')
        self.assertIsNone(o['usdPerClockHour'])
        self.assertEqual(o['coveredPercent'], 50)

    def test_gap_and_unchosen_earnings_not_fabricated(self):
        n = self.network()
        self.lab.record('acct', 'mac', AT, n, ['a'], True, 'demand', ['a', 'b'])
        n = self.network(AT + 240)
        self.lab.record('acct', 'mac', AT + 240, n, ['a'], True, 'demand', ['a', 'b'])
        r = self.lab.report('acct', 'mac', AT, AT + 300, AT + 300)
        self.assertTrue(any(not x['scores'] for x in r['history']))
        self.assertEqual(len(r['evaluations']), 1)
        self.assertEqual(r['evaluations'][0]['model'], 'a')
        self.assertEqual(r['evaluations'][0]['leader'], 'b')
        self.assertFalse(self.lab.report('acct', 'mac', AT, AT + 1000, AT + 1000)['fresh'])

    def test_details_smoothing_gaps_time_alignment_and_local_zero(self):
        self.network(AT + 870)
        self.warm(minutes=15)
        self.pay([])
        d = detail(self.s, 'acct', 'mac', 'a', AT, AT + 1800, AT + 2000)
        self.assertTrue(any(p['active'] == 200 for p in d['samples']))
        self.assertTrue(any(p['active'] is None for p in d['samples']))
        self.assertEqual(
            next(p['usdPerWarmHour'] for p in d['localSamples'] if p['usdPerWarmHour'] is not None),
            0,
        )
        self.assertTrue(any(p['usdPerWarmHour'] is None for p in d['localSamples']))
        self.assertTrue(
            all(
                p['usdPerWarmHour'] is None
                for p in detail(self.s, 'acct', 'other', 'a', AT, AT + 1800, AT + 2000)[
                    'localSamples'
                ]
            )
        )
        self.assertEqual(d['localBucketSeconds'], 300)

    def test_bad_ranges(self):
        for start, end in [(AT, AT), (float('nan'), AT), (0, float('inf')), (-1, AT), (True, AT)]:
            with self.assertRaises(ValueError):
                self.lab.report('acct', 'mac', start, end, AT + 1)
            with self.assertRaises(ValueError):
                self.lab.scores('acct', 'mac', start, end, AT + 1)
            with self.assertRaises(ValueError):
                detail(self.s, 'acct', 'mac', 'a', start, end, AT + 1)

    def test_coverage_union(self):
        self.assertEqual(coverage([(0, 30), (20, 70), (70, 100)], 0, 100), 1)
        self.assertEqual(coverage([(0, 30), (40, 100)], 0, 100), 0.9)


if __name__ == '__main__':
    unittest.main()
