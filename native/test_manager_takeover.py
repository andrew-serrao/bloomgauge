"""Manager takes over from any selection (Andrew, Oct 10: "Should just be able to switch back to
the manager and it takes over and changes what needs to be changed").

A selection the Manager can't hold (a Gemma pair, a Manual set of 3+) no longer disables the
Manager button: On sets the mode at once and the Manager sends ONE start of its takeover target
through its own restore path (work in flight, memory, budget), as your own step."""

import copy
import json
import unittest
import uuid
from unittest.mock import Mock, patch

import manager
from demand_optimizer import policy
from demand_targets import GEMMA
from model_combinations import selection_key
from model_readiness import session_key
from optimizer import launch_options
import test_manager
import test_optimizer as fixtures
import test_optimizer_control

OPTIONS = ['--local-endpoint', '--port', '8000']


class TakeoverTests(unittest.TestCase):
    setUp_fixture = fixtures.ControllerTests.setUp
    tearDown = fixtures.ControllerTests.tearDown
    provider_two = test_optimizer_control.ControlTests.provider
    request = test_optimizer_control.ControlTests.request
    enable = test_optimizer_control.ControlTests.enable
    at = test_manager.Harness.at
    events = test_manager.Harness.events

    def setUp(self):
        self.setUp_fixture()
        process = patch('manager.matching_process', return_value=True)
        process.start()
        self.addCleanup(process.stop)
        sizes = ((GEMMA, 15), ('a', 10), ('b', 12))
        self.o.local = [
            {'id': m, 'estimated_memory_gb': gb, 'size_bytes': 1000, 'template_render_ok': True}
            for m, gb in sizes
        ]
        self.o.runner.return_value.stdout = json.dumps({'models': self.o.local})
        self.o.catalog = [
            {'id': m, 'active': True, 'min_ram_gb': 24, **({'display_name': 'Gemma 4 26B'} if m == GEMMA else {})}
            for m, _ in sizes
        ]
        self.o.state.update(mode='observe', demandPolicy=policy(), models=[GEMMA, 'a', 'b'])
        self.o.state.pop('manager', None)
        self.o.tick_demand = Mock()
        self.o.command = Mock(side_effect=self.started)
        self.o.verify_started = Mock(side_effect=self.verified)
        self.o.perform_prewarm = Mock(return_value=True)
        self.serve([GEMMA, 'a'])
        self.provider_status = 'running'
        self.o.provider_control.inspect = Mock(side_effect=self.provider)
        self.control = self.o.automatic_control

    def serve(self, models, warm=True):
        """Darkbloom serves `models` (the launch agent names them) in the current session."""
        key = selection_key(models)
        if key:
            self.o.read_options = Mock(return_value=(key, OPTIONS, {}))
        else:  # the start picker's 3+ --model flags: read_options can't name them
            self.o.read_options = Mock(
                side_effect=ValueError('Select one or two distinct serving models.')
            )
        args = [str(self.o.binary), 'start']
        for m in models:
            args += ['--model', m]
        self.o.read_agent = Mock(return_value={'ProgramArguments': args + OPTIONS})
        self.o.state['expectedModel'] = key
        self.o.raw.update(advertised_models=list(models), warm_models=list(models) if warm else [])
        self.o.raw.pop('current_model', None)
        self.o.live['provider']['model'] = key
        self.o.read_state.return_value = copy.deepcopy(self.o.raw)
        self.o.warmup = {
            'session': session_key(self.o.raw),
            'model': key,
            'status': 'ready',
            'verifiedAt': self.now - 1,
        }

    def provider(self):
        if selection_key(self.o.raw['advertised_models']):
            return self.provider_two()
        model, options = launch_options(self.o.read_agent(), allow_auto=True, allow_many=True)
        return {
            'status': self.provider_status,
            'version': self.o.control_version(),
            'controlVersion': self.o.control_version(),
            'model': model,
            'options': options,
            'environment': {},
            'raw': copy.deepcopy(self.o.raw),
            'disabled': False,
        }

    def started(self, target, options, environment):
        """`darkbloom start --model target`: a new session serving the target, cold."""
        self.assertNotIn('--model', options)
        self.o.read_options = Mock(return_value=(target, OPTIONS, {}))
        self.o.raw.update(
            advertised_models=manager.members(target),
            warm_models=[],
            started_at=self.o.raw['written_at'] - 1,
            pid=self.o.raw['pid'] + 1,
            stats={'requests_served': 0, 'tokens_generated': 0},
        )

    def verified(self, target, *args, **kwargs):
        self.o.raw['warm_models'] = manager.members(target)
        return True

    def starts(self):
        return [c.args[0] for c in self.o.command.call_args_list]

    def turn_on(self, target):
        view = self.control.projection(self.now)
        automatic = view['automatic']
        self.assertTrue(automatic['canEnable'], automatic)
        self.assertNotIn('blocker', automatic)
        self.assertEqual(automatic['takeover']['target'], target)
        data = self.enable()
        self.control.tick()
        self.assertEqual(self.o.state['mode'], 'demand', self.control.operation)
        self.assertEqual(self.o.state['manager']['takeover']['target'], target)
        self.assertEqual(self.starts(), [])  # the start is the Manager's, on its tick
        return data

    def test_gemma_pair_manager_on_starts_gemma_alone_once(self):
        view = self.control.projection(self.now)
        self.assertEqual(view['automatic']['takeover']['detail'], 'Switching to Gemma 4 26B alone…')
        self.turn_on(GEMMA)
        self.assertEqual(self.o.state['manager']['home']['model'], GEMMA)
        self.assertGreaterEqual(self.o.state['modeChangedAt'], self.now - 5)
        summary = manager.control_summary(self.o.state, None, None, self.now)
        self.assertEqual(summary['takeover']['detail'], 'Switching to Gemma 4 26B alone…')
        for offset in (15, 30, 45, 60):
            self.at(offset)
        self.assertEqual(self.starts(), [GEMMA])
        self.assertEqual(self.o.state['mode'], 'demand')
        self.assertEqual(self.o.state['expectedModel'], GEMMA)
        self.assertEqual(self.o.state['manager']['home']['model'], GEMMA)
        self.assertNotIn('takeover', self.o.state['manager'])
        self.assertIn('The Manager took over: now serving', self.events('manager-notice')[-1])
        # Your own step in the restart budget, never a Guardian action.
        self.assertEqual(self.o.state['manager']['lastAction']['action'], 'takeover')

    def test_a_pair_the_manager_holds_stays_held_with_no_restart(self):
        self.serve(['a', 'b'])
        view = self.control.projection(self.now)
        self.assertTrue(view['automatic']['canEnable'], view['automatic'])
        self.assertNotIn('takeover', view['automatic'])
        self.enable()
        self.control.tick()
        self.assertEqual(self.o.state['mode'], 'demand')
        self.assertNotIn('takeover', self.o.state.get('manager') or {})
        for offset in (15, 30, 45):
            self.at(offset)
        self.assertEqual(self.starts(), [])
        self.assertEqual(self.o.state['expectedModel'], selection_key(['a', 'b']))

    def test_work_in_flight_waits_then_starts(self):
        self.turn_on(GEMMA)
        self.o.raw['inference_active'] = True
        for offset in (15, 30):
            self.at(offset)
        self.assertEqual(self.starts(), [])
        self.assertIn('Work is in flight', self.o.detail)
        self.assertIn('Switching to Gemma 4 26B alone…', self.o.detail)
        self.assertEqual(self.o.state['manager']['takeover']['target'], GEMMA)
        self.o.raw['inference_active'] = False
        for offset in (45, 60, 75):
            self.at(offset)
        self.assertEqual(self.starts(), [GEMMA])

    def test_a_failed_start_stays_in_manager_with_the_usual_recovery(self):
        self.o.verify_started = Mock(return_value=False)
        self.turn_on(GEMMA)
        self.at(15)
        self.assertEqual(self.starts(), [GEMMA])
        self.assertEqual(self.o.state['mode'], 'demand')
        m = self.o.state['manager']
        self.assertNotIn('takeover', m)  # one start: what follows is the watchdog's
        self.assertEqual(m['watchdog']['attempts'], 1)
        self.assertEqual(self.o.state['lastSwitchFailure']['model'], GEMMA)
        self.at(30)
        self.assertEqual(self.starts(), [GEMMA])  # no second takeover start

    def test_three_model_set_starts_the_target_once(self):
        self.serve([GEMMA, 'a', 'b'])
        self.o.state['manager'] = {'home': {'model': 'b', 'source': 'history', 'at': self.now}}
        self.turn_on('b')
        self.assertIsNone(self.o.state['expectedModel'])
        for offset in (15, 30, 45):
            self.at(offset)
        self.assertEqual(self.starts(), ['b'])
        self.assertEqual(self.o.state['expectedModel'], 'b')
        self.assertEqual(self.o.state['mode'], 'demand')

    def test_same_request_retried_sends_no_second_command(self):
        data = self.turn_on(GEMMA)
        self.control.action(data)
        self.control.tick()
        for offset in (15, 30, 45):
            self.at(offset)
        self.control.action(data)
        self.control.tick()
        self.at(60)
        self.assertEqual(self.starts(), [GEMMA])

    def test_manual_before_the_start_cancels_the_takeover(self):
        self.turn_on(GEMMA)
        self.control.projection(self.now)
        self.control.action(self.request(False))
        self.assertEqual(self.o.state['mode'], 'observe')
        self.assertNotIn('takeover', self.o.state.get('manager') or {})
        self.at(15)
        self.assertEqual(self.starts(), [])

    def test_a_pick_made_while_the_takeover_waits_is_not_started_over(self):
        """A takeover waiting on work in flight is over when what serves is no longer what
        served at On: a model you picked meanwhile (not one of the Manager's) keeps running."""
        self.o.state['models'] = [GEMMA, 'a']
        self.turn_on(GEMMA)  # the Gemma pair serves: the takeover to Gemma alone waits
        self.o.raw['inference_active'] = True
        for offset in (15, 30):
            self.at(offset)
        self.assertEqual(self.starts(), [])
        self.serve(['b'])  # your pick lands while it waits
        self.o.raw['inference_active'] = False
        self.o.state['manager']['home'] = manager.pin('b', self.now + 30)
        for offset in (45, 60, 75, 90):
            self.at(offset)
        self.assertEqual(self.starts(), [])  # not restarted into Gemma over the pick
        self.assertNotIn('takeover', self.o.state['manager'])
        self.assertEqual(self.o.state['manager']['home']['model'], 'b')  # your pick's home stays
        self.assertEqual(self.events('manager-notice'), [])  # not "could not switch in an hour"

    def test_a_pick_made_while_a_takeover_from_an_outside_model_waits_is_not_started_over(self):
        self.serve(['b'])
        self.o.state['models'] = [GEMMA, 'a']
        self.o.state['manager'] = {'home': manager.chosen_home('a', self.now)}
        self.turn_on('a')
        self.o.raw['inference_active'] = True
        for offset in (15, 30):
            self.at(offset)
        self.assertEqual(self.starts(), [])
        self.serve(['c'])  # another model outside the Manager's models
        self.o.raw['inference_active'] = False
        self.o.state['manager']['home'] = manager.pin('c', self.now + 30)
        for offset in (45, 60, 75, 90):
            self.at(offset)
        self.assertEqual(self.starts(), [])
        self.assertNotIn('takeover', self.o.state['manager'])

    def test_three_model_set_waits_on_work_in_flight_then_starts_the_target(self):
        """A set of 3+ has no selection key: waiting on work is not "what serves changed"."""
        self.serve([GEMMA, 'a', 'b'])
        self.o.state['manager'] = {'home': {'model': 'b', 'source': 'history', 'at': self.now}}
        self.turn_on('b')
        self.o.raw['inference_active'] = True
        for offset in (15, 30, 45):
            self.at(offset)
        self.assertEqual(self.starts(), [])
        self.assertEqual(self.o.state['manager']['takeover']['target'], 'b')
        self.o.raw['inference_active'] = False
        for offset in (60, 75, 90):
            self.at(offset)
        self.assertEqual(self.starts(), ['b'])

    def test_a_model_outside_the_pool_is_taken_over_with_the_home_once(self):
        """Andrew, Oct 15: a model tried with the Manager off (Ternary Bonsai, not one of its
        models) blocked On with "The serving model is not in the saved pool". Manager then Confirm
        takes over instead: its one start of the home, through the same restore path."""
        self.serve(['b'])
        self.o.state['models'] = [GEMMA, 'a']
        self.o.state['manager'] = {'home': manager.chosen_home('a', self.now)}
        view = self.control.projection(self.now)
        self.assertEqual(view['automatic']['takeover']['target'], 'a')
        self.turn_on('a')
        self.assertEqual(self.o.state['manager']['home']['source'], manager.CHOSEN_SOURCE)
        for offset in (15, 30, 45, 60):
            self.at(offset)
        self.assertEqual(self.starts(), ['a'])  # not dropped as "already held", not started twice
        self.assertEqual(self.o.state['mode'], 'demand')
        self.assertEqual(self.o.state['expectedModel'], 'a')
        self.assertNotIn('takeover', self.o.state['manager'])
        self.assertIn('The Manager took over: now serving', self.events('manager-notice')[-1])

    def test_a_model_outside_the_pool_with_no_home_goes_to_the_first_pool_model(self):
        self.serve(['b'])
        self.o.state['models'] = [GEMMA, 'a']
        self.turn_on(GEMMA)
        self.assertEqual(self.o.state['manager']['home']['model'], GEMMA)  # home from now
        for offset in (15, 30, 45, 60):
            self.at(offset)
        self.assertEqual(self.starts(), [GEMMA])

    def test_a_model_in_the_pool_is_held_not_taken_over(self):
        self.serve(['a'])
        self.o.state['models'] = [GEMMA, 'a']
        view = self.control.projection(self.now)
        self.assertTrue(view['automatic']['canEnable'], view['automatic'])
        self.assertNotIn('takeover', view['automatic'])
        self.enable()
        self.control.tick()
        for offset in (15, 30, 45):
            self.at(offset)
        self.assertEqual(self.starts(), [])
        self.assertEqual(self.o.state['expectedModel'], 'a')

    def test_a_model_outside_the_pool_with_nothing_to_take_over_with_still_says_so(self):
        # None of the Manager's models can run: the saved-pool blocker stays, said as before.
        self.serve(['b'])
        self.o.state['models'] = ['a']
        self.o.catalog = [c for c in self.o.catalog if c['id'] != 'a']
        self.o.local = [m for m in self.o.local if m['id'] != 'a']
        self.o.runner.return_value.stdout = json.dumps({'models': self.o.local})
        view = self.control.projection(self.now)
        self.assertFalse(view['automatic']['canEnable'])
        self.assertNotIn('takeover', view['automatic'])
        self.assertEqual(view['automatic']['blocker']['code'], 'saved-pool')
        with self.assertRaises(ValueError):
            self.enable()

    def test_no_takeover_target_keeps_the_button_disabled(self):
        # Nothing the Manager could hold is available: the old model-scope blocker stays.
        self.o.state['models'] = ['b']
        self.o.catalog = [c for c in self.o.catalog if c['id'] != 'b']
        self.o.local = [m for m in self.o.local if m['id'] != 'b']
        self.o.runner.return_value.stdout = json.dumps({'models': self.o.local})
        view = self.control.projection(self.now)
        self.assertFalse(view['automatic']['canEnable'])
        self.assertNotIn('takeover', view['automatic'])
        with self.assertRaises(ValueError):
            self.enable()


class TargetTests(unittest.TestCase):
    rows = [{'id': m, 'available': True} for m in (GEMMA, 'a', 'b')]

    def test_target_order_home_then_a_member_then_the_pool(self):
        pair = selection_key([GEMMA, 'a'])
        state = {'models': [GEMMA, 'a', 'b'], 'manager': {'home': {'model': 'b'}}}
        self.assertEqual(manager.takeover_target(state, pair, self.rows), 'b')
        state['manager']['home']['model'] = pair  # never a home it can't hold
        self.assertEqual(manager.takeover_target(state, pair, self.rows), GEMMA)
        state['models'] = ['a', 'b']  # Gemma isn't in the pool: the other member
        self.assertEqual(manager.takeover_target(state, pair, self.rows), 'a')
        state['models'] = ['b']
        self.assertEqual(manager.takeover_target(state, pair, self.rows), 'b')
        state['models'] = ['a', 'b']
        self.assertIsNone(manager.takeover_target(state, 'a', self.rows))  # it holds that
        many = [GEMMA, 'a', 'b']
        self.assertEqual(manager.takeover_target({'models': many}, None, self.rows, many), GEMMA)

    def test_a_model_outside_the_pool_is_taken_over_not_held(self):
        """A model you tried with the Manager off isn't one of its models (Oct 15, Bonsai)."""
        state = {'models': ['a', 'b'], 'manager': {'home': {'model': 'b'}}}
        self.assertIsNone(manager.takeover_target(state, 'a', self.rows))  # in the pool: held
        self.assertEqual(manager.takeover_target(state, GEMMA, self.rows), 'b')  # outside: home
        state['manager']['home']['model'] = GEMMA  # a home outside the pool is never the target
        self.assertEqual(manager.takeover_target(state, GEMMA, self.rows), 'a')
        pair = selection_key(['a', 'b'])
        self.assertIsNone(manager.takeover_target(state, pair, self.rows))  # both in the pool
        state['models'] = ['b']
        self.assertEqual(manager.takeover_target(state, pair, self.rows), 'b')  # half of it is not
        state['models'] = []  # no pool: nothing to leave
        self.assertIsNone(manager.takeover_target(state, GEMMA, self.rows))
        self.assertIsNone(manager.takeover_target({}, GEMMA, self.rows))

    def test_outside_pool_reads_the_saved_models(self):
        pair = selection_key(['a', 'b'])
        state = {'models': ['a', 'b']}
        self.assertFalse(manager.outside_pool(state, 'a'))
        self.assertFalse(manager.outside_pool(state, pair))
        self.assertTrue(manager.outside_pool(state, GEMMA))
        self.assertTrue(manager.outside_pool({'models': ['a']}, pair))
        # Nothing to leave: no selection, no pool, no state.
        self.assertFalse(manager.outside_pool(state, None))
        self.assertFalse(manager.outside_pool(state, ''))
        self.assertFalse(manager.outside_pool({'models': []}, 'a'))
        self.assertFalse(manager.outside_pool({}, 'a'))
        self.assertFalse(manager.outside_pool(None, 'a'))


if __name__ == '__main__':
    unittest.main()
