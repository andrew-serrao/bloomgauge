"""The current model's confirmed last five minutes of pay (fresh_paid), and Gemma's id.

The earnings target, protect level and preferred-return checks went with the demand-following
strategy in beta 58.
"""

import math
from model_combinations import selection_key

GEMMA = 'gemma-4-26b-qat-4bit'


def finite(value):
    return type(value) in (float, int) and math.isfinite(value)


def number(value):
    return finite(value) and value >= 0


def fresh_paid(pulse, session, raw, current, now):
    """Read the same confirmed 5m credits as Pulse, with current-session proof.

    Never treat a short warm burst, a stale source, or another session as a
    five-minute earnings recovery. This value is not a candidate forecast.
    """
    pulse, session, raw = pulse or {}, session or {}, raw or {}
    window = (pulse.get('windows') or {}).get('300') or {}
    result = {'fresh': False, 'rate': None, 'seconds': 0, 'asOf': None}
    if (
        pulse.get('status') != 'live'
        or session.get('status') != 'active'
        or (session.get('performance') or {}).get('status') != 'counting'
        or type(session.get('id')) is not int
        or pulse.get('sessionId') != session['id']
        or not current
        or selection_key(pulse.get('models')) != current
        or selection_key(session.get('models')) != current
        or selection_key(raw.get('advertised_models')) != current
        or not number(raw.get('started_at'))
        or session.get('providerStartedAt') != raw['started_at']
    ):
        return result
    for value, age in (
        (pulse.get('at'), 15),
        (pulse.get('updatedAt'), 45),
        (session.get('lastSeenAt'), 15),
        (raw.get('written_at'), 15),
        (window.get('end'), 60),
    ):
        if not number(value) or not 0 <= now - value <= age:
            return result
    if (
        not finite(window.get('ratePerHour'))
        or not all(number(window.get(k)) for k in ('seconds', 'start', 'end'))
        or not number(session.get('startedAt'))
        or window['start'] < session['startedAt']
        or not 240 <= window['seconds'] <= window['end'] - window['start'] + 0.001
        or window['end'] - window['start'] > 300.001
    ):
        return result
    return {
        'fresh': True,
        'rate': window['ratePerHour'],
        'seconds': window['seconds'],
        'asOf': window['end'],
    }
