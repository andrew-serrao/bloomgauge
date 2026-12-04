"""Guardian G3: this Mac's health from Darkbloom's own verdict.

Private (native/guardian_*.py) until Andrew decides. Shared files import it optionally, so the
public build runs without it.

Why. Darkbloom's coordinator settles a base reward (a `credits` row with model 'base_reward')
for every 5-minute UTC epoch in which a Mac was eligible: serving-authorized, attested, online,
a model loaded, memory pressure < 0.8 and not thermally critical on a live snapshot taken at the
settlement instant, and connected >= 90% of the epoch (d-inference
coordinator/payments/baserewards: machine_candidates.go rewardSnapshotEligible, engine.go,
floor.go). A base row says the early links of the earning chain held; a paid job says the rest
held too. BloomGauge downloads both every 20 s but judged health from local checks, which missed
Sep 29 (online, base reward paid every epoch, no paid job for hours).

Minute states (work/reliability-research-2026-09-29/own-evidence.md §1.1, scripts/own):
  W  a paid job credit in the minute, or inside a gap of <= 3 minutes between credits
  R  not W, but a base row at t marks the minutes (t-300, t] eligible (ready, no work)
  D  neither (dark)
  U  the earnings poll did not cover the minute: no verdict either way
With BloomGauge's own records: awake (one-second samples), AC or battery (energy_minutes), and
stopped on purpose by the user (the journal's "Darkbloom stopped" after Stop in BloomGauge,
USER_STOP_KINDS events, or Darkbloom's run marker after a stop outside BloomGauge).

SLI = earning-ready minutes (W or R) / wanted minutes, wanted = awake, not stopped by the user,
and covered by the earnings poll; battery minutes are also reported on their own. Minutes whose
base settlement can't be visible yet (the last 5-7) are pending and left out.

Dark runs (D, merged across blips of <= 2 minutes, split where the Mac fell asleep or woke) get
a cause and a confidence: sleep (sample gaps, energy_minutes, `pmset -g log`), the user (stop,
manual pick), a BloomGauge action (switch, restart, restore), a Darkbloom update or watchdog
restart (~/.darkbloom/watchdog.log), a Darkbloom network problem (network_incidents), Darkbloom's
idle unload, or unknown.

The verdict now: earning; base_only (base paid, no paid job for BASE_ONLY_MINUTES awake minutes,
with the model's network demand and what similar Macs get); not_eligible (>= MISSED_EPOCHS
epochs in a row without base while the Mac was awake and Darkbloom running, with the first link
of the chain that looks broken here); offline (Darkbloom not running while the Mac is awake and
nobody stopped it: G1 and the launch-agent repair act on it); asleep; paused (the user stopped
Darkbloom, or G1's Guardian scope is 'stopped': your Stop, Darkbloom's schedule, or a pause on
purpose by BloomGauge's pause on battery, your Pause now or a Darkbloom add-on, each with its own
reason); unknown (with reasons).
quiet (b53, long requests): the model's normal quiet (guardian_quiet: this Mac's own spells
between paid jobs, else Strategy Lab's table) and quiet.normal while a base_only spell is still
within it (stall_recovery.quiet_seconds 'warn', <= 60 min, never under BASE_ONLY_MINUTES; never
while Macs like this one are busy). The code stays base_only after BASE_ONLY_MINUTES: the stall
ladder and the starved-home notice read it as before; the screens read quiet.normal.
settlementOffsetSec is where Darkbloom's settlement instant falls in each 5-minute cycle (base
row times mod 300), for timing planned switches.

Read-only everywhere: SELECTs with index-friendly time ranges on history.sqlite3 (never a
write), `pmset -g log` (in the background, at most every 30 min, with a timeout), and
~/.darkbloom/{watchdog.log,provider-run.json,daemon-state.json}. It never runs a darkbloom
command. One analysis a minute at most; after the first full read only the recent tail of the
large tables is read again.
"""

import bisect
import json
import logging
import math
import pathlib
import re
import sqlite3
import statistics
import subprocess
import threading
import time
from datetime import datetime, timezone

import guardian_quiet
import stall_recovery
from model_combinations import members, selection_key
from provider_reporting import state_fresh
from serving_trust import daemon_authorized
from stall_control import BUSY_DETAIL, BUSY_PROBE_SECONDS, SWITCH_PROBE_KIND

log = logging.getLogger('bloom.guardian.verdict')

EPOCH_SECONDS = 300
HORIZON_SECONDS = 8 * 86400  # the 7-day window plus a day of context for runs that cross it
WINDOWS = (('24h', 86400), ('7d', 7 * 86400))
REFRESH_SECONDS = 60
LATEST_SECONDS = 150  # latest(): an older analysis is no verdict (G11 reads it every step)
REBUILD_SECONDS = 6 * 3600  # a full read also picks up rows that arrived very late
CREDIT_TAIL_SECONDS = 3 * 3600  # credits read again each refresh (late polls, settlements)
LOCAL_TAIL_SECONDS = 15 * 60  # samples, power and readiness read again each refresh
CHUNK_SECONDS = 86400  # a full read takes the database lock one day at a time
JOB_GAP_MINUTES = 3  # own-evidence §1.1: a gap of <= 3 minutes between credits is still work
AWAKE_SAMPLES = 15  # samples in a minute; awake minutes have 40-60 (one a second)
POWER_SECONDS = 30  # on battery for this much of a minute: a battery minute
RUN_MERGE_MINUTES = 2  # dark runs this close are one run (§1.1)
SEGMENT_MINUTES = 3  # asleep or awake parts of a run shorter than this join a neighbour
DARK_RUN_MINUTES = 3  # darkRuns lists runs longer than 2 minutes
DARK_RUNS_SHOWN = 20
CAUSE_WINDOW_SECONDS = 25 * 60  # an action this long before a run can explain it (§1.1)
CLOSE_SECONDS = 10 * 60  # an action this close to a run explains it with high confidence
# A switch's dark minutes can start up to one epoch before its command (a base row at t covers
# (t-300, t]); later actions inside a run respond to it (a restore) rather than cause it.
TRIGGER_AFTER_SECONDS = EPOCH_SECONDS
SETTLE_LAG_SECONDS = 90  # a settled base row reaches the credits table within this
DEFAULT_OFFSET_SECONDS = 180  # settlement phase before any base row is seen
OFFSET_ROWS = 6  # the settlement phase moves when Darkbloom restarts its coordinator
# A base row this long after the phase of the rows before it is a late row, not a moved phase
# (live_phases): 99.9% of Andrew's rows land within 64 s of their phase (Sep 5 to Oct 3).
LATE_ROW_SECONDS = 70
CREDITS_STALE_SECONDS = 180
SAMPLES_STALE_SECONDS = 90
BASE_ONLY_MINUTES = 15  # awake minutes with base paid and no paid job (3 epochs)
MISSED_EPOCHS = 2
# B23's count (unpaid_ready_epochs): an epoch counts when this Mac was verified ready for at
# least this many of its 5 minutes (a restart or reload inside it leaves 3-4).
BASE_READY_MINUTES = 3
IDLE_UNLOAD_MINUTES = 50  # ready-idle minutes before a dark run: Darkbloom's 60-min idle unload
UPDATE_BEFORE_SECONDS = 30 * 60  # a promotion ends the 600 s stabilization after the restart
SHARED_MIN_JOBS = 5  # jobs from providers that aren't this Mac's: another Mac on the account
BASE_EVER_SECONDS = 30 * 86400  # how far back "this account gets base rewards" is looked up
READY_SECONDS = 30  # verified-ready seconds that make a minute ready (this Mac's own records)
DEMAND_SECONDS = 600
MIN_DEMAND_LOAD = 1.0  # active + queued requests on the model (network_health MIN_MODEL_ACTIVE)
PMSET_INTERVAL_SECONDS = 30 * 60
PMSET_TIMEOUT_SECONDS = 30
WATCHDOG_INTERVAL_SECONDS = 5 * 60
# Darkbloom 0.9.11 writes no `system` block, so its memory pressure is read from vm_stat with
# its own formula (SystemMetrics.swift; the base reward needs it under PRESSURE_LIMIT).
PRESSURE_LIMIT = 0.8
VM_STAT = ('/usr/bin/vm_stat',)
VM_STAT_SECONDS = 60
VM_STAT_TIMEOUT_SECONDS = 3
VM_FIELDS = {
    'Pages free': 'free',
    'Pages active': 'active',
    'Pages inactive': 'inactive',
    'Pages speculative': 'speculative',
    'Pages wired down': 'wired',
    'Pages occupied by compressor': 'compressor',
}
READ_LIMIT = 512 * 1024
SKEW_SECONDS = 5  # rows stamped this far after `now` (coordinator or sampling clock) still count
# Guardian's own records of a deliberate stop and its end (G1 writes them): paused minutes.
USER_STOP_KINDS = ('user-stop',)
USER_RESUME_KINDS = ('user-resume',)
# G1's read-only scope reader in guardian_modes.py: scope(settings) -> 'stopped' | ... (or a
# dict with 'scope'); the other names are accepted while G1 settles on one.
SCOPE_READERS = ('scope', 'guardian_scope', 'current_scope', 'read_scope')
# G1's 'stopped' scope for a pause on purpose (guardian_pause.py, private): who holds Darkbloom
# -> the verdict's reason. Each is a 'paused' verdict like your own Stop, with its own words.
PAUSE_REASONS = {
    'battery': 'guardian_paused_battery',
    'user': 'guardian_paused_user',
    'addon': 'guardian_paused_addon',
}
PAUSE_DETAILS = {
    'battery': 'BloomGauge paused Darkbloom on battery; it serves again when you plug in.',
    'user': 'You paused Darkbloom in BloomGauge; it serves again when you resume.',
    'addon': 'A Darkbloom add-on holds this Mac; BloomGauge waits until it lets go.',
}
# BloomGauge's own provider commands (opt_events kinds); a restore is journaled as 'switching'.
BG_ACTIONS = ('switching', 'stall-restart', 'failed', 'recovered', 'load-failed', 'combos-started')
# BloomGauge's test requests as the ladder allows for them (StallControl.observations, own_tests):
# one row each, the ladder's 'stall-probe' at dispatch (its 'stall-nudge' is the same request's
# reply) and 'switch-probe' (B15's). Not guardian_quiet.TEST_EVENTS:
# it counts the nudge too, and its 'warm-probe' and 'user-test' are no kinds anything records
# ("Test my Mac" is 'nudge-test', which the ladder doesn't allow for either).
PROBE_KINDS = ('stall-probe', SWITCH_PROBE_KIND)
CAUSES = ('sleep', 'user', 'bloomgauge', 'darkbloom-update', 'network', 'idle-unload', 'unknown')
SLEEP_WORDS = {
    'Low Power Sleep': 'the battery ran flat',
    'Clamshell Sleep': 'the lid was closed',
    'Idle Sleep': 'idle sleep',
    'Software Sleep': 'sleep was requested',
    'Maintenance Sleep': 'asleep',
    'Thermal Emergency Sleep': 'it overheated',
}


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def clock(at):
    return time.strftime('%H:%M', time.localtime(at))


def day_clock(at):
    return time.strftime('%a %H:%M', time.localtime(at))


def rounded(value, digits=4):
    return round(value, digits) if finite(value) else None


# ---- pure pieces ----------------------------------------------------------------------------


def minute_states(first, count, job_minutes, base_times, gap=JOB_GAP_MINUTES):
    """'W', 'R' or 'D' for the epoch minutes first .. first+count-1 (own-evidence §1.1).

    job_minutes: epoch minutes with a paid job credit (any order). base_times: base_reward row
    times; a row at t marks the minutes (t-300, t] eligible."""
    working = bytearray(count)
    previous = None
    for m in sorted(set(job_minutes)):
        if m < first - gap - 1 or m >= first + count:
            continue
        i = m - first
        if i >= 0:
            working[i] = 1
        if previous is not None and i - previous <= gap + 1:
            for k in range(max(previous, 0), i):
                working[k] = 1
        previous = i
    base = bytearray(count)
    for t in base_times:
        if not finite(t):
            continue
        low = int((t - EPOCH_SECONDS) // 60) + 1 - first
        high = int(t // 60) - first
        for k in range(max(low, 0), min(high + 1, count)):
            base[k] = 1
    return ['W' if working[i] else 'R' if base[i] else 'D' for i in range(count)]


def phase_distance(a, b):
    """Seconds between two settlement phases around the 5-minute cycle."""
    d = abs(a - b) % EPOCH_SECONDS
    return min(d, EPOCH_SECONDS - d)


def settlement_offset(times):
    """Where Darkbloom's settlement instant falls in each 5-minute cycle: the circular median
    of base row times mod 300 and its spread (median distance, s). (None, None) below 3 rows."""
    offsets = [t % EPOCH_SECONDS for t in times if finite(t)]
    if len(offsets) < 3:
        return None, None
    best = min(offsets, key=lambda c: (sum(phase_distance(c, o) for o in offsets), c))
    spread = statistics.median(phase_distance(best, o) for o in offsets)
    return int(round(best)) % EPOCH_SECONDS, round(spread, 1)


def row_phases(times, size=OFFSET_ROWS):
    """The settlement phase each base row (sorted, finite times) was paid on, or None with
    under 3 rows in all. Shared by G3 (live_phases) and pay summaries (pay_sharing.paid_epochs).

    The phase moves whenever Darkbloom restarts its coordinator (8 to 253 s a day on Andrew's
    Mac), so one phase for all rows misplaces some, and the rows before a change misplace the
    first 2-3 rows after it when it moves more than 150 s. Each row takes the phase of its
    neighbours: the `size` rows up to it or the `size` rows from it on, whichever phase is
    nearer its own, so the rows on either side of a change each keep their own; the phase of
    all rows when neither window has 3. The newest rows have no rows after them yet, so they
    get the phase of the rows before them (what live_phases handles)."""
    overall, _ = settlement_offset(times)
    if overall is None:
        return None
    phases = []
    for i, at in enumerate(times):
        near = [
            settlement_offset(rows)[0]
            for rows in (times[max(0, i - size + 1) : i + 1], times[i : i + size])
        ]
        near = [p for p in near if p is not None] or [overall]
        phases.append(min(near, key=lambda p: phase_distance(p, at % EPOCH_SECONDS)))
    return phases


def live_phases(times, size=OFFSET_ROWS):
    """The settlement phases G3 may read the newest base row by, live (sorted rows, newest
    last): [] under 3 rows, else [its phase by row_phases], plus the row's own phase (the epoch
    that ended last before it) when that puts the row in a different epoch and the row isn't
    simply late.

    The newest row has no rows after it, so row_phases gives it the phase of the rows before
    it. Right after a coordinator restart moves the phase that is the old phase, and for the
    first 2-3 rows after a move of more than 150 s it puts the row in the wrong epoch. A row up
    to LATE_ROW_SECONDS after that phase is a late row past the 5-minute wrap, which the old
    phase reads right; any other row whose two readings differ may be either, and only the rows
    after it tell (G3 reads them again every tick, so the row is re-read as they arrive). Until
    then both readings stand and G3 takes the one counting fewer missed epochs and settled
    minutes, so a moved phase never makes a paid epoch look missed (no false not_eligible, no
    dark minutes before the next row is due). The cost: while such a row is the newest, a real
    loss of eligibility is seen up to one epoch later. On Andrew's history (Sep 5 to Oct 3) this
    reads the newest row as row_phases does with every later row known, in all 18 rows whose
    two readings differ."""
    phases = row_phases(times, size)
    if not phases:
        return []
    at, phase = times[-1], phases[-1]
    own = int(at % EPOCH_SECONDS)
    if paid_epoch_end(at, own) == paid_epoch_end(at, phase):
        return [phase]
    if (own - phase) % EPOCH_SECONDS <= LATE_ROW_SECONDS:
        return [phase]
    return [phase, own]


def last_settlement(at, offset):
    """The latest settlement instant at or before `at` on the offset grid."""
    return math.floor((at - offset) / EPOCH_SECONDS) * EPOCH_SECONDS + offset


def paid_epoch_end(at, offset):
    """Where the epoch a base row at `at` paid for ended (an epoch boundary): the settlement
    instant on the offset grid nearest the row, less the offset. Rows land 0-50 s after the
    instant and the grid is their median phase, so the nearest instant is the row's own."""
    return round((at - offset) / EPOCH_SECONDS) * EPOCH_SECONDS


def missed_epochs(anchor, visible, offset):
    """(settlements missed, first epoch start): settlements whose whole epoch came after `anchor`
    and whose row would be visible by `visible`. Darkbloom settles the UTC epoch
    [s - offset - 300, s - offset) at the instant s (that exact rule; minute_states' (t-300, t]
    per row is the approximation), so an epoch that started before the anchor (a wake, a
    restart, a reload) doesn't count. After a base row the anchor is paid_epoch_end(row): the
    very next epoch counts, so MISSED_EPOCHS (2) real misses are detected, not 3 (Review B5)."""
    start = math.ceil(anchor / EPOCH_SECONDS) * EPOCH_SECONDS
    first = start + EPOCH_SECONDS + offset
    if visible < first:
        return 0, start
    return int((visible - first) // EPOCH_SECONDS) + 1, start


def unpaid_ready_epochs(paid_until, ready, first, count, visible, offset):
    """B23 (the stall ladder's lost-base count): (settled epochs in a row with no base row since
    `paid_until`, the last paid epoch's end, counted back from the latest one settled by
    `visible` while this Mac was verified ready for at least BASE_READY_MINUTES of their 5
    minutes; the start of the first of them, or None). `ready`: per minute from `first`,
    `count` minutes. Unlike missed_epochs, a session start or BloomGauge's own command inside
    the run doesn't restart it (Sep 30 00:02: Darkbloom's own restart began the loss, and the
    00:00-00:05 epoch counts); an epoch spent asleep, stopped or with the model unloaded (no
    base reward is due then) ends it."""
    end = last_settlement(visible, offset) - offset
    found, since = 0, None
    while end - EPOCH_SECONDS >= paid_until:
        start = end - EPOCH_SECONDS
        low = int(start // 60) - first
        span = range(low, low + EPOCH_SECONDS // 60)
        if sum(1 for k in span if 0 <= k < count and ready[k]) < BASE_READY_MINUTES:
            break
        found, since, end = found + 1, start, start
    return found, since


def stretch(flags, first, count, now):
    """Start time of the latest run of true flags ending at the last minute (a one-minute gap
    doesn't end it), or `now` when the last two minutes are false."""
    since, gap = now, 0
    for i in range(count - 1, -1, -1):
        if flags[i]:
            since, gap = (first + i) * 60, 0
        else:
            gap += 1
            if gap > 1:
                break
    return since


def segments(flags, shortest=SEGMENT_MINUTES):
    """[[start, end, flag]] runs of equal flags; parts shorter than `shortest` join a neighbour."""
    parts = []
    for i, flag in enumerate(flags):
        if parts and parts[-1][2] == flag:
            parts[-1][1] = i + 1
        else:
            parts.append([i, i + 1, flag])
    while len(parts) > 1:
        k = min(range(len(parts)), key=lambda j: (parts[j][1] - parts[j][0], j))
        if parts[k][1] - parts[k][0] >= shortest:
            break
        if k > 0:
            parts[k - 1][1] = parts[k][1]
        else:
            parts[1][0] = parts[0][0]
        del parts[k]
        merged = [parts[0]]
        for part in parts[1:]:
            if part[2] == merged[-1][2]:
                merged[-1][1] = part[1]
            else:
                merged.append(part)
        parts = merged
    return parts


def dark_runs(states, awake, settled):
    """[(start, end, awake)] index ranges of dark minutes among the first `settled`: runs of D
    merged across blips of <= RUN_MERGE_MINUTES (an uncovered minute breaks a run), then split
    where the Mac fell asleep or woke."""
    runs = []
    i = 0
    while i < settled:
        if states[i] != 'D':
            i += 1
            continue
        j = i
        while j < settled and states[j] == 'D':
            j += 1
        if runs and i - runs[-1][1] <= RUN_MERGE_MINUTES and 'U' not in states[runs[-1][1] : i]:
            runs[-1][1] = j
        else:
            runs.append([i, j])
        i = j
    out = []
    for a, b in runs:
        for start, end, flag in segments(awake[a:b]):
            out.append((a + start, a + end, bool(flag)))
    return out


def test_requests(events, since):
    """Times of this Mac's test requests at or after `since` (opt_events (at, kind, model,
    detail), PROBE_KINDS) that Darkbloom's public counter may count; a probe whose reply came back
    busy within BUSY_PROBE_SECONDS was not served (StallControl.observations)."""
    busy = [e[0] for e in events if e[1] == 'stall-nudge' and BUSY_DETAIL in str(e[3] or '')]
    return [
        e[0]
        for e in events
        if e[1] in PROBE_KINDS
        and e[0] >= since
        and not (e[1] == 'stall-probe' and any(0 <= t - e[0] <= BUSY_PROBE_SECONDS for t in busy))
    ]


def pause_intervals(stops, events, session_starts, now, activity=()):
    """[(start, end)] when the user had stopped Darkbloom on purpose. A stop is the journal's
    'Darkbloom stopped' (Stop in BloomGauge) or a USER_STOP_KINDS event; it lasts until a
    USER_RESUME_KINDS event, a provider session starting after it, the journal's 'Darkbloom
    started', or Darkbloom being paid again (`activity`: credit times; the journal can note a
    stop seconds after the next session already started)."""
    starts = sorted(
        [at for at, kind in stops if kind == 'stop']
        + [e[0] for e in events if e[1] in USER_STOP_KINDS]
    )
    ends = sorted(
        [at for at, kind in stops if kind == 'start']
        + [e[0] for e in events if e[1] in USER_RESUME_KINDS]
        + list(session_starts)
    )
    activity = sorted(activity)
    out = []
    for start in starts:
        if out and out[-1][1] >= start:
            continue
        k = bisect.bisect_right(ends, start)
        end = ends[k] if k < len(ends) else now
        j = bisect.bisect_right(activity, start + 60)
        if j < len(activity):
            end = min(end, activity[j])
        out.append((start, max(start, end)))
    return out


def merge_intervals(intervals):
    out = []
    for start, end in sorted(intervals):
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


PMSET_LINE = re.compile(
    r'^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [-+]\d{4}) (Sleep|Wake|DarkWake)\s+(.*)$'
)


def parse_pmset(text):
    """(first time in the log, [(start, end, reason)]) from `pmset -g log`: a Sleep after a full
    Wake opens an interval, maintenance DarkWakes inside it are skipped, the next Wake closes it.
    The reason is the first sleep's ('Low Power Sleep', 'Clamshell Sleep', ...)."""
    first = None
    events = []
    for line in text.splitlines():
        if first is None and line[:2] == '20':
            try:
                first = datetime.strptime(line[:25], '%Y-%m-%d %H:%M:%S %z').timestamp()
            except ValueError:
                pass
        if 'Sleep' not in line and 'Wake' not in line:
            continue
        match = PMSET_LINE.match(line)
        if not match:
            continue
        detail = match.group(3).strip()
        if detail.startswith('Requests'):
            continue
        try:
            at = datetime.strptime(match.group(1), '%Y-%m-%d %H:%M:%S %z').timestamp()
        except ValueError:
            continue
        events.append((at, match.group(2), detail))
    out, opened = [], None
    for at, kind, detail in events:
        if kind == 'Sleep' and opened is None:
            reason = re.search(r"due to '([^']*)'", detail)
            opened = (at, reason.group(1) if reason else 'Sleep')
        elif kind == 'Wake' and opened is not None:
            out.append((opened[0], at, opened[1]))
            opened = None
    return first, out


WATCHDOG_LINE = re.compile(r'^\[(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)\] watchdog: (.*)$')


def parse_watchdog(text):
    """[(at, kind, detail)] from Darkbloom's watchdog.log: 'promoted' (an update that passed its
    600 s stabilization; detail = version), 'restart' (the watchdog restarted a provider that
    was down), 'failed-start' (a new version that didn't start)."""
    out = []
    for line in text.splitlines():
        match = WATCHDOG_LINE.match(line.strip())
        if not match:
            continue
        try:
            at = (
                datetime.strptime(match.group(1), '%Y-%m-%dT%H:%M:%SZ')
                .replace(tzinfo=timezone.utc)
                .timestamp()
            )
        except ValueError:
            continue
        message = match.group(2)
        promoted = re.match(r'v(\S+) passed \d+s stabilization; promoted', message)
        if promoted:
            out.append((at, 'promoted', promoted.group(1)))
        elif 'restart issued' in message:
            out.append((at, 'restart', message[:120]))
        elif 'failed start' in message:
            out.append((at, 'failed-start', message[:120]))
    return out


def memory_pressure(raw, hardware):
    """Darkbloom's memory-pressure metric: its own `system` block when it writes one, else
    BloomGauge's vm_stat reading (`hardware['memoryPressure']`, collector_context; Darkbloom
    0.9.11 writes no `system` block, Review B4). None when neither is known."""
    system = raw.get('system') if isinstance(raw, dict) else None
    pressure = system.get('memory_pressure') if isinstance(system, dict) else None
    if not finite(pressure):
        pressure = (hardware or {}).get('memoryPressure')
    return pressure if finite(pressure) else None


def chain_link(raw, hardware, now):
    """The first link of Darkbloom's base-reward chain that looks broken on this Mac:
    (code, sentence). 'unknown' when every link BloomGauge can see holds; its sentence says
    so when the memory pressure couldn't be read."""
    raw = raw if isinstance(raw, dict) else {}
    if not state_fresh(raw, now):
        return 'provider_offline', 'Darkbloom is not running.'
    outcome = (raw.get('lifecycle') or {}).get('outcome')
    if outcome in ('drained', 'draining', 'timedOut'):
        return 'drained', 'Darkbloom is drained (%s): it accepts no work.' % outcome
    trust = raw.get('trust') if isinstance(raw.get('trust'), dict) else {}
    if trust.get('status') != 'online':
        return (
            'coordinator_offline',
            'Darkbloom is not connected to its coordinator (status %s).' % trust.get('status'),
        )
    if not daemon_authorized(raw):
        authorization = trust.get('authorization') or {}
        return (
            'trust',
            'The coordinator has not authorized this Mac to serve (trust %s, %s).'
            % (trust.get('trust_level'), authorization.get('reason') or authorization.get('path')),
        )
    if not raw.get('warm_models'):
        return (
            'model_not_loaded',
            'No model is loaded (an idle unload or a failed load); base rewards pause while '
            'unloaded.',
        )
    system = raw.get('system') if isinstance(raw.get('system'), dict) else {}
    pressure = memory_pressure(raw, hardware)
    if pressure is not None and pressure >= PRESSURE_LIMIT:
        return 'memory_pressure', 'Memory pressure is %.2f; Darkbloom needs below 0.80.' % pressure
    thermal = system.get('thermal_state') or (hardware or {}).get('thermal')
    if isinstance(thermal, str) and thermal.lower() == 'critical':
        return 'thermal', 'The Mac is thermally critical.'
    if pressure is None:
        return (
            'unknown',
            'BloomGauge can’t read this Mac’s memory pressure (Darkbloom needs it below 0.80). '
            'Every other link it can see holds: the coordinator may also not list this Mac as '
            'runtime-verified, or it reconnected too often (90% of each epoch must be connected).',
        )
    return (
        'unknown',
        'Every link BloomGauge can see holds: the coordinator may not list this Mac as '
        'runtime-verified, or it reconnected too often (90% of each epoch must be connected).',
    )


# ---- external read-only sources ---------------------------------------------------------------


def parse_vm_stat(text):
    """Darkbloom's memory pressure (SystemMetrics.swift) from `vm_stat`: used = active + wired
    + compressor; total = used + inactive + speculative + free_count, where vm_stat's "Pages
    free" is free_count - speculative. None when the output is unreadable."""
    if not isinstance(text, str):
        return None
    pages = {}
    for line in text.splitlines():
        key, _, value = line.partition(':')
        name = VM_FIELDS.get(key.strip().strip('"'))
        if name and value.strip().rstrip('.').isdigit():
            pages[name] = int(value.strip().rstrip('.'))
    if len(pages) != len(VM_FIELDS):
        return None
    used = pages['active'] + pages['wired'] + pages['compressor']
    total = used + pages['inactive'] + 2 * pages['speculative'] + pages['free']
    return min(1.0, used / total) if total > 0 else None


class VmStat:
    """Darkbloom's memory pressure on this Mac, read with `vm_stat` (read-only, a few ms) at
    most every VM_STAT_SECONDS; None when it can't be read."""

    def __init__(self, runner=subprocess.run, interval=VM_STAT_SECONDS):
        self.runner, self.interval = runner, interval
        self.lock = threading.Lock()
        self.value, self.at = None, None

    def __call__(self, now):
        with self.lock:
            if self.at is not None and 0 <= now - self.at < self.interval:
                return self.value
            self.at = now
        try:
            result = self.runner(
                list(VM_STAT),
                capture_output=True,
                text=True,
                timeout=VM_STAT_TIMEOUT_SECONDS,
            )
            value = parse_vm_stat(result.stdout) if result.returncode == 0 else None
        except (OSError, subprocess.SubprocessError, ValueError):
            value = None
        with self.lock:
            self.value = value
        return value


VM = VmStat()


class PmsetSleeps:
    """macOS sleeps from `pmset -g log` (read-only, ~1.5 s of CPU for ~12 MB), read in the
    background at most every PMSET_INTERVAL_SECONDS and only when a gap in readings needs it.
    Returns (first time in the log, [(start, end, reason)]) or None before the first read."""

    def __init__(self, runner=subprocess.run, interval=PMSET_INTERVAL_SECONDS):
        self.runner, self.interval = runner, interval
        self.lock = threading.Lock()
        self.data, self.tried, self.reading = None, None, False

    def __call__(self, now, needed=True):
        with self.lock:
            due = (
                needed
                and not self.reading
                and (self.tried is None or not 0 <= now - self.tried < self.interval)
            )
            if due:
                self.reading, self.tried = True, now
            data = self.data
        if due:
            threading.Thread(target=self.read, daemon=True).start()
        return data

    def read(self):
        try:
            result = self.runner(
                ['/usr/bin/nice', '-n', '10', '/usr/bin/pmset', '-g', 'log'],
                capture_output=True,
                text=True,
                errors='replace',
                timeout=PMSET_TIMEOUT_SECONDS,
            )
            if result.returncode == 0:
                parsed = parse_pmset(result.stdout)
                with self.lock:
                    self.data = parsed
        except (OSError, subprocess.SubprocessError, ValueError):
            log.debug('pmset log unavailable', exc_info=True)
        finally:
            with self.lock:
                self.reading = False


class WatchdogLog:
    """Darkbloom's ~/.darkbloom/watchdog.log (read-only, its last READ_LIMIT bytes), parsed again
    only when the file changed and at most every WATCHDOG_INTERVAL_SECONDS."""

    def __init__(self, home, interval=WATCHDOG_INTERVAL_SECONDS):
        self.path = pathlib.Path(home) / '.darkbloom' / 'watchdog.log'
        self.interval = interval
        self.events, self.read_at, self.stat = [], None, None

    def __call__(self, now):
        if self.read_at is not None and 0 <= now - self.read_at < self.interval:
            return self.events
        self.read_at = now
        try:
            stat = self.path.stat()
            key = (stat.st_mtime, stat.st_size)
            if key != self.stat:
                with open(self.path, 'rb') as handle:
                    if stat.st_size > READ_LIMIT:
                        handle.seek(-READ_LIMIT, 2)
                    text = handle.read(READ_LIMIT).decode('utf-8', 'replace')
                self.events, self.stat = parse_watchdog(text), key
        except OSError:
            self.events, self.stat = [], None
        return self.events


def autopilot_changing(raw, now=None):
    """Darkbloom Autopilot is changing this Mac's models: autopilot.state()'s commandRunning
    (`autopilot_phase` transitioning or recovering, ProviderLoop+AutopilotControl.swift:29-31, or
    a command in flight in the snapshot). Darkbloom refuses new work meanwhile, by design."""
    if not isinstance(raw, dict):
        return False
    try:
        import autopilot

        return bool(autopilot.state(raw, now=now).get('commandRunning'))
    except Exception:
        phase = raw.get('autopilot_phase', raw.get('autopilotPhase'))
        return isinstance(phase, str) and phase.strip().lower() in ('transitioning', 'recovering')


def account_shared(query, account, device, now):
    """Another Mac earns on this account: jobs from providers never verified as this Mac's
    (older than 15 minutes, so a new session's id has had time to be verified), or two base
    rows in one settlement. `query(sql, args)` returns rows, or None for a missing table. Base
    rows then can't be told apart; the restart budget uses it too (guardian_budget, Review A5)."""
    if not account:
        return False
    if device:
        row = query(
            """SELECT COUNT(*) FROM opt_credits c WHERE c.account=? AND c.at>=? AND c.at<?
            AND c.model!='base_reward' AND c.provider!='' AND NOT EXISTS(
            SELECT 1 FROM opt_identity i WHERE i.device=? AND i.provider=c.provider)""",
            (account, now - 86400, now - 900, device),
        )
        if row and row[0][0] >= SHARED_MIN_JOBS:
            return True
    rows = query(
        "SELECT at FROM credits WHERE account=? AND at>=? AND model='base_reward' ORDER BY at",
        (account, now - 86400),
    )
    times = [r[0] for r in rows or () if finite(r[0])]
    return any(b - a < 60 for a, b in zip(times, times[1:]))


def read_small_json(path):
    """A small JSON object from one of Darkbloom's files, or None (read-only)."""
    try:
        path = pathlib.Path(path)
        if path.stat().st_size > READ_LIMIT:
            return None
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


# ---- the ledger -------------------------------------------------------------------------------


class Ledger:
    """Per-minute evidence for the trailing HORIZON_SECONDS, read from history.sqlite3 with
    SELECTs only. `history` needs .db (sqlite3 connection) and .lock. A full read happens first
    and every REBUILD_SECONDS; otherwise each refresh reads the recent tail of the large tables
    (credits, samples, energy, readiness) and the small ones in full."""

    def __init__(self, history):
        self.h = history
        self.scope = None
        self.built_at = None
        self.lo = None
        self.clear()

    def clear(self):
        self.jobs = {}  # epoch minute -> [paid jobs of this Mac, latest credit time]
        self.base = []  # sorted base_reward row times (account-wide)
        self.amounts = {}  # base row time -> micro-USD
        self.samples = {}  # epoch minute -> samples
        self.last_sample = None
        self.power = {}  # epoch minute -> 'battery' | 'ac'
        self.ready = {}  # epoch minute -> (verified-ready seconds, model)
        self.coverage = []  # [(start, end)] earnings-poll coverage
        self.coverage_known = False
        self.events = []  # [(at, kind, model, detail)]
        self.stops = []  # [(at, 'stop' | 'start')] from the decision journal
        self.sessions = {}  # provider session id -> (start, end, end reason)
        self.incidents = []  # [(start, end, scope, key, detail)]
        self.shared = False
        self.shared_checked = None
        self.base_ever = None  # any base row on record: this Mac's tier gets base rewards

    # -- reading --

    def query(self, sql, args=()):
        try:
            with self.h.lock:
                return self.h.db.execute(sql, args).fetchall()
        except sqlite3.OperationalError:
            return None  # a table this version doesn't have yet

    def refresh(self, account, device, now):
        lo = int((now - HORIZON_SECONDS) // 60) * 60
        full = (
            self.scope != (account, device)
            or self.built_at is None
            or not 0 <= now - self.built_at < REBUILD_SECONDS
        )
        if full:
            # Base rewards once seen stay known for this account (B7: no full rescan each rebuild).
            known = self.base_ever is True and self.scope == (account, device)
            self.clear()
            self.base_ever = True if known else None
            self.scope, self.built_at = (account, device), now
        self.lo = lo
        credit_from = lo if full else max(lo, int((now - CREDIT_TAIL_SECONDS) // 60) * 60)
        local_from = lo if full else max(lo, int((now - LOCAL_TAIL_SECONDS) // 60) * 60)
        if account:
            if self.shared_checked is None or not 0 <= now - self.shared_checked < 3600:
                self.shared = self.other_macs(account, device, now)
                self.shared_checked = now
            self.read_credits(account, device, credit_from, now)
            if self.base_ever is None or not self.base_ever and full:
                # Bounded to the last BASE_EVER_SECONDS on the (account, at) index: a Mac that
                # gets base rewards gets one every eligible 5 minutes (Review B7: this scanned
                # every credit of the account under the history lock, 0.7 s on 309 k rows).
                row = self.query(
                    "SELECT 1 FROM credits WHERE account=? AND at>=? AND model='base_reward' "
                    'LIMIT 1',
                    (account, now - BASE_EVER_SECONDS),
                )
                self.base_ever = bool(row)
        self.read_samples(local_from, now)
        if account and device:
            self.read_power(account, device, local_from, now)
            self.read_ready(account, device, local_from, now)
        self.read_small(account, device, lo, now)
        self.trim(lo)

    def chunks(self, start, end):
        while start < end:
            yield start, min(end, start + CHUNK_SECONDS)
            start += CHUNK_SECONDS

    def other_macs(self, account, device, now):
        """Another Mac earns on this account (account_shared). Its jobs then don't count here,
        and base rows can't be told apart: this Mac's own readiness stands in for them."""
        return account_shared(self.query, account, device, now)

    def read_credits(self, account, device, start, now):
        for minute in [m for m in self.jobs if m >= start // 60]:
            del self.jobs[minute]
        cut = bisect.bisect_left(self.base, start)
        for t in self.base[cut:]:
            self.amounts.pop(t, None)
        del self.base[cut:]
        for a, b in self.chunks(start, now + SKEW_SECONDS):
            rows = self.query(
                'SELECT at,model,micro_usd FROM credits WHERE account=? AND at>=? AND at<?',
                (account, a, b),
            )
            mine = None
            if self.shared and device:
                mine = self.query(
                    """SELECT c.at FROM opt_credits c WHERE c.account=? AND c.at>=? AND c.at<?
                    AND c.model!='base_reward' AND EXISTS(SELECT 1 FROM opt_identity i
                    WHERE i.device=? AND i.provider=c.provider)""",
                    (account, a, b, device),
                )
            for at, model, micro in rows or ():
                if not finite(at):
                    continue
                if model == 'base_reward':
                    bisect.insort(self.base, at)
                    self.amounts[at] = micro
                elif mine is None:
                    self.add_job(at)
            for (at,) in mine or ():
                if finite(at):
                    self.add_job(at)

    def add_job(self, at):
        entry = self.jobs.setdefault(int(at // 60), [0, at])
        entry[0] += 1
        entry[1] = max(entry[1], at)

    def read_samples(self, start, now):
        for minute in [m for m in self.samples if m >= start // 60]:
            del self.samples[minute]
        for a, b in self.chunks(start, now + SKEW_SECONDS):
            for minute, count, latest in (
                self.query(
                    'SELECT at/60,COUNT(*),MAX(at) FROM samples WHERE at>=? AND at<? '
                    'GROUP BY at/60',
                    (int(a), int(b)),
                )
                or ()
            ):
                self.samples[int(minute)] = count
                if self.last_sample is None or latest > self.last_sample:
                    self.last_sample = latest

    def read_power(self, account, device, start, now):
        for minute in [m for m in self.power if m >= start // 60]:
            del self.power[minute]
        rows = self.query(
            """SELECT at,power_source,SUM(seconds) FROM energy_minutes WHERE account=? AND
            device=? AND at>=? AND at<? GROUP BY at,power_source""",
            (account, device, int(start), int(now) + SKEW_SECONDS),
        )
        seconds = {}
        for at, source, total in rows or ():
            entry = seconds.setdefault(int(at // 60), [0, 0])
            entry[1 if source in ('Battery Power', 'UPS Power') else 0] += total or 0
        for minute, (ac, battery) in seconds.items():
            if battery >= POWER_SECONDS:
                self.power[minute] = 'battery'
            elif ac >= POWER_SECONDS:
                self.power[minute] = 'ac'

    def read_ready(self, account, device, start, now):
        for minute in [m for m in self.ready if m >= start // 60]:
            del self.ready[minute]
        for at, model, seconds in (
            self.query(
                """SELECT at,model,seconds FROM opt_ready_minutes WHERE account=? AND device=?
                AND at>=? AND at<?""",
                (account, device, int(start), int(now) + SKEW_SECONDS),
            )
            or ()
        ):
            minute = int(at // 60)
            if finite(seconds) and seconds > self.ready.get(minute, (0, None))[0]:
                self.ready[minute] = (seconds, model)

    def read_small(self, account, device, lo, now):
        rows = self.query(
            'SELECT start,end FROM opt_coverage WHERE account=? AND end>=? AND start<=?',
            (account, lo, now),
        )
        self.coverage = sorted(
            (r[0], min(r[1], now)) for r in rows or () if finite(r[0]) and finite(r[1])
        )
        self.coverage_known = bool(self.coverage)
        if not self.coverage and account:
            cached = self.query(
                'SELECT data FROM cache WHERE key=?', ('credit-coverage:' + account,)
            )
            try:
                value = json.loads(cached[0][0]) if cached else None
                if value and finite(value.get('start')) and finite(value.get('end')):
                    self.coverage = [(value['start'], min(value['end'], now))]
                    self.coverage_known = True
            except (ValueError, TypeError, AttributeError):
                pass
        self.events = [
            (r[0], r[1], r[2], r[3] or '')
            for r in self.query(
                """SELECT at,kind,model,detail FROM opt_events WHERE account=? AND device=? AND
                at>=? AND at<=? ORDER BY at""",
                (account, device, lo - CAUSE_WINDOW_SECONDS, now),
            )
            or ()
        ]
        self.stops = [
            (r[0], 'stop' if r[1].startswith('Darkbloom stopped') else 'start')
            for r in self.query(
                """SELECT at,reason FROM optimizer_decisions WHERE account=? AND device=? AND
                updated>=? AND at<=? AND (reason LIKE 'Darkbloom stopped%'
                OR reason LIKE 'Darkbloom started%') ORDER BY at""",
                (account, device, lo, now),
            )
            or ()
        ]
        latest = self.query('SELECT MAX(id) FROM provider_sessions')
        if latest and latest[0][0] is not None:
            # Open sessions can end and new ones appear; closed ones don't change.
            reread = [i for i, s in self.sessions.items() if s[1] is None]
            since = min(reread + [max(self.sessions, default=0) + 1])
            since = max(since, latest[0][0] - 399)
            for ident, data in (
                self.query('SELECT id,data FROM provider_sessions WHERE id>=?', (since,)) or ()
            ):
                try:
                    value = json.loads(data)
                    started, ended = value.get('startedAt'), value.get('endedAt')
                except (ValueError, TypeError, AttributeError):
                    continue
                if finite(started) and started > now:
                    continue
                if finite(ended) and ended > now:
                    ended = None  # a replay at an earlier instant: still open then
                self.sessions[ident] = (started, ended, value.get('endReason') if ended else None)
        self.incidents = [
            (r[0], r[1], r[2], r[3], r[4] or '')
            for r in self.query(
                """SELECT start,end,scope,key,detail FROM network_incidents WHERE start>=?
                AND start<=? ORDER BY start""",
                (lo - 6 * 3600, now),
            )
            or ()
            if finite(r[0]) and finite(r[1]) and r[1] >= lo
        ]

    def trim(self, lo):
        first = lo // 60
        for table in (self.jobs, self.samples, self.power, self.ready):
            for minute in [m for m in table if m < first - JOB_GAP_MINUTES - 1]:
                del table[minute]
        cut = bisect.bisect_left(self.base, lo - EPOCH_SECONDS)
        for t in self.base[:cut]:
            self.amounts.pop(t, None)
        del self.base[:cut]
        for ident in [i for i, s in self.sessions.items() if finite(s[1]) and s[1] < lo]:
            del self.sessions[ident]

    # -- derived --

    @property
    def last_job(self):
        return self.jobs[max(self.jobs)][1] if self.jobs else None

    @property
    def last_base(self):
        return self.base[-1] if self.base else None

    @property
    def base_known(self):
        """Darkbloom pays this Mac base rewards (Macs under 24 GB get none: then ready-idle and
        dark minutes look alike and missing base rows mean nothing)."""
        return bool(self.base or self.base_ever)

    @property
    def coverage_end(self):
        return max((end for _, end in self.coverage), default=None)

    def covered(self, first, count):
        if not self.coverage_known:
            return [True] * count
        flags = [False] * count
        for start, end in self.coverage:
            low = max(0, math.ceil((start - 30) / 60) - first)
            high = min(count, math.floor((end - 30) / 60) - first + 1)
            for k in range(low, high):
                flags[k] = True
        return flags


# ---- attribution ------------------------------------------------------------------------------


class Evidence:
    """Everything a dark run's cause can come from, sorted for bisect."""

    def __init__(self, ledger, pauses, sleeps, watchdog, marker):
        events = ledger.events
        self.actions = sorted(
            [
                e
                for e in events
                if e[1] in BG_ACTIONS and not (e[1] == 'switching' and 'manual' in e[3].lower())
            ]
            + [e for e in events if e[1] == 'manager' and e[3].startswith('Loading ')]
        )
        self.action_times = [e[0] for e in self.actions]
        self.manual = sorted(
            e
            for e in events
            if e[1] in ('manual-requested', 'manual-cancelled')
            or (e[1] == 'switching' and 'manual' in e[3].lower())
        )
        self.switched = sorted(e[0] for e in events if e[1] == 'switched')
        self.pauses = pauses
        self.pmset_from, self.sleeps = sleeps if sleeps else (None, [])
        self.promotions = [(at, detail) for at, kind, detail in watchdog if kind == 'promoted']
        self.restarts = [at for at, kind, _ in watchdog if kind in ('restart', 'failed-start')]
        self.marker = marker or {}
        self.incidents = ledger.incidents
        self.session_ends = sorted(
            (s[1], s[2]) for s in ledger.sessions.values() if finite(s[1]) and s[2]
        )
        self.session_starts = sorted(s[0] for s in ledger.sessions.values() if finite(s[0]))

    def actions_between(self, start, end):
        low = bisect.bisect_left(self.action_times, start)
        return self.actions[low : bisect.bisect_left(self.action_times, end)]

    def sleep_overlap(self, start, end):
        best = None
        for s, e, reason in self.sleeps:
            overlap = min(end, e) - max(start, s)
            if overlap > 0 and (best is None or overlap > best[1]):
                best = (reason, overlap, s)
        return best

    def incident_overlap(self, start, end):
        best = None
        for s, e, scope, key, detail in self.incidents:
            overlap = min(end, e) - max(start, s)
            if overlap > 0 and (best is None or overlap > best[0]):
                best = (overlap, s, e, scope, key)
        return best


def describe_action(event):
    at, kind, model, detail = event
    name = stall_recovery.model_words(model) if model else 'the model'  # a display name
    if kind == 'stall-restart':
        return 'the stall ladder restarted %s at %s' % (name, clock(at))
    if kind == 'failed':
        return 'a BloomGauge switch to %s failed at %s' % (name, clock(at))
    if kind == 'recovered':
        return 'BloomGauge restored %s at %s' % (name, clock(at))
    if kind == 'load-failed':
        return '%s failed to load at %s' % (name, clock(at))
    if kind == 'combos-started':
        return 'BloomGauge started a pair test at %s' % clock(at)
    if kind == 'manager':
        return 'BloomGauge reloaded %s at %s' % (name, clock(at))
    return 'BloomGauge restarted Darkbloom for %s at %s' % (name, clock(at))


def attribute(start, end, asleep, ev, lookup):
    """(cause, confidence, detail, [other evidence]) for the dark run [start, end).

    lookup(minute) -> {'state', 'awake', 'battery', 'ready'} for the minutes around the run."""
    length = max(60, end - start)
    first = int(start // 60)
    if asleep:
        sleep = ev.sleep_overlap(start, end)
        if sleep:
            reason, overlap, at = sleep
            return (
                'sleep',
                'high' if overlap >= 0.5 * length else 'medium',
                'Mac asleep: %s (%s).' % (SLEEP_WORDS.get(reason, reason.lower()), day_clock(at)),
                [],
            )
        if ev.pmset_from is not None and start >= ev.pmset_from:
            return (
                'unknown',
                'low',
                'No readings and no macOS sleep logged: the Mac was off or BloomGauge was closed.',
                [],
            )
        if any(lookup(m)['battery'] for m in range(first - 10, first)):
            return 'sleep', 'medium', 'Mac asleep or off after running on battery.', []
        return 'sleep', 'low', 'No readings: the Mac was asleep or off, or BloomGauge closed.', []
    found = []
    for pause_start, pause_end in ev.pauses:
        overlap = min(end, pause_end) - max(start, pause_start)
        if overlap > 0 and (pause_start <= start + 120 or overlap >= 0.5 * length):
            found.append(('user', 'high', 'You stopped Darkbloom at %s.' % clock(pause_start)))
            break
    for at, kind, model, detail in ev.manual:
        if start - CAUSE_WINDOW_SECONDS <= at < start + TRIGGER_AFTER_SECONDS:
            confidence = 'high' if at >= start - CLOSE_SECONDS else 'medium'
            found.append(('user', confidence, 'Your model pick at %s.' % clock(at)))
            break
    incident = ev.incident_overlap(start, end)
    if incident and incident[0] >= 0.5 * length:
        found.append(
            (
                'network',
                'high',
                'A Darkbloom %s problem from %s.' % (incident[3], clock(incident[1])),
            )
        )
    actions = ev.actions_between(start - CAUSE_WINDOW_SECONDS, start + TRIGGER_AFTER_SECONDS)
    responses = [
        'During it, ' + describe_action(a) + '.'
        for a in ev.actions_between(start + TRIGGER_AFTER_SECONDS, end - 120)
        if a[1] != 'failed'
    ][:1] + [
        'During it, you picked %s at %s.' % (
            stall_recovery.model_words(m[2]) if m[2] else 'a model', clock(m[0])
        )
        for m in ev.manual
        if start + TRIGGER_AFTER_SECONDS <= m[0] < end
    ][:1]
    if not actions:
        # A failed switch that nothing recovered can leave Darkbloom drained, and dark only
        # later (Sep 26: failed at 01:09, the idle unload ended base rewards at 02:04).
        failed = [a for a in ev.actions_between(start - 2 * 3600, start) if a[1] == 'failed']
        if failed and not any(failed[-1][0] < t < start for t in ev.switched) and not any(
            a[1] == 'recovered' and failed[-1][0] < a[0] < start
            for a in ev.actions_between(failed[-1][0], start)
        ):
            text = describe_action(failed[-1])
            found.append(
                (
                    'bloomgauge',
                    'medium',
                    text[0].upper() + text[1:] + ', and nothing brought Darkbloom back.',
                )
            )
    if actions:
        before = [a for a in actions if a[0] <= start + 60]
        failed = [
            a for a in ev.actions_between(start - CAUSE_WINDOW_SECONDS, end) if a[1] == 'failed'
        ]
        stall = [a for a in actions if a[1] == 'stall-restart']
        action = (
            failed[0] if failed else stall[-1] if stall else before[-1] if before else actions[0]
        )
        text = describe_action(action)
        ready_at = next((t for t in ev.switched if action[0] <= t < end), None)
        if ready_at is not None and end - ready_at >= 5 * 60 and action[1] != 'failed':
            text += '; no base reward for %d min after it was loaded' % (
                (end - ready_at) // 60
            )
        confidence = 'high' if action[0] >= start - CLOSE_SECONDS else 'medium'
        found.append(('bloomgauge', confidence, text[0].upper() + text[1:] + '.'))
    for at, version in ev.promotions:
        if at - UPDATE_BEFORE_SECONDS <= start <= at + 120:
            found.append(
                (
                    'darkbloom-update',
                    'medium',
                    'Darkbloom updated itself (v%s promoted at %s).' % (version, clock(at)),
                )
            )
            break
    for at in ev.restarts:
        if start - CLOSE_SECONDS <= at < end:
            found.append(
                (
                    'darkbloom-update',
                    'medium',
                    "Darkbloom's watchdog restarted its provider at %s." % clock(at),
                )
            )
            break
    exited = ev.marker.get('exited_at')
    if (
        ev.marker.get('exit_cause') == 'update'
        and finite(exited)
        and start - CLOSE_SECONDS <= exited < end
    ):
        found.append(('darkbloom-update', 'medium', 'Darkbloom restarted to update itself.'))
    if incident and incident[0] < 0.5 * length:
        found.append(
            (
                'network',
                'medium',
                'A Darkbloom %s problem from %s.' % (incident[3], clock(incident[1])),
            )
        )
    if not lookup(first - 1)['awake'] and lookup(first - 1)['state'] is not None:
        found.append(
            (
                'sleep',
                'medium',
                'Not eligible for %d min after the Mac woke at %s (Darkbloom reconnecting or '
                'reloading its model).' % (max(1, (end - start) // 60), clock(start)),
            )
        )
    before = [lookup(m) for m in range(first - IDLE_UNLOAD_MINUTES, first)]
    if sum(1 for b in before if b['state'] == 'R' and b['awake']) >= 0.9 * IDLE_UNLOAD_MINUTES:
        found.append(
            (
                'idle-unload',
                'medium',
                'No paid job for %d+ min, then no base reward: Darkbloom unloaded the idle model.'
                % IDLE_UNLOAD_MINUTES,
            )
        )
    for at, reason in ev.session_ends:
        if start - CLOSE_SECONDS <= at <= start + 300 and reason == 'service_stopped':
            k = bisect.bisect_left(ev.session_starts, at)
            if k >= len(ev.session_starts) or ev.session_starts[k] > at + 300:
                found.append(
                    (
                        'user',
                        'low',
                        'Darkbloom stopped outside BloomGauge at %s (the Darkbloom app, the '
                        'command line, or a crash).' % clock(at),
                    )
                )
                break
    after = [a for a in ev.actions_between(end - 120, end + 300) if a[1] != 'failed']
    ended = ['Ended after ' + describe_action(after[0]) + '.'] if after else []
    if found:
        cause, confidence, detail = found[0]
        return cause, confidence, detail, [f[2] for f in found[1:]] + responses + ended
    minutes = range(first, int(end // 60))
    ready = sum(1 for m in minutes if lookup(m)['ready'])
    detail = 'No recorded cause.'
    if ready >= 0.5 * len(minutes):
        detail += ' BloomGauge saw the model ready, but Darkbloom paid no base reward.'
    return 'unknown', 'low', detail, responses + ended


# ---- the verdict ------------------------------------------------------------------------------


class GuardianVerdict:
    """Health from Darkbloom's verdict. health() is the /api/guardian/health payload, current()
    the verdict alone, stall_signal() what the stall ladder can use. The analysis runs at most
    every REFRESH_SECONDS (loop() keeps it fresh in the app) and never writes anything.

    context(now) -> {'account', 'device', 'raw' (daemon-state), 'busy' (a BloomGauge provider
    command in flight), 'disabled' (agent_disabled: G1's launchctl reading), 'hardware',
    'outage' (network_health.outage), 'peers' (network_evidence.own_windows)}; missing keys mean
    unknown. It is called without this
    object's lock held, so it may take the collector's and optimizer's locks."""

    def __init__(
        self, history, home=None, context=None, sleeps=None, watchdog=None, marker=None, clock=None
    ):
        self.h = history
        self.home = pathlib.Path(home) if home else None
        self.context = context or (lambda now: {})
        self.sleeps = sleeps or (lambda now, needed=True: None)
        self.watchdog = watchdog or (WatchdogLog(self.home) if self.home else (lambda now: []))
        self.marker = marker or (
            (lambda: read_small_json(self.home / '.darkbloom' / 'provider-run.json'))
            if self.home
            else (lambda: None)
        )
        self.clock = clock or time.time
        self.ledger = Ledger(history)
        self.lock = threading.RLock()
        self.result, self.result_at = None, None
        self.sleep_seen = False
        self.normal_quiet = guardian_quiet.NormalQuiet()
        # Beta 54: verdict.outside (Outside above), display only.
        self.outside = Outside(self.ledger.query, usual_load(history), cell_usual(self.ledger.query))

    # -- public --

    def fresh(self, now):
        return self.result is not None and 0 <= now - self.result_at < REFRESH_SECONDS

    def health(self, now=None):
        now = self.clock() if now is None else now
        with self.lock:
            if self.fresh(now):
                return self.result
        try:
            ctx = self.context(now) or {}
        except Exception:
            log.exception('Guardian context unavailable')
            ctx = {}
        with self.lock:
            if not self.fresh(now):
                started = time.monotonic()
                result = self.analyze(now, ctx)
                result['ledger']['refreshMs'] = round(1000 * (time.monotonic() - started))
                self.result, self.result_at = result, now
            return self.result

    def current(self, now=None):
        return self.health(now)['verdict']

    def loop(self, stop, first_delay=30):
        """Keep the verdict fresh for readers that never compute it (the stall ladder)."""
        delay = first_delay
        while not stop.wait(delay):
            delay = REFRESH_SECONDS
            try:
                self.health()
            except Exception:
                log.exception('Guardian verdict refresh failed')

    def latest(self, now=None):
        """The latest analysis when it is at most LATEST_SECONDS old, else None. Never computes
        or waits (the shadow loop, G11, reads it every 15 s from its own thread, as the stall
        ladder reads stall_signal). The result is shared: read it, never change it."""
        now = self.clock() if now is None else now
        result = self.result
        if not isinstance(result, dict) or not finite(result.get('at')):
            return None
        return result if 0 <= now - result['at'] <= LATEST_SECONDS else None

    def stall_signal(self, now=None):
        """For the stall ladder (stall_recovery.assess(verdict=...)): Darkbloom's view of the
        current quiet spell from the latest analysis, or None when it is older than two
        refreshes. Never computes or waits, so the control loop can call it under its lock.
        silenceSeconds counts awake time only; basePaid: Darkbloom still counts the Mac
        eligible; demandHeld: the model's network demand is there and held since work stopped."""
        now = self.clock() if now is None else now
        result = self.result
        if result is None or not 0 <= now - result['at'] <= 2 * REFRESH_SECONDS + 30:
            return None
        verdict = result['verdict']
        demand = verdict.get('demand') or {}
        peers = verdict.get('peers') or {}
        shared = bool((result.get('ledger') or {}).get('accountShared'))
        return {
            'code': verdict['code'],
            'model': verdict.get('model'),
            'since': verdict.get('since'),
            'silenceSeconds': 60 * (verdict.get('minutes') or 0),
            # Another Mac's base reward never proves this one eligible (Review B2).
            'basePaid': verdict['code'] == 'base_only' and not shared,
            # Held only when measured: an unknown ratio is not "held" (Review B1).
            'demandHeld': bool(demand.get('present') and demand.get('held') is True),
            'peersBusy': peers.get('busy'),
            'onBattery': bool(verdict.get('onBattery')),
            'accountShared': shared,
            'link': verdict.get('link'),
            'at': verdict['at'],
            # B23 (stall_recovery.base_lost): what the lost-base restart and its notice read.
            'reasons': list(verdict.get('reasons') or ()),
            'providerOnline': verdict.get('providerOnline'),
            'lastBaseAt': verdict.get('lastBaseAt'),
            'missedEpochs': verdict.get('missedEpochs'),
            'baseMissedEpochs': verdict.get('baseMissedEpochs'),
            'baseSince': verdict.get('baseSince'),
            # b53: the model's normal quiet (guardian_quiet), for stall_recovery.quiet_seconds.
            'quiet': verdict.get('quiet'),
            'drought': verdict.get('drought'),
        }

    # -- analysis --

    def analyze(self, now, ctx):
        account, device = ctx.get('account') or '', ctx.get('device') or ''
        raw = ctx.get('raw') if isinstance(ctx.get('raw'), dict) else {}
        L = self.ledger
        L.refresh(account, device, now)
        first = L.lo // 60
        count = max(0, int(now // 60) - first)  # the current minute isn't over
        recent = [t for t in L.base if t >= now - 2 * 3600][-OFFSET_ROWS:]
        rows = recent if len(recent) >= 3 else L.base[-OFFSET_ROWS:]
        offset, spread = settlement_offset(rows)
        # The phases the newest row may be read by (live_phases): one, or two right after a
        # coordinator restart moved the phase; every count below takes the more lenient one.
        grids = live_phases(rows) or [DEFAULT_OFFSET_SECONDS]
        cover_end = L.coverage_end
        visible = now - SETTLE_LAG_SECONDS
        if L.coverage_known and cover_end is not None:
            visible = min(visible, cover_end - 30)
        settled = max(
            0, min(count, min(int(last_settlement(visible, g) // 60) for g in grids) + 1 - first)
        )
        # Another Mac on this account earns base rewards too, and base rows carry no device:
        # they can't make this Mac look eligible (Review B2). Its own records stand in: a minute
        # it was verified ready (loaded, trusted, counting) is R, as a paid epoch's minute is.
        shared = bool(L.shared)
        states = minute_states(first, count, L.jobs.keys(), () if shared else L.base)
        if shared:
            for i in range(count):
                if states[i] == 'D' and L.ready.get(first + i, (0, None))[0] >= READY_SECONDS:
                    states[i] = 'R'
        eligibility = shared or L.base_known  # minutes can be told R from D
        covered = L.covered(first, count) if account else [False] * count
        for i in range(count):
            if not covered[i] and states[i] != 'W':
                states[i] = 'U'
        awake = [L.samples.get(first + i, 0) >= AWAKE_SAMPLES for i in range(count)]
        # The sleep log is read once, then again only after a new gap in readings.
        gap = next((i for i in range(settled - 1, -1, -1) if not awake[i]), None)
        needed = gap is not None and (not self.sleep_seen or (first + gap) * 60 >= now - 2 * 3600)
        sleeps = None
        try:
            sleeps = self.sleeps(now, needed)
        except Exception:
            log.debug('Sleep log unavailable', exc_info=True)
        self.sleep_seen = self.sleep_seen or sleeps is not None
        # macOS sleep from pmset wins over readings: maintenance DarkWakes during a closed-lid
        # sleep wake BloomGauge for ~45 s at a time, which is not the Mac being awake.
        for start, end, _ in (sleeps or (None, []))[1]:
            low = max(0, int(math.ceil((start - 30) / 60)) - first)
            for k in range(low, min(count, int((end - 30) // 60) + 1 - first)):
                awake[k] = False
        battery = [L.power.get(first + i) == 'battery' for i in range(count)]
        ready = [L.ready.get(first + i, (0, None))[0] >= 30 for i in range(count)]
        try:
            marker = self.marker()
        except Exception:
            marker = None
        session_starts = [s[0] for s in L.sessions.values() if finite(s[0])]
        # Being paid again ends a stop: this Mac's jobs, and base rows only when they are its own.
        activity = ([] if shared else L.base) + [m * 60 + 30 for m in L.jobs]
        pauses = pause_intervals(L.stops, L.events, session_starts, now, activity)
        live_pause = self.outside_stop(marker, raw, ctx, L, now)
        if live_pause:
            pauses = merge_intervals(pauses + [live_pause])
        paused = [False] * count
        for start, end in pauses:
            low = max(0, int(start // 60) - first)
            for k in range(low, min(count, int(end // 60) + 1 - first)):
                paused[k] = True

        def lookup(minute):
            i = minute - first
            if 0 <= i < count:
                return {
                    'state': states[i],
                    'awake': awake[i],
                    'battery': battery[i],
                    'ready': ready[i],
                }
            return {'state': None, 'awake': False, 'battery': False, 'ready': False}

        # Without base rewards (Macs under 24 GB get none) ready-idle and dark look alike.
        runs = dark_runs(states, awake, settled) if eligibility else []
        try:
            watchdog = self.watchdog(now) or []
        except Exception:
            log.debug('Watchdog log unavailable', exc_info=True)
            watchdog = []
        evidence = Evidence(L, pauses, sleeps, watchdog, marker)
        dark = []
        for a, b, flag in runs:
            start, end = (first + a) * 60, (first + b) * 60
            cause, confidence, detail, also = attribute(start, end, not flag, evidence, lookup)
            dark.append(
                {
                    'start': start,
                    'end': end,
                    'minutes': b - a,
                    'darkMinutes': sum(1 for k in range(a, b) if states[k] == 'D'),
                    'asleep': not flag,
                    'onBatteryMinutes': sum(1 for k in range(a, b) if battery[k]),
                    'readyMinutes': sum(1 for k in range(a, b) if ready[k]),
                    'ongoing': b >= settled,
                    'cause': cause,
                    'confidence': confidence,
                    'detail': detail,
                    'alsoSeen': also,
                    '_range': (a, b),
                }
            )
        windows = {}
        for name, seconds in WINDOWS:
            windows[name] = self.window(
                first, settled, states, awake, paused, battery, dark, now - seconds, eligibility
            )
        verdict = self.verdict(
            now, {**ctx, 'marker': marker}, raw, L, first, count, states, awake, ready, pauses,
            grids, cover_end,
        )
        # Darkbloom 0.9.18 (#1344): base rewards missing on macOS < 27 or without App Attest.
        # Its reason in verdict.reasons is what keeps the stall ladder's B23 and G11 from
        # restarting or telling anyone for it (base_outside, below); always on.
        base = None
        try:
            base = base_outside(
                ctx.get('macos'), raw, verdict, L, ready, first, count, cover_end, now
            )
        except Exception:
            log.debug('Base reward check unavailable', exc_info=True)
        if base:
            verdict['reasons'].append(base['flag'])
        try:
            verdict['outside'] = self.outside(
                now,
                verdict.get('model'),
                ctx,
                verdict,
                test_requests(L.events, now - stall_recovery.EPISODE_LIMIT_SECONDS),
            )
        except Exception:
            log.debug('Outside reading unavailable', exc_info=True)
            verdict['outside'] = None
        # After Outside, whatever it returned (None too, e.g. beta 57's paid-in-10-min rule):
        # the base line is about base pay, so no such rule may hide it (with_base).
        verdict['outside'] = with_base(verdict['outside'], base, verdict.get('model'))
        shown = [
            {k: v for k, v in run.items() if not k.startswith('_')}
            for run in dark
            if run['minutes'] >= DARK_RUN_MINUTES
        ][-DARK_RUNS_SHOWN:][::-1]
        return {
            'at': now,
            'sli24h': windows['24h']['sli'],
            'sli7d': windows['7d']['sli'],
            'verdict': verdict,
            'settlementOffsetSec': offset,
            'settlement': {
                'offsetSec': offset,
                'spreadSec': spread,
                'rows': len(recent),
                'lastBaseAt': L.last_base,
                'lastAmountMicroUsd': L.amounts.get(L.last_base) if L.base else None,
                'nextAt': last_settlement(now, offset) + EPOCH_SECONDS
                if offset is not None
                else None,
            },
            'darkRuns': shown,
            'causesMinutes': windows['7d']['causes'],
            'windows': windows,
            'ledger': {
                'from': first * 60,
                'settledUntil': (first + settled) * 60,
                'baseReward': L.base_known,
                'accountShared': L.shared,
                # What makes a minute R: Darkbloom's base rows, or (several Macs on the
                # account) this Mac's own verified-ready records.
                'eligibility': 'local' if shared else 'base' if L.base_known else None,
                'coverageKnown': L.coverage_known,
                'sleepLog': evidence.pmset_from is not None,
                'refreshMs': None,
            },
        }

    def window(self, first, settled, states, awake, paused, battery, dark, since, base):
        low = max(0, min(settled, int(math.ceil(since / 60)) - first))
        c = dict.fromkeys(
            (
                'minutes',
                'wanted',
                'ready',
                'working',
                'readyIdle',
                'dark',
                'asleep',
                'paused',
                'unknown',
            ),
            0,
        )
        bat = {'wanted': 0, 'ready': 0, 'dark': 0}
        for i in range(low, settled):
            c['minutes'] += 1
            if not awake[i]:
                c['asleep'] += 1
            elif paused[i]:
                c['paused'] += 1
            elif states[i] == 'U':
                c['unknown'] += 1
            else:
                earning = states[i] in 'WR'
                c['wanted'] += 1
                c['ready' if earning else 'dark'] += 1
                if earning:
                    c['working' if states[i] == 'W' else 'readyIdle'] += 1
                if battery[i]:
                    bat['wanted'] += 1
                    bat['ready' if earning else 'dark'] += 1
        causes = dict.fromkeys(CAUSES, 0)
        for run in dark:
            a, b = run['_range']
            causes[run['cause']] += sum(
                1 for k in range(max(a, low), min(b, settled)) if states[k] == 'D'
            )
        ac_wanted = c['wanted'] - bat['wanted']
        return {
            'from': (first + low) * 60,
            'to': (first + settled) * 60,
            **c,
            'sli': rounded(c['ready'] / c['wanted']) if base and c['wanted'] else None,
            'sliOnAc': rounded((c['ready'] - bat['ready']) / ac_wanted)
            if base and ac_wanted
            else None,
            'onBattery': bat,
            'causes': {k: v for k, v in causes.items() if v},
        }

    def outside_stop(self, marker, raw, ctx, L, now):
        """Darkbloom stopped by a lifecycle command that wasn't BloomGauge's (the Darkbloom app's
        Pause, `darkbloom stop`) and not running since: (exited_at, now), else None.

        A `darkbloom restart` exits with the same cause, and its relaunch can fail ("launchctl
        bootstrap failed: 5"). A stop disables the launch agent; that restart leaves it enabled,
        so ctx 'disabled' False (launchctl says enabled) is no stop (WP4 W1). None or missing
        (launchctl couldn't tell) reads the marker alone, as before."""
        if not isinstance(marker, dict) or state_fresh(raw, now) or ctx.get('busy'):
            return None
        if ctx.get('disabled') is False:
            return None
        exited = marker.get('exited_at')
        if (
            marker.get('state') != 'clean'
            or marker.get('exit_cause') != 'lifecycle_command'
            or not finite(exited)
            or exited > now
        ):
            return None
        near = [
            e
            for e in L.events
            if e[1] in BG_ACTIONS and exited - CAUSE_WINDOW_SECONDS <= e[0] <= exited + 120
        ]
        return None if near else (exited, now)

    def verdict(self, now, ctx, raw, L, first, count, states, awake, ready, pauses, grids, cover):
        online = state_fresh(raw, now)
        model = (
            selection_key(raw.get('advertised_models'))
            or raw.get('current_model')
            or next((L.ready[m][1] for m in sorted(L.ready, reverse=True)), None)
        )
        power = (ctx.get('hardware') or {}).get('powerSource')
        out = {
            'at': now,
            'code': 'unknown',
            'since': None,
            'minutes': None,
            'reasons': [],
            'detail': '',
            'model': model or None,
            'confidence': 'medium',
            'providerOnline': bool(online),
            'onBattery': power in ('Battery Power', 'UPS Power')
            if power
            else L.power.get(int(now // 60) - 1) == 'battery',
            'lastJobAt': L.last_job,
            'lastBaseAt': L.last_base,
            'missedEpochs': 0,
            # B23 (unpaid_ready_epochs): ready epochs in a row without base, and their start.
            'baseMissedEpochs': None,
            'baseSince': None,
            'link': None,
            'linkDetail': None,
            'demand': None,
            'peers': None,
            # b53 (guardian_quiet): this model's normal quiet, and whether the current quiet spell
            # is within it (only ever true for base_only). For the UI: normal, usualGapMin, source.
            'quiet': None,
            # b53 add-on: a class drought in a base_only spell (stall_recovery.class_drought).
            'drought': None,
            # Beta 54: a cause outside this Mac for the status line (Outside), display only.
            'outside': None,
        }

        def awake_minutes(since):
            return sum(1 for i in range(max(0, int(since // 60) - first), count) if awake[i])

        def done(code, reason, detail, since=None, confidence='medium'):
            out.update(code=code, detail=detail, since=since, confidence=confidence)
            if reason:
                out['reasons'].append(reason)
            if since is not None:
                out['minutes'] = awake_minutes(since)
            return out

        if not ctx.get('account'):
            return done('unknown', 'no_account', 'No Darkbloom account yet.', confidence='low')
        if ctx.get('scope') == 'stopped':
            pause = ctx.get('paused') if isinstance(ctx.get('paused'), dict) else {}
            by = pause.get('by')
            if by in PAUSE_REASONS:
                said = pause.get('reason')
                detail = said[:300] if isinstance(said, str) and said.strip() else PAUSE_DETAILS[by]
                return done('paused', PAUSE_REASONS[by], detail, confidence='high')
            return done(
                'paused',
                'guardian_scope_stopped',
                'Darkbloom is set to stay stopped; BloomGauge leaves it stopped.',
                confidence='high',
            )
        if (
            L.last_sample is None
            or not -SKEW_SECONDS <= now - L.last_sample <= SAMPLES_STALE_SECONDS
        ):
            return done(
                'asleep',
                'no_samples',
                'No readings since %s: the Mac was asleep.' % clock(L.last_sample)
                if L.last_sample
                else 'No readings yet.',
                since=L.last_sample,
            )
        if cover is None or not -SKEW_SECONDS <= now - cover <= CREDITS_STALE_SECONDS:
            return done(
                'unknown',
                'credits_stale',
                'Earnings from Darkbloom are not up to date, so its verdict is unknown.',
                confidence='low',
            )
        pause = next((p for p in pauses if p[0] <= now <= p[1] + 1), None)
        if pause and not online:
            return done(
                'paused',
                'user_stopped',
                'You stopped Darkbloom at %s; BloomGauge leaves it stopped.' % clock(pause[0]),
                since=pause[0],
                confidence='high',
            )
        if not online:
            if ctx.get('busy'):
                return done('unknown', 'switching', 'BloomGauge is changing the model.')
            marker = ctx.get('marker') if isinstance(ctx.get('marker'), dict) else {}
            exited = marker.get('exited_at')
            if (
                marker.get('exit_cause') == 'update'
                and finite(exited)
                and 0 <= now - exited <= UPDATE_BEFORE_SECONDS
            ):
                return done(
                    'unknown',
                    'darkbloom_updating',
                    'Darkbloom stopped at %s to update itself.' % clock(exited),
                    since=exited,
                )
            seen = raw.get('written_at')
            if not (finite(seen) and seen <= now):
                ends = [s[1] for s in L.sessions.values() if finite(s[1])]
                seen = max(ends) if ends else None
            out.update(link='provider_offline', linkDetail='Darkbloom is not running.')
            return done(
                'offline',
                'provider_offline',
                'Darkbloom is not running while the Mac is awake, and nobody stopped it.',
                since=seen,
                confidence='high' if seen is not None and now - seen >= 120 else 'medium',
            )
        started = raw.get('started_at') if finite(raw.get('started_at')) else None
        last_job = L.last_job
        base = None
        if model and len(members(model) or [model]) == 1:
            try:
                base = self.quiet_baseline(ctx, model, now, bool(L.shared))
            except Exception:
                log.debug('Normal quiet unavailable', exc_info=True)
        out['quiet'] = quiet_view(base)
        # Quiet time counts from the last paid job, or from the start of a session that has
        # none yet; asleep minutes don't count (a sleeping Mac can't be routed work).
        quiet = max(last_job or 0, started or 0) or L.lo
        silence = awake_minutes(quiet)
        if (
            last_job is not None
            and (started is None or last_job >= started)
            and now - last_job < 60 * BASE_ONLY_MINUTES
            and silence < BASE_ONLY_MINUTES
        ):
            k = min(max(0, int(last_job // 60) - first), count)
            while k > 0 and states[k - 1] == 'W':
                k -= 1
            return done(
                'earning',
                None,
                'Paid jobs are arriving (the last at %s).' % clock(last_job),
                since=(first + k) * 60,
                confidence='high',
            )
        if ctx.get('busy'):
            return done('unknown', 'switching', 'BloomGauge is changing the model.')
        if autopilot_changing(raw, now):
            # Darkbloom 0.9.15: an Autopilot command in flight (transitioning) or still settling
            # (recovering) refuses new work by design; neither a stall nor dark.
            return done(
                'unknown',
                'autopilot_changing',
                'Darkbloom Autopilot is changing the models on this Mac.',
            )
        if L.shared:
            return self.shared_verdict(
                now, ctx, raw, first, count, ready, quiet, silence, out, done, awake_minutes
            )
        # Count epochs only after whatever last reset eligibility: the last base row, the
        # session start, waking, the end of a pause, BloomGauge's last provider command and,
        # with a model loaded, the start of the current ready stretch.
        actions = [e[0] for e in L.events if e[1] in BG_ACTIONS or e[1] == 'switched']
        ended = [p[1] for p in pauses if p[1] < now]
        reset = max(
            [started or 0, stretch(awake, first, count, now)] + actions[-1:] + ended[-1:]
        )
        if raw.get('warm_models'):
            loaded = stretch(ready, first, count, now)
            if loaded < now:
                reset = max(reset, loaded)
        visible = now - SETTLE_LAG_SECONDS
        if cover is not None:
            visible = min(visible, cover - 30)
        # Each phase the newest base row may be read by (live_phases) gives its own count; the
        # one with fewer missed epochs stands (on a tie, the row's own phase: the later epoch),
        # so a phase Darkbloom's coordinator just moved never counts the epoch that row paid
        # for as missed.
        readings = []
        for grid in grids:
            paid_until = paid_epoch_end(L.last_base, grid) if L.last_base else 0
            anchor = max(paid_until, reset)
            missed, epoch_start = (
                missed_epochs(anchor, visible, grid) if L.base_known else (0, None)
            )
            lost = (None, None)
            if L.base_known and L.last_base is not None:
                lost = unpaid_ready_epochs(paid_until, ready, first, count, visible, grid)
            readings.append((missed, lost[0] or 0, -paid_until, anchor, epoch_start, lost))
        missed, _, _, anchor, epoch_start, lost = min(readings, key=lambda r: r[:3])
        out['missedEpochs'] = missed
        if L.base_known and L.last_base is not None:
            out['baseMissedEpochs'], out['baseSince'] = lost
        if missed >= MISSED_EPOCHS:
            link, sentence = chain_link(raw, ctx.get('hardware'), now)
            out.update(link=link, linkDetail=sentence)
            outage = ctx.get('outage')
            if outage:
                return done(
                    'unknown',
                    'network_outage',
                    'No base reward for %d epochs, during a Darkbloom %s problem.'
                    % (missed, outage.get('scope', 'network')),
                    since=epoch_start,
                )
            return done(
                'not_eligible',
                'epochs_missed',
                'No base reward for %d epochs since %s while the Mac was awake and Darkbloom '
                'running: Darkbloom does not count this Mac as eligible. %s'
                % (missed, clock(epoch_start), sentence),
                since=epoch_start,
                confidence='high' if link != 'unknown' else 'medium',
            )
        if online and not raw.get('warm_models'):
            out['reasons'].append('model_not_loaded')
        if (
            silence >= BASE_ONLY_MINUTES
            and L.last_base is not None
            and L.last_base >= quiet
            and now - L.last_base <= 2 * EPOCH_SECONDS + SETTLE_LAG_SECONDS
        ):
            demand = out['demand'] = self.demand(model, quiet, now)
            # BloomGauge's own test requests: Darkbloom's public counter counts a served one, but
            # it is no network work (stall_recovery.quiet_run). Since this spell's start, as the
            # ladder bounds them (stall_recovery.assess), for the peers and the drought alike.
            probes = test_requests(L.events, quiet - stall_recovery.PROBE_LAG_SECONDS)
            # Macs like this one as the ladder reads them: those test requests and this Mac's
            # usual share on the model (the network level).
            usual = stall_recovery.usual_share(ctx.get('usual'), model)
            peers = out['peers'] = self.peers(ctx.get('peers'), model, now, probes, usual)
            held = bool(demand and demand['present'] and demand['held'] is not False)
            busy = bool(peers and peers['busy'])
            if held:
                out['reasons'].append('demand_held')
            if busy:
                out['reasons'].append('peers_busy')
            if demand and demand['held'] is False:
                out['reasons'].append('demand_fell')
            # b53 add-on: a class drought (stall_recovery.class_drought, as the ladder reads it):
            # Macs like this one loaded on the model get no work either while its demand is high.
            drought = (
                None
                if busy
                else stall_recovery.class_drought(
                    ctx.get('peers'), model, now, probes, (base or {}).get('peersLoadedP10')
                )
            )
            if drought and stall_recovery.drought_demand(
                (demand or {}).get('held'), (demand or {}).get('pressure')
            ):
                out['drought'] = drought
            # b53: within this model's normal quiet (its own spells, or Macs like it), unless
            # Macs like this one are busy on it or in a drought: no warning yet (Overview, Why
            # not earning?).
            normal = (
                bool(base)
                and not busy
                and not out.get('drought')
                and silence < out['quiet']['warnMinutes']
            )
            out['quiet']['normal'] = normal
            if normal:
                gap = out['quiet']['usualGapMin']
                return done(
                    'base_only',
                    'no_paid_jobs',
                    'Darkbloom pays the base reward, so this Mac is eligible. No paid job for %d '
                    'min, which is within %s’s usual idle gaps (%s%s).'
                    % (
                        silence,
                        stall_recovery.model_words(model),
                        out['quiet']['source'],
                        ': gaps up to about %d min' % gap if isinstance(gap, int) else '',
                    ),
                    since=quiet,
                    confidence='medium',
                )
            why = (
                ' while %s has network demand' % stall_recovery.model_words(model)
                if held
                else ' while Macs like this one get work'
                if busy
                else ' (its network demand fell)'
                if demand and demand['held'] is False
                else ''
            )
            return done(
                'base_only',
                'no_paid_jobs',
                'Darkbloom pays the base reward, so this Mac is eligible, but no paid job has '
                'arrived for %d min%s.' % (silence, why),
                since=quiet,
                confidence='high' if held or busy else 'medium',
            )
        if not L.base_known and silence >= BASE_ONLY_MINUTES:
            return done(
                'unknown',
                'no_base_reward',
                'No paid job for %d min, and Darkbloom pays this Mac no base reward to judge by.'
                % silence,
                since=quiet,
                confidence='low',
            )
        return done(
            'unknown',
            'waiting',
            'Too early to judge: waiting for the next settlement or a paid job.',
            since=anchor,
            confidence='low',
        )

    def shared_verdict(
        self, now, ctx, raw, first, count, ready, quiet, silence, out, done, awake_minutes
    ):
        """Several Macs on this account (Review B2): base rows carry no device, so another Mac's
        base reward never makes this Mac look eligible (no base_only, no SLI from base rows).
        This Mac's own evidence decides instead: its earning chain as BloomGauge sees it
        (chain_link) and the minutes it was verified ready. A broken link for MISSED_EPOCHS
        epochs of awake time is not_eligible; a Mac whose every link holds but that gets no
        paid job is unknown, never base_only, so the stall ladder's verdict trigger doesn't arm
        on another Mac's pay. `out`, `done` and `awake_minutes` are verdict()'s."""
        out['reasons'].append('account_shared')
        link, sentence = chain_link(raw, ctx.get('hardware'), now)
        since = stretch([not r for r in ready], first, count, now)
        down = awake_minutes(since)
        if link != 'unknown' and down >= MISSED_EPOCHS * EPOCH_SECONDS // 60:
            out.update(link=link, linkDetail=sentence)
            outage = ctx.get('outage')
            if outage:
                return done(
                    'unknown',
                    'network_outage',
                    'This Mac has not been ready for %d min, during a Darkbloom %s problem.'
                    % (down, outage.get('scope', 'network')),
                    since=since,
                )
            return done(
                'not_eligible',
                'not_ready',
                '%s This Mac has not been ready since %s. Other Macs on this account earn the '
                'base reward too, so BloomGauge judges this Mac by its own checks.'
                % (sentence, clock(since)),
                since=since,
                confidence='high',
            )
        if silence >= BASE_ONLY_MINUTES:
            # What BloomGauge's own checks say (Review B4): a link that looks broken while this
            # Mac is still verified ready (memory pressure from vm_stat, say), or whether the
            # memory pressure could be read at all.
            if link != 'unknown':
                checks = 'its own checks say: %s' % sentence
            elif memory_pressure(raw, ctx.get('hardware')) is None:
                checks = 'its other checks pass, but it can’t read this Mac’s memory pressure.'
            else:
                checks = 'its own checks all pass.'
            return done(
                'unknown',
                'no_paid_jobs',
                'No paid job has arrived for %d min. Other Macs on this account earn the base '
                'reward too, so BloomGauge can’t tell whether Darkbloom counts this Mac eligible; '
                '%s' % (silence, checks),
                since=quiet,
                confidence='low',
            )
        return done(
            'unknown',
            'waiting',
            'Too early to judge: waiting for a paid job.',
            since=quiet,
            confidence='low',
        )

    def demand(self, model, quiet, now):
        """The model's network demand (opt_network, read as the stall ladder reads it): load
        over the last 10 minutes, and whether it held (>= DEMAND_HELD of the 20 minutes before
        the quiet spell began)."""
        names = members(model) or ([model] if model else [])
        if not names:
            return None
        rows = self.ledger.query(
            'SELECT at,active,queued,warm FROM opt_network WHERE at>=? AND model IN ('
            + ','.join('?' for _ in names)
            + ')',
            (min(quiet, now) - stall_recovery.BASELINE_SECONDS, *names),
        )
        samples = [{'at': r[0], 'active': r[1], 'queued': r[2], 'warm': r[3]} for r in rows or ()]
        recent = stall_recovery.demand(samples, now - DEMAND_SECONDS, now)
        before = stall_recovery.demand(samples, quiet - stall_recovery.BASELINE_SECONDS, quiet)
        ratio = (
            recent['load'] / before['load'] if recent and before and before['load'] > 0 else None
        )
        return {
            'present': None if recent is None else recent['load'] >= MIN_DEMAND_LOAD,
            'held': None if ratio is None else ratio >= stall_recovery.DEMAND_HELD,
            'load': rounded(recent['load'], 2) if recent else None,
            'pressure': rounded(recent['pressure'], 3) if recent else None,
            'heldRatio': rounded(ratio, 2),
        }

    def peers(self, windows, model, now, probes=(), usual=None):
        """Macs like this one on the model (network_evidence.own_windows through peer_stall).
        probes: this spell's test request times; usual: this Mac's usual share on the model."""
        if not windows or not model:
            return None
        try:
            peer = stall_recovery.peer_stall(windows, model, now, probes, usual)
        except Exception:
            return None
        if not peer:
            return None
        return {
            'busy': bool(peer['busy']),
            # Beta 54: getting finished work at all (stall_recovery.peers_working): demand held
            # for the restart's gates (G11 too, sustained: restart_demand), never a trigger.
            'working': bool(peer.get('working')),
            'peers': peer['peers'],
            'peerReqPerHour': rounded(peer['peerReqPerHour'], 1),
            'peerMeanReqPerHour': rounded(peer.get('peerMeanReqPerHour'), 1),
            'quietSeconds': peer['seconds'],
        }

    def quiet_baseline(self, ctx, model, now, shared):
        """The model's normal quiet now (guardian_quiet.NormalQuiet.baseline): the demand over
        the last DEMAND_SECONDS picks the bin."""
        rows = self.ledger.query(
            'SELECT at,active,queued,warm FROM opt_network WHERE at>=? AND at<=? AND model=?',
            (now - DEMAND_SECONDS, now + SKEW_SECONDS, model),
        )
        samples = [{'at': r[0], 'active': r[1], 'queued': r[2], 'warm': r[3]} for r in rows or ()]
        recent = stall_recovery.demand(samples, now - DEMAND_SECONDS, now + SKEW_SECONDS)
        return self.normal_quiet.baseline(
            self.ledger.query,
            ctx.get('account') or '',
            ctx.get('device') or '',
            model,
            ctx.get('hardwareCell'),
            recent['pressure'] if recent else None,
            now,
            shared=shared,
        )


def quiet_view(base):
    """verdict['quiet'] from a guardian_quiet baseline (None: today's timings). warnMinutes: when
    a base_only spell stops being normal quiet (stall_recovery.quiet_seconds 'warn');
    usualGapMin: the model's usual gap (its 90th-percentile spell, at most warnMinutes); normal
    is set by the base_only verdict."""
    warn = stall_recovery.quiet_seconds(60 * BASE_ONLY_MINUTES, base, 'warn') / 60
    view = {
        'normal': False,
        'usualGapMin': None,
        'source': None,
        'warnMinutes': round(warn, 1),
    }
    if base:
        # Always an int: the 90th-percentile spell, else (a cell usable only through its quiet
        # horizon) the warning point itself.
        usual = base.get('p90Min')
        view.update(
            usualGapMin=int(round(min(usual, warn) if finite(usual) else warn)),
            source=base['source'],
            level=base.get('level'),
            p50Min=base['p50Min'],
            p90Min=base['p90Min'],
            p95Min=base['p95Min'],
            pressure=base.get('pressure'),
            bin=base.get('bin'),
        )
        for k in ('spells', 'macHours', 'peersLoadedP10', 'horizonMin', 'floorMin'):
            if base.get(k) is not None:
                view[k] = base[k]
    return view


# ---- verdict.outside (beta 54) ----------------------------------------------------------------
# An always-visible status line for the UI (BK Main renders it): a cause outside this Mac that
# explains little or no work, whether or not the Mac is earning, or None. Reasons in priority
# order: 'network-outage' (network_health), 'openrouter' (serving_health unhealthy for the serving
# model), 'demand-low' (the model's network demand under OUTSIDE_DEMAND_SHARE of its usual level
# for this time of day for OUTSIDE_DEMAND_SECONDS; it clears above OUTSIDE_DEMAND_CLEAR), 'drought'
# (the class drought, stall_recovery.class_drought as this verdict reads it) and 'peers-quiet'
# (at least OUTSIDE_MIN_PEERS similar Macs on the model, not busy, at a median of at most
# OUTSIDE_PEER_SHARE of the cell's usual rate for this hour, else OUTSIDE_PEER_FLOOR_REQ_H, over
# this Mac's quiet spell). Macs like this one busy or getting work (stall_recovery.peers_working)
# rule out the last three: then the quiet is this Mac's own. A Mac paid in the last
# OUTSIDE_PAID_SECONDS (verdict.lastJobAt, this Mac's own credits) is earning, whatever the network
# says (BK Main 43ace25, machines.RECENT_JOBS_SECONDS; Andrew Oct 4: "not your Mac" is for no work):
# then no outside line is shown at all. Precedence (BK Main, Oct 7): hard state > paid jobs in
# the last 10 min > soft verdict (all five reasons here) > pace. Display only: the stall ladder and
# G11 never read it (stall_signal leaves it out). Exception-safe; baselines cached.
OUTSIDE_DEMAND_SHARE = 0.25
OUTSIDE_DEMAND_CLEAR = 0.35
OUTSIDE_DEMAND_SECONDS = 15 * 60
OUTSIDE_STEP_SECONDS = 300
OUTSIDE_LOOKBACK_SECONDS = 3 * 3600
OUTSIDE_PEER_SHARE = 0.25
OUTSIDE_PEER_FLOOR_REQ_H = 1.0
OUTSIDE_MIN_PEERS = 3
OUTSIDE_PEER_DAYS = 7
OUTSIDE_PEER_MIN_SECONDS = 10 * 60
OUTSIDE_CACHE_SECONDS = 30 * 60
OUTSIDE_TAIL = '. Not your Mac.'
OUTSIDE_PAID_SECONDS = 10 * 60  # machines.RECENT_JOBS_SECONDS: paid this recently = earning
# A local cause of this Mac's quiet (G3's own code): then demand-low, drought and peers-quiet
# never say "not your Mac" (an outage or OpenRouter still may: they hold whatever the Mac does).
LOCAL_CODES = ('not_eligible', 'paused', 'offline', 'asleep')
FRACTIONS = ((1 / 10, 'a tenth'), (1 / 8, 'an eighth'), (1 / 6, 'a sixth'), (1 / 5, 'a fifth'),
             (1 / 4, 'a quarter'), (1 / 3, 'a third'))  # fmt: skip


def outside_clock(at):
    """'1:59 PM' (manager.clock, imported late: manager imports the ladder's caller)."""
    try:
        from manager import clock as words
    except Exception:
        words = stall_recovery.clock
    return words(at)


def hour_words(at):
    """'2 AM' for the hour `at` falls in (local time)."""
    hour = datetime.fromtimestamp(at).hour
    return '%d %s' % (hour % 12 or 12, 'AM' if hour < 12 else 'PM')


def share_words(ratio):
    """'about a fifth' of usual; 'almost none' under 5%."""
    if not finite(ratio) or ratio < 0.05:
        return 'almost none'
    return 'about ' + min(FRACTIONS, key=lambda f: abs(f[0] - ratio))[1]


def model_label(model, catalog=None):
    try:
        import serving_health

        return serving_health.label(model, catalog)
    except Exception:
        return stall_recovery.model_words(model)


class Outside:
    """verdict.outside: Outside(query, usual)(now, model, ctx, verdict, probes).

    query(sql, args) -> rows or None (Ledger.query). usual(model, now) -> the model's usual load
    (active + queued) for this time of day, or None: demand_alerts.usual_levels' time-of-day
    median, else the same hour yesterday (usual_load below); cached per model and half hour.
    cell_usual(cell, model, dedicated, now) -> the cell's usual peer req/h for this hour (the
    median of network_cell_rates' medians at this local hour over OUTSIDE_PEER_DAYS), cached."""

    def __init__(self, query, usual=None, cell_usual=None):
        self.query = query
        self.usual_reader = usual
        self.cell_reader = cell_usual
        self.cache = {}
        self.low = {}  # model -> since: demand-low's hysteresis

    def cached(self, key, now, read):
        hit = self.cache.get(key)
        if hit and 0 <= now - hit[0] < OUTSIDE_CACHE_SECONDS:
            return hit[1]
        try:
            value = read()
        except Exception:
            log.debug('Outside baseline unavailable', exc_info=True)
            value = None
        if len(self.cache) > 64:
            self.cache.clear()
        self.cache[key] = (now, value)
        return value

    def usual(self, model, now):
        if self.usual_reader is None:
            return None
        return self.cached(('usual', model, int(now // 1800)), now,
                           lambda: self.usual_reader(model, now))  # fmt: skip

    def cell_usual(self, cell, model, dedicated, now):
        if self.cell_reader is None:
            return None
        return self.cached(('cell', cell, model, bool(dedicated), int(now // 1800)), now,
                           lambda: self.cell_reader(cell, model, dedicated, now))  # fmt: skip

    def __call__(self, now, model, ctx, verdict=None, probes=()):
        ctx = ctx if isinstance(ctx, dict) else {}
        verdict = verdict if isinstance(verdict, dict) else {}
        names = members(model) or ([model] if model else [])
        if not names:
            return None
        last_job = verdict.get('lastJobAt')
        if finite(last_job) and now - last_job < OUTSIDE_PAID_SECONDS:
            # Paid in the last 10 minutes: earning, whatever the network says. Every outside
            # line is a soft verdict, so none shows (hard state > paid jobs > soft verdict > pace).
            for m in names:
                self.low.pop(m, None)
            return None
        catalog = ctx.get('catalog')
        outage = ctx.get('outage')
        if isinstance(outage, dict):
            return self.outage_line(outage, model, catalog)
        if verdict.get('code') in LOCAL_CODES:
            # Beta 57 (Fable review): asleep, offline, paused or not eligible is this Mac's own
            # state, so no 'OpenRouter ... Not your Mac.' over it. An outage above still shows:
            # Darkbloom's own outage can be why a Mac reads offline.
            for m in names:
                self.low.pop(m, None)
            return None
        found = self.openrouter(ctx.get('servingHealth'), model, now, catalog)
        if found:
            return found
        windows = ctx.get('peers')
        peer = None
        if windows:
            try:
                peer = stall_recovery.peer_stall(
                    windows, model, now, probes,
                    stall_recovery.usual_share(ctx.get('usual'), model),
                )  # fmt: skip
            except Exception:
                peer = None
        if peer and (peer.get('busy') or peer.get('working')):
            # Macs like this one are getting work: whatever this Mac lacks is its own.
            for m in names:
                self.low.pop(m, None)
            return None
        found = self.demand_low(names, now, catalog)
        if found:
            return found
        drought = verdict.get('drought')
        if isinstance(drought, dict) and finite(drought.get('since')):
            return {
                'reason': 'drought',
                'since': drought['since'],
                'model': model,
                'words': 'Macs like yours on %s are getting no work either since %s%s'
                % (model_label(model, catalog), outside_clock(drought['since']), OUTSIDE_TAIL),
            }
        return self.peers_quiet(windows, model, now, probes, catalog)

    @staticmethod
    def outage_line(outage, model, catalog):
        since = outage.get('since')
        when = ' since %s' % outside_clock(since) if finite(since) else ''
        scope = outage.get('scope')
        if scope == 'model':
            words = 'Darkbloom has a problem with %s%s' % (
                model_label(outage.get('key') or model, catalog), when)
        elif scope == 'cell':
            words = 'Darkbloom has a problem reaching Macs like yours%s' % when
        else:
            words = 'Darkbloom’s network has had a problem%s, so Macs everywhere aren’t getting work' % when
        return {'reason': 'network-outage', 'since': since if finite(since) else None,
                'model': model, 'words': words + OUTSIDE_TAIL}  # fmt: skip

    @staticmethod
    def openrouter(health, model, now, catalog):
        if health is None:
            return None
        try:
            if health.state(model, now) != 'unhealthy':
                return None
            view = health.view(model, now) or {}
        except Exception:
            return None
        import serving_health

        since = view.get('degradedSince')
        name = serving_health.label(view.get('model') or model, catalog)
        return {
            'reason': 'openrouter',
            'since': since if finite(since) else None,
            'model': view.get('model') or model,
            'words': 'OpenRouter is sending fewer requests for %s%s%s'
            % (name, ' since %s' % outside_clock(since) if finite(since) else '', OUTSIDE_TAIL),
        }

    def demand_low(self, names, now, catalog):
        """Every model of the selection under its usual level (see above), or None."""
        rows = self.query(
            'SELECT at,model,active,queued FROM opt_network WHERE at>=? AND at<=? AND model IN ('
            + ','.join('?' for _ in names) + ')',
            (now - OUTSIDE_LOOKBACK_SECONDS, now + SKEW_SECONDS, *names),
        )  # fmt: skip
        if not rows:
            for m in names:
                self.low.pop(m, None)
            return None
        found = []
        for m in names:
            usual = self.usual(m, now)
            if not finite(usual) or usual <= 0:
                self.low.pop(m, None)
                return None
            steps = int(OUTSIDE_LOOKBACK_SECONDS // OUTSIDE_STEP_SECONDS)
            loads = [[] for _ in range(steps)]  # newest first
            for r in rows:
                if r[1] == m and finite(r[2]) and finite(r[3]):
                    k = int((now - r[0]) // OUTSIDE_STEP_SECONDS)
                    if 0 <= k < steps:
                        loads[k].append(r[2] + r[3])
            ratios = [sum(v) / len(v) / usual if len(v) >= 3 else None for v in loads]
            need = int(OUTSIDE_DEMAND_SECONDS // OUTSIDE_STEP_SECONDS)
            if m in self.low:
                if ratios[0] is not None and ratios[0] >= OUTSIDE_DEMAND_CLEAR:
                    self.low.pop(m, None)
                    return None
            elif all(r is not None and r <= OUTSIDE_DEMAND_SHARE for r in ratios[:need]):
                k = need
                while k < steps and ratios[k] is not None and ratios[k] <= OUTSIDE_DEMAND_SHARE:
                    k += 1
                self.low[m] = now - k * OUTSIDE_STEP_SECONDS
            else:
                return None
            recent = [r for r in ratios[:need] if r is not None]
            found.append((m, self.low[m], sum(recent) / len(recent) if recent else None))
        model, _, ratio = max(found, key=lambda f: f[2] if finite(f[2]) else 0)
        since = max(f[1] for f in found)
        return {
            'reason': 'demand-low',
            'since': since,
            'model': model,
            'words': 'Load for %s is very low right now (%s of usual for %s)%s'
            % (model_label(model, catalog), share_words(ratio), hour_words(now), OUTSIDE_TAIL),
        }

    def peers_quiet(self, windows, model, now, probes, catalog):
        if not windows:
            return None
        run = stall_recovery.quiet_run(windows, model, now, probes)
        if not run or run[0]['at'] - run[-1]['start'] < OUTSIDE_PEER_MIN_SECONDS:
            return None
        for level, field in (('cell', 'peer_rates'), ('chip', 'chip_rates')):
            if stall_recovery.level_count(run, field) >= OUTSIDE_MIN_PEERS:
                break
        else:
            return None
        if stall_recovery.level_count(run[:1], field) < OUTSIDE_MIN_PEERS:
            return None
        rates = [r for w in run for r in w.get(field) or ()]
        if not rates:
            return None
        median = statistics.median(rates)
        usual = (
            self.cell_usual(run[0].get('cell'), run[0].get('model'), run[0].get('dedicated'), now)
            if level == 'cell'
            else None
        )
        bar = OUTSIDE_PEER_SHARE * usual if finite(usual) and usual > 0 else OUTSIDE_PEER_FLOOR_REQ_H
        if median > bar:
            return None
        since = run[-1]['start']
        return {
            'reason': 'peers-quiet',
            'since': since,
            'model': model,
            'words': 'Macs like yours on %s are getting %s since %s%s'
            % (
                model_label(model, catalog),
                'no work either' if median <= 0 else 'very little work too',
                outside_clock(since),
                OUTSIDE_TAIL,
            ),
        }


# ---- base rewards need macOS 27 and App Attest (Darkbloom 0.9.18, #1344) -------------------------
# Darkbloom 0.9.18 pays the base reward only to Macs on macOS 27 or later with a current App
# Attest proof, old and new providers alike; request pay is unchanged, and Macs that enrolled
# through the old MDM path are frozen into a "legacy cohort" with no base reward
# (work/strategy-lab-2026-10-01/DARKBLOOM-0.9.18.md). Production enforcement isn't verified, so
# this says something only when the base reward has actually stopped while request pay goes on
# (paid_after_base, BASE_OUTSIDE_PAID_SECONDS below): no base row for
# BASE_OUTSIDE_EPOCHS settled epochs while Darkbloom ran with the model loaded for at least
# BASE_OUTSIDE_READY_MINUTES of them, on an account that has had base rows (L.base_known: the last
# BASE_EVER_SECONDS) and with earnings up to date. A base row still arriving says nothing.
# Then, with every link BloomGauge can see holding (verdict link None or 'unknown'):
#   'base-macos27'     macOS below guardian_release_guard.APP_ATTEST_MACOS (27), or Darkbloom's
#                      own app_attest.availability_reason 'os_below_27'
#   'base-app-attest'  macOS 27 or later, but Darkbloom's authorization isn't App Attest
#                      (trust.authorization path set and not 'app_attest', or an
#                      app_attest.availability_reason): the legacy MDM cohort
# verdict.outside order (with_base, applied after Outside so no early return there can hide it):
# 'network-outage' and 'openrouter' while Outside shows them, then this line, then Outside's others.
# It adds its flag ('base_macos27' / 'base_app_attest', stall_recovery.BASE_OUTSIDE_REASONS) to
# verdict.reasons, always (no switch): restarting can't bring the base back, so the stall
# ladder's lost-base restart and notice (B23, stall_recovery.base_lost) and G11's not_eligible
# restart and notice (guardian_shadow_plan.assess) stand down for it, and verdict.outside says
# why. It never sends a notice or push itself; whether the UI shows the line is the constant
# BASE_REWARD_NOTICE_27 in lib/macos27.ts (the app reads no site config; BK Main, Oct 7).
# The earning rule: this is about base pay, not request work, so it is computed whatever the
# verdict code, 'earning' included, and no "paid in the last 10 minutes" rule (machines.py
# UNBACKED, lib/phone-glance.ts) hides verdict.outside: a Mac earning request pay still lost its
# base reward. On a shared account another Mac's base row keeps it quiet (base rows carry no
# device): it may only under-report there.
BASE_OUTSIDE_EPOCHS = stall_recovery.BASE_MISSED_EPOCHS
BASE_OUTSIDE_READY_MINUTES = BASE_OUTSIDE_EPOCHS * EPOCH_SECONDS // 60
BASE_RECENT_READY_MINUTES = 5  # "up and serving": ready in one of the last 5 minutes
# Request pay still flowing (BK Main: "while request pay or load looks normal"): under #1344 a
# Mac below 27 keeps getting paid jobs and loses only base; when Darkbloom's coordinator loses
# the session (Sep 30 00:02-06:05) jobs stop with the base. So the cause needs a paid job within
# BASE_OUTSIDE_PAID_SECONDS that came after the base stopped (at least BASE_OUTSIDE_EPOCHS
# epochs after the last base row). Without one the flag isn't set and B23, the ladder and G11
# act exactly as before, a real session-loss restart included.
BASE_OUTSIDE_PAID_SECONDS = 3600
MACOS_READ_SECONDS = 3600
BASE_OUTSIDE_FLAGS = {'base-macos27': 'base_macos27', 'base-app-attest': 'base_app_attest'}
# The short word after " · " (lib/glossary; BK Onboarding, MACOS27.md) and the sentence (BK Main
# for macOS 27, BK Onboarding for App Attest: no setup fix is known for the legacy cohort).
BASE_OUTSIDE_REASON_WORDS = {'base-macos27': 'macOS 27', 'base-app-attest': 'Darkbloom check'}
BASE_MACOS27_WORDS = (
    'Darkbloom now pays base rewards only on macOS 27 or later. This Mac is on %s, so base '
    'rewards stopped; request pay is unchanged. Update to macOS 27 to get them back. Not '
    'BloomGauge.'
)  # BK Onboarding, Oct 7: the cause is this Mac's macOS and the person can fix it
BASE_APP_ATTEST_WORDS = (
    'Darkbloom hasn’t confirmed this Mac’s App Attest check yet, so it pays no base reward. '
    'Request pay continues. Not BloomGauge.'
)


def release_guard():
    """guardian_release_guard (private, imported late), or None."""
    try:
        import guardian_release_guard

        return guardian_release_guard
    except Exception:
        return None


_MACOS = {'at': None, 'reading': None}


def macos_now(now):
    """The running macOS as guardian_release_guard.read_macos reads it ({'version', 'build',
    'extra'} or None), read again at most every MACOS_READ_SECONDS."""
    at = _MACOS['at']
    if at is not None and 0 <= now - at < MACOS_READ_SECONDS:
        return _MACOS['reading']
    rg = release_guard()
    reading = rg.read_macos() if rg else None
    _MACOS.update(at=now, reading=reading)
    return reading


def base_cause(macos, raw):
    """('base-macos27' or 'base-app-attest', macOS major or None, version or None) for this Mac,
    or None when it qualifies (or can't be told). macos: macos_now()'s reading or a version
    string. The readers are guardian_release_guard's (major, attest_of, authorization_of)."""
    rg = release_guard()
    if rg is None:
        return None
    version = macos.get('version') if isinstance(macos, dict) else macos
    version = version if isinstance(version, str) and version.strip() else None
    os_major = rg.major(version)
    reason = rg.attest_of(raw).get('availability_reason')
    reason = reason if isinstance(reason, str) and reason else None
    if (os_major is not None and os_major < rg.APP_ATTEST_MACOS) or (
        os_major is None and reason == 'os_below_27'
    ):
        return 'base-macos27', os_major, version
    if os_major is None:
        return None
    authorization = rg.authorization_of(raw)
    path = authorization.get('path')
    attested = path == 'app_attest' or authorization.get('reason') == 'app_attest_verified'
    if attested or not (isinstance(path, str) and path) and not reason:
        return None  # App Attest verified, or nothing says it isn't
    return 'base-app-attest', os_major, version


def base_missing(L, ready, first, count, cover, now):
    """When the base reward stopped (the last base row's time), or None while it arrives or
    whether it stopped can't be told (see above). ready: verified-ready per minute from
    `first`, `count` minutes (analyze's)."""
    if not L.base_known or not finite(L.last_base):
        return None
    if cover is None or not -SKEW_SECONDS <= now - cover <= CREDITS_STALE_SECONDS:
        return None
    visible = min(now - SETTLE_LAG_SECONDS, cover - 30)
    if visible - L.last_base < BASE_OUTSIDE_EPOCHS * EPOCH_SECONDS:
        return None
    low = max(0, int(L.last_base // 60) + 1 - first)
    high = min(count, int(visible // 60) - first)
    if sum(1 for k in range(low, high) if ready[k]) < BASE_OUTSIDE_READY_MINUTES:
        return None
    if not any(ready[max(0, count - BASE_RECENT_READY_MINUTES) : count]):
        return None
    return L.last_base


def paid_after_base(last_job, last_base, now):
    """A paid job in the last BASE_OUTSIDE_PAID_SECONDS, BASE_OUTSIDE_EPOCHS epochs or more after
    the last base row: request work goes on while only the base is missing (see above)."""
    return (
        finite(last_job)
        and finite(last_base)
        and -SKEW_SECONDS <= now - last_job <= BASE_OUTSIDE_PAID_SECONDS
        and last_job >= last_base + BASE_OUTSIDE_EPOCHS * EPOCH_SECONDS
    )


def base_outside(macos, raw, verdict, L, ready, first, count, cover, now):
    """The base-reward cause (see above): {'reason', 'flag', 'since', 'osMajor', 'osVersion'}, or
    None. verdict: this analysis's verdict (up, and no visible broken link)."""
    if not verdict.get('providerOnline') or verdict.get('link') not in (None, 'unknown'):
        return None
    if verdict.get('code') not in ('earning', 'base_only', 'not_eligible', 'unknown'):
        return None
    since = base_missing(L, ready, first, count, cover, now)
    if since is None:
        return None
    if not paid_after_base(L.last_job, since, now):
        return None
    cause = base_cause(macos, raw if isinstance(raw, dict) else {})
    if not cause:
        return None
    code, os_major, version = cause
    return {
        'reason': code,
        'flag': BASE_OUTSIDE_FLAGS[code],
        'since': since,
        'osMajor': os_major,
        'osVersion': version,
    }


def with_base(line, base, model):
    """verdict.outside with base_outside's cause: the base line unless Outside's own line is a
    Darkbloom outage or OpenRouter's (shown while they last), whatever else Outside returned,
    None included. Applied after Outside on purpose, never inside it: an early return there
    (beta 57: no outside line for a Mac paid in the last 10 min) must not hide base pay."""
    if not isinstance(base, dict):
        return line
    if isinstance(line, dict) and line.get('reason') in ('network-outage', 'openrouter'):
        return line
    return base_line(base, model)


def base_line(base, model):
    """verdict.outside for base_outside's cause: the outside shape ('reason', 'since', 'model',
    'words') plus 'code' (the same as 'reason'), 'reasonWord', 'osMajor' and 'osVersion'."""
    code = base['reason']
    if code == 'base-macos27':
        major = base.get('osMajor')
        shown = 'macOS %d' % major if major is not None else 'an older macOS'
        words = BASE_MACOS27_WORDS % shown
    else:
        words = BASE_APP_ATTEST_WORDS
    return {
        'reason': code,
        'code': code,
        'reasonWord': BASE_OUTSIDE_REASON_WORDS[code],
        'since': base['since'],
        'model': model,
        'words': words,
        'osMajor': base.get('osMajor'),
        'osVersion': base.get('osVersion'),
    }


def usual_load(h):
    """Outside's usual reader over the app's History `h`: demand_alerts.usual_levels' time-of-day
    level (its 'daytype_hour' scope), else the median load in the hour around this time
    yesterday, else None."""

    def read(model, now):
        import demand_alerts

        with h.lock:
            level = (demand_alerts.usual_levels(h.db, [model], now) or {}).get(model) or {}
            if level.get('baselineScope') == 'daytype_hour' and finite(level.get('baselineLoad')):
                return level['baselineLoad']
            rows = h.db.execute(
                'SELECT active+queued FROM opt_network WHERE model=? AND at>=? AND at<?',
                (model, now - 86400 - 1800, now - 86400 + 1800),
            ).fetchall()
        loads = [r[0] for r in rows if finite(r[0])]
        return statistics.median(loads) if len(loads) >= 20 else None

    return read


def cell_usual(query):
    """Outside's cell reader: the median of network_cell_rates' req_h_median for the cell, model
    and box type at this local hour over the OUTSIDE_PEER_DAYS before today, or None."""

    def read(cell, model, dedicated, now):
        if not cell or not model:
            return None
        rows = query(
            'SELECT hour,req_h_median FROM network_cell_rates WHERE cell=? AND model=? AND '
            'dedicated=? AND hour>=? AND hour<?',
            (cell, model, 1 if dedicated else 0, now - OUTSIDE_PEER_DAYS * 86400 - 3600,
             now - 12 * 3600),
        )  # fmt: skip
        hour = datetime.fromtimestamp(now).hour
        found = [
            r[1] for r in rows or () if finite(r[1]) and datetime.fromtimestamp(r[0]).hour == hour
        ]
        return statistics.median(found) if found else None

    return read


# ---- wiring -----------------------------------------------------------------------------------


def scope_value(settings):
    """What G1's scope reader (guardian_modes.py, private) returns for the optimizer's saved
    settings: its decision dict, a scope name, or None without G1 or when it can't be read.
    Imported here, not at the top, so G1 may import this module."""
    try:
        import guardian_modes
    except ImportError:
        return None
    for name in SCOPE_READERS:
        read = getattr(guardian_modes, name, None)
        if not callable(read):
            continue
        try:
            try:
                return read(settings)
            except TypeError:
                return read()
        except Exception:
            log.debug('Guardian scope unavailable', exc_info=True)
            return None
    return None


def scope_of(value):
    """G1's Guardian scope from scope_value(): 'stopped' means the user wants Darkbloom to stay
    stopped (or a pause on purpose holds it, see pause_of), else None."""
    value = value.get('scope') if isinstance(value, dict) else value
    return value if isinstance(value, str) else None


def pause_of(value):
    """The pause behind a 'stopped' scope from scope_value(): {'by': 'battery' | 'user' | 'addon',
    'reason': its sentence} for BloomGauge's pause on battery, your Pause now or a Darkbloom
    add-on's hold (guardian_pause.py), else None: your own Stop, Darkbloom's schedule, no G1."""
    pause = value.get('paused') if isinstance(value, dict) else None
    by = pause.get('by') if isinstance(pause, dict) else None
    if by not in PAUSE_REASONS:
        return None
    reason = pause.get('reason')
    return {'by': by, 'reason': reason if isinstance(reason, str) else None}


def guardian_scope(settings):
    """G1's Guardian scope (guardian_modes.py, private) read from the optimizer's saved
    settings, or None without G1 or when it can't be read. 'stopped': the user wants Darkbloom
    to stay stopped."""
    return scope_of(scope_value(settings))


def agent_disabled():
    """Darkbloom's launch agent disabled (True: a stop) or enabled (False: a relaunch that failed
    is no stop), as G1's latest control tick read it with launchctl while Darkbloom wasn't
    running (guardian_modes.latest_inputs; no launchctl here). None: unknown, or no G1."""
    try:
        import guardian_modes

        value = guardian_modes.latest_inputs().get('disabled')
    except Exception:
        return None
    return value if isinstance(value, bool) else None


def collector_context(collector, now):
    """What the verdict needs from the running collector, read defensively."""
    c = collector
    out = {'account': getattr(c, 'account', '') or ''}
    try:
        account, device = c.demand_identity()
        if account and account == out['account']:
            out['device'] = device
    except Exception:
        pass
    home = getattr(c, 'home', None)
    if home is not None:
        out['raw'] = read_small_json(pathlib.Path(home) / '.darkbloom' / 'daemon-state.json') or {}
    o = getattr(c, 'optimizer', None)
    if o is not None:
        try:
            with o.lock:
                settings = dict(o.state) if isinstance(o.state, dict) else {}
                warmup = o.warmup if isinstance(getattr(o, 'warmup', None), dict) else {}
                worker = getattr(o, 'worker', None)
                out['busy'] = bool(
                    settings.get('pending')
                    or settings.get('requestedModel')
                    or warmup.get('status') == 'warming'
                    or (worker is not None and worker.is_alive())
                )
            value = scope_value(settings)
            out['scope'] = scope_of(value)
            out['paused'] = pause_of(value)
        except Exception:
            pass
    disabled = agent_disabled()
    if disabled is not None:
        out['disabled'] = disabled
    try:
        out['hardware'] = dict(c.hardware or {})
    except Exception:
        pass
    try:  # 'M5 Pro|48': the normal-quiet table's class (guardian_quiet.table_keys)
        from network_evidence import hardware_cell

        out['hardwareCell'] = hardware_cell(c.hardware)
    except Exception:
        pass
    try:  # Darkbloom's memory-pressure metric, which Darkbloom 0.9.11 doesn't report
        pressure = VM(now)
        if pressure is not None:
            out.setdefault('hardware', {})['memoryPressure'] = pressure
    except Exception:
        pass
    try:
        out['outage'] = c.network_health.outage(now)
    except Exception:
        pass
    try:
        out['peers'] = c.network_evidence.own_windows(now)
    except Exception:
        pass
    try:  # Darkbloom 0.9.18: base rewards need macOS 27 (base_outside)
        out['macos'] = macos_now(now)
    except Exception:
        pass
    try:  # beta 54, verdict.outside: OpenRouter's reading and the catalog's display names
        if o is not None:
            out['servingHealth'] = getattr(o, 'serving_health', None)
            out['catalog'] = getattr(o, 'catalog', None)
    except Exception:
        pass
    try:  # {model: paid share of ready hours}: the peer trigger's network level, as the ladder's
        if out.get('peers') and out.get('device'):
            out['usual'] = o.stall.usual_shares(out['account'], out['device'], now)
    except Exception:
        pass
    return out


def attach(collector):
    """The collector's GuardianVerdict (also on its optimizer, for the stall ladder), or None
    when it can't be set up. Never raises."""
    try:
        guardian = GuardianVerdict(
            collector.history,
            collector.home,
            context=lambda now: collector_context(collector, now),
            sleeps=PmsetSleeps(),
        )
        collector.optimizer.guardian_verdict = guardian
        return guardian
    except Exception:
        log.exception('Guardian verdict unavailable')
        return None
