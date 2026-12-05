"""Recommended: the model this Mac should run now, from the one expected pay per hour
(expected_pay.py). Replaces the home model (Andrew, Oct 27: "it should just be recommended model
or whatever the user wants"; plan approved with its defaults the same day; 16:29Z: "recommended
will become 'home model', as in the manager has full control over what model is running").

Shown always: the Manager card's Recommended row, and events.log says when Recommended changes
and, once an hour, whether it agrees with the model the Manager runs. Followed always since the
home model went (steps 3-4, Oct 29; m['recommended'] keeps the target, lead and moves): the
Manager's target is your pick when you made one, else the model follow() keeps: the one
Recommended named for LEAD_SECONDS, at most MOVES_PER_HOUR moves an hour and never straight back
to the model it just left. The move itself goes through every check a voluntary move has (the
confirmation, minimum run, restart budget, feeds, battery and heat: kind 'recommend', never the
home return's fast lane); restores still go to the target at once.

Which models: single models this Mac can load (the Manager's fit rule: an available row),
downloaded (decision 3: one that isn't downloaded is never recommended), not retired by
Darkbloom, and in the plan's models when the plan names any. The serving model counts while it
serves, whatever its row says.

How: each one's expected pay per hour now (expected_source.gather, from expected_pay: usdPerHour,
its low-high range and the tier it rests on, own | class | network). A model that isn't serving
pays its one-way switch cost (expected_source.move_cost, the Standard guard's too) spread over
AMORTIZE_HOURS: the way there of the Standard rule's round trip (this
Mac's command-to-first-paid-job time on it, its ramp, one base-reward period, and a failed load's
chance of dark minutes; excursions.switch_cost_parts). So the serving model wins a tie. A network
estimate is never a reason to switch (expected_pay `switchable`): such a model is recommended
only while it serves. The recommendation stands until another model scores STICKY times as much,
so the row doesn't flip on noise: each estimate holds to x/÷3 for the next hour.
"""

import copy
import logging
import math

import advice
import bloom_events
import expected_source
import live_sense
from model_combinations import members
import explore
import wave_check

try:
    import expected_pay
except ImportError:  # a build without Projections' expected pay
    expected_pay = None

log = logging.getLogger('bloom.recommend')

# One estimate source and one cost rule with the Standard rule's guard (expected_source): a move's
# cost is spread over the Standard rule's 2 h, and a challenger must score STICKY times the
# standing recommendation's before it takes over.
AMORTIZE_HOURS = expected_source.AMORTIZE_HOURS
STICKY = expected_source.STICKY
gather = expected_source.gather  # a module name: tests replace it
move_cost = expected_source.move_cost
RANKED = 5  # models listed in the view, best first
SKIPPED = 3  # models not weighed that pay more than the serving one, listed with why


def need(row):
    """How many times the standing recommendation's score a challenger must clear: the Standard
    guard's and the veto's own lead (expected_source.lead, #143: more for a thinly corrected class
    estimate), else STICKY."""
    lead = getattr(expected_source, 'lead', None)
    return lead(row) if callable(lead) else STICKY


HOUR_SECONDS = 3600
# Following (the plan's step 2): Recommended names another model this long before the Manager
# moves to it; the move's own 5-minute confirmation and 30-minute minimum run come after.
LEAD_SECONDS = 15 * 60
MOVES_PER_HOUR = 2
BACK_SECONDS = 30 * 60  # never back to the model it just left within this
SOURCE = 'recommended'  # the Manager's home while it follows Recommended (ManagerControl.home)
KIND = 'recommend'  # the decision kind of a move to it: every voluntary check, no fast lane


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def solo(model):
    return isinstance(model, str) and bool(model) and len(members(model)) == 1


def pair(row):
    """An exact pair row the Manager admitted for Recommended (ManagerControl.pair_rows): its own
    proven pay, both members nameable alone, and room in memory now."""
    return (
        isinstance(row, dict)
        and row.get('pair') is True
        and isinstance(row.get('id'), str)
        and len(members(row['id'])) == 2
    )


def loadable(rows, selected):
    """`rows` (the Manager's rows after its fit rule, and its admitted pair rows) that are
    available, not retired and single or an admitted pair, in `selected` when it names any (a
    pair: both its models): {model: downloaded}."""
    pool = set(selected or ())
    return {
        r['id']: bool(r.get('downloaded'))
        for r in rows or ()
        if isinstance(r, dict)
        and (solo(r.get('id')) or pair(r))
        and r.get('available')
        and not r.get('retired')
        and (not pool or set(members(r['id'])) <= pool)
    }


def eligible(rows, current, selected):
    """The models Recommended may name: `rows` (the Manager's rows after its fit rule) that are
    available, downloaded, not retired and single, in `selected` when it names any, plus the
    serving model."""
    out = {m for m, downloaded in loadable(rows, selected).items() if downloaded}
    if isinstance(current, str) and current:
        out.add(current)
    return out


def brief(model, e, serving=False):
    """One model's estimate as the view lists it."""
    return {
        'model': model,
        'usdPerHour': e['usdPerHour'],
        'low': e.get('low'),
        'high': e.get('high'),
        'tier': e.get('tier'),
        'label': e.get('label'),
        **source_of(e),
        'switchable': e.get('switchable') is not False,
        'serving': serving,
    }


def source_of(e):
    """Which ladder step priced `e` beyond its tier, for the app's source tag
    (lib/estimate-source.ts): `paid` for Macs like yours' real pay (basis source 'shared'),
    `ownWeight` for own pay blended with it (#171), `macs` for how many Macs the real pay is from."""
    basis = e.get('basis') if isinstance(e.get('basis'), dict) else {}
    out = {'paid': e.get('tier') == 'class' and basis.get('source') == 'shared'}
    if e.get('tier') == 'own' and finite(basis.get('ownWeight')):
        out['ownWeight'] = basis['ownWeight']
    if out['paid'] and finite(basis.get('macs')):
        out['macs'] = basis['macs']  # how many Macs stand behind it: 1 or 2 since Oct 30
    return out


def quiet_hour(e):
    """The quiet-hour signal behind a move (Andrew, Oct 30: a quiet last hour should signal a
    switch): True when the serving model's own figure is its last hour and that hour paid $0
    (expected_pay.last_hour, 30+ warm minutes), False when that hour paid, None without one."""
    basis = e.get('basis') if isinstance(e, dict) and isinstance(e.get('basis'), dict) else {}
    last = basis.get('lastHour')
    if e is None or e.get('tier') != 'own' or not finite(last):
        return None
    return last <= 0


def pick(estimates, rows, current, home, selected, previous, x, now):
    """Pure: the recommendation now, or None when no model it may name has an estimate.
    `previous` is the standing recommendation ({'model', 'since'}) or None; `home` the Manager's
    home model (a name), for the comparison only."""
    estimates = estimates if isinstance(estimates, dict) else {}
    usable = {
        m: e
        for m, e in estimates.items()
        if m in eligible(rows, current, selected)
        and isinstance(e, dict)
        and finite(e.get('usdPerHour'))
        and (m == current or e.get('switchable') is not False)
        # A pair has no catalog price, so only this Mac's own pay for that exact pair prices it;
        # never a class or network figure, and never its members' figures added.
        and (solo(m) or e.get('tier') == 'own')
    }
    if not usable or (isinstance(current, str) and current and current not in usable):
        # Without an estimate for what serves there is nothing to hold a challenger's lead
        # against, so nothing is recommended (and Following moves nothing). That includes a pair
        # serving with no estimate of its own (one it has is its own pay: a pair has no price).
        return None
    serving = usable.get(current)
    serving_pay = serving['usdPerHour'] if serving else None
    costs = {
        m: 0.0 if m == current else move_cost(m, e['usdPerHour'], current, serving_pay, x)
        for m, e in usable.items()
    }
    score = {m: usable[m]['usdPerHour'] - costs[m] / AMORTIZE_HOURS for m in usable}
    order = sorted(usable, key=lambda m: (-score[m], m != current, m))
    best = order[0]
    old = (previous or {}).get('model')
    if old in usable and old != best:
        if score[best] < need(usable[best]) * max(score[old], 0.0) + 1e-12:
            best = old
    # The same lead against what serves, so a first look (no standing pick, e.g. right after an
    # install) or a standing pick that dropped out never names a move Standard would refuse.
    if best != current and current in usable:
        if score[best] < need(usable[best]) * max(score[current], 0.0) + 1e-12:
            best = current
    since = (previous or {}).get('since') if old == best else now
    e = usable[best]
    gain = cost = payback = None
    if best != current and serving_pay is not None:
        lead = e['usdPerHour'] - serving_pay
        gain = round(100 * lead / serving_pay) if serving_pay > 0 else None
        cost = costs[best]
        payback = cost / lead * 60 if lead > 0 else None
    home_e = estimates.get(home) if isinstance(home, str) else None
    return {
        **brief(best, e, best == current),
        'asOf': e.get('asOf'),
        'since': since if finite(since) else now,
        'at': now,
        'agrees': best == home,
        'home': (
            brief(home, home_e, home == current)
            if isinstance(home_e, dict) and finite(home_e.get('usdPerHour'))
            else ({'model': home} if isinstance(home, str) and home else None)
        ),
        'currentModel': current if isinstance(current, str) and current else None,
        'gainPercent': gain,
        'costUsd': round(cost, 6) if finite(cost) else None,
        'paybackMinutes': round(payback, 1) if finite(payback) else None,
        'ranked': [
            {**brief(m, usable[m], m == current), 'costUsd': round(costs[m], 6)}
            for m in order[:RANKED]
        ],
        'skipped': skipped(estimates, rows, current, selected, serving_pay),
    }


def skipped(estimates, rows, current, selected, serving_pay):
    """The models this Mac can load that pay more than the serving one by their estimate but are
    not weighed, best first, with why (Andrew, Oct 30: Qwen 3.5 35B A3B showed 15¢/h Rough on the
    graph and wasn't in the list): 'rough' (a network estimate, never a reason to switch),
    'wave' (in a pay wave), 'held' (held back after a failed load), 'download' (not downloaded)."""
    out = []
    for m, downloaded in loadable(rows, selected).items():
        e = estimates.get(m)
        if m == current or not isinstance(e, dict) or not finite(e.get('usdPerHour')):
            continue
        if serving_pay is not None and e['usdPerHour'] <= serving_pay:
            continue
        if not downloaded:
            why = 'download'
        elif e.get('switchable') is not False:
            continue
        elif e.get('skip') in ('wave', 'held'):
            why = e['skip']
        elif e.get('tier') == 'network':
            why = 'rough'
        else:
            continue
        out.append({**brief(m, e), 'why': why})
    out.sort(key=lambda s: (-s['usdPerHour'], s['model']))
    return out[:SKIPPED]


def following(m):
    """The Manager runs Recommended (`m`: the Manager's saved state): always, since the home
    model went (steps 3-4, Oct 29); your pick still holds the Mac (manager.held_home)."""
    return True


def target_of(saved):
    """The model the Manager runs while it follows Recommended (`saved`: m['recommended']), or
    None."""
    t = saved.get('target') if isinstance(saved, dict) else None
    model = t.get('model') if isinstance(t, dict) else None
    return model if isinstance(model, str) and model else None


def follow(saved, found, current, usable, now, held=False, frozen=False):
    """Pure: (the following state after this look, whether the target moved). `saved` is
    m['recommended']: {'on', 'at', 'target': {'model', 'since'}, 'lead': {'model', 'since'},
    'moves': [{'from', 'to', 'at'}]}; `found` pick()'s result or None; `usable` the models a move
    may go to now (eligible and not blocked). The target starts as what serves (turning it on moves
    nothing) and moves to Recommended once it has named the same other model for LEAD_SECONDS, at
    most MOVES_PER_HOUR times an hour and never back to the model it just left within
    BACK_SECONDS. `held`: your pick holds the Mac, so there is no target (released, it starts
    again from what serves). `frozen`: a trip, trial or repair is under way: the target stays (or
    stays unset) and no lead runs. A target that may no longer be moved to gives way to what
    serves."""
    s = copy.deepcopy(saved) if isinstance(saved, dict) else {}
    s['moves'] = [
        x
        for x in s.get('moves') or ()
        if isinstance(x, dict) and finite(x.get('at')) and 0 <= now - x['at'] < HOUR_SECONDS
    ]
    name = target_of(s)
    if held:
        s.pop('target', None)
        s.pop('lead', None)
        return s, False
    if frozen:  # without a target yet, the trip ends as it began (today's home)
        s.pop('lead', None)
        return s, False
    if not name or (name != current and name not in usable):
        best = (found or {}).get('model')
        name = current or (best if best in usable else None)
        s.pop('lead', None)
        if not name:
            s.pop('target', None)
            return s, False
        s['target'] = {'model': name, 'since': now}
    best = (found or {}).get('model')
    if not best or best == name or best not in usable:
        s.pop('lead', None)
        return s, False
    lead = s.get('lead') if isinstance(s.get('lead'), dict) else {}
    if lead.get('model') != best or not finite(lead.get('since')) or lead['since'] > now:
        lead = {'model': best, 'since': now}
    s['lead'] = lead
    if now - lead['since'] < LEAD_SECONDS or wait_reason(s, best, now):
        return s, False
    s['moves'] = s['moves'] + [{'from': name, 'to': best, 'at': now}]
    s['target'] = {'model': best, 'since': now}
    s.pop('lead')
    return s, True


def wait_reason(s, model, now):
    """Why a move to `model` that Recommended has led for long enough waits: 'limit' (already
    MOVES_PER_HOUR moves this hour) or 'back' (the model it just left, under BACK_SECONDS ago),
    else None."""
    moves = [x for x in s.get('moves') or () if 0 <= now - x['at'] < HOUR_SECONDS]
    if len(moves) >= MOVES_PER_HOUR:
        return 'limit'
    last = moves[-1] if moves else None
    if last and last.get('from') == model and now - last['at'] < BACK_SECONDS:
        return 'back'
    return None


def estimate_for(found, model):
    """`model`'s estimate in pick()'s result (the pick, home beside it, or a ranked row), else
    None."""
    if not isinstance(found, dict) or not model:
        return None
    for e in (found, found.get('home'), *(found.get('ranked') or ())):
        if isinstance(e, dict) and e.get('model') == model and finite(e.get('usdPerHour')):
            return e
    return None


def home_of(saved, found=None):
    """The Manager's home while it follows Recommended: the target, with its estimate when
    `found` has one; None without a target."""
    name = target_of(saved)
    if not name:
        return None
    out = {'model': name, 'source': SOURCE, 'at': saved['target'].get('since')}
    e = estimate_for(found, name)
    if e:
        out.update(usdPerHour=e['usdPerHour'], low=e.get('low'), high=e.get('high'))
        out.update(label=e.get('label'), tier=e.get('tier'), **source_of(e))
    return out


def follow_view(s, now):
    """What the Manager card shows of following: {'on', 'target', 'since', 'lead': {'model',
    'since', 'until', 'waiting'} or None, 'moves'} (moves this hour)."""
    lead = s.get('lead') if isinstance(s.get('lead'), dict) else None
    t = s.get('target') if isinstance(s.get('target'), dict) else {}
    return {
        'on': True,  # always, since the home model went
        'target': target_of(s),
        'since': t.get('since'),
        'lead': {
            'model': lead.get('model'),
            'since': lead.get('since'),
            'until': lead['since'] + LEAD_SECONDS,
            'waiting': wait_reason(s, lead.get('model'), now),
        }
        if lead and finite(lead.get('since'))
        else None,
        'moves': len([x for x in s.get('moves') or () if 0 <= now - x['at'] < HOUR_SECONDS]),
    }


class Recommender:
    """The standing recommendation (in memory: a restart starts afresh) and its events."""

    def __init__(self):
        self.previous = None  # {'model', 'since'}
        self.last = None
        self.book = None  # advice.Book, read from the Manager's saved state on the first look
        self.sense = live_sense.Sensor()  # shadow only: what re-ranking on live load would pick

    def look(
        self,
        o,
        account,
        device,
        rows,
        current,
        home,
        selected,
        x,
        now,
        waves=None,
        held=False,
        blocked=None,
        unpaid=(),
    ):
        """The recommendation for the Manager's view (pick), logged; None when there is none.
        `waves` (network_view.waves for this Mac's class): a model in a near-zero pay wave is not
        one to move to, so the next best is named instead (Oct 29: Qwen 3.5 9B was named while
        the Manager held off it for its wave, and the Mac sat on a model paying ~0.3¢/h).
        `blocked` (the Manager's held-back models after a failed load, {model: until}): the same,
        since the Manager never moves to one (Oct 30: Recommended named a held-back Qwen 3.6 35B
        A3B, so nothing moved while Nemotron paid 1.2¢/h against Gemma's 0.2¢/h).
        `unpaid` (unpaid_builds: builds Darkbloom paid nothing for network-wide in 7 days): never
        named or tried; while one serves nothing is named (pick: no estimate for what serves) and
        the Manager runs the downloaded model that fits instead (manager.choose_home)."""
        models = sorted({r['id'] for r in rows or () if isinstance(r, dict)} | ({current} - {None}))
        # expected_source's one snapshot, read at most once a minute by every engine.
        estimates = gather(o, account, device, models, now)
        if estimates is None:
            return None
        unpaid = set(unpaid or ())
        estimates = {k: e for k, e in estimates.items() if k not in unpaid}
        raw = estimates
        estimates = in_waves(estimates, waves, current)
        estimates = held_back(estimates, blocked, current, now)
        result = pick(estimates, rows, current, home, selected, self.previous, x, now)
        self.sense.observe(o, estimates, rows, current, home, selected, x, result, now)  # logs only
        if result is None:
            return None
        result['quiet'] = quiet_hour(estimates.get(current))  # manager.decide quiet (logs only)
        # Capped exploration's choices (explore.py): models with no real pay behind them, never
        # one in a pay wave or blocked.
        m = (getattr(o, 'state', None) or {}).get('manager') or {}
        skip = {k for k, v in (m.get('blocked') or {}).items() if finite(v) and v > now}
        skip |= {k for k in raw if wave_check.on(waves, k)}
        skip |= unpaid
        result['unproven'] = explore.candidates(
            raw, eligible(rows, current, selected), current, skip
        )[:RANKED]
        self.previous = {'model': result['model'], 'since': result['since']}
        try:  # the advisor's words for this call, and the grades of earlier ones (advice.py)
            self.advise(o, account, device, result, held, now, blocked)
        except Exception:
            log.exception('Advice failed; the Manager card goes without it')
        self.last = result
        note(result)
        return result

    def advise(self, o, account, device, result, held, now, blocked=None):
        """result['advice'] (advice.verdict) and result['calls'] (the last two days' calls with
        their grades); the call kept and earlier ones graded in self.book, which remember() saves."""
        if self.book is None:
            saved = ((getattr(o, 'state', None) or {}).get('manager') or {}).get('advice')
            self.book = advice.Book(saved if isinstance(saved, list) else None)
        book = self.book
        pending = book.pending()
        if pending:
            try:  # a grading failure leaves the calls pending; today's call still shows
                book.grade(own_hours(o, account, device, book, now), shared_hours(), now)
            except Exception:
                log.exception('Grading calls failed; trying again next look')
            for c in pending:
                if 'grade' in c:
                    note_grade(c)
        result['advice'] = advice.verdict(result, held, book.track(), held_until(blocked, now))
        note_call(result['advice'], book.record(result['advice'], now))
        result['calls'] = book.view(now)


HUNDREDTHS = 10000  # USD to hundredths of a cent (the event log's pay unit)


def note_call(v, call):
    """advice.call for a call just kept (`call` is None when the standing one goes on)."""
    if not call:
        return
    est = call.get('est') or (None, None)
    bloom_events.emit(
        'advice.call',
        kind=call['kind'],
        model=call['model'],
        other=call['other'],
        mine=est[0] * HUNDREDTHS if est[0] is not None else None,
        theirs=est[1] * HUNDREDTHS if est[1] is not None else None,
        chance=call['chance'] * 100,
        source=(v.get('model') or {}).get('tier'),
        held=bool(call.get('held')),
    )


def note_grade(c):
    """advice.grade for a call just graded: net as a size, its sign in result."""
    g = c['grade']
    fields = {'kind': c['kind'], 'model': c['model'], 'other': c['other'],
              'chance': c['chance'] * 100}  # fmt: skip
    if 'none' in g:
        fields['result'] = 'none'
    else:
        fields.update(
            result='right' if g['right'] else 'wrong',
            mine=g['pay'][0] * HUNDREDTHS,
            theirs=g['pay'][1] * HUNDREDTHS,
            net=abs(g['netUsd']) * HUNDREDTHS,
        )
    bloom_events.emit('advice.grade', **fields)


def own_hours(o, account, device, book, now):
    """{model: {hour: [paid USD, warm hours]}} of this Mac since the oldest pending call's
    FACTOR_SPAN, from the Manager's own evidence (demand_auto, cached a minute)."""
    calls = book.pending()
    models = sorted({c['model'] for c in calls} | {c['other'] for c in calls})
    start = min(c['at'] for c in calls) - advice.FACTOR_SPAN
    earned, _ = o.demand_auto.evidence(account, device, models, now)
    return {
        m: expected_pay.hourly((e or {}).get('minutes') or [], start, now)
        for m, e in (earned or {}).items()
    }


def shared_hours():
    """Macs like yours' pay hours by model (expected_pay.use_shared's lookup), or None."""
    return getattr(expected_pay, 'SHARED', None) if expected_pay else None


def in_waves(estimates, waves, current):
    """`estimates` with every model in a pay wave (wave_check.on) but the serving one marked
    not switchable, so pick() never names a move to it."""
    if not isinstance(estimates, dict):
        return estimates
    return {
        m: {**e, 'switchable': False, 'skip': 'wave'}
        if m != current and isinstance(e, dict) and wave_check.on(waves, m)
        else e
        for m, e in estimates.items()
    }


def held_until(blocked, now):
    """The models in `blocked` ({model: until}) still held back at `now`."""
    if not isinstance(blocked, dict):
        return set()
    return {m for m, until in blocked.items() if finite(until) and until > now}


def held_back(estimates, blocked, current, now):
    """`estimates` with every model the Manager holds back after a failed load (`blocked`) but
    the serving one marked not switchable, as in_waves does, so pick() names the next best."""
    held = held_until(blocked, now) - {current}
    if not isinstance(estimates, dict) or not held:
        return estimates
    return {
        m: {**e, 'switchable': False, 'skip': 'held'} if m in held and isinstance(e, dict) else e
        for m, e in estimates.items()
    }


def note(result):
    """events.log: recommend.change when the recommendation (or whether it agrees with home)
    changes, recommend.hour once an hour. Percents and minutes only, never an amount."""
    home = (result.get('home') or {}).get('model')
    bloom_events.emit_changed(
        'recommend',
        'recommend.change',
        model=result['model'],
        tier=result.get('tier'),
        home=home,
        agree=result.get('agrees'),
    )
    bloom_events.emit_throttled(
        'recommend.hour',
        HOUR_SECONDS,
        'recommend.hour',
        model=result['model'],
        serving=result.get('currentModel'),
        home=home,
        agree=result.get('agrees'),
        gain=result.get('gainPercent'),
        payback=result.get('paybackMinutes'),
    )
