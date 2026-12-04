"""Activity log: every action BloomGauge took on this Mac, newest first, read back from
events.log (bloom_events.py), and the hourly snapshots as CSV. Local only; nothing is sent.

The words for each event are the page's (lib/activity-log.ts); this module only says which
family an event belongs to (the filter), which events are detail (hidden until asked for), and
hands the page the fields the event log's guard already cleaned.
"""

import csv
import io
import math
import threading
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import activity_hours
import bloom_events

# event -> family, in the order the filter lists them.
FAMILIES = (
    ('models', 'Models', ('darkbloom.cmd', 'service.state', 'pick.received', 'pick.done')),
    (
        'manager',
        'Manager',
        (
            'control.request',
            'agent.request',
            'mode.change',
            'manager.decide',
            'manager.weigh',
            'op.step',
            'op.wait',
            'op.blocked',
            'op.timeout',
            'shadow.move',
            'shadow.home',
            'recommend.follow',
            'recommend.move',
            'recommend.release',
            'recommend.change',
            'recommend.hour',
            'standard.veto',
            'advice.call',
            'advice.grade',
            'explore.start',
            'explore.end',
            'move.grade',
            'sense.shadow',
            'sense.model',
            'manager.choice',
            'manager.hold',
        ),
    ),
    ('stalls', 'Stalls', ('stall.step', 'request.watch')),
    ('alerts', 'Alerts', ('alert.sent', 'nomodel.alert', 'nomodel.clear')),
    ('app', 'App and setup', ('setup.step', 'app.action', 'setting.change', 'levels.set')),
    ('estimates', 'Estimates', ('estimate.input', 'estimate.band', 'estimate.shared', 'flag.prompt', 'flag.estgap')),
)
FAMILY_OF = {event: key for key, _, events in FAMILIES for event in events}
# Shown only on request: the long tail behind a line that already says it (what a decision
# weighed, a wait's minute-by-minute count, a request's five-minute watch, an estimate's inputs).
DETAIL = frozenset(
    {
        'manager.weigh',
        'op.wait',
        'request.watch',
        'estimate.input',
        'estimate.band',
        'estimate.shared',
        'shadow.home',
        'shadow.move',
        'recommend.hour',
        'move.grade',
        'sense.shadow',
        'sense.model',
    }
)
KEEP_DAYS = 30
PAGE = 100
PAGE_MAX = 500
EVERY_SECONDS = 15  # how long a read of the log files is reused
CAP = 20000  # events read: a month at a few hundred a day, with room

_lock = threading.Lock()
_cache = {'at': -math.inf, 'path': None, 'events': []}


def all_events(now):
    """Every event in the log and in memory, newest first, each {'at', 'event', 'kind', 'fields',
    'detail'}. Reused for EVERY_SECONDS so a polling page does not re-read the files."""
    path = bloom_events.log_path()
    with _lock:
        if _cache['path'] == path and 0 <= now - _cache['at'] < EVERY_SECONDS:
            return _cache['events']
    raw = bloom_events.report_events(limit=CAP, now=now, cap=CAP, stamped=True)
    low = now - KEEP_DAYS * 86400
    events = [
        {
            'at': item['at'],
            'event': item['event'],
            'kind': FAMILY_OF.get(item['event'], 'app'),
            'fields': item['fields'],
            'detail': item['event'] in DETAIL,
        }
        for item in raw
        if item['at'] >= low
    ]
    with _lock:
        _cache.update(at=now, path=path, events=events)
    return events


def feed(now, kind=None, before=None, limit=PAGE, detail=False, skip=0):
    """GET /api/activity/log: one page of events (newest first) and what each filter holds.
    `before` with `skip`: the page after an event at second `before`, where `skip` of that second's
    events (as this filter lists them) are already shown. Event times are whole seconds and the
    Manager writes several in one, so a page that ends inside a second goes on inside it (Nov 9:
    the rest of that second's events were never listed)."""
    limit = max(1, min(int(limit), PAGE_MAX))
    events = [e for e in all_events(now) if detail or not e['detail']]
    counts = {key: 0 for key, _, _ in FAMILIES}
    for event in events:
        counts[event['kind']] = counts.get(event['kind'], 0) + 1
    shown = [e for e in events if kind in (None, '', 'all') or e['kind'] == kind]
    if before is not None:
        same = [e for e in shown if e['at'] == before][max(0, int(skip)):] if skip else []
        shown = same + [e for e in shown if e['at'] < before]
    page = shown[:limit]
    return {
        'available': True,
        'keepDays': KEEP_DAYS,
        'logging': bool(bloom_events.log_path()),
        'total': len(events),
        'counts': counts,
        'families': [{'key': key, 'label': label} for key, label, _ in FAMILIES],
        'events': [{k: v for k, v in e.items() if k != 'detail'} for e in page],
        'more': len(shown) > len(page),
    }


def zone_of(timezone):
    if not isinstance(timezone, str) or len(timezone) > 100:
        raise ValueError('Invalid timezone')
    try:
        return ZoneInfo(timezone)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError('Invalid timezone') from None


def _csv(header, rows):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator='\n')
    writer.writerow(header)
    writer.writerows(rows)
    return out.getvalue()


def log_csv(now, timezone='UTC'):
    """The whole log (detail included), oldest first: time, family, event and its fields as
    name=value words. Codes and numbers only, as the log holds them."""
    zone = zone_of(timezone)
    events = list(
        reversed(all_events(now))
    )  # oldest first; same-second events in the order written
    rows = [
        [
            datetime.fromtimestamp(e['at'], zone).isoformat(timespec='seconds'),
            e['kind'],
            e['event'],
            ' '.join('%s=%s' % pair for pair in e['fields'].items()),
        ]
        for e in events
    ]
    stamp = datetime.fromtimestamp(now, zone).date().isoformat()
    return {
        'filename': 'BloomGauge-activity-log-' + stamp + '.csv',
        'csv': _csv(['time', 'family', 'event', 'details'], rows),
        'rows': len(rows),
    }


def hours_csv(hours, now, timezone='UTC'):
    """The hourly snapshots as one row per hour and model (an hour with no model once), oldest
    first. `hours` is an ActivityHours."""
    zone = zone_of(timezone)
    data = hours.rows(now - activity_hours.KEEP_SECONDS)
    skip = ('hour', 'built', 'models')
    hour_fields = [f for f in activity_hours.HOUR_FIELDS if f not in skip]
    model_fields = [f for f in activity_hours.MODEL_FIELDS if f not in ('hour',)]
    rows = []
    for hour in data:
        base = [datetime.fromtimestamp(hour['hour'], zone).isoformat(timespec='minutes')] + [
            hour.get(f) for f in hour_fields
        ]
        for model in hour['models'] or [{}]:
            rows.append(base + [model.get(f) for f in model_fields])
    stamp = datetime.fromtimestamp(now, zone).date().isoformat()
    return {
        'filename': 'BloomGauge-hours-' + stamp + '.csv',
        'csv': _csv(
            ['hour'] + hour_fields + [f if f == 'model' else 'model_' + f for f in model_fields],
            rows,
        ),
        'rows': len(data),
    }


def reset():
    """For tests: forget the cached read."""
    with _lock:
        _cache.update(at=-math.inf, path=None, events=[])
