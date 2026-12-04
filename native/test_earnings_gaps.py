"""The lifetime backfill (JMe, Oct 26): what a gap in the recording earned, from Darkbloom's lifetime total."""

import pathlib, tempfile, unittest
from datetime import datetime, timezone
from unittest.mock import Mock

from collector import Collector
from earnings_gaps import KEEP_LUMPS, KEEP_SECONDS, GapLumps, gap_opened, unrecorded_micro
from history import History

T = 1788847200
H = 3600


def credit(i, amount=100, at=T + 100, model='a'):
    return {
        'id': i,
        'amount_micro_usd': amount,
        'created_at': datetime.fromtimestamp(at, timezone.utc).isoformat(),
        'model': model,
        'provider_id': 'connection',
        'completion_tokens': 10,
    }


def feed(entries, lifetime, identity='account'):
    return {
        'account_id': identity,
        'available_balance_micro_usd': 1234567,
        'total_micro_usd': lifetime,
        'count': len(entries),
        'earnings': entries,
    }


class UnrecordedMoneyTests(unittest.TestCase):
    def test_what_the_total_grew_by_minus_what_was_recorded(self):
        # Last poll: 5,001,000. The Mac earned 6,000,000 unseen, and this poll lists 3,000.
        self.assertEqual(unrecorded_micro(5_001_000, 11_004_000, 3_000), 6_000_000)

    def test_nothing_earned_is_a_known_zero_not_unknown(self):
        self.assertEqual(unrecorded_micro(5_000_000, 5_003_000, 3_000), 0)

    def test_it_says_nothing_when_it_cannot_say(self):
        for args in (
            (None, 5, 0),  # no earlier total
            (5, None, 0),
            (5, 6, None),
            (float('nan'), 6, 0),
            (10, 5, 0),  # the total moved backwards
            (5, 10, 6),  # more recorded than the total grew by
            ('5', 10, 0),
        ):
            self.assertIsNone(unrecorded_micro(*args), args)

    def test_a_gap_opens_only_when_the_poll_starts_after_the_coverage_ended(self):
        self.assertTrue(gap_opened(100, 101))
        # An interval that ends at or after the poll's oldest credit overlaps it.
        self.assertFalse(gap_opened(100, 100))
        self.assertFalse(gap_opened(100, 50))
        # No earlier coverage, or no credits listed: nothing to compare.
        self.assertFalse(gap_opened(None, 101))
        self.assertFalse(gap_opened(100, None))


class GapLumpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.opened = []
        self.c = self.open()

    def open(self):
        c = Collector(self.root, self.root / 'history.db')
        c.sessions.probe = Mock(return_value=True)
        self.opened.append(c)
        return c

    def tearDown(self):
        for c in self.opened:
            try:
                c.close()
                c.history.close()
            except Exception:
                pass
        self.tmp.cleanup()

    def first_poll(self, c):
        """Ten credits of 100 micro-USD over ten minutes; the lifetime total is 5,000,000 + 1,000."""
        entries = [credit(i, 100, T + 60 * i) for i in range(1, 11)]
        c.accept_earnings(feed(entries, 5_001_000), T + 640)
        return entries

    def back_poll(self, c, lifetime, hours=17, listed=30):
        """The app is back `hours` later; its first poll reaches back 30 minutes."""
        back = T + 640 + hours * H
        entries = [credit(100 + i, 100, back - 1800 + 60 * i) for i in range(listed)]
        c.accept_earnings(feed(entries, lifetime), back + 20)
        return back, entries

    def test_a_17_hour_quit_keeps_the_money_earned_meanwhile_as_one_lump(self):
        c = self.c
        self.first_poll(c)
        self.assertEqual(c.gap_lumps.lumps('account'), [])  # the first poll opens no gap
        # 6,000,000 earned while the app was quit; the poll back lists 30 credits (3,000).
        back, _ = self.back_poll(c, 5_001_000 + 6_000_000 + 3_000)
        lumps = c.gap_lumps.lumps('account')
        self.assertEqual(
            lumps, [{'start': T + 620, 'end': back - 1800, 'micro': 6_000_000, 'at': back + 20}]
        )
        # The snapshot's gap carries it, for the Pulse and Earnings detail totals.
        c.collect(back + 20)
        m = c.snapshot['monitor']
        self.assertEqual(m['coverageIntervals'], [{'start': T + 620, 'end': back - 1800, 'usd': 6.0}])
        self.assertEqual(m['gaps'], 1)
        # The recorded hours are untouched: the lump is not spread over them.
        self.assertEqual(round(sum(h['usd'] for h in m['hours']) * 1e6), 100 * 40)

    def test_a_quit_during_which_nothing_was_earned_is_a_known_zero(self):
        c = self.c
        self.first_poll(c)
        back, _ = self.back_poll(c, 5_001_000 + 3_000)
        self.assertEqual([x['micro'] for x in c.gap_lumps.lumps('account')], [0])
        c.collect(back + 20)
        self.assertEqual(c.snapshot['monitor']['coverageIntervals'][0]['usd'], 0.0)

    def test_polls_that_overlap_leave_no_gap_and_so_no_lump(self):
        c = self.c
        self.first_poll(c)
        # A short restart: the next poll's list reaches back past the last poll's coverage, and
        # the total grew by exactly what it lists as new (2,000 here: 20 credits).
        entries = [credit(i, 100, T + 60 * i) for i in range(1, 31)]
        c.accept_earnings(feed(entries, 5_001_000 + 2_000), T + 2000)
        self.assertEqual(c.gap_lumps.lumps('account'), [])
        # Money in the total that the list never shows (a credit type it leaves out) is not
        # "earned while BloomGauge wasn't recording" when no gap opened.
        c.accept_earnings(feed(entries, 5_001_000 + 2_000 + 4_000_000), T + 2020)
        self.assertEqual(c.gap_lumps.lumps('account'), [])

    def test_the_lump_survives_a_restart_because_the_last_total_is_cached(self):
        self.first_poll(self.c)
        self.c.close()
        self.c.history.close()
        c = self.open()  # BloomGauge opened again after the quit
        self.assertAlmostEqual(c.earnings['lifetime'], 5.001)
        back, _ = self.back_poll(c, 5_001_000 + 6_000_000 + 3_000)
        self.assertEqual([x['micro'] for x in c.gap_lumps.lumps('account')], [6_000_000])
        c.collect(back + 20)
        self.assertEqual(c.snapshot['monitor']['coverageIntervals'][0]['usd'], 6.0)

    def test_no_earlier_total_or_another_account_means_no_lump(self):
        c = self.c
        # The very first poll on this account: nothing before it to compare with.
        self.back_poll(c, 9_000_000)
        self.assertEqual(c.gap_lumps.lumps('account'), [])
        # Another account's total is not this account's earlier total.
        self.first_poll(c)
        c.accept_earnings(feed([credit(900, 100, T + 90 * H)], 80_000_000, 'second-account'), T + 90 * H + 20)
        self.assertEqual(c.gap_lumps.lumps('second-account'), [])

    def test_a_total_that_disagrees_with_the_list_is_not_turned_into_a_lump(self):
        c = self.c
        self.first_poll(c)
        # The total grew by less than the 3,000 the poll lists: a credit was removed, or the two
        # are out of step. Nothing is claimed.
        self.back_poll(c, 5_001_000 + 1_000)
        self.assertEqual(c.gap_lumps.lumps('account'), [])

    def test_a_failure_in_the_lump_never_stops_the_earnings_intake(self):
        c = self.c
        self.first_poll(c)
        c.gap_lumps.add = Mock(side_effect=RuntimeError('boom'))
        back, _ = self.back_poll(c, 5_001_000 + 6_000_000 + 3_000)
        self.assertEqual(c.earnings['status'], 'ok')
        self.assertEqual(
            c.history.db.execute('SELECT COUNT(*) FROM credits').fetchone()[0], 40
        )

    def test_a_gap_is_matched_by_where_it_starts_and_ends(self):
        h = History(':memory:')
        gaps = GapLumps(h)
        gaps.add('a', 1000.0, 5000.0, 2_500_000, 6000.0)
        found = gaps.annotate('a', [{'start': 1000.4, 'end': 4999.6}, {'start': 7000, 'end': 8000}])
        self.assertEqual(found[0]['usd'], 2.5)
        self.assertNotIn('usd', found[1])
        self.assertNotIn('usd', gaps.annotate('b', [{'start': 1000, 'end': 5000}])[0])
        h.close()

    def test_old_lumps_go_and_the_same_gap_is_kept_once(self):
        h = History(':memory:')
        gaps = GapLumps(h)
        now = 400 * 86400
        gaps.add('a', 10.0, 20.0, 5, now - KEEP_SECONDS - 100)
        gaps.add('a', 30.0, now - KEEP_SECONDS - 1, 6, now)  # ended too long ago
        gaps.add('a', now - 5000.0, now - 4000.0, 7, now)
        gaps.add('a', now - 5000.0, now - 4000.0, 8, now)  # the same gap again
        self.assertEqual([x['micro'] for x in gaps.lumps('a')], [8])
        for i in range(KEEP_LUMPS + 20):
            gaps.add('a', now - 3000.0 + i, now - 2000.0 + i, 1, now)
        self.assertEqual(len(gaps.lumps('a')), KEEP_LUMPS)
        h.close()

    def test_a_malformed_saved_lump_is_ignored(self):
        h = History(':memory:')
        h.cache('gap-lumps:a', [{'start': 1, 'end': 2, 'micro': 3}, {'start': 'x'}, 5, {'start': 5, 'end': 4, 'micro': 1}, {'start': 1, 'end': 2, 'micro': -1}])
        self.assertEqual(GapLumps(h).lumps('a'), [{'start': 1, 'end': 2, 'micro': 3}])
        h.cache('gap-lumps:b', {'start': 1})
        self.assertEqual(GapLumps(h).lumps('b'), [])
        h.close()


if __name__ == '__main__':
    unittest.main()
