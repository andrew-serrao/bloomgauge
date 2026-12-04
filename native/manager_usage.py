"""Manager usage (Andrew, Nov 2: "we should be tracking use of manager, and anything else that it
does that would be useful to know"): how this Mac runs, minute by minute, so real pay per way of
running can be read from the hourly snapshots instead of replayed.

Four ways (bloom_events.CHOICES):
- best: the Manager runs the best model (Recommended's target, nothing of yours held).
- pick: the Manager runs your own pick (a pin, or the model you chose; manager.held_home).
- manual: the Manager is off (Manual: you choose what runs).
- paused: a pause on battery or a Darkbloom add-on holds Darkbloom (Optimizer.held_by_pause).

Optimizer._tick calls note() every control tick, before bloom_events.note_mode. It writes one row
a minute to manager_mode_minutes in the history database (kept 30 days, retention.py), which
activity_hours.py counts into each hour's mgr_*_min columns, and a manager.choice event when the
way of running (or your pick's model) changes. Log only: never raises, never changes a decision.
"""

import logging
import math

import bloom_events

log = logging.getLogger('bloom.manager_usage')

CHOICES = ('best', 'pick', 'manual', 'paused')
TABLE = 'manager_mode_minutes'


def choice_of(state, paused=False):
    """(choice, model) for the optimizer's saved state: model is your pick's model (else None)."""
    import manager  # here, so activity_hours (which reads minutes()) does not load the Manager

    if paused:
        return 'paused', None
    state = state if isinstance(state, dict) else {}
    if not manager.active(state):
        return 'manual', None
    m = state.get('manager') if isinstance(state.get('manager'), dict) else {}
    home = m.get('home') if isinstance(m.get('home'), dict) else {}
    if manager.held_home(home) and not manager.stale_choice(m):
        model = home.get('model')
        return 'pick', model if isinstance(model, str) and model else None
    return 'best', None


class ManagerUsage:
    def __init__(self, history):
        """`history`: the history store (OptimizerStore.h: .db and .lock)."""
        self.h = history
        self.last = None  # (choice, model) seen last; None until the first tick
        self.minute = None  # the last minute written
        try:
            with history.lock:
                history.db.execute(
                    'CREATE TABLE IF NOT EXISTS %s(at INTEGER PRIMARY KEY,choice TEXT)' % TABLE
                )
                history.db.commit()
        except Exception:
            log.debug('Manager usage table not made; usage is not kept', exc_info=True)

    def note(self, state, paused, now):
        """Every control tick: the minute's way of running, and manager.choice on a change (not
        on the first tick: that only records it, as note_mode does)."""
        try:
            found = choice_of(state, paused)
            if self.last is not None and found != self.last:
                bloom_events.emit(
                    'manager.choice',
                    choice=found[0],
                    prior=self.last[0],
                    model=found[1],
                    why=bloom_events.peek_hint(),
                )
            self.last = found
            if not isinstance(now, (int, float)) or not math.isfinite(now):
                return
            minute = int(now // 60)
            if minute == self.minute:
                return
            self.minute = minute
            with self.h.lock:
                self.h.db.execute(
                    'INSERT OR REPLACE INTO %s(at,choice) VALUES(?,?)' % TABLE,
                    (minute * 60, found[0]),
                )
                self.h.db.commit()
        except Exception:
            log.debug('Manager usage not noted; it only logs', exc_info=True)


def minutes(db, start, end):
    """{choice: minutes} in [start, end) from manager_mode_minutes; {} when the table is missing
    (an older history) or holds nothing for the hour."""
    out = {}
    try:
        rows = db.execute(
            'SELECT choice,COUNT(*) FROM %s WHERE at>=? AND at<? GROUP BY choice' % TABLE,
            (start, end),
        ).fetchall()
    except Exception:
        return out
    for choice, count in rows:
        if choice in CHOICES:
            out[choice] = int(count)
    return out
