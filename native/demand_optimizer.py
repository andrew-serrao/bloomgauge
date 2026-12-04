"""What BloomGauge knows about each model, from this Mac's paid work (never traffic x price),
the saved Manager policy and the automatic-switch run ledger.

Display only: view() explains each model for Decision details, "What BloomGauge knows about each
model" and Model comparisons. It changes no provider and picks nothing: the Manager (manager.py)
decides every move, and the Optimizer owns every command and rechecks its safety gates. The
demand-following strategy that used to decide here (trials, learning, spikes, the gpt-oss
fallback) was removed in beta 58.
"""

import json
import math
import threading
from datetime import datetime

from demand_alerts import DemandAlerts
from local_activity import LocalActivity
from demand_baselines import network_minutes, conditional, read_view
from demand_curves import rebase_evidence
from demand_targets import fresh_paid
from model_combinations import members
from excursions import FIRST_JOB_P50_SECONDS, FIRST_JOB_TAIL_SECONDS
import first_request
import fit_proof
import network_supply_demand

# "Warm and ready" -> first job on the new model, measured (own-evidence.md §1.6; excursions.py):
# the median plus the expected tail, ~683 s, pooled over every demand level. The switch cost used
# to be the restart alone. R6 (Oct 2) replaced it with the wait in the target's demand band now
# (first_request.wait_seconds: this Mac's own mean with >= 20 switches there, else 5.5 min busy /
# 8 min quiet); this stays the named pooled value.
FIRST_JOB_SECONDS = FIRST_JOB_P50_SECONDS + FIRST_JOB_TAIL_SECONDS
# Without a band (a caller that passes no waits): the quiet default, the longer of the two.
FIRST_JOB_DEFAULT_SECONDS = first_request.DEFAULT_WAIT_SECONDS['quiet']

LOOKBACK = 30 * 86400
# 3 added managerStrategy and managerExcursions (1 = evidence-armed excursions on, 0 = off;
# excursions.py). 4 (beta 57; Andrew, Oct 8: Darkbloom's Autopilot earnings floor): model switching
# on network evidence is turned off once on every Mac, new or updated (Optimizer.__init__); it
# stays as the person sets it after that. 5 (beta 58): the demand-following strategy is gone, so a
# saved managerStrategy 0 loads as the Manager (1, the only value) and its keys (RETIRED) are
# dropped.
POLICY_REVISION = 5
FAILURE_RETRY_SECONDS = 15 * 60
RECOVERY_RESERVED_SECONDS = 120
# Manager moves the daily switch limit counts: an excursion start and a move to the recommended
# model (recommend.KIND). A return home never counts.
VOLUNTARY_KINDS = ('excursion', 'recommend')
POLICY = {
    'minRunMinutes': 30,
    'confirmationMinutes': 5,
    'maxSwitchesPerDay': 12,
    'maxDowntimeMinutes': 30,
    'memoryHeadroomGB': 1,
    # Always 1, the Manager. Kept one release for older phones and My Macs, which read it.
    'managerStrategy': 1,
    'managerExcursions': 1,
}
# Keys only the demand-following strategy read (removed in beta 58). A saved policy or an older
# page's request that has them still loads: they are dropped, never repaired or refused.
RETIRED = frozenset(
    {
        'improvementPercent',
        'planningMinutes',
        'minimumNetUsd',
        'idleEscapeMinutes',
        'trialMinutes',
        'trialCooldownMinutes',
        'fallbackEnabled',
        'targetUsdPerHour',
        'baselineLearningEnabled',
        'protectUsdPerHour',
        'learningMinutesPerDay',
    }
)
# Timing and threshold controls accept any value on a step within a range. Memory headroom never
# drops below 1 GB. Switches stay fixed choices.
RANGES = {
    'minRunMinutes': (15, 480, 15),
    'confirmationMinutes': (1, 60, 1),
    'maxSwitchesPerDay': (1, 48, 1),
    'maxDowntimeMinutes': (5, 120, 5),
    'memoryHeadroomGB': (1, 8, 0.5),
}
CHOICES = {
    'managerStrategy': (1,),
    'managerExcursions': (0, 1),
}
# Display only: the horizon and margins a switch's estimated gain is shown against (Decision
# details, Model comparisons). The Manager never reads them.
PLANNING_MINUTES = 60
IMPROVEMENT_PERCENT = 20
MINIMUM_NET_USD = 0.02


def allowed(key, value):
    if key in CHOICES:
        return value in CHOICES[key]
    low, high, step = RANGES[key]
    return (
        low - 1e-9 <= value <= high + 1e-9
        and abs((value - low) / step - round((value - low) / step)) < 1e-6
    )


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def policy(value=None):
    if value is None:
        return dict(POLICY)
    if not isinstance(value, dict):
        raise ValueError('Choose supported demand-switching controls.')
    value = {k: v for k, v in value.items() if k not in RETIRED}
    if set(value) - set(POLICY):
        raise ValueError('Choose supported demand-switching controls.')
    result = {**POLICY, **value}
    if any(not number(v) or not allowed(k, v) for k, v in result.items()):
        raise ValueError('A demand-switching control is outside its supported range.')
    if result['confirmationMinutes'] > result['minRunMinutes']:
        raise ValueError('Confirmation must fit within the minimum run time.')
    return result


def legacy_strategy(value, revision=0):
    """True for a policy saved before revision 5 under the removed demand-following strategy
    (managerStrategy 0): it loads as the Manager, with one notice (Optimizer.__init__)."""
    return bool(
        isinstance(value, dict)
        and not (number(revision) and revision >= 5)
        and value.get('managerStrategy') == 0
    )


def upgraded_policy(value=None, revision=0):
    """A saved policy: the removed strategy (legacy_strategy) loads as the Manager."""
    if legacy_strategy(value, revision):
        value = {**value, 'managerStrategy': 1}
    return policy(value)


def nearest(key, value):
    """The allowed value of `key` closest to a saved one; None when it isn't a number."""
    if not number(value):
        return None
    if key in CHOICES:
        return min(CHOICES[key], key=lambda choice: (abs(choice - value), choice))
    low, high, step = RANGES[key]
    # Every range spans a whole number of steps, so this stays within it.
    result = low + round((min(max(value, low), high) - low) / step) * step
    return result if type(low) is int and type(step) is int else round(result, 6)


def repaired_policy(value=None, revision=0):
    """upgraded_policy, or a repair of a saved policy that no longer validates (an update
    changed a range, or another build saved a key this one doesn't know): valid choices are
    kept, unknown keys dropped, numbers moved to the nearest allowed value and missing ones
    defaulted. Returns (policy, repaired keys); ValueError only when there is nothing to read.
    Retired keys (RETIRED) and the removed strategy's managerStrategy 0 never count as repairs."""
    try:
        return upgraded_policy(value, revision), []
    except (TypeError, ValueError):
        if not isinstance(value, dict):
            raise ValueError('The saved demand-switching controls are unreadable.') from None
    if legacy_strategy(value, revision):
        value = {**value, 'managerStrategy': 1}
    result, repaired = {}, {key for key in value if key not in POLICY and key not in RETIRED}
    for key, default in POLICY.items():
        fixed = nearest(key, value[key]) if key in value else default
        result[key] = default if fixed is None else fixed
        if key in value and (result[key] != value[key] or not number(value[key])):
            repaired.add(key)
    if result['confirmationMinutes'] > result['minRunMinutes']:
        result['confirmationMinutes'] = result['minRunMinutes']
        repaired.add('confirmationMinutes')
    return policy(result), sorted(repaired)


def quantile(values, fraction):
    values = sorted(values)
    if not values:
        return None
    index = (len(values) - 1) * fraction
    low = int(index)
    return values[low] + (values[min(low + 1, len(values) - 1)] - values[low]) * (index - low)


def rate_summary(blocks):
    seconds = sum(b['seconds'] for b in blocks)
    if not seconds:
        return None
    rate = sum(b['usd'] for b in blocks) * 3600 / seconds
    # Between-block variability deliberately does not vanish after hundreds of
    # correlated minutes. These are conservative planning bounds, not a CI.
    rates = [b['usd'] * 3600 / b['seconds'] for b in blocks]
    low = min(rate * 0.85, quantile(rates, 0.25))
    high = max(rate * 1.15, quantile(rates, 0.75))
    return {
        'rate': rate,
        'lower': max(0, low),
        'upper': max(0, high),
        'hours': seconds / 3600,
        'blocks': len(blocks),
        'days': len({datetime.fromtimestamp(b['at']).date() for b in blocks}),
    }


def blocks_for(minutes, network=None, step=3600, minimum_seconds=1800):
    groups = {}
    for m in minutes:
        if not all(number(m.get(k)) for k in ('at', 'usd', 'seconds')) or m['seconds'] <= 0:
            continue
        key = int(m['at'] // step) * step
        b = groups.setdefault(
            key,
            {
                'at': key,
                'lastAt': 0,
                'seconds': 0,
                'usd': 0,
                'networkSeconds': 0,
                'pressureSum': 0,
                'loadSum': 0,
            },
        )
        b['seconds'] += m['seconds']
        b['usd'] += m['usd']
        b['lastAt'] = max(b['lastAt'], m['at'] + m['seconds'])
        n = (network or {}).get(int(m['at'] // 60) * 60)
        if n and number(n.get('pressure')) and number(n.get('load')) and n['warm'] >= 1:
            b['networkSeconds'] += m['seconds']
            b['pressureSum'] += n['pressure'] * m['seconds']
            b['loadSum'] += n['load'] * m['seconds']
    result = []
    for b in groups.values():
        if b['seconds'] < minimum_seconds or b['seconds'] > step + 0.000001:
            continue
        b['pressure'] = b['pressureSum'] / b['networkSeconds'] if b['networkSeconds'] else None
        b['load'] = b['loadSum'] / b['networkSeconds'] if b['networkSeconds'] else None
        result.append(b)
    return sorted(result, key=lambda b: b['at'])


def enough_context(blocks):
    s = rate_summary(blocks)
    return bool(s and s['hours'] >= 2 and s['blocks'] >= 4 and s['days'] >= 2)


def estimate(evidence, network, signal, now, current_since=None, condition=None):
    minutes = [
        m
        for m in evidence.get('minutes', [])
        if now - LOOKBACK <= m['at'] and m['at'] + 60 <= now - 120
    ]
    all_blocks = blocks_for(minutes, network)
    if not all_blocks:
        all_blocks = blocks_for(minutes, step=300, minimum_seconds=240)
        if not all_blocks:
            return None
    clock = datetime.fromtimestamp(now)
    chosen = all_blocks
    scope = 'all_observed_hours'
    # Exact day first when it has independent dates; otherwise day type, then
    # all recorded hours. A sparse slot cannot replace the broader evidence.
    for exact in (True, False):
        matching = []
        for b in all_blocks:
            d = datetime.fromtimestamp(b['at'])
            day_match = (
                d.weekday() == clock.weekday()
                if exact
                else (d.weekday() >= 5) == (clock.weekday() >= 5)
            )
            if day_match and min(abs(d.hour - clock.hour), 24 - abs(d.hour - clock.hour)) <= 2:
                matching.append(b)
        if enough_context(matching):
            chosen = matching
            scope = 'weekday_time' if exact else 'daytype_time'
            break
    calibrated = False
    pressure = signal.get('pressure')
    load = signal.get('load')
    if number(pressure) and pressure > 0 and number(load) and load > 0:
        matching = [
            b
            for b in chosen
            if b['networkSeconds'] >= 0.8 * b['seconds']
            and number(b['pressure'])
            and 0.5 * pressure <= b['pressure'] <= 2 * pressure
            and number(b['load'])
            and 0.5 * load <= b['load'] <= 2 * load
        ]
        if enough_context(matching):
            chosen = matching
            calibrated = True
    result = rate_summary(chosen)
    result.update(
        scope=scope,
        demandMatched=calibrated,
        evidenceHours=evidence.get('hours', 0),
        evidenceJobs=evidence.get('jobs', 0),
        recent=False,
        asOf=max(b['lastAt'] for b in chosen),
    )
    # Hours from one run and a handful of jobs are observations, not a stable
    # forecast. Never promote a broad old rate when today's pressure differs.
    established = (
        evidence.get('hours', 0) >= 24
        and evidence.get('days', 0) >= 3
        and evidence.get('jobs', 0) >= 200
        and len(all_blocks) >= 12
    )
    usable = bool(
        established
        and calibrated
        and result['hours'] >= 4
        and result['days'] >= 3
        and now - result['asOf'] <= 7 * 86400
    )
    result.update(
        established=established,
        confidence='matched' if usable else 'limited',
        forecastUsable=usable,
        historyReason='Repeated paid observations at similar demand and time.'
        if usable
        else 'Limited or unmatched history; observed earnings are not an estimate and do not exclude a demand trial.',
    )
    if condition is not None:
        # Production decisions use the same timestamp-paired observations shown
        # in Demand & earnings, including active concurrency and warm capacity.
        # Sufficient comparable paid periods stand on their own. Requiring 24
        # unrelated warm hours rewards time spent serving in the wrong demand.
        usable = bool(
            condition.get(
                'forecastUsable', condition['usable'] and condition.get('paidJobs', 0) >= 200
            )
        )
        if condition['usdPerHour'] is not None:
            result.update(
                rate=condition['usdPerHour'],
                lower=condition['lower'] if condition['lower'] is not None else 0,
                upper=condition['upper']
                if condition['upper'] is not None
                else max(result['upper'], condition['usdPerHour'] * 1.15),
                hours=condition['hours'],
                days=condition['days'],
                blocks=condition['blocks'],
                scope=condition['scope'],
                asOf=condition['asOf'],
            )
        result.update(
            demandMatched=bool(condition['hours']),
            forecastUsable=usable,
            confidence='matched' if usable else 'limited',
            historyReason=condition['reason'],
        )
    # The current model may be earning far more (or less) than its usual rate.
    # Only settled, fully warm/covered minutes from THIS provider session count.
    if number(current_since):
        recent = [m for m in minutes if m['at'] >= max(current_since, now - 1920)]
        recent_blocks = blocks_for(recent, step=300, minimum_seconds=240)
        sample = rate_summary(recent_blocks)
        if (
            sample
            and sample['hours'] >= 24 / 60
            and len(recent_blocks) >= 5
            and recent
            and now - (recent[-1]['at'] + 60) <= 240
        ):
            result = {
                **result,
                **sample,
                'scope': 'current_session_30m',
                'recent': True,
                'demandMatched': False,
                'asOf': max(m['at'] + 60 for m in recent),
            }
        fast_end = int((now - 120) // 60) * 60
        fast = [
            m
            for m in minutes
            if m['at'] >= max(current_since, fast_end - 300) and m['at'] + 60 <= fast_end
        ]
        fast_seconds = sum(m['seconds'] for m in fast)
        if fast_seconds >= 240 and now - max(m['at'] + 60 for m in fast) <= 240:
            fast_rate = sum(m['usd'] for m in fast) * 3600 / fast_seconds
            result['upper'] = max(result['upper'], fast_rate * 1.15)
            result['recentGuardRate'] = max(0, fast_rate)
            result['recentGuardAt'] = max(m['at'] + 60 for m in fast)
    return result


def sustained_demand(samples, now, pressure_floor=0.5, min_load=1, observed_floor=0.25):
    """Two independent 5m windows; a one-sample spike cannot win a trial."""
    cutoff = int(now // 30) * 30
    buckets = {}
    for sample in samples:
        if not all(
            number(sample.get(k)) and 0 <= sample[k] <= 1e12
            for k in ('at', 'active', 'queued', 'warm')
        ):
            continue
        if not cutoff - 600 <= sample['at'] < cutoff:
            continue
        key = int(sample['at'] // 30)
        if key not in buckets or buckets[key]['at'] < sample['at']:
            buckets[key] = sample
    windows = []
    for start in (cutoff - 600, cutoff - 300):
        rows = [s for s in buckets.values() if start <= s['at'] < start + 300]
        pressures = [(s['active'] + s['queued']) / s['warm'] for s in rows if s['warm'] >= 1]
        good = bool(len(rows) >= 8 and len(pressures) == len(rows))
        pressure = sum(pressures) / len(pressures) if pressures else None
        load = sum(s['active'] + s['queued'] for s in rows) / len(rows) if rows else None
        good = bool(
            good
            and pressure >= pressure_floor
            and load >= min_load
            and sum(p >= observed_floor for p in pressures) >= 0.8 * len(rows)
        )
        windows.append(
            {'pressure': pressure, 'load': load, 'coverage': len(rows) / 10, 'qualified': good}
        )
    source = max((s['at'] for s in buckets.values()), default=None)
    return {
        'qualified': all(w['qualified'] for w in windows)
        and source is not None
        and 0 <= now - source < 90,
        'seconds': 600,
        'samples': len(buckets),
        'sourceAt': source,
        'pressure': min(w['pressure'] for w in windows)
        if all(w['pressure'] is not None for w in windows)
        else None,
        'windows': windows,
    }


def switch_timing(events, target, now):
    successful = sorted(
        (
            e
            for e in events
            if now - LOOKBACK <= e.get('at', 0) <= now
            and e.get('kind') == 'switched'
            and number(e.get('downtime'))
            and e['downtime'] > 0
        ),
        key=lambda e: e['at'],
        reverse=True,
    )
    same = [e['downtime'] for e in successful if e.get('model') == target][:5]
    if same:
        # Recent actual verification times, without a multi-minute minimum or
        # another uncertainty multiplier on top of the earnings bounds.
        return {
            'seconds': quantile(same, 0.75) if len(same) >= 3 else same[0],
            'scope': 'measured' if len(same) >= 3 else 'limited_history',
            'samples': len(same),
        }
    local = [
        e['downtime'] for e in successful if len(members(e.get('model'))) == len(members(target))
    ][:10]
    if len(local) >= 3:
        return {'seconds': quantile(local, 0.75), 'scope': 'mac_history', 'samples': len(local)}
    return {'seconds': 120, 'scope': 'unmeasured', 'samples': 0}


def switch_seconds(events, target, now):
    timing = switch_timing(events, target, now)
    return timing['seconds'], timing['scope']


def last_failure(events, target, now):
    relevant = [
        e
        for e in events
        if e.get('model') == target
        and now - FAILURE_RETRY_SECONDS < e.get('at', 0) <= now
        and e.get('kind') in ('switched', 'failed', 'recovered')
        and e.get('downtime', 0) > 0
    ]
    latest = max(relevant, key=lambda e: e['at'], default={})
    return latest.get('at') if latest.get('kind') in ('failed', 'recovered') else None


def earnings_value(baseline, predicted, outbound, first_job=None):
    """What switching would gain over PLANNING_MINUTES, conservatively: the current model's
    upper bound against the other's lower bound. The new model pays nothing over the restart
    (`outbound`, this Mac's command -> ready, ~73 s) and then the expected wait for its first job
    (`first_job` seconds, first_request.wait_seconds in its demand band; else
    FIRST_JOB_DEFAULT_SECONDS). Opportunity costs, not fees."""
    old = max(0, baseline['upper'])
    new = max(0, predicted['lower'])
    delta = new - old
    wait = first_job if number(first_job) and first_job >= 0 else FIRST_JOB_DEFAULT_SECONDS
    cost = new * (outbound + wait) / 3600
    net = delta * PLANNING_MINUTES / 60 - cost
    return {
        'cost': cost,
        'net': net,
        'improvement': (new / old - 1) * 100 if old > 0 else None,
        'payback': cost / delta * 60 if delta > 0 else None,
        'qualified': delta >= 0.005
        and new >= old * (1 + IMPROVEMENT_PERCENT / 100)
        and net >= MINIMUM_NET_USD,
    }


def reclaimable(budget):
    """File cache the purge before a switch may free (0 without purge permission)."""
    value = budget.get('reclaimableGB')
    return value if number(value) and value > 0 else 0


SIGNAL_KEYS = (
    'status',
    'load',
    'pressure',
    'loadRatio',
    'pressureRatio',
    'observedAt',
    'coverage',
    'baselineScope',
    'baselineHours',
    'baselineLoad',
    'baselinePressure',
)


def held(row, current, signal, failure, rules, now):
    """Why nothing on this Mac's side lets it serve `row` now, or None. Facts only: the Manager
    (manager.admission) applies its own rules to a move."""
    budget = row.get('loadBudget')
    if row['id'] == current:
        return 'Currently serving.'
    if not row.get('selected'):
        return 'Not selected for automatic switching.'
    if not row.get('available'):
        return row.get('reason') or 'Model is not locally available and supported.'
    if (
        signal.get('status') not in ('spike', 'normal')
        or not number(signal.get('observedAt'))
        or not 0 <= now - signal['observedAt'] < 90
        or signal.get('coverage', 0) < 0.8
    ):
        return 'Waiting for fresh, sustained network observations.'
    if (
        not number(signal.get('load'))
        or signal['load'] < 1
        or not number(signal.get('pressure'))
        or signal['pressure'] <= 0
    ):
        return 'No measured demand with warm provider capacity.'
    if failure:
        return 'BloomGauge is waiting 15 minutes after this model failed to load or switch. This is a local retry guard.'
    if not budget or not all(number(budget.get(k)) for k in ('afterUnloadGB', 'requiredGB')):
        return 'Memory admission is not known.'
    shortfall = (
        budget['requiredGB']
        + fit_proof.headroom(budget, rules['memoryHeadroomGB'])
        - budget['afterUnloadGB']
        - reclaimable(budget)
    )
    if shortfall <= 0:
        return None
    reason = (
        'Needs '
        + (
            str(max(1, math.ceil(shortfall * 1000))) + ' MB'
            if shortfall < 0.1
            else '%.1f GB' % shortfall
        )
        + ' more memory, including the automatic-switch safety margin.'
    )
    could_free = budget.get('cleanupCouldFreeGB')
    if number(could_free) and could_free >= shortfall:
        reason += (
            ' Turn on cache cleanup (Model & service details on Control → Now → Enable cache cleanup) to let'
            ' BloomGauge clear %.1f GB of file cache before switching.' % could_free
        )
    return reason


def view(rows, current, estimates, events, runs, rules, now, last_switch=0, activity=None,
         first_job=None, live_paid=None):  # fmt: skip
    """What BloomGauge knows about each model, for display. Pure; it picks nothing (target and
    kind stay None): the Manager (manager.decide) sets them and the reason.

    rows       Optimizer.candidates rows with signal, loadBudget and conditional added
    estimates  model -> estimate() of its paid rate here
    events     opt_events (switch timing, a recent failure)
    runs       DemandOptimizer.runs (the 24-hour limits; when each model was last measured)
    first_job  model -> expected seconds from ready to its first paid job for a switch now
               (first_request.waits); a model without one is charged FIRST_JOB_DEFAULT_SECONDS
    live_paid  demand_targets.fresh_paid: the current model's confirmed last 5 minutes"""
    first_job = first_job if isinstance(first_job, dict) else {}
    activity = activity or {'fresh': False, 'idleSeconds': 0, 'idleSince': None}
    live_paid = live_paid or {}
    baseline = estimates.get(current)
    if baseline and live_paid.get('fresh') and number(live_paid.get('rate')):
        # Compare with what the current model earns now, not only its lagged average.
        baseline = {
            **baseline,
            'upper': max(baseline['upper'], live_paid['rate']),
            'liveGuardRate': live_paid['rate'],
            'liveGuardAt': live_paid.get('asOf'),
        }
    recent_runs = [r for r in runs if now - 86400 < r['at'] <= now]
    limits = {
        'switchesUsed': len(recent_runs),
        'switchLimit': rules['maxSwitchesPerDay'],
        'downtimeMinutesUsed': sum(
            r['downtime'] if r.get('downtime') is not None else r.get('reservedSeconds', 0)
            for r in recent_runs
        )
        / 60,
        'downtimeMinutesLimit': rules['maxDowntimeMinutes'],
        'nextRunAt': last_switch + rules['minRunMinutes'] * 60 if last_switch else now,
    }
    measured = {}
    for r in runs:
        if number(r.get('at')) and r['at'] <= now:
            measured[r.get('model')] = max(measured.get(r.get('model'), 0), r['at'])
    returning, _ = switch_seconds(events, current, now)
    opportunities = []
    for row in rows:
        model = row['id']
        signal = row.get('signal') or {}
        predicted = estimates.get(model)
        timing = switch_timing(events, model, now)
        failure = last_failure(events, model, now)
        value = (
            earnings_value(baseline, predicted, timing['seconds'], first_job.get(model))
            if model != current and baseline and (predicted or {}).get('forecastUsable')
            else {}
        )
        reason = held(row, current, signal, failure, rules, now)
        last = max(measured.get(model, 0), (predicted or {}).get('asOf') or 0)
        opportunities.append(
            {
                'model': model,
                'selected': bool(row.get('selected')),
                'current': model == current,
                'signal': {k: signal.get(k) for k in SIGNAL_KEYS},
                'sustained': signal.get('sustained') or {},
                'regime': signal.get('regime'),
                'conditional': row.get('conditional'),
                'estimate': predicted,
                'loadBudget': row.get('loadBudget'),
                'extraMemoryGB': rules['memoryHeadroomGB'],
                'outboundSeconds': timing['seconds'],
                'returnSeconds': returning,
                'costScope': timing['scope'],
                'timingSamples': timing['samples'],
                'switchCostUsd': value.get('cost'),
                'netGainUsd': value.get('net'),
                'paybackMinutes': value.get('payback'),
                'improvementPercent': value.get('improvement'),
                'eligible': reason is None,
                'reason': reason,
                'failureCooldownUntil': failure + FAILURE_RETRY_SECONDS if failure else None,
                'daysSinceMeasured': min(7, int(max(0, now - last) // 86400)) if last else None,
            }
        )
    opportunities.sort(
        key=lambda r: (
            r['current'],
            not r['eligible'],
            not r['selected'],
            -(r['netGainUsd'] or 0),
            r['model'],
        )
    )
    return {
        'at': now,
        'currentModel': current,
        'baseline': baseline,
        'target': None,
        'kind': None,
        'reason': '',
        'sourceAt': None,
        'activity': activity,
        'opportunities': opportunities,
        'limits': limits,
        'policy': dict(rules),
        'planningMinutes': PLANNING_MINUTES,
        'lookbackDays': 30,
    }


class DemandOptimizer:
    def __init__(self, history, store):
        self.h, self.store = history, store
        self.alerts = DemandAlerts(history, store)
        self.local = LocalActivity(history)
        self.lock = threading.RLock()
        self.cached = None
        self.cache_key = None
        self.cache_at = 0
        with self.h.lock:
            self.h.db.executescript("""CREATE TABLE IF NOT EXISTS demand_switch_runs(
                id INTEGER PRIMARY KEY,account TEXT,device TEXT,at REAL,previous TEXT,model TEXT,
                payload TEXT,reserved_seconds REAL,completed_at REAL,result TEXT,downtime REAL);
                CREATE INDEX IF NOT EXISTS demand_switch_scope ON demand_switch_runs(account,device,at);""")
            self.h.db.commit()

    def evidence(self, account, device, models, now):
        key = (account, device, tuple(sorted(models)), int(now // 60))
        with self.lock:
            if self.cached is not None and key == self.cache_key and 0 <= now - self.cache_at < 60:
                return self.cached
            with read_view(self.store) as view:
                earned = view.evidence(account, device, now - LOOKBACK, now, now)
                network = network_minutes(view, models, now - LOOKBACK, now - 120)
            # What to expect, not what was earned: pay from before the hosted file's pay epoch
            # counts at the pay since (demand_curves.rebase_evidence); every reader of this
            # (estimates, the Manager's home and trial comparisons) shares it.
            earned = rebase_evidence(earned, now)
            self.cached = earned, network
            self.cache_key = key
            self.cache_at = now
            return self.cached

    def runs(self, account, device, now, limit=20):
        with self.h.lock:
            rows = self.h.db.execute(
                """SELECT id,at,previous,model,payload,reserved_seconds,completed_at,result,downtime
                FROM demand_switch_runs WHERE account=? AND device=? AND at<=? ORDER BY at DESC LIMIT ?""",
                (account, device, now, limit),
            ).fetchall()
        return [
            {
                'id': r['id'],
                'at': r['at'],
                'previousModel': r['previous'],
                'model': r['model'],
                'decision': json.loads(r['payload']),
                'reservedSeconds': r['reserved_seconds'],
                'completedAt': r['completed_at'],
                'result': r['result'],
                'downtime': r['downtime'],
            }
            for r in rows
        ]

    def evaluate(
        self,
        account,
        device,
        rows,
        current,
        raw,
        rules,
        now,
        last_switch=0,
        live=None,
        admission_activity=None,
    ):
        """view() over this Mac's evidence now: estimates, demand scan, switch timing, runs."""
        models = sorted({r['id'] for r in rows} | ({current} if current else set()))
        activity = admission_activity or self.local.activity(account, device, raw, now)
        earned, network = self.evidence(account, device, models, now)
        scan = self.alerts.current(account, device, now)
        signals = {r['model']: r for r in scan['models']}
        conditions = {
            m: conditional(earned.get(m, {}), network.get(m, {}), signals.get(m, {}), now)
            for m in models
        }
        estimates = {
            m: estimate(
                earned.get(m, {}),
                network.get(m, {}),
                signals.get(m, {}),
                now,
                raw.get('started_at') if m == current else None,
                conditions[m],
            )
            for m in models
        }
        with self.h.lock:
            events = [
                dict(r)
                for r in self.h.db.execute(
                    """SELECT at,kind,model,downtime FROM opt_events
                WHERE account=? AND device=? AND at>=? AND at<=? ORDER BY at""",
                    (account, device, now - LOOKBACK, now),
                )
            ]
            samples = [
                dict(r)
                for r in self.h.db.execute(
                    'SELECT model,at,active,queued,warm FROM opt_network WHERE at>=? AND at<=?',
                    (now - 2430, now),
                )
            ]
        for model in models:
            signals.setdefault(model, {})['regime'] = {
                'providerVersion': raw.get('version'),
                'model': model,
            }
            signals[model]['sustained'] = sustained_demand(
                [r for r in samples if r['model'] == model], now
            )
        live = live or {}
        paid = fresh_paid(
            live.get('pulse'), (live.get('provider') or {}).get('session'), raw, current, now
        )
        enriched = [
            {**r, 'signal': signals.get(r['id'], {}), 'conditional': conditions.get(r['id'])}
            for r in rows
        ]
        try:
            # R6 (Oct 2): the first-job wait in each model's demand band now, from this Mac's
            # own switches once it has enough (first_request).
            first_job = first_request.waits(self.h, account, device, models, now)
        except Exception:
            first_job = {}
        result = view(
            enriched,
            current,
            estimates,
            events,
            self.runs(account, device, now, 100),
            rules,
            now,
            last_switch,
            activity,
            first_job,
            paid,
        )
        result['scanAt'] = scan['at']
        result['scanStatus'] = scan['status']
        try:
            # 1.64: each model's last day across Darkbloom (its public models file), for the
            # screen's per-model checks. The Manager decides without it.
            darkbloom = network_supply_demand.facts(
                self.h, [r['model'] for r in result['opportunities']], now
            )
        except Exception:
            darkbloom = {}
        for r in result['opportunities']:
            r['darkbloom'] = darkbloom.get(r['model'])
        return result

    def begin_recovery(self, account, device, decision, now):
        """A same-model restart after work stopped. Counts toward the daily switch and downtime budgets."""
        target = decision.get('target')
        if not target or decision.get('kind') != 'recovery' or not 0 <= now - decision['at'] <= 30:
            raise ValueError('The stall restart expired before starting.')
        rules = policy(decision.get('policy'))
        payload = {
            'kind': 'recovery',
            'reason': decision.get('reason'),
            'stall': decision.get('stall'),
            'activeAtDispatch': decision.get('activeAtDispatch'),
            'workAdvancedDuringPreflight': decision.get('workAdvancedDuringPreflight'),
        }
        with self.h.lock:
            recent = self.h.db.execute(
                """SELECT COUNT(*) AS n,SUM(COALESCE(downtime,reserved_seconds,0)) AS seconds,
                SUM(CASE WHEN result='starting' THEN 1 ELSE 0 END) AS pending
                FROM demand_switch_runs WHERE account=? AND device=? AND at>? AND at<=?""",
                (account, device, now - 86400, now),
            ).fetchone()
            if (
                recent['pending']
                or recent['n'] >= rules['maxSwitchesPerDay']
                or (recent['seconds'] or 0) + RECOVERY_RESERVED_SECONDS
                > rules['maxDowntimeMinutes'] * 60
            ):
                raise ValueError('The daily switch or downtime budget does not allow a restart.')
            result = self.h.db.execute(
                """INSERT INTO demand_switch_runs
                (account,device,at,previous,model,payload,reserved_seconds,result)
                VALUES(?,?,?,?,?,?,?,?)""",
                (
                    account,
                    device,
                    now,
                    target,
                    target,
                    json.dumps(payload, allow_nan=False),
                    RECOVERY_RESERVED_SECONDS,
                    'starting',
                ),
            )
            self.h.db.commit()
            return result.lastrowid

    def excursion_limit(self, account, device, rules, now, kind='excursion'):
        """Why the manager may not start another excursion (or move to the recommended model,
        `kind` 'recommend') now, or None. Under the manager maxSwitchesPerDay counts only those
        starts in the last 24 h: a return home, the end of an excursion and restores never
        count, and older (legacy) runs don't either."""
        rules = policy(rules)
        with self.h.lock:
            rows = self.h.db.execute(
                'SELECT payload FROM demand_switch_runs WHERE account=? AND device=? AND at>? AND at<=?',
                (account, device, now - 86400, now),
            ).fetchall()
        started = 0
        for row in rows:
            try:
                started += json.loads(row['payload']).get('kind') in VOLUNTARY_KINDS
            except (TypeError, ValueError, AttributeError):
                pass
        if started >= rules['maxSwitchesPerDay']:
            return 'The daily switch limit does not allow another %s.' % (
                'move' if kind == 'recommend' else 'excursion'
            )
        return None

    def begin_manager(self, account, device, decision, now):
        """A manager move (return home, excursion, a move to the recommended model). Only an
        excursion start or a move to the recommended model counts toward the daily switch limit
        (excursion_limit)."""
        target, kind = decision.get('target'), decision.get('kind')
        if (
            not target
            or kind not in ('home', *VOLUNTARY_KINDS)
            or not 0 <= now - decision['at'] <= 30
        ):
            raise ValueError('The manager decision expired before switching.')
        rules = policy(decision.get('policy'))
        manager = decision.get('manager') or {}
        payload = {
            'kind': kind,
            'reason': decision.get('reason'),
            'manager': {k: manager.get(k) for k in ('action', 'home', 'proposal', 'excursion')},
            'activeAtDispatch': decision.get('activeAtDispatch'),
            'workAdvancedDuringPreflight': decision.get('workAdvancedDuringPreflight'),
        }
        with self.h.lock:
            recent = self.h.db.execute(
                """SELECT SUM(CASE WHEN result='starting' THEN 1 ELSE 0 END) AS pending
                FROM demand_switch_runs WHERE account=? AND device=? AND at>? AND at<=?""",
                (account, device, now - 86400, now),
            ).fetchone()
            limit = (
                self.excursion_limit(account, device, rules, now, kind)
                if kind in VOLUNTARY_KINDS
                else None
            )
            if recent['pending'] or limit:
                raise ValueError(
                    limit or 'Another automatic move is still starting; this one waits for it.'
                )
            result = self.h.db.execute(
                """INSERT INTO demand_switch_runs
                (account,device,at,previous,model,payload,reserved_seconds,result)
                VALUES(?,?,?,?,?,?,?,?)""",
                (
                    account,
                    device,
                    now,
                    decision['currentModel'],
                    target,
                    json.dumps(payload, allow_nan=False),
                    RECOVERY_RESERVED_SECONDS,
                    'starting',
                ),
            )
            self.h.db.commit()
            return result.lastrowid

    def finish(self, run_id, account, device, now, result, downtime, session=None):
        if run_id is None:
            return
        with self.h.lock:
            row = self.h.db.execute(
                'SELECT payload FROM demand_switch_runs WHERE id=? AND account=? AND device=? AND completed_at IS NULL',
                (run_id, account, device),
            ).fetchone()
            if row and session and result == 'switched':
                payload = {**json.loads(row['payload']), 'providerSession': session}
                self.h.db.execute(
                    'UPDATE demand_switch_runs SET payload=? WHERE id=? AND account=? AND device=?',
                    (json.dumps(payload, allow_nan=False), run_id, account, device),
                )
            self.h.db.execute(
                """UPDATE demand_switch_runs SET completed_at=?,result=?,downtime=?
                WHERE id=? AND account=? AND device=? AND completed_at IS NULL""",
                (now, result, max(0, downtime), run_id, account, device),
            )
            self.h.db.commit()

    def interrupt_pending(self, account, device, now):
        # The old process cannot verify the outcome after reopening. Retain its
        # reserved downtime in the daily budget; never invent a successful run.
        with self.h.lock:
            result = self.h.db.execute(
                """UPDATE demand_switch_runs SET completed_at=?,result='interrupted'
                WHERE account=? AND device=? AND completed_at IS NULL""",
                (now, account, device),
            )
            self.h.db.commit()
            return result.rowcount
