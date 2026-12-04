import re
import unittest
from pathlib import Path
from history import History
from optimizer_store import OptimizerStore
from export_data import HEADER, earnings_csv


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.s = OptimizerStore(self.h)
        self.s.identity('mac', 'provider')

    def tearDown(self):
        self.h.close()

    def credit(self, n, at, model, micro, provider='provider', account='owner'):
        self.h.db.execute(
            'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
            (account, n, provider, at, model, micro, 10),
        )
        self.h.db.commit()

    def test_groups_by_day_and_model_for_this_mac_only(self):
        base = 1788000000
        self.credit(1, base, 'a', 1500000)
        self.credit(2, base + 60, 'a', 500000)
        self.credit(3, base + 120, 'b', 250000)
        self.credit(4, base + 180, 'a', 999, provider='other')
        self.credit(5, base + 240, 'a', 999, account='someone-else')
        out = earnings_csv(self.s, 'owner', 'mac', base + 86400 * 3)
        lines = out['csv'].splitlines()
        self.assertEqual(lines[0], 'date,model,earnings_usd,tokens,jobs,tiny_jobs')
        self.assertEqual(len(lines), 3)
        self.assertIn('a,2.000000,20,2,0', lines[1])
        self.assertIn('b,0.250000,10,1,0', lines[2])
        self.assertNotIn('owner', out['csv'])
        self.assertNotIn('mac', out['csv'].replace('date,model', ''))

    def test_counts_jobs_and_tiny_jobs_but_not_base_rewards(self):
        base = 1788000000
        self.credit(1, base, 'a', 1)
        self.credit(2, base + 60, 'a', 2)
        self.credit(3, base + 120, 'a', 150)
        self.credit(4, base + 180, 'base_reward', 1)
        out = earnings_csv(self.s, 'owner', 'mac', base + 86400 * 3)
        rows = [line.split(',') for line in out['csv'].splitlines()[1:]]
        self.assertEqual([(r[1], r[4], r[5]) for r in rows], [('a', '3', '2'), ('base_reward', '0', '0')])

    def test_no_account_gives_header_only(self):
        out = earnings_csv(self.s, '', '', 1788000000)
        self.assertEqual(out['csv'], 'date,model,earnings_usd,tokens,jobs,tiny_jobs\n')

    def test_bad_timezone(self):
        with self.assertRaises(ValueError):
            earnings_csv(self.s, 'owner', 'mac', 1788000000, 'Nope/Nope')


class SaveGuardTests(unittest.TestCase):
    def test_the_mac_save_guard_accepts_exactly_this_header(self):
        # App.swift saveDiagnostics refuses a CSV whose first line is not the known header; a header
        # change here that the guard misses makes Export my data fail ("failed") on the Mac.
        source = (Path(__file__).with_name('App.swift')).read_text()
        found = re.findall(r'text\.hasPrefix\("(date,model,[^"]*)"\)', source)
        self.assertEqual(found, [','.join(HEADER) + '\\n'])


if __name__ == '__main__':
    unittest.main()
