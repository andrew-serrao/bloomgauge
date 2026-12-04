"""Capped exploration (explore.py, Oct 30): the Manager tries one unproven model a day for an
hour, comes back when it gets no job or loses the lead on its own pay, and keeps it otherwise."""

import unittest
from unittest.mock import Mock, patch

import bloom_events
import explore
import manager
import switch_rules
import test_manager as tm
from test_recommend_follow import follow_context, found

NOW = tm.NOW
START = int(NOW) // 60 * 60  # a whole minute, for rows written through the store


def rough(usd, tier='network', source='network'):
    return {'usdPerHour': usd, 'tier': tier, 'label': 'Rough', 'basis': {'source': source}}


def unproven(*pairs):
    return [{'model': m, 'usdPerHour': u, 'tier': 'network', 'label': 'Rough'} for m, u in pairs]


class PureTests(unittest.TestCase):
    def test_unproven_is_rough_or_list_without_real_pay(self):
        self.assertTrue(explore.unproven(rough(0.01)))
        self.assertTrue(explore.unproven(rough(0.01, 'class', 'list')))
        self.assertFalse(explore.unproven(rough(0.01, 'class', 'shared')))
        self.assertFalse(explore.unproven(rough(0.01, 'own', 'own')))
        self.assertFalse(explore.unproven({'tier': 'network'}))

    def test_candidates_best_first_and_only_usable(self):
        est = {'a': rough(0.05), 'b': rough(0.02), 'c': rough(0.09), 'd': rough(0.5)}
        got = explore.candidates(est, {'a', 'b', 'c'}, 'b', skip={'c'})
        self.assertEqual([c['model'] for c in got], ['a'])

    def test_propose_needs_the_lead_and_respects_the_daily_cap(self):
        f = {'model': 'b', 'unproven': unproven(('c', 0.03), ('new', 0.011))}
        p = explore.propose({}, f, 'b', 0.02, NOW)
        self.assertEqual((p['target'], p['kind'], p['maxMinutes']), ('c', 'explore', 65))
        self.assertIsNone(explore.propose({}, {'model': 'b', 'unproven': unproven(('c', 0.023))}, 'b', 0.02, NOW))
        m = {}
        explore.started(m, 'c', NOW)
        self.assertIsNone(explore.propose(m, f, 'b', 0.02, NOW + 3600))
        # a day later it may try again, but not the model it just tried
        p = explore.propose(m, {'model': 'b', 'unproven': unproven(('c', 0.05), ('new', 0.03))}, 'b', 0.02, NOW + 86400)
        self.assertEqual(p['target'], 'new')

    def test_no_trial_while_another_model_leads(self):
        # Recommended names another model (a move is pending): that move first, one at a time.
        f = {'model': 'gpt', 'unproven': unproven(('c', 0.05))}
        self.assertIsNone(explore.propose({}, f, 'b', 0.005, NOW))
        self.assertEqual(explore.propose({}, {**f, 'model': 'b'}, 'b', 0.005, NOW)['target'], 'c')

    def test_off_and_assignment(self):
        f = {'model': 'b', 'unproven': unproven(('c', 0.05), ('new', 0.03))}
        m = {}
        explore.set_on(m, False)
        self.assertIsNone(explore.propose(m, f, 'b', 0.02, NOW))
        explore.set_on(m, True)
        p = explore.propose(m, f, 'b', 0.02, NOW, {'model': 'new', 'until': NOW + 60})
        self.assertEqual(p['target'], 'new')
        self.assertTrue(p['evidence']['assigned'])
        p = explore.propose(m, f, 'b', 0.02, NOW, {'models': ['zzz', 'new'], 'until': NOW + 60})
        self.assertEqual(p['target'], 'new')
        self.assertEqual(explore.propose(m, f, 'b', 0.02, NOW, {'models': ['new'], 'until': NOW - 1})['target'], 'c')

    def test_end_check(self):
        x = {'target': 'c', 'startedAt': NOW}
        self.assertIsNone(explore.end_check(x, 0, None, NOW + 19 * 60))
        self.assertEqual(explore.end_check(x, 0, None, NOW + 20 * 60)[0], 'explore-no-work')
        self.assertIsNone(explore.end_check(x, None, None, NOW + 30 * 60))  # unknown jobs: no early end
        self.assertIsNone(explore.end_check(x, 3, None, NOW + 64 * 60))
        own = {'model': 'c', 'tier': 'own'}
        self.assertEqual(explore.end_check(x, 3, own, NOW + 65 * 60)[0], 'explore-kept')
        self.assertEqual(explore.end_check(x, 3, {'model': 'c', 'tier': 'network'}, NOW + 65 * 60)[0], 'explore-back')
        self.assertEqual(explore.end_check(x, 3, {'model': 'b', 'tier': 'own'}, NOW + 65 * 60)[0], 'explore-back')


class DecideTests(unittest.TestCase):
    def decide(self, current, recommended, m=None, extra=None):
        original = switch_rules.settings_of
        ctx = follow_context(current)
        ctx['rows']['c'] = tm.row('c')
        ctx['recommended'] = recommended
        ctx.update(extra or {})
        with patch.object(switch_rules, 'settings_of', lambda st: {**original(st), 'mode': 'off'}):
            state = {'mode': 'demand', 'demandPolicy': tm.policy(), 'manager': m or {}}
            return manager.decide(tm.base_view(), state, ctx, NOW)

    def test_running_recommended_starts_a_trial_of_an_unproven_model(self):
        f = {**found('b', 0.0204), 'unproven': unproven(('c', 0.05))}
        d = self.decide('b', f)
        self.assertEqual((d['target'], d['kind']), ('c', 'excursion'))
        self.assertEqual(d['manager']['proposal']['kind'], 'explore')
        self.assertTrue(d['reason'].startswith('Trying c for an hour'), d['reason'])

    def test_no_trial_without_a_lead_or_after_one_today(self):
        f = {**found('b', 0.0204), 'unproven': unproven(('c', 0.021))}
        self.assertIsNone(self.decide('b', f)['target'])
        f = {**found('b', 0.0204), 'unproven': unproven(('c', 0.05))}
        self.assertIsNone(self.decide('b', f, m={'explore': {'lastAt': NOW - 3600}})['target'])

    def trip(self, start):
        return {'excursion': {'target': 'c', 'from': 'b', 'startedAt': start, 'kind': 'explore',
                              'maxMinutes': 65, 'reason': 'test'}}

    def test_during_the_trial_it_stays_and_says_until_when(self):
        d = self.decide('c', found('c'), m=self.trip(NOW - 600), extra={'exploreJobs': 0})
        self.assertIsNone(d['target'])
        self.assertEqual(d['manager']['action'], 'excursion')
        self.assertIn('Back to b at', d['reason'])
        self.assertEqual(d['manager']['explore']['trial']['model'], 'c')

    def test_no_job_in_20_minutes_goes_back(self):
        d = self.decide('c', found('c'), m=self.trip(NOW - 21 * 60), extra={'exploreJobs': 0})
        self.assertEqual((d['target'], d['kind']), ('b', 'home'))
        self.assertEqual(d['manager']['excursionEnd']['code'], 'explore-no-work')

    def test_kept_on_its_own_pay_without_a_move(self):
        d = self.decide('c', found('c'), m=self.trip(NOW - 66 * 60), extra={'exploreJobs': 9})
        self.assertIsNone(d['target'])
        self.assertEqual(d['manager']['excursionEnd']['code'], 'explore-kept')
        self.assertTrue(d['reason'].startswith('Keeping c'), d['reason'])

    def test_back_when_it_loses_the_lead(self):
        d = self.decide('c', found('b'), m=self.trip(NOW - 66 * 60), extra={'exploreJobs': 9})
        self.assertEqual((d['target'], d['kind']), ('b', 'home'))
        self.assertEqual(d['manager']['excursionEnd']['code'], 'explore-back')


class EventTests(unittest.TestCase):
    def test_explore_events_are_known(self):
        with patch.object(bloom_events, '_record', Mock(return_value=True)) as rec:
            bloom_events.emit('explore.end', model='c', result='kept', minutes=65)
        rec.assert_called_once()
        self.assertIsNotNone(bloom_events._guard_event('explore.end', {'model': 'c', 'result': 'kept'}))
        self.assertIsNotNone(bloom_events._guard_event('explore.start', {'model': 'c', 'mine': 300}))


class JobsSinceTests(unittest.TestCase):
    """The trial's job count reads what the app really records (Nov 9: it read opt_minutes, which
    nothing writes, so every trial ended at 20 minutes as "no job")."""

    def control(self):
        from types import SimpleNamespace

        from history import History
        from optimizer_store import OptimizerStore

        h = History(':memory:')
        control = manager.ManagerControl.__new__(manager.ManagerControl)
        control.o = SimpleNamespace(h=h)
        return control, OptimizerStore(h)

    def test_jobs_recorded_by_the_store_are_counted(self):
        control, store = self.control()
        for at in range(START, START + 25 * 60, 15):
            store.sample('acct', 'dev', at, at + 15, 'c', 0.3, 50, True, True)
        jobs = control.jobs_since('acct', 'dev', 'c', START)
        self.assertAlmostEqual(jobs, 30, places=3)
        trip = {'kind': 'explore', 'target': 'c', 'startedAt': START}
        self.assertIsNone(explore.end_check(trip, jobs, None, START + 21 * 60))

    def test_no_job_is_zero_and_other_models_do_not_count(self):
        control, store = self.control()
        for at in range(START, START + 25 * 60, 15):
            store.sample('acct', 'dev', at, at + 15, 'c', 0, 0, True, True)
            store.sample('acct', 'other-mac', at, at + 15, 'c', 0.3, 50, True, True)
        self.assertEqual(control.jobs_since('acct', 'dev', 'c', START), 0)
        self.assertEqual(control.jobs_since('acct', 'dev', 'c', START + 3600), 0)


if __name__ == '__main__':
    unittest.main()
