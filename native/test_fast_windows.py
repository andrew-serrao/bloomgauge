"""Real calendar-minute fixtures; no live services, writes, or provider commands."""

import unittest
from demand_optimizer import estimate

NOW = 1790096400.0


def evidence(missing=(), first_rate=None):
    end = NOW - 120
    rows = [{'at': NOW - 3600 + i * 60, 'seconds': 60, 'usd': 0.03 / 60} for i in range(58)]
    rows = [r for r in rows if r['at'] not in {end - offset for offset in missing}]
    if first_rate is not None:
        for r in rows:
            if r['at'] == end - 300:
                r['usd'] = first_rate / 60
    return {'minutes': rows, 'hours': len(rows) / 60, 'jobs': 100, 'days': 1}


class FastWindowTests(unittest.TestCase):
    def test_estimate_protects_recovered_pay_with_one_missing_minute(self):
        e = evidence((120,))
        for offset in (0, 1, 15, 30, 59):
            with self.subTest(offset=offset):
                self.assertAlmostEqual(
                    estimate(e, {}, {}, NOW + offset, NOW - 7200).get('recentGuardRate'), 0.03
                )



if __name__ == '__main__':
    unittest.main()
