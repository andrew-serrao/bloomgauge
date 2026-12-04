"""Manager strategy: hold home, no blind trials, recover instead of pausing, watchdog."""

import copy
import subprocess
from types import SimpleNamespace
import threading
import unittest
import uuid
from unittest.mock import Mock, patch

import manager
import recommend
import switch_rules
from demand_fallback import MODEL as GPT_OSS
from demand_optimizer import POLICY_REVISION, policy, upgraded_policy
from demand_targets import GEMMA
from model_combinations import selection_key
from optimizer import Optimizer, session_key
from prewarm import WarmupError
import test_demand_controller as controller
import test_optimizer as fixtures
import test_stall_recovery as stall_fixtures
from test_fixtures_demand import NOW, decision as base_view

# Andrew's saved revision-2 policy (optimizer-settings, Sep 27), before managerStrategy existed.
SAVED = {
    'minRunMinutes': 30,
    'confirmationMinutes': 5,
    'improvementPercent': 20,
    'planningMinutes': 60,
    'minimumNetUsd': 0.02,
    'maxSwitchesPerDay': 24,
    'maxDowntimeMinutes': 60,
    'memoryHeadroomGB': 1,
    'idleEscapeMinutes': 20,
    'trialMinutes': 15,
    'trialCooldownMinutes': 30,
    'fallbackEnabled': 1,
    'targetUsdPerHour': 0.2,
    'baselineLearningEnabled': 1,
    'protectUsdPerHour': 0.12,
    'learningMinutesPerDay': 180,
}


def minutes(rate, hours, end=NOW):
    count = int(hours * 60)
    return [{'at': end - (count - i) * 60, 'seconds': 60, 'usd': rate / 60} for i in range(count)]


def row(model, available=True, after=40, required=30):
    return {
        'id': model,
        'available': available,
        'selected': True,
        'reason': None if available else 'Not active in the network catalog',
        'loadBudget': {'afterUnloadGB': after, 'requiredGB': required},
    }


def context(current, home='a', rows=None, blocked=None, source='history'):
    return {
        'current': current,
        'home': {'model': home, 'source': source, 'at': NOW - 90000, 'usdPerHour': 0.108}
        if home
        else None,
        'rows': {r['id']: r for r in rows or [row('a'), row('b'), row(GPT_OSS), row('new')]},
        'rules': policy(),
        'blocked': blocked or {},
    }


def managed(legacy, current='a', home='a', state=None, **kwargs):
    state = state or {'mode': 'demand', 'demandPolicy': policy()}
    return manager.decide(legacy, state, context(current, home, **kwargs), NOW)


def estimate(usd):
    """An estimate as recommend.gather gives it: this Mac's own recent pay."""
    return {'usdPerHour': usd, 'low': usd / 3, 'high': usd * 3, 'tier': 'own', 'switchable': True}


def custom_rules():
    """A plan with Custom switch rules saved (none set: switch_rules.propose is patched)."""
    rules = {'version': 1, 'revision': 1, 'mode': 'custom', 'rules': {}}
    return {'mode': 'demand', 'demandPolicy': policy(), switch_rules.STATE_KEY: rules}


def holds(test, d, home='a'):
    test.assertIsNone(d['target'])
    test.assertIsNone(d['kind'])
    test.assertTrue(d['reason'].startswith('Running %s until' % home), d['reason'])
    test.assertEqual(d['manager']['action'], 'hold')


# What a policy saved under demand following keeps (beta 58 drops its own keys).
KEPT = {k: SAVED[k] for k in ('minRunMinutes', 'confirmationMinutes', 'maxSwitchesPerDay',
                               'maxDowntimeMinutes', 'memoryHeadroomGB')}  # fmt: skip


class PolicyMigrationTests(unittest.TestCase):
    def test_saved_revision_two_policy_loads_as_manager_and_keeps_every_choice(self):
        result = upgraded_policy(copy.deepcopy(SAVED), 2)
        self.assertEqual(POLICY_REVISION, 5)
        self.assertEqual(result, {**KEPT, 'managerStrategy': 1, 'managerExcursions': 1})
        self.assertEqual(manager.strategy(result), 'manager')

    def test_the_removed_strategy_loads_as_the_manager_once(self):
        self.assertEqual(upgraded_policy({**SAVED, 'managerStrategy': 0}, 3)['managerStrategy'], 1)
        # A beta 57 save (revision 4, switching turned off once) may still have it.
        self.assertEqual(upgraded_policy({**SAVED, 'managerStrategy': 0}, 4)['managerStrategy'], 1)
        with self.assertRaises(ValueError):  # a revision-5 save never has it
            upgraded_policy({**SAVED, 'managerStrategy': 0}, 5)

    def test_strategy_accepts_only_the_manager(self):
        self.assertEqual(manager.strategy(policy()), 'manager')
        for bad in (0, 2, True, 'manager', 0.5, None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                policy({'managerStrategy': bad})

    def test_reopened_demand_plan_stays_on_and_unknown_keys_are_dropped(self):
        f = fixtures.ControllerTests('setUp')
        f.setUp()
        self.addCleanup(f.tearDown)
        f.o.state.update(mode='demand', demandPolicy=copy.deepcopy(SAVED), demandPolicyRevision=2)
        f.o.save()
        reopened = Optimizer(f.h, f.net, f.tmp.name, threading.Event(), Mock())
        self.assertEqual(reopened.state['mode'], 'demand')
        # Beta 57: model switching on evidence is turned off once on reopening (Autopilot floor).
        self.assertEqual(
            reopened.state['demandPolicy'], {**KEPT, 'managerStrategy': 1, 'managerExcursions': 0}
        )
        self.assertEqual(reopened.state['demandPolicyRevision'], 5)
        # A key this build doesn't know (another build saved it) no longer turns the manager
        # off after an update: it is dropped and every known choice kept (test_field_reports).
        f.o.state['demandPolicy'] = {**SAVED, 'futureKey': 1}
        f.o.save()
        reopened = Optimizer(f.h, f.net, f.tmp.name, threading.Event(), Mock())
        self.assertEqual(reopened.state['mode'], 'demand')
        self.assertEqual(
            reopened.state['demandPolicy'], {**KEPT, 'managerStrategy': 1, 'managerExcursions': 0}
        )


class HomeTests(unittest.TestCase):
    def home(self, saved=None, current='x', allowed=(), recommended=None):
        m = {'home': saved} if saved else {}
        if recommended:
            m['recommended'] = recommended
        return manager.choose_home(m, current, set(allowed) | {current}, NOW)

    def test_pin_wins_then_recommendeds_target_then_the_model_serving(self):
        target = {'on': True, 'target': {'model': 'c', 'since': NOW - 60}}
        self.assertEqual(self.home(manager.pin('b', NOW), recommended=target)['model'], 'b')
        self.assertEqual(
            self.home(recommended=target, current='b'),
            {'model': 'c', 'source': recommend.SOURCE, 'at': NOW - 60},
        )
        self.assertEqual(self.home(current='b'), {'model': 'b', 'source': 'current', 'at': NOW})
        # The model it ran is not kept once another serves: only your pick stays as saved.
        saved = {'model': 'b', 'source': 'current', 'at': NOW - 60}
        self.assertEqual(self.home(saved, current='c', allowed={'b'})['model'], 'c')


class DecisionTests(unittest.TestCase):
    """The Manager's decisions over demand_optimizer.view's display."""

    def test_a_better_paying_model_alone_never_moves_the_mac(self):
        """The view shows b paying more here (what demand following took as a paid upgrade);
        the Manager runs Recommended's target."""
        shown = base_view()
        b = next(r for r in shown['opportunities'] if r['model'] == 'b')
        self.assertGreater(b['netGainUsd'], 0)
        d = managed(shown, source=recommend.SOURCE)
        self.assertIsNone(d['target'])
        self.assertEqual(d['manager']['action'], 'hold')
        self.assertEqual(d['reason'], 'Running the recommended model a (about $0.108/h here).')
        holds(self, managed(shown))  # the model it ran, until a model is recommended
        self.assertIsNone(shown.get('manager'))  # the input is not mutated

    def test_it_moves_to_the_target_unless_memory_retry_or_failed_pin_hold_it(self):
        follow = {'source': recommend.SOURCE}
        d = managed(base_view(), current='b', **follow)
        self.assertEqual((d['target'], d['kind']), ('a', recommend.KIND))
        self.assertEqual(d['reason'], 'Moving to the recommended model a (about $0.108/h here).')
        self.assertEqual(d['sourceAt'], NOW)
        short = managed(base_view(), current='b', rows=[row('a', after=30.5), row('b')], **follow)
        self.assertIsNone(short['target'])
        self.assertIn(
            'Waiting to move to the recommended model a: waiting for enough free memory',
            short['reason'],
        )
        state = {
            'mode': 'demand',
            'demandPolicy': policy(),
            'manager': {'homeRetry': {'model': 'a', 'until': NOW + 60, 'failures': 1}},
        }
        self.assertIsNone(managed(base_view(), current='b', state=state, **follow)['target'])
        state['manager'] = {'retryAt': NOW + 60}
        self.assertIsNone(managed(base_view(), current='b', state=state, **follow)['target'])
        pinned = context('b', 'a', source='manual')
        pinned['home']['failedAt'] = NOW - 5
        d = manager.decide(base_view(), {'mode': 'demand'}, pinned, NOW)
        self.assertIsNone(d['target'])
        self.assertIn('Your pick a could not be restored', d['reason'])

    def test_the_retry_hold_names_when_the_load_failed_and_when_it_ends(self):
        """Oct 15: a load that failed at 6:03 PM read "retrying after a failed load at 7:03 PM",
        the end of the one-hour hold, which looked like a wrong clock. Both times are named."""
        hold = {'model': 'a', 'until': NOW + 3600, 'failures': 1}
        state = {'mode': 'demand', 'demandPolicy': policy(), 'manager': {'homeRetry': hold}}
        saved_before = (  # a hold kept from before the failure time was saved ('at')
            'Waiting to move to the recommended model a: its last load failed, so BloomGauge tries again '
            'at %s.' % manager.clock(NOW + 3600)
        )
        d = managed(base_view(), current='b', state=state, source=recommend.SOURCE)
        self.assertIsNone(d['target'])
        self.assertIn(saved_before, d['reason'])
        hold['at'] = NOW
        d = managed(base_view(), current='b', state=state, source=recommend.SOURCE)
        self.assertIsNone(d['target'])
        self.assertIn(
            'Waiting to move to the recommended model a: its load failed at %s, so BloomGauge tries again '
            'at %s.' % (manager.clock(NOW), manager.clock(NOW + 3600)),
            d['reason'],
        )
        self.assertNotIn('retrying after a failed load', d['reason'])
        self.assertIsNone(manager.retry_hold(state['manager'], 'a', NOW + 3601))  # over
        self.assertIsNone(manager.retry_hold(state['manager'], 'b', NOW))  # another model

    def test_a_start_failed_in_darkbloom_s_drain_needs_the_same_session_and_a_failed_drain(self):
        """The CLI's drain gave up (lifecycle timedOut) in the provider session that was running
        when the command went out; anything else is a start that failed on its own."""
        raw = {
            'attestation_public_key': 'k',
            'started_at': 100,
            'pid': 1,
            'advertised_models': ['a'],
        }
        before = session_key(raw)
        failed = {**raw, 'lifecycle': {'outcome': 'timedOut', 'remaining': 1}}
        self.assertTrue(manager.drain_timed_out(before, failed))
        for what, after in (
            ('still draining', {**raw, 'lifecycle': {'outcome': 'draining'}}),
            ('not failed', raw),
            ('a failed model switch', {**raw, 'model_switch': {'outcome': 'failed'}}),
            ('another process', {**failed, 'pid': 2}),
            ('another session', {**failed, 'started_at': 200}),
            ('another model list', {**failed, 'advertised_models': ['b']}),
            ('unreadable', None),
        ):
            with self.subTest(what):
                self.assertFalse(manager.drain_timed_out(before, after))
        self.assertFalse(manager.drain_timed_out(None, failed))  # nothing known before the command
        # `darkbloom switch` (1.64) keeps the process: its drain ends in model_switch, and only
        # for a switch BloomGauge sent
        switched = {**raw, 'model_switch': {'outcome': 'timedOut', 'remaining': 1}}
        self.assertTrue(manager.drain_timed_out(before, switched, switch=True))
        self.assertTrue(manager.drain_timed_out(before, {**raw, 'model_switch': {'outcome': 'failed'}}, True))
        self.assertFalse(manager.drain_timed_out(before, switched))
        self.assertFalse(manager.drain_timed_out(before, {**raw, 'model_switch': {'outcome': 'draining'}}, True))
        self.assertFalse(manager.drain_timed_out(before, {**switched, 'started_at': 200}, True))

    def test_pin_is_held_and_never_offered_your_switch_rules_trip(self):
        proposal = Mock(return_value={'target': 'b', 'reason': 'x', 'predictedUsdPerHour': 1})
        with patch('switch_rules.propose', proposal):
            d = managed(base_view(), current='a', source='manual', state=custom_rules())
        self.assertIsNone(d['target'])
        self.assertEqual(
            d['reason'], 'Holding your pick a. BloomGauge will not switch away from it.'
        )
        self.assertTrue(d['manager']['pinned'])
        proposal.assert_not_called()

    def test_your_switch_rules_proposal_contract(self):
        """Custom rules are the one way a trip leaves now (the evidence lane went with the home
        model): a good proposal is taken, a bad one holds."""
        good = {'target': 'b', 'reason': 'your rule for b.', 'predictedUsdPerHour': 0.2}
        with patch('switch_rules.propose', Mock(return_value=good)) as hook:
            d = managed(base_view(), state=custom_rules())
        state, ctx, _ruling, now = hook.call_args.args
        self.assertEqual((now, ctx['current'], ctx['home']['model']), (NOW, 'a', 'a'))
        self.assertEqual((d['target'], d['kind']), ('b', 'excursion'))
        self.assertTrue(d['reason'].startswith('Excursion to b: your rule for b.'), d['reason'])
        for bad, kwargs in (
            ({**good, 'target': 'a'}, {}),
            ({**good, 'predictedUsdPerHour': None}, {}),
            ({**good, 'target': selection_key(['a', 'b'])}, {}),
            (good, {'blocked': {'b': NOW + 60}}),
            (good, {'rows': [row('a'), row('b', available=False)]}),
        ):
            with self.subTest(bad=bad, kwargs=kwargs):
                with patch('switch_rules.propose', Mock(return_value=bad)):
                    holds(self, managed(base_view(), state=custom_rules(), **kwargs))
        with patch('switch_rules.propose', Mock(return_value=good)) as hook:
            holds(self, managed(base_view()))  # Off: no trip is proposed
        hook.assert_not_called()

    def test_a_trial_holds_until_it_ends_then_returns_and_a_retired_trip_comes_back(self):
        trial = {
            'kind': manager.TRIAL_KIND,
            'target': 'b',
            'from': 'a',
            'startedAt': NOW - 600,
            'maxMinutes': 60,
        }
        state = {'mode': 'demand', 'demandPolicy': policy(), 'manager': {'excursion': trial}}
        d = managed(base_view(), current='b', state=state)
        self.assertIsNone(d['target'])
        self.assertEqual(d['manager']['action'], 'excursion')
        self.assertTrue(d['reason'].startswith('Trying b, as you asked.'), d['reason'])
        trial['startedAt'] = NOW - 3600
        d = managed(base_view(), current='b', state=state)
        self.assertEqual(
            (d['target'], d['kind'], d['manager']['action']), ('a', 'home', 'end-excursion')
        )
        trial['startedAt'] = NOW - 600
        manager.end_excursion(state, 'you ended it', NOW)
        d = managed(base_view(), current='b', state=state)
        self.assertEqual(d['target'], 'a')
        self.assertIn('you ended it', d['reason'])
        # A trip of the evidence lane, saved by an older build, comes back at once.
        old = {'target': 'b', 'from': 'a', 'startedAt': NOW - 600, 'reason': 'demand'}
        state['manager'] = {'excursion': old}
        d = managed(base_view(), current='b', state=state)
        self.assertEqual((d['target'], d['kind']), ('a', 'home'))
        self.assertIn('removed in 1.66', d['reason'])

    def test_control_errors_and_missing_home_hold_the_current_model(self):
        d = managed({**base_view(), 'controlError': 'Demand following compares solo models.'})
        self.assertIsNone(d['target'])
        self.assertEqual(d['reason'], 'Demand following compares solo models.')
        d = managed(base_view(), home=None)
        self.assertIsNone(d['target'])
        self.assertIn('No model to run yet', d['reason'])


class Harness(unittest.TestCase):
    setUp_base = fixtures.ControllerTests.setUp
    tearDown = fixtures.ControllerTests.tearDown
    manual_payload = fixtures.ControllerTests.manual_payload

    def setUp(self):
        self.setUp_base()
        self.o.state.update(mode='demand', demandPolicy=policy(), expectedModel='a')
        self.o.state['manager'] = {
            'home': {'model': 'a', 'source': 'history', 'at': self.now - 90000}
        }
        process = patch('manager.matching_process', return_value=True)
        process.start()
        self.addCleanup(process.stop)
        self.o.tick_demand = Mock()
        self.o.command = Mock()
        self.o.verify_started = Mock(return_value=True)
        self.o.perform_prewarm = Mock(return_value=True)

    def dark(self, session=0, **changes):
        """A provider session started at `session` that advertises a model but never loaded it."""
        self.o.raw.update(
            warm_models=[],
            started_at=self.now + session,
            pid=2,
            stats={'requests_served': 0, 'tokens_generated': 0},
            **changes,
        )

    def at(self, offset, online=True, written=True):
        now = self.now + offset
        self.o.live.update(at=now)
        self.o.live['provider']['online'] = online
        self.o.live['hardware']['at'] = now
        self.o.live['earnings']['updatedAt'] = now
        self.o.identity_at = now
        self.o.discovery_at = now
        if written:  # a stopped provider stops writing daemon-state
            self.o.raw['written_at'] = now
        self.o.read_state.return_value = copy.deepcopy(self.o.raw)
        self.net.snapshot.return_value['capacity']['updatedAt'] = now
        with patch('optimizer.time.time', return_value=now), patch(
            'manager.time.time', return_value=now
        ):
            self.o.tick(now)
            if self.o.worker:
                self.o.worker.join(2)
        return now

    def ticks(self, start, end, step=60):
        # The control loop ticks every 15 s; a longer gap is a wake from sleep.
        for offset in range(start, end + 1, step):
            self.at(offset)

    def events(self, kind):
        return [
            r[0]
            for r in self.h.db.execute(
                'SELECT detail FROM opt_events WHERE kind=? ORDER BY id', (kind,)
            )
        ]

    def target(self, model):
        """Recommended's target (recommend.follow) is `model`: the model the Manager runs."""
        since = self.now - 90000
        self.o.state['manager']['recommended'] = {
            'on': True,
            'at': since,
            'target': {'model': model, 'since': since},
        }

    def restores(self):
        return [c.args[0] for c in self.o.command.call_args_list]

    def loads(self):
        return [c.args[0] for c in self.o.perform_prewarm.call_args_list]


class WatchdogTests(Harness):
    def test_cold_home_is_force_loaded_after_the_window_and_automation_stays_on(self):
        self.dark()
        self.ticks(0, 540)
        self.assertEqual((self.restores(), self.loads()), ([], []))
        self.assertIn('a has not been ready since', self.o.detail)
        self.assertIn('nothing is loaded and no work has arrived', self.o.detail)
        self.assertIn('BloomGauge restores a', self.o.detail)
        self.at(600)
        # The right model was selected but cold: load it through the local endpoint, no restart.
        self.assertEqual((self.restores(), self.loads()), ([], ['a']))
        self.assertEqual(self.o.state['mode'], 'demand')
        self.assertEqual(self.o.state['lastSwitchResult']['outcome'], 'recovered')
        self.assertNotIn('pending', self.o.state)
        self.assertIn('Watchdog restored a after', self.events('manager-notice')[0])

    def test_restart_restores_another_home_without_force(self):
        self.target('b')
        self.dark()
        self.ticks(0, 600)
        self.assertEqual((self.restores(), self.loads()), (['b'], []))
        self.assertEqual(self.o.verify_started.call_args.args[4], manager.MEMORY_WAIT_SECONDS)
        self.assertEqual(self.o.state['expectedModel'], 'b')
        self.assertIn('--force is never used', self.events('switching')[0])

    def downloaded(self, *models):
        """Optimizer.local: the models `darkbloom models list --all` shows on this Mac."""
        self.o.local = [{**self.o.local[0], 'id': m} for m in models]

    def listed_for_the_worker(self, listed):
        """provider.toml reads `listed()` from the restore worker on (Darkbloom's app, the start
        picker), after the dispatch."""
        toml = self.o.home / '.config/darkbloom/provider.toml'
        options = self.o.read_options.return_value

        def read_options(*args, **kwargs):
            if threading.current_thread() is not threading.main_thread():  # the worker
                toml.parent.mkdir(parents=True, exist_ok=True)
                toml.write_text(listed())
            return options

        self.o.read_options = Mock(side_effect=read_options)
        return toml

    def test_a_restore_never_replaces_a_list_of_three_or_more_models(self):
        """MULTIMODEL-KEEP-EARNING.md (Oct 2): provider.toml comes to list four models between
        the dispatch and the restore worker (Darkbloom's app, the start picker). The worker's
        own check, under the command lock, refuses it like an outside change: nothing is sent,
        and the restore waits to retry. Only two of the four are downloaded (the fixture's a
        and b; Darkbloom fetches the others): the list still counts as written (b51)."""
        self.target('b')
        self.dark()
        self.assertEqual(manager.downloaded_models(self.o, now=self.now), {'a', 'b'})
        listed = '[backend]\nenabled_models = [ "a", "b", "c", "d" ]\n'
        toml = self.listed_for_the_worker(lambda: listed)
        self.ticks(0, 600)
        self.assertEqual((self.restores(), self.loads()), ([], []))
        self.assertEqual(toml.read_bytes(), listed.encode())
        m = self.o.state['manager']
        self.assertIn('Darkbloom is set to run 4 models', m.get('restoreBlocker') or '')
        self.assertNotIn('lastSwitchResult', self.o.state)  # nothing was attempted
        self.assertEqual(self.events('switching'), [])
        # Two models listed are a selection like any other: the restore goes ahead.
        listed = '[backend]\nenabled_models = [ "a", "b" ]\n'
        self.o.state['manager'].pop('restoreAt', None)
        self.ticks(660, 1200)
        self.assertEqual(self.restores(), ['b'])

    def test_a_restore_never_replaces_an_empty_list_that_serves_three_or_more_models(self):
        """`enabled_models = []`: Darkbloom serves every downloaded model (Darkbloom.swift:
        160-161), four here, and `start --model` would shrink them to one."""
        self.target('b')
        self.dark()
        self.downloaded('a', 'b', 'c', 'd')
        self.listed_for_the_worker(lambda: '[backend]\nenabled_models = []\n')
        self.ticks(0, 600)
        self.assertEqual((self.restores(), self.loads()), ([], []))
        blocker = self.o.state['manager'].get('restoreBlocker') or ''
        self.assertIn('Darkbloom is set to run 4 models', blocker)

    def test_window_covers_a_drain_and_three_median_loads(self):
        self.assertEqual(self.o.manager.window({'version': '0.9.8'}), 600)
        self.assertEqual(self.o.manager.window({'version': '0.9.9'}), 600 + 3 * 90)
        for downtime in (60, 80, 100):
            self.o.store.event(
                'acct', self.live['device'], self.now, 'switched', 'a', 'ok', downtime
            )
        self.o.manager.load_cache = (0, 0)
        self.assertEqual(self.o.manager.window({'version': '0.9.9'}), 600 + 3 * 80)

    def test_never_fires_during_a_099_drain_offline_provider_or_idle_unload(self):
        self.dark(version='0.9.9', lifecycle={'outcome': 'draining', 'remaining': 1})
        self.ticks(0, 3000)
        self.assertEqual(self.restores(), [])
        self.assertIn('draining', self.o.detail)
        self.o.raw['lifecycle'] = {'outcome': 'serving', 'remaining': 0}
        for offset in range(3060, 5000, 60):
            self.at(offset, online=False)
        self.assertEqual(self.restores(), [])
        # A session that served and was then unloaded by the idle timeout the user chose rests
        # (with Darkbloom's default the manager loads it again: test_manager_control_path).
        toml = self.o.home / '.config/darkbloom/provider.toml'
        toml.parent.mkdir(parents=True, exist_ok=True)
        toml.write_text('[backend]\nidle_timeout_mins = 30\n')
        self.o.raw['warm_models'] = ['a']
        self.at(5040)
        self.o.raw.update(warm_models=[], stats={'requests_served': 5, 'tokens_generated': 50})
        self.ticks(5100, 7000)
        self.assertEqual((self.restores(), self.loads()), ([], []))

    def timed_out(self, command=None):
        """Darkbloom's CLI drain timed out (darkbloom-code §3 B7): admission closed, the model
        still loaded, the launch agent disabled, and nothing reopens it. `command`: the
        BloomGauge command (optimizer.note_command) sent just before it."""
        if command:
            self.o.state['providerCommand'] = {'at': self.now, 'action': command, 'model': 'a'}
        self.o.service_disabled.return_value = True
        self.o.raw.update(
            version='0.9.11',
            warm_models=['a'],
            lifecycle={'outcome': 'timedOut', 'remaining': 1},
            inference_active=True,
        )

    def test_a_drain_that_timed_out_is_repaired_once_the_request_ends(self):
        """BloomGauge's own start timed out in its drain (Guardian replay: 146 failed stall
        restarts, dark until the user). Darkbloom says so outright (lifecycle timedOut) and
        nothing will reopen it, so no ~10-min window: the watchdog restarts it as soon as the
        Mac is quiet (Andrew, Oct 25: "repair restart waits for quiet, 30 min cap"; before, Sep 29,
        at once). While the request its drain waited for still runs, a start would drain behind
        that request, time out again and spend the restart budget, so nothing is sent. Never a
        local reload. A restore that leaves the same state gets the usual window (W = 10 min, no
        drain allowance), never a loop."""
        self.timed_out('start')
        self.assertEqual(manager.loaded(self.o.raw, self.now), (False, False))
        self.o.manager.observed_since = self.now - 3600  # BloomGauge has run for an hour
        self.ticks(0, 1500)  # 25 minutes behind the same request
        self.assertEqual((self.restores(), self.loads()), ([], []))
        self.assertIn('A request is still running', self.o.detail)
        self.assertIn('Darkbloom takes nothing new meanwhile', self.o.detail)
        self.o.raw['inference_active'] = False  # the request ended
        self.at(1560)
        self.assertEqual((self.restores(), self.loads()), (['a'], []))
        # The fake restore "worked" but Darkbloom still reports the timed-out drain.
        self.ticks(1620, 2100)
        self.assertEqual((self.restores(), self.loads()), (['a'], []))
        self.assertIn('Darkbloom has admitted no work since', self.o.detail)
        self.ticks(2160, 2220)  # W = 10 min from that restore: no 600-s drain allowance on top
        self.assertEqual((self.restores(), self.loads()), (['a', 'a'], []))
        # A drain still in progress is waited out, as before.
        self.assertIsNone(manager.provider_busy({'lifecycle': {'outcome': 'timedOut'}}))
        self.assertEqual(manager.provider_busy({'lifecycle': {'outcome': 'draining'}}), 'draining')

    def test_a_quiet_mac_is_repaired_at_once(self):
        """Nothing in flight when the drain timed out: nothing to wait for, as before."""
        self.timed_out('start')
        self.o.raw['inference_active'] = False
        self.o.manager.observed_since = self.now - 3600
        self.at(0)
        self.assertEqual((self.restores(), self.loads()), (['a'], []))

    def capped(self, flag):
        self.timed_out('start')
        self.o.raw['inference_active'] = flag
        self.o.manager.observed_since = self.now - 3600
        self.ticks(0, 1740)
        self.assertEqual(self.restores(), [])
        self.assertIn('stops waiting at', self.o.detail)
        self.ticks(1800, 1860)
        self.assertEqual(self.restores(), ['a'])

    def test_the_repair_stops_waiting_for_quiet_after_30_minutes(self):
        """The cap runs from when the failed drain was first seen. At 30 minutes the repair goes
        as it did before the wait existed (its restart drains behind the request, cancelling
        nothing)."""
        self.capped(True)

    def test_an_unknown_request_state_waits_only_for_the_cap(self):
        """Darkbloom not saying whether a request runs (None) counts as one, for the cap only."""
        self.capped(None)

    def test_the_30_minutes_survive_a_restart_of_the_app(self):
        """The wait is measured from the failure's own time kept in the saved state, not from
        when this app run first looked: reopening BloomGauge does not start it over."""
        self.timed_out('start')
        self.o.manager.observed_since = self.now - 3600
        self.o.state['providerCommand']['at'] = self.now - 2400  # the start whose drain failed
        self.o.state['lastSwitchFailure'] = {'model': 'a', 'stage': 'start', 'at': self.now - 1700}
        self.o.manager.drain = None  # a fresh app run: no in-memory record
        self.ticks(0, 60)
        self.assertEqual(self.restores(), [])
        self.assertEqual(self.o.state['manager']['quietWait']['since'], self.now - 1700)
        self.ticks(120, 180)  # 1820 s and more after the failure
        self.assertEqual(self.restores(), ['a'])

    def test_a_failure_older_than_the_last_command_does_not_start_the_cap(self):
        """lastSwitchFailure is never cleared. A start BloomGauge sends hours after an earlier
        failure in the same Darkbloom session (a stall restart, a keep-loaded start) and whose own
        drain times out behind a request is a new failure: the 30 minutes run from when it was
        seen, not from the old one, whose 30 minutes were long over (Oct 25 review)."""
        self.timed_out('start')  # BloomGauge's own start at `now`
        self.o.manager.observed_since = self.now - 3600
        self.o.raw['started_at'] = self.now - 14400  # the session is older than the failure
        self.o.state['lastSwitchFailure'] = {'model': 'a', 'stage': 'start', 'at': self.now - 7200}
        self.ticks(0, 1740)
        self.assertEqual(self.restores(), [])
        self.assertEqual(self.o.state['manager']['quietWait']['since'], self.now)
        self.assertIn('stops waiting at', self.o.detail)
        self.ticks(1800, 1860)
        self.assertEqual(self.restores(), ['a'])

    def test_a_command_record_that_is_not_readable_is_no_reason_to_distrust_the_failure(self):
        self.timed_out('start')
        self.o.manager.observed_since = self.now - 3600
        self.o.state['providerCommand'] = 'unreadable'
        self.o.state['lastSwitchFailure'] = {'model': 'a', 'stage': 'start', 'at': self.now - 1700}
        self.ticks(0, 60)
        self.assertEqual(self.restores(), [])
        self.assertEqual(self.o.state['manager']['quietWait']['since'], self.now - 1700)

    def failed_restore(self, session):
        """The Manager's own restore of a (the home) died in its start: `session` is the provider
        session it recorded when the command went out; Darkbloom's drain then timed out."""
        self.timed_out('start')
        self.o.read_state.return_value = copy.deepcopy(self.o.raw)
        self.o.state['pending'] = {
            'model': 'a',
            'kind': 'manager-restore',
            'purpose': 'watchdog',
            'session': session,
        }
        self.o.manager.restored(
            'a',
            'watchdog',
            'acct',
            self.live['device'],
            (self.now, self.now - 300),
            (True, False, 'start', 'startup-command', ''),
        )

    def test_a_restore_that_failed_in_darkbloom_s_drain_does_not_hold_the_home_back(self):
        """The Manager's own restore can die in the same drain (a request outlasted it): the
        model was never started, so the home is not held back as a failed load, and the text
        says what happened. The restore still counts as one of the watchdog's two tries."""
        self.failed_restore(session_key(self.o.raw))
        m = self.o.state['manager']
        self.assertNotIn('homeRetry', m)
        self.assertIn(
            'A request outlasted Darkbloom’s 10-minute wait, so restoring a never started.',
            self.o.detail,
        )
        self.assertNotIn('did not verify', self.o.detail)
        self.assertEqual(self.o.state['lastSwitchFailure']['stage'], 'start')
        self.assertEqual(m['watchdog']['attempts'], 1)

    def test_a_restore_that_failed_on_its_own_still_holds_the_home_back(self):
        """Nothing in Darkbloom's state says its drain failed in this session (a new process
        replaced it, or the start itself failed): the failed load is held, as before."""
        self.failed_restore('another-session')
        m = self.o.state['manager']
        self.assertEqual(m['homeRetry']['model'], 'a')
        self.assertIn('Restoring a did not verify', self.o.detail)

    def turn_on(self, offset):
        """You turn the Manager On `offset` seconds from the start of the test."""
        with self.o.lock:
            self.o.manager.user_started(self.now + offset)

    def test_on_into_a_dark_spell_goes_home_after_the_grace_not_the_window(self):
        """G2 (stall report, Oct 14): the Mac had been dark 2 min 40 s when you turned the Manager
        On, and the status promised the restore for the end of a window counted from the start of
        that spell (13 min). The spell was already running when you decided: the first restore
        goes at On, a restart of the home model, and not at the end of the window."""
        self.target('b')
        self.o.manager.observed_since = self.now - 3600
        self.dark()
        self.ticks(0, 240)
        self.assertEqual((self.restores(), self.loads()), ([], []))
        self.assertIn('BloomGauge restores b', self.o.detail)
        self.turn_on(240)
        self.at(300)
        self.assertEqual((self.restores(), self.loads()), (['b'], []))
        # One restore, not a loop: the next one follows the usual retry rules.
        self.ticks(360, 420)
        self.assertEqual(self.restores(), ['b'])

    def test_on_never_restores_before_the_dark_spell_outlasted_the_grace(self):
        """A model that is going to load by itself has done so within the grace a failed switch
        gets (RESTORE_GRACE_SECONDS); On a minute into the spell waits for the rest of it."""
        self.target('b')
        self.o.manager.observed_since = self.now - 3600
        self.dark()
        self.ticks(0, 60)
        self.turn_on(60)
        self.at(120)
        self.assertEqual(self.restores(), [])
        self.at(manager.RESTORE_GRACE_SECONDS)
        self.assertEqual(self.restores(), ['b'])

    def test_a_dark_spell_that_begins_after_on_waits_the_whole_window(self):
        """Only a spell that was running when you turned the Manager On gets the shorter wait."""
        self.target('b')
        self.turn_on(-60)
        self.dark()
        self.ticks(0, 540)
        self.assertEqual((self.restores(), self.loads()), ([], []))
        self.at(600)
        self.assertEqual(self.restores(), ['b'])
        # A model that was ready since On starts the next spell from scratch.
        self.o.raw.update(warm_models=['a'], stats={'requests_served': 5, 'tokens_generated': 50})
        self.ticks(660, 720)
        self.assertIsNone(self.o.manager.on_at)

    def test_every_gate_still_holds_after_on_into_a_dark_spell(self):
        """G2 only shortens the wait: work in flight, a drain and an outage are waited out as
        before, whenever On was pressed."""
        self.target('b')
        self.o.manager.observed_since = self.now - 3600
        self.dark(version='0.9.9', lifecycle={'outcome': 'draining', 'remaining': 1})
        self.ticks(0, 240)
        self.turn_on(240)
        self.ticks(300, 1500)
        self.assertEqual(self.restores(), [])
        self.assertIn('draining', self.o.detail)
        self.o.raw.update(lifecycle={'outcome': 'serving', 'remaining': 0}, inference_active=None)
        self.ticks(1560, 1800)
        self.assertEqual(self.restores(), [])
        self.assertIn('Work is in flight', self.o.detail)
        self.o.raw['inference_active'] = False
        self.at(1860)
        self.assertEqual(self.restores(), ['b'])

    def test_on_does_not_hurry_a_restore_that_already_failed(self):
        """After the watchdog's first restore the retry follows its own grace and back-off; On
        again does not start the first-restore shortcut over."""
        self.target('b')
        self.o.manager.observed_since = self.now - 3600
        self.dark()
        self.ticks(0, 240)
        self.turn_on(240)
        self.at(300)
        self.assertEqual(self.restores(), ['b'])
        self.o.command.reset_mock()
        self.turn_on(330)
        self.ticks(360, 420)
        self.assertEqual(self.restores(), [])

    def every_download(self, *downloaded):
        """provider.toml says `enabled_models = []` (every downloaded model) and `downloaded`
        are on this Mac; `darkbloom restart` is recorded, not run."""
        toml = self.o.home / '.config/darkbloom/provider.toml'
        toml.parent.mkdir(parents=True, exist_ok=True)
        toml.write_text('[backend]\nenabled_models = []\nidle_timeout_mins = 60\n')
        self.downloaded(*downloaded)
        self.o.restart_service = Mock()
        return toml, toml.read_bytes()

    def test_a_restore_keeps_every_downloaded_model_with_a_plain_restart(self):
        """B52 (Oct 3): with `enabled_models = []` and one or two models downloaded, the
        restore's `start --model a` would write enabled_models = ["a"], and a model downloaded
        later would no longer be served. The same restore is a plain `darkbloom restart`, and
        provider.toml stays byte for byte."""
        toml, before = self.every_download('a')
        self.timed_out('start')
        self.o.manager.observed_since = self.now - 3600
        self.at(0)  # its request still runs: the restart waits for a quiet Mac (Oct 25)
        self.assertEqual(self.o.restart_service.call_count, 0)
        self.o.raw['inference_active'] = False
        self.at(60)
        self.assertEqual((self.restores(), self.loads()), ([], []))
        self.assertEqual(self.o.restart_service.call_count, 1)
        who, why = self.o.restart_service.call_args.args
        self.assertEqual(who, 'manager.watchdog')
        self.assertEqual(self.o.verify_started.call_args.args[0], 'a')
        self.assertEqual(toml.read_bytes(), before)
        self.assertEqual(self.o.state['lastSwitchResult']['outcome'], 'recovered')

    def test_a_manager_pick_of_another_model_still_names_it(self):
        """A target other than what Darkbloom serves by itself is the manager's own model
        change: only `start --model` makes it (and it rewrites the list, as any pick does)."""
        self.every_download('a', 'b')
        self.target('b')
        self.dark()
        self.ticks(0, 600)
        self.assertEqual(self.restores(), ['b'])
        self.o.restart_service.assert_not_called()

    def test_a_stop_whose_drain_timed_out_is_never_repaired(self):
        """Review A1: `darkbloom stop`, Darkbloom's Pause or Stop in BloomGauge whose drain timed
        out leaves the same shape. Unless BloomGauge's own command explains the drain, it is
        left as it is: the status says what happened and what to do, one notice, no command."""
        for command, words in ((None, 'not a BloomGauge command'), ('stop', 'Your Stop didn’t')):
            with self.subTest(command=command):
                self.h.db.execute("DELETE FROM opt_events WHERE kind='manager-notice'")
                self.o.command.reset_mock()
                self.o.manager.drain = None
                self.o.state.pop('providerCommand', None)
                self.timed_out(command)
                self.ticks(0, 3600)
                self.assertEqual((self.restores(), self.loads()), ([], []))
                self.assertIn(words, self.o.detail)
                self.assertIn('Stop Darkbloom in the model controls', self.o.detail)
                self.assertEqual(len(self.events('manager-notice')), 1)
        # You turned the manager On again with it like that: yours to have repaired, once the
        # request its drain waited for ends (Oct 25: no start behind a request still running).
        with self.o.lock:
            self.o.manager.user_started(self.now + 3600)
        self.ticks(3660, 3900)
        self.assertEqual(self.restores(), [])
        self.assertIn('A request is still running', self.o.detail)
        self.o.raw['inference_active'] = False
        self.ticks(3960, 4020)
        self.assertEqual(self.restores(), ['a'])

    def test_a_drain_darkbloom_finishes_itself_is_waited_out_quietly(self):
        """A background drain (a self-update) is replaced by a new process within seconds: for
        STUCK_GRACE_SECONDS nothing is said to you or restarted, only waited."""
        self.o.raw.update(
            version='0.9.11',
            warm_models=[],
            inference_active=False,
            lifecycle={'outcome': 'drained', 'remaining': 0},
        )
        self.ticks(0, manager.STUCK_GRACE_SECONDS - 60)
        self.assertEqual((self.restores(), self.loads()), ([], []))
        self.assertIn('waits to see whether it starts again', self.o.detail)
        self.assertEqual(self.events('manager-notice'), [])
        self.o.raw.update(warm_models=['a'], lifecycle={'outcome': 'serving', 'remaining': 0},
                          started_at=self.now + 170, pid=3)  # fmt: skip
        self.ticks(manager.STUCK_GRACE_SECONDS, 900)
        self.assertEqual(self.events('manager-notice'), [])
        self.assertEqual((self.restores(), self.loads()), ([], []))

    def test_whose_drain(self):
        """manager.drain_owner: BloomGauge's command in flight or just before; your Stop."""
        raw = {'started_at': 1000, 'lifecycle': {'outcome': 'timedOut', 'remaining': 1}}
        owner = lambda state, now=2000, watching=500: manager.drain_owner(state, raw, now, watching)
        self.assertIsNone(owner({}))
        self.assertEqual(owner({'pending': {'kind': 'manager-restore'}}), 'bloomgauge')
        stop = {'pending': {'kind': 'provider', 'requestId': 'r1'},
                'providerRequests': [{'id': 'r1', 'action': 'provider-stop'}]}  # fmt: skip
        self.assertEqual(owner(stop), 'stop')
        start = {'providerCommand': {'at': 1950, 'action': 'start'}}
        self.assertEqual(owner(start), 'bloomgauge')
        self.assertEqual(owner({'providerCommand': {'at': 1950, 'action': 'stop'}}), 'stop')
        # Seen live, a command long before the drain doesn't explain it; seen after a relaunch
        # (BloomGauge was closed while it drained), one up to DRAIN_OWN_SECONDS old does.
        self.assertIsNone(owner(start, now=1950 + manager.COMMAND_SLACK_SECONDS + 1))
        late = 1950 + manager.DRAIN_OWN_SECONDS
        self.assertEqual(owner(start, now=late, watching=late - 10), 'bloomgauge')
        # A command before this session started made the session: it didn't drain it.
        self.assertIsNone(owner({'providerCommand': {'at': 900, 'action': 'start'}}, now=950))
        failure = {'lastSwitchFailure': {'stage': 'start', 'at': 1500, 'recovery': 'blocked'}}
        self.assertIsNone(owner(failure))  # seen live: its drain had the pending marker
        self.assertEqual(owner(failure, watching=1800), 'bloomgauge')  # after a relaunch

    def test_the_watchdog_waits_out_a_darkbloom_outage(self):
        """Sep 25: 85 min of "verification pending" across the fleet. Nothing on this Mac fixes
        that: no restore, a local reload included; after the problem ends the watchdog's window
        starts again from its end (plus the install's jitter)."""
        outage = {'since': self.now - 60, 'scope': 'network', 'key': None, 'dropPct': 55}
        state = {'outage': outage, 'ended': None}
        self.o.network_health = SimpleNamespace(
            jitter=30,
            outage=lambda now=None, model=None: state['outage'],
            signal=lambda now=None, model=None: 'warm',
            ended_outage=lambda now=None, model=None: state['ended'],
        )
        self.dark()
        self.ticks(0, 1800)
        self.assertEqual((self.restores(), self.loads()), ([], []))
        self.assertIn('Not restoring: nothing to fix on this Mac', self.o.detail)
        state.update(outage=None, ended={**outage, 'end': self.now + 1800, 'how': 'recovered'})
        self.ticks(1860, 1800 + 600 + 29)
        self.assertEqual((self.restores(), self.loads()), ([], []))
        self.assertIn('network problem ended at', self.o.detail)
        self.at(1800 + 600 + 30)
        self.assertEqual(self.loads(), ['a'])

    def test_load_then_restart_then_notifies_and_backs_off(self):
        self.o.perform_prewarm = Mock(side_effect=WarmupError('no', code='readiness-timeout'))
        self.o.verify_started = Mock(return_value=False)
        self.dark()
        self.ticks(0, 600)
        self.assertEqual((self.restores(), self.loads()), ([], ['a']))
        self.ticks(660, 720)  # the retry follows the short grace after the failed load
        self.assertEqual(self.restores(), [])
        self.at(780)
        self.assertEqual((self.restores(), self.loads()), (['a'], ['a']))
        wd = self.o.state['manager']['watchdog']
        self.assertEqual(wd['attempts'], 0)
        self.assertEqual(wd['backoff'], 3600)
        self.assertIn('two restores did not work', self.events('manager-notice')[0])
        self.ticks(840, 1500)
        self.assertEqual(len(self.restores() + self.loads()), 2)
        self.assertIn('tries again at', self.o.detail)
        self.assertEqual(self.o.state['mode'], 'demand')

    def test_work_in_flight_or_short_memory_waits_without_a_command(self):
        self.dark(inference_active=None)
        self.ticks(0, 660)
        self.assertEqual(self.restores(), [])
        self.assertIn('Work is in flight', self.o.detail)
        self.o.raw['inference_active'] = False
        self.o.live['hardware']['memoryAvailableGB'] = 2
        self.o.live['provider']['memoryGB'] = 0
        self.at(720)
        self.assertEqual(self.restores(), [])
        self.assertIn('Not enough free memory to restore a', self.o.detail)

    def test_sep28_idle_unloaded_home_short_only_on_file_cache_is_restored(self):
        """Sep 28 21:20-22:10: gemma idle-unloaded, 'Not enough free memory to restore' for 50 min.

        Darkbloom's idle unload leaves the weights in file cache; the same-model restore must
        count what the purge frees (like a switch does) and let the reload clear it.
        """
        self.o.manual_selection.permission_status = Mock(return_value={'status': 'ready'})
        self.dark()
        self.o.live['provider']['memoryGB'] = 0
        budget = self.o.selection_budget('a', self.o.live, self.o.raw)
        short = budget['requiredGB'] - 1.1
        self.o.live['hardware'].update(memoryAvailableGB=short, cachedFilesGB=9.6)
        self.ticks(0, 660)
        self.assertEqual(self.loads(), ['a'])
        self.assertNotIn('Not enough free memory', self.o.detail)

    def test_same_model_restart_purges_a_cold_model(self):
        self.o.manual_selection.permission_status = Mock(return_value={'status': 'ready'})
        self.o.purge_before_load = Mock(return_value=False)
        self.o.perform_prewarm = Mock(side_effect=WarmupError('no', code='readiness-timeout'))
        self.o.verify_started = Mock(return_value=False)
        self.dark()
        self.ticks(0, 780)
        self.assertEqual((self.restores(), self.loads()), (['a'], ['a']))
        self.assertEqual([c.args[0] for c in self.o.purge_before_load.call_args_list], ['a'])

    def test_a_cleanup_that_frees_too_little_holds_the_credit_instead_of_repeating(self):
        self.o.manual_selection.permission_status = Mock(return_value={'status': 'ready'})
        self.o.purge_before_load = Mock(return_value=True)  # ran, but the cache stays
        self.o.perform_prewarm = Mock(side_effect=WarmupError('no', code='readiness-timeout'))
        self.dark()
        self.o.live['provider']['memoryGB'] = 0
        budget = self.o.selection_budget('a', self.o.live, self.o.raw)
        self.o.live['hardware'].update(
            memoryAvailableGB=budget['requiredGB'] - 1.1, cachedFilesGB=9.6
        )
        self.ticks(0, 3000)
        self.assertEqual(self.restores(), [])
        self.assertEqual(self.o.purge_before_load.call_count, 1)
        self.assertEqual(self.o.state['purgeShortfall']['model'], 'a')
        self.assertEqual(self.o.state['purgeShortfall']['kind'], 'restore')  # holds an hour
        self.assertIn('Not enough free memory to restore a', self.o.detail)

    def short_on_file_cache(self):
        self.dark()
        self.o.live['provider']['memoryGB'] = 0
        budget = self.o.selection_budget('a', self.o.live, self.o.raw)
        self.o.live['hardware'].update(
            memoryAvailableGB=budget['requiredGB'] - 1.1, cachedFilesGB=9.6
        )

    def test_a_restore_held_for_want_of_the_permission_says_the_cache_is_why(self):
        """B13 (Oct 24): the text named memory only, with the cleanup that would fix it missing."""
        self.o.manual_selection.permission_status = Mock(return_value={'status': 'required'})
        self.short_on_file_cache()
        self.ticks(0, 780)
        self.assertEqual(self.restores(), [])
        self.assertRegex(self.o.detail, 'file cache would free enough')
        self.assertIn('Enable cache cleanup in Model & service details', self.o.detail)

    def test_a_restore_with_the_permission_on_never_tells_to_enable_it(self):
        self.o.manual_selection.permission_status = Mock(return_value={'status': 'ready'})
        self.o.purge_before_load = Mock(return_value=False)
        self.o.purge_skip = 'the last cleanup failed less than two minutes ago'
        self.o.perform_prewarm = Mock(side_effect=WarmupError('no', code='readiness-timeout'))
        self.short_on_file_cache()
        self.ticks(0, 780)
        self.assertNotIn('Enable cache cleanup', self.o.detail)

    def test_residual_mlx_memory_after_an_unload_is_not_a_load(self):
        raw = {'warm_models': [], 'capacity': {'gpu_memory_active_gb': 5.088746547698975e-06}}
        self.assertIsNone(manager.provider_busy(raw))
        raw['capacity']['gpu_memory_active_gb'] = 3.2  # a load allocating its weights
        self.assertEqual(manager.provider_busy(raw), 'loading')

    def test_warm_current_model_gets_no_purge_credit(self):
        self.o.manual_selection.permission_status = Mock(return_value={'status': 'ready'})
        self.o.purge_credit = Mock(return_value=50)
        self.o.raw['warm_models'] = ['a']
        self.o.manager.dispatch(
            self.now, 'a', 'watchdog', self.o.state, self.o.live, self.o.raw, 'a', 'x'
        )
        if self.o.worker:
            self.o.worker.join(2)
        self.o.purge_credit.assert_not_called()

    def test_sep9_manual_pick_that_loads_late_is_kept(self):
        """Pick at 13:00:59, 'failed' at 13:12, ready at 13:24: the pick must be kept."""
        failed_at = self.now
        self.o.state['manager'] = {'home': {**manager.pin('b', failed_at - 660), 'failures': 1}}
        self.o.state['lastSwitchResult'] = {'at': failed_at, 'outcome': 'failed'}
        self.o.read_options.return_value = ('b', ['--local-endpoint', '--port', '8000'], {})
        self.dark(-600, version='0.9.9', advertised_models=['b'], current_model='b')
        self.o.manager.dark_since = failed_at - 900  # dark before and during the switch
        self.o.perform_prewarm = Mock(side_effect=WarmupError('still loading', code='x'))
        for offset in range(0, 721, 60):
            self.at(offset)
        # Never reverted: at most the pick itself is force-loaded (no restart, no other model).
        self.assertEqual(self.restores(), [])
        self.assertEqual(set(self.loads()), {'b'})
        self.assertIn('restores b', self.o.detail)
        self.o.raw['warm_models'] = ['b']
        self.at(780)
        self.assertEqual(self.restores(), [])
        self.assertEqual(self.o.state['expectedModel'], 'b')
        home = self.o.state['manager']['home']
        self.assertEqual((home['model'], home['source'], home['failures']), ('b', 'manual', 0))
        self.assertEqual(self.o.state['mode'], 'demand')

    def test_failed_pin_falls_back_to_last_good_and_stops_reverting(self):
        self.o.state['manager'] = {
            'home': manager.pin('b', self.now - 7200),
            'lastGood': {'model': 'a', 'at': self.now - 3600},
        }
        self.o.verify_started = Mock(side_effect=[False, True])
        self.dark()
        self.ticks(0, 840)
        self.assertEqual(self.restores(), ['b', 'a'])  # the pin once, then the last good model
        home = self.o.state['manager']['home']
        self.assertEqual(home['model'], 'b')
        self.assertTrue(home['failedAt'])
        self.assertIn('Your pick b could not be restored', self.events('manager-notice')[0])


class RecoveryTests(unittest.TestCase):
    """A failed automatic move restores instead of pausing (auto-restore)."""

    setUp_base = controller.DemandControllerTests.setUp
    tearDown = controller.DemandControllerTests.tearDown
    setup_demand = controller.DemandControllerTests.setup_demand
    at = Harness.at
    events = Harness.events

    def setUp(self):
        self.setUp_base()
        self.setup_demand()
        rules = policy({'minRunMinutes': 30, 'confirmationMinutes': 5})
        self.o.state.update(demandPolicy=rules, expectedModel='a')
        self.o.state['manager'] = {
            'home': {'model': 'b', 'source': 'history', 'at': self.now - 90000}
        }
        self.value.update(
            target='b',
            kind='home',
            reason='Returning to home model b.',
            policy=rules,
            explorationTrigger=None,
            manager={
                'active': True,
                'action': 'return-home',
                'home': self.o.state['manager']['home'],
            },
        )
        self.o.state['pending'] = {'model': 'b', 'kind': 'demand', 'demandKind': 'home'}
        self.o.command = Mock()
        process = patch('manager.matching_process', return_value=True)
        process.start()
        self.addCleanup(process.stop)

    def switch(self):
        self.o.switch('a', 'b', 'acct', self.live['device'])

    def cold(self, model='b', **changes):
        """`darkbloom start --model b` rewrote the plist and restarted; b never loaded."""
        self.o.read_options.return_value = (model, ['--local-endpoint', '--port', '8000'], {})
        self.o.state['expectedModel'] = model
        self.o.raw.update(
            advertised_models=[model],
            current_model=model,
            warm_models=[],
            started_at=self.now - 30,
            pid=2,
            stats={'requests_served': 0, 'tokens_generated': 0},
            **changes,
        )

    def target(self, model):
        """Recommended's target (recommend.follow) is `model`: the model the Manager runs."""
        since = self.now - 90000
        self.o.state['manager']['recommended'] = {
            'on': True,
            'at': since,
            'target': {'model': model, 'since': since},
        }

    def restores(self):
        return [c.args[0] for c in self.o.command.call_args_list]

    def test_restored_by_the_switch_keeps_automation_on_and_holds_home_back(self):
        self.o.verify_started = Mock(side_effect=[False, True])
        self.switch()
        self.assertEqual(self.restores(), ['b', 'a'])
        self.assertEqual(self.o.state['mode'], 'demand')
        self.assertIn('Automatic control continues', self.o.detail)
        run = self.o.demand_auto.runs('acct', self.live['device'], self.now + 60)[0]
        self.assertEqual((run['result'], run['decision']['kind']), ('recovered', 'home'))
        hold = self.o.state['manager']['homeRetry']
        self.assertEqual((hold['model'], hold['failures']), ('b', 1))
        self.assertGreater(hold['until'], self.now + 3000)
        self.assertEqual(hold['until'] - hold['at'], manager.HOME_RETRY_SECONDS)  # failed at 'at'
        self.assertIn('Restored a after the switch to b failed', self.events('manager-notice')[0])

    def test_auto_chosen_target_is_blocked_for_a_day_but_home_is_retried(self):
        self.o.state['manager'] = {'home': {'model': 'a', 'source': 'history', 'at': 0}}
        self.value.update(kind='excursion')
        self.o.state['pending']['demandKind'] = 'excursion'
        self.o.verify_started = Mock(side_effect=[False, True])
        self.switch()
        until = self.o.state['manager']['blocked']['b']
        self.assertAlmostEqual(until - self.now, 86400, delta=60)

    def test_unverified_switch_waits_for_the_target_then_restores_previous(self):
        self.o.verify_started = Mock(side_effect=[False, True])
        self.o.recovery_ready = Mock(return_value=None)  # no safe idle window during the switch
        self.switch()
        rec = self.o.state['manager']['recovery']
        self.assertEqual((rec['failedTarget'], rec['previous'], rec['attempts']), ('b', 'a', 0))
        self.assertEqual(self.o.state['mode'], 'demand')
        self.assertEqual(self.restores(), ['b'])
        self.o.tick_demand = Mock()
        self.cold()
        self.at(60)
        self.assertEqual(self.restores(), ['b'])
        self.assertIn('b never loaded after the switch at', self.o.detail)
        self.assertIn('whether it loads, then restoring a', self.o.detail)
        self.at(250)
        self.assertEqual(self.restores(), ['b', 'a'])
        self.assertNotIn('recovery', self.o.state['manager'])
        self.assertEqual(self.o.state['lastSwitchResult']['outcome'], 'recovered')
        self.assertIn('Restored a after the switch to b failed', self.events('manager-notice')[0])

    def test_target_that_becomes_ready_anyway_is_kept(self):
        self.o.verify_started = Mock(return_value=False)
        self.o.recovery_ready = Mock(return_value=None)
        self.switch()
        self.o.tick_demand = Mock()
        self.o.read_options.return_value = ('b', ['--local-endpoint', '--port', '8000'], {})
        self.o.raw.update(advertised_models=['b'], current_model='b', warm_models=['b'])
        self.at(120)
        self.at(135)
        self.assertEqual(self.restores(), ['b'])
        self.assertEqual(self.o.state['expectedModel'], 'b')
        self.assertNotIn('recovery', self.o.state['manager'])
        self.assertNotEqual(self.o.state['manager']['home'].get('source'), 'external')
        self.assertIn('b became ready after a delayed load', self.events('manager')[-1])

    def test_recovery_never_restarts_a_draining_provider(self):
        self.o.verify_started = Mock(return_value=False)
        self.o.recovery_ready = Mock(return_value=None)
        self.switch()
        self.o.tick_demand = Mock()
        self.cold(lifecycle={'outcome': 'draining', 'remaining': 2})
        for offset in range(60, 1500, 60):
            self.at(offset)
        self.assertEqual(self.restores(), ['b'])
        self.o.raw['lifecycle'] = {'outcome': 'serving', 'remaining': 0}
        self.at(1560)
        self.assertEqual(self.restores(), ['b', 'a'])

    def test_two_failed_restores_hand_over_to_the_watchdog_and_automation_stays_on(self):
        self.o.verify_started = Mock(return_value=False)
        self.o.recovery_ready = Mock(return_value=None)
        self.switch()
        self.o.tick_demand = Mock()
        self.cold()
        for offset in (200, 300, 420, 520):
            self.at(offset)
        self.assertEqual(self.restores(), ['b', 'a', 'a'])
        self.assertEqual(self.o.state['mode'], 'demand')  # never Off
        self.assertEqual(self.events('paused'), [])
        m = self.o.state['manager']
        self.assertNotIn('recovery', m)
        self.assertAlmostEqual(m['watchdog']['nextAt'] - (self.now + 520), 1800, delta=5)
        self.assertIn('did not work twice', self.events('manager-notice')[-1])
        self.assertIn('Automatic control stays on', self.events('manager-notice')[-1])
        self.assertIn('tries again at', self.o.detail)

    def drain_fails(self, in_flight=True):
        """`darkbloom start --model b` died in Darkbloom's own drain (Oct 15): a request outlasted
        the 600-s drain, so the old session (a) keeps running with admission closed and its
        launch agent disabled, and b was never started."""
        stuck = copy.deepcopy(self.o.raw)
        stuck.update(
            warm_models=['a'],
            lifecycle={'outcome': 'timedOut', 'remaining': 1},
            inference_active=in_flight,
        )

        def command(target, options, environment):
            self.o.note_command('start', target)  # what Optimizer.command records first
            self.o.raw.update(stuck)
            self.o.read_state.return_value = copy.deepcopy(stuck)
            self.o.service_disabled.return_value = True
            raise subprocess.CalledProcessError(
                1, ['darkbloom', 'start', '--model', target], stderr='Drain did not complete'
            )

        self.o.command = Mock(side_effect=command)

    def test_a_start_that_died_in_darkbloom_s_drain_does_not_hold_the_target_back(self):
        """Oct 15, 6:03 PM: one request outlasted the drain, and the home model, which was never
        started, was held back an hour as a failed load while the status blamed a stopped
        provider."""
        self.drain_fails()
        self.switch()
        m = self.o.state['manager']
        self.assertEqual(self.restores(), ['b'])
        self.assertNotIn('homeRetry', m)
        self.assertNotIn('b', m.get('blocked') or {})
        self.assertNotIn('blockCounts', m)
        self.assertEqual((m['recovery']['failedTarget'], m['recovery']['previous']), ('b', 'a'))
        self.assertIn(
            'A request outlasted Darkbloom’s 10-minute wait, so the switch to b never started.',
            self.o.detail,
        )
        self.assertIn('restores the model that was serving once that request ends', self.o.detail)
        self.assertNotIn('provider stopped', self.o.detail)
        self.assertEqual(self.o.state['mode'], 'demand')

    def test_a_drain_that_shows_its_end_a_moment_late_still_counts(self):
        """Darkbloom rewrites daemon-state about every 2 s and its CLI may exit first: a state
        that still shows the drain running gets a few reads to show it gave up (Oct 15: a miss
        held Gemma back an hour). One that never does, another session, or none is no drain."""
        before = session_key(self.o.raw)
        draining = {**self.o.raw, 'lifecycle': {'outcome': 'draining', 'remaining': 1}}
        failed = {**self.o.raw, 'lifecycle': {'outcome': 'timedOut', 'remaining': 1}}
        started = {**failed, 'pid': 99}
        tries = manager.DRAIN_SETTLE_TRIES
        with patch('manager.DRAIN_SETTLE_SECONDS', 0):
            for what, reads, expected in (
                ('already over', [failed], True),
                ('over on the third read', [draining, draining, failed], True),
                ('over after the last wait', [draining] * (tries - 1) + [failed], True),
                ('never over', [draining] * tries, False),
                ('the process was replaced', [draining, started], False),
                ('no longer a drain', [draining, self.o.raw], False),
            ):
                with self.subTest(what):
                    self.o.read_state.side_effect = list(reads)
                    self.assertEqual(self.o.manager.start_drained(before), expected)
            self.o.read_state.side_effect = OSError('gone')
            self.assertFalse(self.o.manager.start_drained(before))
            self.o.read_state.side_effect = [failed]
            self.assertFalse(self.o.manager.start_drained(None))  # nothing known before the command

    def test_a_start_that_failed_on_its_own_still_holds_the_target_back(self):
        """Only Darkbloom saying its drain failed spares the target: any other failed start (its
        state unchanged) is a failed load, as before."""
        self.o.command = Mock(
            side_effect=[subprocess.CalledProcessError(1, ['darkbloom', 'start']), None]
        )
        self.o.verify_started = Mock(return_value=True)
        self.switch()
        hold = self.o.state['manager']['homeRetry']
        self.assertEqual((hold['model'], hold['failures']), ('b', 1))
        self.assertNotIn('never started', self.o.detail)

    def test_a_failed_drain_gets_no_grace_before_the_restore(self):
        """The target never started, so nothing is loading and there is nothing to wait for: a
        is restarted as soon as no request is in flight (Oct 25; Darkbloom's restart would wait
        for it inside its own drain and time out again, spending the restart budget), not after
        the 3-minute grace an unverified load gets (compare
        test_unverified_switch_waits_for_the_target_then_restores_previous)."""
        self.o.tick_demand = Mock()
        self.drain_fails()
        self.switch()
        self.assertEqual(self.restores(), ['b'])
        self.at(15)  # the request that outlasted the drain still runs
        self.assertEqual(self.restores(), ['b'])
        self.assertIn('A request is still running', self.o.detail)
        self.assertNotIn('whether it loads', self.o.detail)
        self.o.raw['inference_active'] = False
        self.at(30)
        self.assertEqual(self.restores(), ['b', 'a'])
        self.assertNotIn('whether it loads', self.o.detail)

    def test_a_failed_drain_is_repaired_after_30_minutes_behind_the_same_request(self):
        """The cap runs from the failed start itself (lastSwitchFailure), so the restore goes at
        30 minutes even though BloomGauge only looks again then."""
        self.o.tick_demand = Mock()
        self.drain_fails()
        self.switch()
        for offset in range(60, 1700, 60):
            self.at(offset)
        self.assertEqual(self.restores(), ['b'])
        for offset in range(1740, 1900, 60):
            self.at(offset)
        self.assertEqual(self.restores(), ['b', 'a'])


class ControllerTests(Harness):
    def decision(self, target=None, kind=None, reason='Holding home model a.', home='a'):
        legacy = base_view()
        legacy.update(
            at=self.now,
            currentModel='a',
            target=target,
            kind=kind,
            reason=reason,
            policy=self.o.state['demandPolicy'],
            manager={
                'active': True,
                'home': {'model': home, 'source': 'history', 'at': self.now - 90000},
            },
        )
        return legacy

    def test_demand_status_says_what_the_manager_is_doing(self):
        legacy = base_view()
        legacy['currentModel'] = 'a'
        self.o.demand_auto.evaluate = Mock(return_value=legacy)
        estimates = {'a': estimate(0.108), 'b': estimate(0.02)}
        self.o.state['manager'] = {}
        with patch('recommend.gather', return_value=estimates):
            d = Optimizer.demand_decision(self.o, self.now)
        self.assertIsNone(d['target'])
        self.assertEqual(d['reason'], 'Running the recommended model a (about $0.108/h here).')
        self.assertEqual(d['manager']['home']['model'], 'a')
        self.assertEqual(d['manager']['strategy'], 'manager')
        self.assertTrue(d['manager']['active'])

    def test_home_return_dispatches_a_recorded_manager_move_without_confirming(self):
        self.o.state['lastSwitchAt'] = self.now - 4000
        self.o.idle_since = self.now - 30
        value = self.decision('b', 'home', 'Returning to home model b.', 'b')
        self.o.demand_decision = Mock(
            side_effect=lambda now, *a, **k: {**copy.deepcopy(value), 'at': now, 'sourceAt': now}
        )
        del self.o.tick_demand
        self.o.tracking = Mock(return_value={'counting': True})
        self.o.switch = Mock()
        # A return home uses no demand evidence: no 5-minute confirmation.
        self.at(0)
        self.o.switch.assert_called_once_with('a', 'b', 'acct', self.live['device'])
        self.assertEqual(self.o.state['manager']['home']['model'], 'b')  # persisted
        self.assertEqual(self.o.state['pending']['demandKind'], 'home')
        self.assertNotIn('demandProposal', self.o.state)

    def test_completed_manager_move_is_budgeted_and_announced(self):
        value = self.decision('b', 'home', 'Returning to home model b.', 'b')
        self.o.demand_decision = Mock(
            side_effect=lambda now, *a, **k: {**copy.deepcopy(value), 'at': now}
        )
        self.o.verify_local_target = Mock()
        self.o.tracking = Mock(return_value={'counting': True})
        self.o.state['pending'] = {'model': 'b', 'kind': 'demand', 'demandKind': 'home'}
        self.o.switch('a', 'b', 'acct', self.live['device'])
        self.assertEqual(self.o.state['expectedModel'], 'b')
        run = self.o.demand_auto.runs('acct', self.live['device'], self.now + 60)[0]
        self.assertEqual((run['result'], run['decision']['kind']), ('switched', 'home'))
        alert = self.h.db.execute('SELECT reason FROM model_switch_alerts').fetchone()
        self.assertEqual(alert[0], 'home_return')
        # Only excursion starts count toward the daily limit: another return home is not capped.
        rules = policy({'maxSwitchesPerDay': 1})
        self.assertTrue(
            self.o.demand_auto.begin_manager(
                'acct',
                self.live['device'],
                {**value, 'policy': rules, 'at': self.now + 60},
                self.now + 60,
            )
        )

    def test_manual_pick_becomes_the_pin_and_automatic_control_resumes(self):
        p = self.manual_payload('b')
        self.o.manual_action(p)
        self.assertEqual(self.o.state['mode'], 'observe')
        self.assertEqual(self.o.state['manager']['resume']['id'], p['requestId'])
        self.o.switch('a', 'b', 'acct', self.live['device'])
        self.assertEqual(self.o.state['manualResult']['status'], 'completed')
        self.assertEqual(self.o.state['mode'], 'demand')
        home = self.o.state['manager']['home']
        self.assertEqual((home['model'], home['source']), ('b', 'manual'))
        raw = {**self.o.raw, 'advertised_models': ['b']}
        rows = [row('a'), row('b')]
        d = self.o.manager.decide(
            {**base_view(), 'currentModel': 'b', 'policy': policy()},
            self.o.state,
            self.o.live,
            raw,
            rows,
            self.now,
        )
        self.assertIsNone(d['target'])
        self.assertTrue(d['reason'].startswith('Holding your pick b'))
        self.o.pause_automatic()  # Off releases the pin
        self.assertNotIn('home', self.o.state['manager'])

    def test_manual_pick_of_the_serving_model_pins_it_without_pausing(self):
        p = self.manual_payload('a')
        self.o.manual_action(p)
        self.assertEqual(self.o.state['mode'], 'demand')
        self.assertEqual(self.o.state['manager']['home']['source'], 'manual')

    def test_pick_interrupted_by_an_app_restart_is_kept_and_automation_resumes(self):
        p = self.manual_payload('b')
        self.o.manual_action(p)
        reopened = Optimizer(self.h, self.net, self.tmp.name, threading.Event(), Mock())
        self.assertEqual(reopened.state['manualResult']['status'], 'interrupted')
        self.assertEqual(reopened.state['mode'], 'demand')
        self.assertEqual(reopened.state['manager']['home']['model'], 'b')
        self.assertNotIn('resume', reopened.state['manager'])

    def test_cancelled_pick_resumes_without_a_pin(self):
        p = self.manual_payload('b')
        self.o.manual_action(p)
        self.o.manual_action({'action': 'cancel', 'requestId': p['requestId']})
        self.assertEqual(self.o.state['mode'], 'demand')
        self.assertEqual(self.o.state['manager']['home']['source'], 'history')

    def test_outside_change_is_kept_as_a_pin_and_never_pauses(self):
        self.o.read_options.return_value = ('b', [], {})
        self.o.raw.update(advertised_models=['b'], warm_models=['b'])
        self.at(0)
        self.assertEqual(self.o.state['mode'], 'demand')
        self.assertEqual(self.o.state['expectedModel'], 'b')
        home = self.o.state['manager']['home']
        self.assertEqual((home['model'], home['source']), ('b', 'external'))
        self.o.command.assert_not_called()

    def test_diverging_or_unreadable_launch_settings_hold_without_pausing(self):
        self.o.read_options.return_value = ('b', [], {})  # plist says b, daemon serves a
        self.at(0)
        self.assertEqual((self.o.state['mode'], self.o.state['expectedModel']), ('demand', 'a'))
        self.assertIn('Holding until they agree', self.o.detail)
        self.o.read_options.side_effect = ValueError('unsupported')
        self.at(15)
        self.assertEqual(self.o.state['mode'], 'demand')
        self.assertIn('The manager holds and rechecks', self.o.detail)
        self.o.command.assert_not_called()

    def test_reopening_during_a_move_keeps_automation_on(self):
        self.o.state['pending'] = {'model': 'b', 'previous': 'a', 'kind': 'demand'}
        self.o.save()
        reopened = Optimizer(self.h, self.net, self.tmp.name, threading.Event(), Mock())
        self.assertEqual(reopened.state['mode'], 'demand')
        self.assertEqual(reopened.state['manager']['recovery']['failedTarget'], 'b')
        self.o.state.pop('pending')
        self.o.save()
        d = {**self.decision('b', 'home'), 'manager': {}}
        self.o.demand_auto.begin_manager('acct', self.live['device'], d, self.now)
        reopened = Optimizer(self.h, self.net, self.tmp.name, threading.Event(), Mock())
        self.assertEqual(reopened.state['mode'], 'demand')
        row_ = reopened.demand_auto.runs('acct', self.live['device'], self.now + 60)[0]
        self.assertEqual(row_['result'], 'interrupted')


class StallTests(unittest.TestCase):
    setUp = stall_fixtures.ControlTests.setUp
    tearDown = stall_fixtures.ControlTests.tearDown
    control = stall_fixtures.ControlTests.control

    def test_manager_stops_the_ladder_instead_of_escaping_and_pushes_notices(self):
        c = self.control()
        for at, step in ((stall_fixtures.T0 + 300, 'probe'), (stall_fixtures.T0 + 480, 'restart')):
            self.store.event('acct', 'mac', at, 'stall-' + step, 'a', step)
        c.tick(stall_fixtures.T0 + 1100, self.settings, self.live, self.raw, 'a', [], {})
        self.assertEqual(self.store.events[-1][0], 'stall-hold')
        self.assertIn('Holding the Manager’s model', self.store.events[-1][2])
        self.store.event(
            'acct', 'mac', stall_fixtures.T0 + 1101, 'manager-notice', 'a', 'Watchdog restored a.'
        )
        push = Mock()
        push.enqueue_notice.return_value = True
        c.send_pending('acct', 'mac', push, stall_fixtures.T0 + 1200)
        titles = [call.args[2] for call in push.enqueue_notice.call_args_list]
        self.assertEqual(
            titles, ['BloomGauge · no work arriving', 'BloomGauge · model recovery']
        )

class StandingViewTests(unittest.TestCase):
    def test_a_failing_standing_leaves_it_out_instead_of_failing_the_view(self):
        with patch.object(manager.model_standing, 'build', side_effect=ValueError('boom')):
            with self.assertLogs('bloom.manager', level='ERROR'):
                self.assertIsNone(manager.standing_view({}, None, None, None, 0))

    def test_a_working_standing_is_passed_through(self):
        with patch.object(manager.model_standing, 'build', return_value={'rows': []}) as build:
            self.assertEqual(manager.standing_view({'excursions': {'own': 7}}, 'e', 'r', 'x', 5), {'rows': []})
        build.assert_called_once_with({'excursions': {'own': 7}}, 'e', 'r', 'x', 7, 5)


if __name__ == '__main__':
    unittest.main()


QWEN = 'qwen3.5-35b-a3b'
# Status lines and events name models by display name (beta 57), never the raw id.
QWEN_NAME, GEMMA_NAME = 'Qwen 3.5 35B A3B', 'Gemma 4 26B'
OPTIONS = ['--coordinator-url', 'wss://api.darkbloom.dev/ws/provider', '--local-endpoint']
MEMORY_WAIT = (
    'Waiting for enough available memory to pre-warm. Cache recovery only runs for a cold '
    'model blocked by file cache.'
)


class AndrewSep27Tests(Harness):
    """Andrew's M5 Pro 48 GB, provider 0.9.10, Sep 27 2026.

    Gemma earned until 15:38. At 15:38:55 the legacy optimizer made a learning-boost trial
    switch to qwen3.5-35b-a3b; at 15:40:01 it failed ("Waiting for enough available memory
    to pre-warm ... Safe restoration could not be verified ... Automatic switching is
    paused"). The provider then advertised qwen but never loaded it (0.9.10 loads on
    demand; a cold slot gets no work): no ready minutes, no earnings for 1.5 h, and turning
    On was refused until the model was Warm. At 17:12 a manual pick of gemma drained,
    restarted qwen and left no provider running; at 17:15 Andrew started gemma by hand.
    """

    def setUp(self):
        super().setUp()
        rows = ((GEMMA, 15.6), (QWEN, 20.9))
        self.o.local = [
            {'id': m, 'estimated_memory_gb': gb, 'size_bytes': 1, 'template_render_ok': True}
            for m, gb in rows
        ]
        self.o.catalog = [{'id': m, 'active': True, 'min_ram_gb': 36} for m, _ in rows]
        self.o.read_options.return_value = (GEMMA, OPTIONS, {})
        self.o.raw.update(
            advertised_models=[GEMMA],
            current_model=GEMMA,
            warm_models=[GEMMA],
            version='0.9.10',
            lifecycle={'outcome': 'serving', 'remaining': 0},
            capacity={'total_memory_gb': 48, 'gpu_memory_active_gb': 17, 'gpu_memory_cache_gb': 0},
            stats={'requests_served': 7946, 'tokens_generated': 900000},
        )
        self.o.live['provider'].update(model=GEMMA, memoryGB=17)
        self.o.live['hardware'].update(memoryTotalGB=48, memoryAvailableGB=20)
        self.o.state.update(expectedModel=GEMMA, models=[GEMMA, QWEN])
        self.o.state['manager'] = {}
        # Gemma served all day and pays well over qwen (recommend.gather): Recommended's target.
        self.target(GEMMA)
        estimates = {GEMMA: estimate(0.1066), QWEN: estimate(0.02)}
        gather = patch('recommend.gather', side_effect=lambda *a: copy.deepcopy(estimates))
        gather.start()
        self.addCleanup(gather.stop)
        self.o.verify_local_target = Mock()
        self.o.recovery_identity = Mock(return_value=False)  # 15:40: restore "not verified"
        self.commands = []
        self.o.command = Mock(side_effect=self.started)
        # The Manager's change of models is `darkbloom switch` on this provider (1.64): the replay
        # records the move the same way.
        self.o.command_switch = Mock(
            side_effect=lambda models, options, environment, note, target=None: self.started(
                note, options, environment
            )
        )
        self.o.verify_started = Mock(side_effect=self.verified)
        self.o.read_state.return_value = copy.deepcopy(self.o.raw)
        self.o.warmup = {
            'session': session_key(self.o.raw),
            'model': GEMMA,
            'status': 'ready',
            'verifiedAt': self.now - 1,
        }

    def started(self, target, options, environment):
        """`darkbloom start --model target` (never --force): it restarts with that model."""
        self.commands.append((target, self.o.detail))
        self.o.read_options.return_value = (target, OPTIONS, {})
        self.o.raw.update(
            advertised_models=[target],
            current_model=target,
            warm_models=[],
            started_at=self.o.raw['written_at'] - 1,
            pid=self.o.raw['pid'] + 1,
            stats={'requests_served': 0, 'tokens_generated': 0},
        )
        self.o.raw['capacity']['gpu_memory_active_gb'] = 0

    def verified(self, target, *args, **kwargs):
        if target == QWEN:  # 48 GB with gemma's file cache resident: qwen never loads
            self.o.verification_failure = WarmupError(MEMORY_WAIT, code='readiness-changed')
            return False
        self.o.raw['warm_models'] = [target]  # prewarm through the local endpoint
        self.o.raw['capacity']['gpu_memory_active_gb'] = 17
        return True

    def cold_qwen(self, since):
        self.o.read_options.return_value = (QWEN, OPTIONS, {})
        self.o.raw.update(
            advertised_models=[QWEN],
            current_model=QWEN,
            warm_models=[],
            started_at=self.now + since,
            pid=7,
            stats={'requests_served': 0, 'tokens_generated': 0},
        )
        self.o.raw['capacity']['gpu_memory_active_gb'] = 0
        self.o.identity_session = (self.o.raw['started_at'], self.o.raw['pid'])
        self.o.read_state.return_value = copy.deepcopy(self.o.raw)

    def test_1538_learning_trial_to_qwen_is_never_taken_by_the_manager(self):
        legacy = base_view()
        legacy.update(
            at=self.now,
            currentModel=GEMMA,
            target=QWEN,
            kind='explore',
            escapeReady=True,
            explorationTrigger='baseline_learning',
            reason='Learning boost: collect 50 complete paid token samples across 10 paid '
            'minutes, up to 15 warm minutes, then compare with the previous model.',
            policy=policy(),
        )
        self.o.demand_auto.evaluate = Mock(return_value=copy.deepcopy(legacy))
        d = Optimizer.demand_decision(self.o, self.now)
        self.assertIsNone(d['target'])
        self.assertTrue(d['reason'].startswith('Running the recommended model Gemma 4'), d['reason'])
        # A legacy move already queued when the manager takes over is rechecked and dropped.
        self.o.state['pending'] = {'model': QWEN, 'kind': 'demand', 'demandKind': 'explore'}
        self.o.switch(GEMMA, QWEN, 'acct', self.live['device'])
        self.assertEqual(self.commands, [])
        self.assertEqual(self.o.state['mode'], 'demand')
        self.assertTrue(self.events('switch-deferred'))

    def test_failed_switch_that_never_loads_is_restored_to_gemma_within_ten_minutes(self):
        # The same failure on a manager move (an excursion is the only way off home).
        move = {
            **base_view(),
            'at': self.now,
            'currentModel': GEMMA,
            'target': QWEN,
            'kind': 'excursion',
            'reason': 'Excursion to qwen3.5-35b-a3b: fixture.',
            'policy': policy(),
            'manager': {'active': True, 'action': 'excursion', 'proposal': {'target': QWEN}},
        }
        self.o.demand_decision = Mock(side_effect=lambda now, *a, **k: {**move, 'at': now})
        self.o.state['pending'] = {'model': QWEN, 'kind': 'demand', 'demandKind': 'excursion'}
        self.o.switch(GEMMA, QWEN, 'acct', self.live['device'])  # 15:38:55 .. 15:40:01
        self.assertEqual([c[0] for c in self.commands], [QWEN])
        self.assertEqual(self.o.state['mode'], 'demand')  # never Off / "Manual"
        failed = self.events('failed')[-1]
        self.assertIn(MEMORY_WAIT, failed)
        self.assertNotIn('Automatic switching is paused', failed)
        rec = self.o.state['manager']['recovery']
        self.assertEqual((rec['failedTarget'], rec['previous']), (QWEN, GEMMA))
        self.assertGreater(self.o.state['manager']['blocked'][QWEN], self.now + 86000)
        self.assertEqual(self.o.state['expectedModel'], QWEN)
        restored_at = None
        for offset in range(15, 601, 15):
            self.at(offset)
            if offset == 60:
                self.assertIn(QWEN_NAME + ' never loaded after the switch at', self.o.detail)
                self.assertIn('(waiting for enough available memory to pre-warm)', self.o.detail)
                self.assertIn('then restoring ' + GEMMA_NAME, self.o.detail)
            if restored_at is None and len(self.commands) == 2:
                restored_at = offset
        self.assertEqual([c[0] for c in self.commands], [QWEN, GEMMA])
        self.assertLessEqual(restored_at, 300)
        self.assertIn('Restoring ' + GEMMA, self.commands[1][1])
        # Force-loaded and verified warm, with the pre-warm memory wait bounded.
        self.assertEqual(self.o.verify_started.call_args.args[0], GEMMA)
        self.assertEqual(self.o.verify_started.call_args.args[4], manager.MEMORY_WAIT_SECONDS)
        self.assertEqual(self.o.state['mode'], 'demand')
        self.assertEqual(self.o.state['expectedModel'], GEMMA)
        self.assertTrue(manager.loaded(self.o.raw, self.now + 600)[0])  # earning again
        self.assertNotIn('recovery', self.o.state['manager'])
        self.assertIn(
            'Restored %s after the switch to %s failed' % (GEMMA_NAME, QWEN_NAME),
            self.events('manager-notice')[0],
        )

    def live_state(self):
        """17:11: qwen advertised and cold since 15:39; Off after the legacy failure."""
        failed = self.now - 5400
        self.cold_qwen(-5450)
        self.o.state.update(
            mode='observe',
            expectedModel=GEMMA,
            startedAt=self.now - 86400,
            endsAt=None,
            lastSwitchResult={'at': failed, 'outcome': 'failed'},
            lastSwitchFailure={
                'model': QWEN,
                'stage': 'verify',
                'code': 'readiness-changed',
                'recovery': 'blocked',
                'recoveryCode': 'resource-or-identity',
                'at': failed,
                'elapsedSeconds': 62,
            },
        )
        self.o.store.event(
            'acct',
            self.live['device'],
            failed,
            'failed',
            QWEN,
            MEMORY_WAIT + ' Safe restoration could not be verified; no forced recovery restart '
            'was sent. Automatic switching is paused. Review Help & feedback on the Mac.',
        )
        self.h.db.execute(
            'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
            ('acct', self.live['device'], int(failed - 120), GEMMA, 60, 3, 90, 60),
        )
        self.o.live['hardware']['memoryAvailableGB'] = 40.8  # 85% free
        self.o.live['provider']['memoryGB'] = 0
        self.o.raw['written_at'] = self.now
        self.o.read_state.return_value = copy.deepcopy(self.o.raw)
        self.o.identity_ok = False  # the cold model is not serving-eligible on the roster
        self.o.device_identity_ok = True
        self.o.identity_session = (self.o.raw['started_at'], self.o.raw['pid'])
        self.o.manager.observed_since = self.now - 3600

    def test_turning_on_with_a_cold_model_is_admitted_and_restores_gemma_at_once(self):
        self.live_state()
        saved = copy.deepcopy(self.o.state)
        self.o.demand_resume_context(saved, QWEN)  # the manager's On is not refused
        self.o.resume_demand(
            {'action': 'resume-demand', 'expectedControl': self.o.control_version(), 'currentModel': QWEN},
            'mac',
            return_snapshot=False,
        )
        self.assertEqual((self.o.state['mode'], self.o.state['expectedModel']), ('demand', QWEN))
        self.at(0)
        self.assertEqual([c[0] for c in self.commands], [GEMMA])
        detail = self.commands[0][1]
        self.assertIn(QWEN + ' never loaded after the switch at', detail)
        self.assertIn('waiting for enough available memory to pre-warm', detail)
        self.assertIn('Restoring ' + GEMMA + ' and verifying it is warm', detail)
        self.assertEqual(self.o.state['mode'], 'demand')
        self.assertEqual(self.o.state['lastSwitchResult']['outcome'], 'recovered')
        self.assertIn('Watchdog restored ' + GEMMA_NAME, self.events('manager-notice')[0])

    def test_turning_on_on_battery_is_admitted_and_restores_gemma(self):
        # Sep 28 22:50: On sat at "Model switching waits while the Mac is on battery power".
        self.live_state()
        self.o.on_ac_power = Mock(return_value=False)
        saved = copy.deepcopy(self.o.state)
        self.o.demand_resume_context(saved, QWEN)
        self.o.resume_demand(
            {'action': 'resume-demand', 'expectedControl': self.o.control_version(), 'currentModel': QWEN},
            'mac',
            return_snapshot=False,
        )
        self.assertEqual(self.o.state['mode'], 'demand')
        self.at(0)
        self.assertEqual([c[0] for c in self.commands], [GEMMA])

    def test_manager_turns_on_with_only_the_serving_model_available(self):
        # Sep 27 18:17: 0.9.10 listed only the enabled model, so no alternative was available.
        self.live_state()
        saved = copy.deepcopy(self.o.state)
        rows = [
            {'id': QWEN, 'available': True, 'selected': True},
            {'id': GEMMA, 'available': False, 'selected': True, 'reason': 'Not available'},
        ]
        self.o.candidates = lambda *args, **kwargs: rows
        self.assertEqual(self.o.demand_resume_context(saved, QWEN)[3], {QWEN})

    def test_status_view_carries_the_concrete_reason(self):
        self.live_state()
        self.o.state['mode'] = 'demand'
        self.o.state['expectedModel'] = QWEN
        self.o.manager.observed_since = self.now  # just launched: readings settle first
        self.at(0)
        self.assertEqual(self.commands, [])
        view = self.o.manager.watchdog_view(self.o.state, self.o.raw, self.now)
        self.assertIn(QWEN_NAME + ' never loaded after the switch at', view['reason'])
        self.assertIn('BloomGauge restores ' + GEMMA_NAME, view['reason'])
        self.assertEqual(view['darkSince'], self.now - 5400)

    @patch('optimizer.MANUAL_LIVE_SWITCH', False)  # these two model the restart a pick used to be
    def test_1712_manual_pick_that_leaves_no_provider_running_is_started_again(self):
        self.cold_qwen(-600)
        self.o.state['expectedModel'] = QWEN
        self.o.read_state.return_value = copy.deepcopy(self.o.raw)
        self.o.raw['written_at'] = self.now
        self.o.manual_action(
            {
                'action': 'switch',
                'model': GEMMA,
                'expectedSession': session_key(self.o.raw),
                'requestId': str(uuid.uuid4()),
            }
        )
        self.assertEqual(self.o.state['manager']['resume']['model'], GEMMA)

        def stops(target, options, environment):
            # 0.9.10 drained, restarted qwen (provider.toml still enabled qwen), then exited.
            self.commands.append((target, self.o.detail))
            self.o.read_options.return_value = (QWEN, OPTIONS, {})
            self.o.raw['written_at'] = self.now - 60
            self.o.read_state.return_value = copy.deepcopy(self.o.raw)
            self.o.live['hardware']['memoryAvailableGB'] = 40.8  # nothing is loaded now
            self.o.command.side_effect = self.started

        from optimizer import ExternalChange

        self.o.command.side_effect = stops
        self.o.verify_started = Mock(side_effect=ExternalChange('Provider settings changed.'))
        with patch('manager.matching_process', return_value=False):
            self.o.switch(QWEN, GEMMA, 'acct', self.live['device'])
        self.assertEqual(self.o.state['mode'], 'demand')
        home = self.o.state['manager']['home']
        self.assertEqual((home['model'], home['source']), (GEMMA, 'manual'))
        self.assertIn(
            'Darkbloom stopped after the switch to ' + GEMMA,
            self.o.state['manualResult']['detail'],
        )
        self.o.verify_started = Mock(side_effect=self.verified)
        with patch('manager.matching_process', return_value=False):
            for offset in (15, 30, 60):
                self.at(offset, online=False, written=False)
            self.assertEqual(len(self.commands), 1)
            self.assertIn('Starting ' + GEMMA_NAME + ' at', self.o.detail)
            self.at(105, online=False, written=False)
        self.assertEqual([c[0] for c in self.commands], [GEMMA, GEMMA])
        self.assertIn('Started %s again' % GEMMA_NAME, self.events('manager-notice')[-1])
        self.assertEqual(self.o.state['mode'], 'demand')

    @patch('optimizer.MANUAL_LIVE_SWITCH', False)  # these two model the restart a pick used to be
    def test_a_switch_that_lands_in_startup_preload_is_not_a_failed_switch(self):
        """0.9.10 preloads its models at every start and, until it registers, rewrites
        daemon-state only every 30 s: mid-preload it is starting, not stopped."""
        from optimizer import ExternalChange

        for preload, stopped in (([GEMMA], False), ([], True)):
            with self.subTest(preload=preload):
                self.cold_qwen(-600)
                self.o.state['expectedModel'] = QWEN
                self.o.state.pop('lastSwitchFailure', None)
                self.o.raw['written_at'] = self.now
                self.o.read_state.return_value = copy.deepcopy(self.o.raw)
                self.o.manual_action(
                    {
                        'action': 'switch',
                        'model': GEMMA,
                        'expectedSession': session_key(self.o.raw),
                        'requestId': str(uuid.uuid4()),
                    }
                )

                def preloading(target, options, environment, preload=preload):
                    self.started(target, options, environment)
                    self.o.raw.pop('trust', None)  # not registered yet
                    self.o.raw['startup_preload_pending_models'] = preload
                    self.o.raw['written_at'] = self.now - 25  # the last 30 s liveness write
                    self.o.read_state.return_value = copy.deepcopy(self.o.raw)

                self.o.command.side_effect = preloading
                self.o.verify_started = Mock(
                    side_effect=ExternalChange('Provider settings changed.')
                )
                with patch('manager.time.time', return_value=self.now):
                    self.o.switch(QWEN, GEMMA, 'acct', self.live['device'])
                detail = self.o.state['manualResult']['detail']
                self.assertEqual(
                    'Darkbloom stopped after the switch to ' + GEMMA in detail, stopped
                )
                self.assertEqual('lastSwitchFailure' in self.o.state, stopped)

    def test_a_stop_bloomkeeper_did_not_cause_is_respected(self):
        self.o.manager.last_command = {'at': self.now - 3600, 'target': GEMMA}
        with patch('manager.matching_process', return_value=False):
            for offset in range(0, 600, 60):
                self.at(offset, online=False, written=False)
        self.assertEqual(self.commands, [])

    def test_1715_gemma_started_by_hand_is_adopted_on_the_next_tick(self):
        self.o.state['expectedModel'] = QWEN
        self.o.state['manager']['home'] = manager.pin(GEMMA, self.now - 200)  # the 17:12 pick
        self.o.manager.last_command = {'at': self.now - 150, 'target': GEMMA}
        self.o.raw.update(started_at=self.now - 30, pid=9)  # gemma loaded and advertised
        self.at(0)
        self.assertEqual(self.o.state['expectedModel'], GEMMA)
        self.assertEqual(self.o.state['mode'], 'demand')
        self.at(15)
        self.assertEqual(self.commands, [])
        home = self.o.state['manager']['home']
        self.assertEqual((home['model'], home['source'], home['failures']), (GEMMA, 'manual', 0))
        self.o.state['manager']['home'] = {'model': GEMMA, 'source': 'history', 'at': 0}
        self.o.state['expectedModel'] = QWEN
        self.at(30)
        self.assertEqual(self.o.state['manager']['home']['source'], 'external')

    def test_launch_agent_and_provider_toml_disagree(self):
        import plistlib

        self.o.read_options = Optimizer.read_options.__get__(self.o)
        self.o.plist_path.parent.mkdir(parents=True, exist_ok=True)
        self.o.plist_path.write_bytes(
            plistlib.dumps(
                {'ProgramArguments': [str(self.o.binary), 'start', '--model', QWEN, *OPTIONS]}
            )
        )
        toml = self.o.home / '.config/darkbloom/provider.toml'
        toml.parent.mkdir(parents=True, exist_ok=True)
        toml.write_text(
            "[backend]\nenabled_models = [ '%s' ]\npreload_models = [ '%s' ]\n" % (GEMMA, GEMMA)
        )
        self.assertEqual(manager.toml_selection(self.o.home, OPTIONS), GEMMA)
        self.o.read_state.return_value = {**self.o.raw, 'advertised_models': [GEMMA]}
        self.assertEqual(self.o.read_options()[0], GEMMA)  # what 0.9.10 actually runs
        self.assertEqual(self.o.read_options(plist_only=True)[0], QWEN)
        self.o.read_state.return_value = {**self.o.raw, 'advertised_models': [QWEN]}
        self.assertEqual(self.o.read_options()[0], QWEN)

    def test_start_picker_list_left_in_the_launch_agent_yields_to_provider_toml(self):
        # JMe, Oct 3: four picker models stay as --model after `darkbloom switch` or a
        # provider.toml edit and restart; Darkbloom serves enabled_models' pair.
        import plistlib

        four = [GEMMA, QWEN, GPT_OSS, 'qwen3.8-flash-next']
        pair = selection_key([GEMMA, QWEN])
        self.o.read_options = Optimizer.read_options.__get__(self.o)
        self.o.plist_path.parent.mkdir(parents=True, exist_ok=True)
        args = [str(self.o.binary), 'start']
        for model in four:
            args += ['--model', model]
        self.o.plist_path.write_bytes(plistlib.dumps({'ProgramArguments': args + OPTIONS}))
        toml = self.o.home / '.config/darkbloom/provider.toml'
        toml.parent.mkdir(parents=True, exist_ok=True)
        toml.write_text("[backend]\nenabled_models = [ '%s', '%s' ]\n" % (GEMMA, QWEN))
        self.o.read_state.return_value = {**self.o.raw, 'advertised_models': [QWEN, GEMMA]}
        self.assertEqual(self.o.read_options(), (pair, OPTIONS, {}))
        # Still no 1-2 selection without the pair actually running, or from the plist alone.
        refusal = 'Select one or two distinct serving models in Darkbloom'
        with self.assertRaisesRegex(ValueError, refusal):
            self.o.read_options(plist_only=True)
        self.o.read_state.return_value = {**self.o.raw, 'advertised_models': four}
        with self.assertRaisesRegex(ValueError, refusal):
            self.o.read_options()
        listed = ', '.join("'%s'" % m for m in four)
        toml.write_text('[backend]\nenabled_models = [ %s ]\n' % listed)
        with self.assertRaisesRegex(ValueError, refusal):
            self.o.read_options()

    def test_admission_counts_memory_held_by_the_loaded_model(self):
        self.o.raw.update(advertised_models=[QWEN], warm_models=[QWEN])
        self.o.raw['capacity']['gpu_memory_active_gb'] = 0  # not reported by the provider
        live = {
            **self.o.live,
            'provider': {**self.o.live['provider'], 'memoryGB': 0},
            'hardware': {**self.o.live['hardware'], 'memoryAvailableGB': 12},
        }
        budget = self.o.selection_budget(GEMMA, live, self.o.raw)
        # The CLI estimate pads weights by 1.2; only the weights are freed.
        self.assertAlmostEqual(budget['afterUnloadGB'], 12 + 20.9 / 1.2)
        self.assertGreater(budget['afterUnloadGB'], budget['requiredGB'])
        live['provider']['memoryGB'] = 25  # reported: never counted twice
        budget = self.o.selection_budget(GEMMA, live, self.o.raw)
        self.assertAlmostEqual(budget['afterUnloadGB'], 37)


class PairHoldTests(unittest.TestCase):
    """The manager holds any pair without gemma as its home; gemma is served alone."""

    def test_which_selections_the_manager_can_hold_and_pool_membership(self):
        pair = selection_key(['a', 'b'])
        self.assertIsNone(manager.hold_error('a'))
        self.assertIsNone(manager.hold_error(pair))
        self.assertIn('Gemma is served alone', manager.hold_error(selection_key([GEMMA, 'a'])))
        self.assertIsNotNone(manager.hold_error(None))
        self.assertTrue(manager.in_pool(pair, ['a', 'b', 'c']))
        self.assertTrue(manager.in_pool(pair, [pair]))
        self.assertFalse(manager.in_pool(pair, ['a', 'c']))
        self.assertTrue(manager.in_pool('a', ['a']))
        self.assertFalse(manager.in_pool(None, ['a']))

    def test_a_serving_pair_without_gemma_is_run_and_held(self):
        pair = selection_key(['a', 'b'])
        home = manager.choose_home({}, pair, {'a', 'b'}, NOW)
        self.assertEqual(home, {'model': pair, 'source': 'current', 'at': NOW})
        gemma_pair = selection_key([GEMMA, 'a'])
        self.assertIsNone(manager.choose_home({}, gemma_pair, {'a'}, NOW))
        d = managed(base_view(), current=pair, home=pair, source='current')
        self.assertIsNone(d['target'])
        self.assertEqual(d['manager']['action'], 'hold')
        self.assertEqual(d['reason'], 'Running a + b until a model is recommended.')


class PairRestoreTests(Harness):
    def test_a_failed_move_away_from_a_pair_restores_the_pair(self):
        pair = selection_key(['a', 'b'])
        for previous, restored in ((pair, pair), (selection_key([GEMMA, 'a']), None)):
            with self.subTest(previous=previous):
                m = {
                    'recovery': {
                        'failedTarget': 'c',
                        'previous': previous,
                        'at': self.now - 600,
                        'attempts': 0,
                    }
                }
                control = self.o.manager
                control.dispatch = Mock(return_value=True)
                settings = {**self.o.state, 'manager': m}
                control.recover(self.now, settings, self.o.live, self.o.raw, 'c', m)
                self.assertEqual(control.dispatch.call_args.args[1], restored)

    def test_an_outside_change_to_a_pair_without_gemma_is_kept_as_the_pick(self):
        pair = selection_key(['a', 'b'])
        self.o.raw.update(advertised_models=['a', 'b'], warm_models=['a', 'b'])
        control = self.o.manager
        self.assertTrue(control.external(self.now, self.o.state, self.o.live, self.o.raw, pair))
        home = self.o.state['manager']['home']
        self.assertEqual((home['model'], home['source']), (pair, 'external'))
        self.assertEqual(self.o.state['expectedModel'], pair)
        # A gemma pair is served as it is, never adopted as the pick.
        gemma_pair = selection_key([GEMMA, 'a'])
        self.o.raw.update(advertised_models=[GEMMA, 'a'])
        self.o.state['manager']['home'] = {'model': 'a', 'source': 'history', 'at': self.now}
        control.external(self.now, self.o.state, self.o.live, self.o.raw, gemma_pair)
        self.assertEqual(self.o.state['manager']['home']['model'], 'a')


    def test_a_manager_switch_darkbloom_finished_after_it_failed_here_is_not_a_pick(self):
        # Oct 30 10:24 CT: the app quit mid-switch (logged failed), Darkbloom finished it, and the
        # reopened app pinned Qwen as "your pick". A Manager move is its own; a pick of yours or
        # an old failure is still an outside change.
        self.o.raw.update(advertised_models=['b'], warm_models=['b'])
        control = self.o.manager
        failed = {'model': 'b', 'stage': 'start', 'by': 'manager', 'at': self.now - 90}
        self.o.state['lastSwitchFailure'] = failed
        self.assertTrue(control.external(self.now, self.o.state, self.o.live, self.o.raw, 'b'))
        self.assertNotEqual(((self.o.state.get('manager') or {}).get('home') or {}).get('source'), 'external')
        self.assertEqual(self.o.state['expectedModel'], 'b')
        for other in ({**failed, 'by': 'user'}, {**failed, 'at': self.now - 3600}):
            self.o.state['lastSwitchFailure'] = other
            self.o.state['expectedModel'] = 'a'
            control.external(self.now, self.o.state, self.o.live, self.o.raw, 'b')
            self.assertEqual(self.o.state['manager']['home']['source'], 'external')


class TurnOnTests(unittest.TestCase):
    """The On control (OptimizerControl) admits a cold model under the manager."""

    def setUp(self):
        import test_optimizer_control

        self.case = test_optimizer_control.ControlTests('setUp')
        self.case.setUp()
        self.addCleanup(self.case.tearDown)

    def test_on_with_a_cold_model_is_not_refused(self):
        case = self.case
        case.o.warmup = {}
        case.o.raw['warm_models'] = []
        case.o.read_state.return_value = copy.deepcopy(case.o.raw)
        case.enable()
        case.control.tick()
        self.assertEqual(case.o.state['mode'], 'demand')
        self.assertEqual(case.control.operation['status'], 'active')


class ManyModelsTest(unittest.TestCase):
    """manager.many_models: Darkbloom's own list of 3+ models, never a single-model Mac whose
    Darkbloom still advertises an old list (BK Guardian's review, Oct 2)."""

    def setUp(self):
        import tempfile, pathlib

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)
        self.toml = self.home / 'provider.toml'
        self.args = ['--config', str(self.toml)]
        self.four = ['a', 'b', 'c', 'd']

    def models(self, listed):
        self.toml.write_text(
            '[backend]\nenabled_models = [%s]\n' % ', '.join('"%s"' % m for m in listed)
        )

    def test_settings_naming_one_model_are_not_a_list_whatever_darkbloom_advertises(self):
        self.models(['a'])
        self.assertEqual(manager.many_models(self.home, self.args, self.four), 0)
        self.toml.unlink()
        self.assertEqual(manager.many_models(self.home, self.args + ['--model', 'a'], self.four), 0)

    def test_a_list_in_provider_toml_or_the_launch_agent_counts(self):
        self.models(self.four)
        self.assertEqual(manager.many_models(self.home, self.args + ['--model', 'a']), 4)
        self.toml.unlink()
        picks = self.args + ['--model', 'a', '--model', 'b', '--model', 'c']
        self.assertEqual(manager.many_models(self.home, picks), 3)

    def test_the_advertised_list_counts_only_when_the_settings_name_no_model(self):
        self.assertEqual(manager.many_models(self.home, self.args, self.four), 4)
        self.assertEqual(manager.many_models(self.home, self.args, ['a', 'b']), 0)
        self.assertEqual(manager.many_models(self.home, self.args, None), 0)

    def test_only_downloaded_models_count(self):
        # Darkbloom keeps only the listed (or --model) models its scan found: advertisedModels,
        # Darkbloom.swift:157-159 and 162-164.
        self.models(['a', 'b', 'c'])
        self.assertEqual(manager.many_models(self.home, self.args, downloaded={'a', 'b'}), 0)
        self.assertEqual(manager.many_models(self.home, self.args, downloaded={'a', 'b', 'c'}), 3)
        self.assertEqual(manager.many_models(self.home, self.args, downloaded=set(self.four)), 3)
        self.toml.unlink()
        picks = self.args + ['--model', 'a', '--model', 'b', '--model', 'c']
        self.assertEqual(manager.many_models(self.home, picks, downloaded={'a', 'c'}), 0)
        self.assertEqual(manager.many_models(self.home, picks, downloaded={'a', 'b', 'c'}), 3)

    def test_a_list_none_of_which_is_downloaded_is_not_replaced_by_the_advertised_one(self):
        self.models(['x', 'y', 'z'])
        self.assertEqual(manager.many_models(self.home, self.args, self.four, {'a', 'b'}), 0)

    def test_an_empty_enabled_models_counts_every_downloaded_model(self):
        # The key, empty: Darkbloom serves every downloaded model (Darkbloom.swift:160-161).
        self.models([])
        self.assertEqual(manager.many_models(self.home, self.args, downloaded=set(self.four)), 4)
        self.assertEqual(manager.many_models(self.home, self.args, downloaded={'a', 'b'}), 0)
        # ... whatever the launch agent's stale --model picks say (the key wins).
        args = self.args + ['--model', 'a']
        self.assertEqual(manager.many_models(self.home, args, downloaded=set(self.four)), 4)

    def test_for_commands_a_list_counts_as_written_or_downloaded_whichever_is_more(self):
        # Anything that could replace the list (restore, Sign in, the Guardian's hold): models
        # still downloading stay in it (BK Main and BK Guardian, Oct 3).
        count = lambda args, downloaded: manager.many_models(
            self.home, args, None, downloaded, for_commands=True
        )
        self.models(['a', 'b', 'c', 'd'])
        self.assertEqual(count(self.args, {'a', 'b'}), 4)
        self.assertEqual(count(self.args, set()), 4)
        self.assertEqual(count(self.args, None), 4)
        self.models([])  # every downloaded model
        self.assertEqual(count(self.args, set(self.four)), 4)
        self.assertEqual(count(self.args, {'a', 'b'}), 0)
        self.models(['a', 'b'])  # a pair stays a pair, whatever else is downloaded
        self.assertEqual(count(self.args, set(self.four)), 0)
        self.toml.unlink()
        picks = self.args + ['--model', 'a', '--model', 'b', '--model', 'c']
        self.assertEqual(count(picks, {'a'}), 3)

    def test_least_lowers_the_threshold(self):
        self.models(['a', 'b', 'c', 'd'])
        self.assertEqual(manager.many_models(self.home, self.args, None, {'a', 'b'}, least=2), 2)
        self.assertEqual(manager.many_models(self.home, self.args, None, {'a'}, least=2), 0)

    def test_with_the_downloaded_models_unknown_the_list_counts_as_written(self):
        self.models(['a', 'b', 'c'])
        self.assertEqual(manager.many_models(self.home, self.args, downloaded=None), 3)
        self.models([])  # as before: the advertised list, else nothing
        self.assertEqual(manager.many_models(self.home, self.args, self.four, None), 4)
        self.assertEqual(manager.many_models(self.home, self.args, None, None), 0)


class EveryDownloadTest(unittest.TestCase):
    """manager.every_download (B52, Oct 3): Darkbloom serves every downloaded model by its own
    setting, so `start --model` would turn that into a fixed list."""

    def setUp(self):
        import tempfile, pathlib

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)
        self.toml = self.home / 'provider.toml'
        self.agent = ['/bin/darkbloom', 'start', '--foreground', '--config', str(self.toml)]

    def test_an_empty_list_is_every_downloaded_model(self):
        for text in ('enabled_models = []', 'enabled_models = [ ]', 'enabled_models = [\n]'):
            with self.subTest(text=text):
                self.toml.write_text('[backend]\n%s\nidle_timeout_mins = 0\n' % text)
                self.assertTrue(manager.every_download(self.home, self.agent))
                # the key wins over the launch agent's --model (StartCommand.swift:58-61)
                self.assertTrue(
                    manager.every_download(self.home, self.agent + ['--model', 'a'])
                )
                # launch options (no `start`) find the same provider.toml
                self.assertTrue(manager.every_download(self.home, ['--config', str(self.toml)]))

    def test_a_named_list_is_not(self):
        for listed in ('[ "a" ]', '[ "a", "b" ]'):
            self.toml.write_text('[backend]\nenabled_models = %s\n' % listed)
            self.assertFalse(manager.every_download(self.home, self.agent))

    def test_no_list_counts_only_when_the_launch_agent_names_no_model(self):
        self.toml.write_text('[backend]\nidle_timeout_mins = 60\n')
        self.assertTrue(manager.every_download(self.home, self.agent))
        self.assertFalse(manager.every_download(self.home, self.agent + ['--model', 'a']))
        # launch options have no `start` and no --model: never read as "no models named"
        self.assertFalse(manager.every_download(self.home, ['--config', str(self.toml)]))
        self.assertFalse(manager.every_download(self.home, []))
        self.toml.unlink()  # no provider.toml: Darkbloom's defaults
        self.assertTrue(manager.every_download(self.home, self.agent))

    def test_a_list_it_can_t_read_is_not(self):
        self.toml.write_text('[backend]\nenabled_models = "a"\n')
        self.assertFalse(manager.every_download(self.home, self.agent))


class DownloadedModelsTest(unittest.TestCase):
    """manager.downloaded_models: the Optimizer's local model list (`models list --json --all`),
    only while it can be trusted."""

    NOW = 1_000_000.0

    def optimizer(self, ids, at=NOW - 60, error=None):
        return SimpleNamespace(
            lock=threading.RLock(),
            local=[{'id': m, 'size_bytes': 1} for m in ids],
            discovery_at=at,
            discovery_error=error,
        )

    def test_a_fresh_list_gives_its_model_ids(self):
        o = self.optimizer(['a', 'b'])
        self.assertEqual(manager.downloaded_models(o, now=self.NOW), {'a', 'b'})

    def test_an_unreadable_list_is_unknown(self):
        for name, o in (
            ('no optimizer', None),
            ('never read', SimpleNamespace(lock=threading.RLock())),
            ('never refreshed', self.optimizer(['a'], at=0)),
            ('10 minutes old', self.optimizer(['a'], at=self.NOW - 600)),
            ('from a clock ahead', self.optimizer(['a'], at=self.NOW + 5)),
            ('refresh failed', self.optimizer(['a'], error='Could not refresh local models.')),
            # Darkbloom lists nothing when it can't read the model folder
            ('empty', self.optimizer([])),
        ):
            with self.subTest(name):
                self.assertIsNone(manager.downloaded_models(o, now=self.NOW))

    def test_the_models_darkbloom_advertises_count_as_downloaded(self):
        o = self.optimizer(['a', 'b'])
        raw = {'advertised_models': ['a', 'b', 'c']}  # c downloaded since the list was read
        self.assertEqual(manager.downloaded_models(o, raw, self.NOW), {'a', 'b', 'c'})
        # ...but they never make an unknown list known
        self.assertIsNone(manager.downloaded_models(self.optimizer([]), raw, self.NOW))
