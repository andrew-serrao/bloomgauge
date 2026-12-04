"""Bug matrix (Sep 28 2026): the manager against a fake Darkbloom 0.9.10 on field setups.

Every provider command, file and wait is simulated by fake_darkbloom (a temporary HOME, a
virtual clock); BloomGauge's Optimizer, manager, model controls and On/Off run unchanged.
Setups come from the field reports (1, 2 or 3+ enabled models, endpoint off or on, an
auto-select launch, an older config path, idle policies, a stopped or drained provider,
launch-agent variables, a runtime-gated model, 48/128/192 GB). Each runs the journey a user
takes: open BloomGauge -> set up pre-warming -> Manager on -> pin -> release the pin ->
Off -> Manager on again, with a Darkbloom restart and an update. The invariants:

- no failure loop: the same refusal or failure again after the action it asked for;
- the manager holds a working model within HOLD_SECONDS wherever the setup allows it;
- every blocked state shows a specific, actionable message (never a generic retry);
- no restart storm (at most STARTS_PER_HOUR `darkbloom start`s an hour on its own);
- a setting the user chose (launch-agent flags and variables, provider.toml values other
  than enabled_models) is never changed by BloomGauge's commands.

Set BLOOM_MATRIX=full for every setup combination (slower); the default runs the
representative subset below. Regression tests for the bugs found follow the matrix.

Every Mac runs with Guardian's restart budget attached, as the app runs (BK Main, Sep 29; the
fake's `restart_budget`, skipped where the private module is absent). BLOOM_MATRIX_BUDGET=off
runs the matrix without it.
"""

import itertools
import json
import os
import unittest

import manager
import optimizer
from fake_darkbloom import AP_SECTION, BIG, GEMMA, GPT, QWEN, QWEN38, autopilot_mac, parse_toml, user_mac
from optimizer_store import device_id
from test_darkbloom_setup import Harness as SetupHarness
from serving_health import label

HOLD_SECONDS = 20 * 60
STARTS_PER_HOUR = 4
FALSE_FAILURE_SECONDS = 120
GENERIC = (
    'Set up Darkbloom on this Mac, then refresh its status.',
    'Waiting for a fresh provider status. Refresh before turning On.',
    'Provider status could not be verified. Refresh.',
    'Refresh the provider state before selecting a model.',
    'Waiting for fresh readings for the current provider session.',
    'On timed out while waiting for verified readiness. The saved plan is kept; review the status and try again.',
    'The request could not be verified. Automatic switching stays Manual; review the status and try again.',
    'Could not evaluate the Manager. Keeping the current model and retrying.',
    'The provider stopped or changed before the restore.',
)
DEFAULTS = {'--port': '8000', '--bind': '127.0.0.1'}
JOURNEY_KEYS = ('pin', 'setup_model', 'verify', 'plan')
DAY = 86400
BUDGET = os.environ.get('BLOOM_MATRIX_BUDGET', 'on') != 'off'


def saved_plan(mac, kind):
    """BloomGauge's saved optimizer settings from an earlier version, before it opens."""
    from history import History
    from optimizer_store import device_id

    now = mac.clock.now
    device = device_id({'attestation_public_key': mac.darkbloom.key})
    plans = {
        # The seven-day test (1.36.4x) finished: the Optimizer went back to Manual.
        'week-finished': dict(mode='observe', startedAt=now - 10 * DAY, endsAt=now - 3 * DAY),
        # The user chose Manual halfway through the seven-day test.
        'week-paused': dict(mode='observe', startedAt=now - 3 * DAY, endsAt=now + 4 * DAY),
    }
    history = History(mac.home / 'history.sqlite3')
    history.cache(
        'optimizer-settings',
        {
            'models': [GEMMA, QWEN],
            'blockHours': 2,
            'lastSwitchAt': now - 3 * DAY,
            'originalModel': GEMMA,
            'expectedModel': GEMMA,
            'account': 'acct',
            'device': device,
            'demandPolicyRevision': 2,
            'demandPolicy': {'minRunMinutes': 30},
            **plans[kind],
        },
    )
    history.close()


def launch_flags(settings):
    """Launch-agent flags as the user set them, with Darkbloom's defaults filled in."""
    flags, i = {}, 0
    args = settings['flags']
    while i < len(args):
        flag = args[i]
        if i + 1 < len(args) and not args[i + 1].startswith('--'):
            flags[flag] = args[i + 1]
            i += 2
        else:
            flags[flag] = True
            i += 1
    if '--local-endpoint' in flags:
        for key, value in DEFAULTS.items():
            flags.setdefault(key, value)
    return flags


class Journey:
    """One setup through the user's journey, with what the invariants need."""

    update_to = '0.9.11'  # the Darkbloom update the journey ends with

    def __init__(self, test, spec):
        self.test = test
        self.spec = spec
        self.mac = user_mac(**{k: v for k, v in spec.items() if k not in JOURNEY_KEYS})
        self.mac.restart_budget = BUDGET  # as the collector attaches it
        test.addCleanup(self.mac.stop)
        self.notes = []  # (step, refusal or failure text)
        self.steps = []
        self.user_starts = set()

    def step(self, name, result=None):
        self.steps.append((name, self.mac.clock.now, result))
        if result:
            self.notes.append((name, result))

    def user(self, name, action):
        before = len(self.mac.darkbloom.starts)
        result = action()
        self.user_starts.update(range(before, len(self.mac.darkbloom.starts)))
        self.step(name, result)
        return result

    def settle(self, seconds, hold=False):
        mac = self.mac
        count = len(mac.darkbloom.starts)
        mac.run(seconds, until=mac.holding if hold else None)
        # A start that the user's action queued (the switch runs on a later tick) is theirs.
        if self.steps and self.steps[-1][0] in ('setup', 'pin', 'on', 'on-again', 'start'):
            self.user_starts.update(range(count, len(mac.darkbloom.starts)))
        return mac.holding()

    def run(self):
        mac = self.mac
        spec = self.spec
        self.before = mac.settings()
        if spec.get('plan'):
            saved_plan(mac, spec['plan'])
        mac.launch()
        self.settle(120)
        current = mac.raw().get('advertised_models') or []
        if spec.get('plan'):
            # The On card asks to review the plan's settings: save them as the UI does.
            self.user('on', mac.ui_on)
            self.user('review-plan', mac.ui_save_plan)
            self.settle(60)
        if spec.get('endpoint') is False or len(current) > 2 or spec.get('initial') == 'drained':
            # Set up pre-warming (or pick one model) in the model controls.
            target = spec.get('setup_model') or (current[0] if len(current) == 1 else GEMMA)
            self.user('setup', lambda: mac.ui_select(target))
            self.settle(900)
        self.user('on', mac.ui_on)
        self.held_at = mac.clock.now if self.settle(HOLD_SECONDS, hold=True) else None
        self.settle(900)
        self.holding_before_pin = mac.holding()
        serving = mac.raw().get('advertised_models') or []
        pin = spec.get('pin') or (QWEN if serving != [QWEN] else GEMMA)
        self.user('pin', lambda: mac.ui_select(pin, verify=spec.get('verify', False)))
        self.settle(1200)
        self.pinned = (mac.raw().get('advertised_models') == [pin], mac.holding())
        self.user('release', mac.ui_release_pin)
        self.settle(1200)
        self.user('off', mac.ui_off)
        self.settle(300)
        self.user('on-again', mac.ui_on)
        self.again = self.settle(HOLD_SECONDS, hold=True)
        mac.darkbloom.restart()
        self.step('darkbloom-restart')
        self.after_restart = self.settle(1200) or self.settle(600, hold=True)
        mac.darkbloom.restart(version=self.update_to)
        self.step('darkbloom-update')
        self.after_update = self.settle(1200) or self.settle(600, hold=True)
        self.after = mac.settings()
        return self

    # ---- invariants ------------------------------------------------------------------

    def check(self, expect_hold=True):
        t = self.test
        mac = self.mac
        t.assertEqual(mac.errors, [], 'the app loops raised')
        if expect_hold:
            t.assertIsNotNone(self.held_at, 'Manager on never held a working model')
            t.assertTrue(self.holding_before_pin, 'the manager stopped holding a working model')
            t.assertEqual(self.pinned, (True, True), 'the pin did not become the held model')
            t.assertTrue(self.again, 'Manager on again never held a working model')
            t.assertTrue(self.after_restart, 'no working model after a Darkbloom restart')
            t.assertTrue(self.after_update, 'no working model after a Darkbloom update')
        self.check_messages()
        self.check_false_failures()
        self.check_loops()
        self.check_storms()
        self.check_settings()

    def check_messages(self):
        mac = self.mac
        for _, kind, (mode, _, detail) in [e for e in mac.log if e[1] == 'status']:
            if mode == 'demand':
                self.test.assertNotIn(
                    'Automatic switching is paused', detail or '', 'says paused while on'
                )
        shown = [text for _, text in self.notes] + [
            e[3] for e in mac.events(('failed', 'manager-notice'))
        ]
        shown += [detail for _, kind, detail in mac.log if kind == 'status' for detail in [detail[2]]]
        for text in shown:
            for generic in GENERIC:
                self.test.assertNotIn(generic, text or '', 'a generic message: %r' % text)
            self.test.assertNotIn('@combo:', text or '', 'a raw selection key: %r' % text)

    def check_false_failures(self):
        """A switch or restore reported failed while its model was loaded and trusted within
        FALSE_FAILURE_SECONDS: the user is told something broke that didn't."""
        for at, _, model, detail in self.mac.events(('failed',)):
            served = [
                t for t, models in self.mac.trace
                if model in models and at - 5 <= t <= at + FALSE_FAILURE_SECONDS
            ]
            self.test.assertEqual(served, [], 'a false failure: %r' % detail)

    def check_loops(self):
        """The same refusal for the same kind of action twice means the action it asked for
        could not help; the same failure event twice without a success in between is a loop."""
        seen = {}
        for step, text in self.notes:
            kind = 'on' if step.startswith('on') else step
            self.test.assertNotEqual(seen.get(kind), text, 'repeated refusal: %r' % text)
            seen[kind] = text
        last = None
        for _, kind, _, detail in self.mac.events(('failed', 'switched', 'recovered')):
            if kind == 'failed':
                self.test.assertNotEqual(last, detail, 'repeated failure: %r' % detail)
                last = detail
            else:
                last = None

    def check_storms(self):
        starts = [at for i, (at, _) in enumerate(self.mac.darkbloom.starts) if i not in self.user_starts]
        for at in starts:
            window = [x for x in starts if at <= x < at + 3600]
            self.test.assertLessEqual(len(window), STARTS_PER_HOUR, 'restart storm')

    def check_settings(self):
        before, after = self.before, self.after
        flags = launch_flags(before)
        if any(step == 'setup' and not result for step, _, result in self.steps):
            flags.setdefault('--local-endpoint', True)
            for key, value in DEFAULTS.items():
                flags.setdefault(key, value)
        flags.pop('--idle-timeout', None)  # Darkbloom moves it into provider.toml
        self.test.assertEqual(launch_flags(after), flags, 'launch-agent flags changed')
        self.test.assertEqual(after['env'], before['env'], 'launch-agent variables changed')
        for path, table in before['config'].items():
            self.test.assertEqual(after['config'].get(path), table, 'provider.toml changed')


class QuietJourney(Journey):
    """Manager on, then no network work for three hours: Darkbloom unloads idle models."""

    def run(self):
        mac = self.mac
        self.before = mac.settings()
        mac.launch()
        self.settle(120)
        if self.spec.get('endpoint') is False:
            self.user('setup', lambda: mac.ui_select(self.spec['models'][0]))
            self.settle(900)
        self.user('on', mac.ui_on)
        self.held_at = mac.clock.now if self.settle(HOLD_SECONDS, hold=True) else None
        mac.darkbloom.traffic_seconds = None
        self.step('quiet')
        self.empty = 0
        for _ in range(36):
            self.settle(300)
            if not mac.holding():
                self.empty += 300
        self.after = mac.settings()
        return self

    def check(self, expect_hold=True):
        t = self.test
        t.assertEqual(self.mac.errors, [], 'the app loops raised')
        t.assertIsNotNone(self.held_at, 'Manager on never held a working model')
        if expect_hold:
            # One 5-min reading may fall on a reload; the Mac must not sit empty.
            t.assertLessEqual(self.empty, 600, 'the Mac sat empty after an idle unload')
        self.check_messages()
        self.check_false_failures()
        self.check_loops()
        self.check_storms()
        self.check_settings()


# ---- the matrix ------------------------------------------------------------------------

MODELS = {'one': [GEMMA], 'pair': [GPT, QWEN], 'three': [GEMMA, QWEN, GPT]}
HARDWARE = {
    48: dict(memory_gb=48, chip='Apple M5 Pro', caps=('apple_m5', 'mlx_nax')),
    128: dict(memory_gb=128, chip='Apple M1 Ultra', caps=()),
    192: dict(memory_gb=192, chip='Apple M3 Ultra', caps=()),
}
SETUPS = {
    'andrew': dict(models=[GEMMA], preload=[GEMMA]),
    'endpoint-off': dict(models=[GEMMA], endpoint=False),
    'pair': dict(models=[GPT, QWEN], pin=GEMMA, **HARDWARE[128]),
    'three-models': dict(models=[GEMMA, QWEN, GPT]),
    'three-enabled-one-launch': dict(models=[GEMMA, QWEN, GPT], plist_models=[GEMMA], endpoint=False),
    'jason': dict(
        models=[GEMMA, QWEN38], plist_models=[GEMMA], endpoint=False, **HARDWARE[128],
        downloaded=(GEMMA, QWEN, GPT, QWEN38),
    ),
    'auto-select': dict(models=[GEMMA], auto=True),
    'app-support-config': dict(models=[GEMMA], config='Library/Application Support/darkbloom/provider.toml'),
    'eigeninference-config': dict(models=[GEMMA], config='.config/eigeninference/provider.toml'),
    'explicit-config': dict(models=[GEMMA], explicit_config=True),
    'idle-30': dict(models=[GEMMA], idle=30),
    'idle-0': dict(models=[GEMMA], idle=0),
    'legacy-idle-flag': dict(models=[GEMMA], idle=0, extra_args=['--idle-timeout', '30']),
    'stopped': dict(models=[GEMMA], initial='stopped'),
    'drained': dict(models=[GEMMA], initial='drained'),
    'mlx-cache-variable': dict(models=[GEMMA], env={'DARKBLOOM_MLX_CACHE_LIMIT_GB': '12'}),
    'memory-reserve': dict(models=[GEMMA], reserve=8),
    'runtime-gated-home': dict(models=[QWEN38], pin=GEMMA),
    'm1-ultra-128': dict(models=[GEMMA], **HARDWARE[128]),
    'm3-ultra-192': dict(models=[GEMMA], **HARDWARE[192]),
    # Sep 30: an M1-M4 Mac whose SMC temperature keys the helper didn't read (null CPU and
    # GPU temperatures); macOS's thermal state guards heat.
    'no-temperature-sensors': dict(models=[GEMMA], temperatures=False, **HARDWARE[128]),
    'endpoint-without-port': dict(models=[GEMMA], endpoint_args=['--local-endpoint']),
    'rotating-device-key': dict(models=[GEMMA], rotating_key=True),
    'app-attest-slow': dict(models=[GEMMA], trust_delay=420),
    'app-attest-slow-rotating-key': dict(models=[GEMMA], trust_delay=420, rotating_key=True),
    'm3-pro-36': dict(models=[GEMMA], memory_gb=36, chip='Apple M3 Pro', caps=(), pin=GPT),
    'm3-ultra-192-big-pin': dict(
        models=[GEMMA], pin=BIG, downloaded=(GEMMA, QWEN, GPT, BIG), **HARDWARE[192]
    ),
    'week-test-finished': dict(models=[GEMMA], plan='week-finished'),
    'week-test-paused': dict(models=[GEMMA], plan='week-paused'),
}
# Serving through App Attest without MDM (self_signed + app_attest authorization).
ATTEST_ONLY = {
    'attest-gemma': dict(models=[GEMMA], attest_only=True),
    'attest-qwen': dict(models=[QWEN], attest_only=True),
    'attest-stopped': dict(models=[GEMMA], initial='stopped', attest_only=True),
    'attest-drained': dict(models=[GEMMA], initial='drained', attest_only=True),
    'attest-pair-128': dict(models=[GPT, QWEN], attest_only=True, **HARDWARE[128]),
    'attest-no-endpoint': dict(models=[GEMMA], endpoint=False, attest_only=True),
    'attest-slow': dict(models=[GEMMA], trust_delay=420, attest_only=True),
}
SETUPS.update(ATTEST_ONLY)
QUIET = {
    'quiet-default-idle': dict(models=[GEMMA]),
    'quiet-idle-0': dict(models=[GEMMA], idle=0),
    'quiet-idle-30': dict(models=[GEMMA], idle=30),
    'quiet-endpoint-off': dict(models=[GEMMA], endpoint=False),
    'quiet-pair': dict(models=[GPT, QWEN], **HARDWARE[128]),
    # Sep 28 21:20-22:10 on Andrew's Mac: the idle unload left gemma's weights in file cache,
    # Darkbloom refused the reload for memory, and the restore never tried the purge.
    'quiet-unload-cache': dict(models=[GEMMA], unload_cache=True, purge=True),
    # Sep 30 01:08-05:04 (B21): after each idle unload Darkbloom's load error for gemma was a
    # memory refusal; the manager waited out the watchdog's window (~14 min dark) every time.
    'quiet-unload-refused': dict(models=[GEMMA], unload_cache=True, purge=True, reload_after_unload=True),
    # Sep 29 06:42: after the idle unload Darkbloom reported 0.000005 GB of MLX memory; the
    # manager read it as a load in progress, skipped the reload and waited 2 watchdog windows.
    'quiet-unload-residual': dict(models=[GEMMA], unload_residual_gb=0.000005),
}
# Setups where the manager can't hold a model on its own (and why the journey still runs).
# The gpt-oss + qwen pair on 48 GB: Darkbloom's own load gate (ModelLoadAdmission: weights +
# activation floor + 1 GB KV within free memory minus the load reserve, max(4 GB, 10%)) has
# no room for it once macOS uses its share, so BloomGauge's pair budget refusing the start is
# right (it keeps 1 GB more KV). The fake used to skip the reserve and served it (Sep 28).
PAIR_48 = 'Darkbloom itself refuses the gpt-oss + qwen pair on 48 GB'
NO_HOLD = {
    'quiet-idle-30': 'the user chose to unload after 30 idle minutes',
    'full-pair-ep-48-None-stopped': PAIR_48,
    'full-pair-ep-48-30-stopped': PAIR_48,
}
# Setups that still break an invariant: the bug, until its fix lands (expected failures).
KNOWN = {
}


def full_matrix():
    for (count, models), endpoint, memory, idle, initial in itertools.product(
        MODELS.items(), (True, False), HARDWARE, (None, 30), ('running', 'stopped', 'drained')
    ):
        name = 'full-%s-%s-%d-%s-%s' % (count, 'ep' if endpoint else 'noep', memory, idle, initial)
        yield name, dict(models=models, endpoint=endpoint, idle=idle, initial=initial, **HARDWARE[memory])


class MatrixTests(unittest.TestCase):
    maxDiff = None


# Setups whose pick is the restart this journey follows: it rewrites the launch agent (the legacy
# idle flag moves into provider.toml). Since 1.65 a pick goes by `darkbloom switch`, which leaves
# the launch agent alone (test_manual_live_switch.py), so these keep the start path pinned.
START_PICKS = {'legacy-idle-flag'}


def add(name, spec, journey=Journey):
    def test(self):
        if name in START_PICKS:
            saved = optimizer.LIVE_SWITCH
            optimizer.LIVE_SWITCH = False
            self.addCleanup(setattr, optimizer, 'LIVE_SWITCH', saved)
        journey(self, spec).run().check(expect_hold=name not in NO_HOLD)

    test.__name__ = 'test_' + name.replace('-', '_')
    test.__doc__ = 'Journey on the %s setup.' % name
    if name in KNOWN:
        test = unittest.expectedFailure(test)
    setattr(MatrixTests, test.__name__, test)


for name, spec in SETUPS.items():
    add(name, spec)
for name, spec in QUIET.items():
    add(name, spec, QuietJourney)
if os.environ.get('BLOOM_MATRIX') == 'full':
    for name, spec in full_matrix():
        add(name, spec)


# ---- regressions for the bugs the matrix found ------------------------------------------


class StartPicks:
    """Regressions about what a pick's restart does: a new provider session (a new device key, the
    network's clearance and challenges), the launch agent it rewrites, the variables it keeps.
    Since 1.65 a pick on Darkbloom 0.9.10+ goes by `darkbloom switch` (same session, launch agent
    untouched; test_manual_live_switch.py), so these pin the start, which older providers and a
    live switch turned off still use."""

    def setUp(self):
        super().setUp()
        saved = optimizer.LIVE_SWITCH
        optimizer.LIVE_SWITCH = False
        self.addCleanup(setattr, optimizer, 'LIVE_SWITCH', saved)


class Regression(unittest.TestCase):
    def mac(self, **spec):
        plan = spec.pop('plan', None)
        mac = user_mac(**spec)
        mac.restart_budget = BUDGET  # as the collector attaches it
        self.addCleanup(mac.stop)
        if plan:
            saved_plan(mac, plan)
        mac.launch()
        mac.run(120)
        return mac

    def card(self, mac):
        return mac.control_view()['automatic']



class StoppedProviderOnTests(Regression):
    """On with Darkbloom stopped starts its saved model. 0.9.10 then preloads that model before
    it registers, writing daemon-state only every 30 s; the provider controls read a state older
    than 15 s as "unknown", so On failed with "The provider is not running after Start" while
    the model was loading."""

    def test_on_starts_a_stopped_provider_and_holds_its_model(self):
        mac = self.mac(initial='stopped')
        self.assertIn('Turning On starts its saved model', self.card(mac)['detail'])
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        self.assertEqual(len(mac.darkbloom.starts), 1)
        details = [d[2] for _, kind, d in mac.log if kind == 'status']
        self.assertFalse(any('not running after Start' in d for d in details), details)

    def test_a_preloading_provider_counts_as_running(self):
        mac = self.mac(initial='stopped', load_scale=3)  # a 105-s preload
        self.assertIsNone(mac.ui_on())
        for _ in range(300):
            raw = mac.raw()
            if raw.get('startup_preload_pending_models') and mac.clock.now - raw['written_at'] > 16:
                break
            mac.run(1, step=1)
        else:
            self.fail('no preload reading older than 16 s')
        self.assertEqual(mac.app.provider_control.inspect()['status'], 'running')
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        self.assertNotIn('blocker', self.card(mac))



def drain_stuck(mac):
    """BloomGauge's own `darkbloom start` killed after its drain (or its drain ended with nothing
    restarting it): the provider runs, serves nothing, and its launch agent is still disabled.
    Only BloomGauge's own drain is repaired (Review A1; a stop of yours stays stopped)."""
    mac.app.note_command('start', mac.darkbloom.proc.models[0])
    proc = mac.darkbloom.proc
    proc.lifecycle = {'outcome': 'drained', 'remaining': 0}
    proc.warm = {}
    mac.darkbloom.disabled = True


class DrainedProviderTests(Regression):
    """A drain fences off launchd recovery (`launchctl disable`) until the start that follows
    it re-enables the service. When nothing followed, Darkbloom kept running, drained and
    serving nothing, and the manager's restore refused every minute because the launch agent
    was disabled ("The provider stopped or changed before the restore."): a dark Mac for good.
    On waited on "start Darkbloom" and timed out after 10 minutes."""

    def test_the_watchdog_restarts_a_drained_provider(self):
        mac = self.mac()
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        drain_stuck(mac)
        mac.run(120)
        self.assertFalse(mac.holding())
        self.assertIn('drained and serving nothing', mac.app.detail)
        self.assertTrue(mac.run(1800, until=mac.holding))
        self.assertEqual(len(mac.darkbloom.starts), 1)  # one restart, no local-endpoint reload
        self.assertFalse(mac.darkbloom.disabled)
        self.assertIn('Watchdog restored', mac.events(('recovered',))[-1][3])

    def test_manager_on_with_a_drained_provider_restarts_it(self):
        mac = self.mac(initial='drained')
        self.assertIsNone(mac.ui_on())
        mac.run(60)
        with mac.app.lock:
            self.assertEqual(mac.app.state['mode'], 'demand')
        self.assertTrue(mac.run(1800, until=mac.holding))
        self.assertEqual(len(mac.darkbloom.starts), 1)

    def test_model_controls_say_what_happened_and_a_pick_starts_it(self):
        mac = self.mac(initial='drained')
        view = mac.app.manual_snapshot()
        self.assertIn('finished draining', view['providerControl']['detail'])
        row = next(r for r in view['models'] if r['id'] == QWEN)
        self.assertTrue(row['canSwitch'], row['switchReason'])
        self.assertIsNone(mac.ui_select(QWEN))
        mac.run(600)
        self.assertEqual(mac.app.state['manualResult']['status'], 'completed')
        self.assertEqual(mac.raw()['advertised_models'], [QWEN])
        self.assertFalse(mac.darkbloom.disabled)

    def test_without_the_local_endpoint_a_pick_sets_it_up(self):
        # DRAINED said "turn the manager on", On said "set up pre-warming in the model
        # controls", and the model controls said DRAINED: a circle.
        mac = self.mac(initial='drained', endpoint=False)
        self.assertIsNone(mac.ui_select(GEMMA))
        mac.run(600)
        self.assertIn('--local-endpoint', mac.darkbloom.plist_args())
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))

    def test_three_drained_models_are_replaced_by_the_pick(self):
        mac = self.mac(initial='drained', models=[GEMMA, QWEN, GPT], **HARDWARE[128])
        self.assertIsNone(mac.ui_select(GEMMA))
        mac.run(600)
        self.assertEqual(mac.raw()['advertised_models'], [GEMMA])
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))

    def test_a_user_stop_is_still_respected(self):
        mac = self.mac()
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        mac.darkbloom.run([str(mac.darkbloom.bin), 'stop'])
        mac.run(3600)
        self.assertEqual(mac.darkbloom.starts, [])
        self.assertIsNone(mac.darkbloom.proc)



class LegacyIdleFlagTests(StartPicks, Regression):
    """Launch agents written before Darkbloom 0.8.14 carry `--idle-timeout N`. Darkbloom's
    launchd child ignores it once provider.toml sets idle_timeout_mins (`darkbloom idle`), but
    `darkbloom start --idle-timeout N` writes N into provider.toml. BloomGauge passed the
    launch agent's flags to every start, so a switch replaced the user's idle choice (here
    "always ready", 0) with the stale 30: the model then unloaded after 30 idle minutes and the
    manager, reading 30 as the user's choice, left the Mac empty."""

    def toml(self, mac):
        return parse_toml(mac.darkbloom.config_path().read_text())['backend']

    def test_a_switch_keeps_the_idle_setting_in_provider_toml(self):
        mac = self.mac(idle=0, extra_args=['--idle-timeout', '30'])
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        self.assertIsNone(mac.ui_select(QWEN))
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        self.assertEqual(mac.raw()['advertised_models'], [QWEN])
        self.assertEqual(self.toml(mac)['idle_timeout_mins'], 0)
        argv = mac.darkbloom.starts[-1][1]
        self.assertNotIn('--idle-timeout', argv)
        # Still always ready: two quiet hours later the model is loaded.
        mac.darkbloom.traffic_seconds = None
        mac.run(7200)
        self.assertEqual(mac.raw()['warm_models'], [QWEN])

    def test_without_a_provider_toml_value_the_flag_is_kept(self):
        mac = self.mac(extra_args=['--idle-timeout', '30'])
        self.assertNotIn('idle_timeout_mins', self.toml(mac))
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        self.assertIsNone(mac.ui_select(QWEN))
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        # Darkbloom moved the launch agent's value into provider.toml: still 30 minutes.
        self.assertIn('--idle-timeout', mac.darkbloom.starts[-1][1])
        self.assertEqual(self.toml(mac)['idle_timeout_mins'], 30)



class ThreeModelTests(Regression):
    """Darkbloom set to serve three or more models (the start picker saves every pick; the
    Darkbloom app and `darkbloom switch` save provider.toml's list). The manager holds one
    model or a pair, and its On card says "Darkbloom is set to serve N models. Pick one model
    in BloomGauge's model controls." The model
    controls refused every pick: with three --model flags they could not read the launch
    agent ("Provider status could not be verified. Refresh."), and with Darkbloom serving the
    list they showed that same notice. Picking one model in them now replaces the list."""

    def pick_one_then_manager_on(self, mac):
        card = self.card(mac)
        self.assertEqual(card['blocker'], {'code': 'multi-model', 'action': 'controller'})
        self.assertTrue(card['detail'].startswith('Darkbloom is set to serve 3 models.'))
        view = mac.app.manual_snapshot()
        row = next(r for r in view['models'] if r['id'] == GEMMA)
        self.assertTrue(row['canSwitch'], row['switchReason'])
        self.assertIsNone(mac.ui_select(GEMMA))
        mac.run(600)
        self.assertEqual(mac.raw()['advertised_models'], [GEMMA])
        backend = parse_toml(mac.darkbloom.config_path().read_text())['backend']
        self.assertEqual(backend['enabled_models'], [GEMMA])
        self.assertEqual(mac.app.state['manualResult']['status'], 'completed')
        self.assertNotIn('blocker', self.card(mac))
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))

    def test_three_launch_agent_models_are_replaced_by_the_pick(self):
        mac = self.mac(models=[GEMMA, QWEN, GPT])
        self.assertEqual(len(mac.raw()['advertised_models']), 3)
        self.pick_one_then_manager_on(mac)

    def test_the_list_darkbloom_serves_is_replaced_by_the_pick(self):
        mac = self.mac(models=[GEMMA, QWEN, GPT], plist_models=[GEMMA], endpoint=False)
        self.assertEqual(len(mac.raw()['advertised_models']), 3)
        self.pick_one_then_manager_on(mac)
        self.assertIn('--local-endpoint', mac.darkbloom.plist_args())

    def test_a_busy_list_is_drained_not_interrupted(self):
        mac = self.mac(models=[GEMMA, QWEN, GPT], traffic_seconds=5)
        self.assertIsNone(mac.ui_select(GEMMA))
        mac.run(600)
        self.assertEqual(mac.raw()['advertised_models'], [GEMMA])
        self.assertNotIn('--force', mac.darkbloom.starts[-1][1])



class RotatingDeviceKeyTests(StartPicks, Regression):
    """When Darkbloom can't use its keychain key (a locked keychain) it makes a new temporary
    attestation key on every start, and the device id is that key's hash. Every start
    BloomGauge sent then failed its verification with "Provider identity changed during the
    switch", although the model came up: picks read as failed, restores counted as failed
    (holding home back for an hour) and automatic moves blocked their target for a day. The
    session BloomGauge's own command started may now carry a new key, once, after the provider
    roster matches it; the manager then adopts it (device_changed)."""

    def failures(self, mac):
        return [e[3] for e in mac.events(('failed',))]

    def test_a_pick_verifies_on_the_new_key(self):
        mac = self.mac(rotating_key=True)
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        old = mac.app.state['device']
        self.assertIsNone(mac.ui_select(QWEN))
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        result = mac.app.state['manualResult']
        self.assertEqual(result['status'], 'completed', result['detail'])
        self.assertEqual(self.failures(mac), [])
        mac.run(120)
        self.assertNotEqual(mac.app.state['device'], old)  # adopted
        self.assertEqual(mac.app.state['mode'], 'demand')

    def test_a_watchdog_restore_verifies_on_the_new_key(self):
        mac = self.mac(rotating_key=True)
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        drain_stuck(mac)
        mac.run(120)
        self.assertTrue(mac.run(1800, until=mac.holding))
        self.assertEqual(self.failures(mac), [])
        self.assertIn('Watchdog restored', mac.events(('recovered',))[-1][3])
        self.assertNotIn('homeRetry', mac.app.state['manager'])

    def test_a_pick_in_manual_pauses_nothing(self):
        mac = self.mac(rotating_key=True)
        old = mac.app.state.get('device')
        self.assertIsNone(mac.ui_select(QWEN))
        mac.run(900)
        self.assertEqual(mac.app.state['manualResult']['status'], 'completed')
        self.assertEqual(mac.events(('paused',)), [])
        self.assertNotIn('paused', mac.app.detail)
        self.assertNotEqual(mac.app.state['device'], old)
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))

    def test_the_history_follows_the_key(self):
        # One history across keys (DESIGN-NEXT §2): each adoption moves the old key's rows.
        mac = self.mac(rotating_key=True)
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        mac.run(600)
        keys = {mac.app.state['device']}
        for model in (QWEN, GEMMA, QWEN):
            self.assertIsNone(mac.ui_select(model))
            self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
            mac.run(300)
            keys.add(mac.app.state['device'])
        self.assertGreaterEqual(len(keys), 4)
        self.assertEqual(mac.app.state['device'], device_id(mac.raw()))
        self.assert_one_history(mac, len(keys))
        self.assertIn('history carried over', mac.events(('manager-notice',))[-1][3])

    def test_the_history_follows_the_key_in_manual_mode_and_with_the_manager_off(self):
        mac = self.mac(rotating_key=True)
        mac.run(600)  # the manager was never on
        for model in (QWEN, GEMMA, QWEN):
            self.assertIsNone(mac.ui_select(model))
            mac.run(900)
        self.assert_one_history(mac, 4)

    def assert_one_history(self, mac, keys):
        current = device_id(mac.raw())
        rows = dict(
            mac.history.db.execute(
                "SELECT device, COUNT(*) FROM opt_ready_minutes WHERE account='acct' GROUP BY device"
            ).fetchall()
        )
        self.assertGreater(rows.get(current, 0), 20, rows)
        # At most the restart minute recorded under both keys stays behind per key.
        self.assertLessEqual(sum(rows.values()) - rows[current], keys - 1, rows)
        # Switch results and runs follow too (written under the key each switch started with).
        stray = mac.history.db.execute(
            """SELECT kind, device FROM opt_events WHERE account='acct' AND device!=?
            AND kind IN ('switched', 'recovered', 'failed')""",
            (current,),
        ).fetchall()
        self.assertEqual(stray, [])
        self.assertEqual(
            mac.history.db.execute(
                "SELECT COUNT(*) FROM demand_switch_runs WHERE device!=? OR completed_at IS NULL",
                (current,),
            ).fetchone()[0],
            0,
        )

    def test_a_new_key_under_another_account_still_fails(self):
        mac = self.mac(rotating_key=True)
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        real = mac.darkbloom.spawn

        def spawn():  # the Mac was signed in to another account meanwhile
            real()
            mac.account = 'someone-else'

        mac.darkbloom.spawn = spawn
        self.assertIsNone(mac.ui_select(QWEN))
        mac.run(900)
        result = mac.app.state['manualResult']
        self.assertEqual(result['status'], 'failed')
        self.assertIn('Provider identity changed during the switch', result['detail'])



class FailedPickMessageTests(StartPicks, Regression):
    """A pick under the manager that didn't verify (here App Attest kept the coordinator from
    trusting the Mac past the 6-minute deadline) said "Automatic switching is paused. Review
    Help & feedback on the Mac." while the manager had resumed with the pick and went on to
    hold it."""

    def pick_while_attest_pends(self, mac):
        mac.darkbloom.untrusted_delay = 420  # attestation challenges fail for 7 min, next start on
        self.assertIsNone(mac.ui_select(QWEN))
        mac.run(900, until=lambda: mac.app.state['manualResult']['status'] == 'failed')
        return mac.app.state['manualResult']

    def test_a_failed_pick_under_the_manager_says_automatic_control_continues(self):
        mac = self.mac()
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        result = self.pick_while_attest_pends(mac)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(mac.app.state['mode'], 'demand')
        self.assertNotIn('Automatic switching is paused', result['detail'])
        self.assertIn('The manager checks whether it becomes ready', result['detail'])
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        self.assertEqual(mac.raw()['advertised_models'], [QWEN])

    def test_a_failed_pick_in_manual_still_says_paused(self):
        mac = self.mac()
        result = self.pick_while_attest_pends(mac)
        self.assertEqual((result['status'], mac.app.state['mode']), ('failed', 'observe'))
        self.assertIn('Automatic switching is paused', result['detail'])


class PairFallbackTests(Regression):
    """A running gpt-oss + qwen pair on 48 GB: gpt-oss loads, Darkbloom's load gate refuses
    qwen. The manager's watchdog kept "restoring" the same pair (not enough memory, work in
    flight, again) and never held a model (full-pair-ep-48-*-running). Now it serves the
    loaded member alone, says why, and goes back to the pair once it fits."""

    M5_PRO = dict(chip='Apple M5 Pro', caps=('apple_m5', 'mlx_nax'))

    def shown(self, mac):
        return [e[3] for e in mac.events()] + [e[2][2] or '' for e in mac.log if e[1] == 'status']

    def test_the_manager_serves_the_loaded_member_alone_and_says_why(self):
        mac = self.mac(models=[GPT, QWEN], memory_gb=48, **self.M5_PRO)
        self.assertEqual(mac.raw()['warm_models'], [GPT])
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        self.assertEqual(mac.raw()['advertised_models'], [GPT])
        notices = [e[3] for e in mac.events(('manager-notice',))]
        self.assertEqual(len(notices), 1, notices)
        self.assertIn('it refused Qwen 3.5 35B A3B', notices[0])  # display names (beta 57)
        self.assertIn('serves GPT-OSS 20B alone, which is already loaded, instead', notices[0])
        self.assertIn('goes back to the pair once there is enough free memory', notices[0])
        recovered = [e[3] for e in mac.events(('recovered',))]
        self.assertEqual(recovered, ['Now serving %s alone instead of %s + %s. Automatic control continues.' % ('GPT-OSS 20B', 'GPT-OSS 20B', 'Qwen 3.5 35B A3B')])
        for text in self.shown(mac):
            self.assertNotIn('@combo:', text)
            self.assertNotIn('serving when the manager started', text)
        # The pair never fits 48 GB by BloomGauge's check either: no attempt, no more starts.
        starts = len(mac.darkbloom.starts)
        mac.run(3 * 3600)
        self.assertEqual(len(mac.darkbloom.starts), starts)
        self.assertTrue(mac.holding())

    def test_after_a_memory_squeeze_the_pair_comes_back_once_it_fits(self):
        mac = self.squeezed_pair()  # other apps held 20 GB while the pair started
        fell_back = mac.clock.now
        mac.base_used_gb = 6  # the other apps quit
        self.assertTrue(mac.run(3 * 3600, until=lambda: mac.raw()['advertised_models'] == [GPT, QWEN] and mac.holding()))
        self.assertGreaterEqual(mac.clock.now - fell_back, 3600 - 20 * 60)
        self.assertIn('enough free memory for GPT-OSS 20B + Qwen 3.5 35B A3B again', mac.events(('recovered',))[-1][3])
        # It stays on the pair: the stand-in home went with the fallback.
        starts = len(mac.darkbloom.starts)
        mac.run(6 * 3600)
        self.assertEqual(mac.raw()['advertised_models'], [GPT, QWEN])
        self.assertEqual(len(mac.darkbloom.starts), starts)
        with mac.app.lock:
            self.assertNotEqual((mac.app.state['manager'].get('home') or {}).get('model'), GPT)

    def squeezed_pair(self):
        import fake_darkbloom
        from unittest import mock

        init = fake_darkbloom.Mac.__init__

        def squeezed(mac, *args, **kwargs):
            init(mac, *args, **kwargs)
            mac.base_used_gb = 20

        with mock.patch.object(fake_darkbloom.Mac, '__init__', squeezed):
            mac = self.mac(models=[GPT, QWEN], memory_gb=64, **self.M5_PRO)
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        self.assertEqual(mac.raw()['advertised_models'], [GPT])
        return mac

    def test_a_refused_return_goes_back_to_one_model_and_waits_twice_as_long(self):
        mac = self.squeezed_pair()
        # The fake's work comes every 60 s like clockwork, in step with the 60-s restore
        # retry, so a restore that waits for an idle moment never finds one; real work doesn't.
        mac.darkbloom.traffic_seconds = None
        mac.base_used_gb = 6
        run = mac.app.runner

        def start(argv, **kwargs):
            if 'start' in argv and QWEN in argv:
                mac.base_used_gb = 20  # squeezed again just as the pair starts
            return run(argv, **kwargs)

        mac.app.runner = start
        self.assertTrue(mac.run(3 * 3600, until=lambda: mac.base_used_gb == 20))
        mac.app.runner = run
        self.assertTrue(mac.run(HOLD_SECONDS + 1800, until=lambda: mac.raw()['advertised_models'] == [GPT] and mac.holding()))
        with mac.app.lock:
            fallback = dict(mac.app.state['manager']['pairFallback'])
        self.assertEqual(fallback['refusals'], 2)
        self.assertGreaterEqual(fallback['retryAt'] - fallback['at'], 2 * 3600)
        self.assertTrue(any('did not work: Darkbloom could not load both' in e[3] for e in mac.events(('failed',))))
        # Nothing more until the longer wait is over, even with memory free again.
        mac.base_used_gb = 6
        starts = len(mac.darkbloom.starts)
        mac.run(max(0, fallback['retryAt'] - mac.clock.now - 60))
        self.assertEqual(len(mac.darkbloom.starts), starts)

    def test_a_pinned_pair_comes_back_too(self):
        import fake_darkbloom
        from unittest import mock
        from model_combinations import selection_key

        init = fake_darkbloom.Mac.__init__

        def squeezed(mac, *args, **kwargs):
            init(mac, *args, **kwargs)
            mac.base_used_gb = 20

        with mock.patch.object(fake_darkbloom.Mac, '__init__', squeezed):
            mac = self.mac(models=[GPT, QWEN], memory_gb=64, **self.M5_PRO)
        self.assertIsNone(mac.ui_on())
        pair = selection_key([GPT, QWEN])
        with mac.app.lock:
            mac.app.state.setdefault('manager', {})['home'] = manager.pin(pair, mac.clock.now)
            mac.app.save()
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        self.assertEqual(mac.raw()['advertised_models'], [GPT])
        mac.base_used_gb = 6
        self.assertTrue(mac.run(3 * 3600, until=lambda: mac.raw()['advertised_models'] == [GPT, QWEN] and mac.holding()))
        mac.run(60)  # the manager's next reading settles the pin
        with mac.app.lock:
            home = dict(mac.app.state['manager']['home'])
        self.assertEqual(home['model'], pair)
        self.assertNotIn('failedAt', home)
        for text in self.shown(mac):
            self.assertNotIn('ick it again', text)
            self.assertNotIn('@combo:', text)

    def test_an_excursion_from_the_stand_in_keeps_the_way_back(self):
        mac = self.squeezed_pair()
        control, now = mac.app.manager, mac.clock.now
        with mac.app.lock:
            state = mac.app.state['manager']
            state['excursion'] = {'target': QWEN, 'at': now}
            m = dict(state)
        control.settle(now, m, mac.raw(), QWEN)
        with mac.app.lock:
            self.assertIn('pairFallback', mac.app.state['manager'])
            mac.app.state['manager'].pop('excursion')
        control.settle(now, m, mac.raw(), QWEN)  # a pick of something else ends it
        with mac.app.lock:
            self.assertNotIn('pairFallback', mac.app.state['manager'])

    def test_no_fallback_without_a_fresh_refusal_of_this_pair(self):
        mac = self.mac(models=[GPT, QWEN], **HARDWARE[128])
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        from model_combinations import selection_key

        raw, manager, now = mac.raw(), mac.app.manager, mac.clock.now
        with mac.app.lock:
            live = dict(mac.app.live)
        pair = selection_key(raw['advertised_models'])
        refusal = {'model': QWEN, 'at': raw['started_at'] + 1}
        refused = {**raw, 'warm_models': [GPT], 'last_model_load_error': refusal}
        squeezed = {**live, 'hardware': {**live['hardware'], 'memoryAvailableGB': 2}}
        self.assertIsNotNone(manager.pair_fallback(now, pair, squeezed, refused, pair, {}))
        cases = {
            'no refusal': ({**refused, 'last_model_load_error': None}, squeezed),
            'the pair fits': (refused, live),
            'stale reading': ({**refused, 'written_at': now - 60}, squeezed),
            'another selection': ({**refused, 'advertised_models': [GPT]}, squeezed),
            'a refusal of another model': (
                {**refused, 'last_model_load_error': {**refusal, 'model': GEMMA}}, squeezed
            ),
        }
        for name, (state, reading) in cases.items():
            with self.subTest(name):
                self.assertIsNone(manager.pair_fallback(now, pair, reading, state, pair, {}))


class SlowVerificationTests(StartPicks, Regression):
    """After every start the coordinator verifies the new session before it sends it work
    (online, self_signed, verification pending) and lists it in the provider roster meanwhile
    (handleProviderAttestation; 56 such Macs live on Sep 28). The fake used to leave it out of
    the roster, so a 7-minute verification failed a pick at the 6-minute deadline
    (app-attest-slow). With the real roster the pick completes on the local warm-up
    (Darkbloom's local endpoint has no trust check); statistics wait for the network."""

    def pick(self, mac, model=QWEN, until=1800):
        self.assertIsNone(mac.ui_select(model))
        mac.run(until, until=lambda: mac.app.state['manualResult']['status'] in ('completed', 'failed'))
        return mac.app.state['manualResult']

    def counting(self, mac):
        return mac.app.tracking(mac.raw(), mac.clock.now)

    def test_a_slow_verification_completes_the_pick_and_statistics_wait_for_the_network(self):
        mac = self.mac(models=[GEMMA], traffic_seconds=None)
        mac.darkbloom.trust_delay = 420  # from the next start on
        started = mac.clock.now
        result = self.pick(mac)
        self.assertEqual(result['status'], 'completed', result.get('detail'))
        self.assertLess(mac.clock.now - started, 360)
        self.assertIn('still clearing this Mac to serve', result['detail'])
        self.assertEqual(mac.raw()['advertised_models'], [QWEN])
        tracking = self.counting(mac)
        self.assertFalse(tracking['counting'])
        self.assertIn('hasn’t cleared this Mac to serve', tracking['detail'])
        self.assertTrue(mac.run(900, until=lambda: self.counting(mac)['counting']))
        self.assertGreaterEqual(mac.clock.now, mac.darkbloom.proc.trusted_at)

    def test_a_mac_never_cleared_counts_again_after_the_grace_so_the_stall_ladder_sees_it(self):
        from optimizer import CLEARANCE_GRACE_SECONDS

        mac = self.mac(models=[GEMMA], traffic_seconds=None)
        mac.darkbloom.trust_delay = 7200
        result = self.pick(mac)
        self.assertEqual(result['status'], 'completed', result.get('detail'))
        self.assertFalse(self.counting(mac)['counting'])
        self.assertTrue(mac.run(1800, until=lambda: self.counting(mac)['counting']))
        since = mac.clock.now - mac.raw()['started_at']
        self.assertGreaterEqual(since, CLEARANCE_GRACE_SECONDS)
        self.assertLess(since, CLEARANCE_GRACE_SECONDS + 60)
        self.assertLess(mac.clock.now, mac.darkbloom.proc.trusted_at)

    def test_a_fast_verification_adds_no_note(self):
        mac = self.mac(models=[GEMMA])
        result = self.pick(mac)
        self.assertEqual(result['status'], 'completed', result.get('detail'))
        self.assertNotIn('clearing this Mac', result['detail'])

    def test_failing_challenges_fail_the_pick_with_the_networks_reason(self):
        mac = self.mac(models=[GEMMA])
        mac.darkbloom.untrusted_delay = 420  # attestation challenges fail for 7 min
        result = self.pick(mac)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('had not accepted this Mac', result['detail'])
        self.assertIn('no response', result['detail'])


class DroppedEnvironmentTests(StartPicks, Regression):
    """Darkbloom rebuilds the launch agent on every start and keeps only its allowlisted
    variables; a start BloomGauge sent dropped the others without a word."""

    def test_a_start_that_drops_launch_variables_says_so(self):
        mac = self.mac(models=[GEMMA, QWEN], env={'HF_HOME': '/Volumes/Models', 'DARKBLOOM_MLX_CACHE_LIMIT_GB': '12'})
        self.assertNotIn('dropped', mac.app.provider_control.snapshot()['detail'])
        self.assertIsNone(mac.ui_select(QWEN))
        mac.run(900, until=lambda: mac.app.state['manualResult']['status'] in ('completed', 'failed'))
        self.assertEqual(mac.app.state['manualResult']['status'], 'completed')
        env = mac.settings()['env']
        self.assertEqual(env, {'DARKBLOOM_MLX_CACHE_LIMIT_GB': '12'})
        detail = mac.app.provider_control.snapshot()['detail']
        self.assertIn('dropped HF_HOME', detail)
        self.assertNotIn('DARKBLOOM_MLX_CACHE_LIMIT_GB', detail)


class AttestOnlyTests(Regression):
    """A Mac serving through App Attest without Darkbloom MDM reports trust_level self_signed
    (with an app_attest authorization). Restores and runtime verification required
    'hardware', so a failed pick left the Mac on the broken model, dark for 30+ minutes, and
    a runtime-gated model could never be verified."""

    def break_qwen(self, mac):
        begin = mac.darkbloom.begin_load

        def refuse(proc, model, now, via):
            if model == QWEN:
                proc.load_error = {'model': model, 'at': now, 'reason': 'model load failed'}
                return False
            return begin(proc, model, now, via)

        mac.darkbloom.begin_load = refuse

    def test_a_failed_pick_is_restored(self):
        mac = self.mac(models=[GEMMA], attest_only=True)
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        self.break_qwen(mac)
        self.assertIsNone(mac.ui_select(QWEN))
        mac.run(1800, until=lambda: mac.app.state['manualResult']['status'] in ('recovered', 'failed', 'completed'))
        self.assertEqual(mac.app.state['manualResult']['status'], 'recovered')
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        self.assertEqual(mac.raw()['advertised_models'], [GEMMA])

    def test_a_runtime_gated_model_can_be_verified(self):
        mac = self.mac(models=[GEMMA], attest_only=True)
        self.assertTrue(mac.app.identity_hardware)
        self.assertNotIn('not yet verified', mac.ui_select(QWEN38) or '')


class PairTextTests(unittest.TestCase):
    """Watchdog, reload and restore texts named a pair by its internal key: "Loaded
    @combo:["gpt-oss-20b","qwen3.5-35b-a3b"] again after Darkbloom unloaded it while idle"."""

    def test_pair_keys_read_as_their_models(self):
        from model_combinations import selection_key

        pair = selection_key([GPT, QWEN])
        text = manager.readable('Loaded %s again; restoring %s.' % (pair, GEMMA))
        self.assertEqual(text, 'Loaded %s + %s again; restoring %s.' % (GPT, QWEN, GEMMA))
        self.assertIsNone(manager.readable(None))



class ChosenIdleUnloadTests(Regression):
    """With the user's own idle setting (here 30 minutes) the manager lets Darkbloom unload an
    idle model, as Andrew decided. The status then read "Waiting for verified warm readiness
    before following demand." for hours: nothing said the Mac earns no base reward, why, or
    what setting changes it."""

    def test_the_status_says_why_nothing_is_loaded_and_how_to_change_it(self):
        mac = self.mac(idle=30)
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        mac.darkbloom.traffic_seconds = None
        mac.run(2700)
        self.assertEqual(mac.raw()['warm_models'], [])
        detail = mac.app.detail
        self.assertIn('unloaded %s after it sat idle' % GEMMA, detail)
        self.assertIn('turn on Keep my model loaded', detail)  # in the app, no Terminal (Andrew)
        self.assertEqual(mac.darkbloom.starts, [])  # the choice is respected



class StoppedPairOnTests(Regression):
    """On with Darkbloom stopped on a pair (the manager holds a pair without gemma) looked the
    pair's selection key up among single models and refused: "The saved model is no longer
    available for automatic selection." """

    def test_on_starts_a_stopped_pair_and_holds_it(self):
        mac = self.mac(models=[GPT, QWEN], initial='stopped', **HARDWARE[128])
        self.assertIn('Turning On starts its saved model', self.card(mac)['detail'])
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        self.assertEqual(mac.raw()['advertised_models'], [GPT, QWEN])
        self.assertEqual(len(mac.darkbloom.starts), 1)

    def test_a_pair_with_an_unavailable_model_names_it(self):
        mac = self.mac(models=[GPT, QWEN], initial='stopped', **HARDWARE[128])
        mac.network.catalog = [m for m in mac.network.catalog if m['id'] != QWEN]
        mac.app.next_discovery = 0
        mac.run(30)
        self.assertIsNone(mac.ui_on())
        mac.run(120)
        card = self.card(mac)
        self.assertEqual(card['phase'], 'blocked')
        self.assertIn(QWEN + ' is not available for automatic selection', card['detail'])
        self.assertEqual(mac.darkbloom.starts, [])




class OnBatteryTests(Regression):
    """Sep 28 22:50: Andrew picked gpt-oss by hand, went to bed with the Mac unplugged and
    turned the manager On from his phone to go back to gemma. On waited forever at "Model
    switching waits while the Mac is on battery power": turning On counted as one of the
    manager's own pay-chasing moves, while a pick or a restore is allowed on battery."""

    def test_manager_on_while_unplugged_keeps_what_serves(self):
        """Since the home model went (1.66) On moves nothing at once: the Manager runs what serves
        until Recommended names another model, and on battery it holds GPT-OSS without a load."""
        mac = self.mac()
        mac.ui_on()
        mac.run(900)
        self.assertTrue(mac.holding())
        mac.ui_off()
        mac.run(60)
        mac.ui_select(GPT)
        mac.run(900)
        self.assertEqual(mac.raw().get('advertised_models'), [GPT])
        mac.darkbloom.battery = True
        starts = len(mac.darkbloom.starts)
        mac.ui_on()
        mac.run(1800)
        self.assertTrue(mac.holding(), mac.app.detail)
        self.assertEqual(mac.raw().get('advertised_models'), [GPT])
        self.assertEqual(len(mac.darkbloom.starts), starts)
        self.assertEqual(mac.errors, [])




class UnloadedAgentTests(Regression):
    """Sep 29 08:19: `darkbloom restart` drained the provider, then its relaunch failed
    ("launchctl bootstrap failed: 5: Input/output error"). The launch agent stayed enabled but
    unloaded, nothing ran, and BloomGauge respected it as a user's stop."""

    def test_an_unloaded_enabled_agent_is_loaded_again(self):
        mac = self.mac()
        mac.ui_on()
        mac.run(900)
        self.assertTrue(mac.holding())
        mac.darkbloom.failed_restart()
        mac.run(900)
        self.assertEqual(len(mac.darkbloom.bootstraps), 1)
        self.assertTrue(mac.holding(), mac.app.detail)
        self.assertEqual(mac.errors, [])

    def test_a_stopped_provider_is_left_alone(self):
        mac = self.mac()
        mac.ui_on()
        mac.run(900)
        mac.darkbloom.run([str(mac.darkbloom.bin), 'stop'])
        mac.darkbloom.disabled = True
        mac.darkbloom.unloaded = True
        mac.run(1800)
        self.assertEqual(mac.darkbloom.bootstraps, [])
        self.assertFalse(mac.darkbloom.running())



class UserPauseTests(Regression):
    """Oct 1: macOS 27 prints `launchctl print-disabled` as `"io.darkbloom.provider" => disabled`
    (older macOS: `=> true`), and BloomGauge read only `=> true`. A user's stop (Darkbloom's
    Pause or `darkbloom stop`: bootout and disable) then looked like a relaunch that failed:
    BloomGauge tried to load the launch agent again every few minutes (launchd refuses a disabled
    one), counted each try against the restart budget and ended in its quarantine notice. The fake
    prints the modern form now (with Andrew's other labels), the legacy form on request."""

    def pause(self, mac):
        db = mac.darkbloom
        db.run([str(db.bin), 'stop'])  # Darkbloom's Pause: drain, disable ...
        db.unloaded = True  # ... and bootout (LaunchAgent.stop)
        return mac.clock.now

    def left_stopped(self, mac, since, seconds=8 * 3600):
        mac.run(seconds)
        db = mac.darkbloom
        self.assertEqual([t for t in db.bootstraps if t >= since], [], mac.app.detail)
        self.assertEqual([s for s in db.starts if s[0] >= since], [], mac.app.detail)
        self.assertFalse(db.running())
        budget = getattr(mac.app, 'guardian_budget', None)
        if budget is not None:
            tries = [a for a in budget.state['attempts'] if a['at'] >= since]
            self.assertEqual([a for a in tries if a.get('kind') != 'manual'], [])
            self.assertIsNone(budget.state.get('quarantine'))
        notices = [e for e in mac.events(('manager-notice',)) if e[0] >= since]
        self.assertEqual(notices, [])
        self.assertEqual(mac.errors, [])

    def test_a_pause_under_the_manager_stays_paused(self):
        for form in ('modern', 'legacy'):
            with self.subTest(form=form):
                mac = self.mac(disabled_form=form)
                self.assertIsNone(mac.ui_on())
                self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
                self.left_stopped(mac, self.pause(mac))

    def test_a_pause_in_manual_stays_paused(self):
        mac = self.mac(models=[GPT])
        mac.run(300)
        self.left_stopped(mac, self.pause(mac))

    def test_a_stop_is_not_undone_before_its_drain_shows(self):
        # Oct 25: `darkbloom stop` switches the launch agent off first and the provider shows
        # 'draining' a few seconds later (the fake runs both in one step). The Manager used to turn
        # the switch back on at the first sight of "off while serving"; the stop's bootout then
        # unloaded the agent and the Manager started Darkbloom again about 90 s later.
        mac = self.mac()
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        db = mac.darkbloom
        db.disabled = True  # the stop's first step; the provider still serves
        mac.run(90)
        self.assertTrue(db.disabled, 'the Manager turned the switch back on during a stop')
        self.left_stopped(mac, self.pause(mac))

    def test_a_pause_just_after_bloomgauge_s_own_command_stays_paused(self):
        # Within the 20 minutes after BloomGauge's own command it starts a provider that command
        # left stopped (ManagerControl.stopped), unless its launch agent is disabled.
        mac = self.mac()
        mac.ui_on()
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        mac.app.manager.commanded(GEMMA, mac.clock.now)
        since = self.pause(mac)
        self.left_stopped(mac, since, 3600)
        seen = [s[2] for at, kind, s in mac.log if at >= since and kind == 'status']
        self.assertTrue(any('launch agent is disabled' in d for d in seen), seen)

    def test_a_crash_just_after_bloomgauge_s_own_command_is_started_again(self):
        # The reverse: the agent stays enabled, so BloomGauge starts what its command left
        # stopped, in both forms.
        for form in ('modern', 'legacy'):
            with self.subTest(form=form):
                mac = self.mac(disabled_form=form)
                mac.ui_on()
                self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
                since = mac.clock.now
                mac.app.manager.commanded(GEMMA, since)
                mac.darkbloom.crash()  # no relaunch: Darkbloom's watchdog disarmed
                self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding), mac.app.detail)
                self.assertEqual(len([s for s in mac.darkbloom.starts if s[0] >= since]), 1)
                self.assertEqual(mac.errors, [])

    def test_after_the_pause_a_start_of_yours_brings_the_manager_back(self):
        mac = self.mac()
        mac.ui_on()
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        self.left_stopped(mac, self.pause(mac), 3600)
        db = mac.darkbloom
        db.disabled = db.unloaded = False  # `darkbloom start` (or Darkbloom's Resume)
        db.spawn()
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding), mac.app.detail)
        self.assertEqual(mac.errors, [])


class NoWorkSessionTests(Regression):
    """Sep 29 06:55-08:41: a session the network sent no work while its model had demand.
    The stall ladder's session trigger sends a test request after 5 minutes, then restarts after
    15 (stall_recovery.SESSION_SILENCE_SECONDS, SESSION_RESTART_SILENCE_SECONDS)."""

    def refused(self, **spec):
        mac = self.mac(refused_sessions=1, **spec)
        mac.network.demand = {GEMMA: (60, 100)}  # gemma's demand is normal; none reaches this Mac
        mac.ui_on()
        return mac

    def test_the_session_is_probed_then_restarted_into_work(self):
        mac = self.refused()
        mac.run(3600)
        self.assertTrue(mac.stall_requests, 'no test request')
        self.assertEqual(mac.stall_requests[0][2], GEMMA)
        self.assertGreater(mac.raw()['stats']['requests_served'], 0, 'no work after the restart')
        self.assertEqual(mac.errors, [])

    def test_a_restart_the_switch_checks_refuse_is_not_retried_every_tick(self):
        # BK Guardian's replay: the preflight refused the stall restart (launch agent disabled)
        # and the ladder dispatched it again every tick, a failed event each time.
        mac = self.refused()
        # Between the ladder's test request and its restart, whatever their timing.
        self.assertTrue(mac.run(3600, until=lambda: mac.events(('stall-probe',))), 'no test request')
        mac.darkbloom.disabled = True
        # It stays disabled: the Manager enables a serving Darkbloom's launch agent again
        # (manager.relaunchable, Oct 24), which would end the refusal this replays.
        mac.app.enable_service = lambda: False
        mac.run(3600)
        failed = [e for e in mac.events(('failed',))]
        # Once a minute for 5 minutes, then it counts as a restart that could not start.
        self.assertLessEqual(len(failed), 7, failed[:3])
        self.assertTrue(mac.events(('stall-unstarted',)))
        self.assertEqual(mac.errors, [])

    def test_a_brief_refusal_does_not_cancel_the_restart(self):
        # Review: a refusal of ~35 s (a launchctl hiccup, a stale reading) as the restart came
        # due counted as a restart that never ran; the Mac then held with no work.
        mac = self.refused()
        o = mac.app
        for _ in range(240):  # stop one tick before the restart comes due
            due = o.stall.evaluate('acct', o.live['device'], mac.raw(), mac.clock.now + 15)
            if due['step'] == 'restart':
                break
            mac.run(15)
        self.assertEqual(due['step'], 'restart')
        mac.darkbloom.disabled = True
        mac.run(35)
        mac.darkbloom.disabled = False
        mac.run(2400)
        self.assertFalse(mac.events(('stall-unstarted',)))
        self.assertGreater(mac.raw()['stats']['requests_served'], 0, 'no work after the restart')
        self.assertEqual(mac.errors, [])


class CacheRefusalTests(Regression):
    """B21, Sep 30 01:08, 02:22, 03:36, 04:50 on Andrew's Mac: Darkbloom idle-unloaded gemma,
    daemon-state held a memory refusal for it ("Insufficient memory (15.5 GB free, need 23.9 GB)
    to load without evicting resident models"), so the manager saw a failed load, not a resting
    model, and said "If it is still not ready at 1:21 AM, BloomGauge restores gemma": the
    watchdog's window, ~14 min dark each time, before its restore cleared the file cache and
    loaded gemma at once. Waiting can't free file cache; the cleanup can. When the cache covers
    the shortfall and BloomGauge may clear it, the restore now goes within ~1 min."""

    REFUSAL = 'Insufficient memory (15.5 GB free, need 23.9 GB) to load without evicting resident models'

    def quiet(self, **spec):
        mac = self.mac(models=[GEMMA], unload_cache=True, **{'purge': True, **spec})
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        mac.run(300)
        return mac

    def unloaded(self, mac):
        """No network work until Darkbloom's idle timeout unloads gemma; returns its time."""
        db = mac.darkbloom
        count = len(db.unloads)
        db.traffic_seconds = None
        self.assertTrue(mac.run(2 * 3600, until=lambda: len(db.unloads) > count))
        return db.unloads[-1][0]

    def restored(self, mac, unload_at, seconds):
        """gemma held again within `seconds` of the unload, and the watchdog's restores since."""
        back = mac.run(max(0, unload_at + seconds - mac.clock.now), until=mac.holding)
        back = back and mac.clock.now - unload_at <= seconds
        restores = [e for e in mac.events(('recovered',)) if e[0] >= unload_at]
        return back, restores

    def test_darkbloom_refusing_its_own_reload_for_memory_is_restored_at_once(self):
        mac = self.quiet(reload_after_unload=True)
        unload_at = self.unloaded(mac)
        error = mac.raw().get('last_model_load_error') or {}
        self.assertEqual(error.get('model'), GEMMA)
        self.assertIn('Insufficient memory', error.get('message', ''))
        self.assertGreater(mac.darkbloom.file_cache_gb, 0)
        back, restores = self.restored(mac, unload_at, 120)
        self.assertTrue(back, 'still dark 2 min after the refusal: %s' % mac.app.detail)
        self.assertTrue(restores and 'Watchdog restored' in restores[0][3], restores)
        purges = [at for at, argv in mac.darkbloom.commands if argv == ['/usr/bin/sudo', '-n', '/usr/sbin/purge']]
        self.assertTrue([at for at in purges if at >= unload_at], 'restored without the cache cleanup')
        self.assertEqual(mac.errors, [])

    def test_last_night_an_old_refusal_does_not_turn_idle_unloads_into_failed_loads(self):
        """Sep 30 as it happened: Darkbloom began a new session at 00:02, refused a load of
        gemma for memory at 00:04:28, then gemma loaded and served; daemon-state kept that
        refusal. Every idle unload after it (01:08 ...) read as a failed load: the watchdog path
        and its notice instead of the quiet idle reload, which clears the cache and loads it."""
        mac = self.quiet()
        db = mac.darkbloom
        db.restart()  # 00:02: a new provider session
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding), mac.app.detail)
        db.proc.load_error = {'model': GEMMA, 'message': self.REFUSAL, 'at': mac.clock.now}
        db.write_state()  # 00:04:28
        mac.run(300)  # gemma serves on
        self.assertTrue(mac.holding(), mac.app.detail)
        for night in range(2):  # 01:08, then 02:22 in the same session
            unload_at = self.unloaded(mac)
            self.assertEqual(mac.raw()['last_model_load_error']['message'], self.REFUSAL)
            back, restores = self.restored(mac, unload_at, 120)
            self.assertTrue(back, 'still dark 2 min after the unload: %s' % mac.app.detail)
            loads = [at for at, _ in db.local_loads if at >= unload_at]
            self.assertTrue(loads and loads[0] - unload_at <= 60, (loads, unload_at))
            self.assertEqual(restores, [], 'the watchdog path instead of the idle reload')
            notices = [e for e in mac.events(('manager-notice',)) if e[0] >= unload_at]
            self.assertEqual(notices, [])
            said = [e[3] for e in mac.events(('manager',)) if e[0] >= unload_at]
            self.assertTrue(any('unloaded it while idle' in d for d in said), said)
            mac.run(300)
        self.assertEqual(mac.errors, [])

    def test_other_load_errors_and_no_cleanup_permission_keep_the_window(self):
        # Darkbloom's own reload right after the unload fails: a fresh error of this session.
        def broken(proc, model, now, via):
            proc.load_error = {'model': model, 'message': 'model load failed', 'at': now}
            return False

        cases = {
            'another load error': (dict(), broken),
            'no cleanup permission': (dict(purge=False), None),
        }
        for name, (spec, begin) in cases.items():
            with self.subTest(name):
                mac = self.quiet(reload_after_unload=True, **spec)
                if begin:
                    mac.darkbloom.begin_load = begin
                unload_at = self.unloaded(mac)
                self.assertFalse(self.restored(mac, unload_at, 300)[0], mac.app.detail)
                self.assertIn('If it is still not ready at', mac.app.detail)
                self.assertNotIn('file cache', mac.app.detail)
                self.assertEqual(mac.errors, [])


class ReloadTurnedAwayTests(Regression):
    """G4, Oct 14 17:25 on Andrew's Mac: Darkbloom dropped GPT-OSS under load and turned
    BloomGauge's warm-up reloads away with a 503 for minutes, with 20 of 48 GB in use and no
    memory refusal in daemon-state. The watchdog kept sending reloads (five, a minute apart)
    before it restarted. With room for the model, the second one turned away makes the next try
    a restart; one turned away once keeps the reloads."""

    def dropped(self):
        mac = self.mac(models=[GEMMA], purge=True)
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding), mac.app.detail)
        mac.run(300)
        db = mac.darkbloom
        db.traffic_seconds = None  # no network work: nothing else loads or restarts it
        proc = db.proc
        proc.local_503 = True
        db.unload(GEMMA)
        # What Darkbloom wrote as it dropped the model: a memory refusal that was a mistake (it
        # counted the old engine's memory), with plenty free a moment later.
        proc.load_error = {
            'model': GEMMA,
            'at': mac.clock.now,
            'reason': 'insufficient memory',
            'message': 'Insufficient memory (13.5 GB free, need 18.0 GB) to load without '
            'evicting resident models',
        }
        db.write_state()
        return mac, proc, mac.clock.now

    def reloads(self, mac):
        """The Manager's reloads through the local endpoint (the Optimizer's own pre-warm of the
        current model is another sender; it is not counted)."""
        return [e for e in mac.events(('manager',)) if 'through the local endpoint' in e[3]]

    def test_reloads_darkbloom_turns_away_with_room_become_a_restart_after_two(self):
        mac, proc, dropped_at = self.dropped()
        db = mac.darkbloom
        self.assertTrue(mac.run(3600, until=mac.holding), mac.app.detail)
        self.assertEqual(len(self.reloads(mac)), manager.RELOAD_REFUSALS, self.reloads(mac))
        self.assertIsNot(db.proc, proc, 'no restart: the session is the one that dropped it')
        self.assertEqual(db.local_loads, [], 'a reload got through a session that refuses them')
        recovered = [e for e in mac.events(('recovered',)) if e[0] >= dropped_at]
        self.assertEqual(len(recovered), 1, recovered)
        self.assertIn('Watchdog restored', recovered[0][3])
        said = [e for e in mac.events(('manager',)) if 'turned the reload' in e[3]]
        self.assertEqual(len(said), 1, said)
        self.assertIn('away 2 times', said[0][3])
        # Five reloads, then the window again, took 16 minutes before G4.
        self.assertLess(mac.clock.now - dropped_at, 8 * 60)
        mac.run(1800)
        self.assertTrue(mac.holding(), mac.app.detail)
        self.assertEqual(len([e for e in mac.events(('recovered',)) if e[0] >= dropped_at]), 1)
        self.assertEqual(mac.errors, [])

    def test_a_reload_turned_away_once_keeps_reloading(self):
        mac, proc, dropped_at = self.dropped()
        db = mac.darkbloom
        self.assertTrue(mac.run(3600, until=lambda: len(self.reloads(mac)) >= 1), mac.app.detail)
        proc.local_503 = False  # Darkbloom is itself again: the next reload is admitted
        self.assertTrue(mac.run(3600, until=mac.holding), mac.app.detail)
        self.assertIs(db.proc, proc, 'restarted although the second reload would have worked')
        self.assertEqual([m for _, m in db.local_loads], [GEMMA])  # a reload got through
        self.assertEqual([e for e in mac.events(('manager',)) if 'turned the reload' in e[3]], [])
        self.assertEqual(mac.errors, [])

    def test_a_restart_the_budget_holds_leaves_the_reloads_going(self):
        # The restart budget is in back-off for an hour, so the early restart is held. The
        # reloads go on, and the one Darkbloom admits once its 503s stop recovers the Mac
        # (without the fallback: nothing is tried until the back-off ends).
        mac, proc, dropped_at = self.dropped()
        db = mac.darkbloom
        mac.app.guardian_budget.state['backoff'] = {
            'count': 3, 'lastAt': dropped_at, 'retryAt': dropped_at + 3600,
        }  # fmt: skip
        self.assertTrue(mac.run(3600, until=lambda: len(self.reloads(mac)) >= 2), mac.app.detail)
        self.assertEqual(len(self.reloads(mac)), manager.RELOAD_REFUSALS)
        proc.local_503 = False  # Darkbloom is itself again
        self.assertTrue(mac.run(3600, until=mac.holding), mac.app.detail)
        self.assertIs(db.proc, proc, 'restarted although a reload would have worked')
        self.assertEqual([m for _, m in db.local_loads], [GEMMA])
        self.assertLess(mac.clock.now - dropped_at, 8 * 60)
        self.assertEqual([e for e in mac.events(('manager',)) if 'turned the reload' in e[3]], [])
        self.assertEqual(mac.errors, [])


class NoTemperatureSensorsTests(Regression):
    """Sep 30 field report: Manager on said "Waiting for current hardware readings", then
    "Optimizer could not start". The telemetry helper read only M5 temperature keys, so an
    M1-M4 Mac sent null CPU and GPU temperatures, and every move waited for them. Memory
    readings stay required; without temperatures macOS's thermal state is the heat guard."""

    def status(self, mac, seconds):
        mac.run(seconds)
        automatic = self.card(mac)
        return automatic.get('phase'), automatic.get('detail')

    def test_manager_on_holds_a_model_without_temperature_sensors(self):
        mac = self.mac(temperatures=False, **HARDWARE[128])
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding), mac.app.detail)
        shown = [d[2] for _, kind, d in mac.log if kind == 'status'] + [self.card(mac)['detail']]
        self.assertFalse([d for d in shown if 'hardware readings' in (d or '')], shown)
        self.assertEqual(mac.errors, [])

    def test_thermal_pressure_still_holds_a_mac_without_temperature_sensors(self):
        mac = self.mac(temperatures=False)
        mac.thermal = 'Serious'
        self.assertIsNone(mac.ui_on())
        self.assertEqual(
            self.status(mac, 60),
            ('waiting', 'The Mac is hot. Holding the current model until temperatures settle.'),
        )
        mac.thermal = 'Nominal'
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding), mac.app.detail)
        self.assertEqual(mac.errors, [])

    def test_no_temperatures_and_no_thermal_state_still_waits(self):
        mac = self.mac(temperatures=False)
        mac.thermal = 'Unavailable'  # what the collector reports for a stale helper
        self.assertIsNone(mac.ui_on())
        self.assertEqual(
            self.status(mac, 60), ('waiting', 'Waiting for current hardware readings.')
        )
        mac.thermal = 'Fair'
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding), mac.app.detail)
        self.assertEqual(mac.errors, [])


if __name__ == '__main__':
    unittest.main()


class BusyPickTests(Regression):
    """B26 (two automatic `action · models` reports, Sep 29-30, a Mac under the manager): a pick
    made while the manager was changing models was refused with "Wait for the current operation
    to finish, or cancel the queued switch first." (no queued switch existed) and counted as a
    problem to report; a pick under the manager read Off until it landed."""

    def try_pick(self, mac, model):
        """Model controls: the status the page reads, then Switch/Start on `model`, as it sends
        it. Returns (the refusal or None, that status)."""
        import uuid

        o = mac.app
        view = o.manual_snapshot()
        body = {
            'action': 'select',
            'requestId': str(uuid.uuid4()),
            'model': model,
            'expectedProvider': view['providerControl'].get('version') or '',
            'expectedSession': view.get('session') or '',
            'verifyRuntime': False,
        }
        try:
            o.manual_action(body, 'mac')
        except ValueError as error:
            return error, view
        return None, view

    def test_a_pick_while_the_manager_restarts_the_model_says_so_and_is_not_a_problem(self):
        # A session the network sends no work: the stall ladder has the manager restart gemma
        # (NoWorkSessionTests). The user taps Switch while that restart runs.
        mac = self.mac(refused_sessions=1)
        mac.network.demand = {GEMMA: (60, 100)}
        self.assertIsNone(mac.ui_on())
        o, seen = mac.app, []
        switch = o.switch

        def watched(*args):
            if not seen:
                seen.append(self.try_pick(mac, QWEN))
            return switch(*args)

        o.switch = watched
        self.assertTrue(mac.run(3600, until=lambda: bool(seen)), 'no restart')
        o.switch = switch
        error, view = seen[0]
        self.assertIsInstance(error, manager.Busy)
        self.assertEqual(error.code, 'busy')  # the collector's 409: the page doesn't report it
        self.assertEqual(
            str(error),
            'The Manager is restarting %s. You can pick a model when it finishes.' % label(GEMMA),
        )
        self.assertEqual((view['busyKind'], view['switchingBy']), ('switch', 'manager'))
        self.assertEqual(view['switchingModel'], GEMMA)
        self.assertEqual(view['busyReason'], str(error))
        for row in view['models']:
            self.assertFalse(row['canSwitch'])
            self.assertEqual(row['switchReason'], str(error))
        # Once it's done, the same pick goes through.
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        self.assertIsNone(mac.ui_select(QWEN))
        self.assertEqual(mac.errors, [])

    def test_a_pick_under_the_manager_stays_managed_until_it_is_the_pin(self):
        mac = self.mac()
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        self.assertIsNone(mac.ui_select(QWEN))
        view = mac.app.manual_snapshot()
        # The backend reads Off (observe) until the switch lands; the pick says it's the Manager's.
        self.assertEqual(view['managerPick'], QWEN)
        self.assertEqual(mac.control_view()['manager']['pick'], QWEN)
        self.assertIn('becomes your pick', view['detail'])
        self.assertNotIn('Automatic switching is paused', view['detail'])
        # A second pick meanwhile waits for the first, and says which.
        error, again = self.try_pick(mac, GPT)
        self.assertIsInstance(error, manager.Busy)
        self.assertIn('Your switch to %s is' % QWEN, str(error))
        self.assertEqual(again['busyReason'], str(error))
        pinned = lambda: (mac.app.state.get('manager') or {}).get('home', {}).get('model') == QWEN
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: mac.holding() and pinned()))
        self.assertIsNone(mac.control_view()['manager']['pick'])
        self.assertIsNone(mac.app.manual_snapshot()['managerPick'])
        self.assertEqual(mac.control_view()['automatic']['mode'], 'on')


BUSY = 'Darkbloom was busy with %s, so it took no command from BloomGauge. Nothing changed.'


class LockBusyTests(Regression):
    """1.64 (Darkbloom's Slack, Oct 22: "Error: lockBusy(reason: another update operation owns
    the lock"): while another live process holds Darkbloom's update lock (its own update or
    watchdog, or a start, stop, restart or switch run elsewhere), every lifecycle command exits
    at once and changes nothing, `--force` too. BloomGauge counts it as nothing sent: no failed
    switch, no hold on the model, no charge to the restart budget, the holder named in plain
    words, and its own moves try again 1, 2, 4 minutes later (a restore every minute)."""

    def automatic(self, mac, since):
        """The restart budget's automatic attempts since `since` (None without the budget)."""
        budget = getattr(mac.app, 'guardian_budget', None)
        if budget is None:
            return None
        with budget.lock:
            return [a for a in budget.state['attempts']
                    if a['at'] >= since and a.get('kind') != 'manual']  # fmt: skip

    def starts(self, mac, since):
        # The Manager's change of models is a `darkbloom switch` (1.64); a restore is a start.
        return [round(at - since) for at, argv in mac.darkbloom.bloomgauge_commands(since)
                if argv[0] in ('start', 'switch')]  # fmt: skip

    def test_a_pick_while_darkbloom_updates_itself_says_so_and_changes_nothing(self):
        mac = self.mac()
        db = mac.darkbloom
        db.hold_update_lock('background-auto-update')
        since = mac.clock.now
        self.assertIsNone(mac.ui_select(QWEN))
        mac.run(120)
        result = mac.app.state['manualResult']
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(result['detail'], BUSY % 'its automatic update')
        self.assertEqual(result['refusal']['code'], 'darkbloom-busy')
        self.assertEqual(result['refusal']['operation'], 'background-auto-update')
        self.assertNotIn('lastSwitchFailure', mac.app.state)
        kinds = [e[1] for e in mac.events() if e[0] >= since]
        self.assertEqual(kinds, ['switching', 'switch-deferred'])
        self.assertEqual((len(db.lock_refusals), len(self.starts(mac, since))), (1, 1))
        self.assertEqual(mac.raw()['advertised_models'], [GEMMA])
        db.release_update_lock()
        self.assertIsNone(mac.ui_select(QWEN))
        mac.run(600)
        self.assertEqual(mac.app.state['manualResult']['status'], 'completed')
        self.assertEqual(mac.raw()['advertised_models'], [QWEN])
        self.assertFalse(any('--force' in argv for _, argv in db.bloomgauge_commands(since)))
        self.assertEqual(mac.errors, [])

    def test_the_manager_s_restore_tries_every_minute_and_lands_once_the_lock_is_free(self):
        mac = self.mac(initial='drained')
        db = mac.darkbloom
        db.hold_update_lock('watchdog-health', seconds=760)
        since = mac.clock.now
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(1800, until=mac.holding))
        tries = self.starts(mac, since)
        self.assertEqual([round(at - since) for at, _ in db.lock_refusals], tries[:-1])
        self.assertGreaterEqual(len(tries), 3)
        self.assertEqual({b - a for a, b in zip(tries, tries[1:])}, {manager.RESTORE_RETRY_SECONDS})
        self.assertLess(tries[-1] - 760, 2 * manager.RESTORE_RETRY_SECONDS)
        details = [d[2] for at, kind, d in mac.log if kind == 'status' and at >= since]
        self.assertTrue(any(BUSY % 'its watchdog' in d for d in details), details)
        self.assertEqual(mac.events(('failed',)), [])
        self.assertNotIn('lastSwitchFailure', mac.app.state)
        self.assertFalse(any('--force' in argv for _, argv in db.bloomgauge_commands(since)))
        attempts = self.automatic(mac, since)
        if attempts is not None:  # only the restore that went out counts
            self.assertEqual([round(a['at'] - since) for a in attempts], tries[-1:])
        self.assertEqual(mac.errors, [])

    def test_a_trial_s_way_home_waits_1_2_4_minutes_while_darkbloom_is_busy(self):
        import uuid

        mac = self.mac(version='0.9.16')
        db, o = mac.darkbloom, mac.app
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        mac.refresh_ui()
        view = o.manual_snapshot()
        body = {'action': 'select', 'requestId': str(uuid.uuid4()), 'model': QWEN,
                'expectedProvider': view['providerControl'].get('version') or '',
                'expectedSession': view.get('session') or '', 'verifyRuntime': False,
                'trialHours': 1}  # fmt: skip
        self.assertIsNone(mac.act('select', lambda: o.manual_action(body, 'mac')))
        trip = lambda: (o.state.get('manager') or {}).get('excursion')
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: trip() is not None))
        mac.run(manager.trial_until(trip()) - mac.clock.now - 60)
        db.hold_update_lock('provider-lifecycle', seconds=400)  # a start run in Terminal
        since = mac.clock.now
        home = lambda: mac.raw().get('advertised_models') == [GEMMA] and mac.serving()
        self.assertTrue(mac.run(3600, until=home))
        tries = self.starts(mac, since)
        self.assertEqual([round(at - since) for at, _ in db.lock_refusals], tries[:-1])
        self.assertEqual([b - a for a, b in zip(tries, tries[1:])], [60, 120, 240])
        details = [d[2] for at, kind, d in mac.log if kind == 'status' and at >= since]
        self.assertIn(BUSY % 'another start, stop or restart', details)
        self.assertTrue(any('Gemma 4 26B must wait: the last move could not start' in d
                            for d in details), details)  # fmt: skip
        self.assertEqual(mac.events(('failed',)), [])
        self.assertNotIn('lastSwitchFailure', o.state)
        attempts = self.automatic(mac, since)
        if attempts is not None:
            self.assertEqual([round(a['at'] - since) for a in attempts], tries[-1:])
        self.assertEqual(mac.errors, [])

    def test_stop_and_on_say_why_and_send_nothing_more(self):
        mac = self.mac()
        db = mac.darkbloom
        db.hold_update_lock('provider-model-switch')
        since = mac.clock.now
        self.assertIsNone(mac.ui_provider('provider-stop'))
        result = mac.app.state['providerResult']
        self.assertEqual((result['status'], result['detail']), ('refused', BUSY % 'a model switch'))
        self.assertEqual(result['refusal']['code'], 'darkbloom-busy')
        self.assertIsNotNone(db.proc)
        db.release_update_lock()
        self.assertIsNone(mac.ui_provider('provider-stop'))
        mac.run(60)
        self.assertIsNone(db.proc)
        # On starts the stopped Mac: refused while Darkbloom updates itself, said once, and the
        # Manager stays off until you turn it on again.
        db.hold_update_lock('background-auto-update')
        since = mac.clock.now
        self.assertIsNone(mac.ui_on())
        mac.run(600)
        self.assertEqual(mac.app.state['providerResult']['detail'], BUSY % 'its automatic update')
        self.assertEqual((len(db.lock_refusals), len(self.starts(mac, since))), (2, 1))  # Stop, On
        self.assertEqual(mac.control_view()['automatic']['mode'], 'manual')
        db.release_update_lock()
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        self.assertEqual(mac.errors, [])


# ---- Darkbloom Autopilot (provider 0.9.15 / 0.9.16) --------------------------------------
#
# The fake runs Darkbloom as shipped (fake_darkbloom's docstring; work/autopilot-2026-10-01/
# SHIPPED.md). The rules these journeys hold BloomGauge to (BK Main, Oct 1):
# - enrolled, in any phase: no `start --model` and no `switch` (0.9.16 accepts `start --model`
#   on an enrolled Mac, so only BloomGauge's own guard keeps it out);
# - never `--autopilot`, `--no-autopilot` or `--force`;
# - an enrolled Mac is started or revived only with `darkbloom restart`;
# - Darkbloom 0.9.15: no CLI command at all (its state-file decode bug) and CANT_TAKE_COMMANDS;
# - shadow, waiting, paused: Guardian may keep the saved model warm (a reload of that model, a
#   restart); active, transitioning, recovering: Autopilot owns residency (no model loads; only
#   reviving a dead provider and a no-work nudge);
# - not enrolled: unchanged.
# `refusal_code` reads S1a's refusals (autopilot.AutopilotOwns, DarkbloomCantTakeCommands).

CANT_TAKE_COMMANDS = (  # BK Guardian's text (autopilot.CANT_TAKE_TEXT)
    'Darkbloom 0.9.15 can’t take commands from other apps. 0.9.16 fixes this and installs '
    'automatically.'
)
LIFECYCLE = ('start', 'stop', 'restart', 'switch', 'autopilot')


def refusal_code(error):
    """The code of a refusal (S1a: `{code: 'autopilot', phase, choices}` or
    `{code: 'darkbloom-0.9.15'}`), from an exception's `code`, `payload` or first argument."""
    for value in (getattr(error, 'code', None), getattr(error, 'payload', None), *getattr(error, 'args', ())[:1]):
        if isinstance(value, dict):
            value = value.get('code')
        if isinstance(value, str) and value in ('autopilot', 'darkbloom-0.9.15'):
            return value
    return None


class AutopilotTests(unittest.TestCase):
    """BloomGauge never fights Darkbloom Autopilot (v0.9.15 / v0.9.16)."""

    maxDiff = None

    def launch(self, phase='shadow', version='0.9.16', **spec):
        """An enrolled Mac (autopilot_mac), then BloomGauge opens on it."""
        mac = autopilot_mac(phase, version=version, **spec)
        return self.opened(mac)

    def plain(self, version='0.9.16', **spec):
        """A Mac that isn't enrolled, BloomGauge opened on it."""
        return self.opened(user_mac(version=version, **spec))

    def opened(self, mac):
        mac.restart_budget = BUDGET  # as the collector attaches it
        self.addCleanup(mac.stop)
        self.launched_at = mac.clock.now
        mac.launch()
        mac.run(120)
        return mac

    def enrollment(self, mac):
        return parse_toml(mac.darkbloom.config_path().read_text()).get(AP_SECTION)

    def commands(self, mac, since=None, kinds=LIFECYCLE):
        """BloomGauge's own darkbloom commands that change what runs (argv without the binary)."""
        return [(at, argv) for at, argv in mac.darkbloom.bloomgauge_commands(since) if argv[:1] and argv[0] in kinds]

    def shown(self, mac):
        """Every text BloomGauge showed: statuses, refusals, events, the cards."""
        texts = [d[2] or '' for _, kind, d in mac.log if kind == 'status']
        texts += [str(d) for _, kind, d in mac.log if kind.endswith('-refused')]
        texts += [e[3] or '' for e in mac.events()]
        try:
            texts.append(mac.control_view()['automatic'].get('detail') or '')
            texts.append(mac.app.manual_snapshot().get('detail') or '')
        except Exception as error:  # the views must not raise either
            texts.append(repr(error))
        return texts

    def try_pick(self, mac, model):
        """Switch/Start on `model` in the model controls: the refusal (an exception) or None."""
        import uuid

        mac.refresh_ui()
        view = mac.app.manual_snapshot()
        body = {
            'action': 'select',
            'requestId': str(uuid.uuid4()),
            'model': model,
            'expectedProvider': view['providerControl'].get('version') or '',
            'expectedSession': view.get('session') or '',
            'verifyRuntime': False,
        }
        try:
            mac.app.manual_action(body, 'mac')
        except Exception as error:
            return error
        mac.join()
        return None

    def assert_hands_off(self, mac, since, allowed=()):
        """No model command since `since` (only `allowed` kinds, e.g. a revival's restart), no
        Autopilot or force flag ever, no failure event, no error in the app's loops."""
        self.assertEqual(mac.errors, [], 'the app loops raised')
        sent = [argv for _, argv in self.commands(mac, since) if argv[0] not in allowed]
        self.assertEqual(sent, [], 'BloomGauge sent a model command while enrolled')
        flags = [argv for _, argv in mac.darkbloom.bloomgauge_commands()
                 if {'--autopilot', '--no-autopilot', '--force'} & set(argv)]
        self.assertEqual(flags, [], 'an Autopilot or force flag')
        self.assertEqual([e for e in mac.events(('failed',)) if e[0] >= since], [], 'a failure event')

    # -- enrolled: hands off ------------------------------------------------------------------

    def test_shadow_with_the_manager_on_for_a_day_sends_no_start_or_switch(self):
        """Prod runs shadow. On 0.9.16 Darkbloom would accept `start --model` on an enrolled Mac
        (it stays enrolled, rewrites enabled_models and the revision, drains and restarts), so
        only BloomGauge's own guard keeps the day free of them: a warm-pool load of another
        advertised model, a quiet stretch with Darkbloom's idle unloads, a crash that Darkbloom's
        watchdog relaunches."""
        mac = self.launch('shadow')
        db = mac.darkbloom
        before = self.enrollment(mac)
        since = mac.clock.now
        mac.ui_on()  # accepted or refused (S1a offers the Autopilot choice): no command either way
        mac.run(6 * 3600)
        self.assertIsNone(db.warm_pool_load(GPT))  # shadow-enrolled Macs still get warm-pool loads
        mac.run(3 * 3600)
        db.traffic_seconds = None  # quiet: the saved idle policy still unloads in shadow
        mac.run(3 * 3600)
        self.assertTrue([u for u in db.unloads if u[0] >= since], 'no idle unload in shadow')
        db.traffic_seconds = 60
        db.crash(relaunch_after=300)
        mac.run(12 * 3600)
        self.assertEqual(db.phase(), 'shadow')
        self.assert_hands_off(mac, since, allowed=('restart',))
        self.assertEqual(self.enrollment(mac), before, 'the enrollment changed')

    def test_enrolling_mid_run_steps_back_within_a_tick_without_a_pause_or_failure(self):
        mac = self.plain()
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        db = mac.darkbloom
        db.coordinator_autopilot = 'shadow'
        db.enroll()  # in Terminal: hashing, a drain, a restart on the enrolled set
        enrolled = mac.clock.now
        mac.run(15)  # one control tick
        self.assertIn('Autopilot', ' '.join(self.shown(mac)[-3:] + [mac.app.detail or '']))
        mac.run(2 * 3600)
        self.assert_hands_off(mac, enrolled)
        self.assertEqual([e for e in mac.events(('paused',)) if e[0] >= enrolled], [], 'paused')
        with mac.app.lock:
            self.assertEqual(mac.app.state['mode'], 'demand', 'the Manager was turned off')

    def autopilot_swap(self, mac):
        """In active mode Autopilot replaces gemma with qwen (demand), once gemma has dwelt 30
        minutes and idled a minute. Returns the time it finished."""
        db = mac.darkbloom
        mac.run(1900)
        db.traffic_seconds = None
        mac.run(120)
        command = db.ap_command(load=QWEN, unload=[GEMMA], reason='demand')
        self.assertEqual(command['status'], 'started', command)
        mac.run(120)
        self.assertEqual((command['status'], mac.raw()['warm_models']), ('succeeded', [QWEN]), command)
        db.traffic_seconds = 60
        return mac.clock.now

    def check_swap_left_alone(self, mac, swapped):
        db = mac.darkbloom
        mac.run(2 * 3600)
        self.assert_hands_off(mac, self.launched_at)
        # Active Autopilot owns residency: no load of BloomGauge's, before the swap or after.
        self.assertEqual(db.local_loads, [], 'a local load under active Autopilot')
        self.assertIn(QWEN, mac.raw()['warm_models'])
        self.assertEqual([e for e in mac.events(('recovered', 'switched')) if e[0] >= swapped], [])
        with mac.app.lock:
            home = (mac.app.state.get('manager') or {}).get('home') or {}
        self.assertNotEqual(home.get('model'), QWEN, 'Autopilot’s load became a pin')

    def test_an_autopilot_swap_in_active_mode_is_not_undone(self):
        mac = self.launch('active')
        mac.ui_on()
        self.check_swap_left_alone(mac, self.autopilot_swap(mac))

    def test_active_autopilot_on_an_enrolled_pair_gets_no_local_load(self):
        """On 0.9.15 the launch agent lists the enrolled set; with two models downloaded on a
        128 GB Mac that is a pair that fits, and BloomGauge's pre-warm (tick_prewarm, which runs
        before Guardian's step-back) loaded its cold member through the local endpoint while
        Autopilot owned residency (local requests bypass Autopilot). No CLI command either way."""
        mac = self.launch('active', version='0.9.15', downloaded=(GEMMA, QWEN), **HARDWARE[128])
        mac.ui_on()
        mac.run(1800)
        self.assertEqual(mac.darkbloom.local_loads, [], 'a local load under active Autopilot')
        self.check_swap_left_alone(mac, self.autopilot_swap(mac))

    def test_disabling_autopilot_mid_run_chains_no_start(self):
        """`darkbloom autopilot disable` edits provider.toml; Darkbloom keeps advertising the
        whole set until a restart. BloomGauge must not jump in with a start of its own (S2a:
        "Pick one model in Model controls to finish"); the user's pick then works."""
        mac = self.launch('shadow')
        db = mac.darkbloom
        mac.ui_on()
        mac.run(1800)
        since = mac.clock.now
        self.assertEqual(db.user_run('autopilot', 'disable').returncode, 0)
        mac.run(3600)
        self.assertEqual(db.phase(), 'off')
        self.assertEqual(len(mac.raw()['advertised_models']), 4)
        self.assert_hands_off(mac, since)
        self.assertIsNone(mac.ui_select(GEMMA))
        mac.run(900)
        self.assertEqual(mac.raw()['advertised_models'], [GEMMA])
        self.assertFalse(self.enrollment(mac)['enabled'])

    NOTICE = 'Darkbloom is still offering 4 models. Pick one model in BloomGauge’s model controls.'

    def send_on(self, mac):
        """Manager on sent as a page would send it, whatever the card said (a stale page, the
        API): the refusal's words, or None once accepted."""
        import uuid

        mac.refresh_ui()
        view = mac.app.automatic_control.snapshot()
        body = {'action': 'set-automatic', 'enabled': True, 'requestId': str(uuid.uuid4()),
                'expectedControl': view['controlVersion']}
        if view.get('providerVersion'):
            body['expectedProvider'] = view['providerVersion']
        if view.get('firstPlan'):
            available = [m['id'] for m in view['models'] if m.get('available')]
            saved = [m for m in view.get('selected') or [] if m in available]
            body['models'] = list(dict.fromkeys([view['currentModel']] + (saved or available)))[:16]
            body['demandPolicy'] = dict(view['demandPolicy'])
        try:
            mac.app.automatic_control.action(body, 'mac')
        except ValueError as error:
            return str(error)
        mac.join()
        return None

    def assert_pick_first_then_manager(self, mac, since):
        """The card refuses On with the notice, nothing is sent or left to block later, and the
        pick it asks for lets the Manager through."""
        card = mac.control_view()['automatic']
        self.assertFalse(card['canEnable'], card)
        self.assertEqual(card.get('blocker'), {'code': 'wider-list', 'action': 'controller'})
        self.assertEqual(card['detail'], self.NOTICE)
        self.assertNotIn('takeover', card)
        before = mac.control_view()['operation']
        # Refused up front, not accepted and then blocked.
        self.assertEqual(self.send_on(mac), self.NOTICE)
        mac.run(600)
        self.assertEqual(mac.control_view()['operation'], before)  # no On was taken to block later
        self.assertEqual(mac.app.state['mode'], 'observe')
        self.assert_hands_off(mac, since)
        self.assertIsNone(mac.ui_select(GEMMA))  # the pick the card asks for
        mac.run(900)
        self.assertEqual(mac.raw()['advertised_models'], [GEMMA])
        self.assertTrue(mac.control_view()['automatic']['canEnable'])
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        self.assertEqual(mac.app.state['mode'], 'demand')
        self.assertEqual(mac.raw()['advertised_models'], [GEMMA])

    def test_manager_on_after_turning_autopilot_off_says_to_pick_one_model_first(self):
        """Jason, 1.61.0: Autopilot turned off, then the Manager's Confirm. On was accepted and
        blocked a minute later ("The saved plan, provider or account changed. Review it before
        resuming.") and Manual said nothing. Darkbloom keeps offering Autopilot's whole set until
        its next start while the launch agent names one model, and the Manager holds one model or
        a pair. The card says so before On is sent, as it does for three configured models."""
        mac = self.launch('shadow')
        since = mac.clock.now
        self.assertEqual(mac.darkbloom.user_run('autopilot', 'disable').returncode, 0)
        mac.run(120)
        self.assertEqual(len(mac.raw()['advertised_models']), 4)
        self.assert_pick_first_then_manager(mac, since)

    def test_a_saved_plan_gets_the_same_notice_after_autopilot_is_turned_off(self):
        """The Manager was on before: its plan is saved, so On resumes it. Same Darkbloom, same
        notice (no takeover: the launch agent names a model the plan holds)."""
        mac = self.plain()
        mac.ui_on()
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        self.assertIsNone(mac.ui_off())
        db = mac.darkbloom
        db.coordinator_autopilot = 'shadow'
        db.enroll()
        mac.run(600)
        since = mac.clock.now
        self.assertEqual(db.user_run('autopilot', 'disable').returncode, 0)
        mac.run(120)
        self.assertEqual(len(mac.raw()['advertised_models']), 4)
        self.assertTrue(mac.control_view()['hasSavedPlan'])
        self.assert_pick_first_then_manager(mac, since)

    def test_paused_autopilot_freezes_the_models_and_gets_no_command(self):
        mac = self.launch('paused')
        db = mac.darkbloom
        before = self.enrollment(mac)
        since = mac.clock.now
        mac.ui_on()
        db.traffic_seconds = None
        mac.run(3 * 3600)
        self.assertEqual(mac.raw()['warm_models'], [GEMMA], 'paused residency is frozen (no idle unload)')
        self.assertEqual(db.warm_pool_load(GPT), 'model_autopilot_requires_explicit_command')
        mac.run(3 * 3600)
        self.assertEqual(db.phase(), 'paused')
        self.assert_hands_off(mac, since, allowed=('restart',))  # paused: only a revival
        self.assertEqual(self.enrollment(mac), before)

    def test_a_lost_lease_falls_back_to_waiting_and_gets_no_start_or_switch(self):
        mac = self.launch('active')
        db = mac.darkbloom
        mac.ui_on()
        mac.run(600)
        since = mac.clock.now
        db.lose_lease()
        mac.run(60)
        self.assertEqual(db.phase(), 'waiting')
        db.traffic_seconds = None  # waiting keeps the idle policy too
        mac.run(2 * 3600)
        db.traffic_seconds = 60
        db.coordinator_autopilot = 'active'
        mac.run(60)
        self.assertEqual(db.phase(), 'active')
        mac.run(1800)
        self.assert_hands_off(mac, since, allowed=('restart',))
        self.assertEqual([argv for _, argv in self.commands(mac, since, ('start', 'switch'))], [])

    # -- enrolled: what the user does in BloomGauge ---------------------------------------

    def test_a_pick_while_enrolled_is_refused_before_any_command(self):
        mac = self.launch('shadow')
        before = self.enrollment(mac)
        since = mac.clock.now
        error = self.try_pick(mac, QWEN)
        mac.run(600)
        self.assertEqual(refusal_code(error), 'autopilot', repr(error))
        self.assertEqual(self.commands(mac, since), [])
        self.assertEqual(self.enrollment(mac), before)

    def test_start_on_an_enrolled_stopped_mac_uses_restart(self):
        mac = self.launch('shadow', initial='stopped')
        db = mac.darkbloom
        before = self.enrollment(mac)
        since = mac.clock.now
        self.assertIsNone(mac.ui_provider('provider-start'))
        mac.run(600)
        self.assertEqual([argv[0] for _, argv in self.commands(mac, since)], ['restart'])
        self.assertTrue(db.running())
        self.assertEqual(len(mac.raw()['advertised_models']), 4)
        self.assertEqual(self.enrollment(mac), before)

    def try_on(self, mac):
        """Manager on as the Optimizer page sends it (Mac.ui_on): (the refusal or None, card)."""
        import uuid

        mac.refresh_ui()
        view = mac.app.automatic_control.snapshot()
        card = view['automatic']
        if not card.get('canEnable'):
            return None, card
        body = {'action': 'set-automatic', 'enabled': True, 'requestId': str(uuid.uuid4()),
                'expectedControl': view['controlVersion']}
        if view.get('providerVersion'):
            body['expectedProvider'] = view['providerVersion']
        if view.get('firstPlan'):
            available = [m['id'] for m in view['models'] if m.get('available')]
            saved = [m for m in view.get('selected') or [] if m in available]
            body['models'] = list(dict.fromkeys([view['currentModel']] + (saved or available)))[:16]
            body['demandPolicy'] = dict(view['demandPolicy'])
        try:
            mac.app.automatic_control.action(body, 'mac')
        except Exception as error:
            return error, card
        mac.join()
        return None, card

    def test_manager_on_while_enrolled_is_refused_with_the_choice(self):
        mac = self.launch('shadow')
        since = mac.clock.now
        error, card = self.try_on(mac)
        code = refusal_code(error) or (card.get('blocker') or {}).get('code')
        self.assertEqual(code, 'autopilot', (card, repr(error)))
        mac.run(600)
        self.assertEqual(self.commands(mac, since), [])

    # -- Darkbloom 0.9.15 ---------------------------------------------------------------------

    def test_darkbloom_0_9_15_gets_no_command_and_says_why(self):
        """0.9.15 can't decode its own daemon-state: every drain-controlled command fails
        without --force (which would interrupt work), its restart never confirms. Manager On, a
        pick, a crash: BloomGauge sends nothing and says why."""
        mac = self.plain(version='0.9.15')
        db = mac.darkbloom
        self.assertTrue(db.decode_bug())
        since = self.launched_at
        refused = mac.ui_on()  # S1a refuses On here: the Manager could not move anything
        self.assertIn(refused, (None, CANT_TAKE_COMMANDS))
        mac.run(600)
        error = self.try_pick(mac, QWEN)
        self.assertEqual(refusal_code(error), 'darkbloom-0.9.15', repr(error))
        mac.run(1800)
        db.crash()
        mac.run(3600)
        self.assertEqual(self.commands(mac, since), [])
        self.assertEqual([argv for _, argv in db.bloomgauge_commands() if '--force' in argv], [])
        self.assertTrue(any(CANT_TAKE_COMMANDS in text for text in self.shown(mac)), self.shown(mac)[-5:])
        self.assertEqual(mac.errors, [])

    def test_the_0_9_15_watchdog_rollback_is_waited_out(self):
        """Oct 1 18:08-18:25 on Andrew's Mac: Darkbloom auto-updated to 0.9.15, whose watchdog
        can't read the state file, so it restarted the healthy provider three times (~5 min
        apart) and rolled back to 0.9.14. BloomGauge stays out of it (no command, no --force, no
        storm) and holds gemma again on 0.9.14."""
        mac = self.plain(version='0.9.14')
        db = mac.darkbloom
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        since = mac.clock.now
        db.self_update('0.9.15', rollback_to='0.9.14')
        self.assertTrue(mac.run(3600, until=lambda: db.quarantine is not None))
        on_0915 = [at for at, argv in self.commands(mac, since)]
        self.assertEqual(on_0915, [], 'a command while 0.9.15 ran')
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding), mac.app.detail)
        self.assertEqual(db.version, '0.9.14')
        log = (mac.home / '.darkbloom/watchdog.log').read_text()
        self.assertIn('quarantined v0.9.15 and restored verified predecessor v0.9.14', log)
        starts = [at for at, argv in self.commands(mac, since, ('start', 'restart'))]
        for at in starts:
            self.assertLessEqual(len([x for x in starts if at <= x < at + 3600]), STARTS_PER_HOUR)
        self.assertEqual([argv for _, argv in db.bloomgauge_commands() if '--force' in argv], [])
        self.assertEqual(mac.errors, [])

    # -- the fake itself (so the journeys above test BloomGauge, not a lenient fake) -------------

    def test_the_fake_darkbloom_matches_0_9_15_and_0_9_16(self):
        for version, refuses in (('0.9.15', True), ('0.9.16', False)):
            with self.subTest(version=version):
                mac = autopilot_mac('shadow', version=version, drain_bug=False)
                self.addCleanup(mac.stop)
                db = mac.darkbloom
                raw = mac.raw()
                key = 'autopilot' if refuses else 'autopilot_state'
                self.assertEqual((raw['autopilot_phase'], raw[key]['enabled'], raw[key]['observe_only']),
                                 ('shadow', True, True))
                self.assertNotIn('autopilot_state' if refuses else 'autopilot', raw)
                self.assertEqual(len(raw['advertised_models']), 4)
                self.assertEqual(raw['warm_models'], [GEMMA])  # the saved selection preloads
                revision = self.enrollment(mac)['revision']
                result = db.user_run('start', '--model', QWEN)
                if refuses:
                    self.assertEqual(result.returncode, 64)
                    self.assertIn('use --no-autopilot with --model for a manual selection.', result.stderr)
                    self.assertEqual(self.enrollment(mac)['revision'], revision)
                else:  # accepted: still enrolled, new selection and revision, a restart
                    self.assertEqual(result.returncode, 0, result.stderr)
                    section = self.enrollment(mac)
                    self.assertTrue(section['enabled'])
                    self.assertNotEqual(section['revision'], revision)
                    backend = parse_toml(db.config_path().read_text())['backend']
                    self.assertEqual(backend['enabled_models'], [QWEN])
                    self.assertEqual(db.phase(), 'waiting')  # the new revision dropped the lease
                result = db.user_run('switch', '--model', GPT)
                self.assertEqual(result.returncode, 64)
                self.assertIn('Autopilot owns model selection.', result.stderr)
                self.assertEqual(db.user_run('restart').returncode, 0)
                self.assertTrue(self.enrollment(mac)['enabled'])
                self.assertEqual(db.user_run('autopilot', 'disable').returncode, 0)
                mac.sleep(30)
                self.assertEqual(db.phase(), 'off')
                self.assertEqual(db.user_run('start', '--no-autopilot', '--model', GEMMA).returncode, 0)
                self.assertEqual(mac.raw()['advertised_models'], [GEMMA])

    def test_the_fake_darkbloom_0_9_15_decode_bug(self):
        mac = autopilot_mac('shadow', version='0.9.15')
        self.addCleanup(mac.stop)
        db = mac.darkbloom
        drain = 'does not expose graceful-drain control'
        for args, text in ((('stop',), drain), (('restart',), drain),
                           (('start', '--no-autopilot', '--model', GEMMA), drain),
                           (('switch', '--model', GEMMA), 'No fresh live provider identity')):
            result = db.user_run(*args)
            self.assertEqual(result.returncode, 64, args)
            self.assertIn(text, result.stderr)
        self.assertTrue(db.running())
        self.assertIsNone(json.loads(db.user_run('autopilot', 'status', '--json').stdout)['live'])
        older = user_mac(version='0.9.14')
        self.addCleanup(older.stop)
        result = older.darkbloom.user_run('start', '--no-autopilot', '--model', GEMMA)
        self.assertEqual(result.returncode, 64)
        self.assertIn("Unknown option '--no-autopilot'", result.stderr)
        self.assertNotIn('autopilot_phase', older.raw())

    def test_the_fake_darkbloom_runs_autopilot_commands_only_in_active(self):
        mac = autopilot_mac('shadow', backend_model=GEMMA)
        self.addCleanup(mac.stop)
        db = mac.darkbloom
        self.assertEqual(db.ap_command(load=QWEN)['error'], 'inactive_session')  # shadow: proposals only
        db.coordinator_autopilot = 'active'
        mac.sleep(15)
        self.assertEqual(db.phase(), 'active')
        mac.sleep(1900)
        db.traffic_seconds = None
        mac.sleep(120)
        self.assertEqual(db.ap_command(load=QWEN, unload=[GEMMA])['error'], 'pinned_model')  # [backend] model
        command = db.ap_command(load=GPT, reason='bootstrap')
        self.assertEqual(db.phase(), 'transitioning')
        self.assertEqual(mac.raw()['autopilot_operation'], {'reason': 'bootstrap', 'target': GPT, 'releasing': []})
        mac.sleep(60)
        self.assertEqual(command['status'], 'succeeded')
        self.assertEqual(mac.raw()['warm_models'], [GEMMA, GPT])
        self.assertEqual(mac.raw()['autopilot_state']['last_command_status'], 'succeeded')
        self.assertIn(GEMMA, mac.raw()['autopilot_state']['pinned_models'])
        mac.sleep(7200)
        self.assertEqual(mac.raw()['warm_models'], [GEMMA, GPT], 'active stops the idle timer')
        self.assertEqual(db.warm_pool_load(QWEN), 'model_autopilot_requires_explicit_command')


class NewDarkbloomJourney(Journey):
    """The user's whole journey on a Mac that isn't enrolled, on Darkbloom 0.9.16 (updating to
    0.9.17). Darkbloom records consent with every start (declined: enabled=false), its own
    write, never a setting of the user's; everything else must be unchanged."""

    update_to = '0.9.17'

    def check_settings(self):
        for settings in (self.before, self.after):
            for table in settings['config'].values():
                section = table.pop(AP_SECTION, None)
                if section is not None and settings is self.after:
                    self.test.assertEqual((section['enabled'], section['consent_recorded']), (False, True))
        super().check_settings()


def add_autopilot(name, spec, journey):
    def test(self):
        journey(self, spec).run().check()

    test.__name__ = 'test_' + name.replace('-', '_').replace('.', '_')
    test.__doc__ = 'Journey on the %s setup.' % name
    setattr(AutopilotTests, test.__name__, test)


add_autopilot('unenrolled-0.9.16', dict(models=[GEMMA], version='0.9.16'), NewDarkbloomJourney)
add_autopilot(
    'unenrolled-0.9.16-pair',
    dict(models=[GPT, QWEN], version='0.9.16', pin=GEMMA, **HARDWARE[128]),
    NewDarkbloomJourney,
)


class AutopilotSetupTests(SetupHarness):
    """BloomGauge's Darkbloom setup on a Mac that is already enrolled (SetupDarkbloom.enroll)."""

    def test_setup_on_an_enrolled_stopped_mac_restarts_it(self):
        """Installed, signed in, gemma downloaded, the launch agent installed, Autopilot enrolled,
        stopped. 0.9.16 would accept setup's `start --model gemma` (rewriting the startup
        selection and the revision); BloomGauge starts it with `darkbloom restart` instead."""
        self.make('no-plist')
        before = self.mac.enroll(GEMMA, version='0.9.16')
        self.settle()
        self.agree(model=GEMMA)
        view = self.finish()
        self.assertEqual(view['phase'], 'done', view.get('failure'))
        self.assertIn(['restart'], self.cli())
        self.assertEqual([c for c in self.cli() if c[:1] == ['start']], [])
        self.assertEqual(self.mac.enrollment(), before)


class ManagerOffWaitTests(CacheRefusalTests):
    """Andrew's Mac, Dec 4: the watchdog said "GPT-OSS 20B has not been ready since 8:32 AM ...
    If it is still not ready at 8:43 AM, BloomGauge restores"; the Mac got ready again, which
    cleared the watchdog's dark state but not the status line, and with the Manager off nothing
    replaced it: it stayed up all day while the Mac served. Now it goes once the Mac is ready;
    while the Mac is still dark (Keep this Mac earning's watchdog) it stays."""

    def test_manager_off_keeps_the_watchdogs_line_while_still_dark(self):
        def broken(proc, model, now, via):
            proc.load_error = {'model': model, 'message': 'model load failed', 'at': now}
            return False

        mac = self.quiet(reload_after_unload=True)
        mac.darkbloom.begin_load = broken
        unload_at = self.unloaded(mac)
        self.assertFalse(self.restored(mac, unload_at, 300)[0], mac.app.detail)
        self.assertIn('If it is still not ready at', mac.app.detail)
        with mac.app.lock:
            mac.app.state['mode'] = 'observe'
            mac.app.state.pop('requestedModel', None)
        mac.run(120)
        # Still dark: the watchdog's line is current.
        self.assertIn('If it is still not ready at', mac.app.detail)
        self.assertEqual(mac.errors, [])

    def test_only_the_watchdogs_own_line_is_cleared(self):
        mac = self.quiet()
        o, m = mac.app, mac.app.manager
        with o.lock:
            o.state['mode'] = 'observe'
        m.said_text = 'GPT-OSS 20B has not been ready since 8:32 AM.'
        cases = {
            'leftover, Mac ready': ('waiting', m.said_text, None, True),
            'still dark': ('waiting', m.said_text, m.said_text, False),
            'someone else\'s waiting line': ('waiting', 'Restoring the previous model.', None, False),
            'not waiting': ('observing', m.said_text, None, False),
        }
        for name, (status, detail, dark, cleared) in cases.items():
            with self.subTest(name):
                m.said_text = 'GPT-OSS 20B has not been ready since 8:32 AM.'
                m.dark_text = dark
                o.status, o.detail = status, detail
                o.clear_manager_wait()
                self.assertEqual(o.detail != detail, cleared, o.detail)
