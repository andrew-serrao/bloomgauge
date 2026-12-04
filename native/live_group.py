"""Macs like yours over their last 60 minutes, for the readouts (Andrew, Oct 30: "live data and
the data from as little as one Mac"). shared_pay reads the site's `live` part: each Mac sends its
rolling 60 minutes every ~5 minutes, and a group shows from one Mac. The readouts that read the
hourly public network file (the typical Mac's range on dashed Pays now rows, the typical Mac in the
ⓘ, Compare by load, the day-one card, the Next hr fallback) take this figure first where it exists
and keep the hourly file where it does not. Display only: the Manager reads shared pay through
expected_pay, never through here.

A live figure is one 60-minute pay rate, not a range. Its range is the x/÷ that held 8 in 10 of
one Mac's hours around its chip's figure on the model (shared_pay.spread); with none, no range.
"""

import math

HOUR = 3600


def _finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def models_of(shared, cell):
    """The models the shared file has a live row for, for `cell` or its chip."""
    if not isinstance(cell, str):
        return []
    with shared.lock:
        lives = dict(shared.lives.get(cell) or {})
        lives.update({m: r for m, r in (shared.lives.get(cell.split('|')[0]) or {}).items() if m not in lives})
    return sorted(lives)


def rows(shared, cell):
    """{model: {'usd' (USD per loaded hour, last 60 minutes), 'macs', 'loadedHours', 'until'
    (epoch end of the 60 minutes), 'group' (the type 'M5 Pro|48', else its chip 'M5 Pro|all'),
    'low', 'high' (the range, or None with no spread)}} for Macs of `cell`, from shared_pay.live
    (under LIVE_AGE old, as the estimate reads it). {} when there is none or anything fails."""
    out = {}
    try:
        for model in models_of(shared, cell):
            live = shared.live(cell, model)
            if not live:
                continue
            until, macs, usd, loaded, _less = live
            if not (_finite(usd) and usd >= 0 and _finite(loaded) and loaded > 0 and macs >= 1):
                continue
            with shared.lock:
                exact = model in (shared.lives.get(cell) or {})
            spread = shared.spread(cell, model)
            ok = _finite(spread) and spread >= 1
            out[model] = {
                'usd': float(usd),
                'macs': int(macs),
                'loadedHours': round(float(loaded), 3),
                'until': int(until),
                'group': cell if exact else cell.split('|')[0] + '|all',
                'low': float(usd) / spread if ok else None,
                'high': float(usd) * spread if ok else None,
            }
    except Exception:
        return {}
    return out


def view(shared, cell):
    """The `liveGroup` the zones and network views send: {'cell', 'models': rows}, or None."""
    models = rows(shared, cell)
    return {'cell': cell, 'models': models} if models else None


def overlay_bands(bands, live):
    """typical_band's {model: band} with each model that has a live row with a range read from it
    instead (marked 'live': until), the rest as they were. A live band stands on 1 hour (`hours`
    1, `window` 1) and as few as one Mac."""
    out = dict(bands or {})
    for model, r in (live or {}).items():
        if r.get('low') is None or r.get('high') is None:
            continue
        out[model] = {
            'low': r['low'],
            'mid': r['usd'],
            'high': r['high'],
            'hours': 1,
            'macs': r['macs'],
            'window': 1,
            'group': r['group'],
            'live': r['until'],
        }
    return out
