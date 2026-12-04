"""The Kept busy ceiling, in Python (1.63): the most this Mac makes on a model when requests keep
it busy. A port of lib/pay-estimate.ts (collectStretches, modelPeaks, ceilingUSD, promptPerOutput),
which the Analysis table's estimate already uses in the browser, so the Manager and the Pay now
graph can read the same number. Same constants, same rules; pure, nothing here reads or decides
anything.

  ceiling = the model's busiest ten-minute stretches on this Mac (PEAK_PERCENTILE of them, as output
  tokens a minute), at the list price, with prompt tokens at the network's average per output token.

A stretch is a session's UTC ten minutes with at least STRETCH_MIN_READINGS one-minute readings, all
above zero; its rate is their mean. Only sessions with one model count (two loaded at once share the
Mac). The first reading of a session or after a hole is left out (that minute can read high). A
model with fewer than PEAK_MIN_STRETCHES has no peak.

`answer` is one /api/traffic-history answer (metric=tokens, scope=models): {'samples': [{'at',
'rate60' (tokens a second or None), 'sessionId'}], 'sessions': [{'id', 'models'}]}.
"""

import math

STRETCH_SECONDS = 600
STRETCH_MIN_READINGS = 8
PEAK_MIN_STRETCHES = 6
PEAK_PERCENTILE = 0.9


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def percentile(values, q):
    """Nearest rank, as lib/hero-traffic percentile."""
    if not values:
        return None
    ordered = sorted(values)
    rank = min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))
    return ordered[rank]


def collect_stretches(answer, into):
    """Add one answer's busy stretches to `into` ({model: [output tokens a minute]})."""
    if not isinstance(answer, dict) or not isinstance(answer.get('samples'), list):
        return
    model = {}
    for s in answer.get('sessions') if isinstance(answer.get('sessions'), list) else ():
        if not isinstance(s, dict):
            continue
        models = s.get('models')
        names = (
            list(dict.fromkeys(m for m in models if isinstance(m, str) and m))
            if isinstance(models, list)
            else []
        )
        if type(s.get('id')) is int and len(names) == 1:
            model[s['id']] = names[0]
    samples = sorted(
        (
            s
            for s in answer['samples']
            if isinstance(s, dict) and finite(s.get('at')) and type(s.get('sessionId')) is int
        ),
        key=lambda s: s['at'],
    )
    stretches = {}
    reading = {}
    for s in samples:
        rate = s.get('rate60')
        rate = rate if finite(rate) and rate >= 0 else None
        after = reading.get(s['sessionId'], False)
        reading[s['sessionId']] = rate is not None
        name = model.get(s['sessionId'])
        if not name or rate is None or not after:
            continue
        key = (s['sessionId'], math.floor(s['at'] / STRETCH_SECONDS))
        stretch = stretches.setdefault(key, {'model': name, 'rates': [], 'idle': False})
        if rate > 0:
            stretch['rates'].append(rate * 60)
        else:
            stretch['idle'] = True
    for stretch in stretches.values():
        if stretch['idle'] or len(stretch['rates']) < STRETCH_MIN_READINGS:
            continue
        into.setdefault(stretch['model'], []).append(sum(stretch['rates']) / len(stretch['rates']))


def model_peaks(stretches):
    """{model: peak output tokens a minute}; a model under PEAK_MIN_STRETCHES has none."""
    out = {}
    for name, rates in stretches.items():
        if len(rates) >= PEAK_MIN_STRETCHES:
            p = percentile(rates, PEAK_PERCENTILE)
            if p is not None and p > 0:
                out[name] = p
    return out


def ceiling_usd(per_minute, input_usd_per_million, output_usd_per_million, prompt_per_output):
    """Dollars an hour at `per_minute` output tokens, with `prompt_per_output` prompt tokens each,
    at list prices in USD per million. None without all of them."""
    if (
        not finite(per_minute)
        or per_minute <= 0
        or not finite(input_usd_per_million)
        or not finite(output_usd_per_million)
        or not finite(prompt_per_output)
        or prompt_per_output < 0
    ):
        return None
    return (
        per_minute * 60 * (output_usd_per_million + prompt_per_output * input_usd_per_million) / 1e6
    )


def prompt_per_output(prompt_tokens, output_tokens):
    """Prompt tokens per output token over the network's last day; None when unknown."""
    if finite(prompt_tokens) and finite(output_tokens) and output_tokens > 0 and prompt_tokens >= 0:
        return prompt_tokens / output_tokens
    return None
