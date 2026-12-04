"""evidence() reuses its 30-day aggregation between callers (evidence_memo) but never serves a
result that misses a row: new pay, coverage, identity, uncommitted writes, old snapshots and
other connections' commits all force a fresh read."""

import pathlib
import sqlite3
import tempfile
import unittest
from unittest import mock
from history import History
from optimizer_store import OptimizerStore
from demand_baselines import read_view

NOW = 1_790_000_040  # minute-aligned


class EvidenceMemoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = pathlib.Path(self.tmp.name) / 'history.sqlite3'
        self.h = History(self.path)
        self.addCleanup(self.h.close)
        self.store = OptimizerStore(self.h)
        self.store.identity('mac', 'p1')
        start = NOW - 2 * 86400
        db = self.h.db
        db.execute('INSERT INTO opt_coverage VALUES(?,?,?)', ('acct', start, NOW))
        db.executemany(
            'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
            [('acct', 'mac', start + i * 60, 'a', 60, 1, 100, 10) for i in range(2 * 1440)],
        )
        db.executemany(
            'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
            [('acct', i, 'p1', start + i * 60 + 5, 'a', 1000, 10) for i in range(2 * 1440)],
        )
        db.commit()
        self.next_id = 10_000

    def read(self, now=NOW, start=None, view=True):
        start = NOW - 86400 if start is None else start
        if not view:
            return self.store.evidence('acct', 'mac', start, now, now)
        with read_view(self.store) as v:
            return v.evidence('acct', 'mac', start, now, now)

    def credit(self, at, usd=1.0, commit=True):
        self.next_id += 1
        self.h.db.execute(
            'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
            ('acct', self.next_id, 'p1', at, 'a', int(usd * 1e6), 10),
        )
        if commit:
            self.h.db.commit()

    def groups_calls(self):
        return mock.patch.object(
            OptimizerStore, '_evidence_groups', autospec=True, side_effect=OptimizerStore._evidence_groups
        )

    def test_second_read_in_the_same_minute_is_reused_and_equal(self):
        first = self.read()
        with self.groups_calls() as calls:
            self.assertEqual(self.read(NOW + 30), first)  # same whole minutes
            self.assertEqual(self.read(NOW + 15, view=False), first)
        self.assertEqual(calls.call_count, 0)

    def test_new_pay_in_an_old_minute_is_seen_at_once(self):
        before = self.read()['a']['usd']
        self.credit(NOW - 3600 + 10, 2.0)
        self.assertAlmostEqual(self.read()['a']['usd'], before + 2.0)

    def test_pay_for_the_minute_being_sampled_keeps_the_entry(self):
        self.read()
        with self.groups_calls() as calls:
            self.credit(NOW - 30)  # after the last whole minute this window reads
            self.read()
        self.assertEqual(calls.call_count, 0)

    def test_an_uncommitted_write_is_never_kept(self):
        base = self.read()['a']['usd']
        self.credit(NOW - 3600 + 10, 5.0, commit=False)  # snapshot cannot see it yet
        self.assertAlmostEqual(self.read()['a']['usd'], base)
        self.h.db.commit()
        self.assertAlmostEqual(self.read()['a']['usd'], base + 5.0)

    def test_an_old_snapshot_is_not_kept_after_a_commit(self):
        base = self.read()['a']['usd']
        self.store.memo.entries.clear()  # so the snapshot below reads and offers its result
        with read_view(self.store) as v:
            self.credit(NOW - 3600 + 10, 3.0)  # committed after this snapshot began
            stale = v.evidence('acct', 'mac', NOW - 86400, NOW, NOW)
        self.assertAlmostEqual(stale['a']['usd'], base)  # the snapshot's own view
        self.assertAlmostEqual(self.read()['a']['usd'], base + 3.0)  # but it was not kept

    def test_coverage_and_identity_changes_drop_everything(self):
        self.read()
        self.h.db.execute('DELETE FROM opt_coverage')
        self.h.db.commit()
        self.assertEqual(self.read(), {})
        self.h.db.execute('INSERT INTO opt_coverage VALUES(?,?,?)', ('acct', NOW - 2 * 86400, NOW))
        self.h.db.commit()
        usd = self.read()['a']['usd']
        self.h.db.execute('DELETE FROM opt_identity')
        self.h.db.commit()
        self.assertEqual(self.read()['a']['usd'], 0)
        self.assertGreater(usd, 0)

    def test_another_connections_commit_drops_the_entry(self):
        base = self.read()['a']['usd']
        other = sqlite3.connect(self.path)
        other.execute(
            'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
            ('acct', 99_999, 'p1', NOW - 3600 + 20, 'a', 4_000_000, 10),
        )
        other.commit()
        other.close()
        self.assertAlmostEqual(self.read()['a']['usd'], base + 4.0)

    def test_sampling_and_deleting_minutes_are_seen(self):
        base = self.read()['a']['hours']
        self.h.db.execute('DELETE FROM opt_ready_minutes WHERE at=?', (NOW - 7200,))
        self.h.db.commit()
        self.assertAlmostEqual(self.read()['a']['hours'], base - 1 / 60)

    def test_callers_get_their_own_copies(self):
        a = self.read()
        a['a']['minutes'][0]['usd'] = 999
        a['a']['minutes'].clear()
        a['a']['perModel']['a']['usd'] = 999
        b = self.read()
        self.assertNotEqual(b['a']['minutes'], [])
        self.assertNotEqual(b['a']['minutes'][0]['usd'], 999)
        self.assertNotEqual(b['a']['perModel']['a']['usd'], 999)

    def test_switch_downtime_is_read_fresh(self):
        self.read()
        self.h.db.execute(
            'INSERT INTO opt_events(account,device,at,kind,model,detail,downtime) VALUES(?,?,?,?,?,?,?)',
            ('acct', 'mac', NOW - 600, 'switch', 'a', '', 120),
        )
        self.h.db.commit()
        self.assertAlmostEqual(self.read()['a']['switchMinutes'], 2.0)

    def test_a_failing_callback_never_breaks_a_write(self):
        self.read()
        with mock.patch('evidence_memo.min', side_effect=RuntimeError, create=True):
            self.credit(NOW - 3600 + 10, 1.0)  # must not raise
        self.assertEqual(self.store.memo.entries, {})


if __name__ == '__main__':
    unittest.main()
