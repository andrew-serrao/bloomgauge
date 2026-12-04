"""Analysis › Network (1.63): what every listed model pays per token now, with its price a week
ago, and the whole network's requests and tokens over the last day (Andrew, Oct 19: "the pay
per token is easier to understand, not just for the current model too"; Demand and Network
"very similar to how darkbloom's console works").

Prices: the app's /v1/pricing feed, read as model_pricing.quote reads one model: a model listed
twice or with a malformed price is left out, never priced at 0 or at the fallback. A week ago:
the first closed ten-minute bucket (network_cells10m) in the six hours after now - 7 days. The
day: the ten-minute buckets' request and token counts, with the seconds they cover.
"""

import math

import network_cells10m
from spot_price import per_million

DAY = 86400
WEEK = 7 * DAY
WEEK_AGO_SPAN = 6 * 3600


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def listed(feed):
    """{model: (inputUSDPerMillion, outputUSDPerMillion)} for each model listed once with both
    prices valid."""
    data = feed.get('data') if isinstance(feed, dict) else None
    rows = data.get('prices') if isinstance(data, dict) else None
    seen, out = {}, {}
    for r in rows if isinstance(rows, list) else ():
        if isinstance(r, dict) and isinstance(r.get('model'), str) and r['model']:
            seen[r['model']] = seen.get(r['model'], 0) + 1
            i, o = per_million(r.get('input_price')), per_million(r.get('output_price'))
            if i is not None and o is not None:
                out[r['model']] = (i, o)
    return {m: p for m, p in out.items() if seen[m] == 1}


def week_ago(store, now):
    """{model: (input, output)} from the first bucket that lists each model in the six hours
    after now - 7 days; empty when the app has no rows that old."""
    since = now - WEEK
    data = network_cells10m.rows(store, since, since + WEEK_AGO_SPAN)
    out = {}
    for _, model, i, o in network_cells10m.fields(
        data['models'], data['modelFields'], ['at', 'model', 'input_price', 'output_price']
    ):
        i, o = per_million(i), per_million(o)
        if isinstance(model, str) and model not in out and i is not None and o is not None:
            out[model] = (i, o)
    return out


def prices(feed, store, now):
    """Every listed model's price now, highest output price first, with its price a week ago
    (None when unknown)."""
    at = feed.get('updatedAt') if isinstance(feed, dict) else None
    fresh = (
        isinstance(feed, dict)
        and feed.get('status') == 'ok'
        and finite(at)
        and 0 <= now - at <= 1800
    )
    before = week_ago(store, now)
    models = [
        {
            'model': m,
            'inputUSDPerMillion': i,
            'outputUSDPerMillion': o,
            'weekAgo': (
                {'inputUSDPerMillion': before[m][0], 'outputUSDPerMillion': before[m][1]}
                if m in before
                else None
            ),
        }
        for m, (i, o) in listed(feed).items()
    ]
    models.sort(key=lambda r: (-r['outputUSDPerMillion'], -r['inputUSDPerMillion'], r['model']))
    return {'at': at if finite(at) else None, 'fresh': bool(fresh), 'models': models}


def day(store, now):
    """The network's requests and prompt and output tokens over the last 24 hours, summed over
    the ten-minute buckets that counted them; coveredSeconds says how much of the day that is."""
    data = network_cells10m.rows(store, now - DAY, now)
    index = {f: i for i, f in enumerate(data['bucketFields'])}
    requests = prompt = completion = covered = 0
    for b in data['buckets']:
        values = [b[index[f]] for f in ('requests', 'prompt_tokens', 'completion_tokens')]
        if all(finite(v) and v >= 0 for v in values):
            requests += values[0]
            prompt += values[1]
            completion += values[2]
            covered += network_cells10m.BUCKET_SECONDS
    known = covered > 0
    return {
        'requests': requests if known else None,
        'promptTokens': prompt if known else None,
        'outputTokens': completion if known else None,
        'coveredSeconds': covered,
        'since': now - DAY,
        'until': now,
    }


def report(feed, store, now):
    """The /api/network/board answer."""
    if not finite(now) or now <= 0:
        raise ValueError('Invalid time.')
    return {'prices': prices(feed, store, now), 'day': day(store, now)}
