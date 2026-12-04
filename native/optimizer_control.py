"""Small cached controls and a bounded, explicit enable intent.

HTTP reads never build earnings summaries or inspect the provider. All provider
inspection, readiness checks and optional Start dispatch run in the worker.
An unfinished intent is cancelled on restart; an old request ID never replays.
"""

import copy
import logging
import bloom_log  # noqa: F401

log = logging.getLogger('bloom.optimizer_control')
import hashlib
import json
import math
import threading
import time
import uuid
import autopilot
import bloom_events
import control_log
import explore
import manager
import serving_now
import switch_rules
from demand_optimizer import policy as demand_policy
from model_combinations import members, same_selection, selection_key
from model_readiness import session_key
from manual_selection import manual_trial_view
from serving_now import admission_shut
from serving_trust import daemon_verifying
from provider_control import (
    ENDPOINT_CODE,
    EndpointSetup,
    Refusal,
    autopilot_view,
    endpoint_setup_blocked,
    multi_model_notice,
    wider_list_notice,
)

INTENT_SECONDS = 600
MANAGER_ON_ROUNDS = 2  # a Manager On over a running Darkbloom waits up to 3 x INTENT_SECONDS
# A blocked On is reported this long after it failed, then the Control tab reads plain Manual.
BLOCKED_SECONDS = 1800
# The event log's WHY word for a block (bloom_events.WHY); any other code is just 'blocked'.
BLOCK_WHY = {'timeout': 'readiness-timeout', 'interrupted': 'operation-interrupted'}
CACHE_SECONDS = 15
PLAN_FIELDS = (
    'models',
    'startedAt',
    'originalModel',
    'expectedModel',
    'lastSwitchAt',
    'account',
    'device',
    'demandPolicy',
)


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def waited_seconds(op, now):
    """Seconds since On was asked for, for the event log; None when it can't be told."""
    try:
        return now - op['at']
    except Exception:
        return None


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(',', ':')).encode()
    ).hexdigest()


def operation_text(o, state, raw):
    """Why On waits for a provider operation (the 'operation' blocker), in plain words: what
    runs, what it waits for, and what to do next (Oct 24). On is not queued behind it: an On
    binds the provider session and launch it was given (advance), which the operation replaces."""
    from optimizer import shown, switching_by

    pending = state.get('pending') or {}
    model = pending.get('model') or state.get('requestedModel')
    target = shown(o, model) if model else 'a model'
    if pending.get('kind') == 'model-slots':
        what = 'BloomGauge is restarting Darkbloom to apply Models held at once'
    elif pending or state.get('requestedModel'):
        if pending:
            by = switching_by(pending, state)
        else:  # queued: your pick, or BloomGauge's restore ('restore', 'manual-recovery')
            by = 'you' if state.get('requestedKind') in ('manual', 'manual-trial-return') else 'bloomgauge'
        what = {
            'you': 'Your switch to %s is running' % target,
            'manager': 'The Manager is switching to %s' % target,
            'optimizer': 'The Manager is switching to %s' % target,
        }.get(by, 'BloomGauge is switching to %s' % target)
    else:
        what = 'BloomGauge is finishing a Darkbloom command'
    wait = (
        ' Darkbloom is finishing a request first and takes no new work until it ends.'
        if raw.get('inference_active') is True and admission_shut(raw)
        else ''
    )
    return '%s.%s Turn the Manager on again when it finishes.' % (what, wait)


def saved_plan(state):
    return finite(state.get('startedAt'))


def scope_error(current, policy):
    """Why automatic control can't take this serving selection, or None. The manager holds
    one model or a pair without gemma (manager.hold_error); legacy follows one model."""
    if manager.enabled(policy):
        return manager.hold_error(current)
    if len(members(current)) != 1:
        return 'Automatic demand following needs one serving model. Choose one in the manual model controls in Control → Now; multi-model reporting stays available.'
    return None


UNCHECKED = 'Waiting to check the serving model’s warm-up.'
PASSIVE_WARM = 'Loaded · Darkbloom reports the model warm.'
PASSIVE_LOADING = 'Waiting for Darkbloom to load the model.'
PASSIVE_CLEARING = (
    'The Darkbloom network is still clearing this Mac to serve (it checks each new session).'
)
PASSIVE_OFFLINE = 'Waiting for Darkbloom to come online.'


def own_change(o, state=None):
    """BloomGauge's own switch, pick, start, command or warm-up is under way: its own warm-up
    check follows it. Caller holds o.lock."""
    state = o.state if state is None else state
    worker, warming = getattr(o, 'worker', None), getattr(o, 'warmup_worker', None)
    commanding = getattr(o, 'command_lock', None)
    return bool(
        state.get('pending')
        or state.get('requestedModel')
        or (worker and worker.is_alive())
        or (warming and warming.is_alive())
        or (commanding is not None and commanding.locked())
    )


def outside_warmup(raw, model, now):
    """The warm-up view of a provider session BloomGauge has no warm-up result for, read from
    Darkbloom's own daemon-state (never a request). Darkbloom restarted without BloomGauge (its
    self-update, a crash restart, its own restart) and BloomGauge's check never ran for the new
    session (B57 report, Oct 8: an M4 Max serving Gemma read "Not earning since 10:51 PM" and
    this wait all night after Darkbloom 0.9.18 restarted itself). The serving model loaded in a
    fresh reading, online, cleared to serve and taking work (manager.loaded) is 'ready' with
    `passive` (Darkbloom's word, not BloomGauge's check); otherwise it waits, in true words.

    For the page only. optimizer.warmup, which Guardian, the stall ladder, statistics and
    measuring read, is never changed, and this is never 'warming' (busy: it holds the ladder)."""
    raw = raw if isinstance(raw, dict) else {}
    selected = members(model)
    warm = raw.get('warm_models') if isinstance(raw.get('warm_models'), list) else []
    if not selected:
        return {'status': 'waiting', 'detail': UNCHECKED}
    if not all(m in warm for m in selected):
        return {'status': 'waiting', 'detail': PASSIVE_LOADING}
    if (raw.get('trust') or {}).get('status') != 'online':
        return {'status': 'waiting', 'detail': PASSIVE_OFFLINE}
    if daemon_verifying(raw):
        return {'status': 'waiting', 'detail': PASSIVE_CLEARING}
    if manager.loaded(raw, now)[0]:
        return {'status': 'ready', 'detail': PASSIVE_WARM, 'passive': True}
    return {'status': 'waiting', 'detail': UNCHECKED}


def warmup_view(warmup, provider, raw, current, now=None, own=False):
    """Warm-up status only when it belongs to the serving model and this provider session.
    Without one, Darkbloom's own reading (outside_warmup), except while BloomGauge's own change
    is under way (`own`: its check follows); never a stale 'ready'."""
    if provider.get('status') != 'running':
        return {}
    source = provider.get('raw') or raw
    warmup = warmup if isinstance(warmup, dict) else {}
    # The serving model is what Darkbloom advertises (the record's own key, tick_prewarm); the
    # launch agent's model only when it advertises none it can name (B57: a launch agent that
    # names another model, or 3+, must not hide a ready result for what Darkbloom serves). While
    # BloomGauge's own change runs, a launch agent already naming its target still waits.
    named, current = current, selection_key(source.get('advertised_models')) or current
    if (
        not warmup
        or warmup.get('session') != session_key(source)
        or warmup.get('model') != current
        or (own and named and warmup.get('model') != named)
    ):
        if own:
            return {'status': 'waiting', 'detail': UNCHECKED}
        return outside_warmup(source, current, time.time() if now is None else now)
    view = {key: value for key, value in warmup.items() if key in ('status', 'detail')}
    warm = source.get('warm_models') if isinstance(source.get('warm_models'), list) else []
    if view.get('status') == 'ready' and not all(m in warm for m in members(current)):
        view.update(
            status='cold',
            detail='Darkbloom unloaded the model after warm-up. Its idle-memory policy is preserved.',
        )
    return view


class OptimizerControl:
    def __init__(self, optimizer):
        self.o = optimizer
        self.cache_lock = threading.Lock()
        self.wake = threading.Event()
        self.deadline = None
        stored = optimizer.h.cache('optimizer-control') or {}
        self.requests = stored.get('requests', [])[-32:]
        self.operation = stored.get('operation')
        if self.operation and self.operation.get('status') in ('pending', 'starting', 'waiting'):
            self.block(
                'BloomGauge restarted before On was ready. Review the current status, then turn On again.',
                'interrupted',
            )
        self.view = {
            'at': 0,
            'controlVersion': '',
            'providerVersion': None,
            'currentModel': None,
            'providerRunning': False,
            'canOptimize': False,
            'actualMode': optimizer.state.get('mode', 'observe'),
            'operation': None,
            'lastRequestId': None,
            'hasSavedPlan': saved_plan(optimizer.state),
            'firstPlan': optimizer.state.get('startedAt') is None,
            'selected': [],
            'models': [],
            'demandPolicy': copy.deepcopy(optimizer.state.get('demandPolicy', {})),
            # The effective strategy, so the On card never guesses from a missing key.
            'strategy': manager.strategy(optimizer.state.get('demandPolicy')),
            'warmup': {},
            'manager': None,
            'automatic': {
                'mode': 'manual',
                'phase': 'waiting',
                'detail': 'Reading this Mac’s provider status.',
                'canEnable': False,
            },
        }
        self.context = None

    def save(self):
        self.o.h.cache(
            'optimizer-control', {'requests': self.requests, 'operation': self.operation}
        )

    def snapshot(self):
        with self.cache_lock:
            return copy.deepcopy(self.view)

    def intent_current(self, intent_id):
        with self.o.lock:
            return bool(
                self.operation
                and self.operation.get('id') == intent_id
                and self.operation.get('status') in ('pending', 'starting', 'waiting')
                and time.time() < self.operation['expiresAt']
                and self.deadline is not None
                and time.monotonic() < self.deadline
                and not self.o.stop.is_set()
            )

    def cancel(self, detail, keep=None):
        """Called by every manual/legacy pause or provider-control admission."""
        with self.o.lock:
            if (
                self.operation
                and self.operation.get('id') != keep
                and self.operation.get('status') in ('pending', 'starting', 'waiting')
            ):
                self.operation.update(status='cancelled', detail=detail)
                self.deadline = None
                self.save()
                self.note_step('turn-on', 'cancelled')
                with self.cache_lock:
                    self.view['automatic'] = {
                        'mode': 'manual',
                        'phase': 'manual',
                        'detail': detail,
                        'canEnable': False,
                    }
                self.wake.set()

    def projection(self, now):
        """Background only: inspect provider and project bounded, history-free data."""
        o = self.o
        try:
            provider = o.provider_control.inspect()
            provider_issue = None
        except (OSError, ValueError, TypeError, KeyError):
            provider = {
                'status': 'unknown',
                'version': None,
                'model': None,
                'options': [],
                'environment': {},
                'raw': {},
            }
            provider_issue = 'Set up Darkbloom on this Mac, then refresh its status.'
        # Darkbloom set to serve 3+ models: a plain message, never a request to retry. It
        # blocks On only while Darkbloom serves that list instead of the launch agent's model.
        several = multi_model_notice(o.home, provider['options'])
        if provider_issue and several:
            provider_issue = several
        # The same while Darkbloom still offers three or more models and the launch agent names
        # fewer (Autopilot's Turn off leaves its whole set up until the next start): On used to be
        # accepted and then blocked ("The saved plan, provider or account changed"), with Manual
        # saying nothing (Jason, 1.61.0). Its own code: a pick replaces that list, so Change model
        # is not held back by it (mode_confirm.manager).
        wider = (
            wider_list_notice(provider.get('model'), provider['raw'])
            if provider['status'] == 'running'
            else None
        )
        following = bool(
            several
            and provider['status'] == 'running'
            and not same_selection(provider['raw'], provider.get('model'))
        )
        # Darkbloom Autopilot (enrolled, any phase) owns the model selection, or 0.9.15 takes no
        # commands: On is refused with its code (autopilot.py), never sent as a start.
        ap_state = None
        if not provider_issue:
            try:
                ap_state = o.provider_control.autopilot(provider)
            except Exception:
                ap_state = None
        ap_refused = autopilot.refusal(ap_state) if ap_state else None
        # An On blocked on the endpoint setup shows today's setup status: nothing once it is set
        # up, the cause and manual fix after repeated failures.
        setup = o.endpoint_notice(provider['options'])
        # Oct 24: what On's own admission (Optimizer.demand_resume_context) refuses for good
        # blocks On here too, so the page never takes an On that blocks later. A refusal On
        # waits out (Refusal.wait) doesn't: over a running Darkbloom that wait never times out.
        admission = None
        if provider['status'] == 'running' and not provider_issue:
            with o.lock:
                saved = copy.deepcopy(o.state)
            if saved.get('mode', 'observe') == 'observe' and saved_plan(saved):
                serves = selection_key(provider['raw'].get('advertised_models'))
                try:
                    o.demand_resume_context(saved, serves or provider.get('model'))
                except Refusal as error:
                    admission = None if error.wait else error
                except Exception:
                    admission = None  # its other errors are On's own to report
        with o.lock:
            state = copy.deepcopy(o.state)
            live = copy.deepcopy(o.live) or {}
            raw = copy.deepcopy(o.raw)
            op = copy.deepcopy(self.operation)
            pending = bool(op and op.get('status') in ('pending', 'starting', 'waiting'))
            rows = o.candidates({}, {}, live, state)
            models = [
                {key: row.get(key) for key in ('id', 'name', 'available', 'reason', 'selected')}
                for row in rows
            ]
            actual = state.get('mode', 'observe')
            automatic = actual != 'observe'
            # What Darkbloom serves (the inspected session's advertised model, as warmup_view reads
            # it), not the launch agent's --model: that stays on an old model once Darkbloom serves
            # provider.toml's list, and the Manager card read "Waiting to return to Gemma" with
            # Gemma serving (Oct 21). The launch agent names it only while none is advertised
            # (a start under way).
            current = selection_key(
                (provider.get('raw') or raw).get('advertised_models')
            ) or provider.get('model')
            serving = next((row for row in rows if row['id'] == current), None)
            detail = 'Manual mode. The current model keeps serving.'
            phase = 'manual'
            blocker = None
            # The person's own On failed within BLOCKED_SECONDS (what the Control tab lands on);
            # a live problem below also reads phase 'blocked' and is not one.
            failed_on = False
            # Manager takes over from any selection (Andrew, Oct 10): a serving selection it
            # can't hold (a Gemma pair, a Manual set of 3+) no longer blocks On when it has a
            # takeover target; On then starts that target (manager.ManagerControl.take_over).
            # So does a model outside its saved models (a trial: Andrew, Oct 15, "switch to
            # manager … with just two clicks"), not a "not in the saved pool" refusal.
            takeover = None
            if (
                not pending
                and not automatic
                and not provider_issue
                and provider['status'] == 'running'
                and manager.enabled(state.get('demandPolicy'))
                and saved_plan(state)
                and (
                    following
                    or scope_error(current, state.get('demandPolicy'))
                    or manager.outside_pool(state, current)
                )
            ):
                target = manager.takeover_target(
                    state, current, rows, raw.get('advertised_models')
                )
                if target:
                    takeover = {
                        'target': target,
                        'label': manager.model_name(o, target),
                        'detail': manager.takeover_text(o, target),
                    }
            if pending:
                phase = 'starting' if op['status'] == 'starting' else 'waiting'
                detail = op['detail']
            elif (
                op
                and op.get('status') == 'blocked'
                and not automatic
                # An On saved before blockedAt existed ages from when it was requested.
                and now - (op.get('blockedAt') or op.get('at') or 0) < BLOCKED_SECONDS
                and not (endpoint_setup_blocked(op) and setup is None)
            ):
                phase = 'blocked'
                failed_on = True
                detail = setup if endpoint_setup_blocked(op) else op['detail']
                blocker = op.get('blocker')
                if endpoint_setup_blocked(op):
                    # Its own code (an On saved by beta 48 or earlier had none); its action
                    # opens the model controls, where any pick and Confirm set it up.
                    blocker = {'code': ENDPOINT_CODE, 'action': 'controller'}
            elif automatic:
                phase = (
                    'active'
                    if provider['status'] == 'running' and o.status not in ('waiting', 'warming')
                    else 'waiting'
                )
                detail = (
                    (o.detail or 'Automatic switching is on.')
                    if provider['status'] == 'running'
                    else 'Automatic switching is waiting for fresh provider status. No automatic Start is sent.'
                )
            elif provider_issue:
                phase = 'blocked'
                detail = provider_issue
                blocker = {'code': 'provider-setup', 'action': 'controller'}
            elif provider['status'] == 'stopped':
                detail = 'Darkbloom is stopped. Turning On starts its saved model, then waits for verified readiness.'
            can_enable = bool(
                not pending
                and not automatic
                and (current or takeover)
                and provider['status'] in ('running', 'stopped')
                and live.get('account')
                and live.get('device')
                and not state.get('pending')
                and not state.get('requestedModel')
                and not (o.worker and o.worker.is_alive())
                and not o.update_guard.active()
            )
            if not pending and not automatic:
                problem = None
                if o.update_guard.active():
                    problem = (
                        'An app update is in progress. Wait for it to finish, then turn On.',
                        'update',
                        'retry',
                    )
                elif (
                    state.get('pending')
                    or state.get('requestedModel')
                    or o.worker
                    and o.worker.is_alive()
                ):
                    problem = (
                        operation_text(o, state, raw or {}),
                        'operation',
                        'retry',
                    )
                elif ap_refused is not None:
                    # 'autopilot': choose to turn Autopilot off or keep it (payload's choices).
                    problem = (
                        str(ap_refused),
                        ap_refused.code,
                        'upgrade' if ap_refused.code == 'darkbloom-0.9.15' else 'manual',
                    )
                elif provider_issue:
                    problem = (provider_issue, 'provider-setup', 'controller')
                elif following and not takeover:
                    problem = (several, 'multi-model', 'controller')
                elif provider['status'] not in ('running', 'stopped'):
                    problem = (
                        'Waiting for a fresh provider status. Refresh before turning On.',
                        'provider-status',
                        'retry',
                    )
                elif not live.get('account') or not live.get('device'):
                    problem = (
                        'Waiting to match this Mac and the signed-in account. Refresh the status.',
                        'identity',
                        'retry',
                    )
                elif scope_error(current, state.get('demandPolicy')) and not takeover:
                    problem = (
                        scope_error(current, state.get('demandPolicy')),
                        'model-scope',
                        'controller',
                    )
                elif o.discovery_error or not 0 <= now - o.discovery_at < 600:
                    problem = ('Refresh the model catalog before turning On.', 'catalog', 'retry')
                elif (
                    provider['status'] == 'running'
                    and serving
                    and not serving['available']
                    and o.device_identity_ok
                    and o.identity_session == (raw.get('started_at'), raw.get('pid'))
                    and 0 <= now - o.identity_at < 180
                ):
                    problem = (
                        serving.get('reason')
                        or 'The serving model is not available for automatic selection.',
                        'serving-unavailable',
                        'controller',
                    )
                elif (
                    saved_plan(state)
                    and not takeover
                    and not manager.in_pool(current, state.get('models', []))
                ):
                    problem = (
                        'The serving model is not in the saved pool. Review the saved model selection.',
                        'saved-pool',
                        'configure',
                    )
                elif wider and not takeover:
                    # Last on purpose: it is reported only when nothing else blocks On, which is
                    # what lets Change model past it (mode_confirm.manager).
                    problem = (wider, 'wider-list', 'controller')
                elif admission is not None and not takeover:
                    problem = (str(admission), admission.code, admission.action)
                if problem:
                    detail, code, action = problem
                    phase = 'waiting' if code == 'operation' else 'blocked'
                    blocker = {'code': code, 'action': action}
                    if ap_refused is not None and code == ap_refused.code:
                        blocker.update(ap_refused.payload())  # phase, choices or version
                        blocker['action'] = action
                        blocker.pop('error', None)
                    can_enable = False
                    takeover = None
                elif takeover:
                    detail = (
                        'The Manager can’t keep this selection as it is. Turning it on switches '
                        'to %s alone.' % takeover['label']
                        if len(members(takeover['target'])) == 1
                        else 'The Manager can’t keep this selection as it is. Turning it on '
                        'switches to %s.' % takeover['label']
                    )
                elif several and phase == 'manual':
                    detail = several  # its next restart serves the list; say so
            base_version = o.control_version()
            context = {
                'baseVersion': base_version,
                'account': live.get('account'),
                'device': live.get('device'),
                'plan': digest({key: state.get(key) for key in PLAN_FIELDS}),
                'launch': digest(
                    [provider.get('model'), provider['options'], provider['environment']]
                ),
                'session': session_key(provider['raw']),
                'provider': provider,
                'hasSavedPlan': saved_plan(state),
                'firstPlan': state.get('startedAt') is None,
            }
            version = digest(
                [
                    base_version,
                    context['account'],
                    context['device'],
                    context['launch'],
                    provider.get('version'),
                    op.get('id') if op else None,
                    op.get('status') if op else None,
                ]
            )
            status = {
                'mode': 'on' if pending or automatic else 'manual',
                'phase': phase,
                'detail': detail,
                'canEnable': can_enable,
            }
            if op:
                status['intentId'] = op['id']
            if failed_on:
                status['failedOn'] = True
            if blocker:
                status['blocker'] = blocker
            if pending and isinstance(op.get('takeover'), dict):
                takeover = op['takeover']  # the sub-line while On takes over
            if takeover and (pending or can_enable):
                status['takeover'] = copy.deepcopy(takeover)
            view = {
                'at': now,
                'controlVersion': version,
                'providerVersion': provider.get('version'),
                'currentModel': current,
                'providerRunning': provider['status'] == 'running',
                'actualMode': actual,
                'hasSavedPlan': context['hasSavedPlan'],
                'firstPlan': context['firstPlan'],
                'selected': state.get('models', []),
                'models': models,
                'demandPolicy': copy.deepcopy(state.get('demandPolicy', {})),
                'strategy': manager.strategy(state.get('demandPolicy')),
                'warmup': warmup_view(
                    o.warmup, provider, raw, current, now, own=pending or own_change(o, state)
                ),
                'manager': copy.deepcopy(self.view.get('manager')),  # refreshed just below
                # Your switch rules in short (beta 52; None without any): the mode decides what
                # "Manager on" means on the page.
                'switchRules': switch_rules.summary(state),
                # Your trial with the Manager off ("Try X for 2 h"): the countdown on Now.
                'manualTrial': manual_trial_view(state),
                'automatic': status,
                'autopilot': autopilot_view(ap_state, ap_refused),
                'operation': {key: op[key] for key in ('id', 'status', 'detail')} if op else None,
                'lastRequestId': self.requests[-1]['id'] if self.requests else None,
            }
            with self.cache_lock:
                self.context = context
                self.view = view
        try:
            control = getattr(o, 'manager', None)
            summary = control.summary(state, provider['raw'] or raw, now) if control else None
        except Exception:
            log.exception('Manager summary failed')
            summary = None
        earning = self.keep_earning_view(now)
        kept = self.keep_loaded_view(now)
        paused = self.battery_pause_view(now)
        with self.cache_lock:
            if self.view is view:
                view['manager'] = summary
                if earning is not None:
                    view['keepEarning'] = earning
                if kept is not None:
                    view['keepLoaded'] = kept
                if paused is not None:
                    view['batteryPause'] = paused
        return view

    def keep_earning_view(self, now=None):
        """Guardian's "Keep this Mac earning" (guardian_modes.py, private): None without it."""
        guardian = getattr(self.o, 'guardian', None)
        if guardian is None:
            return None
        try:
            return guardian.view(now)
        except Exception:
            log.exception('Keep this Mac earning status failed')
            return None

    def keep_earning_action(self, data, source):
        """The "Keep this Mac earning" setting (own receipts). Without Guardian (the public
        build) it is refused like any other unknown action."""
        guardian = getattr(self.o, 'guardian', None)
        if guardian is None:
            raise ValueError('Choose On, Manual or Refresh.')
        value = guardian.action(data, source)
        with self.cache_lock:
            self.view['keepEarning'] = value
        return self.snapshot()

    def keep_loaded_view(self, now=None):
        """Guardian's "Keep my model loaded" (guardian_idle.py, private): None without it."""
        keep = getattr(self.o, 'keep_loaded', None)
        if keep is None:
            return None
        try:
            return keep.view(now)
        except Exception:
            log.exception('Keep my model loaded status failed')
            return None

    def keep_loaded_action(self, data, source):
        """The "Keep my model loaded" setting: on/off or dismissing its recommendation. Without
        Guardian (the public build) it is refused like any other unknown action."""
        keep = getattr(self.o, 'keep_loaded', None)
        if keep is None:
            raise ValueError('Choose On, Manual or Refresh.')
        view = keep.action(data, source)
        with self.cache_lock:
            self.view['keepLoaded'] = view
        return self.snapshot()

    def battery_pause_view(self, now=None):
        """Guardian's "Pause on battery" (guardian_pause.py, private): None without it."""
        pause = getattr(self.o, 'pause_on_battery', None)
        if pause is None:
            return None
        try:
            return pause.view(now)
        except Exception:
            log.exception('Pause on battery status failed')
            return None

    def battery_pause_action(self, data, source):
        """The "Pause on battery" switch, Pause now and Resume now (own receipts). Without Guardian
        (the public build) it is refused like any other unknown action."""
        pause = getattr(self.o, 'pause_on_battery', None)
        if pause is None:
            raise ValueError('Choose On, Manual or Refresh.')
        view = pause.action(data, source)
        with self.cache_lock:
            self.view['batteryPause'] = view
        return self.snapshot()

    def restart_action(self, data):
        """"Restart Darkbloom" from Why not earning? ({'action', 'requestId', 'model'}): handed
        to the stall ladder (StallControl.ask_restart), which restarts through its own path, the
        restart budget and its gates; never a command from here. 'restart' says whether it was
        taken, or why not."""
        if set(data) != {'action', 'requestId', 'model'} or not isinstance(data.get('model'), str):
            raise ValueError('A restart takes the model and a request ID.')
        try:
            request_id = str(uuid.UUID(data.get('requestId', '')))
        except (ValueError, TypeError, AttributeError):
            raise ValueError('A valid request ID is required.') from None
        answer = self.o.stall.ask_restart(request_id, data['model'])
        return {**self.snapshot(), 'restart': answer}

    def force_restart_action(self, data):
        """Force restart ({'action', 'requestId'}) from the Overview's long-request notice:
        Optimizer.force_restart checks that Darkbloom says one request is past the long-request
        line (serving_now.long_request_seconds: 12 minutes, or the model's own), then sends
        `darkbloom restart --force` from a worker. 'restart' says whether it was taken, or why not."""
        if set(data) != {'action', 'requestId'}:
            raise ValueError('A force restart takes only a request ID.')
        try:
            request_id = str(uuid.UUID(data.get('requestId', '')))
        except (ValueError, TypeError, AttributeError):
            raise ValueError('A valid request ID is required.') from None
        return {**self.snapshot(), 'restart': self.o.force_restart(request_id)}

    def end_trial_action(self, data):
        """Go back now ({'action': 'end-excursion', 'requestId'}; 'end-trial', the older name,
        does the same): your trial, or a trip your switch rule started, ends and the Manager goes
        back to the home model (manager.end_excursion_now), through its normal move; a rule trip
        ended this way holds that rule for an hour. On the Mac and the phone; a repeated request
        ID is answered again, never repeated."""
        if set(data) != {'action', 'requestId'}:
            raise ValueError('Go back now takes only a request ID.')
        try:
            request_id = str(uuid.UUID(data.get('requestId', '')))
        except (ValueError, TypeError, AttributeError):
            raise ValueError('A valid request ID is required.') from None
        signature = digest(data)
        o = self.o
        with o.lock:
            old = next((row for row in self.requests if row['id'] == request_id), None)
            if old:
                if old['signature'] != signature:
                    raise ValueError('This request ID was already used for another action.')
                return self.snapshot()
        with o.lock:
            state = getattr(o, 'state', None) or {}
            trial = state.get('manualTrial')
            manual = isinstance(trial, dict) and not manager.active(state)
            if manual:
                # Your trial with the Manager off: the next tick queues the switch back (or, while
                # its switch still runs, as soon as that lands): optimizer.manual_trial_tick.
                trial['ended'] = True
                o.save()
        if manual:
            pass
        elif data['action'] == 'end-trial':
            o.manager.end_trial(time.time())
        else:
            o.manager.end_excursion_now(time.time())
        with o.lock:
            before = copy.deepcopy(self.requests)
            self.requests = (self.requests + [{'id': request_id, 'signature': signature}])[-32:]
            try:
                self.save()
            except Exception:
                self.requests = before
                raise
            with self.cache_lock:
                self.view['lastRequestId'] = request_id
        self.wake.set()
        return self.snapshot()

    def release_pin(self, data):
        """Manager: release your pick so the Manager runs Recommended again. Same receipts and
        control-version check as On/Manual; the move is a normal, confirmed one. ('keep-current',
        which pinned the model ahead of a planned home change, went with the home model in 1.66.)"""
        if set(data) != {'action', 'requestId', 'expectedControl'}:
            raise ValueError('Releasing a pin takes only a request ID and the control version.')
        try:
            request_id = str(uuid.UUID(data.get('requestId', '')))
        except (ValueError, TypeError, AttributeError):
            raise ValueError('A valid request ID is required.') from None
        signature = digest(data)
        o = self.o
        with o.lock:
            old = next((row for row in self.requests if row['id'] == request_id), None)
            if old:
                if old['signature'] != signature:
                    raise ValueError('This request ID was already used for another action.')
                return self.snapshot()
            # A running change first: it also changes the control version, and "wait for it"
            # is the useful answer (not "the status changed").
            busy = manager.change_busy(o.state, 'release the pin')
            if busy:
                raise busy
            view = self.snapshot()
            if not self.context or data.get('expectedControl') != view['controlVersion']:
                raise ValueError('The control status changed. Refresh it before trying again.')
            o.update_guard.require_available()
            o.manager.release_pin(time.time())
            o.chosen_at = time.time()  # a mode choice (setup's Manager-on waits for none)
            before = copy.deepcopy(self.requests)
            self.requests = (self.requests + [{'id': request_id, 'signature': signature}])[-32:]
            try:
                self.save()
            except Exception:
                self.requests = before
                raise
            with self.cache_lock:
                self.view['lastRequestId'] = request_id
                self.view['controlVersion'] = digest([o.control_version(), request_id])
                if isinstance(self.view.get('manager'), dict):
                    self.view['manager'] = {
                        **self.view['manager'],
                        'pinned': False,
                        'homeNotice': None,
                    }
        self.wake.set()
        return self.snapshot()

    def follow_action(self, data):
        """Manager: run Recommended ({'action': 'follow-recommended', 'on': true}; it releases your
        pick), with the same receipts and control-version check as release_pin. Off is refused
        since 1.66 (manager.set_following): choose a model on Run to keep one."""
        if set(data) != {'action', 'requestId', 'expectedControl', 'on'} or type(
            data.get('on')
        ) is not bool:
            raise ValueError(
                'Running Recommended takes on or off, a request ID and the control version.'
            )
        try:
            request_id = str(uuid.UUID(data.get('requestId', '')))
        except (ValueError, TypeError, AttributeError):
            raise ValueError('A valid request ID is required.') from None
        signature = digest(data)
        o = self.o
        with o.lock:
            old = next((row for row in self.requests if row['id'] == request_id), None)
            if old:
                if old['signature'] != signature:
                    raise ValueError('This request ID was already used for another action.')
                return self.snapshot()
            busy = manager.change_busy(o.state, 'change what the Manager runs')
            if busy:
                raise busy
            view = self.snapshot()
            if not self.context or data.get('expectedControl') != view['controlVersion']:
                raise ValueError('The control status changed. Refresh it before trying again.')
            o.update_guard.require_available()
            o.manager.set_following(data['on'], time.time())
            before = copy.deepcopy(self.requests)
            self.requests = (self.requests + [{'id': request_id, 'signature': signature}])[-32:]
            try:
                self.save()
            except Exception:
                self.requests = before
                raise
            with self.cache_lock:
                self.view['lastRequestId'] = request_id
                self.view['controlVersion'] = digest([o.control_version(), request_id])
        self.wake.set()
        return self.snapshot()

    def explore_action(self, data):
        """Settings: Let the Manager try new models ({'action': 'manager-explore', 'on': bool};
        explore.py). On by default; off stops new trials (a trial under way runs its hour)."""
        if set(data) != {'action', 'on'} or type(data.get('on')) is not bool:
            raise ValueError('Trying new models takes on or off.')
        o = self.o
        with o.lock:
            explore.set_on(o.state.setdefault('manager', {}), data['on'])
            o.save()
        self.wake.set()
        return self.snapshot()

    @control_log.logged
    def action(self, data, source='mac'):
        """Only validate cached state and persist intent; never inspect or dispatch."""
        if isinstance(data, dict) and data.get('action') == 'follow-recommended':
            return self.follow_action(data)
        if isinstance(data, dict) and data.get('action') == 'manager-explore':
            return self.explore_action(data)
        if isinstance(data, dict) and data.get('action') == 'keep-earning':
            return self.keep_earning_action(data, source)
        if isinstance(data, dict) and data.get('action') == 'keep-loaded':
            return self.keep_loaded_action(data, source)  # own receipts; writes off-thread
        if isinstance(data, dict) and data.get('action') == 'battery-pause':
            return self.battery_pause_action(data, source)  # own receipts
        if isinstance(data, dict) and data.get('action') == 'recheck-warmup':
            # The Pulse meter's Re-check (59): nothing but this session's warm-up check.
            if set(data) != {'action'}:
                raise ValueError('Re-check takes no options.')
            return self.o.recheck_warmup()
        if isinstance(data, dict) and data.get('action') == 'restart-darkbloom':
            return self.restart_action(data)
        if isinstance(data, dict) and data.get('action') == 'force-restart-darkbloom':
            return self.force_restart_action(data)
        if isinstance(data, dict) and data.get('action') in ('end-trial', 'end-excursion'):
            return self.end_trial_action(data)
        if isinstance(data, dict) and data.get('action') == 'confirm-mode':
            # Beta 59's Confirm: the mode with its models and options in one request.
            from mode_confirm import ModeConfirm

            return ModeConfirm(self).action(data, source)
        allowed = {
            'action',
            'enabled',
            'requestId',
            'expectedControl',
            'expectedProvider',
            'models',
            'demandPolicy',
        }
        if (
            not isinstance(data, dict)
            or set(data) - allowed
            or data.get('action') not in ('set-automatic', 'refresh', 'release-pin')
        ):
            raise ValueError('Choose On, Manual or Refresh.')
        if data['action'] == 'release-pin':
            return self.release_pin(data)
        try:
            request_id = str(uuid.UUID(data.get('requestId', '')))
        except (ValueError, TypeError, AttributeError):
            raise ValueError('A valid request ID is required.') from None
        refresh = data['action'] == 'refresh'
        if refresh and set(data) != {'action', 'requestId', 'expectedControl'}:
            raise ValueError('Refresh does not change Manager settings.')
        if not refresh and type(data.get('enabled')) is not bool:
            raise ValueError('Choose On or Manual.')
        signature = digest(data)
        o = self.o
        with o.lock:
            old = next((row for row in self.requests if row['id'] == request_id), None)
            if old:
                if old['signature'] != signature:
                    raise ValueError('This request ID was already used for another action.')
                return self.snapshot()
            view = self.snapshot()
            context = copy.deepcopy(self.context)
            enable = not refresh and data['enabled']
            if refresh:
                if not isinstance(data.get('expectedControl'), str):
                    raise ValueError('A control version is required.')
            else:
                if not context or data.get('expectedControl') != view['controlVersion']:
                    raise ValueError('The control status changed. Refresh it before trying again.')
                if enable and not 0 <= time.time() - view['at'] < CACHE_SECONDS:
                    raise ValueError('The control status changed. Refresh it before trying again.')
                if not enable and context['baseVersion'] != o.control_version():
                    op = self.operation or {}
                    bound = (
                        view['automatic'].get('intentId') == op.get('id')
                        and op.get('status') in ('pending', 'starting', 'waiting', 'active')
                        and op.get('plan') == digest({key: o.state.get(key) for key in PLAN_FIELDS})
                    )
                    if not bound:
                        raise ValueError(
                            'The saved plan changed. Read its current status before choosing Manual.'
                        )
            if enable and context['baseVersion'] != o.control_version():
                raise ValueError(
                    'The provider or saved plan changed. Wait for fresh control status.'
                )
            if (
                not refresh
                and not enable
                and set(data) - {'action', 'enabled', 'requestId', 'expectedControl'}
            ):
                raise ValueError('Manual mode does not replace the saved plan.')
            if enable:
                o.update_guard.require_available()
                if not view['automatic']['canEnable']:
                    blocker = view['automatic'].get('blocker') or {}
                    if blocker.get('code') == autopilot.AutopilotOwns.code:
                        raise autopilot.AutopilotOwns(
                            view['automatic']['detail'], phase=blocker.get('phase')
                        )
                    if blocker.get('code') == autopilot.DarkbloomCantTakeCommands.code:
                        raise autopilot.DarkbloomCantTakeCommands(
                            blocker.get('version') or '0.9.15', view['automatic']['detail']
                        )
                    raise ValueError(view['automatic']['detail'])
                if not context['firstPlan'] and set(data) & {'models', 'demandPolicy'}:
                    raise ValueError('On resumes the saved plan without replacing its settings.')
                if not context['firstPlan'] and not context['hasSavedPlan']:
                    raise ValueError('Review the completed plan before starting a new one.')
                if (
                    context['provider']['status'] == 'stopped'
                    and data.get('expectedProvider') != view['providerVersion']
                ):
                    raise ValueError('Review the stopped provider before turning On.')
                policy = (
                    demand_policy(data.get('demandPolicy', view['demandPolicy']))
                    if context['firstPlan']
                    else o.state.get('demandPolicy')
                )
                # A selection the Manager can't hold: On takes over (projection's 'takeover').
                takeover = (
                    copy.deepcopy(view['automatic'].get('takeover'))
                    if not context['firstPlan']
                    else None
                )
                scope = scope_error(view['currentModel'], policy)
                if scope and not takeover:
                    raise ValueError(scope)
                if context['firstPlan']:
                    models = data.get('models')
                    # The manager can hold one model; legacy compares two or more.
                    fewest = 1 if manager.enabled(policy) else 2
                    if (
                        not isinstance(models, list)
                        or not fewest <= len(models) <= 16
                        or any(not isinstance(m, str) or not m for m in models)
                        or len(set(models)) != len(models)
                        or view['currentModel'] not in models
                    ):
                        raise ValueError(
                            'Review %s to sixteen models, including the current model, before turning On.'
                            % ('one' if fewest == 1 else 'two')
                        )
                else:
                    models = None
                    policy = None
            if not refresh and not enable:
                self.cancel(
                    'Manual mode selected. Automatic switching is paused; the current model keeps serving.'
                )
                o.pause_automatic(source)
            before = copy.deepcopy((self.requests, self.operation))
            self.requests = (self.requests + [{'id': request_id, 'signature': signature}])[-32:]
            if not refresh:
                o.chosen_at = time.time()  # a mode choice (setup's Manager-on waits for none)
            if enable:
                now = time.time()
                self.operation = {
                    'id': request_id,
                    'status': 'pending',
                    'detail': 'Checking readiness before turning On.',
                    'at': now,
                    'expiresAt': now + INTENT_SECONDS,
                    'source': source,
                    'account': context['account'],
                    'device': context['device'],
                    'plan': context['plan'],
                    'launch': context['launch'],
                    'session': context['session'],
                    'providerVersion': context['provider']['version'],
                    'providerStatus': context['provider']['status'],
                    'currentModel': view['currentModel'],
                    'firstPlan': context['firstPlan'],
                    'models': models,
                    'policy': policy,
                    'startRequested': False,
                    **({'takeover': takeover} if takeover else {}),
                }
            try:
                self.save()
            except Exception:
                self.requests, self.operation = before
                raise
            if enable:
                self.deadline = time.monotonic() + INTENT_SECONDS
                self.note_step('turn-on', 'pending')
            if refresh:
                o.next_discovery = 0
                o.next_identity = 0
            with self.cache_lock:
                self.view['lastRequestId'] = request_id
                self.view['operation'] = (
                    {key: self.operation[key] for key in ('id', 'status', 'detail')}
                    if self.operation
                    else None
                )
                # A new action gets a new token immediately, even before a slow
                # worker projection, so an older Manual cannot cancel a new On.
                self.view['controlVersion'] = digest([o.control_version(), request_id])
                if enable:
                    self.view['automatic'] = {
                        'mode': 'on',
                        'phase': 'waiting',
                        'detail': self.operation['detail'],
                        'intentId': request_id,
                        'canEnable': False,
                        **(
                            {'takeover': copy.deepcopy(self.operation['takeover'])}
                            if self.operation.get('takeover')
                            else {}
                        ),
                    }
                elif not refresh:
                    self.view['actualMode'] = 'observe'
                    self.view['automatic'] = {
                        'mode': 'manual',
                        'phase': 'manual',
                        'detail': 'Automatic switching is paused. The current model keeps serving.',
                        'canEnable': False,
                    }
            self.wake.set()
            return self.snapshot()

    def block(self, detail, code='review', action='retry'):
        self.operation.update(
            status='blocked',
            detail=detail,
            blocker={'code': code, 'action': action},
            blockedAt=time.time(),
        )
        self.note_blocked(code, action)
        self.save()

    def note_step(self, step, status):
        """Event log only: the turn-on moved to a new step or status (a repeat is not written)."""
        bloom_events.emit_changed('op.step', 'op.step', step=step, status=status)

    def note_wait(self, step, status, op, now, provider):
        """Event log only: the turn-on waits at `step` (op.wait now, then once a minute)."""
        self.note_step(step, status)
        try:
            raw = provider.get('raw')
            raw = raw if isinstance(raw, dict) else {}
            _, running, waiting = serving_now.busiest(raw)
            bloom_events.emit_throttled(
                'wait:' + step,
                60,
                'op.wait',
                step=step,
                waited=waited_seconds(op, now),
                running=running,
                waiting=waiting,
                admission=serving_now.admission_word(raw, now),
            )
        except Exception:
            pass

    def note_blocked(self, code, action):
        """Event log only: the same block within a minute is written once."""
        try:
            bloom_events.emit_throttled(
                'blocked:%s:%s' % (code, action),
                60,
                'op.blocked',
                code=code,
                why=BLOCK_WHY.get(code, 'blocked'),
                action=action,
            )
            self.note_step('turn-on', 'blocked')
        except Exception:
            pass

    def matches_plan(self, op):
        o = self.o
        live = o.live or {}
        return (
            digest({key: o.state.get(key) for key in PLAN_FIELDS}) == op['plan']
            and o.state.get('mode') == 'observe'
            and live.get('account') == op['account']
            and live.get('device') == op['device']
        )

    def update_operation(self, op, **changes):
        with self.o.lock:
            if self.intent_current(op['id']):
                self.operation.update(changes)
                self.save()

    def fail_operation(self, op, detail, code='review', action='retry'):
        with self.o.lock:
            if (
                self.operation
                and self.operation.get('id') == op['id']
                and self.operation.get('status') in ('pending', 'starting', 'waiting')
            ):
                self.block(detail, code, action)

    def advance(self, now):
        o = self.o
        with o.lock:
            op = copy.deepcopy(self.operation)
            if not op or op.get('status') not in ('pending', 'starting', 'waiting'):
                return
            expired = (
                now >= op['expiresAt'] or self.deadline is None or time.monotonic() >= self.deadline
            )
            policy = op.get('policy') if op['firstPlan'] else o.state.get('demandPolicy')
            if (
                expired
                and not op['startRequested']
                and manager.enabled(policy)
                and (o.live or {}).get('provider', {}).get('online')
                and op.get('extended', 0) < MANAGER_ON_ROUNDS
            ):
                # Oct 24: the 600 s limit is a provider Start's. The Manager's On over a Darkbloom
                # that runs waits longer (its refusals say why), but not for ever: a wait that
                # never clears (a catalog that keeps failing) ends in the blocker below.
                self.operation['expiresAt'] = op['expiresAt'] = now + INTENT_SECONDS
                self.operation['extended'] = op['extended'] = op.get('extended', 0) + 1
                self.deadline = time.monotonic() + INTENT_SECONDS
                self.save()
            elif expired and op.get('extended'):
                bloom_events.emit(
                    'op.timeout', step='readiness', waited=waited_seconds(op, now), code='timeout'
                )
                self.block(
                    'The Manager could not turn on: %s Automatic switching stays Manual; once that clears, turn the Manager on again.'
                    % (op.get('waitReason') or 'Darkbloom never became ready.'),
                    'timeout',
                )
                return
            elif expired:
                bloom_events.emit(
                    'op.timeout', step='readiness', waited=waited_seconds(op, now), code='timeout'
                )
                self.block(
                    'On timed out while waiting for verified readiness. The saved plan is kept; review the status and try again.',
                    'timeout',
                )
                return
            if o.stop.is_set():
                return
            if not self.matches_plan(op):
                self.block(
                    'The account, Mac or saved plan changed. Review it before turning On.',
                    'plan-changed',
                    'configure',
                )
                return
            saved = copy.deepcopy(o.state)
        # Slow inspection/admission runs outside the optimizer lock. Revalidate
        # the intent and all cached bindings immediately before any state commit.
        o.update_guard.require_available()
        provider = o.provider_control.inspect()
        if (
            digest([provider.get('model'), provider['options'], provider['environment']])
            != op['launch']
        ):
            self.fail_operation(
                op,
                'The provider launch settings changed. Review them before turning On.',
                'provider-changed',
                'controller',
            )
            return
        if not op['startRequested']:
            if session_key(provider['raw']) != op['session']:
                self.fail_operation(
                    op,
                    'The provider session changed. Review the current model before turning On.',
                    'session-changed',
                )
                return
            if provider['status'] == 'stopped':
                if op['providerStatus'] != 'stopped':
                    self.fail_operation(
                        op,
                        'Darkbloom stopped after you selected On. Review the stopped provider before trying again.',
                        'provider-stopped',
                        'controller',
                    )
                    return
                with o.lock:
                    if not self.intent_current(op['id']) or not self.matches_plan(op):
                        return
                    self.operation.update(
                        status='starting',
                        detail='Starting the saved provider model; automatic switching is waiting.',
                        startRequested=True,
                    )
                    self.save()
                    self.note_step('provider-start', 'starting')
                o.provider_control.action(
                    {
                        'action': 'provider-start',
                        'requestId': op['id'],
                        'expectedProvider': op['providerVersion'],
                    },
                    op['source'],
                    automatic_id=op['id'],
                )
                return
            if provider['status'] != 'running':
                self.update_operation(
                    op, status='waiting', detail='Waiting for fresh provider status.'
                )
                self.note_wait('provider-status', 'waiting', op, now, provider)
                return
        else:
            with o.lock:
                result = copy.deepcopy(o.state.get('providerResult') or {})
                worker_running = bool(o.worker and o.worker.is_alive())
            if result.get('id') != op['id']:
                self.fail_operation(
                    op,
                    'Another provider command replaced this request. Automatic switching stays Manual.',
                    'provider-changed',
                )
                return
            if result.get('status') == 'working' or worker_running:
                self.note_wait('provider-start', 'starting', op, now, provider)
                return
            if result.get('status') != 'completed':
                self.fail_operation(
                    op,
                    result.get('detail') or 'The provider start could not be verified.',
                    'start-failed',
                    'controller',
                )
                return
            if provider['status'] != 'running':
                self.fail_operation(
                    op,
                    'The provider is not running after Start. Check the model controls in Control → Now before trying again.',
                    'provider-stopped',
                    'controller',
                )
                return
            if not op.get('startedSession'):
                self.update_operation(op, startedSession=session_key(provider['raw']))
            elif session_key(provider['raw']) != op['startedSession']:
                self.fail_operation(
                    op,
                    'The provider session changed again. Review it before turning On.',
                    'session-changed',
                )
                return
        with o.lock:
            if not self.intent_current(op['id']):
                return
            if (
                o.state.get('pending')
                or o.state.get('requestedModel')
                or o.worker
                and o.worker.is_alive()
            ):
                self.update_operation(
                    op,
                    status='waiting',
                    detail='Waiting for the current provider operation to finish.',
                )
                self.note_wait('provider-busy', 'waiting', op, now, provider)
                return
        try:
            if op['firstPlan']:
                saved.update(
                    demandPolicy=op.get('policy') or saved.get('demandPolicy'),
                    models=op['models'],
                    startedAt=now,
                    account=op['account'],
                    device=op['device'],
                    expectedModel=op['currentModel'],
                )
            if op.get('takeover'):
                current, live, raw = o.takeover_context(saved, op)
                allowed = None
            else:
                current, live, raw, allowed = o.demand_resume_context(saved, op['currentModel'])
            if op['firstPlan'] and set(op['models']) != allowed:
                raise Refusal(
                    'Some reviewed models are no longer available. Review the model selection before turning On.',
                    'model-selection',
                    'configure',
                )
        except ValueError as error:
            # By the refusal's code, never its words (Oct 24: "then wait until the model is
            # loaded" waited out the 600 s and the mode read Manual again).
            detail = str(error)
            policy = op.get('policy') if op['firstPlan'] else saved.get('demandPolicy')
            if isinstance(error, EndpointSetup):
                self.fail_operation(op, detail, ENDPOINT_CODE, 'controller')
            elif isinstance(error, Refusal) and error.wait:
                reason = detail
                if op.get('extended') and manager.enabled(policy):
                    detail = 'Turning the Manager on: %s' % detail  # past the Start's 600 s
                self.update_operation(op, status='waiting', detail=detail, waitReason=reason)
                self.note_wait('readiness', 'waiting', op, now, provider)
            elif isinstance(error, Refusal):
                self.fail_operation(op, detail, error.code, error.action)
            else:
                self.fail_operation(op, detail, 'readiness', 'controller')
            return
        with o.lock:
            if not self.intent_current(op['id']):
                return
            if not self.matches_plan(op) or session_key(o.raw) != session_key(raw):
                self.block(
                    'The provider or saved plan changed during verification. Review it before turning On.',
                    'changed',
                )
                return
            if (
                o.state.get('pending')
                or o.state.get('requestedModel')
                or o.worker
                and o.worker.is_alive()
                or o.warmup_worker
                and o.warmup_worker.is_alive()
                or o.command_lock.locked()
            ):
                self.block(
                    'Another provider operation started during verification. Automatic switching stays Manual.',
                    'operation',
                )
                return
            # The manager may turn on with no ready model; its watchdog restores home.
            if not manager.enabled(
                op.get('policy') if op['firstPlan'] else o.state.get('demandPolicy')
            ) and not o.tracking(o.raw, time.time(), cleared=False)['counting']:
                self.operation.update(
                    status='waiting',
                    detail='Waiting for fresh verified readiness before turning On.',
                )
                self.save()
                self.note_wait('readiness', 'waiting', op, now, provider)
                return
            o.update_guard.require_available()
            before = copy.deepcopy(o.state)
            bloom_events.hint('user-on')
            if op['firstPlan']:
                o.state.update(
                    mode='demand',
                    models=[current] + [m for m in op['models'] if m != current],
                    startedAt=now,
                    originalModel=current,
                    expectedModel=current,
                    lastSwitchAt=raw['started_at'],
                    requestedModel=None,
                    account=op['account'],
                    device=op['device'],
                    demandPolicy=op['policy'],
                )
            elif op.get('takeover'):
                # One state change: the Manager on, its takeover recorded (its ONE start goes
                # through ManagerControl.take_over), what serves now as the expected selection
                # (None for a set of 3+), and the mode change that keeps the stall ladder quiet
                # for MODE_CHANGE_QUIET_SECONDS. The target is the Manager's home from now.
                target = op['takeover']['target']
                o.state.update(mode='demand', expectedModel=current, modeChangedAt=now)
                o.state.pop('rollbackModel', None)
                m = o.state.get('manager')
                m = m if isinstance(m, dict) else {}
                o.state['manager'] = m
                home = m.get('home') or {}
                m['takeover'] = {
                    'id': op['id'],
                    'target': target,
                    'from': current or ' + '.join(manager.serving_list(raw)),
                    'detail': op['takeover'].get('detail'),
                    'at': now,
                }
                if not manager.held_home(home) and home.get('model') != target:
                    # Home from now; a takeover that never sends its start gives it back
                    # (manager.end_takeover): the home it replaced, or None for no home.
                    m['takeover']['previousHome'] = copy.deepcopy(m.get('home'))
                    m['home'] = {'model': target, 'source': 'current', 'at': now}
            else:
                if current != o.state.get('expectedModel'):
                    o.state.update(expectedModel=current, lastSwitchAt=now)
                    o.state.pop('rollbackModel', None)
                o.state['mode'] = 'demand'
            if op.get('confirm'):
                # Beta 59's Confirm (mode_confirm.py): the mode change and its options land in
                # this one state change, or not at all (a blocked or expired On applies neither).
                o.state['modeChangedAt'] = now
                if op.get('releasePin'):
                    m = o.state.get('manager')
                    if isinstance(m, dict) and manager.pinned(m.get('home')):
                        m.pop('home')  # the Manager runs Recommended (mode_confirm, Oct 30)
                choice = op.get('homeChoice')
                if isinstance(choice, str) and choice:
                    m = o.state.get('manager')
                    m = m if isinstance(m, dict) else {}
                    o.state['manager'] = m
                    m['home'] = manager.chosen_home(choice, now)
                    if isinstance(m.get('takeover'), dict):
                        m['takeover'].pop('previousHome', None)  # your home, kept either way
            o.state.pop('demandProposal', None)
            try:
                o.save()
            except Exception:
                o.state = before
                raise
            # On with admission closed (a stop or drain that timed out): yours to have repaired
            # (manager.user_started; Review A1 leaves anyone else's alone).
            o.manager.user_started(now)
            o.proposal = None
            o.status = 'optimizing'
            o.detail = (
                op['takeover'].get('detail')
                if op.get('takeover')
                else 'Automatic switching is on. The saved plan and history are preserved.'
            )
            self.operation.update(
                status='active',
                detail=o.detail,
                plan=digest({key: o.state.get(key) for key in PLAN_FIELDS}),
            )
            self.save()
            self.note_step('turn-on', 'active')
        o.store.event(
            op['account'],
            op['device'],
            now,
            'started' if op['firstPlan'] else 'resumed',
            current or (op.get('takeover') or {}).get('target'),
            'Demand following enabled from the explicit On control.'
            if op['firstPlan']
            else 'Manager turned on: it takes over from a selection it can’t keep. %s'
            % op['takeover'].get('detail')
            if op.get('takeover')
            else 'Saved demand plan resumed after explicit On and fresh readiness verification.',
        )

    def tick(self, now=None):
        now = time.time() if now is None else now
        with self.o.lock:
            intent_id = self.operation.get('id') if self.operation else None
        try:
            self.advance(now)
        except Exception as error:
            with self.o.lock:
                if (
                    self.operation
                    and self.operation.get('id') == intent_id
                    and self.operation.get('status') in ('pending', 'starting', 'waiting')
                ):
                    if isinstance(error, EndpointSetup):
                        self.block(str(error), ENDPOINT_CODE, 'controller')
                    elif isinstance(error, Refusal):
                        self.block(str(error), error.code, error.action)
                    else:
                        self.block(
                            str(error)
                            if isinstance(error, ValueError)
                            else 'The request could not be verified. Automatic switching stays Manual; review the status and try again.',
                            'verification',
                        )
        self.projection(now)

    def run(self):
        while not self.o.stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception('Optimizer control tick failed')
            self.wake.wait(3)
            self.wake.clear()
