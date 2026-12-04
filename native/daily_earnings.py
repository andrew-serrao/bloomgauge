"""Calendar-day confirmed earnings, using the same scope/coverage as Target.

Read-only; no rates, projections or warm-time normalization enter daily totals.
"""

import bisect
import sqlite3
import copy
import logging
import math
import os
import threading
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from demand_baselines import read_view

log = logging.getLogger('bloom.daily_earnings')


def other_sum(db, sql, args, by_day=False):
    """Micro-dollars of pay no model earned (opt_other_credits): one sum, or {day: sum} with
    `by_day`. 0 (or {}) where a store has no such table yet."""
    try:
        if by_day:
            return {day: micro or 0 for day, micro in db.execute(sql, args).fetchall()}
        return db.execute(sql, args).fetchone()[0] or 0
    except sqlite3.OperationalError:
        return {} if by_day else 0


def report(store, account, device, start, end, now, timezone='UTC', model=None):
    if (
        not all(type(v) in (int, float) and math.isfinite(v) for v in (start, end, now))
        or start < 0
        or end <= start
        or end > 4102444800
    ):
        raise ValueError('Invalid daily earnings range')
    if not isinstance(timezone, str) or len(timezone) > 100:
        raise ValueError('Invalid timezone')
    try:
        zone = ZoneInfo(timezone)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError('Invalid timezone') from None
    if model is not None and (not isinstance(model, str) or not model or len(model) > 512):
        raise ValueError('Invalid model')
    end = min(end, now)
    if end <= start:
        raise ValueError('No observed time range')
    selected = None if model in (None, '@inference') else model
    # Pay no model earned (earning_kinds: Sandbox jobs, referral rewards), this Mac's or the
    # account's when the row names no Mac. Kept in its own table, so it is added here on its own.
    other_scope = "o.account=? AND (o.provider='' OR EXISTS(SELECT 1 FROM opt_identity i WHERE i.device=? AND i.provider=o.provider))"
    scope = "c.account=? AND (c.model='base_reward' OR EXISTS(SELECT 1 FROM opt_identity i WHERE i.device=? AND i.provider=c.provider))"
    with read_view(store) as view:
        db = view.h.db
        first = db.execute(
            'SELECT MIN(start) FROM opt_coverage WHERE account=?', (account,)
        ).fetchone()[0]
        first_credit = db.execute(
            'SELECT MIN(c.at) FROM opt_credits c WHERE ' + scope, (account, device)
        ).fetchone()[0]
        known = [v for v in (first, first_credit) if v is not None]
        low = start or (
            datetime.fromtimestamp(min(known), zone)
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .timestamp()
            if known
            else end - 7 * 86400
        )
        if low >= end:
            low = max(start, end - 7 * 86400)
        intervals = db.execute(
            'SELECT start,end FROM opt_coverage WHERE account=? AND end>? AND start<? ORDER BY start',
            (account, low, end),
        ).fetchall()
        totals = db.execute(
            'SELECT c.model,SUM(c.micro_usd) AS amount FROM opt_credits c WHERE '
            + scope
            + ' AND c.at>=? AND c.at<? GROUP BY c.model',
            (account, device, low, end),
        ).fetchall()
        other_total = other_sum(
            db,
            'SELECT SUM(o.micro_usd) FROM opt_other_credits o WHERE '
            + other_scope
            + ' AND o.at>=? AND o.at<?',
            (account, device, low, end),
        )
        day = datetime.fromtimestamp(low, zone).replace(hour=0, minute=0, second=0, microsecond=0)
        last = datetime.fromtimestamp(end - 0.000001, zone).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        truncated = (last.date() - day.date()).days >= 366
        if truncated:
            day = last - timedelta(days=365)
        days = []
        while day.timestamp() < end:
            nxt = day + timedelta(days=1)
            a, b = max(low, day.timestamp()), min(end, nxt.timestamp())
            if b > a:
                days.append(
                    {
                        'date': day.date().isoformat(),
                        'at': day.timestamp(),
                        'end': nxt.timestamp(),
                        'from': a,
                        'to': b,
                    }
                )
            day = nxt
        # Bounded calendar bins join indexed credit timestamps. This also handles
        # half-hour zones, DST's 23/25-hour days and exact custom boundaries.
        values = ','.join('(?,?,?)' for _ in days)
        params = [v for d in days for v in (d['date'], d['from'], d['to'])]
        rows = (
            db.execute(
                'WITH days(day,a,b) AS (VALUES '
                + values
                + ') SELECT d.day,c.model,SUM(c.micro_usd) AS amount FROM days d JOIN opt_credits c ON c.at>=d.a AND c.at<d.b WHERE '
                + scope
                + ' GROUP BY d.day,c.model',
                params + [account, device],
            ).fetchall()
            if days
            else []
        )
        other_days = (
            other_sum(
                db,
                'WITH days(day,a,b) AS (VALUES '
                + values
                + ') SELECT d.day,SUM(o.micro_usd) FROM days d JOIN opt_other_credits o ON o.at>=d.a AND o.at<d.b WHERE '
                + other_scope
                + ' GROUP BY d.day',
                params + [account, device],
                by_day=True,
            )
            if days
            else {}
        )
    merged = []
    for a, b in intervals:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    starts = [a for a, _ in merged]

    def covered(a, b):
        i = bisect.bisect_right(starts, a) - 1
        return b > a and i >= 0 and merged[i][1] >= b

    def amounts(rows, other):
        base = sum(r['amount'] for r in rows if r['model'] == 'base_reward')
        inference = sum(
            r['amount']
            for r in rows
            if r['model'] != 'base_reward' and (selected is None or r['model'] == selected)
        )
        return {
            'usd': (inference + (base + other if model is None else 0)) / 1e6,
            'inferenceUsd': inference / 1e6,
            'baseUsd': base / 1e6,
            'otherUsd': other / 1e6,
        }

    grouped = {}
    for row in rows:
        grouped.setdefault(row['day'], []).append(row)
    today = datetime.fromtimestamp(now, zone).date().isoformat()
    for d in days:
        d.update(amounts(grouped.get(d['date'], []), other_days.get(d['date']) or 0))
        full = d['from'] == d['at'] and d['to'] == d['end']
        # The last two minutes are a normal settlement tail, not a fabricated gap.
        d['covered'] = covered(d['from'], min(d['to'], now - 120))
        d['status'] = (
            'unknown'
            if not d['covered']
            else 'today'
            if d['date'] == today
            else 'partial'
            if not full
            else 'settling'
            if d['end'] > now - 120
            else 'complete'
        )
    complete = [d for d in days if d['status'] == 'complete']
    return {
        'at': now,
        'from': low,
        'to': end,
        'timezone': timezone,
        'model': model,
        'includesBase': model is None,
        'historyStart': min(known) if known else None,
        'days': days,
        'chartTruncated': truncated,
        'models': sorted(r['model'] for r in totals if r['model'] != 'base_reward'),
        **amounts(totals, other_total),
        'completeDays': len(complete),
        'averageDayUsd': sum(d['usd'] for d in complete) / len(complete)
        if len(complete) >= 3
        else None,
        'scope': 'This Mac inference + account base rewards'
        if model is None
        else 'This Mac inference only',
    }


# -- Today, one figure for every screen ------------------------------------------------------------
# Overview's Today is this report's today (this Mac's inference plus the account's base rewards,
# only when the day's credits are covered). The flower, the menu bar panel and the private link
# used to add the account-wide monitor hours instead, so with two Macs on one account they said
# $2.20 where Overview said $1.00 (the 1.63 consistency audit). They ask here now.
TODAY_REFRESH_SECONDS = 15


def local_zone_name():
    """The Mac's IANA time zone name ('America/Chicago'), or None when it can't be told: TZ, else
    where /etc/localtime points (macOS and Linux both link into a zoneinfo folder)."""
    names = [os.environ.get('TZ', '').lstrip(':')]
    try:
        link = os.path.realpath('/etc/localtime')
        if 'zoneinfo/' in link:
            names.append(link.split('zoneinfo/', 1)[1])
    except OSError:
        pass
    for name in names:
        if name:
            try:
                ZoneInfo(name)
                return name
            except (ValueError, ZoneInfoNotFoundError, OSError):
                continue
    return None


def today_usd(store, account, device, now, zone_name):
    """Confirmed earnings since local midnight as Overview's Today reads them, or None while the
    day's credits are not covered (Overview shows a dash there). An unknown figure is never $0."""
    zone = ZoneInfo(zone_name)
    midnight = datetime.fromtimestamp(now, zone).replace(hour=0, minute=0, second=0, microsecond=0)
    if now - midnight.timestamp() < 1:
        return None
    data = report(store, account, device, midnight.timestamp(), now, now, zone_name)
    today = datetime.fromtimestamp(now, zone).date().isoformat()
    day = next((d for d in data['days'] if d['date'] == today), None)
    return day['usd'] if day and day['status'] == 'today' else None


_cache = {'lock': threading.Lock(), 'key': None, 'at': -math.inf, 'value': None}


def today_for_collector(collector, now):
    """(True, usd or None) from today_usd for the collector's account and Mac, cached
    TODAY_REFRESH_SECONDS; (False, None) when it can't be asked (no time zone name, no store, an
    account that isn't this collector's): callers then keep the older hourly sum."""
    try:
        optimizer = collector.optimizer
        with optimizer.lock:
            live = copy.deepcopy(optimizer.live) or {}
        account, device = live.get('account', ''), live.get('device', '')
        if not account or not device or account != collector.account:
            return False, None
        zone_name = local_zone_name()
        if zone_name is None:
            return False, None
        key = (id(optimizer.store), account, device)
        with _cache['lock']:
            if _cache['key'] == key and 0 <= now - _cache['at'] < TODAY_REFRESH_SECONDS:
                return True, _cache['value']
        value = today_usd(optimizer.store, account, device, now, zone_name)
        with _cache['lock']:
            _cache.update(key=key, at=now, value=value)
        return True, value
    except Exception:
        log.exception('Today unavailable from the daily report')
        return False, None
