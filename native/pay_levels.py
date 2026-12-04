"""The owner's Fair, Good and Great ($/h).

Andrew, Oct 27 2026: the words on Model demand and the Pulse must not move with recent or past
pay ("there can be long periods where earnings are just objectively bad"). The owner sets the
three levels under the card's zones, and they stay until the owner changes them. Until then the
card shows no words and asks for them. Suggested levels per chip and memory wait for enough
shared user data (activity sharing); the network file alone is too sparse (Andrew, Oct 27).

One saved preference (history cache 'pay-levels'): {'fair', 'good', 'great'} in $/h, or none.
"""

import math

import bloom_events

CACHE_KEY = 'pay-levels'
NAMES = ('fair', 'good', 'great')
MAX_USD_PER_HOUR = 10.0  # $10/h: far past any Mac's pay; a typo, not a level


def checked(levels):
    """{'fair', 'good', 'great'} as finite $/h with 0 < fair < good < great <= MAX_USD_PER_HOUR;
    ValueError otherwise."""
    if not isinstance(levels, dict) or set(levels) != set(NAMES):
        raise ValueError('Set Fair, Good and Great.')
    out = {}
    for name in NAMES:
        v = levels[name]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError('Set Fair, Good and Great as amounts per hour.')
        out[name] = round(float(v), 6)
    if not 0 < out['fair'] < out['good'] < out['great'] <= MAX_USD_PER_HOUR:
        raise ValueError('Fair must be above 0, Good above Fair and Great above Good.')
    return out


class PayLevels:
    def __init__(self, history):
        self.h = history

    def mine(self):
        """The owner's saved levels, or None (never set, cleared, or unreadable)."""
        try:
            stored = self.h.cache(CACHE_KEY)
            return checked(stored.get('levels')) if isinstance(stored, dict) else None
        except (ValueError, TypeError, AttributeError):
            return None

    def save(self, levels):
        """Saves the owner's levels (checked), or clears them with None. events.log gets levels.set:
        the three in hundredths of a cent an hour, none when cleared, or refused."""
        try:
            value = None if levels is None else checked(levels)
        except (ValueError, TypeError):
            bloom_events.emit('levels.set', result='refused')
            raise
        self.h.cache(CACHE_KEY, {'levels': value})
        bloom_events.emit(
            'levels.set', result='ok', **{name: value[name] * 10000 for name in value or {}}
        )
        return value

    def view(self):
        """{'mine'}: what the card and the Pulse read (lib/pay-zones.ts readPayLevels)."""
        return {'mine': self.mine()}
