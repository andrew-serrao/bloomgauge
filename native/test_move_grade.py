"""Move grades (move_grade.py): which switches are kept, what each records, its grade on paid
figures, the move.grade event, and the Manager's hooks (log only)."""

import threading
import unittest
from unittest import mock

import advice
import manager
import move_grade

NOW = 1793000400.0
H = 3600
GEMMA = 'gemma-4-26b-qat-4bit'
QWEN9 = 'Qwen3.5-9B'
GPT = 'gpt-oss-20b'
DUE = NOW + advice.WINDOW + advice.SETTLE


def last(current=QWEN9):
    return {
        'currentModel': current,
        'model': GEMMA,
        'gainPercent': 100,
        'ranked': [
            {'model': GEMMA, 'usdPerHour': 0.04, 'tier': 'own', 'costUsd': 0.003},
            {'model': QWEN9, 'usdPerHour': 0.02, 'tier': 'class', 'costUsd': 0.0},
        ],
    }


def hours(n=3):
    h0 = int(NOW // H) * H
    return [h0 + i * H for i in range(n)]


class KindTests(unittest.TestCase):
    def test_only_the_managers_own_moves(self):
        self.assertEqual(move_grade.kind_of('recommend', {}), 'recommend')
        self.assertEqual(move_grade.kind_of('home', {}), 'back')
        self.assertEqual(move_grade.kind_of('excursion', {'kind': 'explore'}), 'explore')
        self.assertEqual(move_grade.kind_of('excursion', {'kind': 'rule'}), 'rule')
        self.assertEqual(move_grade.kind_of('excursion', {}), 'trip')
        self.assertEqual(move_grade.kind_of('excursion', {'kind': manager.TRIAL_KIND}), None)
        for k in ('stall-restart', 'manager-restore', 'restore', 'earnings', None):
            self.assertIsNone(move_grade.kind_of(k, {}))


class MoveTests(unittest.TestCase):
    def test_figures_from_recommendeds_last_look(self):
        rec = move_grade.move(QWEN9, GEMMA, 'recommend', last(), {}, NOW)
        self.assertEqual(rec['est'], [0.04, 0.02])
        self.assertEqual(rec['tiers'], ['own', 'class'])
        self.assertEqual(rec['costUsd'], 0.003)
        self.assertEqual(rec['gainPercent'], 100)
        self.assertEqual((rec['model'], rec['other'], rec['bucket']), (GEMMA, QWEN9, 'recommend'))

    def test_a_look_weighed_against_another_model_is_not_used(self):
        proposal = {'target': GEMMA, 'predictedUsdPerHour': 0.05,
                    'evidence': {'fromUsdPerHour': 0.01}}  # fmt: skip
        with mock.patch.object(move_grade.expected_source, 'move_cost', return_value=0.002) as mc:
            rec = move_grade.move(QWEN9, GEMMA, 'explore', last(current=GPT), proposal, NOW)
        mc.assert_called_once_with(GEMMA, 0.05, QWEN9, 0.01, {})
        self.assertEqual(rec['est'], [0.05, 0.01])
        self.assertEqual(rec['costUsd'], 0.002)

    def test_no_figures_still_keeps_the_move(self):
        rec = move_grade.move(QWEN9, GEMMA, 'back', None, None, NOW)
        self.assertEqual(rec['est'], [None, None])
        self.assertIsNone(rec['costUsd'])

    def test_not_a_move(self):
        self.assertIsNone(move_grade.move(GEMMA, GEMMA, 'recommend', last(), {}, NOW))
        self.assertIsNone(move_grade.move(None, GEMMA, 'recommend', last(), {}, NOW))
        self.assertIsNone(move_grade.move(QWEN9, GEMMA, None, last(), {}, NOW))
        self.assertIsNone(move_grade.move(QWEN9, GEMMA, 'restore', last(), {}, NOW))


def mins(model_rate, start, end, dark=0):
    """Paid minutes at `model_rate` USD an hour from `start` (after `dark` dark seconds) to `end`."""
    return [
        {'at': t, 'usd': model_rate / 60, 'seconds': 60}
        for t in range(int(start + dark), int(end), 60)
    ]


class GradeTests(unittest.TestCase):
    def book(self):
        b = move_grade.Book()
        b.record(move_grade.move(QWEN9, GEMMA, 'recommend', last(), {}, NOW))
        return b

    def test_paid_back_against_macs_like_yours(self):
        b = self.book()
        minutes = {GEMMA: mins(0.037, NOW, NOW + advice.WINDOW, dark=130)}
        peers = {QWEN9: {h: (0.0245, 3, 3.0) for h in hours()}}
        self.assertFalse(b.due(DUE - 1))
        b.grade(minutes, peers.get, DUE - 1)
        self.assertNotIn('grade', b.calls[0])
        self.assertTrue(b.due(DUE))
        b.grade(minutes, peers.get, DUE)
        g = b.calls[0]['grade']
        self.assertTrue(g['right'])
        self.assertEqual(g['source'], 'shared')
        moved = 0.037 * (advice.WINDOW - 130) / advice.WINDOW  # dark minutes pay nothing
        self.assertAlmostEqual(g['pay'][0], moved, places=3)
        self.assertAlmostEqual(g['netUsd'], (moved - 0.0245) * 2, places=3)
        self.assertFalse(b.due(DUE))

    def test_a_long_dark_switch_does_not_pay_back(self):
        b = self.book()
        minutes = {GEMMA: mins(0.03, NOW, NOW + advice.WINDOW, dark=40 * 60)}
        peers = {QWEN9: {h: (0.025, 3, 3.0) for h in hours()}}
        b.grade(minutes, peers.get, DUE)
        self.assertFalse(b.calls[0]['grade']['right'])

    def test_pay_after_going_back_counts(self):
        b = self.book()
        minutes = {
            GEMMA: mins(0.0, NOW, NOW + 1200),
            QWEN9: mins(0.03, NOW + 1300, NOW + advice.WINDOW),
        }
        peers = {QWEN9: {h: (0.03, 3, 3.0) for h in hours()}}
        b.grade(minutes, peers.get, DUE)
        g = b.calls[0]['grade']
        self.assertFalse(g['right'])
        self.assertAlmostEqual(g['pay'][0], 0.03 * (advice.WINDOW - 1300) / advice.WINDOW, places=3)

    def test_this_macs_ratio_scales_macs_like_yours(self):
        b = self.book()
        h = hours(1)[0] - H
        own = {QWEN9: {h: [0.02, 1.0]}}
        peers = {QWEN9: {**{x: (0.01, 3, 3.0) for x in hours()}, h: (0.01, 3, 3.0)}}
        b.grade({}, peers.get, DUE, own)
        g = b.calls[0]['grade']
        self.assertEqual(g['factor'], 2.0)
        self.assertAlmostEqual(g['pay'][1], 0.02)

    def test_without_shared_pay_its_own_rate_before_the_move(self):
        b = self.book()
        minutes = {
            QWEN9: mins(0.02, NOW - advice.WINDOW, NOW),
            GEMMA: mins(0.03, NOW, NOW + advice.WINDOW),
        }
        b.grade(minutes, {}.get, DUE)
        g = b.calls[0]['grade']
        self.assertEqual(g['source'], 'own-before')
        self.assertAlmostEqual(g['pay'][1], 0.02)
        self.assertTrue(g['right'])

    def test_no_figure_for_staying_waits_then_stays_ungraded(self):
        b = self.book()
        minutes = {GEMMA: mins(0.037, NOW, NOW + advice.WINDOW)}
        b.grade(minutes, {}.get, DUE)
        self.assertNotIn('grade', b.calls[0])
        b.grade(minutes, {}.get, NOW + advice.WINDOW + advice.GIVE_UP)
        self.assertEqual(b.calls[0]['grade'], {'none': QWEN9})

    def test_every_move_is_kept_and_old_ones_drop(self):
        b = move_grade.Book()
        for i in range(3):
            b.record(move_grade.move(QWEN9, GEMMA, 'recommend', last(), {}, NOW + i))
        self.assertEqual(len(b.calls), 3)
        b.record(move_grade.move(QWEN9, GEMMA, 'recommend', last(), {}, NOW + advice.KEEP + 5))
        self.assertEqual(len(b.calls), 1)


class EventTests(unittest.TestCase):
    def test_grade_event(self):
        c = {'at': NOW, 'kind': 'explore', 'model': GEMMA, 'other': QWEN9, 'costUsd': 0.003,
             'gainPercent': 40, 'grade': {'right': False, 'netUsd': -0.0042, 'pay': [0.01, 0.0121],
             'source': 'own-before', 'factor': 1.0}}  # fmt: skip
        with mock.patch.object(move_grade.bloom_events, 'emit') as emit:
            move_grade.note_grade(c, DUE)
        emit.assert_called_once()
        name, fields = emit.call_args[0][0], emit.call_args[1]
        self.assertEqual(name, 'move.grade')
        self.assertEqual(fields['result'], 'wrong')
        self.assertAlmostEqual(fields['net'], 42)
        self.assertAlmostEqual(fields['cost'], 30)
        self.assertEqual(fields['minutes'], 240)
        self.assertEqual((fields['gain'], fields['source']), (40, 'own-before'))

    def test_ungraded_event(self):
        c = {'at': NOW, 'kind': 'back', 'model': GEMMA, 'other': QWEN9, 'costUsd': None,
             'grade': {'none': QWEN9}}  # fmt: skip
        with mock.patch.object(move_grade.bloom_events, 'emit') as emit:
            move_grade.note_grade(c, DUE)
        fields = emit.call_args[1]
        self.assertEqual(fields['result'], 'none')
        self.assertNotIn('cost', fields)
        self.assertNotIn('mine', fields)


class FakeO:
    def __init__(self, moves=None):
        self.lock = threading.RLock()
        self.state = {'manager': {'moves': moves} if moves is not None else {},
                      'account': 'a', 'device': 'd'}  # fmt: skip
        self.saves = 0

    def save(self):
        self.saves += 1


class ManagerHookTests(unittest.TestCase):
    def control(self, o):
        c = manager.ManagerControl.__new__(manager.ManagerControl)
        c.o = o
        c.recommender = mock.Mock(last=last())
        return c

    def test_note_move_keeps_a_recommended_move(self):
        o = FakeO()
        c = self.control(o)
        m = o.state['manager']
        c.note_move(m, QWEN9, GEMMA, 'recommend', {}, NOW)
        c.note_move(m, GEMMA, GEMMA, 'stall-restart', {}, NOW + 60)
        c.note_move(m, GEMMA, QWEN9, 'manager-restore', {}, NOW + 120)
        self.assertEqual([r['model'] for r in m['moves']], [GEMMA])

    def test_note_move_never_raises(self):
        c = self.control(FakeO())
        with mock.patch.object(move_grade, 'move', side_effect=ValueError):
            c.note_move({}, QWEN9, GEMMA, 'recommend', {}, NOW)

    def test_grade_moves_grades_saves_and_logs_once(self):
        rec = move_grade.move(QWEN9, GEMMA, 'recommend', last(), {}, NOW)
        o = FakeO([rec])
        earned = {GEMMA: {'minutes': mins(0.037, NOW, NOW + advice.WINDOW)}}
        o.demand_auto = mock.Mock()
        o.demand_auto.evidence.return_value = (earned, None)
        c = self.control(o)
        peers = {QWEN9: {h: (0.0245, 3, 3.0) for h in hours()}}
        with mock.patch.object(manager.recommend, 'shared_hours', return_value=peers.get), \
                mock.patch.object(move_grade.bloom_events, 'emit') as emit:  # fmt: skip
            c.grade_moves(DUE - 1)  # not due: nothing read
            o.demand_auto.evidence.assert_not_called()
            c._moves_graded_at = -1e18
            c.grade_moves(DUE)
            c.grade_moves(DUE + 1)  # within EVERY_SECONDS
            c._moves_graded_at = -1e18
            c.grade_moves(DUE + move_grade.EVERY_SECONDS)  # graded already: nothing due
        o.demand_auto.evidence.assert_called_once_with('a', 'd', sorted([GEMMA, QWEN9]), DUE)
        self.assertTrue(o.state['manager']['moves'][0]['grade']['right'])
        self.assertEqual(o.saves, 1)
        self.assertEqual(emit.call_count, 1)


if __name__ == '__main__':
    unittest.main()
