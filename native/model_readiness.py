"""One conservative readiness decision for model performance measurements."""

import hashlib, json, math, re
from optimizer_store import device_id
from model_combinations import members, selection_key
from provider_reporting import admission_closed, observed_models, preloading, state_fresh


STARTING = 'Statistics paused · Darkbloom is starting and loading its models.'
UNAUTHORIZED = (
    'Statistics paused · the Darkbloom network hasn’t cleared this Mac to serve yet '
    '(it checks each new session). Counting starts when it does.'
)


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


# Darkbloom's refusal: `Insufficient memory (19.6 GB free, need 27.8 GB) ...` (guardian_fit reads
# the same message; repeated here so readings never depend on an optional Guardian file).
_NUMBER = r'([0-9]+(?:\.[0-9]+)?)'
_INSUFFICIENT = re.compile(
    r'insufficient memory \(\s*%s\s*gb free,\s*need\s*%s\s*gb' % (_NUMBER, _NUMBER), re.I
)


def load_errors(raw):
    """This session's failed loads, by model: Darkbloom's `last_model_load_error`, else a
    slot's `load_error`. {'memory', 'needGB', 'freeGB'} from an "Insufficient memory" message."""
    started = raw.get('started_at') if finite(raw.get('started_at')) else 0
    found = {}
    e = raw.get('last_model_load_error')
    if (
        isinstance(e, dict)
        and isinstance(e.get('model'), str)
        and finite(e.get('at'))
        and e['at'] >= started
    ):
        found[e['model']] = str(e.get('message') or '')
    for slot in raw.get('slots') if isinstance(raw.get('slots'), list) else []:
        if (
            isinstance(slot, dict)
            and isinstance(slot.get('model'), str)
            and isinstance(slot.get('load_error'), str)
            and slot['load_error']
        ):
            found.setdefault(slot['model'], slot['load_error'])
    result = {}
    for model, message in found.items():
        numbers = _INSUFFICIENT.search(message)
        result[model] = {
            'memory': bool(numbers) or 'memory' in message.lower(),
            'freeGB': float(numbers.group(1)) if numbers else None,
            'needGB': float(numbers.group(2)) if numbers else None,
        }
    return result


def model_lines(raw, selected):
    """One line per selected model for the Pulse meter: loaded, or not loaded and why."""
    warm = raw.get('warm_models') if isinstance(raw.get('warm_models'), list) else []
    pending = raw.get('startup_preload_pending_models')
    pending = pending if isinstance(pending, list) else []
    errors = load_errors(raw)
    lines = []
    for model in selected:
        if model in warm:
            lines.append({'model': model, 'loaded': True, 'reason': None})
            continue
        error = errors.get(model)
        line = {'model': model, 'loaded': False, 'reason': 'not-loaded'}
        if error:
            line.update(
                reason='memory' if error['memory'] else 'error',
                needGB=error['needGB'],
                freeGB=error['freeGB'],
            )
        elif model in pending or raw.get('load_transition_active') is True:
            line['reason'] = 'loading'
        lines.append(line)
    return lines


def model_readings(tracking):
    """The page's part of a readiness result: per-model lines, the Re-check flag, the status."""
    tracking = tracking if isinstance(tracking, dict) else {}
    return {
        'status': tracking.get('status'),
        'counting': tracking.get('counting') is True,
        'serving': tracking.get('serving') is True,
        'verify': tracking.get('verify'),
        'perModel': tracking.get('perModel') or [],
    }


def session_key(raw):
    selected = members(selection_key(raw.get('advertised_models')))
    return hashlib.sha256(
        json.dumps(
            [device_id(raw), raw.get('pid'), raw.get('started_at'), selected], sort_keys=True
        ).encode()
    ).hexdigest()


def readiness(raw, proof, now, identity_verified=False, pending=False, authorized=None):
    """`authorized`: whether the network lets this session serve (serving_trust); False
    pauses counting, since warm time earns nothing before that. None skips the check."""
    selected = members(selection_key(raw.get('advertised_models')))
    result = {
        'counting': False,
        'status': 'paused',
        'models': selected,
        'detail': 'Waiting for verified model readiness.',
        # Per selected model: loaded, or not and why (Pulse meter lines; 59).
        'perModel': model_lines(raw, selected),
    }
    written = raw.get('written_at')
    offered = observed_models(raw.get('advertised_models'))
    warm = raw.get('warm_models') if isinstance(raw.get('warm_models'), list) else []
    if not selected and len(offered) > 2:
        # Darkbloom manages 3+ models; their work is reported together (provider_reporting).
        result['detail'] = (
            'Per-model statistics need one model or a pair. Darkbloom manages the '
            f'{len(offered)} models this Mac offers; pick one model in Model controls '
            'to record them.'
        )
    elif not selected or not finite(written) or not -5 < now - written < 15:
        # Counting keeps the 15 s window; 0.9.10's startup preload writes every 30 s.
        result['detail'] = (
            STARTING
            if selected and preloading(raw) and state_fresh(raw, now)
            else 'Statistics paused · waiting for fresh model readings.'
        )
    elif (
        not identity_verified
        or not device_id(raw)
        or type(raw.get('pid')) is not int
        or raw['pid'] <= 0
        or not finite(raw.get('started_at'))
    ):
        result['detail'] = 'Statistics paused · verifying this Mac and provider session.'
    elif pending or proof.get('status') == 'warming':
        result['detail'] = 'Statistics paused · model switching, loading or pre-warming.'
    elif raw.get('trust', {}).get('status') != 'online':
        result['detail'] = 'Statistics paused · provider is not ready to serve.'
    elif admission_closed(raw):
        # A drain that finished or timed out, or a failed switch: no work is admitted.
        result['detail'] = 'Statistics paused · Darkbloom is not admitting work.'
    elif authorized is False:
        result['detail'] = UNAUTHORIZED
    elif (
        proof.get('session') != session_key(raw)
        or members(proof.get('model')) != selected
        or proof.get('status') != 'ready'
        or not finite(proof.get('verifiedAt'))
    ):
        result['detail'] = 'Statistics paused · successful pre-warm has not been verified.'
        # The warm-up check has not passed for this session: the page offers Re-check.
        result['verify'] = 'unchecked'
    elif not isinstance(raw.get('warm_models'), list) or not all(
        m in raw['warm_models'] for m in selected
    ):
        # Darkbloom 0.9.10 unloads idle models and loads them again when work arrives.
        cold = ', '.join(m for m in selected if m not in warm)
        loaded = [m for m in selected if m in warm]
        if len(selected) > 1 and loaded and written >= proof['verifiedAt']:
            # 59: one model of a pair that can't load doesn't blank the Mac's readings. Traffic,
            # the session's warm time and the pace go on for the loaded model ('serving');
            # `counting` stays a both-loaded pair's, so pair statistics and controls don't move.
            result.update(
                status='partial',
                serving=True,
                verifiedAt=proof['verifiedAt'],
                detail=f"Counting {', '.join(loaded)} only · {cold} isn't loaded.",
            )
            return result
        result['detail'] = (
            f"Statistics paused · {cold} isn't loaded right now. Counting resumes when "
            'Darkbloom loads it again.'
            if len(selected) == 1
            else 'Statistics paused · a pair counts only while both models are loaded. '
            f'Not loaded now: {cold}.'
        )
    elif written < proof['verifiedAt']:
        result['detail'] = 'Statistics paused · waiting for the first sample after pre-warm.'
    else:
        result.update(
            counting=True,
            status='counting',
            verifiedAt=proof['verifiedAt'],
            detail='Counting warm model time, including idle time.'
            if len(selected) == 1
            else 'Counting time while both models are loaded and warm, including idle time.',
        )
    return result


# readiness_link's names, in the order readiness() tests them.
LINKS = (
    'choose',
    'stale',
    'identity',
    'busy',
    'trust',
    'closed',
    'clearing',
    'unverified',
    'not-loaded',
    'partial',
    'no-sample',
    'counting',
)


def readiness_link(raw, proof, now, identity_verified=False, pending=False, authorized=None):
    """Which link of readiness()'s chain fails first, by name ('counting' when none does). The
    switch readout (switch_readout.py) shows each light from its own reading and uses this for the
    card's kind, so it never keeps a second copy of the chain's order. Same arguments as
    readiness(), which it mirrors link for link (test_switch_readout checks they agree):

    choose      no pick, and 3+ models are offered
    stale       no pick yet, or readings missing or older than 15 s (Darkbloom starting)
    identity    this Mac and provider session are not verified
    busy        a switch, load or warm-up is in progress
    trust       the network does not report the provider online
    closed      Darkbloom admits no work
    clearing    the network has not cleared this session yet
    unverified  no warm-up check passed for this session and model
    not-loaded  a selected model is not in warm_models
    partial     a pair with one model loaded
    no-sample   no reading since the warm-up check
    counting    none of the above
    """
    selected = members(selection_key(raw.get('advertised_models')))
    written = raw.get('written_at')
    trust = raw.get('trust') if isinstance(raw.get('trust'), dict) else {}
    if not selected and len(observed_models(raw.get('advertised_models'))) > 2:
        return 'choose'
    if not selected or not finite(written) or not -5 < now - written < 15:
        return 'stale'
    if (
        not identity_verified
        or not device_id(raw)
        or type(raw.get('pid')) is not int
        or raw['pid'] <= 0
        or not finite(raw.get('started_at'))
    ):
        return 'identity'
    if pending or proof.get('status') == 'warming':
        return 'busy'
    if trust.get('status') != 'online':
        return 'trust'
    if admission_closed(raw):
        return 'closed'
    if authorized is False:
        return 'clearing'
    if (
        proof.get('session') != session_key(raw)
        or members(proof.get('model')) != selected
        or proof.get('status') != 'ready'
        or not finite(proof.get('verifiedAt'))
    ):
        return 'unverified'
    warm = raw.get('warm_models')
    if not isinstance(warm, list) or not all(m in warm for m in selected):
        loaded = [m for m in selected if isinstance(warm, list) and m in warm]
        return (
            'partial'
            if len(selected) > 1 and loaded and written >= proof['verifiedAt']
            else 'not-loaded'
        )
    if written < proof['verifiedAt']:
        return 'no-sample'
    return 'counting'
