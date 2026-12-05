"""Local, opt-in model experiments and evidence-based provider switching."""

import copy, functools, hashlib, inspect, json, math, os, pathlib, plistlib, re, ssl, subprocess, threading, time, urllib.error, uuid
from xml.parsers.expat import ExpatError
from optimizer_store import OptimizerStore, device_id, CONTINUITY_SECONDS
from manager_usage import ManagerUsage
from decision_journal import DecisionJournal, reason_code
from switch_alerts import SwitchAlerts, switch_reason
from model_readiness import model_readings, readiness, session_key
from provider_sessions import matching_process, process_identity
from provider_reporting import (
    admission_closed,
    admission_failed,
    observed_models,
    reporting_scope,
    ReportingIdentity,
)
from prewarm import prewarm, local_request, WarmupError, WarmupDeferred
from cache_recovery import (
    CacheRecoveryError,
    INTERRUPTED_DETAIL,
    PERMISSION_DETAIL,
    PRESSURE_TARGET,
    RETRY_NEXT_SWITCH,
    RETRY_PER_SESSION,
    cleanup_interrupted,
    clear_file_cache,
    credit_fits,
    failure_fields,
    file_cache_blocked,
    file_cache_credit,
    needs_clearing,
    permission_failure,
    pressure_after,
)
from model_combinations import (
    members,
    selection_key,
    same_selection,
    selection_label,
    pair_budget,
    constrain as capacity_constrain,
    combination_config_error,
    configured_reserve_gb,
    DEFAULT_RESERVE_GB,
)
from demand_optimizer import (
    DemandOptimizer,
    policy as demand_policy,
    repaired_policy,
    legacy_strategy,
    POLICY_REVISION,
    VOLUNTARY_KINDS,
)
import fit_proof
import diagnostics  # SWITCH_FAILURE_CODES: which codes a problem report can name
import first_request
import manager
import network_health
import serving_now
import switch_readout
import switch_rules
import unpaid_builds
import logging
import bloom_log  # quiet until the app configures logging
import bloom_events
import control_log

log = logging.getLogger('bloom.optimizer')
from update_guard import UpdateGuard
from serving_trust import daemon_authorized, daemon_verifying, roster_authorized
from provider_control import (
    DRAINED,
    ENDPOINT_SETUP,
    EndpointNotice,
    EndpointSetup,
    ProviderControl,
    Refusal,
    endpoint_fix,
    endpoint_issue,
    endpoint_refusal,
    multi_model_notice,
)
from manual_selection import ManualSelection, manual_set_view, manual_trial_view
from optimizer_control import OptimizerControl, UNCHECKED, outside_warmup, own_change
from stall_control import StallControl, SWITCH_PROBE_KIND, switch_probe_due
from optimizer_live import OptimizerLive
from manager import ManagerControl, provider_busy
from pay_calibration import PayCalibration
import autopilot
import darkbloom_pair

# ExternalChange and NothingSent live in autopilot.py (a leaf module), so its refusals
# (AutopilotOwns, DarkbloomCantTakeCommands, DarkbloomBusy: REFUSED) are NothingSent;
# `from optimizer import ...` still works.
from autopilot import REFUSED, AutopilotOwns, ExternalChange, NothingSent

# Absent (the public build): left out quietly. There but broken: logged once logging is set up
# (bloom_log.left_out) and left out the same way, so the app runs as the public build does.
try:  # Guardian "Keep this Mac earning" (private): keep-warm and recovery in every mode
    from guardian_modes import Guardian
except Exception as error:  # the public build: only the manager keeps a model running
    bloom_log.left_out(
        error, 'guardian_modes', log, 'Keep this Mac earning is off: guardian_modes could not load'
    )
    Guardian = None
try:  # Guardian "Keep my model loaded" (private): absent from the public build
    from guardian_idle import KeepLoaded
except Exception as error:
    bloom_log.left_out(
        error, 'guardian_idle', log, 'Keep my model loaded is off: guardian_idle could not load'
    )
    KeepLoaded = None
try:  # Guardian "Pause on battery" (private): absent from the public build
    from guardian_pause import PauseOnBattery
except Exception as error:
    bloom_log.left_out(
        error, 'guardian_pause', log, 'Pause on battery is off: guardian_pause could not load'
    )
    PauseOnBattery = None
from demand_confirmation import (
    advance as advance_confirmation,
    pause as pause_confirmation,
    scope as confirmation_scope,
    view as confirmation_view,
)

MODES = ('observe', 'demand')
VALUE_FLAGS = {'--config', '-c', '--coordinator-url', '--idle-timeout', '--port', '--bind'}
BOOL_FLAGS = {'--local-endpoint', '--no-auth'}
MANUAL_IDLE_TIMEOUT = 300
DISPLAY_DECISION_SECONDS = 10  # display_decision: how long the page's reads share one Manager decision
# `darkbloom start` returns in seconds on older providers. From 0.9.9 it first
# drains: new work is refused and accepted requests finish (600 s default
# deadline), then it restarts. Killing it mid-drain leaves the provider drained
# and serving nothing, so give it the whole deadline.
START_SECONDS = 60
DRAIN_SECONDS = 600
DRAIN_VERSION = (0, 9, 9)
# `darkbloom restart` (restart_service): its drain, its own wait for a freshly authorized
# session (--startup-timeout, 180 s) and a margin.
RESTART_SECONDS = DRAIN_SECONDS + 180 + 60
# `darkbloom restart --force` (restart_service(force=True)): it cancels the work and kills the
# process (SIGTERM, SIGKILL after 1 s) instead of draining, then waits for the fresh session.
FORCE_RESTART_SECONDS = 15 + 180 + 60
AUTO_FORCE_GAP_SECONDS = 30 * 60  # between two automatic Force restarts (auto_force_tick)
# `darkbloom switch` (live_switch_why_not, command_switch; Darkbloom 0.9.10+): the Manager's model
# moves change the hosted models of the running session after a drain, with no restart and no new
# attestation. Its `--timeout` is the drain deadline (never 0: a request unfinished then times out
# at once); a drain past it leaves admission CLOSED until a later switch or a restart. The CLI
# itself has no deadline while it hashes the weights (a big model takes minutes), so BloomGauge
# waits for the drain, the hashing and a margin.
LIVE_SWITCH = True
# A deferred Manager move (nothing sent) keeps its confirmation this long: its retries come after
# 1, 2, 4, 8 and then every 15 minutes (manager.switch_deferred), plus 5 minutes' slack.
DEFERRED_CONFIRMED_SECONDS = manager.RETRY_SECONDS + 5 * 60
# What a timed-out drain says in the CLI's words (lowercase): 0.10.0 "model-switch drain deadline
# expired; ... admission remains closed; repeat darkbloom switch", earlier source "timedOut".
TIMED_OUT_WORDS = ('drain deadline expired', 'admission remains closed', 'timedout', 'timed out')
LIVE_SWITCH_VERSION = (0, 9, 10)
# Your pick of other models goes the same way (manual_live) after waiting for a quiet moment
# (serving_now.manual_switch_wait: up to the models' long-request line, then it goes anyway).
# One switch to turn off: a pick is then a `darkbloom start --model`, as before.
MANUAL_LIVE_SWITCH = True
# The drain wait is shorter than a restart's: live_switch_wait only lets a switch start when the
# Mac is idle or its newest request is young, so a drain that needs more is a long request that
# arrived just before, and the repair (a resend, then a restart) is better than a closed Mac.
LIVE_SWITCH_DRAIN_SECONDS = 5 * 60
LIVE_SWITCH_SECONDS = LIVE_SWITCH_DRAIN_SECONDS + 10 * 60 + 60
# A live move does not wait for the moment just after Darkbloom's base-reward check (guardian_hold).
# Credits around the Oct 23 19:12-19:19Z test could not show whether a period was lost to the live
# switches alone (the window also held a plain restart), so this stays one switch to turn off.
LIVE_SKIPS_SETTLEMENT_WAIT = True
LIVE_SWITCH_SETTLE_SECONDS = 20  # after a result that says neither done nor refused: look again
# Two timed-out switches within a day, or a Darkbloom that can't switch live: moves go back to
# `darkbloom start --model` for this long.
LIVE_SWITCH_STRIKES = 2
LIVE_SWITCH_STRIKE_SECONDS = 24 * 3600
LIVE_SWITCH_OFF_SECONDS = 24 * 3600
LIVE_SWITCH_UNAVAILABLE_SECONDS = 3600
_UNSET_COMMAND = object()  # cli_refused: no providerCommand note to put back
# A failed switch can still leave the provider drained (for example a request
# that outlasts the deadline). Restart it once it has sat drained this long.
DRAINED_RESTORE_SECONDS = 120
DRAINED_LEFT = 'Darkbloom was left drained after the failed switch. '
DRAINED_RESTORE_WINDOW = 6 * 3600
SWITCH_PURGE_GAP = 120
# After a switch purge still left a model short, stop counting file cache for it. 10 minutes,
# not an hour (Andrew, Oct 4: an hour-long wait after one short clear blocked the home model
# while other apps' memory came and went).
PURGE_SHORTFALL_HOLD = 600
# A second short cleanup in a row for the same model holds the old hour, so a model that never
# fits isn't purged every 10 minutes (BK Guardian's no-loop bar).
PURGE_SHORTFALL_REPEAT_HOLD = 3600


def shortfall_hold(record):
    """How long a purgeShortfall record holds. A switch's (kind 'switch'): 10 minutes the first
    time, an hour once repeated. A repair's (reload, restore): an hour, as before."""
    record = record or {}
    if record.get('kind') == 'switch' and record.get('count', 1) < 2:
        return PURGE_SHORTFALL_HOLD
    return PURGE_SHORTFALL_REPEAT_HOLD


def shortfall_record(previous, target, now):
    """The purgeShortfall record after a switch's cleanup for `target` didn't free enough: counted
    on while the previous switch record for the same model is within its hold plus 10 minutes,
    else a first one."""
    prev = previous if isinstance(previous, dict) else {}
    at = prev.get('at')
    repeat = (
        prev.get('kind') == 'switch'
        and prev.get('model') == target
        and isinstance(at, (int, float))
        and 0 <= now - at < shortfall_hold(prev) + PURGE_SHORTFALL_HOLD
    )
    return {
        'model': target,
        'at': now,
        'kind': 'switch',
        'count': prev.get('count', 1) + 1 if repeat else 1,
    }
# B21 (Sep 29-30): Darkbloom's words when its load gate refuses a model for memory
# (last_model_load_error, the local endpoint's 503): "Insufficient memory (15.5 GB free, need
# 23.9 GB) ...". An idle unload leaves the weights in file-backed pages Darkbloom doesn't count
# as free, whatever BloomGauge's own reading shows; the file-cache cleanup frees them.
MEMORY_REFUSAL = 'insufficient memory'
# How long a gentle load retry (Optimizer.short_load_retry) keeps the failed-load watch open.
LOAD_RETRY_WATCH_SECONDS = 600
# How long a deferred local load waits for daemon-state to show why Darkbloom refused it
# (written on events and every ~5 s).
REFUSAL_READ_SECONDS = 8
# Planner statistics go stale as history grows; see OptimizerStore.refresh_statistics.
STATISTICS_SECONDS = 6 * 3600
# Catalog models with runtime requirements (apple_m5, mlx_nax): see Optimizer.runtime_proof.
RUNTIME_UNVERIFIED = 'Runtime support is not yet verified for automatic selection.'
RUNTIME_PROOF_MINUTES = 10  # complete verified ready minutes served alone on this Mac
RUNTIME_PROOF_DAYS = 30
RUNTIME_PROOF_CACHE_SECONDS = 600
RUNTIME_PROOFS_KEY = 'runtime-proofs-v1'  # history cache: {device: {model: lastProvenAt}}


def downloadable(row, memory_gb, chip):
    """True when darkbloom_setup would offer `row` for download on this Mac (fits_here)."""
    try:
        from darkbloom_setup import fits_here

        return fits_here(row, memory_gb, chip) is None
    except Exception:
        log.exception('The download fit check failed; the download is offered as before')
        return True


class WorkResumed(Exception):
    """A busy final recheck leaves a deliberate selection queued."""


class LiveSwitchUnavailable(Exception):
    """`darkbloom switch` can't run on this provider (no live identity or live-switch metadata, an
    option it doesn't know): refused before anything was sent or changed (command_switch). The
    move is made with `darkbloom start --model` instead."""


class DemandDeferred(Exception):
    """An economic or resource change invalidated an automatic opportunity."""


_monotonic = time.monotonic  # the commands' stopwatch; a test that fakes time leaves it alone
# The event log's reason (bloom_events.WHY) for each kind of move the pending marker or an
# `optimizer.*` restart names, and for the other callers of restart_service.
COMMAND_WHY = {
    'manual': 'pick',
    'manual-start': 'pick',
    'manual-stopped-start': 'pick',
    'provider': 'user-start',
    'demand': 'manager',
    'earnings': 'manager',
    'stall-restart': 'stall',
    'restore': 'recovery',
    'restore-drained': 'recovery',
    'switch-restore': 'recovery',
    'manual-recovery': 'recovery',
    'manual-trial-return': 'return-home',
}
RESTART_WHY = {
    'provider.start': 'user-start',
    'darkbloom.signin': 'setup',
    'guardian.keep-loaded': 'idle',
    'stall.restart': 'stall',
    'manual.set-recover': 'recovery',
    'model-slots': 'user-restart',
    'battery.resume': 'battery-pause',
}


def command_word(word):
    """`word` when it is one of the event log's reasons, else None."""
    return word if isinstance(word, str) and word in bloom_events.WHY else None


def pending_why(pending):
    """The event log's reason for the move the pending marker holds: the Manager's own purpose or
    demand kind, else the kind of move."""
    pending = pending if isinstance(pending, dict) else {}
    kind = pending.get('kind')
    if kind == 'manager-restore':
        return command_word(pending.get('purpose'))
    if kind == 'manual' and pending.get('liveHung'):
        return 'pick-hung'  # a pick that restarts because the request in its way is hung
    if kind == 'demand':
        demand = pending.get('demandKind')
        return command_word(COMMAND_WHY.get(demand, demand) if isinstance(demand, str) else None)
    return command_word(COMMAND_WHY.get(kind) if isinstance(kind, str) else None)


def runaway_why(raw):
    """The event log's reason for the restart after a runaway: the shorter limit (20 minutes) or
    the usual one (30)."""
    shorter = serving_now.runaway_seconds(raw) < serving_now.RUNAWAY_FORCE_SECONDS
    return 'runaway-gemma-20min' if shorter else 'no-finish-30min'


def restart_why(who, why, force, raw):
    """The event log's reason for a restart: a person's Force restart, BloomGauge's own (the texts
    auto_force_tick gives: the drain's time, a runaway request's 20 or 30), else what `who`
    says (guardian.<purpose>, optimizer.<kind>, provider.start ...)."""
    who = who if isinstance(who, str) else ''
    if force:
        text = why if isinstance(why, str) else ''
        if who == 'person':
            return 'user-force'
        if 'drain timed out' in text:
            # The word names the default time. It stays the one code for the drain's restart on
            # every model (Qwen 3.8 27B's is later, serving_now.auto_force_seconds), since event
            # hooks and saved logs match it; the log's text carries the minutes it really waited.
            return 'drain-timeout-20min'
        return runaway_why(raw) if 'no request finished' in text else None
    owner, _, purpose = who.partition('.')
    if owner == 'optimizer':
        return command_word(COMMAND_WHY.get(purpose))
    if owner in ('guardian', 'manager'):
        return command_word(RESTART_WHY.get(who, purpose))
    return command_word(RESTART_WHY.get(who))


def command_result(error):
    """The event log's result for a command that raised `error`."""
    if isinstance(error, AutopilotOwns):
        return 'refused-autopilot'
    if isinstance(error, autopilot.DarkbloomBusy):
        return 'refused-busy'
    if isinstance(error, autopilot.DarkbloomCantTakeCommands):
        return 'refused-version'
    if isinstance(error, (NothingSent, LiveSwitchUnavailable, ValueError)):
        return 'refused'  # nothing was sent, or Darkbloom's own validation turned it away
    return 'timeout' if isinstance(error, subprocess.TimeoutExpired) else 'failed'


def command_fields(optimizer, kind, arguments):
    """darkbloom.cmd's kind, model and why, from the arguments of the call that sends a command:
    the one model it names, the reason in the pending marker (start, switch) or in who/why."""
    if kind != 'restart':
        models = arguments.get('models')
        return {
            'kind': kind,
            'model': models[0] if isinstance(models, list) and len(models) == 1 else None,
            'why': pending_why(optimizer.state.get('pending')),
        }
    raw = arguments.get('raw')
    raw = raw if isinstance(raw, dict) else getattr(optimizer, 'raw', None)
    force = bool(arguments.get('force'))
    return {
        'kind': 'restart-force' if force else 'restart',
        'model': raw.get('current_model') if isinstance(raw, dict) else None,
        'why': restart_why(arguments.get('who'), arguments.get('why'), force, raw),
    }


def logged_command(kind):
    """darkbloom.cmd for an Optimizer method that sends a command to Darkbloom, or refuses to
    before it does: one event when the call ends, with how long it took and how. The method runs,
    returns and raises exactly as before."""

    def decorate(method):
        signature = inspect.signature(method)

        @functools.wraps(method)
        def logged(self, *args, **kwargs):
            fields = {'kind': kind}
            try:
                fields = command_fields(self, kind, signature.bind(self, *args, **kwargs).arguments)
            except Exception:
                pass
            started, result = _monotonic(), 'ok'
            try:
                return method(self, *args, **kwargs)
            except BaseException as error:
                result = command_result(error)
                raise
            finally:
                seconds = _monotonic() - started
                bloom_events.emit('darkbloom.cmd', result=result, seconds=seconds, **fields)

        return logged

    return decorate


# One spelling per model family (Oct 6): Darkbloom's catalog writes "Qwen 3.5 9B" but
# "Qwen3.5 35B A3B". A first word of letters then a version number is spaced from it.
FAMILY_WORD = re.compile(r'^([A-Za-z]{2,})(\d+(?:\.\d+)?)(?=\s|$)')


def spaced_catalog(rows):
    """The catalog as read, with each display name's family word spaced from its version
    ('Qwen3.5 35B A3B' -> 'Qwen 3.5 35B A3B'), so every screen and sentence built from it spells
    a family one way, as lib/model-label.ts modelName does for the page. Other fields, and rows
    that aren't dicts, are kept as they are."""
    out = []
    for row in rows:
        name = row.get('display_name') if isinstance(row, dict) else None
        if isinstance(name, str) and FAMILY_WORD.match(name):
            row = {**row, 'display_name': FAMILY_WORD.sub(r'\1 \2', name, count=1)}
        out.append(row)
    return out


def finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


THERMAL_STATES = ('Nominal', 'Fair', 'Serious', 'Critical')  # NSProcessInfo.thermalState


def chip_temperatures(hardware):
    """The CPU and GPU temperatures the telemetry helper read (°C). Empty on a Mac whose SMC
    sensor keys the helper doesn't know; macOS's thermal state is then the heat guard."""
    return [hardware[k] for k in ('cpuTemp', 'gpuTemp') if finite(hardware.get(k))]


def hardware_current(hardware):
    """A usable hardware reading: memory, plus a heat guard (a CPU or GPU temperature, or
    macOS's thermal state). A stale helper has none: the collector blanks memory in use and
    the temperatures, and reports the thermal state 'Unavailable'."""
    return all(
        finite(hardware.get(k)) for k in ('memoryUsedGB', 'memoryTotalGB', 'memoryAvailableGB')
    ) and bool(chip_temperatures(hardware) or hardware.get('thermal') in THERMAL_STATES)


def activity_counters(raw):
    """Only work counters indicate activity; diagnostic counters may change idle."""
    stats = raw.get('stats') if isinstance(raw, dict) else None
    if not isinstance(stats, dict):
        return None
    values = tuple(stats.get(k) for k in ('requests_served', 'tokens_generated'))
    return values if all(finite(v) and v >= 0 and int(v) == v for v in values) else None


def same_activity(a, b):
    counters = activity_counters(a)
    return counters is not None and counters == activity_counters(b)


def graceful_drain(raw):
    """True when this provider's `start` drains accepted requests before restarting."""
    version = raw.get('version') if isinstance(raw, dict) else None
    match = re.match(r'(\d+)\.(\d+)\.(\d+)', version) if isinstance(version, str) else None
    return bool(match) and tuple(int(v) for v in match.groups()) >= DRAIN_VERSION


def autopilot_holds_load(st, raw, target):
    """No local warm-up of `target` now: Darkbloom Autopilot moves (active) or freezes (paused)
    the loaded models and a model of `target` isn't loaded, so the request (which bypasses
    Autopilot: ProviderLoop+LocalEndpoint.swift:113-118) would load it; or Autopilot is
    changing models (every request gets 503) or its phase can't be read. A warm-up of models
    already loaded loads nothing: it only proves this session's readiness (model_readiness)."""
    st = st if isinstance(st, dict) else {}
    if st.get('owner') not in ('autopilot', 'frozen'):
        return False
    if st.get('commandRunning') or st.get('phase') == 'unknown':
        return True
    warm = raw.get('warm_models') if isinstance(raw, dict) else None
    warm = warm if isinstance(warm, list) else []
    models = members(target) or ([target] if isinstance(target, str) and target else [])
    return not models or not all(m in warm for m in models)


def memory_refused(raw, target, since=None):
    """Darkbloom's last load error is a memory refusal of one of `target`'s models, in this
    provider session (and at or after `since`), that is still not loaded; else None."""
    raw = raw if isinstance(raw, dict) else {}
    failure = raw.get('last_model_load_error')
    failure = failure if isinstance(failure, dict) else {}
    text = ' '.join(str(failure.get(k) or '') for k in ('message', 'reason', 'error')).lower()
    warm = raw.get('warm_models') if isinstance(raw.get('warm_models'), list) else []
    at = failure.get('at')
    return (
        failure
        if (
            MEMORY_REFUSAL in text
            and failure.get('model') in (members(target) or [target])
            and failure['model'] not in warm
            and finite(at)
            and at >= (raw.get('started_at') or 0)
            and (since is None or at >= since)
        )
        else None
    )


def drained_idle(raw):
    """The provider finished a drain and nothing restarted it: it serves no work."""
    lifecycle = raw.get('lifecycle') if isinstance(raw, dict) else None
    return bool(
        isinstance(lifecycle, dict)
        and lifecycle.get('outcome') == 'drained'
        and lifecycle.get('remaining') == 0
        and raw.get('inference_active') is False
        and not raw.get('warm_models')
    )


def switching_by(pending, state):
    """Who started a running switch: 'you' (a pick in the model controls), 'manager' (the
    manager's moves and restores), 'optimizer' (legacy automatic moves) or 'bloomgauge'
    (restoring after a failed pick)."""
    kind = pending.get('kind')
    if kind in ('manual', 'manual-start'):
        return 'you'
    if kind == 'manager-restore' or kind == 'demand' and manager.enabled(state.get('demandPolicy')):
        return 'manager'
    if kind in ('demand', 'automatic'):
        return 'optimizer'
    return 'bloomgauge'


def manual_pause_at(state):
    queued_at = state.get('requestedAt')
    if (
        state.get('mode') == 'observe'
        and state.get('requestedKind') in ('manual', 'manual-trial-return')
        and state.get('requestedModel')
        and state.get('requestId')
        and finite(queued_at)
        and queued_at > 0
    ):
        return queued_at + MANUAL_IDLE_TIMEOUT
    return None


def manual_pause_due(state, now):
    deadline = manual_pause_at(state)
    return deadline is not None and finite(now) and now >= deadline


def launch_signature(options, environment):
    # Persist a comparison digest, never configuration secrets.
    return hashlib.sha256(
        json.dumps([options, environment], sort_keys=True, separators=(',', ':')).encode()
    ).hexdigest()


def reporting_models_match(roster_models, advertised):
    """The roster row lists at least one offered model and nothing else.

    Darkbloom's coordinator (0.9.10) builds this row from the models the provider
    registered, keeping only those that pass the same check that routes public
    requests to this provider: in the catalog with a matching weight hash, and the
    model's hardware, runtime and App Attest requirements met (registry/verification.go
    ForEachProviderVerification; provider_capabilities.go
    providerModelAllowedByCatalogLocked; routing_eligibility.go
    providerServesRoutableModelLocked). An offered model the row leaves out gets no
    network work on this Mac (only the owner's own requests may reach an off-catalog
    model), so it can't hide another Mac's output; statistics count the models the row
    lists. The row doesn't depend on which models are loaded: heartbeats update warm
    models only (registry/heartbeat.go)."""
    roster_set = set(roster_models)
    return bool(roster_set) and roster_set <= set(advertised)


def roster_identity(raw, rows):
    """Public models are coordinator eligibility, separate from hardware identity."""
    key = raw.get('attestation_public_key')
    if not isinstance(key, str) or not key or not isinstance(rows, list):
        raise ValueError('Invalid provider identity.')
    matches = [r for r in rows if isinstance(r, dict) and r.get('se_public_key') == key]
    if (
        len(matches) != 1
        or not isinstance(matches[0].get('provider_id'), str)
        or not matches[0]['provider_id']
    ):
        raise ValueError('Provider identity is not uniquely matched.')
    row = matches[0]
    models = row.get('models')
    valid = isinstance(models, list) and all(isinstance(m, str) and m for m in models)
    advertised = raw.get('advertised_models')
    eligible = bool(valid and selection_key(advertised) and set(models) == set(advertised))
    return {
        'provider': row['provider_id'],
        'models': models if valid else [],
        'servingEligible': eligible,
        'reportingEligible': bool(
            observed_models(advertised)
            and observed_models(models)
            and reporting_models_match(models, advertised)
            and all(isinstance(r, dict) for r in rows)
            and sum(r.get('provider_id') == row['provider_id'] for r in rows if isinstance(r, dict))
            == 1
        ),
        # Serving-authorized: hardware trust, or App Attest without MDM (serving_trust).
        'hardwareVerified': roster_authorized(row),
    }


def memory_budget(
    hardware,
    provider,
    model,
    weights,
    gpu_cache=0,
    held=0,
    config_reserve=DEFAULT_RESERVE_GB,
    capacity=None,
):
    """v0.8.16 default load reserves. Cached files overlap available pages: don't add them.

    `held`: weights of models the provider has loaded, which a switch releases even when
    its reported active GPU memory misses them. `capacity`: daemon-state's, whose load-admission
    figures can only lower the room (model_combinations.constrain); None keeps the estimate alone.
    """
    total = hardware.get('memoryTotalGB')
    available = hardware.get('memoryAvailableGB')
    resident = provider.get('memoryGB')
    if not all(finite(v) and v >= 0 for v in (total, available, resident, weights, gpu_cache)):
        return None
    # UnifiedMemoryCap.loadReserveBytes: provider.toml memory_reserve_gb, but at least what
    # the 90% cap (with its 2 GiB floor) leaves the OS.
    reserve = max(config_reserve, total * 0.1, 2)
    activation = 3.5 if model == 'gpt-oss-20b' else 5.5
    # Never more than this Mac served it in (fit_proof, Oct 30): the estimate can ask for more.
    required, proven = fit_proof.cap(model, weights + reserve + activation + 1, time.time())
    budget = {
        # A switch frees what Darkbloom reports as resident. Only when it reports nothing,
        # count the loaded models' weights: `held` is the CLI estimate, weights x 1.2.
        'afterUnloadGB': min(
            total,
            available
            + (resident if resident > 0 else held / 1.2 if finite(held) and held > 0 else 0)
            + gpu_cache,
        ),
        'requiredGB': required,
        'reserveGB': reserve,
        **({'provenGB': proven} if proven is not None else {}),
    }
    return capacity_constrain(budget, capacity, total, resident, gpu_cache)


def unknown_flag(token):
    """A `--name`/`-x` option BloomGauge does not parse (bare `-`/`--` never qualify)."""
    known = VALUE_FLAGS | BOOL_FLAGS | {'--model', '--foreground'}
    return (
        isinstance(token, str)
        and re.match(r'--?[A-Za-z]', token) is not None
        and token.split('=', 1)[0] not in known
    )



# After a start the network verifies the new session before it sends work (serving_trust
# daemon_verifying). Statistics wait for that clearance only this long after the start: longer
# than any verification modelled (7 min in the bug matrix). A Mac still not cleared after that
# isn't being verified but stuck; it counts as before, so its silent minutes reach the stall
# ladder, which may restart it (stall_recovery: probe at 5, restart at 8 silent minutes).
CLEARANCE_GRACE_SECONDS = 900
# BloomGauge's own test request after a switch (B15) is counted by the daemon as a served request;
# observe() leaves it out of the jobs it records for this long after it was sent.
TEST_JOB_SECONDS = 300

AGENT_READS = 3
PROVIDER_LABEL = 'io.darkbloom.provider'  # the provider's launch agent (service_loaded, the plist)
# `launchctl print-disabled` words: macOS 27 (Andrew's Mac, Oct 1) prints enabled/disabled, older
# releases true/false (true: disabled).
DISABLED_WORDS = {'disabled': True, 'true': True, 'enabled': False, 'false': False}
UNKNOWN_WORDS_LOGGED = set()  # unknown print-disabled words already logged (once each)
DISABLED_LINE = re.compile(r'^[ \t]*"([^"]*)"[ \t]*=>[ \t]*([^\s,]*)', re.M)


def launch_agent_disabled(text, label=PROVIDER_LABEL):
    """Is `label`'s launch agent disabled, from `launchctl print-disabled gui/<uid>`? True or
    False; False too when launchd has no override for it (a job is enabled by default) and for a
    word other than DISABLED_WORDS (logged once: callers treat None as "hold", which would stop
    reloads and restores on a future macOS wording, BK Guardian review); None when the text
    can't say (not text, or lines that disagree), which every caller treats as "unknown".

    Only this exact label counts: `darkbloom stop` also disables the legacy
    dev.darkbloom.provider, which stays disabled while io.darkbloom.provider runs again (Andrew's
    Mac, Oct 1), and the watchdog has its own io.darkbloom.watchdog. Before Oct 1 only `=> true`
    counted, so on macOS 27 a user's stop never read as disabled."""
    if not isinstance(text, str):
        return None
    found = set()
    for name, word in DISABLED_LINE.findall(text):
        if name != label:
            continue
        value = DISABLED_WORDS.get(word.lower())
        if value is None:
            if word not in UNKNOWN_WORDS_LOGGED:
                UNKNOWN_WORDS_LOGGED.add(word)
                log.warning('launchctl print-disabled: unknown word %r for %s; read as enabled.', word, label)
            value = False
        found.add(value)
    if not found:
        return False
    return found.pop() if len(found) == 1 else None


def read_launch_agent(path, wait=time.sleep):
    """The provider's launch agent, read as a whole.

    Darkbloom rewrites this plist in place while it starts (not atomically), so a read can
    catch it empty or half-written: plistlib then raises InvalidFileException or Expat's
    parse error. Retry briefly; a plist still unreadable after that is reported as a
    ValueError, which every caller already treats as "settings unreadable, try again"."""
    for attempt in range(AGENT_READS):
        data = path.read_bytes()
        try:
            return plistlib.loads(data)
        except (plistlib.InvalidFileException, ExpatError, ValueError) as error:
            if attempt == AGENT_READS - 1:
                raise ValueError(
                    'The provider launch settings are being rewritten. Try again in a moment.'
                ) from error
            wait(0.25)

def launch_options(plist, allow_auto=False, allow_many=False):
    """Retain the user's endpoint, idle policy, config and coordinator. No shell.

    `allow_many`: three or more --model flags (the start picker's picks) read as no selection
    (None) instead of an error, for the model controls that replace them with one model.

    Flags BloomGauge does not know (a newer Darkbloom's) are kept verbatim and in order, so a
    restart passes them on unchanged. `--flag=value` is one token. A bare unknown `--flag`
    takes the next token as its value unless that token looks like a flag (starts with `-`
    followed by a letter, or `--`): `--x 5`, `--x -5` and `--x auto` keep their value, while
    `--x --local-endpoint` is a switch. Either way the tokens keep their order. A known flag
    written as `--flag=value`, a bare `-`/`--` or a stray word is refused."""
    args = plist.get('ProgramArguments', [])
    if not isinstance(args, list) or not args:
        raise ValueError('No installed Darkbloom service was found.')
    selected = []
    options = []
    i = 1
    while i < len(args):
        flag = args[i]
        if flag in ('--foreground', 'start'):
            i += 1
            continue
        if flag == '--model':
            if i + 1 >= len(args):
                raise ValueError('The provider model selection could not be read.')
            selected.append(args[i + 1])
            i += 2
            continue
        if flag in VALUE_FLAGS:
            if i + 1 >= len(args):
                raise ValueError('The provider settings could not be read.')
            options.extend(args[i : i + 2])
            i += 2
            continue
        if flag in BOOL_FLAGS:
            options.append(flag)
            i += 1
            continue
        if unknown_flag(flag):
            value = args[i + 1] if i + 1 < len(args) and '=' not in flag else None
            takes = isinstance(value, str) and not (
                value.startswith('--') or re.match(r'-[A-Za-z]', value)
            )
            options.extend(args[i : i + 2] if takes else [flag])
            i += 2 if takes else 1
            continue
        raise ValueError('This provider uses settings that automatic switching does not support.')
    key = selection_key(selected)
    many = allow_many and len(selected) >= 3 and len(set(selected)) == len(selected)
    if not key and not (allow_auto and not selected) and not many:
        raise ValueError(
            'Select one or two distinct serving models in Darkbloom before enabling experiments.'
        )
    return key, options


_HOST = ''


def mac_host():
    """sha256 of this Mac's hardware UUID (IOPlatformUUID), '' when unavailable. Tells a device
    key Darkbloom minted on this Mac from one used on another Mac whose data was restored here."""
    global _HOST
    if _HOST:
        return _HOST
    try:
        out = subprocess.run(
            ['/usr/sbin/ioreg', '-rd1', '-c', 'IOPlatformExpertDevice'],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ''
    found = re.search(r'"IOPlatformUUID" = "([0-9A-Fa-f-]{36})"', out or '')
    if found:
        _HOST = hashlib.sha256(('bloom-mac-host:' + found.group(1).upper()).encode()).hexdigest()
    return _HOST


def shown(o, selection):
    """A selection in user text (switch events, status): display names, never raw ids (beta 56
    glossary; manager.display_names with the catalog), "a + b" for a pair."""
    catalog = getattr(o, 'catalog', None)
    return manager.display_names(selection_label(selection), [selection], catalog)


# Beta 59: Manual · Manager · Autopilot; a pin becomes Manual once (Optimizer.pin_to_manual).
MODES_REVISION = 1
# Removing the home model (Andrew, Oct 29: the A/B trial ended, the Manager runs Recommended every
# day): once per Mac, the Manager follows Recommended, Standard reads as Off and the removed lanes'
# saved state goes (Optimizer.recommend_by_default).
HOME_REVISION = 1
RETIRED_MANAGER_KEYS = (
    'homeNotice',
    'homeNoticeLast',
    'arming',
    'starvedBar',
    'starvedHold',
    'starvedPaused',
)


def runs_manual_set(settings, raw, queued=False):
    """Beta 59: Manual, and Darkbloom runs exactly the Manual set you started (settings
    ['manualSet'], manual_selection.run_set). run_set leaves expectedModel None (a set of 3+ has no
    selection key, and read_options can't name it), so the tick would otherwise read the set as a
    change made outside the dashboard and pause every tick (live test on Andrew's Mac, Oct 9)."""
    s = settings.get('manualSet') if isinstance(settings, dict) else None
    models = s.get('models') if isinstance(s, dict) else None
    advertised = raw.get('advertised_models') if isinstance(raw, dict) else None
    return (
        settings.get('mode') == 'observe'
        # A pick you queued (a single model, or the Manager) runs through the rest of the tick
        # (live on Andrew's Mac, Oct 10 and 11: a queued switch waited forever). queued=True:
        # the set is running whether or not a pick is queued.
        and (queued or not settings.get('requestedModel'))
        and (queued or not settings.get('pending'))
        and isinstance(models, list)
        and len(models) >= 2
        and all(isinstance(m, str) and m for m in models)
        and isinstance(advertised, list)
        and sorted(models) == sorted(m for m in advertised if isinstance(m, str))
    )
# Beta 57: model switching on network evidence is turned off once (POLICY_REVISION 4); tests of a
# Mac whose owner keeps it on set this False.
SWITCHING_OFF_ONCE = True
# Shown once on a Mac that had it on when 1.63 retired the switch.
EVIDENCE_RETIRED_NOTICE = (
    '“Switch on strong network evidence” is retired and is now off. Standard moves the Mac when '
    'another model clearly pays more; choose Off in the rules to stop that.'
)
# Shown once when the update turns it off.
SWITCHING_OFF_NOTICE = (
    'Darkbloom’s offer: with Autopilot, at least 110% of your average daily paid work until '
    'Nov 7, on days with macOS 27, 90% uptime and 2+ models downloaded. So BloomGauge’s model '
    'switching is off by default; the Manager keeps your model running. Join Autopilot or turn '
    'switching back on in Control → Now: either works, any time.'
)

class Optimizer:
    def __init__(self, history, network, home, stop, runner=None):
        self.h = history
        self.launched_at = time.time()  # B15's startup case (stall_control.switch_probe_due)
        self.store = OptimizerStore(history)
        self.store.names = self.event_names  # display names in every stored event (beta 57)
        self.manager_usage = ManagerUsage(self.store.h)  # minutes per way of running (Nov 2)
        self.host = None  # mac_host(), read once when first needed
        self.key_history = {}  # the last device key the history moved to (follow_device_key)
        self.key_waiting = None  # (account, device) verified during a switch, not moved yet
        self.network = network
        self.home = pathlib.Path(home)
        self.stop = stop
        self.demand_auto = DemandOptimizer(history, self.store)
        self.switch_alerts = SwitchAlerts(history)
        self.decisions = DecisionJournal(history)
        self.last_demand_decision = None
        self.lock = threading.RLock()
        self.command_lock = threading.Lock()
        # The restart budget's decision each thread recorded for the command it sends next
        # (guardian_check, taken by admitted()): taken back if Darkbloom refuses that command.
        self.admitted_here = threading.local()
        self.force_answers = {}  # request ID -> the answer to a Force restart (force_restart)
        # The automatic Force restart (auto_force_tick): {'since', 'at'} while one is on its way for
        # the request in flight, and when the last went (once per request, and 30 minutes apart).
        self.auto_force = None
        self.auto_force_sent = 0
        self.auto_force_sent_for = None
        self.runner = runner or subprocess.run
        self.binary = self.home / '.darkbloom/bin/darkbloom'
        self.plist_path = self.home / 'Library/LaunchAgents/io.darkbloom.provider.plist'
        self.state = history.cache('optimizer-settings') or {
            'mode': 'observe',
            'models': [],
            'startedAt': None,
            'lastSwitchAt': 0,
            'originalModel': None,
            'expectedModel': None,
        }
        if (self.state.get('requestedKind') or '').startswith('manual') or (
            self.state.get('pending', {}).get('kind') or ''
        ).startswith('manual'):
            self.state['manualResult'] = {
                **self.state.get('manualResult', {}),
                'status': 'interrupted',
                'detail': 'BloomGauge closed before the manual switch finished. Check the currently serving model before trying again.',
            }
        self.state['requestedModel'] = None
        self.state['requestedKind'] = None
        self.state['requestId'] = None
        # A restart cannot turn an old confirmation into a fresh opportunity.
        self.state.pop('demandProposal', None)
        # A policy saved by another build (an app update or downgrade) is repaired, not a reason
        # to turn the manager off. Only an unreadable one turns automatic control off.
        was_on = self.state.get('mode', 'observe') != 'observe'
        notice = off_reason = None
        switched_off = False
        legacy = legacy_strategy(
            self.state.get('demandPolicy'), self.state.get('demandPolicyRevision', 0)
        )
        prior = self.state.get('demandPolicyRevision', 0)
        try:
            rules, repaired = repaired_policy(
                self.state.get('demandPolicy'), self.state.get('demandPolicyRevision', 0)
            )
        except ValueError:
            rules, repaired = demand_policy(), None
            off_reason = 'BloomGauge could not read its saved Manager settings when it reopened, so automatic control is off. Your model keeps serving; review the plan and turn it on again.'
        if (
            SWITCHING_OFF_ONCE
            and isinstance(prior, (int, float))
            and prior < 4
            and rules.get('managerExcursions') == 1
        ):
            # Beta 57 (Andrew, Oct 8: Darkbloom's Autopilot earnings floor): model switching on
            # network evidence is off by default, once; the Manager keeps your model running.
            rules = {**rules, 'managerExcursions': 0}
            switched_off = was_on
        # 1.63 (Andrew, Oct 21: "retire the network evidence switch"): the switch is gone from the
        # page and no Mac keeps it on; Standard (switch_rules) is how the Manager leaves home. The
        # evidence lane's code is dormant until it is deleted. Said once, to a Mac that had it on.
        evidence_retired = rules.get('managerExcursions') == 1
        if evidence_retired:
            rules = {**rules, 'managerExcursions': 0}
        self.state['demandPolicy'] = rules
        if repaired and was_on:
            notice = 'Some saved Manager settings no longer fit this version of BloomGauge and were moved to the nearest allowed values. Automatic control stays on.'
        if legacy and was_on and not off_reason:
            # Demand following (trials, learning, the gpt-oss fallback) is gone (beta 58).
            notice = (
                'BloomGauge now runs the Manager; the older demand-following strategy was removed.'
                + (
                    ' Some saved settings were moved to the nearest allowed values.'
                    if repaired
                    else ''
                )
                + ' Automatic control stays on.'
            )
        if off_reason and was_on:
            bloom_events.hint('startup')
            self.state['mode'] = 'observe'
        self.state['demandPolicyRevision'] = POLICY_REVISION
        # Seven-day tests, historical optimization, pair tests and the learning boost are gone
        # (beta 58): a run saved by an older build goes to the Manager.
        for key in ('comboPlan', 'endsAt', 'blockHours', 'dataGathering'):
            self.state.pop(key, None)
        if self.state.get('mode') in ('week', 'optimize', 'combo'):
            bloom_events.hint('startup')
            self.state['mode'] = 'demand'
            notice = 'BloomGauge now runs automatic control with the Manager, which replaces seven-day tests, historical optimization and pair tests. Automatic control stays on.'
        if evidence_retired and was_on and not off_reason:
            notice = '%s %s' % (notice, EVIDENCE_RETIRED_NOTICE) if notice else EVIDENCE_RETIRED_NOTICE
        if switched_off and not off_reason:
            # One manager-notice for both changes when an older Mac updates (beta 57 + 58).
            notice = '%s %s' % (notice, SWITCHING_OFF_NOTICE) if notice else SWITCHING_OFF_NOTICE
        if (off_reason and was_on or notice) and self.state.get('account'):
            self.store.event(
                self.state['account'],
                self.state.get('device', ''),
                time.time(),
                'manager-notice' if notice and not off_reason else 'paused',
                self.state.get('expectedModel'),
                off_reason or notice,
            )
        self.pin_to_manual()
        self.recommend_by_default()
        # Your switch rules (beta 52) saved by another build are repaired the same way, with a
        # notice; never a reason to turn automatic control off. None saved: nothing changes.
        rules_notice = None
        if self.state.get(switch_rules.STATE_KEY) is not None:
            try:
                saved, fixed = switch_rules.repaired(self.state[switch_rules.STATE_KEY])
            except ValueError:
                saved, fixed = None, ['unreadable']
            if saved is None:
                self.state.pop(switch_rules.STATE_KEY)
                rules_notice = (
                    'BloomGauge could not read your saved switch rules when it reopened, so the '
                    'Manager runs alone. Set them again in Control → Manager Switching Rules.'
                )
            else:
                self.state[switch_rules.STATE_KEY] = saved
                if fixed:
                    rules_notice = (
                        'Some of your switch rules no longer fit this version of BloomGauge and '
                        'were moved to the nearest allowed values. Look them over in Control → '
                        'Manager Switching Rules.'
                    )
        if rules_notice and self.state.get('account'):
            self.store.event(
                self.state['account'],
                self.state.get('device', ''),
                time.time(),
                'manager-notice',
                self.state.get('expectedModel'),
                rules_notice,
            )
        self.status = 'observing'
        self.detail = (
            off_reason
            if off_reason and was_on
            else 'Recording network demand and this Mac’s model performance.'
        )
        interrupted = self.state.pop('pending', None)
        if (interrupted or {}).get('kind') == 'model-slots':
            # Models held at once (model_slots.py) only restarts Darkbloom with the same models:
            # nothing to recover, so its marker is simply dropped (BK Guardian, Oct 2).
            interrupted = None
        if interrupted and manager.active(self.state):
            # Automatic control stays on: the manager checks what is serving and restores.
            manager.interrupted(self.state, interrupted, time.time())
            self.detail = 'BloomGauge closed during a switch. Checking the provider; the manager restores the model it ran if nothing becomes ready.'
        elif interrupted:
            bloom_events.hint('startup')
            self.state['mode'] = 'observe'
            self.detail = 'The dashboard closed during a switch. Automatic switching is paused; check the provider status.'
        if self.state.get('providerResult', {}).get('status') == 'working':
            self.state['providerResult'].update(
                status='interrupted',
                detail='BloomGauge closed before this provider command was verified. Refresh the model controls before retrying; no command is automatically replayed.',
            )
        if self.state.get('selectionRequest') and self.state.get('manualResult', {}).get(
            'status'
        ) in ('working', 'interrupted'):
            self.state['manualResult'].update(
                status='failed',
                detail='BloomGauge reopened before the selected start was verified. Refresh its status; no command was replayed.',
            )
        result = self.state.get('manualResult') or {}
        resume = (self.state.get('manager') or {}).get('resume') or {}
        trial = resume.get('trial') if isinstance(resume.get('trial'), dict) else None
        if (
            trial is not None
            and resume.get('id')
            and (
                (interrupted or {}).get('requestId') == resume['id']
                or (result.get('id') == resume['id'] and result.get('status') in ('interrupted', 'failed'))
            )
        ):
            # BloomGauge closed during your trial's switch (BK Guardian, Oct 2): if the switch
            # finished meanwhile and the trial's model is serving, the trial goes on; else it
            # didn't start ('interrupted', never "failed to load") and automatic control goes on.
            landed = self.trial_landed(resume.get('model'))
            manager.resume_manual(
                self.state,
                resume['id'],
                resume.get('model'),
                'completed' if landed else 'interrupted',
                None
                if landed
                else 'BloomGauge closed while the trial’s switch ran, so the trial didn’t start.',
            )
            # The trial's own switch is settled either way: nothing of it is replayed.
            self.state.update(
                requestedModel=None,
                requestedKind=None,
                requestId=None,
                requestedAt=None,
                requestedSession=None,
                requestedLaunchSignature=None,
            )
            if landed:
                self.state['expectedModel'] = resume.get('model')
                self.state['manualResult'] = {
                    **result,
                    'status': 'completed',
                    'detail': 'The switch finished while BloomGauge was closed; the trial goes on.',
                }
            self.detail = (
                'BloomGauge closed during your trial’s switch. It finished, so the trial goes on.'
                if landed
                else 'BloomGauge closed during your trial’s switch, so the trial didn’t start. '
                'Automatic control continues.'
            )
        elif result.get('status') in ('interrupted', 'failed') and manager.resume_manual(
            self.state, result.get('id'), result.get('model'), result['status']
        ):
            self.detail = (
                'BloomGauge closed during your model pick. It is kept as your pick; '
                'automatic control continues.'
            )
        self.live = None
        self.raw = {}
        self.previous = None
        self.idle_since = None
        self.drained_since = None
        self.local = []
        self.list_all = None  # does this CLI accept `models list --all` (0.9.10+)?
        self.catalog = []
        self.discovery_at = 0
        self.discovery_error = None
        self.identity_at = 0
        self.identity_ok = False
        self.identity_session = None
        self.identity_provider = None
        self.reporting_roster = ReportingIdentity()
        self.reporting_scope_seen = None
        self.reporting_recheck_requested = False
        self.reporting_recheck_after = 0
        self.device_identity_ok = False
        self.identity_device = None  # device_id of the daemon state the roster matched
        self.identity_hardware = False
        self.eligible_models = []
        self.proof_lock = threading.Lock()
        self.proof_minutes = {}  # (device, model) -> (checkedAt, served_minutes), ~10 min
        self.runtime_proofs = None  # RUNTIME_PROOFS_KEY, read on first use
        self.fit_device = None  # the device whose fit proofs (fit_proof) are loaded
        self.display_lock = threading.Lock()  # display_decision: one computation at a time
        self.display_cache = None
        fit_proof.load({}, None)  # none until that device's are read (observe -> note_fit)
        self.proof_seen = {}  # model -> last runtimeProof, logged when it changes
        self.identity_detail = 'Waiting for a fresh match between this Mac and the provider roster.'
        self.next_discovery = 0
        self.next_identity = 0
        self.capacity_at = 0
        self.worker = None
        self.proposal = None
        self.next_switch = None
        self.warmup = {}
        self.warmup_worker = None
        # 59: the last warm-up's start (session, every selected model warm then?), its one
        # re-check once all are warm, and the page's Re-check (at most once a minute).
        self.warmup_launch = None
        self.warmup_rechecked = None
        self.manual_recheck_at = 0
        # 1.61: the switch readout (switch_readout.py): the record of the switch that runs, kept
        # next to the history so a restart in the middle of a switch keeps the card.
        self.readout = self.make_readout(history)
        self.update_guard = UpdateGuard(self)
        self.provider_control = ProviderControl(self)
        self.manual_selection = ManualSelection(self)
        self.state.setdefault('account', '')
        self.state.setdefault('device', '')
        if self.demand_auto.interrupt_pending(
            self.state['account'], self.state['device'], time.time()
        ) and not manager.active(self.state):
            bloom_events.hint('startup')
            self.state['mode'] = 'observe'
            self.detail = 'BloomGauge reopened during an automatic attempt. Its result is unverified; switching is paused and its downtime allowance is retained.'
        self.save()
        self.automatic_control = OptimizerControl(self)
        self.stall = StallControl(self)
        # B15's own test request in this provider session, which the daemon counts as served:
        # {'session': (started_at, pid), 'count', 'until'} (expect_test_job, observe).
        self.test_jobs = {}
        self.network_evidence = None  # collector.NetworkEvidence: public data for excursions
        # R3: this Mac's out-of-sample factor for every model but home (excursions, curves).
        self.pay_calibration = PayCalibration(self.store)
        self.network_health = None  # collector.NetworkHealth: Darkbloom-wide outages
        self.serving_health = None  # collector.ServingHealth: OpenRouter's status per model
        self.guardian_budget = None  # collector: guardian_budget.RestartBudget when bundled
        # A Darkbloom two-Mac pair on this Mac (darkbloom_pair): while it holds, every automatic
        # model command and restart waits (_tick, guardian_budget.gate 'paired').
        self.darkbloom_pair = darkbloom_pair.PairWatch(self.home, self.binary)
        self.ceiling_check = None  # collector: ceiling_check.CeilingCheck (log-only, 1.63)
        # collector: () -> (Darkbloom's /v1/pricing, this Mac's network view) for expected_pay,
        # which the Manager's Recommended row reads (recommend.py)
        self.expected_pay_inputs = None
        # collector: guardian_release_guard.ReleaseGuard when bundled (this Mac's /v1/stats row for
        # the serving-verification restart: StallControl.verify_check, Guardian.verify)
        self.release_guard = None
        self.outage_logged = {}  # (account, device) -> outage last written to the activity log
        self.manager = ManagerControl(self)
        self.live_projection = OptimizerLive(self)
        self.guardian = None
        if Guardian is not None:
            try:
                self.guardian = Guardian(self)
            except Exception:
                log.exception('Keep this Mac earning is unavailable')
        self.keep_loaded = None
        if KeepLoaded is not None:
            try:
                self.keep_loaded = KeepLoaded(self)
            except Exception:
                log.exception('Keep my model loaded is unavailable')
        self.pause_on_battery = None
        if PauseOnBattery is not None:
            try:
                self.pause_on_battery = PauseOnBattery(self)
            except Exception:
                log.exception('Pause on battery is unavailable')

    def save(self):
        self.h.cache('optimizer-settings', self.state)

    def keep_loaded_first_start(self):
        """BloomGauge's first-run screen, right before Darkbloom's first `darkbloom start`:
        Guardian's "Keep my model loaded" (on by default for a new install) writes Darkbloom's
        idle policy now, so that start reads it (guardian_idle.KeepLoaded.first_start). Its
        view, or None without Guardian (the public build) or when it fails."""
        keep = getattr(self, 'keep_loaded', None)
        if keep is None:
            return None
        try:
            return keep.first_start()
        except Exception:
            log.exception('Keep my model loaded: writing before the first start failed')
            return None

    def mac_host(self, now=None):
        """mac_host(), kept once read; after a failed read, tried again every 10 minutes."""
        now = time.time() if now is None else now
        if not getattr(self, 'host', None) and now >= getattr(self, 'host_retry_at', 0):
            self.host = mac_host()
            self.host_retry_at = now + 600
        return self.host or ''

    def follow_device_key(self, account, device, now):
        """The roster verified `device` on this Mac: keep one history (OptimizerStore.
        follow_key). While a switch runs, only record the key: the switch still writes its
        result and events under the key it started with, so the move waits for it
        (follow_waiting_key, before the next tick adopts the key). Call without self.lock;
        errors are logged, never raised."""
        with self.lock:
            busy = bool(self.state.get('pending')) or bool(self.worker and self.worker.is_alive())
            self.key_waiting = (account, device) if busy else None
        try:
            moved = self.store.follow_key(account, device, self.mac_host(now), now, merge=not busy)
        except Exception:
            log.exception('Moving history to the new device key failed')
            return
        if moved:
            log.info('New device key: moved history rows %s', moved)
            with self.lock:
                self.key_history = {'device': device, 'at': now}

    def follow_waiting_key(self, now):
        """A key verified during a switch: move the history once the switch is done."""
        with self.lock:
            waiting = self.key_waiting
            if not waiting or self.state.get('pending') or (self.worker and self.worker.is_alive()):
                return
            self.key_waiting = None
            if waiting[1] != self.identity_device:
                return  # Darkbloom moved on to another key; its own verification moves the history
        self.follow_device_key(*waiting, now)

    def start(self):
        with self.lock:
            if getattr(self, '_started', False) or self.stop.is_set():
                return
            self._started = True
            self.refresh_worker = threading.Thread(target=self.refresh_loop, daemon=True)
            self.control_worker = threading.Thread(target=self.loop, daemon=True)
            self.automatic_worker = threading.Thread(target=self.automatic_control.run, daemon=True)
            self.refresh_worker.start()
            self.control_worker.start()
            self.automatic_worker.start()
            pause = getattr(self, 'pause_on_battery', None)
            if pause is not None:
                threading.Thread(target=pause.run, daemon=True).start()

    def read_state(self):
        d = json.loads((self.home / '.darkbloom/daemon-state.json').read_text())
        if not isinstance(d, dict):
            raise ValueError('Provider status is unavailable.')
        return d

    def read_agent(self):
        return read_launch_agent(self.plist_path, lambda seconds: self.stop.wait(seconds))

    def event_names(self):
        """(model ids, catalog) for OptimizerStore.event's display names: Darkbloom's catalog,
        the Manager's home and the expected model. Lock-free reads (events are written with
        and without self.lock held)."""
        catalog = list(getattr(self, 'catalog', None) or [])
        state = getattr(self, 'state', None) or {}
        home = ((state.get('manager') or {}).get('home') or {}).get('model')
        ids = {r.get('id') for r in catalog if isinstance(r, dict)}
        return {m for m in ids | {home, state.get('expectedModel')} if isinstance(m, str)}, catalog

    def make_readout(self, history):
        """The switch readout with its file next to the history (none for a history in memory, as
        in tests). A file that cannot be used is no reason for BloomGauge not to start."""
        path = None
        try:
            with history.lock:
                files = history.db.execute('PRAGMA database_list').fetchall()
            main = next((r[2] for r in files if r[1] == 'main' and r[2]), None)
            path = pathlib.Path(main).parent / switch_readout.FILE if main else None
        except Exception:
            log.debug('The switch readout has no place for its file', exc_info=True)
        try:
            return switch_readout.SwitchReadout(
                path, names=self.readout_name, last_ready=self.readout_last_ready
            )
        except Exception:
            log.exception('The switch readout could not start from its file')
            return switch_readout.SwitchReadout(
                names=self.readout_name, last_ready=self.readout_last_ready
            )

    def readout_name(self, model):
        """A model's display name in the switch readout (the app's one name for it)."""
        return switch_readout.default_names(model, getattr(self, 'catalog', None))

    def readout_last_ready(self):
        """When this Mac last counted a ready minute (the Manager's record of it), else None."""
        return self.manager.last_ready(self.state) or None

    # The recorder's calls (switch_readout.SwitchReadout.note) from Optimizer.switch, verify_started
    # and perform_prewarm. Plain values in; none of them can raise, take a lock that is held across
    # a provider command, or change what the switch does.

    def readout_note(self, step, **facts):
        try:
            self.readout.note(step, **facts)
        except Exception:
            log.debug('The switch readout could not note %s', step, exc_info=True)

    def readout_start(self, request_kind, request_id, previous, target, pending, picked):
        try:
            now = time.time()
            with self.lock:
                by = switching_by(pending or {'kind': request_kind}, self.state)
                estimate = manager.typical_load(self.state, target, now)
            self.readout.start(
                request_kind,
                request_id,
                previous,
                target,
                by,
                estimate,
                demand=pending.get('demandKind'),
                trigger=pending.get('stallTrigger'),
                picked=picked,
                at=now,
            )
        except Exception:
            log.debug('The switch readout could not note the start', exc_info=True)

    def readout_purged(self, ran, cleaned):
        """The file-cache step is over: cleared (`cleaned`), skipped for purge_skip's reason, or
        nothing to clear it for (`ran` False: the same model restarts)."""
        try:
            if cleaned:
                self.readout_note('purge-done')
            else:
                self.readout_note(
                    'purge-held',
                    why=getattr(self, 'purge_skip', None) if ran else '',
                    needed=bool(ran),
                )
        except Exception:
            log.debug('The switch readout could not note the cleanup', exc_info=True)

    def readout_reading(self, d, previous_session, target):
        """One reading of Darkbloom while verify_started waits for the new session to serve."""
        try:
            if not self.readout.running():
                return
            now = time.time()
            fresh = -5 < now - d.get('written_at', 0) < 15
            same = getattr(self, 'verifying_same_session', False)
            if not (
                fresh
                and (same or d.get('started_at') != previous_session)
                and same_selection(d, target)
            ):
                return
            trust = d.get('trust') if isinstance(d.get('trust'), dict) else {}
            warm = d.get('warm_models') if isinstance(d.get('warm_models'), list) else []
            gpu = (d.get('capacity') or {}).get('gpu_memory_active_gb')
            self.readout_note(
                'reading',
                fresh=True,
                new=True,
                trust=trust.get('status'),
                listed=bool(self.readiness_args(d, now)[0]),
                warm=bool(members(target)) and all(m in warm for m in members(target)),
                gpu=gpu if finite(gpu) else None,
            )
        except Exception:
            log.debug('The switch readout could not note a reading', exc_info=True)

    def readout_failed(self, stage, code, why, target, restore=None):
        """The switch failed at `stage` ('preflight', 'start' or 'verify') with `code`."""
        try:
            if not self.readout.running():
                return
            figures = None
            if code == 'model-load-error':
                found = switch_readout.load_failure(self.read_state(), target)
                figures = found[2] if found else None
            self.readout_note(
                'failed', stage=stage, code=code, why=why, restore=restore, figures=figures
            )
        except Exception:
            log.debug('The switch readout could not note a failure', exc_info=True)

    def readout_restore(self, previous):
        """The command that restores `previous` after the failed switch is about to be sent."""
        try:
            with self.lock:
                estimate = manager.typical_load(self.state, previous, time.time())
            self.readout_note('restore-start', to_model=previous, estimate=estimate)
        except Exception:
            log.debug('The switch readout could not note the restore', exc_info=True)

    @staticmethod
    def readout_error(error):
        """(code, text) of an error for the card. Its text only when the error was written for
        people (a refusal, a change, a failed warm-up): that of any other error may name files or
        commands, and the card goes to the phone."""
        code = getattr(error, 'code', '')
        written = isinstance(error, (ExternalChange, DemandDeferred, WarmupError))
        return (code if isinstance(code, str) else ''), (str(error) if written else '')

    def readout_restored(self, recovered):
        """The restore after a failed switch has been verified, or has not."""
        try:
            if recovered:
                self.readout_note('verified')
                return
            code, why = self.readout_error(getattr(self, 'verification_failure', None))
            self.readout_failed('verify', code, why, None)
        except Exception:
            log.debug('The switch readout could not note the restore result', exc_info=True)

    def readout_restore_over(self, error=None):
        """The way back after a failed switch was not taken, or stopped (`error`: why)."""
        try:
            code, why = self.readout_error(error)
            self.readout_note('restore-skipped', code=code, why=why)
        except Exception:
            log.debug('The switch readout could not note the missing restore', exc_info=True)

    def readout_next_try(self, request_kind, end):
        """A Manager move was deferred: its retry (manager.switch_deferred) is the next try."""
        try:
            retry = (self.state.get('manager') or {}).get('retryAt')
            if request_kind == 'demand' and finite(retry) and retry > end:
                self.readout_note('next-try', when=retry)
        except Exception:
            log.debug('The switch readout could not note the next try', exc_info=True)

    def read_options(self, plist_only=False):
        plist = self.read_agent()
        # The start picker's 3+ --model flags stay in the launch agent after `darkbloom
        # switch` or a provider.toml edit and restart; enabled_models below decides then.
        model, args = launch_options(plist, allow_auto=True, allow_many=True)
        if pathlib.Path(plist['ProgramArguments'][0]).resolve() != self.binary.resolve():
            raise ValueError(
                'The installed provider executable has changed. Reopen the dashboard before enabling switching.'
            )
        pinned = None if plist_only else manager.toml_selection(self.home, args)
        if pinned and pinned != model:
            # Darkbloom 0.9.10 follows provider.toml enabled_models, not the launch agent's
            # --model. Use it when the running daemon agrees; otherwise keep the plist.
            try:
                if same_selection(self.read_state(), pinned):
                    model = pinned
            except (OSError, ValueError):
                pass
        if not model and '--model' in plist['ProgramArguments']:
            raise ValueError(
                'Select one or two distinct serving models in Darkbloom before enabling experiments.'
            )
        if not model:
            # New Darkbloom releases can save an auto-select launch. Use the
            # actual advertised selection, still checked against the live session
            # before commands. Never guess a selection from the downloaded list.
            model = selection_key(self.read_state().get('advertised_models'))
            if not model:
                raise ValueError(
                    'Wait for Darkbloom to select a serving model, then refresh the model controls.'
                )
        return model, args, plist.get('EnvironmentVariables', {})

    def launch_settings(self):
        """read_options, except that the start picker's 3+ --model flags (a Manual set of 3+,
        manual_selection.run_set) read as no selection (None) instead of an error: for a start
        that replaces them (the Manager taking over, manager.ManagerControl.take_over)."""
        try:
            return self.read_options()
        except ValueError:
            plist = self.read_agent()
            model, args = launch_options(plist, allow_auto=True, allow_many=True)
            if pathlib.Path(plist['ProgramArguments'][0]).resolve() != self.binary.resolve():
                raise
            return model, args, plist.get('EnvironmentVariables', {})

    def observe(self, account, raw, snapshot):
        now = snapshot['at']
        device = device_id(raw)
        written = raw.get('written_at')
        models = raw.get('advertised_models', [])
        model = selection_key(models)
        stats = raw.get('stats', {})
        current = {
            'at': written,
            'account': account,
            'device': device,
            'model': model,
            'session': (raw.get('started_at'), raw.get('pid')),
            'jobs': stats.get('requests_served'),
            'tokens': stats.get('tokens_generated'),
            'active': raw.get('inference_active', True),
        }
        with self.lock:
            tracking = self.tracking(raw, now)
            # Only a both-loaded pair's time: a 'partial' pair (one model loaded, 59) stays out
            # of opt_ready_minutes, the pair's own baseline; the live pace reads it elsewhere.
            current['ready'] = tracking['counting']
            current['verifiedAt'] = tracking.get('verifiedAt')
            published = snapshot['provider'].get('tracking')
            if published is not None:
                current['ready'] = bool(
                    current['ready']
                    and published.get('counting')
                    and published.get('verifiedAt') == current['verifiedAt']
                )
            self.live = {**snapshot, 'account': account, 'device': device}
            self.raw = raw
            self.note_fit(device, model, current['ready'], snapshot, now)
            # Whose drain closed admission, judged as it is first seen (a command of BloomGauge's
            # own in flight included): only BloomGauge's own is repaired (Review A1).
            self.manager.note_drain(raw, now, self.state)
            recovery = self.state.get('cacheRecovery') or {}
            if (
                recovery.get('status') == 'cleared'
                and recovery.get('session') == session_key(raw)
                and raw.get('warm_models')
                and finite(written)
                and written > recovery.get('at', 0)
            ):
                # The cleanup let the model load. Darkbloom's next idle unload in this session
                # leaves its weights in file cache again, so it may clean up once more (Sep 28).
                recovery.update(status='loaded', detail='macOS file cache cleared; the model loaded.')
                self.save()
            previous = self.previous
            self.previous = current
            pending = bool(self.state.get('pending'))
            good = (
                snapshot['provider']['online']
                and model
                and account
                and device
                and finite(current['at'])
                and activity_counters(raw) is not None
                and isinstance(current['active'], bool)
            )
            attributable = (
                self.identity_ok
                and now - self.identity_at < 180
                and self.identity_session == current['session']
            )
            command = self.state.get('pending') or {}
            # A queued automatic preflight may read its immediately preceding
            # evidence, but cannot extend the clock while collection is paused.
            if not (command.get('kind') == 'demand' and not command.get('autoRunId')):
                self.demand_auto.local.observe(
                    account,
                    device,
                    raw,
                    now,
                    bool(good and attributable and current['ready'] and not pending),
                    current.get('verifiedAt'),
                )
            if not good or pending or self.warmup.get('status') == 'warming':
                self.idle_since = None
                return
            if previous and current['at'] == previous['at']:
                return
            compatible = (
                previous
                and all(
                    previous[k] == current[k] for k in ('account', 'device', 'model', 'session')
                )
                and all(finite(previous[k]) for k in ('at', 'jobs', 'tokens'))
                and 0 < current['at'] - previous['at'] <= CONTINUITY_SECONDS
            )
            jobs = current['jobs'] - previous['jobs'] if compatible else -1
            tokens = current['tokens'] - previous['tokens'] if compatible else -1
            if not compatible or jobs < 0 or tokens < 0:
                self.idle_since = None
                return
            own = self.test_jobs
            if (
                jobs > 0
                and own.get('count')
                and own.get('session') == current['session']
                and now <= own.get('until', 0)
            ):
                # BloomGauge's own test request is not network work: the stall ladder, the
                # restart budget's paid work and the spike lane's idle rule read these jobs.
                used = min(jobs, own['count'])
                jobs -= used
                own['count'] -= used
            if current['active'] or jobs or tokens:
                self.idle_since = None
            elif self.idle_since is None:
                self.idle_since = now
            attributable = (
                self.identity_ok
                and now - self.identity_at < 180
                and self.identity_session == current['session']
            )
        if (
            attributable
            and current['ready']
            and previous.get('ready')
            and current['verifiedAt'] == previous.get('verifiedAt')
            and not self.held_by_pause()
        ):
            self.store.sample(
                account,
                device,
                previous['at'],
                current['at'],
                model,
                jobs,
                tokens,
                current['active'],
                True,
            )

    def readiness_args(self, raw, now, cleared=True):
        """What readiness() takes besides the readings: (this Mac and provider session matched the
        roster, a switch is pending, whether the network lets the session serve, the warm-up
        record). One place for tracking() and the switch readout, so both read the same."""
        with self.lock:
            verified = (
                self.identity_ok
                and now - self.identity_at < 180
                and self.identity_session == (raw.get('started_at'), raw.get('pid'))
            )
            started = raw.get('started_at')
            clearing = bool(
                cleared
                and finite(started)
                and 0 <= now - started < CLEARANCE_GRACE_SECONDS
                and not daemon_authorized(raw)
                and not (verified and self.identity_hardware)
            )
            return (
                verified,
                bool(self.state.get('pending')),
                False if clearing else None,
                self.warmup,
            )

    def tracking(self, raw, now, cleared=True):
        """Statistics and the status line: a new session counts once the network lets it
        serve (the daemon's trust, or this session's roster row; serving_trust), for at most
        CLEARANCE_GRACE_SECONDS after the start. `cleared=False` skips that wait, for control
        (resume, On, demand following, the stall ladder), which keeps today's rule."""
        with self.lock:
            verified, pending, authorized, warmup = self.readiness_args(raw, now, cleared)
            return readiness(raw, warmup, now, verified, pending, authorized=authorized)

    def switch_readout_view(self, raw, now, model=None):
        """`switchReadout` of the model controls (switch_readout.SwitchReadout.view): the switch
        that is running or just ended, else the answer to "is a model ready?" from the readings
        tracking() uses. `raw`: a copy of the daemon-state. None when there is no card, and on
        any error: the page then shows nothing from the readout."""
        try:
            with self.lock:
                verified, pending, authorized, warmup = self.readiness_args(raw, now)
                proof = copy.deepcopy(warmup)
            return self.readout.view(
                {
                    'raw': raw,
                    'proof': proof,
                    'verified': verified,
                    'pending': pending,
                    'authorized': authorized,
                    'model': model,
                },
                now,
            )
        except Exception:
            log.debug('The switch readout could not be built', exc_info=True)
            return None

    def invalidate_reporting_identity(self):
        with self.lock:
            self.reporting_roster.revoke()
            self.reporting_scope_seen = None
            self.reporting_recheck_requested = False

    def reporting_identity(self, raw, now, account=None):
        """Exact read-only mapping; never used to admit a model command."""
        account = self.h.cache('account') if account is None else account
        with self.lock:
            if self.state.get('pending') or self.warmup.get('status') == 'warming':
                self.invalidate_reporting_identity()
                return None
            provider = self.reporting_roster.match(account, raw, now)
            scope = reporting_scope(account, raw, now)
            if scope is None:
                self.reporting_recheck_requested = False
            elif scope != self.reporting_scope_seen and provider is None:
                # A real stale/offline/process/model-set gap revoked the old proof.
                # Ask the existing background loop to revalidate the new scope;
                # never reuse that proof or perform network work on collection.
                self.reporting_recheck_requested = True
            self.reporting_scope_seen = scope
            return provider

    def combo_config_error(self, voluntary=True):
        try:
            _, options, environment = self.read_options()
            return combination_config_error(self.home, options, environment, voluntary=voluntary)
        except (OSError, ValueError, TypeError):
            return 'Provider settings must be readable before pair testing.'

    def config_reserve(self):
        """provider.toml memory_reserve_gb for load budgets (Darkbloom's default if unreadable)."""
        try:
            return configured_reserve_gb(self.home, self.read_options(plist_only=True)[1])
        except (OSError, ValueError, KeyError, TypeError, plistlib.InvalidFileException):
            return DEFAULT_RESERVE_GB

    def credit_budget(self, target, budget, live, raw, rows, rules, now, disputed):
        """The file-cache credit on `budget` (a move to `target`), in place: reclaimableGB and why
        it is withheld, as demand_decision counts it for every row and ManagerControl.pair_rows
        for a pair, so a move the Manager decides is one dispatch admits. `disputed`: a list that
        keeps G10's answer once per decision ([] before it is asked)."""
        credit = self.purge_credit(target, live, now)
        withheld = None
        if needs_clearing(budget, credit, rules['memoryHeadroomGB']):
            # B38: it fits only after clearing macOS's file cache. Not when Darkbloom's
            # pressure after the load would pass PRESSURE_TARGET, or while Darkbloom's
            # own memory figures disagree with this estimate (G10).
            total = (live.get('hardware') or {}).get('memoryTotalGB')
            if not credit_fits(budget, credit, rules['memoryHeadroomGB'], total, target):
                withheld = 'pressure'
            else:
                if not disputed:
                    disputed.append(self.memory_disputed(raw, live, rows, now))
                withheld = 'disputed' if disputed[0] else None
            if withheld:
                budget['cacheCreditWithheld'] = withheld
                credit = 0
            else:
                budget['fitsAfterClearing'] = True
        budget['reclaimableGB'] = credit
        if not credit and not withheld:
            # Without the permission: what enabling cache cleanup could add.
            budget['cleanupCouldFreeGB'] = self.purge_credit(
                target, live, now, require_permission=False
            )
        held = self.purge_shortfall(target, now)
        if held:  # a cleanup for it didn't free enough: no credit until then
            budget['cacheShortfallAt'] = held
            budget['cacheShortfallUntil'] = held + shortfall_hold(self.state.get('purgeShortfall'))
        return budget

    def purge_credit(self, target, live, now, require_permission=True):
        """File cache that the purge before every switch may free, in GB: the one credit every
        fit check counts (cache_recovery.file_cache_credit, B38).

        Darkbloom admits a load against free + inactive pages, and the previous
        model's weight files can sit in active file cache outside them. Counted
        only with the passwordless purge permission and fresh readings; the
        switch purges, re-measures and keeps the current model if it still
        doesn't fit, after which this model gets no credit for an hour.
        """
        if self.purge_shortfall(target, now):
            return 0
        return file_cache_credit(
            (live or {}).get('hardware'),
            now,
            (lambda: self.manual_selection.permission_status().get('status') == 'ready')
            if require_permission
            else True,
        )

    def clearing_needed(self, target, raw, now):
        """B38, a demand move before its cleanup: {'headroom', 'credit', 'before'} when `target`
        fits with the move's memory headroom only after clearing macOS's file cache (the one
        credit, on readings at most CREDIT_FRESH_SECONDS old), else None. The switch then must
        clear the cache and measure again before any load (Optimizer.switch). DemandDeferred when
        Darkbloom's own memory figures disagree with the estimate (G10): nothing is cleared."""
        with self.lock:
            live = copy.deepcopy(self.live) or {}
            headroom = demand_policy(self.state.get('demandPolicy'))['memoryHeadroomGB']
        credit = self.purge_credit(target, live, now)
        before = self.selection_budget(target, live, raw) if credit else None
        if not needs_clearing(before, credit, headroom):
            return None
        if self.memory_disputed(raw, live, self.candidates({}, {}, live, {}), now):
            log.info('Switch to %s held: Darkbloom’s memory figures disagree with the estimate.', target)
            raise DemandDeferred(
                '%s fits only after clearing macOS’s file cache, and Darkbloom’s memory figures '
                'don’t agree with BloomGauge’s estimate yet; keeping the current model.'
                % selection_label(target)
            )
        return {'headroom': headroom, 'credit': credit, 'before': before}

    def clearing_short(self, budget, target, clearing):
        """Why `target` can't load on the readings measured after the cleanup (a sentence), or
        None. Every move must fit; one that needed the file-cache credit (clearing_needed) must
        fit with its headroom and keep Darkbloom's memory pressure after the load at or under
        PRESSURE_TARGET (cache_recovery.pressure_after)."""
        if not budget:
            return None
        name = selection_label(target)
        need = budget['requiredGB'] + (clearing['headroom'] if clearing else 0)
        if budget['afterUnloadGB'] < need:
            return (
                '%s doesn’t fit in memory: %.1f GB free after the unload, %.1f GB needed'
                % (name, budget['afterUnloadGB'], need)
                + (', even after clearing macOS’s file cache.' if clearing else '.')
            )
        if not clearing:
            return None
        with self.lock:
            total = ((self.live or {}).get('hardware') or {}).get('memoryTotalGB')
        pressure = pressure_after(budget, total, target)
        if pressure is None or pressure > PRESSURE_TARGET:
            return (
                'Even after clearing macOS’s file cache, %s would bring memory pressure to %s '
                '(Darkbloom pays the base reward only under 0.80).'
                % (name, 'an unknown level' if pressure is None else '%.2f' % pressure)
            )
        return None

    def purge_shortfall(self, target, now):
        """When a cleanup before loading `target` didn't free enough (purgeShortfall) within
        PURGE_SHORTFALL_HOLD, else None: until then it gets no file-cache credit."""
        with self.lock:
            shortfall = self.state.get('purgeShortfall') or {}
        at = shortfall.get('at')
        if shortfall.get('model') == target and finite(at) and 0 <= now - at < shortfall_hold(shortfall):
            return at
        return None

    def memory_disputed(self, raw, live, rows, now):
        """G10 (guardian_fit, Guardian's fit advice): Darkbloom's own memory figures (0.9.12+
        daemon-state capacity) disagree with BloomGauge's estimate, so nothing that relies on
        the estimate is tried ("Check memory before switching"). guardian_fit's own judgement
        (memory_terms and headroom_agrees, as its advise() reads them); False where it isn't
        present (the public build), True if it fails (a credit is never needed)."""
        try:
            import guardian_fit
        except ImportError:
            return False
        try:
            raw = raw if isinstance(raw, dict) else {}
            rows = {r['id']: r for r in rows or [] if isinstance(r, dict) and r.get('id')}
            reserve = self.config_reserve()
            dark = guardian_fit.darkbloom_figures(raw, now)
            terms = guardian_fit.memory_terms(
                {
                    'raw': raw,
                    'hardware': (live or {}).get('hardware') or {},
                    'provider': (live or {}).get('provider') or {},
                    'rows': rows,
                    'reserve': reserve,
                    'dark': dark,
                },
                now,
            )
            if terms.get('disputed'):
                return True
            error = guardian_fit.load_error(raw, observed_models(raw.get('advertised_models')))
            return not all(
                guardian_fit.headroom_agrees(m, (rows.get(m) or {}).get('memoryGB'), dark, reserve)
                for m in observed_models(raw.get('advertised_models'))
                if guardian_fit.refused_need(m, error) is None
            )
        except Exception:
            log.exception('Guardian fit advice unavailable; no file-cache credit')
            return True

    def selection_budget(self, target, live, raw, manual=False):
        models = members(target)
        rows = {r['id']: r for r in self.candidates({}, {}, live, {}, manual=manual)}
        if not models or any(m not in rows or not rows[m]['available'] for m in models):
            return None
        cache = raw.get('capacity', {}).get('gpu_memory_cache_gb', 0)
        warm = raw.get('warm_models') if isinstance(raw.get('warm_models'), list) else []
        held = sum(
            rows[m]['memoryGB']
            for m in set(warm)
            if m in rows and finite(rows[m].get('memoryGB'))
        )
        reserve = self.config_reserve()
        if len(models) == 1:
            return memory_budget(
                live.get('hardware', {}),
                live.get('provider', {}),
                target,
                rows[target]['memoryGB'],
                cache,
                held,
                reserve,
                raw.get('capacity'),
            )
        # Knobs BloomGauge can't model stop automatic moves (controlError), not restores.
        if self.combo_config_error(voluntary=False):
            return None
        return pair_budget(
            live.get('hardware', {}),
            live.get('provider', {}),
            models,
            [rows[m]['memoryGB'] for m in models],
            cache,
            reserve,
            raw.get('capacity'),
        )

    def confirmation_scope(self, state, raw):
        operation = getattr(self.automatic_control, 'operation', None) or {}
        return confirmation_scope(state, raw, operation.get('id'))

    def display_decision(self, now, settings, live, raw):
        """demand_decision for the page's reads (GET /api/optimizer, /api/switch-rules): one
        computation shared for DISPLAY_DECISION_SECONDS while the saved settings are unchanged,
        and one at a time. Each read ran the whole Manager decision (2-3 s of CPU on Andrew's
        Mac); with the phone and the Mac window polling several of these at once they queued past
        the page's 15 s limit and the Manager card stayed on "Reconnecting" (Oct 30 10:10 CT).
        The Manager's own ticks and the switch preflight never read this."""
        lock = getattr(self, 'display_lock', None)
        if lock is None:
            return self.demand_decision(now, settings, live, raw)
        key = json.dumps(settings, sort_keys=True, default=str)
        with lock:
            hit = self.display_cache
            if hit and hit['key'] == key and 0 <= now - hit['at'] < DISPLAY_DECISION_SECONDS:
                return copy.deepcopy(hit['value'])
            value = self.demand_decision(now, settings, live, raw)
            self.display_cache = {'key': key, 'at': now, 'value': copy.deepcopy(value)}
            return value

    def demand_decision(self, now, settings=None, live=None, raw=None, preflight=None):
        with self.lock:
            settings = copy.deepcopy(self.state) if settings is None else settings
            live = (copy.deepcopy(self.live) or {}) if live is None else live
            raw = copy.deepcopy(self.raw) if raw is None else raw
            evaluated_scope = self.confirmation_scope(settings, raw)
        admission_activity = None
        # Queuing our own command pauses collection. Retain only the immediately
        # preceding paid/activity proof, never a stale proof or another session.
        proof = preflight or {}
        if (
            settings.get('mode') == 'demand'
            and not settings.get('requestedModel')
            and (settings.get('pending') or {}).get('model') == proof.get('target')
            and proof.get('target')
            and proof.get('session') == session_key(raw)
            and finite(proof.get('at'))
            and 0 <= now - proof['at'] <= 10
            and (proof.get('activity') or {}).get('fresh')
            and finite(proof['activity'].get('observedAt'))
            and 0 <= now - proof['activity']['observedAt'] < 15
            and activity_counters(raw) is not None
            and activity_counters(proof.get('raw') or {}) is not None
            and all(
                new >= old
                for new, old in zip(activity_counters(raw), activity_counters(proof['raw']))
            )
        ):
            live = copy.deepcopy(live)
            live['pulse'] = copy.deepcopy(proof.get('pulse'))
            live['provider'] = {
                **live.get('provider', {}),
                'session': copy.deepcopy(proof.get('providerSession')),
            }
            admission_activity = copy.deepcopy(proof['activity'])
        rules = demand_policy(settings.get('demandPolicy'))
        current = selection_key(raw.get('advertised_models'))
        rows = self.candidates({}, {}, live, settings)
        disputed = []  # G10, asked once and only when a move needs the file-cache credit
        for row in rows:
            if settings['mode'] != 'demand':
                row['selected'] = row['available']
            row['loadBudget'] = (
                self.selection_budget(row['id'], live, raw) if row['available'] else None
            )
            if row['loadBudget'] and row['id'] != current:
                self.credit_budget(
                    row['id'], row['loadBudget'], live, raw, rows, rules, now, disputed
                )
        decision = self.demand_auto.evaluate(
            live.get('account', ''),
            live.get('device', ''),
            rows,
            current,
            raw,
            rules,
            now,
            settings.get('lastSwitchAt', 0)
            if settings['mode'] == 'demand'
            else raw.get('started_at', 0),
            live=live,
            admission_activity=admission_activity,
        )
        try:
            _, options, environment = self.read_options()
            error = combination_config_error(self.home, options, environment, require_pair=False)
        except Exception:
            error = 'Provider launch settings must be readable before automatic switching.'
        # The manager holds (and restores) a pair without gemma.
        error = manager.hold_error(current) or error
        decision['controlError'] = error
        if error:
            decision['reason'] = error
        decision = self.manager.decide(decision, settings, live, raw, rows, now)
        decision['enabled'] = settings['mode'] == 'demand'
        # 'policy' is what is in effect; 'savedPolicy' is the one to edit (the same since beta 58).
        decision['savedPolicy'] = demand_policy(settings.get('demandPolicy'))
        decision['runs'] = self.demand_auto.runs(
            live.get('account', ''), live.get('device', ''), now
        )
        with self.lock:
            captured_at = time.time()
            decision['execution'] = self.decisions.snapshot(
                live.get('account', ''), live.get('device', ''), captured_at
            )
            current_scope = self.confirmation_scope(self.state, self.raw)
            # Evaluation can take time. Read progress after it, from the same
            # current state used for execution reporting, never the input copy.
            decision['confirmation'] = (
                confirmation_view(self.state.get('demandProposal'), current_scope, captured_at)
                if evaluated_scope == current_scope and self.state['mode'] == 'demand'
                else None
            )
        return decision

    @staticmethod
    def pair_results(evidence):
        """Measured pairs this Mac served (a pick of two models): Model history lists them."""
        return [
            {
                'id': key,
                'name': selection_label(key),
                'evidence': {k: v for k, v in value.items() if k != 'minutes'},
            }
            for key, value in evidence.items()
            if len(members(key)) == 2
        ]

    def refresh(self, now):
        started = time.monotonic()

        def current_time():
            # Preserve the caller's clock (including isolated fixtures), but
            # account for CLI/catalog/roster work before reading fresh daemon data.
            return now + max(0, time.monotonic() - started)

        if now >= self.next_discovery:
            self.next_discovery = now + 300
            try:
                local = self.local_models()
                catalog = self.network.fetch('/v1/models/catalog')['models']
                if not isinstance(local, list) or not isinstance(catalog, list):
                    raise ValueError()
                with self.lock:
                    self.local = local
                    self.catalog = spaced_catalog(catalog)
                    self.discovery_at = now
                    self.discovery_error = None
            except Exception:
                with self.lock:
                    self.discovery_error = (
                        'Could not refresh locally available models and the network catalog.'
                    )
        identity_now = current_time()
        with self.lock:
            refresh_identity = identity_now >= self.next_identity or (
                self.reporting_recheck_requested and identity_now >= self.reporting_recheck_after
            )
            if refresh_identity:
                self.next_identity = identity_now + 60
                self.reporting_recheck_after = identity_now + 15
                self.reporting_recheck_requested = False
        if refresh_identity:
            transport_failure = False
            try:
                raw = self.read_state()
                device = device_id(raw)
                if (
                    not finite(raw.get('written_at'))
                    or not -5 < identity_now - raw['written_at'] < 15
                ):
                    raise ValueError()
                account = self.h.cache('account')
                with self.lock:
                    self.reporting_roster.match(account, raw, identity_now)
                try:
                    rows = self.network.fetch('/v1/providers/attestation')['providers']
                except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
                    # Only a transport failure may retain reporting proof. HTTP,
                    # TLS trust, parsing and authoritative roster failures revoke it.
                    transport_failure = not isinstance(
                        error, (urllib.error.HTTPError, ssl.SSLError)
                    ) and not isinstance(getattr(error, 'reason', None), ssl.SSLError)
                    raise
                proof = roster_identity(raw, rows)
                self.store.identity(device, proof['provider'])
                self.follow_device_key(account, device, identity_now)
                latest = self.read_state()
                checked_at = current_time()
                latest_account = self.h.cache('account')
                with self.lock:
                    self.identity_at = identity_now
                    self.identity_ok = proof['servingEligible']
                    self.device_identity_ok = True
                    self.identity_device = device
                    self.identity_hardware = proof['hardwareVerified']
                    self.eligible_models = proof['models']
                    self.identity_session = (raw.get('started_at'), raw.get('pid'))
                    self.identity_provider = proof['provider']
                    original_scope = reporting_scope(account, raw, identity_now)
                    if (
                        proof['reportingEligible']
                        and proof['hardwareVerified']
                        and original_scope is not None
                        and original_scope == reporting_scope(latest_account, latest, checked_at)
                    ):
                        # The row's models are the offered ones the network routes here.
                        self.reporting_roster.confirm(
                            latest_account,
                            latest,
                            checked_at,
                            proof['provider'],
                            identity_now,
                            proof['models'],
                        )
                    else:
                        self.reporting_roster.revoke()
                    self.identity_detail = (
                        None
                        if self.identity_ok
                        else 'This Mac is matched, but the coordinator has not confirmed the selected model’s catalog or runtime eligibility. Warm-up is held.'
                    )
            except Exception:
                try:
                    latest = self.read_state()
                    latest_account = self.h.cache('account')
                except Exception:
                    latest = {}
                    latest_account = None
                with self.lock:
                    self.identity_ok = False
                    self.device_identity_ok = False
                    self.identity_device = None
                    self.identity_hardware = False
                    self.eligible_models = []
                    self.identity_provider = None
                    if transport_failure:
                        self.reporting_roster.match(latest_account, latest, current_time())
                    else:
                        self.reporting_roster.revoke()
                    self.identity_detail = (
                        'Waiting for a fresh match between this Mac and the provider roster.'
                    )
        capacity = self.network.snapshot('capacity')
        if capacity.get('status') == 'ok' and capacity.get('updatedAt', 0) > self.capacity_at:
            self.store.network(capacity['updatedAt'], capacity.get('data', {}).get('models', []))
            self.capacity_at = capacity['updatedAt']

    def candidates(self, evidence, demand, live, settings, manual=False):
        current = live.get('provider', {}).get('model')
        total = live.get('hardware', {}).get('memoryTotalGB', 0)
        if not finite(total):
            total = 0
        with self.lock:
            local = copy.deepcopy(self.local)
            catalog = copy.deepcopy(self.catalog)
        by_id = {m['id']: m for m in local if isinstance(m.get('id'), str)}
        chip = live.get('hardware', {}).get('chip') or ''
        result = []
        for m in catalog:
            model = m.get('id')
            if not isinstance(model, str):
                continue
            disk = by_id.get(model)
            reason = None
            runtime_check = False
            proof = None
            if not disk:
                reason = 'Not available in the local CLI model list'
            elif not m.get('active', False):
                reason = 'Not active in the network catalog'
            elif disk.get('template_render_ok') is False and model != current:
                # A switch to it would be refused (verify_local_target) after a purge and
                # catalog fetch; say so up front instead of dispatching it.
                reason = 'Its chat template failed Darkbloom’s check. Refresh models to recheck it.'
            elif not finite(m.get('min_ram_gb')) or m['min_ram_gb'] > total:
                reason = 'Exceeds this Mac’s memory eligibility'
            elif (
                not finite(disk.get('estimated_memory_gb'))
                or disk['estimated_memory_gb'] + 6 > total
            ):
                reason = 'Insufficient model memory headroom'
            elif m.get('required_provider_capabilities') is not None and (
                not isinstance(m['required_provider_capabilities'], list)
                or any(
                    not isinstance(c, str) or not c or c != c.strip()
                    for c in m['required_provider_capabilities']
                )
            ):
                reason = 'The catalog runtime requirements could not be verified.'
            elif m.get('required_provider_capabilities'):
                required = m['required_provider_capabilities']
                proof, why = self.runtime_proof(model, required, disk, live)
                # Never proven on this Mac: only an explicit manual Verify & switch may
                # try it, and that attempt is not automatic eligibility.
                if not proof:
                    runtime_check = bool(
                        manual and self.manual_runtime_allowed(required, disk, live)
                    )
                    if not runtime_check:
                        reason = RUNTIME_UNVERIFIED + ' ' + why
            result.append(
                {
                    'id': model,
                    'name': m.get('display_name') or model,
                    'available': reason is None,
                    'reason': reason,
                    'downloaded': bool(disk),
                    # Not on disk: may this Mac download it? The same fit rule as the download
                    # itself (darkbloom_setup.fits_here), so the Manager never offers a download
                    # that is then refused as "not offered for this Mac" (The.PhD, Dec 4).
                    'downloadable': (not disk) and downloadable(m, total, chip),
                    # Darkbloom's catalog says it no longer serves this model. Only an
                    # explicit `active: false` counts; anything unclear is kept as current.
                    'retired': m.get('active') is False,
                    'memoryGB': disk.get('estimated_memory_gb') if disk else m.get('size_gb'),
                    'requiresRuntimeVerification': runtime_check,
                    # Downloaded, and held back only because this Mac has not yet proven the
                    # model's M5 runtime: one Manual switch (RUNTIME_PROOF_MINUTES) proves it.
                    'needsTrial': bool(disk) and (reason or '').startswith(RUNTIME_UNVERIFIED),
                    # Why a model with runtime requirements may be picked automatically:
                    # 'roster', 'history' or None (not allowed, or no requirements).
                    'runtimeProof': proof,
                    'selected': model in settings.get('models', []),
                    'current': model == current,
                    'evidence': {
                        k: v for k, v in evidence.get(model, {}).items() if k != 'minutes'
                    },
                    'demand': demand.get(model),
                }
            )
        return sorted(
            result,
            key=lambda r: (
                not r['available'],
                -r.get('evidence', {}).get('usdPerHour', 0),
                r['name'],
            ),
        )

    def manual_runtime_allowed(self, required, disk, live):
        """Permission to try a known runtime, never proof it is attested or ready."""
        now = time.time()
        with self.lock:
            raw = copy.deepcopy(self.raw)
            trusted = bool(
                self.device_identity_ok
                and self.identity_hardware
                and self.identity_ok
                and 0 <= now - self.identity_at < 180
                and self.identity_session == (raw.get('started_at'), raw.get('pid'))
            )
            warmup = copy.deepcopy(self.warmup)
        h = live.get('hardware', {})
        return bool(
            required
            and set(required) <= {'apple_m5', 'mlx_nax'}
            and re.fullmatch(r'Apple M5(?: Pro| Max| Ultra)?', h.get('chip', ''))
            and disk.get('template_render_ok') is True
            and finite(disk.get('size_bytes'))
            and disk['size_bytes'] > 0
            and trusted
            and finite(live.get('at'))
            and -5 < now - live['at'] < 10
            and finite(h.get('at'))
            and -5 < now - h['at'] < 15
            and len(members(selection_key(raw.get('advertised_models')))) == 1
            and readiness(raw, warmup, now, trusted, False)['counting']
        )

    def capability_verified(self, model):
        with self.lock:
            return bool(
                self.device_identity_ok
                and self.identity_hardware
                and 0 <= time.time() - self.identity_at < 180
                and self.identity_session == (self.raw.get('started_at'), self.raw.get('pid'))
                and model in self.eligible_models
            )

    def runtime_proof(self, model, required, disk, live):
        """Why automatic selection may load a model with catalog runtime requirements.

        Returns ('roster' | 'history', None), or (None, the plain reason it may not).
        'roster': the coordinator lists the model as eligible for the running session.
        'history': this Mac's own Darkbloom runtime reports every required capability, the
        downloaded files and template check out, the roster verified this device, and the
        device has served the model before (RUNTIME_PROOF_MINUTES complete ready minutes in
        RUNTIME_PROOF_DAYS, or a saved roster proof). Neither is readiness: a switch must
        still pass post-start coordinator eligibility and warm-up (verify_started), and one
        that does not is a failed switch that restores the previous model.
        """
        if self.capability_verified(model):
            self.save_runtime_proof(model, live)
            verdict = ('roster', None)
        else:
            verdict = self.history_proof(model, required, disk, live)
        with self.proof_lock:
            changed = self.proof_seen.get(model, False) != verdict[0]
            self.proof_seen[model] = verdict[0]
        if changed:
            log.info(
                'Automatic selection of %s: %s',
                model,
                'allowed (%s proof).' % verdict[0] if verdict[0] else 'not allowed. ' + verdict[1],
            )
        return verdict

    def history_proof(self, model, required, disk, live):
        now = time.time()
        with self.lock:
            reported = self.raw.get('runtime_capabilities')
            device = device_id(self.raw)
            # The fresh roster match is for this daemon's device, the one history is kept under.
            verified = bool(
                device
                and self.device_identity_ok
                and self.identity_hardware
                and 0 <= now - self.identity_at < 180
                and self.identity_device == device
                and live.get('device') == device
            )
        reported = reported if isinstance(reported, list) else []
        missing = [c for c in required if c not in reported]
        if not device:
            return None, 'Waiting to verify this Mac with the provider roster.'
        if missing:
            return None, 'This Mac’s Darkbloom runtime doesn’t report %s.' % ', '.join(missing)
        if not (
            disk.get('template_render_ok') is True
            and finite(disk.get('size_bytes'))
            and disk['size_bytes'] > 0
        ):
            return None, 'Refresh models to verify its downloaded files and template.'
        if not self.served_here(device, model, now):
            return (
                None,
                'Needs one run on this Mac first: pick it from the manual model list to verify it.',
            )
        if not verified:
            return None, 'Waiting to verify this Mac with the provider roster.'
        return 'history', None

    def served_here(self, device, model, now):
        """This device served `model` before: saved roster proof, or enough recent history."""
        return bool(
            model in self.saved_runtime_proofs().get(device, {})
            or self.ready_minutes(device, model, now) >= RUNTIME_PROOF_MINUTES
        )

    def ready_minutes(self, device, model, now):
        """Complete ready minutes in RUNTIME_PROOF_DAYS, cached: candidates() runs often."""
        key = (device, model)
        with self.proof_lock:
            hit = self.proof_minutes.get(key)
        if hit and 0 <= now - hit[0] < RUNTIME_PROOF_CACHE_SECONDS:
            return hit[1]
        try:
            count = self.store.served_minutes(device, model, now - RUNTIME_PROOF_DAYS * 86400)
        except Exception:
            log.exception('Could not read ready minutes for %s', model)
            return 0
        with self.proof_lock:
            self.proof_minutes[key] = (now, count)
        return count

    def note_fit(self, device, model, ready, snapshot, now):
        """Memory fit proven by serving (fit_proof): load this device's proofs once, then note
        the pool while one model serves and counts. Caller holds the lock."""
        if not isinstance(device, str) or not device:
            return
        try:
            if self.fit_device != device:
                fit_proof.load(self.h.cache(fit_proof.CACHE_KEY), device)
                self.fit_device = device
            if not ready or len(members(model)) != 1:
                return
            if fit_proof.record(model, snapshot.get('hardware'), snapshot.get('provider'), now):
                saved = self.h.cache(fit_proof.CACHE_KEY)
                saved = dict(saved) if isinstance(saved, dict) else {}
                saved[device] = fit_proof.snapshot()
                self.h.cache(fit_proof.CACHE_KEY, saved)
        except Exception:
            log.exception('Could not note the memory fit for %s', model)

    def saved_runtime_proofs(self):
        """{device: {model: lastProvenAt}}: roster proofs that outlive history rows."""
        with self.proof_lock:
            if self.runtime_proofs is not None:
                return self.runtime_proofs
        try:
            saved = self.h.cache(RUNTIME_PROOFS_KEY)
        except Exception:
            log.exception('Could not read saved runtime proofs')
            return {}
        proofs = {
            device: {m: at for m, at in models.items() if isinstance(m, str) and finite(at)}
            for device, models in (saved.items() if isinstance(saved, dict) else ())
            if isinstance(device, str) and device and isinstance(models, dict)
        }
        with self.proof_lock:
            if self.runtime_proofs is None:
                self.runtime_proofs = proofs
            return self.runtime_proofs

    def save_runtime_proof(self, model, live):
        """The roster verified `model` and this device has served it: keep that proof."""
        now = time.time()
        with self.lock:
            device = device_id(self.raw)
        if not device or live.get('device') != device:
            return
        last = self.saved_runtime_proofs().get(device, {}).get(model)
        if finite(last) and 0 <= now - last < RUNTIME_PROOF_CACHE_SECONDS:
            return
        if self.ready_minutes(device, model, now) < RUNTIME_PROOF_MINUTES:
            return
        with self.proof_lock:
            if self.runtime_proofs is None:
                return  # the saved proofs could not be read: never overwrite them
            proofs = copy.deepcopy(self.runtime_proofs)
            proofs.setdefault(device, {})[model] = now
            try:
                self.h.cache(RUNTIME_PROOFS_KEY, proofs)
            except Exception:
                log.exception('Could not save the runtime proof for %s', model)
                return
            self.runtime_proofs = proofs

    def pair_view(self, now):
        """The pair reading for the app (darkbloom_pair), with its one-line summary; None when
        this Mac isn't paired."""
        watch = getattr(self, 'darkbloom_pair', None)
        try:
            pair = watch.current(now) if watch is not None else None
        except Exception:
            log.exception('Darkbloom pair reading failed')
            return None
        if not darkbloom_pair.holds(pair):
            return None
        return {**pair, 'summary': darkbloom_pair.summary(pair)}

    def snapshot(self, start=None, end=None, remote=False):
        now = time.time()
        start = max(0, now - 604800) if start is None else start
        end = now if end is None else end
        with self.lock:
            live = copy.deepcopy(self.live) or {}
            settings = copy.deepcopy(self.state)
            status = self.status
            detail = self.detail
            next_switch = self.next_switch
            discovery_error = self.discovery_error
            discovery_at = self.discovery_at
            identity_fresh = 0 <= now - self.identity_at < 180 and self.identity_session == (
                self.raw.get('started_at'),
                self.raw.get('pid'),
            )
            identity_ok = self.identity_ok and identity_fresh
            control_version = self.control_version()
        account = live.get('account', '')
        device = live.get('device', '')
        evidence, demand, events, coverage = self.store.summary(account, device, start, end, now)
        candidates = self.candidates(evidence, demand, live, settings)
        cap = self.network.snapshot('capacity')
        current = {
            m['id']: m
            for m in cap.get('data', {}).get('models', [])
            if isinstance(m.get('id'), str)
        }
        for m in candidates:
            c = current.get(m['id'])
            m['liveDemand'] = (
                {
                    'active': c.get('active_requests'),
                    'queued': c.get('queued_requests'),
                    'warm': c.get('warm_providers'),
                }
                if c
                else None
            )
        with self.lock:
            raw = copy.deepcopy(self.raw)
        h = live.get('hardware', {})
        gpu_cache = raw.get('capacity', {}).get('gpu_memory_cache_gb', 0)
        reserve = self.config_reserve()
        for m in candidates:
            m['loadBudget'] = memory_budget(
                h,
                live.get('provider', {}),
                m['id'],
                m.get('memoryGB'),
                gpu_cache,
                0,
                reserve,
                raw.get('capacity'),
            )
        try:
            self.read_options()
            control_error = None
        except (OSError, ValueError, KeyError, TypeError, plistlib.InvalidFileException) as e:
            control_error = (
                str(e)
                if isinstance(e, ValueError)
                else 'The installed provider service could not be read.'
            )
        return {
            'at': now,
            'mode': settings['mode'],
            'status': status,
            'detail': detail,
            # Darkbloom two-Mac pair on this Mac (darkbloom_pair.parse), else None.
            'darkbloomPair': self.pair_view(now),
            'lastSwitchResult': settings.get('lastSwitchResult'),
            'models': candidates,
            'selected': settings['models'],
            # Unpaid builds in that list whose paid build is missing (unpaid_builds.paid_swaps):
            # the notice under "Models the Manager uses". Display only; the Manager never reads it.
            'paidBuilds': unpaid_builds.swaps_of(self, settings['models'], now),
            'startedAt': settings.get('startedAt'),
            'nextSwitchAt': next_switch,
            'currentModel': selection_key(raw.get('advertised_models'))
            or live.get('provider', {}).get('model'),
            'currentModels': observed_models(raw.get('advertised_models')),
            'reporting': live.get('provider', {}).get('multiModelReporting'),
            'pairResults': self.pair_results(evidence),
            # The model serving when automatic switching was first turned on: the saved plan's
            # Restore target (action 'restore', Manual only), never an excursion's origin (that
            # is manager.excursion.from). While automatic switching runs it can't be used, so the
            # API leaves it out rather than show a weeks-old model (B34); the plan keeps it.
            'originalModel': settings.get('originalModel')
            if settings['mode'] == 'observe'
            else None,
            'requestedModel': settings.get('requestedModel'),
            'busy': bool(settings.get('pending')),
            'requestedKind': settings.get('requestedKind'),
            'warmup': self.warmup_snapshot(),
            'demandAuto': self.display_decision(now, settings, live, raw),
            'resumeDemand': self.demand_resume_status(),
            'stallRecovery': self.stall.snapshot(now),
            # Your switch rules in short (the page reads /api/switch-rules): None without any.
            'switchRules': switch_rules.summary(settings),
            'memory': {
                'availableGB': h.get('memoryAvailableGB'),
                'cachedFilesGB': h.get('cachedFilesGB'),
                'purgeableGB': h.get('purgeableGB'),
                'providerGB': live.get('provider', {}).get('memoryGB'),
                'providerCacheGB': gpu_cache,
                'automaticPurge': True,
                'cacheRecovery': self.cleanup_view(
                    settings.get('cacheRecovery'), session_key(raw), now
                ),
            },
            'canManage': True,
            'remote': remote,
            'controlVersion': control_version,
            'controlError': control_error,
            'discoveryError': discovery_error,
            'discoveryAt': discovery_at,
            'identityVerified': identity_ok,
            'deviceIdentityVerified': self.device_identity_ok and identity_fresh,
            'servingEligibilityVerified': identity_ok,
            'eligibilityDetail': self.identity_detail,
            'networkFresh': cap.get('status') == 'ok' and now - cap.get('updatedAt', 0) < 120,
            'coverageStart': coverage[0],
            'coverageEnd': coverage[1],
            'events': events,
            'scope': 'This Mac only · inference earnings · base rewards excluded',
            'policy': {
                'minimumHours': 6,
                'minimumDays': 2,
                'minimumJobs': 20,
                'improvementPercent': 20,
                'settlementLagSeconds': 120,
            },
        }

    def first_request_estimator(self, live, now):
        """model -> the switch confirmations' first-paid-request line (first_request.estimate:
        the public capacity data the app already polls, fresh within 2 min, and this Mac's own
        switches), or None for a pair. No network call."""
        cap = self.network.snapshot('capacity')
        fresh = cap.get('status') == 'ok' and 0 <= now - (cap.get('updatedAt') or 0) < 120
        rows = {
            m['id']: m
            for m in ((cap.get('data') or {}).get('models') or [] if fresh else [])
            if isinstance(m, dict) and isinstance(m.get('id'), str)
        }
        own = first_request.summary(
            self.h, (live or {}).get('account', ''), (live or {}).get('device', ''), now
        )

        def estimate(model):
            if len(members(model)) != 1:
                return None
            return first_request.estimate(first_request.live_demand(rows.get(model)), own)

        return estimate

    def pin_to_manual(self, now=None):
        """Beta 59, once (MODES_REVISION; Andrew, Oct 8–9; BK Guardian's conditions, Oct 9): a pin
        (the Manager on, holding your model) becomes Manual. The Manager goes off, the pinned
        model is your Manual set, Keep this Mac earning is on (it kept the pin running under the
        Manager; an explicit True, never the stored value), and the Manager's home forgets the
        pin, so a later Manager picks its own. Manual users (the Manager off) keep their Keep
        this Mac earning setting as it was. True when it moved a pin."""
        if self.state.get('modesRevision', 0) >= MODES_REVISION:
            return False
        now = time.time() if now is None else now
        m = self.state.get('manager') if isinstance(self.state.get('manager'), dict) else {}
        home = m.get('home') if isinstance(m.get('home'), dict) else None
        models = members(home.get('model')) if home else []
        moved = bool(manager.active(self.state) and manager.pinned(home) and models)
        if moved:
            bloom_events.hint('startup')
            self.state['mode'] = 'observe'
            self.state['manualSet'] = {'id': None, 'models': models, 'at': now, 'from': 'pin'}
            m.pop('home', None)
            # guardian_modes.SETTING
            self.state['keepEarning'] = {'enabled': True, 'at': now, 'source': 'b59-pin'}
            self.state['modeChangedAt'] = now
        self.state['modesRevision'] = MODES_REVISION
        return moved

    def recommend_by_default(self, now=None):
        """Once (HOME_REVISION): the Manager runs Recommended whatever an older build saved, so
        every Mac starts the same and nothing moves at once: following starts from what serves
        (recommend.follow). Your pick (a held home) stays yours. Switch rules saved as Standard
        ('manager') become Off (a Standard trip then ends as 'rule-off': switch_rules.end_check),
        and what the removed lanes kept goes: the planned home change (homeNotice, homeNoticeLast),
        the evidence lane's arming and the starved-home lane's bar, hold and pause. A trip of a
        removed lane still out ends on the next look (manager.excursion_end, 'retired'). True when
        it turned following on."""
        if self.state.get('homeRevision', 0) >= HOME_REVISION:
            return False
        now = time.time() if now is None else now
        m = self.state.setdefault('manager', {})
        saved = m.get('recommended')
        turned = not (isinstance(saved, dict) and saved.get('on') is True)
        if turned:
            # 'by': the upgrade, not you: a pick it keeps stays yours (manager.stale_choice)
            m['recommended'] = {'on': True, 'at': now, 'by': 'upgrade'}
        for key in RETIRED_MANAGER_KEYS:
            m.pop(key, None)
        rules = self.state.get(switch_rules.STATE_KEY)
        if isinstance(rules, dict) and rules.get('mode') == 'manager':
            rules['mode'] = 'off'
            log.info('Switch rules were Standard; Standard went with the home model, so they are Off')
        self.state['homeRevision'] = HOME_REVISION
        return turned

    def manual_snapshot(self, remote=False):
        now = time.time()
        with self.lock:
            live = copy.deepcopy(self.live) or {}
            raw = copy.deepcopy(self.raw)
            state = copy.deepcopy(self.state)
            status = self.status
            detail = self.detail
            discovery_at = self.discovery_at
            discovery_error = self.discovery_error
            matched = (
                self.identity_ok
                and 0 <= now - self.identity_at < 180
                and self.identity_session == (raw.get('started_at'), raw.get('pid'))
            )
            idle_since = self.idle_since
        try:
            _, options, _ = self.read_options()
            error = self.endpoint_notice(options)
        except Exception as e:
            error = (
                str(e)
                if isinstance(e, ValueError)
                else 'The provider launch settings could not be read. Check Darkbloom on the Mac.'
            )
        if not error and (
            not live.get('provider', {}).get('online') or now - live.get('at', 0) > 10
        ):
            error = 'Start Darkbloom on the Mac and wait for fresh readings.'
        if not error and not matched:
            error = self.identity_detail or 'Waiting to match this Mac to the provider roster.'
        if not error and (discovery_error or now - discovery_at > 600):
            error = 'Refresh the model list before switching.'
        candidates = self.candidates({}, {}, live, state, manual=True)
        reserve = self.config_reserve()
        for m in candidates:
            m['loadBudget'] = memory_budget(
                live.get('hardware', {}),
                live.get('provider', {}),
                m['id'],
                m.get('memoryGB'),
                raw.get('capacity', {}).get('gpu_memory_cache_gb', 0),
                config_reserve=reserve,
            )
        pending = state.get('pending') or {}
        queued_at = state.get('requestedAt') or state.get('manualResult', {}).get('at')
        fresh = bool(
            live.get('provider', {}).get('online')
            and finite(raw.get('written_at'))
            and -5 < now - raw['written_at'] < 10
            and activity_counters(raw) is not None
            and isinstance(raw.get('inference_active'), bool)
        )
        idle_seconds = (
            min(12, max(0, now - idle_since))
            if fresh and raw.get('inference_active') is False and idle_since is not None
            else 0
        )
        cleanup = state.get('cacheRecovery') or {}
        pause_at = manual_pause_at(state)
        cleanup_event = {
            k: v for k, v in cleanup.items() if k in ('at', 'status', 'model', 'detail')
        }
        if cleanup_event:
            cleanup_event['currentSession'] = cleanup.get('session') == session_key(raw)
        value = {
            'at': now,
            'currentModel': selection_key(raw.get('advertised_models'))
            or live.get('provider', {}).get('model'),
            'session': session_key(raw),
            'mode': state['mode'],
            'models': [
                {
                    k: m.get(k)
                    for k in (
                        'id',
                        'name',
                        'available',
                        'reason',
                        'memoryGB',
                        'loadBudget',
                        'requiresRuntimeVerification',
                        'runtimeProof',
                    )
                }
                for m in candidates
            ],
            'queuedModel': state.get('requestedModel'),
            'requestedKind': state.get('requestedKind'),
            'requestId': state.get('requestId'),
            # The queued pick waits only on BloomGauge's memory estimate: the page offers
            # "Switch anyway" (action 'anyway'); True once asked.
            'memoryShort': bool(
                state.get('requestedModel')
                and (state.get('requestedKind') or '').startswith('manual')
                and not pending
                and status == 'waiting'
                and isinstance(detail, str)
                and detail.startswith('Not enough available memory for the next model')
            ),
            'memoryOverride': bool(
                state.get('requestId')
                and state.get('requestedMemoryOverride') == state.get('requestId')
            ),
            'switching': bool(pending),
            'switchingModel': pending.get('model'),
            # Who started the running switch, since when, and this Mac's usual time to ready for
            # its model: the Models screen says "The Manager is switching to X · about 2 min".
            'switchingBy': switching_by(pending, state) if pending else None,
            'switchingSince': pending.get('at') if finite(pending.get('at')) else None,
            'switchEstimateSeconds': manager.typical_load(state, pending['model'], now)
            if pending.get('model')
            else None,
            # A pick made under the manager: it becomes the pin when the switch ends.
            'managerPick': ((state.get('manager') or {}).get('resume') or {}).get('model')
            if manager.enabled(state.get('demandPolicy'))
            else None,
            # Your trial with the Manager off ("Try X for 2 h"): manual_selection.manual_trial_view.
            'trial': manual_trial_view(state),
            # Beta 59: every model Darkbloom advertises now (Manual's menu ticks them) and your
            # last Manual set (manual_selection.admit_set), else None.
            'servingModels': observed_models(raw.get('advertised_models')),
            'manualSet': manual_set_view(state),
            'status': status,
            'detail': detail,
            'warmup': self.warmup_snapshot(),
            # 59: one line per selected model (loaded, or not and why) and whether the warm-up
            # check still has to pass (Re-check): model_readiness, the Pulse meter's too.
            'readings': model_readings(self.tracking(raw, now)) if raw else None,
            'queue': {
                'queuedAt': queued_at
                if state.get('requestedModel') and finite(queued_at)
                else None,
                'ageSeconds': max(0, now - queued_at)
                if state.get('requestedModel') and finite(queued_at)
                else None,
                'pauseAt': pause_at,
                'pauseInSeconds': max(0, pause_at - now) if pause_at is not None else None,
                'pausingForSwitch': bool(pending.get('afterIdleTimeout')),
                'idleSeconds': idle_seconds,
                'requiredIdleSeconds': 12,
                'activity': 'busy'
                if fresh and raw.get('inference_active')
                else 'idle'
                if fresh
                else 'unknown',
                'fresh': fresh,
            },
            'cacheCleanup': {'automatic': True, 'lastAttempt': cleanup_event or None},
            'canCancel': bool(
                state.get('requestedModel')
                and (state.get('requestedKind') or '').startswith('manual')
                and not pending
            ),
            'controlError': error,
            'lastResult': state.get('manualResult'),
            'discoveryAt': discovery_at,
            'remote': remote,
            'providerControl': self.provider_control.snapshot(),
        }
        # 1.61: six lights over the switch that runs or just ended, else the answer to "is a model
        # ready?" (switch_readout.py); None when there is no card. Before decorate(), which keeps it.
        value['switchReadout'] = self.switch_readout_view(raw, now, value['currentModel'])

        return self.manual_selection.decorate(value, remote)

    def manual_action(self, data, source='mac'):
        action = data.get('action')
        if action in ('select', 'select-set', 'switch', 'provider-start', 'provider-stop'):
            self.chosen_at = time.time()  # the person chose (setup's Manager-on steps aside)
        if action == 'select':
            return self.manual_selection.action(data, source)
        if action == 'select-set':
            return self.manual_selection.action_set(data, source)
        if action in ('provider-start', 'provider-stop', 'provider-endpoint'):
            return self.provider_control.action(data, source)
        if action == 'refresh':
            with self.lock:
                self.next_discovery = 0
                self.next_identity = 0
            with self.manual_selection.permission_lock:
                self.manual_selection.permission = None
            return self.manual_snapshot(remote=source == 'phone')
        if action not in ('switch', 'cancel', 'anyway'):
            raise ValueError('Choose switch, cancel, or refresh.')
        # Reject malformed requests before potentially slow provider observation.
        # Atomic admission revalidates the ID before any state change.
        try:
            uuid.UUID(data.get('requestId', ''))
        except (ValueError, TypeError, AttributeError):
            raise ValueError('A valid switch request ID is required.')
        prepared = None
        if action == 'switch':
            # Enrolled in Darkbloom Autopilot or 0.9.15: refused up front with its code.
            refused = autopilot.refusal(self.autopilot_state())
            if refused is not None:
                raise refused
            prepared = {
                'snapshot': self.manual_snapshot(remote=source == 'phone'),
                'raw': self.read_state(),
                'options': self.read_options(),
                'disabled': self.service_disabled(),
            }
        self.apply_manual_action(data, source, prepared)
        return self.manual_snapshot(remote=source == 'phone')

    def apply_manual_action(self, data, source, prepared):
        """Atomic state admission; slow service observation and response are outside."""
        action = data.get('action')
        if action not in ('switch', 'cancel', 'anyway'):
            raise ValueError('Choose switch, cancel, or refresh.')
        try:
            request_id = str(uuid.UUID(data.get('requestId', '')))
        except (ValueError, TypeError, AttributeError):
            raise ValueError('A valid switch request ID is required.')
        with self.lock:
            if action == 'anyway':
                # "Switch anyway" (Andrew, Oct 4): the person's own queued pick goes ahead though
                # BloomGauge's memory estimate says it's short. Darkbloom's own load check
                # decides; a refused load restores the previous model as any failed switch does.
                if self.state.get('requestId') != request_id or not (
                    self.state.get('requestedKind') or ''
                ).startswith('manual'):
                    raise ValueError('This request is no longer queued. Refresh its status.')
                self.state['requestedMemoryOverride'] = request_id
                self.save()
                return
            if action == 'cancel':
                if self.state.get('requestId') != request_id or not (
                    self.state.get('requestedKind') or ''
                ).startswith('manual'):
                    raise ValueError('This request is no longer queued. Refresh its status.')
                if self.state.get('pending'):
                    raise ValueError(
                        'The restart has started and must finish before another change.'
                    )
                self.automatic_control.cancel(
                    'Manual model control cancelled the pending On request.'
                )
                model = self.state.get('requestedModel')
                self.state.update(
                    requestedModel=None,
                    requestedKind=None,
                    requestId=None,
                    requestedAt=None,
                    requestedSession=None,
                    requestedLaunchSignature=None,
                    mode='observe',
                )
                self.state['manualResult'] = {
                    'id': request_id,
                    'model': model,
                    'status': 'cancelled',
                    'at': time.time(),
                    'detail': 'Manual switch cancelled. The current model stays running.',
                }
                self.manager.manual_finished(request_id, None, 'cancelled')
                self.status = 'observing'
                self.detail = self.state['manualResult']['detail']
                self.proposal = None
                self.save()
                self.store.event(
                    self.state.get('account', ''),
                    self.state.get('device', ''),
                    time.time(),
                    'manual-cancelled',
                    model,
                    self.detail,
                )
                return None
            self.update_guard.require_available()
            model = data.get('model')
            expected = data.get('expectedSession')
            verify_runtime = data.get('verifyRuntime', False)
            if any(r['id'] == request_id for r in self.state.get('selectionRequests', [])):
                raise ValueError('This request ID was already used for a different command.')
            if not isinstance(verify_runtime, bool):
                raise ValueError('Verify & switch requires an explicit confirmation.')
            if not isinstance(model, str) or not 0 < len(model) <= 200:
                raise ValueError('Select an available model.')
            for saved in self.state.get('manualRequests', []):
                if saved['id'] == request_id:
                    if (
                        saved['model'] != model
                        or saved['session'] != expected
                        or saved.get('verifyRuntime', False) != verify_runtime
                    ):
                        raise ValueError(
                            'This request ID was already used for a different selection.'
                        )
                    return None
            if self.state.get('pending') or self.state.get('requestedModel'):
                raise manager.Busy(
                    'A switch is already queued or running. Cancel it or wait for it to finish.'
                )
            snapshot = prepared['snapshot']
            if snapshot['controlError']:
                raise ValueError(snapshot['controlError'])
            if not any(m['id'] == model and m['available'] for m in snapshot['models']):
                raise ValueError('Select a supported model from the current model list.')
            if (
                any(
                    m['id'] == model and m.get('requiresRuntimeVerification')
                    for m in snapshot['models']
                )
                and not verify_runtime
            ):
                raise ValueError(
                    'Choose Verify & switch to check this model with Darkbloom. Runtime support has not yet been confirmed.'
                )
            raw = prepared['raw']
            current, options, environment = prepared['options']
            now = time.time()
            live = copy.deepcopy(self.live) or {}
            if endpoint_issue(options):
                raise endpoint_refusal(self.endpoint_notice(options))
            if (
                expected != session_key(raw)
                or expected != session_key(self.raw)
                or expected != snapshot['session']
                or not same_selection(raw, current)
                or now - raw.get('written_at', 0) > 10
            ):
                raise ValueError(
                    'The provider changed since this page loaded. Refresh before switching.'
                )
            if prepared['disabled'] is not False:
                raise ValueError(
                    'Darkbloom is stopped or its launch state is unknown. Start it on the Mac first.'
                )
            self.automatic_control.cancel(
                'Manual model selection cancelled the pending On request.'
            )
            record = {
                'id': request_id,
                'model': model,
                'session': expected,
                'verifyRuntime': verify_runtime,
            }
            self.state['manualRequests'] = (self.state.get('manualRequests', []) + [record])[-32:]
            if model == current:
                self.state['manualResult'] = {
                    'id': request_id,
                    'model': model,
                    'status': 'unchanged',
                    'at': now,
                    'detail': 'This model is already serving. No restart was sent.',
                }
                self.manager.manual_queued(request_id, model, unchanged=True)
                self.save()
                return None
            self.manager.manual_queued(request_id, model)
            if self.state.get('mode') != 'observe':
                bloom_events.hint('pick')  # only if it flips the mode: a stale hint would label a later change
            self.state.update(
                mode='observe',
                requestedModel=model,
                requestedKind='manual',
                requestId=request_id,
                expectedModel=current,
                requestedVerifyRuntime=verify_runtime,
                requestedMemoryOverride=None,
                requestedAt=now,
                requestedSession=session_key(raw),
                requestedLaunchSignature=launch_signature(options, environment),
                account=live.get('account', ''),
                device=live.get('device', ''),
            )
            self.state.pop('rollbackModel', None)
            self.state['manualResult'] = {
                'id': request_id,
                'model': model,
                'status': 'queued',
                'at': now,
                'detail': 'Manual switch queued. Automatic switching is paused.',
            }
            self.status = 'waiting'
            self.detail = 'Manual switch queued. Waiting for an idle period and enough memory.'
            self.proposal = None
            self.next_switch = None
            self.save()
            self.store.event(
                live.get('account', ''),
                live.get('device', ''),
                now,
                'manual-requested',
                model,
                'Manual selection from '
                + ('phone' if source == 'phone' else 'Mac')
                + '. Automatic switching paused.',
            )
        return None

    def control_version(self):
        """Reject commands based on a provider or experiment that has since changed."""
        with self.lock:
            fields = (
                'mode',
                'models',
                'startedAt',
                'expectedModel',
                'requestedModel',
                'requestedKind',
                'requestId',
                'pending',
                'demandPolicy',
            )
            return hashlib.sha256(
                json.dumps(
                    [session_key(self.raw), {k: self.state.get(k) for k in fields}], sort_keys=True
                ).encode()
            ).hexdigest()

    @control_log.logged
    def control_action(self, data, source='mac'):
        action = data.get('action')
        if action not in (
            'start',
            'pause',
            'restore',
            'refresh',
            'update-policy',
            'resume-demand',
            'update-plan',
        ):
            raise ValueError('Choose a supported Manager action.')
        with self.lock:
            if action not in ('pause', 'refresh'):
                self.update_guard.require_available()
            if action != 'refresh' and data.get('expectedControl') != self.control_version():
                raise ValueError(
                    'The provider or test settings changed. Wait for the live status to refresh, then try again.'
                )
            if action in (
                'start',
                'restore',
                'update-policy',
                'resume-demand',
            ) and session_key(self.read_state()) != session_key(self.raw):
                raise ValueError(
                    'The provider changed. Wait for fresh readings before starting the Manager or restoring a model.'
                )
        # Each action rechecks its token in the mutation critical section.
        # Historical response construction must not hold up collection.
        return self.action(data, source)

    def require_current_control(self, data):
        if 'expectedControl' in data and data['expectedControl'] != self.control_version():
            raise ValueError(
                'The provider or test settings changed. Wait for the live status to refresh, then try again.'
            )

    def demand_resume_context(self, saved, reviewed_model=None):
        """Read-only admission shared by the visible resume status and the command."""
        now = time.time()
        raw = self.read_state()
        live = self.live or {}
        if (
            saved['mode'] != 'observe'
            or saved.get('pending')
            or saved.get('requestedModel')
            or self.worker
            and self.worker.is_alive()
        ):
            raise Refusal(
                'Wait for the paused plan to have no queued or active switch.', 'operation',
                wait=True,
            )  # fmt: skip
        if not finite(saved.get('startedAt')):
            raise Refusal(
                'Review strategy and model selection to start a plan. Recorded history is retained.',
                'no-plan',
                'configure',
            )
        managed = manager.enabled(saved.get('demandPolicy'))
        # Running but drained, its launch agent still disabled: the manager's watchdog restarts
        # it (manager.restore), so the manager may turn on; Manual says what happened. A drain
        # or switch that timed out (admission closed, the model still loaded) is the same.
        drained = (drained_idle(raw) or admission_closed(raw)) and matching_process(
            process_identity(raw)
        ) is True
        if drained and not managed:
            raise Refusal(DRAINED, 'drained', 'controller')
        # Oct 24 (Andrew's Mac): a failed drain left the launch agent disabled while Darkbloom ran
        # and served, and On waited on it until it timed out. Online and serving here (its
        # process, a model advertised), the Manager turns on now and enables the launch agent
        # again once nothing of its own runs (manager.relaunchable).
        online = bool(live.get('provider', {}).get('online'))
        running = bool(
            online
            and selection_key(raw.get('advertised_models'))
            and matching_process(process_identity(raw)) is True
        )
        if (
            self.service_disabled() is not False and not (managed and (drained or running))
        ) or not online:
            raise Refusal(
                (
                    'Waiting for Darkbloom to load its model (Waiting for paid jobs or Serving).'
                    if online and not running
                    else 'Darkbloom’s restart-on-crash is off. Restart Darkbloom from the manual model controls in Control → Now before resuming.'
                )
                if online
                else 'Open the manual model controls in Control → Now to start Darkbloom, then wait until the model is loaded (Waiting for paid jobs or Serving) before resuming.',
                'provider-offline',
                'controller',
                wait=True,
            )
        current, options, environment = self.read_options()
        expected = saved.get('expectedModel') if reviewed_model is None else reviewed_model
        if (
            not isinstance(expected, str)
            or current != expected
            or not same_selection(raw, current)
            or session_key(raw) != session_key(self.raw)
            or matching_process(process_identity(raw)) is not True
            or any(not live.get(k) or live[k] != saved.get(k) for k in ('account', 'device'))
            or device_id(raw) != saved.get('device')
        ):
            raise Refusal(
                'The saved plan, provider or account changed. Review it before resuming.',
                'plan-changed',
                'controller',
            )
        # The manager turns on with a dark or cold model: its watchdog restores home. Turning
        # it On is the person's own choice, like a manual pick: battery power and the pay
        # feeds don't hold it (Sep 28 22:50, on battery). Its own later moves still check, the
        # roster match too, which a Darkbloom serving here doesn't wait for (Oct 24).
        reason = self.wait_reason(
            live,
            now,
            serving=not managed,
            move='manual' if managed else None,
            roster=not (managed and running),
        )
        if reason:
            error = endpoint_refusal(reason)  # an endpoint setup notice blocks On with its code
            raise error if isinstance(error, EndpointSetup) else Refusal(
                reason, 'readiness', wait=True
            )
        if not managed and not self.tracking(raw, now, cleared=False)['counting']:
            raise Refusal(
                'Wait until the current model is loaded (Waiting for paid jobs or Serving) before resuming. Open Control → Now to check progress.',
                'not-ready',
                wait=True,
            )
        config_error = combination_config_error(self.home, options, environment, require_pair=False)
        # The manager turns on and holds: that error stops only its own moves, while its
        # watchdog and restores keep the Mac serving.
        if config_error and not managed:
            raise Refusal(config_error, 'provider-config', 'controller')
        if managed and manager.hold_error(current):
            raise Refusal(manager.hold_error(current), 'model-scope', 'controller')
        if self.discovery_error or now - self.discovery_at > 600:
            raise Refusal('Refresh the model catalog before resuming.', 'catalog', wait=True)
        candidates = self.candidates({}, {}, live, saved)
        serving = next((r for r in candidates if r['id'] == current), None)
        if serving and serving['selected'] and not serving['available'] and serving.get('reason'):
            raise Refusal(serving['reason'], 'serving-unavailable', 'controller')
        allowed = {r['id'] for r in candidates if r['available'] and r['selected']}
        pool = saved.get('models', [])
        if managed and len(members(current)) == 2 and manager.in_pool(current, pool):
            allowed.add(current)  # a held pair
        # The manager can hold the serving model alone; excursions only need alternatives.
        if current not in allowed or (len(allowed) < 2 and not managed):
            raise Refusal(
                'Review model selection: include the serving model and at least one available alternative.',
                'model-selection',
                'configure',
            )
        return current, live, raw, allowed

    def takeover_context(self, saved, op):
        """(current, live, raw) for On that takes over from a selection the Manager can't hold
        (OptimizerControl, op['takeover']): demand_resume_context's identity and catalog checks,
        and the takeover's target still the same (manager.takeover_target). The start itself goes
        through the Manager's restore path with all its checks (ManagerControl.take_over)."""
        now = time.time()
        with self.lock:
            live = copy.deepcopy(self.live) or {}
            raw = copy.deepcopy(self.raw)
        if not finite(saved.get('startedAt')) or not manager.enabled(saved.get('demandPolicy')):
            raise Refusal(
                'Review strategy and model selection to start a plan.', 'no-plan', 'configure'
            )
        if not live.get('provider', {}).get('online'):
            raise Refusal(
                'Wait for Darkbloom to come online, then turn the Manager on.', 'provider-offline',
                'controller', wait=True,
            )  # fmt: skip
        if (
            any(not live.get(k) or live[k] != saved.get(k) for k in ('account', 'device'))
            or device_id(raw) != saved.get('device')
            or session_key(raw) != op.get('session')
        ):
            raise Refusal(
                'The saved plan, provider or account changed. Review it before resuming.',
                'plan-changed',
                'controller',
            )
        if self.discovery_error or now - self.discovery_at > 600:
            raise Refusal('Refresh the model catalog before resuming.', 'catalog', wait=True)
        current = selection_key(raw.get('advertised_models'))
        rows = self.candidates({}, {}, live, saved)
        choice = op.get('homeChoice')
        if isinstance(choice, str) and choice:
            # Confirm's "Home model" (mode_confirm.manager_on) is the takeover's target when the
            # Manager can run it: ask for the target as it will be once the choice is saved.
            held = dict(saved.get('manager') if isinstance(saved.get('manager'), dict) else {})
            held['home'] = manager.chosen_home(choice, now)
            saved = {**saved, 'manager': held}
        target = manager.takeover_target(saved, current, rows, raw.get('advertised_models'))
        if not target or target != (op.get('takeover') or {}).get('target'):
            raise Refusal(
                'The models the Manager can run changed. Review the model selection before turning it on.',
                'model-selection',
                'configure',
            )
        return current, live, raw

    def demand_resume_status(self):
        with self.lock:
            saved = copy.deepcopy(self.state)
            current = selection_key(self.raw.get('advertised_models'))
        result = {
            'hasSavedPlan': bool(finite(saved.get('startedAt'))),
            'available': False,
            'currentModel': current,
            'selectedCount': len(saved.get('models', [])),
            'reason': None,
        }
        if saved.get('mode') != 'observe':
            return result
        try:
            self.update_guard.require_available()
            _, _, _, allowed = self.demand_resume_context(saved, current)
            result.update(available=True, availableCount=len(allowed))
        except ValueError as e:
            result['reason'] = str(e)
        except Exception:
            result['reason'] = (
                'Provider controls are still refreshing. Open the manual model controls in Control → Now to check the service.'
            )
        return result

    def resume_demand(self, data, source, return_snapshot=True):
        """Explicit protected action; never infer resumption from a recovered model."""
        if set(data) - {'action', 'expectedControl', 'currentModel'}:
            raise ValueError('Resume the saved plan without replacing its settings.')
        if 'currentModel' in data and (
            not isinstance(data['currentModel'], str) or not data['currentModel']
        ):
            raise ValueError('Review the current serving model before resuming.')
        now = time.time()
        with self.lock:
            saved = copy.deepcopy(self.state)
        current, live, raw, _ = self.demand_resume_context(saved, data.get('currentModel'))
        with self.lock:
            self.require_current_control(data)
            if self.state != saved or session_key(self.raw) != session_key(raw):
                raise ValueError(
                    'The saved plan or provider changed during verification. Review it before resuming.'
                )
            if current != saved.get('expectedModel'):
                # Explicitly acknowledge an outside change, without restoring the old model.
                self.state['expectedModel'] = current
                self.state['lastSwitchAt'] = now
                self.state.pop('rollbackModel', None)
            bloom_events.hint('user-on')
            self.state['mode'] = 'demand'
            self.state.pop('demandProposal', None)
            try:
                self.save()
            except Exception:
                self.state = saved
                raise
            # On with admission closed (a stop or drain that timed out): yours to have repaired.
            self.manager.user_started(now)
            self.proposal = None
            self.status = 'optimizing'
            self.detail = 'Demand following resumed. The existing plan and history are preserved.'
        self.store.event(
            live['account'],
            live['device'],
            now,
            'resumed',
            current,
            'Saved demand plan resumed from '
            + source
            + ' after reviewing the serving model; plan dates, selected models, policy and history retained.',
        )
        return self.snapshot() if return_snapshot else None

    def update_demand_policy(self, data, source):
        """Tune an active plan through the same protected controls, without starting over."""
        changes = data.get('demandPolicy')
        if (
            set(data) - {'action', 'expectedControl', 'demandPolicy'}
            or not isinstance(changes, dict)
            or not changes
        ):
            raise ValueError('Provide only the demand settings to update.')
        if changes.get('managerExcursions') == 1:
            raise ValueError('Switching on network evidence is retired. Standard is how the Manager moves.')
        now = time.time()
        with self.lock:
            self.require_current_control(data)
            if self.state.get('mode') != 'demand':
                raise ValueError(
                    'Turn the Manager on to change its settings here.'
                )
            if (
                self.state.get('pending')
                or self.state.get('requestedModel')
                or (self.worker and self.worker.is_alive())
            ):
                raise ValueError(
                    'Wait for the queued or active model switch to finish before updating settings.'
                )
            live = self.live or {}
            if (
                not live.get('account')
                or not live.get('device')
                or any(live.get(k) != self.state.get(k) for k in ('account', 'device'))
            ):
                raise ValueError(
                    'Wait for the current account and device to match the active plan.'
                )
            if (
                not live.get('provider', {}).get('online')
                or not finite(self.raw.get('written_at'))
                or not -5 < now - self.raw['written_at'] < 15
            ):
                raise ValueError(
                    'Wait for fresh online provider readings before updating settings.'
                )
            previous = demand_policy(self.state.get('demandPolicy'))
            rules = demand_policy({**previous, **changes})
            changed = {k: (previous[k], rules[k]) for k in rules if previous[k] != rules[k]}
            if changed:
                saved = copy.deepcopy(self.state)
                self.state['demandPolicy'] = rules
                self.state.pop('demandProposal', None)
                try:
                    self.save()
                except Exception:
                    self.state = saved
                    raise
                self.proposal = None
                self.status = 'optimizing'
                self.detail = (
                    'Demand settings updated. The active model, plan and saved history continue.'
                )
                detail = ', '.join(
                    '%s: %s -> %s' % (k, *values) for k, values in sorted(changed.items())
                )
                self.store.event(
                    live['account'],
                    live['device'],
                    now,
                    'demand-policy-updated',
                    self.state.get('expectedModel'),
                    detail
                    + '. Active plan retained; updated from '
                    + ('phone.' if source == 'phone' else 'Mac.'),
                )
        return self.snapshot()

    def update_plan(self, data, source):
        """Save Follow demand's models and rules: live while on, stored for the next On while Manual.

        Never switches a model. Scheduled tests and an On that is still starting keep their plan.
        """
        if set(data) - {'action', 'expectedControl', 'models', 'demandPolicy'} or not set(data) & {
            'models',
            'demandPolicy',
        }:
            raise ValueError('Provide the models or demand settings to save.')
        now = time.time()
        with self.lock:
            self.require_current_control(data)
            mode = self.state.get('mode')
            if mode not in ('observe', 'demand'):
                raise ValueError('Switch to Manual before changing a scheduled test.')
            if (
                self.state.get('pending')
                or self.state.get('requestedModel')
                or (self.worker and self.worker.is_alive())
            ):
                raise ValueError(
                    'Wait for the queued or active model switch to finish before saving.'
                )
            if (getattr(getattr(self, 'automatic_control', None), 'operation', None) or {}).get(
                'status'
            ) in ('pending', 'starting', 'waiting'):
                raise ValueError('Wait for the Manager to finish turning on before saving.')
            live = self.live or {}
            if not live.get('account') or not live.get('device'):
                raise ValueError('Wait for this Mac and account to be verified before saving.')
            models = data.get('models', self.state.get('models') or [])
            # The manager can hold one model; legacy demand following compares two or more.
            edits = data.get('demandPolicy')
            edits = dict(edits) if isinstance(edits, dict) else {}
            if 'models' in data:
                # A plan save carries the page's whole policy, but switching on evidence has its
                # own switch (a policy-only save): a page left open across the beta 57 update
                # would otherwise turn it back on (BK Guardian, Oct 9).
                edits.pop('managerExcursions', None)
            policy = dict(self.state.get('demandPolicy') or {})
            policy.update(edits)
            fewest = 1 if manager.enabled(policy) else 2
            if 'models' in data and (
                not isinstance(models, list)
                or not fewest <= len(models) <= 16
                or len(set(models)) != len(models)
                or any(not isinstance(m, str) or not m for m in models)
            ):
                raise ValueError('Choose %s to sixteen models.' % ('one' if fewest == 1 else 'two'))
            current = selection_key(self.raw.get('advertised_models'))
            if mode == 'demand' and 'models' in data and not manager.in_pool(current, models):
                raise ValueError('Keep the serving model selected while the Manager is on.')
            previous = demand_policy(self.state.get('demandPolicy'))
            changes = data.get('demandPolicy', {})
            if not isinstance(changes, dict):
                raise ValueError('Choose supported demand-switching controls.')
            if 'models' in data:  # the plan never changes switching on evidence (above)
                changes = {k: v for k, v in changes.items() if k != 'managerExcursions'}
            rules = demand_policy({**previous, **changes})
            saved = copy.deepcopy(self.state)
            self.state['models'] = list(models)
            self.state['demandPolicy'] = rules
            self.state.pop('demandProposal', None)
            try:
                self.save()
            except Exception:
                self.state = saved
                raise
            self.proposal = None
            detail = (
                'Plan updated while the Manager is on; the current model keeps serving.'
                if mode == 'demand'
                else 'Plan saved for the next time the Manager is turned on.'
            )
            self.store.event(
                live['account'],
                live['device'],
                now,
                'plan-updated',
                current,
                detail
                + ' %d models. Changed from %s.'
                % (len(models), 'phone' if source == 'phone' else 'Mac'),
            )
        return self.snapshot()

    def action(self, data, source='mac'):
        action = data.get('action')
        if action == 'resume-demand':
            return self.resume_demand(data, source)
        if action == 'update-policy':
            return self.update_demand_policy(data, source)
        if action == 'update-plan':
            return self.update_plan(data, source)
        if action == 'pause':
            self.pause_automatic(source, data)
            return self.snapshot()
        if action == 'refresh':
            with self.lock:
                self.next_discovery = 0
                self.next_identity = 0
            return self.snapshot()
        if action not in ('start', 'restore'):
            raise ValueError('Unknown Manager action.')
        snapshot = self.snapshot()
        now = time.time()
        with self.lock:
            self.require_current_control(data)
            if self.state.get('pending'):
                raise ValueError('A model switch is already in progress.')
            if self.state.get('requestedModel'):
                raise ValueError('A switch is already queued. Cancel it or wait for it to finish.')
            live = copy.deepcopy(self.live) or {}
            if self.state['mode'] != 'observe':
                raise ValueError('Pause automatic switching before changing the experiment.')
        if snapshot['controlError']:
            raise ValueError(snapshot['controlError'])
        if not snapshot['identityVerified']:
            raise ValueError('Wait for this Mac to be matched to the public provider roster.')
        if not live.get('provider', {}).get('online'):
            raise ValueError('Start Darkbloom on this Mac first.')
        current, _, _ = self.read_options()
        if action == 'restore':
            original = self.state.get('originalModel')
            if not original:
                raise ValueError('No previous model has been saved.')
            if not any(m['id'] == original and m['available'] for m in snapshot['models']):
                raise ValueError('The previous model is no longer available locally.')
            with self.lock:
                self.require_current_control(data)
                if (
                    self.state.get('pending')
                    or self.state.get('requestedModel')
                    or self.state['mode'] != 'observe'
                ):
                    raise ValueError('Switch settings changed. Refresh and try again.')
                self.state.update(
                    mode='observe',
                    requestedModel=original,
                    requestedKind='restore',
                    requestedAt=time.time(),
                    expectedModel=current,
                )
                self.state['account'] = live['account']
                self.state['device'] = live['device']
                self.status = 'waiting'
                self.detail = 'Restore requested. Waiting for fresh readings and an idle period.'
                self.save()
            return self.snapshot()
        models = data.get('models')
        # Automatic control is the Manager (mode 'demand'); seven-day tests, historical
        # optimization and pair tests were removed in beta 58.
        if data.get('mode') != 'demand':
            raise ValueError('Choose the Manager.')
        if (
            not isinstance(models, list)
            or not 2 <= len(models) <= 16
            or any(not isinstance(m, str) for m in models)
            or len(set(models)) != len(models)
        ):
            raise ValueError('Select two to 16 distinct, locally available models.')
        rules = demand_policy(data.get('demandPolicy', self.state.get('demandPolicy')))
        if snapshot.get('demandAuto', {}).get('controlError'):
            raise ValueError(snapshot['demandAuto']['controlError'])
        allowed = {m['id'] for m in snapshot['models'] if m['available']}
        if any(m not in allowed for m in models):
            raise ValueError('Only supported models already available on this Mac can be tested.')
        if current not in models:
            raise ValueError('Include your current model as the comparison baseline.')
        if self.discovery_error or now - self.discovery_at > 600:
            raise ValueError('Refresh the model catalog before starting.')
        models = [current] + [m for m in models if m != current]
        with self.lock:
            self.require_current_control(data)
            if (
                self.state.get('pending')
                or self.state.get('requestedModel')
                or self.state['mode'] != 'observe'
            ):
                raise ValueError('Manager settings changed. Pause switching and try again.')
            bloom_events.hint('user-on')
            self.state.update(
                mode='demand',
                models=models,
                startedAt=now,
                originalModel=current,
                expectedModel=current,
                lastSwitchAt=now,
                requestedModel=None,
                account=live['account'],
                device=live['device'],
            )
            self.state['demandPolicy'] = rules
            self.state.pop('demandProposal', None)
            if finite(self.raw.get('started_at')) and 0 < self.raw['started_at'] <= now:
                self.state['lastSwitchAt'] = self.raw['started_at']
            self.status = 'optimizing'
            self.detail = 'Keeping the current model for the first run.'
            self.proposal = None
            self.save()
        self.store.event(
            live['account'],
            live['device'],
            now,
            'started',
            current,
            'Demand following enabled' + (' from phone.' if source == 'phone' else ' from Mac.'),
        )
        return self.snapshot()

    def refresh_loop(self):
        """Slow CLI/network discovery must not delay a ready queued selection."""
        statistics_at = time.time()
        while not self.stop.is_set():
            try:
                self.refresh(time.time())
            except Exception:
                log.exception('Optimizer refresh failed')
                pass  # Individual discovery/identity reads expose their own failures.
            if time.time() - statistics_at >= STATISTICS_SECONDS:
                statistics_at = time.time()
                try:
                    self.store.refresh_statistics()
                except Exception:
                    pass  # Stale planner statistics only slow queries down.
            self.stop.wait(15)

    def control_interval(self):
        with self.lock:
            return 1 if self.state.get('requestedModel') and not self.state.get('pending') else 15

    def loop(self):
        # Interval on the monotonic clock: a backward wall-clock jump must not
        # stop ticks until the clock catches up.
        last_tick = -math.inf
        while not self.stop.is_set():
            if time.monotonic() - last_tick < self.control_interval():
                self.stop.wait(1)
                continue
            last_tick = time.monotonic()
            now = time.time()
            try:
                self.tick(now)
            except Exception:
                log.exception('Optimizer tick failed')
                with self.lock:
                    self.status = 'waiting'
                    self.detail = (
                        'Could not evaluate the Manager. Keeping the current model and retrying.'
                    )
            self.stop.wait(1)

    def wait_reason(
        self, live, now, manual=False, serving=True, move=None, target=None, roster=True
    ):
        """`serving=False` accepts this Mac's roster match without serving eligibility,
        which a cold on-demand model may not have yet (manager recovery only). `move` and
        `target`: see environment_reason. `roster=False` skips the roster match (the Manager
        turning on over a Darkbloom that serves here: demand_resume_context)."""
        if not live or now - live.get('at', 0) > 10:
            return 'Waiting for fresh local readings.'
        if not live.get('provider', {}).get('online'):
            return 'Provider is offline. Start it in Darkbloom to resume; the Manager will not start a stopped service.'
        if roster and self.identity_session != (self.raw.get('started_at'), self.raw.get('pid')):
            return 'Waiting to verify the new provider session.'
        if roster and not 0 <= now - self.identity_at < 180:
            return 'Waiting for a fresh match between this Mac and the provider roster.'
        if roster and not self.identity_ok and (serving or not self.device_identity_ok):
            return (
                self.identity_detail
                or 'Waiting for a fresh match between this Mac and the provider roster.'
            )
        try:
            _, options, _ = self.read_options()
            if endpoint_issue(options) and not (
                manual and self.manual_selection.endpoint_setup_allowed(options)
            ):
                return self.endpoint_notice(options)
        except (OSError, ValueError, KeyError, TypeError, plistlib.InvalidFileException):
            return 'Provider launch settings need review in the manual model controls in Control → Now on the Mac.'
        return self.environment_reason(live, now, manual, move, target)

    def environment_reason(self, live, now, manual=False, move=None, target=None):
        """Shared resource/source checks; callers must independently prove identity.

        `move` names a move that restores or follows a choice instead of chasing pay:
        'restore' (watchdog or failed-switch recovery), 'home' (the manager's return home,
        including the end of an excursion) or 'manual' (an explicit pick). Those skip the
        earnings and network feeds, the 95 °C line and battery power: Darkbloom serves on
        battery, and macOS thermal state Serious or Critical still holds every move. A
        'restore' or 'home' `target` this Mac has served before also skips the catalog age.
        """
        voluntary = move is None
        if not live or not finite(live.get('at')) or not -5 < now - live['at'] < 10:
            return 'Waiting for fresh local readings.'
        if not live.get('provider', {}).get('online'):
            return 'Provider is offline. Start it in Darkbloom to resume; the Manager will not start a stopped service.'
        if (
            not manual
            and voluntary
            and (
                live.get('earnings', {}).get('status') != 'ok'
                or now - (live.get('earnings', {}).get('updatedAt') or 0) > 180
            )
        ):
            return 'Waiting for current earnings before changing models.'
        cap = self.network.snapshot('capacity')
        if (
            not manual
            and voluntary
            and (cap.get('status') != 'ok' or now - cap.get('updatedAt', 0) > 120)
        ):
            return 'Network demand is stale. Keeping the current model.'
        if (self.discovery_error or now - self.discovery_at > 600) and not self.known_target(
            move, target, live, now
        ):
            return 'Waiting for a fresh model catalog.'
        h = live.get('hardware', {})
        if not hardware_current(h):
            return 'Waiting for current hardware readings.'
        # A Mac without readable temperature sensors is guarded by macOS's thermal state alone.
        temperatures = chip_temperatures(h)
        if h.get('thermal') in ('Serious', 'Critical') or (
            voluntary and temperatures and max(temperatures) >= 95
        ):
            return 'The Mac is hot. Holding the current model until temperatures settle.'
        if voluntary and self.on_ac_power() is False:
            return 'Model switching waits while the Mac is on battery power.'
        return None

    def known_target(self, move, target, live, now):
        """A return-home or restore target this Mac has served before: its files and catalog
        entry were verified then, so an overdue catalog refresh does not hold it."""
        device = (live or {}).get('device')
        models = members(target) if move in ('home', 'restore') and device else []
        return bool(models) and all(self.served_here(device, m, now) for m in models)

    def on_ac_power(self):
        """True on AC power, False on battery; None when pmset fails or times out (unknown,
        which never counts as battery)."""
        try:
            r = self.runner(
                ['/usr/bin/pmset', '-g', 'batt'],
                capture_output=True,
                text=True,
                timeout=3,
                check=True,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return "'AC Power'" in r.stdout if isinstance(r.stdout, str) else None

    def record_decision(self, now):
        with self.lock:
            state = copy.deepcopy(self.state)
            live = copy.deepcopy(self.live) or {}
            raw = copy.deepcopy(self.raw)
            status, reason = self.status, self.detail
            decision = copy.deepcopy(self.last_demand_decision) or {}
        if now - decision.get('at', 0) > 90 or decision.get('currentModel') != selection_key(
            raw.get('advertised_models')
        ):
            decision = {}
        pending = state.get('pending') or {}
        confirmation = state.get('demandProposal') or {}
        target = (
            pending.get('model')
            or state.get('requestedModel')
            or confirmation.get('model')
            or decision.get('target')
        )
        if state['mode'] == 'observe' and not target:
            phase = 'off'
        elif pending:
            phase = 'switching'
        elif reason_code(reason) == 'confirmation':
            phase = 'confirming'
        elif status == 'waiting':
            phase = 'waiting'
        else:
            phase = 'watching'
        self.decisions.record(
            live.get('account', ''),
            live.get('device', ''),
            now,
            state['mode'],
            selection_key(raw.get('advertised_models')),
            target,
            phase,
            reason,
            decision,
            confirmation,
        )

    def held_by_pair(self, now):
        """True while this Mac is in a Darkbloom two-Mac pair (darkbloom_pair): Darkbloom's cluster
        service runs it, so no Manager move, warm-up, Keep this Mac earning or restart is sent.
        The Manager line says who runs the Mac. A failed check never holds by itself."""
        watch = getattr(self, 'darkbloom_pair', None)
        if watch is None:
            return False
        try:
            watch.refresh(now)
            pair = watch.current(now)
        except Exception:
            log.exception('Darkbloom pair check failed')
            return False
        if not darkbloom_pair.holds(pair):
            return False
        with self.lock:
            self.status = 'waiting'
            self.detail = darkbloom_pair.summary(pair)
        return True

    def tick(self, now):
        try:
            self._tick(now)
        except Exception:
            with self.lock:
                self.status = 'waiting'
                self.detail = (
                    'Could not evaluate the Manager. Keeping the current model and retrying.'
                )
            raise
        finally:
            self.record_decision(now)

    def manual_trial_tick(self, now, settings, live):
        """Your trial with the Manager off ("Try X for 2 h", manual_selection.admit): once its
        time is up, or you ended it, queue the switch back to the model that was running, as a
        pick is queued (requestedModel): the same checks, holds and restart budget apply before
        it is sent. The trial is void when the Manager took over, another pick replaced it, or
        the serving model is no longer the trial's. True when the return was queued."""
        trial = settings.get('manualTrial')
        if not isinstance(trial, dict) or not trial.get('model'):
            return False
        if manager.active(settings) or settings['mode'] != 'observe':
            with self.lock:
                self.state.pop('manualTrial', None)
                self.save()
            return False
        if settings.get('pending') or settings.get('requestedModel'):
            return False  # its switch, or its return, is under way (switch_done finishes it)
        if trial.get('startedAt') is None:
            return False  # its switch is still under way (switch_done starts it)
        if settings.get('expectedModel') != trial['model'] or not trial.get('from'):
            with self.lock:
                self.state.pop('manualTrial', None)
                self.save()
            return False
        until = trial.get('until')
        # A return already queued (returnId) that an app restart dropped is queued again.
        if (
            not trial.get('ended')
            and not trial.get('returnId')
            and not (finite(until) and now >= until)
        ):
            return False
        name = manager.model_name(self, trial['model'])
        why = (
            'you ended it'
            if trial.get('ended')
            else 'its %s %s up'
            % (manager.hours_text(trial['hours']), 'is' if trial.get('hours') == 1 else 'are')
        )
        account, device = live.get('account') or settings.get('account'), live.get('device') or settings.get('device')
        then = trial.get('then')
        if then:
            # Beta 59's timed Manual (mode_confirm.py): where you said it goes next. Never under
            # Darkbloom Autopilot, never a Darkbloom you stopped: then it is over where it is.
            held = self.trial_then_held(now)
            if held:
                return self.trial_over_here(trial, now, why, held, account, device)
            if then == 'autopilot':
                return self.trial_then_autopilot(trial, now, why, account, device)
        back = trial['from']
        if then == 'manager':
            back = trial.get('returnTo') or self.trial_manager_home(settings, live, now)
            if not back or back == settings.get('expectedModel'):
                return self.trial_then_manager_now(trial, now, why, account, device)
        home = manager.model_name(self, back)
        # The model it goes back to must still be loadable (deleted, retired or no headroom
        # since): else the trial is over where it is, said once, and nothing waits forever.
        try:
            rows = self.candidates({}, {}, live, settings, manual=True)
        except Exception:
            log.exception('Trial return: candidates unavailable')
            rows = []
        row = next((r for r in rows if r.get('id') == back), None)
        if row is None or not row.get('available'):
            reason = (row or {}).get('reason') or 'it is no longer offered on this Mac'
            text = 'The trial of %s is over (%s), but %s can’t be loaded now (%s). %s stays.' % (
                name, why, home, str(reason).rstrip('.'), name,
            )
            if then == 'manager':
                # The Manager still comes on, as you asked; it works out home from here.
                return self.trial_then_manager_now(trial, now, why, account, device, text)
            with self.lock:
                self.state['manualResult'] = {
                    'id': trial.get('returnId') or str(uuid.uuid4()),
                    'model': trial['from'],
                    'at': now,
                    'status': 'failed',
                    'detail': text,
                    'session': None,
                }
                self.state['lastManualTrial'] = {**trial, 'endedAt': now, 'endReason': why}
                self.state.pop('manualTrial', None)
                self.status = 'observing'
                self.detail = text
                self.save()
            if account and device:
                self.store.event(account, device, now, 'trial-over', trial['model'], text)
            return False
        text = (
            'The trial of %s is over (%s): the Manager takes over with %s.' % (name, why, home)
            if then == 'manager'
            else 'The trial of %s is over (%s): going back to %s.' % (name, why, home)
        )
        request_id = str(uuid.uuid4())
        with self.lock:
            if self.state.get('mode') != 'observe':
                bloom_events.hint('return-home')  # only if it flips the mode (see pick)
            self.state.update(
                mode='observe',
                requestedModel=back,
                requestedKind='manual-trial-return',
                requestedAt=now,
                requestId=request_id,
                requestedSession=None,
                requestedLaunchSignature=None,
            )
            self.state['manualResult'] = {
                'id': request_id,
                'model': back,
                'at': now,
                'status': 'queued',
                'detail': text,
                'session': None,
            }
            # Kept (with its return's id) until the return lands: an app restart while it is
            # queued drops requestedModel, and the next tick queues it again.
            self.state['manualTrial'] = {
                **trial,
                'returnId': request_id,
                'endReason': why,
                **({'returnTo': back} if then == 'manager' else {}),
            }
            if then and not trial.get('returnId'):
                # Beta 59's timed run: its end is your scheduled switch (BK Guardian A): the
                # ladder stays quiet around it as around a mode change.
                self.state['modeChangedAt'] = now
            self.status = 'waiting'
            self.detail = text
            self.save()
        if account and device and not trial.get('returnId'):
            self.store.event(account, device, now, 'trial-over', trial['model'], text)
        return True

    # ---- beta 59: a timed Manual run's "Then" (mode_confirm.py) ----

    def trial_then_held(self, now):
        """Why a timed run's end sends nothing, else None: Darkbloom Autopilot owns the models,
        or Darkbloom is stopped (your Stop, or Darkbloom's Pause): never started by this."""
        try:
            refused = autopilot.refusal(self.autopilot_state())
        except Exception:
            refused = None
        if isinstance(refused, AutopilotOwns):
            return 'Darkbloom Autopilot is on'
        if self.service_disabled() is True:
            return 'Darkbloom is stopped'
        return None

    def trial_over_here(self, trial, now, why, reason, account, device, then=None):
        """The timed run ends where it is: nothing queued or sent, said once."""
        name = manager.model_name(self, trial['model'])
        text = 'The trial of %s is over (%s). %s, so %s stays.' % (name, why, reason, name)
        with self.lock:
            self.state['lastManualTrial'] = {**trial, 'endedAt': now, 'endReason': why}
            self.state.pop('manualTrial', None)
            self.state['manualResult'] = {
                'id': trial.get('returnId') or trial.get('id') or str(uuid.uuid4()),
                'model': trial['model'],
                'at': now,
                'status': 'unchanged',
                'detail': text,
                'session': None,
            }
            self.status = 'observing'
            self.detail = text
            self.save()
        if account and device:
            self.store.event(account, device, now, 'trial-over', trial['model'], text)
        return False

    def trial_manager_home(self, settings, live, now):
        """The model the Manager would hold now (ManagerControl.home), else None."""
        try:
            home = self.manager.home(settings, live, settings.get('expectedModel'), now)
        except Exception:
            log.exception('Timed run: the Manager’s home is unavailable')
            return None
        model = (home or {}).get('model') if isinstance(home, dict) else None
        return model if model and not manager.hold_error(model) else None

    def trial_then_manager_now(self, trial, now, why, account, device, text=None):
        """"Then: Manager" with nothing to switch (it would hold what runs, or works its home out
        itself): the Manager comes on now, as you asked (modeChangedAt: the ladder stays quiet)."""
        name = manager.model_name(self, trial['model'])
        text = text or 'The trial of %s is over (%s): the Manager takes over.' % (name, why)
        with self.lock:
            self.state['lastManualTrial'] = {**trial, 'endedAt': now, 'endReason': why}
            self.state.pop('manualTrial', None)
            bloom_events.hint('recovery')
            self.state['mode'] = 'demand'
            self.state['modeChangedAt'] = now
            self.status = 'optimizing'
            self.detail = text
            self.save()
        if account and device:
            self.store.event(account, device, now, 'trial-over', trial['model'], text)
        return False

    def trial_then_autopilot(self, trial, now, why, account, device):
        """"Then: Autopilot": Join, through the Autopilot card's own request (its checks, its one
        command, its receipts: an app restart in between sends nothing twice). Busy: tried again
        on a later tick. Refused: over where it is, with why."""
        view = getattr(self, 'autopilot_view', None)
        name = manager.model_name(self, trial['model'])
        if view is None:
            return self.trial_over_here(
                trial, now, why, 'Autopilot isn’t available on this Mac', account, device
            )
        request_id = str(uuid.uuid5(uuid.NAMESPACE_URL, 'bloomgauge-trial-autopilot:%s' % trial.get('id')))
        try:
            view.action({'action': 'enable', 'requestId': request_id}, 'mac')
        except manager.Busy:
            return False  # another command runs: the next tick tries again
        except Exception as error:
            reason = str(error).rstrip('.') or 'Autopilot couldn’t be joined'
            return self.trial_over_here(trial, now, why, reason, account, device)
        text = 'The trial of %s is over (%s): joining Darkbloom Autopilot.' % (name, why)
        with self.lock:
            self.state['lastManualTrial'] = {**trial, 'endedAt': now, 'endReason': why}
            self.state.pop('manualTrial', None)
            self.state['modeChangedAt'] = now
            self.detail = text
            self.save()
        if account and device:
            self.store.event(account, device, now, 'trial-over', trial['model'], text)
        return True

    def log_network_outage(self, account, device, now):
        """One activity-log line when a Darkbloom outage that concerns this Mac starts, and
        one when it ends (network_health.py; the stall ladder waits it out)."""
        health = self.network_health
        if health is None:
            return
        try:
            outage = health.outage(now)
            signal = health.signal(now) if outage else None
        except Exception:
            log.exception('Network health unavailable to the activity log')
            return
        logged = self.outage_logged.get((account, device))
        key = outage and (outage['scope'], outage['key'], outage['since'])
        if key and key != (logged or {}).get('key'):
            self.store.event(
                account,
                device,
                now,
                'network-outage',
                None,
                network_health.describe(outage, signal)
                + (
                    ' BloomGauge won’t restart the provider for it; moving to another model is still allowed.'
                    if outage['scope'] == 'model'
                    else ' Nothing to fix on this Mac: BloomGauge won’t restart the provider or switch models because of it.'
                ),
            )
            self.outage_logged[(account, device)] = {'key': key, 'since': outage['since']}
        elif not outage and logged:
            # "Is over" only on a real recovery. A problem that only went quiet (no fresh
            # readings on it, or its model left the list) or became the new normal says so;
            # one still open that no longer concerns this Mac waits for its end.
            scope, key, since = logged['key']
            try:
                status = getattr(health, 'status_of', lambda *a: 'recovered')(scope, key, since)
            except Exception:
                log.exception('Network health unavailable to the activity log')
                return
            if status == 'open':
                return
            began = network_health.clock_time(logged['since'])
            if status == 'recovered':
                kind, text = 'network-recovered', (
                    'The Darkbloom network problem that began at %s is over.' % began
                )
            elif status == 'expired':
                kind, text = 'network-untracked', (
                    'The Darkbloom network problem that began at %s has lasted %d hours: '
                    'BloomGauge takes it as the new normal and no longer holds restarts or '
                    'model switches for it.' % (began, network_health.MAX_SECONDS // 3600)
                )
            else:
                kind, text = 'network-untracked', (
                    'BloomGauge stopped tracking the Darkbloom network problem that began at %s: '
                    'there are no fresh readings on it, so it may not be over. BloomGauge no '
                    'longer holds restarts or model switches for it.' % began
                )
            self.store.event(account, device, now, kind, None, text)
            del self.outage_logged[(account, device)]

    def restore_drained(self, settings, live, raw, now):
        """Restart a provider that a failed start left drained, even while paused.

        Only after BloomGauge's own start failed, only once the drain has finished and
        stayed finished (a running start would have restarted within seconds), and
        only on the selection the provider is already configured for. Only while the
        drained process still runs (a `darkbloom stop` leaves a drained daemon-state behind
        when it exits) and its drain was BloomGauge's own (manager.drain_owner, Review A1).

        With the Manager off (Manual chosen after the failed move, Oct 24) also a drain that
        timed out, once the request it waited for has ended: its admission stays closed and
        launchd's restart-on-crash off until a start. The Manager's own watchdog repairs it
        while it is on. Until then the status says it reopens when the request ends.
        """
        failure = settings.get('lastSwitchFailure') or {}
        moved = manager.moved_by_bloomgauge(failure, now)  # its move, not your own pick

        def left(raw):
            return drained_idle(raw) or bool(
                moved
                and not manager.active(settings)
                and admission_failed(raw)
                and raw.get('inference_active') is False
            )

        recent = bool(
            failure.get('stage') == 'start'
            and failure.get('recovery') != 'restored'
            and not failure.get('drainedRestartAt')
            and finite(failure.get('at'))
            and 0 <= now - failure['at'] < DRAINED_RESTORE_WINDOW
            and not settings.get('pending')
            and not settings.get('heldPick')
            and live.get('account')
            and live.get('device')
            and (live.get('provider') or {}).get('online')
            and self.manager.repairable(raw)
        )
        eligible = recent and left(raw)
        with self.lock:
            if (
                recent
                and moved
                and not manager.active(settings)
                and admission_failed(raw)
                and raw.get('inference_active') is True
            ):
                self.detail = manager.drain_timed_out_text(
                    shown(self, failure.get('model')),
                    reopens=shown(self, raw.get('current_model')),
                )
            if not eligible:
                self.drained_since = None
                return False
            if self.drained_since is None:
                self.drained_since = now
            if now - self.drained_since < DRAINED_RESTORE_SECONDS:
                return False
        if not self.command_lock.acquire(blocking=False):
            return False
        try:
            selection, options, environment = self.read_options()
            latest = self.read_state()
            if (
                not left(latest)
                or not same_selection(latest, selection)
                or not self.manager.repairable(latest)
            ):
                return False
            # Darkbloom Autopilot (enrolled, or a command running) or 0.9.15: nothing is sent.
            refused = autopilot.refusal(self.autopilot_state(latest, options))
            if refused is not None:
                with self.lock:
                    self.detail = DRAINED_LEFT + str(refused)
                return False
            with self.lock:
                if self.state.get('pending') or self.state.get('lastSwitchFailure') != failure:
                    return False
                # The restart budget, before the one attempt is used (a refusal keeps it).
                refused = self.guardian_check(
                    'optimizer.restore-drained',
                    'recovery',
                    'Darkbloom was left drained after the failed switch and serves nothing.',
                    target=selection,
                    raw=latest,
                    record=True,
                    down=True,
                )
                if refused:
                    self.detail = 'Darkbloom was left drained after the failed switch. ' + refused
                    return False
                # One attempt per failure, recorded before it runs.
                failure = self.state['lastSwitchFailure'] = {**failure, 'drainedRestartAt': now}
                self.drained_since = None
                self.save()
            try:
                # A plain `darkbloom restart` while Darkbloom serves every downloaded model by
                # its own setting (B52: `--model` would make that a fixed list).
                self.restart_same(
                    selection, options, environment, 'optimizer.restore-drained',
                    'Darkbloom was left drained after the failed switch', raw=latest,
                )  # fmt: skip
                restarted = True
            except REFUSED as error:
                # Refused before anything was sent: no failure event; the attempt is not used.
                with self.lock:
                    if (self.state.get('lastSwitchFailure') or {}).get('drainedRestartAt') == now:
                        self.state['lastSwitchFailure'] = {
                            k: v for k, v in failure.items() if k != 'drainedRestartAt'
                        }
                        self.save()
                    self.detail = DRAINED_LEFT + str(error)
                return False
            except Exception:
                log.exception('Could not restart a drained provider')
                restarted = False
            detail = (
                'Darkbloom was left drained after the failed switch and served no work. Restarted '
                + shown(self, selection)
                + (
                    '. Automatic control continues.'
                    if manager.active(settings)
                    else '. Automatic switching stays paused.'
                )
                if restarted
                else 'Darkbloom was left drained after the failed switch, and restarting '
                + shown(self, selection)
                + ' failed. Pick a model in the model controls to start it again.'
            )
            with self.lock:
                if restarted and self.state.get('lastSwitchFailure') == failure:
                    # Existing values only: diagnostics and the report site validate them.
                    self.state['lastSwitchFailure'] = {
                        **failure,
                        'recovery': 'restored',
                        'recoveryCode': 'restored',
                    }
                    self.save()
                self.detail = detail
            self.store.event(
                live['account'],
                live['device'],
                now,
                'recovered' if restarted else 'failed',
                selection,
                detail,
            )
            return True
        finally:
            self.command_lock.release()

    def held_by_pause(self):
        """True while a pause on battery or a Darkbloom add-on holds Darkbloom (guardian_pause
        holds()): _tick runs tick_paused then, and a held minute is not warm time whatever the
        daemon still reports, so the estimates' warm minutes (opt_ready_minutes) skip it. No pause
        feature, or one that can't answer, reads as not held: Darkbloom goes on being looked after."""
        pause = getattr(self, 'pause_on_battery', None)
        try:
            return bool(pause is not None and pause.holds())
        except Exception:
            log.debug('Pause on battery could not say whether it holds Darkbloom', exc_info=True)
            return False

    def tick_paused(self, now):
        """A pause on battery stands (guardian_pause): this tick loads, switches and restarts
        nothing, so nothing fights the pause. Only what observes goes on: the service record, the
        restart budget's clock and the Guardian's scope, which says why Darkbloom isn't serving.
        The Manager's dark clock stays off: a paused Mac is not a dark one."""
        with self.lock:
            settings = copy.deepcopy(self.state)
            live = copy.deepcopy(self.live) or {}
            raw = copy.deepcopy(self.raw)
        serving_now.note_service(raw, now)
        mc = self.manager
        mc.dark_since = mc.dark_text = mc.offline_since = None
        if self.guardian_budget is not None:
            try:
                self.guardian_budget.observe(now, raw, live.get('account') or settings.get('account'))
            except Exception:
                log.exception('Restart budget observation failed')
        guardian = getattr(self, 'guardian', None)
        if guardian is not None:
            try:
                guardian.tick(now, settings, live, raw)
            except Exception:
                log.exception('Keep this Mac earning failed')

    def _tick(self, now):
        usage = getattr(self, 'manager_usage', None)
        if usage is not None:  # before note_mode: a waiting hint is still there to read
            usage.note(self.state, self.held_by_pause(), now)
        bloom_events.note_mode(self.state.get('mode'))
        self.manager.clock_tick(now)
        if not manager.active(self.state):
            # The Manager is off, so its watchdog no longer runs: a "has not been ready since ...
            # BloomGauge restores ..." line it left (manager.say) would stay frozen, deadline and
            # all, while the Mac serves (Andrew's Mac, Dec 4: 8:32 AM line still up at 4:25 PM).
            self.clear_manager_wait()
        with self.lock:
            if self.update_guard.active():
                return
        if self.held_by_pair(now):
            return
        if self.held_by_pause():
            return self.tick_paused(now)
        warming = self.tick_prewarm(now)
        with self.lock:
            settings = copy.deepcopy(self.state)
            live = copy.deepcopy(self.live) or {}
            raw = copy.deepcopy(self.raw)
            # The gentle retry of a pick or trial (short_load_retry) keeps the failed-load watch
            # open past its 10 minutes until it is decided, so a failed retry still goes back.
            retry = settings.get('loadRetry') if isinstance(settings.get('loadRetry'), dict) else {}
            retrying = bool(
                str(retry.get('key') or '').startswith('pick:')  # a trial's is the Manager's
                and retry.get('status') in ('waiting', 'running', 'failed')
                and finite(retry.get('at'))
                and 0 <= now - retry['at'] < LOAD_RETRY_WATCH_SECONDS
            )
            watched = now - settings.get('lastSwitchAt', 0) < 600 or retrying
        serving_now.note_service(raw, now)
        self.trial_under_autopilot(now, raw)
        with self.lock:
            watch_manual = (
                settings['mode'] == 'observe'
                and settings.get('manualResult', {}).get('status') == 'completed'
                and watched
            )
        self.follow_waiting_key(now)
        try:
            if self.auto_force_tick(now, raw):
                return
        except Exception:
            log.exception('Automatic Force restart check failed')
        if self.guardian_budget is not None:
            try:  # Darkbloom's version, the health clock, restart outcomes (guardian_budget)
                account = live.get('account') or settings.get('account')
                self.guardian_budget.observe(now, raw, account)
            except Exception:
                log.exception('Restart budget observation failed')
        try:  # B15: get a session BloomGauge just started measured by Darkbloom at once
            self.switch_probe(now, settings, live, raw)
        except Exception:
            log.exception('Switch test request failed')
        try:  # your pick of the model serving, held until the request Darkbloom finishes ends
            if self.manual_selection.held_tick(now):
                return
        except Exception:
            log.exception('Held pick check failed')
        if self.restore_drained(settings, live, raw, now):
            return
        # Keep my model loaded (G2) before Keep this Mac earning (G1), which owns the rest of a
        # Manual tick: its one restart goes through the restart budget, whose G1 scope holds
        # it under Autopilot or a stop (guardian_idle.KeepLoaded.hold, run_restart).
        keep = getattr(self, 'keep_loaded', None)
        if keep is not None and keep.tick(settings, live, raw, now):
            return  # it restarted Darkbloom so the saved idle policy applies
        if live.get('account') and live.get('device'):
            self.log_network_outage(live['account'], live['device'], now)
        # Your trial with the Manager off: its time up (or Go back now) queues the switch back
        # before Keep this Mac earning takes the rest of a Manual tick; it yields to the queued
        # pick, as to any pick, and the dispatch below sends it through the usual checks.
        if self.manual_trial_tick(now, settings, live):
            return
        guardian = getattr(self, 'guardian', None)
        if guardian is not None:
            try:
                if guardian.tick(now, settings, live, raw, watch_manual):
                    return  # it kept the owner's model running, or held for a stop or Autopilot
            except Exception:
                log.exception('Keep this Mac earning failed')  # the tick goes on as before
        with self.lock:
            if settings.get('pending') or (
                settings['mode'] == 'observe'
                and not settings.get('requestedModel')
                and not watch_manual
            ):
                return
        account = live.get('account', '')
        device = live.get('device', '')
        if not live or not raw or not account or not device:
            with self.lock:
                self.status = 'waiting'
                self.detail = 'Waiting for the first complete account and provider readings. The saved test schedule is preserved.'
            return
        if account != settings.get('account') or device != settings.get('device'):
            if account == settings.get('account') and manager.active(settings):
                # Same account, new Darkbloom device key: hold, re-verify, then continue.
                return self.manager.device_changed(now, settings, account, device)
            if account == settings.get('account') and settings['mode'] == 'observe':
                # Manual, watching a pick that restarted Darkbloom with a new device key: there
                # is nothing to pause (it was paused every tick, with an event each time). Keep
                # the new key once the roster matches it, as the manager does.
                with self.lock:
                    if (
                        self.device_identity_ok
                        and self.identity_device == device
                        and 0 <= now - self.identity_at < 180
                        and self.state.get('device') == settings.get('device')
                    ):
                        self.state['device'] = device
                        self.save()
                return
            detail = (
                'This Mac is signed in to a different Darkbloom account, so automatic control is off. Turn it on again to run it for this account.'
                if account != settings.get('account')
                else 'The account or device identity changed. Automatic switching is paused.'
            )
            self.pause_internal(detail)
            # The event is what the Off card shows as the reason, after a restart too.
            self.store.event(account, device, now, 'paused', settings.get('expectedModel'), detail)
            return
        managed = manager.active(settings)
        if not managed and runs_manual_set(settings, raw):
            # Your Manual set, as you started it: nothing changed outside the dashboard, so no
            # pause (and no state save each tick). The Guardian keeps it running
            # (guardian_modes.keep_set); a set of 3+ never reaches read_options' error.
            with self.lock:
                self.status = 'observing'
                self.detail = 'Manual: your %d models are running.' % len(settings['manualSet']['models'])
            return
        try:
            current, current_options, current_environment = self.read_options()
        except Exception:
            if managed:
                with self.lock:
                    self.status = 'waiting'
                    self.detail = 'The provider launch settings are unreadable or unsupported right now. The manager holds and rechecks; nothing is switched.'
                if live.get('provider', {}).get('online'):
                    # The watchdog keeps watching readiness: it reports a dark Mac, and its
                    # restore (which reads the settings again) waits until they can be read.
                    self.manager.tick(
                        now,
                        settings,
                        live,
                        raw,
                        selection_key(raw.get('advertised_models'))
                        or settings.get('expectedModel'),
                        [],
                        {},
                    )
                return
            return self.pause_internal(
                'The provider launch settings changed or are unavailable. Automatic switching is paused.'
            )
        if (
            not managed
            and settings.get('requestedModel')
            and current
            and settings.get('expectedModel') is None
            and runs_manual_set(settings, raw, queued=True)
        ):
            # A pick queued from your running Manual set (run_set records no expected model):
            # the set is what you started, not an outside change, so the pick goes ahead below.
            settings['expectedModel'] = current
        if current != settings.get('expectedModel') or (
            live.get('provider', {}).get('online') and not same_selection(raw, current)
        ):
            if managed:
                # Adopt what serves; a stopped or unreadable selection still gets the watchdog.
                if not self.manager.external(now, settings, live, raw, current):
                    self.manager.tick(
                        now, settings, live, raw, current, current_options, current_environment
                    )
                return
            return self.pause_internal(
                'You changed the serving models outside the dashboard. Automatic switching is paused.'
            )
        if (
            settings.get('requestedModel')
            and settings.get('requestedKind') == 'manual'
            and (
                (
                    settings.get('requestedSession')
                    and settings['requestedSession'] != session_key(raw)
                )
                or (
                    settings.get('requestedLaunchSignature')
                    and settings['requestedLaunchSignature']
                    != launch_signature(current_options, current_environment)
                )
            )
        ):
            resume = (settings.get('manager') or {}).get('resume') or {}
            self.pause_internal(
                'The provider session or launch settings changed while the switch was queued. Refresh and select the model again.'
            )
            if resume and resume.get('id') == settings.get('requestId'):
                with self.lock:
                    bloom_events.hint('pick-done')
                    self.state['mode'] = 'demand'  # the pick was cancelled; the manager resumes
                    self.save()
            return
        if warming:
            return
        failure = raw.get('last_model_load_error') or {}
        if (
            (settings['mode'] != 'observe' or watch_manual)
            and settings.get('rollbackModel')
            and failure.get('model') in members(current)
            and finite(failure.get('at'))
            and failure['at'] >= settings.get('lastSwitchAt', now)
            and watched
            and failure.get('model') not in raw.get('warm_models', [])
        ):
            # Slightly short of memory (<= 1 GB): one more load after a minute first, for your
            # pick in Off or your trial (short_load_retry; exactly one per pick or trial).
            trip = (settings.get('manager') or {}).get('excursion')
            key = (
                manager.trial_key(trip)
                if managed and manager.is_trial(trip) and trip.get('target') == current
                else 'pick:%s' % settings['manualResult'].get('id')
                if not managed and watch_manual and settings['manualResult'].get('id')
                else None
            )
            if key and self.short_load_retry(key, current, raw, now) == 'wait':
                with self.lock:
                    due = (self.state.get('loadRetry') or {}).get('due')
                    self.status = 'waiting'
                    self.detail = manager.retry_wait_text(self, raw, current, due)
                return
            if managed:
                self.store.event(
                    account,
                    device,
                    now,
                    'load-failed',
                    current,
                    'Darkbloom reported a model-load failure after reconnecting. The manager restores the previous model unless it recovers.',
                )
                return self.manager.load_failed(now, settings, current)
            # Your pick in Off mode couldn't load again: BloomGauge goes back to the model that
            # was running (the safety net Off keeps), and says so in one sentence with
            # Darkbloom's own figures (Andrew, Oct 2: "Qwen 3.8 couldn't reload (needed 24.7 GB,
            # 24.6 GB free), so BloomGauge went back to Gemma 4 26B.").
            note = (
                manager.load_failure_text(
                    self,
                    raw,
                    current,
                    settings['rollbackModel'],
                    retried=self.retry_outcome(key, current) if key else None,
                )
                if watch_manual
                else None
            )
            self.store.event(
                account,
                device,
                now,
                'load-failed',
                current,
                note
                or 'Darkbloom reported a model-load failure after reconnecting. Pausing the experiment and requesting the previous model.',
            )
            with self.lock:
                bloom_events.hint('recovery')
                self.state.update(
                    mode='observe',
                    requestedModel=settings['rollbackModel'],
                    requestedKind='manual-recovery' if watch_manual else 'restore',
                    requestedAt=now,
                )
                self.state.pop('rollbackModel', None)
                self.status = 'waiting'
                self.detail = (
                    note.replace('went back to', 'is going back to')
                    if note
                    else 'The model failed to load after reconnecting. Restore requested; check memory and cache if recovery also fails.'
                )
                if watch_manual:
                    self.state['requestId'] = settings['manualResult']['id']
                    self.state['manualResult'] = {
                        **settings['manualResult'],
                        'status': 'recovering',
                        'detail': self.detail,
                    }
                    # Kept for the result once the model that was running is back.
                    self.state['recoveryNote'] = {
                        'id': settings['manualResult']['id'],
                        'model': current,
                        'back': settings['rollbackModel'],
                        'text': note,
                        'at': now,
                    }
                self.save()
            return
        if settings['mode'] == 'observe' and not settings.get('requestedModel'):
            return
        if managed and self.manager.tick(
            now, settings, live, raw, current, current_options, current_environment
        ):
            return
        manual_pick = (settings.get('requestedKind') or '').startswith('manual')
        reason = self.wait_reason(live, now, manual_pick, move='manual' if manual_pick else None)
        home = ((settings.get('manager') or {}).get('home') or {}).get('model')
        if (
            reason
            and managed
            and not settings.get('requestedModel')
            and not self.wait_reason(live, now, move='home', target=home)
        ):
            # Only a check for voluntary moves failed: the manager may still return home.
            return self.tick_demand(
                now, settings, live, raw, current, current_options, current_environment, reason
            )
        if reason:
            return self.wait_for(reason, settings, raw, now)
        if settings['mode'] == 'demand':
            return self.tick_demand(
                now, settings, live, raw, current, current_options, current_environment
            )
        # Past the Manager, only a deliberate target is left: a manual pick or a restore.
        target = settings.get('requestedModel')
        verify_runtime = bool(
            target
            and settings.get('requestedKind') == 'manual'
            and settings.get('requestedVerifyRuntime') is True
        )
        if target:
            # Keep the same supported-model and pair configuration screening.
            candidates = self.candidates({}, {}, live, settings, manual=verify_runtime)
            available = {m['id']: m for m in candidates if m['available']}
            if len(members(target)) == 2 and self.selection_budget(target, live, raw):
                available[target] = {'id': target}
        detail = (
            'Following your manual model selection.'
            if settings.get('requestedKind') == 'manual'
            else 'Restoring the previous model.'
        )
        with self.lock:
            self.detail = detail
            self.status = 'optimizing'
        if (
            not target
            or target == current
            and not self.manual_selection.endpoint_setup_allowed(current_options)
        ):
            with self.lock:
                self.proposal = None
                if settings.get('requestedModel'):
                    self.state.update(requestedModel=None, requestedKind=None, requestId=None)
                    self.save()
                    self.status = 'observing'
            return
        if target not in available:
            with self.lock:
                self.status = 'waiting'
                self.detail = (
                    'The scheduled model is no longer eligible. Keeping the current model.'
                )
            return
        budget = (
            self.selection_budget(target, live, raw, manual=True)
            if verify_runtime
            else self.selection_budget(target, live, raw)
        )
        override = bool(
            settings.get('requestedModel')
            and settings.get('requestId')
            and settings.get('requestedMemoryOverride') == settings.get('requestId')
        )
        if not budget or (budget['afterUnloadGB'] < budget['requiredGB'] and not override):
            with self.lock:
                self.status = 'waiting'
                self.detail = 'Not enough available memory for the next model, including memory released by unloading. Waiting for memory to free up; see Memory & cache below.'
                self.proposal = None
            return
        with self.lock:
            if self.update_guard.active():
                return
            # A pick still waiting when a battery pause comes due is dropped, not sent late.
            if settings.get('requestedKind') == 'manual' and self.drop_pick_for_pause(settings):
                return
            # Your pick that goes by `darkbloom switch` waits for a quiet moment, but only until
            # the request in flight is longer than this model's long-request line.
            forced_after = None
            hung = False
            if (
                settings.get('requestedKind') == 'manual'
                and target != current
                and self.manual_live(raw, current, target, current_options, verify_runtime)
            ):
                wait, forced_after = serving_now.manual_switch_wait(self, raw, now, target=target)
                # A request that stuck() proves hung will not finish inside a live switch's 5-minute
                # drain, so that switch would time out twice (admission closed meanwhile) and then
                # be restored by a restart. The pick restarts at once instead, as it did before
                # 1.65. Darkbloom's restart still drains accepted requests, so it too waits for the
                # hung one until the auto-force ladder (serving_now.auto_force_seconds) ends it.
                hung = bool(forced_after) and serving_now.request_hung(self, raw, now)
                if wait:
                    self.status = 'waiting'
                    self.detail = wait
                    self.proposal = None
                    result = self.state.get('manualResult')
                    if (
                        isinstance(result, dict)
                        and result.get('id') == settings.get('requestId')
                        and result.get('status') == 'queued'
                    ):
                        result['detail'] = wait
                    return
            idle_ready = self.idle_since is not None and now - self.idle_since >= 12
            timeout_due = manual_pause_due(settings, now)
            # A draining start finishes accepted requests itself, so there is no
            # need to wait for an idle moment that may not come.
            if not idle_ready and not timeout_due and not graceful_drain(raw):
                self.status = 'waiting'
                self.detail = (
                    'Waiting for an idle period. After five minutes queued, BloomGauge will pause the provider and switch; active requests may be interrupted.'
                    if manual_pause_at(settings) is not None
                    else 'Waiting for an idle period before restarting with the next model.'
                )
                return
            if any(
                self.state.get(k) != settings.get(k)
                for k in (
                    'mode',
                    'requestedModel',
                    'requestedKind',
                    'requestId',
                    'requestedAt',
                    'requestedVerifyRuntime',
                )
            ):
                return
            # The restart budget: a restore after a failed load is a repair. A manual pick is
            # never held.
            if settings.get('requestedKind') == 'restore':
                refused = self.guardian_check(
                    'optimizer.restore', 'recovery', detail, target=target, raw=raw, down=True
                )
                if not refused:
                    # Darkbloom Autopilot or 0.9.15: a restore waits (no switch worker, no
                    # event); a manual pick goes on to switch(), which answers it with the code.
                    autopilot_refusal = autopilot.refusal(
                        self.autopilot_state(raw, current_options)
                    )
                    refused = str(autopilot_refusal) if autopilot_refusal is not None else None
                if refused:
                    self.status = 'waiting'
                    self.detail = refused
                    return
            self.state['pending'] = {
                'model': target,
                'previous': current,
                'at': now,
                'kind': settings.get('requestedKind'),
                'requestId': settings.get('requestId'),
                'requestedAt': settings.get('requestedAt'),
                'afterIdleTimeout': timeout_due,
                **({'liveForcedAfter': round(forced_after)} if forced_after else {}),
                **({'liveHung': True} if forced_after and hung else {}),
                'session': session_key(raw),
                'launchSignature': launch_signature(current_options, current_environment),
                'verifyRuntime': verify_runtime,
                'selectionAction': (settings.get('selectionRequest') or {}).get('id')
                == settings.get('requestId')
                and bool(settings.get('requestId')),
            }
            self.save()
            self.status = 'switching'
            self.detail = (
                'Five-minute idle wait reached. Pausing the provider, switching models, then pre-warming and checking readiness.'
                if timeout_due
                else 'Switching models, pre-warming the selected model, and checking readiness.'
            )
            self.worker = threading.Thread(
                target=self.switch, args=(current, target, account, device), daemon=False
            )
            self.worker.start()

    def expect_test_job(self, raw, served=True):
        """B15's test request in this provider session: the daemon counts it as a served request,
        so observe() leaves one job out of what it records, for TEST_JOB_SECONDS. `served=False`
        withdraws it (the request failed)."""
        key = (raw.get('started_at'), raw.get('pid'))
        with self.lock:
            own = self.test_jobs if self.test_jobs.get('session') == key else {'session': key}
            own['count'] = max(0, (own.get('count') or 0) + (1 if served else -1))
            own['until'] = time.time() + TEST_JOB_SECONDS
            self.test_jobs = own

    def switch_probe(self, now, settings, live, raw):
        """B15: right after BloomGauge's own start (a switch, a restore, a restart: any mode) is
        warm and trusted, send exactly one self-routed test request (the stall ladder's probe,
        stall_control.StallControl.nudge: a unique start, a local request without an API key) so
        Darkbloom measures the new session at once; it routes deadline traffic only to Macs it
        measured in the last 2 minutes (PR #1230). Once per session (state 'switchProbe'), never
        repeated, never a keep-alive; recorded as a 'switch-probe' event. True when sent."""
        account, device = live.get('account'), live.get('device')
        if not account or not device or not raw or settings.get('pending'):
            return False
        key = switch_probe_due(settings, raw, now, getattr(self, 'launched_at', None))
        if not key or not manager.loaded(raw, now)[0] or not self.tracking(raw, now)['counting']:
            return False
        stall = self.stall
        if stall.nudging or not stall.may_reach_real():
            return False  # the ladder's request is in flight (try next tick), or a test's stand-in
        model = members(selection_key(raw.get('advertised_models')))[0]
        try:
            options = self.read_options()[1]
        except Exception:
            options = []
        with self.lock:
            probed = (self.state.get('switchProbe') or {}).get('session') == key
            if self.state.get('pending') or probed:
                return False
            self.state['switchProbe'] = {'session': key, 'at': now, 'model': model}
            self.save()
        return bool(stall.start_nudge(account, device, model, raw, options, kind=SWITCH_PROBE_KIND))

    def wait_for(self, reason, settings, raw, now):
        """Hold with `reason`. A passing freshness gap keeps the demand confirmation."""
        with self.lock:
            self.status = 'waiting'
            self.detail = reason
            self.proposal = None
            previous = self.state.get('demandProposal')
            transient = reason in (
                'Waiting for fresh local readings.',
                'Waiting for current earnings before changing models.',
                'Network demand is stale. Keeping the current model.',
                'Waiting for current hardware readings.',
            )
            retained = (
                pause_confirmation(previous, self.confirmation_scope(self.state, raw), now, reason)
                if settings['mode'] == 'demand' and transient
                else None
            )
            if retained != previous:
                if retained:
                    self.state['demandProposal'] = retained
                else:
                    self.state.pop('demandProposal', None)
                self.save()

    def tick_demand(self, now, settings, live, raw, current, options, environment, blocked=None):
        """Confirm successive source observations, then use the guarded switch path.

        `blocked`: a check only voluntary moves need failed (earnings or network feed, catalog
        age, the 95 °C line, battery power). The manager's return home still goes ahead; any
        other decision waits with that reason."""
        if not blocked:
            try:
                if self.stall.tick(now, settings, live, raw, current, options, environment):
                    return
            except Exception:
                log.exception('Stall recovery tick failed')
                # Stall recovery is an extra; a failure there never blocks demand following.
                pass
        decision = self.demand_decision(now, settings, live, raw)
        target = decision['target']
        rules = decision['policy']
        managed = bool((decision.get('manager') or {}).get('active'))
        # A return home (or the end of an excursion) uses no demand data: no confirmation,
        # fresh feeds or minimum run, and the model it leaves need not count (it may be
        # resting after Darkbloom's idle unload). Measuring and leaving home still need it.
        home_return = managed and decision.get('kind') == 'home' and bool(target)
        if blocked and home_return:
            blocked = self.wait_reason(live, now, move='home', target=target)
        if blocked:
            return self.wait_for(blocked, settings, raw, now)
        with self.lock:
            self.last_demand_decision = copy.deepcopy(decision)
        self.live_projection.record(decision, settings, live, raw)
        if managed and self.tracking(raw, now, cleared=False)['counting']:
            self.manager.remember(decision, now)
        if not self.tracking(raw, now, cleared=False)['counting'] and not home_return:
            target = None
            decision['reason'] = (
                managed and self.manager.resting_note(raw, current, options, now)
            ) or 'Waiting for verified warm readiness before the Manager moves.'
        with self.lock:
            if self.update_guard.active():
                return
            if (
                self.state['mode'] != 'demand'
                or self.state.get('pending')
                or self.state.get('demandPolicy') != settings.get('demandPolicy')
            ):
                return
            self.detail = decision['reason']
            self.status = 'optimizing'
            if home_return:
                self.state.pop('demandProposal', None)
                self.next_switch = now
                if self.voluntary_held(
                    now, 'manager.home', target, raw, decision, True, self.home_by_person()
                ):
                    return
                return self.dispatch_demand(
                    now, target, decision, live, raw, current, options, environment
                )
            if not target or decision.get('controlError'):
                if self.state.pop('demandProposal', None):
                    self.save()
                return
            # Manager moves confirm on steady ticks (demand_confirmation), not paid evidence.
            proposal = advance_confirmation(
                self.state.get('demandProposal') or {},
                target,
                decision['sourceAt'],
                self.confirmation_scope(self.state, raw),
                now,
                rules['confirmationMinutes'] * 60,
                decision['reason'],
            )
            if not proposal:
                if self.state.pop('demandProposal', None):
                    self.save()
                self.status = 'waiting'
                self.detail = 'Waiting for a fresh qualified demand observation.'
                return
            if proposal != self.state.get('demandProposal'):
                self.state['demandProposal'] = proposal
                self.save()
            self.next_switch = max(
                settings.get('lastSwitchAt', 0) + rules['minRunMinutes'] * 60,
                now + max(0, rules['confirmationMinutes'] * 60 - proposal['seconds']),
            )
            # The retry of a move deferred before its command was confirmed before that try: it
            # goes at its next try, not after confirming afresh (Nov 4: each retry of a held live
            # switch sat 5 more minutes, past the card's "next try").
            if not self.deferred_retry(target, now) and (
                proposal['seconds'] < rules['confirmationMinutes'] * 60
                or proposal['samples'] < rules['confirmationMinutes'] + 1
            ):
                self.detail = decision['reason'] + (
                    ' Confirming for %d minutes before switching.' % rules['confirmationMinutes']
                )
                return
            if now - settings.get('lastSwitchAt', 0) < rules['minRunMinutes'] * 60:
                self.detail = decision['reason'] + (
                    ' Waiting for the %d-minute minimum run to finish.' % rules['minRunMinutes']
                )
                self.state['demandProposal']['reason'] = self.detail
                self.save()
                return
            who = 'manager.' + str(decision.get('kind') or 'excursion')
            proposal_kind = ((decision.get('manager') or {}).get('proposal') or {}).get('kind')
            if proposal_kind == switch_rules.KIND:
                who = 'manager.rule'  # your switch rule's trip: the same budget and its gates
            if self.voluntary_held(now, who, target, raw, decision):
                return
            self.dispatch_demand(now, target, decision, live, raw, current, options, environment)

    def deferred_retry(self, target, now):
        """The Manager's move to `target` is the retry of one deferred before its command
        (manager.switch_deferred: nothing was sent) and its retry time has come, within
        DEFERRED_CONFIRMED_SECONDS of the deferral. Caller holds the lock."""
        m = self.state.get('manager') if isinstance(self.state.get('manager'), dict) else {}
        last = m.get('deferred') if isinstance(m.get('deferred'), dict) else {}
        retry = m.get('retryAt')
        return bool(
            target
            and manager.active(self.state)
            and last.get('model') == target
            and finite(last.get('at'))
            and 0 <= now - last['at'] <= DEFERRED_CONFIRMED_SECONDS
            and not (finite(retry) and retry > now)
        )

    def voluntary_held(self, now, who, target, raw, decision, returning=False, person=False):
        """A demand move the restart budget or settlement timing holds (caller holds the lock):
        say why, and when it goes (guardian_hold). True when held."""
        hold = self.guardian_hold(
            now, who, target, raw, decision.get('reason') or '', returning, person
        )
        if not hold:
            return False
        text, until = hold
        self.detail = ((decision.get('reason') or '') + ' ' + text).strip()
        if until:
            self.next_switch = until
        else:
            self.status = 'waiting'
        return True

    def home_by_person(self):
        """The Manager is taking the Mac home because you ended its trial or rule trip (End now,
        Go back now: manager.end_excursion_now, endCode 'ended'). Caller holds the lock."""
        m = self.state.get('manager') if isinstance(self.state.get('manager'), dict) else {}
        trip = m.get('excursion')
        return isinstance(trip, dict) and trip.get('endCode') == 'ended'

    def dispatch_demand(self, now, target, decision, live, raw, current, options, environment):
        """Start a demand move in the worker (caller holds the lock)."""
        serving_now.quiet_release(self)  # a retry of this move waits afresh for what runs then
        home_return = decision.get('kind') == 'home' and bool(
            (decision.get('manager') or {}).get('active')
        )
        self.demand_preflight = {
            'at': now,
            'target': target,
            'session': session_key(raw),
            'raw': copy.deepcopy(raw),
            'pulse': copy.deepcopy(live.get('pulse')),
            'providerSession': copy.deepcopy(live.get('provider', {}).get('session')),
            'activity': copy.deepcopy(decision.get('activity')),
        }
        self.state['pending'] = {
            'model': target,
            'previous': current,
            'at': now,
            'kind': 'demand',
            'afterIdleTimeout': False,
            'demandKind': decision.get('kind', 'earnings'),
            'session': session_key(raw),
            'launchSignature': launch_signature(options, environment),
            **({'byPerson': True} if home_return and self.home_by_person() else {}),
        }
        self.save()
        self.status = 'switching'
        self.detail = (
            decision['reason'] + ' Rechecking readings and memory before switching.'
            if home_return
            else 'Rechecking the confirmed demand opportunity and memory before switching and pre-warming.'
        )
        self.worker = threading.Thread(
            target=self.switch,
            args=(current, target, live['account'], live['device']),
            daemon=False,
        )
        self.worker.start()

    def dispatch_stall_restart(self, now, live, raw, current, options, environment, result):
        """Restart the provider on the same model through the guarded switch path."""
        with self.lock:
            if (
                self.update_guard.active()
                or self.state['mode'] != 'demand'
                or self.state.get('pending')
                or self.state.get('requestedModel')
                or len(members(current)) != 1
            ):
                return False
            # A repair of a Mac no paid work reaches: it counts against the one shared budget's
            # caps (3 an hour, 6 a day), with no pass for a Mac that is down (BK Main, Sep 29:
            # G4's original rule). B23's (a Mac Darkbloom pays no base reward) is one of them.
            base = result.get('trigger') == 'base'
            # The restart you asked for is yours (beta 54): 'manual' in the budget, never refused
            # by its caps or back-off; its safety gates still hold it (RestartBudget.decide).
            user = result.get('trigger') == 'user'
            refused = self.guardian_check(
                'stall.restart',
                'manual' if user else 'recovery',
                result.get('reason') or '',
                target=current,
                raw=raw,
                down=False,
                **({'person': True} if user else {}),
            )
            if refused:
                self.detail = refused
                self.stall.held(now, refused)  # the ladder's status says why
                return False
            self.demand_preflight = {
                'at': now,
                'target': current,
                'session': session_key(raw),
                'raw': copy.deepcopy(raw),
                'pulse': copy.deepcopy(live.get('pulse')),
                'providerSession': copy.deepcopy(live.get('provider', {}).get('session')),
                'activity': None,
            }
            self.state['pending'] = {
                'model': current,
                'previous': current,
                'at': now,
                'kind': 'demand',
                'afterIdleTimeout': False,
                'demandKind': 'stall-restart',
                **({'stallTrigger': 'base'} if base else {}),
                # You asked for it (Why not earning?, StallControl.ask_restart): the same path.
                **({'stallTrigger': 'user'} if result.get('trigger') == 'user' else {}),
                'session': session_key(raw),
                'launchSignature': launch_signature(options, environment),
            }
            self.state.pop('demandProposal', None)
            self.save()
            self.status = 'switching'
            self.detail = result['reason']
            self.worker = threading.Thread(
                target=self.switch,
                args=(current, current, live['account'], live['device']),
                daemon=False,
            )
            self.worker.start()
        return True

    def warmup_snapshot(self):
        with self.lock:
            raw = copy.deepcopy(self.raw)
            result = copy.deepcopy(self.warmup)
            own = own_change(self)
        if result.get('session') != session_key(raw):
            # No warm-up result for this session: Darkbloom's own reading, never stored in
            # self.warmup (optimizer_control.outside_warmup); while BloomGauge's own change is
            # under way its check follows, so it waits as before.
            view = (
                {'status': 'waiting', 'detail': UNCHECKED}
                if own
                else outside_warmup(
                    raw,
                    selection_key(raw.get('advertised_models')) or raw.get('current_model'),
                    time.time(),
                )
            )
            return {**view, 'model': raw.get('current_model')}
        result.pop('session', None)
        if result.get('status') == 'ready' and not all(
            m in raw.get('warm_models', []) for m in members(result.get('model'))
        ):
            result.update(
                status='cold',
                detail='Darkbloom unloaded a model after warm-up. Its idle-memory policy is preserved.',
            )
        if time.time() - raw.get('written_at', 0) > 15:
            result.update(status='waiting', detail='Waiting for fresh provider readiness readings.')
        return result

    def cache_recovery_needed(self, raw):
        with self.lock:
            live = copy.deepcopy(self.live) or {}
        target = selection_key(raw.get('advertised_models'))
        h = live.get('hardware') or {}
        budget = self.selection_budget(target, live, raw)
        return bool(budget and file_cache_blocked(raw, h, budget['requiredGB']))

    def prewarm_reason(self, raw, now, allow_cache_recovery=False, move=None):
        """`move`: the restore, return home or manual pick this warm-up completes (see
        environment_reason); None for a synthetic pre-warm of Darkbloom's own start."""
        with self.lock:
            live = copy.deepcopy(self.live) or {}
            observed = copy.deepcopy(self.raw)
        if self.stop.is_set():
            return 'BloomGauge is closing; warm-up is stopped.'
        if session_key(raw) != session_key(observed):
            return 'Waiting for the new provider session to be observed.'
        reason = self.wait_reason(
            live, now, manual=True, move=move, target=selection_key(raw.get('advertised_models'))
        )
        if reason:
            return reason
        if self.identity_session != (raw.get('started_at'), raw.get('pid')):
            return 'Waiting to verify the new provider session.'
        if not finite(raw.get('written_at')) or not -5 < now - raw['written_at'] < 15:
            return 'Waiting for fresh provider readings.'
        if activity_counters(raw) is None:
            return 'Waiting for valid provider request and token counters.'
        if raw.get('inference_active') is not False:
            return 'Waiting for idle capacity before pre-warming.'
        models = raw.get('advertised_models') or []
        target = selection_key(models)
        if not target:
            return 'Automatic pre-warming supports one or two distinct selected models.'
        if len(models) == 2:
            # Knobs BloomGauge can't model hold only its own voluntary moves (move None).
            error = self.combo_config_error(voluntary=move is None)
            if error:
                return error
        rows = self.candidates({}, {}, live, {})
        selected = [r for r in rows if r['id'] in models and r['available']]
        if len(selected) != len(models):
            return 'Waiting for supported, locally available serving models.'
        if not all(m in raw.get('warm_models', []) for m in models):
            budget = self.selection_budget(target, live, raw)
            required = budget['requiredGB'] if budget else math.inf
            if len(models) == 2:
                required -= sum(
                    r['memoryGB'] for r in selected if r['id'] in raw.get('warm_models', [])
                )
            # At this stage the new process already exists: do not count a
            # hypothetical unload or disk cache twice when admitting a load.
            if not budget or live['hardware']['memoryAvailableGB'] < required:
                if not (allow_cache_recovery and self.cache_recovery_needed(raw)):
                    return 'Waiting for enough available memory to pre-warm. Cache recovery only runs for a cold model blocked by file cache.'
        return None

    def served_warm(self, raw, now, outside=False):
        """Completed work in this exact session already proves the decode path.

        Do not make a busy, working model wait for a synthetic request. `outside`: the passive
        check of tick_prewarm, which also holds back while BloomGauge's own switch, pick, command
        or warm-up is under way (rechecked under the lock: those record their own result).
        A pair is proven passively too (59), with at least one of its models loaded: a pair whose
        other model can't load still serves, and its readings go on for the loaded one
        (model_readiness 'partial'). Only outside: BloomGauge's own pair warm-up still loads both.
        """
        models = raw.get('advertised_models') or []
        stats = raw.get('stats') or {}
        warm = raw.get('warm_models') if isinstance(raw.get('warm_models'), list) else []
        single = (
            len(models) == 1 and raw.get('current_model') == models[0] and models[0] in warm
        )
        pair = bool(
            outside
            and len(models) == 2
            and selection_key(models)
            and any(m in warm for m in models)
        )
        with self.lock:
            if (
                (outside and own_change(self))
                or not (single or pair)
                or raw.get('trust', {}).get('status') != 'online'
                or not finite(raw.get('written_at'))
                or not -5 < now - raw['written_at'] < 15
                or not self.identity_ok
                or now - self.identity_at >= 180
                or self.identity_session != (raw.get('started_at'), raw.get('pid'))
                or session_key(raw) != session_key(self.raw)
                or any(
                    not finite(stats.get(k)) or stats[k] < 1
                    for k in ('requests_served', 'tokens_generated')
                )
            ):
                return False
            self.warmup = {
                'session': session_key(raw),
                'model': selection_key(models),
                'status': 'ready',
                'detail': 'Loaded · serving output verified.',
                'verifiedAt': now,
                'attempts': 0,
            }
        return True

    def tick_prewarm(self, now):
        """Also follows external selections and provider restarts in Observe mode.

        One successful check per session; do not fight a later idle unload.
        Failed checks get one delayed retry, never a restart/purge from here.
        """
        # A session BloomGauge didn't start (Darkbloom's self-update, a crash restart, its own
        # restart) is recorded from Darkbloom's own served work first: passive, nothing is sent,
        # so Darkbloom Autopilot's hands-off rule (about sending: a command running, a phase this
        # reader doesn't know, 0.9.15) doesn't hold it. Only for one advertised model (an
        # enrolled Mac advertising its inventory stays as before). Never 'warming'. (_tick skips
        # this whole method during an app update's reservation, so that one still holds.)
        with self.lock:
            raw = copy.deepcopy(self.raw)
            record = copy.deepcopy(self.warmup)
        if (
            raw
            and not (record.get('session') == session_key(raw) and record.get('status') == 'ready')
            and self.served_warm(raw, now, outside=True)
        ):
            return False
        with self.lock:
            if self.update_guard.active():
                return False
            if self.warmup_worker and self.warmup_worker.is_alive():
                return True
            if self.state.get('pending') or self.state.get('requestedModel'):
                return False
            raw = copy.deepcopy(self.raw)
            record = copy.deepcopy(self.warmup)
        if not raw:
            return False
        key = session_key(raw)
        target = selection_key(raw.get('advertised_models'))
        if not target:
            return False
        # Darkbloom Autopilot moves (active, transitioning, recovering) or freezes (paused) the
        # loaded models, and local requests bypass it: no warm-up that would load one. Nor on
        # 0.9.15.
        st = self.autopilot_state(raw)
        if st.get('cantTakeCommands') or autopilot_holds_load(st, raw, target):
            return False
        if record.get('session') != key:
            record = {'session': key, 'model': target, 'attempts': 0}
        if record.get('status') == 'ready':
            return False
        if self.served_warm(raw, now):
            return False
        warm = raw.get('warm_models') if isinstance(raw.get('warm_models'), list) else []
        complete = all(m in warm for m in members(target))
        if record.get('attempts', 0) >= 2:
            # 59: a check that failed while a model couldn't load yet (memory, file cache) runs
            # once more when every selected model is loaded, instead of giving up for the
            # session (readings stayed paused all session, Oct 10).
            with self.lock:
                again = (
                    complete
                    and self.warmup_launch == (key, False)
                    and self.warmup_rechecked != key
                    and record.get('status') in ('failed', 'waiting')
                )
                if not again:
                    return False
                self.warmup_rechecked = key
            record = {**record, 'attempts': 1, 'attemptedAt': 0}
        if now - record.get('attemptedAt', 0) < 60:
            return True
        reason = self.prewarm_reason(raw, now, allow_cache_recovery=True)
        try:
            selection, options, _ = self.read_options()
            if selection != target:
                reason = 'Waiting for a stable model selection before pre-warming.'
            local_request(self.home, raw, options)
        except (OSError, ValueError, WarmupError):
            reason = 'Waiting for this provider’s authenticated loopback endpoint. Check Darkbloom on the Mac.'
        if not reason and (self.idle_since is None or now - self.idle_since < 12):
            reason = 'Waiting for an idle period before pre-warming.'
        with self.lock:
            if self.update_guard.active():
                return False
            if self.state.get('pending') or self.state.get('requestedModel'):
                return False
            self.warmup = {
                **record,
                'status': 'waiting',
                'detail': reason or 'Pre-warming the selected model.',
            }
            if reason:
                return False
            self.warmup_launch = (key, complete)
            self.warmup_worker = threading.Thread(
                target=self.warm_current, args=(target, raw, options), daemon=True
            )
            self.warmup_worker.start()
        return True

    def recheck_warmup(self, now=None):
        """The page's Re-check (59): check this session's warm-up again when it hasn't passed.
        Served work proves it at once (served_warm); otherwise the next tick_prewarm runs the
        usual idle, memory and Autopilot checks before sending one local warm-up. Nothing else
        is changed; at most once a minute."""
        now = time.time() if now is None else now
        with self.lock:
            raw = copy.deepcopy(self.raw)
            record = copy.deepcopy(self.warmup)
            key = session_key(raw) if raw else None
            target = selection_key(raw.get('advertised_models')) if raw else None
            if not target:
                raise ValueError('There is no model session to check.')
            if record.get('session') == key and record.get('status') == 'ready':
                return {'status': 'ready', 'detail': record.get('detail', '')}
            if record.get('status') == 'warming' or (
                self.warmup_worker and self.warmup_worker.is_alive()
            ):
                return {'status': 'checking', 'detail': 'Checking now.'}
            if 0 <= now - self.manual_recheck_at < 60:
                return {'status': 'checking', 'detail': 'Checked a moment ago.'}
            self.manual_recheck_at = now
            self.warmup = {
                'session': key,
                'model': target,
                'status': 'waiting',
                'detail': 'Re-checking the models.',
                'attempts': 0,
            }
        if self.served_warm(raw, now, outside=True):
            return {'status': 'ready', 'detail': 'Loaded · serving output verified.'}
        return {'status': 'checking', 'detail': 'Re-checking the models.'}

    def trial_landed(self, model):
        """At launch: Darkbloom serves your trial's `model` alone, loaded, in a session that is
        writing now (the trial's switch finished while BloomGauge was closed)."""
        try:
            raw = self.read_state()
        except (OSError, ValueError):
            return False
        written = raw.get('written_at')
        return bool(
            isinstance(model, str)
            and raw.get('advertised_models') == [model]
            and model in (raw.get('warm_models') or [])
            and finite(written)
            and -5 < time.time() - written < 60
        )

    def trial_under_autopilot(self, now, raw):
        """Darkbloom Autopilot came on (enrolled, or one of its commands running) during your
        trial: the Manager steps back, so the trial ends ('autopilot') instead of waiting to
        come back after Autopilot is turned off (BK Guardian, Oct 2)."""
        with self.lock:
            trip = (self.state.get('manager') or {}).get('excursion')
        if not manager.is_trial(trip) or not raw:
            return
        try:
            refused = autopilot.refusal(self.autopilot_state(raw))
        except Exception:
            return
        if not isinstance(refused, AutopilotOwns):
            return
        with self.lock:
            m = self.state.get('manager') or {}
            if not manager.is_trial(m.get('excursion')):
                return
            manager.finish_excursion(
                m, now, 'Darkbloom Autopilot came on, so the trial ended', 'autopilot'
            )
            self.save()
            account, device = self.state.get('account', ''), self.state.get('device', '')
        self.store.event(
            account,
            device,
            now,
            'manager',
            trip.get('target'),
            'Darkbloom Autopilot came on, so your trial of %s ended.'
            % manager.model_name(self, trip.get('target')),
        )

    def short_load_retry(self, key, model, raw, now):
        """The gentle retry (BK Main, Oct 2): a pick or a trial whose load Darkbloom refused for
        at most manager.SHORT_RETRY_GB too little memory is loaded once more after
        manager.SHORT_RETRY_SECONDS, before BloomGauge goes back. Exactly one retry per `key` (a
        pick's request ID, a trial's start): its record (state['loadRetry']) stays until another
        pick or trial replaces it, so a second failure goes back (BK Guardian's cap). The retry is
        one local warm-up (perform_prewarm: idle, identity, memory and readiness checks); the
        file cache is cleared only through the approved cleanup the person enabled.

        Returns 'wait' while the minute runs or the retry runs, else None: not eligible (a bigger
        shortfall, another reason), or the retry is used (go back)."""
        start = False
        with self.lock:
            record = self.state.get('loadRetry')
            record = record if isinstance(record, dict) else {}
            if record.get('key') == key and record.get('model') == model:
                status = record.get('status')
                if status == 'running':
                    worker = self.warmup_worker
                    if worker is not None and worker.is_alive():
                        return 'wait'
                    record['status'] = 'failed'  # the app closed while it ran: never again
                    self.save()
                    return None
                if status != 'waiting':
                    return None  # used: loaded and failed again, or failed
                if now < record.get('due', 0):
                    return 'wait'
                if (
                    (self.warmup_worker and self.warmup_worker.is_alive())
                    or (self.worker and self.worker.is_alive())
                    or self.command_lock.locked()
                ):
                    return 'wait'  # another command first; the retry follows it
                record.update(status='running', startedAt=now)
                self.state['loadRetry'] = record
                self.save()
                start = True
            else:
                short = manager.memory_short(raw, model)
                if short is None or not 0 < short <= manager.SHORT_RETRY_GB:
                    return None
                self.state['loadRetry'] = {
                    'key': key,
                    'model': model,
                    'at': now,
                    'due': now + manager.SHORT_RETRY_SECONDS,
                    'short': short,
                    'status': 'waiting',
                }
                self.save()
                return 'wait'
        if start:
            try:
                _, options, _ = self.read_options()
            except Exception:
                options = None
            with self.lock:
                self.warmup_worker = threading.Thread(
                    target=self.run_load_retry, args=(key, model, options), daemon=True
                )
                self.warmup_worker.start()
        return 'wait'

    def run_load_retry(self, key, model, options):
        """The gentle retry's one load (short_load_retry), on the warm-up worker."""
        loaded = False
        sent_at = time.time()
        with self.command_lock:
            try:
                current = self.read_state()
                if options is None:
                    raise WarmupDeferred('Launch settings unreadable.', code='readiness-changed')
                permitted = (
                    self.manual_selection.permission_status().get('status') == 'ready'
                )
                if self.cache_recovery_needed(current) and not permitted:
                    # Only the approved cleanup clears the file cache; none here.
                    raise WarmupDeferred('Memory is still short.', code='readiness-changed')
                loaded = bool(self.perform_prewarm(model, current, options, move='manual'))
            except (ExternalChange, WarmupError, OSError, ValueError):
                loaded = False
            except Exception:
                log.exception('The gentle load retry failed')
                loaded = False
        try:
            after = self.read_state()
        except (OSError, ValueError):
            after = {}
        failure = after.get('last_model_load_error') if isinstance(after, dict) else None
        failure = failure if isinstance(failure, dict) else {}
        refused = bool(
            failure.get('model') in (members(model) or [model])
            and finite(failure.get('at'))
            and failure['at'] >= sent_at - 1
        )
        with self.lock:
            record = self.state.get('loadRetry')
            if isinstance(record, dict) and record.get('key') == key:
                record.update(
                    status='loaded' if loaded else 'failed',
                    sent=bool(loaded or refused),  # a load reached Darkbloom (else still short)
                    finishedAt=time.time(),
                )
                self.save()
            account, device = self.state.get('account', ''), self.state.get('device', '')
        if loaded:
            self.store.event(
                account,
                device,
                time.time(),
                'manager',
                model,
                '%s loaded on a second try, a minute after Darkbloom was %s GB short of memory.'
                % (manager.model_name(self, model), (record or {}).get('short')),
            )

    def retry_outcome(self, key, model):
        """How the gentle retry for `key` ended: 'sent' (it loaded again and that failed too),
        'short' (memory was still short after the minute; nothing more was loaded), else None."""
        with self.lock:
            record = self.state.get('loadRetry')
        record = record if isinstance(record, dict) else {}
        if record.get('key') != key or record.get('model') != model:
            return None
        if record.get('status') == 'loaded':
            return 'sent'  # it loaded, then failed again: no second retry
        if record.get('status') == 'failed':
            return 'sent' if record.get('sent') else 'short'
        return None

    def warm_current(self, target, raw, options):
        with self.command_lock:
            try:
                self.perform_prewarm(target, raw, options)
            except (ExternalChange, WarmupError):
                pass  # Status is recorded, never override an external selection.

    def perform_prewarm(self, target, raw, options, deadline=None, move=None):
        """One local warm-up. A readiness recheck that fails (a stale reading, memory still
        being freed, a roster refresh) raises WarmupDeferred: nothing was sent, so the caller
        keeps waiting; verify_started still fails on a load error, its deadline or memory
        short past the manager's wait. `move`: see prewarm_reason."""
        key = session_key(raw)
        now = time.time()
        with self.lock:
            attempts = self.warmup.get('attempts', 0) if self.warmup.get('session') == key else 0
            self.warmup = {
                'session': key,
                'model': target,
                'status': 'warming',
                'detail': 'Loading the model and running a one-token local warm-up.',
                'attempts': attempts + 1,
                'attemptedAt': now,
            }
            self.previous = None
            self.idle_since = None
        try:
            current = self.read_state()
            selection, current_options, _ = self.read_options()
            if (
                self.stop.is_set()
                or session_key(current) != key
                or selection != target
                or current_options != options
                or self.service_disabled() is not False
            ):
                raise NothingSent('Provider changed before warm-up.')
            st = self.autopilot_state(current, current_options)
            if autopilot_holds_load(st, current, target):
                # A local request would load a model behind Autopilot's back (it bypasses it).
                raise WarmupDeferred(
                    (autopilot.words(st) or 'Darkbloom Autopilot is on for this Mac.')
                    + ' BloomGauge sends no local warm-up.',
                    code='autopilot',
                )
            if self.served_warm(current, time.time()):
                self.readout_note('served')
                return True
            reason = self.prewarm_reason(current, time.time(), allow_cache_recovery=True, move=move)
            if current.get('inference_active') is True or not same_activity(current, raw):
                raise WarmupDeferred(
                    'Paid work arrived before warm-up. Waiting for verified serving output or another idle window.',
                    code='work-arrived',
                )
            if reason:
                raise WarmupDeferred(reason, code='readiness-changed')
            # Without the purge permission no `sudo purge` is sent and no Guardian slot is spent
            # (B7/B8, Oct 24), and the warm-up stops saying why instead of failing on memory.
            if self.cache_recovery_needed(current):
                if not self.cache_permission_ready():
                    raise WarmupError(PERMISSION_DETAIL, code='cache-permission')
                self.recover_file_cache(current, target, options, move=move)
                current = self.read_state()
                selection, current_options, _ = self.read_options()
                if (
                    self.stop.is_set()
                    or session_key(current) != key
                    or selection != target
                    or current_options != options
                    or self.service_disabled() is not False
                ):
                    raise ExternalChange('Provider changed after cache recovery.')
                if self.served_warm(current, time.time()):
                    self.readout_note('served')
                    return True
                reason = self.prewarm_reason(current, time.time(), move=move)
                if current.get('inference_active') is True:
                    raise WarmupDeferred(
                        'Paid work arrived after cache recovery. Waiting for verified serving output.',
                        code='work-arrived',
                    )
                if reason:
                    raise WarmupDeferred(reason, code='readiness-changed')
            targets = members(target)
            for index, member in enumerate(targets):
                if index:
                    # A fresh idle sample after the first decode prevents using
                    # its stale pre-load memory/idle state to admit the second.
                    after = time.time()
                    member_deadline = (
                        min(after + 60, deadline) if deadline is not None else after + 60
                    )
                    idle_at = None
                    last_stats = None
                    while not self.stop.is_set() and time.time() < member_deadline:
                        current = self.read_state()
                        selection, current_options, _ = self.read_options()
                        if (
                            session_key(current) != key
                            or selection != target
                            or current_options != options
                            or self.service_disabled() is not False
                        ):
                            raise ExternalChange('Provider changed between model warm-ups.')
                        reason = self.prewarm_reason(current, time.time(), move=move)
                        if (
                            reason
                            or current.get('written_at', 0) < after
                            or activity_counters(current) != last_stats
                        ):
                            idle_at = None
                        elif idle_at is None:
                            idle_at = time.time()
                        last_stats = activity_counters(current)
                        if idle_at is not None and time.time() - idle_at >= 12:
                            break
                        self.stop.wait(2)
                    else:
                        raise WarmupError(
                            'Could not confirm fresh idle capacity for the second model.'
                        )
                current = self.read_state()
                selection, current_options, _ = self.read_options()
                if (
                    self.stop.is_set()
                    or session_key(current) != key
                    or selection != target
                    or current_options != options
                    or self.service_disabled() is not False
                ):
                    raise ExternalChange('Provider changed between model warm-ups.')
                reason = self.prewarm_reason(current, time.time(), move=move)
                if current.get('inference_active') is True:
                    raise WarmupDeferred(
                        'Paid work arrived before the local request. Waiting for verified serving output.',
                        code='work-arrived',
                    )
                if reason:
                    raise WarmupDeferred(reason, code='readiness-changed')
                with self.lock:
                    self.warmup.update(
                        detail='Pre-warming '
                        + member
                        + '; every selected model must remain loaded.'
                    )
                remaining = 180 if deadline is None else min(180, deadline - time.time())
                if remaining <= 0:
                    raise WarmupError(
                        'The selected model did not become ready before the verification deadline.',
                        code='readiness-timeout',
                    )
                sent = time.time()
                self.readout_note('test-sending')
                try:
                    prewarm(self.home, current, options, member, timeout=remaining)
                except WarmupDeferred as refusal:
                    if not self.load_after_refusal(
                        key, current, target, member, options, sent, deadline, move
                    ):
                        raise refusal
            completed_at = time.time()
            self.readout_note('test-answered')
            for _ in range(10):
                if deadline is not None and time.time() >= deadline:
                    break
                current = self.read_state()
                selection, _, _ = self.read_options()
                if (
                    self.stop.is_set()
                    or session_key(current) != key
                    or selection != target
                    or self.service_disabled() is not False
                ):
                    raise ExternalChange('Provider changed during warm-up.')
                fresh = -5 < time.time() - current.get('written_at', 0) < 15 and (
                    len(targets) == 1 or current.get('written_at', 0) >= completed_at
                )
                if (
                    all(m in current.get('warm_models', []) for m in targets)
                    and fresh
                    and current.get('trust', {}).get('status') == 'online'
                ):
                    with self.lock:
                        self.warmup.update(
                            status='ready',
                            detail='Both models are warm · local decode verified.'
                            if len(targets) == 2
                            else 'Loaded · local decode verified.',
                            verifiedAt=time.time(),
                        )
                    return True
                self.stop.wait(2)
            raise WarmupError(
                'Warm-up responded, but Darkbloom has not confirmed every selected model is loaded together.',
                code='loaded-model-unconfirmed',
            )
        except WarmupDeferred as e:
            with self.lock:
                self.warmup.update(status='waiting', detail=str(e), failureCode=e.code)
            raise
        except Exception as e:
            detail = (
                str(e)
                if isinstance(e, WarmupError)
                else 'Provider stopped or changed during warm-up; no restart was sent.'
                if isinstance(e, ExternalChange)
                else 'Could not verify model warm-up. Check Darkbloom on the Mac.'
            )
            if not isinstance(e, (WarmupError, ExternalChange)):
                # A problem report says only 'unknown' for this: the type and traceback in
                # bloom.log make the next one diagnosable (identical lines: once a minute).
                log.warning(
                    'Warm-up of %s failed with an unclassified error (%s)',
                    target,
                    type(e).__name__,
                    exc_info=e,
                )
            with self.lock:
                self.warmup.update(
                    status='failed',
                    detail=detail,
                    failureCode=e.code if isinstance(e, WarmupError) else 'unknown',
                )
            if isinstance(e, ExternalChange):
                raise
            if isinstance(e, WarmupError):
                raise
            raise WarmupError(detail) from None
        finally:
            with self.lock:
                self.previous = None
                self.idle_since = None

    def load_after_refusal(self, key, raw, target, member, options, sent, deadline, move):
        """B21 (Sep 29-30 night): the local load of `member` sent at `sent` was deferred (a 503).
        When daemon-state shows Darkbloom refused it for memory and a cleanup may run
        (refusal_purge_allowed), clear the file cache once and send the load again at once,
        instead of the watchdog's window and reload retries (~15-20 min dark). Returns True once
        that load went through; False leaves the deferral as it was (nothing more sent)."""
        current = self.refusal(key, member, sent)
        if not current or not self.refusal_purge_allowed(current, target, time.time()):
            return False
        with self.lock:
            self.warmup.update(
                detail='Darkbloom refused to load %s for memory. Clearing macOS file cache, then '
                'loading it again.' % member
            )
        try:
            self.recover_file_cache(current, target, options, move=move, refused=True)
        except WarmupError as error:
            if error.code != 'cache-recovery-limited':
                raise
            return False  # the purge budget (guardian_purge) holds it: the deferral stands
        current = self.read_state()
        selection, current_options, _ = self.read_options()
        if (
            self.stop.is_set()
            or session_key(current) != key
            or selection != target
            or current_options != options
            or self.service_disabled() is not False
        ):
            raise ExternalChange('Provider changed after cache recovery.')
        if current.get('inference_active') is True:
            raise WarmupDeferred(
                'Paid work arrived after cache recovery. Waiting for verified serving output.',
                code='work-arrived',
            )
        reason = self.prewarm_reason(current, time.time(), move=move)
        if reason:
            raise WarmupDeferred(reason, code='readiness-changed')
        remaining = 180 if deadline is None else min(180, deadline - time.time())
        if remaining <= 0:
            raise WarmupError(
                'The selected model did not become ready before the verification deadline.',
                code='readiness-timeout',
            )
        sent = time.time()
        try:
            prewarm(self.home, current, options, member, timeout=remaining)
        except WarmupDeferred:
            if self.refusal(key, member, sent):
                # The cleanup didn't free what Darkbloom needs: no cleanup per reload retry for
                # an hour; the watchdog's restart (its own cleanup) and notice take it from here.
                with self.lock:
                    self.state['purgeShortfall'] = {'model': target, 'at': time.time()}
                    self.save()
            raise
        return True

    def refusal(self, key, member, sent):
        """daemon-state once it shows Darkbloom refused the load of `member` sent at `sent` for
        memory (waiting up to REFUSAL_READ_SECONDS for it to be written), else None."""
        until = time.time() + REFUSAL_READ_SECONDS
        while True:
            current = self.read_state()
            if session_key(current) != key:
                return None
            if memory_refused(current, member, since=sent - 1):
                return current
            if time.time() >= until or self.stop.wait(2):
                return None

    def cache_permission_ready(self, force=False):
        """True when the passwordless purge permission is listed ready (the listing is kept ten
        seconds), False when it isn't or can't be read. May run `sudo -n -ll` for up to five
        seconds: never call it with `self.lock` held."""
        try:
            return self.manual_selection.permission_status(force=force).get('status') == 'ready'
        except Exception:
            return False

    def cache_recovery_limit(self, key, now, last=None):
        """Why the warm-up's file-cache recovery can't run for provider session `key` now, or
        None: one per session unless its model then loaded, at most once every ten minutes.
        Neither holds back after a cleanup that failed only for want of the purge permission
        (the purge never ran) once the permission is on, and a `not-needed` record (no purge ran)
        holds nothing. A record still `running` long after the purge could have ended (a crash
        or a close) holds the ten minutes but not the rest of the provider session (B5, Oct 24).
        `last`: that record, when not the saved one. Not under `self.lock` (it may read the
        permission from the Mac)."""
        if last is None:
            with self.lock:
                last = dict(self.state.get('cacheRecovery') or {})
        if last.get('status') == 'not-needed':
            return None
        if permission_failure(last) and self.cache_permission_ready():
            return None
        if (
            last.get('session') == key
            and last.get('status') != 'loaded'
            and not cleanup_interrupted(last, now)
        ):
            return 'Cache recovery was already attempted for this provider session. Check the Mac before retrying.'
        if now - last.get('at', 0) < 600:
            return 'Cache recovery is cooling down; it runs at most once every ten minutes.'
        return None

    def cleanup_view(self, record, key, now):
        """`memory.cacheRecovery` for the page: the saved cleanup record without its provider
        session and, for a failed one, `blocking`: whether it still holds anything back, so the
        page doesn't keep a blocker nothing blocks (Oct 24: "cache-cleanup blocker" under a
        permission that was on). A permission failure blocks while the permission is off, any
        other failure while its once-per-session or ten-minute limit holds. A permission failure
        also gets today's wording of where to enable it: a record from before 1.64 names "Model
        controls", which is not on screen any more."""
        if not isinstance(record, dict):
            return {}
        view = {k: v for k, v in record.items() if k != 'session'}
        if cleanup_interrupted(record, now):
            view.update(status='failed', code='cache-command', detail=INTERRUPTED_DETAIL)
            view['blocking'] = bool(self.cache_recovery_limit(key, now, record))
        elif record.get('status') == 'failed':
            if permission_failure(record):
                view['detail'] = PERMISSION_DETAIL
                view['blocking'] = not self.cache_permission_ready()
            else:
                view['blocking'] = bool(self.cache_recovery_limit(key, now, record))
        return view

    def refusal_purge_allowed(self, raw, target, now):
        """B21: a load of `target` Darkbloom refused for memory may clear the file cache at
        once: the passwordless purge permission is ready and this session's recovery may run. A
        cleanup after which Darkbloom refused it again holds these for PURGE_SHORTFALL_HOLD
        (purgeShortfall, as after a switch): until then only a restart's own cleanup purges."""
        with self.lock:
            shortfall = self.state.get('purgeShortfall') or {}
        if (
            shortfall.get('model') == target
            and finite(shortfall.get('at'))
            and 0 <= now - shortfall['at'] < shortfall_hold(shortfall)
        ):
            return False
        return bool(
            self.cache_permission_ready() and not self.cache_recovery_limit(session_key(raw), now)
        )

    def recover_file_cache(self, raw, target, options, move=None, refused=False):
        """`move`: see prewarm_reason (a restore, return home or pick may purge on battery).
        `refused`: Darkbloom just refused this load for memory (B21), whatever the readings show;
        otherwise only a cold model the readings show blocked by file cache is recovered."""
        key = session_key(raw)
        now = time.time()
        limited = self.cache_recovery_limit(key, now)
        if limited:
            raise WarmupError(limited, code='cache-recovery-limited')
        # Oct 29: Darkbloom's weight hash refills the cache just after the switch's own purge, so
        # the one-a-minute gap refused this one and failed the move. Wait it out, then revalidate.
        wait = 0 if move == 'manual' else self.guardian_purge_wait()
        if wait > 0:
            with self.lock:
                self.warmup.update(
                    detail='Waiting %d s to clear macOS file cache again (at most once a minute).'
                    % math.ceil(wait)
                )
            if self.stop.wait(wait):
                raise NothingSent('Stopped before cache recovery.')
        # Revalidate immediately before the privileged command; never trust a
        # queued request's old idle/memory/session observations.
        current = self.read_state()
        selection, current_options, _ = self.read_options()
        if (
            self.stop.is_set()
            or session_key(current) != key
            or selection != target
            or current_options != options
            or self.service_disabled() is not False
        ):
            raise NothingSent('Provider changed before cache recovery.')
        reason = self.prewarm_reason(current, time.time(), allow_cache_recovery=True, move=move)
        needed = (
            memory_refused(current, target) if refused else self.cache_recovery_needed(current)
        )
        if reason or not same_activity(current, raw) or not needed:
            # Nothing was cleared or sent: the warm-up keeps waiting (its deadline still holds).
            raise WarmupDeferred(
                reason or 'Memory or workload changed; cache recovery was not run.',
                code='readiness-changed',
            )
        if not self.cache_permission_ready(force=True):
            raise WarmupError(PERMISSION_DETAIL, code='cache-permission')
        # One limit shared with the switch's purge (guardian_budget), as this path's own cooldown.
        limited = self.guardian_purge(
            'optimizer.cache-recovery',
            manual=move == 'manual',
            why=(
                'Darkbloom refused to load %s for memory' % selection_label(target)
                if refused
                else '%s is cold and blocked by file cache' % selection_label(target)
            ),
        )
        if limited:
            raise WarmupError(limited, code='cache-recovery-limited')
        with self.lock:
            self.state['cacheRecovery'] = {
                'session': key,
                'at': now,
                'status': 'running',
                'model': target,
                'detail': 'Clearing macOS file cache for a cold, memory-blocked model.',
                **({'refused': True} if refused else {}),
            }
            self.save()
            self.warmup.update(
                status='warming',
                detail='Clearing macOS file cache, then rechecking memory before warm-up.',
            )
        try:
            clear_file_cache(self.runner)
        except CacheRecoveryError as e:
            # A refusal counts as a missing permission only if the listing, read now, agrees.
            failure = failure_fields(
                e,
                lambda: self.manual_selection.permission_status(force=True),
                retry=RETRY_PER_SESSION,
            )
            with self.lock:
                self.state['cacheRecovery'].update(failure)
                self.save()
            raise WarmupError(failure['detail'], code=failure['code']) from None
        cleared_at = time.time()
        with self.lock:
            self.state['cacheRecovery'].update(
                status='cleared',
                detail='macOS file cache cleared. Waiting for fresh memory readings.',
            )
            self.save()
        for _ in range(10):
            if self.stop.wait(2):
                raise ExternalChange('BloomGauge closed during memory recovery.')
            current = self.read_state()
            if session_key(current) != key:
                raise ExternalChange('Provider changed during memory recovery.')
            with self.lock:
                fresh = self.live and self.live.get('at', 0) > cleared_at
            if fresh:
                return
        raise WarmupError(
            'Cache cleared, but fresh memory readings have not arrived. Warm-up is waiting.',
            code='cache-readings',
        )

    def purge_before_load(self, target):
        """Clear the macOS file cache before every switch BloomGauge sends.

        Darkbloom admits a load only if free + inactive memory covers it, so the
        previous model's weight files left in the file cache can block the next
        large model. Runs only with the exact passwordless purge permission, at
        most once per SWITCH_PURGE_GAP. A failure never blocks the switch, unless
        the move fits only after the cleanup (B38: Optimizer.switch holds it).
        Returns 'measured' when a purge ran and a memory reading taken after it
        finished arrived, 'unmeasured' when it ran but none arrived, else False
        (why not: self.purge_skip).
        """
        self.purge_skip = None
        with self.lock:
            last = self.state.get('switchPurge') or {}
        if finite(last.get('at')) and 0 <= time.time() - last['at'] < SWITCH_PURGE_GAP:
            # Said by what the earlier purge did: after a failure it was not cleared (B9).
            status = last.get('status')
            self.purge_skip = (
                'the last cleanup failed less than two minutes ago'
                if status == 'failed'
                else 'a cleanup started less than two minutes ago'
                if status == 'running'
                else 'it was cleared less than two minutes ago'
            )
            return False
        if self.manual_selection.permission_status().get('status') != 'ready':
            self.purge_skip = 'automatic cache cleanup is off'
            return False
        with self.lock:
            kind = str((self.state.get('pending') or {}).get('kind') or '')
        limited = self.guardian_purge(
            'optimizer.switch-purge',
            manual=kind.startswith(('manual', 'provider')),
            why='Before loading %s' % selection_label(target),
        )
        if limited:
            self.purge_skip = limited
            return False  # the other purge path just ran: switch without it, as on a failure
        purged_at = time.time()
        with self.lock:
            self.state['switchPurge'] = {
                'at': purged_at,
                'model': target,
                'status': 'running',
                'detail': 'Clearing macOS file cache before loading the next model.',
            }
            self.save()
        self.readout_note('purge-start')
        try:
            clear_file_cache(self.runner)
        except CacheRecoveryError as error:
            # The permission was ready when this started: a refusal is labelled a permission
            # problem only if the listing, read now, says it is gone (B3, Oct 24).
            failure = failure_fields(
                error,
                lambda: self.manual_selection.permission_status(force=True),
                retry=RETRY_NEXT_SWITCH,
            )
            with self.lock:
                self.state['switchPurge'].update(
                    status='failed',
                    code=failure['code'],
                    detail=failure['detail'] + ' Switching without cleanup.',
                )
                self.save()
            with self.manual_selection.permission_lock:
                self.manual_selection.permission = None
            self.purge_skip = 'the cleanup failed'
            return False
        # A reading taken while the purge still ran would show part of the cache: only one
        # taken after it finished counts (B38).
        cleared_at = max(purged_at, time.time())
        for _ in range(10):
            if self.stop.wait(2):
                raise ExternalChange('BloomGauge closed during file-cache cleanup.')
            with self.lock:
                measured = ((self.live or {}).get('hardware') or {}).get('at')
            fresh = finite(measured) and measured > cleared_at
            if fresh:
                with self.lock:
                    self.state['switchPurge'].update(
                        status='cleared', detail='macOS file cache cleared before the switch.'
                    )
                    self.save()
                return 'measured'
        with self.lock:
            self.state['switchPurge'].update(
                status='cleared',
                detail='macOS file cache cleared, but no fresh memory reading arrived; using the latest reading.',
            )
            self.save()
        return 'unmeasured'

    def drop_pick_for_pause(self, settings):
        """Cancel a queued pick when the Pause-on-battery feature says it is in the way.

        Read every tick, never cached. No such feature, no answer, or an error: nothing in the
        way. A pick already sent (pending) is not touched. Caller holds self.lock.
        """
        pause = getattr(self, 'pause_on_battery', None)
        if pause is None or self.state.get('pending'):
            return False
        try:
            by = pause.pick_in_the_way()
        except Exception:
            log.exception('Pause on battery: reading pick_in_the_way failed')
            return False
        if not by:
            return False
        try:
            import guardian_pause

            text = guardian_pause.PICK_CANCELLED[by]
        except Exception:
            text = 'Your pick was cancelled because Darkbloom is about to pause on battery.'
        result = self.state.get('manualResult')
        if isinstance(result, dict) and result.get('id') == settings.get('requestId'):
            result['status'] = 'cancelled'
            result['detail'] = text
        self.state.update(
            requestedModel=None,
            requestedKind=None,
            requestId=None,
            requestedAt=None,
            requestedVerifyRuntime=False,
            requestedSession=None,
            requestedLaunchSignature=None,
        )
        self.save()
        self.proposal = None
        self.status = 'observing'
        self.detail = text
        return True

    def pause_automatic(self, source='mac', data=None):
        with self.lock:
            if data is not None:
                self.require_current_control(data)
            if hasattr(self, 'automatic_control'):
                self.automatic_control.cancel(
                    'Manual mode selected. The current model keeps serving.'
                )
            before = copy.deepcopy(self.state)
            if (self.state.get('requestedKind') or '').startswith('manual') and not self.state.get(
                'pending'
            ):
                self.state['manualResult'] = {
                    **self.state.get('manualResult', {}),
                    'status': 'cancelled',
                    'detail': 'Queued manual switch cancelled from '
                    + ('phone.' if source == 'phone' else 'the Mac.'),
                }
                self.state.update(requestedKind=None, requestId=None)
            bloom_events.hint('user-off')
            self.state['mode'] = 'observe'
            self.state['requestedModel'] = None
            self.state.pop('demandProposal', None)
            manager.release(self.state)
            try:
                self.save()
            except Exception:
                self.state = before
                raise
            self.proposal = None
            self.status = 'observing'
            self.detail = 'Automatic switching is paused. Recording continues; any switch already started will finish.'

    def clear_manager_wait(self):
        """With the Manager off, drop a watchdog line (manager.say) left up after the Mac is
        ready again: the ready paths (manager.tick, Keep this Mac earning) clear the watchdog's
        dark state but not the status line. While the Mac is still dark (dark_text set, e.g.
        Keep this Mac earning's watchdog) the line is current and stays."""
        m = self.manager
        said = getattr(m, 'said_text', None)
        with self.lock:
            if self.status != 'waiting' or not said or self.detail != said or m.dark_text:
                return
            self.status = 'observing'
            self.detail = 'Recording network demand and this Mac’s model performance.'
            m.said_text = None

    def pause_internal(self, detail, keep_automatic_intent=None):
        with self.lock:
            if hasattr(self, 'automatic_control'):
                self.automatic_control.cancel(detail, keep=keep_automatic_intent)
            if (self.state.get('requestedKind') or '').startswith('manual'):
                self.state['manualResult'] = {
                    **self.state.get('manualResult', {}),
                    'status': 'cancelled',
                    'detail': detail,
                }
            self.state.update(
                requestedKind=None,
                requestId=None,
                requestedAt=None,
                requestedSession=None,
                requestedLaunchSignature=None,
            )
            bloom_events.hint('blocked')
            self.state['mode'] = 'observe'
            self.state['requestedModel'] = None
            (self.state.get('manager') or {}).pop('resume', None)
            if isinstance(self.state.get('manager'), dict):
                manager.end_takeover(self.state['manager'])  # a takeover waiting for its start
            self.status = 'observing'
            self.detail = detail
            self.proposal = None
            self.save()

    # Guardian restart budget: guardian_budget.py, which the collector attaches as
    # `guardian_budget`. Without it (the public build, most tests) every call below goes ahead
    # exactly as before. `kind`: 'manual' (recorded, never refused), 'voluntary' or 'recovery'.

    def guardian_check(self, who, kind, why='', target=None, raw=None, record=False, **context):
        """None when this provider command may go ahead, else why not (a status-line sentence).
        `record`: the command is about to be sent, and an allowed one counts; otherwise a
        preview before dispatch. `context`: action, down, returning, service_disabled."""
        if 'live' not in context and context.get('action') == 'switch' and kind == 'voluntary':
            # A preview, or a caller that did not say: the Manager's model change goes live where
            # live_move says so (optimizer.switch passes it for the command it sends).
            context['live'] = self.live_move(raw if isinstance(raw, dict) and raw else self.raw, target)
        held = serving_now.hold_command(
            self, who, kind, why, target, raw, context.get('action', 'restart'),
            plain=context.get('plain'),
        )  # fmt: skip
        if held:
            return held
        budget = getattr(self, 'guardian_budget', None)
        if budget is None:
            return None
        try:
            decide = budget.admit if record else budget.check
            if not context.get('live'):
                context.pop('live', None)  # an older budget has no such argument
            decision = decide(who, kind, why=why, target=target, raw=raw, **context)
        except Exception:
            log.exception('Restart budget unavailable')  # a broken budget never blocks a repair
            return None
        if decision.get('allowed'):
            local = getattr(self, 'admitted_here', None)
            if record and local is not None:
                local.decision = decision
            return None
        return decision.get('reason') or 'Waiting for the restart budget.'

    def admitted(self):
        """The budget decision this thread recorded for the command it sends now (taken, so a
        later command never reuses it), or None. One from more than 10 minutes ago belonged to a
        command that never came here."""
        local = getattr(self, 'admitted_here', None)
        decision = getattr(local, 'decision', None)
        if local is not None:
            local.decision = None
        if not isinstance(decision, dict) or not finite(decision.get('at')):
            return None
        return decision if 0 <= time.time() - decision['at'] <= 600 else None

    def guardian_nothing_sent(self, decision):
        """Darkbloom refused the command `decision` admitted before it changed anything: the
        restart budget takes that attempt back (guardian_budget nothing_sent), so a refusal never
        counts as a restart."""
        take_back = getattr(getattr(self, 'guardian_budget', None), 'nothing_sent', None)
        if decision is None or not callable(take_back):
            return
        try:
            take_back(decision.get('at'), decision.get('who'))
        except Exception:
            log.exception('Restart budget: could not take back a refused command')

    def guardian_doesnt_fit(self, target, now=None):
        """Why a restore or reload of `target` waits: Darkbloom refused a model in it that can't
        fit this Mac's memory (guardian_budget.RestartBudget.doesnt_fit_reason; the 24 GB Macs
        and gpt-oss-20b, Oct 3), else None. None without the budget (the public build), as
        before; a broken check never holds anything."""
        budget = getattr(self, 'guardian_budget', None)
        reason = getattr(budget, 'doesnt_fit_reason', None)
        if not target or not callable(reason):
            return None
        try:
            text = reason(target, now=now)
        except Exception:
            log.exception('Fit hold unavailable')
            return None
        return text if isinstance(text, str) and text else None

    def darkbloom_updating(self, now=None):
        """The status line while Darkbloom updates itself, else None (guardian_budget
        update_hold: from its version change or the new version's failed start until its
        watchdog promotes it, then a settle window). Every automatic model command waits for it:
        switches, restarts, starts and bootstraps at the budget's 'updating' gate, a local
        reload here (B19). None without the budget (the public build), as before."""
        updating = getattr(getattr(self, 'guardian_budget', None), 'updating', None)
        if not callable(updating):
            return None
        try:
            text = updating(now)
        except Exception:
            log.exception('Darkbloom update check unavailable')  # never blocks a repair
            return None
        return text if isinstance(text, str) and text else None

    def guardian_purge(self, who, manual=False, why=''):
        """None when `sudo purge` may run now (one limit for every purge path), else why not."""
        budget = getattr(self, 'guardian_budget', None)
        if budget is None:
            return None
        try:
            return budget.purge(who, manual=manual, why=why)
        except Exception:
            log.exception('Restart budget unavailable')
            return None

    def guardian_purge_wait(self):
        """Seconds until the one-a-minute purge gap ends (guardian_budget.purge_wait), else 0."""
        budget = getattr(self, 'guardian_budget', None)
        if budget is None:
            return 0
        try:
            wait = budget.purge_wait()
        except Exception:
            log.exception('Restart budget unavailable')
            return 0
        return wait if 0 < wait <= 60 else 0  # guardian_budget.PURGE_GAP_SECONDS

    def guardian_hold(self, now, who, target, raw, why, returning=False, person=False):
        """(sentence, until) when a voluntary move (a switch, excursion or pair return) must wait
        now, else None: the restart budget, then settlement timing. While the current model
        earns, the move starts just after Darkbloom's 5-minute base-reward check
        (guardian_budget.next_quiet_instant). Never used for a repair: a dark Mac restarts now."""
        # `person`: you ended the trial or rule trip, so the way home is yours, like a pick: the
        # restart caps never refuse it (guardian_budget MANUAL; Oct 21: the daily cap refused it).
        # A move that goes by `darkbloom switch` is previewed as one: its own cap, no restart
        # cap or back-off (guardian_budget.live_reason), and no settlement wait below.
        live = not person and self.live_move(raw, target)
        refused = self.guardian_check(
            who, 'manual' if person else 'voluntary', why, target=target, raw=raw,
            returning=returning, **({'action': 'switch', 'live': True} if live else {}),
        )
        if refused:
            return refused, None
        # Leaving Qwen: wait for the request in flight, whatever its age (serving_now.quiet_wait).
        waiting = serving_now.quiet_wait(self, who, raw, target, why, person, now)
        if waiting:
            return waiting, None
        budget = getattr(self, 'guardian_budget', None)
        if budget is None or not self.tracking(raw, now, cleared=False)['counting']:
            return None
        # A live `darkbloom switch` has no reconnect gap to fit between two base-reward checks
        # (Mac test, Oct 23: 4-5 s, same session): it goes at once.
        if LIVE_SKIPS_SETTLEMENT_WAIT and live:
            return None
        try:
            until = budget.quiet_until(now)
        except Exception:
            log.exception('Settlement timing unavailable')
            return None
        if not finite(until) or until <= now:
            return None
        at = time.strftime('%I:%M:%S %p', time.localtime(until)).lstrip('0')
        return (
            'Switching at %s, just after Darkbloom’s 5-minute base-reward check, so the switch '
            'costs one base-reward period.' % at,
            until,
        )

    def note_command(self, action, model=None, at=None):
        """BloomGauge's own `darkbloom start` or `stop` (Stop in the model controls), kept across
        app restarts: the drain that follows it is BloomGauge's own, or your Stop's
        (manager.drain_owner; Review A1)."""
        at = time.time() if at is None else at
        with self.lock:
            self.state['providerCommand'] = {'at': at, 'action': action, 'model': model}
            self.save()

    def config_options(self):
        """The launch agent's `--config` (the provider.toml it runs on) as options, else ()."""
        try:
            args = read_launch_agent(self.plist_path, lambda seconds: None).get('ProgramArguments')
        except Exception:
            return ()
        args = [a for a in args if isinstance(a, str)] if isinstance(args, list) else []
        for i, flag in enumerate(args[:-1]):
            if flag in ('--config', '-c'):
                return ('--config', args[i + 1])
        return ()

    def autopilot_state(self, raw=None, options=None, now=None):
        """Darkbloom Autopilot on this Mac now (autopilot.state): daemon-state read now (else
        the last reading) and provider.toml (the launch agent's --config, else Darkbloom's)."""
        if raw is None:
            try:
                raw = self.read_state()
            except Exception:  # its own failure shows where it is read for the command
                raw = self.last_raw()
        if options is None:
            options = self.config_options()
        try:
            return autopilot.state(raw, self.home, options, now=now)
        except Exception:
            log.exception('Autopilot state unavailable; reading daemon-state only')
            return autopilot.state(raw, None, (), now=now)

    def start_drain_timed_out(self, before, switch=False):
        """The `darkbloom start` (`switch`: `darkbloom switch`) that just failed died in
        Darkbloom's own drain, not in the command (ManagerControl.start_drained): its daemon-state
        now, against the reading `before` the command. False when either can't be read."""
        try:
            return self.manager.start_drained(session_key(before), switch)
        except Exception:
            log.debug('Could not tell whether the failed start was a drain timeout', exc_info=True)
            return False

    def last_raw(self):
        """The last daemon-state reading (a copy), {} without one."""
        lock = getattr(self, 'lock', None)
        if lock is None:
            return {}
        with lock:
            return copy.deepcopy(getattr(self, 'raw', None) or {})

    def cli_refused(self, error, st, before=_UNSET_COMMAND, admitted=None):
        """A `darkbloom` command that exited non-zero: Darkbloom's refusal as AutopilotOwns,
        DarkbloomCantTakeCommands or DarkbloomBusy (its update lock was held), so nothing was
        sent: the note of BloomGauge's own command is put back, and the restart budget takes back
        the attempt it `admitted` (admitted()). Else the CalledProcessError itself. Its stderr is
        read here (the first 2 KB) and dropped, never logged or reported."""
        mapped = autopilot.classified(getattr(error, 'stderr', None), st)
        error.stderr = error.output = None
        if mapped is None:
            return error
        log.info('Darkbloom refused the command (%s); nothing was changed', mapped.code)
        self.guardian_nothing_sent(admitted)
        if before is not _UNSET_COMMAND:
            with self.lock:
                if before is None:
                    self.state.pop('providerCommand', None)
                else:
                    self.state['providerCommand'] = before
                self.save()
        return mapped

    def command(self, target, options, environment):
        """`darkbloom start --model ...` (the one model command). Refused before anything is
        sent: DarkbloomCantTakeCommands on 0.9.15, AutopilotOwns while enrolled in Darkbloom
        Autopilot (any phase) or while an Autopilot command runs, DarkbloomBusy while another
        process holds Darkbloom's update lock. Never an autopilot flag or --force."""
        models = members(target)
        if not models:
            raise ValueError('Invalid serving-model selection.')
        return self.command_models(models, options, environment, target)

    @logged_command('start')
    def command_models(self, models, options, environment, note):
        """command() for an explicit list of models: one `darkbloom start` with a `--model` for
        each (beta 59: a Manual set of 2 or more, manual_selection.run_set). `note`: what
        note_command records (the selection key, or the set's names)."""
        if (
            not isinstance(models, list)
            or not models
            or any(not isinstance(m, str) or not m for m in models)
            or len(set(models)) != len(models)
        ):
            raise ValueError('Invalid serving-model selection.')
        target = note
        admitted = self.admitted()
        st = self.autopilot_state(options=options)
        refused = autopilot.refusal(st)
        if refused is not None:
            log.info('darkbloom start not sent (%s)', refused.code)
            raise refused
        argv = [
            str(self.binary),
            'start',
            *manager.start_options(self.home, options),
            *[flag for model in models for flag in ('--model', model)],
        ]
        unsafe = autopilot.unsafe_argv(argv)
        if unsafe:
            raise ValueError('BloomGauge never sends %s to Darkbloom.' % unsafe)
        with self.lock:
            before = copy.deepcopy(self.state.get('providerCommand'))
        self.note_command('start', target)
        with self.lock:
            graceful = graceful_drain(self.raw)
        try:
            self.runner(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=DRAIN_SECONDS + START_SECONDS if graceful else START_SECONDS,
                check=True,
                env={**os.environ, **environment},
            )
        except subprocess.CalledProcessError as error:
            mapped = self.cli_refused(error, st, before, admitted)
            if mapped is error:
                raise
            raise mapped from None

    def live_switch_why_not(self, raw, previous, target, now=None):
        """None when the Manager's move from `previous` to `target` may go by `darkbloom switch`,
        else why not (for the log). Only a change of models: the same models again is a restart.
        Darkbloom 0.9.10 or later, a provider that can take commands (not 0.9.15), and not off
        after earlier trouble (live_switch_off). Autopilot, a held update lock and a busy provider
        are Darkbloom's own refusals, sent nothing (command_switch)."""
        if not LIVE_SWITCH:
            return 'off'
        if not members(target) or set(members(target)) == set(members(previous)):
            return 'same models'
        version = autopilot.version_tuple(autopilot.version_text(raw) or '')
        if version is None or version < LIVE_SWITCH_VERSION:
            return f'Darkbloom {autopilot.version_text(raw) or "unknown"} has no live switch'
        if autopilot.cant_take_commands(raw):
            return 'Darkbloom can’t take commands'
        now = time.time() if now is None else now
        off = (self.state.get('liveSwitch') or {}).get('offUntil')
        if finite(off) and now < off:
            return f'off until {time.strftime("%H:%M", time.localtime(off))}'
        return None

    def live_move(self, raw, target, previous=None):
        """True when the Manager's move to `target` will go by `darkbloom switch` (live_switch_why_not
        is None), judged from `raw`'s advertised models when `previous` is not given. The restart
        budget does not count such a move as a restart, and it does not wait for the base-reward
        check (guardian_hold)."""
        raw = raw if isinstance(raw, dict) else {}
        previous = previous or selection_key(raw.get('advertised_models'))
        try:
            # The dispatch goes live only for the Manager's own demand move (`automatic and managed`).
            return bool(
                previous
                and target
                and manager.active(self.state)
                and self.live_switch_why_not(raw, previous, target) is None
            )
        except Exception:
            log.exception('Could not tell whether the move goes live')
            return False

    def manual_live(self, raw, previous, target, options, verify_runtime=False):
        """True when your pick of `target` goes by `darkbloom switch` like the Manager's move
        (live_switch_why_not is None): a plain pick of other models, with or without the Manager
        on (a pick under it resumes it afterwards). Not a runtime verification (observe mode
        restarts to prove the model loads), a pick that sets up the local endpoint (a launch
        option `switch` can't carry), or any other manual kind: a recovery of a stuck Mac, a
        restore, a trial's return and a start of a stopped provider stay restarts. A pick that
        can't go live (an old Darkbloom, off after trouble) is the restart it was."""
        if not MANUAL_LIVE_SWITCH or verify_runtime:
            return False
        try:
            return bool(
                previous
                and target
                and not self.manual_selection.endpoint_setup_allowed(options)
                and self.live_switch_why_not(raw, previous, target) is None
            )
        except Exception:
            log.exception('Could not tell whether the pick goes live')
            return False

    def live_switch_note(self, why, now=None):
        """Remember trouble with `darkbloom switch`: 'unavailable' (this provider can't switch
        live: off for LIVE_SWITCH_UNAVAILABLE_SECONDS) or 'timeout' (a drain past its deadline:
        LIVE_SWITCH_STRIKES in LIVE_SWITCH_STRIKE_SECONDS turn it off for LIVE_SWITCH_OFF_SECONDS).
        Moves then use `darkbloom start --model`, as before 1.64."""
        now = time.time() if now is None else now
        with self.lock:
            record = dict(self.state.get('liveSwitch') or {})
            if why == 'unavailable':
                record['offUntil'] = now + LIVE_SWITCH_UNAVAILABLE_SECONDS
            else:
                strikes = [
                    t
                    for t in record.get('strikes') or []
                    if finite(t) and now - t < LIVE_SWITCH_STRIKE_SECONDS
                ] + [now]
                record['strikes'] = strikes[-LIVE_SWITCH_STRIKES:]
                if len(strikes) >= LIVE_SWITCH_STRIKES:
                    record['offUntil'] = now + LIVE_SWITCH_OFF_SECONDS
                    record['strikes'] = []
            record['why'] = why
            record['at'] = now
            self.state['liveSwitch'] = record
            self.save()

    @logged_command('switch')
    def command_switch(self, models, options, environment, note, target=None, one_strike=False):
        """The Manager's model change as `darkbloom switch --model ... --timeout 300` (live_switch_
        why_not decided it may). Darkbloom validates the set, drains (new work refused, accepted
        requests finish), commits, and reopens on the SAME process and coordinator session.
        Raises, like command_models:
        - autopilot.REFUSED (Autopilot, 0.9.15, a held update lock, a switch or another
          operation in progress, exit 64): nothing was sent; the restart budget takes the attempt
          back and the note of the command is put back;
        - LiveSwitchUnavailable: this provider can't switch live (no live identity or live-switch
          metadata, an unknown option); nothing was changed, the caller starts the model instead;
        - CalledProcessError / TimeoutExpired otherwise.
        A drain past --timeout ends `timedOut` with admission STILL CLOSED (the daemon-state
        model_switch outcome): the same switch is sent once more, which is Darkbloom's own
        reconcile ("repeat darkbloom switch"), and the second failure is the caller's (the Manager
        restores with a restart). Never --timeout 0, never --force. A result that says neither done
        nor refused (success unconfirmed, the CLI killed) is read from daemon-state."""
        if (
            not isinstance(models, list)
            or not models
            or any(not isinstance(m, str) or not m for m in models)
            or len(set(models)) != len(models)
        ):
            raise ValueError('Invalid serving-model selection.')
        admitted = self.admitted()
        st = self.autopilot_state(options=options)
        refused = autopilot.refusal(st)
        if refused is not None:
            log.info('darkbloom switch not sent (%s)', refused.code)
            raise refused
        argv = [
            str(self.binary),
            'switch',
            *[flag for model in models for flag in ('--model', model)],
            '--timeout',
            str(LIVE_SWITCH_DRAIN_SECONDS),
        ]
        unsafe = autopilot.unsafe_argv(argv)
        if unsafe or LIVE_SWITCH_DRAIN_SECONDS <= 0:
            raise ValueError('BloomGauge never sends %s to Darkbloom.' % (unsafe or '--timeout 0'))
        with self.lock:
            before = copy.deepcopy(self.state.get('providerCommand'))
        self.note_command('switch', note)
        env = {**os.environ, **environment}
        for attempt in (1, 2):
            outcome = self.switch_once(argv, env, target or note, st)
            if outcome == 'done':
                return
            if outcome == 'timedOut':
                # Your pick's repeat is the same trouble, not a second strike: one failed pick
                # must not turn live switching off for the Manager too.
                if not (one_strike and attempt == 2):
                    self.live_switch_note('timeout')
                if attempt == 1:
                    # Admission is closed and a request outlasted the wait: Darkbloom's own repair
                    # is the same switch again. BloomGauge's note and pending marker still stand.
                    log.warning('darkbloom switch timed out in its drain; sending it once more')
                    continue
                outcome = subprocess.CalledProcessError(1, argv)  # twice: the restore takes over
            if isinstance(outcome, BaseException):
                mapped = outcome
                if isinstance(mapped, LiveSwitchUnavailable):
                    self.live_switch_note('unavailable')
                if isinstance(mapped, (LiveSwitchUnavailable, *REFUSED)):
                    self.guardian_nothing_sent(admitted)
                    with self.lock:
                        if before is None:
                            self.state.pop('providerCommand', None)
                        else:
                            self.state['providerCommand'] = before
                        self.save()
                raise mapped from None
            raise subprocess.CalledProcessError(1, argv)

    def switch_once(self, argv, env, target, st):
        """One `darkbloom switch`: 'done', 'timedOut', or the exception to raise (a refusal,
        LiveSwitchUnavailable, CalledProcessError, TimeoutExpired)."""
        before = self.last_raw()
        try:
            result = self.runner(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=LIVE_SWITCH_SECONDS,
                check=False,
                env=env,
            )
        except subprocess.TimeoutExpired as error:
            # The CLI was killed; Darkbloom's switch may have gone on without it.
            return 'done' if self.switch_landed(target) else error
        text = result.stderr
        if isinstance(text, (bytes, bytearray)):
            text = bytes(text[:2048]).decode('utf-8', 'replace')
        text = ' '.join(str(text or '')[:2048].lower().split())
        code = result.returncode
        result.stderr = result.stdout = None  # read here and dropped, never logged or reported
        if code == 0:
            return 'done'
        # A drain past --timeout: Darkbloom 0.10.0 exits 64 with "Model-switch drain deadline
        # expired ... Admission remains closed" (Mac test, Oct 23); "timedOut" is only in
        # daemon-state. Before the exit-64 refusals below, which it would otherwise be taken for.
        if any(words in text for words in TIMED_OUT_WORDS):
            return 'timedOut'
        if code == 64:
            # A ValidationError: refused before anything was sent.
            if 'autopilot owns model selection' in text:
                return AutopilotOwns(phase=st.get('phase'))
            if 'in progress' in text or 'busy' in text:
                return autopilot.DarkbloomBusy('provider-model-switch')
            # Words not known: a drain that failed (daemon-state, new since before the command)
            # is still a timeout, never "cannot switch live" (which would leave admission closed).
            if self.switch_failed_since(before):
                return 'timedOut'
            return LiveSwitchUnavailable()
        mapped = autopilot.classified(text, st)
        if mapped is not None:
            return mapped
        if self.switch_failed_since(before):
            return 'timedOut'
        # Success unconfirmed (no receipt, the provider exited): the daemon-state decides.
        return 'done' if self.switch_landed(target) else subprocess.CalledProcessError(code, argv)

    def switch_failed_since(self, before):
        """Daemon-state now says a drain or model switch failed (admission_failed) and it did not
        before the command (`before`, a reading): the command's own timeout, whatever its words."""
        if admission_failed(before):
            return False
        try:
            latest = self.read_state()
        except (OSError, ValueError, TypeError):
            return False
        return bool(latest) and admission_failed(latest)

    def switch_landed(self, target):
        """Daemon-state, a few seconds after a switch result nobody could read: it advertises
        `target` in the same session and its model_switch is not closed or failed."""
        deadline = time.monotonic() + LIVE_SWITCH_SETTLE_SECONDS
        while True:
            try:
                latest = self.read_state()
            except (OSError, ValueError, TypeError):
                latest = {}
            if (
                latest
                and same_selection(latest, target)
                and not admission_failed(latest)
                and not admission_closed(latest)
                and provider_busy(latest) != 'draining'
            ):
                return True
            if time.monotonic() >= deadline or self.stop.wait(2):
                return False

    def serves_every_download(self, options=None):
        """Darkbloom serves every downloaded model by its own setting (manager.every_download:
        provider.toml's `enabled_models = []`, or no list and no --model in the launch agent).
        `options`: launch options to find the provider.toml when the agent can't be read."""
        try:
            args = self.read_agent().get('ProgramArguments')
        except Exception:
            args = None
        if not isinstance(args, list):
            args = [a for a in options or [] if isinstance(a, str)]
        try:
            return manager.every_download(self.home, args)
        except Exception:
            log.exception('Could not read whether Darkbloom serves every downloaded model')
            return False

    def keeps_every_download(self, target, options=None, raw=None):
        """A restart for `target` keeps Darkbloom's own "every downloaded model" setting
        (serves_every_download): `target` is the models it serves by that setting, its
        advertised models in `raw`, else the downloaded ones (manager.downloaded_models), or
        neither is known. A different target is a model change (the manager's own pick), which
        only `start --model` makes."""
        if not self.serves_every_download(options):
            return False
        names = set(members(target))
        if not names:
            return False
        raw = raw if isinstance(raw, dict) else {}
        served = {m for m in raw.get('advertised_models') or [] if isinstance(m, str) and m}
        if not served:
            served = set(manager.downloaded_models(self, raw) or ())
        return not served or names == served

    def restart_same(self, target, options, environment, who, why, raw=None):
        """Restart Darkbloom on the models it serves now (`target`): `darkbloom start --model
        target` (command), except while Darkbloom serves every downloaded model by its own
        setting (keeps_every_download), where `--model` would write those names into
        provider.toml and later downloads would stop being served: then `darkbloom restart`
        (restart_service), which leaves the launch agent and provider.toml byte for byte as
        they are. For automatic restarts and restores, never for a model the person picked.
        Also `darkbloom restart` while the launch agent still names the start picker's 3+
        models and provider.toml's 1–2 decide (read_options): `--model` would rewrite the
        person's launch agent. Returns 'restart' or 'start' (what was sent). Raises what those
        raise."""
        if self.keeps_every_download(target, options, raw) or self.picker_list_left():
            self.restart_service(who, why, raw=raw, options=options, environment=environment)
            return 'restart'
        self.command(target, options, environment)
        return 'start'

    def picker_list_left(self):
        """The launch agent still names 3+ --model flags (False when unreadable)."""
        try:
            args = self.read_agent()['ProgramArguments']
        except Exception:
            return False
        return isinstance(args, list) and args.count('--model') >= 3

    @logged_command('restart')
    def restart_service(self, who, why, raw=None, options=None, environment=None, force=False):
        """`darkbloom restart`: the same launch agent, provider.toml and Autopilot enrollment
        (no --model, never --force except `force`: force_restart, a person's Force restart of a
        request that may be stuck), started again if it was stopped. The one way BloomGauge
        (re)starts a Mac enrolled in Autopilot: the model controls' Start, setup and Guardian.
        `who`/`why`: for the log. Refused before anything is sent: DarkbloomCantTakeCommands on
        0.9.15, AutopilotOwns while an Autopilot command runs, DarkbloomBusy while another process
        holds Darkbloom's update lock (`--force` too). The caller holds command_lock when it must
        not overlap another command. Raises CalledProcessError/TimeoutExpired."""
        admitted = self.admitted()
        if raw is None:
            try:
                raw = self.read_state()
            except Exception:
                raw = self.last_raw()
        if options is None:
            options = self.config_options()
        st = self.autopilot_state(raw, options)
        refused = autopilot.refusal(st, model_change=False)
        if refused is not None:
            log.info('%s: darkbloom restart not sent (%s)', who, refused.code)
            raise refused
        if environment is None:
            try:
                environment = self.read_agent().get('EnvironmentVariables') or {}
            except Exception:
                environment = {}
        environment = environment if isinstance(environment, dict) else {}
        argv = [str(self.binary), 'restart'] + (['--force'] if force else [])
        with self.lock:
            before = copy.deepcopy(self.state.get('providerCommand'))
        self.note_command('restart', selection_key(st.get('savedSelection')))
        log.info('%s: darkbloom %s (%s)', who, ' '.join(argv[1:]), why)
        try:
            self.runner(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=FORCE_RESTART_SECONDS if force else RESTART_SECONDS,
                check=True,
                env={**os.environ, **{str(k): str(v) for k, v in environment.items()}},
            )
        except subprocess.CalledProcessError as error:
            mapped = self.cli_refused(error, st, before, admitted)
            if mapped is error:
                raise
            raise mapped from None

    def force_restart(self, request_id, now=None):
        """"Force restart" from the Overview's long-request notice: {'ok': True, 'forced': True}
        when `darkbloom restart --force` was handed to a worker, else {'ok': False, 'reason'} in
        plain words. The one place BloomGauge sends --force, and only for a person's tap: Darkbloom
        must say (inference_active) that one request has run serving_now.long_request_seconds (12
        minutes, or the model's own, but 12 once the Mac proves it hung) or longer, whatever the
        holds say. A plain restart or stop would wait up to 10 minutes for that request and then
        leave Darkbloom draining (Oct 20: a looping Qwen 3.5 9B, 16 minutes).
        The request is cancelled and not paid. Not counted in the restart budget (a person's).
        A retried request ID gets the same answer."""
        now = time.time() if now is None else now
        with self.lock:
            if request_id in self.force_answers:
                return self.force_answers[request_id]
            raw = copy.deepcopy(self.raw) if isinstance(getattr(self, 'raw', None), dict) else {}
        tracker = getattr(self, 'serving_now', None)
        spell = tracker.latest(now) if tracker is not None else None
        ok, reason = serving_now.force_ok(raw, spell, now)
        if ok:
            try:
                refused = autopilot.refusal(
                    self.autopilot_state(raw, self.config_options()), model_change=False
                )
            except Exception:
                refused = None
            if refused is not None:
                ok, reason = False, str(refused)
        if ok:
            serving_now.log_hold(
                self, 'person', 'person', 'force-restart', raw.get('current_model'),
                'Force restart', serving_now.force_text(spell, now), spell, now,
                code=serving_now.FORCE_CODE, allowed=True,
            )
            threading.Thread(target=self.run_force_restart, args=(raw,), daemon=True).start()
        answer = {'ok': True, 'forced': True} if ok else {'ok': False, 'reason': reason}
        with self.lock:
            self.force_answers = {**dict(list(self.force_answers.items())[-31:]), request_id: answer}
        return answer

    def auto_force_tick(self, now, raw):
        """The automatic `darkbloom restart --force` (Andrew, Oct 21: "build the auto force
        restart"). True when it was sent this tick. Two cases, never both: (1) Darkbloom's drain
        or switch timed out, so it takes no work and earns nothing
        (provider_reporting.admission_failed), the closed admission is BloomGauge's own to repair
        (manager.repairable: never a Stop of yours or a Terminal `darkbloom stop`), and one
        request has run serving_now.auto_force_seconds (20 min, or the model's own: 26 on Qwen 3.8
        27B, whose normal full-length answer takes 21; a 65,536-token loop is done by 20 at full
        speed); (2) Oct 23, a runaway with admission open: work in flight and no
        request finished for serving_now.runaway_seconds (20 min on Gemma, else 30, of BloomGauge watching, not
        asleep or restarting), so nothing was earned for that long. Only (1) is in self.auto_force,
        which the Overview's line and the menu bar say it with (their words are about a drain).
        Once per request and at most every 30 minutes, whatever the restart then does."""
        tracker = getattr(self, 'serving_now', None)
        spell = tracker.latest(now) if tracker is not None else None
        at = runaway = None
        if spell is not None and isinstance(raw, dict):
            serving_now.note_watch(tracker, raw, spell, now)
            try:
                repairable = bool(self.manager.repairable(raw))
            except Exception:
                repairable = False
            at = serving_now.auto_force_at(raw, spell, now, repairable)
            watched = getattr(tracker, 'watched_since', None)
            runaway = serving_now.runaway_force_at(
                raw, spell, now, repairable, watched(now) if callable(watched) else None
            )
        due = at if at is not None else runaway
        with self.lock:
            self.auto_force = {'since': spell['since'], 'at': at} if at is not None else None
            recent = now - self.auto_force_sent < AUTO_FORCE_GAP_SECONDS
            again = (self.auto_force_sent_for or {}) == spell['since'] if due is not None else False
        if due is None or now < due or recent or again:
            return False
        try:
            refused = autopilot.refusal(
                self.autopilot_state(raw, self.config_options()), model_change=False
            )
        except Exception:
            refused = None
        if refused is not None:
            bloom_events.emit_throttled(
                'force-refused', 300, 'darkbloom.cmd', kind='restart-force', seconds=0,
                model=raw.get('current_model'), result=command_result(refused),
                why='drain-timeout-20min' if at is not None else runaway_why(raw),
            )  # fmt: skip
            return False
        with self.lock:
            self.auto_force_sent = now
            self.auto_force_sent_for = spell['since']
        if at is not None:
            minutes = int((now - spell['since']) // 60)
            code, text = serving_now.AUTO_FORCE_CODE, serving_now.auto_force_text(spell, now)
            why = 'automatic force restart: the drain timed out and one request ran %d min' % minutes
        else:
            began = due - serving_now.runaway_seconds(raw)  # spell start, or when the watching began
            minutes = int((now - began) // 60)
            code, text = serving_now.RUNAWAY_FORCE_CODE, serving_now.runaway_force_text(began, now)
            why = 'automatic force restart: work in flight and no request finished for %d min' % minutes
        serving_now.log_hold(
            self, 'bloomgauge', 'automatic', 'force-restart', raw.get('current_model'),
            'Automatic Force restart', text, spell, now, code=code, allowed=True,
        )
        threading.Thread(
            target=self.run_force_restart, args=(raw, 'bloomgauge', why), daemon=True
        ).start()
        return True

    def run_force_restart(self, raw, who='person', why='force restart of a request that may be stuck'):
        """force_restart's worker: `darkbloom restart --force`. Takes command_lock if it can in a
        few seconds, else goes ahead: another command waiting out the same request (a plain Stop
        draining for 10 minutes) is what the person is getting out of."""
        held = self.command_lock.acquire(timeout=5)
        try:
            self.restart_service(who, why, raw=raw, force=True)
        except Exception:
            log.exception('Force restart failed')
        finally:
            if held:
                self.command_lock.release()

    def local_models(self, config=()):
        """Every downloaded model. Since 0.9.10 `models list` shows only provider.toml's
        enabled_models unless given --all, which older CLIs reject as an unknown option."""

        def run(flags):
            result = self.runner(
                [str(self.binary), 'models', 'list', '--json', *flags, *config],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=25,
                check=True,
            )
            return json.loads(result.stdout)['models']

        if self.list_all is False:
            return run([])
        try:
            rows = run(['--all'])
        except subprocess.CalledProcessError as error:
            if self.list_all or '--all' not in f'{error.stderr or ""}{error.stdout or ""}':
                raise
            self.list_all = False
            return run([])
        self.list_all = True
        return rows

    def verify_local_target(self, target, options, catalog_optional=False):
        """Read-only disk/catalog refresh; never start a model to discover it is missing.

        `catalog_optional`: a return home to a model this Mac has served before; its files
        must still check out, but a failed catalog fetch keeps the last catalog."""
        config = [
            options[i + j]
            for i, v in enumerate(options[:-1])
            if v in ('--config', '-c')
            for j in (0, 1)
        ]
        try:
            rows = self.local_models(config)
            try:
                catalog = self.network.fetch('/v1/models/catalog')['models']
                if not isinstance(catalog, list):
                    raise ValueError()
            except Exception:
                if not catalog_optional:
                    raise
                catalog = None
            if not members(target):
                raise ValueError()
            for model in members(target):
                matches = [r for r in rows if isinstance(r, dict) and r.get('id') == model]
                if (
                    len(matches) != 1
                    or not finite(matches[0].get('size_bytes'))
                    or matches[0]['size_bytes'] <= 0
                    or matches[0].get('template_render_ok') is not True
                ):
                    raise ValueError()
            with self.lock:
                self.local = rows
                if catalog is not None:
                    self.catalog = spaced_catalog(catalog)
                    self.discovery_at = time.time()
                    self.discovery_error = None
        except Exception:
            raise DemandDeferred(
                'The selected model’s local files, working template and fresh catalog could not be verified. Keeping the current model.'
            ) from None

    def service_disabled(self):
        """True when the provider's launch agent is disabled (`darkbloom stop`: Darkbloom's Pause
        or BloomGauge's Stop; a drain until the start after it), False when it is enabled, None
        when launchctl can't tell (launch_agent_disabled)."""
        try:
            result = self.runner(
                ['/bin/launchctl', 'print-disabled', 'gui/' + str(os.getuid())],
                capture_output=True,
                text=True,
                timeout=5,
                check=True,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        disabled = launch_agent_disabled(result.stdout)
        if disabled is not None:
            bloom_events.emit_changed('service-disabled', 'service.state', disabled=disabled)
        return disabled

    def service_loaded(self):
        """True when launchd has the provider's launch agent loaded, False when it doesn't
        ("Could not find service"), None when launchctl can't tell."""
        try:
            result = self.runner(
                ['/bin/launchctl', 'print', 'gui/%d/io.darkbloom.provider' % os.getuid()],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode == 0:
            bloom_events.emit_changed('service-loaded', 'service.state', loaded=True)
            return True
        text = '%s %s' % (result.stdout or '', result.stderr or '')
        if 'Could not find service' not in text:
            return None
        bloom_events.emit_changed('service-loaded', 'service.state', loaded=False)
        return False

    def bootstrap_service(self):
        """Load the provider's launch agent, as launchd does at login. True when it loaded."""
        try:
            result = self.runner(
                ['/bin/launchctl', 'bootstrap', 'gui/%d' % os.getuid(), str(self.plist_path)],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            bloom_events.emit('darkbloom.cmd', kind='bootstrap', result='failed')
            return False
        ok = result.returncode == 0
        bloom_events.emit('darkbloom.cmd', kind='bootstrap', result='ok' if ok else 'failed')
        return ok

    def enable_service(self):
        """Enable the provider's launch agent again (`launchctl enable`), so launchd restarts it
        after a crash; nothing starts or stops. True when launchctl took it."""
        try:
            result = self.runner(
                ['/bin/launchctl', 'enable', 'gui/%d/io.darkbloom.provider' % os.getuid()],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            bloom_events.emit('darkbloom.cmd', kind='enable', result='failed')
            return False
        ok = result.returncode == 0
        bloom_events.emit('darkbloom.cmd', kind='enable', result='ok' if ok else 'failed')
        return ok

    def log_memory_projection(self, target, budget):
        """For calibrating memory admission later: the projected free memory after the unload
        against the first reading of the new session (free + inactive, and what it holds)."""
        reading = getattr(self, 'verification_memory', None)
        projected = (budget or {}).get('afterUnloadGB')
        if not reading or not finite(projected) or not all(finite(v) for v in reading):
            return
        log.info(
            'Memory after switching to %s: projected %.2f GB free after the unload; the new session saw %.2f GB free with %.2f GB loaded.',
            target,
            projected,
            *reading,
        )

    def endpoint_notice(self, options):
        """endpoint_issue, except that once ENDPOINT_FAILURES setups in a row failed for the same
        reason, the request to set it up again gives way to that reason and what to do in the app.
        A setup notice is an EndpointNotice, so a refusal made of it says what it is."""
        issue = endpoint_issue(options)
        if issue != ENDPOINT_SETUP:
            return issue
        with self.lock:
            failure = copy.deepcopy(self.state.get('endpointSetupFailure')) or {}
        fix = endpoint_fix(failure)
        return EndpointNotice(failure['cause'] + ' ' + fix if fix else issue)

    def setup_result(self, model, success, cause, detail):
        """After an attempt that was to set up the local endpoint. A failure counts while the
        launch agent still lacks the endpoint; the same cause twice in a row adds the manual fix
        to `detail`. A success, or an endpoint that is now set up, clears the count."""
        try:
            missing = endpoint_issue(self.read_options(plist_only=True)[1]) == ENDPOINT_SETUP
        except Exception:
            missing = True
        with self.lock:
            last = self.state.get('endpointSetupFailure') or {}
            if success or not missing:
                self.state.pop('endpointSetupFailure', None)
                return detail
            if not cause:
                return detail
            same = last.get('cause') == cause and last.get('model') == model
            failure = {
                'model': model,
                'cause': cause,
                'count': (last.get('count', 0) if same else 0) + 1,
                'at': time.time(),
            }
            self.state['endpointSetupFailure'] = failure
        fix = endpoint_fix(failure)
        return detail + ' ' + fix if fix else detail

    def note_dropped_environment(self, passed, saved):
        """Darkbloom rebuilds the launch agent on every start and keeps only its own allowlisted
        variables (LaunchAgent.passthroughEnvKeys), exactly as a start from Terminal does. Any
        other variable in the old agent is gone after the start. That used to happen silently;
        remember which ones, so the model controls can say so."""
        if not isinstance(passed, dict) or not isinstance(saved, dict):
            return
        # Darkbloom forwards only non-empty values (LaunchAgent.passthroughEnvironment).
        dropped = sorted(
            k for k, v in passed.items() if isinstance(k, str) and v and k not in saved
        )
        if not dropped:
            with self.lock:
                if self.state.pop('environmentDropped', None) is not None:
                    self.save()
            return
        log.warning('Darkbloom did not keep launch-agent variables after start: %s', ', '.join(dropped))
        with self.lock:
            self.state['environmentDropped'] = {'keys': dropped[:8], 'at': time.time()}
            self.save()

    def started_launch(self, requested, environment):
        """Our `darkbloom start` just returned: the launch it saved, as the baseline that
        verification then watches for outside changes.

        Darkbloom doesn't save the argv it was given. It rebuilds the launch agent from its
        parsed options (0.9.10 LaunchAgent.serviceProgramArguments): `--local-endpoint` always
        gains `--port` and `--bind` (8000 and 127.0.0.1 by default), `--coordinator-url` is
        always written, `--idle-timeout` goes to provider.toml instead and the environment keeps
        only its passthrough variables. A digest of our argv never matched that, so every
        endpoint setup read as 'Provider settings changed' and was asked for again. What it saved
        must still carry the `--local-endpoint` BloomGauge passed; verify_started checks the
        selection on every reading. `start` holds Darkbloom's provider-lifecycle lease until the
        agent is written, so another `start` can't write in between. An unreadable agent keeps
        the requested launch as the baseline."""
        for attempt in range(3):
            try:
                _, options, saved = self.read_options()
            except (OSError, ValueError, TypeError, KeyError, plistlib.InvalidFileException):
                if attempt == 2 or self.stop.wait(1):
                    return launch_signature(requested, environment)
                continue
            if '--local-endpoint' in requested and '--local-endpoint' not in options:
                raise ExternalChange('Provider settings changed during the switch.')
            self.note_dropped_environment(environment, saved)
            return launch_signature(options, saved)

    def verify_started(
        self,
        target,
        previous_session,
        timeout=360,
        expected_launch=None,
        memory_seconds=None,
        move=None,
        same_session=False,
    ):
        """`memory_seconds` bounds a pre-warm memory wait (manager); the restore path follows.
        `same_session`: the move was `darkbloom switch`, which keeps the provider process and
        its coordinator session (nothing restarts), so the reading of the session
        `previous_session` counts. `move`: see prewarm_reason. Fails only on Darkbloom's load error, a failed local
        warm-up, the deadline, or memory still short after `memory_seconds`; any other
        pre-warm reason, including one that appears just before the local request, waits."""
        if len(members(target)) == 2 and timeout == 360:
            timeout = 600
        deadline = time.time() + timeout
        memory_since = None
        idle_at = None
        previous_stats = None
        attempts = 0
        last_wait = None
        self.verification_failure = None
        self.verification_session = None
        self.verification_memory = None
        self.verifying_same_session = bool(same_session)
        with self.lock:
            expected_device = device_id(self.raw)
            account = (self.live or {}).get('account')
        rekeyed = False
        trust, trust_at = None, None  # the new session's latest trust reading, for the text
        while not self.stop.is_set() and time.time() < deadline:
            try:
                selection, options, environment = self.read_options()
                if (
                    selection != target
                    or self.service_disabled() is True
                    or (
                        expected_launch is not None
                        and launch_signature(options, environment) != expected_launch
                    )
                ):
                    raise ExternalChange('Provider settings changed during the switch.')
                d = self.read_state()
                self.readout_reading(d, previous_session, target)
                if (
                    -5 < time.time() - d.get('written_at', 0) < 15
                    and (same_session or d.get('started_at') != previous_session)
                ):
                    trust = d.get('trust') if isinstance(d.get('trust'), dict) else None
                    trust_at = time.time()
                device = device_id(d)
                if device != expected_device:
                    # Darkbloom makes a new attestation key at a start when it can't use its
                    # keychain key, so the session our own command started may carry a new
                    # device id. Accept that once, for the same account, after the provider
                    # roster matches it (refresh; the manager then adopts it: device_changed).
                    # Any other identity change fails the switch.
                    if (
                        rekeyed
                        or not device
                        or d.get('started_at') == previous_session
                        or same_session
                        or (self.live or {}).get('account') != account
                    ):
                        raise ExternalChange('Provider identity changed during the switch.')
                    with self.lock:
                        matched = bool(
                            self.device_identity_ok
                            and self.identity_device == device
                            and 0 <= time.time() - self.identity_at < 180
                            and self.identity_session == (d.get('started_at'), d.get('pid'))
                        )
                        if not matched:
                            self.next_identity = min(self.next_identity, time.time())
                            self.status = 'warming'
                            self.detail = 'Darkbloom started with a new device key. Waiting for the provider roster to match it to this Mac.'
                    if not matched:
                        self.stop.wait(2)
                        continue
                    expected_device, rekeyed = device, True
                if (
                    -5 < time.time() - d.get('written_at', 0) < 15
                    and (same_session or d.get('started_at') != previous_session)
                    and same_selection(d, target)
                    and d.get('trust', {}).get('status') == 'online'
                    and not admission_failed(d)
                ):
                    key = session_key(d)
                    if self.verification_session is not None and self.verification_session != key:
                        raise ExternalChange('Provider restarted again during switch verification.')
                    if self.verification_session is None:
                        # First reading of the new session, for calibrating the memory
                        # projection: free + inactive now, and what the new process holds.
                        with self.lock:
                            hardware = (self.live or {}).get('hardware') or {}
                        self.verification_memory = (
                            hardware.get('memoryAvailableGB'),
                            (d.get('capacity') or {}).get('gpu_memory_active_gb'),
                        )
                    self.verification_session = key
                    failure = d.get('last_model_load_error') or {}
                    if (
                        failure.get('model') in members(target)
                        and finite(failure.get('at'))
                        and failure['at'] >= d.get('started_at', 0)
                        and failure.get('model') not in d.get('warm_models', [])
                        and not self.cache_recovery_needed(d)
                    ):
                        self.verification_failure = WarmupError(
                            'Darkbloom reported a load error for the selected model.',
                            code='model-load-error',
                        )
                        return False
                    if self.served_warm(d, time.time()):
                        self.readout_note('served')
                        return True
                    reason = self.prewarm_reason(
                        d, time.time(), allow_cache_recovery=True, move=move
                    )
                    short = bool(reason) and reason.startswith('Waiting for enough available memory')
                    memory_since = (memory_since or time.time()) if short else None
                    if (
                        memory_seconds is not None
                        and memory_since is not None
                        and time.time() - memory_since >= memory_seconds
                    ):
                        self.verification_failure = WarmupError(reason, code='readiness-timeout')
                        return False
                    if reason or activity_counters(d) != previous_stats:
                        idle_at = None
                    elif idle_at is None:
                        idle_at = time.time()
                    previous_stats = activity_counters(d)
                    with self.lock:
                        self.status = 'warming'
                        self.detail = (
                            reason
                            or last_wait
                            or 'Waiting for idle capacity to pre-warm and verify the selected model.'
                        )
                    if idle_at is not None and time.time() - idle_at >= 12 and attempts < 3:
                        attempts += 1
                        try:
                            return self.perform_prewarm(
                                target, d, options, deadline=deadline, move=move
                            )
                        except WarmupDeferred as error:
                            # The selected model may be serving real work now.
                            # Reset idle proof, retain the original deadline and
                            # bound local requests; never restart/purge for this race.
                            idle_at = None
                            previous_stats = None
                            last_wait = str(error)
                            if error.code == 'readiness-changed':
                                # A recheck just before the request: nothing was sent.
                                attempts -= 1
                                if last_wait.startswith('Waiting for enough available memory'):
                                    memory_since = memory_since or time.time()
                            with self.lock:
                                self.warmup.update(
                                    status='waiting', detail=last_wait, failureCode=error.code
                                )
                        except WarmupError as error:
                            self.verification_failure = error
                            return False
                else:
                    idle_at = None
            except (OSError, ValueError, TypeError):
                pass
            self.stop.wait(2)
        if (
            trust is not None
            and trust.get('status') == 'untrusted'
            and time.time() - trust_at < 30
        ):
            # Failing attestation challenges (e.g. "no response") up to the deadline: Darkbloom
            # runs, but the network doesn't accept this session, so nothing could verify.
            reason = trust.get('reason')
            text = (
                'Darkbloom started the selected model, but the Darkbloom network had not '
                'accepted this Mac by the verification deadline'
                + (' (Darkbloom: “%s”).' % reason if isinstance(reason, str) and reason else '.')
            )
        else:
            text = 'The selected model did not become ready before the verification deadline.'
        self.verification_failure = WarmupError(
            text + (' ' + last_wait if last_wait else ''),
            code='readiness-timeout',
        )
        return False

    def clearance_note(self):
        """After a start the network verifies the new session before it sends work (serving_trust
        daemon_verifying); a pick completes on a local warm-up meanwhile. Say so."""
        try:
            waiting = daemon_verifying(self.read_state())
        except (OSError, ValueError, TypeError):
            waiting = False
        return (
            ' The Darkbloom network is still clearing this Mac to serve (it checks each new '
            'session); work arrives after that.'
            if waiting
            else ''
        )

    def target_serving_after_wait(
        self, target, previous_session, device, expected_launch, same_session=False
    ):
        """Read-only late proof; never accept another session, stop or selection.
        `same_session`: after `darkbloom switch` the session is the one that was running."""
        try:
            selection, options, environment = self.read_options()
            raw = self.read_state()
            return bool(
                not self.stop.is_set()
                and self.service_disabled() is False
                and selection == target
                and launch_signature(options, environment) == expected_launch
                and device_id(raw) == device
                and (same_session or raw.get('started_at') != previous_session)
                and same_selection(raw, target)
                and getattr(self, 'verification_session', None) == session_key(raw)
                and self.served_warm(raw, time.time())
            )
        except (OSError, ValueError, TypeError):
            return False

    def recovery_ready(self, previous, target, device, timeout=60, expected_launch=None):
        """Never recover by forcibly restarting work that arrived during warm-up."""
        deadline = time.time() + timeout
        idle_at = None
        reference = None
        self.recovery_block_code = 'idle-not-verified'
        while not self.stop.is_set() and time.time() < deadline:
            try:
                selection, options, environment = self.read_options()
                d = self.read_state()
                if (
                    selection not in (previous, target)
                    or device_id(d) != device
                    or self.service_disabled() is not False
                    or expected_launch is not None
                    and launch_signature(options, environment) != expected_launch
                ):
                    self.recovery_block_code = 'provider-changed'
                    return None
                sample = (session_key(d), activity_counters(d))
                if (
                    not same_selection(d, selection)
                    or sample[1] is None
                    or d.get('inference_active') is not False
                    or not -5 < time.time() - d.get('written_at', 0) < 15
                ):
                    idle_at = None
                elif sample != reference:
                    idle_at = time.time()
                elif idle_at is not None and time.time() - idle_at >= 12:
                    return d
                reference = sample
            except (OSError, ValueError, TypeError):
                idle_at = None
                self.recovery_block_code = 'resource-or-identity'
            self.stop.wait(2)
        if self.stop.is_set():
            self.recovery_block_code = 'provider-changed'
        return None

    def recovery_identity(self, raw, account, device, now, move=None):
        """Fresh hardware proof permits restoration, never serving eligibility. `move`: see
        environment_reason."""
        with self.lock:
            live = copy.deepcopy(self.live) or {}
            observed = copy.deepcopy(self.raw)
        hardware_at = live.get('hardware', {}).get('at')
        if (
            live.get('account') != account
            or live.get('device') != device
            or device_id(raw) != device
            or session_key(raw) != session_key(observed)
            or not finite(raw.get('written_at'))
            or not -5 < now - raw['written_at'] < 15
            or not finite(hardware_at)
            or not -5 < now - hardware_at < 15
            or not daemon_authorized(raw)
            or matching_process(process_identity(raw)) is not True
            or self.environment_reason(live, now, manual=True, move=move)
        ):
            return False
        try:
            return roster_identity(
                raw, self.network.fetch('/v1/providers/attestation')['providers']
            )['hardwareVerified']
        except (OSError, ValueError, TypeError, KeyError):
            return False

    def memory_override(self, target):
        """"Switch anyway" (Andrew, Oct 4) for the person's queued pick of `target`: BloomGauge's
        memory estimate doesn't hold it; Darkbloom's own load check decides."""
        with self.lock:
            rid = self.state.get('requestId')
            return bool(
                rid
                and self.state.get('requestedMemoryOverride') == rid
                and self.state.get('requestedModel') == target
                and (self.state.get('requestedKind') or '').startswith('manual')
            )

    def switch(self, previous, target, account, device):
        start = time.time()
        command_started = None
        command_returned = None
        attempted = False
        success = False
        recovered = False
        deferred = False
        detail = ''
        options = []
        environment = {}
        auto_run = None
        decision = {}
        known_working = False
        failure_stage = 'preflight'
        failure_record = None
        written = None  # the launch Darkbloom saved for our start (started_launch)
        budget_refusal = None  # why the restart budget held the in-switch restore
        cause = None  # why it failed, for repeated endpoint-setup failures
        external = False
        refusal = None  # Darkbloom Autopilot or 0.9.15: refused, nothing sent (autopilot.py)
        drained = False  # the start failed in Darkbloom's own drain (manager.drain_timed_out)
        by_pick = False  # your pick goes by `darkbloom switch` (manual_live)
        live = False  # this move goes by `darkbloom switch` (decided before the command)
        with self.lock:
            request_kind = self.state.get('requestedKind') or ''
            request_id = self.state.get('requestId')
            pending = copy.deepcopy(self.state.get('pending')) or {}
            request_kind = request_kind or pending.get('kind') or ''
            # The manager never pauses after a failed automatic move (manager.switch_failed).
            managed = request_kind == 'demand' and manager.active(self.state)
            # Which voluntary-move checks apply (environment_reason `move`). A return home
            # also skips the readiness preflight; an excursion start meets the daily limit.
            move = (
                'manual'
                if request_kind.startswith('manual')
                else 'home'
                if managed and pending.get('demandKind') == 'home'
                else None
            )
            excursion = managed and pending.get('demandKind') in VOLUNTARY_KINDS
            saved_policy = copy.deepcopy(self.state.get('demandPolicy'))
            # A manual pick made under the manager: automatic control resumes after it.
            picked = bool(
                request_id
                and ((self.state.get('manager') or {}).get('resume') or {}).get('id') == request_id
            )
            automatic = request_kind == 'demand'
            verify_runtime = bool(
                request_kind == 'manual'
                and self.state.get('mode') == 'observe'
                and pending.get('kind') == 'manual'
                and pending.get('verifyRuntime') is True
                and self.state.get('requestedVerifyRuntime') is True
                and pending.get('requestId') == request_id
                and request_id
                and pending.get('model') == target == self.state.get('requestedModel')
            )
            selected_operation = bool(
                pending.get('selectionAction')
                and (self.state.get('selectionRequest') or {}).get('id') == request_id
                and request_id
                and request_kind == 'manual'
            )
            setup_requested = bool(
                selected_operation
                and (self.state.get('selectionRequest') or {}).get('setupEndpoint') is True
            )
        with self.command_lock:
            self.readout_start(request_kind, request_id, previous, target, pending, picked)
            try:
                model, options, environment = self.read_options()
                raw = self.read_state()
                # Enrolled in Darkbloom Autopilot (any phase), an Autopilot command running, or
                # Darkbloom 0.9.15: no model command at all, before any check or event.
                refused = autopilot.refusal(self.autopilot_state(raw, options))
                if refused is not None:
                    raise refused
                with self.lock:
                    reference = copy.deepcopy(self.raw)
                    identity_matches = bool(
                        self.live
                        and self.live.get('account') == account
                        and self.identity_session == (raw.get('started_at'), raw.get('pid'))
                    )
                    timed_pause = bool(
                        pending.get('afterIdleTimeout') is True
                        and manual_pause_due(self.state, time.time())
                        and pending.get('kind') == 'manual'
                        and pending.get('model') == target == self.state.get('requestedModel')
                        and pending.get('requestId') == request_id
                        and pending.get('requestedAt') == self.state.get('requestedAt')
                    )
                    if automatic and (
                        self.state['mode'] != 'demand'
                        or pending.get('model') != target
                        or self.state.get('requestedModel')
                    ):
                        raise ExternalChange(
                            'Automatic switching was paused or replaced before its command started.'
                        )
                if (
                    self.stop.is_set()
                    or self.service_disabled() is not False
                    or model != previous
                    or not same_selection(raw, previous)
                    or session_key(raw) != session_key(reference)
                    or device_id(raw) != device
                    or not identity_matches
                    or (pending.get('session') and pending['session'] != session_key(raw))
                    or (
                        pending.get('launchSignature')
                        and pending['launchSignature'] != launch_signature(options, environment)
                    )
                ):
                    raise ExternalChange(
                        'The provider session or launch settings changed before the switch.'
                    )
                if excursion:
                    # The daily limit counts excursion starts and moves to the recommended
                    # model. Check it before the cleanup, CLI listing and catalog fetch that a
                    # refused move would waste.
                    try:
                        limit = self.demand_auto.excursion_limit(
                            account, device, saved_policy, time.time(), pending.get('demandKind')
                        )
                    except ValueError as error:
                        raise DemandDeferred(str(error)) from None
                    if limit:
                        raise DemandDeferred(limit)
                clearing = (
                    self.clearing_needed(target, raw, time.time())
                    if request_kind == 'demand' and target != previous
                    else None
                )
                cleaned = target != previous and self.purge_before_load(target)
                self.readout_purged(target != previous, cleaned)
                if clearing and cleaned != 'measured':
                    # B38: it fits only after clearing macOS's file cache, and the cache wasn't
                    # cleared and measured again: no load, and no hour's hold (nothing was tried).
                    why = (
                        'no memory reading arrived after clearing it'
                        if cleaned
                        else getattr(self, 'purge_skip', None) or 'it can’t be cleared now'
                    )
                    log.info('Switch to %s held before any load: it needs the file cache cleared '
                             'first, and %s.', target, why)  # fmt: skip
                    raise DemandDeferred(
                        '%s fits only after clearing macOS’s file cache, and %s; keeping the '
                        'current model.' % (selection_label(target), why.rstrip('.'))
                    )
                if cleaned:
                    # Every later check, including memory, uses post-purge readings.
                    purged = self.read_state()
                    if (
                        session_key(purged) != session_key(raw)
                        or device_id(purged) != device
                        or not same_selection(purged, previous)
                    ):
                        raise ExternalChange(
                            'The provider session changed during file-cache cleanup.'
                        )
                    raw = purged
                if (
                    not finite(raw.get('written_at'))
                    or not -5 < time.time() - raw['written_at'] < 10
                    or activity_counters(raw) is None
                    or activity_counters(reference) is None
                ):
                    raise ValueError(
                        'Current work counters or provider readings could not be verified.'
                    )
                if any(
                    new < old
                    for new, old in zip(activity_counters(raw), activity_counters(reference))
                ):
                    raise ValueError('Provider work counters reset before the switch.')
                graceful = graceful_drain(raw)
                if (
                    raw.get('inference_active') is True or not same_activity(raw, reference)
                ) and not (timed_pause or automatic or graceful):
                    raise WorkResumed()
                if not isinstance(raw.get('inference_active'), bool):
                    raise ValueError('Provider activity could not be verified.')
                known_working = readiness(
                    raw,
                    self.warmup,
                    time.time(),
                    self.identity_ok and 0 <= time.time() - self.identity_at < 180,
                    False,
                )['counting']
                if automatic or verify_runtime or selected_operation:
                    known = move == 'home' and self.known_target(
                        move, target, self.live, time.time()
                    )
                    self.verify_local_target(
                        target, options, **({'catalog_optional': True} if known else {})
                    )
                budget = self.selection_budget(target, self.live or {}, raw, manual=verify_runtime)
                # Measured again after the cleanup. A move that needed the file-cache credit must
                # now fit with its headroom and keep Darkbloom's pressure after the load at or
                # under PRESSURE_TARGET (B38); every move must fit at least.
                short = self.clearing_short(budget, target, clearing)
                if short and not clearing and self.memory_override(target):
                    short = None  # "Switch anyway": Darkbloom's own load check decides
                if (
                    not budget
                    or short
                    or self.wait_reason(
                        self.live,
                        time.time(),
                        request_kind.startswith('manual'),
                        move=move,
                        target=target,
                    )
                ):
                    if request_kind == 'demand':
                        if short and cleaned:
                            # The cleanup didn't free enough: no credit (and no cleanup for a
                            # refused reload) for this model for PURGE_SHORTFALL_HOLD.
                            with self.lock:
                                self.state['purgeShortfall'] = shortfall_record(
                                    self.state.get('purgeShortfall'), target, time.time()
                                )
                                self.save()
                        if short and clearing:
                            log.info('Switch to %s held before any load: %s', target, short)
                            raise DemandDeferred(short + ' Keeping the current model.')
                        raise DemandDeferred(
                            'Memory, power or fresh source readings changed; keeping the current model.'
                        )
                    raise ValueError(
                        'Memory, power, hardware or source readings changed before restart.'
                    )
                if request_kind == 'demand':
                    with self.lock:
                        if self.state['mode'] != 'demand':
                            raise ExternalChange(
                                'Demand following was paused before its command started.'
                            )
                    verified = (
                        self.identity_ok
                        and time.time() - self.identity_at < 180
                        and self.identity_session == (raw.get('started_at'), raw.get('pid'))
                    )
                    # Leaving a model that is not counting is fine when going home.
                    if (
                        move != 'home'
                        and not readiness(raw, self.warmup, time.time(), verified, False)[
                            'counting'
                        ]
                    ):
                        raise DemandDeferred(
                            'The current model is no longer freshly warm and routable; holding the switch.'
                        )
                    stall_restart = pending.get('demandKind') == 'stall-restart'
                    if stall_restart:
                        # Before confirm_restart records the ladder's step as taken.
                        user = pending.get('stallTrigger') == 'user'  # yours: beta 54
                        refused = self.guardian_check(
                            'stall.restart', 'manual' if user else 'recovery', target=target,
                            raw=raw, down=False, **({'person': True} if user else {}),
                        )  # fmt: skip
                        if refused:
                            raise DemandDeferred(refused)
                        with self.lock:
                            rules = demand_policy(self.state.get('demandPolicy'))
                        decision = (
                            self.stall.confirm_restart(
                                account, device, raw, target, rules, time.time()
                            )
                            if target == previous
                            else None
                        )
                        if not decision:
                            raise DemandDeferred(
                                'Work resumed or the stall changed before the restart. Keeping the current session.'
                            )
                    else:
                        decision = self.demand_decision(
                            time.time(), raw=raw, preflight=getattr(self, 'demand_preflight', None)
                        )
                    if not stall_restart and (
                        decision.get('target') != target
                        or (
                            pending.get('demandKind')
                            and decision.get('kind') != pending['demandKind']
                        )
                    ):
                        raise DemandDeferred(
                            'The net earnings or demand opportunity changed before restart. Keeping the current model and scanning again.'
                        )
                    # Work may advance during preflight. Identity, monotonic
                    # counters, settings and readiness still must be verified.
                    final = self.read_state()
                    selection, final_options, final_environment = self.read_options()
                    if (
                        selection != previous
                        or session_key(final) != session_key(raw)
                        or device_id(final) != device
                        or not same_selection(final, previous)
                        or final_options != options
                        or final_environment != environment
                        or self.service_disabled() is not False
                    ):
                        raise ExternalChange('Provider changed during the automatic preflight.')
                    if (
                        not finite(final.get('written_at'))
                        or not -5 < time.time() - final['written_at'] < 10
                        or not isinstance(final.get('inference_active'), bool)
                        or activity_counters(final) is None
                        or any(
                            new < old
                            for new, old in zip(activity_counters(final), activity_counters(raw))
                        )
                    ):
                        raise DemandDeferred(
                            'Fresh monotonic provider activity could not be verified before restart.'
                        )
                    final_budget = self.selection_budget(target, self.live or {}, final)
                    need = (
                        final_budget['requiredGB']
                        + fit_proof.headroom(final_budget, decision['policy']['memoryHeadroomGB'])
                        if final_budget
                        else None
                    )
                    late = (
                        'no memory reading'
                        if not final_budget
                        else 'memory: %.2f GB free after the unload, %.2f GB needed with the headroom'
                        % (final_budget['afterUnloadGB'], need)
                        if final_budget['afterUnloadGB'] < need
                        else self.wait_reason(self.live, time.time(), move=move, target=target)
                    )
                    if not late and move != 'home' and not readiness(
                        final, self.warmup, time.time(), verified, False
                    )['counting']:
                        late = 'the current model is not counting'
                    if late:
                        # Said in the log: the card's sentence below names no cause (Oct 30).
                        log.info('Switch to %s deferred at the last check: %s', target, late)
                        raise DemandDeferred(
                            'Memory or source freshness changed during preflight; keeping the current model.'
                        )
                    with self.lock:
                        if self.stop.is_set() or self.state['mode'] != 'demand':
                            raise ExternalChange('Demand following was paused.')
                        decision['activeAtDispatch'] = final['inference_active']
                        decision['workAdvancedDuringPreflight'] = not same_activity(final, raw)
                        try:
                            auto_run = (
                                self.demand_auto.begin_recovery
                                if stall_restart
                                else self.demand_auto.begin_manager
                            )(account, device, decision, time.time())
                        except ValueError as error:
                            raise DemandDeferred(str(error)) from None
                        self.state['pending']['autoRunId'] = auto_run
                        self.save()
                if verify_runtime or selected_operation:
                    # Discovery may take seconds. Recheck the exact acknowledged
                    # request and current work immediately before changing service.
                    final = self.read_state()
                    selection, final_options, final_environment = self.read_options()
                    with self.lock:
                        if (
                            self.stop.is_set()
                            or self.state['mode'] != 'observe'
                            or self.state.get('requestedKind') != 'manual'
                            or self.state.get('requestedModel') != target
                            or self.state.get('requestId') != request_id
                            or (
                                verify_runtime
                                and self.state.get('requestedVerifyRuntime') is not True
                            )
                            or self.state.get('pending') != pending
                            or selection != previous
                            or session_key(final) != session_key(raw)
                            or device_id(final) != device
                            or not same_selection(final, previous)
                            or final_options != options
                            or final_environment != environment
                            or self.service_disabled() is not False
                        ):
                            raise ExternalChange(
                                'Provider or manual verification request changed during preflight.'
                            )
                    if (
                        not finite(final.get('written_at'))
                        or not -5 < time.time() - final['written_at'] < 10
                        or not isinstance(final.get('inference_active'), bool)
                        or activity_counters(final) is None
                        or any(
                            new < old
                            for new, old in zip(activity_counters(final), activity_counters(raw))
                        )
                    ):
                        raise ValueError(
                            'Fresh provider work could not be verified before the manual switch.'
                        )
                    if (final['inference_active'] or not same_activity(final, raw)) and not (
                        timed_pause or graceful
                    ):
                        raise WorkResumed()
                    final_budget = self.selection_budget(
                        target, self.live or {}, final, manual=verify_runtime
                    )
                    if (
                        (verify_runtime and not known_working)
                        or not final_budget
                        or (
                            final_budget['afterUnloadGB'] < final_budget['requiredGB']
                            and not self.memory_override(target)
                        )
                        or self.wait_reason(self.live, time.time(), manual=True, move='manual')
                    ):
                        raise ValueError(
                            'Readiness, memory, power or verification eligibility changed. Keeping the current model.'
                        )
                # Every check passed: the restart budget has the last word (guardian_budget).
                # A pick is recorded, never refused; a stall restart or a restore is a repair,
                # and only a restore (a Mac that is down) may pass the hourly cap once.
                demand_kind = pending.get('demandKind')
                # The Manager's change of models goes by `darkbloom switch` where Darkbloom can
                # (no restart, no new attestation); everything else is `start --model`/restart.
                live = False
                # Your pick of other models goes the same way (manual_live); the pick waited for
                # its quiet moment before this command started (tick).
                by_pick = bool(
                    request_kind == 'manual'
                    and target != previous
                    and not setup_requested
                    and not pending.get('liveHung')
                    and self.manual_live(raw, previous, target, options, verify_runtime)
                )
                if pending.get('liveHung') and request_kind == 'manual':
                    log.info('Pick of %s by start: the request in the way is proven hung', target)
                if (automatic and managed or by_pick) and target != previous:
                    why_not = self.live_switch_why_not(raw, previous, target)
                    live = why_not is None
                    if not live:
                        log.info('Switch to %s by start: %s', target, why_not)
                if live and not by_pick:
                    # Before the budget, so a wait never counts as an attempt.
                    waiting = serving_now.live_switch_wait(
                        self,
                        raw,
                        target=target,
                        who='optimizer.switch:' + str(demand_kind or request_kind or 'switch'),
                        why='From %s to %s (%s).' % (previous, target, demand_kind or request_kind),
                    )
                    if waiting:
                        self.readout_note('budget-stop', why=waiting)
                        raise DemandDeferred(waiting)
                def budget_check(live_now):
                    return self.guardian_check(
                        'optimizer.switch:' + str(demand_kind or request_kind or 'switch'),
                        'manual'
                        if request_kind.startswith('manual')
                        or pending.get('stallTrigger') == 'user'
                        or pending.get('byPerson')
                        else 'recovery'
                        if request_kind == 'restore' or demand_kind == 'stall-restart'
                        else 'voluntary',
                        'Darkbloom stopped paying this Mac’s base reward.'
                        if pending.get('stallTrigger') == 'base'
                        else 'You asked for a restart.'
                        if pending.get('stallTrigger') == 'user'
                        else 'Work stopped while network demand held.'
                        if demand_kind == 'stall-restart'
                        else 'From %s to %s (%s).'
                        % (previous, target, demand_kind or request_kind),
                        target=target,
                        raw=raw,
                        record=True,
                        action='restart' if target == previous else 'switch',
                        live=live_now,
                        down=request_kind == 'restore',
                        returning=move == 'home',
                        **({'person': True} if pending.get('stallTrigger') == 'user' else {}),
                    )
                refused = budget_check(live)
                if refused:
                    self.readout_note('budget-stop', why=refused)
                    if automatic:
                        raise DemandDeferred(refused)
                    raise ValueError(refused)
                self.readout_note('allowed')
                self.store.event(
                    account,
                    device,
                    start,
                    'switching',
                    target,
                    'Restarting '
                    + shown(self, target)
                    + ' on the same model because Darkbloom stopped paying this Mac’s base reward.'
                    if target == previous and pending.get('stallTrigger') == 'base'
                    else 'Restarting '
                    + shown(self, target)
                    + ' on the same model because you asked for a restart.'
                    if target == previous and pending.get('stallTrigger') == 'user'
                    else 'Restarting '
                    + shown(self, target)
                    + ' on the same model because work stopped while network demand held.'
                    if target == previous and pending.get('demandKind') == 'stall-restart'
                    else 'Restarting from '
                    + shown(self, previous)
                    + ' for your pick. A request had run for %s with no sign of progress, so BloomGauge did not try a switch without a restart, which would only wait for it. Darkbloom finishes accepted requests first, and BloomGauge’s own limit ends one that is stuck.'
                    % serving_now.duration_text(pending.get('liveForcedAfter') or 0)
                    if request_kind == 'manual' and pending.get('liveHung')
                    else 'Switching from '
                    + shown(self, previous)
                    + ' for your pick, without restarting Darkbloom. It refuses new work and finishes accepted requests first.'
                    + (
                        ' A request had run for %s, longer than is usual for this model, so BloomGauge stopped waiting for it.'
                        % serving_now.duration_text(pending['liveForcedAfter'])
                        if pending.get('liveForcedAfter')
                        else ''
                    )
                    if live and by_pick
                    else 'Switching from '
                    + shown(self, previous)
                    + ' for a qualified automatic move, without restarting Darkbloom. It refuses new work and finishes accepted requests first.'
                    if live
                    else 'Restarting from '
                    + shown(self, previous)
                    + (
                        ' for a qualified automatic switch. Darkbloom refuses new work and finishes accepted requests first.'
                        if automatic and graceful
                        else ' for a qualified automatic switch, without waiting for idle time. Active requests may be interrupted.'
                        if automatic
                        else ' now. Darkbloom refuses new work and finishes accepted requests first.'
                        if graceful
                        else ' after the authorized five-minute manual idle timeout. Active requests may be interrupted.'
                        if timed_pause
                        else ' after an observed idle period.'
                    ),
                )
                if selected_operation and self.manual_selection.endpoint_setup_allowed(options):
                    options = list(options) + ['--local-endpoint']
                with self.lock:
                    if selected_operation:
                        self.warmup = {}
                command_started = time.time()
                attempted = True
                failure_stage = 'start'
                self.manager.commanded(target, command_started)
                self.readout_note('command-start', live=live)
                if live:
                    try:
                        self.command_switch(
                            members(target),
                            options,
                            environment,
                            target,
                            **({'one_strike': True} if by_pick else {}),
                        )
                    except LiveSwitchUnavailable:
                        live = False  # nothing changed: the same move by `start --model`
                        log.info('Darkbloom can’t switch live here; starting %s instead', target)
                        # A restart after all: the restart cap, back-off and quarantine have the
                        # word the live check did not give them, and the start is counted.
                        refused = budget_check(False)
                        if refused:
                            attempted = False
                            raise DemandDeferred(refused)
                        self.readout_note('command-start', live=False)
                        self.command(target, options, environment)
                elif target == previous and not request_kind.startswith('manual'):
                    # An automatic restart on the same models (a stall restart, a restore): a
                    # plain `darkbloom restart` while Darkbloom serves every downloaded model by
                    # its own setting (B52: `--model` would make that a fixed list).
                    self.restart_same(
                        target, options, environment, 'optimizer.' + (request_kind or 'restart'),
                        'Restarting %s (%s)' % (target, demand_kind or request_kind), raw=raw,
                    )  # fmt: skip
                else:
                    self.command(target, options, environment)
                command_returned = time.time()  # after a >= 0.9.9 drain: the load starts
                self.readout_note('command-done', live=live)
                failure_stage = 'verify'
                written = self.started_launch(options, environment)
                success = self.verify_started(
                    target,
                    raw.get('started_at'),
                    360,
                    written,
                    # The manager bounds a pre-warm memory wait, then restores (manager.py).
                    **({'memory_seconds': manager.MEMORY_WAIT_SECONDS} if managed else {}),
                    **({'move': move} if move else {}),
                    **({'same_session': True} if live else {}),
                )
                self.log_memory_projection(target, budget)
                if not success:
                    raise getattr(self, 'verification_failure', None) or WarmupError(
                        'The selected model did not become ready before the verification deadline.',
                        code='readiness-timeout',
                    )
                self.readout_note('verified')
                detail = (
                    shown(self, target)
                    + ' is loaded. Successful decode and loaded-model status verified.'
                    + self.clearance_note()
                )
            except REFUSED as error:
                # Nothing was sent (refused up front, or Darkbloom refused before any drain):
                # never a failed switch (no failure record or event, block or Manager pause).
                refusal = error
                attempted = False
                detail = str(error)
                self.readout_note('held', why=detail)
            except WorkResumed:
                with self.lock:
                    deferred = bool(
                        (
                            request_kind.startswith('manual')
                            and self.state.get('requestedModel') == target
                            and self.state.get('requestId') == request_id
                        )
                        or (request_kind == 'demand' and self.state['mode'] == 'demand')
                    )
                detail = (
                    'Work arrived before restart. Demand following will recheck the opportunity after a new idle period.'
                    if request_kind == 'demand' and deferred
                    else 'Work arrived before the restart. Your selection is still queued; waiting for a new 12-second idle period.'
                    if deferred
                    else 'Work arrived before the restart. No restart was sent; automatic switching is paused.'
                )
                self.readout_note('held' if deferred else 'failed', stage=failure_stage, why=detail)
            except DemandDeferred as error:
                with self.lock:
                    deferred = self.state['mode'] == 'demand'
                    self.state.pop('demandProposal', None)
                detail = str(error)
                self.readout_note('held' if deferred else 'failed', stage=failure_stage, why=detail)
            except ExternalChange as error:
                external = True
                with self.lock:
                    # The result text follows the state now: the user may have turned it off.
                    managed = managed and manager.active(self.state)
                taken = (
                    self.manager.not_taken(target) if attempted and (managed or picked) else None
                )
                cause = taken or str(error).strip() or None
                if taken:
                    # BloomGauge's own command did not take: a failed switch, never a user change.
                    failure_record = {
                        'model': target,
                        'stage': failure_stage,
                        'code': 'unknown',
                        'recovery': 'blocked',
                        'recoveryCode': 'provider-changed',
                    }
                    detail = taken + (
                        '. The manager restores a working model.'
                        if managed
                        else '. Your pick is kept; the manager starts or restores it.'
                    )
                else:
                    # Name the check that fired (there are many); the generic text is the fallback.
                    cause = str(error).strip() or (
                        'The provider was stopped or its model or launch settings changed during the switch.'
                    )
                    detail = cause + (
                        ' Automatic control continues and keeps that change.'
                        if managed or picked
                        else ' Automatic switching is paused; your manual choice is preserved.'
                    )
                self.readout_failed(
                    failure_stage, (failure_record or {}).get('code'), cause or detail, target
                )
            except Exception as error:
                with self.lock:
                    managed = managed and manager.active(self.state)
                code = (
                    error.code
                    if isinstance(error, WarmupError)
                    else 'startup-timeout'
                    if failure_stage == 'start' and isinstance(error, subprocess.TimeoutExpired)
                    else 'startup-command'
                    if failure_stage == 'start'
                    else 'unknown'
                )
                if code not in diagnostics.SWITCH_FAILURE_CODES or code == 'unknown':
                    # A problem report shows this failure only as 'unknown' (7e52d454, Oct 7: a
                    # Manager move, nothing logged). The type and traceback in bloom.log make the
                    # next one diagnosable; identical lines are written once a minute (bloom_log).
                    log.warning(
                        'Switch to %s failed at %s with an unclassified error (%s, code %s)',
                        target,
                        failure_stage,
                        type(error).__name__,
                        code,
                        exc_info=error,
                    )
                primary = (
                    str(error)
                    if isinstance(error, WarmupError)
                    else 'Darkbloom’s start command timed out.'
                    if code == 'startup-timeout'
                    else 'Darkbloom’s start command failed.'
                    if code == 'startup-command'
                    else 'The switch could not be verified from current provider readings.'
                )
                # Failed in Darkbloom's own drain, not in the start: a request outlasted it, the
                # old model still runs with admission closed, and the target was never tried.
                drained = failure_stage == 'start' and self.start_drain_timed_out(raw, live)
                if drained:
                    primary = manager.drain_timed_out_text(
                        shown(self, target), seconds=LIVE_SWITCH_DRAIN_SECONDS if live else None
                    )
                cause = primary
                failure_record = {
                    'model': target,
                    'stage': failure_stage,
                    'code': code,
                    'recovery': 'not-attempted',
                    'recoveryCode': 'none',
                    # A live switch of yours that failed in its drain is BloomGauge's to reopen
                    # (manager.moved_by_bloomgauge), as the Manager's own move is.
                    **({'live': True} if live and by_pick and drained else {}),
                }
                late_allowed = failure_stage == 'verify' and code in (
                    'readiness-timeout',
                    'warmup-capacity',
                    'warmup-transport',
                )
                expected_launch = written or launch_signature(options, environment)
                if (
                    attempted
                    and late_allowed
                    and self.target_serving_after_wait(
                        target,
                        raw.get('started_at'),
                        device,
                        expected_launch,
                        same_session=live,
                    )
                ):
                    success = True
                    self.readout_note('verified')
                    detail = (
                        shown(self, target)
                        + ' is loaded. Serving output verified after a delayed warm-up.'
                    )
                elif (
                    attempted
                    and known_working
                    and not self.stop.is_set()
                    and self.service_disabled() is False
                ):
                    self.readout_failed(
                        failure_stage,
                        code,
                        primary,
                        target,
                        previous if previous != target else None,
                    )
                    try:
                        before = self.recovery_ready(previous, target, device, 60, expected_launch)
                        if late_allowed and self.target_serving_after_wait(
                            target,
                            raw.get('started_at'),
                            device,
                            expected_launch,
                            same_session=live,
                        ):
                            success = True
                            self.readout_note('verified')
                        if not success:
                            if before is None:
                                failure_record.update(
                                    recovery='blocked',
                                    recoveryCode=getattr(
                                        self, 'recovery_block_code', 'idle-not-verified'
                                    ),
                                )
                                raise ExternalChange('No safe idle recovery window.')
                            failure_record.update(
                                recovery='blocked', recoveryCode='resource-or-identity'
                            )
                            self.verify_local_target(previous, options)
                            recovery_budget = self.selection_budget(
                                previous, self.live or {}, before or {}
                            )
                            if (
                                recovery_budget
                                and recovery_budget['afterUnloadGB']
                                >= recovery_budget['requiredGB']
                                and self.recovery_identity(
                                    before, account, device, time.time(), move='restore'
                                )
                            ):
                                selection, latest_options, latest_environment = self.read_options()
                                latest = self.read_state()
                                if (
                                    self.stop.is_set()
                                    or self.service_disabled() is not False
                                    or selection not in (previous, target)
                                    or launch_signature(latest_options, latest_environment)
                                    != expected_launch
                                    or session_key(latest) != session_key(before)
                                    or device_id(latest) != device
                                    or not same_selection(latest, selection)
                                    or not same_activity(latest, before)
                                    or latest.get('inference_active') is not False
                                    or not finite(latest.get('written_at'))
                                    or not -5 < time.time() - latest['written_at'] < 15
                                    or not self.recovery_identity(
                                        latest, account, device, time.time(), move='restore'
                                    )
                                ):
                                    raise ExternalChange(
                                        'Provider or launch settings changed before recovery.'
                                    )
                                # Network proof can take time. Re-read local work and
                                # settings afterwards; do not restart work that arrived.
                                final = self.read_state()
                                selection, latest_options, latest_environment = self.read_options()
                                final_budget = self.selection_budget(
                                    previous, self.live or {}, final
                                )
                                if (
                                    self.stop.is_set()
                                    or self.service_disabled() is not False
                                    or selection not in (previous, target)
                                    or launch_signature(latest_options, latest_environment)
                                    != expected_launch
                                    or session_key(final) != session_key(before)
                                    or device_id(final) != device
                                    or not same_selection(final, selection)
                                    or not same_activity(final, before)
                                    or final.get('inference_active') is not False
                                    or not finite(final.get('written_at'))
                                    or not -5 < time.time() - final['written_at'] < 15
                                    or not final_budget
                                    or final_budget['afterUnloadGB'] < final_budget['requiredGB']
                                    or self.environment_reason(
                                        self.live, time.time(), manual=True, move='restore'
                                    )
                                ):
                                    raise ExternalChange(
                                        'Work, settings or resources changed after recovery verification.'
                                    )
                                # A repair of a dark Mac (the previous model is not loaded any
                                # more); after the user's own pick it is part of that pick.
                                budget_refusal = self.guardian_check(
                                    'optimizer.switch-restore',
                                    'manual' if request_kind.startswith('manual') else 'recovery',
                                    'The switch to %s failed; restoring %s.' % (target, previous),
                                    target=previous,
                                    raw=final,
                                    record=True,
                                    down=True,
                                )
                                if budget_refusal:
                                    raise ExternalChange(budget_refusal)
                                failure_record.update(
                                    recovery='failed', recoveryCode='restore-not-ready'
                                )
                                self.manager.commanded(previous, time.time())
                                self.readout_restore(previous)
                                try:
                                    # A plain `darkbloom restart` while Darkbloom still serves
                                    # every downloaded model by its own setting (B52).
                                    self.restart_same(
                                        previous, options, environment,
                                        'optimizer.switch-restore',
                                        'The switch to %s failed; restoring %s' % (target, previous),
                                        raw=final,
                                    )  # fmt: skip
                                except REFUSED as error:
                                    budget_refusal = str(error)  # nothing sent
                                    failure_record.update(
                                        recovery='blocked', recoveryCode='provider-changed'
                                    )
                                    raise
                                self.readout_note('command-done')
                                expected_launch = self.started_launch(options, environment)
                                recovered = self.verify_started(
                                    previous,
                                    before.get('started_at'),
                                    360,
                                    expected_launch,
                                    move='restore',
                                )
                                self.readout_restored(recovered)
                                if recovered:
                                    failure_record.update(
                                        recovery='restored', recoveryCode='restored'
                                    )
                    except Exception as restore_error:
                        recovered = False
                        self.readout_restore_over(restore_error)
                    if not (success or recovered):
                        self.readout_restore_over()
                    if success:
                        detail = (
                            shown(self, target)
                            + ' is loaded. Serving output verified while waiting; no recovery restart was needed.'
                        )
                    elif recovered:
                        # A pick made under the manager resumes it (manager.resume_manual), so
                        # its failure says automatic control continues, as the manager's own do.
                        detail = (
                            primary
                            + ' Restored and pre-warmed '
                            + shown(self, previous)
                            + (
                                '. Automatic control continues.'
                                if managed or picked
                                else '. Automatic switching is paused.'
                            )
                        )
                    else:
                        recovery_detail = (
                            'No recovery restart was sent: ' + budget_refusal
                            if budget_refusal
                            else 'A safe idle window for restoration was not available; no recovery restart was sent.'
                            if failure_record['recoveryCode'] == 'idle-not-verified'
                            else 'The provider stopped or its settings changed; that change was preserved.'
                            if failure_record['recoveryCode'] == 'provider-changed'
                            else 'Safe restoration could not be verified; no forced recovery restart was sent.'
                            if failure_record['recovery'] == 'blocked'
                            else 'The previous model could not be confirmed ready after restoration.'
                        )
                        detail = (
                            primary
                            + ' '
                            + recovery_detail
                            + (
                                ' The manager checks whether it becomes ready, then restores the previous model.'
                                if managed or picked
                                else ' Automatic switching is paused. Review Help & feedback on the Mac.'
                            )
                        )
                elif attempted:
                    self.readout_failed(failure_stage, code, primary, target)
                    failure_record.update(recovery='blocked', recoveryCode='provider-changed')
                    detail = primary + (
                        (
                            ' Automatic control continues: BloomGauge restores the model that was serving once that request ends.'
                            if managed or picked
                            else ' Automatic switching is paused. BloomGauge reopens Darkbloom on the model that was serving once that request ends.'
                            if live and by_pick
                            else ' Darkbloom takes no new work until it is restarted. Automatic switching is paused; pick a model in the model controls once that request ends.'
                        )
                        if drained
                        else ' The provider stopped or its launch state is unknown. Automatic control continues; nothing is restarted while it is stopped.'
                        if managed or picked
                        else ' The provider stopped or its launch state is unknown. Automatic switching is paused; check Darkbloom on the Mac.'
                    )
                else:
                    detail = (
                        'The provider became busy or its settings changed before the switch. No restart was sent; the manager retries later.'
                        if managed or picked
                        else 'The provider became busy or its settings changed before the switch. No restart was sent; automatic switching is paused.'
                    )
                    self.readout_failed(failure_stage, code, detail, target)
            finally:
                self.readout_note('finish')
                if setup_requested and not deferred and refusal is None:
                    detail = self.setup_result(target, success, cause, detail)
                if not success and not deferred and (attempted or external):
                    # Darkbloom may follow provider.toml's list, or restore it after a failed start.
                    detail = multi_model_notice(self.home, options) or detail
                end = time.time()
                duration = max(0, end - command_started) if attempted else 0
                with self.lock:
                    if failure_record is not None and not success:
                        self.state['lastSwitchFailure'] = {
                            **failure_record,
                            'at': end,
                            'elapsedSeconds': duration,
                            # Whose move (switching_by): manager.watch's Manual after a failed move.
                            'by': switching_by(self.state.get('pending') or {}, self.state),
                        }
                    self.state['lastSwitchResult'] = {
                        'at': end,
                        'outcome': 'deferred'
                        if deferred or refusal is not None
                        else 'switched'
                        if success
                        else 'recovered'
                        if recovered
                        else 'failed',
                    }
                # Recording failures (disk full, I/O) must never leave 'pending' set:
                # that would block every later automatic and manual switch.
                try:
                    self.demand_auto.finish(
                        auto_run,
                        account,
                        device,
                        end,
                        'switched' if success else 'recovered' if recovered else 'failed',
                        duration,
                        self.warmup.get('session') if success else None,
                    )
                except Exception:
                    log.exception('Could not record the demand run result')
                try:
                    self.store.event(
                        account,
                        device,
                        end,
                        'switch-deferred'
                        if deferred or refusal is not None
                        else 'switched'
                        if success
                        else 'recovered'
                        if recovered
                        else 'failed',
                        target,
                        detail,
                        duration,
                    )
                except Exception:
                    log.exception('Could not record the switch event')
                if success:
                    try:
                        self.switch_alerts.record(
                            account,
                            device,
                            self.warmup.get('session'),
                            previous,
                            target,
                            switch_reason(request_kind, decision),
                            end,
                        )
                    except Exception:
                        # Notification storage must never change a switch result.
                        pass
                with self.lock:
                    self.state.pop('pending', None)
                    self.previous = None
                    self.idle_since = None
                    self.demand_preflight = None
                    if deferred:
                        self.manager.switch_deferred(request_kind, target, end)
                        self.readout_next_try(request_kind, end)
                        if request_kind.startswith('manual'):
                            self.state['manualResult'] = {
                                **self.state.get('manualResult', {}),
                                'id': request_id,
                                'model': target,
                                'status': 'queued',
                                'detail': detail,
                            }
                        self.status = 'waiting'
                        self.detail = detail
                        self.save()
                        return
                    self.state['requestedModel'] = None
                    self.state.update(
                        requestedKind=None,
                        requestId=None,
                        requestedAt=None,
                        requestedSession=None,
                        requestedLaunchSignature=None,
                    )
                    note = (
                        self.state.pop('recoveryNote', None)
                        if request_kind == 'manual-recovery'
                        else None
                    )
                    if (
                        isinstance(note, dict)
                        and note.get('id') == request_id
                        and note.get('text')
                        and success
                    ):
                        # "Qwen 3.8 couldn't reload (...), so BloomGauge went back to Gemma."
                        detail = note['text']
                    if request_kind.startswith('manual'):
                        self.state['manualResult'] = {
                            'id': request_id,
                            'model': target,
                            'at': end,
                            'status': 'cancelled'
                            if refusal is not None
                            else 'recovered'
                            if recovered or (success and request_kind == 'manual-recovery')
                            else 'completed'
                            if success
                            else 'failed',
                            'detail': detail,
                            'session': getattr(self, 'verification_session', None)
                            or self.warmup.get('session')
                            if success
                            else None,
                        }
                        if refusal is not None:
                            self.state['manualResult']['refusal'] = refusal.payload()
                    trial = self.state.get('manualTrial')
                    then_manager = False
                    if isinstance(trial, dict) and trial.get('returnId') == request_id:
                        # The trial's return landed (or failed and the safety net decided): over.
                        # Beta 59's "Then: Manager": the Manager comes on now (below).
                        then_manager = trial.get('then') == 'manager'
                        self.state['lastManualTrial'] = {
                            **trial,
                            'endedAt': end,
                            'endReason': trial.get('endReason') or 'returned',
                        }
                        self.state.pop('manualTrial', None)
                    elif isinstance(trial, dict) and trial.get('id') == request_id:
                        if success and request_kind == 'manual' and trial.get('startedAt') is None:
                            # Your trial with the Manager off starts now that its switch landed.
                            trial['startedAt'] = end
                            trial['from'] = previous or trial.get('from')
                            trial['until'] = end + trial['hours'] * 3600 if trial.get('hours') else None
                        else:  # it never became the serving model (the safety net went back)
                            self.state.pop('manualTrial', None)
                    if refusal is not None:
                        # Nothing was sent: the mode stays, nothing is held back; a manager move
                        # waits a while before it is tried again (manager.switch_deferred).
                        self.manager.switch_deferred(request_kind, target, end)
                        self.readout_next_try(request_kind, end)
                    elif success:
                        self.state['expectedModel'] = target
                        self.state['lastSwitchAt'] = end
                        self.state['rollbackModel'] = previous
                        if command_returned is not None:
                            self.manager.load_timed(target, end - command_returned, end)
                    elif not self.manager.switch_failed(
                        request_kind, previous, target, recovered, attempted, failure_record, end,
                        drained=drained,
                    ):  # fmt: skip
                        bloom_events.hint('blocked')
                        self.state['mode'] = 'observe'
                    self.manager.switch_done(
                        request_kind, request_id, pending, previous, target, success, decision, end
                    )
                    if then_manager:
                        # Your timed run's "Then: Manager": on once its return is decided (a
                        # failed one too: the Manager's recovery takes it from there).
                        bloom_events.hint('recovery')
                        self.state['mode'] = 'demand'
                        self.state['modeChangedAt'] = end
                    self.status = 'observing' if self.state['mode'] == 'observe' else 'optimizing'
                    self.detail = detail
                    self.save()
                    self.next_identity = 0
                    self.proposal = None
                    if self.state.pop('demandProposal', None):
                        self.save()
