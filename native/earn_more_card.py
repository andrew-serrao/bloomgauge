"""The one-time "Earn more on this Mac?" card on Overview, for existing providers.

Setup's flow A (an existing Darkbloom provider; lib/setup-flow.ts) starts with Manager and
Keep my model loaded unticked: BloomGauge watches only, and nothing in Darkbloom changes at
setup. After this Mac's first earning day since then, Overview offers once: "BloomGauge can
keep the best-paying model loaded and restart Darkbloom if it stops." Turn on turns both on
through the paths setup's ticked lines use (setup_manager.py's Manager-on choice, which goes
through the Optimizer's own request; Guardian's own keep-loaded action). Not now closes it
for good. The page confirms the restart before Turn on reaches here.

Only for a Mac whose setup finished as flow 'existing'; never while the Manager is already
on, or once it has been. First in line of the one-time cards (one_time_cards.py): a new
provider never sees it, so for them the line starts at the star card as before. The choice is
kept in the history cache (Mac and phone agree; survives restarts).

Local only: no network traffic, no counts and no notification.
"""

import copy
import logging
import math
import threading
import time
import uuid

import one_time_cards
from star_prompt import earning_days

log = logging.getLogger('bloom.earn_more_card')

KEY = 'earn-more-card-v1'
EARNING_DAYS = 1
RECHECK_SECONDS = 10 * 60
ACTIONS = ('turn-on', 'dismiss')
FLOW = 'existing'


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


class EarnMoreCard:
    def __init__(self, collector, enabled=True, now=time.time, monotonic=time.monotonic):
        self.collector, self.enabled = collector, enabled
        self.now, self.monotonic = now, monotonic
        self.lock = threading.RLock()
        self.state = blank()
        self.available = enabled
        self.days, self.checked, self.scope = 0, None, None
        if not enabled:
            return
        try:
            saved = collector.history.cache(KEY)
            if saved is not None:
                if not valid(saved):
                    raise ValueError('Invalid saved earn-more card state.')
                self.state = saved
        except Exception:
            self.available = False

    def setup(self):
        """(finished as flow 'existing', when it finished)."""
        state = self.collector.history.cache('setup-v1') or {}
        at = state.get('completedAt')
        return (
            state.get('completed') is True and state.get('flow') == FLOW,
            at if number(at) and at > 0 else 0,
        )

    def manager_on(self):
        """The Manager is on (the Optimizer's own view), or setup's choice already sent it on."""
        manager = getattr(self.collector, 'setup_manager', None)
        if manager is None:
            return False
        if manager.status() in ('pending', 'sent'):
            return True
        try:
            automatic = manager.control.snapshot().get('automatic') or {}
        except Exception:
            return False
        return automatic.get('mode') == 'on'

    def retired(self):
        """Never shows: not an existing provider's Mac, or the Manager is on already."""
        try:
            finished, _ = self.setup()
            return not finished or self.manager_on()
        except Exception:
            return True

    def earning_days(self, since):
        with self.collector.optimizer.lock:
            live = self.collector.optimizer.live or {}
            account, device = live.get('account', ''), live.get('device', '')
        if not account or account != self.collector.account:
            return 0
        scope, mono = (account, device, since), self.monotonic()
        if self.scope == scope and (
            self.days >= EARNING_DAYS
            or (self.checked is not None and mono - self.checked < RECHECK_SECONDS)
        ):
            return self.days
        self.days = earning_days(
            self.collector.optimizer.store, account, device, since, limit=EARNING_DAYS
        )
        self.checked, self.scope = mono, scope
        return self.days

    def status(self, preview=False):
        quiet = {
            'schema': 1,
            'available': False,
            'earningDays': 0,
            'waiting': False,
            'closed': True,
        }
        if preview or not self.enabled:
            return quiet
        with self.lock:
            if not self.available:
                return quiet
            closed = self.state['closed']
            days, waiting = 0, False
            try:
                finished, since = self.setup()
                if not finished or (not closed and self.manager_on()):
                    return quiet
                if not closed:
                    days = self.earning_days(since)
                    waiting = one_time_cards.waiting(self.collector, 'earn_more_card', self.now())
            except Exception:
                return quiet  # optional: never in the way of the dashboard
            return {
                'schema': 1,
                'available': True,
                'earningDays': min(days, EARNING_DAYS),
                'waiting': waiting,
                'closed': closed,
            }

    def turn_on(self):
        """Manager on (now, or at this Mac's next serve) and Keep my model loaded on, through
        the same paths setup's ticked lines use. Best-effort: each stays one tick away in
        Control → Now if it can't be done now."""
        c = self.collector
        try:
            c.setup_manager_choice(True, again=True)
        except Exception:
            log.exception('Earn more: Manager on failed')
        o = getattr(c, 'optimizer', None)
        keep = getattr(o, 'keep_loaded', None) if o is not None else None
        if keep is None:
            return  # the public build: no such setting
        data = {'action': 'keep-loaded', 'requestId': str(uuid.uuid4()), 'enabled': True}
        control = getattr(o, 'automatic_control', None)
        try:
            if control is not None:
                control.action(data, 'mac')  # exactly the card's toggle
            else:
                keep.action(data, 'mac')
        except ValueError as error:
            log.warning('Earn more: Keep my model loaded not changed (%s)', error)
        except Exception:
            log.exception('Earn more: Keep my model loaded failed')

    def action(self, data, preview=False):
        if preview or not self.enabled:
            raise PermissionError('The earn-more card is off in setup preview.')
        if type(data) is not dict or set(data) != {'action'} or data['action'] not in ACTIONS:
            raise ValueError('Choose a valid earn-more card action.')
        with self.lock:
            if not self.available:
                raise RuntimeError('The earn-more card choice is unavailable.')
            first = not self.state['closed']
            if first:
                next_state = copy.deepcopy(self.state)
                next_state.update(closed=True, closedBy=data['action'], closedAt=self.now())
                self.collector.history.cache(KEY, next_state)
                self.state = next_state
        # The first choice is kept; only a first Turn on turns anything on.
        if first and data['action'] == 'turn-on':
            self.turn_on()
        return self.status(preview)
