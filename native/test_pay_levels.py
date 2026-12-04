import os
import tempfile
import unittest

import pay_levels
from browser_view import pulse_ruler, pulse_zone
from history import History



class CheckTests(unittest.TestCase):
    def test_three_ordered_amounts(self):
        self.assertEqual(
            pay_levels.checked({'fair': 0.05, 'good': 0.1, 'great': 0.15}),
            {'fair': 0.05, 'good': 0.1, 'great': 0.15},
        )
        for bad in (
            None,
            {'fair': 0.05, 'good': 0.1},
            {'fair': 0, 'good': 0.1, 'great': 0.2},
            {'fair': 0.1, 'good': 0.1, 'great': 0.2},
            {'fair': 0.1, 'good': 0.2, 'great': 11},
            {'fair': 0.1, 'good': 0.2, 'great': float('nan')},
            {'fair': True, 'good': 2, 'great': 3},
            {'fair': '0.1', 'good': 0.2, 'great': 0.3},
            {'fair': 0.1, 'good': 0.2, 'great': 0.3, 'x': 1},
        ):
            with self.assertRaises(ValueError):
                pay_levels.checked(bad)


class SavedTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.h = History(os.path.join(self.dir.name, 'h.sqlite3'))
        self.addCleanup(self.h.close)

    def test_saved_until_changed_and_cleared(self):
        levels = pay_levels.PayLevels(self.h)
        self.assertIsNone(levels.mine())
        levels.save({'fair': 0.05, 'good': 0.1, 'great': 0.15})
        self.assertEqual(levels.view()['mine'], {'fair': 0.05, 'good': 0.1, 'great': 0.15})
        with self.assertRaises(ValueError):
            levels.save({'fair': 0.2, 'good': 0.1, 'great': 0.15})
        self.assertEqual(levels.mine()['good'], 0.1)  # a bad save keeps the last good one
        levels.save(None)
        self.assertIsNone(levels.mine())
        self.h.cache(pay_levels.CACHE_KEY, {'levels': 'x'})
        self.assertIsNone(levels.mine())


class BrowserViewTests(unittest.TestCase):
    def test_the_menu_word_uses_the_same_levels(self):
        ruler = {'hours': 168, 'p99Hour': 0.5, 'levels': {'mine': {'fair': 0.05, 'good': 0.1, 'great': 0.15}}}
        r = pulse_ruler(ruler, {})
        self.assertEqual((r['source'], r['levels'], r['fire']), ('mine', (0.05, 0.1, 0.15), 0.5))
        self.assertEqual(pulse_zone(0.012, r), 'Quiet')
        ruler['hours'] = 3
        self.assertIsNone(pulse_ruler(ruler, {})['fire'])  # no On fire of its own yet
        ruler['levels'] = {'mine': None}
        r = pulse_ruler(ruler, {})
        self.assertEqual((r['source'], r['levels']), ('unset', None))
        self.assertIsNone(pulse_zone(0.012, r))


if __name__ == '__main__':
    unittest.main()
