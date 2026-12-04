import tempfile, pathlib, sqlite3, threading, time, unittest, unittest.mock
from history import History, epoch


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')

    def tearDown(self):
        self.h.close()

    def test_fresh_means_no_data_when_this_run_opened_the_database(self):
        self.assertTrue(self.h.fresh)
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / 'history.sqlite3'
            first = History(path)
            self.assertTrue(first.fresh)
            first.close()
            again = History(path)  # tables, but nothing in them: still BloomGauge's first data
            self.assertTrue(again.fresh)
            again.cache('setup-v1', {'completed': False})
            self.assertTrue(again.fresh)  # decided when it opened
            again.close()
            later = History(path)
            self.assertFalse(later.fresh)
            later.close()
            samples = pathlib.Path(d) / 'samples.sqlite3'
            only = History(samples)
            only.save_sample(100, {'tokensPerSecond': 1}, {})
            only.close()
            self.assertFalse(History(samples).fresh)
            broken = pathlib.Path(d) / 'broken.sqlite3'
            broken.write_bytes(b'not a database' * 100)
            with self.assertRaises(Exception):
                History(broken)  # unreadable: opening fails as before, never "fresh"

    def test_variable_precision_dates(self):
        self.assertEqual(epoch('2026-09-06T04:05:58.03306Z'), epoch('2026-09-06T04:05:58.033060Z'))

    def test_one_second_fahrenheit(self):
        for i in [100, 101]:
            self.h.save_sample(i, {'tokensPerSecond': 12}, {'cpuTemp': 50, 'gpuTemp': 60})
        d = self.h.chart(99, 102)
        self.assertEqual(d['bucketSeconds'], 1)
        self.assertEqual(len(d['samples']), 2)
        self.assertEqual(d['samples'][0]['cpuTempF'], 122)
        self.assertEqual(d['samples'][0]['gpuTempF'], 140)

    def test_custom_range_bounded_output(self):
        for i in range(4000):
            self.h.save_sample(i + 100, {'tokensPerSecond': i}, {})
        self.assertLessEqual(len(self.h.chart(100, 5000)['samples']), 601)
        self.assertEqual(self.h.chart(2000, 2020)['count'], 21)

    def test_gaps(self):
        for i in [100, 101, 140]:
            self.h.save_sample(i, {'tokensPerSecond': 1}, {})
        d = self.h.chart(90, 150)
        self.assertEqual(len(d['samples']), 4)
        self.assertIsNone(d['samples'][2]['tokensPerSecond'])

    def test_credit_pages_dedupe_and_accounts(self):
        rows = [
            {
                'id': i,
                'created_at': '2026-09-06T04:05:58.03306Z',
                'model': 'gemma',
                'amount_micro_usd': i,
                'completion_tokens': i,
            }
            for i in range(250)
        ]
        self.h.save_credits('a', rows)
        self.h.save_credits('a', rows)
        self.h.save_credits('b', rows[:10])
        a = self.h.credits('a', 0, 9999999999, 1, 100)
        b = self.h.credits('a', 0, 9999999999, 2, 100)
        self.assertEqual(a['count'], 250)
        self.assertEqual(len(a['entries']), 100)
        self.assertFalse({x['id'] for x in a['entries']} & {x['id'] for x in b['entries']})
        self.assertEqual(self.h.credits('b', 0, 9999999999, 1, 100)['count'], 10)

    def test_credit_summary_counts_tiny_jobs_but_not_base_rewards_or_refunds(self):
        pays = [('gemma', 1), ('gemma', 2), ('gemma', 0), ('gemma', 3), ('gemma', 150), ('gemma', -40), ('base_reward', 1)]
        rows = [
            {
                'id': i,
                'created_at': '2026-09-06T04:05:58.03306Z',
                'model': model,
                'amount_micro_usd': micro,
                'completion_tokens': 1,
            }
            for i, (model, micro) in enumerate(pays)
        ]
        self.h.save_credits('a', rows)
        summary = self.h.credits('a', 0, 9999999999, 1, 100)['summary']
        self.assertEqual(summary['count'], 7)
        self.assertEqual(summary['tinyCount'], 3)  # paid 1, 2 and 0 micro-dollars
        only = self.h.credits('a', 0, 9999999999, 1, 100, category='base_reward')['summary']
        self.assertEqual(only['tinyCount'], 0)

    def test_reopen(self):
        with tempfile.TemporaryDirectory() as folder:
            p = pathlib.Path(folder) / 'db'
            a = History(p)
            a.save_sample(123, {'tokensPerSecond': 5}, {})
            a.close()
            b = History(p)
            self.assertEqual(b.chart(1, 500)['samples'][0]['tokensPerSecond'], 5)
            b.close()

    def test_network_rates(self):
        d = {
            'bucket_seconds': 60,
            'time_series': [
                {
                    'timestamp': '2026-09-06T04:00:00Z',
                    'requests': 120,
                    'prompt_tokens': 600,
                    'completion_tokens': 300,
                }
            ],
        }
        self.h.save_network_series(d)
        self.h.save_network_series(d)
        r = self.h.chart(0, 9999999999, True)
        self.assertEqual(r['samples'][0]['requestsPerMinute'], 120)
        self.assertEqual(r['samples'][0]['tokensPerSecond'], 5)
        self.assertEqual(r['count'], 1)

    def test_finer_network_data_does_not_double_count(self):
        coarse = {
            'bucket_seconds': 3600,
            'time_series': [
                {
                    'timestamp': '2026-09-06T04:00:00Z',
                    'requests': 3600,
                    'prompt_tokens': 0,
                    'completion_tokens': 3600,
                }
            ],
        }
        fine = {
            'bucket_seconds': 60,
            'time_series': [
                {
                    'timestamp': '2026-09-06T04:30:00Z',
                    'requests': 60,
                    'prompt_tokens': 0,
                    'completion_tokens': 60,
                }
            ],
        }
        self.h.save_network_series(coarse)
        self.h.save_network_series(fine)
        d = self.h.chart(0, 9999999999, True)
        self.assertEqual(d['count'], 1)
        self.assertEqual(d['samples'][0]['requestsPerMinute'], 60)

    def test_monitor_hours_survive_source_rotation(self):
        def sample(at):
            return {
                'hours': [{'at': at, 'usd': 1, 'jobs': 2, 'categories': {}}],
                'coverageStartedAt': at,
                'gaps': 0,
                'updatedAt': at,
                'status': 'ok',
            }

        self.h.save_monitor('a', sample(100))
        d = self.h.save_monitor('a', sample(200))
        self.assertEqual(len(d['hours']), 2)
        self.assertEqual(d['coverageStartedAt'], 100)
        self.assertIsNone(self.h.cache('monitor:b'))


class QuitSaveTests(unittest.TestCase):
    """b51: Quit's final save (collector.run -> History.flush). On Oct 1-2 it was an unlocked
    commit that raced the threads still finishing their last round, and Quit stopped with
    'cannot commit - no transaction is active'."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = pathlib.Path(self.tmp.name) / 'history.sqlite3'
        self.h = History(self.path)

    def tearDown(self):
        self.h.close()
        self.tmp.cleanup()

    def saved(self, sql):
        """What the next launch reads: committed rows only, from its own connection."""
        db = sqlite3.connect(str(self.path))
        try:
            return [row[0] for row in db.execute(sql)]
        finally:
            db.close()

    def test_the_quit_save_keeps_rows_written_just_before_quit(self):
        self.h.flush()  # nothing written yet: no transaction open, nothing to raise
        for at in (100, 101, 102):  # fewer than a batch of 5: not committed yet
            self.h.save_sample(at, {'tokensPerSecond': 1}, {})
        self.assertTrue(self.h.db.in_transaction)
        self.assertEqual(self.saved('SELECT at FROM samples'), [])
        self.h.flush()
        self.assertFalse(self.h.db.in_transaction)
        self.assertEqual(self.h.pending, 0)
        self.h.flush()  # the second save of a Quit during a model switch: nothing left open
        self.assertEqual(self.saved('SELECT at FROM samples ORDER BY at'), [100, 101, 102])

    def test_the_quit_save_never_races_another_threads_commit(self):
        """The sampler still commits its batches while Quit saves. The unlocked commit raised
        within milliseconds here (sqlite3.OperationalError on Python 3.9 and 3.12, or a bare
        SystemError on 3.12 when the other thread's commit cleared the error first)."""
        # Bounded on purpose: an unbounded sampler re-taking the (unfair) lock in a tight loop
        # could starve this thread's flush inside the full suite and write rows until the run
        # was killed. A fixed number of samples, a yield between them, and a capped flush loop.
        samples, written = 2000, []

        def sampler():
            for at in range(1000, 1000 + samples):
                self.h.save_sample(at, {'tokensPerSecond': 1}, {})
                written.append(at)
                time.sleep(0)

        thread = threading.Thread(target=sampler, daemon=True)
        thread.start()
        for _ in range(100000):
            self.h.flush()
            if not thread.is_alive():
                break
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.h.flush()
        self.assertEqual(len(written), samples)
        self.assertEqual(self.saved('SELECT COUNT(*) FROM samples'), [samples])

    def test_the_quit_save_waits_for_another_writers_batch(self):
        """Never half of another thread's batch: the save waits for the lock it holds."""
        holding, finish, done = threading.Event(), threading.Event(), threading.Event()

        def writer():
            with self.h.lock:
                self.h.db.execute("INSERT INTO cache VALUES('first',1,'1')")
                holding.set()
                finish.wait(5)
                self.h.db.execute("INSERT INTO cache VALUES('second',1,'2')")
                self.h.db.commit()

        def quit_save():
            self.h.flush()
            done.set()

        writing = threading.Thread(target=writer, daemon=True)
        writing.start()
        self.assertTrue(holding.wait(5))
        quitting = threading.Thread(target=quit_save, daemon=True)
        quitting.start()
        self.assertFalse(done.wait(0.2))  # waits for the writer to finish its batch
        self.assertEqual(self.saved('SELECT key FROM cache'), [])
        finish.set()
        writing.join(5)
        quitting.join(5)
        self.assertTrue(done.is_set())
        self.assertEqual(self.saved('SELECT key FROM cache ORDER BY key'), ['first', 'second'])


class DiskWriteTests(unittest.TestCase):
    """The collector polls the newest 1,000 credits every ~20 s; only what changed may be written."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = History(pathlib.Path(self.tmp.name) / 'history.sqlite3')
        self.addCleanup(self.h.close)
        self.rows = [
            {
                'id': i,
                'created_at': '2026-09-06T04:05:58.03306Z',
                'model': 'gemma',
                'amount_micro_usd': 100 + i,
                'completion_tokens': i,
            }
            for i in range(300)
        ]

    def stored(self):
        return self.h.db.execute('SELECT * FROM credits ORDER BY id').fetchall()

    def test_a_repeated_poll_writes_no_credit_rows(self):
        self.assertEqual(self.h.save_credits('a', self.rows), set(range(300)))
        before, rowids = (
            self.h.db.total_changes,
            self.h.db.execute('SELECT rowid FROM credits').fetchall(),
        )
        self.assertEqual(self.h.save_credits('a', self.rows), set())
        self.assertEqual(self.h.db.total_changes, before)
        self.assertEqual(self.h.db.execute('SELECT rowid FROM credits').fetchall(), rowids)

    def test_new_and_corrected_credits_are_still_written(self):
        self.h.save_credits('a', self.rows)
        fixed = dict(self.rows[5], amount_micro_usd=-40)
        later = dict(self.rows[0], id=900)
        self.assertEqual(self.h.save_credits('a', [fixed, self.rows[6], later]), {900})
        by_id = {r['id']: r for r in self.stored()}
        self.assertEqual(by_id[5]['micro_usd'], -40)
        self.assertEqual(by_id[6]['micro_usd'], 106)
        self.assertIn(900, by_id)
        self.assertEqual(len(by_id), 301)

    def test_one_id_twice_in_a_poll_keeps_the_last_like_insert_or_replace(self):
        twice = [dict(self.rows[1], amount_micro_usd=7), dict(self.rows[1], amount_micro_usd=8)]
        self.h.save_credits('a', twice)
        self.assertEqual([r['micro_usd'] for r in self.stored()], [8])

    def test_other_accounts_share_ids_without_hiding_each_other(self):
        self.h.save_credits('a', self.rows[:10])
        self.assertEqual(self.h.save_credits('b', self.rows[:10]), set(range(10)))
        self.assertEqual(self.h.db.execute('SELECT count(*) FROM credits').fetchone()[0], 20)

    def test_sliced_charts_match_one_query_over_gaps_and_odd_ranges(self):
        import random
        import history

        rng = random.Random(3)
        rows = [
            (t, rng.random() * 50, rng.random(), rng.random(), 20.0, 40.0 + t % 7, 50.0)
            for t in range(1000, 9000)
            if not 3000 < t < 3400 and t % 11 != 0
        ]
        self.h.db.executemany('INSERT INTO samples VALUES(?,?,?,?,?,?,?)', rows)
        self.h.db.executemany(
            'INSERT INTO network VALUES(?,?,?,?,?)',
            [(t, 60, t % 5, 3, 4 + t % 9) for t in range(1020, 9000, 60) if t % 420],
        )
        self.h.db.commit()
        ranges = [(0, 99999), (1000, 9000), (1234, 8765), (2999, 3401), (8990, 9500), (50, 1100)]
        for network in (False, True):
            for args in ranges:
                with unittest.mock.patch.object(history, 'CHART_SLICE_ROWS', 10**9):
                    whole = self.h.chart(*args, network)
                for size in (1, 7, 300):
                    with unittest.mock.patch.object(history, 'CHART_SLICE_ROWS', size):
                        self.assertEqual(self.h.chart(*args, network), whole, (network, args, size))
        self.assertGreater(whole['count'], 0)

    def test_sorts_stay_in_memory_on_every_connection(self):
        memory = 2  # PRAGMA temp_store: 0 default, 1 file, 2 memory
        self.assertEqual(self.h.db.execute('PRAGMA temp_store').fetchone()[0], memory)
        with self.h.reader() as db:
            self.assertEqual(db.execute('PRAGMA temp_store').fetchone()[0], memory)


if __name__ == '__main__':
    unittest.main()
