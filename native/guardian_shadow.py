"""Guardian G11 (WP2): the shadow loop's runtime. It feeds the pure plan (guardian_shadow_plan)
from the running app every 15 s, compares what the plan would do with what the live Manager and
Guardian did, and keeps that evidence in its own table. It never acts.

Why (work/reliability-research-2026-09-29/G11-SHADOW-LOOP-DESIGN.md §1, §3, §7, §8, §11 and its
Answers). Takeover is decided in mid-October from this evidence; until then G11 only logs. BK
Main turns it on for a release only after a clean overnight run on Andrew's Mac, so view()
carries the step timing it asked for: p50/p99/max wall ms, CPU ms, exceptions, slow-step skips,
the auto-off state, rows written and the last flush. A step is slow on its CPU time, with a wall
time cap for hangs (BK Main, Oct 1): CPU over SLOW_STEP_MS or wall over SHADOW_WALL_HANG_MS. A
step the Mac kept waiting (830 ms wall, 5 ms CPU on night 1) is not G11 being slow, so it neither
skips steps nor counts toward the auto-off; tick.wallSlowSteps counts the steps whose wall time
passed SLOW_STEP_MS apart.

API (the replay and sim harness, WP3, is written against it):
  enabled(data_dir=None) -> bool   G11's own release switch SHADOW_RELEASE_ENABLED (not the
      Offline notice's RELEASE_ENABLED). Personal builds and runs from source have G11 either way
      (guardian_heartbeat.override_allowed, the build-kind check available() uses); beta and
      release builds only once the constant is True. BLOOM_GUARDIAN_SHADOW=0, or a file
      `guardian-shadow-off` in the data folder, turns it off.
  attach(collector, *, verdict_source=None, clock=time.time) -> ShadowLoop | None
      None when the release switch or the environment turns G11 off, or it can't be set up; it
      never raises. The off-file is checked every step instead, so `touch` pauses G11 and `rm`
      resumes it without a relaunch (design §1 rule 7). verdict_source(now) returns the plan's
      `verdict` input or None; the default reads GuardianVerdict.latest(now), never computing.
  ShadowLoop.observe(now) -> dict   the plan's inputs (its INPUT CONTRACT), read only: live
      actions since the last step are read, but the cursors move only in step().
  ShadowLoop.step(now) -> dict | None   observe, plan, compare with what live did, batch rows:
      {at, decision, desired, health, phase, compared, rows, ms, cpuMs, ownMs, waitMs,
      busyReads, skippedReads}. None while G11 is off.
  ShadowLoop.loop(stop_event)   its collector thread: a step every STEP_SECONDS; a step whose
      CPU time (cpuMs, its own thread's) is over SLOW_STEP_MS, or whose own wall time (less the
      time its reads waited for a busy database or history lock) is over SHADOW_WALL_HANG_MS (a
      hang), skips the next SKIP_AFTER_SLOW; SLOW_TRIP slow steps or ERROR_TRIP exceptions
      within TRIP_WINDOW_SECONDS turn G11 off until relaunch. Every exception stays inside.
  ShadowLoop.view() -> dict   the /api/guardian/shadow payload.
  ShadowLoop.report_field() -> dict | None   a problem report's `guardianShadow`: codes and
      counts only (G11-REPORT-FIELD-FOR-BK-RELEASE.md has the exact shape).
  ShadowLoop.flush(now=None, final=False)   writes the batched rows now (final: with the hour's
      heartbeat so far; the collector's Quit).
Additions, not deviations: ShadowLoop.note_live(rows) lets WP3's sim actuator report G11's own
actions (the plan's LIVE_SPEC rows, who 'shadow.<action>') into the next step; stepping() is True
on a thread inside any of G11's entry points (the tests' tripwire).
Deviation: the manager's `hold` is the home its own latest demand decision computed
(Optimizer.last_demand_decision: ManagerControl.home()'s result, while that decision is at most
HOLD_FRESH_SECONDS old), not home() called again here. home() runs the evidence queries and
writes ManagerControl.network_cache, a method that looks read-only but writes (§1 rule 2). The
plan then falls back to the saved home and the last good model, as its contract says.
Readings the contract names that G11 can't take without a new source are approximated or left
unknown (None), never guessed: `trial` is the latest demand decision's own trial (not the old
optimizer's fallback); `exitedAt` stays None (G3's darkbloom_updating reason carries
provider-run.json's update exit); `endpointUsable` is False only after the manager's repeated
endpoint set-up failures and `plist` True only once the manager saw the agent unloaded (G11 reads
no launch agent); `memoryFits`/`purgeCovers` use the optimizer's own load-budget formulas on the
latest readings; `sessionWarmSeconds` counts from G11's first sight of the selection warm and
authorized in this session (after a relaunch it starts again: a later stall, never an earlier);
`demandPresent` is G3's demand reading, which G3 takes only in a base_only verdict (never on a
shared account, and not in a session's first 15 quiet minutes), so while a warm session has
served no job G11 reads the model's demand from opt_network itself, as G3 and the stall ladder
read it (at most once a minute), which also gives `demandPressure`, the ladder's restart gate.
In a base_only spell `demandHeld` and `demandGate` are the stall ladder's own reading since the
verdict's last paid job (stall_recovery.restart_demand, W8: did the model's demand fall, is it under
the restart's pressure gate, do busy Macs like this one overrule it; W8b: it lifts only on 10
minutes of demand at the bar or 20 of busy peers), at most one read a minute.

Safety (design §1): no subprocess, urllib, http or socket, and no call that sends a command,
notifies, runs launchctl, reads the Keychain or writes another module's state
(test_guardian_shadow checks both). Readings are copied under each owner's lock, one lock at a
time; no lock is held during plan() or I/O. A step's database reads use G11's own read-only
connection to history.sqlite3 (URI mode=ro, a READER_BUSY_SECONDS busy timeout), opened and
closed on G11's thread and used only there (BK Main, Sep 30: G11-LIVE-DBBUSY.md §5), so they
never wait on the shared history lock; when it can't be opened (an in-memory history, a file
it can't read) they take the shared lock for LOCK_WAIT_SECONDS at most, as before. After a busy
read the rest of that step's reads are skipped (unknown this step), and the wait never counts as
G11's own time. It writes only its own table `guardian_shadow` and
the cache key guardian-shadow-v1, in batches of short transactions under the history lock (no
write per step; about one row an hour when nothing changes), and trims its table to 30 days and
50,000 rows. The one file it reads is provider.toml, when its mtime changed, at most once a
minute. Rows hold model names, times, codes and small numbers, never an id, key, token or path.
Nothing leaves the Mac but the counts in a problem report the user already chose to send.
"""

import collections
import contextlib
import copy
import functools
import json
import logging
import math
import os
import pathlib
import re
import sqlite3
import threading
import time

import bloom_log
import guardian_shadow_plan as gsp
import manager
import notify_settings
import serving_health
import serving_now
import stall_recovery
from cache_recovery import file_cache_blocked
from model_combinations import (
    CONFIG_PATHS,
    DEFAULT_RESERVE_GB,
    configured_reserve_gb,
    members,
    pair_budget,
    selection_key,
)
from model_readiness import session_key
from optimizer import drained_idle, memory_budget
from provider_reporting import (
    admission_closed,
    admission_failed,
    observed_models,
    preloading,
    state_fresh,
)
from serving_trust import daemon_authorized

log = logging.getLogger('bloom.guardian_shadow')

# The other private Guardian modules G11 reads: there but broken, G11 runs without them and what
# they give is unknown (without a verdict or a scope every decision is a wait).
try:
    import guardian_verdict
except Exception as error:
    bloom_log.left_out(error, 'guardian_verdict', log, 'G11 runs without Darkbloom’s verdict')
    guardian_verdict = None
try:
    import guardian_budget
except Exception as error:
    bloom_log.left_out(error, 'guardian_budget', log, 'G11 runs without the restart budget')
    guardian_budget = None
try:
    import guardian_modes
except Exception as error:
    bloom_log.left_out(error, 'guardian_modes', log, 'G11 runs without Keep this Mac earning')
    guardian_modes = None

ROOT = pathlib.Path(__file__).resolve().parent

# --- switches (§1 rule 7; Andrew and BK Main, Sep 29) ---------------------------------------------
# G11's own release switch. False: a beta or release build has no shadow loop (no thread, rows,
# route or report field); personal builds and runs from source have it either way. BK Main turns
# it on for a release after a clean overnight run on Andrew's Mac. On for beta 48 (BK Guardian's
# call Oct 1 18:40 after clean nights 1-2; gate: the Fri Oct 2 07:15 numbers, else back to False).
SHADOW_RELEASE_ENABLED = True
ENV = 'BLOOM_GUARDIAN_SHADOW'  # '0' turns it off
OFF_FILE = 'guardian-shadow-off'  # in the data folder: `touch` stops it, `rm` resumes it

# --- the loop (§1 rule 5) -------------------------------------------------------------------------
STEP_SECONDS = 15
FIRST_DELAY_SECONDS = 45  # the verdict's first analysis runs 30 s after launch
SLOW_STEP_MS = 250  # CPU ms of G11's thread in one step (slow_step)
SHADOW_WALL_HANG_MS = 5000  # wall ms of one step: a hang, slow whatever its CPU time (slow_step)
SKIP_AFTER_SLOW = 4
SLOW_TRIP = 5
ERROR_TRIP = 3
TRIP_WINDOW_SECONDS = 600
TIMES_KEPT = 1000  # step timings kept for p50/p99 (about 4 hours)
HOUR_TIMES_KEPT = 400
LOCK_WAIT_SECONDS = 0.25  # a step's DB reads wait this long for the history lock, then skip
READER_BUSY_SECONDS = 0.05  # G11's own read-only connection: SQLite's busy timeout
FLUSH_LOCK_SECONDS = 2.0
FINAL_FLUSH_SECONDS = 5.0  # Quit's flush waits this long for a flush already running, then skips
FLUSH_RETRY_SECONDS = 60  # after a failed flush, the next try waits this long (review N4)

# --- the log (§7) ---------------------------------------------------------------------------------
TABLE_SQL = """
CREATE TABLE IF NOT EXISTS guardian_shadow(
  id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, last_at REAL NOT NULL,
  repeats INTEGER NOT NULL DEFAULT 1,
  kind TEXT NOT NULL,
  version TEXT, scope TEXT, health TEXT, link TEXT, phase TEXT, deadline REAL,
  action TEXT, target TEXT, reasons TEXT,
  live_action TEXT, live_who TEXT, live_at REAL,
  category TEXT, delta_s REAL,
  inputs TEXT, evidence TEXT);
CREATE INDEX IF NOT EXISTS guardian_shadow_at ON guardian_shadow(at);
"""
COLUMNS = (
    'at', 'last_at', 'repeats', 'kind', 'version', 'scope', 'health', 'link', 'phase',
    'deadline', 'action', 'target', 'reasons', 'live_action', 'live_who', 'live_at',
    'category', 'delta_s', 'inputs', 'evidence',
)  # fmt: skip
KINDS = ('desired', 'decision', 'live', 'verify', 'heartbeat', 'error')
CATEGORIES = ('agree', 'timing', 'shadow_only', 'live_only', 'different', 'excluded')
DISAGREE = ('timing', 'shadow_only', 'live_only', 'different')
KEY = 'guardian-shadow-v1'  # history cache: G11's memory, cursors and open comparisons
KEEP_SECONDS = 30 * 86400
MAX_ROWS = 50000
HEARTBEAT_SECONDS = 3600
FLUSH_SECONDS = 300  # batched rows are written at most this often (and hourly, and at quit)
FLUSH_ROWS = 50  # ...or once this many wait
PENDING_MAX = 500
ROWS_PER_HOUR = 60  # all kinds but heartbeats: a runaway log is dropped and counted
QUIET_ROWS_PER_HOUR = 6  # of those: decisions to wait or do nothing, desired-state changes
ERROR_ROW_SECONDS = 600
REASONS_KEPT = 12
INPUTS_MAX = 4096  # plan inputs are about 2 KB; anything larger is not stored

# --- comparison (§7) ------------------------------------------------------------------------------
AGREE_SECONDS = 120
MATCH_SECONDS = 30 * 60
DUPLICATE_SECONDS = 90  # guardian_report.command_evidence
RECOVERED_SECONDS = 120  # earning-ready this long, nobody acting: the Mac recovered by itself
OPEN_KEPT = 50
RING_KEPT = 240  # compact step summaries (an hour): what G11 saw just before a live action
# Actions match on class and target: a reload with or without a purge first is one class; a
# restart, a start and a recovery switch another.
CLASS = {
    'reload': 'load',
    'purge_reload': 'load',
    'restart': 'start',
    'start': 'start',
    'switch': 'start',
    'bootstrap': 'bootstrap',
    'probe': 'probe',
    'notify': 'notify',
}
RESTART_ACTIONS = ('start', 'restart', 'switch', 'bootstrap')  # guardian_budget.RESTARTS
QUIET = ('earning', 'ready_idle', 'resting')  # guardian_shadow_plan.HEALTHY
GRAY_CODES = ('not_eligible', 'offline', 'unknown')  # the verdict says the Mac isn't paid
# Live's test requests through Darkbloom, as opt_events kinds: the stall ladder's (stall-probe)
# and B15's right after a start (switch-probe). Every one is a test request, never a job: the
# session's served count less these is sessionJobs, and the latest is lastProbeAt. Only the
# stall ladder's is paired with G11's probe (live_from_event): B15's comes with every start.
PROBE_EVENTS = ('stall-probe', 'switch-probe')
STALL_EVENTS = PROBE_EVENTS + ('stall-nudge',)  # what note_stall reads

# --- readings (§3) --------------------------------------------------------------------------------
TOML_SECONDS = 60  # provider.toml: a stat at most this often, a read when its mtime changed
REFRESH_SECONDS = 600  # the track record, quiet hours and load times
DUE_SECONDS = 60  # due jobs, during a base-only spell only; a never-served session's demand
DEMAND_SECONDS = 600  # guardian_verdict.DEMAND_SECONDS: demand is present over the last 10 min
PRESSURE_SECONDS = 180  # stall_recovery.assess: the restart gate's demand, the last 3 minutes
MIN_DEMAND_LOAD = 1.0  # guardian_verdict.MIN_DEMAND_LOAD: active + queued requests
DEMAND_ROWS = 2000
HOLD_FRESH_SECONDS = 180
HARDWARE_FRESH = 15  # guardian_report.HARDWARE_FRESH
STATS_FRESH = 300  # guardian_release_guard.STATS_FRESH
CONFIG_FRESH = 120  # model_combinations.daemon_config_path: a daemon writing now
EVENTS_LOOKBACK = 5000  # opt_events ids read back at the first start: the last probe and nudge
LOAD_LOOKBACK = 20000
CURSOR_LIMIT = 200
ATTEMPTS_LIMIT = 2000
KEEP_LOADED_RESTART_SECONDS = 600
ENDPOINT_FAILURES = 3  # provider_control.ENDPOINT_FAILURES
MEMORY_ERROR = re.compile(r'insufficient (memory|kv headroom)|out of memory|memory cap', re.I)
GOOD_NEWS_SECONDS = 2  # a notice written with a 'recovered' event is good news, not a problem
STATE_KEYS = (
    'mode', 'pending', 'requestedModel', 'manualResult', 'lastSwitchAt', 'providerCommand',
    'providerRequests', 'lastSwitchFailure', 'account', 'device', 'endpointSetupFailure',
)  # fmt: skip
MANAGER_KEYS = (
    'home', 'lastGood', 'excursion', 'pairFallback', 'retryAt', 'homeRetry', 'homeNotice',
    'recovery', 'blocked',
)  # fmt: skip
HARDWARE_KEYS = (
    'at', 'memoryAvailableGB', 'memoryTotalGB', 'cachedFilesGB', 'thermal', 'powerSource',
)  # fmt: skip
CONTROL_KEYS = (
    'last_command', 'observed_since', 'tick_at', 'unloaded_since', 'bootstrap_at', 'drain',
    'watching_since',
)  # fmt: skip

# --- the problem report's field (Andrew, Sep 29: codes and counts only) --------------------------
REPORT_VERSION = gsp.PLAN_VERSION
REPORT_DAYS = 30
REPORT_TOP = 5
REPORT_COUNT_MAX = 10**6
REPORT_MS_MAX = 60000
REPORT_SECONDS = 600  # computed again at most this often
REPORT_KEYS = (
    'v', 'on', 'days', 'steps', 'agree', 'timing', 'shadowOnly', 'liveOnly', 'different',
    'excluded', 'top', 'p99ms', 'autoOff',
)  # fmt: skip
# cpuP99ms (beta 57): the worst hour's CPU p99 next to the wall p99ms. Optional so an older
# report (and the site's older schema) stays valid; the site learns it first (BK Release, Oct 7).
REPORT_OPTIONAL = ('cpuP99ms',)
REPORT_COUNTS = (
    'days', 'steps', 'agree', 'timing', 'shadowOnly', 'liveOnly', 'different', 'excluded',
)  # fmt: skip
REPORT_CATEGORY = {
    'agree': 'agree',
    'timing': 'timing',
    'shadow_only': 'shadowOnly',
    'live_only': 'liveOnly',
    'different': 'different',
    'excluded': 'excluded',
}
HEALTH_STATES = (
    'asleep', 'paused', 'unknown', 'outage', 'updating', 'offline', 'closed', 'not_eligible',
    'dark', 'resting', 'earning', 'stall_suspected', 'stall_confirmed', 'ready_idle',
)  # fmt: skip
DESIRE_CODES = (
    'stopped', 'schedule_off', 'stuck', 'autopilot', 'legacy', 'keep_off', 'defer', 'hold',
    'pin', 'saved_home', 'last_good', 'current', 'restore', 'excursion', 'pair_fallback', 'trial',
    'switch_pending', 'home_move', 'manual', 'schedule', 'selection_unknown', 'list_3plus',
    'serving_mismatch', 'resting', 'keep_loaded_pending',
)  # fmt: skip
INPUT_CODES = ('stale_scope', 'stale_verdict', 'stale_state', 'credits_stale', 'no_account')
# W2's gate.update and gate.update_wave, and gate.busy (serving now), are sent as 'other' until
# BK Release's site list knows them (G11-REPORT-FIELD-FOR-BK-RELEASE.md: the list changes only
# with the plan version).
GATE_CODES = (
    'outage', 'draining', 'verifying', 'updating', 'stopped', 'autopilot', 'asleep',
    'busy', 'update', 'update_wave',  # serving now and W2: the site accepts them (Oct 3)
    'demand',  # W8: gate.demand (BK Release adds it to the site's list before this ships)
)  # fmt: skip
BUDGET_CODES = (
    'hour_cap', 'day_cap', 'backoff', 'quarantine', 'down_pass', 'purge_gap', 'purge_cap',
    'unknown',
)  # fmt: skip
LADDER_CODES = (
    'await_verdict', 'maturing', 'unconfirmed', 'exhausted', 'told', 'failed', 'failed_twice',
    'cause_held', 'escalated',
)  # fmt: skip
# Every decisive (first) reason code a report may carry; anything else is sent as 'other'.
REPORT_CODES = tuple(
    sorted(
        {'health.' + s for s in HEALTH_STATES}
        | {'desire.' + d for d in DESIRE_CODES}
        | {'inputs.' + i for i in INPUT_CODES}
        | {'phase.%s.%s' % (p, w) for p in gsp.PHASES for w in ('open', 'expired')}
        | {'gate.' + g for g in GATE_CODES}
        | {'budget.' + b for b in BUDGET_CODES}
        | {'ladder.' + x for x in LADDER_CODES}
        | {'notify.' + c for c in gsp.LADDERS}
        | {'offline.unexplained_stop', 'other'}
    )
)

# The restart budget's `who` for the serving-verification restart carries this
# (guardian_modes.pilot_who).
VERIFY_WHO_MARK = 'verify'

_thread = threading.local()


def stepping():
    """True on a thread that is running G11's code: any of its entry points (attach, the
    constructor, observe, step, note_live, maybe_flush, flush, loop, view, report_field), so
    the tests' tripwire covers every path, not only step()."""
    return getattr(_thread, 'depth', 0) > 0


@contextlib.contextmanager
def held(lock, timeout=-1):
    """`with held(lock, seconds) as got:` the lock, waiting at most `seconds` (-1: as long as it
    takes); got is False when it stayed busy."""
    got = lock.acquire(timeout=timeout)
    try:
        yield got
    finally:
        if got:
            lock.release()


def entry(method):
    """Marks one of G11's entry points for stepping() (nested calls keep it on)."""

    @functools.wraps(method)
    def inside(*args, **kwargs):
        _thread.depth = getattr(_thread, 'depth', 0) + 1
        try:
            return method(*args, **kwargs)
        finally:
            _thread.depth -= 1

    return inside


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def number(value):
    return value if finite(value) else None


def short(value, limit=64):
    return value[:limit] if isinstance(value, str) and value else None


def dig(value, *keys):
    """value[k1][k2]... through dicts only, else None."""
    for key in keys:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def percentile(values, q):
    """The q-quantile (nearest rank) of `values`, or None."""
    ordered = sorted(v for v in values if finite(v))
    if not ordered:
        return None
    return ordered[max(0, min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1))]


def rounded(value, digits=1):
    return round(value, digits) if finite(value) else None


def dumps(value):
    return json.dumps(value, separators=(',', ':'), sort_keys=True, allow_nan=False, default=str)


def within(times, now, seconds):
    return sum(1 for t in times if 0 <= now - t < seconds)


def slow_step(result):
    """A step is slow when its CPU time (cpuMs, G11's own thread) is over SLOW_STEP_MS, or its
    wall time is over SHADOW_WALL_HANG_MS (a hang). Wall time short of the cap isn't G11 being
    slow: the Mac kept it waiting (descheduled, a lock or disk wait; BK Main, Oct 1: night 1 had
    an 830 ms wall, 5 ms CPU step). The wall figure is ownMs (wall less lock waits) when the
    step has it, else ms. A result without cpuMs (a stand-in step) is judged on that wall
    figure against SLOW_STEP_MS, as before."""
    wall = next((result[k] for k in ('ownMs', 'ms') if finite(result.get(k))), 0.0)
    cpu = result.get('cpuMs')
    if not finite(cpu):
        return wall > SLOW_STEP_MS
    return cpu > SLOW_STEP_MS or wall > SHADOW_WALL_HANG_MS


# ---- switches -----------------------------------------------------------------------------------


def build_allows():
    """This build may run G11: SHADOW_RELEASE_ENABLED, or a personal build or a run from source
    (guardian_heartbeat.override_allowed, as its available() asks). A build whose kind can't be
    told counts as a release build."""
    if SHADOW_RELEASE_ENABLED is True:
        return True
    try:
        from guardian_heartbeat import override_allowed

        return bool(override_allowed(ROOT))
    except Exception:
        return False


def env_allows():
    return os.environ.get(ENV, '').strip() != '0'


def off_file(data_dir):
    if data_dir is None:
        return False
    try:
        return (pathlib.Path(data_dir) / OFF_FILE).exists()
    except OSError:
        return False


def enabled(data_dir=None):
    """G11 runs here now: its release switch, or a personal or source build, and neither
    BLOOM_GUARDIAN_SHADOW=0 nor a `guardian-shadow-off` file in the data folder."""
    try:
        return bool(build_allows() and env_allows() and not off_file(data_dir))
    except Exception:
        return False


# ---- pure readings ------------------------------------------------------------------------------


def outcome(raw, key):
    found = dig(raw, key, 'outcome')
    return found if isinstance(found, str) and found else None


def load_error(raw):
    """This session's last failed load as the plan reads it: {model, at, memory}, or None."""
    error = raw.get('last_model_load_error')
    if not isinstance(error, dict) or not finite(error.get('at')):
        return None
    if not isinstance(error.get('model'), str) or not error['model']:
        return None
    found = (error.get(k) for k in ('message', 'reason', 'error', 'code'))
    words = ' '.join(v for v in found if isinstance(v, str))
    memory = bool(MEMORY_ERROR.search(words))
    return {'model': [error['model']], 'at': error['at'], 'memory': memory}


def autopilot(raw):
    if guardian_modes is None:
        return None
    try:
        return bool(guardian_modes.autopilot(raw))
    except Exception:
        return None


def memory_facts(raw, live, weights, reserve, now):
    """(memoryFits, purgeCovers) for the serving selection, as Optimizer.prewarm_reason and
    cache_recovery judge a load: its load budget against the memory available now, and whether
    the shortfall is file cache a purge would free. None when unknown (no fresh readings, or a
    model without a size)."""
    models = observed_models(raw.get('advertised_models'))
    target = selection_key(models)
    hardware = (live or {}).get('hardware') or {}
    provider = (live or {}).get('provider') or {}
    at = hardware.get('at')
    if not target or not finite(at) or not -5 < now - at <= HARDWARE_FRESH:
        return None, None
    if any(not finite(weights.get(m)) for m in models):
        return None, None
    capacity = raw.get('capacity') if isinstance(raw.get('capacity'), dict) else {}
    cache = capacity.get('gpu_memory_cache_gb', 0)
    warm = observed_models(raw.get('warm_models'))
    reserve = reserve if finite(reserve) else DEFAULT_RESERVE_GB
    if len(models) == 1:
        held = sum(weights[m] for m in set(warm) if finite(weights.get(m)))
        budget = memory_budget(hardware, provider, target, weights[target], cache, held, reserve)
    else:
        sizes = [weights[m] for m in models]
        budget = pair_budget(hardware, provider, models, sizes, cache, reserve)
    available = hardware.get('memoryAvailableGB')
    if not budget or not finite(available):
        return None, None
    required = budget['requiredGB']
    if len(models) == 2:
        required -= sum(weights[m] for m in models if m in warm)
    fits = all(m in warm for m in models) or available >= required  # warm: nothing to load
    return fits, bool(file_cache_blocked(raw, hardware, required))


def verdict_input(result):
    """The plan's `verdict` input from a G3 analysis (GuardianVerdict.latest), or None."""
    v = dig(result, 'verdict')
    if not isinstance(v, dict):
        return None
    reasons = v.get('reasons') if isinstance(v.get('reasons'), list) else []
    return {
        'at': number(v.get('at')),
        'code': v.get('code'),
        'since': number(v.get('since')),
        'minutes': number(v.get('minutes')),
        'missedEpochs': number(v.get('missedEpochs')),
        'link': v.get('link'),
        'lastBaseAt': number(v.get('lastBaseAt')),
        'lastJobAt': number(v.get('lastJobAt')),
        'demand': {'present': dig(v, 'demand', 'present'), 'held': dig(v, 'demand', 'held')},
        'peers': {
            'busy': dig(v, 'peers', 'busy'),
            'quietSeconds': number(dig(v, 'peers', 'quietSeconds')),
        },
        'onBattery': v.get('onBattery'),
        'accountShared': dig(result, 'ledger', 'accountShared'),
        'reasons': [r for r in reasons if isinstance(r, str)],
        'model': v.get('model'),
        'settlementOffsetSec': number(result.get('settlementOffsetSec')),
        # b53: the model's normal quiet (guardian_quiet), for the stall timings (stall_inputs).
        'quiet': {
            'normal': dig(v, 'quiet', 'normal'),
            'p50Min': number(dig(v, 'quiet', 'p50Min')),
            'p95Min': number(dig(v, 'quiet', 'p95Min')),
            'horizonMin': number(dig(v, 'quiet', 'horizonMin')),
            'floorMin': number(dig(v, 'quiet', 'floorMin')),
            'source': dig(v, 'quiet', 'source'),
        }
        if isinstance(v.get('quiet'), dict)
        else None,
        'drought': {
            'active': True,
            'level': dig(v, 'drought', 'level'),
            'peers': number(dig(v, 'drought', 'peers')),
        }
        if isinstance(v.get('drought'), dict)
        else None,
    }


def update_hold(snapshot):
    """The restart budget's own self-update hold (B19's guardian_budget.update_hold, in its
    snapshot as updateHold) for the plan's update window: {'holdKnown': True, 'hold': {'at',
    'until'} or None}. A budget without it (before B19) gives {} and the plan keeps its own
    fixed rule (UPDATE_HOLD_SECONDS after the new version's latest start)."""
    if not isinstance(snapshot, dict) or 'updateHold' not in snapshot:
        return {}
    hold = snapshot['updateHold']
    if hold is not None and not (
        isinstance(hold, dict) and finite(hold.get('at')) and finite(hold.get('until'))
    ):
        return {}  # unreadable: G11's own rule
    return {
        'holdKnown': True,
        'hold': {'at': hold['at'], 'until': hold['until']} if hold else None,
    }


def restart_minutes(result):
    """Median dark minutes of this Mac's last 10 BloomGauge restarts (G3's darkRuns, newest
    first, cause 'bloomgauge'), or None."""
    runs = dig(result, 'darkRuns')
    minutes = [
        r.get('darkMinutes')
        for r in (runs if isinstance(runs, list) else [])
        if isinstance(r, dict)
        and r.get('cause') == 'bloomgauge'
        and not r.get('ongoing')
        and not r.get('asleep')
        and finite(r.get('darkMinutes'))
    ]
    return percentile(minutes[:10], 0.5)


def config_path(home, raw, now):
    """The provider.toml Darkbloom reads: the one daemon-state says it loaded (0.9.11+, from a
    daemon writing now), else the canonical location or the first that exists (as
    model_combinations.default_config_path, without reading daemon-state again)."""
    path, written = raw.get('config_path'), raw.get('written_at')
    if (
        isinstance(path, str)
        and path.startswith('/')
        and path.endswith('.toml')
        and finite(written)
        and -5 < now - written < CONFIG_FRESH
    ):
        return pathlib.Path(path)
    candidates = [pathlib.Path(home) / suffix for suffix in CONFIG_PATHS]
    return next((p for p in candidates if p.exists()), candidates[0])


def quiet_facts(saved, now):
    """{on, now, endsAt} from the saved notification settings' quietHours (notify_settings)."""
    quiet = dig(saved, 'quietHours')
    quiet = quiet if isinstance(quiet, dict) else {}
    on = quiet.get('enabled') is True
    inside = bool(on and notify_settings.quiet_now({'quietHours': quiet}, now))
    end = notify_settings.clock_minutes(quiet.get('end'))
    ends = None
    if inside and end is not None:
        local = time.localtime(now)
        minute = local.tm_hour * 60 + local.tm_min
        ends = now - local.tm_sec + 60 * ((end - minute) % 1440)
    return {'on': on, 'now': inside, 'endsAt': ends}


def live_from_decision(row):
    """A guardian_decisions row (id, at, who, kind, action, target, allowed) as a live action in
    the plan's vocabulary (LIVE_SPEC), or None: allowed starts, restarts, switches, launch-agent
    loads and purges."""
    _, at, who, kind, action, target, allowed = row
    if not allowed or not finite(at) or action not in RESTART_ACTIONS + ('purge',):
        return None
    if isinstance(who, str) and VERIFY_WHO_MARK in who:
        # Hotfix (Oct 8): the serving-verification restart (Guardian.verify; guardian_modes
        # pilot_who: 'guardian.verify', 'guardian.autopilot-verify'). G11's plan has no input
        # for Darkbloom's verification state yet, so it is excluded, like your own commands:
        # never 'different' or live_only.
        kind = 'manual'
    return {
        'at': at,
        'action': action,
        'target': target if isinstance(target, str) else None,
        'who': who if isinstance(who, str) else None,
        'kind': kind if kind in gsp.LIVE_KINDS else 'recovery',
    }


def live_from_event(row):
    """An opt_events row (id, at, kind, model, detail) as a live action, or None: the manager's
    reloads ('manager': "Loaded … again", "Could not load … again", "Loading … through the local
    endpoint"), the stall ladder's test requests and holds, and the manager's notices. Starts
    come from guardian_decisions ('switching' and 'stall-restart' events repeat them)."""
    _, at, kind, model, detail = row
    words = detail if isinstance(detail, str) else ''
    model = model if isinstance(model, str) else None
    if not finite(at):
        return None
    found = None
    if kind == 'manager':
        if 'unloaded it while idle' in words and words.startswith(('Loaded ', 'Could not load ')):
            found = ('reload', model, 'manager.idle')
        elif words.startswith('Loading ') and 'through the local endpoint' in words:
            found = ('reload', model, 'manager.recovery')
    elif kind == 'stall-probe' and stall_recovery.REPEAT_PROBE_WORDS in words:
        # Beta 54: the ladder's repeat test request while it waits for the spacing. G11's plan
        # doesn't mirror that wait yet (LADDER-B54.md), so it is excluded, like your own commands.
        out = {'at': at, 'action': 'probe', 'target': model, 'who': 'stall.repeat-probe',
               'kind': 'manual'}  # fmt: skip
        return out
    elif kind == 'stall-probe':
        found = ('probe', model, 'stall.probe')
    elif kind == 'stall-hold':
        found = ('notify', None, 'stall.hold')
    elif kind == 'manager-notice':
        found = ('notify', None, 'manager.notice')
    if found is None:
        return None
    out = {'at': at, 'action': found[0], 'target': found[1], 'who': found[2], 'kind': 'recovery'}
    if kind == 'stall-hold':
        out['cause'] = 'stall'
    return out


def target_key(value):
    """A selection (list, model id or pair key) as one comparable key, or None."""
    names = gsp.models(value)
    if not names:
        return None
    return gsp.selection_key(names) or ','.join(names)[:200]


def same_action(a, b):
    """Two actions match: the same class (CLASS) and target (an action without one, such as a
    notice or a launch-agent load, matches any)."""
    return CLASS[a['action']] == CLASS[b['action']] and (
        a.get('target') == b.get('target') or not a.get('target') or not b.get('target')
    )


def unseen(prior, action):
    """Live fixed something that came and went between two of G11's steps: G11's step before
    it still saw the selection warm (a reload) or Darkbloom running (a start or a launch-agent
    load). Restarts and probes act on conditions that last, so they are never unseen."""
    if not isinstance(prior, dict):
        return False
    if CLASS.get(action) == 'load':
        return prior.get('warm') is True
    if action in ('start', 'bootstrap'):
        return prior.get('running') is True
    return False


def subtype(decision):
    """Why G11 didn't act when live did (live_only): held:<gate or budget code>,
    phase:<in-between state>, or <G11's action>:<its first reason>."""
    reasons = [r for r in (decision or {}).get('reasons') or [] if isinstance(r, str)]
    for code in reasons:
        if code.startswith(('gate.', 'budget.')):
            return 'held:' + code.split('.', 1)[1]
    first = reasons[0] if reasons else 'none'
    if first.startswith('phase.') and first.endswith('.open'):
        return 'phase:' + first[len('phase.') : -len('.open')]
    return '%s:%s' % ((decision or {}).get('action') or 'none', first)


def valid_report(value):
    """`value` when it is exactly the report field (keys, types, enums, ranges), else None."""
    if not isinstance(value, dict):
        return None
    extra = sorted(set(value) - set(REPORT_KEYS))
    if not set(REPORT_KEYS) <= set(value) or any(k not in REPORT_OPTIONAL for k in extra):
        return None
    if value['v'] != REPORT_VERSION or type(value['on']) is not bool:
        return None
    if type(value['autoOff']) is not bool:
        return None
    for key in REPORT_COUNTS + ('p99ms',) + tuple(extra):
        if type(value[key]) is not int or value[key] < 0:
            return None
    if value['days'] > REPORT_DAYS or value['p99ms'] > REPORT_MS_MAX:
        return None
    if value.get('cpuP99ms', 0) > REPORT_MS_MAX:
        return None
    if any(value[k] > REPORT_COUNT_MAX for k in REPORT_COUNTS):
        return None
    top = value['top']
    if type(top) is not list or len(top) > REPORT_TOP:
        return None
    for pair in top:
        if (
            type(pair) is not list
            or len(pair) != 2
            or pair[0] not in REPORT_CODES
            or type(pair[1]) is not int
            or not 0 < pair[1] <= REPORT_COUNT_MAX
        ):
            return None
    if len({pair[0] for pair in top}) != len(top):
        return None
    return value


def new_row(kind, now, **fields):
    row = dict.fromkeys(COLUMNS)
    row.update(at=now, last_at=now, repeats=1, kind=kind, version=gsp.PLAN_VERSION)
    row.update(fields)
    row.update(id=None, v=0, queued=False)
    return row


# ---- the loop -----------------------------------------------------------------------------------


class ShadowLoop:
    """G11's runtime on its own collector thread (module docstring)."""

    @entry
    def __init__(self, collector, verdict_source=None, clock=time.time, data_dir=None):
        self.c = collector
        self.o = collector.optimizer
        self.h = collector.history
        self.home = pathlib.Path(getattr(collector, 'home', None) or self.o.home)
        self.clock = clock
        self.data_dir = data_dir
        self.verdict_source = verdict_source or self.default_verdict
        # G11's own state. Never held together with another lock (one lock at a time).
        self.lock = threading.RLock()
        self.flush_lock = threading.Lock()  # one writer: the loop's flushes and the one at quit
        with self.h.lock:
            self.h.db.executescript(TABLE_SQL)
            self.h.db.commit()
            files = self.h.db.execute('PRAGMA database_list').fetchall()
        # The history's file, for G11's own read-only connection (open_reader); None in memory.
        self.db_path = next((r[2] for r in files if r[1] == 'main' and r[2]), None)
        self.reader = self.reader_thread = None  # open_reader(): G11's thread only
        self.local = threading.local()  # .reads: this step's read statistics (read_db)
        saved = self.read_saved()
        self.mem = saved.get('mem') if isinstance(saved.get('mem'), dict) else None
        cursors = saved.get('cursors') if isinstance(saved.get('cursors'), dict) else {}
        self.cursors = {k: cursors.get(k) for k in ('decisions', 'events')}
        if any(type(v) is not int for v in self.cursors.values()):
            self.cursors = self.newest_ids()
        self.probes = [t for t in saved.get('probes') or [] if finite(t)][-20:]
        self.nudge = saved.get('nudge') if saved.get('nudge') in ('self-route', 'local') else None
        if not saved:
            self.seed_events()
        self.good = collections.deque(maxlen=20)  # 'recovered' event times: good-news notices
        # Open comparisons: G11's would-acts waiting for live, live actions waiting for G11.
        self.acts = [
            dict(a, row=None) for a in saved.get('acts') or [] if self.valid_open(a)
        ][-OPEN_KEPT:]
        self.lives = [dict(x) for x in saved.get('lives') or [] if self.valid_open(x)][-OPEN_KEPT:]
        self.healthy_since = None
        self.ring = collections.deque(maxlen=RING_KEPT)  # compact summaries of recent steps
        self.prev = None  # (at, plan arguments) of the latest step not deferred to live
        self.injected = []  # note_live()
        # Rows: the current decision row and everything waiting for the next flush.
        self.pending = []
        self.row = self.row_key = None
        # Fresh would-acts' rows by (action, at): their hypothetical outcome is written there.
        self.would_rows = collections.OrderedDict()
        self.candidate = None  # a new key to wait or do nothing, seen once (debounce)
        self.desired_key = self.desired_candidate = None
        self.budget = {'hour': None, 'rows': 0, 'quiet': 0}
        # Readings refreshed now and then.
        self.toml = {'at': None, 'key': None, 'value': {}}
        self.refreshed_at = None
        self.attempts = []
        self.notify_saved = None
        self.load_p90 = {}
        self.due = {'at': None, 'key': None, 'value': None}
        self.since_error = {'at': None, 'key': None, 'value': None}  # loaded_since_error
        self.demand = {'at': None, 'key': None, 'value': (None, None)}
        self.held = {'at': None, 'key': None, 'value': None}  # W8: restart_demand's samples
        self.warm = {'session': None, 'since': None}
        self.wave = {'key': None, 'value': None}  # update_wave(): one fleet read per 30 s
        self.record = {}
        # Statistics: view(), the heartbeat rows, the trip.
        self.started_at = None
        self.steps = 0
        self.wall = collections.deque(maxlen=TIMES_KEPT)
        self.cpu = collections.deque(maxlen=TIMES_KEPT)
        self.max_ms = self.max_cpu_ms = 0.0
        self.hour = self.new_hour(None)
        self.buckets = collections.OrderedDict()  # hour start -> steps (coverage over 24 h)
        self.errors = 0
        self.error_times = collections.deque(maxlen=20)
        self.slow_times = collections.deque(maxlen=20)
        self.slow_steps = self.skip = self.skips = 0
        # Reads that found the database or the history lock busy (not slow steps).
        self.waits = collections.deque(maxlen=TIMES_KEPT)  # each step's wait, ms
        self.max_wait_ms = 0.0
        self.busy_reads = self.busy_steps = self.skipped_reads = 0
        self.wall_slow = 0  # steps whose wall time passed SLOW_STEP_MS (reported, not slow)
        self.auto_off = None  # {'reason', 'at'}: off until relaunch
        self.paused = False
        self.source_errors = collections.Counter()
        self.error_row_at = self.logged_at = None
        self.written = self.dropped = 0
        self.last_flush_at = self.last_flush_ms = self.flush_failed_at = None
        self.inputs_dropped = 0  # decisions whose plan inputs were too long to keep (INPUTS_MAX)
        self.max_flush_ms = 0.0
        self.heartbeat_at = self.trimmed_at = None
        self.last = None
        self.report_cache = (None, None)
        self.counts_cache = (None, None)

    @staticmethod
    def valid_open(item):
        return isinstance(item, dict) and finite(item.get('at')) and item.get('action') in CLASS

    # -- persistence ------------------------------------------------------------------------------

    def read_saved(self):
        try:
            with self.h.lock:
                row = self.h.db.execute('SELECT data FROM cache WHERE key=?', (KEY,)).fetchone()
            saved = json.loads(row[0]) if row else None
        except (sqlite3.Error, ValueError, TypeError):
            saved = None
        return saved if isinstance(saved, dict) and saved.get('v') == 1 else {}

    def newest_ids(self):
        out = {}
        for name, table in (('decisions', 'guardian_decisions'), ('events', 'opt_events')):
            try:
                with self.h.lock:
                    value = self.h.db.execute('SELECT MAX(id) FROM %s' % table).fetchone()[0]
            except sqlite3.Error:
                value = None  # a table this build doesn't have yet
            out[name] = value if type(value) is int else 0
        return out

    def seed_events(self):
        """The last test request and nudge before G11's first run (a bounded read back)."""
        try:
            with self.h.lock:
                rows = self.h.db.execute(
                    'SELECT at,kind,detail FROM opt_events WHERE id>? AND id<=? '
                    'AND kind IN (%s) ORDER BY id' % ','.join('?' for _ in STALL_EVENTS),
                    (
                        max(0, self.cursors['events'] - EVENTS_LOOKBACK),
                        self.cursors['events'],
                        *STALL_EVENTS,
                    ),
                ).fetchall()
        except sqlite3.Error:
            return
        for at, kind, detail in rows:
            self.note_stall(kind, at, detail)

    def note_stall(self, kind, at, detail):
        if kind in PROBE_EVENTS and finite(at):
            self.probes = (self.probes + [at])[-20:]
        elif kind == 'stall-nudge' and isinstance(detail, str):
            # stall_control.describe: "Test request through Darkbloom …" (the Keychain key, a
            # self-route) or "… to the local engine (no API key stored) …".
            # Only a served one makes the key "worked before" (§5, review N8); a failed one
            # changes nothing.
            if 'through Darkbloom' in detail and 'was served' in detail:
                self.nudge = 'self-route'
            elif 'local engine' in detail:
                self.nudge = 'local'

    def saved_state(self):
        """What the cache key keeps (caller holds self.lock). Open comparisons keep their row
        ids, so a comparison decided after a relaunch still reaches its row."""
        return {
            'v': 1,
            'mem': copy.deepcopy(self.mem),
            'cursors': dict(self.cursors),
            'probes': self.probes[-20:],
            'nudge': self.nudge,
            'acts': [
                {k: v for k, v in a.items() if k not in ('row', 'inputs')} for a in self.acts
            ][-OPEN_KEPT:],
            'lives': [{k: v for k, v in x.items() if k != 'inputs'} for x in self.lives][
                -OPEN_KEPT:
            ],
        }

    # -- readings ---------------------------------------------------------------------------------

    def default_verdict(self, now):
        guardian = self.verdict_owner()
        return verdict_input(guardian.latest(now)) if guardian is not None else None

    def verdict_owner(self):
        guardian = getattr(self.c, 'guardian_verdict', None) or getattr(
            self.o, 'guardian_verdict', None
        )
        return guardian if callable(getattr(guardian, 'latest', None)) else None

    def guarded(self, name, read, default=None):
        """A reading that can't be taken is unknown, never a failed step (counted in view())."""
        try:
            return read()
        except Exception:
            self.source_errors[name] += 1
            log.debug('G11 reading %s failed', name, exc_info=True)
            return default

    def copy_optimizer(self):
        """What G11 reads from the optimizer, copied under its lock in one short hold."""
        o = self.o
        with o.lock:
            state = o.state if isinstance(o.state, dict) else {}
            settings = {k: copy.deepcopy(state[k]) for k in STATE_KEYS if k in state}
            m = state.get('manager') if isinstance(state.get('manager'), dict) else {}
            settings['manager'] = {k: copy.deepcopy(m[k]) for k in MANAGER_KEYS if k in m}
            raw = copy.deepcopy(o.raw) if isinstance(o.raw, dict) else {}
            live = o.live if isinstance(o.live, dict) else {}
            hardware = live.get('hardware') if isinstance(live.get('hardware'), dict) else {}
            live = {k: live.get(k) for k in ('at', 'account', 'device')}
            live['hardware'] = {k: hardware[k] for k in HARDWARE_KEYS if k in hardware}
            live['provider'] = {'memoryGB': dig(o.live, 'provider', 'memoryGB')}
            guardian = getattr(o, 'guardian', None)
            current = copy.deepcopy(getattr(guardian, 'current', None))
            version = copy.deepcopy(getattr(guardian, 'version', None))
            mc = getattr(o, 'manager', None)
            control = {k: copy.deepcopy(getattr(mc, k, None)) for k in CONTROL_KEYS}
            keep = getattr(o, 'keep_loaded', None)
            memory = getattr(keep, 'memory', None)
            memory = memory if isinstance(memory, dict) else {}
            keep = {
                'on': memory.get('enabled') is True,
                'appliedAt': memory.get('appliedAt'),
                'restartAt': memory.get('restartAt'),
                'restartOutcome': memory.get('restartOutcome'),
                'effective': dig(getattr(keep, 'policy', None), 'effective'),
            }
            weights = {
                x['id']: x.get('estimated_memory_gb')
                for x in getattr(o, 'local', None) or []
                if isinstance(x, dict) and isinstance(x.get('id'), str)
            }
            decision = getattr(o, 'last_demand_decision', None)
            decision = decision if isinstance(decision, dict) else {}
            demand = {
                'at': decision.get('at'),
                'model': dig(decision, 'manager', 'home', 'model'),
                'source': dig(decision, 'manager', 'home', 'source'),
            }
        return settings, raw, live, current, version, control, keep, weights, demand

    def copy_hardware(self):
        """The collector's latest telemetry reading (before the optimizer has one), copied
        under the collector's lock."""
        lock = getattr(self.c, 'lock', None)
        if lock is None:
            return {}
        with lock:
            hardware = getattr(self.c, 'hardware', None)
            hardware = hardware if isinstance(hardware, dict) else {}
            out = {k: hardware[k] for k in HARDWARE_KEYS if k in hardware}
            out.setdefault('at', getattr(self.c, 'hardware_at', None))
        return out

    def open_reader(self):
        """G11's own read-only connection to the history file, on the calling thread (the
        loop's), used only there: SQLite refuses it on another thread and refuses any write.
        None when there is no file or it can't be opened or read; reads then take the shared
        history lock as before. Its writes never use it (flush: the shared lock, one writer)."""
        self.close_reader()
        if not self.db_path:
            return None
        try:
            uri = pathlib.Path(self.db_path).as_uri() + '?mode=ro'
            reader = sqlite3.connect(
                uri, uri=True, timeout=READER_BUSY_SECONDS, isolation_level=None
            )
        except (sqlite3.Error, ValueError, OSError):
            log.debug('G11 could not open its own reader: the shared lock', exc_info=True)
            return None
        try:
            reader.row_factory = sqlite3.Row
            reader.execute('SELECT count(*) FROM sqlite_master').fetchall()
        except sqlite3.Error:
            log.debug('G11 could not read with its own reader: the shared lock', exc_info=True)
            reader.close()
            return None
        self.reader, self.reader_thread = reader, threading.get_ident()
        return reader

    def close_reader(self):
        """Closes G11's own reader (on its thread: the loop's end)."""
        reader, self.reader, self.reader_thread = self.reader, None, None
        if reader is not None:
            try:
                reader.close()
            except sqlite3.Error:
                log.debug('G11 could not close its own reader', exc_info=True)

    @staticmethod
    def busy(error):
        """SQLite's busy or locked error (SQLITE_BUSY, SQLITE_LOCKED), not a missing table."""
        text = str(error).lower()
        return 'locked' in text or 'busy' in text

    def read_db(self, sql, args=(), wait=LOCK_WAIT_SECONDS):
        """The rows of one short read, or None: a missing table, or a busy database or history
        lock (the step goes on without them). On G11's thread with its own reader open, the
        read uses that read-only connection and never waits on the shared history lock;
        elsewhere (view(), report_field(), a step run by a test or replay) it takes the shared
        lock for `wait` seconds at most. In a step, the first busy read skips the rest of that
        step's reads, and the time waited is the step's wait, not G11's own time."""
        reads = getattr(self.local, 'reads', None)  # set by step() on its own thread
        if reads is not None and reads['busy']:
            reads['skipped'] += 1
            return None
        started = time.perf_counter()  # a busy read's time since then is waiting
        if self.reader is not None and self.reader_thread == threading.get_ident():
            try:
                return self.reader.execute(sql, args).fetchall()
            except sqlite3.OperationalError as error:
                if not self.busy(error):
                    return None
        else:
            lock = self.h.lock
            got = lock.acquire(timeout=wait)
            if got:
                if reads is not None:  # waiting for another thread's hold
                    reads['wait'] += time.perf_counter() - started
                started = time.perf_counter()
                try:
                    return self.h.db.execute(sql, args).fetchall()
                except sqlite3.OperationalError as error:
                    if not self.busy(error):
                        return None
                finally:
                    lock.release()
        if reads is None:
            self.source_errors['view_busy'] += 1
        else:
            reads['wait'] += time.perf_counter() - started
            reads['busy'] += 1
            self.source_errors['db_busy'] += 1
        return None

    def read_live(self, now):
        """(live actions since the cursors, the new cursors, stall events, good-news times).
        Nothing moves until step() commits them."""
        cursors, actions, stall = dict(self.cursors), [], []
        good = list(self.good)
        rows = self.read_db(
            'SELECT id,at,who,kind,action,target,allowed FROM guardian_decisions WHERE id>? '
            'ORDER BY id LIMIT ?',
            (cursors['decisions'], CURSOR_LIMIT),
        )
        for row in rows or []:
            cursors['decisions'] = max(cursors['decisions'], row[0])
            found = live_from_decision(tuple(row))
            if found:
                actions.append(found)
        rows = self.read_db(
            'SELECT id,at,kind,model,detail FROM opt_events WHERE id>? ORDER BY id LIMIT ?',
            (cursors['events'], CURSOR_LIMIT),
        )
        for row in rows or []:
            row = tuple(row)
            cursors['events'] = max(cursors['events'], row[0])
            if row[2] == 'recovered' and finite(row[1]):
                good.append(row[1])
            elif row[2] in STALL_EVENTS:
                stall.append((row[2], row[1], row[4]))
            found = live_from_event(row)
            if found:
                actions.append(found)
        kept = []
        for a in sorted(actions, key=lambda a: a['at']):
            if a['who'] == 'manager.notice' and any(
                abs(a['at'] - t) <= GOOD_NEWS_SECONDS for t in good
            ):
                continue  # a repair that worked, told as good news: not a problem notice
            # One command written twice (as guardian_report.command_evidence merges them).
            if not any(
                (k['action'], k['kind'], k['who']) == (a['action'], a['kind'], a['who'])
                and target_key(k['target']) == target_key(a['target'])
                and abs(k['at'] - a['at']) <= DUPLICATE_SECONDS
                for k in kept
            ):
                kept.append(a)
        with self.lock:
            injected = [dict(r) for r in self.injected]
        return kept + injected, cursors, stall, good, len(injected)

    def read_toml(self, raw, now):
        """provider.toml's enabled models, idle choice and memory reserve: a stat at most once a
        minute, a read only when its mtime changed (§1 rule 4)."""
        cache = self.toml
        if cache['at'] is not None and 0 <= now - cache['at'] < TOML_SECONDS:
            return cache['value']
        cache['at'] = now
        path = config_path(self.home, raw, now)
        try:
            stat = path.stat()
            key = (str(path), stat.st_mtime_ns, stat.st_size)
        except OSError:
            key = (str(path), None, None)
        if key != cache['key']:
            options = ['--config', str(path)]
            cache['value'] = {
                'models': manager.toml_models(self.home, options),
                'idleChosen': manager.idle_unload_chosen(self.home, options)
                if key[1] is not None
                else False,
                'reserveGB': configured_reserve_gb(self.home, options),
            }
            cache['key'] = key
        return cache['value']

    def every_downloaded(self, raw, toml, now):
        """With `enabled_models = []` (Darkbloom serves every downloaded model: Darkbloom.swift:
        157-164), how many it serves, counted as for a command (manager.many_models
        for_commands, the Optimizer's model list <= 10 min old, else what Darkbloom advertises);
        None otherwise or unknown. Read every step: the models on the Mac change without
        provider.toml changing (B52)."""
        if toml.get('models') != []:
            return None
        options = ['--config', str(config_path(self.home, raw, now))]
        downloaded = manager.downloaded_models(self.o, raw, now)
        count = manager.many_models(
            self.home, options, raw.get('advertised_models'), downloaded, for_commands=True,
            least=1,
        )  # fmt: skip
        return count or None

    def refresh(self, now):
        """Every REFRESH_SECONDS: the track record (G11's verify rows, written or still in the
        batch), the saved quiet hours and the models' load times ('switched' downtime). Bounded
        reads; a busy history lock keeps the values it had until the next refresh."""
        if self.refreshed_at is not None and 0 <= now - self.refreshed_at < REFRESH_SECONDS:
            return
        self.refreshed_at = now
        rows = self.read_db(
            "SELECT action,evidence FROM guardian_shadow WHERE kind='verify' AND at>=? "
            'ORDER BY id DESC LIMIT ?',
            (now - KEEP_SECONDS, ATTEMPTS_LIMIT),
        )
        if rows is not None:
            with self.lock:  # outcomes still in the batch: not in the table yet
                waiting = [
                    (r['action'], r['evidence'])
                    for r in self.pending
                    if r['kind'] == 'verify' and r['id'] is None
                ]
            attempts = []
            for action, evidence in rows[::-1] + waiting:
                try:
                    e = json.loads(evidence or '{}')
                except ValueError:
                    continue
                if isinstance(e, dict) and finite(e.get('at')) and not e.get('hypothetical'):
                    attempts.append(
                        {
                            'cause': e.get('cause'),
                            'action': action,
                            'at': e['at'],
                            'outcome': e.get('outcome'),
                        }
                    )
            self.attempts = attempts
        saved = self.read_db('SELECT data FROM cache WHERE key=?', (notify_settings.CACHE_KEY,))
        if saved is not None:
            try:
                self.notify_saved = json.loads(saved[0][0]) if saved else None
            except (ValueError, TypeError):
                self.notify_saved = None
        rows = self.read_db(
            "SELECT model,downtime FROM opt_events WHERE id>? AND kind='switched' "
            'ORDER BY id DESC LIMIT 400',
            (max(0, self.cursors['events'] - LOAD_LOOKBACK),),
        )
        if rows is not None:
            loads = collections.defaultdict(list)
            for model, downtime in rows:
                if isinstance(model, str) and finite(downtime) and downtime > 0:
                    if len(loads[model]) < 20:
                        loads[model].append(downtime)
            self.load_p90 = {m: percentile(v, 0.9) for m, v in loads.items()}

    def budget_attempts(self, snapshot):
        """The budget's judged automatic restarts as attempts ('paid' is a fix, 'unpaid' not),
        unless G11 judged the same restart itself (a verify row)."""
        out = []
        own = [a['at'] for a in self.attempts if a.get('action') in ('restart', 'start')]
        for a in dig(snapshot, 'attempts') or []:
            if not isinstance(a, dict) or not finite(a.get('at')) or a.get('kind') == 'manual':
                continue
            result = {'paid': 'fixed', 'unpaid': 'not_fixed'}.get(a.get('outcome'))
            if a.get('action') not in ('restart', 'start') or result is None:
                continue
            if any(abs(t - a['at']) <= DUPLICATE_SECONDS for t in own):
                continue
            cause = gsp.WHO_CAUSE.get(a.get('who')) or 'unknown'
            out.append({'cause': cause, 'action': a['action'], 'at': a['at'], 'outcome': result})
        return out

    def stall_inputs(self, raw, verdict, live, now):
        """The plan's `stall` group: the serving model, the jobs due at this Mac's own share in a
        base-only spell (at most once a minute), this session's jobs less the test requests, its
        warm time (since G11 first saw it warm and authorized), the model's demand (G3's reading,
        else G11's own while a warm session has served no job), the last test request."""
        models = observed_models(raw.get('advertised_models'))
        running = state_fresh(raw, now)
        warm = observed_models(raw.get('warm_models')) if running else []
        ready = bool(models and all(m in warm for m in models) and daemon_authorized(raw))
        key = session_key(raw) if running else None
        if key != self.warm['session']:
            self.warm = {'session': key, 'since': None}
        if not ready:
            self.warm['since'] = None
        elif self.warm['since'] is None:
            self.warm['since'] = now
        started = raw.get('started_at')
        tests = sum(1 for t in self.probes if finite(started) and t >= started)
        served = manager.served(raw) if running else None
        v = verdict or {}
        due = None
        if v.get('code') == 'base_only' and finite(v.get('since')) and models:
            due = self.due_jobs(models, v['since'], live, now)
        since = self.warm['since']
        jobs = max(0, served - tests) if finite(served) else None
        credits = self.session_credits(live, started, now) if running else None
        lone = bool(
            jobs == 1
            and gsp.lone_job(
                v, {'startedAt': started}, {'sessionCredits': credits}, now
            )
        )
        reading = {}
        last = v.get('lastJobAt') if finite(v.get('lastJobAt')) else v.get('since')
        if v.get('code') == 'base_only' and finite(last) and models:
            # W8: the stall ladder's own demand reading since the work stopped, so G11's restart
            # waits where live's would (stall_recovery.restart_demand).
            reading = self.restart_demand(models, last, v.get('peers'), now) or {}
        present, pressure = dig(v, 'demand', 'present'), None
        if ready and (jobs == 0 or lone):
            # H1's never-served rule (design §3, shared accounts too): G3 reads demand only for
            # a base_only verdict, so G11 reads it here (the model's, as G3 and the ladder do).
            found, pressure = self.network_demand(models, now)
            present = found if present is None else present
        # b53: the suspect and confirm times scale with the model's normal quiet as live's ladder
        # does (stall_recovery.quiet_seconds: the test request lightly, the restart up to 45 min;
        # today's while Macs like this one are busy on it).
        # Macs like this one busy as live's ladder reads it (peers_busy: for PEER_SILENCE_SECONDS).
        quiet = v.get('quiet')
        busy = stall_recovery.peers_busy(
            {'busy': dig(v, 'peers', 'busy'), 'seconds': dig(v, 'peers', 'quietSeconds')}
        )
        return {
            'model': models or None,
            'suspectSeconds': stall_recovery.quiet_seconds(
                gsp.STALL_SUSPECT_SECONDS, quiet, 'probe', busy
            ),
            'confirmSeconds': stall_recovery.quiet_seconds(
                gsp.STALL_CONFIRM_SECONDS, quiet, 'restart', busy
            ),
            'dueJobs': due,
            'sessionJobs': jobs,
            'sessionWarmSeconds': now - since if finite(since) else (0 if running else None),
            'demandPresent': present,
            'demandPressure': pressure,
            'demandHeld': reading.get('held'),
            'demandGate': reading.get('gate'),
            'probeReady': {'self-route': True, 'local': False}.get(self.nudge),
            'lastProbeAt': self.probes[-1] if self.probes else None,
            'jobAfterProbe': None,  # the plan compares the verdict's last job with the probe
            'sessionCredits': credits,
        }

    def session_credits(self, live, started, now):
        """This session's paid jobs while it is young (gsp.lone_job): {count,
        lastAt, microUsd, tokens} (the largest price and token count), or None: an old session,
        no account, or the credits can't be read."""
        account = (live or {}).get('account')
        young = finite(started) and 0 <= now - started < gsp.LONE_JOB_SESSION_SECONDS
        if not account or not young:
            return None
        rows = self.read_db(
            """SELECT count(*),max(at),max(micro_usd),max(output_tokens) FROM credits
            WHERE account=? AND at>=? AND model!='base_reward'""",
            (account, started),
        )
        if not rows:
            return None
        count, last, price, tokens = rows[0]
        return {'count': count, 'lastAt': last, 'microUsd': price, 'tokens': tokens}

    def network_demand(self, models, now):
        """(present, pressure) of the serving models' network demand in opt_network, as G3
        (present: the last DEMAND_SECONDS carried at least MIN_DEMAND_LOAD requests, active plus
        queued) and the stall ladder's restart gate (pressure: the last PRESSURE_SECONDS' requests
        per warm provider, stall_recovery.demand) read it; a pair's busiest model. One bounded
        read a minute at most; (None, None) without readings."""
        cache, key = self.demand, tuple(models)
        if cache['key'] == key and 0 <= now - (cache['at'] or -1e18) < DUE_SECONDS:
            return cache['value']
        rows = self.read_db(
            'SELECT at,model,active,queued,warm FROM opt_network WHERE at>=? AND model IN (%s) '
            'ORDER BY at LIMIT ?' % ','.join('?' for _ in models),
            (now - DEMAND_SECONDS, *models, DEMAND_ROWS),
        )
        if rows is None:
            return cache['value'] if cache['key'] == key else (None, None)
        present = pressure = None
        for model in models:
            samples = [
                {'at': r[0], 'active': r[2], 'queued': r[3], 'warm': r[4]}
                for r in rows
                if r[1] == model
            ]
            recent = stall_recovery.demand(samples, now - DEMAND_SECONDS, now + 1)
            if recent is not None:
                present = bool(present) or recent['load'] >= MIN_DEMAND_LOAD
            gate = stall_recovery.demand(samples, now - PRESSURE_SECONDS, now + 1)
            if gate is not None:
                pressure = max(pressure or 0.0, gate['pressure'])
        value = (present, None if pressure is None else round(pressure, 3))
        cache.update(at=now, key=key, value=value)
        return value

    def restart_demand(self, models, last, peers, now):
        """W8: the stall ladder's demand reading for a restart (stall_recovery.restart_demand)
        since the work stopped at `last`: {'held', 'gate'}, the gate 'fell', 'low' or None. Macs
        like this one busy (G3's peers, which are stall_recovery.peer_stall's) overrule it as in
        the ladder. A pair: held if any of its models held, fallen only if all fell, and no gate
        while any model's demand allows a restart. One bounded read of opt_network a minute at
        most; None without a reading (a busy history lock, a spell older than the episode)."""
        if not 0 <= now - last <= stall_recovery.EPISODE_LIMIT_SECONDS:
            return None
        cache, key = self.held, (tuple(models), last)
        if not (cache['key'] == key and 0 <= now - (cache['at'] or -1e18) < DUE_SECONDS):
            rows = self.read_db(
                'SELECT at,model,active,queued,warm FROM opt_network WHERE at>=? AND model IN (%s) '
                'ORDER BY at LIMIT ?' % ','.join('?' for _ in models),
                (last - stall_recovery.BASELINE_SECONDS, *models, DEMAND_ROWS),
            )
            if rows is None and cache['key'] != key:
                return None
            if rows is not None:
                samples = {
                    m: [
                        {'at': r[0], 'active': r[2], 'queued': r[3], 'warm': r[4]}
                        for r in rows
                        if r[1] == m
                    ]
                    for m in models
                }
                cache.update(at=now, key=key, value=samples)
        peer = (
            {
                'busy': peers.get('busy'),
                'working': peers.get('working'),  # beta 54: sustained, as busy (peers_busy_long)
                'seconds': peers.get('quietSeconds'),
            }
            if isinstance(peers, dict)
            else None
        )
        found = [
            stall_recovery.restart_demand(cache['value'].get(m, []), last, now, peer)
            for m in models
        ]
        helds, gates = [f['held'] for f in found], [f['gate'] for f in found]
        return {
            'held': True if True in helds else False if helds and all(h is False for h in helds)
            else None,
            'gate': None if None in gates else 'fell' if all(g == 'fell' for g in gates)
            else 'low',
        }  # fmt: skip

    def due_jobs(self, models, since, live, now):
        """stall_recovery.due_jobs over the spell (its own share of the model's demand), summed
        over a pair's models; one read of opt_ready_minutes and opt_network a minute at most."""
        cache, key = self.due, (tuple(models), since)
        if cache['key'] == key and 0 <= now - (cache['at'] or -1e18) < DUE_SECONDS:
            return cache['value']
        account, device = live.get('account'), live.get('device')
        if not account or not device:
            return None
        low = since - stall_recovery.EPISODE_LIMIT_SECONDS
        minutes = self.read_db(
            'SELECT at,model,seconds,jobs FROM opt_ready_minutes WHERE account=? AND device=? '
            'AND at>=? ORDER BY at LIMIT 800',
            (account, device, low),
        )
        if minutes is None:
            return cache['value'] if cache['key'] == key else None
        rows = [{'at': r[0], 'model': r[1], 'seconds': r[2], 'jobs': r[3]} for r in minutes]
        total = None
        for model in models:
            found = self.read_db(
                'SELECT at,active,queued,warm FROM opt_network WHERE model=? AND at>=? '
                'ORDER BY at LIMIT 3000',
                (model, low),
            )
            samples = [
                {'at': s[0], 'active': s[1], 'queued': s[2], 'warm': s[3]} for s in found or []
            ]
            due = stall_recovery.due_jobs(rows, samples, model, since, now)
            if due is not None:
                total = (total or 0.0) + due
        cache.update(at=now, key=key, value=None if total is None else round(total, 2))
        return cache['value']

    def loaded_since_error(self, raw, settings, live, now):
        """B21 (manager.ManagerControl.loaded_since_error, BK Main Sep 30): the model of this
        session's last load error has a ready minute (opt_ready_minutes) that began after the
        error and after the session started, so the error is stale: daemon-state keeps it until
        the next one. None when unknown (no error, no account, a busy history lock). Once True
        it holds for that error; False is read again at most once a minute."""
        failure = raw.get('last_model_load_error')
        failure = failure if isinstance(failure, dict) else {}
        at, model = failure.get('at'), failure.get('model')
        if not finite(at) or not isinstance(model, str) or not model:
            return None
        started = raw.get('started_at') if finite(raw.get('started_at')) else 0
        cache, key = self.since_error, (at, model, started)
        if cache['key'] == key and (
            cache['value'] is True or 0 <= now - (cache['at'] or -1e18) < DUE_SECONDS
        ):
            return cache['value']
        account = live.get('account') or settings.get('account')
        device = live.get('device') or settings.get('device')
        if not account or not device:
            return None
        serving = selection_key(raw.get('advertised_models'))
        names = [n for n in dict.fromkeys([model, serving]) if n]
        found = self.read_db(
            'SELECT 1 FROM opt_ready_minutes WHERE account=? AND device=? AND at>=? AND at>=? '
            'AND seconds>0 AND model IN (%s) LIMIT 1' % ','.join('?' for _ in names),
            (account, device, at, started, *names),
        )
        if found is None:
            return cache['value'] if cache['key'] == key else None
        cache.update(at=now, key=key, value=bool(found))
        return cache['value']

    def vm_reading(self):
        """guardian_verdict.VM's latest `vm_stat` reading as it holds it (never run here)."""
        vm = getattr(guardian_verdict, 'VM', None)
        if vm is None:
            return None
        with vm.lock:
            value, at = vm.value, vm.at
        return value if finite(value) and finite(at) else None

    def purge_allowed(self):
        """The purge permission as the model controls last checked it (never checked here)."""
        selection = getattr(self.o, 'manual_selection', None)
        lock = getattr(selection, 'permission_lock', None)
        if lock is None:
            return None
        with lock:
            permission = copy.deepcopy(getattr(selection, 'permission', None))
        status = dig(permission, 'status')
        return None if not status else status == 'ready'

    def runtime_verified(self, now):
        """This Mac's /v1/stats `runtime_verified` (the update check's row), while fresh."""
        guard = getattr(self.c, 'guardian_release_guard', None)
        lock = getattr(guard, 'lock', None)
        if lock is None:
            return None
        with lock:
            stats = copy.deepcopy(getattr(guard, 'stats', None))
        at = dig(stats, 'at')
        if not finite(at) or not 0 <= now - at <= STATS_FRESH:
            return None
        value = stats.get('runtimeVerified')
        return value if isinstance(value, bool) else None

    def update_check(self, now):
        """W2: G9's update check of Darkbloom still open (guardian_release_events, a 'darkbloom'
        row 'checking': installed, not yet settled), its change time, at most
        gsp.UPDATE_CHECK_MAX_SECONDS old: {'at', 'open': True}, else None."""
        rows = self.read_db(
            'SELECT at FROM guardian_release_events WHERE kind=? AND status=? AND at>=? AND at<=? '
            'ORDER BY at DESC LIMIT 1',
            ('darkbloom', 'checking', now - gsp.UPDATE_CHECK_MAX_SECONDS, now + 60),
        )
        at = rows[0][0] if rows else None
        return {'at': at, 'open': True} if finite(at) else None

    def update_wave(self, serving, now):
        """W2: B30's update-wave reading (stall_recovery.update_hold) for the plan: Darkbloom's
        update moment B30 judges by (guardian_report.update_moment, as stall_control reads it)
        and whether other Macs lost work too: live B30 holding its restart for the update now
        (StallControl's fresh status), or the Macs serving this model down FLEET_DROP for 15 min
        (network_health.others_affected on fleet_now with the coordinator-restart spans, as
        StallControl.fleet). Read on G11's own reader, the fleet once per 30-s capacity reading.
        None without an update."""
        try:
            from guardian_report import update_moment
            from network_health import fleet_now, others_affected, restart_spans
        except Exception:
            return None

        def cache(key):
            rows = self.read_db('SELECT data FROM cache WHERE key=?', (key,))
            return json.loads(rows[0][0]) if rows else None

        within = stall_recovery.UPDATE_RECENT_SECONDS + stall_recovery.BASE_NIGHT_SECONDS
        update = update_moment(self.read_db, cache, now, within)
        if not isinstance(update, dict) or not finite(update.get('at')):
            return None
        stall = getattr(self.o, 'stall', None)
        status = stall.snapshot(now) if callable(getattr(stall, 'snapshot', None)) else {}
        base = status.get('base') if isinstance(status, dict) and status.get('fresh') else None
        affected = isinstance(base, dict) and base.get('update') is True
        if not affected and serving and now - update['at'] <= stall_recovery.UPDATE_RECENT_SECONDS:
            key = (serving, int(now // 30), update['at'])
            if self.wave['key'] != key:
                skip = restart_spans(getattr(self.o, 'network_health', None), now)
                self.wave = {'key': key, 'value': fleet_now(
                    self.read_db, members(serving), now, update['at'], skip=skip
                )}  # fmt: skip
            affected = others_affected(self.wave['value']) is True
        return {'readAt': now, 'updateAt': update['at'], 'affected': bool(affected)}

    def serving_reading(self, raw, now):
        """The plan's `serving` group: the request Darkbloom is working on, as live's restart
        guards read it (serving_now.reading: check() on the collector's spell, ServingNow.latest,
        and this step's copy of daemon-state; for a repair and for a voluntary move), and
        `probe` (beta 57) BUSY_STUCK while live's ladder would let its test request through.
        Codes and times only. None without the collector's tracker (nothing is held then, as
        live)."""
        tracker = getattr(self.o, 'serving_now', None)
        if tracker is None:
            return None
        out = {'readAt': now, **serving_now.reading(raw, tracker.latest(now), now)}
        # Beta 57: live's ladder lets its test request through a request with no progress
        # (stall_control.stuck_probe); G11 takes the ladder's own grounds for it, fresh.
        stall = getattr(self.o, 'stall', None)
        reader = getattr(stall, 'stuck_reading', None)
        grounds = reader(now) if callable(reader) else None
        stuck = grounds is True and out.get('hold') == gsp.BUSY_HOLD
        out['probe'] = gsp.BUSY_STUCK if stuck else None
        return out

    @entry
    def observe(self, now=None):
        """The plan's inputs now (guardian_shadow_plan's INPUT CONTRACT), read only."""
        now = self.clock() if now is None else now
        return self.gather(now)[0]

    def gather(self, now):
        """(inputs, what step() commits: the cursors and stall events)."""
        settings, raw, live, current, version, control, keep, weights, demand = self.guarded(
            'optimizer', self.copy_optimizer, ({}, {}, {}, None, None, {}, {}, {}, {})
        )
        running = bool(state_fresh(raw, now))
        hardware = live.get('hardware') if isinstance(live.get('hardware'), dict) else {}
        if not hardware:
            hardware = live['hardware'] = self.guarded('hardware', self.copy_hardware, {})
        readings = hardware.get('at')
        fresh = finite(readings) and -5 < now - readings <= HARDWARE_FRESH
        thermal = hardware.get('thermal') if fresh else None
        vm = self.guarded('vm', self.vm_reading)
        pressure = link = None
        if guardian_verdict is not None:
            pressure = self.guarded(
                'pressure',
                lambda: guardian_verdict.memory_pressure(
                    raw if running else {}, {'memoryPressure': vm}
                ),
            )
            link = self.guarded(
                'link',
                lambda: guardian_verdict.chain_link(
                    raw, {'memoryPressure': vm, 'thermal': thermal}, now
                )[0],
            )
        system = raw.get('system') if running and isinstance(raw.get('system'), dict) else {}
        toml = self.guarded('toml', lambda: self.read_toml(raw, now), {}) or {}
        fits, covers = self.guarded(
            'memory',
            lambda: memory_facts(raw, live, weights, toml.get('reserveGB'), now),
            (None, None),
        )
        failures = dig(settings, 'endpointSetupFailure', 'count')
        stats = raw.get('stats') if isinstance(raw.get('stats'), dict) else {}
        local = {
            'readAt': number(live.get('at')),
            'running': running,
            'seenAt': number(raw.get('written_at')),
            'startedAt': number(raw.get('started_at')),
            'version': short(raw.get('version'), 40),
            'connection': short(dig(raw, 'trust', 'status'), 40),
            'authorized': daemon_authorized(raw) if running else None,
            'lifecycle': outcome(raw, 'lifecycle'),
            'modelSwitch': outcome(raw, 'model_switch'),
            'models': observed_models(raw.get('advertised_models')),
            'warm': observed_models(raw.get('warm_models')) if running else [],
            'preloadPending': preloading(raw),
            'loadTransition': raw.get('load_transition_active') is True,
            'inferenceActive': raw.get('inference_active')
            if isinstance(raw.get('inference_active'), bool)
            else None,
            'requestsServed': number(stats.get('requests_served')),
            'loadError': load_error(raw),
            'mlxActiveGB': number(dig(raw, 'capacity', 'gpu_memory_active_gb')),
            'autopilot': autopilot(raw),
            'admissionClosed': bool(admission_closed(raw)),
            'admissionFailed': bool(admission_failed(raw)),
            'drainedIdle': bool(drained_idle(raw)),
            'busy': manager.provider_busy(raw),
            'chainLink': link,
            'loaded': bool(manager.loaded(raw, now)[0]) if raw else None,
            'loadedSinceError': self.guarded(
                'since_error', lambda: self.loaded_since_error(raw, settings, live, now)
            ),
            'endpointUsable': False
            if type(failures) is int and failures >= ENDPOINT_FAILURES
            else None,
            'memoryFits': fits,
            'purgeCovers': covers,
        }
        verdict = self.guarded('verdict', lambda: self.verdict_source(now))
        verdict = verdict if isinstance(verdict, dict) else None
        serving = selection_key(local['models'])
        health = getattr(self.o, 'network_health', None)
        outage = ended = None
        if health is not None:
            model = {'model': serving} if serving else {}
            outage = self.guarded('outage', lambda: health.outage(now, **model))
            ended = self.guarded('ended', lambda: health.ended_outage(now, **model))
        budget = getattr(self.o, 'guardian_budget', None)
        snapshot = limits = None
        if callable(getattr(budget, 'snapshot', None)):
            snapshot = self.guarded('budget', budget.snapshot)
        if isinstance(snapshot, dict) and guardian_budget is not None:
            limits = self.guarded('caps', lambda: guardian_budget.caps(snapshot, now))
        if isinstance(limits, dict):
            limits['purgeAllowed'] = self.guarded('permission', self.purge_allowed)
        latest = {}
        if guardian_modes is not None:
            latest = self.guarded('modes', guardian_modes.latest_inputs, {}) or {}
        changed = version[1] if isinstance(version, (list, tuple)) and len(version) == 2 else None
        signs = [t for t in (changed, dig(snapshot, 'versionAt')) if finite(t)]
        actions, cursors, stall_events, good, noted = self.read_live(now)
        inputs = {
            'now': now,
            'scope': current,
            'controller': self.controller(settings, control, keep, raw, demand, latest, now),
            'verdict': verdict,
            'local': local,
            'host': {
                'readingsAt': readings if finite(readings) else None,
                'awake': True if fresh else None,
                'onBattery': hardware.get('powerSource') in ('Battery Power', 'UPS Power')
                if fresh and hardware.get('powerSource')
                else None,
                'thermal': short(system.get('thermal_state') or thermal, 20),
                'memoryPressure': number(pressure),
            },
            'network': {
                'outage': {'since': outage.get('since'), 'scope': outage.get('scope')}
                if isinstance(outage, dict)
                else None,
                'ended': {'end': ended.get('end'), 'scope': ended.get('scope')}
                if isinstance(ended, dict)
                else None,
                'jitter': number(getattr(health, 'jitter', None)),
                'runtimeVerified': self.guarded('runtime', lambda: self.runtime_verified(now)),
                # Beta 54: OpenRouter's status for the serving selection (gate.serving).
                'servingHealth': self.guarded(
                    'serving_health',
                    lambda: serving_health.shadow_input(
                        getattr(self.o, 'serving_health', None), serving, now
                    ),
                ),
            },
            'update': {
                'versionAt': max(signs) if signs else None,
                'watchdogAt': dig(snapshot, 'watchdogAt'),
                'exitedAt': None,  # G3's darkbloom_updating reason carries provider-run.json's
                **update_hold(snapshot),
                'check': self.guarded('update_check', lambda: self.update_check(now)),
                'wave': self.guarded('update_wave', lambda: self.update_wave(serving, now)),
            },
            'serving': self.guarded('serving', lambda: self.serving_reading(raw, now)),
            'stall': self.guarded('stall', lambda: self.stall_inputs(raw, verdict, live, now)),
            'limits': limits,
            'toml': {
                'models': toml.get('models'),
                'idleChosen': toml.get('idleChosen'),
                'everyDownloaded': self.guarded(
                    'every_downloaded', lambda: self.every_downloaded(raw, toml, now)
                ),
            },
            'keepLoaded': {
                'on': bool(keep.get('on')),
                'effectiveMinutes': number(keep.get('effective')),
                'appliedAt': number(keep.get('appliedAt')),
                'restartAt': number(keep.get('restartAt')),
            },
            'quiet': self.guarded('quiet', lambda: quiet_facts(self.notify_saved, now)),
            'history': {
                'restartMinutes': self.guarded(
                    'restarts', lambda: restart_minutes(self.verdict_result(now))
                ),
                'loadP90Seconds': self.load_p90.get(serving) if serving else None,
            },
            'live': actions,
            'attempts': self.attempts + self.budget_attempts(snapshot),
        }
        commit = {'cursors': cursors, 'stall': stall_events, 'good': good, 'noted': noted}
        return inputs, commit

    def controller(self, settings, control, keep, raw, demand, latest, now):
        """The plan's `controller` group, from copies; the manager's hold per BK Main."""
        m = settings.get('manager') or {}
        result = settings.get('manualResult')
        result = result if isinstance(result, dict) else {}
        switched = settings.get('lastSwitchAt') if finite(settings.get('lastSwitchAt')) else 0
        pending = settings.get('pending') if isinstance(settings.get('pending'), dict) else None
        restart = keep.get('restartAt')
        drain = control.get('drain') if isinstance(control.get('drain'), dict) else None
        if drain and drain.get('session') != session_key(raw):
            drain = None
        if drain is None and manager.closed(raw):
            # Who closed it, judged as note_drain would (drain_owner is pure; drain_record
            # would remember it).
            owner = manager.drain_owner(settings, raw, now, control.get('watching_since'))
            drain = {'since': None, 'closedAt': None, 'owner': owner}
        home = m.get('home') if isinstance(m.get('home'), dict) else {}
        blocked = m.get('blocked') if isinstance(m.get('blocked'), dict) else {}
        until = blocked.get(home.get('model')) if isinstance(home.get('model'), str) else None
        if finite(m.get('retryAt')) and m['retryAt'] > now:
            held = 'retry'
        elif m.get('homeRetry'):
            held = 'home_retry'
        elif m.get('homeNotice'):
            held = 'notice'
        elif home.get('failedAt'):
            held = 'failed_pin'
        elif finite(until) and until > now:
            held = 'blocked'
        else:
            held = None
        hold = None
        if demand.get('model') and finite(demand.get('at')):
            if 0 <= now - demand['at'] <= HOLD_FRESH_SECONDS:
                hold = {'model': demand['model'], 'source': demand.get('source')}
        command = control.get('last_command')
        command = command if isinstance(command, dict) else None
        if drain is not None:
            # W4: the target of the switch BloomGauge started (its own `darkbloom start
            # --model` or, from 1.64, `darkbloom switch --model`; a pick in the app included), so
            # a stuck one is restarted toward it.
            sent = settings.get('providerCommand')
            sent = sent if isinstance(sent, dict) else {}
            mine = drain.get('owner') in ('bloomgauge', 'you') and sent.get('action') in (
                'start',
                'switch',
            )
            drain = dict(drain, target=sent.get('model') if mine else None)
        tick, unloaded = control.get('tick_at'), control.get('unloaded_since')
        return {
            'mode': settings.get('mode'),
            'pending': {'kind': pending.get('kind'), 'at': pending.get('at')} if pending else None,
            'requestedModel': settings.get('requestedModel'),
            'watchManual': bool(
                settings.get('mode') == 'observe'
                and result.get('status') == 'completed'
                and now - switched < 600
            ),
            'keepLoadedRestart': bool(
                keep.get('restartOutcome') == 'started'
                and finite(restart)
                and 0 <= now - restart < KEEP_LOADED_RESTART_SECONDS
            ),
            'observedSince': number(control.get('observed_since')),
            'tickGap': now - tick if finite(tick) else None,
            'lastCommand': {
                k: command.get(k) for k in ('at', 'target', 'heldAt', 'restarted', 'gaveUp')
            }
            if command
            else None,
            'drain': {k: drain.get(k) for k in ('since', 'closedAt', 'owner', 'target')}
            if drain
            else None,
            'unloadedSince': number(unloaded),
            'bootstrapAt': number(control.get('bootstrap_at')),
            'disabled': latest['disabled'] if isinstance(latest.get('disabled'), bool) else None,
            'plist': True if finite(unloaded) else None,  # the manager's unloaded() saw it
            'manager': {
                'hold': hold,
                'home': {k: home.get(k) for k in ('model', 'source', 'failedAt')} if home else None,
                'lastGood': dig(m, 'lastGood', 'model'),
                'excursion': m.get('excursion') if isinstance(m.get('excursion'), dict) else None,
                'pairFallback': m.get('pairFallback')
                if isinstance(m.get('pairFallback'), dict)
                else None,
                'switchPending': held,
                'recovery': bool(m.get('recovery')),
            },
        }

    def verdict_result(self, now):
        guardian = self.verdict_owner()
        return guardian.latest(now) if guardian is not None else None

    # -- the step ---------------------------------------------------------------------------------

    def switched_on(self):
        return self.auto_off is None and env_allows() and not off_file(self.data_dir)

    @entry
    def note_live(self, rows):
        """Live rows (the plan's LIVE_SPEC) to add to the next step: WP3's sim actuator reports
        G11's own actions this way (who 'shadow.<action>')."""
        with self.lock:
            self.injected.extend(dict(r) for r in rows or [] if isinstance(r, dict))

    @entry
    def step(self, now=None):
        """One step: observe, plan, compare with what live did, batch the rows (module
        docstring). None while G11 is off."""
        now = self.clock() if now is None else now
        if not self.switched_on():
            return None
        wall, cpu = time.perf_counter(), time.thread_time()
        reads = self.local.reads = {'wait': 0.0, 'busy': 0, 'skipped': 0}
        try:
            self.refresh(now)
            inputs, commit = self.gather(now)
        finally:
            self.local.reads = None
        decision, mem, args = gsp.step(inputs, self.mem)
        with self.lock:
            self.mem = mem
            self.cursors = commit['cursors']
            for kind, at, detail in commit['stall']:
                self.note_stall(kind, at, detail)
            self.good.extend(t for t in commit['good'] if t not in self.good)
            # Only what this step read: a note_live() since then waits for the next (N14).
            self.injected = self.injected[commit.get('noted', len(self.injected)) :]
            self.record = args.get('record') or {}
            queued = len(self.pending)
            self.log_step(now, decision, args, inputs)
            compared = self.compare(now, decision, args, inputs['live'])
            queued = len(self.pending) - queued
        ms = 1000 * (time.perf_counter() - wall)
        cpu_ms = 1000 * (time.thread_time() - cpu)
        wait_ms = min(ms, 1000 * reads['wait'])
        with self.lock:
            self.count_step(now, ms, cpu_ms, inputs, decision)
            self.count_reads(wait_ms, reads)
            desired = args['desired']
            result = {
                'at': now,
                'decision': decision,
                'desired': desired,
                'health': args['health'],
                'phase': args['phase'],
                'compared': compared,
                'rows': queued,
                'ms': round(ms, 2),
                'cpuMs': round(cpu_ms, 2),
                # G11's own time: the wall time less its reads' waits (the slow-step limit).
                'ownMs': round(ms - wait_ms, 2),
                'waitMs': round(wait_ms, 2),
                'busyReads': reads['busy'],
                'skippedReads': reads['skipped'],
            }
            self.last = result
        return result

    def count_step(self, now, ms, cpu_ms, inputs, decision):
        """Step statistics (caller holds self.lock)."""
        if self.started_at is None:
            self.started_at = now
        if self.heartbeat_at is None:
            self.heartbeat_at = now
        self.steps += 1
        self.wall.append(ms)
        self.cpu.append(cpu_ms)
        self.max_ms, self.max_cpu_ms = max(self.max_ms, ms), max(self.max_cpu_ms, cpu_ms)
        hour = self.hour
        if hour['start'] is None:
            hour['start'] = now
        hour['steps'] += 1
        hour['max'] = max(hour['max'], ms)
        if ms > SLOW_STEP_MS:
            self.wall_slow += 1
            hour['wallSlow'] += 1
        for name, value in (('wall', ms), ('cpu', cpu_ms)):
            if len(hour[name]) < HOUR_TIMES_KEPT:
                hour[name].append(value)
        code = dig(inputs, 'verdict', 'code')
        if dig(inputs, 'local', 'loaded') is True and code in GRAY_CODES:
            hour['gray'] += STEP_SECONDS / 60
        bucket = int(now // 3600) * 3600
        self.buckets[bucket] = self.buckets.get(bucket, 0) + 1
        while self.buckets and next(iter(self.buckets)) < bucket - 24 * 3600:
            self.buckets.popitem(last=False)

    def count_reads(self, wait_ms, reads):
        """A step's busy reads and wait (caller holds self.lock): reported apart from slow
        steps, which count G11's own time only."""
        self.waits.append(wait_ms)
        self.max_wait_ms = max(self.max_wait_ms, wait_ms)
        self.busy_reads += reads['busy']
        self.skipped_reads += reads['skipped']
        self.busy_steps += 1 if reads['busy'] else 0
        self.hour['busy'] += reads['busy']

    # -- the log ----------------------------------------------------------------------------------

    def room(self, now, quiet=False):
        """A row fits the hour's budget (ROWS_PER_HOUR, QUIET_ROWS_PER_HOUR for quiet ones)."""
        budget = self.budget
        hour = int(now // 3600)
        if budget['hour'] != hour:
            budget.update(hour=hour, rows=0, quiet=0)
        if budget['rows'] >= ROWS_PER_HOUR or (quiet and budget['quiet'] >= QUIET_ROWS_PER_HOUR):
            self.dropped += 1
            return False
        budget['rows'] += 1
        budget['quiet'] += 1 if quiet else 0
        return True

    def queue(self, row):
        """Mark `row` for the next flush (caller holds self.lock)."""
        row['v'] += 1
        if not row['queued']:
            row['queued'] = True
            self.pending.append(row)
        if len(self.pending) > PENDING_MAX:
            drop = next(
                (r for r in self.pending if r['id'] is None and r['kind'] != 'decision'), None
            )
            if drop is not None:
                self.pending.remove(drop)
                drop['queued'] = False
                self.dropped += 1

    def log_step(self, now, decision, args, inputs):
        """The decision, desired and verify rows of this step (caller holds self.lock)."""
        desired, health, phase = args['desired'], args['health'], args['phase']
        key = gsp.decision_key(decision)
        acting = decision.get('action') in gsp.ACTING
        # A new would-act (not a repeat) on a row whose comparison is already decided gets a
        # row of its own, even with the same key.
        again = bool(
            acting
            and not decision.get('repeat')
            and self.row is not None
            and self.row.get('category')
        )
        if key == self.row_key and not again:
            self.candidate = None
            if self.row is not None:
                self.row['last_at'] = now
                self.row['repeats'] += 1
        elif acting or self.candidate == key:
            # A would-act is written at once; a new wait or none once it held for two steps.
            self.candidate = None
            if self.row is not None:
                self.queue(self.row)  # its final last_at and repeats
            self.row, self.row_key = None, key
            if self.room(now, quiet=not acting):
                reasons = [r for r in decision.get('reasons') or [] if isinstance(r, str)]
                self.row = new_row(
                    'decision',
                    now,
                    scope=desired.get('scope'),
                    health=health.get('state'),
                    link=health.get('link'),
                    phase=decision.get('phase'),
                    deadline=number(decision.get('deadline')),
                    action=decision.get('action'),
                    target=target_key(decision.get('target')),
                    reasons=json.dumps(reasons[:REASONS_KEPT], separators=(',', ':')),
                    inputs=self.inputs_text(args) if acting else None,
                    evidence=dumps(self.evidence(decision, inputs)),
                )
                self.queue(self.row)
        else:
            self.candidate = key
        want = (
            desired.get('run'),
            desired.get('scope'),
            desired.get('owner'),
            target_key(desired.get('selection')),
            desired.get('keepWarm'),
            desired.get('modelCommands'),
            desired.get('repairs'),
            desired.get('autopilot'),
            desired.get('legacy'),
            desired.get('hold'),
            desired.get('resting'),
        )
        if want == self.desired_key:
            self.desired_candidate = None
        elif self.desired_candidate == want or self.desired_key is None:
            self.desired_candidate, self.desired_key = None, want
            if self.room(now, quiet=True):
                codes = [r for r in desired.get('reasons') or [] if isinstance(r, str)]
                self.queue(
                    new_row(
                        'desired',
                        now,
                        scope=desired.get('scope'),
                        target=target_key(desired.get('selection')),
                        reasons=json.dumps(codes[:REASONS_KEPT], separators=(',', ':')),
                        evidence=dumps(
                            {
                                'run': desired.get('run'),
                                'owner': desired.get('owner'),
                                'keepWarm': desired.get('keepWarm'),
                                'hold': desired.get('hold'),
                                'resting': desired.get('resting'),
                            }
                        ),
                    )
                )
        else:
            self.desired_candidate = want
        if acting and not decision.get('repeat') and self.row is not None:
            self.would_rows[(decision.get('action'), now)] = self.row
            while len(self.would_rows) > OPEN_KEPT:
                self.would_rows.popitem(last=False)
        verified = decision.get('verified')
        if isinstance(verified, dict) and verified.get('hypothetical'):
            self.hypothesized(now, verified, health, phase)
        elif isinstance(verified, dict) and verified.get('action') and self.room(now):
            e = {k: verified.get(k) for k in ('cause', 'at', 'outcome')}
            self.queue(
                new_row(
                    'verify',
                    now,
                    health=health.get('state'),
                    phase=phase.get('name'),
                    action=verified['action'],
                    reasons=json.dumps(['outcome.%s' % verified.get('outcome')]),
                    evidence=dumps(e),
                )
            )
            if finite(e['at']):
                self.attempts.append({'action': verified['action'], **e})

    def hypothesized(self, now, verified, health, phase):
        """The outcome of one of G11's would-acts that nobody carried out (the plan's shadow
        counterfactual): written onto that would-act's own decision row (evidence.outcome), so
        the log keeps one row per would-act with its hypothetical outcome. After a relaunch
        (the row no longer in memory) a 'verify' row marked hypothetical carries it. Never a
        track-record attempt: it didn't happen (caller holds self.lock)."""
        outcome = verified.get('outcome')
        row = self.would_rows.pop((verified.get('action'), verified.get('at')), None)
        if row is not None:
            try:
                old = json.loads(row.get('evidence') or '{}')
            except ValueError:
                old = {}
            old = old if isinstance(old, dict) else {}
            row['evidence'] = dumps(dict(old, outcome=outcome))
            self.queue(row)
            return
        if self.room(now):
            e = {k: verified.get(k) for k in ('cause', 'at', 'outcome')}
            self.queue(
                new_row(
                    'verify',
                    now,
                    health=health.get('state'),
                    phase=phase.get('name'),
                    action=verified.get('action'),
                    reasons=json.dumps(['outcome.%s' % outcome]),
                    evidence=dumps(dict(e, hypothetical=True)),
                )
            )

    @staticmethod
    def evidence(decision, inputs):
        """A decision row's small evidence: the verdict, the budget, an outage, the ladder."""
        limits = inputs.get('limits') or {}
        return {
            'verdict': dig(inputs, 'verdict', 'code'),
            'minutes': dig(inputs, 'verdict', 'minutes'),
            'hourLeft': limits.get('hourLeft'),
            'dayLeft': limits.get('dayLeft'),
            'outage': dig(inputs, 'network', 'outage', 'scope'),
            'cause': decision.get('cause'),
            'rung': decision.get('rung'),
            'logOnly': decision.get('logOnly') or None,
        }

    # -- comparison -------------------------------------------------------------------------------

    def compare(self, now, decision, args, live):
        """Match live's actions with G11's would-acts (§7 categories); returns the categories
        decided this step (caller holds self.lock). The same action (class and target) pairs at
        once, agree or timing. A different one pairs only once neither side met its own within
        MATCH_SECONDS (expire), so a different action that came first never takes the place of
        the same one arriving later (FailedReloadReplay: G11's restart meets live's restart, not
        the reload live tried before it). A live action is judged against what G11 decided at
        its step just before it (the ring)."""
        out = []
        for action in live or []:
            if not isinstance(action, dict) or action.get('action') not in CLASS:
                continue
            kind = action.get('kind') if action.get('kind') in gsp.LIVE_KINDS else 'recovery'
            item = {
                'at': action['at'] if finite(action.get('at')) else now,
                'action': action['action'],
                'target': target_key(action.get('target')),
                'who': short(action.get('who'), 60),
            }
            if kind in ('manual', 'voluntary'):
                out.append(self.excluded(now, item))
                continue
            act = self.best(self.acts, item, lambda a: not a.get('category'))
            if act is not None:
                out.append(self.pair(now, act, item))
            elif item['action'] == 'notify':
                # Notices only meet G11's own (many are good news or not about earning): one
                # waits for G11's notice, and unmatched it is dropped, never live_only.
                item['notice'] = True
                self.lives.append(item)
            else:
                # G11's steps that deferred to live's own command in flight (its pending
                # marker) say nothing about what G11 would have done: the step before them does.
                prior = next(
                    (
                        e
                        for e in reversed(self.ring)
                        if e['at'] <= item['at'] and not e.get('deferred')
                    ),
                    None,
                )
                ahead = self.ahead(now, prior, item)
                if ahead:
                    out.append(ahead)
                    continue
                if prior is not None and self.prev is not None and prior['at'] == self.prev[0]:
                    text = self.inputs_text(self.prev[1])
                else:
                    text = self.inputs_text(args)
                item.update(
                    g11=prior or self.brief(now, decision, args),
                    unseen=unseen(prior, item['action']),
                    inputs=text,
                )
                self.lives.append(item)
        if decision.get('action') in gsp.ACTING:
            out += self.would_act(now, decision)
        state = (args.get('health') or {}).get('state')
        if state in QUIET:
            self.healthy_since = self.healthy_since if finite(self.healthy_since) else now
        else:
            self.healthy_since = None
        out += self.expire(now)
        brief = self.brief(now, decision, args)
        self.ring.append(brief)
        if not brief['deferred']:
            self.prev = (now, args)
        return out

    @staticmethod
    def brief(now, decision, args):
        """A step in the ring: what G11 decided and saw."""
        local = dig(args, 'obs', 'local') or {}
        selection = local.get('models') or []
        warm = local.get('warm') or []
        return {
            'at': now,
            'action': decision.get('action'),
            'reasons': [r for r in decision.get('reasons') or [] if isinstance(r, str)][
                :REASONS_KEPT
            ],
            'health': decision.get('health'),
            'link': decision.get('link'),
            'phase': decision.get('phase'),
            'warm': bool(selection) and all(m in warm for m in selection) if local else None,
            'running': local.get('running') if local else None,
            'deferred': (decision.get('reasons') or [None])[0] == 'desire.defer',
            'next': decision.get('next') if decision.get('next') in CLASS else None,
            'deadline': number(decision.get('deadline')),
        }

    def inputs_text(self, args):
        """The plan's arguments as kept on a row, or None when longer than INPUTS_MAX (counted
        in view()'s rows.inputsDropped, review N12). Caller holds self.lock."""
        text = json.dumps(args, separators=(',', ':'), sort_keys=True)
        if len(text) <= INPUTS_MAX:
            return text
        self.inputs_dropped += 1
        return None

    @staticmethod
    def gap(x, other):
        """Seconds between two open items: a would-act spans its first step to the latest one
        that decided it again (lastAt), since G11 keeps deciding a lasting problem."""
        lo, hi = x['at'], max(x['at'], x.get('lastAt') or x['at'])
        t, u = other['at'], max(other['at'], other.get('lastAt') or other['at'])
        return max(0.0, lo - u, t - hi)

    @classmethod
    def best(cls, items, other, usable):
        """The open item of the same class and target as `other` closest in time to it within
        MATCH_SECONDS, or None."""
        near = [
            x
            for x in items
            if usable(x) and cls.gap(x, other) <= MATCH_SECONDS and same_action(x, other)
        ]
        return min(near, key=lambda x: cls.gap(x, other)) if near else None

    @classmethod
    def different(cls, items, other, usable):
        """The open item of another action (class or target) closest in time to `other` within
        MATCH_SECONDS, never a notice, or None: what `other` pairs with once it met no action
        of its own."""
        if CLASS[other['action']] == 'notify':
            return None
        near = [
            x
            for x in items
            if usable(x)
            and CLASS[x['action']] != 'notify'
            and not same_action(x, other)
            and cls.gap(x, other) <= MATCH_SECONDS
        ]
        return min(near, key=lambda x: cls.gap(x, other)) if near else None

    def ahead(self, now, prior, item):
        """Live took the repair G11 was waiting to take at its own deadline (review S4): G11's
        step before it waited (an in-between state, a cause maturing, the verdict, the budget)
        and the plan's `next` at that deadline is this action's class. Agree within
        AGREE_SECONDS of the deadline, else timing with delta_s = live_at - deadline (negative:
        live was earlier); a 'live' row carries it. None otherwise (caller holds self.lock)."""
        if not isinstance(prior, dict) or prior.get('action') not in ('wait', 'none'):
            return None
        would, deadline = prior.get('next'), prior.get('deadline')
        if would not in CLASS or not finite(deadline):
            return None
        if CLASS[would] != CLASS[item['action']] or CLASS[would] == 'notify':
            return None
        delta = item['at'] - deadline
        if not -MATCH_SECONDS <= delta <= AGREE_SECONDS:
            return None
        category = 'agree' if abs(delta) <= AGREE_SECONDS else 'timing'
        if self.room(now):
            self.queue(
                new_row(
                    'live',
                    item['at'],
                    last_at=now,
                    health=prior.get('health'),
                    link=prior.get('link'),
                    phase=prior.get('phase'),
                    deadline=deadline,
                    action=would,
                    target=item.get('target'),
                    reasons=json.dumps(prior.get('reasons') or [], separators=(',', ':')),
                    live_action=item['action'],
                    live_who=item.get('who'),
                    live_at=item['at'],
                    category=category,
                    delta_s=round(delta, 1),
                    evidence=dumps({'subtype': 'deadline'}),
                )
            )
        return category

    def would_act(self, now, decision):
        """G11 would act: a repeat, or the same act decided again once its verify window ended
        while the problem lasts (review S2), extends its open would-act (one row counting
        repeats); a new one looks for a live action that came first, else waits for one."""
        item = {
            'at': now,
            'action': decision['action'],
            'target': target_key(decision.get('target')),
            'cause': decision.get('cause'),
            'first': (decision.get('reasons') or [None])[0],
            'logOnly': bool(decision.get('logOnly')),
        }
        open_act = next(
            (
                a
                for a in reversed(self.acts)
                if not a.get('category')
                and a['action'] == item['action']
                and a.get('target') == item['target']
            ),
            None,
        )
        if open_act is not None:
            open_act['lastAt'] = now
            open_act['repeats'] = open_act.get('repeats', 1) + 1
            if open_act.get('row') is None and self.row is not None:
                open_act['row'] = self.row
            return []
        if decision.get('repeat'):
            return []  # a repeat of an act already decided: nothing new to compare
        item.update(lastAt=now, repeats=1, row=self.row, rowid=None)
        live = self.best(self.lives, item, lambda x: True)
        self.acts.append(item)
        self.acts = self.acts[-OPEN_KEPT:]
        if live is not None:
            self.lives.remove(live)
            return [self.pair(now, item, live)]
        return []

    def pair(self, now, act, live):
        """A would-act and a live action within MATCH_SECONDS: agree (same class and target
        within AGREE_SECONDS), timing (same, further apart) or different."""
        delta = live['at'] - act['at']
        if same_action(act, live):
            category = 'agree' if abs(delta) <= AGREE_SECONDS else 'timing'
        else:
            category = 'different'
        act['category'] = category
        self.settle(
            act,
            category,
            live_action=live['action'],
            live_who=live.get('who'),
            live_at=live['at'],
            delta_s=round(delta, 1),
        )
        return category

    def settle(self, act, category, **fields):
        """Write a decided comparison onto its would-act's row and close it."""
        row = act.get('row')
        if row is None and act.get('rowid') is not None:
            row = new_row('decision', act['at'])
            row['id'] = act['rowid']
            row['partial'] = True  # only the comparison is written (the row exists)
        if row is not None:
            row.update(category=category, **fields)
            if act.get('subtype') and row.get('partial'):
                row['subtype'] = act['subtype']  # merged into the stored evidence (flush)
            elif act.get('subtype'):
                row['evidence'] = dumps(
                    dict(json.loads(row.get('evidence') or '{}'), subtype=act['subtype'])
                )
            self.queue(row)
        if act in self.acts:
            self.acts.remove(act)

    def excluded(self, now, item):
        """Your own commands and the manager's voluntary moves: never G11's to compare."""
        if self.room(now):
            self.queue(
                new_row(
                    'live',
                    item['at'],
                    last_at=now,
                    live_action=item['action'],
                    live_who=item['who'],
                    live_at=item['at'],
                    target=item['target'],
                    category='excluded',
                )
            )
        return 'excluded'

    def expire(self, now):
        """Would-acts live didn't match within MATCH_SECONDS of G11's last decision of them, or
        before the Mac recovered by itself: different when live did something else in that
        time, else shadow_only; live actions G11 didn't match in that time: different when G11
        would have done something else, else live_only (a notice is dropped)."""
        out = []
        recovered = finite(self.healthy_since) and now - self.healthy_since >= RECOVERED_SECONDS
        for act in list(self.acts):
            if act.get('category'):
                self.acts.remove(act)
                continue
            if now - max(act['at'], act.get('lastAt') or act['at']) > MATCH_SECONDS:
                # G11 stopped deciding it half an hour ago: while a problem lasts it stays
                # one open would-act, and live acting meanwhile meets it (review S2, S3).
                why = 'log_only' if act.get('logOnly') else 'no_live'
            elif recovered and act['at'] < self.healthy_since:
                why = 'self_resolved'
            else:
                continue
            live = self.different(self.lives, act, lambda x: not x.get('notice'))
            if live is not None:
                self.lives.remove(live)
                out.append(self.pair(now, act, live))
                continue
            act['subtype'] = why
            act['category'] = 'shadow_only'
            self.settle(act, 'shadow_only')
            out.append('shadow_only')
        for item in list(self.lives):
            if now - item['at'] <= MATCH_SECONDS:
                continue
            self.lives.remove(item)
            if item.get('notice'):
                continue  # live's notice met none of G11's: nothing to compare
            act = self.different(self.acts, item, lambda a: not a.get('category'))
            if act is not None:
                out.append(self.pair(now, act, item))
                continue
            g11 = item.get('g11') or {}
            why = 'unseen' if item.get('unseen') else subtype(g11)
            if self.room(now):
                self.queue(
                    new_row(
                        'live',
                        item['at'],
                        last_at=now,
                        health=g11.get('health'),
                        link=g11.get('link'),
                        phase=g11.get('phase'),
                        action=g11.get('action'),
                        target=item.get('target'),
                        reasons=json.dumps(g11.get('reasons') or [], separators=(',', ':')),
                        live_action=item['action'],
                        live_who=item.get('who'),
                        live_at=item['at'],
                        category='live_only',
                        inputs=item.get('inputs'),
                        evidence=dumps({'subtype': why}),
                    )
                )
            out.append('live_only')
        return out

    # -- writing ----------------------------------------------------------------------------------

    def new_hour(self, start):
        return {
            'start': start,
            'steps': 0,
            'wall': [],
            'cpu': [],
            'max': 0.0,
            'errors': 0,
            'slow': 0,
            'wallSlow': 0,
            'skips': 0,
            'busy': 0,
            'gray': 0.0,
        }

    def heartbeat(self, now, partial=False):
        """The hour's heartbeat row (caller holds self.lock): steps, timing, errors, coverage and
        gray minutes (manager.loaded() true while the verdict says the Mac isn't paid)."""
        hour = self.hour
        start = hour['start'] if finite(hour['start']) else now
        span = max(now - start, STEP_SECONDS)
        evidence = {
            'steps': hour['steps'],
            'p50Ms': rounded(percentile(hour['wall'], 0.5), 2),
            'p99Ms': rounded(percentile(hour['wall'], 0.99), 2),
            'maxMs': rounded(hour['max'], 2),
            'cpuP50Ms': rounded(percentile(hour['cpu'], 0.5), 2),
            'cpuP99Ms': rounded(percentile(hour['cpu'], 0.99), 2),
            'errors': hour['errors'],
            'slowSteps': hour['slow'],
            'wallSlowSteps': hour['wallSlow'],
            'skips': hour['skips'],
            'busyReads': hour['busy'],
            'coverage': rounded(min(1.0, hour['steps'] * STEP_SECONDS / span), 3),
            'grayMinutes': rounded(hour['gray'], 1),
            'rows': self.written,
            'dropped': self.dropped,
            'open': len(self.acts) + len(self.lives),
            'autoOff': (self.auto_off or {}).get('reason'),
            'partial': partial or None,
        }
        self.queue(new_row('heartbeat', start, last_at=now, evidence=dumps(evidence)))
        self.hour = self.new_hour(now)
        self.heartbeat_at = now

    def error_row(self, now, error, where):
        """At most one error row per ERROR_ROW_SECONDS: the error's type and where, no text."""
        if finite(self.error_row_at) and 0 <= now - self.error_row_at < ERROR_ROW_SECONDS:
            return
        self.error_row_at = now
        e = {'type': type(error).__name__[:60] if error else None, 'where': where}
        if self.auto_off:
            e['autoOff'] = self.auto_off['reason']
        self.queue(new_row('error', now, evidence=dumps(e)))

    @entry
    def maybe_flush(self, now):
        """The hourly heartbeat (with the open decision row and a trim), else the batch once it
        is FLUSH_SECONDS old or FLUSH_ROWS long. Never a write per step."""
        with self.lock:
            due = finite(self.heartbeat_at) and now - self.heartbeat_at >= HEARTBEAT_SECONDS
            if due:
                self.heartbeat(now)
                if self.row is not None:
                    self.queue(self.row)
            waited = self.last_flush_at if finite(self.last_flush_at) else self.started_at
            write = due or (
                self.pending
                and (
                    len(self.pending) >= FLUSH_ROWS
                    or not finite(waited)
                    or now - waited >= FLUSH_SECONDS
                )
            )
            failed = self.flush_failed_at
            if write and finite(failed) and 0 <= now - failed < FLUSH_RETRY_SECONDS:
                write = False  # a failed flush waits before its next try (review N4)
        if write:
            self.flush(now)

    @entry
    def flush(self, now=None, final=False):
        """Write the batched rows and G11's memory in one short transaction under the history
        lock (as guardian_budget's decision log writes). True when written."""
        now = self.clock() if now is None else now
        with held(self.flush_lock, FINAL_FLUSH_SECONDS if final else -1) as got:
            if not got:  # Quit's flush while the loop's own is stuck: Quit goes on (review N3)
                with self.lock:
                    self.source_errors['flush_busy'] += 1
                return False
            with self.lock:
                if final and self.hour['steps']:
                    self.heartbeat(now, partial=True)
                    if self.row is not None:
                        self.queue(self.row)
                rows = [(r, r['v'], r['id'], {c: r[c] for c in COLUMNS}) for r in self.pending]
                state = self.saved_state()
                acts = [a.get('row') for a in self.acts][-OPEN_KEPT:]
                trim = final or not finite(self.trimmed_at) or now - self.trimmed_at >= 3600
            started = time.perf_counter()
            if not self.h.lock.acquire(timeout=FLUSH_LOCK_SECONDS):
                with self.lock:
                    self.source_errors['flush_busy'] += 1
                return False
            ids = []  # one per statement that ran: a failure part-way never inserts a row twice
            failed = False
            try:
                db = self.h.db
                for row, _, rowid, values in rows:
                    if rowid is None:
                        cursor = db.execute(
                            'INSERT INTO guardian_shadow(%s) VALUES(%s)'
                            % (','.join(COLUMNS), ','.join('?' for _ in COLUMNS)),
                            [values[c] for c in COLUMNS],
                        )
                        ids.append(cursor.lastrowid)
                    elif row.get('partial'):
                        evidence = None
                        if row.get('subtype'):  # review N6: the row's evidence, plus it
                            found = db.execute(
                                'SELECT evidence FROM guardian_shadow WHERE id=?', (rowid,)
                            ).fetchone()
                            try:
                                old = json.loads(found[0]) if found and found[0] else {}
                            except ValueError:
                                old = {}
                            old = old if isinstance(old, dict) else {}
                            evidence = dumps(dict(old, subtype=row['subtype']))
                        db.execute(
                            'UPDATE guardian_shadow SET category=?,live_action=?,live_who=?,'
                            'live_at=?,delta_s=?,evidence=COALESCE(?,evidence) WHERE id=?',
                            (
                                values['category'],
                                values['live_action'],
                                values['live_who'],
                                values['live_at'],
                                values['delta_s'],
                                evidence,
                                rowid,
                            ),
                        )
                        ids.append(rowid)
                    else:
                        db.execute(
                            'UPDATE guardian_shadow SET %s WHERE id=?'
                            % ','.join('%s=?' % c for c in COLUMNS),
                            [values[c] for c in COLUMNS] + [rowid],
                        )
                        ids.append(rowid)
                by_row = {id(row): rowid for (row, _, _, _), rowid in zip(rows, ids)}
                for descriptor, row in zip(state['acts'], acts):
                    if row is not None and id(row) in by_row:
                        descriptor['rowid'] = by_row[id(row)]
                db.execute(
                    'INSERT OR REPLACE INTO cache VALUES(?,?,?)', (KEY, now, dumps(state))
                )
                if trim:
                    cutoff = now - KEEP_SECONDS
                    db.execute(
                        'DELETE FROM guardian_shadow WHERE at<? AND last_at<?', (cutoff, cutoff)
                    )
                    db.execute(
                        'DELETE FROM guardian_shadow WHERE id<=(SELECT MAX(id) FROM '
                        'guardian_shadow)-?',
                        (MAX_ROWS,),
                    )
                db.commit()
            except sqlite3.Error:
                # No rollback: the connection is shared, and other writers' rows wait in its
                # open transaction. What ran is kept (the next commit writes it) and not redone.
                failed = True
                log.exception('G11 could not save its log')
            finally:
                self.h.lock.release()
            ms = 1000 * (time.perf_counter() - started)
            with self.lock:
                for (row, version, _, _), rowid in zip(rows, ids):
                    row['id'] = rowid
                    if row['v'] == version and not failed:  # unchanged since: written as it is
                        row['queued'] = False
                for act in self.acts:
                    if act.get('row') is not None and act['row'].get('id') is not None:
                        act['rowid'] = act['row']['id']
                self.pending = [r for r in self.pending if r['queued']]
                self.written += sum(1 for (_, _, rowid, _), _ in zip(rows, ids) if rowid is None)
                if failed:
                    self.source_errors['flush'] += 1
                    self.flush_failed_at = now
                    return False
                self.flush_failed_at = None
                self.last_flush_at, self.last_flush_ms = now, round(ms, 2)
                self.max_flush_ms = max(self.max_flush_ms, ms)
                if trim:
                    self.trimmed_at = now
                self.counts_cache = self.report_cache = (None, None)
            return True

    # -- the thread -------------------------------------------------------------------------------

    @entry
    def loop(self, stop_event, first_delay=FIRST_DELAY_SECONDS):
        """The collector thread (design §8): a step every STEP_SECONDS until `stop_event`; a slow
        step (G11's own time) skips the next SKIP_AFTER_SLOW; too many slow steps or exceptions
        turn G11 off until relaunch. Every exception stays inside. Its own read-only reader is
        opened here, used by this thread's steps only, and closed when the loop ends."""
        try:
            self.open_reader()
        except Exception:  # never the end of the thread: the shared lock's reads instead
            log.debug('G11 could not set up its own reader', exc_info=True)
        try:
            self.run_steps(stop_event, first_delay)
        finally:
            self.close_reader()

    def run_steps(self, stop_event, delay):
        """loop()'s steps, on its thread with its reader open."""
        while not stop_event.wait(delay):
            delay = STEP_SECONDS
            try:
                if self.auto_off is not None:
                    break
                now = self.clock()
                if not self.switched_on():
                    self.paused = True
                    if self.pending:
                        self.flush(now)
                    continue
                self.paused = False
                if self.skip > 0:
                    with self.lock:
                        self.skip -= 1
                        self.skips += 1
                        self.hour['skips'] += 1
                    continue
                result = self.step(now)
                # G11's CPU time, or a hang: a wait for the database or another thread's history
                # lock (G11-LIVE-DBBUSY.md §5), or the Mac descheduling it, is not G11 being slow.
                if result is not None and slow_step(result):
                    self.slow(now)
                self.maybe_flush(now)
            except Exception as error:
                try:
                    self.contain(error, 'loop')
                except Exception:  # review N5: never the end of the thread
                    log.debug('G11 could not count an error', exc_info=True)
        try:
            self.flush()
        except Exception:
            log.exception('G11 could not save its log at the end')

    def slow(self, now):
        with self.lock:
            self.slow_steps += 1
            self.hour['slow'] += 1
            self.slow_times.append(now)
            self.skip = SKIP_AFTER_SLOW
            if within(self.slow_times, now, TRIP_WINDOW_SECONDS) >= SLOW_TRIP:
                self.trip(now, 'slow_steps')

    def contain(self, error, where):
        """An exception in G11's thread: counted, logged at most every 10 minutes, one error row
        at most every 10 minutes; ERROR_TRIP of them in 10 minutes turn G11 off."""
        now = self.clock()
        with self.lock:
            self.errors += 1
            self.hour['errors'] += 1
            self.error_times.append(now)
            quiet = finite(self.logged_at) and 0 <= now - self.logged_at < ERROR_ROW_SECONDS
            if not quiet:
                self.logged_at = now
            if within(self.error_times, now, TRIP_WINDOW_SECONDS) >= ERROR_TRIP:
                self.trip(now, 'exceptions')
            self.error_row(now, error, where)
        if not quiet:
            log.error(
                'Reliability check (G11, log only) step failed; it carries on', exc_info=error
            )
        if self.auto_off:
            try:
                self.flush(now)
            except Exception:
                log.debug('G11 could not save its log after turning off', exc_info=True)

    def trip(self, now, reason):
        """Off until relaunch (caller holds self.lock)."""
        if self.auto_off is None:
            self.auto_off = {'reason': reason, 'at': now}
            self.error_row_at = None  # this error row always goes out
            self.error_row(now, None, 'trip')
            log.warning(
                'Reliability check (G11, log only) paused until BloomGauge restarts: %s', reason
            )

    # -- views ------------------------------------------------------------------------------------

    def counts(self, now):
        """{'24h': {category: n}, '7d': {...}} from the log (cached for a minute)."""
        at, value = self.counts_cache
        if finite(at) and 0 <= now - at < 60:
            return value
        out = {}
        for name, seconds in (('24h', 86400), ('7d', 7 * 86400)):
            rows = self.read_db(
                'SELECT category,count(*) FROM guardian_shadow WHERE at>=? AND category IS NOT '
                'NULL GROUP BY category',
                (now - seconds,),
                FLUSH_LOCK_SECONDS,
            )
            out[name] = {c: 0 for c in CATEGORIES}
            for category, n in rows or []:
                if category in out[name]:
                    out[name][category] += n
        with self.lock:
            for row in self.pending:
                if row['id'] is None and row.get('category') in CATEGORIES:
                    for name, seconds in (('24h', 86400), ('7d', 7 * 86400)):
                        if now - row['at'] < seconds:
                            out[name][row['category']] += 1
        self.counts_cache = (now, out)
        return out

    def recent(self):
        """The last 20 rows other than agree, newest first (the log and the batch)."""
        rows = self.read_db(
            "SELECT at,last_at,kind,health,link,phase,action,target,reasons,live_action,"
            "live_who,live_at,category,delta_s,evidence FROM guardian_shadow WHERE category IS "
            "NOT NULL AND category!='agree' ORDER BY id DESC LIMIT 20",
            (),
            FLUSH_LOCK_SECONDS,
        )
        names = (
            'at', 'lastAt', 'kind', 'health', 'link', 'phase', 'action', 'target', 'reasons',
            'liveAction', 'liveWho', 'liveAt', 'category', 'deltaS', 'evidence',
        )  # fmt: skip
        out = [dict(zip(names, tuple(r))) for r in rows or []]
        with self.lock:
            batch = [
                {
                    'at': r['at'],
                    'lastAt': r['last_at'],
                    'kind': r['kind'],
                    'health': r['health'],
                    'link': r['link'],
                    'phase': r['phase'],
                    'action': r['action'],
                    'target': r['target'],
                    'reasons': r['reasons'],
                    'liveAction': r['live_action'],
                    'liveWho': r['live_who'],
                    'liveAt': r['live_at'],
                    'category': r['category'],
                    'deltaS': r['delta_s'],
                    'evidence': r['evidence'],
                }
                for r in self.pending
                if r['id'] is None and r.get('category') not in (None, 'agree')
            ]
        out = (batch[::-1] + out)[:20]
        for row in out:
            for name in ('reasons', 'evidence'):
                try:
                    row[name] = json.loads(row[name]) if row[name] else None
                except (TypeError, ValueError):
                    row[name] = None
        return out

    def timing(self):
        """Step timing since launch (caller holds self.lock)."""
        coverage = None
        if self.buckets and finite(self.started_at) and self.last:
            span = min(24 * 3600, self.last['at'] - self.started_at + STEP_SECONDS)
            coverage = rounded(min(1.0, sum(self.buckets.values()) * STEP_SECONDS / span), 3)
        return {
            'count': self.steps,
            'p50Ms': rounded(percentile(self.wall, 0.5), 2),
            'p99Ms': rounded(percentile(self.wall, 0.99), 2),
            'maxMs': rounded(self.max_ms, 2),
            'cpuP50Ms': rounded(percentile(self.cpu, 0.5), 2),
            'cpuP99Ms': rounded(percentile(self.cpu, 0.99), 2),
            'cpuMaxMs': rounded(self.max_cpu_ms, 2),
            'errors': self.errors,
            'slowSteps': self.slow_steps,
            'slowSkips': self.skips,
            'wallSlowSteps': self.wall_slow,
            'lastMs': self.last['ms'] if self.last else None,
            'lastAt': self.last['at'] if self.last else None,
            'coverage24h': coverage,
            'readingErrors': dict(self.source_errors),
            # Reads that found the database or the history lock busy: not slow steps.
            'reader': 'own' if self.reader is not None else 'shared',
            'busyReads': self.busy_reads,
            'busySteps': self.busy_steps,
            'skippedReads': self.skipped_reads,
            'lockWaitP99Ms': rounded(percentile(self.waits, 0.99), 2),
            'lockWaitMaxMs': rounded(self.max_wait_ms, 2),
        }

    @entry
    def view(self, now=None):
        """/api/guardian/shadow (design §7; BK Main's timing conditions, Sep 29)."""
        now = self.clock() if now is None else now
        counts, recent = self.counts(now), self.recent()
        on, env, paused_by_file = self.switched_on(), env_allows(), off_file(self.data_dir)
        with self.lock:
            last = self.last or {}
            decision = last.get('decision') or {}
            desired = last.get('desired') or {}
            track = {}
            for key, entry in sorted((self.record or {}).items()):
                cause, _, action = key.partition('|')
                track[key] = {
                    'n': entry.get('n'),
                    'fixed': entry.get('fixed'),
                    'p': gsp.estimate(self.record, cause, action),
                }
            return {
                'enabled': on,
                'version': gsp.PLAN_VERSION,
                'since': self.started_at,
                'switches': {
                    'release': SHADOW_RELEASE_ENABLED,
                    'env': env,
                    'offFile': paused_by_file,
                },
                'paused': self.paused,
                'autoOff': {
                    'on': self.auto_off is not None,
                    'reason': (self.auto_off or {}).get('reason'),
                    'at': (self.auto_off or {}).get('at'),
                },
                'tick': self.timing(),
                'rows': {
                    'written': self.written,
                    'dropped': self.dropped,
                    'inputsDropped': self.inputs_dropped,
                    'pending': len(self.pending),
                    'lastFlushAt': self.last_flush_at,
                    'lastFlushMs': self.last_flush_ms,
                    'maxFlushMs': rounded(self.max_flush_ms, 2),
                },
                'now': {
                    'at': last.get('at'),
                    'desired': {
                        k: desired.get(k)
                        for k in ('run', 'scope', 'owner', 'keepWarm', 'hold', 'resting', 'defer')
                    }
                    | {'selection': target_key(desired.get('selection'))},
                    'health': decision.get('health'),
                    'link': decision.get('link'),
                    'phase': decision.get('phase'),
                    'deadline': decision.get('deadline'),
                    'decision': {
                        'action': decision.get('action'),
                        'target': target_key(decision.get('target')),
                        'cause': decision.get('cause'),
                        'reasons': (decision.get('reasons') or [])[:REASONS_KEPT],
                        'repeat': decision.get('repeat'),
                        'logOnly': decision.get('logOnly'),
                    }
                    if decision
                    else None,
                },
                'open': [
                    {
                        'at': a['at'],
                        'action': a['action'],
                        'target': a.get('target'),
                        'cause': a.get('cause'),
                        'reason': a.get('first'),
                        'repeats': a.get('repeats', 1),
                    }
                    for a in self.acts
                    if not a.get('category')
                ],
                'waitingLive': [
                    {k: x.get(k) for k in ('at', 'action', 'target', 'who')} for x in self.lives
                ],
                'counts': counts,
                'recent': recent,
                'trackRecord': track,
            }

    @entry
    def report_field(self, now=None):
        """The problem report's `guardianShadow` (Andrew, Sep 29): codes and counts over the
        last REPORT_DAYS days, bounded and enum-coded (valid_report); None when it can't be
        built. Only a report the user already sends carries it (support_reports)."""
        now = self.clock() if now is None else now
        at, value = self.report_cache
        if finite(at) and 0 <= now - at < REPORT_SECONDS and value is not None:
            return dict(value, on=self.switched_on(), autoOff=self.auto_off is not None)
        since = now - REPORT_DAYS * 86400
        rows = self.read_db(
            'SELECT category,count(*) FROM guardian_shadow WHERE at>=? AND category IS NOT NULL '
            'GROUP BY category',
            (since,),
            FLUSH_LOCK_SECONDS,
        )
        firsts = self.read_db(
            'SELECT reasons FROM guardian_shadow WHERE at>=? AND category IN (%s) '
            'ORDER BY id DESC LIMIT 2000' % ','.join('?' for _ in DISAGREE),
            (since, *DISAGREE),
            FLUSH_LOCK_SECONDS,
        )
        beats = self.read_db(
            "SELECT at,evidence FROM guardian_shadow WHERE kind='heartbeat' AND at>=? "
            'ORDER BY id DESC LIMIT 2000',
            (since,),
            FLUSH_LOCK_SECONDS,
        )
        if rows is None or firsts is None or beats is None:
            return None
        counts = dict.fromkeys(REPORT_CATEGORY.values(), 0)
        for category, n in rows:
            if category in REPORT_CATEGORY:
                counts[REPORT_CATEGORY[category]] += int(n)
        top = collections.Counter()
        for (reasons,) in firsts:
            try:
                codes = json.loads(reasons or '[]')
            except ValueError:
                codes = []
            first = codes[0] if isinstance(codes, list) and codes else None
            top[first if first in REPORT_CODES else 'other'] += 1
        steps, days, worst, worst_cpu = 0, set(), [], []
        for at_, evidence in beats:
            try:
                e = json.loads(evidence or '{}')
            except ValueError:
                continue
            if isinstance(e, dict):
                steps += e.get('steps') if type(e.get('steps')) is int else 0
                if finite(e.get('p99Ms')):
                    worst.append(e['p99Ms'])
                if finite(e.get('cpuP99Ms')):
                    worst_cpu.append(e['cpuP99Ms'])
            if finite(at_):
                days.add(time.strftime('%Y-%m-%d', time.localtime(at_)))
        on = self.switched_on()
        with self.lock:
            steps += self.hour['steps']
            if self.hour['steps']:
                days.add(time.strftime('%Y-%m-%d', time.localtime(now)))
            current = percentile(self.wall, 0.99)
            if finite(current):
                worst.append(current)
            current_cpu = percentile(self.cpu, 0.99)
            if finite(current_cpu):
                worst_cpu.append(current_cpu)
            auto_off = self.auto_off is not None
        value = {
            'v': REPORT_VERSION,
            'on': on,
            'days': min(REPORT_DAYS, len(days)),
            'steps': min(REPORT_COUNT_MAX, steps),
            **{k: min(REPORT_COUNT_MAX, n) for k, n in counts.items()},
            'top': [
                [code, min(REPORT_COUNT_MAX, n)]
                for code, n in sorted(top.items(), key=lambda kv: (-kv[1], kv[0]))[:REPORT_TOP]
            ],
            'p99ms': int(min(REPORT_MS_MAX, math.ceil(max(worst)))) if worst else 0,
            'autoOff': auto_off,
        }
        if worst_cpu:
            value['cpuP99ms'] = int(min(REPORT_MS_MAX, math.ceil(max(0, max(worst_cpu)))))
        value = valid_report(value)
        self.report_cache = (now, value)
        return value


def data_folder(collector):
    """The data folder (history.sqlite3's), or None for an in-memory history."""
    folder = getattr(collector, 'data_dir', None)
    if folder:
        return pathlib.Path(folder)
    history = collector.history
    with history.lock:
        rows = history.db.execute('PRAGMA database_list').fetchall()
    path = next((r[2] for r in rows if r[1] == 'main'), '')
    return pathlib.Path(path).parent if path else None


@entry
def attach(collector, *, verdict_source=None, clock=time.time):
    """The collector's ShadowLoop, or None: this build doesn't run G11 (SHADOW_RELEASE_ENABLED,
    BLOOM_GUARDIAN_SHADOW=0) or it can't be set up. Never raises. The off-file is checked every
    step, not here, so removing it resumes G11 without a relaunch."""
    try:
        if not (build_allows() and env_allows()):
            log.debug('G11 shadow loop: not in this build')
            return None
        return ShadowLoop(collector, verdict_source, clock, data_folder(collector))
    except Exception:
        log.exception('G11 shadow loop unavailable')
        return None
