"""Expected pay log: each model's expected pay per hour, once a minute, in a small rotating file
(expected-pay.log) next to bloom.log, so a later replay of the Manager's rules (Standard against
Recommended) can use the exact estimate the Mac saw instead of rebuilding it from history.

expected_source.gather calls record() with each fresh snapshot (read at most once a minute, by
whichever engine asks first), so lines come while the Manager runs and stop while it is off. One
JSON line per snapshot, models sorted:

    {"t":1793000040,"m":{"Example-7B":[0.04512,0.0301,0.0677,"own",null,"own",
     [0.0612,0.0333,4.2,0.0451]],"Other-9B":null}}

t is whole seconds since the epoch; each model is [usdPerHour, low, high, tier, factorHours,
source, own] (USD per hour; factorHours is what expected_source.lead reads for a class estimate,
else null; source is the step behind it: own, shared (Macs like yours, paid), class (list price x
demand) or network; own is the own tier's [last 3 hours rate, last day rate, warm hours, last
hour rate (null when the model is not running)], else null), or null when it has no estimate.
source and own came Oct 29 2026 so a replay can see what a first hour or a load spike did to the
own tier; older lines stop at factorHours. The file stays on this Mac: nothing reads it into a
report or a share. It is capped at FILES x MAX_BYTES (about 8 days at ~1 MB a day for ten models).

record() is a one-line hook in code that must not change behavior: it never raises, waits at
most LOCK_WAIT for the lock, and swallows every file error.
"""

import json
import logging
import math
import os
import threading

MAX_BYTES = 2 * 1024 * 1024  # size expected-pay.log reaches before it rotates
FILES = 4  # expected-pay.log and .1 to .3: at most 8 MB
MIN_SECONDS = 50  # a second snapshot inside this is not logged (snapshots come every 60 s)
LOCK_WAIT = 0.2
MODELS_MAX = 32  # expected_source asks for at most 32
NAME = 'expected-pay.log'
POINTS = 300  # buckets history() averages into (a 1 d chart: one every 5 minutes)


class _Auto:
    def __repr__(self):
        return 'AUTO'


# reset(log_dir=AUTO): write next to bloom.log, wherever bloom_log.setup() put it (the app).
AUTO = _Auto()

_lock = threading.Lock()
_dir = AUTO  # None writes nothing; a path pins the folder
_max_bytes = MAX_BYTES
_last = -math.inf  # `now` of the last line written


def reset(log_dir=AUTO, max_bytes=MAX_BYTES):
    """Forget the last line's time and set the folder (tests)."""
    global _dir, _max_bytes, _last
    with _lock:
        _dir, _max_bytes, _last = log_dir, max_bytes, -math.inf


def _directory():
    """The folder of bloom.log (as bloom_events finds it), or the pinned one, or None."""
    if _dir is not AUTO:
        return _dir
    for handler in list(logging.getLogger('bloom').handlers):
        path = getattr(handler, 'baseFilename', None)
        if isinstance(path, str) and os.path.basename(path) == 'bloom.log':
            return os.path.dirname(path)
    return None


def _number(v, places=5):
    if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
        return round(float(v), places)
    return None


def _row(e):
    if not isinstance(e, dict) or _number(e.get('usdPerHour')) is None:
        return None
    tier = e.get('tier') if e.get('tier') in ('own', 'class', 'network') else None
    hours = (e.get('basis') or {}).get('factorHours') if isinstance(e.get('basis'), dict) else None
    return [
        _number(e.get('usdPerHour')),
        _number(e.get('low')),
        _number(e.get('high')),
        tier,
        _number(hours, 2),
        _source(e),
        _own(e),
    ]


def _source(e):
    source = (e.get('basis') or {}).get('source') if isinstance(e.get('basis'), dict) else None
    return source if source in ('own', 'shared', 'class', 'network') else None


def _own(e):
    """The own tier's [last 3 hours rate, last day rate, warm hours, last hour rate], or None for
    another tier."""
    basis = e.get('basis')
    if e.get('tier') != 'own' or not isinstance(basis, dict):
        return None
    return [
        _number(basis.get('lastThreeHours')),
        _number(basis.get('lastDay')),
        _number(basis.get('warmHours'), 2),
        _number(basis.get('lastHour')),
    ]


def line(rows, now):
    """The JSON line for `rows` ({model: estimate or None}) at `now`, or None when there is
    nothing to write."""
    if not isinstance(rows, dict) or not rows or _number(now) is None:
        return None
    models = sorted(m for m in rows if isinstance(m, str) and m)[:MODELS_MAX]
    if not models:
        return None
    body = {'t': int(now), 'm': {m: _row(rows[m]) for m in models}}
    return json.dumps(body, separators=(',', ':'), ensure_ascii=True, allow_nan=False)


def _rotate(path):
    """expected-pay.log -> .1 -> .2 -> .3; the oldest is replaced."""
    for number in range(FILES - 1, 0, -1):
        source = path if number == 1 else '%s.%d' % (path, number - 1)
        try:
            os.replace(source, '%s.%d' % (path, number))
        except OSError:
            pass


def record(rows, now):
    """Append one line for this snapshot, unless one was written under MIN_SECONDS ago. True
    when a line was written. Never raises."""
    global _last
    try:
        if not _lock.acquire(timeout=LOCK_WAIT):
            return False
        try:
            if _number(now) is not None and 0 <= now - _last < MIN_SECONDS:
                return False
            text = line(rows, now)
            folder = _directory()
            if text is None or not folder:
                return False
            if _dir is AUTO:
                if not os.path.isdir(folder):
                    return False  # the app's log folder is gone (data removed): never bring it back
            else:
                os.makedirs(folder, mode=0o700, exist_ok=True)
            path = os.path.join(folder, NAME)
            data = (text + '\n').encode('ascii')
            try:
                size = os.path.getsize(path)
            except OSError:
                size = 0
            if size and size + len(data) > _max_bytes:
                _rotate(path)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NONBLOCK, 0o600)
            try:
                os.write(fd, data)
            finally:
                os.close(fd)
            _last = now
            return True
        finally:
            _lock.release()
    except Exception:
        return False


def _files(folder, start):
    """The log's files oldest first, leaving out any last written before `start`."""
    path = os.path.join(folder, NAME)
    out = []
    for name in ['%s.%d' % (path, n) for n in range(FILES - 1, 0, -1)] + [path]:
        try:
            if os.path.getmtime(name) >= start:
                out.append(name)
        except OSError:
            pass
    return out


def history(start, end, now, points=POINTS):
    """GET /api/expected-pay/history: each model's logged expected pay in cents an hour, averaged
    into at most `points` buckets between `start` and `end`, in the chart's ScoreReport shape
    (lib/model-scores.ts readScores). Every bucket from the first logged one is listed, an empty
    one as a gap; a model with no estimate in a line is not counted there. For show only: nothing
    in the Manager reads this. Never raises."""
    report = {'at': now, 'serving': [], 'models': [], 'history': [], 'since': None, 'step': None}
    try:
        folder = _directory()
        if not folder or not end > start:
            return report
        step = max(60, int(math.ceil((end - start) / max(1, points))))
        report['step'] = step
        sums = {}
        seen = set()
        since = None
        for name in _files(folder, start):
            try:
                with open(name, 'r', encoding='ascii', errors='replace') as handle:
                    for text in handle:
                        try:
                            body = json.loads(text)
                            t = body['t']
                            rows = body['m']
                        except (ValueError, KeyError, TypeError):
                            continue
                        if _number(t) is None or not isinstance(rows, dict):
                            continue
                        if since is None or t < since:
                            since = t
                        if not start <= t <= end:
                            continue
                        cells = sums.setdefault(int((t - start) // step), {})
                        for model, row in rows.items():
                            usd = _number(row[0]) if isinstance(row, list) and row else None
                            if usd is None or not isinstance(model, str):
                                continue
                            seen.add(model)
                            cell = cells.setdefault(model, [0.0, 0])
                            cell[0] += usd * 100
                            cell[1] += 1
            except OSError:
                continue
        report['since'] = since
        report['models'] = [{'id': m, 'blend': None} for m in sorted(seen)]
        # Every bucket from the first logged one on, an empty one included: the chart draws a
        # bucket with no scores as a gap, where the log stopped (Manager off, app closed).
        first = min(sums) if sums else 0
        report['history'] = [
            {
                'at': start + bucket * step,
                'scores': {
                    m: round(c[0] / c[1], 4) for m, c in sorted(sums.get(bucket, {}).items())
                },
            }
            for bucket in range(first, int((end - start) // step) + 1)
        ] if sums else []
    except Exception:
        pass
    return report
