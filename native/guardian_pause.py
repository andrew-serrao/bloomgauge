"""Pause on battery (Guardian, private): Darkbloom stops serving while the Mac runs on battery and
serves again when it is plugged in.

Off until the owner turns it on (Control, Pause on battery): nothing here runs without that action.
Then, once the Mac has been on battery for PAUSE_AFTER seconds, BloomGauge pauses Darkbloom, and
once power has been back for RESUME_AFTER seconds it resumes it. The same pause is there to tap
(Pause now, Resume now: the Control card, the phone) and to script (the Shortcuts folder, inbox()).

Two ways to pause, picked from what the running Darkbloom reports (method_of):

- 'hold': `darkbloom addon hold --lease-seconds LEASE_SECONDS` (Darkbloom's add-on hold, d-inference
  #1620, on main Oct 26; not in 0.10.3, which is why daemon-state is asked, never the version).
  Admission closes, the models unload, the provider stays connected (no restart, no new
  attestation, no minutes to the first paid job) and the coordinator stops routing to it.
  BloomGauge renews the lease every RENEW_SECONDS and resumes with `darkbloom addon release`.
  Fail-open: a BloomGauge that quits, or a release that keeps failing, leaves the lease to run out
  and Darkbloom serves again within LEASE_SECONDS. A hold an add-on placed is never released
  (`release` ends every hold): BloomGauge stops renewing its own and leaves the rest. It never
  sends --force.
- 'stop': `darkbloom stop`, and `darkbloom start` on the models that served when the pause began
  (restart_same, as Start in the model controls does; `darkbloom restart` as the second way) to
  resume. Darkbloom 0.10.3 has nothing lighter. A
  resume costs about two minutes before the first paid job (restart: ready ~61 s, first paid
  ~131 s, Oct 26), and a Darkbloom that is stopped stays stopped if nothing starts it, so the
  resume is the part that must never give up: the pause is saved before it is sent, an app that
  reopens finishes it, and a failed start is tried again with a longer wait each time and told to
  the owner, for as long as the Mac is on power. Open at Login keeps this working across a restart
  of the Mac.

The pause BloomGauge holds (memory['pause']) is what the rest of the app reads, through holds():
Optimizer._tick runs nothing that loads, switches or restarts while it stands, and the Guardian's
scope is 'stopped' with the pause's words (guardian_modes.decide `paused`), so no repair, restart
or reload fights it and the health ledger counts the minutes as paused, not dark.

Who may end a pause: the policy (power is back, the switch is off, a timed Pause now ran out), the
owner (Resume now: serves on battery until the power source changes), or someone else: a Darkbloom
started from outside while BloomGauge had it stopped, or a hold released from Terminal, ends the
pause and counts as Resume now. A provider that stops running under a hold ends it too (the
Guardian then repairs it as usual). Nothing here ever starts a Darkbloom the owner stopped
themselves: only a pause BloomGauge holds is resumed.
"""

import copy
import hashlib
import json
import logging
import os
import pathlib
import stat
import subprocess
import threading
import time
import uuid

import autopilot
import bloom_events
import manager
from model_combinations import members, selection_key
from model_readiness import session_key
from provider_reporting import admission_closed, state_fresh

log = logging.getLogger('bloom.guardian.pause')

KEY = 'guardian-pause-v1'  # history cache: request receipts, the pause BloomGauge holds
SETTING = 'batteryPause'  # the optimizer settings' key: {'enabled', 'at', 'source'}
REQUESTS_KEPT = 32
OPERATOR = 'operator'  # the add-on name of a hold placed from the command line
TICK_SECONDS = 5
POWER_FRESH = 10  # seconds: the telemetry helper writes every second
POWER_POLL = 15  # seconds between pmset reads when the helper has none
# After a pause ends, a model found unloaded is the pause's doing (it reads so in the reload).
UNLOAD_BLAME_SECONDS = 300
# Battery has to hold this long before BloomGauge pauses. A pause costs a model reload (a hold) or
# a restart of about two minutes (a stop), so a loose cable or a Mac carried to the next desk must
# not trigger one.
PAUSE_AFTER = {'hold': 60, 'stop': 120}
RESUME_AFTER = 10  # seconds of power before BloomGauge resumes
UNKNOWN_RESUME = 180  # a paused Mac whose power source can't be read serves again after this
LEASE_SECONDS = 120  # the hold's lease (Darkbloom allows 30 to 600)
RENEW_SECONDS = 40
HOLD_VERIFY_SECONDS = 30  # a hold or release that exited fine must show in daemon-state by then
CLI_SECONDS = 30  # `darkbloom addon ...` answers within 10 s of its own
RELEASE_TRIES = 3  # releases in a row before the lease is left to run out
HOLD_TRIES = 5  # holds that did not take before the pause is given up (Darkbloom keeps serving)
HOLD_DRAIN_SECONDS = 180  # a hold still draining after this long counts as held (the work ended)
COMMAND_WAIT = 30  # seconds to wait for another Darkbloom command to end before giving up a try
LAPSE_SLACK = 15  # seconds past the lease before a hold counts as run out
DOWN_SECONDS = 90  # a provider not running this long under a hold is down, not paused
# Waits between failed attempts of one step, the last one repeated. A start that fails costs
# nothing, so the wait stops growing at 8 minutes: a cause that clears is never more than one wait
# and a start (about 1 to 2 minutes) from earning, inside the keeps-earning gate's 10 minutes.
RETRY_SECONDS = (60, 120, 240, 480)  # the restart budget's own base, doubling
HOLD_RETRY_SECONDS = (5, 10, 20, 40)
ALERT_AFTER = 3  # failed starts in a row before the owner is told
STOP_TRIES = 3  # stops that did not take before the pause is given up (Darkbloom keeps serving)
STOP_VERIFY_SECONDS = 60  # a stop that exited fine must close or end the provider by then
START_VERIFY_SECONDS = 180  # a start that exited fine must show a new running session by then
USER_PAUSE_MAX = 24 * 3600  # Pause now ends by itself after a day at the latest
MAX_MINUTES = 24 * 60
NOTICE_KEEP_SECONDS = 6 * 3600
INBOX_MAX_AGE = 120  # seconds: an older file in the Shortcuts folder is ignored
INBOX_MAX_BYTES = 64
INBOX_NAME = 'Shortcuts'
STATUS_FILE = 'status.txt'

# The activity row when a stopped Darkbloom is started again; guardian_report.PAUSE_STARTS reads it
# (the start is BloomGauge's, or yours for Pause now) so the week's restarts name who made it.
RESUME_EVENT = {
    'battery': 'Starting Darkbloom again after the pause on battery.',
    'user': 'Starting Darkbloom again after your pause.',
}

# The activity row when the Guardian first sees the pause (guardian_modes.stops), the same at every
# stage of it; guardian_report.who_of reads 'on battery' to call it BloomGauge's.
LOG_TEXT = {
    'battery': {
        'hold': 'Paused on battery: Darkbloom stays connected and serves again when the Mac is plugged in.',
        'stop': 'Paused on battery: Darkbloom is stopped and starts again when the Mac is plugged in.',
    },
    'user': {
        'hold': 'Paused by you: Darkbloom stays connected until you resume.',
        'stop': 'Paused by you: Darkbloom is stopped until you resume.',
    },
}

# Why the Mac serves on battery with the switch on (memory['override']['why']).
OVERRIDE_TEXT = {
    'resume': 'Serving on battery because you resumed.',
    'started': 'Serving on battery because Darkbloom was started after the Mac went on battery.',
    'outside': 'Serving on battery because the pause was ended outside BloomGauge.',
    'failed': 'Serving on battery because BloomGauge could not pause Darkbloom.',
}

AFTER = {
    'hold': 'Darkbloom stays connected and serves again as soon as the Mac is plugged in.',
    'stop': (
        'Darkbloom is stopped and starts again when the Mac is plugged in. The first paid job '
        'comes about 2 minutes after that.'
    ),
}
# Your Pause now ends when you resume or its time is up, plugged in or not.
AFTER_USER = {
    'hold': 'Darkbloom stays connected.',
    'stop': 'Darkbloom is stopped. The first paid job comes about 2 minutes after it starts again.',
}

# What a model pick is told while a pause stands and Darkbloom is running (pick_refusal): the way
# out is in the sentence.
PICK_REFUSAL = {
    'battery': 'Paused on battery. Models can be picked again once the Mac is plugged in or you tap Resume now.',
    'user': 'Paused by you. Models can be picked again after you tap Resume now.',
    'addon': 'A Darkbloom add-on holds this Mac. Models can be picked again after it lets go.',
    'resuming': 'Darkbloom is serving again in a moment. Models can be picked again then.',
}

# What a pick that was still waiting for a quiet moment is told when the pause it held back is due
# (pick_in_the_way): the code that owns the waiting pick drops it and shows this.
PICK_CANCELLED = {
    'battery': 'Your model pick was cancelled: the Mac went on battery and Pause on battery is on. Models can be picked again once the Mac is plugged in or you tap Resume now.',
    'user': 'Your model pick was cancelled because you paused serving. Models can be picked again after you tap Resume now.',
}

# blocker(): why a pause that is due has not begun, when the cause is a change under way.
WAITING = 'Waiting for the change in progress to finish.'


def finite(v):
    return (
        isinstance(v, (int, float))
        and not isinstance(v, bool)
        and v == v
        and abs(v) != float('inf')
    )


def clock(at):
    return manager.clock(at)


def enabled(settings):
    """Pause on battery is on in these optimizer settings (off unless the owner turned it on)."""
    value = settings.get(SETTING) if isinstance(settings, dict) else None
    return isinstance(value, dict) and value.get('enabled') is True


def power_kind(source):
    """'battery' or 'ac' from the telemetry helper's powerSource, else None. A UPS counts as
    power: its owner didn't ask for a pause when the mains drop."""
    return {'Battery Power': 'battery', 'AC Power': 'ac', 'UPS Power': 'ac'}.get(source)


def session_of(raw):
    try:
        return session_key(raw) if raw else None
    except Exception:
        return None


# --- what daemon-state says (pure) ----------------------------------------------------------


def holds_of(raw):
    """The add-on holds daemon-state lists (`addon_hold.holds`), or None when this Darkbloom does
    not report them: an older provider has no hold to place."""
    block = raw.get('addon_hold') if isinstance(raw, dict) else None
    if not isinstance(block, dict):
        return None
    rows = block.get('holds')
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def method_of(raw):
    """'hold' when the running Darkbloom reports add-on holds, else 'stop'."""
    return 'hold' if holds_of(raw) is not None else 'stop'


def operator_hold(holds):
    return next((h for h in holds or () if h.get('addon') == OPERATOR), None)


def other_holds(holds):
    return [h for h in holds or () if h.get('addon') != OPERATOR]


# --- the policy (pure) ----------------------------------------------------------------------


def wanted(now, on, method, power, power_for, pause=None, user=None, override=None):
    """Who wants Darkbloom paused now: 'user' (Pause now, not run out), 'battery' (the switch is
    on, the Mac has been on battery long enough and no Resume now stands), else None. Pure.

    `method`: method_of (None: this Darkbloom can't be paused, so no new pause). `power`: 'battery',
    'ac' or None (unknown) and `power_for`: how long it has been so. `pause`: the pause BloomGauge
    holds; a battery pause continues without the debounce and ends only RESUME_AFTER seconds after
    power returns (UNKNOWN_RESUME when the source can't be read: a Mac that may not be on battery
    serves). `user`: {'until'}, `override`: {'power'} (Resume now on battery)."""
    if user and (user.get('until') is None or now < user['until']):
        return 'user'
    if not on:
        return None
    holding = bool(pause) and pause.get('by') == 'battery'
    if power == 'battery':
        if override and override.get('power') == 'battery':
            return None
        if holding or (method and power_for >= PAUSE_AFTER[method]):
            return 'battery'
        return None
    if holding and power_for < (RESUME_AFTER if power == 'ac' else UNKNOWN_RESUME):
        return 'battery'
    return None


def override_alive(override, on, power, power_for):
    """Resume now on battery stands until the power source changes (and has stayed changed for
    RESUME_AFTER seconds, so a flicker doesn't end it), or the switch is turned off."""
    if not override or not on:
        return False
    if power is not None and power != override.get('power') and power_for >= RESUME_AFTER:
        return False
    return True


def started_since(started, since):
    """The provider's session began after the power source took its present value: someone
    started it on purpose (by hand, or a relaunch), so it is not paused for this stretch."""
    return finite(started) and finite(since) and started > since


def retry_wait(tries, hold=False):
    waits = HOLD_RETRY_SECONDS if hold else RETRY_SECONDS
    return waits[min(max(tries, 1), len(waits)) - 1]


def short(text):
    """A CLI failure in words for the card: its first line, short."""
    lines = (text or '').strip().splitlines()
    first = lines[0].strip() if lines else ''
    return (first[:160] + '…') if len(first) > 160 else first


# --- the controller -------------------------------------------------------------------------


class PauseOnBattery:
    """Optimizer.pause_on_battery: decides every TICK_SECONDS (run), carries out each command on a
    worker thread (the optimizer's one command slot, o.worker), and answers the Control card
    (view, action) and the rest of the app (holds, scope_input)."""

    def __init__(self, optimizer, clock=None, pmset=True):
        self.o = optimizer
        self.now = clock or (lambda: time.time())  # looked up at each call: a test's clock applies
        self.pmset = pmset
        saved = optimizer.h.cache(KEY)
        saved = saved if isinstance(saved, dict) else {}
        requests = saved.get('requests') if isinstance(saved.get('requests'), list) else []
        notices = saved.get('notices') if isinstance(saved.get('notices'), list) else []
        pick = lambda name: saved.get(name) if isinstance(saved.get(name), dict) else None
        self.memory = {
            'requests': [r for r in requests if isinstance(r, dict) and r.get('id')][
                -REQUESTS_KEPT:
            ],
            'pause': pick('pause'),  # the pause BloomGauge holds (begin)
            'user': pick('user'),  # Pause now: {'at', 'until', 'source'}
            'override': pick('override'),  # Resume now on battery: {'power', 'at'}
            'last': pick('last'),  # how the last pause or resume ended: {'at', 'what', 'ok'}
            'notices': [n for n in notices if isinstance(n, dict)][-8:],
        }
        self.reading = None  # (power, at) from the telemetry helper (note_power)
        self.polled = (None, 0)  # (power, at) from pmset
        self.power_seen = None  # {'value', 'since'}
        self.worker = None
        self.outcome = None  # the finished worker's result, taken by the next tick
        self.hold_unsupported_until = 0
        self.addon_held = False  # an add-on's hold was in daemon-state at the last tick
        self.pick_by = None  # who wants a pause that only a waiting model pick holds back
        self.inbox_dir = self.make_inbox()
        self.status_written = None
        self.wake = threading.Event()

    # -- storage --

    def save(self):
        """Caller holds the optimizer's lock."""
        self.o.h.cache(KEY, copy.deepcopy(self.memory))

    def inbox(self):
        """The Shortcuts folder (next to the history), or None."""
        return self.inbox_dir

    def make_inbox(self):
        try:
            with self.o.h.lock:
                files = self.o.h.db.execute('PRAGMA database_list').fetchall()
            main = next((r[2] for r in files if r[1] == 'main' and r[2]), None)
            if not main:
                return None
            path = pathlib.Path(main).parent / INBOX_NAME
            path.mkdir(mode=0o700, exist_ok=True)
            return path
        except Exception:
            log.debug('No Shortcuts folder for pausing', exc_info=True)
            return None

    # -- readings --

    def note_power(self, source, at=None):
        """The telemetry helper's powerSource, every second (the collector)."""
        self.reading = (power_kind(source), self.now() if at is None else at)

    def power(self, now):
        """('battery' | 'ac' | None, seconds it has held). The helper's reading while it is fresh,
        else pmset (every POWER_POLL seconds). A new value starts the count again."""
        value = None
        reading = self.reading
        if reading and 0 <= now - reading[1] <= POWER_FRESH:
            value = reading[0]
        elif self.pmset:
            if now - self.polled[1] >= POWER_POLL or self.polled[1] > now:
                try:
                    on_ac = self.o.on_ac_power()
                except Exception:
                    on_ac = None
                self.polled = (None if on_ac is None else ('ac' if on_ac else 'battery'), now)
            value = self.polled[0]
        seen = self.power_seen
        if seen is None or seen['value'] != value:
            seen = self.power_seen = {'value': value, 'since': now}
        return value, now - seen['since']

    def facts(self, now):
        """One consistent look at the provider: daemon-state, whether it runs, what else is busy."""
        o = self.o
        with o.lock:
            raw = copy.deepcopy(o.raw) if isinstance(o.raw, dict) else {}
            busy = bool(
                o.state.get('pending')
                or o.state.get('requestedModel')
                or (o.worker and o.worker.is_alive())
                or (o.warmup_worker and o.warmup_worker.is_alive())
                or o.update_guard.active()
            )
            queued = bool(o.state.get('requestedModel') and not o.state.get('pending'))
            on = enabled(o.state)
            ids = self.ids()
        try:
            fresh = state_fresh(raw, now)
        except Exception:
            fresh = False
        return {
            'raw': raw,
            'running': bool(fresh),
            'busy': busy,
            'queued': queued,
            'on': on,
            'holds': holds_of(raw),
            **ids,
        }

    def ids(self):
        """{'account', 'device'} for the timeline. Caller may hold the optimizer's lock."""
        o = self.o
        with o.lock:
            live = o.live or {}
            return {
                'account': live.get('account') or o.state.get('account') or '',
                'device': live.get('device') or o.state.get('device') or '',
            }

    # -- the loop --

    def run(self):
        o = self.o
        while not o.stop.is_set():
            try:
                self.tick(self.now())
            except Exception:
                log.exception('Pause on battery failed')  # never fatal: the next tick looks again
            self.wake.wait(TICK_SECONDS)  # an action or a finished command wakes it early
            self.wake.clear()

    def tick(self, now):
        """One look: read the Shortcuts folder, decide, and start whatever step is due."""
        self.read_inbox(now)
        power, power_for = self.power(now)
        f = self.facts(now)
        others = bool(f['running'] and other_holds(f['holds']))
        with self.o.lock:
            if self.addon_held and not others:
                self.rearm()  # the add-on let go, and its hold unloaded every model
            self.addon_held = others
            self.take_outcome(now, f)
            self.housekeeping(now, f['on'], power, power_for)
            pause = copy.deepcopy(self.memory['pause'])
            user = copy.deepcopy(self.memory['user'])
            override = copy.deepcopy(self.memory['override'])
            method = self.method(f, pause)
            want = wanted(now, f['on'], method, power, power_for, pause, user, override)
            if pause and f['running'] and self.memory['pause']:
                self.memory['pause']['seen'] = now  # in memory only: lost with the app, harmlessly
        if pause is None:
            blocked = self.blocker(f) if want else None
            self.pick_by = want if blocked == WAITING and f['queued'] else None
            if want and not blocked and not self.adopt_start(now, f, want, power, power_for):
                self.begin(now, want, method, f)
        else:
            self.pick_by = None
            self.advance(now, f, pause, want)
        self.write_status(now, f)

    def method(self, f, pause):
        """How a pause would be made, or is being made (None: nothing runs to pause)."""
        if pause:
            return pause.get('how')
        if not f['running']:
            return None
        if f['holds'] is not None and self.now() >= self.hold_unsupported_until:
            return 'hold'
        return 'stop'

    def housekeeping(self, now, on, power, power_for):
        """Ends what has run out. Caller holds the optimizer's lock."""
        user = self.memory['user']
        if user and user.get('until') is not None and now >= user['until']:
            self.memory['user'] = None
            self.save()
        if self.memory['override'] and not override_alive(
            self.memory['override'], on, power, power_for
        ):
            self.memory['override'] = None
            self.save()

    # -- starting a pause --

    def blocker(self, f):
        """Why a pause can't start now (a sentence), or None. Most are waits, not states of the
        Mac: the next tick asks again."""
        if not f['running']:
            return 'Darkbloom isn’t running.'
        if autopilot.cant_take_commands(f['raw']):
            return 'This Darkbloom version can’t take commands from BloomGauge.'
        if f['holds'] and other_holds(f['holds']):
            return 'A Darkbloom add-on is holding the Mac already.'
        if f['busy']:
            return WAITING
        return None

    def adopt_start(self, now, f, want, power, power_for):
        """A provider that started after this battery stretch began was started on purpose: it
        serves until the power source changes (Resume now). True when that was decided here."""
        started = f['raw'].get('started_at')
        since = (self.power_seen or {}).get('since')
        if want != 'battery' or power != 'battery' or not started_since(started, since):
            return False
        with self.o.lock:
            self.memory['override'] = {'power': 'battery', 'at': now, 'why': 'started'}
            self.save()
        return True

    def begin(self, now, by, method, f):
        """Save the pause, then send it. Saved first: an app that quits in the middle of a stop
        finds the record and finishes the resume."""
        raw = f['raw']
        pause = {
            'by': by,
            'how': method,
            'since': now,
            'seen': now,
            'stage': 'pausing',
            'session': session_of(raw),
            'model': selection_key(raw.get('advertised_models')),
            'tries': 0,
            'next': now,
            'sent': None,
            'error': None,
            'confirmedAt': None,
            'renewedAt': None,
            'leaseUntil': None,
            'told': False,
        }
        with self.o.lock:
            self.memory['pause'] = pause
            self.save()
        self.event(
            now,
            f,
            'Pausing Darkbloom%s.' % (' (on battery)' if by == 'battery' else ' (you asked)'),
        )
        self.advance(now, f, copy.deepcopy(pause), by)

    # -- stepping a pause that stands --

    def advance(self, now, f, pause, want):
        """What the pause BloomGauge holds needs next. A command already running is only watched."""
        if self.running_worker():
            return
        if pause['stage'] == 'resuming':
            return self.advance_resume(now, f, pause)
        if not want:
            return self.to_resume(now, f, pause)
        if want != pause['by']:
            with self.o.lock:  # the owner's Pause now ran out on battery, or the reverse
                if self.memory['pause']:
                    self.memory['pause']['by'] = want
                    self.save()
        if pause['how'] == 'stop':
            self.advance_stop(now, f, pause)
        else:
            self.advance_hold(now, f, pause)

    def to_resume(self, now, f, pause):
        with self.o.lock:
            if not self.memory['pause']:
                return
            self.memory['pause'].update(stage='resuming', tries=0, next=now, sent=None, error=None)
            self.save()
            pause = copy.deepcopy(self.memory['pause'])
        self.event(now, f, 'Resuming Darkbloom.')
        self.advance_resume(now, f, pause)

    def advance_resume(self, now, f, pause):
        if self.served_again(now, f, pause):
            self.finish(now, f, pause)
        elif pause['how'] == 'hold' and other_holds(f['holds']):
            return  # an add-on holds the Mac too: `release` would end its hold, so BloomGauge's own runs out
        elif pause.get('sent'):
            if now >= pause['next']:  # the command exited fine, and nothing came up in time
                with self.o.lock:
                    self.failed_resume(now, 'Darkbloom did not come back up after the start.')
                    self.save()
        elif now >= pause['next']:
            self.start_worker('resume', now, pause, f['raw'])

    def advance_stop(self, now, f, pause):
        raw, stage = f['raw'], pause['stage']
        session = pause.get('session')
        if f['running'] and session and session_of(raw) != session:
            self.cancel(now, f, 'Darkbloom was started while paused, so the pause ended.')
            return
        if stage != 'pausing':
            return  # paused: nothing to do until it is wanted again
        if not f['running'] or admission_closed(raw):
            with self.o.lock:
                self.memory['pause'].update(stage='paused', confirmedAt=now, error=None)
                self.save()
            self.event(now, f, 'Paused. Darkbloom is stopped.')
        elif pause.get('sent'):
            if now - pause['sent'] >= STOP_VERIFY_SECONDS:  # it exited fine and kept serving
                with self.o.lock:
                    self.failed_stop(now, 'Darkbloom kept serving after the stop.')
                    self.save()
        elif now >= pause['next']:
            self.start_worker('stop', now, pause, raw)

    def advance_hold(self, now, f, pause):
        holds = f['holds']
        mine = operator_hold(holds)
        if f['running'] and holds is None:  # the provider no longer reports holds (downgraded)
            self.cancel(now, f, 'Darkbloom no longer supports holds, so the pause ended.')
            return
        if not f['running'] and now - (pause.get('seen') or pause['since']) > DOWN_SECONDS:
            self.cancel(now, f, 'Darkbloom stopped running, so the pause ended.', outside=False)
            return
        renewed = pause.get('renewedAt')
        lapsed = finite(pause.get('leaseUntil')) and now >= pause['leaseUntil']
        if mine and pause.get('tries'):
            with self.o.lock:  # it shows: the failures before it are over
                if self.memory['pause']:
                    self.memory['pause']['tries'] = 0
                    self.save()
        if pause['stage'] == 'pausing':
            if (
                mine
                and renewed
                and (mine.get('state') != 'draining' or now - pause['since'] > HOLD_DRAIN_SECONDS)
            ):
                with self.o.lock:
                    self.memory['pause'].update(
                        stage='paused', confirmedAt=now, error=None, tries=0
                    )
                    self.save()
                self.event(now, f, 'Paused. Darkbloom stays connected.')
                return
            if renewed and not mine and now - renewed > HOLD_VERIFY_SECONDS:
                with self.o.lock:  # the hold exited fine and daemon-state never showed it
                    self.memory['pause'].update(renewedAt=None, leaseUntil=None)
                    self.fail_hold(now, 'Darkbloom did not show the hold.')
                    self.save()
                return
        elif mine:
            if pause.get('placedAt') is not None:
                with self.o.lock:  # the hold put back shows
                    if self.memory['pause']:
                        self.memory['pause'].pop('placedAt', None)
        elif (
            f['running']
            and not lapsed
            and renewed
            and not (
                # A hold just put back after its lease ran out is not in this look's daemon-state
                # yet: without the wait, a Mac that slept on battery ended its own pause here
                # with "released outside BloomGauge" and served on battery (Nov 9).
                finite(pause.get('placedAt'))
                and pause['placedAt'] == renewed
                and now - renewed <= HOLD_VERIFY_SECONDS
            )
        ):
            # Released from outside before the lease could run out: the owner's Resume now.
            self.cancel(now, f, 'The hold was released outside BloomGauge, so the pause ended.')
            return
        if now - (renewed or 0) >= RENEW_SECONDS and now >= pause['next']:
            self.start_worker('hold', now, pause, f['raw'])

    def served_again(self, now, f, pause):
        """The resume took. A hold: BloomGauge's own is gone from daemon-state, or has run out
        (an add-on's hold is not BloomGauge's to end). A stop: Darkbloom runs a session other
        than the stopped one, or the very session it was asked to stop, which the stop never
        reached (the power came back first)."""
        if pause['how'] == 'hold':
            if f['running'] and f['holds'] is not None and operator_hold(f['holds']) is None:
                return True
            lease = pause.get('leaseUntil')
            return finite(lease) and now > lease + LAPSE_SLACK
        if not f['running']:
            return False
        raw = f['raw']
        lifecycle = raw.get('lifecycle')
        outcome = lifecycle.get('outcome') if isinstance(lifecycle, dict) else None
        if outcome not in (None, 'serving'):
            return False
        if session_of(raw) != pause.get('session'):
            return True
        return pause.get('confirmedAt') is None and not admission_closed(raw)

    def failed_resume(self, now, error):
        """A start or a release that did not take. Caller holds the optimizer's lock."""
        pause = self.memory['pause']
        pause.update(tries=pause.get('tries', 0) + 1, sent=None, error=error)
        pause['next'] = now + retry_wait(pause['tries'], pause['how'] == 'hold')
        if pause['tries'] >= ALERT_AFTER and not pause.get('told') and pause['how'] == 'stop':
            pause['told'] = True
            self.notice(
                now,
                'BloomGauge · Darkbloom did not start',
                'Darkbloom is paused and BloomGauge could not start it again (%s). It keeps '
                'trying. Open BloomGauge to start it yourself.'
                % (error.rstrip('.') or 'no reason given'),
            )

    def failed_stop(self, now, error):
        """A stop that did not take. After STOP_TRIES it is given up: Darkbloom keeps serving, and
        stays unpaused until the power source changes. Caller holds the optimizer's lock."""
        pause = self.memory['pause']
        pause.update(tries=pause.get('tries', 0) + 1, sent=None, error=error)
        pause['next'] = now + retry_wait(pause['tries'])
        if pause['tries'] >= STOP_TRIES:
            self.give_up(now, 'Darkbloom would not stop, so it keeps serving: %s' % error)

    def fail_hold(self, now, error):
        """A hold that did not take. Before it ever did, HOLD_TRIES of them give the pause up like
        a stop that would not take. Caller holds the optimizer's lock."""
        pause = self.memory['pause']
        pause.update(tries=pause.get('tries', 0) + 1, error=error)
        pause['next'] = now + retry_wait(pause['tries'], True)
        if pause['stage'] == 'pausing' and pause['tries'] >= HOLD_TRIES:
            self.give_up(now, 'Darkbloom would not pause, so it keeps serving: %s' % error)

    def give_up(self, now, text):
        """The pause could not be made: it is dropped, Darkbloom serves, and the same power source
        does not try again (Resume now) until it changes. Caller holds the optimizer's lock."""
        power = (self.power_seen or {}).get('value')
        self.memory['pause'] = None
        self.memory['user'] = None
        self.memory['override'] = {'power': power, 'at': now, 'why': 'failed'} if power else None
        self.memory['last'] = {'at': now, 'what': 'pause', 'ok': False, 'detail': text}
        self.rearm()
        self.event(now, self.ids(), text)

    def cancel(self, now, f, text, outside=True):
        """The pause is over because someone else ended it (`outside`): Resume now, for as long as
        the Mac stays on this power source, and the owner's Pause now with it. Else Darkbloom went
        away under a hold, which the Guardian repairs; Pause now stands."""
        power = (self.power_seen or {}).get('value')
        with self.o.lock:
            self.memory['pause'] = None
            if outside:
                self.memory['user'] = None
                self.memory['override'] = (
                    {'power': power, 'at': now, 'why': 'outside'} if power else None
                )
            self.memory['last'] = {'at': now, 'what': 'ended', 'ok': True, 'detail': text}
            self.rearm()
            self.save()
        self.event(now, f, text)

    def finish(self, now, f, pause):
        others = other_holds(f['holds'])
        text = (
            'Resumed. A Darkbloom add-on still holds the Mac.'
            if others
            else 'Resumed. Darkbloom is serving again.'
        )
        with self.o.lock:
            self.memory['pause'] = None
            self.memory['last'] = {'at': now, 'what': 'resumed', 'ok': True, 'detail': text}
            self.rearm()
            self.save()
        self.event(now, f, text)

    def rearm(self):
        """A hold unloaded every model, so the warm-up check on record no longer describes the Mac:
        the next tick checks again, and its local request loads the model (as after any new
        session). Caller holds the optimizer's lock."""
        self.o.warmup = {}

    def ended_lately(self, now=None):
        """True for UNLOAD_BLAME_SECONDS after a pause ended: a model that sits unloaded then was
        unloaded by the hold, not by Darkbloom's idle timeout. The manager's reload says so."""
        now = self.now() if now is None else now
        with self.o.lock:
            last = self.memory['last']
        return bool(
            last
            and last.get('what') in ('resumed', 'ended')
            and finite(last.get('at'))
            and 0 <= now - last['at'] <= UNLOAD_BLAME_SECONDS
        )

    # -- the worker --

    def running_worker(self):
        return bool(self.worker and self.worker.is_alive())

    def start_worker(self, op, now, pause, raw):
        """Run one command on o.worker (the optimizer's single command slot), unless something
        else holds it: then the next tick asks again."""
        o = self.o
        with o.lock:
            if (
                o.state.get('pending')
                or o.state.get('requestedModel')
                or (o.worker and o.worker.is_alive())
                or (o.warmup_worker and o.warmup_worker.is_alive())
                or o.update_guard.active()
            ):
                return False
            self.worker = o.worker = threading.Thread(
                target=self.work, args=(op, copy.deepcopy(pause), copy.deepcopy(raw)), daemon=True
            )
            if self.memory['pause']:
                # Until the outcome says more, so a slow command is never started twice.
                self.memory['pause']['next'] = now + 3600
            self.worker.start()
        return True

    def work(self, op, pause, raw):
        o = self.o
        outcome = {'op': op, 'ok': False, 'error': '', 'at': self.now()}
        try:
            if not o.command_lock.acquire(timeout=COMMAND_WAIT):
                outcome['error'] = 'Another Darkbloom command is still running.'
            else:
                try:
                    if o.stop.is_set():
                        outcome['error'] = 'BloomGauge was closing.'
                    else:
                        ok, error = getattr(self, 'do_' + op)(pause, raw)
                        outcome.update(ok=ok, error=error)
                finally:
                    o.command_lock.release()
        except Exception as error:
            log.exception('Pause on battery: %s failed', op)
            outcome['error'] = short(str(error)) or 'The command failed.'
        outcome['done'] = self.now()
        with self.o.lock:
            self.outcome = outcome
        self.wake.set()

    def take_outcome(self, now, f):
        """Apply a finished command's result to the pause. Caller holds the optimizer's lock."""
        outcome, self.outcome = self.outcome, None
        pause = self.memory['pause']
        if not outcome or not pause:
            return
        op, ok, error = outcome['op'], outcome['ok'], outcome.get('error') or ''
        done = outcome['done']
        if op == 'hold':
            if ok:  # `tries` starts over once daemon-state shows the hold (advance_hold)
                pause.update(
                    renewedAt=done, leaseUntil=done + LEASE_SECONDS,
                    next=done + RENEW_SECONDS, error=None,
                )  # fmt: skip
                # Placed, not renewed (the first hold, or one put back after its lease ran out,
                # e.g. a Mac asleep on battery): daemon-state as this look has it is from before
                # the command, so the hold gets HOLD_VERIFY_SECONDS to show (advance_hold).
                if operator_hold(f['holds']) is None:
                    pause['placedAt'] = done
            elif error == 'unsupported':
                self.hold_unsupported_until = now + 600
                if pause['stage'] == 'pausing':
                    self.memory['pause'] = None  # never held: the other way is tried next tick
            else:
                self.fail_hold(now, error)
        elif op == 'stop':
            if ok:
                pause.update(sent=done, error=None, next=done + STOP_VERIFY_SECONDS)
            else:
                self.failed_stop(now, error)
        elif op == 'resume':
            if ok:
                wait = HOLD_VERIFY_SECONDS if pause['how'] == 'hold' else START_VERIFY_SECONDS
                pause.update(sent=done, error=None, next=done + wait)
            else:
                self.failed_resume(now, error)
        self.save()

    # -- commands --

    def cli(self, argv, kind, why, timeout=CLI_SECONDS, quiet=False):
        """One `darkbloom` call: (True, '') or (False, a short reason). Its stderr is read for
        the reason only and dropped, as Optimizer.cli_refused does. `quiet`: the event log hears
        of it only when it fails (a hold's renewal, every RENEW_SECONDS for as long as the pause
        lasts)."""
        o = self.o
        started = time.monotonic()
        result = 'ok'
        try:
            o.runner(
                [str(o.binary), *argv],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=timeout,
                check=True,
            )
            return True, ''
        except subprocess.CalledProcessError as error:
            result = 'failed'
            stderr = getattr(error, 'stderr', None)
            if isinstance(stderr, bytes):
                stderr = stderr.decode('utf-8', 'replace')
            text = stderr[:2048] if isinstance(stderr, str) else ''
            error.stderr = error.output = None
            if 'does not serve add-on holds' in text:
                return False, 'unsupported'
            if 'stopping or switching' in text:
                return False, 'Darkbloom is stopping or switching models.'
            if 'machine lock' in text:
                return False, 'An add-on holds the machine lock.'
            if 'No running provider' in text:
                return False, 'Darkbloom isn’t running.'
            return False, short(text) or 'Darkbloom refused the command.'
        except subprocess.TimeoutExpired:
            result = 'timeout'
            return False, 'Darkbloom did not answer in time.'
        except OSError:
            result = 'failed'
            return False, 'The darkbloom command is missing.'
        finally:
            if not (quiet and result == 'ok'):
                bloom_events.emit(
                    'darkbloom.cmd', kind=kind, why=why, result=result,
                    seconds=time.monotonic() - started,
                )  # fmt: skip

    def why(self, pause):
        """The event log's reason (bloom_events.WHY) for a command of this pause."""
        return 'user-pause' if pause.get('by') == 'user' else 'battery-pause'

    def do_hold(self, pause, raw):
        """Place BloomGauge's hold, or renew it."""
        return self.cli(
            ['addon', 'hold', '--lease-seconds', str(LEASE_SECONDS)],
            'hold',
            self.why(pause),
            quiet=bool(pause.get('renewedAt')),
        )

    def do_release(self, pause, raw):
        """`darkbloom addon release`, up to RELEASE_TRIES times. It ends every hold, so while an
        add-on holds the Mac too nothing is sent: BloomGauge stops renewing its own, and the
        lease runs out. The same when it keeps failing."""
        if other_holds(holds_of(raw)):
            return True, ''
        error = ''
        for attempt in range(RELEASE_TRIES):
            ok, error = self.cli(['addon', 'release'], 'release', self.why(pause))
            if ok:
                return True, ''
            if attempt + 1 < RELEASE_TRIES and self.o.stop.wait(5):
                break
        return False, error

    def do_stop(self, pause, raw):
        """`darkbloom stop` as Stop in the model controls sends it (provider_control.run), recorded
        for the timeline and never refused by the restart budget: it isn't a restart."""
        from optimizer import DRAIN_SECONDS, graceful_drain
        from provider_control import STOP_SECONDS

        o = self.o
        model = selection_key(raw.get('advertised_models'))
        st = o.autopilot_state(raw, o.config_options())
        refused = autopilot.refusal(st, model_change=False)
        if refused is not None:
            return False, str(refused)
        with o.lock:
            o.warmup = {}
        o.guardian_check(
            'battery.pause', 'manual', 'Pause on battery.', target=model, raw=raw, record=True,
            action='stop',
        )  # fmt: skip
        admitted = o.admitted()
        with o.lock:
            before = copy.deepcopy(o.state.get('providerCommand'))
        o.note_command('stop', model)
        started = time.monotonic()
        result = 'ok'
        try:
            o.runner(
                [str(o.binary), 'stop'],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=DRAIN_SECONDS + STOP_SECONDS if graceful_drain(raw) else STOP_SECONDS,
                check=True,
            )
            return True, ''
        except subprocess.CalledProcessError as error:
            mapped = o.cli_refused(error, st, before, admitted)
            result = 'failed' if mapped is error else 'refused'
            return False, 'Darkbloom refused to stop.' if mapped is error else str(mapped)
        except subprocess.TimeoutExpired:
            # The drain outlasted the wait: Darkbloom takes no new work and stops when the request
            # ends. That is the pause; the ticks watch for the end of it.
            result = 'timeout'
            return True, ''
        finally:
            bloom_events.emit(
                'darkbloom.cmd', kind='stop', model=model, why=self.why(pause), result=result,
                seconds=time.monotonic() - started,
            )  # fmt: skip

    def do_resume(self, pause, raw):
        """The way back. A hold: release it. A stop: start Darkbloom as Start in the model controls
        does (restart_same), and on every second try `darkbloom restart` (restart_service): one way
        or the other, until it runs."""
        if pause['how'] == 'hold':
            return self.do_release(pause, raw)
        o = self.o
        try:
            v = o.provider_control.inspect()
        except Exception:
            v = None
        seen = (v or {}).get('raw')
        if v and v['status'] == 'running':
            runs_again = session_of(seen) != pause.get('session')
            never_stopped = pause.get('confirmedAt') is None and not admission_closed(seen or {})
            if runs_again or never_stopped:
                return True, ''  # nothing to start: a stop that never took needs no start
        model = v['model'] if v else None
        options = v['options'] if v else None
        environment = v['environment'] if v else None
        try:
            st = o.autopilot_state(seen, options)
        except Exception:
            st = None
        enrolled = bool(st and autopilot.blocks_models(st))
        with o.lock:
            o.warmup = {}
        self.event(
            self.now(), self.ids(), RESUME_EVENT.get(pause.get('by'), RESUME_EVENT['battery'])
        )
        # Not recorded in the restart budget: a manual start there resets its back-off and lifts
        # its quarantine, which only a person's start may do.
        # The models that served when the pause began, not the launch agent's --model: a pick or
        # the Manager's `darkbloom switch` leaves that flag behind (Oct 27: Qwen 3.5 9B served,
        # the launch agent still named Nemotron, and the resume started Nemotron). `darkbloom
        # restart` follows the launch agent too, so it is the second way back only once it names
        # the same models, or after three starts of them failed (earning on another model beats
        # not earning). Unreadable launch agent: `darkbloom restart`, which needs none of it.
        saved = pause.get('model')
        if members(saved) and v:  # without the launch agent's options a start can't be built
            target, tries = saved, pause.get('tries', 0)
            alternate = tries % 2 == 1 and (selection_key(members(model)) == saved or tries >= 3)
        else:
            target, alternate = model, pause.get('tries', 0) % 2 == 1
        try:
            if enrolled or not members(target) or alternate:
                o.restart_service(
                    'battery.resume',
                    'Pause on battery ended',
                    raw=seen,
                    options=options,
                    environment=environment,
                )
            else:
                o.restart_same(
                    target,
                    options,
                    environment,
                    'battery.resume',
                    'Pause on battery ended',
                    raw=seen,
                )
            return True, ''
        except ValueError as error:  # autopilot.REFUSED (Autopilot owns the Mac, a held lock) too
            return False, short(str(error)) or 'Darkbloom refused the start.'
        except subprocess.CalledProcessError:
            return False, 'Darkbloom refused to start.'
        except subprocess.TimeoutExpired:
            return False, 'Darkbloom did not finish starting in time.'

    # -- the timeline, the event log and the notices --

    def event(self, now, f, text):
        account, device = f.get('account'), f.get('device')
        if account and device:
            try:
                self.o.store.event(account, device, now, 'guardian', None, text)
            except Exception:
                log.exception('Pause on battery: timeline event failed')

    def notice(self, now, title, body):
        """Queue a Mac and phone notice (send_pending). Caller holds the optimizer's lock."""
        key = 'pause-' + hashlib.sha256(('%s|%d' % (title, int(now))).encode()).hexdigest()[:16]
        self.memory['notices'] = (
            self.memory['notices'] + [{'key': key, 'title': title, 'body': body, 'at': now}]
        )[-8:]

    def send_pending(self, account, device, push, now):
        """Hand queued notices to the 'problems' channel (collector.notification_loop)."""
        with self.o.lock:
            items = list(self.memory['notices'])
        done = []
        for item in items:
            if now - item.get('at', 0) > NOTICE_KEEP_SECONDS:
                done.append(item['key'])
                continue
            try:
                if push.enqueue_notice(account, item['key'], item['title'], item['body']) or (
                    push.has_event(account, item['key'])
                ):
                    done.append(item['key'])
            except Exception:
                log.exception('Pause on battery: notice failed')
        if done:
            with self.o.lock:
                self.memory['notices'] = [n for n in self.memory['notices'] if n['key'] not in done]
                self.save()

    # -- the rest of the app --

    def holds(self):
        """True while Darkbloom is held, by BloomGauge's own pause at any stage or by a Darkbloom
        add-on: the optimizer's tick runs nothing that loads, switches or restarts."""
        with self.o.lock:
            return self.memory['pause'] is not None or bool(self.foreign())

    def pick_refusal(self, now=None):
        """Why a model can't be picked on a running Darkbloom now (a sentence), else None. While
        a pause stands the optimizer's tick is off, and that tick carries a queued pick out: the
        pick would wait for the end of the pause and, queued, keep this controller's own commands
        (start_worker) from running, so a hold's lease would run out unrenewed. A stopped Darkbloom
        is not asked: a pick there is a Start, which ends the pause (advance_stop)."""
        now = self.now() if now is None else now
        with self.o.lock:
            pause = copy.deepcopy(self.memory['pause'])
        if pause:
            return PICK_REFUSAL['resuming' if pause['stage'] == 'resuming' else pause['by']]
        return PICK_REFUSAL['addon'] if self.foreign(now) else None

    def pick_in_the_way(self):
        """'battery' or 'user' while a pause is due and the only thing holding it back is a model
        pick that waits for a quiet moment (nothing has been sent for it), else None. The pause
        wins: the code that owns the waiting pick drops it and shows PICK_CANCELLED[by]. A pick
        that is already switching is never in the way: the pause waits for it (blocker). Without
        this a waiting pick delays the pause for as long as it waits, and keeps start_worker from
        running anything."""
        return self.pick_by

    def foreign(self, now=None):
        """The holds in daemon-state that are not BloomGauge's (an add-on's: the Darkbloom Sandbox
        takes the Mac's memory for its VMs): someone else holds Darkbloom, and a model loaded or
        a provider restarted now would fight them. Empty when the state file is stale."""
        now = self.now() if now is None else now
        with self.o.lock:
            raw = self.o.raw if isinstance(self.o.raw, dict) else {}
            try:
                fresh = bool(state_fresh(raw, now))
            except Exception:
                fresh = False
            return other_holds(holds_of(raw)) if fresh else []

    def scope_input(self, now=None):
        """The Guardian's `paused` input (guardian_modes.decide): {'reason', 'how', 'by', 'since'}
        while BloomGauge holds Darkbloom paused, else None."""
        now = self.now() if now is None else now
        with self.o.lock:
            pause = copy.deepcopy(self.memory['pause'])
            user = copy.deepcopy(self.memory['user'])
            others = self.foreign(now) if not pause else []
        if not pause:
            return self.addon_input(others)
        return {
            'reason': self.pause_text(pause, user),
            'log': LOG_TEXT[pause['by']][pause['how']],
            'how': pause['how'],
            'by': pause['by'],
            'since': pause['since'],
        }

    def addon_input(self, others):
        """The Guardian's `paused` input while only add-ons hold Darkbloom, else None."""
        if not others:
            return None
        names = ', '.join(sorted({str(h.get('addon') or 'unnamed') for h in others}))
        since = [h['since_ms'] / 1000 for h in others if finite(h.get('since_ms'))]
        # Darkbloom Sandbox (live Oct 30 2026) holds the Mac while one of its CI jobs runs.
        sandbox = 'sandbox' in names.lower()
        return {
            'reason': 'Darkbloom Sandbox is running a job on this Mac, so inference is paused. '
            'BloomGauge leaves Darkbloom alone until the job is done.'
            if sandbox
            else 'A Darkbloom add-on (%s) holds this Mac. BloomGauge leaves Darkbloom alone '
            'until it lets go.' % names,
            'log': 'Held by a Darkbloom add-on (%s): BloomGauge waits.' % names,
            'how': 'hold',
            'by': 'addon',
            'since': min(since) if since else None,
        }

    def pause_text(self, pause, user):
        if pause['stage'] == 'pausing':
            return (
                'Pausing Darkbloom.'
                if pause['how'] == 'hold'
                else 'Stopping Darkbloom. It finishes the work it accepted first.'
            )
        if pause['stage'] == 'resuming':
            if pause.get('error') and not self.running_worker():
                return '%s. BloomGauge tries again at %s.' % (
                    pause['error'].rstrip('.'), clock(pause['next']),
                )  # fmt: skip
            return 'Starting Darkbloom again.' if pause['how'] == 'stop' else 'Serving again.'
        head = ('Paused on battery' if pause['by'] == 'battery' else 'Paused by you') + (
            ' since %s.' % clock(pause['since'])
        )
        tail = AFTER[pause['how']]
        if pause['by'] == 'user':
            user = user or {}
            tail = (
                (
                    'Stays paused until you resume, or for a day at most.'
                    if user.get('open') or not finite(user.get('until'))
                    else 'Resumes by itself at %s.' % clock(user['until'])
                )
                + ' '
                + AFTER_USER[pause['how']]
            )
        return '%s %s' % (head, tail)

    def view(self, now=None):
        """The Control card (OptimizerControl view 'batteryPause')."""
        now = self.now() if now is None else now
        with self.o.lock:
            on = enabled(self.o.state)
            pause = copy.deepcopy(self.memory['pause'])
            user = copy.deepcopy(self.memory['user'])
            override = copy.deepcopy(self.memory['override'])
            last = copy.deepcopy(self.memory['last'])
            requests = list(self.memory['requests'])
            raw = copy.deepcopy(self.o.raw) if isinstance(self.o.raw, dict) else {}
            seen = dict(self.power_seen) if self.power_seen else {}
        power = seen.get('value')
        power_for = now - seen['since'] if seen else 0
        try:
            running = bool(state_fresh(raw, now))
        except Exception:
            running = False
        method = pause['how'] if pause else (method_of(raw) if running else None)
        blocker = None
        if not pause and (on or user):
            blocker = self.blocker(
                {'raw': raw, 'running': running, 'busy': False, 'holds': holds_of(raw)}
            )
        if pause:
            state, detail = pause['stage'], self.pause_text(pause, user)
        elif user and blocker:
            state, detail = 'waiting', 'Pause now is waiting. %s' % blocker
        elif not on:
            state, detail = 'off', 'Off. Darkbloom keeps serving when the Mac runs on battery.'
        elif override:
            state = 'ready'
            detail = '%s The pause comes back the next time the Mac goes from power to battery.' % (
                OVERRIDE_TEXT.get(override.get('why'), OVERRIDE_TEXT['resume'])
            )
        elif power == 'battery' and running and method and blocker:
            state, detail = 'ready', 'On battery. %s' % blocker
        elif power == 'battery' and running and method:
            state = 'ready'
            detail = (
                'On battery. BloomGauge pauses Darkbloom at %s unless the Mac is plugged in.'
                % clock(now + max(0, PAUSE_AFTER[method] - power_for))
            )
        else:
            state = 'ready'
            detail = 'On. Darkbloom serves while the Mac is plugged in and pauses on battery.'
        inbox = self.inbox()
        return {
            'enabled': on,
            'state': state,
            'by': pause['by'] if pause else None,
            'how': pause['how'] if pause else None,
            'method': method,
            'power': power,
            'since': pause['since'] if pause else None,
            'until': user.get('until') if user and pause and pause['by'] == 'user' else None,
            'detail': detail,
            'blocker': blocker,
            'failure': pause.get('error') if pause else None,
            'last': last if last and 0 <= now - last['at'] < 86400 else None,
            'canPause': bool(not pause and running and method and not blocker),
            'canResume': bool(pause and pause['stage'] != 'resuming') or bool(user),
            'canKeepServing': bool(
                not pause and on and power == 'battery' and running and not override
            ),
            'servingOnBattery': bool(override),
            'folder': str(inbox) if inbox else None,
            'lastRequestId': requests[-1]['id'] if requests else None,
            'at': now,
        }

    # -- actions --

    def action(self, data, source='mac'):
        """{'action': 'battery-pause', 'requestId', and one of 'enabled': bool (the switch), or
        'command': 'pause' (+ optional 'minutes') or 'resume'}. A retried request ID answers
        again without acting twice."""
        if not isinstance(data, dict) or data.get('action') != 'battery-pause':
            raise ValueError('Unsupported setting.')
        extra = set(data) - {'action', 'requestId'}
        if extra not in ({'enabled'}, {'command'}, {'command', 'minutes'}):
            raise ValueError(
                'Pause on battery takes on or off, or Pause or Resume, and a request ID.'
            )
        if 'enabled' in data and type(data['enabled']) is not bool:
            raise ValueError('Pause on battery takes on or off.')
        if 'command' in data and data['command'] not in ('pause', 'resume'):
            raise ValueError('Choose Pause or Resume.')
        if 'minutes' in data:
            minutes = data['minutes']
            if (
                data['command'] != 'pause'
                or type(minutes) is not int
                or not 1 <= minutes <= MAX_MINUTES
            ):
                raise ValueError('Pause takes 1 to %d minutes.' % MAX_MINUTES)
        try:
            request_id = str(uuid.UUID(data['requestId']))
        except (ValueError, TypeError, AttributeError, KeyError):
            raise ValueError('A valid request ID is required.') from None
        signature = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        now = self.now()
        o = self.o
        with o.lock:
            old = next((r for r in self.memory['requests'] if r['id'] == request_id), None)
            if old:
                if old.get('signature') != signature:
                    raise ValueError('This request ID was already used for another action.')
                return self.view(now)
        if 'enabled' in data:
            self.set_enabled(data['enabled'], source, now)
        elif data['command'] == 'pause':
            self.pause_now(data.get('minutes'), source, now)
        else:
            self.resume_now(source, now)
        with o.lock:
            self.memory['requests'] = (
                self.memory['requests'] + [{'id': request_id, 'signature': signature}]
            )[-REQUESTS_KEPT:]
            self.save()
        self.wake.set()
        return self.view(self.now())

    def set_enabled(self, value, source, now):
        o = self.o
        with o.lock:
            changed = enabled(o.state) != value
            before = copy.deepcopy(o.state)
            o.state[SETTING] = {
                'enabled': value, 'at': now, 'source': 'phone' if source == 'phone' else 'mac',
            }  # fmt: skip
            try:
                o.save()
            except Exception:
                o.state = before
                raise
            if not value:
                self.memory['override'] = None
                self.save()
            f = self.ids()
        if changed:
            where = 'phone' if source == 'phone' else 'Mac'
            self.event(
                now,
                f,
                'Pause on battery turned %s from the %s.' % ('on' if value else 'off', where),
            )

    def pause_now(self, minutes, source, now):
        f = self.facts(now)
        with self.o.lock:
            held = self.memory['pause'] is not None
        if not f['running'] and not held:
            raise ValueError('Darkbloom isn’t running, so there is nothing to pause.')
        until = now + (minutes * 60 if minutes else USER_PAUSE_MAX)
        with self.o.lock:
            self.memory['user'] = {'at': now, 'until': until, 'source': source, 'open': not minutes}
            self.memory['override'] = None
            self.save()

    def resume_now(self, source, now):
        """Resume now: the pause the owner asked for ends, and a battery pause too, for as long as
        the Mac stays on this power source."""
        power = (self.power_seen or {}).get('value')
        with self.o.lock:
            self.memory['user'] = None
            if power == 'battery' and enabled(self.o.state):
                self.memory['override'] = {'power': 'battery', 'at': now, 'why': 'resume'}
            self.save()

    # -- the Shortcuts folder --

    def read_inbox(self, now):
        """Commands left in the Shortcuts folder: a file named pause (its text may be a number of
        minutes) or resume, with or without .txt. Only this user's own regular files count, not
        older than INBOX_MAX_AGE (a command that waited while BloomGauge was closed is not carried
        out later), and each is deleted once read. status.txt says what happened."""
        folder = self.inbox_dir
        if not folder:
            return
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            return
        for name in names:
            stem = name.rsplit('.', 1)[0].strip().lower() if name != STATUS_FILE else ''
            if stem not in ('pause', 'resume'):
                continue
            path = folder / name
            try:
                info = os.lstat(path)
                valid = (
                    stat.S_ISREG(info.st_mode)
                    and info.st_uid == os.getuid()
                    and 0 <= now - info.st_mtime <= INBOX_MAX_AGE
                    and info.st_size <= INBOX_MAX_BYTES
                )
                text = path.read_text(errors='replace') if valid else ''
                os.unlink(path)
            except OSError:
                continue
            if not valid:
                continue
            try:
                if stem == 'resume':
                    self.resume_now('shortcuts', now)
                else:
                    digits = ''.join(c for c in text if c.isdigit())
                    minutes = int(digits) if digits else None
                    self.pause_now(
                        minutes if minutes and 1 <= minutes <= MAX_MINUTES else None,
                        'shortcuts',
                        now,
                    )
            except ValueError as error:
                log.info('Shortcuts %s: %s', stem, error)
            self.status_written = None

    def status_text(self, f):
        """status.txt's one word for a Shortcut to test: paused, resuming, serving or not running."""
        with self.o.lock:
            pause = self.memory['pause']
        if pause:
            return 'resuming' if pause['stage'] == 'resuming' else 'paused'
        return 'serving' if f['running'] else 'not running'

    def write_status(self, now, f):
        folder = self.inbox_dir
        if not folder:
            return
        text = self.status_text(f) + '\n'
        if text == self.status_written:
            return
        try:
            tmp = folder / (STATUS_FILE + '.tmp')
            tmp.write_text(text)
            tmp.replace(folder / STATUS_FILE)
            self.status_written = text
        except OSError:
            pass
