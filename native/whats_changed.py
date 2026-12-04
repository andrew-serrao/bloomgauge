"""Which "What's changed" notes this Mac has dismissed, shared by the Mac and phone views.

Stored in the history cache, so a note closed on the phone stays closed on the Mac.
`returning` is first decided the first time a version with this module runs: a Mac that
had already finished setup (or had run the optimizer) was using an earlier version, so
it gets the note; a brand-new install does not, because the first-On explainer covers it.
A new install becomes returning once it runs a newer version than the one it finished
setup on, so it gets the card from its first update on (beta 53).
"""

import copy
import math
import re
import threading
import time

from setup import installed_version

KEY = 'whats-changed-v1'
NOTE = re.compile(r'[a-z0-9][a-z0-9.-]{0,63}')
SEEN_LIMIT = 16
VERSION = re.compile(r'\d{1,3}\.\d{1,3}\.\d{1,4}')  # release_notes.VERSION
# Setup saves its version (setup-v1 completedVersion) from 1.36.64 on; a setup finished
# without one was finished on this version or an earlier one.
UNRECORDED_SETUP = (1, 36, 63)


def version_key(value):
    """(1, 36, 72) for an app version; None for 'development', 'unknown' or anything else."""
    if type(value) is str and VERSION.fullmatch(value):
        return tuple(int(part) for part in value.split('.'))
    return None


def valid(state):
    return (
        type(state) is dict
        and state.get('schema') == 1
        and type(state.get('returning')) is bool
        and type(state.get('firstSeenAt')) in (int, float)
        and math.isfinite(state['firstSeenAt'])
        and type(state.get('seen')) is list
        and len(state['seen']) <= SEEN_LIMIT
        and all(type(item) is str and NOTE.fullmatch(item) for item in state['seen'])
    )


class WhatsChanged:
    def __init__(self, collector, enabled=True, now=time.time, version=installed_version):
        """`version()`: the app version now running (the bundle's own)."""
        self.collector, self.enabled, self.now = collector, enabled, now
        self.lock = threading.RLock()
        self.state = None
        self.available = False
        # The version this Mac finished setup on, when setup saved one (the page skips a card
        # whose changes were already in it); None for older installs.
        self.setup_version = None
        if not enabled:
            return
        try:
            saved = collector.history.cache(KEY)
            if saved is None:
                saved = {
                    'schema': 1,
                    'returning': self.earlier_use(),
                    'firstSeenAt': now(),
                    'seen': [],
                }
                collector.history.cache(KEY, saved)
            elif not valid(saved):
                raise ValueError('Invalid saved note state.')
            self.state = saved
            self.available = True
        except Exception:
            # The page falls back to this browser's own memory of dismissed notes.
            self.state = None
            return
        try:
            setup = collector.history.cache('setup-v1') or {}
            if version_key(setup.get('completedVersion')):
                self.setup_version = setup['completedVersion']
            if not saved['returning'] and self.updated_since_setup(setup, version()):
                # Saved, so the answer holds on a later downgrade and Guardian's one-time
                # notice (guardian_modes.update_notice) reads the same one.
                saved = {**saved, 'returning': True}
                collector.history.cache(KEY, saved)
                self.state = saved
        except Exception:
            pass  # Decided again at the next launch; the dismissed notes still work.

    @staticmethod
    def updated_since_setup(setup, version):
        """This Mac finished setup on an earlier version than `version`. An update before
        setup is finished doesn't count: the setup screen is still its first look."""
        running = version_key(version)
        if running is None or setup.get('completed') is not True:
            return False
        if 'completedVersion' not in setup:
            return running > UNRECORDED_SETUP
        since = version_key(setup['completedVersion'])
        # A setup version that couldn't be read (a source run, a damaged Info.plist) is
        # treated as earlier, so the Mac isn't left out for good.
        return since is None or running > since

    def earlier_use(self):
        try:
            if (self.collector.history.cache('setup-v1') or {}).get('completed') is True:
                return True
        except Exception:
            pass
        try:
            with self.collector.optimizer.lock:
                started = self.collector.optimizer.state.get('startedAt')
            return type(started) in (int, float) and math.isfinite(started) and started > 0
        except Exception:
            return False

    def status(self, preview=False):
        with self.lock:
            if preview or not self.available or self.state is None:
                return {
                    'schema': 1,
                    'available': False,
                    'returning': None,
                    'seen': [],
                    'setupVersion': None,
                }
            return {
                'schema': 1,
                'available': True,
                'returning': self.state['returning'],
                'seen': list(self.state['seen']),
                'setupVersion': self.setup_version,
            }

    def action(self, data, preview=False):
        if preview or not self.enabled:
            raise PermissionError('Notes are read-only in setup preview.')
        if (
            type(data) is not dict
            or set(data) != {'action', 'id'}
            or data.get('action') != 'seen'
            or type(data.get('id')) is not str
            or not NOTE.fullmatch(data['id'])
        ):
            raise ValueError('Choose a valid note.')
        with self.lock:
            if not self.available or self.state is None:
                raise RuntimeError('Note preferences are unavailable.')
            next_state = copy.deepcopy(self.state)
            if data['id'] not in next_state['seen']:
                next_state['seen'] = (next_state['seen'] + [data['id']])[-SEEN_LIMIT:]
                self.collector.history.cache(KEY, next_state)
                self.state = next_state
        return self.status()
