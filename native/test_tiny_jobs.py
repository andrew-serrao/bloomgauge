import pathlib
import tempfile
import unittest

import tiny_jobs
from history import History
from optimizer_store import OptimizerStore


class SummarizeTests(unittest.TestCase):
    def test_is_tiny_is_pay_not_tokens(self):
        # Oct 23: 15 in + 1 out on Gemma paid 1 micro-dollar; a normal job pays about 150.
        self.assertTrue(tiny_jobs.is_tiny(1))
        self.assertTrue(tiny_jobs.is_tiny(2))
        self.assertTrue(tiny_jobs.is_tiny(0))
        self.assertFalse(tiny_jobs.is_tiny(3))
        self.assertFalse(tiny_jobs.is_tiny(-5))  # a refund is not a job
        self.assertFalse(tiny_jobs.is_tiny(None))

    def test_on_needs_twenty_jobs_and_thirty_percent(self):
        self.assertTrue(tiny_jobs.summarize(226, 189)['on'])  # the worst hour, 03Z
        self.assertTrue(tiny_jobs.summarize(20, 6)['on'])
        self.assertFalse(tiny_jobs.summarize(20, 5)['on'])
        self.assertFalse(tiny_jobs.summarize(19, 19)['on'])  # too few to say
        self.assertFalse(tiny_jobs.summarize(0, 0)['on'])
        # Oct 22 17Z: 661 jobs, one tiny.
        self.assertFalse(tiny_jobs.summarize(661, 1)['on'])

    def test_base_rewards_ride_along_and_are_not_jobs(self):
        s = tiny_jobs.summarize(40, 0, 3600, 0.0215, 12)
        self.assertEqual((s['baseUsd'], s['baseRows'], s['jobs']), (0.0215, 12, 40))
        for bad in (None, 'x', float('nan'), -1):
            self.assertEqual(tiny_jobs.summarize(0, 0, 3600, bad, 0)['baseUsd'], 0.0)

    def test_counts_are_kept_sane(self):
        s = tiny_jobs.summarize(10, 50)
        self.assertEqual((s['jobs'], s['tiny'], s['share']), (10, 10, 1.0))
        self.assertEqual(tiny_jobs.summarize(None, None)['jobs'], 0)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = History(pathlib.Path(self.tmp.name) / 'history.sqlite3')
        self.addCleanup(self.h.close)
        self.store = OptimizerStore(self.h)
        self.now = 1_790_000_000
        self.store.identity('mac', 'mine')
        self.store.identity('other-mac', 'foreign')
        self.n = 0

    def credit(self, provider, ago, micro, model='gemma', account='account'):
        self.n += 1
        self.h.db.execute(
            'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
            (account, self.n, provider, self.now - ago, model, micro, 1),
        )

    def test_counts_this_macs_last_hour_only(self):
        for i in range(30):
            self.credit('mine', 60 + i, 1)  # tiny
        for i in range(20):
            self.credit('mine', 100 + i, 150)  # normal
        self.credit('mine', 10, 0)  # zero pay is tiny too
        self.credit('mine', 20, -40)  # a refund is not a job
        self.credit('mine', 30, 1792, model='base_reward')  # not a job
        for i in range(12):  # the account's base rewards: one every 5 minutes
            self.h.db.execute(
                'INSERT INTO credits VALUES(?,?,?,?,?,?)',
                ('account', 1000 + i, self.now - 300 * i - 10, 'base_reward', 1792, 0),
            )
        self.h.db.execute(
            'INSERT INTO credits VALUES(?,?,?,?,?,?)', ('account', 2000, self.now - 5000, 'base_reward', 1792, 0)
        )  # before the hour
        self.credit('mine', 4000, 1)  # before the hour
        for i in range(50):
            self.credit('foreign', 50 + i, 1)  # another Mac's
        self.h.db.commit()
        got = self.store.tiny_jobs('account', 'mac', self.now)
        self.assertEqual((got['jobs'], got['tiny']), (51, 31))
        self.assertEqual(got['share'], 0.608)
        self.assertEqual((got['baseRows'], got['baseUsd']), (12, 0.021504))
        self.assertTrue(got['on'])

    def test_quiet_hour_is_off_and_no_identity_is_none(self):
        for i in range(40):
            self.credit('mine', 60 + i, 150)
        self.h.db.commit()
        got = self.store.tiny_jobs('account', 'mac', self.now)
        self.assertEqual((got['jobs'], got['tiny'], got['on']), (40, 0, False))
        self.assertIsNone(self.store.tiny_jobs('', 'mac', self.now))
        self.assertIsNone(self.store.tiny_jobs('account', '', self.now))
        self.assertEqual(self.store.tiny_jobs('account', 'nobody', self.now)['jobs'], 0)


if __name__ == '__main__':
    unittest.main()
