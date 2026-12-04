"""How long after a model switch the first paid request comes: the one line the switch
confirmations show, and the wait term of the Manager's switch cost (R6).

Why it varies (BK Strategy Lab, Oct 2, work/strategy-lab-2026-10-01/out/firstjob.md): Darkbloom
keeps no queue per provider. Each request picks among the eligible Macs by forecast time to first
token; deadline-bound requests only go to Macs measured in the last 2 minutes, and a switch clears
this Mac's measurements. Requests already queued for a model are handed out the moment it loads.
On Andrew's 158 switches (Sep 8 - Oct 2; the first paid credit on the new model after it was
warm and verified, censored at the next switch or 2 h), split by the model's network demand in
the 5 minutes before (pressure = (active + queued) requests per warm Mac):
  busy (>= 0.5): median 1.2 min, 60% within 2 min, 17% over 10 min, mean 5.4 min (capped 60);
  quiet (< 0.5): median 5.1 min, 38% within 2 min, 24% over 10 min, mean 7.7 min.
A walk-forward empirical model split this way is calibrated (50% inside its 25-75% range) but
wide; a steady-rate (exponential) model is not (7%).

The confirmation's line (estimate): requests queued for the model right now (public capacity
`queued` > 0) -> they're handed out as it loads; else the busy or quiet line. Once this Mac has
OWN_MIN_SWITCHES switches with a known first paid job in that demand band, its own median and
10+ min share replace the network's, labelled "on this Mac".

The switch cost's wait (wait_seconds, R6): this Mac's own mean wait in the band (each wait capped
at CAP_SECONDS) with >= OWN_MIN_SWITCHES switches there, else DEFAULT_WAIT_SECONDS (5.5 / 8 min).
It replaces the pooled FIRST_JOB_P50_SECONDS + FIRST_JOB_TAIL_SECONDS (~11.4 min,
excursions.py), which stay as named defaults. excursions.switch_cost already charges this Mac's
per-model median command -> first paid job (dead_seconds), so it adds tail_seconds: the band's
mean wait less the pooled median (as FIRST_JOB_TAIL_SECONDS was the pooled mean less the median).

Pure functions plus one cached read of history.sqlite3 (summary). No network calls.
"""

import math
import statistics
import threading
import weakref

from model_combinations import members

BUSY_PRESSURE = 0.5  # requests per warm Mac: busy at or above
OWN_MIN_SWITCHES = 20  # switches in a band with a known first paid job before "on this Mac"
SLOW_SECONDS = 600  # "waits 10+ min"
CAP_SECONDS = 3600  # each wait counts at most 60 min in the mean
HORIZON_SECONDS = 7200  # a first paid job later than 2 h after a switch is not that switch's
LOOKBACK_SECONDS = 30 * 86400
DEMAND_SECONDS = 300  # demand at a switch: the mean pressure over the 5 minutes before
CACHE_SECONDS = 600
BANDS = ('busy', 'quiet')
# Network defaults (Andrew's 158 switches, above): mean wait capped at 60 min, 5.4 and 7.7 min
# rounded up to 5.5 and 8; the medians; the 10+ min shares.
DEFAULT_WAIT_SECONDS = {'busy': 330, 'quiet': 480}
DEFAULT_MEDIAN_SECONDS = {'busy': 72, 'quiet': 306}
DEFAULT_SLOW_SHARE = {'busy': 0.17, 'quiet': 0.24}
# The pooled median wait (excursions.FIRST_JOB_P50_SECONDS, own-evidence.md §1.6): what
# excursions.dead_seconds already carries per model.
DEFAULT_P50_SECONDS = 105

QUEUED_TEXT = 'Requests are waiting for this model: work should start as soon as it’s loaded.'
NETWORK_TEXT = {
    'busy': 'First paid request usually within 2 min; about 1 in 6 switches waits 10+ min.',
    'quiet': 'First paid request usually within about 5 min; about 1 in 4 waits 10+ min.',
}


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def pressure(active, queued, warm):
    """(active + queued) requests per warm Mac, or None without a warm Mac."""
    if not finite(warm) or warm < 1:
        return None
    return max(0.0, (active if finite(active) else 0) + (queued if finite(queued) else 0)) / warm


def band(p):
    """'busy' at >= BUSY_PRESSURE requests per warm Mac, else 'quiet' (also when unknown)."""
    return 'busy' if finite(p) and p >= BUSY_PRESSURE else 'quiet'


def stats(waits):
    """{'switches', 'medianSeconds', 'meanSeconds' (each capped at CAP_SECONDS), 'slowShare'}."""
    xs = [w for w in waits if finite(w) and w >= 0]
    if not xs:
        return {'switches': 0, 'medianSeconds': None, 'meanSeconds': None, 'slowShare': None}
    return {
        'switches': len(xs),
        'medianSeconds': statistics.median(xs),
        'meanSeconds': statistics.mean(min(x, CAP_SECONDS) for x in xs),
        'slowShare': sum(1 for x in xs if x > SLOW_SECONDS) / len(xs),
    }


def summarize(observations):
    """observations [{'wait': seconds or None, 'pressure': p or None}] -> {'busy', 'quiet', 'all'}
    stats over the switches with a known first paid job."""
    known = [o for o in observations if finite(o.get('wait'))]
    out = {b: stats(o['wait'] for o in known if band(o.get('pressure')) == b) for b in BANDS}
    out['all'] = stats(o['wait'] for o in known)
    return out


def own(summary, b):
    """This Mac's stats in band `b` once it has OWN_MIN_SWITCHES there, else None."""
    s = (summary or {}).get(b) or {}
    return s if (s.get('switches') or 0) >= OWN_MIN_SWITCHES else None


def wait_seconds(summary, b):
    """R6's wait term: the expected seconds from warm and ready to the first paid job in band
    `b`: this Mac's mean (capped) with enough switches there, else DEFAULT_WAIT_SECONDS."""
    s = own(summary, b)
    return s['meanSeconds'] if s else DEFAULT_WAIT_SECONDS[b if b in BANDS else 'quiet']


def p50_seconds(summary):
    """The pooled median wait: this Mac's over every band with OWN_MIN_SWITCHES, else the
    measured DEFAULT_P50_SECONDS."""
    s = own(summary, 'all')
    return s['medianSeconds'] if s else DEFAULT_P50_SECONDS


def tail_seconds(summary, b):
    """What excursions.switch_cost adds to this Mac's per-model median (dead_seconds): the
    band's mean wait less the pooled median, never below 0."""
    return max(0.0, wait_seconds(summary, b) - p50_seconds(summary))


def minutes_text(seconds):
    if seconds < 60:
        return 'within a minute'
    return 'within about %d min' % max(1, round(seconds / 60))


def slow_text(share, switches):
    if share <= 0:
        return 'none of its last %d switches waited 10+ min' % switches
    if share > 0.5:
        return 'more than half of its switches wait 10+ min'
    return 'about 1 in %d switches waits 10+ min' % max(2, round(1 / share))


def own_text(s):
    return 'On this Mac, the first paid request usually comes %s; %s.' % (
        minutes_text(s['medianSeconds']),
        slow_text(s['slowShare'], s['switches']),
    )


def live_demand(row):
    """A public capacity row ({'active_requests', 'queued_requests', 'warm_providers'}) ->
    {'active', 'queued', 'warm'}, or None."""
    if not isinstance(row, dict):
        return None
    out = {
        'active': row.get('active_requests'),
        'queued': row.get('queued_requests'),
        'warm': row.get('warm_providers'),
    }
    return out if any(finite(v) for v in out.values()) else None


def estimate(live, summary):
    """The confirmation's line for a switch to a model with demand `live` ({'active', 'queued',
    'warm'} from the public capacity data, or None) and this Mac's history `summary`.

    {'kind': 'queued' | 'busy' | 'quiet', 'source': 'network' | 'mac', 'text', 'pressure',
     'queued', 'switches', 'medianSeconds', 'slowShare'}"""
    live = live if isinstance(live, dict) else {}
    queued = live.get('queued') if finite(live.get('queued')) else None
    p = pressure(live.get('active'), live.get('queued'), live.get('warm'))
    out = {
        'pressure': round(p, 3) if p is not None else None,
        'queued': queued,
        'switches': None,
        'medianSeconds': None,
        'slowShare': None,
    }
    if queued is not None and queued > 0:
        return {**out, 'kind': 'queued', 'source': 'network', 'text': QUEUED_TEXT}
    b = band(p)
    s = own(summary, b)
    if s:
        return {
            **out,
            'kind': b,
            'source': 'mac',
            'text': own_text(s),
            'switches': s['switches'],
            'medianSeconds': round(s['medianSeconds']),
            'slowShare': round(s['slowShare'], 3),
        }
    return {
        **out,
        'kind': b,
        'source': 'network',
        'text': NETWORK_TEXT[b],
        'medianSeconds': DEFAULT_MEDIAN_SECONDS[b],
        'slowShare': DEFAULT_SLOW_SHARE[b],
    }


# --- this Mac's history -----------------------------------------------------------------------


def demand_at(db, model, at):
    """Mean pressure of `model` over the DEMAND_SECONDS before `at` (opt_network), or None."""
    rows = db.execute(
        'SELECT active,queued,warm FROM opt_network WHERE model=? AND at>=? AND at<? AND warm>=1',
        (model, at - DEMAND_SECONDS, at),
    ).fetchall()
    values = [pressure(a, q, w) for a, q, w in rows]
    values = [v for v in values if v is not None]
    return statistics.mean(values) if values else None


def observations(db, account, device, now, lookback=LOOKBACK_SECONDS):
    """This Mac's switches in the last `lookback` (opt_events 'switched': the model warm and
    verified), solo models only: [{'at', 'model', 'wait', 'pressure'}], wait = seconds to the
    first paid job on that model from this Mac (opt_credits, base rewards excluded) before the
    next switch or HORIZON_SECONDS, else None (unknown: left out of the stats)."""
    events = db.execute(
        "SELECT at,model FROM opt_events WHERE account=? AND device=? AND kind='switched' "
        'AND at>=? AND at<=? ORDER BY at',
        (account, device, now - lookback, now),
    ).fetchall()
    out = []
    for i, (at, model) in enumerate(events):
        if len(members(model)) != 1:
            continue
        stop = min(
            events[i + 1][0] if i + 1 < len(events) else now,
            at + HORIZON_SECONDS,
            now,
        )
        row = db.execute(
            'SELECT MIN(at) FROM opt_credits WHERE account=? AND model=? AND at>=? AND at<? '
            "AND micro_usd>0 AND model!='base_reward' "
            'AND provider IN (SELECT provider FROM opt_identity WHERE device=?)',
            (account, model, at, stop, device),
        ).fetchone()
        first = row[0] if row else None
        out.append(
            {
                'at': at,
                'model': model,
                'wait': first - at if finite(first) else None,
                'pressure': demand_at(db, model, at),
            }
        )
    return out


_cache = weakref.WeakKeyDictionary()  # History -> {(account, device): (at, summary)}
_lock = threading.Lock()


def summary(history, account, device, now):
    """summarize(observations(...)) for this Mac, cached CACHE_SECONDS per history and Mac; an
    empty summary (defaults everywhere) when the history can't be read."""
    if history is None or not account or not device:
        return summarize([])
    key = (account, device)
    with _lock:
        try:
            hit = _cache.get(history, {}).get(key)
        except TypeError:  # not weak-referenceable (a stand-in in a test): no cache
            hit = None
        if hit and 0 <= now - hit[0] < CACHE_SECONDS:
            return hit[1]
    try:
        with history.lock:
            value = summarize(observations(history.db, account, device, now))
    except Exception:  # sqlite3.Error, a missing table on an old database
        value = summarize([])
    with _lock:
        try:
            _cache.setdefault(history, {})[key] = (now, value)
        except TypeError:
            pass
    return value


def recent_pressures(history, models, now):
    """model -> its mean pressure over the last DEMAND_SECONDS (opt_network), None without
    readings: the demand band a switch decided now would meet."""
    models = sorted({m for m in models if isinstance(m, str) and m})
    if history is None or not models:
        return {m: None for m in models}
    try:
        with history.lock:
            rows = history.db.execute(
                'SELECT model,active,queued,warm FROM opt_network WHERE at>=? AND at<=? '
                'AND warm>=1 AND model IN (%s)' % ','.join('?' * len(models)),
                (now - DEMAND_SECONDS, now, *models),
            ).fetchall()
    except Exception:
        rows = []
    seen = {m: [] for m in models}
    for model, a, q, w in rows:
        p = pressure(a, q, w)
        if p is not None and model in seen:
            seen[model].append(p)
    return {m: statistics.mean(v) if v else None for m, v in seen.items()}


def waits(history, account, device, models, now):
    """model -> R6's wait seconds for a switch to it now (wait_seconds in its current band)."""
    s = summary(history, account, device, now)
    return {m: wait_seconds(s, band(p)) for m, p in recent_pressures(history, models, now).items()}


def tails(history, account, device, models, now):
    """model -> excursions.switch_cost's added wait (tail_seconds in its current band)."""
    s = summary(history, account, device, now)
    return {m: tail_seconds(s, band(p)) for m, p in recent_pressures(history, models, now).items()}
