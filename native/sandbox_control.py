"""Darkbloom Sandbox on More › This Mac: its status, Pause and Resume, jobs at a time, Repair.

Why. The Sandbox add-on (1.4.2, public docs in Layr-Labs/d-inference docs/provider) runs other
people's jobs in virtual machines on this Mac. Its own CLI is the only supported way to read or
change it, so this module reads `darkbloom sandbox status --json` and, after the person confirms,
runs `darkbloom sandbox pause`, `resume` and `setup` (never any other `sandbox` command).

What it reads. Only an allowlist of the documented fields (parse): the state, its detail text (see
public), the version, the slot counts, running jobs, image downloads, whether the Sandbox accepts jobs, and,
only when present and well formed, the number of workspaces and
the VM cache size. `host_id`, `console_url`, disk paths and the root and detail texts of `disks`,
`cache` and `workspaces` never leave this module. Nothing under ~/DarkbloomSandbox is read: the
folder only has to exist (no folder, no card).

What it runs, when. Pause and Resume are sent only in the states the docs allow. `setup --yes
--no-browser --linux-slots L --macos-slots M` is sent only on an installed, enrolled add-on, always
with both counts (without them it may apply a larger plan by itself), only from the Mac window
(the installer is kept off the phone, as endpoint setup is), and never while the status shows a job
running (one that starts in between is left to the installer, which refuses with exit 4). Every
command is one request: one confirmed press, one command, a retried request ID is answered again
and never sent twice. Each reads the status fresh before and again after, and the answer is the new
status, not the exit code. A timeout or an unreadable status afterwards is "outcome unknown": the
installer has its own process group and may outlive the command, so nothing more is sent until a
fresh status answers. A command found running when the app starts is "outcome unknown" too.

Saved. One record in the history's cache (KEY): the latest requests with their answers, the
command now running, the last slot totals read (Repair needs them when a stopped Sandbox
reports none), the stuck-slot episode (since when, repairs tried, next try, notice sent) and the
notices waiting to go out. The switch for repairing by itself is one setting in the optimizer's
own (SETTING), off until the person turns it on.

Stuck slot. The Sandbox reports no stuck slot, so one is derived from its documented counts: more
slots taken than jobs running, in ready or running, on every reading for 5 minutes (at least 5
readings), with no workspace open. The only documented repair is running `setup` again with the
same counts; that this frees a slot is unproven. With the switch on, that repair is sent by itself
(why='recovery'), never while a job runs, the Sandbox is paused or updating, an app update runs or
another Sandbox command runs, with a back-off after every try, also one that changed nothing (the
numbers of guardian_budget, copied here so this module stays public-safe; a test keeps them equal).
Two repairs that didn't free the slot end it until a new episode: a pause, or an hour well.
Pay and "inference held" are read for the card only.

Public-safe: imports no Guardian module.
"""

import copy
import hashlib
import json
import logging
import math
import pathlib
import random
import re
import sqlite3
import subprocess
import threading
import time
import uuid
from urllib.parse import urlsplit

import bloom_events
import manager

log = logging.getLogger('bloom.sandbox_control')

PATH = '/api/sandbox'
ACTION = 'sandbox'  # X-Bloom-Action
KEY = 'sandboxControl'  # the history cache's key
FOLDER = 'DarkbloomSandbox'  # in the home folder: only its presence is checked
CHECK_SECONDS = 60  # how often a view reads the status
STALE_SECONDS = 10 * 60  # a reading older than this is shown, with no controls
STATUS_TIMEOUT = 15  # `sandbox status` answers within 10 s
PAUSE_TIMEOUT = 60  # pause and resume are bound to 60 s
SETUP_TIMEOUT = 15 * 60
REQUESTS_KEPT = 16
SETTLE_READS = 10  # the status can lag a finished command by a second: read again, 1 s apart
SETTLE_S = 10  # and start no further read after this long: one read can take 15 s
TICK_SECONDS = 15  # the watch's pass; the status itself is read every CHECK_SECONDS
PAY_SECONDS = 60  # the pay rows are read at most this often
PAY_DAYS = 7
PAY_ROWS = 5
SETTING = 'sandboxRepair'  # the optimizer settings' key: {'enabled', 'at', 'source'}
# A slot is stuck after this long of every reading showing one (stall_recovery.SILENCE_SECONDS, the
# stall ladder's first step) and at least STUCK_READINGS of them; a gap between readings longer
# than GAP_SECONDS starts the count again.
STUCK_SECONDS = 5 * 60
STUCK_READINGS = 5
GAP_SECONDS = 3 * CHECK_SECONDS
# The back-off between repairs: guardian_budget's numbers (BACKOFF_BASE_SECONDS, BACKOFF_CAP_SECONDS,
# HEALTHY_RESET_SECONDS), copied so this module needs no Guardian module; a test keeps them equal.
BACKOFF_BASE_SECONDS = 60
BACKOFF_CAP_SECONDS = 30 * 60
HEALTHY_RESET_SECONDS = 60 * 60
NOTICE_AFTER = 2  # repairs that did not free the slot before the one notice
NOTICE_KEEP_SECONDS = 24 * 3600
LINUX_MAX = 16
MACOS_MAX = 2
PLATFORMS = ('linux', 'macos')

STATES = (
    'not_installed waiting_for_approval waitlisted enrolling downloading_images ready running '
    'paused updating stopped error'
).split()
QUIET = tuple(s for s in STATES if s not in ('ready', 'error'))  # the card shows no `detail` here
ENROLLING = ('waiting_for_approval', 'waitlisted', 'enrolling')  # `setup` opens a browser here
CAN_PAUSE = ('ready', 'running', 'downloading_images')
HEALTHY = ('ready', 'running', 'paused', 'downloading_images', 'updating')
KINDS = ('pause', 'resume', 'slots', 'repair')
RECORDED = (*KINDS, 'auto')  # the kinds a saved request can have
STATUSES = ('working', 'done', 'failed', 'unknown')

NOT_INSTALLED = 'The Sandbox isn’t set up on this Mac. Set it up with Darkbloom first.'
NOT_ENROLLED = 'The Sandbox isn’t approved yet. Finish that with Darkbloom first.'
UNREADABLE = 'BloomGauge can’t read the Sandbox right now, so it sent nothing. Try again soon.'
UNKNOWN_STATE = 'BloomGauge doesn’t know this Sandbox state, so it sends no commands.'
PHONE = 'Change this on the Mac.'
RUNNING = 'A Sandbox command is already running.'
UPDATING = 'BloomGauge is preparing an update. Try again after it finishes.'
CHANGED = 'The Sandbox changed. Look at it again before sending this.'
JOBS = 'A Sandbox job is running. Try again when it finishes.'
NOT_READ = 'BloomGauge can’t read the Sandbox right now. Try again soon.'  # the card's own line
NOT_SAVED = 'BloomGauge couldn’t save its record, so it sent nothing. Try again.'
STILL_TAKEN = 'The installer finished, but the slot is still taken.'
TOO_MANY = (
    'This Sandbox runs more jobs at a time than BloomGauge sends, so it sent nothing. '
    'Set the Sandbox up with Darkbloom again.'
)
RESULT_SECONDS = 5 * 60  # a finished result stays on the card this long
NO_TOTALS = (
    'BloomGauge doesn’t know how many jobs this Sandbox runs at a time, so it sent nothing. '
    'Set the Sandbox up with Darkbloom again.'
)
RANGE = 'Choose 0 to 16 Linux jobs and 0 to 2 macOS jobs at a time, not both 0.'
BAD_REQUEST = 'Refresh BloomGauge and try again.'
INTERRUPTED = 'Interrupted · checking…'
INTERRUPTED_DONE = (
    'Interrupted: BloomGauge closed while this ran, so the outcome is unknown. The Sandbox now '
    'shows “%s”.'
)
TIMED_OUT = (
    'BloomGauge stopped waiting. Darkbloom’s installer may still be running, so nothing more is '
    'sent until the Sandbox answers again.'
)
UNREAD_AFTER = 'The Sandbox didn’t answer afterwards, so the outcome is unknown. Look again soon.'
NOT_SHOWN = (
    'The installer finished, but the Sandbox doesn’t show yet whether the slot is free. '
    'Look again in a minute.'
)
MISSING = 'The darkbloom command is missing. Nothing was changed.'
EXIT_WORDS = {
    2: 'This Mac can’t host Sandbox jobs. Nothing was changed.',
    3: 'This Mac isn’t enrolled in the Sandbox. Nothing was changed.',
    4: 'A Sandbox job started, so nothing was changed. Try again when it finishes.',
    64: 'This version of the Sandbox is too old for this. Update Darkbloom first.',
    130: 'Interrupted. Nothing more was sent.',
}
OTHER_EXIT = 'Darkbloom’s Sandbox installer didn’t finish. It is safe to run again.'
NOT_REACHED = 'The Sandbox didn’t reach the expected state.'
DONE = {
    'pause': 'Paused. Running jobs finish, and no new jobs start until you resume.',
    'resume': 'Resumed. The Sandbox takes jobs again.',
    'slots': 'Done. The Sandbox now runs the jobs at a time you chose.',
    'repair': 'Done. The Sandbox is running again.',
}
AUTO_DONE = {
    True: 'On. BloomGauge repairs the Sandbox when a slot is stuck.',
    False: 'Off. BloomGauge no longer repairs the Sandbox by itself.',
}
NOTICE_TITLE = 'Sandbox slot stuck'
NOTICE_BODY = 'A Sandbox slot is stuck and a repair didn’t free it.'
WORKING = {
    'pause': 'Pausing the Sandbox…',
    'resume': 'Resuming the Sandbox…',
    'slots': 'Applying the new counts. Darkbloom’s installer runs again…',
    'repair': 'Repairing the Sandbox. Darkbloom’s installer runs again…',
}


class SandboxError(ValueError):
    """A request turned away in plain words (the collector answers 400)."""


# -- reading --------------------------------------------------------------------------------


def text(value, limit):
    """A short printable string, else None."""
    if not isinstance(value, str):
        return None
    out = ''.join(c for c in value if c.isprintable()).strip()
    return out[:limit] or None


def public(said):
    """`said` with each word holding a link or a path as "…": this text also goes to the phone."""
    return re.sub(r'\S*[/~]\S*', '…', said) if said else None


def count(value):
    """A whole number from 0, else None (a boolean is not one)."""
    return value if type(value) is int and value >= 0 else None


def parse_slots(value):
    """{'linux': {'total', 'free'}, 'macos': ...}, or None when the counts are unknown for this
    reading: `slots` absent, a count that is not a whole number (a boolean is not one) or negative,
    or free above total. A platform missing from `slots` has none (documented). `free` is None
    when not reported (only while the agent reports)."""
    if not isinstance(value, dict):
        return None
    out = {}
    for name in PLATFORMS:
        if name not in value:
            out[name] = {'total': 0, 'free': 0}
            continue
        entry = value[name]
        total = count(entry.get('total')) if isinstance(entry, dict) else None
        if total is None:
            return None
        free = None
        if entry.get('free') is not None:
            free = count(entry['free'])
            if free is None or free > total:
                return None
        out[name] = {'total': total, 'free': free}
    return out


def parse(document):
    """A `sandbox status --json` document as BloomGauge's reading, or None when it isn't a
    schema 1 document with a state. Pure. Builds a new dict from an allowlist, so nothing else in
    the document (host id, console link, paths) can reach the view.

    {'installed', 'state', 'known' (a state of the table), 'detail', 'version', 'slots',
     'totals' ({'linux', 'macos'} or None), 'jobsRunning', 'accepting', 'images', 'workspaces',
     'cache', 'disks' (how many)}"""
    if not isinstance(document, dict) or document.get('schema') != 1:
        return None
    state = text(document.get('state'), 40)
    if state is None:
        return None
    slots = parse_slots(document.get('slots'))
    images = []
    for entry in document.get('images') if isinstance(document.get('images'), list) else []:
        if not isinstance(entry, dict) or entry.get('platform') not in PLATFORMS:
            continue
        progress = entry.get('progress')  # 0 to 1
        ok = type(progress) in (int, float) and math.isfinite(progress) and 0 <= progress <= 1
        images.append(
            {
                'platform': entry['platform'],
                'state': text(entry.get('state'), 40),
                'progress': progress * 100 if ok else None,
            }
        )
    workspaces = document.get('workspaces')
    cache = document.get('cache')
    used = cache.get('used_bytes') if isinstance(cache, dict) else None
    most = cache.get('max_bytes') if isinstance(cache, dict) else None
    disks = document.get('disks')
    installed = document.get('installed')
    return {
        'installed': installed if isinstance(installed, bool) else state != 'not_installed',
        'state': state,
        'known': state in STATES,
        'detail': None if state in QUIET else public(text(document.get('detail'), 200)),
        'version': text(document.get('version'), 40),
        'slots': slots,
        'totals': {n: slots[n]['total'] for n in PLATFORMS} if slots else None,
        'jobsRunning': count(document.get('jobs_running')),
        'accepting': document.get('accepting')
        if isinstance(document.get('accepting'), bool)
        else None,
        'images': images[:8],
        'workspaces': count(workspaces.get('count')) if isinstance(workspaces, dict) else None,
        'cache': {'usedBytes': used, 'maxBytes': most}
        if count(used) is not None and count(most) and used <= most
        else None,
        'disks': len(disks) if isinstance(disks, list) else None,
    }


class SandboxWatch:
    """The latest status reading, shaped like darkbloom_pair.PairWatch. refresh() runs
    `darkbloom sandbox status --json` at most every CHECK_SECONDS (force: now, and returns only
    what this attempt read, or an attempt started after it); a failed read keeps the last one,
    which goes stale after STALE_SECONDS."""

    def __init__(self, home, binary, run=None, clock=None):
        self.home = pathlib.Path(home)
        self.binary = pathlib.Path(binary)
        self.run = run or subprocess.run
        self.clock = clock or time.time
        self.lock = threading.RLock()  # refresh() reads current() while holding it
        self.reading = None  # the last good one, with 'readAt'
        self.checked_at = None  # last attempt, ok or not
        self.started = self.landed = 0  # attempts so far; the one `reading` came from

    def present(self):
        try:
            return (self.home / FOLDER).is_dir()
        except OSError:
            return False

    def current(self, now=None):
        """(reading or None, stale)."""
        now = self.clock() if now is None else now
        with self.lock:
            reading = self.reading
        if reading is None:
            return None, False
        return dict(reading), not -60 <= now - reading['readAt'] < STALE_SECONDS

    def refresh(self, now=None, force=False):
        now = self.clock() if now is None else now
        if not self.present():
            with self.lock:
                self.reading = None
            return None
        with self.lock:
            due = self.checked_at is None or not -60 <= now - self.checked_at < CHECK_SECONDS
            if not (due or force):
                return self.current(now)[0]
            self.checked_at = now
            self.started += 1
            attempt = self.started
        reading = None
        if self.binary.exists():
            try:
                done = self.run(
                    [str(self.binary), 'sandbox', 'status', '--json'],
                    capture_output=True,
                    text=True,
                    timeout=STATUS_TIMEOUT,
                    stdin=subprocess.DEVNULL,
                    check=False,
                )
                # Exit 1 comes with a valid document (not installed): the document decides.
                reading = parse(json.loads(done.stdout))
            except (OSError, subprocess.SubprocessError, ValueError, TypeError):
                log.info('darkbloom sandbox status failed')
        if reading is not None:
            reading['readAt'] = now
            with self.lock:
                if attempt > self.landed:  # a slow, older answer never replaces a newer one
                    self.landed, self.reading = attempt, reading
                return self.current(now)[0]
        return None if force else self.current(now)[0]


def extra_taken(reading):
    """Over both platforms together more slots are taken than jobs are running; None when this
    reading can't tell: a count is missing (free is reported only while the agent reports) or no
    slot is reported at all."""
    slots, jobs = reading['slots'], reading['jobsRunning']
    if slots is None or jobs is None or any(slots[n]['free'] is None for n in PLATFORMS):
        return None
    if not any(slots[n]['total'] for n in PLATFORMS):
        return None
    return sum(slots[n]['total'] - slots[n]['free'] for n in PLATFORMS) > jobs


def stuck_now(reading):
    """This one reading shows a stuck slot: more slots taken than jobs running, in ready or
    running, accepting jobs, with no workspace open (`workspaces` counts only when it is a whole
    number). A slot being cleaned between jobs looks the same, which is why a slot counts as stuck
    only after STUCK_SECONDS of readings (SandboxControl)."""
    return (
        reading['state'] in ('ready', 'running')
        and reading['accepting'] is True
        and not reading['workspaces']
        and extra_taken(reading) is True
    )


def new_episode():
    """One stuck slot's story: `id` (when it began), the unbroken run of stuck readings (`since`,
    `last`, `readings`), every repair tried (`tries`, which sets the back-off), the repairs that ran
    with no reading since that shows the slot free (`attempts`, for the notice), the earliest the
    next automatic try (`next`), whether its notice is queued (`noticed`) and when the slot was
    first seen well again (`healthyAt`; an hour later the episode is over)."""
    return {
        'id': None, 'since': None, 'last': None, 'readings': 0, 'tries': 0, 'attempts': 0,
        'next': 0, 'noticed': False, 'healthyAt': None,
    }  # fmt: skip


def load_episode(saved):
    """The saved episode, type-checked; anything off is a fresh one. The run of readings is not
    kept: nothing watched while the app was closed."""
    out = new_episode()
    if not isinstance(saved, dict):
        return out
    at = lambda v: v is None or (number(v) and v >= 0)  # noqa: E731
    if (
        (saved.get('id') is None or count(saved.get('id')) is not None)
        and count(saved.get('tries')) is not None
        and count(saved.get('attempts')) is not None
        and number(saved.get('next'))
        and isinstance(saved.get('noticed'), bool)
        and at(saved.get('healthyAt'))
    ):
        out.update(
            id=saved.get('id'),
            tries=saved['tries'],
            attempts=saved['attempts'],
            next=saved['next'],
            noticed=saved['noticed'],
            healthyAt=saved.get('healthyAt'),
        )
    return out


def enabled(state):
    """The switch for repairing by itself: off unless it was saved on (an unreadable one is off)."""
    setting = state.get(SETTING) if isinstance(state, dict) else None
    return isinstance(setting, dict) and setting.get('enabled') is True


# -- the controller -----------------------------------------------------------------------------


def not_installed(reading):
    return reading['state'] == 'not_installed' or not reading['installed']


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


class SandboxControl:
    def __init__(self, optimizer, clock=None, identity=None, rng=None, wait=time.sleep):
        self.o = optimizer
        self.wait = wait
        self.identity = identity or (lambda: ('', ''))  # (account, device) for the pay rows
        self.rng = rng or random.random
        self.now = clock or (lambda: time.time())  # looked up at each call: a test's clock applies
        self.lock = threading.Lock()
        self.watch = SandboxWatch(
            optimizer.home,
            optimizer.binary,
            run=lambda *a, **k: self.o.runner(*a, **k),  # the runner as it is at each call
            clock=lambda: self.now(),
        )
        try:
            saved = optimizer.h.cache(KEY)
        except Exception:
            log.exception('Sandbox: the saved record is unreadable')
            saved = None
        saved = saved if isinstance(saved, dict) else {}
        requests = saved.get('requests') if isinstance(saved.get('requests'), list) else []
        self.requests = [
            {k: r[k] for k in ('id', 'signature', 'kind', 'status', 'detail', 'at')}
            for r in requests
            if isinstance(r, dict)
            and isinstance(r.get('id'), str)
            and isinstance(r.get('signature'), str)
            and r.get('kind') in RECORDED
            and r.get('status') in STATUSES
            and isinstance(r.get('detail'), str)
            and number(r.get('at'))
        ][-REQUESTS_KEPT:]
        for r in self.requests:  # nothing is running yet: a saved 'working' is an unknown outcome
            if r['status'] == 'working':
                r.update(status='unknown', detail=UNREAD_AFTER)
        totals = saved.get('totals')
        self.totals = (  # the last slot totals read: Repair's, when the status reports none
            {n: totals[n] for n in PLATFORMS}
            if isinstance(totals, dict) and all(count(totals.get(n)) is not None for n in PLATFORMS)
            else None
        )
        self.episode = load_episode(saved.get('episode'))
        unsure = saved.get('unsureAt')
        self.unsure_at = unsure if number(unsure) else None  # a command may still be running
        notices = saved.get('notices') if isinstance(saved.get('notices'), list) else []
        self.notices = [
            {k: n[k] for k in ('key', 'title', 'body', 'at')}
            for n in notices
            if isinstance(n, dict)
            and all(isinstance(n.get(k), str) for k in ('key', 'title', 'body'))
            and number(n.get('at'))
        ][-8:]
        self.pay_cache = None  # (read at, pay)
        self.worker = None
        self.running = None  # {'id', 'kind', 'at'}: the command sent and not yet answered
        self.checking = False  # started with a command running: wait for a fresh status
        self.noted = None  # readAt of the reading last taken in
        running = saved.get('running')
        if isinstance(running, dict) and isinstance(running.get('id'), str):
            # An installer can outlive the app: the outcome is unknown until a status answers.
            kind = running.get('kind') if running.get('kind') in KINDS else 'repair'
            signature = next(
                (r['signature'] for r in self.requests if r['id'] == running['id']), ''
            )
            self.requests = [r for r in self.requests if r['id'] != running['id']] + [
                {
                    'id': running['id'],
                    'signature': signature,
                    'kind': kind,
                    'status': 'unknown',
                    'detail': INTERRUPTED,
                    'at': self.now(),
                }
            ][-REQUESTS_KEPT:]
            self.checking = True
            self.save()

    def save(self):
        try:
            with self.lock:
                data = {
                    'requests': copy.deepcopy(self.requests),
                    'totals': self.totals,
                    'running': self.running,
                    'episode': dict(self.episode),
                    'unsureAt': self.unsure_at,
                    'notices': list(self.notices),
                }
            self.o.h.cache(KEY, data)
            return True
        except Exception:
            log.exception('Sandbox: could not save its record')
            return False

    # -- reading --

    def look(self, force=False):
        """The reading (a fresh one when forced; None when unreadable), taken in: its slot totals
        are kept, and a command found running at start is settled."""
        reading = self.watch.refresh(self.now(), force=force)
        if reading is None or reading['readAt'] == self.noted:
            return reading
        self.noted = reading['readAt']
        changed = False
        with self.lock:
            if any((reading['totals'] or {}).values()) and reading['totals'] != self.totals:
                self.totals = reading['totals']
                changed = True
            if self.observe(reading):
                changed = True
            if self.unsure_at is not None and reading['readAt'] > self.unsure_at:
                self.unsure_at = None  # a status answered after the command that timed out
                changed = True
            if self.checking:
                self.checking = False
                last = self.requests[-1] if self.requests else None
                if last and last['status'] == 'unknown' and last['detail'] == INTERRUPTED:
                    last['detail'] = INTERRUPTED_DONE % reading['state']
                changed = True
        if changed:
            self.save()
        return reading

    def observe(self, reading):
        """Take one new reading into the stuck-slot episode (the caller holds self.lock). Stuck
        readings must run unbroken: any other reading, or a gap with no reading, ends the run. A
        pause ends the episode; an hour of well readings does too. True if it changed."""
        episode, at = self.episode, reading['readAt']
        before = dict(episode)
        if reading['state'] == 'paused':
            self.episode = new_episode()
        elif stuck_now(reading):
            if episode['since'] is None or at - episode['last'] > GAP_SECONDS:
                episode.update(since=at, readings=0)
            if episode['id'] is None:
                episode['id'] = int(at)
            episode.update(last=at, readings=episode['readings'] + 1)
            if episode['readings'] >= STUCK_READINGS and at - episode['since'] >= STUCK_SECONDS:
                episode['healthyAt'] = None  # one taken-looking reading between jobs is not it
        else:
            episode.update(since=None, last=None, readings=0)
            if extra_taken(reading) is False:
                episode['attempts'] = 0  # the slot came free: those repairs didn't fail
            if episode['id'] is not None:
                if episode['healthyAt'] is None:
                    episode['healthyAt'] = at
                elif at - episode['healthyAt'] >= HEALTHY_RESET_SECONDS:
                    self.episode = new_episode()
        return self.episode != before

    def stuck(self, reading):
        """A slot is stuck: this reading shows one, and so has every reading for STUCK_SECONDS."""
        with self.lock:
            episode = dict(self.episode)
        return bool(
            reading
            and stuck_now(reading)
            and episode['since'] is not None
            and episode['readings'] >= STUCK_READINGS
            and episode['last'] - episode['since'] >= STUCK_SECONDS
        )

    def known_totals(self, reading):
        """This reading's totals, else the last known ones, else None. Both 0 is no answer: a
        stopped Sandbox may report an empty `slots`, and `setup` refuses both 0."""
        for totals in ((reading or {}).get('totals'), self.totals):
            if totals and any(totals.values()):
                return totals
        return None

    def refusal(self, kind, reading, stale, remote):
        """The sentence that turns this command away now (nothing sent), else None."""
        if remote and kind in ('slots', 'repair'):
            return PHONE
        if reading is None or stale:
            return UNREADABLE
        state = reading['state']
        if not reading['known']:
            return UNKNOWN_STATE
        if not_installed(reading):
            return NOT_INSTALLED
        if state in ENROLLING:
            return NOT_ENROLLED
        jobs = reading['jobsRunning']
        if kind == 'pause' and state not in CAN_PAUSE:
            return 'The Sandbox is already paused.' if state == 'paused' else self.cant(state)
        if kind == 'resume' and state != 'paused':
            return 'The Sandbox isn’t paused.'
        if kind == 'slots':
            if state not in ('ready', 'paused'):
                return self.cant(state)
            if jobs != 0:
                return JOBS
        if kind == 'repair':
            if state not in ('stopped', 'error') and not self.stuck(reading):
                return 'The Sandbox doesn’t need a repair.'
            if jobs:
                return JOBS
        if kind in ('slots', 'repair'):
            totals = self.known_totals(reading)
            if totals is None:
                return NO_TOTALS
            if kind == 'repair' and (totals['linux'] > LINUX_MAX or totals['macos'] > MACOS_MAX):
                return TOO_MANY
        return None

    @staticmethod
    def cant(state):
        return 'The Sandbox can’t do this while it is %s.' % state.replace('_', ' ')

    def busy(self):
        with self.lock:
            return self.worker is not None and self.worker.is_alive()

    def view(self, remote=False, now=None, result=None):
        now = self.now() if now is None else now
        out = unavailable(remote, now=now)
        if not self.watch.present():
            return {**out, 'reason': 'absent'}
        self.look()
        reading, stale = self.watch.current(now)
        with self.lock:
            records = copy.deepcopy(self.requests)
            checking = self.checking
        record = result if result is not None else (records[-1] if records else None)
        if result is None and record and record['status'] != 'working' and not checking:
            if not 0 <= now - record['at'] < RESULT_SECONDS:
                record = None  # an old answer is not shown again, here or after a restart
        if record is not None:
            record = {k: v for k, v in record.items() if k != 'signature'}
        out.update(
            available=True,
            reason=None if reading else 'unreadable',
            checking=checking,
            result=record,
            lastRequestId=records[-1]['id'] if records else None,
        )
        if reading is None:
            return {**out, 'blocker': NOT_READ}
        busy = self.busy()
        can = {
            kind: not busy and self.refusal(kind, reading, stale, remote) is None for kind in KINDS
        }
        general = (
            RUNNING
            if busy
            else NOT_READ
            if stale
            else UNKNOWN_STATE
            if not reading['known']
            else NOT_INSTALLED
            if not_installed(reading)
            else NOT_ENROLLED
            if reading['state'] in ENROLLING
            else None
        )
        shown = reading['state'] in ('stopped', 'error') or self.stuck(reading)
        out.update(
            state=reading['state'],
            known=reading['known'],
            detail=reading['detail'],
            version=reading['version'],
            slots=reading['slots'],
            totals=self.known_totals(reading),
            jobsRunning=reading['jobsRunning'],
            accepting=reading['accepting'],
            images=reading['images'],
            workspaces=reading['workspaces'],
            cache=reading['cache'],
            readAt=reading['readAt'],
            stale=stale,
            blocker=general,
            canPause=can['pause'],
            canResume=can['resume'],
            canSlots=can['slots'],
            canRepair=can['repair'],
            repairBlocker=None
            if can['repair'] or not shown
            else self.refusal('repair', reading, stale, remote),
            stuck=not stale and self.stuck(reading),
            autoRepair=enabled(self.o.state),
            canAuto=not remote,
            pay=self.pay(now),
            inferenceHeld=self.inference_held(now),
        )
        return out

    def pay(self, now):
        """{'weekMicroUsd', 'rows': [{'at', 'microUsd', 'allMacs'}]} for this Mac's Sandbox pay
        (opt_other_credits, kind 'sandbox': rows naming one of this Mac's providers, or no Mac at
        all, labelled allMacs), or None when there is none or it can't be read. Kept for PAY_SECONDS."""
        cached = self.pay_cache
        if cached and 0 <= now - cached[0] < PAY_SECONDS:
            return cached[1]
        pay = None
        try:
            account, device = self.identity()
            if account and device:
                where = (
                    "o.account=? AND o.kind='sandbox' AND o.micro_usd>0 AND (o.provider='' OR "
                    'o.provider IN (SELECT provider FROM opt_identity WHERE device=?))'
                )
                with self.o.h.lock:
                    week = self.o.h.db.execute(
                        'SELECT SUM(o.micro_usd) FROM opt_other_credits o WHERE ' + where + ' AND '
                        'o.at>=? AND o.at<=?',
                        (account, device, now - PAY_DAYS * 86400, now + 60),
                    ).fetchone()[0]
                    rows = self.o.h.db.execute(
                        'SELECT o.at,o.micro_usd,o.provider FROM opt_other_credits o WHERE '
                        + where
                        + ' ORDER BY o.at DESC LIMIT ?',
                        (account, device, PAY_ROWS),
                    ).fetchall()
                if rows:
                    pay = {
                        'weekMicroUsd': int(week or 0),
                        'rows': [
                            {'at': float(r[0]), 'microUsd': int(r[1]), 'allMacs': not r[2]}
                            for r in rows
                        ],
                    }
        except (sqlite3.Error, TypeError, ValueError, OverflowError):
            log.info('Sandbox: the pay rows could not be read')
        self.pay_cache = (now, pay)
        return pay

    def inference_held(self, now):
        """True while the Sandbox add-on holds Darkbloom for a job (daemon-state, through the
        pause on battery's reading of add-on holds), False when it doesn't, None when unknown
        (a build without that module, or no fresh state)."""
        pause = getattr(self.o, 'pause_on_battery', None)
        if pause is None:
            return None
        try:
            return any('sandbox' in str(h.get('addon') or '').lower() for h in pause.foreign(now))
        except Exception:
            return None

    # -- changing it --

    def action(self, data, source='mac'):
        """{'action': 'pause'|'resume'|'repair', 'requestId'}, {'action': 'slots', 'requestId',
        'linux', 'macos', 'expected': {'linux', 'macos'}} (the counts the person saw) or {'action':
        'auto', 'requestId', 'on'} (the switch for repairing by itself). Checked here against a
        fresh status, sent by a worker; a retried request ID is answered again, never sent twice.
        `slots`, `repair` and `auto` are the Mac window's: they run Darkbloom's installer."""
        if not isinstance(data, dict) or not isinstance(data.get('action'), str):
            raise SandboxError(BAD_REQUEST)
        kind = data['action']
        extra = {'slots': {'linux', 'macos', 'expected'}, 'auto': {'on'}}.get(kind, set())
        if kind not in RECORDED or set(data) != {'action', 'requestId'} | extra:
            raise SandboxError(BAD_REQUEST)
        try:
            request_id = str(uuid.UUID(data['requestId']))
        except (ValueError, TypeError, AttributeError):
            raise SandboxError('A valid request ID is required.') from None
        counts = expected = None
        if kind == 'slots':
            counts = {n: data[n] for n in PLATFORMS}
            expected = data['expected']
            if (
                not isinstance(expected, dict)
                or set(expected) != set(PLATFORMS)
                or any(type(v) is not int for v in (*counts.values(), *expected.values()))
            ):
                raise SandboxError(BAD_REQUEST)
        if kind == 'auto' and type(data['on']) is not bool:
            raise SandboxError(BAD_REQUEST)
        remote = source != 'mac'
        signature = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        with self.lock:
            old = next((r for r in self.requests if r['id'] == request_id), None)
            old = dict(old) if old else None
            # From before the status read: a pause made during it must stop a repair.
            seen = self.request_ids() if kind == 'repair' else None
        if old is not None:
            if old['signature'] != signature:
                raise SandboxError('This request ID was already used for another change.')
            return self.view(remote, result=old)  # a lost reply: the same answer, nothing sent
        if remote and kind in ('slots', 'repair', 'auto'):
            raise SandboxError(PHONE)
        if kind == 'auto':
            return self.set_auto(request_id, signature, data['on'])
        if self.busy():
            raise manager.Busy(RUNNING)
        if self.o.update_guard.active():
            raise SandboxError(UPDATING)
        reading = self.look(force=True)
        refused = self.refusal(kind, reading, False, remote)
        if refused:
            raise SandboxError(refused)
        if kind == 'slots':
            if (
                not 0 <= counts['linux'] <= LINUX_MAX
                or not 0 <= counts['macos'] <= MACOS_MAX
                or not any(counts.values())
            ):
                raise SandboxError(RANGE)
            if expected != self.known_totals(reading):
                raise SandboxError(CHANGED)
        if kind == 'repair':
            counts = dict(self.known_totals(reading))
            if not any(counts.values()):
                raise SandboxError(NO_TOTALS)  # both 0 is refused by `setup`
        self.begin(request_id, signature, kind, counts, 'user', self.stuck(reading), seen)
        log.info('Sandbox: %s requested from the %s', kind, 'phone' if remote else 'Mac')
        return self.view(remote)

    def begin(self, request_id, signature, kind, counts, why, stuck=False, seen=None):
        """Record one command and start its worker; manager.Busy if another is running. `seen`: the
        request IDs from before a repair's status read; also Busy when another was made since, or
        the outcome of one is unknown."""
        now = self.now()
        with self.lock:
            if self.busy_locked():
                raise manager.Busy(RUNNING)
            if seen is not None and (self.unsure_at is not None or seen != self.request_ids()):
                raise manager.Busy(CHANGED)
            if request_id and any(r['id'] == request_id for r in self.requests):
                raise manager.Busy(RUNNING)  # the same request, sent twice at once
            self.requests = (
                self.requests
                + [
                    {
                        'id': request_id,
                        'signature': signature,
                        'kind': kind,
                        'status': 'working',
                        'detail': WORKING[kind],
                        'at': now,
                    }
                ]
            )[-REQUESTS_KEPT:]
            self.running = {'id': request_id, 'kind': kind, 'at': now}
            self.worker = threading.Thread(
                target=self.run, args=(request_id, kind, counts, why, stuck), daemon=True
            )
            self.worker.start()  # under the lock: busy() never sees it unstarted

    def set_auto(self, request_id, signature, on):
        """Save the switch for repairing by itself (the person's, in the Mac window); the only
        change here that is a setting, so the only one that logs setting.change. A failed save
        leaves the switch as it was."""
        o, now = self.o, self.now()
        if not self.watch.present():
            raise SandboxError(NOT_INSTALLED)
        result = 'failed'
        try:
            with o.lock:
                before = copy.deepcopy(o.state)
                o.state[SETTING] = {'enabled': on, 'at': now, 'source': 'mac'}
                try:
                    o.save()
                except Exception:
                    o.state = before
                    raise
            result = 'ok'
        finally:
            bloom_events.emit('setting.change', name='sandbox', result=result)
        with self.lock:
            record = {
                'id': request_id,
                'signature': signature,
                'kind': 'auto',
                'status': 'done',
                'detail': AUTO_DONE[on],
                'at': now,
            }
            self.requests = (self.requests + [record])[-REQUESTS_KEPT:]
            if on:
                self.episode['next'] = 0  # the first repair is not held back by an old back-off
        self.save()
        log.info('Sandbox: repair by itself turned %s', 'on' if on else 'off')
        return self.view(False, result=record)

    def argv(self, kind, counts):
        """The `darkbloom sandbox` arguments: setup always carries both counts, `--yes` and
        `--no-browser`; without both it could apply a larger plan by itself."""
        if kind in ('pause', 'resume'):
            return ['sandbox', kind], PAUSE_TIMEOUT
        if not (
            counts
            and 0 <= counts['linux'] <= LINUX_MAX
            and 0 <= counts['macos'] <= MACOS_MAX
            and (counts['linux'] or counts['macos'])
        ):
            raise SandboxError(RANGE)
        return [
            'sandbox', 'setup', '--yes', '--no-browser',
            '--linux-slots', str(counts['linux']),
            '--macos-slots', str(counts['macos']),
        ], SETUP_TIMEOUT  # fmt: skip

    def send(self, kind, counts, why='user'):
        """One command, one darkbloom.cmd event (`why`: 'user' for a button, 'recovery' for the
        repair by itself). Its exit code, 'timeout' or 'missing'. Its output is read and dropped,
        never logged."""
        args, timeout = self.argv(kind, counts)
        started = time.monotonic()
        result, outcome = 'failed', 'missing'
        try:
            done = self.o.runner(
                [str(self.o.binary), *args],
                capture_output=True,
                stdin=subprocess.DEVNULL,
                timeout=timeout,
                check=False,
            )
            outcome = done.returncode
            result = 'ok' if outcome == 0 else 'busy' if outcome == 4 else 'failed'
        except subprocess.TimeoutExpired:
            result, outcome = 'timeout', 'timeout'
        except OSError:
            pass
        finally:
            bloom_events.emit(
                'darkbloom.cmd',
                kind='sandbox-' + ('setup' if kind in ('slots', 'repair') else kind),
                why=why,
                result=result,
                seconds=time.monotonic() - started,
            )
        return outcome

    def outcome(self, kind, code, reading, counts, stuck=False):
        """(status, sentence) from the new status. Success is what the status shows, not the exit
        code (the installer's own exit code comes first, as a failure); a timeout or an unreadable
        status is 'unknown'. `stuck`: the press was for a stuck slot, which must now be free."""
        if code == 'missing':
            return 'failed', MISSING
        if code == 'timeout':
            return 'unknown', TIMED_OUT
        if reading is None:
            return 'unknown', UNREAD_AFTER
        state = reading['state']
        totals = reading['totals']
        if kind in ('slots', 'repair') and code != 0:
            return 'failed', EXIT_WORDS.get(code, OTHER_EXIT)
        if kind == 'pause':
            ok = state == 'paused'
        elif kind == 'resume':
            ok = state in ('ready', 'running', 'downloading_images')
        else:
            ok = state in HEALTHY and (totals is None or totals == counts)
            if kind == 'repair' and state == 'paused':
                ok = False
            if ok and kind == 'slots' and totals is None:
                return 'unknown', UNREAD_AFTER  # nothing says the new counts took
            if ok and stuck:
                if stuck_now(reading):
                    return 'failed', STILL_TAKEN
                if reading['accepting'] is not True or extra_taken(reading) is not False:
                    return 'unknown', NOT_SHOWN
        if ok:
            return 'done', DONE[kind]
        if code == 0:
            return 'failed', NOT_REACHED
        return 'failed', EXIT_WORDS.get(code, 'Darkbloom couldn’t do this.')

    def run(self, request_id, kind, counts, why='user', stuck=False):
        status, detail = 'unknown', UNREAD_AFTER
        code = reading = None
        try:
            if not self.save():  # the running command is on disk before anything is sent
                status, detail = 'failed', NOT_SAVED
                return
            code = self.send(kind, counts, why)
            sent = time.monotonic()
            for left in reversed(range(SETTLE_READS)):
                reading = self.look(force=True)
                status, detail = self.outcome(kind, code, reading, counts, stuck)
                if status == 'done' or code != 0 or not left:
                    break
                if time.monotonic() - sent >= SETTLE_S:
                    break
                self.wait(1)
        except Exception:
            log.exception('Sandbox: %s failed', kind)
            status, detail = 'unknown', UNREAD_AFTER
        finally:
            self.sent_repair(kind, code, stuck, reading)
            with self.lock:
                for r in self.requests:
                    if r['id'] == request_id:
                        r.update(status=status, detail=detail, at=self.now())
                self.running = None
            self.save()
            log.info('Sandbox: %s %s', kind, status)

    def sent_repair(self, kind, code, stuck, reading):
        """What a finished command means for the stuck-slot episode. A timeout leaves the outcome
        unknown (the installer may still run): nothing is sent until a status answers after it.
        Every try at a stuck slot sets the back-off. It is an attempt too, unless the new status
        shows the slot free, it never ran (code None: the record wasn't saved; or the command is
        missing) or a job had started (exit 4)."""
        with self.lock:
            if code == 'timeout':
                self.unsure_at = self.now()
            if kind == 'repair' and stuck:
                episode = self.episode
                episode['tries'] += 1
                freed = reading is not None and extra_taken(reading) is False
                if code not in (None, 4, 'missing') and not freed:
                    episode['attempts'] += 1
                ceiling = min(
                    BACKOFF_CAP_SECONDS,
                    BACKOFF_BASE_SECONDS * 2 ** (episode['tries'] - 1),
                )
                episode['next'] = self.now() + self.rng() * ceiling

    # -- the stuck-slot watch --

    def tick(self):
        """One pass of the collector's Sandbox loop: read the status (at most every
        CHECK_SECONDS), queue the one notice of an episode, and, only with the switch on, repair a
        stuck slot by itself. Nothing is sent while a command runs, the outcome of one is unknown,
        an app update runs, the back-off hasn't run out or this episode's notice was queued;
        repair_by_itself then asks again, fresh."""
        if not self.watch.present():
            return
        reading = self.look()
        now = self.now()
        if reading is None or self.watch.current(now)[1] or not self.stuck(reading):
            return
        self.queue_notice(now)
        if not enabled(self.o.state):
            return
        with self.lock:
            wait = (
                self.checking
                or self.unsure_at is not None
                or self.episode['noticed']  # two repairs didn't free it: a person has to look
                or now < self.episode['next']
                or self.busy_locked()
            )
            seen = self.request_ids()
        if wait or self.o.update_guard.active():
            return
        # Refused on this reading, or a later read failed: the next due read decides, not one a pass.
        if self.refusal('repair', reading, reading['readAt'] != self.watch.checked_at, False):
            return
        self.repair_by_itself(seen)

    def repair_by_itself(self, seen):
        """`seen`: the request IDs before the read below. A command sent during it (a Pause) may be
        newer than its answer, so begin() then sends nothing."""
        fresh = self.look(force=True)  # the decision is made on a reading from now
        if not self.stuck(fresh) or self.refusal('repair', fresh, False, False):
            return
        if not enabled(self.o.state) or self.o.update_guard.active():
            return  # the switch or an app update may have changed during that read
        counts = dict(self.known_totals(fresh))
        if not any(counts.values()):
            return
        try:
            self.begin(str(uuid.uuid4()), '', 'repair', counts, 'recovery', True, seen)
        except manager.Busy:
            return
        log.info('Sandbox: repairing a stuck slot by itself')

    def queue_notice(self, now):
        """The episode's one notice, once a second repair has not freed the slot."""
        with self.lock:
            episode = self.episode
            if episode['noticed'] or episode['attempts'] < NOTICE_AFTER or self.busy_locked():
                return
            episode['noticed'] = True
            self.notices = (
                self.notices
                + [
                    {
                        'key': 'sandbox-stuck-%s' % episode['id'],
                        'title': NOTICE_TITLE,
                        'body': NOTICE_BODY,
                        'at': now,
                    }
                ]
            )[-8:]
        self.save()

    def busy_locked(self):
        """busy() for a caller that holds self.lock."""
        return self.worker is not None and self.worker.is_alive()

    def request_ids(self):
        """The saved requests' IDs, oldest first (the caller holds self.lock)."""
        return [r['id'] for r in self.requests]

    def send_pending(self, account, device, push, now):
        """Hand queued notices to the 'problems' channel (collector.notification_loop)."""
        with self.lock:
            items = list(self.notices)
        done = []
        for item in items:
            if now - item['at'] > NOTICE_KEEP_SECONDS:
                done.append(item['key'])
                continue
            try:
                if push.enqueue_notice(account, item['key'], item['title'], item['body']) or (
                    push.has_event(account, item['key'])
                ):
                    done.append(item['key'])
            except Exception:
                log.exception('Sandbox: notice failed')
        if done:
            with self.lock:
                self.notices = [n for n in self.notices if n['key'] not in done]
            self.save()

    def loop(self, stop):
        """The collector's Sandbox thread: a pass every TICK_SECONDS until `stop` is set."""
        while not stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception('Sandbox watch failed')  # never stops the app
            stop.wait(TICK_SECONDS)


# -- the collector's routes ---------------------------------------------------------------------


def attach(optimizer, identity=None):
    """The collector's Sandbox control (None if it can't start: the rest of the app runs on).
    `identity` gives (account, device), for the pay rows."""
    try:
        return SandboxControl(optimizer, identity=identity)
    except Exception:
        log.exception('The Sandbox card is unavailable')
        return None


def unavailable(remote=False, reason='unavailable', now=None):
    """The view with nothing in it: the one shape of every answer."""
    return {
        'available': False,
        'reason': reason,
        'state': None,
        'known': False,
        'detail': None,
        'version': None,
        'slots': None,
        'totals': None,
        'jobsRunning': None,
        'accepting': None,
        'images': [],
        'workspaces': None,
        'cache': None,
        'readAt': None,
        'stale': False,
        'checking': False,
        'blocker': None,
        'canPause': False,
        'canResume': False,
        'canSlots': False,
        'canRepair': False,
        'repairBlocker': None,
        'stuck': False,
        'autoRepair': False,
        'canAuto': False,
        'pay': None,
        'inferenceHeld': None,
        'result': None,
        'lastRequestId': None,
        'remote': bool(remote),
        'at': time.time() if now is None else now,
    }


def handle_get(handler, path):
    """GET /api/sandbox on the Mac and the owner's phone (the caller checked permitted())."""
    if path != PATH:
        return False
    control = getattr(handler.collector, 'sandbox_control', None)
    if control is None or handler.setup_preview:
        handler.respond_json(unavailable(handler.remote_view))
        return True
    try:
        handler.respond_json(control.view(remote=handler.remote_view))
    except Exception as error:
        handler.request_failed(path, error)
    return True


def handle_post(handler):
    """POST /api/sandbox: the Mac window (its session cookie) or the owner's phone, with the same
    checks as the model controls: permitted() (owner identity and Origin), this route's
    X-Bloom-Action, and on the phone the exact Origin. The phone may pause and resume only."""
    path = urlsplit(handler.path).path
    if path != PATH:
        return False
    control = getattr(handler.collector, 'sandbox_control', None)
    origins = handler.headers.get_all('Origin', [])
    if (
        control is None
        or handler.setup_preview
        or not handler.session_ok()
        or not handler.permitted()
        or len(origins) > 1
        or handler.headers.get_all('X-Bloom-Action', []) != [ACTION]
        or (handler.remote_view and origins != ['https://' + handler.headers.get('Host', '')])
    ):
        handler.send_error(403)
        return True
    try:
        data = handler.small_json(1024)
    except (ValueError, TypeError):
        handler.respond_json({'error': 'Invalid request.'}, 400)
        return True
    try:
        handler.respond_json(control.action(data, 'phone' if handler.remote_view else 'mac'))
    except (ValueError, TypeError, KeyError) as error:
        handler.respond_refusal(error)
    except Exception as error:
        log.error('Request failed: %s (%s)', path, type(error).__name__)
        handler.respond_json(
            {'error': 'Could not confirm the change. Look at the Sandbox before trying again.'},
            503,
        )
    return True
