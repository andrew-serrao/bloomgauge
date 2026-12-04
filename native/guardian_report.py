"""Guardian G8: the facts behind "Why not earning?" and the Reliability card (private).

GET /api/guardian/report is one payload, cached REPORT_SECONDS. Darkbloom's own verdict (base
rewards, paid jobs, dark runs and the SLI) is G3's /api/guardian/health; the screen combines the
two and still works when either one is missing.

- facts: the local links of the earning chain, measured now: power and sleep, Darkbloom running
  and connected, accepting work (not drained), verified (trust and serving authorization), a
  model loaded, memory pressure and the thermal state. Memory pressure is Darkbloom's own metric
  (it needs < 0.8), read as the verdict (G3) reads it: daemon-state's `system.memory_pressure`
  while Darkbloom runs and reports it, else guardian_verdict's `vm_stat` reading with
  Darkbloom's formula (Review B4); None when neither can be read or guardian_verdict isn't
  bundled, never another estimate. Added when those modules are bundled: G1's "Keep this Mac
  earning" (its scope, whether it keeps your model running, in its own words), G2's "Keep my
  model loaded", G5's power view and B13's 'ports' (guardian_ports: another app on Darkbloom's
  local endpoint port, or another AI server such as Ollama while this Mac isn't earning).
- bloomgauge: what BloomGauge is doing now: the controller's status line and next switch, the
  stall ladder (whether the Manager runs it: it holds the model it runs instead of trying another
  one; and whether its verdict trigger only sends test requests, during the Guardian soak),
  G4's restart budget when it is bundled, and 'trip': always None since the starved-home trip
  lane went with the home model (1.66; kept for older pages).
- actions: BloomGauge's recent provider actions and notices (opt_events: ACTION_KINDS; never the
  ladder's internal 'stall-shadow' rows) and G4's decisions (the guardian_decisions table, read
  only): its refusals, and allowed commands no activity row already shows. Newest first.
- restarts: every Darkbloom (re)start over 24 h and 7 d and who caused it: BloomGauge (a switch
  or a repair), Darkbloom (its watchdog or a self-update), you (a pick, Start, starting it again
  after a stop), the Mac (it was off: a restart) or unknown.
- peers: how often Macs like this one (same chip and memory in Darkbloom's public /v1/stats) have
  a model loaded while online, and this Mac on the same measure. network_evidence ranks requests
  among warm Macs only, so this keeps its own hourly counts (no provider ids), for 8 days. Each
  window says how much of it the readings cover ('hours', 'spanHours') and has minimums
  (MIN_HOURS, PEER_MIN_MACS, this Mac's SELF_MIN_COVERAGE): below them its shares are None, so
  the card never calls minutes of data "7 d".
- work: this Mac's requests per hour against the same peers (network_evidence.self_percentile),
  and 'classWork' (stall_recovery.class_work, last 2 h): the share of its cell's windows on its
  model without a request, and the other model dedicated Macs of its cell get most work on.
- network: each model this Mac serves, over the last day across Darkbloom (1.64: its public models
  file, network_supply_demand.facts): Darkbloom's label, the share of requests turned away and the
  main reason, machines loaded and the share busy. None without a fresh reading.
- darkbloomUpdate: Darkbloom's newest version change in the last UPDATE_SHOWN (G9's
  guardian_release_events, read only; else the restart budget's live record), and whether other
  Macs have lost work too, now (othersAffected): network_health.others_affected over the public
  capacity feed (fleet_now: for 2 h after the update the worse of this model's and all models'
  routable Macs against the half hour before it, else either against the same hour on the
  days before), holding while B30's notice for this update holds. The stall ladder's B30
  decides by the same answer, so the screen's "BloomGauge waits" and a restart never disagree,
  and it follows the fleet as it recovers. None when it can't tell, except while B30's notice
  holds and no restart has followed it: B30 holds through such a gap, so True. 'holding': B30's
  notice for this update went out in the last BASE_NIGHT_SECONDS (it judges by other Macs that
  long, past the update's 6 h). The screen names the update when this Mac hasn't been counted as
  ready since (Sep 30: 0.9.12 at 00:02, no base reward for 5.7 h while many updated Macs were
  unroutable).

Read-only except the guardian_peer_warmth table. Never runs a darkbloom command or launchctl. Its
subprocesses: `vm_stat` (read-only, a few ms) for the memory pressure, and only when
daemon-state doesn't report it: through guardian_verdict.VM, which keeps a reading for 60 s and
which the verdict's own loop refreshes every minute, so the report rarely runs it itself; and
guardian_ports' `lsof` (read-only, 2 s timeout, at most every 3 min, only while Darkbloom runs
and a port is worth a look). Of Darkbloom's files it reads only the tail of
~/.darkbloom/watchdog.log (and, for ports, the launch agent BloomGauge already reads).
"""

import bisect
import copy
import json
import logging
import math
import pathlib
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone

import network_supply_demand
from model_combinations import members
from network_evidence import cell_of
from network_health import fleet_now, others_affected, restart_spans
from provider_reporting import observed_models, state_fresh
from serving_trust import daemon_authorized, stats_authorized
from stall_recovery import BASE_NIGHT_SECONDS, STARVED_HOURS, UPDATE_HOLD_WORDS, class_work

try:  # G3 (private, like this module): Darkbloom's memory-pressure metric, as its verdict reads it
    import guardian_verdict
except ImportError:  # without it the pressure is unknown (None), never another estimate
    guardian_verdict = None
try:  # B13 (private, like this module): another app on a port Darkbloom uses, or beside it
    import guardian_ports
except ImportError:  # without it the report has no 'ports' fact
    guardian_ports = None

log = logging.getLogger('bloom.guardian.report')

REPORT_SECONDS = 30
HOUR, DAY = 3600, 86400
WINDOWS = (('24h', DAY), ('7d', 7 * DAY))
LIVE = ('online', 'serving')
# Peer warmth: one /v1/stats sample every ~5 minutes (it arrives every 60 s).
PEER_STEP_SECONDS = 280
PEER_KEEP_SECONDS = 8 * DAY
PEER_FRESH_SECONDS = 15 * 60
PEER_MIN_MACS = 5  # network_evidence.MIN_PROVIDERS: fewer peers say little
SELF_MIN_SNAPSHOTS = 3
# A window's shares need this many hourly rows of readings (Review W2-B S1, W2-C S8): a
# comparison over minutes of data isn't "7 d". Until a window is full, the card names the span
# the readings cover ('spanHours').
MIN_HOURS = {'24h': 6, '7d': 48}
# This Mac's own share needs it listed online in at least this share of the window's readings,
# so it covers about the same time as its peers'.
SELF_MIN_COVERAGE = 0.5
COUNTS = (
    'snapshots', 'online', 'warm', 'ready', 'self_snapshots', 'self_warm', 'self_ready'
)  # fmt: skip
# Actions and restarts.
ACTIONS_SHOWN = 12
RESTARTS_SHOWN = 10
SESSION_ROWS = 600  # provider_sessions rows read (a busy week had ~60 on Andrew's Mac)
COMMAND_BEFORE = 20 * 60  # a start follows its command after a drain (up to 10 min) and a load
COMMAND_AFTER = 120
DUPLICATE_SECONDS = 90  # G4's decision and the journal's event for one command
PICK_BEFORE = 15 * 60  # a manual switch follows its pick's pause (a 5-min idle wait, a drain)
STOP_BEFORE = 7 * DAY  # a start after the user's stop is the user starting it again
STOP_AFTER_START = 60
# The decision journal's words (provider_control.py, optimizer.py pause).
STARTED, STOPPED, PAUSED = 'Darkbloom started', 'Darkbloom stopped', 'Automatic switching is paused'
WATCHDOG_BEFORE = 10 * 60  # Darkbloom's watchdog restarts a provider 5-8.5 min after it went down
UPDATE_AFTER = 20 * 60  # its "promoted" line comes 600 s after the start that installed it
OFF_BEFORE = 5 * 60  # fewer readings than OFF_SAMPLES in this long before a start: the Mac was off
OFF_SAMPLES = 30
HARDWARE_FRESH = 15
# Darkbloom's own version changes (darkbloomUpdate).
UPDATE_SHOWN = DAY
BUDGET_KEY = 'guardian-budget-v1'  # guardian_budget.KEY: its live 'version' record
BUDGET_REPLACED = re.compile(r'^v(\S+) replaced v(\S+)$')
# B30's update moment (update_moment): every version this Mac moved to counts, promoted or not.
# G9's rows that show it: a 'darkbloom' version change (superseded ones too: 0.9.15's first row on
# Oct 1 was superseded by its own first-run row), a 'failed-start' or 'rollback' of the version,
# or its watchdog promotion less the stabilization the watchdog waited (STABILIZATION_SECONDS).
MOMENT_KINDS = ('darkbloom', 'promoted', 'failed-start', 'rollback')
STABILIZATION_SECONDS = 600  # watchdog.log 'passed 600s stabilization; promoted'
MOMENT_LOOKBACK_SECONDS = 3600  # a version's first row may be this much older than the window
READ_LIMIT = 512 * 1024
TEXT_LIMIT = 240
RESTART_ACTIONS = ('start', 'restart', 'switch', 'bootstrap')  # guardian_budget.RESTARTS
SCOPE_READERS = ('scope', 'guardian_scope', 'current_scope', 'read_scope')  # G1, as G3 reads it
SCOPES = ('manager', 'manual', 'schedule', 'autopilot', 'stopped')  # guardian_modes.SCOPES
WHO = ('bloomgauge', 'darkbloom', 'you', 'mac', 'unknown')
# opt_events kinds shown as "what BloomGauge did" (and the user's own picks and stops). Never
# 'stall-shadow': what the ladder's verdict trigger would have done during the Guardian soak
# (stall_recovery.VERDICT_PROBE_ONLY), internal.
ACTION_KINDS = {
    'switching': 'bloomgauge',
    'switched': 'bloomgauge',
    'recovered': 'bloomgauge',
    'failed': 'bloomgauge',
    'load-failed': 'bloomgauge',
    'stall-probe': 'bloomgauge',
    'stall-nudge': 'bloomgauge',
    'stall-restart': 'bloomgauge',
    'stall-unstarted': 'bloomgauge',  # a restart the switch checks kept refusing for 5 min
    'stall-escape': 'bloomgauge',
    'stall-hold': 'bloomgauge',
    'guardian': 'bloomgauge',  # G1 "Keep this Mac earning" (turning it on or off is yours)
    'keep-loaded': 'bloomgauge',  # G2 "Keep my model loaded"
    'manager-notice': 'bloomgauge',
    'manager': 'bloomgauge',
    'manual-requested': 'you',
    'user-stop': 'you',  # G1: your stop (Darkbloom's own schedule: see who_of)
    'user-resume': 'you',
}
FAILED_KINDS = ('failed', 'load-failed', 'stall-unstarted', 'stall-hold')
# G1's activity line when you turn it on or off (guardian_modes.Guardian.action).
TURNED = re.compile(r'^(Keep this Mac earning|Pause on battery) turned (on|off) from the ')
# The start after a pause (guardian_pause.RESUME_EVENT), and whose it is: a pause on battery is
# BloomGauge's to end, Pause now is yours.
PAUSE_STARTS = {
    'Starting Darkbloom again after the pause on battery.': 'bloomgauge',
    'Starting Darkbloom again after your pause.': 'you',
}
# G4 decisions its own 'manager-notice' already tells (guardian_budget.judge and maybe_reset).
NOTICE_ACTIONS = ('quarantine', 'lift')
WATCHDOG_LINE = re.compile(r'^\[(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)\] watchdog: (.*)$')


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def rounded(value, digits=3):
    return round(value, digits) if finite(value) else None


def short(value, limit=TEXT_LIMIT):
    """One line of plain text, at most `limit` characters, or None."""
    if not isinstance(value, str) or not value.strip():
        return None
    value = ' '.join(value.split())
    return value if len(value) <= limit else value[: limit - 1].rstrip() + '…'


def outcome(raw, key):
    value = raw.get(key)
    return short(value.get('outcome'), 40) if isinstance(value, dict) else None


def clean(value):
    """JSON the collector can send (allow_nan=False): non-finite numbers become None, tuples
    lists, keys strings; anything else becomes its string."""
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if value is None or isinstance(value, (str, int)):
        return value
    return str(value)


# ---- the earning chain's local facts (pure) ------------------------------------------------


def load_error(value):
    """Darkbloom's last model-load error in a few words (a string or an object)."""
    if isinstance(value, dict):
        for key in ('message', 'reason', 'error', 'code'):
            text = short(value.get(key), 160)
            if text:
                return text
        return None
    return short(value, 160)


def power_kind(source):
    return {'AC Power': 'ac', 'Battery Power': 'battery', 'UPS Power': 'ups'}.get(source)


def darkbloom_pressure(raw, running, now, vm=None):
    """Darkbloom's memory-pressure metric (the base reward needs it under 0.8) as the verdict
    (G3) reads it, and where it came from: daemon-state's `system.memory_pressure` while
    Darkbloom runs and reports it ('darkbloom'), else the `vm_stat` reading with Darkbloom's own
    formula ('vm_stat'; `vm(now)` is guardian_verdict.VM in the app, which runs `vm_stat` at
    most once a minute), combined by guardian_verdict.memory_pressure exactly as the verdict
    does. (None, None) when it can't be read, or without guardian_verdict: never an estimate of
    another kind (1 - available / total disagreed with the verdict and G10, Review B4). The
    value is not rounded, so it compares with 0.8 as Darkbloom's does."""
    if guardian_verdict is None:
        return None, None
    raw = raw if running and isinstance(raw, dict) else {}
    system = raw.get('system') if isinstance(raw.get('system'), dict) else {}
    reading = source = None
    if finite(system.get('memory_pressure')):
        source = 'darkbloom'  # no vm_stat then: Darkbloom's own number wins
    elif vm is not None:
        try:
            reading = vm(now)
        except Exception:
            log.debug('Memory pressure unavailable', exc_info=True)
        source = 'vm_stat' if finite(reading) else None
    try:
        value = guardian_verdict.memory_pressure(raw, {'memoryPressure': reading})
    except Exception:
        log.debug('Memory pressure unavailable', exc_info=True)
        return None, None
    if source is None or not finite(value):
        return None, None
    return value, source


def chain_facts(raw, hardware, hardware_at, now, vm=None):
    """What BloomGauge can measure of each local link, from daemon-state, the telemetry helper
    and (memory pressure) `vm(now)`, guardian_verdict.VM in the app. Never an id, a key or a
    path."""
    raw = raw if isinstance(raw, dict) else {}
    hardware = hardware if isinstance(hardware, dict) else {}
    running = bool(state_fresh(raw, now))
    pressure, pressure_source = darkbloom_pressure(raw, running, now, vm)
    system = raw.get('system') if running and isinstance(raw.get('system'), dict) else {}
    trust = raw.get('trust') if isinstance(raw.get('trust'), dict) else {}
    authorization = trust.get('authorization')
    authorization = authorization if isinstance(authorization, dict) else {}
    capacity = raw.get('capacity') if isinstance(raw.get('capacity'), dict) else {}
    warm = observed_models(raw.get('warm_models')) if running else []
    pending = raw.get('startup_preload_pending_models')
    fresh = finite(hardware_at) and -5 < now - hardware_at <= HARDWARE_FRESH
    return {
        'provider': {
            'running': running,
            'seenAt': raw.get('written_at') if finite(raw.get('written_at')) else None,
            'startedAt': raw.get('started_at') if finite(raw.get('started_at')) else None,
            'version': short(raw.get('version'), 40),
            'connection': short(trust.get('status'), 40) if running else None,
            'trustLevel': short(trust.get('trust_level'), 40) if running else None,
            'authorization': short(authorization.get('path'), 40) if running else None,
            'authorizationReason': short(authorization.get('reason'), 120) if running else None,
            'authorized': daemon_authorized(raw) if running else None,
            'lifecycle': outcome(raw, 'lifecycle'),
            'modelSwitch': outcome(raw, 'model_switch'),
            'models': observed_models(raw.get('advertised_models'))[:4],
            'warm': warm[:4],
            'loading': running
            and bool(
                (isinstance(pending, list) and pending) or raw.get('load_transition_active') is True
            ),
            'loadError': load_error(raw.get('last_model_load_error')),
            'loadUsableGB': rounded(capacity.get('load_usable_gb'), 1),
            'freeForLoadGB': rounded(capacity.get('free_for_load_gb'), 1),
            'busy': running and raw.get('inference_active') is True,
        },
        'mac': {
            'readingsAt': hardware_at if finite(hardware_at) else None,
            'awake': bool(fresh),
            'power': power_kind(hardware.get('powerSource')) if fresh else None,
            # Darkbloom's own reading first, as the verdict's chain_link reads it.
            'thermal': short(system.get('thermal_state'), 20)
            or (short(hardware.get('thermal'), 20) if fresh else None),
            'memoryPressure': pressure,
            'memoryPressureSource': pressure_source,
            'memoryTotalGB': rounded(hardware.get('memoryTotalGB'), 1),
        },
    }


# ---- peer warmth (Darkbloom's public /v1/stats) --------------------------------------------


def cell_counts(providers, cell, mine=frozenset()):
    """(peers, own) in one /v1/stats provider list. peers: {'online', 'warm', 'ready'} over the
    other live providers in `cell` (warm: a model loaded; ready: warm and verified, as the
    coordinator's base-reward check needs); own: {'live', 'warm', 'ready'} for this Mac (by
    its provider ids, which stay in memory) or None when it isn't listed."""
    peers = {'online': 0, 'warm': 0, 'ready': 0}
    own = None
    for p in providers if isinstance(providers, list) else ():
        if not isinstance(p, dict):
            continue
        live = p.get('status') in LIVE
        model = p.get('current_model')
        warm = live and isinstance(model, str) and bool(model)
        ready = bool(warm and stats_authorized(p) and p.get('runtime_verified') is not False)
        pid = p.get('id')
        if isinstance(pid, str) and pid in mine:
            if own is None or live:
                own = {'live': live, 'warm': warm, 'ready': ready}
            continue
        where = cell_of(p.get('chip_family'), p.get('chip_tier'), p.get('memory_gb'))
        if not live or where != cell:
            continue
        peers['online'] += 1
        peers['warm'] += int(warm)
        peers['ready'] += int(ready)
    return peers, own


def warmth(rows, now=None, window=None):
    """Shares over hourly rows (dicts with 'hour' and COUNTS) for `window` ('24h' or '7d'):
    None where the evidence is thin: fewer than MIN_HOURS[window] hourly rows, or fewer than
    PEER_MIN_MACS peers a snapshot; this Mac's own share also needs SELF_MIN_SNAPSHOTS of its
    own and to be listed online in SELF_MIN_COVERAGE of the snapshots. 'hours': hourly rows
    with readings; 'spanHours': hours from the first row's hour to `now`, at most the window's
    length (the card labels a window that isn't full yet by it)."""
    total = dict.fromkeys(COUNTS, 0)
    for row in rows:
        for key in COUNTS:
            total[key] += row.get(key) or 0
    snapshots, online, mine = total['snapshots'], total['online'], total['self_snapshots']
    need = MIN_HOURS.get(window, 1)
    length = dict(WINDOWS).get(window)
    first = min((r['hour'] for r in rows if finite(r.get('hour'))), default=None)
    span = None
    if first is not None and finite(now):
        span = max(1, int(round((now - first) / HOUR)))
        if length:
            span = min(span, length // HOUR)
    enough = bool(snapshots and online >= PEER_MIN_MACS * snapshots and len(rows) >= need)
    coverage = mine / snapshots if snapshots else None
    own = enough and mine >= SELF_MIN_SNAPSHOTS and coverage >= SELF_MIN_COVERAGE
    return {
        'hours': len(rows),
        'spanHours': span,
        'minHours': need,
        'snapshots': snapshots,
        'peerMacs': round(online / snapshots, 1) if snapshots else None,
        'peersWarm': rounded(total['warm'] / online) if enough else None,
        'peersReady': rounded(total['ready'] / online) if enough else None,
        'selfSnapshots': mine,
        'selfCoverage': rounded(coverage),
        'selfWarm': rounded(total['self_warm'] / mine) if own else None,
        'selfReady': rounded(total['self_ready'] / mine) if own else None,
    }


class PeerWarmth:
    """Hourly counts of how often Macs like this one have a model loaded while online, from
    Darkbloom's public /v1/stats (a sample every PEER_STEP_SECONDS), and this Mac on the same
    measure. Counts only: provider ids are compared in memory and never written."""

    def __init__(self, history, cell, self_ids):
        self.h = history
        self.cell = cell  # () -> this Mac's cell ('M5 Pro|48') or None
        self.self_ids = self_ids  # () -> this Mac's provider ids
        self.lock = threading.Lock()
        self.sampled_at = None
        self.key = None  # (hour, cell) of self.acc
        self.acc = None
        self.latest = None
        self.trimmed_hour = None
        with history.lock:
            history.db.execute(
                'CREATE TABLE IF NOT EXISTS guardian_peer_warmth(hour INTEGER,cell TEXT,'
                'snapshots INTEGER,online INTEGER,warm INTEGER,ready INTEGER,'
                'self_snapshots INTEGER,self_warm INTEGER,self_ready INTEGER,'
                'PRIMARY KEY(hour,cell))'
            )
            history.db.commit()

    def on_network(self, key, data, at):
        """Network.listeners hook; runs on the /v1/stats fetch thread."""
        if key != 'stats' or not isinstance(data, dict) or not finite(at):
            return
        with self.lock:
            if self.sampled_at is not None and 0 <= at - self.sampled_at < PEER_STEP_SECONDS:
                return
            self.sampled_at = at
        try:
            cell = self.cell()
            ids = self.self_ids() or ()
        except Exception:
            log.debug('Peer warmth: cell or provider ids unavailable', exc_info=True)
            return
        if not isinstance(cell, str) or not cell:
            return
        mine = frozenset(i for i in ids if isinstance(i, str) and i)
        peers, own = cell_counts(data.get('providers'), cell, mine)
        self.add(at, cell, peers, own)

    def add(self, at, cell, peers, own):
        key = (int(at // HOUR) * HOUR, cell)
        with self.lock:
            if self.key != key:
                self.key, self.acc = key, self.saved(key)
            acc = self.acc
            acc['snapshots'] += 1
            for name in ('online', 'warm', 'ready'):
                acc[name] += peers[name]
            if own and own['live']:
                acc['self_snapshots'] += 1
                acc['self_warm'] += int(own['warm'])
                acc['self_ready'] += int(own['ready'])
            self.latest = {'at': at, 'cell': cell, **peers, 'self': own}
            row = (key[0], cell) + tuple(acc[name] for name in COUNTS)
            trim = self.trimmed_hour != key[0]
            self.trimmed_hour = key[0]
        try:
            with self.h.lock:
                self.h.db.execute(
                    'INSERT OR REPLACE INTO guardian_peer_warmth VALUES(?,?,?,?,?,?,?,?,?)', row
                )
                if trim:
                    self.h.db.execute(
                        'DELETE FROM guardian_peer_warmth WHERE hour<?', (at - PEER_KEEP_SECONDS,)
                    )
                self.h.db.commit()
        except sqlite3.Error:
            log.exception('Could not save peer warmth')

    def saved(self, key):
        """The counts already saved for this hour (an app restart continues them)."""
        try:
            with self.h.lock:
                row = self.h.db.execute(
                    'SELECT %s FROM guardian_peer_warmth WHERE hour=? AND cell=?'
                    % ','.join(COUNTS),
                    key,
                ).fetchone()
        except sqlite3.Error:
            row = None
        return dict(zip(COUNTS, row)) if row else dict.fromkeys(COUNTS, 0)

    def view(self, now):
        try:
            cell = self.cell()
        except Exception:
            cell = None
        if not isinstance(cell, str) or not cell:
            return None
        with self.h.lock:
            rows = [
                dict(zip(('hour',) + COUNTS, r))
                for r in self.h.db.execute(
                    'SELECT hour,%s FROM guardian_peer_warmth WHERE cell=? AND hour>?'
                    % ','.join(COUNTS),
                    (cell, now - 7 * DAY - HOUR),
                )
            ]
        with self.lock:
            latest = dict(self.latest) if self.latest else None
        if latest and (latest['cell'] != cell or not 0 <= now - latest['at'] <= PEER_FRESH_SECONDS):
            latest = None
        own = (latest or {}).get('self') or {}
        return {
            'cell': cell,
            'now': {
                'at': latest['at'],
                'online': latest['online'],
                'warm': latest['warm'],
                'ready': latest['ready'],
                'selfWarm': own['warm'] if own.get('live') else None,
            }
            if latest
            else None,
            'windows': {
                name: warmth([r for r in rows if r['hour'] + HOUR > now - seconds], now, name)
                for name, seconds in WINDOWS
            },
        }


# ---- restarts and who caused them (pure) ---------------------------------------------------


def parse_watchdog(text):
    """[(at, what)] from Darkbloom's watchdog.log: 'watchdog' (it restarted a provider that was
    down) or 'update' (a new version was promoted, or failed to start)."""
    out = []
    for line in text.splitlines():
        match = WATCHDOG_LINE.match(line.strip())
        if not match:
            continue
        message = match.group(2)
        if 'restart issued' in message:
            what = 'watchdog'
        elif 'promoted' in message or 'failed start' in message:
            what = 'update'
        else:
            continue
        try:
            at = (
                datetime.strptime(match.group(1), '%Y-%m-%dT%H:%M:%SZ')
                .replace(tzinfo=timezone.utc)
                .timestamp()
            )
        except ValueError:
            continue
        out.append((at, what))
    return sorted(out)


def pick_marks(events, journal=()):
    """Sorted times a pick or Off paused automatic switching: the journal's "Automatic
    switching is paused" and 'manual-requested' events."""
    return sorted(
        [at for at, reason in journal if reason.startswith(PAUSED) and finite(at)]
        + [e[0] for e in events if e[1] == 'manual-requested' and finite(e[0])]
    )


def switch_who(at, detail, marks):
    """(who, what) of a 'switching' event: BloomGauge's automatic switch, stall restart or
    restore (the manager's, and Keep this Mac earning's through it: "Restoring X (readiness
    watchdog)"), or the user's pick. A manual switch's line says "now" or "after an observed
    idle period", so a pause from a pick up to PICK_BEFORE earlier marks it as the user's."""
    text = (detail or '').lower()
    if 'qualified automatic' in text:
        return 'bloomgauge', 'switch'
    if 'same model' in text or 'work stopped' in text or text.startswith('restoring '):
        return 'bloomgauge', 'repair'
    k = bisect.bisect_left(marks, at - PICK_BEFORE)
    if 'manual' in text or (k < len(marks) and marks[k] <= at):
        return 'you', 'pick'
    return 'bloomgauge', 'switch'


def who_of(kind, detail, who):
    """Who an activity row is about, where its kind alone doesn't say: turning Keep this Mac
    earning on or off is yours; a stop or resume by Darkbloom's own availability schedule
    (G1: "Darkbloom’s availability schedule ... has this Mac off", "... window opened") is
    Darkbloom's, not a stop of yours; a pause on battery (guardian_pause: "Paused on battery",
    "The pause on battery ended") is BloomGauge's, and a hold by a Darkbloom add-on ("... add-on
    ...") Darkbloom's."""
    if kind == 'guardian' and TURNED.match(detail or ''):
        return 'you'
    if kind == 'guardian' and detail in PAUSE_STARTS:
        return PAUSE_STARTS[detail]
    if kind in ('user-stop', 'user-resume') and 'availability' in (detail or '').lower():
        return 'darkbloom'
    if kind in ('user-stop', 'user-resume') and 'on battery' in (detail or '').lower():
        return 'bloomgauge'  # Pause on battery (guardian_pause): BloomGauge's, though you turned it on
    if kind in ('user-stop', 'user-resume') and 'add-on' in (detail or '').lower():
        return 'darkbloom'  # a Darkbloom add-on holds the Mac (guardian_pause.addon_input)
    return who


def service_started(text):
    """BloomGauge's notice that it started Darkbloom's background service again after a failed
    relaunch: "... did not start again (a restart failed). BloomGauge started it." (manager.py
    since BK Main's 6226484), or before it "... its launch agent ... BloomGauge loaded it
    again."."""
    text = (text or '').lower()
    return ('background service' in text and 'bloomgauge started it' in text) or (
        'launch agent' in text and 'loaded it again' in text
    )


def command_evidence(events, decisions=(), journal=()):
    """[(at, who, what, model)] provider commands, oldest first: BloomGauge's ('switch' or
    'repair') and the user's ('pick' or 'start'). One command logged twice is kept once.

    events: opt_events (at, kind, model, detail); decisions: G4's (at, kind, action, target,
    allowed); journal: the decision journal's (at, reason) of Start in BloomGauge ("Darkbloom
    started") and of a pick or Off ("Automatic switching is paused", before a manual switch,
    whose journal line doesn't always say "manual")."""
    marks = pick_marks(events, journal)
    out = []
    for at, kind, model, detail in events:
        text = (detail or '').lower()
        if kind == 'switching':
            out.append((at,) + switch_who(at, detail, marks) + (model,))
        elif kind == 'manual-requested':
            out.append((at, 'you', 'pick', model))
        elif kind in ('stall-restart', 'recovered', 'failed'):
            out.append((at, 'bloomgauge', 'repair', model))
        elif kind == 'manager-notice' and service_started(text):
            out.append((at, 'bloomgauge', 'repair', model))
        elif kind == 'manager' and (detail or '').startswith('Loading '):
            out.append((at, 'bloomgauge', 'repair', model))
        elif kind == 'user-resume' and who_of(kind, detail, 'you') == 'you':
            out.append((at, 'you', 'start', model))
        elif kind == 'guardian' and detail in PAUSE_STARTS:
            out.append((at, PAUSE_STARTS[detail], 'resume', model))  # the start after a pause
    for at, kind, action, target, allowed in decisions:
        if not allowed or action not in RESTART_ACTIONS:
            continue
        if kind == 'manual':
            out.append((at, 'you', 'start' if action == 'start' else 'pick', target))
        elif kind in ('voluntary', 'recovery'):
            out.append((at, 'bloomgauge', 'switch' if kind == 'voluntary' else 'repair', target))
    out += [(at, 'you', 'start', None) for at, reason in journal if reason.startswith(STARTED)]
    out = [c for c in out if finite(c[0])]
    out.sort(key=lambda c: c[0])
    kept = []
    for c in out:
        if kept and kept[-1][1] == c[1] and c[0] - kept[-1][0] <= DUPLICATE_SECONDS:
            continue
        kept.append(c)
    return kept


def user_stops(events, journal=()):
    """Times the user stopped Darkbloom: Stop in BloomGauge ("Darkbloom stopped") and G1's
    'user-stop' events (the Darkbloom app's Pause or `darkbloom stop`; not an off-hour of
    Darkbloom's own availability schedule, which G1 logs the same way: who_of)."""
    return sorted(
        [at for at, reason in journal if reason.startswith(STOPPED) and finite(at)]
        + [
            e[0]
            for e in events
            if e[1] == 'user-stop' and finite(e[0]) and who_of(e[1], e[3], 'you') == 'you'
        ]
    )


def start_times(sessions, since, until, current=None):
    """Distinct Darkbloom process starts in [since, until], oldest first: provider_sessions'
    providerStartedAt (a model change inside one process isn't a start) plus the running
    process's own start ({'at', 'models'})."""
    found = {}
    for s in sessions:
        at = s.get('providerStartedAt') if isinstance(s, dict) else None
        if not finite(at) or not since <= at <= until:
            continue
        models = s.get('models') if isinstance(s.get('models'), list) else []
        found.setdefault(round(at), {'at': at, 'models': [m for m in models if isinstance(m, str)]})
    if current and finite(current.get('at')) and since <= current['at'] <= until:
        found.setdefault(round(current['at']), current)
    return [found[k] for k in sorted(found)]


def attribute_starts(starts, commands, watchdog=(), off_before=lambda at: False, stops=()):
    """[{'at', 'who', 'what', 'model'}] for each start, oldest first.

    A command explains the first start after it: the latest unused one from COMMAND_BEFORE
    before a start to COMMAND_AFTER after it. Darkbloom's watchdog explains a start it
    restarted after that command (or with none), a promoted update one it installed. Without
    either, a start after the user stopped Darkbloom is the user starting it again (the
    Darkbloom app or the command line), and one right after a stretch without BloomGauge's
    readings means the Mac was off (a restart)."""
    times = [c[0] for c in commands]
    used = set()
    out = []
    previous = None
    for start in starts:
        at = start['at']
        since, previous = previous, at
        # The journal can note a stop seconds after the next start: it must follow the
        # previous start by STOP_AFTER_START.
        stopped = any(
            (since is None or s - since >= STOP_AFTER_START) and at - STOP_BEFORE <= s <= at
            for s in stops
        )
        lo = bisect.bisect_left(times, at - COMMAND_BEFORE)
        hi = bisect.bisect_right(times, at + COMMAND_AFTER)
        index = next((i for i in range(hi - 1, lo - 1, -1) if i not in used), None)
        restarted = [
            w
            for w, what in watchdog
            if what == 'watchdog' and at - WATCHDOG_BEFORE <= w <= at + COMMAND_AFTER
        ]
        updated = [
            w
            for w, what in watchdog
            if what == 'update' and at - COMMAND_AFTER <= w <= at + UPDATE_AFTER
        ]
        model = start['models'][0] if len(start.get('models') or ()) == 1 else None
        if index is not None and not (restarted and restarted[-1] > commands[index][0]):
            used.add(index)
            _, who, what, target = commands[index]
            out.append({'at': at, 'who': who, 'what': what, 'model': target or model})
        elif restarted:
            out.append({'at': at, 'who': 'darkbloom', 'what': 'watchdog', 'model': model})
        elif updated:
            out.append({'at': at, 'who': 'darkbloom', 'what': 'update', 'model': model})
        elif stopped:
            out.append({'at': at, 'who': 'you', 'what': 'start', 'model': model})
        elif off_before(at):
            out.append({'at': at, 'who': 'mac', 'what': 'boot', 'model': model})
        else:
            out.append({'at': at, 'who': 'unknown', 'what': None, 'model': model})
    return out


def restart_summary(restarts, now):
    windows = {}
    for name, seconds in WINDOWS:
        picked = [r for r in restarts if 0 <= now - r['at'] <= seconds]
        counts = dict.fromkeys(WHO, 0)
        for r in picked:
            counts[r['who']] += 1
        counts['total'] = len(picked)
        counts['switches'] = sum(1 for r in picked if r['what'] == 'switch')
        counts['repairs'] = sum(1 for r in picked if r['what'] == 'repair')
        windows[name] = counts
    recent = sorted(restarts, key=lambda r: -r['at'])[:RESTARTS_SHOWN]
    return {'windows': windows, 'recent': recent}


# ---- optional Guardian modules ------------------------------------------------------------


def guardian_scope(settings):
    """G1's Guardian scope ('manager', 'manual', 'schedule', 'autopilot', 'stopped'), or None
    without guardian_modes or when it can't be read (read as guardian_verdict reads it)."""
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
                value = read(settings)
            except TypeError:
                value = read()
        except Exception:
            log.debug('Guardian scope unavailable', exc_info=True)
            return None
        value = value.get('scope') if isinstance(value, dict) else value
        return short(value, 20)
    return None


def keep_earning(optimizer, now):
    """G1's "Keep this Mac earning" in brief (Guardian.view: its latest control tick), or None
    without it: whether it is on, the scope (who owns the model choice now: the manager, your
    Manual pick, a schedule, Darkbloom Autopilot, or 'stopped': a stop of yours or an off-hour
    of Darkbloom's own availability schedule), whether it keeps your model running
    (`keepWarm`), and its own sentences: `detail` (what it does now, TEXT in guardian_modes),
    `explain` (what the setting does) and `attention` (the keep-warm's current repair line)."""
    guardian = getattr(optimizer, 'guardian', None)
    if guardian is None or not callable(getattr(guardian, 'view', None)):
        return None
    try:
        view = guardian.view(now)
    except Exception:
        log.debug('Keep this Mac earning unavailable', exc_info=True)
        return None
    if not isinstance(view, dict) or not isinstance(view.get('enabled'), bool):
        return None
    scope = view.get('scope')
    paused = view.get('paused')
    return {
        'enabled': view['enabled'],
        'scope': scope if scope in SCOPES else None,
        'owner': short(view.get('owner'), 20),
        'keepWarm': view.get('keepWarm') is True,
        'autopilot': view.get('autopilot') is True,
        'autopilotPhase': short(view.get('autopilotPhase'), 20),
        # Stopped on purpose by BloomGauge's pause on battery, your Pause now or a Darkbloom
        # add-on (guardian_pause); None for your own Stop and Darkbloom's schedule.
        'paused': paused if paused in ('battery', 'user', 'addon') else None,
        'detail': short(view.get('detail'), 400),
        'explain': short(view.get('explain'), 400),
        'attention': short(view.get('attention'), 400),
    }


def model_slots_view(optimizer, now):
    """Models held at once (model_slots.ModelSlots.rotation): {'slots', 'selected'} while
    Darkbloom holds fewer of the selected models than there are, so they take turns; else None
    (also under Darkbloom Autopilot, or without the setting)."""
    slots = getattr(optimizer, 'model_slots', None)
    if slots is None or not callable(getattr(slots, 'rotation', None)):
        return None
    try:
        value = slots.rotation(now)
    except Exception:
        log.debug('Models held at once unavailable', exc_info=True)
        return None
    if not isinstance(value, dict):
        return None
    held, selected = value.get('slots'), value.get('selected')
    if type(held) is not int or type(selected) is not int or not 0 <= held < selected <= 64:
        return None
    return {'slots': held, 'selected': selected}


def keep_loaded(optimizer, now):
    """G2's "Keep my model loaded" in brief, or None without it: on or off, its state
    ('off', 'on', 'pending': saved, applied at the next restart, ...), whether it is
    recommended, Darkbloom's idle policy in minutes, and its own sentences: `detail` (the
    state), `reason` (why turn it on) and `recommendation` (why now, when recommended)."""
    keep = getattr(optimizer, 'keep_loaded', None)
    if keep is None:
        return None
    try:
        view = keep.view(now)
    except Exception:
        log.debug('Keep my model loaded unavailable', exc_info=True)
        return None
    if not isinstance(view, dict):
        return None
    policy = view.get('policy') if isinstance(view.get('policy'), dict) else {}
    minutes = policy.get('minutes')
    return {
        'enabled': view.get('enabled') is True,
        'state': short(view.get('state'), 20),
        'recommended': view.get('recommended') is True,
        'idleMinutes': minutes
        if isinstance(minutes, int) and not isinstance(minutes, bool) and minutes >= 0
        else None,
        'detail': short(view.get('detail'), 400),
        'reason': short(view.get('reason'), 400),
        'recommendation': short(view.get('recommendation'), 400),
    }


def power_view(collector, now):
    """G5's power view (battery, runway, lid, hints with their ids: 'update', 'restart',
    'lid'), or None without it. G9's macOS-update warning and the 'update' hint are one thing:
    the screen shows it once."""
    power = getattr(collector, 'power', None)
    if power is None or not callable(getattr(power, 'view', None)):
        return None
    try:
        view = power.view(now)
    except Exception:
        log.debug('Power view unavailable', exc_info=True)
        return None
    if not isinstance(view, dict):
        return None
    hints = view.get('hints') if isinstance(view.get('hints'), list) else []
    hints = [
        {'id': short(h.get('id'), 20), 'text': short(h.get('text'))}
        for h in hints
        if isinstance(h, dict) and short(h.get('text'))
    ]
    return {
        'source': short(view.get('source'), 20),
        'percent': rounded(view.get('percent'), 0),
        'runway': short(view.get('runway'), 60),
        'runwayMinutes': rounded(view.get('runwayMinutes'), 0),
        'lid': short(view.get('lid'), 20),
        'lidSleeps': view.get('lidSleeps') if isinstance(view.get('lidSleeps'), bool) else None,
        'hints': hints[:3],
    }


def verdict_probe_only():
    """The stall ladder's verdict trigger only sends test requests for now (the Guardian soak,
    stall_recovery.VERDICT_PROBE_ONLY): a spell it started never gets a restart, so none is
    promised. None when unknown."""
    try:
        import stall_recovery

        value = getattr(stall_recovery, 'VERDICT_PROBE_ONLY', None)
    except Exception:
        return None
    return value if isinstance(value, bool) else None


def manager_runs(state):
    """BloomGauge's automatic control (the Manager) runs now (manager.active): its stall ladder
    holds the home model instead of trying another one (stall_control). None when unknown."""
    try:
        import manager

        return bool(manager.active(state if isinstance(state, dict) else {}))
    except Exception:
        log.debug('Manager state unavailable', exc_info=True)
        return None


def budget_view(optimizer, now):
    """G4's restart budget in brief, or None without it."""
    budget = getattr(optimizer, 'guardian_budget', None)
    if budget is None:
        return None
    try:
        view = budget.view(now)
    except Exception:
        log.debug('Restart budget unavailable', exc_info=True)
        return None
    if not isinstance(view, dict):
        return None
    backoff = view.get('backoff') if isinstance(view.get('backoff'), dict) else {}
    retry = backoff.get('retryAt')
    quarantine = view.get('quarantine') if isinstance(view.get('quarantine'), dict) else None
    limits = view.get('limits') if isinstance(view.get('limits'), dict) else {}
    return {
        'hour': view.get('hour') if isinstance(view.get('hour'), int) else None,
        'day': view.get('day') if isinstance(view.get('day'), int) else None,
        'limits': {k: limits[k] for k in ('hour', 'day') if isinstance(limits.get(k), int)},
        'retryAt': retry if finite(retry) and retry > now else None,
        'quarantine': {
            'since': quarantine.get('since') if finite(quarantine.get('since')) else None,
            'reason': short(quarantine.get('reason'), 400),
        }
        if quarantine
        else None,
        'healthySince': view.get('healthySince') if finite(view.get('healthySince')) else None,
    }


# ---- Darkbloom's own version changes (pure) ------------------------------------------------


def version_tuple(value):
    """(0, 9, 12) for '0.9.12' or 'v0.9.12-rc1'; None when it isn't a version."""
    match = re.match(r'^v?(\d+(?:\.\d+){0,3})', value.strip()) if isinstance(value, str) else None
    return tuple(int(x) for x in match.group(1).split('.')) if match else None


def darkbloom_change(query, cache, now, within=UPDATE_SHOWN):
    """Darkbloom's newest version change in the last `within` (at most 60 s after `now`): G9's
    guardian_release_events row, else the restart budget's live record (BUDGET_KEY). query(sql,
    args) returns rows or None (no such table); cache(key) the saved value. {'at', 'version',
    'previous', 'change' ('update', 'downgrade' or None), 'model' (G9's, or None), 'source'} or
    None. A G9 row whose time is unknown (atUnknown) gives None. Read by the report
    (darkbloomUpdate) and by B30's hold (stall_control)."""
    found = None
    rows = query(
        'SELECT at,version,previous,detail FROM guardian_release_events WHERE kind=? AND '
        "status!='superseded' AND at>=? AND at<=? ORDER BY at DESC,id DESC LIMIT 1",
        ('darkbloom', now - within, now + 60),
    )
    for at, version, previous, detail in rows or ():
        try:
            detail = json.loads(detail) if detail else {}
        except (TypeError, ValueError):
            detail = {}
        detail = detail if isinstance(detail, dict) else {}
        if detail.get('atUnknown'):
            continue  # seen only after a later restart: when it happened is unknown (Review N4)
        found = {
            'at': at,
            'version': short(version, 40),
            'previous': short(previous, 40),
            'change': short(detail.get('change'), 20),
            'model': detail.get('model') if isinstance(detail.get('model'), str) else None,
            'source': 'release guard',
        }
    if found is None:
        try:
            saved = cache(BUDGET_KEY)
        except (TypeError, ValueError, sqlite3.Error):
            saved = None
        seen = saved.get('version') if isinstance(saved, dict) else None
        change = seen.get('change') if isinstance(seen, dict) else None
        what = change.get('what') if isinstance(change, dict) else None
        match = BUDGET_REPLACED.match(what.strip()) if isinstance(what, str) else None
        at = change.get('at') if match else None
        if match and finite(at) and 0 <= now - at <= within:
            new_, old_ = version_tuple(match.group(1)), version_tuple(match.group(2))
            found = {
                'at': at,
                'version': short(match.group(1), 40),
                'previous': short(match.group(2), 40),
                'change': None
                if new_ is None or old_ is None
                else 'update'
                if new_ > old_
                else 'downgrade',
                'model': None,
                'source': 'restart budget',
            }
    return found if found is not None and finite(found['at']) else None


def update_moment(query, cache, now, within=UPDATE_SHOWN, published=None):
    """B30's update moment (WILT-CROSSCHECK.md section 5.2, BK Guardian Oct 2): when the newest
    Darkbloom version this Mac moved to in the last `within` first showed, failed, rolled back or
    promoted alike, or None. Today's darkbloom_change() reads only the newest non-superseded row:
    on Oct 1 that hid 0.9.15 (18:08 CDT; failed starts, rollback 18:25) and dated the update at
    the rollback, with its baseline inside the wave. Here each version's moment is its first sign
    in G9's rows (MOMENT_KINDS): a version change (a 'rollback' change back to the version before
    is the failed version's, not a moment of its own; a 'downgrade' is one), a failed start or
    rollback of it, or its promotion less the stabilization. A same-version relaunch moves
    nothing. `published` ({version: GitHub publish time}) makes it the earlier of the two; the app
    has no such list (it adds no network call), so a version this Mac skipped is not seen. With
    no G9 row in the window: darkbloom_change() (the restart budget's record). The same shape as
    darkbloom_change(): {'at', 'version', 'previous', 'change', 'model', 'source'}."""
    rows = query(
        'SELECT at,kind,version,previous,detail FROM guardian_release_events WHERE kind IN '
        '(?,?,?,?) AND at>=? AND at<=? ORDER BY at,id',
        (*MOMENT_KINDS, now - within - MOMENT_LOOKBACK_SECONDS, now + 60),
    )
    found = {}  # (version, 'update' | 'downgrade' at) -> moment
    for at, kind, version, previous, detail in rows or ():
        version = short(version, 40)
        if not finite(at) or version is None:
            continue
        try:
            detail = json.loads(detail) if detail else {}
        except (TypeError, ValueError):
            detail = {}
        detail = detail if isinstance(detail, dict) else {}
        change = detail.get('change') if kind == 'darkbloom' else None
        if kind == 'darkbloom' and (detail.get('atUnknown') or change == 'rollback'):
            continue
        sign = at
        if kind == 'promoted':
            wait = detail.get('stabilization')
            sign = at - (wait if finite(wait) and 0 <= wait <= 3600 else STABILIZATION_SECONDS)
        key = (version, at) if change == 'downgrade' else (version, None)
        m = found.setdefault(key, {
            'at': sign, 'version': version, 'previous': None,
            'change': 'downgrade' if change == 'downgrade' else 'update', 'model': None,
            'source': 'release guard',
        })  # fmt: skip
        m['at'] = min(m['at'], sign)
        if kind == 'darkbloom':
            m['previous'] = m['previous'] or short(previous, 40)
            model = detail.get('model')
            m['model'] = m['model'] or (model if isinstance(model, str) else None)
    for m in found.values():
        out = (published or {}).get(m['version'])
        if finite(out) and m['change'] == 'update':
            m['at'] = min(m['at'], out)
    for version, out in (published or {}).items():
        if finite(out) and isinstance(version, str) and (version, None) not in found:
            found[(version, None)] = {
                'at': out, 'version': version, 'previous': None, 'change': 'update',
                'model': None, 'source': 'published',
            }  # fmt: skip
    if not rows and not found:
        return darkbloom_change(query, cache, now, within)  # no G9 record: the budget's
    moments = [m for m in found.values() if 0 <= now - m['at'] <= within]
    return max(moments, key=lambda m: m['at']) if moments else None


# ---- the report ---------------------------------------------------------------------------


class WatchdogTail:
    """The tail of Darkbloom's watchdog.log (read only), parsed again only when it changed."""

    def __init__(self, path):
        self.path = pathlib.Path(path)
        self.key, self.events = None, []

    def __call__(self):
        try:
            stat = self.path.stat()
            key = (stat.st_mtime, stat.st_size)
            if key != self.key:
                with open(self.path, 'rb') as handle:
                    if stat.st_size > READ_LIMIT:
                        handle.seek(-READ_LIMIT, 2)
                    text = handle.read(READ_LIMIT).decode('utf-8', 'replace')
                self.key, self.events = key, parse_watchdog(text)
        except OSError:
            self.key, self.events = None, []
        return self.events


class GuardianReport:
    """/api/guardian/report for the collector (see the module docstring). report() never
    raises for one missing source: that section is None or empty.

    `vm(now)`: Darkbloom's memory pressure from `vm_stat` when daemon-state doesn't report it;
    guardian_verdict.VM by default (the verdict's own cached reading), none without it.
    `ports`: guardian_ports.PortCheck by default (B13), none without that module."""

    def __init__(self, collector, clock=time.time, vm=None, ports=None):
        self.c = collector
        self.h = collector.history
        self.clock = clock
        self.vm = vm if vm is not None else getattr(guardian_verdict, 'VM', None)
        self.lock = threading.Lock()
        self.cached = None
        evidence = getattr(collector, 'network_evidence', None)
        self.peers = PeerWarmth(
            self.h,
            (lambda: evidence.own_cell()) if evidence is not None else (lambda: None),
            getattr(collector, 'network_self_ids', lambda: ()),
        )
        home = pathlib.Path(getattr(collector, 'home', None) or pathlib.Path.home())
        self.watchdog = WatchdogTail(home / '.darkbloom' / 'watchdog.log')
        if ports is None and guardian_ports is not None:
            ports = guardian_ports.PortCheck()
        self.ports = ports

    def report(self, now=None):
        now = self.clock() if now is None else now
        with self.lock:
            cached = self.cached
            if cached is not None and 0 <= now - cached['at'] < REPORT_SECONDS:
                return cached
            value = self.build(now)
            self.cached = value
            return value

    def section(self, name, build, default=None):
        try:
            return build()
        except Exception:
            log.exception('Guardian report: %s unavailable', name)
            return default

    def query(self, sql, args=()):
        try:
            with self.h.lock:
                return self.h.db.execute(sql, args).fetchall()
        except sqlite3.OperationalError:
            return None  # a table this build doesn't have (G4's guardian_decisions)

    def identity(self):
        account = device = ''
        try:
            account, device = self.c.demand_identity()
        except Exception:
            pass
        return account or getattr(self.c, 'account', '') or '', device or ''

    def build(self, now):
        o = getattr(self.c, 'optimizer', None)
        account, device = self.identity()
        events = self.section('events', lambda: self.events(account, device, now), [])
        decisions = self.section('decisions', lambda: self.decisions(now), [])
        journal = self.section('journal', lambda: self.journal(account, now), [])
        return clean({
            'at': now,
            'facts': self.section('facts', lambda: self.facts(o, now)),
            'bloomgauge': self.section('bloomgauge', lambda: self.bloomgauge(o, now)),
            'actions': self.section(
                'actions', lambda: self.actions(events, decisions, journal, now), []
            ),
            'restarts': self.section(
                'restarts', lambda: self.restarts(o, events, decisions, journal, now)
            ),
            'peers': self.section('peers', lambda: self.peers.view(now)),
            'work': self.section('work', lambda: self.work(now)),
            'network': self.section('network', lambda: self.network(o, now)),
            'darkbloomUpdate': self.section('darkbloomUpdate', lambda: self.darkbloom_update(now)),
        })

    # -- sections --

    def facts(self, o, now):
        raw, settings = {}, {}
        if o is not None:
            with o.lock:
                raw = copy.deepcopy(o.raw) if isinstance(o.raw, dict) else {}
                settings = copy.deepcopy(o.state) if isinstance(o.state, dict) else {}
        with self.c.lock:
            hardware = dict(self.c.hardware or {})
            hardware_at = getattr(self.c, 'hardware_at', None)
        out = chain_facts(raw, hardware, hardware_at, now, self.vm)
        out['mac']['battery'] = power_view(self.c, now)
        out['scope'] = guardian_scope(settings)
        out['keepEarning'] = keep_earning(o, now) if o is not None else None
        out['keepLoaded'] = keep_loaded(o, now) if o is not None else None
        # Models held at once: Darkbloom holds fewer of the selected models than there are.
        out['modelSlots'] = model_slots_view(o, now) if o is not None else None
        out['ports'] = self.section('ports', lambda: self.port_facts(o, raw, now))
        return out

    def port_facts(self, o, raw, now):
        """B13: guardian_ports' reading, only when a port is worth a look (Darkbloom runs; its
        local endpoint is on, or this Mac isn't earning). None otherwise: no lsof runs."""
        if self.ports is None or guardian_ports is None:
            return None
        running = bool(state_fresh(raw, now))
        if not running:
            return None
        local_port = None
        if o is not None:
            try:
                local_port = guardian_ports.local_endpoint_port(
                    o.read_agent().get('ProgramArguments')
                )
            except Exception:
                log.debug('Launch agent unreadable for the port check', exc_info=True)
        code = guardian_ports.verdict_code(getattr(self.c, 'guardian_verdict', None), now)
        ports = guardian_ports.ports_needed(running, code, local_port)
        pid = raw.get('pid')
        own = (pid,) if isinstance(pid, int) and not isinstance(pid, bool) else ()
        return self.ports.check(now, ports, local_port, own)

    def bloomgauge(self, o, now):
        if o is None:
            return None
        with o.lock:
            state = o.state if isinstance(o.state, dict) else {}
            mode = short(state.get('mode'), 32)
            managed = manager_runs(state)  # pure and cheap (the optimizer imported manager)
            trip = None  # the starved-home trip lane went with the home model (1.66)
            status, detail, next_switch = o.status, o.detail, o.next_switch
        stall = None
        try:
            stall = o.stall.snapshot(now)
        except Exception:
            log.debug('Stall snapshot unavailable', exc_info=True)
        return {
            'mode': mode,
            'manager': managed,
            'status': short(status, 40),
            'detail': short(detail, 400),
            'nextSwitchAt': next_switch if finite(next_switch) and next_switch > now else None,
            'stall': stall if isinstance(stall, dict) else None,
            'verdictProbeOnly': verdict_probe_only(),
            'budget': budget_view(o, now),
            'trip': trip,
        }

    def events(self, account, device, now):
        """opt_events over the last 7 days and COMMAND_BEFORE (for restarts, then actions)."""
        where, args = 'at>=? AND at<=?', [now - 7 * DAY - COMMAND_BEFORE, now + 60]
        if account:
            where += ' AND account=?'
            args.append(account)
        if device:
            where += ' AND device=?'
            args.append(device)
        rows = self.query(
            'SELECT at,kind,model,detail FROM opt_events WHERE %s ORDER BY at' % where, args
        )
        return [(r[0], r[1], r[2], r[3] or '') for r in rows or () if finite(r[0])]

    def decisions(self, now):
        """G4's guardian_decisions over the last 7 days (same storage, read only)."""
        rows = self.query(
            'SELECT at,last_at,repeats,who,kind,action,target,allowed,code,reason,why '
            'FROM guardian_decisions WHERE last_at>=? ORDER BY id',
            (now - 7 * DAY - COMMAND_BEFORE,),
        )
        keys = (
            'at', 'lastAt', 'repeats', 'who', 'kind', 'action', 'target', 'allowed', 'code',
            'reason', 'why',
        )  # fmt: skip
        return [dict(zip(keys, r)) for r in rows or () if finite(r[0])]

    def journal(self, account, now):
        """The decision journal's (at, reason) of Start and Stop in BloomGauge and of pauses."""
        rows = self.query(
            'SELECT at,reason FROM optimizer_decisions WHERE at>=? AND (reason LIKE ? OR '
            'reason LIKE ? OR reason LIKE ?)' + (' AND account=?' if account else ''),
            (now - 7 * DAY - COMMAND_BEFORE, STARTED + '%', STOPPED + '%', PAUSED + '%')
            + ((account,) if account else ()),
        )
        return [(r[0], r[1] or '') for r in rows or () if finite(r[0])]

    def actions(self, events, decisions, journal, now):
        marks = pick_marks(events, journal)
        out = []
        for at, kind, model, detail in events:
            who = ACTION_KINDS.get(kind)
            if who is None or not 0 <= now - at <= DAY:
                continue
            if kind == 'manager' and not detail.startswith('Loading '):
                continue
            if kind == 'switching':
                who = switch_who(at, detail, marks)[0]
            who = who_of(kind, detail, who)
            out.append(
                {
                    'at': at,
                    'source': 'event',
                    'kind': kind,
                    'who': who,
                    'model': short(model, 200),
                    'detail': short(detail, 400) or '',
                    'ok': False if kind in FAILED_KINDS else None,
                }
            )
        shown = [(a['at'], a['who'], a['kind']) for a in out]
        for d in decisions:
            last = d['lastAt'] if finite(d['lastAt']) else d['at']
            if not 0 <= now - last <= DAY:
                continue
            allowed = bool(d['allowed'])
            who = 'you' if d['kind'] == 'manual' else 'bloomgauge'
            # The same command (or notice) already in the list from the activity log: shown once.
            # A refusal is the budget's own news, except the quarantine its notice tells.
            told = any(
                abs(at - d['at']) <= DUPLICATE_SECONDS
                and (kind == 'manager-notice' if d['action'] in NOTICE_ACTIONS else w == who)
                for at, w, kind in shown
            )
            if told and (allowed or d['action'] in NOTICE_ACTIONS):
                continue
            text = (d['reason'] if not allowed else d['why']) or d['reason'] or d['why']
            if d['action'] == 'lift':  # its `why` alone ("an hour of steady earning") says little
                text = 'BloomGauge may restart Darkbloom on its own again (%s).' % (
                    d['why'] or 'the quarantine ended'
                )
            out.append(
                {
                    'at': last,
                    'source': 'decision',
                    'kind': short(d['action'], 40) or 'decision',
                    'who': who,
                    'model': short(d['target'], 200),
                    'detail': short(text, 400) or '',
                    'ok': allowed,
                    'code': short(d['code'], 40),
                    'repeats': d['repeats'] if isinstance(d['repeats'], int) else 1,
                }
            )
        out.sort(key=lambda a: -a['at'])
        return out[:ACTIONS_SHOWN]

    def restarts(self, o, events, decisions, journal, now):
        since = now - 7 * DAY
        rows = self.query(
            'SELECT data FROM provider_sessions WHERE id>(SELECT COALESCE(MAX(id),0) FROM '
            'provider_sessions)-?',
            (SESSION_ROWS,),
        )
        sessions = []
        for (data,) in rows or ():
            try:
                value = json.loads(data)
            except (TypeError, ValueError):
                continue
            if isinstance(value, dict):
                sessions.append(value)
        current = None
        if o is not None:
            with o.lock:
                raw = o.raw if isinstance(o.raw, dict) else {}
                started, models = raw.get('started_at'), raw.get('advertised_models')
                if state_fresh(raw, now) and finite(started):
                    current = {'at': started, 'models': observed_models(models)}
        starts = start_times(sessions, since, now, current)
        decisions = [
            (d['at'], d['kind'], d['action'], d['target'], d['allowed']) for d in decisions
        ]
        commands = command_evidence(events, decisions, journal)

        def off_before(at):
            row = self.query(
                'SELECT COUNT(*) FROM samples WHERE at>=? AND at<?', (at - OFF_BEFORE, at)
            )
            return bool(row) and row[0][0] < OFF_SAMPLES

        restarts = attribute_starts(
            starts, commands, self.watchdog(), off_before, user_stops(events, journal)
        )
        for r in restarts:
            r['model'] = short(r['model'], 200)
        return restart_summary(restarts, now)

    def work(self, now):
        evidence = getattr(self.c, 'network_evidence', None)
        if evidence is None:
            return None
        s = evidence.self_percentile(hours=4, now=now)
        if not s:
            return None
        return {
            'at': s.get('at'),
            'model': short(s.get('model'), 200),
            'windows': s.get('windows'),
            'reqPerHour': rounded(s.get('req_h'), 1),
            'percentile': rounded(s.get('percentile'), 3),
            'peers': rounded(s.get('peers'), 1),
            'peerMedianReqPerHour': rounded(s.get('peer_req_h_median'), 1),
            'peerZeroShare': rounded(s.get('peer_p_zero'), 3),
            # Over the last 2 h: this cell's peers on this Mac's model without work, and the
            # best other model on dedicated Macs of this cell (stall_recovery.class_work).
            'classWork': self.section(
                'classWork',
                lambda: class_work(
                    evidence.table(hours=STARVED_HOURS, now=now),
                    evidence.self_percentile(hours=STARVED_HOURS, now=now),
                ),
            ),
        }


    def network(self, o, now):
        """The models this Mac serves, each with its last day across Darkbloom (see the module
        docstring), or None."""
        if o is None:
            return None
        with o.lock:
            raw = o.raw if isinstance(o.raw, dict) else {}
            models = observed_models(raw.get('advertised_models'))
        keep = ('label', 'turnedAway', 'reason', 'machines', 'busy', 'short')
        found = network_supply_demand.facts(self.h, models, now)
        out = [
            {'model': short(m, 200), **{k: f.get(k) for k in keep}}
            for m, f in found.items()
            if isinstance(f, dict)
        ]
        return out or None

    def darkbloom_update(self, now):
        """Darkbloom's newest version change in the last UPDATE_SHOWN, with othersAffected (see
        the module docstring), or None."""
        found = darkbloom_change(self.query, self.h.cache, now)
        if found is None:
            return None
        # Other Macs are judged from B30's own update moment (update_moment: the first sign of
        # the newest version, a failed or rolled-back one too) and without the readings a
        # coordinator restart touched, so this screen and B30's hold give one answer.
        moment = update_moment(self.query, self.h.cache, now)
        at = moment['at'] if moment else found['at']
        models = members(found.pop('model'))
        if not models:
            o = getattr(self.c, 'optimizer', None)
            if o is not None:
                with o.lock:
                    raw = o.raw if isinstance(o.raw, dict) else {}
                    models = observed_models(raw.get('advertised_models'))
        o = getattr(self.c, 'optimizer', None)
        health = getattr(self.c, 'network_health', None) or getattr(o, 'network_health', None)
        fleet = fleet_now(self.query, models, now, at, skip=restart_spans(health, now))
        # B30's notice for this update holds (stall_recovery.update_told): the same hysteresis.
        told = self.query(
            "SELECT MIN(at) FROM opt_events WHERE kind='stall-hold' AND at>=? AND at>=? AND "
            'at<=? AND instr(detail,?)>0',
            (at, now - BASE_NIGHT_SECONDS, now + 60, UPDATE_HOLD_WORDS),
        )
        told_at = told[0][0] if told and finite(told[0][0]) else None
        affected = others_affected(fleet, holding=told_at is not None)
        if affected is None and told_at is not None:
            # R2: a feed that can't tell. B30 keeps holding (update_hold's gap,
            # UPDATE_UNKNOWN_SECONDS) until its one restart after the notice, so the screen
            # keeps waiting until a restart or unstarted one is on record.
            restarted = self.query(
                "SELECT 1 FROM opt_events WHERE kind IN ('stall-restart','stall-unstarted') "
                'AND at>=? AND at<=? LIMIT 1',
                (told_at, now + 60),
            )
            affected = None if restarted else True
        found['fleet'] = fleet
        found['othersAffected'] = affected
        # R3: B30 judges by other Macs for a night after its notice, whatever the update's age;
        # the screen names the update that long too.
        found['holding'] = told_at is not None
        return found


def attach(collector):
    """The collector's GuardianReport, listening to the public /v1/stats fetches for peer
    warmth; None when it can't be set up. Never raises."""
    try:
        report = GuardianReport(collector)
        collector.network.listeners.append(report.peers.on_network)
        return report
    except Exception:
        log.exception('Guardian report unavailable')
        return None
