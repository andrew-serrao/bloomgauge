"""Shared starting curves for the shadow estimator.

shared-priors.json ships with the app. It is built by native/build_priors.py
(development tool) from Andrew's own history and, later, from pay summaries
that other BloomGauge users chose to share. Each model's curve is
level * (pressure + 0.01) ** exponent in $/warm-hour, like demand_curves.
Anything malformed is ignored, so a bad file only means no starting curves.

Curves record the hardware ('chip family|memory band') they were measured on.
A Mac gets its own class's curve when one exists; otherwise the all-hardware
curve, flagged sameHardware=False (unless it was measured on this class alone).
Pay isn't scaled across chips: there's no data yet on how it differs.

What the app shows and ranks reads class_curves(): this Mac's class's curves
only. Strategy Lab, Oct 3: the all-hardware curves are fitted mostly on Max and
Ultra Macs, and they are reached only for unusual or small Macs, where that
level misleads (about 2.5x a base M4 32 GB's real gemma pay); a wider range
doesn't fix a biased centre. load() still returns them for the development
backtest (backtest_curves.py).

Optional per-curve fields (v1, Strategy Lab Oct 3) are read when well formed and
otherwise dropped; they never make a curve invalid:
  thin          few Macs, windows or days behind the curve: wider ranges and
                "few Macs so far". Anything but false/absent counts as thin.
  paysRarely    most single-Mac windows earned $0 (range [0, p90]): "rarely
                earns", and never ranked for the setup pick. Read like thin.
  macs          about how many Macs had the model loaded at a time.
  days          days of data behind the curve.
  pressureSpan  [min, max] demand per warm Mac it was measured at: estimates
                outside it get a wider range (not extrapolated quietly).
Unknown fields are ignored.

macsByHardware says how many Macs each class's curves were built from; the
Models screen shows it for this Mac's class (macs()).
"""

import json
import math
from pathlib import Path

PATH = Path(__file__).with_name('shared-priors.json')
MAX_MODELS = 64
MAX_MACS = 1_000_000
MAX_PRESSURE = 1000
MAX_DAYS = 3650


def valid(curve):
    ok = lambda v, lo, hi: type(v) in (int, float) and math.isfinite(v) and lo <= v <= hi
    rng = curve.get('range') if isinstance(curve, dict) else None
    return (
        isinstance(curve, dict)
        and ok(curve.get('level'), 0, 5)
        and ok(curve.get('exponent'), 0, 2)
        and (
            rng is None
            or (
                isinstance(rng, list)
                and len(rng) == 2
                and ok(rng[0], 0, 10)
                and ok(rng[1], rng[0], 10)
            )
        )
    )


def span(value):
    """pressureSpan as (low, high), or None when absent or malformed."""
    ok = lambda v: type(v) in (int, float) and math.isfinite(v) and 0 <= v <= MAX_PRESSURE
    if isinstance(value, list) and len(value) == 2 and ok(value[0]) and ok(value[1]):
        return (value[0], value[1]) if value[0] <= value[1] else None
    return None


def _curves(models, same):
    if not isinstance(models, dict):
        return {}
    return {
        m: {
            'level': c['level'],
            'exponent': c['exponent'],
            'range': tuple(c['range']) if c.get('range') else None,
            'sameHardware': same(c),
            # Conservative: a flag that isn't a clean false reads as thin.
            'thin': c.get('thin', False) is not False,
            'paysRarely': c.get('paysRarely', False) is not False,
            'macs': c['macs'] if type(c.get('macs')) is int and 0 < c['macs'] <= MAX_MACS else None,
            'days': c['days'] if type(c.get('days')) is int and 0 < c['days'] <= MAX_DAYS else None,
            'pressureSpan': span(c.get('pressureSpan')),
        }
        for m, c in list(models.items())[:MAX_MODELS]
        if isinstance(m, str) and 0 < len(m) <= 200 and valid(c)
    }


def parse(data, hardware=None):
    if (
        not isinstance(data, dict)
        or data.get('schema') != 1
        or not isinstance(data.get('models'), dict)
    ):
        return {}
    # An all-hardware curve is "Macs like yours" only when it was measured on this class alone;
    # one pooled over several classes (v1's public curves) is "other Macs".
    listed = lambda c: (
        isinstance(c.get('hardware'), list)
        and len(c['hardware']) > 0
        and all(h == hardware for h in c['hardware'])
    )
    result = _curves(data['models'], lambda c: hardware is None or listed(c))
    classes = data.get('byHardware')
    if hardware and isinstance(classes, dict):
        result.update(_curves(classes.get(hardware), lambda c: True))
    return result


_cache = {}


def load(path=PATH, hardware=None):
    key = (str(path), hardware)
    if key not in _cache:
        try:
            _cache[key] = parse(json.loads(Path(path).read_text()), hardware)
        except (OSError, ValueError):
            _cache[key] = {}
        while len(_cache) > 8:
            del _cache[next(iter(_cache))]
    return _cache[key]


def class_curves(hardware, path=PATH):
    """This Mac's own class's curves (sameHardware) for what the app shows and ranks; {} when
    the class is unknown or has none. Never the all-hardware curve (see the module note)."""
    if not isinstance(hardware, str) or not hardware:
        return {}
    return {m: c for m, c in load(path, hardware).items() if c['sameHardware']}


def days(hardware, path=PATH):
    """Days of data behind this class's curves (the most any of them has), for the Models line's
    "over D days"; 0 when the class is unknown or has none, or the file doesn't say."""
    return max((c['days'] or 0 for c in class_curves(hardware, path).values()), default=0)


_macs_cache = {}


def macs(hardware, path=PATH):
    """About how many Macs of this hardware class ('chip family|memory band') had a model loaded
    at a time behind the starting curves (macsByHardware; v1, Oct 3: Macs loaded at once, not
    distinct ids). 0 when the class is unknown or has none, or the file doesn't record it (built
    before it did) or can't be read. Never a guess: only the count the file states."""
    key = str(path)
    if key not in _macs_cache:
        try:
            data = json.loads(Path(path).read_text())
        except (OSError, ValueError):
            data = None
        counts = data.get('macsByHardware') if isinstance(data, dict) else None
        _macs_cache[key] = (
            {
                h: n
                for h, n in counts.items()
                if isinstance(h, str) and type(n) is int and 0 < n <= MAX_MACS
            }
            if isinstance(data, dict) and data.get('schema') == 1 and isinstance(counts, dict)
            else {}
        )
        while len(_macs_cache) > 8:
            del _macs_cache[next(iter(_macs_cache))]
    return _macs_cache[key].get(hardware, 0) if isinstance(hardware, str) else 0
