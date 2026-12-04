"""Network volume over time (Analysis > Network, Andrew Oct 26): the whole network's requests,
prompt tokens and completion tokens, and the list-price pay per Mac with a model loaded, each as
an index where 100 is its usual level, so a slow drift (paying tokens to about half from Oct 22
while requests held) shows at a glance.

Volume comes from the series this Mac saves every minute (table `network`,
history.save_network_series): every request Darkbloom served, private ones too, in readings of a
minute up to a day. A reading is shared over the buckets it overlaps in proportion to the time,
and a bucket is shown when readings cover at least COVERAGE of it (of the part already past, for
the bucket still open), as a rate per hour, so a short or open bucket compares with a whole one.

Pay per Mac comes from Darkbloom's models file (table `network_supply_demand`, saved since Oct 22
23:54Z, at least an hour late): each model's prompt and completion tokens at today's list price
(/v1/pricing), over the Macs that had a model loaded. It is a rough network figure, not anyone's
pay: today's prices for every hour, every Mac class together, before Darkbloom's share.

The usual level (100) is each line's average over the period just before the one shown, when
this Mac saved enough of it, else over the period shown. Display only.
"""

import bisect
import statistics
import time

import network_supply_demand
from network_model_requests import DAY, HOUR, finite

# Bucket size by period length: (longest period, bucket), else a day.
SIZES = ((2 * DAY, HOUR), (4 * DAY, 2 * HOUR), (10 * DAY, 4 * HOUR), (45 * DAY, 12 * HOUR))
# Events Darkbloom made that the research found in the data (Oct 26), shown as markers.
KNOWN_EVENTS = (
    (
        1792710000,
        'Routing shift to M5 chips (seen in data)',
    ),  # 2026-10-22 23:00Z: work moves to M5 Max and Ultra
    (1792958400, 'Spam fix'),  # 2026-10-25 ~20:00Z
)
# Signs found in the hourly series: a dip is output tokens under DIP_SHARE of their median over
# the USUAL_HOURS before; a burst is requests over BURST_REQUESTS times their median with prompts
# per request under BURST_PROMPT of the median (short spam-like calls). Runs merge; a marker sits
# at a run's first hour.
USUAL_HOURS, USUAL_MIN = 48, 24
DIP_SHARE, BURST_REQUESTS, BURST_PROMPT = 0.5, 3, 0.6
LINES = ('requests', 'prompt', 'completion', 'pay')
# At most this many buckets (a custom period of years in hours is refused).
MAX_BUCKETS = 400
# A bucket (or the usual level's period) needs readings over this share of its time.
COVERAGE = 0.5
# The bucket still open is shown once this much of it has passed.
OPEN_MIN_SECONDS = 15 * 60


def bucket_size(length):
    for longest, size in SIZES:
        if length <= longest:
            return size
    return DAY


def boundaries(start, end, size, offset):
    """Bucket edges from the bucket holding `start` to the one holding `end`, aligned to local
    midnight (`offset` seconds east of UTC), so 4-hour buckets start at midnight, 4am, ..."""
    first = (start + offset) // size * size - offset
    last = (end - 1 + offset) // size * size - offset
    return list(range(int(first), int(last) + size + 1, size))


def volume(db, lo, hi):
    """[(at, seconds, requests, prompt, completion)] of the saved readings that overlap lo-hi."""
    return db.execute(
        'SELECT at,seconds,requests,prompt_tokens,completion_tokens FROM network '
        'WHERE at<? AND at>? AND at+seconds>? ORDER BY at',
        # at>lo-DAY lets the primary key narrow the scan: no saved reading is longer than a day
        (hi, lo - DAY, lo),
    ).fetchall()


def share(rows, cuts):
    """Per bucket: (seconds covered, requests, prompt, completion), each reading split over the
    buckets it overlaps in proportion to the time."""
    out = [[0.0, 0.0, 0.0, 0.0] for _ in cuts[:-1]]
    for at, seconds, requests, prompt, completion in rows:
        if not seconds or seconds <= 0:
            continue
        end = at + seconds
        first = max(0, bisect.bisect_right(cuts, at) - 1)
        for i in range(first, len(out)):
            lo, hi = cuts[i], cuts[i + 1]
            if lo >= end:
                break
            part = min(end, hi) - max(at, lo)
            if part <= 0:
                continue
            f = part / seconds
            cell = out[i]
            cell[0] += part
            cell[1] += (requests or 0) * f
            cell[2] += (prompt or 0) * f
            cell[3] += (completion or 0) * f
    return out


def pay_hours(history, pricing, lo, hi):
    """{hour: (usd at list price, Macs with a model loaded)} from the models file's hour cells;
    hours with no priced tokens or no loaded Macs are left out."""
    with history.lock:
        network_supply_demand.ensure(history.db)
        cells = history.db.execute(
            'SELECT model,hour,input_tokens,output_tokens,loaded FROM network_supply_demand '
            'WHERE hour>=? AND hour<?',
            (lo, hi),
        ).fetchall()
        ids = [m for (m,) in history.db.execute('SELECT DISTINCT model FROM network_supply_demand')]
    prices = {}
    hours = {}
    for model, hour, prompt, completion, loaded in cells:
        if model not in prices:
            prices[model] = network_supply_demand.price_of(pricing, model, ids)
        usd, macs, priced = hours.get(hour, (0.0, 0.0, False))
        price = prices[model]
        if price and (prompt is not None or completion is not None):
            usd += ((prompt or 0) * price[0] + (completion or 0) * price[1]) / 1e12
            priced = True
        hours[hour] = (usd, macs + (loaded or 0), priced)
    return {h: (u, m) for h, (u, m, p) in hours.items() if p and m > 0}


def pay_buckets(hours, cuts, now):
    """Per bucket: list-price USD per loaded Mac-hour, or None when under COVERAGE of its hours
    (of those already published, at least an hour late) have a reading."""
    out = []
    for lo, hi in zip(cuts, cuts[1:]):
        span = [h for h in range(int(lo // HOUR * HOUR), int(hi), HOUR) if h + HOUR <= now]
        got = [hours[h] for h in span if h in hours]
        if not span or len(got) < COVERAGE * len(span):
            out.append(None)
            continue
        macs = sum(m for _, m in got)
        out.append(sum(u for u, _ in got) / macs if macs > 0 else None)
    return out


def rates(cells, cuts, now):
    """Per bucket: {line: per hour} for the volume lines, None where readings are too thin."""
    out = []
    for (lo, hi), (covered, requests, prompt, completion) in zip(zip(cuts, cuts[1:]), cells):
        past = min(hi, now) - lo
        if past < (OPEN_MIN_SECONDS if hi > now else 1) or covered < COVERAGE * past:
            out.append(None)
            continue
        per = HOUR / covered
        out.append(
            {'requests': requests * per, 'prompt': prompt * per, 'completion': completion * per}
        )
    return out


def usual(values):
    """Average of the non-empty values, or None."""
    got = [v for v in values if v is not None]
    return sum(got) / len(got) if got else None


def markers(rows, start, end, now):
    """[{at, kind, label}]: Darkbloom's known events in the period, then dips in output tokens and
    bursts of short requests found in the hourly series."""
    out = [
        {'at': at, 'kind': 'event', 'label': label}
        for at, label in KNOWN_EVENTS
        if start <= at < end
    ]
    lo = int(start // HOUR * HOUR) - USUAL_HOURS * HOUR
    cuts = list(range(lo, int(min(end, now) // HOUR * HOUR) + 1, HOUR))
    if len(cuts) < 2:
        return out
    hourly = rates(share(rows, cuts), cuts, now)
    run = None
    for i, cell in enumerate(hourly):
        at = cuts[i]
        kind = None
        past = [h for h in hourly[max(0, i - USUAL_HOURS) : i] if h]
        if cell and len(past) >= USUAL_MIN:
            out_usual = statistics.median(h['completion'] for h in past)
            req_usual = statistics.median(h['requests'] for h in past)
            per_usual = (
                statistics.median(h['prompt'] / h['requests'] for h in past if h['requests'] > 0)
                if any(h['requests'] > 0 for h in past)
                else None
            )
            per = cell['prompt'] / cell['requests'] if cell['requests'] > 0 else None
            if (
                req_usual > 0
                and cell['requests'] > BURST_REQUESTS * req_usual
                and per is not None
                and per_usual
                and per < BURST_PROMPT * per_usual
            ):
                kind = 'burst'
            elif out_usual > 0 and cell['completion'] < DIP_SHARE * out_usual:
                kind = 'dip'
        if kind and kind != run and at >= start:
            out.append(
                {
                    'at': at,
                    'kind': kind,
                    'label': 'Burst of short requests'
                    if kind == 'burst'
                    else 'Output tokens halved',
                }
            )
        run = kind
    return sorted(out, key=lambda m: m['at'])


def view(history, pricing, start=None, end=None, offset=0, now=None):
    """The card's buckets from `start` (None: the first saved reading) to `end` (None: now, live):
    for each, the volume lines per hour, the pay per Mac-hour, and each as an index of its usual
    level (100), plus markers. `usual` says which period the usual level comes from."""
    if not finite(offset) or abs(offset) > 14 * HOUR:
        raise ValueError('Invalid offset')
    now = time.time() if now is None else now
    live = end is None or end >= now
    end = now if live else end
    with history.reader() as db:
        first = db.execute('SELECT MIN(at) FROM network').fetchone()[0]
    if start is None:
        start = first if first is not None else now - DAY
    if not finite(start) or not finite(end) or start < 0 or end <= start:
        raise ValueError('Invalid period')
    size = bucket_size(end - start)
    cuts = boundaries(int(start), int(end), size, int(offset))
    if len(cuts) > MAX_BUCKETS + 1:
        raise ValueError('Too many buckets')
    length = cuts[-1] - cuts[0]
    before = [c - length for c in cuts]
    with history.reader() as db:
        rows = volume(db, min(before[0], start - USUAL_HOURS * HOUR), cuts[-1])
    shown = rates(share(rows, cuts), cuts, now)
    prior = rates(share(rows, before), before, now)
    hours = pay_hours(history, pricing, before[0], cuts[-1])
    pay = pay_buckets(hours, cuts, now)
    pay_prior = pay_buckets(hours, before, now)

    def line(values, prior_values):
        """(usual level, where it comes from) for one line."""
        known = [v for v in prior_values if v is not None]
        if len(known) >= COVERAGE * len(prior_values):
            return usual(known), 'before'
        return usual(values), 'shown'

    series = {
        key: [b[key] if b else None for b in shown] for key in ('requests', 'prompt', 'completion')
    }
    series['pay'] = pay
    priors = {
        key: [b[key] if b else None for b in prior] for key in ('requests', 'prompt', 'completion')
    }
    priors['pay'] = pay_prior
    base = {}
    source = {}
    for key in LINES:
        base[key], source[key] = line(series[key], priors[key])
    buckets = []
    for i, (lo, hi) in enumerate(zip(cuts, cuts[1:])):
        values = {k: series[k][i] for k in LINES}
        buckets.append(
            {
                'from': lo,
                'to': hi,
                'open': hi > now,
                'values': values,
                'index': {
                    k: (
                        round(100 * values[k] / base[k], 1)
                        if values[k] is not None and base[k]
                        else None
                    )
                    for k in LINES
                },
            }
        )
    return {
        'live': live,
        'bucketSeconds': size,
        'span': end - start,
        'buckets': buckets,
        'usual': {k: {'value': base[k], 'from': source[k]} for k in LINES},
        'usualPeriod': {'before': [before[0], before[-1]], 'shown': [cuts[0], cuts[-1]]},
        'markers': markers(rows, cuts[0], cuts[-1], now),
        'coverageStart': first,
        'at': now,
    }


# Low-demand alert (Andrew, Oct 27): paid work across the network is unusually low when output
# tokens sit under LOW_PERCENTILE of what the same local hour of day saw on the LOW_DAYS before,
# in each of the last LOW_HOURS whole hours. The threshold comes from the network's own spread,
# not a fixed number; an hour of day needs readings on LOW_MIN_DAYS dates to judge.
LOW_PERCENTILE = 0.10
LOW_DAYS = 14
LOW_MIN_DAYS = 7
LOW_HOURS = 6


def low_demand(history, now=None):
    """None, or the run of low hours ending with the last whole hour: {'start': its first hour,
    'hours': how many in a row (at least LOW_HOURS), 'share': output tokens over the usual (the
    median of the same hour of day) on average}. Hours use the Mac's local clock."""
    now = time.time() if now is None else now
    end = int(now // HOUR * HOUR)
    lo = end - (LOW_DAYS + 2) * DAY
    cuts = list(range(lo, end + 1, HOUR))
    with history.reader() as db:
        rows = volume(db, lo, end)
    hourly = rates(share(rows, cuts), cuts, now)
    by_hour = {}
    for at, cell in zip(cuts, hourly):
        if cell:
            by_hour[at] = cell['completion']

    def usual(at):
        """(10th percentile, median) of the same local hour on the LOW_DAYS before, or None."""
        local = time.localtime(at).tm_hour
        past = sorted(
            v
            for h, v in by_hour.items()
            if at - LOW_DAYS * DAY - HOUR < h <= at - DAY + HOUR
            and h < at
            and time.localtime(h).tm_hour == local
        )
        if len(past) < LOW_MIN_DAYS:
            return None
        return past[int(LOW_PERCENTILE * (len(past) - 1))], statistics.median(past)

    run = []
    at = end - HOUR
    while at >= end - 3 * DAY:
        value = by_hour.get(at)
        level = usual(at)
        if value is None or level is None or not value < level[0]:
            break
        run.append((at, value / level[1] if level[1] else 0))
        at -= HOUR
    if len(run) < LOW_HOURS:
        return None
    return {
        'start': run[-1][0],
        'hours': len(run),
        'share': sum(s for _, s in run) / len(run),
    }
