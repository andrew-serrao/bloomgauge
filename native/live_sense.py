"""Live sensing, shadow only (Andrew, Oct 30 2026: "OK step 1 shadow"; design page
https://claude.ai/artifact/4sG73cyfxLuJUjWjAkywHB). The Manager ranks on expected pay that rests
on past hours, while the public capacity feed (opt_network) has every model's load every 30 s. This
scores what a Manager re-ranking on that live load would do, and changes nothing.

Every EVERY_SECONDS, on Recommended's look (recommend.Recommender.look), each model's expected pay
(expected_source's one snapshot, after the wave rule) is scaled by its live load:

    fast = usdPerHour x (load now / mean load over the last BASE_SECONDS) ** BETA

load being requests per warm Mac (capacity_feed.pressure), load now the switch rules' own reading
(capacity_feed.now_pressure), the factor clamped to FACTOR_MIN..FACTOR_MAX and 1 without both
readings. recommend.pick on the fast figures, with its own standing pick, is the shadow pick. The
unproven models (neither this Mac's own pay nor Macs like yours' real pay behind them) with the
fastest-rising load are what it would hand the exploration trial (explore.py's
context['exploreAssignment'] models, best first): logged only.

Tested on Andrew's M5 Pro 48 GB (Oct 16-29, 5-minute points): last-hour pay x (load now / last
hour's load) cut the 15-minute miss on Gemma 7% (x2.02 -> x1.87, CI 5-10%, 1,639 points), 60-minute
4%; Qwen 3.5 9B no change. BETA stays 1 until a per Mac type x model fit beats it on pick regret
(a chip-wide 2.8 on M5 Pro made misses worse, Oct 30).

Tie-breaker, log only and off unless BLOOM_SENSE_TIE=1 (Andrew, Oct 30: "ok default"): models within
TIE_SHARE of the shadow pick's fast pay are tied; the smaller memory estimate breaks the tie, then
Darkbloom's needs-machines label. The result stays in Sensor.last['tie'] and the app log. It never
reaches recommend.pick, the Manager or an event.

Events (bloom_events, so detailed usage data carries them): sense.shadow once a look, and
sense.model for at most MODELS_MAX models (the shadow's ranking, the serving model always). A
replay can rebuild any BETA from base, load and was.

observe() is a hook in code that must not change behavior: it never raises and returns nothing.
"""

import logging
import math
import os
import statistics

import bloom_events
import capacity_feed
import network_supply_demand
import recommend

log = logging.getLogger('bloom.live_sense')

EVERY_SECONDS = 300  # one shadow look per 5 minutes; looks come about once a minute
SLACK_SECONDS = 10  # a look this early still counts as the next one
BASE_SECONDS = 3600  # the load the estimate's newest hour saw
BASE_MIN_SAMPLES = 60  # of ~120 per hour
BETA = 1.0
FACTOR_MIN = 0.25
FACTOR_MAX = 4.0
MODELS_MAX = 8
EXPLORE_MAX = 3
TIE_ENV = 'BLOOM_SENSE_TIE'  # '1' turns the tie-breaker's log on; off otherwise
TIE_SHARE = 0.05  # (Andrew, Oct 30) models within 5% of the shadow pick's fast pay are tied
HUNDREDTHS = 10000  # USD to hundredths of a cent (the event log's pay unit)


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def loads(h, models, now):
    """model -> (load now, mean load over BASE_SECONDS), either None when the feed lacks it."""
    models = list(models)
    current = capacity_feed.now_pressure(h, models, now)
    samples = capacity_feed.capacity_samples(h, models, now - BASE_SECONDS, now)
    out = {}
    for model in models:
        seen = [s[1] for s in samples.get(model, ()) if finite(s[1])]
        base = statistics.fmean(seen) if len(seen) >= BASE_MIN_SAMPLES else None
        out[model] = (current.get(model), base)
    return out


def factor(now_load, base_load, beta=BETA):
    """Pure: the live load's multiplier on expected pay; 1 without both readings. A model with no
    load in the last hour and some now gets FACTOR_MAX."""
    if not (finite(now_load) and finite(base_load)) or now_load < 0 or base_load < 0:
        return 1.0
    if base_load == 0:
        return 1.0 if now_load == 0 else FACTOR_MAX
    return min(FACTOR_MAX, max(FACTOR_MIN, (now_load / base_load) ** beta))


def fast(estimates, sensed, beta=BETA):
    """Pure: `estimates` with usdPerHour scaled by each model's factor (others as they are)."""
    out = {}
    for m, e in (estimates or {}).items():
        if isinstance(e, dict) and finite(e.get('usdPerHour')):
            k = factor(*sensed.get(m, (None, None)), beta=beta)
            out[m] = {**e, 'usdPerHour': e['usdPerHour'] * k, 'factor': k}
        else:
            out[m] = e
    return out


def proven(e):
    """This Mac's own pay or Macs like yours' real pay stands behind `e`."""
    return e.get('tier') == 'own' or recommend.source_of(e).get('paid')


def explore(fast_estimates, rows, current, selected):
    """Pure: the unproven models a trial would go to, best first: fastest-rising load, then fast
    pay. Only models Recommended may name; never the serving one."""
    pool = recommend.eligible(rows, current, selected)
    found = [
        (m, e)
        for m, e in (fast_estimates or {}).items()
        if m in pool
        and m != current
        and isinstance(e, dict)
        and finite(e.get('usdPerHour'))
        and not proven(e)
    ]
    found.sort(key=lambda p: (-p[1].get('factor', 1.0), -p[1]['usdPerHour'], p[0]))
    return [m for m, _ in found[:EXPLORE_MAX]]


def tie_enabled():
    return os.environ.get(TIE_ENV) == '1'


def tie_break(shadow, rows, needing):
    """Pure: who the shadow pick would be if a tie went to the tie-breaker, as {'tied': [models],
    'model': winner, 'by': 'ram' | 'needs' | None, 'shadow': the plain pick}, or None when fewer
    than two models are within TIE_SHARE of the shadow pick's fast pay. The serving model is kept
    when the breakers find nothing between the tied models. Breakers, in order: the smaller memory
    estimate (more room on this Mac; rows' memoryGB, models without one don't count), then
    Darkbloom's needs-machines label (`needing`: the models network_supply_demand.needs names).
    Ranking order is pick()'s, so a model it ranked above stays above on a full tie."""
    ranked = (shadow or {}).get('ranked') or ()
    if not ranked or not finite(ranked[0].get('usdPerHour')):
        return None
    top = shadow['model']
    pay = {r['model']: r['usdPerHour'] for r in ranked if finite(r.get('usdPerHour'))}
    if top not in pay:
        return None
    tied = [m for m in pay if pay[m] >= pay[top] * (1 - TIE_SHARE)]
    if len(tied) < 2:
        return None
    memory = {
        r['id']: r['memoryGB']
        for r in rows or ()
        if isinstance(r, dict) and r.get('id') in tied and finite(r.get('memoryGB'))
    }
    winner, by = top, None
    if len(set(memory.values())) > 1 and set(memory) == set(tied):
        lowest = min(memory.values())
        winner, by = next(m for m in tied if memory[m] == lowest), 'ram'
    if by is None or winner == top:
        wanted = [m for m in tied if m in (needing or ())]
        if wanted and top not in wanted:
            winner, by = wanted[0], 'needs'
    return {'tied': tied, 'model': winner, 'by': by if winner != top else None, 'shadow': top}


class Sensor:
    """The shadow Manager's standing pick and when it last looked (in memory)."""

    def __init__(self):
        self.at = -math.inf
        self.previous = None  # {'model', 'since'}: pick()'s stickiness, the shadow's own
        self.last = None

    def observe(self, o, estimates, rows, current, home, selected, x, found, now):
        """One shadow look, at most every EVERY_SECONDS; logs and keeps self.last. Never raises."""
        try:
            if now - self.at < EVERY_SECONDS - SLACK_SECONDS:
                return
            h = getattr(o, 'h', None)
            if h is None or not hasattr(h, 'db') or not isinstance(estimates, dict):
                return
            self.at = now
            self.last = self.look(h, estimates, rows, current, home, selected, x, found, now)
            if self.last:
                note(self.last)
        except Exception:
            log.exception('Live sensing failed; it only logs')

    def look(self, h, estimates, rows, current, home, selected, x, found, now):
        models = sorted(m for m, e in estimates.items() if isinstance(e, dict))
        if not models:
            return None
        sensed = loads(h, models, now)
        scaled = fast(estimates, sensed)
        shadow = recommend.pick(scaled, rows, current, home, selected, self.previous, x, now)
        if shadow is not None:
            self.previous = {'model': shadow['model'], 'since': shadow['since']}
        ranked = [r['model'] for r in (shadow or {}).get('ranked') or ()]
        order = ranked + [m for m in models if m not in ranked]
        if current in order:  # the serving model always gets its line
            order = [current] + [m for m in order if m != current]
        lines = []
        for m in order:
            e, s = estimates.get(m), scaled.get(m)
            if not (isinstance(e, dict) and finite(e.get('usdPerHour'))):
                continue
            now_load, base_load = sensed.get(m, (None, None))
            lines.append({'model': m, 'pay': s['usdPerHour'], 'base': e['usdPerHour'],
                          'factor': s['factor'], 'load': now_load, 'was': base_load})  # fmt: skip
            if len(lines) == MODELS_MAX:
                break
        tie = None
        if shadow is not None and tie_enabled():
            try:  # a tie's breakers are facts the log wants beside the shadow pick, nothing more
                needing = {n['model'] for n in network_supply_demand.needs(h, order, now)}
                tie = tie_break(shadow, rows, needing)
            except Exception:
                log.exception('Tie-breaker failed; it only logs')
            if tie:
                log.info('Tie-breaker (log only): tied=%s shadow=%s would pick %s by %s',
                         tie['tied'], tie['shadow'], tie['model'], tie['by'])  # fmt: skip
        return {
            'tie': tie,
            'at': now,
            'model': (shadow or {}).get('model'),
            'current': current,
            'recommended': (found or {}).get('model'),
            'explore': explore(scaled, rows, current, selected),
            'lines': lines,
        }


def note(look):
    """sense.shadow, then one sense.model per line."""
    bloom_events.emit(
        'sense.shadow',
        model=look['model'],
        current=look['current'],
        recommended=look['recommended'],
        agree=look['model'] == look['recommended'] if look['model'] else None,
        explore=(look['explore'] or [None])[0],
        weighed=len(look['lines']),
    )
    for line in look['lines']:
        bloom_events.emit(
            'sense.model',
            model=line['model'],
            pay=line['pay'] * HUNDREDTHS,
            base=line['base'] * HUNDREDTHS,
            factor=line['factor'] * 100,
            load=line['load'] * 100 if finite(line['load']) else None,
            was=line['was'] * 100 if finite(line['was']) else None,
        )
