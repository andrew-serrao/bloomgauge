"""Expected pay per hour (expected_pay) as the Manager's engines read it. The Standard rule's guard
(switch_rules.estimate_veto) and Recommended (recommend.py) stand on the same numbers and the same
test: a model has to beat what serves by STICKY after its one-way switch cost over AMORTIZE_HOURS.
`gather` is the one read; each engine keeps its own short cache.

Without expected_pay in the build (it ships with Projections' #126) `available()` is False and the
guard stays out of the way."""

import math
import threading

import excursions
import expected_log

try:
    import expected_pay
    from demand_baselines import read_view
except ImportError:  # a build without Projections' expected pay
    expected_pay = None

AMORTIZE_HOURS = excursions.AMORTIZE_HOURS  # a move's cost is spread over the Standard rule's 2 h
STICKY = 1.25  # recommend.STICKY: a challenger's score over the standing model's before it takes over
THIN_CLASS_LEAD = 1.5  # on top of STICKY for a challenger priced only from Macs like this one ('class')
THIN_FACTOR_HOURS = 3  # ... when its own-pay correction rests on fewer hours (or none)


def available():
    """True in a build that has expected_pay."""
    return expected_pay is not None


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float('inf')


# The app's source tag in words (lib/estimate-source.ts STEPS, tagText), for text with no room for
# the tag: phone notices. Step 1 own pay, 2 Macs like yours' real pay, 3 list price, 4 network.
STEP_TAGS = {1: 'Your pay', 2: 'Macs like yours', 3: 'List price', 4: 'Rough'}
BLEND_SHOWN_BELOW = 0.9  # estimate-source.ts: own pay's share under which the words add the group


def step_of(e):
    """The ladder step (1 best to 4) that priced the estimate `e`, or None."""
    if not isinstance(e, dict):
        return None
    basis = e.get('basis') if isinstance(e.get('basis'), dict) else {}
    tier = e.get('tier')
    if tier == 'own':
        return 1
    if tier == 'class':
        return 2 if basis.get('source') == 'shared' else 3
    return 4 if tier == 'network' else None


def step_words(e):
    """'List price, step 3 of 4' (the tag's words and the step), or '' for no estimate."""
    step = step_of(e)
    if step is None:
        return ''
    tag = STEP_TAGS[step]
    weight = ((e.get('basis') or {}) if isinstance(e.get('basis'), dict) else {}).get('ownWeight')
    if step == 1 and finite(weight) and weight <= BLEND_SHOWN_BELOW:
        tag = 'Your pay + Macs like yours'
    return '%s, step %d of 4' % (tag, step)


LOOK_SECONDS = 60  # a snapshot is reused this long, by every reader
STALE_SECONDS = 3600  # a failed read falls back to the snapshot this long, then raises
_lock = threading.Lock()
_snapshot = {'scope': None, 'at': -math.inf, 'rows': {}}


def reset():
    """Forget the snapshot (tests)."""
    with _lock:
        _snapshot.update(scope=None, at=-math.inf, rows={})


def gather(o, account, device, models, now):
    """{model: estimate or None} from expected_pay for `models` on this Mac, or None without the
    collector's inputs (tests, an old collector, a build without expected_pay). The Manager's own
    evidence (demand_auto, cached a minute) is what expected_pay reads as this Mac's pay.

    One snapshot for every reader (the Standard rule's guard and Recommended): it holds every model
    asked for in the last STALE_SECONDS, is reused for LOOK_SECONDS when it has all of `models`, and
    is read again for the union of both otherwise, so the two never read different numbers. A read
    that fails gives the snapshot while it is under STALE_SECONDS old, else raises."""
    inputs = getattr(o, 'expected_pay_inputs', None)
    if expected_pay is None or not callable(inputs) or not account or not device:
        return None
    scope = (account, device)
    with _lock:
        snap = dict(_snapshot)
    same = snap['scope'] == scope and 0 <= now - snap['at'] < STALE_SECONDS
    if same and now - snap['at'] < LOOK_SECONDS and all(m in snap['rows'] for m in models):
        return {m: snap['rows'][m] for m in models}
    want = sorted(set(models) | (set(snap['rows']) if same else set()))
    try:
        earned, _ = o.demand_auto.evidence(account, device, want, now)
        pricing, network = inputs()
        with read_view(o.store) as view:
            rows = expected_pay.gather(
                view.h.db, account, device, want, earned, now - 120, pricing, network
            )
    except Exception:
        if same and all(m in snap['rows'] for m in models):
            return {m: snap['rows'][m] for m in models}
        raise
    with _lock:
        _snapshot.update(scope=scope, at=now, rows=rows)
    expected_log.record(rows, now)  # each fresh snapshot, once a minute at most; never raises
    return {m: rows.get(m) for m in models}


def move_cost(model, pay, current, current_pay, x):
    """USD a move from `current` to `model` costs: the way there of excursions.switch_cost_parts
    (go, one of the round trip's two base periods, and this leg's failure chance of dark minutes),
    with this Mac's first-job times and memory from the excursion evidence `x` when it has them.
    0 without a serving model or its pay."""
    if not (isinstance(current, str) and current and finite(current_pay)):
        return 0.0
    x = x if isinstance(x, dict) else {}
    total = x.get('memoryGB')
    prior = next(
        (c.get('priorSuccess') for c in x.get('candidates') or () if c.get('model') == model),
        False,
    )
    p = excursions.failure_chance(model, None, total, prior)
    parts = excursions.switch_cost_parts(
        model,
        pay,
        current_pay,
        p,
        total,
        current,
        x.get('deadSeconds') or {},
        0.0,
        x.get('firstJobTailSeconds') or {},
    )
    return parts['go'] + parts['base'] / 2 + parts['fail']


def lead(row):
    """How many times home's pay a challenger has to clear after its switch cost: STICKY, and
    THIN_CLASS_LEAD on top when its estimate is a class-tier one whose correction from this Mac's own
    pay rests on under THIN_FACTOR_HOURS hours (a class estimate's typical miss is about 2x, own pay's
    less once corrected; Oct 27 backtest). Recommended and the Standard guard both ask this."""
    if not isinstance(row, dict) or row.get('tier') != 'class':
        return STICKY
    hours = (row.get('basis') or {}).get('factorHours')
    if finite(hours) and hours >= THIN_FACTOR_HOURS:
        return STICKY
    return STICKY * THIN_CLASS_LEAD


def veto(home, model, expected, x, ahead=True):
    """None when expected pay backs a move from `home` to `model`, else the code: 'no-estimate' (home
    or `model` has none, or `expected` could not be read), 'not-switchable' (either is a network-tier
    estimate: rough, never a reason to switch) or 'not-ahead' (the model's pay less its one-way switch
    cost over AMORTIZE_HOURS is under lead(model's estimate) times home's: Recommended's own test,
    with the bigger lead for a thinly corrected class estimate; only with `ahead`,
    the pricing of a model (switch_rules.pay_signal) does not ask it)."""
    if not isinstance(expected, dict):
        return 'no-estimate'
    h, m = expected.get(home), expected.get(model)
    for e in (h, m):
        if not (isinstance(e, dict) and finite(e.get('usdPerHour'))):
            return 'no-estimate'
    if not (h.get('switchable') and m.get('switchable')):
        return 'not-switchable'
    if not ahead:
        return None
    cost = move_cost(model, m['usdPerHour'], home, h['usdPerHour'], x)
    if m['usdPerHour'] - cost / AMORTIZE_HOURS < lead(m) * max(h['usdPerHour'], 0.0):
        return 'not-ahead'
    return None
