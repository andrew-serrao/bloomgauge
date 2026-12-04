"""Keep my model loaded (Guardian G2): Darkbloom's idle-memory policy as a BloomGauge setting.

Darkbloom pays the base reward only while a model is loaded (d-inference
coordinator/payments/baserewards: a reward snapshot needs ModelLoaded; the CLI itself says
"Base rewards pause while unloaded"). Its shipped default unloads a model after 60 minutes
without requests (`[backend] idle_timeout_mins` = 60), and on a lightly used network nothing
may load it again for hours. This setting, recommended for a Mac that mostly earns, sets the
policy to "always ready" with Darkbloom's own command, `darkbloom idle keep-loaded`. It
remembers the policy it replaced (history cache CACHE_KEY) and puts it back with `darkbloom
idle unload-after N` when turned off, unless the policy was changed in Darkbloom meanwhile: a
choice made there is always kept, and while the setting is on such a change turns it off.

It is on by default for a brand-new install only (Andrew, Sep 30): BloomGauge's true first
launch on this Mac (first_launch). It then takes the same path as turning it on (a waiting
change that apply() writes, remembering the policy it replaces). An existing Mac keeps its
setting (off unless the user turned it on), and a policy chosen in Darkbloom (anything but 0
or its default 60, as manager.idle_unload_chosen reads it) turns the default off unwritten.
BloomGauge's first-run screen calls first_start() before Darkbloom's first start, so that
start reads the policy and no restart is needed.

Darkbloom reads the policy only when the provider starts ("Changes apply after `darkbloom
restart`", IdleCommand.swift). BloomGauge never interrupts a loaded model for it: it restarts
Darkbloom once, the next time the model it serves sits unloaded (nothing earns or runs then),
on Darkbloom 0.9.10 or later, which loads the selected models on every start. Otherwise the
policy applies at Darkbloom's next restart, whoever makes it. The write and the restart follow
the single-writer protocol of every provider command (command lock, pending marker, worker
slot, update reservation) and wait out a drain, a load, a switch and Darkbloom's own
verification.

Guardian code is private: shared modules import this one optionally.
"""

import copy
import hashlib
import json
import logging
import math
import re
import subprocess
import threading
import time
import uuid

import bloom_events
import bloom_log  # noqa: F401  (quiet until the app configures logging)
import manager
from autopilot import NothingSent  # AutopilotOwns, DarkbloomCantTakeCommands: nothing was sent
from model_combinations import members, same_selection, selection_key
from model_readiness import session_key
from serving_trust import daemon_authorized, daemon_verifying

log = logging.getLogger('bloom.guardian_idle')


def enrolled(raw):
    """Darkbloom Autopilot is on in any phase (guardian_modes.autopilot: daemon-state's
    `autopilot_state` or `autopilot`, `autopilot_phase`); False when that can't be read."""
    try:
        from guardian_modes import autopilot
    except Exception:
        return False
    try:
        return bool(autopilot(raw))
    except Exception:
        return False

CACHE_KEY = 'guardian-keep-loaded'
SETUP_KEY = 'setup-v1'  # setup.Setup's first-run record, written before the optimizer starts
DEFAULT_MINUTES = manager.IDLE_DEFAULT_MINUTES  # IdleUnloadPolicy.defaultMinutes
MAX_MINUTES = 7 * 24 * 60  # IdleUnloadPolicy.maxMinutes
CLI_SECONDS = 20
READ_SECONDS = 120  # the policy is read again at most this often (the CLI takes ~0.4 s)
PRELOAD_VERSION = (0, 9, 10)  # every start loads the selected models (CHANGELOG, #1202)
RESTART_GAP_SECONDS = 6 * 3600  # at most one restart for this setting in 6 hours
UNLOAD_WINDOW_SECONDS = 7 * 86400
UNLOAD_MERGE_SECONDS = 10 * 60  # one unload seen twice (the activity log and live)
RECOMMEND_UNLOADS = 2
UNLOADS_KEPT = 20
REQUESTS_KEPT = 16
RESULT_SECONDS = 86400  # how long a finished change's message stays in the view
PENDING_KIND = 'keep-loaded'
EVENT_KIND = 'keep-loaded'
OUTCOMES = ('started', 'sent', 'failed', 'deferred', 'refused')  # refused: nothing sent
RESULTS = ('waiting', 'done', 'failed')
# The manager's reload after an idle unload (manager.ManagerControl.reloaded) says this.
RELOAD_EVENT = '%after Darkbloom unloaded it while idle%'

REASON = (
    'Darkbloom pays the base reward only while a model is loaded. Recommended if this Mac '
    'mostly earns. The model stays in memory while idle.'
)
ON = 'On. Darkbloom keeps the model loaded while it runs.'
# A restart starts a new session (verified again, routing evidence reset): done while the
# model sits unloaded, it interrupts no work, but it isn't free (Review C4).
PENDING = (
    'Saved. Darkbloom applies it after a restart: BloomGauge restarts it once, the next time '
    'the model sits unloaded, so no work is interrupted.'
)
PENDING_OLD = 'Saved. Darkbloom applies it the next time it restarts.'
UNSUPPORTED = (
    'Darkbloom’s idle setting could not be read. Update Darkbloom, then try again.'
)


class Deferred(Exception):
    """Something changed before the restart; nothing was sent."""


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def minutes_value(value):
    """An idle window in minutes as Darkbloom accepts it (0 = always ready), else None."""
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_MINUTES:
        return None
    return value


def window(minutes):
    """Darkbloom's wording (IdleUnloadPolicy.formatWindow): 30 min, 1 h, 1 h 30 min."""
    if minutes < 60:
        return '%d min' % minutes
    hours, rest = divmod(minutes, 60)
    return '%d h' % hours if not rest else '%d h %d min' % (hours, rest)


def describe(minutes):
    """What Darkbloom does with an idle model under this policy."""
    if minutes == 0:
        return 'keeps the model loaded'
    return 'unloads the model after %s without requests' % window(minutes)


def flag_value(args, *names):
    """The last value of a launch-agent flag (`--config PATH`, `--idle-timeout N`), or None."""
    values = [args[i + 1] for i, v in enumerate(args[:-1]) if v in names]
    return values[-1] if values else None


def config_flags(args):
    """`--config PATH` when the launch agent names one, so the CLI reads the same file."""
    path = flag_value(args, '--config', '-c')
    return ['--config', path] if path else []


def legacy_minutes(args):
    """A launch agent from before Darkbloom 0.8.14 carries `--idle-timeout N`; its launchd
    child uses it only while provider.toml doesn't set idle_timeout_mins (StartCommand.swift,
    idleTimeoutPinned)."""
    try:
        return minutes_value(int(flag_value(args, '--idle-timeout')))
    except (TypeError, ValueError):
        return None


def parse_status(text):
    """`darkbloom idle status --json` (IdleCommand.swift, IdlePolicyReport) as {'minutes',
    'pinned'}; None when it isn't that report."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return None
    minutes = minutes_value(data.get('idleTimeoutMins')) if isinstance(data, dict) else None
    if minutes is None:
        return None
    pinned = data.get('pinned')
    return {'minutes': minutes, 'pinned': pinned if isinstance(pinned, bool) else None}


def read_cli(runner, binary, args):
    """Darkbloom's reading of its idle policy: (policy or None, supported). `supported` is
    False when this CLI has no `darkbloom idle status --json` (added in 0.9.0, #813) or its
    reply isn't the report, None when the command could not run at all (try again later)."""
    try:
        result = runner(
            [str(binary), 'idle', 'status', '--json', *config_flags(args)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=CLI_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None, None
    if getattr(result, 'returncode', None) != 0:
        return None, False
    policy = parse_status(getattr(result, 'stdout', None))
    return policy, policy is not None


def read_toml(home, args):
    """provider.toml's policy, read directly and never written: Darkbloom's default when the
    file or the key is absent, None when it can't be read."""
    try:
        value = manager.toml_idle(home, args)
    except FileNotFoundError:
        value = None
    except (OSError, ValueError):
        return None
    if value is None:
        return {'minutes': DEFAULT_MINUTES, 'pinned': False}
    try:
        minutes = minutes_value(int(value.strip().strip('"\'')))
    except ValueError:
        return None
    return None if minutes is None else {'minutes': minutes, 'pinned': True}


def write_cli(runner, binary, args, minutes):
    """`darkbloom idle keep-loaded` (0) or `darkbloom idle unload-after N`: Darkbloom's own
    locked read-modify-write of provider.toml. Raises when the command fails."""
    command = ['keep-loaded'] if minutes == 0 else ['unload-after', str(int(minutes))]
    started, result = time.monotonic(), 'failed'
    try:
        runner(
            [str(binary), 'idle', *command, *config_flags(args)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=CLI_SECONDS,
            check=True,
        )
        result = 'ok'
    except subprocess.TimeoutExpired:
        result = 'timeout'
        raise
    finally:
        bloom_events.emit(
            'darkbloom.cmd',
            kind='idle',
            why='idle',
            result=result,
            seconds=time.monotonic() - started,
        )


def effective(policy, args):
    """The minutes the provider follows: provider.toml's value, else a legacy launch-agent
    flag, else Darkbloom's default."""
    if policy.get('pinned') is False:
        legacy = legacy_minutes(args)
        if legacy is not None:
            return legacy
    return policy['minutes']


def version(raw):
    found = re.match(r'(\d+)\.(\d+)\.(\d+)', str((raw or {}).get('version') or ''))
    return tuple(int(v) for v in found.groups()) if found else None


def process_start(raw):
    """When the provider process that wrote this state started (it read provider.toml then)."""
    raw = raw if isinstance(raw, dict) else {}
    identity = raw.get('process_identity')
    micros = identity.get('start_time_micros') if isinstance(identity, dict) else None
    if finite(micros) and micros > 0:
        return micros / 1e6
    return raw['started_at'] if finite(raw.get('started_at')) else None


def resting(raw, control=None, settings=None):
    """The model Darkbloom serves sits unloaded while the provider is settled: after an idle
    unload, or a load that never came. Nothing earns then and nothing runs, so a restart
    costs nothing. A load failure, a drain, a load or a switch is not resting. `control`
    (the manager's ManagerControl) drops a load error older than the model's last load in
    this session, as the manager does (loaded_since_error, B21)."""
    from optimizer import drained_idle

    if not isinstance(raw, dict):
        return False
    selected = members(selection_key(raw.get('advertised_models')))
    warm = raw.get('warm_models') if isinstance(raw.get('warm_models'), list) else []
    failure = raw.get('last_model_load_error')
    failure = failure if isinstance(failure, dict) else {}
    failed = bool(
        failure.get('model') in selected
        and finite(failure.get('at'))
        and failure['at'] >= (raw.get('started_at') or 0)
    )
    if failed and control is not None and control.loaded_since_error(settings or {}, raw):
        failed = False  # B21, Sep 30: the model loaded and served after that error
    return bool(
        selected
        and not all(m in warm for m in selected)
        and raw.get('inference_active') is False
        and not raw.get('startup_preload_pending_models')
        and manager.provider_busy(raw) is None
        and not drained_idle(raw)
        and not failed
    )


def first_launch(history):
    """BloomGauge's true first launch on this Mac: this run opened a history database with no
    data in it (History.fresh), and Setup's own first-run check (setup-v1, decided once before
    the optimizer writes its defaults) found no earlier install and no finished setup. An
    existing Mac that never touched this setting is not new."""
    if getattr(history, 'fresh', False) is not True:
        return False
    try:
        setup = history.cache(SETUP_KEY)
    except Exception:
        return False
    return bool(
        isinstance(setup, dict)
        and setup.get('existingInstall') is False
        and setup.get('completed') is False
    )


def load(value):
    """The saved memory, repaired field by field (a bad value is dropped, never trusted)."""
    value = value if isinstance(value, dict) else {}
    previous = value.get('previous')
    if isinstance(previous, dict) and minutes_value(previous.get('minutes')) is not None:
        pinned = previous.get('pinned')
        previous = {
            'minutes': previous['minutes'],
            'pinned': pinned if isinstance(pinned, bool) else None,
        }
    else:
        previous = None
    result = value.get('result')
    if not (
        isinstance(result, dict)
        and result.get('status') in RESULTS
        and isinstance(result.get('detail'), str)
        and finite(result.get('at'))
    ):
        result = None
    unloads = value.get('unloads') if isinstance(value.get('unloads'), list) else []
    requests = value.get('requests') if isinstance(value.get('requests'), list) else []
    return {
        'enabled': value.get('enabled') is True,
        # On by default (a brand-new install) and not written yet: a policy chosen in
        # Darkbloom turns it off unwritten (turn_on). Any choice the user makes ends it.
        'byDefault': value.get('byDefault') is True and value.get('enabled') is True,
        'previous': previous,
        'changedAt': value['changedAt'] if finite(value.get('changedAt')) else None,
        'appliedAt': value['appliedAt'] if finite(value.get('appliedAt')) else None,
        'restartAt': value['restartAt'] if finite(value.get('restartAt')) else None,
        'restartOutcome': value.get('restartOutcome')
        if value.get('restartOutcome') in OUTCOMES
        else None,
        'unloads': sorted(t for t in unloads if finite(t))[-UNLOADS_KEPT:],
        'dismissedAt': value['dismissedAt'] if finite(value.get('dismissedAt')) else None,
        'requests': [
            {'id': r['id'], 'signature': r['signature']}
            for r in requests
            if isinstance(r, dict)
            and isinstance(r.get('id'), str)
            and isinstance(r.get('signature'), str)
        ][-REQUESTS_KEPT:],
        'result': result
        and {'status': result['status'], 'detail': result['detail'], 'at': result['at']},
    }


class KeepLoaded:
    """The setting, its memory and its one restart. The optimizer's loop calls tick(), its
    control projection view() and the control API action()."""

    def __init__(self, optimizer):
        self.o = optimizer
        saved = optimizer.h.cache(CACHE_KEY)
        self.memory = load(saved)
        self.policy = None  # the latest reading (refresh)
        self.supported = None  # does this CLI have `darkbloom idle`? (the last CLI reading)
        self.cli_at = None  # when the CLI was last asked
        self.seen = None  # (session, model loaded) at the last tick: idle-unload detection
        self.seeded = False
        self.applier = None  # the thread that writes a change the user just made
        self.again = False
        if saved is None and first_launch(optimizer.h):
            self.default_on(time.time())
        try:
            self.refresh(time.time(), cli=False)
        except Exception:
            log.exception('Keep my model loaded: first reading failed')

    def default_on(self, now):
        """A brand-new install: on, as if turned on (action) but with no request. The loop's
        reconcile (or first_start) writes it like any waiting change; nothing runs here."""
        with self.o.lock:
            self.memory.update(
                enabled=True,
                byDefault=True,
                dismissedAt=now,
                result={
                    'status': 'waiting',
                    'detail': 'Saving the change in Darkbloom’s settings…',
                    'at': now,
                },
            )
            self.save()
        log.info('Keep my model loaded is on by default (a new install)')

    # -- memory and messages ------------------------------------------------------------

    def save(self):
        with self.o.lock:
            self.o.h.cache(CACHE_KEY, self.memory)

    def note(self, status, detail, now):
        """The latest change's result. 'waiting' never replaces a finished result: only a new
        action (or the change finishing) does."""
        with self.o.lock:
            current = self.memory.get('result') or {}
            if status == 'waiting' and current.get('status') not in (None, 'waiting'):
                return copy.deepcopy(current)
            self.memory['result'] = {'status': status, 'detail': detail, 'at': now}
            self.save()
            return copy.deepcopy(self.memory['result'])

    def event(self, now, model, text):
        """One line in the activity log (the optimizer's events)."""
        o = self.o
        with o.lock:
            live = o.live or {}
            account = live.get('account') or o.state.get('account') or ''
            device = live.get('device') or o.state.get('device') or ''
        try:
            o.store.event(account, device, now, EVENT_KIND, model, manager.readable(text))
        except Exception:
            log.exception('Keep my model loaded: activity log entry not saved')

    # -- reading the policy -------------------------------------------------------------

    def agent_args(self):
        """The launch agent's arguments (for `--config` and a legacy `--idle-timeout`)."""
        try:
            args = self.o.read_agent().get('ProgramArguments')
        except Exception:
            return []
        return [str(a) for a in args] if isinstance(args, list) else []

    def refresh(self, now, force=False, args=None, cli=True):
        """Read the policy again, at most every READ_SECONDS unless forced: through Darkbloom's
        CLI while the setting is on or BloomGauge changed the policy, else provider.toml
        directly (a file read, no command). A forced reading returns None when it failed; the
        view keeps the last good one."""
        with self.o.lock:
            policy = self.policy
            wanted = self.memory['enabled'] or self.memory['previous'] is not None
            asked = self.cli_at
        use_cli = cli and (force or wanted)
        if not force and use_cli and self.o.command_lock.locked():
            use_cli = False  # a command may be writing provider.toml: read it afterwards
        if not force and policy and 0 <= now - policy['at'] < READ_SECONDS:
            if (
                not use_cli
                or policy['source'] == 'cli'
                or (asked is not None and 0 <= now - asked < READ_SECONDS)
            ):
                return copy.deepcopy(policy)
        if args is None:
            args = self.agent_args()
        reading, source, supported = None, 'toml', None
        if use_cli:
            with self.o.lock:
                self.cli_at = now
            reading, supported = read_cli(self.o.runner, self.o.binary, args)
            source = 'cli'
        if reading is None:
            reading, source = read_toml(self.o.home, args), 'toml'
        fresh = None
        if reading is not None:
            fresh = {
                **reading,
                'effective': effective(reading, args),
                'source': source,
                'at': now,
            }
        with self.o.lock:
            if supported is not None:
                self.supported = supported
            if fresh is not None:
                self.policy = fresh
            return copy.deepcopy(fresh if force or fresh is not None else self.policy)

    # -- guards -------------------------------------------------------------------------

    def busy(self, raw, holding=False):
        """Why no provider command may run now (the checks every provider command makes), or
        None. `holding`: the caller holds the command lock."""
        o = self.o
        with o.lock:
            if o.stop.is_set():
                return 'BloomGauge is closing.'
            if o.update_guard.active():
                return 'BloomGauge is installing an update.'
            if (
                o.state.get('pending')
                or o.state.get('requestedModel')
                or (o.worker and o.worker.is_alive())
            ):
                return 'A model change is in progress.'
            if o.warmup_worker and o.warmup_worker.is_alive():
                return 'BloomGauge is checking that the model is warm.'
            if not holding and o.command_lock.locked():
                return 'Another Darkbloom command is running.'
        state = manager.provider_busy(raw if isinstance(raw, dict) else {})
        if state == 'draining':
            return 'Darkbloom is finishing accepted work.'
        if state:
            return 'Darkbloom is loading or switching a model.'
        return None

    # -- the control API ----------------------------------------------------------------

    def action(self, data, source='mac'):
        """{'action': 'keep-loaded', 'requestId', 'enabled': bool} turns the setting on or off;
        {'action': 'keep-loaded', 'requestId', 'dismiss': true} dismisses the recommendation.
        The change itself is written by a short worker (start_apply); a retried request ID
        answers again without acting twice."""
        if not isinstance(data, dict) or data.get('action') != 'keep-loaded':
            raise ValueError('Unsupported setting.')
        keys = set(data)
        if keys == {'action', 'requestId', 'enabled'}:
            if type(data['enabled']) is not bool:
                raise ValueError('Choose on or off.')
        elif keys == {'action', 'requestId', 'dismiss'}:
            if data['dismiss'] is not True:
                raise ValueError('Invalid request.')
        else:
            raise ValueError('Keep my model loaded takes on or off and a request ID.')
        try:
            request_id = str(uuid.UUID(data['requestId']))
        except (ValueError, TypeError, AttributeError):
            raise ValueError('A valid request ID is required.') from None
        signature = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        now = time.time()
        o = self.o
        with o.lock:
            m = self.memory
            old = next((r for r in m['requests'] if r['id'] == request_id), None)
            if old:
                if old['signature'] != signature:
                    raise ValueError('This request ID was already used for another action.')
                return self.view(now)
            m['requests'] = (m['requests'] + [{'id': request_id, 'signature': signature}])[
                -REQUESTS_KEPT:
            ]
            if 'dismiss' in data:
                m['dismissedAt'] = now
                self.save()
                return self.view(now)
            m['enabled'] = data['enabled']
            m['byDefault'] = False  # the user's own choice now
            if data['enabled'] and m['dismissedAt'] is None:
                m['dismissedAt'] = now  # the recommendation is answered
            m['result'] = {
                'status': 'waiting',
                'detail': 'Saving the change in Darkbloom’s settings…',
                'at': now,
            }
            self.save()
        log.info(
            'Keep my model loaded turned %s from the %s', 'on' if data['enabled'] else 'off', source
        )
        self.start_apply()
        return self.view(now)

    def start_apply(self):
        """Write the change off the request thread; a change made meanwhile runs after it."""
        with self.o.lock:
            if self.applier is not None and self.applier.is_alive():
                self.again = True
                return
            self.again = False
            self.applier = threading.Thread(target=self.applying, daemon=True)
            self.applier.start()

    def applying(self):
        while True:
            try:
                self.apply(time.time())
            except Exception:
                log.exception('Keep my model loaded: saving the change failed')
                self.note('failed', 'Could not save the change. Try again.', time.time())
            with self.o.lock:
                if not self.again:
                    return
                self.again = False

    # -- writing the policy -------------------------------------------------------------

    def apply(self, now, raw=None):
        """Bring Darkbloom's saved policy in line with the setting now, unless a provider
        command, switch, drain, load or update is under way: then it waits for the loop.
        Returns the result."""
        o = self.o
        if raw is None:
            with o.lock:
                raw = copy.deepcopy(o.raw) or {}
        later = ' BloomGauge saves the setting right after.'
        reason = self.busy(raw)
        if reason:
            return self.note('waiting', reason + later, now)
        if not o.command_lock.acquire(blocking=False):
            return self.note('waiting', 'Another Darkbloom command is running.' + later, now)
        try:
            reason = self.busy(raw, holding=True)
            if reason:
                return self.note('waiting', reason + later, now)
            with o.lock:
                enabled = self.memory['enabled']
                previous = copy.deepcopy(self.memory['previous'])
            if not enabled and previous is None:
                return self.turn_off(now, [], None, None)  # nothing to put back
            args = self.agent_args()
            policy = self.refresh(now, force=True, args=args)
            with o.lock:
                supported = self.supported
            if policy is None or policy['source'] != 'cli':
                if supported is False:
                    return self.refused(UNSUPPORTED, now)
                return self.note('waiting', 'Waiting to read Darkbloom’s idle setting.', now)
            if enabled:
                return self.turn_on(now, args, policy, previous)
            return self.turn_off(now, args, policy, previous)
        finally:
            o.command_lock.release()

    def turn_on(self, now, args, policy, previous):
        """On by default, a policy chosen in Darkbloom wins (nothing written); otherwise the
        write below, the same for a default and for the user's own choice."""
        o = self.o
        with o.lock:
            by_default = self.memory['byDefault']
        if by_default and previous is None and policy['effective'] not in (0, DEFAULT_MINUTES):
            return self.chosen_in_darkbloom(policy, now)
        result = self.write_on(now, args, policy, previous)
        if by_default and (result or {}).get('status') == 'done':
            with o.lock:
                self.memory['byDefault'] = False  # saved in Darkbloom: an ordinary "on" now
                self.save()
        return result

    def write_on(self, now, args, policy, previous):
        o = self.o
        if policy['minutes'] == 0:
            with o.lock:
                if previous is not None and self.memory['changedAt'] is None:
                    # BloomGauge's own write went through before the app closed.
                    self.memory.update(changedAt=now, appliedAt=None)
                    self.save()
                ours = self.memory['changedAt'] is not None
            return self.note('done', PENDING if ours else ON, now)
        before = {'minutes': policy['effective'], 'pinned': policy['pinned']}
        with o.lock:
            self.memory['previous'] = before  # remembered before anything changes
            self.save()
        try:
            write_cli(o.runner, o.binary, args, 0)
        except (OSError, subprocess.SubprocessError):
            log.warning('Keep my model loaded: darkbloom idle keep-loaded failed')
        after = self.refresh(now, force=True, args=args)
        if after is None or after['source'] != 'cli':
            return self.note('waiting', 'Waiting to read Darkbloom’s idle setting.', now)
        if after['minutes'] != 0:
            return self.refused(
                'Darkbloom did not accept the change; its idle setting is unchanged. Try again.',
                now,
            )
        with o.lock:
            self.memory.update(changedAt=now, appliedAt=None, restartAt=None, restartOutcome=None)
            self.save()
        self.event(
            now,
            None,
            'Keep my model loaded is on: Darkbloom’s idle setting is now “always ready” (before, '
            'it %s). Darkbloom applies it after its next restart.' % describe(before['minutes']),
        )
        return self.note('done', PENDING, now)

    def refused(self, detail, now):
        """Turning on did not happen: the setting stays off, with the reason. A default the
        user never chose goes off quietly (the view still says why when it can't be read)."""
        with self.o.lock:
            quiet = self.memory['byDefault']
            if self.memory['enabled'] and self.memory['changedAt'] is None:
                self.memory.update(enabled=False, previous=None, byDefault=False)
                if quiet:
                    self.memory['result'] = None
                self.save()
        if quiet:
            log.info('Keep my model loaded: off, not on by default (%s)', detail)
            return None
        return self.note('failed', detail, now)

    def chosen_in_darkbloom(self, policy, now):
        """On by default, but the user chose an idle policy in Darkbloom (provider.toml, or a
        legacy --idle-timeout): their choice wins, so the setting goes off with nothing written
        and the view shows their policy ("as set in Darkbloom")."""
        with self.o.lock:
            self.memory.update(enabled=False, byDefault=False, previous=None, result=None)
            self.save()
        log.info(
            'Keep my model loaded: not on by default, Darkbloom %s as set there',
            describe(policy['effective']),
        )
        return None

    def first_start(self, wait=CLI_SECONDS):
        """For BloomGauge's first-run screen, right before Darkbloom's first `darkbloom start`:
        write a change that is still waiting (the default on a new install) now, through the
        same path (apply), so that start reads the policy and no restart is needed (restart()
        sees a provider started after the change). Waits up to `wait` seconds for a command
        that holds the lock; returns the view."""
        deadline = time.monotonic() + wait
        while not self.o.stop.is_set():
            with self.o.lock:
                m = self.memory
                due = m['enabled'] and m['changedAt'] is None
                waiting = (m.get('result') or {}).get('status') == 'waiting'
            if not (due and waiting):
                break
            result = self.apply(time.time())
            if (result or {}).get('status') != 'waiting' or time.monotonic() >= deadline:
                break
            self.o.stop.wait(0.5)
        return self.view()

    def turn_off(self, now, args, policy, previous):
        o = self.o

        def forget():
            with o.lock:
                self.memory.update(
                    previous=None,
                    changedAt=None,
                    appliedAt=None,
                    restartAt=None,
                    restartOutcome=None,
                )
                self.save()

        restored = (
            'Keep my model loaded is off. Darkbloom’s earlier idle setting is back: it %s. That '
            'applies after Darkbloom’s next restart; until then the model stays loaded.'
        )
        if previous is None:
            forget()
            return self.note('done', 'Off.', now)
        if policy['minutes'] == previous['minutes'] and policy['minutes'] != 0:
            forget()  # BloomGauge's own restore went through before its reading failed
            return self.note('done', restored % describe(previous['minutes']), now)
        if policy['minutes'] != 0:
            # Changed in Darkbloom since (or never written): keep what it has.
            forget()
            return self.note(
                'done',
                'Off. Darkbloom’s idle setting was changed outside BloomGauge, so it stays as it '
                'is: Darkbloom %s.' % describe(policy['effective']),
                now,
            )
        target = previous['minutes']
        if target == 0:
            forget()
            return self.note('done', ON.replace('On.', 'Off.'), now)
        try:
            write_cli(o.runner, o.binary, args, target)
        except (OSError, subprocess.SubprocessError):
            log.warning('Keep my model loaded: darkbloom idle unload-after failed')
        after = self.refresh(now, force=True, args=args)
        if after is None or after['source'] != 'cli':
            return self.note('waiting', 'Waiting to read Darkbloom’s idle setting.', now)
        if after['minutes'] != target:
            return self.note(
                'failed',
                'Could not put Darkbloom’s earlier idle setting back (unload after %d min). Try '
                'again.' % target,
                now,
            )
        forget()
        text = restored % describe(target)
        self.event(now, None, text)
        return self.note('done', text, now)

    # -- the loop -----------------------------------------------------------------------

    def tick(self, settings, live, raw, now):
        """The optimizer's loop, every tick in every mode, before any model decision. True
        when this tick started the restart that applies the setting."""
        try:
            self.seed(now)
            self.observe(raw, now)
            self.refresh(now)
            self.reconcile(raw, now)
            return self.restart(settings, live, raw, now)
        except Exception:
            log.exception('Keep my model loaded: tick failed')
            return False

    def reconcile(self, raw, now):
        """Finish a change that had to wait, and step aside when the policy was changed in
        Darkbloom after BloomGauge set it."""
        with self.o.lock:
            m = self.memory
            policy = self.policy
            waiting = (m.get('result') or {}).get('status') == 'waiting'
            applying = self.applier is not None and self.applier.is_alive()
            overridden = bool(
                m['enabled']
                and m['changedAt'] is not None
                and policy
                and policy['source'] == 'cli'
                and policy['at'] > m['changedAt']
                and policy['minutes'] != 0
            )
        if overridden and not applying:
            self.confirm_override(now)
        elif waiting and not applying:
            self.apply(now, raw)

    def confirm_override(self, now):
        """Read the policy again under the command lock (BloomGauge writes only under it), so
        a reading taken while BloomGauge itself was writing is never mistaken for the user's."""
        o = self.o
        if not o.command_lock.acquire(blocking=False):
            return
        try:
            policy = self.refresh(now, force=True)
            with o.lock:
                m = self.memory
                changed = m['enabled'] and m['changedAt'] is not None
            if changed and policy and policy['source'] == 'cli' and policy['minutes'] != 0:
                self.step_aside(policy, now)
        finally:
            o.command_lock.release()

    def step_aside(self, policy, now):
        text = (
            'Darkbloom’s idle setting was changed outside BloomGauge: it now %s. Keep my model '
            'loaded is off, and BloomGauge leaves that choice as it is.'
            % describe(policy['effective'])
        )
        with self.o.lock:
            self.memory.update(
                enabled=False,
                previous=None,
                changedAt=None,
                appliedAt=None,
                restartAt=None,
                restartOutcome=None,
                result={'status': 'done', 'detail': text, 'at': now},
            )
            self.save()
        self.event(now, None, text)

    def seed(self, now):
        """Once per run: idle unloads the manager already reloaded (its activity log), so the
        recommendation doesn't wait for new ones."""
        if self.seeded:
            return
        self.seeded = True
        h = self.o.h
        try:
            with h.lock:
                rows = h.db.execute(
                    "SELECT at FROM opt_events WHERE kind='manager' AND at>=? AND at<=? "
                    'AND detail LIKE ?',
                    (now - UNLOAD_WINDOW_SECONDS, now, RELOAD_EVENT),
                ).fetchall()
        except Exception:
            log.exception('Keep my model loaded: reading past idle unloads failed')
            return
        if any([self.remember_unload(at, now, save=False) for (at,) in rows]):
            self.save()

    def remember_unload(self, at, now, save=True):
        """Count an idle unload (once, however often it is seen). True when it is new."""
        if not finite(at):
            return False
        with self.o.lock:
            kept = [
                t
                for t in self.memory['unloads']
                if 0 <= now - t < UNLOAD_WINDOW_SECONDS and t <= now
            ]
            if any(abs(t - at) < UNLOAD_MERGE_SECONDS for t in kept):
                self.memory['unloads'] = kept
                return False
            self.memory['unloads'] = sorted(kept + [at])[-UNLOADS_KEPT:]
            if save:
                self.save()
            return True

    def observe(self, raw, now):
        """Count idle unloads for the recommendation: within one provider session, the model
        Darkbloom serves went from loaded to unloaded with nothing running or loading."""
        raw = raw if isinstance(raw, dict) else {}
        written = raw.get('written_at')
        if not finite(written) or not -5 < now - written < 15:
            return
        selected = members(selection_key(raw.get('advertised_models')))
        if not selected:
            self.seen = None
            return
        warm = raw.get('warm_models') if isinstance(raw.get('warm_models'), list) else []
        loaded = all(m in warm for m in selected)
        was, self.seen = self.seen, (session_key(raw), loaded)
        if not (
            was
            and was[0] == self.seen[0]
            and was[1]
            and not loaded
            and resting(raw, getattr(self.o, 'manager', None))
        ):
            return
        with self.o.lock:
            policy = self.policy
        if policy and policy['effective'] == 0:
            return  # always ready: something else unloaded it
        self.remember_unload(now, now)

    # -- the one restart ----------------------------------------------------------------

    def restart(self, settings, live, raw, now):
        """Restart Darkbloom once so it reads the saved policy: only while the model it serves
        sits unloaded, at most every RESTART_GAP_SECONDS. True when the restart started."""
        with self.o.lock:
            m = self.memory
            enabled, changed, applied, last = (
                m['enabled'],
                m['changedAt'],
                m['appliedAt'],
                m['restartAt'],
            )
            policy = self.policy
        if not enabled or changed is None or applied is not None:
            return False
        start = process_start(raw)
        if start is not None and start > changed:
            self.mark_applied(now)
            return False
        if not policy or policy['minutes'] != 0:
            return False
        if finite(last) and 0 <= now - last < RESTART_GAP_SECONDS:
            return False
        if self.hold(settings, live, raw, now):
            return False
        return self.dispatch(live, raw, now)

    def hold(self, settings, live, raw, now):
        """Why the restart waits, or None. It never runs while a model is loaded, in a legacy
        test or automatic plan, during a manager excursion or recovery (their own switches
        restart Darkbloom), on a stale or offline reading, during a command, drain, load or
        verification, in heat, during a Darkbloom outage, without memory for the model, with
        the launch agent disabled (a stop), or when the shared restart budget says wait
        (Autopilot, a stop, the caps, back-off, quarantine: budget())."""
        o = self.o
        raw = raw if isinstance(raw, dict) else {}
        if enrolled(raw):
            # Its restart is `darkbloom start --model`: never while Darkbloom Autopilot is on, in
            # any phase (0.9.16 no longer refuses it: it rewrites the enrolled Mac's models).
            return 'Darkbloom Autopilot is on, and this restart would name a model'
        if settings.get('mode') != 'observe' and not manager.active(settings):
            return 'a scheduled test or automatic plan is running'
        m = settings.get('manager') if isinstance(settings.get('manager'), dict) else {}
        excursion = (m.get('excursion') or {}).get('target')
        if manager.active(settings) and (excursion or m.get('recovery')):
            # An unloaded excursion target sends the manager home, and its switch applies the
            # policy; a recovery is the manager's own restore.
            return 'the manager is trying another model or recovering'
        known = version(raw)
        if known is None or known < PRELOAD_VERSION:
            return 'this Darkbloom does not load the model when it starts'
        if not resting(raw, getattr(o, 'manager', None), settings):
            return 'the model is loaded'
        if not live or not finite(live.get('at')) or not -5 < now - live['at'] < 10:
            return 'waiting for fresh readings'
        if not (live.get('provider') or {}).get('online'):
            return 'Darkbloom is not running'
        if not live.get('account') or not live.get('device'):
            return 'waiting for this Mac’s identity'
        if not finite(raw.get('written_at')) or not -5 < now - raw['written_at'] < 15:
            return 'waiting for fresh readings'
        selection = selection_key(raw.get('advertised_models'))
        if not 1 <= len(members(selection)) <= 2:
            return 'Darkbloom serves more than two models'
        # The restart sends `--model` for what Darkbloom serves now, which rewrites
        # provider.toml's list: it waits while that list names other models (saved but not
        # applied yet), so it never replaces your list with this one (Review A4).
        args = self.agent_args()[3:]
        listed = manager.toml_models(o.home, args)
        if listed and selection_key(list(dict.fromkeys(listed))) != selection:
            return 'provider.toml lists models Darkbloom hasn’t started with yet'
        reason = self.busy(raw)
        if reason:
            return reason
        if not daemon_authorized(raw) or daemon_verifying(raw):
            return 'Darkbloom is not verified yet'
        if (live.get('hardware') or {}).get('thermal') in ('Serious', 'Critical'):
            return 'the Mac is hot'
        health = getattr(o, 'network_health', None)
        if health is not None:
            try:
                if health.outage(now, model=selection):
                    return 'Darkbloom has a network problem'
            except Exception:
                log.exception('Keep my model loaded: network health unavailable')
                return 'network health unavailable'
        budget = o.selection_budget(selection, live, raw)
        credit = o.purge_credit(selection, live, now) if budget else 0
        if not budget or budget['afterUnloadGB'] + credit < budget['requiredGB']:
            return 'not enough free memory to load the model'
        if o.service_disabled() is not False:
            return 'the launch agent is disabled'
        return self.budget(selection, raw)

    def budget(self, selection, raw, record=False):
        """The shared restart budget (guardian_budget, Optimizer.guardian_check): why the restart
        waits, or None. A repair of a model that sits unloaded (no base reward), but not an
        urgent one: the manager's local reload is the fast path, so no pass past the hourly cap.
        Its G1 scope holds the restart under Autopilot and while Darkbloom is stopped. `record`:
        the command is about to be sent. Permissive without the budget (or if it fails)."""
        check = getattr(self.o, 'guardian_check', None)
        if not callable(check):
            return None
        try:
            refused = check(
                'guardian.keep-loaded',
                'recovery',
                'Keep my model loaded: restart once so Darkbloom keeps %s loaded.' % selection,
                target=selection,
                raw=raw,
                record=record,
                action='restart',
                down=False,
            )
        except Exception:
            log.exception('Keep my model loaded: the restart budget is unavailable')
            return None
        return refused if isinstance(refused, str) and refused else None

    def dispatch(self, live, raw, now):
        """Start the restart in the optimizer's worker slot, with its pending marker."""
        o = self.o
        selection = selection_key(raw.get('advertised_models'))
        key = session_key(raw)
        with o.lock:
            if (
                o.update_guard.active()
                or o.state.get('pending')
                or o.state.get('requestedModel')
                or (o.worker and o.worker.is_alive())
                or (o.warmup_worker and o.warmup_worker.is_alive())
                or o.command_lock.locked()
                or o.stop.is_set()
            ):
                return False
            self.memory.update(restartAt=now, restartOutcome='started')  # before it runs
            self.save()
            o.state['pending'] = {
                'kind': PENDING_KIND,
                'model': selection,
                'previous': selection,
                'at': now,
                'session': key,
            }
            o.save()
            o.status = 'switching'
            o.detail = manager.readable(
                'Darkbloom unloaded %s while idle. Restarting Darkbloom once so it keeps the '
                'model loaded from now on (Keep my model loaded).' % selection
            )
            o.worker = threading.Thread(
                target=self.run_restart,
                args=(selection, key, live['account'], live['device']),
                daemon=False,
            )
            o.worker.start()
        return True

    def run_restart(self, selection, key, account, device):
        """Worker: the same launch settings and model, started again (`darkbloom start`, as
        every restore sends it; `darkbloom restart` while Darkbloom serves every downloaded
        model by its own setting: Optimizer.restart_same), after the same checks under the
        command lock."""
        o = self.o
        outcome = 'failed'
        detail = manager.readable(
            'Restarting Darkbloom after it unloaded %s did not work. Keep my model loaded '
            'applies the next time Darkbloom restarts.' % selection
        )
        control = getattr(o, 'manager', None)
        try:
            with o.command_lock:
                current, options, environment = o.read_options()
                raw = o.read_state()
                with o.lock:
                    ours = (o.state.get('pending') or {}).get('kind') == PENDING_KIND
                if (
                    o.stop.is_set()
                    or not ours
                    or current != selection
                    or session_key(raw) != key
                    or not same_selection(raw, selection)
                    or not resting(raw, control, {'account': account, 'device': device})
                    or o.service_disabled() is not False
                    or enrolled(raw)  # Autopilot came on: no `start --model`
                ):
                    raise Deferred('Darkbloom changed before the restart; nothing was sent.')
                refused = self.budget(selection, raw, record=True)  # it counts once allowed
                if refused:
                    raise Deferred(refused)
                with o.lock:
                    o.warmup = {}
                if control is not None:
                    # BloomGauge's own command: a provider it leaves stopped is started again.
                    control.commanded(selection, time.time())
                o.purge_before_load(selection)  # best effort; needs the cleanup permission
                # `start --model` for what Darkbloom serves now; a plain `darkbloom restart`
                # while it serves every downloaded model by its own setting (enabled_models =
                # []): `--model` would turn that into a fixed list (B52, Optimizer.restart_same).
                o.restart_same(
                    selection,
                    options,
                    environment,
                    'guardian.keep-loaded',
                    'Keep my model loaded: Darkbloom reads its idle setting when it starts',
                    raw=raw,
                )
                outcome = 'sent'
                detail = manager.readable(
                    'Darkbloom unloaded %s while idle. BloomGauge restarted Darkbloom so it '
                    'keeps the model loaded from now on (Keep my model loaded).' % selection
                )
        except Deferred as error:
            outcome, detail = 'deferred', str(error)
        except NothingSent as error:
            # Optimizer.command refused before sending anything (AutopilotOwns: Darkbloom
            # Autopilot is on; DarkbloomCantTakeCommands: 0.9.15). Not a failure, and no retry
            # until RESTART_GAP_SECONDS (the restart time stays set).
            outcome, detail = 'refused', str(error)
            log.info('Keep my model loaded: Darkbloom took no restart (%s)', getattr(error, 'code', ''))
        except subprocess.TimeoutExpired:
            log.warning('Keep my model loaded: the restart timed out')
        except Exception:
            log.exception('Keep my model loaded: the restart failed')
        finally:
            self.restarted(outcome, detail, selection, account, device)

    def restarted(self, outcome, detail, selection, account, device):
        o = self.o
        now = time.time()
        with o.lock:
            if (o.state.get('pending') or {}).get('kind') == PENDING_KIND:
                o.state.pop('pending', None)
            o.status = 'optimizing' if manager.active(o.state) else 'observing'
            o.detail = detail
            o.previous = None
            o.idle_since = None
            o.next_identity = 0  # verify the new session soon
            self.memory['restartOutcome'] = outcome
            if outcome == 'deferred':
                self.memory['restartAt'] = None  # nothing was sent: the next unload may try
            o.save()
            self.save()
        if outcome != 'deferred':
            try:
                o.store.event(account, device, now, EVENT_KIND, selection, detail)
            except Exception:
                log.exception('Keep my model loaded: activity log entry not saved')

    def mark_applied(self, now):
        with self.o.lock:
            if self.memory['appliedAt'] is not None:
                return
            self.memory['appliedAt'] = now
            self.memory['result'] = {'status': 'done', 'detail': ON, 'at': now}
            self.save()
        self.event(now, None, 'Darkbloom restarted and now keeps the model loaded.')

    # -- the view -----------------------------------------------------------------------

    def view(self, now=None):
        """For the control status (`keepLoaded`); cheap: no command, no file read."""
        now = time.time() if now is None else now
        o = self.o
        with o.lock:
            m = copy.deepcopy(self.memory)
            policy = copy.deepcopy(self.policy)
            supported = self.supported
            restarting = (o.state.get('pending') or {}).get('kind') == PENDING_KIND
            raw = o.raw if isinstance(o.raw, dict) else {}
            start, known = process_start(raw), version(raw)
        unloads = [t for t in m['unloads'] if 0 <= now - t < UNLOAD_WINDOW_SECONDS]
        minutes = policy['effective'] if policy else None
        state, detail = self.state(m, policy, supported, restarting, start, known, now)
        recommended = bool(
            not m['enabled']
            and m['dismissedAt'] is None
            and len(unloads) >= RECOMMEND_UNLOADS
            and minutes == DEFAULT_MINUTES
            and supported is not False
        )
        return {
            'enabled': m['enabled'],
            'state': state,
            'detail': detail,
            'reason': REASON,
            'policy': None
            if minutes is None
            else {
                'minutes': minutes,
                'chosen': minutes not in (0, DEFAULT_MINUTES),
                'summary': 'Darkbloom %s.' % describe(minutes),
            },
            'recommended': recommended,
            'recommendation': (
                'Darkbloom unloaded this Mac’s model %d times in the last 7 days. Each time, the '
                'base reward stopped until a model was loaded again.' % len(unloads)
            )
            if recommended
            else None,
            'unloads': len(unloads),
            'canChange': state != 'restarting',
            'lastRequestId': m['requests'][-1]['id'] if m['requests'] else None,
            'at': now,
        }

    def state(self, m, policy, supported, restarting, start, known, now):
        """(state, plain sentence) for the view."""
        result = m.get('result') or {}
        recent = bool(result) and 0 <= now - result['at'] < RESULT_SECONDS
        unsaved = bool(m['enabled'] and m['changedAt'] is None)
        if restarting:
            return 'restarting', 'Restarting Darkbloom so it keeps the model loaded.'
        if result.get('status') == 'waiting':
            return 'saving', result['detail']
        if result.get('status') == 'failed' and (recent or unsaved):
            return 'error', result['detail']
        if not m['enabled'] and supported is False and m['previous'] is None:
            return 'unsupported', UNSUPPORTED
        if policy is None:
            return 'checking', 'Reading Darkbloom’s idle setting…'
        if m['enabled']:
            changed = m['changedAt']
            if unsaved and policy['minutes'] != 0:
                return 'error', 'Not saved in Darkbloom yet. Turn it off and on again to retry.'
            if changed is None or m['appliedAt'] is not None or (start or 0) > changed:
                return 'on', ON
            if m['restartOutcome'] == 'failed':
                return 'pending', (
                    'Saved, but restarting Darkbloom did not work. It applies the next time '
                    'Darkbloom restarts.'
                )
            if known is None or known < PRELOAD_VERSION:
                return 'pending', PENDING_OLD
            return 'pending', PENDING
        if recent and result.get('status') == 'done' and result['detail'] != 'Off.':
            return 'off', result['detail']
        minutes = policy['effective']
        if minutes == 0:
            return 'off', 'Darkbloom already keeps the model loaded (its own setting).'
        if minutes == DEFAULT_MINUTES:
            return 'off', 'Off. Darkbloom %s, its default.' % describe(minutes)
        return 'off', 'Off. Darkbloom %s, as set in Darkbloom.' % describe(minutes)
