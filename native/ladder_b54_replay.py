"""Replay of the stall ladder on Andrew's real Oct 4 rows (ladder_b54_oct4_fixture.json), for
LADDER-B54.md and test_ladder_b54. Test support only: nothing in the app imports it.

Everything the ladder reads comes from the stored rows as stall_control.observations reads them
(opt_ready_minutes, opt_network, opt_events, provider_sessions), except this Mac's public-counter
windows (network_evidence.own_windows), which live in memory only. They are rebuilt from the
ten-minute public data of the same cell (network_cell_10m, M5 Pro|48, dedicated): one window per
5 minutes while this Mac was ready on the model, its own requests from its recorded jobs and test
requests, and its peers' rates from the bucket (Macs, zero-request Macs, median and total
requests, Macs serving at the polls). The median, the zero count and the total match the bucket;
the spread between them is a reconstruction (stated in LADDER-B54.md)."""

import json
import pathlib
import time

FIXTURE = pathlib.Path(__file__).with_name('ladder_b54_oct4_fixture.json')
CELL = 'M5 Pro|48'
TEST_KINDS = ('switch-probe', 'nudge-test')  # their jobs are left out of the recorded minutes
STEPS = ('probe', 'restart', 'unstarted', 'escape', 'hold')


def load():
    return json.loads(FIXTURE.read_text())


def at(text):
    """'2026-10-04 17:38' (Andrew's local time, the fixture's) as epoch seconds."""
    return time.mktime(time.strptime(text, '%Y-%m-%d %H:%M'))


def minutes(doc):
    return [{'at': a, 'model': m, 'seconds': s, 'jobs': j} for a, m, s, j in doc['minutes']]


def network(doc):
    return {
        m: [{'at': a, 'active': x, 'queued': q, 'warm': w} for a, x, q, w in rows]
        for m, rows in doc['network'].items()
    }


def observations(doc, now, user_reason=None):
    """(attempts, switches) as StallControl.observations reads them at `now`."""
    events = [e for e in doc['events'] if now - 86400 <= e[0] <= now]
    attempts = []
    for t, kind, model, detail in events:
        if kind.startswith('stall-') and kind[6:] in STEPS:
            a = {'at': t, 'step': kind[6:], 'model': model}
            if user_reason and kind == 'stall-restart' and user_reason in str(detail or ''):
                a['user'] = True
            attempts.append(a)
    switches = [e[0] for e in events if e[1] == 'switching']
    busy = [e[0] for e in events if e[1] == 'stall-nudge' and 'failed (busy)' in str(e[3] or '')]
    attempts = [
        a
        for a in attempts
        if a['step'] != 'probe' or not any(0 <= b - a['at'] <= 180 for b in busy)
    ]
    return attempts, switches


def session_start(doc, now):
    starts = [s for s, _ in doc['sessions'] if s <= now]
    return max(starts) if starts else None


def own_tests(doc, now):
    return [e[0] for e in doc['events'] if e[1] == 'switch-probe' and now - 3 * 3600 <= e[0] <= now]


def outages(doc):
    out, start = [], None
    for t, kind, _, _ in doc['events']:
        if kind == 'network-outage':
            start = t
        elif kind == 'network-recovered' and start is not None:
            out.append((start, t))
            start = None
    return out


def peer_rates(n, zero, total, median):
    """n per-hour rates with `zero` zeros, the median and the total of a ten-minute bucket."""
    if not n:
        return ()
    k = n - (zero or 0)
    if k <= 0:
        return tuple([0.0] * n)
    m = 6.0 * (median or 0)
    rest = max(m, 6.0 * (total or 0) - m * (k - 1))
    return tuple(sorted([0.0] * (zero or 0) + [m] * (k - 1) + [rest]))


def buckets(doc, model):
    """{(bucket start, cell): row dict} of the dedicated rows."""
    block = doc['cells10m'][model]
    out = {}
    for r in block['rows']:
        d = dict(zip(block['fields'], r))
        if d.get('dedicated'):
            out[(d['at'], d['cell'])] = d
    return out


def windows(doc, model, now, hours=1.0):
    """This Mac's public-counter windows on `model` (network_evidence.own_windows' shape) that
    closed by `now`, rebuilt as the module docstring says. None during a network outage (the
    ladder's peer_windows)."""
    if any(s <= now <= e for s, e in outages(doc)):
        return None
    ready = {}
    jobs = {}
    for a, m, s, j in doc['minutes']:
        if m == model and s >= 30:
            ready[a] = True
            jobs[a] = (j or 0) + jobs.get(a, 0)
    tests = [e[0] for e in doc['events'] if e[1] in TEST_KINDS and 'was served' in str(e[3] or '')]
    rows = buckets(doc, model)
    out = []
    first = int((now - hours * 3600) // 300) * 300
    for start in range(first, int(now // 300) * 300, 300):
        end = start + 300
        if end > now or not all(ready.get(m) for m in range(start, end, 60)):
            continue
        if any(s <= end and start <= e for s, e in outages(doc)):
            continue
        b = int(start // 600) * 600
        own = rows.get((b, CELL))
        if not own or own.get('macs') is None:
            continue
        rates = peer_rates(own['macs'], own['zero'], own['requests'], own['req_median'])
        chip = []
        chip_serving = 0
        for (bb, cell), d in rows.items():
            if bb == b and d.get('macs') is not None:
                chip.extend(peer_rates(d['macs'], d['zero'], d['requests'], d['req_median']))
                chip_serving += serving_now(d)
        requests = round(sum(jobs.get(m, 0) for m in range(start, end, 60))) + sum(
            1 for t in tests if start <= t < end
        )
        out.append(
            {
                'at': end,
                'start': start,
                'model': model,
                'cell': CELL,
                'dedicated': True,
                'requests': requests,
                'trusted': True,
                'peers': len(rates),
                'peer_rates': rates,
                'chip_rates': tuple(sorted(chip)),
                'all_rates': tuple(sorted(chip)),
                'serving': False,
                'peer_serving': serving_now(own),
                'chip_serving': chip_serving,
                'all_serving': chip_serving,
            }
        )
    return out


def serving_now(d):
    """Macs serving at a poll of the bucket (its sum over the polls / the polls)."""
    polls = (d.get('warm') or 0) / max(1, d.get('warm_max') or 1)
    return round((d.get('serving') or 0) / polls) if polls >= 1 else 0


def model_at(doc, now):
    """The model this Mac was ready on at `now` (its latest ready minute)."""
    found = [m for a, m, s, _ in doc['minutes'] if a <= now and s >= 30]
    return found[-1] if found else None


def assess_at(doc, now, assess, verdict=None, user_reason=None, **extra):
    """stall_recovery.assess (the module under test passes its own) at `now` on the fixture."""
    attempts, switches = observations(doc, now, user_reason)
    model = model_at(doc, now)
    return assess(
        [m for m in minutes(doc) if m['at'] >= now - 3 * 3600 - 1800 and m['at'] + 60 <= now + 60],
        network(doc),
        attempts,
        switches,
        session_start(doc, now),
        now,
        peers=windows(doc, model, now) if model else None,
        verdict=verdict,
        own_tests=own_tests(doc, now),
        **extra,
    )


def simulate(doc, assess, start, end, step_seconds=60, verdict=None, user_reason=None, manager=True):
    """The ladder from `start` to `end` on the fixture, with its own steps in place of the live
    ones from `start` on: [(t, result)]. A probe is recorded as a step (its test request served);
    an escape under the Manager becomes the hold stall_control makes of it; a restart ends the
    run (what follows would be another session)."""
    events = [e for e in doc['events'] if e[0] < start or not e[1].startswith('stall-')]
    # The live ladder's own test requests from `start` on are replaced by the simulated ones:
    # their jobs leave the recorded minutes (each served one is one job in its minute).
    rows = [list(m) for m in doc['minutes']]
    for t, kind, _, detail in doc['events']:
        if t >= start and kind == 'stall-nudge' and 'was served' in str(detail or ''):
            for m in rows:
                if m[0] <= t < m[0] + 60 and (m[3] or 0) >= 1:
                    m[3] -= 1
                    break
    doc = dict(doc, minutes=rows)
    own = dict(doc, events=events)
    out = []
    t = start
    while t <= end:
        r = assess_at(own, t, assess, verdict=verdict, user_reason=user_reason)
        out.append((t, r))
        step = r.get('step')
        if step == 'escape' and manager:
            step = 'hold'
        if step in STEPS:
            events = sorted(events + [[t, 'stall-' + step, r.get('model'), r.get('reason')]])
            own = dict(doc, events=events)
        if step == 'restart':
            break
        t += step_seconds
    return out
