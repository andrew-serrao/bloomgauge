"""Manager usage (manager_usage.py): the way of running read from state, one row a minute, the
manager.choice event, the hourly minutes, manager.hold and the quiet flag on manager.decide."""

import tempfile
import threading
import types
import unittest
from unittest import mock

import activity_hours
import bloom_events
import manager
import manager_usage
import recommend
from history import History
from optimizer_store import OptimizerStore

NOW = 1_793_000_400.0  # on the hour
QWEN = 'Qwen3.5-9B'
GEMMA = 'gemma-4-26b-qat-4bit'


def state(mode='demand', home=None, recommended=None):
    m = {}
    if home is not None:
        m['home'] = home
    if recommended is not None:
        m['recommended'] = recommended
    return {'mode': mode, 'demandPolicy': {'enabled': True}, 'manager': m}


class ChoiceTests(unittest.TestCase):
    def test_four_ways(self):
        self.assertEqual(manager_usage.choice_of(state()), ('best', None))
        self.assertEqual(
            manager_usage.choice_of(state(home=manager.pin(QWEN, NOW))), ('pick', QWEN)
        )
        self.assertEqual(
            manager_usage.choice_of(state(home=manager.chosen_home(QWEN, NOW))), ('pick', QWEN)
        )
        self.assertEqual(manager_usage.choice_of(state(mode='observe')), ('manual', None))
        self.assertEqual(manager_usage.choice_of(state(), paused=True), ('paused', None))
        self.assertEqual(manager_usage.choice_of(None), ('manual', None))

    def test_a_home_followed_from_recommended_is_best(self):
        home = {'model': QWEN, 'source': recommend.SOURCE, 'at': NOW}
        self.assertEqual(manager_usage.choice_of(state(home=home)), ('best', None))

    def test_a_stale_chosen_home_is_best(self):
        s = state(
            home=manager.chosen_home(QWEN, NOW - 100),
            recommended={'on': True, 'at': NOW, 'by': 'user'},
        )
        self.assertEqual(manager_usage.choice_of(s), ('best', None))


class Store:
    def __init__(self, test):
        folder = tempfile.TemporaryDirectory()
        test.addCleanup(folder.cleanup)
        self.history = History(folder.name + '/h.db')
        self.store = OptimizerStore(self.history)


class NoteTests(unittest.TestCase):
    def setUp(self):
        self.s = Store(self)
        self.usage = manager_usage.ManagerUsage(self.s.store.h)

    def rows(self):
        with self.s.history.lock:
            return self.s.history.db.execute(
                'SELECT at,choice FROM manager_mode_minutes ORDER BY at'
            ).fetchall()

    def test_one_row_a_minute_and_an_event_on_change_only(self):
        with mock.patch.object(manager_usage.bloom_events, 'emit') as emit:
            self.usage.note(state(), False, NOW)
            self.usage.note(state(), False, NOW + 10)  # same minute: nothing new
            self.usage.note(state(home=manager.pin(QWEN, NOW)), False, NOW + 61)
            self.usage.note(state(home=manager.pin(GEMMA, NOW)), False, NOW + 125)
            self.usage.note(state(mode='observe'), False, NOW + 190)
        self.assertEqual(
            [tuple(r) for r in self.rows()],
            [(NOW, 'best'), (NOW + 60, 'pick'), (NOW + 120, 'pick'), (NOW + 180, 'manual')],
        )
        calls = [c.kwargs for c in emit.call_args_list]
        self.assertEqual([c['choice'] for c in calls], ['pick', 'pick', 'manual'])
        self.assertEqual([c['prior'] for c in calls], ['best', 'pick', 'pick'])
        self.assertEqual([c['model'] for c in calls], [QWEN, GEMMA, None])
        self.assertTrue(all(e.args == ('manager.choice',) for e in emit.call_args_list))

    def test_the_waiting_hint_is_its_why_and_stays_for_mode_change(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        bloom_events.reset(folder.name)
        self.addCleanup(bloom_events.reset)
        self.usage.note(state(), False, NOW)
        bloom_events.hint('user-off')
        with mock.patch.object(manager_usage.bloom_events, 'emit') as emit:
            self.usage.note(state(mode='observe'), False, NOW + 60)
        self.assertEqual(emit.call_args.kwargs['why'], 'user-off')
        self.assertEqual(bloom_events.peek_hint(), 'user-off')  # not taken

    def test_never_raises(self):
        broken = manager_usage.ManagerUsage(types.SimpleNamespace(lock=threading.Lock(), db=None))
        broken.note(state(), False, NOW)
        broken.note({'mode': object()}, False, float('nan'))

    def test_hour_minutes_go_in_the_snapshot(self):
        for i in range(20):
            self.usage.note(state(), False, NOW + i * 60)
        for i in range(20, 50):
            self.usage.note(state(mode='observe'), False, NOW + i * 60)
        for i in range(50, 55):
            self.usage.note(state(), True, NOW + i * 60)
        with self.s.history.lock:
            got = manager_usage.minutes(self.s.history.db, NOW, NOW + 3600)
        self.assertEqual(got, {'best': 20, 'manual': 30, 'paused': 5})
        # An hour with no rows has none (the snapshot writes nulls then).
        with self.s.history.lock:
            self.assertEqual(manager_usage.minutes(self.s.history.db, NOW - 3600, NOW), {})

    def test_snapshot_columns_last_and_sent(self):
        names = activity_hours.HOUR_FIELDS
        self.assertEqual(
            names[-4:], ('mgr_best_min', 'mgr_pick_min', 'mgr_manual_min', 'mgr_paused_min')
        )
        import activity_sharing

        for n in names[-4:]:
            self.assertIn(n, activity_sharing.HOUR_SENT)


class HoldTests(unittest.TestCase):
    def control(self):
        c = manager.ManagerControl.__new__(manager.ManagerControl)
        return c

    def test_target_home_and_pick_holds_are_logged(self):
        c = self.control()
        with mock.patch.object(manager.bloom_events, 'emit') as emit:
            m = {}
            c.hold_target(m, QWEN, NOW)  # an automatic target
            m = {'home': {'model': GEMMA, 'source': 'fit', 'at': NOW}}
            c.hold_target(m, GEMMA, NOW)  # the Manager's own model
            m = {'home': manager.pin(QWEN, NOW)}
            c.hold_target(m, QWEN, NOW)  # your pick
        holds = [c.kwargs for c in emit.call_args_list if c.args == ('manager.hold',)]
        self.assertEqual([h['kind'] for h in holds], ['target', 'home', 'pick'])
        self.assertEqual(holds[0]['minutes'], manager.BLOCK_SECONDS / 60)
        self.assertEqual(holds[2]['minutes'], 0)
        self.assertEqual([h['count'] for h in holds], [1, 1, 1])


class QuietTests(unittest.TestCase):
    def test_quiet_hour(self):
        own = lambda last: {'tier': 'own', 'basis': {'lastHour': last}}
        self.assertTrue(recommend.quiet_hour(own(0.0)))
        self.assertFalse(recommend.quiet_hour(own(0.02)))
        self.assertIsNone(recommend.quiet_hour(own(None)))
        self.assertIsNone(recommend.quiet_hour({'tier': 'class', 'basis': {'lastHour': 0.0}}))
        self.assertIsNone(recommend.quiet_hour(None))

    def test_decide_carries_quiet(self):
        manager._last_decision = None
        result = {'target': GEMMA, 'manager': {'action': 'move', 'evidence': {}}}
        with mock.patch.object(manager.bloom_events, 'emit') as emit:
            manager.note_decision(QWEN, result, {'model': GEMMA, 'quiet': True})
        decide = [c for c in emit.call_args_list if c.args == ('manager.decide',)][0]
        self.assertIs(decide.kwargs['quiet'], True)

    def test_quiet_is_written_yes(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        bloom_events.reset(folder.name)
        self.addCleanup(bloom_events.reset)
        bloom_events.emit('manager.decide', action='move', quiet=True)
        bloom_events.emit('manager.choice', choice='pick', prior='best', model=QWEN, why='pick')
        bloom_events.emit('manager.hold', model=QWEN, kind='target', minutes=1440, count=1)
        events = bloom_events.events_between(0, 2e9)
        fields = {name: f for _, name, f in events}
        self.assertEqual(fields['manager.decide'].get('quiet'), 'yes')
        self.assertEqual(fields['manager.choice'], {'choice': 'pick', 'prior': 'best', 'model': QWEN, 'why': 'pick'})
        self.assertEqual(fields['manager.hold'], {'model': QWEN, 'kind': 'target', 'minutes': 1440, 'count': 1})


if __name__ == '__main__':
    unittest.main()
