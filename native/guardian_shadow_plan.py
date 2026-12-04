"""Guardian G11 (WP1): the pure plan core of the shadow reconcile loop.

Why (work/reliability-research-2026-09-29/G11-SHADOW-LOOP-DESIGN.md, approved Sep 29). The rules
that keep a Mac earning today are spread over the manager's tick, watchdog and restores, Keep
this Mac earning (G1), the stall ladder, Keep my model loaded (G2) and the optimizer's drained
restart, each with limits of its own. G11 tests whether one level-triggered loop (observe,
assess, desire, plan, verify) keeps a Mac earning at least as well with as many restarts or
fewer. In this release it only logs what it would have done next to what the live code did
(guardian_shadow.py, WP2). Takeover is decided in mid-October from that evidence.

This module is the loop's core, and it is pure: no I/O, no clock (`now` is an input), no
randomness (the install's outage jitter is an input), no threads, and only the standard library's
copy, json and math, so it cannot send a command. Every input and output is a JSON-able dict, so a
logged row replays exactly: plan(**row_inputs) == row_decision (replay()).

The steps, in step()'s order (each is public, for WP2's rows and WP3's harness):
  desire(inputs)        the desired-state record (§2): may Darkbloom run, who owns the model, what
                        should be warm, what G11 may do. Recomputed every step, never saved.
  observe(inputs)       the readings cleaned to the contract's fields; a stale group is None,
                        meaning unknown, never "bad" (§3). Unknown inputs block every action.
  assess(desired, obs, now)   health (§3). Only G3's verdict says "earning"; the local chain names
                        the cause and starts the deadline clocks, and never declares health.
  phases(desired, obs, health, mem, now)   the in-between state in force, with an absolute
                        deadline (§4); the first-seen clocks live in mem.
  expire(health, phase, obs)   a drain past its deadline counts as a closed admission (§4).
  absorb(mem, live, cause, obs, now)   live actions become the rungs taken, each with a
                        probation judged from what follows (§6, the shadow counterfactual rule).
  track_record(attempts, now)   P(fix | cause, action): priors plus 30 days of outcomes (§5).
  plan(desired, obs, health, phase, mem, limits, record, now) -> (decision, mem')   (§6)

THE SHADOW COUNTERFACTUAL (§6, Sep 30). G11 never acts, so a would-act (restart, reload,
purge_reload, probe, start, bootstrap) is a hypothetical attempt: act() takes its rung in G11's
own episode and keeps it in mem['shadow'], G11's own would-acts of the last day, which
shadow_limits() charges to G11's own copy of the restart budget (live's caps are an input, never
changed). It repeats for its verify window; then hypothetical() judges it from live's state: the
problem still there is 'not_fixed' (attempted, didn't help: the ladder's next rung or a notice,
as after a real attempt), gone is 'fixed', and asleep, paused, an outage, an update, another
cause or live acting otherwise is 'unknown'. A live repair of the same class and target inside
the window carries it out (absorb(): G11's cause, live's real outcome and budget). A
hypothetical outcome is never a track-record attempt. One restart per episode, whatever its
cause (BK Main, Sep 30), then a notice.

INPUT CONTRACT. WP2 fills one JSON-able dict every step from the running app, WP3 from the fake
Mac; EXAMPLE_INPUTS below is complete. Times are epoch seconds. A selection is a sorted list of
model ids (a model id, or a '@combo:[...]' pair key, is accepted too). A field that is missing or
of the wrong type is unknown. Fields outside the contract are dropped (clean()), so rows stay
small and private: model names, times, codes and small numbers, never an id, key, token or path.
  now          the step's time (the runtime reads the clock; this module never does)
  scope        G1: Optimizer.guardian.current (guardian_modes.decide() with its 'at'): at, scope
               (SCOPES), owner, selection, enabled, repairs, autopilot, stuck, schedule {until}
               (present while Darkbloom's availability schedule has it off)
  controller   Optimizer.state and ManagerControl, copied under o.lock: mode; pending {kind, at}
               (state['pending']: a command in flight); requestedModel (a queued pick);
               watchManual (Optimizer._tick's 10 minutes after a manual pick); keepLoadedRestart
               (KeepLoaded's restart in flight); observedSince (observed_since: launch or wake);
               tickGap (seconds since the last control tick); lastCommand {at, target, heldAt,
               restarted, gaveUp} (last_command: BloomGauge's own last start; heldAt is when a
               start it owes last had to wait, ManagerControl.owe, which keeps it owed; WP3's
               actuator records G11's own the same way); drain {since, closedAt, owner}
               (ManagerControl.drain, or manager.drain_owner on a copy); unloadedSince and
               bootstrapAt (ManagerControl); disabled (launchctl, as
               guardian_modes._latest['disabled']; None when unknown); plist (the launch agent's
               plist exists)
    .manager   demand mode, what the manager would hold now (BK Main, Sep 29): hold {model,
               source} (ManagerControl.home(settings, live, current, now) this step), home {model,
               source, failedAt} (the saved m['home']), lastGood (m['lastGood']['model']),
               excursion {target, endReason} (m['excursion']), pairFallback {pair, solo, retryAt}
               (m['pairFallback']), switchPending (a move the
               manager holds for later: 'retry' (m['retryAt']), 'home_retry' (m['homeRetry']),
               'notice' (m['homeNotice']), 'deferred', 'failed_pin' (home failedAt), 'blocked'
               (admission or blocked()), else None), recovery (m['recovery'] is set)
  verdict      G3: GuardianVerdict.latest(now), the latest result if <= 150 s old (never computed
               for G11): the verdict's at, code, since, minutes, missedEpochs, link, lastBaseAt,
               lastJobAt, demand {present, held}, peers {busy, quietSeconds}, onBattery, reasons,
               model; accountShared (result['ledger']); settlementOffsetSec (result)
  local        daemon-state (Optimizer.raw) as guardian_report.chain_facts reads it, with the pure
               helpers' answers: readAt (when BloomGauge read it), running (state_fresh), seenAt
               (written_at), startedAt, version, connection (trust.status), authorized
               (daemon_authorized), lifecycle and modelSwitch (their outcomes), models
               (advertised_models), warm (warm_models), preloadPending, loadTransition,
               inferenceActive, requestsServed (stats), loadError {model, at, memory} (this
               session's last_model_load_error; memory: refused for memory), mlxActiveGB
               (capacity.gpu_memory_active_gb), autopilot (guardian_modes.autopilot),
               admissionClosed and admissionFailed (provider_reporting), drainedIdle, busy
               (manager.provider_busy), chainLink (guardian_verdict.chain_link), loaded
               (manager.loaded: a gray hint for WP2's heartbeat, never health), loadedSinceError
               (a ready minute of the error's model began after loadError and after this session
               started: manager.loaded_since_error, B21; the error is then stale),
               endpointUsable (no provider_control.endpoint_issue), memoryFits
               (Optimizer.prewarm_reason names no memory shortfall), purgeCovers (the purge credit
               covers the shortfall)
  host         chain_facts' mac: readingsAt, awake, onBattery (power 'battery'), thermal,
               memoryPressure
  network      outage {since, scope} (network_health.outage for the serving model), ended {end,
               scope} (ended_outage), jitter (NetworkHealth.jitter, seconds), runtimeVerified
               (this Mac's /v1/stats row, ReleaseGuard.stats), servingHealth {state, since, end,
               jitter} (serving_health.shadow_input for the serving selection: OpenRouter's
               status, 'ok', 'unhealthy' or 'unknown'; since: the episode's start while
               unhealthy; end: the latest ended episode's end otherwise; the reader's jitter)
  update       self-update signs: versionAt (Guardian.watch_version / RestartBudget.track_version),
               watchdogAt (RestartBudget.watchdog_update), exitedAt (provider-run.json, exit_cause
               'update'); holdKnown and hold {at, until}: the restart budget's own update hold
               (B19's guardian_budget.update_hold, RestartBudget.snapshot()['updateHold']: a
               version change or failed start holds until the watchdog promotes it, at most 30
               min, then 10 min more), None when nothing holds. holdKnown absent: the budget has
               no such hold and the plan keeps its fixed rule for versionAt and watchdogAt.
               check {at, open}: G9's update check of the running version (guardian_release_guard,
               a 'darkbloom' change row still 'checking': installed, not yet settled as passed,
               failed or recovered), at its change time; None when none is open. wave {readAt,
               updateAt, affected}: B30's update-wave reading (stall_recovery.update_hold): the
               version change it judges by (stall_control.darkbloom_change) and whether other Macs
               lost work too (network_health.others_affected on stall_control's fleet reading, or
               live B30 holding its restart for the update now), read at readAt (W2, Oct 1)
  serving      serving_now's reading of the request Darkbloom is working on (BK Guardian, Oct 2),
               taken by the runtime with serving_now.reading() (check()) on the collector's spell
               (ServingNow.latest) and daemon-state, never recomputed here: readAt; hold, the code
               for an automatic repair (serving_now.HOLD_CODE 'busy' while a request in flight
               shows progress, CAP_CODE 'busy-cap' once MAX_REQUEST_SECONDS let it go, else None);
               voluntary, the same for a voluntary move (VOLUNTARY_LONG_SECONDS: only a long
               request holds one); since and basis ('exact' or 'proxy') for the row; probe
               (beta 57), BUSY_STUCK 'stuck' while live's ladder would send its test request
               through the hold (stall_control.stuck_reading), which then holds no probe. None
               or {} without a reading (no collector tracker, an older build): nothing is held
  stall        model, dueJobs (stall_recovery.due_jobs since the quiet began), sessionJobs (this
               session's jobs, less test requests), sessionWarmSeconds, demandPresent (G3's
               demand reading, else the runtime's own of opt_network: the model's last 10
               minutes carried a request), demandPressure (requests per warm provider on the
               model over the last 3 minutes, the stall ladder's restart gate), demandHeld and
               demandGate (W8: stall_recovery.restart_demand in a base_only spell, since the
               verdict's last job: held True/False/None, gate 'fell', 'low' or None), probeReady (the
               last live nudge's kind was 'self-route'), lastProbeAt and jobAfterProbe
               (opt_events 'stall-probe'/'stall-nudge' and the credits after it)
  limits       RestartBudget.snapshot() + guardian_budget.caps(): hourLeft, dayLeft, retryAt,
               quarantine, downPass (a down Mac's one pass an hour past the hourly cap),
               purgeAllowed (sudoers), purgeAt, purgesLeft
  toml         provider.toml, read only on an mtime change: models (enabled_models,
               manager.toml_models), idleChosen (manager.idle_unload_chosen); everyDownloaded
               (read every step): with `enabled_models = []` Darkbloom serves every downloaded
               model, and this is how many, counted as for a command (manager.many_models
               for_commands: the Optimizer's model list <= 10 min old, else what it advertises)
  keepLoaded   G2: on (memory['enabled']), effectiveMinutes (policy['effective']), appliedAt,
               restartAt
  quiet        quiet hours: on, now, endsAt
  history      restartMinutes (median dark minutes of the last 10 BloomGauge restarts: verdict
               darkRuns, cause 'bloomgauge'), loadP90Seconds (the serving model's p90 load time,
               opt_events 'switched' downtime)
  live         live actions since the last step, in G11's vocabulary (LIVE_ACTIONS): [{at,
               action, target, who, kind, cause}] from guardian_decisions allowed=1 (who
               manager.*, guardian.*, stall.*, optimizer.*; kind 'recovery', 'voluntary' or
               'manual'), opt_events 'manager' reloads, budget purges, 'stall-probe'/'stall-nudge'
               probes and notices. WP3's actuator reports G11's own the same way (who
               'shadow.<action>', with the decision's cause).
  attempts     the track record, 30 days: [{cause, action, at, outcome}], outcome 'fixed',
               'not_fixed', 'worse' or 'unknown' (WP2 derives them; `verified` adds G11's own)

OUTPUT CONTRACT. plan() and step() return the decision and mem', G11's own memory (clocks, the
episode, the probation, notices; JSON, kept by WP2 in the cache key guardian-shadow-v1). The
decision (EXAMPLE_DECISION below is complete):
  version    PLAN_VERSION               action    one of ACTIONS
  target     the selection it acts on   reasons   codes, the decisive one first
  health, link, cause, phase            the assessment, the chain link, the ladder's cause, the
                                        in-between state in force ('probation' while one runs)
  deadline   when that state ends, or the would-act's verify window
  verify     {by, expect}: every acting decision has one, by > now
  cost, ev   dark-minute equivalents (ev: P(fix) x minutes avoided - cost)
  blocked    [[action, code]]: the rungs passed over and why
  grounds    a restart's reason to go (GROUNDS: I11)
  rung       1-based rung of the cause's ladder
  repeat     the same would-act again inside its verify window: an actuator skips it, the log
             counts a repeat (no spam)
  logOnly    never to be executed, not even by the sim's actuator (an unexplained stop's start)
  verified   a probation judged this step: {action, cause, at, outcome}, with hypothetical=True
             for one of G11's own would-acts nobody carried out (never a track-record attempt)
  next       a wait's repair at its `deadline` if nothing else changes (an in-between state's
             end, a cause maturing, the verdict, the budget), else None: live acting before
             that deadline is `timing`, not live_only (review S4)
decision_key() is what WP2 compares to write a row only when the decision changes.

Reason codes: desire.* (stopped, schedule_off, stuck, autopilot, legacy, keep_off, defer, hold,
pin, saved_home, last_good, current, restore, excursion, pair_fallback, trial, switch_pending,
home_move, manual, schedule, selection_unknown, list_3plus, serving_mismatch, resting,
keep_loaded_pending), defer.<what>, inputs.* (stale_scope, stale_verdict, stale_state,
credits_stale, no_account), phase.<name>.open|expired, health.<state>, link.<link>,
offline.<sub>, owner.<owner>, trigger.<trigger>, verdict.<reason>, paused.<why>,
outage.<scope>, outage.ended (W3: a local reload once the problem ended, inside its window),
outage.settling (W3: not_eligible held until its first settlement after one), gate.* (busy,
outage, draining, verifying, updating, update, update_wave, stopped, autopilot, asleep, demand,
serving), demand.fell and demand.low (W8: gate.demand's reading), serving.unhealthy and
serving.ended (beta 54: gate.serving's reading), budget.*
(hour_cap, day_cap, backoff, quarantine, down_pass, purge_gap, purge_cap, unknown), pre.* (a
rung's own preconditions), ladder.* (rung_<n>,
failed, failed_twice, cause_held, escalated, told, maturing, unconfirmed, await_verdict,
exhausted), notify.<cause>, track.<action>=p, ev.<action>=minutes.
"""

import copy
import json
import math

PLAN_VERSION = 'g11.1'
MEM_VERSION = 1

# One step's inputs (a Manager-on Mac whose model Darkbloom just unloaded for idleness) and the
# decision the plan returns for them (test_guardian_shadow_plan keeps the two in step).
EXAMPLE_INPUTS = {
    'now': 1790690400.0,
    'scope': {
        'at': 1790690392.0,
        'scope': 'manager',
        'owner': 'manager',
        'selection': None,
        'enabled': True,
        'repairs': False,
        'autopilot': False,
        'autopilotPolicy': 'off',
        'stuck': False,
        'schedule': None,
    },
    'controller': {
        'mode': 'demand',
        'pending': None,
        'requestedModel': None,
        'watchManual': False,
        'keepLoadedRestart': False,
        'observedSince': 1790600000.0,
        'tickGap': 15.0,
        'lastCommand': {
            'at': 1790640000.0,
            'target': ['gemma-4-26b'],
            'heldAt': None,
            'restarted': False,
            'gaveUp': False,
        },
        'drain': None,
        'unloadedSince': None,
        'bootstrapAt': None,
        'disabled': None,
        'plist': True,
        'manager': {
            'hold': {'model': ['gemma-4-26b'], 'source': 'history'},
            'home': {'model': ['gemma-4-26b'], 'source': 'history', 'failedAt': None},
            'lastGood': ['gemma-4-26b'],
            'excursion': None,
            'pairFallback': None,
            'switchPending': None,
            'recovery': False,
        },
    },
    'verdict': {
        'at': 1790690370.0,
        'code': 'base_only',
        'since': 1790686700.0,
        'minutes': 61,
        'missedEpochs': 0,
        'link': None,
        'lastBaseAt': 1790690250.0,
        'lastJobAt': 1790686700.0,
        'demand': {'present': False, 'held': False},
        'peers': {'busy': False, 'quietSeconds': 3600},
        'onBattery': False,
        'accountShared': False,
        'reasons': ['no_paid_jobs', 'demand_fell'],
        'model': ['gemma-4-26b'],
        'settlementOffsetSec': 172.1,
        'quiet': {
            'normal': False,
            'p50Min': 4.5,
            'p95Min': 14.2,
            'horizonMin': None,
            'floorMin': None,
            'source': 'this Mac',
        },
        'drought': None,
    },
    'local': {
        'readAt': 1790690399.0,
        'running': True,
        'seenAt': 1790690398.0,
        'startedAt': 1790640060.0,
        'version': '0.9.12',
        'connection': 'online',
        'authorized': True,
        'lifecycle': 'serving',
        'modelSwitch': 'serving',
        'models': ['gemma-4-26b'],
        'warm': [],
        'preloadPending': False,
        'loadTransition': False,
        'inferenceActive': False,
        'requestsServed': 412,
        'loadError': None,
        'mlxActiveGB': 5e-06,
        'autopilot': False,
        'admissionClosed': False,
        'admissionFailed': False,
        'drainedIdle': False,
        'busy': None,
        'chainLink': 'model_not_loaded',
        'loaded': False,
        'loadedSinceError': None,
        'endpointUsable': True,
        'memoryFits': True,
        'purgeCovers': None,
    },
    'host': {
        'readingsAt': 1790690399.0,
        'awake': True,
        'onBattery': False,
        'thermal': 'nominal',
        'memoryPressure': 0.31,
    },
    'network': {
        'outage': None,
        'ended': None,
        'jitter': 41.0,
        'runtimeVerified': True,
        'servingHealth': None,
    },
    'update': {
        'versionAt': None,
        'watchdogAt': None,
        'exitedAt': None,
        'holdKnown': None,
        'hold': None,
        'check': None,
        'wave': None,
    },
    'serving': {
        'readAt': 1790690399.0,
        'hold': None,
        'voluntary': None,
        'since': None,
        'basis': None,
        'probe': None,
    },
    'stall': {
        'model': ['gemma-4-26b'],
        'suspectSeconds': 600,
        'confirmSeconds': 1200,
        'dueJobs': 0.4,
        'sessionJobs': 412,
        'sessionWarmSeconds': 49500,
        'demandPresent': False,
        'demandPressure': 0.03,
        'demandHeld': None,
        'demandGate': None,
        'probeReady': True,
        'lastProbeAt': None,
        'jobAfterProbe': None,
        'sessionCredits': None,
    },
    'limits': {
        'hourLeft': 3,
        'dayLeft': 5,
        'retryAt': None,
        'quarantine': False,
        'downPass': True,
        'purgeAllowed': True,
        'purgeAt': None,
        'purgesLeft': 6,
    },
    'toml': {'models': ['gemma-4-26b'], 'idleChosen': False, 'everyDownloaded': None},
    'keepLoaded': {'on': False, 'effectiveMinutes': 60, 'appliedAt': None, 'restartAt': None},
    'quiet': {'on': True, 'now': False, 'endsAt': None},
    'history': {'restartMinutes': 14.5, 'loadP90Seconds': 95.0},
    'live': [],
    'attempts': [
        {
            'cause': 'model_not_loaded',
            'action': 'reload',
            'at': 1790615000.0,
            'outcome': 'fixed',
        },
    ],
}
EXAMPLE_DECISION = {
    'version': 'g11.1',
    'action': 'reload',
    'target': ['gemma-4-26b'],
    'reasons': [
        'health.dark',
        'link.model_not_loaded',
        'desire.hold',
        'ladder.rung_1',
        'track.reload=0.900',
        'ev.reload=107.0',
    ],
    'health': 'dark',
    'link': 'model_not_loaded',
    'cause': 'model_not_loaded',
    'phase': None,
    'deadline': 1790690640.0,
    'verify': {'by': 1790690640.0, 'expect': 'warm'},
    'cost': 1.0,
    'ev': 107.0,
    'blocked': [],
    'grounds': None,
    'rung': 1,
    'repeat': False,
    'logOnly': False,
    'verified': None,
    'next': None,
}

MINUTE, HOUR, DAY = 60, 3600, 86400
SKEW_SECONDS = 5  # a reading stamped this far after `now` still counts (two threads' clocks)
TEXT_LIMIT = 64
CODES_KEPT = 12

# --- the open questions' defaults (design "Open questions"; BK Main, Sep 29) ----------------------
# 3: a stall is suspected after H1's 10 awake minutes and confirmed after 20 (with the due-jobs
#    gate and persistence), not the verdict trigger's 15/25.
STALL_SUSPECT_SECONDS = 10 * MINUTE
STALL_CONFIRM_SECONDS = 20 * MINUTE
# 4: at most one restart per cause per episode, stricter than live; the rule to measure against.
ONE_RESTART_PER_CAUSE = True
# BK Main, Sep 30: B22's peer restart and B23's lost-eligibility restart share one episode, one
# restart a night and then a notice. G11 keeps the same rule: one restart per episode whatever its
# cause, and a cause whose restart rung that restart spent is told by the notice that followed it.
ONE_RESTART_PER_EPISODE = True
# 2: Darkbloom stopped with nobody's stop (launch agent enabled, not running, no stop, no command
#    of BloomGauge's) for RELAUNCH_WAIT_SECONDS: 'log' decides a start that is logged only
#    (logOnly, never sent even by the sim's actuator; reason offline.unexplained_stop), 'notify'
#    only tells.
UNEXPLAINED_START = 'log'
# 5 (BK Main's change): the desired model is what the manager would hold now: its
#    ManagerControl.home() result this step, else the saved home, else the last good model. An
#    excursion, a pair fallback or a move it holds for later explains a serving model
#    that differs (each with its own reason code, never a mismatch); a difference nothing
#    explains is the manager's own voluntary move home (desire.home_move), which G11 leaves to
#    it. provider.toml's list follows the serving selection, so it is never compared with home.
HOLD_ORDER = ('hold', 'home', 'lastGood')

# --- staleness (§3): an older reading is unknown, never bad ---------------------------------------
VERDICT_STALE_SECONDS = 150  # GuardianVerdict.latest: the analysis runs once a minute
STATE_STALE_SECONDS = 15  # BloomGauge's own read of daemon-state (provider_reporting.FRESH)
RUNNING_SECONDS = 15  # daemon-state written this recently: Darkbloom runs (state_fresh)
PRELOAD_RUNNING_SECONDS = 45  # ...while it preloads its startup models (PRELOAD_FRESH_SECONDS)
HOST_STALE_SECONDS = 15  # guardian_report.HARDWARE_FRESH
SCOPE_STALE_SECONDS = 60  # G1's Guardian.current, refreshed every 15-s control tick

# --- desired state (§2) ---------------------------------------------------------------------------
SCOPES = ('manager', 'manual', 'schedule', 'autopilot', 'stopped')  # guardian_modes.SCOPES
PIN_SOURCES = ('manual', 'external')  # manager.PIN_SOURCES
PAIR_PREFIX = '@combo:'  # model_combinations.PREFIX
LIST_HOLD_MODELS = 3  # provider.toml lists this many: G1 never replaces the owner's choice
KEEP_LOADED_KIND = 'keep-loaded'  # guardian_idle.PENDING_KIND
DEFERRALS = ('pending', 'requested', 'manual_watch', 'keep_loaded')

# --- assessment (§3) ------------------------------------------------------------------------------
VERDICT_CODES = ('earning', 'base_only', 'not_eligible', 'offline', 'asleep', 'paused', 'unknown')
STALE_VERDICT_REASONS = ('credits_stale', 'no_account')
DARK_LINKS = ('coordinator_offline', 'trust', 'model_not_loaded', 'memory_pressure', 'thermal')
STALL_DUE_JOBS = 3.0  # stall_recovery.VERDICT_EXPECTED_JOBS: P(no job) ~5% at this Mac's share
# stall_recovery.RESTART_MIN_PRESSURE: requests per warm provider below which the stall ladder
# never restarts ("a restart does no better than waiting"). H1's never-served rule has no due
# jobs to go by, so a restart for it needs this much demand (a thin model is only probed).
SESSION_RESTART_PRESSURE = 0.33
PROBE_VERIFY_SECONDS = 5 * MINUTE  # a test request's job lands within PROBE_LAG_SECONDS + margin
PEERS_PERSIST_SECONDS = 20 * MINUTE  # Macs like this one busy this long: persistence
QUIET_LIMIT_SECONDS = 3 * HOUR  # stall_recovery.EPISODE_LIMIT_SECONDS: then ordinary quiet
# A local link broken this long confirms itself: the verdict needs 2 missed epochs plus its
# settlement lag and refresh (at most ~15 min) to say not_eligible.
DARK_CONFIRM_SECONDS = 20 * MINUTE
HEALTHY = ('earning', 'ready_idle', 'resting')
QUIET_STATES = HEALTHY + ('paused',)  # nothing to do
STALL_STATES = ('stall_suspected', 'stall_confirmed')
# A lone small paid job early in a session isn't earning (AUTOPILOT-READINESS.md). Oct 1 23:03 on
# Andrew's Mac: joining Autopilot restarted Darkbloom; one 25 µUSD / 26-token job came at 23:10:34,
# then nothing while demand held until live's test request at 23:16:14, and work flowed from
# 23:16:47. G3 said earning from that one job, so G11 planned nothing (live_only). In the
# session's first LONE_JOB_SESSION_SECONDS, when its only paid job (stall.sessionCredits) is that
# small, G11's health doesn't count it: H1's never-served rule applies as if it had none. G3's own
# verdict is unchanged. Small: the minimum-price short request (22-30 µUSD, 24-30 tokens in the
# 9 days to Oct 2; BloomGauge's own test requests leave no credit at all).
LONE_JOB_SESSION_SECONDS = 20 * MINUTE
LONE_JOB_MAX_MICRO_USD = 30
LONE_JOB_MAX_TOKENS = 30

# --- in-between states and their deadlines (§4) ---------------------------------------------------
STARTING_SECONDS = 5 * MINUTE  # preload gate 120 s; Darkbloom's watchdog relaunches at 300 s
LOADING_MIN_SECONDS = 5 * MINUTE
LOADING_P90_FACTOR = 3  # x this Mac's p90 load time for the model
LOADING_ACTIVE_GB = 0.5  # manager.LOADING_ACTIVE_GB: MLX memory that means a load (not 5e-06)
DRAIN_TIMEOUT_SECONDS = 600  # DARKBLOOM_DRAIN_TIMEOUT_SECONDS' default
DRAIN_SLACK_SECONDS = 70
SWITCH_SECONDS = DRAIN_TIMEOUT_SECONDS + 30 + 3 * 30 + 60  # drain, barrier, 3 retries: ~13 min
SWITCH_ACTIVE = ('draining', 'switching', 'loading', 'preloading', 'starting', 'restarting')
# W4 (WP4-RESULTS.md; decided Oct 2, BK Guardian coordinator): what matters is whether
# BloomGauge knows the switch's intended target. A switch BloomGauge started (the Manager's own,
# or a person's in-app pick in Manager or Manual mode, or a schedule's), stuck past its deadline
# (SWITCH_SECONDS), is restarted once at that deadline TOWARD ITS TARGET (the pick, never the
# home model), through the budget, one restart per episode (the closed ladder, as live). A switch
# from outside the app (Terminal: unknown target) is told only, never restarted.
STUCK_GRACE_SECONDS = 3 * MINUTE  # manager.STUCK_GRACE_SECONDS
VERIFY_GRACE_SECONDS = 16 * MINUTE  # guardian_budget.VERIFY_GRACE_SECONDS: one challenge window
UPDATE_HOLD_SECONDS = 10 * MINUTE  # after the new version's latest start
UPDATE_MAX_SECONDS = 30 * MINUTE  # guardian_verdict.UPDATE_BEFORE_SECONDS
RELAUNCH_WAIT_SECONDS = 10 * MINUTE  # Darkbloom's watchdog relaunches in 5-8.5 min
STOPPED_GRACE_SECONDS = 90  # manager.STOPPED_GRACE_SECONDS
UNLOADED_RETRY_SECONDS = 5 * MINUTE  # manager.UNLOADED_RETRY_SECONDS
STOPPED_WINDOW_SECONDS = 20 * MINUTE  # manager.STOPPED_WINDOW_SECONDS
STOPPED_OWED_SECONDS = 6 * HOUR  # manager.STOPPED_OWED_SECONDS
OBSERVE_SECONDS = 180  # manager.OBSERVE_SECONDS: readings settle after a launch or a wake
MEMORY_WAIT_SECONDS = 180  # manager.MEMORY_WAIT_SECONDS
REFUSAL_FRESH_SECONDS = 10 * MINUTE  # a load refused for memory this recently: purge first
OUTAGE_AFTER_SECONDS = 10 * MINUTE  # manager.WATCHDOG_MIN_SECONDS, as outage_wait's window
# W3 (WP4-RESULTS.md): the window after an outage (OUTAGE_AFTER_SECONDS + jitter) spreads the
# fleet's restarts; a reload is local (no coordinator session, nothing to spread), so these rungs
# go once the problem has ended (never inside it: I3). Restarts still wait for the window.
AFTER_OUTAGE_RUNGS = ('reload', 'purge_reload')
# G3 counts the outage's epochs as missed, so it reads not_eligible for a while after the problem
# ended. That is no evidence: no notice (nor a not_eligible restart) until the first settlement
# that could pay after the Mac was whole again (the outage's end, or a reload, restart or start
# after it): a full epoch starts and ends within 2 epochs of then, its base lands within one
# more, and G3 reads it within a minute. A base reward after the end ends the hold at once.
EPOCH_SECONDS = 300  # guardian_verdict.EPOCH_SECONDS
OUTAGE_SETTLE_SECONDS = 3 * EPOCH_SECONDS + MINUTE
# W2 (WP4-RESULTS.md; seen live Oct 1: Darkbloom 0.9.17 updated itself at 21:08, G9's check stayed
# open until 21:26:28, and at 21:25:31 G11 would have restarted a coordinator_offline Mac). While
# G9's update check of the running version is open, or B30 holds its restart for an update wave,
# G11 holds the commands that would cut into the update: gate.update / gate.update_wave, and the
# decision's phase says so. Its test requests still go (B30: "its test requests still go"). Once
# the hold ends, a lone stall gets its one restart as before (one per episode).
UPDATE_CHECK_MAX_SECONDS = 60 * MINUTE  # guardian_release_guard.VERIFY_WINDOW_SECONDS (awake time)
UPDATE_CHECK_HOLDS = ('restart', 'start', 'reload', 'purge_reload')
UPDATE_WAVE_RECENT_SECONDS = 6 * HOUR + 12 * HOUR  # UPDATE_RECENT_SECONDS + BASE_NIGHT_SECONDS
UPDATE_WAVE_FRESH_SECONDS = 150  # B30's reading follows the 30-s capacity readings
UPDATE_WAVE_HOLDS = ('restart', 'start')  # B30 holds the ladder's restart; reloads go on
UPDATE_GATES = {'gate.update': 'update_check', 'gate.update_wave': 'update_wave'}
# Serving now (BK Guardian, Oct 2; serving_now.py, the 1.36.68 hotfix): Darkbloom credits a request
# only when it finishes, so a long one looks like silence. benb's M6 (0.9.14) was 13.7K of 33.2K
# tokens into one request when the ladder's test request failed against the busy engine (8:57,
# 'warmup-transport') and its restart killed the paid request (9:07). Live now holds every
# automatic restart, reload, start and test request (and the ladder's notices) while the request
# shows progress, and lets go at serving_now.MAX_REQUEST_SECONDS ('busy-cap'). G11 reads the same
# reading (the `serving` group: serving_now.check() taken by the runtime) and holds the same acts
# with gate.busy, so a long request is no shadow_only or live_only row. Your own actions are
# excluded from the comparison as before. Every act G11 plans is a repair (live's 'recovery'
# kind); a voluntary move (the manager's switch, excursion or pair return) is the manager's own,
# so only `hold` gates G11 today and VOLUNTARY_ACTIONS is empty: a voluntary act would read
# `voluntary`, serving_now's voluntary rule.
BUSY_HOLD = 'busy'  # serving_now.HOLD_CODE (this module imports nothing of the app's)
BUSY_CAP = 'busy-cap'  # serving_now.CAP_CODE: the cap let the request go; nothing is held
BUSY_FRESH_SECONDS = 30  # the runtime reads it every 15-s step; the collector every second
BUSY_HOLDS = ('restart', 'start', 'reload', 'purge_reload', 'probe', 'bootstrap', 'notify')
# Beta 57 (Oct 7, BK Main): live's ladder sends its test request (never its restart) through a
# request that shows no progress for 10 min (serving_now.stuck) once this Mac has had no paid job
# for 10 min and Macs like this one are busy (stall_recovery.stuck_grounds). G11 mirrors it with
# the ladder's own grounds (the runtime's serving.probe, BUSY_STUCK while fresh): its probe goes
# where live's would, so neither is a live_only nor a later shadow_only row; every other act
# stays held. G11 keeps its own probe rung and its spacing; live's repeat test requests (with
# stall_recovery.REPEAT_PROBE_WORDS) are excluded as before.
BUSY_STUCK = 'stuck'
VOLUNTARY_ACTIONS = ()
# Demand (W8, Oct 3): Sat 03:58-05:11 on Andrew's Mac paid work stopped while gemma's network demand
# sank (load 68 before, 27-49 after; 0.08-0.12 requests per warm provider) and came back on its
# own. Live's ladder sent its test request, then skipped the restart for low demand and held; G11
# would have restarted at 04:17 ('different'). G11 now reads the ladder's own demand reading (the
# runtime's stall.demandGate: stall_recovery.restart_demand since the last paid job) and, for a
# stall on the verdict's base_only, holds what live's ladder holds: demand.fell when the
# model's demand fell (the ladder escapes, the manager takes no step), demand.low when it is
# under the restart's pressure gate (the ladder skips the restart). Macs like this one busy
# overrule both (in restart_demand, as in the ladder). G11 waits and asks again every step, so the
# restart goes once demand comes back while the work still doesn't. The test request still goes
# (DEMAND_HOLDS has no probe): live's ladder sends none once demand fell, which the reliability
# research counts as a weakness (own-evidence.md 4.6 #2b), and a test request costs nothing.
# Without the reading (an older runtime, a busy history lock, WP4's journeys) nothing is held.
# W8b (Oct 4): because G11 asks every step, the reading lifts only on sustained evidence (in
# restart_demand): demand at the bar in both 5-minute readings of the last 10, or Macs like this one
# busy for 20 minutes (the peer trigger's restart point). Sunday 05:50:56 the ladder's 10 minutes of
# busy peers lifted it once and G11 restarted while the work came back at 05:56 by itself.
# The decision's first code is gate.demand either way, its second demand.fell or demand.low: the
# reading crosses between the two from minute to minute (Saturday: 14 times in the hour), and
# one first code keeps that one row (decision_key).
DEMAND_GATE = 'gate.demand'
DEMAND_GATES = {'fell': 'demand.fell', 'low': 'demand.low'}
DEMAND_HOLDS = ('restart', 'start', 'reload', 'purge_reload')
# Open question (W8): demand.low holds too. On Saturday demand never 'fell' at 04:17 (0.62 of its
# level before the stall); live held for low demand (0.11 requests per warm provider, under
# stall_recovery.RESTART_MIN_PRESSURE 0.33, where a restart earned no more than waiting, PLAN
# 6.5). Off: only demand.fell holds, and G11 restarts at 04:17 as before.
DEMAND_LOW_HOLDS = True
# Beta 54 (BK Guardian, Oct 4; serving_health.py): while OpenRouter has the serving model marked
# degraded it sends Darkbloom fewer requests for it, and no restart brings them back. Live's stall
# ladder then holds its restart and escape (serving_health.stall_wait); G11 holds the stall's
# restart the same way (gate.serving, second code serving.unhealthy), and the notice that would stand
# in for a restart already spent (live's escape and the hold after it wait), its test request goes,
# and leaving the model is the manager's (G11 never switches). After an episode ends, a stall whose
# episode began before its end waits SERVING_AFTER_SECONDS plus the reader's jitter
# (serving.ended), as live does. Unknown (stale, missing, the switch off, an older runtime) holds
# nothing. Only the stall: G11's other causes (not_eligible, a stopped or unloaded provider) are
# Darkbloom's or this Mac's, which OpenRouter's traffic doesn't explain.
SERVING_GATE = 'gate.serving'
SERVING_HOLDS = ('restart', 'notify')  # live's escape (and the hold notice after it) wait too
SERVING_AFTER_SECONDS = 10 * MINUTE  # serving_health.AFTER_SECONDS
PHASES = (
    'asleep',
    'waking',
    'outage',
    'updating',
    'draining',
    'switching',
    'closed',
    'starting',
    'verifying',
    'loading',
    'memory_wait',
    'relaunching',
    'agent_unloaded',
    'owed_start',
    'probation',
    'resting',
)
EXTERNAL_PHASES = ('asleep', 'outage', 'updating', 'verifying', 'draining')  # gate.<name>
# At its deadline a phase ends as failed and names the cause the ladder works on.
PHASE_CAUSE = {
    'starting': 'coordinator_offline',
    'loading': 'model_not_loaded',
    'draining': 'closed',
    'switching': 'closed',
    'closed': 'closed',
    'verifying': 'trust',
    'relaunching': 'unexplained_stop',
    'agent_unloaded': 'agent_unloaded',
    'owed_start': 'owed_start',
    'memory_wait': 'memory',
}

# --- episodes -------------------------------------------------------------------------------------
EPISODE_END_SECONDS = 10 * MINUTE  # earning-ready held this long ends an episode
# The same cause back within this long of an episode's end rejoins that episode: its rungs count
# again, so a lock-out that outlasts a restart doesn't get another one every ~30 min (WP3).
REJOIN_SECONDS = 2 * HOUR
ESCALATE_SECONDS = HOUR  # a rung that failed within the hour: the next episode starts one higher
FAILED_TWICE_SECONDS = DAY
NOTIFY_SECONDS = 6 * HOUR  # one notice per cause per 6 h
RELOAD_GAP_SECONDS = 10 * MINUTE  # at most one reload per 10 min per model
# Live's ladder spaces its test requests NUDGE_REPEAT_SECONDS apart, any model's (stall_recovery,
# beta 54 A1); G11 the same (58: was 10 min, so G11 planned one live's spacing still held).
PROBE_GAP_SECONDS = 15 * MINUTE
# Under Autopilot (desire.autopilot) G11 plans the stall ladder's test request where live sends
# one (guardian_modes.Guardian.unstick): shadow and waiting ('ordinary'), and active ('owns') at
# most every AUTOPILOT_PROBE_GAP_SECONDS (guardian_modes.AUTOPILOT_NUDGE_GAP_SECONDS). Never
# another rung: no model command, and live's same-model restart in shadow stays live's own.
AUTOPILOT_PROBE_POLICIES = ('ordinary', 'owns')
AUTOPILOT_PROBE_GAP_SECONDS = 30 * MINUTE
PURGE_PAIR_SECONDS = 2 * MINUTE  # a budget purge this soon before a reload makes it purge_reload
TAKEN_KEPT = 20
# The shadow counterfactual (§6): G11's own would-acts, never carried out, kept this long for its
# own copy of the restart budget (guardian_budget's caps: a rolling hour and day, purges 60 s
# apart and 6 an hour).
SHADOW_SECONDS = DAY
SHADOW_KEPT = 40
PURGE_GAP_SECONDS = 60  # guardian_budget.PURGE_GAP_SECONDS

# --- the repair catalog (§5) ----------------------------------------------------------------------
ACTIONS = (
    'none',
    'wait',
    'reload',
    'purge_reload',
    'probe',
    'restart',
    'start',
    'bootstrap',
    'notify',
)
REPAIRS = ('reload', 'purge_reload', 'probe', 'restart', 'start', 'bootstrap')
ACTING = REPAIRS + ('notify',)
MODEL_COMMANDS = ('reload', 'purge_reload', 'probe', 'restart', 'start')
RESTART_CLASS = ('restart', 'start', 'bootstrap')  # guardian_budget.RESTARTS: under the budget
# A live action and a would-act are the same act when their class (and target) match, as the
# runtime's comparison pairs them (guardian_shadow.CLASS).
ACTION_CLASS = {
    'reload': 'load',
    'purge_reload': 'load',
    'restart': 'start',
    'start': 'start',
    'bootstrap': 'bootstrap',
    'probe': 'probe',
}
LIVE_ACTIONS = REPAIRS + ('notify', 'purge', 'switch')
LIVE_KINDS = ('recovery', 'voluntary', 'manual')
OWN_DRAINS = ('bloomgauge', 'you')  # manager.drain_owner: repaired at once (Andrew, Sep 29)
FAILED = ('not_fixed', 'worse')
OUTCOMES = ('fixed', 'not_fixed', 'worse', 'unknown')
# Costs in dark-minute equivalents. A restart: this Mac's median dark minutes over its last 10
# BloomGauge restarts (history.restartMinutes), else RESTART_MINUTES, plus a FAIL_RISK chance of
# FAIL_MINUTES dark. RESTART_MINUTES = 10: measured Oct 26 on 389 restarts, a restart is dark ~1
# min (ready at 61 s median), skips 1 base-reward period (5 min) and waits ~2 min for the first paid
# job, so ~5-7 min typical; earnings in the hour after a restart ran ~13 min of normal pay below
# matched windows (tail: 20% waited over 15 min for a paid job; most data is from before the Oct 25
# spam fix). Before: 15, the Sep 6-29 gap between base credits across a switch (now 10.3 min).
RESTART_MINUTES = 10.0
FAIL_RISK = 0.02
FAIL_MINUTES = 120
COSTS = {
    'none': 0.0,
    'wait': 0.0,
    'reload': 1.0,
    'purge_reload': 2.0,
    'probe': 0.0,
    'start': 0.0,
    'bootstrap': 0.0,
    'notify': 0.0,
}
# Verify windows: (seconds, what success is). A restart is judged at checkpoints: running within
# RUNNING_BY_SECONDS, warm within WARM_BY_SECONDS, a base reward within 2 epochs of warm (p90 11.8
# min), and a paid job within its 30 minutes when demand holds.
VERIFY = {
    'reload': (4 * MINUTE, 'warm'),
    'purge_reload': (4 * MINUTE, 'warm'),
    'probe': (PROBE_VERIFY_SECONDS, 'job'),
    'restart': (30 * MINUTE, 'earning'),
    'start': (6 * MINUTE, 'warm'),
    'bootstrap': (2 * MINUTE, 'running'),
    'notify': (NOTIFY_SECONDS, 'told'),
}
RUNNING_BY_SECONDS = 2 * MINUTE
WARM_BY_SECONDS = 6 * MINUTE
BASE_BY_SECONDS = WARM_BY_SECONDS + 12 * MINUTE
# Priors (alpha, beta): P(fix | cause, action) = (alpha + fixed) / (alpha + beta + n), 30 days.
PRIORS = {
    ('model_not_loaded', 'reload'): (8, 1),  # worked live Sep 29 08:17 in 14 s
    ('model_not_loaded', 'purge_reload'): (4, 1),  # Sep 28 21:59
    ('memory', 'purge_reload'): (4, 1),
    ('stall', 'probe'): (4, 2),  # gap-3: 4 of 6 nudges were followed by work
    ('stall', 'restart'): (2, 2),  # about break-even (principles §4.7)
    ('closed', 'restart'): (9, 1),
    ('runtime', 'restart'): (43, 1),  # #1235: 43 of 44 fixed in 1-3 min
    ('trust', 'restart'): (1, 2),
    ('agent_unloaded', 'bootstrap'): (3, 1),
    ('owed_start', 'start'): (9, 1),
}
DEFAULT_PRIOR = (1, 1)
TRACK_SECONDS = 30 * DAY
# B: the dark minutes a fix avoids over the next 2 h. Causes that never clear by themselves get
# all of them; a fresh stall 14, 60 once persistence shows; trust 10 inside its 16 minutes, 60
# after; coordinator_offline 15 inside its 10 minutes, 60 after. (The design gave
# coordinator_offline a flat 15, which could never pay for the restart its ladder and the
# MeasuredAttestDrop replay call for after 10 minutes.)
NEVER_CLEARS_MINUTES = 120
BENEFIT = {'stall': (14, 60), 'trust': (10, 60), 'coordinator_offline': (15, 60)}
MATURE_SECONDS = {'trust': VERIFY_GRACE_SECONDS, 'coordinator_offline': 10 * MINUTE}
# Ladders, cheapest first: a rung runs once the one before it failed or can't apply.
LADDERS = {
    'model_not_loaded': ('reload', 'purge_reload', 'restart', 'notify'),
    'memory': ('purge_reload', 'notify'),
    'stall': ('probe', 'restart', 'notify'),
    'closed': ('restart', 'notify'),
    'trust': ('restart', 'notify'),
    'runtime': ('restart', 'notify'),
    'coordinator_offline': ('restart', 'notify'),
    'agent_unloaded': ('bootstrap', 'notify'),
    'owed_start': ('start', 'notify'),
    'unexplained_stop': ('start', 'notify'),
    'memory_pressure': ('notify',),
    'thermal': ('notify',),
    # Every link BloomGauge can see holds, yet Darkbloom pays no base reward. With evidence that
    # routing lost this Mac (routing_lost) a new session is worth one restart (Sep 30 00:02-05:46:
    # 5.7 h not_eligible, busy peers, a test request refused model_not_loaded); else only a notice.
    'not_eligible': ('restart', 'notify'),
    'owed_gave_up': ('notify',),
    'stuck_stop': ('notify',),
    'autopilot_unloaded': ('notify',),
}
# guardian_verdict.base_outside's reasons (stall_recovery.BASE_OUTSIDE_REASONS; this module
# imports nothing of the runtime): base rewards stopped by Darkbloom 0.9.18's macOS 27 / App
# Attest rule, which no repair can fix.
BASE_OUTSIDE_REASONS = ('base_macos27', 'base_app_attest')
# A restart for these renews the session on the serving selection (the stall ladder's "restart on
# the same model"); for the others it brings back what a restore would (desired['restore']).
SESSION_CAUSES = ('stall', 'trust', 'runtime', 'coordinator_offline', 'not_eligible')
RETRY_RUNGS = ('bootstrap',)  # retried every UNLOADED_RETRY_SECONDS; told after the first failure
GROUNDS = ('closed_own', 'stall_confirmed', 'deadline', 'liveness')  # I11: a restart's grounds
LINK_CAUSE = {
    'coordinator_offline': 'coordinator_offline',
    'trust': 'trust',
    'model_not_loaded': 'model_not_loaded',
    'memory_pressure': 'memory_pressure',
    'thermal': 'thermal',
    'runtime': 'runtime',
    'unknown': 'not_eligible',
    'drained': 'closed',
}
OFFLINE_CAUSE = {
    'agent_unloaded': 'agent_unloaded',
    'owed_start': 'owed_start',
    'gave_up': 'owed_gave_up',
}
# The cause a live action's `who` names when its row carries none (guardian_decisions.who).
WHO_CAUSE = {
    'manager.idle': 'model_not_loaded',
    'guardian.keep-loaded': 'model_not_loaded',
    'manager.stopped': 'owed_start',
    'manager.unloaded': 'agent_unloaded',
    'manager.stall': 'stall',
    'stall.restart': 'stall',
    'stall.probe': 'stall',
    'optimizer.restore-drained': 'closed',  # optimizer.restore_drained's who
}

# --- the input contract's fields (clean()) --------------------------------------------------------
TIME, NUMBER, FLAG, TEXT, MODELS, CODES = 'time', 'number', 'flag', 'text', 'models', 'codes'
SPEC = {
    'scope': {
        'at': TIME,
        'scope': TEXT,
        'owner': TEXT,
        'selection': MODELS,
        'enabled': FLAG,
        'repairs': FLAG,
        'autopilot': FLAG,
        'autopilotPolicy': TEXT,
        'stuck': FLAG,
        'schedule': {'until': TIME},
    },
    'controller': {
        'mode': TEXT,
        'pending': {'kind': TEXT, 'at': TIME},
        'requestedModel': MODELS,
        'watchManual': FLAG,
        'keepLoadedRestart': FLAG,
        'observedSince': TIME,
        'tickGap': NUMBER,
        'lastCommand': {
            'at': TIME,
            'target': MODELS,
            'heldAt': TIME,
            'restarted': FLAG,
            'gaveUp': FLAG,
        },
        'drain': {'since': TIME, 'closedAt': TIME, 'owner': TEXT, 'target': MODELS},
        'unloadedSince': TIME,
        'bootstrapAt': TIME,
        'disabled': FLAG,
        'plist': FLAG,
        'manager': {
            'hold': {'model': MODELS, 'source': TEXT},
            'home': {'model': MODELS, 'source': TEXT, 'failedAt': TIME},
            'lastGood': MODELS,
            'excursion': {'target': MODELS, 'endReason': TEXT},
            'pairFallback': {'pair': MODELS, 'solo': MODELS, 'retryAt': TIME},
            'switchPending': TEXT,
            'recovery': FLAG,
        },
    },
    'verdict': {
        'at': TIME,
        'code': TEXT,
        'since': TIME,
        'minutes': NUMBER,
        'missedEpochs': NUMBER,
        'link': TEXT,
        'lastBaseAt': TIME,
        'lastJobAt': TIME,
        'demand': {'present': FLAG, 'held': FLAG},
        'peers': {'busy': FLAG, 'quietSeconds': NUMBER},
        'onBattery': FLAG,
        'accountShared': FLAG,
        'reasons': CODES,
        'model': MODELS,
        'settlementOffsetSec': NUMBER,
        # b53: the model's normal quiet (guardian_quiet) behind stall.suspectSeconds/confirmSeconds
        'quiet': {
            'normal': FLAG,
            'p50Min': NUMBER,
            'p95Min': NUMBER,
            'horizonMin': NUMBER,
            'floorMin': NUMBER,
            'source': TEXT,
        },
        # b53 add-on: a class drought (stall_recovery.class_drought, G3's reading): no repair.
        'drought': {'active': FLAG, 'level': TEXT, 'peers': NUMBER},
    },
    'local': {
        'readAt': TIME,
        'running': FLAG,
        'seenAt': TIME,
        'startedAt': TIME,
        'version': TEXT,
        'connection': TEXT,
        'authorized': FLAG,
        'lifecycle': TEXT,
        'modelSwitch': TEXT,
        'models': MODELS,
        'warm': MODELS,
        'preloadPending': FLAG,
        'loadTransition': FLAG,
        'inferenceActive': FLAG,
        'requestsServed': NUMBER,
        'loadError': {'model': MODELS, 'at': TIME, 'memory': FLAG},
        'mlxActiveGB': NUMBER,
        'autopilot': FLAG,
        'admissionClosed': FLAG,
        'admissionFailed': FLAG,
        'drainedIdle': FLAG,
        'busy': TEXT,
        'chainLink': TEXT,
        'loaded': FLAG,
        'loadedSinceError': FLAG,
        'endpointUsable': FLAG,
        'memoryFits': FLAG,
        'purgeCovers': FLAG,
    },
    'host': {
        'readingsAt': TIME,
        'awake': FLAG,
        'onBattery': FLAG,
        'thermal': TEXT,
        'memoryPressure': NUMBER,
    },
    'network': {
        'outage': {'since': TIME, 'scope': TEXT},
        'ended': {'end': TIME, 'scope': TEXT},
        'jitter': NUMBER,
        'runtimeVerified': FLAG,
        'servingHealth': {'state': TEXT, 'since': TIME, 'end': TIME, 'jitter': NUMBER},
    },
    'update': {
        'versionAt': TIME,
        'watchdogAt': TIME,
        'exitedAt': TIME,
        'holdKnown': FLAG,
        'hold': {'at': TIME, 'until': TIME},
        'check': {'at': TIME, 'open': FLAG},
        'wave': {'readAt': TIME, 'updateAt': TIME, 'affected': FLAG},
    },
    'serving': {
        'readAt': TIME,
        'hold': TEXT,
        'voluntary': TEXT,
        'since': TIME,
        'basis': TEXT,
        # Beta 57: BUSY_STUCK while live's ladder would send its test request through the hold.
        'probe': TEXT,
    },
    'stall': {
        'model': MODELS,
        # b53 (long requests): when a stall is suspected and may be confirmed, from the model's
        # normal quiet (stall_recovery.quiet_seconds, in guardian_shadow); never below
        # STALL_SUSPECT_SECONDS / STALL_CONFIRM_SECONDS, which also stand in without them.
        'suspectSeconds': NUMBER,
        'confirmSeconds': NUMBER,
        'dueJobs': NUMBER,
        'sessionJobs': NUMBER,
        'sessionWarmSeconds': NUMBER,
        'demandPresent': FLAG,
        'demandPressure': NUMBER,
        # W8: the stall ladder's demand reading since the last paid job (restart_demand):
        # held (True/False, None unknown) and its gate ('fell', 'low' or None).
        'demandHeld': FLAG,
        'demandGate': TEXT,
        'probeReady': FLAG,
        'lastProbeAt': TIME,
        'jobAfterProbe': FLAG,
        # This session's paid jobs (credits, not the base reward) while it is young: how many,
        # the latest, and the largest price and token count (lone_job).
        'sessionCredits': {'count': NUMBER, 'lastAt': TIME, 'microUsd': NUMBER, 'tokens': NUMBER},
    },
    'limits': {
        'hourLeft': NUMBER,
        'dayLeft': NUMBER,
        'retryAt': TIME,
        'quarantine': FLAG,
        'downPass': FLAG,
        'purgeAllowed': FLAG,
        'purgeAt': TIME,
        'purgesLeft': NUMBER,
    },
    'toml': {'models': MODELS, 'idleChosen': FLAG, 'everyDownloaded': NUMBER},
    'keepLoaded': {'on': FLAG, 'effectiveMinutes': NUMBER, 'appliedAt': TIME, 'restartAt': TIME},
    'quiet': {'on': FLAG, 'now': FLAG, 'endsAt': TIME},
    'history': {'restartMinutes': NUMBER, 'loadP90Seconds': NUMBER},
}
LIVE_SPEC = {
    'at': TIME,
    'action': TEXT,
    'target': MODELS,
    'who': TEXT,
    'kind': TEXT,
    'cause': TEXT,
}
ATTEMPT_SPEC = {'cause': TEXT, 'action': TEXT, 'at': TIME, 'outcome': TEXT}
# What the plan reads of each group (observe()); the rest of the controller is desire()'s. The
# contract's other fields (versions, served counts, the gray `loaded` hint, heat and pressure
# readings, the settlement offset) are for WP2's heartbeat and evidence, not the plan, so they
# stay out of the logged plan inputs.
OBS_GROUPS = ('verdict', 'local', 'host', 'network', 'update', 'serving', 'stall', 'history')
OBS_UNUSED = {
    'verdict': ('missedEpochs', 'model', 'settlementOffsetSec', 'quiet'),
    'local': (
        'readAt',
        'version',
        'inferenceActive',
        'requestsServed',
        'loaded',
        'admissionFailed',
    ),
    'host': ('readingsAt', 'thermal', 'memoryPressure'),
}
OBS_CONTROLLER = (
    'observedSince',
    'lastCommand',
    'drain',
    'unloadedSince',
    'bootstrapAt',
    'disabled',
    'plist',
)


# ---- small pure helpers --------------------------------------------------------------------------


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def fresh(at, now, seconds):
    """A reading stamped `at` is at most `seconds` old at `now` (a little clock skew allowed)."""
    return finite(at) and finite(now) and -SKEW_SECONDS <= now - at <= seconds


def models(value):
    """A selection as a sorted list of model ids, from a list, one model id or a pair's key
    ('@combo:["a","b"]', model_combinations.selection_key). [] when empty or unreadable."""
    if isinstance(value, str):
        if value.startswith(PAIR_PREFIX):
            try:
                value = json.loads(value[len(PAIR_PREFIX) :])
            except ValueError:
                return []
        else:
            value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    return sorted({v.strip() for v in value if isinstance(v, str) and 0 < len(v.strip()) <= 200})


def selection_key(value):
    """model_combinations.selection_key of a selection: its model id, or the pair's key (what
    guardian_decisions.target holds); None for none, or three models or more."""
    names = models(value)
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return PAIR_PREFIX + json.dumps(names, separators=(',', ':'))
    return None


def clean(value, spec):
    """`value` reduced to `spec`: the contract's fields of the right type, nothing else, so every
    row is small, JSON-able and private. A dict spec gives a dict (None for a non-dict); a field
    that is missing or of the wrong type is left out (unknown)."""
    if isinstance(spec, dict):
        if not isinstance(value, dict):
            return None
        out = {}
        for key in sorted(spec):
            item = clean(value.get(key), spec[key])
            if item is not None:
                out[key] = item
        return out
    if spec in (TIME, NUMBER):
        return value if finite(value) else None
    if spec == FLAG:
        return value if isinstance(value, bool) else None
    if spec == TEXT:
        return value.strip()[:TEXT_LIMIT] if isinstance(value, str) and value.strip() else None
    if spec == MODELS:
        return models(value) or None
    if spec == CODES:
        if not isinstance(value, (list, tuple)):
            return None
        return [v.strip()[:TEXT_LIMIT] for v in value if isinstance(v, str) and v.strip()][
            :CODES_KEPT
        ]
    return None


def unique(codes):
    """Reason codes in order, each once."""
    out = []
    for code in codes:
        if isinstance(code, str) and code and code not in out:
            out.append(code)
    return out


def running(local, now):
    """Darkbloom runs: WP2's answer (provider_reporting.state_fresh), else daemon-state written
    recently (longer while it preloads its startup models)."""
    if isinstance(local.get('running'), bool):
        return local['running']
    window = PRELOAD_RUNNING_SECONDS if local.get('preloadPending') else RUNNING_SECONDS
    seen = local.get('seenAt')
    return finite(seen) and -SKEW_SECONDS < now - seen < window


def covers(have, want):
    """Every model of `want` is in `have` (and `want` names one)."""
    have = have or []
    return bool(want) and all(m in have for m in want)


# ---- the desired state (§2) ----------------------------------------------------------------------


def deferral(controller):
    """What owns this moment instead of G11, or None: a command in flight, a queued pick, the 10
    minutes after a manual pick, or Keep my model loaded's restart."""
    pending = controller.get('pending')
    if isinstance(pending, dict):
        return 'keep_loaded' if pending.get('kind') == KEEP_LOADED_KIND else 'pending'
    if controller.get('requestedModel'):
        return 'requested'
    if controller.get('watchManual') is True:
        return 'manual_watch'
    if controller.get('keepLoadedRestart') is True:
        return 'keep_loaded'
    return None


def manager_hold(m, serving, error=None):
    """(selection, restore, reason codes) under the manager: what it would hold now (BK Main,
    Sep 29). The hold is ManagerControl.home()'s result, else the saved home, else the last good
    model (HOLD_ORDER), else what serves. While Darkbloom serves something else, an excursion, a
    pair fallback or a move the manager holds for later explains it; otherwise the
    manager's own move home is due (voluntary, not G11's). Either way what serves is kept warm
    and a restore brings back the hold (the solo model of a pair that doesn't fit).

    58 (Oct 6 06:41, qwen3.6): when your pick (a manual or external pin) failed to load for
    memory (`error`: load_failed's loadError with memory; Darkbloom may still advertise it, cold),
    live restores the model before it rather than load the pick again; so does G11: the home,
    else the last good model (desire.pick_failed). Without one that differs, the pick stays."""
    hold, home = m.get('hold') or {}, m.get('home') or {}
    stand_ins = {
        'hold': (hold.get('model'), hold.get('source'), None),
        'home': (home.get('model'), home.get('source'), 'desire.saved_home'),
        'lastGood': (m.get('lastGood'), None, 'desire.last_good'),
    }
    base = source = None
    codes = []
    for key in HOLD_ORDER:
        model, origin, code = stand_ins[key]
        if model:
            base, source = model, origin
            codes += [code] if code else []
            break
    if not base and serving:
        base, source = serving, None
        codes.append('desire.current')
    if source in PIN_SOURCES:
        codes.append('desire.pin')
    error = error if isinstance(error, dict) else {}
    if (
        source in PIN_SOURCES
        and error.get('memory') is True
        and models(error.get('model')) == models(base)
        and (not serving or models(serving) == models(base))
    ):
        back = next(
            (x for x in (home.get('model'), m.get('lastGood')) if x and models(x) != models(base)),
            None,
        )
        if back:
            return back, back, ['desire.restore', 'desire.pick_failed'] + codes
    if not serving:
        return base, base, ['desire.restore'] + codes
    if serving == base:
        return serving, base, ['desire.hold'] + codes
    excursion, fallback = m.get('excursion') or {}, m.get('pairFallback') or {}
    restore = base
    if excursion.get('target') == serving and not excursion.get('endReason'):
        why = 'excursion'
    elif fallback.get('solo') == serving and fallback.get('pair') == base:
        why, restore = 'pair_fallback', serving
    elif m.get('switchPending'):
        why = 'switch_pending'
    else:
        why = 'home_move'
    return serving, restore, ['desire.' + why] + codes


def desire(inputs):
    """The desired-state record (§2), pure and recomputed every step:
    {run: True/False/None (unknown), scope, owner, selection (what should be warm), restore (what
    a start or a restore restart brings back), current (what Darkbloom serves), keepWarm (G11 may
    reload or restart `selection`), modelCommands, repairs (may load the launch agent),
    autopilot, legacy, stuck, hold (Manual's reason to hold: never replace your choice), resting
    (an idle unload is desired: your own idle setting), keepLoaded {on, idleMinutes, applied,
    userChoseIdle, restartPending}, quiet {on, now, endsAt}, defer (DEFERRALS), reasons}.
    The budget's limits are plan()'s own argument."""
    inputs = inputs if isinstance(inputs, dict) else {}
    now = inputs.get('now')
    g = clean(inputs.get('scope'), SPEC['scope']) or {}
    c = clean(inputs.get('controller'), SPEC['controller']) or {}
    local = clean(inputs.get('local'), SPEC['local']) or {}
    toml = clean(inputs.get('toml'), SPEC['toml']) or {}
    kl = clean(inputs.get('keepLoaded'), SPEC['keepLoaded']) or {}
    quiet = clean(inputs.get('quiet'), SPEC['quiet']) or {}
    live = fresh(local.get('readAt'), now, STATE_STALE_SECONDS) and running(local, now)
    serving = local.get('models') if live else None
    kl_on = kl.get('on') is True
    applied = bool(kl_on and (finite(kl.get('appliedAt')) or kl.get('effectiveMinutes') == 0))
    chose_idle = toml.get('idleChosen') is True
    out = {
        'run': None,
        'scope': None,
        'owner': g.get('owner'),
        'selection': None,
        'restore': None,
        'current': serving,
        'keepWarm': False,
        'modelCommands': False,
        'repairs': False,
        'autopilot': False,
        'legacy': False,
        'stuck': False,
        'hold': None,
        'resting': chose_idle and not kl_on,
        'keepLoaded': {
            'on': kl_on,
            'idleMinutes': kl.get('effectiveMinutes'),
            'applied': applied,
            'userChoseIdle': chose_idle,
            'restartPending': kl_on and not applied,
        },
        'quiet': {
            'on': quiet.get('on') is True,
            'now': quiet.get('now') is True,
            'endsAt': quiet.get('endsAt'),
        },
        'defer': deferral(c),
        'reasons': [],
    }
    reasons = out['reasons']
    if out['defer']:
        reasons.append('desire.defer')
    name = g.get('scope')
    if name not in SCOPES or not fresh(g.get('at'), now, SCOPE_STALE_SECONDS):
        reasons.append('inputs.stale_scope')
        return out
    out['scope'] = name
    if name == 'stopped':
        out['run'], out['stuck'] = False, g.get('stuck') is True
        why = 'schedule_off' if 'schedule' in g else 'stuck' if out['stuck'] else 'stopped'
        reasons.append('desire.' + why)
        return out
    out['run'] = True
    if name == 'autopilot' or local.get('autopilot') is True:
        # Autopilot owns the models in every mode: no model command, the launch agent only.
        repairs = g.get('repairs') is True if name == 'autopilot' else name == 'manager' or (
            g.get('enabled') is not False
        )
        out.update(autopilot=True, repairs=repairs)
        if name == 'autopilot':
            # Live's test request under Autopilot (Guardian.unstick): G11 plans it too.
            policy = g.get('autopilotPolicy')
            out.update(
                autopilotPolicy=policy,
                autopilotProbe=bool(repairs and policy in AUTOPILOT_PROBE_POLICIES),
            )
        reasons.append('desire.autopilot')
        return out
    if name == 'manager':
        if g.get('owner') == 'optimizer':
            out['legacy'] = True  # a legacy strategy or test plan: observe only
            reasons.append('desire.legacy')
            return out
        failed = local.get('loadError') if load_failed(local) else None
        selection, restore, codes = manager_hold(c.get('manager') or {}, serving, failed)
        out.update(selection=selection, restore=restore, keepWarm=True, modelCommands=True)
        out['repairs'] = True
        reasons.extend(codes)
    else:
        reasons.append('desire.' + name)
        if g.get('enabled') is False:
            reasons.append('desire.keep_off')  # Keep this Mac earning is off: watch only
            return out
        chosen, listed = g.get('selection'), toml.get('models') or []
        # `enabled_models = []` is every downloaded model (Darkbloom.swift:157-164): a list of
        # that many, counted as for a command (B52).
        every = toml.get('everyDownloaded') if not listed else None
        count = int(every) if finite(every) and every > 0 else len(listed)
        # A restart serves what Darkbloom's own next start would: provider.toml's 1-2 models
        # (ManagerControl.saved_selection, Review A4), else the launch settings' selection.
        out.update(selection=chosen, restore=listed if 1 <= len(listed) <= 2 else chosen)
        out['repairs'] = True
        if not chosen:
            out['hold'] = 'selection_unknown'
        elif count >= LIST_HOLD_MODELS:
            out['hold'] = 'list_3plus'
        elif serving and serving != chosen and not local.get('busy'):
            out['hold'] = 'serving_mismatch'
        if out['hold']:
            reasons.append('desire.' + out['hold'])  # hold: the launch agent only (G1's keep)
            return out
        out.update(keepWarm=True, modelCommands=True)
    if out['resting']:
        reasons.append('desire.resting')
    if out['keepLoaded']['restartPending']:
        reasons.append('desire.keep_loaded_pending')
    return out


# ---- the observation (§3) ------------------------------------------------------------------------


def observe(inputs):
    """The readings the plan uses, cleaned to the contract: {now, stale: ['inputs.*'], verdict,
    local, host, network, update, controller, stall, history}. A stale verdict or daemon-state
    read is None (unknown) and listed in `stale`; so is a verdict that can't judge (credits not
    up to date, no account). Host readings that are stale are None: the verdict tells sleep."""
    inputs = inputs if isinstance(inputs, dict) else {}
    now = inputs.get('now')
    groups = {name: clean(inputs.get(name), SPEC[name]) or {} for name in OBS_GROUPS}
    stale = []
    verdict = groups['verdict']
    at = verdict.get('at')
    if verdict.get('code') in VERDICT_CODES and fresh(at, now, VERDICT_STALE_SECONDS):
        if verdict['code'] == 'unknown':
            said = verdict.get('reasons') or []
            stale.extend('inputs.' + r for r in STALE_VERDICT_REASONS if r in said)
    else:
        verdict = None
        stale.append('inputs.stale_verdict')
    local = groups['local']
    if fresh(local.get('readAt'), now, STATE_STALE_SECONDS):
        local['running'] = bool(running(local, now))
        if local.pop('loadedSinceError', None) is True:
            # B21 (BK Main, Sep 30): daemon-state keeps the last load error until the next one.
            # The model loaded and was ready after it, so it is stale: a later idle unload is
            # resting or an unloaded model, never that failed load (nor its memory wait).
            local['loadError'] = None
        for key in ('lifecycle', 'modelSwitch'):
            if key in local:
                local[key] = local[key].lower()  # 'timedOut' as provider_reporting compares it
    else:
        local = None
        stale.append('inputs.stale_state')
    host = groups['host']
    if not fresh(host.get('readingsAt'), now, HOST_STALE_SECONDS):
        host = None
    for name, group in (('verdict', verdict), ('local', local), ('host', host)):
        for key in OBS_UNUSED[name] if group else ():
            group.pop(key, None)
    controller = clean(inputs.get('controller'), SPEC['controller']) or {}
    return {
        'now': now,
        'stale': stale,
        'verdict': verdict,
        'local': local,
        'host': host,
        'network': groups['network'],
        'update': groups['update'],
        'serving': groups['serving'],
        'controller': {k: controller[k] for k in OBS_CONTROLLER if k in controller},
        'stall': groups['stall'],
        'history': groups['history'],
    }


def update_window(obs, now):
    """(first sign, deadline) of a Darkbloom self-update settling, or None: a version change, a
    watchdog.log promotion or failed start, provider-run.json's exit for an update, or the
    verdict's darkbloom_updating. It lasts UPDATE_HOLD_SECONDS after the new version's latest
    start, at most UPDATE_MAX_SECONDS from the first sign (§2: the union, capped at 30 min).

    When the restart budget has its own update hold (update.holdKnown, B19), that hold replaces
    this rule for the version change and watchdog.log: it runs until the watchdog promotes the
    new version (not a fixed 10 min from a start), so G11 waits exactly as long as live's gate.
    The exit and the verdict's reason keep the fixed rule; the window is the union of both."""
    u, v, local = obs.get('update') or {}, obs.get('verdict') or {}, obs.get('local') or {}
    held = u.get('holdKnown') is True
    fixed = [u.get('exitedAt')] + ([] if held else [u.get('versionAt'), u.get('watchdogAt')])
    signs = [t for t in fixed if finite(t) and 0 <= now - t <= UPDATE_MAX_SECONDS]
    if 'darkbloom_updating' in (v.get('reasons') or []) and finite(v.get('since')):
        signs.append(v['since'])
    windows = []
    if signs:
        first, last = min(signs), max(signs)
        started = local.get('startedAt') if local.get('running') else None
        latest = max(last, started) if finite(started) and started >= first else last
        deadline = min(first + UPDATE_MAX_SECONDS, latest + UPDATE_HOLD_SECONDS)
        if now < deadline:
            windows.append((first, deadline))
    hold = u.get('hold') if held else None
    if isinstance(hold, dict) and finite(hold.get('at')) and finite(hold.get('until')):
        if hold['at'] <= now < hold['until']:
            windows.append((hold['at'], hold['until']))
    if not windows:
        return None
    return min(w[0] for w in windows), max(w[1] for w in windows)


def update_check(obs, now):
    """The change time of G9's update check of the running Darkbloom version while it is open
    (installed, not yet settled), at most UPDATE_CHECK_MAX_SECONDS after it, else None (W2)."""
    c = (obs.get('update') or {}).get('check') or {}
    at = c.get('at')
    if c.get('open') is True and fresh(at, now, UPDATE_CHECK_MAX_SECONDS):
        return at
    return None


def update_wave(obs, now):
    """The version change B30 holds for now (other Macs lost work too after Darkbloom updated
    itself: stall_recovery.update_hold), from a fresh reading, else None (W2)."""
    w = (obs.get('update') or {}).get('wave') or {}
    at = w.get('updateAt')
    if (
        w.get('affected') is True
        and fresh(w.get('readAt'), now, UPDATE_WAVE_FRESH_SECONDS)
        and finite(at)
        and 0 <= now - at <= UPDATE_WAVE_RECENT_SECONDS
    ):
        return at
    return None


def update_held(action, obs, now):
    """'gate.update' or 'gate.update_wave' when an open update check or B30's update wave holds
    `action` (UPDATE_CHECK_HOLDS, UPDATE_WAVE_HOLDS), else None (W2)."""
    if action in UPDATE_CHECK_HOLDS and update_check(obs, now) is not None:
        return 'gate.update'
    if action in UPDATE_WAVE_HOLDS and update_wave(obs, now) is not None:
        return 'gate.update_wave'
    return None


def demand_gate(action, cause, obs, health):
    """'demand.fell' or 'demand.low' (under DEMAND_GATE) when the stall ladder's reading holds
    `action` (DEMAND_HOLDS) for a stall on the verdict's base_only (W8), else None. Only the
    verdict trigger: the never-served session's has its own demand rule (stall_state's thin
    session), as live's ladder reads no fall for its session trigger."""
    if action not in DEMAND_HOLDS or cause != 'stall' or (health or {}).get('sub') != 'verdict':
        return None
    if ((obs or {}).get('verdict') or {}).get('code') != 'base_only':
        return None
    reading = ((obs or {}).get('stall') or {}).get('demandGate')
    if reading == 'low' and not DEMAND_LOW_HOLDS:
        return None
    return DEMAND_GATES.get(reading)


def serving_gate(action, cause, obs, ep, now):
    """('serving.unhealthy', None) while OpenRouter has the serving model marked degraded, or
    ('serving.ended', due) in the window after an episode that ended after this episode began,
    when they hold `action` (SERVING_HOLDS) for a stall; else (None, None)."""
    if action not in SERVING_HOLDS or cause != 'stall':
        return None, None
    reading = ((obs or {}).get('network') or {}).get('servingHealth') or {}
    if reading.get('state') == 'unhealthy':
        return 'serving.unhealthy', None
    end, since = reading.get('end'), (ep or {}).get('since')
    if not finite(end) or not finite(since) or since >= end:
        return None, None
    jitter = reading.get('jitter') if finite(reading.get('jitter')) and reading['jitter'] > 0 else 0
    due = end + SERVING_AFTER_SECONDS + jitter
    return ('serving.ended', due) if now < due else (None, None)


def busy_held(action, obs, now):
    """'gate.busy' when the request Darkbloom is working on holds `action` (BUSY_HOLDS) now:
    serving_now's own code for it, read at most BUSY_FRESH_SECONDS ago, is BUSY_HOLD. At the cap
    (BUSY_CAP), without a reading, or with a stale one: None. A voluntary act would read the
    voluntary code (VOLUNTARY_ACTIONS); G11's repairs read the repair code. The probe alone goes
    while the reading's `probe` is BUSY_STUCK (beta 57)."""
    if action not in BUSY_HOLDS:
        return None
    s = (obs or {}).get('serving') or {}
    code = s.get('voluntary' if action in VOLUNTARY_ACTIONS else 'hold')
    if code == BUSY_HOLD and fresh(s.get('readAt'), now, BUSY_FRESH_SECONDS):
        if action == 'probe' and s.get('probe') == BUSY_STUCK:
            return None  # beta 57: live's ladder sends its test request too (BUSY_STUCK)
        return 'gate.busy'
    return None


def outage(obs):
    """The Darkbloom-side problem for this Mac or its model now (network_health.outage), or None."""
    o = (obs.get('network') or {}).get('outage') or {}
    return o if finite(o.get('since')) else None


def after_outage(obs, phase):
    """The window after a Darkbloom-side problem ended is open (phases(): its end +
    OUTAGE_AFTER_SECONDS + this install's jitter) and the problem itself is over (W3)."""
    phase = phase or {}
    return bool(
        phase.get('name') == 'outage'
        and phase.get('open')
        and finite(phase.get('deadline'))
        and outage(obs) is None
    )


def outage_settling(obs, mem, now):
    """W3: while G3's not_eligible may still be the outage's own missed epochs, the time its
    first settlement after the Mac was whole again is read (OUTAGE_SETTLE_SECONDS after the
    outage's end, or after a reload, restart or start since then), else None. Only while the
    problem has ended (network.ended) and no base reward came after its end."""
    ended = (obs.get('network') or {}).get('ended') or {}
    end = ended.get('end')
    verdict = obs.get('verdict') or {}
    if not finite(end) or now < end or outage(obs) or verdict.get('code') != 'not_eligible':
        return None
    base = verdict.get('lastBaseAt')
    if finite(base) and base >= end:
        return None  # a settlement after the problem paid: not_eligible is current
    mem = mem or {}
    acts = ('reload', 'purge_reload', 'restart', 'start')
    times = [end, (obs.get('local') or {}).get('startedAt')]
    times += list((mem.get('reloads') or {}).values())
    times += [t.get('at') for t in (mem.get('episode') or {}).get('taken') or []
              if t.get('action') in acts]  # fmt: skip
    times += [s.get('at') for s in mem.get('shadow') or [] if s.get('action') in acts]
    anchor = max(t for t in times if finite(t) and end <= t <= now + SKEW_SECONDS)
    due = anchor + OUTAGE_SETTLE_SECONDS
    return due if now < due else None


def switch_target(obs, phase):
    """W4: the target of the switch BloomGauge started (its own `darkbloom start --model`, the
    drain record's target) when that switch ran past its deadline (expire() counts it closed),
    else None. A switch from outside the app has no owner of BloomGauge's and no target."""
    drain = (obs.get('controller') or {}).get('drain') or {}
    if 'switching' not in ((phase or {}).get('expired') or []):
        return None
    if drain.get('owner') not in OWN_DRAINS:
        return None
    return models(drain.get('target')) or None


def verifying(local, now):
    """A new session the coordinator is still verifying (guardian_budget.gate's 'verifying')."""
    started = local.get('startedAt')
    return bool(
        local.get('running')
        and finite(started)
        and 0 <= now - started < VERIFY_GRACE_SECONDS
        and (
            local.get('connection') != 'online'
            or local.get('authorized') is not True
            or 'verifying' in (local.get('lifecycle'), local.get('modelSwitch'))
        )
    )


def draining(local):
    return bool(
        local.get('running') and 'draining' in (local.get('lifecycle'), local.get('modelSwitch'))
    )


def load_failed(local):
    """This session's last load failed and its model isn't warm (manager.loaded's failure)."""
    error = local.get('loadError') or {}
    started = local.get('startedAt')
    return bool(
        error.get('model')
        and finite(error.get('at'))
        and not (finite(started) and error['at'] < started)
        and not covers(local.get('warm'), error['model'])
    )


def owed(command, now):
    """A start BloomGauge owes (manager.ManagerControl.stopped): 'owed_start' while its own
    command's stop is recent (STOPPED_WINDOW_SECONDS from the latest hold, STOPPED_OWED_SECONDS
    at most), 'gave_up' once a start that had to wait is given up (or it stopped again after its
    start), else None."""
    at, held = command.get('at'), command.get('heldAt')
    if not finite(at) or now < at:
        return None
    if command.get('gaveUp') is True or command.get('restarted') is True:
        return 'gave_up'
    anchor = max(at, held) if finite(held) else at
    if now - anchor > STOPPED_WINDOW_SECONDS or now - at > STOPPED_OWED_SECONDS:
        return 'gave_up' if finite(held) else None
    return 'owed_start'


def offline_sub(obs, now):
    """Why Darkbloom isn't running: 'disabled' (its agent is disabled: a stop G1 hasn't named
    yet), 'owed_start' or 'gave_up' (BloomGauge's own command left it stopped), 'agent_unloaded'
    (enabled, not loaded: a relaunch failed), 'unknown' (launchctl couldn't tell) or
    'relaunching' (enabled and loaded, nobody's stop: Darkbloom's watchdog should relaunch it)."""
    c = obs.get('controller') or {}
    if c.get('disabled') is True:
        return 'disabled'
    due = owed(c.get('lastCommand') or {}, now)
    if due:
        return due
    if finite(c.get('unloadedSince')):
        return 'agent_unloaded'
    if c.get('disabled') is None:
        return 'unknown'
    return 'relaunching'


def lone_job(verdict, local, stall, now):
    """The verdict's 'earning' rests on one small paid job in a young session
    (LONE_JOB_SESSION_SECONDS): its only credit since the session started, at most
    LONE_JOB_MAX_MICRO_USD and LONE_JOB_MAX_TOKENS. Not on a shared account (its credits can't be
    told apart)."""
    verdict, local, stall = verdict or {}, local or {}, stall or {}
    started, credits = local.get('startedAt'), stall.get('sessionCredits') or {}
    last = verdict.get('lastJobAt')
    return bool(
        verdict.get('code') == 'earning'
        and verdict.get('accountShared') is not True
        and finite(started)
        and 0 <= now - started < LONE_JOB_SESSION_SECONDS
        and credits.get('count') == 1
        and finite(credits.get('microUsd'))
        and credits['microUsd'] <= LONE_JOB_MAX_MICRO_USD
        and finite(credits.get('tokens'))
        and credits['tokens'] <= LONE_JOB_MAX_TOKENS
        and finite(last)
        and last >= started
    )


def stall_state(verdict, local, obs, now, lone=False):
    """A suspected or confirmed stall (§3), or None. Suspected: the verdict's base_only for
    STALL_SUSPECT_SECONDS awake while demand held or Macs like this one got work, and at least
    STALL_DUE_JOBS were due at this Mac's own share; or H1's never-served session (warm and
    authorized that long with demand for its model, shared accounts too). Confirmed: past
    STALL_CONFIRM_SECONDS with persistence (a test request brought no job within
    PROBE_VERIFY_SECONDS, peers busy PEERS_PERSIST_SECONDS, or runtimeVerified false), so a thin
    model is never restarted on silence alone; H1's session also needs the model's demand per
    warm provider at SESSION_RESTART_PRESSURE (the stall ladder's restart gate), else it is only
    probed. Never on battery (the Mac is about to sleep). `lone`: the session's only job is a
    lone small one (lone_job), which H1's rule doesn't count. b53: both times are the runtime's
    stall.suspectSeconds / confirmSeconds when longer (the model's normal quiet, as live's ladder
    scales its own: stall_recovery.quiet_seconds)."""
    s, net, host = obs.get('stall') or {}, obs.get('network') or {}, obs.get('host') or {}
    if verdict.get('onBattery') is True or host.get('onBattery') is True:
        return None
    if (verdict.get('drought') or {}).get('active') is True:
        return None  # b53: a class drought is no repair's (the Manager's move or a notice)
    demand, peers = verdict.get('demand') or {}, verdict.get('peers') or {}
    minutes = verdict.get('minutes')
    trigger = quiet = since = None
    # b53: the runtime's scaled times for the model's normal quiet; never below today's.
    scaled = lambda key: s[key] if finite(s.get(key)) else 0  # noqa: E731
    suspect = max(STALL_SUSPECT_SECONDS, scaled('suspectSeconds'))
    confirm = max(STALL_CONFIRM_SECONDS, scaled('confirmSeconds'))
    if (
        verdict.get('code') == 'base_only'
        and finite(minutes)
        and minutes * MINUTE >= suspect
        and (demand.get('held') is True or peers.get('busy') is True)
        and finite(s.get('dueJobs'))
        and s['dueJobs'] >= STALL_DUE_JOBS
    ):
        trigger, quiet, since = 'verdict', minutes * MINUTE, verdict.get('since')
    elif (
        (s.get('sessionJobs') == 0 or (lone and s.get('sessionJobs') == 1))
        and finite(s.get('sessionWarmSeconds'))
        and s['sessionWarmSeconds'] >= suspect
        and s.get('demandPresent') is True
        and local.get('warm')
        and local.get('authorized') is True
    ):
        trigger, quiet, since = 'session', s['sessionWarmSeconds'], local.get('startedAt')
    if trigger is None or quiet > QUIET_LIMIT_SECONDS:
        return None
    probe, job = s.get('lastProbeAt'), verdict.get('lastJobAt')
    answered = s.get('jobAfterProbe') is True or (finite(job) and finite(probe) and job > probe)
    probed = bool(
        finite(probe)
        and not (finite(since) and probe < since)
        and now - probe >= PROBE_VERIFY_SECONDS
        and not answered
    )
    peers_long = peers.get('busy') is True and (peers.get('quietSeconds') or 0) >= (
        PEERS_PERSIST_SECONDS
    )
    persist = probed or peers_long or net.get('runtimeVerified') is False
    pressure = s.get('demandPressure')
    thin = trigger == 'session' and not (
        finite(pressure) and pressure >= SESSION_RESTART_PRESSURE
    )
    confirmed = quiet >= confirm and persist and not thin
    return {
        'state': 'stall_confirmed' if confirmed else 'stall_suspected',
        'link': None,
        'sub': trigger,
    }


def assess(desired, obs, now):
    """Health now (§3): {state, link, sub}. Only G3's verdict says a Mac earns; the local chain
    (guardian_verdict.chain_link) names a broken link before the verdict catches up ('dark') and
    never declares health. States: asleep, paused, unknown (sub: the stale input), outage,
    updating, offline (sub: offline_sub), closed (sub: who closed it), not_eligible (link),
    dark (link), resting, earning, stall_suspected / stall_confirmed (sub: the trigger),
    ready_idle."""
    verdict, local = obs.get('verdict'), obs.get('local')
    host = obs.get('host') or {}

    def done(state, link=None, sub=None):
        return {'state': state, 'link': link, 'sub': sub}

    if (verdict or {}).get('code') == 'asleep' or host.get('awake') is False:
        return done('asleep')
    if desired.get('run') is False:
        return done('paused', sub='stopped')
    if desired.get('run') is None:
        return done('unknown', sub='stale_scope')
    if obs.get('stale'):
        return done('unknown', sub=obs['stale'][0].split('.', 1)[1])
    code, said = verdict['code'], verdict.get('reasons') or []
    if code == 'paused':
        return done('paused', sub='verdict')
    if update_window(obs, now) or 'darkbloom_updating' in said:
        return done('updating')
    if not local.get('running'):
        # Before an outage: a stopped provider can't reconnect when it ends (Review A2).
        return done('offline', link='provider_offline', sub=offline_sub(obs, now))
    held = outage(obs)
    if held or 'network_outage' in said:
        return done('outage', sub=(held or {}).get('scope') or 'network')
    if local.get('admissionClosed') or local.get('drainedIdle'):
        owner = ((obs.get('controller') or {}).get('drain') or {}).get('owner') or 'unknown'
        return done('closed', link='drained', sub=owner)
    link = local.get('chainLink')
    # Darkbloom 0.9.18: base rewards stopped on macOS < 27 or without App Attest (G3's
    # base_outside reason). With no broken link to name, not_eligible is Darkbloom's rule, not
    # this Mac's: no restart and no notice for it; the request-side checks below still run.
    base_rule = next((r for r in said if r in BASE_OUTSIDE_REASONS), None)
    if code == 'not_eligible':
        seen = verdict.get('link')
        if seen == 'model_not_loaded' and local.get('warm') and link and link != seen:
            seen = link  # loaded again since G3 read it (its reading is up to 150 s old)
        seen = seen or link or 'unknown'
        if seen == 'unknown' and (obs.get('network') or {}).get('runtimeVerified') is False:
            seen = 'runtime'
        if not (base_rule and seen == 'unknown'):
            return done('not_eligible', link=seen)
    if link in DARK_LINKS:
        if link == 'model_not_loaded' and desired.get('resting') and not load_failed(local):
            return done('resting', link=link)
        return done('dark', link=link)
    lone = lone_job(verdict, local, obs.get('stall'), now)
    if code == 'earning' and not lone:
        return done('earning')
    stalled = stall_state(verdict, local, obs, now, lone)
    if stalled:
        return stalled
    if lone:
        return done('ready_idle', sub='lone_job')
    if code == 'base_only':
        drought = (verdict.get('drought') or {}).get('active') is True
        return done('ready_idle', sub='drought' if drought else 'base_only')
    if code == 'unknown':
        if 'switching' in said:
            return done('unknown', sub='switching')
        if 'autopilot_changing' in said:  # Darkbloom Autopilot swapping models: no work by design
            return done('unknown', sub='autopilot_changing')
        return done('ready_idle', sub=said[0] if said else 'waiting')
    if base_rule:
        return done('ready_idle', sub=base_rule)
    return done('unknown', sub='verdict_' + code)  # 'offline' while Darkbloom runs: a lag


# ---- in-between states (§4) ----------------------------------------------------------------------


def normal_mem(mem):
    """A deep copy of G11's memory with every key present; a missing or damaged part starts
    empty. {v, at, cause, clocks {key: first seen}, episode {since, causes {cause: first
    seen}, taken [{action, cause, at, outcome, who}], healthySince}, ended {end, causes, taken}
    (the episode that ended last, for REJOIN_SECONDS), probation, virtual {decision, by, cause,
    at, superseded} (the would-act in flight), shadow [{action, cause, at, by, target, rung,
    outcome, logOnly}] (G11's own would-acts nobody carried out, a day: its hypothetical
    attempts), failed {cause: {rung, at}}, told {cause: at}, reloads {selection key: at},
    probedAt, purgedAt}."""
    m = copy.deepcopy(mem) if isinstance(mem, dict) else {}

    def times(d):
        return {str(k): v for k, v in d.items() if finite(v)} if isinstance(d, dict) else {}

    def at(key):
        return m.get(key) if finite(m.get(key)) else None

    def rungs(ep):
        return [
            t
            for t in ep.get('taken') or []
            if isinstance(t, dict) and finite(t.get('at')) and t.get('action') in REPAIRS
        ][-TAKEN_KEPT:]

    ep = m.get('episode')
    if isinstance(ep, dict) and finite(ep.get('since')):
        ep = {
            'since': ep['since'],
            'causes': times(ep.get('causes')),
            'taken': rungs(ep),
            'healthySince': ep.get('healthySince') if finite(ep.get('healthySince')) else None,
        }
    else:
        ep = None
    ended = m.get('ended')
    if isinstance(ended, dict) and finite(ended.get('end')):
        ended = {'end': ended['end'], 'causes': times(ended.get('causes')), 'taken': rungs(ended)}
    else:
        ended = None
    probation = m.get('probation')
    if not (
        isinstance(probation, dict)
        and finite(probation.get('at'))
        and finite(probation.get('by'))
        and probation.get('action') in REPAIRS
    ):
        probation = None
    virtual = m.get('virtual')
    if not (
        isinstance(virtual, dict)
        and isinstance(virtual.get('decision'), dict)
        and finite(virtual.get('by'))
    ):
        virtual = None
    else:
        decided = virtual['decision']
        began = virtual.get('at')
        if not finite(began):  # memory from before the counterfactual: its window's start
            began = virtual['by'] - VERIFY.get(decided.get('action'), (0,))[0]
        virtual = {
            'decision': decided,
            'by': virtual['by'],
            'cause': virtual.get('cause'),
            'at': began,
            'superseded': virtual.get('superseded') is True,
        }
    shadow = [
        {
            'action': s['action'],
            'cause': s.get('cause') if isinstance(s.get('cause'), str) else None,
            'at': s['at'],
            'by': s['by'],
            'target': models(s.get('target')) or None,
            'rung': s.get('rung') if type(s.get('rung')) is int else None,
            'outcome': s.get('outcome') if s.get('outcome') in OUTCOMES else None,
            'logOnly': s.get('logOnly') is True,
        }
        for s in m.get('shadow') or []
        if isinstance(s, dict)
        and s.get('action') in REPAIRS
        and finite(s.get('at'))
        and finite(s.get('by'))
    ][-SHADOW_KEPT:]
    failed = m.get('failed') if isinstance(m.get('failed'), dict) else {}
    return {
        'v': MEM_VERSION,
        'at': at('at'),
        'cause': m.get('cause') if isinstance(m.get('cause'), str) else None,
        'clocks': times(m.get('clocks')),
        'episode': ep,
        'ended': ended,
        'probation': probation,
        'virtual': virtual,
        'shadow': shadow,
        'failed': {
            str(k): {'rung': f.get('rung'), 'at': f['at']}
            for k, f in failed.items()
            if isinstance(f, dict) and finite(f.get('at'))
        },
        'told': times(m.get('told')),
        'reloads': times(m.get('reloads')),
        'probedAt': at('probedAt'),
        'purgedAt': at('purgedAt'),
    }


def loading(local, desired):
    """A model is being loaded and the selection isn't warm yet (manager.provider_busy 'loading',
    a startup preload, a load transition, or MLX memory >= LOADING_ACTIVE_GB with nothing warm)."""
    want = desired.get('selection') or local.get('models') or []
    warm = local.get('warm') or []
    if covers(warm, want):
        return False
    gb = local.get('mlxActiveGB')
    return bool(
        local.get('preloadPending')
        or local.get('loadTransition')
        or local.get('busy') == 'loading'
        or (finite(gb) and gb >= LOADING_ACTIVE_GB and not warm)
    )


def phases(desired, obs, health, mem, now):
    """(phase, mem'): the in-between state in force (§4) and its absolute deadline.
    phase = {name, since, deadline, open, expired: [names past their deadline], darkSince,
    stuckDue (when a stuck stop may be told: manager.stuck's grace)}. The
    first open phase in PHASES order is in force (open: no deadline, or before it); with none
    open, the first expired one names the cause (PHASE_CAUSE). Deadlines come from daemon-state
    and the live loop's own times where they exist (started_at, the drain record, the load
    error, unloaded_since, bootstrap_at), so after a relaunch they re-derive; the rest from
    first-seen clocks in mem, which restart when a phase ends (at worst one window late)."""
    mem = normal_mem(mem)
    mem['at'] = now
    for key, keep in (('told', NOTIFY_SECONDS), ('reloads', RELOAD_GAP_SECONDS)):
        mem[key] = {k: t for k, t in mem[key].items() if 0 <= now - t < keep}
    mem['failed'] = {k: f for k, f in mem['failed'].items() if 0 <= now - f['at'] < DAY}
    mem['shadow'] = [s for s in mem['shadow'] if now - s['at'] < SHADOW_SECONDS]
    clocks, used = mem['clocks'], set()

    def clock(key, anchor=None):
        used.add(key)
        if key not in clocks:
            ok = finite(anchor) and anchor <= now + SKEW_SECONDS
            clocks[key] = anchor if ok else now
        return clocks[key]

    local = obs.get('local') or {}
    c = obs.get('controller') or {}
    net = obs.get('network') or {}
    state, sub = health.get('state'), health.get('sub')
    found = {}
    if state == 'asleep':
        found['asleep'] = (None, None)
    # BloomGauge's launch or a wake (ManagerControl.clock_tick: a control-tick gap over
    # WAKE_GAP_SECONDS). G11's own step gaps say nothing: its thread may skip steps (§1 rule 5).
    woke = c.get('observedSince')
    if finite(woke) and 0 <= now - woke < OBSERVE_SECONDS:
        found['waking'] = (woke, woke + OBSERVE_SECONDS)
    held, ended = outage(obs), net.get('ended') or {}
    episode = mem.get('episode') or {}
    if not local.get('running'):
        pass  # a stopped provider can't reconnect when a problem ends: it isn't waited out (A2)
    elif held:
        found['outage'] = (held['since'], None)
    elif (
        finite(ended.get('end'))
        and finite(episode.get('since'))
        and episode['since'] < ended['end']
    ):
        # A dark spell that began before the problem ended gets the watchdog's window from its
        # end, plus this install's jitter (ManagerControl.outage_wait), to come back by itself.
        jitter = net.get('jitter') if finite(net.get('jitter')) and net['jitter'] > 0 else 0
        due = ended['end'] + OUTAGE_AFTER_SECONDS + jitter
        if now < due:
            found['outage'] = (ended['end'], due)
    window = update_window(obs, now)
    if window:
        found['updating'] = window
    if local.get('running') and state not in ('asleep', 'paused'):
        started = local.get('startedAt')
        drain = c.get('drain') or {}
        if local.get('lifecycle') == 'draining':
            since = clock('draining', drain.get('since'))
            found['draining'] = (since, since + DRAIN_TIMEOUT_SECONDS + DRAIN_SLACK_SECONDS)
        elif local.get('modelSwitch') in SWITCH_ACTIVE:
            since = clock('switching')
            found['switching'] = (since, since + SWITCH_SECONDS)
        if state == 'closed':
            since = clock('closed', drain.get('closedAt'))
            found['closed'] = (since, since if sub in OWN_DRAINS else since + STUCK_GRACE_SECONDS)
        if (
            finite(started)
            and 0 <= now - started < STARTING_SECONDS
            and local.get('connection') != 'online'
        ):
            found['starting'] = (started, started + STARTING_SECONDS)
        if verifying(local, now):
            found['verifying'] = (started, started + VERIFY_GRACE_SECONDS)
        if loading(local, desired):
            since = clock('loading')
            p90 = (obs.get('history') or {}).get('loadP90Seconds')
            p90 = p90 if finite(p90) and p90 > 0 else 0
            found['loading'] = (since, since + max(LOADING_MIN_SECONDS, LOADING_P90_FACTOR * p90))
        error = local.get('loadError') or {}
        if (
            error.get('memory') is True
            and finite(error.get('at'))
            and not (finite(started) and error['at'] < started)
            and not local.get('warm')
            and local.get('purgeCovers') is not True
        ):
            found['memory_wait'] = (error['at'], error['at'] + MEMORY_WAIT_SECONDS)
    if state == 'offline':
        if sub == 'relaunching':
            since = clock('relaunching', local.get('seenAt'))
            found['relaunching'] = (since, since + RELAUNCH_WAIT_SECONDS)
        elif sub == 'agent_unloaded':
            since, boot = c['unloadedSince'], c.get('bootstrapAt')
            retry = finite(boot) and boot >= since
            found['agent_unloaded'] = (
                since,
                boot + UNLOADED_RETRY_SECONDS if retry else since + STOPPED_GRACE_SECONDS,
            )
        elif sub == 'owed_start':
            since = clock('owed', local.get('seenAt'))
            found['owed_start'] = (since, since + STOPPED_GRACE_SECONDS)
    if state == 'resting':
        found['resting'] = (clock('resting'), None)
    stuck_due = None
    if desired.get('run') is False and desired.get('stuck'):
        # A stop whose drain timed out (G1's stuck) is told once STUCK_GRACE_SECONDS passed
        # since BloomGauge first saw it closed, and at once after BloomGauge's own Stop when
        # Darkbloom says its drain timed out (manager.stuck, §4 'closed'): Darkbloom's own
        # background drains (a self-update) replace the process right after they finish, and
        # the last daemon-state of a stop that ended normally (yours too) reads as closed for
        # a few seconds.
        drain = c.get('drain') or {}
        since = clock('stuck', drain.get('closedAt'))
        now_due = drain.get('owner') == 'stop' and local.get('lifecycle') == 'timedout'
        stuck_due = since + (0 if now_due else STUCK_GRACE_SECONDS)
    dark = clock('dark:' + health['link']) if state == 'dark' else None
    mem['clocks'] = {k: t for k, t in clocks.items() if k in used}
    ordered = [(name,) + found[name] for name in PHASES if name in found]
    current = [p for p in ordered if p[2] is None or now < p[2]]
    expired = [p[0] for p in ordered if p[2] is not None and now >= p[2]]
    name, since, deadline = (current or ordered or [(None, None, None)])[0]
    return {
        'name': name,
        'since': since,
        'deadline': deadline,
        'open': bool(current),
        'expired': expired,
        'darkSince': dark,
        'stuckDue': stuck_due,
    }, mem


# ---- the track record and scoring (§5) -----------------------------------------------------------


def track_record(attempts, now):
    """{'cause|action': {n, fixed, failed24h, lastFailAt}} over TRACK_SECONDS from attempts
    [{cause, action, at, outcome}]: 'worse' (base before, none after) counts as two failures,
    'unknown' (asleep, paused, an outage) not at all. estimate() adds the priors."""
    rows = [clean(a, ATTEMPT_SPEC) for a in attempts or [] if isinstance(a, dict)]
    rows = sorted(
        (r for r in rows if r and r.get('cause') and r.get('action') and finite(r.get('at'))),
        key=lambda r: (r['at'], r['cause'], r['action']),
    )
    out = {}
    for r in rows:
        outcome = r.get('outcome')
        if not finite(now) or not 0 <= now - r['at'] <= TRACK_SECONDS or outcome not in OUTCOMES:
            continue
        if outcome == 'unknown':
            continue
        entry = out.setdefault(
            r['cause'] + '|' + r['action'],
            {'n': 0, 'fixed': 0, 'failed24h': 0, 'lastFailAt': None},
        )
        if outcome == 'fixed':
            entry['n'] += 1
            entry['fixed'] += 1
            continue
        weight = 2 if outcome == 'worse' else 1
        entry['n'] += weight
        if now - r['at'] <= FAILED_TWICE_SECONDS:
            entry['failed24h'] += weight
        entry['lastFailAt'] = r['at']
    return out


def estimate(record, cause, action):
    """P(fix | cause, action) = (alpha + fixed) / (alpha + beta + n), with PRIORS' (alpha, beta)."""
    alpha, beta = PRIORS.get((cause, action), DEFAULT_PRIOR)
    entry = (record or {}).get(cause + '|' + action) or {}
    fixed, n = entry.get('fixed') or 0, entry.get('n') or 0
    return round((alpha + fixed) / (alpha + beta + n), 3)


def benefit(cause, health, first, now):
    """(B, when it grows): the dark minutes a fix avoids over 2 h (BENEFIT), and for a cause
    that grows with age the time it matures (None once mature or never)."""
    if cause == 'stall':
        young, old = BENEFIT['stall']
        return (old if health.get('state') == 'stall_confirmed' else young), None
    if cause in MATURE_SECONDS:
        young, old = BENEFIT[cause]
        mature = first + MATURE_SECONDS[cause]
        return (old, None) if now >= mature else (young, mature)
    return NEVER_CLEARS_MINUTES, None


def cost_of(action, obs):
    """An action's cost in dark-minute equivalents (COSTS; a restart's from this Mac's own
    restarts, RESTART_MINUTES without them, plus the FAIL_RISK of FAIL_MINUTES dark)."""
    if action == 'restart':
        minutes = (obs.get('history') or {}).get('restartMinutes')
        minutes = minutes if finite(minutes) and minutes >= 0 else RESTART_MINUTES
        return round(minutes + FAIL_RISK * FAIL_MINUTES, 1)
    return COSTS.get(action, 0.0)


def score(action, cause, health, obs, first, record, now):
    """(p, B, cost, ev, matures): EV = P(fix) x B - cost."""
    p = estimate(record, cause, action)
    b, mature = benefit(cause, health, first, now)
    cost = cost_of(action, obs)
    return p, b, cost, round(p * b - cost, 1), mature


# ---- live actions and probation (§6) -------------------------------------------------------------


def open_episode(mem, at):
    mem['episode'] = {'since': at, 'causes': {}, 'taken': [], 'healthySince': None}
    return mem['episode']


def rejoin(mem, ep, cause, now):
    """`cause` came back within REJOIN_SECONDS of the end of the episode that last ended, with
    it among that episode's causes: the two are one episode, so the rungs it took count again
    (one restart per cause per episode holds across a lock-out that outlasts the restart). The
    cause's own clock stays this episode's: its evidence is gathered again."""
    ended = mem.get('ended')
    if not ended or not cause or not finite(now):
        return
    if not 0 <= now - ended['end'] <= REJOIN_SECONDS:
        mem['ended'] = None if now - ended['end'] > REJOIN_SECONDS else ended
        return
    if cause in ended['causes']:
        ep['taken'] = (ended['taken'] + ep['taken'])[-TAKEN_KEPT:]
        mem['ended'] = None


def who_cause(who):
    return WHO_CAUSE.get(who) if isinstance(who, str) else None


def settle(mem, probation, outcome, now, out=None):
    """A probation ends with `outcome`: the rung taken gets it, a failure is remembered for the
    next episode's escalation, and `out` (the decision) carries it for WP2's verify row."""
    if out is not None:
        out['verified'] = {
            'action': probation['action'],
            'cause': probation.get('cause'),
            'at': probation['at'],
            'outcome': outcome,
        }
    ep = mem.get('episode')
    for t in reversed((ep or {}).get('taken') or []):
        if t.get('action') == probation['action'] and t.get('at') == probation['at']:
            t['outcome'] = outcome
            break
    if outcome in FAILED and probation.get('cause') and isinstance(probation.get('rung'), int):
        mem['failed'][probation['cause']] = {'rung': probation['rung'], 'at': now}
    mem['probation'] = None


def supersede(mem):
    """Live acted otherwise while a would-act was in flight: plan() ends it as 'unknown' (it
    still counts as attempted: the episode's rung and G11's copy of the budget keep it)."""
    if mem.get('virtual'):
        mem['virtual']['superseded'] = True


def forget(ep, attempt):
    """Take the hypothetical rung `attempt` out of an episode (live carried out the same act)."""
    if ep:
        ep['taken'] = [
            t
            for t in ep.get('taken') or []
            if not (
                t.get('hypothetical')
                and t.get('at') == attempt['at']
                and t.get('action') == attempt['action']
            )
        ]


def paired(mem, row, action):
    """The hypothetical attempt (G11's would-act nobody carried out) that live's repair `row`
    carried out: the latest of the same class and target (either may have none) whose verify
    window `row` falls in (a step's skew before it allowed: the sim's actuator stamps its row
    with the decision's time), else None."""
    target = models(row.get('target'))
    for s in reversed(mem.get('shadow') or []):
        if ACTION_CLASS.get(s['action']) != ACTION_CLASS.get(action):
            continue
        if s.get('target') and target and s['target'] != target:
            continue
        if s['at'] - SKEW_SECONDS <= row['at'] <= s['by']:
            return s
    return None


def absorb(mem, live, cause, obs, now):
    """mem' with the live actions since the last step folded in (WP2's cursors over
    guardian_decisions and opt_events; WP3's actuator reports G11's own the same way). A repair
    becomes a real rung of its cause (the row's, the one its `who` names, else `cause`, this
    step's) with a probation that plan() judges; a newer one supersedes an open probation
    ('unknown'). A repair that carries out one of G11's own would-acts inside its verify window
    (the same class and target) takes that hypothetical attempt's place: G11's cause, live's
    real outcome, live's budget. Any other supersedes the would-act in flight. A notice counts as
    told. Your own actions end the probation and the episode, the manager's voluntary moves the
    probation; neither is a rung (they are 'excluded')."""
    mem = normal_mem(mem)
    rows = [clean(r, LIVE_SPEC) for r in live or [] if isinstance(r, dict)]
    rows = sorted(
        (r for r in rows if r and finite(r.get('at')) and r.get('action') in LIVE_ACTIONS),
        key=lambda r: (r['at'], r['action']),
    )
    verdict = obs.get('verdict') or {}
    s = obs.get('stall') or {}
    for r in rows:
        kind = r.get('kind') if r.get('kind') in LIVE_KINDS else 'recovery'
        if kind == 'manual':
            supersede(mem)
            mem.update(probation=None, episode=None, ended=None)
            continue
        if kind == 'voluntary' or r['action'] == 'switch':
            supersede(mem)
            mem.update(probation=None)
            continue
        why = r.get('cause') or who_cause(r.get('who')) or cause or mem.get('cause')
        if r['action'] == 'notify':
            if why:
                mem['told'][why] = r['at']
            continue
        if r['action'] == 'purge':
            mem['purgedAt'] = r['at']
            continue
        action = r['action']
        purged = mem.get('purgedAt')
        if action == 'reload' and finite(purged) and 0 <= r['at'] - purged <= PURGE_PAIR_SECONDS:
            action = 'purge_reload'
        attempt = paired(mem, r, action)
        if attempt is not None:
            # G11's would-act, carried out by live (or the sim's actuator): it is no longer
            # hypothetical, and live's budget counts it now.
            mem['shadow'] = [x for x in mem['shadow'] if x is not attempt]
            forget(mem.get('episode'), attempt)
            forget(mem.get('ended'), attempt)
            virtual = mem.get('virtual')
            if virtual and virtual['at'] == attempt['at']:
                mem['virtual'] = None
            why = attempt.get('cause') or why
        else:
            supersede(mem)
        ep = mem.get('episode') or open_episode(mem, r['at'])
        if mem.get('probation'):
            settle(mem, mem['probation'], 'unknown', now)
        ladder = LADDERS.get(why) or ()
        ep['taken'] = (
            ep['taken']
            + [
                {
                    'action': action,
                    'cause': why,
                    'at': r['at'],
                    'outcome': None,
                    'who': r.get('who'),
                }
            ]
        )[-TAKEN_KEPT:]
        if why:
            ep['causes'].setdefault(why, r['at'])
            rejoin(mem, ep, why, r['at'])
        seconds, expect = VERIFY[action]
        mem['probation'] = {
            'action': action,
            'cause': why,
            'target': r.get('target'),
            'at': r['at'],
            'by': r['at'] + seconds,
            'expect': expect,
            'rung': ladder.index(action) if action in ladder else None,
            'basePaid': verdict.get('code') == 'base_only' and not verdict.get('accountShared'),
            'jobs': s.get('sessionJobs'),
            'who': r.get('who'),
        }
        if action in ('reload', 'purge_reload'):
            mem['reloads'][selection_key(r.get('target')) or '?'] = r['at']
        if action == 'probe':
            mem['probedAt'] = r['at']
    return mem


def judge(probation, obs, health, now):
    """A probation's outcome: 'fixed', 'not_fixed', 'worse' (base before, none after), 'unknown'
    (asleep, paused, an outage or an update in its window: no evidence), or None while open. The
    verify windows (VERIFY): a bootstrap running, a reload or start warm (a start running within
    RUNNING_BY_SECONDS; a load error on the target fails it at once), a probe answered by a job,
    a restart running, then warm, then base-paid (and a job while demand holds, and always for a
    stall)."""
    state = health.get('state')
    if state in ('asleep', 'paused', 'outage', 'updating'):
        return 'unknown'
    age = now - probation['at']
    local, verdict = obs.get('local') or {}, obs.get('verdict') or {}
    s = obs.get('stall') or {}
    target = probation.get('target') or []
    warm = local.get('warm') or []
    loaded = bool(local.get('running') and warm and (covers(warm, target) or not target))
    shared = verdict.get('accountShared') is True
    job = verdict.get('lastJobAt')
    # Another Mac's jobs are never this Mac's (Review A5): on a shared account only this Mac's
    # own served requests count.
    job_after = not shared and finite(job) and job > probation['at']
    jobs, before = s.get('sessionJobs'), probation.get('jobs')
    expect = probation.get('expect')
    window = VERIFY[probation['action']][0]
    if expect == 'running':
        if local.get('running'):
            return 'fixed'
        return 'not_fixed' if age >= window else None
    if expect == 'job':
        if (
            s.get('jobAfterProbe') is True
            or job_after
            or (finite(jobs) and finite(before) and jobs > before)
        ):
            return 'fixed'
        return 'not_fixed' if age >= window else None
    if expect == 'warm':
        if loaded:
            return 'fixed'
        error = local.get('loadError') or {}
        if (
            finite(error.get('at'))
            and error['at'] >= probation['at']
            and set(error.get('model') or []) & set(target)
        ):
            return 'not_fixed'
        if (
            probation['action'] == 'start'
            and age >= RUNNING_BY_SECONDS
            and not local.get('running')
        ):
            return 'not_fixed'
        return 'not_fixed' if age >= window else None
    started = local.get('startedAt')
    new = bool(
        local.get('running') and finite(started) and started >= probation['at'] - SKEW_SECONDS
    )
    if job_after or (new and finite(jobs) and jobs > 0):
        return 'fixed'
    if age >= RUNNING_BY_SECONDS and not new:
        return 'not_fixed'
    if age >= WARM_BY_SECONDS and not loaded:
        return 'not_fixed'
    base = verdict.get('lastBaseAt')
    if shared:
        # Another Mac's base reward proves nothing here (Review A5): this Mac's own readiness.
        paid = loaded and local.get('authorized') is True and state not in ('not_eligible', 'dark')
    else:
        paid = finite(base) and base > probation['at']
    # A stall is work missing while the Mac is paid base (or ready, on a shared account): base or
    # readiness after its restart proves nothing, only work does. Its demand is why it was
    # restarted, whether or not this step's verdict still reads it.
    demand = (verdict.get('demand') or {}).get('held') is True or probation.get('cause') == 'stall'
    if paid and not demand and state not in STALL_STATES:
        return 'fixed'
    if age >= BASE_BY_SECONDS and not paid:
        return 'worse' if probation.get('basePaid') else 'not_fixed'
    return 'not_fixed' if age >= window else None


def checkpoint(probation, now):
    """When a probation is next judged: its window's end, or a restart's next checkpoint."""
    at, by = probation['at'], probation['by']
    if probation.get('expect') == 'earning':
        for t in (at + RUNNING_BY_SECONDS, at + WARM_BY_SECONDS, at + BASE_BY_SECONDS):
            if now < t < by:
                return t
    return by


# ---- the plan (§6) -------------------------------------------------------------------------------


def expire(health, phase, obs):
    """Health once an in-between state is past its deadline (§4): a drain, or a switch's, that
    hasn't ended counts as a closed admission, closed(owner), whatever the verdict still says."""
    if health.get('state') in ('closed', 'asleep', 'paused', 'unknown', 'offline', 'outage'):
        return health
    expired = (phase or {}).get('expired') or []
    if 'draining' not in expired and 'switching' not in expired:
        return health
    owner = ((obs.get('controller') or {}).get('drain') or {}).get('owner') or 'unknown'
    return {'state': 'closed', 'link': 'drained', 'sub': owner}


def cause_of(desired, obs, health, phase):
    """The cause the ladder works on, or None: the assessed link or state, else the cause an
    expired in-between state names (PHASE_CAUSE)."""
    state, link, sub = health.get('state'), health.get('link'), health.get('sub')
    expired = (phase or {}).get('expired') or []
    cause = None
    if state in ('not_eligible', 'dark'):
        cause = LINK_CAUSE.get(link)
    elif state in STALL_STATES:
        cause = 'stall'
    elif state == 'closed':
        cause = 'closed'
    elif state == 'offline':
        cause = OFFLINE_CAUSE.get(sub)
        if sub == 'relaunching' and 'relaunching' in expired:
            cause = 'unexplained_stop'
    if cause == 'model_not_loaded' and 'memory_wait' in expired:
        # Refused for memory, and it still doesn't fit: the hog is named. Once it fits again
        # (the other app quit) it is an unloaded model like any other, though Darkbloom keeps
        # reporting that old refusal until a load succeeds.
        if (obs.get('local') or {}).get('memoryFits') is not True:
            cause = 'memory'
    if cause is None and state not in QUIET_STATES + ('asleep', 'unknown', 'offline'):
        cause = next((PHASE_CAUSE[n] for n in expired if n in PHASE_CAUSE), None)
    return cause


def health_codes(health, desired=None):
    state, link, sub = health.get('state'), health.get('link'), health.get('sub')
    codes = ['health.%s' % state]
    if link:
        codes.append('link.' + link)
    if sub:
        family = {
            'offline': 'offline.',
            'closed': 'owner.',
            'unknown': 'inputs.',
            'paused': 'paused.',
            'outage': 'outage.',
            'ready_idle': 'verdict.',
            'stall_suspected': 'trigger.',
            'stall_confirmed': 'trigger.',
        }.get(state, 'sub.')
        codes.append(family + sub)
    return codes + list((desired or {}).get('reasons') or [])


def blank(health, phase):
    return {
        'version': PLAN_VERSION,
        'action': 'none',
        'target': None,
        'reasons': [],
        'health': health.get('state'),
        'link': health.get('link'),
        'cause': None,
        'phase': phase.get('name'),
        'deadline': None,
        'verify': None,
        'cost': 0.0,
        'ev': None,
        'blocked': [],
        'grounds': None,
        'rung': None,
        'repeat': False,
        'logOnly': False,
        'verified': None,
        'next': None,
    }


def say(out, action, *codes, **fields):
    """The decision `out` with `action`, the reason codes (decisive first) and any fields."""
    out['action'] = action
    out['reasons'] = unique(list(codes) + out['reasons'])
    out.update(fields)
    return out


def told(mem, cause, now):
    at = mem['told'].get(cause)
    return finite(at) and 0 <= now - at < NOTIFY_SECONDS


def notice(out, mem, cause, now, codes, rung=None):
    """A notice for a cause only you can fix, once per cause per NOTIFY_SECONDS (a would-notice
    counts as told too, so the log never repeats it)."""
    mem['told'][cause] = now
    seconds, expect = VERIFY['notify']
    return say(
        out,
        'notify',
        'notify.' + cause,
        *codes,
        cause=cause,
        rung=rung,
        verify={'by': now + seconds, 'expect': expect},
        cost=COSTS['notify'],
    )


def restart_taken(ep, cause):
    """The episode's restart that holds `cause`'s restart rung, or None: any restart in it
    (ONE_RESTART_PER_EPISODE), else one for this cause (ONE_RESTART_PER_CAUSE). Real or
    hypothetical: G11's own would-restart counts as attempted."""
    for t in reversed(ep.get('taken') or []):
        if t.get('action') != 'restart':
            continue
        if ONE_RESTART_PER_EPISODE or (ONE_RESTART_PER_CAUSE and t.get('cause') == cause):
            return t
    return None


def spent(ep, cause, action):
    """Why this episode can't use the rung again, or None: one restart per episode (or per
    cause), an owed start once per cause; a rung that failed, unless an attempt of its class
    for this cause worked since (a reload that loaded the model after a purge + reload that
    didn't: the model loads, so a later unload in the episode is reloaded again); a retried
    rung (bootstrap) never."""
    if action == 'restart' and restart_taken(ep, cause):
        return 'ladder.cause_held'
    mine = [t for t in ep.get('taken') or [] if t.get('cause') == cause]
    if not any(t.get('action') == action for t in mine):
        return None
    if action == 'start':
        return 'ladder.cause_held'
    if action in RETRY_RUNGS:
        return None
    kind = ACTION_CLASS.get(action)
    judged = [
        t
        for t in mine
        if ACTION_CLASS.get(t.get('action')) == kind and t.get('outcome') in FAILED + ('fixed',)
    ]
    if judged and judged[-1]['outcome'] in FAILED:
        return 'ladder.failed'
    return None


def told_since(mem, restart, now):
    """A notice (of any cause, G11's or live's) at or after the episode's restart `restart`,
    within NOTIFY_SECONDS: the "then a notice" of one restart per episode."""
    if not restart or not finite(restart.get('at')):
        return False
    return any(
        finite(t) and t >= restart['at'] and 0 <= now - t < NOTIFY_SECONDS
        for t in mem['told'].values()
    )


def failed_in(ep, cause, action):
    return any(
        t.get('cause') == cause and t.get('action') == action and t.get('outcome') in FAILED
        for t in ep.get('taken') or []
    )


def failed_twice(record, cause, action):
    entry = (record or {}).get(cause + '|' + action) or {}
    return (entry.get('failed24h') or 0) >= 2


def escalated(mem, ep, cause, now):
    """The rung this episode starts at: one past a rung of this cause that failed within the
    hour before it began (Autopilot-style escalation, principles §2.2), else 0."""
    f = mem['failed'].get(cause) or {}
    if (
        isinstance(f.get('rung'), int)
        and finite(f.get('at'))
        and f['at'] < ep['since']
        and 0 <= now - f['at'] < ESCALATE_SECONDS
    ):
        return min(f['rung'] + 1, len(LADDERS[cause]) - 1)
    return 0


def precondition(action, cause, desired, obs, health, mem, limits, now, phase=None):
    """'pre.*' when `action`'s own preconditions (§5, beyond `desired`) fail now, else None.
    `phase` (phases()) tells a stuck switch (W4), whose restart goes to its own target."""
    local, c, s = obs.get('local') or {}, obs.get('controller') or {}, obs.get('stall') or {}
    limits = limits or {}
    pilot_probe = action == 'probe' and desired.get('autopilotProbe') is True
    if (
        action in MODEL_COMMANDS
        and not (desired.get('modelCommands') and desired.get('keepWarm'))
        and not pilot_probe  # a test request to the loaded model: live's under Autopilot
    ):
        return 'pre.no_model_commands'
    if action in ('reload', 'purge_reload'):
        want = desired.get('selection')
        error = local.get('loadError') or {}
        if not local.get('running'):
            return 'pre.not_running'
        if local.get('admissionClosed') or local.get('drainedIdle'):
            return 'pre.admission_closed'
        if local.get('connection') != 'online':
            return 'pre.offline'
        if not want or local.get('models') != want:
            return 'pre.selection'
        if covers(local.get('warm'), want):
            return 'pre.warm'
        if local.get('busy') == 'loading':
            return 'pre.loading'
        if local.get('endpointUsable') is False:
            return 'pre.endpoint'
        refused = bool(
            error.get('memory') is True
            and finite(error.get('at'))
            and 0 <= now - error['at'] < REFUSAL_FRESH_SECONDS
            and not load_failed_before(local)
        )
        if action == 'reload':
            last = mem['reloads'].get(selection_key(want) or '?')
            if finite(last) and 0 <= now - last < RELOAD_GAP_SECONDS:
                return 'pre.recent'
            if local.get('memoryFits') is False or refused:
                return 'pre.memory'  # the same load would be refused again: purge first
            return None
        if local.get('purgeCovers') is not True:
            return 'pre.no_cache'
        if limits.get('purgeAllowed') is not True:
            return 'pre.purge_not_allowed'
        return None
    if action == 'probe':
        last = [t for t in (mem.get('probedAt'), s.get('lastProbeAt')) if finite(t)]
        if s.get('probeReady') is not True:
            return 'pre.no_key'
        if not local.get('warm'):
            return 'pre.not_warm'
        if local.get('authorized') is not True:
            return 'pre.not_authorized'
        gap = (
            AUTOPILOT_PROBE_GAP_SECONDS
            if desired.get('autopilotProbe') and desired.get('autopilotPolicy') == 'owns'
            else PROBE_GAP_SECONDS
        )
        if last and 0 <= now - max(last) < gap:
            return 'pre.recent'
        return None
    if action in ('restart', 'start'):
        if not target_for(action, cause, desired, obs, phase):
            return 'pre.no_target'
        if action == 'restart' and cause == 'not_eligible' and not routing_lost(obs, now):
            return 'pre.no_evidence'
        if action == 'restart' and cause == 'closed' and health.get('sub') not in OWN_DRAINS:
            # A stop, or a drain that isn't BloomGauge's (Review A1); a switch from outside the
            # app (Terminal): told only, never restarted (W4).
            return 'pre.not_own'
        if c.get('disabled') is True:
            return 'pre.disabled'
        if action == 'start' and c.get('disabled') is None:
            return 'pre.agent_unknown'
        return None
    if action == 'bootstrap':
        if not desired.get('repairs'):
            return 'pre.no_repairs'
        if c.get('plist') is False:
            return 'pre.no_plist'
        if c.get('disabled') is not False:
            return 'pre.disabled' if c.get('disabled') else 'pre.agent_unknown'
        return None
    return None


def routing_lost(obs, now):
    """Evidence that Darkbloom's routing lost this Mac while every link it can see holds (the
    stall rule's persistence, §3): Macs like it busy for PEERS_PERSIST_SECONDS, or a test request
    in this session brought no job within PROBE_VERIFY_SECONDS."""
    v, s = obs.get('verdict') or {}, obs.get('stall') or {}
    peers = v.get('peers') or {}
    quiet = peers.get('quietSeconds')
    if peers.get('busy') is True and finite(quiet) and quiet >= PEERS_PERSIST_SECONDS:
        return True
    probe, job = s.get('lastProbeAt'), v.get('lastJobAt')
    started = (obs.get('local') or {}).get('startedAt')
    answered = s.get('jobAfterProbe') is True or (finite(job) and finite(probe) and job > probe)
    return bool(
        finite(probe)
        and not (finite(started) and probe < started)
        and now - probe >= PROBE_VERIFY_SECONDS
        and not answered
    )


def load_failed_before(local):
    """The load error is from before this session (a start since then retries it)."""
    error, started = local.get('loadError') or {}, local.get('startedAt')
    return finite(error.get('at')) and finite(started) and error['at'] < started


def target_for(action, cause, desired, obs, phase=None):
    """What an action loads: reloads and probes the serving selection; a restart for a session
    cause (SESSION_CAUSES) renews the serving selection under the manager; a restart of a switch
    BloomGauge started that got stuck goes to that switch's target (W4: the pick, never the home
    model); a start or any other restart brings back the restore target (Manual: provider.toml's
    saved list)."""
    if action in ('bootstrap', 'notify', 'none', 'wait'):
        return None
    if action == 'probe':
        return (obs.get('stall') or {}).get('model') or desired.get('selection')
    if action in ('reload', 'purge_reload'):
        return desired.get('selection')
    if desired.get('scope') == 'manager' and action == 'restart' and cause in SESSION_CAUSES:
        return desired.get('selection') or desired.get('restore')
    if action == 'restart' and cause == 'closed':
        switched = switch_target(obs, phase)
        if switched:
            return switched
    command = (obs.get('controller') or {}).get('lastCommand') or {}
    return desired.get('restore') or desired.get('selection') or command.get('target')


def drain_open(local, phase):
    """Darkbloom is draining and the drain's deadline (§4) hasn't passed."""
    expired = (phase or {}).get('expired') or []
    return draining(local) and 'draining' not in expired and 'switching' not in expired


def gate(action, desired, obs, now, phase=None):
    """'gate.*' when a never-act gate (guardian_budget.gate's, from the observation) holds
    `action`, else None. The request Darkbloom is working on holds every repair and notice first
    (gate.busy, as live's guardian_check and stall ladder do). A start or a bootstrap isn't held
    by an outage (a stopped provider can't reconnect when it ends, Review A2), and a notice only
    by sleep, a stop or a request in flight. A drain holds until its deadline; past it, it counts
    as a closed admission (expire()). An outage outranks B30's update wave (WILT-CROSSCHECK §5.4:
    a coordinator restart near an update is the network's, not the update's, so the decision
    names it)."""
    local, host = obs.get('local') or {}, obs.get('host') or {}
    if host.get('awake') is False or (obs.get('verdict') or {}).get('code') == 'asleep':
        return 'gate.asleep'
    if desired.get('run') is False:
        return 'gate.stopped'
    if (
        action in MODEL_COMMANDS
        and (desired.get('autopilot') or local.get('autopilot') is True)
        and not (action == 'probe' and desired.get('autopilotProbe') is True)
    ):
        return 'gate.autopilot'
    busy = busy_held(action, obs, now)
    if busy:
        return busy
    if action == 'notify':
        return None
    if update_window(obs, now):
        return 'gate.updating'
    if action in UPDATE_CHECK_HOLDS and update_check(obs, now) is not None:
        return 'gate.update'
    if action not in ('start', 'bootstrap') and outage(obs):
        return 'gate.outage'
    if action in UPDATE_WAVE_HOLDS and update_wave(obs, now) is not None:
        return 'gate.update_wave'
    if action in ('start', 'bootstrap'):
        return None
    if drain_open(local, phase):
        return 'gate.draining'
    if verifying(local, now):
        return 'gate.verifying'
    return None


def allowance(action, cause, limits, now):
    """(code, how) of the restart budget for `action` (RestartBudget's caps, never overridden):
    how None (clear), 'pass' (the hourly cap, passed once an hour by a Mac that is down),
    'wait' (it clears later) or 'skip' (quarantine: the next rung, a notice). A stall restart
    gets no pass (BK Main, Sep 29: G4's original rule); an owed start waits out a quarantine and
    is given up at 6 h."""
    limits = limits or {}
    if action == 'purge_reload':
        at, left = limits.get('purgeAt'), limits.get('purgesLeft')
        if finite(at) and now < at:
            return 'budget.purge_gap', 'wait'
        if finite(left) and left <= 0:
            return 'budget.purge_cap', 'wait'
        return None, None
    if action not in RESTART_CLASS:
        return None, None
    if not limits:
        return 'budget.unknown', 'wait'
    if limits.get('quarantine') is True:
        return 'budget.quarantine', 'wait' if action == 'start' else 'skip'
    day, hour = limits.get('dayLeft'), limits.get('hourLeft')
    if not finite(day) or not finite(hour):
        return 'budget.unknown', 'wait'
    if day <= 0:
        return 'budget.day_cap', 'wait'
    passed = None
    if hour <= 0:
        if cause == 'stall' or limits.get('downPass') is not True:
            return 'budget.hour_cap', 'wait'
        passed = 'budget.down_pass'
    retry = limits.get('retryAt')
    if finite(retry) and now < retry:
        return 'budget.backoff', 'wait'
    return (passed, 'pass') if passed else (None, None)


def dark_due(health, phase, now, cause=None):
    """While only the local chain says a link is broken (the verdict hasn't caught up), when
    that confirms itself (DARK_CONFIRM_SECONDS after the link broke); else None. An in-between
    state that expired naming the cause has confirmed it already."""
    phase = phase or {}
    if any(PHASE_CAUSE.get(n) == cause for n in phase.get('expired') or []):
        return None
    dark = phase.get('darkSince')
    if health.get('state') == 'dark' and finite(dark) and now < dark + DARK_CONFIRM_SECONDS:
        return dark + DARK_CONFIRM_SECONDS
    return None


def restart_grounds(cause, obs, health, phase, first, now):
    """(grounds, None) when a restart may go (I11: liveness, a closed admission of BloomGauge's
    or yours, an expired deadline, or a confirmed stall), else (None, the time it may, if known).
    A readiness link alone never restarts: a dark link waits for the verdict or
    DARK_CONFIRM_SECONDS; trust and coordinator_offline wait out their MATURE_SECONDS."""
    state = health.get('state')
    if cause == 'closed':
        return ('closed_own', None) if health.get('sub') in OWN_DRAINS else (None, None)
    if cause == 'stall':
        return ('stall_confirmed', None) if state == 'stall_confirmed' else (None, None)
    if cause == 'runtime' and (obs.get('network') or {}).get('runtimeVerified') is False:
        return 'liveness', None
    if state == 'not_eligible':
        return 'deadline', None  # Darkbloom's own: MISSED_EPOCHS epochs without a base reward
    if any(PHASE_CAUSE.get(n) == cause for n in (phase or {}).get('expired') or []):
        return 'deadline', None
    if cause in MATURE_SECONDS and now >= first + MATURE_SECONDS[cause]:
        return 'deadline', None
    dark = (phase or {}).get('darkSince')
    if state == 'dark' and finite(dark):
        due = dark + DARK_CONFIRM_SECONDS
        return ('deadline', None) if now >= due else (None, due)
    return None, None


def repeatable(decision, desired, obs, health, phase, mem, limits, now):
    """A would-act repeats inside its verify window only while it is still allowed as it was:
    the scope still lets G11 send it, no gate holds it, its preconditions and the budget still
    clear, and it would still go to the same target."""
    action, cause = decision.get('action'), decision.get('cause')
    if action not in REPAIRS:
        return False
    if action in MODEL_COMMANDS and (
        desired.get('autopilot') or not (desired.get('modelCommands') and desired.get('keepWarm'))
    ):
        return False
    if action == 'bootstrap' and not desired.get('repairs'):
        return False
    if gate(action, desired, obs, now, phase) or demand_gate(action, cause, obs, health):
        return False
    if precondition(action, cause, desired, obs, health, mem, limits, now, phase):
        return False
    if allowance(action, cause, limits, now)[1] in ('wait', 'skip'):
        return False
    return decision.get('target') == target_for(action, cause, desired, obs, phase)


def act(out, mem, action, cause, rung, target, cost, ev, grounds, codes, now):
    """Decide `action`. In the shadow it is a would-act, and it counts as a hypothetical
    attempt (the shadow counterfactual rule, §6): its rung is taken in G11's episode, a
    restart-class act or a purge is charged to G11's own copy of the budget (shadow_limits,
    never the live RestartBudget), and it is held as `virtual`, so the same decision repeats
    (repeat=True) for its verify window instead of piling up. plan() judges it when the window
    ends (hypothetical()). An actuator's (or live's) row for the same act, inside the window,
    makes it real through absorb()."""
    seconds, expect = VERIFY[action]
    log_only = bool(action == 'start' and cause == 'unexplained_stop')
    if log_only:
        codes = ['offline.unexplained_stop'] + list(codes)
    say(
        out,
        action,
        *codes,
        target=target,
        cause=cause,
        rung=rung,
        cost=cost,
        ev=ev,
        grounds=grounds,
        verify={'by': now + seconds, 'expect': expect},
        deadline=now + seconds,
        logOnly=log_only,
    )
    held = copy.deepcopy(out)
    held['verified'] = None
    mem['virtual'] = {
        'decision': held,
        'by': now + seconds,
        'cause': cause,
        'at': now,
        'superseded': False,
    }
    attempt = {
        'action': action,
        'cause': cause,
        'at': now,
        'by': now + seconds,
        'target': models(target) or None,
        'rung': rung - 1 if isinstance(rung, int) else None,
        'outcome': None,
        'logOnly': log_only,
    }
    mem['shadow'] = (mem['shadow'] + [attempt])[-SHADOW_KEPT:]
    ep = mem.get('episode') or open_episode(mem, now)
    rung_taken = {
        'action': action,
        'cause': cause,
        'at': now,
        'outcome': None,
        'who': 'g11',
        'hypothetical': True,
    }
    ep['taken'] = (ep['taken'] + [rung_taken])[-TAKEN_KEPT:]
    return out


def shadow_limits(limits, mem, now, skip=None):
    """G11's own copy of the restart budget: live's caps (RestartBudget.snapshot() through
    guardian_budget.caps(), an input) less G11's hypothetical attempts, the would-acts nobody
    carried out (mem['shadow']; `skip`: the one starting then, while it repeats). Restart-class
    acts count against the hour and the day, a purge against the purge gap and the hour's
    purges. Pure, on a copy: the live budget is never touched. A log-only act is never
    charged (it is never sent)."""
    if not isinstance(limits, dict) or not limits:
        return limits
    own = [
        s
        for s in (mem or {}).get('shadow') or []
        if not s.get('logOnly') and s['at'] != skip and 0 <= now - s['at'] < SHADOW_SECONDS
    ]
    out = dict(limits)
    restarts = [s['at'] for s in own if s['action'] in RESTART_CLASS]
    if restarts:
        if finite(out.get('hourLeft')):
            out['hourLeft'] = out['hourLeft'] - sum(1 for t in restarts if now - t < HOUR)
        if finite(out.get('dayLeft')):
            out['dayLeft'] = out['dayLeft'] - len(restarts)
    purges = [s['at'] for s in own if s['action'] == 'purge_reload' and now - s['at'] < HOUR]
    if purges:
        if finite(out.get('purgesLeft')):
            out['purgesLeft'] = out['purgesLeft'] - len(purges)
        gap = max(purges) + PURGE_GAP_SECONDS
        if now < gap:
            at = out.get('purgeAt')
            out['purgeAt'] = max(at, gap) if finite(at) else gap
    return out


def conclude(mem, outcome, now, out=None):
    """The would-act in flight ends with `outcome`: its hypothetical attempt and its episode
    rung get it, a failure is remembered for the next episode's escalation (as a real rung's),
    and `out` (the decision) carries it as `verified` with hypothetical=True for WP2's row."""
    virtual = mem.get('virtual')
    mem['virtual'] = None
    if not virtual:
        return
    action, at, why = virtual['decision'].get('action'), virtual['at'], virtual.get('cause')
    rung = None
    for s in mem['shadow']:
        if s['at'] == at and s['action'] == action:
            s['outcome'] = outcome
            rung = s.get('rung')
    for ep in (mem.get('episode'), mem.get('ended')):
        for t in (ep or {}).get('taken') or []:
            if t.get('hypothetical') and t.get('at') == at and t.get('action') == action:
                t['outcome'] = outcome
    if outcome in FAILED and why and isinstance(rung, int):
        mem['failed'][why] = {'rung': rung, 'at': now}
    if out is not None and out.get('verified') is None:
        out['verified'] = {
            'action': action,
            'cause': why,
            'at': at,
            'outcome': outcome,
            'hypothetical': True,
        }


def hypothetical(virtual, desired, obs, health, phase, mem, limits, cause, now):
    """The outcome of the would-act in flight, or None while it holds (it repeats). G11 didn't
    act, so live's own state is the evidence: live acted otherwise meanwhile (superseded),
    asleep, paused, an outage or an update: 'unknown'; the problem gone (earning, ready,
    resting): 'fixed'; another cause, or the would-act no longer allowed as it was: 'unknown';
    its verify window over and the problem still there: 'not_fixed', attempted and didn't help,
    so the ladder goes on to its next rung or a notice, exactly as after a real attempt."""
    state = health.get('state')
    if virtual.get('superseded') or state in ('asleep', 'paused', 'outage', 'updating'):
        return 'unknown'
    if state in HEALTHY:
        return 'fixed'
    if cause != virtual.get('cause'):
        return 'unknown'
    if now >= virtual['by']:
        return 'not_fixed'
    own = shadow_limits(limits, mem, now, skip=virtual['at'])
    if not repeatable(virtual['decision'], desired, obs, health, phase, mem, own, now):
        return 'unknown'
    return None


def ladder(desired, obs, health, phase, mem, limits, record, now, out, cause, extra=(), only=None):
    """(6): walk the cause's rungs, cheapest first. A rung is passed over (blocked, with its
    code) when this episode spent it, it failed twice for this cause in 24 h, its own
    preconditions fail, the budget quarantines it, or its EV isn't positive once the cause is
    mature; the first that remains is taken. A never-act gate, a budget wait, a cause still
    maturing or a restart without grounds make the plan wait instead. With no rung left: notify
    once per cause per 6 h, then wait. `only`: the rungs allowed here (Autopilot: the probe)."""
    state = health.get('state')
    codes = list(extra) + health_codes(health, desired)
    for name in (phase or {}).get('expired') or []:
        if PHASE_CAUSE.get(name) == cause:
            codes.append('phase.%s.expired' % name)
    if cause is None:
        return say(out, 'wait', *codes), mem
    out['cause'] = cause
    ep = mem.get('episode') or open_episode(mem, now)
    first = ep['causes'].setdefault(cause, now)
    rejoin(mem, ep, cause, now)
    started = (obs.get('local') or {}).get('startedAt')
    if cause in MATURE_SECONDS and finite(started) and 0 <= first - started < VERIFY_GRACE_SECONDS:
        first = started  # seen broken early in a session: broken since it began (never trusted)
    if cause == 'not_eligible':
        settled = outage_settling(obs, mem, now)
        if settled is not None:
            # W3: G3 still counts the outage's epochs as missed: no notice (nor restart) until
            # the first settlement after the Mac was whole again.
            return say(
                out, 'wait', 'ladder.await_verdict', 'outage.settling', *codes, deadline=settled
            ), mem
    rungs = tuple(r for r in rungs_for(cause) if only is None or r in only)
    start = escalated(mem, ep, cause, now)
    scored = []
    shared = None  # another cause's restart that spent this cause's restart rung
    for i, action in enumerate(rungs):
        n = 'ladder.rung_%d' % (i + 1)
        skip = 'ladder.escalated' if i < start else spent(ep, cause, action)
        if skip == 'ladder.cause_held' and action == 'restart':
            held_by = restart_taken(ep, cause)
            shared = held_by if held_by and held_by.get('cause') != cause else None
        if not skip and failed_twice(record, cause, action):
            skip = 'ladder.failed_twice'
        if skip:
            out['blocked'].append([action, skip])
            continue
        if action == 'notify':
            if told(mem, cause, now) or told_since(mem, shared, now):
                out['blocked'].append([action, 'ladder.told'])
                continue
            serving, due = serving_gate(action, cause, obs, ep, now)
            if serving:
                # Beta 54: live's ladder sends no hold notice while it waits for OpenRouter.
                then = {'deadline': due, 'next': action} if due is not None else {}
                return say(
                    out, 'wait', SERVING_GATE, serving, *codes, n, *scored, rung=i + 1, **then
                ), mem
            if busy_held(action, obs, now):
                # Darkbloom is working on a request: no notice that it isn't earning (live's
                # ladder sends none either); it goes once the request ends or the cap lets go.
                return say(out, 'wait', 'gate.busy', *codes, n, *scored, rung=i + 1), mem
            if shared is not None:
                # The notice stands in for the restart another cause already spent: it goes
                # when that restart would have (a stall once confirmed), never sooner.
                grounds, due = restart_grounds(cause, obs, health, phase, first, now)
                if not grounds:
                    wait = 'ladder.unconfirmed' if cause == 'stall' else 'ladder.await_verdict'
                    return say(out, 'wait', wait, *codes, n, *scored, rung=i + 1, deadline=due), mem
            due = dark_due(health, phase, now, cause)
            if due is not None:
                codes = ['ladder.await_verdict'] + codes + [n] + scored
                return say(out, 'wait', *codes, rung=i + 1, deadline=due), mem
            return notice(out, mem, cause, now, codes + [n] + scored, rung=i + 1), mem
        if action in RETRY_RUNGS and failed_in(ep, cause, action) and 'notify' in rungs:
            if not told(mem, cause, now):
                # A retried rung that failed once: say so now, then keep retrying.
                j = rungs.index('notify') + 1
                return notice(out, mem, cause, now, codes + ['ladder.rung_%d' % j], rung=j), mem
        pre = precondition(action, cause, desired, obs, health, mem, limits, now, phase)
        if pre:
            out['blocked'].append([action, pre])
            continue
        held = gate(action, desired, obs, now, phase)
        if held:
            # An update's hold has no phase of its own (a test request may still go): the
            # decision names it, so the row shows why the restart waits (W2).
            fields = {'phase': UPDATE_GATES[held]} if held in UPDATE_GATES else {}
            return say(out, 'wait', held, *codes, n, *scored, rung=i + 1, **fields), mem
        demand = demand_gate(action, cause, obs, health)
        if demand:
            # W8: the ladder's demand reading holds the restart; asked again every step.
            return say(out, 'wait', DEMAND_GATE, demand, *codes, n, *scored, rung=i + 1), mem
        serving, due = serving_gate(action, cause, obs, ep, now)
        if serving:
            # Beta 54: OpenRouter steers requests away from this model; live's ladder waits too.
            then = {'deadline': due, 'next': action} if due is not None else {}
            return say(
                out, 'wait', SERVING_GATE, serving, *codes, n, *scored, rung=i + 1, **then
            ), mem
        budget, how = allowance(action, cause, limits, now)
        if how == 'skip':
            out['blocked'].append([action, budget])
            continue
        if how == 'wait':
            retry = (limits or {}).get('retryAt') if budget == 'budget.backoff' else None
            if budget == 'budget.quarantine':
                # An owed start waits out a quarantine; at 6 h it is given up and told once.
                command = (obs.get('controller') or {}).get('lastCommand') or {}
                retry = command['at'] + STOPPED_OWED_SECONDS if finite(command.get('at')) else None
            then = action if finite(retry) and budget == 'budget.backoff' else None
            return say(
                out, 'wait', budget, *codes, n, *scored, rung=i + 1, deadline=retry, next=then
            ), mem
        p, b, cost, ev, mature = score(action, cause, health, obs, first, record, now)
        scored += ['track.%s=%.3f' % (action, p), 'ev.%s=%.1f' % (action, ev)]
        if ev <= 0:
            if mature is not None:
                return say(
                    out, 'wait', 'ladder.maturing', *codes, n, *scored, deadline=mature, next=action
                ), mem
            if cause == 'stall' and state == 'stall_suspected':
                return say(out, 'wait', 'ladder.unconfirmed', *codes, n, *scored), mem
            out['blocked'].append([action, 'ev.negative'])
            continue
        grounds = None
        if action == 'restart':
            grounds, due = restart_grounds(cause, obs, health, phase, first, now)
            if not grounds:
                codes = ['ladder.await_verdict'] + codes + [n] + scored
                then = action if finite(due) else None
                return say(out, 'wait', *codes, rung=i + 1, deadline=due, next=then), mem
        if how == 'pass':
            scored.append(budget)
        target = target_for(action, cause, desired, obs, phase)
        codes = codes + [n] + scored
        return act(out, mem, action, cause, i + 1, target, cost, ev, grounds, codes, now), mem
    return say(out, 'wait', 'ladder.exhausted', *codes, *scored), mem


def rungs_for(cause):
    """The cause's ladder (LADDERS); an unexplained stop only tells unless UNEXPLAINED_START
    is 'log' (open question 2)."""
    if cause == 'unexplained_stop' and UNEXPLAINED_START != 'log':
        return ('notify',)
    return LADDERS[cause]


def track_episode(mem, health, cause, now):
    """An episode opens with a problem and closes after EPISODE_END_SECONDS of earning-ready;
    asleep, paused and unknown neither open nor close one. The same cause back within
    REJOIN_SECONDS of the close rejoins it (rejoin)."""
    state = health.get('state')
    ep = mem.get('episode')
    if state in HEALTHY:
        if ep:
            if not finite(ep.get('healthySince')):
                ep['healthySince'] = now
            elif now - ep['healthySince'] >= EPISODE_END_SECONDS:
                mem['episode'] = None
                if ep['causes']:  # kept for REJOIN_SECONDS from when the problem cleared
                    mem['ended'] = {
                        'end': ep['healthySince'],
                        'causes': dict(ep['causes']),
                        'taken': list(ep['taken']),
                    }
        return
    if state in ('asleep', 'paused', 'unknown'):
        return
    ep = ep or open_episode(mem, now)
    ep['healthySince'] = None
    if cause:
        ep['causes'].setdefault(cause, now)
        rejoin(mem, ep, cause, now)


def limited(desired, obs, health, phase, mem, limits, record, now, out, cause):
    """Autopilot, Keep this Mac earning off, a legacy strategy, or Manual holding its choice:
    no model command. The launch agent is still loaded again after a failed relaunch where G1
    allows repairs; Autopilot with nothing loaded is told once; otherwise nothing."""
    why = next(
        (
            code
            for code in desired.get('reasons') or []
            if code
            in (
                'desire.autopilot',
                'desire.legacy',
                'desire.keep_off',
                'desire.selection_unknown',
                'desire.list_3plus',
                'desire.serving_mismatch',
            )
        ),
        'desire.keep_off',
    )
    state, local = health.get('state'), obs.get('local') or {}
    if desired.get('repairs') and cause == 'agent_unloaded':
        if phase.get('open'):
            name = phase['name']
            gates = ['gate.' + name] if name in EXTERNAL_PHASES else []
            then = projected(desired, obs, health, phase, mem, limits, record, [why])
            return say(
                out,
                'wait',
                'phase.%s.open' % name,
                *gates,
                why,
                *health_codes(health, desired),
                cause=cause,
                deadline=phase.get('deadline'),
                next=then,
            ), mem
        return ladder(desired, obs, health, phase, mem, limits, record, now, out, cause, [why])
    if (
        desired.get('autopilot')
        and state in ('dark', 'not_eligible')
        and health.get('link') == 'model_not_loaded'
        and local.get('running')
        and dark_due(health, phase, now, 'model_not_loaded') is None
        and not told(mem, 'autopilot_unloaded', now)
    ):
        codes = [why] + health_codes(health, desired) + ['ladder.rung_1']
        return notice(out, mem, 'autopilot_unloaded', now, codes, rung=1), mem
    if desired.get('autopilotProbe') and cause == 'stall' and state in STALL_STATES:
        # Live's test request under Autopilot (Guardian.unstick): the stall ladder's probe only.
        if phase.get('open') and phase.get('name') != 'resting':
            name = phase['name']
            gates = ['gate.' + name] if name in EXTERNAL_PHASES else []
            return say(out, 'wait', 'phase.%s.open' % name, *gates, why,
                       *health_codes(health, desired), cause=cause,
                       deadline=phase.get('deadline')), mem  # fmt: skip
        return ladder(
            desired, obs, health, phase, mem, limits, record, now, out, cause, [why], ('probe',)
        )
    return say(out, 'none', why, *health_codes(health, desired)), mem


def projected(desired, obs, health, phase, mem, limits, record, extra=()):
    """The repair the ladder would take at an open in-between state's deadline if nothing else
    changed, else None (a decision's `next`, review S4: live acting before G11's own deadline is
    timing). The state is taken as ended there, as phases() would find it; pure, on a copy of
    mem."""
    when = phase.get('deadline')
    if not finite(when):
        return None
    ended = [phase.get('name')] + [n for n in phase.get('expired') or [] if n != phase.get('name')]
    past = dict(phase, name=None, open=False, since=None, deadline=None, expired=ended)
    after = expire(health, past, obs)
    cause = cause_of(desired, obs, after, past)
    if cause is None or after.get('state') in QUIET_STATES:
        return None
    decision, _ = ladder(
        desired, obs, after, past, normal_mem(mem), limits, record, when, blank(after, past), cause,
        extra,
    )  # fmt: skip
    return decision['action'] if decision['action'] in REPAIRS else None


def plan(desired, obs, health, phase, mem, limits, record, now):
    """(decision, mem'): at most one repair, or none, wait or notify, for this step (§6). Pure:
    equal arguments give an equal decision, a JSON round trip of the arguments changes nothing,
    and no argument is modified. In order: (1) a user action owns the moment: none; asleep:
    none; stopped (your stop or Pause, Darkbloom's schedule, a stuck stop): none, or one notice
    for a stuck stop once manager.stuck's grace passed; unknown inputs: wait. (2) The action in
    flight is judged first (I8): wait for it, or credit or debit its rung. A would-act inside
    its verify window repeats; then it is judged as a hypothetical attempt (hypothetical()) and
    the plan goes on from its outcome. (3) Autopilot, Keep this Mac earning off, a legacy
    strategy or Manual holding its choice: the launch agent only. (4) Earning, ready, resting
    or paused: none. (5) An in-between state before its deadline: wait for it (the window after
    an outage lets a local reload through, W3). (6) The cause's ladder (ladder())."""
    desired = desired if isinstance(desired, dict) else {}
    obs = obs if isinstance(obs, dict) else {}
    health = health if isinstance(health, dict) else {}
    phase = phase if isinstance(phase, dict) else {}
    record = record if isinstance(record, dict) else {}
    mem = normal_mem(mem)
    live_limits = limits
    limits = shadow_limits(live_limits, mem, now)
    out = blank(health, phase)
    state = health.get('state')
    cause = cause_of(desired, obs, health, phase)
    mem['cause'] = cause
    if desired.get('defer'):
        # A user action owns the moment (often live's own command in flight): a would-act in
        # flight stays open, so the live row that follows can carry it out (absorb()).
        return say(out, 'none', 'desire.defer', 'defer.' + desired['defer']), mem
    if state == 'asleep':
        if mem.get('probation'):
            settle(mem, mem['probation'], 'unknown', now, out)
        conclude(mem, 'unknown', now, out)
        return say(out, 'none', 'health.asleep'), mem
    if desired.get('run') is False:
        if mem.get('probation'):
            settle(mem, mem['probation'], 'unknown', now, out)
        conclude(mem, 'unknown', now, out)
        mem.update(episode=None, ended=None)
        codes = list(desired.get('reasons') or [])
        if desired.get('stuck') and not obs.get('stale') and not told(mem, 'stuck_stop', now):
            due = phase.get('stuckDue')
            if (obs.get('local') or {}).get('running') is not True:
                pass  # G1's scope is a tick older: the process it saw stuck has exited since
            elif finite(due) and now < due:
                return say(
                    out, 'none', *codes, 'health.paused', 'phase.closed.open', deadline=due
                ), mem
            else:
                return notice(
                    out, mem, 'stuck_stop', now, codes + ['health.paused'], rung=1
                ), mem
        return say(out, 'none', *codes, 'health.paused'), mem
    stale = list(obs.get('stale') or [])
    if desired.get('run') is None:
        stale.insert(0, 'inputs.stale_scope')
    if stale:
        return say(out, 'wait', *stale), mem
    if mem.get('virtual') and mem['virtual'].get('superseded'):
        conclude(mem, 'unknown', now, out)  # live acted otherwise meanwhile
    track_episode(mem, health, cause, now)
    probation = mem.get('probation')
    if probation:
        outcome = judge(probation, obs, health, now)
        if outcome is None:
            return say(
                out,
                'wait',
                'phase.probation.open',
                *health_codes(health, desired),
                phase='probation',
                deadline=checkpoint(probation, now),
                cause=probation.get('cause'),
            ), mem
        settle(mem, probation, outcome, now, out)
        why = probation.get('cause')
        if (
            outcome in FAILED
            and probation['action'] in RETRY_RUNGS
            and desired.get('repairs')
            and 'notify' in LADDERS.get(why, ())
            and not told(mem, why, now)
        ):
            # A retried rung (bootstrap) that failed: say so now, then keep retrying (§5).
            codes = health_codes(health, desired) + ['ladder.rung_%d' % len(LADDERS[why])]
            return notice(out, mem, why, now, codes, rung=len(LADDERS[why])), mem
    virtual = mem.get('virtual')
    if virtual:
        outcome = hypothetical(virtual, desired, obs, health, phase, mem, live_limits, cause, now)
        if outcome is None:
            again = copy.deepcopy(virtual['decision'])
            again.update(repeat=True, verified=out['verified'])
            return again, mem
        conclude(mem, outcome, now, out)
    if desired.get('autopilot') or not desired.get('keepWarm'):
        return limited(desired, obs, health, phase, mem, limits, record, now, out, cause)
    if phase.get('open') and phase.get('name') != 'resting':
        name = phase['name']
        if after_outage(obs, phase) and state not in QUIET_STATES:
            # W3: the problem ended; its window holds restarts (spread across the fleet), not a
            # local reload of the model Darkbloom idle-unloaded meanwhile. Tried on a copy, so
            # any other rung leaves G11's memory as the wait below would.
            trial, after = ladder(
                desired, obs, health, phase, normal_mem(mem), limits, record, now,
                copy.deepcopy(out), cause,
            )  # fmt: skip
            if trial['action'] in AFTER_OUTAGE_RUNGS:
                held = (after.get('virtual') or {}).get('decision') or {}
                for d in (trial, held):  # the repeats read as the first decision
                    d['reasons'] = unique(d.get('reasons', []) + ['phase.outage.open'])
                    d['reasons'] = unique(d['reasons'] + ['outage.ended'])
                    d['phase'] = name
                return trial, after
        gates = ['gate.' + name] if name in EXTERNAL_PHASES else []
        return say(
            out,
            'wait',
            'phase.%s.open' % name,
            *gates,
            *health_codes(health, desired),
            cause=cause,
            deadline=phase.get('deadline'),
            next=projected(desired, obs, health, phase, mem, limits, record),
        ), mem
    if state in QUIET_STATES:
        return say(out, 'none', *health_codes(health, desired)), mem
    return ladder(desired, obs, health, phase, mem, limits, record, now, out, cause)


# ---- the whole step, replay and invariants -------------------------------------------------------


def step(inputs, mem=None):
    """One pure step from the gathered inputs: (decision, mem', args). args are plan()'s
    arguments, what WP2 logs as a row's inputs: plan(**args) gives the decision again."""
    inputs = inputs if isinstance(inputs, dict) else {}
    now = inputs.get('now')
    desired = desire(inputs)
    obs = observe(inputs)
    health = assess(desired, obs, now)
    phase, mem = phases(desired, obs, health, mem, now)
    health = expire(health, phase, obs)
    mem = absorb(mem, inputs.get('live'), cause_of(desired, obs, health, phase), obs, now)
    args = {
        'desired': desired,
        'obs': obs,
        'health': health,
        'phase': phase,
        'mem': mem,
        'limits': clean(inputs.get('limits'), SPEC['limits']),
        'record': track_record(inputs.get('attempts'), now),
        'now': now,
    }
    decision, mem = plan(**args)
    return decision, mem, args


def decision_key(decision):
    """What makes a decision new for the log: (action, target, phase, first reason). WP2 writes
    a row when it changes and counts repeats otherwise."""
    reasons = decision.get('reasons') or [None]
    target = decision.get('target')
    return [
        decision.get('action'),
        selection_key(target) or target,
        decision.get('phase'),
        reasons[0],
    ]


def replay(rows):
    """[(index, logged, replayed)] for every row plan() doesn't reproduce; [] when all replay. A
    row is {'inputs': plan()'s arguments, 'decision': ...} or {'step': step()'s inputs, 'mem':
    ..., 'decision': ...}, each part a dict or JSON text (as stored)."""

    def load(value):
        return json.loads(value) if isinstance(value, str) else value

    bad = []
    for i, row in enumerate(rows or []):
        row = load(row)
        want = load(row.get('decision'))
        if 'step' in row:
            got = step(load(row['step']), load(row.get('mem')))[0]
        else:
            got = plan(**load(row['inputs']))[0]
        if got != want:
            bad.append((i, want, got))
    return bad


def check_invariants(args, decision):
    """The §9 invariants a decision must keep, from plan()'s arguments: the codes it breaks
    ([] when none). I1 stopped: only none/notify. I2 Autopilot: only none/wait/bootstrap/notify,
    and a probe where live sends one (autopilotProbe). I3 an outage, a drain, a verification or an update: no restart, reload or probe; an open
    update check: no restart, start or reload; B30's update wave: no restart or start. I4 a
    restart-class action only when G11's copy of the budget allows (live's caps less its own
    would-acts), a restart at most once per episode (per cause with ONE_RESTART_PER_EPISODE
    off). I5 stale or unknown inputs: wait or none. I6 asleep: none. I7 every acting decision
    has verify.by > now and a cost. I8 one action in flight. I10 model_not_loaded reloads
    before it restarts when it can. I11 a restart has grounds (a stuck switch: only one
    BloomGauge started, toward its own target, W4). I12 a request Darkbloom is working on
    (serving_now's hold, before its cap): no restart, start, reload or test request (beta 57:
    the test request alone while the reading says BUSY_STUCK, as live's ladder). I13 a stall
    on the verdict's base_only whose demand fell or is under the restart's pressure gate (W8,
    the ladder's reading): no restart, start or reload. (I9,
    determinism and the JSON round trip, is replay()'s.)"""
    desired, obs = args.get('desired') or {}, args.get('obs') or {}
    health, phase = args.get('health') or {}, args.get('phase') or {}
    mem, limits, now = normal_mem(args.get('mem')), args.get('limits') or {}, args.get('now')
    record = args.get('record') or {}
    action = decision.get('action')
    local = obs.get('local') or {}
    fresh_act = action in ACTING and not decision.get('repeat')
    virtual = mem.get('virtual')
    if decision.get('repeat'):
        # A repeat of the would-act in flight: its own charge on G11's budget copy is its own.
        limits = shadow_limits(limits, mem, now, skip=virtual['at'] if virtual else None)
    else:
        if virtual:  # plan() ended it before deciding afresh: its episode rung is judged
            verified = decision.get('verified') or {}
            mine = verified.get('hypothetical') and verified.get('at') == virtual['at']
            conclude(mem, verified.get('outcome') if mine else 'unknown', now)
        limits = shadow_limits(limits, mem, now)
    bad = []
    if action not in ACTIONS:
        bad.append('action')
    if desired.get('run') is False and action not in ('none', 'notify'):
        bad.append('I1')
    autopilot = desired.get('autopilot') or local.get('autopilot') is True
    allowed = ('none', 'wait', 'bootstrap', 'notify') + (
        ('probe',) if desired.get('autopilotProbe') else ()
    )
    if autopilot and action not in allowed:
        bad.append('I2')
    if action in ('restart', 'reload', 'purge_reload', 'probe') and (
        outage(obs)
        or drain_open(local, phase)
        or verifying(local, now)
        or update_window(obs, now)
    ):
        bad.append('I3')
    if update_held(action, obs, now):
        bad.append('I3')  # W2: a restart, start or reload into an open update check or wave
    if action in ('restart', 'start', 'reload', 'purge_reload', 'probe') and busy_held(
        action, obs, now
    ):
        bad.append('I12')  # serving now: never into a request Darkbloom is working on
    if action in ACTING and demand_gate(action, decision.get('cause'), obs, health):
        bad.append('I13')  # W8: no restart for a base_only stall while its demand fell
    if action in RESTART_CLASS:
        cause = decision.get('cause')
        budget, how = allowance(action, cause, limits, now)
        if how in ('wait', 'skip'):
            bad.append('I4')
        ep = mem.get('episode') or {}
        if action == 'restart' and fresh_act and spent(ep, cause, 'restart'):
            bad.append('I4')
    if (obs.get('stale') or desired.get('run') is None) and action not in ('wait', 'none'):
        if not (health.get('state') == 'asleep' or desired.get('run') is False):
            bad.append('I5')
    if health.get('state') == 'asleep' and action != 'none':
        bad.append('I6')
    if action in ACTING:
        verify = decision.get('verify') or {}
        if not (finite(verify.get('by')) and verify['by'] > now and finite(decision.get('cost'))):
            bad.append('I7')
    probation = mem.get('probation')
    if probation and action in ACTING and judge(probation, obs, health, now) is None:
        bad.append('I8')
    if action == 'restart' and fresh_act and decision.get('cause') == 'model_not_loaded':
        # "When it can": not after a reload failure in this episode, twice in 24 h, or within
        # the hour before it (escalation starts the episode past the reload).
        ep = mem.get('episode') or {'since': now}
        reload_ok = not (
            precondition('reload', 'model_not_loaded', desired, obs, health, mem, limits, now)
            or spent(ep, 'model_not_loaded', 'reload')
            or failed_twice(record, 'model_not_loaded', 'reload')
            or escalated(mem, ep, 'model_not_loaded', now)
        )
        if reload_ok:
            bad.append('I10')
    if action == 'restart':
        grounds = decision.get('grounds')
        if grounds not in GROUNDS:
            bad.append('I11')
        elif grounds == 'closed_own' and not (
            health.get('state') == 'closed' and health.get('sub') in OWN_DRAINS
        ):
            bad.append('I11')
        elif grounds == 'stall_confirmed' and not (
            health.get('state') == 'stall_confirmed' and (decision.get('ev') or 0) > 0
        ):
            bad.append('I11')
        elif grounds == 'liveness' and (
            (obs.get('network') or {}).get('runtimeVerified') is not False
        ):
            bad.append('I11')
        elif decision.get('cause') == 'closed' and switch_target(obs, phase) and (
            models(decision.get('target')) != switch_target(obs, phase)
        ):
            bad.append('I11')  # W4: a stuck switch is restarted toward its own target only
    return unique(bad)
