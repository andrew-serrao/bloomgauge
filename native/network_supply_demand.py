"""Supply and demand per model across Darkbloom, saved from its public models file (Analysis >
Network).

GET /v1/network/models?window=24h|7d|30d is what the console's "Model supply & demand" reads (which
models need more machines). Per model and bucket: requests, served, those turned away by reason (no
free machine, too slow, timed out, too large, coordinator), failed, cancelled, unknown, prompt and
completion tokens, and the machines that had the model loaded and busy on average. Per model over
the whole window it gives Darkbloom's label (needs_machines, balanced, crowded, insufficient_data),
and the file carries the rule behind it (`status_rules`). Recording began 2026-10-22 23:54Z. The
buckets are the older model-demand file's (network_model_requests.py): hourly for 24h, 6-hourly for
7d, daily for 30d, edges that slide each hour, at least an hour late. A model's demand in an hour is
published only with enough requests from enough accounts (`privacy`), its supply separately, so
either can be missing. This file holds the requests the older one leaves out (on Oct 23 that one had
under 1% of gemma-4-26b's and gpt-oss-20b's), and it gives tokens by model.

Saved as hour cells like the older file, with one difference: a coarse bucket is the sum of the
published hours in it (checked against the hourly buckets on Oct 23), so only the part that the
cells already saved leave unexplained is shared over the hours they leave open. A hidden hourly
point is kept as an empty cell, so no coarse bucket fills it. Machines are averages: an open hour
gets its bucket's. Rows are never deleted: 13 models hourly is about 14 MB a year.

view() sums the cells into the Network demand card's buckets, in tokens or in requests (with the
older file's hours before this one began), and gives the whole network's totals beside them: every
request Darkbloom served, private ones too, from the series this Mac has saved since it first ran
(history.save_network_series), which reach back before either per-model file; summary() gives each model's last day from the latest
24h reading, and facts() the same for the models a Mac serves (the Manager's per-model view and
Why not earning?); signals() gives each hour's signs of a burst of short requests or a network dip.
"""

import math
import re
import sqlite3
import statistics
import time

import network_model_requests
from network_model_requests import (
    CHANGE_MIN_BEFORE,
    DAY,
    HOUR,
    RANGES,
    WEEK_MIN_COVERAGE,
    compare_weeks,
    edges,
    epoch,
    fill,
    finite,
)

# An hour cell's counts, in the table's column order.
COUNTS = (
    'requests',
    'served',
    'no_free',
    'too_slow',
    'timed_out',
    'too_large',
    'coordinator',
    'failed',
    'cancelled',
    'unknown',
    'input_tokens',
    'output_tokens',
)
# Darkbloom's turned_away keys, in the order of COUNTS[2:7].
REASONS = ('no_free_machine', 'too_slow', 'timed_out', 'too_large', 'coordinator')
LABELS = ('needs_machines', 'balanced', 'crowded', 'insufficient_data')
MEASURES = ('tokens', 'requests')
# Darkbloom's rule as published on Oct 23, for a reading that leaves it out.
RULES = {
    'needs_machines_no_free_machine_share': 0.02,
    'needs_machines_busy_share': 0.7,
    'needs_machines_min_loaded_machines': 0.5,
    'crowded_busy_share': 0.05,
    'crowded_no_free_machine_share': 0.005,
}
# The latest 24h reading without its series (History.cache key): labels and each model's day.
LATEST = 'network-supply-demand'
# It is read every 10 minutes: one older than this no longer speaks for the last day.
FRESH_SECONDS = 3 * HOUR
# Models a Mac serves under another id than the file's: the file counts Gemma 4 26B's QAT build as
# gemma-4-26b (its machines loaded equal BloomGauge's warm count for gemma-4-26b-qat-4bit, Oct 23).
FEED_IDS = {'gemma-4-26b-qat-4bit': 'gemma-4-26b'}
# Words a Mac's id (Hugging Face / weights name) carries that the file's id leaves out: owner
# prefix, case, and trailing build words (gpt-oss-20b-mxfp4 is the file's gpt-oss-20b).
BUILD_WORDS = frozenset(
    ('qat', 'mlx', 'mtp', 'mopd', 'fp8', 'fp16', 'bf16', 'mxfp4', 'mxfp8')
    + tuple(f'{n}bit' for n in range(2, 9))
)
BUILD_WORDS_RE = re.compile(r'-(?:' + '|'.join(sorted(BUILD_WORDS)) + r')$')


def bare(model):
    """An id without its owner prefix, in lower case."""
    return str(model).rsplit('/', 1)[-1].lower()


def plain(model):
    """bare() without trailing build words."""
    out = bare(model)
    while True:
        cut = BUILD_WORDS_RE.sub('', out)
        if cut == out or not cut:
            return out
        out = cut


def feed_id(model, ids):
    """The id in `ids` (the file's) that a Mac's `model` names, or None: the same id, FEED_IDS,
    the same id in another case or without its owner prefix, then the same without trailing build
    words (a quantized build is its base model). Each step only when it picks one id, so the
    file's separate gemma-4-26b-8bit is never read as gemma-4-26b."""
    ids = list(ids)
    if model in ids:
        return model
    if FEED_IDS.get(model) in ids:
        return FEED_IDS[model]
    for key in (bare, plain):
        found = {i for i in ids if key(i) == key(model)}
        if len(found) == 1:
            return found.pop()
    return None


# A model's change in tokens needs this many in the week before (in requests, CHANGE_MIN_BEFORE).
TOKENS_CHANGE_MIN = 1_000_000
# A model's hours in the older file are comparable when its requests there are within this range
# of this file's in the hours both hold, judged on at least OLDER_MIN_REQUESTS.
OLDER_AGREES = (0.8, 1.25)
OLDER_MIN_REQUESTS = 1000
# `short` counts the needs-machines hours among a model's last LASTING_OF published hours.
LASTING_OF = 12
# A model's usual completion tokens a served request (1.64, Andrew Oct 24): its saved hours older
# than the newest day, once there are this many of them. Beside the day's figure it shows a model
# busy in requests but handed mostly short calls (Gemma, Oct 23: 13 out against a usual 113).
USUAL_MIN_HOURS = 24
KEEP = ('label', 'short', 'turnedAway', 'reason', 'machines', 'busy')
# needs(): a model is news once the label says needs_machines and the rule held in at least
# NEEDS_HOURS of its last LASTING_OF published hours, with no burst of short requests in the last
# BURST_RECENT hours (spam is not demand), at most NEEDS_SHOWN models.
NEEDS_HOURS = 6
BURST_RECENT = 3
NEEDS_SHOWN = 5
# signals(): a model's usual is its median over the USUAL_HOURS published hours before (at least
# USUAL_MIN of them); a burst is over BURST_REQUESTS times the usual requests with prompts under
# BURST_PROMPT of the usual; a dip is completion tokens under DIP_SHARE of their median over the
# DIP_HOURS before.
USUAL_HOURS, USUAL_MIN = 24, 12
BURST_REQUESTS, BURST_PROMPT = 3, 0.6
DIP_HOURS, DIP_SHARE = 48, 0.5


def ensure(db):
    db.execute(
        """CREATE TABLE IF NOT EXISTS network_supply_demand(
        model TEXT,hour INTEGER,res INTEGER,requests REAL,served REAL,no_free REAL,too_slow REAL,
        timed_out REAL,too_large REAL,coordinator REAL,failed REAL,cancelled REAL,unknown REAL,
        input_tokens REAL,output_tokens REAL,loaded REAL,busy REAL,PRIMARY KEY(model,hour))"""
    )


def demand_of(d):
    """One bucket's counts in COUNTS order, or None when its demand is hidden."""
    if not isinstance(d, dict) or not finite(d.get('requests')) or d['requests'] < 0:
        return None
    turned = d.get('turned_away') if isinstance(d.get('turned_away'), dict) else {}
    raw = (
        d['requests'],
        d.get('served'),
        *(turned.get(k) for k in REASONS),
        d.get('failed'),
        d.get('cancelled'),
        d.get('unknown'),
        d.get('input_tokens'),
        d.get('output_tokens'),
    )
    return tuple(v if finite(v) and v >= 0 else None for v in raw)


def supply_of(s):
    """One bucket's machines (loaded, busy) on average, or None when they were not sampled."""
    if not isinstance(s, dict):
        return None
    loaded, busy = s.get('avg_loaded_machines'), s.get('avg_busy_machines')
    if not finite(loaded) or loaded < 0:
        return None
    return loaded, busy if finite(busy) and busy >= 0 else None


def first_hour(data):
    """The first whole hour after recording began, or None when the file does not say."""
    began = data.get('collection_started_at')
    if not isinstance(began, str):
        return None
    try:
        return math.ceil(epoch(began) / HOUR) * HOUR
    except ValueError:
        return None


def save(history, data):
    """Keep one reading of the file (any window); returns the hour cells written."""
    seconds = data.get('bucket_seconds')
    if (
        not finite(seconds)
        or seconds < HOUR
        or seconds % HOUR
        or not isinstance(data.get('models'), list)
    ):
        raise ValueError('Invalid model supply and demand')
    res = int(seconds)
    # Darkbloom's first recording began mid-bucket: those requests belong to the hours after it.
    floor = first_hour(data)
    buckets = []
    for entry in data['models']:
        model = entry.get('model') if isinstance(entry, dict) else None
        if not isinstance(model, str) or not model:
            continue
        for point in entry.get('time_series') or []:
            try:
                start = int(epoch(point['timestamp']))
            except (AttributeError, KeyError, TypeError, ValueError):
                continue
            hours = [h for h in range(start, start + res, HOUR) if floor is None or h >= floor]
            if hours and not start % HOUR:
                buckets.append(
                    (model, hours, demand_of(point.get('demand')), supply_of(point.get('supply')))
                )
    written = 0
    with history.lock:
        ensure(history.db)
        for model, hours, demand, supply in buckets:
            written += place(history.db, model, hours, res, demand, supply)
        history.db.commit()
    if data.get('window') == '24h':
        latest = {k: v for k, v in data.items() if k != 'models'}
        latest['models'] = [
            {k: v for k, v in m.items() if k != 'time_series'}
            for m in data['models']
            if isinstance(m, dict)
        ]
        latest['fetchedAt'] = time.time()
        history.cache(LATEST, latest)
    return written


def place(db, model, hours, res, demand, supply):
    """Write one bucket's hour cells; returns how many. An hourly bucket replaces its hour (the
    latest hours are revised for a while); a coarse one fills only the hours no cell as fine as it
    holds, with what those cells leave unexplained of its counts."""
    empty = (None,) * len(COUNTS)
    if res == HOUR:
        cells = [(hours[0], demand or empty)]
    else:
        held = db.execute(
            f'SELECT hour,{",".join(COUNTS)} FROM network_supply_demand '
            'WHERE model=? AND hour>=? AND hour<=? AND res<=?',
            (model, hours[0], hours[-1], res),
        ).fetchall()
        known = {hour for hour, *_ in held}
        open_hours = [h for h in hours if h not in known]
        if not open_hours:
            return 0
        share = empty
        if demand is not None:
            share = tuple(
                None
                if total is None
                else max(0.0, total - sum(cell[1 + i] or 0 for cell in held)) / len(open_hours)
                for i, total in enumerate(demand)
            )
        cells = [(h, share) for h in open_hours]
    machines = supply or (None, None)
    db.executemany(
        'INSERT OR REPLACE INTO network_supply_demand VALUES('
        + ','.join('?' * (3 + len(COUNTS) + 2))
        + ')',
        [(model, hour, res, *counts, *machines) for hour, counts in cells],
    )
    return len(cells)


# A saved hour counts toward the network totals when its readings cover this share of it.
TOTAL_HOUR_COVERAGE = 0.9
# A bar of the totals shows when its saved hours cover this share of the hours it spans.
TOTAL_BAR_COVERAGE = 0.5


def network_hours(db, measure, since, until):
    """{hour: whole-network total} from the series this Mac saved (table `network`): readings of an
    hour or finer are summed per hour and kept when they cover TOTAL_HOUR_COVERAGE of it, a coarser
    bucket (4 hours, a day) is shared equally over its hours."""
    value = (
        'COALESCE(prompt_tokens,0)+COALESCE(completion_tokens,0)'
        if measure == 'tokens'
        else 'COALESCE(requests,0)'
    )
    hours = {}
    for hour, seconds, total in db.execute(
        f'SELECT at/{HOUR}*{HOUR},SUM(seconds),SUM({value}) FROM network '
        'WHERE seconds<=? AND at+seconds>? AND at<? GROUP BY 1',
        (HOUR, since, until),
    ):
        if seconds >= TOTAL_HOUR_COVERAGE * HOUR:
            hours[hour] = total * HOUR / seconds
    for at, seconds, total in db.execute(
        f'SELECT at,seconds,{value} FROM network WHERE seconds>? AND at+seconds>? AND at<?',
        (HOUR, since, until),
    ):
        start = at // HOUR * HOUR
        count = max(1, round(seconds / HOUR))
        for hour in range(start, start + count * HOUR, HOUR):
            hours.setdefault(hour, total / count)
    return {h: v for h, v in hours.items() if since <= h < until}


def network_totals(hours, cuts, first, end):
    """The totals beside the buckets: one value per bar (None where its hours are mostly not
    saved), the hour they begin, and the last 7 days against the 7 before."""
    values = []
    for lo, hi in zip(cuts, cuts[1:]):
        lo, hi = max(lo, first), min(hi, end)
        span = range(int(lo // HOUR * HOUR), int(math.ceil(hi / HOUR) * HOUR), HOUR)
        got = [hours[h] for h in span if h in hours]
        values.append(
            round(sum(got)) if got and len(got) >= TOTAL_BAR_COVERAGE * len(span) else None
        )
    week = None
    need = WEEK_MIN_COVERAGE * 7 * 24
    last = [hours[h] for h in range(end - 7 * DAY, end, HOUR) if h in hours]
    before = [hours[h] for h in range(end - 14 * DAY, end - 7 * DAY, HOUR) if h in hours]
    if len(last) >= need and len(before) >= need and sum(before) > 0:
        week = {'last': round(sum(last)), 'before': round(sum(before))}
    return {'values': values, 'start': min(hours), 'week': week}


def view(history, span='30d', measure='tokens'):
    """Buckets of tokens (prompt and completion) or requests per model for the Network demand
    card, the week against the week before (this file only), and each model's last day (`facts`,
    summary()). Requests in the hours before this file began come from the older one: `older`
    gives the hour it ends and which rows' hours there are not comparable. `totals` is the whole
    network, bar by bar, from the series this Mac saved (None without it): it reaches back before
    both files and counts every request, so it is the All models row."""
    if span not in RANGES:
        raise ValueError('Choose 24h, 7d, 30d or all.')
    if measure not in MEASURES:
        raise ValueError('Choose tokens or requests.')
    value = (
        'COALESCE(input_tokens,0)+COALESCE(output_tokens,0)' if measure == 'tokens' else 'requests'
    )
    result = {
        'range': span,
        'measure': measure,
        'unit': 'hour' if span == '24h' else '6h' if span == '7d' else 'day',
        'models': [],
        'buckets': [],
        'coverageStart': None,
        'coverageEnd': None,
        'week': None,
        'older': None,
        'modelsStart': None,
        'totals': None,
        'facts': summary(history),
    }
    with history.lock:
        db = history.db
        ensure(db)
        network_model_requests.ensure(db)
        began, first, last = db.execute(
            'SELECT MIN(hour),MIN(CASE WHEN requests IS NOT NULL THEN hour END),MAX(hour) '
            'FROM network_supply_demand'
        ).fetchone()
        older = (None, None)
        if measure == 'requests':
            older = db.execute(
                'SELECT MIN(hour),MAX(hour) FROM network_model_requests WHERE hour<?',
                (math.inf if began is None else began,),
            ).fetchone()
        saved = db.execute('SELECT MIN(at),MAX(at+seconds) FROM network').fetchone()
        first_models = first
        starts = [h for h in (first, older[0]) if h is not None]
        lasts = [h for h in (last, older[1]) if h is not None]
        models_end = max(lasts) + HOUR if lasts else None
        if saved[0] is not None:
            starts.append(saved[0] // HOUR * HOUR)
            lasts.append(saved[1] // HOUR * HOUR - HOUR)
        if not starts or not lasts:
            return result
        first, end = min(starts), max(lasts) + HOUR
        result['coverageStart'], result['coverageEnd'] = first, end
        models_from = [h for h in (first_models, older[0]) if h is not None]
        result['modelsStart'] = min(models_from) if models_from else None
        result['unit'], cuts = edges(span, first, end)
        rows = db.execute(
            f'SELECT model,hour,{value} FROM network_supply_demand '
            'WHERE requests IS NOT NULL AND hour>=? AND hour<?',
            (cuts[0], cuts[-1]),
        ).fetchall()
        if older[0] is not None:
            rows += db.execute(
                'SELECT model,hour,requests FROM network_model_requests WHERE hour>=? AND hour<?',
                (cuts[0], cuts[-1] if began is None else min(cuts[-1], began)),
            ).fetchall()
            if began is not None:
                result['older'] = {'until': began, **older_breaks(db)}
        week_rows = (
            db.execute(
                f'SELECT model,hour,{value} FROM network_supply_demand '
                'WHERE requests IS NOT NULL AND hour>=? AND hour<?',
                (models_end - 14 * DAY, models_end),
            ).fetchall()
            if models_end is not None
            else []
        )
        hours = network_hours(db, measure, min(cuts[0], end - 14 * DAY), end) if saved[0] else {}
    result['buckets'], result['models'] = fill(rows, cuts, first, end)
    if models_end is not None:
        result['week'] = compare_weeks(
            week_rows, models_end, TOKENS_CHANGE_MIN if measure == 'tokens' else CHANGE_MIN_BEFORE
        )
    if hours:
        result['totals'] = network_totals(hours, cuts, first, end)
    return result


def older_breaks(db):
    """Which rows' hours in the older file are not comparable with this file's: the models whose
    requests there disagree with this file's in the hours both hold (hourly cells), and whether
    all models together do."""
    rows = db.execute(
        """SELECT n.model,SUM(n.requests),SUM(COALESCE(o.requests,0)) FROM network_supply_demand n
        LEFT JOIN network_model_requests o ON o.model=n.model AND o.hour=n.hour
        WHERE n.res=? AND n.requests IS NOT NULL
        AND n.hour IN (SELECT hour FROM network_model_requests WHERE res=?)
        GROUP BY n.model""",
        (HOUR, HOUR),
    ).fetchall()

    def off(older, newer):
        low, high = OLDER_AGREES
        return newer >= OLDER_MIN_REQUESTS and not low <= older / newer <= high

    return {
        'models': sorted(model for model, newer, older in rows if off(older, newer)),
        'all': off(sum(r[2] for r in rows), sum(r[1] for r in rows)),
    }


def short_of_machines(requests, no_free, loaded, busy, rules):
    """Darkbloom's needs_machines rule for one hour: requests turned away for want of a free
    machine, most loaded machines busy, or demand with almost no machine loaded."""
    if not requests:
        return False
    if no_free is not None and no_free / requests >= rules['needs_machines_no_free_machine_share']:
        return True
    if loaded is None:
        return False
    if loaded < rules['needs_machines_min_loaded_machines']:
        return True
    return busy is not None and busy / loaded >= rules['needs_machines_busy_share']


def summary(history, now=None):
    """Each model's last 24 hours as Darkbloom published them (the latest 24h reading): label,
    requests, the share turned away and the main reason, machines loaded and the share busy,
    tokens per served request, `completionUsual`: completion tokens per served request in its saved
    hours before the newest day (None under USUAL_MIN_HOURS of them), and `short`: in how many of
    its last LASTING_OF published hours (of the newest day saved) the needs-machines rule held.
    None without a reading read in the last FRESH_SECONDS."""
    latest = history.cache(LATEST)
    if not isinstance(latest, dict) or not isinstance(latest.get('models'), list):
        return None
    fetched = latest.get('fetchedAt')
    if not finite(fetched) or (time.time() if now is None else now) - fetched > FRESH_SECONDS:
        return None
    published = latest.get('status_rules')
    rules = {
        **RULES,
        **{
            k: v
            for k, v in (published if isinstance(published, dict) else {}).items()
            if k in RULES and finite(v)
        },
    }
    with history.lock:
        ensure(history.db)
        newest = history.db.execute(
            'SELECT MAX(hour) FROM network_supply_demand WHERE res=?', (HOUR,)
        ).fetchone()[0]
        hours = history.db.execute(
            'SELECT model,requests,no_free,loaded,busy FROM network_supply_demand '
            'WHERE res=? AND requests IS NOT NULL AND hour>? ORDER BY hour DESC',
            (HOUR, (newest or 0) - DAY),
        ).fetchall()
        before = history.db.execute(
            'SELECT model,COUNT(*),SUM(served),SUM(output_tokens) FROM network_supply_demand '
            'WHERE res=? AND served>0 AND output_tokens IS NOT NULL AND hour<=? GROUP BY model',
            (HOUR, (newest or 0) - DAY),
        ).fetchall()
    usual = {
        model: out / served
        for model, n, served, out in before
        if n >= USUAL_MIN_HOURS and finite(served) and served > 0 and finite(out)
    }
    short = {}
    for model, *cell in hours:
        flags = short.setdefault(model, [])
        if len(flags) < LASTING_OF:
            flags.append(short_of_machines(*cell, rules))
    models = {}
    for entry in latest['models']:
        model = entry.get('model')
        if not isinstance(model, str) or not model:
            continue
        demand = entry.get('demand') if isinstance(entry.get('demand'), dict) else {}
        supply = entry.get('supply') if isinstance(entry.get('supply'), dict) else {}
        counts = demand_of(demand) or (None,) * len(COUNTS)
        requests, served = counts[0], counts[1]
        away = {k: v for k, v in zip(REASONS, counts[2:7]) if v}
        busy = supply.get('busy_share')
        machines = supply.get('avg_loaded_machines')
        models[model] = {
            'label': entry.get('status') if entry.get('status') in LABELS else None,
            'requests': requests,
            'turnedAway': sum(away.values()) / requests if requests else None,
            'reason': max(away, key=away.get) if away else None,
            'machines': machines if finite(machines) else None,
            'busy': busy if finite(busy) else None,
            'prompt': counts[10] / served if served and counts[10] is not None else None,
            'completion': counts[11] / served if served and counts[11] is not None else None,
            'completionUsual': usual.get(model),
            'short': {'hours': sum(short.get(model, [])), 'of': len(short.get(model, []))},
        }

    def at(key):
        try:
            return epoch(latest[key])
        except (AttributeError, KeyError, TypeError, ValueError):
            return None

    return {
        'from': at('start_at'),
        'to': at('end_at'),
        'fetchedAt': latest.get('fetchedAt'),
        'models': models,
    }


def facts(history, models, now=None):
    """summary()'s day for each of `models` as a Mac names them (FEED_IDS), None for a model the
    file leaves out; {} without a fresh reading. For the screen: the Manager decides without it."""
    day = summary(history, now)
    if not day:
        return {}
    return {m: day['models'].get(feed_id(m, day['models'])) for m in models}


def readout(history, now=None):
    """Every model's last day for the readouts that put a label beside a model (What each model
    pays, the Manager's model table): {fetchedAt, from, to, models}, models keyed by the file's ids
    and by the ids a Mac uses for them (FEED_IDS). models is {} without a fresh reading."""
    day = summary(history, now)
    if not day:
        return {'fetchedAt': None, 'from': None, 'to': None, 'models': {}}
    models = dict(day['models'])
    for mac, feed in FEED_IDS.items():
        if feed in models:
            models.setdefault(mac, models[feed])
    return {**day, 'models': models}


def needs(history, models, now=None):
    """The models of `models` (as a Mac names them) that Darkbloom's label calls short of machines
    persistently: label needs_machines, the rule held in at least NEEDS_HOURS of the last
    LASTING_OF published hours, and no burst of short requests in the last BURST_RECENT hours
    (a burst's tiny requests are not demand). Each: model, hours/of, turnedAway, reason, machines,
    busy, at (the end of the day read). Facts for the Network news: never a pay claim, and the
    Manager decides without it. [] without a fresh reading."""
    day = summary(history, now)
    if not day:
        return []
    bursting = {
        m for h in signals(history, BURST_RECENT) for m, v in h['models'].items() if v.get('burst')
    }
    out = []
    for model in dict.fromkeys(models):
        feed = feed_id(model, day['models'])
        f = day['models'].get(feed)
        if not f or f['label'] != 'needs_machines' or feed in bursting:
            continue
        if f['short']['hours'] < NEEDS_HOURS:
            continue
        out.append({'model': model, **{k: f[k] for k in KEEP}, 'at': day['to'] or day['fetchedAt']})
    out.sort(key=lambda r: (-r['short']['hours'], -(r['turnedAway'] or 0), r['model']))
    return out[:NEEDS_SHOWN]


def signals(history, hours=24):
    """Hour by hour over the last `hours` hours saved hourly: per model, its requests and prompt
    and completion tokens per served request against its usual (the median over its USUAL_HOURS
    published hours before), and `burst` when requests are over BURST_REQUESTS times usual while
    prompts are under BURST_PROMPT of usual; per hour, `dip` when completion tokens across all
    models are under DIP_SHARE of their median over the DIP_HOURS before. For the Manager's
    handling of spam and dips: an input, never a trigger on its own. None means too few hours."""
    with history.lock:
        ensure(history.db)
        last = history.db.execute(
            'SELECT MAX(hour) FROM network_supply_demand WHERE res=?', (HOUR,)
        ).fetchone()[0]
        if last is None:
            return []
        start = last - (hours - 1) * HOUR
        rows = history.db.execute(
            'SELECT model,hour,requests,served,input_tokens,output_tokens '
            'FROM network_supply_demand '
            'WHERE res=? AND requests IS NOT NULL AND hour>=? ORDER BY hour',
            (HOUR, start - max(USUAL_HOURS, DIP_HOURS) * HOUR),
        ).fetchall()
    per_model, totals = {}, {}
    for model, hour, requests, served, prompt, completion in rows:
        per_model.setdefault(model, []).append(
            (
                hour,
                requests,
                prompt / served if served and prompt is not None else None,
                completion / served if served and completion is not None else None,
            )
        )
        totals[hour] = totals.get(hour, 0) + (completion or 0)

    def usual(values):
        values = [v for v in values if v is not None]
        return statistics.median(values) if len(values) >= USUAL_MIN else None

    out = []
    for hour in range(start, last + HOUR, HOUR):
        before = [t for at, t in totals.items() if hour - DIP_HOURS * HOUR <= at < hour]
        dip = None
        if len(before) >= DIP_HOURS // 2 and hour in totals:
            dip = totals[hour] < DIP_SHARE * statistics.median(before)
        models = {}
        for model, cells in per_model.items():
            cell = next((c for c in cells if c[0] == hour), None)
            if cell is None:
                continue
            prior = [c for c in cells if c[0] < hour][-USUAL_HOURS:]
            requests_usual = usual(c[1] for c in prior)
            prompt_usual = usual(c[2] for c in prior)
            models[model] = {
                'requests': cell[1],
                'usualRequests': requests_usual,
                'prompt': cell[2],
                'usualPrompt': prompt_usual,
                'completion': cell[3],
                'usualCompletion': usual(c[3] for c in prior),
                'burst': None
                if requests_usual is None or prompt_usual is None or cell[2] is None
                else cell[1] > BURST_REQUESTS * requests_usual
                and cell[2] < BURST_PROMPT * prompt_usual,
            }
        out.append({'hour': hour, 'dip': dip, 'models': models})
    return out


# scales(): a model's network-scale pay, for the screens that show a starting estimate where a
# Mac's class has none. Over the last SCALE_HOURS saved hours with loaded Macs (at least
# SCALE_MIN_HOURS). An hour whose demand the file hides is under its privacy floor and counts as
# no tokens, so a model with little demand reads low, not missing. The load it is read at is this
# Mac's own 30-second readings (at least SCALE_MIN_READINGS), else the file's busy share of the
# loaded Macs (a model this Mac never loaded has no readings of its own).
SCALE_HOURS = 7 * 24
SCALE_MIN_HOURS = 12
SCALE_MIN_READINGS = 100
# What is left of the figure's reach: Macs of any class share it, so the range is wide; wider again
# when fewer than SCALE_MIN_HOURS of the hours have published demand.
SCALE_RANGE = (0.5, 2.0)
SCALE_RANGE_FEW = (0.25, 4.0)


def price_of(pricing, model, ids):
    """(input, output) price, as /v1/pricing lists them, for a Mac's `model`: its own id, else the
    file's id for it (feed_id); None when it has no price of its own."""
    prices = {}
    listed = pricing.get('prices') if isinstance(pricing, dict) else None
    for p in listed if isinstance(listed, list) else ():
        if isinstance(p, dict) and isinstance(p.get('model'), str):
            i, o = p.get('input_price'), p.get('output_price')
            if finite(i) and finite(o) and i >= 0 and o >= 0:
                prices[p['model']] = (i, o)
    if model in prices:
        return prices[model]
    fid = feed_id(model, ids)
    if fid in prices:
        return prices[fid]
    key = feed_id(model, prices)
    return prices.get(key)


def scales(history, pricing, now=None):
    """{model: curve} for every model Darkbloom's models file and a price cover: the list-price pay
    per loaded Mac-hour over the saved hours (tokens x its price, over the hours' loaded Macs, any
    class) as a curve level x (load + 0.01) with exponent 1, read at the load those hours had (this
    Mac's own readings where it has enough, else the file's busy share). Named as this Mac names
    the model where it has readings, else as the file does. `span` is the 10th to 90th percentile
    of the hourly loads. A rough figure, never a class's: a Mac of any class is in it, idle ones
    too. A model with no published demand at all is `paysRarely`. {} without the file's hours.
    Display only."""
    now = time.time() if now is None else now
    since, until = now - SCALE_HOURS * HOUR, now - HOUR
    with history.lock:
        ensure(history.db)
        cells = history.db.execute(
            'SELECT model,hour,input_tokens,output_tokens,loaded,busy FROM network_supply_demand '
            'WHERE hour>=? AND hour<? AND loaded IS NOT NULL AND loaded>0',
            (since, until),
        ).fetchall()
        if not cells:
            return {}
        try:
            readings = history.db.execute(
                'SELECT model,at,active,queued,warm FROM opt_network '
                'WHERE at>=? AND at<? AND warm>0',
                (min(c[1] for c in cells), until),
            ).fetchall()
        except sqlite3.OperationalError:  # no readings saved yet (the table is the optimizer's)
            readings = []
        ids = [m for (m,) in history.db.execute('SELECT DISTINCT model FROM network_supply_demand')]
    by_feed = {}
    for model, hour, prompt, completion, loaded, busy in cells:
        by_feed.setdefault(model, {})[hour] = (prompt, completion, loaded, busy)
    loads = {}
    for model, at, active, queued, warm in readings:
        hour = int(at // HOUR * HOUR)
        loads.setdefault(model, {}).setdefault(hour, []).append(((active or 0) + (queued or 0)) / warm)

    def curve(feed, price, hours, load_of):
        usd = sum(((feed[h][0] or 0) * price[0] + (feed[h][1] or 0) * price[1]) / 1e12 for h in hours)
        machine_hours = sum(feed[h][2] for h in hours)
        if machine_hours <= 0:
            return None
        means = sorted(load_of(h) for h in hours)
        load = statistics.fmean(means)
        low = means[int(0.1 * (len(means) - 1))]
        high = means[math.ceil(0.9 * (len(means) - 1))]
        published = sum(1 for h in hours if feed[h][0] is not None or feed[h][1] is not None)
        return {
            'level': (usd / machine_hours) / (load + 0.01),
            'exponent': 1.0,
            'range': list(SCALE_RANGE if published >= SCALE_MIN_HOURS else SCALE_RANGE_FEW),
            'sameHardware': False,
            'scale': 'network',
            'thin': True,
            'paysRarely': not usd > 0,
            'macs': max(1, round(machine_hours / len(hours))),
            'days': max(1, round(len(hours) / 24)),
            'pressureSpan': [low, max(high, low)],
        }

    def feed_load(feed):
        return lambda h: (feed[h][3] or 0) / feed[h][2]

    out = {}
    for model, hours in loads.items():
        fid = feed_id(model, ids)
        price = price_of(pricing, model, ids)
        feed = by_feed.get(fid)
        if not feed or price is None:
            continue
        shared = [h for h in feed if h in hours]
        if len(shared) < SCALE_MIN_HOURS or sum(len(hours[h]) for h in shared) < SCALE_MIN_READINGS:
            continue
        got = curve(feed, price, shared, lambda h: statistics.fmean(hours[h]))
        if got:
            out[model] = got
    # Every other model the file has hours for (this Mac never loaded it, or saw it too briefly):
    # as the file names it, at the file's own busy share.
    for model, feed in by_feed.items():
        price = price_of(pricing, model, ids)
        if model in out or price is None or len(feed) < SCALE_MIN_HOURS:
            continue
        got = curve(feed, price, list(feed), feed_load(feed))
        if got:
            out[model] = got
    return out
