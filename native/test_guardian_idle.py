"""Keep my model loaded (Guardian G2, guardian_idle.py).

Darkbloom's idle policy through its own CLI (a fake `darkbloom idle` over a real provider.toml
in a temporary HOME, as IdleCommand.swift behaves), what BloomGauge remembers and puts back,
the guards it shares with every provider command, the one restart that applies the policy,
the recommendation and the control API. The last tests run the real Optimizer against
fake_darkbloom's simulated Mac on a virtual clock.
"""

import copy
import json
import pathlib
import subprocess
import tempfile
import threading
import unittest
import uuid
from unittest.mock import Mock, patch

import guardian_idle as gi
import manager
import model_combinations
import test_manager as tm
from fake_darkbloom import GEMMA, dump_toml, parse_toml, user_mac

WARNING = 'Warning: This Mac is running macOS 26.6.0. Upgrade to macOS 27 or later.\n'


def report(path, minutes, pinned):
    """IdlePolicyReport as `darkbloom idle status --json` prints it (0.9.11)."""
    return json.dumps(
        {
            'configPath': str(path),
            'idleTimeoutMins': minutes,
            'pinned': pinned,
            'policy': 'always_ready' if minutes == 0 else 'free_when_idle',
            'summary': 'always ready (models stay loaded)'
            if minutes == 0
            else 'free after %s idle (models reload on demand)' % gi.window(minutes),
        },
        indent=2,
    )


def strip_config(args):
    """The subcommand without `--config PATH`, and the path (or None)."""
    path = args[args.index('--config') + 1] if '--config' in args else None
    words = [
        a for i, a in enumerate(args) if a != '--config' and (i == 0 or args[i - 1] != '--config')
    ]
    return words, path


class IdleCli:
    """`darkbloom idle` over provider.toml in `home` (IdleCommand.swift): `status --json`,
    `keep-loaded`, `unload-after N` (1-10080). Everything else goes to `fallback`, which
    answers like a missing command (exit 1). `supported=False` is a CLI without `idle`."""

    def __init__(self, home, binary):
        self.home = pathlib.Path(home)
        self.binary = str(binary)
        self.fallback = Mock(
            side_effect=lambda argv, **k: subprocess.CompletedProcess(argv, 1, '', '')
        )
        self.calls = []
        self.supported = True
        self.fail_writes = False
        self.ignore_writes = False
        self.broken = None  # an exception every idle command raises

    def path(self, explicit):
        return pathlib.Path(explicit) if explicit else self.home / '.config/darkbloom/provider.toml'

    def table(self, path):
        return parse_toml(path.read_text()) if path.exists() else {}

    def __call__(self, argv, **kwargs):
        argv = [str(a) for a in argv]
        if argv[:2] != [self.binary, 'idle']:
            return self.fallback(argv, **kwargs)
        words, explicit = strip_config(argv[2:])
        self.calls.append(words)
        if self.broken:
            raise self.broken
        if not self.supported:
            if kwargs.get('check'):
                raise subprocess.CalledProcessError(
                    64, argv, stderr="Error: Unexpected argument 'idle'"
                )
            return subprocess.CompletedProcess(argv, 64, '', "Error: Unexpected argument 'idle'\n")
        path = self.path(explicit)
        table = self.table(path)
        backend = table.setdefault('backend', {})
        if words == ['status', '--json']:
            pinned = 'idle_timeout_mins' in backend
            minutes = backend.get('idle_timeout_mins', 60)
            return subprocess.CompletedProcess(argv, 0, report(path, minutes, pinned), WARNING)
        if words == ['keep-loaded'] or (words[:1] == ['unload-after'] and len(words) == 2):
            if self.fail_writes:
                raise subprocess.CalledProcessError(1, argv, stderr='Error: the config is locked')
            if not self.ignore_writes:
                backend['idle_timeout_mins'] = 0 if words == ['keep-loaded'] else int(words[1])
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(dump_toml(table))
            return subprocess.CompletedProcess(argv, 0, 'Memory when idle: saved\n', WARNING)
        raise subprocess.CalledProcessError(64, argv, stderr='Error: Unexpected argument')


class HelperTests(unittest.TestCase):
    def test_the_status_report_is_read_and_anything_else_is_refused(self):
        self.assertEqual(gi.parse_status(report('/p', 60, False)), {'minutes': 60, 'pinned': False})
        self.assertEqual(gi.parse_status(report('/p', 0, True)), {'minutes': 0, 'pinned': True})
        self.assertEqual(
            gi.parse_status('{"idleTimeoutMins": 45}'), {'minutes': 45, 'pinned': None}
        )
        for text in (
            '',
            None,
            'Memory when idle: free after 1 h idle',
            '[]',
            '{"idleTimeoutMins": -1}',
            '{"idleTimeoutMins": 10081}',
            '{"idleTimeoutMins": true}',
            '{"idleTimeoutMins": 60.5}',
            '{"idleTimeoutMins": "60"}',
        ):
            with self.subTest(text=text):
                self.assertIsNone(gi.parse_status(text))

    def test_windows_read_as_darkbloom_writes_them(self):
        self.assertEqual(
            [gi.window(m) for m in (5, 60, 90, 120)], ['5 min', '1 h', '1 h 30 min', '2 h']
        )
        self.assertEqual(gi.describe(0), 'keeps the model loaded')
        self.assertEqual(gi.describe(60), 'unloads the model after 1 h without requests')

    def test_config_and_legacy_flags_come_from_the_launch_agent(self):
        args = ['/bin/darkbloom', 'start', '--config', '/c.toml', '--idle-timeout', '30']
        self.assertEqual(gi.config_flags(args), ['--config', '/c.toml'])
        self.assertEqual(gi.config_flags(['start', '-c', '/d.toml']), ['--config', '/d.toml'])
        self.assertEqual(gi.config_flags(['start', '--model', 'a']), [])
        self.assertEqual(gi.legacy_minutes(args), 30)
        for bad in (['--idle-timeout', 'soon'], ['--idle-timeout', '-5'], ['--idle-timeout'], []):
            self.assertIsNone(gi.legacy_minutes(bad))

    def test_provider_toml_is_the_fallback_reading(self):
        with tempfile.TemporaryDirectory() as home:
            toml = pathlib.Path(home) / '.config/darkbloom/provider.toml'
            self.assertEqual(gi.read_toml(home, []), {'minutes': 60, 'pinned': False})  # no file
            toml.parent.mkdir(parents=True)
            for text, expected in (
                ('[backend]\nenabled_models = [ "a" ]\n', {'minutes': 60, 'pinned': False}),
                ('[backend]\nidle_timeout_mins = 30 # idle\n', {'minutes': 30, 'pinned': True}),
                ('[backend]\nidle_timeout_mins = 0\n', {'minutes': 0, 'pinned': True}),
                ('[provider]\nidle_timeout_mins = 5\n', {'minutes': 60, 'pinned': False}),
                ('[backend]\nidle_timeout_mins = "soon"\n', None),
                ('[backend]\nidle_timeout_mins = 99999\n', None),
            ):
                with self.subTest(text=text):
                    toml.write_text(text)
                    self.assertEqual(gi.read_toml(home, []), expected)
            # A legacy launch-agent flag counts only while provider.toml doesn't set the key.
            flag = ['start', '--idle-timeout', '20']
            self.assertEqual(gi.effective({'minutes': 60, 'pinned': False}, flag), 20)
            self.assertEqual(gi.effective({'minutes': 45, 'pinned': True}, flag), 45)
            self.assertEqual(gi.effective({'minutes': 60, 'pinned': None}, flag), 60)

    def test_the_cli_reading_feature_detects_older_darkbloom(self):
        with tempfile.TemporaryDirectory() as home:
            cli = IdleCli(home, '/bin/darkbloom')
            self.assertEqual(
                gi.read_cli(cli, '/bin/darkbloom', []), ({'minutes': 60, 'pinned': False}, True)
            )
            self.assertEqual(cli.calls, [['status', '--json']])
            cli.supported = False  # `darkbloom idle` is 0.9.0+ (#813)
            self.assertEqual(gi.read_cli(cli, '/bin/darkbloom', []), (None, False))
            cli.supported, cli.broken = True, subprocess.TimeoutExpired(['x'], 20)
            self.assertEqual(gi.read_cli(cli, '/bin/darkbloom', []), (None, None))  # try later
            cli.broken = OSError('no binary')
            self.assertEqual(gi.read_cli(cli, '/bin/darkbloom', []), (None, None))
            garbled = Mock(return_value=subprocess.CompletedProcess([], 0, 'Memory when idle', ''))
            self.assertEqual(gi.read_cli(garbled, '/bin/darkbloom', []), (None, False))
            self.assertEqual(garbled.call_args.kwargs['check'], False)
            self.assertEqual(garbled.call_args.kwargs['timeout'], gi.CLI_SECONDS)

    def test_writes_are_darkbloom_commands_on_the_launch_agents_config(self):
        runner = Mock()
        gi.write_cli(runner, '/bin/darkbloom', [], 0)
        gi.write_cli(runner, '/bin/darkbloom', ['start', '--config', '/c.toml'], 45)
        self.assertEqual(
            [c.args[0] for c in runner.call_args_list],
            [
                ['/bin/darkbloom', 'idle', 'keep-loaded'],
                ['/bin/darkbloom', 'idle', 'unload-after', '45', '--config', '/c.toml'],
            ],
        )
        self.assertTrue(all(c.kwargs['check'] for c in runner.call_args_list))
        runner.side_effect = subprocess.CalledProcessError(1, ['x'])
        with self.assertRaises(subprocess.CalledProcessError):
            gi.write_cli(runner, '/bin/darkbloom', [], 0)

    def test_resting_means_unloaded_and_settled(self):
        base = {
            'advertised_models': ['a'],
            'warm_models': [],
            'inference_active': False,
            'started_at': 100,
            'lifecycle': {'outcome': 'serving', 'remaining': 0},
            'capacity': {'gpu_memory_active_gb': 0.000005},  # Sep 29: bytes left after an unload
        }
        self.assertTrue(gi.resting(base))
        for change in (
            {'warm_models': ['a']},
            {'inference_active': True},
            {'inference_active': None},
            {'lifecycle': {'outcome': 'draining', 'remaining': 1}},
            {'lifecycle': {'outcome': 'drained', 'remaining': 0}},
            {'startup_preload_pending_models': ['a']},
            {'capacity': {'gpu_memory_active_gb': 9}},  # loading
            {'model_switch': {'outcome': 'switching'}},
            {'last_model_load_error': {'model': 'a', 'at': 150}},  # a failed load, not idle
            {'advertised_models': ['a', 'b', 'c']},
            {'advertised_models': []},
        ):
            with self.subTest(change=change):
                self.assertFalse(gi.resting({**base, **change}))
        self.assertTrue(gi.resting({**base, 'last_model_load_error': {'model': 'a', 'at': 50}}))
        self.assertTrue(gi.resting({**base, 'advertised_models': ['a', 'b'], 'warm_models': ['a']}))
        self.assertFalse(gi.resting(None))

    def test_process_start_and_version(self):
        raw = {'process_identity': {'start_time_micros': 1790688530181670}, 'started_at': 1}
        self.assertAlmostEqual(gi.process_start(raw), 1790688530.18167)
        self.assertEqual(gi.process_start({'started_at': 5.5}), 5.5)
        self.assertIsNone(gi.process_start({}))
        self.assertEqual(gi.version({'version': '0.9.11'}), (0, 9, 11))
        self.assertIsNone(gi.version({'version': 'dev'}))

    def test_saved_memory_is_repaired_field_by_field(self):
        memory = gi.load(
            {
                'enabled': 'yes',
                'previous': {'minutes': -3},
                'changedAt': 'now',
                'restartOutcome': 'exploded',
                'unloads': [3, 'x', 1, None, 2],
                'requests': [{'id': 'a', 'signature': 's'}, {'id': 1}],
                'result': {'status': 'done', 'detail': 5, 'at': 1},
            }
        )
        self.assertEqual(
            memory,
            {
                'enabled': False,
                'byDefault': False,
                'previous': None,
                'changedAt': None,
                'appliedAt': None,
                'restartAt': None,
                'restartOutcome': None,
                'unloads': [1, 2, 3],
                'dismissedAt': None,
                'requests': [{'id': 'a', 'signature': 's'}],
                'result': None,
            },
        )
        self.assertEqual(gi.load(None)['enabled'], False)
        # "On by default, not written yet" means nothing once the setting is off.
        self.assertTrue(gi.load({'enabled': True, 'byDefault': True})['byDefault'])
        self.assertFalse(gi.load({'enabled': False, 'byDefault': True})['byDefault'])
        self.assertFalse(gi.load({'enabled': True, 'byDefault': 1})['byDefault'])
        self.assertEqual(
            gi.load({'previous': {'minutes': 30, 'pinned': True}})['previous'],
            {'minutes': 30, 'pinned': True},
        )


class Harness(tm.Harness):
    """The real Optimizer (manager on, serving 'a') with the fake `darkbloom idle`."""

    def setUp(self):
        super().setUp()
        self.cli = IdleCli(self.o.home, self.o.binary)
        self.o.runner = self.cli
        self.keep = self.o.keep_loaded
        self.o.raw['version'] = '0.9.11'
        self.write('[backend]\nenabled_models = [ "a" ]\n')

    def write(self, text):
        path = self.o.home / '.config/darkbloom/provider.toml'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def backend(self):
        path = self.o.home / '.config/darkbloom/provider.toml'
        return parse_toml(path.read_text()).get('backend', {})

    def at(self, offset, **kwargs):
        with patch('guardian_idle.time.time', return_value=self.now + offset):
            return super().at(offset, **kwargs)

    def act(self, offset=0, request_id=None, **body):
        request = {'action': 'keep-loaded', 'requestId': request_id or str(uuid.uuid4()), **body}
        with patch('guardian_idle.time.time', return_value=self.now + offset):
            self.o.automatic_control.action(request, 'mac')
            if self.keep.applier:
                self.keep.applier.join(5)
        return self.view(offset)

    def view(self, offset=0):
        return self.keep.view(self.now + offset)

    def writes(self):
        return [c for c in self.cli.calls if c[:1] != ['status']]

    def unload(self):
        """Darkbloom's idle monitor unloaded the model (the session served before)."""
        self.o.raw.update(warm_models=[], capacity={'gpu_memory_active_gb': 0.000005})

    def new_process(self, offset):
        """A new provider process started (`darkbloom start`): it read provider.toml then."""
        self.o.raw.update(
            warm_models=['a'],
            started_at=self.now + offset,
            process_identity={'pid': 3, 'start_time_micros': int((self.now + offset) * 1e6)},
        )


class SettingTests(Harness):
    def test_off_by_default_with_the_reason_and_no_darkbloom_command(self):
        self.ticks(0, 900)
        view = self.view(900)
        self.assertFalse(view['enabled'])
        self.assertEqual(view['state'], 'off')
        self.assertEqual(view['reason'], gi.REASON)
        self.assertEqual(
            view['detail'],
            'Off. Darkbloom unloads the model after 1 h without requests, its default.',
        )
        self.assertEqual(
            view['policy'],
            {
                'minutes': 60,
                'chosen': False,
                'summary': 'Darkbloom unloads the model after 1 h without requests.',
            },
        )
        self.assertFalse(view['recommended'])
        self.assertTrue(view['canChange'])
        # Off, BloomGauge only reads provider.toml: no `darkbloom` command at all.
        self.assertEqual(self.cli.calls, [])
        self.assertEqual(self.restores(), [])

    def test_on_saves_always_ready_remembers_the_default_and_waits_for_an_unload(self):
        view = self.act(enabled=True)
        self.assertEqual(self.backend()['idle_timeout_mins'], 0)
        self.assertEqual(self.writes(), [['keep-loaded']])
        self.assertEqual(self.keep.memory['previous'], {'minutes': 60, 'pinned': False})
        self.assertEqual(self.keep.memory['changedAt'], self.now)
        self.assertEqual((view['state'], view['detail']), ('pending', gi.PENDING))
        self.assertIn(
            '“always ready” (before, it unloads the model after 1 h', self.events('keep-loaded')[0]
        )
        # The model is loaded and earning: nothing is restarted for the setting.
        self.ticks(15, 3000)
        self.assertEqual((self.restores(), self.loads()), ([], []))
        self.assertEqual(self.view(3000)['state'], 'pending')

    def test_off_puts_the_users_earlier_setting_back(self):
        self.write('[backend]\nenabled_models = [ "a" ]\nidle_timeout_mins = 30\n')
        self.at(0)
        self.assertEqual(
            self.view()['detail'],
            'Off. Darkbloom unloads the model after 30 min without requests, as set in Darkbloom.',
        )
        self.act(enabled=True)
        self.assertEqual(self.keep.memory['previous'], {'minutes': 30, 'pinned': True})
        self.assertEqual(self.backend()['idle_timeout_mins'], 0)
        view = self.act(60, enabled=False)
        self.assertEqual(self.backend()['idle_timeout_mins'], 30)
        self.assertEqual(self.writes(), [['keep-loaded'], ['unload-after', '30']])
        self.assertIsNone(self.keep.memory['previous'])
        self.assertIsNone(self.keep.memory['changedAt'])
        self.assertEqual(view['state'], 'off')
        self.assertIn(
            'earlier idle setting is back: it unloads the model after 30 min', view['detail']
        )
        self.assertIn('until then the model stays loaded', view['detail'])

    def test_off_after_darkbloom_s_default_writes_the_default_back(self):
        self.act(enabled=True)
        self.act(60, enabled=False)
        self.assertEqual(self.backend()['idle_timeout_mins'], 60)
        # 60 is Darkbloom's default, never the user's choice: the manager still reloads.
        self.assertFalse(manager.idle_unload_chosen(self.o.home, []))

    def test_a_change_made_in_darkbloom_is_kept_and_turns_the_setting_off(self):
        self.act(enabled=True)
        self.write('[backend]\nenabled_models = [ "a" ]\nidle_timeout_mins = 20\n')  # the user
        self.ticks(60, 60 + gi.READ_SECONDS, step=60)
        self.assertFalse(self.keep.memory['enabled'])
        self.assertIsNone(self.keep.memory['previous'])
        self.assertEqual(self.backend()['idle_timeout_mins'], 20)
        self.assertEqual(self.writes(), [['keep-loaded']])  # nothing written back
        view = self.view(60 + gi.READ_SECONDS)
        self.assertEqual(view['state'], 'off')
        self.assertIn(
            'changed outside BloomGauge: it now unloads the model after 20 min', view['detail']
        )
        self.assertIn('changed outside BloomGauge', self.events('keep-loaded')[-1])
        # Turning it off now writes nothing either.
        self.act(300, enabled=False)
        self.assertEqual(self.writes(), [['keep-loaded']])

    def test_a_reading_taken_while_bloomgauge_was_writing_is_not_the_users_change(self):
        """A routine reading can overlap BloomGauge's own write and see the old value; only a
        reading under the command lock (where BloomGauge writes) counts as the user's."""
        self.act(enabled=True)
        stale = {'minutes': 60, 'pinned': False, 'effective': 60, 'source': 'cli'}
        self.keep.policy = {**stale, 'at': self.now + 1}
        self.o.command_lock.acquire()  # a command is running: not even checked now
        self.at(15)
        self.assertTrue(self.keep.memory['enabled'])
        self.o.command_lock.release()
        self.keep.policy = {**stale, 'at': self.now + 20}
        self.at(30)
        self.assertTrue(self.keep.memory['enabled'])  # the locked reading says 0
        self.assertEqual(self.keep.policy['minutes'], 0)
        self.assertEqual(self.writes(), [['keep-loaded']])

    def test_a_restore_whose_reading_failed_is_finished_later(self):
        self.act(enabled=True)
        real = self.cli.__call__

        def flaky(argv, **kwargs):  # the restore's check reading gets no answer
            restored = self.writes() == [['keep-loaded'], ['unload-after', '60']]
            if argv[2:] == ['status', '--json'] and restored:
                raise subprocess.TimeoutExpired(argv, 20)
            return real(argv, **kwargs)

        self.o.runner = flaky
        view = self.act(30, enabled=False)
        self.assertEqual(view['state'], 'saving')
        self.o.runner = self.cli
        self.at(60)
        view = self.view(60)
        self.assertEqual(view['state'], 'off')
        self.assertIn('earlier idle setting is back', view['detail'])
        self.assertIsNone(self.keep.memory['previous'])
        self.assertEqual(self.writes(), [['keep-loaded'], ['unload-after', '60']])

    def test_off_after_a_change_in_darkbloom_leaves_it_alone(self):
        self.act(enabled=True)
        self.write('[backend]\nidle_timeout_mins = 45\n')
        view = self.act(30, enabled=False)
        self.assertEqual(self.backend()['idle_timeout_mins'], 45)
        self.assertEqual(self.writes(), [['keep-loaded']])
        self.assertIn('changed outside BloomGauge, so it stays as it is', view['detail'])

    def test_always_ready_set_in_darkbloom_is_left_as_it_is(self):
        self.write('[backend]\nidle_timeout_mins = 0\n')
        self.at(0)
        self.assertEqual(
            self.view()['detail'], 'Darkbloom already keeps the model loaded (its own setting).'
        )
        view = self.act(enabled=True)
        self.assertEqual((view['state'], self.writes()), ('on', []))
        self.assertIsNone(self.keep.memory['previous'])
        self.act(30, enabled=False)
        self.assertEqual((self.backend()['idle_timeout_mins'], self.writes()), (0, []))

    def test_a_legacy_launch_agent_flag_is_what_comes_back(self):
        self.keep.agent_args = lambda: ['/bin/darkbloom', 'start', '--idle-timeout', '20']
        self.act(enabled=True)
        self.assertEqual(self.keep.memory['previous'], {'minutes': 20, 'pinned': False})
        self.act(30, enabled=False)
        self.assertEqual(self.backend()['idle_timeout_mins'], 20)

    def test_the_launch_agents_config_file_is_the_one_changed(self):
        custom = self.o.home / 'custom.toml'
        custom.write_text('[backend]\nidle_timeout_mins = 15\n')
        self.keep.agent_args = lambda: ['/bin/darkbloom', 'start', '--config', str(custom)]
        self.act(enabled=True)
        self.assertEqual(parse_toml(custom.read_text())['backend']['idle_timeout_mins'], 0)
        self.assertNotIn('idle_timeout_mins', self.backend())

    def test_an_older_darkbloom_without_the_idle_command_is_told_to_update(self):
        self.cli.supported = False
        view = self.act(enabled=True)
        self.assertEqual((view['state'], view['detail']), ('error', gi.UNSUPPORTED))
        self.assertFalse(view['enabled'])  # it can't be on: the switch shows off
        self.assertNotIn('idle_timeout_mins', self.backend())
        self.assertIsNone(self.keep.memory['previous'])
        view = self.view(gi.RESULT_SECONDS + 1)
        self.assertEqual((view['state'], view['canChange']), ('unsupported', True))
        self.cli.supported = True  # Darkbloom updated: trying again works
        self.act(gi.RESULT_SECONDS + 2, enabled=True)
        self.assertEqual(self.backend()['idle_timeout_mins'], 0)

    def test_a_refused_or_ignored_write_changes_nothing(self):
        for flag in ('fail_writes', 'ignore_writes'):
            with self.subTest(flag=flag):
                setattr(self.cli, flag, True)
                view = self.act(enabled=True)
                self.assertEqual((view['state'], view['enabled']), ('error', False))
                self.assertIn('did not accept the change', view['detail'])
                self.assertNotIn('idle_timeout_mins', self.backend())
                self.assertIsNone(self.keep.memory['previous'])
                self.assertIsNone(self.keep.memory['changedAt'])
                setattr(self.cli, flag, False)

    def test_a_write_the_app_closed_during_is_recognised_as_its_own(self):
        """The previous value is saved before the write: after a crash in between, the next
        run confirms the write and can still put the earlier value back."""
        self.act(enabled=True)
        self.keep.memory['changedAt'] = None  # the write went through, the app closed
        self.keep.memory['result'] = {'status': 'waiting', 'detail': 'x', 'at': self.now}
        reopened = gi.KeepLoaded(self.o)
        reopened.memory = copy.deepcopy(self.keep.memory)
        self.o.keep_loaded = self.keep = reopened
        self.at(30)
        self.assertEqual(self.keep.memory['changedAt'], self.now + 30)
        self.act(60, enabled=False)
        self.assertEqual(self.backend()['idle_timeout_mins'], 60)

    def test_the_setting_and_what_to_restore_survive_reopening_bloomgauge(self):
        self.act(enabled=True)
        reopened = gi.KeepLoaded(self.o)
        for key in ('enabled', 'previous', 'changedAt', 'requests'):
            self.assertEqual(reopened.memory[key], self.keep.memory[key])


class GuardTests(Harness):
    """The write waits for anything that holds provider commands, then happens on its own."""

    def test_waits_for_a_switch_a_drain_a_load_an_update_or_another_command(self):
        guard = self.o.update_guard

        def update():
            guard.lease, guard.deadline = 'x', float('inf')

        cases = (
            (
                'switch',
                lambda: self.o.state.update(pending={'kind': 'demand', 'model': 'b'}),
                'model change',
            ),
            (
                'drain',
                lambda: self.o.raw.update(lifecycle={'outcome': 'draining', 'remaining': 1}),
                'finishing accepted work',
            ),
            (
                'load',
                lambda: self.o.raw.update(startup_preload_pending_models=['a']),
                'loading or switching',
            ),
            ('update', update, 'installing an update'),
            ('command', lambda: self.o.command_lock.acquire(), 'Another Darkbloom command'),
        )
        clear = {
            'switch': lambda: self.o.state.pop('pending', None),
            'drain': lambda: self.o.raw.update(lifecycle={'outcome': 'serving', 'remaining': 0}),
            'load': lambda: self.o.raw.pop('startup_preload_pending_models'),
            'update': lambda: setattr(self.o.update_guard, 'lease', None),
            'command': lambda: self.o.command_lock.release(),
        }
        offset = 0
        for name, hold, words in cases:
            with self.subTest(name=name):
                hold()
                view = self.act(offset, enabled=True)
                self.assertEqual(view['state'], 'saving')
                self.assertIn(words, view['detail'])
                self.assertEqual(self.writes(), [])
                clear[name]()
                offset += 30
                self.at(offset)
                self.assertEqual(self.backend().get('idle_timeout_mins'), 0)
                self.assertEqual(self.writes(), [['keep-loaded']])
                self.act(offset, enabled=False)
                self.cli.calls.clear()
                offset += 30

    def test_while_waiting_the_latest_choice_wins(self):
        self.o.state['pending'] = {'kind': 'demand', 'model': 'b'}
        self.act(enabled=True)
        self.act(1, enabled=False)
        self.o.state.pop('pending')
        self.at(30)
        self.assertEqual((self.writes(), self.view(30)['state']), ([], 'off'))


class RestartTests(Harness):
    """Darkbloom reads the policy at start: one restart, only while the model sits unloaded."""

    def turn_on(self):
        self.act(enabled=True)
        self.assertEqual(self.backend()['idle_timeout_mins'], 0)

    def test_one_restart_when_the_model_sits_unloaded_then_it_stays_loaded(self):
        self.turn_on()
        self.ticks(15, 3600)  # loaded and serving: no restart
        self.assertEqual(self.restores(), [])
        self.unload()  # Darkbloom's 60-minute default unloaded it
        self.at(3660)
        # The same launch settings and model, through `darkbloom start` like every restore.
        self.assertEqual(self.restores(), ['a'])
        self.assertEqual(
            self.o.command.call_args.args[1:], (['--local-endpoint', '--port', '8000'], {})
        )
        self.assertEqual(self.loads(), [])  # not the manager's reload through the endpoint
        self.assertNotIn('pending', self.o.state)
        self.assertEqual(self.keep.memory['restartOutcome'], 'sent')
        # BloomGauge's own command: the manager starts a provider it leaves stopped again.
        self.assertEqual(self.o.manager.last_command['target'], 'a')
        self.assertIn(
            'restarted Darkbloom so it keeps the model loaded', self.events('keep-loaded')[-1]
        )
        self.new_process(3700)
        self.at(3720)
        view = self.view(3720)
        self.assertEqual((view['state'], view['detail']), ('on', gi.ON))
        self.assertEqual(self.keep.memory['appliedAt'], self.now + 3720)
        self.assertEqual(
            self.events('keep-loaded')[-1], 'Darkbloom restarted and now keeps the model loaded.'
        )
        # Applied: a later unload (by anything else) is never met with another restart.
        self.unload()
        self.at(30000)
        self.assertEqual(self.restores(), ['a'])

    def test_never_over_a_model_list_you_saved_that_darkbloom_hasn_t_applied(self):
        """Review A4: the restart sends `--model a` (what Darkbloom serves now), which rewrites
        provider.toml's list. While that list names other models it waits."""
        self.turn_on()
        path = self.o.home / '.config/darkbloom/provider.toml'
        text = path.read_text()
        self.assertIn("enabled_models = [ 'a' ]", text)
        path.write_text(text.replace("enabled_models = [ 'a' ]", "enabled_models = [ 'a', 'b' ]"))
        self.unload()
        self.at(60)
        self.assertEqual(self.restores(), [])
        path.write_text(text)  # applied (or put back): the restart goes ahead
        self.at(120)
        self.assertEqual(self.restores(), ['a'])

    def every_download(self, *served):
        """provider.toml says `enabled_models = []` (every downloaded model, Darkbloom.swift:
        157-164) and Darkbloom serves `served`, the models downloaded on this Mac."""
        self.write('[backend]\nenabled_models = []\n')
        self.o.local = [{**self.o.local[0], 'id': m} for m in served]
        self.o.raw['advertised_models'] = list(served)
        self.o.read_options.return_value = (
            model_combinations.selection_key(list(served)),
            *self.o.read_options.return_value[1:],
        )
        self.o.read_state.side_effect = lambda: copy.deepcopy(self.o.raw)

    def plain_restarts(self):
        return [
            c.args[0][1:]
            for c in self.cli.fallback.call_args_list
            if c.args[0][1:2] == ['restart']
        ]

    def plain_restart_keeps(self, *served):
        self.every_download(*served)
        self.turn_on()
        path = self.o.home / '.config/darkbloom/provider.toml'
        before = path.read_bytes()
        self.assertEqual(manager.toml_models(self.o.home, []), [])
        self.unload()
        self.at(60)
        self.assertEqual(self.restores(), [])  # no `start --model`
        self.assertEqual(self.plain_restarts(), [['restart']])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.keep.memory['restartOutcome'], 'sent')
        self.assertNotIn('pending', self.o.state)
        self.assertIn(
            'restarted Darkbloom so it keeps the model loaded', self.events('keep-loaded')[-1]
        )

    def test_every_downloaded_model_gets_a_plain_restart_and_provider_toml_stays(self):
        """B52 (Oct 3): with `enabled_models = []` and two models downloaded, `start --model a
        --model b` would write enabled_models = ["a", "b"]: a model downloaded later would no
        longer be served. Keep my model loaded restarts with a plain `darkbloom restart`
        instead, and provider.toml stays byte for byte."""
        self.plain_restart_keeps('a', 'b')

    def test_every_downloaded_model_with_one_downloaded_too(self):
        self.plain_restart_keeps('a')

    def test_a_named_list_still_restarts_with_its_models(self):
        """Not every downloaded model (a named list): the restart names its model, as before."""
        self.turn_on()
        self.unload()
        self.at(60)
        self.assertEqual(self.restores(), ['a'])
        self.assertEqual(self.plain_restarts(), [])

    def test_a_restart_by_anyone_else_applies_it_too(self):
        self.turn_on()
        self.new_process(600)  # a switch, an update or the user restarted Darkbloom
        self.at(620)
        self.unload()
        self.at(5000)
        self.assertEqual(self.restores(), [])
        self.assertEqual(self.view(5000)['state'], 'on')

    def test_observe_mode_is_restarted_once_too(self):
        self.o.state['mode'] = 'observe'
        self.turn_on()
        self.unload()
        self.at(60)
        self.assertEqual(self.restores(), ['a'])

    def test_never_during_a_drain_verification_heat_outage_or_without_memory(self):
        self.turn_on()
        self.unload()
        health = Mock()
        unverified = {
            'authorization': {'path': 'none', 'reason': 'app_attest_qualification_required'}
        }
        manager_state = self.o.state['manager']
        legacy = {**self.o.state['demandPolicy'], 'managerStrategy': 0}
        cases = (
            ('an older Darkbloom (no preload at start)', {'raw': {'version': '0.9.9'}}),
            ('draining', {'raw': {'lifecycle': {'outcome': 'draining', 'remaining': 1}}}),
            ('drained', {'raw': {'lifecycle': {'outcome': 'drained', 'remaining': 0}}}),
            ('work in flight', {'raw': {'inference_active': True}}),
            (
                'Darkbloom verifying the Mac',
                {'raw': {'trust': {'status': 'online', 'trust_level': 'none', **unverified}}},
            ),
            ('untrusted', {'raw': {'trust': {'status': 'untrusted', 'trust_level': 'none'}}}),
            ('a failed load', {'raw': {'last_model_load_error': {'model': 'a', 'at': self.now}}}),
            ('hot', {'hardware': {'thermal': 'Serious'}}),
            ('little memory', {'hardware': {'memoryAvailableGB': 2}}),
            (
                'a Darkbloom outage',
                {'health': {'since': self.now, 'scope': 'network', 'key': None, 'dropPct': 60}},
            ),
            ('a legacy seven-day test', {'state': {'mode': 'week'}}),
            (
                'a manager excursion (its unload sends the manager home)',
                {'state': {'manager': {**manager_state, 'excursion': {'target': 'a'}}}},
            ),
            (
                'a manager recovery',
                {'state': {'manager': {**manager_state, 'recovery': {'failedTarget': 'b'}}}},
            ),
            ('the manager off in legacy demand mode', {'state': {'demandPolicy': legacy}}),
            ('launch agent disabled (a stop)', {'disabled': True}),
            ('a pending pick', {'state': {'requestedModel': 'b'}}),
        )
        offset = 60
        for name, change in cases:
            with self.subTest(name=name):
                raw, state = copy.deepcopy(self.o.raw), copy.deepcopy(self.o.state)
                hardware = copy.deepcopy(self.o.live['hardware'])
                self.o.raw.update(change.get('raw', {}))
                self.o.state.update(change.get('state', {}))
                self.o.live['hardware'].update(change.get('hardware', {}))
                health.outage.return_value = change.get('health')
                health.signal.return_value = 'warm'
                self.o.network_health = health if 'health' in change else None
                self.o.service_disabled.return_value = change.get('disabled', False)
                self.o.perform_prewarm = Mock(return_value=False)  # the manager's own reload
                self.at(offset)
                self.assertEqual(self.restores(), [], name)
                self.o.raw, self.o.state = raw, state
                self.o.live['hardware'] = hardware
                self.o.state.pop('pending', None)
                self.o.state.get('manager', {}).pop('idleReload', None)
                self.o.service_disabled.return_value = False
                self.o.network_health = None
                offset += 60
        self.at(offset)
        self.assertEqual(self.restores(), ['a'])  # nothing holding it any more

    def test_a_failed_restart_is_said_and_retried_after_six_hours(self):
        self.turn_on()
        self.o.command.side_effect = subprocess.CalledProcessError(1, ['darkbloom', 'start'])
        self.unload()
        self.at(60)
        self.assertEqual(self.restores(), ['a'])
        self.assertEqual(self.keep.memory['restartOutcome'], 'failed')
        self.assertIn('did not work', self.events('keep-loaded')[-1])
        view = self.view(60)
        self.assertEqual(view['state'], 'pending')
        self.assertIn('restarting Darkbloom did not work', view['detail'])
        self.o.perform_prewarm = Mock(return_value=False)
        self.ticks(120, gi.RESTART_GAP_SECONDS, step=1800)
        self.assertEqual(self.restores(), ['a'])
        self.o.command.side_effect = None
        self.at(60 + gi.RESTART_GAP_SECONDS)
        self.assertEqual(self.restores(), ['a', 'a'])

    def test_a_restart_darkbloom_refuses_up_front_is_not_a_failure(self):
        # Optimizer.command's guard (autopilot.refusal): Autopilot came on, or Darkbloom 0.9.15.
        from autopilot import AutopilotOwns, DarkbloomCantTakeCommands

        for error in (AutopilotOwns(phase='shadow'), DarkbloomCantTakeCommands('0.9.15')):
            with self.subTest(error.code):
                self.setUp()
                self.turn_on()
                self.o.command.side_effect = error
                self.unload()
                self.at(60)
                self.assertEqual(self.keep.memory['restartOutcome'], 'refused')
                self.assertNotIn('did not work', ' '.join(self.events('keep-loaded')))
                # Nothing was sent, and it isn't retried every tick: the six-hour gap holds.
                tries = len(self.restores())
                self.ticks(120, 3600, step=600)
                self.assertEqual(len(self.restores()), tries)

    def test_the_restart_goes_through_the_restart_budget(self):
        """Guardian G4: the one restart is an automatic provider command like any other. A
        refusal (here a quarantine) holds it with nothing sent; allowed, it counts."""
        import guardian_budget as gb

        budget = self.o.guardian_budget = gb.RestartBudget(self.o.h, self.o, rng=lambda: 0.0)
        self.addCleanup(setattr, self.o, 'guardian_budget', None)
        with budget.lock:
            budget.state['quarantine'] = {'since': self.now, 'reason': gb.QUARANTINE_TEXT}
        self.turn_on()
        self.unload()
        self.o.perform_prewarm = Mock(return_value=False)  # the manager's own reload
        self.at(60)
        self.assertEqual(self.restores(), [])
        self.assertIsNone(self.keep.memory['restartAt'])
        refused = [d for d in budget.decisions() if d['who'] == 'guardian.keep-loaded']
        self.assertEqual([d['code'] for d in refused], ['quarantine'])
        with budget.lock:
            budget.state['quarantine'] = None
        self.at(120)
        self.assertEqual(self.restores(), ['a'])
        attempts = [a for a in budget.state['attempts'] if a['who'] == 'guardian.keep-loaded']
        self.assertEqual([(a['kind'], a['action'], a['down']) for a in attempts],
                         [('recovery', 'restart', False)])  # fmt: skip

    def test_a_change_just_before_the_restart_sends_nothing(self):
        self.turn_on()
        self.unload()
        self.o.read_state.side_effect = lambda: {**self.o.raw, 'warm_models': ['a']}  # loaded again
        with patch('guardian_idle.time.time', return_value=self.now + 60), patch(
            'optimizer.time.time', return_value=self.now + 60
        ), patch('manager.time.time', return_value=self.now + 60):
            self.o.live.update(at=self.now + 60)
            self.o.live['hardware']['at'] = self.now + 60
            self.o.raw['written_at'] = self.now + 60
            self.o.identity_at = self.o.discovery_at = self.now + 60
            self.o.tick(self.now + 60)
            self.o.worker.join(2)
        self.assertEqual(self.restores(), [])
        self.assertEqual(self.keep.memory['restartOutcome'], 'deferred')
        self.assertIsNone(self.keep.memory['restartAt'])  # the next unload may try
        self.assertNotIn('pending', self.o.state)
        self.assertEqual([e for e in self.events('keep-loaded') if 'nothing was sent' in e], [])


class RecommendationTests(Harness):
    def idle_unload(self, offset):
        self.o.raw['warm_models'] = ['a']
        self.at(offset)
        self.unload()
        self.at(offset + 15)

    def test_recommended_once_after_repeated_idle_unloads_on_darkbloom_s_default(self):
        self.o.perform_prewarm = Mock(return_value=True)  # the manager reloads each time
        self.idle_unload(0)
        self.assertFalse(self.view(15)['recommended'])
        self.idle_unload(4000)
        view = self.view(4015)
        self.assertTrue(view['recommended'])
        self.assertEqual(view['unloads'], 2)
        self.assertEqual(
            view['recommendation'],
            'Darkbloom unloaded this Mac’s model 2 times in the last 7 days. Each time, the base '
            'reward stopped until a model was loaded again.',
        )
        self.act(4020, dismiss=True)
        self.assertFalse(self.view(4020)['recommended'])
        self.assertEqual(self.cli.calls, [])  # dismissing changes nothing in Darkbloom

    def test_turning_it_on_answers_the_recommendation(self):
        self.idle_unload(0)
        self.idle_unload(4000)
        self.act(4020, enabled=True)
        self.act(4040, enabled=False)
        self.assertFalse(self.view(4040)['recommended'])

    def test_not_recommended_over_a_choice_made_in_darkbloom_or_after_seven_days(self):
        self.idle_unload(0)
        self.idle_unload(4000)
        self.write('[backend]\nidle_timeout_mins = 30\n')
        self.at(4000 + gi.READ_SECONDS + 15)
        self.assertFalse(self.view(4000 + gi.READ_SECONDS + 15)['recommended'])
        self.write('[backend]\nenabled_models = [ "a" ]\n')
        self.at(4000 + 2 * gi.READ_SECONDS + 30)
        self.assertTrue(self.view(4000 + 2 * gi.READ_SECONDS + 30)['recommended'])
        self.assertFalse(self.view(gi.UNLOAD_WINDOW_SECONDS + 4100)['recommended'])  # a week on

    def test_a_switch_or_a_drain_is_not_an_idle_unload(self):
        self.o.raw['lifecycle'] = {'outcome': 'draining', 'remaining': 0}
        self.at(0)
        self.o.raw['warm_models'] = []
        self.at(15)
        self.o.raw.update(lifecycle={'outcome': 'serving', 'remaining': 0}, warm_models=['a'])
        self.at(30)
        self.o.raw.update(advertised_models=['b'], warm_models=[])  # another selection
        self.at(45)
        self.assertEqual(self.view(45)['unloads'], 0)

    def test_idle_unloads_the_manager_already_reloaded_count_from_its_log(self):
        for ago in (7200, 3600, 3590):  # the last two are one unload seen twice
            self.o.store.event(
                'acct',
                self.live['device'],
                self.now - ago,
                'manager',
                'a',
                'Loaded a again after Darkbloom unloaded it while idle, so it keeps earning '
                'base rewards.',
            )
        self.o.store.event('acct', self.live['device'], self.now - 100, 'manager', 'a', 'Other')
        reopened = gi.KeepLoaded(self.o)
        self.o.keep_loaded = reopened
        self.at(0)
        self.assertEqual(reopened.view(self.now)['unloads'], 2)
        self.assertTrue(reopened.view(self.now)['recommended'])


class StaleLoadErrorTests(Harness):
    """B21, Sep 30: Darkbloom began a new session at 00:02 and refused a load for memory at
    00:04:28; the model then loaded and served. daemon-state keeps that error until the next
    one, so every later idle unload looked like a failed load to resting(): the one restart
    waited ('the model is loaded') for the whole session and the unloads went uncounted. The
    manager's rule (ManagerControl.loaded_since_error, 8a25ee9) applies here too."""

    REFUSAL = 'Insufficient memory to load a without evicting resident models'

    def last_night(self, error_at=148):
        """00:02 a new session, 00:04:28 the refusal, then the model serves for 10 minutes."""
        self.o.raw.update(
            warm_models=[],
            started_at=self.now,
            process_identity={'pid': 3, 'start_time_micros': int(self.now * 1e6)},
        )
        self.at(0)
        self.o.raw['last_model_load_error'] = {
            'model': 'a',
            'message': self.REFUSAL,
            'at': self.now + error_at,
        }
        self.at(error_at + 2)
        self.o.raw['warm_models'] = ['a']
        self.ticks(300, 900)
        for offset in range(300, 900, 60):  # its ready minutes from 00:05 (opt_ready_minutes)
            self.h.db.execute(
                'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('acct', self.live['device'], int(self.now + offset) // 60 * 60, 'a', 60, 1, 30, 5),
            )

    def test_an_old_refusal_does_not_hold_the_restart_after_an_idle_unload(self):
        self.last_night()
        self.act(1000, enabled=True)  # 06:51
        self.assertEqual(self.backend()['idle_timeout_mins'], 0)
        self.ticks(1020, 3600)
        self.assertEqual(self.restores(), [])
        self.unload()  # the next idle unload, the refusal still in daemon-state
        self.assertEqual(self.o.raw['last_model_load_error']['message'], self.REFUSAL)
        self.at(3660)
        self.assertEqual(self.restores(), ['a'])
        self.assertEqual(self.keep.memory['restartOutcome'], 'sent')

    def test_a_refusal_after_the_last_load_still_holds_it(self):
        self.last_night(error_at=148)
        self.act(1000, enabled=True)
        self.unload()
        self.o.raw['last_model_load_error'] = {
            'model': 'a',
            'message': self.REFUSAL,
            'at': self.now + 3000,  # the model never loaded since
        }
        self.ticks(3060, 3300)
        self.assertEqual(self.restores(), [])
        self.assertIsNone(self.keep.memory['restartAt'])

    def test_idle_unloads_after_an_old_refusal_count_for_the_recommendation(self):
        self.o.perform_prewarm = Mock(return_value=True)  # the manager reloads each time
        self.last_night()
        for offset in (4000, 8000):  # 01:08, 02:22 in the same session
            self.o.raw['warm_models'] = ['a']
            self.ticks(offset - 120, offset)
            self.unload()
            self.at(offset + 15)
        self.assertEqual(self.view(8015)['unloads'], 2)
        self.assertTrue(self.view(8015)['recommended'])


NEW_INSTALL = {'completed': False, 'existingInstall': False, 'completedAt': None}


class NewInstallTests(Harness):
    """Andrew, Sep 30: on by default for a brand-new install only. Existing Macs keep their
    setting; a policy chosen in Darkbloom wins; the default takes the ordinary on-path."""

    def launch(self, fresh=True, setup=NEW_INSTALL):
        """BloomGauge opens with this history (History.fresh: no data when it opened) and
        Setup's first-run record, and Keep my model loaded never stored."""
        self.h.fresh = fresh
        if setup is None:
            self.h.db.execute("DELETE FROM cache WHERE key='setup-v1'")
        else:
            self.h.cache('setup-v1', dict(setup))
        self.h.db.execute('DELETE FROM cache WHERE key=?', (gi.CACHE_KEY,))
        with patch('guardian_idle.time.time', return_value=self.now):
            self.keep = self.o.keep_loaded = gi.KeepLoaded(self.o)
        return self.keep

    def before_first_start(self):
        """A new Mac: Darkbloom set up but never started (no daemon state, offline)."""
        self.running = copy.deepcopy(self.o.raw)
        self.o.raw = {}
        self.o.live['provider']['online'] = False

    def first_start(self, offset):
        """`darkbloom start` (the first-run screen's): a new process reads provider.toml."""
        self.o.raw = self.running
        self.o.live['provider']['online'] = True
        self.new_process(offset)

    def test_the_first_launch_signal(self):
        self.assertTrue(gi.first_launch(SimpleHistory(True, NEW_INSTALL)))
        for history in (
            SimpleHistory(False, NEW_INSTALL),  # data from an earlier run
            SimpleHistory(True, None),  # no Setup record (never a real launch)
            SimpleHistory(True, {**NEW_INSTALL, 'existingInstall': True}),
            SimpleHistory(True, {**NEW_INSTALL, 'completed': True}),
            SimpleHistory(True, {**NEW_INSTALL, 'existingInstall': None}),
            SimpleHistory(True, NEW_INSTALL, broken=True),
            object(),
        ):
            with self.subTest(history=history):
                self.assertFalse(gi.first_launch(history))

    def test_a_new_install_is_on_and_the_first_start_applies_it_without_a_restart(self):
        self.before_first_start()
        keep = self.launch()
        self.assertTrue(keep.memory['enabled'])
        self.assertEqual(self.h.cache(gi.CACHE_KEY)['enabled'], True)  # decided once, kept
        self.assertEqual(self.view()['state'], 'saving')
        self.assertEqual(self.cli.calls, [])  # nothing runs while BloomGauge opens
        # The first-run screen, right before Darkbloom's first start: the ordinary on-path.
        with patch('guardian_idle.time.time', return_value=self.now + 5):
            view = self.o.keep_loaded_first_start()
        self.assertEqual(self.writes(), [['keep-loaded']])
        self.assertEqual(self.backend()['idle_timeout_mins'], 0)
        self.assertEqual(keep.memory['previous'], {'minutes': 60, 'pinned': False})
        self.assertEqual(keep.memory['changedAt'], self.now + 5)
        self.assertFalse(keep.memory['byDefault'])
        self.assertEqual((view['enabled'], view['state']), (True, 'pending'))
        self.first_start(10)
        self.ticks(15, 3600)
        view = self.view(3600)
        self.assertEqual((view['state'], view['detail']), ('on', gi.ON))
        self.assertEqual(keep.memory['appliedAt'], self.now + 15)
        # Darkbloom read it at its first start: no restart for the setting, ever.
        self.unload()
        self.ticks(3660, 7200, step=300)
        self.assertEqual(self.restores(), [])
        self.assertIsNone(keep.memory['restartAt'])
        self.assertEqual(self.writes(), [['keep-loaded']])
        # Opening BloomGauge again doesn't decide again.
        self.o.keep_loaded = self.keep = gi.KeepLoaded(self.o)
        self.assertTrue(self.keep.memory['enabled'])
        self.assertEqual(self.keep.memory['changedAt'], self.now + 5)

    def test_the_loop_writes_the_default_when_no_first_run_screen_does(self):
        self.before_first_start()
        self.launch()
        self.ticks(0, 60)  # Darkbloom not started: the loop still writes it
        self.assertEqual(self.writes(), [['keep-loaded']])
        self.first_start(90)
        self.ticks(120, 600)
        self.assertEqual(self.view(600)['state'], 'on')
        self.assertEqual(self.restores(), [])

    def test_on_a_mac_already_serving_it_waits_for_the_next_safe_moment(self):
        """BloomGauge installed on a Mac whose Darkbloom already runs: the same rules as
        turning it on (never over a loaded model; one restart once it sits unloaded)."""
        self.launch()
        self.ticks(0, 3600)
        self.assertEqual(self.writes(), [['keep-loaded']])
        self.assertEqual(self.view(3600)['state'], 'pending')
        self.assertEqual(self.restores(), [])  # loaded and earning: never interrupted
        self.unload()
        self.at(3660)
        self.assertEqual(self.restores(), ['a'])

    def test_waits_for_darkbloom_to_be_installed(self):
        self.before_first_start()
        self.cli.broken = OSError('no darkbloom yet')
        self.launch()
        self.ticks(0, 300)
        self.assertTrue(self.keep.memory['enabled'])
        self.assertTrue(self.keep.memory['byDefault'])
        self.assertEqual(self.view(300)['state'], 'saving')
        self.assertEqual(self.writes(), [])
        self.cli.broken = None
        self.at(360)
        self.assertEqual(self.writes(), [['keep-loaded']])
        self.assertEqual(self.backend()['idle_timeout_mins'], 0)

    def test_an_existing_mac_without_the_stored_setting_stays_off(self):
        for fresh, setup in (
            (False, NEW_INSTALL),  # used before (data in its history)
            (True, {'completed': True, 'existingInstall': False, 'completedAt': 1}),
            (True, {'completed': True, 'existingInstall': True, 'completedAt': 1}),
            (True, None),
        ):
            with self.subTest(fresh=fresh, setup=setup):
                self.cli.calls.clear()
                keep = self.launch(fresh, setup)
                self.ticks(0, 300)
                self.assertFalse(keep.memory['enabled'])
                self.assertIsNone(self.h.cache(gi.CACHE_KEY))  # nothing stored for it
                self.assertEqual(self.view(300)['state'], 'off')
                self.assertEqual(self.cli.calls, [])  # off: not even a CLI reading
        self.assertEqual(self.restores(), [])

    def test_a_policy_chosen_in_darkbloom_is_kept(self):
        for text, args, detail in (
            (
                'idle_timeout_mins = 30\n',
                None,
                'Off. Darkbloom unloads the model after 30 min without requests, as set in '
                'Darkbloom.',
            ),
            (
                '',
                ['/bin/darkbloom', 'start', '--idle-timeout', '20'],  # a legacy launch agent
                'Off. Darkbloom unloads the model after 20 min without requests, as set in '
                'Darkbloom.',
            ),
        ):
            with self.subTest(text=text, args=args):
                self.cli.calls.clear()
                self.write('[backend]\nenabled_models = [ "a" ]\n' + text)
                keep = self.launch()
                if args:
                    keep.agent_args = lambda args=args: list(args)
                self.ticks(0, 300)
                self.assertFalse(keep.memory['enabled'])
                self.assertFalse(keep.memory['byDefault'])
                self.assertIsNone(keep.memory['previous'])
                self.assertEqual(self.writes(), [])  # their choice, untouched
                view = self.view(300)
                self.assertEqual((view['state'], view['detail']), ('off', detail))
                self.assertFalse(self.h.cache(gi.CACHE_KEY)['enabled'])  # decided once
                self.assertEqual(self.events('keep-loaded'), [])
        self.assertEqual(self.restores(), [])

    def test_darkbloom_s_own_default_or_always_ready_is_not_a_choice_against_it(self):
        # `darkbloom start` writes idle_timeout_mins = 60 into every provider.toml it saves
        # (ProviderConfig.encode): the default, not a choice (Andrew, Sep 27).
        self.write('[backend]\nenabled_models = [ "a" ]\nidle_timeout_mins = 60\n')
        keep = self.launch()
        self.at(0)
        self.assertEqual(self.writes(), [['keep-loaded']])
        self.assertEqual(keep.memory['previous'], {'minutes': 60, 'pinned': True})
        # Already "always ready" in Darkbloom: on, with nothing written or remembered.
        self.cli.calls.clear()
        self.write('[backend]\nenabled_models = [ "a" ]\nidle_timeout_mins = 0\n')
        keep = self.launch()
        self.at(15)
        self.assertEqual(self.writes(), [])
        self.assertTrue(keep.memory['enabled'])
        self.assertIsNone(keep.memory['previous'])
        self.assertEqual(self.view(15)['state'], 'on')

    def test_turning_it_off_puts_the_remembered_policy_back(self):
        self.before_first_start()
        self.launch()
        with patch('guardian_idle.time.time', return_value=self.now):
            self.o.keep_loaded_first_start()
        view = self.act(60, enabled=False)
        self.assertEqual(self.backend()['idle_timeout_mins'], 60)
        self.assertEqual(self.writes(), [['keep-loaded'], ['unload-after', '60']])
        self.assertEqual(view['state'], 'off')
        self.assertIn('earlier idle setting is back', view['detail'])
        self.assertFalse(self.keep.memory['enabled'])
        # Off stays off: a later launch doesn't turn it on again.
        self.o.keep_loaded = self.keep = gi.KeepLoaded(self.o)
        self.assertFalse(self.keep.memory['enabled'])

    def test_turned_off_before_it_was_written_writes_nothing(self):
        self.before_first_start()
        self.cli.broken = OSError('no darkbloom yet')
        self.launch()
        self.at(0)
        view = self.act(30, enabled=False)
        self.cli.broken = None
        self.ticks(60, 300)
        self.assertEqual(self.writes(), [])
        self.assertEqual(view['state'], 'off')
        self.assertFalse(self.keep.memory['byDefault'])

    def test_an_older_darkbloom_turns_the_default_off_quietly(self):
        self.cli.supported = False  # no `darkbloom idle` (before 0.9.0)
        keep = self.launch()
        self.ticks(0, 120)
        self.assertFalse(keep.memory['enabled'])
        self.assertIsNone(keep.memory['result'])  # no error for a choice nobody made
        view = self.view(120)
        self.assertEqual((view['state'], view['detail']), ('unsupported', gi.UNSUPPORTED))

    def test_a_real_first_launch_through_setup(self):
        """The signal end to end: a new database, Setup's record, then the optimizer."""
        import tempfile as tf
        from history import History
        from optimizer import Optimizer
        from setup import Setup

        for existing, expected in ((False, True), (True, False)):
            with self.subTest(existing=existing), tf.TemporaryDirectory() as home:
                path = pathlib.Path(home) / 'history.sqlite3'
                if existing:  # BloomGauge used before this version
                    old = History(path)
                    old.cache('optimizer-settings', {'mode': 'observe'})
                    old.close()
                h = History(path)
                Setup(h, pathlib.Path(home))
                o = Optimizer(h, self.net, home, threading.Event(), Mock())
                self.assertEqual(o.keep_loaded.memory['enabled'], expected)
                o.stop.set()
                h.close()
                h = History(path)  # opened again: never new
                self.assertFalse(h.fresh)
                o = Optimizer(h, self.net, home, threading.Event(), Mock())
                self.assertEqual(o.keep_loaded.memory['enabled'], expected)
                o.stop.set()
                h.close()


class SimpleHistory:
    def __init__(self, fresh, setup, broken=False):
        self.fresh, self.setup, self.broken = fresh, setup, broken

    def cache(self, key):
        if self.broken:
            raise OSError('unreadable')
        return copy.deepcopy(self.setup) if key == 'setup-v1' else None


class ControlApiTests(Harness):
    def test_the_control_status_carries_the_setting(self):
        with patch('guardian_idle.time.time', return_value=self.now):
            self.o.automatic_control.projection(self.now)
        view = self.o.automatic_control.snapshot()['keepLoaded']
        self.assertEqual(
            (view['enabled'], view['state'], view['reason']), (False, 'off', gi.REASON)
        )
        answer = self.o.automatic_control.action(
            {'action': 'keep-loaded', 'requestId': str(uuid.uuid4()), 'enabled': True}, 'phone'
        )
        self.assertIn(answer['keepLoaded']['state'], ('saving', 'pending'))
        self.keep.applier.join(5)
        self.assertEqual(self.backend()['idle_timeout_mins'], 0)

    def test_request_ids_are_receipts_and_bodies_are_checked(self):
        rid = str(uuid.uuid4())
        self.act(request_id=rid, enabled=True)
        self.act(request_id=rid, enabled=True)  # a retried request: answered, not repeated
        self.assertEqual(self.writes(), [['keep-loaded']])
        with self.assertRaisesRegex(ValueError, 'already used'):
            self.act(request_id=rid, enabled=False)
        action = self.o.automatic_control.action
        for body in (
            {'action': 'keep-loaded', 'enabled': True},
            {'action': 'keep-loaded', 'requestId': 'nope', 'enabled': True},
            {'action': 'keep-loaded', 'requestId': rid, 'enabled': 'yes'},
            {'action': 'keep-loaded', 'requestId': rid, 'enabled': True, 'model': 'a'},
            {'action': 'keep-loaded', 'requestId': rid, 'dismiss': False},
            {'action': 'keep-loaded', 'requestId': rid},
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                action(body, 'mac')

    def test_without_guardian_the_action_is_refused_and_the_status_has_no_setting(self):
        self.o.keep_loaded = None
        with self.assertRaisesRegex(ValueError, 'Choose On, Manual or Refresh.'):
            self.o.automatic_control.action(
                {'action': 'keep-loaded', 'requestId': str(uuid.uuid4()), 'enabled': True}, 'mac'
            )
        self.o.automatic_control.projection(self.now)
        self.assertNotIn('keepLoaded', self.o.automatic_control.snapshot())
        self.at(0)  # the loop runs without it
        self.assertEqual(self.cli.calls, [])

    def test_the_optimizer_still_starts_when_the_module_is_missing(self):
        """The public build has no guardian_*.py: optimizer.py imports it optionally. Checked
        in a separate interpreter, since reloading optimizer here would replace its exception
        classes under every later test."""
        import sys

        code = (
            "import sys; sys.modules['guardian_idle'] = None\n"  # import fails, as when absent
            'import optimizer, optimizer_control\n'
            'assert optimizer.KeepLoaded is None\n'
        )
        result = subprocess.run(
            [sys.executable, '-c', code],
            cwd=pathlib.Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])


# ---- the simulated Mac (fake_darkbloom) ------------------------------------------------------


def idle_command(mac):
    """Teach fake_darkbloom `darkbloom idle` (IdleCommand.swift). The fake models the policy:
    each provider process reads idle_timeout_mins when it starts (Process.idle_minutes)."""
    db = mac.darkbloom
    real = db.run

    def run(argv, **kwargs):
        argv = [str(a) for a in argv]
        if argv[:2] != [str(db.bin), 'idle']:
            return real(argv, **kwargs)
        with db.lock:
            db.commands.append((mac.clock.time(), argv))
        words, explicit = strip_config(argv[2:])
        table = db.read_config(explicit)
        backend = table.setdefault('backend', {})
        if words == ['status', '--json']:
            minutes = backend.get('idle_timeout_mins', 60)
            body = report(db.config_path(explicit), minutes, 'idle_timeout_mins' in backend)
            return subprocess.CompletedProcess(argv, 0, body, WARNING)
        if words == ['keep-loaded'] or (words[:1] == ['unload-after'] and len(words) == 2):
            backend['idle_timeout_mins'] = 0 if words == ['keep-loaded'] else int(words[1])
            db.write_config(table, db.config_path(explicit))
            return subprocess.CompletedProcess(argv, 0, 'Restart to apply\n', WARNING)
        raise subprocess.CalledProcessError(64, argv, stderr='Error: Unexpected argument')

    db.run = run
    return mac


class SimulatedMacTests(unittest.TestCase):
    """Sep 29 on Andrew's Mac: gemma idle-unloaded after 60 minutes with no request. With the
    setting on, one restart at that moment, and the model then stays loaded however quiet."""

    def mac(self, manager_on):
        mac = idle_command(user_mac(version='0.9.11'))
        self.addCleanup(mac.stop)
        mac.launch()
        mac.run(120)
        if manager_on:
            self.assertIsNone(mac.ui_on())
            self.assertTrue(mac.run(20 * 60, until=mac.holding))
        else:
            self.assertTrue(mac.run(20 * 60, until=mac.serving))
        return mac

    def turn(self, mac, enabled):
        o = mac.app
        o.automatic_control.action(
            {'action': 'keep-loaded', 'requestId': str(uuid.uuid4()), 'enabled': enabled}, 'mac'
        )
        o.keep_loaded.applier.join(10)
        return o.keep_loaded.view()

    def backend(self, mac):
        return parse_toml(mac.darkbloom.config_path().read_text())['backend']

    def quiet_hours(self, mac, manager_on):
        view = self.turn(mac, True)
        self.assertEqual(view['state'], 'pending')
        self.assertEqual(self.backend(mac)['idle_timeout_mins'], 0)
        running = mac.darkbloom.proc
        self.assertEqual(running.idle_minutes, 60)  # the running process keeps its policy
        starts = len(mac.darkbloom.starts)
        mac.darkbloom.traffic_seconds = None  # nobody sends work
        dark = 0
        for _ in range(4 * 12):
            mac.run(300)
            if not mac.serving():
                dark += 300
        self.assertEqual(mac.errors, [])
        restarts = [e for e in mac.events(['keep-loaded']) if 'restarted Darkbloom' in e[3]]
        self.assertEqual(len(restarts), 1)
        self.assertEqual(len(mac.darkbloom.starts) - starts, 1)
        argv = mac.darkbloom.starts[-1][1]
        self.assertIn(GEMMA, argv)
        self.assertNotIn('--idle-timeout', argv)
        self.assertIsNot(mac.darkbloom.proc, running)
        self.assertEqual(mac.darkbloom.proc.idle_minutes, 0)  # the new process keeps it loaded
        self.assertEqual(mac.raw()['warm_models'], [GEMMA])
        self.assertLessEqual(dark, 600)  # one 5-minute reading may fall on the restart
        self.assertEqual(mac.app.keep_loaded.view()['state'], 'on')
        return mac

    def test_manager_on_a_quiet_mac_keeps_its_model_loaded_after_one_restart(self):
        mac = self.quiet_hours(self.mac(manager_on=True), True)
        # Off: Darkbloom's default comes back; nothing restarts, the model stays for now.
        starts = len(mac.darkbloom.starts)
        view = self.turn(mac, False)
        self.assertEqual(view['state'], 'off')
        self.assertEqual(self.backend(mac)['idle_timeout_mins'], 60)
        mac.run(3600)
        self.assertEqual(len(mac.darkbloom.starts), starts)
        self.assertEqual(mac.raw()['warm_models'], [GEMMA])

    def test_a_new_install_applies_it_at_darkbloom_s_first_start_without_a_restart(self):
        """Andrew, Sep 30: a brand-new BloomGauge on a Mac whose Darkbloom is set up but not
        running. The first-run screen writes the policy before `darkbloom start`, so the first
        process keeps the model loaded and nothing restarts for the setting."""
        from history import History

        class FirstLaunch(History):
            def __init__(self, path):
                super().__init__(path)
                if self.fresh:  # Setup runs before the optimizer (collector.Collector)
                    from setup import Setup

                    Setup(self, pathlib.Path(path).parent)

        mac = idle_command(user_mac(version='0.9.11', initial='stopped'))
        self.addCleanup(mac.stop)
        mac.history = None
        pathlib.Path(mac.home / 'history.sqlite3').unlink(missing_ok=True)
        with patch('history.History', FirstLaunch):
            mac.launch()
        o = mac.app
        self.assertTrue(o.keep_loaded.memory['enabled'])
        view = o.keep_loaded_first_start()
        self.assertEqual(view['state'], 'pending')
        self.assertEqual(self.backend(mac)['idle_timeout_mins'], 0)
        db = mac.darkbloom
        starts = len(db.starts)
        db.run([str(db.bin), 'start', '--model', GEMMA])  # the first-run screen's start
        self.assertEqual(db.proc.idle_minutes, 0)
        db.traffic_seconds = None  # a quiet network: nobody sends work for hours
        mac.run(4 * 3600)
        self.assertEqual(mac.errors, [])
        self.assertEqual(len(db.starts) - starts, 1)  # only the user's start
        self.assertEqual(
            [e for e in mac.events(['keep-loaded']) if 'restarted Darkbloom' in e[3]], []
        )
        self.assertEqual(mac.raw()['warm_models'], [GEMMA])
        self.assertEqual(o.keep_loaded.view()['state'], 'on')

    def test_manual_mode_is_kept_loaded_too(self):
        mac = self.quiet_hours(self.mac(manager_on=False), False)
        with mac.app.lock:
            self.assertEqual(mac.app.state['mode'], 'observe')


if __name__ == '__main__':
    unittest.main()
