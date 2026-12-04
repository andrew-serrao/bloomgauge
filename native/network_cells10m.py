"""Ten-minute public network data per hardware cell and model, kept 90 days (B33).

network.py fetches Darkbloom's public /v1/stats every minute: every provider with its chip,
memory, status, loaded and advertised models and cumulative request, token and cancellation
counters. Each UTC ten-minute bucket keeps, per cell (chip family and tier, memory GB: the
network_evidence.cell_of cells), loaded model and box type (dedicated: advertises that model
alone), the same figures the research poller kept:

  warm, warm_max        live Macs with the model loaded, summed over the bucket's polls
                        (/ polls = the mean), and the most at one poll
  serving, serving_max  of those, Macs serving a request at the poll (status 'serving')
  macs                  Macs that stayed live with the model loaded at every poll of the window,
                        with counters that only grew; the figures below are theirs
  requests, tokens, cancels   requests served, completion tokens and cancellations received
  zero                  of those Macs, how many served no request
  req_median, req_max   the median (lower) and most requests one of those Macs served
  idle, idle_requests, idle_tokens
                        dedicated Macs advertising this model alone with none loaded
                        (current_model empty) at every poll of the window, and their requests
                        and completion tokens (B44: the public "Macs like yours" file counts
                        them as idle Macs, so its rates and the app's mean the same). Rows
                        written before B44 lack these fields (null when read).

The window runs from the last poll before the bucket (or its first poll) to its last poll and
must be 7-13 minutes long; `seconds` is its length, so req/h per Mac is
requests * 3600 / (macs * seconds). Without such a window (startup, sleep, missed polls) the
per-Mac figures are null and only the counts are kept. A bucket also keeps the network as a
whole (Macs listed, Darkbloom's utilization, capacity, active and queued requests, the
bottleneck model, and requests and tokens from the network totals) and, per model, how many
Macs list it and its list prices (/v1/pricing; the fallback prices for a model without its
own). Per-model capacity (active, queued, warm, routable every 30 s) stays in opt_network.

This Mac's own provider ids are left out, and ids stay in memory only: nothing per provider is
written, and nothing is sent anywhere. The Manager's one switch rule reads it (Oct 6:
excursions.public_checks / window_evidence, the checks of its window).

Storage: table network_cell_10m, one row per UTC hour: hour, buckets (closed ones in it) and
data, the hour's buckets as zlib-compressed JSON. The row is rewritten when each bucket closes
(one INSERT a bucket, on the stats fetch thread). Sizing on Oct 1's network (~220 cell rows a
bucket): ~38 MB per 90 days, where a plain row per cell and bucket needs ~92 MB for the same
fields and ~46 MB for macs and requests alone. retention.py drops hours older than 90 days,
and the oldest hours beyond ~50 MB if Darkbloom's network grows by a third or more.
Buckets are UTC-aligned, so daylight saving time never moves or merges them. The bucket still
open at Quit is not kept. Read with rows() or GET /api/network/cells10m.
"""

import contextlib, json, logging, sqlite3, statistics, threading, time, zlib
from collections import Counter, defaultdict
from history import epoch
from network_evidence import LIVE, cell_of, number

log = logging.getLogger('bloom.network_cells10m')

BUCKET_SECONDS = 600
HOUR_SECONDS = 3600
# The counter window of a bucket: 0.7-1.3 x the bucket, as the research poller (statspipe.py).
MIN_WINDOW, MAX_WINDOW = 420, 780
# The last poll before a bucket starts its window when it is at most this old.
ANCHOR_SECONDS = 180
VERSION = 1
QUERY_MAX_SECONDS = 7 * 86400  # one read (rows(), the endpoint): at most a week
CELL_FIELDS = (
    'cell', 'model', 'dedicated', 'warm', 'warm_max', 'serving', 'serving_max', 'macs',
    'requests', 'zero', 'req_median', 'req_max', 'tokens', 'cancels',
    'idle', 'idle_requests', 'idle_tokens',
)  # fmt: skip
PER_MAC_FIELDS = len(CELL_FIELDS) - 7  # null without a window
MODEL_FIELDS = ('model', 'listed', 'input_price', 'output_price', 'cache_read_price')
BUCKET_FIELDS = (
    'at', 'polls', 'seconds', 'providers', 'utilization', 'warm_utilization', 'capacity_tps',
    'active', 'queued', 'bottleneck', 'requests', 'prompt_tokens', 'completion_tokens',
)  # fmt: skip
# Means over a bucket's polls, rounded so the stored JSON stays short.
NETWORK_MEANS = {
    'providers': ('active_providers', 1),
    'utilization': ('utilization', 4),
    'warm_utilization': ('warm_utilization', 4),
    'capacity_tps': ('capacity_tps', 0),
    'active': ('active_requests', 1),
    'queued': ('queued_requests', 1),
}
TOTALS = ('total_requests', 'total_prompt_tokens', 'total_completion_tokens')


def compact(providers, mine=frozenset()):
    """id -> (live, serving, model, advertised, cell, requests, tokens, cancels), this Mac's
    own ids left out. In memory only."""
    snap = {}
    for p in providers:
        if not isinstance(p, dict):
            continue
        pid = p.get('id')
        if not isinstance(pid, str) or pid in mine:
            continue
        status, model, models = p.get('status'), p.get('current_model'), p.get('models')
        snap[pid] = (
            status in LIVE,
            status == 'serving',
            model if isinstance(model, str) else '',
            tuple(sorted(m for m in models if isinstance(m, str)))
            if isinstance(models, list)
            else (),
            cell_of(p.get('chip_family'), p.get('chip_tier'), p.get('memory_gb')),
            number(p.get('requests_served')),
            number(p.get('tokens_generated')),
            number(p.get('cancellations_received')),
        )
    return snap


def idle_dedicated(e):
    """No model loaded, one model advertised: an idle dedicated Mac (B44)."""
    return not e[2] and len(e[3]) == 1


def candidates(snap):
    """The providers a window can start from: live, a model loaded (or idle dedicated), known
    hardware, counters."""
    return {
        pid: e
        for pid, e in snap.items()
        if e[0]
        and (e[2] or idle_dedicated(e))
        and e[4]
        and e[5] is not None
        and e[6] is not None
    }


def whole(value):
    """An integral float as an int, so the JSON stays short."""
    return int(value) if isinstance(value, float) and value.is_integer() else value


class Bucket:
    """One ten-minute bucket while it is open (the stats thread only)."""

    def __init__(self, at, anchor_t, anchor, anchor_totals):
        self.at = at
        self.anchor_t, self.anchor, self.anchor_totals = anchor_t, anchor, anchor_totals
        self.broken = set()
        self.polls = 0
        self.counts = defaultdict(lambda: [0, 0, 0, 0])  # key -> warm, warm_max, serving, max
        self.listed = defaultdict(lambda: [0.0, 0])  # model -> sum, polls
        self.means = defaultdict(lambda: [0.0, 0])  # NETWORK_MEANS key -> sum, polls
        self.bottleneck = Counter()
        self.end_t = self.end = self.end_totals = None

    def poll(self, t, snap, prev, stats, totals):
        self.polls += 1
        seen = defaultdict(lambda: [0, 0])
        for live, serving, model, models, cell, *_ in snap.values():
            if live and model and cell:
                key = (cell, model, len(models) == 1)
                seen[key][0] += 1
                seen[key][1] += serving
        for key, (warm, serving) in seen.items():
            c = self.counts[key]
            c[0] += warm
            c[1] = max(c[1], warm)
            c[2] += serving
            c[3] = max(c[3], serving)
        for pid, a in self.anchor.items():
            if pid in self.broken:
                continue
            c, p = snap.get(pid), prev.get(pid)
            if (
                c is None
                or p is None
                or not c[0]
                or c[2:5] != a[2:5]
                or c[5] is None
                or c[6] is None
                or c[5] < p[5]
                or c[6] < p[6]
                or (c[7] is not None and p[7] is not None and c[7] < p[7])
            ):
                self.broken.add(pid)  # went offline, switched, left or restarted (counter reset)
        models = stats.get('models')
        for m in models if isinstance(models, list) else ():
            n = number(m.get('providers')) if isinstance(m, dict) else None
            if n is not None and isinstance(m.get('id'), str):
                self.listed[m['id']][0] += n
                self.listed[m['id']][1] += 1
        util = stats.get('network_utilization')
        util = util if isinstance(util, dict) else {}
        for name, (source, _) in NETWORK_MEANS.items():
            value = number(stats.get(source) if source == 'active_providers' else util.get(source))
            if value is not None:
                self.means[name][0] += value
                self.means[name][1] += 1
        if isinstance(util.get('bottleneck_model'), str):
            self.bottleneck[util['bottleneck_model']] += 1
        self.end_t, self.end, self.end_totals = t, snap, totals

    def entry(self, prices, fallback):
        """The finished bucket as stored: network figures, per-model rows and per-cell rows."""
        seconds = None
        if self.anchor_t is not None and self.end_t is not None:
            if MIN_WINDOW <= self.end_t - self.anchor_t <= MAX_WINDOW:
                seconds = round(self.end_t - self.anchor_t)
        groups = defaultdict(lambda: [[], 0, 0])  # key -> per-Mac requests, tokens, cancels
        idle = defaultdict(lambda: [0, 0, 0])  # key -> idle dedicated Macs, requests, tokens
        if seconds is not None:
            for pid, a in self.anchor.items():
                e = self.end.get(pid)
                if pid in self.broken or e is None:
                    continue
                if idle_dedicated(a):  # idle at every poll (a change of state broke it)
                    i = idle[(a[4], a[3][0], True)]
                    i[0] += 1
                    i[1] += whole(e[5] - a[5])
                    i[2] += whole(e[6] - a[6])
                    continue
                g = groups[(a[4], a[2], len(a[3]) == 1)]
                g[0].append(whole(e[5] - a[5]))
                g[1] += e[6] - a[6]
                if e[7] is not None and a[7] is not None:
                    g[2] += e[7] - a[7]
        cells = []
        keys = set(self.counts) | set(groups) | set(idle)
        for key in sorted(keys, key=lambda k: (k[1], k[0], not k[2])):
            warm, warm_max, serving, serving_max = self.counts.get(key, (0, 0, 0, 0))
            row = [key[0], key[1], int(key[2]), warm, warm_max, serving, serving_max]
            if seconds is None:
                row += [None] * PER_MAC_FIELDS
            else:
                reqs, tokens, cancels = groups.get(key, ([], 0, 0))
                row += [
                    len(reqs),
                    whole(sum(reqs)),
                    sum(1 for r in reqs if r == 0),
                    statistics.median_low(reqs) if reqs else None,
                    max(reqs) if reqs else None,
                    whole(tokens),
                    whole(cancels),
                    *idle.get(key, (0, 0, 0)),
                ]
            cells.append(row)
        models = []
        # A Mac with a window was live with its model at every poll: its key is in counts.
        for m in sorted({k[1] for k in self.counts} | set(self.listed)):
            total, n = self.listed.get(m, (0, 0))
            price = prices.get(m) or fallback or (None, None, None)
            models.append([m, round(total / n, 1) if n else None, *price])
        out = {'at': self.at, 'polls': self.polls, 'seconds': seconds}
        for name, (_, digits) in NETWORK_MEANS.items():
            total, n = self.means.get(name, (0, 0))
            out[name] = whole(round(total / n, digits)) if n else None
        out['bottleneck'] = self.bottleneck.most_common(1)[0][0] if self.bottleneck else None
        start = self.anchor_totals if seconds is not None else None
        end = self.end_totals
        delta = (
            [b - a for a, b in zip(start, end)]
            if start and end and None not in start + end
            else None
        )
        ok = delta is not None and all(d >= 0 for d in delta)
        for name, i in (('requests', 0), ('prompt_tokens', 1), ('completion_tokens', 2)):
            out[name] = whole(delta[i]) if ok else None
        out['cells'], out['models'] = cells, models
        return out


def encode(buckets):
    """An hour's buckets ({at: entry}) as the stored blob."""
    doc = {
        'v': VERSION,
        'cell_fields': list(CELL_FIELDS),
        'model_fields': list(MODEL_FIELDS),
        'buckets': [buckets[at] for at in sorted(buckets)],
    }
    return zlib.compress(json.dumps(doc, separators=(',', ':'), allow_nan=False).encode(), 6)


def decode(blob):
    """The stored blob as {'cell_fields', 'model_fields', 'buckets'}; ValueError when unreadable."""
    try:
        doc = json.loads(zlib.decompress(blob))
    except (zlib.error, TypeError, ValueError) as error:
        raise ValueError('Unreadable ten-minute network row') from error
    if (
        not isinstance(doc, dict)
        or not isinstance(doc.get('v'), int)
        or not isinstance(doc.get('cell_fields'), list)
        or not isinstance(doc.get('model_fields'), list)
        or not isinstance(doc.get('buckets'), list)
    ):
        raise ValueError('Unreadable ten-minute network row')
    return doc


def rows(history, since, until, cell=None, model=None, max_seconds=QUERY_MAX_SECONDS):
    """Closed buckets with since <= at < until, column-oriented: {'bucketFields', 'buckets',
    'modelFields', 'models', 'cellFields', 'cells'}; models and cells start with the bucket's
    `at`. `cell`/`model` keep only those rows. A row that can't be read is skipped (and
    logged); fields a row lacks are null. `history`: the app's History, or a sqlite3
    connection to a copy of its database (analysis), which may pass max_seconds=None."""
    if not (number(since) is not None and number(until) is not None and 0 <= since < until):
        raise ValueError('Choose a valid time range.')
    if max_seconds is not None and until - since > max_seconds:
        raise ValueError('Ask for at most %d days at a time.' % (max_seconds // 86400))
    db = getattr(history, 'db', history)
    with getattr(history, 'lock', None) or contextlib.nullcontext():
        stored = db.execute(
            'SELECT hour,data FROM network_cell_10m WHERE hour>? AND hour<? ORDER BY hour',
            (since - HOUR_SECONDS, until),
        ).fetchall()
    out = {
        'bucketSeconds': BUCKET_SECONDS,
        'since': since,
        'until': until,
        'bucketFields': list(BUCKET_FIELDS),
        'buckets': [],
        'modelFields': ['at', *MODEL_FIELDS],
        'models': [],
        'cellFields': ['at', *CELL_FIELDS],
        'cells': [],
    }
    for hour, blob in stored:
        try:
            doc = decode(blob)
        except ValueError:
            log.warning('Skipped an unreadable ten-minute network row (hour %s)', hour)
            continue
        for b in doc['buckets']:
            at = b.get('at') if isinstance(b, dict) else None
            if number(at) is None or not since <= at < until:
                continue
            out['buckets'].append([b.get(f) for f in BUCKET_FIELDS])
            for r in fields(b.get('models'), doc['model_fields'], MODEL_FIELDS):
                if model is None or r[0] == model:
                    out['models'].append([at] + r)
            for r in fields(b.get('cells'), doc['cell_fields'], CELL_FIELDS):
                if (cell is None or r[0] == cell) and (model is None or r[1] == model):
                    out['cells'].append([at] + r)
    return out


def fields(stored, names, wanted):
    """Stored rows (lists in the order of `names`) as lists in the order of `wanted`: a field
    a row lacks is null, a row of the wrong length is left out."""
    at = {name: i for i, name in enumerate(names)}
    for r in stored if isinstance(stored, list) else ():
        if isinstance(r, list) and len(r) == len(names):
            yield [r[at[f]] if f in at else None for f in wanted]


class NetworkCells10m:
    def __init__(self, history, self_ids=None):
        """self_ids() -> this Mac's provider ids (left out of every figure)."""
        self.h = history
        self.self_ids = self_ids
        self.lock = threading.RLock()
        self.bucket = None  # the open Bucket
        self.prev_t = self.prev = self.prev_totals = None
        self.mine = frozenset()
        self.prices, self.fallback = {}, None
        self.hour, self.hour_buckets = None, {}  # the hour row being filled, {at: entry}
        with history.lock:
            history.db.execute(
                'CREATE TABLE IF NOT EXISTS network_cell_10m('
                'hour INTEGER PRIMARY KEY,buckets INTEGER,data BLOB)'
            )
            history.db.commit()

    def on_network(self, key, data, at):
        """Network.listeners hook: every successful public fetch."""
        if key == 'stats':
            self.observe(data, at)
        elif key == 'pricing':
            self.set_pricing(data)

    def set_pricing(self, data):
        if not isinstance(data, dict) or not isinstance(data.get('prices'), list):
            return
        fields = ('input_price', 'output_price', 'cache_read_price')
        prices = {
            p['model']: tuple(whole(number(p.get(k))) for k in fields)
            for p in data['prices']
            if isinstance(p, dict) and isinstance(p.get('model'), str)
        }
        fallback = tuple(whole(number(data.get('fallback_' + k))) for k in fields)
        with self.lock:
            self.prices = prices
            self.fallback = None if fallback[:2] == (None, None) else fallback

    def _mine(self):
        if self.self_ids is None:
            return frozenset()
        try:
            return frozenset(i for i in self.self_ids() or () if isinstance(i, str) and i)
        except Exception:
            log.debug('Own provider ids unavailable', exc_info=True)
            return self.mine

    def observe(self, stats, at=None):
        """Feed each fresh /v1/stats payload; returns the stored entry when a bucket closes."""
        at = time.time() if at is None else at
        providers = stats.get('providers') if isinstance(stats, dict) else None
        if not isinstance(providers, list):
            return None
        try:
            t = epoch(stats['snapshot_at'])
        except (KeyError, TypeError, ValueError, AttributeError):
            t = at
        if number(t) is None:
            return None
        start = int(t // BUCKET_SECONDS) * BUCKET_SECONDS
        with self.lock:
            if self.prev_t is not None and t <= self.prev_t:
                return None  # the server's cached snapshot, or an older one
            opening = self.bucket is None or self.bucket.at != start
        mine = self._mine() if opening else self.mine  # once a bucket, outside the lock
        snap = compact(providers, mine)
        totals = tuple(number(stats.get(k)) for k in TOTALS)
        closed = None
        with self.lock:
            prev = self.prev
            if opening:
                closed, self.mine = self.bucket, mine
                if self.prev_t is not None and start - ANCHOR_SECONDS <= self.prev_t < start:
                    # The last poll before the bucket starts its window.
                    self.bucket = Bucket(start, self.prev_t, candidates(prev), self.prev_totals)
                else:
                    # First poll after startup or a gap: the window starts here.
                    self.bucket = Bucket(start, t, candidates(snap), totals)
                    prev = snap
            self.bucket.poll(t, snap, prev, stats, totals)
            self.prev_t, self.prev, self.prev_totals = t, snap, totals
            prices, fallback = dict(self.prices), self.fallback
        if closed is None:
            return None
        entry = closed.entry(prices, fallback)
        self._write(entry)
        return entry

    def _write(self, entry):
        """The bucket's hour row, rewritten with every closed bucket of that hour."""
        hour = entry['at'] // HOUR_SECONDS * HOUR_SECONDS
        try:
            if self.hour != hour:
                self.hour, self.hour_buckets = hour, self._stored(hour)
            self.hour_buckets[entry['at']] = entry
            blob = encode(self.hour_buckets)
            with self.h.lock:
                self.h.db.execute(
                    'INSERT OR REPLACE INTO network_cell_10m(hour,buckets,data) VALUES(?,?,?)',
                    (hour, len(self.hour_buckets), blob),
                )
                self.h.db.commit()
        except (sqlite3.Error, ValueError, TypeError):
            log.exception('Could not save ten-minute network data')

    def _stored(self, hour):
        """Buckets already saved for `hour` (before a restart), {at: entry}."""
        with self.h.lock:
            found = self.h.db.execute(
                'SELECT data FROM network_cell_10m WHERE hour=?', (hour,)
            ).fetchone()
        if found is None:
            return {}
        try:
            doc = decode(found[0])
        except ValueError:
            log.warning('Replacing an unreadable ten-minute network row')
            return {}
        if doc['cell_fields'] != list(CELL_FIELDS) or doc['model_fields'] != list(MODEL_FIELDS):
            return {}  # another layout: this hour starts again rather than mixing two
        return {b['at']: b for b in doc['buckets'] if isinstance(b, dict) and 'at' in b}
