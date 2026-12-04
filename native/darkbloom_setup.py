"""BloomGauge sets up Darkbloom for the user, with no Terminal (SPEC-DARKBLOOM-SETUP.md).

Andrew, Sep 30: BloomGauge sets Darkbloom up (08:51), through a native, verified install
(Option B, 08:55; darkbloom_install.py); Keep my model loaded is on for new installs (08:56);
count everything the user spends, not only clicks: one consent, everything else defaulted,
the download runs while the user signs in, serving starts by itself.

What it does, only after the user's one "Agree and set up" (POST /api/darkbloom-setup):
1. The verified install (darkbloom_install.install), unless Darkbloom is already there.
2. At the same time: `darkbloom login` (Darkbloom's own device-code flow; BloomGauge shows the
   code and never sees a password or the token) and `darkbloom models download <id>`.
3. Keep my model loaded (guardian_idle's own on-path) before the first start, when ticked.
4. `darkbloom start --model <id>`; then the Manager goes on once Darkbloom approves the Mac.

Nothing runs by itself: reading the state (GET) only reads files, runs read-only checks
(codesign, `models list`, sw_vers) and fetches Darkbloom's public release and catalog JSON.
A setup the user agreed to resumes after a quit or restart (§8), within a week, unless a step
failed (then only Try again resumes it).

A Mac that already has Darkbloom (§10): every step already done is skipped. Setup never
reinstalls, updates, logs out, signs in again or restarts a running provider. An installed
Darkbloom that isn't signed as pinned (a dev build) is left alone, and nothing runs through it.

Signing in again (Andrew, Oct 1: no Terminal for users), only when the user presses "Sign in to
Darkbloom" on a Mac whose login is missing or expired (POST /api/darkbloom-setup/signin, Mac
only): the same sign-in step. An expired login is checked once more and, only if Darkbloom still
refuses it, signed out first (`darkbloom logout`: `login` won't sign in over it). Darkbloom reads
its login when it starts, so then it restarts if it runs, or starts if this Mac is set up to
serve and the user didn't stop it: `darkbloom restart` when enrolled in Autopilot, else
`darkbloom start --model` with its own selection. Never --force, never an autopilot flag.

Removing Darkbloom (§9, its own route and confirmation): stop, logout, `launchctl bootout` of
both agents, then the two plists and ~/.darkbloom (and, as a separate choice, the downloaded
models) go to the Trash. Nothing is deleted.

The routes are Mac-only and follow the collector's rules: every POST needs the window's
session cookie and its own X-Bloom-Action header; the phone listener gets 404.
"""

import contextlib
import copy
import functools
import hashlib
import json
import logging
import math
import os
import pathlib
import platform
import plistlib
import pwd
import re
import shutil
import signal
import statistics
import subprocess
import threading
import time
import uuid
from urllib.parse import urlsplit

import autopilot
import bloom_events
import control_log
import bloom_log  # noqa: F401  (quiet until the app configures logging)
import darkbloom_install as installer
import shared_priors
from provider_reporting import state_fresh
from serving_trust import daemon_authorized

log = logging.getLogger('bloom.darkbloom_setup')

CACHE_KEY = 'darkbloom-setup-v1'
STATE_PATH = '/api/darkbloom-setup'
CONSENT_PATH = '/api/darkbloom-setup/consent'
REMOVE_PATH = '/api/darkbloom-setup/remove'
SETUP_ACTION = 'darkbloom-setup'
REMOVE_ACTION = 'darkbloom-remove'
# "Sign in to Darkbloom" on an existing install whose login went missing or expired (Andrew,
# Oct 1: "Avoid requiring users to use terminal commands themselves if possible").
SIGNIN_PATH = '/api/darkbloom-setup/signin'
SIGNIN_ACTION = 'darkbloom-signin'
# One more model from the Manager's model list (Andrew, Nov 5: "Should not need to go to terminal
# for this"): setup's own download step, its progress in its own record (fetch_view).
DOWNLOAD_PATH = '/api/darkbloom-setup/download'
DOWNLOAD_ACTION = 'darkbloom-download'
# The collector's earnings errors (collector.earnings_loop): no login file, or Darkbloom's API
# answered 401/403 to it.
LOGIN_PROBLEMS = (('No Darkbloom login found', 'missing'), ('Login expired', 'expired'))
SIGNIN_STEPS = ('check', 'signout', 'signin', 'signed-in', 'wait', 'restart', 'start')
# Before a restart or start: how long to wait for a BloomGauge command, a Guardian repair or a
# Darkbloom Autopilot change to finish first.
SIGNIN_WAIT_SECONDS = 600

# Requirements (§1). Memory: Darkbloom's new-provider minimum. macOS: App Attest (Andrew, 08:51:
# update first, no MDM path).
MIN_MEMORY_GB = 48
MIN_MACOS = 27
OS_RESERVE_GB = 4  # Darkbloom's fit rule: model size <= RAM - 4 GB
DISK_MARGIN_GB = 5
GIB = 1024**3
TERMS_URL = 'https://darkbloom.dev/terms.html'
SOFTWARE_UPDATE_URL = 'x-apple.systempreferences:com.apple.Software-Update-Settings.extension'
# A Mac below 48 GB: Darkbloom's own page for it (BK Onboarding, Sep 30).
EARN_URL = 'https://console.darkbloom.dev/earn'
EARN_LABEL = 'Open the earnings calculator'
LABEL = 'io.darkbloom.provider'
WATCHDOG = 'io.darkbloom.watchdog'
STARTED = 'Provider started as background service.'
LOGIN_OK = ('Account linked successfully', 'Already logged in')
M5 = re.compile(r'Apple M5(?: Pro| Max| Ultra)?')
KNOWN_CAPS = {'apple_m5', 'mlx_nax'}
MODEL_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}(?:/[A-Za-z0-9][A-Za-z0-9._-]{0,127})?')
STATUSES = ('active', 'beta')
MODEL_FOLDER = re.compile(r'models--[A-Za-z0-9][A-Za-z0-9._-]*')  # one Hugging Face cache folder
CHOICES = ('openAtLogin', 'manager', 'keepLoaded', 'notifications')
# The default pick (pick_order). Each fitting model's TYPICAL DAY: its shared-priors curve read
# at its own demand per warm Mac, minute by minute, as if this Mac joined ((active + queued) /
# (warm + 1), the public capacity series in opt_network), averaged per local day with >= 1 h of
# data, median day over the last 14 days. Never a fixed pressure: read at one shared pressure
# (0.5), a burst-built curve looked best (qwen3.5-35b-a3b, $0.142/h; 94% of its curve is the
# Sep 9-10 burst and its demand reaches 0.5 only 4% of the time), while on a typical day gemma
# made ~$0.10/warm h and that Qwen ~$0.008 (fact-check, Sep 30; Andrew was right).
PRESSURE_FLOOR = 0.01
SATURATION = 2.0
TYPICAL_DAYS = 14
TYPICAL_MIN_MINUTES = 60  # a day counts with >= 1 h of the series (manager.HOME_DAY_SECONDS)
TYPICAL_MIN_DAYS = 3  # a challenger needs >= 3 such days to beat the leader (home_rates' rule)
# With no usable evidence: gemma if it fits (what this Mac class earns on most days), else the
# smallest fitting active model.
FALLBACK_MODEL = 'gemma-4-26b-qat-4bit'

# Time estimates (seconds) for the UI's "about N minutes"; measured values replace them.
ESTIMATES = {'install': 120, 'signin': 60, 'start': 90, 'approval': 300}
DEFAULT_RATE = 12.5e6  # bytes/s (100 Mbit/s) until this Mac's own download speed is measured
ATTENDED_SECONDS = 120  # the user's own part: agree, then sign in and approve in the browser

# Timeouts and cadence.
CODE_MINUTES = 15  # Darkbloom's device codes (coordinator DeviceCodeExpiry)
LOGIN_SECONDS = (CODE_MINUTES + 1) * 60
# No new bytes, no new output and no growth anywhere in the model cache for this long: stop (a
# retry resumes). Darkbloom prints a line per finished shard, and a shard can be several GB.
DOWNLOAD_STALL_SECONDS = 45 * 60
CACHE_CHECK_SECONDS = 60  # the whole cache is measured this often (in case the folder differs)
START_SECONDS = 180
# Enrolled in Darkbloom Autopilot: `darkbloom restart` (its drain, its wait for a freshly
# authorized session, a margin), or without a launch agent a plain `darkbloom start`, which
# hashes every enrolled model first (minutes; StartCommand+Autopilot.swift).
RESTART_SECONDS = 600 + 180 + 60
ENROLLED_START_SECONDS = 1800
STOP_SECONDS = 660  # `darkbloom stop` drains first (600 s deadline)
CLI_SECONDS = 30
LAUNCHCTL_SECONDS = 15
TRASH_SECONDS = 60
SIGNATURE_SECONDS = 3600  # an unchanged app is checked again after this long
MODELS_SECONDS = 30
PREFETCH_SECONDS = 600
PREFETCH_RETRY_SECONDS = 30  # after a failed fetch
RESUME_SECONDS = 7 * 86400
HANDOFF_SECONDS = 3 * 3600  # how long the Manager waits for Darkbloom's approval
POLL_SECONDS = 2.0
REQUESTS_KEPT = 16
STATE_BYTES = 4 * 1024 * 1024

STEP_IDS = ('install', 'signin', 'download', 'keepLoaded', 'start', 'approval', 'manager')
# BloomGauge's own steps for setup counts' setup_finished: installed and verified, signed in,
# the model downloaded, started. What follows (approval, the Manager) waits for Darkbloom.
OWN_STEPS = ('install', 'signin', 'download', 'start')
STEP_STATUSES = ('todo', 'active', 'done', 'skipped', 'failed', 'waiting')
TRASH_JXA = (
    'function run(argv) {'
    " ObjC.import('Foundation');"
    " if (argv.length !== 1 || argv[0].length < 2 || argv[0][0] !== '/') {"
    " throw new Error('refused'); }"
    ' var url = $.NSURL.fileURLWithPath(argv[0]);'
    ' var ok = $.NSFileManager.defaultManager.trashItemAtURLResultingItemURLError(url, null, null);'
    " if (!ok) { throw new Error('not moved'); }"
    " return 'moved'; }"
)


class Stopped(Exception):
    """The user stopped setup, or BloomGauge is closing."""


class Busy(ValueError):
    """Refused only because something else is changing Darkbloom now (manager.Busy's code: the
    page says what to wait for and doesn't report it as a problem)."""

    code = 'busy'


def login_problem(error):
    """The collector's earnings error as 'missing' (no login file) or 'expired' (Darkbloom
    refused the login), else None."""
    if not isinstance(error, str):
        return None
    return next((problem for prefix, problem in LOGIN_PROBLEMS if error.startswith(prefix)), None)


def start_enrolled(st):
    """Enrolled in Darkbloom Autopilot for a start (setup's start_command, the sign-in's
    restart): autopilot.blocks_models, or, with no daemon-state and no known version,
    provider.toml's consent."""
    st = st if isinstance(st, dict) else {}
    version = autopilot.version_tuple(st.get('version') or '')
    return bool(autopilot.blocks_models(st) or (version is None and st.get('configConsent')))


def logged_step(name):
    """Write setup.step (bloom_events) when the decorated step ends: ok when it returns, busy or
    failed when it raises, and how long it took. Log-only: the step runs exactly as before."""

    def wrap(step):
        @functools.wraps(step)
        def run(*args, **kwargs):
            started, result = time.monotonic(), 'failed'
            try:
                out = step(*args, **kwargs)
                result = 'ok'
                return out
            except Busy:
                result = 'busy'
                raise
            finally:
                bloom_events.emit(
                    'setup.step', step=name, result=result, seconds=time.monotonic() - started
                )

        return run

    return wrap


class StepFailed(Exception):
    def __init__(self, step, code, detail, fallback=False):
        super().__init__(detail)
        self.step, self.code, self.detail, self.fallback = step, code, detail, fallback


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def installed_detail(version=None):
    """Step 1's line once BloomGauge installed Darkbloom itself (BK Onboarding, Sep 30: never
    "already installed" for its own install; that stays for a Darkbloom that was there before)."""
    if isinstance(version, str) and installer.VERSION.fullmatch(version):
        return 'Installed and verified: Darkbloom %s, signed by Eigen Labs.' % version
    return 'Installed and verified: Darkbloom, signed by Eigen Labs.'


def child_env():
    return installer.child_env()


# ---- pure rules ---------------------------------------------------------------------------


def macos_major(text):
    found = re.match(r'\s*(\d+)(?:\.\d+)*\s*$', text or '')
    return int(found.group(1)) if found else None


def requirements(facts, need_gb=None):
    """The §1 checks. `facts`: {'arch', 'memoryBytes', 'macOS', 'freeDiskBytes'}. `need_gb`: the
    download ahead (GB), or None when nothing needs downloading. 'blocker' is the first one
    that fails ('intel', 'memory', 'macos', 'disk') or None."""
    memory = facts.get('memoryBytes')
    memory_gb = memory / GIB if finite(memory) and memory > 0 else None
    major = macos_major(facts.get('macOS'))
    free = facts.get('freeDiskBytes')
    free_gb = free / 1e9 if finite(free) and free >= 0 else None
    disk_need = need_gb + DISK_MARGIN_GB if finite(need_gb) else None
    checks = {
        'appleSilicon': {'ok': facts.get('arch') == 'arm64'},
        'memory': {
            'ok': memory_gb is not None and memory_gb >= MIN_MEMORY_GB - 0.01,
            'gb': round(memory_gb, 1) if memory_gb is not None else None,
            'needGB': MIN_MEMORY_GB,
            'moreUrl': EARN_URL,
            'moreLabel': EARN_LABEL,
        },
        'macOS': {
            'ok': major is not None and major >= MIN_MACOS,
            'version': facts.get('macOS'),
            'needMajor': MIN_MACOS,
            'updateUrl': SOFTWARE_UPDATE_URL,
        },
        'disk': {
            'ok': disk_need is None or (free_gb is not None and free_gb >= disk_need),
            'freeGB': round(free_gb, 1) if free_gb is not None else None,
            'needGB': round(disk_need, 1) if disk_need is not None else None,
        },
    }
    blocker = None
    for key, name in (
        ('appleSilicon', 'intel'),
        ('memory', 'memory'),
        ('macOS', 'macos'),
        ('disk', 'disk'),
    ):
        if not checks[key]['ok']:
            blocker = name
            break
    checks['blocker'] = blocker
    return checks


def model_id_ok(value):
    return (
        isinstance(value, str)
        and MODEL_ID.fullmatch(value) is not None
        and '..' not in value
        and not value.startswith('-')
    )


def fits(row, memory_gb, chip, downloaded=False):
    """Darkbloom's own picker rule (§2; NOTES.md): None when the model fits this Mac, else why
    not. Every model: status active or beta, size <= RAM - 4 GB (Darkbloom serves nothing
    bigger), capabilities this chip has. A model not downloaded yet also needs min_ram_gb <=
    RAM (Darkbloom hides it otherwise; one already on disk is still offered).
    The rule stays Darkbloom's own. Note: qwen3.5-35b-a3b (20.9 GB) fits it on a 48 GB Mac but
    failed BloomGauge's memory pre-warm there (Sep 24, Sep 27); the typical-day pick doesn't
    choose it today anyway."""
    if not isinstance(row, dict) or not model_id_ok(row.get('id')):
        return 'invalid'
    if row.get('status') not in STATUSES or row.get('active') is False:
        return 'status'
    size = row.get('size_gb')
    need = row.get('min_ram_gb')
    if not finite(size) or size <= 0 or not finite(memory_gb) or size > memory_gb - OS_RESERVE_GB:
        return 'size'
    if not downloaded and (not finite(need) or need > memory_gb):
        return 'memory'
    caps = row.get('required_provider_capabilities')
    if caps is None:
        caps = []
    if not isinstance(caps, list) or any(not isinstance(c, str) or not c for c in caps):
        return 'capabilities'
    if caps and (not set(caps) <= KNOWN_CAPS or not M5.fullmatch(chip or '')):
        return 'capabilities'
    return None


def fits_here(row, memory_gb, chip, downloaded=False, serving=False):
    """fits(), plus 'load' when Darkbloom offers the model but this Mac never has room to load
    it (model_fit). What BloomGauge offers: setup's pick, Macs like yours, download advice.
    `serving`: this Mac serves the model now or has earned with it, its own proof that it
    loads, so never 'load' then (Darkbloom's own reasons still apply)."""
    why = fits(row, memory_gb, chip, downloaded)
    if why is None and not serving:
        from model_fit import row_never_loads

        if row_never_loads(row, memory_gb):
            return 'load'
    return why


def estimate(curve, pressure):
    """shared_priors' $/warm-hour at `pressure` (demand per warm Mac), or None."""
    if not isinstance(curve, dict) or not finite(curve.get('level')):
        return None
    shape = (min(max(0.0, pressure), SATURATION) + PRESSURE_FLOOR) ** curve['exponent']
    return curve['level'] * shape


def ranking_curves(curves):
    """The starting curves the default pick may rank by: this Mac's own class's (sameHardware)
    and never one that rarely pays (paysRarely). Strategy Lab, Oct 3: an all-hardware curve is
    fitted mostly on Max and Ultra Macs and would make a smaller Mac's pay look several times
    higher than it is, so a Mac whose class has no curve for a model doesn't rank by one."""
    return {
        m: c
        for m, c in (curves or {}).items()
        if isinstance(c, dict) and c.get('sameHardware') is True and not c.get('paysRarely')
    }


def typical_days(samples, curves, now, local_day=None):
    """{model: {'usdPerHour', 'days'}}: each model's typical day (see TYPICAL_DAYS above).
    `samples`: (at, model, active, queued, warm) rows of the public capacity series; `curves`:
    shared_priors.load(). Models without a curve or a day of data are left out."""
    from manager import local_day as calendar_day

    local_day = local_day or calendar_day
    minutes = {}
    for at, model, active, queued, warm in samples:
        if model not in curves or not finite(at) or not 0 <= now - at <= TYPICAL_DAYS * 86400:
            continue
        if not finite(active) or not finite(warm) or warm < 0:
            continue
        load = active + (queued if finite(queued) else 0)
        entry = minutes.setdefault((model, int(at // 60) * 60), [0.0, 0.0, 0])
        entry[0] += load
        entry[1] += warm
        entry[2] += 1
    days, span = {}, None
    for (model, minute), (load, warm, n) in sorted(minutes.items(), key=lambda kv: kv[0][1]):
        span = local_day(minute, span)
        value = estimate(curves[model], (load / n) / (warm / n + 1))
        if value is not None:
            days.setdefault(model, {}).setdefault(span[0], []).append(value)
    out = {}
    for model, by_day in days.items():
        means = [sum(v) / len(v) for v in by_day.values() if len(v) >= TYPICAL_MIN_MINUTES]
        if means:
            out[model] = {'usdPerHour': statistics.median(means), 'days': len(means)}
    return out


def typical_figures(h, hardware, now):
    """typical_days for this Mac's class: its own starting curves only (ranking_curves over
    shared_priors.class_curves(hardware); an unknown class ranks by none), read on the public
    capacity series this app keeps (opt_network in `h`, history.sqlite3). The default pick's and
    the Manager's last-resort home's one ranking (manager.fitting_pick)."""
    curves = ranking_curves(shared_priors.class_curves(hardware))
    samples = []
    if curves and h is not None:
        with h.lock:
            for model in curves:
                samples.extend(
                    (at, model, active, queued, warm)
                    for at, active, queued, warm in h.db.execute(
                        'SELECT at,active,queued,warm FROM opt_network WHERE model=? '
                        'AND at>=? AND at<=?',
                        (model, now - TYPICAL_DAYS * 86400, now),
                    )
                )
    return typical_days(samples, curves, now)


def cell_pick(table, allowed, now):
    """The model Macs like this one earn best with on their own (manager.network_home's gates:
    this exact chip and memory, dedicated boxes, >= MIN_PROVIDERS providers, >= 2 h of windows,
    fresh, the best 90% lower bound, no better neighbour), with a full day of evidence behind
    it (a first pick lasts: NETWORK_HOME_CHANGE_HOURS). None when thin, stale or unclear.
    `table`: NetworkEvidence.dedicated_table()."""
    import manager
    from network_evidence import MIN_PROVIDERS

    table = table if isinstance(table, dict) else {}
    models = table.get('models') if isinstance(table.get('models'), dict) else {}
    updated = table.get('updatedAt')
    if not finite(updated) or not -300 <= now - updated <= manager.NETWORK_HOME_FRESH_SECONDS:
        return None

    def usable(k, e):
        return k in allowed and '+' not in k and isinstance(e, dict) and finite(e.get('low'))

    rated = {
        k: e
        for k, e in models.items()
        if usable(k, e)
        and e.get('source') == 'cell'
        and e.get('dedicated_only') is True
        and (e.get('providers') or 0) >= MIN_PROVIDERS
        and (e.get('windows') or 0) >= manager.NETWORK_HOME_MIN_WINDOWS
        and (e.get('hours_seen') or 0) >= manager.NETWORK_HOME_CHANGE_HOURS
        and e['low'] > 0
        and finite(e.get('usd_per_h'))
    }
    if not rated:
        return None
    best = max(rated, key=lambda k: (rated[k]['low'], k))
    near = table.get('neighbours') if isinstance(table.get('neighbours'), dict) else {}
    if any(usable(k, n) and k not in rated and n['low'] > rated[best]['low'] for k, n in near.items()):
        return None
    return best


def pick_order(rows, figures=None, cell=None):
    """The default pick, decided only here: `rows` (the offered models) in order, the default
    first. Andrew, Sep 30: pay on a typical day, not a burst.
    1. A model already on this Mac wins (no download to wait for); the rules below pick among
       those first.
    2. Macs like this one (cell_pick), when their fresh evidence names an offered model.
    3. Else the incumbent (FALLBACK_MODEL if it fits, else the smallest fitting active model)
       leads; a model beats the leader only with a higher typical day (`figures`,
       typical_days) on >= TYPICAL_MIN_DAYS separate days.
    The rest follow by typical day, then Darkbloom's catalog order."""
    figures = figures or {}

    def value(r):
        return (figures.get(r['id']) or {}).get('usdPerHour')

    def leader(group):
        if not group:
            return None
        if cell is not None:
            named = next((r for r in group if r['id'] == cell), None)
            if named is not None:
                return named
        active = [r for r in group if r['status'] == 'active']
        best = next((r for r in group if r['id'] == FALLBACK_MODEL), None) or min(
            active or group, key=lambda r: (r['sizeGB'], r['order'])
        )
        for r in sorted(group, key=lambda r: r['order']):
            days = (figures.get(r['id']) or {}).get('days') or 0
            if r is best or days < TYPICAL_MIN_DAYS or value(r) is None:
                continue
            if value(best) is None or value(r) > value(best):
                best = r
        return best

    first = leader([r for r in rows if r['downloaded']]) or leader(rows)
    rest = sorted(
        (r for r in rows if r is not first),
        key=lambda r: (not r['downloaded'], value(r) is None, -(value(r) or 0), r['order']),
    )
    return ([first] if first else []) + rest


def offer(catalog, memory_gb, chip, figures=None, downloaded=(), cell=None, serving=()):
    """The models this Mac can serve, in pick_order (the first is the default, recommended).
    Each row: id, name, sizeGB, totalBytes, minRamGB, status, usdPerHour (its typical day, or
    None), evidenceDays, downloaded, recommended. `serving`: the models Darkbloom serves here
    now, never left out as ones this Mac has no room to load (fits_here)."""
    figures = figures or {}
    downloaded = set(downloaded or ())
    serving = set(serving or ())
    rows = []
    seen = set()
    for index, row in enumerate(catalog if isinstance(catalog, list) else []):
        on_disk = isinstance(row, dict) and row.get('id') in downloaded
        here = isinstance(row, dict) and isinstance(row.get('id'), str) and row['id'] in serving
        if fits_here(row, memory_gb, chip, on_disk, here) is not None or row['id'] in seen:
            continue
        seen.add(row['id'])
        total = row.get('total_size_bytes')
        typical = figures.get(row['id']) or {}
        pay = typical.get('usdPerHour')
        name = row.get('display_name')
        rows.append(
            {
                'id': row['id'],
                'name': name if isinstance(name, str) and 0 < len(name) <= 80 else row['id'],
                'sizeGB': round(row['size_gb'], 1),
                'totalBytes': int(total)
                if finite(total) and total > 0
                else int(row['size_gb'] * 1e9),
                'minRamGB': row['min_ram_gb'],
                'status': row['status'],
                'usdPerHour': round(pay, 3) if finite(pay) else None,
                'evidenceDays': typical.get('days') or 0,
                'downloaded': row['id'] in downloaded,
                'order': index,
            }
        )
    rows = pick_order(rows, figures, cell)
    for i, row in enumerate(rows):
        row['recommended'] = i == 0
        row.pop('order')
    return rows


def catalog_error(offered, catalog):
    """Why the consent has no model to offer, or None when it has one: the catalog wasn't read
    (no list), or it was read and nothing in it fits this Mac."""
    if offered:
        return None
    if not isinstance(catalog, list):
        return 'Darkbloom’s model list could not be read. Check the internet connection.'
    return 'No model in Darkbloom’s list fits this Mac.'


# "Already logged in (token: <20 chars>...)." (stderr): the fragment is never kept or logged.
TOKEN_FRAGMENT = re.compile(r'\(\s*token:[^)\n]*\)?')


def scrub(text):
    return TOKEN_FRAGMENT.sub('(token hidden)', str(text or ''))


def redact(line, home=None):
    """One line of Darkbloom's output made safe to show: no tokens, no long secrets, no home."""
    text = scrub(line).strip()
    text = re.sub(r'eigeninference-pt-[0-9A-Za-z]+', '[hidden]', text)
    text = re.sub(r'[A-Za-z0-9_\-+/=]{40,}', '[hidden]', text)
    if home:
        text = text.replace(str(home), '~')
    text = ''.join(c for c in text if c.isprintable())
    return text[:200]


def error_line(result, home=None):
    for stream in (getattr(result, 'stderr', ''), getattr(result, 'stdout', '')):
        lines = [l for l in str(stream or '').splitlines() if l.strip()]
        if lines:
            return redact(lines[-1], home)
    return ''


URL = re.compile(r'https://[^\s<>"\'`]+')
# `darkbloom login` (LoginCommand.swift, Darkbloom master 6af40ccb), stdout, each line
# followed by a blank line, indented 2 and 4 spaces, and flushed only at the first poll
# (so the address and code arrive about `interval` seconds late when piped):
#   "  To link this machine, open this URL in your browser:" / "    <verification_uri>"
#   "  Then enter this code:" / "    <user_code>"
#   "  Waiting for approval (expires in N minutes)..." then "." per poll, no newline
#   "  Account linked successfully!" and three more lines.
# stderr, exit 1: "Already logged in (token: ...). Run 'darkbloom logout' first to unlink."
# (counts as signed in), "Device code expired. Run 'darkbloom login' again.",
# "Authorization failed: ...", "Failed to reach coordinator: ...".
URL_LABEL = 'open this URL in your browser'
CODE_LABEL = 'Then enter this code'
USER_CODE = re.compile(r'[A-Za-z0-9-]{4,16}')
EXPIRES = re.compile(r'expires in (\d{1,3}) minutes?')
# Fallbacks, only when the labelled lines aren't there.
CODE = re.compile(r'\b([A-Z0-9]{4}-[A-Z0-9]{4})\b')
LABELED_CODE = re.compile(r'(?i)\bcode\b\W{0,6}([A-Z0-9]{4,12}(?:-[A-Z0-9]{4,12})?)\b')
EXPIRED = re.compile(r'Device code expired|(?i:\bcode expired\b|expired_token)')
DENIED = re.compile(r'Authorization failed|(?i:access[_ ]denied)')
UNREACHABLE = 'Failed to reach coordinator'


def darkbloom_url(value):
    """An https address on darkbloom.dev (the approve page): safe to open again."""
    value = value.rstrip('.,;:)]}>\'"')
    parts = urlsplit(value)
    host = (parts.hostname or '').lower()
    if (
        parts.scheme == 'https'
        and (host == 'darkbloom.dev' or host.endswith('.darkbloom.dev'))
        and '@' not in parts.netloc
        and len(value) <= 512
    ):
        return value
    return None


def after_label(lines, label):
    """The first non-empty line after the line with `label`, stripped, or None."""
    for i, line in enumerate(lines):
        if label in line:
            for following in lines[i + 1 :]:
                if following.strip():
                    return following.strip()
            return None
    return None


def parse_login(text, returncode=None):
    """`darkbloom login` output (stdout+stderr) as {'status', 'url', 'code', 'expiresMinutes',
    'error'}. status: 'waiting' (still running), 'linked' ("Account linked successfully!", or
    "Already logged in", which exits 1), 'expired', 'denied', 'unreachable' or 'failed'
    (exited without any of those). The address and code are the lines after their labels;
    the patterns are only a fallback."""
    text = scrub(text)
    lines = text.splitlines()
    url = darkbloom_url(after_label(lines, URL_LABEL) or '')
    found = after_label(lines, CODE_LABEL)
    code = found if found and USER_CODE.fullmatch(found) else None
    for line in lines:
        if url is None:
            for candidate in URL.findall(line):
                url = darkbloom_url(candidate)
                if url:
                    break
        if code is None and CODE_LABEL not in line:
            match = CODE.search(line) or LABELED_CODE.search(line)
            if match and match.group(1).upper() == match.group(1):
                code = match.group(1)
    expires = EXPIRES.search(text)
    status = 'waiting'
    if any(ok in text for ok in LOGIN_OK):
        status = 'linked'
    elif EXPIRED.search(text):
        status = 'expired'
    elif DENIED.search(text):
        status = 'denied'
    elif UNREACHABLE in text:
        status = 'unreachable'
    elif returncode is not None:
        status = 'failed'
    error = None
    if status not in ('waiting', 'linked'):
        keys = ('Device code expired', 'Authorization failed', UNREACHABLE)
        meaningful = [l for l in lines if l.strip().strip('.')]
        picked = next((l for l in meaningful if any(k in l for k in keys)), None)
        if picked:
            # stderr can land right after the "." polls, on the same line.
            picked = picked[min(picked.index(k) for k in keys if k in picked) :]
        picked = picked or (meaningful[-1] if meaningful else None)
        error = redact(picked) if picked else None
    return {
        'status': status,
        'url': url,
        'code': code,
        'expiresMinutes': int(expires.group(1)) if expires else None,
        'error': error,
    }


SHARD = re.compile(r'(\d{1,5})\s*(?:/|of)\s*(\d{1,5})')
PERCENT = re.compile(r'(\d{1,3}(?:\.\d+)?)\s*%')


def shard_fraction(line):
    """Progress from a download line ("shard 3/10", "3 of 10", "42%"), or None."""
    line = str(line or '')
    found = PERCENT.findall(line)
    if found:
        value = float(found[-1])
        return value / 100 if 0 <= value <= 100 else None
    found = SHARD.findall(line)
    if found:
        done, total = (int(v) for v in found[-1])
        if 0 < total <= 10000 and 0 <= done <= total:
            return done / total
    return None


def manager_on(view):
    """The request the Optimizer screen's own "Manager on" sends, built from the control view
    (setup_manager.automatic_request: the serving model plus the saved selection, else every
    available model, at most 16; never the setup's single model)."""
    from setup_manager import automatic_request

    return automatic_request(view, str(uuid.uuid4()))


def checklist(seen):
    """What a Darkbloom BloomGauge leaves alone still needs, step by step. No commands: users
    never get Terminal or darkbloom commands (Andrew, Oct 1)."""
    return [
        {'id': 'install', 'done': True},
        {'id': 'signin', 'done': bool(seen['linked'])},
        {'id': 'start', 'done': bool(seen['running'])},
        {'id': 'approval', 'done': bool(seen['approved'])},
    ]


def last_line(text, home=None):
    lines = [l for l in str(text or '').splitlines() if l.strip()]
    return redact(lines[-1], home) if lines else ''


def parse_models(stdout):
    """`darkbloom models list --json`: ({id: row} of downloaded models, cacheDirectory or None)."""
    try:
        data = json.loads(stdout)
    except (TypeError, ValueError):
        return None, None
    if not isinstance(data, dict) or not isinstance(data.get('models'), list):
        return None, None
    rows = {}
    for row in data['models']:
        if (
            isinstance(row, dict)
            and model_id_ok(row.get('id'))
            and finite(row.get('size_bytes'))
            and row['size_bytes'] > 0
        ):
            rows[row['id']] = row
    cache = data.get('cacheDirectory')
    return rows, cache if isinstance(cache, str) else None


def model_dir_names(row):
    """The Hugging Face cache folder names a catalog model may download into."""
    names = []
    if not isinstance(row, dict):
        return names
    artifact = row.get('hugging_face_artifact')
    for value in (
        row.get('id'),
        row.get('hugging_face_id'),
        artifact.get('repo_id') if isinstance(artifact, dict) else None,
    ):
        if model_id_ok(value):
            name = 'models--' + value.replace('/', '--')
            if name not in names:
                names.append(name)
    return names


def dir_bytes(path, limit=200000):
    """Bytes allocated on disk under `path` (links not followed): a download's real progress,
    since a partial file may be sized ahead of its data."""
    total = count = 0
    for directory, dirs, files in os.walk(str(path), followlinks=False):
        for name in files:
            count += 1
            if count > limit:
                return total
            try:
                info = os.lstat(os.path.join(directory, name))
            except OSError:
                continue
            if not os.path.islink(os.path.join(directory, name)):
                total += getattr(info, 'st_blocks', 0) * 512 or info.st_size
    return total


def request_signature(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


# ---- the machine --------------------------------------------------------------------------


def machine_facts(runner, home):
    """Architecture, memory, macOS version and free disk. sw_vers reports the real version
    (a process built with an older SDK may be told 16.x on macOS 26)."""
    try:
        memory = os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES')
    except (ValueError, OSError, AttributeError):
        memory = None
    version = None
    try:
        result = runner(
            ['/usr/bin/sw_vers', '-productVersion'],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        text = (result.stdout or '').strip()
        if result.returncode == 0 and macos_major(text) is not None:
            version = text
    except (OSError, subprocess.SubprocessError):
        pass
    if version is None:
        version = platform.mac_ver()[0] or None
    try:
        free = shutil.disk_usage(str(home)).free
    except OSError:
        free = None
    return {
        'arch': platform.machine(),
        'memoryBytes': memory,
        'macOS': version,
        'freeDiskBytes': free,
    }


class Child:
    """A long-running Darkbloom command (login, download) read line by line."""

    def __init__(self, popen, argv, on_line):
        self.proc = popen(
            [str(a) for a in argv],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=child_env(),
        )
        self.argv = [str(a) for a in argv]
        self.text = ''
        self.count = 0  # lines read (the kept text is capped)
        self.stopped_by_us = False
        self.lock = threading.Lock()
        self.reader = threading.Thread(target=self.read, args=(on_line,), daemon=True)
        self.reader.start()

    def read(self, on_line):
        try:
            for line in self.proc.stdout:
                line = scrub(line)  # a token fragment is never kept
                with self.lock:
                    self.text = (self.text + line)[-65536:]
                    self.count += 1
                try:
                    on_line(line)
                except Exception:
                    log.exception('Darkbloom setup: reading output failed')
        except (OSError, ValueError):
            pass

    def output(self):
        with self.lock:
            return self.text

    def poll(self):
        return self.proc.poll()

    def stop(self):
        if self.proc.poll() is None:
            self.stopped_by_us = True
            try:
                self.proc.terminate()
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=10)
            except OSError:
                pass
        self.reader.join(timeout=5)

    def finish(self, timeout=10):
        try:
            self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            pass
        self.reader.join(timeout=5)
        return self.proc.poll()


class Job:
    def __init__(self, kind, request_id):
        self.kind = kind  # 'setup' or 'remove'
        self.id = request_id
        self.cancel = threading.Event()
        self.children = []
        self.thread = None
        self.phase = None  # 'handoff' once only the Manager's wait for approval is left
        self.new_code = threading.Event()  # "Get a new code" while the download goes on
        self.lock = threading.Lock()

    def stop(self):
        self.cancel.set()
        with self.lock:
            children = list(self.children)
        for child in children:
            child.stop()


# ---- the setup ----------------------------------------------------------------------------


class DarkbloomSetup:
    def __init__(
        self,
        history,
        home,
        optimizer=None,
        runner=None,
        popen=None,
        opener=None,
        catalog=None,
        hardware=None,
        hardware_class=None,
        network_evidence=None,
        manager_owner=None,
        stop=None,
        real_home=None,
        clock=time.time,
        poll_seconds=POLL_SECONDS,
        handoff_poll=15,
        login_error=None,
        check_login=None,
        served=None,
    ):
        self.h = history
        self.home = pathlib.Path(home)
        self.o = optimizer
        # Every command goes through the optimizer's runner when there is one (one fake in tests).
        self.runner = runner or getattr(optimizer, 'runner', None) or subprocess.run
        self.popen = popen or subprocess.Popen
        self.opener = opener or installer.open_url
        self.fetch_catalog = catalog or self.default_catalog
        self.hardware = hardware or (lambda: {})
        self.hardware_class = hardware_class or (lambda: None)
        self.network_evidence = network_evidence  # Macs like this one (NetworkEvidence)
        # setup_manager.SetupManager: the one owner of setup's "Manager on" line (it waits
        # for the first serve and steps aside for a mode chosen in Optimizer meanwhile).
        self.manager_owner = manager_owner
        # "Sign in to Darkbloom": the collector's earnings error now; one fresh earnings request
        # with the login ('ok', 'rejected', 'missing' or None: couldn't tell), so a login is
        # signed out only when Darkbloom still refuses it; and whether this Mac has served
        # (darkbloom_card's servedAt).
        self.login_error = login_error or (lambda: None)
        self.check_login = check_login or (lambda: None)
        self.served = served or (lambda: False)
        self.relogin = None  # the latest "Sign in to Darkbloom" run (relogin_view)
        self.model_fetch = None  # the latest one-model download from the Manager card (fetch_view)
        self.stop_event = stop or threading.Event()
        # launchctl acts on the logged-in user's real launchd domain, whatever `home` says: it
        # runs only when `home` is that user's real home (never for a preview or a test home
        # with the real runner).
        if real_home is None:
            try:
                real_home = pwd.getpwuid(os.getuid()).pw_dir
            except KeyError:
                real_home = ''
        self.real_home = str(real_home)
        self.clock = clock
        self.poll_seconds = poll_seconds
        self.handoff_poll = handoff_poll
        self.lock = threading.RLock()
        self.job = None
        self.facts = None  # machine facts (read once; macOS doesn't change without a restart)
        self.signature = {'key': None, 'value': None, 'at': 0}  # the installed app's pin check
        self.local = {'rows': None, 'cache': None, 'at': 0}  # models list --json
        self.remote = {
            'release': None,
            'releaseError': None,
            'catalog': None,
            'figures': {},
            'cellPick': None,
            'at': 0,
        }
        self.refresher = None
        self.fetcher = None
        self.last_save = 0
        self.memory = self.load(self.h.cache(CACHE_KEY) if self.h else None)

    # -- memory -------------------------------------------------------------------------

    @staticmethod
    def load(value):
        value = value if isinstance(value, dict) else {}
        consent = value.get('consent')
        if not (
            isinstance(consent, dict)
            and finite(consent.get('at'))
            and isinstance(consent.get('choices'), dict)
        ):
            consent = None
        steps = value.get('steps') if isinstance(value.get('steps'), dict) else {}
        return {
            'consent': consent,
            'steps': {k: v for k, v in steps.items() if k in STEP_IDS and isinstance(v, dict)},
            'job': value.get('job') if isinstance(value.get('job'), dict) else None,
            'failure': value.get('failure') if isinstance(value.get('failure'), dict) else None,
            'installedByUs': value.get('installedByUs') is True,
            'installedVersion': value['installedVersion']
            if isinstance(value.get('installedVersion'), str)
            and installer.VERSION.fullmatch(value['installedVersion'])
            else None,
            'enclave': value.get('enclave') if value.get('enclave') in ('done', 'failed') else None,
            'rate': value['rate'] if finite(value.get('rate')) and value['rate'] > 0 else None,
            'children': [
                c
                for c in (value.get('children') if isinstance(value.get('children'), list) else [])
                if isinstance(c, dict)
                and isinstance(c.get('pid'), int)
                and isinstance(c.get('argv'), list)
            ][:4],
            'requests': [
                r
                for r in (value.get('requests') if isinstance(value.get('requests'), list) else [])
                if isinstance(r, dict) and isinstance(r.get('id'), str)
            ][-REQUESTS_KEPT:],
            'removal': value.get('removal') if isinstance(value.get('removal'), dict) else None,
        }

    def save(self, force=True):
        with self.lock:
            now = time.monotonic()
            if not force and now - self.last_save < 5:
                return
            self.last_save = now
            if self.h is not None:
                self.h.cache(CACHE_KEY, self.memory)

    def step(self, name, save=True, **changes):
        with self.lock:
            current = dict(self.memory['steps'].get(name) or {})
            if 'status' in changes and changes['status'] != current.get('status'):
                if changes['status'] == 'active':
                    changes.setdefault('startedAt', self.clock())
                    current.pop('error', None)
                    current.pop('endedAt', None)
                if changes['status'] in ('done', 'skipped', 'failed'):
                    changes.setdefault('endedAt', self.clock())
                    for transient in ('etaSeconds', 'rateBytesPerSecond'):
                        current.pop(transient, None)
            current.update(changes)
            self.memory['steps'][name] = current
            self.save(force=save)

    # -- reading this Mac ---------------------------------------------------------------

    @property
    def base(self):
        return self.home / '.darkbloom'

    @property
    def binary(self):
        return self.base / 'bin/darkbloom'

    def machine(self):
        with self.lock:
            facts = self.facts
        if facts is None:
            facts = machine_facts(self.runner, self.home)
            with self.lock:
                self.facts = facts
        try:
            free = shutil.disk_usage(str(self.home)).free
        except OSError:
            free = None
        facts = dict(facts)
        facts['freeDiskBytes'] = free
        return facts

    def launchd_ok(self):
        return bool(self.real_home) and str(self.home) == self.real_home

    def app_key(self):
        """What the pin check depends on: the app, its executable, its seal and the bin link."""
        parts = []
        app = self.base / installer.APP
        for path in (
            app,
            app / installer.APP_BINARY,
            app / 'Contents/_CodeSignature/CodeResources',
            app / 'Contents/Info.plist',
        ):
            try:
                info = os.lstat(str(path))
                parts.append((info.st_ino, info.st_mtime_ns, info.st_size))
            except OSError:
                parts.append(None)
        try:
            parts.append(os.readlink(str(self.binary)))
        except OSError:
            parts.append(None)
        return json.dumps(parts)

    def presence(self):
        """'absent' (nothing of Darkbloom's, or only an earlier install's dangling links),
        'present' (an app or live bin/ entries: check the signature)."""
        app = self.base / installer.APP
        if os.path.lexists(str(app)):
            return 'present'
        for name in installer.LINKS:
            link = self.base / 'bin' / name
            if os.path.lexists(str(link)) and not installer.dangling_ours(self.home, link):
                return 'present'
        return 'absent'

    def check_signature(self):
        """'verified' (the pin passes and bin/darkbloom leads into the app), 'unlinked' (an
        interrupted install: the app passes the pin, no bin/ links yet), 'unverified' or None
        when codesign could not run. Cached while the app is unchanged."""
        key = self.app_key()
        now = self.clock()
        with self.lock:
            cached = self.signature
            if cached['key'] == key and 0 <= now - cached['at'] < SIGNATURE_SECONDS:
                return cached['value']
        app = self.base / installer.APP
        value = 'unverified'
        if os.path.isdir(str(app)) and not os.path.islink(str(app)):
            real = os.path.realpath(str(app))
            target = os.path.realpath(str(self.binary))
            if target.startswith(real + os.sep) and installer.regular(target):
                signed = installer.signed_by_pin(self.runner, app)
                value = None if signed is None else 'verified' if signed else 'unverified'
            elif not any(os.path.lexists(str(self.base / 'bin' / n)) for n in installer.LINKS):
                value = 'unlinked' if installer.unlinked(self.runner, self.home) else 'unverified'
        with self.lock:
            self.signature = {'key': key, 'value': value, 'at': now}
        return value

    def installed(self, wait=False):
        """'absent', 'verified', 'unverified' or 'checking' (the pin check hasn't finished)."""
        if self.presence() == 'absent':
            return 'absent'
        key = self.app_key()
        with self.lock:
            cached = dict(self.signature)
        fresh = cached['key'] == key and 0 <= self.clock() - cached['at'] < SIGNATURE_SECONDS
        if fresh and cached['value']:
            return cached['value']
        if wait:
            return self.check_signature() or 'checking'
        self.refresh_later()
        return cached['value'] if cached['key'] == key and cached['value'] else 'checking'

    def local_models(self, wait=False, force=False):
        """Downloaded models ({id: row}) from `darkbloom models list --json`, or None. Only ever
        through a verified install."""
        now = self.clock()
        with self.lock:
            cached = dict(self.local)
        if not force and cached['rows'] is not None and 0 <= now - cached['at'] < MODELS_SECONDS:
            return cached['rows']
        if not wait:
            self.refresh_later()
            return cached['rows']
        if self.installed(wait=True) != 'verified':
            return None
        rows = cache = None
        for flags in (['--all'], []):
            try:
                result = self.runner(
                    [str(self.binary), 'models', 'list', '--json', *flags],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=CLI_SECONDS,
                    check=False,
                    env=child_env(),
                )
            except (OSError, subprocess.SubprocessError):
                break
            if result.returncode == 0:
                rows, cache = parse_models(result.stdout)
                break
            if '--all' not in '%s%s' % (result.stderr or '', result.stdout or ''):
                break
        with self.lock:
            self.local = {'rows': rows, 'cache': cache, 'at': now}
        return rows

    def cache_dir(self):
        with self.lock:
            cache = self.local.get('cache')
        default = self.home / '.cache/huggingface/hub'
        if not cache:
            return default
        path = pathlib.Path(os.path.normpath(cache))
        if not path.is_absolute() or not str(path).startswith(str(self.home) + os.sep):
            return default
        return path

    def daemon_state(self):
        path = self.base / 'daemon-state.json'
        try:
            if os.path.islink(str(path)) or path.stat().st_size > STATE_BYTES:
                return {}
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def refresh_later(self):
        """Run the slower read-only checks (codesign, models list) off the request thread."""
        with self.lock:
            if self.refresher is not None and self.refresher.is_alive():
                return
            self.refresher = threading.Thread(target=self.refresh, daemon=True)
            self.refresher.start()

    def refresh(self):
        try:
            if self.installed(wait=True) == 'verified':
                self.local_models(wait=True)
        except Exception:
            log.exception('Darkbloom setup: reading Darkbloom failed')

    def observe(self, wait=False):
        """What's on this Mac now (§1), derived from disk every time."""
        now = self.clock()
        installed = self.installed(wait=wait)
        linked = os.path.isfile(str(self.base / 'auth_token'))  # existence only; never read
        plist = os.path.isfile(str(self.home / 'Library/LaunchAgents' / (LABEL + '.plist')))
        raw = self.daemon_state()
        running = bool(raw) and state_fresh(raw, now)
        models = self.local_models(wait=wait) if installed == 'verified' else None
        return {
            'installed': installed,
            'linked': linked,
            'plist': plist,
            'running': running,
            'approved': bool(running and daemon_authorized(raw)),
            'models': sorted(models) if isinstance(models, dict) else None,
            'serving': sorted(
                m for m in (raw.get('advertised_models') or []) if isinstance(m, str)
            )[:8]
            if running
            else [],
            'version': raw.get('version') if running and isinstance(raw.get('version'), str) else None,
        }

    # -- Darkbloom's public release and catalog (prefetched while the screen shows) ------

    def default_catalog(self):
        with self.opener('https://api.darkbloom.dev/v1/models/catalog', timeout=20) as response:
            if not installer.https_url(installer.final_url(response, 'https://x')):
                raise ValueError('Catalog off https')
            data = json.loads(response.read(8 * 1024 * 1024))
        if not isinstance(data, dict) or not isinstance(data.get('models'), list):
            raise ValueError('Invalid catalog')
        return data['models']

    def prefetch(self, wait=False, force=False):
        """Release and catalog, at most every PREFETCH_SECONDS, so the consent has nothing left
        to load (Andrew, Sep 30). Read-only public JSON."""
        with self.lock:
            good = self.remote['release'] is not None and self.remote['catalog'] is not None
            age = PREFETCH_SECONDS if good else PREFETCH_RETRY_SECONDS
            fresh = self.remote['at'] and 0 <= self.clock() - self.remote['at'] < age
            if fresh and not force:
                return
            busy = self.fetcher is not None and self.fetcher.is_alive()
            if not busy:
                self.fetcher = threading.Thread(target=self.fetch, daemon=True)
                self.fetcher.start()
            fetcher = self.fetcher
        if wait:
            fetcher.join(timeout=40)

    def fetch(self):
        release = error = catalog = None
        try:
            release = installer.fetch_release(self.opener)
        except installer.InstallFailed as failed:
            error = failed.detail or 'Darkbloom’s release information could not be read.'
        except Exception:
            error = 'Darkbloom’s release information could not be read.'
        try:
            catalog = self.fetch_catalog()
        except Exception:
            catalog = None
        figures, cell = self.evidence(catalog)
        with self.lock:
            self.remote = {
                'release': release,
                'releaseError': error,
                'catalog': catalog if catalog is not None else self.remote.get('catalog'),
                'figures': figures,
                'cellPick': cell,
                'at': self.clock(),
            }

    def evidence(self, catalog):
        """For the default pick: typical days from the public capacity series this app keeps
        (opt_network), and Macs like this one (NetworkEvidence), both read-only. ({}, None)
        when there is nothing (a brand-new install: then the fallback)."""
        now = self.clock()
        figures, cell = {}, None
        try:
            figures = typical_figures(self.h, self.hardware_class(), now)
        except Exception:
            log.exception('Darkbloom setup: typical-day figures unavailable')
        try:
            ids = [r['id'] for r in (catalog or []) if isinstance(r, dict) and model_id_ok(r.get('id'))]
            if self.network_evidence is not None and ids:
                import excursions
                import manager

                table = self.network_evidence.dedicated_table(
                    ids, hours=manager.NETWORK_HOME_HOURS, now=now, basis=excursions.BASIS
                )
                cell = cell_pick(table, set(ids), now)
        except Exception:
            log.exception('Darkbloom setup: evidence from Macs like this one unavailable')
        return figures, cell

    def ensure_catalog(self):
        """The catalog alone (to name model folders), when none was read yet."""
        with self.lock:
            if self.remote.get('catalog') is not None:
                return
        try:
            catalog = self.fetch_catalog()
        except Exception:
            return
        with self.lock:
            self.remote['catalog'] = catalog

    def serving(self):
        """The models Darkbloom serves on this Mac now (the Optimizer's last daemon-state
        reading: advertised or loaded), so one it already runs is still offered. Empty without
        an Optimizer or a reading. Read outside self.lock (the Optimizer has its own)."""
        o = self.o
        lock = getattr(o, 'lock', None) if o is not None else None
        if lock is None:
            return set()
        from provider_reporting import observed_models

        with lock:
            raw = getattr(o, 'raw', None)
            if not isinstance(raw, dict):
                return set()
            return set(observed_models(raw.get('advertised_models'))) | set(
                observed_models(raw.get('warm_models'))
            )

    def offered(self, extra=()):
        """(the offered rows in pick_order, the catalog). `extra`: `models list --json` rows
        read elsewhere (the optimizer's), for a Darkbloom setup doesn't run itself."""
        facts = self.machine()
        memory = facts.get('memoryBytes')
        memory_gb = memory / GIB if finite(memory) else None
        chip = (self.hardware() or {}).get('chip') or ''
        serving = self.serving()
        with self.lock:
            catalog = copy.deepcopy(self.remote.get('catalog'))
            figures = copy.deepcopy(self.remote.get('figures') or {})
            cell = self.remote.get('cellPick')
            local = set(self.local.get('rows') or {})
        local |= {
            r['id']
            for r in extra or ()
            if isinstance(r, dict)
            and model_id_ok(r.get('id'))
            and finite(r.get('size_bytes'))
            and r['size_bytes'] > 0
        }
        # Only models this Mac can serve are ever offered (the fit rule), whatever the evidence.
        rows = offer(
            catalog, memory_gb, chip, figures, downloaded=local, cell=cell, serving=serving
        )
        return rows, catalog

    def recommended(self, extra=()):
        """The default pick (pick_order's first) for the checklist card's start step, as
        {'id', 'name', 'sizeGB', 'downloaded'}, or None before the catalog is read or when
        nothing fits. `extra`: the optimizer's `models list --json` rows."""
        rows, _ = self.offered(extra)
        first = next((r for r in rows if r['recommended']), None)
        if first is None:
            return None
        return {k: first[k] for k in ('id', 'name', 'sizeGB', 'downloaded')}

    def refresh_pick(self):
        """For the checklist card while it shows: the catalog and the evidence behind the
        default pick (no release information). True when the catalog was read."""
        try:
            catalog = self.fetch_catalog()
        except Exception:
            catalog = None
        with self.lock:
            known = self.remote.get('catalog')
        figures, cell = self.evidence(catalog if catalog is not None else known)
        with self.lock:
            if catalog is not None:
                self.remote['catalog'] = catalog
            self.remote['figures'] = figures
            self.remote['cellPick'] = cell
        return catalog is not None

    # -- the plan -----------------------------------------------------------------------

    def plan(self, seen, model=None):
        """What setup has to do on this Mac (§10), as {'mode', 'needs'}. mode: 'full' (nothing
        of Darkbloom's yet), 'start-only' (installed, never started), 'continue' (installed and
        partly set up), 'keep-earning' (running and linked: only the settings), 'leave-alone'
        (an installed Darkbloom BloomGauge can't verify, not running) or 'checking'."""
        installed = seen['installed']
        if seen['running'] and seen['linked']:
            return {'mode': 'keep-earning', 'needs': dict.fromkeys(('install', 'signin', 'download', 'start'), False)}
        if installed == 'checking':
            return {'mode': 'checking', 'needs': {}}
        if installed == 'unverified':
            # Left as it is, and never run by setup; the screen shows the checklist (install
            # Darkbloom from darkbloom.dev, no commands) and still offers the keep-earning
            # settings.
            return {'mode': 'leave-alone', 'needs': dict.fromkeys(('install', 'signin', 'download', 'start'), False)}
        needs = {
            'install': installed in ('absent', 'unlinked'),
            'signin': not seen['linked'],
            'download': seen['models'] is None
            or (not seen['models'] if model is None else model not in seen['models']),
            'start': not seen['running'],
        }
        if installed in ('absent', 'unlinked'):
            mode = 'full'
        elif not seen['plist']:
            mode = 'start-only'
        else:
            mode = 'continue'
        return {'mode': mode, 'needs': needs}

    def rate(self):
        with self.lock:
            return self.memory.get('rate') or DEFAULT_RATE

    def estimates(self, needs, model_row):
        rate = self.rate()
        download = (
            int(model_row['totalBytes'] / rate) if needs.get('download') and model_row else 0
        )
        parts = {
            'install': ESTIMATES['install'] if needs.get('install') else 0,
            'signin': ESTIMATES['signin'] if needs.get('signin') else 0,
            'download': download,
            'start': ESTIMATES['start'] if needs.get('start') else 0,
            'approval': ESTIMATES['approval'] if needs.get('start') else 0,
        }
        parts['totalSeconds'] = (
            parts['install']
            + max(parts['signin'], parts['download'])
            + parts['start']
            + parts['approval']
        )
        parts['attendedSeconds'] = ATTENDED_SECONDS if needs.get('signin') else 30
        parts['rateBytesPerSecond'] = int(rate)
        return parts

    # -- the views ----------------------------------------------------------------------

    def state(self, private=True):
        """GET /api/darkbloom-setup: everything the setup screen shows, derived from disk.
        `private`: the request carries the app window's session cookie. Without it (another
        local program or macOS account can read the dashboard) the sign-in code and address
        are left out: whoever approves a device code first links this Mac to their account."""
        now = self.clock()
        seen = self.observe()
        with self.lock:
            memory = copy.deepcopy(self.memory)
            job = self.job
            running = job is not None and job.thread is not None and job.thread.is_alive()
            kind = job.kind if running else None
        consent = memory['consent']
        plan = self.plan(seen, (consent or {}).get('model'))
        if plan['mode'] in ('full', 'start-only', 'continue') and not consent:
            self.prefetch()  # the consent screen should have nothing left to load
        offered, _ = self.offered()
        default = next((r for r in offered if r['recommended']), None)
        chosen = (consent or {}).get('model') or (default or {}).get('id')
        row = next((r for r in offered if r['id'] == chosen), None)
        if plan['mode'] in ('full', 'start-only', 'continue'):
            plan = self.plan(seen, chosen)
        needs = plan['needs']
        need_gb = row['sizeGB'] if row and needs.get('download') else None
        checks = requirements(self.machine(), need_gb)
        if plan['mode'] == 'keep-earning' or plan['mode'] == 'leave-alone':
            checks['blocker'] = None  # an earning Mac is already set up (and runs on its own)
        failure = memory['failure']
        # A setup under way (not finished): a later stop of Darkbloom isn't "setup paused".
        underway = bool(consent) and (memory['job'] or {}).get('status') != 'done'
        handoff = running and kind == 'setup' and job.phase == 'handoff'
        if handoff:
            phase = 'done' if seen['approved'] else 'waiting-approval'
        elif running and kind == 'setup':
            phase = 'working'
        elif running and kind == 'remove':
            phase = 'removing'
        elif plan['mode'] == 'checking':
            phase = 'checking'
        elif failure and underway:
            phase = 'failed'
        elif consent and seen['running'] and seen['linked']:
            phase = 'done' if seen['approved'] else 'waiting-approval'
        elif underway and plan['mode'] != 'leave-alone':
            phase = 'paused'  # stopped or interrupted: Try again continues where it left off
        elif plan['mode'] == 'leave-alone':
            phase = 'leave-alone'
        elif checks['blocker']:
            phase = 'blocked'
        else:
            phase = 'consent'
        steps = self.step_view(memory, seen, needs, row, phase)
        if not private:
            for item in steps:
                item.pop('code', None)
                item.pop('url', None)
        return {
            'phase': phase,
            'mode': plan['mode'],
            'needs': needs,
            'requirements': checks,
            'darkbloom': seen,
            'steps': steps,
            'failure': failure
            if phase == 'failed'
            or (phase == 'consent' and (failure or {}).get('code') == 'new-release')
            else None,
            'consent': {
                'given': bool(consent),
                'at': consent['at'],
                'model': consent.get('model'),
                'choices': consent['choices'],
            }
            if consent
            else None,
            'estimates': self.estimates(needs, row),
            # The model this setup downloads and starts, named the way Darkbloom names it.
            'model': {k: row[k] for k in ('id', 'name', 'sizeGB', 'downloaded')} if row else None,
            'job': {'running': running, 'kind': kind},
            'can': {
                # leave-alone: the keep-earning settings only (nothing runs through Darkbloom)
                'agree': phase == 'consent' or phase == 'leave-alone',
                'retry': phase in ('failed', 'paused') and bool(consent),
                'newCode': bool(
                    (running and job.phase == 'signin-wait')
                    or (phase == 'failed' and (failure or {}).get('step') == 'signin')
                ),
                'cancel': running and kind == 'setup',
            },
            'removal': memory['removal'],
            'leaveAlone': (
                'Darkbloom is installed on this Mac, but it isn’t signed the way BloomGauge '
                'expects (for example a developer build), so BloomGauge leaves it alone and '
                'can’t set it up. ' + installer.INSTALL_ELSEWHERE + ' The keep-earning settings '
                'still apply.'
            )
            if plan['mode'] == 'leave-alone'
            else None,
            # For the checklist card (onb-quick): what's left, in steps (no commands).
            'checklist': checklist(seen) if plan['mode'] == 'leave-alone' else None,
            'at': now,
        }

    def step_view(self, memory, seen, needs, row, phase):
        """The step list with live ticks: saved progress for this setup, or what disk says."""
        saved = memory['steps'] if memory['consent'] else {}
        done_on_disk = {
            'install': seen['installed'] == 'verified',
            'signin': seen['linked'],
            'download': bool(row and seen['models'] and row['id'] in seen['models']),
            'start': seen['running'],
            'approval': seen['approved'],
        }
        estimates = self.estimates(
            {k: True for k in ('install', 'signin', 'download', 'start')}, row
        )
        out = []
        for name in STEP_IDS:
            item = dict(saved.get(name) or {})
            if name in done_on_disk and done_on_disk[name]:
                if item.get('status') not in ('done', 'skipped'):
                    item['status'] = 'done'
            if (
                name == 'approval'
                and not seen['approved']
                and seen['running']
                and item.get('status') in (None, 'todo')
            ):
                item['status'] = 'waiting'
                item['detail'] = (
                    'Waiting for Darkbloom to approve this Mac. This usually takes minutes '
                    '(it checks after 1 and 5 minutes, then every 10).'
                )
            item.setdefault('status', 'todo')
            item['id'] = name
            if name in estimates:
                item['estimateSeconds'] = estimates[name]
            if name in ('keepLoaded', 'manager') and not (memory['consent'] or {}).get(
                'choices', {}
            ).get(name):
                if item['status'] == 'todo':
                    item['status'] = 'skipped'
            out.append(
                {
                    k: v
                    for k, v in item.items()
                    if k
                    in (
                        'id',
                        'status',
                        'detail',
                        'progress',
                        'bytes',
                        'totalBytes',
                        'etaSeconds',
                        'estimateSeconds',
                        'rateBytesPerSecond',
                        'code',
                        'url',
                        'error',
                        'expiresAt',
                        'startedAt',
                        'endedAt',
                        'phase',
                    )
                }
            )
        return out

    def consent_view(self):
        """GET /api/darkbloom-setup/consent: the one consent screen's content (§2)."""
        seen = self.observe(wait=True)
        plan = self.plan(seen)
        if plan['mode'] in ('full', 'start-only', 'continue'):
            self.prefetch(wait=True)
        offered, catalog = self.offered()
        default = next((r for r in offered if r['recommended']), None)
        if plan['mode'] in ('full', 'start-only', 'continue'):
            plan = self.plan(seen, (default or {}).get('id'))
        with self.lock:
            remote = copy.deepcopy(self.remote)
        release = remote['release']
        needs = plan['needs']
        keep = getattr(self.o, 'keep_loaded', None) if self.o is not None else None
        return {
            'mode': plan['mode'],
            'needs': needs,
            'release': {
                **release,
                'team': installer.TEAM,
                'identifier': installer.PROVIDER_ID,
                'requirement': installer.REQUIREMENT,
                'source': 'api.darkbloom.dev',
            }
            if release and seen['installed'] == 'absent'
            else None,
            'releaseError': remote['releaseError'] if seen['installed'] == 'absent' else None,
            'models': offered if needs.get('download') or needs.get('start') else [],
            'model': (default or {}).get('id')
            if needs.get('download') or needs.get('start')
            else None,
            'catalogError': catalog_error(offered, catalog)
            if needs.get('download') or needs.get('start')
            else None,
            'termsUrl': TERMS_URL,
            'installPath': '~/.darkbloom',
            'adminPassword': False,
            'choices': {
                'openAtLogin': True,
                # Andrew, Sep 30: "Manager on" is pre-ticked on the setup screen.
                'manager': self.o is not None,
                'keepLoaded': keep is not None,
                'notifications': True,
            },
            'available': {
                'manager': self.o is not None,
                'keepLoaded': keep is not None,
            },
            'estimates': self.estimates(needs, default),
            'requirements': requirements(
                self.machine(), default['sizeGB'] if default and needs.get('download') else None
            ),
        }

    # -- the POST routes ----------------------------------------------------------------

    def receipt(self, data):
        """(request ID, True when it already ran with this body); raises for a reused ID."""
        try:
            request_id = str(uuid.UUID(data.get('requestId')))
        except (ValueError, TypeError, AttributeError):
            raise ValueError('A valid request ID is required.') from None
        signature = request_signature(data)
        with self.lock:
            old = next((r for r in self.memory['requests'] if r['id'] == request_id), None)
        if old:
            if old.get('signature') != signature:
                raise ValueError('This request ID was already used for another action.')
            return request_id, True
        return request_id, False

    def remember(self, request_id, data):
        """Record a request that was accepted (a refused one can be sent again)."""
        with self.lock:
            self.memory['requests'] = (
                self.memory['requests']
                + [{'id': request_id, 'signature': request_signature(data)}]
            )[-REQUESTS_KEPT:]

    def busy(self):
        with self.lock:
            return self.job is not None and self.job.thread is not None and self.job.thread.is_alive()

    def own_steps_done(self):
        """After a consent, BloomGauge's own setup steps finished: Darkbloom installed and
        verified, signed in, the model downloaded and `darkbloom start` succeeded (each done, or
        skipped because it was so already). Darkbloom's approval and first serve come later and
        aren't waited for (setup counts' setup_finished; first_paid_job covers serving)."""
        with self.lock:
            steps = self.memory['steps']
            return bool(self.memory['consent']) and all(
                (steps.get(name) or {}).get('status') in ('done', 'skipped') for name in OWN_STEPS
            )

    def action(self, data):
        """POST /api/darkbloom-setup: 'agree' (the consent, with the model and the pre-ticked
        choices), 'retry', 'new-code', 'cancel'."""
        if not isinstance(data, dict) or data.get('action') not in (
            'agree',
            'retry',
            'new-code',
            'cancel',
        ):
            raise ValueError('Unsupported setup action.')
        kind = data['action']
        allowed = {
            'agree': {'action', 'requestId', 'model', 'release', 'choices'},
            'retry': {'action', 'requestId'},
            'new-code': {'action', 'requestId'},
            'cancel': {'action', 'requestId'},
        }[kind]
        if set(data) != allowed:
            raise ValueError('Refresh the setup screen and try again.')
        request_id, repeated = self.receipt(data)
        if repeated:
            return self.state()
        if kind == 'cancel':
            with self.lock:
                job = self.job
            if job is not None:
                job.stop()
            self.remember(request_id, data)
            self.save()
            return self.state()
        if kind == 'new-code':
            with self.lock:
                job = self.job
            if self.busy() and job.kind == 'setup' and job.phase == 'signin-wait':
                job.new_code.set()  # the download keeps going; only the sign-in starts again
                self.remember(request_id, data)
                self.save()
                return self.state()
        if kind == 'agree':
            self.agree(data)
        else:
            with self.lock:
                consent = self.memory['consent']
            if not consent:
                raise ValueError('Agree to set up Darkbloom first.')
            if self.busy():
                raise ValueError('Setup is already running.')
        with self.lock:
            self.memory['failure'] = None
            self.remember(request_id, data)
            self.save()
        self.begin('setup', request_id)
        return self.state()

    def agree(self, data):
        """Validate the consent against what the screen showed and save it."""
        choices = data.get('choices')
        if (
            not isinstance(choices, dict)
            or set(choices) != set(CHOICES)
            or any(type(v) is not bool for v in choices.values())
        ):
            raise ValueError('Review the setup choices and try again.')
        if self.busy():
            raise ValueError('Setup is already running.')
        seen = self.observe(wait=True)
        plan = self.plan(seen, data.get('model'))
        if plan['mode'] == 'checking':
            raise ValueError('Still checking Darkbloom on this Mac. Try again in a moment.')
        needs = plan['needs']
        model = data.get('model')
        release = data.get('release')
        if seen['installed'] == 'absent':
            with self.lock:
                current = (self.remote.get('release') or {}).get('bundleHash')
            if not isinstance(release, str) or release != current:
                raise ValueError('Darkbloom’s release changed. Review the setup screen again.')
        elif release is not None:
            release = None  # nothing to download (the app is already here)
        if needs['download'] or needs['start']:
            offered, _ = self.offered()
            row = next((r for r in offered if r['id'] == model), None)
            installed_models = seen['models'] or []
            if row is None and not (model in installed_models and model_id_ok(model)):
                raise ValueError('Choose one of the models this Mac can serve.')
            need_gb = row['sizeGB'] if row and model not in installed_models else None
            checks = requirements(self.machine(), need_gb)
            if checks['blocker']:
                raise ValueError(
                    {
                        'intel': 'Darkbloom needs an Apple Silicon Mac.',
                        'memory': 'Darkbloom needs 48 GB of memory or more.',
                        'macos': 'Update macOS to version 27 first.',
                        'disk': 'Free up %s GB of disk space first.' % checks['disk']['needGB'],
                    }[checks['blocker']]
                )
        elif model is not None:
            raise ValueError('Refresh the setup screen and try again.')
        if choices['keepLoaded'] and getattr(self.o, 'keep_loaded', None) is None:
            choices = {**choices, 'keepLoaded': False}
        if choices['manager'] and self.o is None:
            choices = {**choices, 'manager': False}
        with self.lock:
            self.memory.update(
                consent={
                    'at': self.clock(),
                    'model': model,
                    'release': release,
                    'choices': dict(choices),
                    'mode': plan['mode'],
                },
                steps={},
                failure=None,
            )
            self.save()
        log.info('Darkbloom setup agreed (%s)', plan['mode'])

    def begin(self, kind, request_id, target=None):
        with self.lock:
            if self.busy():
                return
            job = Job(kind, request_id)
            self.job = job
            if kind not in ('signin', 'download'):  # setup's own record (a resume after a restart reads it)
                self.memory['job'] = {
                    'id': request_id, 'kind': kind, 'status': 'working', 'at': self.clock()
                }  # fmt: skip
            self.save()
            worker, args = {
                'setup': (self.run_setup, (job,)),
                'remove': (self.run_remove, (job, target)),
                'signin': (self.run_signin, (job,)),
                'download': (self.run_fetch, (job, target)),
            }[kind]
            job.thread = threading.Thread(target=worker, args=args, daemon=True)
            job.thread.start()

    # -- the worker ---------------------------------------------------------------------

    def checkpoint(self, job):
        if job.cancel.is_set() or self.stop_event.is_set():
            raise Stopped()

    def wait(self, job, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.checkpoint(job)
            job.cancel.wait(min(self.poll_seconds, max(0.0, deadline - time.monotonic())))
        self.checkpoint(job)

    def run_setup(self, job):
        outcome = 'done'
        try:
            self.setup_steps(job)
        except Stopped:
            outcome = 'stopped' if job.cancel.is_set() else 'interrupted'
            with self.lock:
                for name, item in self.memory['steps'].items():
                    if item.get('status') == 'active':
                        item['status'] = 'todo'
                        item['detail'] = 'Stopped. Setup continues where it left off.'
        except StepFailed as failed:
            outcome = 'failed'
            self.fail(failed)
        except Exception:
            log.exception('Darkbloom setup failed')
            outcome = 'failed'
            self.fail(StepFailed('setup', 'unexpected', 'Setup stopped unexpectedly. Try again.'))
        finally:
            job.stop()
            with self.lock:
                self.memory['job'] = {
                    'id': job.id,
                    'kind': 'setup',
                    'status': outcome,
                    'at': self.clock(),
                }
                self.memory['children'] = []
                self.save()

    def show_failure(self, failed):
        """Mark one step failed while the job goes on (the job's own failure comes later)."""
        if failed.step in STEP_IDS:
            self.step(failed.step, status='failed', detail=failed.detail, error=failed.code)

    def fail(self, failed):
        detail = failed.detail
        with self.lock:
            self.memory['failure'] = {
                'step': failed.step,
                'code': failed.code,
                'detail': detail,
                'fallback': bool(failed.fallback),
                'fallbackText': installer.FALLBACK if failed.fallback else None,
                'report': {'category': 'setup', 'context': 'setup'},
                'at': self.clock(),
            }
            if failed.step in STEP_IDS:
                current = dict(self.memory['steps'].get(failed.step) or {})
                current.update(
                    status='failed', detail=detail, error=failed.code, endedAt=self.clock()
                )
                current.pop('etaSeconds', None)
                self.memory['steps'][failed.step] = current
            self.save()
        log.warning('Darkbloom setup stopped at %s: %s', failed.step, failed.code)

    def setup_steps(self, job):
        with self.lock:
            consent = copy.deepcopy(self.memory['consent'])
        if not consent:
            raise StepFailed('setup', 'consent', 'Agree to set up Darkbloom first.')
        choices = consent['choices']
        model = consent.get('model')
        seen = self.observe(wait=True)
        plan = self.plan(seen, model)
        if plan['mode'] in ('keep-earning', 'leave-alone'):
            # Only the settings: a Darkbloom that earns, or one BloomGauge leaves as it is.
            detail = (
                'Already set up.'
                if plan['mode'] == 'keep-earning'
                else 'Darkbloom on this Mac is left as it is.'
            )
            for name in ('install', 'signin', 'download', 'start'):
                self.step(name, status='skipped', detail=detail)
            self.apply_keep_loaded(job, choices, seen, first_start=False)
            self.handoff(job, choices, None)
            return
        # 1. The verified install.
        if seen['installed'] == 'absent':
            self.install_step(job, consent)
        elif seen['installed'] == 'unlinked':
            self.relink_step(job)
        else:
            with self.lock:
                ours, version = self.memory['installedByUs'], self.memory['installedVersion']
            if ours:  # a retry or a resume after BloomGauge's own install
                self.step('install', status='done', detail=installed_detail(version), progress=1)
            else:
                self.step('install', status='skipped', detail='Darkbloom is already installed.')
        self.enclave_step(job)
        self.checkpoint(job)
        seen = self.observe(wait=True)
        if seen['installed'] != 'verified':
            raise StepFailed(
                'install', 'unverified', 'Darkbloom’s signature could not be verified.', True
            )
        # 2. Sign in and download at the same time (Andrew, Sep 30).
        results = {}
        downloaded = threading.Event()

        def run(name, target):
            try:
                target(job)
                results[name] = None
            except (StepFailed, Stopped) as error:
                results[name] = error
                if isinstance(error, StepFailed):
                    self.show_failure(error)  # seen at once, while the other step goes on
            except Exception:
                log.exception('Darkbloom setup: %s failed', name)
                results[name] = StepFailed(name, 'unexpected', 'This step stopped unexpectedly.')
                self.show_failure(results[name])
            finally:
                if name == 'download':
                    downloaded.set()

        def signin(job):
            """A code that expired (or a sign-in that didn't finish) waits for "Get a new code"
            while the download goes on."""
            while True:
                try:
                    return self.signin_step(job)
                except StepFailed as failed:
                    if failed.code not in ('expired', 'denied', 'failed', 'unreachable'):
                        raise
                    self.show_failure(failed)
                    job.phase = 'signin-wait'
                    while not job.new_code.is_set():
                        self.checkpoint(job)
                        if downloaded.is_set():
                            raise failed
                        job.cancel.wait(self.poll_seconds)
                    job.new_code.clear()
                    job.phase = None

        threads = [
            threading.Thread(target=run, args=('signin', signin), daemon=True),
            threading.Thread(
                target=run, args=('download', lambda j: self.download_step(j, model)), daemon=True
            ),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            while thread.is_alive():
                thread.join(timeout=0.5)
        for name in ('signin', 'download'):
            if isinstance(results.get(name), Stopped):
                raise results[name]
        for name in ('signin', 'download'):
            if results.get(name) is not None:
                raise results[name]
        # 3. Keep my model loaded, before the first start.
        seen = self.observe(wait=True)
        self.apply_keep_loaded(job, choices, seen)
        # 4. Start, only after the consent (which this is).
        self.start_step(job, model)
        # 5. Darkbloom approves the Mac; then the Manager goes on (when ticked).
        self.handoff(job, choices, model)

    # step 1 --------------------------------------------------------------------------------

    @logged_step('install')
    def install_step(self, job, consent):
        release = consent.get('release')
        if not isinstance(release, str) or not installer.HASH.fullmatch(release):
            raise StepFailed('install', 'consent', 'Review the setup screen and agree again.')
        started = time.monotonic()
        samples = []

        def progress(phase, done=None, total=None):
            changes = {'phase': phase}
            if phase == 'download' and finite(done):
                now = time.monotonic()
                samples.append((now, done))
                while samples and now - samples[0][0] > 30:
                    samples.pop(0)
                changes['bytes'] = int(done)
                if finite(total) and total > 0:
                    changes['totalBytes'] = int(total)
                    changes['progress'] = round(min(0.99, done / total) * 0.7, 3)
                    if len(samples) > 1 and samples[-1][0] > samples[0][0]:
                        rate = (samples[-1][1] - samples[0][1]) / (samples[-1][0] - samples[0][0])
                        if rate > 0:
                            changes['etaSeconds'] = int((total - done) / rate) + 60
            elif phase in ('verify', 'smoke', 'swap', 'enclave'):
                changes['progress'] = {'verify': 0.75, 'smoke': 0.85, 'swap': 0.95, 'enclave': 0.97}[phase]
                changes['etaSeconds'] = {'verify': 60, 'smoke': 30, 'swap': 10, 'enclave': 5}[phase]
            self.step('install', save=phase != 'download', **changes)

        self.step(
            'install',
            status='active',
            detail='Downloading Darkbloom and checking its signature.',
            progress=0,
        )
        try:
            # Under the command lock: an app update waits until the swap is done.
            with self.command_lock(job, 'install'):
                result = installer.install(
                    self.home, self.runner, release, self.opener, progress, job.cancel
                )
        except installer.InstallFailed as failed:
            if failed.code == 'cancelled':
                raise Stopped()
            if failed.code == 'new-release':
                with self.lock:
                    self.memory['consent'] = None  # a new version needs a new agreement
                    self.save()
            detail = failed.detail or 'Darkbloom could not be installed.'
            raise StepFailed(
                'install', failed.code, detail, failed.code in installer.FALLBACK_CODES
            )
        with self.lock:
            if result['seconds'] > 1 and result['bytes'] > 1e6:
                self.memory['rate'] = result['bytes'] / result['seconds']
            self.memory['installedByUs'] = True
            self.memory['installedVersion'] = result['version']
            self.memory['enclave'] = 'done' if result['enclave'] else 'failed'
            self.signature = {'key': None, 'value': None, 'at': 0}
            self.save()
        self.step(
            'install',
            status='done',
            detail=installed_detail(result['version']),
            progress=1,
            seconds=round(time.monotonic() - started),
        )

    def relink_step(self, job):
        """An install interrupted between its renames: the app in place passes the pin; make
        the missing bin/ links (§8: every step resumes from disk)."""
        self.step('install', status='active', detail='Finishing Darkbloom’s install.', progress=0.95)
        with self.command_lock(job, 'install'):
            try:
                installer.relink(self.home, self.runner)
            except installer.InstallFailed as failed:
                raise StepFailed(
                    'install', failed.code, failed.detail, failed.code in installer.FALLBACK_CODES
                )
        with self.lock:
            self.memory['installedByUs'] = True
            self.memory['enclave'] = 'failed'  # run step 9 next (enclave_step)
            self.signature = {'key': None, 'value': None, 'at': 0}
            self.save()
        self.step('install', status='done', detail=installed_detail(), progress=1)

    def command_lock(self, job, step):
        """The optimizer's command lock (the one every Darkbloom command takes; an app update
        waits while it's held), taken without blocking a cancel."""
        lock = getattr(self.o, 'command_lock', None) or threading.Lock()

        @contextlib.contextmanager
        def held():
            deadline = time.monotonic() + 300
            while not lock.acquire(timeout=min(1.0, self.poll_seconds * 10)):
                self.checkpoint(job)
                if time.monotonic() > deadline:
                    raise StepFailed(
                        step, 'busy', 'Another Darkbloom command is running. Try again.'
                    )
            try:
                yield
            finally:
                lock.release()

        return held()

    def enclave_step(self, job):
        """Step 9 again when it failed right after BloomGauge's own install."""
        with self.lock:
            pending = self.memory['installedByUs'] and self.memory['enclave'] == 'failed'
        if not pending:
            return
        self.checkpoint(job)
        if installer.enclave_info(self.runner, self.home):
            with self.lock:
                self.memory['enclave'] = 'done'
                self.save()
            return
        raise StepFailed(
            'install',
            'enclave',
            'Darkbloom is installed, but setting up its Secure Enclave key failed. Try again.',
        )

    # step 2a -------------------------------------------------------------------------------

    def track(self, job, child):
        with job.lock:
            job.children.append(child)
        with self.lock:
            self.memory['children'] = (
                self.memory['children']
                + [{'pid': child.proc.pid, 'argv': child.argv}]
            )[-4:]
            self.save()

    @logged_step('signin')
    def signin_step(self, job, write=None):
        """`darkbloom login` (§4): the code and approve address from its output; success is
        "Account linked successfully!" or "Already logged in". Never the auth endpoints, never
        the token. `write(**changes)`: where the step's progress goes (setup's own step list by
        default; "Sign in to Darkbloom" keeps its own record, relogin_signin)."""
        write = write or (lambda **changes: self.step('signin', **changes))
        if os.path.isfile(str(self.base / 'auth_token')):
            write(status='skipped', detail='This Mac is already signed in.')
            return
        write(
            status='active',
            detail='Opening your browser. Approve this Mac there; BloomGauge never sees your password.',
            code=None,
            url=None,
        )

        holder = {}

        started, wall = time.monotonic(), self.clock()

        def on_line(line):
            child = holder.get('child')
            parsed = parse_login(child.output() if child is not None else line)
            changes = {}
            if parsed['code']:
                changes['code'] = parsed['code']
            if parsed['url']:
                changes['url'] = parsed['url']
            if parsed['expiresMinutes']:
                changes['expiresAt'] = round(wall + parsed['expiresMinutes'] * 60)
                holder['deadline'] = started + (parsed['expiresMinutes'] + 1) * 60
            elif parsed['code']:
                # The "(expires in N minutes)" line ends only at the next newline; Darkbloom's
                # device codes last CODE_MINUTES.
                changes['expiresAt'] = round(wall + CODE_MINUTES * 60)
            if changes:
                changes['detail'] = 'Approve this Mac in your browser. Code: %s' % (
                    parsed['code'] or '…'
                )
                write(**changes)

        child = Child(self.popen, [self.binary, 'login'], on_line)
        holder['child'] = child
        self.track(job, child)
        # The code arrives only at Darkbloom's first poll; never give up before its expiry.
        holder.setdefault('deadline', started + LOGIN_SECONDS)
        try:
            while child.poll() is None:
                self.checkpoint(job)
                if time.monotonic() > max(holder['deadline'], started + LOGIN_SECONDS):
                    child.stop()
                    break
                job.cancel.wait(self.poll_seconds)
        except Stopped:
            child.stop()
            raise
        code = child.finish()
        parsed = parse_login(child.output(), code)
        linked = os.path.isfile(str(self.base / 'auth_token'))
        if parsed['status'] == 'linked' or (code == 0 and linked):
            # The one-time code is spent: it isn't kept.
            write(
                status='done',
                detail='Signed in. This Mac is linked to your account.',
                code=None,
                url=None,
                expiresAt=None,
            )
            return
        if parsed['status'] == 'expired' or (
            parsed['status'] in ('waiting', 'failed') and child.stopped_by_us
        ):
            raise StepFailed(
                'signin', 'expired', 'The code expired. Get a new code to try again.'
            )
        if parsed['status'] == 'denied':
            raise StepFailed(
                'signin',
                'denied',
                'The sign-in was not approved (%s). Try again.' % parsed['error']
                if parsed['error']
                else 'The sign-in was not approved. Try again.',
            )
        if parsed['status'] == 'unreachable':
            raise StepFailed(
                'signin',
                'unreachable',
                'Darkbloom couldn’t reach its server. Check the internet connection, then get a new code.',
            )
        raise StepFailed(
            'signin',
            'failed',
            parsed['error'] or 'Signing in didn’t finish. Try again.',
        )

    # step 2b -------------------------------------------------------------------------------

    def download_step(self, job, model, report=None):
        """`darkbloom models download <id>` (§5). Progress is on-disk bytes ÷ the catalog's
        total_size_bytes (shard lines as the fallback); it resumes from .part files. `report`:
        where progress goes (default setup's 'download' step; the Manager card's own record)."""
        put = report or (lambda save=True, **changes: self.step('download', save=save, **changes))
        rows = self.local_models(wait=True, force=True)
        if rows is None:
            raise StepFailed('download', 'models', 'Darkbloom’s model list could not be read.')
        if model in rows:
            put(status='skipped', detail='The model is already on this Mac.')
            return
        offered, catalog = self.offered()
        row = next((r for r in offered if r['id'] == model), None)
        spec = next(
            (r for r in (catalog or []) if isinstance(r, dict) and r.get('id') == model), None
        )
        if row is None or spec is None:
            raise StepFailed('download', 'model', 'This model is no longer offered for this Mac.')
        total = row['totalBytes']
        folders = [self.cache_dir() / name for name in model_dir_names(spec)]
        have = max([dir_bytes(f) for f in folders if f.is_dir()] or [0])
        checks = requirements(self.machine(), max(0, total - have) / 1e9)
        if checks['blocker'] == 'disk':
            raise StepFailed(
                'download',
                'disk',
                'Free up %s GB of disk space, then try again.' % checks['disk']['needGB'],
            )
        fallback = {'fraction': None}

        def on_line(line):
            fraction = shard_fraction(line)
            if fraction is not None:
                fallback['fraction'] = fraction

        put(
            status='active',
            detail='Downloading %s (%s GB).' % (row['name'], row['sizeGB']),
            totalBytes=total,
            progress=0,
        )
        child = Child(self.popen, [self.binary, 'models', 'download', model], on_line)
        self.track(job, child)
        samples = []
        last, last_change = None, time.monotonic()
        cache_bytes, cache_at = None, 0.0
        try:
            while child.poll() is None:
                self.checkpoint(job)
                now = time.monotonic()
                have = max([dir_bytes(f) for f in folders if f.is_dir()] or [0])
                if now - cache_at >= CACHE_CHECK_SECONDS:
                    cache = self.cache_dir()
                    cache_bytes = dir_bytes(cache) if cache.is_dir() else None
                    cache_at = now
                activity = (have, child.count, cache_bytes)
                if activity != last:
                    last, last_change = activity, now
                elif now - last_change > DOWNLOAD_STALL_SECONDS:
                    child.stop()
                    raise StepFailed(
                        'download',
                        'stalled',
                        'The download stopped making progress. Try again; it continues where it left off.',
                    )
                samples.append((now, have))
                while samples and now - samples[0][0] > 60:
                    samples.pop(0)
                progress = have / total if have > 0 else (fallback['fraction'] or 0)
                changes = {'bytes': int(have), 'progress': round(min(0.99, progress), 3)}
                if len(samples) > 1 and samples[-1][0] - samples[0][0] >= 5:
                    rate = (samples[-1][1] - samples[0][1]) / (samples[-1][0] - samples[0][0])
                    if rate > 0:
                        changes['rateBytesPerSecond'] = int(rate)
                        changes['etaSeconds'] = int(max(0, total - have) / rate)
                        with self.lock:
                            self.memory['rate'] = rate
                put(save=False, **changes)
                self.save(force=False)
                job.cancel.wait(self.poll_seconds)
        except Stopped:
            child.stop()
            raise
        code = child.finish()
        rows = self.local_models(wait=True, force=True)
        if code == 0 and rows is not None and model in rows:
            put(
                status='done', detail='%s is on this Mac.' % row['name'], progress=1
            )
            return
        raise StepFailed(
            'download',
            'failed',
            last_line(child.output(), self.home)
            or 'The model download didn’t finish. Try again; it continues where it left off.',
        )

    # step 3 --------------------------------------------------------------------------------

    def apply_keep_loaded(self, job, choices, seen, first_start=True):
        """Keep my model loaded, as ticked on the setup screen, through Guardian's own paths
        (BK Guardian, Sep 30): on a brand-new install it is already on by default; otherwise
        the card's own on or off action (/api/optimizer/control's 'keep-loaded'). Before the
        first start, Optimizer.keep_loaded_first_start() writes the waiting change now, so that
        start reads it and no restart is needed. Never --idle-timeout. `first_start`: False on
        a Mac that already serves (the setting's own restart rules apply there)."""
        o = self.o
        keep = getattr(o, 'keep_loaded', None) if o is not None else None
        if keep is None:
            self.step('keepLoaded', status='skipped')  # the public build: no such setting
            return
        want = bool(choices.get('keepLoaded'))
        with o.lock:
            enabled = keep.memory.get('enabled') is True
        if want != enabled:
            self.step(
                'keepLoaded',
                status='active',
                detail='Turning on Keep my model loaded.' if want else 'Leaving Keep my model loaded off.',
            )
            data = {'action': 'keep-loaded', 'requestId': str(uuid.uuid4()), 'enabled': want}
            control = getattr(o, 'automatic_control', None)
            try:
                if control is not None:
                    with control_log.by('setup'):
                        control.action(data, 'mac')  # exactly the card's toggle
                else:
                    keep.action(data, 'mac')
            except ValueError as error:
                log.warning('Darkbloom setup: Keep my model loaded not changed (%s)', error)
        if want and first_start:
            self.checkpoint(job)
            o.keep_loaded_first_start()  # waits for the write (bounded); never raises
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            applier = getattr(keep, 'applier', None)
            if applier is None or not applier.is_alive():
                break
            self.checkpoint(job)
            applier.join(timeout=self.poll_seconds)
        with o.lock:
            on = keep.memory.get('enabled') is True
            written = keep.memory.get('changedAt') is not None
            result = copy.deepcopy(keep.memory.get('result') or {})
        if not want:
            self.step('keepLoaded', status='skipped', detail='Keep my model loaded is off.')
        elif on and (written or not first_start):
            self.step('keepLoaded', status='done', detail='Keep my model loaded is on.')
        else:
            # Not a reason to stop setup: Guardian keeps the setting and says why.
            self.step(
                'keepLoaded',
                status='skipped',
                detail=result.get('detail')
                or 'Keep my model loaded could not be turned on yet. BloomGauge tries again later.',
            )

    # step 4 --------------------------------------------------------------------------------

    def autopilot_state(self):
        """autopilot.state() for this Mac: daemon-state (maybe stale), provider.toml (the
        launch agent's --config when the optimizer can read it) and the version setup installed."""
        options = ()
        reader = getattr(self.o, 'config_options', None)
        if callable(reader):
            try:
                options = reader()
            except Exception:
                options = ()
        with self.lock:
            version = self.memory.get('installedVersion')
        return autopilot.state(self.daemon_state(), self.home, options, version=version)

    def start_command(self, model):
        """(argv, timeout, enrolled) for the start step. Enrolled in Darkbloom Autopilot (any
        phase; with no daemon-state and no known version, provider.toml's consent decides):
        - the launch agent installed: `darkbloom restart` (same plist, config and enrollment);
        - no launch agent, 0.9.15: a plain `darkbloom start` (it refuses `start --model` while
          enrolled, and re-verifies the enrolled models);
        - no launch agent, 0.9.16 or later (or unknown): `start --model <saved selection>`. A
          bare non-interactive start selects nothing there ("No models selected."), while this
          keeps the enrollment (only the startup models and the revision change). It is the one
          exception to "no model command while enrolled": setup's own start of a stopped Mac,
          after the user's consent, never automatic, never --no-autopilot or --force.
        A fresh Mac: `darkbloom start --model <id>`. Raises StepFailed on a live 0.9.15 (it takes
        no commands) or while an Autopilot command runs."""
        st = self.autopilot_state()
        refused = autopilot.refusal(st, model_change=False)
        if refused is not None:
            raise StepFailed('start', refused.code, str(refused))
        version = autopilot.version_tuple(st.get('version') or '')
        if not start_enrolled(st):
            return [str(self.binary), 'start', '--model', model], START_SECONDS, False
        plist = self.home / 'Library/LaunchAgents' / (LABEL + '.plist')
        if os.path.isfile(str(plist)):
            return [str(self.binary), 'restart'], RESTART_SECONDS, True
        if version == autopilot.AUTOPILOT_VERSION:
            return [str(self.binary), 'start'], ENROLLED_START_SECONDS, True
        saved = [m for m in st.get('savedSelection') or [] if model_id_ok(m)] or [model]
        argv = [str(self.binary), 'start', *[flag for m in saved for flag in ('--model', m)]]
        if autopilot.unsafe_argv(argv):
            raise StepFailed('start', 'failed', 'Darkbloom could not be started. Try again.')
        return argv, ENROLLED_START_SECONDS, True

    @logged_step('start')
    def start_step(self, job, model):
        """`darkbloom start --model <id>` (§5), only after the consent; never a restart of a
        running provider (§10). Success: exit 0 and "Provider started as background service.".
        Enrolled in Darkbloom Autopilot: `darkbloom restart` (or a plain start), exit 0
        (start_command)."""
        seen = self.observe(wait=True)
        if seen['running']:
            self.step('start', status='skipped', detail='Darkbloom is already running.')
            return
        rows = self.local_models(wait=True, force=True)
        if not model_id_ok(model) or rows is None or model not in rows:
            raise StepFailed('start', 'model', 'The model isn’t on this Mac yet. Try again.')
        self.step('start', status='active', detail='Starting Darkbloom.')
        o = self.o
        with self.command_lock(job, 'start'):
            self.checkpoint(job)
            guard = getattr(o, 'update_guard', None)
            if guard is not None and guard.active():
                raise StepFailed(
                    'start', 'update', 'BloomGauge is installing an update. Try again after it.'
                )
            if self.observe(wait=True)['running']:
                self.step('start', status='skipped', detail='Darkbloom is already running.')
                return
            argv, timeout, enrolled = self.start_command(model)
            if enrolled:
                self.step(
                    'start',
                    status='active',
                    detail='Starting Darkbloom as it is set up, with Darkbloom Autopilot on.',
                )
            if o is not None:
                o.note_command(argv[1], None if enrolled else model)
                o.guardian_check(
                    'provider.start',
                    'manual',
                    'Setting up Darkbloom.',
                    target=model,
                    record=True,
                    action='start',
                )
            try:
                result = self.runner(
                    argv,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    check=False,
                    env=child_env(),
                )
            except subprocess.TimeoutExpired:
                raise StepFailed('start', 'timeout', 'Darkbloom took too long to start. Try again.')
            except (OSError, subprocess.SubprocessError):
                raise StepFailed('start', 'failed', 'Darkbloom could not be started. Try again.')
        if result.returncode != 0 or (not enrolled and STARTED not in (result.stdout or '')):
            # Darkbloom's own refusal (Autopilot, 0.9.15's decode bug): our words, not its text.
            refused = autopilot.classified(result.stderr, self.autopilot_state())
            if result.returncode != 0 and refused is not None:
                raise StepFailed('start', refused.code, str(refused))
            raise StepFailed(
                'start',
                'failed',
                error_line(result, self.home) or 'Darkbloom could not be started. Try again.',
            )
        with self.lock:
            self.local['at'] = 0
        self.step('start', status='done', detail='Darkbloom is running.')

    # step 5 --------------------------------------------------------------------------------

    def handoff(self, job, choices, model):
        """Waiting for Darkbloom to approve this Mac (it checks at 1, 5, then every 10 min),
        then, once it is approved and serving, the Manager goes on (pre-ticked, Andrew Sep 30;
        not when the user unticked it) with its normal allowed set (manager_on). The step
        list reads approval from disk."""
        owner = self.manager_owner
        if owner is not None:
            self.handoff_owner(job, owner, choices.get('manager') is True)
            return
        if choices.get('manager') is not True or self.o is None:
            self.step('manager', status='skipped')  # only an explicit tick turns it on
            return
        control = getattr(self.o, 'automatic_control', None)
        if control is None:
            self.step('manager', status='skipped')
            return
        job.phase = 'handoff'
        self.step(
            'manager',
            status='waiting',
            detail='The Manager turns on once Darkbloom approves this Mac.',
        )
        deadline = time.monotonic() + HANDOFF_SECONDS
        last_error = None
        while time.monotonic() < deadline:
            self.checkpoint(job)
            with self.o.lock:
                mode = self.o.state.get('mode')
            if mode == 'demand':
                self.step('manager', status='done', detail='The Manager is on.')
                return
            seen = self.observe(wait=False)
            if seen['approved'] and seen['serving']:  # approved and serving a model
                try:
                    view = control.snapshot()
                    automatic = view.get('automatic') or {}
                    if automatic.get('mode') == 'on' or automatic.get('phase') == 'waiting':
                        self.step('manager', status='done', detail='The Manager is on.')
                        return
                    if automatic.get('canEnable'):
                        with control_log.by('setup'):
                            control.action(manager_on(view), 'mac')
                        self.step('manager', status='done', detail='The Manager is on.')
                        return
                except (ValueError, KeyError, TypeError) as error:
                    last_error = str(error)
            self.wait(job, self.handoff_poll)
        self.step(
            'manager',
            status='skipped',
            detail=(last_error or 'Darkbloom hasn’t approved this Mac yet.')
            + ' Turn the Manager on in Models when it’s ready.',
        )

    def handoff_owner(self, job, owner, wanted):
        """The Manager line through its one owner (setup_manager.py): this consent's tick is
        the person's latest choice; the owner turns the Manager on at the first serve (or now,
        on a Mac that serves already) and steps aside if they choose a mode in Optimizer
        first. This only waits for it, so the step list can show it."""
        seen = self.observe(wait=False)
        # 'now' only for a Mac Darkbloom already approved and that serves (keep-earning);
        # a Mac setup just started waits for its first serve.
        serving = bool(seen['approved'] and seen['serving'])
        owner.choose(wanted, serving, self.clock(), again=True)
        if not wanted:
            self.step('manager', status='skipped')
            return
        job.phase = 'handoff'
        self.step(
            'manager',
            status='waiting',
            detail='The Manager turns on once Darkbloom approves this Mac.',
        )
        deadline = time.monotonic() + HANDOFF_SECONDS
        while time.monotonic() < deadline:
            self.checkpoint(job)
            status = owner.status()
            with self.o.lock:
                mode = self.o.state.get('mode')
            if status == 'sent' or mode == 'demand':
                self.step('manager', status='done', detail='The Manager is on.')
                return
            if status in ('superseded', 'declined', None):
                self.step(
                    'manager',
                    status='skipped',
                    detail='You chose how models are picked in Models, so setup left it as you set it.'
                    if status == 'superseded'
                    else None,
                )
                return
            self.wait(job, self.handoff_poll)
        self.step(
            'manager',
            status='skipped',
            detail='Darkbloom hasn’t approved this Mac yet. The Manager turns on when it does.',
        )

    # -- "Sign in to Darkbloom" on an existing install (Andrew, Oct 1) -----------------------
    #
    # A Mac that served before has no setup card, so a login that went missing or expired
    # (Darkbloom 0.9.15's rollback churn signed one user out) had no in-app way back. The
    # Earnings notice's "Sign in to Darkbloom" runs setup's own sign-in step (signin_step: the
    # same `darkbloom login`, code shown here, browser approval, timeouts), then gives Darkbloom
    # the new login: it reads its login only when it starts (StartCommand+Modes.swift).
    # `darkbloom login` won't sign in over an existing login ("Already logged in"), so an
    # expired one is signed out first with `darkbloom logout`, and only after one fresh
    # earnings request shows Darkbloom still refuses it (collector.check_login). Mac only.

    def login_state(self):
        """'missing', 'expired' or None: the collector's earnings error, against the login file
        now (existence only): an expired login signed out since counts as missing, and a
        missing one that appeared since as none (the collector picks it up within seconds)."""
        try:
            problem = login_problem(self.login_error())
        except Exception:
            problem = None
        linked = os.path.isfile(str(self.base / 'auth_token'))
        if problem == 'missing' and linked:
            return None
        if problem == 'expired' and not linked:
            return 'missing'
        return problem

    def relogin_refusal(self, problem, run):
        """Why "Sign in to Darkbloom" isn't offered now (plain words), else None. `run`: the
        latest run, whose restart can be tried again after it signed in."""
        retry = bool(run and run.get('retry'))
        if problem is None and not retry:
            return 'Darkbloom is signed in on this Mac.'
        installed = self.installed()
        if installed == 'absent':
            return 'Darkbloom isn’t installed on this Mac. Set it up on Overview.'
        if installed == 'checking':
            return 'Checking Darkbloom on this Mac. Try again in a moment.'
        if installed != 'verified':
            return (
                'Darkbloom on this Mac isn’t signed the way BloomGauge expects (for example a '
                'developer build), so BloomGauge doesn’t run it. Sign in with Darkbloom itself.'
            )
        return None

    def relogin_view(self, private=True, preview=False):
        """GET /api/darkbloom-setup/signin: 'login' ('missing', 'expired' or None), 'offer' (the
        button), 'reason' (why not, in plain words), 'running' and 'run', the latest run:
        status ('working', 'done', 'failed', 'stopped'), step (SIGNIN_STEPS), detail, the code
        and approve address while it waits for the browser, outcome and retry. Without the
        window's session cookie the code and address are left out (as in state())."""
        problem = self.login_state()
        with self.lock:
            run = copy.deepcopy(self.relogin)
            job = self.job
            running = job is not None and job.thread is not None and job.thread.is_alive()
            kind = job.kind if running else None
        reason = None
        if preview:
            reason = 'Setup preview: nothing runs through Darkbloom.'
        elif kind in ('setup', 'remove'):
            reason = 'Darkbloom setup is running. Try again after it finishes.'
        elif kind == 'download':
            reason = 'A model is downloading. Try again after it finishes.'
        elif kind != 'signin':
            reason = self.relogin_refusal(problem, run)
        if run and not private:
            for key in ('code', 'url'):
                run[key] = None
        return {
            'login': problem,
            'offer': kind is None and reason is None,
            'reason': reason,
            'running': kind == 'signin',
            'run': run,
            'at': self.clock(),
        }

    def optimizer_busy(self):
        """Why no Darkbloom command may go out now (manual_selection.busy_state's words: an
        update, a switch or a Guardian repair under way, a warm-up, a command), else None."""
        o = self.o
        if o is None:
            return None
        selection = getattr(o, 'manual_selection', None)
        if selection is not None:
            try:
                with o.lock:
                    return selection.busy_state(o.state)[1]
            except Exception:
                log.exception('Sign in to Darkbloom: busy check failed')
        guard = getattr(o, 'update_guard', None)
        if guard is not None and guard.active():
            return 'BloomGauge is preparing an update. Try again after it finishes.'
        lock = getattr(o, 'command_lock', None)
        if lock is not None and lock.locked():
            return 'BloomGauge is finishing a Darkbloom command. Try again in a few seconds.'
        with o.lock:
            pending = (getattr(o, 'state', None) or {}).get('pending')
        if pending:
            return 'BloomGauge is changing models. Try again when it finishes.'
        return None

    def relogin_action(self, data):
        """POST /api/darkbloom-setup/signin: {'action': 'start' | 'cancel', 'requestId'}. Start:
        refused (Busy, nothing sent) while setup, a BloomGauge command or a Guardian repair
        runs; cancel stops a sign-in still waiting for the browser."""
        if (
            not isinstance(data, dict)
            or data.get('action') not in ('start', 'cancel')
            or set(data) != {'action', 'requestId'}
        ):
            raise ValueError('Refresh BloomGauge and try again.')
        request_id, repeated = self.receipt(data)
        if repeated:
            return self.relogin_view()
        with self.lock:
            job = self.job
            run = copy.deepcopy(self.relogin)
        if data['action'] == 'cancel':
            if self.busy() and job.kind == 'signin':
                job.stop()
            self.remember(request_id, data)
            self.save()
            return self.relogin_view()
        if self.busy():
            raise Busy(
                'Signing in to Darkbloom is already under way.'
                if job.kind == 'signin'
                else 'Darkbloom setup is running. Try again after it finishes.'
            )
        problem = self.login_state()
        reason = self.relogin_refusal(problem, run)
        if reason is None and self.installed(wait=True) != 'verified':
            reason = self.relogin_refusal(problem, run)  # the signature changed meanwhile
        if reason:
            raise ValueError(reason)
        busy = self.optimizer_busy()
        if busy:
            raise Busy(busy)
        retry = problem is None and bool((run or {}).get('retry'))
        with self.lock:  # reentrant: begin() takes it too, so no second job slips in between
            if self.busy():
                raise Busy('Signing in to Darkbloom is already under way.')
            self.relogin = {
                'id': request_id,
                'status': 'working',
                'step': 'restart' if retry else None,
                'detail': 'Starting…',
                'login': problem,
                'signedIn': retry,  # only the restart is tried again
                'retry': False,
                'outcome': None,
                'error': None,
                'code': None,
                'url': None,
                'expiresAt': None,
                'startedAt': self.clock(),
                'endedAt': None,
            }
            self.remember(request_id, data)
            self.save()
            self.begin('signin', request_id)
        log.info('Sign in to Darkbloom: started (%s)', 'restart only' if retry else problem)
        return self.relogin_view()

    def relogin_update(self, **changes):
        with self.lock:
            if self.relogin is not None:
                self.relogin.update(changes)

    def relogin_signin(self, **changes):
        """signin_step's writer here: the same fields, in this run's own record (setup's step
        list is left as it is)."""
        status = changes.pop('status', None)
        if status == 'active':
            changes['step'] = 'signin'
        elif status in ('done', 'skipped'):
            changes.update(step='signed-in', code=None, url=None, expiresAt=None)
        self.relogin_update(**changes)

    def relogin_end(self, status, detail, outcome=None, error=None):
        with self.lock:
            run = self.relogin
            if run is None:
                return
            run.update(
                status=status,
                detail=detail,
                outcome=outcome,
                error=error,
                code=None,
                url=None,
                expiresAt=None,
                endedAt=self.clock(),
                # Signed in, but Darkbloom didn't get the new login: Try again restarts it.
                retry=bool(status == 'failed' and run.get('signedIn')),
            )
        log.info('Sign in to Darkbloom: %s (%s)', status, outcome or error)

    # -- one more model, from the Manager card ----------------------------------------------

    def fetch_view(self):
        """GET /api/darkbloom-setup/download: 'running' and 'run', the latest one-model download
        (model, name, status 'working' | 'done' | 'failed' | 'stopped', detail, bytes,
        totalBytes, progress, etaSeconds, error), and 'reason' when none can start now."""
        with self.lock:
            run = copy.deepcopy(self.model_fetch)
            job = self.job
            running = job is not None and job.thread is not None and job.thread.is_alive()
            kind = job.kind if running else None
        reason = None
        if kind in ('setup', 'remove', 'signin'):
            reason = 'Darkbloom setup is running. Try again after it finishes.'
        return {'running': kind == 'download', 'run': run, 'reason': reason, 'at': self.clock()}

    def fetch_action(self, data):
        """POST /api/darkbloom-setup/download: {'action': 'start', 'requestId', 'model'} or
        {'action': 'cancel', 'requestId'}. One model at a time, never during setup, removal or a
        sign-in (Busy); a model this Mac can't serve is refused by download_step itself."""
        if not isinstance(data, dict) or data.get('action') not in ('start', 'cancel'):
            raise ValueError('Refresh BloomGauge and try again.')
        allowed = (
            {'action', 'requestId', 'model'}
            if data['action'] == 'start'
            else {'action', 'requestId'}
        )
        if set(data) != allowed:
            raise ValueError('Refresh BloomGauge and try again.')
        request_id, repeated = self.receipt(data)
        if repeated:
            return self.fetch_view()
        with self.lock:
            job = self.job
        if data['action'] == 'cancel':
            if self.busy() and job.kind == 'download':
                job.stop()
            self.remember(request_id, data)
            self.save()
            return self.fetch_view()
        model = data['model']
        if not model_id_ok(model):
            raise ValueError('Choose one of the models this Mac can serve.')
        if self.busy():
            raise Busy(
                'A model is already downloading. Try again after it finishes.'
                if job.kind == 'download'
                else 'Darkbloom setup is running. Try again after it finishes.'
            )
        if self.installed(wait=True) != 'verified':
            raise ValueError('Set up Darkbloom on this Mac first.')
        offered, _ = self.offered()
        row = next((r for r in offered if r['id'] == model), None)
        if row is None:
            raise ValueError('This model isn’t offered for this Mac.')
        with self.lock:  # reentrant: begin() takes it too, so no second job slips in between
            if self.busy():
                raise Busy('A model is already downloading. Try again after it finishes.')
            self.model_fetch = {
                'id': request_id,
                'model': model,
                'name': row['name'],
                'status': 'working',
                'detail': 'Starting…',
                'bytes': 0,
                'totalBytes': row['totalBytes'],
                'progress': 0,
                'etaSeconds': None,
                'error': None,
                'startedAt': self.clock(),
                'endedAt': None,
            }
            self.remember(request_id, data)
            self.save()
            self.begin('download', request_id, model)
        log.info('Model download: started (%s)', model)
        return self.fetch_view()

    def fetch_report(self, save=True, **changes):
        """download_step's writer here: the same fields, in this run's own record."""
        status = changes.pop('status', None)
        changes.pop('startedAt', None)
        if status == 'skipped':
            changes['progress'] = 1
        for transient in ('rateBytesPerSecond',):
            changes.pop(transient, None)
        with self.lock:
            if self.model_fetch is not None:
                self.model_fetch.update(changes)

    def fetch_end(self, status, detail, error=None):
        with self.lock:
            run = self.model_fetch
            if run is None:
                return
            run.update(status=status, detail=detail, error=error, etaSeconds=None)
            run['endedAt'] = self.clock()
            if status == 'done':
                run['progress'] = 1
        log.info('Model download: %s (%s)', status, error or detail)

    def run_fetch(self, job, model):
        try:
            self.download_step(job, model, report=self.fetch_report)
            with self.lock:
                name = (self.model_fetch or {}).get('name') or model
            self.fetch_end('done', '%s is on this Mac.' % name)
            o = self.o
            if o is not None and hasattr(o, 'next_discovery'):
                o.next_discovery = 0  # the Manager's model list picks it up on its next tick
        except Stopped:
            self.fetch_end('stopped', 'Stopped. Download again to continue where it left off.')
        except StepFailed as failed:
            self.fetch_end('failed', failed.detail, error=failed.code)
        except Exception:
            log.exception('Model download failed')
            self.fetch_end('failed', 'The download stopped unexpectedly. Try again.', 'unexpected')
        finally:
            job.stop()
            with self.lock:
                self.memory['children'] = []
                self.save()

    def run_signin(self, job):
        try:
            self.relogin_steps(job)
        except Stopped:
            with self.lock:
                signed = bool((self.relogin or {}).get('signedIn'))
            self.relogin_end(
                'stopped',
                'Stopped. Darkbloom uses the new login the next time it starts.'
                if signed
                else 'Stopped. Sign in to Darkbloom again when you’re ready.',
            )
        except StepFailed as failed:
            self.relogin_end('failed', failed.detail, error=failed.code)
        except Exception:
            log.exception('Sign in to Darkbloom failed')
            self.relogin_end(
                'failed', 'Signing in stopped unexpectedly. Try again.', error='unexpected'
            )
        finally:
            job.stop()
            with self.lock:
                self.memory['children'] = []
                self.save()

    def relogin_steps(self, job):
        with self.lock:
            retry = bool((self.relogin or {}).get('signedIn'))
        if not retry:
            if os.path.isfile(str(self.base / 'auth_token')):
                self.relogin_update(step='check', detail='Checking your Darkbloom login…')
                verdict = self.check_login()
                self.checkpoint(job)
                if verdict == 'ok':
                    self.relogin_end(
                        'done', 'Your Darkbloom login works again. Nothing to sign in.', 'working'
                    )
                    return
                if verdict == 'rejected':
                    self.signout_step(job)
                elif verdict != 'missing':
                    raise StepFailed(
                        'signin',
                        'unchecked',
                        'BloomGauge couldn’t reach Darkbloom to check your login, so it changed '
                        'nothing. Try again in a minute.',
                    )
            self.checkpoint(job)
            # Setup's own sign-in step: the same command, code, browser and timeouts.
            self.signin_step(job, write=self.relogin_signin)
            self.relogin_update(signedIn=True)
        self.provider_after_signin(job)

    @logged_step('signout')
    def signout_step(self, job):
        """`darkbloom logout` for a login Darkbloom refuses (it deletes only auth_token; a
        running Darkbloom keeps its own copy until it restarts)."""
        self.relogin_update(step='signout', detail='Signing the expired login out of Darkbloom…')
        with self.command_lock(job, 'signin'):
            self.checkpoint(job)
            try:
                self.runner(
                    [str(self.binary), 'logout'],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=CLI_SECONDS,
                    check=False,
                    env=child_env(),
                )
            except (OSError, subprocess.SubprocessError):
                pass  # the file decides
        if os.path.isfile(str(self.base / 'auth_token')):
            raise StepFailed(
                'signin',
                'signout',
                'Darkbloom couldn’t sign the expired login out, so nothing else was changed. '
                'Try again.',
            )

    def stopped_on_purpose(self):
        """You stopped Darkbloom and it stays stopped: your Stop in BloomGauge or Darkbloom's
        Pause (both run `darkbloom stop`, which disables its launch agent), or the off hours of
        its availability schedule (guardian_modes' own rules, when bundled). Without them: the
        launch agent disabled, or launchctl can't tell. Never a start against a stop."""
        o = self.o
        disabled = None
        reader = getattr(o, 'service_disabled', None)
        if callable(reader) and self.launchd_ok():
            try:
                disabled = reader()
            except Exception:
                disabled = None
        try:
            import guardian_modes
        except ImportError:
            guardian_modes = None
        if guardian_modes is not None and o is not None:
            try:
                options = getattr(o, 'config_options', lambda: ())()
                if guardian_modes.unavailable(self.home, list(options), self.clock()):
                    return True
                with o.lock:
                    settings = copy.deepcopy(getattr(o, 'state', None) or {})
                was = bool(guardian_modes.latest_inputs().get('stopped'))
                started = self.daemon_state().get('started_at')
                return bool(guardian_modes.user_stopped(settings, False, disabled, was, started))
            except Exception:
                log.exception('Sign in to Darkbloom: stop check failed')
        return disabled is not False

    def wait_for_quiet(self, job):
        """Waits (bounded) while a BloomGauge command, a Guardian repair or a Darkbloom
        Autopilot change runs, so the restart doesn't cut into it."""
        deadline = time.monotonic() + SIGNIN_WAIT_SECONDS
        while True:
            busy = self.optimizer_busy()
            if busy is None and self.autopilot_state().get('commandRunning'):
                busy = 'Darkbloom Autopilot is changing models.'
            if busy is None:
                return
            if time.monotonic() > deadline:
                raise StepFailed(
                    'signin',
                    'busy',
                    'Signed in, but BloomGauge or Darkbloom was still busy with another change, '
                    'so Darkbloom wasn’t restarted yet. Press Try again.',
                )
            self.relogin_update(
                step='wait',
                detail='Signed in. Waiting for another change to finish, then Darkbloom '
                'restarts with the new login.',
            )
            self.wait(job, self.handoff_poll)

    def provider_after_signin(self, job):
        """Darkbloom reads its login only when it starts. Running: restart it. Stopped: start it
        if this Mac is set up to serve (its launch agent, or it has served before), unless you
        stopped it. Enrolled in Darkbloom Autopilot: `darkbloom restart`
        (Optimizer.restart_service) when it runs or its launch agent is installed; stopped with
        no launch agent, setup's own start (start_command). Otherwise the model controls' path,
        `darkbloom start --model` with the launch agent's own selection and options
        (Optimizer.command), except when Darkbloom runs a list of three or more models
        (serves_list), every downloaded model by its own setting (serves_all: enabled_models =
        []), or the model controls can't read its settings: then `darkbloom restart`, which
        keeps the list. Never --force, never an autopilot flag."""
        o = self.o
        seen = self.observe(wait=True)
        if not seen['running']:
            if not (seen['plist'] or self.served()):
                self.relogin_end(
                    'done', 'Signed in. This Mac is linked to your Darkbloom account.', 'signed-in'
                )
                return
            if self.stopped_on_purpose():
                self.relogin_end(
                    'done',
                    'Signed in. You stopped Darkbloom, so BloomGauge left it stopped. It uses '
                    'the new login the next time it starts.',
                    'left-stopped',
                )
                return
            if not seen['plist'] and not start_enrolled(self.autopilot_state()):
                o = None  # no launch agent: no selection to start it with
        if o is None:
            self.relogin_end(
                'done',
                'Signed in. Darkbloom uses the new login the next time it starts.',
                'signed-in',
            )
            return
        self.wait_for_quiet(job)
        with self.command_lock(job, 'signin'):
            self.checkpoint(job)
            guard = getattr(o, 'update_guard', None)
            if guard is not None and guard.active():
                raise StepFailed(
                    'signin',
                    'update',
                    'Signed in, but BloomGauge is installing an update, so Darkbloom wasn’t '
                    'restarted. Press Try again after the update.',
                )
            seen = self.observe(wait=True)
            action = 'restart' if seen['running'] else 'start'
            if action == 'start' and self.stopped_on_purpose():  # you stopped it meanwhile
                self.relogin_end(
                    'done',
                    'Signed in. You stopped Darkbloom, so BloomGauge left it stopped. It uses '
                    'the new login the next time it starts.',
                    'left-stopped',
                )
                return
            self.relogin_update(
                step=action,
                detail='Signed in. Restarting Darkbloom so it uses the new login. If it is '
                'finishing a job, this can take a few minutes.'
                if action == 'restart'
                else 'Signed in. Starting Darkbloom with the new login.',
            )
            done = 'restarted' if action == 'restart' else 'started'
            st = self.autopilot_state()
            refused = autopilot.refusal(st, model_change=False)
            if refused is not None:
                raise StepFailed(
                    'signin',
                    refused.code,
                    'Signed in, but Darkbloom wasn’t %s: %s Press Try again later.'
                    % (done, str(refused)),
                )
            enrolled = start_enrolled(st)
            raw = self.daemon_state()
            try:
                if enrolled and (seen['running'] or seen['plist']):
                    # The same launch agent, config and enrollment (no --model).
                    o.guardian_check(
                        'provider.' + action, 'manual', 'Sign in to Darkbloom.',
                        raw=raw, record=True, action=action,
                    )  # fmt: skip
                    o.restart_service(
                        'darkbloom.signin',
                        'Sign in to Darkbloom: Darkbloom reads its new login when it starts',
                    )
                elif enrolled:
                    # Stopped, no launch agent: setup's own start (start_command).
                    o.guardian_check(
                        'provider.start', 'manual', 'Sign in to Darkbloom.',
                        raw=raw, record=True, action='start',
                    )  # fmt: skip
                    self.enrolled_start(st, raw)
                else:
                    try:
                        model, options, environment = o.read_options()
                    except (OSError, ValueError, KeyError, TypeError, IndexError):
                        model = None  # launch settings the model controls can't read
                    if model and (self.serves_list(options, raw) or self.serves_all(options)):
                        # `start --model` would shrink Darkbloom's own list of 3+ models to
                        # this one or two (MULTIMODEL-KEEP-EARNING), or turn "every downloaded
                        # model" (enabled_models = []) into a fixed list (B52): a plain restart
                        # keeps either.
                        model = None
                    o.guardian_check(
                        'provider.' + action, 'manual', 'Sign in to Darkbloom.',
                        target=model, raw=raw, record=True, action=action,
                    )  # fmt: skip
                    if model:
                        o.command(model, options, environment)
                    else:  # the launch agent as it is: `darkbloom restart`, no --model
                        o.restart_service(
                            'darkbloom.signin',
                            'Sign in to Darkbloom: Darkbloom reads its new login when it starts',
                        )
            except autopilot.REFUSED as error:
                raise StepFailed(
                    'signin',
                    error.code,
                    'Signed in, but Darkbloom wasn’t %s: %s Press Try again later.'
                    % (done, str(error)),
                )
            except subprocess.TimeoutExpired:
                raise StepFailed(
                    'signin',
                    'timeout',
                    'Signed in, but Darkbloom took too long to %s. Press Try again.' % action,
                )
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
                raise StepFailed(
                    'signin',
                    'failed',
                    'Signed in, but Darkbloom couldn’t be %s. Press Try again.' % done,
                )
        with self.lock:
            self.local['at'] = 0
        self.relogin_end('done', 'Signed in. Darkbloom %s with the new login.' % done, done)

    def serves_list(self, options, raw=None):
        """Darkbloom runs a list of three or more models (provider.toml's enabled_models, every
        downloaded model for an empty one, or the launch agent's --model picks), counted as
        written or as downloaded, whichever is more (manager.many_models for_commands, with the
        Optimizer's local model list and `raw`'s advertised models: manager.downloaded_models):
        `start --model` would replace it, models still downloading included. `options`: the
        launch options Optimizer.read_options returned (their --config names the provider.toml)."""
        import manager

        try:
            args = plistlib.loads(
                (self.home / 'Library/LaunchAgents' / (LABEL + '.plist')).read_bytes()
            ).get('ProgramArguments')
        except Exception:
            args = None
        args = args if isinstance(args, list) else list(options or [])
        downloaded = manager.downloaded_models(self.o, raw)
        return bool(manager.many_models(self.home, args, None, downloaded, for_commands=True))

    def serves_all(self, options):
        """Darkbloom serves every downloaded model by its own setting (provider.toml's
        enabled_models = [], or no list and no --model in the launch agent:
        manager.every_download): `start --model` would write those names into the list."""
        import manager

        try:
            args = plistlib.loads(
                (self.home / 'Library/LaunchAgents' / (LABEL + '.plist')).read_bytes()
            ).get('ProgramArguments')
        except Exception:
            args = None
        args = args if isinstance(args, list) else list(options or [])
        try:
            return manager.every_download(self.home, args)
        except Exception:
            return False

    @logged_step('enrolled-start')
    def enrolled_start(self, st, raw):
        """Setup's own start (start_command) for a stopped Mac enrolled in Autopilot with no
        launch agent: on 0.9.15 a plain `darkbloom start`, on 0.9.16 or later `start --model`
        with its saved selection (the enrollment stays). The fallback model: the last one
        Darkbloom served. Raises CalledProcessError on a non-zero exit, ValueError with nothing
        to start."""
        last = [m for m in (raw.get('advertised_models') or []) if model_id_ok(m)]
        saved = [m for m in st.get('savedSelection') or [] if model_id_ok(m)]
        model = (saved or last or [None])[0]
        try:
            argv, timeout, _ = self.start_command(model)
        except StepFailed as failed:
            raise ValueError(failed.detail) from None
        if any(not isinstance(a, str) for a in argv):
            raise ValueError('No saved model to start.')
        self.o.note_command(argv[1], None)
        result = self.runner(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=child_env(),
        )
        if result.returncode != 0:
            refused = autopilot.classified(result.stderr, self.autopilot_state())
            if refused is not None:
                raise refused
            raise subprocess.CalledProcessError(result.returncode, argv)

    # -- launch: cleanup and resume (§8) ------------------------------------------------

    def start(self):
        """At launch: remove old staging folders; resume a setup the user agreed to."""
        try:
            installer.cleanup_staging(self.home)
        except Exception:
            log.exception('Darkbloom setup: staging cleanup failed')
        self.reap_orphans()
        with self.lock:
            consent = self.memory['consent']
            job = self.memory['job'] or {}
        if (
            consent
            and job.get('kind') == 'setup'
            and job.get('status') in ('working', 'interrupted')
            and 0 <= self.clock() - consent['at'] < RESUME_SECONDS
        ):
            log.info('Darkbloom setup: resuming after a restart')
            self.begin('setup', job.get('id') or str(uuid.uuid4()))

    def reap_orphans(self):
        """A login or download BloomGauge started before it crashed: stop it (checked by its
        exact command line, never by a pid alone) so a resumed setup doesn't run two."""
        with self.lock:
            children = list(self.memory['children'])
            self.memory['children'] = []
        if not children:
            return  # nothing to do, nothing written
        for child in children:
            pid, argv = child.get('pid'), child.get('argv')
            if (
                not isinstance(pid, int)
                or pid <= 1
                or not isinstance(argv, list)
                or not argv
                or argv[0] != str(self.binary)
            ):
                continue
            try:
                result = self.runner(
                    ['/bin/ps', '-o', 'command=', '-p', str(pid)],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                continue
            if result.returncode == 0 and (result.stdout or '').strip() == ' '.join(argv):
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
        self.save()

    def close(self):
        with self.lock:
            job = self.job
        if job is not None:
            job.stop()

    # -- removal (§9) -------------------------------------------------------------------

    def model_folders(self):
        """Downloaded Darkbloom models in the Hugging Face cache, with sizes: only folders that
        belong to a catalog model, each with that model's id and Darkbloom's display name (the
        Remove screen shows "Gemma 4 26B · 15.6 GB")."""
        _, catalog = self.offered()
        owners = {}
        for row in catalog or []:
            for name in model_dir_names(row):
                owners.setdefault(name, row)
        cache = self.cache_dir()
        out = []
        for name in sorted(owners):
            path = cache / name
            if os.path.isdir(str(path)) and not os.path.islink(str(path)):
                row = owners[name]
                label = row.get('display_name')
                out.append(
                    {
                        'name': name,
                        'bytes': dir_bytes(path),
                        'model': row['id'],
                        'displayName': label.strip()
                        if isinstance(label, str)
                        and 0 < len(label.strip()) <= 80
                        and label.isprintable()
                        else None,
                    }
                )
        return out

    def removal_view(self):
        """GET /api/darkbloom-setup/remove: what Remove moves to the Trash."""
        self.ensure_catalog()
        seen = self.observe(wait=True)
        items = []
        for path in self.removal_paths():
            items.append(str(path).replace(str(self.home), '~', 1))
        with self.lock:
            removal = copy.deepcopy(self.memory['removal'])
        return {
            'installed': seen['installed'],
            'running': seen['running'],
            'linked': seen['linked'],
            'trash': items,
            'models': self.model_folders(),
            'last': removal,
        }

    def removal_paths(self):
        agents = self.home / 'Library/LaunchAgents'
        paths = [agents / (LABEL + '.plist'), agents / (WATCHDOG + '.plist'), self.base]
        return [p for p in paths if os.path.lexists(str(p))]

    def remove(self, data):
        """POST /api/darkbloom-setup/remove: {'action': 'remove', 'requestId', 'confirm': true,
        'models': [folder names from the removal view]}."""
        if (
            not isinstance(data, dict)
            or set(data) != {'action', 'requestId', 'confirm', 'models'}
            or data.get('action') != 'remove'
            or data.get('confirm') is not True
            or not isinstance(data.get('models'), list)
            or len(data['models']) > 64
            or any(not isinstance(m, str) for m in data['models'])
        ):
            raise ValueError('Confirm removing Darkbloom first.')
        request_id, repeated = self.receipt(data)
        if repeated:
            return self.removal_view()
        offered = {m['name'] for m in self.model_folders()}
        chosen = []
        for name in data['models']:
            if name not in offered or not MODEL_FOLDER.fullmatch(name):
                raise ValueError('Choose models from the list.')
            chosen.append(name)
        with self.lock:
            job = self.job
        if self.busy() and job.kind == 'setup' and job.phase == 'handoff':
            job.stop()  # only the Manager's wait for approval was left
            job.thread.join(timeout=10)
        if self.busy():
            raise ValueError('Stop setup first, then remove Darkbloom.')
        self.remember(request_id, data)
        self.begin('remove', request_id, target=sorted(set(chosen)))
        return self.removal_view()

    def trash(self, path):
        """Move one guarded path to the Trash with macOS's own Trash (NSFileManager, the same as
        Finder's Move to Trash, no Automation permission). Never deletes."""
        if not self.trashable(path):
            raise ValueError('refused')
        result = self.runner(
            ['/usr/bin/osascript', '-l', 'JavaScript', '-e', TRASH_JXA, str(path)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=TRASH_SECONDS,
            check=False,
            env=child_env(),
        )
        return result.returncode == 0 and not os.path.lexists(str(path))

    def trashable(self, path):
        """Only these, never built from an empty value: ~/.darkbloom, Darkbloom's two launch
        agents, and model folders directly in the Hugging Face cache."""
        if not installer.home_ok(self.home) or not isinstance(path, pathlib.Path):
            return False
        if not path.is_absolute() or '..' in path.parts or not os.path.lexists(str(path)):
            return False
        agents = self.home / 'Library/LaunchAgents'
        allowed = {
            str(self.base),
            str(agents / (LABEL + '.plist')),
            str(agents / (WATCHDOG + '.plist')),
        }
        if str(path) in allowed:
            return str(path) != str(self.base) or (
                os.path.isdir(str(path)) and not os.path.islink(str(path))
            )
        cache = self.cache_dir()
        return (
            str(cache).startswith(str(self.home / '.cache') + os.sep)
            and str(path.parent) == str(cache)
            and MODEL_FOLDER.fullmatch(path.name) is not None
            and str(cache).startswith(str(self.home) + os.sep)
        )

    @logged_step('remove')
    def run_remove(self, job, models):
        outcome, notes = 'done', []
        try:
            seen = self.observe(wait=True)
            verified = seen['installed'] == 'verified'
            # The model folders are found before ~/.darkbloom (and its models list) goes.
            model_paths = [self.cache_dir() / name for name in models]
            if verified and os.path.lexists(str(self.binary)):
                # 1. stop, 2. logout: only through a Darkbloom that verifies.
                for argv, timeout in (
                    ([str(self.binary), 'stop'], STOP_SECONDS),
                    ([str(self.binary), 'logout'], CLI_SECONDS),
                ):
                    self.checkpoint(job)
                    lock = getattr(self.o, 'command_lock', None)
                    if lock is not None and not lock.acquire(timeout=300):
                        notes.append('darkbloom %s skipped: another command was running' % argv[1])
                        continue
                    try:
                        result = self.runner(
                            argv,
                            stdin=subprocess.DEVNULL,
                            capture_output=True,
                            text=True,
                            timeout=timeout,
                            check=False,
                            env=child_env(),
                        )
                        if result.returncode != 0:
                            notes.append('darkbloom %s: %s' % (argv[1], error_line(result, self.home)))
                    except (OSError, subprocess.SubprocessError):
                        notes.append('darkbloom %s did not finish' % argv[1])
                    finally:
                        if lock is not None:
                            lock.release()
            elif seen['installed'] != 'absent':
                notes.append('Darkbloom could not be verified, so stop and logout were skipped.')
            if self.o is not None:
                try:
                    self.o.pause_internal('Darkbloom was removed from this Mac.')
                except Exception:
                    log.exception('Darkbloom removal: pausing automatic control failed')
            # 3. launchctl bootout, both agents (only in the real user's own session).
            if self.launchd_ok():
                for label in (LABEL, WATCHDOG):
                    self.checkpoint(job)
                    try:
                        self.runner(
                            ['/bin/launchctl', 'bootout', 'gui/%d/%s' % (os.getuid(), label)],
                            stdin=subprocess.DEVNULL,
                            capture_output=True,
                            text=True,
                            timeout=LAUNCHCTL_SECONDS,
                            check=False,
                        )
                    except (OSError, subprocess.SubprocessError):
                        notes.append('launchctl bootout %s did not finish' % label)
            # 4. The plists and ~/.darkbloom to the Trash; then the chosen models.
            failed = []
            for path in self.removal_paths() + [p for p in model_paths if os.path.lexists(str(p))]:
                self.checkpoint(job)
                try:
                    if not self.trash(path):
                        failed.append(str(path).replace(str(self.home), '~', 1))
                except (ValueError, OSError, subprocess.SubprocessError):
                    failed.append(str(path).replace(str(self.home), '~', 1))
            if failed:
                outcome = 'failed'
                notes.append('Not moved to the Trash: ' + ', '.join(failed))
        except Stopped:
            outcome = 'stopped'
        except Exception:
            log.exception('Darkbloom removal failed')
            outcome = 'failed'
        finally:
            with self.lock:
                self.memory['removal'] = {'status': outcome, 'notes': notes[:6], 'at': self.clock()}
                if outcome == 'done':
                    self.memory.update(
                        consent=None,
                        steps={},
                        failure=None,
                        installedByUs=False,
                        installedVersion=None,
                        enclave=None,
                    )
                self.memory['job'] = {'id': job.id, 'kind': 'remove', 'status': outcome, 'at': self.clock()}
                self.signature = {'key': None, 'value': None, 'at': 0}
                self.local = {'rows': None, 'cache': None, 'at': 0}
                self.save()
            log.info('Darkbloom removal: %s', outcome)


# ---- the collector ------------------------------------------------------------------------


def attach(collector):
    """The collector's setup (None if it can't start: the rest of the app keeps running)."""
    try:
        return DarkbloomSetup(
            collector.history,
            collector.home,
            optimizer=collector.optimizer,
            hardware=lambda: dict(collector.hardware),
            hardware_class=collector.hardware_class,
            network_evidence=getattr(collector, 'network_evidence', None),
            manager_owner=getattr(collector, 'setup_manager', None),
            stop=collector.stop,
            login_error=getattr(collector, 'earnings_error_now', None),
            check_login=getattr(collector, 'check_login', None),
            served=getattr(getattr(collector, 'darkbloom_card', None), 'served', None),
        )
    except Exception:
        log.exception('Darkbloom setup is unavailable')
        return None


def _setup(handler):
    return getattr(handler.collector, 'darkbloom_setup', None)


def handle_get(handler, path):
    if path not in (STATE_PATH, CONSENT_PATH, REMOVE_PATH, SIGNIN_PATH, DOWNLOAD_PATH):
        return False
    setup = _setup(handler)
    if setup is None or handler.remote_view:
        handler.send_error(404)  # Mac-only, like the rest of setup
        return True
    try:
        if path == STATE_PATH:
            handler.respond_json(setup.state(private=handler.session_ok()))
        elif path == SIGNIN_PATH:
            handler.respond_json(
                setup.relogin_view(
                    private=handler.session_ok(), preview=bool(handler.setup_preview)
                )
            )
        elif path == CONSENT_PATH:
            handler.respond_json(setup.consent_view())
        elif path == DOWNLOAD_PATH:
            handler.respond_json(setup.fetch_view())
        else:
            handler.respond_json(setup.removal_view())
    except Exception:
        log.exception('Request failed: %s', path)
        handler.respond_json({'error': 'Darkbloom setup is unavailable.'}, 503)
    return True


def handle_post(handler):
    """POST routes. The collector has already checked the window's session cookie."""
    path = urlsplit(handler.path).path
    if path not in (STATE_PATH, REMOVE_PATH, SIGNIN_PATH, DOWNLOAD_PATH):
        return False
    setup = _setup(handler)
    action = {
        STATE_PATH: SETUP_ACTION,
        REMOVE_PATH: REMOVE_ACTION,
        SIGNIN_PATH: SIGNIN_ACTION,
        DOWNLOAD_PATH: DOWNLOAD_ACTION,
    }[path]
    if setup is None or handler.remote_view or handler.setup_preview:
        handler.send_error(403)
        return True
    origins = handler.headers.get_all('Origin', [])
    if (
        not handler.session_ok()
        or not handler.permitted()
        or len(origins) > 1
        or handler.headers.get_all('X-Bloom-Action', []) != [action]
    ):
        handler.send_error(403)
        return True
    try:
        data = handler.small_json(2048)
    except (ValueError, TypeError):
        handler.respond_json({'error': 'Invalid request.'}, 400)
        return True
    try:
        if path == STATE_PATH:
            result = setup.action(data)
        elif path == SIGNIN_PATH:
            result = setup.relogin_action(data)
        elif path == DOWNLOAD_PATH:
            result = setup.fetch_action(data)
        else:
            result = setup.remove(data)
        handler.respond_json(result)
    except Busy as error:  # nothing was sent; the page says what to wait for
        handler.respond_json({'error': str(error), 'code': 'busy'}, 409)
    except ValueError as error:
        handler.respond_json({'error': str(error)}, 400)
    except Exception:
        log.exception('Request failed: %s', path)
        handler.respond_json({'error': 'Darkbloom setup is unavailable.'}, 503)
    return True
