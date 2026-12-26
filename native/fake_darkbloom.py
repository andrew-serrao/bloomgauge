"""A fake Darkbloom 0.9.10 and a simulated Mac for end-to-end manager tests (test only).

BloomGauge's real Optimizer, manager, manual controls and On/Off control run unchanged
against a temporary HOME: the launch agent plist, provider.toml, daemon-state.json and
local.json are real files, and every `darkbloom`/`launchctl`/`pmset`/`sudo` call goes
through `FakeDarkbloom.run` (the Optimizer's `runner`). Time is virtual (`Clock`): the
app loop, the provider and every wait in a worker (`stop.wait`) advance it, so hours of
provider behaviour run in seconds.

What the fake does, from the 0.9.10 RC source (Layr-Labs/d-inference provider-swift):
- `darkbloom start` (StartCommand+Daemon.launchDaemon): keeps only downloaded, runtime-
  eligible `--model`s ("No models selected." otherwise); `--idle-timeout N` is written to
  provider.toml (setIdleUnloadMinutes); stages `[backend] enabled_models` and restores the
  exact previous file if the drain setup fails (ProviderModelSelection.withReplacement);
  drains the running provider (ServiceDrain: 600 s deadline + 10 s; a killed CLI leaves it
  drained and disabled), stops it and rewrites the plist with its own argv
  (LaunchAgent.serviceProgramArguments: --coordinator-url, --config only when given,
  --model..., then --local-endpoint --port --bind [--no-auth] with defaults 8000 and
  127.0.0.1) and only allow-listed environment variables (passthroughEnvKeys).
- The launchd child (`start --foreground`) serves provider.toml's enabled_models when that
  key exists (usesPinnedModelSelection; an empty list: every local model), else the plist's
  --model list, else every local model; a legacy config path is copied to
  ~/.config/darkbloom (migrateConfigIfNeeded).
- Startup preload (ProviderLoop+StartupPreload): preload_models, else the previously
  loaded set plus the selection; registration waits up to startup_preload_timeout_secs
  (120) while daemon-state is written every 30 s; afterwards every 5 s.
- `models list` without `--all` lists only enabled_models (ModelsCommand.List).
- Models load on demand: the coordinator routes work only to warm models; a cold model is
  loaded by a local-endpoint request (BloomGauge's pre-warm) and unloaded again after
  idle_timeout_mins (60 by default; 0 keeps it loaded).
- Trust (coordinator 0.9.11: appattest/service/authorization_status.go, api/provider.go): the
  provider registers after the preload gate. While verification is pending (`trust_delay`
  seconds: App Attest or MDM) it is reported ONLINE but not yet authorized, listed in the
  provider roster as self_signed, and the coordinator routes it no work (the local endpoint
  serves meanwhile); then hardware-trusted, or with `attest_only` self_signed
  with an App Attest authorization (serving_trust.py). `untrusted_delay` instead models
  failing attestation challenges ("no response"): status 'untrusted' for that long.

Incident replays and long fault simulations use optional extras; every default keeps the
behavior above:
- the coordinator's verdict (`earning_ready`: base reward needs a connected, trusted, warm,
  admitting provider; darkbloom-code §1.1) and a log of paid jobs (`paid`);
- `trust_event`: coordinator-side trust changes for a time window (a network-wide App Attest
  drop, challenge failures), independent of the process;
- `schedule`: Darkbloom's own timed actions (its watchdog relaunching a crashed provider after
  300 s down, `self_update`: 120-s drain, relaunch, 600-s promotion);
- the self-route API (`api_opener`, stall_control.self_route) and `probe_unlocks`, `lock_out`
  (a session paid base but routed no work, Sep 29), `lost_sessions` (sessions the coordinator
  lost: no base, no work, a test request answered model_not_loaded, Sep 30), `start_killed` (a
  start killed after its drain, Sep 26), `autopilot` (daemon-state fields of #936),
  `Mac.system_sleep` (lid closed or a flat battery, with maintenance DarkWakes);
- public demand (`FakeNetwork.demand`, `providers`, `scale`) feeding opt_network and, with
  `Mac.health_jitter` set, a real network_health watch; `Mac.resolution` (coarser steps) and
  `on_command` (an observer of every command) for long simulations;
- `Mac.restart_budget`: Guardian's restart budget attached as the collector attaches it, on the
  coordinator's own verdict; Darkbloom's watchdog.log lines for a self-update ("failed start",
  "promoted");
- `timings` (RealisticTimings): field timings for measurement runs instead of the fast
  defaults (trust verified in minutes, drains up to minutes, the first routed job ~8 min after
  a start, the base reward from the next settlement). None keeps every default above;
- `hold_update_lock`: Darkbloom's update lock held by another live process (its operation,
  such as 'background-auto-update'): `start`, `stop` and `restart` (ServiceDrain.prepare, before
  its drain checks) and `switch` (after its live-state check and selection) exit 1 with lockBusy
  and change nothing, `--force` too (provider-swift, Oct 22: UpdateProcessLock.swift:47-52,
  SelfUpdater.swift:693-709; any `version` here).
- `addon_holds`: a Darkbloom with add-on holds (d-inference #1620, on main Oct 26, not in 0.10.3):
  `darkbloom addon status|hold [--lease-seconds 30..600]|release [--force]` and daemon-state's
  `addon_hold` (present only on a provider that supports them: AddonCommand.swift,
  ProviderLoop+AddonHold.swift). A hold closes admission at once, lets accepted work finish (at
  most 120 s), then unloads every model; the provider stays connected and the coordinator stops
  routing (roster status 'draining'). Lease expiry ends a hold while no add-on holds the machine
  lock (`addon_lock`); `release` ends every hold and is refused while that lock is held unless
  --force; a restarted provider comes back held while a lease is valid. `hold` exits 64 while a
  stop or a switch drains. `hold_addon(name, lease)` places an add-on's own hold.
Always: the stall ladder's test request (and the one after each of BloomGauge's own starts,
B15) reaches this fake (Mac.stub_stall_requests), never the real Keychain, Darkbloom's API or a
provider listening on 127.0.0.1.

Darkbloom 0.9.15 and later (Autopilot, d-inference v0.9.15 = 9f05bfe, #936; 0.9.16 = #1305 fixes
the state-file decode). Paths: P = provider-swift/Sources/ProviderCore, CLI = provider-swift/
Sources/darkbloom; work/autopilot-2026-10-01/SHIPPED.md has the full map. From `version`
0.9.15 on (below it everything above is unchanged, including the #936-design `autopilot` dict):
- enrollment is provider.toml's [backend.model_autopilot] (enabled, consent_recorded, revision,
  1..256 selected_models; private_only turns it off: ModelAutopilotSettings.swift:28-31,
  ProviderLoop+AutopilotControl.swift:8-10); the daemon re-reads it every capacity tick (10 s);
- daemon-state always has the snapshot (resident dicts, pins with `[backend] model`,
  ProviderLoop+Autopilot.swift:14-54) as `autopilot` on 0.9.15 and `autopilot_state` from 0.9.16
  (v0.9.16 DaemonState+Coding.swift), `autopilot_phase` (off/waiting/shadow/active/
  transitioning/recovering/paused, ProviderLoop+AutopilotControl.swift:29-35) and, once a command
  exists, `autopilot_operation` (ProviderLoop+Trust.swift:96-98); `config_path` too;
- the coordinator's lease (`coordinator_autopilot`: 'shadow' as prod runs, 'active', or None for
  no lease) every 10 s, 40 s long, dropped on a revision change or a disconnect; `ap_command()`
  is its `model_autopilot` command in active mode, validated in ModelAutopilotPolicy order;
- residency: shadow and waiting keep the idle policy and accept warm-pool loads
  (`warm_pool_load`); active and paused stop the idle timer and refuse warm-pool loads; while a
  command runs every request gets 503, local ones too; local requests otherwise load as before
  (LocalEndpoint bypasses Autopilot, ProviderLoop+LocalEndpoint.swift:113-118);
- an enrolled process advertises every selected model (CLI/Darkbloom.swift:154-156) while its
  startup preload keeps the saved selection, `[backend] model` first (StartupPreload:122-139);
- CLI: on 0.9.15 `start --model X` on an enrolled Mac is refused before any drain with the exact
  ValidationError (CLI/Start/StartCommand+Autopilot.swift:18-20) and a plain start re-verifies
  (hashes) the inventory and restarts on it; 0.9.16 accepts `start --model X` (still enrolled,
  enabled_models = X, a new revision, hashing first: v0.9.16 StartModelSelection.swift:13-26) and
  a plain non-interactive start reads no picker ("No models selected."); `--autopilot`/
  `--no-autopilot` exist (unknown options below 0.9.15), `--no-autopilot` un-enrolls; every
  successful start records consent (enabled=false when not enrolling: "declined",
  StartDaemonReplacement.swift:15); `restart` (RestartCommand.swift), `switch`
  (busy while enrolled: ProviderLoop+ModelSwitch.swift:10-13) and `autopilot status|enable|
  models|disable|pause|resume|pin|unpin` (CLI/Autopilot/*.swift). Refusals are ArgumentParser
  ValidationErrors: "Error: <text>" plus the usage on stderr, exit 64 (swift-argument-parser
  1.4.0, EX_USAGE); new paths honour `check` as subprocess.run does;
- `drain_bug` (default: exactly on 0.9.15): the CLI can't decode daemon-state, so start/restart/
  stop without --force get "This running provider does not expose graceful-drain control…"
  (ServiceDrain.swift:21-29) for a live provider, switch gets "No fresh live provider identity…"
  (SwitchCommand.swift:74-78), a restart never confirms its authorization (180 s, then an error,
  ServiceDrain.swift:143-154), `autopilot status --json` has no live part, and the update
  watchdog's false rollback can be replayed (`false_rollback`, `self_update(rollback_to=)`).
"""

import copy
import io
import json
import math
import os
import pathlib
import plistlib
import re
import subprocess
import threading
import urllib.error
import urllib.parse
import uuid

COORDINATOR = 'wss://api.darkbloom.dev/ws/provider'
LABEL = 'io.darkbloom.provider'
CANONICAL = '.config/darkbloom/provider.toml'
CONFIG_PATHS = (
    CANONICAL,
    'Library/Application Support/darkbloom/provider.toml',
    '.config/eigeninference/provider.toml',
    'Library/Application Support/eigeninference/provider.toml',
)
# LaunchAgent.passthroughEnvKeys (+ the two inference keys): everything else is dropped.
PASSTHROUGH_ENV = (
    'DARKBLOOM_DRAIN_TIMEOUT_SECONDS',
    'DARKBLOOM_PREFIX_CACHE',
    'DARKBLOOM_PREFIX_CACHE_MEMORY',
    'DARKBLOOM_MLX_RESOURCE_DEBUG',
    'DARKBLOOM_CBV2_PAGED_KV',
    'DARKBLOOM_CBV2_MTP',
    'DARKBLOOM_MTP_MAX_RECTANGULAR_TOKENS',
    'DARKBLOOM_KV_BACKEND_GUARD',
    'DARKBLOOM_MLX_CACHE_LIMIT_GB',
    'DARKBLOOM_MLX_MEMORY_RESERVE_GB',
    'DARKBLOOM_CBV2_MAX_PARTIAL_PREFILLS',
    'DARKBLOOM_PREFILL_DEADLINE_MODE',
)
OS_RESERVE_GB = 4  # HardwareDetector: memoryAvailableGb = total - OS reserve (model scan)
# ModelLoadAdmission: free memory needed beyond the weights = the model's activation floor
# (UnifiedMemoryCap: 5.5 GiB default, 3.5 measured for gpt-oss-20b) + 1 GB minimum KV.
LOAD_KV_GB = 1


def load_headroom_gb(model):
    return (3.5 if model == 'gpt-oss-20b' else 5.5) + LOAD_KV_GB
STATE_SECONDS = 5  # heartbeat / 2
PURGE_RULE = (
    'Sudoers entry: /private/etc/sudoers.d/bloom-dashboard-cache\n    RunAsUsers: root\n'
    '    Options: !authenticate\n    Commands:\n\t/usr/sbin/purge ""\n    Matched: /usr/sbin/purge\n'
)
PRELOAD_STATE_SECONDS = 30  # preloadLivenessRefreshInterval
PRELOAD_GATE_SECONDS = 120  # startup_preload_timeout_secs default


def version_tuple(text):
    return tuple(int(v) for v in re.findall(r'\d+', text)[:3])


# ---- Darkbloom Autopilot (0.9.15+; see the module docstring) -----------------------------

AUTOPILOT_VERSION = (0, 9, 15)
DECODE_BUG_VERSION = (0, 9, 15)  # 0.9.16 (#1305) decodes daemon-state again
AP_SECTION = 'backend.model_autopilot'  # parse_toml keeps a dotted table's name as one key
AP_REASONS = ('demand', 'bootstrap', 'protected_floor', 'idle_surplus')
LEASE_TICK = 10  # the coordinator's Autopilot tick and the provider's capacity refresh
LEASE_SECONDS = 40  # expiry = now + 3 x interval + 10 s (C:registry/autopilot_activation.go)
COMMAND_LEASE_SECONDS = 1800  # a placed model's lease (lease_seconds)
GIB = 1073741824
# Exact v0.9.15 texts (paths relative to provider-swift/Sources).
AUTOPILOT_START_REFUSAL = (  # darkbloom/Start/StartCommand+Autopilot.swift:19
    'Autopilot advertises downloaded network models; use --no-autopilot with --model for a '
    'manual selection.'
)
AUTOPILOT_SWITCH_BUSY = (  # ProviderCore/ProviderLoop+ModelSwitch.swift:12
    'Autopilot owns model selection. Use darkbloom autopilot models, or disable Autopilot '
    'before darkbloom switch.'
)
GRACEFUL_DRAIN_REFUSAL = (  # darkbloom/ServiceDrain.swift:28 (0.9.15: state can't be decoded)
    'This running provider does not expose graceful-drain control. Upgrade it, or explicitly '
    'use --force to interrupt it.'
)
NO_LIVE_IDENTITY = (  # darkbloom/SwitchCommand.swift:77
    'No fresh live provider identity is available. Nothing was started, stopped or changed.'
)
NO_LIVE_SWITCH = (  # darkbloom/SwitchCommand.swift requireLiveState: no live-switch metadata
    'The running provider does not advertise live model switching. Nothing was started, stopped '
    'or changed.'
)
RESTART_UNCONFIRMED = (  # darkbloom/ServiceDrain.swift:154
    'Restart launched, but fresh authorization was not confirmed within %ds. The new service '
    'is still starting; inspect darkbloom status. No second restart was issued.'
)
RESTART_NOT_INSTALLED = (  # darkbloom/RestartCommand.swift:31
    'No launchd configuration is installed. Use darkbloom start to select the replacement '
    'configuration; the foreground provider was left running.'
)
AUTOPILOT_NOT_ENROLLED = 'Enable Autopilot and select models first: darkbloom autopilot enable'
AUTOPILOT_DISABLED = (  # darkbloom/Autopilot/AutopilotPolicyCommands.swift:11
    'Autopilot disabled. The running provider applies this at its next policy refresh; an '
    'accepted transition finishes safely.'
)
INVENTORY_CHANGED = (  # darkbloom/Start/StartCommand+Autopilot.swift:121
    'Could not validate every enrolled model. The recorded Autopilot inventory is unchanged; '
    'retry start, or explicitly refresh it with darkbloom autopilot models.'
)
NO_INVENTORY = (  # darkbloom/Start/StartCommand+Autopilot.swift:124
    'No verified downloaded models supported by the network are available. Autopilot was not '
    'enrolled; download a supported model separately or use --no-autopilot.'
)
# UpdateError.lockBusy as ArgumentParser reports an error that is not a ValidationError
# (String(describing:), exit 1): ProviderCore/Update/SelfUpdater.swift:1112 and
# UpdateProcessLock.swift:47.
LOCK_BUSY = (
    'Error: lockBusy(reason: "another update operation owns the lock (pid %d, %s)", owner: '
    'Optional(ProviderCore.UpdateProcessLock.Owner(pid: %d, processIdentity: nil, operation: '
    '"%s", acquiredAt: %.1f)))\n'
)
# ArgumentParser's report of a ValidationError thrown from run(): the root command's usage.
USAGE = "Usage: darkbloom <subcommand>\n  See 'darkbloom --help' for more information.\n"


def validation_error(message):
    return 'Error: %s\n%s' % (message, USAGE)


def has_consent(settings):
    """ModelAutopilotSettings.hasConsent (ModelAutopilotSettings.swift:28-31)."""
    selected = settings.get('selected_models') or []
    return bool(
        settings.get('enabled') is True
        and settings.get('consent_recorded') is True
        and settings.get('revision')
        and 1 <= len(selected) <= 256
        and all(isinstance(m, str) and m and len(m.encode()) <= 256 for m in selected)
    )


def ap_settings(section):
    """[backend.model_autopilot] as Darkbloom decodes it (ModelAutopilotSettings.init(from:),
    :50-63): defaults for missing keys, and `enabled` false unless the consent is complete."""
    raw = section if isinstance(section, dict) else {}

    def number(key, default):
        value = raw.get(key, default)
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else default

    def ids(key):
        value = raw.get(key)
        return [m for m in value if isinstance(m, str)] if isinstance(value, list) else []

    settings = {
        'enabled': raw.get('enabled') is True,
        'consent_recorded': raw.get('consent_recorded') is True,
        'paused': raw.get('paused') is True,
        'selected_models': ids('selected_models'),
        'revision': raw.get('revision') if isinstance(raw.get('revision'), str) else '',
        'min_idle_seconds': number('min_idle_seconds', 60),
        'min_dwell_seconds': number('min_dwell_seconds', 1800),
        'pinned_models': ids('pinned_models'),
    }
    if not has_consent(settings):
        settings['enabled'] = False
    return settings


def new_revision():
    return str(uuid.uuid4()).upper()  # UUID().uuidString


def captured(kwargs, name, text):
    """What subprocess.run hands back for one stream: the text only when it was captured."""
    if not (kwargs.get('capture_output') or kwargs.get(name) == subprocess.PIPE):
        return None
    if any(kwargs.get(k) for k in ('text', 'universal_newlines', 'encoding', 'errors')):
        return text
    return text.encode()


# ---- virtual time -----------------------------------------------------------------------


class Clock:
    def __init__(self, start):
        self.now = float(start)

    def time(self):
        return self.now


class Stop:
    """Replaces Optimizer.stop: every wait in the app advances virtual time."""

    def __init__(self, mac):
        self.mac = mac
        self.flag = False

    def is_set(self):
        return self.flag

    def set(self):
        self.flag = True

    def clear(self):
        self.flag = False

    def wait(self, timeout=None):
        if not self.flag:
            self.mac.sleep(timeout if timeout is not None else 1)
        return self.flag


# ---- provider.toml (toml++ output: literal strings, `[ 'a' ]` arrays) -------------------


def toml_value(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return "'%s'" % value if "'" not in value else json.dumps(value)
    if isinstance(value, list):
        if not value:
            return '[]'
        items = [toml_value(v) for v in value]
        # toml++ breaks an array over lines once its inline width reaches 120 columns.
        if 3 + sum(len(i) + 2 for i in items) >= 120:
            return '[\n' + ',\n'.join('    ' + i for i in items) + '\n]'
        return '[ ' + ', '.join(items) + ' ]'
    raise TypeError(value)


def dump_toml(table):
    lines = ['%s = %s' % (k, toml_value(v)) for k, v in table.items() if not isinstance(v, dict)]
    for name, section in table.items():
        if isinstance(section, dict):
            if lines:
                lines.append('')
            lines.append('[%s]' % name)
            lines += ['%s = %s' % (k, toml_value(v)) for k, v in section.items()]
    return '\n'.join(lines) + '\n'


def parse_toml(text):
    table = {}
    section = table
    lines = iter(text.splitlines())
    for line in lines:
        line = line.split('#', 1)[0].strip()
        if not line:
            continue
        if line.startswith('['):
            section = table.setdefault(line.strip('[] '), {})
            continue
        key, _, value = (part.strip() for part in line.partition('='))
        if value.startswith('[') and not value.endswith(']'):
            for more in lines:
                value += more.split('#', 1)[0].strip()
                if value.endswith(']'):
                    break
        section[key] = parse_value(value)
    return table


def parse_value(value):
    if value.startswith('['):
        inner = value[1:-1].strip().rstrip(',')
        return [parse_value(v.strip()) for v in inner.split(',') if v.strip()]
    if value[:1] in '\'"':
        return value[1:-1]
    if value in ('true', 'false'):
        return value == 'true'
    return int(value) if re.fullmatch(r'-?\d+', value) else float(value)


# ---- models -----------------------------------------------------------------------------


class Model:
    def __init__(self, id, gb, min_ram=24, load=30, caps=None, template=True, active=True):
        self.id, self.gb, self.min_ram, self.load = id, gb, min_ram, load
        self.caps, self.template, self.active = caps or [], template, active

    def catalog(self):
        row = {'id': self.id, 'active': self.active, 'min_ram_gb': self.min_ram, 'size_gb': self.gb}
        if self.caps:
            row['required_provider_capabilities'] = list(self.caps)
        return row

    def local(self):
        return {
            'id': self.id,
            'estimated_memory_gb': self.gb,
            'size_bytes': int(self.gb * 1e9),
            'template_render_ok': self.template,
        }


GEMMA = 'gemma-4-26b-qat-4bit'
QWEN = 'qwen3.5-35b-a3b'
GPT = 'gpt-oss-20b'
QWEN38 = 'qwen3.8-flash-next'  # runtime-gated (apple_m5 + mlx_nax)
BIG = 'qwen3-235b-a22b-4bit'
MODELS = {
    GEMMA: Model(GEMMA, 15.6, 36, 35),
    QWEN: Model(QWEN, 20.9, 36, 45),
    GPT: Model(GPT, 12.1, 24, 25),
    QWEN38: Model(QWEN38, 18.2, 36, 40, caps=['apple_m5', 'mlx_nax']),
    BIG: Model(BIG, 132.0, 192, 150),
}


# ---- the provider -----------------------------------------------------------------------


class Process:
    """One `darkbloom start --foreground` launched by launchd."""

    def __init__(self, pid, at, models, endpoint, idle_minutes, version):
        self.pid, self.started_at, self.models = pid, at, sorted(models)
        self.endpoint, self.idle_minutes, self.version = endpoint, idle_minutes, version
        self.warm = {}  # model -> last use (load or request)
        self.loading = None  # (model, done_at, via)
        self.preload = []  # startup plan still to load
        self.gate_until = None  # registration waits for the preload until then
        self.registered_at = None
        self.untrusted_until = None
        self.trusted_at = None
        self.requests = self.tokens = 0
        self.active_until = 0
        self.lifecycle = {'outcome': 'serving', 'remaining': 0}
        # `darkbloom switch`: daemon-state `model_switch` ({outcome: draining | timedOut |
        # committed, remaining}); draining and timedOut keep admission closed, only a later switch
        # (or a restart) reopens it.
        self.model_switch = None
        self.written_at = None
        self.load_error = None
        self.current = None
        # Autopilot (0.9.15+): the daemon's live settings and timers, set by spawn().
        self.ap_settings, self.ap_private = ap_settings(None), False
        self.explicit = self.config_file = self.saved_model = None
        self.slots_configured, self.startup_count = 3, len(self.models)
        self.resident_since = {}  # model -> when it became resident
        self.ap_refresh_at = self.ap_lease_at = None
        self.addon = False  # this provider serves add-on holds (daemon-state `addon_hold`)


def sandbox_scenario(name='ready', **over):
    """The Sandbox add-on's state for FakeDarkbloom.sandbox: ready, running, paused, stuck (a slot
    stays taken with no job: `agent_sessions` true, `workspaces.count` 0; `repairs` False and setup
    doesn't free it), stopped (no `slots`),
    error, not_enrolled, not_installed, too_old, job_starts (a job starts as setup begins) or
    hang (pause, resume and setup never answer). `exit`: a code every command ends with. Fields can be overridden: `raw` is the exact
    stdout of `status` (with `status_exit`)."""
    s = {
        'state': 'ready', 'detail': None, 'version': '1.4.2', 'installed': True, 'accepting': True,
        'linux': 3, 'macos': 2, 'used': {'linux': 0, 'macos': 0}, 'jobs_running': 0,
        'report_slots': ['linux', 'macos'], 'images': [], 'agent_sessions': True,
        'workspaces': None, 'cache': None, 'enrolled': True, 'can_host': True, 'too_old': False,
        'job_on_setup': False, 'hang': False, 'repairs': True, 'raw': None, 'exit': 0,
    }  # fmt: skip
    s.update(
        {
            'running': {'state': 'running', 'jobs_running': 1, 'used': {'linux': 0, 'macos': 1}},
            'paused': {'state': 'paused'},
            'stuck': {'used': {'linux': 0, 'macos': 1}, 'workspaces': 0},
            'stopped': {'state': 'stopped', 'report_slots': [], 'jobs_running': None, 'accepting': False},
            'error': {'state': 'error', 'detail': 'The agent stopped answering', 'report_slots': [], 'jobs_running': None, 'accepting': False},
            'not_enrolled': {'state': 'waiting_for_approval', 'enrolled': False, 'report_slots': []},
            'not_installed': {'state': 'not_installed', 'installed': False},
            'too_old': {'too_old': True},
            'job_starts': {'job_on_setup': True},
            'hang': {'hang': True},
        }.get(name, {})
    )
    s.update(over)
    return s


class FakeDarkbloom:
    """The provider side of one Mac. `mac` supplies the clock and the memory readings."""

    def __init__(
        self,
        mac,
        version='0.9.10',
        runtime_caps=(),
        load_scale=1.0,
        trust_delay=5,
        untrusted_delay=0,
        attest_only=False,
        drain_seconds=4,
        traffic_seconds=60,
        downloaded=(GEMMA, QWEN, GPT),
        rotating_key=False,
        unload_cache=False,
        purge=False,
        unload_residual_gb=0,
        reload_after_unload=False,
        unload_hidden_gb=0,
        hidden_purgeable=True,
        refused_sessions=0,
        lost_sessions=0,
        probe_unlocks=False,
        start_killed=0,
        wake_trust_delay=150,
        disabled_form=None,
        drain_bug=None,
        coordinator_autopilot='shadow',
        live_switch=True,
        addon_holds=False,
    ):
        self.mac = mac
        # Add-on holds (`darkbloom addon`, d-inference #1620): False is 0.10.3, whose CLI has no
        # such command and whose daemon-state has no `addon_hold`. Set it before a restart to
        # model an upgrade: a provider that is already running keeps the capability it started with.
        self.addon_cli = addon_holds
        self.holds = {}  # add-on name -> {id, addon, state, since, lease_until, lock}
        self.hold_calls = []  # (at, action, outcome) of every `darkbloom addon` that ran
        self.hold_ids = 0
        # The Sandbox add-on's `darkbloom sandbox status|pause|resume|setup` (docs/provider in
        # d-inference, add-on 1.4.2): None keeps today's exit 64 (no such command); a dict from
        # sandbox_scenario() answers them. The folder ~/DarkbloomSandbox is the test's to make.
        self.sandbox = None
        # False: a provider without live-switch metadata (`darkbloom switch` exits 64 before
        # anything is sent, SwitchCommand.swift requireLiveState); the CLI exists since 0.9.10.
        self.live_switch = live_switch
        # Darkbloom 0.9.15's state-file decode bug (SHIPPED.md FIRST ANSWER c): None = exactly
        # when the running version is 0.9.15; True/False force it.
        self.drain_bug = drain_bug
        # The coordinator's Autopilot switch for enrolled Macs (0.9.15+): 'shadow' (prod:
        # EIGENINFERENCE_AUTOPILOT_OBSERVE_ONLY), 'active', or None (no lease: phase waiting).
        self.coordinator_autopilot = coordinator_autopilot
        self.lease = None  # the provider's model_autopilot_control lease
        self.ap_running = None  # the Autopilot command in progress
        self.ap_last = None  # the last finished (or rejected) one
        self.ap_commands = []  # every coordinator command: (at, command id, outcome)
        self.ap_leases = {}  # model -> end of its post-load lease (active_lease)
        self.ap_history = {}  # model -> load timing (autopilot-load-history.json)
        self.ap_sequence = 0
        self.warm_pool = []  # coordinator warm-pool load_model requests: (at, model, outcome)
        self.restarts = []  # (at, argv) of `darkbloom restart`s that relaunched the provider
        self.switches = []  # (at, argv) of `darkbloom switch` requests that reached the provider
        self.by_user = set()  # indexes into `commands` the user ran (user_run), not BloomGauge
        self.quarantine = None  # the update watchdog's quarantine record (false_rollback)
        # Darkbloom's update lock held by another live process: (operation, since), or None.
        # A kernel lock: only its holder ends it (release_update_lock), never `--force`.
        self.update_lock = None
        self.lock_refusals = []  # (at, argv) of commands that exited with lockBusy
        self.verify_seconds_per_gb = 2  # hashing a model's weights (Autopilot inventory)
        # How `launchctl print-disabled` words an override: 'modern' as macOS 27 does (Andrew's
        # Mac, Oct 1: "io.darkbloom.provider" => enabled, the legacy dev.darkbloom.provider
        # left disabled by an earlier stop), 'legacy' as older macOS (=> true / => false).
        # FAKE_LAUNCHCTL_FORM=legacy runs a whole suite in the legacy form.
        self.disabled_form = disabled_form or os.environ.get('FAKE_LAUNCHCTL_FORM') or 'modern'
        # A cold self-route test request (unique prompt) served by a refused session gets it
        # routed again (Sep 29 08:41: work within a minute). False: only a new session helps
        # (#1238, a stale speed estimate pins the Mac out for the life of the session).
        self.probe_unlocks = probe_unlocks
        # The next N `start`s are killed by BloomGauge's timeout right after their drain: the
        # provider stays drained with its launch agent disabled (Sep 26 01:07-09:58).
        self.start_killed = start_killed
        # After a wake Darkbloom reconnects; the coordinator verifies the Mac again first.
        self.wake_trust_delay = wake_trust_delay
        # RealisticTimings for measurement runs; None: the fast defaults (replays, unit tests).
        self.timings = None
        self.eligible_since = None  # with timings: base-reward eligible without a break since
        self.trust_events = []  # coordinator-side trust windows: {'start', 'end', 'trust'}
        self.scheduled = []  # Darkbloom's own timed actions: [at, seq, action]
        self.sequence = 0
        self.asleep = False  # macOS sleep: suspended, disconnected
        self.offline = False  # a maintenance DarkWake: running, but no network
        self.paid = []  # times of routed (paid) network jobs
        self.probes = []  # self-route test requests: (at, model, prompt, served)
        self.prompts = set()
        self.local_loads = []  # local-endpoint requests that started a load: (at, model)
        self.turned_away = []  # local requests refused with a 503 by `proc.local_503`: (at, model)
        self.unloads = []  # models unloaded while the provider ran: (at, model)
        self.updates = []  # self-updates: {'start', 'version', 'relaunched', 'promoted'}
        self.autopilot = None  # daemon-state `autopilot` while Autopilot (#936) is on
        self.owner_api_key = None  # the API key the owner stored for the stall test request
        self.on_command = None  # called with each argv before it runs
        # macOS keeps an idle-unloaded model's weight files in active file cache, outside the
        # free + inactive memory Darkbloom admits a load against (Sep 28: 22.8 GB free, need
        # 23.9, ~9.6 GB cached; the home model could not load again until `sudo purge`).
        self.unload_cache = unload_cache
        # MLX memory Darkbloom still reports after an idle unload (Sep 29: 5e-06 GB).
        self.unload_residual_gb = unload_residual_gb
        self.residual = False
        # Darkbloom tries to load an idle-unloaded model again by itself right after the unload
        # (a request routed to it); with its weights in file cache the load gate refuses it.
        self.reload_after_unload = reload_after_unload
        # File-backed pages an idle unload leaves that macOS still reports as available (so
        # BloomGauge's memory reading and its file-cache check see room) but Darkbloom's load
        # admission doesn't count as free (Sep 29-30 night: four idle unloads, each reload
        # refused "Insufficient memory (15.5 GB free, need 23.9 GB)" until `sudo purge`).
        # `hidden_purgeable` False: purge doesn't free them (something else holds the memory).
        self.unload_hidden_gb = unload_hidden_gb
        self.hidden_purgeable = hidden_purgeable
        self.hidden_cache_gb = 0
        self.refusals = []  # loads refused for memory: (at, model, message)
        # The next N sessions stay online but unauthorized (hardware, 'continuity', path none):
        # base rewards, no paid work (Sep 29 06:55-08:28, after a coordinator restart).
        self.refused_sessions = refused_sessions
        # The next N sessions the coordinator loses (Sep 30 00:02-06:05, after Darkbloom's own
        # service restart): warm, trusted and authorized in daemon-state, but no base reward
        # before lost_until[0], no routed work before lost_until[1], and a self-route test
        # request answered model_not_loaded ("Darkbloom's record of this Mac is out of date").
        self.lost_sessions = lost_sessions
        self.lost_until = (math.inf, math.inf)
        self.unloaded = False  # launchd doesn't have the (enabled) agent loaded
        self.bootstraps = []  # times of `launchctl bootstrap` calls
        self.battery = False  # pmset reports battery power (the Mac was unplugged)
        self.file_cache_gb = 0
        # The exact passwordless `sudo -n /usr/sbin/purge` rule BloomGauge's setup installs.
        self.purge = purge
        # Darkbloom can't use its keychain key (e.g. a locked keychain): a new temporary
        # attestation key on every start, so the device id changes with each process.
        self.rotating_key = rotating_key
        self.home = mac.home
        self.version = version
        self.runtime_caps = sorted(runtime_caps)
        self.load_scale = load_scale
        self.trust_delay = trust_delay
        self.untrusted_delay = untrusted_delay
        # Serving through App Attest without Darkbloom MDM (macOS 27, or after
        # `darkbloom unenroll --keep-serving`): the coordinator reports trust_level
        # self_signed with an app_attest authorization, and routes work as usual. Seen live on
        # Sep 28: 162 of ~1,100 online providers (roster: self_signed, app_attest_authorized,
        # mdm_verified False). Once Darkbloom retires MDM, every Mac.
        self.attest_only = attest_only
        self.drain_seconds = drain_seconds
        self.traffic_seconds = traffic_seconds  # None: no network work at all
        self.downloaded = [MODELS[m] for m in downloaded]
        self.proc = None
        self.pids = 400
        self.disabled = False
        self.loaded_store = []  # LoadedModelsStore: the persisted previously-served set
        self.key = 'se-key-' + mac.name
        self.api_key = 'local-key'
        self.commands = []  # every CLI invocation: (at, argv)
        self.starts = []  # (at, argv) of `start` commands that reached the plist rewrite
        self.exits = []  # (at, reason) of provider processes that ended on their own
        self.bin = self.home / '.darkbloom/bin/darkbloom'
        self.bin.parent.mkdir(parents=True, exist_ok=True)
        self.bin.write_text('#!/bin/sh\n')
        self.state_path = self.home / '.darkbloom/daemon-state.json'
        self.plist_path = self.home / 'Library/LaunchAgents' / (LABEL + '.plist')
        self.plist_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()

    # -- files ------------------------------------------------------------------------

    def write_plist(self, args, env=None):
        plist = {
            'Label': LABEL,
            'ProgramArguments': [str(self.bin), 'start', '--foreground', *args],
            'KeepAlive': False,
            'RunAtLoad': True,
            'ExitTimeOut': 3660,
        }
        if env:
            plist['EnvironmentVariables'] = dict(env)
        # Darkbloom writes the agent atomically (LaunchAgent.swift: .atomic).
        tmp = self.plist_path.with_suffix('.tmp')
        tmp.write_bytes(plistlib.dumps(plist))
        tmp.replace(self.plist_path)

    def plist(self):
        return plistlib.loads(self.plist_path.read_bytes())

    def plist_args(self):
        return self.plist()['ProgramArguments'][3:]

    def config_path(self, explicit=None):
        if explicit:
            return pathlib.Path(explicit).expanduser()
        return next(
            (self.home / p for p in CONFIG_PATHS if (self.home / p).exists()),
            self.home / CANONICAL,
        )

    def read_config(self, explicit=None):
        path = self.config_path(explicit)
        return parse_toml(path.read_text()) if path.exists() else {}

    def write_config(self, table, path=None):
        path = path or self.config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dump_toml(table))

    def migrate(self, explicit=None):
        """Default-path discovery copies a legacy config to the canonical path."""
        if explicit:
            return
        path = self.config_path()
        canonical = self.home / CANONICAL
        if path != canonical and path.exists() and not canonical.exists():
            canonical.parent.mkdir(parents=True, exist_ok=True)
            canonical.write_text(path.read_text())

    # -- CLI --------------------------------------------------------------------------

    def run(self, argv, **kwargs):
        """subprocess.run for every command BloomGauge sends."""
        argv = [str(a) for a in argv]
        with self.lock:
            self.commands.append((self.mac.clock.time(), argv))
        if self.on_command:
            self.on_command(argv)  # an observer (the fault simulation's invariants)
        if argv[:2] == ['/bin/launchctl', 'print'] and argv[2].endswith('/' + LABEL):
            if self.unloaded:
                return subprocess.CompletedProcess(argv, 113, stdout='', stderr='Bad request.\nCould not find service "%s" in domain for user gui: 501\n' % LABEL)
            return subprocess.CompletedProcess(argv, 0, stdout='state = running\n', stderr='')
        if argv[:2] == ['/bin/launchctl', 'bootstrap']:
            with self.lock:
                self.bootstraps.append(self.mac.clock.time())
            if not self.unloaded or self.disabled:
                return subprocess.CompletedProcess(argv, 5, stdout='', stderr='Bootstrap failed: 5: Input/output error\n')
            self.unloaded = False
            self.spawn()
            return subprocess.CompletedProcess(argv, 0, stdout='', stderr='')
        if argv[:2] == ['/bin/launchctl', 'enable'] and argv[2].endswith('/' + LABEL):
            self.disabled = False  # the override only: nothing starts or stops
            return subprocess.CompletedProcess(argv, 0, stdout='', stderr='')
        if argv[0] == '/bin/launchctl':
            return subprocess.CompletedProcess(argv, 0, stdout=self.print_disabled())
        if argv[0] == '/usr/bin/pmset':
            source = 'Battery Power' if self.battery else 'AC Power'
            return subprocess.CompletedProcess(argv, 0, stdout="Now drawing from '%s'\n" % source)
        if argv == ['/usr/bin/sudo', '-n', '-ll', '/usr/sbin/purge'] and self.purge:
            return subprocess.CompletedProcess(argv, 0, stdout=PURGE_RULE, stderr='')
        if argv == ['/usr/bin/sudo', '-n', '/usr/sbin/purge'] and self.purge:
            with self.lock:
                self.file_cache_gb = 0
                if self.hidden_purgeable:
                    self.hidden_cache_gb = 0
            return subprocess.CompletedProcess(argv, 0, stdout='', stderr='')
        if argv[0] in ('/usr/bin/sudo', '/usr/bin/security'):
            return subprocess.CompletedProcess(argv, 1, stdout='', stderr='')
        if argv[0] != str(self.bin):
            raise FileNotFoundError(argv[0])
        command = argv[1:]
        if command[:2] == ['models', 'list']:
            return self.models_list(argv, command[2:], kwargs)
        if command[:1] == ['start']:
            return self.start_command(argv, command[1:], kwargs)
        if command[:1] == ['stop']:  # (replays replace stop_command with a 2-argument function)
            return self.stop_command(argv, kwargs, command[1:]) if command[1:] else self.stop_command(argv, kwargs)
        if command[:1] == ['restart']:
            return self.restart_command(argv, command[1:], kwargs)
        if command[:1] == ['switch']:
            return self.switch_command(argv, command[1:], kwargs)
        if command[:1] == ['addon'] and self.addon_cli:
            return self.addon_command(argv, command[1:], kwargs)
        if command[:1] == ['sandbox'] and self.sandbox is not None:
            return self.sandbox_command(argv, command[1:], kwargs)
        if command[:1] == ['autopilot'] and self.autopilot_cli():
            return self.autopilot_command(argv, command[1:], kwargs)
        raise subprocess.CalledProcessError(64, argv, stderr='Error: Unknown command')

    def user_run(self, *args, **kwargs):
        """The user runs `darkbloom <args>` in Terminal: the same CLI, kept out of BloomGauge's
        commands (`bloomgauge_commands`). Returns the CompletedProcess, never raises."""
        index = len(self.commands)
        kwargs = {'capture_output': True, 'text': True, **kwargs, 'check': False}
        try:
            result = self.run([str(self.bin), *args], **kwargs)
        except subprocess.CalledProcessError as error:
            result = subprocess.CompletedProcess(error.cmd, error.returncode, error.output, error.stderr)
        finally:
            with self.lock:
                self.by_user.add(index)
        return result

    def bloomgauge_commands(self, since=None):
        """BloomGauge's own darkbloom CLI calls: (at, argv without the binary)."""
        with self.lock:
            rows = list(enumerate(self.commands))
        return [
            (at, argv[1:]) for i, (at, argv) in rows
            if i not in self.by_user and argv[0] == str(self.bin) and (since is None or at >= since)
        ]

    def fail(self, argv, kwargs, code, stderr, stdout=''):
        """A failed command as subprocess.run reports it: CalledProcessError with check=True,
        else a CompletedProcess; output only where it was captured."""
        out, err = captured(kwargs, 'stdout', stdout), captured(kwargs, 'stderr', stderr)
        if kwargs.get('stderr') == subprocess.STDOUT and out is not None:
            out = out + (stderr if isinstance(out, str) else stderr.encode())
        if kwargs.get('check'):
            raise subprocess.CalledProcessError(code, argv, output=out, stderr=err)
        return subprocess.CompletedProcess(argv, code, stdout=out, stderr=err)

    def usage_error(self, argv, kwargs, message, stdout=''):
        """A ValidationError as swift-argument-parser 1.4.0 reports it: exit 64 (EX_USAGE)."""
        return self.fail(argv, kwargs, 64, validation_error(message), stdout)

    def done(self, argv, kwargs, stdout=''):
        return subprocess.CompletedProcess(
            argv, 0, stdout=captured(kwargs, 'stdout', stdout), stderr=captured(kwargs, 'stderr', '')
        )

    def hold_update_lock(self, operation='background-auto-update', seconds=None):
        """Another live process takes Darkbloom's update lock (its own update or watchdog, or a
        command the user runs); released after `seconds` of virtual time, or by
        release_update_lock()."""
        self.update_lock = (operation, self.mac.clock.time())
        if seconds is not None:
            self.schedule(seconds, self.release_update_lock)

    def release_update_lock(self):
        self.update_lock = None

    def lock_busy(self, argv, kwargs):
        """UpdateProcessLock.acquire (timeout 0) while `update_lock` is held: the command exits 1
        before it changes anything, --force or not. None when the lock is free."""
        if not self.update_lock:
            return None
        operation, since = self.update_lock
        with self.lock:
            self.lock_refusals.append((self.mac.clock.time(), argv))
        return self.fail(argv, kwargs, 1, LOCK_BUSY % (812, operation, 812, operation, since))

    def options(self, argv, args, values, flags=(), positional=False):
        """A subcommand's options: {option: value} with defaults, the flags given, positionals."""
        values, given, rest = dict(values), set(), []
        i = 0
        while i < len(args):
            a = args[i]
            if a in flags:
                given.add(a)
                i += 1
            elif a in values and i + 1 < len(args):
                values[a] = args[i + 1]
                i += 2
            elif positional and not a.startswith('-'):
                rest.append(a)
                i += 1
            else:
                raise subprocess.CalledProcessError(64, argv, stderr="Error: Unknown option '%s'" % a)
        return values, given, rest

    def parse_start(self, argv, args):
        values = {'--model': [], '--config': None, '--coordinator-url': None, '--port': '8000',
                  '--bind': '127.0.0.1', '--idle-timeout': None, '--timeout': '600'}
        flags = set()
        known = ('--local-endpoint', '--no-auth', '--all', '--force', '--foreground',
                 '--me-first', '--no-me-first')  # 0.10.11 (saved to [local] me_first)
        if self.autopilot_cli():  # StartCommand.swift:26-27 (@Flag(inversion: .prefixedNo))
            known += ('--autopilot', '--no-autopilot')
        i = 0
        while i < len(args):
            a = args[i]
            if a in known:
                if a in ('--autopilot', '--no-autopilot'):
                    flags.difference_update(('--autopilot', '--no-autopilot'))  # the last one wins
                flags.add(a)
                i += 1
            elif a in values and i + 1 < len(args):
                if a == '--model':
                    values[a].append(args[i + 1])
                else:
                    values[a] = args[i + 1]
                i += 2
            else:
                raise subprocess.CalledProcessError(
                    64, argv, stderr="Error: Unknown option '%s'" % a
                )
        return values, flags

    def eligible(self, model_id):
        model = MODELS.get(model_id)
        return bool(
            model
            and model in self.downloaded
            and model.gb <= self.mac.memory_gb - OS_RESERVE_GB
            and set(model.caps) <= set(self.runtime_caps)
        )

    def models_list(self, argv, args, kwargs):
        config = args[args.index('--config') + 1] if '--config' in args else None
        self.migrate(config)
        enabled = (self.read_config(config).get('backend') or {}).get('enabled_models') or []
        if '--all' in args and version_tuple(self.version) < (0, 9, 10):
            raise subprocess.CalledProcessError(64, argv, stderr="Error: Unknown option '--all'")
        rows = [m.local() for m in self.downloaded if m.gb <= self.mac.memory_gb - OS_RESERVE_GB]
        if '--all' not in args and enabled:
            rows = [r for r in rows if r['id'] in enabled]
        body = {'cacheDirectory': str(self.home / '.cache/huggingface/hub'),
                'filteredByConfig': '--all' not in args and bool(enabled), 'models': rows}
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(body), stderr='')

    def elapse(self, seconds, deadline, argv, kwargs):
        """The CLI blocks for `seconds`; BloomGauge kills it at its subprocess timeout."""
        limit = kwargs.get('timeout')
        if limit is not None and self.mac.clock.time() + seconds > deadline:
            self.mac.sleep(max(0, deadline - self.mac.clock.time()))
            raise subprocess.TimeoutExpired(argv, limit)
        self.mac.sleep(seconds)

    def drain(self, argv, kwargs, deadline, timeout, force=False):
        """ServiceDrain.prepare + wait: fence recovery, publish the request, wait for drained.
        `force` (0.9.15+ CLI paths): unfinished work is interrupted, a 1-s grace
        (ServiceDrain.swift:57-67)."""
        proc = self.proc
        self.disabled = True  # LaunchAgent.disableAutomaticStartup
        if not proc:
            return
        if force:
            proc.lifecycle = {'outcome': 'forced', 'remaining': 1 if self.busy(proc) else 0}
            proc.active_until = min(proc.active_until, self.mac.clock.time())
            self.elapse(1, deadline, argv, kwargs)
            proc.warm = {}
            self.write_state()
            return
        proc.lifecycle = {'outcome': 'draining', 'remaining': 1 if self.busy(proc) else 0}
        drain = self.timings.drain_seconds() if self.timings else self.drain_seconds
        wait = drain + (proc.active_until - self.mac.clock.time() if self.busy(proc) else 0)
        if wait > timeout + 10:
            self.elapse(timeout + 10, deadline, argv, kwargs)
            raise subprocess.CalledProcessError(1, argv, stderr='Drain did not complete')
        self.elapse(wait, deadline, argv, kwargs)
        proc.lifecycle = {'outcome': 'drained', 'remaining': 0}
        proc.warm = {}
        self.write_state()

    def drain_for(self, argv, kwargs, deadline, timeout, force=False):
        """drain(), with `force` passed only when set (replays replace drain with a 4-argument
        function)."""
        if force:
            return self.drain(argv, kwargs, deadline, timeout, force=True)
        return self.drain(argv, kwargs, deadline, timeout)

    def start_command(self, argv, args, kwargs):
        values, flags = self.parse_start(argv, args)
        start = self.mac.clock.time()
        limit = kwargs.get('timeout')
        deadline = start + limit if limit is not None else float('inf')
        env = kwargs.get('env') or {}
        explicit = values['--config']
        self.migrate(explicit)
        config_path = self.config_path(explicit)
        if values['--idle-timeout'] is not None:
            table = self.read_config(explicit)
            table.setdefault('backend', {})['idle_timeout_mins'] = int(values['--idle-timeout'])
            self.write_config(table, config_path)
        enroll, inventory = False, None
        if self.autopilot_cli():
            choice = self.autopilot_start_choice(argv, values, flags, kwargs, explicit, deadline)
            if isinstance(choice, subprocess.CompletedProcess):
                return choice  # refused (with check=False)
            enroll, inventory, selected = choice
        else:
            selected = [m for m in values['--model'] if self.eligible(m)]
            if '--all' in flags:
                selected = [m.id for m in self.downloaded if self.eligible(m.id)]
            if not selected:
                raise subprocess.CalledProcessError(1, argv, stderr='No models selected.')
        busy = self.lock_busy(argv, kwargs)  # ServiceDrain.prepare takes the lock first
        if busy is not None:
            return busy
        if self.decode_bug() and self.proc and '--force' not in flags:
            # ServiceDrain.prepare can't match the live provider to its (undecodable) state
            # before it stages anything (ServiceDrain.swift:21-29; SHIPPED.md §5.2).
            return self.usage_error(argv, kwargs, GRACEFUL_DRAIN_REFUSAL)
        # withReplacement: stage enabled_models, restore the exact file if the setup fails.
        # (0.9.15 enrolling keeps enabled_models: StartCommand+Daemon.swift:79-86.)
        original = config_path.read_text() if config_path.exists() else None
        if not (enroll and version_tuple(self.version) == AUTOPILOT_VERSION):
            table = self.read_config(explicit)
            table.setdefault('backend', {})['enabled_models'] = selected
            self.write_config(table, config_path)
        try:
            force = '--force' in flags and self.autopilot_cli()
            self.drain_for(argv, kwargs, deadline, int(values['--timeout']), force)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            raise  # a published drain keeps its selection
        except Exception:
            if original is None:
                config_path.unlink()
            else:
                config_path.write_text(original)
            raise
        if self.start_killed:
            # Killed at BloomGauge's timeout before it stopped the drained provider.
            self.start_killed -= 1
            if limit is not None:
                self.mac.sleep(max(0, deadline - self.mac.clock.time()))
            raise subprocess.TimeoutExpired(argv, limit)
        if self.autopilot_cli():
            # completeDaemonReplacement saves the choice before the old provider stops: consent is
            # recorded on every start, "declined" (enabled=false) unless it enrolls
            # (StartDaemonReplacement.swift:8-21, StartCommand+Autopilot.swift:46-61).
            self.ap_save_enrollment(enroll, inventory if enroll else selected, explicit)
        # stopDrainedProvider + installAndStart
        self.end_process('stopped for a start')
        coordinator = values['--coordinator-url'] or (self.read_config(explicit).get('coordinator') or {}).get('url') or COORDINATOR
        out = ['--coordinator-url', coordinator]
        if explicit:
            out += ['--config', os.path.normpath(str(config_path))]
        for m in selected:
            out += ['--model', m]
        if '--local-endpoint' in flags:
            out += ['--local-endpoint', '--port', values['--port'], '--bind', values['--bind']]
            if '--no-auth' in flags:
                out.append('--no-auth')
        self.write_plist(out, {k: env[k] for k in PASSTHROUGH_ENV if env.get(k)})
        self.starts.append((self.mac.clock.time(), argv))
        # LaunchAgent.installAndStart: launchctl enable, then bootstrap (loadService).
        self.disabled = self.unloaded = False
        self.elapse(1, deadline, argv, kwargs)
        self.spawn()
        text = 'Provider started as background service.\n'
        if enroll:  # StartCommand+Daemon.swift:130-135
            text += (
                '  Autopilot: enrolled (Experimental; shadow rollout by default)\n'
                '  Enrollment is not activation. Run `darkbloom autopilot status` for the current mode.\n'
                '  Manage: darkbloom autopilot status | pause | disable\n'
            )
        return subprocess.CompletedProcess(argv, 0, stdout=text, stderr='')

    def autopilot_start_choice(self, argv, values, flags, kwargs, explicit, deadline):
        """0.9.15+: resolveAutopilotChoice and the model selection of `darkbloom start`. Returns
        (enroll, Autopilot inventory, models the launch agent gets) or a refusal. BloomGauge's
        stdin is never a TTY, so no prompt and no picker (the non-TTY picker reads nothing)."""
        v915 = version_tuple(self.version) == AUTOPILOT_VERSION
        choice = True if '--autopilot' in flags else False if '--no-autopilot' in flags else None
        settings, private = self.ap_config(explicit)
        consent = has_consent(settings)
        if private:  # StartCommand+Autopilot.swift:14-17
            if choice is True:
                return self.usage_error(argv, kwargs, 'Autopilot requires a network provider.')
            enroll = False
        elif v915:
            # 0.9.15 refuses --model while enrolled, before any drain or write (:18-20).
            if values['--model'] and (choice if choice is not None else consent):
                return self.usage_error(argv, kwargs, AUTOPILOT_START_REFUSAL)
            if choice is not None:
                enroll = choice
            else:
                enroll = consent if settings['consent_recorded'] else False  # (:25-28)
        else:
            # 0.9.16 (#1305, StartCommand+Autopilot.swift:14-29): no refusal; the saved choice.
            enroll = choice if choice is not None else consent
        hosted = [m for m in values['--model'] if self.eligible(m)]
        if '--all' in flags:
            hosted = [m.id for m in self.downloaded if self.eligible(m.id)]
        if enroll and v915:
            approved = None if choice is True or not consent else set(settings['selected_models'])
            inventory = self.ap_verified_inventory(argv, kwargs, deadline, approved)
            if not isinstance(inventory, list):
                return inventory
            return True, inventory, inventory  # the launch agent lists the set
        if not hosted:
            if v915:
                raise subprocess.CalledProcessError(1, argv, stderr='No models selected.')
            return self.usage_error(argv, kwargs, 'No models selected.')  # StartModelSelection.swift:19
        if not enroll:
            return False, None, hosted
        # 0.9.16 enrolled: the startup models stay the selection, the inventory is re-verified
        # with them (StartModelSelection.swift:13-26; StartCommand+Autopilot.swift:83).
        approved = None if choice is True or not consent else set(settings['selected_models']) | set(hosted)
        inventory = self.ap_verified_inventory(argv, kwargs, deadline, approved)
        if not isinstance(inventory, list):
            return inventory
        if not set(hosted) <= set(inventory):
            return self.usage_error(
                argv, kwargs,
                'The selected startup models could not all be verified for Autopilot. Retry after '
                'any model update finishes, or use --no-autopilot.',
            )
        return True, inventory, hosted

    def ap_inventory(self, approved=None):
        """downloadedAutopilotInventory (StartCommand+Autopilot.swift:74-127): every downloaded
        model in the active catalog that fits this Mac and its runtime, optionally only the
        `approved` ones. Returns (ids, seconds its weight hashing takes)."""
        catalog = {m['id']: m for m in self.mac.network.catalog}
        ids = []
        for model in sorted(self.downloaded, key=lambda m: m.id):
            row = catalog.get(model.id)
            if approved is not None and model.id not in approved:
                continue
            if not row or row.get('active') is False or (row.get('min_ram_gb') or 0) > self.mac.memory_gb:
                continue
            if self.eligible(model.id):
                ids.append(model.id)
        return ids, sum(MODELS[m].gb for m in ids) * self.verify_seconds_per_gb

    def ap_verified_inventory(self, argv, kwargs, deadline, approved):
        """The inventory after "Checking downloaded network models (no model downloads)...": every
        model hashed in turn (minutes, ModelDownloader+Selection.swift:46-83), or the refusal."""
        ids, seconds = self.ap_inventory(approved)
        self.elapse(seconds, deadline, argv, kwargs)
        if approved is not None and set(ids) != set(approved):
            return self.usage_error(argv, kwargs, INVENTORY_CHANGED)
        if not ids:
            return self.usage_error(argv, kwargs, NO_INVENTORY)
        return ids

    def ap_write(self, explicit=None, **changes):
        """Darkbloom re-encodes the whole decoded [backend.model_autopilot] with `changes`
        (withMutableConfig); returns the new settings."""
        table = self.read_config(explicit)
        section = dict(ap_settings(table.get(AP_SECTION)))
        section.update(changes)
        table[AP_SECTION] = section
        self.write_config(table, self.config_path(explicit))
        return section

    def ap_save_enrollment(self, enabled, models, explicit=None):
        """saveAutopilotEnrollment (StartCommand+Autopilot.swift:46-61)."""
        before = ap_settings(self.read_config(explicit).get(AP_SECTION))
        selected = sorted(set(models)) if enabled else before['selected_models']
        return self.ap_write(
            explicit,
            enabled=bool(enabled),
            consent_recorded=True,
            paused=before['paused'] if enabled and has_consent(before) else False,
            selected_models=selected,
            pinned_models=[p for p in before['pinned_models'] if p in selected],
            revision=new_revision(),
        )

    def print_disabled(self):
        """`launchctl print-disabled gui/<uid>` (disabled_form). In the modern form the
        watchdog's label and the legacy provider label (disabled by `darkbloom stop`, never
        re-enabled by a start) are listed too, as on Andrew's Mac: only LABEL may count."""
        if self.disabled_form == 'legacy':
            rows = [(LABEL, 'true' if self.disabled else 'false')]
        else:
            rows = [
                (LABEL, 'disabled' if self.disabled else 'enabled'),
                ('io.darkbloom.watchdog', 'enabled'),
                ('dev.darkbloom.provider', 'disabled'),
            ]
        text = ''.join('\t\t"%s" => %s\n' % row for row in rows)
        return 'disabled services = {\n%s\t}\n' % text

    def stop_command(self, argv, kwargs, args=()):
        start = self.mac.clock.time()
        limit = kwargs.get('timeout')
        deadline = start + limit if limit is not None else float('inf')
        if self.autopilot_cli():  # StopCommand.swift: DrainOptions (--timeout, --force)
            values, given, _ = self.options(argv, list(args), {'--timeout': '600'}, ('--force', '--uninstall'))
            force = '--force' in given
            busy = self.lock_busy(argv, kwargs)
            if busy is not None:
                return busy
            if self.decode_bug() and self.proc and not force:
                return self.usage_error(argv, kwargs, GRACEFUL_DRAIN_REFUSAL)
            self.drain_for(argv, kwargs, deadline, int(values['--timeout']), force)
        else:
            busy = self.lock_busy(argv, kwargs)
            if busy is not None:
                return busy
            self.drain(argv, kwargs, deadline, 600)
        self.end_process('stopped')
        return subprocess.CompletedProcess(argv, 0, stdout='', stderr='')

    def restart_command(self, argv, args, kwargs):
        """`darkbloom restart` (RestartCommand.swift:28-55): drain the running provider, relaunch
        the same launch agent (plist, provider.toml and the Autopilot enrollment unchanged; a
        stopped but installed service is started), then wait up to --startup-timeout (180 s)
        for a fresh authorization (ServiceDrain.waitForRestart, :143-163)."""
        values, given, _ = self.options(
            argv, args, {'--timeout': '600', '--startup-timeout': '180', '--config': None}, ('--force',)
        )
        start = self.mac.clock.time()
        limit = kwargs.get('timeout')
        deadline = start + limit if limit is not None else float('inf')
        force = '--force' in given
        wait_for = int(values['--startup-timeout'])
        if not 1 <= wait_for <= 3600:
            return self.usage_error(argv, kwargs, '--startup-timeout must be between 1 and 3600 seconds')
        was_loaded = not self.unloaded
        if not self.plist_path.exists() and not was_loaded:
            return self.usage_error(argv, kwargs, RESTART_NOT_INSTALLED)
        busy = self.lock_busy(argv, kwargs)
        if busy is not None:
            return busy
        proc = self.proc
        if proc and self.decode_bug() and not force:
            return self.usage_error(argv, kwargs, GRACEFUL_DRAIN_REFUSAL)
        previous = proc.pid if proc else None
        self.drain_for(argv, kwargs, deadline, int(values['--timeout']), force)
        self.end_process('restart')
        self.disabled = self.unloaded = False  # LaunchAgent.restartAfterDrain
        with self.lock:
            self.restarts.append((self.mac.clock.time(), argv))
        self.spawn()
        text = (
            'Drained provider relaunched; waiting for fresh authorization...\n'
            if was_loaded
            else 'Provider started.\n'
        )
        until = self.mac.clock.time() + wait_for
        while not self.restart_ready(previous):
            if self.mac.clock.time() >= until:
                return self.usage_error(argv, kwargs, RESTART_UNCONFIRMED % wait_for, text)
            self.elapse(min(1, until - self.mac.clock.time()), deadline, argv, kwargs)
        path = 'app_attest' if self.attest_only else 'legacy'
        text += 'Provider restarted and freshly authorized (%s).\n  darkbloom status  Check status\n' % path
        return self.done(argv, kwargs, text)

    def restart_ready(self, previous):
        """ServiceDrain.restartReady: a new process whose daemon-state (readable: not 0.9.15)
        carries a fresh online trust with a legacy or App Attest authorization."""
        proc, now = self.proc, self.mac.clock.time()
        return bool(
            not self.decode_bug()
            and proc
            and proc.pid != previous
            and proc.trusted_at is not None
            and now >= proc.trusted_at
            and not getattr(proc, 'refused', False)
            and not self.offline
            and not (self.trust_events and self.trust_event(now))
        )

    # -- add-on holds (d-inference #1620) --------------------------------------------------

    HOLD_LEASES = range(30, 601)
    HOLD_DRAIN_SECONDS = 120  # accepted requests finish within this, then they are cancelled

    def hold_row(self, hold):
        return {
            'hold_id': hold['id'],
            'addon': hold['addon'],
            'state': hold['state'],
            'since_ms': int(hold['since'] * 1000),
            'lease_expires_at_ms': int(hold['lease_until'] * 1000),
            'vm_bytes': 0,
        }

    def hold_addon(self, name, lease=600, lock=False):
        """An add-on (the Darkbloom Sandbox) holds the provider through its local socket: one hold
        per name, `lock` the machine lock its VMs keep (a lease then outlives its expiry)."""
        now = self.mac.clock.time()
        with self.lock:
            hold = self.holds.get(name)
            if hold is None:
                self.hold_ids += 1
                hold = self.holds[name] = {
                    'id': 'hold-%d' % self.hold_ids, 'addon': name, 'state': 'draining',
                    'since': now, 'lease_until': now, 'lock': lock,
                }
            hold['lease_until'] = now + lease
            hold['lock'] = lock
        self.write_state()
        return hold

    def lock_held(self):
        return any(h['lock'] for h in self.holds.values())

    def step_holds(self, now):
        """Lease expiry ends a hold only while no add-on holds the machine lock (fail-open); a
        draining hold becomes held once the accepted work ends (or 120 s passed) and every model
        unloads."""
        proc = self.proc
        changed = False
        with self.lock:
            if not self.lock_held():
                for name in [n for n, h in self.holds.items() if now >= h['lease_until']]:
                    del self.holds[name]
                    changed = True
            for hold in self.holds.values():
                if hold['state'] == 'draining' and proc and (
                    not self.busy(proc) or now - hold['since'] >= self.HOLD_DRAIN_SECONDS
                ):
                    hold['state'] = 'held'
                    changed = True
                    for model in list(proc.warm):
                        del proc.warm[model]
                        self.unloads.append((now, model))
                    proc.loading = None
                    self.loaded_store = []
                elif hold['state'] == 'draining' and not proc:
                    hold['state'] = 'held'
                    changed = True
        if changed and proc:
            self.write_state()

    def sandbox_status(self):
        """(stdout, exit status) of `sandbox status --json`. Carries the fields BloomGauge must
        never pass on (host id, console link, disk paths) so tests can prove it drops them."""
        s = self.sandbox
        if s.get('raw') is not None:  # any text at all, for the unreadable cases
            return s['raw'], s.get('status_exit', 0)
        if s['state'] == 'not_installed':
            return json.dumps({'schema': 1, 'installed': False, 'state': 'not_installed'}), 1
        accepting = s['accepting'] and s['state'] != 'paused'
        doc = {
            'schema': 1, 'installed': True, 'version': s['version'], 'state': s['state'],
            'detail': s['detail'], 'accepting': accepting, 'jobs_running': s['jobs_running'],
            'last_update_check': 1767225600,
            'host_id': 'host-0000', 'console_url': 'https://console.example.test/h/host-0000',
            'disks': [{'name': 'disk-a', 'path': '/Volumes/Example/Sandbox', 'root': '/Example'}],
            'images': s['images'], 'agent_sessions': s['agent_sessions'],
        }  # fmt: skip
        if s['jobs_running'] is None:
            del doc['jobs_running']
        if s['workspaces'] is not None:
            doc['workspaces'] = {'count': s['workspaces'], 'root': '/Example/workspaces'}
        if s['cache'] is not None:
            doc['cache'] = {'used_bytes': s['cache'][0], 'max_bytes': s['cache'][1], 'root': '/Example/cache'}
        if s['report_slots']:
            reports = s['state'] in ('ready', 'running', 'paused', 'updating')
            doc['slots'] = {}
            for name in s['report_slots']:
                doc['slots'][name] = {'total': s[name]}
                if reports:
                    doc['slots'][name]['free'] = s[name] - s['used'][name] if accepting else 0
        return json.dumps(doc), 0

    def sandbox_command(self, argv, args, kwargs):
        """`darkbloom sandbox status --json|pause|resume|setup ...` as the docs describe them: pause
        and resume exit 0 also when already so, 1 not installed, 64 add-on too old; setup refuses
        without both counts (the real one may apply a larger plan), exits 1 not installed, 3 not
        enrolled, 2 can't host, 4 a job is running (nothing changed), and repairs a stopped or
        errored add-on. `hang` raises the timeout; `job_on_setup` starts a job as setup begins."""
        s = self.sandbox
        name = args[0] if args else ''
        with self.lock:
            s.setdefault('calls', []).append(list(args))
        if name == 'status':
            out, code = self.sandbox_status()
            return self.fail(argv, kwargs, code, '', out) if code else self.done(argv, kwargs, out)
        if name not in ('pause', 'resume', 'setup'):
            return self.usage_error(argv, kwargs, "Unexpected argument '%s'" % name)
        if s.get('hang'):
            raise subprocess.TimeoutExpired(argv, kwargs.get('timeout') or 0)
        if s.get('exit'):  # any other exit code (130 interrupted), with text that must never be logged
            return self.fail(argv, kwargs, s['exit'], 'SECRET-STDERR-TEXT', 'SECRET-STDOUT-TEXT')
        if s['state'] == 'not_installed' or (name == 'setup' and s['state'] in ('waiting_for_approval', 'waitlisted', 'enrolling')):
            return self.fail(argv, kwargs, 1, 'The Sandbox needs a person at the screen.')
        if name != 'setup':
            if s['too_old']:
                return self.usage_error(argv, kwargs, 'Unknown command: %s' % name)
            if name == 'pause' and s['state'] in ('ready', 'running', 'downloading_images', 'paused'):
                s['state'] = 'paused'
            elif name == 'resume' and s['state'] == 'paused':
                s['state'] = 'running' if s['jobs_running'] else 'ready'
            return self.done(argv, kwargs)
        values, given, _ = self.options(
            argv, args[1:], {'--linux-slots': None, '--macos-slots': None}, ('--yes', '--no-browser')
        )
        if None in values.values() or given != {'--yes', '--no-browser'}:
            return self.usage_error(argv, kwargs, 'setup needs --yes, --no-browser and both slot counts')
        try:
            linux, macos = int(values['--linux-slots']), int(values['--macos-slots'])
        except ValueError:
            return self.usage_error(argv, kwargs, 'slot counts must be whole numbers')
        if not (0 <= linux <= 16 and 0 <= macos <= 2 and linux + macos):
            return self.usage_error(argv, kwargs, 'Linux slots 0-16, macOS slots 0-2, not both 0')
        if not s['enrolled']:
            return self.fail(argv, kwargs, 3, 'This Mac is not enrolled.')
        if not s['can_host']:
            return self.fail(argv, kwargs, 2, 'This Mac cannot host Sandbox jobs.')
        if s['job_on_setup'] and not s['jobs_running']:
            s['jobs_running'], s['used']['macos'] = 1, min(1, s['macos'])
            s['state'] = 'running'
        if s['jobs_running']:
            return self.fail(argv, kwargs, 4, 'A job is running. Nothing was changed.')
        if s['state'] in ('stopped', 'error') and not s['repairs']:
            return self.fail(argv, kwargs, 1, 'The Sandbox could not be repaired.')
        s.update(linux=linux, macos=macos)
        if s['repairs']:  # `repairs` False: a stuck slot stays taken after setup (the unproven case)
            s['used'] = {'linux': 0, 'macos': 0}
        if s['state'] in ('stopped', 'error'):
            s['state'], s['detail'] = 'ready', None
            s['report_slots'] = ['linux', 'macos']
        return self.done(argv, kwargs)

    def addon_command(self, argv, args, kwargs):
        """`darkbloom addon status|hold|release` (AddonCommand.swift): plain-text output, a
        ValidationError (exit 64) for every refusal."""
        now = self.mac.clock.time()
        name = args[0] if args else 'status'
        rest = list(args[1:])
        if name not in ('status', 'hold', 'release'):
            raise subprocess.CalledProcessError(64, argv, stderr="Error: Unexpected argument '%s'" % name)
        lease = 600
        force = False
        if name == 'hold':
            values, _, _ = self.options(argv, rest, {'--lease-seconds': '600'})
            try:
                lease = int(values['--lease-seconds'])
            except ValueError:
                return self.usage_error(argv, kwargs, "The value '%s' is invalid for '--lease-seconds'" % values['--lease-seconds'])
            if lease not in self.HOLD_LEASES:
                return self.usage_error(argv, kwargs, '--lease-seconds must be between 30 and 600')
        elif name == 'release':
            _, given, _ = self.options(argv, rest, {}, ('--force',))
            force = '--force' in given
        elif rest:
            return self.usage_error(argv, kwargs, "Unexpected argument '%s'" % rest[0])
        proc = self.proc
        if not proc or self.asleep:
            return self.usage_error(argv, kwargs, 'No running provider found. Start it with `darkbloom start`.')
        if not proc.addon:
            return self.usage_error(
                argv, kwargs,
                'The running provider does not serve add-on holds. Upgrade it; standalone --local servers do not support add-ons.',
            )
        outcome = 'ok'
        try:
            if name == 'hold':
                switching = proc.model_switch is not None and proc.model_switch['outcome'] == 'draining'
                if proc.lifecycle['outcome'] != 'serving' or switching:
                    outcome = 'unavailable'
                    return self.usage_error(argv, kwargs, 'The provider is stopping or switching models; no hold was placed.')
                hold = self.hold_addon('operator', lease, lock=self.holds.get('operator', {}).get('lock', False))
                if hold['state'] == 'draining' and not self.busy(proc):
                    self.step_holds(now)
            elif name == 'release':
                if self.lock_held() and not force:
                    outcome = 'machine-lock'
                    return self.usage_error(
                        argv, kwargs,
                        'An add-on holds the machine lock, so its VMs may still be running; nothing was released. Pass --force to release anyway.',
                    )
                with self.lock:
                    self.holds.clear()
                self.write_state()
            return self.done(argv, kwargs, self.hold_lines(now))
        finally:
            with self.lock:
                self.hold_calls.append((now, name + (' --force' if force else ''), outcome))

    def hold_lines(self, now):
        """Addon.lines: the status text `darkbloom addon` prints."""
        with self.lock:
            holds = list(self.holds.values())
        if holds:
            lines = ['Add-on holds:']
            for hold in holds:
                remaining = int(math.ceil(hold['lease_until'] - now))
                lease = 'lease expires in %ds' % remaining if remaining > 0 else 'lease expired (kept while the machine lock is held)'
                lines.append('  %s: %s since %s; %s' % (hold['addon'], hold['state'], hold['since'], lease))
        else:
            lines = ['Add-on holds: none; the provider serves normally.']
        lines.append('Machine lock: %s' % ('held (add-on VMs may be running)' if self.lock_held() else 'free'))
        return '\n'.join(lines) + '\n'

    def switch_command(self, argv, args, kwargs):
        """`darkbloom switch` (SwitchCommand.swift:26-87; ProviderLoop+ModelSwitch.swift:6-56):
        the running session's hosted models change after a drain, without a restart; busy while
        Autopilot is enrolled (any phase) or a command runs."""
        models, flags, timeout = [], set(), 600
        i = 0
        while i < len(args):
            if args[i] == '--model' and i + 1 < len(args):
                models.append(args[i + 1])
                i += 2
            elif args[i] == '--timeout' and i + 1 < len(args):
                timeout = int(args[i + 1])
                i += 2
            elif args[i] == '--all':
                flags.add('--all')
                i += 1
            else:
                raise subprocess.CalledProcessError(64, argv, stderr="Error: Unknown option '%s'" % args[i])
        start = self.mac.clock.time()
        limit = kwargs.get('timeout')
        deadline = start + limit if limit is not None else float('inf')
        proc = self.proc
        fresh = bool(proc and proc.written_at is not None and start - proc.written_at <= 90)
        if not fresh or self.decode_bug():  # requireLiveState (:70-87)
            return self.usage_error(argv, kwargs, NO_LIVE_IDENTITY)
        if not self.live_switch:
            return self.usage_error(argv, kwargs, NO_LIVE_SWITCH)
        if '--all' in flags:
            selected = [m.id for m in self.downloaded if self.eligible(m.id)]
        else:
            invalid = [m for m in models if not self.eligible(m)]
            if invalid:
                return self.usage_error(
                    argv, kwargs,
                    'Selection rejected; missing or unsupported local model(s): %s. No models were '
                    'changed.' % ', '.join(invalid),
                )
            selected = list(dict.fromkeys(models))
        if not selected:
            return self.usage_error(argv, kwargs, 'No models selected; the running provider was not changed.')
        busy = self.lock_busy(argv, kwargs)  # SwitchCommand.swift:52, before the request
        if busy is not None:
            return busy
        text = 'Switch requested: waiting for validation, graceful drain and same-session inventory confirmation.\n'
        with self.lock:
            self.switches.append((start, argv))
        if self.autopilot_cli():
            settings, private = self.ap_config(proc.explicit)  # refreshAutopilotSettings first
            if (has_consent(settings) and not private) or self.ap_running:
                return self.usage_error(argv, kwargs, AUTOPILOT_SWITCH_BUSY, text)
        # Admission closes for the whole drain; a drain past --timeout ends timedOut with it STILL
        # closed ("repeat darkbloom switch to reconcile, or use darkbloom restart"); a later switch
        # (reconciling, or to another set) drains again. --timeout 0 with a request unfinished
        # times out at once.
        waiting = proc.active_until - start if self.busy(proc) else 0
        left = 1 if waiting else 0
        proc.model_switch = {'outcome': 'draining', 'remaining': left}
        self.write_state()
        drain = self.drain_seconds + waiting
        if drain > timeout + 10 or (timeout == 0 and waiting):
            self.elapse(0 if timeout == 0 else timeout + 10, deadline, argv, kwargs)
            left = 1 if self.busy(self.proc) else 0
            self.proc.model_switch = {'outcome': 'timedOut', 'remaining': left}
            self.write_state()
            # Darkbloom 0.10.0 on a real Mac (Oct 23): exit 64, and "timedOut" is only in
            # daemon-state model_switch.outcome, not in these words.
            return self.fail(
                argv, kwargs, 64,
                'Error: Model-switch drain deadline expired; no accepted request was cancelled. '
                'Admission remains closed; repeat darkbloom switch to reconcile, or use '
                'darkbloom restart.', text,
            )
        self.elapse(drain, deadline, argv, kwargs)
        proc = self.proc
        if not proc:
            return self.fail(
                argv, kwargs, 1,
                'Error: The target provider exited. Switch success is unconfirmed; no replacement '
                'was launched.', text,
            )
        now = self.mac.clock.time()
        proc.models = sorted(selected)
        table = self.read_config(proc.explicit)
        table.setdefault('backend', {})['enabled_models'] = list(selected)
        self.write_config(table, self.config_path(proc.explicit))
        for model in [m for m in proc.warm if m not in selected]:
            del proc.warm[model]
            self.unloads.append((now, model))
        if not proc.warm and not proc.loading:
            self.begin_load(proc, selected[0], now, 'switch')
        proc.model_switch = {'outcome': 'committed', 'remaining': 0}
        self.write_state()
        text += 'Hosted models switched (provider process and coordinator session unchanged):\n'
        text += ''.join('  %s\n' % m for m in selected)
        return self.done(argv, kwargs, text)

    def autopilot_command(self, argv, args, kwargs):
        """`darkbloom autopilot [status|enable|models|disable|pause|resume|pin|unpin]` (0.9.15+,
        CLI/Autopilot/*.swift). Only enable/models drain and restart (they are `start
        --autopilot`); the others edit provider.toml, which the daemon reads within a 10-s tick."""
        if not args or args[0].startswith('-'):
            sub, rest = 'status', list(args)
        else:
            sub, rest = args[0], list(args[1:])
        if sub in ('enable', 'models'):
            return self.start_command(argv, ['--autopilot'] + rest, kwargs)
        if sub == 'status':
            values, given, _ = self.options(argv, rest, {'--config': None}, ('--json',))
            return self.autopilot_status(argv, kwargs, values['--config'], '--json' in given)
        if sub not in ('disable', 'pause', 'resume', 'pin', 'unpin'):
            return self.usage_error(argv, kwargs, "Unexpected argument '%s'" % sub)
        values, _, ids = self.options(argv, rest, {'--config': None}, (), positional=sub in ('pin', 'unpin'))
        explicit = values['--config']
        before = ap_settings(self.read_config(explicit).get(AP_SECTION))
        if sub == 'disable':  # setModelAutopilot(enabled: false) (AutopilotConfiguration.swift:15-33)
            self.ap_write(explicit, enabled=False, consent_recorded=True, paused=False, revision=new_revision())
            return self.done(argv, kwargs, AUTOPILOT_DISABLED + '\n')
        if not has_consent(before):  # changeAutopilotPolicy (AutopilotConfiguration.swift:5-12)
            return self.usage_error(argv, kwargs, AUTOPILOT_NOT_ENROLLED)
        if sub in ('pause', 'resume'):
            self.ap_write(explicit, paused=sub == 'pause', revision=new_revision())
            return self.done(argv, kwargs, 'Autopilot %s requested.\n' % sub)
        if sub == 'pin':
            if not set(ids) <= set(before['selected_models']):
                return self.usage_error(argv, kwargs, 'Pins must be selected Autopilot models.')
            pins = sorted(set(before['pinned_models']) | set(ids))
        else:
            pins = [p for p in before['pinned_models'] if p not in ids]
        self.ap_write(explicit, pinned_models=pins, revision=new_revision())
        return self.done(argv, kwargs, 'Pins updated.\n')

    def autopilot_status(self, argv, kwargs, explicit, as_json):
        """`darkbloom autopilot status [--json]` (AutopilotStatusCommand.swift): the configured
        section plus the live snapshot, phase and operation of a fresh daemon; on 0.9.15 the
        live part is always missing (the decode bug)."""
        settings = ap_settings(self.read_config(explicit).get(AP_SECTION))
        proc, now = self.proc, self.mac.clock.time()
        fresh = bool(
            proc and not self.decode_bug() and proc.written_at is not None and now - proc.written_at <= 90
        )
        live = self.ap_snapshot(proc, now) if fresh else None
        phase = self.ap_phase(proc, now) if fresh else None
        operation = self.ap_operation(camel=True) if fresh else None
        if as_json:  # printJSON: pretty-printed, sorted keys (Darkbloom.swift:269-277)
            body = {'configured': settings, 'live': live, 'phase': phase, 'operation': operation}
            return self.done(argv, kwargs, json.dumps(body, indent=2, sort_keys=True) + '\n')
        described = {
            None: 'daemon not reporting',
            'shadow': 'shadow (not activated; no automatic model changes)',
            'waiting': 'waiting (not activated; no current coordinator control)',
        }
        lines = [
            'Autopilot - Experimental: %s' % ('enrolled' if has_consent(settings) else 'off'),
            '  Live state: %s' % described.get(phase, phase),
        ]
        if live and live['revision'] != settings['revision']:
            lines.append('  Configuration change waiting to apply')
        lines.append('  Selected: %s' % ', '.join(settings['selected_models']))
        lines.append('  Pinned: %s' % (', '.join(settings['pinned_models']) or 'none'))
        if live:
            lines.append('  Loaded in memory: %s' % ', '.join(r['model_id'] for r in live['resident_models']))
            if live.get('active_command_id'):
                lines.append('  Transition: %s' % live['active_command_id'])
            if live.get('last_command_status'):
                lines.append('  Last transition: %s' % live['last_command_status'])
        if operation:
            lines.append('  Reason: %s' % operation['reason'].replace('_', ' '))
            if operation.get('target'):
                lines.append('  Target: %s' % operation['target'])
            if operation['releasing']:
                lines.append('  Release: %s' % ', '.join(operation['releasing']))
            if operation.get('elapsedMs') is not None:
                lines.append('  Last transition: %.1f s' % (operation['elapsedMs'] / 1000))
        lines += [
            '  Pause/resume: darkbloom autopilot pause | resume',
            '  Change selection: darkbloom autopilot models',
        ]
        return self.done(argv, kwargs, '\n'.join(lines) + '\n')

    # -- user and Darkbloom actions outside BloomGauge ------------------------------

    def restart(self, version=None):
        """`darkbloom restart` or a self-update: drain, relaunch from the same plist."""
        if self.proc:
            self.proc.lifecycle = {'outcome': 'draining', 'remaining': 0}
            self.mac.sleep(self.drain_seconds)
            self.end_process('restart')
        if version:
            self.version = version
        self.disabled = False
        self.spawn()

    def failed_restart(self):
        """`darkbloom restart` whose relaunch fails (Sep 29 08:19: "launchctl bootstrap failed:
        5: Input/output error"): drained and gone, the agent enabled but not loaded."""
        if self.proc:
            self.proc.lifecycle = {'outcome': 'draining', 'remaining': 0}
            self.mac.sleep(self.drain_seconds)
            self.end_process('restart')
        self.unloaded = True

    def crash(self, relaunch_after=None):
        """The provider process dies. `relaunch_after`: Darkbloom's watchdog kickstarts the
        (still loaded) job after that many seconds down (300 in the field)."""
        self.end_process('crashed')
        if relaunch_after is not None:
            self.schedule(relaunch_after, self.relaunch)

    def relaunch(self):
        """Darkbloom's watchdog: `launchctl kickstart` of a loaded, enabled job not running."""
        if not self.proc and not self.disabled and not self.unloaded:
            self.spawn()

    def schedule(self, delay, action):
        """Run `action` once the virtual clock reaches now + `delay` (from step())."""
        self.sequence += 1
        self.scheduled.append([self.mac.clock.time() + delay, self.sequence, action])
        self.scheduled.sort(key=lambda item: (item[0], item[1]))

    def run_scheduled(self, now):
        while self.scheduled and self.scheduled[0][0] <= now:
            _, _, action = self.scheduled.pop(0)
            action()

    def self_update(self, version, drain=120, fail_first=False, relaunch_after=300, stabilize=600,
                    rollback_to=None):
        """Darkbloom's auto-update (AutoUpdateController): a 120-s drain while serving, then a
        kickstart of the new bundle; the watchdog promotes it after 600 s of fresh heartbeats.
        `fail_first`: the new version's first start exits at once and the watchdog relaunches
        it after `relaunch_after` s down. `rollback_to`: the new version has 0.9.15's decode
        bug, so its watchdog never promotes it and rolls back to that version (false_rollback).
        Returns the record ('promoted' once known)."""
        now = self.mac.clock.time()
        record = {'start': now, 'version': version, 'relaunched': None, 'promoted': None}
        self.updates.append(record)
        proc = self.proc
        if proc:
            proc.lifecycle = {'outcome': 'draining', 'remaining': 1 if self.busy(proc) else 0}
            self.write_state()

        def promoted():
            if record['promoted'] is not None and self.version == version:
                self.watchdog_log('v%s passed %ds stabilization; promoted' % (version, stabilize))

        def healthy():
            if not self.proc:
                self.relaunch()
            at = self.mac.clock.time()
            if rollback_to and self.decode_bug():
                record.update(relaunched=at)
                self.false_rollback(rollback_to)
                return
            record.update(relaunched=at, promoted=at + stabilize)
            self.schedule(stabilize, promoted)

        def install():
            self.end_process('update')
            self.version = version
            if fail_first and not self.disabled and not self.unloaded:
                self.spawn()
                self.end_process('update start failed')
                self.watchdog_log('v%s failed start 1/3' % version)
                self.schedule(relaunch_after, healthy)
            else:
                healthy()

        self.schedule(drain, install)
        return record

    def false_rollback(self, predecessor, seconds=319):
        """0.9.15's update watchdog can't decode daemon-state either (WatchdogCommand.swift:46),
        so it never sees the healthy provider's fresh heartbeat: `seconds` after each launch it
        charges a failed start and restarts it; at 3/3 it quarantines the version and restores
        `predecessor` (WatchdogCommand.swift:182, WatchdogRecoveryService.swift:285,313; Andrew's
        Mac Oct 1 18:08-18:25, SHIPPED.md §5.5). Scheduled from now."""
        version = self.version

        def charge(count):
            if self.version != version:
                return
            self.watchdog_log(
                'new version has no fresh heartbeat %ds after launch — treating it as a failed start' % seconds
            )
            self.watchdog_log('v%s failed start %d/3' % (version, count))
            self.end_process('watchdog: failed start %d/3' % count)
            if count >= 3:
                self.watchdog_log('quarantined v%s and restored verified predecessor v%s' % (version, predecessor))
                self.quarantine = {'version': version, 'failure_count': 3,
                                   'reason': 'automatic rollback after 3 failed starts'}
                self.version = predecessor
            if not self.disabled and not self.unloaded:
                self.spawn()
            if count < 3:
                self.schedule(seconds, lambda: charge(count + 1))

        self.schedule(seconds, lambda: charge(1))

    def watchdog_log(self, text):
        """A line of ~/.darkbloom/watchdog.log as Darkbloom's watchdog writes it (UTC):
        '[2026-09-28T04:06:11Z] watchdog: v0.9.11 passed 600s stabilization; promoted'."""
        from datetime import datetime, timezone

        at = datetime.fromtimestamp(self.mac.clock.time(), timezone.utc)
        path = self.home / '.darkbloom/watchdog.log'
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a') as f:
            f.write('[%s] watchdog: %s\n' % (at.strftime('%Y-%m-%dT%H:%M:%SZ'), text))

    def lock_out(self):
        """The running session stays online and paid base but gets no routed work (Sep 29
        06:55-08:41; #1238)."""
        if self.proc:
            self.proc.refused = True
            self.write_state()

    def unload(self, model):
        """A model unloads without BloomGauge (Autopilot's idle_surplus, an engine unload)."""
        proc = self.proc
        if proc and model in proc.warm:
            del proc.warm[model]
            self.unloads.append((self.mac.clock.time(), model))
            self.residual = True
            if self.unload_cache:
                self.file_cache_gb = round(self.file_cache_gb + MODELS[model].gb, 2)
            if self.unload_hidden_gb:
                self.hidden_cache_gb = self.unload_hidden_gb
            self.loaded_store = sorted(proc.warm)
            self.write_state()

    def trust_window(self, seconds, status='untrusted', level='none', reason='no response',
                     path='none'):
        """The coordinator distrusts this Mac for `seconds` from now (a network-wide App Attest
        drop, failing challenges): daemon-state trust shows it, no work, no base reward."""
        now = self.mac.clock.time()
        authorization = {'path': path, 'reason': 'app_attest_qualification_required', 'protocol': 1}
        trust = {'trust_level': level, 'status': status, 'reason': reason, 'received_at': now,
                 'authorization': authorization}
        event = {'start': now, 'end': now + seconds, 'trust': trust}
        self.trust_events.append(event)
        self.write_state()
        return event

    def trust_event(self, now):
        for event in self.trust_events:
            if event['start'] <= now < event['end']:
                return event
        return None

    def wake(self):
        """macOS woke: Darkbloom reconnects and the coordinator verifies the Mac again."""
        self.asleep = self.offline = False
        proc = self.proc
        if proc and proc.registered_at is not None:
            now = self.mac.clock.time()
            proc.trusted_at = max(proc.trusted_at or now, now + self.wake_trust_delay)
            proc.untrusted_until = None
            proc.written_at = None  # write at the first step
            if self.timings:  # a reconnect: routing measures the Mac again
                proc.first_job_at = now + self.timings.first_job()

    def earning_ready(self, now=None):
        """The coordinator's base-reward verdict (darkbloom-code §1.1): connected, trusted,
        admitting work and a model warm. A refused session (Sep 29) is still paid base. With
        `timings`, only from the first settlement after eligibility began (RealisticTimings)."""
        now = self.mac.clock.time() if now is None else now
        ready = self.base_eligible(now)
        if not ready or self.timings is None:
            return ready
        since = self.eligible_since
        return since is not None and now >= self.timings.paid_from(since)

    def base_eligible(self, now):
        proc = self.proc
        return bool(
            proc
            and not self.asleep
            and not self.offline
            and proc.trusted_at is not None
            and now >= proc.trusted_at
            and self.admits(proc)
            and proc.warm
            and not self.trust_event(now)
            and not self.lost(proc, now)
        )

    def lost(self, proc, now, what='base'):
        """A session the coordinator lost (lost_sessions), for the base reward or for 'work'."""
        until = self.lost_until[0 if what == 'base' else 1]
        return bool(proc and getattr(proc, 'lost', False) and now < until)

    def set_idle(self, minutes):
        """`darkbloom idle N`: provider.toml's idle policy; applies at the next restart."""
        table = self.read_config()
        table.setdefault('backend', {})['idle_timeout_mins'] = minutes
        self.write_config(table)

    # -- Darkbloom Autopilot (0.9.15+) ------------------------------------------------

    def autopilot_cli(self):
        """This Darkbloom (CLI and daemon) has Autopilot (0.9.15+)."""
        return version_tuple(self.version) >= AUTOPILOT_VERSION

    def decode_bug(self):
        """0.9.15's CLI and watchdog can't decode its own daemon-state (SHIPPED.md FIRST ANSWER c)."""
        if not self.autopilot_cli():
            return False
        if self.drain_bug is not None:
            return bool(self.drain_bug)
        return version_tuple(self.version) == DECODE_BUG_VERSION

    @staticmethod
    def daemon_ap(proc):
        return version_tuple(proc.version) >= AUTOPILOT_VERSION

    @staticmethod
    def state_key(proc):
        """The snapshot's daemon-state key: `autopilot` on 0.9.15, `autopilot_state` from 0.9.16
        on, so a 0.9.15 watchdog still left running can read the heartbeat (v0.9.16
        ProviderCore/Service/DaemonState+Coding.swift:4-18,83)."""
        return 'autopilot' if version_tuple(proc.version) == AUTOPILOT_VERSION else 'autopilot_state'

    def ap_config(self, explicit=None):
        """(settings, private_only) from provider.toml."""
        table = self.read_config(explicit)
        return ap_settings(table.get(AP_SECTION)), (table.get('coordinator') or {}).get('private_only') is True

    def ap_consented(self, proc):  # autopilotConsented (ProviderLoop+AutopilotControl.swift:8-10)
        return has_consent(proc.ap_settings) and not proc.ap_private

    def ap_lease_valid(self, proc, now):  # autopilotControlIsValid (ProviderLoop+Autopilot.swift:8-12)
        lease = self.lease
        return bool(
            self.ap_consented(proc)
            and not proc.ap_settings['paused']
            and lease
            and lease['enabled']
            and lease['revision'] == proc.ap_settings['revision']
            and lease['expires'] > now
        )

    def ap_live(self, proc, now):  # modelAutopilotEnabled: Autopilot may move models now
        return self.ap_lease_valid(proc, now) and not self.lease['observe_only']

    def ap_manages(self, proc, now):  # autopilotManagesResidency (ProviderLoop+AutopilotControl.swift:12-14)
        return self.ap_live(proc, now) or (self.ap_consented(proc) and proc.ap_settings['paused'])

    def ap_phase(self, proc, now):  # autopilotPhase (ProviderLoop+AutopilotControl.swift:29-35)
        if self.ap_running:
            return 'transitioning' if self.ap_live(proc, now) else 'recovering'
        if not self.ap_consented(proc):
            return 'off'
        if proc.ap_settings['paused']:
            return 'paused'
        if self.ap_lease_valid(proc, now) and self.lease['observe_only']:
            return 'shadow'
        return 'active' if self.ap_live(proc, now) else 'waiting'

    def phase(self):
        """The running provider's Autopilot phase (None: not running or before 0.9.15)."""
        proc = self.proc
        if not proc or not self.daemon_ap(proc):
            return None
        return self.ap_phase(proc, self.mac.clock.time())

    def ap_slots(self, proc):
        """max_model_slots: min([backend] max_model_slots (3), max(startup count, advertised))
        (ProviderLoop.swift:283-286)."""
        return max(1, min(proc.slots_configured, max(proc.startup_count, len(proc.models))))

    def ap_refresh(self, proc, now):
        """refreshAutopilotSettings (ProviderLoop+AutopilotControl.swift:54-68): any change of the
        section drops the lease, so the phase reads waiting until the coordinator's next one."""
        settings, private = self.ap_config(proc.explicit)
        if (settings, private) != (proc.ap_settings, proc.ap_private):
            proc.ap_settings, proc.ap_private = settings, private
            self.lease = None

    def ap_step(self, proc, now):
        """The provider's 10-s capacity refresh and, 5 s later, the coordinator's lease tick
        (C:registry/autopilot_activation.go:35-60): a lease for a connected, enrolled, unpaused
        Mac in the coordinator's mode; a paused or private one gets none. A disconnect drops it
        (ProviderLoop+Serve.swift:287,298); otherwise it lapses 40 s after the last one."""
        if proc.ap_refresh_at is None or now >= proc.ap_refresh_at:
            proc.ap_refresh_at = now + LEASE_TICK
            self.ap_refresh(proc, now)
        if proc.registered_at is None or self.asleep or self.offline:
            self.lease = None
            return
        if proc.ap_lease_at is None:
            proc.ap_lease_at = now + LEASE_TICK / 2
        if now >= proc.ap_lease_at:
            proc.ap_lease_at = now + LEASE_TICK
            mode = self.coordinator_autopilot
            if mode in ('shadow', 'active') and self.ap_consented(proc):
                if proc.ap_settings['paused']:
                    self.lease = None
                else:
                    self.lease = {
                        'session': 'provider-' + self.mac.name,
                        'revision': proc.ap_settings['revision'],
                        'enabled': True,
                        'observe_only': mode == 'shadow',
                        'expires': now + LEASE_SECONDS,
                    }
        if self.lease and self.lease['expires'] <= now:
            self.lease = None

    def lose_lease(self):
        """The coordinator stops sending leases (its Autopilot paused by an admin, or switched
        off): the current one lapses within 40 s and the phase reads waiting."""
        self.coordinator_autopilot = None

    def ap_snapshot(self, proc, now):
        """ModelAutopilotSnapshot as daemon-state encodes it (ProviderLoop+Autopilot.swift:20-54,
        Protocol/Autopilot/ModelAutopilot.swift:45-80): nil optionals are left out."""
        s = proc.ap_settings
        pins = set(s['pinned_models']) | ({proc.saved_model} if proc.saved_model else set())
        residents = []
        for model in sorted(proc.warm):
            since = proc.resident_since.get(model, now)
            residents.append({
                'model_id': model,
                'resident_seconds': int(max(0, min(31536000, now - since))),
                'idle_seconds': int(max(0, min(31536000, now - proc.warm[model]))),
                'weights_gb': MODELS[model].gb,
                'resident_gb': round(MODELS[model].gb * 1e9 / GIB, 3),
            })
        snapshot = {
            'protocol': 2,
            'active': self.ap_live(proc, now),
            'observe_only': bool(self.ap_lease_valid(proc, now) and self.lease['observe_only']),
            'paused': s['paused'],
            'revision': s['revision'],
            'selected_models': list(s['selected_models']),
            'min_idle_seconds': min(86400, max(1, s['min_idle_seconds'])),
            'load_history': [dict(self.ap_history[m]) for m in sorted(self.ap_history)],
            'enabled': self.ap_consented(proc),
            'cached_only': True,
            'min_dwell_seconds': min(86400, max(60, s['min_dwell_seconds'])),
            'pinned_models': sorted(pins),
            'max_model_slots': self.ap_slots(proc),
            'resident_models': residents,
        }
        if self.lease:
            snapshot['session_id'] = self.lease['session']
        if self.ap_running:
            snapshot['active_command_id'] = self.ap_running['command_id']
        else:
            free = self.free_gb() - self.hidden_cache_gb - self.load_reserve_gb() - LOAD_KV_GB
            snapshot['free_for_load_no_evict_gb'] = round(max(0.0, free), 2)
        last = self.ap_last
        if last:
            snapshot['last_command_id'] = last['command_id']
            snapshot['last_command_status'] = last['status']
            for key in ('elapsed_ms', 'release_ms', 'load_ms'):
                if last.get(key) is not None:
                    snapshot['last_' + key] = last[key]
        return snapshot

    def ap_operation(self, camel=False):
        """autopilotOperationView (ProviderLoop+AutopilotControl.swift:22-27): the running
        command, else the last one; elapsed only once it finished. daemon-state writes
        elapsed_ms, `autopilot status --json` elapsedMs (a plain JSONEncoder)."""
        command = self.ap_running or self.ap_last
        if not command:
            return None
        view = {'reason': command['reason'] or 'coordinator placement', 'releasing': list(command['unload'])}
        if command['load']:
            view['target'] = command['load']
        if not self.ap_running and command.get('elapsed_ms') is not None:
            view['elapsedMs' if camel else 'elapsed_ms'] = command['elapsed_ms']
        return view

    def ap_command(self, load=None, unload=(), reason='demand', expected=None, command_id=None):
        """The coordinator's `model_autopilot` command (active mode only, C:protocol/
        model_autopilot.go): validated as the provider does (ModelAutopilotPolicy.swift:6-41,
        ProviderLoop+Autopilot.swift:117-140), then run (:142-205): the victims unload, the target
        loads with eviction off and is leased for 30 min; meanwhile every request gets 503 and the
        phase reads transitioning (recovering if the lease goes). Returns the command record;
        its 'status' becomes 'succeeded' or 'failed' (with 'error')."""
        proc = self.proc
        now = self.mac.clock.time()
        self.ap_sequence += 1
        command = {
            'command_id': command_id or 'ap-%d' % self.ap_sequence,
            'reason': reason,
            'load': load,
            'unload': list(unload),
            'expected': sorted(proc.warm) if proc and expected is None else list(expected or ()),
            'at': now,
            'status': 'started',
            'error': None,
        }
        self.ap_commands.append(command)
        error = 'not_opted_in' if not proc or not self.daemon_ap(proc) else self.ap_rejection(proc, command, now)
        if not error and load and load not in proc.warm:
            reclaim = sum(MODELS[v].gb for v in command['unload'] if v in proc.warm)
            free = self.free_gb() - self.hidden_cache_gb - self.load_reserve_gb()
            if free + reclaim < MODELS[load].gb + load_headroom_gb(load):
                error = 'insufficient_memory_without_other_victims'
        if error:
            command.update(status='failed', error=error, elapsed_ms=0, release_ms=0, load_ms=0, finished=now)
            self.ap_last = command
            if proc:
                self.write_state()
            return command
        self.ap_running = command
        for victim in command['unload']:
            self.unload(victim)  # Autopilot's own unload: not BloomGauge's to undo
        command['release_ms'] = 0
        if load and load not in proc.warm:
            if not self.begin_load(proc, load, now, 'autopilot'):
                self.ap_finish(proc, now, 'failed', 'load_did_not_settle')
        else:
            self.ap_finish(proc, now, 'succeeded')
        self.write_state()
        return command

    def ap_rejection(self, proc, command, now):
        self.ap_refresh(proc, now)  # handleModelAutopilot refreshes the settings first
        s = proc.ap_settings
        selected, unload, load = set(s['selected_models']), command['unload'], command['load']
        if not self.ap_consented(proc):
            return 'not_opted_in'
        if not self.ap_live(proc, now):
            return 'inactive_session'
        if load and load not in selected:
            return 'model_not_selected'
        if command['reason'] is not None and command['reason'] not in AP_REASONS:
            return 'invalid_command'
        if (not load and not unload) or len(set(unload)) != len(unload) or load in unload:
            return 'invalid_command'
        if not set(unload) <= selected:
            return 'model_not_selected'
        if self.ap_running or proc.loading or proc.preload or self.busy(proc) or proc.lifecycle['outcome'] != 'serving':
            return 'provider_busy'
        residents = set(proc.warm)
        if residents != set(command['expected']) or not set(unload) <= residents:
            return 'residency_changed'
        pins = set(s['pinned_models']) | ({proc.saved_model} if proc.saved_model else set())
        if pins & set(unload):
            return 'pinned_model'
        dwell = min(86400, max(60, s['min_dwell_seconds']))
        idle = min(86400, max(1, s['min_idle_seconds']))
        for victim in unload:
            if now - proc.resident_since.get(victim, now) < dwell or now - proc.warm[victim] < idle:
                return 'minimum_dwell'
        added = 1 if load and load not in residents else 0
        if len(residents) - len(unload) + added > self.ap_slots(proc):
            return 'slot_capacity'
        if any(self.ap_leases.get(v, -1) > now for v in unload):
            return 'active_lease'
        if load and (load not in proc.models or MODELS[load] not in self.downloaded):
            return 'model_not_cached'
        if load and not set(MODELS[load].caps) <= set(self.runtime_caps):
            return 'hardware_ineligible'
        return None

    def ap_finish(self, proc, now, status, error=None):
        command, self.ap_running = self.ap_running, None
        if not command:
            return
        command.update(status=status, error=error, finished=now, elapsed_ms=int((now - command['at']) * 1000))
        command['load_ms'] = command['elapsed_ms'] if command['load'] else 0
        if status == 'succeeded' and command['load']:
            self.ap_leases[command['load']] = now + COMMAND_LEASE_SECONDS
        self.ap_last = command
        if proc is self.proc:
            self.write_state()

    def warm_pool_load(self, model):
        """The coordinator's warm-pool controller sends `load_model` (still to shadow-enrolled
        Macs, which advertise every enrolled model: C:registry/warm_pool_fleet.go:193-195). The
        provider refuses it while Autopilot manages residency (ProviderLoop+Preload.swift:30-34).
        Returns None when the model is warm or loading, else the refusal."""
        proc, now = self.proc, self.mac.clock.time()
        if not proc or proc.registered_at is None:
            outcome = 'not connected'
        elif self.daemon_ap(proc) and (self.ap_manages(proc, now) or self.ap_running):
            outcome = 'model_autopilot_requires_explicit_command'
        elif model not in proc.models:
            outcome = 'model_not_advertised'
        elif model in proc.warm or (proc.loading and proc.loading[0] == model):
            outcome = None
        elif proc.loading:
            outcome = 'provider_busy'
        elif not self.begin_load(proc, model, now, 'warm-pool'):
            outcome = proc.load_error['message']
        else:
            outcome = None
        self.warm_pool.append((now, model, outcome or 'loading'))
        return outcome

    def enroll(self, startup=None, models=None):
        """The user joins Autopilot in Terminal (an interactive `darkbloom start` answered yes, or
        `darkbloom autopilot enable`): every verified downloaded network model is enrolled (no
        picker: StartCommand+Autopilot.swift:74-127), [backend.model_autopilot] records consent
        and a new revision, and the provider drains and restarts. On 0.9.15 the launch agent then
        lists the whole set and enabled_models stays; on 0.9.16 the normal selector runs too, so
        `startup` (default: what the launch agent served) becomes enabled_models and the launch
        agent's --model list. The hashing comes first. Nothing here is BloomGauge's; returns the
        new revision."""
        inventory, seconds = self.ap_inventory(None)
        selected = sorted(models) if models else inventory
        self.mac.sleep(seconds)
        args = self.plist_args()
        current = [args[i + 1] for i, a in enumerate(args[:-1]) if a == '--model']
        hosted = selected
        if version_tuple(self.version) > AUTOPILOT_VERSION:
            hosted = list(startup or [m for m in current if m in selected] or selected[:1])
            table = self.read_config()
            table.setdefault('backend', {})['enabled_models'] = hosted
            self.write_config(table)
        revision = self.ap_save_enrollment(True, selected)['revision']
        self.write_plist(self.args_with_models(args, hosted), self.plist().get('EnvironmentVariables'))
        self.restart()
        return revision

    @staticmethod
    def args_with_models(args, models):
        """Launch-agent arguments with another --model list, in LaunchAgent's order."""
        head, rest, i = [], [], 0
        while i < len(args):
            if args[i] == '--model':
                i += 2
            elif args[i] in ('--coordinator-url', '--config') and i + 1 < len(args):
                head += args[i:i + 2]
                i += 2
            else:
                rest.append(args[i])
                i += 1
        return head + [x for m in models for x in ('--model', m)] + rest

    # -- process life -----------------------------------------------------------------

    def end_process(self, reason):
        if self.proc:
            self.exits.append((self.mac.clock.time(), reason))
        if self.ap_running:  # the session (and the command's ownership) is gone
            command, self.ap_running = self.ap_running, None
            command.update(status='failed', error='provider exited', finished=self.mac.clock.time())
            self.ap_last = command
        self.lease = None
        self.proc = None

    def spawn(self):
        """launchd runs the plist: `start --foreground` with its args."""
        now = self.mac.clock.time()
        args = self.plist_args()
        explicit = args[args.index('--config') + 1] if '--config' in args else None
        self.migrate(explicit)
        config = self.read_config(explicit)
        backend = config.get('backend') or {}
        settings = ap_settings(config.get(AP_SECTION))
        private = (config.get('coordinator') or {}).get('private_only') is True
        enrolled = self.autopilot_cli() and settings['enabled']
        if enrolled:
            # advertisedModels: an enrollment overrides --model and enabled_models
            # (Darkbloom.swift:154-156); the set stays until the next restart.
            chosen = [m.id for m in self.downloaded if m.id in settings['selected_models']]
        elif 'enabled_models' in backend:
            # An empty list: every downloaded model (advertisedModels, Darkbloom.swift:160-161).
            chosen = backend['enabled_models'] or [m.id for m in self.downloaded]
        else:
            chosen = [args[i + 1] for i, a in enumerate(args[:-1]) if a == '--model']
            if not chosen:
                chosen = [m.id for m in self.downloaded]
        models = [m for m in dict.fromkeys(chosen) if self.eligible(m)]
        if not models:
            self.exits.append((now, 'No models selected.'))
            self.proc = None
            return
        endpoint = None
        if '--local-endpoint' in args:
            endpoint = {
                'port': int(args[args.index('--port') + 1]) if '--port' in args else 8000,
                'bind': args[args.index('--bind') + 1] if '--bind' in args else '127.0.0.1',
                'auth': '--no-auth' not in args,
            }
        idle = backend.get('idle_timeout_mins')
        if idle is None and '--idle-timeout' in args:
            idle = int(args[args.index('--idle-timeout') + 1])
        self.pids += 1
        if self.rotating_key:
            self.key = 'se-key-%s-%d' % (self.mac.name, self.pids)
        proc = Process(self.pids, now, models, endpoint, 60 if idle is None else idle, self.version)
        proc.ap_settings, proc.ap_private = settings, private
        proc.addon = self.addon_cli
        proc.explicit = explicit
        proc.config_file = self.config_path(explicit)
        saved = backend.get('model')
        proc.saved_model = saved if isinstance(saved, str) and saved else None
        slots = backend.get('max_model_slots', 3)
        proc.slots_configured = slots if isinstance(slots, int) and slots >= 1 else 3
        proc.startup_count = len(models)
        self.lease = None  # a new session: no lease before the coordinator's next tick
        if backend.get('startup_preload', True):
            plan = backend.get('preload_models') or (
                sorted(self.loaded_store, key=lambda m: -MODELS[m].gb) + models
            )
            if self.autopilot_cli() and not backend.get('preload_models') and has_consent(settings) and not private:
                # Enrollment widens what is advertised, not what warms up: the saved selection,
                # `[backend] model` first (ProviderLoop+StartupPreload.swift:122-139).
                saved_list = backend.get('enabled_models') or []
                if saved_list:
                    plan = [m for m in plan if m in saved_list]
                if proc.saved_model:
                    plan = [proc.saved_model] + plan
            proc.preload = [m for m in dict.fromkeys(plan) if m in models]
        if proc.addon and self.holds:
            # A provider that starts while a lease is valid comes back held, with nothing loaded
            # (the hold record outlives the process; ProviderLoop+AddonHold.swift).
            proc.preload = []
            for hold in self.holds.values():
                hold['state'] = 'held'
        proc.gate_until = now + int(backend.get('startup_preload_timeout_secs', PRELOAD_GATE_SECONDS))
        if not proc.preload:
            self.register(proc, now)
        self.proc = proc
        if endpoint:
            path = self.home / '.darkbloom/local.json'
            path.write_text(json.dumps({
                'base_url': 'http://%s:%d/v1' % ('127.0.0.1', endpoint['port']),
                'port': endpoint['port'],
                'pid': proc.pid,
                'api_key': self.api_key,
            }))
            os.chmod(path, 0o600)
        self.write_state()

    def register(self, proc, now):
        proc.registered_at = now
        proc.refused = self.refused_sessions > 0
        self.refused_sessions = max(0, self.refused_sessions - 1)
        proc.lost = self.lost_sessions > 0
        self.lost_sessions = max(0, self.lost_sessions - 1)
        proc.untrusted_until = now + self.untrusted_delay
        trust = self.timings.trust_delay() if self.timings else self.trust_delay
        proc.trusted_at = now + max(trust, self.untrusted_delay)
        proc.first_job_at = now + self.timings.first_job() if self.timings else None

    def busy(self, proc):
        return proc.active_until > self.mac.clock.time()

    def admits(self, proc):
        """The process takes new work: serving, and no `darkbloom switch` drain or timeout
        (ProviderLoop+ModelSwitch.swift: a timed-out switch leaves admission closed)."""
        closed = ('draining', 'timedOut', 'failed')
        return (
            proc.lifecycle['outcome'] == 'serving'
            and (proc.model_switch is None or proc.model_switch['outcome'] not in closed)
            and not self.holds  # an add-on hold closes admission (ProviderLoop+AddonHold.swift)
        )

    def load_seconds(self, model):
        return MODELS[model].load * self.load_scale

    def free_gb(self):
        return self.mac.memory_available()

    def load_reserve_gb(self):
        """UnifiedMemoryCap's load reserve: memory_reserve_gb (default 4), but at least what
        the 90% cap (2 GiB floor) leaves the OS. Darkbloom holds it back from free memory
        before admitting a load (ModelLoadAdmission.freeForLoadGb)."""
        configured = 4
        try:
            table = parse_toml(self.config_path().read_text())
            value = (table.get('provider') or {}).get('memory_reserve_gb')
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
                configured = value
        except (OSError, ValueError, AttributeError):
            pass
        return max(configured, self.mac.memory_gb * 0.1, 2)

    def begin_load(self, proc, model, now, via):
        need = MODELS[model].gb + load_headroom_gb(model)
        free = self.free_gb() - self.hidden_cache_gb - self.load_reserve_gb()
        if free < need:
            proc.load_error = {
                'model': model,
                'at': now,
                'reason': 'insufficient memory',
                # Darkbloom's wording (ModelLoadAdmission; Sep 28 "22.8 GB free, need 23.9 GB").
                'message': 'Insufficient memory (%.1f GB free, need %.1f GB)' % (free, need),
            }
            self.refusals.append((now, model, proc.load_error['message']))
            if proc is self.proc:
                self.write_state()  # Darkbloom writes daemon-state on events, a load error too
            return False
        proc.loading = (model, now + self.load_seconds(model), via)
        return True

    def step(self, now):
        """Advance the provider to `now` (called in small steps by the Mac)."""
        if self.scheduled:
            self.run_scheduled(now)
        if self.timings is not None:  # any break (a 30-s gap zeroes an epoch) starts over
            self.eligible_since = (self.eligible_since or now) if self.base_eligible(now) else None
        proc = self.proc
        if self.holds:
            self.step_holds(now)
        if not proc:
            return
        ap = self.daemon_ap(proc)
        # loads (startup preload runs one model after another)
        if proc.loading and now >= proc.loading[1]:
            model, via = proc.loading[0], proc.loading[2]
            proc.warm[model] = now
            proc.current = model
            proc.loading = None
            self.residual = False
            # The load read its weights through the cache: they are the model's memory now.
            self.file_cache_gb = max(0, round(self.file_cache_gb - MODELS[model].gb, 2))
            self.hidden_cache_gb = 0
            self.loaded_store = sorted(proc.warm)
            if ap:
                proc.resident_since[model] = now
                if len(self.ap_history) < 64 or model in self.ap_history:  # ModelAutopilotHistory
                    self.ap_history[model] = {'model_id': model, 'load_ms': int(self.load_seconds(model) * 1000),
                                              'measured_at_ms': int(now * 1000), 'weight_hash': ''}
                if via == 'autopilot' and self.ap_running and self.ap_running['load'] == model:
                    self.ap_finish(proc, now, 'succeeded')
        if proc.preload and not proc.loading and proc.lifecycle['outcome'] == 'serving':
            model = proc.preload.pop(0)
            if ap and model not in proc.warm and len(proc.warm) >= self.ap_slots(proc):
                pass  # the live slot cap, checked before each candidate
            elif model not in proc.warm and not self.begin_load(proc, model, now, 'preload'):
                pass  # skipped for memory; the next candidate may fit
        preloading = bool(proc.preload or (proc.loading and proc.loading[2] == 'preload'))
        if proc.registered_at is None and (not preloading or now >= proc.gate_until):
            self.register(proc, now)
        if ap:
            self.ap_step(proc, now)
        serving = self.admits(proc)
        # network work goes only to warm models of a trusted, serving provider (none while an
        # Autopilot command runs: refusingNewWork, ProviderLoop+Autopilot.swift:108)
        if (
            serving
            and not (ap and self.ap_running)
            and self.traffic_seconds
            and proc.trusted_at is not None
            and now >= proc.trusted_at
            and not getattr(proc, 'refused', False)
            and not self.lost(proc, now, 'work')
            and proc.warm
            and not self.busy(proc)
            and now >= (getattr(proc, 'first_job_at', None) or 0)
            and now - max(proc.warm.values()) >= self.traffic_seconds
            and not self.offline
            and not (self.trust_events and self.trust_event(now))
        ):
            model = min(proc.warm, key=lambda m: proc.warm[m])
            proc.warm[model] = now
            proc.requests += 1
            proc.tokens += 180
            proc.active_until = now + 2
            self.paid.append(now)
        # idle unload (paused while Autopilot manages residency, active or paused, and while a
        # command runs; shadow and waiting keep the saved policy: ProviderLoop+IdleTimeout.swift:30-40)
        if proc.idle_minutes and not (ap and (self.ap_running or self.ap_manages(proc, now))):
            for model, used in list(proc.warm.items()):
                if now - used >= proc.idle_minutes * 60 and not self.busy(proc):
                    del proc.warm[model]
                    self.unloads.append((now, model))
                    self.residual = True
                    if self.unload_cache:
                        self.file_cache_gb = round(self.file_cache_gb + MODELS[model].gb, 2)
                    if self.unload_hidden_gb:
                        self.hidden_cache_gb = self.unload_hidden_gb
                    self.loaded_store = sorted(proc.warm)
                    if self.reload_after_unload and not proc.loading:
                        self.begin_load(proc, model, now, 'request')
        cadence = PRELOAD_STATE_SECONDS if proc.registered_at is None else STATE_SECONDS
        if proc.written_at is None or now - proc.written_at >= cadence:
            self.write_state()

    def write_state(self):
        proc = self.proc
        if not proc:
            return
        now = self.mac.clock.time()
        proc.written_at = now
        state = {
            'pid': proc.pid,
            'process_identity': {'pid': proc.pid, 'start_time_micros': int(proc.started_at * 1e6)},
            'version': proc.version,
            'written_at': now,
            'started_at': proc.started_at,
            'attestation_public_key': self.key,
            'coordinator_url': COORDINATOR,
            'current_model': proc.current,
            'warm_models': sorted(proc.warm),
            'advertised_models': proc.models,
            'startup_preload_pending_models': (
                ([proc.loading[0]] if proc.loading and proc.loading[2] == 'preload' else [])
                + list(proc.preload)
            ),
            'inference_active': self.busy(proc),
            'lifecycle': dict(proc.lifecycle),
            **({'model_switch': dict(proc.model_switch)} if proc.model_switch else {}),
            'runtime_capabilities': list(self.runtime_caps),
            'stats': {'requests_served': proc.requests, 'tokens_generated': proc.tokens, 'usage_gaps': 0},
            'capacity': {
                'total_memory_gb': self.mac.memory_gb,
                'gpu_memory_active_gb': self.resident_gb()
                or (self.unload_residual_gb if self.residual else 0),
                'gpu_memory_cache_gb': 0,
            },
        }
        if proc.trusted_at is not None and now >= proc.trusted_at and getattr(proc, 'refused', False):
            state['trust'] = {
                'trust_level': 'hardware', 'status': 'online', 'reason': 'continuity',
                'received_at': proc.trusted_at,
                'authorization': {'path': 'none', 'reason': 'app_attest_qualification_required',
                                  'protocol': 1, 'app_attest_available': True, 'mdm_removal_ready': False},
            }
        elif proc.trusted_at is not None and now >= proc.trusted_at and self.attest_only:
            state['trust'] = {
                'trust_level': 'self_signed', 'status': 'online', 'reason': 'Provider authorization updated',
                'received_at': proc.trusted_at,
                'authorization': {'path': 'app_attest', 'reason': 'app_attest_verified', 'protocol': 1,
                                  'app_attest_available': True, 'mdm_removal_ready': True},
            }
        elif proc.trusted_at is not None and now >= proc.trusted_at:
            state['trust'] = {
                'trust_level': 'hardware', 'status': 'online', 'reason': 'MDM verification passed',
                'received_at': proc.trusted_at,
                'authorization': {'path': 'legacy', 'reason': 'legacy_verification_active', 'protocol': 1},
            }
        elif proc.untrusted_until is not None and now < proc.untrusted_until:
            state['trust'] = {
                'trust_level': 'none', 'status': 'untrusted', 'reason': 'no response',
                'received_at': proc.registered_at,
                'authorization': {'path': 'none', 'reason': 'app_attest_qualification_required', 'protocol': 1},
            }
        elif proc.registered_at is not None:
            state['trust'] = {
                'trust_level': 'self_signed', 'status': 'online',
                'reason': 'SE attestation verified, awaiting MDM verification',
                'received_at': proc.registered_at,
                'authorization': {'path': 'none', 'reason': 'app_attest_qualification_required', 'protocol': 1},
            }
        event = self.trust_events and proc.registered_at is not None and self.trust_event(now)
        if event:
            state['trust'] = dict(event['trust'])
        if self.offline:
            state.pop('trust', None)  # cleared on every disconnect
        if self.daemon_ap(proc):
            # Every 0.9.15+ daemon, enrolled or not (ProviderLoop+Trust.swift:96-98).
            state['config_path'] = str(proc.config_file)
            state[self.state_key(proc)] = self.ap_snapshot(proc, now)
            state['autopilot_phase'] = self.ap_phase(proc, now)
            operation = self.ap_operation()
            if operation:
                state['autopilot_operation'] = operation
        elif self.autopilot is not None:  # the #936 design (before 0.9.15 shipped)
            state['autopilot'] = {**self.autopilot, 'resident_models': sorted(proc.warm)}
            state['autopilot_phase'] = 'paused' if self.autopilot.get('paused') else 'active'
        if proc.load_error:
            state['last_model_load_error'] = dict(proc.load_error)
        if proc.addon:  # present on every provider that serves holds, empty or not
            state['addon_hold'] = {'holds': [self.hold_row(h) for h in self.holds.values()]}
        tmp = self.state_path.with_suffix('.tmp')
        tmp.write_text(json.dumps(state))
        tmp.replace(self.state_path)

    def resident_gb(self):
        proc = self.proc
        if not proc:
            return 0
        loading = [proc.loading[0]] if proc.loading else []
        return round(sum(MODELS[m].gb for m in list(proc.warm) + loading), 2)

    def running(self, pid=None):
        return bool(self.proc and (pid is None or self.proc.pid == pid))

    def roster_row(self):
        """The coordinator's /v1/providers/attestation row for this Mac.

        The coordinator lists every registered provider whatever its trust (api/provider.go
        handleProviderAttestation: ForEachProvider, catalog-eligible models), so a Mac still
        being verified is listed self_signed and not authorized, and one failing its
        challenges is listed untrusted."""
        proc = self.proc
        now = self.mac.clock.time()
        if not proc or proc.registered_at is None or self.asleep or self.offline:
            return None
        catalog = {m['id']: m for m in self.mac.network.catalog}
        routable = [
            m for m in proc.models
            if catalog.get(m, {}).get('active') and set(MODELS[m].caps) <= set(self.runtime_caps)
        ]
        row = {
            'se_public_key': self.key,
            'provider_id': 'provider-' + self.mac.name,
            'models': routable,
            'status': 'online',
            'trust_level': 'self_signed',
            'app_attest_authorized': False,
            'mdm_verified': False,
            'mda_verified': False,
        }
        event = self.trust_events and self.trust_event(now)
        if event:
            trust = event['trust']
            return {**row, 'status': trust['status'], 'trust_level': trust['trust_level']}
        if proc.trusted_at is not None and now >= proc.trusted_at:
            return {
                **row,
                # 'serving' only while a request is in flight (b53: the peer reading counts it);
                # 'draining' while an add-on hold stops the routing.
                'status': 'draining' if self.holds else (
                    'serving' if proc.warm and self.busy(proc) else 'online'
                ),
                'trust_level': 'self_signed' if self.attest_only else 'hardware',
                'app_attest_authorized': self.attest_only,
                'mdm_verified': not self.attest_only,
                'mda_verified': not self.attest_only,
            }
        if proc.untrusted_until is not None and now < proc.untrusted_until:
            return {**row, 'status': 'untrusted', 'trust_level': 'none'}
        return row

    # -- the local endpoint (BloomGauge's pre-warm) -----------------------------------

    def opener(self):
        fake = self

        class Opener:
            def open(self, request, timeout=None):
                return fake.local_completion(request, timeout)

        return Opener()

    def local_completion(self, request, timeout):
        url = urllib.parse.urlsplit(request.full_url)
        proc = self.proc
        if not proc or not proc.endpoint or proc.endpoint['port'] != url.port:
            raise urllib.error.URLError('connection refused')
        body = json.loads(request.data)
        model = body.get('model')
        if request.get_header('Authorization') != 'Bearer ' + self.api_key:
            raise urllib.error.HTTPError(request.full_url, 401, 'unauthorized', {}, None)
        if model not in proc.models:
            raise urllib.error.HTTPError(request.full_url, 404, 'unknown model', {}, None)
        if not self.admits(proc):
            raise urllib.error.HTTPError(request.full_url, 503, 'draining', {}, None)
        if getattr(proc, 'local_503', False):
            # Oct 14 17:25: the session turns every local warm-up away, with memory to spare and
            # no load error in daemon-state, until it is restarted (a new session has no flag).
            self.turned_away.append((self.mac.clock.time(), model))
            raise urllib.error.HTTPError(request.full_url, 503, 'service unavailable', {}, None)
        if self.daemon_ap(proc) and self.ap_running:  # throwIfRefusingNewLocalWork (InferenceHandler:134-137)
            raise urllib.error.HTTPError(request.full_url, 503, 'model autopilot placement in progress', {}, None)
        if model not in proc.warm:
            if proc.loading and proc.loading[0] != model:
                self.mac.sleep(max(0, proc.loading[1] - self.mac.clock.time()))
                proc = self.proc
                if not proc:
                    raise urllib.error.URLError('connection reset')
            if model not in proc.warm:
                if not proc.loading:
                    now = self.mac.clock.time()
                    if not self.begin_load(proc, model, now, 'request'):
                        raise urllib.error.HTTPError(
                            request.full_url, 503, proc.load_error['message'], {}, None
                        )
                    self.local_loads.append((now, model))
                wait = proc.loading[1] - self.mac.clock.time()
                if timeout is not None and wait > timeout:
                    self.mac.sleep(timeout)
                    raise urllib.error.URLError('timed out')
                self.mac.sleep(max(0, wait) + 1)
                if not self.proc or model not in self.proc.warm:
                    raise urllib.error.URLError('connection reset')
        self.proc.warm[model] = self.mac.clock.time()
        payload = json.dumps({
            'model': model,
            'choices': [{'message': {'content': ''}}],
            'usage': {'completion_tokens': 1},
        }).encode()

        class Response(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        return Response(payload)

    # -- Darkbloom's API: the stall ladder's self-routed test request -------------------

    def api_opener(self):
        fake = self

        class Opener:
            def open(self, request, timeout=None):
                return fake.api_completion(request, timeout)

        return Opener()

    def api_completion(self, request, timeout):
        """POST /v1/chat/completions with `X-Darkbloom-Route: self`: the coordinator sends it to
        this Mac's warm, trusted, admitting provider (free for the owner). A cold prompt (one it
        hasn't seen) is a fresh speed sample; with `probe_unlocks` it ends a lock-out."""
        body = json.loads(request.data)
        model = body.get('model')
        messages = body.get('messages') or [{}]
        prompt = (messages[-1] or {}).get('content') or ''
        now = self.mac.clock.time()
        proc = self.proc

        def refuse(code, text):
            self.probes.append((now, model, prompt, False))
            body = io.BytesIO(text.encode())
            raise urllib.error.HTTPError(request.full_url, code, text, {}, body)

        if request.get_header('Authorization') in (None, 'Bearer '):
            refuse(401, 'invalid_api_key')
        if request.get_header('X-darkbloom-route') != 'self':
            refuse(400, 'unexpected route')
        if self.lost(proc, now, 'work'):
            refuse(503, 'model_not_loaded')
        if not self.earning_ready(now) or not proc.models or model not in proc.models:
            refuse(503, 'no_available_provider')
        if model not in proc.warm:
            refuse(503, 'model_not_loaded')
        self.mac.sleep(2)
        proc = self.proc
        if not proc or model not in proc.warm:
            refuse(503, 'no_available_provider')
        cold = prompt not in self.prompts
        self.prompts.add(prompt)
        proc.warm[model] = self.mac.clock.time()
        proc.requests += 1
        proc.tokens += 5
        if cold and self.probe_unlocks:
            proc.refused = False
        self.probes.append((now, model, prompt, True))
        payload = json.dumps({'model': model, 'choices': [{'message': {'content': 'hi'}}]}).encode()

        class Response(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        return Response(payload)


# ---- the network and the Mac ------------------------------------------------------------


class FakeNetwork:
    """The public Darkbloom API BloomGauge reads (catalog, roster, capacity)."""

    def __init__(self, mac, models=None):
        self.mac = mac
        self.catalog = [MODELS[m].catalog() for m in (models or MODELS)]
        self.listeners = []
        self.error_listeners = []
        # Optional public demand (/v1/models/capacity): {model: {'active', 'queued', 'warm'}} or
        # {model: (active, warm)}. Empty: no models listed, as before. `providers`: Macs online
        # in /v1/stats (0: not modeled). `scale` shrinks warm and online Macs (an outage).
        self.demand = {}
        self.providers = 0
        self.scale = 1.0
        self.requests_total = 0
        self.fed = {'capacity': -1e18, 'stats': -1e18}
        self.capacity_seconds = None  # set: capacity readings change only this often (a poll)

    def demand_of(self, model):
        """One model's demand as a dict, whichever form it was set in."""
        d = self.demand.get(model)
        if isinstance(d, (tuple, list)):
            return {'active': d[0], 'queued': 0, 'warm': d[1]}
        return d if isinstance(d, dict) else {}

    def capacity_models(self):
        rows = []
        for model in sorted(self.demand):
            d = self.demand_of(model)
            warm = max(0, round(d.get('warm', 0) * self.scale))
            rows.append({
                'id': model,
                'active_requests': d.get('active', 0),
                'queued_requests': d.get('queued', 0),
                'warm_providers': warm,
                'routable_providers': warm,
            })
        return rows

    def stats(self, now):
        """/v1/stats reduced to what network_health reads: online Macs and the counter."""
        from datetime import datetime, timezone

        self.requests_total += int(sum(self.demand_of(m).get('active', 0) for m in self.demand) * 60)
        online = max(0, round(self.providers * self.scale))
        row = {'status': 'online', 'chip_family': 'M5', 'chip_tier': 'Pro', 'memory_gb': 48}
        at = datetime.fromtimestamp(now, timezone.utc).isoformat().replace('+00:00', 'Z')
        return {
            'snapshot_at': at,
            'providers': [row] * online,
            'total_requests': self.requests_total,
        }

    def feed(self, health, now):
        """What the collector's public fetches hand network_health (capacity every 30 s, stats
        every 60 s); only when the public network is modeled (`providers`)."""
        if not self.providers or health is None:
            return
        if now - self.fed['capacity'] >= 30:
            self.fed['capacity'] = now
            health.on_network('capacity', {'models': self.capacity_models()}, now)
        if now - self.fed['stats'] >= 60:
            self.fed['stats'] = now
            health.on_network('stats', self.stats(now), now)

    def fetch(self, path):
        if path == '/v1/models/catalog':
            return {'models': copy.deepcopy(self.catalog)}
        if path == '/v1/providers/attestation':
            row = self.mac.darkbloom.roster_row()
            others = [{'se_public_key': 'other', 'provider_id': 'p2', 'models': [GEMMA],
                       'status': 'online', 'trust_level': 'hardware'}]
            return {'providers': others + ([row] if row else [])}
        raise OSError('unexpected fetch ' + path)

    def snapshot(self, key=None):
        now = self.mac.clock.time()
        models = self.capacity_models() if self.demand else []
        updated = now - 5 if not self.capacity_seconds else now - now % self.capacity_seconds
        value = {'capacity': {'status': 'ok', 'updatedAt': updated, 'data': {'models': models}}}
        return value if key is None else value.get(key) or {}


class Mac:
    """A Mac running BloomGauge and a fake Darkbloom on a virtual clock.

    `start()` installs the clock and process patches; `stop()` removes them. `launch()`
    opens BloomGauge (a new Optimizer on the Mac's history database); `run()` is the app's
    loops (collector every 3 s, discovery/identity refresh, control tick every 15 s, the On
    control and any worker it starts). The `ui_*` methods do what the app's buttons send.
    """

    def __init__(
        self,
        name='mac',
        memory_gb=48,
        chip='Apple M5 Pro',
        start=1790607600,
        temperatures=True,
        **kwargs,
    ):
        import tempfile

        self.name = name
        self.tmp = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.tmp.name)
        self.clock = Clock(start)
        self.memory_gb = memory_gb
        self.chip = chip
        # False: a chip whose SMC temperature keys the telemetry helper doesn't know (it sends
        # null temperatures; macOS's thermal state is still there).
        self.temperatures = temperatures
        self.thermal = 'Nominal'  # macOS's thermal state as the helper reports it
        self.base_used_gb = 6
        self.network = FakeNetwork(self)
        self.darkbloom = FakeDarkbloom(self, **kwargs)
        self.app = None
        self.history = None
        self.patches = []
        self.collect_at = self.refresh_at = -1e18
        self.errors = []  # exceptions from the app's loops
        self.account = 'acct'  # the Darkbloom account BloomGauge is signed in to
        self.log = []  # (at, kind, detail): UI results and status changes
        self.trace = []  # (at, advertised models) while a selection is loaded and trusted
        self.seen = None
        self.resolution = 1  # seconds per provider step in sleep(); coarser runs faster
        self.health_jitter = None  # set (seconds): launch() attaches a real NetworkHealth
        # Set: launch() attaches Guardian's restart budget as the collector does (private
        # guardian_budget; skipped without it). `budget_rng`: its back-off jitter.
        self.restart_budget = False
        self.budget_rng = None
        self.sleeps = []  # [start, end] of macOS sleeps (system_sleep)
        # False: the telemetry helper reports no power source (not running), so Pause on battery
        # reads pmset itself, as it does when the helper's reading is stale.
        self.power_helper = True

    # -- set-up -----------------------------------------------------------------------

    def start(self):
        from unittest.mock import patch

        alive = lambda identity: None if not identity else self.darkbloom.running(identity['pid'])

        def prewarm(home, raw, options, model, timeout=180, opener=None):
            import prewarm as real

            return real.prewarm(home, raw, options, model, timeout, opener=self.darkbloom.opener())

        for target, value in (
            ('time.time', self.clock.time),
            ('time.monotonic', self.clock.time),
            ('optimizer.matching_process', alive),
            ('manager.matching_process', alive),
            ('provider_control.matching_process', alive),
            ('optimizer.prewarm', prewarm),
        ):
            p = patch(target, value)
            p.start()
            self.patches.append(p)
        return self

    def stop(self):
        if self.app:
            self.app.stop.set()
        for p in reversed(self.patches):
            p.stop()
        self.patches = []
        if self.history:
            self.history.close()
        self.tmp.cleanup()

    def launch(self):
        """Open BloomGauge (again): a new Optimizer over the same history database."""
        from unittest.mock import Mock

        from history import History
        from optimizer import Optimizer
        from test_fixtures_demand import decision as display_view

        if self.app:
            self.app.stop.set()
            self.history.close()
        self.history = History(self.home / 'history.sqlite3')
        self.history.cache('account', 'acct')
        self.app = Optimizer(self.history, self.network, self.home, Stop(self), runner=self.darkbloom.run)
        self.app.host = 'hardware-of-%s' % self.name  # mac_host(): this simulated Mac
        # The stall ladder's test request must never read the real Keychain or reach
        # api.darkbloom.dev or the real provider on 127.0.0.1: it is recorded here
        # (stall_requests) and answered by this fake (stub_stall_requests).
        self.stall_requests = getattr(self, 'stall_requests', [])

        def display(account, device, rows, current, raw, rules, now, *args, **kwargs):
            d = display_view()
            d.update(at=now, currentModel=current, policy=rules)
            return d

        # demand_optimizer's view is display-only (the Manager decides); stub it.
        self.app.demand_auto.evaluate = Mock(side_effect=display)
        self.stub_stall_requests()
        if self.health_jitter is not None:
            self.attach_health()
        if self.restart_budget:
            self.attach_budget()
        self.collect_at = self.refresh_at = -1e18
        self.background()
        return self.app

    def stub_stall_requests(self):
        """The stall ladder's test request goes to this fake, never to the real Keychain,
        Darkbloom's API or a provider on 127.0.0.1, and runs on the loop's thread (the fake
        joins BloomGauge's workers the same way) so the virtual clock has one driver."""
        import copy as copier

        import prewarm as real
        import stall_control
        from model_combinations import members

        stall = self.app.stall
        db = self.darkbloom
        requests = self.stall_requests

        def route(model, key):
            requests.append((self.clock.now, 'route', model))
            return stall_control.self_route(model, key, opener=db.api_opener())

        def local(home, raw, options, model, timeout=180, opener=None):
            requests.append((self.clock.now, 'local', model))
            return real.prewarm(home, raw, options, model, timeout, opener=db.opener())

        stall.keychain = lambda: db.owner_api_key
        stall.route = route
        stall.local = local

        def start_nudge(account, device, model, raw, options, kind='stall-nudge', started=None):
            with stall.lock:
                if stall.nudging:
                    return False
                stall.nudging = True
            try:
                if started:
                    started()  # the ladder records its probe step before the request goes out
            except BaseException:
                with stall.lock:
                    stall.nudging = False
                raise
            target = members(model)[0] if model else None
            stall.nudge(account, device, target, copier.deepcopy(raw), list(options), kind)
            return True

        stall.start_nudge = start_nudge

    def attach_budget(self):
        """Guardian's restart budget (guardian_budget, private) as the collector attaches it.
        The fake has no earnings poll, so the coordinator's own verdict stands in for the
        credits table: a base reward or a paid job in the last 5 minutes is health, a paid job
        is paid work, and the Mac is awake outside system_sleep(). None without the module."""
        try:
            import guardian_budget
        except ImportError:
            return None
        import random

        db = self.darkbloom
        rng = self.budget_rng or random.Random(0).random
        budget = guardian_budget.RestartBudget(self.history, self.app, home=self.home, rng=rng)
        budget.health = lambda at, account: bool(
            db.earning_ready(at) or any(at - 300 < t <= at for t in db.paid[-500:])
        )
        budget.paid_work = lambda start, end, account: any(start < t <= end for t in db.paid[-5000:])
        budget.awake = lambda start, end: not any(a < end and b > start for a, b in self.sleeps)
        self.app.guardian_budget = budget
        return budget

    def attach_health(self):
        """A real network_health.NetworkHealth on this Mac's history, fed from FakeNetwork
        (as the collector wires it: the stall ladder and the activity log read it)."""
        from network_health import NetworkHealth

        def context():
            raw = self.raw()
            return 'M5 Pro|%d' % self.memory_gb, list(raw.get('advertised_models') or ())

        self.app.network_health = NetworkHealth(
            self.history, context, clock=self.clock.time, jitter=self.health_jitter
        )
        self.network.fed = {'capacity': -1e18, 'stats': -1e18}
        return self.app.network_health

    # -- time -------------------------------------------------------------------------

    def sleep(self, seconds):
        end = self.clock.now + max(0, seconds)
        while self.clock.now < end - 1e-9:
            self.clock.now = min(end, self.clock.now + self.resolution)
            self.darkbloom.step(self.clock.now)
            self.background()

    def system_sleep(self, seconds, dark_wakes=(), wake_seconds=45):
        """macOS sleeps for `seconds` (lid closed, a flat battery): BloomGauge and Darkbloom are
        suspended, so nothing runs, nothing is written and the coordinator drops the Mac. Each
        `dark_wakes` offset is a maintenance DarkWake of `wake_seconds`: both run, but with no
        network (Darkbloom disconnected: no trust, no work). Then the Mac wakes: Darkbloom's
        idle timer (a ContinuousClock) has run on, and it reconnects to be verified again."""
        db = self.darkbloom
        start = self.clock.now
        end = start + seconds
        self.sleeps.append([start, end])
        for offset in sorted(o for o in dark_wakes if 0 < o < seconds - wake_seconds):
            db.asleep = True
            self.clock.now = max(self.clock.now, start + offset)
            db.asleep, db.offline = False, True
            if db.proc:
                db.proc.written_at = None
            self.run(wake_seconds)
        db.asleep, db.offline = True, False
        self.clock.now = end
        db.wake()
        # The first step after the gap: idle unloads, a fresh daemon-state.
        self.darkbloom.step(self.clock.now)

    def background(self):
        """The collector (every 3 s) and the refresh loop (every 15 s)."""
        if not self.app or self.app.stop.is_set():
            return
        now = self.clock.now
        if self.network.providers:
            self.network.feed(getattr(self.app, 'network_health', None), now)
        if now - self.collect_at >= 3:
            self.collect_at = now
            self.collect(now)
        if now - self.refresh_at >= 15:
            self.refresh_at = now
            try:
                self.app.refresh(now)
            except Exception as error:  # the real loop logs and carries on
                self.errors.append((now, 'refresh', repr(error)))

    def collect(self, now):
        from provider_reporting import preloading, state_fresh

        o = self.app
        try:
            raw = json.loads(self.darkbloom.state_path.read_text())
        except (OSError, ValueError):
            raw = {}
        online = bool(raw) and state_fresh(raw, now)
        tracking = o.tracking(raw, now)
        provider = {
            'online': online,
            'starting': online and preloading(raw) and (raw.get('trust') or {}).get('status') != 'online',
            'active': online and bool(raw.get('inference_active')),
            'model': raw.get('current_model') or '',
            'version': raw.get('version', ''),
            'memoryGB': (raw.get('capacity') or {}).get('gpu_memory_active_gb'),
            'session': None,
            'tracking': tracking,
        }
        available = self.memory_available()
        snapshot = {
            'at': now,
            'provider': provider,
            'hardware': {
                'chip': self.chip,
                'memoryTotalGB': self.memory_gb,
                'memoryUsedGB': self.memory_gb - available,
                'memoryAvailableGB': available,
                'cachedFilesGB': self.darkbloom.file_cache_gb,
                'cpuTemp': 50 if self.temperatures else None,
                'gpuTemp': 55 if self.temperatures else None,
                'thermal': self.thermal,
                'powerSource': 'Battery Power' if self.darkbloom.battery else 'AC Power',
                'at': now,
            },
            'earnings': {'status': 'ok', 'updatedAt': now},
            'pulse': None,
        }
        pause = getattr(o, 'pause_on_battery', None)
        note_power = getattr(pause, 'note_power', None)  # a test's stand-in may answer only one call
        if note_power is not None and self.power_helper:  # the hardware loop hands the helper's reading over
            note_power(snapshot['hardware']['powerSource'], now)
        try:
            o.observe(self.account, raw, snapshot)
        except Exception as error:
            self.errors.append((now, 'observe', repr(error)))

    def memory_available(self):
        return round(
            self.memory_gb
            - self.base_used_gb
            - self.darkbloom.resident_gb()
            - self.darkbloom.file_cache_gb,
            2,
        )

    # -- the app's loops --------------------------------------------------------------

    def join(self):
        o = self.app
        for name in ('worker', 'warmup_worker'):
            worker = getattr(o, name)
            if worker and worker.is_alive():
                worker.join(120)
                if worker.is_alive():
                    raise AssertionError('a BloomGauge worker did not finish (deadlock?)')

    def tick(self):
        o = self.app
        now = self.clock.now
        pause = getattr(o, 'pause_on_battery', None)
        if getattr(pause, 'tick', None) is not None:  # its own loop in the app (Optimizer.start); driven here
            try:
                pause.tick(now)
            except Exception as error:
                self.errors.append((now, 'pause', repr(error)))
            self.join()
        try:
            o.tick(now)
        except Exception as error:
            self.errors.append((now, 'tick', repr(error)))
        self.join()
        try:
            o.automatic_control.tick(self.clock.now)
        except Exception as error:
            self.errors.append((now, 'control', repr(error)))
        self.join()
        self.note()

    def run(self, seconds, until=None, step=15):
        end = self.clock.now + seconds
        while self.clock.now < end:
            self.sleep(min(step, end - self.clock.now))
            self.tick()
            if until and until():
                return True
        return bool(until and until())

    def note(self):
        """Record each distinct status the app shows (for loop and message checks) and what
        Darkbloom serves (`trace`: when each selection was loaded and trusted)."""
        import manager

        o = self.app
        with o.lock:
            seen = (o.state.get('mode'), o.status, o.detail)
        if seen != self.seen:
            self.seen = seen
            self.log.append((self.clock.now, 'status', seen))
        raw = self.raw()
        if manager.loaded(raw, self.clock.now)[0]:
            self.trace.append((self.clock.now, tuple(raw.get('advertised_models') or ())))

    # -- what the UI sends ------------------------------------------------------------

    def refresh_ui(self):
        """What a refresh of the Optimizer page does before the user acts."""
        o = self.app
        o.next_discovery = o.next_identity = 0
        self.refresh_at = -1e18
        self.background()
        o.automatic_control.tick(self.clock.now)

    def act(self, kind, call):
        """A UI action: None once accepted (its worker finished), else the refusal text."""
        try:
            call()
        except ValueError as error:
            self.log.append((self.clock.now, kind + '-refused', str(error)))
            return str(error)
        self.join()
        self.log.append((self.clock.now, kind, 'accepted'))
        return None

    def ui_select(self, model, verify=False):
        """Prepare / Start / Switch on one model in the manual model controls."""
        import uuid

        o = self.app
        self.refresh_ui()
        view = o.manual_snapshot()
        body = {
            'action': 'select',
            'requestId': str(uuid.uuid4()),
            'model': model,
            'expectedProvider': view['providerControl'].get('version') or '',
            'expectedSession': view.get('session') or '',
            'verifyRuntime': verify,
        }
        return self.act('select', lambda: o.manual_action(body, 'mac'))

    def ui_provider(self, action):
        """provider-start / provider-stop / provider-endpoint in the model controls."""
        import uuid

        o = self.app
        self.refresh_ui()
        view = o.provider_control.snapshot()
        body = {'action': action, 'requestId': str(uuid.uuid4()), 'expectedProvider': view.get('version') or ''}
        return self.act(action, lambda: o.manual_action(body, 'mac'))

    def control_view(self):
        self.app.automatic_control.tick(self.clock.now)
        return self.app.automatic_control.snapshot()

    def ui_on(self):
        """Manager on (the Optimizer's On), with the UI's first-plan model list."""
        import uuid

        o = self.app
        self.refresh_ui()
        view = o.automatic_control.snapshot()
        if not view['automatic'].get('canEnable'):
            self.log.append((self.clock.now, 'on-refused', view['automatic'].get('detail')))
            return view['automatic'].get('detail') or 'On is unavailable.'
        body = {
            'action': 'set-automatic',
            'enabled': True,
            'requestId': str(uuid.uuid4()),
            'expectedControl': view['controlVersion'],
        }
        if view.get('providerVersion'):
            body['expectedProvider'] = view['providerVersion']
        if view.get('firstPlan'):
            available = [m['id'] for m in view['models'] if m.get('available')]
            saved = [m for m in view.get('selected') or [] if m in available]
            body['models'] = list(dict.fromkeys([view['currentModel']] + (saved or available)))[:16]
            body['demandPolicy'] = dict(view['demandPolicy'])
        return self.act('on', lambda: o.automatic_control.action(body, 'mac'))

    def ui_off(self):
        import uuid

        o = self.app
        self.refresh_ui()
        view = o.automatic_control.snapshot()
        body = {'action': 'set-automatic', 'enabled': False, 'requestId': str(uuid.uuid4()),
                'expectedControl': view['controlVersion']}
        return self.act('off', lambda: o.automatic_control.action(body, 'mac'))

    def ui_battery_pause(self, **fields):
        """Control's Pause on battery card (guardian_pause): `enabled=True` is its switch,
        `command='pause'` (+ `minutes`) is Pause now and `command='resume'` is Resume now. None
        once accepted, else the refusal text."""
        import uuid

        body = {'action': 'battery-pause', 'requestId': str(uuid.uuid4()), **fields}
        return self.act('battery-pause', lambda: self.app.automatic_control.action(body, 'mac'))

    def plug(self, on_power):
        """The power cable goes in (True) or comes out (False): pmset and the helper both say so."""
        self.darkbloom.battery = not on_power

    def ui_save_plan(self):
        """The plan settings panel's Save ("Review settings"): the saved models and rules."""
        o = self.app
        self.refresh_ui()
        with o.lock:
            models = list(o.state.get('models') or [])
        body = {'action': 'update-plan', 'expectedControl': o.control_version(), 'models': models,
                'demandPolicy': {}}
        return self.act('save-plan', lambda: o.control_action(body, 'mac'))

    def ui_release_pin(self):
        import uuid

        o = self.app
        self.refresh_ui()
        view = o.automatic_control.snapshot()
        body = {'action': 'release-pin', 'requestId': str(uuid.uuid4()), 'expectedControl': view['controlVersion']}
        return self.act('release-pin', lambda: o.automatic_control.action(body, 'mac'))

    # -- readings for the invariants ------------------------------------------------------

    def raw(self):
        try:
            return json.loads(self.darkbloom.state_path.read_text())
        except (OSError, ValueError):
            return {}

    def holding(self):
        """The manager is on and a model it can hold is warm, trusted and counting."""
        import manager

        o = self.app
        raw = self.raw()
        now = self.clock.now
        with o.lock:
            on = manager.active(o.state)
        return bool(on and manager.loaded(raw, now)[0] and o.tracking(raw, now)['counting'])

    def serving(self):
        """Any model is warm on a trusted provider (earning), manager or not."""
        import manager

        return manager.loaded(self.raw(), self.clock.now)[0]

    def events(self, kinds=None):
        with self.history.lock:
            rows = self.history.db.execute('SELECT at, kind, model, detail FROM opt_events ORDER BY id').fetchall()
        return [tuple(r) for r in rows if kinds is None or r[1] in kinds]

    def settings(self):
        """User-chosen provider settings BloomGauge must never change on its own."""
        plist = self.darkbloom.plist()
        args = plist['ProgramArguments'][3:]
        flags = []
        i = 0
        while i < len(args):
            if args[i] == '--model':
                i += 2
                continue
            flags.append(args[i])
            i += 1
        config = {}
        for path in CONFIG_PATHS:
            full = self.home / path
            if full.exists():
                table = parse_toml(full.read_text())
                config[path] = {
                    s: {k: v for k, v in (t.items() if isinstance(t, dict) else ()) if k != 'enabled_models'}
                    for s, t in table.items() if isinstance(t, dict)
                }
        return {'flags': flags, 'env': plist.get('EnvironmentVariables') or {}, 'config': config}


def user_mac(
    models=(GEMMA,),
    endpoint=True,
    memory_gb=48,
    chip='Apple M5 Pro',
    caps=('apple_m5', 'mlx_nax'),
    downloaded=None,
    plist_models=None,
    auto=False,
    enabled=True,
    config=CANONICAL,
    explicit_config=False,
    idle=None,
    preload=None,
    reserve=None,
    env=None,
    endpoint_args=('--local-endpoint', '--port', '8000', '--bind', '127.0.0.1'),
    extra_args=(),
    initial='running',
    version='0.9.10',
    backend_model=None,
    **fake,
):
    """A Mac as a field user has it, before BloomGauge opens: Darkbloom set up with `models`
    (provider.toml enabled_models and the launch agent's --model list), running for 5 min.
    `initial`: 'running', 'stopped' (`darkbloom stop` ran) or 'drained' (a start's drain
    finished but nothing restarted it: running, serving nothing, launch agent disabled).
    `backend_model`: provider.toml's `[backend] model` (Autopilot always pins it)."""
    if downloaded is None:
        downloaded = (GEMMA, QWEN, GPT) + ((QWEN38,) if 'apple_m5' in caps else ())
        downloaded += tuple(m for m in models if m not in downloaded)
    mac = Mac(memory_gb=memory_gb, chip=chip, runtime_caps=list(caps), downloaded=downloaded, version=version, **fake)
    mac.start()
    db = mac.darkbloom
    table = {'config_version': 3, 'backend': {}}
    if backend_model:
        table['backend']['model'] = backend_model
    if enabled:
        table['backend']['enabled_models'] = list(models)
    if idle is not None:
        table['backend']['idle_timeout_mins'] = idle
    if preload:
        table['backend']['preload_models'] = list(preload)
    if reserve is not None:
        table['provider'] = {'memory_reserve_gb': reserve}
    path = mac.home / config
    db.write_config(table, path)
    args = ['--coordinator-url', COORDINATOR]
    if explicit_config:
        args += ['--config', str(path)]
    if not auto:
        for m in plist_models or models:
            args += ['--model', m]
    if endpoint:
        args += list(endpoint_args)
    args += list(extra_args)
    db.write_plist(args, env)
    db.spawn()
    mac.sleep(300)
    if initial == 'stopped':
        db.run([str(db.bin), 'stop'])
        mac.sleep(60)
    elif initial == 'drained':
        # `darkbloom start` killed after its drain: running, drained, recovery fenced off
        db.proc.lifecycle = {'outcome': 'drained', 'remaining': 0}
        db.proc.warm = {}
        db.disabled = True
        mac.sleep(30)
    return mac


def autopilot_mac(phase='shadow', version='0.9.16', models=(GEMMA,), initial='running', **spec):
    """A Mac enrolled in Darkbloom Autopilot before BloomGauge opens (FakeDarkbloom.enroll on a
    user_mac): `phase` 'shadow' (as prod runs), 'active', 'waiting' (no lease) or 'paused'
    (`darkbloom autopilot pause`); `initial` 'stopped': `darkbloom stop` afterwards (--force on
    0.9.15, whose drain control is broken). Settled two minutes in."""
    mode = {'shadow': 'shadow', 'active': 'active', 'waiting': None, 'paused': 'shadow'}[phase]
    mac = user_mac(models=models, version=version, coordinator_autopilot=mode, **spec)
    db = mac.darkbloom
    db.enroll()
    if phase == 'paused':
        db.user_run('autopilot', 'pause')
    mac.sleep(120)
    if initial == 'stopped':
        db.user_run('stop', *(['--force'] if db.decode_bug() else []))
        mac.sleep(60)
    return mac


class RealisticTimings:
    """Field timings for measurement runs (test_guardian_sim, GUARDIAN_SIM_REALISTIC=1), each
    drawn from a seeded `rng` when it happens (own-evidence.md §1.6: 149 switches; darkbloom-
    code.md §1.1, §2.3). The fast defaults make a restart nearly free, so an invariant about
    slow recovery could hardly fail (Review C, T2):
    - the coordinator verifies a new session in minutes (log-normal, median 4 min, p90 ~7),
      not the default 5 s; a restart meanwhile starts that over;
    - a drain waits for accepted work: 3-20 s mostly, 1-4 min a fifth of the time;
    - the first routed job after a start (or a reconnect): median ~8 min, p90 ~13 min;
    - the base reward: Darkbloom settles each 5-minute epoch at one instant (`offset`, per Mac)
      and pays it only if the Mac was eligible for 90% of it, so eligibility gained mid-epoch
      earns from the next settlement (earning_ready); any break starts over."""

    EPOCH = 300

    def __init__(self, rng, offset=None):
        self.rng = rng
        self.offset = rng.uniform(0, self.EPOCH) if offset is None else offset

    def trust_delay(self):
        return min(16 * 60, self.rng.lognormvariate(math.log(240), 0.45))

    def drain_seconds(self):
        return self.rng.uniform(3, 20) if self.rng.random() < 0.8 else self.rng.uniform(60, 240)

    def first_job(self):
        return self.rng.lognormvariate(math.log(480), 0.4)

    def paid_from(self, since):
        """The settlement from which a Mac eligible since `since` earns the base reward."""
        start = since - (since - self.offset) % self.EPOCH  # the epoch `since` falls in
        return start if since - start <= 0.1 * self.EPOCH else start + self.EPOCH


# ---- setup: a Mac before Darkbloom (darkbloom_setup, darkbloom_install; SPEC §12) ---------
#
# A temporary HOME in one of SETUP_STATES and a runner + popen for every command setup sends:
# the darkbloom CLI (login, models, start, stop, logout, idle, enclave), codesign, spctl, tar,
# launchctl, osascript (the Trash), ps and sw_vers. Signatures are fake: a bundle's
# Contents/_CodeSignature/fake-signature.json (or a file's `.fake-signature.json` sidecar) says
# who signed it and whether Apple notarized it. Nothing here reaches the network, the real
# ~/.darkbloom, the real launchd domain or the real Trash; tar is the only real command, and
# only on files inside the temporary HOME.

SETUP_STATES = (
    'not-installed',  # nothing of Darkbloom's
    'installed-no-token',  # installed and verified, never signed in, no model, no plist
    'no-model',  # installed and signed in, no model downloaded
    'no-plist',  # installed, signed in, a model on disk, never started
    'running',  # set up and earning (Andrew's Mac)
    'dev-build',  # installed, but signed by someone else (a developer build): left alone
)
TEAM = 'SLDQ2GJ6TL'
PROVIDER = 'io.darkbloom.provider'
FAKE_SIGNATURE = 'Contents/_CodeSignature/fake-signature.json'
STARTED_TEXT = 'Provider started as background service.\n'
# install.sh's runtime-smoke environment
SMOKE_ENV = {
    'DARKBLOOM_NO_UPDATE_CHECK': '1',
    'DARKBLOOM_GEMMA4_PREFILL_CHUNK_EVAL': '18',
    'MLX_GEMMA4_FUSED_WEIGHTED_UNSORT': '1',
    'MLX_GATHER_QMM_EXPERT_SLICES': '1',
}
LOGIN_CODE = 'WDJB-MJHT'
LOGIN_URL = 'https://console.darkbloom.dev/link'  # the coordinator's verification_uri
SETUP_CATALOG = [
    {'id': 'gpt-oss-20b', 'display_name': 'GPT-OSS 20B', 'size_gb': 12.1, 'total_size_bytes': 12104215835, 'min_ram_gb': 24, 'status': 'active', 'active': True, 'required_provider_capabilities': [], 'hugging_face_id': 'gpt-oss-20b'},
    {'id': GEMMA, 'display_name': 'Gemma 4 26B', 'size_gb': 15.6, 'total_size_bytes': 15641239295, 'min_ram_gb': 36, 'status': 'beta', 'active': True, 'required_provider_capabilities': [], 'hugging_face_id': GEMMA},
    {'id': QWEN, 'display_name': 'Qwen3.5 35B A3B', 'size_gb': 20.9, 'total_size_bytes': 20893747852, 'min_ram_gb': 36, 'status': 'beta', 'active': True, 'required_provider_capabilities': [], 'hugging_face_id': 'Qwen/Qwen3.5-35B-A3B'},
    {'id': 'EigenLabs/Qwen3.8-27B-4bit-mtp', 'display_name': 'Qwen 3.8 27B', 'size_gb': 16.3, 'total_size_bytes': 16320415757, 'min_ram_gb': 36, 'status': 'active', 'active': True, 'required_provider_capabilities': ['apple_m5', 'mlx_nax'], 'hugging_face_id': 'Qwen/Qwen3.8-27B'},
    {'id': 'gemma-4-26b-8bit', 'display_name': 'Gemma 4 26B 8-bit', 'size_gb': 28.0, 'total_size_bytes': 27986040506, 'min_ram_gb': 64, 'status': 'beta', 'active': True, 'required_provider_capabilities': [], 'hugging_face_id': 'gemma-4-26b-8bit'},
    {'id': 'old-model', 'display_name': 'Old', 'size_gb': 5.0, 'total_size_bytes': 5000000000, 'min_ram_gb': 16, 'status': 'deprecated', 'active': True, 'required_provider_capabilities': []},
    {'id': 'mimo-v2.6-flash-mopd', 'display_name': 'MiMo', 'size_gb': 172.9, 'total_size_bytes': 172863462401, 'min_ram_gb': 256, 'status': 'active', 'active': True, 'required_provider_capabilities': []},
]


def signature_file(path):
    path = pathlib.Path(path)
    return path / FAKE_SIGNATURE if path.suffix in ('.app', '.xpc', '.bundle') else path.with_name(path.name + '.fake-signature.json')


def sign(path, identifier=PROVIDER, team=TEAM, anchor='apple', notarized=True, smoke=0, attest_line=True):
    target = signature_file(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({'identifier': identifier, 'team': team, 'anchor': anchor, 'notarized': notarized, 'smoke': smoke, 'attest_line': attest_line}))


APP_BINARY_BYTES = b'\xcf\xfa\xed\xfe darkbloom 0.9.12 ... engine_v2_kv_backend ...'
CAPS = 'Contents/Resources/darkbloom-runtime-capabilities'


def fake_app(app, binary=APP_BINARY_BYTES, metallib=b'metallib 0.9.12', enclave=b'\xcf\xfa\xed\xfe enclave', in_app=('darkbloom', 'darkbloom-enclave', 'mlx.metallib'), paged='1', metal=1, metal_bytes=b'kernel void paged_attention() {}', fan_helper=None, fan_parts=('helper', 'capability', 'code'), fan_mode=0o755, attest=False, **signature):
    """A Darkbloom.app laid out as install.sh expects (Darkbloom master 6af40ccb): darkbloom,
    darkbloom-enclave and mlx.metallib in Contents/MacOS, the paged-kernel-v1 capability, one
    pagedattention.metal, and (with `fan_helper`: its signing identity) the fan helper set;
    `attest`: the app-attest-callback-v1 capability. Each can be left out or changed to test a
    refusal. Returns the executable's bytes (the flat bin/darkbloom must match them)."""
    app = pathlib.Path(app)
    macos = app / 'Contents/MacOS'
    macos.mkdir(parents=True, exist_ok=True)
    (app / 'Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': PROVIDER, 'CFBundleShortVersionString': '0.9.12'}))
    if fan_helper and 'code' in fan_parts:
        binary = binary + b' darkbloom-fan-helper-v1'
    for name, data in (('darkbloom', binary), ('darkbloom-enclave', enclave), ('mlx.metallib', metallib)):
        if name in in_app:
            (macos / name).write_bytes(data)
            os.chmod(macos / name, 0o755)
    caps = app / CAPS
    caps.mkdir(parents=True, exist_ok=True)
    if paged is not None:
        (caps / 'paged-kernel-v1').write_text(paged)
    bundle = app / 'Contents/Resources/mlx-swift-lm_MLXLMCommon.bundle'
    bundle.mkdir(parents=True, exist_ok=True)
    for i in range(metal):
        folder = bundle if i == 0 else bundle / ('copy%d' % i)
        folder.mkdir(exist_ok=True)
        (folder / 'pagedattention.metal').write_bytes(metal_bytes)
    if fan_helper:
        if 'helper' in fan_parts:
            helper = app / 'Contents/Helpers/darkbloom-fan-helper'
            helper.parent.mkdir(parents=True, exist_ok=True)
            helper.write_bytes(b'\xcf\xfa\xed\xfe fan helper')
            os.chmod(helper, fan_mode)
            sign(helper, identifier=fan_helper)
        if 'capability' in fan_parts:
            (caps / 'fan-helper-v1').write_text('1')
    if attest:
        (caps / 'app-attest-callback-v1').write_text('1')
    sign(app, **signature)
    return binary


def make_bundle(root, version='0.9.12', flat=None, members=None, **app):
    """(tarball bytes, release JSON) for a fake Darkbloom release. `flat`: override bin/ files'
    bytes (None leaves one out); `members`: extra raw tar members (name, TarInfo tweaks) for
    unsafe-archive tests; `app`: fake_app's options."""
    import hashlib
    import tarfile

    root = pathlib.Path(root)
    src = root / 'bundle-src'
    shutil_rmtree(src)
    src.mkdir(parents=True)
    metallib = app.get('metallib', b'metallib 0.9.12')
    binary = fake_app(src / 'Darkbloom.app', **app)
    (src / 'bin').mkdir()
    files = {'darkbloom': binary, 'darkbloom-enclave': b'\xcf\xfa\xed\xfe enclave', 'mlx.metallib': metallib}
    files.update(flat or {})
    for name, data in files.items():
        if data is not None:
            (src / 'bin' / name).write_bytes(data)
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w:gz') as tar:
        for path in sorted(src.rglob('*')):
            tar.add(str(path), arcname=str(path.relative_to(src)), recursive=False)
        for name, tweak in members or ():
            info = tarfile.TarInfo(name)
            tweak(info)
            tar.addfile(info, io.BytesIO(b'x' * info.size) if info.isreg() else None)
    data = buffer.getvalue()
    sha = lambda b: hashlib.sha256(b).hexdigest()
    release = {
        'version': version,
        'platform': 'macos-arm64',
        'url': 'https://pub-test.r2.dev/releases/v%s/darkbloom-bundle-macos-arm64.tar.gz' % version,
        'bundle_hash': sha(data),
        'binary_hash': sha(binary),
        'metallib_hash': sha(metallib),
        'active': True,
    }
    return data, release


def shutil_rmtree(path):
    import shutil

    if pathlib.Path(path).exists():
        shutil.rmtree(str(path))


class FakeResponse(io.BytesIO):
    def __init__(self, data, url, length=True):
        super().__init__(data)
        self.url = url
        self.headers = {'Content-Length': str(len(data))} if length else {}

    def geturl(self):
        return self.url


class FakeOpener:
    """urlopen for setup: the release JSON, the tarball and the catalog, by URL. `redirects`:
    {url: final url} (the final URL a response reports)."""

    def __init__(self, release=None, bundle=None, catalog=None):
        self.routes = {}
        self.redirects = {}
        self.calls = []
        if release is not None:
            self.routes['https://api.darkbloom.dev/v1/releases/latest'] = json.dumps(release).encode()
            if bundle is not None:
                self.routes[release['url']] = bundle
        self.routes['https://api.darkbloom.dev/v1/models/catalog'] = json.dumps({'models': SETUP_CATALOG if catalog is None else catalog}).encode()

    def __call__(self, url, timeout=None):
        self.calls.append(url)
        if url not in self.routes:
            raise urllib.error.URLError('not reachable in tests: %s' % url)
        return FakeResponse(self.routes[url], self.redirects.get(url, url))


class FakeChild:
    """A Popen for a long-running CLI command: `script(child)` runs on a thread and emits lines
    with child.say(); its return value is the exit code."""

    pids = 7000

    def __init__(self, argv, script):
        import queue

        FakeChild.pids += 1
        self.pid = FakeChild.pids
        self.argv = argv
        self.lines = queue.Queue()
        self.returncode = None
        self.stopped = threading.Event()
        self.done = threading.Event()
        self.stdout = self._iter()
        self.thread = threading.Thread(target=self._run, args=(script,), daemon=True)
        self.thread.start()

    def _iter(self):
        """Lines, as a text pipe gives them: a write without a newline waits for the next."""
        pending = ''
        while True:
            chunk = self.lines.get()
            if chunk is None:
                if pending:
                    yield pending
                return
            pending += chunk
            while '\n' in pending:
                line, pending = pending.split('\n', 1)
                yield line + '\n'

    def say(self, line):
        self.lines.put(line if line.endswith('\n') else line + '\n')

    def write(self, text):
        self.lines.put(text)

    def _run(self, script):
        try:
            code = script(self)
        except Exception:
            code = 70
        self.returncode = -15 if self.stopped.is_set() else code
        self.lines.put(None)
        self.done.set()

    def poll(self):
        return self.returncode if self.done.is_set() else None

    def wait(self, timeout=None):
        if not self.done.wait(timeout):
            raise subprocess.TimeoutExpired(self.argv, timeout)
        return self.returncode

    def terminate(self):
        self.stopped.set()

    kill = terminate


class SetupDarkbloom:
    """A Mac for setup tests (see above). `state`: one of SETUP_STATES."""

    def __init__(self, state='not-installed', macos='27.0', model=GEMMA, login='approve', memory_gb=48):
        import tempfile

        assert state in SETUP_STATES
        self.tmp = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.tmp.name).resolve() / 'home'
        self.home.mkdir()
        self.macos = macos
        self.memory_gb = memory_gb
        self.login = login  # 'approve', 'already', 'expire', 'deny', 'unreachable'
        self.login_code = LOGIN_CODE
        self.login_url = LOGIN_URL
        self.approve = threading.Event()  # the user approved in the browser
        self.approve.set()
        self.commands = []  # every runner argv
        self.spawned = []  # every popen argv
        self.events = []  # (monotonic time, what) for ordering checks
        self.unexpected = []
        self.downloaded = set()
        self.download_fail = False
        self.download_hold = threading.Event()
        self.download_hold.set()
        self.enclave_rc = 0
        self.start_fail = None  # Darkbloom's error text for a failing `start`
        self.autopilot = None  # Darkbloom's version when the Mac is enrolled in Autopilot (enroll)
        self.approve_on_start = True  # a started Mac is approved at once (else: pending)
        self.gatekeeper_off = False
        self.idle = {'idleTimeoutMins': 60, 'pinned': False}
        self.fail_codesign_for = set()  # paths codesign refuses whatever their signature
        self.ps = {}  # pid -> command line
        self.lock = threading.RLock()
        self.dark = self.home / '.darkbloom'
        self.bin = self.dark / 'bin/darkbloom'
        self.plist = self.home / 'Library/LaunchAgents' / (LABEL + '.plist')
        self.cache = self.home / '.cache/huggingface/hub'
        if state != 'not-installed':
            self.install(dev=state == 'dev-build')
        if state in ('no-model', 'no-plist', 'running', 'dev-build'):
            self.write_token()
        if state in ('no-plist', 'running', 'dev-build'):
            self.put_model(model)
        if state in ('running', 'dev-build'):
            self.write_plist(model)
            self.write_state(model, approved=True)

    def close(self):
        self.approve.set()
        self.download_hold.set()
        self.tmp.cleanup()

    # -- the tree -------------------------------------------------------------------------

    def install(self, dev=False):
        fake_app(self.dark / 'Darkbloom.app', team='ABCDE12345' if dev else TEAM, identifier=PROVIDER, notarized=not dev)
        (self.dark / 'bin').mkdir(parents=True, exist_ok=True)
        for name in ('darkbloom', 'darkbloom-enclave', 'mlx.metallib'):
            link = self.dark / 'bin' / name
            if os.path.lexists(link):
                os.unlink(link)
            os.symlink('../Darkbloom.app/Contents/MacOS/' + name, str(link))  # as install.sh links

    def write_token(self):
        self.dark.mkdir(parents=True, exist_ok=True)
        token = self.dark / 'auth_token'
        token.write_text('eigeninference-pt-' + '0' * 64)
        os.chmod(token, 0o600)

    def put_model(self, model, fraction=1.0):
        row = next(r for r in SETUP_CATALOG if r['id'] == model)
        folder = self.cache / ('models--' + row.get('hugging_face_id', model).replace('/', '--'))
        (folder / 'blobs').mkdir(parents=True, exist_ok=True)
        if fraction >= 1:
            self.downloaded.add(model)
        return folder

    def write_plist(self, model):
        self.plist.parent.mkdir(parents=True, exist_ok=True)
        self.plist.write_bytes(plistlib.dumps({'Label': LABEL, 'ProgramArguments': [str(self.bin), 'start', '--foreground', '--model', model]}))

    def enroll(self, model, version='0.9.16', selected=None):
        """Darkbloom Autopilot enrollment (provider.toml [backend.model_autopilot], `selected`:
        the downloaded models by default) on a Mac with `model` installed in its launch agent,
        stopped an hour ago (its last daemon-state left behind); `version` decides how `start
        --model` answers. Returns the section."""
        self.autopilot = version
        self.write_plist(model)
        section = self.write_enrollment(
            enabled_models=[model], enabled=True, consent_recorded=True, paused=False,
            selected_models=sorted(selected or self.downloaded or [model]), revision=new_revision(),
        )
        self.write_state(model, approved=True, age=3600)  # what it wrote before its stop, an hour ago
        return section

    def enrollment(self):
        path = self.home / CANONICAL
        return parse_toml(path.read_text()).get(AP_SECTION) if path.exists() else None

    def write_enrollment(self, enabled_models=None, **changes):
        path = self.home / CANONICAL
        table = parse_toml(path.read_text()) if path.exists() else {'backend': {}}
        if enabled_models is not None:
            table.setdefault('backend', {})['enabled_models'] = list(enabled_models)
        section = dict(ap_settings(table.get(AP_SECTION)), **changes)
        table[AP_SECTION] = section
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dump_toml(table))
        return section

    def write_state(self, model, approved, age=0):
        """daemon-state as a daemon `age` seconds ago wrote it (an old one outlives the daemon).
        Enrolled (`autopilot`): that Darkbloom's version, its whole set advertised, its snapshot
        and phase, as FakeDarkbloom.write_state writes them."""
        import time as _time

        now = _time.time() - age
        trust = {'status': 'online', 'trust_level': 'hardware' if approved else 'self_signed'}
        state = {
            'written_at': now, 'started_at': now - 60, 'pid': 4242,
            'version': '0.9.12', 'advertised_models': [model], 'trust': trust,
        }
        section = self.enrollment() if self.autopilot else None
        if section and has_consent(section):
            key = 'autopilot' if version_tuple(self.autopilot) == AUTOPILOT_VERSION else 'autopilot_state'
            state.update(version=self.autopilot, advertised_models=list(section['selected_models']),
                         autopilot_phase='shadow')
            state[key] = {
                'protocol': 2, 'active': False, 'observe_only': True, 'paused': False,
                'revision': section['revision'], 'selected_models': list(section['selected_models']),
                'enabled': True, 'cached_only': True, 'pinned_models': [], 'max_model_slots': 3,
                'min_dwell_seconds': 1800, 'min_idle_seconds': 60, 'load_history': [],
                'resident_models': [{'model_id': model, 'resident_seconds': 60, 'idle_seconds': 0,
                                     'weights_gb': 15.6, 'resident_gb': 14.5}],
            }
        self.dark.mkdir(parents=True, exist_ok=True)
        (self.dark / 'daemon-state.json').write_text(json.dumps(state))

    def tree(self):
        """Every path under the home (links not followed): to prove nothing was written."""
        out = []
        for directory, dirs, files in os.walk(str(self.home)):
            for name in dirs + files:
                out.append(os.path.relpath(os.path.join(directory, name), str(self.home)))
        return sorted(out)

    def note(self, what):
        import time as _time

        with self.lock:
            self.events.append((_time.monotonic(), what))

    # -- the runner -------------------------------------------------------------------------

    def run(self, argv, **kwargs):
        argv = [str(a) for a in argv]
        with self.lock:
            self.commands.append(argv)
        head = argv[0]
        done = lambda code=0, out='', err='': subprocess.CompletedProcess(argv, code, stdout=out, stderr=err)
        if head == '/usr/bin/sw_vers':
            return done(0, self.macos + '\n')
        if head == '/usr/bin/codesign':
            return self.codesign(argv, done)
        if head == '/usr/sbin/spctl':
            path = argv[-1]
            data = self.signature(path)
            if self.gatekeeper_off:
                return done(0, '', '%s: accepted\noverride=security disabled\n' % path)
            if data and data.get('notarized') and data.get('anchor') == 'apple':
                return done(0, '', '%s: accepted\nsource=Notarized Developer ID\n' % path)
            return done(3, '', '%s: rejected\nsource=Unnotarized Developer ID\n' % path)
        if head == '/usr/bin/tar':
            archive, dest = argv[argv.index('-f') + 1], argv[argv.index('-C') + 1]
            for path in (archive, dest):
                assert os.path.realpath(path).startswith(str(self.home) + os.sep), path
            return subprocess.run(argv, **kwargs)
        if head == '/bin/launchctl':
            self.note('launchctl ' + ' '.join(argv[1:]))
            return done(0)
        if head == '/usr/bin/osascript':
            return self.trash(argv, done)
        if head == '/bin/ps':
            pid = int(argv[-1])
            return done(0, self.ps[pid] + '\n') if pid in self.ps else done(1)
        if head.endswith('/Contents/MacOS/darkbloom') and argv[1:] == ['runtime-smoke']:
            env = kwargs.get('env') or {}
            self.note('smoke')
            self.smoke_env = {k: env.get(k) for k in SMOKE_ENV}
            assert self.smoke_env == SMOKE_ENV, self.smoke_env
            app = head.split('/Contents/MacOS/')[0]
            data = self.signature(app) or {}
            out = 'runtime smoke: ok\n'
            if os.path.exists(os.path.join(app, CAPS, 'app-attest-callback-v1')) and data.get('attest_line', True):
                out += 'app-attest-callback-runtime-smoke: ok\n'
            return done(data.get('smoke', 1), out)
        if head == str(self.dark / 'bin/darkbloom-enclave') and argv[1:] == ['info']:
            self.note('enclave')
            return done(self.enclave_rc, 'Secure Enclave key ready\n')
        if head == str(self.bin):
            return self.cli(argv, argv[1:], done)
        self.unexpected.append(argv)
        raise FileNotFoundError(head)

    def signature(self, path):
        try:
            return json.loads(signature_file(path).read_text())
        except (OSError, ValueError):
            return None

    def codesign(self, argv, done):
        req = next(a[3:] for a in argv if a.startswith('-R='))
        path = argv[-1]
        data = self.signature(path)
        identifier = re.search(r'identifier "([^"]+)"', req).group(1)
        team = re.search(r'subject\.OU\] = "([^"]+)"', req).group(1)
        ok = (
            argv[1:5] == ['--verify', '--deep', '--strict', argv[4]]
            and req.startswith('anchor apple generic and ')
            and data is not None
            and data.get('anchor') == 'apple'
            and data.get('identifier') == identifier
            and data.get('team') == team
            and os.path.realpath(path) not in self.fail_codesign_for
        )
        return done(0) if ok else done(3, '', '%s: test-requirement: code failed to satisfy specified code requirement(s)\n' % path)

    def trash(self, argv, done):
        path = pathlib.Path(argv[-1])
        assert path.is_absolute() and str(path).startswith(str(self.home) + os.sep), path
        bin_ = self.home / '.Trash-fake'
        bin_.mkdir(exist_ok=True)
        target = bin_ / path.name
        n = 1
        while os.path.lexists(target):
            n += 1
            target = bin_ / ('%s %d' % (path.name, n))
        os.rename(str(path), str(target))
        self.note('trash ' + str(path.relative_to(self.home)))
        return done(0, 'moved\n')

    def cli(self, argv, args, done):
        self.note(' '.join(['darkbloom'] + args))
        if args[:3] == ['models', 'list', '--json']:
            rows = []
            for model in sorted(self.downloaded):
                row = next(r for r in SETUP_CATALOG if r['id'] == model)
                rows.append({'id': model, 'size_bytes': row['total_size_bytes'], 'estimated_memory_gb': row['size_gb'], 'template_render_ok': True})
            return done(0, json.dumps({'cacheDirectory': str(self.cache), 'models': rows}))
        if args[:1] == ['start']:
            assert '--idle-timeout' not in args
            if '--model' not in args:  # no TTY: the picker reads nothing (an enrolled 0.9.15 re-verifies)
                if self.autopilot == '0.9.15' and self.plist.exists():
                    model = self.enrollment()['selected_models'][0]
                    self.write_state(model, approved=self.approve_on_start)
                    return done(0, STARTED_TEXT)
                return done(64, '', validation_error('No models selected.'))
            model = args[args.index('--model') + 1]
            if self.start_fail:
                return done(1, 'Starting provider...\n', self.start_fail)
            if self.autopilot == '0.9.15':  # StartCommand+Autopilot.swift:18-20 (v0.9.15)
                return done(64, '', validation_error(AUTOPILOT_START_REFUSAL))
            if model not in self.downloaded:
                return done(1, '', 'No models selected.\n')
            if self.autopilot:  # 0.9.16: still enrolled, a new startup selection and revision
                self.write_enrollment(enabled_models=[model], revision=new_revision())
            self.write_plist(model)
            self.write_state(model, approved=self.approve_on_start)
            return done(0, STARTED_TEXT)
        if args[:1] == ['restart']:  # RestartCommand.swift: the installed launch agent, as it is
            if not self.plist.exists():
                return done(64, '', validation_error(RESTART_NOT_INSTALLED))
            args_ = plistlib.loads(self.plist.read_bytes())['ProgramArguments']
            model = args_[args_.index('--model') + 1]
            self.write_state(model, approved=self.approve_on_start)
            return done(0, 'Provider started.\nProvider restarted and freshly authorized (legacy).\n'
                           '  darkbloom status  Check status\n')
        if args == ['stop']:
            state = self.dark / 'daemon-state.json'
            if state.exists():
                state.unlink()
            return done(0, 'Provider stopped.\n')
        if args == ['logout']:
            token = self.dark / 'auth_token'
            if token.exists():
                token.unlink()
            return done(0, 'Logged out.\n')
        if args[:3] == ['idle', 'status', '--json']:
            return done(0, json.dumps(self.idle))
        if args[:2] == ['idle', 'keep-loaded']:
            self.idle = {'idleTimeoutMins': 0, 'pinned': True}
            return done(0, 'Idle policy: always ready\n')
        self.unexpected.append(argv)
        return done(64, '', 'Error: Unknown command\n')

    # -- popen: login and models download -----------------------------------------------

    def popen(self, argv, **kwargs):
        argv = [str(a) for a in argv]
        assert kwargs.get('stdin') == subprocess.DEVNULL
        with self.lock:
            self.spawned.append(argv)
        if argv == [str(self.bin), 'login']:
            self.note('login start')
            return FakeChild(argv, self.login_script)
        if argv[:3] == [str(self.bin), 'models', 'download']:
            self.note('download start')
            return FakeChild(argv, lambda child: self.download_script(child, argv[3]))
        self.unexpected.append(argv)
        raise FileNotFoundError(argv[0])

    def login_script(self, child):
        """LoginCommand.swift's output (Darkbloom master 6af40ccb): stdout lines each followed
        by a blank line, indented 2 and 4 spaces, flushed only at the first poll; a "." per
        poll with no newline; failures on stderr with exit 1 (merged here, as BloomGauge reads
        both)."""
        import time as _time

        if self.login == 'already':
            self.write_token()  # Darkbloom says so when a token is there (it appeared meanwhile)
            child.say("Already logged in (token: eigeninference-pt-0a1b2c3d...). Run 'darkbloom logout' first to unlink.")
            self.note('login end')
            return 1
        if self.login == 'unreachable':
            child.say('Failed to reach coordinator: The Internet connection appears to be offline.')
            self.note('login end')
            return 1
        _time.sleep(0.05)  # nothing until the first poll flushes stdout
        child.write(
            '  To link this machine, open this URL in your browser:\n\n'
            '    ' + self.login_url + '\n\n'
            '  Then enter this code:\n\n'
            '    ' + self.login_code + '\n\n'
            '  Waiting for approval (expires in 15 minutes)...'
        )
        polls = 0
        failing = self.login in ('expire', 'deny')
        while failing or not self.approve.wait(0.02):
            if child.stopped.is_set():
                return -15
            _time.sleep(0.02 if failing else 0)
            child.write('.')
            polls += 1
            if self.login == 'expire' and polls >= 3:
                child.write('\n')
                child.say("Device code expired. Run 'darkbloom login' again.")
                self.note('login end')
                return 1
            if self.login == 'deny' and polls >= 3:
                child.write('\n')
                child.say('Authorization failed: access_denied')
                self.note('login end')
                return 1
        self.write_token()
        child.write('.\n\n')
        child.write(
            '  Account linked successfully!\n\n'
            '  Your provider will now be connected to your account.\n\n'
            '  Earnings will be credited to your account wallet.\n\n'
            '  Start serving with: darkbloom start\n\n'
        )
        self.note('login end')
        return 0

    def download_script(self, child, model):
        row = next(r for r in SETUP_CATALOG if r['id'] == model)
        folder = self.put_model(model, fraction=0)
        part = folder / 'blobs' / 'shard.part'
        for i in range(1, 5):
            while not self.download_hold.wait(0.02):
                if child.stopped.is_set():
                    return -15
            if child.stopped.is_set():
                return -15
            with open(str(part), 'ab') as handle:
                handle.write(b'\0' * 8192)
            child.say('Downloading %s: shard %d/4' % (row['id'], i))
            import time as _time

            _time.sleep(0.03)
        if self.download_fail:
            child.say('Error: the network connection was lost')
            self.note('download end')
            return 1
        self.downloaded.add(model)
        child.say('Downloaded %s' % model)
        self.note('download end')
        return 0


class FakeKeepLoaded:
    """guardian_idle.KeepLoaded's surface for setup tests: action() (on/off, written by a short
    worker, as the real one does) and first_start() (a waiting change written now). `default`:
    on by default (a brand-new install), not written yet."""

    def __init__(self, fake, optimizer, default=False):
        self.fake, self.o = fake, optimizer
        self.memory = {'enabled': default, 'changedAt': None, 'result': {'status': 'waiting'} if default else None}
        self.applier = None
        self.actions = []
        self.first_starts = 0

    def write(self):
        import time as _time

        if self.memory['enabled'] and self.memory['changedAt'] is None:
            self.fake.run([str(self.fake.bin), 'idle', 'keep-loaded'])
            self.memory.update(changedAt=_time.time(), result={'status': 'done', 'detail': 'Saved.', 'at': _time.time()})
        elif not self.memory['enabled']:
            self.memory.update(changedAt=None, result={'status': 'done', 'detail': 'Off.', 'at': _time.time()})

    def action(self, data, source='mac'):
        self.actions.append((data, source))
        self.memory['enabled'] = data['enabled']
        self.memory['result'] = {'status': 'waiting'}
        self.applier = threading.Thread(target=self.write, daemon=True)
        self.applier.start()
        return {}

    def first_start(self):
        self.first_starts += 1
        self.fake.note('keep-loaded first start')
        if self.applier is not None:
            self.applier.join()
        self.write()
        return {}


class FakeControl:
    """optimizer_control's On for setup tests: canEnable once the Mac is approved."""

    def __init__(self, fake, optimizer=None):
        self.fake = fake
        self.optimizer = optimizer
        self.actions = []

    def snapshot(self):
        approved = (self.fake.dark / 'daemon-state.json').exists()
        return {
            'controlVersion': 'v1',
            'providerVersion': 'p1',
            'firstPlan': True,
            'currentModel': GEMMA,
            'selected': [],
            'models': [
                {'id': GEMMA, 'available': True},
                {'id': 'gpt-oss-20b', 'available': True},
                {'id': QWEN, 'available': True},
                {'id': 'gemma-4-26b-8bit', 'available': False},
            ],
            'demandPolicy': {'managerStrategy': 1},
            'automatic': {'mode': 'manual', 'canEnable': approved},
        }

    def action(self, data, source='mac'):
        if data.get('action') == 'keep-loaded':  # the card's toggle goes through this route
            return self.optimizer.keep_loaded.action(data, source)
        self.actions.append((data, source))
        self.fake.note('manager on')
        return {}


class FakeOptimizer:
    """The Optimizer surface setup uses: its runner, command lock, update guard, command notes,
    Guardian check, state, Keep my model loaded and the On control."""

    def __init__(self, fake, keep_loaded=True, default=False):
        self.fake = fake
        self.runner = fake.run
        self.command_lock = threading.Lock()
        self.lock = threading.RLock()
        self.state = {'mode': 'observe'}
        self.notes = []
        self.paused = []

        class Guard:
            def active(self):
                return False

        self.update_guard = Guard()
        self.keep_loaded = FakeKeepLoaded(fake, self, default) if keep_loaded else None
        self.automatic_control = FakeControl(fake, self)

    def keep_loaded_first_start(self):
        """Optimizer.keep_loaded_first_start: the view, or None without Guardian; never raises."""
        if self.keep_loaded is None:
            return None
        try:
            return self.keep_loaded.first_start()
        except Exception:
            return None

    def note_command(self, action, model=None, at=None):
        self.notes.append(('command', action, model))

    def guardian_check(self, who, kind, why='', target=None, raw=None, record=False, **context):
        self.notes.append(('guardian', who, kind, target))
        return None

    def pause_internal(self, detail, keep_automatic_intent=None):
        self.paused.append(detail)
        self.state['mode'] = 'observe'

    # "Sign in to Darkbloom" (darkbloom_setup.provider_after_signin): the Optimizer's own paths.

    def config_options(self):
        return ()

    def read_options(self):
        """Optimizer.read_options: the launch agent's selection, options and environment."""
        args = plistlib.loads(self.fake.plist.read_bytes())['ProgramArguments']
        return args[args.index('--model') + 1], [], {}

    def _send(self, argv):
        flags = [a for a in argv[1:] if a.startswith('-')]
        assert not any('autopilot' in f.lower() or f == '--force' for f in flags), argv
        result = self.runner(argv)
        if result.returncode != 0:
            raise subprocess.CalledProcessError(result.returncode, argv, stderr=result.stderr)

    def command(self, target, options, environment):
        """Optimizer.command: `darkbloom start --model` (the model controls' path)."""
        self.notes.append(('start-model', target))
        self.note_command('start', target)
        self._send([str(self.fake.bin), 'start', *options, '--model', target])

    def restart_service(self, who, why, raw=None, options=None, environment=None):
        """Optimizer.restart_service: `darkbloom restart` (an Autopilot-enrolled Mac)."""
        self.notes.append(('restart-service', who))
        self.note_command('restart', None)
        self._send([str(self.fake.bin), 'restart'])
