"""Guardian G11 (WP1): the shadow loop's pure plan core (G11-SHADOW-LOOP-DESIGN.md §2-§6, §9).

Table cases walk every in-between state (before its deadline, after it, the next rung) and every
rung of the repair catalog; property checks run seeded random observations through step() and
check the §9 invariants, determinism and the JSON round trip.
"""

import ast
import copy
import json
import pathlib
import random
import unittest

import guardian_shadow_plan as gsp

NOW = 1790690400.0  # a 5-minute UTC boundary, Sep 29 2026
GEMMA, GPT, QWEN = 'gemma-4-26b', 'gpt-oss-20b', 'qwen3.5-35b'
MIN = 60
HOUR = 60 * MIN


def earning(now=NOW):
    """The inputs of a healthy Mac under the manager: gemma warm and trusted, paid work arriving."""
    return {
        'now': now,
        'scope': {
            'at': now - 5,
            'scope': 'manager',
            'owner': 'manager',
            'selection': None,
            'enabled': True,
            'repairs': False,
            'autopilot': False,
            'stuck': False,
        },
        'controller': {
            'mode': 'demand',
            'observedSince': now - 86400,
            'tickGap': 15.0,
            'disabled': None,
            'plist': True,
            'manager': {'hold': {'model': [GEMMA], 'source': 'history'}, 'lastGood': [GEMMA]},
        },
        'verdict': {
            'at': now - 20,
            'code': 'earning',
            'since': now - 3600,
            'minutes': 2,
            'missedEpochs': 0,
            'link': None,
            'lastBaseAt': now - 150,
            'lastJobAt': now - 60,
            'demand': {'present': True, 'held': True},
            'peers': {'busy': True, 'quietSeconds': 0},
            'onBattery': False,
            'accountShared': False,
            'reasons': [],
            'model': [GEMMA],
        },
        'local': {
            'readAt': now - 1,
            'running': True,
            'seenAt': now - 2,
            'startedAt': now - 7200,
            'connection': 'online',
            'authorized': True,
            'lifecycle': 'serving',
            'modelSwitch': 'serving',
            'models': [GEMMA],
            'warm': [GEMMA],
            'requestsServed': 900,
            'mlxActiveGB': 14.2,
            'autopilot': False,
            'admissionClosed': False,
            'admissionFailed': False,
            'drainedIdle': False,
            'busy': None,
            'chainLink': 'unknown',
            'endpointUsable': True,
            'memoryFits': True,
        },
        'host': {'readingsAt': now - 1, 'awake': True, 'onBattery': False, 'memoryPressure': 0.3},
        'network': {'jitter': 30.0, 'runtimeVerified': True},
        'update': {},
        'stall': {
            'model': [GEMMA],
            'dueJobs': 12.0,
            'sessionJobs': 900,
            'sessionWarmSeconds': 7000,
            'demandPresent': True,
            'demandPressure': 0.7,
            'probeReady': True,
        },
        'limits': {
            'hourLeft': 3,
            'dayLeft': 6,
            'quarantine': False,
            'downPass': True,
            'purgeAllowed': True,
            'purgesLeft': 6,
        },
        'toml': {'models': [GEMMA], 'idleChosen': False},
        'keepLoaded': {'on': False, 'effectiveMinutes': 60},
        'quiet': {'on': False, 'now': False},
        'history': {'restartMinutes': 15.0, 'loadP90Seconds': 90.0},
        'live': [],
        'attempts': [],
    }


def put(inputs, **changes):
    """Set nested fields: put(i, local__warm=[], verdict__code='base_only')."""
    for path, value in changes.items():
        keys = path.split('__')
        d = inputs
        for key in keys[:-1]:
            if not isinstance(d.get(key), dict):
                d[key] = {}
            d = d[key]
        d[keys[-1]] = value
    return inputs


def unloaded(now=NOW, **changes):
    """Darkbloom's idle timeout just unloaded gemma (a few bytes of MLX left): base was paid until
    now, no job for an hour, little demand."""
    i = earning(now)
    put(
        i,
        local__warm=[],
        local__chainLink='model_not_loaded',
        local__mlxActiveGB=5e-06,
        verdict__code='base_only',
        verdict__minutes=61,
        verdict__since=now - 3660,
        verdict__lastJobAt=now - 3660,
        verdict__demand={'present': False, 'held': False},
        verdict__peers={'busy': False, 'quietSeconds': 3600},
        stall__dueJobs=0.4,
        stall__demandPresent=False,
    )
    return put(i, **changes)


def base_only(now=NOW, minutes=12, **changes):
    """Base reward paid, no paid job for `minutes` awake minutes while gemma's demand held."""
    i = earning(now)
    put(
        i,
        verdict__code='base_only',
        verdict__minutes=minutes,
        verdict__since=now - minutes * MIN,
        verdict__lastJobAt=now - minutes * MIN,
        verdict__peers={'busy': False, 'quietSeconds': minutes * MIN},
        stall__dueJobs=6.0,
    )
    return put(i, **changes)


def never_served(now=NOW, warm=12 * MIN, **changes):
    """H1: a session warm and authorized for `warm` seconds without a single job, demand held."""
    i = earning(now)
    put(
        i,
        local__startedAt=now - warm - 60,
        verdict__code='unknown',
        verdict__reasons=['waiting'],
        verdict__lastJobAt=now - warm - 3600,
        stall__sessionJobs=0,
        stall__sessionWarmSeconds=warm,
        stall__dueJobs=None,
    )
    return put(i, **changes)


def closed(now=NOW, owner='bloomgauge', outcome='timedOut', **changes):
    """Darkbloom runs with admission closed (a drain that timed out), closed a minute ago; its
    last paid job came before the drain."""
    i = earning(now)
    put(
        i,
        verdict__code='base_only',
        verdict__minutes=5,
        verdict__since=NOW - 1200,
        verdict__lastJobAt=NOW - 1200,
        verdict__peers={'busy': False, 'quietSeconds': 300},
        local__admissionClosed=True,
        local__admissionFailed=outcome == 'timedOut',
        local__lifecycle=outcome,
        local__warm=[GEMMA],
        local__chainLink='drained',
        controller__drain={'since': now - 700, 'closedAt': now - 60, 'owner': owner},
    )
    return put(i, **changes)


def stopped(now=NOW, seen=200, **changes):
    """Darkbloom isn't running: its daemon-state was last written `seen` seconds ago."""
    i = earning(now)
    put(
        i,
        local__running=False,
        local__seenAt=now - seen,
        local__warm=[],
        local__chainLink='provider_offline',
        verdict__lastJobAt=NOW - 3600,
        verdict__code='offline',
        verdict__reasons=['provider_offline'],
        verdict__link='provider_offline',
        controller__disabled=False,
    )
    return put(i, **changes)


def new_session(now=NOW, age=60, **changes):
    """Darkbloom started `age` seconds ago and isn't connected yet."""
    i = earning(now)
    put(
        i,
        local__startedAt=now - age,
        local__connection='connecting',
        local__authorized=False,
        local__warm=[],
        local__mlxActiveGB=5e-06,
        local__chainLink='coordinator_offline',
        verdict__lastJobAt=NOW - 3600,
        stall__sessionJobs=0,
        verdict__code='unknown',
        verdict__reasons=['waiting'],
    )
    return put(i, **changes)


def step(inputs, mem=None):
    return gsp.step(copy.deepcopy(inputs), copy.deepcopy(mem))


class Mac:
    """G11 stepped over time on scenario inputs; its decisions, and what live did, in order."""

    def __init__(self):
        self.mem = None
        self.decisions = []
        self.args = None

    def __call__(self, inputs, live=()):
        inputs = copy.deepcopy(inputs)
        inputs['live'] = list(live)
        decision, self.mem, self.args = gsp.step(inputs, self.mem)
        self.decisions.append(decision)
        bad = gsp.check_invariants(self.args, decision)
        assert not bad, (bad, decision, self.args['health'], self.args['phase'])
        return decision


def row(action, at, cause=None, target=(GEMMA,), who='manager.watchdog', kind='recovery'):
    return {
        'at': at,
        'action': action,
        'target': list(target) if target else None,
        'who': who,
        'kind': kind,
        'cause': cause,
    }


# ---- the contract ------------------------------------------------------------------------------


class ContractTests(unittest.TestCase):
    def test_the_example_inputs_give_the_example_decision(self):
        decision, mem, args = step(gsp.EXAMPLE_INPUTS)
        self.assertEqual(decision, gsp.EXAMPLE_DECISION)
        self.assertEqual(json.loads(json.dumps(args)), args)
        self.assertEqual(gsp.plan(**json.loads(json.dumps(args)))[0], decision)
        self.assertEqual(json.loads(json.dumps(mem)), mem)

    def test_the_example_names_every_group_of_the_contract(self):
        self.assertEqual(
            sorted(gsp.EXAMPLE_INPUTS), sorted(['now', 'live', 'attempts'] + list(gsp.SPEC))
        )
        for group, spec in gsp.SPEC.items():
            self.assertEqual(sorted(gsp.EXAMPLE_INPUTS[group]), sorted(spec), group)
        self.assertEqual(sorted(gsp.EXAMPLE_DECISION), sorted(gsp.blank({}, {})))

    def test_fields_outside_the_contract_never_reach_a_row(self):
        i = unloaded()
        put(
            i,
            local__providerId='PROVIDER-ID-1',
            local__configPath='/Users/someone/.darkbloom/provider.toml',
            verdict__account='ACCOUNT-ID-2',
            controller__manager__hold__token='TOKEN-3',
            network__outage={'since': NOW - 60, 'scope': 'model', 'key': 'KEY-4'},
        )
        i['live'] = [dict(row('reload', NOW - 30), requestId='REQUEST-5')]
        decision, mem, args = step(i)
        text = json.dumps([decision, mem, args])
        for secret in ('PROVIDER-ID-1', '.darkbloom', 'ACCOUNT-ID-2', 'TOKEN-3', 'KEY-4'):
            self.assertNotIn(secret, text)
        self.assertNotIn('REQUEST-5', text)

    def test_a_selection_may_be_a_list_a_model_id_or_a_pair_key(self):
        pair = '@combo:["%s","%s"]' % (GPT, QWEN)
        self.assertEqual(gsp.models(pair), [GPT, QWEN])
        self.assertEqual(gsp.models(GEMMA), [GEMMA])
        self.assertEqual(gsp.models([QWEN, GPT, QWEN]), [GPT, QWEN])
        self.assertEqual(gsp.models('@combo:not json'), [])
        self.assertEqual(gsp.selection_key([QWEN, GPT]), pair)
        self.assertEqual(gsp.selection_key([GEMMA]), GEMMA)
        self.assertIsNone(gsp.selection_key([GEMMA, GPT, QWEN]))

    def test_the_module_can_t_act(self):
        """Standard library only (copy, json, math): no clock, randomness, files, processes or
        network, so no command can leave it."""
        tree = ast.parse(pathlib.Path(gsp.__file__).read_text(encoding='utf-8'))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {a.name.split('.')[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or '').split('.')[0])
        self.assertEqual(imported, {'copy', 'json', 'math'})
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        names |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        for banned in (
            'time',
            'random',
            'open',
            'os',
            'subprocess',
            'system',
            'urlopen',
            'socket',
            'datetime',
            'threading',
            'eval',
            'exec',
            '__import__',
            'print',
        ):
            self.assertNotIn(banned, names)

    def test_plan_modifies_none_of_its_arguments(self):
        for inputs in (unloaded(), closed(), stopped(), base_only(minutes=25), gsp.EXAMPLE_INPUTS):
            decision, mem, args = step(inputs)
            frozen = copy.deepcopy(args)
            again, _ = gsp.plan(**args)
            self.assertEqual(args, frozen)
            self.assertEqual(again, decision)

    def test_plan_version_and_decision_key(self):
        decision = step(unloaded())[0]
        self.assertEqual(decision['version'], 'g11.1')
        self.assertEqual(
            gsp.decision_key(decision), ['reload', GEMMA, None, 'health.dark']
        )


# ---- the desired state (§2) ----------------------------------------------------------------------


class DesireTests(unittest.TestCase):
    def test_the_manager_holds_what_it_would_hold_now(self):
        d = gsp.desire(earning())
        self.assertEqual(
            (d['run'], d['scope'], d['selection'], d['restore'], d['current']),
            (True, 'manager', [GEMMA], [GEMMA], [GEMMA]),
        )
        self.assertEqual((d['keepWarm'], d['modelCommands'], d['repairs']), (True, True, True))
        self.assertEqual(d['reasons'], ['desire.hold'])
        pinned = put(earning(), controller__manager__hold={'model': [GEMMA], 'source': 'manual'})
        self.assertEqual(gsp.desire(pinned)['reasons'], ['desire.hold', 'desire.pin'])

    def test_what_explains_a_serving_model_other_than_the_hold_is_never_a_mismatch(self):
        """BK Main, Sep 29: an excursion, a pair fallback or a move held for later; with
        none of those, the manager's own move home is due (voluntary, not G11's)."""
        pair = [GPT, QWEN]
        cases = {
            'excursion': ({'excursion': {'target': [QWEN]}}, [GEMMA], [GEMMA]),
            'pair_fallback': (
                {
                    'hold': {'model': pair, 'source': 'manual'},
                    'pairFallback': {'pair': pair, 'solo': [QWEN]},
                },
                [QWEN],
                pair,
            ),
            'switch_pending': ({'switchPending': 'retry'}, [GEMMA], [GEMMA]),
            'home_move': ({}, [GEMMA], [GEMMA]),
        }
        for why, (manager, restore, hold) in cases.items():
            with self.subTest(why=why):
                m = {'hold': {'model': [GEMMA], 'source': 'history'}, **manager}
                i = put(earning(), local__models=[QWEN], local__warm=[QWEN], controller__manager=m)
                d = gsp.desire(i)
                self.assertEqual(d['selection'], [QWEN])
                self.assertEqual(d['restore'], restore)
                self.assertIn('desire.' + why, d['reasons'])
                self.assertTrue(d['keepWarm'] and d['modelCommands'])
                self.assertIsNone(d['hold'])
        ended = put(
            earning(),
            local__models=[QWEN],
            controller__manager__excursion={'target': [QWEN], 'endReason': 'evidence'},
        )
        self.assertIn('desire.home_move', gsp.desire(ended)['reasons'])

    def test_a_pick_that_failed_for_memory_restores_the_home_like_live(self):  # 58, Oct 6 06:41
        m = {'hold': {'model': [QWEN], 'source': 'manual'}, 'home': {'model': [GEMMA]}}
        error = {'model': [QWEN], 'at': NOW - 30, 'memory': True}
        i = put(earning(), local__models=[QWEN], local__warm=[], local__loadError=error,
                controller__manager=m)  # fmt: skip
        d = gsp.desire(i)
        self.assertEqual((d['selection'], d['restore']), ([GEMMA], [GEMMA]))
        self.assertIn('desire.pick_failed', d['reasons'])
        # Not for memory, or the Manager's own hold: the pick stays.
        for err, source in (({**error, 'memory': False}, 'manual'), (error, 'history')):
            with self.subTest(memory=err['memory'], source=source):
                j = put(i, local__loadError=err, controller__manager__hold__source=source)
                self.assertEqual(gsp.desire(j)['restore'], [QWEN])

    def test_the_saved_home_then_the_last_good_model_stand_in_for_the_hold(self):
        i = put(stopped(), controller__manager={'home': {'model': [GPT], 'source': 'history'}})
        d = gsp.desire(i)
        self.assertEqual((d['selection'], d['restore'], d['current']), ([GPT], [GPT], None))
        self.assertEqual(d['reasons'], ['desire.restore', 'desire.saved_home'])
        i = put(stopped(), controller__manager={'lastGood': [QWEN]})
        self.assertEqual(gsp.desire(i)['restore'], [QWEN])
        i = put(earning(), controller__manager={})
        self.assertEqual(gsp.desire(i)['reasons'], ['desire.hold', 'desire.current'])

    def test_provider_toml_is_never_compared_with_the_home(self):
        d = gsp.desire(put(earning(), toml__models=[QWEN]))
        self.assertEqual(
            (d['selection'], d['hold'], d['reasons']), ([GEMMA], None, ['desire.hold'])
        )

    def test_manual_keeps_your_selection_and_a_restart_serves_your_saved_list(self):
        i = put(
            earning(),
            scope__scope='manual',
            scope__owner='you',
            scope__selection=[GPT],
            local__models=[GPT],
            toml__models=[QWEN, GPT],
        )
        d = gsp.desire(i)
        self.assertEqual((d['selection'], d['restore']), ([GPT], [GPT, QWEN]))
        self.assertEqual((d['keepWarm'], d['modelCommands'], d['repairs']), (True, True, True))
        self.assertEqual(d['reasons'], ['desire.manual'])
        put(i, toml__models=None)
        self.assertEqual(gsp.desire(i)['restore'], [GPT])

    def test_manual_holds_rather_than_replace_your_choice(self):
        manual = dict(scope__scope='manual', scope__owner='you', scope__selection=[GPT])
        cases = {
            'list_3plus': put(
                earning(), toml__models=[GEMMA, GPT, QWEN], local__models=[GPT], **manual
            ),
            'serving_mismatch': put(earning(), local__models=[QWEN], **manual),
            'selection_unknown': put(earning(), **dict(manual, scope__selection=None)),
        }
        for hold, i in cases.items():
            with self.subTest(hold=hold):
                d = gsp.desire(i)
                self.assertEqual(d['hold'], hold)
                self.assertEqual(
                    (d['keepWarm'], d['modelCommands'], d['repairs']), (False, False, True)
                )
        loading = put(earning(), local__models=[QWEN], local__busy='loading', **manual)
        self.assertIsNone(gsp.desire(loading)['hold'])

    def test_an_empty_list_is_every_downloaded_model(self):
        """B52: `enabled_models = []` serves every downloaded model (Darkbloom.swift:157-164):
        three or more of them are a list G1 never replaces; one or two are kept warm."""
        manual = dict(scope__scope='manual', scope__owner='you', scope__selection=[GPT])
        i = put(
            earning(), toml__models=None, toml__everyDownloaded=3, local__models=[GPT], **manual
        )
        d = gsp.desire(i)
        self.assertEqual((d['hold'], d['keepWarm'], d['modelCommands']), ('list_3plus', False, False))
        self.assertEqual(d['reasons'], ['desire.manual', 'desire.list_3plus'])
        for count in (1, 2, None):
            with self.subTest(count=count):
                put(i, toml__everyDownloaded=count)
                d = gsp.desire(i)
                self.assertIsNone(d['hold'])
                self.assertTrue(d['keepWarm'] and d['modelCommands'])
        # a named list wins: everyDownloaded only counts with no models listed
        put(i, toml__models=[GPT], toml__everyDownloaded=4)
        self.assertIsNone(gsp.desire(i)['hold'])

    def test_keep_this_mac_earning_off_and_a_legacy_strategy_only_watch(self):
        off = put(earning(), scope__scope='manual', scope__selection=[GEMMA], scope__enabled=False)
        d = gsp.desire(off)
        self.assertEqual(
            (d['keepWarm'], d['repairs'], d['reasons']),
            (False, False, ['desire.manual', 'desire.keep_off']),
        )
        legacy = put(earning(), scope__owner='optimizer')
        d = gsp.desire(legacy)
        self.assertEqual((d['legacy'], d['keepWarm'], d['repairs']), (True, False, False))

    def test_autopilot_leaves_only_the_launch_agent(self):
        pilot = put(
            earning(), scope__scope='autopilot', scope__owner='autopilot', scope__repairs=True
        )
        d = gsp.desire(pilot)
        self.assertEqual(
            (d['autopilot'], d['modelCommands'], d['keepWarm'], d['repairs']),
            (True, False, False, True),
        )
        # Daemon-state says Autopilot before G1's scope does (Review A9): no model command.
        lagging = put(earning(), local__autopilot=True)
        d = gsp.desire(lagging)
        self.assertEqual((d['autopilot'], d['modelCommands'], d['repairs']), (True, False, True))

    def test_a_stop_an_off_hour_and_a_stuck_stop_keep_it_stopped(self):
        cases = {
            'stopped': {},
            'schedule_off': {'scope__schedule': {'until': NOW + 3600}},
            'stuck': {'scope__stuck': True},
        }
        for why, changes in cases.items():
            with self.subTest(why=why):
                d = gsp.desire(put(earning(), scope__scope='stopped', scope__owner=None, **changes))
                self.assertEqual((d['run'], d['reasons']), (False, ['desire.' + why]))
                self.assertEqual(d['stuck'], why == 'stuck')

    def test_a_user_action_owns_the_moment(self):
        cases = {
            'pending': {'controller__pending': {'kind': 'manager-restore', 'at': NOW - 10}},
            'keep_loaded': {'controller__pending': {'kind': 'keep-loaded'}},
            'requested': {'controller__requestedModel': GPT},
            'manual_watch': {'controller__watchManual': True},
        }
        for why, changes in cases.items():
            with self.subTest(why=why):
                self.assertEqual(gsp.desire(put(earning(), **changes))['defer'], why)
        self.assertEqual(sorted(cases), sorted(gsp.DEFERRALS))

    def test_a_stale_or_unknown_scope_is_unknown(self):
        for changes in (
            {'scope__at': NOW - 120},
            {'scope__scope': 'sideways'},
            {'scope__at': None},
        ):
            d = gsp.desire(put(earning(), **changes))
            self.assertIsNone(d['run'])
            self.assertIn('inputs.stale_scope', d['reasons'])

    def test_your_own_idle_setting_makes_an_unloaded_model_desired(self):
        d = gsp.desire(put(earning(), toml__idleChosen=True))
        self.assertTrue(d['resting'])
        self.assertIn('desire.resting', d['reasons'])
        d = gsp.desire(put(earning(), toml__idleChosen=True, keepLoaded__on=True))
        self.assertFalse(d['resting'])
        self.assertTrue(d['keepLoaded']['restartPending'])
        d = gsp.desire(put(earning(), keepLoaded__on=True, keepLoaded__appliedAt=NOW - 60))
        self.assertEqual(
            (d['keepLoaded']['applied'], d['keepLoaded']['restartPending']), (True, False)
        )


# ---- observation and assessment (§3) ---------------------------------------------------------


def health(inputs):
    desired = gsp.desire(inputs)
    return gsp.assess(desired, gsp.observe(inputs), inputs['now'])


class AssessTests(unittest.TestCase):
    def test_only_the_verdict_says_earning(self):
        self.assertEqual(health(earning())['state'], 'earning')
        waiting = put(earning(), verdict__code='unknown', verdict__reasons=['waiting'])
        self.assertEqual(health(waiting), {'state': 'ready_idle', 'link': None, 'sub': 'waiting'})
        self.assertEqual(health(base_only(minutes=5))['sub'], 'base_only')

    def test_the_local_chain_names_a_broken_link_before_the_verdict_catches_up(self):
        for link in gsp.DARK_LINKS:
            with self.subTest(link=link):
                self.assertEqual(
                    health(put(earning(), local__chainLink=link)),
                    {'state': 'dark', 'link': link, 'sub': None},
                )
        # Every visible link holding never makes a Mac healthy on its own.
        switching = put(earning(), verdict__code='unknown', verdict__reasons=['switching'])
        self.assertEqual(health(switching)['state'], 'unknown')

    def test_not_eligible_names_its_link_and_a_runtime_that_isn_t_verified(self):
        i = put(
            earning(), verdict__code='not_eligible', verdict__link='trust', verdict__missedEpochs=2
        )
        self.assertEqual(health(i), {'state': 'not_eligible', 'link': 'trust', 'sub': None})
        put(i, verdict__link='unknown', network__runtimeVerified=False)
        self.assertEqual(health(i)['link'], 'runtime')

    def test_a_model_loaded_again_since_the_verdict_read_it_is_not_its_link(self):
        """G3's verdict is up to 150 s old: right after a reload it can still name
        model_not_loaded while daemon-state shows the model warm. The plan read the verdict's
        link and restarted for an unloaded model that was loaded (Sep 30 night replay)."""
        i = put(
            earning(), verdict__code='not_eligible', verdict__link='model_not_loaded'
        )  # local: gemma warm, chain link unknown
        self.assertEqual(health(i), {'state': 'not_eligible', 'link': 'unknown', 'sub': None})
        d = step(i)[0]
        self.assertNotEqual((d['action'], d['cause']), ('restart', 'model_not_loaded'))
        put(i, local__warm=[], local__chainLink='model_not_loaded')
        self.assertEqual(health(i)['link'], 'model_not_loaded')

    def test_a_stall_needs_demand_and_jobs_due_at_this_mac_s_own_share(self):
        self.assertEqual(
            health(base_only()), {'state': 'stall_suspected', 'link': None, 'sub': 'verdict'}
        )
        for changes in (
            {'stall__dueJobs': 1.0},  # a thin model
            {'stall__dueJobs': None},
            {'verdict__demand': {'present': True, 'held': False}},
            {'verdict__onBattery': True},  # about to sleep
            {'verdict__minutes': 200},  # ordinary quiet after 3 hours
        ):
            with self.subTest(changes=changes):
                self.assertEqual(health(base_only(**changes))['state'], 'ready_idle')

    def test_a_stall_is_confirmed_by_persistence_never_by_silence_alone(self):
        self.assertEqual(health(base_only(minutes=25))['state'], 'stall_suspected')
        for changes in (
            {'stall__lastProbeAt': NOW - 6 * MIN},
            {'verdict__peers': {'busy': True, 'quietSeconds': 21 * MIN}},
            {'network__runtimeVerified': False},
        ):
            with self.subTest(changes=changes):
                self.assertEqual(
                    health(base_only(minutes=25, **changes))['state'], 'stall_confirmed'
                )
        answered = base_only(
            minutes=25, stall__lastProbeAt=NOW - 6 * MIN, stall__jobAfterProbe=True
        )
        self.assertEqual(health(answered)['state'], 'stall_suspected')
        early = base_only(minutes=25, stall__lastProbeAt=NOW - 2 * MIN)
        self.assertEqual(health(early)['state'], 'stall_suspected')

    def test_h1_a_session_that_never_served_on_a_shared_account_too(self):
        self.assertEqual(
            health(never_served()), {'state': 'stall_suspected', 'link': None, 'sub': 'session'}
        )
        shared = never_served(
            verdict__accountShared=True, warm=21 * MIN, stall__lastProbeAt=NOW - 8 * MIN
        )
        self.assertEqual(health(shared)['state'], 'stall_confirmed')
        self.assertEqual(health(never_served(stall__demandPresent=False))['state'], 'ready_idle')
        self.assertEqual(health(never_served(warm=5 * MIN))['state'], 'ready_idle')

    def test_h1_restarts_only_where_demand_would_route_work(self):
        """The stall ladder never restarts below RESTART_MIN_PRESSURE requests per warm provider
        ("a restart does no better than waiting"); a never-served session on a thin model (or
        with no demand reading) is only probed. Replays: FailedReload's and ResidualMemory's
        sessions that never served, with gemma's demand down 95%."""
        probed = dict(warm=21 * MIN, stall__lastProbeAt=NOW - 8 * MIN)
        self.assertEqual(health(never_served(**probed))['state'], 'stall_confirmed')
        for pressure in (0.07, None):
            thin = never_served(stall__demandPressure=pressure, **probed)
            self.assertEqual(health(thin)['state'], 'stall_suspected', pressure)
            d = step(thin)[0]
            self.assertEqual((d['action'], d['reasons'][0]), ('wait', 'ladder.unconfirmed'))
            self.assertIn(['probe', 'pre.recent'], d['blocked'])
        # The verdict's own trigger keeps its due jobs (this Mac's share), not this bar.
        verdict = base_only(
            minutes=22, stall__demandPressure=0.07, stall__lastProbeAt=NOW - 8 * MIN
        )
        self.assertEqual(health(verdict)['state'], 'stall_confirmed')

    def test_offline_says_why(self):
        cases = {
            'disabled': {'controller__disabled': True},
            'owed_start': {'controller__lastCommand': {'at': NOW - 300, 'target': [GEMMA]}},
            'gave_up': {
                'controller__lastCommand': {'at': NOW - 3 * 3600, 'heldAt': NOW - 25 * MIN}
            },
            'agent_unloaded': {'controller__unloadedSince': NOW - 30},
            'unknown': {'controller__disabled': None},
            'relaunching': {},
        }
        for sub, changes in cases.items():
            with self.subTest(sub=sub):
                self.assertEqual(
                    health(stopped(**changes)),
                    {'state': 'offline', 'link': 'provider_offline', 'sub': sub},
                )
        # A command of BloomGauge's long ago, never held, is not owed any more.
        old = stopped(controller__lastCommand={'at': NOW - 3600})
        self.assertEqual(health(old)['sub'], 'relaunching')

    def test_a_closed_admission_names_who_closed_it(self):
        for owner in ('bloomgauge', 'you', 'stop'):
            self.assertEqual(
                health(closed(owner=owner)), {'state': 'closed', 'link': 'drained', 'sub': owner}
            )
        self.assertEqual(health(closed(controller__drain=None))['sub'], 'unknown')
        idle = put(earning(), local__drainedIdle=True, local__warm=[])
        self.assertEqual(health(idle)['state'], 'closed')

    def test_outage_update_sleep_pause_and_what_is_unknown(self):
        cases = [
            ({'network__outage': {'since': NOW - 300, 'scope': 'model'}}, 'outage', 'model'),
            (
                {'verdict__code': 'unknown', 'verdict__reasons': ['network_outage']},
                'outage',
                'network',
            ),
            ({'update__versionAt': NOW - 120}, 'updating', None),
            ({'verdict__code': 'asleep'}, 'asleep', None),
            ({'host__awake': False}, 'asleep', None),
            ({'verdict__code': 'paused'}, 'paused', 'verdict'),
            ({'scope__scope': 'stopped'}, 'paused', 'stopped'),
            ({'verdict__at': NOW - 200}, 'unknown', 'stale_verdict'),
            ({'local__readAt': NOW - 40}, 'unknown', 'stale_state'),
            (
                {'verdict__code': 'unknown', 'verdict__reasons': ['credits_stale']},
                'unknown',
                'credits_stale',
            ),
            (
                {'verdict__code': 'unknown', 'verdict__reasons': ['no_account']},
                'unknown',
                'no_account',
            ),
            ({'scope__at': NOW - 600}, 'unknown', 'stale_scope'),
        ]
        for changes, state, sub in cases:
            with self.subTest(changes=changes):
                h = health(put(earning(), **changes))
                self.assertEqual((h['state'], h['sub']), (state, sub))

    def test_a_stale_host_reading_is_unknown_not_asleep(self):
        o = gsp.observe(put(earning(), host__readingsAt=NOW - 60))
        self.assertIsNone(o['host'])
        self.assertEqual(o['stale'], [])
        self.assertEqual(health(put(earning(), host__readingsAt=NOW - 60))['state'], 'earning')


# ---- in-between states and their deadlines (§4) ------------------------------------------------


class PhaseTests(unittest.TestCase):
    """Every phase: before its deadline G11 waits for it (with the deadline), after it the phase
    fails and names the cause the next rung works on."""

    def test_starting_then_verifying_then_the_coordinator_ladder(self):
        mac = Mac()
        d = mac(new_session(NOW, age=60))
        self.assertEqual(
            (d['action'], d['phase'], d['deadline']), ('wait', 'starting', NOW - 60 + 300)
        )
        self.assertEqual(d['reasons'][0], 'phase.starting.open')
        d = mac(new_session(NOW + 300, age=360))
        self.assertEqual((d['action'], d['phase']), ('wait', 'verifying'))
        self.assertEqual(d['reasons'][:2], ['phase.verifying.open', 'gate.verifying'])
        self.assertEqual(d['deadline'], NOW - 60 + 16 * MIN)
        d = mac(new_session(NOW + 15 * MIN + 1, age=16 * MIN + 1))
        self.assertEqual(
            (d['action'], d['cause'], d['grounds']), ('restart', 'coordinator_offline', 'deadline')
        )
        self.assertEqual(d['target'], [GEMMA])

    def test_loading_waits_max_5_min_or_3_p90_then_the_model_not_loaded_ladder(self):
        mac = Mac()
        load = dict(local__busy='loading', local__mlxActiveGB=3.2, history__loadP90Seconds=150.0)
        d = mac(unloaded(NOW, **load))
        self.assertEqual((d['action'], d['phase'], d['deadline']), ('wait', 'loading', NOW + 450))
        d = mac(unloaded(NOW + 300, **load))
        self.assertEqual(d['phase'], 'loading')
        # The load ended without anything warm: the ladder's first rung, a reload.
        d = mac(unloaded(NOW + 451))
        self.assertEqual(
            (d['action'], d['cause'], d['target']), ('reload', 'model_not_loaded', [GEMMA])
        )
        # A load that never ends: past its deadline the reload can't help, so a restart.
        mac = Mac()
        mac(unloaded(NOW, **load))
        d = mac(unloaded(NOW + 451, **load))
        self.assertEqual((d['action'], d['grounds']), ('restart', 'deadline'))
        self.assertEqual(
            d['blocked'][:2], [['reload', 'pre.loading'], ['purge_reload', 'pre.loading']]
        )

    def test_a_drain_is_waited_out_then_counts_as_closed(self):
        mac = Mac()
        drain = dict(
            local__lifecycle='draining',
            local__chainLink='drained',
            controller__drain={'since': NOW - 100, 'owner': 'bloomgauge'},
        )
        d = mac(put(earning(NOW), verdict__code='base_only', verdict__minutes=3, **drain))
        self.assertEqual(
            (d['action'], d['phase'], d['deadline']), ('wait', 'draining', NOW - 100 + 670)
        )
        self.assertEqual(d['reasons'][:2], ['phase.draining.open', 'gate.draining'])
        # Still draining past its deadline: a closed admission of BloomGauge's, repaired at once.
        d = mac(put(earning(NOW + 571), verdict__code='base_only', verdict__minutes=13, **drain))
        self.assertEqual(
            (d['action'], d['health'], d['grounds']), ('restart', 'closed', 'closed_own')
        )

    def test_a_switch_is_waited_out_too(self):
        mac = Mac()
        switch = dict(
            local__modelSwitch='switching', verdict__code='unknown', verdict__reasons=['waiting']
        )
        d = mac(put(earning(NOW), **switch))
        self.assertEqual(
            (d['action'], d['phase'], d['deadline']),
            ('wait', 'switching', NOW + gsp.SWITCH_SECONDS),
        )
        d = mac(
            put(
                earning(NOW + gsp.SWITCH_SECONDS),
                controller__drain={'owner': 'bloomgauge'},
                **switch,
            ),
        )
        self.assertEqual((d['action'], d['health']), ('restart', 'closed'))

    def test_a_closed_admission_of_ours_is_repaired_at_once_anyone_else_s_told_after_3_min(self):
        d = step(closed(owner='bloomgauge'))[0]
        self.assertEqual(
            (d['action'], d['cause'], d['grounds'], d['target']),
            ('restart', 'closed', 'closed_own', [GEMMA]),
        )
        self.assertEqual(step(closed(owner='you'))[0]['action'], 'restart')
        mac = Mac()
        d = mac(closed(NOW, owner=None, controller__drain={'closedAt': NOW - 60}))
        self.assertEqual((d['action'], d['phase'], d['deadline']), ('wait', 'closed', NOW + 120))
        d = mac(closed(NOW + 121, owner=None, controller__drain={'closedAt': NOW - 60}))
        self.assertEqual((d['action'], d['cause']), ('notify', 'closed'))
        self.assertEqual(d['blocked'], [['restart', 'pre.not_own']])
        d = mac(closed(NOW + 200, owner=None, controller__drain={'closedAt': NOW - 60}))
        self.assertEqual((d['action'], d['reasons'][0]), ('wait', 'ladder.exhausted'))

    def test_verifying_then_the_trust_ladder(self):
        mac = Mac()
        verify = dict(
            local__startedAt=NOW - 5 * MIN, local__authorized=False, local__chainLink='trust'
        )
        d = mac(put(earning(NOW), verdict__code='unknown', verdict__reasons=['waiting'], **verify))
        self.assertEqual(
            (d['action'], d['phase'], d['deadline']), ('wait', 'verifying', NOW + 11 * MIN)
        )
        d = mac(
            put(
                earning(NOW + 11 * MIN),
                verdict__code='unknown',
                verdict__reasons=['waiting'],
                **verify,
            ),
        )
        self.assertEqual((d['action'], d['cause'], d['grounds']), ('restart', 'trust', 'deadline'))

    def test_an_update_is_waited_out(self):
        mac = Mac()
        update = dict(
            update__versionAt=NOW - 60,
            local__startedAt=NOW - 50,
            local__chainLink='model_not_loaded',
            local__warm=[],
            local__mlxActiveGB=5e-06,
        )
        d = mac(put(earning(NOW), **update))
        self.assertEqual(
            (d['action'], d['phase'], d['deadline']), ('wait', 'updating', NOW - 50 + 600)
        )
        self.assertEqual(d['reasons'][:2], ['phase.updating.open', 'gate.updating'])
        # A relaunch after the promotion holds again, never past 30 minutes from the first sign.
        d = mac(
            put(
                earning(NOW + 500),
                **dict(update, update__watchdogAt=NOW + 400, local__startedAt=NOW + 420),
            ),
        )
        self.assertEqual(d['deadline'], NOW + 420 + 600)
        late = put(earning(NOW), update__versionAt=NOW - 25 * MIN, local__startedAt=NOW - 60)
        self.assertEqual(step(late)[2]['phase']['deadline'], NOW + 5 * MIN)
        d = step(put(earning(NOW + 700), **update))[0]
        self.assertEqual(d['action'], 'reload')

    def b19_update(self, at, **update):
        """UpdateWindowReplay's B19 shape (G11's paired sim, seed 1, day 2.60): Darkbloom
        updated itself at T0 and its first start failed; your On started it 6 minutes later;
        the watchdog relaunch check counts its 600 s from its own check, so it promotes the new
        version at T0 + 17.5 min. The model isn't loaded yet: G11 would reload it."""
        t0 = NOW - 17 * MIN
        inputs = put(
            earning(at),
            update__versionAt=t0,
            update__watchdogAt=update.pop('watchdogAt', t0 + 60),
            local__startedAt=t0 + 6 * MIN,
            local__chainLink='model_not_loaded',
            local__warm=[],
            local__mlxActiveGB=5e-06,
        )
        return put(inputs, **{'update__' + k: v for k, v in update.items()}), t0

    def test_the_update_window_is_the_budget_s_hold_until_the_promotion(self):
        """B19: with the restart budget's update hold (update.holdKnown), G11 waits until the
        watchdog promotes the new version and 10 min more, not 10 min from your start."""
        # Before the promotion (past the fixed rule's deadline, T0 + 16 min): still updating.
        inputs, t0 = self.b19_update(NOW, holdKnown=True)
        put(inputs, update__hold={'at': t0, 'until': t0 + 30 * MIN})
        d = Mac()(inputs)
        self.assertEqual(
            (d['action'], d['phase'], d['deadline']), ('wait', 'updating', t0 + 30 * MIN)
        )
        self.assertIn('gate.updating', d['reasons'])
        # The promotion at T0 + 17.5 min: the hold ends 10 min after it.
        promoted = t0 + 17.5 * MIN
        hold = {'at': t0, 'until': promoted + 10 * MIN}
        inputs, _ = self.b19_update(promoted + 60, holdKnown=True, watchdogAt=promoted, hold=hold)
        d = step(inputs)[0]
        self.assertEqual(
            (d['action'], d['phase'], d['deadline']), ('wait', 'updating', promoted + 10 * MIN)
        )
        window = gsp.update_window(gsp.observe(inputs), promoted + 60)
        self.assertEqual(window, (t0, promoted + 10 * MIN))
        # Once it's over the budget says so (hold None) and G11 reloads.
        inputs, _ = self.b19_update(
            promoted + 10 * MIN, holdKnown=True, watchdogAt=promoted, hold=None
        )
        d = step(inputs)[0]
        self.assertEqual(d['action'], 'reload')
        self.assertNotIn('gate.updating', d['reasons'])
        # An update exit still holds by the fixed rule beside the budget's (the union).
        inputs, _ = self.b19_update(
            NOW, holdKnown=True, hold={'at': t0, 'until': NOW + 60}, exitedAt=NOW - 60
        )
        self.assertEqual(step(inputs)[2]['phase']['deadline'], NOW - 60 + 10 * MIN)

    def test_without_the_budget_s_hold_the_fixed_rule_stays(self):
        """Before B19 (no update.holdKnown) the window is 10 min after the new version's latest
        start: in the B19 shape it ends at T0 + 16 min, before the promotion."""
        inputs, t0 = self.b19_update(NOW - 2 * MIN)
        d = step(inputs)[0]
        self.assertEqual((d['phase'], d['deadline']), ('updating', t0 + 16 * MIN))
        inputs, t0 = self.b19_update(NOW)
        self.assertIsNone(gsp.update_window(gsp.observe(inputs), NOW))
        d = step(inputs)[0]
        self.assertEqual(d['action'], 'reload')
        # A hold given without holdKnown is ignored, as is an unknown one.
        inputs, _ = self.b19_update(NOW, hold={'at': t0, 'until': NOW + 5 * MIN})
        self.assertEqual(step(inputs)[0]['action'], 'reload')

    def test_relaunching_then_a_logged_start_for_an_unexplained_stop(self):
        mac = Mac()
        d = mac(stopped(NOW, seen=60))
        self.assertEqual(
            (d['action'], d['phase'], d['deadline']), ('wait', 'relaunching', NOW - 60 + 600)
        )
        d = mac(stopped(NOW + 541, seen=601))
        self.assertEqual(
            (d['action'], d['cause'], d['logOnly']), ('start', 'unexplained_stop', True)
        )
        self.assertEqual(d['reasons'][0], 'offline.unexplained_stop')
        self.assertEqual(d['target'], [GEMMA])

    def test_the_open_questions_defaults_are_switches(self):
        """Each default in force is one constant (design "Open questions"; BK Main, Sep 29)."""
        self.assertEqual((gsp.STALL_SUSPECT_SECONDS, gsp.STALL_CONFIRM_SECONDS), (600, 1200))
        self.assertIs(gsp.ONE_RESTART_PER_CAUSE, True)
        self.assertIs(gsp.ONE_RESTART_PER_EPISODE, True)  # BK Main, Sep 30 (B22 + B23)
        self.assertEqual(gsp.HOLD_ORDER, ('hold', 'home', 'lastGood'))
        saved = put(stopped(), controller__manager={'home': {'model': [GPT]}, 'lastGood': [QWEN]})
        original = (
            gsp.UNEXPLAINED_START,
            gsp.HOLD_ORDER,
            gsp.ONE_RESTART_PER_CAUSE,
            gsp.ONE_RESTART_PER_EPISODE,
        )
        try:
            gsp.UNEXPLAINED_START = 'notify'
            d = step(stopped(NOW, seen=601))[0]
            self.assertEqual((d['action'], d['cause']), ('notify', 'unexplained_stop'))
            gsp.HOLD_ORDER = ('hold', 'lastGood')  # never the saved home
            self.assertEqual(gsp.desire(saved)['restore'], [QWEN])
            gsp.ONE_RESTART_PER_CAUSE = gsp.ONE_RESTART_PER_EPISODE = False
            mac = Mac()
            mac(closed(NOW), [row('restart', NOW - 5)])
            d = mac(closed(NOW + 3 * MIN))
            self.assertEqual((d['verified']['outcome'], d['action']), ('not_fixed', 'notify'))
            self.assertIn(['restart', 'ladder.failed'], d['blocked'])
        finally:
            (
                gsp.UNEXPLAINED_START,
                gsp.HOLD_ORDER,
                gsp.ONE_RESTART_PER_CAUSE,
                gsp.ONE_RESTART_PER_EPISODE,
            ) = original
        self.assertEqual(gsp.desire(saved)['restore'], [GPT])

    def test_an_unloaded_launch_agent_is_bootstrapped_after_90_s_then_every_5_min(self):
        mac = Mac()
        d = mac(stopped(NOW, controller__unloadedSince=NOW - 30))
        self.assertEqual(
            (d['action'], d['phase'], d['deadline']), ('wait', 'agent_unloaded', NOW + 60)
        )
        d = mac(stopped(NOW + 61, controller__unloadedSince=NOW - 30))
        self.assertEqual(
            (d['action'], d['cause'], d['target']), ('bootstrap', 'agent_unloaded', None)
        )
        # The live loop's bootstrap failed: say so once, then retry every 5 minutes.
        live = [
            row('bootstrap', NOW + 70, cause='agent_unloaded', target=None, who='manager.unloaded')
        ]
        d = mac(
            stopped(NOW + 75, controller__unloadedSince=NOW - 30, controller__bootstrapAt=NOW + 70),
            live,
        )
        self.assertEqual((d['action'], d['phase']), ('wait', 'probation'))
        d = mac(
            stopped(NOW + 200, controller__unloadedSince=NOW - 30, controller__bootstrapAt=NOW + 70)
        )
        self.assertEqual(d['verified']['outcome'], 'not_fixed')
        self.assertEqual((d['action'], d['cause']), ('notify', 'agent_unloaded'))
        d = mac(
            stopped(NOW + 250, controller__unloadedSince=NOW - 30, controller__bootstrapAt=NOW + 70)
        )
        self.assertEqual(
            (d['action'], d['phase'], d['deadline']), ('wait', 'agent_unloaded', NOW + 370)
        )
        d = mac(
            stopped(NOW + 371, controller__unloadedSince=NOW - 30, controller__bootstrapAt=NOW + 70)
        )
        self.assertEqual(d['action'], 'bootstrap')

    def test_an_owed_start_after_90_s(self):
        owed = {'at': NOW - 300, 'target': [GEMMA]}
        mac = Mac()
        d = mac(stopped(NOW, seen=30, controller__lastCommand=owed))
        self.assertEqual((d['action'], d['phase'], d['deadline']), ('wait', 'owed_start', NOW + 60))
        d = mac(stopped(NOW + 61, seen=91, controller__lastCommand=owed))
        self.assertEqual(
            (d['action'], d['cause'], d['target'], d['logOnly']),
            ('start', 'owed_start', [GEMMA], False),
        )

    def test_waking_settles_180_s_before_one_reload(self):
        mac = Mac()
        d = mac(unloaded(NOW, controller__observedSince=NOW - 60))
        self.assertEqual((d['action'], d['phase'], d['deadline']), ('wait', 'waking', NOW + 120))
        d = mac(unloaded(NOW + 121, controller__observedSince=NOW - 60))
        self.assertEqual(d['action'], 'reload')

    def test_a_wait_names_the_repair_its_deadline_leads_to(self):
        """Review S4: a wait's `next` is the repair the ladder takes at its deadline if nothing
        else changes (WP2 then reads live acting first as timing, not live_only); None where the
        deadline leads to none, or there is no deadline. The decision itself is unchanged."""
        cases = [
            (unloaded(NOW, controller__observedSince=NOW - 60), 'waking', 'reload'),
            (stopped(NOW, controller__unloadedSince=NOW - 30), 'agent_unloaded', 'bootstrap'),
            (closed(NOW, controller__observedSince=NOW - 60), 'waking', 'restart'),
            (put(earning(NOW), local__authorized=False, local__chainLink='trust'), None, 'restart'),
            (put(unloaded(NOW), network__outage={'since': NOW - 60, 'scope': 'network'}),
             'outage', None),  # fmt: skip
            (put(earning(NOW), controller__observedSince=NOW - 60), 'waking', None),
        ]
        for inputs, phase, then in cases:
            with self.subTest(phase=phase, then=then):
                d = step(inputs)[0]
                self.assertEqual((d['action'], d['phase'], d['next']), ('wait', phase, then))
                if then:
                    self.assertGreater(d['deadline'], NOW)
        # At the deadline the ladder takes that repair.
        d = step(unloaded(NOW + 121, controller__observedSince=NOW - 60))[0]
        self.assertEqual((d['action'], d['next']), ('reload', None))

    def test_a_load_refused_for_memory_waits_3_min_then_purges_or_names_the_hog(self):
        refused = dict(
            local__loadError={'model': [GEMMA], 'at': NOW - 60, 'memory': True},
            local__memoryFits=False,
        )
        mac = Mac()
        d = mac(unloaded(NOW, **refused))
        self.assertEqual(
            (d['action'], d['phase'], d['deadline']), ('wait', 'memory_wait', NOW + 120)
        )
        d = mac(unloaded(NOW + 121, **refused))
        self.assertEqual((d['action'], d['cause']), ('notify', 'memory'))
        self.assertEqual(d['blocked'], [['purge_reload', 'pre.no_cache']])
        # The other app quits: the memory fits, though Darkbloom still reports the old refusal.
        # The simulation's memory hog: G11 stayed on the told 'memory' cause for hours, dark.
        back = dict(refused, local__memoryFits=True)
        d = mac(unloaded(NOW + 4 * MIN, **back))
        self.assertEqual(d['cause'], 'model_not_loaded')
        self.assertEqual(d['blocked'][0], ['reload', 'pre.memory'])  # the refusal is still fresh
        d = mac(unloaded(NOW + 9 * MIN, **back))  # the refusal is 10 minutes old
        self.assertEqual((d['action'], d['cause']), ('reload', 'model_not_loaded'))
        # When the purge credit covers it, the cache is purged and the model loaded at once.
        d = step(unloaded(NOW, local__purgeCovers=True, **refused))[0]
        self.assertEqual((d['action'], d['cost']), ('purge_reload', 2.0))
        self.assertEqual(d['blocked'], [['reload', 'pre.memory']])

    def test_probation_waits_for_its_checkpoints_then_credits_or_escalates(self):
        mac = Mac()
        d = mac(unloaded(NOW), [row('reload', NOW - 5, who='manager.idle')])
        self.assertEqual(
            (d['action'], d['phase'], d['deadline']), ('wait', 'probation', NOW - 5 + 240)
        )
        self.assertEqual(d['reasons'][0], 'phase.probation.open')
        d = mac(put(earning(NOW + 60)))
        self.assertEqual(
            d['verified'],
            {'action': 'reload', 'cause': 'model_not_loaded', 'at': NOW - 5, 'outcome': 'fixed'},
        )
        self.assertEqual(d['action'], 'none')
        mac = Mac()
        mac(unloaded(NOW), [row('reload', NOW - 5, who='manager.idle')])
        d = mac(unloaded(NOW + 236))
        self.assertEqual(d['verified']['outcome'], 'not_fixed')
        self.assertEqual(d['blocked'][0], ['reload', 'ladder.failed'])

    def test_resting_outage_and_sleep(self):
        d = step(unloaded(toml__idleChosen=True))[0]
        self.assertEqual((d['action'], d['health'], d['phase']), ('none', 'resting', 'resting'))
        d = step(unloaded(network__outage={'since': NOW - 300, 'scope': 'network'}))[0]
        self.assertEqual((d['action'], d['phase'], d['deadline']), ('wait', 'outage', None))
        self.assertEqual(d['reasons'][:2], ['phase.outage.open', 'gate.outage'])
        d = step(unloaded(verdict__code='asleep'))[0]
        self.assertEqual((d['action'], d['reasons']), ('none', ['health.asleep']))

    def test_after_an_outage_the_watchdog_window_and_this_install_s_jitter(self):
        mac = Mac()
        out = {'since': NOW - 600, 'scope': 'network'}
        mac(unloaded(NOW, network__outage=out))
        ended = {'end': NOW + 60, 'scope': 'network'}
        # A Mac Darkbloom can't reach yet: its restart waits out the window and the jitter.
        dark = dict(network__outage=None, network__ended=ended, verdict__code='not_eligible',
                    verdict__link='coordinator_offline', local__connection='connecting',
                    local__chainLink='coordinator_offline')  # fmt: skip
        d = mac(put(earning(NOW + 120), **dark))
        self.assertEqual(
            (d['action'], d['phase'], d['deadline']), ('wait', 'outage', NOW + 60 + 600 + 30)
        )
        d = mac(put(earning(NOW + 691), **dark))
        self.assertEqual((d['phase'], d['reasons'][0]), (None, 'ladder.maturing'))
        d = mac(put(earning(NOW + 120 + 600), **dark))  # coordinator_offline's 10 min, seen at +120
        self.assertEqual((d['action'], d['cause']), ('restart', 'coordinator_offline'))


# ---- the repair catalog and ladders (§5) --------------------------------------------------------


class LadderTests(unittest.TestCase):
    def test_model_not_loaded_reload_then_purge_then_restart_then_notify(self):
        mac = Mac()
        d = mac(unloaded(NOW))
        self.assertEqual((d['action'], d['rung'], d['cost'], d['ev']), ('reload', 1, 1.0, 105.7))
        # Live reloads; it fails with a load error (memory) the purge covers: purge + reload.
        mac(unloaded(NOW + 15), [row('reload', NOW + 10, who='manager.idle')])
        error = {'model': [GEMMA], 'at': NOW + 40, 'memory': True}
        d = mac(
            unloaded(
                NOW + 45, local__loadError=error, local__purgeCovers=True, local__memoryFits=False
            ),
        )
        self.assertEqual(d['verified']['outcome'], 'not_fixed')
        self.assertEqual((d['action'], d['rung']), ('purge_reload', 2))
        # That fails too: a restart, once the verdict confirms (or 20 minutes pass).
        mac(
            unloaded(NOW + 60),
            [row('purge', NOW + 50, who='optimizer.switch-purge'), row('reload', NOW + 55)],
        )
        d = mac(unloaded(NOW + 300))
        self.assertEqual(
            d['verified'],
            {
                'action': 'purge_reload',
                'cause': 'model_not_loaded',
                'at': NOW + 55,
                'outcome': 'not_fixed',
            },
        )
        self.assertEqual(
            (d['action'], d['reasons'][0], d['deadline']),
            ('wait', 'ladder.await_verdict', NOW + 20 * MIN),
        )
        confirmed = unloaded(
            NOW + 900, verdict__code='not_eligible', verdict__link='model_not_loaded'
        )
        d = mac(confirmed)
        self.assertEqual(
            (d['action'], d['rung'], d['grounds'], d['target']), ('restart', 3, 'deadline', [GEMMA])
        )
        self.assertAlmostEqual(d['cost'], 17.4)
        # The restart (live's) doesn't fix it: one restart per cause per episode, then a notice.
        mac(confirmed, [row('restart', NOW + 905)])
        d = mac(
            unloaded(
                NOW + 905 + 7 * MIN,
                verdict__code='not_eligible',
                verdict__link='model_not_loaded',
                local__startedAt=NOW + 950,
                stall__sessionJobs=0,
            ),
        )
        self.assertEqual(d['verified']['outcome'], 'not_fixed')
        self.assertEqual((d['action'], d['cause'], d['rung']), ('notify', 'model_not_loaded', 4))
        self.assertIn(['restart', 'ladder.cause_held'], d['blocked'])

    def test_a_file_cache_blocking_the_load_is_purged_at_once(self):
        d = step(unloaded(local__memoryFits=False, local__purgeCovers=True))[0]
        self.assertEqual((d['action'], d['blocked']), ('purge_reload', [['reload', 'pre.memory']]))
        self.assertEqual(d['verify'], {'by': NOW + 240, 'expect': 'warm'})
        cache = dict(local__memoryFits=False, local__purgeCovers=True)
        d = step(unloaded(limits__purgeAllowed=False, **cache))[0]
        self.assertEqual(d['blocked'][1], ['purge_reload', 'pre.purge_not_allowed'])
        d = step(unloaded(limits__purgeAt=NOW + 30, **cache))[0]
        self.assertEqual((d['action'], d['reasons'][0]), ('wait', 'budget.purge_gap'))

    def test_a_reload_needs_a_running_open_trusted_matching_selection(self):
        cases = {
            'pre.endpoint': {'local__endpointUsable': False},
            'pre.selection': {'local__models': []},
        }
        for code, changes in cases.items():
            with self.subTest(code=code):
                d = step(unloaded(**changes))[0]
                self.assertEqual(d['blocked'][0], ['reload', code])
        # Reloaded under 10 minutes ago by anyone: not again yet.
        mac = Mac()
        mac(unloaded(NOW - 500), [row('reload', NOW - 500, who='manager.idle')])
        mac(earning(NOW - 400))
        d = mac(unloaded(NOW))
        self.assertEqual(d['blocked'][0], ['reload', 'pre.recent'])

    def test_a_stall_probe_then_restart_then_notify_and_hold(self):
        quiet = NOW - 12 * MIN  # the last paid job; demand held since

        def stall(at, **changes):
            minutes = (at - quiet) / MIN
            return base_only(
                at, minutes=minutes, verdict__since=quiet, verdict__lastJobAt=quiet, **changes
            )

        mac = Mac()
        d = mac(stall(NOW))
        self.assertEqual(
            (d['action'], d['cause'], d['target'], d['rung']), ('probe', 'stall', [GEMMA], 1)
        )
        self.assertEqual(d['verify'], {'by': NOW + 300, 'expect': 'job'})
        # Live's test request brings no job; at 20 quiet minutes the stall is confirmed.
        probed = dict(stall__lastProbeAt=NOW + 20)
        d = mac(stall(NOW + 30), [row('probe', NOW + 20, who='stall.probe')])
        self.assertEqual((d['action'], d['phase']), ('wait', 'probation'))
        d = mac(stall(NOW + 330, **probed))
        self.assertEqual(d['verified']['outcome'], 'not_fixed')
        self.assertEqual((d['action'], d['reasons'][0]), ('wait', 'ladder.unconfirmed'))
        d = mac(stall(NOW + 8 * MIN, **probed))
        self.assertEqual(
            (d['action'], d['health'], d['grounds'], d['target']),
            ('restart', 'stall_confirmed', 'stall_confirmed', [GEMMA]),
        )
        self.assertEqual(d['ev'], 12.6)
        # Live restarts; the new session gets no work in the restart's 30 minutes: the cause is
        # held for the episode, with one notice.
        restarted = dict(probed, local__startedAt=NOW + 9 * MIN, stall__sessionJobs=0)
        d = mac(
            stall(NOW + 8 * MIN + 15, **probed),
            [row('restart', NOW + 8 * MIN + 10, who='stall.restart')],
        )
        self.assertEqual((d['action'], d['phase']), ('wait', 'probation'))
        d = mac(stall(NOW + 30 * MIN, **restarted))
        self.assertEqual((d['action'], d['phase']), ('wait', 'probation'))
        d = mac(stall(NOW + 38 * MIN + 11, **restarted))
        self.assertEqual(d['verified']['outcome'], 'not_fixed')
        self.assertEqual((d['action'], d['cause']), ('notify', 'stall'))
        self.assertEqual(
            d['blocked'], [['probe', 'ladder.failed'], ['restart', 'ladder.cause_held']]
        )
        d = mac(stall(NOW + 39 * MIN, **restarted))
        self.assertEqual((d['action'], d['reasons'][0]), ('wait', 'ladder.exhausted'))

    def test_a_restart_that_loses_the_base_reward_counts_twice(self):
        mac = Mac()
        confirmed = base_only(NOW, minutes=25, stall__lastProbeAt=NOW - 6 * MIN)
        mac(confirmed, [row('restart', NOW - 5, who='stall.restart')])
        lost = put(
            base_only(NOW + 19 * MIN, minutes=44, stall__lastProbeAt=NOW - 6 * MIN),
            local__startedAt=NOW + 30,
            verdict__lastBaseAt=NOW - 150,
            stall__sessionJobs=0,
        )
        d = mac(lost)
        self.assertEqual(d['verified']['outcome'], 'worse')

    def test_a_test_request_that_unlocks_work_needs_no_restart(self):
        mac = Mac()
        mac(never_served(NOW))
        mac(never_served(NOW + 30), [row('probe', NOW + 20, who='stall.probe')])
        d = mac(put(earning(NOW + 90), stall__jobAfterProbe=True))
        self.assertEqual((d['action'], d['verified']['outcome']), ('none', 'fixed'))

    def test_another_mac_s_job_is_never_this_mac_s_fix(self):
        """SharedAccount: with several Macs on the account a job credit after the test request
        may be another Mac's; only this Mac's own served requests count (Review A5)."""
        shared = dict(verdict__accountShared=True)
        for jobs, outcome in ((0, 'not_fixed'), (1, 'fixed')):
            with self.subTest(jobs=jobs):
                mac = Mac()
                mac(never_served(NOW, **shared))
                mac(never_served(NOW + 30, **shared), [row('probe', NOW + 20, who='stall.probe')])
                later = never_served(
                    NOW + 330, verdict__lastJobAt=NOW + 100, stall__sessionJobs=jobs, **shared
                )
                self.assertEqual(mac(later)['verified']['outcome'], outcome)

    def test_a_stall_restart_is_fixed_by_work_only(self):
        """SharedAccountReplay: the restart's new session was ready (warm, authorized) but got no
        job, and the verdict read no demand (a shared account; a session's first quiet minutes):
        base or readiness never fixes a stall, work does."""
        confirmed = never_served(
            NOW, warm=21 * MIN, verdict__accountShared=True, stall__lastProbeAt=NOW - 8 * MIN
        )
        for jobs, outcome in ((0, 'not_fixed'), (2, 'fixed')):
            with self.subTest(jobs=jobs):
                mac = Mac()
                self.assertEqual(mac(confirmed)['action'], 'restart')
                mac(confirmed, [row('restart', NOW + 10, cause='stall', who='stall.restart')])
                verified = None
                for at in range(int(NOW + 60), int(NOW + 32 * MIN), 60):
                    ready = never_served(
                        at,
                        warm=min(at - NOW - 60, 9 * MIN),
                        local__startedAt=NOW + 40,
                        verdict__accountShared=True,
                        verdict__demand={'present': None, 'held': None},
                        stall__sessionJobs=jobs,
                    )
                    verified = mac(ready)['verified']
                    if verified:
                        break
                self.assertEqual(verified['outcome'], outcome)

    def test_a_poor_track_record_turns_a_stall_restart_into_a_notice(self):
        attempts = [
            {'cause': 'stall', 'action': 'restart', 'at': NOW - 86400 * k, 'outcome': 'not_fixed'}
            for k in (2, 3, 4)
        ]
        i = base_only(NOW, minutes=25, stall__lastProbeAt=NOW - 6 * MIN, attempts=attempts)
        d = step(i)[0]
        self.assertEqual((d['action'], d['cause']), ('notify', 'stall'))
        self.assertIn(['restart', 'ev.negative'], d['blocked'])
        self.assertIn('track.restart=0.286', d['reasons'])

    def test_two_failures_of_a_rung_in_24_h_pass_it_over(self):
        attempts = [
            {
                'cause': 'model_not_loaded',
                'action': 'reload',
                'at': NOW - 3600 * k,
                'outcome': 'not_fixed',
            }
            for k in (3, 5)
        ]
        d = step(unloaded(attempts=attempts))[0]
        self.assertEqual(d['blocked'][0], ['reload', 'ladder.failed_twice'])
        self.assertEqual(d['blocked'][1], ['purge_reload', 'pre.no_cache'])

    def test_a_rung_that_failed_within_the_hour_starts_the_next_episode_one_higher(self):
        mac = Mac()
        mac(unloaded(NOW), [row('reload', NOW - 5, who='manager.idle')])
        mac(unloaded(NOW + 240))  # the reload failed
        for k in range(3):
            mac(earning(NOW + 300 + k * 300))  # it recovered: the episode ends after 10 min
        self.assertIsNone(mac.mem['episode'])
        d = mac(unloaded(NOW + 1500))
        self.assertEqual(d['blocked'][0], ['reload', 'ladder.escalated'])

    def test_trust_waits_out_its_16_minutes_then_one_restart(self):
        mac = Mac()
        drop = dict(local__authorized=False, local__chainLink='trust')
        d = mac(put(earning(NOW), **drop))
        self.assertEqual(
            (d['action'], d['reasons'][0], d['deadline']),
            ('wait', 'ladder.maturing', NOW + 16 * MIN),
        )
        self.assertIn('ev.restart=-14.1', d['reasons'])
        d = mac(put(earning(NOW + 16 * MIN), **drop))
        self.assertEqual(
            (d['action'], d['cause'], d['grounds'], d['ev']), ('restart', 'trust', 'deadline', 2.6)
        )

    def test_untrusted_waits_10_minutes_then_one_restart(self):
        mac = Mac()
        drop = dict(local__connection='untrusted', local__chainLink='coordinator_offline')
        d = mac(put(earning(NOW), **drop))
        self.assertEqual(
            (d['action'], d['reasons'][0], d['deadline']),
            ('wait', 'ladder.maturing', NOW + 10 * MIN),
        )
        d = mac(put(earning(NOW + 10 * MIN), **drop))
        self.assertEqual(
            (d['action'], d['cause'], d['ev']), ('restart', 'coordinator_offline', 12.6)
        )

    def test_a_runtime_that_isn_t_verified_restarts_on_liveness(self):
        i = put(
            earning(),
            verdict__code='not_eligible',
            verdict__link='unknown',
            network__runtimeVerified=False,
        )
        d = step(i)[0]
        self.assertEqual(
            (d['action'], d['cause'], d['grounds'], d['ev']),
            ('restart', 'runtime', 'liveness', 99.8),
        )
        # With every visible link holding and the runtime verified: only a notice.
        d = step(put(i, network__runtimeVerified=True))[0]
        self.assertEqual((d['action'], d['cause']), ('notify', 'not_eligible'))

    def test_eligibility_lost_with_routing_evidence_is_worth_one_restart(self):
        """Sep 30 00:02-05:46: every visible link held, Darkbloom paid no base reward for 5.7 h,
        Macs like this one were busy and the 00:14 test request came back model_not_loaded. The
        plan only told you and waited all night; with that evidence it restarts once (a new
        session), and without it it still only tells you."""
        def lost_at(now, **changes):
            base = {
                'verdict__code': 'not_eligible',
                'verdict__link': 'unknown',
                'verdict__missedEpochs': 3,
                'verdict__lastJobAt': NOW - 20 * MIN,
                'verdict__peers': {'busy': True, 'quietSeconds': now - NOW + 5 * MIN},
                'local__startedAt': NOW - 18 * MIN,
                'stall__sessionJobs': 0,
                'stall__lastProbeAt': NOW - 6 * MIN,
            }
            return put(earning(now), **{**base, **changes})

        lost = lost_at(NOW)
        d = step(lost)[0]
        self.assertEqual(
            (d['action'], d['cause'], d['rung'], d['grounds'], d['target'], d['ev']),
            ('restart', 'not_eligible', 1, 'deadline', [GEMMA], 42.6),
        )
        self.assertEqual(d['blocked'], [])
        # Peers busy 20 minutes are evidence too, without a test request.
        peers = put(copy.deepcopy(lost), stall__lastProbeAt=None)
        self.assertEqual(step(peers)[0]['action'], 'notify')
        put(peers, verdict__peers={'busy': True, 'quietSeconds': 20 * MIN})
        self.assertEqual(step(peers)[0]['action'], 'restart')
        # No evidence: a test request still in its window, answered, or from an older session.
        for probe in (NOW - 4 * MIN, NOW - 25 * MIN):
            with self.subTest(probe=probe):
                d = step(put(copy.deepcopy(lost), stall__lastProbeAt=probe))[0]
                self.assertEqual((d['action'], d['cause']), ('notify', 'not_eligible'))
                self.assertIn(['restart', 'pre.no_evidence'], d['blocked'])
        answered = put(copy.deepcopy(lost), verdict__lastJobAt=NOW - 2 * MIN)
        self.assertEqual(step(answered)[0]['action'], 'notify')
        # Live's restart doesn't bring the base back: one per cause per episode, then a notice.
        mac = Mac()
        mac(lost)
        mac(lost, [row('restart', NOW + 5, cause='not_eligible')])
        again = lost_at(
            NOW + 40 * MIN, local__startedAt=NOW + 10, stall__lastProbeAt=NOW + 20 * MIN
        )
        d = mac(again)
        self.assertEqual((d['action'], d['cause']), ('notify', 'not_eligible'))
        self.assertIn(['restart', 'ladder.cause_held'], d['blocked'])

    def test_memory_pressure_and_heat_are_only_ever_told(self):
        for link in ('memory_pressure', 'thermal'):
            with self.subTest(link=link):
                mac = Mac()
                d = mac(put(earning(NOW), local__chainLink=link))
                self.assertEqual(
                    (d['action'], d['reasons'][0], d['deadline']),
                    ('wait', 'ladder.await_verdict', NOW + 20 * MIN),
                )
                d = mac(put(earning(NOW + 20 * MIN), local__chainLink=link))
                self.assertEqual((d['action'], d['cause']), ('notify', link))
                confirmed = put(earning(), verdict__code='not_eligible', verdict__link=link)
                self.assertEqual(step(confirmed)[0]['action'], 'notify')

    def test_a_stuck_stop_is_told_once_and_never_undone(self):
        mac = Mac()
        stuck = put(closed(NOW, owner='stop'), scope__scope='stopped', scope__stuck=True)
        d = mac(stuck)
        self.assertEqual(
            (d['action'], d['cause'], d['reasons'][0]),
            ('notify', 'stuck_stop', 'notify.stuck_stop'),
        )
        d = mac(put(closed(NOW + 60, owner='stop'), scope__scope='stopped', scope__stuck=True))
        self.assertEqual((d['action'], d['reasons'][0]), ('none', 'desire.stuck'))

    def test_your_stop_whose_drain_finished_waits_the_grace(self):
        """BloomGauge's Stop whose drain finished ('drained', not timed out): its last
        daemon-state reads as closed after the process exited (manager.stop_finishing), so it is
        told only after STUCK_GRACE_SECONDS, if Darkbloom still runs like that."""
        mac = Mac()

        def stuck(at):
            i = put(
                closed(at, owner='stop', outcome='drained'),
                scope__scope='stopped',
                scope__stuck=True,
            )
            return put(i, controller__drain={'since': NOW - 30, 'closedAt': NOW, 'owner': 'stop'})

        for at in (NOW, NOW + 15, NOW + 179):
            self.assertEqual(mac(stuck(at))['action'], 'none', at - NOW)
        d = mac(stuck(NOW + 180))
        self.assertEqual((d['action'], d['cause']), ('notify', 'stuck_stop'))

    def test_a_stuck_stop_that_isn_t_bloomgauge_s_is_told_after_the_manager_s_grace(self):
        """manager.stuck waits STUCK_GRACE_SECONDS from the first sight of the closed admission
        before it tells you (a `darkbloom stop` in Terminal whose drain timed out, or the few
        seconds a stop that ended normally still reads as closed); BloomGauge's own Stop is told
        at once (above). Replay: StuckStopReplay, UnloadedAgentReplay's user stop."""
        mac = Mac()

        def stuck(at):
            i = put(closed(at, owner=None), scope__scope='stopped', scope__stuck=True)
            return put(i, controller__drain={'since': NOW - 700, 'closedAt': NOW, 'owner': None})

        for at in (NOW, NOW + 60, NOW + 179):
            d = mac(stuck(at))
            self.assertEqual((d['action'], d['reasons'][0]), ('none', 'desire.stuck'), at - NOW)
            self.assertIn('phase.closed.open', d['reasons'])
            self.assertEqual(d['deadline'], NOW + gsp.STUCK_GRACE_SECONDS)
        d = mac(stuck(NOW + 180))
        self.assertEqual((d['action'], d['cause']), ('notify', 'stuck_stop'))
        self.assertEqual(mac(stuck(NOW + 240))['action'], 'none')  # told once
        # Seen closed for a moment only (a stop that ended): no notice, and none after it.
        mac = Mac()
        self.assertEqual(mac(stuck(NOW))['action'], 'none')
        for at in (NOW + 20, NOW + 400):
            gone = put(stopped(at), scope__scope='stopped', controller__disabled=True)
            self.assertEqual(mac(gone)['action'], 'none')
            self.assertEqual(mac.decisions[-1]['reasons'][0], 'desire.stopped')
        # G1's scope is a control tick older than G11's reading: still stuck there, while
        # daemon-state already says the process exited. Nothing to tell, even after the grace.
        exited = put(stuck(NOW + 200), local__running=False, local__seenAt=NOW + 170)
        self.assertEqual(Mac()(exited)['action'], 'none')

    def test_an_owed_start_given_up_is_told_once(self):
        gave_up = stopped(controller__lastCommand={'at': NOW - 7 * 3600, 'heldAt': NOW - 3600})
        d = step(gave_up)[0]
        self.assertEqual((d['action'], d['cause']), ('notify', 'owed_gave_up'))

    def test_a_manual_restart_serves_your_saved_list(self):
        manual = dict(
            scope__scope='manual',
            scope__owner='you',
            scope__selection=[GPT],
            local__models=[GPT],
            toml__models=[GPT, QWEN],
        )
        d = step(closed(**manual))[0]
        self.assertEqual((d['action'], d['target']), ('restart', [GPT, QWEN]))
        owed = stopped(
            controller__lastCommand={'at': NOW - 300, 'target': [GPT]}, seen=100, **manual
        )
        self.assertEqual(step(owed)[0]['target'], [GPT, QWEN])

    def test_a_session_restart_renews_what_serves_a_restore_brings_back_the_hold(self):
        excursion = dict(
            local__models=[QWEN],
            local__warm=[QWEN],
            controller__manager__excursion={'target': [QWEN]},
            stall__model=[QWEN],
            verdict__model=[QWEN],
        )
        d = step(base_only(minutes=25, stall__lastProbeAt=NOW - 6 * MIN, **excursion))[0]
        self.assertEqual((d['action'], d['target']), ('restart', [QWEN]))
        d = step(closed(**excursion))[0]
        self.assertEqual((d['action'], d['target']), ('restart', [GEMMA]))

    def test_a_pending_keep_my_model_loaded_rides_on_the_restart(self):
        confirmed = unloaded(
            verdict__code='not_eligible',
            verdict__link='model_not_loaded',
            local__endpointUsable=False,
            keepLoaded__on=True,
        )
        d = step(confirmed)[0]
        self.assertEqual(d['action'], 'restart')
        self.assertIn('desire.keep_loaded_pending', d['reasons'])


class BudgetAndGateTests(unittest.TestCase):
    def test_the_restart_budget_is_never_exceeded(self):
        cases = [
            ({'limits__hourLeft': 0, 'limits__downPass': False}, 'budget.hour_cap', None),
            ({'limits__dayLeft': 0}, 'budget.day_cap', None),
            ({'limits__retryAt': NOW + 300}, 'budget.backoff', NOW + 300),
            ({'limits': None}, 'budget.unknown', None),
        ]
        for changes, code, deadline in cases:
            with self.subTest(code=code):
                d = step(closed(**changes))[0]
                self.assertEqual(
                    (d['action'], d['reasons'][0], d['deadline']), ('wait', code, deadline)
                )

    def test_a_mac_that_is_down_passes_the_hourly_cap_once_a_stall_never(self):
        d = step(closed(limits__hourLeft=0))[0]
        self.assertEqual(d['action'], 'restart')
        self.assertIn('budget.down_pass', d['reasons'])
        stall = base_only(minutes=25, stall__lastProbeAt=NOW - 6 * MIN, limits__hourLeft=0)
        self.assertEqual(step(stall)[0]['reasons'][0], 'budget.hour_cap')

    def test_quarantine_turns_a_restart_into_a_notice_and_holds_an_owed_start_until_6_h(self):
        d = step(closed(limits__quarantine=True))[0]
        self.assertEqual(
            (d['action'], d['blocked']), ('notify', [['restart', 'budget.quarantine']])
        )
        owed = stopped(
            seen=200,
            controller__lastCommand={'at': NOW - 300, 'heldAt': NOW - 100},
            limits__quarantine=True,
        )
        d = step(owed)[0]
        self.assertEqual(
            (d['action'], d['reasons'][0], d['deadline']),
            ('wait', 'budget.quarantine', NOW - 300 + 6 * 3600),
        )

    def test_gates_hold_restarts_reloads_and_probes_but_not_a_start(self):
        outage = {'since': NOW - 60, 'scope': 'model'}
        d = step(unloaded(network__outage=outage))[0]
        self.assertEqual((d['action'], d['reasons'][1]), ('wait', 'gate.outage'))
        owed = stopped(seen=200, controller__lastCommand={'at': NOW - 300}, network__outage=outage)
        self.assertEqual(step(owed)[0]['action'], 'start')
        unloaded_agent = stopped(controller__unloadedSince=NOW - 200, network__outage=outage)
        self.assertEqual(step(unloaded_agent)[0]['action'], 'bootstrap')

    def test_autopilot_only_bootstraps_or_tells_once_when_nothing_is_loaded(self):
        pilot = dict(scope__scope='autopilot', scope__owner='autopilot', scope__repairs=True)
        d = step(stopped(controller__unloadedSince=NOW - 200, **pilot))[0]
        self.assertEqual(d['action'], 'bootstrap')
        mac = Mac()
        d = mac(put(unloaded(NOW), **pilot))
        self.assertEqual((d['action'], d['reasons'][0]), ('none', 'desire.autopilot'))
        confirmed = dict(pilot, verdict__code='not_eligible', verdict__link='model_not_loaded')
        d = mac(put(unloaded(NOW + 60), **confirmed))
        self.assertEqual((d['action'], d['cause']), ('notify', 'autopilot_unloaded'))
        d = mac(put(unloaded(NOW + 120), **confirmed))
        self.assertEqual(d['action'], 'none')
        for i in (closed(**pilot), base_only(minutes=25, stall__lastProbeAt=NOW - 400, **pilot)):
            self.assertEqual(step(i)[0]['action'], 'none')

    def test_a_manual_hold_never_replaces_your_choice(self):
        hold = dict(
            scope__scope='manual',
            scope__owner='you',
            scope__selection=[GPT],
            toml__models=[GEMMA, GPT, QWEN],
        )
        d = step(closed(**hold))[0]
        self.assertEqual((d['action'], d['reasons'][0]), ('none', 'desire.list_3plus'))
        d = step(stopped(controller__unloadedSince=NOW - 200, **hold))[0]
        self.assertEqual(d['action'], 'bootstrap')

    def test_a_stop_a_pause_an_off_hour_or_a_user_action_means_nothing_automatic(self):
        for changes in (
            {'scope__scope': 'stopped'},
            {'scope__scope': 'stopped', 'scope__schedule': {'until': NOW + 600}},
            {'verdict__code': 'paused'},
            {'controller__pending': {'kind': 'manager-restore'}},
            {'controller__requestedModel': GPT},
        ):
            with self.subTest(changes=changes):
                agent = stopped(controller__unloadedSince=NOW - 200, **changes)
                for i in (closed(**changes), unloaded(**changes), agent):
                    self.assertEqual(step(i)[0]['action'], 'none')

    def test_unknown_inputs_block_every_action(self):
        for changes in (
            {'verdict__at': NOW - 400},
            {'local__readAt': NOW - 60},
            {'scope__at': NOW - 300},
            {'verdict': None},
        ):
            with self.subTest(changes=changes):
                for i in (closed(**changes), unloaded(**changes)):
                    d = step(i)[0]
                    self.assertEqual(d['action'], 'wait')
                    self.assertTrue(d['reasons'][0].startswith('inputs.'))


def update_dark(update, at, first=None, **changes):
    """Oct 1 night: Darkbloom updated itself at `update` and its new session never connected
    (dark, coordinator_offline), stepped by a Mac first at `first` (the dark clock), then `at`:
    the decision at `at`."""
    mac = Mac()
    first = at - 10 * MIN - 31 if first is None else first
    mac(new_session(first, age=first - update, **changes))
    return mac(new_session(at, age=at - update, **changes)), mac


class UpdateHoldTests(unittest.TestCase):
    """W2 (WP4-RESULTS.md; live Oct 1): an open Darkbloom update check (G9) or B30's update wave
    holds G11's restart, start and reload (gate.update / gate.update_wave, and the decision's
    phase says so); its test requests still go. Once the hold ends, a lone stall gets its one
    restart, as live B30 does."""

    def test_oct_1_night_no_restart_while_the_update_check_is_open(self):
        # Darkbloom 0.9.17 updated itself at 21:08; G9's check stayed open until 21:26:28. At
        # 21:25:31 G11 would have restarted: dark, coordinator_offline, no phase, no outage.
        update = NOW  # 21:08
        at = update + 17 * MIN + 31  # 21:25:31
        d, _ = update_dark(update, at)
        self.assertEqual(
            (d['action'], d['cause'], d['phase']), ('restart', 'coordinator_offline', None)
        )
        check = {'at': update, 'open': True}
        d, mac = update_dark(update, at, update__check=check)
        self.assertEqual((d['action'], d['reasons'][0]), ('wait', 'gate.update'))
        self.assertEqual(
            (d['phase'], d['cause'], d['health'], d['link']),
            ('update_check', 'coordinator_offline', 'dark', 'coordinator_offline'),
        )
        # Settled at 21:26:28 (paid work back at 21:26:00): no hold; earning, nothing to do.
        settled = update + 18 * MIN + 28
        self.assertEqual(mac(put(earning(settled), update__check=None))['action'], 'none')
        # Settled and still dark: the restart isn't held any more.
        d, mac = update_dark(update, at, update__check=check)
        d = mac(new_session(settled, age=settled - update))
        self.assertEqual((d['action'], d['cause']), ('restart', 'coordinator_offline'))
        self.assertNotIn('gate.update', d['reasons'])

    def test_a_restart_into_an_open_check_breaks_i3(self):
        at = NOW + 17 * MIN + 31
        d, mac = update_dark(NOW, at, update__check={'at': NOW, 'open': True})
        self.assertEqual(gsp.check_invariants(mac.args, d), [])
        forced = dict(d, action='restart', grounds='deadline', cost=17.0,
                      verify={'by': at + 600, 'expect': 'running'})  # fmt: skip
        self.assertIn('I3', gsp.check_invariants(mac.args, forced))
        # A settled check, or one older than G9's longest window, holds nothing.
        for check in ({'at': NOW, 'open': False}, {'at': at - 61 * MIN, 'open': True}, None):
            with self.subTest(check=check):
                d, _ = update_dark(NOW, at, update__check=check)
                self.assertEqual(d['action'], 'restart')

    def test_an_open_check_holds_a_reload_and_an_owed_start_not_a_test_request(self):
        check = {'at': NOW - 5 * MIN, 'open': True}
        d = step(unloaded(update__check=check))[0]
        self.assertEqual((d['action'], d['reasons'][0], d['phase']),
                         ('wait', 'gate.update', 'update_check'))  # fmt: skip
        owed = stopped(seen=200, controller__lastCommand={'at': NOW - 300}, update__check=check)
        self.assertEqual(step(owed)[0]['reasons'][0], 'gate.update')
        stall = base_only(NOW, minutes=12, update__check=check)
        self.assertEqual(step(stall)[0]['action'], 'probe')

    def test_b30_wave_holds_the_restart_then_a_lone_stall_gets_its_one_restart(self):
        quiet = NOW - 12 * MIN

        def stall(at, **changes):
            return base_only(at, minutes=(at - quiet) / MIN, verdict__since=quiet,
                             verdict__lastJobAt=quiet, **changes)  # fmt: skip

        def wave(at, affected=True):
            return {'readAt': at - 20, 'updateAt': quiet - 5 * MIN, 'affected': affected}

        mac = Mac()
        d = mac(stall(NOW, update__wave=wave(NOW)))
        self.assertEqual(d['action'], 'probe')  # B30: its test requests still go
        probed = dict(stall__lastProbeAt=NOW + 20)
        live = [row('probe', NOW + 20, who='stall.probe')]
        mac(stall(NOW + 30, update__wave=wave(NOW + 30)), live)
        mac(stall(NOW + 330, update__wave=wave(NOW + 330), **probed))
        for at in (NOW + 8 * MIN, NOW + 40 * MIN):
            d = mac(stall(at, update__wave=wave(at), **probed))
            self.assertEqual((d['action'], d['reasons'][0], d['phase']),
                             ('wait', 'gate.update_wave', 'update_wave'))  # fmt: skip
        # Other Macs recovered and this one still gets nothing: its own stall, one restart.
        at = NOW + 41 * MIN
        d = mac(stall(at, update__wave=wave(at, affected=False), **probed))
        self.assertEqual(
            (d['action'], d['health'], d['cause']), ('restart', 'stall_confirmed', 'stall')
        )
        self.assertNotIn('gate.update_wave', d['reasons'])

    def test_a_stale_or_old_wave_reading_holds_nothing(self):
        at = NOW + 17 * MIN + 31
        for w in (
            {'readAt': at - 600, 'updateAt': NOW, 'affected': True},
            {'readAt': at - 10, 'updateAt': at - 19 * HOUR, 'affected': True},
        ):
            with self.subTest(wave=w):
                self.assertEqual(update_dark(NOW, at, update__wave=w)[0]['action'], 'restart')
        w = {'readAt': at - 10, 'updateAt': NOW, 'affected': True}
        d = update_dark(NOW, at, update__wave=w)[0]
        self.assertEqual((d['action'], d['reasons'][0]), ('wait', 'gate.update_wave'))


def not_eligible(now=NOW, **changes):
    """Every link BloomGauge sees holds (gemma warm, trusted), yet G3 reads not_eligible: no base
    reward for 90 min, no busy peers (no evidence routing lost this Mac)."""
    i = earning(now)
    put(
        i,
        verdict__code='not_eligible',
        verdict__link=None,
        verdict__minutes=0,
        verdict__lastBaseAt=NOW - 90 * MIN,
        verdict__lastJobAt=NOW - 90 * MIN,
        verdict__peers={'busy': False, 'quietSeconds': 90 * MIN},
    )
    return put(i, **changes)


class AfterOutageTests(unittest.TestCase):
    """W3 (WP4-RESULTS.md, NetworkOutage): Darkbloom idle-unloaded the model during an 85-min
    outage. The window after the outage (the watchdog's 10 min and this install's jitter) is
    for restarts across the fleet; it held G11's local reload too (dark ~11 min, live < 1), then
    G3, still counting the outage's epochs as missed, made G11 tell you "not eligible" a minute
    before the Mac earned. Now: the reload goes once the problem has ended (never inside it, I3),
    and not_eligible waits for its first settlement after the Mac was whole again."""

    OUT = {'since': NOW - 85 * MIN, 'scope': 'network'}
    END = NOW + 60
    ENDED = dict(network__outage=None, network__ended={'end': NOW + 60, 'scope': 'network'})

    def outage_then(self, mac):
        d = mac(unloaded(NOW, network__outage=self.OUT))
        held = ['phase.outage.open', 'gate.outage']
        self.assertEqual((d['action'], d['reasons'][:2]), ('wait', held))
        return mac

    def test_the_reload_goes_once_the_outage_ended_not_inside_it(self):
        mac = self.outage_then(Mac())
        d = mac(unloaded(NOW + 30, network__outage=self.OUT))  # still inside: held (I3)
        self.assertEqual(d['action'], 'wait')
        d = mac(unloaded(NOW + 120, **self.ENDED))
        self.assertEqual(
            (d['action'], d['cause'], d['phase']), ('reload', 'model_not_loaded', 'outage')
        )
        self.assertEqual(d['target'], [GEMMA])
        self.assertIn('outage.ended', d['reasons'])
        self.assertIn('phase.outage.open', d['reasons'])
        again = mac(unloaded(NOW + 150, **self.ENDED))  # the same would-act, repeated
        self.assertTrue(again['repeat'])
        self.assertEqual(gsp.decision_key(again), gsp.decision_key(d))

    def test_a_reload_in_the_outage_still_breaks_i3(self):
        mac = self.outage_then(Mac())
        d = mac.decisions[-1]
        forced = dict(d, action='reload', target=[GEMMA], cost=1.0,
                      verify={'by': NOW + 240, 'expect': 'warm'})  # fmt: skip
        self.assertIn('I3', gsp.check_invariants(mac.args, forced))

    def test_restarts_and_starts_still_wait_for_the_window(self):
        # A reload that can't go (the same load would be refused for memory, no file cache to
        # purge) leaves the restart rung, which the window holds.
        mac = self.outage_then(Mac())
        tight = dict(local__memoryFits=False, local__purgeCovers=False, **self.ENDED)
        d = mac(unloaded(NOW + 120, **tight))
        self.assertEqual(
            (d['action'], d['reasons'][0], d['phase']), ('wait', 'phase.outage.open', 'outage')
        )
        self.assertEqual(d['deadline'], self.END + gsp.OUTAGE_AFTER_SECONDS + 30)
        self.assertNotIn('outage.ended', d['reasons'])
        # The memory left behind by the trial ladder is the wait's: no rung, no told, no shadow.
        self.assertEqual(mac.mem['shadow'], [])
        self.assertEqual(mac.mem['told'], {})

    def test_no_not_eligible_notice_in_the_first_settlement_after_an_outage(self):
        mac = self.outage_then(Mac())
        mac(unloaded(NOW + 120, **self.ENDED))  # the reload (would-act) at end + 1 min
        due = NOW + 120 + gsp.OUTAGE_SETTLE_SECONDS
        for at in (NOW + 700, NOW + 1000, due - 1):
            with self.subTest(at=at):
                d = mac(not_eligible(at, **self.ENDED))
                self.assertEqual(
                    (d['action'], d['cause'], d['reasons'][:2], d['deadline']),
                    ('wait', 'not_eligible', ['ladder.await_verdict', 'outage.settling'], due),
                )
        d = mac(not_eligible(due, **self.ENDED))  # no base yet: now it is evidence
        self.assertEqual((d['action'], d['cause']), ('notify', 'not_eligible'))

    def test_the_settlement_hold_counts_from_the_end_and_ends_with_a_base_reward(self):
        late = NOW + 60 + 11 * MIN  # the window is over; nothing was done after the end
        d = step(not_eligible(late, **self.ENDED))[0]
        self.assertEqual(
            (d['action'], d['reasons'][1], d['deadline']),
            ('wait', 'outage.settling', self.END + gsp.OUTAGE_SETTLE_SECONDS),
        )
        # A base reward after the end: the verdict is current, the ladder goes on.
        d = step(not_eligible(late, verdict__lastBaseAt=self.END + 300, **self.ENDED))[0]
        self.assertEqual(d['action'], 'notify')
        # Without an outage that ended, nothing changes.
        self.assertEqual(step(not_eligible(late))[0]['action'], 'notify')
        # Routing evidence (busy peers) doesn't restart inside the hold either.
        busy = dict(verdict__peers={'busy': True, 'quietSeconds': 40 * MIN}, **self.ENDED)
        d = step(not_eligible(late, **busy))[0]
        self.assertEqual((d['action'], d['reasons'][1]), ('wait', 'outage.settling'))
        d = step(not_eligible(self.END + gsp.OUTAGE_SETTLE_SECONDS, **busy))[0]
        self.assertEqual((d['action'], d['cause']), ('restart', 'not_eligible'))


def switching(now=NOW, owner=None, **changes):
    """A `darkbloom switch` in progress (owner None: not BloomGauge's), nothing warm."""
    i = put(
        earning(now),
        local__modelSwitch='switching',
        local__warm=[],
        local__chainLink='model_not_loaded',
        verdict__code='unknown',
        verdict__reasons=['waiting'],
        controller__drain={'owner': owner},
    )
    return put(i, **changes)


class StuckSwitchTests(unittest.TestCase):
    """W4 (WP4-RESULTS.md, the stuck-switch field case; decided Oct 2): what matters is whether
    BloomGauge knows the switch's intended target. A switch BloomGauge started (the Manager's
    own, or a person's in-app pick in Manager or Manual mode, or a schedule's) stuck past its
    deadline (SWITCH_SECONDS) is restarted once at that deadline toward ITS target (the pick,
    never the home model), through the budget. A switch from outside the app (Terminal, no
    target BloomGauge knows) is told only. Never anything under Autopilot."""

    def run_switch(self, minutes, owner='bloomgauge', target=(QWEN,), **changes):
        drain = {'owner': owner, 'target': list(target) if target else None}
        mac = Mac()
        return mac, [
            mac(switching(NOW + m * MIN, controller__drain=drain, **changes)) for m in minutes
        ]

    def manual(self, scope='manual'):
        return dict(scope__scope=scope, scope__owner='you', scope__selection=[GEMMA],
                    toml__models=[GEMMA])  # fmt: skip

    def test_an_in_app_pick_under_the_manager_is_restarted_toward_the_pick_not_home(self):
        mac, (first, restart, again) = self.run_switch((0, 13.1, 14))
        self.assertEqual((first['action'], first['phase']), ('wait', 'switching'))
        self.assertEqual(
            (restart['action'], restart['cause'], restart['grounds']),
            ('restart', 'closed', 'closed_own'),
        )
        self.assertEqual(restart['target'], [QWEN])  # the pick in flight; home is gemma
        self.assertEqual(mac.args['desired']['restore'], [GEMMA])
        self.assertTrue(again['repeat'])
        d = mac(switching(NOW + 45 * MIN, controller__drain={'owner': 'bloomgauge',
                                                             'target': [QWEN]}))  # fmt: skip
        self.assertNotEqual(d['action'], 'restart')  # one restart per episode
        self.assertIn(['restart', 'ladder.cause_held'], d['blocked'])

    def test_a_pick_in_manual_mode_or_a_schedule_is_restarted_toward_it_too(self):
        for scope in ('manual', 'schedule'):
            with self.subTest(scope=scope):
                changes = self.manual(scope)
                _, (_, restart) = self.run_switch((0, 13.1), target=(GPT, QWEN), **changes)
                self.assertEqual((restart['action'], restart['target']), ('restart', [GPT, QWEN]))

    def test_your_on_after_a_switch_is_still_repaired(self):
        _, (_, restart) = self.run_switch((0, 13.1), owner='you')
        self.assertEqual((restart['action'], restart['target']), ('restart', [QWEN]))

    def test_a_switch_from_outside_the_app_is_told_never_restarted(self):
        for changes in ({}, self.manual()):
            with self.subTest(changes=changes):
                _, ds = self.run_switch((0, 13.1, 20, 30, 45, 90), owner=None, target=None,
                                        **changes)  # fmt: skip
                self.assertEqual((ds[1]['action'], ds[1]['cause']), ('notify', 'closed'))
                self.assertEqual(ds[1]['blocked'], [['restart', 'pre.not_own']])
                self.assertNotIn('restart', [d['action'] for d in ds])
                self.assertEqual(ds[-1]['reasons'][0], 'ladder.exhausted')

    def test_never_under_autopilot(self):
        for changes in (dict(local__autopilot=True),
                        dict(scope__scope='autopilot', scope__repairs=True)):  # fmt: skip
            with self.subTest(changes=changes):
                _, ds = self.run_switch((0, 13.1, 20, 30, 45), **changes)
                self.assertEqual({d['action'] for d in ds}, {'none'})

    def test_the_restart_budget_still_bounds_it(self):
        _, ds = self.run_switch((0, 13.1, 20), limits__hourLeft=0, limits__dayLeft=0)
        self.assertNotIn('restart', [d['action'] for d in ds])
        self.assertEqual(ds[-1]['reasons'][0], 'budget.day_cap')

    def test_a_restart_toward_another_target_or_of_an_outside_switch_breaks_i11(self):
        mac, ds = self.run_switch((0, 13.1))
        self.assertEqual(gsp.check_invariants(mac.args, ds[-1]), [])
        home = dict(ds[-1], target=[GEMMA], repeat=False)
        self.assertIn('I11', gsp.check_invariants(mac.args, home))
        mac, ds = self.run_switch((0, 13.1, 20), owner=None, target=None)
        forced = dict(ds[-1], action='restart', grounds='closed_own', cause='closed',
                      target=[GEMMA], cost=17.0,
                      verify={'by': NOW + 50 * MIN, 'expect': 'earning'})  # fmt: skip
        self.assertIn('I11', gsp.check_invariants(mac.args, forced))


class StaleLoadErrorTests(unittest.TestCase):
    """B21 (BK Main, Sep 30; live's fix is manager.loaded_since_error): Darkbloom started a new
    session at 00:02, refused a load of gemma for memory at 00:04:28, then gemma loaded and was
    ready from 00:05. daemon-state keeps that error until the next one, so each later idle unload
    read as the failed load. The runtime says whether the model was ready since the error
    (local.loadedSinceError); then the error is stale."""

    SESSION = NOW - 66 * MIN  # 00:02; now is the idle unload at 01:08
    ERROR = {'model': [GEMMA], 'at': NOW - 66 * MIN + 148, 'memory': True}  # 00:04:28

    def unload(self, since_error, **changes):
        return unloaded(
            NOW,
            local__startedAt=self.SESSION,
            local__loadError=self.ERROR,
            local__loadedSinceError=since_error,
            **changes,
        )

    def test_an_idle_unload_after_an_old_error_is_resting_when_you_chose_idle(self):
        rest = dict(toml__idleChosen=True)
        for since_error, state, action in ((True, 'resting', 'none'), (None, 'dark', 'reload')):
            with self.subTest(since_error=since_error):
                d = step(self.unload(since_error, **rest))[0]
                self.assertEqual((d['health'], d['action']), (state, action))

    def test_an_old_memory_refusal_is_an_unloaded_model_not_a_memory_wait(self):
        """Andrew's Mac (the manager keeps gemma warm): the unload is reloaded as the plan
        says, the memory wait that expired at 00:07:28 doesn't name a memory hog."""
        d, _, args = step(self.unload(True))
        self.assertIsNone(args['obs']['local']['loadError'])
        self.assertNotIn('loadedSinceError', args['obs']['local'])
        self.assertNotIn('memory_wait', args['phase']['expired'])
        found = (d['action'], d['cause'], d['health'])
        self.assertEqual(found, ('reload', 'model_not_loaded', 'dark'))
        # The file cache in the way, and the purge covers it: purge + reload.
        cache = dict(local__memoryFits=False, local__purgeCovers=True)
        d = step(self.unload(True, **cache))[0]
        self.assertEqual((d['action'], d['blocked']), ('purge_reload', [['reload', 'pre.memory']]))
        # Before B21 (the error read as this session's failed load): the memory wait's cause,
        # a notice naming a memory hog, though the model loaded fine after the refusal.
        tight = dict(local__memoryFits=False, local__purgeCovers=False)
        d, _, args = step(self.unload(None, **tight))
        self.assertIn('memory_wait', args['phase']['expired'])
        self.assertEqual((d['action'], d['cause']), ('notify', 'memory'))
        d = step(self.unload(True, **tight))[0]
        self.assertEqual(d['cause'], 'model_not_loaded')

    def test_a_new_error_after_the_ready_minute_still_counts(self):
        """The runtime says False once the error is newer than the model's last ready minute."""
        fresh = dict(self.ERROR, at=NOW - 30)
        d, _, args = step(put(self.unload(False), local__loadError=fresh))
        self.assertEqual(args['obs']['local']['loadError'], fresh)
        self.assertEqual((d['action'], d['reasons'][0]), ('wait', 'phase.memory_wait.open'))


# ---- the shadow counterfactual rule (§6) --------------------------------------------------------


def lost_at(now, **changes):
    """Sep 30 00:02-05:46: every visible link holds, Darkbloom pays no base reward (not eligible),
    Macs like this one are busy, and this session's test request brought no job."""
    base = {
        'verdict__code': 'not_eligible',
        'verdict__link': 'unknown',
        'verdict__missedEpochs': 3,
        'verdict__lastJobAt': NOW - 20 * MIN,
        'verdict__peers': {'busy': True, 'quietSeconds': now - NOW + 5 * MIN},
        'local__startedAt': NOW - 18 * MIN,
        'stall__sessionJobs': 0,
        'stall__lastProbeAt': NOW - 6 * MIN,
    }
    return put(earning(now), **{**base, **changes})


def hypothetical(action, cause, at, outcome):
    return {'action': action, 'cause': cause, 'at': at, 'outcome': outcome, 'hypothetical': True}


class ShadowTests(unittest.TestCase):
    """The shadow counterfactual rule (§6, Sep 30): G11 never acts, so each would-act counts as a
    hypothetical attempt, charged to G11's own episode and its own copy of the budget, judged
    from live's state when its verify window ends."""

    def test_a_would_act_repeats_inside_its_window_and_counts_as_a_hypothetical_attempt(self):
        mac = Mac()
        first = mac(closed(NOW))
        self.assertEqual((first['action'], first['repeat']), ('restart', False))
        taken = [(t['action'], t['cause'], t['at'], t['outcome'], t.get('hypothetical'))
                 for t in mac.mem['episode']['taken']]  # fmt: skip
        self.assertEqual(taken, [('restart', 'closed', NOW, None, True)])
        (attempt,) = mac.mem['shadow']
        self.assertEqual(
            (attempt['action'], attempt['at'], attempt['by'], attempt['rung'], attempt['outcome']),
            ('restart', NOW, NOW + 30 * MIN, 0, None),
        )
        again = mac(closed(NOW + 60))
        self.assertEqual(again, dict(first, repeat=True))
        self.assertEqual(gsp.decision_key(again), gsp.decision_key(first))
        self.assertEqual(len(mac.mem['episode']['taken']), 1)  # a repeat is no new attempt
        # Nobody restarted and the admission is still closed when the window ends: attempted,
        # didn't help. G11 goes on to the ladder's next rung, a notice, as after a real restart,
        # and never decides the restart again (one per episode).
        d = mac(closed(NOW + 30 * MIN))
        self.assertEqual(d['verified'], hypothetical('restart', 'closed', NOW, 'not_fixed'))
        self.assertEqual((d['action'], d['cause'], d['repeat']), ('notify', 'closed', False))
        self.assertIn(['restart', 'ladder.cause_held'], d['blocked'])
        self.assertEqual(mac.mem['shadow'][0]['outcome'], 'not_fixed')
        self.assertEqual(mac.mem['episode']['taken'][0]['outcome'], 'not_fixed')
        self.assertEqual(mac.mem['failed']['closed']['rung'], 0)
        later = [mac(closed(NOW + 31 * MIN + k * 10 * MIN))['action'] for k in range(10)]
        self.assertEqual(set(later), {'wait'})

    def test_a_would_act_that_didn_t_help_goes_on_to_the_next_rung(self):
        """model_not_loaded, nobody reloading: reload, purge + reload, restart (once the verdict
        confirms), then a notice; each one would-act, judged when its window ends."""
        mac = Mac()
        cache = dict(local__purgeCovers=True)
        fresh = []
        for t in range(int(NOW), int(NOW + 60 * MIN), 30):
            d = mac(unloaded(t, **cache))
            if d['action'] in gsp.ACTING and not d['repeat']:
                fresh.append((d['action'], t - NOW, (d['verified'] or {}).get('outcome')))
        self.assertEqual(
            fresh,
            [
                ('reload', 0, None),
                ('purge_reload', 4 * MIN, 'not_fixed'),
                ('restart', 20 * MIN, None),  # the dark link confirmed itself (20 minutes)
                ('notify', 50 * MIN, 'not_fixed'),
            ],
        )
        outcomes = [(t['action'], t['outcome']) for t in mac.mem['episode']['taken']]
        self.assertEqual(
            outcomes,
            [('reload', 'not_fixed'), ('purge_reload', 'not_fixed'), ('restart', 'not_fixed')],
        )

    def test_a_would_act_the_problem_goes_away_in_is_fixed(self):
        mac = Mac()
        mac(unloaded(NOW))
        d = mac(earning(NOW + 60))
        self.assertEqual(d['verified'], hypothetical('reload', 'model_not_loaded', NOW, 'fixed'))
        self.assertEqual(d['action'], 'none')

    def test_live_carrying_out_a_would_act_takes_its_place_with_its_real_outcome(self):
        """Live restarts 10 minutes into G11's would-restart's window: the same act (timing for
        the comparison). The hypothetical attempt leaves G11's budget copy (live's budget
        counts it) and its episode; live's restart is the rung taken, with G11's cause and
        live's real outcome."""
        mac = Mac()
        mac(closed(NOW))
        watchdog = [row('restart', NOW + 10 * MIN, who='manager.watchdog')]
        d = mac(closed(NOW + 10 * MIN + 5), watchdog)
        self.assertEqual((d['action'], d['phase']), ('wait', 'probation'))
        self.assertEqual(mac.mem['shadow'], [])
        self.assertIsNone(mac.mem['virtual'])
        taken = [(t['action'], t['cause'], t['who']) for t in mac.mem['episode']['taken']]
        self.assertEqual(taken, [('restart', 'closed', 'manager.watchdog')])
        recovered = put(
            earning(NOW + 20 * MIN),
            local__startedAt=NOW + 10 * MIN + 30,
            verdict__lastJobAt=NOW + 19 * MIN,
        )
        d = mac(recovered)
        self.assertEqual(
            d['verified'],
            {'action': 'restart', 'cause': 'closed', 'at': NOW + 10 * MIN, 'outcome': 'fixed'},
        )
        # After its window a live restart is live's own: the would-act stays attempted.
        mac = Mac()
        mac(closed(NOW))
        mac(closed(NOW + 30 * MIN))
        mac(closed(NOW + 35 * MIN), [row('restart', NOW + 35 * MIN - 5)])
        self.assertEqual([s['outcome'] for s in mac.mem['shadow']], ['not_fixed'])
        found = [(t['action'], bool(t.get('hypothetical'))) for t in mac.mem['episode']['taken']]
        self.assertEqual(found, [('restart', True), ('restart', False)])

    def test_live_acting_otherwise_ends_a_would_act_as_unknown(self):
        mac = Mac()
        mac(closed(NOW))
        d = mac(closed(NOW + 70), [row('probe', NOW + 60, who='stall.probe')])
        self.assertEqual(d['verified'], hypothetical('restart', 'closed', NOW, 'unknown'))
        self.assertEqual((d['action'], d['phase']), ('wait', 'probation'))
        # Still attempted: the episode's restart is spent and G11's budget copy charged.
        self.assertEqual(gsp.spent(mac.mem['episode'], 'closed', 'restart'), 'ladder.cause_held')
        self.assertEqual(gsp.shadow_limits({'hourLeft': 3, 'dayLeft': 6}, mac.mem, NOW + 70),
                         {'hourLeft': 2, 'dayLeft': 5})  # fmt: skip

    def test_g11_s_own_budget_copy_counts_its_would_acts_never_the_live_budget(self):
        limits = {'hourLeft': 3, 'dayLeft': 6, 'purgesLeft': 6, 'purgeAt': None, 'downPass': True}
        mem = gsp.normal_mem(
            {
                'shadow': [
                    {'action': 'start', 'at': NOW - 2 * HOUR, 'by': NOW - 2 * HOUR + 360},
                    {'action': 'restart', 'at': NOW - 10 * MIN, 'by': NOW + 20 * MIN},
                    {'action': 'start', 'at': NOW - 5 * MIN, 'by': NOW + 60, 'logOnly': True},
                    {'action': 'purge_reload', 'at': NOW - 30, 'by': NOW + 210},
                    {'action': 'probe', 'at': NOW - 60, 'by': NOW + 240},
                ]
            }
        )
        before = copy.deepcopy(limits)
        mine = gsp.shadow_limits(limits, mem, NOW)
        self.assertEqual(limits, before)  # a copy: the live caps are never changed
        self.assertEqual(
            mine,
            {'hourLeft': 2, 'dayLeft': 4, 'purgesLeft': 5, 'purgeAt': NOW + 30, 'downPass': True},
        )
        self.assertEqual(gsp.shadow_limits(limits, mem, NOW, skip=NOW - 10 * MIN)['hourLeft'], 3)
        self.assertIsNone(gsp.shadow_limits(None, mem, NOW))
        # An unloaded launch agent, one restart left this hour and no pass: G11's would-load
        # spends it in its own copy, so its retry waits for the hour while live's caps (the
        # plan's logged input) still say 1.
        def agent(t):
            return stopped(
                t, controller__unloadedSince=NOW - 200, limits__hourLeft=1, limits__downPass=False
            )

        mac = Mac()
        self.assertEqual(mac(agent(NOW))['action'], 'bootstrap')
        self.assertEqual(mac.args['limits']['hourLeft'], 1)
        d = mac(agent(NOW + 2 * MIN + 5))
        loaded = hypothetical('bootstrap', 'agent_unloaded', NOW, 'not_fixed')
        self.assertEqual(d['verified'], loaded)
        self.assertEqual((d['action'], d['cause']), ('notify', 'agent_unloaded'))
        d = mac(agent(NOW + 2 * MIN + 20))
        self.assertEqual((d['action'], d['reasons'][0]), ('wait', 'budget.hour_cap'))
        self.assertEqual(mac.args['limits']['hourLeft'], 1)
        self.assertEqual(mac(agent(NOW + HOUR + 60))['action'], 'bootstrap')

    def test_one_restart_per_episode_whatever_its_cause_then_one_notice(self):
        """BK Main, Sep 30: B22's peer restart and B23's lost-eligibility restart share one
        episode, one restart a night and then a notice. G11's would-restart for the lost
        eligibility didn't help (30 minutes); the model unloads later that night and a purge +
        reload doesn't load it either: no restart for the unloaded model (the episode's is
        spent) and no second notice (the night's came after its restart)."""
        mac = Mac()
        d = mac(lost_at(NOW))
        self.assertEqual((d['action'], d['cause']), ('restart', 'not_eligible'))
        d = mac(lost_at(NOW + 30 * MIN))
        self.assertEqual((d['action'], d['cause']), ('notify', 'not_eligible'))

        def unloaded_too(t):
            return lost_at(
                t,
                verdict__link='model_not_loaded',
                local__warm=[],
                local__chainLink='model_not_loaded',
                local__mlxActiveGB=5e-06,
                local__memoryFits=False,
                local__purgeCovers=True,
            )

        d = mac(unloaded_too(NOW + 40 * MIN))
        self.assertEqual((d['action'], d['cause']), ('purge_reload', 'model_not_loaded'))
        d = mac(unloaded_too(NOW + 44 * MIN))
        self.assertEqual(d['verified']['outcome'], 'not_fixed')
        self.assertEqual((d['action'], d['reasons'][0]), ('wait', 'ladder.exhausted'))
        self.assertEqual(
            d['blocked'],
            [
                ['reload', 'pre.memory'],
                ['purge_reload', 'ladder.failed'],
                ['restart', 'ladder.cause_held'],
                ['notify', 'ladder.told'],
            ],
        )
        # A stall suspected in the same episode is only told once confirmed, never restarted.
        self.assertEqual(gsp.spent(mac.mem['episode'], 'stall', 'restart'), 'ladder.cause_held')
        # Live's reload loads the model: purge + reload may run again at the next unload.
        mac(unloaded_too(NOW + 50 * MIN), [row('reload', NOW + 50 * MIN - 5, who='manager.idle')])
        mac(lost_at(NOW + 51 * MIN))
        d = mac(unloaded_too(NOW + 70 * MIN))
        self.assertEqual((d['action'], d['cause']), ('purge_reload', 'model_not_loaded'))

    def test_a_would_act_stops_repeating_when_it_is_no_longer_allowed(self):
        mac = Mac()
        mac(closed(NOW))
        pilot = closed(NOW + 60, scope__scope='autopilot', scope__owner='autopilot')
        self.assertEqual(mac(pilot)['action'], 'none')
        mac = Mac()
        mac(closed(NOW))
        d = mac(closed(NOW + 60, network__outage={'since': NOW + 30, 'scope': 'network'}))
        self.assertEqual((d['action'], d['repeat']), ('wait', False))
        mac = Mac()
        mac(closed(NOW))
        self.assertEqual(mac(earning(NOW + 60))['action'], 'none')

    def test_live_s_action_becomes_the_rung_taken_with_its_real_outcome(self):
        mac = Mac()
        mac(closed(NOW))
        d = mac(closed(NOW + 30), [row('restart', NOW + 20, who='manager.watchdog')])
        self.assertEqual(
            (d['action'], d['phase'], d['deadline']), ('wait', 'probation', NOW + 20 + 120)
        )
        taken = mac.mem['episode']['taken']
        self.assertEqual([(t['action'], t['cause']) for t in taken], [('restart', 'closed')])
        recovered = put(
            earning(NOW + 10 * MIN), local__startedAt=NOW + 60, verdict__lastJobAt=NOW + 9 * MIN
        )
        d = mac(recovered)
        self.assertEqual((d['action'], d['verified']['outcome']), ('none', 'fixed'))

    def test_one_restart_per_cause_per_episode_even_when_it_worked(self):
        mac = Mac()
        mac(closed(NOW), [row('restart', NOW - 5)])
        mac(put(earning(NOW + 5 * MIN), local__startedAt=NOW, verdict__lastJobAt=NOW + 4 * MIN))
        d = mac(closed(NOW + 7 * MIN, local__startedAt=NOW))
        self.assertEqual((d['action'], d['cause']), ('notify', 'closed'))
        self.assertIn(['restart', 'ladder.cause_held'], d['blocked'])
        # After 10 minutes of earning the episode ends; a closed admission more than 2 h after
        # that may restart again, one sooner rejoins the episode (same cause, WP3).
        for later, action in ((30 * MIN, 'notify'), (2 * HOUR + 11 * MIN, 'restart')):
            with self.subTest(later=later):
                mac = Mac()
                mac(closed(NOW), [row('restart', NOW - 5)])
                for k in range(1, 5):
                    mac(
                        put(
                            earning(NOW + k * 5 * MIN),
                            local__startedAt=NOW,
                            verdict__lastJobAt=NOW + k * 5 * MIN - 30,
                        ),
                    )
                self.assertIsNone(mac.mem['episode'])
                self.assertEqual(mac.mem['ended']['end'], NOW + 5 * MIN)
                d = mac(closed(NOW + later, local__startedAt=NOW))
                self.assertEqual(d['action'], action)

    def test_a_lock_out_that_outlasts_its_restart_gets_no_second_one(self):
        """WP3: after a stall restart the new session reads ready and idle, which ends the
        episode after 10 minutes; the lock-out then comes back. The same cause within 2 h of
        the end counts as one episode: no second test request or restart (they were spent),
        one notice, then a wait. Another cause, or the stall more than 2 h later, starts
        afresh."""
        quiet = NOW - 12 * MIN

        def stall(at, since=quiet, **changes):
            minutes = (at - since) / MIN
            return base_only(
                at, minutes=minutes, verdict__since=since, verdict__lastJobAt=since, **changes
            )

        def idle(at, started):
            return put(
                base_only(at, minutes=2, verdict__since=at - 2 * MIN),
                local__startedAt=started,
                stall__lastProbeAt=NOW + 20,
                stall__sessionJobs=1,
                stall__dueJobs=0.2,
            )

        def run(back):
            mac = Mac()
            mac(stall(NOW))
            probed = dict(stall__lastProbeAt=NOW + 20)
            mac(stall(NOW + 30), [row('probe', NOW + 20, who='stall.probe')])
            mac(stall(NOW + 330, **probed))
            d = mac(stall(NOW + 8 * MIN, **probed))
            self.assertEqual(d['action'], 'restart')
            restarted = NOW + 9 * MIN
            mac(
                stall(NOW + 8 * MIN + 15, **probed),
                [row('restart', NOW + 8 * MIN + 10, who='stall.restart')],
            )
            at = restarted + 60
            while at < restarted + 40 * MIN:  # ready and idle: the episode ends
                d = mac(idle(at, restarted))
                self.assertEqual(d['health'], 'ready_idle')
                at += 60
            self.assertIsNone(mac.mem['episode'])
            self.assertIsNotNone(mac.mem['ended'])
            again = at + back
            decisions = [
                mac(stall(t, since=again, local__startedAt=restarted, **probed))
                for t in range(int(again), int(again + 40 * MIN), 60)
            ]
            return mac, [d['action'] for d in decisions], decisions

        mac, actions, decisions = run(10 * MIN)
        self.assertNotIn('restart', actions)
        self.assertNotIn('probe', actions)
        self.assertEqual(actions.count('notify'), 1)
        told = decisions[actions.index('notify')]
        self.assertIn(['restart', 'ladder.cause_held'], told['blocked'])
        self.assertEqual(
            [t['action'] for t in mac.mem['episode']['taken']], ['probe', 'restart']
        )
        # More than 2 h after the problem cleared: a new episode, from the ladder's first rung.
        mac, actions, _ = run(2 * HOUR)
        self.assertEqual(actions[0], 'none')  # quiet, not yet a stall
        self.assertEqual(next(a for a in actions if a != 'none'), 'probe')
        taken = mac.mem['episode']['taken']  # only G11's own would-probe, a hypothetical rung
        self.assertEqual([(t['action'], t.get('hypothetical')) for t in taken], [('probe', True)])

    def test_your_own_action_ends_the_episode_the_manager_s_moves_are_excluded(self):
        mac = Mac()
        mac(closed(NOW), [row('restart', NOW - 5)])
        mac(
            closed(NOW + 60),
            [row('switch', NOW + 50, target=[GPT], who='manager.excursion', kind='voluntary')],
        )
        self.assertIsNone(mac.mem['probation'])
        self.assertEqual(len(mac.mem['episode']['taken']), 1)
        mac(closed(NOW + 120), [row('start', NOW + 110, who='optimizer.manual', kind='manual')])
        ep = mac.mem['episode']
        real = [t for t in ep['taken'] if not t.get('hypothetical')]
        self.assertEqual((ep['since'], real), (NOW + 120, []))

    def test_a_notice_live_sent_counts_as_told(self):
        mac = Mac()
        mac(
            closed(NOW, owner='stop'),
            [row('notify', NOW - 10, cause='closed', target=None, who='manager.stuck')],
        )
        d = mac(closed(NOW + 5 * MIN, owner='stop'))
        self.assertEqual((d['action'], d['reasons'][0]), ('wait', 'ladder.exhausted'))
        self.assertIn(['notify', 'ladder.told'], d['blocked'])

    def test_an_actuator_executing_g11_s_own_decisions_makes_them_real(self):
        """WP3's sim: the actuator reports what it executed through `live` (who shadow.<action>,
        the decision's cause), so G11's own actions become rungs and one restart per cause holds."""
        mac = Mac()
        d = mac(closed(NOW))
        self.assertEqual(d['action'], 'restart')
        executed = row('restart', NOW, cause=d['cause'], target=d['target'], who='shadow.restart')
        d = mac(closed(NOW + 60), [executed])
        self.assertEqual((d['action'], d['phase']), ('wait', 'probation'))
        d = mac(closed(NOW + 3 * MIN))
        self.assertEqual(d['verified']['outcome'], 'not_fixed')
        self.assertEqual((d['action'], d['cause']), ('notify', 'closed'))


# ---- the track record (§5) and replay ------------------------------------------------------------


class TrackRecordTests(unittest.TestCase):
    def test_priors_plus_thirty_days_of_outcomes(self):
        self.assertEqual(gsp.estimate({}, 'model_not_loaded', 'reload'), round(8 / 9, 3))
        self.assertEqual(gsp.estimate({}, 'runtime', 'restart'), round(43 / 44, 3))
        self.assertEqual(gsp.estimate({}, 'coordinator_offline', 'restart'), 0.5)
        attempts = [
            {'cause': 'stall', 'action': 'restart', 'at': NOW - 3600, 'outcome': 'fixed'},
            {'cause': 'stall', 'action': 'restart', 'at': NOW - 7200, 'outcome': 'worse'},
            {'cause': 'stall', 'action': 'restart', 'at': NOW - 9000, 'outcome': 'unknown'},
            {'cause': 'stall', 'action': 'restart', 'at': NOW - 31 * 86400, 'outcome': 'fixed'},
            {'cause': 'stall', 'action': 'restart', 'at': NOW - 2 * 86400, 'outcome': 'not_fixed'},
            {'cause': 'stall', 'action': 'probe', 'at': NOW - 60, 'outcome': 'bogus'},
        ]
        record = gsp.track_record(attempts, NOW)
        self.assertEqual(
            record,
            {'stall|restart': {'n': 4, 'fixed': 1, 'failed24h': 2, 'lastFailAt': NOW - 7200}},
        )
        self.assertEqual(gsp.estimate(record, 'stall', 'restart'), round(3 / 8, 3))
        self.assertTrue(gsp.failed_twice(record, 'stall', 'restart'))

    def test_the_costs_and_benefits(self):
        o = gsp.observe(earning())
        self.assertEqual(gsp.cost_of('restart', o), 17.4)
        self.assertEqual(gsp.cost_of('restart', put(gsp.observe(earning()), history={})), 12.4)
        self.assertEqual(gsp.cost_of('reload', o), 1.0)
        self.assertEqual(gsp.benefit('stall', {'state': 'stall_suspected'}, NOW, NOW), (14, None))
        self.assertEqual(gsp.benefit('stall', {'state': 'stall_confirmed'}, NOW, NOW), (60, None))
        self.assertEqual(gsp.benefit('trust', {}, NOW, NOW + 60), (10, NOW + 16 * MIN))
        self.assertEqual(gsp.benefit('closed', {}, NOW, NOW), (120, None))


class ReplayTests(unittest.TestCase):
    def rows(self):
        mac, rows = Mac(), []
        steps = (unloaded(NOW), unloaded(NOW + 60), closed(NOW + 120), stopped(NOW + 700, seen=600))
        for inputs in steps:
            decision = mac(inputs)
            rows.append({'inputs': json.dumps(mac.args), 'decision': json.dumps(decision)})
        return rows

    def test_every_logged_row_replays(self):
        self.assertEqual(gsp.replay(self.rows()), [])
        step_row = {
            'step': json.dumps(unloaded()),
            'mem': None,
            'decision': gsp.step(unloaded())[0],
        }
        self.assertEqual(gsp.replay([step_row]), [])

    def test_a_changed_row_is_caught(self):
        rows = self.rows()
        changed = json.loads(rows[2]['decision'])
        changed['action'] = 'none'
        rows[2]['decision'] = changed
        bad = gsp.replay(rows)
        self.assertEqual([b[0] for b in bad], [2])
        self.assertEqual(bad[0][2]['action'], 'restart')


# ---- the §9 invariants over seeded random observations ----------------------------------------


LINKS = [
    'provider_offline',
    'drained',
    'coordinator_offline',
    'trust',
    'model_not_loaded',
    'memory_pressure',
    'thermal',
    'unknown',
]


def options(now):
    """What a random observation may change: stale, missing and odd values included."""
    hold = {'model': [GEMMA], 'source': 'history'}
    return {
        'scope__at': [now - 5, now - 30, now - 200, None],
        'update__check': [None, {'at': now - 17 * MIN, 'open': True}, {'at': now - 2 * HOUR}],
        'update__wave': [
            None,
            {'readAt': now - 10, 'updateAt': now - HOUR, 'affected': True},
            {'readAt': now - 600, 'updateAt': now - HOUR, 'affected': True},
            {'readAt': now - 10, 'updateAt': now - HOUR, 'affected': False},
        ],
        'scope__scope': ['manager', 'manual', 'schedule', 'autopilot', 'stopped', 'x'],
        'scope__owner': ['manager', 'optimizer', 'you', 'schedule', 'autopilot'],
        'scope__selection': [None, [GEMMA], [GPT], [GPT, QWEN]],
        'scope__enabled': [True, False],
        'scope__repairs': [True, False],
        'scope__stuck': [True, False],
        'scope__schedule': [None, {'until': now + 3600}],
        'controller__pending': [
            None,
            {'kind': 'manager-restore', 'at': now - 10},
            {'kind': 'keep-loaded'},
        ],
        'controller__requestedModel': [None, GPT],
        'controller__watchManual': [False, True],
        'controller__observedSince': [now - 60, now - 3600, now - 86400],
        'controller__lastCommand': [
            None,
            {'at': now - 60, 'target': [GEMMA]},
            {'at': now - 600, 'target': [GEMMA], 'heldAt': now - 300},
            {'at': now - 30000, 'heldAt': now - 3000},
            {'at': now - 1500, 'gaveUp': True},
        ],
        'controller__drain': [
            None,
            {'since': now - 60, 'closedAt': now - 10, 'owner': 'bloomgauge'},
            {'since': now - 900, 'closedAt': now - 200, 'owner': 'stop'},
            {'since': now - 400, 'owner': 'you'},
            {'since': now - 400},
        ],
        'controller__unloadedSince': [None, now - 30, now - 200, now - 900],
        'controller__bootstrapAt': [None, now - 30, now - 400],
        'controller__disabled': [None, False, True],
        'controller__plist': [True, False],
        'controller__manager': [
            {'hold': hold},
            {},
            {'lastGood': [GEMMA]},
            {'hold': hold, 'excursion': {'target': [QWEN]}},
            {'hold': {'model': [GPT, QWEN]}, 'pairFallback': {'pair': [GPT, QWEN], 'solo': [QWEN]}},
            {'hold': hold, 'switchPending': 'retry'},
            {'hold': {'model': [GEMMA], 'source': 'manual'}},
        ],
        'verdict__at': [now - 10, now - 60, now - 400],
        'verdict__code': list(gsp.VERDICT_CODES),
        'verdict__minutes': [0, 5, 12, 25, 60, 200],
        'verdict__since': [now - 300, now - 1500, now - 7200],
        'verdict__link': [None] + LINKS,
        'verdict__lastBaseAt': [None, now - 200, now - 2000],
        'verdict__lastJobAt': [None, now - 30, now - 1500, now - 9000],
        'verdict__demand': [{'present': True, 'held': True}, {'present': False, 'held': False}, {}],
        'verdict__peers': [{'busy': True, 'quietSeconds': 1500}, {'busy': False}, {}],
        'verdict__onBattery': [False, True],
        'verdict__accountShared': [False, True],
        'verdict__reasons': [
            [],
            ['waiting'],
            ['credits_stale'],
            ['no_account'],
            ['switching'],
            ['darkbloom_updating'],
            ['network_outage'],
            ['no_paid_jobs', 'demand_held'],
        ],
        'local__readAt': [now - 1, now - 40],
        'local__running': [True, False],
        'local__seenAt': [now - 2, now - 30, now - 300, now - 3000],
        'local__startedAt': [now - 60, now - 400, now - 1200, now - 7200],
        'local__connection': ['online', 'connecting', 'untrusted'],
        'local__authorized': [True, False, None],
        'local__lifecycle': ['serving', 'draining', 'drained', 'timedOut', 'verifying'],
        'local__modelSwitch': ['serving', 'switching', 'draining', 'failed'],
        'local__models': [[GEMMA], [QWEN], [], [GPT, QWEN]],
        'local__warm': [[GEMMA], [], [QWEN]],
        'local__preloadPending': [False, True],
        'local__loadTransition': [False, True],
        'local__loadError': [
            None,
            {'model': [GEMMA], 'at': now - 30, 'memory': True},
            {'model': [GEMMA], 'at': now - 300, 'memory': False},
            {'model': [GEMMA], 'at': now - 9000, 'memory': True},
        ],
        'local__mlxActiveGB': [5e-06, 0.2, 3.0, 14.0],
        'local__autopilot': [False, True],
        'local__admissionClosed': [False, True],
        'local__drainedIdle': [False, True],
        'local__busy': [None, 'loading', 'draining'],
        'local__chainLink': ['unknown'] + LINKS,
        'local__endpointUsable': [True, False, None],
        'local__memoryFits': [True, False, None],
        'local__purgeCovers': [None, True, False],
        'host__readingsAt': [now - 1, now - 60],
        'host__awake': [True, False],
        'host__onBattery': [False, True],
        'network__outage': [
            None,
            {'since': now - 300, 'scope': 'network'},
            {'since': now - 60, 'scope': 'model'},
        ],
        'network__ended': [
            None,
            {'end': now - 120, 'scope': 'model'},
            {'end': now - 20 * 60, 'scope': 'network'},  # W3: the window over, the settlement not
        ],
        'network__jitter': [0, 60],
        'network__runtimeVerified': [True, False, None],
        'update': [{}, {'versionAt': now - 120}, {'watchdogAt': now - 400}, {'exitedAt': now - 60}],
        'stall__dueJobs': [None, 1.0, 5.0],
        'stall__sessionJobs': [0, 7, 900],
        'stall__sessionWarmSeconds': [300, 700, 1500, 20000],
        'stall__demandPresent': [True, False],
        'stall__demandPressure': [0.7, 0.05, None],
        'stall__probeReady': [True, False],
        'stall__lastProbeAt': [None, now - 120, now - 400],
        'stall__jobAfterProbe': [None, True, False],
        'limits': [None, {'hourLeft': 3, 'dayLeft': 6, 'downPass': True, 'purgeAllowed': True}],
        'limits__hourLeft': [0, 1, 3],
        'limits__dayLeft': [0, 2, 6],
        'limits__retryAt': [None, now + 300, now - 10],
        'limits__quarantine': [False, True],
        'limits__downPass': [True, False],
        'limits__purgeAllowed': [True, False],
        'limits__purgeAt': [None, now + 30],
        'limits__purgesLeft': [0, 6],
        'toml__models': [[GEMMA], [GPT, QWEN], [GEMMA, GPT, QWEN], None],
        'toml__idleChosen': [False, True],
        'keepLoaded__on': [False, True],
        'keepLoaded__appliedAt': [None, now - 3600],
        'history__restartMinutes': [None, 5.0, 15.0, 40.0],
    }


def file_cache(now=NOW, **changes):
    """The model unloaded and the file cache is in the way of loading it again."""
    return unloaded(now, local__memoryFits=False, local__purgeCovers=True, **changes)


SCENARIOS = (
    earning, unloaded, closed, stopped, base_only, never_served, new_session, file_cache,
    not_eligible, switching,
)  # fmt: skip


def random_inputs(rng, now, scenario=None):
    """A random observation: one of the scenarios with a few fields changed at random (stale,
    missing and contradictory readings included), and a random track record."""
    inputs = (scenario or rng.choice(SCENARIOS))(now)
    choices = options(now)
    for path in rng.sample(sorted(choices), rng.randint(0, 6)):
        put(inputs, **{path: copy.deepcopy(rng.choice(choices[path]))})
    inputs['attempts'] = [
        {
            'cause': rng.choice(sorted(gsp.LADDERS)),
            'action': rng.choice(gsp.REPAIRS),
            'at': now - rng.randint(0, 40 * 86400),
            'outcome': rng.choice(gsp.OUTCOMES),
        }
        for _ in range(rng.randint(0, 6))
    ]
    return inputs


def random_live(rng, now, last):
    """What live did since the last step: nothing mostly; a repair, a notice, your action or a
    voluntary move now and then; or (as WP3's actuator) G11's own last decision, executed."""
    roll = rng.random()
    own = last and last['action'] in gsp.REPAIRS and not last['repeat'] and not last['logOnly']
    if roll < 0.25 and own:
        who = 'shadow.' + last['action']
        return [row(last['action'], now - 5, cause=last['cause'], target=last['target'], who=who)]
    if roll < 0.35:
        action = rng.choice(gsp.LIVE_ACTIONS)
        kind = rng.choice(['recovery', 'recovery', 'recovery', 'voluntary', 'manual'])
        cause = rng.choice([None, 'closed', 'stall', 'model_not_loaded'])
        who = rng.choice(
            ['manager.watchdog', 'manager.idle', 'stall.restart', 'guardian.keep-loaded', 'x']
        )
        return [row(action, now - rng.randint(1, 14), cause=cause, who=who, kind=kind)]
    return []


RESTART_WHY = {'closed_own', 'stall_confirmed', 'deadline', 'liveness'}
DEADLINED = set(gsp.PHASES) - {'asleep', 'resting', 'outage'}


class InvariantTests(unittest.TestCase):
    """§9 I1-I11 on 1,000 seeded random observations (three steps each, so memory varies), and
    on random sequences where live acts, you act and an actuator executes G11's own decisions."""

    def check(self, args, decision, where):
        bad = gsp.check_invariants(args, decision)
        self.assertEqual(
            bad, [], (where, decision, args['health'], args['phase'], args['desired']['reasons'])
        )
        desired, phase = args['desired'], args['phase']
        action = decision['action']
        # Never restarts inside your stop or Pause, Darkbloom's schedule, or Autopilot.
        if action in gsp.MODEL_COMMANDS:
            self.assertIs(desired['run'], True, where)
            self.assertFalse(desired['autopilot'], where)
            self.assertTrue(desired['keepWarm'], where)
        if action == 'restart':
            self.assertIn(decision['grounds'], RESTART_WHY, where)
        # Deadlines are always set for in-between states.
        if phase['name'] in DEADLINED:
            self.assertIsNotNone(phase['deadline'], where)
        if phase['name'] == 'outage' and phase['deadline'] is None:
            self.assertIsNotNone(args['obs']['network'].get('outage'), where)
        waiting = action == 'wait' and decision['reasons'][0].startswith('phase.')
        if waiting and decision['phase'] in DEADLINED:
            self.assertIsNotNone(decision['deadline'], where)
        # Deterministic, and a JSON round trip changes nothing (I9).
        self.assertEqual(json.loads(json.dumps(decision)), decision, where)
        self.assertEqual(gsp.plan(**json.loads(json.dumps(args)))[0], decision, where)

    def test_a_thousand_random_observations(self):
        counts = {}
        for seed in range(1000):
            rng = random.Random(seed)
            mem = None
            for k in range(3):
                inputs = random_inputs(rng, NOW + 60 * k)
                inputs['live'] = random_live(rng, inputs['now'], None)
                decision, mem2, args = gsp.step(copy.deepcopy(inputs), copy.deepcopy(mem))
                again, mem3, _ = gsp.step(copy.deepcopy(inputs), copy.deepcopy(mem))
                self.assertEqual((again, mem3), (decision, mem2), seed)
                self.check(args, decision, (seed, k))
                counts[decision['action']] = counts.get(decision['action'], 0) + 1
                mem = mem2
        # The observations reach every kind of decision.
        self.assertEqual(sorted(counts), sorted(gsp.ACTIONS))

    def test_random_sequences_keep_one_restart_per_cause_per_episode(self):
        for seed in range(150):
            rng = random.Random(10_000 + seed)
            mem, last = None, None
            scenario = rng.choice(SCENARIOS[1:])
            for k in range(40):
                now = NOW + 60 * k
                inputs = random_inputs(rng, now, scenario) if rng.random() < 0.3 else scenario(now)
                inputs['live'] = random_live(rng, now, last)
                decision, mem, args = gsp.step(inputs, mem)
                self.check(args, decision, (seed, k))
                ep = mem.get('episode') or {}
                restarts = {}
                for t in ep.get('taken') or []:
                    if t['action'] == 'restart' and (t.get('who') or '').startswith('shadow.'):
                        restarts[t['cause']] = restarts.get(t['cause'], 0) + 1
                self.assertTrue(all(n <= 1 for n in restarts.values()), (seed, k, ep))
                self.assertLessEqual(sum(restarts.values()), 1, (seed, k, ep))  # per episode
                last = decision



# G11's own plan arguments at Oct 1 23:16:03 on Andrew's Mac (guardian_shadow row 98, the step
# before live's test request at 23:16:14): joined Autopilot (shadow) 23:03, Darkbloom restarted
# 23:03:32, one 25 µUSD / 26-token job at 23:10:34, then nothing until work flowed from 23:16:47.
NIGHT_NOW = 1790914563.853548
NIGHT_STARTED = 1790913812.329174
NIGHT_JOB = 1790914234.63654
NIGHT_OBS = json.loads("""{"controller": {"observedSince": 1790913693.083019}, "history":
{"loadP90Seconds": 119.0966579914093, "restartMinutes": 4}, "host": {"awake": true, "onBattery":
false}, "local": {"admissionClosed": false, "authorized": true, "autopilot": true, "chainLink":
"unknown", "connection": "online", "drainedIdle": false, "lifecycle": "serving", "loadTransition":
false, "memoryFits": true, "mlxActiveGB": 14.759452079422772, "modelSwitch": "serving", "models":
["gemma-4-26b-qat-4bit"], "preloadPending": false, "purgeCovers": false, "running": true, "seenAt":
1790914562.391629, "startedAt": 1790913812.329174, "warm": ["gemma-4-26b-qat-4bit"]}, "network":
{"jitter": 263.8612279477209, "runtimeVerified": true}, "now": 1790914563.853548, "stale": [],
"stall": {"lastProbeAt": 1790907313.76141, "model": ["gemma-4-26b-qat-4bit"], "probeReady": true,
"sessionJobs": 1, "sessionWarmSeconds": 735.5797078609467}, "update": {"hold": {"at":
1790906918.6164389, "until": 1790907518.6164389}, "holdKnown": true, "versionAt":
1790906918.6164389, "wave": {"affected": false, "readAt": 1790914563.853548, "updateAt":
1790906918.6164389}}, "verdict": {"accountShared": false, "at": 1790914536.491924, "code":
"earning", "demand": {}, "lastBaseAt": 1790914233.385221, "lastJobAt": 1790914234.63654,
"minutes": 5, "onBattery": false, "peers": {}, "reasons": [], "since": 1790914200}}""")
NIGHT_LIMITS = {'dayLeft': 6, 'downPass': True, 'hourLeft': 3, 'purgeAllowed': True,
                'purgesLeft': 6, 'quarantine': False}  # fmt: skip
NIGHT_RECORD = {
    'stall|probe': {'failed24h': 1, 'fixed': 3, 'lastFailAt': 1790856421.877024, 'n': 4},
    'unknown|restart': {'failed24h': 0, 'fixed': 1, 'lastFailAt': None, 'n': 1},
}
NIGHT_PHASE = {'darkSince': None, 'deadline': None, 'expired': [], 'name': None, 'open': False,
               'since': None, 'stuckDue': None}  # fmt: skip
NIGHT_DESIRED = {
    'run': True, 'scope': 'autopilot', 'owner': 'autopilot', 'selection': None, 'restore': None,
    'current': ['gemma-4-26b-qat-4bit'], 'keepWarm': False, 'modelCommands': False,
    'repairs': True, 'autopilot': True, 'legacy': False, 'stuck': False, 'hold': None,
    'resting': False, 'defer': None, 'reasons': ['desire.autopilot'],
    'keepLoaded': {'on': True, 'idleMinutes': 0, 'applied': True, 'userChoseIdle': False,
                   'restartPending': False},
    'quiet': {'on': False, 'now': False, 'endsAt': None},
}  # fmt: skip
LONE = {'count': 1, 'lastAt': NIGHT_JOB, 'microUsd': 25, 'tokens': 26}


class LoneJobTests(unittest.TestCase):
    """AUTOPILOT-READINESS.md: in a session's first 20 min, one small paid job is not earning for
    G11's health (G3's verdict is unchanged), so G11 plans the test request live sent at 23:16."""

    def night(self, credits=LONE, policy='ordinary', at=NIGHT_NOW, **stall):
        obs = copy.deepcopy(NIGHT_OBS)
        obs['now'] = at
        # What G11 now gathers for a young session: its credits, and the model's demand
        # (stall_inputs reads it for a never-served session and for a lone job).
        obs['stall'].update(sessionCredits=credits, demandPresent=True, demandPressure=0.4, **stall)
        desired = copy.deepcopy(NIGHT_DESIRED)
        if policy is not None:
            desired.update(autopilotPolicy=policy, autopilotProbe=policy in ('ordinary', 'owns'))
        health = gsp.assess(desired, obs, at)
        args = {
            'desired': desired, 'obs': obs, 'health': health, 'phase': copy.deepcopy(NIGHT_PHASE),
            'mem': gsp.normal_mem({'probedAt': 1790907313.76141}), 'limits': dict(NIGHT_LIMITS),
            'record': copy.deepcopy(NIGHT_RECORD), 'now': at,
        }  # fmt: skip
        decision, _ = gsp.plan(**args)
        self.assertEqual(gsp.check_invariants(args, decision), [], decision)
        return health, decision

    def test_the_logged_step_replays_as_it_was(self):
        # The row's own arguments (no session credits, no policy): earning, nothing planned.
        health, decision = self.night(credits=None, policy=None)
        self.assertEqual(health['state'], 'earning')
        self.assertEqual(decision['action'], 'none')
        self.assertIn('desire.autopilot', decision['reasons'])

    def test_23_16_g11_now_plans_the_probe_live_sent(self):
        health, decision = self.night()
        self.assertEqual((health['state'], health['sub']), ('stall_suspected', 'session'))
        self.assertEqual(decision['action'], 'probe', decision)
        self.assertEqual(decision['cause'], 'stall')
        self.assertEqual(decision['target'], ['gemma-4-26b-qat-4bit'])

    def test_real_work_after_the_restart_is_earning(self):
        for credits in (
            {'count': 6, 'lastAt': NIGHT_JOB, 'microUsd': 418, 'tokens': 1420},  # work flowing
            {'count': 1, 'lastAt': NIGHT_JOB, 'microUsd': 176, 'tokens': 32},  # one real job
            {'count': 1, 'lastAt': NIGHT_JOB, 'microUsd': 25, 'tokens': 188},  # a long answer
        ):
            with self.subTest(credits=credits):
                health, decision = self.night(credits=credits, sessionJobs=credits['count'])
                self.assertEqual(health['state'], 'earning')
                self.assertEqual(decision['action'], 'none')

    def test_only_in_the_session_s_first_20_minutes(self):
        late = NIGHT_STARTED + gsp.LONE_JOB_SESSION_SECONDS + 1
        obs_at = {'seenAt': late - 1}
        NIGHT_OBS['local'].update(obs_at)
        try:
            health, decision = self.night(at=late)
        finally:
            NIGHT_OBS['local']['seenAt'] = 1790914562.391629
        self.assertNotEqual(health['state'], 'stall_suspected')
        self.assertEqual(decision['action'], 'none')

    def test_a_shared_account_keeps_g3_s_word(self):
        NIGHT_OBS['verdict']['accountShared'] = True
        try:
            health, _ = self.night()
        finally:
            NIGHT_OBS['verdict']['accountShared'] = False
        self.assertEqual(health['state'], 'earning')

    def test_paused_or_settling_autopilot_plans_no_probe(self):
        for policy in ('frozen', 'settling'):
            with self.subTest(policy=policy):
                health, decision = self.night(policy=policy)
                self.assertEqual(health['state'], 'stall_suspected')
                self.assertEqual(decision['action'], 'none')

    def test_active_keeps_the_30_minute_cap(self):
        recent = NIGHT_NOW - 20 * 60
        _, decision = self.night(policy='owns', lastProbeAt=recent)
        self.assertNotEqual(decision['action'], 'probe')
        self.assertIn(['probe', 'pre.recent'], decision['blocked'])
        _, decision = self.night(policy='owns', lastProbeAt=NIGHT_NOW - 31 * 60)
        self.assertEqual(decision['action'], 'probe')
        # Shadow keeps the ladder's own 10-minute gap.
        _, decision = self.night(policy='ordinary', lastProbeAt=recent)
        self.assertEqual(decision['action'], 'probe')

    def test_off_phase_counts_it_the_same_way(self):
        # Not enrolled, Keep this Mac earning in Manual: the ordinary ladder probes too.
        obs = copy.deepcopy(NIGHT_OBS)
        obs['local']['autopilot'] = False
        obs['stall'].update(sessionCredits=LONE, demandPresent=True, demandPressure=0.4)
        desired = {**copy.deepcopy(NIGHT_DESIRED), 'scope': 'manual', 'owner': 'manual',
                   'autopilot': False, 'keepWarm': True, 'modelCommands': True,
                   'selection': ['gemma-4-26b-qat-4bit'], 'restore': ['gemma-4-26b-qat-4bit'],
                   'reasons': []}  # fmt: skip
        health = gsp.assess(desired, obs, NIGHT_NOW)
        self.assertEqual(health['state'], 'stall_suspected')
        args = {
            'desired': desired, 'obs': obs, 'health': health, 'phase': copy.deepcopy(NIGHT_PHASE),
            'mem': gsp.normal_mem({}), 'limits': dict(NIGHT_LIMITS),
            'record': copy.deepcopy(NIGHT_RECORD), 'now': NIGHT_NOW,
        }  # fmt: skip
        decision, _ = gsp.plan(**args)
        self.assertEqual(decision['action'], 'probe', decision)
        self.assertEqual(gsp.check_invariants(args, decision), [])

    def test_desire_carries_the_policy_from_g1(self):
        inputs = copy.deepcopy(gsp.EXAMPLE_INPUTS)
        inputs['scope'].update(scope='autopilot', owner='autopilot', autopilot=True,
                               repairs=True, autopilotPolicy='ordinary')  # fmt: skip
        desired = gsp.desire(inputs)
        found = (desired['autopilotPolicy'], desired['autopilotProbe'])
        self.assertEqual(found, ('ordinary', True))
        inputs['scope'].update(autopilotPolicy='frozen')
        self.assertFalse(gsp.desire(inputs)['autopilotProbe'])
        inputs['scope'].update(autopilotPolicy='owns', repairs=False)
        self.assertFalse(gsp.desire(inputs)['autopilotProbe'])



# ---- serving now: a long request holds G11 as it holds live (BK Guardian, Oct 2) ----------------

BENB_START = NOW  # 8:35: benb's request begins (the last paid job finished then)


def serving(at, hold='busy', since=BENB_START, voluntary=None):
    """The runtime's `serving` reading: serving_now.check()'s codes, read a second before."""
    return {'readAt': at - 1, 'hold': hold, 'voluntary': voluntary or hold, 'since': since,
            'basis': 'exact'}  # fmt: skip


def benb(at, reading=True, **changes):
    """benb's M6 32 GB on Darkbloom 0.9.14 (#bloomgauge, Oct 2): one long request (13.7K of 33.2K
    tokens at 8:57) since BENB_START, so no paid job and, to the stall rules, silence; the old
    ladder's local test request failed against the busy engine at 8:57 ('warmup-transport') and
    its restart at 9:07 killed the request. reading: the runtime's serving_now reading."""
    i = base_only(at, minutes=(at - BENB_START) / MIN, verdict__since=BENB_START,
                  verdict__lastJobAt=BENB_START, local__version='0.9.14',
                  local__inferenceActive=True)  # fmt: skip
    if at >= BENB_START + 22 * MIN:
        put(i, stall__lastProbeAt=BENB_START + 22 * MIN)  # 8:57, failed: no job after it
    if reading:
        put(i, serving=serving(at) if reading is True else reading)
    return put(i, **changes)


class ServingNowTests(unittest.TestCase):
    """serving_now.py (the 1.36.68 hotfix): live holds every automatic restart, reload, start and
    test request while Darkbloom works on a request with progress, until serving_now's 90-min
    cap. G11 reads the same reading (`serving`) and holds the same acts (gate.busy, I12), so a
    long request is no disagreement row."""

    def test_the_codes_are_serving_now_s(self):
        import serving_now

        codes = (serving_now.HOLD_CODE, serving_now.CAP_CODE)
        self.assertEqual((gsp.BUSY_HOLD, gsp.BUSY_CAP), codes)
        self.assertEqual(gsp.VOLUNTARY_ACTIONS, ())  # G11 plans repairs only (live's 'recovery')

    def test_without_the_reading_g11_would_probe_then_restart_into_benb_s_request(self):
        mac = Mac()
        d = mac(benb(BENB_START + 12 * MIN, reading=False))
        self.assertEqual((d['action'], d['cause']), ('probe', 'stall'))
        times = range(int(BENB_START + 13 * MIN), int(BENB_START + 40 * MIN), 60)
        acts = [mac(benb(at, reading=False))['action'] for at in times]
        self.assertIn('restart', acts)

    def test_benb_g11_holds_through_the_request_and_agrees_with_live(self):
        mac = Mac()  # checks every invariant (I12 included) at every step
        for at in range(int(BENB_START + 12 * MIN), int(BENB_START + 55 * MIN), 15):
            d = mac(benb(at))
            self.assertEqual((d['action'], d['reasons'][0]), ('wait', 'gate.busy'), at)
            self.assertIsNone(d['verify'])
        self.assertTrue(all(d['action'] == 'wait' for d in mac.decisions))
        self.assertEqual(mac.mem['shadow'], [])  # no would-act at all: nothing to compare
        # 9:30: the request finishes and is paid; the Mac earns; nothing to do.
        done = BENB_START + 55 * MIN
        d = mac(put(earning(done), verdict__lastJobAt=done, serving=None))
        self.assertEqual(d['action'], 'none')

    def test_the_cap_lets_go_and_g11_repairs_as_live_does(self):
        mac = Mac()
        for at in (BENB_START + 30 * MIN, BENB_START + 89 * MIN):
            self.assertEqual(mac(benb(at))['reasons'][0], 'gate.busy')
        at = BENB_START + 90 * MIN
        d = mac(benb(at, reading=serving(at, hold='busy-cap')))
        self.assertIn(d['action'], ('probe', 'restart'))
        self.assertNotIn('gate.busy', d['reasons'])

    def test_a_stale_or_missing_reading_or_none_in_flight_holds_nothing(self):
        at = BENB_START + 12 * MIN
        for reading in (dict(serving(at), readAt=at - 31), {'readAt': at, 'hold': None}, {}, None):
            with self.subTest(reading=reading):
                i = benb(at, reading=False)
                if reading is not None:
                    i['serving'] = reading
                self.assertEqual(step(i)[0]['action'], 'probe')

    def test_a_restart_or_test_request_into_the_request_breaks_i12(self):
        mac = Mac()
        at = BENB_START + 32 * MIN  # 9:07, the old ladder's restart
        d = mac(benb(at))
        self.assertEqual(gsp.check_invariants(mac.args, d), [])
        for action in ('restart', 'probe', 'reload', 'start'):
            forced = dict(d, action=action, grounds='stall_confirmed', ev=1.0, cost=17.0,
                          verify={'by': at + 600, 'expect': 'job'})  # fmt: skip
            self.assertIn('I12', gsp.check_invariants(mac.args, forced), action)

    def test_beta_57_a_stuck_request_lets_g11_s_probe_go_as_live_s_and_holds_the_rest(self):
        """Live's ladder sends its test request through a request with no progress for 10 min
        (no paid job for 10 min, Macs like this one busy); the runtime says so (serving.probe
        'stuck'). G11 probes too, so the two agree, and its restart still waits (gate.busy)."""
        stuck = dict(serving(NOW), probe=gsp.BUSY_STUCK)
        obs = {'serving': stuck}
        self.assertIsNone(gsp.busy_held('probe', obs, NOW))
        for action in ('restart', 'start', 'reload', 'purge_reload', 'notify'):
            self.assertEqual(gsp.busy_held(action, obs, NOW), 'gate.busy', action)
        # Stale, or at the cap: as before.
        self.assertIsNone(gsp.busy_held('probe', {'serving': dict(stuck, hold='busy-cap')}, NOW))
        self.assertEqual(
            gsp.busy_held('probe', {'serving': dict(stuck, probe=None)}, NOW), 'gate.busy'
        )
        mac = Mac()  # every invariant (I12 included) at every step
        at = BENB_START + 12 * MIN
        d = mac(benb(at, reading=dict(serving(at), probe=gsp.BUSY_STUCK)))
        self.assertEqual((d['action'], d['cause']), ('probe', 'stall'))
        for at in range(int(BENB_START + 13 * MIN), int(BENB_START + 44 * MIN), 15):
            d = mac(benb(at, reading=dict(serving(at), probe=gsp.BUSY_STUCK)))
            self.assertNotIn(d['action'], ('restart', 'reload', 'start'), at)
            if d['action'] == 'wait' and d.get('rung', 0) > 1:
                self.assertIn('gate.busy', d['reasons'])
        self.assertTrue(any('gate.busy' in d['reasons'] for d in mac.decisions[1:]))
        fresh = [d for d in mac.decisions if d['action'] == 'probe' and not d.get('repeat')]
        self.assertEqual(len(fresh), 1)  # one would-act probe: live's first is compared to it
        self.assertEqual([x.get('action') for x in mac.mem['shadow']], ['probe'])

    def test_no_notice_while_the_request_runs(self):
        # The ladder's last rung is a notice; while Darkbloom works it waits (live's ladder
        # sends no hold notice either), then goes once the request is over.
        obs = {'serving': serving(NOW)}
        self.assertEqual(gsp.busy_held('notify', obs, NOW), 'gate.busy')
        self.assertIsNone(gsp.busy_held('none', obs, NOW))
        self.assertIsNone(gsp.busy_held('notify', {'serving': serving(NOW, hold='busy-cap')}, NOW))

    def test_the_voluntary_code_is_read_only_for_a_voluntary_act(self):
        obs = {'serving': serving(NOW, voluntary=None)}
        obs['serving']['voluntary'] = None  # a short request: live's voluntary moves still go
        self.assertEqual(gsp.busy_held('restart', obs, NOW), 'gate.busy')
        try:
            gsp.VOLUNTARY_ACTIONS = ('restart',)
            self.assertIsNone(gsp.busy_held('restart', obs, NOW))
        finally:
            gsp.VOLUNTARY_ACTIONS = ()


class OutageOutranksWaveTests(unittest.TestCase):
    """WILT-CROSSCHECK §5.4: a coordinator restart near an update is the network's. When an
    outage and B30's update wave both hold a repair, G11's decision names the outage."""

    def test_the_outage_is_named(self):
        at = NOW + 20 * MIN
        i = base_only(at, minutes=32, network__outage={'since': at - 60, 'scope': 'network'},
                      update__wave={'readAt': at - 10, 'updateAt': at - 25 * MIN,
                                    'affected': True})  # fmt: skip
        desired, obs = gsp.desire(i), gsp.observe(i)
        for action in ('restart', 'reload', 'probe'):
            self.assertEqual(gsp.gate(action, desired, obs, at), 'gate.outage', action)
        # A start isn't held by an outage (Review A2), so the wave still holds it.
        self.assertEqual(gsp.gate('start', desired, obs, at), 'gate.update_wave')
        put(i, network__outage=None)
        obs = gsp.observe(i)
        self.assertEqual(gsp.gate('restart', desired, obs, at), 'gate.update_wave')


if __name__ == '__main__':
    unittest.main()
