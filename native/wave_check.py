"""Small-request waves: when Macs like this one are handed mostly tiny requests on a model.

From 00Z on Oct 23, 2026, Gemma on an M5 Pro 48 GB was paid $0.0085 an hour against $0.068 the
weeks before, while the public file still read $0.07: the file prices each request at the whole
network's prompt size that hour (about 2,400 tokens), and the requests this class was handed had
shrunk (this Mac: 637 prompt tokens a job, 53% of jobs 1 token out). The class's completion
tokens a request, which the file does carry, fell with them: about 100 the week before, 8 to 46
in the wave. Older chips fell further; M5 Max classes barely moved. Other models on the same
class did not change.

This module reads that from the public file this app already fetches (network_view), per model of
this Mac's class, and nothing else:

  completion tokens a request, per hour = (usd_h / req_h - network prompt tokens x input price)
                                          / output price
  its usual level = the median over the file's hours older than the newest BASE_SKIP_HOURS
  ratio r = the hour's level / usual

An hour with r under WAVE_RATIO is a wave hour. A wave hour's pay is re-priced with the prompt size
scaled by r and the median Mac's requests (req_h_median: in a wave a few Macs take most of the
work, so the mean reads high): adjusted = req_h_median x (prompt x r x input price + completion x
output price). Its factor is adjusted / usd_h, held to FACTOR_MIN..1. A model is in a wave when at
least WAVE_MIN_HOURS of its newest RECENT_HOURS published hours are wave hours; its factor is then
the median of those hours' factors (1 for an hour that is not one), else 1.

Backtest (bloomgauge/gemma-spam/analysis.py, Oct 24): Gemma, M5 Pro|48, against this Mac's own pay.
In the 9 usable wave hours the file was a median 7.3x too high, the adjusted figure 1.4x. In 95
ordinary hours the adjustment would be worse than the file (1.44x against 1.22x), which is why it
only applies in a wave. One Mac, one class, one wave: a measured fix for what happened, not a law.

What reads it: pay_now.compare (the Manager's Standard test) prices the model the Mac serves no
higher than its own factor while it is in a wave, and a model it is not serving by its own factor
then; switch_rules.end_check never sends a trip home to a model in a wave on this Mac's own pay
alone. The Overview's model rows do the same (collector.pay_curves, lib/pay-zones.ts scaleEstimate). Pure: no I/O, no clock of its own.
"""

import statistics
from datetime import datetime, timezone

WAVE_RATIO = 0.6  # completion tokens a request under this share of usual: a wave hour
BASE_SKIP_HOURS = 24  # the newest hours never set the usual level
BASE_MIN_HOURS = 24  # hours of usual level needed before anything is said
RECENT_HOURS = 3  # the newest published hours read
RECENT_SPAN_HOURS = 6  # ... within this many hours of the file's newest
WAVE_MIN_HOURS = 2  # wave hours among them for the model to be in a wave
FACTOR_MIN = 0.05
STALE_SECONDS = 3 * 3600  # a file older than this says nothing about now
MIN_MACS = 3


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float('inf')


def parse_time(value):
    """The file's '2026-10-24T01:00:55Z' as epoch seconds (network_view.parse_time), or None."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def _numbers(values, n):
    if not isinstance(values, list) or len(values) != n:
        return None
    return [v if finite(v) else None for v in values]


def _prices(blob):
    """{model: (usd per input token, usd per output token)} from the file's own pricing."""
    out = {}
    models = ((blob.get('pricing') or {}).get('models')) if isinstance(blob.get('pricing'), dict) else None
    for model, p in (models or {}).items() if isinstance(models, dict) else ():
        if isinstance(p, list) and len(p) == 2 and all(finite(x) and x > 0 for x in p):
            out[model] = (p[0] / 1e6, p[1] / 1e6)
    return out


def _rows(blob, cell):
    """{model: {hour index: (macs, req_h, req_h_median, usd_h)}} for `cell`, else for its chip|all
    row where the class has none ('chip'); {model: 'class' | 'chip'} beside it."""
    classes, models = blob.get('classes') or [], blob.get('models') or []
    hours = (blob.get('time') or {}).get('hours')
    if not isinstance(hours, int) or not isinstance(cell, str):
        return {}, {}
    chip_cell = cell.rpartition('|')[0] + '|all'
    found = {}
    for s in (blob.get('hourly') or {}).get('series') or ():
        if not isinstance(s, dict):
            continue
        c, m, t0 = s.get('c'), s.get('m'), s.get('t0')
        if not (isinstance(c, int) and 0 <= c < len(classes) and isinstance(m, int) and 0 <= m < len(models)):
            continue
        which = 'class' if classes[c] == cell else 'chip' if classes[c] == chip_cell else None
        if which is None or not isinstance(t0, int) or t0 < 0 or not isinstance(s.get('macs'), list):
            continue
        n = len(s['macs'])
        if t0 + n > hours:
            continue
        cols = [_numbers(s.get(f), n) for f in ('macs', 'req_h', 'req_h_median', 'usd_h')]
        if cols[0] is None or cols[1] is None or cols[3] is None:
            continue
        med = cols[2] or [None] * n
        row = {
            t0 + i: (cols[0][i], cols[1][i], med[i], cols[3][i])
            for i in range(n)
            if cols[0][i] is not None and cols[0][i] >= MIN_MACS
        }
        if row:
            found.setdefault(models[m], {})[which] = row
    rows, basis = {}, {}
    for model, by in found.items():
        which = 'class' if 'class' in by else 'chip'
        rows[model], basis[model] = by[which], which
    return rows, basis


def completion(usd, req, prompt, price):
    """The class's completion tokens a request that hour, from the file's own formula, or None."""
    if not (finite(usd) and finite(req) and req > 0 and finite(prompt) and price):
        return None
    return max(0.0, (usd / req - prompt * price[0]) / price[1])


def _model(row, prompts, price, newest):
    levels = {h: completion(usd, req, prompts[h] if h < len(prompts) else None, price)
              for h, (_, req, _, usd) in row.items()}
    levels = {h: v for h, v in levels.items() if v is not None}
    old = [v for h, v in levels.items() if h <= newest - BASE_SKIP_HOURS]
    if len(old) < BASE_MIN_HOURS:
        return None
    usual = statistics.median(old)
    if not usual > 0:
        return None
    recent = sorted(h for h in levels if h > newest - RECENT_SPAN_HOURS)[-RECENT_HOURS:]
    if not recent:
        return None
    factors, ratios, waves = [], [], 0
    for h in recent:
        _, req, req_med, usd = row[h]
        r = levels[h] / usual
        ratios.append(r)
        if r < WAVE_RATIO and finite(req_med) and usd > 0:
            waves += 1
            scaled = max(FACTOR_MIN, r)
            adjusted = req_med * (prompts[h] * scaled * price[0] + levels[h] * price[1])
            factors.append(min(1.0, max(FACTOR_MIN, adjusted / usd)))
        else:
            factors.append(1.0)
    on = waves >= WAVE_MIN_HOURS
    return {
        'on': on,
        'factor': round(statistics.median(factors), 4) if on else 1.0,
        'ratio': round(statistics.median(ratios), 3),
        'completion': round(statistics.median(levels[h] for h in recent), 1),
        'usual': round(usual, 1),
        'hours': len(recent),
        'waveHours': waves,
    }


def waves(blob, cell, now):
    """{'at' (the file's newest hour, epoch), 'models': {model: {'on', 'factor', 'ratio',
    'completion', 'usual', 'hours', 'waveHours', 'basis'}}} for this Mac's class `cell`, or None:
    no file, no class, or a file older than STALE_SECONDS. A model with too little history is left
    out (no wave known: factor 1)."""
    if not isinstance(blob, dict) or not isinstance(cell, str):
        return None
    made = parse_time(blob.get('generated_at'))
    start = parse_time((blob.get('time') or {}).get('hour_start'))
    if made is None or start is None or not finite(now) or now - made > STALE_SECONDS:
        return None
    prompts = (blob.get('network') or {}).get('prompt_tokens_per_request')
    if not isinstance(prompts, list):
        return None
    prompts = [v if finite(v) else None for v in prompts]
    prices = _prices(blob)
    rows, basis = _rows(blob, cell)
    if not rows:
        return None
    newest = max(max(r) for r in rows.values())
    out = {}
    for model, row in rows.items():
        price = prices.get(model)
        if not price:
            continue
        got = _model(row, prompts, price, newest)
        if got:
            out[model] = {**got, 'basis': basis[model]}
    return {'at': start + newest * 3600, 'models': out}


def entry(w, model):
    """`model`'s row of waves(), or None."""
    models = (w or {}).get('models') if isinstance(w, dict) else None
    if not isinstance(models, dict) or not isinstance(model, str):
        return None
    e = models.get(model)
    return e if isinstance(e, dict) else None


def on(w, model):
    """True when `model` is in a wave on this Mac's class."""
    e = entry(w, model)
    return bool(e and e.get('on'))


def factor(w, model):
    """`model`'s wave factor (1.0 when it is not in one or nothing is known)."""
    e = entry(w, model)
    f = e.get('factor') if e and e.get('on') else None
    return min(1.0, max(FACTOR_MIN, f)) if finite(f) else 1.0


def serving_scale(w, serving, ratio):
    """What the model this Mac serves is scaled by: `ratio` (this Mac's recent pay over its
    estimate), never above its own wave factor while it is in a wave on this class. The ratio is
    the Mac's last 3 hours across every model it ran, so right after a move back to a model in a
    wave it still reads the hours before (Oct 24 04:18Z: back on Gemma at 14 tokens out a request,
    priced as if paid in full, so the Manager stayed)."""
    return min(ratio, factor(w, serving)) if on(w, serving) else ratio


def other_scale(w, serving, other, ratio):
    """What a model this Mac is NOT serving is scaled by, next to `ratio` (what this Mac was paid
    lately over its estimate, which the serving model keeps). Without a wave on the serving model:
    `ratio` as before, never above the other model's own wave factor. With one, and the Mac paid
    under its estimate: the other model's own factor, since the shortfall is the serving model's
    wave on this class, not this Mac."""
    if ratio < 1.0 and on(w, serving):
        return factor(w, other)
    return min(ratio, factor(w, other))
