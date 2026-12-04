"""Darkbloom Autopilot's announced 30-day earning floor, estimated from this Mac's own history.

Kydo (Darkbloom Slack, Oct 1 2026 18:01 CT): during the program an enrolled Mac on macOS 27 that
"normally earns $1 from paid work" is guaranteed at least $1.10 a day (10% more); rules, uptime
requirements and the start date come "next week". Darkbloom's code and API have nothing about it
yet (work/autopilot-2026-10-01/SHIPPED.md §4), so everything here is an estimate and says so
(BK Strategy Lab, work/strategy-lab-2026-10-01/AUTOPILOT.md (1)):

- Baseline: this Mac's paid work (its own credits, base rewards excluded) per local calendar day
  over the complete days in the 7, 14 and 30 days before BloomGauge first saw it enrolled. Taken
  once, at that first sighting, and kept: later days can't move it.
- Floor ~ FLOOR_MULTIPLIER x baseline, shown as the range over those windows (which one Darkbloom
  will use isn't known).
- Since joining: paid work per complete local day after the joining day, the share of the time
  the Mac was ready to serve (the uptime rules aren't out), and whether it runs macOS 27.

It never says a Mac is eligible: only what is known. Pure functions plus read-only queries; the
caller (autopilot_compare.AutopilotEarnings) owns the history connection and the stored snapshot.

Beta 58 (Andrew's Autopilot pivot, Oct 8; BK Strategy Lab's spec from Darkbloom's own source,
d-inference 57fe69d, PR #1392): `program` is the floor as Darkbloom computes it. Paid work only
(model != 'base_reward'); seven_day = this Mac's paid credits in [T - 168 h, T), T = when it joined
(BloomGauge's first enrolled sighting: Darkbloom's first_opt_in_at has no provider endpoint);
daily floor = seven_day / 7 x 1.10 rounded down in integer micro-USD (schema.sql:3844); topped up
per UTC day (due = max(floor - that UTC day's paid work, 0)); last eligible UTC day Nov 7, 2026.
A Mac with under 7 days of history gets Darkbloom's peer average, which BloomGauge can't see: no
number then. Payouts need Darkbloom's pool and daily conditions, so it stays an estimate.
"""

import bisect
import math
import platform
import re
import subprocess
from datetime import date, datetime, timedelta, timezone

FLOOR_MULTIPLIER = 1.1  # "at least $1.1" for "$1 from paid work" (Kydo, Oct 1)
WINDOWS = (7, 14, 30)  # days before joining (Strategy Lab: "the prior 7-30 days")
MACOS_MAJOR = 27  # the floor is announced for Macs on macOS 27
SETTLEMENT_SECONDS = 120  # credits of the last two minutes may not be recorded yet
SMALL_USD_PER_DAY = 0.50  # a small Mac: paid work under this a day (verdict after 14 days)
WEEK_SECONDS = 7 * 86400  # Darkbloom's baseline window before joining, in exact seconds
PROGRAM_END = datetime(2026, 11, 8, tzinfo=timezone.utc).timestamp()  # after Nov 7 (UTC), #1392
MIN_COVERAGE = 0.5  # BloomGauge saw at least half that week, or no number


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def day_start(day):
    """Unix time of a local calendar day's midnight (23 or 25 hours long across DST)."""
    return datetime(day.year, day.month, day.day).timestamp()


def window_need(days):
    """Complete days a window needs before it counts: half of it, rounded up."""
    return (days + 1) // 2


def merged(intervals):
    """Sorted, merged [start, end] pairs."""
    out = []
    for a, b in sorted((a, b) for a, b in intervals if finite(a) and finite(b) and b > a):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def covered(spans, a, b):
    """[a, b) lies inside one merged credit-poll interval: every credit in it is known."""
    starts = [s for s, _ in spans]
    i = bisect.bisect_right(starts, a) - 1
    return b > a and i >= 0 and spans[i][1] >= b


def paid_days(db, account, device, start, end, now):
    """({local date: paid $}, {local dates whose whole day has known credits}) for the days
    touching [start, end). Paid work = this Mac's own credits (its provider ids), base rewards
    excluded, as daily_earnings' '@inference' scope. A day counts as known only when credit polls
    cover all of it (opt_coverage); today is known up to the settlement lag."""
    rows = db.execute(
        """SELECT c.at,c.micro_usd FROM opt_credits c WHERE c.account=? AND c.at>=? AND c.at<?
        AND c.model!='base_reward'
        AND EXISTS(SELECT 1 FROM opt_identity i WHERE i.device=? AND i.provider=c.provider)""",
        (account, start, end, device),
    ).fetchall()
    usd = {}
    for at, micro in rows:
        if finite(at) and finite(micro):
            d = date.fromtimestamp(at)
            usd[d] = usd.get(d, 0.0) + micro / 1e6
    spans = merged(
        db.execute(
            'SELECT start,end FROM opt_coverage WHERE account=? AND end>? AND start<?',
            (account, start, end),
        ).fetchall()
    )
    known = set()
    day = date.fromtimestamp(start)
    while day_start(day) < end:
        a, b = day_start(day), day_start(day + timedelta(days=1))
        if covered(spans, a, min(b, now - SETTLEMENT_SECONDS)):
            known.add(day)
        day += timedelta(days=1)
    return usd, known


def baseline(usd, known, joined_day):
    """[{'days': window, 'daysWithData', 'usdPerDay'}] for each WINDOW: mean paid $ over the
    known days among the `window` days before `joined_day` (a day with no paid work counts as
    $0: the Mac earned nothing that day). usdPerDay is None with fewer than half the window
    known."""
    out = []
    for w in WINDOWS:
        days = [joined_day - timedelta(days=k) for k in range(1, w + 1)]
        have = [d for d in days if d in known]
        value = (
            sum(usd.get(d, 0.0) for d in have) / len(have) if len(have) >= window_need(w) else None
        )
        out.append({'days': w, 'daysWithData': len(have), 'usdPerDay': value})
    return out


def floor_range(windows, multiplier=FLOOR_MULTIPLIER):
    """{'low', 'high'}: multiplier x the lowest and highest window baseline; None without any."""
    values = [w['usdPerDay'] for w in windows if finite(w.get('usdPerDay'))]
    if not values:
        return None
    return {'low': multiplier * min(values), 'high': multiplier * max(values)}


def reference_usd_per_day(windows):
    """The longest window with a value: what 'small Mac' and the verdict wait read."""
    for w in sorted(windows, key=lambda w: -w['days']):
        if finite(w.get('usdPerDay')):
            return w['usdPerDay']
    return None


def small_mac(windows):
    """Paid work under SMALL_USD_PER_DAY a day before joining (Strategy Lab: wait 14 days)."""
    value = reference_usd_per_day(windows)
    return value is not None and value < SMALL_USD_PER_DAY


def since_joining(usd, known, joined_at, now):
    """{'days', 'usdPerDay', 'todayUsd'}: paid $ per known complete local day after the joining
    day (that day is partial), and today so far. usdPerDay is None before the first such day."""
    joined, today = date.fromtimestamp(joined_at), date.fromtimestamp(now)
    days, d = [], joined + timedelta(days=1)
    while d < today:
        if d in known:
            days.append(d)
        d += timedelta(days=1)
    return {
        'days': len(days),
        'usdPerDay': sum(usd.get(d, 0.0) for d in days) / len(days) if days else None,
        'todayUsd': usd.get(today, 0.0) if today > joined else None,
    }


def macos_major(text):
    found = re.match(r'\s*(\d+)(?:\.\d+)*\s*$', text or '')
    return int(found.group(1)) if found else None


def macos_version(runner=subprocess.run):
    """This Mac's macOS version. sw_vers reports the real one (a process built with an older SDK
    may be told a compatibility number), platform.mac_ver() otherwise."""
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
            return text
    except (OSError, subprocess.SubprocessError):
        pass
    return platform.mac_ver()[0] or None


def macos_view(version):
    major = macos_major(version)
    return {
        'version': version if isinstance(version, str) and len(version) <= 32 else None,
        'major': major,
        'meets': None if major is None else major >= MACOS_MAJOR,
    }


def snapshot(db, account, device, joined_at, now, exact):
    """What is kept at the first enrolled sighting: the baseline windows and the floor range.
    `exact`: BloomGauge saw this Mac not enrolled shortly before, so `joined_at` is the time it
    joined; otherwise it may have joined earlier (and the windows may hold enrolled days)."""
    joined_day = date.fromtimestamp(joined_at)
    start = day_start(joined_day - timedelta(days=max(WINDOWS)))
    usd, known = paid_days(db, account, device, start, day_start(joined_day), now)
    windows = baseline(usd, known, joined_day)
    return {
        'takenAt': now,
        'joinedAt': joined_at,
        'exact': bool(exact),
        'windows': windows,
        'floor': floor_range(windows),
        'small': small_mac(windows),
    }


def darkbloom_floor(seven_day):
    """Darkbloom's daily floor in micro-USD from seven_day (micro-USD), exactly as its schema
    computes it: seven_day / 7 x 1.10, rounded down, in integers."""
    return seven_day // 70 * 11 + (seven_day % 70) * 11 // 70


def utc_day_start(t):
    """Unix time of the UTC midnight at or before t."""
    return t - t % 86400


def overlap(spans, a, b):
    """Seconds of [a, b) inside merged spans."""
    return sum(max(0.0, min(e, b) - max(s, a)) for s, e in spans)


def program(db, account, device, joined_at, now):
    """The floor as Darkbloom computes it (module docstring), or None once it is over (or
    without a joining time). {'status': 'ok' | 'new' | 'thin', 'sevenDayMicro', 'dailyMicro',
    'coverage' (share of the week BloomGauge's credit polls cover), 'approximate' (gaps in that
    week), 'todayUtcMicro' (paid work on this UTC day so far; None on the joining UTC day, which
    is partial: BK Strategy Lab), 'dueTodayMicro',
    'endsAt' (the end of Nov 7, UTC)}. 'new': this Mac's first paid work came inside that week, so
    Darkbloom likely uses Macs like it ('new' reads paid history; Darkbloom reads the Mac's
    observed history, so a Mac online but unpaid before may get its own low total there: rare,
    and the words hold either way); 'thin': BloomGauge saw under MIN_COVERAGE of it. Neither
    has a number."""
    if not finite(joined_at) or now >= PROGRAM_END or joined_at >= PROGRAM_END:
        return None
    start = joined_at - WEEK_SECONDS
    paid = """FROM opt_credits c WHERE c.account=? AND c.model!='base_reward'
        AND EXISTS(SELECT 1 FROM opt_identity i WHERE i.device=? AND i.provider=c.provider)"""
    week = db.execute(
        'SELECT COALESCE(SUM(c.micro_usd),0) ' + paid + ' AND c.at>=? AND c.at<?',
        (account, device, start, joined_at),
    ).fetchone()[0]
    first = db.execute('SELECT MIN(c.at) ' + paid, (account, device)).fetchone()[0]
    spans = merged(
        db.execute(
            'SELECT start,end FROM opt_coverage WHERE account=? AND end>? AND start<?',
            (account, start, joined_at),
        ).fetchall()
    )
    coverage = min(1.0, overlap(spans, start, joined_at) / WEEK_SECONDS)
    today = None
    midnight = utc_day_start(now)
    if midnight >= joined_at:  # not on the joining UTC day: Darkbloom may not settle that part
        today = db.execute(
            'SELECT COALESCE(SUM(c.micro_usd),0) ' + paid + ' AND c.at>=? AND c.at<?',
            (account, device, midnight, now),
        ).fetchone()[0]
        today = int(today) if finite(today) else 0
    seven_day = int(week) if finite(week) else 0
    status = (
        'thin'
        if coverage < MIN_COVERAGE
        else 'new'
        if not finite(first) or first >= start
        else 'ok'
    )
    daily = darkbloom_floor(seven_day) if status == 'ok' else None
    return {
        'status': status,
        'sevenDayMicro': seven_day if status == 'ok' else None,
        'dailyMicro': daily,
        'coverage': round(coverage, 3),
        'approximate': coverage < 0.999,
        'todayUtcMicro': today,
        'dueTodayMicro': max(daily - today, 0) if daily is not None and today is not None else None,
        'endsAt': PROGRAM_END,
    }


def rounded(value, digits=4):
    return round(value, digits) if finite(value) else None


def view(snap, since, ready_share, macos, darkbloom=None):
    """The API's floor part: JSON-safe and rounded. `darkbloom`: program() (beta 58)."""
    snap = snap if isinstance(snap, dict) else {}
    floor = snap.get('floor') if isinstance(snap.get('floor'), dict) else None
    return {
        'multiplier': FLOOR_MULTIPLIER,
        'rulesPublished': False,
        'baseline': [
            {
                'days': w['days'],
                'daysWithData': w['daysWithData'],
                'usdPerDay': rounded(w.get('usdPerDay')),
            }
            for w in snap.get('windows') or []
            if isinstance(w, dict) and w.get('days') in WINDOWS
        ],
        'estimate': {'low': rounded(floor['low']), 'high': rounded(floor['high'])}
        if floor and finite(floor.get('low')) and finite(floor.get('high'))
        else None,
        'sinceJoining': {
            'days': since['days'],
            'usdPerDay': rounded(since['usdPerDay']),
            'todayUsd': rounded(since['todayUsd']),
        },
        'readyShare': rounded(ready_share, 3),
        'macos': macos,
        'darkbloom': darkbloom if isinstance(darkbloom, dict) else None,
    }
