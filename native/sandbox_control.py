"""Darkbloom Sandbox on More › This Mac: its status, Pause and Resume, jobs at a time, Repair.

Why. The Sandbox add-on (1.4.2, public docs in Layr-Labs/d-inference docs/provider) runs other
people's jobs in virtual machines on this Mac. Its own CLI is the only supported way to read or
change it, so this module reads `darkbloom sandbox status --json` and, after the person confirms,
runs `darkbloom sandbox pause`, `resume` and `setup` (never any other `sandbox` command).

What it reads. Only an allowlist of the documented fields (parse): the state, its detail text, the
version, the slot counts, running jobs, image downloads, whether the Sandbox accepts jobs, when it
last looked for an update, and, only when present and well formed, the number of workspaces and
the VM cache size. `host_id`, `console_url`, disk paths and the root and detail texts of `disks`,
`cache` and `workspaces` never leave this module. Nothing under ~/DarkbloomSandbox is read: the
folder only has to exist (no folder, no card).

What it runs, when. Pause and Resume are sent only in the states the docs allow. `setup --yes
--no-browser --linux-slots L --macos-slots M` is sent only on an installed, enrolled add-on, always
with both counts (without them it may apply a larger plan by itself), only from the Mac window
(the installer is kept off the phone, as endpoint setup is), and never while a job runs. Every
command is one request: one confirmed press, one command, a retried request ID is answered again
and never sent twice. Each reads the status fresh before and again after, and the answer is the new
status, not the exit code. A timeout or an unreadable status afterwards is "outcome unknown": the
installer has its own process group and may outlive the command, so nothing more is sent until a
fresh status answers. A command found running when the app starts is "outcome unknown" too.

Saved. One record in the history's cache (KEY): the latest requests with their answers, the
command now running, and the last slot totals read (Repair needs them when a stopped Sandbox
reports none). The switch for repairing by itself and the stuck-slot watch are not here yet.

Public-safe: imports no Guardian module.
"""

import copy
import hashlib
import json
import logging
import math
import pathlib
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
LINUX_MAX = 16
MACOS_MAX = 2
PLATFORMS = ('linux', 'macos')

STATES = (
    'not_installed waiting_for_approval waitlisted enrolling downloading_images ready running '
    'paused updating stopped error'
).split()
ENROLLING = ('waiting_for_approval', 'waitlisted', 'enrolling')  # `setup` opens a browser here
CAN_PAUSE = ('ready', 'running', 'downloading_images')
HEALTHY = ('ready', 'running', 'paused', 'downloading_images', 'updating')
KINDS = ('pause', 'resume', 'slots', 'repair')
STATUSES = ('working', 'done', 'failed', 'unknown')

NOT_INSTALLED = 'The Sandbox isn’t set up on this Mac. Set it up in Terminal first.'
NOT_ENROLLED = 'The Sandbox isn’t approved yet. Finish that in Terminal first.'
UNREADABLE = 'BloomGauge can’t read the Sandbox right now, so it sent nothing. Try again soon.'
UNKNOWN_STATE = 'BloomGauge doesn’t know this Sandbox state, so it sends no commands.'
PHONE = 'Change this on the Mac.'
RUNNING = 'A Sandbox command is already running.'
UPDATING = 'BloomGauge is preparing an update. Try again after it finishes.'
CHANGED = 'The Sandbox changed. Look at it again before sending this.'
JOBS = 'A Sandbox job is running. Try again when it finishes.'
NO_TOTALS = (
    'BloomGauge doesn’t know how many jobs this Sandbox runs at a time, so it sent nothing. '
    'Run `darkbloom sandbox setup` in Terminal.'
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
MISSING = 'The darkbloom command is missing. Nothing was changed.'
EXIT_WORDS = {
    2: 'This Mac can’t host Sandbox jobs. Nothing was changed.',
    3: 'This Mac isn’t enrolled in the Sandbox. Nothing was changed.',
    4: 'A Sandbox job started, so nothing was changed. Try again when it finishes.',
    64: 'This version of the Sandbox is too old for this. Update it in Terminal.',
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
     'cache', 'lastUpdateCheck', 'disks' (how many)}"""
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
        progress = entry.get('progress')
        ok = type(progress) in (int, float) and math.isfinite(progress) and 0 <= progress <= 100
        images.append(
            {
                'platform': entry['platform'],
                'state': text(entry.get('state'), 40),
                'progress': progress if ok else None,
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
        'detail': text(document.get('detail'), 200),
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
        'lastUpdateCheck': text(document.get('last_update_check'), 40),
        'disks': len(disks) if isinstance(disks, list) else None,
    }


class SandboxWatch:
    """The latest status reading, shaped like darkbloom_pair.PairWatch. refresh() runs
    `darkbloom sandbox status --json` at most every CHECK_SECONDS (force: now, and returns only
    what this attempt read); a failed read keeps the last one, which goes stale after
    STALE_SECONDS."""

    def __init__(self, home, binary, run=None, clock=None):
        self.home = pathlib.Path(home)
        self.binary = pathlib.Path(binary)
        self.run = run or subprocess.run
        self.clock = clock or time.time
        self.lock = threading.RLock()  # refresh() reads current() while holding it
        self.reading = None  # the last good one, with 'readAt'
        self.checked_at = None  # last attempt, ok or not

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
                self.reading = reading
            return dict(reading)
        return None if force else self.current(now)[0]


# -- the controller -----------------------------------------------------------------------------


def not_installed(reading):
    return reading['state'] == 'not_installed' or not reading['installed']


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


class SandboxControl:
    def __init__(self, optimizer, clock=None):
        self.o = optimizer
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
            and r.get('kind') in KINDS
            and r.get('status') in STATUSES
            and isinstance(r.get('detail'), str)
            and number(r.get('at'))
        ][-REQUESTS_KEPT:]
        totals = saved.get('totals')
        self.totals = (  # the last slot totals read: Repair's, when the status reports none
            {n: totals[n] for n in PLATFORMS}
            if isinstance(totals, dict) and all(count(totals.get(n)) is not None for n in PLATFORMS)
            else None
        )
        self.worker = None
        self.running = None  # {'id', 'kind', 'at'}: the command sent and not yet answered
        self.checking = False  # started with a command running: wait for a fresh status
        self.noted = None  # readAt of the reading last taken in
        running = saved.get('running')
        if isinstance(running, dict) and isinstance(running.get('id'), str):
            # An installer can outlive the app: the outcome is unknown until a status answers.
            kind = running.get('kind') if running.get('kind') in KINDS else 'repair'
            self.requests = [r for r in self.requests if r['id'] != running['id']] + [
                {
                    'id': running['id'],
                    'signature': '',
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
                }
            self.o.h.cache(KEY, data)
        except Exception:
            log.exception('Sandbox: could not save its record')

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
            if reading['totals'] is not None and reading['totals'] != self.totals:
                self.totals = reading['totals']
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

    def known_totals(self, reading):
        """This reading's totals, else the last known ones, else None."""
        return (reading or {}).get('totals') or self.totals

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
            if state not in ('stopped', 'error'):
                return 'The Sandbox doesn’t need a repair.'
            if jobs:
                return JOBS
        if kind in ('slots', 'repair') and self.known_totals(reading) is None:
            return NO_TOTALS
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
            return {**out, 'blocker': UNREADABLE}
        busy = self.busy()
        can = {
            kind: not busy and self.refusal(kind, reading, stale, remote) is None for kind in KINDS
        }
        general = (
            RUNNING
            if busy
            else UNREADABLE
            if stale
            else UNKNOWN_STATE
            if not reading['known']
            else NOT_INSTALLED
            if not_installed(reading)
            else NOT_ENROLLED
            if reading['state'] in ENROLLING
            else None
        )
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
            lastUpdateCheck=reading['lastUpdateCheck'],
            readAt=reading['readAt'],
            stale=stale,
            blocker=general,
            canPause=can['pause'],
            canResume=can['resume'],
            canSlots=can['slots'],
            canRepair=can['repair'],
        )
        return out

    # -- changing it --

    def action(self, data, source='mac'):
        """{'action': 'pause'|'resume'|'repair', 'requestId'} or {'action': 'slots', 'requestId',
        'linux', 'macos', 'expected': {'linux', 'macos'}} (the counts the person saw). Checked
        here against a fresh status, sent by a worker; a retried request ID is answered again,
        never sent twice. `slots` and `repair` run Darkbloom's installer: the Mac window only."""
        if not isinstance(data, dict):
            raise SandboxError(BAD_REQUEST)
        kind = data.get('action')
        keys = {'requestId'} | ({'linux', 'macos', 'expected'} if kind == 'slots' else set())
        if kind not in KINDS or set(data) != keys | {'action'}:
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
        remote = source != 'mac'
        signature = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        with self.lock:
            old = next((r for r in self.requests if r['id'] == request_id), None)
            old = dict(old) if old else None
        if old is not None:
            if old['signature'] != signature:
                raise SandboxError('This request ID was already used for another change.')
            return self.view(remote, result=old)  # a lost reply: the same answer, nothing sent
        if remote and kind in ('slots', 'repair'):
            raise SandboxError(PHONE)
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
        now = self.now()
        with self.lock:
            if self.worker is not None and self.worker.is_alive():
                raise manager.Busy(RUNNING)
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
                target=self.run, args=(request_id, kind, counts), daemon=True
            )
            self.worker.start()  # under the lock: busy() never sees it unstarted
        log.info('Sandbox: %s requested from the %s', kind, 'phone' if remote else 'Mac')
        return self.view(remote)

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

    def send(self, kind, counts):
        """One command, one darkbloom.cmd event. Its exit code, 'timeout' or 'missing'. Its
        output is read and dropped, never logged."""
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
                why='user',
                result=result,
                seconds=time.monotonic() - started,
            )
        return outcome

    def outcome(self, kind, code, reading, counts):
        """(status, sentence) from the new status. Success is what the status shows, not the exit
        code; a timeout or an unreadable status is 'unknown'."""
        if code == 'missing':
            return 'failed', MISSING
        if code == 'timeout':
            return 'unknown', TIMED_OUT
        if reading is None:
            return 'unknown', UNREAD_AFTER
        state = reading['state']
        totals = reading['totals']
        if kind == 'pause':
            ok = state == 'paused'
        elif kind == 'resume':
            ok = state in ('ready', 'running')
        else:
            ok = state in HEALTHY and (totals is None or totals == counts)
            if ok and kind == 'slots' and totals is None:
                return 'unknown', UNREAD_AFTER  # nothing says the new counts took
        if ok:
            return 'done', DONE[kind]
        if code == 0:
            return 'failed', NOT_REACHED
        if code in EXIT_WORDS:
            return 'failed', EXIT_WORDS[code]
        return 'failed', OTHER_EXIT if kind in (
            'slots',
            'repair',
        ) else 'Darkbloom couldn’t do this.'

    def run(self, request_id, kind, counts):
        status, detail = 'unknown', UNREAD_AFTER
        try:
            self.save()  # the running command is on disk before anything is sent
            code = self.send(kind, counts)
            status, detail = self.outcome(kind, code, self.look(force=True), counts)
        except Exception:
            log.exception('Sandbox: %s failed', kind)
            status, detail = 'unknown', UNREAD_AFTER
        finally:
            with self.lock:
                for r in self.requests:
                    if r['id'] == request_id:
                        r.update(status=status, detail=detail, at=self.now())
                self.running = None
            self.save()
            log.info('Sandbox: %s %s', kind, status)


# -- the collector's routes ---------------------------------------------------------------------


def attach(optimizer):
    """The collector's Sandbox control (None if it can't start: the rest of the app runs on)."""
    try:
        return SandboxControl(optimizer)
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
        'lastUpdateCheck': None,
        'readAt': None,
        'stale': False,
        'checking': False,
        'blocker': None,
        'canPause': False,
        'canResume': False,
        'canSlots': False,
        'canRepair': False,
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
