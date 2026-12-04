"""The advisor (Andrew, Oct 30: "Build as shown"): the Manager's call in one sentence, how likely it
is to pay off, and the next day, whether it did. Mock: https://claude.ai/artifact/PWVVQGUsQAfX6ossUV68tN

No rule of its own. `verdict` words recommend.pick's result: Switch when Recommended names another
model (it already cleared the switch cost and the STICKY lead), else Stay, with the closest other
model and what moving to it would cost. Your pick holds the Mac: the same verdict, offered as advice
only (the view says "Recommended would run ...").

How likely: the chance the call pays off over AMORTIZE_HOURS. From this Mac's own graded calls of
the same kind (bucket) once TRACK_MIN of them are graded, else from the two estimates' bands: each
band holds the next hour 8 times in 10 (expected_pay), so each model's next-hour pay is read as
log-normal through its 10% and 90% points, the two moving together by RHO (one network's demand),
and the chance is the share of that spread where the call comes out ahead after the cost. Labels:
Likely from LIKELY, Leaning from LEANING, else Toss-up.

Grading (Book): each call is kept with the estimates it saw. Once its window has ended and the
shared file has had time to fill in, each side's real pay over the window is this Mac's own pay
on that model where it ran (OWN_MIN_WARM of an hour), else what Macs like yours were paid on it
that hour times this Mac's ratio to them. A Switch is right when the new model paid more over the
window than the old one by more than the switch cost; a Stay when it didn't. net is what the call
made or saved against the other choice, in USD. A side with no figure for an hour of the window
leaves the call ungraded ('none'), never guessed; after GIVE_UP it stays that way.

Calls stay on this Mac (the Manager's saved state, KEEP long). Nothing here is shared."""

import math
from statistics import NormalDist

import expected_source

HOUR = 3600
AMORTIZE_HOURS = expected_source.AMORTIZE_HOURS
WINDOW = AMORTIZE_HOURS * HOUR  # a call is judged over the hours its switch cost is spread over
LIKELY = 0.7
LEANING = 0.6
TRACK_MIN = 20  # graded calls in a bucket before its record replaces the bands
RHO = 0.5  # how much two models' next-hour misses move together (one network); assumed, not fitted
Z80 = NormalDist().inv_cdf(0.9)  # a band's 10% and 90% points sit this many sigmas out
GRID = 41  # points per axis of the chance's grid
ROUGH_MAX = 0.59  # the most a band chance says when either side is a Rough (network) estimate
ONE_MAC_MAX = 0.69  # the most when either side stands on one other Mac's pay: Leaning, never Likely
FALLBACK_SPREAD = 4.0  # x/÷ for an estimate without a band (expected_pay.SPREAD['class'])
FLOOR_USD = 1e-5  # expected_pay.FLOOR_USD: a zero estimate still has a log
OWN_MIN_WARM = 0.5  # warm hours of an hour on a model before this Mac's own pay counts for it
SETTLE = 2 * HOUR  # the shared file's hours arrive late; grade only this long after the window
GIVE_UP = 26 * HOUR  # a call still without figures this long after its window stays ungraded
KEEP = 14 * 86400
FACTOR_SPAN = 24 * HOUR  # this Mac's ratio to Macs like yours: its hours this long before a call
MAX_CALLS = 400

_grid = None


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != math.inf


def step(e):
    """The ladder step of one of pick()'s rows: 1 own, 2 Macs like yours (paid), 3 list price,
    4 network; None without a tier."""
    tier = (e or {}).get('tier')
    if tier == 'own':
        return 1
    if tier == 'class':
        return 2 if e.get('paid') else 3
    return 4 if tier == 'network' else None


def log_spread(e):
    """(median log pay, sigma) of a row's next hour. The estimate is the median; the band's 10% and
    90% points give only the spread. A lopsided band (a long tail up) must not move the median, or
    a model with a wide band looks far ahead of one with a higher estimate."""
    usd = max(e['usdPerHour'], FLOOR_USD)
    low, high = e.get('low'), e.get('high')
    if finite(low) and finite(high) and 0 < low <= high and high > 0:
        lo, hi = math.log(max(low, FLOOR_USD * 1e-3)), math.log(high)
    else:
        lo, hi = math.log(usd / FALLBACK_SPREAD), math.log(usd * FALLBACK_SPREAD)
    return math.log(usd), max((hi - lo) / (2 * Z80), 1e-6)


def grid():
    global _grid
    if _grid is None:
        n = NormalDist()
        _grid = [n.inv_cdf((i + 0.5) / GRID) for i in range(GRID)]
    return _grid


def chance_ahead(b, a, cost_per_hour, rho=RHO):
    """Chance `b` pays more than `a` plus cost_per_hour over the next hour (rows of pick())."""
    mb, sb = log_spread(b)
    ma, sa = log_spread(a)
    tail = math.sqrt(max(0.0, 1 - rho * rho))
    z = grid()
    ahead = 0
    for z1 in z:
        pb = math.exp(mb + sb * z1)
        for z2 in z:
            if pb - math.exp(ma + sa * (rho * z1 + tail * z2)) > cost_per_hour:
                ahead += 1
    return ahead / (GRID * GRID)


def label(chance):
    if not finite(chance):
        return None
    return 'likely' if chance >= LIKELY else 'leaning' if chance >= LEANING else 'tossup'


def lead_band(gain, base):
    """'small' | 'mid' | 'big': the lead after cost against what serves (a bucket's third part)."""
    r = gain / base if base and base > 0 else math.inf
    return 'small' if r < 0.25 else 'mid' if r < 0.6 else 'big'


def bucket(kind, pick, other, gain):
    return '%s|%s|%s|%s' % (kind, step(pick), step(other), lead_band(gain, other['usdPerHour']))


def verdict(found, held=False, track=None, blocked=()):
    """The call in pick()'s result `found`, or None without one: {'kind': 'switch' | 'stay',
    'model' (the call's model), 'other' (the model it is weighed against, or None when nothing else
    may run), each as pick()'s row, 'gainUsdPerHour' (the call's lead after the cost spread over
    AMORTIZE_HOURS; for Stay how far the closest one falls short), 'costUsd', 'chance', 'label',
    'basis' ('track' | 'bands'), 'n' (graded calls behind a track chance), 'bucket', 'held'}.
    `blocked`: models the Manager holds back after a failed load. It will not move to one, so the
    call is never to switch to one nor weighed against one (Oct 30 test build: a Stay named Qwen
    3.6 35B A3B as closest while it was held back)."""
    if not isinstance(found, dict) or not finite(found.get('usdPerHour')):
        return None
    ranked = [r for r in found.get('ranked') or () if isinstance(r, dict)]
    current = found.get('currentModel')
    serving = next((r for r in ranked if r.get('serving')), None)
    out = {'held': bool(held), 'n': 0, 'basis': 'bands'}
    blocked = set(blocked or ())
    if found['model'] != current and serving and found['model'] not in blocked:
        pick, other = found, serving
        cost = found.get('costUsd') or 0.0
        gain = pick['usdPerHour'] - other['usdPerHour'] - cost / AMORTIZE_HOURS
        chance = chance_ahead(pick, other, cost / AMORTIZE_HOURS)
        kind = 'switch'
    else:
        pick = serving or found
        other = next(
            (
                r
                for r in ranked
                if not r.get('serving') and r.get('switchable') and r.get('model') not in blocked
            ),
            None,
        )
        kind = 'stay'
        if other is None:
            return {**out, 'kind': kind, 'model': brief(pick), 'other': None, 'gainUsdPerHour': None,
                    'costUsd': None, 'chance': None, 'label': None, 'bucket': None}  # fmt: skip
        cost = other.get('costUsd') or 0.0
        gain = pick['usdPerHour'] - (other['usdPerHour'] - cost / AMORTIZE_HOURS)
        chance = 1 - chance_ahead(other, pick, cost / AMORTIZE_HOURS)
    key = bucket(kind, pick, other, gain)
    k, n = (track or {}).get(key) or (0, 0)
    if n >= TRACK_MIN:
        chance = (k + 1) / (n + 2)
        out.update(basis='track', n=n)
    else:
        out['n'] = n
        if 'network' in (pick.get('tier'), other.get('tier')):
            # A Rough estimate's band held its next hour only 25% of the time (band-tighten,
            # Oct 29: 11 Macs, n=51), so the bands can't say more than Toss-up (Oct 30: a model
            # with no paid job in an hour read Likely 9 in 10 on its Rough 16c/h).
            chance = min(max(chance, 1 - ROUGH_MAX), ROUGH_MAX)
        elif any(one_mac(r) for r in (pick, other)):
            # One other Mac's pay is one Mac's luck, not a track (QA b6324f57 #3, Oct 30: GPT-OSS
            # 20B read Likely 10 in 10 on "1 Mac like yours" while this Mac had earned 1.8c/h
            # there). At most Leaning either way.
            chance = min(max(chance, 1 - ONE_MAC_MAX), ONE_MAC_MAX)
    return {
        **out,
        'kind': kind,
        'model': brief(pick),
        'other': brief(other),
        'gainUsdPerHour': round(gain, 6),
        'costUsd': round(cost, 6),
        'chance': round(chance, 3),
        'label': label(chance),
        'bucket': key,
    }


def one_mac(e):
    """True when estimate row `e` stands on real pay from a single Mac like yours."""
    return bool(e.get('paid')) and finite(e.get('macs')) and e['macs'] < 2


def brief(e):
    keep = ('model', 'usdPerHour', 'low', 'high', 'tier', 'label', 'paid', 'ownWeight', 'serving')
    return {k: e[k] for k in keep if k in e}


# Grading


def hour_rates(own, peers, factor, model, start, end):
    """Weighted pay per hour of `model` over [start, end): per clock hour, this Mac's own (`own`:
    {model: {hour: [usd, warm hours]}}) where it ran OWN_MIN_WARM, else Macs like yours (`peers`:
    model -> {hour: (usd per loaded hour, Macs, loaded hours)}) x `factor`. None when an hour has
    neither."""
    total = weight = 0.0
    h = int(start // HOUR) * HOUR
    mine = (own or {}).get(model) or {}
    theirs = (peers(model) if callable(peers) else None) or {}
    while h < end:
        w = (min(end, h + HOUR) - max(start, h)) / HOUR
        if w > 0:
            row = mine.get(h)
            if row and finite(row[1]) and row[1] >= OWN_MIN_WARM:
                rate = row[0] / row[1]
            else:
                p = theirs.get(h)
                if not p or not finite(p[0]) or not finite(factor):
                    return None
                rate = p[0] * factor
            total += rate * w
            weight += w
        h += HOUR
    return total / weight if weight > 0 else None


def mac_factor(own, peers, until):
    """This Mac's pay over Macs like yours' on the same model and hour, over FACTOR_SPAN before
    `until` (geometric mean, clipped to x/÷10); 1.0 without a shared hour."""
    logs = []
    for model, hours in (own or {}).items():
        theirs = (peers(model) if callable(peers) else None) or {}
        for h, row in hours.items():
            p = theirs.get(h)
            if not (until - FACTOR_SPAN <= h < until) or not p or not finite(p[0]) or p[0] <= 0:
                continue
            if finite(row[1]) and row[1] >= OWN_MIN_WARM and row[0] > 0:
                logs.append(max(-math.log(10), min(math.log(10), math.log(row[0] / row[1] / p[0]))))
    return math.exp(sum(logs) / len(logs)) if logs else 1.0


class Book:
    """This Mac's calls and their grades: a list of dicts kept in the Manager's saved state."""

    def __init__(self, calls=None):
        self.calls = [c for c in calls or () if isinstance(c, dict) and finite(c.get('at'))]
        self.dirty = False

    def record(self, v, now):
        """Keep the verdict `v` as a call when it differs from the last one (kind, model, other) or
        the last one's window has passed: a standing Stay is one call per window."""
        if not v or not v.get('other') or not finite(v.get('chance')):
            return None
        last = self.calls[-1] if self.calls else None
        same = last and (last['kind'], last['model'], last['other']) == (
            v['kind'], v['model']['model'], v['other']['model']
        )
        if same and now - last['at'] < WINDOW:
            return None
        call = {
            'at': now,
            'kind': v['kind'],
            'model': v['model']['model'],
            'other': v['other']['model'],
            'est': [v['model']['usdPerHour'], v['other']['usdPerHour']],
            'costUsd': v['costUsd'],
            'chance': v['chance'],
            'basis': v['basis'],
            'bucket': v['bucket'],
            'held': v['held'],
        }
        self.calls = [c for c in self.calls if now - c['at'] < KEEP][-(MAX_CALLS - 1):] + [call]
        self.dirty = True
        return call

    def pending(self):
        return [c for c in self.calls if 'grade' not in c]

    def grade(self, own, peers, now):
        """Grade every call whose window ended SETTLE ago (see the module doc). `own`: {model:
        {hour: [usd, warm hours]}} this Mac's pay; `peers`: model -> shared pay hours."""
        for c in self.pending():
            end = c['at'] + WINDOW
            if now < end + SETTLE:
                continue
            factor = mac_factor(own, peers, c['at'])
            mine = hour_rates(own, peers, factor, c['model'], c['at'], end)
            theirs = hour_rates(own, peers, factor, c['other'], c['at'], end)
            if mine is None or theirs is None:
                if now >= end + GIVE_UP:
                    # The model with no figure; the app says "No Macs like yours ran X then".
                    c['grade'] = {'none': c['other'] if theirs is None else c['model']}
                    self.dirty = True
                continue
            cost = c.get('costUsd') or 0.0
            # Switch: what the new model made over the old, less the move. Stay: what staying made
            # over the other, plus the move it didn't pay for.
            net = (mine - theirs) * AMORTIZE_HOURS + (cost if c['kind'] == 'stay' else -cost)
            c['grade'] = {
                'right': net > 0,
                'netUsd': round(net, 6),
                'pay': [round(mine, 6), round(theirs, 6)],
                'factor': round(factor, 3),
            }
            self.dirty = True

    def track(self):
        """{bucket: (right, graded)} over the kept calls."""
        out = {}
        for c in self.calls:
            g = c.get('grade')
            if not g or 'right' not in g or not c.get('bucket'):
                continue
            k, n = out.get(c['bucket'], (0, 0))
            out[c['bucket']] = (k + bool(g['right']), n + 1)
        return out

    def view(self, now, span=2 * 86400):
        """The calls of the last `span` (newest first) for the app, which groups them by day."""
        return [dict(c) for c in reversed(self.calls) if now - c['at'] < span]
