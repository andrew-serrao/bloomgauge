"""Observed demand -> local outcomes. No equal-share or price extrapolation.

Only settled, covered solo warm minutes supplied by OptimizerStore can join.
Network concurrency is sampled, not an arrival rate. Missing overlap is unknown.
"""

import bisect
import math
import copy
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from model_combinations import members


def finite(v):
    return type(v) in (int, float) and math.isfinite(v)


@contextmanager
def read_view(store):
    """One coherent WAL read snapshot without holding the collector's write lock.

    Large date ranges can take seconds. The live sampler must still record its
    one-second observations while those historical queries run.
    """
    with store.h.lock:
        filename = store.h.db.execute('PRAGMA database_list').fetchone()[2]
    if not filename:  # In-memory development/test history has no independent file.
        with store.h.lock:
            yield store
        return
    db = sqlite3.connect(Path(filename).as_uri() + '?mode=ro', uri=True, timeout=5)
    try:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA temp_store=MEMORY')  # big GROUP BYs must not spill to the SSD
        db.execute('PRAGMA query_only=ON')
        # The writer's change state just before this snapshot starts (a read starts it), so
        # evidence read here is reused only if nothing it reads changed since (evidence_memo).
        memo = getattr(store, 'memo', None)
        snapshot = memo.state() if memo is not None else None
        db.execute('BEGIN')
        db.execute('SELECT COUNT(*) FROM sqlite_master').fetchone()
        view = copy.copy(store)
        view.h = SimpleNamespace(db=db, lock=threading.RLock(), snapshot=snapshot)
        yield view
    finally:
        db.rollback()
        db.close()


def slot30(at):
    """SQLite's CAST(at/30 AS INTEGER): integer or real division, truncated toward zero."""
    if type(at) is int:
        return at // 30 if at >= 0 else -(-at // 30)
    return int(at / 30)


def latest_observations(db, model, spans):
    """One model's opt_network rows (model, at, active, queued, warm), oldest first, keeping
    only the last observation in each 30-second slot (the largest `at` per slot, as SQL's
    GROUP BY model, CAST(at/30 AS INTEGER) with MAX(at) keeps). A fast poll or duplicate
    source must not turn one spike into independent evidence.

    `spans` are ascending, non-overlapping [low, high) pairs of bounds, each applied together
    with the caller's own range. A span must hold whole 30-second slots (bounds on multiples
    of 30 s, or the caller's range), so no slot's latest row is cut off.

    A plain index range read plus this pass is about twice as fast as the GROUP BY + self-join.
    Returns a list of plain tuples, so callers can work on it after releasing their lock.
    """
    cursor = db.cursor()
    cursor.row_factory = None
    kept = []
    previous = previous_slot = None
    for bounds in spans:
        for row in cursor.execute(
            'SELECT model,at,active,queued,warm FROM opt_network '
            'WHERE model=? AND at>=? AND at<? AND at>=? AND at<? ORDER BY at',
            (model, *bounds),
        ):
            slot = slot30(row[1])
            if previous is not None and slot != previous_slot:
                kept.append(previous)
            previous, previous_slot = row, slot
    if previous is not None:
        kept.append(previous)
    cursor.close()
    return kept


def minute_spans(minutes, start, end):
    """Ascending [low, high, start, end) bounds covering whole aligned minutes (merged runs)."""
    aligned = sorted(
        {
            int(m)
            for m in minutes
            if type(m) in (int, float) and math.isfinite(m) and m == int(m) and int(m) % 60 == 0
        }
    )
    spans = []
    for m in aligned:
        if spans and spans[-1][1] == m:
            spans[-1][1] = m + 60
        else:
            spans.append([m, m + 60])
    return [(low, high, start, end) for low, high in spans]


def network_minutes(store, models, start, end, minutes=None):
    """Per model, {minute: mean network readings} for minutes with exactly two usable
    observations in separate 30-second slots.

    `minutes` (optional) maps a model to the minute starts the caller will look up. Only those
    minutes are read and returned; each has exactly the value an unrestricted call gives it.
    Reports that only join this Mac's own evidence minutes read a few thousand rows this way
    instead of every network reading in the range.
    """
    if not models:
        return {}
    result = {m: {} for m in models}
    with store.h.lock:
        observed = {
            model: latest_observations(
                store.h.db,
                model,
                [(start, end, start, end)]
                if minutes is None
                else minute_spans(minutes.get(model, ()), start, end),
            )
            for model in result
        }
    for model, rows in observed.items():
        target = result[model]
        pending = []
        pending_minute = None
        # Rows arrive oldest first, so each minute's (at most two) latest-per-slot
        # observations are adjacent; a trailing None flushes the last minute.
        for row in [*rows, None]:
            minute = None if row is None else int(row[1] // 60) * 60
            if pending and minute != pending_minute:
                # Both halves of the same warm minute, with meaningful time separation.
                # Do not carry the last known capacity forward over missing polls.
                if len(pending) == 2 and pending[1][1] - pending[0][1] >= 15:
                    (_, _, a0, q0, w0), (_, _, a1, q1, w1) = pending
                    if (
                        finite(a0)
                        and finite(q0)
                        and finite(w0)
                        and finite(a1)
                        and finite(q1)
                        and finite(w1)
                        and a0 >= 0
                        and q0 >= 0
                        and w0 >= 1
                        and a1 >= 0
                        and q1 >= 0
                        and w1 >= 1
                    ):
                        # sum(...) / len(...) over the same two values in the same
                        # order as before, so every float is bit-for-bit unchanged.
                        active = sum((a0, a1)) / 2
                        queued = sum((q0, q1)) / 2
                        target[pending_minute] = {
                            'active': active,
                            'queued': queued,
                            'warm': sum((w0, w1)) / 2,
                            'load': active + queued,
                            'pressure': sum(((a0 + q0) / w0, (a1 + q1) / w1)) / 2,
                        }
                pending = []
            if row is not None:
                pending.append(row)
                pending_minute = minute
    return result


def joined_minutes(evidence, network, now):
    return [
        {**m, **network[m['at']]}
        for m in evidence.get('minutes', [])
        if m['at'] in network and m['at'] + 60 <= now - 120
    ]


def periods(minutes, step=1800):
    groups = {}
    for m in minutes:
        groups.setdefault(int(m['at'] // step) * step, []).append(m)
    return [
        {'at': at, 'end': max(m['at'] + 60 for m in rows), **summary(rows)}
        for at, rows in sorted(groups.items())
    ]


def summary(minutes):
    seconds = sum(m['seconds'] for m in minutes)
    dates = {datetime.fromtimestamp(m['at']).date() for m in minutes}
    output = {
        'hours': seconds / 3600,
        'days': len(dates),
        'minutes': len(minutes),
        'asOf': max((m['at'] + 60 for m in minutes), default=None),
    }
    for key in ('active', 'queued', 'warm', 'load', 'pressure'):
        output[key] = sum(m[key] * m['seconds'] for m in minutes) / seconds if seconds else None
    for key, source, multiplier in [
        ('usdPerHour', 'usd', 3600),
        ('requestsPerMinute', 'requests', 60),
        ('tokensPerSecond', 'tokens', 1),
        ('busyPercent', 'busy', 100),
    ]:
        output[key] = sum(m[source] for m in minutes) * multiplier / seconds if seconds else None
    output['usd'] = sum(m['usd'] for m in minutes)
    output['paidJobs'] = sum(m['paidJobs'] for m in minutes)
    return output


def near(observed, current, counts=False):
    # Near zero, a factor comparison is undefined; allow at most one request.
    return (
        finite(current)
        and current >= 0
        and (
            abs(observed - current) <= 1
            if counts and current < 1
            else 0.5 * current <= observed <= 2 * current
        )
    )


def repeatable(rows, hours=2, days=2, blocks=4):
    substantial = [p for p in periods(rows) if p['hours'] >= 0.25]
    return (
        sum(p['hours'] for p in substantial) >= hours
        and len(substantial) >= blocks
        and len({datetime.fromtimestamp(p['at']).date() for p in substantial}) >= days
    )


def conditional(evidence, network, signal, now, include_minutes=False):
    joined = joined_minutes(evidence, network, now)
    broad = summary(joined)
    fresh = (
        finite(signal.get('observedAt'))
        and 0 <= now - signal['observedAt'] < 90
        and signal.get('status') in ('normal', 'spike', 'learning', 'watching')
        and signal.get('coverage', 0) >= 0.8
    )
    # Require concurrent active work AND warm capacity, as well as total load
    # per provider. Identical pressure at very different scale isn't equivalent.
    target = {
        'pressure': signal.get('pressure'),
        'active': signal.get('active'),
        'warm': signal.get('warmProviders'),
        'load': signal.get('load'),
    }
    valid = fresh and all(finite(v) and v >= 0 for v in target.values()) and target['warm'] >= 1
    matching = (
        [
            m
            for m in joined
            if all(near(m[k], v, k in ('active', 'load')) for k, v in target.items())
        ]
        if valid
        else []
    )
    demand_hours = sum(m['seconds'] for m in matching) / 3600
    scope = 'similar_demand'
    clock = datetime.fromtimestamp(now)
    for exact in (True, False):
        local = []
        for m in matching:
            d = datetime.fromtimestamp(m['at'])
            day = (
                d.weekday() == clock.weekday()
                if exact
                else (d.weekday() >= 5) == (clock.weekday() >= 5)
            )
            if day and min(abs(d.hour - clock.hour), 24 - abs(d.hour - clock.hour)) <= 2:
                local.append(m)
        # A narrow weekday slot must support the same repeated comparison as
        # the broader demand match; two thin dates must not discard rich data.
        if repeatable(local, 4, 3, 8):
            matching = local
            scope = 'weekday_time' if exact else 'daytype_time'
            break
    # Coverage belongs to the comparison periods, not all of a model's history.
    # Older quiet runs or pre-network tracking cannot dilute well-observed runs
    # at today's demand. Sparse observations within a matching period still fail.
    exposure = {}
    overlap = {}
    for m in evidence.get('minutes', []):
        key = int(m['at'] // 1800) * 1800
        exposure[key] = exposure.get(key, 0) + m['seconds']
    for m in joined:
        key = int(m['at'] // 1800) * 1800
        overlap[key] = overlap.get(key, 0) + m['seconds']
    covered = {
        key for key, seconds in exposure.items() if seconds and overlap.get(key, 0) / seconds >= 0.8
    }
    supported = [m for m in matching if int(m['at'] // 1800) * 1800 in covered]
    usable = bool(
        repeatable(supported, 4, 3, 8)
        and supported
        and now - max(m['at'] + 60 for m in supported) <= 7 * 86400
    )
    # A forecast cannot include a thin, extreme period merely because other
    # periods establish enough evidence. Observations remain available separately.
    if usable:
        substantial_keys = {p['at'] for p in periods(supported) if p['hours'] >= 0.25}
        matching = [m for m in supported if int(m['at'] // 1800) * 1800 in substantial_keys]
    observed = summary(matching)
    substantial = [p for p in periods(matching) if p['hours'] >= 0.25]
    coverage = broad['hours'] / evidence['hours'] if evidence.get('hours', 0) else 0
    compared_keys = {int(m['at'] // 1800) * 1800 for m in matching}
    compared_seconds = sum(exposure.get(key, 0) for key in compared_keys)
    matching_coverage = (
        sum(overlap.get(key, 0) for key in compared_keys) / compared_seconds
        if compared_seconds
        else 0
    )
    forecast_usable = usable and observed['paidJobs'] >= 200
    weight = 1.0
    if usable:
        ratios = [
            observed[k] / broad[k]
            for k in ('usdPerHour', 'requestsPerMinute')
            if broad[k] is not None and broad[k] > 0
        ]
        if ratios:
            weight = max(0.8, min(1.2, sum(ratios) / len(ratios)))
    if not valid:
        reason = 'Waiting for fresh active-request and warm-provider readings.'
    elif not matching:
        reason = (
            'No overlapping warm history at similar demand yet; demand trials remain available.'
        )
    elif forecast_usable:
        reason = 'Repeated paid work at similar demand supports a comparison; lower-load periods outside this load range do not set this rate.'
    elif usable:
        reason = 'Repeated comparable periods are available; at least 200 matched credited jobs are needed for an earnings estimate.'
    else:
        reason = 'Limited comparable history; shown as observations, with no ranking penalty or earnings estimate.'
    rates = sorted(p['usdPerHour'] for p in substantial)

    def quartile(f):
        if not rates:
            return None
        i = (len(rates) - 1) * f
        lo = int(i)
        return rates[lo] + (rates[min(lo + 1, len(rates) - 1)] - rates[lo]) * (i - lo)

    rate = observed['usdPerHour']
    result = {
        **observed,
        'scope': scope,
        'usable': usable,
        'forecastUsable': forecast_usable,
        'weight': weight,
        'reason': reason,
        'blocks': len(substantial),
        'coverage': min(1, coverage),
        'overlapHours': broad['hours'],
        'totalHours': evidence.get('hours', 0),
        'matchingCoverage': min(1, matching_coverage),
        'otherDemandHours': max(0, broad['hours'] - demand_hours) if valid else None,
        'otherContextHours': max(0, demand_hours - observed['hours']) if valid else None,
        'unknownDemandHours': max(0, evidence.get('hours', 0) - broad['hours']),
        'current': target if valid else None,
        'lower': min(rate * 0.85, quartile(0.25)) if rates else None,
        'upper': max(rate * 1.15, quartile(0.75)) if rates else None,
    }
    if include_minutes:
        result['matchedMinutes'] = [m['at'] for m in matching]
    return result


def report(store, account, device, start, end, now, signals=None, selected=None):
    if not all(finite(x) for x in (start, end, now)) or start < 0 or end <= start:
        raise ValueError('Choose a valid comparison range.')
    with read_view(store) as view:
        evidence = view.evidence(account, device, start, min(end, now), now)
        # Pair selections are separate experiments; never credit their total to a solo.
        evidence = {m: e for m, e in evidence.items() if len(members(m)) == 1}
        models = sorted(set(evidence) | set(signals or {}) | ({selected} if selected else set()))
        # Every use below joins network readings to this Mac's evidence minutes.
        network = network_minutes(
            view,
            models,
            start,
            min(end, now - 120),
            {m: [x['at'] for x in e['minutes']] for m, e in evidence.items()},
        )
    choices = [
        {
            'id': m,
            'hours': evidence.get(m, {}).get('hours', 0),
            'overlapHours': len(
                network.get(m, {}).keys()
                & {r['at'] for r in evidence.get(m, {}).get('minutes', [])}
            )
            / 60,
        }
        for m in models
    ]
    model = selected or (
        max(choices, key=lambda c: (c['hours'], c['id']))['id'] if choices else None
    )
    earned = evidence.get(model, {})
    joined = joined_minutes(earned, network.get(model, {}), now)
    low = min((m['at'] for m in joined), default=0)
    high = max((m['at'] for m in joined), default=0)
    step = max(1800, math.ceil((high - low) / 600 / 1800) * 1800)
    bands = []
    for a, b in ((0, 0.25), (0.25, 0.5), (0.5, 1), (1, 2), (2, 4), (4, 8), (8, None)):
        rows = [m for m in joined if m['pressure'] >= a and (b is None or m['pressure'] < b)]
        bands.append({'low': a, 'high': b, **summary(rows)})
    return {
        'at': now,
        'from': start,
        'to': min(end, now),
        'model': model,
        'models': choices,
        'summary': summary(joined),
        'bands': bands,
        'periods': periods(joined, step),
        'periodSeconds': step,
        # Enough paired history to compare at all (the rule repeated comparisons use); until
        # then Demand & earnings says it is still filling in instead of a near-empty chart.
        'repeatable': repeatable(joined),
        'baseline': conditional(
            earned, network.get(model, {}), (signals or {}).get(model, {}), now
        ),
        'scope': 'This Mac · settled inference credits · solo models · local time',
        'method': 'Load = active + queued concurrent requests. Load/warm is averaged per observation. Only complete, paid-covered warm minutes with two network observations in separate 30-second slots are paired. Gaps, cold time, base rewards and other devices are excluded.',
    }


# Compare by load (Analysis tab, 1.61): the Model demand bar's eight load bins, the last one
# open (network_view.ZONE_EDGES, lib/pay-zone-table.ts PAY_ZONE_BIN_EDGES).
COMPARE_EDGES = (0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2)
# This Mac's own bands are counted in half-hours, as the Demand & earnings chart's dots are; a
# half-hour counts with 15 warm minutes, conditional()'s 'substantial' period.
COMPARE_PERIOD = 1800
COMPARE_MIN_HOURS = 0.25


# Your Mac by demand per Mac (Andrew, Oct 27: "there should be no scenario where a higher load =
# worse pay"): request load ignores request size, and Qwen 3.5 9B's busy hours were floods of small
# requests that paid less. Demand per Mac is each model-hour's input and output tokens at list
# price over the Macs loaded with it (expected_pay.worth), in USD per Mac-hour; his own hours since
# Oct 22 pay more as it rises on Qwen 3.5 9B and Gemma alike. Eight bins, the last open, doubling
# from 0.25 cents (lib/analysis-compare.ts WORTH_EDGES).
WORTH_EDGES = (0, 0.0025, 0.005, 0.01, 0.02, 0.04, 0.08, 0.16)
WORTH_USUAL_HOURS = 168  # the week a usual level reads
WORTH_USUAL_MIN = 24  # hours it needs (lib/analysis-compare.ts RULES.usualMinHours)


def worth_levels(db, pricing, models, start, now):
    """{model: {hour: list USD of demand per loaded Mac}} from the network file this Mac saves
    (network_supply_demand) at today's list prices, for these models; {} without prices."""
    import expected_pay
    from network_supply_demand import feed_id, price_of

    if not pricing:
        return {}
    feed = expected_pay.read_feed(db, start - 3600, hourly=True)
    out = {}
    for model in models:
        price = price_of(pricing, model, list(feed))
        fid = feed_id(model, list(feed)) if price else None
        hours = expected_pay.worth(feed.get(fid) or {}, price) if fid else {}
        levels = {h: v[3] for h, v in hours.items() if finite(v[3]) and v[3] >= 0}
        if levels:
            out[model] = levels
    return out


def worth_now(levels, now):
    """The newest complete hour's demand per Mac, while the file is fresh enough to say now (it
    publishes 2-3 hours late: expected_pay.FEED_AGE), else None."""
    import expected_pay

    done = [h for h in levels if h + 3600 <= now]
    if not done:
        return None
    hour = max(done)
    if now - (hour + 3600) > expected_pay.FEED_AGE:
        return None
    return {'usd': round(levels[hour], 6), 'at': hour}


def worth_usual(levels, now):
    """Where demand per Mac sat in 9 of 10 hours of the last week (5th to 95th percentile of the
    complete hours), the usual-load rule; None under WORTH_USUAL_MIN hours."""
    end = int(now // 3600) * 3600
    values = sorted(v for h, v in levels.items() if end - WORTH_USUAL_HOURS * 3600 <= h < end)
    if len(values) < WORTH_USUAL_MIN:
        return None
    n = len(values)
    return {
        'lo': round(values[int(0.05 * n)], 6),
        'hi': round(values[max(0, int(0.95 * n) - 1)], 6),
        'hours': n,
    }


def stopped_spans(db, account, device, start, end):
    """[(from, to)] this Mac was stopped by its owner in [start, end): 'user-stop' to the next
    'user-resume' (guardian_modes logs Darkbloom's Pause, BloomGauge's Stop and the battery pause
    this way). Deliberate pauses are not demand: their minutes never set a band."""
    rows = db.execute(
        "SELECT at,kind FROM opt_events WHERE account=? AND device=? AND at<? "
        "AND kind IN ('user-stop','user-resume') ORDER BY at",
        (account, device, end),
    ).fetchall()
    spans, since = [], None
    for at, kind in rows:
        if kind == 'user-stop' and since is None:
            since = at
        elif kind == 'user-resume' and since is not None:
            if at > start:
                spans.append((since, at))
            since = None
    if since is not None:
        spans.append((since, end))
    return spans


def per_level(usd, level_hours):
    """{'perLevel': paid USD per unit of level per warm hour} over every half-hour binned, the
    rate the page fills a thin row with (lib/analysis-compare.ts fillOf); {} without any level.
    Backtest Nov 2 (shared activity hours): on rows with too few half-hours, this rate x the
    row's level missed actual pay by 0.71-0.93 of what a plain average ignoring the level missed
    (90% CI, bootstrap by Mac and by 3-hour block)."""
    paid = sum(usd)
    return {'perLevel': round(paid / level_hours, 6)} if level_hours > 0 and paid >= 0 else {}


def compare(store, account, device, start, end, now, pricing=None):
    """Your Mac's side of Analysis > Compare by load: every solo model's earnings at each load
    bin, in one call (report() answers for one model at a time).

    Per model, per bin: [half-hours measured, USD per warm hour or None]. A half-hour is one
    30-minute period of complete, paid-covered warm minutes paired with network readings (the
    rule report() uses), counted in the bin its seconds-weighted load (active + queued requests
    per warm Mac) falls in; the number is the paid credits of those half-hours over their warm
    seconds. Paid credits, not list-price estimates. The page decides how many half-hours show a
    number or win a row (lib/analysis-compare.ts RULES). A model with no half-hour is left out.
    """
    if not all(finite(x) for x in (start, end, now)) or start < 0 or end <= start:
        raise ValueError('Choose a valid comparison range.')
    with read_view(store) as view:
        evidence = view.evidence(account, device, start, min(end, now), now)
        # Pair selections are separate experiments; never credit their total to a solo.
        evidence = {m: e for m, e in evidence.items() if len(members(m)) == 1}
        spans = stopped_spans(view.h.db, account, device, start, min(end, now))
        if spans:
            evidence = {
                m: {
                    **e,
                    'minutes': [
                        x
                        for x in e['minutes']
                        if not any(a <= x['at'] < b for a, b in spans)
                    ],
                }
                for m, e in evidence.items()
            }
        network = network_minutes(
            view,
            sorted(evidence),
            start,
            min(end, now - 120),
            {m: [x['at'] for x in e['minutes']] for m, e in evidence.items()},
        )
        try:
            levels = worth_levels(
                view.h.db, pricing, sorted(evidence), min(start, now - WORTH_USUAL_HOURS * 3600), now
            )
        except sqlite3.OperationalError:
            levels = {}
    models = {}
    worth = {}
    for model, earned in sorted(evidence.items()):
        counts = [0] * len(COMPARE_EDGES)
        usd = [0.0] * len(COMPARE_EDGES)
        hours = [0.0] * len(COMPARE_EDGES)
        level_hours = 0.0
        for period in periods(joined_minutes(earned, network.get(model, {}), now), COMPARE_PERIOD):
            if period['hours'] < COMPARE_MIN_HOURS or period['pressure'] is None:
                continue
            i = bisect.bisect_right(COMPARE_EDGES, period['pressure']) - 1
            counts[i] += 1
            usd[i] += period['usd']
            hours[i] += period['hours']
            level_hours += period['pressure'] * period['hours']
        if any(counts):
            models[model] = {
                'bins': [
                    [n, round(paid / warm, 6) if n else None]
                    for n, paid, warm in zip(counts, usd, hours)
                ],
                **per_level(usd, level_hours),
            }
        # The same half-hours by demand per Mac: each takes its clock hour's level.
        level = levels.get(model) or {}
        counts = [0] * len(WORTH_EDGES)
        usd = [0.0] * len(WORTH_EDGES)
        hours = [0.0] * len(WORTH_EDGES)
        level_hours = 0.0
        halves = {}
        for m in earned.get('minutes', []):
            if m['at'] + 60 <= now - 120:
                half = halves.setdefault(int(m['at'] // COMPARE_PERIOD) * COMPARE_PERIOD, [0.0, 0.0])
                half[0] += m['seconds']
                half[1] += m['usd']
        for at, (seconds, paid) in halves.items():
            value = level.get(int(at // 3600) * 3600)
            if seconds / 3600 < COMPARE_MIN_HOURS or value is None:
                continue
            i = bisect.bisect_right(WORTH_EDGES, value) - 1
            counts[i] += 1
            usd[i] += paid
            hours[i] += seconds / 3600
            level_hours += value * seconds / 3600
        if any(counts) or level:
            worth[model] = {
                'bins': [
                    [n, round(paid / warm, 6) if n else None]
                    for n, paid, warm in zip(counts, usd, hours)
                ],
                **per_level(usd, level_hours),
                'now': worth_now(level, now),
                'usual': worth_usual(level, now),
            }
    return {
        'at': now,
        'from': start,
        'to': min(end, now),
        'edges': list(COMPARE_EDGES),
        'models': models,
        # Absent without prices or the network file: the page keeps request load.
        **({'worth': {'edges': list(WORTH_EDGES), 'models': worth}} if levels else {}),
        'scope': 'This Mac · settled inference credits · solo models · local time',
    }
