"""The switch readout (1.61): every model switch as six lights that fill in left to right, and the
same six lights as the steady answer to "is a model ready?".

`build()` makes the payload served as `switchReadout` in GET /api/model-control and read by
lib/switch-readout.ts (readSwitchReadout). The shape and the wording are pinned by
native/switch_readout_golden.json: each snapshot there is a payload, and `record` is what the
recorder keeps for the attempt behind it. Times are epoch seconds on this Mac's clock; a missing
number is None (null), never 0 or NaN.

Six lights stand over eleven rows (ROWS). A row is an event list [at, state, detail, fact],
appended as a step starts and ends; the row shows its newest event at or before `now`. A light is
its rows added up (light_state), its fact the caption of the newest captioned event in its state
(light_fact). The card's kind is the record's kind until the lights end it: any red is `failed`,
any gold `held`, all green `done` (`restored`). The steady kinds (ready, notready, checking) are
built from live readings through the same rules, one event per row (steady_record). The recorder
(SwitchReadout) is told the step boundaries of a switch (`note`, STEPS) and writes the rows in the
words of the design.

No new failure detection: every red and gold is an event or reading BloomGauge already has.
"""

# The recorder is called from Optimizer.switch, and a payload from /api/model-control: neither may
# ever fail over a note about a switch, so those calls catch everything (and log it at debug).
# ruff: noqa: BLE001

import copy
import json
import logging
import math
import os
import pathlib
import re
import tempfile
import threading
import time

from model_combinations import members, selection_key
from model_readiness import load_errors, readiness_link
from provider_reporting import admission_closed, preloading, state_fresh

log = logging.getLogger('bloom.switch_readout')

LIGHTS = ('check', 'restart', 'load', 'network', 'test', 'earn')
# (id, step, light), in lib/switch-readout.ts ROW_CATALOG order. `step` is the stall report's
# numbering ("Step n of 10"): Load sits before Network because that was the real order.
ROWS = (
    ('req', 0, 'check'),
    ('pre', 1, 'check'),
    ('purge', 2, 'check'),
    ('budget', 3, 'check'),
    ('cmd', 4, 'restart'),
    ('sess', 5, 'restart'),
    ('load', 8, 'load'),
    ('trust', 6, 'network'),
    ('roster', 7, 'network'),
    ('decode', 9, 'test'),
    ('done', 10, 'earn'),
)
ROW_IDS = tuple(row[0] for row in ROWS)
STEP = {row[0]: row[1] for row in ROWS}
LIGHT_OF = {row[0]: row[2] for row in ROWS}
LIGHT_ROWS = {light: tuple(row[0] for row in ROWS if row[2] == light) for light in LIGHTS}
# pending: not checked yet; active: working; ok: done; warn: done with a caveat (the file cache
# step was skipped); held: held on purpose, nothing changed; bad: failed; na: not needed right
# now; stop: not reached because an earlier step failed.
ROW_STATES = ('pending', 'active', 'ok', 'warn', 'held', 'bad', 'na', 'stop')
# What a record can be before its lights end it. The ended kinds are derived, never stored.
LIVE_KINDS = ('switching', 'restoring')
STEADY_KINDS = ('ready', 'notready', 'checking')
BY = ('you', 'manager', 'optimizer', 'bloomgauge')
LOG_MAX = 60  # lib/switch-readout.ts LOG_MAX: the screens keep the newest 60 entries
NEXT_STEP = 'Starting the next step'
SWITCHING = 'Switching models in Darkbloom'
SWITCHED_IN = re.compile(r'Switched in ([0-9]+(?:\.[0-9]+)?) s')


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def number(value):
    """A finite number, else None: a missing number is null on the wire, never 0 or NaN."""
    return value if finite(value) else None


def clock_text(tm, with_seconds=False):
    """4:46 PM, or 4:46:48 PM with seconds, from a time.struct_time (lib/switch-readout.ts
    clockText). Plain spaces: the screens set the non-breaking ones themselves."""
    hour = (tm.tm_hour + 11) % 12 + 1
    seconds = f':{tm.tm_sec:02d}' if with_seconds else ''
    return f'{hour}:{tm.tm_min:02d}{seconds} {"PM" if tm.tm_hour >= 12 else "AM"}'


def local_clock(epoch, with_seconds=False):
    """`epoch` on this Mac's clock. Tests pass their own clock(epoch, with_seconds)."""
    return clock_text(time.localtime(math.floor(epoch + 1e-6)), with_seconds)


def seconds_text(seconds):
    return f'{seconds:.1f} s'


def default_names(model, catalog=None):
    """A model's display name (serving_health.label, the app's one name for it, with Darkbloom's
    `catalog` when given), ' + ' between a pair's two; never a raw id. '' for no model."""
    ids = members(model) or ([model] if isinstance(model, str) and model else [])
    if not ids:
        return ''
    try:
        from serving_health import label
    except Exception:  # never fails a payload over a name
        return ' + '.join(ids)
    return ' + '.join(label(m, catalog) for m in ids)


def plain(text):
    """A sentence from the code, fit for the screens: no em dashes (Andrew, Oct 14)."""
    return text.replace(' \u2014 ', ', ').replace('\u2014', ', ')


def sentence(text):
    """The first sentence of `text`, plain and without its full stop. '' for anything that is not
    text."""
    text = plain(text).strip() if isinstance(text, str) else ''
    return re.split(r'(?<=[.!?])\s', text, maxsplit=1)[0].rstrip('.') if text else ''


def short(text, limit=110):
    """The first sentence of `text`, cut at a word when it is longer than `limit`."""
    first = sentence(text)
    return first[:limit].rsplit(' ', 1)[0] if len(first) > limit else first


def brief(text, default='', limit=90):
    """The first sentence of `text` when it is short enough for a row, else `default`."""
    first = sentence(text)
    return first if first and len(first) <= limit else default


# -- a record's rows and lights -----------------------------------------------------------------


def events(record, row_id):
    """A row's well-formed events, oldest first: (at, state, detail, fact)."""
    table = record.get('rows') if isinstance(record.get('rows'), dict) else {}
    found = table.get(row_id)
    for e in found if isinstance(found, (list, tuple)) else ():
        if (
            not isinstance(e, (list, tuple))
            or len(e) < 2
            or not finite(e[0])
            or e[1] not in ROW_STATES
        ):
            continue
        detail = e[2] if len(e) > 2 and isinstance(e[2], str) else ''
        fact = e[3] if len(e) > 3 and isinstance(e[3], str) else ''
        yield e[0], e[1], detail, fact


def rows_at(record, now):
    """Every row as of `now`: its newest event's state, detail and time (state `pending` and no
    time before its first event), the time of its first event and of its first `ok`."""
    out = {}
    for row_id in ROW_IDS:
        row = {'state': 'pending', 'detail': '', 'at': None, 'first': None, 'firstOk': None}
        for at, state, detail, _ in events(record, row_id):
            if at > now:
                break
            if row['first'] is None:
                row['first'] = at
            if state == 'ok' and row['firstOk'] is None:
                row['firstOk'] = at
            row['state'], row['detail'], row['at'] = state, detail, at
        out[row_id] = row
    return out


def light_state(states):
    """A light from its rows: all na is na; any bad is bad; else any held is held; else every
    live row ok or warn is ok; else working if no row stopped and one has begun; else pending."""
    live = [s for s in states if s != 'na']
    if not live:
        return 'na'
    if 'bad' in states:
        return 'bad'
    if 'held' in states:
        return 'held'
    if all(s in ('ok', 'warn') for s in live):
        return 'ok'
    if 'stop' not in states and any(s in ('active', 'ok', 'warn') for s in live):
        return 'active'
    return 'pending'


def light_fact(record, light, state, now):
    """The short caption under a light: the newest captioned event of its rows in the light's
    state (a green light counts warn too). Without one: Failed, Held or Not needed."""
    best = None
    for row_id in LIGHT_ROWS[light]:
        for at, event_state, _, fact in events(record, row_id):
            if at > now or not fact:
                continue
            same = event_state in ('ok', 'warn') if state == 'ok' else event_state == state
            if same and (best is None or at >= best[0]):
                best = (at, fact)
    if best:
        return best[1]
    return {'bad': 'Failed', 'held': 'Held', 'na': 'Not needed'}.get(state, '')


def lights_at(record, rows, now):
    """The six lights as of `now`. After a red row, a light that would be working falls back to
    pending: the steps after the failure never run."""
    lights = []
    for light in LIGHTS:
        mine = [rows[r] for r in LIGHT_ROWS[light]]
        states = [r['state'] for r in mine]
        state = light_state(states)
        times = [r['at'] for r in mine if r['at'] is not None]
        firsts = [r['first'] for r in mine if r['first'] is not None]
        lights.append(
            {
                'id': light,
                'state': state,
                'note': state == 'ok' and 'warn' in states,
                'since': min(firsts) if firsts else None,
                'at': max(times) if times else None,
                'fact': '',
            }
        )
    if any(rows[r]['state'] == 'bad' for r in ROW_IDS):
        for light in lights:
            if light['state'] == 'active':
                light['state'] = 'pending'
    for light in lights:
        light['fact'] = light_fact(record, light['id'], light['state'], now)
    return lights


def card_kind(kind, lights):
    """The record's kind, until its lights end it: failed, held, or done (restored)."""
    states = [light['state'] for light in lights]
    live = [s for s in states if s != 'na']
    if kind in LIVE_KINDS:
        if 'bad' in states:
            return 'failed'
        if 'held' in states:
            return 'held'
        if all(s == 'ok' for s in live):
            return 'restored' if kind == 'restoring' else 'done'
    elif kind == 'checking' and all(s == 'ok' for s in live):
        return 'ready'
    return kind


# -- the payload --------------------------------------------------------------------------------


def first_row(rows, state):
    """The first row, in catalog order, in `state`."""
    for row_id in ROW_IDS:
        if rows[row_id]['state'] == state:
            return row_id
    return None


def downtime(record, now):
    """The switch time of a done or restored attempt: the number in the `done` row's first
    captioned ok event ("Switched in 45.9 s"). None when unknown or not above zero."""
    for at, state, _, fact in events(record, 'done'):
        if at > now:
            break
        found = SWITCHED_IN.fullmatch(fact) if state == 'ok' else None
        if found:
            seconds = float(found.group(1))
            return seconds if seconds > 0 else None
    return None


def log_entries(record, now):
    """The log at `now`: [(at, title, text)], oldest first, entries at or before it."""
    found = record.get('log')
    out = []
    for e in found if isinstance(found, (list, tuple)) else ():
        if (
            isinstance(e, (list, tuple))
            and len(e) >= 2
            and finite(e[0])
            and isinstance(e[1], str)
            and e[1]
        ):
            out.append((e[0], e[1], e[2] if len(e) > 2 and isinstance(e[2], str) else ''))
    return [e for e in out if e[0] <= now]


def now_line(kind, record, rows, lights, now, clock, names):
    """The one line under the lights: {'text', 'sub'}."""
    if kind in LIVE_KINDS:
        row_id = first_row(rows, 'active')
        if row_id:
            return {'text': rows[row_id]['detail'], 'sub': f'Step {STEP[row_id]} of 10'}
        row_id = first_row(rows, 'pending')
        if row_id:
            return {'text': NEXT_STEP, 'sub': f'Step {STEP[row_id]} of 10'}
        return {'text': '', 'sub': f'Step {STEP[ROW_IDS[0]]} of 10'}
    if kind == 'held':
        row_id = first_row(rows, 'held') or 'budget'
        return {'text': rows[row_id]['detail'], 'sub': 'Nothing changed.'}
    if kind == 'failed':
        row_id = first_row(rows, 'bad')
        sub = ''
        if isinstance(record.get('restoreTo'), str) and record['restoreTo']:
            sub = f'Going back to {names(record["restoreTo"])} when safe.'
        return {'text': rows[row_id]['detail'] if row_id else '', 'sub': sub}
    if kind in ('done', 'restored'):
        return {'text': rows['done']['detail'], 'sub': ''}
    if kind == 'checking':
        return {'text': '', 'sub': ''}
    # ready, notready: the newest log entry since this run began, with its time
    started = number(record.get('startedAt'))
    entries = log_entries(record, now)
    newest = None
    for index, (at, title, text) in enumerate(entries):
        if started is None or at >= started - 1:
            newest = (index, at, title, text)
    if newest is None:
        return {'text': '', 'sub': ''}
    index, at, title, text = newest
    since = number(record.get('readySince'))
    if kind == 'ready' and title.endswith(' is serving') and since is not None and at < since - 1:
        # From before this serving stretch: the card's title and "Serving since" say it now
        # (Oct 30: "Qwen 3.5 35B A3B is serving at 10:19:30 PM" sat under "Serving since 7:37 AM").
        return {'text': '', 'sub': ''}
    # the first entry opens the story ("GPT-OSS 20B is serving"); the rest say when
    return {'text': title if index == 0 else f'{title} at {clock(at, True)}', 'sub': text}


def prior_view(record, kind):
    """Why the pick was abandoned, for the restore that follows it."""
    prior = record.get('prior')
    if kind not in ('restoring', 'restored') or not isinstance(prior, dict):
        return None
    text = prior.get('text')
    if not isinstance(text, str) or not text:
        return None
    return {
        'model': prior['model'] if isinstance(prior.get('model'), str) and prior['model'] else None,
        'stage': prior['stage'] if prior.get('stage') in LIGHTS else None,
        'code': prior['code'] if isinstance(prior.get('code'), str) and prior['code'] else None,
        'text': text,
    }


def text_or_none(value):
    return value if isinstance(value, str) and value else None


def payload(record, now, clock=None, names=None):
    """The `switchReadout` payload for `record` at `now`, or None for a record of an unknown
    kind. Pure: the same record and instant give the same payload."""
    clock = clock or local_clock
    names = names or default_names
    base = record.get('kind') if isinstance(record, dict) else None
    if (base not in LIVE_KINDS and base not in STEADY_KINDS) or not finite(now):
        return None
    rows = rows_at(record, now)
    lights = lights_at(record, rows, now)
    kind = card_kind(base, lights)
    switching = kind in LIVE_KINDS or kind in ('held', 'failed', 'done', 'restored')
    ended = None
    if kind in ('done', 'restored'):
        ended = rows['done']['firstOk']
    elif kind == 'failed':
        ended = rows[first_row(rows, 'bad')]['at']
    elif kind == 'held':
        ended = rows[first_row(rows, 'held') or 'budget']['at']
    estimate = number(record.get('estimateSeconds'))
    attempt = record.get('attempt')
    entries = log_entries(record, now)[-LOG_MAX:]
    if kind == 'ready':
        # a record that began as `checking` is ready when its `done` row first turned ok
        since = rows['done']['firstOk'] if base == 'checking' else record.get('readySince')
    else:
        since = None
    return {
        'kind': kind,
        'at': now,
        'id': text_or_none(record.get('id')),
        'attempt': attempt if finite(attempt) and attempt >= 1 else 1,
        'from': text_or_none(record.get('from')) if switching else None,
        'to': text_or_none(record.get('to')),
        'by': record.get('by') if switching and record.get('by') in BY else None,
        'byText': text_or_none(record.get('byText')) if switching else None,
        'startedAt': number(record.get('startedAt')) if switching else None,
        'endedAt': ended,
        'estimateSeconds': estimate if switching and estimate and estimate > 0 else None,
        'downtimeSeconds': downtime(record, now) if kind in ('done', 'restored') else None,
        'nextTryAt': number(record.get('nextTryAt')) if kind == 'held' else None,
        'lastReadyAt': number(record.get('lastReadyAt')) if kind == 'notready' else None,
        'readySince': number(since),
        'notEarningSince': number(record.get('notEarningSince')) if switching else None,
        'stages': lights,
        'rows': [
            {
                'id': row_id,
                'step': STEP[row_id],
                'state': rows[row_id]['state'],
                'at': rows[row_id]['at'],
                'detail': rows[row_id]['detail'],
            }
            for row_id in ROW_IDS
        ],
        'now': now_line(kind, record, rows, lights, now, clock, names),
        'prior': prior_view(record, kind),
        'log': [{'at': at, 'title': title, 'text': text} for at, title, text in entries],
    }


# -- the steady answer --------------------------------------------------------------------------

# The card each link of the readiness chain gives when it is the first to fail (spec section 4).
# trust, closed, unverified and not-loaded are Not ready only once Darkbloom is done starting
# (steady_verdict): a model that is still loading is not an outage.
LINK_KIND = {
    'stale': 'checking',
    'identity': 'checking',
    'busy': 'checking',
    'clearing': 'checking',
    'no-sample': 'checking',
    'trust': 'notready',
    'closed': 'notready',
    'unverified': 'notready',
    'not-loaded': 'notready',
    'partial': 'ready',
    'counting': 'ready',
}
# BloomGauge's own warm-up check runs shortly after it opens; until then "not checked" is not news
SETTLE_SECONDS = 60
STEADY_ID = 'steady'


def loading(raw):
    """Darkbloom is loading its models: the startup preload, or a load in progress."""
    return preloading(raw) or raw.get('load_transition_active') is True


def steady_verdict(inputs, now):
    """The steady card the readings give: {'link', 'kind', 'loading'}, or None when there is none
    (3+ models offered and no pick). `inputs`: raw (daemon-state), proof (the warm-up record),
    verified (this Mac matched the roster), pending (a switch is pending), authorized (False
    while the network has not cleared the session), settling (BloomGauge just opened)."""
    raw = inputs.get('raw') if isinstance(inputs.get('raw'), dict) else {}
    proof = inputs.get('proof') if isinstance(inputs.get('proof'), dict) else {}
    link = readiness_link(
        raw,
        proof,
        now,
        bool(inputs.get('verified')),
        bool(inputs.get('pending')),
        inputs.get('authorized'),
    )
    if link == 'choose':
        return None
    kind = LINK_KIND.get(link, 'checking')
    starting = loading(raw)
    if kind == 'notready' and (starting or (link == 'unverified' and inputs.get('settling'))):
        kind = 'checking'
    reason = steady_reason(raw) if kind == 'notready' else kind if kind == 'ready' else None
    return {'link': link, 'kind': kind, 'loading': starting, 'reason': reason}


def steady_reason(raw):
    """Why a Not ready card is not ready, as its lights say it: Darkbloom admits no work, the
    model is not in memory, the network does not accept this Mac, else the warm-up check has
    not passed. (The chain stops at its first failing link, which can be a later cause.)"""
    selected = members(selection_key(raw.get('advertised_models')))
    warm = raw.get('warm_models')
    trust = raw.get('trust') if isinstance(raw.get('trust'), dict) else {}
    if admission_closed(raw):
        return 'closed'
    if isinstance(warm, list) and not any(m in warm for m in selected):
        return 'not-loaded'
    if trust.get('status') != 'online':
        return 'trust'
    return 'unverified'


def load_reason(raw, selected, clock):
    """Why a model is not in memory, from Darkbloom's own refusal: "Reload refused at 5:25:05 PM:
    13.5 GB free, needs 18.0 GB". "Not in memory" when it gave none."""
    errors = load_errors(raw)
    failure = raw.get('last_model_load_error')
    error = next((errors[m] for m in selected if m in errors), None)
    if error is None:
        return 'Not in memory'
    when = ''
    if isinstance(failure, dict) and failure.get('model') in selected and finite(failure.get('at')):
        when = f' at {clock(failure["at"], True)}'
    if error['memory'] and error['freeGB'] is not None and error['needGB'] is not None:
        return (
            f'Reload refused{when}: {error["freeGB"]:.1f} GB free, needs {error["needGB"]:.1f} GB'
        )
    return f'Reload refused{when}: not enough memory' if error['memory'] else f'Reload failed{when}'


def steady_rows(inputs, now, verdict, clock, names):
    """The eleven rows of a steady card, one event each, from the same readings the readiness chain
    reads. A row with no reading yet has no event: it stays pending, never red or green. Check
    and the roster step are not needed when nothing is switching; a checking card shows no red
    and no gold."""
    raw = inputs.get('raw') if isinstance(inputs.get('raw'), dict) else {}
    proof = inputs.get('proof') if isinstance(inputs.get('proof'), dict) else {}
    link, kind = verdict['link'], verdict['kind']
    rows = {}
    if not state_fresh(raw, now):
        return rows
    stamp = min(raw['written_at'], now)

    def put(row_id, state, detail='', fact='', at=None):
        rows[row_id] = [[stamp if at is None else min(at, now), state, detail, fact]]

    put('req', 'na', 'No switch running')
    for row_id in ('pre', 'purge', 'cmd'):
        put(row_id, 'na')
    put('budget', 'na', '', 'No switch')
    started = raw.get('started_at')
    if link != 'identity' and finite(started) and type(raw.get('pid')) is int and raw['pid'] > 0:
        put('sess', 'ok', f'Running since {clock(started, True)}', 'Running', at=started)
    if link == 'stale':
        return rows  # the pick or the readings are not in yet: nothing more is known
    selected = members(selection_key(raw.get('advertised_models')))
    if admission_closed(raw):
        put('sess', 'bad', 'Darkbloom is not admitting work', 'Not admitting')
    warm = raw.get('warm_models')
    if isinstance(warm, list):
        loaded = [m for m in selected if m in warm]
        if len(loaded) == len(selected):
            put(
                'load',
                'ok',
                f'{names(selection_key(raw.get("advertised_models")))} is loaded',
                'Loaded',
            )
        elif loaded:
            cold = ' + '.join(names(m) for m in selected if m not in warm)
            put('load', 'held', f'{cold} is not loaded', f'{len(loaded)} of {len(selected)}')
        elif not verdict['loading']:
            put('load', 'bad', load_reason(raw, selected, clock), 'Not loaded')
    trust = raw.get('trust') if isinstance(raw.get('trust'), dict) else {}
    if trust.get('status') == 'online':
        put('trust', 'ok', 'Accepted', 'Online')
    elif isinstance(trust.get('status'), str) and trust['status']:
        put('trust', 'pending', 'Not accepted yet', 'Not accepted')
    if 'trust' in rows:
        # the roster step is a switch's; the network clearing a new session is the one wait
        if link == 'clearing':
            put('roster', 'active', 'Waiting for the network')
        else:
            put('roster', 'na')
    verified_at = proof.get('verifiedAt')
    if proof.get('status') == 'warming':
        put('decode', 'active', 'Testing the model')
    elif link in ('unverified', 'not-loaded'):
        # a model that is not in memory cannot be tested; a warm-up not passed is not checked
        put('decode', 'pending', 'Not checked yet', 'Not checked')
    elif link in ('partial', 'no-sample', 'counting') and finite(verified_at):
        put('decode', 'ok', f'Passed at {clock(verified_at, True)}', 'Passed', at=verified_at)
    if link in ('partial', 'counting'):
        put('done', 'ok', 'Counting ready time', 'Counting', at=verified_at)
    elif kind == 'notready':
        last = inputs.get('lastReadyAt')
        text = f'Not earning since {clock(last)}' if finite(last) else 'Not earning'
        put('done', 'bad', text, 'Not earning')
    if kind == 'checking':
        rows = {r: ev for r, ev in rows.items() if ev[0][1] not in ('bad', 'held')}
    return rows


def steady_record(inputs, now, verdict, clock, names):
    """A steady card as a record: the same shape the recorder keeps, so build() derives it with
    the rules of a switch. `inputs` also carry lastReadyAt and the log the steady tracker keeps."""
    raw = inputs.get('raw') if isinstance(inputs.get('raw'), dict) else {}
    proof = inputs.get('proof') if isinstance(inputs.get('proof'), dict) else {}
    kind = verdict['kind']
    link = verdict['link']
    since = proof.get('verifiedAt')
    return {
        'kind': kind,
        'id': STEADY_ID,
        'attempt': 1,
        'to': selection_key(raw.get('advertised_models')) or text_or_none(inputs.get('model')),
        'rows': steady_rows(inputs, now, verdict, clock, names),
        'log': inputs.get('log') or [],
        'lastReadyAt': inputs.get('lastReadyAt'),
        'readySince': since if link in ('partial', 'counting') else None,
    }


def build(record, inputs, now, clock=None, names=None):
    """`switchReadout` at `now`: from the attempt's `record` when there is one, else the steady
    answer from live readings (`inputs`, see steady_verdict), or None when there is no card (3+
    models offered and no pick). `clock(epoch, with_seconds)` writes the times in the text
    (default: this Mac's clock); `names(model)` the display names."""
    clock = clock or local_clock
    names = names or default_names
    if record is None:
        verdict = steady_verdict(inputs or {}, now) if finite(now) else None
        if verdict is None:
            return None
        record = steady_record(inputs or {}, now, verdict, clock, names)
    return payload(record, now, clock, names)


# -- the recorder ---------------------------------------------------------------------------------

FILE = 'switch-readout-v1.json'
SCHEMA = 1
GRACE_SECONDS = 15  # an ended attempt keeps the card this long before the readings may replace it
KEEP_SECONDS = 600  # ...and is dropped this long after it ended (a hold: after its next try)
GAP_SECONDS = 30  # the steady tracker saw the model ready this recently when it stopped being so
# A row that has reached one of these does not go back to working or waiting.
SETTLED = ('ok', 'warn', 'held', 'bad', 'stop', 'na')
# Why the rows after a failure never ran: the light that failed, in "Stopped: the load failed".
STOP_WORDS = {
    'check': 'the check',
    'restart': 'the restart',
    'load': 'the load',
    'network': 'the network check',
    'test': 'the test',
    'earn': 'recording the switch',
}
STALE_SECONDS = 1800  # an attempt that has noted nothing for this long lost its switch
# The rows in the order a switch takes its steps (ROWS is in the order the screens list them).
STEP_ORDER = tuple(sorted(ROW_IDS, key=STEP.get))
# What must be over before a row starts: the steps in front of it. Load, the network check and the
# roster step run side by side once the new session is up; the test waits for the session and not
# for the load (its own request can be what loads the model); the result waits for all of them.
SPINE = ('req', 'pre', 'purge', 'budget', 'cmd', 'sess')
AFTER = {row: SPINE[: SPINE.index(row)] for row in SPINE}
AFTER.update(
    trust=SPINE,
    roster=SPINE,
    load=SPINE,
    decode=SPINE,
    done=SPINE + ('trust', 'roster', 'load', 'decode'),
)
# Optimizer.switch checks memory, power and the readings after the file cache and before the
# restart limit, so the step says so.
BUDGET_CHECK = 'Checking memory and the restart limit'
# The step boundaries Optimizer.switch, verify_started and perform_prewarm report (note).
STEPS = (
    'start',
    'purge-start',
    'purge-done',
    'purge-held',
    'budget-stop',
    'allowed',
    'command-start',
    'command-done',
    'reading',
    'test-sending',
    'test-answered',
    'served',
    'verified',
    'held',
    'failed',
    'restore-start',
    'restore-skipped',
    'finish',
    'next-try',
)
# What a step that must have happened by the time the switch is verified says if the recorder never
# saw it: (state, detail, fact).
SETTLE_DEFAULTS = {
    'req': ('ok', 'Requested', ''),
    'pre': ('ok', 'Pick is valid', ''),
    'purge': ('na', 'Not needed', ''),
    'budget': ('ok', 'Allowed', 'Cleared to go'),
    'cmd': ('ok', 'Restarted Darkbloom', ''),
    'sess': ('ok', 'Darkbloom is running again', 'New session'),
    'trust': ('ok', 'Accepted', ''),
    'roster': ('ok', 'Listed', 'Listed'),
    'load': ('ok', 'Loaded', 'Loaded'),
    'decode': ('ok', 'Answered', 'Verified'),
    'done': ('ok', 'Counting ready time again', 'Switched'),
}
# What went wrong, by the light that failed: the log's title and the prior attempt's sentence.
FAIL_TITLE = {
    'check': 'The switch was stopped',
    'restart': 'Darkbloom did not restart',
    'load': 'Darkbloom could not load it',
    'network': 'The network did not list this Mac',
    'test': 'The test did not pass',
    'earn': 'The switch was not recorded',
}
FAIL_PHRASE = {
    'check': 'was stopped',
    'restart': 'did not start',
    'load': 'did not load',
    'network': 'was not accepted by the network',
    'test': 'did not pass the test',
    'earn': 'was not recorded',
}
# A failed step's row text and caption when the error says nothing a row can hold. The steps that
# only wait on Darkbloom or the network always use these: their errors are long and the same.
FAIL_ROW = {
    'cmd': ('Darkbloom did not restart', 'Failed'),
    'sess': ('No new session before the deadline', 'No session'),
    'trust': ('The network did not accept this Mac', 'Not accepted'),
    'roster': ('The network did not list this Mac', 'Not listed'),
    'load': ('Not loaded in time', 'Not loaded'),
    'decode': ('The test did not pass', 'Failed'),
    'done': ('The switch was not recorded', 'Failed'),
}
WAITS_ONLY = ('sess', 'trust', 'roster')
# Warm-up codes (prewarm.WarmupError) of the test request itself.
TEST_CODES = (
    'warmup-capacity',
    'warmup-transport',
    'warmup-response',
    'warmup-rejected',
    'endpoint-authentication',
    'endpoint-configuration',
    'endpoint-discovery',
    'endpoint-unsafe',
)
# Darkbloom said a load failed, or did not hold every selected model.
LOAD_CODES = ('model-load-error', 'loaded-model-unconfirmed')
LOAD_DEFAULT = {
    'model-load-error': 'Darkbloom reported a load error',
    'loaded-model-unconfirmed': 'Not every model is loaded',
}
CHECK_ROWS = ('pre', 'purge', 'budget')
TESTING = 'Sending the test question'
QUIET = 'Waiting for a quiet moment (12 s idle)'
ROSTER_WAIT = 'Waiting for the network (about 30 s)'
GOING_BACK = 'Going back to the previous model'
# Words that keep their capital in the middle of a sentence.
PROPER = (
    'Darkbloom',
    'BloomGauge',
    'Guardian',
    'Manager',
    'Autopilot',
    'Manual',
    'Mac',
    'macOS',
    'GPT',
    'Gemma',
    'Qwen',
)


def lower_first(text):
    """`text` to follow a colon: its first letter lower case unless it starts a name."""
    word = text.split(' ', 1)[0]
    if (
        not text
        or word.strip(',;:') in PROPER
        or word[1:2].isupper()
        or any(c.isdigit() for c in word)
    ):
        return text
    return text[:1].lower() + text[1:]


def skipped_text(why):
    """Why the file cache was not cleared, in a few words."""
    why = why if isinstance(why, str) else ''
    if 'failed less than two minutes' in why:
        return 'Skipped: last cleanup failed under 2 min ago'
    if 'started less than two minutes' in why:
        return 'Skipped: a cleanup started under 2 min ago'
    if why.startswith('the cleanup failed'):
        return 'Cleanup failed'
    if 'less than two minutes' in why:
        return 'Skipped: cleared under 2 min ago'
    if 'cleanup is off' in why:
        return 'Skipped: automatic cleanup is off'
    why = lower_first(short(why, 60))
    return f'Skipped: {why}' if why else 'Skipped'


def request_text(record, names, demand=None, trigger=None, picked=False):
    """What the first row says: what was asked, and by whom."""
    name = names(record.get('to')) or 'the model'
    by = record.get('by')
    if by == 'bloomgauge':
        return f'Going back to {name}'
    if by == 'you':
        return f'You picked {name}' if picked else f'You picked {name} in Manual'
    if trigger == 'user':
        return 'You asked for a restart'
    if by == 'manager':
        if record.get('attempt', 1) > 1:
            return 'Manager is trying again'
        if demand == 'stall-restart':
            return f'Manager is restarting {name}'
        if demand == 'home':
            return f'Manager is going back to {name}'
        return f'Manager chose {name}'
    return f'Automatic switch to {name}'


def load_failure(raw, target):
    """How the load of `target` failed, from Darkbloom's own refusal: (row detail, caption, the
    figures for the prior attempt's sentence), or None when it said nothing of this session."""
    errors = load_errors(raw) if isinstance(raw, dict) else {}
    error = next((errors[m] for m in members(target) if m in errors), None)
    if error is None:
        return None
    if error['memory'] and error['freeGB'] is not None and error['needGB'] is not None:
        figures = f'{error["freeGB"]:.1f} GB free, needs {error["needGB"]:.1f} GB'
        return f'Not enough memory: {figures}', 'Out of memory', figures
    return ('Not enough memory', 'Out of memory', '') if error['memory'] else None


def stamp(value):
    """A time kept in a record: epoch seconds to the millisecond."""
    return round(value, 3)


def clean_record(value):
    """An attempt's record rebuilt from what is well-formed in `value` (a file may be damaged or
    from another build), or None when it is not a record."""
    if not isinstance(value, dict) or value.get('kind') not in LIVE_KINDS:
        return None
    rows = {}
    for row_id in ROW_IDS:
        found = [list(e) for e in events(value, row_id)]
        if found:
            rows[row_id] = found
    prior = value.get('prior')
    attempt = value.get('attempt')
    return {
        'kind': value['kind'],
        'id': text_or_none(value.get('id')),
        'attempt': int(attempt) if finite(attempt) and attempt >= 1 else 1,
        'from': text_or_none(value.get('from')),
        'to': text_or_none(value.get('to')),
        'by': value['by'] if value.get('by') in BY else None,
        'byText': text_or_none(value.get('byText')),
        'startedAt': number(value.get('startedAt')),
        'estimateSeconds': number(value.get('estimateSeconds')),
        'nextTryAt': number(value.get('nextTryAt')),
        'restoreTo': text_or_none(value.get('restoreTo')),
        'prior': prior_view(dict(value, kind='restoring'), 'restoring') if prior else None,
        'notEarningSince': number(value.get('notEarningSince')),
        'failure': clean_failure(value.get('failure')),
        'rows': rows,
        'log': [list(e) for e in log_entries(value, math.inf)][-LOG_MAX:],
        'closedAt': number(value.get('closedAt')),
        'outcome': value['outcome'] if value.get('outcome') in OUTCOMES else None,
        'touched': number(value.get('touched')),
    }


def clean_failure(value):
    """Why an attempt failed ({'stage', 'code', 'text'}), for the restore that follows it."""
    if not isinstance(value, dict) or not text_or_none(value.get('text')):
        return None
    return {
        'stage': value['stage'] if value.get('stage') in LIGHTS else None,
        'code': text_or_none(value.get('code')),
        'text': value['text'],
    }


def clean_steady(value):
    """The steady tracker's notes rebuilt the same way."""
    value = value if isinstance(value, dict) else {}
    key = value.get('key')
    # [kind, reason, model]: the model is part of the answer, so a new model serving is news
    # (a key from before the model was in it, [kind, reason], still reads)
    key = (
        list(key)
        if isinstance(key, (list, tuple))
        and len(key) in (2, 3)
        and key[0] in ('ready', 'notready')
        and all(isinstance(k, str) or (i == 2 and k is None) for i, k in enumerate(key[1:], 1))
        else None
    )
    return {
        'key': key,
        'seen': number(value.get('seen')),
        'lastReadyAt': number(value.get('lastReadyAt')),
        'log': [list(e) for e in log_entries(value, math.inf)][-LOG_MAX:],
    }


OUTCOMES = ('done', 'restored', 'failed', 'held')


def attempt_end(record):
    """When an attempt ended; None while it runs. One that ended with BloomGauge (an orphan, read
    back from the file) ended with its last note."""
    closed = number(record.get('closedAt'))
    if closed is None and record.get('orphan'):
        return number(record.get('touched'))
    return closed


def keep_until(record):
    """Until when an ended attempt may show: 10 minutes; a hold with a next try until a minute
    after that try was due. A try that begins is a new attempt; one that did not is not what the
    Mac is doing (Nov 4: the card froze on "0:00, next try 3:49 PM" for 8 minutes), so the steady
    answer takes over."""
    end = attempt_end(record)
    if end is None:
        return None
    if record.get('outcome') == 'held' and finite(record.get('nextTryAt')):
        return max(end + GRACE_SECONDS, record['nextTryAt'] + 60)
    return end + KEEP_SECONDS


def steady_entry(verdict, inputs, now, clock, names, was_ready):
    """The log line for a steady card's change: [at, title, text]."""
    raw = inputs.get('raw') if isinstance(inputs.get('raw'), dict) else {}
    proof = inputs.get('proof') if isinstance(inputs.get('proof'), dict) else {}
    model = selection_key(raw.get('advertised_models')) or text_or_none(inputs.get('model'))
    name = names(model) if model else 'The model'
    reason = verdict['reason']
    if reason == 'ready':
        since = proof.get('verifiedAt')
        title = f'{name} is serving'
        text = f'Ready since {clock(since, True)}.' if finite(since) else ''
    elif reason == 'not-loaded':
        selected = members(selection_key(raw.get('advertised_models')))
        title = f'{name} left memory' if was_ready else f'{name} is not loaded'
        text = load_reason(raw, selected, clock) + '.'
    elif reason == 'closed':
        title, text = 'Darkbloom is not admitting work', 'Nothing reopens it by itself.'
    elif reason == 'trust':
        title = 'The network does not accept this Mac'
        text = 'Darkbloom does not report itself online.'
    else:
        title, text = f'{name} is not verified', 'The warm-up check has not passed yet.'
    return [stamp(now), title, text]


class SwitchReadout:
    """The record of the switch that is running (or just ended), the notes on the steady answer,
    and the one view of both that /api/model-control serves.

    Thread-safe: the switch runs on a worker thread and the page polls from the HTTP thread. Every
    recorder call is a pure append that can never raise into or change the flow of the switch:
    it takes only its own lock (nothing else is taken, and no provider command runs, while it is
    held), catches everything, and does nothing when no attempt is open or when the caller is not
    the thread that began it (warm-ups run for passive reasons on other threads). The record is
    kept in `path` at every event (atomic write), so a BloomGauge restart in the middle of a
    switch keeps the card."""

    def __init__(self, path=None, names=None, clock=None, last_ready=None, now=None):
        self.path = pathlib.Path(path) if path else None
        self.names = names or default_names
        self.clock = clock or local_clock
        self._last_ready = (
            last_ready  # () -> epoch seconds of the last counted ready minute, or None
        )
        self._now = now or (lambda: time.time())
        self._lock = threading.Lock()
        self._file_lock = threading.Lock()
        self._seq = 0
        self._written = 0
        self._record = None
        self._owner = None
        self._closed_by = None  # (thread, record) of the attempt that thread just ended
        self._base = None  # GB of GPU memory at the new session's first reading
        self._steady = clean_steady(None)
        self._opened = self._now()
        self._load()

    # -- the file ------------------------------------------------------------------------------

    def _load(self):
        if self.path is None:
            return
        try:
            data = json.loads(self.path.read_text())
            if not isinstance(data, dict) or data.get('v') != SCHEMA:
                return
            record = clean_record(data.get('record'))
            if record is not None and record['closedAt'] is None:
                record['orphan'] = True  # its switch ended with the BloomGauge that ran it
            self._record = record
            self._steady = clean_steady(data.get('steady'))
        except Exception:  # a damaged file is no reason to start without the app
            log.debug('The switch readout file was not readable; starting without it')

    def _save(self):
        """The record and the steady notes, written to the file atomically (a temporary file,
        then renamed over it). Never raises."""
        if self.path is None:
            return
        try:
            with self._lock:
                self._seq += 1
                seq = self._seq
                data = json.dumps(
                    {'v': SCHEMA, 'record': self._record, 'steady': self._steady},
                    allow_nan=False,
                    separators=(',', ':'),
                ).encode()
            with self._file_lock:
                if seq < self._written:
                    return  # a newer write has landed
                temporary = None
                try:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    handle, temporary = tempfile.mkstemp(
                        prefix='.switch-readout-', dir=self.path.parent
                    )
                    with os.fdopen(handle, 'wb') as out:
                        out.write(data)
                    os.replace(temporary, self.path)
                    temporary = None
                    self._written = seq
                finally:
                    if temporary is not None:
                        try:
                            os.unlink(temporary)
                        except OSError:
                            pass
        except Exception:
            log.debug('The switch readout could not be saved', exc_info=True)

    # -- the recorder ----------------------------------------------------------------------------

    def _time(self, at):
        return stamp(at if finite(at) else self._now())

    def _mine(self):
        """The open attempt, if this thread is the one running it. Under the lock. An attempt that
        has noted nothing for STALE_SECONDS lost its switch: it is nobody's any more."""
        record = self._record
        if record is None or record.get('closedAt') is not None:
            return None
        if self._owner != threading.get_ident():
            return None
        touched = record.get('touched')
        if finite(touched) and self._now() - touched > STALE_SECONDS:
            return None
        return record

    @staticmethod
    def _state(record, row_id):
        """A row's newest state, None before its first event."""
        found = record['rows'].get(row_id)
        return found[-1][1] if found else None

    @staticmethod
    def _began(record, row_id, detail=None, last=False):
        """When a row first (`last`: last) had an event with this detail, else None."""
        found = [e[0] for e in record['rows'].get(row_id) or () if detail in (None, e[2])]
        return (found[-1] if last else found[0]) if found else None

    @staticmethod
    def _put(record, row_id, state, detail='', fact='', at=0.0):
        """Append an event to a row, under the lock. False when it was not worth keeping: the same
        event twice is kept once, and a row that has settled does not go back to working or
        waiting. A row's times never go back."""
        found = record['rows'].setdefault(row_id, [])
        if found:
            last = found[-1]
            if last[1:] == [state, detail, fact]:
                return False
            if last[1] in SETTLED and state in ('active', 'pending'):
                return False
            at = max(at, last[0])
        found.append([at, state, detail, fact])
        record['touched'] = max(record['touched'] or at, at)
        return True

    @staticmethod
    def _add_log(record, title, text, at):
        """One more entry in the request's log, under the lock; False for the same one twice."""
        if record['log'] and record['log'][-1][1:] == [title, text]:
            return False
        if record['log']:
            at = max(at, record['log'][-1][0])
        record['log'].append([at, title, text])
        del record['log'][:-LOG_MAX]
        record['touched'] = max(record['touched'] or at, at)
        return True

    def _decided(self, record):
        """The attempt has its outcome: a step failed or held it, or the result is recorded."""
        states = [self._state(record, row_id) for row_id in ROW_IDS]
        return 'bad' in states or 'held' in states or self._state(record, 'done') == 'ok'

    def _begin(self, kind, request_id, from_model, to_model, by, by_text, estimate, prior, at):
        """A new attempt on this thread, under the lock. Returns the request id."""
        before = self._record
        steady = self._steady
        continues = before is not None and (
            (request_id and before.get('id') == request_id)
            or (
                kind == 'restoring'
                and before.get('to') == from_model
                and before.get('closedAt') is not None
            )
            or (
                kind == 'switching'
                and before.get('outcome') == 'held'
                and before.get('to') == to_model
                and (keep_until(before) or 0) > at
            )
        )
        key = steady.get('key')
        ongoing = bool(
            key
            and key[0] == 'notready'
            and finite(steady.get('seen'))
            and 0 <= at - steady['seen'] < GAP_SECONDS
        )
        if continues:
            request = before['id']
            attempt = before['attempt'] + 1
            entries = list(before['log'])
            outage = before.get('notEarningSince')
            failure = before.get('failure')
            if prior is None and kind == 'restoring' and isinstance(failure, dict):
                # why the pick was given up: the failure that ended the attempt before this one
                prior = dict(failure, model=before.get('to'))
        else:
            request = text_or_none(request_id) or f'switch-{int(at * 1000)}'
            attempt = 1
            entries = list(steady['log']) if ongoing else []
            outage = steady.get('lastReadyAt') if ongoing else None
        self._record = {
            'kind': kind if kind in LIVE_KINDS else 'switching',
            'id': request,
            'attempt': attempt,
            'from': text_or_none(from_model),
            'to': text_or_none(to_model),
            'by': by if by in BY else None,
            'byText': text_or_none(by_text),
            'startedAt': at,
            'estimateSeconds': number(estimate),
            'nextTryAt': None,
            'restoreTo': None,
            'prior': prior_view({'prior': prior}, 'restoring'),
            'notEarningSince': number(outage),
            'failure': None,
            'rows': {},
            'log': entries[-LOG_MAX:],
            'closedAt': None,
            'outcome': None,
            'touched': at,
        }
        self._owner = threading.get_ident()
        self._closed_by = None
        self._base = None
        return request

    def begin(
        self,
        kind='switching',
        request_id=None,
        from_model=None,
        to_model=None,
        by=None,
        by_text=None,
        estimate=None,
        prior=None,
        at=None,
    ):
        """An attempt begins on this thread. `kind` 'restoring' is the going back after a failed
        load (`prior`: {'model', 'stage', 'code', 'text'}, why; the failure of the attempt before
        it when not given). A held switch tried again, and a restore, continue their request (same
        id, next attempt number, the log so far); anything else is a new request. Returns the
        request id, or None if nothing could be recorded."""
        try:
            at = self._time(at)
            with self._lock:
                request = self._begin(
                    kind, request_id, from_model, to_model, by, by_text, estimate, prior, at
                )
            self._save()
            return request
        except Exception:
            log.debug('The switch readout could not begin an attempt', exc_info=True)
            return None

    def start(
        self,
        request_kind='',
        request_id=None,
        from_model=None,
        to_model=None,
        by=None,
        estimate=None,
        demand=None,
        trigger=None,
        picked=False,
        at=None,
    ):
        """The switch begins on this thread: the attempt, its first row (what was asked, and by
        whom) and the check of the pick under way. `request_kind`, `demand` (the Manager's kind of
        move), `trigger` (who asked for a restart) and `picked` (a pick made under the Manager) are
        Optimizer.switch's own words for the request. Going back after a failed pick (`by`
        'bloomgauge') is a 'restoring' attempt."""
        try:
            at = self._time(at)
            with self._lock:
                self._begin(
                    'restoring' if by == 'bloomgauge' else 'switching',
                    request_id,
                    from_model,
                    to_model,
                    by,
                    None,
                    estimate,
                    None,
                    at,
                )
                record = self._record
                text = request_text(record, self.names, demand, trigger, picked)
                self._put(record, 'req', 'ok', text, '', at)
                self._put(record, 'pre', 'active', 'Checking the pick', '', at)
            self._save()
        except Exception:
            log.debug('The switch readout could not start an attempt', exc_info=True)

    def row(self, row_id, state, detail='', fact='', at=None, next_try=None):
        """A step of the open attempt changed: its row is now `state` (see ROW_STATES) with the
        short `detail` the screens show and the light's `fact` caption ('' for none). The same
        event twice is kept once; a row that has settled does not go back to working or waiting."""
        try:
            if row_id not in STEP or state not in ROW_STATES:
                return
            at = self._time(at)
            detail = detail if isinstance(detail, str) else ''
            fact = fact if isinstance(fact, str) else ''
            with self._lock:
                record = self._mine()
                if record is None or not self._put(record, row_id, state, detail, fact, at):
                    return
                if finite(next_try):
                    record['nextTryAt'] = stamp(next_try)
            self._save()
        except Exception:
            log.debug('The switch readout could not record a step', exc_info=True)

    def log(self, title, text='', at=None):
        """Something BloomGauge saw, for the Log view (request-wide, oldest first)."""
        try:
            if not isinstance(title, str) or not title:
                return
            at = self._time(at)
            text = text if isinstance(text, str) else ''
            with self._lock:
                record = self._mine()
                if record is None or not self._add_log(record, title, text, at):
                    return
            self._save()
        except Exception:
            log.debug('The switch readout could not record a note', exc_info=True)

    def plan_restore(self, model):
        """The open attempt will go back to `model` when it is safe ("Going back to ... when safe")."""
        try:
            with self._lock:
                record = self._mine()
                if record is not None:
                    record['restoreTo'] = text_or_none(model)
            self._save()
        except Exception:
            log.debug('The switch readout could not note the restore', exc_info=True)

    def _fail(self, record, row_id, detail, fact, at, code=None, reason=''):
        """The step `row_id` of `record` failed (under the lock): it is bad, every step that was
        waiting or working is stopped (it never ran), and the failure is kept for the restore that
        may follow. `reason`: what the prior attempt's sentence adds ("19.6 GB free, needs ...")."""
        word = STOP_WORDS[LIGHT_OF[row_id]]
        table = record['rows']
        for other in ROW_IDS:
            last = table[other][-1] if table.get(other) else None
            if other == row_id or (last and last[1] in SETTLED):
                continue
            working = last is not None and last[1] == 'active'
            text = f'Stopped: {word} failed' if working else 'Not reached'
            table.setdefault(other, []).append([max(at, last[0]) if last else at, 'stop', text, ''])
        mine = table.setdefault(row_id, [])
        failed_at = max(at, mine[-1][0]) if mine else at
        mine.append([failed_at, 'bad', detail, fact])
        light = LIGHT_OF[row_id]
        name = self.names(record.get('to')) or 'The model'
        record['failure'] = {
            'stage': light,
            'code': text_or_none(code),
            'text': f'{name} {FAIL_PHRASE[light]}' + (f': {reason}' if reason else ''),
        }
        record['touched'] = max(record['touched'] or at, failed_at)
        return failed_at

    def fail(self, row_id, detail, fact='', at=None, code=None, why=''):
        """The step `row_id` failed: it is bad, and every step that was waiting or working is
        stopped (it never ran). Call it once the step has really failed, after any retries."""
        try:
            if row_id not in STEP:
                return
            at = self._time(at)
            detail = detail if isinstance(detail, str) else ''
            fact = fact if isinstance(fact, str) else ''
            with self._lock:
                record = self._mine()
                if record is None:
                    return
                self._fail(
                    record, row_id, detail, fact, at, code, why if isinstance(why, str) else ''
                )
            self._save()
        except Exception:
            log.debug('The switch readout could not record a failure', exc_info=True)

    def end(self, at=None, next_try=None):
        """The open attempt is over (the switch returned or raised). An attempt whose lights never
        ended (it stopped half way without a failure to show) is dropped: the readings say what
        is true."""
        try:
            at = self._time(at)
            with self._lock:
                record = self._mine()
                if record is None:
                    return
                if finite(next_try):
                    record['nextTryAt'] = stamp(next_try)
                outcome = payload(record, at, self.clock, self.names)
                kind = outcome['kind'] if outcome else None
                if kind in OUTCOMES:
                    record['closedAt'] = at
                    record['outcome'] = kind
                    self._closed_by = (threading.get_ident(), record)
                else:
                    self._record = None
                self._owner = None
            self._save()
        except Exception:
            log.debug('The switch readout could not end an attempt', exc_info=True)

    def set_next_try(self, when, at=None):
        """The attempt this thread just ended held its switch, and the next try is due at `when`
        (the Manager's retry, known once it has recorded the deferral)."""
        try:
            if not finite(when):
                return
            at = self._time(at)
            with self._lock:
                record = self._record
                closed = self._closed_by
                if (
                    record is None
                    or closed is None
                    or closed[1] is not record
                    or closed[0] != threading.get_ident()
                    or record.get('outcome') != 'held'
                    or when <= at
                ):
                    return
                record['nextTryAt'] = stamp(when)
                held = next((r for r in ROW_IDS if self._state(record, r) == 'held'), None)
                if held is not None:
                    last = record['rows'][held][-1]
                    self._put(record, held, 'held', last[2], f'Until {self.clock(when, False)}', at)
            self._save()
        except Exception:
            log.debug('The switch readout could not note the next try', exc_info=True)

    def restore(self, to_model=None, estimate=None, at=None):
        """The failed attempt goes back to `to_model` (the restore command is about to be sent):
        the failed attempt ends as it is, and a 'restoring' attempt of the same request begins
        with its check and its restart limit behind it."""
        try:
            at = self._time(at)
            with self._lock:
                failed = self._mine()
                if failed is None or 'bad' not in [self._state(failed, r) for r in ROW_IDS]:
                    return
                to_model = text_or_none(to_model) or failed.get('restoreTo')
                failed['closedAt'] = at
                failed['outcome'] = 'failed'
                self._begin(
                    'restoring',
                    failed['id'],
                    failed['to'],
                    to_model,
                    'bloomgauge',
                    None,
                    estimate,
                    None,
                    at,
                )
                record = self._record
                name = self.names(to_model) or 'the previous model'
                self._put(record, 'req', 'ok', f'Going back to {name}', '', at)
                self._put(record, 'pre', 'ok', GOING_BACK, '', at)
                self._put(record, 'purge', 'warn', 'Skipped when going back', '', at)
                self._put(record, 'budget', 'ok', 'Allowed', 'Cleared to go', at)
                self._put(record, 'cmd', 'active', 'Restarting Darkbloom', '', at)
                self._add_log(
                    record, f'Going back to {name}', 'The restart limit was checked again.', at
                )
            self._save()
        except Exception:
            log.debug('The switch readout could not note the restore', exc_info=True)

    def running(self):
        """Whether this thread is running an attempt: a cheap question for a caller that would
        rather not gather what it notes when it would be dropped (a warm-up that runs for its own
        reasons, on another thread)."""
        try:
            with self._lock:
                return self._mine() is not None
        except Exception:
            return False

    def record(self):
        """A copy of the current attempt's record, or None (for tests and diagnostics)."""
        with self._lock:
            return copy.deepcopy(self._record)

    # -- the steps Optimizer.switch reports ----------------------------------------------------------

    def note(self, step, at=None, **facts):
        """A step boundary (STEPS) of the switch this thread runs. The caller says only what
        happened, in plain values (times, model ids, texts); the rows, their words and their order
        are here. Never raises; does nothing for a thread that did not begin the attempt (a warm-up
        that runs for its own reasons), and the same step noted twice is kept once."""
        try:
            if step not in STEPS:
                return
            at = self._time(at)
            if step == 'start':
                self.start(at=at, **facts)
            elif step == 'restore-start':
                self.restore(at=at, **facts)
            elif step == 'finish':
                self.end(at)
            elif step == 'next-try':
                self.set_next_try(facts.get('when'), at)
            else:
                handler = getattr(self, '_note_' + step.replace('-', '_'))
                with self._lock:
                    changed = handler(at, **facts)
                if changed:
                    self._save()
        except Exception:
            log.debug('The switch readout could not note a step', exc_info=True)

    @staticmethod
    def _default(record, row_id):
        """(state, detail, fact) of a step that was over without anyone noting it."""
        state, detail, fact = SETTLE_DEFAULTS[row_id]
        if row_id == 'pre' and record.get('kind') == 'restoring':
            detail = GOING_BACK
        return state, detail, fact

    def _settle(self, record, row_id, at):
        """The steps in front of `row_id` that nobody noted are over: say so."""
        changed = False
        for other in AFTER[row_id]:
            if self._state(record, other) in (None, 'pending', 'active'):
                changed |= self._put(record, other, *self._default(record, other), at)
        return changed

    def _opens_budget(self, record, at):
        """The memory, power and readings checks, then the restart limit, come after the cache."""
        return self._put(record, 'budget', 'active', BUDGET_CHECK, '', at)

    def _note_purge_start(self, at, **_):
        record = self._mine()
        if record is None:
            return False
        changed = self._settle(record, 'purge', at)
        return self._put(record, 'purge', 'active', 'Clearing the file cache', '', at) or changed

    def _note_purge_done(self, at, **_):
        record = self._mine()
        if record is None:
            return False
        changed = self._settle(record, 'purge', at)
        began = self._began(record, 'purge', 'Clearing the file cache')
        text = (
            f'Done in {seconds_text(at - began)}' if began is not None and at >= began else 'Done'
        )
        changed |= self._put(record, 'purge', 'ok', text, '', at)
        return self._opens_budget(record, at) or changed

    def _note_purge_held(self, at, why='', needed=True, **_):
        """The cache was not cleared (`why`: Optimizer.purge_skip), or there was nothing to
        clear it for (`needed` False: the same model restarts)."""
        record = self._mine()
        if record is None:
            return False
        changed = self._settle(record, 'purge', at)
        if needed:
            changed |= self._put(record, 'purge', 'warn', skipped_text(why), '', at)
        else:
            changed |= self._put(record, 'purge', 'na', 'Not needed', '', at)
        return self._opens_budget(record, at) or changed

    def _note_allowed(self, at, **_):
        record = self._mine()
        if record is None:
            return False
        changed = self._settle(record, 'budget', at)
        text = 'Allowed (manual picks always are)' if record.get('by') == 'you' else 'Allowed'
        return self._put(record, 'budget', 'ok', text, 'Cleared to go', at) or changed

    def _note_command_start(self, at, live=False, **_):
        """`live`: the move is `darkbloom switch`, which changes the models of the session that
        is running (no restart, no new session)."""
        record = self._mine()
        if record is None:
            return False
        changed = self._settle(record, 'cmd', at)
        if live:
            return self._put(record, 'cmd', 'active', SWITCHING, '', at) or changed
        # a live switch that Darkbloom can't take here becomes a start
        return self._put(record, 'cmd', 'active', 'Restarting Darkbloom', '', at) or changed

    def _note_command_done(self, at, live=False, **_):
        record = self._mine()
        if record is None:
            return False
        if live:
            began = self._began(record, 'cmd', SWITCHING)
            text = (
                f'Switched in {seconds_text(at - began)}'
                if began is not None and at >= began
                else 'Switched models'
            )
            changed = self._put(record, 'cmd', 'ok', text, '', at)
            # the same process and session keep running: nothing restarts, nothing is attested again
            return (
                self._put(record, 'sess', 'na', 'No restart needed', 'Same session', at) or changed
            )
        began = self._began(record, 'cmd', 'Restarting Darkbloom')
        # the whole start command: Darkbloom drains the requests it accepted, then restarts
        text = (
            f'Drained in {seconds_text(at - began)}'
            if began is not None and at >= began
            else 'Restarted Darkbloom'
        )
        changed = self._put(record, 'cmd', 'ok', text, '', at)
        return self._put(record, 'sess', 'active', 'Waiting for the new session', '', at) or changed

    def _note_reading(
        self, at, fresh=False, new=False, trust=None, listed=False, warm=False, gpu=None, **_
    ):
        """One reading of Darkbloom while the new session is verified (verify_started): `new` the
        session after the restart, with the selection; `trust` the network's word on it; `listed`
        this Mac matched the roster; `warm` every selected model loaded; `gpu` GB in use."""
        record = self._mine()
        if record is None or fresh is not True or new is not True or self._decided(record):
            return False
        name = self.names(record['to']) or 'the model'
        changed = self._settle(record, 'sess', at)
        if self._state(record, 'sess') != 'na':  # a live switch has no new session to report
            changed |= self._put(
                record, 'sess', 'ok', 'Darkbloom is running again', 'New session', at
            )
        if self._base is None and finite(gpu):
            self._base = gpu
        if trust != 'online':
            changed |= self._put(record, 'trust', 'active', 'Waiting for the network', '', at)
        else:
            changed |= self._put(record, 'trust', 'ok', 'Accepted', '', at)
            if listed:
                changed |= self._put(record, 'roster', 'ok', 'Listed', 'Listed', at)
                changed |= self._put(record, 'decode', 'active', QUIET, '', at)
            else:
                changed |= self._put(record, 'roster', 'active', ROSTER_WAIT, '', at)
        if not warm:
            return self._put(record, 'load', 'active', f'Loading {name}', '', at) or changed
        # what the model took: GPU memory now, against the new session's first reading
        gained = gpu - self._base if finite(gpu) and finite(self._base) else None
        gb = f'+{gained:.1f} GB' if gained is not None and gained >= 0.1 else ''
        text = f'Loaded ({gb})' if gb else 'Loaded'
        return self._put(record, 'load', 'ok', text, gb or 'Loaded', at) or changed

    def _note_test_sending(self, at, **_):
        record = self._mine()
        if record is None or self._decided(record):
            return False
        changed = self._settle(record, 'decode', at)
        return self._put(record, 'decode', 'active', TESTING, '', at) or changed

    def _note_test_answered(self, at, **_):
        record = self._mine()
        if record is None or self._decided(record):
            return False
        sent = self._began(record, 'decode', TESTING, last=True)
        text = (
            f'Answered in {seconds_text(at - sent)}'
            if sent is not None and at >= sent
            else 'Answered'
        )
        changed = self._put(record, 'decode', 'ok', text, 'Verified', at)
        return self._put(record, 'done', 'active', 'Recording the switch', '', at) or changed

    def _note_served(self, at, **_):
        """Real requests were answered by the new session: the test question is not needed."""
        record = self._mine()
        if record is None or self._decided(record):
            return False
        changed = self._settle(record, 'decode', at)
        changed |= self._put(record, 'decode', 'ok', 'Real requests answered', 'Verified', at)
        return self._put(record, 'done', 'active', 'Recording the switch', '', at) or changed

    def _note_verified(self, at, **_):
        """The switch is verified: every step that must have happened has, and the result counts.
        Also the late proof of a switch that was noted as failed (it served after all)."""
        record = self._mine()
        if record is None or any(self._state(record, r) == 'held' for r in ROW_IDS):
            return False
        late = any(self._state(record, r) in ('bad', 'stop') for r in ROW_IDS)
        changed = False
        for row_id in STEP_ORDER:
            state = self._state(record, row_id)
            if row_id != 'done' and (
                state in (None, 'pending', 'active') or (late and state in ('bad', 'stop'))
            ):
                changed |= self._put(record, row_id, *self._default(record, row_id), at)
        if self._state(record, 'done') != 'ok':
            began = self._began(record, 'cmd')
            took = at - began if began is not None else None
            fact = (
                f'Switched in {seconds_text(took)}' if took is not None and took > 0 else 'Switched'
            )
            changed |= self._put(record, 'done', 'ok', 'Counting ready time again', fact, at)
        name = self.names(record['to']) or 'The model'
        if late:
            record['restoreTo'] = None
            record['failure'] = None
            changed |= self._add_log(record, f'{name} is serving', 'Verified after a delay.', at)
        elif record.get('kind') == 'restoring':
            changed |= self._add_log(record, f'{name} verified', 'Result: recovered.', at)
        return changed

    def _hold(self, record, row_id, detail, fact, at):
        """Hold the switch at `row_id` (under the lock): nothing changed, the model that serves
        keeps serving, and the steps after it never start."""
        changed = self._settle(record, row_id, at)
        changed |= self._put(record, row_id, 'held', detail, fact, at)
        keeps = self.names(record.get('from')) if record.get('kind') != 'restoring' else ''
        words = {
            'cmd': 'Not sent. Nothing changed',
            'load': f'Not started. {keeps} stays loaded' if keeps else 'Not started',
            'done': f'No switch. {keeps} keeps serving' if keeps else 'No switch',
        }
        for other in STEP_ORDER[STEP_ORDER.index(row_id) + 1 :]:
            if self._state(record, other) in (None, 'pending', 'active'):
                changed |= self._put(
                    record, other, 'pending', words.get(other, 'Not started'), '', at
                )
        return changed

    def _hold_row(self, record):
        """The step the switch was in when it was held: a check, or the restart command that
        Darkbloom took no part in."""
        for row_id in CHECK_ROWS + ('cmd',):
            if self._state(record, row_id) == 'active':
                return row_id
        return 'budget' if self._began(record, 'budget') is not None else 'pre'

    def _note_budget_stop(self, at, why='', **_):
        """The restart limit says not now (Guardian's reason, in its words)."""
        record = self._mine()
        if record is None or self._decided(record):
            return False
        # all of it when it fits ("... in the last hour, its limit. It can again at 5:10 PM"), for
        # the time it gives; else its first sentence
        whole = plain(why).strip().rstrip('.') if isinstance(why, str) else ''
        reason = lower_first(whole if len(whole) <= 140 else sentence(why))
        text = f'Not yet: {reason}' if 0 < len(reason) <= 140 else 'Not yet: the restart limit'
        return self._hold(record, 'budget', text, '', at)

    def _note_held(self, at, why='', **_):
        """The switch was held before it changed anything (work arrived, the Manager's opportunity
        changed, Darkbloom takes no commands): the model that serves keeps serving."""
        record = self._mine()
        if record is None or self._decided(record):
            return False
        return self._hold(
            record, self._hold_row(record), brief(why, 'Kept the current model', 120), '', at
        )

    def _culprit(self, record, stage, code):
        """The row a failure belongs to: by its code when it names a step, else the step the
        switch was in (`stage`: preflight, start, verify)."""
        if code in LOAD_CODES:
            return 'load'
        if code in TEST_CODES:
            return 'decode'
        states = {row_id: self._state(record, row_id) for row_id in ROW_IDS}
        if stage == 'start' or (stage is None and states['cmd'] == 'active'):
            return 'cmd'
        if stage == 'verify' or (stage is None and states['cmd'] in ('ok', 'warn')):
            for row_id in ('sess', 'trust', 'roster', 'load', 'decode', 'done'):
                if states[row_id] not in ('ok', 'warn', 'na'):
                    return row_id
            return 'done'
        for row_id in CHECK_ROWS:
            if states[row_id] not in ('ok', 'warn', 'na'):
                return row_id
        return 'budget'

    def _note_failed(self, at, stage=None, code='', why='', restore=None, figures=None, **_):
        """The switch failed (`stage`: preflight, start, verify; `code`: Optimizer.switch's own
        word for it; `why` its text). `restore`: the model it will go back to when safe.
        `figures`: how Darkbloom's refusal to load put it, "19.6 GB free, needs 27.8 GB"."""
        record = self._mine()
        if record is None or self._decided(record):
            return False
        row_id = self._culprit(record, stage, code)
        light = LIGHT_OF[row_id]
        default, fact = FAIL_ROW.get(row_id, ('The switch was stopped', 'Failed'))
        default = LOAD_DEFAULT.get(code, default) if row_id == 'load' else default
        reason = ''
        if row_id == 'load' and figures is not None:
            detail = f'Not enough memory: {figures}' if figures else 'Not enough memory'
            fact, reason = 'Out of memory', figures
        else:
            detail = default if row_id in WAITS_ONLY else brief(why, default, 120)
        self._settle(record, row_id, at)
        self._fail(record, row_id, detail, fact, at, code, reason)
        asked = re.sub(r' in Manual$', '', (record['rows'].get('req') or [[0, 0, '']])[0][2])
        if asked and not record['log']:
            self._add_log(record, asked, '', record['startedAt'])
        self._add_log(record, FAIL_TITLE[light], f'{detail}.', at)
        if text_or_none(restore):
            record['restoreTo'] = restore
        return True

    def _note_restore_skipped(self, at, code='', why='', **_):
        """The way back that a failure promised was not taken (no safe time, a limit, a change).
        The failure stands without the promise; a way back that had begun fails where it was."""
        record = self._mine()
        if record is None:
            return False
        if self._decided(record):
            # the failure stands, without the promise of a way back
            if not record.get('restoreTo'):
                return False
            del record['restoreTo']
            return True
        if record.get('kind') != 'restoring':
            return False
        return self._note_failed(at, stage=None, code=code, why=why)

    # -- the view --------------------------------------------------------------------------------

    def _current(self, now):
        """A copy of the attempt to show, or None. Under the lock. An attempt that ended is dropped
        10 minutes later."""
        record = self._record
        if record is None:
            return None
        until = keep_until(record)
        touched = record.get('touched')
        lost = (
            record.get('closedAt') is None
            and not record.get('orphan')
            and finite(touched)
            and now - touched > STALE_SECONDS
        )
        if lost or (until is not None and now >= until):
            self._record = None
            self._owner = None
            return None
        return copy.deepcopy(record)

    def _observe(self, verdict, entry, now, model=None):
        """The steady tracker: when the model was last ready, and the log of how the answer
        changed. Under the lock; returns whether anything worth saving changed. The answer is
        per model: another model serving (a switch, a trial, a restart on a new pick) is a new
        entry, never the old model's "is serving" line kept on."""
        steady = self._steady
        changed = False
        if verdict is not None and verdict['kind'] in ('ready', 'notready'):
            key = [verdict['kind'], verdict['reason'], model]
            if verdict['kind'] == 'ready':
                steady['lastReadyAt'] = stamp(now)
            if key != steady['key']:
                if (
                    verdict['kind'] == 'notready'
                    and steady['key']
                    and steady['key'][0] == 'ready'
                    and not (finite(steady['seen']) and 0 <= now - steady['seen'] < GAP_SECONDS)
                ):
                    steady['lastReadyAt'] = None  # nobody was looking when it stopped
                steady['log'].append(entry)
                del steady['log'][:-LOG_MAX]
                steady['key'] = key
                changed = True
        steady['seen'] = stamp(now)
        return changed

    def view(self, inputs, now):
        """`switchReadout` for /api/model-control at `now`, or None when there is no card (or
        nothing could be built: the page then shows nothing from the readout).

        The attempt that is running wins. One that ended keeps the card for 15 s, then lets the
        live readings take over once they disagree (a switch that is done or held while the model
        is no longer ready; a failure once the model serves again), and goes after 10 minutes.
        Without an attempt the card is the steady answer. `inputs`: see steady_verdict, plus
        model (the model to report on when the daemon-state names none)."""
        try:
            return self._view(dict(inputs or {}), now) if finite(now) else None
        except Exception:
            log.debug('The switch readout could not be built', exc_info=True)
            return None

    def _view(self, inputs, now):
        inputs['settling'] = now - self._opened < SETTLE_SECONDS
        verdict = steady_verdict(inputs, now)
        try:
            entry = None
            raw = inputs.get('raw') if isinstance(inputs.get('raw'), dict) else {}
            model = selection_key(raw.get('advertised_models')) or text_or_none(
                inputs.get('model')
            )
            if verdict is not None and verdict['kind'] in ('ready', 'notready'):
                was_ready = bool(self._steady['key'] and self._steady['key'][0] == 'ready')
                entry = steady_entry(verdict, inputs, now, self.clock, self.names, was_ready)
            with self._lock:
                changed = self._observe(verdict, entry, now, model)
                inputs['log'] = [list(e) for e in self._steady['log']]
                inputs['lastReadyAt'] = self._steady['lastReadyAt']
            if changed:
                self._save()
        except Exception:
            log.debug('The switch readout could not note the steady answer', exc_info=True)
        if inputs.get('lastReadyAt') is None and verdict and verdict['kind'] == 'notready':
            inputs['lastReadyAt'] = self.counted_ready()
        with self._lock:
            record = self._current(now)
        if record is not None:
            card = payload(record, now, self.clock, self.names)
            if card is not None and self.keeps(card['kind'], record, verdict, now):
                return card
        return build(None, inputs, now, self.clock, self.names)

    def keeps(self, kind, record, verdict, now):
        """Whether the attempt's card stays over the steady answer."""
        if kind in LIVE_KINDS:
            # an attempt that lost its BloomGauge yields to any answer the readings can give
            return not record.get('orphan') or verdict is None or verdict['kind'] == 'checking'
        end = attempt_end(record)
        if end is None or now - end < GRACE_SECONDS or verdict is None:
            return True
        if kind == 'failed':
            return verdict['kind'] != 'ready'  # it serves again: the failure is history
        # done, restored, held: while the model is ready, or only waits for its first reading
        return verdict['kind'] == 'ready' or verdict['link'] == 'no-sample'

    def counted_ready(self):
        """When the last ready minute ended, from the history: a finite time, or None."""
        try:
            found = self._last_ready() if self._last_ready else None
            return stamp(found) if finite(found) and found > 0 else None
        except Exception:
            log.debug('The last ready time was not readable', exc_info=True)
            return None
