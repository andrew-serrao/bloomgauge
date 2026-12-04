"""Darkbloom Autopilot's journal, GET/POST /api/autopilot and "Turn off Autopilot"
(autopilot_view.py). Daemon-state shapes follow Darkbloom v0.9.15/0.9.16 (work/autopilot-
2026-10-01/SHIPPED.md): `autopilot` (0.9.15) or `autopilot_state` (0.9.16), `autopilot_phase`,
`autopilot_operation`. No real darkbloom command runs: every runner here is a fake."""

import json
import pathlib
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
from types import SimpleNamespace

import autopilot
import autopilot_view
import collector as collector_module
import manager
import test_remote
from autopilot_view import (
    ALREADY_ENROLLED,
    FINISH,
    FINISH_0915,
    JOIN_FAILED,
    JOIN_MAC_ONLY,
    JOIN_NO_MEMORY,
    JOIN_UNCONFIRMED,
    JOIN_WORKING,
    JOINED,
    JOINED_EMPTY,
    MAC_ONLY,
    NEEDS_0916,
    NO_MODEL,
    NOT_ENROLLED,
    AutopilotView,
    Refused,
    config_autopilot,
)
from history import History

REQUEST = '6f1c2f8e-3c43-4d1a-9a55-0a6f5d2f0b11'
OTHER = '0b8e3c7a-9d4f-4e21-8f0a-5c1d2e3f4a5b'
MODELS = ['gemma-4-26b-qat-4bit', 'qwen3.5-27b-8bit', 'gpt-oss-20b-mxfp4']


def toml(enabled=True, revision='rev-1', private=False):
    return (
        '[backend]\nmodel = "gemma-4-26b-qat-4bit"\nidle_timeout_mins = 0\n\n'
        '[backend.model_autopilot]\nenabled = %s\nconsent_recorded = true\npaused = false\n'
        'selected_models = ["gemma-4-26b-qat-4bit", "qwen3.5-27b-8bit", "gpt-oss-20b-mxfp4"]\n'
        'revision = "%s"\nmin_idle_seconds = 60\nmin_dwell_seconds = 1800\npinned_models = []\n\n'
        '[coordinator]\nprivate_only = %s\n'
        % ('true' if enabled else 'false', revision, 'true' if private else 'false')
    )


def daemon(now, phase='shadow', enabled=True, version='0.9.16', resident=('gemma-4-26b-qat-4bit',),
           command=None, status=None, operation=None):
    snapshot = {
        'enabled': enabled,
        'active': phase in ('active', 'transitioning'),
        'observe_only': phase == 'shadow',
        'paused': phase == 'paused',
        'revision': 'rev-1',
        'selected_models': MODELS if enabled else [],
        'pinned_models': ['gemma-4-26b-qat-4bit'],
        'resident_models': [
            {'model_id': m, 'resident_seconds': 4000, 'idle_seconds': 30, 'weights_gb': 15.6,
             'resident_gb': 16.1}
            for m in resident
        ],
        'active_command_id': command if status in (None, 'started') else None,
        'last_command_id': command,
        'last_command_status': status,
    }
    state = {
        'version': version,
        'written_at': now,
        'pid': 4242,
        'advertised_models': MODELS if enabled else MODELS[:1],
        # 0.9.16 renamed the snapshot key; both Darkbloom versions write the phase.
        ('autopilot' if version.startswith('0.9.15') else 'autopilot_state'): snapshot,
        'autopilot_phase': phase if enabled or phase == 'recovering' else 'off',
    }
    if operation:
        state['autopilot_operation'] = operation
    return state


class Runner:
    """A fake `darkbloom`: records argv; `effect` runs as the command (e.g. edits provider.toml)."""

    def __init__(self, effect=None, code=0, stderr=b''):
        self.calls, self.effect, self.code, self.stderr = [], effect, code, stderr
        self.kwargs = []

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        self.kwargs.append(kwargs)
        if self.effect:
            self.effect()
        return SimpleNamespace(returncode=self.code, stderr=self.stderr)


class FakeOptimizer:
    def __init__(self, home, runner):
        self.home = home
        self.lock = threading.RLock()
        self.command_lock = threading.Lock()
        self.stop = threading.Event()
        self.state = {}
        self.runner = runner
        self.binary = home / '.darkbloom/bin/darkbloom'
        self.args = ['/x/darkbloom', 'serve']
        self.worker = None
        self.saves = 0
        self.notes = []
        self.checks = []
        self.updating = None
        self.live = None  # the collector's snapshot: {'hardware': {'at': ...}}
        self.raw = {}
        self.budget = None  # what selection_budget answers: {'afterUnloadGB', 'requiredGB'}
        self.budget_calls = []
        self.manual_selection = SimpleNamespace(
            busy_state=lambda state: ('switch', 'The Manager is switching to Gemma.')
            if state.get('pending')
            else (None, None)
        )

    def read_state(self):
        return json.loads((self.home / '.darkbloom/daemon-state.json').read_text())

    def read_agent(self):
        return {'ProgramArguments': list(self.args)}

    def save(self):
        self.saves += 1

    def note_command(self, action, model=None):
        self.notes.append((action, model))

    def guardian_check(self, who, kind, why='', **context):
        self.checks.append((who, kind, why, context))
        return None

    def darkbloom_updating(self):
        return self.updating

    def selection_budget(self, target, live, raw, manual=False):
        self.budget_calls.append((target, manual))
        if isinstance(self.budget, Exception):
            raise self.budget
        budget = self.budget.pop(0) if isinstance(self.budget, list) else self.budget
        return budget


class AutopilotViewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.tmp.name)
        (self.home / '.darkbloom/bin').mkdir(parents=True)
        (self.home / '.config/darkbloom').mkdir(parents=True)
        self.config = self.home / '.config/darkbloom/provider.toml'
        self.config.write_text(toml())
        self.now = time.time()
        self.history = History(':memory:')
        self.runner = Runner()
        self.o = FakeOptimizer(self.home, self.runner)
        self.view = AutopilotView(self.history, self.o, self.home, clock=lambda: self.now)
        self.view.verify_seconds = 1

    def tearDown(self):
        self.o.stop.set()
        if self.view.worker:
            self.view.worker.join(5)
        self.history.close()
        self.tmp.cleanup()

    def write(self, **kwargs):
        state = daemon(self.now, **kwargs)
        (self.home / '.darkbloom/daemon-state.json').write_text(json.dumps(state))
        return state

    def rows(self, kind=None):
        query = 'SELECT kind,phase,models,command_id,reason,target,result FROM autopilot_events'
        args = ()
        if kind:
            query, args = query + ' WHERE kind=?', (kind,)
        return [tuple(r) for r in self.history.db.execute(query + ' ORDER BY id', args)]

    def tick(self, seconds=6, **kwargs):
        self.now += seconds
        return self.view.observe(daemon(self.now, **kwargs), self.now)

    # --- the journal ------------------------------------------------------------------

    def test_journal_records_each_change_once(self):
        for _ in range(5):
            self.assertEqual(self.tick(11), {'enrolled': True, 'phase': 'shadow'})
        self.assertEqual(self.rows('phase'), [('phase', 'shadow', None, None, None, None, None)])
        self.assertEqual(len(self.rows('loaded')), 1)
        # Active rollout: Autopilot loads qwen next to gemma for demand.
        op = {'reason': 'demand', 'target': 'qwen3.5-27b-8bit', 'releasing': [], 'elapsed_ms': 900}
        for _ in range(3):
            self.tick(11, phase='transitioning', command='c-1', status='started', operation=op)
        for _ in range(3):
            self.tick(11, phase='active', command='c-1', status='succeeded', operation=op,
                      resident=('gemma-4-26b-qat-4bit', 'qwen3.5-27b-8bit'))
        self.assertEqual(
            [r[1] for r in self.rows('phase')], ['shadow', 'transitioning', 'active']
        )
        self.assertEqual(
            self.rows('command'),
            [
                ('command', 'transitioning', '[]', 'c-1', 'demand', 'qwen3.5-27b-8bit', 'running'),
                ('command', 'active', '[]', 'c-1', 'demand', 'qwen3.5-27b-8bit', 'succeeded'),
            ],
        )
        self.assertEqual(
            [json.loads(r[2]) for r in self.rows('loaded')],
            [['gemma-4-26b-qat-4bit'], ['gemma-4-26b-qat-4bit', 'qwen3.5-27b-8bit']],
        )
        # A restart of BloomGauge continues the journal without repeating the same state.
        again = AutopilotView(self.history, self.o, self.home, clock=lambda: self.now)
        self.now += 11
        again.observe(daemon(self.now, phase='active', command='c-1', status='succeeded',
                             operation=op, resident=('gemma-4-26b-qat-4bit', 'qwen3.5-27b-8bit')),
                      self.now)
        self.assertEqual(len(self.rows('phase')), 3)
        self.assertEqual(len(self.rows('loaded')), 2)
        self.assertEqual(len(self.rows('command')), 2)

    def test_failed_command_keeps_darkbloom_codes_out(self):
        op = {'reason': 'demand', 'target': 'qwen3.5-27b-8bit', 'releasing': ['gpt-oss-20b-mxfp4']}
        self.tick(phase='active', command='c-9', status='failed: residency_changed', operation=op)
        (row,) = self.rows('command')
        self.assertEqual(row[-1], 'failed')
        self.assertEqual(json.loads(row[2]), ['gpt-oss-20b-mxfp4'])

    def test_never_enrolled_or_stale_journals_nothing(self):
        self.config.write_text(toml(enabled=False, revision=''))
        for _ in range(3):
            self.assertEqual(self.tick(11, phase='off', enabled=False)['enrolled'], False)
        self.assertEqual(self.rows(), [])
        self.config.write_text(toml())
        stale = daemon(self.now - 600, phase='shadow')
        self.view.observe(stale, self.now)
        self.assertEqual(self.rows(), [])
        # Below 0.9.15 there is no snapshot at all.
        self.now += 11
        self.assertEqual(
            self.view.observe({'version': '0.9.14', 'written_at': self.now}, self.now),
            {'enrolled': False, 'phase': None},
        )
        self.assertEqual(self.rows(), [])

    def test_leaving_is_journaled_and_rows_go_after_30_days(self):
        self.tick(11)
        self.config.write_text(toml(enabled=False, revision='rev-2'))
        self.tick(11, phase='off', enabled=False)
        self.assertEqual([r[1] for r in self.rows('phase')], ['shadow', 'off'])
        old = self.now - 31 * 86400
        self.history.db.execute(
            "INSERT INTO autopilot_events(at,kind,phase,key) VALUES(?,'phase','paused','old')",
            (old,),
        )
        self.view.pruned = 0
        self.config.write_text(toml())
        self.tick(11, phase='shadow')
        self.assertNotIn(('phase', 'paused'), [r[:2] for r in self.rows()])

    def test_a_broken_reading_never_stops_the_collector(self):
        self.o.read_agent = lambda: (_ for _ in ()).throw(OSError('gone'))
        original = autopilot_view.autopilot.state
        autopilot_view.autopilot.state = lambda *a, **k: 1 / 0
        try:
            self.assertEqual(self.tick(), {'enrolled': False, 'phase': None})
        finally:
            autopilot_view.autopilot.state = original

    # --- the view ---------------------------------------------------------------------

    def test_view_is_small_and_plain(self):
        self.write()
        self.tick(11)
        v = self.view.view(now=self.now)
        self.assertEqual((v['enrolled'], v['phase'], v['models']), (True, 'shadow', 3))
        self.assertEqual(v['resident'][0]['model'], 'gemma-4-26b-qat-4bit')
        self.assertTrue(v['canDisable'])
        self.assertTrue(v['served'])
        self.assertLess(len(json.dumps(v)), 4000)
        phone = self.view.view(remote=True, now=self.now)
        self.assertTrue(phone['canDisable'])  # 1.60: the phone too
        self.assertIsNone(phone['disableNote'])
        self.assertFalse(self.view.view(now=self.now, preview=True)['enrolled'])

    # --- Turn off ---------------------------------------------------------------------

    def disable(self, request=REQUEST, source='mac'):
        return self.view.action({'action': 'disable', 'requestId': request}, source)

    def settle(self):
        self.view.worker.join(10)
        return self.view.own_command(self.now)

    def leave(self, phase='off'):
        """What `darkbloom autopilot disable` does: a new revision with enabled = false; the
        daemon applies it at its next tick."""

        def effect():
            self.config.write_text(toml(enabled=False, revision='rev-2'))
            self.write(phase=phase, enabled=False)

        return effect

    def test_turn_off_runs_only_the_disable_and_checks_it(self):
        self.write()
        self.runner.effect = self.leave()
        first = self.disable()
        self.assertEqual(first['command']['status'], 'working')
        result = self.settle()
        self.assertEqual(result['status'], 'done')
        self.assertEqual(result['detail'], 'Autopilot is off. ' + FINISH)
        self.assertEqual(self.runner.calls, [[str(self.o.binary), 'autopilot', 'disable']])
        # Never a start, a force or an enrollment flag; the lock is free again.
        flat = ' '.join(self.runner.calls[0])
        for word in ('start', '--force', '--no-autopilot', '--autopilot', 'switch', 'restart'):
            self.assertNotIn(word, flat)
        self.assertFalse(self.o.command_lock.locked())
        self.assertEqual(
            [r[-1] for r in self.rows() if r[0] == 'disable'], ['working', 'done']
        )
        self.assertEqual(config_autopilot(self.config)['enabled'], False)

    def test_same_request_id_is_answered_again_never_resent(self):
        self.write()
        self.runner.effect = self.leave()
        self.disable()
        self.settle()
        again = self.disable()
        self.assertEqual(len(self.runner.calls), 1)
        self.assertEqual(again['command']['id'], REQUEST)
        self.assertEqual(again['command']['status'], 'done')
        # The record survives a BloomGauge restart, so a reply lost across it is answered too.
        restarted = AutopilotView(self.history, self.o, self.home, clock=lambda: self.now)
        restarted.action({'action': 'disable', 'requestId': REQUEST}, 'mac')
        self.assertEqual(len(self.runner.calls), 1)
        with self.assertRaises(Refused):
            self.view.action({'action': 'enable', 'requestId': REQUEST}, 'mac')

    def test_refused_when_not_enrolled_from_the_phone_or_malformed(self):
        self.write(phase='off', enabled=False)
        self.config.write_text(toml(enabled=False))
        with self.assertRaises(Refused) as refused:
            self.disable()
        self.assertEqual(str(refused.exception), NOT_ENROLLED)
        self.write()
        self.config.write_text(toml())
        # 1.60: the phone may turn it off; an unknown source may not.
        with self.assertRaises(Refused) as stranger:
            self.disable(source='browser')
        self.assertEqual(str(stranger.exception), MAC_ONLY)
        for bad in (
            {'action': 'disable'},
            {'action': 'disable', 'requestId': 'nope'},
            {'action': 'disable', 'requestId': REQUEST, 'force': True},
            {'action': 'pause', 'requestId': REQUEST},
            [],
        ):
            with self.assertRaises(Refused):
                self.view.action(bad, 'mac')
        self.assertEqual(self.runner.calls, [])

    def test_waits_for_other_model_commands(self):
        self.write()
        self.o.state['pending'] = {'kind': 'manager', 'model': 'gemma'}
        with self.assertRaises(manager.Busy):
            self.disable()
        self.o.state = {}
        with self.o.command_lock:
            with self.assertRaises(manager.Busy):
                self.disable(OTHER)
        self.assertEqual(self.runner.calls, [])

    def test_unconfirmed_when_the_settings_did_not_change(self):
        self.write()
        self.disable()
        result = self.settle()
        self.assertEqual(result['status'], 'unconfirmed')
        self.assertIn('Nothing else was changed', result['detail'])
        self.assertEqual(len(self.runner.calls), 1)

    def test_failed_command_and_slow_daemon(self):
        self.write()
        self.runner.code = 1
        self.disable()
        self.assertEqual(self.settle()['status'], 'failed')
        # Saved, but the daemon hasn't applied it yet (it re-reads settings every few seconds).
        self.runner.code = 0

        def saved_only():
            self.config.write_text(toml(enabled=False, revision='rev-3'))

        self.runner.effect = saved_only
        self.disable(OTHER)
        result = self.settle()
        self.assertEqual(result['status'], 'done')
        self.assertIn('Darkbloom applies it within a minute. ' + FINISH, result['detail'])

    def test_timeout_is_unconfirmed(self):
        self.write()

        def slow():
            raise subprocess.TimeoutExpired('darkbloom', 30)

        self.runner.effect = slow
        self.disable()
        self.assertEqual(self.settle()['status'], 'unconfirmed')
        self.assertFalse(self.o.command_lock.locked())

    def test_on_0915_disable_works_and_the_finish_waits_for_0916(self):
        self.write(version='0.9.15')
        self.runner.effect = lambda: (
            self.config.write_text(toml(enabled=False, revision='rev-2')),
            self.write(version='0.9.15', phase='off', enabled=False),
        )
        self.disable()
        result = self.settle()
        self.assertEqual(result['status'], 'done')
        self.assertEqual(result['detail'], 'Autopilot is off. ' + FINISH_0915)
        self.assertEqual(self.runner.calls, [[str(self.o.binary), 'autopilot', 'disable']])

    def test_join_passes_a_custom_config_on(self):
        custom = self.home / 'custom.toml'
        custom.write_text(toml(enabled=False, revision=''))
        self.o.args = ['/x/darkbloom', 'serve', '--config', str(custom)]
        self.write(phase='off', enabled=False)
        self.view.join_verify_seconds = 0.2
        self.join()
        self.settle()
        self.assertEqual(
            self.runner.calls,
            [[str(self.o.binary), 'start', '--autopilot', '--model', 'gemma-4-26b-qat-4bit',
              '--config', str(custom)]],
        )

    def test_custom_config_is_passed_on(self):
        custom = self.home / 'custom.toml'
        custom.write_text(toml())
        self.o.args = ['/x/darkbloom', 'serve', '--config', str(custom)]
        self.write()
        self.runner.effect = lambda: (
            custom.write_text(toml(enabled=False, revision='rev-2')),
            self.write(phase='off', enabled=False),
        )
        self.disable()
        self.assertEqual(self.settle()['status'], 'done')
        self.assertEqual(
            self.runner.calls,
            [[str(self.o.binary), 'autopilot', 'disable', '--config', str(custom)]],
        )

    # --- Join -------------------------------------------------------------------------

    def not_enrolled(self, version='0.9.16', private=False):
        self.config.write_text(toml(enabled=False, revision='', private=private))
        self.write(phase='off', enabled=False, version=version)

    def join(self, request=REQUEST, source='mac'):
        return self.view.action({'action': 'enable', 'requestId': request}, source)

    def hold_the_command(self):
        """The fake darkbloom command waits until the returned event is set, so a test can read
        the card join() returns before the worker ends the join (on a busy machine it could
        otherwise be first). Set after that card is read; also set on cleanup."""
        released = threading.Event()
        self.addCleanup(released.set)
        effect = self.runner.effect

        def held():
            self.assertTrue(released.wait(10))
            if effect:
                effect()

        self.runner.effect = held
        return released

    def test_join_offer_rules(self):
        self.not_enrolled()
        v = self.view.view(now=self.now)
        self.assertEqual((v['canJoin'], v['joinNote'], v['enrolled']), (True, None, False))
        # The owner's phone gets Join too (Oct 24: its Autopilot chip had no Confirm).
        self.assertEqual(
            [self.view.view(remote=True, now=self.now)[k] for k in ('canJoin', 'joinNote')],
            [True, None],
        )
        # 0.9.15 can't take commands: BK Guardian's sentence instead of the button.
        self.not_enrolled(version='0.9.15')
        self.view.latest = None
        v = self.view.view(now=self.now)
        self.assertEqual(
            (v['canJoin'], v['joinNote']),
            (False, 'Darkbloom 0.9.15 can’t take commands from other apps. 0.9.16 fixes this '
                    'and installs automatically.'),
        )
        self.not_enrolled(version='0.9.14')
        self.view.latest = None
        self.assertEqual(self.view.view(now=self.now)['joinNote'], NEEDS_0916)
        # Private-only, enrolled, or no Darkbloom version known: nothing to offer.
        self.not_enrolled(private=True)
        self.view.latest = None
        self.assertEqual(
            [self.view.view(now=self.now)[k] for k in ('canJoin', 'joinNote')], [False, None]
        )
        self.config.write_text(toml())
        self.write()
        self.view.latest = None
        self.assertFalse(self.view.view(now=self.now)['canJoin'])
        (self.home / '.darkbloom/daemon-state.json').unlink()
        self.config.write_text(toml(enabled=False, revision=''))
        self.view.latest = None
        self.assertEqual(
            [self.view.view(now=self.now)[k] for k in ('canJoin', 'joinNote')], [False, None]
        )

    def test_join_runs_enable_once_and_confirms(self):
        self.not_enrolled()
        during = {}

        def enroll():
            during['pending'] = dict(self.o.state.get('pending') or {})
            during['locked'] = self.o.command_lock.locked()
            self.config.write_text(toml(revision='rev-9'))
            self.write(phase='shadow')

        self.runner.effect = enroll
        released = self.hold_the_command()
        first = self.join()
        self.assertEqual(first['command']['detail'], JOIN_WORKING)
        released.set()
        result = self.settle()
        self.assertEqual((result['status'], result['detail']), ('done', JOINED))
        # `autopilot enable` would ask in a Terminal picker; the saved model keeps serving.
        self.assertEqual(
            self.runner.calls,
            [[str(self.o.binary), 'start', '--autopilot', '--model', 'gemma-4-26b-qat-4bit']],
        )
        self.assertTrue(autopilot_view.join_argv_safe(self.runner.calls[0]))
        flat = ' '.join(self.runner.calls[0])
        for word in ('--force', '--no-autopilot', 'enable', 'switch', 'restart'):
            self.assertNotIn(word, flat)
        self.assertGreaterEqual(self.runner.kwargs[0]['timeout'], 15 * 60)
        # The Manager and Guardian stayed out while Darkbloom drained and restarted.
        self.assertEqual(during, {'pending': {'kind': 'provider', 'model': None,
                                              'requestId': REQUEST, 'at': self.now},
                                  'locked': True})
        self.assertNotIn('pending', self.o.state)
        self.assertFalse(self.o.command_lock.locked())
        self.assertEqual(self.o.notes, [('start', 'gemma-4-26b-qat-4bit')])
        self.assertEqual(self.o.checks[0][:2], ('provider.start', 'manual'))
        # A lost reply is answered again; nothing is sent twice.
        self.assertEqual(self.join()['command']['status'], 'done')
        self.assertEqual(len(self.runner.calls), 1)
        self.assertEqual([r[-1] for r in self.rows() if r[0] == 'enable'], ['working', 'done'])

    def test_join_from_the_owners_phone_runs_enable_once(self):
        # Oct 24: the phone's Autopilot chip had no Confirm; the phone joins like the Mac.
        self.not_enrolled()

        def enroll():
            self.config.write_text(toml(revision='rev-9'))
            self.write(phase='shadow')

        self.runner.effect = enroll
        released = self.hold_the_command()
        first = self.join(source='phone')
        self.assertEqual(first['command']['detail'], JOIN_WORKING)
        released.set()
        result = self.settle()
        self.assertEqual((result['status'], result['detail']), ('done', JOINED))
        self.assertEqual(
            self.runner.calls,
            [[str(self.o.binary), 'start', '--autopilot', '--model', 'gemma-4-26b-qat-4bit']],
        )
        self.assertEqual(self.join(source='phone')['command']['status'], 'done')
        self.assertEqual(len(self.runner.calls), 1)

    # --- Join: memory before the restart, and what the card says when nothing loaded ------

    FITS = {'afterUnloadGB': 30.0, 'requiredGB': 24.1, 'reserveGB': 4.8}
    SHORT = {'afterUnloadGB': 20.0, 'requiredGB': 24.1, 'reserveGB': 4.8}  # 4.1 GB short

    def measured(self, budget, age=5):
        self.o.live = {'hardware': {'at': self.now - age, 'memoryTotalGB': 48}}
        self.o.budget = budget

    def enrolls(self, warm=None):
        """`darkbloom start --autopilot` as it ends: enrolled, the daemon writing now."""

        def effect():
            self.config.write_text(toml(revision='rev-9'))
            self.write_listing(warm)

        self.runner.effect = effect

    def write_listing(self, warm):
        state = daemon(self.now, phase='shadow')
        if warm is not None:
            state['warm_models'] = list(warm)
        (self.home / '.darkbloom/daemon-state.json').write_text(json.dumps(state))

    def test_join_stops_before_any_command_when_the_saved_models_do_not_fit(self):
        self.not_enrolled()
        self.measured(self.SHORT)
        with self.assertRaises(Refused) as caught:
            self.join()
        self.assertEqual(str(caught.exception), JOIN_NO_MEMORY % 4)
        self.assertIn('about 4 GB missing', str(caught.exception))
        self.assertEqual(self.o.budget_calls, [('gemma-4-26b-qat-4bit', True)])
        # Nothing was sent, held or recorded: Darkbloom keeps serving.
        self.assertEqual(self.runner.calls, [])
        self.assertEqual((self.o.notes, self.o.checks), ([], []))
        self.assertNotIn('pending', self.o.state)
        self.assertFalse(self.o.command_lock.locked())
        self.assertIsNone(self.view.worker)
        self.assertEqual(self.rows('enable'), [])

    def test_the_missing_gigabytes_are_whole_and_at_least_one(self):
        for after, want in ((23.8, 1), (19.7, 4), (19.5, 5), (0.0, 24)):
            self.tearDown()
            self.setUp()
            self.not_enrolled()
            self.measured({'afterUnloadGB': after, 'requiredGB': 24.1})
            with self.assertRaises(Refused) as caught:
                self.join()
            self.assertEqual(str(caught.exception), JOIN_NO_MEMORY % want, after)

    def test_join_that_fits_sends_the_same_command_as_before(self):
        self.not_enrolled()
        self.measured(self.FITS)
        self.enrolls()
        self.join()
        self.assertEqual(self.settle()['status'], 'done')
        self.assertEqual(
            self.runner.calls,
            [[str(self.o.binary), 'start', '--autopilot', '--model', 'gemma-4-26b-qat-4bit']],
        )
        # Looked at when asked, and again just before it was sent.
        self.assertEqual(len(self.o.budget_calls), 2)

    def test_a_budget_that_can_not_be_told_never_blocks_the_join(self):
        readings = {
            'no estimate, or three models or more': (self.now - 5, None),
            'hardware reading too old': (self.now - 500, self.SHORT),
            'hardware reading from the future': (self.now + 500, self.SHORT),
            'no hardware time': (None, self.SHORT),
            'the budget raised': (self.now - 5, RuntimeError('boom')),
        }
        for name, (at, budget) in readings.items():
            self.tearDown()
            self.setUp()
            self.not_enrolled()
            self.o.live = {'hardware': {'at': at}}
            self.o.budget = budget
            self.enrolls()
            self.join()
            self.assertEqual(self.settle()['status'], 'done', name)
            self.assertEqual(len(self.runner.calls), 1, name)
        # And a collector that has no live snapshot yet (a fresh start of BloomGauge).
        self.tearDown()
        self.setUp()
        self.not_enrolled()
        self.enrolls()
        self.join()
        self.assertEqual(self.settle()['status'], 'done')
        self.assertEqual(len(self.runner.calls), 1)

    def test_memory_is_looked_at_again_after_a_wait_and_nothing_is_sent_if_it_fell_short(self):
        self.not_enrolled()
        self.measured([self.FITS, self.SHORT])  # fits when asked, short just before sending
        self.enrolls()
        # The worker's second look waits until the first view has been read: on a busy machine
        # it could otherwise end the join before join() returned its "working" card.
        waited = threading.Event()
        self.addCleanup(waited.set)  # never leaves the worker waiting if an assertion fails
        look = self.o.selection_budget

        def second_look(*args, **kwargs):
            if self.o.budget_calls:  # not the check made when Join was asked for
                self.assertTrue(waited.wait(10))
            return look(*args, **kwargs)

        self.o.selection_budget = second_look
        first = self.join()
        self.assertEqual(first['command']['detail'], JOIN_WORKING)
        waited.set()
        result = self.settle()
        self.assertEqual((result['status'], result['detail']), ('failed', JOIN_NO_MEMORY % 4))
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(self.o.notes, [])
        self.assertNotIn('pending', self.o.state)  # the hold taken to wait is given back
        self.assertFalse(self.o.command_lock.locked())
        self.assertEqual([r[-1] for r in self.rows() if r[0] == 'enable'], ['working', 'failed'])

    def test_the_card_says_joined_and_serving_once_a_model_is_loaded(self):
        self.not_enrolled()
        self.measured(self.FITS)
        self.enrolls(warm=['gemma-4-26b-qat-4bit'])
        self.view.join_warm_seconds = 0.2
        self.join()
        result = self.settle()
        self.assertEqual((result['status'], result['detail']), ('done', JOINED))

    def test_the_card_says_so_when_nothing_is_loaded_after_the_join(self):
        self.not_enrolled()
        self.enrolls(warm=[])
        self.view.join_warm_seconds = 0.2
        self.join()
        result = self.settle()
        self.assertEqual((result['status'], result['detail']), ('done', JOINED_EMPTY))
        self.assertEqual(
            JOINED_EMPTY,
            'You’ve joined Darkbloom Autopilot, but no model is loaded yet. BloomGauge will '
            'alert you if that lasts 15 minutes.',
        )
        self.assertNotIn('keeps serving', JOINED_EMPTY)

    def test_a_model_that_loads_late_still_gets_the_serving_text(self):
        self.not_enrolled()
        self.enrolls(warm=[])
        self.view.join_warm_seconds = 10
        timer = threading.Timer(0.5, lambda: self.write_listing(['gemma-4-26b-qat-4bit']))
        self.addCleanup(timer.cancel)
        timer.start()
        self.join()
        result = self.settle()
        self.assertEqual((result['status'], result['detail']), ('done', JOINED))

    def test_a_state_that_lists_no_models_at_all_keeps_the_old_text_at_once(self):
        # An older Darkbloom, or a file without the warm list: nothing to contradict the text.
        self.not_enrolled()
        self.enrolls(warm=None)
        self.view.join_warm_seconds = 60
        started = time.monotonic()
        self.join()
        result = self.settle()
        self.assertEqual((result['status'], result['detail']), ('done', JOINED))
        self.assertLess(time.monotonic() - started, 30)

    def test_join_keeps_the_saved_pair_else_the_loaded_models(self):
        pair = toml(enabled=False, revision='').replace(
            'model = "gemma-4-26b-qat-4bit"\n',
            'model = "gemma-4-26b-qat-4bit"\n'
            'enabled_models = ["gemma-4-26b-qat-4bit", "qwen3.5-27b-8bit"]\n',
        )
        self.config.write_text(pair)
        self.write(phase='off', enabled=False)
        self.view.join_verify_seconds = 0.2
        self.join()
        self.settle()
        self.assertEqual(
            self.runner.calls[-1],
            [str(self.o.binary), 'start', '--autopilot', '--model', 'gemma-4-26b-qat-4bit',
             '--model', 'qwen3.5-27b-8bit'],
        )
        # No saved selection: the models loaded now.
        self.config.write_text(
            toml(enabled=False, revision='').replace('model = "gemma-4-26b-qat-4bit"\n', '')
        )
        self.write(phase='off', enabled=False, resident=('qwen3.5-27b-8bit',))
        self.join(OTHER)
        self.settle()
        self.assertEqual(
            self.runner.calls[-1],
            [str(self.o.binary), 'start', '--autopilot', '--model', 'qwen3.5-27b-8bit'],
        )
        # Nothing to keep serving: refused, nothing sent.
        self.write(phase='off', enabled=False, resident=())
        with self.assertRaises(Refused) as none:
            self.join('1e0c7a2b-5d6f-4a8b-9c0d-1e2f3a4b5c6d')
        self.assertEqual(str(none.exception), NO_MODEL)
        self.assertEqual(len(self.runner.calls), 2)

    def test_join_reports_its_stage_for_the_progress_bar(self):
        # The phone and the Mac draw the same bar: draining, then checking, then confirming.
        self.not_enrolled()
        seen = []

        def command():
            seen.append(self.view.own_command(self.now)['stage'])

        def drain():
            state = daemon(self.now, phase='off', enabled=False)
            state['lifecycle'] = {'outcome': 'draining'}
            (self.home / '.darkbloom/daemon-state.json').write_text(json.dumps(state))

        def enroll():
            command()  # the drain has not shown yet: checking
            drain()
            command()  # Darkbloom's own drain
            self.config.write_text(toml(revision='rev-9'))
            self.write(phase='shadow')

        self.runner.effect = enroll
        self.join()
        done = self.settle()
        self.assertEqual(seen, ['checking', 'draining'])
        self.assertEqual((done['status'], done['stage']), ('done', None))
        # Turn off has no stage.
        self.assertIsNone(self.view.join_stage({'action': 'disable', 'status': 'working'}))
        self.assertEqual(
            self.view.join_stage({'action': 'enable', 'status': 'working', 'stage': 'confirming'}),
            'confirming',
        )

    def test_join_that_waits_out_the_drain_says_a_request_would_not_finish(self):
        # Oct 24: the drain waited 600 s for a stuck request, then the command ended with no
        # refusal text. After 10 minutes that is what the card says; sooner it stays generic.
        self.assertEqual(autopilot_view.join_failure(b'', 628), autopilot_view.DRAIN_GAVE_UP)
        self.assertEqual(autopilot_view.join_failure('', 20), JOIN_FAILED)
        # A known refusal keeps its own words however long it took.
        self.assertIn('couldn’t check every', autopilot_view.join_failure(
            'could not validate every enrolled model', 700))
        self.not_enrolled()
        self.runner.code = 1

        def wait():
            self.now += 628  # the drain's 600 s and a little more, in the command's own time

        self.runner.effect = wait
        self.join()
        done = self.settle()
        self.assertEqual((done['status'], done['detail']), ('failed', autopilot_view.DRAIN_GAVE_UP))

    def test_join_reports_the_requests_it_waits_on(self):
        self.not_enrolled()
        seen = []

        def drain():
            state = daemon(self.now, phase='off', enabled=False)
            state['lifecycle'] = {'outcome': 'draining', 'remaining': 3}
            (self.home / '.darkbloom/daemon-state.json').write_text(json.dumps(state))
            seen.append(self.view.own_command(self.now)['remaining'])
            state['lifecycle'] = {'outcome': 'draining', 'remaining': 'many'}
            (self.home / '.darkbloom/daemon-state.json').write_text(json.dumps(state))
            seen.append(self.view.own_command(self.now)['remaining'])
            self.config.write_text(toml(revision='rev-9'))
            self.write(phase='shadow')

        self.runner.effect = drain
        self.join()
        done = self.settle()
        self.assertEqual(seen, [3, None])
        self.assertIsNone(done['remaining'])

    # --- a join never drains under a running request (Oct 24) ---

    def long_request(self, since):
        """Darkbloom works on one request that began at `since` (the collector's reading)."""
        spell = lambda: {'since': since, 'progressAt': self.now, 'basis': 'exact'}
        raw = daemon(self.now, phase='off', enabled=False)
        raw['inference_active'] = True
        (self.home / '.darkbloom/daemon-state.json').write_text(json.dumps(raw))
        self.o.raw = raw
        self.o.serving_now = SimpleNamespace(latest=lambda now: spell() if self.o.busy else None)
        self.o.busy = True

    def test_join_waits_for_a_running_request_and_keeps_the_mac_free(self):
        self.not_enrolled()
        self.o.busy = False
        self.long_request(self.now - 120)
        sent = []
        self.runner.effect = lambda: sent.append(1)
        read = threading.Event()

        def tick(seconds):
            # The first tick holds until the test has read the stage, so that read never races the thread.
            self.assertTrue(read.wait(10))
            self.o.__dict__.setdefault('ticks', []).append(1)
            return len(self.o.ticks) == 3 and setattr(self.o, 'busy', False)

        self.o.stop.wait = tick
        first = self.join()
        self.assertEqual(first['command']['stage'], 'waiting')
        read.set()
        self.settle()
        # It waited three ticks, then sent the command once; while it waited nothing was held.
        self.assertGreaterEqual(len(self.o.ticks), 3)
        self.assertEqual(len(self.runner.calls), 1)
        self.assertEqual(sent, [1])

    def test_join_while_waiting_holds_neither_lock_nor_marker_and_can_be_cancelled(self):
        self.not_enrolled()
        self.long_request(self.now - 400)
        seen = {}

        def tick(seconds):
            if 'locked' not in seen:
                seen['locked'] = self.o.command_lock.locked()
                seen['pending'] = dict(self.o.state.get('pending') or {})
                command = self.view.own_command(self.now)
                seen['stage'], seen['seconds'] = command['stage'], command['requestSeconds']
                # Nothing was sent, so Cancel works.
                self.view.action({'action': 'cancel', 'requestId': REQUEST}, 'phone')
            return False

        self.o.stop.wait = tick
        self.join()
        done = self.settle()
        self.assertEqual(seen, {'locked': False, 'pending': {}, 'stage': 'waiting', 'seconds': 400})
        self.assertEqual((done['status'], done['detail']), ('cancelled', autopilot_view.JOIN_CANCELLED))
        self.assertEqual(self.runner.calls, [])
        self.assertNotIn('pending', self.o.state)

    def test_join_gives_up_after_a_long_wait_and_changes_nothing(self):
        self.not_enrolled()
        self.long_request(self.now - 400)

        def tick(seconds):
            self.now += 5 * 60  # the request shows progress all the while
            self.o.raw['written_at'] = self.now
            return False

        self.o.stop.wait = tick
        self.join()
        done = self.settle()
        self.assertEqual((done['status'], done['detail']), ('failed', autopilot_view.JOIN_WAIT_GAVE_UP))
        self.assertEqual(self.runner.calls, [])

    def test_a_young_request_or_no_reading_does_not_hold_a_join(self):
        self.not_enrolled()
        self.long_request(self.now - 10)  # began 10 s ago: a stream of short requests
        self.assertIsNone(autopilot_view.serving_now.join_wait(self.o, None, self.now))
        self.o.serving_now = None
        self.assertIsNone(autopilot_view.serving_now.join_wait(self.o, None, self.now))
        self.long_request(self.now - 60)
        self.assertIsNotNone(autopilot_view.serving_now.join_wait(self.o, None, self.now))

    def test_a_cancel_after_the_command_went_is_refused(self):
        self.not_enrolled()

        def late():
            with self.assertRaises(Refused) as caught:
                self.view.action({'action': 'cancel', 'requestId': REQUEST}, 'mac')
            self.assertEqual(str(caught.exception), autopilot_view.JOIN_TOO_LATE)
            self.config.write_text(toml(revision='rev-9'))
            self.write(phase='shadow')

        self.runner.effect = late
        self.join()
        self.assertEqual(self.settle()['status'], 'done')

    def test_join_argv_safety(self):
        safe = autopilot_view.join_argv_safe
        self.assertTrue(safe(['/d', 'start', '--autopilot', '--model', 'a', '--config', '/x.toml']))
        self.assertFalse(safe(['/d', 'start', '--autopilot', '--model', 'a', '--force']))
        self.assertFalse(safe(['/d', 'start', '--no-autopilot', '--model', 'a']))
        self.assertFalse(safe(['/d', 'start', '--autopilot', '--autopilot', '--model', 'a']))
        self.assertFalse(safe(['/d', 'autopilot', 'enable']))

    def test_join_refused_from_an_unknown_source(self):
        self.not_enrolled()
        with self.assertRaises(Refused) as stranger:
            self.join(source='browser')
        self.assertEqual(str(stranger.exception), JOIN_MAC_ONLY)
        self.assertEqual(self.runner.calls, [])

    def test_join_refused_on_0915_older_or_enrolled(self):
        self.not_enrolled()
        self.not_enrolled(version='0.9.15')
        with self.assertRaises(Refused) as old:
            self.join()
        self.assertIn('0.9.15 can’t take commands from other apps', str(old.exception))
        self.not_enrolled(version='0.9.13')
        with self.assertRaises(Refused) as older:
            self.join()
        self.assertEqual(str(older.exception), NEEDS_0916)
        self.config.write_text(toml())
        self.write()
        with self.assertRaises(Refused) as enrolled:
            self.join()
        self.assertEqual(str(enrolled.exception), ALREADY_ENROLLED)
        self.assertEqual(self.runner.calls, [])
        self.assertNotIn('pending', self.o.state)

    def test_join_waits_for_model_commands_repairs_and_updates(self):
        self.not_enrolled()
        self.o.state['pending'] = {'kind': 'manager', 'model': 'gemma'}
        with self.assertRaises(manager.Busy):
            self.join()
        self.o.state = {}
        with self.o.command_lock:  # a Guardian repair or another command holds the lock
            with self.assertRaises(manager.Busy):
                self.join(OTHER)
        self.o.updating = 'Darkbloom is updating itself.'
        with self.assertRaises(manager.Busy):
            self.join(OTHER)
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(self.o.state, {})

    def test_join_failure_in_plain_words(self):
        self.not_enrolled()
        self.runner.code = 1
        self.runner.stderr = (
            b'  Checking downloaded network models (no model downloads)...\nError: No verified '
            b'downloaded models supported by the network are available. Autopilot was not '
            b'enrolled; download a supported model separately or use --no-autopilot.\n'
        )
        self.join()
        result = self.settle()
        self.assertEqual(result['status'], 'failed')
        self.assertIn('while checking your downloaded models', result['detail'])
        self.assertNotIn('--no-autopilot', result['detail'])
        self.assertNotIn('darkbloom ', result['detail'])
        self.assertNotIn('pending', self.o.state)
        self.runner.stderr = b'Error: something new\n'
        self.join(OTHER)
        self.assertEqual(self.settle()['detail'], JOIN_FAILED)

    def test_join_unconfirmed_when_darkbloom_never_confirms(self):
        self.not_enrolled()
        self.view.join_verify_seconds = 0.5
        self.join()
        self.assertEqual(self.settle()['detail'], JOIN_UNCONFIRMED)
        # Join's result shows on More › Settings' row now, not a card (Oct 7).
        self.assertEqual(
            JOIN_UNCONFIRMED,
            'Darkbloom saved the change, but it hasn’t confirmed that it’s running with '
            'Autopilot yet. Check again in a few minutes.',
        )

    def test_join_timeout_is_unconfirmed_and_never_says_the_card(self):
        self.not_enrolled()

        def slow():
            raise subprocess.TimeoutExpired('darkbloom', 30)

        self.runner.effect = slow
        self.join()
        result = self.settle()
        self.assertEqual(result['status'], 'unconfirmed')
        self.assertTrue(result['detail'].endswith(' Check again in a few minutes.'))
        self.assertNotIn('the card', result['detail'])

    def test_reads_the_settings_line_by_line(self):
        self.assertEqual(
            config_autopilot(self.config),
            {'enabled': True, 'revision': 'rev-1', 'privateOnly': False},
        )
        self.assertIsNone(config_autopilot(self.home / 'missing.toml'))


class AutopilotHTTPTests(test_remote.RemoteHTTPBase):
    def setUp(self):
        super().setUp()
        self.c = self.local.RequestHandlerClass.collector
        self.runner = Runner()
        self.c.optimizer.runner = self.runner  # never a real darkbloom
        self.write = {'Content-Type': 'application/json', 'X-Bloom-Action': 'autopilot'}
        self.body = json.dumps({'action': 'disable', 'requestId': REQUEST}).encode()
        (self.root / '.darkbloom').mkdir(exist_ok=True)

    def tearDown(self):
        self.c.close()
        super().tearDown()
        self.c.history.close()

    def daemon(self, **kwargs):
        (self.root / '.darkbloom/daemon-state.json').write_text(
            json.dumps(daemon(time.time(), **kwargs))
        )
        with self.c.autopilot.lock:
            self.c.autopilot.latest = None

    def get(self, server, headers=None):
        with self.read(server, '/api/autopilot', headers) as response:
            return json.load(response)

    def post_error(self, server, headers, body=None):
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.read(server, '/api/autopilot', headers, body or self.body)
        return error.exception.code, json.load(error.exception)

    def test_get_on_the_mac_and_the_phone(self):
        self.daemon()
        mac = self.get(self.local)
        self.assertEqual((mac['enrolled'], mac['phase'], mac['remote']), (True, 'shadow', False))
        phone = self.get(self.phone, self.headers)
        # 1.60: the owner's phone may turn Autopilot off too.
        self.assertEqual((phone['remote'], phone['canDisable']), (True, True))

    def test_post_needs_its_header_and_the_phone_its_own_origin(self):
        self.daemon()
        self.c.autopilot.verify_seconds = 0.5
        self.denied(self.local, '/api/autopilot', {'Content-Type': 'application/json'}, self.body)
        phone = {**self.headers, **self.write, 'Origin': 'https://' + self.headers['Host']}
        for headers in (
            {**phone, 'Origin': 'https://evil.example'},
            {k: v for k, v in phone.items() if k != 'Origin'},
            {**phone, 'X-Bloom-Action': 'optimizer'},
        ):
            self.denied(self.phone, '/api/autopilot', headers, self.body)
        self.assertEqual(self.runner.calls, [])
        # 1.60 (Andrew, Oct 14): the owner's phone turns Autopilot off, once.
        with self.read(self.phone, '/api/autopilot', phone, self.body) as response:
            answer = json.load(response)
        self.assertEqual((answer['command']['status'], answer['remote']), ('working', True))
        self.c.autopilot.worker.join(10)
        self.assertEqual(
            self.runner.calls, [[str(self.c.optimizer.binary), 'autopilot', 'disable']]
        )

    def test_join_is_offered_to_the_phone_over_http(self):
        self.daemon(phase='off', enabled=False)
        phone = {**self.headers, **self.write, 'Origin': 'https://' + self.headers['Host']}
        self.assertTrue(self.get(self.phone, self.headers)['canJoin'])
        body = json.dumps({'action': 'enable', 'requestId': REQUEST}).encode()
        # No Origin, or another one: refused as for Turn off. Nothing is sent.
        self.denied(self.phone, '/api/autopilot', {**phone, 'Origin': 'https://evil.example'}, body)
        self.assertEqual(self.runner.calls, [])
        # With its own Origin the phone's join is accepted and sent once (no 'mac-only' 403).
        self.c.autopilot.served = lambda: True
        self.c.autopilot.verify_seconds = 0.5
        self.c.autopilot.join_verify_seconds = 0.2
        with self.read(self.phone, '/api/autopilot', phone, body) as response:
            answer = json.load(response)
        self.assertEqual((answer['command']['action'], answer['command']['status']),
                         ('enable', 'working'))
        self.c.autopilot.worker.join(20)
        self.assertEqual(len(self.runner.calls), 1)
        self.assertIn('--autopilot', self.runner.calls[0])

    def test_post_refused_when_not_enrolled(self):
        self.daemon(phase='off', enabled=False)
        status, body = self.post_error(self.local, self.write)
        self.assertEqual((status, body['error']), (400, NOT_ENROLLED))
        status, _ = self.post_error(self.local, self.write, b'{"action":"disable"}')
        self.assertEqual(status, 400)
        self.assertEqual(self.runner.calls, [])

    def test_post_sends_the_disable_once(self):
        self.daemon()
        self.c.autopilot.verify_seconds = 0.5
        with self.read(self.local, '/api/autopilot', self.write, self.body) as response:
            answer = json.load(response)
        self.assertEqual(answer['command']['status'], 'working')
        self.c.autopilot.worker.join(10)
        with self.read(self.local, '/api/autopilot', self.write, self.body) as response:
            self.assertEqual(json.load(response)['command']['id'], REQUEST)
        self.assertEqual(
            self.runner.calls, [[str(self.c.optimizer.binary), 'autopilot', 'disable']]
        )

    def test_autopilot_refusals_from_the_model_routes_are_409_with_the_choice(self):
        class AutopilotOwns(Exception):  # S1a's class subclasses NothingSent, not ValueError
            code = 'autopilot'
            phase = 'shadow'
            choices = ('disable', 'keep')

        class Darkbloom0915(ValueError):
            code = 'darkbloom-0.9.15'

        def owns(*args, **kwargs):
            raise AutopilotOwns('Darkbloom Autopilot chooses the models on this Mac.')

        def old(*args, **kwargs):
            raise Darkbloom0915('Darkbloom 0.9.15 can’t take commands from other apps.')

        def real(*args, **kwargs):  # S1a's own class, with its payload()
            raise autopilot.AutopilotOwns(phase='active')

        cases = (
            ('/api/model-control', 'manual-model', 'manual_action', owns),
            ('/api/optimizer/control', 'optimizer', None, owns),
            ('/api/model-control', 'manual-model', 'manual_action', old),
            ('/api/model-control', 'manual-model', 'manual_action', real),
        )
        for path, action, name, raiser in cases:
            if name:
                setattr(self.c.optimizer, name, raiser)
            else:
                self.c.optimizer.automatic_control.action = raiser
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.read(
                    self.local,
                    path,
                    {'Content-Type': 'application/json', 'X-Bloom-Action': action},
                    b'{"action":"switch","requestId":"%s"}' % REQUEST.encode(),
                )
            self.assertEqual(error.exception.code, 409)
            body = json.load(error.exception)
            if raiser is owns:
                self.assertEqual(
                    body,
                    {
                        'error': 'Darkbloom Autopilot chooses the models on this Mac.',
                        'code': 'autopilot',
                        'phase': 'shadow',
                        'choices': ['disable', 'keep'],
                    },
                )
            elif raiser is real:
                self.assertEqual(
                    (body['code'], body['phase'], body['choices']),
                    ('autopilot', 'active', ['disable', 'keep']),
                )
            else:
                self.assertEqual(body['code'], 'darkbloom-0.9.15')

    def pick(self):
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.read(
                self.local,
                '/api/model-control',
                {'Content-Type': 'application/json', 'X-Bloom-Action': 'manual-model'},
                json.dumps({'action': 'switch', 'requestId': OTHER, 'model': MODELS[1]}).encode(),
            )
        return error.exception.code, json.load(error.exception)

    def test_a_pick_while_enrolled_gets_the_banner_payload_end_to_end(self):
        # S1a's own refusal (optimizer.manual_action → autopilot.refusal), nothing stubbed.
        (self.root / '.config/darkbloom').mkdir(parents=True, exist_ok=True)
        (self.root / '.config/darkbloom/provider.toml').write_text(toml())
        self.daemon(phase='shadow')
        status, body = self.pick()
        self.assertEqual(status, 409)
        self.assertEqual(
            (body['code'], body['phase'], body['choices']),
            ('autopilot', 'shadow', ['disable', 'keep']),
        )
        self.assertNotIn('Terminal', body['error'])
        # 0.9.15 takes no commands: its own code, the sentence the banner shows.
        self.daemon(phase='shadow', version='0.9.15')
        status, body = self.pick()
        self.assertEqual((status, body['code']), (409, 'darkbloom-0.9.15'))
        self.assertIn('0.9.15 can’t take commands from other apps', body['error'])
        self.assertEqual(self.runner.calls, [])

    def test_respond_refusal_sends_the_payload(self):
        sent = []
        handler = SimpleNamespace(respond_json=lambda body, status=200: sent.append((status, body)))
        collector_module.Handler.respond_refusal(handler, autopilot.AutopilotOwns(phase='paused'))
        collector_module.Handler.respond_refusal(
            handler, autopilot.DarkbloomCantTakeCommands('0.9.15')
        )
        collector_module.Handler.respond_refusal(handler, ValueError('Select a model.'))
        self.assertEqual(sent[0][0], 409)
        self.assertEqual(
            {k: sent[0][1][k] for k in ('code', 'phase', 'choices')},
            {'code': 'autopilot', 'phase': 'paused', 'choices': ['disable', 'keep']},
        )
        self.assertEqual((sent[1][0], sent[1][1]['code'], sent[1][1]['version']),
                         (409, 'darkbloom-0.9.15', '0.9.15'))
        self.assertEqual(sent[2], (400, {'error': 'Select a model.'}))

    def test_report_block_carries_enrolled_and_phase_only(self):
        self.daemon(phase='shadow')
        self.c.collect(time.time())
        block = self.c.snapshot['provider'].get('multiModelReporting')
        self.assertIsNotNone(block)
        self.assertEqual(block['autopilot'], {'enrolled': True, 'phase': 'shadow'})


if __name__ == '__main__':
    unittest.main()
