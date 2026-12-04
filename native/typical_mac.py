"""Typical Mac now: what the middle Mac of this Mac's class earned lately on each model.

Andrew, Oct 26 2026: the Overview row read "shared ≈$0.16" beside this Mac's own $0.044 while Macs
like his were earning about what he was. That figure came from the weekly pay summaries other
BloomGauge Macs send (30 days of pay each, a handful of senders, the middle ones weighted by warm
hours), so it priced last week's market and leaned to the best-paid sender. This is built the other
way round, from the public file this app already fetches (network_view) and nothing else:

  an hour's typical $/h  = the median requests an hour of the class's Macs (req_h_median: the middle
                           Mac, idle ones counted) x the file's list-price $ a request that hour
                           (usd_h / req_h: the network's prompt size and the class's completion size)
  a figure at a load     = the median of those hours whose model load fell in the same one of the
                           file's 8 load bins (zone_edges), over the newest 24 hours, or the newest 48
                           when 24 hold too few, and only when it has MIN_HOURS of them

An hour counts only when it has MIN_MACS Macs of this exact class running the model alone (the
file's own floor is 3; the old pooled figure's was 5 senders), the file marks it 'loaded', and it
is not a small-request wave hour (the class's completion tokens a request under WAVE_RATIO of its
usual, wave_check's own test): the file prices every request at the whole network's prompt size,
so in a wave it reads several times too high. A model in a wave now gets no figure at all (every
hour that would speak for "now" is one of those); so does one with too little history to tell. No
figure means the row shows none. Nothing here reads a sender's pay, a sender's id, or this Mac.

Display only: the Manager, the rings, Pays now and Analysis never read it. Pure: no I/O, no clock
of its own. The file's list prices are Darkbloom's own formula, which paid about list price for a
job's own tokens (median real / list 0.987 to 0.998 on one Mac's Oct 16 ledger), but the file
prices every request at the network's token mix, which landed within x2 of one Mac's own $ a job
on 33 of 37 Gemma and GPT-OSS days (network_evidence.USD_ERROR): an estimate, not anyone's pay.
"""

import math
import statistics

import wave_check

# Hours read: the newest day, else the newest two (Andrew: "the last day or two").
WINDOWS = (24, 48)
MIN_HOURS = 3  # hours at a similar load behind a figure
MIN_MACS = 5  # Macs of the class behind an hour
EDGES = (0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2)  # the file's zone_edges (the last bin is open)
BINS = len(EDGES)

finite = wave_check.finite


def _numbers(values, n):
    if not isinstance(values, list) or len(values) != n:
        return None
    return [v if finite(v) else None for v in values]


def bin_of(pressure):
    """The load bin of `pressure` (0 .. BINS - 1), or None for a negative or missing load."""
    if not finite(pressure) or pressure < 0:
        return None
    return max(i for i, edge in enumerate(EDGES) if pressure >= edge)


def _network(blob, models, hours):
    """({model: [pressure or None] per hour index}, prompt tokens a request per hour index, or None)."""
    net = blob.get('network')
    net = net if isinstance(net, dict) else {}
    pressure = {}
    for s in net.get('series') if isinstance(net.get('series'), list) else ():
        if not isinstance(s, dict):
            continue
        m, t0, values = s.get('m'), s.get('t0'), s.get('pressure')
        if not (isinstance(m, int) and 0 <= m < len(models) and isinstance(t0, int) and t0 >= 0):
            continue
        if not isinstance(values, list) or t0 + len(values) > hours:
            continue
        row = [None] * hours
        for i, v in enumerate(_numbers(values, len(values))):
            row[t0 + i] = v
        pressure[models[m]] = row
    prompts = _numbers(net.get('prompt_tokens_per_request'), hours)
    return pressure, prompts


def _class_rows(blob, cell, classes, models, hours):
    """{model: {hour index: {macs, req, med, usd, loaded}}} for this exact class (no same-chip
    stand-in: "Macs like this one" means this chip and this memory)."""
    if cell not in classes:
        return {}
    ci = classes.index(cell)
    out = {}
    for s in (blob.get('hourly') or {}).get('series') or ():
        if not isinstance(s, dict) or s.get('c') != ci or s.get('priced') is False:
            continue
        m, t0 = s.get('m'), s.get('t0')
        if not (isinstance(m, int) and 0 <= m < len(models) and isinstance(t0, int) and t0 >= 0):
            continue
        if not isinstance(s.get('macs'), list):
            continue
        n = len(s['macs'])
        if t0 + n > hours:
            continue
        cols = {f: _numbers(s.get(f), n) for f in ('macs', 'req_h', 'req_h_median', 'usd_h')}
        if any(c is None for c in cols.values()):
            continue
        method = s.get('method')
        method = method if isinstance(method, list) and len(method) == n else [None] * n
        rows = {
            t0 + i: {
                'macs': cols['macs'][i],
                'req': cols['req_h'][i],
                'med': cols['req_h_median'][i],
                'usd': cols['usd_h'][i],
                'loaded': method[i] == 'loaded',
            }
            for i in range(n)
        }
        out[models[m]] = rows
    return out


def _prices(blob):
    """{model: (usd per input token, usd per output token)} from the file's own pricing, the units
    wave_check.completion reads."""
    models = (
        (blob.get('pricing') or {}).get('models') if isinstance(blob.get('pricing'), dict) else None
    )
    out = {}
    for model, p in (models or {}).items() if isinstance(models, dict) else ():
        if isinstance(p, list) and len(p) == 2 and all(finite(x) and x > 0 for x in p):
            out[model] = (p[0] / 1e6, p[1] / 1e6)
    return out


def _usual(rows, prompts, price, newest):
    """The class's usual completion tokens a request on this model (wave_check's baseline), and
    each hour's own: ({hour: tokens}, usual or None)."""
    levels = {}
    for h, r in rows.items():
        if r['macs'] is None or r['macs'] < wave_check.MIN_MACS:
            continue
        if r['req'] is None or r['usd'] is None or h >= len(prompts) or prompts[h] is None:
            continue
        v = wave_check.completion(r['usd'], r['req'], prompts[h], price)
        if v is not None:
            levels[h] = v
    old = [v for h, v in levels.items() if h <= newest - wave_check.BASE_SKIP_HOURS]
    if len(old) < wave_check.BASE_MIN_HOURS:
        return levels, None
    usual = statistics.median(old)
    return levels, (usual if usual > 0 else None)


def _hour_pay(r):
    """The median Mac's list-price $ that hour, or None: no median or no price to read."""
    if r['req'] is None or r['usd'] is None or r['med'] is None or r['req'] < 0 or r['med'] < 0:
        return None
    if r['req'] == 0:
        return 0.0
    return r['med'] * r['usd'] / r['req']


def typical_now(blob, cell, now):
    """{'at' (the end of the file's newest hour, epoch; the hours read are the newest 24 or 48 of
    the file, not of the class), 'edges' (the load bins), 'models': {model:
    [bin or None] x BINS}} for this Mac's class `cell`, a bin being {'usd' (the typical Mac's $/h
    at a load in it), 'hours' (hours behind it), 'macs' (the fewest Macs in any of them), 'window'
    (24 or 48 hours read)}; or None: no file, no class, or a file older than wave_check.STALE_SECONDS.
    A model with no bin to show is left out."""
    if not isinstance(blob, dict) or not isinstance(cell, str):
        return None
    waves = wave_check.waves(blob, cell, now)
    if waves is None:
        return None
    t = blob.get('time') if isinstance(blob.get('time'), dict) else {}
    start, hours = wave_check.parse_time(t.get('hour_start')), t.get('hours')
    classes, models = blob.get('classes'), blob.get('models')
    if not (
        isinstance(hours, int)
        and start is not None
        and isinstance(classes, list)
        and isinstance(models, list)
    ):
        return None
    pressure, prompts = _network(blob, models, hours)
    if prompts is None:
        return None
    prices = _prices(blob)
    by_model = _class_rows(blob, cell, classes, models, hours)
    if not by_model:
        return None
    # The file's newest hour: a class that went quiet does not make old hours "now".
    newest = hours - 1
    out = {}
    for model, rows in by_model.items():
        price, loads = prices.get(model), pressure.get(model)
        if not price or not loads or wave_check.on(waves, model):
            continue
        levels, usual = _usual(rows, prompts, price, newest)
        if usual is None:
            continue
        per_bin = [[] for _ in range(BINS)]  # (age in hours, $/h, Macs)
        for h, r in rows.items():
            age = newest - h
            if age >= max(WINDOWS) or not r['loaded'] or r['macs'] is None or r['macs'] < MIN_MACS:
                continue
            pay, b = _hour_pay(r), bin_of(loads[h])
            if pay is None or b is None:
                continue
            if r['req'] > 0 and (h not in levels or levels[h] / usual < wave_check.WAVE_RATIO):
                continue  # a wave hour, or one that cannot be told: its price per request is not the class's
            per_bin[b].append((age, pay, r['macs']))
        bins = []
        for hours_in in per_bin:
            found = None
            for window in WINDOWS:
                seen = [x for x in hours_in if x[0] < window]
                if len(seen) >= MIN_HOURS:
                    found = {
                        'usd': round(statistics.median(x[1] for x in seen), 5),
                        'hours': len(seen),
                        'macs': int(min(x[2] for x in seen)),
                        'window': window,
                    }
                    break
            bins.append(found)
        if any(bins):
            out[model] = bins
    return {'at': start + hours * 3600, 'edges': list(EDGES), 'models': out}


# Typical Mac's range (Andrew, Oct 28: "shouldn't this graph show the typical hour for that
# chip/mem/model combo, not just your own mac?"). Pays now draws it where this Mac has too few hours
# of its own (lib/expected-pay.ts BAND_MEASURED_HOURS).
BAND_MIN_HOURS = 10  # hours behind a range: the own band counts as measured from 10 too
BAND_COVER = 0.8  # expected_pay.BAND_COVER: the middle 8 hours in 10


def _chip_of(cell):
    """'M5 Pro|all' for 'M5 Pro|48' (the file's any-memory class), or None."""
    chip = cell.split('|')[0] if isinstance(cell, str) and '|' in cell else None
    return '%s|all' % chip if chip and cell != '%s|all' % chip else None


def _band(hours_in):
    """(low, typical, high) of the typical Mac's $/h: the BAND_COVER middle of the hours at order
    statistics (n + 1) x 10% and 90% (expected_pay.band_of's, without its prior) and their median."""
    s = sorted(hours_in)
    n = len(s)
    tail = (1 - BAND_COVER) / 2
    i, j = math.floor((n + 1) * tail) - 1, math.ceil((n + 1) * (1 - tail)) - 1
    return s[max(i, 0)], statistics.median(s), s[min(j, n - 1)]


def typical_band(blob, cell, now):
    """{model: {'low', 'mid', 'high' (the typical Mac's $/h: where 8 in 10 of its hours landed and
    the middle one, at any load), 'hours', 'macs' (the fewest Macs in any of them), 'window' (24 or
    48), 'group' (the class read: this exact type, else its chip at any memory)}} for this Mac's
    class `cell`, or None: no file, no class, or a file older than wave_check.STALE_SECONDS.

    typical_now's rules for which hours count (MIN_MACS of the class on the model alone, 'loaded',
    no small-request wave hour, the file's newest 24 hours else 48), BAND_MIN_HOURS of them, and a
    model in a wave now gets none. A model the exact type can't speak for is read from its chip.
    Display only, like typical_now."""
    if not isinstance(blob, dict) or not isinstance(cell, str):
        return None
    t = blob.get('time') if isinstance(blob.get('time'), dict) else {}
    start, hours = wave_check.parse_time(t.get('hour_start')), t.get('hours')
    classes, models = blob.get('classes'), blob.get('models')
    if not (
        isinstance(hours, int)
        and start is not None
        and isinstance(classes, list)
        and isinstance(models, list)
    ):
        return None
    _, prompts = _network(blob, models, hours)
    if prompts is None:
        return None
    prices = _prices(blob)
    newest = hours - 1
    out, read = {}, False
    for group in (cell, _chip_of(cell)):
        if group is None:
            continue
        waves = wave_check.waves(blob, group, now)
        if waves is None:
            continue
        read = True
        for model, rows in _class_rows(blob, group, classes, models, hours).items():
            price = prices.get(model)
            if model in out or not price or wave_check.on(waves, model):
                continue
            levels, usual = _usual(rows, prompts, price, newest)
            if usual is None:
                continue
            seen = []  # (age in hours, $/h, Macs)
            for h, r in rows.items():
                age = newest - h
                if age >= max(WINDOWS) or not r['loaded'] or r['macs'] is None or r['macs'] < MIN_MACS:
                    continue
                pay = _hour_pay(r)
                if pay is None:
                    continue
                if r['req'] > 0 and (h not in levels or levels[h] / usual < wave_check.WAVE_RATIO):
                    continue
                seen.append((age, pay, r['macs']))
            for window in WINDOWS:
                inside = [x for x in seen if x[0] < window]
                if len(inside) >= BAND_MIN_HOURS:
                    low, mid, high = _band([x[1] for x in inside])
                    out[model] = {
                        'low': round(low, 5),
                        'mid': round(mid, 5),
                        'high': round(high, 5),
                        'hours': len(inside),
                        'macs': int(min(x[2] for x in inside)),
                        'window': window,
                        'group': group,
                    }
                    break
    return out if read else None
