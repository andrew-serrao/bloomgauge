"""Capped exploration: the Manager tries a model nobody like this Mac has real pay for.

Andrew's OK, Oct 30 04:56Z, on the pick-regret re-grade (project file bloomgauge/regret/,
https://claude.ai/artifact/Jqbh412beX9JhwpXY9bdfR). Recommended never moves to a model priced
only Rough (expected_pay: 'network' tier, switchable False), and a List-priced model rarely wins,
so a Mac never runs them, so their real pay never arrives, so they stay Rough. Backtests can't
grade what nobody ran. A trial costs little next to what it can find: at most one hour of the
current model's pay plus two restarts (~131 s each), against a better model held for a day.

The rule (every number is a constant below):
  - Which: a model this Mac may run (recommend.eligible, not blocked, not in a pay wave) whose
    estimate stands on no real pay from this Mac or Macs like it (`unproven`: tier 'network', or
    tier 'class' without the shared source), and not tried here in the last REPEAT_SECONDS.
  - When: following Recommended (not your pick, a trip or a repair), Recommended names the serving
    model, and its estimate is at least LEAD x what the serving model is expected to pay. The
    best such model by its estimate. Never while Recommended names another model: that move is
    pending, and one move at a time (Oct 30 08:29 CT a trial to Bonsai started while GPT-OSS led
    toward its move, and the card showed both).
  - How often: one trial per PER_SECONDS per Mac.
  - How long: FIRST_JOB_MINUTES to get a job, else straight back ('no-work'); otherwise
    TRIAL_MINUTES of serving, enough for this Mac's own estimate (expected_pay's own tier needs
    an hour warm). Then Recommended judges it with that hour: still its pick, the Mac stays
    ('kept', only on its own estimate); else back ('back'). Recommended's usual lead rule
    applies, so the model it left must lead by that margin to win it back.
  - Costs nothing else: no hold on either model (only a failed load holds, as for any move).
  - Learns: the trial hours are this Mac's own pay and go into the shared hourly pay like any
    other hour, so Macs like it get real pay for that model too.

`assignment` (optional, context['exploreAssignment']: {'model' and/or 'models': [ranked], 'until'})
is an outside ranking of which unproven models to try first: the fleet splitting models across
Macs of a type, or live signals (unmet demand, rising load). It reorders, never widens, the
choice: the lead, the daily cap and the hour stay the same.
"""

import math

KIND = 'explore'
LEAD = 1.2
PER_SECONDS = 24 * 3600
REPEAT_SECONDS = 7 * 24 * 3600
FIRST_JOB_MINUTES = 20
TRIAL_MINUTES = 65  # an hour warm plus the load (~94 s live switch, ~131 s to the first paid job)
STATE = 'explore'  # m['explore']: {'lastAt', 'tried': {model: at}, 'off': bool}
SETTING = 'explore'  # settings['manager']['explore']: False turns it off (on by default)


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def is_explore(excursion):
    return isinstance(excursion, dict) and excursion.get('kind') == KIND


def enabled(m):
    """On unless you turned it off (m['explore']['off'])."""
    s = (m or {}).get(STATE)
    return not (isinstance(s, dict) and s.get('off') is True)


def unproven(e):
    """True when estimate `e` stands on no real pay from this Mac or Macs like it."""
    if not isinstance(e, dict) or not finite(e.get('usdPerHour')):
        return False
    basis = e.get('basis') if isinstance(e.get('basis'), dict) else {}
    tier = e.get('tier')
    return tier == 'network' or (tier == 'class' and basis.get('source') != 'shared')


def candidates(estimates, usable, current, skip=()):
    """[{'model', 'usdPerHour', 'tier', 'label'}], best first: the unproven models in `usable`
    (the models a move may go to now) other than `current` and `skip`."""
    out = [
        {
            'model': m,
            'usdPerHour': e['usdPerHour'],
            'tier': e.get('tier'),
            'label': e.get('label'),
        }
        for m, e in (estimates or {}).items()
        if m != current and m in usable and m not in skip and unproven(e)
    ]
    return sorted(out, key=lambda c: (-c['usdPerHour'], c['model']))


def tried(m, now):
    """{model: at} tried here within REPEAT_SECONDS."""
    s = (m or {}).get(STATE) if isinstance((m or {}).get(STATE), dict) else {}
    t = s.get('tried') if isinstance(s.get('tried'), dict) else {}
    return {k: v for k, v in t.items() if finite(v) and 0 <= now - v < REPEAT_SECONDS}


def next_at(m):
    """When the next trial may start (None: now)."""
    s = (m or {}).get(STATE) if isinstance((m or {}).get(STATE), dict) else {}
    last = s.get('lastAt')
    return last + PER_SECONDS if finite(last) else None


def propose(m, found, current, current_pay, now, assignment=None):
    """Pure: the trial to start now, as a switch-rule-shaped proposal ({'target', 'reason',
    'predictedUsdPerHour', 'maxMinutes', 'kind', 'evidence'}), or None. `found` is
    recommend.pick's result with its 'unproven' list (Recommender.look); `current_pay` the serving
    model's expected $/h."""
    if not enabled(m) or not isinstance(found, dict) or not isinstance(current, str) or not current:
        return None
    if found.get('model') != current:
        return None  # another model leads toward a move: that move first, never two at once
    due = next_at(m)
    if due is not None and now < due:
        return None
    if not finite(current_pay) or current_pay < 0:
        return None
    pool = [c for c in found.get('unproven') or () if c.get('model') not in tried(m, now)]
    if isinstance(assignment, dict) and finite(assignment.get('until')) and assignment['until'] > now:
        # An outside ranking (fleet split or live signals): its models first, in its order.
        order = [assignment['model']] if isinstance(assignment.get('model'), str) else []
        order += [x for x in assignment.get('models') or () if isinstance(x, str)]
        rank = {x: i for i, x in reversed(list(enumerate(order)))}
        pool = sorted(pool, key=lambda c: rank.get(c['model'], len(rank)))
    best = next((c for c in pool if c['usdPerHour'] >= LEAD * current_pay), None)
    if best is None:
        return None
    return {
        'target': best['model'],
        'kind': KIND,
        'maxMinutes': TRIAL_MINUTES,
        'predictedUsdPerHour': best['usdPerHour'],
        'reason': 'no Mac like yours has real pay for it, and its %s estimate is %s against %s now'
        % (
            # 'Rough estimate' already says estimate: "its rough estimate is", never "estimate estimate"
            (best.get('label') or 'rough').lower().removesuffix(' estimate'),
            cents(best['usdPerHour']),
            cents(current_pay),
        ),
        'evidence': {
            'from': current,
            'fromUsdPerHour': current_pay,
            'tier': best.get('tier'),
            'assigned': bool(
                isinstance(assignment, dict)
                and best['model'] in [assignment.get('model'), *(assignment.get('models') or ())]
            ),
        },
    }


def end_check(excursion, jobs, found, now):
    """Pure: (code, reason) when the trial should end, else None. `jobs` is the paid jobs on it
    since it started (None: unknown, never ends it early); `found` Recommended's pick now."""
    start = excursion.get('startedAt')
    if not finite(start):
        return None
    minutes = (now - start) / 60
    if minutes >= FIRST_JOB_MINUTES and jobs == 0:
        return 'explore-no-work', 'no job in its first %d minutes' % FIRST_JOB_MINUTES
    if minutes >= TRIAL_MINUTES:
        # Kept only on its own pay: Recommended names it with this Mac's own estimate (tier 'own').
        if (found or {}).get('model') == excursion.get('target') and (found or {}).get('tier') == 'own':
            return 'explore-kept', 'its own hour of pay keeps it the recommended model'
        return 'explore-back', 'its first hour paid less than the recommended model'
    return None


def started(m, model, now):
    """Bookkeeping when a trial's switch lands (caller holds the lock)."""
    s = m.get(STATE) if isinstance(m.get(STATE), dict) else {}
    t = tried(m, now)
    t[model] = now
    m[STATE] = {**s, 'lastAt': now, 'tried': t}


def set_on(m, on):
    """Your setting: Let the Manager try new models."""
    s = m.get(STATE) if isinstance(m.get(STATE), dict) else {}
    s = dict(s)
    if on:
        s.pop('off', None)
    else:
        s['off'] = True
    m[STATE] = s


def view(m, excursion, now):
    """The Manager card's part: {'on', 'nextAt', 'trial': {'model', 'from', 'startedAt',
    'judgeAt', 'firstJobBy', 'predictedUsdPerHour', 'fromUsdPerHour'} or None}."""
    trial = None
    if is_explore(excursion) and finite(excursion.get('startedAt')):
        ev = excursion.get('evidence') if isinstance(excursion.get('evidence'), dict) else {}
        s = excursion['startedAt']
        trial = {
            'model': excursion.get('target'),
            'from': excursion.get('from'),
            'startedAt': s,
            'judgeAt': s + TRIAL_MINUTES * 60,
            'firstJobBy': s + FIRST_JOB_MINUTES * 60,
            'predictedUsdPerHour': excursion.get('predictedUsdPerHour'),
            'fromUsdPerHour': ev.get('fromUsdPerHour'),
        }
    due = next_at(m)
    return {'on': enabled(m), 'nextAt': due if due is not None and due > now else None, 'trial': trial}


def cents(usd):
    return '%.1f¢/h' % (100 * usd) if finite(usd) else 'unknown'
