"""One local calendar day of this Mac's earnings, explained: the day detail behind a cell of the
Overview's "Your earning days".

Read-only: SELECTs on one read snapshot of history.sqlite3 (demand_baselines.read_view); never
a write, a provider command, a file or a network call. Days from today back DAYS_BACK only.

Totals use daily_earnings' scope and bins, so the day's total is its calendar cell's: this Mac's
inference credits plus the account's base rewards, credits at [day start, min(day end, now)).
Per model: dollars, paid jobs and tokens from the same credits, and verified ready hours from
opt_ready_minutes (a pair's minutes count for both of its models), plus the same model's rate
over the TYPICAL_SECONDS before the day, for comparison.

The timeline is minute by minute from BloomGauge's own records:
  ready   verified ready seconds >= READY_SECONDS in the minute (the selection loaded)
  asleep  not ready and fewer than AWAKE_SAMPLES one-second samples: the Mac asleep or off, or
          BloomGauge closed
  dark    not ready while the Mac was awake
Runs shorter than BLIP_MINUTES join a neighbour. A dark or asleep run gets a cause code only
when a record explains it: BloomGauge's own actions and notices (opt_events), the decision
journal's stops, and where present the Guardian's power records (guardian_power_events),
Darkbloom network incidents and held restarts (guardian_decisions). Otherwise 'unknown'.
Optional tables a version doesn't have read as empty, so the public build works without the
private Guardian modules.
"""

import bisect
import json
import math
import re
import sqlite3
from datetime import date as Date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from demand_baselines import read_view
from model_combinations import members

DAYS_BACK = 30
READY_SECONDS = 30  # verified-ready seconds that make a minute ready (guardian_verdict's rule)
AWAKE_SAMPLES = 15  # one-second samples in an awake minute (40-60 normally)
BLIP_MINUTES = 3  # shorter runs join a neighbour: a late reading is not a switch
QUIET_MINUTES = 60  # ready this long without a paid job: a quiet stretch worth naming
LOOKBACK_SECONDS = 3600  # context before midnight: what was running and whether it had work
CAUSE_WINDOW_SECONDS = 25 * 60  # an action this long before a dark run can explain it
AFTER_SECONDS = 300  # a switch's dark minutes can start up to one base epoch before its command
FAILED_WINDOW_SECONDS = 2 * 3600  # a failed switch nothing repaired can leave Darkbloom dark later
IDLE_UNLOAD_MINUTES = 50  # ready-idle minutes before a dark run: Darkbloom's 60-min idle unload
SETTLE_SECONDS = 120  # the settlement tail daily_earnings leaves out of coverage
BATTERY_SECONDS = 30
WAKE_BLIP_SECONDS = 15 * 60  # a maintenance wake between two sleeps is part of the sleep
TYPICAL_SECONDS = 30 * 86400
TYPICAL_MIN_HOURS = 3
MAX_EVENTS = 150
MAX_SEGMENTS = 500
MAX_EXCURSIONS = 20
DATE = re.compile(r'\d{4}-\d{2}-\d{2}')
ACTIONS = (
    'switching',
    'stall-restart',
    'stall-escape',
    'failed',
    'recovered',
    'load-failed',
    'combos-started',
)
EVENT_KINDS = ACTIONS + (
    'switched',
    'switch-deferred',
    'stall-probe',
    'stall-hold',
    'stall-nudge',
    'network-outage',
    'network-recovered',
    'keep-loaded',
    'guardian',
    'manual-requested',
    'paused',
    'resumed',
    'started',
    'combos-completed',
    'user-stop',
    'user-resume',
)
# What brought a model back: the event nearest a dark run's end.
ENDERS = ('switched', 'recovered', 'keep-loaded', 'switching', 'stall-restart', 'user-resume')
SLEEP_REASONS = {
    'Low Power Sleep': 'battery',
    'Clamshell Sleep': 'lid',
    'Idle Sleep': 'idle',
    'Software Sleep': 'requested',
    'Thermal Emergency Sleep': 'heat',
}
USER_STOP_KINDS = ('user-stop',)
USER_RESUME_KINDS = ('user-resume',)


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def day_bounds(date, timezone, now):
    """(start, end, today) of the local date in `timezone`: DST days are 23 or 25 hours."""
    if not isinstance(timezone, str) or not timezone or len(timezone) > 100:
        raise ValueError('Invalid timezone')
    try:
        zone = ZoneInfo(timezone)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError('Invalid timezone') from None
    if not isinstance(date, str) or not DATE.fullmatch(date):
        raise ValueError('Invalid date')
    try:
        day = Date.fromisoformat(date)
    except ValueError:
        raise ValueError('Invalid date') from None
    today = datetime.fromtimestamp(now, zone).date()
    if not today - timedelta(days=DAYS_BACK) <= day <= today:
        raise ValueError('Day detail covers the last %d days' % DAYS_BACK)
    start = datetime(day.year, day.month, day.day, tzinfo=zone)
    # Aware + timedelta is wall-clock arithmetic: the next local midnight (daily_earnings' rule).
    return start.timestamp(), (start + timedelta(days=1)).timestamp(), day == today


def rows(db, sql, args=()):
    try:
        return db.execute(sql, args).fetchall()
    except sqlite3.OperationalError:
        return []  # a table this version (or the public build) doesn't have


def merge(intervals):
    out = []
    for a, b in sorted(intervals):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def runs(keys):
    """[[first, end, key]] runs of equal keys (indexes into `keys`)."""
    parts = []
    for i, key in enumerate(keys):
        if parts and parts[-1][2] == key:
            parts[-1][1] = i + 1
        else:
            parts.append([i, i + 1, key])
    return parts


def smooth(parts, shortest=BLIP_MINUTES):
    """Runs shorter than `shortest` join a neighbour (both when they match), shortest first."""
    parts = [list(p) for p in parts]
    while len(parts) > 1:
        k = min(range(len(parts)), key=lambda j: (parts[j][1] - parts[j][0], j))
        if parts[k][1] - parts[k][0] >= shortest:
            break
        if 0 < k < len(parts) - 1 and parts[k - 1][2] == parts[k + 1][2]:
            parts[k - 1][1] = parts[k + 1][1]
            del parts[k : k + 2]
            continue
        if k > 0:
            parts[k - 1][1] = parts[k][1]
        else:
            parts[1][0] = parts[0][0]
        del parts[k]
    return parts


def switch_kind(event, previous, excursions):
    """'restore', 'restart', 'spike', 'your-pick' or 'switch' for a 'switching' event."""
    at, _, model, detail = event[:4]
    text = (detail or '').lower()
    if text.startswith('restoring'):
        return 'restore'
    if 'manual' in text:
        return 'your-pick'
    if 'same model' in text or (model and model == previous):
        return 'restart'
    if any(abs(begin - at) <= 600 for begin, _, _ in excursions):
        return 'spike'
    return 'switch'


def fold_wakes(segments):
    """A sleeping Mac (lid closed, on battery) wakes briefly for maintenance and sleeps again:
    a short 'woke' run between two asleep runs is part of the sleep, counted in 'wakes'."""
    out = []
    for seg in segments:
        if (
            seg['state'] == 'asleep'
            and len(out) >= 2
            and out[-1]['state'] == 'dark'
            and out[-1].get('cause') == 'woke'
            and out[-1]['end'] - out[-1]['start'] <= WAKE_BLIP_SECONDS
            and out[-2]['state'] == 'asleep'
        ):
            blip = out.pop()
            sleep = out[-1]
            sleep['end'] = seg['end']
            sleep['jobs'] += blip['jobs'] + seg['jobs']
            sleep['usd'] += blip['usd'] + seg['usd']
            sleep['battery'] = bool(sleep.get('battery') or seg.get('battery'))
            sleep['wakes'] = sleep.get('wakes', 0) + 1
            if not sleep.get('sleep') and seg.get('sleep'):
                sleep['sleep'] = seg['sleep']
            for key in ('endedBy',):
                sleep.pop(key, None)
                if key in seg:
                    sleep[key] = seg[key]
            continue
        out.append(seg)
    return out


class Day:
    """The records of one day, read once; attribute() explains its dark runs."""

    def __init__(self, start, through, ready, samples, jobs, battery, events, **records):
        self.start, self.through = start, through
        self.ready, self.samples, self.jobs, self.battery = ready, samples, jobs, battery
        self.events = events
        self.actions = [
            e
            for e in events
            if e[1] in ACTIONS or (e[1] == 'manager' and (e[3] or '').startswith('Loading '))
        ]
        self.action_times = [e[0] for e in self.actions]
        self.stops = records['stops']  # [(start, end)] Darkbloom stopped by the user
        self.sleeps = records['sleeps']  # [(start, end, reason code or None)]
        self.restarts = sorted(records['restarts'])  # Mac boot times
        self.incidents = records['incidents']  # [(start, end, scope, key)]
        self.held = records['held']  # [(at, last_at, action, code, reason)] refused restarts
        self.excursions = records['excursions']  # [(start, end, model)]
        self.switched = sorted(e[0] for e in events if e[1] in ('switched', 'recovered'))

    def state(self, minute):
        seconds, selection = self.ready.get(minute, (0, None))
        if seconds >= READY_SECONDS:
            return 'ready', selection
        return ('dark' if self.samples.get(minute, 0) >= AWAKE_SAMPLES else 'asleep'), None

    def actions_between(self, a, b):
        low = bisect.bisect_left(self.action_times, a)
        return self.actions[low : bisect.bisect_left(self.action_times, b)]

    def attribute(self, seg, previous):
        """{cause, at?, model?, sleep?, battery?} for a dark or asleep run [start, end)."""
        s, e = seg['start'], seg['end']
        length = max(60, e - s)
        first = int(s // 60)
        if seg['state'] == 'asleep':
            if seg.get('jobs'):
                return {'cause': 'not-recorded'}
            battery = any(m in self.battery for m in range(first - 10, first + 1))
            boot = next((at for at in self.restarts if s - 120 <= at < e), None)
            if boot is not None:
                return {'cause': 'mac-restart', 'at': boot, 'battery': battery}
            best = None
            for a, b, reason in self.sleeps:
                overlap = min(e, b) - max(s, a)
                if overlap > 0 and (best is None or overlap > best[0]):
                    best = (overlap, reason)
            out = {'cause': 'asleep', 'battery': battery}
            if best and best[1]:
                out['sleep'] = best[1]
            return out
        for a, b in self.stops:
            overlap = min(e, b) - max(s, a)
            if overlap > 0 and (a <= s + 120 or overlap >= 0.5 * length):
                return {'cause': 'stopped', 'at': a}
        for at, kind, model, detail, _ in self.events:
            if not s - CAUSE_WINDOW_SECONDS <= at < s + AFTER_SECONDS:
                continue
            if kind == 'manual-requested' or (
                kind == 'switching' and 'manual' in (detail or '').lower()
            ):
                return {'cause': 'your-pick', 'at': at, 'target': model}
        incident = self.incident(s, e, previous)
        if incident and incident[0] >= 0.5 * length:
            return {'cause': 'network', 'at': incident[1]}
        woke = (first - 1) * 60 >= self.start - LOOKBACK_SECONDS
        if woke and self.state(first - 1)[0] == 'asleep':
            return {'cause': 'woke'}
        actions = self.actions_between(s - CAUSE_WINDOW_SECONDS, s + AFTER_SECONDS)
        if actions:
            window = self.actions_between(s - CAUSE_WINDOW_SECONDS, e)
            failed = [a for a in window if a[1] == 'failed']
            stall = [a for a in actions if a[1] == 'stall-restart']
            before = [a for a in actions if a[0] <= s + 60]
            chosen = failed[:1] or stall[-1:] or before[-1:] or actions[:1]
            at, kind, model, detail, _ = chosen[0]
            cause = {
                'failed': 'switch-failed',
                'load-failed': 'load-failed',
                'stall-restart': 'restart',
                'stall-escape': 'switch',
                'recovered': 'restore',
                'combos-started': 'pair-test',
                'manager': 'restore',
            }.get(kind) or switch_kind((at, kind, model, detail), previous, self.excursions)
            return {'cause': cause, 'at': at, 'target': model}
        outage = [x[0] for x in self.events if x[1] == 'network-outage' and s - 1800 <= x[0] < e]
        if incident or outage:
            return {'cause': 'network', 'at': incident[1] if incident else outage[0]}
        idle = 0
        for m in range(first - IDLE_UNLOAD_MINUTES, first):
            if self.state(m)[0] == 'ready' and not self.jobs.get(m):
                idle += 1
        if idle >= 0.9 * IDLE_UNLOAD_MINUTES:
            return {'cause': 'idle-unload'}
        failed = [a for a in self.actions_between(s - FAILED_WINDOW_SECONDS, s) if a[1] == 'failed']
        if failed and not any(failed[-1][0] < t < s for t in self.switched):
            return {'cause': 'switch-failed', 'at': failed[-1][0], 'target': failed[-1][2]}
        return {'cause': 'unknown'}

    def incident(self, s, e, previous):
        best = None
        for a, b, scope, key in self.incidents:
            if scope == 'model' and key not in members(previous or ''):
                continue
            overlap = min(e, b) - max(s, a)
            if overlap > 0 and (best is None or overlap > best[0]):
                best = (overlap, a)
        return best

    def notes(self, seg):
        """What else happened during a dark run: a held restart, and what ended it."""
        s, e = seg['start'], seg['end']
        out = {}
        for at, until, action, code, reason in self.held:
            if at < e and until >= s and reason:
                out['held'] = reason
                break
        if e < self.through:
            ended = [
                x
                for x in self.events
                if s + 60 <= x[0] < e + AFTER_SECONDS
                and (x[1] in ENDERS or (x[1] == 'manager' and x[3].startswith('Loading ')))
            ]
            if ended:
                at, kind, model, _, _ = min(ended, key=lambda x: abs(x[0] - e))
                out['endedBy'] = {'kind': kind, 'at': at, 'model': model}
        return out


def report(store, account, device, date, now, timezone='UTC'):
    if not finite(now):
        raise ValueError('Invalid time')
    start, end, today = day_bounds(date, timezone, now)
    to = min(end, now)
    if to <= start:
        raise ValueError('No observed time on this day')
    # Complete minutes only: the minute in progress has no settled readiness yet.
    through = end if end <= now - 60 else max(start, math.floor((now - 60) / 60) * 60)
    lo = start - LOOKBACK_SECONDS
    mine = 'c.provider IN (SELECT provider FROM opt_identity WHERE device=?)'
    with read_view(store) as view:
        db = view.h.db
        credits = rows(
            db,
            "SELECT c.at,c.model,c.micro_usd,c.tokens FROM opt_credits c WHERE c.account=? AND "
            "c.at>=? AND c.at<? AND c.model!='base_reward' AND " + mine + ' ORDER BY c.at',
            (account, lo, to, device),
        )
        base = rows(
            db,
            "SELECT at,micro_usd FROM opt_credits WHERE account=? AND at>=? AND at<? AND "
            "model='base_reward'",
            (account, start, to),
        )
        # Pay no model earned (earning_kinds: Sandbox jobs, referral rewards): this Mac's, or the
        # account's when the row names no Mac.
        other_pay = rows(
            db,
            "SELECT SUM(o.micro_usd) FROM opt_other_credits o WHERE o.account=? AND o.at>=? AND "
            "o.at<? AND (o.provider='' OR o.provider IN (SELECT provider FROM opt_identity WHERE "
            'device=?))',
            (account, start, to, device),
        )
        others = (
            rows(
                db,
                "SELECT COUNT(*) FROM opt_credits c WHERE c.account=? AND c.at>=? AND c.at<? AND "
                "c.model!='base_reward' AND c.provider!='' AND c.provider NOT IN "
                '(SELECT provider FROM opt_identity WHERE device=?)',
                (account, start, to, device),
            )
            if account and device
            else []
        )
        coverage = rows(
            db,
            'SELECT start,end FROM opt_coverage WHERE account=? AND end>? AND start<? '
            'ORDER BY start',
            (account, start, to),
        )
        ready_rows = rows(
            db,
            'SELECT at,model,seconds FROM opt_ready_minutes WHERE account=? AND device=? AND '
            'at>=? AND at<?',
            (account, device, int(lo), math.ceil(to)),
        )
        samples = {
            int(m): n
            for m, n in rows(
                db,
                'SELECT at/60,COUNT(*) FROM samples WHERE at>=? AND at<? GROUP BY at/60',
                (int(lo), math.ceil(through)),
            )
        }
        battery = {
            int(at // 60)
            for at, seconds in rows(
                db,
                'SELECT at,SUM(seconds) FROM energy_minutes WHERE account=? AND device=? AND '
                "at>=? AND at<? AND power_source IN ('Battery Power','UPS Power') GROUP BY at",
                (account, device, int(lo), math.ceil(to)),
            )
            if finite(at) and finite(seconds) and seconds >= BATTERY_SECONDS
        }
        events = [
            (r[0], r[1], r[2], r[3] or '', r[4] or 0)
            for r in rows(
                db,
                'SELECT at,kind,model,detail,downtime FROM opt_events WHERE account=? AND '
                'device=? AND at>=? AND at<? ORDER BY at',
                (account, device, lo - FAILED_WINDOW_SECONDS, to + AFTER_SECONDS),
            )
            if finite(r[0])
        ]
        journal = rows(
            db,
            'SELECT at,reason FROM optimizer_decisions WHERE account=? AND device=? AND '
            "updated>=? AND at<? AND (reason LIKE 'Darkbloom stopped%' OR reason LIKE "
            "'Darkbloom started%') ORDER BY at",
            (account, device, lo - 86400, to),
        )
        power = rows(
            db,
            "SELECT at,until,kind,detail FROM guardian_power_events WHERE kind IN "
            "('sleep','restart') AND at>=? AND at<?",
            (lo - 2 * 86400, to),
        )
        incidents = [
            (r[0], r[1], r[2], r[3])
            for r in rows(
                db,
                'SELECT start,end,scope,key FROM network_incidents WHERE start>=? AND start<?',
                (lo - 6 * 3600, to),
            )
            if finite(r[0]) and finite(r[1]) and r[1] >= lo
        ]
        held = [
            (r[0], r[1], r[2], r[3], r[4])
            for r in rows(
                db,
                'SELECT at,last_at,action,code,reason FROM guardian_decisions WHERE at>=? AND '
                'at<? AND allowed=0 AND last_at>=?',
                (lo - 86400, to, start),
            )
            if finite(r[0]) and finite(r[1])
        ]
        trips = rows(
            db,
            'SELECT started_at,ended_at,model,home,gain,end_reason,trial,left_at FROM '
            'manager_excursions WHERE account=? AND device=? AND ended_at>? AND started_at<? '
            'ORDER BY started_at LIMIT ?',
            (account, device, start, to, MAX_EXCURSIONS),
        )
        excursions = []
        for started, ended, model, home, gain, reason, trial, left in trips:
            begin = left if finite(left) else started
            if not finite(begin) or not finite(ended) or ended <= begin:
                continue
            names = members(model) or [model]
            marks = ','.join('?' * len(names))
            earned = rows(
                db,
                'SELECT COALESCE(SUM(c.micro_usd),0),COUNT(*) FROM opt_credits c WHERE '
                'c.account=? AND c.at>=? AND c.at<? AND c.model IN (%s) AND %s' % (marks, mine),
                (account, begin, ended, *names, device),
            )
            micro, count = earned[0] if earned else (0, 0)
            excursions.append(
                {
                    'model': model,
                    'from': home,
                    'start': begin,
                    'end': ended,
                    'usd': (micro or 0) / 1e6,
                    'jobs': count or 0,
                    'gainUsd': gain if finite(gain) else None,
                    'trial': bool(trial),
                    'endReason': reason if isinstance(reason, str) else None,
                }
            )
        typical_start = start - TYPICAL_SECONDS
        typical_ready = rows(
            db,
            'SELECT model,SUM(seconds) FROM opt_ready_minutes WHERE account=? AND device=? AND '
            'at>=? AND at<? GROUP BY model',
            (account, device, int(typical_start), int(start)),
        )
        typical_usd = rows(
            db,
            'SELECT c.model,SUM(c.micro_usd) FROM opt_credits c WHERE c.account=? AND c.at>=? AND '
            "c.at<? AND c.model!='base_reward' AND " + mine + ' GROUP BY c.model',
            (account, typical_start, start, device),
        )

    # -- money, as the calendar cell counts it --
    models = {}

    def entry(name):
        blank = {'model': name, 'micro': 0, 'jobs': 0, 'tokens': 0, 'readySeconds': 0.0}
        return models.setdefault(name, {**blank, 'tokensKnown': False})

    jobs, minute_micro = {}, {}
    for at, model, micro, tokens in credits:
        if not finite(at) or not finite(micro):
            continue
        minute = int(at // 60)
        jobs[minute] = jobs.get(minute, 0) + 1
        minute_micro[minute] = minute_micro.get(minute, 0) + micro
        if at < start:
            continue
        m = entry(model or 'Unknown')
        m['micro'] += micro
        m['jobs'] += 1
        if isinstance(tokens, int) and tokens > 0:
            m['tokens'] += tokens
            m['tokensKnown'] = True
    base_micro = sum(r[1] for r in base if finite(r[1]))
    other_micro = other_pay[0][0] if other_pay and finite(other_pay[0][0]) else 0
    inference_micro = sum(m['micro'] for m in models.values())

    # -- readiness, minute by minute --
    ready = {}
    for at, selection, seconds in ready_rows:
        if not finite(at) or not finite(seconds):
            continue
        minute = int(at // 60)
        if seconds > ready.get(minute, (0, None))[0]:
            ready[minute] = (seconds, selection)
        if start <= at < to:
            for name in members(selection) or [selection or 'Unknown']:
                entry(name)['readySeconds'] += seconds

    stop_times = sorted(
        [r[0] for r in journal if finite(r[0]) and (r[1] or '').startswith('Darkbloom stopped')]
        + [e[0] for e in events if e[1] in USER_STOP_KINDS]
    )
    resume_times = sorted(
        [r[0] for r in journal if finite(r[0]) and (r[1] or '').startswith('Darkbloom started')]
        + [e[0] for e in events if e[1] in USER_RESUME_KINDS]
    )
    ready_minutes = sorted(m for m, (seconds, _) in ready.items() if seconds >= READY_SECONDS)
    stops = []
    for at in stop_times:
        if stops and stops[-1][1] >= at:
            continue
        # A stop lasts until Darkbloom was started again, or a model was ready again (a start
        # the journal missed).
        k = bisect.bisect_right(resume_times, at)
        until = resume_times[k] if k < len(resume_times) else to
        j = bisect.bisect_right(ready_minutes, int(at // 60) + 1)
        if j < len(ready_minutes):
            until = min(until, ready_minutes[j] * 60)
        stops.append((at, max(at, until)))
    sleeps, restarts = [], []
    for at, until, kind, detail in power:
        if not finite(at):
            continue
        if kind == 'restart':
            restarts.append(at)
            continue
        try:
            reason = (json.loads(detail) or {}).get('reason') if detail else None
        except (ValueError, TypeError, AttributeError):
            reason = None
        sleeps.append((at, until if finite(until) else to, SLEEP_REASONS.get(reason)))
    first = int(start // 60)
    count = max(0, int((through - start) // 60))
    day = Day(
        start,
        through,
        ready,
        samples,
        jobs,
        battery,
        events,
        stops=stops,
        sleeps=sleeps,
        restarts=restarts,
        incidents=incidents,
        held=held,
        excursions=[(x['start'], x['end'], x['model']) for x in excursions],
    )

    # -- the timeline --
    keys = [day.state(first + i) for i in range(count)]
    segments = []
    previous = None
    for a, b, (state, selection) in smooth(runs(keys))[:MAX_SEGMENTS]:
        seg = {
            'start': start + a * 60,
            'end': min(start + b * 60, through),
            'state': state,
        }
        minutes = range(first + a, first + b)
        seg['jobs'] = sum(jobs.get(m, 0) for m in minutes)
        seg['usd'] = sum(minute_micro.get(m, 0) for m in minutes) / 1e6
        if state == 'ready':
            seg['model'] = selection
            previous = selection
        else:
            seg.update(day.attribute(seg, previous))
            seg.update(day.notes(seg))
        segments.append(seg)
    segments = fold_wakes(segments)
    hours = {'ready': 0.0, 'dark': 0.0, 'asleep': 0.0}
    for seg in segments:
        hours[seg['state']] += (seg['end'] - seg['start']) / 3600
    stretches = []  # ready without a paid job: [first minute, end minute, selection]
    for seg in segments:
        if seg['state'] != 'ready':
            continue
        run = None
        for m in range(int(seg['start'] // 60), int(seg['end'] // 60)):
            if jobs.get(m):
                run = None
            elif run is None:
                run = [m, m + 1, seg['model']]
                stretches.append(run)
            else:
                run[1] = m + 1
    quiet = [
        {'start': a * 60, 'end': b * 60, 'model': model}
        for a, b, model in stretches
        if b - a >= QUIET_MINUTES
    ]

    # -- coverage and status, as daily_earnings decides them --
    merged = merge([(a, b) for a, b in coverage if finite(a) and finite(b)])
    check = min(to, now - SETTLE_SECONDS)
    covered = check > start and any(a <= start and b >= check for a, b in merged)
    seen = sum(max(0, min(b, check) - max(a, start)) for a, b in merged)
    status = (
        'unknown'
        if not covered
        else 'today'
        if today
        else 'settling'
        if end > now - SETTLE_SECONDS
        else 'complete'
    )

    typical_seconds = {}
    for selection, seconds in typical_ready:
        for name in members(selection) or [selection or 'Unknown']:
            if finite(seconds):
                typical_seconds[name] = typical_seconds.get(name, 0) + seconds
    typical_micro = {r[0]: r[1] for r in typical_usd if finite(r[1])}
    out_models = []
    for m in models.values():
        hours_ready = m['readySeconds'] / 3600
        typical_hours = typical_seconds.get(m['model'], 0) / 3600
        out_models.append(
            {
                'model': m['model'],
                'usd': m['micro'] / 1e6,
                'jobs': m['jobs'],
                'tokens': m['tokens'] if m['tokensKnown'] else None,
                'readyHours': hours_ready,
                'usdPerReadyHour': m['micro'] / 1e6 / hours_ready if hours_ready >= 0.25 else None,
                'typicalReadyHours': typical_hours,
                'typicalUsdPerReadyHour': (
                    typical_micro.get(m['model'], 0) / 1e6 / typical_hours
                    if typical_hours >= TYPICAL_MIN_HOURS
                    else None
                ),
            }
        )
    out_models.sort(key=lambda m: (-m['usd'], -m['readyHours'], m['model']))
    shown = [
        {'at': at, 'kind': kind, 'model': model, 'detail': detail[:400]}
        for at, kind, model, detail, _ in events
        if start <= at < to
        and (kind in EVENT_KINDS or (kind == 'manager' and detail.startswith('Loading ')))
        and kind != 'stall-shadow'
    ]
    return {
        'at': now,
        'identified': bool(account and device),
        'date': date,
        'timezone': timezone,
        'start': start,
        'end': end,
        'to': to,
        'through': through,
        'today': today,
        'status': status,
        'covered': covered,
        'uncoveredHours': max(0.0, (check - start - seen) / 3600) if check > start else 0.0,
        'usd': (inference_micro + base_micro + other_micro) / 1e6,
        'inferenceUsd': inference_micro / 1e6,
        'baseUsd': base_micro / 1e6,
        'otherUsd': other_micro / 1e6,
        'basePeriods': len(base),
        'otherMacs': bool(others and others[0][0]),
        'jobs': sum(m['jobs'] for m in models.values()),
        'models': out_models,
        'hours': hours,
        'segments': segments,
        'quiet': quiet,
        'excursions': excursions,
        'events': shown[:MAX_EVENTS],
        'eventsTruncated': len(shown) > MAX_EVENTS,
    }
