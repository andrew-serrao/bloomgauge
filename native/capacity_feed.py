"""The public capacity feed, read for this Mac: load per warm provider, short model names, recent
windows and the usual level, and this Mac's paid work on a model.

The feed is opt_network in history.sqlite3 (~every 30 s per model: active, queued and warm
providers). pressure = (active + queued) / max(warm, 1), the load one more request meets; joining =
(active + queued) / (warm + 1), the load this Mac would see on a model once it joins
(demand_curves.current_pressure). Readers: the switch rules (switch_rules.py), the starved-home
lane's paid-work check (starved_excursions.py) and model names in the Manager's words.

Beta 58: what was left of the demand-spike lane (B14, spike_excursions.py; retired Oct 6 after it
lost money in the backtest on every class and on both of its real trips, deleted in 58). The
Manager's one rule (excursions.py) catches the demand worth catching. Old ledger and history rows
keep kind 'spike' and still read (day_detail.py, lib/day-detail.ts).
"""

import copy, logging, math, re, statistics, threading
from decimal import ROUND_HALF_UP, Decimal
from collections import defaultdict

log = logging.getLogger('bloom.capacity_feed')

USUAL_FLOOR = 0.05  # per warm provider: a near-zero usual can't turn every blip into a spike
FALLBACK_SECONDS = 3600  # without a time-of-day usual: yesterday within an hour of this time
FALLBACK_MIN_SAMPLES = 120  # an hour of 30-second samples
USUAL_CACHE_SECONDS = 300  # as demand_alerts refreshes its usual levels


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def rounded(v, digits=4):
    return round(v, digits) if finite(v) else None


def pressure(active, queued, warm):
    return (active + queued) / max(warm, 1)


def joining(active, queued, warm):
    """The pressure this Mac would see on a model once it joins: one more warm provider
    (demand_curves.current_pressure for a model it isn't serving)."""
    return (active + queued) / (max(warm, 0) + 1)


# Load now, one definition (the 1.63 consistency audit): the median of the newest 5-minute window of
# the latest-sample-per-30-s readings, needing MIN_SAMPLES of them and a newest one under
# FRESH_SECONDS old. The switch rules arm on it and the Overview card, the Pulse and the Pay now
# Load line show it (model_demand adds it to /api/network/models as `nowPressure`).
WINDOW_SECONDS = 300
MIN_SAMPLES = 5  # of ~10 per window
FRESH_SECONDS = 120


def now_pressure(h, models, now):
    """model -> the load now (requests per warm Mac) as the switch rules read it, or None when
    the newest window has under MIN_SAMPLES readings or the newest reading is stale."""
    models = list(models)
    samples = capacity_samples(h, models, now - WINDOW_SECONDS, now)
    out = {}
    for model in models:
        seen = sorted(s for s in samples.get(model, ()) if finite(s[0]) and finite(s[1]))
        window = windows(seen, now, WINDOW_SECONDS, 1, MIN_SAMPLES)[0]
        fresh = bool(seen) and now - seen[-1][0] <= FRESH_SECONDS
        out[model] = window['pressure'] if fresh else None
    return out


def short(model):
    """'EigenLabs/Qwen3.8-27B-4bit-mtp' -> 'Qwen 3.8', 'gemma-4-26b-qat-4bit' -> 'gemma'."""
    name = str(model).split('/')[-1]
    parts = name.split('-')
    head = '-'.join(parts[:2]) if parts[0].lower() == 'gpt' and len(parts) > 1 else parts[0]
    return re.sub(r'(?<=[A-Za-z])(?=\d)', ' ', head) or str(model)


def label(model, rows=None):
    """A model in copy: the catalog's name, else the app's one name made from the id
    (serving_health.label, lib/model-label.ts): 'Gemma 4 26B', 'Qwen 3.5 35B A3B', never the
    family word alone. Never fails a decision over a name."""
    import serving_health

    row = (rows or {}).get(model) or {}
    name = row.get('name')
    try:
        catalog = [{'id': model, 'name': name}] if isinstance(name, str) and name else None
        return serving_health.label(model, catalog) or str(model)
    except Exception:
        return str(model)


def windows(samples, now, seconds, count, min_samples):
    """The last `count` windows of `seconds` up to now, oldest first: {'start', 'end', 'samples',
    'pressure', 'joining'} with the medians of (at, pressure, joining) samples (None below
    min_samples; joining also None unless every sample has one: (at, pressure) pairs have none)."""
    out = []
    for k in range(count, 0, -1):
        start, end = now - k * seconds, now - (k - 1) * seconds
        seen = [s for s in samples if start < s[0] <= end]
        joins = [s[2] for s in seen if len(s) > 2 and finite(s[2])]
        enough = len(seen) >= min_samples
        out.append(
            {
                'start': start,
                'end': end,
                'samples': len(seen),
                'pressure': statistics.median([s[1] for s in seen]) if enough else None,
                'joining': statistics.median(joins) if enough and len(joins) == len(seen) else None,
            }
        )
    return out


def pay_summary(cal):
    """The calibration the $ test read (R4): {'status', 'at', 'curvesFrom', 'rho'} or None."""
    if not isinstance(cal, dict):
        return None
    return {
        'status': cal.get('status'),
        'at': cal.get('at'),
        'curvesFrom': cal.get('curvesFrom'),
        'rho': rounded(cal.get('rho'), 4),
    }


def load(value):
    """Requests per warm provider as the Overview writes them (lib/pay-zones.ts pressureText, the
    one text for Load; pinned by load_text_cases.json): 1.2, 1.8, 2, 0.43, 0.5, 0.05. From 1 up one
    decimal, under 1 two, a trailing zero dropped, halves rounded up as JavaScript's toFixed does."""
    if not finite(value):
        return '?'
    if value == 0:
        return '0'
    digits = '0.1' if value >= 1 else '0.01'
    text = str(Decimal(value).quantize(Decimal(digits), rounding=ROUND_HALF_UP))
    return text.rstrip('0').rstrip('.') if '.' in text else text


def per_mac(value):
    if not finite(value):
        return 'unknown load'
    text = load(value)
    return '%s %s per warm Mac' % (text, 'request' if text == '1' else 'requests')


def capacity_samples(h, models, start, end):
    """model -> [(at, pressure, joining)] from history `h`'s public capacity feed (opt_network),
    the latest sample per 30 s in (start, end]: joining is the pressure this Mac would see once it
    joins (load / (warm + 1))."""
    if not models:
        return {}
    with h.lock:
        found = h.db.execute(
            'SELECT model,at,active,queued,warm FROM opt_network WHERE model IN (%s) '
            'AND at>? AND at<=? ORDER BY at' % ','.join('?' * len(models)),
            (*models, start, end),
        ).fetchall()
    buckets = defaultdict(dict)
    for model, at, active, queued, warm in found:
        if all(finite(v) and 0 <= v <= 1e12 for v in (active, queued, warm)):
            buckets[model][int(at // 30)] = (
                at,
                pressure(active, queued, warm),
                joining(active, queued, warm),
            )
    return {model: sorted(b.values()) for model, b in buckets.items()}


class FeedReader:
    """This Mac's pay calibration, capacity samples, usual levels and paid work, for the switch rules
    (switch_rules.RuleData) and the starved-home lane (starved_excursions: paid)."""

    def __init__(self, optimizer):
        self.o = optimizer
        self.lock = threading.Lock()
        self.usual_cache = (None, {})

    def pay(self, live, home, now):
        """R4: this Mac's pay calibration for `home` with its curves (pay_calibration.
        PayCalibration.current, which caches it), or a status-only dict: the $ test arms nothing
        without a usable one."""
        calibrator = getattr(self.o, 'pay_calibration', None)
        if calibrator is None:
            return {'status': 'unavailable', 'home': home, 'at': now}
        live = live or {}
        try:
            return calibrator.current(live.get('account', ''), live.get('device', ''), home, now)
        except Exception:
            log.exception('Pay calibration failed; no pay estimate')
            return {'status': 'error', 'home': home, 'at': now}

    def samples(self, models, start, end):
        """capacity_samples on this optimizer's history."""
        return capacity_samples(self.o.h, models, start, end)

    def usual(self, models, now):
        """model -> {'pressure', 'scope'}, cached USUAL_CACHE_SECONDS: demand_alerts.usual_levels'
        time-of-day median, else yesterday's median within FALLBACK_SECONDS of this time."""
        key = (tuple(models), int(now // USUAL_CACHE_SECONDS))
        with self.lock:
            if self.usual_cache[0] == key:
                return copy.deepcopy(self.usual_cache[1])
        from demand_alerts import usual_levels  # the app's one definition of "usual"
        from demand_baselines import read_view

        value = {}
        try:
            with read_view(self.o.store) as view:
                with view.h.lock:
                    levels = usual_levels(view.h.db, list(models), now)
                    scope = lambda k: (levels.get(k) or {}).get('baselineScope')
                    missing = [k for k in models if scope(k) != 'daytype_hour']
                    fallback = self.yesterday(view.h.db, missing, now) if missing else {}
            for k in models:
                level = levels.get(k) or {}
                base = level.get('baselinePressure')
                if level.get('baselineScope') == 'daytype_hour' and finite(base):
                    value[k] = {'pressure': base, 'scope': 'time-of-day'}
                elif finite(fallback.get(k)):
                    value[k] = {'pressure': fallback[k], 'scope': 'yesterday'}
        except Exception:
            log.exception('Could not read usual network demand')
        with self.lock:
            self.usual_cache = (key, value)
        return copy.deepcopy(value)

    @staticmethod
    def yesterday(db, models, now):
        """model -> median pressure yesterday within FALLBACK_SECONDS of this time of day."""
        start, end = now - 86400 - FALLBACK_SECONDS, now - 86400 + FALLBACK_SECONDS
        buckets = defaultdict(dict)
        for model, at, active, queued, warm in db.execute(
            'SELECT model,at,active,queued,warm FROM opt_network WHERE model IN (%s) '
            'AND at>=? AND at<? ORDER BY at' % ','.join('?' * len(models)),
            (*models, start, end),
        ):
            if all(finite(v) and 0 <= v <= 1e12 for v in (active, queued, warm)):
                buckets[model][int(at // 30)] = pressure(active, queued, warm)
        return {
            model: statistics.median(b.values())
            for model, b in buckets.items()
            if len(b) >= FALLBACK_MIN_SAMPLES
        }

    def paid(self, live, model, started, now):
        """{'model', 'since', 'lastAt'}: this Mac's latest paid job on `model` since the excursion
        started (a ready minute with jobs, counted at its end, or a credit), or lastAt None."""
        account, device = (live or {}).get('account', ''), (live or {}).get('device', '')
        if not finite(started):
            return None
        h = self.o.h
        with h.lock:
            minute = h.db.execute(
                'SELECT MAX(at) FROM opt_ready_minutes WHERE account=? AND device=? AND model=? '
                'AND jobs>0 AND at>=?',
                (account, device, model, int(started // 60) * 60),
            ).fetchone()[0]
            credit = h.db.execute(
                'SELECT MAX(at) FROM opt_credits WHERE account=? AND model=? AND micro_usd>0 '
                'AND at>=? AND provider IN (SELECT provider FROM opt_identity WHERE device=?)',
                (account, model, started, device),
            ).fetchone()[0]
        seen = [v for v in (minute + 60 if finite(minute) else None, credit) if finite(v)]
        return {'model': model, 'since': started, 'lastAt': min(max(seen), now) if seen else None}
