"""Move grades, log only (Andrew, Oct 31: "yes" to #2 of the Manager improvement list: "grade every
real move on whether it paid back its switching cost"). The advisor grades what Recommended said;
nothing graded what the Manager did. This keeps every real automatic move and, once its window
(AMORTIZE_HOURS, 2 h) has ended and late pay has had SETTLE to arrive, grades what the move made
against staying. It changes no decision and adds no readout: the grade goes to the Manager's saved
state and one move.grade event (detail only in the Activity log), so the Nov 7 forward test and
any later rule have a scoreboard of real moves to beat.

A real move is a successful automatic switch to another model (optimizer pending kind 'demand'):
Recommended's move (recommend), the Manager's capped trial of an unproven model (explore), a switch
rule's trip (rule), any other trip (trip), and the way back from one (back). Your picks, your
trials, restores after a failed load and stall restarts are not the Manager's choice and are not
kept.

Moved (actual, paid data): every USD this Mac was paid in the window on the model it moved to and
on the one it left (a trial that went back), from its own paid minutes, over the whole 2 h. Dark
minutes pay nothing, so the switch's real cost is already inside it and nothing estimated is
taken off. Stayed: what the model it left would have paid over the same 2 h, from Macs like
yours' paid hours on it (advice.hour_rates on shared pay only) times this Mac's ratio to them
(advice.mac_factor, the day before the move): source 'shared'. Without a shared figure for every
hour, this Mac's own paid rate on that model over the 2 h before the move (STAY_MIN_WARM warm
hours of it): source 'own-before'. Neither: no grade yet, and after GIVE_UP {'none': other},
never guessed. right is net > 0: the move paid back its switching cost against staying.

The record: {'at', 'kind', 'model' (moved to), 'other' (left), 'est' [model, other] expected USD an
hour at the move, 'tiers' [model, other], 'costUsd' (the one-way cost Recommended priced,
expected_source.move_cost), 'gainPercent' (Recommended's), 'bucket' (kind)}, then 'grade'
{'right', 'netUsd', 'pay' [moved, stayed] USD an hour, 'source', 'factor'} or {'none': model}.

note_move and grade hooks must not change behavior: callers wrap them, and nothing here raises on
bad input."""

import advice
import bloom_events
import expected_pay
import expected_source

KINDS = ('recommend', 'explore', 'rule', 'trip', 'back')
TRIAL_KIND = 'manual-trial'  # manager.TRIAL_KIND: Your trial, not the Manager's choice
HOUR = advice.HOUR
WINDOW = advice.WINDOW
STAY_MIN_WARM = 0.5  # warm hours on the model left, in the 2 h before, for its own rate
EVERY_SECONDS = 300  # how often the Manager looks for moves to grade
HUNDREDTHS = 10000  # USD to hundredths of a cent (the event log's pay unit)
finite = advice.finite


def kind_of(demand_kind, proposal):
    """KINDS entry for a finished automatic switch: `demand_kind` the optimizer's pending
    demandKind, `proposal` the decision's proposal (its 'kind' names the trip's lane). None for a
    switch that is not the Manager's own choice."""
    if demand_kind == 'recommend':
        return 'recommend'
    if demand_kind == 'home':
        return 'back'
    if demand_kind != 'excursion':
        return None
    lane = (proposal or {}).get('kind')
    if lane == TRIAL_KIND:
        return None
    return lane if lane in ('explore', 'rule') else 'trip'


def row_of(last, model):
    """Recommended's ranked row for `model` from its last look, or None."""
    for r in (last or {}).get('ranked') or ():
        if isinstance(r, dict) and r.get('model') == model:
            return r
    return None


def move(previous, target, kind, last, proposal, now):
    """The record for a move from `previous` to `target` at `now`, or None when it is not one to
    grade. `last`: Recommended's last look (recommend.Recommender.last), used only when it was
    weighed against the model just left."""
    if kind not in KINDS or not isinstance(target, str) or not isinstance(previous, str):
        return None
    if not target or not previous or target == previous or not finite(now):
        return None
    last = last if (last or {}).get('currentModel') == previous else None
    to, left = row_of(last, target) or {}, row_of(last, previous) or {}
    proposal = proposal if (proposal or {}).get('target') == target else {}
    est_to = to.get('usdPerHour')
    if not finite(est_to):
        est_to = proposal.get('predictedUsdPerHour')
    est_from = left.get('usdPerHour')
    if not finite(est_from):
        est_from = (proposal.get('evidence') or {}).get('fromUsdPerHour')
    cost = to.get('costUsd')
    if not finite(cost):
        cost = None
        if finite(est_to) and finite(est_from):
            try:
                cost = expected_source.move_cost(target, est_to, previous, est_from, {})
            except Exception:  # noqa: BLE001 - log only: a move without a cost still gets kept
                cost = None
    gain = (last or {}).get('gainPercent') if (last or {}).get('model') == target else None
    return {
        'at': now,
        'kind': kind,
        'model': target,
        'other': previous,
        'est': [est_to if finite(est_to) else None, est_from if finite(est_from) else None],
        'tiers': [to.get('tier'), left.get('tier')],
        'costUsd': round(cost, 6) if finite(cost) else None,
        'gainPercent': gain if finite(gain) else None,
        'bucket': kind,
    }


def paid(minutes, start, end):
    """USD in the paid minutes (expected_pay's warm evidence: {'at', 'usd', 'seconds'}) that start in
    [start, end), and their warm hours."""
    usd = warm = 0.0
    for m in minutes or ():
        at = m.get('at') if isinstance(m, dict) else None
        if finite(at) and start <= at < end and finite(m.get('usd')):
            usd += m['usd']
            warm += m['seconds'] / HOUR if finite(m.get('seconds')) else 0.0
    return usd, warm


def stayed(c, minutes, peers, factor):
    """(USD an hour, source) the model `c` left would have paid over its window, or (None, None)."""
    rate = advice.hour_rates({}, peers, factor, c['other'], c['at'], c['at'] + WINDOW)
    if rate is not None:
        return rate, 'shared'
    usd, warm = paid(minutes.get(c['other']), c['at'] - WINDOW, c['at'])
    if warm >= STAY_MIN_WARM:
        return usd / warm, 'own-before'
    return None, None


class Book(advice.Book):
    """This Mac's real moves and their grades, kept in the Manager's saved state (m['moves']):
    advice.Book's keep and cap; every move is a record (no standing call)."""

    def record(self, rec, now=None):
        if not rec:
            return None
        at = rec['at']
        self.calls = [c for c in self.calls if at - c['at'] < advice.KEEP][
            -(advice.MAX_CALLS - 1) :
        ]
        self.calls.append(rec)
        self.dirty = True
        return rec

    def due(self, now):
        """True when a kept move's window and SETTLE have passed and it has no grade yet."""
        return any(now >= c['at'] + WINDOW + advice.SETTLE for c in self.pending())

    def models(self):
        """Every model a pending move names."""
        return sorted({c['model'] for c in self.pending()} | {c['other'] for c in self.pending()})

    def grade(self, minutes, peers, now, own=None):
        """Grade every move whose window ended SETTLE ago (see the module doc). `minutes`: {model:
        this Mac's paid minutes}; `peers`: model -> Macs like yours' pay hours; `own`: {model:
        {hour: [usd, warm hours]}} for this Mac's ratio to them (advice.mac_factor)."""
        for c in self.pending():
            end = c['at'] + WINDOW
            if now < end + advice.SETTLE:
                continue
            factor = advice.mac_factor(own, peers, c['at'])
            stay, source = stayed(c, minutes or {}, peers, factor)
            if stay is None:
                if now >= end + advice.GIVE_UP:
                    c['grade'] = {'none': c['other']}
                    self.dirty = True
                continue
            usd = sum(
                paid((minutes or {}).get(m), c['at'], end)[0] for m in (c['model'], c['other'])
            )
            moved = usd / (WINDOW / HOUR)
            net = (moved - stay) * (WINDOW / HOUR)
            c['grade'] = {
                'right': net > 0,
                'netUsd': round(net, 6),
                'pay': [round(moved, 6), round(stay, 6)],
                'source': source,
                'factor': round(factor, 3),
            }
            self.dirty = True


def inputs(earned, book):
    """({model: paid minutes}, {model: {hour: [usd, warm hours]}}) from the Manager's evidence
    (demand_auto.evidence's first value) for Book.grade: the hours start FACTOR_SPAN before the
    oldest pending move, for this Mac's ratio to Macs like yours."""
    minutes = {m: (e or {}).get('minutes') or [] for m, e in (earned or {}).items()}
    pending = book.pending()
    if not pending:
        return minutes, {}
    start = min(c['at'] for c in pending) - advice.FACTOR_SPAN
    end = max(c['at'] for c in pending)
    return minutes, {m: expected_pay.hourly(v, start, end) for m, v in minutes.items()}


def note_grade(c, now):
    """move.grade for a move just graded: what each side paid an hour, the net and the cost in
    hundredths of a cent (sizes; result says which way), and how long ago the move was."""
    g = c['grade']
    fields = {
        'kind': c['kind'],
        'model': c['model'],
        'other': c['other'],
        'minutes': max(0, round((now - c['at']) / 60)),
    }
    cost, gain = c.get('costUsd'), c.get('gainPercent')
    if finite(cost):
        fields['cost'] = cost * HUNDREDTHS
    if finite(gain):
        fields['gain'] = gain
    if 'none' in g:
        fields['result'] = 'none'
    else:
        fields.update(
            result='right' if g['right'] else 'wrong',
            mine=g['pay'][0] * HUNDREDTHS,
            theirs=g['pay'][1] * HUNDREDTHS,
            net=abs(g['netUsd']) * HUNDREDTHS,
            source=g.get('source'),
        )
    bloom_events.emit('move.grade', **fields)
