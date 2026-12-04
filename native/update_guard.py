"""Brief, native-only update reservations; never persist or alter a model plan.

The optimizer lock serializes reservations with every worker admission. Existing
work must finish before an update; a reservation prevents a new worker appearing
between the updater's readiness check and collector termination. Lost/cancelled
requests expire so a failed update cannot leave automation inhibited.

An automatic (silent) install also waits out work that survives a relaunch but
should not be cut short by one: a manager excursion (big-model trial), and a manager
recovery or pending manual pick. ('trial', the legacy demand trial's code before beta 58,
stays in REFUSALS: Updates.swift keeps the same list.)
Updates.swift drops these soft holds after an update has waited a day, so a
stuck state can never keep a Mac on an old version forever.

NativeUpdateState keeps what the app last said about its own update (the same route's
"state" action), so a problem report can say why an update hasn't installed, and hands the
app the phone's Install now in its reply (update_remote.py asks; Install Update Now on the Mac
does the rest, hard holds and all).
"""

import math
import threading
import time
import uuid

# The app's own update state (Updates.swift bloomUpdateStateBody), for problem reports.
# Sparkle's statuses as the app names them (lib/update-status.ts).
UPDATE_STATUSES = frozenset(
    {
        'idle',
        'checking',
        'update-available',
        'up-to-date',
        'error',
        'blocked',
        'ready-to-install',
        'installing',
    }
)
# Why a quiet install didn't go ahead: UpdateBlocked's reasons below, then the app's own
# (Updates.swift bloomQuietRefusalCodes, the same list).
REFUSALS = frozenset(
    {
        'collector-stopping',
        'model-switch',
        'model-warmup',
        'queued-switch',
        'provider-command',
        'excursion',
        'manager-recovery',
        'trial',
        'update-in-progress',
        'reservation-expired',
        'no-answer',
        'confirm-failed',
        'installer-silent',
        'collector-slow',
        'other',
    }
)
# Where the app runs from (Updates.swift BloomAppLocation).
LOCATIONS = frozenset({'applications', 'disk-image', 'temporary', 'elsewhere'})
# What holds a waiting update back by the app's own rules (Updates.swift BloomQuietRule):
# an install, quit or probe under way; an open sheet (first day only); the download settling;
# BloomGauge just launched; the person not away (first day only). 'front' is no longer sent.
BLOCKING_RULES = frozenset({'launch', 'settle', 'idle', 'front', 'sheet', 'busy', 'none'})
MAX_REFUSALS = 100_000
MAX_WAITING_HOURS = 9999
# A phone's Install now waits this long for the app's next state (sent once a minute while an
# update waits), then lapses.
INSTALL_REQUEST_SECONDS = 180
# The app's statuses while a downloaded update waits on this Mac ('blocked': a person's
# install the safety check refused; the update still waits).
WAITING_STATUSES = frozenset({'ready-to-install', 'blocked'})


class UpdateBlocked(ValueError):
    def __init__(self, reason, detail):
        super().__init__(detail)
        self.reason = reason


class UpdateGuard:
    PREPARE_SECONDS = 60
    COMMIT_SECONDS = 30

    def __init__(self, optimizer, clock=time.monotonic):
        self.optimizer, self.clock = optimizer, clock
        self.lease = self.request_id = None
        self.deadline = 0
        self.committed = False
        self.automatic = False

    def active(self):
        # All callers use the same reentrant optimizer lock, including admission.
        with self.optimizer.lock:
            if self.lease and self.clock() >= self.deadline:
                self.lease = self.request_id = None
                self.deadline = 0
                self.committed = False
                self.automatic = False
            return self.lease is not None

    def require_available(self):
        if self.active():
            raise ValueError(
                'BloomGauge is preparing an update. Try this model change again after it finishes or is cancelled.'
            )

    def _busy(self):
        o = self.optimizer
        if o.stop.is_set():
            raise UpdateBlocked(
                'collector-stopping',
                'BloomGauge is already closing. Wait for it to reopen before updating.',
            )
        if o.state.get('pending') or o.worker and o.worker.is_alive():
            raise UpdateBlocked(
                'model-switch',
                'A model switch is in progress. Let it finish, then try the update again.',
            )
        if o.warmup_worker and o.warmup_worker.is_alive():
            raise UpdateBlocked(
                'model-warmup',
                'BloomGauge is checking model readiness. Let it finish, then try the update again.',
            )
        if o.state.get('requestedModel'):
            raise UpdateBlocked(
                'queued-switch',
                'A model switch is queued. Let it finish or cancel it before updating.',
            )
        if o.command_lock.locked():
            raise UpdateBlocked(
                'provider-command',
                'BloomGauge is finishing a provider operation. Try the update again shortly.',
            )

    def hard_holds(self):
        """Raises UpdateBlocked (plain words) when an install couldn't go ahead right now: the
        hard holds, or another update's reservation. Reserves nothing (the phone's Install now
        asks first; the Mac's own safety check still decides at restart)."""
        with self.optimizer.lock:
            if self.active():
                raise UpdateBlocked(
                    'update-in-progress',
                    'Another update check is already in progress. Try again shortly.',
                )
            self._busy()

    def _soft_holds(self):
        """Work an automatic install waits for; a person choosing Install does not."""
        o = self.optimizer
        m = o.state.get('manager') or {}
        if not isinstance(m, dict):
            m = {}
        if (m.get('excursion') or {}).get('target'):
            raise UpdateBlocked(
                'excursion',
                'BloomGauge is trying a bigger model. The update installs after the trial ends.',
            )
        takeover = m.get('takeover') and o.state.get('mode') == 'demand'  # waiting for its start
        if m.get('recovery') or m.get('resume') or takeover:
            raise UpdateBlocked(
                'manager-recovery',
                'BloomGauge is settling a model change. The update installs after it finishes.',
            )

    @staticmethod
    def _id(value):
        if not isinstance(value, str) or len(value) != 36:
            raise ValueError('Invalid update request.')
        try:
            if str(uuid.UUID(value)) != value:
                raise ValueError()
        except (ValueError, AttributeError):
            raise ValueError('Invalid update request.') from None
        return value

    def action(self, data):
        if type(data) is not dict:
            raise ValueError('Invalid update request.')
        action = data.get('action')
        field = 'requestId' if action == 'prepare' else 'lease'
        keys = {'action', field}
        # Only prepare may carry automatic, and only as an explicit true.
        automatic = action == 'prepare' and 'automatic' in data
        if automatic:
            keys.add('automatic')
            if data['automatic'] is not True:
                raise ValueError('Invalid update request.')
        if action not in ('prepare', 'commit', 'release') or set(data) != keys:
            raise ValueError('Invalid update request.')
        identifier = self._id(data[field])
        with self.optimizer.lock:
            held = self.active()
            if action == 'release':
                released = bool(held and identifier == self.lease)
                if released:
                    self.lease = self.request_id = None
                    self.deadline = 0
                    self.committed = False
                    self.automatic = False
                return {'released': released}
            if action == 'prepare':
                if held and identifier != self.request_id:
                    raise UpdateBlocked(
                        'update-in-progress',
                        'Another update check is already in progress. Try again shortly.',
                    )
                if held and automatic != self.automatic:
                    raise ValueError('Invalid update request.')
                self._busy()
                if automatic:
                    self._soft_holds()
                if not held:
                    self.lease, self.request_id = str(uuid.uuid4()), identifier
                    self.deadline = self.clock() + self.PREPARE_SECONDS
                    self.committed = False
                    self.automatic = automatic
                # Retried replies do not prolong a reservation indefinitely.
                return {
                    'ready': True,
                    'lease': self.lease,
                    'expiresInSeconds': max(0, self.deadline - self.clock()),
                }
            if not held or identifier != self.lease:
                raise UpdateBlocked(
                    'reservation-expired',
                    'The update readiness check expired. Try the update again.',
                )
            self._busy()
            if self.automatic:
                self._soft_holds()
            if not self.committed:
                self.deadline = self.clock() + self.COMMIT_SECONDS
                self.committed = True
            return {
                'ready': True,
                'lease': self.lease,
                'expiresInSeconds': max(0, self.deadline - self.clock()),
            }


class NativeUpdateState:
    """What the Mac app last said about its own update: Sparkle's status, Update automatically
    on or off, since when a downloaded update has waited, why it last didn't install quietly
    and how often, where the app runs from, when Sparkle last checked and which of the app's
    rules holds a waiting update. The app sends it on every change, once a minute while an
    update waits, and whenever this collector starts. Memory only: it leaves the Mac only
    inside a problem report the person reviews (support_reports.update_field, timing_field).

    The phone's Install now (ask_install) is kept here until the app's next state, whose reply
    carries it once ({'installNow': true}); the app then runs Install Update Now."""

    KEYS = frozenset(
        {
            'action',
            'status',
            'automatic',
            'waitingSince',
            'lastRefusal',
            'refusals',
            'location',
            'lastCheck',
            'blockingRule',
        }
    )

    def __init__(self, clock=time.time):
        self.clock = clock
        self.lock = threading.Lock()
        self.state = None
        self.install_asked = None  # when the phone asked (clock), until handed over or lapsed

    def _time(self, value):
        return value is None or (
            type(value) in (int, float)
            and math.isfinite(value)
            and 0 < value <= self.clock() + 300
        )

    def receive(self, data):
        if type(data) is not dict or set(data) != self.KEYS or data['action'] != 'state':
            raise ValueError('Invalid update request.')
        since, refusal, refusals = data['waitingSince'], data['lastRefusal'], data['refusals']
        rule = data['blockingRule']
        if (
            data['status'] not in UPDATE_STATUSES
            or type(data['automatic']) is not bool
            or data['location'] not in LOCATIONS
            or not (refusal is None or (type(refusal) is str and refusal in REFUSALS))
            or type(refusals) is not int
            or not 0 <= refusals <= MAX_REFUSALS
            or not (rule is None or (type(rule) is str and rule in BLOCKING_RULES))
        ):
            raise ValueError('Invalid update request.')
        if not self._time(since) or not self._time(data['lastCheck']):
            raise ValueError('Invalid update request.')
        with self.lock:
            self.state = {
                'status': data['status'],
                'automatic': data['automatic'],
                'waitingSince': since,
                'lastRefusal': refusal,
                'refusals': refusals,
                'location': data['location'],
                'lastCheck': data['lastCheck'],
                'blockingRule': rule,
            }
            # The phone's Install now goes to the app once, while an update still waits.
            install = self._asked() and self._waiting(self.state)
            self.install_asked = None if install or not self._waiting(self.state) else self.install_asked
        return {'ok': True, 'installNow': True} if install else {'ok': True}

    @staticmethod
    def _waiting(state):
        return (
            state is not None
            and state['status'] in WAITING_STATUSES
            and state['waitingSince'] is not None
        )

    def _asked(self):
        """A phone's Install now that hasn't lapsed (the caller holds the lock)."""
        asked = self.install_asked
        if asked is not None and not 0 <= self.clock() - asked <= INSTALL_REQUEST_SECONDS:
            self.install_asked = asked = None
        return asked is not None

    def waiting(self):
        """A downloaded update waits on this Mac, by the app's last word."""
        with self.lock:
            return self._waiting(self.state)

    def ask_install(self, guard):
        """The phone's Install now. Refused (UpdateBlocked, plain words) by the same hard holds
        as the Mac's own safety check, which still decides when the app restarts. False when
        no update waits. Asking again only renews the request."""
        if not self.waiting():
            return False
        guard.hard_holds()
        with self.lock:
            if not self._waiting(self.state):
                return False
            self.install_asked = self.clock()
        return True

    def phone_view(self, remote, now=None):
        """GET /api/update/install: whether an update waits on this Mac, the app's status, how
        long it has waited and whether the phone's Install now is on its way. No version."""
        with self.lock:
            state = self.state
            asked = self._asked()
        now = self.clock() if now is None else now
        waiting = self._waiting(state)
        since = state['waitingSince'] if state else None
        return {
            'remote': bool(remote),
            'waiting': waiting,
            'status': state['status'] if state else None,
            'waitingHours': (
                min(MAX_WAITING_HOURS, max(0, int((now - since) // 3600)))
                if waiting
                else None
            ),
            'asked': asked,
        }

    def report_field(self, now=None):
        """The problem report's updateState, or None before the app has said anything (an app
        without updates, or a collector it hasn't reached yet). Hours waiting, rounded down."""
        with self.lock:
            state = self.state
        if state is None:
            return None
        now = self.clock() if now is None else now
        since = state['waitingSince']
        hours = (
            None
            if since is None
            else min(MAX_WAITING_HOURS, max(0, int((now - since) // 3600)))
        )
        return {
            'status': state['status'],
            'automatic': state['automatic'],
            'waitingHours': hours,
            'lastRefusal': state['lastRefusal'] or 'none',
            'refusals': state['refusals'],
            'location': state['location'],
        }

    def timing_field(self, now=None):
        """The problem report's updateTiming, or None before the app has said anything: whole
        hours since Sparkle last checked (None: never) and the app's rule holding a waiting
        update ('none' when nothing waits or nothing holds it)."""
        with self.lock:
            state = self.state
        if state is None:
            return None
        now = self.clock() if now is None else now
        last = state['lastCheck']
        return {
            'hoursSinceCheck': (
                None
                if last is None
                else min(MAX_WAITING_HOURS, max(0, int((now - last) // 3600)))
            ),
            'blockingRule': state['blockingRule'] or 'none',
        }
