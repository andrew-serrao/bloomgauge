"""Add another Mac, phase A (Andrew, Oct 1 2026: "OK to build "Add another Mac" Phase A, yes").

Getting BloomGauge onto the person's other Macs: an "Add another Mac" button on My Macs and in
More, and a one-time card on Overview, each opening a sheet with one static link to the
website's download section (Copy link, Share… and a QR code). The link carries no IDs and no
account or device details, and nothing here sends anything: the QR code is drawn on this Mac by
the bundled `qr` helper, as Phone access's is. Pairing the new Mac into My Macs (phase B) is not
part of this.

The card ("Have another Mac?") waits until this Mac has earned on at least three separate days
since setup finished (star_prompt.earning_days, the rule the GitHub star card used before it
moved to seven days of use), and "Add another Mac" or "Not now" closes it for good. That choice
is kept in the history cache, so it survives restarts and the Mac and phone views agree. It
never shows on the same day as another one-time card: it waits behind the anonymous usage data
ask and the GitHub star card (one_time_cards.py) while they can still show and for the rest of
the day one was closed; it is last in line. The page decides the rest
(lib/add-another-mac.ts): it waits while a problem or setup card is on Overview.

Local only: no network traffic, no counts and no notification.
"""

import math
import subprocess
import threading
import time

import one_time_cards
from star_prompt import EARNING_DAYS, RECHECK_SECONDS, earning_days

# The website's download section (the home page's #release anchor, "Download BloomGauge").
# Static on purpose: no query string, no IDs. lib/add-another-mac.ts and App.swift hold the same.
LINK = 'https://bloomgauge.io/#release'
KEY = 'add-another-mac-v1'
# 'add': the card's "Add another Mac" button (the sheet opened). 'dismiss': "Not now".
ACTIONS = ('add', 'dismiss')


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


def qr_png(helper, timeout=5):
    """The QR code for LINK as PNG bytes, from the bundled helper (native/qr.swift). Only LINK
    goes in, never anything from a request."""
    return subprocess.run(
        [str(helper), LINK], capture_output=True, timeout=timeout, check=True
    ).stdout


class AddAnotherMac:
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
                    raise ValueError('Invalid saved Add another Mac card state.')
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

    def earning_days(self, since):
        """The star card's count: separate days this Mac was paid since setup, at most 3."""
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
        self.days = earning_days(self.collector.optimizer.store, account, device, since)
        self.checked, self.scope = mono, scope
        return self.days

    def status(self, preview=False):
        quiet = {
            'schema': 1,
            'available': False,
            'setupComplete': False,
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
            finished, since, days, waiting = False, 0, 0, False
            try:
                finished, since = self.setup()
                if finished and not closed:
                    days = self.earning_days(since)
                    waiting = one_time_cards.waiting(self.collector, 'add_another_mac', self.now())
            except Exception:
                return quiet  # optional: never in the way of the dashboard
            return {
                'schema': 1,
                'available': True,
                'setupComplete': finished,
                'earningDays': min(days, EARNING_DAYS),
                'waiting': waiting,
                'closed': closed,
            }

    def action(self, data, preview=False):
        if preview or not self.enabled:
            raise PermissionError('The Add another Mac card is off in setup preview.')
        if type(data) is not dict or set(data) != {'action'} or data['action'] not in ACTIONS:
            raise ValueError('Choose a valid Add another Mac card action.')
        with self.lock:
            if not self.available:
                raise RuntimeError('The Add another Mac card choice is unavailable.')
            if not self.state['closed']:
                # The first choice is kept: a later dismiss doesn't change an "Add another Mac".
                next_state = {
                    **self.state,
                    'closed': True,
                    'closedBy': data['action'],
                    'closedAt': self.now(),
                }
                self.collector.history.cache(KEY, next_state)
                self.state = next_state
        return self.status(preview)
