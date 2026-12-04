import pathlib
import tempfile
import unittest
from unittest import mock
from history import History
from optimizer_store import OptimizerStore


class EvidenceQueryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = History(pathlib.Path(self.tmp.name) / 'history.sqlite3')
        self.addCleanup(self.h.close)
        self.store = OptimizerStore(self.h)
        self.now = 1_790_000_040  # minute-aligned
        # A long-lived Mac collects a new provider id per daemon install.
        for i in range(250):
            self.store.identity('mac', f'provider-{i}')
        self.store.identity('other-mac', 'foreign')
        start = self.now - 3 * 86400
        self.h.db.execute('INSERT INTO opt_coverage VALUES(?,?,?)', ('account', start, self.now))
        credits, minutes = [], []
        for i in range(3 * 1440 - 3):
            at = start + i * 60
            minutes.append(('account', 'mac', at, 'a', 60, 1, 100, 10))
            credits.append(('account', 2 * i, f'provider-{i % 250}', at + 5, 'a', 1000, 10))
            credits.append(('account', 2 * i + 1, 'foreign', at + 6, 'a', 1_000_000, 10))
        self.h.db.executemany('INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)', minutes)
        self.h.db.executemany('INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)', credits)
        # Planner statistics taken while both tables were small (as on a real
        # install): the JOIN form then loops every provider over the whole window.
        self.h.db.execute('ANALYZE')
        self.h.db.execute("UPDATE sqlite_stat1 SET stat='100 100 1' WHERE tbl='opt_credits'")
        self.h.db.execute("UPDATE sqlite_stat1 SET stat='1 1 1' WHERE tbl='opt_identity'")
        self.h.db.commit()
        self.h.db.execute('ANALYZE sqlite_schema')

    def test_credit_scope_probes_identity_instead_of_rescanning_credits_per_provider(self):
        statements = []
        self.h.db.set_trace_callback(statements.append)
        try:
            result = self.store.evidence(
                'account', 'mac', self.now - 3 * 86400, self.now, self.now
            )['a']
        finally:
            self.h.db.set_trace_callback(None)
        # Only this Mac's providers count; the foreign provider's large credits never do.
        self.assertEqual(result['jobs'], 3 * 1440 - 3)
        self.assertAlmostEqual(result['usd'], result['jobs'] / 1000)
        credit_queries = [
            s for s in statements if 'opt_credits' in s and s.lstrip().upper().startswith('SELECT')
        ]
        self.assertTrue(credit_queries)
        for sql in credit_queries:
            plan = [row[3] for row in self.h.db.execute('EXPLAIN QUERY PLAN ' + sql)]
            # Credits drive the query; identity is never rescanned per credit or per provider.
            self.assertTrue(plan[0].startswith('SEARCH c USING INDEX opt_credit_time'), plan)
            self.assertFalse([p for p in plan if p.startswith(('SCAN i', 'SEARCH i'))], plan)

    def test_statistics_refresh_replaces_counts_taken_while_tables_were_small(self):
        self.assert_statistics_refresh()

    def test_statistics_refresh_on_sqlite_without_optimize_all_tables(self):
        with mock.patch('optimizer_store.sqlite3.sqlite_version_info', (3, 43, 2)):
            self.assert_statistics_refresh()

    def assert_statistics_refresh(self):
        stat = "SELECT stat FROM sqlite_stat1 WHERE tbl=? AND idx LIKE 'sqlite_autoindex_%'"
        self.assertEqual(self.h.db.execute(stat, ('opt_identity',)).fetchone()[0], '1 1 1')
        self.store.refresh_statistics()
        self.assertEqual(
            int(self.h.db.execute(stat, ('opt_identity',)).fetchone()[0].split()[0]), 251
        )
        # With analysis_limit, SQLite before 3.46 estimates large tables instead of counting.
        credits = 2 * (3 * 1440 - 3)
        self.assertAlmostEqual(
            int(self.h.db.execute(stat, ('opt_credits',)).fetchone()[0].split()[0]),
            credits,
            delta=credits // 10,
        )
        # Nothing changed tenfold since, so a second refresh leaves the statistics alone:
        # a marker count that re-analysis would overwrite must survive.
        self.h.db.execute("UPDATE sqlite_stat1 SET stat='250 1 1' WHERE tbl='opt_identity'")
        self.store.refresh_statistics()
        self.assertEqual(self.h.db.execute(stat, ('opt_identity',)).fetchone()[0], '250 1 1')


class EventNameTests(unittest.TestCase):
    """Beta 57 (BK Main): every stored event names models by display name, whichever lane wrote
    it; a leading "Loading <id>" stays raw; a second pass changes nothing; a name never fails
    the write."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = History(pathlib.Path(self.tmp.name) / 'history.sqlite3')
        self.addCleanup(self.h.close)
        self.store = OptimizerStore(self.h)

    def details(self):
        return [r[0] for r in self.h.db.execute('SELECT detail FROM opt_events ORDER BY id')]

    def test_the_events_own_model_and_the_named_ones(self):
        self.store.names = lambda: ({'Qwen3.5-9B'}, [{'id': 'Qwen3.5-9B', 'display_name': 'Qwen3.5 9B'}])
        self.store.event('a', 'd', 1, 'guardian', 'gpt-oss-20b',
                         'your model gpt-oss-20b (Manual): Darkbloom unloaded gpt-oss-20b')  # fmt: skip
        self.store.event('a', 'd', 2, 'stall-hold', None, 'Restoring Qwen3.5-9B.')
        self.assertEqual(self.details(), [
            'your model GPT-OSS 20B (Manual): Darkbloom unloaded GPT-OSS 20B',
            'Restoring Qwen 3.5 9B.',
        ])  # fmt: skip

    def test_loading_prefix_stays_raw_and_a_second_pass_changes_nothing(self):
        once = self.store.shown('Loading gpt-oss-20b again is waiting: gpt-oss-20b is busy.', 'gpt-oss-20b')
        self.assertEqual(once, 'Loading gpt-oss-20b again is waiting: GPT-OSS 20B is busy.')
        self.assertEqual(self.store.shown(once, 'gpt-oss-20b'), once)
        named = 'Watchdog restored Gemma 4 26B after 11 min.'
        self.assertEqual(self.store.shown(named, 'gemma-4-26b-qat-4bit'), named)

    def test_a_name_never_fails_the_write(self):
        self.store.names = mock.Mock(side_effect=RuntimeError('boom'))
        self.store.event('a', 'd', 1, 'manager', 'gpt-oss-20b', 'Holding gpt-oss-20b.')
        with mock.patch('model_names.display_names', side_effect=RuntimeError('boom')):
            self.store.names = None
            self.store.event('a', 'd', 2, 'manager', 'gpt-oss-20b', 'Holding gpt-oss-20b.')
        self.store.event('a', 'd', 3, 'manager', None, None)
        self.assertEqual(self.details(), ['Holding gpt-oss-20b.', 'Holding gpt-oss-20b.', None])


class CreditPollTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = History(pathlib.Path(self.tmp.name) / 'history.sqlite3')
        self.addCleanup(self.h.close)
        self.store = OptimizerStore(self.h)
        self.entries = [
            {
                'id': i,
                'created_at': '2026-09-06T04:05:58.03306Z',
                'provider_id': 'p',
                'model': 'gemma',
                'amount_micro_usd': 100 + i,
                'completion_tokens': i,
                'prompt_tokens': 1000 + i,
            }
            for i in range(200)
        ]
        self.now = 1_790_000_040

    def tokens(self):
        return self.h.db.execute(
            'SELECT id,prompt_tokens,output_tokens FROM workload_tokens ORDER BY id'
        ).fetchall()

    def test_a_repeated_poll_writes_nothing_and_a_changed_credit_is_written(self):
        self.store.credits('a', self.entries, self.now)
        tokens = [tuple(r) for r in self.tokens()]
        self.assertEqual(len(tokens), 200)
        self.h.db.commit()
        before = self.h.db.total_changes
        self.store.credits('a', self.entries, self.now)
        # Only the coverage row (one interval, replaced in place) may change.
        self.assertLessEqual(self.h.db.total_changes - before, 2)
        self.assertEqual([tuple(r) for r in self.tokens()], tokens)
        changed = [dict(self.entries[3], amount_micro_usd=-5)]
        self.store.credits('a', changed, self.now)
        row = self.h.db.execute('SELECT micro_usd FROM opt_credits WHERE id=3').fetchone()
        self.assertEqual(row[0], -5)

    def test_missing_token_counts_keep_the_held_ones_and_present_ones_replace_them(self):
        first = dict(self.entries[0], completion_tokens=None)
        self.store.credits('a', [first], self.now)
        self.assertEqual([tuple(r) for r in self.tokens()], [(0, 1000, None)])
        later = dict(self.entries[0], prompt_tokens=None, completion_tokens=7)
        self.store.credits('a', [later], self.now)
        self.assertEqual([tuple(r) for r in self.tokens()], [(0, 1000, 7)])
        blank = dict(self.entries[0], prompt_tokens=None, completion_tokens=None)
        self.store.credits('a', [blank], self.now)
        self.assertEqual([tuple(r) for r in self.tokens()], [(0, 1000, 7)])
        self.store.credits(
            'a', [dict(self.entries[0], prompt_tokens=5, completion_tokens=6)], self.now
        )
        self.assertEqual([tuple(r) for r in self.tokens()], [(0, 5, 6)])


if __name__ == '__main__':
    unittest.main()
