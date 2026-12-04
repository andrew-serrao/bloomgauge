"""Requests per model across Darkbloom, saved from its public model-demand file (Analysis > Network).

GET /v1/network/model-demand?window=24h|7d|30d is what the console's "Model demand & fulfillment"
reads: per model, the requests Darkbloom published (public requests that reached routing; private
and owner-preferred ones are left out, and an hour with too few requests for a model is hidden, so
a gap is unknown, not zero). It holds at most 30 days, hourly for 24h, 6-hourly for 7d, daily for
30d, with bucket edges that slide each hour. Recording began 2026-09-27. About one request in ten
of /v1/network/series (the whole network), so it shows the mix and the direction, not the total.

Every bucket is saved as hour cells so edges that slide never matter: an hourly bucket is exact; a
6-hour or daily bucket is shared equally over its hours (those after `collection_started_at`) and
marked with its own length (`res`). A
cell is replaced only by a finer one, or by the next hourly reading (the latest hours are revised
for a while); a coarse bucket never overwrites an hour that is already stored. Rows are never
deleted: ~10 models x 24 h is about 4 MB a year, so the history grows past Darkbloom's 30 days.

view() sums the cells into buckets for the chart (hourly, local 6-hour slots for the last 7 days,
local days, or local weeks) and gives the last 7 days against the 7 before.
"""

import math
import time
from datetime import datetime, timedelta

HOUR = 3600
DAY = 86400
RANGES = {'24h': 24, '7d': 7, '30d': 30, 'all': None}
# More days than this are shown a week at a time.
DAILY_UP_TO = 120
# The last 7 days are shown in four local slots a day, starting at these hours.
SLOT_HOURS = (0, 6, 12, 18)
# The last 7 days are compared with the 7 before only when this share of their hours was recorded.
WEEK_MIN_COVERAGE = 0.8
# A model needs this many requests in the week before to show a change.
CHANGE_MIN_BEFORE = 500


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def epoch(text):
    return datetime.fromisoformat(text.replace('Z', '+00:00')).timestamp()


def ensure(db):
    db.execute(
        """CREATE TABLE IF NOT EXISTS network_model_requests(
        model TEXT,hour INTEGER,requests REAL,completed REAL,res INTEGER,PRIMARY KEY(model,hour))"""
    )


def cells(data):
    """(model, hour, requests, completed, res) for every published bucket of one reading."""
    seconds = data.get('bucket_seconds')
    if not finite(seconds) or seconds < HOUR or seconds % HOUR:
        raise ValueError('Invalid model demand')
    hours = int(seconds // HOUR)
    # Darkbloom's first recording began mid-bucket: those requests belong to the hours after it.
    began = data.get('collection_started_at')
    floor = None
    if isinstance(began, str):
        try:
            floor = math.ceil(epoch(began) / HOUR) * HOUR
        except ValueError:
            floor = None
    rows = []
    for entry in data.get('models') or []:
        model = entry.get('model') if isinstance(entry, dict) else None
        if not isinstance(model, str) or not model:
            continue
        for point in entry.get('time_series') or []:
            counts = point.get('counts') if isinstance(point, dict) else None
            if not isinstance(counts, dict):
                continue  # hidden: too few requests to publish
            requests, completed = counts.get('requests'), counts.get('completed')
            if not finite(requests) or requests < 0:
                continue
            if not finite(completed) or not 0 <= completed <= requests:
                completed = None
            start = int(epoch(point['timestamp']))
            spread = [
                start + i * HOUR
                for i in range(hours)
                if floor is None or start + i * HOUR >= floor
            ]
            for hour in spread:
                rows.append(
                    (
                        model,
                        hour,
                        requests / len(spread),
                        None if completed is None else completed / len(spread),
                        int(seconds),
                    )
                )
    return rows


def save(history, data):
    """Keep one reading of the file (any window); returns the cells written."""
    rows = cells(data)
    with history.lock:
        ensure(history.db)
        for model, hour, requests, completed, res in rows:
            history.db.execute(
                """INSERT INTO network_model_requests VALUES(?,?,?,?,?)
                ON CONFLICT(model,hour) DO UPDATE SET requests=excluded.requests,
                completed=excluded.completed,res=excluded.res
                WHERE excluded.res<res OR (excluded.res=res AND res=?)""",
                (model, hour, requests, completed, res, HOUR),
            )
        history.db.commit()
    return len(rows)


def local_start(at, unit):
    """The start of the local day (or Monday) holding `at`, in epoch seconds, DST included."""
    moment = datetime.fromtimestamp(at).astimezone()
    day = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    if unit == 'week':
        day -= timedelta(days=day.weekday())
    return day.timestamp()


def local_next(at, unit):
    day = datetime.fromtimestamp(at).astimezone() + timedelta(days=7 if unit == 'week' else 1)
    return day.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def slot_edges(end, days):
    """Local 6-hour slot edges, from midnight `days - 1` days before the day of `end - 1` to the first at or after `end`.

    Wall-clock arithmetic: the day of a clock change gets one slot an hour longer or shorter, never a gap.
    """
    day = datetime.fromtimestamp(end - 1).replace(hour=0, minute=0, second=0, microsecond=0)
    day -= timedelta(days=days - 1)
    edges = []
    while True:
        for hour in SLOT_HOURS:
            edges.append(day.replace(hour=hour).timestamp())
            if edges[-1] >= end:
                return edges
        day += timedelta(days=1)


def view(history, span='30d', now=None):
    """Buckets of requests per model for the chart, and the week against the week before."""
    if span not in RANGES:
        raise ValueError('Choose 24h, 7d, 30d or all.')
    now = time.time() if now is None else now
    with history.lock:
        ensure(history.db)
        first, last = history.db.execute(
            'SELECT MIN(hour),MAX(hour) FROM network_model_requests'
        ).fetchone()
    result = {
        'range': span,
        'unit': 'hour' if span == '24h' else '6h' if span == '7d' else 'day',
        'models': [],
        'buckets': [],
        'coverageStart': first,
        'coverageEnd': None if last is None else last + HOUR,
        'week': None,
    }
    if first is None:
        return result
    end = last + HOUR
    result['unit'], cuts = edges(span, first, end)
    with history.lock:
        rows = history.db.execute(
            'SELECT model,hour,requests FROM network_model_requests WHERE hour>=? AND hour<?',
            (cuts[0], cuts[-1]),
        ).fetchall()
    result['buckets'], result['models'] = fill(rows, cuts, first, end)
    result['week'] = week(history, end)
    return result


def edges(span, first, end):
    """(unit, bucket edges) for a view of the hours from `first` to `end`: hours for 24h, local
    6-hour slots for 7d, local days, or local weeks for a history longer than DAILY_UP_TO days."""
    if span == '24h':
        return 'hour', [end - DAY + i * HOUR for i in range(25)]
    if span == '7d':
        return '6h', slot_edges(end, RANGES[span])
    count = RANGES[span]
    unit = 'day'
    if count is not None:
        # the local midnight `count - 1` days before today's, whatever the DST shift
        begin = local_start(end - 1, 'day')
        for _ in range(count - 1):
            begin = local_start(begin - 1, 'day')
    else:
        begin = local_start(first, 'day')
        if (end - begin) / DAY > DAILY_UP_TO:
            unit, begin = 'week', local_start(first, 'week')
    cuts = [begin]
    while cuts[-1] < end:
        cuts.append(local_next(cuts[-1], unit))
    return unit, cuts


def fill(rows, cuts, first, end):
    """The buckets between `cuts` with each model's sum of `rows` (model, hour, value) inside
    them, and the models by their total, largest first."""
    totals = {}
    buckets = [
        {'from': cuts[i], 'to': cuts[i + 1], 'values': {}, 'partial': False}
        for i in range(len(cuts) - 1)
    ]
    index = 0
    for model, hour, value in sorted(rows, key=lambda r: r[1]):
        while buckets[index]['to'] <= hour:
            index += 1
        values = buckets[index]['values']
        values[model] = values.get(model, 0) + value
        totals[model] = totals.get(model, 0) + value
    for b in buckets:
        b['partial'] = b['from'] < first or b['to'] > end
        b['values'] = {m: round(v) for m, v in b['values'].items()}
    return buckets, [m for m, _ in sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))]


def week(history, end):
    """The 7 days to `end` against the 7 before, in requests; None without both weeks."""
    with history.lock:
        rows = history.db.execute(
            'SELECT model,hour,requests FROM network_model_requests WHERE hour>=? AND hour<?',
            (end - 14 * DAY, end),
        ).fetchall()
    return compare_weeks(rows, end)


def compare_weeks(rows, end, least=CHANGE_MIN_BEFORE):
    """The 7 days to `end` against the 7 before from `rows` (model, hour, value) of those 14 days;
    a model's change needs `least` in the week before. None without both weeks."""
    cut = end - 7 * DAY
    hours = {'last': set(), 'before': set()}
    models = {}
    for model, hour, value in rows:
        key = 'last' if hour >= cut else 'before'
        hours[key].add(hour)
        m = models.setdefault(model, {'last': 0, 'before': 0})
        m[key] += value
    need = WEEK_MIN_COVERAGE * 7 * 24
    if len(hours['last']) < need or len(hours['before']) < need:
        return None
    last = sum(m['last'] for m in models.values())
    before = sum(m['before'] for m in models.values())
    if before <= 0:
        return None
    return {
        'last': round(last),
        'before': round(before),
        'models': {
            model: {
                'last': round(m['last']),
                'before': round(m['before']),
                'change': (m['last'] / m['before'] - 1) if m['before'] >= least else None,
            }
            for model, m in models.items()
        },
    }
