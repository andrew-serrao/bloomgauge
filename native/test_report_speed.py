"""Faster model statistics and 30/90-day charts (beta 48) give exactly the old results.

Each `previous_*` function is the implementation it replaced (41396b9), kept verbatim as the
reference. They run against adversarial synthetic history: several polls in one 30-second
slot, real and integer timestamps, non-finite, negative, NULL and text readings, unaligned
ranges, a daylight-saving change, credits on minute boundaries, adjustments, legacy and
detailed token counts, another Mac's credits and non-integer amounts. Every comparison is
exact (floats bit for bit, dict order included where it reaches the response).
"""

import json
import math
import pathlib
import random
import tempfile
import threading
import unittest
from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

import demand_baselines
import model_insights as insights
import workload
from demand_baselines import finite, read_view
from history import History
from model_combinations import selection_key
from optimizer_store import OptimizerStore
from workload import aggregate, credit_measurements


def previous_network_minutes(store, models, start, end):
    if not models:
        return {}
    with store.h.lock:
        rows = store.h.db.execute(
            """WITH latest AS (
            SELECT model,CAST(at/30 AS INTEGER) AS slot,MAX(at) AS at FROM opt_network
            WHERE model IN ("""
            + ','.join('?' for _ in models)
            + """) AND at>=? AND at<? GROUP BY model,slot)
            SELECT n.model,n.at,n.active,n.queued,n.warm FROM latest l
            JOIN opt_network n ON n.model=l.model AND n.at=l.at ORDER BY n.at""",
            (*models, start, end),
        ).fetchall()
    groups = {}
    for row in rows:
        groups.setdefault((row['model'], int(row['at'] // 60) * 60), []).append(row)
    result = {m: {} for m in models}
    for (model, at), rows in groups.items():
        if len(rows) != 2 or rows[-1]['at'] - rows[0]['at'] < 15:
            continue
        if any(
            not all(finite(r[k]) and r[k] >= 0 for k in ('active', 'queued', 'warm'))
            or r['warm'] < 1
            for r in rows
        ):
            continue
        mean = lambda key: sum(r[key] for r in rows) / len(rows)
        result[model][at] = {
            'active': mean('active'),
            'queued': mean('queued'),
            'warm': mean('warm'),
            'load': mean('active') + mean('queued'),
            'pressure': sum((r['active'] + r['queued']) / r['warm'] for r in rows) / len(rows),
        }
    return result


def previous_calendar_load(view, models, start, end, zone, deadline):
    hours = insights.historical_hours(start, end, zone)
    placeholders = ','.join('?' for _ in models)
    rows = view.h.db.execute(
        """WITH latest AS (
        SELECT model,CAST(at/30 AS INTEGER) slot,MAX(at) at FROM opt_network
        WHERE model IN ("""
        + placeholders
        + """) AND at>=? AND at<? GROUP BY model,slot)
        SELECT n.model,n.at,n.active,n.queued,n.warm FROM latest l
        JOIN opt_network n ON n.model=l.model AND n.at=l.at ORDER BY n.model,n.at""",
        (*models, start, end),
    )
    groups = {}
    for index, row in enumerate(rows):
        if not all(finite(row[k]) and row[k] >= 0 for k in ('at', 'active', 'queued', 'warm')):
            continue
        local = datetime.fromtimestamp(row['at'], zone)
        key = (local.date().isoformat(), local.hour)
        hour = hours.get(key)
        if hour is None:
            continue
        g = groups.setdefault(
            (row['model'], key),
            {
                **hour,
                'key': key,
                'samples': 0,
                'activeSum': 0,
                'loadSum': 0,
                'warmSum': 0,
                'pressureSum': 0,
                'positiveWarmSamples': 0,
                'asOf': None,
            },
        )
        g['samples'] += 1
        g['activeSum'] += row['active']
        g['loadSum'] += row['active'] + row['queued']
        g['warmSum'] += row['warm']
        if row['warm'] > 0:
            g['pressureSum'] += (row['active'] + row['queued']) / row['warm']
            g['positiveWarmSamples'] += 1
        g['asOf'] = row['at']
    result = defaultdict(list)
    for (model, _), item in groups.items():
        if item['samples'] * 30 >= item['seconds'] * 0.8:
            result[model].append(item)
    return result


def previous_credit_rows(view, account, device, models, start, end, evidence, deadline):
    ready = {
        model: {m['at'] for m in evidence.get(model, {}).get('minutes', [])}
        for model in models
        if len(insights.members(model)) == 1
    }
    placeholders = ','.join('?' for _ in models)
    rows = view.h.db.execute(
        """SELECT c.at,c.model,c.micro_usd,c.tokens,
        t.prompt_tokens,t.output_tokens,t.id AS detail_id FROM opt_credits c
        LEFT JOIN workload_tokens t ON t.account=c.account AND t.id=c.id
        WHERE c.account=? AND c.at>=? AND c.at<? AND c.model IN ("""
        + placeholders
        + """)
        AND c.model!='base_reward' AND EXISTS(SELECT 1 FROM opt_identity i WHERE i.device=? AND i.provider=c.provider)
        ORDER BY c.at,c.id""",
        (account, start, end, *models, device),
    )
    result = defaultdict(list)
    for row in rows:
        if (
            finite(row['at'])
            and finite(row['micro_usd'])
            and int(row['at'] // 60) * 60 in ready.get(row['model'], set())
        ):
            result[row['model']].append(credit_measurements(row))
    return result


def previous_counts(credits):
    """What the previous model_row read of its credit rows."""
    stats = aggregate(credits)
    paid = defaultdict(int)
    for row in credits:
        if row['micro_usd'] >= 0:
            paid[int(row['at'] // 60) * 60] += 1
    return {
        'requests': stats['requests'],
        'adjustments': stats['adjustments'],
        'outputSamples': stats['outputSamples'],
        'meanOutput': stats['meanOutput'],
        'outputAsOf': max(
            (r['at'] for r in credits if r['micro_usd'] >= 0 and r['output'] is not None),
            default=None,
        ),
        'paidCounts': dict(paid),
    }


def exact(value):
    """Bit-for-bit comparable text (repr floats, dict order kept)."""
    return json.dumps(value, default=str)


class ReportSpeedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # A file, so read_view and History.reader open their own read-only connections.
        self.h = History(pathlib.Path(self.tmp.name) / 'history.sqlite3')
        self.addCleanup(self.h.close)
        self.store = OptimizerStore(self.h)
        self.rng = random.Random(48)

    def reading(self, rng):
        roll = rng.random()
        if roll < 0.02:
            return rng.choice([-1, -0.5, float('inf'), None, 'x'])
        if roll < 0.3:
            return round(rng.random() * 12, rng.choice([1, 3, 7]))
        return rng.randrange(0, 40)

    def fill_network(self, models, begin, minutes):
        rng = self.rng
        rows = []
        for model in models:
            for minute in range(minutes):
                base = begin + minute * 60
                for slot in (0, 30):
                    for _ in range(rng.choice([0, 1, 1, 1, 1, 2, 3])):
                        at = base + slot + rng.randrange(30)
                        if rng.random() < 0.05:
                            at += rng.choice([0.25, 0.5, 0.999])
                        warm = self.reading(rng)
                        if rng.random() < 0.05:
                            warm = rng.choice([0, 0.5])
                        rows.append(
                            (at, model, self.reading(rng), self.reading(rng), warm, warm)
                        )
        self.h.db.executemany('INSERT OR REPLACE INTO opt_network VALUES(?,?,?,?,?,?)', rows)
        self.h.db.commit()

    def test_network_minutes_match_the_previous_query_exactly(self):
        begin = 1790000000 - 1790000000 % 60
        models = ['a', 'b', 'c']
        self.fill_network(models, begin, 240)
        seen = 0
        for start, end in (
            (begin, begin + 240 * 60),
            (begin + 17.25, begin + 200 * 60 - 7.5),
            (begin + 45, begin + 46),
            (0, begin + 10**6),
        ):
            for store in (self.store, None):
                with read_view(self.store) as view:
                    source = store or view
                    old = previous_network_minutes(source, models + ['missing'], start, end)
                    new = demand_baselines.network_minutes(
                        source, models + ['missing'], start, end
                    )
                self.assertEqual(exact(new), exact(old))
                seen += sum(map(len, new.values()))
        self.assertGreater(seen, 500)

    def test_restricted_network_minutes_are_the_same_minutes(self):
        begin = 1790000000 - 1790000000 % 60
        models = ['a', 'b']
        self.fill_network(models, begin, 180)
        start, end = begin + 31.5, begin + 170 * 60 + 12
        full = demand_baselines.network_minutes(self.store, models, start, end)
        rng = random.Random(7)
        asked = {
            'a': [begin + 60 * rng.randrange(-5, 190) for _ in range(120)]
            + [float(begin + 600), begin + 607, begin + 600.5, math.inf, 'x', None],
            'b': [],
        }
        restricted = demand_baselines.network_minutes(self.store, models, start, end, asked)
        wanted = {m: {x for x in asked.get(m, []) if x in full[m]} for m in models}
        self.assertEqual(
            exact(restricted),
            exact({m: {k: v for k, v in full[m].items() if k in wanted[m]} for m in models}),
        )
        self.assertTrue(restricted['a'])
        self.assertEqual(restricted['b'], {})

    def test_calendar_load_matches_the_previous_query_across_a_dst_change(self):
        # Pacific/Auckland springs forward at 2026-09-26 14:00 UTC (02:00 -> 03:00 local).
        begin = 1790431200 - 30 * 3600
        models = ['a', 'b', 'c']
        self.fill_network(models, begin, 60 * 60)
        seen = 0
        for zone in ('Pacific/Auckland', 'America/Chicago', 'Asia/Kathmandu', 'UTC'):
            zone = ZoneInfo(zone)
            for start, end in ((begin + 1234.5, begin + 50 * 3600 + 77), (begin, begin + 3600)):
                with read_view(self.store) as view:
                    old = previous_calendar_load(view, models + ['x'], start, end, zone, None)
                    new = insights.calendar_load(view, models + ['x'], start, end, zone, None)
                    wanted = {0, 2, 3, 13, 23}
                    some = insights.calendar_load(
                        view, models + ['x'], start, end, zone, None, wanted
                    )
                self.assertEqual(exact(dict(new)), exact(dict(old)))
                self.assertEqual(
                    exact(dict(some)),
                    exact(
                        {
                            m: [g for g in rows if g['hour'] in wanted]
                            for m, rows in old.items()
                            if any(g['hour'] in wanted for g in rows)
                        }
                    ),
                )
                seen += sum(map(len, old.values()))
        self.assertGreater(seen, 100)

    def fill_credits(self, begin, minutes, fractional=False):
        rng = self.rng
        db = self.h.db
        self.store.identity('mac', 'p1')
        self.store.identity('mac', 'p2')
        self.store.identity('other-mac', 'foreign')
        db.execute('INSERT INTO opt_coverage VALUES(?,?,?)', ('acct', begin, begin + minutes * 60))
        combo = selection_key(['a', 'b'])
        for minute in range(minutes):
            at = begin + minute * 60
            model = ['a', 'b', combo, 'a'][minute % 4]
            if rng.random() < 0.85:
                db.execute(
                    'INSERT OR REPLACE INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                    ('acct', 'mac', at, model, rng.choice([60, 60, 60, 59.9999995, 45]), 3, 90, 20),
                )
        identifier = 0
        for minute in range(minutes):
            for _ in range(rng.randrange(0, 6)):
                identifier += 1
                at = begin + minute * 60 + rng.choice(
                    [0, 0.0, 1e-6, 30.25, 59.999, 59.9999999, rng.random() * 60]
                )
                amount = rng.choice([1200, 800, 0, -300, 5000])
                if fractional and rng.random() < 0.1:
                    amount = rng.choice([12.5, None, 'x', float('inf')])
                model = rng.choice(['a', 'a', 'b', 'c', 'base_reward'])
                provider = rng.choice(['p1', 'p1', 'p2', 'foreign'])
                tokens = rng.choice([0, 0, 120, 4000, None])
                db.execute(
                    'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                    ('acct', identifier, provider, at, model, amount, tokens),
                )
                if rng.random() < 0.5:
                    db.execute(
                        'INSERT INTO workload_tokens VALUES(?,?,?,?)',
                        ('acct', identifier, rng.choice([None, 0, 50]), rng.choice([None, 0, 77])),
                    )
        db.commit()
        return combo

    def check_credit_pass(self, fractional):
        begin = 1790000000 - 1790000000 % 60
        combo = self.fill_credits(begin, 300, fractional)
        now = begin + 300 * 60 + 100
        models = ['a', 'b', combo, 'c', 'missing']
        start, settled = begin - 600, now - 120
        with read_view(self.store) as view:
            groups = insights.credit_minutes(view, 'acct', 'mac', models, start, settled)
            evidence = insights.warm_evidence(view, 'acct', 'mac', models, start, now, now, None)
            shared = insights.warm_evidence(
                view, 'acct', 'mac', models, start, now, now, None, credits=groups
            )
            old = previous_credit_rows(view, 'acct', 'mac', models, start, settled, evidence, None)
            new = insights.credit_rows(
                view, 'acct', 'mac', models, start, settled, evidence, None, groups
            )
            alone = insights.credit_rows(
                view, 'acct', 'mac', models, start, settled, evidence, None
            )
        self.assertEqual(exact(shared), exact(evidence))
        self.assertTrue(evidence['a']['usd'])
        self.assertEqual(exact(new), exact(alone))
        self.assertEqual(set(new), set(old))
        for model, rows in old.items():
            counts = new[model]
            expected = previous_counts(rows)
            self.assertEqual(
                exact(
                    {
                        'requests': counts['requests'],
                        'adjustments': counts['adjustments'],
                        'outputSamples': counts['outputSamples'],
                        'meanOutput': counts['outputTokens'] / counts['outputSamples']
                        if counts['outputSamples']
                        else None,
                        'outputAsOf': counts['outputAsOf'],
                        'paidCounts': dict(counts['paidCounts']),
                    }
                ),
                exact(expected),
            )
            self.assertTrue(expected['adjustments'] and expected['outputSamples'])
        return groups

    def test_one_credit_pass_gives_the_previous_evidence_and_request_counts(self):
        groups = self.check_credit_pass(fractional=False)
        self.assertIsNotNone(insights.paid_minutes(groups))

    def test_non_integer_amounts_fall_back_to_the_separate_paid_query(self):
        groups = self.check_credit_pass(fractional=True)
        self.assertIsNone(insights.paid_minutes(groups))

    def test_chart_reads_use_a_snapshot_with_pending_samples_and_free_the_lock(self):
        memory = History(':memory:')
        self.addCleanup(memory.close)
        start = 1790000000
        for i in range(37):  # 37 = 7 commits of 5 plus 2 samples still pending
            for history in (self.h, memory):
                history.save_sample(
                    start + i, {'tokensPerSecond': i * 1.5}, {'cpuPercent': i / 3, 'gpuTemp': 40}
                )
        self.assertEqual(self.h.pending, 2)
        for args in ((start, start + 36), (start - 5, start + 10**6), (start + 3, start + 3.5)):
            self.assertEqual(exact(self.h.chart(*args)), exact(memory.chart(*args)))
            self.assertEqual(
                exact(self.h.hourly_output(*args)), exact(memory.hourly_output(*args))
            )
        self.assertEqual(self.h.chart(start, start + 36)['count'], 37)
        entered, release = threading.Event(), threading.Event()
        saved = []

        def write():
            entered.wait(2)
            with self.h.lock:  # free while a chart reads its snapshot
                self.h.save_sample(start + 100, {}, {})
                saved.append(True)
            release.set()

        worker = threading.Thread(target=write)
        worker.start()
        with self.h.reader() as db:
            entered.set()
            self.assertTrue(release.wait(2))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM samples').fetchone()[0], 37)
        worker.join(2)
        self.assertEqual(saved, [True])

    def test_workload_warm_minutes_per_bucket_match_a_full_scan(self):
        rng = random.Random(3)
        ordered = sorted(rng.sample(range(0, 50000, 60), 400) + [61, 119])
        for a, z in [(0, 3600), (61, 180.5), (59.5, 121), (1e9, 2e9), (100, 50), (7.25, 49999.9)]:
            fast = max(
                0,
                workload.bisect.bisect_right(ordered, math.floor(z) - 60)
                - workload.bisect.bisect_left(ordered, a),
            )
            self.assertEqual(fast, sum(a <= t and t + 60 <= z for t in ordered))


if __name__ == '__main__':
    unittest.main()
