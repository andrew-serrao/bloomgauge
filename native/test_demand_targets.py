"""The current model's confirmed last five minutes of pay (demand_targets.fresh_paid)."""

import unittest
from demand_targets import fresh_paid
from model_combinations import selection_key
from test_fixtures_demand import NOW


def live(rate=0.113):
    raw = {'advertised_models': ['gemma'], 'started_at': NOW - 7200, 'written_at': NOW - 1}
    session = {
        'id': 65,
        'models': ['gemma'],
        'status': 'active',
        'performance': {'status': 'counting'},
        'startedAt': NOW - 7200,
        'providerStartedAt': NOW - 7200,
        'lastSeenAt': NOW - 1,
    }
    pulse = {
        'sessionId': 65,
        'models': ['gemma'],
        'status': 'live',
        'at': NOW - 1,
        'updatedAt': NOW - 5,
        'windows': {
            '300': {'start': NOW - 305, 'end': NOW - 5, 'seconds': 300, 'ratePerHour': rate}
        },
    }
    return pulse, session, raw


class FreshPaidTests(unittest.TestCase):
    def test_exact_session_full_warm_window_is_accepted(self):
        p, s, r = live()
        v = fresh_paid(p, s, r, 'gemma', NOW)
        self.assertTrue(v['fresh'])
        self.assertEqual(v['rate'], 0.113)

    def test_old_model_session_and_restarted_provider_are_rejected(self):
        for kind, key, value in [
            ('pulse', 'sessionId', 64),
            ('pulse', 'models', ['qwen']),
            ('session', 'providerStartedAt', NOW - 4000),
            ('session', 'status', 'ended'),
            ('raw', 'advertised_models', ['qwen']),
        ]:
            p, s, r = live()
            {'pulse': p, 'session': s, 'raw': r}[kind][key] = value
            with self.subTest(kind=kind, key=key):
                self.assertFalse(fresh_paid(p, s, r, 'gemma', NOW)['fresh'])

    def test_stale_feed_or_unready_model_is_not_a_recovery(self):
        for kind, key, value in [
            ('pulse', 'at', NOW - 16),
            ('pulse', 'updatedAt', NOW - 46),
            ('pulse', 'status', 'stale'),
            ('pulse', 'at', NOW + 1),
            ('session', 'performance', {'status': 'paused'}),
            ('raw', 'written_at', NOW - 16),
        ]:
            p, s, r = live()
            {'pulse': p, 'session': s, 'raw': r}[kind][key] = value
            with self.subTest(kind=kind, key=key):
                self.assertFalse(fresh_paid(p, s, r, 'gemma', NOW)['fresh'])

    def test_partial_warm_gap_future_source_and_bad_rates_are_rejected(self):
        for change in (
            {'seconds': 239},
            {'end': NOW - 61},
            {'end': NOW + 1},
            {'ratePerHour': float('nan')},
            {'ratePerHour': float('inf')},
            {'ratePerHour': float('-inf')},
            {'ratePerHour': True},
            {'seconds': -1},
            {'start': -1},
            {'end': -1},
            {'seconds': 301},
            {'start': NOW - 100},
        ):
            p, s, r = live()
            p['windows']['300'].update(change)
            with self.subTest(change=change):
                self.assertFalse(fresh_paid(p, s, r, 'gemma', NOW)['fresh'])

    def test_signed_fresh_rate_still_requires_fresh_matching_session_proof(self):
        for change in ('stale', 'session', 'cold', 'partial'):
            p, s, r = live(-0.02)
            if change == 'stale':
                p['updatedAt'] = NOW - 46
            if change == 'session':
                p['sessionId'] += 1
            if change == 'cold':
                s['performance']['status'] = 'paused'
            if change == 'partial':
                p['windows']['300']['seconds'] = 239
            paid = fresh_paid(p, s, r, 'gemma', NOW)
            with self.subTest(change=change):
                self.assertFalse(paid['fresh'])

    def test_missing_readings_are_unknown(self):
        self.assertFalse(fresh_paid(None, None, None, 'gemma', NOW)['fresh'])

    def test_pair_paid_proof_requires_the_exact_ready_pair(self):
        p, s, r = live(0.25)
        p['models'] = ['b', 'a']
        s['models'] = ['a', 'b']
        r['advertised_models'] = ['b', 'a']
        pair = selection_key(['a', 'b'])
        self.assertTrue(fresh_paid(p, s, r, pair, NOW)['fresh'])
        p['models'] = ['a']
        self.assertFalse(fresh_paid(p, s, r, pair, NOW)['fresh'])


if __name__ == '__main__':
    unittest.main()
