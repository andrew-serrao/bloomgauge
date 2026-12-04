"""Autopilot floor today: the four checks, today's uptime and the downloaded-model count."""

import copy
import threading
import unittest

import autopilot_compare as ac
import autopilot_qualify as aq
from history import History

DAY = 86400
NOW = 20 * DAY + 15 * 3600  # 15:00 UTC


def run(macos='27.0', on=True, n=3, share=0.95, measured=10 * 3600):
    return aq.qualify(macos, on, n, share, measured)


def oks(result):
    return {c['key']: c['ok'] for c in result['checks']}


class QualifyTests(unittest.TestCase):
    def test_all_four_pass(self):
        r = run()
        self.assertEqual([c['key'] for c in r['checks']], list(aq.KEYS))
        self.assertEqual((r['qualifies'], r['missing']), (True, []))
        values = {c['key']: c['value'] for c in r['checks']}
        self.assertEqual(values, {'macos': '27.0', 'uptime': 0.95, 'autopilot': True, 'models': 3})

    def test_each_failure_is_missing(self):
        cases = {
            'macos': dict(macos='26.4'),
            'uptime': dict(share=0.8999),
            'autopilot': dict(on=False),
            'models': dict(n=1),
        }
        for key, kw in cases.items():
            with self.subTest(key):
                r = run(**kw)
                self.assertEqual((r['qualifies'], r['missing']), (False, [key]))
                self.assertIs(oks(r)[key], False)

    def test_boundaries_pass(self):
        r = run(macos='28.1', share=0.9, n=2)
        self.assertTrue(r['qualifies'])

    def test_unknowns_give_none_not_false(self):
        cases = {
            'macos': dict(macos=None),
            'uptime': dict(share=None),
            'autopilot': dict(on=None),
            'models': dict(n=None),
        }
        for key, kw in cases.items():
            with self.subTest(key):
                r = run(**kw)
                self.assertIsNone(oks(r)[key])
                self.assertEqual((r['qualifies'], r['missing']), (None, []))

    def test_under_an_hour_measured_is_unknown_even_when_low(self):
        r = run(share=0.1, measured=3599)
        self.assertIsNone(oks(r)['uptime'])
        self.assertIsNone(r['checks'][1]['value'])
        self.assertIsNone(r['qualifies'])
        self.assertIs(oks(run(share=0.1, measured=3600))['uptime'], False)

    def test_a_failure_beats_an_unknown(self):
        r = run(macos=None, on=False, share=None)
        self.assertEqual((r['qualifies'], r['missing']), (False, ['autopilot']))

    def test_several_missing_in_order(self):
        r = run(macos='26.0', n=0)
        self.assertEqual(r['missing'], ['macos', 'models'])

    def test_bad_inputs_are_unknown(self):
        r = aq.qualify('banana', 'yes', True, float('nan'), float('inf'))
        self.assertEqual(oks(r), {'macos': None, 'uptime': None, 'autopilot': None,
                                  'models': None})  # fmt: skip
        self.assertIsNone(r['qualifies'])
        self.assertIsNone(aq.qualify('x' * 40, True, -1, 0.95, 7200)['checks'][0]['value'])

    def test_share_is_clamped(self):
        self.assertEqual(run(share=1.2)['checks'][1]['value'], 1.0)
        self.assertEqual(run(share=-0.5)['checks'][1]['value'], 0.0)

    def test_view_adds_the_utc_day_and_rules(self):
        v = aq.view(run(), NOW, 3600.4)
        self.assertEqual(v['utcDay'], '1970-01-21')
        self.assertEqual(
            (v['measuredSeconds'], v['uptimeNeed'], v['minModels'], v['macosMajor']),
            (3600, 0.9, 2, 27),
        )
        self.assertTrue(v['qualifies'])


class UptimeTodayTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.h.db.executescript(ac.SCHEMA)

    def minutes(self, start, end, ready=60.0, device='dev'):
        self.h.db.executemany(
            "INSERT INTO autopilot_minutes VALUES('acct',?,?,?,60,'[]','shadow')",
            [(device, at, ready) for at in range(start, end, 60)],
        )

    def test_utc_day_start(self):
        self.assertEqual(aq.utc_day_start(NOW), 20 * DAY)

    def test_ready_since_utc_midnight_over_the_day_so_far(self):
        self.minutes(20 * DAY - 3600, 20 * DAY + 12 * 3600)  # yesterday's hour doesn't count
        self.minutes(20 * DAY, 20 * DAY + 60, device='other')
        share, measured = aq.uptime_today(self.h.db, 'acct', 'dev', 10 * DAY, NOW)
        self.assertEqual(measured, 15 * 3600)
        self.assertAlmostEqual(share, 12 / 15)

    def test_joined_today_counts_from_joining(self):
        joined = 20 * DAY + 10 * 3600
        self.minutes(joined, NOW)
        share, measured = aq.uptime_today(self.h.db, 'acct', 'dev', joined, NOW)
        self.assertEqual((share, measured), (1.0, 5 * 3600))

    def test_partly_ready_minutes_and_nothing_recorded(self):
        self.minutes(20 * DAY, NOW, ready=30.0)
        self.assertAlmostEqual(aq.uptime_today(self.h.db, 'acct', 'dev', None, NOW)[0], 0.5)
        self.assertEqual(aq.uptime_today(self.h.db, 'acct', 'x', None, NOW), (0.0, 15 * 3600))

    def test_no_window(self):
        self.assertEqual(aq.uptime_today(self.h.db, 'acct', 'dev', NOW + 5, NOW), (None, 0.0))


class DownloadedTests(unittest.TestCase):
    def test_count_of_listed_models_with_a_size(self):
        rows = [
            {'id': 'a', 'size_bytes': 10},
            {'id': 'a', 'size_bytes': 10},
            {'id': 'b', 'size_bytes': 0},
            {'id': '', 'size_bytes': 5},
            {'size_bytes': 5},
            'junk',
            {'id': 'c', 'size_bytes': 3.5},
        ]
        self.assertEqual(aq.downloaded_count(rows), 2)
        self.assertEqual(aq.downloaded_count([]), 0)
        self.assertIsNone(aq.downloaded_count(None))

    def test_from_the_optimizers_last_discovery(self):
        class Optimizer:
            lock = threading.Lock()
            local = [{'id': 'a', 'size_bytes': 1}, {'id': 'b', 'size_bytes': 1}]
            discovery_at = NOW - 60
            discovery_error = None

        o = Optimizer()
        self.assertEqual(ac.downloaded_models(o, NOW), 2)
        self.assertIsNone(ac.downloaded_models(o, NOW + 601))  # stale
        o.discovery_at = 0
        self.assertIsNone(ac.downloaded_models(o, NOW))  # before the first discovery
        o.discovery_at, o.discovery_error = NOW, 'Could not refresh'
        self.assertIsNone(ac.downloaded_models(o, NOW))
        self.assertEqual(copy.deepcopy(Optimizer.local)[0]['id'], 'a')  # read, not changed


if __name__ == '__main__':
    unittest.main()
