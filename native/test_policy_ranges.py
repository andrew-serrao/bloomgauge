"""Typed Manager controls: any on-step value within range, matching the UI's ranges."""

import unittest

from demand_optimizer import POLICY, RETIRED, policy


class PolicyRangeTests(unittest.TestCase):
    def test_on_step_values_inside_ranges_are_accepted(self):
        rules = policy(
            {
                'minRunMinutes': 45,
                'confirmationMinutes': 7,
                'memoryHeadroomGB': 1.5,
                'maxSwitchesPerDay': 30,
                'maxDowntimeMinutes': 35,
                'managerExcursions': 0,
            }
        )
        self.assertEqual(rules['minRunMinutes'], 45)
        self.assertEqual(rules['memoryHeadroomGB'], 1.5)

    def test_out_of_range_or_off_step_values_are_rejected(self):
        for rules in (
            {'memoryHeadroomGB': 0.5},
            {'maxSwitchesPerDay': 49},
            {'maxDowntimeMinutes': 37},
            {'minRunMinutes': 20},
            {'confirmationMinutes': 20, 'minRunMinutes': 15},
            {'managerExcursions': 2},
            {'managerStrategy': 0},
        ):
            with self.subTest(rules=rules), self.assertRaises(ValueError):
                policy(rules)

    def test_retired_controls_are_ignored_whatever_their_value(self):
        """Beta 58: demand following's controls (RETIRED) no longer exist; an older page may
        still send them, at any value."""
        for key in sorted(RETIRED):
            with self.subTest(key=key):
                self.assertEqual(policy({key: 12345}), POLICY)

    def test_defaults_are_inside_their_ranges(self):
        self.assertEqual(policy(dict(POLICY)), POLICY)


if __name__ == '__main__':
    unittest.main()
