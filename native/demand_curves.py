"""Shadow per-model pay curves: this Mac's paid $/warm-hour against the model's
network pressure (active+queued requests per warm provider).

Each model's curve is level * (pressure + 0.01) ** exponent, fitted to half-hour
steady-state pay and pulled toward a pooled curve when its own history is thin.
A model never run here gets the pooled curve with a wide range.

Predictions are logged and scored against later warm runs. They never start or block a
switch on their own, but through pay_calibration (this curve times the R3 factor) they rank
switch rules that are armed together (switch_rules.py: the best calibrated pay goes first), and
R3's factor scales the Manager's evidence that is not from peers (excursions.py).
Published prices and this Mac's throughput are deliberately unused: on this
Mac's own history (Sep 25, 2026) adding either made cross-model predictions
worse than pressure alone.

Shared starting curves (shared_priors.py) replace the pooled curve as the
pull target for a model that has one, so a model new to this Mac starts from
what it paid elsewhere instead of from the typical model here. A model never
run here reads its shared curve with a wider range: wider again from other
hardware, from few Macs ('thin'), or outside the demand it was measured at
('pressureSpan').
"""

import math
import threading

from model_combinations import members

METHOD_VERSION = 'pressure-curve-v1'
LOOKBACK_SECONDS = 30 * 86400
PERIOD_SECONDS = 1800
MIN_PERIOD_MINUTES = 10
# Routing ramp: after a model becomes warm the network takes a while to send
# this Mac work. Minutes before the first paid minute (at most 15) are not
# steady-state pay. A gap over 5 minutes starts a new warm stretch.
RAMP_LIMIT_SECONDS = 900
STRETCH_GAP_SECONDS = 300
HALF_LIFE_SECONDS = 7 * 86400
PRESSURE_FLOOR = 0.01
EXPONENTS = [i / 20 for i in range(0, 41)]  # 0 .. 2
PRIOR_HOURS = 0.5  # pull of a model's level toward the pooled curve, in warm hours
PRIOR_SLOPE = 3.0  # pull of its exponent, in warm hours x (log pressure)^2
SHARED_HOURS = 2.0  # pull of a shared starting curve's level, in warm hours
OWN_RANGE_PERIODS = 8  # periods before a model's own residuals set its range
EXTRAPOLATION_LOG = 0.35  # about 1.4x beyond the pressures a model was measured at
RECENT_SECONDS = 1800
RECENT_WEIGHT = 0.7
# Beyond two requests per warm provider, more network demand stopped adding
# pay in proportion; without a cap, thin histories extrapolated spikes 3x high.
SATURATION = 2.0
# The summary's demand bands: the public network file's pay-vs-demand bins (edges of the model's
# pressure), so a band here lines up with a band there. A band needs this many warm hours to be sent.
BIN_EDGES = (0.0, 0.1, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0, math.inf)
BIN_MIN_HOURS = 0.5
# A shared curve from few Macs, windows or days (shared_priors 'thin'): its range widens again.
THIN_WIDEN = (0.8, 1.25)


def finite(v):
    return type(v) in (int, float) and math.isfinite(v)


# -- A change in how Darkbloom pays (the hosted network file's `epoch`) ------------------------
#
# Darkbloom stopped the tiny-request flood on Oct 25 2026 (about 20:00 UTC) and pay per load moved
# with it, by chip. A curve fitted on 30 days of this Mac's own pay (7-day half-life) kept reading
# the old pay for weeks. When the file carries an epoch, a period from before it is multiplied by
# the measured new-to-old pay ratio of this Mac's class for that model (network_view.pay_rebase:
# the class's own ratio for the model, else its Gemma ratio, else the model-wide one), and the
# curve is then fitted twice: on all of those periods, and on the periods since the epoch alone,
# pulled toward the first (SHARED_HOURS). With no post-epoch pay yet it is the first; with a day of
# it, mostly this Mac's own new pay; a Mac that moved differently from its class follows itself as
# soon as it has the hours. A model with no ratio at all has its pre-epoch periods dropped.
# Backtest on the network's hourly class rows standing in for a Mac's own history (22 clean hours,
# no look-ahead, median error of the next 4 hours' $/h): this fit 43% against 71% for the old one,
# and 38% against 180% on M5 Pro, the hardware most Macs here are; a hard cut at the epoch was
# 42% (worse on M4 and M5 Pro). With no epoch in the file nothing here runs.
_epoch_lock = threading.Lock()
pay_epoch_source = None  # callable returning {'at', 'models': {model: ratio}, 'default'} or None


def set_pay_epoch_source(source):
    global pay_epoch_source
    with _epoch_lock:
        pay_epoch_source = source


def pay_epoch(now):
    """The epoch in force at `now` ({'at', 'models', 'default'}), or None: none in the file, not yet
    reached, or a source that fails (the curves are then fitted as before)."""
    with _epoch_lock:
        source = pay_epoch_source
    if source is None:
        return None
    try:
        e = source()
    except Exception:
        return None
    if not isinstance(e, dict) or not finite(e.get('at')) or not now > e['at']:
        return None
    return e


def scale_before(e):
    """Pay from before this time is scaled to the new pay. The file leaves a stretch before the
    epoch out of its own "before" figures (epoch.skip_from: Oct 23 to 25, pay already on its way
    down), so the ratios do not describe it and its minutes stand as they were."""
    t = e.get('scaleBefore')
    return t if finite(t) and t <= e['at'] else e['at']


def epoch_signature(now):
    """What the epoch in force at `now` says (its time, ratios and default), or None without one:
    a cache of curves fitted under it is stale when this differs."""
    e = pay_epoch(now)
    if e is None:
        return None
    return (e['at'], scale_before(e), tuple(sorted((e.get('models') or {}).items())), e.get('default'))


def epoch_moved(a, b, tolerance=0.1):
    """True when two epoch_signature values differ enough to refit: another time, another set of
    models, or a ratio that moved by more than `tolerance` (the site re-measures hourly; a few
    percent is noise and must not drop cached fits)."""
    if a is None or b is None:
        return a is not b
    if a[0] != b[0] or a[1] != b[1]:
        return True
    first, second = dict(a[2]), dict(b[2])
    if first.keys() != second.keys():
        return True

    def moved(x, y):
        if x is None or y is None:
            return x is not y
        return abs(x - y) > tolerance * max(abs(x), abs(y))

    return moved(a[3], b[3]) or any(moved(first[k], second[k]) for k in first)


def epoch_ratio(e, model):
    """The new-to-old pay ratio for `model` (above 0), or None when the file has none to give."""
    for r in ((e.get('models') or {}).get(model), e.get('default')):
        if finite(r) and r > 0:
            return r
    return None


def rebase_minutes(minutes, e, model, now, drop=True):
    """Paid minutes ({'at', 'usd', ...}) with those before the epoch scaled to the new pay (dropped
    where the file has no ratio for the model, unless `drop` is False: then kept as they were).
    `e` None: the minutes as given. A scaled minute
    carries 'rebased', which every step here honors: scaling twice, whichever reader got there
    first, is not possible."""
    if not e or not minutes:
        return minutes
    ratio = epoch_ratio(e, model)
    out = []
    cut = scale_before(e)
    for m in minutes:
        at, usd = (m.get('at'), m.get('usd')) if isinstance(m, dict) else (None, None)
        if not finite(at) or not finite(usd) or at >= cut or m.get('rebased'):
            out.append(m)  # a row that is not ours to read is left for its reader to refuse
        elif ratio is not None:
            out.append({**m, 'usd': m['usd'] * ratio, 'rebased': True})
        elif not drop:
            out.append(m)
    return out


def rebase_usd(e, model, usd_between, start, end):
    """The pay of `model` over [start, end) from `usd_between(a, b)` (a ledger of what was
    credited), the part before the epoch's cut scaled by the model's ratio like the minutes are.
    Without an epoch, or a ratio, the pay as the ledger has it."""
    ratio = epoch_ratio(e, model) if e else None
    if ratio is None:
        return usd_between(start, end)
    cut = min(end, scale_before(e))
    if start >= cut:
        return usd_between(start, end)
    early = usd_between(start, cut) * ratio
    return early + (usd_between(cut, end) if end > cut else 0.0)


def rebase_evidence(evidence, now):
    """warm_evidence's shape ({model: {'minutes': [...]}}) with each solo model's earlier minutes on
    the new pay (rebase_minutes; a model the file has no ratio for keeps its minutes, so no history
    day or served-here fact disappears). For readers of what pay to EXPECT (the matched-history estimate,
    the Manager's home and trial comparisons); charts and reports of what was earned keep the
    evidence as it was. The same object when no epoch is in force."""
    e = pay_epoch(now)
    if e is None or not isinstance(evidence, dict):
        return evidence
    return {
        model: (
            {**value, 'minutes': rebase_minutes(value.get('minutes') or [], e, model, now, False)}
            if isinstance(value, dict) and len(members(model)) == 1
            else value
        )
        for model, value in evidence.items()
    }


def rebase_points(points, e, model):
    """(all periods in the new pay, the periods since the epoch): points' earlier periods scaled
    unless they already are (from rebased minutes)."""
    ratio = epoch_ratio(e, model)
    post = [p for p in points if p['at'] >= e['at']]
    if ratio is None:
        return [p for p in points if p['at'] >= scale_before(e) or p.get('rebased')], post
    return [
        p
        if p['at'] >= scale_before(e) or p.get('rebased')
        else {**p, 'usdPerHour': p['usdPerHour'] * ratio, 'rebased': True}
        for p in points
    ], post


def steady(minutes):
    output, start, paid, previous = [], None, False, None
    for m in sorted(minutes, key=lambda m: m['at']):
        if previous is None or m['at'] - previous > STRETCH_GAP_SECONDS:
            start, paid = m['at'], False
        previous = m['at']
        paid = paid or m['usd'] > 0
        if paid or m['at'] - start >= RAMP_LIMIT_SECONDS:
            output.append(m)
    return output


def summarize(rows):
    seconds = sum(m['seconds'] for m, _ in rows)
    return {
        'hours': seconds / 3600,
        'usdPerHour': sum(m['usd'] for m, _ in rows) * 3600 / seconds,
        'pressure': sum(p * m['seconds'] for m, p in rows) / seconds,
    }


def periods(minutes, network, now):
    """Half-hour steady-state pay joined to that model's per-minute pressure."""
    groups = {}
    for m in steady(minutes):
        n = network.get(m['at'])
        if n is None or m['at'] + 60 > now - 120 or not finite(n.get('pressure')):
            continue
        groups.setdefault(int(m['at'] // PERIOD_SECONDS) * PERIOD_SECONDS, []).append(
            (m, n['pressure'])
        )
    return [
        {'at': at, **summarize(rows), **({'rebased': True} if any(m.get('rebased') for m, _ in rows) else {})}
        for at, rows in sorted(groups.items())
        if len(rows) >= MIN_PERIOD_MINUTES
    ]


def recent(minutes, network, now):
    """The last half hour of steady pay, when at least 10 minutes joined to pressure."""
    rows = [
        (m, network[m['at']]['pressure'])
        for m in steady(minutes)
        if now - 120 - RECENT_SECONDS <= m['at']
        and m['at'] + 60 <= now - 120
        and finite((network.get(m['at']) or {}).get('pressure'))
    ]
    return {'minutes': len(rows), **summarize(rows)} if len(rows) >= MIN_PERIOD_MINUTES else None


def shape(pressure, exponent):
    return (min(max(0, pressure), SATURATION) + PRESSURE_FLOOR) ** exponent


def weighted(points, now):
    return [
        (
            p['pressure'],
            p['usdPerHour'],
            p['hours'] * 0.5 ** (max(0, now - p['at']) / HALF_LIFE_SECONDS),
        )
        for p in points
    ]


def level(rows, exponent, prior=None, hours=PRIOR_HOURS):
    """Least-squares level for a fixed exponent, pulled toward the prior's level."""
    sgy = sum(w * shape(p, exponent) * y for p, y, w in rows)
    sgg = sum(w * shape(p, exponent) ** 2 for p, y, w in rows)
    if prior is None:
        return sgy / sgg if sgg > 0 else None
    typical = sgg / sum(w for _, _, w in rows) if rows else 1
    return (sgy + hours * typical * prior) / (sgg + hours * typical)


def error(rows, exponent, k):
    return sum(w * (y - k * shape(p, exponent)) ** 2 for p, y, w in rows)


def quartiles(ratios):
    """Weighted 25th and 75th percentiles of (ratio, weight) pairs."""
    ratios = sorted(ratios)
    total = sum(w for _, w in ratios)
    if not total:
        return None

    def at(f):
        seen = 0.0
        for r, w in ratios:
            seen += w
            if seen >= f * total:
                return r
        return ratios[-1][0]

    return at(0.25), at(0.75)


def pooled_curve(points, now):
    """One exponent shared by every model (each keeps its own level); level of a typical model."""
    groups = {m: weighted(rows, now) for m, rows in points.items() if rows}
    if not groups:
        return None
    best = min(
        EXPONENTS,
        key=lambda e: sum(error(rows, e, level(rows, e) or 0) for rows in groups.values()),
    )
    everything = [r for rows in groups.values() for r in rows]
    k = level(everything, best)
    if not k:
        return None
    ratios = [(y / (k * shape(p, best)), w) for p, y, w in everything]
    hours = {m: sum(p['hours'] for p in points[m]) for m in groups}
    levels = [
        ((level(groups[m], best) or 0) / k, min(hours[m], 10)) for m in groups if hours[m] >= 2
    ]
    return {
        'exponent': best,
        'level': k,
        'range': quartiles(ratios),
        'levels': quartiles(levels) if levels else None,
    }


def model_curve(points, now, pooled, shared=None):
    rows = weighted(points, now)
    target = shared or pooled
    if not rows:
        return {
            'exponent': target['exponent'],
            'level': target['level'],
            'range': None,
            'hours': 0,
            'periods': 0,
            'xmin': None,
            'xmax': None,
            'shared': bool(shared),
        }
    xs = [math.log(p + PRESSURE_FLOOR) for p, _, _ in rows]
    total = sum(w for _, _, w in rows)
    mean = sum(w * x for (_, _, w), x in zip(rows, xs)) / total
    spread = sum(w * (x - mean) ** 2 for (_, _, w), x in zip(rows, xs))
    own = min(EXPONENTS, key=lambda e: error(rows, e, level(rows, e) or 0))
    # Pressure spread decides how much a model's own data can move its exponent.
    exponent = (spread * own + PRIOR_SLOPE * target['exponent']) / (spread + PRIOR_SLOPE)
    k = level(rows, exponent, target['level'], SHARED_HOURS if shared else PRIOR_HOURS)
    ratios = [(y / (k * shape(p, exponent)), w) for p, y, w in rows] if k > 0 else []
    return {
        'exponent': exponent,
        'level': k,
        'hours': sum(p['hours'] for p in points),
        'periods': len(points),
        'range': quartiles(ratios) if len(points) >= OWN_RANGE_PERIODS else None,
        'xmin': min(xs),
        'xmax': max(xs),
        'shared': bool(shared),
    }


def rebased_curve(points, post, now, pooled, pooled_post, shared=None):
    """model_curve for a model whose earlier periods were scaled to the new pay: all of `points`
    (what stands behind the curve, and its spread), then the periods since the epoch alone,
    pulled toward the fit of all of them. Without periods since the epoch it is that first fit."""
    base = model_curve(points, now, pooled, shared)
    if not post or pooled_post is None:
        return base
    own = model_curve(post, now, pooled_post, {'level': base['level'], 'exponent': base['exponent']})
    rows = weighted(points, now)
    k = own['level']
    ratios = [(y / (k * shape(p, own['exponent'])), w) for p, y, w in rows] if k > 0 else []
    return {
        **base,
        'exponent': own['exponent'],
        'level': k,
        'range': quartiles(ratios) if ratios and len(points) >= OWN_RANGE_PERIODS else None,
        'rebased': len(post),
    }


def curves_for(points, now, shared=None):
    """(pooled curve, {model: curve}, {model: periods in the new pay}) for periods per model, the
    one place the pay epoch enters: with an epoch in force the earlier periods are scaled first
    (rebase_points) and each curve is rebased_curve. Without one it is pooled_curve and
    model_curve exactly. `shared`: {model: starting curve}."""
    shared = shared or {}
    e = pay_epoch(now)
    if e is None:
        pooled = pooled_curve(points, now)
        if pooled is None:
            return None, {}, points
        return pooled, {m: model_curve(rows, now, pooled, shared.get(m)) for m, rows in points.items()}, points
    both = {m: rebase_points(rows, e, m) for m, rows in points.items()}
    scaled = {m: a for m, (a, _) in both.items()}
    post = {m: b for m, (_, b) in both.items()}
    pooled = pooled_curve(scaled, now)
    if pooled is None:
        return None, {}, scaled
    pooled_post = pooled_curve({m: rows for m, rows in post.items() if rows}, now)
    return (
        pooled,
        {
            m: rebased_curve(scaled[m], post[m], now, pooled, pooled_post, shared.get(m))
            for m in scaled
        },
        scaled,
    )


def predict(curve, pooled, pressure, latest=None, factor=1.0):
    """factor: this Mac's out-of-sample calibration for the model (pay_calibration, R3; 1 for
    the home model). It scales the curve before the recent half hour is compared with it."""
    value = factor * curve['level'] * shape(pressure, curve['exponent'])
    # Pay that ran above or below the curve in the last half hour tends to
    # persist: carry part of that gap forward, scaled to today's pressure.
    adjustment = None
    if latest:
        expected = factor * curve['level'] * shape(latest['pressure'], curve['exponent'])
        if expected > 0:
            weight = RECENT_WEIGHT * min(1, latest['minutes'] * 60 / RECENT_SECONDS)
            adjustment = weight * (latest['usdPerHour'] / expected - 1)
            value *= 1 + adjustment
    low, high = curve['range'] or curve.get('sharedRange') or pooled['range'] or (1, 1)
    # Same convention as the matched estimator: the range always spans the estimate.
    low, high = min(low, 0.85), max(high, 1.15)
    span = None
    if not curve['periods'] and curve.get('shared'):
        # Measured on other Macs or earlier here: routing differs, and more so on other hardware.
        low, high = (
            (low * 0.7, high * 1.3) if curve.get('sameHardware', True) else (low * 0.55, high * 1.6)
        )
        if curve.get('thin'):
            low, high = low * THIN_WIDEN[0], high * THIN_WIDEN[1]
        if curve.get('pressureSpan'):
            span = [math.log(v + PRESSURE_FLOOR) for v in curve['pressureSpan']]
    elif not curve['periods'] and pooled['levels']:
        # Never run here: the level itself is uncertain across models.
        low, high = low * min(1, pooled['levels'][0]), high * max(1, pooled['levels'][1])
    x = math.log(max(0, pressure) + PRESSURE_FLOOR)
    outside = (
        max(0, curve['xmin'] - x, x - curve['xmax'])
        if curve['periods']
        else max(0, span[0] - x, x - span[1])
        if span
        else 0
    )
    widen = math.exp(0.5 * outside)
    return {
        'usdPerHour': value,
        'lower': value * low / widen,
        'upper': value * high * widen,
        'extrapolated': outside > EXTRAPOLATION_LOG,
        'recentAdjustment': adjustment,
    }


def current_pressure(signal, serving, now):
    """Pressure this Mac would see now. A model it isn't serving gains one warm provider: this Mac."""
    fresh = (
        finite(signal.get('observedAt'))
        and 0 <= now - signal['observedAt'] < 90
        and signal.get('status') != 'stale'
        and signal.get('coverage', 0) >= 0.8
    )
    load, warm = signal.get('load'), signal.get('warmProviders')
    if not fresh or not finite(load) or load < 0 or not finite(warm) or warm < 0:
        return None
    if serving:
        pressure = signal.get('pressure')
        return pressure if finite(pressure) and pressure >= 0 and warm >= 1 else None
    return load / (warm + 1)


def build(evidence, network, signals, current, now, shared=None, calibration=None):
    """Predicted steady $/warm-hour right now for every solo model with evidence or a signal.

    shared: optional {model: {'level', 'exponent', 'range'}} starting curves.
    calibration: optional pay_calibration (R3): every model but its home is scaled by
    pay_calibration.factor, and each row says by how much ('calibration')."""
    import pay_calibration  # it fits curves with this module

    shared = shared or {}
    serving = set(members(current)) if current else set()
    models = sorted(m for m in set(evidence) | set(signals) if len(members(m)) == 1)
    points = {
        m: periods(evidence.get(m, {}).get('minutes', []), network.get(m, {}), now) for m in models
    }
    pooled, fitted, points = curves_for(points, now, shared)
    if pooled is None and shared:
        # A Mac with no paid history yet: shared curves alone. Models without
        # one get the middle shared curve with the widest range.
        middle = sorted(shared.values(), key=lambda c: c['level'])[len(shared) // 2]
        pooled = {
            'exponent': middle['exponent'],
            'level': middle['level'],
            'range': (0.5, 1.5),
            'levels': None,
        }
        fitted = {m: model_curve(points[m], now, pooled, shared.get(m)) for m in models}
    if pooled is None:
        return {}
    output = {}
    for m in models:
        prior = shared.get(m)
        curve = fitted[m]
        if prior and not curve['periods']:
            curve['sharedRange'] = prior.get('range')
            curve['sameHardware'] = prior.get('sameHardware', True)
            curve['thin'] = bool(prior.get('thin'))
            curve['paysRarely'] = bool(prior.get('paysRarely'))
            curve['pressureSpan'] = prior.get('pressureSpan')
        row = {
            'basis': 'measured'
            if curve['hours'] >= 2 and curve['periods'] >= 4
            else 'limited'
            if curve['periods']
            else 'shared'
            if prior
            else 'prior',
            'hours': curve['hours'],
            'periods': curve['periods'],
            'exponent': curve['exponent'],
            'pressure': current_pressure(signals.get(m) or {}, m in serving, now),
            'serving': m in serving,
            'usdPerHour': None,
            'lower': None,
            'upper': None,
            'extrapolated': False,
            'recentAdjustment': None,
            'calibration': pay_calibration.describe(calibration, m),
        }
        if row['basis'] == 'shared':
            # For the label: this class's curve (the app passes no other:
            # shared_priors.class_curves), few Macs so far, rarely earns.
            row['sameHardware'] = bool(curve.get('sameHardware', True))
            row['thin'] = bool(curve.get('thin'))
            row['paysRarely'] = bool(curve.get('paysRarely'))
        if row['pressure'] is not None:
            latest = recent(evidence.get(m, {}).get('minutes', []), network.get(m, {}), now)
            row.update(
                predict(
                    curve, pooled, row['pressure'], latest, pay_calibration.factor(calibration, m)
                )
            )
        output[m] = row
    return output


def steady_rate(minutes, start, end):
    """Realized steady $/warm-hour of whole warm minutes in [start, end)."""
    rows = [m for m in steady(minutes) if start <= m['at'] and m['at'] + 60 <= end]
    seconds = sum(m['seconds'] for m in rows)
    return (sum(m['usd'] for m in rows) * 3600 / seconds if seconds else None), len(rows)


def bands(points):
    """This model's steady pay by demand band: [hours, $ per warm hour] per band of BIN_EDGES (the
    warm-hour weighted mean of its half-hour periods), None for a band under BIN_MIN_HOURS. No
    times, only how much was measured and what it paid at that demand."""
    hours = [0.0] * (len(BIN_EDGES) - 1)
    usd = [0.0] * (len(BIN_EDGES) - 1)
    for p in points:
        if not (finite(p.get('pressure')) and finite(p.get('hours')) and finite(p.get('usdPerHour'))):
            continue
        if p['hours'] <= 0 or p['usdPerHour'] < 0:
            continue
        for i in range(len(hours)):
            if BIN_EDGES[i] <= p['pressure'] < BIN_EDGES[i + 1]:
                hours[i] += p['hours']
                usd[i] += p['usdPerHour'] * p['hours']
                break
    return [
        [round(h, 1), round(u / h, 5)] if h >= BIN_MIN_HOURS else None
        for h, u in zip(hours, usd)
    ]


def summary(evidence, network, now, min_hours=2, min_periods=4):
    """This Mac's own fitted curve per model with enough steady pay: the shape
    shared-priors.json uses, plus `bins`, its steady pay by demand band. No times, amounts or
    identities, only the curve and the bands."""
    models = sorted(m for m in evidence if len(members(m)) == 1)
    points = {m: periods(evidence[m].get('minutes', []), network.get(m, {}), now) for m in models}
    pooled, fitted, points = curves_for(points, now)
    if pooled is None:
        return {}
    out = {}
    for m in models:
        c = fitted[m]
        if c['hours'] >= min_hours and c['periods'] >= min_periods and c['level'] > 0:
            rng = c['range'] or pooled['range']
            out[m] = {
                'level': round(c['level'], 5),
                'exponent': round(c['exponent'], 4),
                'range': [round(rng[0], 3), round(rng[1], 3)] if rng else None,
                'hours': round(c['hours'], 1),
                'periods': c['periods'],
                'bins': bands(points[m]),
            }
    return out
