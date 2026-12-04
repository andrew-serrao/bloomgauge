"""The one-time "Enjoying BloomGauge?" card on Overview (Andrew, Sep 30; the ask reworded and
moved to seven days of use, Oct 5).

The card appears only once BloomGauge has been in use on this Mac for at least USED_DAYS whole
days, counted from the setup record it already keeps (setup-v1 completedAt: when setup finished
on a new install, or when an existing install first ran a version with setup), and never again
once it is clicked or dismissed. That choice is kept in the history cache, so it survives
restarts and the Mac and phone views agree. It waits its turn in line of the one-time cards
(one_time_cards.py: behind the anonymous usage data ask on a Mac that still has something to
ask), and Add another Mac waits for it. The page decides the rest (lib/star-prompt.ts): it waits
while a problem or setup card is showing.

earning_days() stays here for Add another Mac (add_another_mac.py) and setup counts; the star
card itself no longer counts earning days.

Local only: no network traffic, no counts and no notification.
"""

import copy
import math
import threading
import time

from demand_baselines import read_view
import one_time_cards

KEY = 'star-prompt-v1'
# The star card waits until BloomGauge has been in use for this many whole days.
USED_DAYS = 7
DAY_SECONDS = 24 * 60 * 60
# Add another Mac's rule: separate earning days, rechecked at most this often while short.
EARNING_DAYS = 3
RECHECK_SECONDS = 10 * 60
ACTIONS = ('star', 'dismiss')


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def blank():
    return {'schema': 1, 'closed': False, 'closedBy': None, 'closedAt': None}


def valid(state):
    return (
        type(state) is dict
        and set(state) == {'schema', 'closed', 'closedBy', 'closedAt'}
        and state['schema'] == 1
        and type(state['closed']) is bool
        and (
            (state['closed'] and state['closedBy'] in ACTIONS and number(state['closedAt']))
            or (not state['closed'] and state['closedBy'] is None and state['closedAt'] is None)
        )
    )


def earning_days(store, account, device, since, limit=EARNING_DAYS):
    """Separate local calendar days, at or after `since`, on which this Mac (every provider id
    verified for `device`) was paid for inference work; at most `limit`. Base rewards are
    account-wide, so they don't say which Mac earned."""
    if not account or not device:
        return 0
    with read_view(store) as view:
        rows = view.h.db.execute(
            """SELECT DISTINCT date(c.at,'unixepoch','localtime') FROM opt_credits c
            WHERE c.account=? AND c.at>=? AND c.model!='base_reward' AND c.micro_usd>0
            AND c.provider IN (SELECT provider FROM opt_identity WHERE device=?) LIMIT ?""",
            (account, since, device, limit),
        ).fetchall()
    return len(rows)


def days_used(since, now, limit=USED_DAYS):
    """Whole days BloomGauge has been in use: from `since` (setup finished) to `now`, at most
    `limit`. Unknown or not-yet `since` counts as none."""
    if not number(since) or since <= 0 or not number(now) or now < since:
        return 0
    return min(int((now - since) // DAY_SECONDS), limit)


class StarPrompt:
    def __init__(self, collector, enabled=True, now=time.time, monotonic=time.monotonic):
        self.collector, self.enabled = collector, enabled
        self.now, self.monotonic = now, monotonic
        self.lock = threading.RLock()
        self.state = blank()
        self.available = enabled
        if not enabled:
            return
        try:
            saved = collector.history.cache(KEY)
            if saved is not None:
                if not valid(saved):
                    raise ValueError('Invalid saved star card state.')
                self.state = saved
        except Exception:
            # Never show the card again after a bad read: it may have been closed already.
            self.available = False

    def setup(self):
        """(finished, when): the first-launch setup and the time it finished."""
        state = self.collector.history.cache('setup-v1') or {}
        finished = state.get('completed') is True
        at = state.get('completedAt')
        return finished, (at if number(at) and at > 0 else 0)

    def status(self, preview=False):
        quiet = {
            'schema': 1,
            'available': False,
            'setupComplete': False,
            'daysUsed': 0,
            'waiting': False,
            'closed': True,
        }
        if preview or not self.enabled:
            return quiet
        with self.lock:
            if not self.available:
                return quiet
            closed = self.state['closed']
            finished, since, days, waiting = False, 0, 0, False
            try:
                finished, since = self.setup()
                if finished and not closed:
                    days = days_used(since, self.now())
                    # Behind the anonymous usage data ask while that can still show.
                    waiting = one_time_cards.waiting(self.collector, 'star_prompt', self.now())
            except Exception:
                return quiet  # optional: never in the way of the dashboard
            return {
                'schema': 1,
                'available': True,
                'setupComplete': finished,
                'daysUsed': days,
                'waiting': waiting,
                'closed': closed,
            }

    def action(self, data, preview=False):
        if preview or not self.enabled:
            raise PermissionError('The star card is off in setup preview.')
        if type(data) is not dict or set(data) != {'action'} or data['action'] not in ACTIONS:
            raise ValueError('Choose a valid star card action.')
        with self.lock:
            if not self.available:
                raise RuntimeError('The star card choice is unavailable.')
            if not self.state['closed']:
                # The first choice is kept: a later dismiss doesn't undo a star.
                next_state = copy.deepcopy(self.state)
                next_state.update(closed=True, closedBy=data['action'], closedAt=self.now())
                self.collector.history.cache(KEY, next_state)
                self.state = next_state
        return self.status(preview)
