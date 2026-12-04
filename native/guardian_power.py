"""Guardian G5: power and sleep alerts, sent before the Mac sleeps (private, Guardian).

A sleeping Mac can't send an alert, so this warns while it still can: once an earning Mac has
been on battery for a couple of minutes (or its charger can't keep up with the load), at 30%
and 15% battery with the time left at the recent drain, and once more when power is back.
Darkbloom's `caffeinate -s` holds the Mac awake only on AC; on battery it runs until macOS's
Low Power Sleep at about 1% (Sep 25 21:22 and Sep 29 00:27), and closing the lid without an
external display sleeps it even on AC (Sep 26 20:49).

"Earning" means the provider is online with a model loaded (daemon-state fresh, trust
online, a warm model): Darkbloom pays the base reward only then.

Readings (read-only and cheap; `tick` runs on the collector's 5-second notification loop):
- power source: the telemetry helper's one-second `powerSource` (no new polling);
- battery: `ioreg -a -r -n AppleSmartBattery -d 1` (percent, AC attached, charging, current,
  charge, macOS's own time to empty), `pmset -g batt` if that fails; at most every 30 s;
- lid and last sleep reason: `ioreg -a -r -n IOPMrootDomain -d 1`, and boot, sleep and wake
  times: `sysctl -n kern.boottime kern.sleeptime kern.waketime`; every 60 s and after a wake;
- FileVault (`fdesetup status`) daily; automatic login and pending macOS updates from their
  world-readable preference files, hourly.

Events for the G3 ledger (table guardian_power_events, one row per observation):
  id INTEGER PRIMARY KEY, at REAL, kind TEXT, until REAL, percent REAL, earning INTEGER,
  detail TEXT (JSON)
  kind 'ac' | 'battery' | 'draining' | 'ups': the power state from `at` until the next of
      these; 'draining' = AC attached but the battery discharging (a charger too weak for the
      load); detail {"from": the previous state}.
  kind 'lid-closed' | 'lid-open': the lid as seen while awake (closed while awake means an
      external display keeps the Mac awake; a closed lid that sleeps the Mac, seen in a
      maintenance DarkWake, is left to the sleep row); detail {"lidSleeps": bool}.
  kind 'sleep': macOS slept from `at` to `until` (kern.waketime), maintenance DarkWakes in
      between folded in (the first sleep since the last full wake, as pmset shows it). `at`
      is kern.sleeptime, or this process's last pass before the gap when kern.sleeptime is a
      later "Maintenance Sleep" (the DarkWakes ran without it); detail {"reason":
      IOPMrootDomain "Last Sleep Reason" of the first sleep ("Low Power Sleep", "Clamshell
      Sleep", "Idle Sleep", ...; null when only DarkWakes' own were seen), "wake": "Wake
      Reason", "power": the power state before, "darkWakes": true when some were folded in}.
  kind 'restart': the Mac booted at `at` (kern.boottime); `until` = BloomGauge's first
      reading after it when that came within an hour (login and app start), else NULL;
      detail {"login": why a restart waits for a login, or null}.
  percent: battery percent at `at` (for 'sleep', the last reading before it); earning: 1 when
  the provider was online with a model loaded then (for 'sleep', just before it). Rows older
  than 90 days are deleted. `power_events(history, start, end)` reads them.

Alerts go through alerts.Alerts.send as kind 'power' (notify_settings: Mac and phone; on by
default for a new install, and after an update as the owner's 'problems' switches). Urgent,
so quiet hours don't hold "on battery" or a low battery; a weak charger waits for them to
end. Limits (a laptop unplugged to move it is not news):
- "on battery" (or "on UPS power") once the Mac has earned on it for CONFIRM (2 min), at most
  once per 30 min (a loose cable); its time left needs FIRST_READINGS battery readings,
  before that it names none;
- "charger not keeping up" once per plug-in (until the Mac is unplugged), not urgent;
- each battery level once until the battery charges 5 points above it;
- the "back on power" note only after an alert, to the Mac only, never in quiet hours;
- at most DAILY_CAP in any 24 hours.
"""

import copy
import json
import logging
import math
import platform
import plistlib
import re
import subprocess
import threading
import time

from alerts import NOBODY, OFF, QUIET, RETRY, SENT
from notify_settings import KINDS, quiet_now
from provider_reporting import state_fresh

log = logging.getLogger('bloom.guardian.power')

KIND = 'power'
BATTERY_EVERY = 30  # seconds between battery reads, at most
NO_BATTERY_EVERY = 1800  # a Mac without a battery: look again rarely
SYSTEM_EVERY = 60  # lid, sleep, wake and boot times
FILEVAULT_EVERY = 86400
PREFS_EVERY = 3600
RETRY_READ = 3600  # a check that failed (FileVault) is tried again after an hour
READ_TIMEOUT = 3  # like the optimizer's pmset check
TELEMETRY_FRESH = 10  # the telemetry helper writes every second
BATTERY_FRESH = 120  # an older battery reading (failed reads) no longer counts
WAKE_GAP = 30  # the 5-second loop paused this long: the Mac probably slept
# The last sleep followed a maintenance DarkWake (Andrew's pmset log, Sep: 73 of 73).
DARK_SLEEPS = ('Maintenance Sleep', 'Sleep Service Back to Sleep')
DARK_WAKE_MAX = 600  # a DarkWake runs 45 s (pmset); a sleep this soon after one continues it
SLEEP_SLACK = 60  # kern.sleeptime this long after the loop's last pass: an earlier sleep
SLEEP_PERCENT = 1  # macOS's Low Power Sleep (Sep 25 and Sep 29: at 1%)
LEVELS = (30, 15)
REARM = 5  # a battery level re-arms once the battery is this far above it
AC_CONFIRM = 60  # power must hold this long to end a run (a loose cable)
CONFIRM = 120  # earning this long on battery (a weak charger, a UPS) before the first alert
FIRST_READINGS = 3  # battery readings in the run before an alert names the time left
BATTERY_REARM = 1800  # at most one "on battery" alert per 30 min
DAILY_CAP = 8  # alerts in any 24 hours (rolling, not reset at midnight)
CAP_WINDOW = 86400
RETRY_EVERY = 30
DRAIN_MA = -300  # AC attached and the current this low on two reads: the charger can't keep up
RUNWAY_WINDOW = 900  # battery current averaged over the last 15 min
SLOPE_WINDOW = 1800
SLOPE_MIN_SPAN = 600
SLOPE_MIN_DROP = 2
MAX_RUNWAY = 48 * 60
KEEP_SECONDS = 90 * 86400
STATE_KEY = 'guardian-power'
DISCHARGING = ('battery', 'draining', 'ups')
POWER_KINDS = ('ac',) + DISCHARGING
LOGIN_PREFS = '/Library/Preferences/com.apple.loginwindow.plist'
UPDATE_PREFS = '/Library/Preferences/com.apple.SoftwareUpdate.plist'
# The read-only commands.
BATTERY_READ = ('/usr/sbin/ioreg', '-a', '-r', '-n', 'AppleSmartBattery', '-d', '1')
PMSET_READ = ('/usr/bin/pmset', '-g', 'batt')
ROOT_READ = ('/usr/sbin/ioreg', '-a', '-r', '-n', 'IOPMrootDomain', '-d', '1')
TIMES_READ = ('/usr/sbin/sysctl', '-n', 'kern.boottime', 'kern.sleeptime', 'kern.waketime')
FILEVAULT_READ = ('/usr/bin/fdesetup', 'status')


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


# --- readers (pure parsers; the commands are read-only) -------------------------------


def run(runner, args):
    """stdout bytes of a read-only command, or None when it fails or times out."""
    try:
        result = runner(args, capture_output=True, timeout=READ_TIMEOUT, check=True)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    out = getattr(result, 'stdout', None)
    if isinstance(out, str):
        out = out.encode()
    return out if isinstance(out, bytes) else None


def plist_items(data):
    """ioreg -a output: a list of registry entries, or None."""
    try:
        items = plistlib.loads(data)
    except Exception:
        return None
    return items if isinstance(items, list) else None


def signed(value):
    """A battery current in mA; older ioreg prints a negative one as its unsigned twin."""
    if type(value) is not int:
        return None
    return value - (1 << 64) if value >= 1 << 63 else value


def minutes_left(value):
    """macOS's minutes to empty; 65535 means no estimate yet."""
    return value if type(value) is int and 0 < value < 65535 else None


def parse_battery(data):
    """`ioreg -a -r -n AppleSmartBattery -d 1`: a reading, {'present': False} on a Mac
    without a battery, None when unreadable. `amperage` < 0 is discharging (mA),
    `charge` the charge left (mAh), `remaining` macOS's minutes to empty."""
    items = plist_items(data)
    if items is None:
        return None
    if not items:
        return {'present': False}
    b = items[0]
    if not isinstance(b, dict):
        return None
    current, full = b.get('CurrentCapacity'), b.get('MaxCapacity')
    if type(current) is not int or type(full) is not int or full <= 0 or current < 0:
        return None
    external = b.get('ExternalConnected')
    external = external if type(external) is bool else None
    amperage = signed(b.get('InstantAmperage'))
    if amperage is None:
        amperage = signed(b.get('Amperage'))
    charge = b.get('AppleRawCurrentCapacity')
    remaining = minutes_left(b.get('AvgTimeToEmpty'))
    if remaining is None:
        remaining = minutes_left(b.get('TimeRemaining'))
    return {
        'present': True,
        'percent': max(0, min(100, round(100 * current / full))),
        'external': external,
        'charging': b.get('IsCharging') is True,
        'charged': b.get('FullyCharged') is True,
        'amperage': amperage,
        'charge': charge if type(charge) is int and charge > 0 else None,
        'remaining': remaining if external is False else None,
    }


PMSET_SOURCE = re.compile(r"Now drawing from '([^']+)'")
PMSET_BATTERY = re.compile(
    r'-InternalBattery-\d+[^\n]*?\t\s*(\d+)%;\s*([^;\n]*?)\s*(?:;|present:|$)'
)
PMSET_REMAINING = re.compile(r'(\d+):(\d{2}) remaining')


def parse_pmset(text):
    """`pmset -g batt`, the fallback: percent, AC and charging state, macOS's time to empty.
    It has no current, so a weak charger shows only in the percent."""
    if not isinstance(text, str):
        return None
    source = PMSET_SOURCE.search(text)
    battery = PMSET_BATTERY.search(text)
    if not battery:
        return {'present': False} if source else None
    state = battery.group(2).strip().lower()
    external = source.group(1) == 'AC Power' if source else None
    remaining = PMSET_REMAINING.search(text) if state == 'discharging' else None
    minutes = int(remaining.group(1)) * 60 + int(remaining.group(2)) if remaining else 0
    return {
        'present': True,
        'percent': min(100, int(battery.group(1))),
        'external': external,
        'charging': state in ('charging', 'finishing charge'),
        'charged': state == 'charged',
        'amperage': None,
        'charge': None,
        'remaining': minutes if minutes and external is False else None,
    }


def parse_root(data):
    """`ioreg -a -r -n IOPMrootDomain -d 1`: lid state, whether closing it sleeps the Mac
    (False while an external display keeps it awake) and the last sleep and wake reasons.
    lid None: no lid (a desktop Mac)."""
    items = plist_items(data)
    if not items or not isinstance(items[0], dict):
        return None
    d = items[0]
    closed, sleeps = d.get('AppleClamshellState'), d.get('AppleClamshellCausesSleep')

    def text(key):
        value = d.get(key)
        return value.strip()[:80] if isinstance(value, str) and value.strip() else None

    return {
        'lid': ('closed' if closed else 'open') if type(closed) is bool else None,
        'lidSleeps': sleeps if type(closed) is bool and type(sleeps) is bool else None,
        'sleepReason': text('Last Sleep Reason'),
        'wakeReason': text('Wake Reason'),
    }


SYSCTL_TIME = re.compile(r'\{\s*sec\s*=\s*(\d+),\s*usec\s*=\s*(\d+)\s*\}')


def parse_times(text):
    """`sysctl -n kern.boottime kern.sleeptime kern.waketime`: epoch seconds (None: never)."""
    if not isinstance(text, str):
        return None
    values = [int(s) + int(u) / 1e6 for s, u in SYSCTL_TIME.findall(text)]
    if len(values) != 3:
        return None
    boot, sleep, wake = (v if v > 0 else None for v in values)
    return {'boot': boot, 'sleep': sleep, 'wake': wake}


def parse_filevault(text):
    if not isinstance(text, str):
        return None
    if text.startswith('FileVault is On'):
        return True
    if text.startswith('FileVault is Off'):
        return False
    return None


def read_plist_file(path):
    try:
        with open(path, 'rb') as f:
            data = plistlib.load(f)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def auto_login(prefs):
    """Automatic login is on (loginwindow autoLoginUser); None when unreadable."""
    if prefs is None:
        return None
    user = prefs.get('autoLoginUser')
    return isinstance(user, str) and bool(user.strip())


def pending_update(prefs, os_major):
    """The name of a waiting macOS update within the running major version (automatic
    installs stay within it), or None."""
    updates = prefs.get('RecommendedUpdates') if isinstance(prefs, dict) else None
    for update in updates if isinstance(updates, list) else []:
        if not isinstance(update, dict) or update.get('MobileSoftwareUpdate') is not True:
            continue
        name, version = update.get('Display Name'), update.get('Display Version')
        if (
            isinstance(name, str)
            and name.strip()
            and isinstance(version, str)
            and version.split('.')[0] == os_major
        ):
            return name.strip()[:60]
    return None


def earning_now(raw, now):
    """The provider is online with a model loaded: what Darkbloom pays the base reward for."""
    if not isinstance(raw, dict) or not state_fresh(raw, now):
        return False
    trust, warm = raw.get('trust'), raw.get('warm_models')
    return (
        isinstance(trust, dict)
        and trust.get('status') == 'online'
        and isinstance(warm, list)
        and any(isinstance(m, str) and m for m in warm)
    )


# --- runway and texts -----------------------------------------------------------------


def runway(samples, battery, now):
    """(minutes, source) until Low Power Sleep at this Mac's recent drain, from readings
    taken on battery in this run (while earning where there are some): the mean battery
    current ('current'), else the percent's fall over at least 10 min ('percent'), else
    macOS's own time to empty ('macos'). (None, None) without an estimate, and until the run
    has FIRST_READINGS readings: right after an unplug one reading can be off several-fold
    (the current swings between idle and inference)."""
    percent = (battery or {}).get('percent')
    if not finite(percent) or percent <= 0:
        return None, None
    usable = max(0.0, percent - SLEEP_PERCENT)
    recent = [s for s in samples if 0 <= now - s['at'] <= SLOPE_WINDOW]
    if len(recent) < FIRST_READINGS:
        return None, None
    recent = [s for s in recent if s['earning']] or recent
    window = [s for s in recent if now - s['at'] <= RUNWAY_WINDOW]
    currents = [s['amperage'] for s in window if finite(s['amperage']) and s['amperage'] < 0]
    charges = [s['charge'] for s in window if finite(s['charge'])]
    minutes, source = None, None
    if currents and charges:
        mean = -sum(currents) / len(currents)
        minutes, source = charges[-1] * usable / percent / mean * 60, 'current'
    else:
        span = recent[-1]['at'] - recent[0]['at'] if len(recent) >= 2 else 0
        drop = recent[0]['percent'] - recent[-1]['percent'] if span else 0
        if span >= SLOPE_MIN_SPAN and drop >= SLOPE_MIN_DROP:
            minutes, source = usable / (drop / span * 3600) * 60, 'percent'
        elif finite(battery.get('remaining')) and battery.get('external') is False:
            minutes, source = battery['remaining'] * usable / percent, 'macos'
    if minutes is None or not 0 <= minutes <= MAX_RUNWAY:
        return None, None
    return minutes, source


def runway_text(minutes):
    """'under 10 min', 'about 35 min', 'about 1 h 40 min', 'about 2 h'; None without one."""
    if not finite(minutes) or minutes < 0:
        return None
    if minutes < 10:
        return 'under 10 min'
    fives = int(5 * math.floor(minutes / 5 + 0.5))
    if fives < 60:
        return 'about %d min' % fives
    hours, rest = divmod(int(10 * math.floor(minutes / 10 + 0.5)), 60)
    return 'about %d h' % hours if not rest else 'about %d h %d min' % (hours, rest)


def battery_alert(kind, percent, left):
    """(title, body) for the moment an earning Mac starts to run down."""
    at = ' (%d%%)' % percent if finite(percent) else ''
    if kind == 'ups':
        return (
            'BloomGauge · on UPS power',
            'This Mac is earning on UPS power. It stops earning when the UPS runs out.',
        )
    pace = (
        'It sleeps in %s at this battery drain, and earning stops.' % left
        if left
        else 'It sleeps when the battery runs low, and earning stops.'
    )
    if kind == 'draining':
        return (
            'BloomGauge · charger not keeping up',
            'The battery is draining while this Mac earns on power%s. %s Use a stronger '
            'charger, unless a battery app drains it on purpose.' % (at, pace),
        )
    return (
        'BloomGauge · on battery',
        'This Mac is earning on battery%s. %s Plug it in to keep earning.' % (at, pace),
    )


def low_alert(kind, percent, left):
    pace = (
        'It sleeps in %s at this battery drain.' % left
        if left
        else 'It sleeps when the battery runs low.'
    )
    if kind == 'draining':
        body = "This Mac is still earning, but its charger isn't keeping up. %s" % pace
    else:
        body = 'This Mac is still earning on battery. %s Plug it in to keep earning.' % pace
    return 'BloomGauge · battery at %d%%' % percent, body


def back_alert(kind, percent):
    at = ' (%d%%)' % percent if finite(percent) else ''
    if kind == 'draining':
        return 'BloomGauge · battery steady', 'The battery is no longer draining%s.' % at
    return 'BloomGauge · back on power', 'This Mac is on power again%s.' % at


# --- events (the G3 ledger) -----------------------------------------------------------


def ensure_table(history):
    with history.lock:
        history.db.executescript("""
            CREATE TABLE IF NOT EXISTS guardian_power_events(
                id INTEGER PRIMARY KEY,at REAL NOT NULL,kind TEXT NOT NULL,until REAL,
                percent REAL,earning INTEGER,detail TEXT);
            CREATE UNIQUE INDEX IF NOT EXISTS guardian_power_events_kind_at
                ON guardian_power_events(kind,at);
            CREATE INDEX IF NOT EXISTS guardian_power_events_at ON guardian_power_events(at);
        """)
        history.db.commit()


def power_events(history, start, end):
    """Power, lid, sleep and restart rows touching [start, end), oldest first, plus the
    power state in effect at `start` (the last power row before it)."""
    ensure_table(history)
    columns = 'at,kind,until,percent,earning,detail'
    with history.lock:
        before = history.db.execute(
            'SELECT %s FROM guardian_power_events WHERE at<? AND kind IN (%s) '
            'ORDER BY at DESC LIMIT 1' % (columns, ','.join('?' * len(POWER_KINDS))),
            (start,) + POWER_KINDS,
        ).fetchall()
        rows = history.db.execute(
            'SELECT %s FROM guardian_power_events WHERE at<? AND (at>=? OR until>?) '
            'ORDER BY at,id' % columns,
            (end, start, start),
        ).fetchall()
    out = []
    for r in list(before) + list(rows):  # a power row has no `until`: never in both
        try:
            detail = json.loads(r[5]) if r[5] else {}
        except ValueError:
            detail = {}
        out.append(
            {
                'at': r[0],
                'kind': r[1],
                'until': r[2],
                'percent': r[3],
                'earning': None if r[4] is None else bool(r[4]),
                'detail': detail,
            }
        )
    return out


# --- the monitor ----------------------------------------------------------------------


class GuardianPower:
    """Power, lid and sleep readings, their transitions (guardian_power_events), setup hints
    and the power alerts. Private (Guardian): the collector imports it optionally."""

    def __init__(
        self,
        history,
        alerts,
        runner=subprocess.run,
        read_plist=read_plist_file,
        os_major=None,
    ):
        self.h, self.alerts = history, alerts
        self.runner, self.read_plist = runner, read_plist
        self.os_major = os_major or platform.mac_ver()[0].split('.')[0]
        self.lock = threading.RLock()
        self.battery, self.battery_at, self.drain_reads = None, None, 0
        self.system, self.system_at = None, None
        self.filevault, self.filevault_at = None, None
        self.prefs, self.prefs_at = {'autoLogin': None, 'update': None, 'autoInstall': None}, None
        self.last_tick = None
        # The previous pass: a sleep suspends this process, so after a wake it is what was
        # true just before the Mac slept.
        self.last = {'percent': None, 'earning': None, 'kind': None}
        # The current discharge run: start, kind, since (that kind began), earningSince,
        # samples, AC since, told (its first alert settled), held (waiting for quiet hours).
        self.run = None
        self.ended = None  # a run that just ended, for the "back on power" note
        ensure_table(history)
        with history.lock:
            row = history.db.execute(
                'SELECT kind FROM guardian_power_events WHERE kind IN (%s) '
                'ORDER BY at DESC,id DESC LIMIT 1' % ','.join('?' * len(POWER_KINDS)),
                POWER_KINDS,
            ).fetchone()
            lid = history.db.execute(
                "SELECT kind FROM guardian_power_events WHERE kind IN ('lid-open','lid-closed') "
                'ORDER BY at DESC,id DESC LIMIT 1'
            ).fetchone()
            slept = history.db.execute(
                "SELECT at,until,detail FROM guardian_power_events WHERE kind='sleep' "
                'ORDER BY at DESC,id DESC LIMIT 1'
            ).fetchone()
        self.kind = row[0] if row else None  # the last recorded power state
        self.lid = lid[0][4:] if lid else None
        self.slept = None  # the last sleep row, which a DarkWake's sleep continues
        if slept:
            try:
                detail = json.loads(slept[2]) if slept[2] else {}
            except ValueError:
                detail = {}
            self.slept = {'at': slept[0], 'until': slept[1], 'detail': detail}
        self.state = self.load_state()

    # --- persisted alert state ---

    def load_state(self):
        try:
            saved = self.h.cache(STATE_KEY)
        except (ValueError, TypeError):
            saved = None
        saved = saved if isinstance(saved, dict) else {}
        armed = saved.get('armed') if isinstance(saved.get('armed'), dict) else {}
        sent = saved.get('sent') if isinstance(saved.get('sent'), list) else []
        return {
            'armed': {str(level): armed.get(str(level)) is not False for level in LEVELS},
            'batteryToldAt': saved['batteryToldAt'] if finite(saved.get('batteryToldAt')) else None,
            'owed': saved.get('owed') is True,  # an alert went out; power not back since
            'sent': sorted(t for t in sent if finite(t))[-DAILY_CAP:],  # for the 24-hour cap
            # This plug-in (on power since; None on battery) and the one whose weak charger
            # was already told.
            'plugged': saved['plugged'] if finite(saved.get('plugged')) else None,
            'drainTold': saved['drainTold'] if finite(saved.get('drainTold')) else None,
        }

    def save_state(self, state):
        if state != self.state:
            self.state = copy.deepcopy(state)
            with self.h.lock:
                self.h.cache(STATE_KEY, state)

    # --- reads ---

    def due(self, at, every, now):
        return at is None or not 0 <= now - at < every

    def read(self, now, woke, awake_until=None):
        """Rate-limited reads; True when a new battery reading arrived. `awake_until`: the
        loop's last pass before a gap (the Mac slept since), else None."""
        fresh = False
        every = NO_BATTERY_EVERY if (self.battery or {}).get('present') is False else BATTERY_EVERY
        if self.due(self.battery_at, every, now):
            self.battery_at = now
            out = run(self.runner, list(BATTERY_READ))
            reading = parse_battery(out) if out is not None else None
            if reading is None:
                out = run(self.runner, list(PMSET_READ))
                reading = parse_pmset(out.decode('utf-8', 'replace')) if out is not None else None
            if reading is not None:
                self.battery, fresh = {**reading, 'at': now}, True
                # The current decides, not the charging flag: the battery is paying in.
                weak = (
                    reading.get('present')
                    and reading.get('external') is True
                    and finite(reading.get('amperage'))
                    and reading['amperage'] <= DRAIN_MA
                )
                self.drain_reads = self.drain_reads + 1 if weak else 0
        if self.due(self.filevault_at, FILEVAULT_EVERY, now):
            out = run(self.runner, list(FILEVAULT_READ))
            value = parse_filevault(out.decode('utf-8', 'replace')) if out is not None else None
            if value is not None or self.filevault is None:
                self.filevault = value
            # A failed check is tried again in an hour.
            self.filevault_at = now if value is not None else now - FILEVAULT_EVERY + RETRY_READ
        if self.due(self.prefs_at, PREFS_EVERY, now):
            self.prefs_at = now
            updates = self.read_plist(UPDATE_PREFS)
            self.prefs = {
                'autoLogin': auto_login(self.read_plist(LOGIN_PREFS)),
                'update': pending_update(updates, self.os_major),
                'autoInstall': (updates or {}).get('AutomaticallyInstallMacOSUpdates') is True,
            }
        # Last: a restart row notes whether it waits for a login (FileVault, above).
        if self.due(self.system_at, SYSTEM_EVERY, now) or (
            woke and self.due(self.system_at, BATTERY_EVERY, now)
        ):
            self.system_at = now
            root, times = run(self.runner, list(ROOT_READ)), run(self.runner, list(TIMES_READ))
            root = parse_root(root) if root is not None else None
            times = parse_times(times.decode('utf-8', 'replace')) if times is not None else None
            self.record_system(now, root, times, awake_until)
            previous = self.system or {}  # a failed read keeps the last good one
            self.system = {
                'root': root or previous.get('root'),
                'times': times or previous.get('times'),
            }
        return fresh

    def reading(self, now):
        """The battery reading while it is current; {'present': False} without a battery."""
        b = self.battery
        if not b:
            return None
        if b.get('present') is False:
            return b
        return b if 0 <= now - b['at'] <= BATTERY_FRESH else None

    def percent(self, now):
        b = self.reading(now)
        return b.get('percent') if b and b.get('present') else None

    def power_kind(self, hardware, now):
        """'ac', 'battery', 'draining' (AC attached, battery discharging), 'ups' or None."""
        hardware = hardware if isinstance(hardware, dict) else {}
        at = hardware.get('at')
        fresh = finite(at) and -5 < now - at <= TELEMETRY_FRESH
        source = hardware.get('powerSource') if fresh else None
        b = self.reading(now) or {}
        if source == 'Battery Power':
            return 'battery'
        if source == 'UPS Power':
            return 'ups'
        external = b.get('external') if b.get('present') else None
        if source == 'AC Power' or (source is None and external is True):
            return 'draining' if self.drain_reads >= 2 else 'ac'
        if source is None and external is False:
            return 'battery'
        return None

    # --- events ---

    def event(self, now, kind, at, until=None, percent=None, earning=None, detail=None):
        with self.h.lock:
            self.h.db.execute(
                'INSERT OR IGNORE INTO guardian_power_events(at,kind,until,percent,earning,detail) '
                'VALUES(?,?,?,?,?,?)',
                (
                    at,
                    kind,
                    until,
                    percent,
                    None if earning is None else int(bool(earning)),
                    json.dumps(detail, sort_keys=True) if detail else None,
                ),
            )
            self.h.db.execute('DELETE FROM guardian_power_events WHERE at<?', (now - KEEP_SECONDS,))
            self.h.db.commit()

    def record_system(self, now, root, times, awake_until=None):
        """Lid changes, and each sleep and boot once (the table's (kind, at) is unique).
        `root` and `times`: this read's, None when it failed. `awake_until`: see read()."""
        root, times = root or {}, times or {}
        lid = root.get('lid')
        # A closed lid that sleeps the Mac, seen at all, is seen in a maintenance DarkWake
        # (or just before the sleep): the sleep row tells it. Only a closed lid the Mac stays
        # awake with (an external display) is a lid event.
        if lid and lid != self.lid and (lid == 'open' or root.get('lidSleeps') is False):
            self.event(now, 'lid-' + lid, now, detail={'lidSleeps': root.get('lidSleeps')})
            self.lid = lid
        before = self.last
        sleep, wake = times.get('sleep'), times.get('wake')
        seen = (self.system or {}).get('times') or {}
        if sleep and wake and wake > sleep and wake != seen.get('wake'):
            self.record_sleep(now, sleep, wake, root, before, awake_until)
        boot = times.get('boot')
        if boot and boot != seen.get('boot'):
            self.event(
                now,
                'restart',
                boot,
                until=now if 0 <= now - boot <= 3600 else None,
                detail={'login': self.login_reason()},
            )

    def record_sleep(self, now, sleep, wake, root, before, awake_until):
        """One sleep row per sleep since a full wake (pmset's view): a sleep that follows a
        maintenance DarkWake continues the one before it."""
        reason = root.get('sleepReason')
        dark = reason in DARK_SLEEPS
        prev = self.slept
        if (
            dark
            and prev is not None
            and finite(prev.get('until'))
            and 0 <= sleep - prev['until'] <= DARK_WAKE_MAX
        ):
            # This process ran in the DarkWake that ended the last row: the same sleep goes on.
            detail = {**prev['detail'], 'wake': root.get('wakeReason'), 'darkWakes': True}
            with self.h.lock:
                self.h.db.execute(
                    "UPDATE guardian_power_events SET until=?,detail=? WHERE kind='sleep' AND at=?",
                    (wake, json.dumps(detail, sort_keys=True), prev['at']),
                )
                self.h.db.commit()
            self.slept = {**prev, 'until': wake, 'detail': detail}
            return
        start = sleep
        detail = {'reason': reason, 'wake': root.get('wakeReason'), 'power': before.get('kind')}
        if dark and finite(awake_until) and sleep - awake_until > SLEEP_SLACK:
            # Asleep since this process last ran: DarkWakes it didn't run in moved
            # kern.sleeptime (and the reason) to the last of them.
            start = awake_until
            detail.update(darkWakes=True, reason=None)
        self.event(
            now,
            'sleep',
            start,
            until=wake,
            percent=before.get('percent'),
            earning=before.get('earning'),
            detail=detail,
        )
        self.slept = {'at': start, 'until': wake, 'detail': detail}

    def track(self, now, kind, earning, fresh):
        """Power transitions (events) and discharge runs (alerts)."""
        percent = self.percent(now)
        if kind is not None and kind != self.kind:
            self.event(now, kind, now, percent=percent, earning=earning, detail={'from': self.kind})
            self.kind = kind
        b = self.reading(now) or {}
        sample = (
            {
                'at': b['at'],
                'percent': b['percent'],
                'amperage': b.get('amperage'),
                'charge': b.get('charge'),
                'earning': earning,
            }
            if b.get('present')
            else None
        )
        if kind in DISCHARGING:
            if self.run is None:
                self.run = {
                    'start': now,
                    'kind': kind,
                    'since': now,
                    'earningSince': None,
                    'samples': [],
                    'acSince': None,
                    'told': False,
                    'held': False,
                    'retryAt': 0,
                }
                # A reading already taken on battery (a weak charger needs two) counts now.
                if sample and 0 <= now - b['at'] <= BATTERY_EVERY + 5 and (
                    b.get('external') is False or (finite(b.get('amperage')) and b['amperage'] < 0)
                ):
                    self.run['samples'].append(sample)
            elif fresh and sample:
                self.run['samples'].append(sample)
            if kind != self.run['kind']:
                # Unplugged after a weak charger, or plugged into one: a new first alert.
                self.run.update(kind=kind, since=now, told=False, held=False, retryAt=0)
            self.run['acSince'] = None
            if not earning:
                self.run['earningSince'] = None
            elif self.run['earningSince'] is None:
                self.run['earningSince'] = now
            self.run['samples'] = [s for s in self.run['samples'] if now - s['at'] <= SLOPE_WINDOW]
        elif kind == 'ac' and self.run is not None:
            self.run['acSince'] = self.run['acSince'] or now
            if now - self.run['acSince'] >= AC_CONFIRM:
                self.ended, self.run = self.run, None

    # --- alerts ---

    def send(self, account, event_id, title, body, now, urgent=None, skip=()):
        return self.alerts.send(
            account, KIND, event_id, title, body, screen='overview', now=now, urgent=urgent,
            skip=skip,
        )

    def capped(self, state, now):
        state['sent'] = [t for t in state['sent'] if 0 <= now - t < CAP_WINDOW]
        return len(state['sent']) >= DAILY_CAP

    def count(self, state, now):
        state['sent'] = (state['sent'] + [now])[-DAILY_CAP:]

    def check(self, account, now, kind, earning):
        state = copy.deepcopy(self.state)
        if kind in ('battery', 'ups'):
            state['plugged'] = None
        elif kind in ('ac', 'draining') and state['plugged'] is None:
            state['plugged'] = now  # a new plug-in: its charger may be told about once
        percent = self.percent(now)
        if percent is not None:
            for level in LEVELS:
                if percent >= level + REARM:
                    state['armed'][str(level)] = True
        run = self.run
        if run is not None and kind in DISCHARGING and earning and now >= run['retryAt']:
            if not run['told']:
                self.tell_first(account, now, run, state, percent)
            # The levels follow the first alert, or go ahead while quiet hours hold it.
            if (run['told'] or run['held']) and now >= run['retryAt']:
                self.tell_level(account, now, run, state, percent)
        ended, self.ended = self.ended, None
        if ended is not None and state['owed']:
            state['owed'] = False  # one try: the note is optional
            if not self.capped(state, now) and not quiet_now(self.alerts.settings.get(), now):
                title, body = back_alert(ended['kind'], percent)
                # Good news can wait for the phone: this Mac only, never in quiet hours.
                event_id = 'power-ac-%d' % ended['start']
                if self.send(account, event_id, title, body, now, skip=('phone',)) == SENT:
                    self.count(state, now)
        elif kind == 'ac' and run is None and state['owed']:
            state['owed'] = False  # power came back while BloomGauge wasn't watching
        self.save_state(state)

    def tell_first(self, account, now, run, state, percent):
        """The run's first alert for its current state: on battery or UPS power (urgent), or a
        charger that can't keep up (once per plug-in, and it waits for quiet hours to end)."""
        kind = run['kind']
        weak = kind == 'draining'
        told = state['batteryToldAt']
        if self.capped(state, now):
            run['told'] = True  # the day's alerts are used up
            return
        if weak and state['drainTold'] is not None and state['drainTold'] == state['plugged']:
            run['told'] = True  # this plug-in's charger was already told
            return
        if not weak and finite(told) and 0 <= now - told < BATTERY_REARM:
            run['told'] = True  # a run minutes ago already warned (a loose cable)
            return
        if now - max(run['since'], run['earningSince'] or now) < CONFIRM:
            return  # unplugged for a moment (moving the Mac): not news yet
        minutes, _ = self.runway(now)
        title, body = battery_alert(kind, percent, runway_text(minutes))
        event_id = 'power-%s-%d' % (kind, run['since'])
        status = self.send(account, event_id, title, body, now, urgent=False if weak else None)
        if status in (SENT, OFF):
            run['told'], run['held'] = True, False
            if weak:
                state['drainTold'] = state['plugged']
            if status == SENT:
                self.count(state, now)
                state['owed'] = True
                if not weak:
                    state['batteryToldAt'] = now
                for level in LEVELS:  # the alert says the percent: those levels are told
                    if percent is not None and percent <= level:
                        state['armed'][str(level)] = False
        elif status == QUIET:
            run['held'] = True  # sent when quiet hours end, if the charger still can't keep up
        elif status in (RETRY, NOBODY):
            run['retryAt'] = now + RETRY_EVERY

    def tell_level(self, account, now, run, state, percent):
        if percent is None:
            return
        crossed = [level for level in LEVELS if state['armed'][str(level)] and percent <= level]
        if not crossed:
            return
        if self.capped(state, now):
            for level in crossed:
                state['armed'][str(level)] = False
            return
        level = min(crossed)
        minutes, _ = self.runway(now)
        title, body = low_alert(run['kind'], percent, runway_text(minutes))
        status = self.send(account, 'power-low%d-%d' % (level, run['start']), title, body, now)
        if status in (SENT, OFF):
            for each in crossed:
                state['armed'][str(each)] = False
            if status == SENT:
                self.count(state, now)
                state['owed'] = True
                if run['held']:
                    # It says the charger isn't keeping up: the held first alert is told.
                    run['told'], run['held'] = True, False
                    state['drainTold'] = state['plugged']
        elif status in (RETRY, NOBODY):
            run['retryAt'] = now + RETRY_EVERY

    def runway(self, now):
        run = self.run
        return runway(run['samples'] if run else [], self.reading(now), now)

    # --- the loop ---

    def tick(self, now, hardware, raw, account):
        """One pass of the collector's notification loop (every 5 s)."""
        woke = self.last_tick is not None and now - self.last_tick > WAKE_GAP
        # Outside the lock: the view never waits for a command.
        fresh = self.read(now, woke, self.last_tick if woke else None)
        earning = earning_now(raw, now)
        with self.lock:
            self.last_tick = now
            kind = self.power_kind(hardware, now)
            self.track(now, kind, earning, fresh)
            if account and KIND in KINDS:
                self.check(account, now, kind, earning)
            self.ended = None
            self.last = {'percent': self.percent(now), 'earning': earning, 'kind': kind}

    # --- view and hints ---

    def login_reason(self):
        """Why a restart waits at the login window (Darkbloom starts only after a login)."""
        if self.filevault is True:
            return 'FileVault is on'
        if self.filevault is False and self.prefs.get('autoLogin') is False:
            return 'automatic login is off'
        return None

    def hints(self):
        """Setup hints (not alerts): what can stop earning that no alert can warn about."""
        out = []
        reason = self.login_reason()
        update = self.prefs.get('update')
        if reason and update and self.prefs.get('autoInstall'):
            out.append(
                {
                    'id': 'update',
                    'text': '%s can install on its own. After that restart, this Mac waits for '
                    'your login before it can earn (%s).' % (update, reason),
                }
            )
        elif reason:
            out.append(
                {
                    'id': 'restart',
                    'text': 'After a restart, like a macOS update, this Mac waits for your login '
                    'before it can earn (%s).' % reason,
                }
            )
        root = (self.system or {}).get('root') or {}
        if root.get('lid') == 'open' and root.get('lidSleeps') is True:
            out.append(
                {
                    'id': 'lid',
                    'text': 'Closing the lid puts this Mac to sleep, even on power, and earning '
                    'stops. Keep it open, or connect an external display.',
                }
            )
        elif root.get('lid') and root.get('lidSleeps') is False:
            out.append(
                {
                    'id': 'lid',
                    'text': 'With the lid closed, this Mac stays awake only while an external '
                    'display is connected and it is on power.',
                }
            )
        return out

    def view(self, now=None):
        """The Notifications card's power line and hints (/api/notifications `power`)."""
        now = time.time() if now is None else now
        with self.lock:
            recent = self.last_tick is not None and 0 <= now - self.last_tick <= 60
            kind = self.last['kind'] if recent else None
            minutes, source = self.runway(now) if kind in DISCHARGING else (None, None)
            root = (self.system or {}).get('root') or {}
            return {
                'source': kind,
                'percent': self.percent(now),
                'runway': runway_text(minutes),
                'runwayMinutes': round(minutes) if minutes is not None else None,
                'runwaySource': source,
                'lid': root.get('lid'),
                'lidSleeps': root.get('lidSleeps'),
                'fileVault': self.filevault,
                'hints': self.hints(),
            }
