"""The "Finish setting up Darkbloom" card: what this Mac still needs before it can earn.

Read-only, from what the collector already reads:
- installed: ~/.darkbloom/bin/darkbloom is executable (the path every provider command uses);
- signed in: ~/.darkbloom/auth_token exists. Existence only: this module never opens it;
- model downloaded: a row in the list the optimizer reads with `darkbloom models list --json`,
  or a model Darkbloom is serving now;
- started: daemon-state.json is fresh (Darkbloom is running);
- approved: Darkbloom's coordinator lets this Mac serve (serving_trust.daemon_authorized).

The card also names the model its download-and-start step means, so the step needs no choice
(and no command: users never get Terminal or darkbloom commands, Andrew Oct 1). That pick is
darkbloom_setup.pick_order()'s default, the one rule in-app setup uses too (passed in as
`pick`): a fitting model already on disk, then Macs like this one, then
gemma-4-26b-qat-4bit unless another model has a better typical day on 3 or more days.

On the Mac, in-app setup (darkbloom_setup.py) does the work after one consent, and the Overview
shows its "Getting ready" steps. This checklist is for a Darkbloom that setup leaves alone
(installed, but not signed the way BloomGauge expects) and for the phone view.

The card shows until this Mac is first seen serving (started and approved), then leaves for
good: a Mac that stops later is the "Why not earning?" screen's job, not setup's. A Mac that
finished BloomGauge setup, with Darkbloom installed and signed in, before this card existed
counts as set up already, so a pause or a restart never brings the card back.
"""

import math
import os
import pathlib
import platform
import threading

from serving_trust import daemon_authorized

KEY = 'darkbloom-card-v1'
STEPS = ('installed', 'signedIn', 'modelDownloaded', 'started', 'approved')
# While the card shows, the model pick's catalog and evidence are read this often.
CATALOG_REFRESH_SECONDS = 6 * 3600
CATALOG_RETRY_SECONDS = 600
IDLE_SECONDS = 3600


def valid(state):
    served = state.get('servedAt') if type(state) is dict else None
    return (
        type(state) is dict
        and state.get('schema') == 1
        and (served is None or (type(served) in (int, float) and math.isfinite(served)))
    )


def downloaded(rows):
    """A model with files on disk, from `darkbloom models list --json` rows."""
    return any(
        isinstance(row, dict)
        and isinstance(row.get('id'), str)
        and row['id']
        and type(row.get('size_bytes')) in (int, float)
        and math.isfinite(row['size_bytes'])
        and row['size_bytes'] > 0
        for row in rows or ()
    )


def steps(installed, signed_in, rows, daemon, online):
    """The five ticks. Later steps imply earlier ones only where they must: a serving model is
    on disk and Darkbloom is installed, but a Mac can run unlinked, so signing in is its own."""
    daemon = daemon if isinstance(daemon, dict) else {}
    started = bool(online)
    approved = started and daemon_authorized(daemon)
    serving_model = started and isinstance(daemon.get('current_model'), str) and bool(
        daemon['current_model']
    )
    return {
        'installed': bool(installed) or started,
        'signedIn': bool(signed_in),
        'modelDownloaded': downloaded(rows) or serving_model,
        'started': started,
        'approved': approved,
    }


class DarkbloomCard:
    def __init__(self, history, home, now, pick=None):
        self.h, self.home = history, pathlib.Path(home)
        # pick(rows) -> {'id', 'name', 'sizeGB', 'downloaded'} or None (pick_order's default).
        self.pick = pick or (lambda rows: None)
        self.lock = threading.Lock()
        state = history.cache(KEY)
        if not valid(state):
            # First run of a version with this card: a Mac that already finished setup with
            # Darkbloom installed and signed in is set up; everyone else gets the card.
            setup = history.cache('setup-v1') or {}
            done = setup.get('completed') is True and self.installed() and self.signed_in()
            state = {'schema': 1, 'servedAt': now if done else None}
            history.cache(KEY, state)
        self.state = state
        # Below macOS 27 the card asks for a macOS update first (Andrew, Sep 30: no MDM path).
        self.mac_os = platform.mac_ver()[0] or None

    def installed(self):
        return os.access(self.home / '.darkbloom/bin/darkbloom', os.X_OK)

    def signed_in(self):
        # Existence only: the login itself is never read here.
        return (self.home / '.darkbloom/auth_token').is_file()

    def served(self):
        with self.lock:
            return self.state.get('servedAt') is not None

    def model_view(self, rows):
        try:
            return self.pick(rows)
        except Exception:
            return None  # the card still shows its steps

    def observe(self, daemon, online, rows, now):
        """The card's view for this snapshot; records the first time the Mac serves."""
        ticks = steps(self.installed(), self.signed_in(), rows, daemon, online)
        with self.lock:
            served = self.state.get('servedAt')
            if served is None and ticks['started'] and ticks['approved']:
                served = now
                state = {**self.state, 'servedAt': now}
                try:
                    self.h.cache(KEY, state)
                except Exception:
                    pass  # shown as served for this launch; saved on a later snapshot
                else:
                    self.state = state
        return {
            'show': served is None,
            'steps': ticks,
            'model': self.model_view(rows) if served is None else None,
            'macOS': self.mac_os,
        }
