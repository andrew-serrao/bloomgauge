"""The Autopilot earning-floor estimate: this Mac's paid work before joining, kept once."""

import subprocess
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import Mock, patch

import autopilot_floor as floor
from history import History
from optimizer_store import OptimizerStore

ACCOUNT, DEVICE, OTHER = 'acct', 'dev', 'other-dev'
JOINED_DAY = date(2026, 10, 10)


def noon(day):
    return datetime(day.year, day.month, day.day, 12).timestamp()


class Base(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        OptimizerStore(self.h)
        db = self.h.db
        db.execute("INSERT INTO opt_identity VALUES(?, 'p1')", (DEVICE,))
        db.execute("INSERT INTO opt_identity VALUES(?, 'p2')", (DEVICE,))  # an older key's id
        db.execute("INSERT INTO opt_identity VALUES(?, 'px')", (OTHER,))
        self.next_id = 0

    def credit(self, at, usd, model='gemma', provider='p1', account=ACCOUNT):
        self.next_id += 1
        self.h.db.execute(
            'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,0)',
            (account, self.next_id, provider, at, model, round(usd * 1e6)),
        )

    def cover(self, start, end):
        self.h.db.execute('INSERT INTO opt_coverage VALUES(?,?,?)', (ACCOUNT, start, end))


class PaidDaysTests(Base):
    def test_this_macs_paid_work_per_local_day_without_base_rewards(self):
        d1, d2 = date(2026, 10, 1), date(2026, 10, 2)
        self.credit(noon(d1), 0.50)
        self.credit(noon(d1) + 60, 0.25, provider='p2')  # the same Mac under an older key
        self.credit(noon(d1) + 120, 9.0, model='base_reward', provider='')
        self.credit(noon(d1) + 180, 7.0, provider='px')  # another Mac on the account
        self.credit(noon(d1) + 240, 3.0, account='someone-else')
        self.credit(floor.day_start(d2) + 1, 1.0)  # just after midnight: the next day
        self.cover(floor.day_start(d1) - 10, floor.day_start(d2 + timedelta(days=1)) + 10)
        usd, known = floor.paid_days(
            self.h.db, ACCOUNT, DEVICE, floor.day_start(d1), floor.day_start(d2) + 86400, 2e9
        )
        self.assertAlmostEqual(usd[d1], 0.75)
        self.assertAlmostEqual(usd[d2], 1.0)
        self.assertEqual(known, {d1, d2})

    def test_a_day_with_a_gap_in_credit_polls_is_not_known(self):
        d1 = date(2026, 10, 1)
        self.cover(floor.day_start(d1), noon(d1))
        self.cover(noon(d1) + 3600, floor.day_start(d1) + 86400)
        _, known = floor.paid_days(
            self.h.db, ACCOUNT, DEVICE, floor.day_start(d1), floor.day_start(d1) + 86400, 2e9
        )
        self.assertEqual(known, set())

    def test_overlapping_polls_join_and_today_counts_up_to_the_settlement_lag(self):
        d1 = date(2026, 10, 1)
        now = noon(d1)
        self.cover(floor.day_start(d1) - 5, noon(d1) - 6 * 3600)
        self.cover(noon(d1) - 7 * 3600, now - floor.SETTLEMENT_SECONDS)
        _, known = floor.paid_days(
            self.h.db, ACCOUNT, DEVICE, floor.day_start(d1), floor.day_start(d1) + 86400, now
        )
        self.assertEqual(known, {d1})


class BaselineTests(unittest.TestCase):
    def test_windows_average_known_days_counting_days_without_paid_work_as_zero(self):
        days = [JOINED_DAY - timedelta(days=k) for k in range(1, 31)]
        usd = {d: 2.0 for d in days[:7]}  # the last week paid $2 a day
        usd.update({d: 1.0 for d in days[7:14]})
        known = set(days)
        known.discard(days[20])
        windows = floor.baseline(usd, known, JOINED_DAY)
        self.assertEqual([w['days'] for w in windows], [7, 14, 30])
        self.assertAlmostEqual(windows[0]['usdPerDay'], 2.0)
        self.assertAlmostEqual(windows[1]['usdPerDay'], 1.5)
        # 29 known days: 14 paid $21 in all, 15 paid nothing (days off count as $0)
        self.assertEqual(windows[2]['daysWithData'], 29)
        self.assertAlmostEqual(windows[2]['usdPerDay'], 21 / 29)

    def test_a_window_needs_half_its_days_known(self):
        known = {JOINED_DAY - timedelta(days=k) for k in range(1, 8)}  # a week of history
        windows = floor.baseline({}, known, JOINED_DAY)
        self.assertEqual(windows[0]['usdPerDay'], 0.0)
        self.assertEqual(windows[1]['usdPerDay'], 0.0)  # 7 of 14
        self.assertIsNone(windows[2]['usdPerDay'])  # 7 of 30
        self.assertEqual(windows[2]['daysWithData'], 7)

    def test_the_joining_day_itself_is_never_in_the_baseline(self):
        usd = {JOINED_DAY: 100.0, JOINED_DAY - timedelta(days=1): 1.0}
        known = {JOINED_DAY, JOINED_DAY - timedelta(days=1)}
        known |= {JOINED_DAY - timedelta(days=k) for k in range(2, 8)}
        self.assertAlmostEqual(floor.baseline(usd, known, JOINED_DAY)[0]['usdPerDay'], 1 / 7)

    def test_floor_range_is_one_point_one_times_the_lowest_and_highest_window(self):
        windows = [
            {'days': 7, 'daysWithData': 7, 'usdPerDay': 1.5},
            {'days': 14, 'daysWithData': 14, 'usdPerDay': 1.8},
            {'days': 30, 'daysWithData': 10, 'usdPerDay': None},
        ]
        self.assertEqual(floor.FLOOR_MULTIPLIER, 1.1)
        r = floor.floor_range(windows)
        self.assertAlmostEqual(r['low'], 1.65)
        self.assertAlmostEqual(r['high'], 1.98)
        self.assertIsNone(floor.floor_range([{'days': 7, 'daysWithData': 0, 'usdPerDay': None}]))

    def test_small_mac_reads_the_longest_window_with_a_value(self):
        windows = [
            {'days': 7, 'daysWithData': 7, 'usdPerDay': 0.9},
            {'days': 14, 'daysWithData': 14, 'usdPerDay': 0.45},
            {'days': 30, 'daysWithData': 3, 'usdPerDay': None},
        ]
        self.assertTrue(floor.small_mac(windows))
        windows[1]['usdPerDay'] = 0.5
        self.assertFalse(floor.small_mac(windows))
        self.assertFalse(floor.small_mac([{'days': 7, 'daysWithData': 0, 'usdPerDay': None}]))


class SinceJoiningTests(unittest.TestCase):
    def test_complete_days_after_the_joining_day_and_today_so_far(self):
        joined = noon(JOINED_DAY)
        today = JOINED_DAY + timedelta(days=4)
        usd = {JOINED_DAY: 5.0, today: 0.4}
        usd.update({JOINED_DAY + timedelta(days=k): 1.0 + k for k in (1, 2, 3)})
        known = {JOINED_DAY + timedelta(days=k) for k in range(0, 5)} - {JOINED_DAY + timedelta(2)}
        s = floor.since_joining(usd, known, joined, noon(today))
        self.assertEqual(s['days'], 2)  # day 2 had a poll gap
        self.assertAlmostEqual(s['usdPerDay'], (2.0 + 4.0) / 2)
        self.assertAlmostEqual(s['todayUsd'], 0.4)

    def test_joined_today_has_nothing_yet(self):
        joined = noon(JOINED_DAY)
        s = floor.since_joining({JOINED_DAY: 1.0}, {JOINED_DAY}, joined, joined + 60)
        self.assertEqual(s, {'days': 0, 'usdPerDay': None, 'todayUsd': None})


class MacOSTests(unittest.TestCase):
    def test_macos_27_is_what_the_floor_was_announced_for(self):
        self.assertEqual(floor.macos_view('27.0'), {'version': '27.0', 'major': 27, 'meets': True})
        self.assertEqual(floor.macos_view('26.4.1')['meets'], False)
        self.assertEqual(floor.macos_view(None), {'version': None, 'major': None, 'meets': None})
        self.assertIsNone(floor.macos_major('27.x'))

    def test_sw_vers_first_then_platform(self):
        ok = Mock(return_value=Mock(returncode=0, stdout='27.0.1\n'))
        self.assertEqual(floor.macos_version(ok), '27.0.1')
        self.assertEqual(ok.call_args[0][0], ['/usr/bin/sw_vers', '-productVersion'])
        broken = Mock(side_effect=subprocess.TimeoutExpired('sw_vers', 5))
        with patch('platform.mac_ver', return_value=('26.4', ('', '', ''), 'arm64')):
            self.assertEqual(floor.macos_version(broken), '26.4')


class SnapshotTests(Base):
    def test_snapshot_keeps_the_windows_before_the_joining_day(self):
        start = JOINED_DAY - timedelta(days=30)
        self.cover(floor.day_start(start) - 60, noon(JOINED_DAY) + 3600)
        for k in range(1, 31):
            self.credit(noon(JOINED_DAY - timedelta(days=k)), 2.0 if k <= 7 else 1.0)
        self.credit(noon(JOINED_DAY) - 3600, 50.0)  # the joining morning: not before joining
        joined = noon(JOINED_DAY)
        snap = floor.snapshot(self.h.db, ACCOUNT, DEVICE, joined, joined + 5, True)
        self.assertEqual(snap['joinedAt'], joined)
        self.assertTrue(snap['exact'])
        values = [round(w['usdPerDay'], 4) for w in snap['windows']]
        self.assertEqual(values, [2.0, 1.5, round((14 + 23) / 30, 4)])
        self.assertAlmostEqual(snap['floor']['low'], 1.1 * (14 + 23) / 30)
        self.assertAlmostEqual(snap['floor']['high'], 2.2)
        self.assertFalse(snap['small'])

    def test_view_is_rounded_and_says_the_rules_are_not_out(self):
        snap = {
            'windows': [
                {'days': 7, 'daysWithData': 7, 'usdPerDay': 1.234567},
                {'days': 14, 'daysWithData': 3, 'usdPerDay': None},
            ],
            'floor': {'low': 1.3580237, 'high': 1.3580237},
        }
        v = floor.view(
            snap,
            {'days': 2, 'usdPerDay': 1.11111, 'todayUsd': None},
            0.91234,
            floor.macos_view('27.0'),
        )
        self.assertFalse(v['rulesPublished'])
        self.assertEqual(v['multiplier'], 1.1)
        self.assertEqual(v['baseline'][0]['usdPerDay'], 1.2346)
        self.assertIsNone(v['baseline'][1]['usdPerDay'])
        self.assertEqual(v['estimate'], {'low': 1.358, 'high': 1.358})
        self.assertEqual(v['sinceJoining'], {'days': 2, 'usdPerDay': 1.1111, 'todayUsd': None})
        self.assertEqual(v['readyShare'], 0.912)
        self.assertTrue(v['macos']['meets'])
        self.assertIsNone(floor.view({}, {'days': 0, 'usdPerDay': None, 'todayUsd': None}, None,
                                     floor.macos_view(None))['estimate'])  # fmt: skip


if __name__ == '__main__':
    unittest.main()


class DarkbloomProgramTests(Base):
    """Beta 58: the floor as Darkbloom computes it (BK Strategy Lab, d-inference 57fe69d)."""

    T = datetime(2026, 10, 10, 15, 30).timestamp()  # joined mid-afternoon (local)

    def week(self, usd_each=1.0, every=6 * 3600):
        """$1 every 6 h in [T - 168 h, T), after paid work earlier (not a new Mac)."""
        start = self.T - floor.WEEK_SECONDS
        self.credit(start - 3 * 86400, 0.5)
        at = start + 60
        while at < self.T:
            self.credit(at, usd_each)
            at += every
        return start

    def test_integer_floor_matches_darkbloom(self):
        self.assertEqual(floor.darkbloom_floor(7_000_000), 1_100_000)  # $7 a week -> $1.10 a day
        self.assertEqual(floor.darkbloom_floor(69), 10)  # 10.84 rounded down
        self.assertEqual(floor.darkbloom_floor(0), 0)
        for seven in (1, 70, 71, 123_456_789):
            self.assertEqual(floor.darkbloom_floor(seven), seven * 11 // 70)

    def test_exact_seconds_paid_work_only(self):
        start = self.week()  # 28 credits of $1 in [T - 168 h, T)
        self.cover(start - 86400, self.T + 3600)
        self.credit(start - 30, 9.0)  # just before the window: earlier history, not counted
        self.credit(self.T, 9.0)  # at T: not before joining
        self.credit(self.T - 100, 5.0, model='base_reward')  # base rewards never count
        self.credit(self.T - 100, 5.0, provider='px')  # another Mac's
        p = floor.program(self.h.db, ACCOUNT, DEVICE, self.T, self.T + 60)
        self.assertEqual(p['status'], 'ok')
        self.assertEqual(p['sevenDayMicro'], 28_000_000)
        self.assertEqual(p['dailyMicro'], 28_000_000 // 70 * 11)  # $4.40
        self.assertFalse(p['approximate'])
        self.assertEqual(p['coverage'], 1.0)
        self.assertEqual(p['endsAt'], datetime(2026, 11, 8, tzinfo=floor.timezone.utc).timestamp())

    def test_today_is_the_utc_day_after_joining(self):
        start = self.week()
        self.cover(start - 86400, self.T + 3 * 86400)
        now = self.T + 2 * 86400 + 600
        midnight = floor.utc_day_start(now)
        self.credit(midnight - 5, 3.0)  # yesterday (UTC)
        self.credit(midnight + 5, 1.5)
        self.credit(midnight + 10, 0.25, model='base_reward')
        p = floor.program(self.h.db, ACCOUNT, DEVICE, self.T, now)
        self.assertEqual(p['todayUtcMicro'], 1_500_000)
        self.assertEqual(p['dueTodayMicro'], 4_400_000 - 1_500_000)
        self.credit(midnight + 20, 9.0)
        self.assertEqual(floor.program(self.h.db, ACCOUNT, DEVICE, self.T, now)['dueTodayMicro'], 0)
        # Before joining, and on the joining UTC day (partial), there is no "today".
        for at in (self.T, self.T + 60, floor.utc_day_start(self.T) + 86400 - 1):
            p = floor.program(self.h.db, ACCOUNT, DEVICE, self.T, at)
            self.assertEqual((p['todayUtcMicro'], p['dueTodayMicro']), (None, None))
        first = floor.utc_day_start(self.T) + 86400  # the first full UTC day
        self.assertEqual(floor.program(self.h.db, ACCOUNT, DEVICE, self.T, first + 1)['todayUtcMicro'], 0)

    def test_gaps_are_approximate_and_a_thin_week_has_no_number(self):
        start = self.week()
        self.cover(start - 86400, start + 2 * 86400)
        self.cover(start + 3 * 86400, self.T)  # one day missing
        p = floor.program(self.h.db, ACCOUNT, DEVICE, self.T, self.T + 60)
        self.assertEqual(p['status'], 'ok')
        self.assertTrue(p['approximate'])
        self.assertAlmostEqual(p['coverage'], 6 / 7, places=3)
        h = Base('setUp')
        h.setUp()
        h.week = lambda: DarkbloomProgramTests.week(h)
        h.T = self.T
        s = h.week()
        h.cover(self.T - 2 * 86400, self.T)  # BloomGauge saw 2 of the 7 days
        p = floor.program(h.h.db, ACCOUNT, DEVICE, self.T, self.T + 60)
        self.assertEqual((p['status'], p['dailyMicro'], p['sevenDayMicro']), ('thin', None, None))

    def test_a_new_mac_gets_no_number(self):
        start = self.T - floor.WEEK_SECONDS
        self.cover(start - 7 * 86400, self.T)
        self.credit(start + 3 * 86400, 2.0)  # first paid work inside the week
        p = floor.program(self.h.db, ACCOUNT, DEVICE, self.T, self.T + 60)
        self.assertEqual((p['status'], p['dailyMicro']), ('new', None))
        # Never paid at all: also Darkbloom's peer figure, not ours.
        h = Base('setUp')
        h.setUp()
        h.cover(start - 7 * 86400, self.T)
        self.assertEqual(floor.program(h.h.db, ACCOUNT, DEVICE, self.T, self.T + 60)['status'], 'new')

    def test_over_after_nov_7_utc(self):
        self.week()
        self.cover(self.T - 8 * 86400, self.T)
        last = floor.PROGRAM_END - 1  # Nov 7, 23:59:59 UTC
        self.assertIsNotNone(floor.program(self.h.db, ACCOUNT, DEVICE, self.T, last))
        self.assertIsNone(floor.program(self.h.db, ACCOUNT, DEVICE, self.T, floor.PROGRAM_END))
        self.assertIsNone(floor.program(self.h.db, ACCOUNT, DEVICE, None, self.T))

    def test_view_carries_it(self):
        p = {'status': 'ok', 'dailyMicro': 1}
        v = floor.view({}, {'days': 0, 'usdPerDay': None, 'todayUsd': None}, None, floor.macos_view('27.0'), p)
        self.assertEqual(v['darkbloom'], p)
        v = floor.view({}, {'days': 0, 'usdPerDay': None, 'todayUsd': None}, None, floor.macos_view('27.0'))
        self.assertIsNone(v['darkbloom'])
