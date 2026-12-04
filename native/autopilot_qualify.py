"""Autopilot earnings floor: does this Mac qualify today? (BloomGauge's own reading.)

Kydo (Darkbloom Slack, Oct 8 2026) and Darkbloom PR #1392: during Autopilot's first month an
enrolled Mac earns at least 110% of its 7-day pre-enrollment daily average. It qualifies per UTC
day with all of:

- macOS 27 or later
- at least 90% uptime over the whole UTC day
- Autopilot on
- at least 2 models downloaded

Base rewards also need macOS 27 and a current App Attest authorization; BloomGauge has no
reliable reading of App Attest (daemon-state's trust can be hardware or MDM, and its lease isn't
tracked), so that is only mentioned in the ⓘ, never checked here.

Uptime today is BloomGauge's own estimate: the seconds BloomGauge counted this Mac ready to serve
(autopilot_compare.ready_to_serve: Darkbloom running, connected, authorized and admitting work;
the same measure as the floor's readyShare) in autopilot_minutes, over the time since the start
of the current UTC day (or since joining, when that was later). Time BloomGauge didn't see (the
Mac asleep, BloomGauge closed) counts as down. Under an hour of that window: not known yet.

`qualify` is pure; `uptime_today` is a read-only query on the caller's history connection.
Never runs a darkbloom command or changes a setting.
"""

import math
from datetime import datetime, timezone

import autopilot_floor as floor

MACOS_MAJOR = floor.MACOS_MAJOR  # 27
UPTIME_NEED = 0.90
MIN_MODELS = 2
MIN_MEASURED_SECONDS = 3600  # under an hour of today measured: uptime not known yet
KEYS = ('macos', 'uptime', 'autopilot', 'models')


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def utc_day_start(now):
    """Unix time of the current UTC day's midnight."""
    return float(int(now // 86400) * 86400)


def utc_day(now):
    return datetime.fromtimestamp(now, timezone.utc).date().isoformat()


def uptime_today(db, account, device, joined, now):
    """(share, measured seconds): ready seconds recorded for this Mac since the later of the UTC
    day's start and `joined`, over that window's length. (None, 0) without a window."""
    start = utc_day_start(now)
    if finite(joined):
        start = max(start, joined)
    measured = now - start
    if not finite(measured) or measured <= 0:
        return None, 0.0
    row = db.execute(
        'SELECT SUM(ready) FROM autopilot_minutes WHERE account=? AND device=? AND at>=? AND at<?',
        (account, device, int(start // 60) * 60, now),
    ).fetchone()
    ready = row[0] if row and finite(row[0]) else 0.0
    return min(1.0, max(0.0, ready / measured)), measured


def check(key, ok, value):
    return {'key': key, 'ok': ok, 'value': value}


def qualify(macos_version, autopilot_on, downloaded_count, uptime_share_today, measured_seconds):
    """{'checks': [{'key', 'ok', 'value'}] in KEYS order, 'qualifies', 'missing'}.

    ok is None when unknown. qualifies: False when any check failed, None when none failed but
    one is unknown, True when all pass. missing: the failed keys (unknowns are not missing)."""
    major = floor.macos_major(macos_version) if isinstance(macos_version, str) else None
    version = macos_version if isinstance(macos_version, str) and len(macos_version) <= 32 else None
    macos = check('macos', None if major is None else major >= MACOS_MAJOR, version)

    share = uptime_share_today if finite(uptime_share_today) else None
    share = None if share is None else min(1.0, max(0.0, share))
    enough = finite(measured_seconds) and measured_seconds >= MIN_MEASURED_SECONDS
    uptime = check(
        'uptime',
        share >= UPTIME_NEED if share is not None and enough else None,
        round(share, 3) if share is not None and enough else None,
    )

    on = autopilot_on if isinstance(autopilot_on, bool) else None
    autopilot = check('autopilot', on, on)

    n = downloaded_count
    n = n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else None
    models = check('models', None if n is None else n >= MIN_MODELS, n)

    checks = [macos, uptime, autopilot, models]
    missing = [c['key'] for c in checks if c['ok'] is False]
    if missing:
        qualifies = False
    elif any(c['ok'] is None for c in checks):
        qualifies = None
    else:
        qualifies = True
    return {'checks': checks, 'qualifies': qualifies, 'missing': missing}


def view(result, now, measured_seconds):
    """The API's 'qualify' part: the result plus the UTC day it is for."""
    return {
        **result,
        'utcDay': utc_day(now),
        'measuredSeconds': round(measured_seconds) if finite(measured_seconds) else 0,
        'uptimeNeed': UPTIME_NEED,
        'minModels': MIN_MODELS,
        'macosMajor': MACOS_MAJOR,
    }


def downloaded_count(rows):
    """Models in `darkbloom models list --json` rows (Optimizer.local): ids with a size."""
    if not isinstance(rows, list):
        return None
    ids = {
        r.get('id')
        for r in rows
        if isinstance(r, dict)
        and isinstance(r.get('id'), str)
        and r.get('id')
        and finite(r.get('size_bytes'))
        and r['size_bytes'] > 0
    }
    return len(ids)
