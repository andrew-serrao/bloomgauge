"""One explicit, target-bound manual selection; never a background restart rule."""

import copy
import logging
import re
import threading
import time
import uuid
import autopilot
import bloom_events
import manager as manager_mod
import model_fit
from manager import Busy
from model_combinations import (
    configured_reserve_gb,
    members,
    same_selection,
    selection_key,
    selection_label,
)
from model_readiness import session_key
from optimizer_store import device_id
from provider_control import endpoint_issue, fenced_drain, multi_model_notice
from cache_permission import cache_permission
from cache_recovery import (
    ENABLE_HINT,
    CacheRecoveryError,
    cleanup_ran,
    unsent_cleanup,
    clear_file_cache,
    failure_fields,
)

log = logging.getLogger('bloom.manual_selection')


def serving_list(v, raw):
    """Darkbloom runs three or more models (the start picker's --model picks, or provider.toml's
    enabled_models list). A pick in the model controls replaces them with that one model through
    `darkbloom start`, as a Start does: the switch path compares one model or a pair."""
    from provider_reporting import observed_models

    models = raw.get('advertised_models')
    return bool(
        v.get('status') == 'running'
        and not selection_key(models)
        and len(observed_models(models)) >= 3
    )


def manual_trial_view(state):
    """Your trial with the Manager off (optimizer.state['manualTrial']) as the page reads it:
    the model, where it goes back to, its hours, when it started (None: its switch is still
    under way) and when it goes back (None: until you end it). None without one."""
    trial = (state or {}).get('manualTrial')
    if not isinstance(trial, dict) or not trial.get('model'):
        return None
    return {
        'requestId': trial.get('id'),
        'model': trial['model'],
        'from': trial.get('from'),
        'hours': trial.get('hours'),
        'startedAt': trial.get('startedAt'),
        'until': trial.get('until'),
        'ended': bool(trial.get('ended') or trial.get('returnId')),
        # Beta 59's timed Manual (mode_confirm.py): where it goes when its time is up
        # ('previous', 'manager' or 'autopilot'); absent for an older "Try X for N h".
        **({'then': trial['then']} if trial.get('then') else {}),
    }


def trial_from(state):
    """Where a queued trial goes back to (manager.manual_queued's resume.trial.from)."""
    resume = ((state or {}).get('manager') or {}).get('resume') or {}
    return (resume.get('trial') or {}).get('from')


def model_is_current(v, model, replace):
    """The pick is the model serving now (a switch to it restarts nothing)."""
    return not replace and model == v.get('model')


# Beta 59 Manual (Andrew, Oct 8): run as many models as you like. A set of 2 or more is one
# `darkbloom start` with a --model for each (admit_set, run_set); Darkbloom keeps up to its own
# slot count warm and loads the rest on demand. 3 or more is then "not mine to touch" for every
# automatic path (MULTIMODEL-KEEP-EARNING.md): BloomGauge never changes a Manual set.
MAX_SET = 8
SET_VERIFY_SECONDS = 600
SET_KEYS = {'action', 'requestId', 'models', 'expectedProvider', 'expectedSession', 'verifyRuntime'}


def manual_set_view(state):
    """Your last Manual set (optimizer.state['manualSet']) as the page reads it: its models and
    when it started, or None."""
    value = (state or {}).get('manualSet')
    models = value.get('models') if isinstance(value, dict) else None
    if not isinstance(models, list) or not models:
        return None
    return {'models': list(models), 'at': value.get('at')}


def set_verified(raw, models, previous_session, now):
    """A Manual set is up: a new Darkbloom session written in the last 15 s that advertises
    exactly these models, with one of them warm and no load error (BK Guardian, Oct 8: verify
    passes when ANY chosen model serves)."""
    from provider_reporting import observed_models

    raw = raw if isinstance(raw, dict) else {}
    warm = [m for m in raw.get('warm_models') or [] if isinstance(m, str)]
    return bool(
        raw.get('started_at') != previous_session
        and -5 < now - (raw.get('written_at') or 0) < 15
        and set(observed_models(raw.get('advertised_models'))) == set(models)
        and any(m in models for m in warm)
        and not raw.get('last_model_load_error')
    )


def held_text(o, model):
    """What a held pick (ManualSelection.admit, held_tick) says while Darkbloom finishes its
    request: after a failed move to another model, manager.drain_timed_out_text's reopen line."""
    failure = o.state.get('lastSwitchFailure') or {}
    name = manager_mod.model_name(o, model)
    if (
        failure.get('stage') == 'start'
        and failure.get('model') not in (None, model)
        and isinstance(failure.get('at'), (int, float))
        and 0 <= time.time() - failure['at'] < manager_mod.FAILED_START_OWN_SECONDS
    ):
        return manager_mod.drain_timed_out_text(
            manager_mod.model_name(o, failure['model']), reopens=name
        )
    return (
        'Darkbloom is finishing a request and takes no new work until it ends. It reopens on %s '
        'then. Automatic switching is paused.' % name
    )


def restart_pick(v, raw):
    """A pick on this running provider is sent like a Start: it serves a list (serving_list), or
    it was left drained with launchd recovery disabled (fenced_drain), which the switch path
    refuses and a `darkbloom start` ends."""
    return serving_list(v, raw) or fenced_drain(v.get('status'), v.get('disabled'), raw)


def note_readiness_timeout(o, began):
    """Event log only: verify_started gave up at its deadline (its failure carries the code)."""
    try:
        failure = getattr(o, 'verification_failure', None)
        if getattr(failure, 'code', None) == 'readiness-timeout':
            bloom_events.emit(
                'op.timeout', step='readiness', waited=time.time() - began, code='readiness-timeout'
            )
    except Exception:
        pass


class ManualSelection:
    def __init__(self, optimizer):
        self.o = optimizer
        self.permission = None
        self.permission_lock = threading.Lock()

    def permission_status(self, force=False):
        with self.permission_lock:
            now = time.time()
            if force or not self.permission or not 0 <= now - self.permission['checkedAt'] < 10:
                self.permission = cache_permission(self.o.runner)
            return copy.deepcopy(self.permission)

    def cache_plan(self, v, live, state, budget, now, permitted, authorization):
        from optimizer import finite

        needed = bool(
            v.get('status') == 'stopped'
            and budget
            and budget['afterUnloadGB'] < budget['requiredGB']
        )
        result = {
            'needed': needed,
            'canAttempt': False,
            'detail': '',
            'retryAt': None,
            'authorization': authorization['status'],
        }
        if not needed:
            return result
        result['detail'] = (
            'Not enough verified available memory. Close other workloads and refresh.'
        )
        h = live.get('hardware') or {}
        cached = h.get('cachedFilesGB')
        if (
            not permitted
            or not finite(h.get('at'))
            or not -5 < now - h['at'] < 15
            or not finite(cached)
            or cached < max(2, budget['requiredGB'] - budget['afterUnloadGB'])
        ):
            return result
        last = state.get('cacheRecovery') or {}
        last_at = last.get('at')
        # A cleanup that failed only for want of the permission never ran the purge: no cooldown
        # (the permission check below is what holds it back until it is on).
        # A `not-needed` record ran no purge either (P-5).
        if finite(last_at) and now - last_at < 600 and cleanup_ran(last):
            result.update(
                retryAt=last_at + 600,
                detail='Cache cleanup is cooling down. Close other workloads, or retry after the displayed time.',
            )
            return result
        if authorization['status'] != 'ready':
            detail = authorization['detail'] or ''
            if 'Model & service details' not in detail:
                detail = detail.rstrip() + ENABLE_HINT  # P-6: say where, not only what is missing
            result['detail'] = detail
            return result
        result.update(
            canAttempt=True,
            detail='BloomGauge will clear reclaimable file cache once, recheck memory, then start only if enough is available.',
        )
        return result

    def endpoint_setup_allowed(self, options):
        o = self.o
        with o.lock:
            request = o.state.get('selectionRequest') or {}
            return bool(
                request.get('kind') == 'switch'
                # The owner's phone too (1.60, Andrew Oct 14: Prepare is one of JMe's phone items).
                and request.get('source') in ('mac', 'phone')
                and request.get('setupEndpoint') is True
                and request.get('id') == o.state.get('requestId')
                and request.get('model') == o.state.get('requestedModel')
                and o.state.get('requestedKind') == 'manual'
                and '--local-endpoint' not in options
                and endpoint_issue(options + ['--local-endpoint']) is None
            )

    def common_reason(self, v, source, live, raw, now):
        from optimizer import finite, graceful_drain

        o = self.o
        if v.get('status') not in ('running', 'stopped'):
            return 'Waiting for a verified running or stopped provider state. Refresh before sending a command.'
        if v.get('disabled') not in (True, False):
            return 'The provider launch state is unknown. Refresh before sending a command.'
        if (
            not live.get('account')
            or not live.get('device')
            or live['device'] != device_id(raw)
            or device_id(v['raw']) != live['device']
            or session_key(v['raw']) != session_key(raw)
        ):
            return 'Waiting to verify this Mac and the connected account.'
        if o.discovery_error or not 0 <= now - o.discovery_at < 600:
            return 'Refresh the local model list and network catalog before selecting a model.'
        h = live.get('hardware') or {}
        if not finite(h.get('at')) or not -5 < now - h['at'] < 15:
            return 'Waiting for fresh hardware readings.'
        options = v['options']
        issue = endpoint_issue(options)
        if issue and endpoint_issue(options + ['--local-endpoint']) is not None:
            return issue
        if '--local-endpoint' not in options and source not in ('mac', 'phone'):
            return 'Open Control → Now on the Mac, choose a model and Confirm to set up pre-warming before controlling models from your phone.'
        drained = fenced_drain(v['status'], v['disabled'], raw)
        if drained and (
            not live.get('provider', {}).get('online')
            or not finite(raw.get('written_at'))
            or not -5 < now - raw['written_at'] < 10
        ):
            return 'Waiting for fresh readings for the current provider session.'
        if v['status'] == 'running' and not drained:
            many = serving_list(v, raw)
            # Serving provider.toml's list rather than the launch agent's --model: say so.
            notice = (
                not many
                and not same_selection(raw, v['model'])
                and multi_model_notice(o.home, options)
            )
            if notice:
                return notice
            if (
                v['disabled'] is not False
                or not live.get('provider', {}).get('online')
                or not finite(raw.get('written_at'))
                or not -5 < now - raw['written_at'] < 10
            ):
                return 'Waiting for fresh readings for the current provider session.'
            if not (many or same_selection(raw, v['model'])):
                # Fresh readings, and what Darkbloom serves is neither the launch agent's model
                # nor provider.toml's list (inspect() takes the list when the daemon agrees).
                return (
                    'Darkbloom is serving a different model than its settings name. '
                    'Restart Darkbloom on the Mac, then try again.'
                )
            if many and not graceful_drain(raw):
                # Without a graceful drain, `start` would cut off accepted requests.
                return (
                    'Darkbloom serves %d models. Update Darkbloom to switch models without '
                    'interrupting work.' % len(raw.get('advertised_models'))
                )
            # The roster's serving eligibility covers one model or a pair; a list only needs
            # this Mac's fresh match.
            if (
                not (o.device_identity_ok if many else o.identity_ok)
                or not 0 <= now - o.identity_at < 180
                or o.identity_session != (raw.get('started_at'), raw.get('pid'))
            ):
                return 'Waiting for this Mac’s fresh, verified provider identity.'
        check = copy.deepcopy(live)
        if v['status'] == 'stopped':
            # Explicit Start selected permits an offline provider, never stale
            # host readings or an unknown/possibly-running process.
            check['provider'] = {**check.get('provider', {}), 'online': True, 'memoryGB': 0}
        # Switching a running provider: battery power and the 95 °C line don't hold an explicit
        # pick (thermal state does). Starting a stopped one keeps them: it may clear the file
        # cache first, and On uses this check too.
        move = 'manual' if v['status'] == 'running' else None
        return o.environment_reason(check, now, manual=True, move=move)

    def pause_refusal(self):
        """Why no model can be picked on the running Darkbloom while a pause on battery or a
        Darkbloom add-on's hold stands (guardian_pause.py, private), else None: the optimizer's
        tick carries a queued pick out and is off for the pause, so the pick says so now rather
        than waiting for the end of it."""
        pause = getattr(self.o, 'pause_on_battery', None)
        if pause is None:
            return None
        try:
            return pause.pick_refusal()
        except Exception:
            log.exception('Pause on battery could not be asked about a pick')
            return None

    def autopilot_refusal(self, v):
        """The refusal (AutopilotOwns / DarkbloomCantTakeCommands) a model change on this
        inspected provider gets now, else None."""
        control = getattr(self.o, 'provider_control', None)
        reader = getattr(control, 'autopilot', None)
        st = reader(v) if callable(reader) else None
        return autopilot.refusal(st) if st else None

    def rows(self, v, source, live, raw, state, now, blocked=False):
        from optimizer import finite, memory_budget
        from provider_reporting import observed_models

        o = self.o
        candidates = o.candidates({}, {}, live, state, manual=True)
        common = self.common_reason(v, source, live, raw, now)
        if common is None and v.get('status') == 'running':
            common = self.pause_refusal()
        # Enrolled in Darkbloom Autopilot (any phase) or 0.9.15: no pick, Start of a model or
        # replacement of a 3+ model list (each a `start --model`); the reason says why.
        refused = self.autopilot_refusal(v)
        # Switch stays usable while enrolled (Andrew, Oct 2): on the Mac, a model that passes
        # every other check can be picked with "Turn off Autopilot and switch", which runs the
        # card's own Turn off, then this pick (autopilot_view, switchTo). The owner's phone too
        # since 1.60 (Turn off works there); not while an Autopilot command runs, not on 0.9.15.
        after_autopilot = bool(
            refused is not None
            and getattr(refused, 'code', None) == autopilot.AutopilotOwns.code
            and 'disable' in (getattr(refused, 'choices', None) or ())
            and source in ('mac', 'phone')
            and v.get('status') == 'running'
            and not blocked
        )
        before_autopilot = common
        if refused is not None:
            common = str(refused)
        if blocked:
            # busy_state()'s words (who is changing models, to what); True from older callers.
            common = (
                blocked
                if isinstance(blocked, str)
                else 'Wait for the current operation to finish, or cancel the queued switch first.'
            )
        local = {x.get('id'): x for x in o.local}
        catalog = {x.get('id'): x for x in o.catalog}
        result = []
        authorization = (
            self.permission_status()
            if v.get('status') == 'stopped'
            else {'status': 'unknown', 'detail': ''}
        )
        reserve = configured_reserve_gb(o.home, v.get('options') or [])
        # What Darkbloom advertises or has loaded here (its last daemon-state reading).
        daemon = raw if isinstance(raw, dict) else {}
        serving = set(observed_models(daemon.get('advertised_models')))
        resident = serving | set(observed_models(daemon.get('warm_models')))
        for row in candidates:
            row = copy.deepcopy(row)
            model = row['id']
            disk = local.get(model) or {}
            spec = catalog.get(model) or {}
            runtime = bool(row.get('requiresRuntimeVerification'))
            reason = row.get('reason')
            if v.get('status') == 'stopped':
                # A stopped provider has no current roster/warm proof. Known
                # hardware/runtime may be explicitly attempted, then verified
                # through the same post-start identity/eligibility/decode path.
                caps = spec.get('required_provider_capabilities')
                caps_ok = isinstance(caps, list) and all(isinstance(c, str) and c for c in caps)
                known = bool(
                    caps_ok
                    and caps
                    and set(caps) <= {'apple_m5', 'mlx_nax'}
                    and re.fullmatch(
                        r'Apple M5(?: Pro| Max| Ultra)?',
                        (live.get('hardware') or {}).get('chip', ''),
                    )
                )
                if caps:
                    runtime = known
                    if (
                        known
                        and disk
                        and spec.get('active') is True
                        and finite(spec.get('min_ram_gb'))
                        and spec['min_ram_gb'] <= live.get('hardware', {}).get('memoryTotalGB', 0)
                        and finite(disk.get('estimated_memory_gb'))
                        and disk['estimated_memory_gb'] + 6
                        <= live.get('hardware', {}).get('memoryTotalGB', 0)
                    ):
                        reason = None
                    elif not known:
                        reason = 'The selected model’s runtime is not supported by verified local hardware.'
            if (
                not finite(disk.get('size_bytes'))
                or disk['size_bytes'] <= 0
                or disk.get('template_render_ok') is not True
            ):
                reason = 'Refresh models to verify downloaded files and the model template.'
            provider = {'memoryGB': 0} if v.get('status') == 'stopped' else live.get('provider', {})
            cache = (
                0
                if v.get('status') == 'stopped'
                else raw.get('capacity', {}).get('gpu_memory_cache_gb', 0)
            )
            budget = memory_budget(
                live.get('hardware', {}),
                provider,
                model,
                row.get('memoryGB'),
                cache,
                config_reserve=reserve,
            )
            recovery = self.cache_plan(
                v, live, state, budget, now, common is None and reason is None, authorization
            )
            memory_only = False
            # The model already loaded here is never short of memory for itself (QA b6324f57 #7).
            loaded = v.get('status') == 'running' and serving == {model}
            if not loaded and (not budget or budget['afterUnloadGB'] < budget['requiredGB']):
                # A model this Mac never has room for: say so, not "close other workloads".
                # "Never" by Darkbloom's default reserve, as everywhere (model_fit): a raised
                # memory_reserve_gb only fails the live budget above, in its own words. Never for
                # a model Darkbloom has advertised or loaded here: this Mac does load it.
                too_big = None
                if model not in resident:
                    too_big = model_fit.too_big_reason(
                        model,
                        model_fit.catalog_weights_gb(spec),
                        live.get('hardware', {}).get('memoryTotalGB'),
                    )
                if too_big:
                    reason = reason or too_big
                elif not recovery['canAttempt']:
                    # Only BloomGauge's estimate holds a running switch: "Switch anyway" (Andrew,
                    # Oct 4) may send it; Darkbloom's own load check decides.
                    memory_only = bool(
                        budget and reason is None and common is None and v.get('status') == 'running'
                    )
                    reason = (
                        reason
                        or recovery['detail']
                        or 'Not enough verified available memory for the selected model. Close other workloads and refresh.'
                    )
            start_reason = common or reason
            switch_reason = common or reason
            row['afterAutopilot'] = bool(after_autopilot and (before_autopilot or reason) is None)
            row.update(
                canStart=v.get('status') == 'stopped' and start_reason is None,
                startReason=start_reason
                if v.get('status') == 'stopped'
                else 'Start is available when the provider is stopped.',
                canSwitch=v.get('status') == 'running' and switch_reason is None,
                switchReason=switch_reason
                if v.get('status') == 'running'
                else 'Switch is available when the provider is running.',
                requiresRuntimeVerification=runtime,
                memoryShortOnly=memory_only,
                loadBudget=budget,
                cacheRecovery=recovery,
            )
            result.append(row)
        return result

    def decorate(self, value, remote=False):
        o = self.o
        value['selectionResult'] = None
        value['providerControl']['cacheRecoveryAuthorization'] = self.permission_status()
        value['providerControl']['selectionActionSupported'] = True
        value['providerControl']['endpointSetupRequired'] = (
            value['providerControl'].get('endpoint') == 'setup'
        )
        value['busyKind'] = value['busyReason'] = None
        try:
            v = o.provider_control.inspect()
            with o.lock:
                live = copy.deepcopy(o.live) or {}
                raw = copy.deepcopy(o.raw)
                state = copy.deepcopy(o.state)
                busy, blocked = self.busy_state(state)
            value['busyKind'], value['busyReason'] = busy, blocked
            # Use the same inspected status/token for the response and eligibility.
            value['providerControl'].update(
                status=v['status'],
                version=v['version'],
                model=v['model'],
                endpointSetupRequired='--local-endpoint' not in v['options'],
            )
            value['session'] = session_key(v['raw'])
            rows = self.rows(
                v, 'phone' if remote else 'mac', live, raw, state, time.time(), blocked
            )
            fields = (
                'id',
                'name',
                'available',
                'reason',
                'memoryGB',
                'loadBudget',
                'requiresRuntimeVerification',
                'runtimeProof',
                'canStart',
                'startReason',
                'canSwitch',
                'switchReason',
                'memoryShortOnly',
                'cacheRecovery',
                # The picker hides a retired model that isn't downloaded here and hasn't
                # earned here in 14 days (manual-model-picker.tsx, hiddenModels).
                'downloaded',
                'retired',
                # Enrolled in Autopilot: passes every check but Autopilot's (Turn off and switch).
                'afterAutopilot',
            )
            value['models'] = [{k: row.get(k) for k in fields} for row in rows]
            # The confirmation's line on the first paid request after this switch (R6, Oct 2).
            try:
                estimate = o.first_request_estimator(live, time.time())
                for row in value['models']:
                    row['firstRequest'] = estimate(row['id'])
            except Exception:
                log.exception('Could not estimate the first paid request')
            request = state.get('selectionRequest') or {}
            receipt = state.get('manualResult') or {}
            if request.get('id') and receipt.get('id') == request['id']:
                status = receipt.get('status')
                if status in ('recovered', 'interrupted'):
                    status = 'failed'
                if (
                    status == 'queued'
                    and (state.get('pending') or {}).get('requestId') == request['id']
                ):
                    status = 'working'
                from provider_reporting import observed_models

                current = (
                    v['status'] == 'running'
                    and (
                        set(observed_models(v['raw'].get('advertised_models')))
                        == set(request['models'])
                        if request.get('models')  # a Manual set (admit_set)
                        else same_selection(v['raw'], request['model'])
                    )
                    and receipt.get('session') == session_key(v['raw'])
                )
                if (
                    status in ('queued', 'working', 'failed', 'cancelled')
                    or status in ('completed', 'unchanged')
                    and current
                ):
                    value['selectionResult'] = {
                        k: receipt.get(k) for k in ('id', 'model', 'detail', 'at')
                    }
                    value['selectionResult'].update(status=status, kind=request['kind'])
                    if receipt.get('models'):
                        value['selectionResult']['models'] = list(receipt['models'])
                    if receipt.get('status') == 'recovered':
                        # Your pick couldn't load, so the model that was running is back: the
                        # notice says so (its detail is the one-sentence reason).
                        value['selectionResult']['recovered'] = True
            if v['status'] != 'running':
                value['currentModel'] = None
                value['warmup'] = {
                    'status': 'waiting',
                    'model': None,
                    'detail': 'Provider is stopped.'
                    if v['status'] == 'stopped'
                    else 'Waiting for verified provider status.',
                }
                if (value.get('lastResult') or {}).get('status') in ('completed', 'unchanged'):
                    value['lastResult'] = None
                value['queue'].update(activity='unknown', fresh=False, idleSeconds=0)
        except (OSError, ValueError, KeyError, TypeError):
            for row in value['models']:
                row.update(
                    canStart=False,
                    canSwitch=False,
                    startReason='Provider status could not be verified. Refresh.',
                    switchReason='Provider status could not be verified. Refresh.',
                    requiresRuntimeVerification=bool(row.get('requiresRuntimeVerification')),
                )
        return value

    def busy_state(self, state):
        """(kind, words) while a pick can't be taken because something else is changing models,
        else (None, None). Caller holds o.lock. kind: update, closing, switch, queued, warmup or
        command; the words say who is busy, with what, and what to wait for."""
        o = self.o
        pending = state.get('pending') or {}
        queued = state.get('requestedModel')
        if o.update_guard.active():
            return 'update', (
                'BloomGauge is preparing an update. Try this model change again after it '
                'finishes or is cancelled.'
            )
        if o.stop.is_set():
            return 'closing', 'BloomGauge is closing. Try again after it reopens.'
        if pending.get('kind') == 'model-slots':
            return 'switch', (
                'BloomGauge is restarting Darkbloom to apply Models held at once. You can pick a '
                'model when it finishes.'
            )
        if pending:
            from optimizer import shown, switching_by

            target = shown(self.o, pending['model']) if pending.get('model') else 'a model'
            by = switching_by(pending, state)
            if by == 'you':
                return 'switch', (
                    'Your switch to %s is in progress. You can pick again when it finishes.'
                    % target
                )
            who = {'manager': 'The Manager', 'optimizer': 'The Manager'}.get(by, 'BloomGauge')
            same = pending.get('model') == pending.get('previous')
            verb = 'restarting' if same else 'switching to'
            return 'switch', (
                '%s is %s %s. You can pick a model when it finishes.' % (who, verb, target)
            )
        if queued:
            if (state.get('requestedKind') or '') == 'manual':
                return 'queued', (
                    'Your switch to %s is queued. Cancel it, or wait for it to finish.'
                    % selection_label(queued)
                )
            return 'queued', (
                'BloomGauge is about to switch back to %s. You can pick a model when it finishes.'
                % selection_label(queued)
            )
        if o.warmup_worker and o.warmup_worker.is_alive():
            model = (o.warmup or {}).get('model')
            return 'warmup', (
                'BloomGauge is checking that %s is warm. Try again in a few seconds.'
                % (selection_label(model) if model else 'the model')
            )
        if o.worker and o.worker.is_alive() or o.command_lock.locked():
            return 'command', (
                'BloomGauge is finishing a Darkbloom command. Try again in a few seconds.'
            )
        return None, None

    def replay(self, data, source):
        o = self.o
        for old in o.state.get('selectionRequests', []):
            if old['id'] == data['requestId']:
                if old['body'] != data or old['source'] != source:
                    raise ValueError('This request ID was already used for a different command.')
                return True
        for group in ('manualRequests', 'providerRequests'):
            if any(x['id'] == data['requestId'] for x in o.state.get(group, [])):
                raise ValueError('This request ID was already used for a different command.')
        return False

    def action(self, data, source):
        self.admit(data, source)
        value = self.o.manual_snapshot(remote=source == 'phone')
        request_id = str(uuid.UUID(data['requestId']))
        if (value.get('selectionResult') or {}).get('id') != request_id:
            # A request-specific reply must settle a lost response even when a
            # later choice/stop made its completion unsuitable as current UI.
            # This receipt never asserts current readiness or replays a command.
            with self.o.lock:
                old = next(x for x in self.o.state['selectionRequests'] if x['id'] == request_id)
                latest = copy.deepcopy(self.o.state.get('manualResult')) or {}
                active = (
                    (self.o.state.get('pending') or {}).get('requestId') == request_id
                    or self.o.state.get('requestId') == request_id
                    and self.o.state.get('requestedModel')
                )
            status = 'working' if active else 'cancelled'
            detail = (
                (latest.get('detail') or 'The accepted selection is still being checked.')
                if active
                else 'This earlier request was accepted, but the provider or a newer selection changed. No command was repeated.'
            )
            value['selectionResult'] = {
                'id': request_id,
                'model': old['body']['model'],
                'kind': old['kind'],
                'status': status,
                'detail': detail,
                'at': time.time(),
            }
        return value

    def admit(self, data, source, confirm=None):
        """`confirm` (beta 59's Confirm, mode_confirm.py): {'commit': f(state, now), 'manager':
        whether the Manager is on after it, 'runFor': the timed choices it allows, 'then': where a
        timed run goes next}. Its commit runs inside this admission's one state change, after
        every check passed: nothing is changed when a check refuses, and a failed save undoes
        both."""
        o = self.o
        if (
            set(data) - {'trialHours', 'memoryOverride'}
            != {
                'action',
                'requestId',
                'model',
                'expectedProvider',
                'expectedSession',
                'verifyRuntime',
            }
            or data.get('action') != 'select'
        ):
            raise ValueError(
                'Refresh the model controls and review the selected model before sending this command.'
            )
        # "Try X for 1, 2 or 4 h" (0: until you end it) with the Manager on: a trial, not a pin.
        trial = data.get('trialHours') if 'trialHours' in data else None
        override = data.get('memoryOverride', False)
        if type(override) is not bool:
            raise ValueError('Refresh the model controls and review the selected model before sending this command.')
        if 'trialHours' in data and (
            type(trial) is not int
            or trial not in (0,) + tuple((confirm or {}).get('runFor') or manager_mod.TRIAL_HOURS)
        ):
            raise ValueError('Choose 1, 2 or 4 hours, or until you stop the trial.')
        if source not in ('mac', 'phone') or not isinstance(data['verifyRuntime'], bool):
            raise ValueError('Explicit runtime verification and a trusted source are required.')
        try:
            request_id = str(uuid.UUID(data['requestId']))
        except (ValueError, TypeError, AttributeError):
            raise ValueError('A valid request ID is required.') from None
        data = {**data, 'requestId': request_id}
        # Who sent a model pick (the Mac window, the phone, or a Confirm that carries one): the
        # switch readout says "You picked it", and this line says from where (Oct 20).
        log.info(
            'Model pick received: %s from %s, request %s%s',
            data['model'] if isinstance(data['model'], str) else '?',
            source,
            request_id,
            ' (with a Confirm)' if confirm else '',
        )
        if (
            not isinstance(data['model'], str)
            or len(members(data['model'])) != 1
            or len(data['model']) > 200
        ):
            raise ValueError('Select one supported model from the current list.')
        if not all(
            isinstance(data[k], str) and 0 < len(data[k]) <= 128
            for k in ('expectedProvider', 'expectedSession')
        ):
            raise ValueError('Refresh the provider state before selecting a model.')
        with o.lock:
            repeated = self.replay(data, source)
        if repeated:
            return None
        # Event log only: once per pick, and only for one that passed the checks above (a retry
        # of the same request, or a malformed one, is not a second pick).
        bloom_events.emit(
            'pick.received',
            model=data['model'],
            from_=source,
            confirm=bool(confirm),
            req=request_id,
        )
        v = o.provider_control.inspect()
        refused = self.autopilot_refusal(v)
        if refused is not None:
            raise refused  # with its code (autopilot.payload): nothing was queued or sent
        with o.lock:
            live = copy.deepcopy(o.live) or {}
            raw = copy.deepcopy(o.raw)
            state = copy.deepcopy(o.state)
        rows = self.rows(v, source, live, raw, state, time.time())
        row = next((x for x in rows if x['id'] == data['model']), None)
        with o.lock:
            if self.replay(data, source):
                return None
            busy = self.busy_state(o.state)[1]
            if busy:
                # Expected while another change runs (a Manager move can start between the
                # page's last reading and this click): refused with what to wait for.
                raise Busy(busy)
            o.update_guard.require_available()
            if (
                v['version'] != data['expectedProvider']
                or v['controlVersion'] != o.control_version()
                or data['expectedSession'] != session_key(v['raw'])
                or data['expectedSession'] != session_key(o.raw)
                or live.get('account') != (o.live or {}).get('account')
                or live.get('device') != (o.live or {}).get('device')
            ):
                raise ValueError(
                    'The provider or account changed. Refresh and review the selected model again.'
                )
            kind = 'start' if v['status'] == 'stopped' else 'switch'
            # Replacing a 3+ model selection starts the pick directly (run_start).
            replace = kind == 'switch' and restart_pick(v, raw)
            anyway = bool(
                override and row and kind == 'switch' and not replace and row.get('memoryShortOnly')
            )
            if not row or not (row['canStart' if kind == 'start' else 'canSwitch'] or anyway):
                raise ValueError(
                    (row or {}).get('startReason' if kind == 'start' else 'switchReason')
                    or 'This model cannot be selected from the current provider state.'
                )
            if row['requiresRuntimeVerification'] and not data['verifyRuntime']:
                raise ValueError(
                    'Confirm runtime verification for this selected model before starting or switching.'
                )
            setup = '--local-endpoint' not in v['options']
            manager = getattr(o, 'manager', None)
            # With the Manager off the trial is BloomGauge's own (optimizer.manual_trial_tick):
            # the same switch as a pick, then the same switch back once the time is up.
            manager_trial = trial is not None and (
                bool(confirm['manager'])
                if confirm is not None
                else bool(manager and manager.active())
            )
            if trial is not None:
                if kind != 'switch':
                    raise ValueError('Darkbloom is stopped. Start a model first, then try another.')
                if replace and not manager_trial:
                    # With the Manager off, a pick sent as a Start (several models served, or a
                    # fenced drain) never reaches switch_done's trial hook: refuse rather than
                    # wait forever. The Manager's own trial starts from its resume on any path.
                    raise ValueError(
                        'A trial can’t start while Darkbloom serves several models. '
                        'Pick the model without a trial to run only it, then try another.'
                    )
                if model_is_current(v, data['model'], replace):
                    raise ValueError(
                        '%s is already running, so there is nothing to try.'
                        % manager_mod.model_name(o, data['model'])
                    )
                home = ((o.state.get('manager') or {}).get('home') or {}).get('model')
                if manager_trial and data['model'] == home:
                    raise ValueError(
                        '%s is the model the Manager runs, so there is nothing to try. Choose it on Run instead.'
                        % manager_mod.model_name(o, data['model'])
                    )
            # The model Darkbloom already serves, picked while it finishes a request behind a drain
            # that timed out (Oct 24): a start now drains again behind that same request, for
            # another 10 minutes at $0. Under the Manager it is a pick of the current model (the
            # Manager repairs the drain); with it off nothing is sent until the request ends
            # (held_tick). Only for a drain BloomGauge may repair, which auto_force_tick bounds.
            held = bool(
                replace
                and trial is None
                and not serving_list(v, raw)
                and data['model'] == v['model']
                and not setup
                and raw.get('inference_active') is True
                and manager is not None
                and manager.repairable(raw)
            )
            if held:
                replace = False
                held = not (
                    bool(confirm['manager']) if confirm is not None else manager.active()
                )
            before = copy.deepcopy(o.state)
            now = time.time()
            if confirm is not None:
                confirm['commit'](o.state, now)  # the mode, in this same state change
            model = data['model']
            request = {
                'id': request_id,
                'model': model,
                'kind': kind,
                'source': source,
                'at': now,
                'setupEndpoint': setup,
            }
            if replace:
                request['replace'] = True
            o.state['selectionRequests'] = (
                o.state.get('selectionRequests', [])
                + [{'id': request_id, 'body': data, 'source': source, 'kind': kind}]
            )[-32:]
            o.state['selectionRequest'] = copy.deepcopy(request)
            unchanged = (
                kind == 'switch' and not replace and model == v['model'] and not setup and not held
            )
            # Under the manager a manual pick becomes the pin and automatic control resumes after
            # it; a trial's pick starts the trial instead (manager.start_trial).
            resume = bool(
                manager
                and manager.manual_queued(
                    request_id, model, unchanged, trial=trial, current=v['model']
                )
            )
            # Any pick ends an earlier trial of yours; a trial with the Manager off is recorded
            # here and starts when its switch lands (optimizer.switch_done's manualTrial hook).
            o.state.pop('manualTrial', None)
            o.state.pop('heldPick', None)
            if held:
                # The start the pick would send, sent once by held_tick when the request ends.
                o.state['heldPick'] = {
                    'request': {**request, 'replace': True},
                    'data': copy.deepcopy(data),
                    'session': session_key(v['raw']),
                    'at': now,
                }
            if trial is not None and not resume:
                o.state['manualTrial'] = {
                    'id': request_id,
                    'model': model,
                    'from': v['model'],
                    'hours': trial or None,
                    'at': now,
                    'startedAt': None,
                    'until': None,
                    'ended': False,
                    **({'then': confirm['then']} if (confirm or {}).get('then') else {}),
                }
            if bool(resume and unchanged) != (o.state.get('mode') != 'observe'):
                bloom_events.hint('pick')  # only if it flips the mode; a Confirm's hint stands
            o.state.update(
                mode='demand' if resume and unchanged else 'observe',
                account=live['account'],
                device=live['device'],
                requestedModel=None,
                requestedKind=None,
                requestId=None,
                requestedAt=None,
                requestedSession=None,
                requestedLaunchSignature=None,
            )
            o.state.pop('demandProposal', None)
            o.state.pop('rollbackModel', None)
            o.state['manualResult'] = {
                'id': request_id,
                'model': model,
                'at': now,
                'status': 'unchanged'
                if unchanged
                else 'working'
                if kind == 'start' or replace
                else 'queued',
                'detail': held_text(o, model)
                if held
                else 'This model is already selected. It is now your pick; automatic control continues.'
                if unchanged and resume
                else 'This model is already selected. Automatic switching is paused.'
                if unchanged
                else 'Preparing the selected model; cache cleanup and memory recheck are required before start.'
                if kind == 'start' and row['cacheRecovery']['canAttempt']
                else 'Starting the selected model and verifying readiness.'
                if kind == 'start'
                else 'Replacing the %d models Darkbloom serves with the selected model and verifying readiness.'
                % len(raw.get('advertised_models') or [])
                if replace and serving_list(v, raw)
                else 'Starting Darkbloom again with the selected model and verifying readiness.'
                if replace
                else 'Switch queued. Once it is ready the trial starts: %s, then back to %s.'
                % (
                    'for %s' % manager_mod.hours_text(trial) if trial else 'until you end it',
                    manager_mod.model_name(o, trial_from(o.state) if resume else v['model']),
                )
                if trial is not None
                else 'Switch queued. Once it is ready it becomes your pick, and the Manager keeps '
                'it running.'
                if resume
                else 'Manual switch queued. Automatic switching is paused.',
                'session': session_key(v['raw']) if unchanged else None,
            }
            if kind == 'start' or replace:
                o.state['pending'] = {
                    'kind': 'manual-start',
                    'model': model,
                    'requestId': request_id,
                    'at': now,
                }
            elif not unchanged and not held:
                from optimizer import launch_signature

                o.state.update(
                    requestedModel=model,
                    requestedKind='manual',
                    requestId=request_id,
                    requestedAt=now,
                    requestedVerifyRuntime=data['verifyRuntime'],
                    requestedMemoryOverride=request_id if anyway else None,
                    expectedModel=v['model'],
                    requestedSession=session_key(v['raw']),
                    requestedLaunchSignature=launch_signature(v['options'], v['environment']),
                )
            try:
                o.save()
                o.automatic_control.cancel('Manual selection cancelled automatic switching.')
            except Exception:
                o.state = before
                try:
                    o.save()
                except Exception:
                    pass
                raise
            if unchanged:
                bloom_events.emit('pick.done', model=model, req=request_id, status='unchanged')
            o.proposal = None
            o.next_switch = None
            o.status = (
                'observing' if unchanged else 'starting' if kind == 'start' or replace else 'waiting'
            )
            o.detail = o.state['manualResult']['detail']
            if kind == 'start' or replace:
                o.warmup = {}
                o.worker = threading.Thread(
                    target=self.run_start,
                    args=(
                        copy.deepcopy(request),
                        copy.deepcopy(data),
                        copy.deepcopy(v),
                        live['account'],
                        live['device'],
                    ),
                    daemon=True,
                )
                o.worker.start()
        return None

    def held_tick(self, now):
        """A pick admit held (state['heldPick']) while Darkbloom finished a request: once that
        request ends, the one `darkbloom start` the pick would have sent (run_start), which also
        turns launchd's restart-on-crash back on. Dropped, sending nothing, when anything changed
        first: the mode, the pick, the provider session, or the drain (auto_force_tick's restart
        at 20 minutes ends both). True when it started the pick."""
        o = self.o
        with o.lock:
            held = o.state.get('heldPick')
            if not isinstance(held, dict):
                return False
            held = copy.deepcopy(held)
            raw = copy.deepcopy(o.raw) or {}
            live = copy.deepcopy(o.live) or {}
        request = held.get('request') or {}
        v = o.provider_control.inspect()
        with o.lock:
            if o.state.get('heldPick') != held:
                return False
            result = o.state.get('manualResult') or {}
            mine = result.get('id') == request.get('id')
            done = None
            if o.state.get('mode') != 'observe':
                done = ('cancelled', 'Automatic control is on, so the Manager reopens Darkbloom.')
            elif (o.state.get('selectionRequest') or {}).get('id') != request.get('id'):
                done = ('cancelled', None)
            elif session_key(raw) != held.get('session') or not fenced_drain(
                v['status'], v.get('disabled'), raw
            ):
                serving = (
                    v['status'] == 'running'
                    and v['model'] == request.get('model')
                    and not fenced_drain(v['status'], v.get('disabled'), raw)
                )
                done = (
                    ('unchanged', 'Darkbloom is taking work again on %s. Automatic switching is '
                     'paused.' % manager_mod.model_name(o, request.get('model')))
                    if serving
                    else ('cancelled', 'Darkbloom changed while your pick waited, so nothing was '
                          'sent. Pick a model again if you need to.')
                )  # fmt: skip
            if done is not None:
                o.state.pop('heldPick', None)
                if mine and done[1]:
                    o.state['manualResult'] = {
                        **result,
                        'status': done[0],
                        'detail': done[1],
                        'at': now,
                        'session': session_key(raw) if done[0] == 'unchanged' else None,
                    }
                o.save()
                return False
            # Still finishing the request, or something else is changing models: wait.
            if (
                raw.get('inference_active') is not False
                or self.busy_state(o.state)[1]
                or (o.worker and o.worker.is_alive())
                or o.update_guard.active()
            ):
                return False
            o.state.pop('heldPick', None)
            o.state['selectionRequest'] = copy.deepcopy(request)
            o.state['pending'] = {
                'kind': 'manual-start',
                'model': request['model'],
                'requestId': request['id'],
                'at': now,
            }
            o.state['manualResult'] = {
                **result,
                'status': 'working',
                'detail': 'The request finished. Starting Darkbloom again with %s and verifying '
                'readiness.' % manager_mod.model_name(o, request['model']),
                'at': now,
                'session': None,
            }
            o.save()
            o.status = 'starting'
            o.detail = o.state['manualResult']['detail']
            o.warmup = {}
            o.worker = threading.Thread(
                target=self.run_start,
                args=(
                    copy.deepcopy(request),
                    copy.deepcopy(held.get('data') or {}),
                    copy.deepcopy(v),
                    live.get('account'),
                    live.get('device'),
                ),
                daemon=True,
            )
            o.worker.start()
        log.info('Held pick sent: %s, request %s', request['model'], request['id'])
        return True

    # ---- beta 59: a Manual set of 2 or more models ----

    def action_set(self, data, source):
        self.admit_set(data, source)
        return self.o.manual_snapshot(remote=source == 'phone')

    def admit_set(self, data, source, confirm=None):
        """Your Manual set (beta 59): 2 to MAX_SET models from the current list, started together
        by one `darkbloom start` (run_set) with the Manager off. Memory short is allowed (Andrew,
        Oct 8: warn, don't block): Darkbloom loads what fits and the rest on demand. The same
        target binding as a single pick (admit): the provider, session, account and device the
        page saw, Autopilot's refusal, nothing else changing models."""
        o = self.o
        if set(data) != SET_KEYS or data.get('action') != 'select-set':
            raise ValueError(
                'Refresh the model controls and review the selected models before sending this command.'
            )
        if source not in ('mac', 'phone') or not isinstance(data['verifyRuntime'], bool):
            raise ValueError('Explicit runtime verification and a trusted source are required.')
        try:
            request_id = str(uuid.UUID(data['requestId']))
        except (ValueError, TypeError, AttributeError):
            raise ValueError('A valid request ID is required.') from None
        models = data['models']
        if (
            not isinstance(models, list)
            or not 2 <= len(models) <= MAX_SET
            or any(
                not isinstance(m, str) or not 0 < len(m) <= 200 or len(members(m)) != 1
                for m in models
            )
            or len(set(models)) != len(models)
        ):
            raise ValueError('Choose 2 to %d models from the current list.' % MAX_SET)
        if not all(
            isinstance(data[k], str) and 0 < len(data[k]) <= 128
            for k in ('expectedProvider', 'expectedSession')
        ):
            raise ValueError('Refresh the provider state before selecting models.')
        data = {**data, 'requestId': request_id}
        with o.lock:
            if self.replay(data, source):
                return None
        # Event log only: once per pick, after the checks above (see admit).
        bloom_events.emit(
            'pick.received',
            model=models[0],
            from_=source,
            confirm=bool(confirm),
            req=request_id,
        )
        v = o.provider_control.inspect()
        refused = self.autopilot_refusal(v)
        if refused is not None:
            raise refused  # with its code (autopilot.payload): nothing was queued or sent
        with o.lock:
            live = copy.deepcopy(o.live) or {}
            raw = copy.deepcopy(o.raw)
            state = copy.deepcopy(o.state)
        rows = {x['id']: x for x in self.rows(v, source, live, raw, state, time.time())}
        for model in models:
            row = rows.get(model)
            name = manager_mod.model_name(o, model)
            if not row or not row.get('available'):
                raise ValueError(
                    (row or {}).get('reason') or '%s can’t be selected right now.' % name
                )
            if row['cacheRecovery']['needed']:
                raise ValueError('Start %s on its own first: its files need a cache cleanup.' % name)
            if row['requiresRuntimeVerification'] and not data['verifyRuntime']:
                raise ValueError(
                    'Confirm runtime verification for the selected models before starting them.'
                )
        with o.lock:
            if self.replay(data, source):
                return None
            busy = self.busy_state(o.state)[1]
            if busy:
                raise Busy(busy)
            o.update_guard.require_available()
            if (
                v['version'] != data['expectedProvider']
                or v['controlVersion'] != o.control_version()
                or data['expectedSession'] != session_key(v['raw'])
                or data['expectedSession'] != session_key(o.raw)
                or live.get('account') != (o.live or {}).get('account')
                or live.get('device') != (o.live or {}).get('device')
            ):
                raise ValueError(
                    'The provider or account changed. Refresh and review the selected models again.'
                )
            from provider_reporting import observed_models

            running = v['status'] != 'stopped'
            now = time.time()
            label = ' + '.join(manager_mod.model_name(o, m) for m in models)
            before = copy.deepcopy(o.state)
            if confirm is not None:
                confirm['commit'](o.state, now)  # the mode, in this same state change
            o.state['selectionRequests'] = (
                o.state.get('selectionRequests', [])
                + [{'id': request_id, 'body': data, 'source': source, 'kind': 'start'}]
            )[-32:]
            unchanged = running and set(observed_models(raw.get('advertised_models'))) == set(models)
            o.state.pop('manualTrial', None)
            if o.state.get('mode') != 'observe':
                bloom_events.hint('pick')
            o.state.update(
                mode='observe',  # Manual: the Manager is off
                account=live['account'],
                device=live['device'],
                requestedModel=None,
                requestedKind=None,
                requestId=None,
                requestedAt=None,
                requestedSession=None,
                requestedLaunchSignature=None,
                modeChangedAt=now,
            )
            o.state.pop('demandProposal', None)
            o.state.pop('rollbackModel', None)
            # Where a pair that never loads goes back to: the model serving right now (or, for a
            # pick made while an earlier one has not loaded, the one that served before that).
            # Nothing for a pick that changes nothing, a Mac serving nothing, or more than two
            # models.
            try:
                seen = session_key(v['raw']) == getattr(
                    getattr(o, 'manager', None), 'warm_session', 0
                )
                origin = manager_mod.pick_origin(
                    v['raw'], models, request_id, now, seen, o.state.get('pickFrom')
                )
            except Exception:
                log.exception('Could not note what ran before the pick')  # the pick goes on
                origin = None
            if origin:
                o.state['pickFrom'] = origin
            else:
                o.state.pop('pickFrom', None)
            request = {
                'id': request_id,
                'model': models[0],
                'models': list(models),
                'kind': 'start',
                'source': source,
                'at': now,
                'setupEndpoint': '--local-endpoint' not in v['options'],
            }
            if running:
                request['replace'] = True
            o.state['selectionRequest'] = copy.deepcopy(request)
            if unchanged and not request['setupEndpoint']:
                o.state['manualSet'] = {'id': request_id, 'models': list(models), 'at': now}
                o.state['manualResult'] = {
                    'id': request_id,
                    'model': models[0],
                    'models': list(models),
                    'at': now,
                    'status': 'unchanged',
                    'detail': 'These models are already running. The Manager is off.',
                    'session': session_key(v['raw']),
                }
            else:
                o.state['manualResult'] = {
                    'id': request_id,
                    'model': models[0],
                    'models': list(models),
                    'at': now,
                    'status': 'working',
                    'detail': 'Starting Darkbloom with %s.' % label,
                    'session': None,
                }
                o.state['pending'] = {
                    'kind': 'manual-start',
                    'model': models[0],
                    'models': list(models),
                    'requestId': request_id,
                    'at': now,
                }
            try:
                o.save()
                o.automatic_control.cancel('Manual selection cancelled automatic switching.')
            except Exception:
                o.state = before
                try:
                    o.save()
                except Exception:
                    pass
                raise
            o.proposal = None
            o.next_switch = None
            o.detail = o.state['manualResult']['detail']
            if o.state['manualResult']['status'] == 'unchanged':
                bloom_events.emit('pick.done', model=models[0], req=request_id, status='unchanged')
                o.status = 'observing'
                return None
            o.status = 'starting'
            o.warmup = {}
            o.worker = threading.Thread(
                target=self.run_set,
                args=(
                    copy.deepcopy(request),
                    copy.deepcopy(data),
                    copy.deepcopy(v),
                    live['account'],
                    live['device'],
                ),
                daemon=True,
            )
            o.worker.start()
        return None

    def verify_set(self, models, previous_session, timeout=SET_VERIFY_SECONDS):
        """Wait for set_verified on the daemon's own state; False at the deadline, on a load error
        or when BloomGauge stops."""
        o = self.o
        deadline = time.time() + timeout
        while not o.stop.is_set() and time.time() < deadline:
            try:
                raw = o.read_state()
            except Exception:
                raw = {}
            if raw.get('last_model_load_error') and raw.get('started_at') != previous_session:
                return False
            if set_verified(raw, models, previous_session, time.time()):
                with o.lock:
                    o.raw = copy.deepcopy(raw)
                return True
            o.stop.wait(2)
        if time.time() >= deadline:
            bloom_events.emit(
                'op.timeout', step='readiness', waited=timeout, code='readiness-timeout'
            )
        return False

    def recover_set(self, models):
        """After a set start where none of the models became ready (run_set, inside its command
        lock): when that left Darkbloom stopped or drained, ONE plain `darkbloom restart` through
        the restart budget, which starts whatever list Darkbloom kept or restored (provider.toml).
        Never --model, never another model (BK Main and BK Guardian, Oct 9). True when it was
        sent; a Darkbloom that runs is the Guardian's to judge, not a reason to restart it."""
        o = self.o
        try:
            from guardian_modes import enabled as keep_earning

            with o.lock:
                if not keep_earning(o.state):
                    return False  # Keep this Mac earning is off: nothing restarts by itself
        except ImportError:
            pass  # the public build has no Guardian: as before
        try:
            v = o.provider_control.inspect()
            raw = v['raw'] if isinstance(v.get('raw'), dict) else {}
            stopped = v['status'] != 'running'
            if not stopped and not manager_mod.closed(raw):
                return False
            why = (
                'Your models did not become ready and Darkbloom is %s: starting it again with '
                'the list it kept.' % ('stopped' if stopped else 'drained')
            )
            refused = o.guardian_check(
                'manual.set-recover',
                'recovery',
                why,
                raw=raw,
                record=True,
                action='start' if stopped else 'restart',
                down=True,
                plain=True,
            )
            if refused:
                log.info('Set recovery not sent: %s', refused)
                return False
            o.restart_service(
                'manual.set-recover',
                why,
                raw=raw,
                options=v.get('options'),
                environment=v.get('environment'),
            )
            return True
        except Exception:
            log.exception('Manual set recovery failed')
            return False

    def set_failed_text(self, request):
        """What a set start that never became ready says. A pair you picked while another model
        served has a way back (state['pickFrom']): with Keep this Mac earning on, the Guardian
        sends the Mac to it if the pair can't load (manager.pick_back). Otherwise BloomGauge
        starts no other model."""
        o = self.o
        try:
            from guardian_modes import enabled as keep_earning
        except ImportError:  # the public build has no Guardian
            keep_earning = None
        try:
            warm = o.read_state().get('warm_models')
        except Exception:
            warm = None
        warm = set(warm) if isinstance(warm, list) else set()
        with o.lock:
            origin = o.state.get('pickFrom')
            before = (
                origin.get('from')
                if keep_earning
                and keep_earning(o.state)
                and isinstance(origin, dict)
                and origin.get('id') == request['id']
                and not warm & set(request.get('models') or ())  # one of them serves: it stays
                else None
            )
        if not before:
            return (
                'Darkbloom started, but none of these models became ready. BloomGauge '
                'didn’t start any other model.'
            )
        return (
            'Darkbloom started, but none of these models became ready. If they can’t load, '
            'BloomGauge goes back to %s, which %s serving before.'
            % (
                ' + '.join(manager_mod.model_name(o, m) for m in members(before)),
                'was' if len(members(before)) == 1 else 'were',
            )
        )

    def run_set(self, request, data, expected, account, device):
        """admit_set's worker: rechecks the target, then one `darkbloom start` with every model
        of the set (Optimizer.command_models), then verify_set. A failure starts no other model
        itself (the Guardian's way back to the model before is manager.pick_back); Darkbloom may
        restore provider.toml's list (multi_model_notice)."""
        from optimizer import ExternalChange, DemandDeferred

        o = self.o
        models = request['models']
        label = ' + '.join(manager_mod.model_name(o, m) for m in models)
        status = 'failed'
        detail = 'The selected models could not be verified. Refresh before trying again.'
        refusal = None
        recovered = False
        result_session = None
        try:
            with o.command_lock:
                current = o.provider_control.inspect()
                if not self.same_stopped_context(current, expected, account, device, request):
                    raise ValueError(
                        'The provider, account or request changed before start. No command was sent.'
                    )
                refused = self.autopilot_refusal(current)
                if refused is not None:
                    raise refused
                for model in models:
                    o.verify_local_target(model, current['options'])
                final = o.provider_control.inspect()
                if not self.same_stopped_context(final, expected, account, device, request):
                    raise ValueError('The provider changed before dispatch. No command was sent.')
                options = list(current['options'])
                if request['setupEndpoint']:
                    options.append('--local-endpoint')
                self.start_progress(request, 'Starting Darkbloom with %s.' % label)
                with o.lock:
                    o.warmup = {}
                    o.next_identity = 0
                    o.previous = None
                    o.idle_since = None
                o.guardian_check(
                    'manual.start',
                    'manual',
                    'Your model pick.',
                    target=models[0],
                    raw=current['raw'],
                    record=True,
                    action='restart' if request.get('replace') else 'start',
                )
                o.command_models(models, options, current['environment'], label)
                if not self.verify_set(models, expected['raw'].get('started_at')):
                    recovered = self.recover_set(models)
                    raise ValueError(self.set_failed_text(request))
                status = 'completed'
                with o.lock:
                    result_session = session_key(o.raw)
                detail = '%s running. Darkbloom loads them as requests come in.' % label
        except autopilot.REFUSED as error:
            status, detail, refusal = 'cancelled', str(error), error
        except DemandDeferred:
            detail = 'A selected model’s files or the current catalog could not be verified. Refresh the model list and retry.'
        except (ValueError, ExternalChange) as error:
            detail = str(error)
        except Exception:
            log.exception('Manual set start failed')  # CLI output never enters responses
        finally:
            done = status == 'completed'
            if not done and refusal is None:
                detail = multi_model_notice(o.home, expected['options']) or detail
            if recovered:
                detail += ' It started Darkbloom again with the list it kept.'
            with o.lock:
                o.state['manualResult'] = {
                    'id': request['id'],
                    'model': request['model'],
                    'models': list(models),
                    'kind': 'start',
                    'status': status,
                    'detail': detail,
                    'at': time.time(),
                    'session': result_session,
                }
                if refusal is not None:
                    o.state['manualResult']['refusal'] = refusal.payload()
                if (o.state.get('pending') or {}).get('requestId') == request['id']:
                    o.state.pop('pending', None)
                if o.state.get('mode') != 'observe':
                    bloom_events.hint('pick-done')
                o.state['mode'] = 'observe'
                if done:
                    o.state['manualSet'] = {
                        'id': request['id'],
                        'models': list(models),
                        'at': time.time(),
                    }
                    o.state['expectedModel'] = None
                    o.state['lastSwitchAt'] = time.time()
                    o.state.pop('pickFrom', None)  # loaded: nothing to go back from
                manager = getattr(o, 'manager', None)
                if manager:
                    manager.manual_finished(request['id'], request['model'], status)
                o.status = 'observing'
                o.detail = detail
                o.next_identity = 0
                o.next_discovery = 0
                o.previous = None
                o.idle_since = None
                o.save()

    def same_stopped_context(self, current, expected, account, device, request):
        o = self.o
        with o.lock:
            return bool(
                not o.stop.is_set()
                and current['status']
                == expected['status']
                == ('running' if request.get('replace') else 'stopped')
                and all(
                    current[k] == expected[k]
                    for k in ('options', 'environment', 'model', 'disabled')
                )
                and session_key(current['raw'])
                == session_key(expected['raw'])
                == session_key(o.raw)
                and device_id(current['raw']) == device == (o.live or {}).get('device')
                and (o.live or {}).get('account') == account
                and o.state.get('selectionRequest') == request
                and (o.state.get('pending') or {}).get('requestId') == request['id']
                and (o.state.get('pending') or {}).get('model') == request['model']
                and (o.state.get('pending') or {}).get('kind') == 'manual-start'
                and o.state['mode'] == 'observe'
            )

    def start_row(self, current, request):
        o = self.o
        with o.lock:
            live = copy.deepcopy(o.live) or {}
            raw = copy.deepcopy(o.raw)
            state = copy.deepcopy(o.state)
        return next(
            (
                x
                for x in self.rows(current, request['source'], live, raw, state, time.time())
                if x['id'] == request['model']
            ),
            None,
        )

    def start_progress(self, request, detail):
        o = self.o
        with o.lock:
            if (
                o.state.get('selectionRequest') != request
                or (o.state.get('pending') or {}).get('requestId') != request['id']
            ):
                raise ValueError('The selected request changed. No further command was sent.')
            o.state['manualResult'] = {
                'id': request['id'],
                'model': request['model'],
                'kind': 'start',
                'status': 'working',
                'detail': detail,
                'at': time.time(),
                'session': None,
            }
            o.detail = detail
            o.save()

    @staticmethod
    def memory_shortfall(row):
        budget = (row or {}).get('loadBudget')
        if not budget:
            return 'Fresh memory readings are unavailable. Refresh before trying again.'
        available = budget['afterUnloadGB']
        required = budget['requiredGB']
        return f'After cache cleanup: {available:.1f} GB available; {required:.1f} GB needed ({max(0, required - available):.1f} GB more needed). Close other workloads and refresh. The provider remains stopped.'

    def recover_stopped_cache(self, request, expected, account, device, verify_runtime):
        o = self.o
        # A permission listing is read-only. Its result is not authority to skip
        # the real command's denial or any fresh stopped-context/resource check.
        self.permission_status(force=True)
        current = o.provider_control.inspect()
        if not self.same_stopped_context(current, expected, account, device, request):
            raise ValueError(
                'The provider, account or selected request changed before cache cleanup. No cleanup was sent.'
            )
        row = self.start_row(current, request)
        if row and row['canStart'] and not row['cacheRecovery']['needed']:
            return
        if row and row['requiresRuntimeVerification'] and not verify_runtime:
            raise ValueError(
                'Runtime requirements changed before cleanup. Review the selected model again.'
            )
        if not row or not row['cacheRecovery']['canAttempt']:
            reason = (row or {}).get('startReason') or (
                'Cache cleanup is no longer available. No cleanup was sent.'
            )
            raise ValueError(reason)
        # Cache cleanup ownership is durable before dispatch. The shared field
        # enforces the existing running/stopped ten-minute cooldown.
        now = time.time()
        with o.lock:
            last = o.state.get('cacheRecovery') or {}
            if last.get('requestId') == request['id']:
                raise ValueError(
                    'Cache cleanup was already attempted for this request. Refresh its result.'
                )
            if (
                isinstance(last.get('at'), (int, float))
                and now - last['at'] < 600
                and cleanup_ran(last)  # not one that never ran or found nothing to clear (P-5)
            ):
                raise ValueError('Cache cleanup is cooling down. Try again after ten minutes.')
            o.state['cacheRecovery'] = {
                'requestId': request['id'],
                'kind': 'manual-stopped-start',
                'at': now,
                'status': 'running',
                'model': request['model'],
                'detail': 'Clearing file cache once before the selected start.',
            }
            o.save()
        with unsent_cleanup(o, request['id']):
            self.start_progress(
                request, 'Clearing reclaimable file cache once before starting the selected model.'
            )
            # Revalidate after persistence as well as after slow permission checking.
            current = o.provider_control.inspect()
            if not self.same_stopped_context(current, expected, account, device, request):
                raise ValueError(
                    'The provider or selected request changed before cache cleanup. No cleanup was sent.'
                )
            with o.lock:
                live = copy.deepcopy(o.live) or {}
                raw = copy.deepcopy(o.raw)
                state = copy.deepcopy(o.state)
            # Ignore only this request's just-persisted cooldown marker while
            # rechecking all current target, host and cache evidence at dispatch.
            state['cacheRecovery'] = {}
            final_row = next(
                (
                    x
                    for x in self.rows(current, request['source'], live, raw, state, time.time())
                    if x['id'] == request['model']
                ),
                None,
            )
            if (
                not final_row
                or not final_row['canStart']
                or final_row['requiresRuntimeVerification']
                and not verify_runtime
            ):
                raise ValueError(
                    (final_row or {}).get('startReason')
                    or 'Resources changed before cache cleanup. No cleanup was sent.'
                )
            if not final_row['cacheRecovery']['needed']:
                with o.lock:
                    o.state['cacheRecovery'].update(
                        status='not-needed',
                        detail='Memory became available before cleanup; no cleanup was run.',
                    )
                    o.save()
                return
            if not final_row['cacheRecovery']['canAttempt']:
                raise ValueError(
                    'Current file-cache evidence no longer supports cleanup. No cleanup was sent.'
                )
            o.guardian_purge('manual.start-purge', manual=True, why='Your start of a stopped model.')
        try:
            clear_file_cache(o.runner)
        except CacheRecoveryError as error:
            failure = failure_fields(error, lambda: self.permission_status(force=True))
            with o.lock:
                o.state['cacheRecovery'].update(failure)
                o.save()
            with self.permission_lock:
                self.permission = None
            detail = (
                'Cache cleanup needs authorization on this Mac. Enable cache cleanup in Model & service details on Control → Now, then review the selected model again.'
                if failure['code'] == 'cache-permission'
                else failure['detail']
            )
            raise ValueError(detail + ' The provider remains stopped.') from None
        cleared_at = time.time()
        with o.lock:
            o.state['cacheRecovery'].update(
                status='cleared',
                clearedAt=cleared_at,
                detail='Cache cleanup completed. Waiting for newly measured memory.',
            )
            o.save()
        self.start_progress(
            request,
            'Cache cleanup completed. Waiting for fresh memory readings before starting the selected model.',
        )
        for _ in range(10):
            if o.stop.wait(2):
                raise ValueError(
                    'BloomGauge closed while waiting for memory. The selected start will not be replayed.'
                )
            current = o.provider_control.inspect()
            if not self.same_stopped_context(current, expected, account, device, request):
                raise ValueError(
                    'The provider, account or selected request changed during cache cleanup. No start was sent.'
                )
            with o.lock:
                h = copy.deepcopy((o.live or {}).get('hardware') or {})
            from optimizer import finite

            if not finite(h.get('at')) or h['at'] <= cleared_at:
                continue
            row = self.start_row(current, request)
            if not row or not row['canStart']:
                raise ValueError(
                    self.memory_shortfall(row)
                    if row and row['cacheRecovery']['needed']
                    else (row or {}).get('startReason')
                    or 'The selected model is no longer available.'
                )
            if row['cacheRecovery']['needed']:
                raise ValueError(self.memory_shortfall(row))
            return
        raise ValueError(
            'Cache cleanup completed, but fresh hardware memory readings did not arrive. Refresh before trying again. The provider remains stopped.'
        )

    def run_start(self, request, data, expected, account, device):
        from optimizer import ExternalChange, DemandDeferred

        o = self.o
        status = 'failed'
        detail = 'The selected start could not be verified. Refresh its status before trying again.'
        result_session = None
        refusal = None  # Darkbloom Autopilot or 0.9.15 refused it: nothing was sent
        # A running 3+ model selection is replaced the same way (serving_list): its rows say
        # canSwitch/switchReason, a stopped provider's canStart/startReason.
        can, why = ('canSwitch', 'switchReason') if request.get('replace') else ('canStart', 'startReason')
        try:
            with o.command_lock:
                current = o.provider_control.inspect()
                if not self.same_stopped_context(current, expected, account, device, request):
                    raise ValueError(
                        'The provider, account or request changed before start. No command was sent.'
                    )
                refused = self.autopilot_refusal(current)  # enrolled since the pick, or 0.9.15
                if refused is not None:
                    raise refused
                o.verify_local_target(request['model'], current['options'])
                # Slow catalog/file verification must not authorize a later
                # changed process, source, request, power or memory state.
                current = o.provider_control.inspect()
                if not self.same_stopped_context(current, expected, account, device, request):
                    raise ValueError(
                        'The provider, account or request changed during preflight. No command was sent.'
                    )
                with o.lock:
                    live = copy.deepcopy(o.live) or {}
                    raw = copy.deepcopy(o.raw)
                    state = copy.deepcopy(o.state)
                row = next(
                    (
                        x
                        for x in self.rows(
                            current, request['source'], live, raw, state, time.time()
                        )
                        if x['id'] == request['model']
                    ),
                    None,
                )
                if not row or not row[can]:
                    raise ValueError(
                        (row or {}).get(why)
                        or 'The selected model is no longer available. No command was sent.'
                    )
                if row['requiresRuntimeVerification'] and not data['verifyRuntime']:
                    raise ValueError(
                        'The selected runtime requirements changed. Review the selection again.'
                    )
                if row['cacheRecovery']['needed']:
                    self.recover_stopped_cache(
                        request, expected, account, device, data['verifyRuntime']
                    )
                options = list(current['options'])
                if request['setupEndpoint']:
                    options.append('--local-endpoint')
                # Recheck after resource inspection (which may call pmset).
                final = o.provider_control.inspect()
                if not self.same_stopped_context(final, expected, account, device, request):
                    raise ValueError('The provider changed before dispatch. No command was sent.')
                with o.lock:
                    live = copy.deepcopy(o.live) or {}
                    raw = copy.deepcopy(o.raw)
                    state = copy.deepcopy(o.state)
                final_row = next(
                    (
                        x
                        for x in self.rows(final, request['source'], live, raw, state, time.time())
                        if x['id'] == request['model']
                    ),
                    None,
                )
                if (
                    not final_row
                    or not final_row[can]
                    or final_row['cacheRecovery']['needed']
                    or final_row['requiresRuntimeVerification']
                    and not data['verifyRuntime']
                ):
                    raise ValueError(
                        (final_row or {}).get(why)
                        or 'The selected model or resources changed before dispatch.'
                    )
                self.start_progress(
                    request, 'Memory checked. Starting the selected model and verifying readiness.'
                )
                with o.lock:
                    o.warmup = {}
                    o.next_identity = 0
                    o.previous = None
                    o.idle_since = None
                # The user's own start: recorded for the timeline, never refused; it lifts a
                # paused restart budget (guardian_budget).
                o.guardian_check(
                    'manual.start',
                    'manual',
                    'Your model pick.',
                    target=request['model'],
                    raw=current['raw'],
                    record=True,
                    action='restart' if request.get('replace') else 'start',
                )
                o.command(request['model'], options, current['environment'])
                began = time.time()
                if not o.verify_started(
                    request['model'],
                    expected['raw'].get('started_at'),
                    360,
                    o.started_launch(options, current['environment']),
                ):
                    note_readiness_timeout(o, began)
                    raise ValueError(
                        'The selected model started but readiness could not be verified. Automatic switching remains paused; no other model was started.'
                    )
                status = 'completed'
                result_session = getattr(o, 'verification_session', None) or o.warmup.get('session')
                detail = 'The selected model is loaded. Automatic switching remains paused.'
        except autopilot.REFUSED as error:
            status, detail, refusal = 'cancelled', str(error), error
        except DemandDeferred:
            detail = 'The selected model’s downloaded files or current catalog could not be verified. Refresh the model list and retry.'
        except (ValueError, ExternalChange) as error:
            detail = str(error)
        except Exception:
            pass  # CLI output, paths and credentials never enter responses.
        finally:
            done = status == 'completed'
            if request['setupEndpoint'] and refusal is None:
                detail = o.setup_result(request['model'], done, None if done else detail, detail)
            if not done and refusal is None:
                # Darkbloom may restore provider.toml's list after a failed start.
                detail = multi_model_notice(o.home, expected['options']) or detail
            with o.lock:
                o.state['manualResult'] = {
                    'id': request['id'],
                    'model': request['model'],
                    'kind': 'start',
                    'status': status,
                    'detail': detail,
                    'at': time.time(),
                    'session': result_session,
                }
                if refusal is not None:
                    o.state['manualResult']['refusal'] = refusal.payload()
                if (o.state.get('pending') or {}).get('requestId') == request['id']:
                    o.state.pop('pending', None)
                if o.state.get('mode') != 'observe':
                    bloom_events.hint('pick-done')
                o.state['mode'] = 'observe'
                if status == 'completed':
                    o.state['expectedModel'] = request['model']
                    o.state['lastSwitchAt'] = time.time()
                manager = getattr(o, 'manager', None)
                if manager:
                    manager.manual_finished(request['id'], request['model'], status)
                o.status = 'optimizing' if o.state['mode'] == 'demand' else 'observing'
                o.detail = detail
                o.next_identity = 0
                o.next_discovery = 0
                o.previous = None
                o.idle_since = None
                o.save()
