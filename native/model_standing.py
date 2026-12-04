"""Model standing (1.63): one row per model, the same words for both ways the Manager can switch.

Andrew, Oct 19: the Manager's pay test (excursions.py: Macs like this one earned clearly more) and
the switch rules (switch_rules.py: load per warm Mac at a point you set) are two lanes with two
sets of numbers, and nothing said why a model was not chosen. This reads both lanes' verdicts and
this Mac's own pay, and says for each model in a few words: what it earns on this Mac, what others
like it earn, and what it is waiting for. Pure and display-only: it decides nothing.

Row: {model, state ('home' | 'serving' | 'switching' | 'building' | 'waiting' | 'blocked'), text
(the one line the page shows), by ('rule' | 'pay' | 'trial' | 'starved' | None, who moved it),
ownUsdPerHour / ownHours (this Mac, 7 days), peerUsdPerHour / peerMacs (others like it, newest
window), load / switchAt (the model's load per warm Mac now and its rule's point, or None),
firstJobSeconds / firstJobOwn (switch command to the first paid job: this Mac's median once it has
excursions.DEAD_MIN_SWITCHES switches to the model, else the 5-minute default and own False)}.
View: {rows, note (what holds every switch right now, or None)}.
"""

import excursions
import switch_rules

finite = excursions.finite

# Nothing is waiting for the model itself: either lane could move it, so one line says which.
STATES = ('home', 'serving', 'switching', 'building', 'waiting', 'blocked')
RANK = {s: i for i, s in enumerate(STATES)}

# Reasons that stop a model for both lanes, in the words the page shows. The switch rules' own words
# come from switch_rules.why_text; the Manager's pay lane has a few of its own.
BLOCKS = {
    'not downloaded': 'Not downloaded',
    'not available': 'Not available now',
    'too big': 'Too big for this Mac',
    'memory': 'Waiting for free memory',
    'blocked': 'Failed to load recently',
    're-arm hold': 'Resting after its last trip',
    'restart budget': 'Waiting for the restart limit',
    'cooling down': 'Resting after its last trip',
    excursions.WHY_DEGRADED: 'Degraded on OpenRouter',
}
# What holds one lane for every model (the lane's own gate); 'away' is a trip running, not a hold.
PAY_GATES = {
    'off': 'Switching on pay is off.',
    'paused': 'The switch record turned switching on pay off.',
    'pinned': 'You picked a model to keep, so nothing switches.',
    'daily limit': 'Today’s switches are used up.',
    'dwell': 'The last switch was under 30 minutes ago.',
}
BY = {'rule': 'rule', 'excursion': 'pay', 'starved-home': 'starved', 'manual-trial': 'trial'}


def num(v, digits=2):
    return ('%.' + str(digits) + 'f') % v if finite(v) else '?'


def pay_text(row, evaluation):
    """The pay lane's short line for one model: (text, ready, building). ('', False, False) when
    the lane has nothing to say for it."""
    if not row:
        return '', False, False
    why = row.get('why')
    if why is None or row.get('model') in (evaluation or {}).get('passing', ()):
        return 'Pay is ahead', True, False
    macs, need = row.get('peerMacs'), excursions.MIN_PEERS
    if why == 'no evidence':
        if finite(macs) and macs > 0:
            return '%d Mac%s like yours run it (needs %d)' % (macs, '' if macs == 1 else 's', need), False, False
        return 'No data from Macs like yours', False, False
    if why == excursions.WHY_UNDER_BAR:
        return 'Pays %sx home (needs %sx)' % (num(row.get('ratio')), '%g' % excursions.RATIO_BAR), False, False
    if why in excursions.WAITING:
        return 'Pay ahead %d of %d checks' % (row.get('ahead') or 0, row.get('needed') or 0), False, True
    if why == 'gain too small':
        return 'Gain too small to cover a switch', False, False
    if why == 'paid less before':
        return 'Paid less when tried', False, False
    if why == 'not selected':
        return 'Not selected in Choose models', False, False
    if why == 'no home rate':
        return 'Home has no pay to compare yet', False, False
    return '', False, False


def demand_text(row):
    """The switch rules' short line for one model: (text, ready, building); empty without a rule."""
    if not row or not row.get('allowed'):
        return '', False, False
    if row.get('test') == 'pay':
        return pay_now_text(row)
    pressure, point = row.get('pressure'), row.get('switchAt')
    if row.get('armed'):
        return 'Load is over its point', True, False
    if row.get('building'):
        return 'Load over %s for %d of %d min' % (
            switch_rules.step_text(point),
            (row.get('passing') or 0) * switch_rules.WINDOW_SECONDS // 60,
            row.get('holdMinutes') or 0,
        ), False, True
    if row.get('why') in ('no readings', 'stale', 'thin data'):
        return 'No fresh load readings', False, False
    if finite(pressure):
        return 'Load %s of %s' % (num(pressure), switch_rules.step_text(point)), False, False
    return '', False, False


def money(value):
    """'$0.052' to the tenth of a cent, or '?'."""
    return '$%.3f' % value if finite(value) else '?'


def pay_now_text(row):
    """The Standard rule's short line for one model (switch_rules.pay_signal): (text, ready,
    building). The page's own graph numbers: what it pays now, what home pays, what it needs."""
    if row.get('armed'):
        return 'Pay now is ahead', True, False
    if row.get('building'):
        return 'Pay ahead for %d of %d min' % (
            (row.get('passing') or 0) * switch_rules.WINDOW_SECONDS // 60,
            row.get('holdMinutes') or 0,
        ), False, True
    pair = row.get('payNow') or {}
    if finite(pair.get('model')) and finite(pair.get('home')):
        need = row.get('need')
        gain = row.get('gain')
        return 'Pays %s vs %s at home (%s)' % (
            money(pair['model']),
            money(pair['home']),
            'needs +%s' % money(need) if finite(need) and finite(gain) and gain >= 0 else 'behind home',
        ), False, False
    if row.get('why') == 'no estimate':
        return 'No pay estimate yet', False, False
    if row.get('why') in ('no readings', 'stale', 'thin data'):
        return 'No fresh load readings', False, False
    return '', False, False


def pay_gate(evaluation):
    """What holds the pay lane for every model now, in a sentence, or None."""
    gate = (evaluation or {}).get('gate')
    if gate == 'environment':
        return (evaluation or {}).get('environment') or switch_rules.WHY_TEXT['environment']
    return PAY_GATES.get(gate)


def rule_gate(ruling):
    """What holds the switch rules for every model now, in a sentence, or None."""
    paused = (ruling or {}).get('paused')
    if paused:
        return switch_rules.PAUSE_TEXT.get(paused)
    gate = (ruling or {}).get('gate')
    if gate == 'environment':
        return (ruling or {}).get('environment') or switch_rules.WHY_TEXT['environment']
    return switch_rules.WHY_TEXT.get(gate) if gate in ('min run', 'daily cap') else None


def build(context, evaluation, ruling, excursion, own, now):
    """Pure: the view above. `evaluation` is excursions.evaluate's, `ruling` switch_rules.evaluate's
    (either may be None), `excursion` the active trip, `own` excursions.own_rates."""
    home = ((context or {}).get('home') or {}).get('model')
    current = (context or {}).get('current')
    by_pay = (evaluation or {}).get('byModel') or {}
    by_rule = (ruling or {}).get('byModel') or {}
    head = next((r for r in (evaluation or {}).get('rows') or [] if r.get('why') == 'home'), None)
    trip = excursion if isinstance(excursion, dict) and excursion.get('target') == current else None
    pay_held, rule_held = pay_gate(evaluation), rule_gate(ruling)
    rows = []
    dead = ((context or {}).get('excursions') or {}).get('deadSeconds') or {}
    for model in sorted({m for m in (*by_pay, *by_rule, home, current) if m}):
        pay_row, rule_row = by_pay.get(model), by_rule.get(model)
        mine = (own or {}).get(model) or {}
        shown = pay_row or (head if model == home else None)
        on = rule_row if rule_row and rule_row.get('allowed') else None
        out = {
            'model': model,
            'ownUsdPerHour': mine.get('usdPerHour'),
            'ownHours': mine.get('hours'),
            'peerUsdPerHour': (shown or {}).get('peerUsdPerHour'),
            'peerMacs': (shown or {}).get('peerMacs'),
            'load': (on or {}).get('pressure'),
            'switchAt': (on or {}).get('switchAt'),
            'firstJobSeconds': excursions.dead_seconds(model, dead),
            'firstJobOwn': finite(dead.get(model)),
            'by': None,
        }
        pay, pay_ready, pay_building = pay_text(pay_row, evaluation)
        demand, demand_ready, demand_building = demand_text(rule_row)
        standard = bool(demand) and (rule_row or {}).get('test') == 'pay'
        if model == current and trip:
            out.update(state='serving', by=BY.get(trip.get('kind')), text='Serving now')
        elif model == home:
            out.update(state='home', text='Home model')
        else:
            block = next(
                (
                    BLOCKS[w]
                    for w in ((rule_row or {}).get('why'), (pay_row or {}).get('why'))
                    if w in BLOCKS
                ),
                None,
            )
            if block:
                big = (rule_row or {}).get('whyText') if (rule_row or {}).get('why') == 'too big' else None
                out.update(state='blocked', text=big or block)
            elif (demand_ready and not rule_held) or (pay_ready and not pay_held):
                out.update(state='switching', by='rule' if demand_ready and not rule_held else 'pay', text='Switching soon')
            elif demand_ready or pay_ready:
                out.update(state='waiting', text=(rule_held if demand_ready else pay_held))
            else:
                # Standard reads pay now; the pay proof's own bar shows only once it is under way, so a
                # model never carries two different bars at once (its numbers are in the Others column).
                lines = [t for t in (demand, '' if standard and not pay_building else pay) if t]
                out.update(
                    state='building' if demand_building or pay_building else 'waiting',
                    text=' · '.join(lines) or 'No rule or pay data yet',
                )
        rows.append(out)
    rows.sort(
        key=lambda r: (
            0 if r['model'] == current else 1 if r['model'] == home else 2,
            RANK[r['state']],
            -(r['ownUsdPerHour'] if finite(r['ownUsdPerHour']) else -1),
            r['model'],
        )
    )
    # One sentence when the same thing holds both lanes; a lane held alone is said on its rows.
    lanes = ([pay_held] if by_pay else []) + ([rule_held] if by_rule else [])
    return {'rows': rows, 'note': lanes[0] if lanes and all(n == lanes[0] for n in lanes) else None}
