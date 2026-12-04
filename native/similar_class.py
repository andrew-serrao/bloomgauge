"""A stand-in class for a Mac whose own hardware class has no public data yet (user JMe, Oct 2:
"initially estimate based on most similar system"; Andrew: act on it).

A class is chip family + tier | memory GB ('M5 Max|128', network_evidence.cell_of). When a Mac's
own class has too little public data, the display features (Macs like yours, the pay zones,
Autopilot advice) and the Manager's starting home may use the most similar class that has data,
always labelled as that class ("Estimated from M5 Max 64 GB Macs (no public data yet for M5 Max
128 GB)"), never as this Mac's. Same-class data wins as soon as it exists.

The rule (RULE, swappable) is BK Strategy Lab's, validated leave-one-class-out on 21 classes
(work/strategy-lab-2026-10-01/out/standin.md, strategylab/standin.py; BK Main, Oct 2): the stand-in
chose the same best model in 20 of 21 classes, rank correlation 0.81; levels are off by about x1.7
(median |log error| 0.53), so dollars are shown as a range (RANGE_LOW..RANGE_HIGH) after scaling by
memory bandwidth (bandwidth-scaled gemma error x1.52). strategy_lab():
  1. same tier and memory, nearest generation;
  2. else the same chip (generation and tier), nearest memory (that fits the model, need_gb);
  3. else the neighbouring tier of the same generation, nearest memory;
  ties: nearest memory bandwidth (then the newer generation, then the name).
Never across (allowed()): <= 36 GB and >= 48 GB; Ultra and non-Ultra; M1/M2 and M3+ while a
candidate on this Mac's side of that line exists; no stand-in at all for a Mac of <= 24 GB (the
features keep their existing fallback, e.g. Macs like yours' chip|all row), and (BK Main's helper,
Oct 2) no <= 24 GB class as the stand-in for a bigger Mac either: on the network those Macs run
only gpt-oss and Qwen3.5-9B, never gemma. Qwen3.8 figures only from an M5 class for an M5 Mac
(model_ok).

Has data (HAS_DATA_WINDOWS): a class x model has >= 50 ten-minute windows with >= 3 dedicated
Macs each (data_models); a class has data once one model does, and its best model is the highest
$/h among those (best_model; BK Strategy Lab's review of 559c5db: picking it among all models let
a thin high-$ model sink a class with data, M3 Max 64 GB's gemma at 6 windows next to qwen3.6 at
66). A class with data shows its own rows; its models under the bar may show the stand-in's,
labelled per model. Pay-zone bins keep their own 12-window rule.

Displayed $/h: the stand-in's figures x ratio() (this Mac's bandwidth / the stand-in's), shown as
about RANGE_LOW..RANGE_HIGH of that. Rankings and the best model use the stand-in's figures as
they are. Decisions with $ bars (excursions, spikes, the base-reward floor, stall and Guardian
peers) never read stand-in data; only the Manager's starting home may (manager.py
SIMILAR_CLASS_HOME_ENABLED).

lib/similar-class.ts is the same rule for the web UI (shared cases: similar_class_cases.json).
"""

import math
import re

HAS_DATA_WINDOWS = 50  # ten-minute windows with >= MIN_MACS dedicated Macs (BK Strategy Lab, Oct 2)
MIN_MACS = 3
WINDOWS_PER_HOUR = 6  # an hourly row of the network file stands for six ten-minute windows
RANGE_LOW, RANGE_HIGH = 0.6, 1.7  # the stand-in's level error (x1.7 median), as a range
NO_STAND_IN_MAX_GB = 24  # Macs this small keep the features' existing fallback
SMALL_MAX_GB = 36  # <= 36 GB never stands in for >= 48 GB, nor the other way round
GEMMA = 'gemma-4-26b-qat-4bit'
QWEN38 = 'EigenLabs/Qwen3.8-27B-4bit-mtp'  # M5-only capabilities: figures only from M5 to M5
TIERS = ('', 'Pro', 'Max', 'Ultra')
CLASS_RE = re.compile(r'M(\d{1,2})(?: (Pro|Max|Ultra))?\|(\d+)')
# Memory bandwidth in GB/s: the median memory_bandwidth_gbs that Darkbloom's public /v1/stats
# reports per class (BK Strategy Lab's poll, Sep 27-Oct 2; every class had one value), and Apple's
# figure for M1 (not seen on the network). Binned chips differ by memory size (BY_CLASS).
BANDWIDTH_GBS = {
    'M1': 68.25, 'M1 Pro': 200, 'M1 Max': 400, 'M1 Ultra': 800,
    'M2': 100, 'M2 Pro': 200, 'M2 Max': 400, 'M2 Ultra': 800,
    'M3': 100, 'M3 Pro': 150, 'M3 Max': 400, 'M3 Ultra': 819,
    'M4': 120, 'M4 Pro': 273, 'M4 Max': 546,
    'M5': 153, 'M5 Pro': 307, 'M5 Max': 614, 'M5 Ultra': 1200,
    'M6': 153,
}  # fmt: skip
BANDWIDTH_BY_CLASS = {'M3 Max|36': 300, 'M3 Max|96': 300, 'M4 Max|36': 410, 'M5 Max|36': 460}


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def parse(cell):
    """'M5 Max|128' -> {'cell', 'chip': 'M5 Max', 'gen': 5, 'tier': 'Max', 'gb': 128}; None for
    anything else (including 'chip|all' rows)."""
    found = CLASS_RE.fullmatch(cell) if isinstance(cell, str) else None
    if not found or int(found.group(3)) <= 0:
        return None
    gen, tier, gb = int(found.group(1)), found.group(2) or '', int(found.group(3))
    return {'cell': cell, 'chip': cell.rpartition('|')[0], 'gen': gen, 'tier': tier, 'gb': gb}


def cell_name(cell):
    """'M5 Max|64' -> 'M5 Max 64 GB'."""
    name, _, memory = (cell or '').rpartition('|')
    return '%s %s GB' % (name, memory) if name and memory.isdigit() else name or str(cell or '')


def bandwidth(cell):
    """This class's memory bandwidth (GB/s), or None for an unknown chip."""
    c = parse(cell)
    if c is None:
        return None
    return BANDWIDTH_BY_CLASS.get(c['cell'], BANDWIDTH_GBS.get(c['chip']))


def ratio(cell, stand_in):
    """The factor the stand-in's $ figures are scaled by for this Mac: its bandwidth over the
    stand-in's; 1 when either is unknown."""
    a, b = bandwidth(cell), bandwidth(stand_in)
    return a / b if finite(a) and finite(b) and a > 0 and b > 0 else 1.0


def _small(c):
    return c['gb'] <= SMALL_MAX_GB


def _old(c):
    return c['gen'] <= 2  # M1/M2 against M3 and later


def allowed(mac, candidates):
    """The parsed candidates that may stand in for `mac` (parsed): the never-pairs removed."""
    out = [
        o
        for o in candidates
        if o['cell'] != mac['cell']
        and o['gb'] > NO_STAND_IN_MAX_GB
        and _small(o) == _small(mac)
        and (o['tier'] == 'Ultra') == (mac['tier'] == 'Ultra')
    ]
    if any(_old(o) == _old(mac) for o in out):
        out = [o for o in out if _old(o) == _old(mac)]
    return out


def _bw_distance(mac, o):
    a, b = bandwidth(mac['cell']), bandwidth(o['cell'])
    return abs(math.log(b / a)) if finite(a) and finite(b) and a > 0 and b > 0 else math.inf


def _mem_distance(mac, o):
    return abs(math.log(o['gb'] / mac['gb']))


def strategy_lab(mac, candidates, need_gb=None):
    """BK Strategy Lab's rule: (stand-in parsed class, step 1-3) or None. `candidates` are already
    allowed(); need_gb: the model's memory need, when the stand-in must be able to run it."""

    def pick(group, distance):
        return min(
            group,
            key=lambda o: (distance(o), _bw_distance(mac, o), -o['gen'], o['cell']),
            default=None,
        )

    fits = [o for o in candidates if not finite(need_gb) or o['gb'] >= need_gb]
    steps = (
        (
            [o for o in candidates if o['tier'] == mac['tier'] and o['gb'] == mac['gb']],
            lambda o: abs(o['gen'] - mac['gen']),
        ),
        (
            [o for o in fits if o['tier'] == mac['tier'] and o['gen'] == mac['gen']],
            lambda o: _mem_distance(mac, o),
        ),
        (
            [
                o
                for o in fits
                if o['gen'] == mac['gen']
                and abs(TIERS.index(o['tier']) - TIERS.index(mac['tier'])) == 1
            ],
            lambda o: _mem_distance(mac, o),
        ),
    )
    for step, (group, distance) in enumerate(steps, 1):
        found = pick(group, distance)
        if found is not None:
            return found, step
    return None


RULE = strategy_lab  # swap here (and in lib/similar-class.ts) for another validated rule


def choose(cell, candidates, need_gb=None, rule=None):
    """The stand-in for `cell` among `candidates` (classes with data, has_data), or None:
    {'cell': stand-in, 'for': cell, 'step', 'ratio', 'low', 'high'}. None for a Mac of
    <= NO_STAND_IN_MAX_GB, an unknown class, or no allowed candidate."""
    mac = parse(cell)
    if mac is None or mac['gb'] <= NO_STAND_IN_MAX_GB:
        return None
    pool = allowed(mac, [c for c in (parse(x) for x in candidates or ()) if c is not None])
    found = (rule or RULE)(mac, pool, need_gb) if pool else None
    if not found:
        return None
    other, step = found
    r = ratio(cell, other['cell'])
    return {
        'cell': other['cell'],
        'for': cell,
        'step': step,
        'ratio': round(r, 4),
        'low': RANGE_LOW,
        'high': RANGE_HIGH,
    }


def model_ok(model, cell, stand_in):
    """May the stand-in's figures for `model` be shown for `cell`? Qwen3.8 only from M5 to M5."""
    if model != QWEN38:
        return True
    a, b = parse(cell), parse(stand_in)
    return bool(a and b and a['gen'] == 5 and b['gen'] == 5)


def windows_of(models, model):
    """The ten-minute windows behind one class x model (0 when unknown)."""
    w = ((models or {}).get(model) or {}).get('windows') if isinstance(models, dict) else None
    return w if finite(w) else 0


def data_models(models):
    """The models of a class with data: >= HAS_DATA_WINDOWS ten-minute windows with >= 3
    dedicated Macs. `models`: {model: {'windows', 'usdPerHour': $/h or None}}. Sorted."""
    if not isinstance(models, dict):
        return []
    return sorted(m for m in models if windows_of(models, m) >= HAS_DATA_WINDOWS)


def best_model(models):
    """The class's best model: the highest $/h (then most windows) among data_models, or None."""
    ranked = data_models(models)

    def usd(m):
        u = (models.get(m) or {}).get('usdPerHour')
        return u if finite(u) else -math.inf

    return max(ranked, key=lambda m: (usd(m), windows_of(models, m), m), default=None)


def has_data(models):
    """Does a class have data? Yes once one model has HAS_DATA_WINDOWS (its best model, among
    those, then has them too)."""
    return best_model(models) is not None


def with_data(data):
    """The classes of `data` ({class: has_data's models}) that have data, sorted."""
    return sorted(c for c, models in (data or {}).items() if parse(c) and has_data(models))


def label(stand):
    """'Estimated from M5 Max 64 GB Macs (no public data yet for M5 Max 128 GB)'."""
    return 'Estimated from %s Macs (no public data yet for %s)' % (
        cell_name(stand['cell']),
        cell_name(stand['for']),
    )


def model_label(stand):
    """For a model this Mac's class runs too little (its class has data on others):
    'Estimated from M5 Max 48 GB Macs (too few M5 Pro 48 GB Macs run it alone yet)'."""
    return 'Estimated from %s Macs (too few %s Macs run it alone yet)' % (
        cell_name(stand['cell']),
        cell_name(stand['for']),
    )


def usd_range(usd):
    """(low, high) $/h shown for a scaled stand-in figure."""
    return usd * RANGE_LOW, usd * RANGE_HIGH
