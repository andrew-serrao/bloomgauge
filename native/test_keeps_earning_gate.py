"""The keeps-earning gate judges what it should (test only, private).

keeps_earning_meters.py is read on made-up samples, bad actors the gate must fail included, and
the runner in keeps_earning_gate.py on throwaway scenarios, so none of this starts the fake
Darkbloom. The real scenarios are test_keeps_earning_replay.py; `pnpm gate` judges them.
"""

import contextlib
import inspect
import io
import json
import math
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import keeps_earning_gate as gate
import keeps_earning_meters as meters
import release_check
import test_guardian_replay as base
import test_keeps_earning_replay as replay

HERE = Path(__file__).resolve().parent
MINUTE = meters.MINUTE


def state(ready=False, up=True, closed=False, model=None):
    return {'ready': ready, 'up': up, 'closed': closed, 'model': model}


def serving(model='gemma'):
    return state(ready=True, model=model)


DRAINED = state(closed=True)  # up, refusing new work, not earning
LOADING = state()  # up, admitting work, not earning yet
DOWN = state(up=False)


def line(*parts):
    """Samples every SAMPLE_SECONDS from time 0; each part is (seconds, state)."""
    samples, at = [], 0
    for seconds, part in parts:
        for _ in range(seconds // meters.SAMPLE_SECONDS):
            samples.append(meters.Sample(at, **part))
            at += meters.SAMPLE_SECONDS
    return samples


def cmd(at, kind, model=None, force=False):
    return meters.Command(at, kind, model, force)


class ClosedAdmission(unittest.TestCase):
    def test_a_run_of_closed_samples_is_one_run(self):
        samples = line((60, serving()), (150, DRAINED), (60, serving()))
        self.assertEqual(meters.closed_runs(samples), [(60, 150)])

    def test_a_window_the_user_asked_for_is_theirs(self):
        samples = line((60, serving()), (150, DRAINED), (60, serving()))
        self.assertEqual(meters.closed_runs(samples, asked=[(60, 210)]), [])
        self.assertEqual(meters.closed_runs(samples, asked=[(60, 100)]), [(110, 100)])

    def test_a_provider_that_is_down_is_not_closed(self):
        samples = line((60, serving()), (120, DOWN), (60, serving()))
        self.assertEqual(meters.closed_runs(samples), [])

    def test_a_run_that_reaches_the_end_still_counts(self):
        samples = line((60, serving()), (130, DRAINED))
        self.assertEqual(meters.closed_runs(samples), [(60, 130)])


class Earning(unittest.TestCase):
    def test_back_counts_the_dark_run_after_the_fault(self):
        samples = line((100, serving()), (300, DOWN), (60, serving()))
        self.assertEqual(meters.back_after(samples, 100), 300)
        self.assertEqual(meters.back_after(samples, 250), 150)

    def test_a_mac_that_never_went_dark_after_the_fault_is_back_at_once(self):
        samples = line((60, DOWN), (120, serving()))
        self.assertEqual(meters.back_after(samples, 100), 0)

    def test_a_mac_still_dark_at_the_end_never_came_back(self):
        samples = line((100, serving()), (300, DOWN))
        self.assertEqual(meters.back_after(samples, 100), math.inf)

    def test_dark_seconds_add_up_and_can_be_windowed(self):
        samples = line((60, serving()), (90, DOWN), (30, serving()))
        self.assertEqual(meters.dark_seconds(samples), 90)
        self.assertEqual(meters.dark_seconds(samples, start=60, end=100), 40)

    def test_the_serving_model_changes_and_flips_back(self):
        quick = line((300, serving('gemma')), (300, serving('qwen')), (300, serving('gemma')))
        self.assertEqual(
            meters.served_changes(quick), [(300, 'gemma', 'qwen'), (600, 'qwen', 'gemma')]
        )
        self.assertEqual(meters.flip_backs(quick), [(600, 'qwen', 'gemma')])
        slow = line((300, serving('gemma')), (3000, serving('qwen')), (300, serving('gemma')))
        self.assertEqual(len(meters.served_changes(slow)), 2)
        self.assertEqual(meters.flip_backs(slow), [])

    def test_a_drain_in_between_is_not_a_change_of_model(self):
        samples = line((300, serving('gemma')), (120, DRAINED), (300, serving('gemma')))
        self.assertEqual(meters.served_changes(samples), [])


class Moves(unittest.TestCase):
    def moves(self, samples, commands, asked=()):
        return meters.model_moves(commands, samples, asked)

    def test_a_command_for_the_model_already_serving_is_no_move(self):
        samples = line((1200, serving('gemma')))
        self.assertEqual(self.moves(samples, [cmd(100, 'start', 'gemma')]), [])
        self.assertEqual(len(self.moves(samples, [cmd(100, 'switch', 'qwen')])), 1)

    def test_retries_of_a_move_that_has_not_landed_are_one_move(self):
        samples = line((1200, serving('gemma')))
        commands = [cmd(100, 'start', 'qwen'), cmd(400, 'start', 'qwen'), cmd(700, 'switch', 'qwen')]
        self.assertEqual(len(self.moves(samples, commands)), 1)

    def test_a_repeat_after_the_model_earned_is_a_new_move(self):
        samples = line((300, serving('gemma')), (300, serving('qwen')), (600, serving('gemma')))
        commands = [cmd(250, 'switch', 'qwen'), cmd(900, 'switch', 'qwen')]
        self.assertEqual(len(self.moves(samples, commands)), 2)

    def test_going_back_and_forth_is_a_move_each_time(self):
        samples = line(
            (300, serving('gemma')), (300, serving('qwen')),
            (300, serving('gemma')), (300, serving('qwen')),
        )
        commands = [cmd(250, 'switch', 'qwen'), cmd(550, 'switch', 'gemma'), cmd(850, 'switch', 'qwen')]
        self.assertEqual(len(self.moves(samples, commands)), 3)

    def test_the_users_own_window_holds_no_moves(self):
        samples = line((1200, serving('gemma')))
        self.assertEqual(self.moves(samples, [cmd(100, 'switch', 'qwen')], asked=[(50, 150)]), [])

    def test_stops_restarts_and_commands_naming_no_model_are_no_moves(self):
        samples = line((1200, serving('gemma')))
        commands = [cmd(100, 'stop'), cmd(200, 'restart'), cmd(300, 'start'), cmd(400, 'enable')]
        self.assertEqual(self.moves(samples, commands), [])

    def test_most_in_window(self):
        self.assertEqual(meters.most_in_window([0, 100, 200, 700], 600), 3)
        self.assertEqual(meters.most_in_window([5, 5, 5], 600), 3)
        self.assertEqual(meters.most_in_window([], 600), 0)


class Needless(unittest.TestCase):
    def needless(self, samples, commands, asked=()):
        return meters.needless_commands(samples, commands, meters.served_by(samples), asked)

    def test_a_restart_of_a_provider_that_is_serving_is_needless(self):
        samples = line((600, serving()))
        self.assertEqual(len(self.needless(samples, [cmd(100, 'restart'), cmd(200, 'stop')])), 2)

    def test_a_restart_of_a_drained_or_dead_provider_is_not(self):
        samples = line((100, serving()), (100, DRAINED), (100, DOWN), (100, serving()))
        self.assertEqual(self.needless(samples, [cmd(150, 'restart'), cmd(250, 'start')]), [])

    def test_a_move_to_another_model_is_a_move_a_reload_of_the_same_is_needless(self):
        samples = line((600, serving('gemma')))
        self.assertEqual(self.needless(samples, [cmd(100, 'switch', 'qwen')]), [])
        self.assertEqual(len(self.needless(samples, [cmd(100, 'switch', 'gemma')])), 1)

    def test_what_the_user_asked_for_is_not_needless(self):
        samples = line((600, serving()))
        self.assertEqual(self.needless(samples, [cmd(100, 'restart')], asked=[(90, 110)]), [])

    def test_enable_touches_no_process(self):
        samples = line((600, serving()))
        self.assertEqual(self.needless(samples, [cmd(100, 'enable')]), [])


class PassLine(unittest.TestCase):
    def judge(self, samples, commands, limits=None, **kwargs):
        return meters.verdict(meters.measure(samples, commands, **kwargs), limits)

    def test_a_provider_that_keeps_serving_passes(self):
        self.assertEqual(self.judge(line((3600, serving())), []), [])

    def test_a_clean_move_passes(self):
        samples = line(
            (600, serving('gemma')), (60, DRAINED), (60, LOADING), (600, serving('qwen'))
        )
        self.assertEqual(self.judge(samples, [cmd(600, 'switch', 'qwen')]), [])

    def test_two_moves_an_hour_pass_and_three_fail(self):
        samples = line((300, serving('gemma')), (300, serving('qwen')), (300, serving('gpt')))
        commands = [cmd(250, 'switch', 'qwen'), cmd(550, 'switch', 'gpt')]
        self.assertEqual(self.judge(samples, commands), [])
        flapping = line(
            (300, serving('gemma')), (300, serving('qwen')),
            (300, serving('gemma')), (300, serving('qwen')),
        )
        commands = [cmd(250, 'switch', 'qwen'), cmd(550, 'switch', 'gemma'), cmd(850, 'switch', 'qwen')]
        fails = self.judge(flapping, commands)
        self.assertEqual(len(fails), 2, fails)
        self.assertIn('3 model moves inside an hour (limit 2)', fails)
        self.assertTrue(any(text.startswith('moved back to') for text in fails), fails)

    def test_two_minutes_closed_pass_and_a_slow_drain_fails_unless_the_user_asked(self):
        quick = line((600, serving()), (120, DRAINED), (600, serving()))
        self.assertEqual(self.judge(quick, []), [])
        slow = line((600, serving()), (150, DRAINED), (600, serving()))
        fails = self.judge(slow, [])
        self.assertEqual(len(fails), 1, fails)
        self.assertIn('closed to new work for 2.5 min (limit 2 min)', fails[0])
        self.assertEqual(self.judge(slow, [], asked=[(600, 760)]), [])

    def test_a_provider_that_never_comes_back_fails(self):
        samples = line((60, serving()), (3600, DOWN))
        self.assertEqual(
            self.judge(samples, [], fault_at=60), ['never earned again (limit 10 min)']
        )

    def test_a_slow_comeback_fails_with_how_long_it_took(self):
        samples = line((60, serving()), (720, DOWN), (600, serving()))
        self.assertEqual(
            self.judge(samples, [], fault_at=60), ['took 12.0 min to earn again (limit 10 min)']
        )
        self.assertEqual(self.judge(samples, [], fault_at=60, limits={'back': 15 * MINUTE}), [])

    def test_the_clock_starts_when_an_outside_fault_clears(self):
        samples = line((60, serving()), (3000, DOWN), (60, serving()))
        self.assertEqual(self.judge(samples, [], fault_at=60, clear_at=3000), [])
        self.assertTrue(self.judge(samples, [], fault_at=60))

    def test_a_bad_actor_that_restarts_a_serving_provider_fails_twice_over(self):
        samples = line((1800, serving()))
        commands = [cmd(at, 'restart') for at in range(100, 700, 100)]
        fails = self.judge(samples, commands)
        self.assertTrue(any('provider commands inside 10 min' in text for text in fails), fails)
        self.assertTrue(any('sent to a provider that was serving' in text for text in fails), fails)

    def test_a_scenario_may_relax_or_cap_a_number(self):
        quick = line((600, serving()), (1200, DRAINED), (600, serving()))
        self.assertTrue(self.judge(quick, []))
        self.assertEqual(self.judge(quick, [], limits={'closed': 21 * MINUTE}), [])
        samples = line((60, serving()), (600, DOWN), (60, serving()))
        commands = [cmd(100, 'start'), cmd(200, 'start')]
        self.assertEqual(self.judge(samples, commands), [])
        self.assertEqual(
            self.judge(samples, commands, limits={'commands': 1}),
            ['2 provider commands (limit 1)'],
        )

    def test_a_forced_restart_is_reported_and_not_failed(self):
        samples = line((600, serving()), (1200, DRAINED), (120, LOADING), (600, serving()))
        measures = meters.measure(samples, [cmd(1800, 'restart', force=True)])
        self.assertEqual(len(measures['forced']), 1)
        self.assertEqual(meters.verdict(measures, {'closed': 21 * MINUTE}), [])

    def test_samples_before_since_are_set_up_and_are_not_judged(self):
        samples = line((600, serving('gemma')), (60, DRAINED), (540, LOADING))
        measures = meters.measure(samples, [cmd(700, 'start', 'gemma')], since=600)
        self.assertEqual(measures['moves'], 0)
        before = line((600, DRAINED), (600, serving('gemma')))
        self.assertEqual(meters.measure(before, [], since=600)['closed'], [])
        self.assertEqual(meters.measure(before, [])['longest_closed'], 600)


def result(name, dark=0.0, status='pass'):
    measures = meters.measure([], [])
    measures['dark_minutes'] = dark
    return {
        'id': name, 'name': name, 'fault': 'A made-up fault', 'status': status, 'fails': [],
        'measures': measures, 'text': '', 'seconds': 0.0, 'rerun_after': None, 'waits_for': None,
    }


class Baseline(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='keeps-earning-gate-test-')
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'baseline.json'

    def worse(self, before, now):
        found = gate.worse_than_baseline([result('a', now)], {'a': before})
        return [(item['id'], was, is_now) for item, was, is_now in found]

    def test_a_little_more_time_at_zero_is_within_the_allowance(self):
        self.assertEqual(self.worse(10.0, 10.9), [])
        self.assertEqual(self.worse(10.0, 11.1), [('a', 10.0, 11.1)])
        self.assertEqual(self.worse(100.0, 104.9), [])
        self.assertEqual(self.worse(100.0, 105.1), [('a', 100.0, 105.1)])
        self.assertEqual(self.worse(10.0, 2.0), [])

    def test_a_scenario_the_baseline_lacks_is_not_judged_against_it(self):
        self.assertEqual(gate.worse_than_baseline([result('new', 500.0)], {'a': 1.0}), [])

    def test_recording_then_reading_gives_back_the_minutes(self):
        red = gate.write_baseline(
            self.path, [result('a', 1.5), result('b', 20.0, 'fail'), result('c', 0.0)]
        )
        self.assertEqual(red, ['b'])
        self.assertEqual(gate.read_baseline(self.path), {'a': 1.5, 'b': 20.0, 'c': 0.0})
        data = json.loads(self.path.read_text())
        self.assertEqual(data['red_when_recorded'], ['b'])
        self.assertRegex(data['recorded'], r'^\d{4}-\d{2}-\d{2}$')

    def test_a_missing_or_unreadable_baseline_cannot_be_judged_against(self):
        with self.assertRaises(gate.GateError):
            gate.read_baseline(self.path)
        self.path.write_text('{ not json')
        with self.assertRaises(gate.GateError):
            gate.read_baseline(self.path)
        self.path.write_text(json.dumps({'about': 'no minutes'}))
        with self.assertRaises(gate.GateError):
            gate.read_baseline(self.path)
        self.path.write_text(json.dumps({'dark_minutes': {'a': 'soon'}}))
        with self.assertRaises(gate.GateError):
            gate.read_baseline(self.path)


def scenario(ns, name, body, fault='A made-up fault', waits=None):
    """A throwaway scenario: a TestCase whose one test runs body(test, ns)."""
    members = {'test_made_up': lambda self: body(self, ns)}
    if fault is not None:
        members['FAULT'] = fault
    cls = type(name, (unittest.TestCase,), members)
    if waits:
        cls.test_made_up.gate_waits_for = waits
    return cls('test_made_up')


def judges(fails=(), dark=0.0, name='Made up', forced=False, measures=None):
    """A body that records its judgment as GateReplay.judge does, and fails when the pass line
    is broken."""

    def body(test, ns):
        found = measures or meters.measure([], [cmd(10, 'restart', force=True)] if forced else [])
        found['dark_minutes'] = dark
        ns.RESULTS[test.id()] = {'name': name, 'measures': found, 'fails': list(fails)}
        if fails:
            test.fail('GUARDIAN: ' + '; '.join(fails))

    return body


def crashes(test, ns):
    raise RuntimeError('boom')


def judges_nothing(test, ns):
    pass


class Runner(unittest.TestCase):
    def setUp(self):
        self.ns = types.SimpleNamespace(RESULTS={})

    def run_one(self, body, **kwargs):
        return gate.run_scenario(self.ns, scenario(self.ns, 'Steady', body, **kwargs))

    def test_a_scenario_that_judges_and_passes(self):
        found = self.run_one(judges(dark=2.5, name='Steady run'))
        self.assertEqual(found['status'], 'pass')
        self.assertEqual(found['name'], 'Steady run')
        self.assertEqual(found['id'], 'Steady.test_made_up')
        self.assertEqual(found['fault'], 'A made-up fault')
        self.assertEqual(found['measures']['dark_minutes'], 2.5)
        self.assertEqual((found['fails'], found['text']), ([], ''))
        self.assertEqual((found['rerun_after'], found['waits_for']), (None, None))

    def test_a_broken_pass_line_is_a_fail_with_its_reasons_and_runs_once(self):
        calls = []

        def body(test, ns):
            calls.append(1)
            judges(fails=['too slow'])(test, ns)

        found = self.run_one(body)
        self.assertEqual(found['status'], 'fail')
        self.assertEqual(found['fails'], ['too slow'])
        self.assertTrue(found['text'].startswith('GUARDIAN: too slow'), found['text'])
        self.assertEqual(len(calls), 1)

    def test_a_crash_is_run_once_more_and_says_so(self):
        calls = []

        def body(test, ns):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError('boom')
            judges()(test, ns)

        found = self.run_one(body)
        self.assertEqual(found['status'], 'pass')
        self.assertEqual(found['rerun_after'], 'RuntimeError: boom')
        self.assertEqual(len(calls), 2)

    def test_two_crashes_are_an_error(self):
        found = self.run_one(crashes)
        self.assertEqual(found['status'], 'error')
        self.assertEqual(found['rerun_after'], 'RuntimeError: boom')
        self.assertIn('boom', found['text'])

    def test_a_scenario_that_never_judges_has_passed_nothing(self):
        found = self.run_one(judges_nothing)
        self.assertEqual(found['status'], 'error')
        self.assertIn('without judging', found['text'])

    def test_a_skipped_scenario_has_passed_nothing(self):
        found = self.run_one(lambda test, ns: test.skipTest('not today'))
        self.assertEqual(found['status'], 'error')

    def test_a_scenario_waiting_for_a_fix_names_it(self):
        found = self.run_one(judges(fails=['x']), waits=('PR #102', 'a move waits'))
        self.assertEqual(found['waits_for'], {'item': 'PR #102', 'reason': 'a move waits'})

    def test_the_fault_falls_back_to_the_class_name(self):
        test = scenario(self.ns, 'Plain', judges(), fault=None)
        self.assertEqual(gate.fault_of(test), 'Plain')

    def test_story_of_keeps_the_assertion_message_and_its_timeline(self):
        text = 'Traceback (most recent call last):\n  File "x", line 1\n'
        text += 'AssertionError: GUARDIAN: slow\n  + 0.2 min  resumed\n'
        self.assertEqual(gate.story_of(text), 'GUARDIAN: slow\n  + 0.2 min  resumed')
        self.assertEqual(gate.story_of('  plain  '), 'plain')

    def test_plain_makes_the_measures_safe_for_json(self):
        sample = meters.Sample(1, True, True, False, 'gemma')
        found = gate.plain({'back': math.inf, 'seen': (sample,), 'kept': 3})
        self.assertEqual(
            found,
            {'back': 'never', 'kept': 3, 'seen': [
                {'at': 1, 'ready': True, 'up': True, 'closed': False, 'model': 'gemma'}]},
        )
        json.dumps(found)


class Choosing(unittest.TestCase):
    def setUp(self):
        ns = types.SimpleNamespace(RESULTS={})
        self.tests = [
            scenario(ns, 'First', judges(), fault='Slow drains'),
            scenario(ns, 'Second', judges(), fault='Dead agents', waits=('PR #9', 'because')),
        ]

    def test_only_matches_the_name_or_the_fault_in_any_case(self):
        self.assertEqual(gate.choose(self.tests, None), self.tests)
        self.assertEqual(gate.choose(self.tests, ['first']), self.tests[:1])
        self.assertEqual(gate.choose(self.tests, ['DEAD']), self.tests[1:])
        self.assertEqual(gate.choose(self.tests, ['second', 'first']), self.tests)

    def test_nothing_matching_cannot_be_judged(self):
        with self.assertRaises(gate.GateError):
            gate.choose(self.tests, ['nothing like this'])

    def test_the_listing_names_what_a_red_scenario_waits_for(self):
        rows = gate.listing(self.tests).splitlines()
        self.assertIn('First.test_made_up', rows[0])
        self.assertNotIn('waits for', rows[0])
        self.assertIn('(waits for PR #9)', rows[1])


class Marks(unittest.TestCase):
    def test_a_scenario_marked_as_an_expected_failure_is_refused(self):
        class Marked(unittest.TestCase):
            @unittest.expectedFailure
            def test_red(self):
                self.fail('GUARDIAN: red')

        with self.assertRaises(gate.GateError):
            gate.refuse_marked([Marked('test_red')])

    def test_the_harness_mark_is_the_one_the_gate_looks_for(self):
        with mock.patch.dict(os.environ):
            os.environ.pop('GUARDIAN_STRICT', None)

            class Marked(unittest.TestCase):
                @base.known('PR #0', 'made up')
                def test_red(self):
                    self.fail('GUARDIAN: red')

        with self.assertRaises(gate.GateError):
            gate.refuse_marked([Marked('test_red')])

    def test_strict_mode_leaves_a_scenario_unmarked(self):
        with mock.patch.dict(os.environ, {'GUARDIAN_STRICT': '1'}):

            class Plain(unittest.TestCase):
                @base.known('PR #0', 'made up')
                def test_red(self):
                    self.fail('GUARDIAN: red')

        gate.refuse_marked([Plain('test_red')])


class Main(unittest.TestCase):
    def setUp(self):
        self.ns = types.SimpleNamespace(RESULTS={})
        directory = tempfile.TemporaryDirectory(prefix='keeps-earning-gate-test-')
        self.addCleanup(directory.cleanup)
        self.baseline = Path(directory.name) / 'baseline.json'

    def write_baseline(self, minutes):
        self.baseline.write_text(json.dumps({'dark_minutes': minutes}))

    def main(self, tests, *argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(gate, 'load', return_value=(self.ns, tests)):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = gate.main(list(argv) + ['--baseline', str(self.baseline)])
        return code, out.getvalue(), err.getvalue()

    def steady(self, **kwargs):
        return scenario(self.ns, 'Steady', judges(**kwargs))

    def test_every_scenario_passing_exits_zero(self):
        self.write_baseline({'Steady.test_made_up': 3.0})
        code, out, _ = self.main([self.steady(dark=3.0)])
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 1 runs pass. PASS: Darkbloom keeps earning in all 1 runs', out)

    def test_a_broken_pass_line_exits_one_and_says_where(self):
        self.write_baseline({})
        red = scenario(self.ns, 'Red', judges(fails=['too slow'], name='Slow one'),
                       waits=('PR #1', 'because'))
        code, out, _ = self.main([self.steady(), red])
        self.assertEqual(code, 1, out)
        self.assertIn('FAIL  Slow one', out)
        self.assertIn('too slow', out)
        self.assertIn('waits for PR #1: because', out)
        self.assertIn('the release is blocked', out)
        self.assertNotIn('| GUARDIAN', out)

    def test_story_prints_the_story_of_a_red_run(self):
        self.write_baseline({})
        code, out, _ = self.main([scenario(self.ns, 'Red', judges(fails=['too slow']))], '--story')
        self.assertEqual(code, 1)
        self.assertIn('| GUARDIAN: too slow', out)

    def test_more_minutes_at_zero_than_the_baseline_exits_one(self):
        self.write_baseline({'Steady.test_made_up': 10.0})
        code, out, _ = self.main([self.steady(dark=12.0)])
        self.assertEqual(code, 1, out)
        self.assertIn('WORSE Made up: 12.0 min at $0 (10.0 at the last release)', out)

    def test_a_little_more_is_within_the_allowance(self):
        self.write_baseline({'Steady.test_made_up': 10.0})
        code, out, _ = self.main([self.steady(dark=10.9)])
        self.assertEqual(code, 0, out)

    def test_a_run_that_crashes_twice_exits_two(self):
        self.write_baseline({})
        code, out, _ = self.main([scenario(self.ns, 'Broken', crashes)])
        self.assertEqual(code, 2, out)
        self.assertIn('NOT JUDGED', out)
        self.assertIn('rerun once after a harness error: RuntimeError: boom', out)

    def test_a_missing_baseline_exits_two(self):
        code, out, err = self.main([self.steady()])
        self.assertEqual((code, out), (2, ''))
        self.assertIn('record it with --record', err)

    def test_a_name_that_matches_nothing_exits_two(self):
        self.write_baseline({})
        code, _, err = self.main([self.steady()], '--only', 'nothing like this')
        self.assertEqual(code, 2)
        self.assertIn('no scenario matches', err)

    def test_only_runs_just_the_scenarios_it_names(self):
        self.write_baseline({})
        red = scenario(self.ns, 'Red', judges(fails=['too slow']))
        code, out, _ = self.main([red, self.steady()], '--only', 'steady')
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 1 runs pass', out)

    def test_a_cancelled_request_and_a_new_scenario_are_noted_not_failed(self):
        self.write_baseline({'Other.test_made_up': 1.0})
        code, out, _ = self.main([scenario(self.ns, 'Steady', judges(forced=True, name='Long one'))])
        self.assertEqual(code, 0, out)
        self.assertIn('Cancelled a running request (the automatic restart, Andrew Oct 21) in: Long one', out)
        self.assertIn('Not in the baseline yet (--record adds them): Long one', out)

    def test_record_writes_the_baseline_even_from_a_red_run(self):
        red = scenario(self.ns, 'Red', judges(fails=['too slow'], dark=7.5))
        code, out, _ = self.main([self.steady(dark=3.0), red], '--record')
        self.assertEqual(code, 0, out)
        data = json.loads(self.baseline.read_text())
        self.assertEqual(data['dark_minutes'], {'Steady.test_made_up': 3.0, 'Red.test_made_up': 7.5})
        self.assertEqual(data['red_when_recorded'], ['Red.test_made_up'])
        self.assertIn('recorded baseline.json (1 red runs', out)

    def test_record_needs_the_whole_run_and_a_run_that_did_not_crash(self):
        code, _, err = self.main([self.steady()], '--record', '--only', 'steady')
        self.assertEqual(code, 2)
        self.assertIn('--record needs the whole run', err)
        code, _, err = self.main([scenario(self.ns, 'Broken', crashes)], '--record')
        self.assertEqual(code, 2)
        self.assertIn('not recorded', err)
        self.assertFalse(self.baseline.exists())

    def test_list_needs_no_baseline(self):
        code, out, _ = self.main([self.steady()], '--list')
        self.assertEqual(code, 0)
        self.assertIn('Steady.test_made_up', out)

    def test_json_holds_the_scorecard_and_a_provider_that_never_came_back(self):
        self.write_baseline({})
        dead = meters.measure(line((60, serving()), (600, DOWN)), [], fault_at=60)
        path = self.baseline.parent / 'card.json'
        code, _, _ = self.main(
            [scenario(self.ns, 'Dead', judges(fails=['never earned again'], measures=dead))],
            '--json', str(path),
        )
        self.assertEqual(code, 1)
        report = json.loads(path.read_text())
        self.assertEqual((report['passed'], report['exit']), (False, 1))
        self.assertEqual(report['scenarios'][0]['measures']['back'], 'never')
        self.assertEqual(report['scenarios'][0]['fails'], ['never earned again'])


class RealScenarios(unittest.TestCase):
    """The scenarios of test_keeps_earning_replay.py, read and not run."""

    def setUp(self):
        self.tests = list(gate.flat(unittest.defaultTestLoader.loadTestsFromModule(replay)))

    def test_ten_kinds_of_fault_each_named(self):
        self.assertTrue(self.tests)
        faults = {gate.fault_of(test) for test in self.tests}
        self.assertEqual(len(faults), 10, faults)
        self.assertTrue(all(hasattr(type(test), 'FAULT') for test in self.tests))

    def test_a_scenario_waiting_for_a_fix_says_which_and_why(self):
        for test in self.tests:
            waits = gate.waits_for(test)
            if waits:
                item, reason = waits
                self.assertTrue(item.strip() and reason.strip(), gate.short_id(test))

    def test_the_committed_baseline_names_every_scenario(self):
        minutes = gate.read_baseline(gate.BASELINE)
        missing = [gate.short_id(test) for test in self.tests if gate.short_id(test) not in minutes]
        self.assertEqual(missing, [], 'record again: python3 native/keeps_earning_gate.py --record')


class ReleaseCheck(unittest.TestCase):
    def test_the_release_check_runs_the_gate_after_the_python_tests_and_requires_it(self):
        main = inspect.getsource(release_check.main)
        step = main.index("'keeps-earning-gate'")
        self.assertLess(main.index("'python-tests'"), step)
        self.assertLess(step, main.index("checks.check('artifact-contents'"))
        self.assertIn("copied / 'keeps_earning_gate.py'", main)
        self.assertIn("'keeps-earning-gate',", inspect.getsource(release_check.finish))

    def test_the_gate_stays_out_of_the_app(self):
        listed = (HERE / 'bundle-resources.txt').read_text()
        for name in ('keeps_earning', 'test_keeps_earning'):
            self.assertNotIn(name, listed)


class CommandLine(unittest.TestCase):
    def test_the_gate_lists_every_scenario_the_way_the_release_check_starts_it(self):
        done = subprocess.run(
            [sys.executable, '-I', '-B', str(HERE / 'keeps_earning_gate.py'), '--list'],
            capture_output=True, text=True, timeout=300, cwd=tempfile.gettempdir(),
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        tests = list(gate.flat(unittest.defaultTestLoader.loadTestsFromModule(replay)))
        self.assertEqual(len(done.stdout.strip().splitlines()), len(tests))
        for fault in {gate.fault_of(test) for test in tests}:
            self.assertIn(fault, done.stdout)


if __name__ == '__main__':
    unittest.main()
