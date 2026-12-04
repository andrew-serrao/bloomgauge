"""Darkbloom Autopilot on this Mac: what it does, and the person's own "Turn off" and "Join".

Read-only observer. Each collector pass hands over daemon-state; `autopilot.state()` says
whether this Mac is enrolled, the phase and what is loaded. Changes go to the journal table
`autopilot_events`, one row per change, kept 30 days: the phase, the loaded set, Darkbloom's
own load/unload commands (reason, target, result) and the person's Turn off. Nothing here
changes a model, and nothing is journaled for a Mac that was never enrolled.

Turn off runs `darkbloom autopilot disable`, a settings edit under Darkbloom's config lock: no
drain, no restart, no daemon-state read, so it works on 0.9.15 without `--force`
(d-inference AutopilotPolicyCommands.swift Disable → AutopilotConfiguration.swift
setModelAutopilot; SHIPPED.md §1). It is the person's own confirmed command, Mac only, under
the optimizer's command lock, with a request ID that is answered again (never re-sent) when a
reply is lost. BloomGauge then checks provider.toml's `[backend.model_autopilot]` revision and
the daemon's phase for up to 15 s. It never starts a model afterwards: the person picks one in
Model controls to finish (Darkbloom keeps offering every downloaded model until that start).

Join (Andrew, Oct 1) runs `darkbloom start --autopilot --model <m> [--model <m2>]` with the
Mac's saved selection (else the models loaded now). `darkbloom autopilot enable` is `start
--autopilot` without a model, which asks in a catalog picker that needs a Terminal (0.9.16,
0.9.17): from BloomGauge it fails. Darkbloom drains accepted work, checks the downloaded models
(minutes, no progress output; no downloads), keeps the startup selection (authoritative while
Autopilot tests, 0.9.17) and restarts. Darkbloom 0.9.16 and later only (0.9.15's drain needs
--force, which BloomGauge never sends), Mac only. It is the person's own command on its own
path, not Optimizer.command() (whose Autopilot guard refuses `--autopilot`): the same command
lock and request ID, plus the optimizer's pending marker so the Manager and Guardian stay out
while Darkbloom restarts; never while another model command or a Guardian repair runs. BloomGauge
then waits up to 3 minutes for a daemon writing now to report enrollment; a refusal is put in
plain words that say which step failed.
"""

import copy
import functools
import json
import logging
import math
import subprocess
import threading
import time
import uuid

import autopilot
import bloom_events
import manager
import no_model_watch
import provider_reporting
import serving_now
from model_combinations import selection_key

log = logging.getLogger('bloom.autopilot')

KEEP_SECONDS = 30 * 86400
PRUNE_SECONDS = 3600
# daemon-state is rewritten every ~5 s; a pass recomputes when it changed or after this long.
OBSERVE_SECONDS = 10
OPTIONS_SECONDS = 60
VERIFY_SECONDS = 15
# A settings edit; Darkbloom's config lock can wait briefly for another darkbloom command.
DISABLE_TIMEOUT = 30
EVENTS_SHOWN = 12
REQUESTS_KEY = 'autopilot-requests-v1'
REQUESTS_KEPT = 16
# How long the result of the person's own command stays on the card after it finished.
RESULT_SECONDS = 600
PHASES = ('off', 'waiting', 'shadow', 'active', 'transitioning', 'recovering', 'paused')

# Join (`darkbloom autopilot enable` = `start --autopilot`, AutopilotEnrollmentCommands.swift):
# drains accepted work, checks every downloaded network model (minutes, no progress output),
# then restarts with all of them offered. 0.9.16 and later only (0.9.15 needs --force).
JOIN_VERSION = (0, 9, 16)
JOIN_TIMEOUT = 20 * 60
JOIN_VERIFY_SECONDS = 180
STDERR_TAIL = 4096  # the end of a refused join's stderr, read to classify it; never kept or logged
JOIN_WORKING = 'Joining… Darkbloom is checking your models'
JOINED = (
    'You’ve joined Darkbloom Autopilot. While it’s testing, your Mac keeps serving the models it '
    'serves now.'
)
# Nothing is loaded when Join ends (Oct 26: Qwen 3.6 35B refused, 4 GB short, for 78 minutes).
# no_model_watch.py sends the alert; this says so on the card.
JOINED_EMPTY = (
    'You’ve joined Darkbloom Autopilot, but no model is loaded yet. BloomGauge will alert you if '
    'that lasts %d minutes.' % (no_model_watch.WAIT_SECONDS // 60)
)
JOIN_WARM_SECONDS = 180  # after the join: how long a model may take to load before the card says so
# The memory the saved models need is checked before Join sends anything (an estimate older than
# this is no estimate).
JOIN_NO_MEMORY = (
    'Not enough free memory to join Autopilot with your saved models: about %d GB missing. '
    'Close other apps, then try again.'
)
HARDWARE_FRESH_SECONDS = 120
NO_MODEL = 'Pick a model in Model controls first, then join Autopilot.'
JOIN_UNCONFIRMED = (
    'Darkbloom saved the change, but it hasn’t confirmed that it’s running with Autopilot yet. '
    'Check again in a few minutes.'
)
JOIN_FAILED = 'Darkbloom couldn’t finish joining Autopilot. Try again later.'
# A join never drains under a request that is still running (Oct 24, Andrew: "there should be no
# scenario where Darkbloom stops"): it waits, the Mac keeps earning, and it gives up after this
# long without changing anything.
JOIN_WAIT_SECONDS = 45 * 60
JOIN_WAIT_TICK = 5
JOIN_WAIT_GAVE_UP = (
    'A request kept running, so BloomGauge never started joining. Nothing was changed and your '
    'Mac kept earning. Try again when it ends.'
)
JOIN_CANCELLED = 'Cancelled. Nothing was changed.'
JOIN_TOO_LATE = 'Darkbloom has already started joining, so it can’t be cancelled now.'
# Darkbloom's drain waits 600 s for running requests, then the command ends with no refusal text
# (Oct 24: a request stuck since before the join; 628 s from start to end).
DRAIN_GAVE_UP_SECONDS = 590
DRAIN_GAVE_UP = (
    'Darkbloom waited 10 minutes for a request that was still running, then gave up. Nothing '
    'was changed. Try again when nothing is running.'
)
NEEDS_0916 = 'Autopilot needs Darkbloom 0.9.16 or later; it updates automatically.'
JOIN_MAC_ONLY = 'Join Autopilot in BloomGauge on the Mac.'
ALREADY_ENROLLED = 'This Mac is already enrolled in Darkbloom Autopilot.'
# Darkbloom's refusals while joining (StartCommand+Autopilot.swift, ServiceDrain.swift), in
# plain words that say which step failed.
JOIN_FAILURES = (
    (
        ('no models selected',),
        'Darkbloom didn’t join Autopilot: it couldn’t tell which models to keep serving. Nothing '
        'was changed.',
    ),
    (
        ('no verified downloaded models',),
        'Darkbloom didn’t join Autopilot: while checking your downloaded models, it found none '
        'it could use for the network. Nothing was changed.',
    ),
    (
        ('could not validate every enrolled model',),
        'Darkbloom didn’t join Autopilot: it couldn’t check every downloaded model. Nothing was '
        'changed.',
    ),
    (
        ('graceful-drain control', 'no fresh live provider identity'),
        'Darkbloom didn’t join Autopilot: it couldn’t pause its current work safely to restart. '
        'Nothing was changed.',
    ),
)

FINISH = 'Pick one model in Model controls to finish.'
FINISH_0915 = 'Once Darkbloom 0.9.16 installs, pick one model in Model controls to finish.'
NOT_ENROLLED = 'This Mac isn’t enrolled in Darkbloom Autopilot, so there’s nothing to turn off.'
MAC_ONLY = 'Turn off Autopilot in BloomGauge on the Mac.'


class Refused(ValueError):
    """Refused before anything was sent (the collector answers 400 with the words)."""


def config_autopilot(path):
    """provider.toml's `[backend.model_autopilot]` enabled and revision, and `[coordinator]`
    private_only, read line by line (no tomllib on the development Python). None when the
    file can't be read."""
    try:
        text = path.read_text()
    except (OSError, ValueError, AttributeError):
        return None
    found = {'enabled': None, 'revision': None, 'privateOnly': None}
    section = ''
    for line in text.splitlines():
        line = line.split('#', 1)[0].strip()
        if line.startswith('['):
            section = line.strip('[] ').replace(' ', '')
            continue
        if '=' not in line:
            continue
        key, value = (part.strip() for part in line.split('=', 1))
        if section == 'backend.model_autopilot' and key == 'enabled':
            found['enabled'] = value == 'true'
        elif section == 'backend.model_autopilot' and key == 'revision':
            found['revision'] = value.strip('"\'') or None
        elif section == 'coordinator' and key == 'private_only':
            found['privateOnly'] = value == 'true'
    return found


def _list(value):
    return [v for v in value if isinstance(v, str) and v] if isinstance(value, list) else []


_monotonic = time.monotonic  # the command stopwatch; a test that fakes time leaves it alone
ACTION_KIND = {'disable': 'autopilot-off', 'enable': 'autopilot-on'}
COMMAND_WHY = {'autopilot-off': 'user-off', 'autopilot-on': 'user-on'}
# darkbloom.cmd result of a join that never started (anything else it was told is 'refused').
NOT_SENT = {JOIN_WAIT_GAVE_UP: 'busy', ALREADY_ENROLLED: 'skipped', JOIN_CANCELLED: 'cancelled'}


def note_command(kind, result, seconds=0, model=None):
    bloom_events.emit(
        'darkbloom.cmd', kind=kind, model=model, why=COMMAND_WHY.get(kind), result=result,
        seconds=seconds,
    )  # fmt: skip


def timed_run(runner, kind, model, argv, **kwargs):
    """runner(argv, **kwargs) with one darkbloom.cmd event for it: how it ended and how long it
    took. What the runner returns or raises comes back unchanged."""
    started, word = _monotonic(), 'failed'
    try:
        done = runner(argv, **kwargs)
        word = 'ok' if getattr(done, 'returncode', 1) == 0 else 'failed'
        return done
    except subprocess.TimeoutExpired:
        word = 'timeout'
        raise
    finally:
        note_command(kind, word, _monotonic() - started, model)


def note_refused(data, error):
    """One darkbloom.cmd event for a Turn off or Join stopped before anything was sent."""
    try:
        kind = ACTION_KIND.get(data.get('action'))
        if isinstance(error, manager.Busy):
            word = 'busy'
        elif str(error) == NEEDS_0916 or 'can’t take commands' in str(error):
            word = 'refused-version'
        else:
            word = 'refused'
        if kind:
            note_command(kind, word)
    except Exception:
        pass


def logged_refusals(action):
    """AutopilotView.action, plus a note of each Turn off or Join it refuses (raised unchanged)."""

    @functools.wraps(action)
    def wrapper(self, data, source, remote=False):
        try:
            return action(self, data, source, remote)
        except (Refused, manager.Busy) as error:
            note_refused(data, error)
            raise

    return wrapper


class AutopilotView:
    def __init__(self, history, optimizer, home, clock=time.time, served=lambda: True):
        self.h = history
        self.o = optimizer
        self.home = home
        self.clock = clock
        self.served = served  # Darkbloom approved and serving once (darkbloom_card.served)
        self.lock = threading.RLock()
        self.latest = None  # (at, written_at, state)
        self.options = None  # (at, launch arguments)
        self.pruned = 0
        self.worker = None
        self.verify_seconds = VERIFY_SECONDS
        self.join_verify_seconds = JOIN_VERIFY_SECONDS
        self.join_warm_seconds = JOIN_WARM_SECONDS
        with self.h.lock:
            self.h.db.executescript("""CREATE TABLE IF NOT EXISTS autopilot_events(
                id INTEGER PRIMARY KEY,at REAL,kind TEXT,phase TEXT,models TEXT,
                command_id TEXT,reason TEXT,target TEXT,result TEXT,detail TEXT,key TEXT UNIQUE);
                CREATE INDEX IF NOT EXISTS autopilot_events_at ON autopilot_events(at);""")
            self.h.db.commit()
            last = {
                kind: self.h.db.execute(
                    'SELECT phase,models FROM autopilot_events WHERE kind=? '
                    'ORDER BY id DESC LIMIT 1',
                    (kind,),
                ).fetchone()
                for kind in ('phase', 'loaded')
            }
        self.last_phase = last['phase'][0] if last['phase'] else None
        self.last_loaded = json.loads(last['loaded'][1]) if last['loaded'] else None
        saved = self.h.cache(REQUESTS_KEY)
        self.requests = [
            r for r in (saved if isinstance(saved, list) else [])
            if isinstance(r, dict) and isinstance(r.get('id'), str)
        ][-REQUESTS_KEPT:]
        for r in self.requests:
            if r.get('status') == 'working' and r.get('stage') == 'waiting':
                # Closed while the join still waited for a quiet moment: nothing was sent.
                r.update(
                    status='failed',
                    detail='BloomGauge closed before joining started. Nothing was changed.',
                )
            elif r.get('status') == 'working':
                # BloomGauge closed before the command was checked; never re-sent.
                r.update(
                    status='unconfirmed',
                    detail='BloomGauge closed before it could check this change. Look at '
                    'the card for Autopilot’s current state.',
                )

    # --- reading ----------------------------------------------------------------------

    def launch_options(self, now):
        """The launch agent's arguments (`--config`), read at most once a minute."""
        if self.options and 0 <= now - self.options[0] < OPTIONS_SECONDS:
            return self.options[1]
        try:
            # Raw arguments: an enrolled Mac's agent lists every model, which read_options refuses.
            args = tuple(str(a) for a in self.o.read_agent().get('ProgramArguments', [])[1:])
        except Exception:
            args = ()
        self.options = (now, args)
        return args

    def read_raw(self):
        try:
            raw = self.o.read_state()
        except (OSError, ValueError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def compute(self, raw, now):
        return autopilot.state(raw, home=self.home, options=self.launch_options(now), now=now)

    def current(self, now=None, fresh=False):
        """The latest state: the collector's pass when recent, else read now."""
        now = self.clock() if now is None else now
        with self.lock:
            latest = self.latest
        if not fresh and latest and 0 <= now - latest[0] < 5:
            return latest[2]
        raw = self.read_raw()
        st = self.compute(raw, now)
        with self.lock:
            self.latest = (now, raw.get('written_at'), st)
        try:
            self.journal(st, now)  # a change first seen here is journaled too
        except Exception:
            log.exception('Autopilot journal failed')
        return st

    # --- the journal --------------------------------------------------------------------

    def observe(self, raw, now):
        """One collector pass: returns {enrolled, phase} for the report and journals changes.
        Never raises (a broken reading must not stop the collector)."""
        try:
            raw = raw if isinstance(raw, dict) else {}
            with self.lock:
                latest = self.latest
            if (
                latest
                and latest[1] == raw.get('written_at')
                and 0 <= now - latest[0] < OBSERVE_SECONDS
            ):
                st = latest[2]
            else:
                st = self.compute(raw, now)
                with self.lock:
                    self.latest = (now, raw.get('written_at'), st)
                self.journal(st, now)
            return {'enrolled': bool(st.get('enrolled')), 'phase': st.get('phase')}
        except Exception:
            log.exception('Autopilot reading failed')
            return {'enrolled': False, 'phase': None}

    def insert(self, now, kind, key, phase=None, models=None, command_id=None, reason=None,
               target=None, result=None, detail=None):
        with self.h.lock:
            self.h.db.execute(
                'INSERT OR IGNORE INTO autopilot_events(at,kind,phase,models,command_id,reason,'
                'target,result,detail,key) VALUES(?,?,?,?,?,?,?,?,?,?)',
                (now, kind, phase, None if models is None else json.dumps(models), command_id,
                 reason, target, result, detail, key),
            )
            if now - self.pruned >= PRUNE_SECONDS:
                self.h.db.execute('DELETE FROM autopilot_events WHERE at<?', (now - KEEP_SECONDS,))
                self.pruned = now
            self.h.db.commit()

    def journal(self, st, now):
        """Rows for what changed since the last pass, from a fresh reading only."""
        phase = st.get('phase')
        if st.get('stale') or phase not in PHASES:
            return
        enrolled_now = phase != 'off'
        with self.lock:
            last_phase, last_loaded = self.last_phase, self.last_loaded
        if phase != last_phase and (enrolled_now or last_phase not in (None, 'off')):
            self.insert(now, 'phase', 'phase:%s:%s:%d' % (last_phase, phase, int(now)),
                        phase=phase, result=last_phase)
            with self.lock:
                self.last_phase = phase
        if not enrolled_now:
            return
        loaded = sorted({r.get('model') for r in st.get('resident') or []
                         if isinstance(r, dict) and isinstance(r.get('model'), str)})
        if loaded != last_loaded:
            self.insert(now, 'loaded', 'loaded:%s:%d' % (','.join(loaded), int(now)),
                        phase=phase, models=loaded)
            with self.lock:
                self.last_loaded = loaded
        op = st.get('operation') if isinstance(st.get('operation'), dict) else {}
        command = op.get('commandId')
        if isinstance(command, str) and command:
            status = op.get('status') if isinstance(op.get('status'), str) else 'started'
            # Darkbloom's own words for a failure stay out of the journal (codes, not words).
            result = 'failed' if status.startswith('fail') else status[:32]
            self.insert(now, 'command', 'command:%s:%s' % (command[:80], result),
                        phase=phase, command_id=command[:80],
                        reason=op.get('reason') if isinstance(op.get('reason'), str) else None,
                        target=op.get('target') if isinstance(op.get('target'), str) else None,
                        models=_list(op.get('releasing')), result=result)

    def events(self, now, limit=EVENTS_SHOWN):
        with self.h.lock:
            rows = self.h.db.execute(
                'SELECT at,kind,phase,models,command_id,reason,target,result,detail '
                'FROM autopilot_events WHERE at>=? ORDER BY at DESC,id DESC LIMIT ?',
                (now - KEEP_SECONDS, limit),
            ).fetchall()
        return [
            {
                'at': r['at'],
                'kind': r['kind'],
                'phase': r['phase'],
                'models': json.loads(r['models']) if r['models'] else [],
                'reason': r['reason'],
                'target': r['target'],
                'result': r['result'],
                'detail': r['detail'],
            }
            for r in rows
        ]

    # --- GET /api/autopilot ---------------------------------------------------------------

    def own_command(self, now):
        """The person's latest Turn off: while it runs, and for RESULT_SECONDS after."""
        with self.lock:
            last = dict(self.requests[-1]) if self.requests else None
        if not last:
            return None
        finished = last.get('finishedAt') or 0
        if last.get('status') != 'working' and not 0 <= now - finished < RESULT_SECONDS:
            return None
        command = {k: last.get(k) for k in ('id', 'action', 'status', 'detail', 'at', 'finishedAt')}
        command['stage'] = self.join_stage(last)
        command['remaining'] = self.join_remaining(last)
        command['requestSeconds'] = (
            last.get('requestSeconds') if command['stage'] == 'waiting' else None
        )
        return command

    def join_remaining(self, record):
        """Requests Darkbloom is still waiting on while a Join drains (daemon-state's lifecycle
        `remaining`), else None."""
        if self.join_stage(record) != 'draining':
            return None
        lifecycle = self.read_raw().get('lifecycle')
        value = lifecycle.get('remaining') if isinstance(lifecycle, dict) else None
        return value if type(value) is int and 0 <= value <= 10000 else None

    def join_stage(self, record):
        """Where a running Join is, for the progress bar: 'draining' while Darkbloom's own drain
        runs (daemon-state says so), 'checking' while it checks the models and restarts (the
        command has not returned), 'confirming' once BloomGauge waits for the daemon's word.
        None for anything else (Turn off, a finished Join)."""
        if record.get('action') != 'enable' or record.get('status') != 'working':
            return None
        if record.get('stage') in ('waiting', 'confirming'):
            return record['stage']
        try:
            if manager.provider_busy(self.read_raw()) == 'draining':
                return 'draining'
        except Exception:
            log.exception('Could not read the provider drain')
        return 'checking'

    def view(self, remote=False, now=None, preview=False):
        now = self.clock() if now is None else now
        if preview:  # the setup preview shows nothing of this Mac
            return {'at': now, 'enrolled': False, 'phase': None, 'events': [], 'command': None,
                    'canDisable': False, 'canJoin': False, 'served': False,
                    'remote': bool(remote)}
        st = self.current(now)
        enrolled = bool(st.get('enrolled'))
        op = st.get('operation') if isinstance(st.get('operation'), dict) else None
        command = self.own_command(now)
        running = bool(command and command['status'] == 'working')
        disable_note = 'BloomGauge is turning Autopilot off.' if running else None
        can_join, join_note = self.join_offer(st, remote, running)
        return {
            'at': now,
            'enrolled': enrolled,
            'phase': st.get('phase'),
            'owner': st.get('owner'),
            'version': st.get('version') if isinstance(st.get('version'), str) else None,
            'cantTakeCommands': bool(st.get('cantTakeCommands')),
            'stale': bool(st.get('stale')),
            'models': len(_list(st.get('selected'))),
            'resident': [
                {
                    'model': r.get('model'),
                    'residentSeconds': r.get('residentSeconds'),
                    'idleSeconds': r.get('idleSeconds'),
                }
                for r in (st.get('resident') or [])[:8]
                if isinstance(r, dict) and isinstance(r.get('model'), str)
            ],
            'operation': None
            if not op
            else {
                'reason': op.get('reason'),
                'target': op.get('target'),
                'releasing': _list(op.get('releasing')),
            },
            'operationWords': autopilot.operation_words(op) if op else None,
            'events': self.events(now) if enrolled or self.last_phase else [],
            'command': command,
            'canDisable': enrolled and not running,  # the phone too (1.60)
            'disableNote': disable_note,
            'canJoin': can_join,
            'joinNote': join_note,
            'served': bool(self.served()),
            'remote': bool(remote),
        }

    # --- POST /api/autopilot --------------------------------------------------------------

    def save_requests(self):
        with self.lock:
            saved = [dict(r) for r in self.requests[-REQUESTS_KEPT:]]
        try:
            self.h.cache(REQUESTS_KEY, saved)
        except Exception:
            log.exception('Could not save the Autopilot request record')

    @logged_refusals
    def action(self, data, source, remote=False):
        if not isinstance(data, dict) or set(data) - {'switchTo'} != {'action', 'requestId'}:
            raise Refused('Refresh BloomGauge and try again.')
        kind = data.get('action')
        if kind not in ('disable', 'enable', 'cancel'):
            raise Refused('BloomGauge can only join or turn off Autopilot.')
        if kind == 'cancel':
            return self.cancel_join(data, source, remote)
        # "Turn off Autopilot and switch to X" from the model picker (Andrew, Oct 2): the same
        # Turn off, then that pick through the model controls' own checks (switch_after).
        switch = switch_request(data.get('switchTo')) if 'switchTo' in data else None
        if 'switchTo' in data and (kind != 'disable' or switch is None):
            raise Refused('Refresh BloomGauge and pick the model again.')
        try:
            request_id = str(uuid.UUID(data['requestId']))
        except (ValueError, TypeError, AttributeError):
            raise Refused('A valid request ID is required.') from None
        # The owner's phone may turn Autopilot off (1.60, Andrew Oct 14) and join it (Andrew,
        # Oct 24: the phone's Autopilot chip had no Confirm). Any other source is refused.
        if source not in ('mac', 'phone'):
            raise Refused(MAC_ONLY if kind == 'disable' else JOIN_MAC_ONLY)
        with self.lock:
            for old in self.requests:
                if old.get('id') == request_id:
                    if old.get('action') != kind:
                        raise Refused('This request ID was already used for a different command.')
                    # A lost reply: the same answer again, nothing sent twice.
                    return self.view(remote)
        now = self.clock()
        st = self.current(now, fresh=True)
        if kind == 'disable' and not st.get('enrolled') and not st.get('configEnrolled'):
            raise Refused(NOT_ENROLLED)
        if kind == 'enable':
            if st.get('enrolled'):
                raise Refused(ALREADY_ENROLLED)
            can_join, note = self.join_offer(st, False, False)
            if not can_join:
                raise Refused(note or 'Darkbloom Autopilot isn’t available on this Mac.')
            if not self.served():
                raise Refused('Finish setting up Darkbloom first.')
            models = join_models(st, self.read_raw())
            if not models:
                raise Refused(NO_MODEL)
            short = self.join_short(models, now)
            if short:
                raise Refused(JOIN_NO_MEMORY % short)
        o = self.o
        with o.lock:
            busy = o.manual_selection.busy_state(o.state)[1]
        updating = getattr(o, 'darkbloom_updating', None)
        busy = busy or (updating() if kind == 'enable' and callable(updating) else None)
        if busy:
            raise manager.Busy(busy)
        options = self.launch_options(now)
        with self.lock:
            other = getattr(o, 'worker', None)
            if (
                (self.worker and self.worker.is_alive())
                or o.command_lock.locked()
                or (other is not None and other.is_alive())
            ):
                raise manager.Busy(
                    'Another Darkbloom command is running. Try again when it finishes.'
                )
            record = {
                'id': request_id,
                'action': kind,
                'status': 'working',
                'detail': 'Turning off Autopilot…' if kind == 'disable' else JOIN_WORKING,
                'at': now,
                'finishedAt': None,
            }
            if kind == 'enable':
                record['stage'] = 'waiting'  # until run_join says the command was sent
            if switch:
                record['switchTo'] = switch
                record['source'] = source
                record['detail'] = 'Turning off Autopilot, then switching to %s…' % (
                    manager.model_name(o, switch['model'])
                )
            if kind == 'enable':
                # The pending marker and the command lock come only once the join may start
                # (run_join): while it waits for a running request, the Manager and Guardian
                # stay free to repair and the Mac keeps earning.
                target, args = self.run_join, (record, options, models)
            else:
                target = self.run_disable
                args = (record, options, bool(st.get('cantTakeCommands')))
            self.requests = (self.requests + [record])[-REQUESTS_KEPT:]
            self.worker = threading.Thread(target=target, args=args, daemon=True)
        self.save_requests()
        self.insert(now, kind, '%s:%s:working' % (kind, request_id), phase=st.get('phase'),
                    command_id=request_id, result='working')
        self.worker.start()
        return self.view(remote)

    def join_short(self, models, now):
        """How many GB (whole, at least 1) the saved `models` are short of free memory for the
        restart Join makes, else None: they fit, or it can't be told (a hardware reading older
        than HARDWARE_FRESH_SECONDS, a model without a memory estimate, three or more models, a
        Mac this view can't read). The same budget a switch uses (Optimizer.selection_budget,
        provider.toml's memory_reserve_gb included), nothing new. Unlike the Start of a stopped
        Mac, an unknown budget doesn't refuse: Join restarts a Mac that is serving, and the
        no-model alert is the net for what an estimate can't see."""
        o = self.o
        try:
            with o.lock:
                live = copy.deepcopy(o.live) or {}
                raw = copy.deepcopy(o.raw) or {}
            at = (live.get('hardware') or {}).get('at')
            if not isinstance(at, (int, float)) or isinstance(at, bool) or not math.isfinite(at):
                return None
            if not 0 <= now - at <= HARDWARE_FRESH_SECONDS:
                return None
            budget = o.selection_budget(selection_key(list(models)), live, raw, manual=True)
            if not budget:
                return None
            missing = budget['requiredGB'] - budget['afterUnloadGB']
            return max(1, round(missing)) if missing > 0 else None
        except Exception:
            log.exception('Join’s memory check could not be made')
            return None

    def join_offer(self, st, remote, running):
        """(canJoin, joinNote) for "Join Darkbloom Autopilot": on the Mac or the owner's
        phone, not enrolled, not private-only, Darkbloom 0.9.16 or later. 0.9.15 gets BK
        Guardian's sentence and older versions the update note instead of the button; nothing
        when Darkbloom's version is unknown."""
        if st.get('enrolled') or st.get('privateOnly'):
            return False, None
        version = st.get('version')
        parsed = autopilot.version_tuple(version)
        if not parsed:
            return False, None
        if st.get('cantTakeCommands') or parsed == (0, 9, 15):
            return False, autopilot.CANT_TAKE_TEXT % version
        if parsed < JOIN_VERSION:
            return False, NEEDS_0916
        if running:
            return False, None
        return True, None

    def finish(self, record, status, detail):
        now = self.clock()
        with self.lock:
            record.update(status=status, detail=detail, finishedAt=now)
        self.save_requests()
        self.insert(now, record['action'], '%s:%s:%s' % (record['action'], record['id'], status),
                    command_id=record['id'], result=status, detail=detail)
        with self.lock:
            self.latest = None  # the card reads the new state at once

    def run_disable(self, record, options, cant_take_commands):
        status, detail = (
            'failed',
            'BloomGauge couldn’t turn Autopilot off. Nothing else was changed. Try again in a '
            'minute.',
        )
        o = self.o
        try:
            if not o.command_lock.acquire(timeout=5):
                note_command('autopilot-off', 'busy')
                status, detail = (
                    'failed',
                    'Another Darkbloom command started first. Nothing was changed. Try again '
                    'when it finishes.',
                )
                return
            try:
                path = manager.config_path(self.home, options)
                before = config_autopilot(path) or {}
                argv = [str(o.binary), 'autopilot', 'disable']
                if any(v in ('--config', '-c') for v in options):
                    argv += ['--config', str(path)]
                log.info('Turning off Darkbloom Autopilot (the person’s confirmed choice)')
                result = timed_run(
                    o.runner,
                    'autopilot-off',
                    None,
                    argv,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=DISABLE_TIMEOUT,
                    check=False,
                )
                if getattr(result, 'returncode', 1) != 0:
                    status, detail = (
                        'failed',
                        'Darkbloom didn’t turn Autopilot off. Nothing else was changed. Try '
                        'again in a minute.',
                    )
                else:
                    status, detail = self.verify_disable(path, before, options, cant_take_commands)
            finally:
                o.command_lock.release()
        except subprocess.TimeoutExpired:
            status, detail = (
                'unconfirmed',
                'Darkbloom took too long to answer. Look at the card in a minute to see whether '
                'Autopilot is off.',
            )
        except Exception:
            log.exception('Turning off Autopilot failed')
        finally:
            if status == 'done' and record.get('switchTo'):
                detail = self.switch_after(
                    record['switchTo'], detail, record.get('source', 'mac')
                )
            self.finish(record, status, detail)
            log.info('Turning off Darkbloom Autopilot: %s', status)

    def switch_after(self, switch, detail, source='mac'):
        """Autopilot is off: the pick the person confirmed with it, sent as the model controls
        send it (manual_selection.admit: the same identity, memory, power, temperature and
        switch checks, refusals in their words), on a fresh reading. Returns the card's line."""
        o = self.o
        name = manager.model_name(o, switch['model'])
        selection = getattr(o, 'manual_selection', None)
        refusal = None
        try:
            if selection is None or not callable(getattr(selection, 'admit', None)):
                raise ValueError('Pick it in Model controls.')
            v = o.provider_control.inspect()
            from model_readiness import session_key

            body = {
                'action': 'select',
                'requestId': str(uuid.uuid4()),
                'model': switch['model'],
                'expectedProvider': v.get('version') or '',
                'expectedSession': session_key(v.get('raw') or {}),
                'verifyRuntime': bool(switch.get('verifyRuntime')),
            }
            if switch.get('trialHours') is not None:
                body['trialHours'] = switch['trialHours']
            o.next_identity = 0  # the pick re-checks this Mac's identity on the next pass
            selection.admit(body, source)
        except Exception as error:  # a refusal in its own words; nothing was switched
            refusal = str(error).strip() or 'BloomGauge couldn’t send it.'
            log.info('Switch after turning off Autopilot not sent: %s', refusal)
        if refusal:
            return 'Autopilot is off, but BloomGauge couldn’t switch to %s. %s' % (
                name,
                refusal if refusal.endswith(('.', '?', '!')) else refusal + '.',
            )
        return 'Autopilot is off. Switching to %s now.' % name

    def verify_disable(self, path, before, options, cant_take_commands):
        """provider.toml has a new revision with Autopilot off, and the daemon left Autopilot
        (or is finishing a command), within VERIFY_SECONDS."""
        deadline = time.monotonic() + self.verify_seconds
        finish = FINISH_0915 if cant_take_commands else FINISH
        saved = applied = False
        while True:
            after = config_autopilot(path) or {}
            saved = bool(
                after.get('revision')
                and after.get('revision') != before.get('revision')
                and after.get('enabled') is False
            )
            if saved:
                # The daemon's own word: the phase already follows the saved settings. Until
                # it does, this Turn off's config wins over it (autopilot.OWN_DISABLE_SECONDS).
                now = self.clock()
                autopilot.note_own_disable(after.get('revision'), now)
                st = autopilot.state(self.read_raw(), home=self.home, options=options, now=now)
                applied = st.get('daemonEnrolled') is not True
            if (saved and applied) or time.monotonic() >= deadline or self.o.stop.wait(0.5):
                break
        if saved and applied:
            return 'done', 'Autopilot is off. ' + finish
        if saved:
            return (
                'done',
                'Autopilot is off in Darkbloom’s settings; Darkbloom applies it within a '
                'minute. ' + finish,
            )
        return (
            'unconfirmed',
            'BloomGauge couldn’t confirm that Autopilot turned off. Nothing else was changed. '
            'Look at the card again in a minute.',
        )

    # --- Join -------------------------------------------------------------------------------

    def wait_to_join(self, record):
        """Waits for a quiet moment, then takes the command lock and the pending marker (which
        keep the Manager and Guardian out while Darkbloom drains and restarts). Returns
        (models, None) holding both, or (None, (status, detail)) holding neither. While a request
        runs (serving_now.join_wait) or another command does, nothing is held: the Mac keeps
        earning, the Guardian can repair, and the person can cancel. The models are read again
        at the end: a pick or a Manager move may have changed them while it waited."""
        o = self.o
        started = self.clock()
        while True:
            with self.lock:
                if record.get('cancel'):
                    return None, ('cancelled', JOIN_CANCELLED)
            now = self.clock()
            spell = serving_now.join_wait(o, None, now)
            if spell is None and o.command_lock.acquire(blocking=False):
                took = False
                try:
                    with o.lock:
                        other = getattr(o, 'worker', None)
                        if not o.state.get('pending') and not (other is not None and other.is_alive()):
                            st = self.current(now, fresh=True)
                            if st.get('enrolled'):
                                return None, ('failed', ALREADY_ENROLLED)
                            models = join_models(st, self.read_raw())
                            if not models:
                                return None, ('failed', NO_MODEL)
                            before = dict(o.state)
                            o.state['pending'] = {
                                'kind': 'provider',
                                'model': None,
                                'requestId': record['id'],
                                'at': now,
                            }
                            try:
                                o.save()
                            except Exception:
                                o.state = before
                                raise
                            took = True
                            return models, None
                finally:
                    if not took:
                        o.command_lock.release()
            with self.lock:
                record['stage'] = 'waiting'
                record['requestSeconds'] = (
                    max(0, int(now - spell['since'])) if spell and 'since' in spell else None
                )
            if now - started >= JOIN_WAIT_SECONDS:
                return None, ('failed', JOIN_WAIT_GAVE_UP)
            if o.stop.wait(JOIN_WAIT_TICK):
                return None, ('failed', 'BloomGauge closed before joining started. Nothing was changed.')

    def run_join(self, record, options, models):
        status, detail = 'failed', JOIN_FAILED
        o = self.o
        try:
            models, refused = self.wait_to_join(record)
            if refused:
                status, detail = refused
                note_command('autopilot-on', NOT_SENT.get(detail, 'refused'))
                return
            try:
                # The wait for a running request can be long: memory is looked at again, and
                # nothing is sent if the saved models no longer fit.
                short = self.join_short(models, self.clock())
                if short:
                    status, detail = 'failed', JOIN_NO_MEMORY % short
                    note_command('autopilot-on', 'refused')
                    return
                with self.lock:
                    record['stage'] = 'checking'
                    record['sentAt'] = self.clock()
                argv = join_argv(o.binary, models, options, self.home)
                if not join_argv_safe(argv):  # never --force or --no-autopilot
                    raise ValueError('unsafe argument')
                # BloomGauge's own start: the drain that follows is its own (manager.drain_owner),
                # and the restart budget's timeline records the person's command.
                note = getattr(o, 'note_command', None)
                if callable(note):
                    note('start', selection_key(list(models)))
                check = getattr(o, 'guardian_check', None)
                if callable(check):
                    check('provider.start', 'manual', 'Join Darkbloom Autopilot.',
                          record=True, action='start')
                log.info('Joining Darkbloom Autopilot (the person’s confirmed choice)')
                result = timed_run(
                    o.runner,
                    'autopilot-on',
                    models[0] if len(models) == 1 else None,
                    argv,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    timeout=JOIN_TIMEOUT,
                    check=False,
                )
                stderr = getattr(result, 'stderr', b'') or b''
                if isinstance(stderr, str):
                    stderr = stderr.encode('utf-8', 'replace')
                tail = bytes(stderr[-STDERR_TAIL:]).decode('utf-8', 'replace')
                with self.lock:
                    record['stage'] = 'confirming'
                code, took = getattr(result, 'returncode', 1), self.clock() - record['sentAt']
                # Only the exit code and the time are logged: Darkbloom's own text can name
                # Terminal commands and paths, so it is read for the plain words and dropped.
                log.info('Darkbloom’s join command ended: exit %s after %d s', code, took)
                status, detail = self.verify_join(code, tail, options, took)
            finally:
                o.command_lock.release()
        except subprocess.TimeoutExpired:
            status, detail = (
                'unconfirmed',
                'Darkbloom was still working after 20 minutes, so BloomGauge stopped waiting. '
                'Check again in a few minutes.',
            )
        except Exception:
            log.exception('Joining Autopilot failed')
        finally:
            with o.lock:
                if (o.state.get('pending') or {}).get('requestId') == record['id']:
                    o.state.pop('pending', None)
                    try:
                        o.save()
                    except Exception:
                        log.exception('Could not save the optimizer state after joining')
            self.finish(record, status, detail)
            log.info('Joining Darkbloom Autopilot: %s', status)

    def cancel_join(self, data, source, remote):
        """"Cancel" on a join that still waits for a request to end: nothing was sent, so it is
        simply dropped. Once Darkbloom has the command it can't be taken back (killing the CLI
        mid-drain can leave the provider drained)."""
        if set(data) != {'action', 'requestId'}:
            raise Refused('Refresh BloomGauge and try again.')
        if source not in ('mac', 'phone'):
            raise Refused(JOIN_MAC_ONLY)
        try:
            request_id = str(uuid.UUID(data['requestId']))
        except (ValueError, TypeError, AttributeError):
            raise Refused('A valid request ID is required.') from None
        with self.lock:
            record = next((r for r in self.requests if r.get('id') == request_id), None)
            if record is None or record.get('action') != 'enable':
                raise Refused('There is no join to cancel.')
            if record.get('status') != 'working':
                return self.view(remote)  # already over: the view says how
            if record.get('stage') != 'waiting':
                raise Refused(JOIN_TOO_LATE)
            record['cancel'] = True
        return self.view(remote)

    def joined_text(self):
        """Joined and confirmed. JOINED once a model is loaded; JOINED_EMPTY when Darkbloom writes
        its state, lists no model and still lists none after join_warm_seconds. A state without a
        warm-model list (an older Darkbloom) can't say, so JOINED as before: "your Mac keeps
        serving" is claimed only where nothing contradicts it."""
        deadline = time.monotonic() + self.join_warm_seconds
        while True:
            raw, now = self.read_raw(), self.clock()
            state = no_model_watch.reading(raw, now)
            if state == 'loaded' or (state is None and provider_reporting.state_fresh(raw, now)):
                return JOINED
            if time.monotonic() >= deadline or self.o.stop.wait(2):
                return JOINED_EMPTY if state == 'empty' else JOINED

    def verify_join(self, code, stderr, options, elapsed=0):
        """Enrolled in provider.toml and confirmed by a daemon writing now, within
        join_verify_seconds of the command's end; else Darkbloom's refusal in plain words."""
        deadline = time.monotonic() + self.join_verify_seconds
        while True:
            st = autopilot.state(
                self.read_raw(), home=self.home, options=options, now=self.clock()
            )
            if st.get('enrolled') and st.get('daemonEnrolled') is True and not st.get('stale'):
                return 'done', self.joined_text()
            if code != 0 and not st.get('enrolled'):
                break  # refused before anything was saved
            if time.monotonic() >= deadline or self.o.stop.wait(2):
                break
        if st.get('enrolled'):
            return 'unconfirmed', JOIN_UNCONFIRMED
        if code == 0:
            return 'unconfirmed', JOIN_UNCONFIRMED
        return 'failed', join_failure(stderr, elapsed)


def switch_request(value):
    """The pick sent with Turn off ({'model', 'verifyRuntime', 'trialHours'?}), else None."""
    if not isinstance(value, dict) or set(value) - {'model', 'verifyRuntime', 'trialHours'}:
        return None
    model, verify = value.get('model'), value.get('verifyRuntime', False)
    if not isinstance(model, str) or not 0 < len(model) <= 200 or not isinstance(verify, bool):
        return None
    out = {'model': model, 'verifyRuntime': verify}
    if 'trialHours' in value:
        hours = value['trialHours']
        if type(hours) is not int or hours not in (0,) + manager.TRIAL_HOURS:
            return None
        out['trialHours'] = hours
    return out


def join_models(st, raw):
    """The models Join keeps serving: the saved selection (`[backend] enabled_models`, else
    `model`), else the models loaded now, else the one Darkbloom reports serving. Model ids
    only (never anything that reads as a flag)."""
    raw = raw if isinstance(raw, dict) else {}
    loaded = [r.get('model') for r in st.get('resident') or [] if isinstance(r, dict)]
    for candidates in (st.get('savedSelection'), loaded, [raw.get('current_model')]):
        models = []
        for m in candidates if isinstance(candidates, list) else []:
            if isinstance(m, str) and m and not m.startswith('-') and len(m) <= 512:
                if m not in models:
                    models.append(m)
        if models:
            return models
    return []


def join_argv(binary, models, options, home):
    """`darkbloom start --autopilot --model <m> [--model <m2>]` (+ the launch agent's
    --config)."""
    argv = [str(binary), 'start', '--autopilot']
    for model in models:
        argv += ['--model', model]
    if any(v in ('--config', '-c') for v in options):
        argv += ['--config', str(manager.config_path(home, options))]
    return argv


def join_argv_safe(argv):
    """Join's own check (autopilot.unsafe_argv refuses every enrollment flag, and Join needs
    exactly one --autopilot): no --force, no --no-autopilot, and nothing but --model and
    --config with their values."""
    flags = [a for a in argv[3:] if isinstance(a, str) and a.startswith('-')]
    return (
        argv[1:3] == ['start', '--autopilot']
        and argv.count('--autopilot') == 1
        and all(f in ('--model', '--config') for f in flags)
        and '--force' not in argv
        and not any('no-autopilot' in str(a) for a in argv)
    )


def join_failure(stderr, elapsed=0):
    """Darkbloom's refusal while joining, in plain words (which step failed), else a generic
    sentence. Never Darkbloom's own text: it can name Terminal commands. No known refusal after
    the drain's 10 minutes: a request that would not finish (inferred from the time alone)."""
    text = ' '.join((stderr or '').lower().split())
    for needles, words in JOIN_FAILURES:
        if any(n in text for n in needles):
            return words
    return DRAIN_GAVE_UP if elapsed >= DRAIN_GAVE_UP_SECONDS else JOIN_FAILED
