"""Fit advice for cold Macs (Guardian G10): why no model is loaded, and a model that fits.

About 30% of online Darkbloom Macs have no model loaded at any hour (245 public /v1/stats
snapshots, Sep 27-29: 24 GB 99%, 32 GB 81%, 36 GB 66%, 48 GB 34%, 64 GB 15%, 96 GB and up under
7%), mostly advertising a model too big to keep loaded, or unloaded after an idle hour. A cold Mac
earns no base reward: Darkbloom's reward snapshot needs a loaded model and memory pressure under
0.8 by its own metric, which counts loaded weights (d-inference machine_candidates.go
rewardSnapshotEligible; SystemMetrics.swift).

Memory, in Darkbloom's terms (ModelLoadAdmission.swift, UnifiedMemoryCap.swift; GB are GiB):
- A load needs the model's weights (Darkbloom's scanner estimate, files x 1.2) plus a headroom
  (activation reserve 5.5 GB, 3.5 for gpt-oss, and 1 GB of KV): `need`.
- Darkbloom holds back a reserve: max(provider.toml memory_reserve_gb [4], 10% of memory, 2).
- What a load can use: min(memory - MLX in use, free + inactive pages) - reserve. Darkbloom
  drops its own MLX buffer cache and measures again before it refuses a load.
Darkbloom 0.9.12 writes its own figures into daemon-state (#1206): capacity.load_usable_gb,
load_headroom_gb and free_for_load_gb; and every failed load leaves last_model_load_error
("Insufficient memory (X GB free, need Y GB) ..."). 0.9.14 computes them the same way (the
v0.9.12 and v0.9.14 sources of ProviderLoop+Capacity.swift and ModelLoadAdmission.swift are
identical; replace_budget has the formulas). free_for_load_gb credits the loaded model's memory
only when its snapshot had no work in flight and no retained MTP targets, so it is 0 on a loaded
Mac while busy and often while quiet too: a loaded Mac's budget is load_usable_gb plus the MLX
memory the switch frees, never free_for_load_gb alone (Sep 30). The app's own estimate is the
baseline (optimizer.memory_budget, the one the manager and the model controls use). The
figures (feature-detected) replace it only while they agree with it within AGREE_GB (Review
W2-B S3). When they
disagree, no fit is judged ('unknown', except too-big) and nothing is recommended ("Check memory
before switching"); a refusal's own numbers from this session's failed load always stand.
`budgetGB` is what a model could use on this Mac now, with whatever is loaded unloaded (as a
switch does); Darkbloom's figure is capped at what the Mac holds: memory - reserve - the MLX
memory that stays (a load evicts nothing; a switch unloads the loaded model).

Each downloaded, allowed model gets a fit verdict:
  fits          loads now with SPARE_GB to spare and keeps Darkbloom's memory pressure at or
                under PRESSURE_TARGET (the base reward needs it under PRESSURE_LIMIT)
  tight         loads now, but with little to spare or pressure close to the limit
  needs-memory  fits this Mac only with less else in memory (apps, file cache), or loads but
                pushes pressure to the limit, where the base reward stops
  too-big       more than this Mac can give a model even with no apps open (memory - reserve -
                MACOS_GB), or above the catalog's min_ram_gb

Why no model is loaded (`status.code`): 'too-big', 'needs-memory' (names the apps holding
memory, from `ps`), 'file-cache' (clearing macOS's file cache frees enough: the manager's one
credit, B38's cache_recovery.file_cache_credit, 80% of the measured cache on a fresh reading, and
cache_recovery.credit_fits's rule with the manager's memory headroom), 'idle-unloaded'
(points to Keep my model loaded when guardian_idle is present), 'not-loaded' (fits, but nothing
loaded it), 'load-failed' (another error), and the not-a-fit states 'not-running', 'drained',
'busy'. With a model loaded: 'warm', 'warm-pressure' (pressure at or over 0.8),
'gemma-mixed' (gemma advertised next to another model: it may earn less) or 'multi-model' (2+
models loaded with pressure at or over 0.7; after gemma-mixed and warm-pressure).

The recommendation: among downloaded, allowed single models (never a pair: gemma advertised with
another model earned about half as much and may not count as loaded), the one with the best 90%
lower bound of request pay per hour: this Mac's own history when it has one (manager.home_rates,
>= 3 days), else Macs like it serving the model alone (NetworkEvidence.dedicated_table over 24 h,
>= MIN_PROVIDERS providers), else the same chip with more memory (a weaker hint). The serving
model is kept unless another one beats its estimate even at its lower bound. "Try it" is the
manual switch the model controls already send (POST /api/model-control, action 'select'); this
module never runs a model command.

Read-only: daemon-state, the telemetry helper, `vm_stat`, `ps -axo rss=,comm=`, provider.toml and
the evidence tables. Served at GET /api/guardian/fit (view()). Guardian code is private:
collector.py imports this module optionally.

The view (VERSION 1; G8's "why am I not earning" screen reads it):
  {'version', 'at',
   'mac': {'cell', 'memoryGB', 'reserveGB', 'ceilingGB', 'budgetGB', 'budgetSource',
           'pressure', 'fileCacheGB', 'fileCacheCreditGB', 'darkbloomVersion', 'loadReadiness', 'autopilot',
           'baseReward': {'tierGB', 'usdPerDay'}, 'peers': {'at', 'providers', 'cold'} | None},
   'status': {'code', 'cold', 'title', 'detail', 'model', 'needGB', 'needSource', 'budgetGB',
              'shortGB' (need - budget), 'freeGB' (to quit or clear for it to fit),
              'loadError': {'model', 'message', 'at'} | None,
              'memoryUsers': [{'name', 'gb'}] | None,
              'fileCache': {'gb', 'creditGB', 'cleanup'} | None,
              'keepLoaded': {'available', 'enabled', 'state', 'policyMinutes', 'action'} | None},
   'models': [{'model', 'name', 'current', 'loaded', 'needGB', 'needSource', 'spareGB',
               'freeGB', 'pressureAfter', 'fit', 'fitReason', 'blocked',
               'requiresRuntimeVerification',
               'evidence': {'source': 'own'|'cell'|'neighbour'|'none', 'usdPerHour', 'low',
                            'providers', 'days', 'text'},
               'peers': {'providers', 'loaded'} | None}],   fits first, best first
   'recommendation': {'kind': 'keep'|'switch'|'free-memory'|'none', 'model', 'title',
                      'reasons': [str], 'tryIt': {'model', 'route', 'action', 'label'} | None,
                      'alternative': {'kind': 'free-memory'|'switch', 'model', 'freeGB', 'text',
                                      'tryIt'} | None, 'freeGB',
                      'download': [{'model', 'needGB'}], 'uncertain': bool}}
'uncertain' is True only while Darkbloom 0.9.12's figures and the app's estimate disagree (kind
'none', no tryIt or alternative, title "Check memory before switching"): the screen asks to check
memory instead of picking a model. Every other recommendation, 'none' included, has False.
'tryIt' is sent the way the model controls send a pick: POST /api/model-control with header
X-Bloom-Action: manual-model and the body lib/manual-control.ts manualRequest(state, model,
requestId) builds from GET /api/model-control ({'action': 'select', 'model', 'requestId',
'expectedProvider', 'expectedSession', 'verifyRuntime'}); that path rechecks everything before
it sends a command. keepLoaded's 'action' is guardian_idle's: POST /api/optimizer/control
(X-Bloom-Action: optimizer) with {'action': 'keep-loaded', 'enabled': true, 'requestId'}.
"""

import calendar
import copy
import logging
import math
import re
import subprocess
import threading
import time
from datetime import datetime

import bloom_log  # noqa: F401  (quiet until the app configures logging)
import excursions
import manager
import model_fit  # Darkbloom's load rule, the one copy (need, reserve, ceiling)
try:  # B38's one file-cache credit; an older cache_recovery without it counts no credit
    from cache_recovery import credit_fits, file_cache_credit
except ImportError:
    credit_fits = file_cache_credit = None
from demand_optimizer import policy as demand_policy
from model_combinations import members, selection_key
from network_evidence import MIN_PROVIDERS, WELL_PRICED
from optimizer import drained_idle, memory_budget
from provider_reporting import observed_models, preloading, state_fresh

log = logging.getLogger('bloom.guardian_fit')

VERSION = 1
GIB = 1073741824
# macOS itself with no apps open (kernel, WindowServer, system daemons): with Darkbloom's reserve,
# the part of memory no model can ever use. On 24 GB that leaves 16 GB (gpt-oss's 18 GB need
# never fits), on 32 GB 24 GB (gemma's ~24 GB only with nothing else open, and the catalog asks
# 36 GB for it anyway), on 48 GB about 39 GB (Darkbloom staff: keep ~23-24 GB free for gemma).
MACOS_GB = model_fit.MACOS_GB
# A model that loads with less than this to spare fails to load again after the next restart,
# update or idle unload once a browser grows; the manager's own margin (memoryHeadroomGB, 1 GB by
# default) applies when it is larger.
SPARE_GB = 2.0
PRESSURE_LIMIT = 0.8  # rewardSnapshotEligible: MemoryPressure < 0.8
PRESSURE_TARGET = 0.75  # what a recommended model may bring pressure to
# 'multi-model' (Oct 1): two or more models loaded (no gemma: 'gemma-mixed' says it) with
# Darkbloom's memory pressure at MULTI_PRESSURE or more. Memory only (BK Main, Oct 1: mixed
# serving still gets work, ~0.46x in-class for gemma).
MULTI_PRESSURE = 0.7
KV_GB = model_fit.KV_GB  # the KV a loaded model holds at least (Darkbloom's load headroom)
# Darkbloom 0.9.12's budget or headroom further than this from the app's own estimate: their
# meanings may differ from what this module assumes (about 6.5 GB off: Review W2-B S3).
AGREE_GB = 3.0
DISPUTED = 'Darkbloom’s memory figures and BloomGauge’s estimate don’t agree yet'
CATALOG_OVERHEAD = model_fit.SCANNER_FACTOR  # Darkbloom's scanner: estimated memory = files x 1.2
HARDWARE_SECONDS = 120  # telemetry readings older than this are not used for the estimate
STATE_SECONDS = 15  # daemon-state figures must be this fresh (the app's usual window)
VIEW_SECONDS = 5  # the view is cached this long (the UI may poll)
VM_SECONDS = 10
PS_SECONDS = 30
SETTINGS_SECONDS = 60  # provider.toml's reserve and idle policy are read again after this
PROBE_TIMEOUT_SECONDS = 3
TOP_USERS = 4  # apps named when memory is short
USER_MIN_GB = 0.25
EVIDENCE_HOURS = manager.NETWORK_HOME_HOURS
CELL_MIN_WINDOWS = manager.NETWORK_HOME_MIN_WINDOWS
TRY_ROUTE = '/api/model-control'  # the manual model controls' own write route
KEEP_LOADED_ROUTE = '/api/optimizer/control'  # guardian_idle's setting (action 'keep-loaded')
# `Insufficient memory (14.3 GB free, need 24.7 GB) ...`: ProviderLoop+ModelLoading.swift.
NUMBER = r'([0-9]+(?:\.[0-9]+)?)'
INSUFFICIENT = re.compile(
    r'insufficient memory \(\s*%s\s*gb free,\s*need\s*%s\s*gb' % (NUMBER, NUMBER), re.I
)
MEMORY_ERROR = re.compile(r'insufficient (memory|kv headroom)|out of memory|memory cap', re.I)
VM_FIELDS = {
    'Pages free': 'free',
    'Pages active': 'active',
    'Pages inactive': 'inactive',
    'Pages speculative': 'speculative',
    'Pages wired down': 'wired',
    'Pages occupied by compressor': 'compressor',
}
SYSTEM_PATHS = ('/System/', '/usr/', '/sbin/', '/bin/', '/Library/Apple/', '/private/')
SELF_APPS = ('BloomGauge', 'BloomGauge Beta', 'Bloomkeeper', 'Bloom Dashboard', 'Bloom')
FIT_ORDER = ('fits', 'tight', 'needs-memory', 'unknown', 'too-big')


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def gb(v):
    return '%.1f' % v if finite(v) else '?'


def usd(v):
    return '$%.3f' % v if finite(v) else '$?'


def rounded(v, digits=2):
    return round(v, digits) if finite(v) else None


def gemma(model):
    return isinstance(model, str) and 'gemma' in model.lower()


def well_priced(model):
    return isinstance(model, str) and any(f in model.lower() for f in WELL_PRICED)


# --- base reward -----------------------------------------------------------------------------


def base_reward(memory_gb, now):
    """This Mac's base-reward tier and $/day while a model stays loaded (floor.go: the largest
    tier the memory meets, nothing under 24 GB; prorated by the calendar month's length)."""
    tier = max((t for t, _ in excursions.FLOORS if finite(memory_gb) and memory_gb + 0.5 >= t),
               default=None)  # fmt: skip
    if tier is None:
        return {'tierGB': None, 'usdPerDay': 0.0}
    day = datetime.fromtimestamp(now)
    days = calendar.monthrange(day.year, day.month)[1]
    return {'tierGB': tier, 'usdPerDay': round(dict(excursions.FLOORS)[tier] / days, 3)}


# --- Darkbloom's own figures -------------------------------------------------------------------


def darkbloom_figures(raw, now):
    """Darkbloom 0.9.12's load-readiness figures (#1206: DaemonStateFile Capacity, snake_case on
    disk) when this daemon writes them and its state is fresh; each None otherwise."""
    raw = raw if isinstance(raw, dict) else {}
    cap = raw.get('capacity') if isinstance(raw.get('capacity'), dict) else {}
    written = raw.get('written_at')
    fresh = finite(written) and -5 < now - written < STATE_SECONDS

    def value(*names):
        for name in names:
            v = cap.get(name)
            if finite(v) and v >= 0:
                return float(v)
        return None

    usable = value('load_usable_gb', 'loadUsableGb')
    headroom = value('load_headroom_gb', 'loadHeadroomGb')
    free = value('free_for_load_gb', 'freeForLoadGb')
    transition = cap.get('load_transition_active', raw.get('load_transition_active'))
    return {
        'present': any(v is not None for v in (usable, headroom, free)),
        'usableGB': usable if fresh else None,
        'headroomGB': headroom if fresh else None,
        'freeForLoadGB': free if fresh else None,
        'transition': transition is True,
    }


def load_error(raw, advertised):
    """The last failed load of an advertised model in this provider session: Darkbloom's
    `last_model_load_error` (0.9.x), else a slot's `load_error`. 'memory': a memory refusal;
    'freeGB'/'needGB': Darkbloom's own numbers from an "Insufficient memory" message."""
    raw = raw if isinstance(raw, dict) else {}
    started = raw.get('started_at') if finite(raw.get('started_at')) else 0
    found = None
    e = raw.get('last_model_load_error')
    if (
        isinstance(e, dict)
        and e.get('model') in advertised
        and finite(e.get('at'))
        and e['at'] >= started
    ):
        found = {'model': e['model'], 'message': str(e.get('message') or ''), 'at': e['at']}
    else:
        for slot in raw.get('slots') if isinstance(raw.get('slots'), list) else []:
            if (
                isinstance(slot, dict)
                and slot.get('model') in advertised
                and isinstance(slot.get('load_error'), str)
                and slot['load_error']
            ):
                found = {'model': slot['model'], 'message': slot['load_error'], 'at': None}
                break
    if not found:
        return None
    found['message'] = found['message'][:300]
    numbers = INSUFFICIENT.search(found['message'])
    found.update(
        memory=bool(MEMORY_ERROR.search(found['message'])),
        freeGB=float(numbers.group(1)) if numbers else None,
        needGB=float(numbers.group(2)) if numbers else None,
    )
    return found


def autopilot(raw):
    """Darkbloom Autopilot runs this Mac's models (guardian_modes.autopilot when G1 is present;
    the same lenient read of daemon-state's `autopilot` / `autopilot_phase` otherwise)."""
    try:
        import guardian_modes

        return bool(guardian_modes.autopilot(raw))
    except Exception:
        pass
    if not isinstance(raw, dict):
        return False
    snapshot = raw.get('autopilot_state', raw.get('autopilot'))  # 0.9.16 renamed it
    if isinstance(snapshot, dict) and isinstance(snapshot.get('enabled'), bool):
        return snapshot['enabled']
    if isinstance(snapshot, bool):
        return snapshot
    phase = raw.get('autopilot_phase', raw.get('autopilotPhase'))
    return isinstance(phase, str) and phase.strip().lower() not in ('', 'off', 'disabled', 'none')


# --- readings --------------------------------------------------------------------------------


def parse_vm_stat(text):
    """`vm_stat` as Darkbloom's memory-pressure terms (SystemMetrics.swift): used = active +
    wired + compressed; total = used + inactive + speculative + free_count, where vm_stat prints
    "Pages free" as free_count - speculative_count. GB; None when the output is unreadable."""
    if not isinstance(text, str):
        return None
    size = re.search(r'page size of (\d+) bytes', text)
    pages = {}
    for line in text.splitlines():
        key, _, value = line.partition(':')
        name = VM_FIELDS.get(key.strip().strip('"'))
        if name and value.strip().rstrip('.').isdigit():
            pages[name] = int(value.strip().rstrip('.'))
    if not size or len(pages) != len(VM_FIELDS):
        return None
    g = {k: v * int(size.group(1)) / GIB for k, v in pages.items()}
    used = g['active'] + g['wired'] + g['compressor']
    total = used + g['inactive'] + g['speculative'] + (g['free'] + g['speculative'])
    return {'usedGB': used, 'totalGB': total} if total > 0 else None


def pressure_of(vm, remove=0.0, add=0.0):
    """Darkbloom's memory pressure now, or after `remove` GB leaves memory and `add` GB joins."""
    if not isinstance(vm, dict) or not finite(vm.get('usedGB')) or not finite(vm.get('totalGB')):
        return None
    if vm['totalGB'] <= 0:
        return None
    used = max(0.0, vm['usedGB'] - max(0.0, remove)) + max(0.0, add)
    return min(1.0, max(0.0, used / vm['totalGB']))


def app_of(path):
    """(name, kind) of one process: kind 'darkbloom' (the provider), 'self' (BloomGauge), 'system'
    (macOS) or 'app'. Helpers group under their outermost .app bundle."""
    path = path.strip()
    parts = path.split('/')
    base = parts[-1]
    bundle = next((p[: -len('.app')] for p in parts if p.endswith('.app') and len(p) > 4), None)
    if base.startswith('com.apple.WebKit.'):
        return 'Safari and web views', 'app'
    if '/.darkbloom/' in path or bundle == 'Darkbloom' or base.startswith('darkbloom'):
        return 'Darkbloom', 'darkbloom'
    if bundle in SELF_APPS:
        return 'BloomGauge', 'self'
    if path.startswith(SYSTEM_PATHS) and not path.startswith('/System/Applications/'):
        return bundle or base, 'system'
    return bundle or base, 'app'


def memory_users(text):
    """The apps holding the most memory, from `ps -axo rss=,comm=` (resident size: pages shared
    between processes count in each, so the figures run high). Darkbloom, BloomGauge and macOS
    itself are left out of the list; their totals come separately."""
    if not isinstance(text, str):
        return None
    totals = {}
    for line in text.splitlines():
        rss, _, command = line.strip().partition(' ')
        if not rss.isdigit() or not command.strip():
            continue
        key = app_of(command)
        totals[key] = totals.get(key, 0.0) + int(rss) * 1024 / GIB
    apps = sorted(
        ({'name': name, 'gb': round(v, 1)} for (name, kind), v in totals.items()
         if kind == 'app' and v >= USER_MIN_GB),
        key=lambda a: (-a['gb'], a['name']),
    )  # fmt: skip

    def total(kind):
        return round(sum(v for (_, k), v in totals.items() if k == kind), 1)

    return {
        'apps': apps[:TOP_USERS],
        'appsGB': total('app'),
        'systemGB': total('system'),
        'darkbloomGB': total('darkbloom'),
    }


# --- memory arithmetic ---------------------------------------------------------------------------


def weights_of(model, rows, local, catalog):
    """(GB, source) of a model's weights as Darkbloom's scanner estimates them: the local list
    ('scanner'), else the catalog's file size x 1.2 ('catalog'); (None, None) when unknown."""
    row = rows.get(model) or {}
    if row.get('downloaded') and finite(row.get('memoryGB')) and row['memoryGB'] > 0:
        return float(row['memoryGB']), 'scanner'
    for x in local or []:
        if isinstance(x, dict) and x.get('id') == model:
            v = x.get('estimated_memory_gb')
            if finite(v) and v > 0:
                return float(v), 'scanner'
    for x in catalog or []:
        if isinstance(x, dict) and x.get('id') == model:
            weights = model_fit.catalog_weights_gb(x)
            if weights:
                return weights, 'catalog'
    return None, None


def estimated_need(model, weights, reserve=None):
    """The app's own estimate: weights + activation + 1 GB KV (model_fit.load_need_gb, the same
    figure as optimizer.memory_budget's requiredGB less its reserve). `reserve` is not part of
    it (kept for callers)."""
    return model_fit.load_need_gb(model, weights)


def refused_need(model, error):
    """What Darkbloom said `model` needs when it refused to load it in this session, or None."""
    if error and error.get('model') == model and finite(error.get('needGB')):
        return error['needGB']
    return None


def need_of(model, weights, advertised, dark, error, reserve, headroom=True):
    """(GB, source) a load of `model` needs above Darkbloom's reserve: Darkbloom's own figure
    from its last refusal in this session, else (`headroom`: not disputed) its 0.9.12 headroom
    for the serving set on top of the weights, else the app's estimate."""
    refused = refused_need(model, error)
    if refused is not None:
        return refused, 'darkbloom'
    if not finite(weights):
        return None, None
    if headroom and model in advertised and finite(dark.get('headroomGB')):
        return weights + dark['headroomGB'], 'darkbloom'
    return estimated_need(model, weights, reserve), 'estimate'


def headroom_agrees(model, weights, dark, reserve):
    """Darkbloom 0.9.12's load headroom is within AGREE_GB of the app's own for `model`
    (activation + KV); True when there is nothing to compare."""
    headroom = dark.get('headroomGB')
    own = estimated_need(model, weights, reserve) if finite(weights) else None
    return not finite(headroom) or not finite(own) or abs(headroom - (own - weights)) <= AGREE_GB


def replace_budget(dark, active, cache, total, reserve):
    """What a model could use once the loaded one is unloaded, by Darkbloom's own figures, or None.

    Darkbloom 0.9.12 and 0.9.14 compute the three figures the same way (ProviderLoop+Capacity
    .swift and ModelLoadAdmission.swift are unchanged between the tags):
    - load_usable_gb = min(memory - MLX active - MLX cache, OS available) - reserve - outstanding
      KV commitments, at least 0: room for a load next to what is loaded (no eviction).
    - free_for_load_gb = min(memory, OS available + reclaimable MLX) - reserve - outstanding - the
      serving set's load headroom, at least 0: the largest WEIGHTS it could load. Reclaimable MLX
      is its MLX active + cache only when the snapshot had no work in flight (coordinator,
      admission or local streams), no retained MTP staging targets and native reclamation
      allowed; else 0. So on a loaded Mac it is 0 (or small) whenever the snapshot was busy, an
      MTP model holds staging targets, or the snapshot predates the last request's end, while
      daemon-state's inference_active and request_work_pending are read later, at write time.
    usable + active + cache is the eviction figure whenever usable isn't clamped at 0, whatever
    the reclaim gate did; free + headroom stands in only then (when it is above 0)."""
    usable, free, headroom = dark.get('usableGB'), dark.get('freeForLoadGB'), dark.get('headroomGB')
    if finite(usable) and usable > 0:
        figure = usable + active + cache
    elif finite(free) and free > 0 and finite(headroom):
        figure = free + headroom
    else:
        return None  # both clamped at 0 (or not written): nothing to compare
    return min(figure, total - reserve)


def memory_terms(i, now):
    """This Mac's memory for a model: total, reserve, ceiling (no apps open) and budget (now,
    with whatever is loaded unloaded, as a switch does), plus the MLX memory a load replaces.
    The budget is the app's own estimate ('estimateGB', from a fresh telemetry reading), or
    Darkbloom 0.9.12's figure ('darkbloomGB') while the two agree within AGREE_GB. When they
    disagree ('disputed'), or there is no estimate to check Darkbloom's against, there is none."""
    raw = i.get('raw') or {}
    hardware = i.get('hardware') or {}
    cap = raw.get('capacity') if isinstance(raw.get('capacity'), dict) else {}
    total = hardware.get('memoryTotalGB')
    if not finite(total) or total <= 0:
        total = cap.get('total_memory_gb') if finite(cap.get('total_memory_gb')) else None
    active = cap.get('gpu_memory_active_gb') if finite(cap.get('gpu_memory_active_gb')) else 0.0
    cache = cap.get('gpu_memory_cache_gb') if finite(cap.get('gpu_memory_cache_gb')) else 0.0
    config = i.get('reserve') if finite(i.get('reserve')) else 4
    out = {
        'totalGB': total,
        'reserveGB': None,
        'ceilingGB': None,
        'budgetGB': None,
        'budgetSource': None,
        'mlxGB': active + cache,
        'mlxActiveGB': active,
        'estimateGB': None,
        'darkbloomGB': None,
        'disputed': False,
    }
    if not finite(total):
        return out
    reserve = model_fit.load_reserve_gb(total, config)  # UnifiedMemoryCap.loadReserveBytes
    out.update(reserveGB=reserve, ceilingGB=max(0.0, model_fit.ceiling_gb(total, config)))
    dark = i.get('dark') or {}
    warm = observed_models(raw.get('warm_models'))
    loaded = bool(warm) or active >= manager.LOADING_ACTIVE_GB
    quiet = raw.get('inference_active') is False and raw.get('request_work_pending') is not True
    darkbloom = None
    if not loaded and finite(dark.get('usableGB')):
        # load_usable_gb is Darkbloom's first measure; it drops its MLX cache and measures again
        # before refusing (evictUntilAvailable), so that cache counts too. A load evicts nothing:
        # the MLX memory in use stays.
        darkbloom = min(dark['usableGB'] + cache, total - active - reserve)
    elif loaded and quiet:
        # A switch unloads the loaded model, so no MLX memory stays: Darkbloom's no-eviction
        # usable figure plus the MLX memory it holds (active + cache), at most everything above
        # the reserve (a sum over that counts something twice). free_for_load_gb is not that
        # figure: it credits the loaded model only when the capacity snapshot had no work in
        # flight, no retained MTP targets and native reclamation allowed, and is 0 otherwise on a
        # loaded Mac (see replace_budget). It counts only when load_usable_gb is clamped at 0.
        darkbloom = replace_budget(dark, active, cache, total, reserve)
    at = hardware.get('at')
    if finite(at) and -5 < now - at < HARDWARE_SECONDS:
        rows = i.get('rows') or {}
        held = sum(
            rows[m]['memoryGB'] for m in warm if m in rows and finite(rows[m].get('memoryGB'))
        )
        resident = (
            active
            if finite(cap.get('gpu_memory_active_gb'))
            else (i.get('provider') or {}).get('memoryGB')
        )
        b = memory_budget(
            hardware, {'memoryGB': resident if finite(resident) else 0}, '', 0, cache, held, config
        )
        if b:
            out['estimateGB'] = max(0.0, b['afterUnloadGB'] - b['reserveGB'])
    estimate = out['estimateGB']
    if darkbloom is None:
        if estimate is not None:
            out.update(budgetGB=estimate, budgetSource='estimate')
        return out
    out['darkbloomGB'] = max(0.0, darkbloom)
    if estimate is None:
        return out  # nothing to check Darkbloom's figure against yet
    if abs(out['darkbloomGB'] - estimate) > AGREE_GB:
        out['disputed'] = True
        return out
    out.update(budgetGB=out['darkbloomGB'], budgetSource='darkbloom')
    return out


def fit_of(need, terms, spare_min, pressure, min_ram):
    """(verdict, why, spare GB) for one model; see the module notes."""
    total, ceiling, budget = terms['totalGB'], terms['ceilingGB'], terms['budgetGB']
    if finite(min_ram) and finite(total) and min_ram > total + 0.5:
        return 'too-big', 'catalog', None
    if not finite(need):
        return 'unknown', None, None
    if finite(ceiling) and need > ceiling:
        return 'too-big', 'memory', None
    if not finite(budget):
        return 'unknown', None, None
    spare = budget - need
    if spare < 0:
        return 'needs-memory', 'short', spare
    if finite(pressure) and pressure >= PRESSURE_LIMIT:
        return 'needs-memory', 'pressure', spare
    if spare < spare_min:
        return 'tight', 'spare', spare
    if finite(pressure) and pressure > PRESSURE_TARGET:
        return 'tight', 'pressure', spare
    return 'fits', None, spare


def to_free(verdict, why, spare, spare_min, pressure, vm):
    """GB to free (quit apps, clear file cache) before a model fits with room to spare: 0 when
    it fits, None when freeing memory can't help (too big) or it can't be told."""
    if verdict == 'fits':
        return 0.0
    if why == 'pressure':
        total = (vm or {}).get('totalGB')
        return (pressure - PRESSURE_TARGET) * total if finite(pressure) and finite(total) else None
    if verdict in ('needs-memory', 'tight') and finite(spare):
        return max(0.0, spare_min - spare)
    return None


def fit_text(verdict, why, need, spare, terms, pressure, min_ram, loaded=False):
    """One plain sentence for a verdict. For the loaded model the budget is what it would have
    if it had to load again (after a restart, an update or an idle unload)."""
    total, budget, ceiling = terms['totalGB'], terms['budgetGB'], terms['ceilingGB']
    if verdict == 'too-big' and why == 'catalog':
        return 'Darkbloom’s catalog asks for %d GB of memory for it; this Mac has %d GB.' % (
            round(min_ram),
            round(total),
        )
    if verdict == 'too-big':
        return (
            'Needs about %s GB; this Mac can give a model at most about %s GB, even with no apps '
            'open.' % (gb(need), gb(ceiling))
        )
    if why == 'pressure':
        lead, verb = ('Loaded, and', 'is') if loaded else ('Loads, but', 'would be')
        tail = (
            'the base reward needs under %.1f.'
            if verdict == 'needs-memory'
            else 'close to the %.1f where the base reward stops.'
        )
        return '%s Darkbloom’s memory pressure %s about %.2f: %s' % (
            lead,
            verb,
            pressure,
            tail % PRESSURE_LIMIT,
        )
    if verdict == 'unknown':
        return 'Waiting for memory readings.'
    numbers = (gb(need), gb(budget), gb(abs(spare)))
    if loaded:
        return {
            'needs-memory': 'Loaded, but it couldn’t load again now: it needs about %s GB and %s '
            'GB would be free (%s GB short).',
            'tight': 'Loaded, but it would load again with only a little room: it needs about %s '
            'GB of %s GB (%s GB to spare).',
            'fits': 'Loaded; it would load again with room to spare: it needs about %s GB of %s '
            'GB (%s GB to spare).',
        }[verdict] % numbers
    return {
        'needs-memory': 'Needs about %s GB; %s GB is free for a model now (%s GB short).',
        'tight': 'Loads now, but with little room: it needs about %s GB of %s GB (%s GB to '
        'spare).',
        'fits': 'Needs about %s GB; %s GB is free for a model (%s GB to spare).',
    }[verdict] % numbers


# --- pay evidence --------------------------------------------------------------------------------


def evidence_of(model, own, network, cell):
    """The best 90% lower bound of request pay per hour for `model` on this Mac: its own history
    ('own'), Macs of this cell serving it alone ('cell'), the same chip with more memory
    ('neighbour'), or none."""
    rate = (own or {}).get(model) or {}
    if finite(rate.get('low')):
        return {
            'source': 'own',
            'usdPerHour': rounded(rate.get('usdPerHour'), 4),
            'low': rounded(rate['low'], 4),
            'providers': None,
            'days': rate.get('days'),
            'text': 'This Mac earned about %s/h from requests on it (at least %s/h, over %d days).'
            % (usd(rate.get('usdPerHour')), usd(max(0.0, rate['low'])), rate.get('days') or 0),
        }
    network = network if isinstance(network, dict) else {}
    where = cell_name(network.get('cell') or cell)
    for scope, found in (('cell', network.get('models')), ('neighbour', network.get('neighbours'))):
        e = (found if isinstance(found, dict) else {}).get(model)
        if (
            isinstance(e, dict)
            and e.get('dedicated_only') is True
            and (e.get('providers') or 0) >= MIN_PROVIDERS
            and (scope == 'neighbour' or (e.get('windows') or 0) >= CELL_MIN_WINDOWS)
            and finite(e.get('low'))
            and finite(e.get('usd_per_h'))
        ):
            who = (
                '%s Macs serving it alone earn' % where
                if scope == 'cell'
                else 'Macs with the same chip and more memory, serving it alone, earn'
            )
            text = '%s about %s/h from requests (at least %s/h; %d Macs, last %d h).' % (
                who,
                usd(e['usd_per_h']),
                usd(max(0.0, e['low'])),
                e['providers'],
                EVIDENCE_HOURS,
            )
            return {
                'source': scope,
                'usdPerHour': rounded(e['usd_per_h'], 4),
                'low': rounded(e['low'], 4),
                'providers': e['providers'],
                'days': None,
                'text': text,
            }
    return {
        'source': 'none',
        'usdPerHour': None,
        'low': None,
        'providers': None,
        'days': None,
        'text': 'No pay figures for Macs like yours on it yet.',
    }


def cell_name(cell):
    """'M5 Pro|48' -> 'M5 Pro 48 GB'; 'M5 Pro|all' -> 'M5 Pro, any memory'."""
    name, _, memory = (cell or '').rpartition('|')
    if name and memory == 'all':
        return '%s, any memory' % name
    return '%s %s GB' % (name, memory) if name and memory else 'Similar'


def rank(option):
    """Sort key, best first: evidence from this Mac or its cell, then a neighbour hint, then
    none; a higher lower bound; gemma and gpt-oss (priced reliably); less memory."""
    e = option['evidence']
    tier = {'own': 2, 'cell': 2, 'neighbour': 1}.get(e['source'], 0)
    return (
        -tier,
        -(e['low'] if finite(e['low']) else -1),
        not well_priced(option['model']),
        option['needGB'] if finite(option['needGB']) else math.inf,
        option['model'],
    )


# --- the advice ----------------------------------------------------------------------------------


def lazy(value):
    """Inputs may be values or callables (probes run only when the advice needs them)."""
    if callable(value):
        try:
            return value()
        except Exception:
            log.debug('Fit input unavailable', exc_info=True)
            return None
    return value


def advise(i, now):
    """The fit view from plain inputs (FitAdvisor.inputs gathers them from the running app):

    raw          daemon-state.json          hardware   telemetry helper reading
    provider     live provider (memoryGB)   rows       Optimizer.candidates rows
    local        `models list --json` rows  catalog    /v1/models/catalog rows
    selected     the user's allowed models  reserve    provider.toml memory_reserve_gb
    headroomGB   manager memoryHeadroomGB   blocked    {model: until} failed-load holds
    idleMinutes  Darkbloom's idle policy    keepLoaded guardian_idle view, or None
    network      dedicated_table()          own        manager.home_rates()
    peers        this cell in /v1/stats     cell       'M5 Pro|48'
    vm           parse_vm_stat()            users      () -> memory_users()
    permission   () -> purge permission status ('ready', 'required', 'unknown')
    cacheCredit  (model) -> the manager's file-cache credit (Optimizer.purge_credit), or None
    """
    raw = i.get('raw') if isinstance(i.get('raw'), dict) else {}
    rows = {r['id']: r for r in i.get('rows') or [] if isinstance(r, dict) and r.get('id')}
    i = {**i, 'rows': rows, 'dark': darkbloom_figures(raw, now)}
    terms = memory_terms(i, now)
    dark = i['dark']
    advertised = observed_models(raw.get('advertised_models'))
    running = state_fresh(raw, now)
    warm = [m for m in observed_models(raw.get('warm_models')) if m in advertised and running]
    current = selection_key(advertised) if len(advertised) == 1 else None
    error = load_error(raw, advertised) if running else None
    reserve = i.get('reserve') or 4
    # Darkbloom 0.9.12's budget, or its headroom for a model whose need it sets, too far from the
    # app's own: judge no fit and recommend nothing (Review W2-B S3). A refusal's need stands.
    disputed = terms['disputed'] or not all(
        headroom_agrees(m, weights_of(m, rows, i.get('local'), i.get('catalog'))[0], dark, reserve)
        for m in advertised
        if refused_need(m, error) is None
    )
    if disputed:
        terms = {**terms, 'budgetGB': None, 'budgetSource': None, 'disputed': True}
    vm = i.get('vm')
    # Darkbloom's own reading when daemon-state has one (it is what its reward check uses; the
    # verdict reads it first too, Review B4), else the same formula from vm_stat. A model's
    # pressure after a load is always estimated from vm_stat.
    system = raw.get('system') if running and isinstance(raw.get('system'), dict) else {}
    reported = system.get('memory_pressure')
    pressure = reported if finite(reported) and 0 <= reported <= 1 else pressure_of(vm)
    policy = i.get('headroomGB')
    spare_min = max(SPARE_GB, policy if finite(policy) else 0)
    catalog = {c['id']: c for c in i.get('catalog') or [] if isinstance(c, dict) and c.get('id')}
    peers = i.get('peers') if isinstance(i.get('peers'), dict) else {}
    peer_models = peers.get('models') if isinstance(peers.get('models'), dict) else {}
    users_cache = []

    def users():
        if not users_cache:
            users_cache.append(lazy(i.get('users')))
        return users_cache[0]

    def model_fit(model, loaded):
        weights, _ = weights_of(model, rows, i.get('local'), i.get('catalog'))
        need, source = need_of(model, weights, advertised, dark, error, reserve, not disputed)
        if loaded:
            after = pressure
        else:
            after = pressure_of(vm, terms['mlxGB'], (weights or 0) + KV_GB) if weights else None
        min_ram = (catalog.get(model) or {}).get('min_ram_gb')
        verdict, why, spare = fit_of(need, terms, spare_min, after, min_ram)
        text = fit_text(verdict, why, need, spare, terms, after, min_ram, loaded)
        if verdict == 'unknown' and disputed:
            refused = refused_need(model, error) is not None and finite(error.get('freeGB'))
            text = (
                'Darkbloom couldn’t load it: it needs about %s GB and had %s GB free.'
                % (gb(need), gb(error['freeGB']))
                if refused
                else DISPUTED + ', so BloomGauge can’t tell if it fits.'
            )
        return {
            'weights': weights,
            'need': need,
            'source': source,
            'after': after,
            'verdict': verdict,
            'why': why,
            'spare': spare,
            'free': to_free(verdict, why, spare, spare_min, after, vm),
            'text': text,
        }

    # Every downloaded, allowed single model this Mac could serve (Optimizer.candidates).
    selected = set(i.get('selected') or [])
    blocked = i.get('blocked') if isinstance(i.get('blocked'), dict) else {}
    options = []
    for model, row in rows.items():
        if (
            len(members(model)) != 1
            or not row.get('available')
            or not row.get('downloaded')
            or (selected and model not in selected)
        ):
            continue
        f = model_fit(model, model in warm)
        peer = peer_models.get(model) if isinstance(peer_models.get(model), dict) else None
        options.append(
            {
                'model': model,
                'name': row.get('name') or model,
                'current': model in advertised,
                'loaded': model in warm,
                'needGB': rounded(f['need']),
                'needSource': f['source'],
                'spareGB': rounded(f['spare']),
                'freeGB': rounded(f['free']),
                'pressureAfter': rounded(f['after']),
                'fit': f['verdict'],
                'fitReason': f['text'],
                'blocked': bool(finite(blocked.get(model)) and blocked[model] > now),
                'requiresRuntimeVerification': bool(row.get('requiresRuntimeVerification')),
                'evidence': evidence_of(model, i.get('own'), i.get('network'), i.get('cell')),
                'peers': peer,
            }
        )
    options.sort(key=lambda o: (FIT_ORDER.index(o['fit']), rank(o)))

    status = diagnose(i, now, raw, advertised, warm, running, error, terms, pressure, model_fit,
                      users)  # fmt: skip
    recommendation = recommend(i, now, options, current, advertised, status, terms, users)
    reward = base_reward(terms['totalGB'], now)
    return {
        'version': VERSION,
        'at': now,
        'mac': {
            'cell': i.get('cell'),
            'memoryGB': rounded(terms['totalGB'], 1),
            'reserveGB': rounded(terms['reserveGB']),
            'ceilingGB': rounded(terms['ceilingGB']),
            'budgetGB': rounded(terms['budgetGB']),
            'budgetSource': terms['budgetSource'],
            'pressure': rounded(pressure),
            'fileCacheGB': rounded((i.get('hardware') or {}).get('cachedFilesGB'), 1),
            'fileCacheCreditGB': rounded(file_cache_credit(i.get('hardware'), now, True), 1)
            if file_cache_credit
            else None,
            'darkbloomVersion': raw.get('version') if isinstance(raw.get('version'), str) else None,
            'loadReadiness': dark['present'],
            'autopilot': bool(i.get('autopilot')),
            'baseReward': reward,
            'peers': {k: peers.get(k) for k in ('at', 'providers', 'cold')} if peers else None,
        },
        'status': status,
        'models': options,
        'recommendation': recommendation,
    }


def keep_loaded_block(i):
    """Darkbloom's idle policy and guardian_idle's "Keep my model loaded" (when present)."""
    keep = i.get('keepLoaded') if isinstance(i.get('keepLoaded'), dict) else None
    minutes = i.get('idleMinutes') if finite(i.get('idleMinutes')) else None
    policy = (keep or {}).get('policy') if isinstance((keep or {}).get('policy'), dict) else {}
    if finite(policy.get('minutes')):
        minutes = policy['minutes']
    enabled = keep.get('enabled') if keep else None
    action = None
    if keep and enabled is False and keep.get('canChange', True):
        action = {'route': KEEP_LOADED_ROUTE, 'action': 'keep-loaded', 'enabled': True}
    return {
        'available': keep is not None,
        'enabled': enabled,
        'state': keep.get('state') if keep else None,
        'policyMinutes': int(minutes) if minutes is not None else None,
        'action': action,
    }


def keep_loaded_text(block):
    if block['available'] and block['enabled']:
        return (
            'Keep my model loaded is on; Darkbloom follows it from its next restart.'
            if block['state'] == 'pending'
            else 'Keep my model loaded is on.'
        )
    if block['available']:
        return 'Turn on Keep my model loaded in Control → Now so it stays loaded.'
    return 'To keep it loaded, set Darkbloom’s idle setting to always ready.'


def window_text(minutes):
    if not finite(minutes) or minutes <= 0:
        return 'an idle spell'
    hours, rest = divmod(int(minutes), 60)
    if not hours:
        return '%d minutes without requests' % rest
    return '%s without requests' % (
        ('%d hour%s' % (hours, '' if hours == 1 else 's'))
        + (' %d minutes' % rest if rest else '')
    )


def users_text(found, limit=TOP_USERS):
    apps = (found or {}).get('apps') or []
    if not apps:
        return None
    return 'The biggest: %s.' % ', '.join(
        '%s (%s GB)' % (a['name'], gb(a['gb'])) for a in apps[:limit]
    )


def cache_credit(i, model, now):
    """GB a load of `model` may count on from clearing macOS's file cache: the manager's own
    credit (B38, Optimizer.purge_credit without the permission check: CREDIT_SHARE of the
    measured cache on a reading at most CREDIT_FRESH_SECONDS old, 0 while a cleanup for it
    didn't free enough) from the running app, else cache_recovery.file_cache_credit on the
    same reading; 0 without B38's cache_recovery."""
    credit = i.get('cacheCredit')
    if callable(credit):
        try:
            v = credit(model)
        except Exception:
            log.debug('File-cache credit unavailable', exc_info=True)
            v = None
        return float(v) if finite(v) and v > 0 else 0.0
    if file_cache_credit is None:
        return 0.0
    return file_cache_credit(i.get('hardware'), now, True)


def clears_enough(f, terms, error, credit, i, model):
    """Clearing the file cache makes `model` fit, as the manager judges a move that needs the
    credit (cache_recovery.credit_fits): short now with the manager's memory headroom, enough
    with the credit, and Darkbloom's pressure after the load at most PRESSURE_TARGET. The budget
    is G10's (None while disputed: then Darkbloom's own numbers from its refusal, if any)."""
    if credit_fits is None or not credit or not finite(f['need']):
        return False
    budget = terms['budgetGB']
    if not finite(budget) and error and error.get('model') == model:
        budget = error.get('freeGB')
    reserve = terms['reserveGB']
    if not finite(budget) or not finite(reserve):
        return False
    policy = i.get('headroomGB')
    headroom = policy if finite(policy) and policy > 0 else 0.0
    b = {'afterUnloadGB': budget + reserve, 'requiredGB': f['need'] + reserve, 'reserveGB': reserve}
    return credit_fits(b, credit, headroom, terms['totalGB'], model) is True


def diagnose(i, now, raw, advertised, warm, running, error, terms, pressure, model_fit, users):
    """Why no model is loaded, or what the loaded one leaves (see the module notes)."""
    out = {
        'code': 'unknown',
        'cold': True,
        'title': 'No model is loaded',
        'detail': 'BloomGauge can’t tell why yet.',
        'model': None,
        'needGB': None,
        'needSource': None,
        'budgetGB': rounded(terms['budgetGB']),
        'shortGB': None,
        'freeGB': None,
        'loadError': None,
        'memoryUsers': None,
        'fileCache': None,
        'keepLoaded': None,
    }
    if not running:
        out.update(
            code='not-running',
            title='Darkbloom isn’t running',
            detail='Nothing can load until Darkbloom runs. Start it from Model controls.',
        )
        return out
    if not advertised:
        out['detail'] = 'Darkbloom reports no model to serve. Pick one in Model controls.'
        return out
    if not warm and drained_idle(raw):
        out.update(
            code='drained',
            title='Darkbloom stopped taking work',
            detail='It finished a drain and nothing restarted it, so no model is loaded. '
            'Restarting Darkbloom loads its model again.',
        )
        return out
    if not warm and (
        manager.provider_busy(raw) or preloading(raw) or (i['dark'] or {}).get('transition')
    ):
        out.update(
            code='busy',
            title='Darkbloom is loading',
            detail='Darkbloom is loading or switching models. Check again in a minute.',
        )
        return out
    if warm:
        out['cold'] = False
        loaded = warm[0]
        others = [m for m in advertised if m != loaded]
        mixed = [m for m in advertised if gemma(m)] if len(advertised) > 1 else []
        f = model_fit(loaded, True)
        out.update(model=loaded, needGB=rounded(f['need']), needSource=f['source'])
        if mixed:
            out.update(
                code='gemma-mixed',
                title='Gemma may earn less next to another model',
                detail=manager.display_names(
                    '%s is advertised next to %s. On Macs like this, Gemma served next to '
                    'another model has earned about half as much as when it’s served alone.'
                    % (mixed[0], ', '.join(m for m in advertised if m != mixed[0])),
                    advertised,
                    i.get('catalog'),
                ),
            )
        elif finite(pressure) and pressure >= PRESSURE_LIMIT and finite(terms['totalGB']):
            vm = i.get('vm') or {}
            free = (pressure - PRESSURE_TARGET) * vm.get('totalGB', terms['totalGB'])
            found = users()
            out.update(
                code='warm-pressure',
                title='Memory pressure is too high for the base reward',
                detail=' '.join(
                    x
                    for x in (
                        '%s is loaded, but Darkbloom’s memory pressure is %.2f; it pays the base '
                        'reward only below %.1f. Quit apps holding about %s GB, or choose a '
                        'smaller model.' % (loaded, pressure, PRESSURE_LIMIT, gb(free)),
                        users_text(found),
                    )
                    if x
                ),
                freeGB=rounded(free),
                memoryUsers=(found or {}).get('apps'),
            )
        elif len(warm) >= 2 and finite(pressure) and pressure >= MULTI_PRESSURE:
            # Several models loaded and memory getting tight (no gemma: that is gemma-mixed;
            # pressure over the limit is warm-pressure). Memory only: never a claim about work.
            out.update(
                code='multi-model',
                title='Several models are loaded at once',
                detail='Several models are loaded at once. If memory gets tight, Darkbloom stops '
                'paying the base reward.',
            )
        else:
            # A model that couldn't load again after a restart, an update or an idle unload is
            # worth saying while it still earns.
            warn = f['verdict'] in ('tight', 'needs-memory') and f['why'] != 'pressure'
            out.update(
                code='warm',
                title='A model is loaded',
                detail='%s is loaded%s.%s%s'
                % (
                    loaded,
                    ' (with %s)' % ', '.join(others) if others else '',
                    ' Darkbloom’s memory pressure is %.2f (the base reward needs under %.1f).'
                    % (pressure, PRESSURE_LIMIT)
                    if finite(pressure)
                    else '',
                    ' ' + f['text'] if warn and not others else '',
                ),
            )
        return out

    # Cold: nothing advertised is loaded. Judge the advertised model closest to fitting.
    fits = {m: model_fit(m, False) for m in advertised}
    order = sorted(
        advertised,
        key=lambda m: (
            -(fits[m]['spare'] if finite(fits[m]['spare']) else -math.inf),
            m,
        ),
    )
    model = error['model'] if error and error['model'] in fits else order[0]
    f = fits[model]
    block = keep_loaded_block(i)
    out.update(
        model=model,
        needGB=rounded(f['need']),
        needSource=f['source'],
        keepLoaded=block,
        loadError={k: error[k] for k in ('model', 'message', 'at')} if error else None,
    )
    if error and not error['memory'] and f['verdict'] not in ('too-big', 'needs-memory'):
        out.update(
            code='load-failed',
            title='Darkbloom couldn’t load %s' % model,
            detail='Its last error: %s' % error['message'],
        )
        return out
    if f['verdict'] == 'too-big':
        out.update(
            code='too-big',
            title='%s is too big for this Mac' % model,
            detail=f['text'] + ' Choose a smaller model.',
        )
        return out
    if f['verdict'] == 'needs-memory' or (error and error['memory'] and f['verdict'] == 'unknown'):
        short = -f['spare'] if finite(f['spare']) and f['spare'] < 0 else None
        out.update(shortGB=rounded(short), freeGB=rounded(f['free']))
        cached = (i.get('hardware') or {}).get('cachedFilesGB')
        credit = cache_credit(i, model, now)
        if f['why'] != 'pressure' and clears_enough(f, terms, error, credit, i, model):
            cleanup = lazy(i.get('permission')) or 'unknown'
            out.update(
                code='file-cache',
                title='macOS file cache is in the way',
                detail=' '.join(
                    (
                        f['text'],
                        'macOS holds %s GB of file cache; clearing it frees about %s GB for a '
                        'model, enough for %s.' % (gb(cached), gb(credit), model),
                        'Cache cleanup is on: BloomGauge clears it before it loads a model.'
                        if cleanup == 'ready'
                        else 'Turn on Optional cache cleanup in Model & service details on '
                        'Control → Now so BloomGauge can clear it.',
                    )
                ),
                fileCache={'gb': rounded(cached, 1), 'creditGB': rounded(credit, 1),
                           'cleanup': cleanup},
            )  # fmt: skip
            return out
        found = users()
        out.update(
            code='needs-memory',
            title='Other apps are using the memory %s needs' % model,
            detail=' '.join(
                x
                for x in (
                    f['text'],
                    users_text(found),
                    'Quit some of them, or choose a smaller model.',
                )
                if x
            ),
            memoryUsers=(found or {}).get('apps'),
        )
        return out
    if f['verdict'] in ('fits', 'tight'):
        minutes = block['policyMinutes']
        minutes = manager.IDLE_DEFAULT_MINUTES if minutes is None else minutes
        started = raw.get('started_at') if finite(raw.get('started_at')) else None
        idle = minutes > 0 and (
            manager.served(raw) > 0 or (started is not None and now - started >= minutes * 60)
        )
        if error:
            # Darkbloom refused it for memory in this session, and a refused load isn't retried
            # until something asks again; memory has freed up since.
            out.update(
                code='not-loaded',
                title='%s fits now but isn’t loaded' % model,
                detail='Darkbloom refused to load it%s (%s). %s Restarting Darkbloom loads it.'
                % (
                    ' at %s' % manager.clock(error['at']) if finite(error.get('at')) else '',
                    error['message'].rstrip('.'),
                    f['text'],
                ),
            )
            return out
        if idle:
            out.update(
                code='idle-unloaded',
                title='Darkbloom unloaded %s while idle' % model,
                detail='%s Darkbloom unloads a model after %s, and the base reward stops until it '
                'loads again. %s' % (f['text'], window_text(minutes), keep_loaded_text(block)),
            )
            return out
        out.update(
            code='not-loaded',
            title='%s fits but isn’t loaded' % model,
            detail='%s Darkbloom hasn’t loaded it since it started at %s (a failed start-up load '
            'isn’t retried, and a model switch alone doesn’t load the new model). Restarting '
            'Darkbloom loads it.' % (f['text'], manager.clock(started)),
        )
        return out
    out['detail'] = (
        '%s, so BloomGauge can’t tell whether %s fits.' % (DISPUTED, model)
        if terms.get('disputed')
        else 'Waiting for memory readings to tell why %s isn’t loaded.' % model
    )
    return out


def recommend(i, now, options, current, advertised, status, terms, users):
    """The model to run (see the module notes)."""
    reward = base_reward(terms['totalGB'], now)
    base = (
        'Any model that stays loaded earns the base reward: about $%.2f/day on a %d GB Mac.'
        % (reward['usdPerDay'], reward['tierGB'])
        if reward['tierGB']
        else 'Darkbloom pays no base reward under 24 GB of memory, so request pay is all it earns.'
    )
    usable = [o for o in options if not o['blocked']]
    loadable = [o for o in usable if o['fit'] in ('fits', 'tight')]  # fits first, best first
    short = sorted(
        (o for o in usable if o['fit'] in ('needs-memory', 'tight') and finite(o['freeGB'])),
        key=lambda o: (o['freeGB'], rank(o)),
    )
    here = next((o for o in usable if o['model'] == current), None)
    out = {
        'kind': 'none',
        'model': None,
        'title': 'No downloaded model fits this Mac now',
        'reasons': [],
        'tryIt': None,
        'alternative': None,
        'freeGB': None,
        'download': [],
        'uncertain': False,
    }

    if terms.get('disputed'):
        # Darkbloom's 0.9.12 figures and the app's estimate disagree: no fit is judged, so there
        # is no model to try, memory to free or alternative until they agree ('uncertain', so the
        # screen needn't match this text).
        out.update(
            title='Check memory before switching',
            reasons=[DISPUTED + ', so BloomGauge won’t suggest a model to try.', base],
            uncertain=True,
        )
        return out

    def reasons(o, *extra):
        peer = o.get('peers')
        seen = (
            '%d%% of %s Macs serving it alone had it loaded at the last check.'
            % (round(100 * peer['loaded'] / peer['providers']), cell_name(i.get('cell')))
            if peer and peer.get('providers')
            else None
        )
        return [x for x in (o['fitReason'], o['evidence']['text'], seen, *extra, base) if x]

    def try_it(o):
        if i.get('autopilot'):
            return None
        return {'model': o['model'], 'route': TRY_ROUTE, 'action': 'select',
                'label': 'Try %s' % o['model']}  # fmt: skip

    if status['code'] == 'warm' and current is None:
        # A pair (or Darkbloom's own list) is being served: the manager weighs pairs, and no
        # pair is ever suggested here.
        out.update(
            kind='keep',
            title='Keep what is loaded',
            reasons=['Serving %s.' % ' + '.join(advertised), base],
        )
        return out
    if status['code'] == 'warm' and here and here['loaded'] and here['fit'] == 'needs-memory':
        # Loaded and earning, but it couldn't load again after a restart or an update: keep it,
        # say so, and name the model that would.
        out.update(
            kind='keep',
            model=here['model'],
            title='Keep %s for now' % here['model'],
            reasons=reasons(
                here,
                'Quit apps holding about %s GB so it can load again after Darkbloom restarts.'
                % gb(here['freeGB']),
            ),
        )
        if loadable:
            out['alternative'] = {
                'kind': 'switch',
                'model': loadable[0]['model'],
                'freeGB': None,
                'text': 'Or switch to %s, which fits now.' % loadable[0]['model'],
                'tryIt': try_it(loadable[0]),
            }
        return out
    alone = status['code'] in ('gemma-mixed', 'multi-model')
    if alone:
        # Serve one of the advertised models alone: whichever fits and pays best.
        loadable = [o for o in loadable if o['current']] or loadable
    pick = loadable[0] if loadable else None
    if pick:
        keep = here if here in loadable else None
        clearly_better = bool(
            keep
            and finite(pick['evidence']['low'])
            and finite(keep['evidence']['usdPerHour'])
            and pick['evidence']['low'] > keep['evidence']['usdPerHour']
        )
        if keep and not clearly_better and not alone:
            pick = keep  # a switch costs a restart: the serving model stays unless clearly beaten
        note = None
        if pick['fit'] == 'tight':
            note = 'Little room to spare: quitting apps holding about %s GB keeps it loaded.' % gb(
                pick['freeGB']
            )
        if pick is here and not alone:
            fix = None
            if status['code'] == 'idle-unloaded':
                fix = keep_loaded_text(status['keepLoaded'] or keep_loaded_block(i))
            elif status['code'] == 'not-loaded':
                fix = 'Restarting Darkbloom loads it.'
            out.update(
                kind='keep',
                model=pick['model'],
                title='Keep %s' % pick['model'],
                reasons=reasons(pick, note, fix),
            )
            return out
        pilot = 'Darkbloom Autopilot is on for this Mac, so pick the model there.'
        out.update(
            kind='switch',
            model=pick['model'],
            title=('Serve %s alone' if alone else 'Try %s')
            % pick['model'],
            reasons=reasons(pick, note, pilot if i.get('autopilot') else None),
            tryIt=try_it(pick),
        )
        if here and here['fit'] == 'needs-memory' and finite(here['freeGB']):
            out['alternative'] = {
                'kind': 'free-memory',
                'model': here['model'],
                'freeGB': here['freeGB'],
                'text': 'Or quit apps holding about %s GB to keep %s.'
                % (gb(here['freeGB']), here['model']),
                'tryIt': None,
            }
        return out
    if short:
        o = here if here in short else short[0]
        out.update(
            kind='free-memory',
            model=o['model'],
            title='Free memory for %s' % o['model'],
            freeGB=o['freeGB'],
            reasons=reasons(
                o, 'Quit apps holding about %s GB to run it.' % gb(o['freeGB']), users_text(users())
            ),
        )
        return out
    if any(o['fit'] == 'unknown' for o in usable):
        out.update(
            title='Waiting for memory readings',
            reasons=['BloomGauge needs fresh memory readings to tell what fits.', base],
        )
        return out
    # Nothing downloaded fits: smaller catalog models that would, not downloaded yet.
    rows = i['rows']
    for c in sorted(
        (c for c in i.get('catalog') or [] if isinstance(c, dict) and isinstance(c.get('id'), str)),
        key=lambda c: (c.get('size_gb') if finite(c.get('size_gb')) else math.inf, c['id']),
    ):
        model = c['id']
        if (rows.get(model) or {}).get('downloaded') or c.get('active') is False:
            continue
        weights, _ = weights_of(model, {}, [], [c])
        need = estimated_need(model, weights, i.get('reserve') or 4) if weights else None
        min_ram = c.get('min_ram_gb')
        if (
            finite(need)
            and finite(terms['ceilingGB'])
            and need + SPARE_GB <= terms['ceilingGB']
            and not (finite(min_ram) and finite(terms['totalGB']) and min_ram > terms['totalGB'])
        ):
            out['download'].append({'model': model, 'needGB': rounded(need)})
    out['reasons'] = [
        x
        for x in (
            'Every downloaded model needs more memory than this Mac can give it.'
            if options
            else 'No downloaded model is available to serve here.',
            'Smaller models in Darkbloom’s catalog that would fit: %s.'
            % ', '.join('%s (about %s GB)' % (d['model'], gb(d['needGB'])) for d in out['download'])
            if out['download']
            else None,
            base,
        )
        if x
    ]
    return out


# --- doesn't fit: a model Darkbloom refused that this Mac can never hold (Oct 3) -----------------
# Public /v1/stats, Sep 30 - Oct 3 (BK Strategy Lab): about 60 Macs with 24 GB online at once
# (M4, M4 Pro, M5, M5 Pro; ~7,500 Mac-hours) and none had a model loaded at any time; most
# advertise gpt-oss-20b. Darkbloom v0.9.17 (ModelLoadAdmission, UnifiedMemoryCap, ModelScanner): a load
# needs the scanner's weights (files x 1.2: 13.5 GB for gpt-oss-20b) + the activation floor (3.5
# for gpt-oss-20b, else 5.5) + 1 GB of KV = 18.0 GB, out of the OS's free + inactive memory minus
# the 4 GB reserve: about 22 GB free of 24, which macOS never leaves. Darkbloom's refusal says so
# ("Insufficient memory (14.0 GB free, need 18.0 GB)"), and a restart or a retry can't change it.
# So when Darkbloom's own `need` is above this Mac's ceiling (model_fit.ceiling_gb: memory -
# reserve - MACOS_GB, what a model could have with no apps open, always with the default reserve),
# BloomGauge stops retrying that model, says so once and names a model that fits
# (guardian_budget.RestartBudget.doesnt_fit_*). Never on the prediction alone: it takes an
# observed refusal in this session, and never for a model this Mac holds, serves or has earned on
# (a near-line model such as Bonsai on 24 GB, ~0.1 GB over, may load on a lean Mac: BK Main's
# beta 52 review).


def ceiling_of(total, reserve):
    """(Darkbloom's load reserve, the most a model can have with no apps open) for `total` GB of
    memory, as memory_terms computes them; (None, None) when the memory is unknown."""
    if not finite(total) or total <= 0:
        return None, None
    config = reserve if finite(reserve) else model_fit.DEFAULT_RESERVE_GB
    return model_fit.load_reserve_gb(total, config), max(0.0, model_fit.ceiling_gb(total, config))


def fitting_models(total, reserve, local=(), catalog=(), caps=(), exclude=()):
    """Models that fit this Mac with SPARE_GB to spare even at its ceiling: [{'model', 'needGB',
    'downloaded'}], downloaded ones first, then in Darkbloom's catalog order. Only models the
    catalog lists as active (or beta), whose min_ram_gb this Mac meets and whose required
    capabilities Darkbloom reports here (daemon-state runtime_capabilities)."""
    _, ceiling = ceiling_of(total, reserve)
    if ceiling is None:
        return []
    reserve = reserve if finite(reserve) else 4
    on_disk = {
        x['id']: x.get('estimated_memory_gb')
        for x in local or []
        if isinstance(x, dict) and isinstance(x.get('id'), str)
    }
    have = set(caps or ())
    found = []
    for index, c in enumerate(catalog or []):
        if not isinstance(c, dict) or not isinstance(c.get('id'), str) or c['id'] in exclude:
            continue
        model = c['id']
        if c.get('active') is False or c.get('status') not in (None, 'active', 'beta'):
            continue
        min_ram = c.get('min_ram_gb')
        if finite(min_ram) and min_ram > total + 0.5:
            continue
        needs = c.get('required_provider_capabilities') or []
        if not isinstance(needs, list) or not set(needs) <= have:
            continue
        weights = on_disk.get(model)
        if not (finite(weights) and weights > 0):
            weights, _ = weights_of(model, {}, [], [c])
        need = estimated_need(model, weights, reserve) if finite(weights) else None
        if finite(need) and need + SPARE_GB <= ceiling:
            found.append((model not in on_disk, index, {
                'model': model, 'needGB': rounded(need, 1), 'downloaded': model in on_disk,
            }))  # fmt: skip
    return [f for _, _, f in sorted(found, key=lambda f: f[:2])]


def held_here(raw, model):
    """`model` is resident (so served) on this Mac now: daemon-state's warm_models. Not
    current_model, which may name the selection while it is cold."""
    raw = raw if isinstance(raw, dict) else {}
    return model in observed_models(raw.get('warm_models'))


def doesnt_fit(raw, total, reserve=None, local=(), catalog=(), earned=None):
    """The model Darkbloom refused for memory in this provider session (an observed "Insufficient
    memory" refusal, never a prediction) when what it said the load needs is more than this Mac
    can ever give a model (its ceiling, with Darkbloom's default reserve whatever `reserve` says),
    else None. Never for a model this Mac holds or serves now (held_here) or has earned on
    (`earned(model)` True). {'model', 'needGB', 'freeGB', 'ceilingGB', 'memoryGB', 'at', 'fits'}
    (fits: fitting_models)."""
    raw = raw if isinstance(raw, dict) else {}
    error = load_error(raw, observed_models(raw.get('advertised_models')))
    if not error or not error.get('memory') or not finite(error.get('needGB')):
        return None
    reserve = model_fit.DEFAULT_RESERVE_GB
    _, ceiling = ceiling_of(total, reserve)
    if ceiling is None or error['needGB'] <= ceiling or held_here(raw, error['model']):
        return None
    try:
        if earned is not None and earned(error['model']):
            return None
    except Exception:
        log.exception('Earnings history unavailable to the fit check')
        return None
    caps = raw.get('runtime_capabilities')
    return {
        'model': error['model'],
        'needGB': error['needGB'],
        'freeGB': error.get('freeGB'),
        'ceilingGB': rounded(ceiling, 1),
        'memoryGB': total,
        'at': error.get('at'),
        'fits': fitting_models(
            total, reserve, local, catalog, caps if isinstance(caps, list) else (), {error['model']}
        ),
    }


AUTOPILOT_OFF = 'turn Autopilot off on the Autopilot card in Models'


def manager_switches(optimizer, fits, now):
    """The Manager is on and moves this Mac to a downloaded model that fits (manager.choose_home,
    source 'fit'), so the doesn't-fit notice stays quiet (one notice, BK Guardian, Oct 3). True
    when it already chose one (or an older build announced it: homeNotice), or `fits` (doesnt_fit's) names a downloaded one in your plan
    that isn't held after a failed load. Never under a pin or a trip; a check that fails says
    False, and the notice goes out as before."""
    try:
        with optimizer.lock:
            state = {k: copy.deepcopy(optimizer.state.get(k)) for k in
                     ('mode', 'demandPolicy', 'manager', 'models')}  # fmt: skip
        m = state.get('manager') or {}
        if (
            not manager.active(state)
            or manager.pinned(m.get('home'))
            or (m.get('excursion') or {}).get('target')
        ):
            return False
        if 'fit' in ((m.get('homeNotice') or {}).get('kind'), (m.get('home') or {}).get('source')):
            return True
        plan = set(state.get('models') or [])
        return any(
            f.get('downloaded') and (not plan or f.get('model') in plan)
            and not manager.blocked(m, f.get('model'), now)
            for f in fits or () if isinstance(f, dict)
        )  # fmt: skip
    except Exception:
        log.exception('Could not read whether the Manager switches to a model that fits')
        return False


def manager_fit_due(optimizer):
    """When the Manager's switch to a model that fits was due: its saved last-resort notice's
    deadline, else the time it chose that home ('fit'), else None (nothing saved yet)."""
    try:
        with optimizer.lock:
            m = copy.deepcopy((optimizer.state or {}).get('manager') or {})
    except Exception:
        log.exception('Could not read the Manager\'s planned switch')
        return None
    notice, home = m.get('homeNotice') or {}, m.get('home') or {}
    if notice.get('kind') == 'fit' and finite(notice.get('until')):
        return notice['until']
    if home.get('source') == 'fit' and finite(home.get('at')):
        return home['at']
    return None


def doesnt_fit_text(info, short=False, autopilot=False):
    """The plain words for doesnt_fit()'s `info`: the notice, or (`short`) the status line and
    the restart budget's reason. No Terminal commands: the fix is BloomGauge's own switch (Why
    not earning?'s Try, the model controls). `autopilot`: Darkbloom Autopilot is enrolled
    (autopilot.blocks_models), so a pick is refused until it is turned off on its card."""
    model = info['model']
    memory = '%d GB' % round(info['memoryGB']) if finite(info.get('memoryGB')) else 'this'
    ceiling = '%.0f' % info['ceilingGB'] if finite(info.get('ceilingGB')) else '?'
    why = (
        'Darkbloom needs about %s GB free for it; a %s Mac can give a model at most about %s GB'
        % (gb(info['needGB']), memory, ceiling)
    )
    fits = info.get('fits') or []
    pick = fits[0] if fits else None
    if autopilot and pick and pick['downloaded']:
        fix = '%s fits: %s, then pick %s in Model controls.' % (
            pick['model'], AUTOPILOT_OFF, pick['model']
        )
    elif autopilot and pick:
        fix = '%s fits this Mac: once it’s downloaded, %s, then pick it in Model controls.' % (
            pick['model'], AUTOPILOT_OFF
        )
    elif autopilot:
        fix = '%s, then pick a smaller model in Model controls.' % AUTOPILOT_OFF.capitalize()
    elif pick and pick['downloaded']:
        fix = '%s fits: switch to it in Why not earning? or Model controls.' % pick['model']
    elif pick:
        fix = '%s fits this Mac: once it’s downloaded, pick it in Model controls.' % pick['model']
    else:
        fix = 'Pick a smaller model in Model controls.'
    if short:
        text = '%s doesn’t fit in this Mac’s memory (%s), so BloomGauge doesn’t retry it. %s' % (
            model, why, fix
        )
    else:
        text = (
            '%s doesn’t fit in this Mac’s memory, so it never loads and this Mac earns nothing '
            'with it. %s, even with no apps open. BloomGauge stopped retrying it. %s'
            % (model, why, fix)
        )
    # Display names, never raw ids (beta 57): "GPT-OSS 120B doesn’t fit…".
    named = [model, *(f.get('model') for f in fits if isinstance(f, dict))]
    return manager.display_names(text, named)


# --- the running app -----------------------------------------------------------------------------


class FitAdvisor:
    """GET /api/guardian/fit on the running collector: gathers advise()'s inputs read-only and
    caches the view for VIEW_SECONDS."""

    def __init__(self, collector):
        self.c = collector
        self.lock = threading.Lock()
        self.runner = subprocess.run
        self.cached = (None, None)
        self.probes = {}  # name -> (at, value)
        self.settings = (None, None)  # (at, (reserve, idle minutes))

    def view(self, now=None):
        now = time.time() if now is None else now
        with self.lock:
            at, value = self.cached
            if at is not None and 0 <= now - at < VIEW_SECONDS:
                return copy.deepcopy(value)
            value = advise(self.inputs(now), now)
            self.cached = (now, value)
            return copy.deepcopy(value)

    def probe(self, name, command, parse, seconds, now):
        at, value = self.probes.get(name, (None, None))
        if at is not None and 0 <= now - at < seconds:
            return value
        try:
            result = self.runner(
                command,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=PROBE_TIMEOUT_SECONDS,
                check=False,
            )
            value = parse(result.stdout) if result.returncode == 0 else None
        except (OSError, subprocess.SubprocessError, ValueError):
            value = None
        self.probes[name] = (now, value)
        return value

    def vm(self, now):
        return self.probe('vm', ['/usr/bin/vm_stat'], parse_vm_stat, VM_SECONDS, now)

    def users(self, now):
        return self.probe('ps', ['/bin/ps', '-axo', 'rss=,comm='], memory_users, PS_SECONDS, now)

    def provider_settings(self, now):
        """provider.toml's memory_reserve_gb and idle policy (minutes), read at most every
        SETTINGS_SECONDS; the defaults when unreadable."""
        at, value = self.settings
        if at is not None and 0 <= now - at < SETTINGS_SECONDS:
            return value
        o = self.c.optimizer
        reserve, minutes = 4, None
        try:
            reserve = o.config_reserve()
        except Exception:
            log.debug('Load reserve unreadable', exc_info=True)
        args = []
        try:
            _, args, _ = o.read_options(plist_only=True)
            written = manager.toml_idle(o.home, args)
        except FileNotFoundError:
            written = None
        except Exception:
            log.debug('Idle policy unreadable', exc_info=True)
            written = ''
        # provider.toml's value, else a launch agent's pre-0.8.14 `--idle-timeout` (its launchd
        # child reads that only while the TOML doesn't set one), else Darkbloom's default.
        flags = [args[k + 1] for k, v in enumerate(args[:-1]) if v == '--idle-timeout']
        for value in (written, flags[-1] if flags else None):
            if value is None:
                continue
            try:
                minutes = int(str(value).strip().strip('"\''))
            except ValueError:
                minutes = None
            break
        else:
            minutes = manager.IDLE_DEFAULT_MINUTES
        self.settings = (now, (reserve, minutes))
        return reserve, minutes

    def peers(self, cell):
        """This cell's Macs in the newest /v1/stats snapshot the network evidence holds (numbers
        only): live Macs and those with no model loaded, and per model advertised alone, how many
        had it loaded. Each counted only from MIN_PROVIDERS Macs up."""
        ne = getattr(self.c, 'network_evidence', None)
        if ne is None or not cell:
            return None
        try:
            with ne.lock:
                snapshot, at = ne.prev, ne.prev_t
            providers = cold = 0
            models = {}
            for entry in (snapshot or {}).values():
                live, model, advertised, cell_of = entry[0], entry[1], entry[2], entry[5]
                if not live or cell_of != cell:
                    continue
                providers += 1
                cold += not model
                if len(advertised) == 1:
                    m = models.setdefault(advertised[0], {'providers': 0, 'loaded': 0})
                    m['providers'] += 1
                    m['loaded'] += bool(model)
        except Exception:
            log.debug('Peer snapshot unreadable', exc_info=True)
            return None
        if providers < MIN_PROVIDERS:
            return None
        return {
            'at': at,
            'providers': providers,
            'cold': cold,
            'models': {k: v for k, v in models.items() if v['providers'] >= MIN_PROVIDERS},
        }

    def inputs(self, now):
        c, o = self.c, self.c.optimizer
        with o.lock:
            raw = copy.deepcopy(o.raw) if isinstance(o.raw, dict) else {}
            live = copy.deepcopy(o.live) or {}
            settings = copy.deepcopy(o.state) or {}
            local = copy.deepcopy(o.local)
            catalog = copy.deepcopy(o.catalog)
        hardware = live.get('hardware') or {}
        if not hardware:
            with c.lock:
                hardware = copy.deepcopy(getattr(c, 'hardware', None) or {})
        rows = o.candidates({}, {}, live, settings)
        reserve, minutes = self.provider_settings(now)
        m = settings.get('manager') or {}
        try:
            rules = demand_policy(settings.get('demandPolicy'))
        except Exception:
            rules = {}
        advertised = observed_models(raw.get('advertised_models'))
        current = selection_key(advertised) if advertised else None
        chosen = set(settings.get('models') or [])
        allowed = {
            r['id'] for r in rows if r.get('available') and (not chosen or r['id'] in chosen)
        }
        network = own = None
        try:
            network = o.manager.network_evidence(allowed | ({current} if current else set()), now)
        except Exception:
            log.exception('Network evidence for fit advice failed')
        account, device = live.get('account', ''), live.get('device', '')
        if account and device:
            try:
                models = sorted({r['id'] for r in rows} | ({current} if current else set()))
                earned, _ = o.demand_auto.evidence(account, device, models, now)
                own = manager.home_rates(earned, now, excursions.windows(m, now))
            except Exception:
                log.exception('Own history for fit advice failed')
        keep = getattr(o, 'keep_loaded', None)
        keep_view = None
        if keep is not None:
            try:
                keep_view = keep.view(now)
            except Exception:
                log.exception('Keep my model loaded view failed')
        ne = getattr(c, 'network_evidence', None)
        cell = None
        try:
            cell = ne.own_cell() if ne is not None else None
        except Exception:
            log.debug('Own cell unknown', exc_info=True)

        def permission():
            return o.manual_selection.permission_status().get('status')

        def cache_credit(model):
            # The manager's own credit (B38), with its hold after a cleanup that didn't free
            # enough; without the permission check (the status says whether cleanup is on).
            return o.purge_credit(model, live, now, require_permission=False)

        return {
            'raw': raw,
            'hardware': hardware,
            'provider': live.get('provider') or {},
            'rows': rows,
            'local': local,
            'catalog': catalog,
            'selected': sorted(chosen),
            'reserve': reserve,
            'headroomGB': rules.get('memoryHeadroomGB'),
            'blocked': m.get('blocked') or {},
            'idleMinutes': minutes,
            'keepLoaded': keep_view,
            'network': network,
            'own': own,
            'peers': self.peers(cell),
            'cell': cell,
            'vm': self.vm(now),
            'users': lambda: self.users(now),
            'permission': permission,
            'cacheCredit': cache_credit if hasattr(o, 'purge_credit') else None,
            'autopilot': autopilot(raw),
        }


def attach(collector):
    """The fit advisor for this collector (GET /api/guardian/fit)."""
    return FitAdvisor(collector)
