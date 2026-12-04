import unittest
from history import History
from optimizer_store import OptimizerStore
from ttft_history import TtftHistory

NOW = 1_790_000_000


def capacity(*rows):
    return {'models': [{'id': i, 'estimated_ttft_ms': v} for i, v in rows]}


def reputation(ms, updated=NOW, status='ok'):
    return {'status': status, 'data': {'responseTimeMs': ms, 'updatedAt': updated}}


class TtftHistoryTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.t = TtftHistory(OptimizerStore(self.h))

    def tearDown(self):
        self.h.db.close()

    def test_network_estimates_are_kept_per_model_and_bad_rows_skipped(self):
        self.t.on_network('capacity', capacity(('a', 128), ('b', 305), ('c', 0), ('d', None)), NOW)
        self.t.on_network('stats', capacity(('a', 999)), NOW)
        self.assertEqual(self.t.report('a', NOW)['net'], [[NOW // 60 * 60, 128.0]])
        self.assertEqual(self.t.report('b', NOW)['net'], [[NOW // 60 * 60, 305.0]])
        self.assertEqual(self.t.report('c', NOW)['net'], [])
        self.assertEqual(self.t.report(None, NOW)['net'], [])

    def test_mac_figure_only_from_a_fresh_signed_in_reading(self):
        self.t.observe_mac(reputation(240), NOW)
        self.t.observe_mac(reputation(250, updated=NOW - 600), NOW + 60)
        self.t.observe_mac(reputation(260, status='stale'), NOW + 120)
        self.t.observe_mac({'status': 'ok', 'data': None}, NOW + 180)
        self.t.observe_mac(reputation(None), NOW + 240)
        self.assertEqual(self.t.report(None, NOW + 300)['mac'], [[NOW // 60 * 60, 240.0]])

    def test_report_covers_three_hours_and_rows_older_than_45_days_are_pruned(self):
        old = NOW - 4 * 3600
        self.t.on_network('capacity', capacity(('a', 100)), old)
        self.t.on_network('capacity', capacity(('a', 120)), NOW)
        self.assertEqual([r[1] for r in self.t.report('a', NOW)['net']], [120.0])
        self.t.on_network('capacity', capacity(('a', 130)), NOW + 8 * 86400)
        rows = self.h.db.execute('SELECT COUNT(*) FROM ttft_samples').fetchone()[0]
        self.assertEqual(rows, 3)  # a week on, nothing is pruned yet
        self.t.on_network('capacity', capacity(('a', 140)), NOW + 46 * 86400)
        rows = self.h.db.execute('SELECT COUNT(*) FROM ttft_samples').fetchone()[0]
        self.assertEqual(rows, 2)  # past 45 days only the first two go; the day-8 row stays


if __name__ == '__main__':
    unittest.main()
