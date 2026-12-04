"""File-cache cleanup for Darkbloom #743: before each switch, and for cold memory-blocked loads.

B38 (Sep 30): the one file-cache credit. Every memory fit check counts the same amount for the
macOS file cache BloomGauge can clear before a load (file_cache_credit, read through
Optimizer.purge_credit by the manager's spike and evidence excursions, returns home, restores and
pair moves, the demand optimizer, the switch's own check before its purge, and guardian_idle).
`cachedFilesGB` is the telemetry helper's file-backed pages (vm_statistics external_page_count):
neither wired nor compressed memory. A purge gains only part of it: memoryAvailableGB (free +
inactive, what Darkbloom admits a load against) already holds its inactive part, and the next
model's own files fill the cache again while it loads (every "Memory after switching" line in
bloom.log since Sep 28 saw 1.3-8.5 GB less free than projected; Nemotron Sep 30 17:01 needed a
second clearing). So it counts at most CREDIT_SHARE of it, and a switch that relies on it clears
the cache first and measures again before any load (optimizer.Optimizer.switch).
"""

import contextlib, logging, math, subprocess, time

import bloom_events
from model_combinations import members

CREDIT_SHARE = 0.8  # at most this share of the measured file cache (Guardian, Sep 30)
# Readings older than this earn no credit (the collector drops telemetry older than 12 s; Guardian's
# bound at the switch is 60 s).
CREDIT_FRESH_SECONDS = 15
# Darkbloom's memory pressure after a load that needs the credit (its base reward needs < 0.8:
# rewardSnapshotEligible; guardian_fit.PRESSURE_TARGET).
PRESSURE_TARGET = 0.75
LOAD_KV_GB = 1.0  # the KV a loaded model holds at least (memory_budget's +1 GB per model)


class CacheRecoveryError(Exception):
    def __init__(self, message, *, code='cache-command'):
        super().__init__(message)
        self.code = code


COMMAND_FAILED = (
    'Cache cleanup could not finish although the permission is on. '
    'Check the Mac; no forced restart was sent.'
)
COMMAND_ERROR = 'Cache cleanup could not finish. Check the Mac; no forced restart was sent.'
# Where the page says to enable it. Records from before 1.64 name "Model controls", a place that
# is now Model & service details on Control → Now; the page shows this wording for them too.
PERMISSION_DETAIL = (
    'Automatic cache cleanup needs a one-time authorization on the Mac: Enable cache '
    'cleanup in Model & service details on Control → Now.'
)


# Where to enable it, for a refusal that only names the missing permission (turn On, Start).
ENABLE_HINT = ' Enable cache cleanup in Model & service details on Control → Now.'
# When a cleanup that ran and failed is tried again, by path (each path has its own limit).
RETRY_TEN_MINUTES = ' You can try again after ten minutes.'
RETRY_PER_SESSION = ' BloomGauge does not try again during this provider session.'
RETRY_NEXT_SWITCH = ' The next switch tries again after two minutes.'
# A `running` record this old was left by a crash or a close during the purge (the command times
# out at 45 s and the fresh-reading wait takes 20 s more): it holds nothing once its ten minutes
# are over (B5, Oct 24: one blocked a model's cleanup for the rest of the provider session).
RUNNING_STALE_SECONDS = 180
INTERRUPTED_DETAIL = (
    'Cache cleanup did not finish. Check the Mac; it can run again after ten minutes.'
)
UNSENT_DETAIL = 'Cache cleanup was stopped before it was sent. Nothing was cleared.'


@contextlib.contextmanager
def unsent_cleanup(optimizer, request_id):
    """A cleanup record is written as `running` before the checks that can still refuse it. If one
    refuses (any exception out of the block), no purge was sent: the record becomes `not-needed`
    so it neither shows as running nor holds the next try for ten minutes (review, Oct 24)."""
    try:
        yield
    except BaseException:
        try:
            with optimizer.lock:
                record = optimizer.state.get('cacheRecovery')
                if (
                    isinstance(record, dict)
                    and record.get('status') == 'running'
                    and record.get('requestId') == request_id
                ):
                    record.update(status='not-needed', detail=UNSENT_DETAIL)
                    optimizer.save()
        except Exception:
            logging.getLogger(__name__).debug('Unsent cleanup record not reset', exc_info=True)
        raise


def cleanup_interrupted(record, now):
    """True for a cleanup record still `running` long after the purge could have finished."""
    if not isinstance(record, dict) or record.get('status') != 'running':
        return False
    at = record.get('at')
    return number(at) and now - at >= RUNNING_STALE_SECONDS


def cleanup_ran(record):
    """True for a record whose cleanup was sent or may have been, so the ten-minute limit counts
    it. Not one that failed for want of the permission (never ran), nor `not-needed` (turn On or
    Start found memory enough: no purge ran, P-5)."""
    return (
        isinstance(record, dict)
        and record.get('status') != 'not-needed'
        and not permission_failure(record)
    )


def permission_failure(record):
    """True for a cleanup record (optimizer.state['cacheRecovery']) that failed only because the
    Mac's passwordless purge permission was missing: the purge never ran, so it spent nothing the
    once-per-session and ten-minute limits protect, and it stops mattering once the permission is
    on (Oct 24: "Cache cleanup · On" under a "cache-cleanup blocker" that nothing cleared). A
    record from before 1.64 has no `code`; its message is the only evidence."""
    if not isinstance(record, dict) or record.get('status') != 'failed':
        return False
    code = record.get('code')
    if code is None:
        return 'authorization' in str(record.get('detail') or '').lower()
    return code == 'cache-permission'


def failure_fields(error, read_permission, retry=RETRY_TEN_MINUTES):
    """`status`, `code` and `detail` for a cleanup that raised `error`. clear_file_cache blames the
    permission for any refusal; that stands only if the permission listing, read now through
    `read_permission` (called for such an error only), says it is missing. Listed ready, the purge
    command itself failed; not listed at all, the purge may have run. Either keeps the limits and
    says so, so a retry cannot loop. A failure of the command itself also says when to try again
    (`retry`: the caller's own rule, P-9)."""
    code, detail = error.code, str(error)
    if code == 'cache-permission':
        try:
            listed = (read_permission() or {}).get('status')
        except Exception:
            listed = None
        if listed != 'required':
            code = 'cache-command'
            detail = (COMMAND_FAILED if listed == 'ready' else COMMAND_ERROR) + retry
    return {'status': 'failed', 'code': code, 'detail': detail}


def number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def file_cache_credit(hardware, now, enabled):
    """GB a load may count on from clearing macOS's file cache first: CREDIT_SHARE of the measured
    file cache while automatic cache clearing is on (`enabled`: True, or a callable asked only
    once the reading qualifies, e.g. "the passwordless purge permission is ready") and the
    reading is at most CREDIT_FRESH_SECONDS old; 0 otherwise."""
    hardware = hardware if isinstance(hardware, dict) else {}
    cached, at = hardware.get('cachedFilesGB'), hardware.get('at')
    if not number(cached) or cached <= 0 or not number(at) or not -5 < now - at < CREDIT_FRESH_SECONDS:
        return 0.0
    if not (enabled() if callable(enabled) else enabled):
        return 0.0
    return round(CREDIT_SHARE * cached, 3)


def needs_clearing(budget, credit, headroom=0.0):
    """True when `budget` (optimizer.memory_budget / pair_budget) fits with `headroom` GB to spare
    only because of the file-cache `credit`: short without it, enough with it."""
    if not isinstance(budget, dict) or not all(
        number(budget.get(k)) for k in ('afterUnloadGB', 'requiredGB')
    ):
        return False
    need = budget['requiredGB'] + (headroom if number(headroom) else 0)
    have = budget['afterUnloadGB']
    return bool(number(credit) and credit > 0 and have < need <= have + credit)


def activation_gb(selection):
    """Darkbloom's activation reserve for a selection, as memory_budget and pair_budget count it."""
    models = members(selection) or [selection]
    return max(3.5 if m == 'gpt-oss-20b' else 5.5 for m in models)


def pressure_after(budget, total, selection, credit=0.0):
    """Darkbloom's memory pressure once `selection` is loaded, estimated from the budget, or None.

    Its metric is (active + wired + compressed) / memory (SystemMetrics.swift), about
    1 - (free + inactive) / memory. After the unload (afterUnloadGB), clearing `credit` GB and
    the load of the weights and LOAD_KV_GB per model (guardian_fit.pressure_of adds the same; the
    activation reserve is headroom, not memory in use), free + inactive is afterUnloadGB + credit
    - (requiredGB - reserveGB - activation). Sep 30 16:29, qwen3.6 on a 48 GB Mac: 34.26 GB after
    the unload, 35.08 needed -> 0.80 without clearing, 0.64 with 7.84 GB of credit."""
    if not isinstance(budget, dict) or not number(total) or total <= 0:
        return None
    after, required, reserve = (budget.get(k) for k in ('afterUnloadGB', 'requiredGB', 'reserveGB'))
    if not all(number(v) for v in (after, required, reserve)):
        return None
    footprint = required - reserve - activation_gb(selection)
    free = after + (credit if number(credit) and credit > 0 else 0) - footprint
    return min(1.0, max(0.0, 1 - free / total))


def credit_fits(budget, credit, headroom, total, selection):
    """None when `budget` fits with `headroom` to spare without clearing the file cache, True when
    it fits only after clearing (the credit) and Darkbloom's pressure after the load stays at or
    under PRESSURE_TARGET, False otherwise (short even with the credit, or the pressure)."""
    if not isinstance(budget, dict) or not all(
        number(budget.get(k)) for k in ('afterUnloadGB', 'requiredGB')
    ):
        return False
    if budget['afterUnloadGB'] >= budget['requiredGB'] + headroom:
        return None
    if not needs_clearing(budget, credit, headroom):
        return False
    pressure = pressure_after(budget, total, selection, credit)
    return pressure is not None and pressure <= PRESSURE_TARGET


def file_cache_blocked(raw, hardware, required):
    """A cold model, almost no MLX allocations, and cache-sized memory deficit.

    Cached pages are only a trigger, never treated as confirmed free memory.
    The caller retains provider/session, idle, power and thermal checks.
    """

    def valid(x):
        return (
            isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x >= 0
        )

    available = hardware.get('memoryAvailableGB')
    cached = hardware.get('cachedFilesGB')
    capacity = raw.get('capacity') or {}
    active = capacity.get('gpu_memory_active_gb')
    pool = capacity.get('gpu_memory_cache_gb')
    if not all(valid(x) for x in (available, cached, required, active, pool)):
        return False
    return (
        not raw.get('warm_models')
        and raw.get('inference_active') is False
        and active + pool < 1
        and available < required
        and cached >= max(2, required - available)
    )


def clear_file_cache(runner=subprocess.run):
    """Fixed OS command, no arguments/input/password prompts or shell. Writes app.action
    cache-purge (bloom_events) with its result and time."""
    started, outcome = time.monotonic(), 'failed'
    try:
        _purge(runner)
        outcome = 'ok'
    finally:
        bloom_events.emit(
            'app.action', what='cache-purge', result=outcome, seconds=time.monotonic() - started
        )


def _purge(runner):
    try:
        result = runner(
            ['/usr/bin/sudo', '-n', '/usr/sbin/purge'],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise CacheRecoveryError(COMMAND_ERROR) from None
    if result.returncode != 0:
        raise CacheRecoveryError(PERMISSION_DETAIL, code='cache-permission')
