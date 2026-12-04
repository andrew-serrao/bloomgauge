import threading
import unittest

import live_group

H = 1793000000


class Shared:
    """Stands in for shared_pay.SharedPay: `lives` as parse_live makes them, live() and spread()."""

    def __init__(self, lives, spreads=None, now=H):
        self.lock = threading.Lock()
        self.lives = lives
        self.spreads = spreads or {}
        self.now = now

    def live(self, cell, model):
        row = (self.lives.get(cell) or {}).get(model) or (self.lives.get(cell.split('|')[0]) or {}).get(model)
        return row if row and self.now - row[0] <= 1200 else None

    def spread(self, cell, model):
        return (self.spreads.get(cell.split('|')[0]) or {}).get(model)


class RowsTests(unittest.TestCase):
    def test_one_mac_of_the_type_with_its_chip_range(self):
        shared = Shared({'M5 Pro|48': {'gemma': (H - 60, 1, 0.06, 0.9, 0.05)}}, {'M5 Pro': {'gemma': 2.0}})
        r = live_group.rows(shared, 'M5 Pro|48')['gemma']
        self.assertEqual((r['usd'], r['macs'], r['until'], r['group']), (0.06, 1, H - 60, 'M5 Pro|48'))
        self.assertAlmostEqual(r['low'], 0.03)
        self.assertAlmostEqual(r['high'], 0.12)

    def test_the_chip_speaks_for_a_model_the_type_has_none_of(self):
        shared = Shared({'M5 Pro': {'qwen': (H - 60, 2, 0.1, 1.5, 0.1)}})
        r = live_group.rows(shared, 'M5 Pro|48')['qwen']
        self.assertEqual(r['group'], 'M5 Pro|all')
        self.assertIsNone(r['low'])

    def test_stale_or_odd_rows_and_no_cell_give_none(self):
        shared = Shared({'M5 Pro|48': {'old': (H - 1300, 3, 0.1, 1, 0.1), 'bad': (H, 1, -1, 1, 0)}})
        self.assertEqual(live_group.rows(shared, 'M5 Pro|48'), {})
        self.assertEqual(live_group.rows(shared, None), {})
        self.assertIsNone(live_group.view(shared, 'M5 Pro|48'))


class OverlayTests(unittest.TestCase):
    def test_a_live_range_replaces_the_hourly_one_and_the_rest_stay(self):
        hourly = {'gemma': {'low': 0.01, 'mid': 0.02, 'high': 0.04, 'hours': 6, 'macs': 5, 'window': 24, 'group': 'M5 Pro|48'},
                  'qwen': {'low': 0.1, 'mid': 0.2, 'high': 0.3, 'hours': 6, 'macs': 5, 'window': 24, 'group': 'M5 Pro|48'}}
        live = {'gemma': {'usd': 0.06, 'macs': 1, 'until': H, 'group': 'M5 Pro|48', 'low': 0.03, 'high': 0.12},
                'qwen': {'usd': 0.5, 'macs': 1, 'until': H, 'group': 'M5 Pro|48', 'low': None, 'high': None}}
        out = live_group.overlay_bands(hourly, live)
        self.assertEqual(out['gemma'], {'low': 0.03, 'mid': 0.06, 'high': 0.12, 'hours': 1, 'macs': 1,
                                        'window': 1, 'group': 'M5 Pro|48', 'live': H})
        self.assertEqual(out['qwen'], hourly['qwen'])
        self.assertEqual(live_group.overlay_bands(None, {}), {})


if __name__ == '__main__':
    unittest.main()
