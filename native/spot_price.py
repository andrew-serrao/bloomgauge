"""Spot price: what Darkbloom's public price list pays per token for one model, now and over
the last day (Jason Gavris's request; Andrew, Oct 6). Prices only: never this Mac's
confirmed earnings. A model without its own listed price reads as unknown, never 0.

Now: the app's /v1/pricing feed through model_pricing.quote. Over time: the ten-minute
public cells (network_cells10m), which keep each listed model's prices per bucket.
"""

import math

import network_cells10m
from model_pricing import quote

FIELDS = ('at', 'inputUSDPerMillion', 'outputUSDPerMillion')
DEFAULT_HOURS = 24
MAX_HOURS = network_cells10m.QUERY_MAX_SECONDS // 3600
MAX_MODEL_LENGTH = 512


def per_million(value):
    """A feed price (USD per million tokens × 1e6, as /v1/pricing lists it) as USD per
    million tokens; None for anything that isn't a finite non-negative number."""
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        return None
    return value / 1e6


def current(feed, model, now):
    """The model's listed price now: {inputUSDPerMillion, outputUSDPerMillion, at, fresh,
    status}. status: current, stale (feed older than 30 min), unlisted or invalid; the two
    prices are None unless both are listed and valid (model_pricing.quote)."""
    q = quote(feed, model, now)
    return {
        'inputUSDPerMillion': q['inputUSDPerMillion'],
        'outputUSDPerMillion': q['outputUSDPerMillion'],
        'at': q['at'],
        'fresh': q['fresh'],
        'status': q['status'],
    }


def history(store, model, since, until):
    """[[at, inputUSDPerMillion, outputUSDPerMillion], ...] for the model from the closed
    ten-minute buckets in [since, until): a price a bucket lacks is None."""
    data = network_cells10m.rows(store, since, until, model=model)
    rows = network_cells10m.fields(
        data['models'], data['modelFields'], ['at', 'input_price', 'output_price']
    )
    return [[at, per_million(i), per_million(o)] for at, i, o in rows]


def report(feed, store, model, now, hours=DEFAULT_HOURS):
    """The /api/spot-price answer: the price now and its last `hours` of ten-minute rows."""
    if not isinstance(model, str) or not model or len(model) > MAX_MODEL_LENGTH:
        raise ValueError('Choose a model.')
    if type(hours) not in (int, float) or not math.isfinite(hours) or not 0 < hours <= MAX_HOURS:
        raise ValueError('Ask for between one hour and %d hours.' % MAX_HOURS)
    if type(now) not in (int, float) or not math.isfinite(now) or now <= 0:
        raise ValueError('Invalid time.')
    since = now - hours * 3600
    return {
        'model': model,
        'current': current(feed, model, now),
        'fields': list(FIELDS),
        'history': history(store, model, since, now),
        'since': since,
        'until': now,
    }
