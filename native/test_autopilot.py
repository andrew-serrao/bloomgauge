"""autopilot.py: the Darkbloom Autopilot detector (v0.9.15 shapes from work/autopilot-2026-10-01/
SHIPPED.md), its refusals and classify() on Darkbloom's exact v0.9.15 error strings."""

import ast
import copy
import json
import os
import pathlib
import re
import subprocess
import tempfile
import time
import unittest
import uuid
from unittest.mock import Mock, patch

import autopilot as ap
import test_darkbloom_setup
import test_optimizer
import test_provider_control
from model_readiness import session_key
from optimizer import Optimizer

NOW = 1_790_000_000.0
REVISION = '6B1F0D4E-1D7E-4C55-9A57-0D0C4B1E2A10'
# ArgumentParser's output for a ValidationError thrown from run() (stderr, exit 64).
ENROLLED_ERROR = (
    'Error: Autopilot advertises downloaded network models; use --no-autopilot with --model for '
    'a manual selection.\nUsage: darkbloom start [--model <model> ...]\n  See \'darkbloom start '
    '--help\' for more information.\n'
)
DRAIN_ERROR = (
    'Error: This running provider does not expose graceful-drain control. Upgrade it, or '
    'explicitly use --force to interrupt it.\n'
)
SWITCH_IDENTITY_ERROR = (
    'Error: No fresh live provider identity is available. Nothing was started, stopped or '
    'changed.\n'
)
# Darkbloom 0.9.18 `start --model` with Autopilot consent (StartModelSelection.swift:23).
UNVERIFIED_ERROR = (
    'Error: The selected startup models could not all be verified for Autopilot. Retry after '
    'any model update finishes, or use --no-autopilot.\n'
)
SWITCH_BUSY_ERROR = (
    'Error: Autopilot owns model selection. Use darkbloom autopilot models, or disable Autopilot '
    'before darkbloom switch.\n'
)


def lock_busy_error(operation):
    """Darkbloom's update lock held by another process: UpdateError.lockBusy as ArgumentParser
    prints an error that is not a ValidationError (exit 1; SelfUpdater.swift:1112)."""
    return (
        'Error: lockBusy(reason: "another update operation owns the lock (pid 812, %s)", owner: '
        'Optional(ProviderCore.UpdateProcessLock.Owner(pid: 812, processIdentity: nil, operation: '
        '"%s", acquiredAt: 1790000000.0)))\n' % (operation, operation)
    )


def snapshot(**fields):
    """daemon-state `autopilot` as Darkbloom 0.9.15 writes it (ModelAutopilot.swift:45-57)."""
    base = {
        'protocol': 2,
        'active': False,
        'observe_only': False,
        'paused': False,
        'revision': REVISION,
        'selected_models': ['a', 'b', 'c'],
        'min_idle_seconds': 60,
        'enabled': True,
        'cached_only': True,
        'min_dwell_seconds': 1800,
        'pinned_models': ['a'],
        'max_model_slots': 3,
        'resident_models': [
            {'model_id': 'a', 'resident_seconds': 4000, 'idle_seconds': 30, 'weights_gb': 9.5,
             'resident_gb': 9.1},
        ],
        'free_for_load_no_evict_gb': 12.5,
        'last_command_id': None,
        'last_command_status': None,
    }  # fmt: skip
    base.update(fields)
    return base


def daemon(phase='shadow', version='0.9.16', written=NOW, operation=None, **fields):
    """daemon-state of a 0.9.16 daemon (0.9.15's Autopilot, without its CLI decode bug)."""
    raw = {'version': version, 'written_at': written, 'advertised_models': ['a', 'b', 'c']}
    if phase is not None:
        raw['autopilot_phase'] = phase
    # 0.9.16 renamed the snapshot's key (DaemonState+Coding.swift:16,83).
    key = 'autopilot' if ap.version_tuple(version or '') == (0, 9, 15) else 'autopilot_state'
    if fields.get('autopilot', True) is not None:
        raw[key] = fields.pop('autopilot', None) or snapshot(**fields)
    if operation is not None:
        raw['autopilot_operation'] = operation
    return raw


SECTION = """
[backend]
model = "a"
enabled_models = ["a"]
idle_timeout_mins = 0

[backend.model_autopilot]
consent_recorded = true
enabled = {enabled}
min_dwell_seconds = 1800
min_idle_seconds = 60
paused = {paused}
pinned_models = []
revision = "{revision}"
selected_models = [
    "a",
    "b",
    "c",
]

[coordinator]
url = "wss://api.darkbloom.dev/ws/provider"
{private}
"""


class Home:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = pathlib.Path(self.tmp.name)
        self.toml = self.path / '.config/darkbloom/provider.toml'

    def write(self, text):
        self.toml.parent.mkdir(parents=True, exist_ok=True)
        self.toml.write_text(text)

    def enrolled(self, enabled=True, paused=False, revision=REVISION, private=False):
        self.write(SECTION.format(
            enabled='true' if enabled else 'false', paused='true' if paused else 'false',
            revision=revision, private='private_only = true' if private else '',
        ))  # fmt: skip

    def close(self):
        self.tmp.cleanup()


class DetectorTests(unittest.TestCase):
    def setUp(self):
        self.home = Home()

    def tearDown(self):
        self.home.close()
        ap._own_disable.clear()

    def state(self, raw, **kw):
        return ap.state(raw, self.home.path, (), now=NOW, **kw)

    def test_every_phase_with_config_and_daemon_agreeing(self):
        self.home.enrolled()
        cases = {
            'shadow': (dict(observe_only=True), 'darkbloom'),
            'waiting': ({}, 'darkbloom'),
            'active': (dict(active=True), 'autopilot'),
            'transitioning': (dict(active=True, active_command_id='c1'), 'autopilot'),
            'recovering': (dict(active_command_id='c1'), 'autopilot'),
            'paused': (dict(paused=True), 'frozen'),
        }
        for phase, (fields, owner) in cases.items():
            with self.subTest(phase=phase):
                st = self.state(daemon(phase, **fields))
                self.assertTrue(st['enrolled'])
                self.assertEqual((st['phase'], st['owner']), (phase, owner))
                self.assertEqual(st['source'], 'config')
                self.assertTrue(st['configEnrolled'])
                self.assertTrue(st['daemonEnrolled'])
                self.assertFalse(st['stale'])
                self.assertEqual(st['commandRunning'], phase in ('transitioning', 'recovering'))
                self.assertTrue(ap.blocks_models(st))
                self.assertIsInstance(ap.words(st), str)

    def test_phase_derived_from_the_snapshot_when_the_phase_key_is_missing(self):
        self.home.enrolled()
        for fields, phase in (
            (dict(observe_only=True), 'shadow'),
            (dict(active=True), 'active'),
            (dict(active=True, active_command_id='c'), 'transitioning'),
            (dict(active_command_id='c'), 'recovering'),
            (dict(paused=True), 'paused'),
            ({}, 'waiting'),
        ):
            with self.subTest(phase=phase):
                self.assertEqual(self.state(daemon(None, **fields))['phase'], phase)

    def test_not_enrolled_0_9_15_is_off_and_blocks_nothing_but_the_cli(self):
        # Every 0.9.15 daemon writes the snapshot, enrolled or not (enabled=false).
        self.home.write('[backend]\nmodel = "a"\n')
        st = self.state(daemon('off', enabled=False, version='0.9.16'))
        self.assertEqual((st['enrolled'], st['phase'], st['owner']), (False, 'off', None))
        self.assertFalse(ap.blocks_models(st))
        self.assertIsNone(ap.refusal(st))
        self.assertEqual(ap.words(st), 'Darkbloom Autopilot is off on this Mac.')

    def test_config_only_counts_with_a_stale_0_9_15_daemon_state(self):
        # The daemon is down (stale file); the CLI still refuses from the config.
        self.home.enrolled()
        raw = daemon('shadow', observe_only=True, written=NOW - 3600)
        st = self.state(raw)
        self.assertTrue(st['stale'])
        self.assertTrue(st['enrolled'])
        self.assertEqual((st['phase'], st['owner']), ('waiting', 'darkbloom'))
        self.assertEqual(st['resident'], [])
        self.assertIsNone(st['operation'])
        self.home.enrolled(paused=True)
        self.assertEqual(self.state(raw)['phase'], 'paused')
        self.assertEqual(self.state(raw)['owner'], 'frozen')

    def test_config_only_with_no_daemon_state_needs_the_installed_version(self):
        self.home.enrolled()
        self.assertFalse(self.state({})['enrolled'])  # an older CLI ignores the section
        st = self.state({}, version='0.9.16')
        self.assertTrue(st['enrolled'])
        self.assertEqual((st['phase'], st['owner'], st['stale']), ('waiting', 'darkbloom', True))
        self.assertEqual(st['savedSelection'], ['a'])
        self.assertEqual(st['selected'], ['a', 'b', 'c'])
        self.assertEqual(st['pinned'], ['a'])  # `[backend] model` is always pinned

    def test_daemon_only_when_the_config_cant_be_read(self):
        # No provider.toml found here (another --config, unreadable): the daemon decides.
        st = self.state(daemon('active', active=True))
        self.assertIsNone(st['configEnrolled'])
        self.assertTrue(st['enrolled'])
        self.assertEqual((st['source'], st['phase'], st['owner']), ('daemon', 'active', 'autopilot'))
        self.home.write('[backend\nmodel = ')  # broken
        self.assertTrue(self.state(daemon('active', active=True))['enrolled'])
        self.assertFalse(self.state(daemon('off', enabled=False))['enrolled'])

    def test_config_decides_over_a_daemon_that_has_not_caught_up(self):
        # BloomGauge's own Turn off just ran: the daemon re-reads it within one tick.
        self.home.enrolled(enabled=False, revision='rev-off')
        ap.note_own_disable('rev-off', NOW - 10)
        st = self.state(daemon('shadow', observe_only=True))
        self.assertEqual((st['enrolled'], st['phase'], st['owner']), (False, 'off', None))
        self.assertEqual(st['source'], 'config')
        self.assertFalse(ap.blocks_models(st))
        # Enrolled in the config, the daemon still says off: refused (the CLI reads the config).
        self.home.enrolled()
        st = self.state(daemon('off', enabled=False))
        self.assertEqual((st['enrolled'], st['phase'], st['owner']), (True, 'waiting', 'darkbloom'))

    def test_a_live_daemon_saying_enrolled_wins_over_a_config_that_says_off(self):
        # M5 Ultra report (Oct 8, 0.9.18): the config read here says off (or has no section),
        # the daemon writing now runs Autopilot. No `start --model` may go out.
        for config in ('off', 'none'):
            with self.subTest(config=config):
                if config == 'off':
                    self.home.enrolled(enabled=False)
                else:
                    self.home.write('[backend]\nmodel = "a"\n')
                for phase, fields in (('shadow', dict(observe_only=True)), ('waiting', {}),
                                      ('active', dict(active=True))):  # fmt: skip
                    st = self.state(daemon(phase, version='0.9.18', **fields))
                    self.assertFalse(st['configEnrolled'])
                    self.assertEqual((st['enrolled'], st['source'], st['phase']),
                                     (True, 'daemon', phase))  # fmt: skip
                    self.assertTrue(ap.blocks_models(st))
                    self.assertIsInstance(ap.refusal(st), ap.AutopilotOwns)
                    self.assertIsNone(ap.refusal(st, model_change=False))  # restart keeps it

    def test_own_turn_off_grace_is_short_and_needs_its_own_revision(self):
        self.home.enrolled(enabled=False, revision='rev-off')
        raw = daemon('shadow', observe_only=True)
        ap.note_own_disable('rev-off', NOW - ap.OWN_DISABLE_SECONDS + 1)
        self.assertFalse(self.state(raw)['enrolled'])
        # Past the grace, a daemon still saying enrolled owns the models again.
        ap.note_own_disable('rev-off', NOW - ap.OWN_DISABLE_SECONDS - 1)
        self.assertTrue(self.state(raw)['enrolled'])
        # Someone else's disable (another revision): the daemon's word stands at once.
        ap.note_own_disable('rev-other', NOW - 5)
        self.assertTrue(self.state(raw)['enrolled'])
        # The grace never hides a config that says enrolled.
        self.home.enrolled(revision='rev-off')
        ap.note_own_disable('rev-off', NOW - 5)
        self.assertTrue(self.state(raw)['enrolled'])
        ap.note_own_disable('', NOW)  # no revision: nothing noted
        self.assertEqual(ap._own_disable['revision'], 'rev-off')

    def test_a_stale_daemon_saying_enrolled_leaves_it_to_the_config(self):
        self.home.enrolled(enabled=False)
        st = self.state(daemon('shadow', version='0.9.18', observe_only=True, written=NOW - 600))
        self.assertTrue(st['stale'])
        self.assertEqual((st['enrolled'], st['source'], st['phase']), (False, 'config', 'off'))
        self.assertFalse(ap.blocks_models(st))

    def test_recovering_with_enabled_false_still_owns_the_models(self):
        # A disable while a command runs: enabled=false, the command finishes (phase recovering).
        self.home.enrolled(enabled=False)
        raw = daemon('recovering', enabled=False, active_command_id='cmd-9',
                     operation={'reason': 'demand', 'target': 'b', 'releasing': ['c'], 'elapsed_ms': 4200})  # fmt: skip
        st = self.state(raw)
        self.assertFalse(st['enrolled'])
        self.assertEqual((st['phase'], st['owner']), ('recovering', 'autopilot'))
        self.assertTrue(st['commandRunning'])
        self.assertTrue(ap.blocks_models(st))
        self.assertIsInstance(ap.refusal(st), ap.AutopilotOwns)
        self.assertIsInstance(ap.refusal(st, model_change=False), ap.AutopilotOwns)  # no restart
        self.assertEqual(st['operation'], {'reason': 'demand', 'target': 'b', 'releasing': ['c'],
                                           'elapsedMs': 4200, 'commandId': 'cmd-9', 'status': 'running'})  # fmt: skip
        self.assertEqual(ap.words(st), 'Darkbloom Autopilot is finishing a model change.')

    def test_stale_daemon_mid_command_does_not_block_forever(self):
        self.home.enrolled(enabled=False)
        st = self.state(daemon('transitioning', active=True, active_command_id='c', written=NOW - 600))
        self.assertEqual((st['enrolled'], st['phase'], st['owner'], st['commandRunning']),
                         (False, 'off', None, False))  # fmt: skip
        self.assertIsNone(ap.refusal(st))

    def test_0_9_14_with_a_leftover_section_is_not_enrolled(self):
        # Rolled back to 0.9.14 after enrolling on 0.9.15: its CLI ignores the section.
        self.home.enrolled()
        raw = {'version': '0.9.14', 'written_at': NOW, 'advertised_models': ['a']}
        st = self.state(raw)
        self.assertEqual((st['enrolled'], st['configEnrolled'], st['phase'], st['owner']),
                         (False, False, None, None))  # fmt: skip
        self.assertIsNone(ap.words(st))
        self.assertIsNone(ap.refusal(st))
        self.assertFalse(st['cantTakeCommands'])

    def test_resident_dicts_and_strings(self):
        self.home.enrolled()
        st = self.state(daemon('active', active=True))
        self.assertEqual(st['resident'], [{'model': 'a', 'residentSeconds': 4000, 'idleSeconds': 30, 'gb': 9.1}])
        st = self.state(daemon('active', active=True, resident_models=[
            {'model_id': 'b', 'resident_seconds': 5, 'idle_seconds': 1, 'weights_gb': 3.0},
            'c', 7, {'resident_seconds': 3}, {'modelId': 'd', 'residentGb': 2.5},
        ]))  # fmt: skip
        self.assertEqual(st['resident'], [
            {'model': 'b', 'residentSeconds': 5, 'idleSeconds': 1, 'gb': 3.0},
            {'model': 'c', 'residentSeconds': None, 'idleSeconds': None, 'gb': None},
            {'model': 'd', 'residentSeconds': None, 'idleSeconds': None, 'gb': 2.5},
        ])  # fmt: skip

    def test_snapshot_key_of_0_9_15_and_0_9_16(self):
        self.home.enrolled()
        old = daemon('active', version='0.9.15', active=True)
        new = daemon('active', version='0.9.16', active=True)
        self.assertIn('autopilot', old)
        self.assertIn('autopilot_state', new)
        self.assertNotIn('autopilot', new)
        for raw in (old, new):
            st = self.state(raw)
            self.assertEqual((st['daemonEnrolled'], st['resident'][0]['model']), (True, 'a'))
        # Both keys (a 0.9.16 file read mid-update): the new one wins.
        both = {**new, 'autopilot': snapshot(enabled=False)}
        self.assertTrue(self.state(both)['daemonEnrolled'])

    def test_draft_936_shapes(self):
        # PR #936's draft: a bare bool snapshot, or no snapshot and only the phase.
        raw = {'version': '0.9.15', 'written_at': NOW, 'autopilot': True, 'autopilot_phase': 'paused'}
        self.assertEqual(self.state(raw)['phase'], 'paused')
        self.assertTrue(self.state(raw)['enrolled'])
        raw = {'version': '0.9.15', 'written_at': NOW, 'autopilot_phase': 'active'}
        self.assertEqual((self.state(raw)['enrolled'], self.state(raw)['owner']), (True, 'autopilot'))

    def test_private_only_is_never_enrolled(self):
        self.home.enrolled(private=True)
        st = self.state(daemon('off', enabled=False))
        self.assertEqual((st['enrolled'], st['privateOnly'], st['phase']), (False, True, 'off'))
        self.assertIsNone(ap.refusal(st))

    def test_incomplete_consent_is_not_enrolled(self):
        for revision in ('',):
            self.home.enrolled(revision=revision)
            self.assertFalse(self.state(daemon('off', enabled=False))['enrolled'])
        self.home.write(SECTION.format(enabled='true', paused='false', revision=REVISION, private='')
                        .replace('consent_recorded = true', 'consent_recorded = false'))  # fmt: skip
        self.assertFalse(self.state(daemon('off', enabled=False))['enrolled'])
        self.home.write(SECTION.format(enabled='true', paused='false', revision=REVISION, private='')
                        .replace('"a",\n    "b",\n    "c",', ''))  # fmt: skip
        self.assertFalse(self.state(daemon('off', enabled=False))['enrolled'])

    def test_0_9_17_waiting_inventory_is_enrolled_waiting(self):
        # d-inference #1311: a selected model's successor outside the cached consent. The
        # snapshot says enabled=false until `darkbloom autopilot models`; provider.toml keeps
        # consent and ordinary serving goes on. Not 'unknown' (that would refuse a restart).
        raw = daemon('waiting_inventory', version='0.9.17', enabled=False, protocol=3)
        for home in (True, False):
            with self.subTest(config=home):
                if home:
                    self.home.enrolled()
                st = self.state(raw) if home else ap.state(raw, None, (), now=NOW)
                self.assertEqual((st['enrolled'], st['phase'], st['owner']),
                                 (True, 'waiting', 'darkbloom'))  # fmt: skip
                self.assertTrue(st['daemonEnrolled'])
                self.assertTrue(ap.blocks_models(st))  # no start --model / switch
                self.assertIsNone(ap.refusal(st, model_change=False))  # restart allowed
                self.assertFalse(st['cantTakeCommands'])

    def test_unknown_phase_is_hands_off(self):
        self.home.enrolled()
        st = self.state(daemon('rebalancing'))
        self.assertEqual((st['phase'], st['owner']), ('unknown', 'autopilot'))
        self.assertIsInstance(ap.refusal(st, model_change=False), ap.AutopilotOwns)

    def test_cant_take_commands_on_0_9_15_only(self):
        self.home.write('[backend]\nmodel = "a"\n')
        for version, broken in (('0.9.15', True), ('v0.9.15', True), (' 0.9.15 ', True),
                                ('0.9.16', False), ('0.9.17', False), ('0.9.14', False), (None, False)):  # fmt: skip
            with self.subTest(version=version):
                raw = daemon('off', enabled=False, version=version)
                st = self.state(raw)
                self.assertEqual(st['cantTakeCommands'], broken)
                error = ap.refusal(st, model_change=False)
                if broken:
                    self.assertIsInstance(error, ap.DarkbloomCantTakeCommands)
                    self.assertEqual(
                        str(error),
                        'Darkbloom 0.9.15 can’t take commands from other apps. 0.9.16 fixes this '
                        'and installs automatically.',
                    )
                    self.assertEqual(error.payload()['code'], 'darkbloom-0.9.15')
                else:
                    self.assertIsNone(error)

    def test_a_dead_0_9_15_takes_commands(self):
        # No live process: `start`/`restart` need no drain control (ServiceDrain.swift:26-35).
        self.home.write('[backend]\nmodel = "a"\n')
        st = self.state(daemon('off', version='0.9.15', enabled=False, written=NOW - 600))
        self.assertTrue(st['stale'])
        self.assertFalse(st['cantTakeCommands'])
        self.assertIsNone(ap.refusal(st))

    def test_config_path_from_launch_options_and_daemon_state(self):
        other = self.home.path / 'custom/provider.toml'
        other.parent.mkdir(parents=True)
        other.write_text(SECTION.format(enabled='true', paused='false', revision=REVISION, private=''))
        raw = daemon('off', enabled=False)
        self.assertIsNone(ap.state(raw, self.home.path, (), now=NOW)['configEnrolled'])  # not found
        self.assertTrue(ap.state(raw, self.home.path, ('--config', str(other)), now=NOW)['enrolled'])
        raw['config_path'] = str(other)  # a daemon writing now says which file it loaded
        self.assertTrue(ap.state(raw, self.home.path, (), now=NOW)['configEnrolled'])
        self.assertIsNone(ap.state(raw, self.home.path, (), now=NOW + 600)['configEnrolled'])

    def test_saved_selection(self):
        self.home.write('[backend]\nmodel = "x"\nenabled_models = ["y", "z"]\n')
        self.assertEqual(self.state(daemon('off', enabled=False))['savedSelection'], ['y', 'z'])
        self.home.write('[backend]\nmodel = "x"\n')
        self.assertEqual(self.state(daemon('off', enabled=False))['savedSelection'], ['x'])
        self.home.write('[provider]\nname = "m"\n')
        self.assertIsNone(self.state(daemon('off', enabled=False))['savedSelection'])


class TomlReaderTests(unittest.TestCase):
    TEXT = (
        '# provider.toml\n[backend]\nmodel = "a" # saved\nenabled_models = [ "a", \'b\' ]\n'
        'idle_timeout_mins = 0\nratio = 0.5\nbig = 1_000\n\n'
        # TOML 1.0 (tomllib in the bundled Python 3.12) forbids a dotted key and a header for one table.
        '[backend.model_autopilot]\nenabled = true\nconsent_recorded = true\nselected_models = [\n  "a", # one\n'
        '  "b",\n]\nrevision = "r\\u00e9v"\n\n[coordinator]\nurl = "wss://x/ws#frag"\n'
        'private_only = false\ninline = { a = 1, b = "two" }\n[[schedule.windows]]\ndays = ["mon"]\n'
        '[[schedule.windows]]\ndays = ["tue"]\n'
    )

    def test_fallback_reader_matches_tomllib(self):
        with patch.object(ap, 'tomllib', None):
            data = ap.parse_toml(self.TEXT)
        self.assertEqual(data['backend']['model'], 'a')
        self.assertEqual(data['backend']['enabled_models'], ['a', 'b'])
        self.assertEqual((data['backend']['ratio'], data['backend']['big']), (0.5, 1000))
        section = data['backend']['model_autopilot']
        self.assertEqual(section, {'enabled': True, 'consent_recorded': True,
                                   'selected_models': ['a', 'b'], 'revision': 'rév'})  # fmt: skip
        self.assertEqual(data['coordinator']['url'], 'wss://x/ws#frag')
        self.assertEqual(data['coordinator']['inline'], {'a': 1, 'b': 'two'})
        self.assertEqual([w['days'] for w in data['schedule']['windows']], [['mon'], ['tue']])
        if ap.tomllib is not None:
            self.assertEqual(data, ap.tomllib.loads(self.TEXT))

    def test_small_reader_takes_over_when_tomllib_refuses(self):
        # A dotted key plus a header for the same table: strict TOML 1.0 refuses it, Autopilot
        # state must still read instead of turning unknown.
        text = '[backend]\nmodel = "a"\nmodel_autopilot.enabled = true\n\n[backend.model_autopilot]\nconsent_recorded = true\n'

        class Strict:
            class TOMLDecodeError(ValueError):
                pass

            @classmethod
            def loads(cls, _text):
                raise cls.TOMLDecodeError('dotted key and header for one table')

        with patch.object(ap, 'tomllib', Strict):
            data = ap.parse_toml(text)
        self.assertEqual(data['backend']['model_autopilot'], {'enabled': True, 'consent_recorded': True})
        if ap.tomllib is not None:
            with self.assertRaises(ap.tomllib.TOMLDecodeError):
                ap.tomllib.loads(text)
            self.assertEqual(ap.parse_toml(text)['backend']['model_autopilot']['enabled'], True)

    def test_fallback_reader_refuses_what_it_does_not_know(self):
        with patch.object(ap, 'tomllib', None):
            for bad in ('[backend\n', 'model = \n', 'model = "a" b\n', 'x = [1, 2\n', 'x = "open\n'):
                with self.subTest(bad=bad), self.assertRaises(Exception):
                    ap.parse_toml(bad)

    def test_detector_works_on_either_reader(self):
        home = Home()
        try:
            home.enrolled()
            for reader in ({ap.tomllib} - {None}) | {None}:
                with patch.object(ap, 'tomllib', reader):
                    st = ap.state(daemon('shadow', observe_only=True), home.path, (), now=NOW)
                    self.assertEqual((st['configEnrolled'], st['phase']), (True, 'shadow'))
        finally:
            home.close()


class ClassifyTests(unittest.TestCase):
    def test_exact_v0_9_15_strings(self):
        self.assertEqual(ap.classify(ENROLLED_ERROR), 'autopilot-enrolled')
        self.assertEqual(ap.classify(DRAIN_ERROR), 'drain-control')
        self.assertEqual(ap.classify(SWITCH_IDENTITY_ERROR), 'drain-control')
        self.assertEqual(ap.classify(SWITCH_BUSY_ERROR), 'switch-busy')
        self.assertEqual(ap.classify(UNVERIFIED_ERROR), 'autopilot-enrolled')  # 0.9.18
        self.assertIsInstance(ap.classified(UNVERIFIED_ERROR, {'phase': 'shadow'}), ap.AutopilotOwns)
        self.assertEqual(ap.classify(ENROLLED_ERROR.encode()), 'autopilot-enrolled')
        for other in ('', None, 'Error: Unknown option \'--all\'', 'No models selected.',
                      'Error: Another model switch is still running.', b'\xff\xfe', 42):  # fmt: skip
            self.assertIsNone(ap.classify(other))

    def test_only_the_first_2_kb_is_read(self):
        self.assertIsNone(ap.classify('x' * 4096 + ENROLLED_ERROR))
        self.assertEqual(ap.classify('x' * 100 + ENROLLED_ERROR), 'autopilot-enrolled')

    def test_wrapped_lines_still_match(self):
        self.assertEqual(ap.classify('Error: Autopilot advertises downloaded network models; use\n'
                                     '  --no-autopilot with --model'), 'autopilot-enrolled')  # fmt: skip

    def test_classified_errors_are_nothing_sent(self):
        st = {'phase': 'shadow', 'version': '0.9.16'}
        error = ap.classified(ENROLLED_ERROR, st)
        self.assertIsInstance(error, ap.AutopilotOwns)
        self.assertIsInstance(error, ap.NothingSent)
        self.assertIsInstance(error, ap.ExternalChange)
        self.assertIsInstance(error, ValueError)  # a user path's refusal reaches the page
        self.assertIsInstance(ap.DarkbloomCantTakeCommands(), ValueError)
        self.assertEqual(error.payload(), {'code': 'autopilot', 'phase': 'shadow',
                                           'choices': ['disable', 'keep'], 'error': str(error)})  # fmt: skip
        self.assertNotIn('--no-autopilot', str(error))  # the raw text is never shown
        self.assertIsInstance(ap.classified(SWITCH_BUSY_ERROR, st), ap.AutopilotOwns)
        drain = ap.classified(DRAIN_ERROR, {'version': '0.9.15'})
        self.assertIsInstance(drain, ap.DarkbloomCantTakeCommands)
        self.assertIn('0.9.16 fixes this', str(drain))
        other = ap.classified(DRAIN_ERROR, {'version': '0.9.8'})
        self.assertIsInstance(other, ap.DarkbloomCantTakeCommands)
        self.assertNotIn('0.9.16', str(other))
        self.assertIsNone(ap.classified('Error: boom', st))

    def test_a_held_update_lock_is_nothing_sent_and_names_its_holder(self):
        held = lock_busy_error('background-auto-update')
        self.assertEqual(ap.classify(held), 'lock-busy')
        self.assertEqual(ap.classify(held.encode()), 'lock-busy')
        # As quoted in Darkbloom's Slack (Oct 22), without the quote marks.
        quoted = 'Error: lockBusy(reason: another update operation owns the lock'
        self.assertEqual(ap.classify(quoted), 'lock-busy')
        self.assertEqual(ap.lock_holder(held), 'background-auto-update')
        error = ap.classified(held, {'phase': 'shadow', 'version': '0.9.18'})
        self.assertIsInstance(error, ap.DarkbloomBusy)
        self.assertIsInstance(error, ap.REFUSED)
        self.assertIsInstance(error, ap.NothingSent)
        self.assertIsInstance(error, ValueError)  # a user path's refusal reaches the page
        self.assertEqual(
            str(error),
            'Darkbloom was busy with its automatic update, so it took no command from BloomGauge. '
            'Nothing changed.',
        )
        self.assertEqual(
            error.payload(),
            {'code': 'darkbloom-busy', 'operation': 'background-auto-update', 'error': str(error)},
        )
        self.assertEqual(ap.payload(error), error.payload())
        for operation, words in (
            ('provider-lifecycle', 'another start, stop or restart'),
            ('provider-model-switch', 'a model switch'),
            ('watchdog-recovery-after-stale-owner', 'its watchdog'),
            ('manual-install', 'an update'),
            ('provider-instance', 'another task'),
        ):
            self.assertIn('busy with %s,' % words, str(ap.classified(lock_busy_error(operation))))
        bare = ap.classified(
            'Error: lockBusy(reason: "another update operation owns the lock", owner: nil)'
        )
        self.assertIsNone(bare.operation)
        self.assertIn('busy with another task,', str(bare))
        for other in (None, 42, b'\xff', 'Error: boom', 'owns the lock (pid x, up)', DRAIN_ERROR):
            self.assertIsNone(ap.lock_holder(other))
        self.assertIsNone(ap.lock_holder('x' * 4096 + held))  # only the first 2 KB is read

    def test_optimizer_shares_the_same_exception_classes(self):
        import optimizer

        self.assertIs(optimizer.NothingSent, ap.NothingSent)
        self.assertIs(optimizer.ExternalChange, ap.ExternalChange)


class WordsTests(unittest.TestCase):
    def test_operation_words(self):
        self.assertEqual(ap.operation_words({'reason': 'demand'}), 'demand is up')
        self.assertEqual(ap.operation_words({'reason': 'bootstrap'}), 'first model for this Mac')
        self.assertEqual(ap.operation_words({'reason': 'protected_floor'}), 'keeping enough Macs warm')
        self.assertEqual(ap.operation_words({'reason': 'idle_surplus'}), 'no demand for an hour')
        for other in ({'reason': 'coordinator placement'}, {}, None, 'x'):
            self.assertIsNone(ap.operation_words(other))

    def test_no_terminal_commands_in_user_text(self):
        texts = [ap.refusal_text(p, r) for p in ap.PHASES + ('unknown', None) for r in (False, True)]
        texts += [ap.words({'phase': p}) or '' for p in ap.PHASES + ('unknown',)]
        texts += [str(ap.DarkbloomCantTakeCommands()), str(ap.classified(DRAIN_ERROR, {'version': '0.9.8'}))]
        texts += [str(ap.DarkbloomBusy(operation)) for operation in (*ap.LOCK_HOLDERS, None)]
        for text in texts:
            self.assertNotIn('`', text)
            self.assertNotIn('darkbloom ', text)  # a command is lower case; the name is not
            self.assertNotIn('Terminal', text)

    def test_one_sentence_per_phase(self):
        texts = {}
        for phase in ap.PHASES + ('unknown',):
            st = {'phase': phase, 'selected': ['a', 'b', 'c'],
                  'operation': {'reason': 'demand', 'target': 'qwen'}}  # fmt: skip
            texts[phase] = ap.words(st)
            self.assertTrue(texts[phase].endswith('.'), phase)
        self.assertEqual(len(set(texts.values())), len(texts))
        self.assertIn('3 downloaded models', texts['shadow'])
        self.assertIn('Nothing moves yet', texts['shadow'])
        self.assertNotIn('manages', texts['shadow'])  # shadow users aren't told Autopilot picks
        self.assertEqual(texts['transitioning'], 'Darkbloom Autopilot is loading qwen: demand is up.')
        self.assertEqual(texts['paused'], 'Darkbloom Autopilot is paused: models stay as they are.')
        self.assertIsNone(ap.words({'phase': None}))


class RefusalTests(unittest.TestCase):
    def test_model_changes_refused_in_every_enrolled_phase(self):
        for phase in ('shadow', 'waiting', 'active', 'paused'):
            st = {'enrolled': True, 'phase': phase, 'owner': ap.OWNERS[phase]}
            error = ap.refusal(st)
            self.assertIsInstance(error, ap.AutopilotOwns, phase)
            self.assertEqual(error.payload()['choices'], ['disable', 'keep'])
            self.assertEqual(ap.user_refusal(st)['code'], 'autopilot')
            self.assertIn('Autopilot card in Models', str(error))
            self.assertNotIn('`', str(error))  # no Terminal command for the user (Andrew, Oct 1)
            # `darkbloom restart` keeps enrollment: allowed unless a command runs.
            self.assertIsNone(ap.refusal(st, model_change=False), phase)

    def test_only_active_says_autopilot_chooses(self):
        # Darkbloom 0.9.18: shadow records proposed changes, it activates none (BK Main, Oct 8).
        self.assertIn('manages which models are loaded', ap.refusal_text('active'))
        for phase in ('shadow', 'waiting', 'paused', 'unknown', None):
            text = ap.refusal_text(phase)
            self.assertNotIn('chooses', text, phase)
            self.assertIn('won’t accept model changes and BloomGauge sent none', text, phase)
        for phase in ('shadow', 'waiting'):
            self.assertIn('It moves no models yet', ap.refusal_text(phase), phase)
            self.assertNotIn('%s mode' % phase, ap.refusal_text(phase), phase)

    def test_cant_take_commands_wins(self):
        st = {'enrolled': True, 'phase': 'shadow', 'cantTakeCommands': True, 'version': '0.9.15'}
        self.assertIsInstance(ap.refusal(st), ap.DarkbloomCantTakeCommands)
        self.assertEqual(ap.user_refusal(st, False)['code'], 'darkbloom-0.9.15')

    def test_unsafe_flags(self):
        for argv in (['db', 'start', '--no-autopilot', '--model', 'a'], ['db', 'start', '--autopilot'],
                     ['db', 'restart', '--force'], ['db', 'start', '--Autopilot=1']):  # fmt: skip
            self.assertIsNotNone(ap.unsafe_argv(argv), argv)
        for argv in (['db', 'start', '--model', 'a', '--config', '/x/provider.toml'], ['db', 'restart'],
                     ['/path/autopilot/darkbloom', 'restart']):  # fmt: skip
            self.assertIsNone(ap.unsafe_argv(argv), argv)

    def test_payload_only_for_refusals(self):
        self.assertIsNone(ap.payload(ValueError('x')))
        self.assertEqual(ap.payload(ap.DarkbloomCantTakeCommands())['code'], 'darkbloom-0.9.15')


class OptimizerCommandTests(unittest.TestCase):
    """Optimizer.command() (the one `start --model` path) and Optimizer.restart_service()."""

    def setUp(self):
        import threading
        from unittest.mock import Mock

        from history import History
        from optimizer import Optimizer

        self.home = Home()
        self.h = History(':memory:')
        self.runner = Mock(return_value=subprocess.CompletedProcess([], 0, stdout=None, stderr=b''))
        self.o = Optimizer(self.h, Mock(), self.home.path, threading.Event(), self.runner)
        self.now = time.time()
        self.raw = daemon('off', enabled=False, written=self.now)
        self.o.read_state = Mock(side_effect=lambda: self.raw)
        self.o.raw = self.raw

    def tearDown(self):
        self.h.close()
        self.home.close()

    def argvs(self):
        return [c.args[0] for c in self.runner.call_args_list]

    def test_enrolled_in_any_phase_sends_no_start(self):
        self.home.enrolled()
        for phase, fields in (('shadow', dict(observe_only=True)), ('waiting', {}),
                              ('active', dict(active=True)), ('paused', dict(paused=True))):  # fmt: skip
            with self.subTest(phase=phase):
                self.raw = daemon(phase, written=self.now, **fields)
                with self.assertRaises(ap.AutopilotOwns) as caught:
                    self.o.command('a', [], {})
                self.assertEqual(caught.exception.payload()['phase'], phase)
        self.runner.assert_not_called()
        self.assertNotIn('providerCommand', self.o.state)

    def test_m5_ultra_config_off_daemon_enrolled_sends_no_start(self):
        # Oct 8 report: Manager sent `start --model` under a live 0.9.18 Autopilot and got
        # startup-command / provider-changed. Now it stands down before sending anything.
        self.home.enrolled(enabled=False)
        self.raw = daemon('waiting', version='0.9.18', written=self.now)
        with self.assertRaises(ap.AutopilotOwns):
            self.o.command('a', [], {})
        self.runner.assert_not_called()
        self.assertNotIn('providerCommand', self.o.state)

    def test_just_turned_off_by_bloomgauge_the_pick_goes_out(self):
        self.home.enrolled(enabled=False, revision='rev-off')
        self.raw = daemon('shadow', observe_only=True, written=self.now)
        ap.note_own_disable('rev-off', time.time())
        try:
            self.o.command('b', [], {})
        finally:
            ap._own_disable.clear()
        self.assertEqual(self.runner.call_args.args[0][1:], ['start', '--model', 'b'])

    def test_enrolled_with_the_daemon_down_sends_no_start(self):
        self.home.enrolled()
        self.raw = daemon('shadow', observe_only=True, written=self.now - 7200)
        with self.assertRaises(ap.AutopilotOwns):
            self.o.command('a', [], {})
        self.runner.assert_not_called()

    def test_0_9_15_sends_nothing_at_all(self):
        self.home.write('[backend]\nmodel = "a"\n')
        self.raw = daemon('off', version='0.9.15', enabled=False, written=self.now)
        with self.assertRaises(ap.DarkbloomCantTakeCommands):
            self.o.command('a', [], {})
        with self.assertRaises(ap.DarkbloomCantTakeCommands):
            self.o.restart_service('test', 'why')
        self.runner.assert_not_called()

    def test_not_enrolled_starts_as_before_with_stderr_captured(self):
        self.home.write('[backend]\nmodel = "a"\n')
        self.o.command('b', ['--local-endpoint'], {})
        call = self.runner.call_args
        self.assertEqual(call.args[0][1:], ['start', '--local-endpoint', '--model', 'b'])
        self.assertEqual(call.kwargs['stderr'], subprocess.PIPE)
        self.assertEqual(call.kwargs['stdout'], subprocess.DEVNULL)
        self.assertTrue(call.kwargs['check'])
        self.assertEqual(self.o.state['providerCommand']['action'], 'start')
        # A 0.9.14 Mac with a section left over from 0.9.15 is not enrolled.
        self.home.enrolled()
        self.raw = {'version': '0.9.14', 'written_at': self.now, 'advertised_models': ['a']}
        self.o.command('b', [], {})
        self.assertEqual(self.runner.call_count, 2)

    def test_darkbloom_refusal_maps_to_nothing_sent(self):
        self.home.write('[backend]\nmodel = "a"\n')
        self.o.note_command('stop', 'a', at=123)
        for stderr, error in ((ENROLLED_ERROR, ap.AutopilotOwns), (DRAIN_ERROR.encode(), ap.DarkbloomCantTakeCommands)):
            self.runner.side_effect = subprocess.CalledProcessError(64, ['x'], stderr=stderr)
            with self.assertRaises(error) as caught:
                self.o.command('b', [], {})
            self.assertIsInstance(caught.exception, ap.NothingSent)
            self.assertIsNone(caught.exception.__cause__)
            self.assertEqual(self.o.state['providerCommand'], {'at': 123, 'action': 'stop', 'model': 'a'})
        self.runner.side_effect = subprocess.CalledProcessError(1, ['x'], stderr='Error: secret /Users/x path')
        with self.assertRaises(subprocess.CalledProcessError) as caught:
            self.o.command('b', [], {})
        self.assertIsNone(caught.exception.stderr)  # never logged raw or reported
        self.assertEqual(self.o.state['providerCommand']['action'], 'start')

    def test_no_autopilot_flag_or_force_ever_goes_out(self):
        self.home.write('[backend]\nmodel = "a"\n')
        for flag in ('--no-autopilot', '--autopilot', '--force'):
            with self.assertRaises(ValueError):
                self.o.command('a', [flag], {})
        self.runner.assert_not_called()
        self.o.command('a', ['--config', str(self.home.toml)], {})
        self.o.restart_service('test', 'why')
        for argv in self.argvs():
            self.assertFalse([a for a in argv if 'autopilot' in a.lower() or a == '--force'], argv)

    def test_restart_service_keeps_enrollment(self):
        self.home.enrolled()
        for phase, fields in (('shadow', dict(observe_only=True)), ('waiting', {}),
                              ('active', dict(active=True)), ('paused', dict(paused=True))):  # fmt: skip
            self.raw = daemon(phase, written=self.now, **fields)
            self.o.restart_service('test', 'why')
        self.assertEqual(self.argvs(), [[str(self.o.binary), 'restart']] * 4)
        call = self.runner.call_args
        self.assertEqual(call.kwargs['timeout'], 600 + 180 + 60)
        self.assertEqual(call.kwargs['stderr'], subprocess.PIPE)
        self.assertEqual(self.o.state['providerCommand']['action'], 'restart')
        self.assertEqual(self.o.state['providerCommand']['model'], 'a')  # the saved selection

    def test_a_force_restart_is_the_one_force_and_keeps_enrollment(self):
        """Oct 20: a person's Force restart of a request that may be stuck (Optimizer.force_restart)
        is `restart --force`: the same launch agent, provider.toml and enrollment, no model or
        Autopilot flag. Nothing else in BloomGauge passes --force."""
        self.home.enrolled()
        self.raw = daemon('active', written=self.now, active=True)
        self.o.restart_service('test', 'why', force=True)
        self.assertEqual(self.argvs(), [[str(self.o.binary), 'restart', '--force']])
        self.assertEqual(self.runner.call_args.kwargs['timeout'], 15 + 180 + 60)
        self.assertEqual(self.o.state['providerCommand']['action'], 'restart')

    def test_restart_service_waits_for_a_running_autopilot_command(self):
        self.home.enrolled()
        for phase, fields in (('transitioning', dict(active=True, active_command_id='c')),
                              ('recovering', dict(active_command_id='c'))):  # fmt: skip
            self.raw = daemon(phase, written=self.now, **fields)
            with self.assertRaises(ap.AutopilotOwns) as caught:
                self.o.restart_service('test', 'why')
            self.assertEqual(caught.exception.payload()['choices'], [])
        self.runner.assert_not_called()


def enroll(home, raw, phase='shadow', version='0.9.16', **fields):
    """Write an enrolled provider.toml under `home` and give `raw` (daemon-state) its snapshot."""
    toml = pathlib.Path(home) / '.config/darkbloom/provider.toml'
    toml.parent.mkdir(parents=True, exist_ok=True)
    toml.write_text(SECTION.format(enabled='true', paused='false', revision=REVISION, private=''))
    fields = fields or ({'observe_only': True} if phase == 'shadow' else {})
    raw.update(version=version, autopilot_phase=phase)
    raw.pop('autopilot', None)
    raw['autopilot' if version == '0.9.15' else 'autopilot_state'] = snapshot(**fields)
    return raw


class SwitchFlowTests(unittest.TestCase):
    """optimizer.switch(): refused up front under Autopilot, never a failed switch."""

    setUp = test_optimizer.ControllerTests.setUp
    tearDown = test_optimizer.ControllerTests.tearDown
    manual_payload = test_optimizer.ControllerTests.manual_payload

    def events(self):
        return [r[0] for r in self.h.db.execute('SELECT kind FROM opt_events ORDER BY id')]

    def test_queued_pick_refused_after_enrolling_sends_nothing(self):
        self.o.manual_action(self.manual_payload())  # queued before the Mac enrolled
        enroll(self.o.home, self.raw)
        self.o.read_state.return_value = copy.deepcopy(self.raw)
        self.o.runner.reset_mock()
        self.o.verify_started = Mock(return_value=True)
        self.o.switch('a', 'b', 'acct', self.live['device'])
        self.assertEqual([c for c in self.o.runner.call_args_list if c.args[0][1:2] == ['start']], [])
        result = self.o.state['manualResult']
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(result['refusal']['code'], 'autopilot')
        self.assertEqual(result['refusal']['choices'], ['disable', 'keep'])
        self.assertNotIn('lastSwitchFailure', self.o.state)
        self.assertEqual(self.o.state['lastSwitchResult']['outcome'], 'deferred')
        self.assertEqual(self.o.state['mode'], 'observe')
        self.assertNotIn('pending', self.o.state)
        self.assertIsNone(self.o.state.get('requestedModel'))
        self.assertIn('switch-deferred', self.events())
        self.assertNotIn('failed', self.events())
        self.assertNotIn('switching', self.events())

    def test_manager_move_under_autopilot_keeps_the_manager_on(self):
        enroll(self.o.home, self.raw, phase='active', active=True)
        self.o.read_state.return_value = copy.deepcopy(self.raw)
        self.o.state.update(mode='demand', requestedKind='demand',
                            pending={'kind': 'demand', 'model': 'b', 'demandKind': 'excursion'})  # fmt: skip
        self.o.runner.reset_mock()
        self.o.switch('a', 'b', 'acct', self.live['device'])
        self.assertEqual(self.o.runner.call_count, 0)
        self.assertEqual(self.o.state['mode'], 'demand')
        self.assertNotIn('lastSwitchFailure', self.o.state)
        self.assertNotIn('failed', self.events())

    def test_restore_waits_under_autopilot_without_guardian(self):
        # A queued restore would dispatch here; without Guardian's step-back the hold in the
        # dispatch still stops it: no worker, no event.
        self.o.guardian = None
        self.o.idle_since = self.now - 30
        self.o.switch = Mock()
        self.o.state.update(requestedModel='b', requestedKind='restore', requestedAt=self.now)
        self.o.raw = enroll(self.o.home, copy.deepcopy(self.o.raw))
        self.o.read_state.return_value = copy.deepcopy(self.o.raw)
        self.o.tick(self.now)
        self.o.switch.assert_not_called()
        self.assertNotIn('pending', self.o.state)
        self.assertEqual(self.o.state['requestedModel'], 'b')
        self.assertIn('Darkbloom Autopilot', self.o.detail)

    def test_live_0_9_15_sends_nothing_and_says_why(self):
        self.o.manual_action(self.manual_payload())
        self.raw['version'] = '0.9.15'
        self.o.read_state.return_value = copy.deepcopy(self.raw)
        self.o.runner.reset_mock()
        self.o.switch('a', 'b', 'acct', self.live['device'])
        self.assertEqual(self.o.runner.call_count, 0)
        self.assertEqual(self.o.state['manualResult']['refusal']['code'], 'darkbloom-0.9.15')
        self.assertIn('0.9.16 fixes this', self.o.state['manualResult']['detail'])

    def test_manual_switch_request_refused_up_front(self):
        enroll(self.o.home, self.raw)
        self.o.read_state.return_value = copy.deepcopy(self.raw)
        with self.assertRaises(ap.AutopilotOwns) as caught:
            self.o.manual_action(self.manual_payload(), 'phone')
        self.assertEqual(caught.exception.payload()['phase'], 'shadow')
        self.assertIsNone(self.o.state.get('requestedModel'))
        self.o.runner.assert_not_called()

    def test_prewarm_never_loads_a_model_while_autopilot_moves_or_freezes_them(self):
        self.o.tick_prewarm = Optimizer.tick_prewarm.__get__(self.o)
        self.o.warmup = {}
        self.o.served_warm = Mock(return_value=False)
        self.o.prewarm_reason = Mock(return_value='Waiting for a test reason.')
        for phase, fields, warm, skipped in (
            ('active', {'active': True}, [], True),  # cold: the local request would load it
            ('paused', {'paused': True}, [], True),
            ('active', {'active': True}, ['a'], False),  # loaded: only proves readiness
            ('paused', {'paused': True}, ['a'], False),
            ('recovering', {'active_command_id': 'c'}, ['a'], True),  # 503s while it changes
            ('transitioning', {'active': True, 'active_command_id': 'c'}, ['a'], True),
            ('shadow', {'observe_only': True}, [], False),  # Darkbloom's own loading applies
        ):
            with self.subTest(phase=phase, warm=warm):
                self.o.warmup = {}
                self.o.prewarm_reason.reset_mock()
                self.o.raw = enroll(self.o.home, copy.deepcopy(self.raw), phase, **fields)
                self.o.raw.update(written_at=time.time(), warm_models=warm)
                self.assertFalse(self.o.tick_prewarm(time.time()))
                self.assertEqual(self.o.prewarm_reason.called, not skipped)
                self.assertIsNone(self.o.warmup_worker)
        self.o.raw = {**self.raw, 'version': '0.9.15', 'written_at': time.time()}
        self.o.prewarm_reason.reset_mock()
        self.assertFalse(self.o.tick_prewarm(time.time()))
        self.o.prewarm_reason.assert_not_called()

    def test_manager_restore_sends_no_start_while_enrolled(self):
        from demand_optimizer import policy

        enroll(self.o.home, self.raw, phase='waiting')
        self.raw['written_at'] = time.time()
        self.o.read_state.return_value = copy.deepcopy(self.raw)
        self.o.state.update(mode='demand', demandPolicy=policy(), pending={
            'kind': 'manager-restore', 'model': 'a', 'session': session_key(self.raw), 'at': time.time(),
        })  # fmt: skip
        self.o.runner.reset_mock()
        with patch('manager.matching_process', return_value=True):
            self.o.manager.restore('a', 'watchdog', 'acct', self.live['device'], time.time() - 600)
        starts = [c for c in self.o.runner.call_args_list if c.args[0][1:2] in (['start'], ['restart'])]
        self.assertEqual(starts, [])
        m = self.o.state['manager']
        self.assertIn('Darkbloom Autopilot', m.get('restoreBlocker') or '')
        self.assertNotIn('lastSwitchResult', self.o.state)  # nothing was attempted
        self.assertNotIn('failed', self.events())

    def test_local_warm_up_deferred_while_autopilot_owns_the_models(self):
        from prewarm import WarmupDeferred

        raw = enroll(self.o.home, copy.deepcopy(self.raw), 'active', active=True)
        raw['warm_models'] = []  # cold: the local request would load it behind Autopilot's back
        self.o.read_state.return_value = copy.deepcopy(raw)
        self.o.read_options = Mock(return_value=('a', ['--local-endpoint'], {}))
        with self.assertRaises(WarmupDeferred) as caught:
            self.o.perform_prewarm('a', raw, ['--local-endpoint'])
        self.assertEqual(caught.exception.code, 'autopilot')
        self.assertEqual(self.o.warmup['status'], 'waiting')


class ProviderControlAutopilotTests(unittest.TestCase):
    """The model controls (provider_control.py) on an enrolled Mac and on a live 0.9.15."""

    setUp = test_provider_control.ProviderTests.setUp
    tearDown = test_provider_control.ProviderTests.tearDown
    write_plist = test_provider_control.ProviderTests.write_plist
    payload = test_provider_control.ProviderTests.payload
    dispatch = test_provider_control.ProviderTests.dispatch

    def run_cli(self, args, **kw):
        if args[1:3] == ['models', 'list']:
            return Mock(stdout=json.dumps({'models': self.o.local}))
        if args[1] == 'stop':
            self.process.return_value = False
            self.o.service_disabled.return_value = True
        if args[1] in ('start', 'restart'):
            self.raw.update(pid=124, started_at=self.now + 1, written_at=time.time())
            self.process.return_value = True
            self.o.service_disabled.return_value = False
        return Mock(returncode=0)

    def calls(self):
        """Every `darkbloom` command but the read-only model list."""
        return [
            c.args[0][1:]
            for c in self.o.runner.call_args_list
            if c.args[0][0] == str(self.o.binary) and c.args[0][1:2] != ['models']
        ]

    def enrolled(self, **kw):
        enroll(self.o.home, self.raw, **kw)
        self.o.runner.side_effect = self.run_cli

    def stopped(self):
        self.process.return_value = False
        self.o.service_disabled.return_value = True
        self.o.live['provider']['online'] = False
        self.raw['written_at'] = time.time() - 600  # a stopped daemon's last file

    def test_start_on_an_enrolled_mac_runs_darkbloom_restart(self):
        self.enrolled()
        self.stopped()
        view = self.p.snapshot()
        self.assertTrue(view['canStart'])
        self.assertEqual(view['autopilot']['start'], 'restart')
        self.assertIn('Darkbloom Autopilot still on', view['detail'])
        self.assertNotIn('`', view['detail'])
        result = self.dispatch(self.payload('provider-start'))
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual(self.calls(), [['restart']])

    def test_start_with_three_enrolled_models_needs_no_model(self):
        self.args = ['--model', 'a', '--model', 'b', '--model', 'c', '--local-endpoint']
        self.write_plist()
        self.enrolled()
        self.stopped()
        self.assertIsNone(self.p.snapshot()['model'])
        self.assertTrue(self.p.snapshot()['canStart'])
        self.assertEqual(self.dispatch(self.payload('provider-start'))['status'], 'completed')
        self.assertEqual(self.calls(), [['restart']])

    def test_endpoint_setup_refused_with_the_code(self):
        self.args.remove('--local-endpoint')
        self.write_plist()
        self.enrolled()
        view = self.p.snapshot()
        self.assertFalse(view['canEnableEndpoint'])
        self.assertEqual(view['autopilot']['refusal']['code'], 'autopilot')
        with self.assertRaises(ap.AutopilotOwns):
            self.p.action(self.payload('provider-endpoint'), 'mac')
        self.assertEqual(self.calls(), [])

    def test_stop_keeps_working_while_enrolled(self):
        self.enrolled()
        self.assertTrue(self.p.snapshot()['canStop'])
        self.assertEqual(self.dispatch(self.payload('provider-stop'))['status'], 'completed')
        self.assertEqual(self.calls(), [['stop']])

    def test_live_0_9_15_takes_no_command_from_the_controls(self):
        self.raw['version'] = '0.9.15'
        view = self.p.snapshot()
        self.assertFalse(view['canStop'] or view['canStart'] or view['canEnableEndpoint'])
        self.assertIn('0.9.15 can’t take commands', view['detail'])
        with self.assertRaises(ap.DarkbloomCantTakeCommands) as caught:
            self.p.action(self.payload('provider-stop'), 'mac')
        self.assertEqual(caught.exception.payload()['code'], 'darkbloom-0.9.15')
        self.assertEqual(self.calls(), [])

    def test_on_refused_while_enrolled(self):
        self.enrolled()
        control = self.o.automatic_control
        view = control.projection(time.time())
        self.assertFalse(view['automatic']['canEnable'])
        blocker = view['automatic']['blocker']
        self.assertEqual((blocker['code'], blocker['action'], blocker['phase']), ('autopilot', 'manual', 'shadow'))
        self.assertEqual(blocker['choices'], ['disable', 'keep'])
        self.assertEqual(view['autopilot']['phase'], 'shadow')
        data = {'action': 'set-automatic', 'enabled': True, 'requestId': str(uuid.uuid4()),
                'expectedControl': view['controlVersion']}  # fmt: skip
        with self.assertRaises(ap.AutopilotOwns) as caught:
            control.action(data, 'mac')
        self.assertEqual(caught.exception.payload()['phase'], 'shadow')
        self.assertEqual(self.calls(), [])

    def test_on_from_stopped_refused_on_live_0_9_15(self):
        self.raw['version'] = '0.9.15'
        view = self.o.automatic_control.projection(time.time())
        self.assertEqual(view['automatic']['blocker']['code'], 'darkbloom-0.9.15')
        self.assertEqual(view['automatic']['blocker']['action'], 'upgrade')

    def test_pick_and_rows_refused_with_the_code(self):
        self.enrolled()
        v = self.p.inspect()
        data = {'action': 'select', 'requestId': str(uuid.uuid4()), 'model': 'a',
                'expectedProvider': v['version'], 'expectedSession': 'x' * 8, 'verifyRuntime': False}  # fmt: skip
        with self.assertRaises(ap.AutopilotOwns) as caught:
            self.o.manual_selection.admit(data, 'mac')
        self.assertEqual(caught.exception.payload()['code'], 'autopilot')
        rows = self.o.manual_selection.rows(v, 'mac', self.o.live, self.raw, self.o.state, time.time())
        self.assertTrue(rows)
        for row in rows:
            self.assertFalse(row['canStart'] or row['canSwitch'])
            self.assertIn('Darkbloom Autopilot', row['switchReason'])
        self.assertEqual(self.calls(), [])


class SetupStartTests(unittest.TestCase):
    """darkbloom_setup.start_command: restart (or a plain start) on an enrolled Mac."""

    def setUp(self):
        import types

        import darkbloom_setup

        self.home = Home()
        self.raw = {}
        self.setup = types.SimpleNamespace(
            binary=self.home.path / '.darkbloom/bin/darkbloom', home=self.home.path,
            autopilot_state=lambda: ap.state(self.raw, self.home.path, (), now=time.time()),
        )  # fmt: skip
        self.command = lambda model: darkbloom_setup.DarkbloomSetup.start_command(self.setup, model)
        self.ds = darkbloom_setup

    def tearDown(self):
        self.home.close()

    def test_fresh_mac_keeps_start_with_the_model(self):
        argv, timeout, enrolled = self.command('gemma')
        self.assertEqual(argv[1:], ['start', '--model', 'gemma'])
        self.assertFalse(enrolled)
        self.assertEqual(timeout, self.ds.START_SECONDS)

    def plist(self):
        plist = self.home.path / 'Library/LaunchAgents/io.darkbloom.provider.plist'
        plist.parent.mkdir(parents=True, exist_ok=True)
        plist.write_bytes(b'<plist/>')

    def test_enrolled_mac_restarts_or_starts_its_saved_selection(self):
        enroll(self.home.path, self.raw)  # 0.9.16
        self.raw['written_at'] = time.time() - 3600  # stopped
        # No launch agent on 0.9.16: a bare start selects nothing there; the saved selection
        # (provider.toml [backend] enabled_models) keeps the enrollment.
        argv, timeout, enrolled = self.command('gemma')
        self.assertEqual((argv[1:], enrolled), (['start', '--model', 'a'], True))
        self.assertGreater(timeout, self.ds.START_SECONDS)
        self.plist()
        argv, timeout, enrolled = self.command('gemma')
        self.assertEqual((argv[1:], enrolled), (['restart'], True))
        self.assertFalse([a for a in argv if 'autopilot' in a or a == '--force'])

    def test_enrolled_0_9_15_without_a_launch_agent_plain_starts(self):
        enroll(self.home.path, self.raw, version='0.9.15')
        self.raw['written_at'] = time.time() - 3600  # stopped: a dead 0.9.15 takes commands
        argv, timeout, enrolled = self.command('gemma')
        self.assertEqual((argv[1:], enrolled), (['start'], True))
        self.assertGreater(timeout, self.ds.START_SECONDS)

    def test_consent_without_daemon_state_counts_in_setup(self):
        enroll(self.home.path, {})  # provider.toml only: no daemon-state, no version
        self.raw = {}
        argv, _, enrolled = self.command('gemma')
        self.assertEqual((argv[1:], enrolled), (['start', '--model', 'a'], True))
        self.plist()
        self.assertEqual(self.command('gemma')[0][1:], ['restart'])

    def test_a_0_9_14_with_a_leftover_section_starts_as_before(self):
        enroll(self.home.path, {})
        self.raw = {'version': '0.9.14', 'written_at': time.time() - 3600}
        self.plist()
        argv, timeout, enrolled = self.command('gemma')
        self.assertEqual((argv[1:], enrolled), (['start', '--model', 'gemma'], False))
        self.assertEqual(timeout, self.ds.START_SECONDS)

    def test_saved_selection_must_be_valid_ids(self):
        toml = self.home.path / '.config/darkbloom/provider.toml'
        enroll(self.home.path, self.raw)
        self.raw['written_at'] = time.time() - 3600
        toml.write_text(toml.read_text().replace('enabled_models = ["a"]', 'enabled_models = ["--force", "x/../y"]'))
        argv, _, _ = self.command('gemma')
        self.assertEqual(argv[1:], ['start', '--model', 'gemma'])  # the setup pick instead

    def test_live_0_9_15_refused(self):
        self.raw.update(version='0.9.15', written_at=time.time())
        with self.assertRaises(self.ds.StepFailed) as caught:
            self.command('gemma')
        self.assertEqual(caught.exception.code, 'darkbloom-0.9.15')


class SetupJourneyTests(test_darkbloom_setup.Harness):
    """Setup end to end on fake_darkbloom.SetupDarkbloom (S1b's Darkbloom 0.9.16 fake): an enrolled,
    stopped Mac keeps its enrollment whichever way setup starts it."""

    def test_no_launch_agent_on_0_9_16_starts_the_saved_selection(self):
        from fake_darkbloom import GEMMA

        self.make('no-plist')
        before = self.mac.enroll(GEMMA, version='0.9.16')
        self.mac.plist.unlink()  # no launch agent: `darkbloom restart` has nothing to restart
        self.settle()
        self.agree(model=GEMMA)
        view = self.finish()
        self.assertEqual(view['phase'], 'done', view.get('failure'))
        starts = [c for c in self.cli() if c[:1] in (['start'], ['restart'])]
        self.assertEqual(starts, [['start', '--model', GEMMA]])
        self.assertFalse([a for c in self.cli() for a in c if 'autopilot' in a or a == '--force'])
        after = self.mac.enrollment()
        for key in ('enabled', 'consent_recorded', 'selected_models', 'paused'):
            self.assertEqual(after[key], before[key], key)  # still enrolled, same Autopilot set

    def test_launch_agent_installed_restarts_it(self):
        from fake_darkbloom import GEMMA

        self.make('no-plist')
        before = self.mac.enroll(GEMMA, version='0.9.16')
        self.settle()
        self.agree(model=GEMMA)
        view = self.finish()
        self.assertEqual(view['phase'], 'done', view.get('failure'))
        self.assertEqual([c for c in self.cli() if c[:1] in (['start'], ['restart'])], [['restart']])
        self.assertEqual(self.mac.enrollment(), before)  # untouched, revision included


class NoTerminalTextTests(unittest.TestCase):
    """Andrew (Oct 1 19:25): avoid asking users to run terminal commands. The words manager.py and
    optimizer.py show (status, notices, refusals) name no `darkbloom` subcommand, Terminal or
    sudo; they point to the app (model controls, Restart Darkbloom in Why not earning?) or to
    Darkbloom's Slack. Not checked: docstrings, log lines, command argv, and manager.stuck_text
    (a drain only `darkbloom stop --force` finishes, kept by BK Main's decision)."""

    NATIVE = pathlib.Path(__file__).resolve().parent
    COMMAND = re.compile(
        r'\bdarkbloom (start|stop|restart|switch|idle|doctor|update|autopilot|models|status|login|'
        r'logout|serve|install)\b|\bTerminal\b|\bsudo\b'
    )
    SKIP_FUNCTIONS = {('manager.py', 'stuck_text')}

    def user_strings(self, name):
        text = (self.NATIVE / name).read_text()
        tree = ast.parse(text)
        parents = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                parents[child] = node
        out = []
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            parent = parents.get(node)
            holder = parents.get(parent)
            if (
                isinstance(parent, ast.Expr)
                and isinstance(holder, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                and holder.body
                and holder.body[0] is parent
            ):
                continue  # a docstring
            skip, up = False, node
            while up is not None and not skip:
                if isinstance(up, ast.Call) and isinstance(up.func, ast.Attribute) and isinstance(
                    up.func.value, ast.Name
                ) and up.func.value.id in ('log', 'logging', 'logger'):
                    skip = True  # a log line
                elif isinstance(up, ast.List) and up.elts and isinstance(up.elts[0], ast.Constant) and str(
                    up.elts[0].value
                ).startswith('/'):
                    skip = True  # a command's argv
                elif isinstance(up, (ast.FunctionDef, ast.AsyncFunctionDef)) and (name, up.name) in self.SKIP_FUNCTIONS:
                    skip = True
                up = parents.get(up)
            if not skip:
                out.append((node.lineno, node.value))
        return out

    def test_manager_and_optimizer_name_no_terminal_command(self):
        found = []
        for name in ('manager.py', 'optimizer.py'):
            for line, value in self.user_strings(name):
                if self.COMMAND.search(value):
                    found.append('%s:%d %s' % (name, line, value[:90]))
        self.assertEqual(found, [])

    def test_the_scan_sees_user_text(self):
        strings = [v for _, v in self.user_strings('manager.py')]
        self.assertTrue(any('ask in Darkbloom’s Slack' in v for v in strings))
        self.assertTrue(any('Keep my model loaded in' in v for v in strings))
        self.assertFalse(any(v.startswith('Darkbloom’s stop, drain or model switch timed out') for v in strings))


class LaunchAgentTests(unittest.TestCase):
    """No production path writes Darkbloom's launch agent (~/Library/LaunchAgents/
    io.darkbloom.provider.plist); launchctl only reloads it as it is (BK Guardian's review, Oct 1).
    Only Darkbloom writes it (`darkbloom start`); the fake Darkbloom stands in for that in tests."""

    NATIVE = pathlib.Path(__file__).resolve().parent
    PLIST = re.compile(r"plist_path|io\.darkbloom\.provider|LaunchAgents|LABEL \+ '\.plist'")
    WRITES = {'write_text', 'write_bytes', 'dump', 'touch', 'symlink_to', 'hardlink_to', 'chmod'}
    MOVES = {'replace', 'rename', 'copy', 'copy2', 'copyfile', 'copyfileobj', 'move', 'remove', 'unlink'}

    def production(self):
        for path in sorted(self.NATIVE.glob('*.py')):
            if path.name.startswith(('test_', 'fake_')):
                continue
            yield path, path.read_text()

    def test_no_production_path_writes_the_launch_agent(self):
        found = []
        for path, text in self.production():
            tree = ast.parse(text)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, 'id', '')
                mode = None
                if name == 'open':
                    args = [a for a in node.args[1:2]] + [k.value for k in node.keywords if k.arg == 'mode']
                    mode = next((a.value for a in args if isinstance(a, ast.Constant)), 'r')
                    if not any(c in str(mode) for c in 'wax+'):
                        continue
                elif name not in self.WRITES | self.MOVES:
                    continue
                segment = ast.get_source_segment(text, node) or ''
                if self.PLIST.search(segment):
                    found.append('%s:%d %s' % (path.name, node.lineno, segment[:80]))
        self.assertEqual(found, [], 'only Darkbloom writes its launch agent')

    def test_launchctl_only_reloads_it_as_it_is(self):
        """bootstrap/kickstart argv: the domain or service and the plist path, nothing that
        edits it (no `plutil`, `defaults write` or PlistBuddy anywhere in production)."""
        for path, text in self.production():
            for banned in ('plutil', 'PlistBuddy', "'defaults', 'write'", '"defaults", "write"'):
                self.assertNotIn(banned, text, path.name)
            for node in ast.walk(ast.parse(text)):
                if not isinstance(node, ast.List) or not node.elts:
                    continue
                first = node.elts[0]
                if not (isinstance(first, ast.Constant) and first.value == '/bin/launchctl'):
                    continue
                verb = node.elts[1].value if len(node.elts) > 1 and isinstance(node.elts[1], ast.Constant) else None
                if verb in ('bootstrap', 'kickstart'):
                    self.assertLessEqual(len(node.elts), 4, '%s:%d' % (path.name, node.lineno))

    def test_bootstrap_and_restart_leave_the_plist_as_it_is(self):
        import plistlib
        import threading
        from unittest.mock import Mock

        from history import History
        from optimizer import Optimizer

        home = Home()
        h = History(':memory:')
        try:
            runner = Mock(return_value=subprocess.CompletedProcess([], 0, stdout='', stderr=''))
            o = Optimizer(h, Mock(), home.path, threading.Event(), runner)
            o.plist_path.parent.mkdir(parents=True, exist_ok=True)
            body = plistlib.dumps({'ProgramArguments': [str(o.binary), '--model', 'a', '--model', 'b',
                                                        '--model', 'c'], 'EnvironmentVariables': {}})  # fmt: skip
            o.plist_path.write_bytes(body)
            home.enrolled()
            o.read_state = Mock(return_value=daemon('shadow', observe_only=True, written=time.time()))
            self.assertTrue(o.bootstrap_service())
            o.restart_service('test', 'why')
            self.assertEqual(o.plist_path.read_bytes(), body)
            argvs = [c.args[0] for c in runner.call_args_list]
            self.assertEqual(argvs[0], ['/bin/launchctl', 'bootstrap', 'gui/%d' % os.getuid(), str(o.plist_path)])
            self.assertEqual(argvs[1], [str(o.binary), 'restart'])
        finally:
            h.close()
            home.close()


if __name__ == '__main__':
    unittest.main()
