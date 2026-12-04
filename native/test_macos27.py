"""macOS 27 and base rewards (macos27.py): Guardian's verdict.outside read defensively, the switch,
and the menu bar's line (menubar_glance) with the switch on and off."""

import unittest

import macos27
import menubar_glance as mg

NOW = 1_791_400_000
BELOW = {'code': 'base-macos27', 'macOS': '26.5', 'since': NOW - 3600, 'words': 'W'}


def verdict(code, link=None, outside=BELOW, **fields):
    return {'code': code, 'reasons': [], 'minutes': 20, 'lastJobAt': None, 'link': link,
            'outside': outside, **fields}  # fmt: skip


class Macos27Tests(unittest.TestCase):
    def test_the_switch_is_off(self):
        self.assertIs(macos27.BASE_REWARD_NOTICE_27, False)
        self.assertIsNone(macos27.status_reason(verdict('earning')))

    def test_the_code_is_read_defensively(self):
        self.assertEqual(macos27.outside_code(verdict('earning')), 'base-macos27')
        self.assertEqual(macos27.outside_code(verdict('earning', outside={'reason': 'base-macos27'})),
                         'base-macos27')  # fmt: skip
        # The first of code, reason that names a base cause (lib/macos27.ts alike).
        self.assertEqual(
            macos27.outside_code(verdict('earning', outside={'code': 'outside', 'reason': 'base-macos27'})),
            'base-macos27',
        )
        self.assertEqual(
            macos27.outside_code(verdict('earning', outside={'code': 'base-app-attest', 'macOS': '27.1'})),
            'base-app-attest',
        )
        for odd in (None, 'base-macos27', [], {}, {'code': 'openrouter'}, {'reason': 'drought'},
                    {'code': 7}, {'code': 'BASE-MACOS27'}):  # fmt: skip
            self.assertIsNone(macos27.outside_code(verdict('earning', outside=odd)), odd)
        self.assertIsNone(macos27.outside_code(None))
        self.assertIsNone(macos27.outside_code('earning'))
        # A version of 27 or later contradicts 'base-macos27'; an unreadable one doesn't.
        for name, value in (('macOS', '27.0'), ('version', '28.1'), ('osMajor', 27), ('major', 27)):
            self.assertIsNone(
                macos27.outside_code(verdict('earning', outside={'code': 'base-macos27', name: value})),
                name,
            )
        for value in ('26.5', '15.7.1', 'Tahoe', None, True, 26.5):
            self.assertEqual(
                macos27.outside_code(verdict('earning', outside={'code': 'base-macos27', 'macOS': value})),
                'base-macos27',
                value,
            )
        self.assertEqual(macos27.major_of('26.5.1'), 26)
        self.assertEqual(macos27.major_of(27), 27)
        self.assertIsNone(macos27.major_of('27.x'))
        self.assertIsNone(macos27.major_of(False))

    def test_the_reason_words(self):
        self.assertEqual(macos27.status_reason(verdict('earning'), True), 'no base reward below macOS 27')
        self.assertEqual(
            macos27.status_reason(verdict('earning', outside={'code': 'base-app-attest'}), True),
            'no base reward',
        )
        self.assertIsNone(macos27.status_reason(verdict('earning', outside=None), True))
        self.assertIsNone(macos27.status_reason(verdict('earning'), False))


class MenuBarTests(unittest.TestCase):
    def test_off_the_menu_says_what_it_said(self):
        self.assertEqual(mg.from_verdict(verdict('earning'), True), ('earning', 'plain', 'Serving'))
        self.assertEqual(
            mg.from_verdict(verdict('not_eligible', 'unknown'), True),
            ('problem', 'problem', 'Not earning · not counted'),
        )

    def test_on_serving_or_idle_with_the_reason_never_the_problem_mark(self):
        self.assertEqual(
            mg.from_verdict(verdict('earning'), True, notices27=True),
            ('earning', 'plain', 'Serving · no base reward below macOS 27'),
        )
        for link in (None, 'unknown'):
            self.assertEqual(
                mg.from_verdict(verdict('not_eligible', link), True, notices27=True),
                ('idle', 'plain', 'Waiting for paid jobs · no base reward below macOS 27'),
                link,
            )
        # A Mac below 27 that Darkbloom never verified gets no work: still a problem.
        self.assertEqual(
            mg.from_verdict(verdict('not_eligible', 'trust'), True, notices27=True),
            ('problem', 'problem', 'Not earning · not verified'),
        )
        self.assertEqual(
            mg.from_verdict(verdict('not_eligible', 'trust', outside={'code': 'base-app-attest'}),
                            True, notices27=True),
            ('idle', 'plain', 'Waiting for paid jobs · no base reward'),
        )  # fmt: skip

    def test_on_a_real_local_break_or_a_stop_comes_first(self):
        self.assertEqual(
            mg.from_verdict(verdict('not_eligible', 'memory_pressure'), True, notices27=True),
            ('problem', 'problem', 'Not earning · memory full'),
        )
        self.assertEqual(
            mg.from_verdict(verdict('offline'), True, notices27=True),
            ('problem', 'problem', 'Not earning · not running'),
        )
        self.assertEqual(
            mg.from_verdict(dict(verdict('paused'), reasons=['user_stopped']), True, notices27=True),
            ('paused', 'paused', 'Stopped · by you'),
        )
        # Without Guardian's code nothing changes, whatever the switch.
        self.assertEqual(
            mg.from_verdict(verdict('earning', outside=None), True, notices27=True),
            ('earning', 'plain', 'Serving'),
        )

    def test_the_line_fits_the_menu(self):
        words = mg.from_verdict(verdict('earning'), True, notices27=True)[2]
        self.assertLessEqual(len(words), mg.TEXT_LIMIT)


if __name__ == '__main__':
    unittest.main()
