"""Ten-minute public network data per cell and model (B33): aggregates only, kept 90 days."""

import copy
import json
import os
import pathlib
import sqlite3
import tempfile
import time
import unittest
import urllib.error
import zlib
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest import mock

import network_cells10m as nc
import retention
import test_remote
from history import History
from model_demand import model_demand
from network_cells10m import NetworkCells10m
from network_evidence import NetworkEvidence
from optimizer_store import OptimizerStore

B0 = 1_790_985_600  # Fri Oct 2 2026 00:00 UTC: an hour and a ten-minute boundary
YEAR_2026 = (1_767_225_600, 1_798_761_600)
GEMMA, GPT = 'gemma-4-26b-qat-4bit', 'gpt-oss-20b'
M5_PRO_48 = ('M5', 'Pro', 48)
PRICING = {
    'fallback_input_price': 50000,
    'fallback_output_price': 200000,
    'fallback_cache_read_price': 25000,
    'prices': [
        {'model': GEMMA, 'input_price': 42000, 'output_price': 220000, 'cache_read_price': 21000},
    ],
}


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f') + '123Z'


def prov(pid, model=GEMMA, models=None, req=0, canc=0, status='online', chip=M5_PRO_48):
    return {
        'id': pid,
        'status': status,
        'current_model': model,
        'models': [model] if models is None and model else models or [],
        'requests_served': req,
        'tokens_generated': req * 100,
        'cancellations_received': canc,
        'chip_family': chip[0],
        'chip_tier': chip[1],
        'memory_gb': chip[2],
    }


def stats(t, providers, totals=(0, 0, 0), **extra):
    return {
        'snapshot_at': iso(t),
        'providers': providers,
        'total_requests': totals[0],
        'total_prompt_tokens': totals[1],
        'total_completion_tokens': totals[2],
        **extra,
    }


def steady(t, n=3, req=0):
    """A poll of n dedicated gemma Macs with the given request counter."""
    return stats(t, [prov('p%d' % i, req=req) for i in range(n)])


def by_minute(t):
    """A poll of 3 Macs serving one request a minute each."""
    return steady(t, req=int(t) // 60)


def feed(rec, start, end, make, step=60):
    """Polls every `step` s in [start, end) from make(t); the entries of the buckets closed."""
    out, t = [], start
    while t < end:
        entry = rec.observe(make(t), t)
        if entry is not None:
            out.append(entry)
        t += step
    return out


@contextmanager
def zone(name):
    old = os.environ.get('TZ')
    os.environ['TZ'] = name
    time.tzset()
    try:
        yield
    finally:
        if old is None:
            os.environ.pop('TZ', None)
        else:
            os.environ['TZ'] = old
        time.tzset()


def offset_changes(name, start, end, step=900):
    """UTC instants (to the second) in [start, end) where `name`'s UTC offset changes."""
    with zone(name):
        found, prev, t = [], time.localtime(start).tm_gmtoff, start + step
        while t < end:
            now = time.localtime(t).tm_gmtoff
            if now != prev:
                lo, hi = t - step, t
                while hi - lo > 1:
                    mid = (lo + hi) // 2
                    if time.localtime(mid).tm_gmtoff == prev:
                        lo = mid
                    else:
                        hi = mid
                found.append(hi)
            prev, t = now, t + step
    return found


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = History(pathlib.Path(self.tmp.name) / 'h.sqlite3')
        self.addCleanup(self.h.close)
        self.rec = NetworkCells10m(self.h, lambda: {'own'})
        self.rec.set_pricing(PRICING)

    def stored(self):
        with self.h.lock:
            return self.h.db.execute(
                'SELECT hour,buckets,data FROM network_cell_10m ORDER BY hour'
            ).fetchall()


class AggregationTests(Base):
    def frame(self, k):
        """The network at poll k (-1: the last poll before bucket B0; 0-9: in it)."""
        serving = 'serving' if k in (1, 3, 5, 7) else 'online'
        providers = [
            prov('d1', req=100 + 3 * (k + 1), canc=int(k >= 5), status=serving),
            prov('d2', req=50),
            prov('d3', req=20 + (k + 1)),
            prov('m1', models=[GPT, GEMMA], req=7 + (5 if k >= 4 else 0)),
            prov('s1', model=GEMMA if k < 5 else GPT, req=10 + k + 1),  # switches model
            prov('o1', req=40 + k + 1, status='offline' if k == 3 else 'online'),
            prov('r1', req=510 if 0 <= k < 6 else 500 if k < 0 else 3),  # restarts at poll 6
            prov('own', req=900 + 9 * (k + 1)),  # this Mac
            prov('big', req=5 * (k + 1), chip=('M4', 'Max', 128)),
            prov('nocell', req=k + 1, chip=(None, None, None)),
            prov('idle', model=None, models=[GEMMA]),
        ]
        if k >= 2:
            providers.append(prov('g1', req=k))  # joins after the window started
        if k < 0:
            totals = (1000, 50000, 8000)
        else:
            totals = (1200, 60000, 9000) if k == 9 else (1100, 55000, 8500)
        return stats(
            B0 - 30 if k < 0 else B0 + 30 + 60 * k,
            providers,
            totals,
            active_providers=1100 + k,
            models=[{'id': GEMMA, 'providers': 500 + k}, {'id': GPT, 'providers': 300}],
            network_utilization={
                'utilization': 0.08,
                'warm_utilization': 0.09,
                'capacity_tps': 22000.4,
                'active_requests': 400 + k,
                'queued_requests': 3 if k == 9 else 0,
                'bottleneck_model': 'qwen' if k in (0, 1, 2) else 'mimo',
            },
        )

    def test_a_bucket_keeps_counts_rates_and_the_dedicated_split(self):
        closed = [self.rec.observe(self.frame(k)) for k in range(-1, 10)]
        self.assertEqual([e and e['at'] for e in closed], [None, B0 - 600] + [None] * 9)
        entry = self.rec.observe(steady(B0 + 630))
        expect = [
            ['M4 Max|128', GEMMA, 1, 10, 1, 0, 0, 1, 50, 0, 50, 50, 5000, 0, 0, 0, 0],
            # d1-d3 have whole windows; s1 switched, o1 went offline, r1 restarted, g1 joined late.
            # 'idle' advertises gemma alone with nothing loaded: an idle dedicated Mac (B44).
            ['M5 Pro|48', GEMMA, 1, 62, 7, 4, 1, 3, 40, 1, 10, 30, 4000, 1, 1, 0, 0],
            ['M5 Pro|48', GEMMA, 0, 10, 1, 0, 0, 1, 5, 0, 5, 5, 500, 0, 0, 0, 0],
            ['M5 Pro|48', GPT, 1, 5, 1, 0, 0, 0, 0, 0, None, None, 0, 0, 0, 0, 0],
        ]
        self.assertEqual(
            entry['cells'], expect, [dict(zip(nc.CELL_FIELDS, r)) for r in entry['cells']]
        )
        self.assertEqual(
            {k: v for k, v in entry.items() if k not in ('cells', 'models')},
            {
                'at': B0,
                'polls': 10,
                'seconds': 600,  # the last poll before the bucket to its last poll
                'providers': 1104.5,
                'utilization': 0.08,
                'warm_utilization': 0.09,
                'capacity_tps': 22000,
                'active': 404.5,
                'queued': 0.3,
                'bottleneck': 'mimo',
                'requests': 200,
                'prompt_tokens': 10000,
                'completion_tokens': 1000,
            },
        )
        self.assertEqual(
            entry['models'],
            [[GEMMA, 504.5, 42000, 220000, 21000], [GPT, 300.0, 50000, 200000, 25000]],
        )
        # Stored as returned, and read back the same way.
        got = nc.rows(self.h, B0, B0 + 600)
        self.assertEqual(got['buckets'], [[entry[f] for f in nc.BUCKET_FIELDS]])
        self.assertEqual(got['cells'], [[B0] + r for r in expect])
        self.assertEqual(got['models'], [[B0] + r for r in entry['models']])
        self.assertEqual(nc.rows(self.h, B0, B0 + 600, model=GPT)['cells'], [[B0] + expect[3]])
        self.assertEqual(len(nc.rows(self.h, B0, B0 + 600, cell='M5 Pro|48')['cells']), 3)
        # The bucket before had one poll: counts only, no window.
        before = nc.rows(self.h, B0 - 600, B0)
        self.assertEqual(before['buckets'][0][:3], [B0 - 600, 1, None])
        self.assertTrue(all(r[8:] == [None] * 10 for r in before['cells']))
        self.assertEqual([r[:2] for r in self.stored()], [(B0 - 3600, 1), (B0, 1)])

    def test_no_provider_id_or_own_mac_is_written(self):
        for k in range(-1, 10):
            self.rec.observe(self.frame(k))
        self.rec.observe(steady(B0 + 630))
        text = b''.join(zlib.decompress(row[2]) for row in self.stored())
        for pid in (b'd1', b'"own"', b'big', b'nocell', b'g1', b'r1'):
            self.assertNotIn(pid, text)
        self.assertNotIn(b'900', text)  # the own Mac's counters

    def test_the_payload_is_never_changed(self):
        frames = [self.frame(k) for k in range(-1, 10)] + [steady(B0 + 630)]
        before = copy.deepcopy(frames)
        for f in frames:
            self.rec.observe(f)
        self.assertEqual(frames, before)  # the other listeners get the same dict

    def test_idle_dedicated_macs_are_kept_apart_and_break_when_they_load(self):
        """B44: Macs advertising one model with none loaded, as the public file counts them."""

        def poll(k):
            providers = [
                prov('w%d' % i, req=10 * (k + 1)) for i in range(2)  # serving gemma
            ] + [
                prov('i1', model=None, models=[GEMMA]),  # idle all along
                prov('i2', model=None, models=[GEMMA], req=3 if k >= 4 else 2),  # served once
                prov('i3', model=GEMMA if k >= 5 else None, models=[GEMMA]),  # loads: broken
                prov('i4', model=None, models=[GPT]),  # idle on a model nobody loaded
                prov('m1', model=None, models=[GPT, GEMMA]),  # two models: not dedicated
            ]
            return stats(B0 - 30 if k < 0 else B0 + 30 + 60 * k, providers)

        for k in range(-1, 10):
            self.rec.observe(poll(k))
        entry = self.rec.observe(steady(B0 + 630))
        rows = {(r[0], r[1], r[2]): dict(zip(nc.CELL_FIELDS, r)) for r in entry['cells']}
        g = rows[('M5 Pro|48', GEMMA, 1)]
        self.assertEqual((g['warm'], g['macs'], g['requests']), (2 * 10 + 5, 2, 200))
        self.assertEqual((g['idle'], g['idle_requests'], g['idle_tokens']), (2, 1, 100))
        gpt = rows[('M5 Pro|48', GPT, 1)]  # a row for idle Macs alone
        self.assertEqual(
            (gpt['warm'], gpt['macs'], gpt['requests'], gpt['req_median'], gpt['idle']),
            (0, 0, 0, None, 1),
        )
        self.assertEqual(
            set(rows), {('M5 Pro|48', GEMMA, 1), ('M5 Pro|48', GPT, 1)}
        )  # m1 advertises two models with none loaded: no row

    def test_duplicate_and_older_snapshots_are_ignored(self):
        self.rec.observe(steady(B0 + 10))
        self.rec.observe(steady(B0 + 10))  # the server's cached snapshot
        self.rec.observe(steady(B0 + 70))
        self.rec.observe(steady(B0 + 40))  # older than the last one
        entry = self.rec.observe(steady(B0 + 610))
        self.assertEqual(entry['polls'], 2)
        self.assertEqual(entry['cells'][0][3], 6)  # 3 Macs x 2 polls

    def test_without_a_whole_window_only_counts_are_kept(self):
        # Started 5 minutes into the bucket: 4 minutes of counters are too short.
        (e,) = feed(self.rec, B0 + 300, B0 + 660, by_minute)
        self.assertEqual((e['polls'], e['seconds'], e['requests']), (5, None, None))
        self.assertEqual(e['cells'], [['M5 Pro|48', GEMMA, 1, 15, 3, 0, 0] + [None] * 10])

    def test_after_a_gap_the_window_starts_at_the_bucket_s_first_poll(self):
        out = feed(self.rec, B0 - 30, B0 + 600, by_minute)
        later = B0 + 3600 + 10  # asleep for an hour, then polls from 10 s into a bucket
        out += feed(self.rec, later, later + 660, by_minute)
        self.assertEqual([e['at'] for e in out], [B0 - 600, B0, B0 + 3600])
        whole, after = out[1], out[2]
        self.assertEqual((whole['seconds'], whole['cells'][0][7:10]), (600, [3, 30, 0]))
        self.assertEqual(after['seconds'], 540)  # its first to its last poll
        self.assertEqual(after['cells'][0][7:10], [3, 27, 0])
        self.assertEqual([r[0] for r in self.stored()], [B0 - 3600, B0, B0 + 3600])

    def test_a_restart_keeps_the_hour_s_earlier_buckets(self):
        feed(self.rec, B0 + 5, B0 + 1260, by_minute)  # closes B0 and B0 + 600
        again = NetworkCells10m(self.h, lambda: set())  # the next launch
        feed(again, B0 + 1230, B0 + 1860, by_minute)  # closes B0 + 1200
        ((hour, buckets, _),) = self.stored()
        self.assertEqual((hour, buckets), (B0, 3))
        got = nc.rows(self.h, B0, B0 + 3600)['buckets']
        self.assertEqual([b[0] for b in got], [B0, B0 + 600, B0 + 1200])

    def test_an_unreadable_row_is_skipped_then_replaced(self):
        with self.h.lock:
            self.h.db.execute('INSERT INTO network_cell_10m VALUES(?,?,?)', (B0, 1, b'not zlib'))
            self.h.db.commit()
        with self.assertLogs('bloom.network_cells10m', 'WARNING'):
            self.assertEqual(nc.rows(self.h, B0, B0 + 3600)['buckets'], [])
        with self.assertLogs('bloom.network_cells10m', 'WARNING'):
            feed(self.rec, B0 + 5, B0 + 660, steady)
        self.assertEqual(self.stored()[0][1], 1)
        self.assertEqual(nc.rows(self.h, B0, B0 + 3600)['buckets'][0][0], B0)

    def test_junk_is_ignored(self):
        for junk in (None, [], {'providers': 'x'}, {'snapshot_at': iso(B0)}):
            self.assertIsNone(self.rec.observe(junk, B0))
        odd = {
            'id': 'a',
            'status': 'online',
            'current_model': GEMMA,
            'models': 'x',
            'requests_served': 'many',
            'chip_family': 'M5',
            'memory_gb': 48,
        }
        self.rec.observe({'providers': [None, 'x', {'id': 3}, odd]}, B0 + 5)  # the fetch time
        entry = self.rec.observe(steady(B0 + 605), B0 + 605)
        self.assertEqual(entry['cells'], [['M5|48', GEMMA, 0, 1, 1, 0, 0] + [None] * 10])

    def test_reads_are_bounded(self):
        for since, until in ((0, 0), (5, 1), (float('nan'), 1), (0, 8 * 86400), (-1, 5)):
            with self.assertRaises(ValueError):
                nc.rows(self.h, since, until)

    def test_a_copy_of_the_database_reads_any_range(self):
        """Analysis: a read-only sqlite3 connection to a copy, more than a week at once."""
        days = [B0 + d * 86400 for d in range(9)]
        with self.h.lock:
            self.h.db.executemany(
                'INSERT INTO network_cell_10m VALUES(?,?,?)',
                [(at, 1, nc.encode({at: {'at': at, 'cells': [], 'models': []}})) for at in days],
            )
            self.h.db.commit()
        path = self.h.db.execute('PRAGMA database_list').fetchone()[2]
        copy = sqlite3.connect('file:%s?mode=ro' % path, uri=True)
        got = nc.rows(copy, B0, B0 + 9 * 86400, max_seconds=None)
        self.assertEqual([b[0] for b in got['buckets']], days)
        with self.assertRaises(ValueError):
            nc.rows(copy, B0, B0 + 9 * 86400)  # the endpoint's week, unless asked otherwise
        copy.close()


class BoundaryTests(Base):
    def test_buckets_are_utc_ten_minute_slots(self):
        out = feed(self.rec, B0 + 539, B0 + 1800, steady)
        self.assertEqual([e['at'] for e in out], [B0, B0 + 600])
        self.assertEqual(out[1]['polls'], 10)  # B0 + 599 is in B0, B0 + 659 in the next
        e = self.rec.observe(steady(B0 + 1800))  # exactly on a boundary: the new bucket
        self.assertEqual(e['at'], B0 + 1200)
        self.assertEqual(self.rec.bucket.at, B0 + 1800)

    def check_around(self, name, change):
        """Minute polls 2 h either side of `change` in zone `name`; the closed entries."""
        with zone(name):
            h = History(':memory:')
            start = change // 600 * 600 - 7200 + 17
            out = feed(NetworkCells10m(h), start, start + 4 * 3600 + 660, by_minute)
            whole = out[1:]  # the first bucket's window starts at its own first poll
            ats = [e['at'] for e in whole]
            self.assertEqual(len(ats), 24, name)
            self.assertEqual({b - a for a, b in zip(ats, ats[1:])}, {600}, name)
            self.assertTrue(all(a % 600 == 0 for a in ats))
            self.assertEqual({e['polls'] for e in whole}, {10}, name)
            self.assertEqual({e['seconds'] for e in whole}, {600}, name)
            self.assertEqual({e['cells'][0][8] for e in whole}, {30}, name)  # requests
            # On this zone's clock every bucket starts on :00, :10, ... (its offsets are whole
            # half hours), through the repeated or skipped hour.
            for a in ats:
                local = time.localtime(a)
                self.assertEqual((local.tm_min % 10, local.tm_sec), (0, 0), (name, a))
            with h.lock:
                hours = h.db.execute('SELECT hour,buckets,data FROM network_cell_10m').fetchall()
            for hour, n, blob in hours:  # one row per UTC hour, holding only its buckets
                inside = [b['at'] for b in nc.decode(blob)['buckets']]
                self.assertEqual(hour % 3600, 0)
                self.assertLessEqual(n, 6)
                self.assertEqual(len(inside), n)
                self.assertTrue(all(hour <= at < hour + 3600 for at in inside), name)
            self.assertEqual(sum(n for _, n, _ in hours), len(out))
            h.close()
        return out

    def test_daylight_saving_time_never_moves_merges_or_skips_a_bucket(self):
        checked = 0
        for name in ('America/Chicago', 'Europe/London', 'Australia/Lord_Howe'):
            changes = offset_changes(name, *YEAR_2026)
            self.assertEqual(len(changes), 2, name)  # into and out of summer time
            for change in changes:
                self.check_around(name, change)
                checked += 1
        self.assertEqual(checked, 6)
        # A half-hour zone without DST, and UTC, store the same buckets for the same polls.
        self.assertEqual(self.check_around('Asia/Kolkata', B0), self.check_around('UTC', B0))

    def test_the_same_polls_store_the_same_rows_in_any_time_zone(self):
        start = offset_changes('America/Chicago', 1_793_000_000, 1_794_000_000)[0] - 3600
        stored = []
        for name in ('UTC', 'America/Chicago', 'Pacific/Chatham'):  # Chatham: UTC+12:45
            with zone(name):
                h = History(':memory:')
                feed(NetworkCells10m(h), start, start + 7200, by_minute)
                with h.lock:
                    rows = h.db.execute('SELECT * FROM network_cell_10m ORDER BY hour')
                    stored.append([(r[0], r[1], zlib.decompress(r[2])) for r in rows])
                h.close()
        self.assertEqual(stored[0], stored[1])
        self.assertEqual(stored[0], stored[2])


class RetentionTests(Base):
    def test_hours_older_than_90_days_go_and_newer_stay(self):
        now = B0 + 200 * 86400
        ages = (120, 91, 90.5, 89.9, 30, 0.1)
        blob = nc.encode({B0: {'at': B0, 'polls': 10, 'seconds': 600, 'cells': [], 'models': []}})
        with self.h.lock:
            self.h.db.executemany(
                'INSERT INTO network_cell_10m VALUES(?,?,?)',
                [(int((now - age * 86400) // 3600 * 3600), 1, blob) for age in ages],
            )
            self.h.db.commit()
        old = retention.BATCH
        retention.BATCH = 2  # several batches
        try:
            deleted = retention.prune(self.h, now, pause=0)
        finally:
            retention.BATCH = old
        self.assertEqual(deleted.get('network_cell_10m'), 3)
        left = [round((now - hour) / 86400, 1) for hour, _, _ in self.stored()]
        self.assertEqual(left, [89.9, 30.0, 0.1])
        self.assertEqual(retention.prune(self.h, now, pause=0), {})

    def test_the_table_keeps_the_default_90_days(self):
        self.assertEqual(retention.TABLES['network_cell_10m'], 'hour')
        self.assertEqual(retention.KEEP_SECONDS, 90 * 86400)

    def test_past_its_size_cap_the_oldest_hours_go_first(self):
        """A bigger network makes bigger hours: past the cap, fewer than 90 days stay."""
        now = B0 + 200 * 86400
        hours = [now - (30 - i) * 3600 for i in range(30)]  # 30 recent hours of 10 kB each
        with self.h.lock:
            self.h.db.executemany(
                'INSERT INTO network_cell_10m VALUES(?,?,?)',
                [(hour, 6, os.urandom(10_000)) for hour in hours],
            )
            self.h.db.commit()
        with mock.patch.dict(retention.SIZE_CAPS, {'network_cell_10m': ('data', 100_000)}):
            with self.assertLogs('bloom.retention', 'INFO'):
                deleted = retention.prune(self.h, now, pause=0)
        self.assertEqual(deleted, {'network_cell_10m': 20})
        self.assertEqual([r[0] for r in self.stored()], hours[20:])  # the newest 100 kB
        self.assertEqual(retention.prune(self.h, now, pause=0), {})  # the real cap: far under
        self.assertEqual(retention.SIZE_CAPS['network_cell_10m'], ('data', 48_000_000))


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.path = self.root / 'data' / 'history.sqlite3'

    def old_database(self):
        """A history file from a build before B33, with evidence in it."""
        h = History(self.path)
        store = OptimizerStore(h)
        NetworkEvidence(h)
        with h.lock:
            h.db.execute('INSERT INTO samples(at,tokens) VALUES(?,?)', (B0, 12.5))
            h.db.execute(
                'INSERT INTO network_cell_rates VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (B0, 'M5 Pro|48', GEMMA, 1, 6, 12, 70, 30.0, 31.0, 4.0, 0.1, None, 180.0),
            )
            h.db.commit()
        for i in range(10):
            demand = {
                'id': GEMMA,
                'active_requests': 3 + i,
                'queued_requests': 0,
                'warm_providers': 40,
                'routable_providers': 38,
            }
            store.network(B0 + 30 * i, [demand])
        h.close()

    def tables(self, db):
        """Every table's rows but SQLite's statistics, the settings cache and the new table."""
        names = db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        return {
            t: db.execute('SELECT * FROM "%s" ORDER BY 1,2' % t).fetchall()
            for (t,) in names
            if t not in ('cache', 'network_cell_10m')
        }

    def test_an_existing_database_gains_the_table_and_keeps_everything_else(self):
        from collector import Collector

        self.old_database()
        raw = sqlite3.connect(self.path)
        before = self.tables(raw)
        raw.close()
        self.assertNotIn('network_cell_10m', before)
        self.assertIn('opt_network', before)
        c = Collector(
            self.root,
            data_path=self.path,
            usage_network_enabled=False,
            discovery_enabled=False,
            support_network_enabled=False,
            forecast_enabled=False,
        )
        try:
            owners = [getattr(f, '__self__', None) for f in c.network.listeners]
            for earlier in (c.network_evidence, c.catalog_watch, c.network_health):
                self.assertLess(owners.index(earlier), owners.index(c.network_cells))
            for t in range(B0 + 5, B0 + 700, 60):  # as Network.loop hands each fetch around
                for listener in list(c.network.listeners):
                    listener('stats', by_minute(t), t)
            rows = nc.rows(c.history, B0, B0 + 600)
            self.assertEqual(len(rows['buckets']), 1)
            self.assertEqual(rows['cells'][0][1:4], ['M5 Pro|48', GEMMA, 1])
        finally:
            c.close()
            c.history.close()
        raw = sqlite3.connect(self.path)
        after = self.tables(raw)
        for table, values in before.items():
            self.assertEqual(after[table], values, table)
        self.assertEqual(raw.execute('SELECT COUNT(*) FROM network_cell_10m').fetchone()[0], 1)
        raw.close()
        h = History(self.path)  # and the next launch opens it as it is
        NetworkCells10m(h)
        self.assertEqual(len(nc.rows(h, B0, B0 + 600)['cells']), 1)
        h.close()

    def test_an_hour_saved_in_another_layout_starts_again(self):
        h = History(self.path)
        NetworkCells10m(h)
        doc = {
            'v': 0,
            'cell_fields': ['cell', 'model'],
            'model_fields': ['model'],
            'buckets': [
                {'at': B0, 'cells': [['M5 Pro|48', GEMMA], ['short']], 'models': [[GEMMA], 7]},
            ],
        }
        with h.lock:
            h.db.execute(
                'INSERT INTO network_cell_10m VALUES(?,?,?)',
                (B0, 1, zlib.compress(json.dumps(doc).encode())),
            )
            h.db.commit()
        # Still readable (missing fields are null, malformed rows left out) until this hour
        # is written again.
        got = nc.rows(h, B0, B0 + 600)
        self.assertEqual(got['cells'], [[B0, 'M5 Pro|48', GEMMA] + [None] * 15])
        self.assertEqual(got['models'], [[B0, GEMMA, None, None, None, None]])
        feed(NetworkCells10m(h), B0 + 605, B0 + 1300, steady)
        got = nc.rows(h, B0, B0 + 3600)['buckets']
        self.assertEqual([b[0] for b in got], [B0 + 600])
        h.close()


class OptNetworkTests(Base):
    """opt_network (the Manager's 30-second demand feed) and its readers are untouched."""

    def demand(self, store, at, active=5, queued=0):
        rows = [
            {
                'id': GEMMA,
                'active_requests': active,
                'queued_requests': queued,
                'warm_providers': 40,
                'routable_providers': 38,
            },
            {
                'id': GPT,
                'active_requests': 2,
                'queued_requests': 0,
                'warm_providers': 20,
                'routable_providers': 20,
            },
        ]
        store.network(at, rows)

    def opt_network(self):
        with self.h.lock:
            return self.h.db.execute('SELECT * FROM opt_network ORDER BY at,model').fetchall()

    def test_opt_network_and_its_readers_are_unchanged(self):
        store = OptimizerStore(self.h)
        for i in range(60):
            self.demand(store, B0 + 30 * i, 5 + i % 7, i % 3)
        rows = self.opt_network()
        demand = model_demand(self.h, B0, B0 + 1800, B0 + 1800)
        statements = []
        self.h.db.set_trace_callback(statements.append)
        feed(self.rec, B0 + 5, B0 + 1900, by_minute)
        self.h.db.set_trace_callback(None)
        self.assertFalse([s for s in statements if 'opt_network' in s])
        self.assertEqual(self.opt_network(), rows)
        self.assertEqual(model_demand(self.h, B0, B0 + 1800, B0 + 1800), demand)
        self.demand(store, B0 + 7200)  # its writer still works next to the new table
        self.assertEqual(len(self.opt_network()), 122)

    def test_network_evidence_reads_the_same_with_the_new_listener(self):
        """The Manager's public evidence (network_cell_rates) is the same with B33 attached."""
        results = []
        for attached in (False, True):
            h = History(':memory:')
            listeners = [NetworkEvidence(h).on_network]
            if attached:
                listeners.append(NetworkCells10m(h).on_network)
            for t in range(B0 + 5, B0 + 3 * 3600, 60):
                macs = [prov('p%d' % i, req=(t - B0) // (60 + 20 * i)) for i in range(6)]
                payload = stats(t, macs)
                for listener in listeners:
                    listener('stats', payload, t)
            with h.lock:
                rows = h.db.execute('SELECT * FROM network_cell_rates ORDER BY 1,2,3,4')
                results.append(rows.fetchall())
            h.close()
        self.assertTrue(results[0])
        self.assertEqual(results[0], results[1])

    def test_a_write_is_one_insert_per_bucket_and_polls_touch_no_database(self):
        statements = []
        self.h.db.set_trace_callback(statements.append)
        feed(self.rec, B0 + 5, B0 + 590, steady)  # ten polls inside one bucket
        self.assertEqual(statements, [])
        self.rec.observe(steady(B0 + 605))  # closes B0: reads its hour once, then one INSERT
        self.rec.observe(steady(B0 + 1205))  # closes B0 + 600: one INSERT
        self.h.db.set_trace_callback(None)
        self.assertEqual(len([s for s in statements if s.startswith('INSERT')]), 2)
        self.assertEqual(len([s for s in statements if s.startswith('SELECT')]), 1)


class HTTPTests(test_remote.RemoteHTTPBase):
    def test_the_mac_reads_it_the_phone_does_not_and_queries_are_checked(self):
        rec = self.local.RequestHandlerClass.collector.network_cells
        for t in range(B0 + 5, B0 + 1300, 60):
            rec.observe(stats(t, [prov('a', req=(t - B0) // 60), prov('b', model=GPT)]), t)
        path = '/api/network/cells10m?since=%d&until=%d' % (B0, B0 + 3600)
        with self.read(self.local, path) as response:
            body = json.load(response)
        self.assertEqual(body['cellFields'], ['at', *nc.CELL_FIELDS])
        self.assertEqual([b[0] for b in body['buckets']], [B0, B0 + 600])
        self.assertEqual(len(body['cells']), 4)
        with self.read(self.local, path + '&model=' + GPT) as response:
            self.assertEqual({r[2] for r in json.load(response)['cells']}, {GPT})
        with self.read(self.local, '/api/network/cells10m') as response:  # the last day
            body = json.load(response)
        self.assertEqual(body['until'] - body['since'], 86400)
        for query in (
            'since=nan',
            'since=10&until=5',
            'since=0&until=864000',
            'until=inf',
            'since=1&since=2',
            'hours=3',
            'since=-5&until=10',
        ):
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.read(self.local, '/api/network/cells10m?' + query)
            self.assertEqual(error.exception.code, 400, query)
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.read(self.phone, path, self.headers)
        self.assertEqual(error.exception.code, 404)
        with mock.patch.object(nc, 'rows', side_effect=sqlite3.OperationalError('locked')):
            with self.assertLogs('bloom.collector', 'ERROR'):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    self.read(self.local, path)
        self.assertEqual(error.exception.code, 503)
        # Another site's page can't read it (the usual local-listener checks).
        self.denied(self.local, path, {'Origin': 'https://example.com'})
        self.denied(self.local, path, {'Sec-Fetch-Site': 'cross-site'})


if __name__ == '__main__':
    unittest.main()
