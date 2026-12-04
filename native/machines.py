"""Private, read-only multi-Mac summaries. No provider command proxy or cloud service.

Peers must expose BloomGauge through owner-authenticated Tailscale Serve. Registration
pins an installation; later identity changes require removal and explicit pairing.
Only allowlisted, device-attributed metrics leave the collector through this API.
"""

import copy
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import logging
import math
import re
import threading
import time
import urllib.request
from urllib.parse import urlsplit
import zlib

from browser_view import mac_state
from manager import enabled as manager_enabled
from manager import loaded as manager_loaded
from remote import allowed_port

log = logging.getLogger('bloom.machines')

# Macs My Macs shows, this one included. The page reads this from every reply (`limit`).
LIMIT = 500
# Up to this many Macs the page draws one card each; above it, a table (view=summary and rows).
CARDS = 12
# Reads of other Macs in flight at once, and the threads that run them. A background loop (below)
# starts them, so a Mac that is asleep, and takes its 4 s timeout, never holds an awake one up.
# Seconds one read of another Mac may take (fetch_summary).
READ_TIMEOUT = 4
MAX_READS = 64
WORKERS = 32
# How often a Mac is read again, by fleet size (peers, this Mac not counted): the page's cards and
# the table both want a reading no older than about 2.5 times this.
REFRESH_SECONDS = 15
# The loop reads only while a client (the page, the phone, the browser view) asked this recently.
INTEREST = 60
# A Mac that failed this many reads in a row is read less often, up to BACKOFF_MAX seconds apart.
BACKOFF_FAILS, BACKOFF_FROM, BACKOFF_MAX = 3, 60, 300
HOURS = (1, 24, 168)
ID = re.compile(r'[a-f0-9]{32}')
NAMES = 4  # model names a summary lists; older peers reject more
RATED = 8  # per-model paces a summary carries
# The live pace's window: the pulse's steady 30 minutes (live_earnings.STEADY_PACE_WINDOW), else
# its 5 minutes. A summary says which (rateWindowSeconds); an older peer's sends none and used 5.
PACE_WINDOW, OLD_PACE_WINDOW = '1800', '300'
MODES = ('observe', 'demand', 'week', 'optimize', 'combo')
# Serving vs Idle (the glossary's one test, lib/glossary.ts macStateFromPace): paid jobs this
# Mac finished in the last 10 minutes, counted from its confirmed credits.
RECENT_JOBS_SECONDS = 600
MAX_RECENT_JOBS = 100000
# Why a Mac that isn't serving isn't (one code; My Macs shows one or two words after " · "):
#   by-you         Stopped · by you          you stopped Darkbloom, or its schedule has it off
#   by-bloomgauge  Stopped · by BloomGauge   dark right now because of a BloomGauge switch,
#                                            restart or repair (Guardian's ongoing dark run)
#   update         Stopped · update          Darkbloom stopped to update itself
#   load-failed    Loading failed            Darkbloom's last load of the selected model failed
#   not-running    Not earning · not running Darkbloom isn't running and nobody stopped it
#   not-counted    Not earning · not counted Darkbloom hasn't counted this Mac ready (no base)
#   not-routed     Not earning · not routed  counted ready, but no paid work reaches it while
#                                            the model has demand or Macs like it are busy
#   darkbloom-side Not earning · Darkbloom side  a Darkbloom network problem
REASONS = (
    'by-you',
    'by-bloomgauge',
    'update',
    'load-failed',
    'not-running',
    'not-counted',
    'not-routed',
    'darkbloom-side',
)
# Who holds Darkbloom in a pause on purpose (guardian_pause.py), by the verdict's reason
# (guardian_verdict.PAUSE_REASONS). Every pause keeps `reason` 'by-you', so a build that doesn't
# know `pause` reads the Mac as before ("Stopped"); a build that does words it "Paused for power"
# (lib/glossary.ts pauseLine) and doesn't count it among the Macs that need attention.
PAUSES = {
    'guardian_paused_battery': 'battery',
    'guardian_paused_user': 'user',
    'guardian_paused_addon': 'addon',
}
MISSED_WORK = ('demand_held', 'peers_busy')  # guardian_verdict's base_only reasons for "not routed"
# Guardian's soft verdicts: paid work isn't reaching this Mac (or Darkbloom's side has a problem).
# Sent only with a known count of zero paid jobs: a Mac paid in the last 10 min is earning,
# whatever the network says. Every other reason is a hard state and is sent even with paid jobs.
UNBACKED = ('not-routed', 'not-counted', 'darkbloom-side')


def origin(value):
    """Another Mac's Phone access address: https on its Tailscale name (<mac>.<tailnet>.ts.net) with an optional :<port>; https,
    a Tailscale name, no credentials, path, query or fragment, and a port phone access may use
    (remote.allowed_port: 8443, 443, 10000 or a custom 1024-65535). No port means 443."""
    if not isinstance(value, str) or len(value) > 220:
        raise ValueError('Use the private HTTPS address from Phone access on the other Mac.')
    try:
        u = urlsplit(value.strip())
        port = 443 if u.port is None else u.port
        valid = (
            u.scheme == 'https'
            and allowed_port(port)
            # The port exactly as written ("08443" or an empty one are not addresses we made).
            and u.netloc.lower() in (u.hostname, f'{u.hostname}:{port}')
            and not u.username
            and not u.password
            and not u.query
            and not u.fragment
            and u.path in ('', '/')
            and re.fullmatch(r'[a-z0-9-]+\.[a-z0-9-]+\.ts\.net', u.hostname or '')
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(
            'Use the private Tailscale HTTPS address from Phone access on the other Mac, with its '
            'port and without a path.'
        )
    return f'https://{u.hostname}:{port}'


def label(value):
    if (
        not isinstance(value, str)
        or not 1 <= len(value.strip()) <= 48
        or any(ord(c) < 32 for c in value)
    ):
        raise ValueError('Give this Mac a name of 1–48 characters.')
    return value.strip()


def number(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def text(value, limit=100):
    return value[:limit] if isinstance(value, str) else ''


def model_rates(h, account, device, models, rate, window):
    """Split this Mac's live pace (its `window`) by the models its credits name, or None when
    the split is unknown. Pace comes from confirmed credits, and each credit carries its model."""
    start, end = (number((window or {}).get(k)) for k in ('start', 'end'))
    if rate is None or not models or start is None or end is None:
        return None
    marks = ','.join('?' for _ in models)
    rows = h.db.execute(
        f"SELECT c.model, SUM(c.micro_usd) FROM opt_credits c WHERE c.account=? AND c.at>? AND c.at<=? AND c.model IN ({marks}) AND EXISTS(SELECT 1 FROM opt_identity i WHERE i.device=? AND i.provider=c.provider) GROUP BY c.model",
        (account, start, end, *models, device),
    ).fetchall()
    earned = {m: micro for m, micro in rows if micro and micro > 0}
    total = sum(earned.values())
    if not total:
        return [] if rate == 0 else None
    return sorted(
        ({'model': m, 'ratePerHour': rate * micro / total} for m, micro in earned.items()),
        key=lambda r: (-r['ratePerHour'], r['model']),
    )[:RATED]


def catalog_names(collector, ids):
    """Darkbloom's catalog names for these model ids, from this Mac's catalog ({id: 'Qwen 3.5
    9B'}, family word spaced: optimizer.spaced_catalog), so My Macs and the phone label every
    Mac's models as the Models screens do. Ids the catalog doesn't name are left out; the page
    names them from the id (lib/model-label.ts)."""
    wanted = {m for m in ids if isinstance(m, str)}
    try:
        with collector.optimizer.lock:
            rows = list(collector.optimizer.catalog or ())
    except Exception:
        return {}
    out = {}
    for row in rows:
        if not isinstance(row, dict) or row.get('id') not in wanted:
            continue
        name = row.get('display_name') or row.get('name')
        if isinstance(name, str) and name.strip() and name.strip() != row['id']:
            out[row['id']] = name.strip()[:80]
    return out


def recent_paid_jobs(h, account, device, now):
    """Paid jobs this Mac finished in the last RECENT_JOBS_SECONDS: its confirmed inference
    credits (base rewards and refunds left out). Call with h.lock held."""
    row = h.db.execute(
        "SELECT COUNT(*) FROM opt_credits c WHERE c.account=? AND c.at>? AND c.model!='base_reward' AND c.micro_usd>0 AND EXISTS(SELECT 1 FROM opt_identity i WHERE i.device=? AND i.provider=c.provider)",
        (account, now - RECENT_JOBS_SECONDS, device),
    ).fetchone()
    return min(int(row[0] or 0), MAX_RECENT_JOBS)


def latest_result(collector, now):
    """Guardian's latest analysis (at most 150 s old; absent in the public build), or None.
    Never computes a verdict or waits."""
    guardian = getattr(collector, 'guardian_verdict', None)
    if guardian is None:
        return None
    try:
        return guardian.latest(now)
    except Exception:
        return None


def mac_pause(collector, now):
    """'battery', 'user' or 'addon' while Guardian's latest verdict says a pause on purpose holds
    Darkbloom (BloomGauge's Pause on battery, Pause now, or a Darkbloom add-on), else None. The
    verdict mac_reason reads, so a Mac with a `pause` always has the reason 'by-you'."""
    result = latest_result(collector, now)
    verdict = result.get('verdict') if isinstance(result, dict) else None
    verdict = verdict if isinstance(verdict, dict) else {}
    reasons = verdict.get('reasons') if isinstance(verdict.get('reasons'), list) else []
    if verdict.get('code') != 'paused':
        return None
    return next((PAUSES[r] for r in reasons if isinstance(r, str) and r in PAUSES), None)


def mac_reason(collector, raw, now, ready):
    """One REASONS code for why this Mac isn't serving, or None. Reads what is already
    computed: Guardian's latest verdict (at most 150 s old; absent in the public build) and
    daemon-state's last load error (manager.loaded, with the manager's own check that the
    model hasn't loaded since). Never computes a verdict or runs a command."""
    result = latest_result(collector, now)
    verdict = result.get('verdict') if isinstance(result, dict) else None
    verdict = verdict if isinstance(verdict, dict) else {}
    code = verdict.get('code')
    reasons = verdict.get('reasons') if isinstance(verdict.get('reasons'), list) else []
    runs = result.get('darkRuns') if isinstance(result, dict) else None
    run = runs[0] if isinstance(runs, list) and runs and isinstance(runs[0], dict) else {}
    cause = run.get('cause') if run.get('ongoing') is True else None
    if code == 'paused':
        return 'by-you'
    if code == 'unknown' and 'darkbloom_updating' in reasons:
        return 'update'
    if not ready:
        try:
            failed = manager_loaded(raw, now)[1]
            if failed:
                # An old error: the model loaded and served after it (manager B21).
                failed = not collector.optimizer.manager.loaded_since_error({}, raw)
        except Exception:
            failed = False
        if failed:
            return 'load-failed'
    if code in ('offline', 'not_eligible'):
        if cause == 'bloomgauge':
            return 'by-bloomgauge'
        if cause == 'darkbloom-update':
            return 'update'
        return 'not-running' if code == 'offline' else 'not-counted'
    if code == 'unknown' and 'network_outage' in reasons:
        return 'darkbloom-side'
    quiet = verdict.get('quiet') if isinstance(verdict.get('quiet'), dict) else {}
    if (
        code == 'base_only'
        and any(r in reasons for r in MISSED_WORK)
        and quiet.get('normal') is not True
    ):
        return 'not-routed'
    return None


def local_summary(collector, hours, now=None):
    now = time.time() if now is None else now
    if type(hours) is not int or hours not in HOURS:
        raise ValueError('Choose 1 hour, 24 hours or 7 days.')
    end = int(now // 30) * 30
    start = end - hours * 3600
    account, device = collector.demand_identity()
    with collector.lock:
        snap = copy.deepcopy(collector.snapshot or {})
    with collector.optimizer.lock:
        mode = collector.optimizer.state.get('mode', 'observe')
        switching = bool(collector.optimizer.state.get('pending'))
        managed = mode == 'demand' and manager_enabled(
            collector.optimizer.state.get('demandPolicy')
        )
        raw = dict(collector.optimizer.raw) if isinstance(collector.optimizer.raw, dict) else {}
    known = None
    jobs = None
    covered = 0
    matched = False
    h = collector.history
    # Never sum account balance, base rewards or other providers' credits here.
    with h.lock:
        if account and device:
            matched = bool(
                h.db.execute(
                    'SELECT 1 FROM opt_identity WHERE device=? LIMIT 1', (device,)
                ).fetchone()
            )
            if matched:
                row = h.db.execute(
                    "SELECT SUM(c.micro_usd) FROM opt_credits c WHERE c.account=? AND c.at>=? AND c.at<? AND c.model!='base_reward' AND EXISTS(SELECT 1 FROM opt_identity i WHERE i.device=? AND i.provider=c.provider)",
                    (account, start, end, device),
                ).fetchone()
                known = (row[0] or 0) / 1e6
                jobs = recent_paid_jobs(h, account, device, now)
                previous = start
                for a, b in h.db.execute(
                    'SELECT start,end FROM opt_coverage WHERE account=? AND end>? AND start<? ORDER BY start',
                    (account, start, end),
                ):
                    a, b = max(start, a, previous), min(end - 120, b)
                    covered += max(0, b - a)
                    previous = max(previous, b)
    provider, hw, pulse = (snap.get(k) or {} for k in ('provider', 'hardware', 'pulse'))
    tracking = provider.get('tracking') or {}
    at = number(snap.get('at'))
    fresh = at is not None and -10 <= now - at <= 15
    earn_at = number(pulse.get('updatedAt'))
    money_fresh = (
        fresh
        and earn_at is not None
        and -10 <= now - earn_at <= 120
        and (snap.get('earnings') or {}).get('status') == 'ok'
    )
    windows = pulse.get('windows') if isinstance(pulse.get('windows'), dict) else {}
    pace = PACE_WINDOW if isinstance(windows.get(PACE_WINDOW), dict) else OLD_PACE_WINDOW
    window = windows.get(pace) or {}
    rate = number(window.get('ratePerHour')) if fresh and pulse.get('status') == 'live' else None
    ready = bool(fresh and tracking.get('counting'))
    # A count is only an answer while the credits are current: a stale feed is "unknown", not 0.
    if not money_fresh:
        jobs = None
    reason = pause = None
    if fresh and not switching:
        reason = mac_reason(collector, raw, now, ready)
        if reason == 'by-you':
            pause = mac_pause(collector, now)
    # Which word wins (BK Main, Oct 6): a hard state (stopped by you, by BloomGauge or for an
    # update, not running, the load failed, a Darkbloom-side outage), then paid jobs in the last
    # 10 min, then Guardian's soft verdicts ("not routed", "not counted"), then the 30-min pace.
    # So a soft verdict goes only with a known zero: paid jobs outrank it, and an unknown count
    # (a stale credit feed) can't back it.
    if reason in UNBACKED and jobs != 0:
        reason = None
    names = [text(m, 160) for m in (pulse.get('models') or []) if isinstance(m, str)][:64]
    rates = None
    if matched and rate is not None:
        with h.lock:
            rates = model_rates(h, account, device, names, rate, window)
    # Earning models first, so the names a summary lists are the ones that pay.
    order = {r['model']: i for i, r in enumerate(rates or [])}
    names.sort(key=lambda m: order.get(m, len(order)))
    return {
        'schema': 1,
        'installation': collector.installation,
        'deviceKey': hashlib.sha256(('bloom-fleet-v1:' + device).encode()).hexdigest()
        if matched
        else None,
        'at': at,
        'hours': hours,
        'from': start,
        'to': end,
        'name': collector.machines.name,
        'chip': text(hw.get('chip')),
        'memoryGB': number(hw.get('memoryTotalGB')),
        'models': names[:NAMES],
        'modelCount': len(names),
        'modelRates': rates,
        'strategy': 'manager' if managed else None,
        'ready': ready,
        'switching': switching,
        # Beta 56: paid jobs in the last 10 minutes (Serving vs Idle) and, when this Mac isn't
        # serving, why (REASONS). None: unknown.
        'recentPaidJobs': jobs,
        'reason': reason,
        # Who holds Darkbloom when `reason` is 'by-you' and a pause on purpose does (PAUSES);
        # None for your own Stop. A build without this key reads the Mac as stopped.
        'pause': pause,
        'optimizer': mode if mode in MODES else 'observe',
        'pro': True,  # Bloom 1.36.45 and older require this key from peers.
        'cpuPercent': number(hw.get('cpuPercent')) if fresh else None,
        'gpuPercent': number(hw.get('gpuPercent')) if fresh else None,
        'cpuTempF': number(hw.get('cpuTemp')) * 1.8 + 32
        if fresh and number(hw.get('cpuTemp')) is not None
        else None,
        'gpuTempF': number(hw.get('gpuTemp')) * 1.8 + 32
        if fresh and number(hw.get('gpuTemp')) is not None
        else None,
        'ratePerHour': rate,
        'rateWindowSeconds': int(pace),
        'knownInferenceUsd': known,
        'earningsFresh': money_fresh,
        'coveredSeconds': covered,
        'coverageSeconds': hours * 3600 - 120,
        'scope': 'Device inference only; excludes account base rewards and balances',
    }


def validate_summary(value, hours):
    if (
        not isinstance(value, dict)
        or value.get('schema') != 1
        or not ID.fullmatch(str(value.get('installation', '')))
        or value.get('hours') != hours
    ):
        raise ValueError('This address did not return a compatible BloomGauge Mac summary.')
    keys = {
        'schema',
        'installation',
        'deviceKey',
        'at',
        'hours',
        'from',
        'to',
        'name',
        'chip',
        'memoryGB',
        'models',
        'ready',
        'switching',
        'optimizer',
        'cpuPercent',
        'gpuPercent',
        'cpuTempF',
        'gpuTempF',
        'ratePerHour',
        'knownInferenceUsd',
        'earningsFresh',
        'coveredSeconds',
        'coverageSeconds',
        'scope',
    }
    if not keys.issubset(value):
        raise ValueError('Incomplete Mac summary.')
    if value['deviceKey'] is not None and not re.fullmatch(
        r'[a-f0-9]{64}', str(value['deviceKey'])
    ):
        raise ValueError('Invalid device identity.')
    for key in (
        'at',
        'memoryGB',
        'cpuPercent',
        'gpuPercent',
        'cpuTempF',
        'gpuTempF',
        'ratePerHour',
        'knownInferenceUsd',
    ):
        if value[key] is not None and number(value[key]) is None:
            raise ValueError('Invalid Mac metric.')
    for key in ('from', 'to', 'coveredSeconds', 'coverageSeconds'):
        if number(value[key]) is None:
            raise ValueError('Invalid earnings window.')
    if (
        value['from'] < 0
        or value['to'] - value['from'] != hours * 3600
        or value['coverageSeconds'] != hours * 3600 - 120
        or not 0 <= value['coveredSeconds'] <= value['coverageSeconds']
    ):
        raise ValueError('Invalid earnings coverage.')
    for key in ('ready', 'switching', 'earningsFresh'):
        if type(value[key]) is not bool:
            raise ValueError('Invalid Mac state.')
    if (
        not isinstance(value['models'], list)
        or len(value['models']) > NAMES
        or any(not isinstance(m, str) or len(m) > 160 for m in value['models'])
    ):
        raise ValueError('Invalid model list.')
    if value['optimizer'] not in MODES:
        raise ValueError('Invalid Manager mode.')
    for key, limit in (('name', 48), ('chip', 100), ('scope', 150)):
        if not isinstance(value[key], str) or len(value[key]) > limit:
            raise ValueError('Invalid summary text.')
    # Newer summaries add these; older peers leave them out and read as before.
    count = value.get('modelCount', len(value['models']))
    rates = value.get('modelRates')
    strategy = value.get('strategy')
    pace = value.get('rateWindowSeconds', int(OLD_PACE_WINDOW))
    jobs = value.get('recentPaidJobs')
    reason = value.get('reason')
    pause = value.get('pause')
    if type(count) is not int or not len(value['models']) <= count <= 64:
        raise ValueError('Invalid model count.')
    if rates is not None and (
        not isinstance(rates, list)
        or len(rates) > RATED
        or any(
            not isinstance(r, dict)
            or set(r) != {'model', 'ratePerHour'}
            or not isinstance(r['model'], str)
            or len(r['model']) > 160
            or number(r['ratePerHour']) is None
            for r in rates
        )
        or len({r['model'] for r in rates}) != len(rates)
    ):
        raise ValueError('Invalid model pace.')
    if strategy not in (None, 'manager'):
        raise ValueError('Invalid Manager strategy.')
    if type(pace) is not int or not 60 <= pace <= 86400:  # a later window reads as sent
        raise ValueError('Invalid pace window.')
    if jobs is not None and (type(jobs) is not int or not 0 <= jobs <= MAX_RECENT_JOBS):
        raise ValueError('Invalid recent jobs.')
    if reason is not None and reason not in REASONS:
        reason = None  # a later build's reason: read as none rather than refuse the Mac
    if pause not in (None, *PAUSES.values()):
        pause = None  # likewise a later build's pause
    # Never relay extra fields/secrets from peers.
    return {
        **{k: value[k] for k in keys},
        'modelCount': count,
        'modelRates': [dict(r) for r in rates] if rates is not None else None,
        'strategy': strategy,
        'rateWindowSeconds': pace,
        'recentPaidJobs': jobs,
        'reason': reason,
        'pause': pause,
    }


def split(report):
    """{model: pace} for one Mac, from the models its credits name; None when unknown.
    One model takes the whole pace. A set whose split is unknown (an older peer,
    or no matching credits) adds no per-model pace rather than a guessed even split."""
    rate = report.get('ratePerHour')
    if rate is None:
        return None
    if report.get('modelRates') is not None:
        return {r['model']: r['ratePerHour'] for r in report['modelRates']}
    names = report.get('models') or []
    if len(names) == 1 and report.get('modelCount', 1) == 1:
        return {names[0]: rate}
    return None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('The Mac address redirected. Check its Phone access address.')


_opener = None
_opener_lock = threading.Lock()


def opener():
    """One opener for every read, made when first needed: building one makes an SSL context
    (about 20 ms of CPU that holds the interpreter), and a list of hundreds of Macs is read
    hundreds of times a minute. Ignores environment proxies and refuses redirects."""
    global _opener
    with _opener_lock:
        if _opener is None:
            _opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        return _opener


def fetch_summary(address, hours, timeout=None):
    address = origin(address)
    request = urllib.request.Request(
        address + '/api/machines/summary?hours=' + str(hours),
        headers={'Accept': 'application/json'},
    )
    # No credentials, cookies or incoming headers are forwarded.
    with opener().open(request, timeout=READ_TIMEOUT if timeout is None else timeout) as response:
        if response.status != 200 or response.headers.get_content_type() != 'application/json':
            raise ValueError('Could not read this Mac.')
        body = response.read(16385)
        if len(body) > 16384:
            raise ValueError('Mac summary is too large.')
        return validate_summary(json.loads(body), hours)


def interval(peers):
    """Seconds between reads of one Mac, by how many other Macs are read: the cost is one HTTPS
    request each, so a bigger list is read less often."""
    return (
        REFRESH_SECONDS
        if peers <= 50
        else 2 * REFRESH_SECONDS
        if peers <= 200
        else 4 * REFRESH_SECONDS
    )


def fresh_for(peers):
    """How old a Mac's reading may be and still count as current: its summary's own clock and
    earnings window (`at`, `to`) both move on by one interval between reads."""
    return max(30, 2.5 * interval(peers))


def backoff(fails):
    """Seconds a Mac that did not answer BACKOFF_FAILS reads in a row waits (60, 120, 240, 300)."""
    if fails < BACKOFF_FAILS:
        return 0
    return min(BACKOFF_MAX, BACKOFF_FROM * 2 ** (fails - BACKOFF_FAILS))


def jitter(peer, every):
    """Up to a tenth of the interval, the same for a Mac every time, so reads of a big list
    drift apart instead of arriving together."""
    return zlib.crc32(peer['installation'].encode()) % 1000 / 1000 * every / 10


# Fleet view (a list bigger than CARDS): the page asks for the light summary and one page of rows.
PAGE, MAX_PAGE = 25, 100
TABLE_MODELS = 12  # models the summary lists once the page is a table
ATTENTION_NAMES = 5  # Macs the home banner names
CHIP_CLASSES = 16
# The Macs counted by state (the table's strip), in this order. A Mac is in one: serving, idle,
# starting (loading, switching or not read yet), stopped (Darkbloom off), or attention (not earning,
# offline, can't be reached, identity changed, duplicate device). Attention sorts first.
GROUPS = ('serving', 'idle', 'starting', 'stopped', 'attention')
GROUP_ORDER = {'attention': 0, 'stopped': 1, 'starting': 2, 'idle': 3, 'serving': 4}
SORTS = ('attention', 'name', 'state', 'now', 'pay', 'chip')
# lib/glossary.ts PROBLEM_STATES: the states the home banner names.
PROBLEM_STATES = ('Stopped', 'Offline', "Can't reach", 'Not earning')


def state_of(row):
    """lib/my-macs.ts macState for a fleet row (browser_view.mac_state, tested against it)."""
    return mac_state(row['status'], row['report'])


def paused_by(row, state):
    """Who holds this Mac's Darkbloom on purpose (PAUSES) while its state is Stopped, else None:
    such a Mac is paused, not one that needs a look."""
    return (row['report'] or {}).get('pause') if state == 'Stopped' else None


def group_of(status, state):
    if state in ('Serving', 'Idle'):
        return state.lower()
    if state in ('Loading', 'Switching') or status == 'connecting':
        return 'starting'
    if state == 'Stopped':
        return 'stopped'
    return 'attention'


def chip_class(report):
    """What the table's chip filter and column say: "M1 Max · 64 GB"."""
    chip = (report or {}).get('chip') or 'Apple Silicon'
    memory = (report or {}).get('memoryGB')
    return f'{chip} · {memory:g} GB' if memory else chip


def chip_counts(rows):
    counts = {}
    for row in rows:
        if row['report']:
            name = chip_class(row['report'])
            counts[name] = counts.get(name, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:CHIP_CLASSES]
    return [{'label': name, 'count': count} for name, count in ranked]


def lean_row(row, state):
    """The table's row: one Mac without the hardware, coverage and per-model detail the cards
    carry (about 400 bytes)."""
    r = row['report'] or {}
    return {
        'installation': row['installation'],
        'name': row['name'],
        'local': row['local'],
        'url': row['url'],
        'status': row['status'],
        'state': state,
        'group': group_of(row['status'], state),
        'reason': r.get('reason'),
        'pause': r.get('pause'),
        'class': chip_class(row['report']),
        'models': list(r.get('models') or [])[:2],
        'modelCount': r.get('modelCount', len(r.get('models') or [])),
        'ratePerHour': r.get('ratePerHour') if row['status'] == 'connected' else None,
        'rateWindowSeconds': r.get('rateWindowSeconds'),
        'knownInferenceUsd': r.get('knownInferenceUsd'),
        'included': row['included'],
        'at': r.get('at'),
        'optimizer': r.get('optimizer'),
        'strategy': r.get('strategy'),
    }


def sort_rows(rows, sort, direction):
    """Stable by name first, so equal rows keep a steady order. Pace and pay sort largest first
    and put a Mac with no reading last, either way."""
    desc = direction == 'desc' if direction else sort in ('now', 'pay')
    rows = sorted(rows, key=lambda r: (r['name'].lower(), r['installation']))
    if sort in ('now', 'pay'):
        key = 'ratePerHour' if sort == 'now' else 'knownInferenceUsd'
        known = [r for r in rows if r[key] is not None]
        return sorted(known, key=lambda r: r[key], reverse=desc) + [
            r for r in rows if r[key] is None
        ]
    if sort == 'name':
        return rows[::-1] if desc else rows
    keys = {
        'attention': lambda r: GROUP_ORDER[r['group']],
        'state': lambda r: r['state'] or '',
        'chip': lambda r: r['class'].lower(),
    }
    return sorted(rows, key=keys[sort], reverse=desc)


class Machines:
    def __init__(self, collector, fetcher=fetch_summary, clock=time.time):
        self.c, self.h, self.fetcher, self.clock = collector, collector.history, fetcher, clock
        self.lock = threading.RLock()
        self.operations = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix='bloom-macs')
        self.cache, self.pending = {}, {}
        # Hours clients asked for -> when; the loop reads for these. `running` is true while
        # the loop thread is (Collector.start); without it a snapshot starts its own reads.
        self.asked = {}
        self.wake = threading.Event()
        self.running = self.closed = False
        saved = self.h.cache('bloom-machines-v1') or {}
        self.name, self.peers = 'This Mac', []
        try:
            self.name = label(saved.get('name', 'This Mac'))
            for p in saved.get('peers', [])[: LIMIT - 1]:
                item = {
                    'name': label(p['name']),
                    'url': origin(p['url']),
                    'installation': p['installation'],
                }
                if (
                    not ID.fullmatch(item['installation'])
                    or item['installation'] == self.c.installation
                    or any(
                        x['installation'] == item['installation'] or x['url'] == item['url']
                        for x in self.peers
                    )
                ):
                    continue
                self.peers.append(item)
        except (ValueError, TypeError, KeyError, AttributeError):
            self.peers = []

    def persist(self):
        self.h.cache('bloom-machines-v1', {'name': self.name, 'peers': self.peers})

    def action(self, data):
        if type(data) is not dict:
            raise ValueError('Invalid Mac request.')
        # One pairing operation at a time; never hold the summary lock over I/O.
        if not self.operations.acquire(blocking=False):
            raise ValueError('A Mac connection is already being checked. Try again shortly.')
        try:
            action = data.get('action')
            if action == 'rename' and set(data) == {'action', 'name'}:
                with self.lock:
                    self.name = label(data['name'])
                    self.persist()
                with self.c.lock:
                    if self.c.snapshot is not None:
                        self.c.snapshot['deviceName'] = self.name
            elif action == 'remove' and set(data) == {'action', 'installation'}:
                with self.lock:
                    self.peers = [
                        p for p in self.peers if p['installation'] != data['installation']
                    ]
                    # Only that Mac's readings go: the rest of a big list is not read again.
                    self.cache = {
                        k: v for k, v in self.cache.items() if k[0] != data['installation']
                    }
                    self.persist()
            elif action == 'add' and set(data) == {'action', 'name', 'url'}:
                name, address = label(data['name']), origin(data['url'])
                with self.lock:
                    if len(self.peers) >= LIMIT - 1:
                        raise ValueError(f'My Macs shows up to {LIMIT} Macs including this one.')
                    if any(p['url'] == address for p in self.peers):
                        raise ValueError('This address is already connected.')
                try:
                    report = validate_summary(self.fetcher(address, 24), 24)
                except Exception:
                    raise ValueError(
                        'Could not verify this Mac. Keep it awake, enable Phone access in its BloomGauge beta, and connect both Macs to the same Tailscale owner account.'
                    ) from None
                with self.lock:
                    if report['installation'] == self.c.installation or any(
                        p['installation'] == report['installation'] for p in self.peers
                    ):
                        raise ValueError('This Mac is already in your dashboard.')
                    self.peers.append(
                        {'name': name, 'url': address, 'installation': report['installation']}
                    )
                    self.persist()
            else:
                raise ValueError('Unknown Mac connection action.')
            return {'saved': True}
        finally:
            self.operations.release()

    def _read(self, peer, hours):
        """(report, error, when it finished): the time a reading is as old as, not the time
        a later page request took it in."""
        try:
            report = validate_summary(self.fetcher(peer['url'], hours), hours)
            if report['installation'] != peer['installation']:
                return None, 'identity-changed', self.clock()
            return report, None, self.clock()
        except Exception:
            return None, 'unreachable', self.clock()

    # -- the reading loop ------------------------------------------------------------------

    def touch(self, hours, now):
        """A client asked for these hours: the loop reads for them for the next INTEREST seconds."""
        with self.lock:
            fresh = now - self.asked.get(hours, -INTEREST * 2) <= INTEREST
            self.asked[hours] = now
        if not fresh:
            self.wake.set()

    def harvest(self, now):
        """Take in the reads that finished. Call with self.lock held."""
        for key, future in list(self.pending.items()):
            if not future.done():
                continue
            report, error, finished = future.result()
            old = self.cache.get(key, {})
            self.cache[key] = {
                'checked': min(finished, now),
                'error': error,
                'report': report if not error else old.get('report'),
                # Only a Mac that did not answer backs off: one that answered, even as a
                # different installation, is awake.
                'fails': old.get('fails', 0) + 1 if error == 'unreachable' else 0,
            }
            del self.pending[key]

    def schedule(self, now, hours):
        """Start the reads that are due for these hours, oldest answer first (a Mac never read is
        oldest), so a long list's tail is never starved by the Macs above it coming due again.
        Call with self.lock held."""
        every = interval(len(self.peers))
        due = []
        for peer in self.peers:
            key = (peer['installation'], peer['url'], hours)
            if key in self.pending:
                continue
            cached = self.cache.get(key)
            if cached is None:
                due.append((0, key, peer))
                continue
            wait = max(every, backoff(cached.get('fails', 0)))
            if self.running:  # the page's own turns already spread reads without the loop
                wait += jitter(peer, every)
            if now - cached['checked'] >= wait:
                due.append((cached['checked'], key, peer))
        due.sort(key=lambda d: d[0])
        for _, key, peer in due:
            if len(self.pending) >= MAX_READS:
                break
            self.pending[key] = self.pool.submit(self._read, dict(peer), hours)

    def tick(self, now=None):
        now = self.clock() if now is None else now
        with self.lock:
            self.harvest(now)
            for hours, asked in list(self.asked.items()):
                if now - asked > INTEREST:
                    del self.asked[hours]
                else:
                    self.schedule(now, hours)

    def loop(self, stop):
        """The reading loop (Collector.start): once a second while a client is looking, else
        asleep until one asks. The page, the phone and the browser view only collect what it
        has read."""
        self.running = True
        try:
            while not stop.is_set() and not self.closed:
                try:
                    self.tick()
                except Exception:
                    log.exception('Mac reading failed')
                with self.lock:
                    busy = bool(self.asked or self.pending)
                self.wake.wait(1 if busy else 30)
                self.wake.clear()
        finally:
            self.running = False

    # -- one reading of the fleet ----------------------------------------------------------

    def collect(self, hours, remote=False):
        """This Mac and every other Mac's latest reading with its status, once: what the page's
        full reply, the summary and the rows are all made from."""
        if type(hours) is not int or hours not in HOURS:
            raise ValueError('Choose 1 hour, 24 hours or 7 days.')
        now = self.clock()
        self.touch(hours, now)
        local = local_summary(self.c, hours, now)
        rows = [
            {
                'installation': local['installation'],
                'name': self.name,
                'local': True,
                'url': None,
                'status': 'connected',
                'report': local,
            }
        ]
        with self.lock:
            self.harvest(now)
            if not self.running:  # no loop (a test, or before Collector.start): read here
                self.schedule(now, hours)
            for peer in self.peers:
                cached = self.cache.get((peer['installation'], peer['url'], hours), {})
                report = cached.get('report')
                # A report is never changed once read, so rows share it.
                rows.append(
                    {
                        **peer,
                        'local': False,
                        'status': cached.get('error') or ('connected' if report else 'connecting'),
                        'report': report,
                    }
                )
            fresh = fresh_for(len(self.peers))
        seen = set()
        total, included = 0, 0
        for row in rows:
            r = row['report']
            row['included'] = False
            if not r:
                continue
            device = r.get('deviceKey')
            if device and device in seen:
                row['status'] = 'duplicate-device'
                continue
            if device:
                seen.add(device)
            if row['status'] == 'connected' and (
                r['at'] is None or not -10 <= now - r['at'] <= fresh
            ):
                row['status'] = 'stale'
            if (
                row['status'] == 'connected'
                and r['knownInferenceUsd'] is not None
                and r['earningsFresh']
                and abs(r['to'] - local['to']) <= fresh
            ):
                total += r['knownInferenceUsd']
                included += 1
                row['included'] = True
        return {
            'now': now,
            'hours': hours,
            'remote': remote,
            'rows': rows,
            'total': total,
            'included': included,
        }

    def totals(self, ctx):
        """The fleet's combined numbers, the same at any size."""
        rows = ctx['rows']
        # Combined live pace from connected, fresh Macs only.
        live_rows = [
            r
            for r in rows
            if r['status'] == 'connected' and r['report'] and r['report']['ratePerHour'] is not None
        ]
        return {
            'at': ctx['now'],
            'hours': ctx['hours'],
            'canManage': not ctx['remote'],
            'limit': LIMIT,
            'ratePerHour': sum(r['report']['ratePerHour'] for r in live_rows)
            if live_rows
            else None,
            'rateMacs': len(live_rows),
            # The windows those paces cover (seconds): 1800, or 300 from a Mac on an older
            # BloomGauge; [] when none reports a pace.
            'rateWindows': sorted(
                {r['report'].get('rateWindowSeconds', int(OLD_PACE_WINDOW)) for r in live_rows}
            ),
            'knownInferenceUsd': ctx['total'] if ctx['included'] else None,
            'included': ctx['included'],
            'complete': ctx['included'] == len(rows)
            and all(r['report']['coveredSeconds'] >= r['report']['coverageSeconds'] for r in rows),
            'managedRemoteAvailable': False,
        }

    def rollup(self, ctx):
        """Per-model rollup from connected and stale Macs, without the demand reading:
        {model: {'model', 'macs': [installation], 'ratePerHour', 'demand': None}}."""
        models = {}
        for row in ctx['rows']:
            r = row['report']
            if not r or row['status'] not in ('connected', 'stale'):
                continue
            rates = split(r)
            names = list(r['models'] or [])
            names += [m for m in rates or {} if m not in names]
            for m in names:
                item = models.setdefault(
                    m, {'model': m, 'macs': [], 'ratePerHour': None, 'demand': None}
                )
                item['macs'].append(row['installation'])
                if row['status'] == 'connected' and rates is not None:
                    item['ratePerHour'] = (item['ratePerHour'] or 0) + rates.get(m, 0)
        return models

    def names(self, rows, models):
        """Catalog names for the models above (rollup and rows), so the page paints them from
        the catalog on the first response."""
        listed = set(models)
        for row in rows:
            listed.update((row['report'] or {}).get('models') or [])
        return catalog_names(self.c, listed)

    def snapshot(self, hours=24, remote=False):
        """The full reply: every Mac's whole row. What a fleet of up to CARDS Macs draws cards
        from, and what an older page reads."""
        ctx = self.collect(hours, remote)
        models = self.rollup(ctx)
        for item in models.values():
            item['demand'] = self.demand(item['model'], ctx['now'])
        return {
            **self.totals(ctx),
            'machines': ctx['rows'],
            'models': sorted(models.values(), key=lambda m: (-len(m['macs']), m['model'])),
            'names': self.names(ctx['rows'], models),
        }

    def summary(self, hours=24, remote=False):
        """The light reply (GET /api/machines?view=summary): the combined numbers, the models
        rollup and the Macs counted by state, at any size. A fleet of up to CARDS Macs also
        carries every row, as snapshot() does, so the page draws its cards from this one reply;
        a bigger one carries none (`table`): the page asks for a page of rows."""
        ctx = self.collect(hours, remote)
        rows = ctx['rows']
        models = self.rollup(ctx)
        order = sorted(models.values(), key=lambda m: (-len(m['macs']), m['model']))
        table = len(rows) > CARDS
        listed = order[:TABLE_MODELS] if table else order
        for item in listed:
            item['demand'] = self.demand(item['model'], ctx['now'])
            item['count'] = len(item['macs'])
            if table:
                item['macs'] = []
        states = [(row, state_of(row)) for row in rows]
        counts = {g: 0 for g in GROUPS}
        for row, state in states:
            counts[group_of(row['status'], state)] += 1
        problems = sorted(
            (
                (row, state)
                for row, state in states
                if state in PROBLEM_STATES and not paused_by(row, state)
            ),
            key=lambda rs: (rs[0]['name'].lower(), rs[0]['installation']),
        )
        paused = sorted(
            ((row, paused_by(row, state)) for row, state in states if paused_by(row, state)),
            key=lambda rb: (rb[0]['name'].lower(), rb[0]['installation']),
        )
        shown = {m['model'] for m in listed}
        return {
            **self.totals(ctx),
            'view': 'summary',
            'table': table,
            'total': len(rows),
            'localName': self.name,
            'counts': counts,
            # Macs in a state the banner names, the first few by name, and how many there are.
            'problems': len(problems),
            'counted': sum(1 for _, state in states if state is not None),
            'attention': [
                {'installation': row['installation'], 'name': row['name'], 'state': state}
                for row, state in problems[:ATTENTION_NAMES]
            ],
            # Macs held on purpose (PAUSES), which the banner says apart from the ones above.
            'paused': len(paused),
            'pausedMacs': [
                {'installation': row['installation'], 'name': row['name'], 'by': by}
                for row, by in paused[:ATTENTION_NAMES]
            ],
            'machines': [] if table else rows,
            'models': listed,
            'modelCount': len(models),
            'chips': chip_counts(rows) if table else [],
            'names': self.names([] if table else rows, shown),
        }

    def rows(
        self,
        hours=24,
        remote=False,
        offset=0,
        limit=PAGE,
        sort='attention',
        direction=None,
        state=None,
        q=None,
        chip=None,
        model=None,
    ):
        """One page of lean rows (GET /api/machines/rows), after the filters and the sort."""
        if (
            type(offset) is not int
            or not 0 <= offset <= LIMIT
            or type(limit) is not int
            or not 1 <= limit <= MAX_PAGE
            or sort not in SORTS
            or direction not in (None, 'asc', 'desc')
            or state not in (None, *GROUPS)
            or not all(
                v is None or (isinstance(v, str) and len(v) <= 160) for v in (q, chip, model)
            )
        ):
            raise ValueError('Invalid rows request.')
        ctx = self.collect(hours, remote)
        lean = [lean_row(row, state_of(row)) for row in ctx['rows']]
        total = len(lean)
        needle = (q or '').strip().lower()
        lean = [
            r
            for r in lean
            if (state is None or r['group'] == state)
            and (chip is None or r['class'] == chip)
            and (model is None or model in r['models'])
            and (
                not needle
                or needle in r['name'].lower()
                or needle in r['class'].lower()
                or any(needle in m.lower() for m in r['models'])
            )
        ]
        lean = sort_rows(lean, sort, direction)
        page = lean[offset : offset + limit]
        return {
            'at': ctx['now'],
            'hours': hours,
            'canManage': not remote,
            'total': total,
            'matched': len(lean),
            'offset': offset,
            'limit': limit,
            'sort': sort,
            'rows': page,
            'names': catalog_names(self.c, {m for r in page for m in r['models']}),
        }

    def demand(self, model, now):
        """Network demand for a model versus its usual week, read on this dashboard Mac."""
        try:
            d = self.c.pulse_demand.snapshot([model], now)
        except Exception:
            return None
        if not d:
            return None
        return {k: d[k] for k in ('load', 'warm', 'pressure', 'typicalPressure', 'ratio')}

    def close(self):
        self.closed = True
        self.wake.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
