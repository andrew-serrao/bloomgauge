"""View from any browser (b57-browser-view; BK Main, Thu Oct 8): a read-only page with this Mac's
earnings and status, and My Macs' other Macs, at https://bloomgauge.io/v/<token>, for a computer
that can't run Tailscale (Andrew's work laptop). BK Release's site stores the newest snapshot
for the token and shows it; it has no controls and the Mac takes no orders from it.

SHIPS TO USERS IN 1.62 (Andrew, Oct 16: "yes ship in 1.62"; wording and privacy line OK'd from the
mock). Data leaves the Mac, so it stays off until the person turns it on. Two gates:
- BROWSER_VIEW mirrors lib/browser-view.ts (lib/browser-view.test.mjs checks they agree). ON. Off
  (the Settings row hidden, nothing sent) is the way to pull the feature back.
- PERSONAL_ONLY: when True, only a personal build (installation.personal_edition, channel local)
  or a run from source has it; a beta or release build (edition free) never sends, has no route
  and no row. False since 1.62, so every build has it. The machinery stays for a future switch-off.

The setting: one switch in More > Settings, off by default, turned on and off only on the Mac
(the phone shows its state). On makes a token, secrets.token_urlsafe(32) (43 characters), kept
in the history's cache (CACHE_KEY) and shown only on the Mac as the private link. It is never
logged, and diagnostics, problem reports and usage data never read it. "New link" deletes the
old token's copy on the site and makes a new one. Off deletes the site's copy and forgets it.

Sending (BK Release's contract, live Oct 8): PUT ENDPOINT with "Authorization: Bearer <token>"
and the snapshot as JSON (at most MAX_BYTES; unknown keys are refused), once right after the
switch goes on (or a new link) and then every SEND_EVERY seconds; DELETE ENDPOINT with the same
token revokes it. 204 is done. Anything else is tried again at the next tick, silently, with one
log line per kind of failure (method and status, never the token or a body); 400, 413 and 415
(REFUSED) also show "The website refused the last update." under the switch. The schedule runs
on the monotonic clock, so a clock change or a sleep never bunches or stalls the sends. No app
version, no PUT (the site needs one). A DELETE that doesn't land is tried at each tick for
REVOKE_FOR, then the token is forgotten anyway. Its own thread (Collector.start): nothing here
runs on, or waits for, the collector's loops.

The snapshot (v1) holds only allow-listed numbers and words the app already shows (Overview,
the Pulse, My Macs), never the Mac's name, hostname, address, account or device IDs:
  {v: 1, updatedAt, appVersion,
   fleet: {todayUsd, nowUsdPerHour, macsOnline, macsServing},
   macs: [{label, status, model, nowUsdPerHour, todayUsd, tokensPerMin, zone}] (at most 8),
   demand: null}
- fleet.todayUsd: the account's "$X today", every Mac on it (the snapshot's confirmed hourly
  totals since local midnight, base rewards included). macs[].todayUsd (one Mac only) is
  Overview's Today for this Mac (daily_earnings.today_usd).
- fleet.nowUsdPerHour: My Macs' combined Now $/h (machines.Machines.snapshot ratePerHour).
- macs[].label: chip and memory only, "M5 Pro · 48 GB", else "Other" (LABEL).
- macs[].status: My Macs' state word (lib/my-macs.ts macState, mirrored in mac_state) in the
  site's five words (site_status). A row My Macs shows no state for (connecting, a changed
  identity, no report yet) is left out and not counted.
- macs[].model: My Macs' model line with the app's display names (serving_health.label), only
  the site's characters ([\p{L}\p{N} ·.,:()+\-/×_], text_char), at most 80, whole names only:
  the rest go into "and N more".
- macs[].nowUsdPerHour: that Mac's Now $/h (its summary's 30-minute pace).
- macs[].todayUsd: Overview's today, only while My Macs is this Mac alone (the app has no
  per-Mac today total for several Macs); else null.
- macs[].tokensPerMin, macs[].zone: this Mac only (other Macs' summaries carry neither): the
  tokens meter (lib/hero-traffic.ts tokensPerMinute) and the Pulse meter's word
  (lib/pulse-ruler.ts pulseZone, mirrored in pulse_zone); null on the other Macs.
- demand: null. Model demand's zone is worked out in the page (lib/pay-zones.ts, with its
  hysteresis over the chart's history); there is no copy of it on the Mac yet.
"""

import copy
from datetime import datetime
import json
import logging
import math
from pathlib import Path
import re
import secrets
import subprocess
import threading
import time
import unicodedata
from urllib.parse import urlsplit

import daily_earnings
import installation
import serving_health
import similar_class
import site_post

log = logging.getLogger('bloom.browser_view')

ROOT = Path(__file__).resolve().parent

# The switches (see the module docstring). BROWSER_VIEW mirrors lib/browser-view.ts BROWSER_VIEW.
# PERSONAL_ONLY is False since 1.62: user builds have it too (off until the person turns it on).
BROWSER_VIEW = True
PERSONAL_ONLY = False

# Two bases (BK Release, Oct 8): the API on bloomformac.com, the page on bloomgauge.io
# (bloomformac.com/v/... redirects there). Change a host here only.
API_BASE = 'https://bloomformac.com'
PAGE_BASE = 'https://bloomgauge.io'
ENDPOINT = API_BASE + '/api/view/v1'

PATH = '/api/browser-view'
ACTION = 'browser-view'
CACHE_KEY = 'browser-view-v1'
USER_AGENT = 'BloomView/1.0'
TIMEOUT = 10
SEND_EVERY = 120  # every 2 minutes (the site allows about 10 a minute per token)
IDLE_WAIT = 3600  # off with nothing to delete: only an action wakes the loop
FIRST_SNAPSHOT_WAIT = 10  # on, but the collector has no snapshot yet (just launched)
PEER_WAIT = 5  # My Macs' reads of the other Macs take at most 4 s (machines.fetch_summary)
REVOKE_FOR = 86400  # a DELETE that doesn't land is tried this long, then the token is forgotten
MAX_REVOKE = 8
MAX_BYTES = 4096
MAX_MACS = 8
MODEL_MAX = 80  # the site's limit for model text
SCHEMA = 1
DONE = (200, 202, 204)
# A DELETE the site can't act on is done too: nothing (left) to delete for that token.
GONE = (401, 404, 410)

TOKEN = re.compile(r'[A-Za-z0-9_-]{43}')
LINK = re.compile(re.escape(PAGE_BASE) + r'/v/[A-Za-z0-9_-]{43}')
LABEL = re.compile(r'M\d{1,2}(?: Pro| Max| Ultra)? · \d{1,4} GB')
OTHER = 'Other'
STATUSES = ('Serving', 'Idle', 'Offline', 'Asleep', 'Starting')
# lib/glossary.ts MAC_STATES: the app's own words, sent 1:1 as `state` (beta 58; nightly check
# Oct 9: `status` folds Not earning, Stopped · by you and Can't reach into Offline).
MAC_STATES = (
    'Serving',
    'Idle',
    'Loading',
    'Switching',
    'Stopped',
    'Offline',
    "Can't reach",
    'Not earning',
)
DETAIL_MAX = 16  # the longest stateDetail: 'by BloomGauge'; an age: '59m', '47h', '400d'
TOKENS_PER_HOUR_MAX = 10**9
ZONES = ('Quiet', 'Fair', 'Good', 'Great', 'On fire')
# The site's character class for model text (BK Release): [\p{L}\p{N} ·.,:()+\-/×_]. Letters
# and numbers are Unicode categories L* and N*, as \p{L} and \p{N}.
TEXT_EXTRA = frozenset(' ·.,:()+-/×_')
# Inside that class, the site still refuses text with any of these; the label never has them.
FORBIDDEN = ('://', 'www.', '.local', '.ts.net')
# A refusal the site will repeat until the snapshot changes: the page says so (status()).
REFUSED = (400, 413, 415)

MAC_ONLY = {'status': 'mac_only', 'error': 'Turn this on or off in BloomGauge on your Mac.'}
UNAVAILABLE = {
    'available': False,
    'on': False,
    'canManage': False,
    'link': None,
    'lastSentAt': None,
    'sending': None,
}


def available(config=None):
    """The feature exists in this build: BROWSER_VIEW, and with PERSONAL_ONLY a personal build
    or a run from source (no product-config.json)."""
    if not BROWSER_VIEW:
        return False
    if not PERSONAL_ONLY:
        return True
    config = Path(config) if config is not None else ROOT / 'product-config.json'
    return not config.exists() or installation.personal_edition(config)


# -- small readers --------------------------------------------------------------------------


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def money(value):
    """A dollar amount as sent: finite, not negative, 4 decimals (¢/h with two decimals)."""
    return round(float(value), 4) if finite(value) and value >= 0 else None


def record(value):
    return value if isinstance(value, dict) else {}


def app_version():
    """The app's version; a run from source has no Info.plist and says the release notes' one."""
    version = site_post.app_version()
    if version:
        return version
    try:
        version = json.loads((ROOT / 'release-notes.json').read_text()).get('version')
    except (OSError, ValueError, AttributeError):
        version = None
    return version if isinstance(version, str) and site_post.VERSION.fullmatch(version) else None


def mac_label(chip, memory_gb):
    """'M5 Pro · 48 GB' from the telemetry helper's chip ('Apple M5 Pro') and memory (GiB), else
    'Other'. Never anything the person named or a host knows the Mac by."""
    if not isinstance(chip, str) or not finite(memory_gb) or memory_gb <= 0:
        return OTHER
    name = chip.strip()
    if name.startswith('Apple '):
        name = name[len('Apple ') :].strip()
    label = '%s · %d GB' % (name, round(memory_gb))
    return label if LABEL.fullmatch(label) else OTHER


def text_char(c):
    """One character of the site's class [\\p{L}\\p{N} ·.,:()+\\-/×_]."""
    return c in TEXT_EXTRA or unicodedata.category(c)[0] in 'LN'


def clean_text(value):
    """Model text the site accepts, or None: runs of spaces made one, only the site's characters
    (text_char), no address-like parts, at most MODEL_MAX characters."""
    if not isinstance(value, str):
        return None
    text = ' '.join(value.split())
    if not text or len(text) > MODEL_MAX or not all(text_char(c) for c in text):
        return None
    lower = text.lower()
    if any(part in lower for part in FORBIDDEN):
        return None
    return text


def model_name(model, catalog):
    """The app's one name for a model (serving_health.label: the catalog's display name, else a
    name made from the id), or None when neither is text the site accepts."""
    for name in (_label(model, catalog), _label(model, None)):
        name = clean_text(name)
        if name:
            return name
    return None


def _label(model, catalog):
    try:
        return serving_health.label(model, catalog)
    except Exception:
        return None


def model_text(models, count, catalog):
    """My Macs' model line (lib/my-macs.ts macModels: up to four names joined by " + ", then
    "and N more") with display names, or None without a model. Within MODEL_MAX it keeps whole
    names only: the last ones go into "and N more" (a name the site wouldn't take counts there
    too), never a cut word."""
    given = [m for m in models or () if isinstance(m, str)]
    names = [n for n in (model_name(m, catalog) for m in given) if n]
    total = max(count if type(count) is int else 0, len(given))
    for shown in range(len(names), 0, -1):
        more = total - shown
        text = ' + '.join(names[:shown]) + (' and %d more' % more if more > 0 else '')
        if len(text) <= MODEL_MAX:
            return text
    return None


# -- the app's own words and numbers, mirrored ----------------------------------------------

# lib/my-macs.ts HARD: hard states a Mac's summary names; they outrank paid jobs.
HARD = {
    'by-you': 'Stopped',
    'by-bloomgauge': 'Stopped',
    'update': 'Stopped',
    'not-running': 'Not earning',
}


def mac_state_from_pace(warm, rate, jobs):
    """lib/glossary.ts macStateFromPace: the one Idle test."""
    if not warm:
        return None
    if finite(jobs):
        return 'Serving' if jobs > 0 else 'Idle'
    return 'Idle' if finite(rate) and rate <= 0 else 'Serving'


def mac_state(status, report):
    """lib/my-macs.ts macState: one Mac's state word (lib/glossary.ts MAC_STATES) from its My
    Macs row, or None (connecting, a changed identity, a duplicate device, no report).
    browser_view_cases.json holds the cases both copies are tested on."""
    if status == 'stale':
        return 'Offline'
    if status == 'unreachable':
        return "Can't reach"
    if status != 'connected' or not isinstance(report, dict):
        return None
    if report.get('switching'):
        return 'Switching'
    reason = report.get('reason')
    hard = HARD.get(reason) if isinstance(reason, str) else None
    if hard:
        return hard
    if report.get('ready'):
        return (
            mac_state_from_pace(True, report.get('ratePerHour'), report.get('recentPaidJobs'))
            or 'Serving'
        )
    return 'Loading' if report.get('models') else 'Stopped'


# The site's five words for the app's states. A Mac BloomGauge or Darkbloom is restarting
# ("Stopped · by BloomGauge", "Stopped · update") comes back by itself: Starting.
SITE_STATUS = {
    'Serving': 'Serving',
    'Idle': 'Idle',
    'Loading': 'Starting',
    'Switching': 'Starting',
    'Stopped': 'Offline',
    'Not earning': 'Offline',
    'Offline': 'Offline',
    "Can't reach": 'Offline',
}


# native/machines.py REASONS: the words after " · " for the hard states (lib/my-macs.ts HARD).
STATE_DETAIL = {
    'by-you': 'by you',
    'by-bloomgauge': 'by BloomGauge',
    'update': 'update',
    'not-running': 'not running',
}


def offline_for(at, now):
    """lib/my-macs.ts offlineFor: how long a Mac has not reported, for "Offline 2h": minutes
    under an hour, hours under two days, then days."""
    minutes = max(0, math.floor((now - at) / 60))
    if minutes < 60:
        return '%dm' % minutes
    hours = minutes // 60
    return '%dh' % hours if hours < 48 else '%dd' % (hours // 24)


def state_detail(state, report, now):
    """The words after the state, as the app writes them ("Stopped · by you", "Offline 2h"),
    or None: the hard state's reason (STATE_DETAIL), or how long an Offline Mac hasn't reported."""
    report = record(report)
    if state == 'Offline':
        at = report.get('at')
        return offline_for(at, now) if finite(at) and at <= now else None
    if state in ('Stopped', 'Not earning'):
        return STATE_DETAIL.get(report.get('reason'))
    return None


def site_status(state, report=None):
    """The site's word for a state; None for a row My Macs shows no state for (connecting, a
    changed identity, no report yet): such a row isn't sent."""
    if state is None:
        return None
    if state == 'Stopped' and record(report).get('reason') in ('by-bloomgauge', 'update'):
        return 'Starting'
    return SITE_STATUS.get(state, 'Offline')


MAC_REFERENCE_MIN_HOURS = 24  # lib/pay-zones.ts
LIVE_TYPICAL_MIN_WINDOWS = 48 * 6  # lib/pay-zones.ts: a network typical from 48 h of windows
DEFAULT_STEPS = (0.5, 1, 2)  # lib/pay-zones.ts DEFAULT_STEPS: fair, good, great
_table = None
_table_lock = threading.Lock()


def zone_table():
    """pay_zone_table.json's classes (the copy of lib/pay-zone-table.ts), {} when unreadable."""
    global _table
    with _table_lock:
        if _table is None:
            try:
                classes = json.loads((ROOT / 'pay_zone_table.json').read_text()).get('classes')
                _table = classes if isinstance(classes, dict) else {}
            except (OSError, ValueError, AttributeError):
                _table = {}
        return _table


def chosen_levels(value):
    """lib/pay-zones.ts cardYardstick's first step: ('mine', (fair, good, great)) from the
    ruler's `levels` (pay_levels.PayLevels.view), ('unset', None) when the owner has set none,
    or None from an older collector that sends no `levels`."""
    if not isinstance(value, dict):
        return None
    v = record(value.get('mine'))
    levels = tuple(v.get(n) for n in ('fair', 'good', 'great'))
    if all(finite(x) for x in levels) and 0 < levels[0] < levels[1] < levels[2]:
        return 'mine', levels
    return 'unset', None


def read_ruler(value):
    """lib/pulse-ruler.ts readPulseRuler: the snapshot's pulse.ruler, or None."""
    if not isinstance(value, dict) or not finite(value.get('hours')) or value['hours'] < 0:
        return None

    def amount(v):
        return v if finite(v) and v >= 0 else None

    g = value.get('gemma')
    return {
        'hours': value['hours'],
        'p50': amount(value.get('p50')),
        'p75': amount(value.get('p75')),
        'p90': amount(value.get('p90')),
        'p99Hour': amount(value.get('p99Hour')),
        'gemma': {'hours': g['hours'], 'usdPerHour': amount(g.get('usdPerHour'))}
        if isinstance(g, dict) and finite(g.get('hours'))
        else None,
        'cell': value['cell'] if isinstance(value.get('cell'), str) and value['cell'] else None,
        'classTypicals': value['classTypicals']
        if isinstance(value.get('classTypicals'), dict)
        else None,
        'levels': chosen_levels(value.get('levels')),
    }


def live_table(table, typicals):
    """lib/pay-zones.ts zoneTable's typicals: each class's network typical from
    LIVE_TYPICAL_MIN_WINDOWS windows over the table's (collector.class_typicals), else the table's."""
    out = dict(table)
    for cls, c in (typicals or {}).items():
        c = record(c)
        typical, windows = c.get('typical'), c.get('typicalWindows')
        if (
            isinstance(cls, str)
            and finite(typical)
            and typical > 0
            and finite(windows)
            and windows >= LIVE_TYPICAL_MIN_WINDOWS
        ):
            out[cls] = {**record(out.get(cls)), 'typical': typical}
    return out


def class_typical(cell, table):
    """lib/pay-zones.ts referenceTypical's class step: the table row for this class, else its
    stand-in's (similar_class.choose, lib/similar-class.ts choose), as (typical $/h, True)."""
    if not cell:
        return None, False
    found = cell if cell in table else None
    if found is None:
        stand_in = similar_class.choose(cell, list(table))
        found = stand_in['cell'] if stand_in else None
    if found is None:
        return None, False
    typical = record(table.get(found)).get('typical')
    return (typical if finite(typical) else None), True


def pulse_ruler(value, table=None):
    """lib/pulse-ruler.ts pulseRuler, only what the word needs: {'source', 'levels' (fair, good,
    great $/h) or None, 'fire' ($/h) or None}. This Mac's own last 7 days with 24 warm hours
    (cardYardstick 'mac'), else Gemma's usual on this Mac, else its class's (referenceTypical),
    at 0.5x / 1x / 2x, else nothing yet ('learning'). Before all of those (Andrew, Oct 27): the
    owner's levels ('mine'), On fire from this Mac's own best hours; with none set, no word
    ('unset'), never a scale that moves with pay."""
    data = read_ruler(value)
    if data is not None and data['levels']:
        source, levels = data['levels']
        if levels is None:
            return {'source': source, 'levels': None, 'fire': None}
        fire = data['p99Hour'] if data['hours'] >= MAC_REFERENCE_MIN_HOURS else None
        return {
            'source': source,
            'levels': levels,
            'fire': fire if fire is not None and fire > levels[2] else None,
        }
    if data is not None:
        fair, good, great = data['p50'], data['p75'], data['p90']
        if (
            data['hours'] >= MAC_REFERENCE_MIN_HOURS
            and None not in (fair, good, great)
            and fair > 0
            and good >= fair
            and great >= good
        ):
            fire = data['p99Hour']
            return {
                'source': 'mac',
                'levels': (fair, good, great),
                'fire': fire if fire is not None and fire > great else None,
            }
    gemma = (data or {}).get('gemma')
    usd, basis = None, None
    if gemma and gemma['usdPerHour'] is not None and gemma['usdPerHour'] > 0:
        usd, basis = gemma['usdPerHour'], 'gemma'
    else:
        usd, found = class_typical(
            (data or {}).get('cell'),
            live_table(
                zone_table() if table is None else table, (data or {}).get('classTypicals')
            ),
        )
        basis = 'class' if found else None
    if basis is not None and finite(usd) and usd > 0:
        return {'source': basis, 'levels': tuple(k * usd for k in DEFAULT_STEPS), 'fire': None}
    return {'source': 'learning', 'levels': None, 'fire': None}


def pulse_zone(usd_per_hour, ruler):
    """lib/pulse-ruler.ts pulseZone with pulseZoneLabel: Quiet, Fair, Good, Great or On fire,
    or None without levels or a reading. Each word from its own level up; never time of day."""
    if not finite(usd_per_hour) or not ruler.get('levels'):
        return None
    v = max(0.0, usd_per_hour)
    fair, good, great = ruler['levels']
    if ruler.get('fire') is not None and v >= ruler['fire']:
        return 'On fire'
    if v >= great:
        return 'Great'
    if v >= good:
        return 'Good'
    if v >= fair:
        return 'Fair'
    return 'Quiet'


PULSE_WINDOW = '1800'  # lib/earnings-pulse.ts STEADY_PULSE_WINDOW: Now ¢/h
PULSE_SETTLE_SECONDS = 600  # lib/earnings-pulse.ts: the meter has no word before this


def working(serving):
    """lib/serving-now.ts readServingNow: Darkbloom is working on a request now."""
    serving = record(serving)
    return serving.get('basis') in ('exact', 'proxy') and finite(serving.get('since'))


def meter_zone(pulse, fresh, serving=None, ruler_table=None):
    """The Pulse meter's word on the steady 30 minutes, as Overview shows it
    (components/dashboard/earnings-pulse.tsx): none without a live reading, while the window
    settles (pulseSettled), or while a request runs at $0 (the meter says that instead)."""
    pulse = record(pulse)
    window = record(record(pulse.get('windows')).get(PULSE_WINDOW))
    if not fresh or pulse.get('status') != 'live':
        return None
    rate = window.get('ratePerHour')
    if not rate and working(serving):
        return None
    if not pulse_settled(window.get('seconds')):
        return None
    return pulse_zone(rate, pulse_ruler(pulse.get('ruler'), ruler_table))


def pulse_settled(seconds):
    """lib/earnings-pulse.ts pulseSettled for the 30-minute window."""
    return finite(seconds) and seconds >= PULSE_SETTLE_SECONDS


HERO_TRAFFIC_WINDOW = '60'  # lib/hero-traffic.ts


def tokens_per_minute(traffic, connected, per=60):
    """lib/hero-traffic.ts tokensPerMinute: output tokens per minute now (per=60), or None.
    per=3600: per hour, the glossary's unit (tokens_per_hour)."""
    traffic = record(traffic)
    if not connected or traffic.get('status') != 'live':
        return None
    rate = record(record(traffic.get('windows')).get(HERO_TRAFFIC_WINDOW)).get('tokensPerSecond')
    return round(rate * per) if finite(rate) and rate >= 0 else None


def tokens_per_hour(traffic, connected):
    """Output tokens per hour now (lib/glossary.ts Tokens/hour; hero-meters' rate × 60), or None."""
    return tokens_per_minute(traffic, connected, 3600)


def today_total(hours, now):
    """lib/overview-summary.ts todayTotal: confirmed hourly totals since local midnight (base
    rewards included), or None without the list."""
    if not isinstance(hours, list) or not finite(now):
        return None
    start = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    start = start.timestamp()
    return sum(
        h['usd']
        for h in hours
        if isinstance(h, dict)
        and finite(h.get('at'))
        and finite(h.get('usd'))
        and start <= h['at'] <= now
    )


# -- the snapshot ---------------------------------------------------------------------------


def build(machines, snap, catalog, now, version):
    """Snapshot v1 from My Macs' rows (machines.Machines.snapshot), the collector's snapshot
    parts (collect_inputs) and the model catalog. Pure: no I/O."""
    machines, snap = record(machines), record(snap)
    rows = [
        r
        for r in machines.get('machines') or ()
        if isinstance(r, dict) and r.get('status') != 'duplicate-device'
    ][:MAX_MACS]
    at = snap.get('at') if finite(snap.get('at')) else None
    fresh = at is not None and -10 <= now - at <= 15
    today = today_total(snap.get('monitorHours'), at) if at is not None else None
    # A Mac's own Today is Overview's (daily_earnings.today_usd: this Mac's inference plus base
    # rewards); the fleet's is the account's, all Macs (the hourly totals). With one Mac on the
    # account they agree. An older collector, or none to ask, sends no todayUsd: the hourly sum.
    mac_today = snap['todayUsd'] if 'todayUsd' in snap else today
    alone = len(rows) == 1 and rows[0].get('local') is True
    macs = []
    for row in rows:
        report = row.get('report') if isinstance(row.get('report'), dict) else None
        state = mac_state(row.get('status'), report)
        status = site_status(state, report)
        if status is None:
            continue  # My Macs shows no state for it: not sent, not counted
        rate = record(report).get('ratePerHour') if row.get('status') == 'connected' else None
        local = row.get('local') is True
        macs.append(
            {
                'label': mac_label(record(report).get('chip'), record(report).get('memoryGB')),
                'status': status,
                'state': state,
                'stateDetail': state_detail(state, report, now),
                'model': model_text(
                    record(report).get('models'), record(report).get('modelCount'), catalog
                ),
                'nowUsdPerHour': money(rate),
                'todayUsd': money(mac_today) if alone else None,
                'tokensPerMin': tokens_per_minute(snap.get('traffic'), fresh) if local else None,
                'tokensPerHour': tokens_per_hour(snap.get('traffic'), fresh) if local else None,
                'zone': meter_zone(snap.get('pulse'), fresh, snap.get('servingNow'))
                if local
                else None,
            }
        )
    return {
        'v': SCHEMA,
        'updatedAt': int(now),
        'appVersion': version,
        'fleet': {
            'todayUsd': money(today),
            'nowUsdPerHour': money(machines.get('ratePerHour')),
            'macsOnline': sum(m['status'] in ('Serving', 'Idle', 'Starting') for m in macs),
            'macsServing': sum(m['status'] == 'Serving' for m in macs),
        },
        'macs': macs,
        'demand': None,
    }


SHAPE = {'v', 'updatedAt', 'appVersion', 'fleet', 'macs', 'demand'}
FLEET = {'todayUsd', 'nowUsdPerHour', 'macsOnline', 'macsServing'}
MAC = {
    'label',
    'status',
    'state',
    'stateDetail',
    'model',
    'nowUsdPerHour',
    'todayUsd',
    'tokensPerMin',
    'tokensPerHour',
    'zone',
}
DEMAND = {'model', 'zone'}


def check(snapshot):
    """Raises ValueError unless `snapshot` is exactly snapshot v1's allow-listed shape."""

    def amount(v):
        return v is None or (finite(v) and v >= 0)

    def count(v):
        return type(v) is int and 0 <= v <= MAX_MACS

    def words(v):
        return v is None or (clean_text(v) == v and len(v) <= MODEL_MAX)

    def label_ok(v):
        return v == OTHER or (isinstance(v, str) and LABEL.fullmatch(v) is not None)

    if not isinstance(snapshot, dict) or set(snapshot) != SHAPE:
        raise ValueError('shape')
    if snapshot['v'] != SCHEMA or type(snapshot['updatedAt']) is not int:
        raise ValueError('version')
    version = snapshot['appVersion']
    if not (isinstance(version, str) and site_post.VERSION.fullmatch(version)):
        raise ValueError('appVersion')
    fleet = snapshot['fleet']
    if (
        not isinstance(fleet, dict)
        or set(fleet) != FLEET
        or not amount(fleet['todayUsd'])
        or not amount(fleet['nowUsdPerHour'])
        or not count(fleet['macsOnline'])
        or not count(fleet['macsServing'])
    ):
        raise ValueError('fleet')
    macs = snapshot['macs']
    if not isinstance(macs, list) or len(macs) > MAX_MACS:
        raise ValueError('macs')
    for mac in macs:
        if (
            not isinstance(mac, dict)
            or set(mac) != MAC
            or not label_ok(mac['label'])
            or mac['status'] not in STATUSES
            or mac['state'] not in MAC_STATES
            or not (
                mac['stateDetail'] is None
                or (words(mac['stateDetail']) and len(mac['stateDetail']) <= DETAIL_MAX)
            )
            or not words(mac['model'])
            or not all(
                amount(mac[k]) for k in ('nowUsdPerHour', 'todayUsd', 'tokensPerMin', 'tokensPerHour')
            )
            or (mac['tokensPerHour'] is not None and mac['tokensPerHour'] > TOKENS_PER_HOUR_MAX)
            or mac['zone'] not in (*ZONES, None)
        ):
            raise ValueError('mac')
    demand = snapshot['demand']
    if demand is not None and (
        not isinstance(demand, dict)
        or set(demand) != DEMAND
        or not (isinstance(demand['model'], str) and words(demand['model']))
        or demand['zone'] not in (*ZONES, None)
    ):
        raise ValueError('demand')


def encode(snapshot):
    """The PUT body: compact JSON of at most MAX_BYTES, dropping the last Macs if it must."""
    snapshot = copy.deepcopy(snapshot)
    while True:
        body = json.dumps(snapshot, separators=(',', ':'), allow_nan=False).encode()
        if len(body) <= MAX_BYTES or not snapshot['macs']:
            break
        snapshot['macs'].pop()
    if len(body) > MAX_BYTES:
        raise ValueError('size')
    return body


def collect_inputs(collector, now, stop=None):
    """What build() reads: My Macs' rows (asked twice when there are other Macs, so their reads
    finish in between: the first call starts them, machines.Machines.snapshot), the parts of the
    collector's snapshot it needs, and the model catalog's names."""
    machines = collector.machines.snapshot(24)
    if collector.machines.peers:
        (stop.wait if stop is not None else time.sleep)(PEER_WAIT)
        machines = collector.machines.snapshot(24)
    with collector.lock:
        s = collector.snapshot or {}
        pulse = record(s.get('pulse'))
        snap = copy.deepcopy(
            {
                'at': s.get('at'),
                'pulse': {k: pulse.get(k) for k in ('status', 'windows', 'ruler')},
                'traffic': s.get('traffic'),
                'monitorHours': record(s.get('monitor')).get('hours'),
                'servingNow': record(s.get('provider')).get('servingNow'),
            }
        )
    asked, today = daily_earnings.today_for_collector(collector, now)
    if asked:
        snap['todayUsd'] = today
    with collector.optimizer.lock:
        rows = list(collector.optimizer.catalog or ())
    catalog = [
        {k: r.get(k) for k in ('id', 'display_name', 'name')} for r in rows if isinstance(r, dict)
    ]
    return machines, snap, catalog


# -- the setting and the sender -------------------------------------------------------------


def _transport(method, token, body=None):
    """One PUT or DELETE to ENDPOINT through site_post.send. Returns the status; raises when
    there is no answer. The token goes in the Authorization header only."""
    if method not in ('PUT', 'DELETE') or not TOKEN.fullmatch(token or ''):
        raise ValueError('Unsupported browser view request.')
    headers = {'Authorization': 'Bearer ' + token}
    if body is not None:
        headers['Content-Type'] = 'application/json'
    return site_post.send(method, ENDPOINT, body, headers, TIMEOUT, USER_AGENT)


def link_for(token):
    return PAGE_BASE + '/v/' + token


class BrowserView:
    """The switch, the token and the sender. `inputs(collector, now, stop)` and `transport(
    method, token, body)` are swappable for tests."""

    def __init__(
        self,
        collector,
        enabled=True,
        network_enabled=True,
        transport=None,
        inputs=None,
        clock=time.time,
        version=None,
        monotonic=time.monotonic,
    ):
        self.c = collector
        self.h = collector.history
        self.enabled = bool(enabled) and available()
        self.network_enabled = bool(network_enabled)
        self.transport = transport or _transport
        self.inputs = inputs or collect_inputs
        self.clock = clock  # wall clock: updatedAt, lastSentAt, a DELETE's day
        self.monotonic = monotonic  # the 2-minute schedule: a clock change never moves it
        self.version = version if version is not None else app_version()
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.closed = threading.Event()
        self.stop = None
        self.on, self.token, self.revoke = False, None, []
        # Not saved: when the next PUT is due (monotonic), when the last one went out and how it
        # ended (status()).
        self.next_at = 0.0
        self.last_sent_at = None
        # None: nothing since on or a new link; 'ok', 'failed' (no answer, or one to try again
        # later) or 'refused' (REFUSED: the site won't take this snapshot).
        self.result = None
        self.logged = None  # the kind of failure last logged; None after a success
        if bool(enabled):  # the setup preview reads and keeps nothing
            self._read(self.h.cache(CACHE_KEY))
        if not self.enabled and self.on:
            # A build without the feature (a personal build replaced by a beta) never keeps a
            # link alive: the site's copy is deleted (when this build may use the network).
            self._turn_off()

    def _read(self, saved):
        saved = record(saved)
        token = saved.get('token')
        if saved.get('on') is True and isinstance(token, str) and TOKEN.fullmatch(token):
            self.on, self.token = True, token
        now = self.clock()
        for item in saved.get('revoke') or ():
            item = record(item)
            if (
                isinstance(item.get('token'), str)
                and TOKEN.fullmatch(item['token'])
                and finite(item.get('since'))
                and 0 <= now - item['since'] < REVOKE_FOR
            ):
                self.revoke.append({'token': item['token'], 'since': item['since']})
        self.revoke = self.revoke[-MAX_REVOKE:]

    def _save(self):
        """Under self.lock."""
        self.h.cache(
            CACHE_KEY,
            {'on': self.on, 'token': self.token, 'revoke': [dict(r) for r in self.revoke]},
        )

    def _turn_off(self):
        """Under self.lock (or in __init__): forget the token, keeping it only to delete the
        site's copy (tick)."""
        if self.token:
            self.revoke = (self.revoke + [{'token': self.token, 'since': self.clock()}])[
                -MAX_REVOKE:
            ]
        self.on, self.token, self.result = False, None, None
        self._save()

    def wanted(self):
        """The loop has work: the feature is on here, or a link is still to be deleted."""
        with self.lock:
            return self.network_enabled and (self.enabled or bool(self.revoke))

    # -- the page -----------------------------------------------------------------------------

    def status(self, remote=False):
        """GET /api/browser-view. The link (the token) only on the Mac, never to the phone."""
        if not self.enabled:
            return dict(UNAVAILABLE)
        with self.lock:
            on = self.on and bool(self.token)
            return {
                'available': True,
                'on': on,
                'canManage': not remote,
                'link': link_for(self.token) if on and not remote else None,
                'lastSentAt': self.last_sent_at if on else None,
                'sending': (self.result or 'waiting') if on else None,
            }

    def action(self, data, remote=False):
        """POST /api/browser-view, Mac only: {'action': 'set', 'on': bool} or {'action':
        'new-link'}. Answers at once; the network work happens on the loop's thread."""
        if remote:
            raise PermissionError('mac only')
        if not self.enabled:
            raise ValueError('This isn’t available in this copy of BloomGauge.')
        kind = data.get('action') if isinstance(data, dict) else None
        with self.lock:
            if kind == 'set' and set(data) == {'action', 'on'} and type(data['on']) is bool:
                if data['on'] and not self.on:
                    self.on, self.token, self.result = True, secrets.token_urlsafe(32), None
                    self.last_sent_at, self.next_at = None, 0.0
                    self._save()
                elif not data['on'] and self.on:
                    self._turn_off()
            elif kind == 'new-link' and set(data) == {'action'}:
                if not self.on:
                    raise ValueError('Turn on View from any browser first.')
                self._turn_off()
                self.on, self.token = True, secrets.token_urlsafe(32)
                self.last_sent_at, self.next_at = None, 0.0
                self._save()
            else:
                raise ValueError('Choose a valid action.')
        self.wake.set()
        return self.status(remote)

    # -- the loop -----------------------------------------------------------------------------

    def _note(self, method, status):
        """One log line per kind of failure (method and status only); quiet after a success."""
        kind = (method, status)
        if kind != self.logged:
            self.logged = kind
            if method == 'snapshot':
                log.error('Browser view snapshot not sent (%s); trying again later.', status)
            elif status is None:
                log.warning('Browser view %s got no answer; trying again later.', method)
            else:
                log.warning('Browser view %s answered %s; trying again later.', method, status)

    def _send(self, method, token, body=None):
        try:
            return self.transport(method, token, body)
        except Exception:
            return None  # no answer: the next tick tries again

    def tick(self, now=None):
        """One round: delete what is to be deleted, then send the snapshot when due. Returns the
        seconds until the next round. Never raises for a failed send."""
        now = self.clock() if now is None else now
        if not self.network_enabled:
            return IDLE_WAIT
        with self.lock:
            revoke = [dict(r) for r in self.revoke]
        for item in revoke:
            done = now - item['since'] >= REVOKE_FOR
            if not done:
                status = self._send('DELETE', item['token'])
                done = status in DONE or status in GONE
                if done:
                    if self.logged and self.logged[0] == 'DELETE':
                        self.logged = None
                else:
                    self._note('DELETE', status)
            if done:
                with self.lock:
                    self.revoke = [r for r in self.revoke if r['token'] != item['token']]
                    self._save()
        mono = self.monotonic()
        with self.lock:
            token = self.token if self.enabled and self.on else None
            due = token is not None and mono >= self.next_at
            pending = bool(self.revoke)
        if due:
            if not getattr(self.c, 'snapshot', None):
                return FIRST_SNAPSHOT_WAIT  # just launched: no reading to send yet
            try:
                if self.version is None:  # the site needs one: nothing is sent without it
                    raise LookupError('no app version')
                machines, snap, catalog = self.inputs(self.c, now, self.stop)
                snapshot = build(machines, snap, catalog, self.clock(), self.version)
                check(snapshot)
                body = encode(snapshot)
            except Exception as error:  # the type only: never a message or the token
                self._note('snapshot', type(error).__name__)
                body = None
            status = self._send('PUT', token, body) if body is not None else None
            with self.lock:
                if self.token == token:  # not turned off or replaced meanwhile
                    self.next_at = self.monotonic() + SEND_EVERY
                    if status in DONE:
                        self.result, self.last_sent_at = 'ok', self.clock()
                    elif body is not None:
                        self.result = 'refused' if status in REFUSED else 'failed'
            if body is not None:
                if status in DONE:
                    self.logged = None
                else:
                    self._note('PUT', status)
        with self.lock:
            if self.enabled and self.on:
                return max(1.0, min(SEND_EVERY, self.next_at - self.monotonic()))
            return SEND_EVERY if self.revoke or pending else IDLE_WAIT

    def loop(self, stop):
        """Its own thread (Collector.start): rounds until Quit, woken early by the page."""
        self.stop = stop
        while not stop.is_set() and not self.closed.is_set():
            self.wake.clear()
            try:
                delay = self.tick()
            except Exception as error:  # never the token: the type only
                log.error('Browser view round failed (%s)', type(error).__name__)
                delay = SEND_EVERY
            self.wake.wait(delay)

    def close(self):
        self.closed.set()
        self.wake.set()


# -- routes (collector.Handler) ---------------------------------------------------------------


QR_PATH = PATH + '/qr.png'


def handle_get(handler, path):
    """GET /api/browser-view: the switch on the Mac (with the link) and its state on the phone.
    On the Mac it needs the app window's session cookie: the link is a secret. GET
    /api/browser-view/qr.png (Mac only, same cookie) is that link as a QR code, for the setup
    step and the phone sheet; nothing in the request goes into it."""
    if path not in (PATH, QR_PATH):
        return False
    view = getattr(handler.collector, 'browser_view', None)
    if path == QR_PATH:
        link = None
        if view is not None and not handler.setup_preview and not handler.remote_view:
            if not handler.session_ok():
                handler.session_refused()
                return True
            status = view.status()
            link = status.get('link') if status.get('on') else None
        if not link:
            handler.send_error(404)
            return True
        try:
            png = subprocess.run(
                [str(ROOT / 'qr'), link], capture_output=True, timeout=5, check=True
            ).stdout
        except (OSError, subprocess.SubprocessError):
            handler.send_error(503)
            return True
        handler.send_response(200)
        handler.send_header('Content-Type', 'image/png')
        handler.send_header('Cache-Control', 'no-store')
        handler.send_header('X-Content-Type-Options', 'nosniff')
        handler.send_header('Content-Length', str(len(png)))
        handler.end_headers()
        handler.wfile.write(png)
        return True
    if view is None or handler.setup_preview:
        handler.respond_json(dict(UNAVAILABLE))
        return True
    if not handler.remote_view and not handler.session_ok():
        handler.session_refused()
        return True
    try:
        handler.respond_json(view.status(handler.remote_view))
    except Exception as error:
        log.error('Request failed: %s (%s)', PATH, type(error).__name__)
        handler.respond_json({'error': 'This setting is unavailable right now.'}, 503)
    return True


def handle_post(handler):
    """POST /api/browser-view, Mac only (the phone shows the state). The collector has already
    checked the window's session cookie."""
    if urlsplit(handler.path).path != PATH:
        return False
    if handler.remote_view:
        handler.respond_json(MAC_ONLY, 403)
        return True
    view = getattr(handler.collector, 'browser_view', None)
    if (
        view is None
        or not view.enabled
        or handler.setup_preview
        or not handler.session_ok()
        or not handler.permitted()
        or len(handler.headers.get_all('Origin', [])) > 1
        or handler.headers.get_all('X-Bloom-Action', []) != [ACTION]
    ):
        handler.send_error(403)
        return True
    try:
        data = handler.small_json(256)
    except (ValueError, TypeError):
        handler.respond_json({'error': 'Invalid request.'}, 400)
        return True
    try:
        handler.respond_json(view.action(data, handler.remote_view))
    except PermissionError:
        handler.respond_json(MAC_ONLY, 403)
    except ValueError as error:
        handler.respond_json({'error': str(error)}, 400)
    except Exception as error:
        log.error('Request failed: %s (%s)', PATH, type(error).__name__)
        handler.respond_json({'error': 'Could not save this. Try again.'}, 503)
    return True
