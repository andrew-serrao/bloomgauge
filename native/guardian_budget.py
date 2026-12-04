"""Guardian G4: one restart budget for every provider command BloomGauge sends.

Why (work/reliability-research-2026-09-29/own-evidence.md §1.3, §1.6, §4.3-4.6):
- 45% of this Mac's dark time over 14 days was BloomGauge's own doing: planned switch
  downtime, failed switches and restarts.
- A restart costs far more than the ~73 s the code assumed. Over 149 switches the
  base-reward gap spanning one was a median 14.9 min, the first base payment came a median
  7.9 min (p90 11.8) after "warm and ready" and the first job on the new model p90 56 min
  after it (excursions.py carries the measured cost).
- Six places ran `darkbloom start` (switch, its own restore, the manager's restores, the
  drained-provider restart, Start in the model controls and the manual start) and two
  paths ran `sudo purge`, each with its own limit and none shared.
- Mature supervisors cap restart intensity and back off with jitter (principles.md §2.1,
  §2.3: Erlang/OTP intensity, systemd StartLimitBurst, Kubernetes CrashLoopBackOff).

The budget, one per install, saved in history.sqlite3's `cache` table (KEY) so it outlives
an app restart. It limits BloomGauge's automatic provider (re)starts:
- at most MAX_PER_HOUR in any rolling hour (Oct 21, Andrew: "remove the daily restart limit,
  keep the hourly one": the daily cap of 6, with 2 kept for repairs, refused five Manager rule
  restarts overnight and a Gemma move; the hourly cap and the back-off below already stop a
  restart loop). A repair of a provider that is down (crashed, stopped, unloaded, drained, a
  failed switch) may go past the hourly cap once an hour;
- full-jitter exponential back-off between automatic attempts: after the n-th, the next
  waits random(0, min(30 min, 60 s x 2^(n-1)));
- the back-off and the no-paid-work streak reset after HEALTHY_RESET_SECONDS of health
  (`health`: a paid job or a base reward in the last 5-minute period; G3 can plug in its
  own verdict);
- quarantine: after QUARANTINE_AFTER automatic restarts in a row with no paid job within
  PAID_WITHIN_SECONDS, automatic restarts stop and a 'problems' alert goes out (a
  'manager-notice' activity event, which the notification loop pushes like the manager's
  own recovery notices). A user action (a pick, Start, On) or a healthy hour lifts it;
- the user's own actions are recorded but never blocked, and don't count against the caps;
- a command Darkbloom refused before it changed anything (1.64: its update lock held by its own
  update or watchdog, or Autopilot; Optimizer.cli_refused) is taken back (nothing_sent): no cap,
  back-off step or streak counts it.

"Never act" gates, before any budget, for every automatic action (gate()):
- the user stopped Darkbloom: its launch agent is disabled and nothing runs (Darkbloom's
  Pause and BloomGauge's Stop both run `darkbloom stop`);
- G1's scope (guardian_modes.holds, from Optimizer.guardian's latest tick; scope_gate): a stop
  or an off-hour of Darkbloom's own schedule holds everything, Darkbloom Autopilot every model
  command (loading the launch agent again is allowed), and a voluntary move needs automatic
  control (the 'manager' scope). Without G1: Manual (observe) holds voluntary moves;
- a Darkbloom-side problem (network_health.outage): network-wide or for Macs like this one,
  or for the model a restart would load;
- Darkbloom draining accepted work, or a new session still being verified by the
  coordinator (VERIFY_GRACE_SECONDS: one 16-minute challenge-freshness window);
- Darkbloom updating itself (update_hold, B19): from its version change or a watchdog.log
  (~/.darkbloom, read only) "failed start" of the new version until the watchdog promotes it
  (at most UPDATE_MAX_SECONDS), then UPDATE_HOLD_SECONDS after the promotion. Every model
  command waits, a local reload included (Optimizer.darkbloom_updating), with one status line
  (UPDATING_TEXT).
A repair may go past the hourly cap, never past a gate.

"Doesn't fit" (Oct 3: no 24 GB Mac on the network ever had a model loaded; most advertise
gpt-oss-20b, which needs about 22 GB free of 24): when Darkbloom refused a model for memory (an
observed refusal, never the prediction alone) and what it said the load needs is more than this
Mac can ever give a model (guardian_fit.doesnt_fit: model_fit's ceiling, memory - the default
reserve - what macOS itself holds), and the model is neither loaded here nor ever earned on (any
credit for it), the model is remembered in the state's
`doesntFit` (DOESNT_FIT_KEEP_SECONDS after Darkbloom's last refusal of it, until it loads or you
pick it). Every automatic command for it is refused (code 'doesnt-fit'; loading the launch agent
again stays a repair) and the manager's restore waits with the same words
(Optimizer.guardian_doesnt_fit): no retry loop. One 'manager-notice' says so in plain words and
names a model that fits (switch to it in Why not earning? or Model controls). Your own picks are
never held.

Every decision is written to `guardian_decisions` with who asked, why and the evidence (for
the timeline, G8). A refusal repeats every control tick while it lasts, so a repeat within
REPEAT_SECONDS updates the same row.

Settlement timing (darkbloom-code.md §1.1, §8.4): Darkbloom decides each 5-minute epoch's
base reward at one instant, at a fixed offset from its own start that is not aligned with the
epochs, and any reconnect gap of 30 s or more in an epoch zeroes it. A planned switch that
starts just after that instant keeps the epoch just checked and puts its outage into one
epoch (next_quiet_instant). The offset is an input: G3 reads it from base_reward times mod
300 s (settlement_offset_source); settlement_offset() is the fallback from the credits table.

The collector attaches a RestartBudget as `optimizer.guardian_budget`; the Optimizer's
guardian_* methods call it. Without this module (the public build) they go ahead as before.
"""

import copy, json, logging, math, pathlib, random, re, sqlite3, threading, time
from datetime import datetime, timezone

import autopilot as autopilot_core  # public-safe: Darkbloom Autopilot and the 0.9.15 rule
import bloom_log
from model_combinations import members
from serving_trust import daemon_authorized
try:  # Darkbloom two-Mac pairs (darkbloom_pair): every automatic action waits on a paired Mac
    import darkbloom_pair
except ImportError:  # pragma: no cover
    darkbloom_pair = None

log = logging.getLogger('bloom.guardian_budget')

# G1 and G3 are optional here too. There but broken (not just absent), they are logged and left
# out the same way, so the budget, and with it the collector, still starts (a broken G1 is left
# out by the optimizer as well).
try:  # G1 "Keep this Mac earning": who owns the model choice now (private, like this module)
    from guardian_modes import autopilot as autopilot_on, holds as scope_holds
    from guardian_modes import autopilot_policy
except Exception as error:  # without it, Manual (observe) holds voluntary moves, as before
    bloom_log.left_out(
        error,
        'guardian_modes',
        log,
        'The restart budget runs without Keep this Mac earning: guardian_modes could not load',
    )
    autopilot_on = scope_holds = autopilot_policy = None
try:  # G3: another Mac on this account (private, like this module)
    from guardian_verdict import account_shared
except Exception as error:  # without it the account counts as one Mac, as before
    bloom_log.left_out(
        error,
        'guardian_verdict',
        log,
        'The restart budget counts this account as one Mac: guardian_verdict could not load',
    )
    account_shared = None

KEY = 'guardian-budget-v1'
HOUR, DAY = 3600, 86400
EPOCH_SECONDS = 300
# --- budget (principles.md §2.1, PLAN G4) ---------------------------------------------------
MAX_PER_HOUR = 3
DAY_LEFT_UNLIMITED = 1000  # no daily cap: `dayLeft` counts down from here (Guardian's shadow reads it)
BACKOFF_BASE_SECONDS = 60
BACKOFF_CAP_SECONDS = 30 * 60
HEALTHY_RESET_SECONDS = 60 * 60
# One epoch plus the settlement rows' own spread: in a steady regime a row lands 0-50 s after
# the ticker (Sep 28, Andrew's credits), so consecutive rows can be up to ~350 s apart.
HEALTH_WINDOW_SECONDS = EPOCH_SECONDS + 60
CREDIT_LAG_SECONDS = 30  # the earnings API caches 20 s; a newer row may not be here yet
COVERAGE_STALE_SECONDS = 180  # as the optimizer's fresh-earnings rule
QUARANTINE_AFTER = 3
PAID_WITHIN_SECONDS = 30 * 60
# An account with several Macs (guardian_verdict.account_shared): credits have no device, so
# another Mac's base rewards and jobs would look like this Mac's health and paid work (Review
# A5). This Mac's own records stand in: its verified-ready minutes (at least READY_SECONDS of
# one) for health, and the jobs its own daemon counted (stats.requests_served, in
# opt_ready_minutes) for paid work. Checked once an hour.
SHARED_CHECK_SECONDS = 3600
READY_SECONDS = 30
SETTLE_SECONDS = 120  # credits of the last 2 min may not be recorded yet (excursions.py)
AWAKE_SHARE = 0.8  # BloomGauge samples over this share of the window: the Mac was awake
OBSERVE_SECONDS = 60
WAKE_GAP_SECONDS = 300  # observations further apart: the Mac slept or BloomGauge was closed
KEEP_SECONDS = 2 * DAY
# A model that can't fit this Mac's memory (guardian_fit.doesnt_fit) is held this long after
# Darkbloom's last refusal of it; a new refusal after that tells you again (at most weekly).
DOESNT_FIT_KEEP_SECONDS = 7 * DAY
# The doesn't-fit notice waits for the Manager's own switch notice at most this long after the
# refusal, or after that switch was due (tell_fit; BK Guardian, Oct 3).
MANAGER_QUIET_SECONDS = 15 * 60
EARNED_CHECK_SECONDS = 3600  # 'never served this model here' is checked again after this
# --- gates ------------------------------------------------------------------------------------
# Darkbloom's self-update (B19): a 120-s drain, a kickstart of the new bundle, then 600 s of fresh
# heartbeats before its watchdog promotes it ("vX passed 600s stabilization; promoted"). After a
# failed first start the watchdog relaunches it 300 s later and counts the 600 s from its own
# check, not from the new version's first start (someone else's start meanwhile, e.g. your On).
# So a version change or a "failed start" holds until the promotion, at most UPDATE_MAX_SECONDS
# (guardian_verdict.UPDATE_BEFORE_SECONDS), and the promotion UPDATE_HOLD_SECONDS more, as the
# new session settles. With no readable watchdog.log nothing says when it's done: a version
# change holds UPDATE_HOLD_SECONDS, as before.
UPDATE_HOLD_SECONDS = 10 * 60
UPDATE_MAX_SECONDS = 30 * 60
UPDATING_TEXT = 'Darkbloom is updating itself; BloomGauge waits until it’s done.'
# Challenges every 5 min stay fresh 16 min (coordinator scheduler.go:33): a new session that is
# not authorized yet is left alone for one window (principles.md §2.2, "not trusted").
VERIFY_GRACE_SECONDS = 16 * 60
FRESH_SECONDS = 15  # daemon-state older than this: the provider is not running
WATCHDOG_TAIL_BYTES = 64 * 1024
WATCHDOG_LINE = re.compile(r'^\[(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)\] watchdog: (.*)$')
UPDATE_WORDS = ('promoted', 'failed start')
WATCHDOG_VERSION = re.compile(r'\bv(\d+(?:\.\d+)+)')
# --- purges (optimizer.purge_before_load, optimizer.recover_file_cache) ----------------------
# Each path keeps its own limit (120 s, 10 min); this one is shared, so the two can't stack.
PURGE_GAP_SECONDS = 60
MAX_PURGES_PER_HOUR = 6
# --- decision log --------------------------------------------------------------------------
REPEAT_SECONDS = 10 * 60
DECISION_KEEP_SECONDS = 30 * DAY
# --- settlement timing ---------------------------------------------------------------------
SETTLE_MARGIN_SECONDS = 20
QUIET_WINDOW_SECONDS = 45
QUIET_MIN_WINDOW_SECONDS = 20  # longer than a control tick (15 s), so one always lands in it
SWITCH_OUTAGE_SECONDS = 100  # p90 command -> "warm and ready" (own-evidence §1.6: 71 s median)
OFFSET_ROWS = 3
OFFSET_LOOKBACK_SECONDS = 30 * 60
OFFSET_AGREE_SECONDS = 45
OFFSET_CACHE_SECONDS = 60

# Darkbloom versions whose CLI can't take commands from other apps: 0.9.15's
# DaemonStateFile.read() fails on its own `observe_only` key (d-inference PR #1305, issue #1306),
# so `start`, `restart`, `stop` and `update` need --force, which cancels accepted work; BloomGauge
# never sends --force. Its provider serves fine, and the self-routed test request (HTTP) still
# works. Every automatic CLI command waits (gate 'cli-broken'), with one notice per version.
CLI_BROKEN_VERSIONS = autopilot_core.CLI_BROKEN_VERSIONS
CLI_BROKEN_TEXT = autopilot_core.CANT_TAKE_TEXT  # BK Main's verbatim sentence (curly apostrophe)
CLI_ACTIONS = ('start', 'restart', 'switch')  # the `darkbloom` CLI; a bootstrap is launchctl's


def cli_broken(raw):
    """The running Darkbloom's version when its CLI can't take commands
    (autopilot.cant_take_commands: CLI_BROKEN_VERSIONS), else None."""
    return autopilot_core.cant_take_commands(raw if isinstance(raw, dict) else {})


MANUAL, VOLUNTARY, RECOVERY = 'manual', 'voluntary', 'recovery'
KINDS = (MANUAL, VOLUNTARY, RECOVERY)
AUTOMATIC = (VOLUNTARY, RECOVERY)
RESTARTS = ('start', 'restart', 'switch', 'bootstrap')  # actions that (re)start the provider
# A live `darkbloom switch` (Optimizer.command_switch; 1.64) restarts nothing: same process, same
# coordinator session, no new attestation (Mac test, Oct 23: 4-5 s, no reconnect). It keeps every
# gate, but the restart cap, the back-off and the quarantine streak do not count it (a flagged
# attempt: `live`); its own hourly cap stands in so a model that flips back and forth is still
# stopped.
LIVE_MAX_PER_HOUR = 6


def restart_attempt(a):
    """An attempt that (re)started the provider: a live switch is not one."""
    return a.get('action') in RESTARTS and not a.get('live')


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def clock(at):
    return datetime.fromtimestamp(at).strftime('%I:%M %p').lstrip('0') if finite(at) else 'later'


def circular(a, b):
    """a - b on the 5-minute circle, in [-150, 150)."""
    return (a - b + EPOCH_SECONDS / 2) % EPOCH_SECONDS - EPOCH_SECONDS / 2


# --- settlement timing (pure) ----------------------------------------------------------------


def settlement_offset(times):
    """Seconds past each 5-minute UTC boundary (0-300) at which Darkbloom settles base rewards,
    from the newest `base_reward` credit times, or None.

    The ticker is exact, but each row lands 0-50 s after it (Sep 28 regime: 172.1 s most
    often, up to ~224 s), and a coordinator restart moves it (Sep 5-29: 15 offsets, some
    changing twice a day). So: the circular median of the newest OFFSET_ROWS rows, when at least
    two of them agree within OFFSET_AGREE_SECONDS. The median sits a few seconds after the
    ticker, which errs towards starting a switch after the check rather than before it."""
    values = sorted(t for t in times if finite(t))[-OFFSET_ROWS:]
    if len(values) < 2:
        return None
    phases = [t % EPOCH_SECONDS for t in values]
    median = min(phases, key=lambda p: (sum(abs(circular(p, q)) for q in phases), p))
    if sum(1 for p in phases if abs(circular(p, median)) <= OFFSET_AGREE_SECONDS) < 2:
        return None
    return round(median % EPOCH_SECONDS, 1)


def next_quiet_instant(
    now, settlement_offset_sec, margin=SETTLE_MARGIN_SECONDS, outage=SWITCH_OUTAGE_SECONDS
):
    """When a planned (voluntary) switch should start: `now` when it is inside a quiet window,
    else the next window's start. Never for a repair: a dark Mac restarts at once.

    A window opens `margin` seconds after Darkbloom's settlement instant (the epoch just checked
    keeps its base reward) and stays open while an `outage`-second restart would still end
    before the next epoch boundary, so the gap zeroes one epoch, not two
    (QUIET_MIN_WINDOW_SECONDS..QUIET_WINDOW_SECONDS long). Without an offset: `now`."""
    if not finite(now) or not finite(settlement_offset_sec):
        return now
    phase = (settlement_offset_sec + margin) % EPOCH_SECONDS
    quiet = now - ((now - phase) % EPOCH_SECONDS)  # the latest window start <= now
    boundary = (math.floor(quiet / EPOCH_SECONDS) + 1) * EPOCH_SECONDS
    window = min(QUIET_WINDOW_SECONDS, max(QUIET_MIN_WINDOW_SECONDS, boundary - quiet - outage))
    return now if now - quiet <= window else quiet + EPOCH_SECONDS


# --- never-act gates (pure) --------------------------------------------------------------------


def outcome_of(raw, key):
    value = (raw or {}).get(key)
    return value.get('outcome') if isinstance(value, dict) else None


def running(raw, now):
    written = (raw or {}).get('written_at')
    return finite(written) and -5 < now - written < FRESH_SECONDS


def plain_restart_allowed(scope, raw, action, plain, now=None):
    """A `darkbloom restart` (`plain`: no --model, the same launch settings and models) under
    Darkbloom Autopilot passes the Autopilot gate when both G1's scope and daemon-state put the
    phase in one of its policies (guardian_modes.AUTOPILOT_POLICY): an automatic one (`plain`
    True) only in shadow and waiting ('ordinary': Autopilot changes nothing); one you asked for
    in Why not earning? (`plain` 'user') also while Autopilot is active or paused (it keeps
    Autopilot on), and so does the stall ladder's serving-verification restart (`plain`
    'verify', hotfix Oct 8: a fresh session is the only way Darkbloom re-checks this Mac; it
    still counts against the caps as a 'recovery'). Transitioning and recovering keep the gate:
    Autopilot is moving models."""
    if not plain or action != 'restart' or autopilot_policy is None:
        return False
    allowed = ('ordinary', 'owns', 'frozen') if plain in ('user', 'verify') else ('ordinary',)
    if isinstance(scope, dict) and scope.get('scope') == 'autopilot':
        if scope.get('autopilotPolicy') not in allowed:
            return False
    try:
        return autopilot_policy(raw if isinstance(raw, dict) else {}, now) in allowed
    except Exception:
        return False


def scope_gate(scope, kind, action='restart', plain_ok=False):
    """(code, reason) when G1's scope (guardian_modes: who owns the model choice now) holds an
    automatic action, else None. `scope`: Guardian.current (a decide() dict) or None.
    guardian_modes.holds by scope name: a stop (the user's, or an off-hour of Darkbloom's own
    schedule) holds everything; Autopilot every model command (loading Darkbloom's launch
    agent again is a repair, not a model command); a voluntary move needs automatic control
    (scope 'manager'). A repair in Manual is BloomGauge's own (a failed pick's restore) or the
    Guardian's, which checks its setting itself."""
    name = scope.get('scope') if isinstance(scope, dict) else None
    if scope_holds is None or not name:
        return None
    if not scope_holds(name, 'repair' if action == 'bootstrap' else kind):
        return None
    if name == 'autopilot' and plain_ok:
        return None  # plain_restart_allowed: the same models, Autopilot in shadow or waiting
    if name == 'stopped':
        return 'stopped', scope.get('reason') or (
            'Darkbloom was stopped, so BloomGauge leaves it stopped until you start it.'
        )
    if name == 'autopilot':
        return 'autopilot', (
            'Darkbloom Autopilot is on for this Mac, so BloomGauge sends no model commands (Darkbloom '
            'won’t accept them).'
        )
    return 'app-paused', 'Automatic switching is off in BloomGauge.'


def gate(
    kind,
    raw,
    now,
    service_disabled=None,
    app_paused=False,
    outage=None,
    update=None,
    scope=None,
    action='restart',
    plain=False,
    pair=None,
):
    """(code, reason) of the first "never act" gate that holds for an automatic action, else None.

    `outage`: network_health.outage() for the target; `update`: update_hold()'s {'at', 'what',
    'until'} (without 'until': UPDATE_HOLD_SECONDS after 'at'); `scope`: G1's (scope_gate),
    which replaces `app_paused` when known. `plain`: a `darkbloom restart` without --model
    (plain_restart_allowed). `pair`: darkbloom_pair's reading of this Mac's two-Mac pair."""
    if kind == MANUAL:
        return None
    # A Darkbloom two-Mac pair (darkbloom_pair, Nov 30): its cluster service runs this Mac. A
    # single-Mac start, restart, switch or launch agent would keep the pair from starting, so every
    # automatic action waits, a repair and a restart you asked for in Why not earning? too.
    if darkbloom_pair is not None and darkbloom_pair.holds(pair):
        return 'paired', (
            'This Mac is in a Darkbloom two-Mac pair, which Darkbloom runs, so BloomGauge sends '
            'no model commands or restarts.'
        )
    raw = raw if isinstance(raw, dict) else {}
    alive = running(raw, now)
    # A drain also disables the launch agent (until the start that follows), but the provider
    # still runs: that is BloomGauge's own failed start (restore_drained), not the user's stop.
    if service_disabled is True and not alive:
        return (
            'user-stopped',
            'Darkbloom is stopped (its Pause or a stop), so BloomGauge leaves it '
            'stopped until you start it.',
        )
    plain_ok = plain_restart_allowed(scope, raw, action, plain, now)
    held = scope_gate(scope, kind, action, plain_ok)
    if held:
        return held
    # Darkbloom Autopilot, read from daemon-state itself: no model command whatever G1's scope
    # says (a stale scope on the first tick after a relaunch, Review A9; Keep this Mac earning
    # off). Loading the launch agent again is a repair, not a model command.
    if action != 'bootstrap' and not plain_ok and autopilot_on is not None and autopilot_on(raw, now):
        return 'autopilot', (
            'Darkbloom Autopilot is on for this Mac, so BloomGauge sends no model commands (Darkbloom '
            'won’t accept them).'
        )
    broken = cli_broken(raw) if action in CLI_ACTIONS else None
    if broken:
        return 'cli-broken', CLI_BROKEN_TEXT % broken + ' BloomGauge leaves Darkbloom as it is.'
    if kind == VOLUNTARY and app_paused and not (isinstance(scope, dict) and scope.get('scope')):
        return 'app-paused', 'Automatic switching is off in BloomGauge.'
    # A provider that isn't running can't reconnect when an outage ends, so starting it (or
    # loading its launch agent) isn't held for one (Review A2); every restart is.
    if outage and action not in ('start', 'bootstrap'):
        try:
            from network_health import describe

            text = describe(outage)
        except Exception:
            text = 'Darkbloom has a network problem.'
        return 'outage', text + (
            ' BloomGauge doesn’t restart Darkbloom for a problem on Darkbloom’s side.'
        )
    # Darkbloom updating itself (update_hold): every command waits, a start or a bootstrap too
    # (its own watchdog relaunches a failed first start). The sign itself is in the evidence.
    if update_holds(update, now):
        return 'updating', UPDATING_TEXT
    # Only a running provider drains: a stopped one's last daemon-state can still say so (Sep 29
    # 08:19, `darkbloom restart` drained, then its relaunch failed and nothing ran).
    if alive and 'draining' in (outcome_of(raw, 'lifecycle'), outcome_of(raw, 'model_switch')):
        return 'draining', (
            'Darkbloom is finishing accepted work (draining); BloomGauge waits for it.'
        )
    started = raw.get('started_at')
    trust = raw.get('trust') if isinstance(raw.get('trust'), dict) else {}
    if (
        alive
        and finite(started)
        and 0 <= now - started < VERIFY_GRACE_SECONDS
        and (
            'verifying' in (outcome_of(raw, 'lifecycle'), outcome_of(raw, 'model_switch'))
            or trust.get('status') != 'online'
            or not daemon_authorized(raw)
        )
    ):
        return (
            'verifying',
            'Darkbloom started %d min ago and its network is still verifying this Mac; '
            'BloomGauge leaves it alone until %s.'
            % (max(0, now - started) // 60, clock(started + VERIFY_GRACE_SECONDS)),
        )
    return None


def caps(state, now):
    """What the budget leaves a repair (a 'recovery' restart) now, from a copy of its state
    (RestartBudget.snapshot()). Pure: budget_reason's caps and back-off, and purge()'s limits,
    for readers that must not change the budget (the shadow loop, G11). hourLeft/dayLeft:
    automatic restarts left in the rolling hour and day (<= 0: that cap holds); downPass: a
    repair of a Mac that is down may still pass the hourly cap this hour; retryAt: the back-off
    holds until then; quarantine; purgeAt: the next purge may run then (None: now); purgesLeft."""
    state = state if isinstance(state, dict) else {}
    day = [
        a
        for a in state.get('attempts') or []
        if isinstance(a, dict)
        and finite(a.get('at'))
        and a.get('kind') in AUTOMATIC
        and restart_attempt(a)
        and now - a['at'] < DAY
    ]
    hour = [a for a in day if now - a['at'] < HOUR]
    backoff = state.get('backoff') if isinstance(state.get('backoff'), dict) else {}
    retry = backoff.get('retryAt')
    purges = [
        p
        for p in state.get('purges') or []
        if isinstance(p, dict)
        and finite(p.get('at'))
        and now - p['at'] < HOUR
        and not p.get('manual')
    ]
    last = max((p['at'] for p in purges), default=None)
    return {
        'hourLeft': MAX_PER_HOUR - len(hour),
        'dayLeft': DAY_LEFT_UNLIMITED - len(day),
        'retryAt': retry if finite(retry) and now < retry else None,
        'quarantine': bool(state.get('quarantine')),
        'downPass': not any(a.get('bypass') for a in hour),
        'purgeAt': last + PURGE_GAP_SECONDS
        if last is not None and 0 <= now - last < PURGE_GAP_SECONDS
        else None,
        'purgesLeft': MAX_PURGES_PER_HOUR - len(purges),
    }


def watchdog_events(text):
    """(epoch seconds, message) of Darkbloom's watchdog.log lines that mean a self-update is in
    progress or just finished: '... v0.9.11 passed 600s stabilization; promoted',
    '... v0.9.1 failed start 1/3', '... treating it as a failed start'."""
    out = []
    for line in text.splitlines():
        match = WATCHDOG_LINE.match(line.strip())
        if not match or not any(word in match.group(2) for word in UPDATE_WORDS):
            continue
        try:
            at = datetime.strptime(match.group(1), '%Y-%m-%dT%H:%M:%SZ')
            at = at.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        out.append((at.timestamp(), match.group(2)))
    return out


def version_key(text):
    """(major, minor, patch) of a version ('0.9.11', 'v0.9.11'), or None."""
    numbers = re.findall(r'\d+', text) if isinstance(text, str) else []
    return tuple(int(n) for n in numbers[:3]) if len(numbers) >= 2 else None


def watchdog_version(message):
    """The version a watchdog.log line names ('v0.9.11 failed start 1/3'), or None."""
    match = WATCHDOG_VERSION.search(message or '')
    return version_key(match.group(1)) if match else None


def update_hold(change, events, read):
    """The self-update BloomGauge waits for (B19): {'at', 'what', 'until'} of the sign that
    holds longest, or None. `change`: the version change BloomGauge saw ({'at', 'what',
    'version'}); `events`: watchdog.log's self-update lines (watchdog_events); `read`: the log
    could be read.

    A promotion holds UPDATE_HOLD_SECONDS after it. A failed start holds until a later promotion
    of its version, a version change until the watchdog promotes that version (whenever: the
    app may have been closed), each at most UPDATE_MAX_SECONDS after it; once promoted, or when
    the log can't be read (nothing would say so), UPDATE_HOLD_SECONDS after it, as before. An
    unnamed version matches any promotion after the sign."""
    promotions = [(at, watchdog_version(m)) for at, m in events if 'promoted' in m]

    def after(at, version):
        return any(
            p >= at and (version is None or seen is None or seen == version)
            for p, seen in promotions
        )

    signs = []
    for at, message in events:
        what = 'Darkbloom’s watchdog: ' + message
        done = 'promoted' in message or after(at, watchdog_version(message))
        hold = UPDATE_HOLD_SECONDS if done else UPDATE_MAX_SECONDS
        signs.append({'at': at, 'what': what, 'until': at + hold})
    if isinstance(change, dict) and finite(change.get('at')):
        version = version_key(change.get('version'))
        done = (
            not read
            or version is not None and any(seen == version for _, seen in promotions)
            or after(change['at'] - 60, version)
        )
        signs.append({
            'at': change['at'],
            'what': change.get('what') or 'a new version',
            'until': change['at'] + (UPDATE_HOLD_SECONDS if done else UPDATE_MAX_SECONDS),
        })  # fmt: skip
    return max(signs, key=lambda s: (s['until'], s['at'])) if signs else None


def update_holds(update, now):
    """The self-update sign (update_hold) holds automatic model commands at `now`."""
    if not isinstance(update, dict) or not finite(update.get('at')):
        return False
    until = update.get('until')
    until = until if finite(until) else update['at'] + UPDATE_HOLD_SECONDS
    return 0 <= now - update['at'] and now < until


# --- evidence from history.sqlite3 (the defaults G3 can replace) ------------------------------


class CreditsEvidence:
    """Coordinator-side evidence from the credits the app already downloads every 20 s. On an
    account with several Macs the credits can't say which Mac earned (no device column), so
    this Mac's own records stand in (Review A5: another Mac's earnings must never reset this
    Mac's back-off, lift its quarantine or count as its paid work)."""

    def __init__(self, history):
        self.h = history
        self.shared_cache = (None, None, False)  # (checked at, (account, device), shared)

    def query(self, sql, args=()):
        try:
            with self.h.lock:
                return self.h.db.execute(sql, args).fetchall()
        except sqlite3.OperationalError:
            return None  # a table this version doesn't have yet

    def shared(self, account, device, now):
        """Another Mac earns on this account (guardian_verdict.account_shared), checked at most
        once per SHARED_CHECK_SECONDS. False without G3 or a device."""
        if not account or not device or account_shared is None:
            return False
        at, key, value = self.shared_cache
        if key == (account, device) and finite(at) and 0 <= now - at < SHARED_CHECK_SECONDS:
            return value
        try:
            value = bool(account_shared(self.query, account, device, now))
        except Exception:
            log.exception('Restart budget: could not tell whether the account has other Macs')
            value = False
        self.shared_cache = (now, (account, device), value)
        return value

    def local_minutes(self, account, device, start, end, jobs=False):
        """This Mac's own minute records in (start, end]: a verified-ready minute, or with
        `jobs` one in which its daemon counted a served request."""
        rows = self.query(
            'SELECT 1 FROM opt_ready_minutes WHERE account=? AND device=? AND at>? AND at<=? AND '
            + ('jobs>=0.5' if jobs else 'seconds>=?')
            + ' LIMIT 1',
            (account, device, start - 60, end) + (() if jobs else (READY_SECONDS,)),
        )
        return bool(rows)

    def coverage_end(self, account):
        coverage = self.h.cache('credit-coverage:' + account) if account else None
        end = (coverage or {}).get('end') if isinstance(coverage, dict) else None
        return end if finite(end) else None

    def any_credit(self, account, start, end, jobs_only=False):
        with self.h.lock:
            row = self.h.db.execute(
                'SELECT 1 FROM credits WHERE account=? AND at>? AND at<=?'
                + (" AND (model IS NULL OR model!='base_reward')" if jobs_only else '')
                + ' LIMIT 1',
                (account, start, end),
            ).fetchone()
        return row is not None

    def healthy(self, at, account, device=None):
        """A paid job or a base reward in the 5 minutes (plus row spread) before `at`; None when
        the credits aren't known up to then. Several Macs on the account: this Mac was
        verified ready (its own minute records) in that window."""
        if self.shared(account, device, at):
            return self.local_minutes(account, device, at - HEALTH_WINDOW_SECONDS, at)
        end = self.coverage_end(account)
        if end is None or at - end > COVERAGE_STALE_SECONDS:
            return None
        until = min(at, end - CREDIT_LAG_SECONDS)
        return self.any_credit(account, until - HEALTH_WINDOW_SECONDS, until)

    def paid(self, start, end, account, device=None):
        """A paid job in (start, end]; None while the credits don't reach `end` yet. Several Macs
        on the account: a request this Mac's own daemon served in (start, end]."""
        if self.shared(account, device, end):
            return self.local_minutes(account, device, start, end, jobs=True)
        if self.any_credit(account, start, end, jobs_only=True):
            return True
        covered = self.coverage_end(account)
        return False if covered is not None and covered - CREDIT_LAG_SECONDS >= end else None

    def awake(self, start, end):
        """BloomGauge sampled (1 Hz) most of (start, end]: the Mac was awake and the app ran."""
        with self.h.lock:
            n = self.h.db.execute(
                'SELECT COUNT(*) FROM samples WHERE at>? AND at<=?', (start, end)
            ).fetchone()[0]
        return n >= AWAKE_SHARE * (end - start)

    def base_reward_times(self, account, now):
        with self.h.lock:
            rows = self.h.db.execute(
                "SELECT at FROM credits WHERE account=? AND model='base_reward' AND at>? AND at<=? "
                'ORDER BY at DESC LIMIT ?',
                (account, now - OFFSET_LOOKBACK_SECONDS, now + 60, OFFSET_ROWS),
            ).fetchall()
        return [r[0] for r in rows]


def settlement_offset_from_credits(history, account, now):
    """The fallback settlement offset, from this account's newest base_reward rows."""
    if not account:
        return None
    return settlement_offset(CreditsEvidence(history).base_reward_times(account, now))


# --- the budget ------------------------------------------------------------------------------


class RestartBudget:
    """One budget for every provider (re)start BloomGauge sends (module docstring).

    Lock order: the optimizer's lock, then this one, then the history's. Nothing here takes the
    optimizer's lock while holding its own. The pluggable callables (health, paid_work, awake,
    settlement_offset_source) must not call back into the budget."""

    def __init__(self, history, optimizer=None, home=None, clock=None, rng=None):
        self.h = history
        self.o = optimizer
        self.home = pathlib.Path(home or getattr(optimizer, 'home', None) or pathlib.Path.home())
        self.clock = clock  # None: time.time() at each call (the fake Mac patches time.time)
        self.rng = rng or random.random
        self.lock = threading.RLock()
        self.evidence = CreditsEvidence(history)
        # G3 can plug its own verdict in (each returns True/False, or None when unknown):
        self.health = None  # health(at, account): a paid job or base reward in the last epoch
        self.paid_work = None  # paid_work(start, end, account): a paid job in (start, end]
        self.awake = None  # awake(start, end): the Mac was awake most of (start, end]
        self.settlement_offset_source = None  # (now, account) -> offset seconds or None
        self.device = ''  # this Mac's device key (the optimizer's), for per-Mac evidence
        self.observed_at = None
        self.offset_cache = (None, None, None)  # (at, account, offset)
        self.watchdog_cache = (None, [])  # ((mtime, size), events)
        self.earned_cache = {}  # (account, device, model) -> (checked at, served it here)
        self.fit_autopilot = False  # Darkbloom Autopilot enrolled, as fit_inputs last read
        self.stepped = None  # (at, who, the back-off before) of the last automatic restart recorded
        with self.h.lock:
            self.h.db.executescript("""
                CREATE TABLE IF NOT EXISTS guardian_decisions(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, last_at REAL NOT NULL,
                    repeats INTEGER NOT NULL DEFAULT 1, who TEXT, kind TEXT, action TEXT,
                    target TEXT, allowed INTEGER, code TEXT, reason TEXT, why TEXT, evidence TEXT);
                CREATE INDEX IF NOT EXISTS guardian_decisions_at ON guardian_decisions(at);
            """)
            self.h.db.commit()
        self.trimmed_at = None
        self.state = self.load()

    # -- persistence --

    def load(self):
        saved = self.h.cache(KEY)
        state = copy.deepcopy(saved) if isinstance(saved, dict) else {}
        state['attempts'] = [
            a for a in state.get('attempts') or [] if isinstance(a, dict) and finite(a.get('at'))
        ]
        state['purges'] = [
            a for a in state.get('purges') or [] if isinstance(a, dict) and finite(a.get('at'))
        ]
        for key in ('backoff', 'health', 'version'):
            state[key] = state.get(key) if isinstance(state.get(key), dict) else {}
        for key in ('quarantine', 'dayAlert'):
            if not isinstance(state.get(key), dict):
                state[key] = None
        seen = state.get('doesntFitSeen')
        state['doesntFitSeen'] = {
            k: v for k, v in (seen.items() if isinstance(seen, dict) else ())
            if isinstance(v, dict) and finite(v.get('at'))
        }
        fit = state.get('doesntFit')
        state['doesntFit'] = {
            k: v for k, v in (fit.items() if isinstance(fit, dict) else ())
            if isinstance(v, dict) and finite(v.get('at')) and finite(v.get('needGB'))
        }
        if not finite(state.get('streakFrom')):
            state['streakFrom'] = 0
        return state

    def save(self):
        self.h.cache(KEY, self.state)

    def now(self, now=None):
        if finite(now):
            return now
        return self.clock() if self.clock else time.time()

    # -- context from the optimizer (read before taking self.lock) --

    def context(self, raw, target, now, app_paused):
        o = self.o
        account = device = ''
        scope = None
        if o is not None:
            with o.lock:
                if raw is None:
                    raw = copy.deepcopy(getattr(o, 'raw', None) or {})
                state = getattr(o, 'state', None) or {}
                # G1's scope from this optimizer's latest control tick (Optimizer.guardian); an
                # explicit `app_paused` (tests) keeps the old rule.
                current = getattr(getattr(o, 'guardian', None), 'current', None)
                if app_paused is None and isinstance(current, dict) and current.get('scope'):
                    scope = {
                        k: current.get(k)
                        for k in ('scope', 'owner', 'reason', 'keepWarm', 'autopilotPolicy')
                    }
                if app_paused is None:
                    app_paused = state.get('mode') == 'observe'
                account, device = state.get('account') or '', state.get('device') or ''
        fit = self.fit_inputs(raw if isinstance(raw, dict) else {}, now)
        outage = None
        health = getattr(o, 'network_health', None) if o is not None else None
        if health is not None:
            try:
                outage = health.outage(now, model=target) if target else health.outage(now)
            except Exception:
                log.exception('Network health unavailable to the restart budget')
        pair = None
        watch = getattr(o, 'darkbloom_pair', None) if o is not None else None
        if watch is not None:
            try:
                pair = watch.current(now)
            except Exception:
                log.exception('Darkbloom pair reading unavailable to the restart budget')
        return {
            'raw': raw if isinstance(raw, dict) else {},
            'pair': pair,
            'appPaused': bool(app_paused),
            'scope': scope,
            'outage': outage,
            'watchdog': self.watchdog_signs(now),
            'account': account,
            'device': device,
            'fit': fit,
        }

    def fit_inputs(self, raw, now):
        """{'total' (memory GB), 'local' (downloaded models), 'catalog', 'account'} for
        guardian_fit.doesnt_fit, or None without an optimizer. Takes the optimizer's lock (never
        call it holding self.lock). The verdict always uses Darkbloom's default reserve."""
        o = self.o
        if o is None:
            return None
        with o.lock:
            live = getattr(o, 'live', None)
            live = live if isinstance(live, dict) else {}
            hardware = live.get('hardware') or {}
            local = copy.deepcopy(getattr(o, 'local', None) or [])
            catalog = copy.deepcopy(getattr(o, 'catalog', None) or [])
            state = getattr(o, 'state', None) or {}
            account = state.get('account') or live.get('account') or ''
            device = state.get('device') or live.get('device') or ''
        total = hardware.get('memoryTotalGB')
        if not finite(total) or total <= 0:
            cap = raw.get('capacity') if isinstance(raw.get('capacity'), dict) else {}
            total = cap.get('total_memory_gb')
        try:  # enrolled: a pick is refused until Autopilot is off (the notice says so)
            pilot = autopilot_core.blocks_models(autopilot_core.state(raw, self.home, now=now))
        except Exception:
            pilot = False
        self.fit_autopilot = pilot
        return {'total': total, 'local': local, 'catalog': catalog, 'account': account,
                'device': device}  # fmt: skip

    def served_here(self, account, device, model, now):
        """This Mac has held or served `model` before: its own per-Mac records (collector), a
        minute it was resident (opt_residency) or one in which its daemon served a request
        (opt_minutes / opt_ready_minutes jobs), for the model alone or in a pair. Not the
        account's credits: they have no device column, so another Mac's would count (Review).
        Unknown (no account or device, no table): True, so nothing is held."""
        if not account or not device:
            return True
        key = (account, device, model)
        at, served = self.earned_cache.get(key, (None, None))
        if served or (finite(at) and 0 <= now - at < EARNED_CHECK_SECONDS):
            return served
        found = set()
        for sql in (
            'SELECT DISTINCT model FROM opt_residency WHERE account=? AND device=? AND seconds>0',
            'SELECT DISTINCT model FROM opt_minutes WHERE account=? AND device=? AND jobs>=0.5',
            'SELECT DISTINCT model FROM opt_ready_minutes WHERE account=? AND device=? '
            'AND jobs>=0.5',
        ):
            rows = self.evidence.query(sql, (account, device))
            if rows is None:
                continue  # a table this version doesn't have
            for (name,) in rows:
                found.update(members(name) if isinstance(name, str) and name else ())
        served = model in found
        self.earned_cache[key] = (now, served)
        return served

    def watchdog_signs(self, now):
        """The self-update lines of ~/.darkbloom/watchdog.log (read only, re-read when it
        changes): {'read': the log could be read, 'events': [(at, message)] up to `now`}."""
        path = self.home / '.darkbloom' / 'watchdog.log'
        try:
            stat = path.stat()
            key = (stat.st_mtime, stat.st_size)
            if key != self.watchdog_cache[0]:
                with path.open('rb') as f:
                    f.seek(max(0, stat.st_size - WATCHDOG_TAIL_BYTES))
                    text = f.read().decode('utf-8', 'replace')
                self.watchdog_cache = (key, watchdog_events(text))
        except OSError:
            self.watchdog_cache = (None, [])
        events = [e for e in self.watchdog_cache[1] if e[0] <= now + 60]
        return {'read': self.watchdog_cache[0] is not None, 'events': events}

    def watchdog_update(self, now):
        """The newest self-update line in ~/.darkbloom/watchdog.log (read only): {'at', 'what'}."""
        events = self.watchdog_signs(now)['events']
        if not events:
            return None
        at, what = max(events)
        return {'at': at, 'what': 'Darkbloom’s watchdog: ' + what}

    def updating(self, now=None):
        """UPDATING_TEXT while Darkbloom updates itself (update_hold), else None: for a model
        command outside the budget's own decisions (a local reload, through
        Optimizer.darkbloom_updating)."""
        now = self.now(now)
        watchdog = self.watchdog_signs(now)
        with self.lock:
            update = self.update_sign(watchdog)
        return UPDATING_TEXT if update_holds(update, now) else None

    # -- decisions --

    def check(self, who, kind, why='', target=None, raw=None, action='restart', down=False,
              returning=False, service_disabled=None, app_paused=None, now=None, plain=False,
              person=False, live=False):
        """The decision for an action, without recording it (a preview before dispatch)."""
        return self.decide(who, kind, why, target, raw, action, down, returning,
                           service_disabled, app_paused, now, record=False, plain=plain,
                           person=person, live=live)

    def admit(self, who, kind, why='', target=None, raw=None, action='restart', down=False,
              returning=False, service_disabled=None, app_paused=None, now=None, plain=False,
              person=False, live=False):
        """The decision for an action about to be sent; an allowed one is recorded and counts."""
        return self.decide(who, kind, why, target, raw, action, down, returning,
                           service_disabled, app_paused, now, record=True, plain=plain,
                           person=person, live=live)

    def decide(self, who, kind, why, target, raw, action, down, returning, service_disabled,
               app_paused, now, record, plain=False, person=False, live=False):
        """`person` (beta 54, BK Guardian Oct 5): the restart a person asked for (Why not
        earning?'s Restart Darkbloom, stall_control.ask_restart), with kind MANUAL. It is theirs:
        recorded as a manual action (never counted in the caps; it resets the back-off and lifts a
        quarantine as any action of yours does) and never refused by the caps, the back-off or the
        quarantine. The safety gates that hold every automatic restart still hold it (gate() as a
        repair: your stop, Darkbloom Autopilot unless `plain`, a broken CLI, a Darkbloom-side
        problem, Darkbloom updating itself, a drain, a session still verifying) and the model
        that can't fit (fit_refusal)."""
        person = bool(person and kind == MANUAL)
        # `live` (beta 64): the Manager's move goes by `darkbloom switch`, a model change with no
        # restart. Every gate above still holds it; the restart cap, back-off and quarantine do
        # not count it (restart_attempt), its own hourly cap does (live_reason).
        live = bool(live and action == 'switch' and kind == VOLUNTARY and not person)
        if kind not in KINDS:
            raise ValueError('unknown kind %r' % kind)
        now = self.now(now)
        ctx = self.context(raw, target, now, app_paused)
        with self.lock:
            self.prune(now)
            fit_changed, told = self.track_fit(ctx['raw'], ctx['fit'], now)
            update = self.update_sign(ctx['watchdog'])
            evidence = self.evidence_for(ctx, now, service_disabled, update, why)
            code, reason, bypass = 'ok', '', False
            if kind == MANUAL and not person:
                code = 'manual'
            else:
                refused = self.fit_refusal(target, ctx['raw'], action, down, now)
                refused = refused or (None if person else self.quarantine_reason()) or gate(
                    RECOVERY if person else kind,
                    ctx['raw'],
                    now,
                    service_disabled,
                    ctx['appPaused'],
                    ctx['outage'],
                    update,
                    scope=ctx['scope'],
                    action=action,
                    plain=plain,
                    pair=ctx['pair'],
                )
                if not refused and action in RESTARTS and not person:
                    if live:
                        refused = self.live_reason(now)
                    else:
                        refused, bypass = self.budget_reason(kind, now, down, returning)
                if refused:
                    code, reason = refused
                elif person:
                    code = 'manual'
            decision = {
                'at': now,
                'who': who,
                'kind': kind,
                'action': action,
                'target': target,
                'why': why,
                'down': bool(down),
                'allowed': not reason,
                'code': code,
                'reason': reason,
                'bypass': bypass,
                'evidence': evidence,
                **({'person': True} if person else {}),
                **({'live': True} if live else {}),
            }
            changed = fit_changed
            if record and decision['allowed']:
                changed = self.record(decision, now) or changed
            if record or not decision['allowed']:
                self.log(decision, now)  # a preview that would go ahead is not a decision yet
            if changed:
                self.save()
        self.tell_fit(told, now)
        if not decision['allowed'] and decision['code'] == 'cli-broken':
            self.refused_cli(ctx['raw'], now)
        return decision

    def track_fit(self, raw, fit, now):
        """Remember a model Darkbloom refused that can't fit this Mac (guardian_fit.doesnt_fit)
        and forget one that loaded or whose hold ran out. (changed, (model, notice
        text) for a model not told yet, or None: tell_fit sends it). Under self.lock."""
        held = self.state['doesntFit']
        seen = self.state['doesntFitSeen']
        raw = raw if isinstance(raw, dict) else {}
        warm = raw.get('warm_models') if isinstance(raw.get('warm_models'), list) else []
        changed = False
        for model in list(held):
            if model in warm or not -60 <= now - held[model]['at'] < DOESNT_FIT_KEEP_SECONDS:
                self.forget_fit(model, now)
                changed = True
        for model in list(seen):
            if not -60 <= now - seen[model]['at'] < 4 * DOESNT_FIT_KEEP_SECONDS:
                del seen[model]
                changed = True
        if not fit:
            return changed, None
        try:
            import guardian_fit

            info = guardian_fit.doesnt_fit(
                raw,
                fit['total'],
                None,
                fit['local'],
                fit['catalog'],
                earned=lambda m: self.served_here(fit['account'], fit['device'], m, now),
            )
        except Exception:
            log.exception('Fit check unavailable to the restart budget')
            return changed, None
        if not info:
            return changed, None
        if (seen.get(info['model']) or {}).get('refusedAt') == info['at']:
            return changed, None  # the refusal of a hold that ended (or you lifted): not new
        old = held.get(info['model']) or {}
        if old.get('refusedAt') != info['at'] or old.get('fits') != info['fits'][:3]:
            held[info['model']] = {
                'model': info['model'],
                'at': now if old.get('refusedAt') != info['at'] else old['at'],
                'refusedAt': info['at'],
                'needGB': info['needGB'],
                'ceilingGB': info['ceilingGB'],
                'memoryGB': info['memoryGB'],
                'fits': info['fits'][:3],
                'toldAt': old.get('toldAt'),
            }
            changed = True
        rec = held[info['model']]
        if finite(rec.get('toldAt')):
            return changed, None
        return changed, (
            info['model'],
            guardian_fit.doesnt_fit_text(rec, autopilot=self.fit_autopilot),
        )

    def forget_fit(self, model, now):
        """End `model`'s hold, remembering the refusal it came from (doesntFitSeen), so the same
        refusal never starts it again or tells you twice; a new one does. Under self.lock."""
        rec = self.state['doesntFit'].pop(model, None)
        if rec and finite(rec.get('refusedAt')):
            self.state['doesntFitSeen'][model] = {'refusedAt': rec['refusedAt'], 'at': now}

    def tell_fit(self, told, now):
        """Send track_fit's notice (model, text) and mark it told once it went out (not before
        the account is known). Outside self.lock: notify takes the optimizer's. Not while the
        Manager moves to a downloaded model that fits (guardian_fit.manager_switches): its notice
        is the one; this one stays untold, so it goes out if that changes, and the quiet is
        bounded (BK Guardian, Oct 3): MANAGER_QUIET_SECONDS after the refusal while the Manager
        has saved no switch of its own, or after that switch was due (guardian_fit
        .manager_fit_due). The Mac never sits silent on a model it can't load."""
        if not told:
            return
        with self.lock:
            rec = dict(self.state['doesntFit'].get(told[0]) or {})
        import guardian_fit

        if self.o is not None and guardian_fit.manager_switches(self.o, rec.get('fits'), now):
            due = guardian_fit.manager_fit_due(self.o)
            since = due if finite(due) else rec.get('refusedAt', rec.get('at'))
            if finite(since) and now < since + MANAGER_QUIET_SECONDS:
                return
        if not self.notify(told[1], now):
            return
        with self.lock:
            rec = self.state['doesntFit'].get(told[0])
            if rec is not None:
                rec['toldAt'] = now
                self.save()

    def fit_refusal(self, target, raw, action, down=False, now=None):
        """('doesnt-fit', reason) for an automatic command that would load only models this Mac
        can't fit (track_fit), else None. `target` None: the models Darkbloom serves now; a pair
        is held only when every member is. Getting Darkbloom running again is never held: loading
        its launch agent, starting it, or a repair while it is down or drained (it must run to
        update itself and to take your next pick; a running Darkbloom refuses the model itself,
        and the restores after that are held, so nothing loops)."""
        if action in ('bootstrap', 'start') or not self.state['doesntFit']:
            return None
        raw = raw if isinstance(raw, dict) else {}
        if down and (
            not running(raw, self.now(now))
            or 'drained' in (outcome_of(raw, 'lifecycle'), outcome_of(raw, 'model_switch'))
        ):
            return None
        if target:
            models = members(target)
        else:
            ads = raw.get('advertised_models')
            models = [m for m in ads if isinstance(m, str)] if isinstance(ads, list) else []
        held = self.state['doesntFit']
        if not models or not all(m in held for m in models):
            return None
        rec = held[models[0]]
        try:
            from guardian_fit import doesnt_fit_text

            return 'doesnt-fit', doesnt_fit_text(rec, short=True, autopilot=self.fit_autopilot)
        except Exception:
            return 'doesnt-fit', '%s doesn’t fit in this Mac’s memory.' % rec['model']

    def doesnt_fit_reason(self, target, raw=None, now=None):
        """The status line for a restore or reload of `target` that can't fit this Mac (the
        manager's dispatch, through Optimizer.guardian_doesnt_fit), else None. Records nothing
        but the hold itself (and its one notice)."""
        now = self.now(now)
        o = self.o
        if raw is None and o is not None:
            with o.lock:
                raw = copy.deepcopy(getattr(o, 'raw', None) or {})
        raw = raw if isinstance(raw, dict) else {}
        fit = self.fit_inputs(raw, now)
        with self.lock:
            changed, told = self.track_fit(raw, fit, now)
            # A stopped or drained Darkbloom is started as usual (fit_refusal's `down` rule).
            refused = self.fit_refusal(target, raw, 'restart', True, now) if target else None
            if changed:
                self.save()
        self.tell_fit(told, now)
        return refused[1] if refused else None

    def quarantine_reason(self):
        q = self.state.get('quarantine')
        return ('quarantine', q.get('reason') or QUARANTINE_TEXT) if q else None

    def automatic(self, now, seconds):
        # A restart dated after `now` (the clock went back) still counts as recent.
        return [
            a
            for a in self.state['attempts']
            if a.get('kind') in AUTOMATIC
            and restart_attempt(a)
            and now - a['at'] < seconds
        ]

    def live_reason(self, now):
        """((code, reason) or None) for a live switch under its own hourly cap."""
        hour = [
            a
            for a in self.state['attempts']
            if a.get('kind') in AUTOMATIC and a.get('live') and 0 <= now - a['at'] < HOUR
        ]
        if len(hour) < LIVE_MAX_PER_HOUR:
            return None
        at = sorted(a['at'] for a in hour)[len(hour) - LIVE_MAX_PER_HOUR] + HOUR
        return (
            'live-hour-cap',
            'BloomGauge already switched models %d times in the last hour, its limit. '
            'It can again at %s.' % (len(hour), clock(at)),
        )

    def budget_reason(self, kind, now, down, returning):
        """((code, reason) or None, bypass) for an automatic restart under the caps and back-off."""
        day = self.automatic(now, DAY)
        hour = [a for a in day if now - a['at'] < HOUR]
        bypass = False
        if len(hour) >= MAX_PER_HOUR:
            if kind == RECOVERY and down and not any(a.get('bypass') for a in hour):
                bypass = True  # a provider that is down gets one repair past the hourly cap
            else:
                at = sorted(a['at'] for a in hour)[len(hour) - MAX_PER_HOUR] + HOUR
                return (
                    'hour-cap',
                    'BloomGauge already restarted Darkbloom %d times in the last hour, its limit. '
                    'It can again at %s.' % (len(hour), clock(at)),
                ), False
        retry = self.state['backoff'].get('retryAt')
        if finite(retry) and now < retry:
            return (
                'backoff',
                'After %d restarts in a row BloomGauge waits a little longer each time; the next '
                'is allowed at %s.' % (self.state['backoff'].get('count', 0), clock(retry)),
            ), False
        return None, bypass

    def record(self, decision, now):
        kind, action = decision['kind'], decision['action']
        attempt = {
            'at': now,
            'who': decision['who'],
            'kind': kind,
            'action': action,
            'target': decision['target'],
        }
        if kind == MANUAL:
            self.state['attempts'].append(attempt)
            for model in members(decision['target']) if decision['target'] else ():
                self.forget_fit(model, now)  # your pick: tried again; a new refusal tells again
            if action in RESTARTS:
                # The user acted: back-off, streak and quarantine start over.
                self.state['backoff'] = {'count': 0}
                self.state['streakFrom'] = now
                self.lift(now, 'you started or picked a model')
            return True
        attempt.update(down=decision['down'], bypass=decision['bypass'], outcome=None)
        if decision.get('live'):
            # judge() never rules on it (no restart to bring paid work), so it is not left open
            # (prune keeps an open attempt for good).
            attempt.update(live=True, outcome='live')
        self.state['attempts'].append(attempt)
        if action in RESTARTS and not decision.get('live'):
            self.stepped = (now, decision['who'], copy.deepcopy(self.state['backoff']))
            count = int(self.state['backoff'].get('count') or 0) + 1
            ceiling = min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * 2 ** (count - 1))
            retry = now + self.rng() * ceiling
            self.state['backoff'] = {'count': count, 'lastAt': now, 'retryAt': retry}
        return True

    def nothing_sent(self, at, who):
        """Darkbloom refused the command admitted at `at` for `who` before it changed anything
        (1.64: its update lock held by its own update or watchdog; Autopilot): that attempt is
        taken back, with the back-off step it took while no later restart stepped it again. Its
        decision row stays. True when one was taken back."""
        with self.lock:
            attempts = self.state['attempts']
            for i in range(len(attempts) - 1, -1, -1):
                a = attempts[i]
                if a.get('at') != at or a.get('who') != who or a.get('outcome') not in (None, 'live'):
                    continue
                del attempts[i]
                stepped, self.stepped = self.stepped, None
                last = self.state['backoff'].get('lastAt')
                if stepped and stepped[:2] == (at, who) and last == at:
                    self.state['backoff'] = stepped[2]
                self.save()
                return True
        return False

    def evidence_for(self, ctx, now, service_disabled, update, why):
        raw = ctx['raw']
        trust = raw.get('trust') if isinstance(raw.get('trust'), dict) else {}
        authorization = trust.get('authorization')
        authorization = authorization if isinstance(authorization, dict) else {}
        warm = raw.get('warm_models')
        started = raw.get('started_at')
        day = self.automatic(now, DAY)
        outage = ctx['outage'] or None
        return {
            'hour': sum(1 for a in day if now - a['at'] < HOUR),
            'day': len(day),
            'backoff': dict(self.state['backoff']),
            'quarantine': copy.deepcopy(self.state.get('quarantine')),
            'provider': {
                'running': running(raw, now),
                'version': raw.get('version'),
                'lifecycle': outcome_of(raw, 'lifecycle'),
                'modelSwitch': outcome_of(raw, 'model_switch'),
                'trust': trust.get('status'),
                'trustLevel': trust.get('trust_level'),
                'authorization': authorization.get('path'),
                'authorizationReason': authorization.get('reason'),
                'sessionSeconds': round(now - started) if finite(started) else None,
                'warm': list(warm) if isinstance(warm, list) else [],
            },
            'outage': (
                {k: outage.get(k) for k in ('scope', 'key', 'since', 'dropPct')} if outage else None
            ),
            'update': update,
            'appPaused': ctx['appPaused'],
            'scope': (ctx['scope'] or {}).get('scope'),
            'serviceDisabled': service_disabled,
        }

    def update_sign(self, watchdog):
        """update_hold() of the version change and watchdog_signs(); caller holds self.lock."""
        watchdog = watchdog if isinstance(watchdog, dict) else {}
        return update_hold(
            self.state['version'].get('change'),
            watchdog.get('events') or [],
            bool(watchdog.get('read')),
        )

    def log(self, decision, now):
        """One row per decision; a refusal repeating within REPEAT_SECONDS updates the last row."""
        row = (
            decision['who'], decision['kind'], decision['action'], decision['target'],
            int(decision['allowed']), decision['code'], decision['reason'], decision['why'],
            json.dumps(decision['evidence'], default=str, separators=(',', ':')),
        )
        with self.h.lock:
            db = self.h.db
            if not decision['allowed']:
                last = db.execute(
                    'SELECT id,code,allowed,last_at FROM guardian_decisions '
                    'WHERE who=? AND action=? ORDER BY id DESC LIMIT 1',
                    (decision['who'], decision['action']),
                ).fetchone()
                repeat = last and last[1] == decision['code'] and not last[2]
                if repeat and 0 <= now - last[3] < REPEAT_SECONDS:
                    db.execute(
                        'UPDATE guardian_decisions SET last_at=?,repeats=repeats+1,reason=?,'
                        'evidence=? WHERE id=?',
                        (now, decision['reason'], row[-1], last[0]),
                    )
                    db.commit()
                    return
            db.execute(
                'INSERT INTO guardian_decisions(at,last_at,repeats,who,kind,action,target,allowed,'
                'code,reason,why,evidence) VALUES(?,?,1,?,?,?,?,?,?,?,?,?)',
                (now, now, *row),
            )
            if self.trimmed_at is None or not 0 <= now - self.trimmed_at < HOUR:
                self.trimmed_at = now
                old = now - DECISION_KEEP_SECONDS
                db.execute('DELETE FROM guardian_decisions WHERE last_at<?', (old,))
            db.commit()

    def prune(self, now):
        keep = [
            a
            for a in self.state['attempts']
            if now - a['at'] < KEEP_SECONDS or a.get('outcome', 1) is None
        ]
        self.state['attempts'] = keep[-200:]
        self.state['purges'] = [p for p in self.state['purges'] if now - p['at'] < HOUR][-50:]

    # -- purges --

    def purge_wait(self, now=None):
        """Seconds until the one-a-minute purge gap lets an automatic purge run (0 when it does).
        Only the gap: the hourly cap is a reason to stop, not to wait."""
        now = self.now(now)
        with self.lock:
            last = max(
                (p['at'] for p in self.state['purges'] if not p.get('manual')), default=None
            )
        if last is None or not 0 <= now - last < PURGE_GAP_SECONDS:
            return 0
        return last + PURGE_GAP_SECONDS - now

    def purge(self, who, manual=False, why='', now=None):
        """None when a `sudo purge` may run (and it is recorded), else why not. The user's own
        purges are recorded, never refused."""
        now = self.now(now)
        with self.lock:
            self.prune(now)
            recent = [p for p in self.state['purges'] if not p.get('manual')]
            reason = None
            last = max((p['at'] for p in recent), default=None)
            if not manual and last is not None and 0 <= now - last < PURGE_GAP_SECONDS:
                reason = 'macOS file cache was cleared less than a minute ago; not again yet.'
            elif not manual and len(recent) >= MAX_PURGES_PER_HOUR:
                reason = 'macOS file cache was cleared %d times in the last hour.' % len(recent)
            decision = {
                'who': who,
                'kind': MANUAL if manual else RECOVERY,
                'action': 'purge',
                'target': None,
                'why': why,
                'allowed': reason is None,
                'code': 'manual' if manual else 'purge-limit' if reason else 'ok',
                'reason': reason or '',
                'evidence': {'purgesLastHour': len(recent)},
            }
            if reason is None:
                self.state['purges'].append({'at': now, 'who': who, 'manual': bool(manual)})
                self.save()
            self.log(decision, now)
        return reason

    # -- observation (the control loop, every tick) --

    def observe(self, now=None, raw=None, account=None):
        """Track Darkbloom's version, the health clock, restart outcomes and quarantine. Cheap
        every tick; the credit queries run at most once per OBSERVE_SECONDS."""
        now = self.now(now)
        notices = []
        if self.o is not None:
            with self.o.lock:
                if raw is None:
                    raw = copy.deepcopy(self.o.raw or {})
                if account is None:
                    account = self.o.state.get('account') or ''
                self.device = self.o.state.get('device') or ''
        fit = self.fit_inputs(raw if isinstance(raw, dict) else {}, now)
        with self.lock:
            changed, told = self.track_fit(raw or {}, fit, now)
            changed |= self.track_version(raw or {}, now)
            if self.observed_at is None or not 0 <= now - self.observed_at < OBSERVE_SECONDS:
                since = None if self.observed_at is None else now - self.observed_at
                gap = since is None or not 0 <= since <= WAKE_GAP_SECONDS
                self.observed_at = now
                changed |= self.track_health(now, account or '', gap)
                changed |= self.judge(now, account or '', notices)
                changed |= self.maybe_reset(now, notices)
            if changed:
                self.save()
        for text in notices:
            self.notify(text, now)
        self.tell_fit(told, now)

    def track_version(self, raw, now):
        version = raw.get('version') if isinstance(raw, dict) else None
        if not isinstance(version, str) or not version:
            return False
        seen = self.state['version']
        if seen.get('value') == version:
            # The new version started again while its hold ran: Darkbloom's watchdog relaunching
            # it after a failed first start (the stale daemon-state of that start showed the
            # version first). Its 600-s stabilization starts over, and so does the hold.
            change = seen.get('change') or {}
            started = raw.get('started_at')
            if (
                finite(change.get('at'))
                and finite(started)
                and running(raw, now)
                and 0 < started - change['at'] < UPDATE_HOLD_SECONDS
            ):
                seen['change'] = {**change, 'at': started}
                return True
            return False
        if seen.get('value'):
            # The new version's process started at (about) the update; else when we first saw it.
            started = raw.get('started_at')
            at = started if finite(started) and 0 <= now - started < DAY else now
            seen['change'] = {
                'at': at,
                'what': 'v%s replaced v%s' % (version, seen['value']),
                'version': version,
            }
        seen['value'] = version
        return True

    def healthy(self, now, account):
        try:
            if self.health is not None:
                return self.health(now, account)
            return self.evidence.healthy(now, account, self.device) if account else None
        except Exception:
            log.exception('Restart budget health check failed')
            return None

    def track_health(self, now, account, gap):
        health = self.state['health']
        healthy = self.healthy(now, account)
        since = health.get('since')
        if gap:
            since = now if healthy else None  # a sleep or an app restart starts the clock over
        elif healthy is True and not finite(since):
            since = now
        elif healthy is False:
            since = None
        changed = since != health.get('since')
        health['since'] = since
        return changed

    def judge(self, now, account, notices):
        """Did each automatic restart bring a paid job within PAID_WITHIN_SECONDS?"""
        changed = False
        for a in self.state['attempts']:
            restart = a.get('kind') in AUTOMATIC and restart_attempt(a)
            if not restart or a.get('outcome') is not None:
                continue
            end = a['at'] + PAID_WITHIN_SECONDS
            paid = self.paid(a['at'], min(now, end), account)
            if paid is True:
                a['outcome'], changed = 'paid', True
            elif now >= end + SETTLE_SECONDS:
                unpaid = paid is False and self.was_awake(a['at'], end)
                a['outcome'] = 'unpaid' if unpaid else 'unknown'
                changed = True
        if not self.state.get('quarantine') and self.streak() >= QUARANTINE_AFTER:
            self.state['quarantine'] = {'since': now, 'reason': QUARANTINE_TEXT}
            self.log(
                {
                    'who': 'guardian.quarantine',
                    'kind': RECOVERY,
                    'action': 'quarantine',
                    'target': None,
                    'why': 'automatic restarts without paid work',
                    'allowed': False,
                    'code': 'quarantine',
                    'reason': QUARANTINE_TEXT,
                    'evidence': {'attempts': [dict(a) for a in self.recent_streak()]},
                },
                now,
            )
            notices.append(QUARANTINE_NOTICE)
            changed = True
        return changed

    def paid(self, start, end, account):
        try:
            if self.paid_work is not None:
                return self.paid_work(start, end, account)
            return self.evidence.paid(start, end, account, self.device) if account else None
        except Exception:
            log.exception('Restart budget paid-work check failed')
            return None

    def was_awake(self, start, end):
        try:
            awake = self.awake if self.awake is not None else self.evidence.awake
            return bool(awake(start, end))
        except Exception:
            log.exception('Restart budget awake check failed')
            return False

    def recent_streak(self):
        """The automatic restarts, newest first, back to the last paid one or the last reset."""
        out = []
        for a in sorted(self.state['attempts'], key=lambda a: a['at'], reverse=True):
            if a['at'] < self.state['streakFrom']:
                break
            if a.get('kind') not in AUTOMATIC or not restart_attempt(a):
                continue
            if a.get('outcome') == 'paid':
                break
            out.append(a)
        return out

    def streak(self):
        return sum(1 for a in self.recent_streak() if a.get('outcome') == 'unpaid')

    def maybe_reset(self, now, notices):
        """HEALTHY_RESET_SECONDS of health since the last automatic restart (and since the
        quarantine began): the back-off, the streak and the quarantine start over."""
        since = self.state['health'].get('since')
        if not finite(since):
            return False
        last = max((a['at'] for a in self.automatic(now, KEEP_SECONDS)), default=None)
        anchors = [since, last, (self.state.get('quarantine') or {}).get('since')]
        start = max(a for a in anchors if finite(a))
        backoff = self.state['backoff']
        if now - start < HEALTHY_RESET_SECONDS or not (
            backoff.get('count') or self.state.get('quarantine') or self.streak()
        ):
            return False
        self.state['backoff'] = {'count': 0}
        self.state['streakFrom'] = now
        if self.lift(now, 'an hour of steady earning'):
            notices.append(
                'BloomGauge may restart Darkbloom on its own again: this Mac has earned steadily '
                'for an hour.'
            )
        return True

    def lift(self, now, why):
        q = self.state.get('quarantine')
        if not q:
            return False
        self.state['quarantine'] = None
        self.log(
            {
                'who': 'guardian.quarantine',
                'kind': RECOVERY,
                'action': 'lift',
                'target': None,
                'why': why,
                'allowed': True,
                'code': 'lifted',
                'reason': '',
                'evidence': {'since': q.get('since')},
            },
            now,
        )
        return True

    def refused_cli(self, raw, now):
        """An automatic command held for a Darkbloom whose CLI can't take commands
        (cli_broken): tell the user once per such version, across app restarts."""
        version = cli_broken(raw)
        if not version:
            return
        with self.lock:
            told = self.state.get('cliBrokenAlert')
            if isinstance(told, dict) and told.get('version') == version:
                return
            self.state['cliBrokenAlert'] = {'version': version, 'at': now}
            self.save()
        self.notify(CLI_BROKEN_TEXT % version + ' Until then BloomGauge leaves Darkbloom as it is.', now)

    def notify(self, text, now):
        """A 'manager-notice' activity event: the activity log shows it, and the notification loop
        pushes it through the 'problems' alerts (stall_control.send_pending), as the manager's
        own recovery notices."""
        o = self.o
        store = getattr(o, 'store', None) if o is not None else None
        if store is None:
            return False
        with o.lock:
            account, device = o.state.get('account') or '', o.state.get('device') or ''
            model = o.state.get('expectedModel')
            live = getattr(o, 'live', None)
            if not account and isinstance(live, dict):  # before the first switch saves them
                account, device = live.get('account') or '', device or live.get('device') or ''
        if not account:
            return False
        try:
            store.event(account, device, now, 'manager-notice', model, text)
        except Exception:
            log.exception('Could not record a restart-budget notice')
            return False
        return True

    # -- settlement timing --

    def settlement_offset(self, now=None, account=None):
        now = self.now(now)
        if account is None and self.o is not None:
            with self.o.lock:
                account = self.o.state.get('account') or ''
        try:
            if self.settlement_offset_source is not None:
                value = self.settlement_offset_source(now, account)
                return value % EPOCH_SECONDS if finite(value) else None
            at, cached_account, value = self.offset_cache
            if finite(at) and cached_account == account and 0 <= now - at < OFFSET_CACHE_SECONDS:
                return value
            value = settlement_offset_from_credits(self.h, account, now)
            self.offset_cache = (now, account, value)
            return value
        except Exception:
            log.exception('Settlement offset unavailable')
            return None

    def quiet_until(self, now=None, account=None):
        """When a voluntary switch should start (after next_quiet_instant), or None for now."""
        now = self.now(now)
        offset = self.settlement_offset(now, account)
        if offset is None:
            return None
        at = next_quiet_instant(now, offset)
        return at if at > now else None

    # -- views --

    def view(self, now=None):
        now = self.now(now)
        with self.lock:
            day = self.automatic(now, DAY)
            return {
                'hour': sum(1 for a in day if now - a['at'] < HOUR),
                'day': len(day),
                'limits': {'hour': MAX_PER_HOUR},
                'backoff': dict(self.state['backoff']),
                'quarantine': copy.deepcopy(self.state.get('quarantine')),
                'healthySince': self.state['health'].get('since'),
                'attempts': copy.deepcopy(self.state['attempts'][-20:]),
                'doesntFit': copy.deepcopy(self.state['doesntFit']),
            }

    def snapshot(self, now=None):
        """A copy of the budget's state for readers that must not change it (the shadow loop,
        G11): attempts, purges, backoff, quarantine, streakFrom, health, the version change,
        and the newest self-update line of watchdog.log as last read (watchdogAt; nothing is
        read here). Unlike check() it prunes, logs and saves nothing; caps() gives the limits.

        With B19's update_hold() in this module, also updateHold: the self-update hold the gate
        would apply now ({'at', 'what', 'until'} or None), from the same cached watchdog.log
        lines and version change. Without it the key is absent (G11 keeps its own rule)."""
        with self.lock:
            state = copy.deepcopy(self.state)
            cache = self.watchdog_cache or (None, [])
        events = [
            tuple(e) for e in cache[1] or [] if isinstance(e, (list, tuple)) and e and finite(e[0])
        ]
        times = [e[0] for e in events]
        change = (state.get('version') or {}).get('change') or {}
        out = {
            'attempts': state.get('attempts') or [],
            'purges': state.get('purges') or [],
            'backoff': state.get('backoff') or {},
            'quarantine': state.get('quarantine'),
            'streakFrom': state.get('streakFrom'),
            'health': state.get('health') or {},
            'versionAt': change.get('at') if finite(change.get('at')) else None,
            'watchdogAt': max(times) if times else None,
        }
        hold = globals().get('update_hold')  # B19 (spike-lane); absent before it
        if callable(hold):
            now = self.now(now)
            seen = [e for e in events if e[0] <= now + 60]  # as watchdog_signs() filters
            out['updateHold'] = hold(change or None, seen, cache[0] is not None)
        return out

    def decisions(self, since=None, limit=100):
        with self.h.lock:
            rows = self.h.db.execute(
                'SELECT at,last_at,repeats,who,kind,action,target,allowed,code,reason,why,evidence '
                'FROM guardian_decisions WHERE last_at>=? ORDER BY id DESC LIMIT ?',
                (since if finite(since) else 0, limit),
            ).fetchall()
        keys = (
            'at', 'lastAt', 'repeats', 'who', 'kind', 'action', 'target', 'allowed', 'code',
            'reason', 'why', 'evidence',
        )  # fmt: skip
        out = []
        for r in rows:
            d = dict(zip(keys, tuple(r)))
            d['allowed'] = bool(d['allowed'])
            try:
                d['evidence'] = json.loads(d['evidence'] or '{}')
            except ValueError:
                d['evidence'] = {}
            out.append(d)
        return out


QUARANTINE_TEXT = (
    'BloomGauge restarted Darkbloom %d times in a row without any paid work within %d minutes, '
    'so it stopped restarting it on its own. It starts again after an hour of steady earning, or '
    'when you start or pick a model.' % (QUARANTINE_AFTER, PAID_WITHIN_SECONDS // 60)
)
QUARANTINE_NOTICE = QUARANTINE_TEXT + ' Check Darkbloom on the Mac, or ask in Darkbloom’s Slack.'


def attach(history, optimizer):
    """The collector's hook: a budget for this optimizer, or None if it can't be built."""
    try:
        return RestartBudget(history, optimizer)
    except Exception:
        log.exception('Restart budget unavailable; provider commands go ahead without it')
        return None
