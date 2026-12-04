"""'Macs like yours' (B44, Andrew Oct 1 2026; work/strategy-lab-2026-10-01/NETWORK-VIEW-SPEC.md).

What Macs of this Mac's class (chip family and tier, memory GB: 'M5 Pro|48') get on each model,
from public Darkbloom data only. BK Release's website turns /v1/stats, /v1/models/capacity and
/v1/pricing into one public file per hour (outputs/bloom-storefront/lib/network-view.ts): all
classes and models, dedicated Macs only (one model advertised; idle ones count as 0), the last 7
days hourly, a row only where at least 3 Macs stand behind it, nothing per provider.

The fetch is the same for every Mac, like the update check: GET ENDPOINT with fixed headers, no
query string, no cookie, no ID, no version, no proxy, no redirects. The file is filtered to this
Mac's class here, on the Mac. It is fetched about a quarter past each UTC hour (the site rebuilds
it in the hour's first ten minutes), kept on disk in the app's data folder (CACHE_NAME) and in
memory; a failed fetch (503 until the site's first file, an error, no answer, a bad file) keeps
the last good copy and is tried again an hour later.

The view (GET /api/network/view) is this Mac's class only:
- the exact class row per model, or, when the exact class has too few Macs on it (published, at
  >= 3 Macs, in fewer than CLASS_SHARE of the hours its chip|all row is), the same chip across
  memory sizes ('M5 Pro|all'), flagged; never another chip;
- the models in Darkbloom's catalog that fit this Mac (darkbloom_setup.fits, Darkbloom's own rule:
  size <= RAM - 4 GB, min_ram_gb, M5-only capabilities). Models that don't fit are listed with the
  reason and no numbers;
- $ fields only for models with their own list price in Darkbloom's /v1/pricing (this app's copy):
  never the fallback price. No price: demand only;
- where each hour comes from (Strategy Lab and BK Main, Oct 1): every hour B33's ten-minute table
  (network_cells10m, kept 90 days) stands behind (local_hours' `covered`: >= 30 minutes of
  windows recorded with the idle-Mac fields) comes from B33, computed as the file is (see
  local_hours), from the OTHER Macs only (B33 leaves this Mac out). Such an hour with fewer than
  3 other Macs on the class x model is "too few Macs", left empty as the file leaves its rows out,
  and never filled from the file. Every other hour (older than B33, before it ran, while the app
  was off, from a build without the idle fields, and all of a new install) comes from the file.
  The per-Mac-hour median and zero share need per-Mac hours the app doesn't keep: in B33 hours
  they are the file's for that hour. Each model's `local` list marks the B33 hours (1);
- this Mac's own paid $ and ready seconds per UTC hour per model (metric 7, "How this Mac
  compares": compared only with B33 hours, the class without this Mac), read from its own
  history. They are computed for this page only and never sent;
- a stand-in class (similar_class.py; user JMe, Oct 2): the most similar class with data in the
  file (class_data; similar_class.has_data: a model with >= 50 ten-minute windows), by BK Strategy
  Lab's rule. Per model: this Mac's class shows its own rows (exact / chip|all as before) once it
  has >= 50 windows on the model; under that, the stand-in's rows for the model when the stand-in
  has >= 50 windows on it, labelled per model (each model's `standIn`; `standIn.ownData` says
  whether this Mac's class has data on any model). Stand-in rows come from the file only (B33
  hours stay this chip's) with $ fields scaled by memory bandwidth (similar_class.ratio; the page
  shows a x0.6-1.7 range). No stand-in (a Mac of <= 24 GB, or no allowed class with data): the
  exact / chip|all rows as before.

The metrics themselves (typical day, zero share, pay vs demand, usual demand, the comparison) are
lib/macs-like-yours.ts.

Pay zones (metric 5 for the Model demand card, class_zones): the file's `zones` field, built on the
site from ten-minute windows over the newest 31 days (7 before Oct 16; the file does not say how
many days it holds yet; dedicated Macs, >= 3 per window, idle Macs as 0, list prices):
{class index: {model index: [[windows, $/h] or null x 8]}} in strategylab/payzones.py's
pressure bins (0 / 0.1 / 0.25 / 0.5 / 0.75 / 1 / 1.5 / 2 / open); null: no window in the bin, $/h
null for a model without a list price. The card (lib/pay-zones.ts zoneTable) applies the 12-window
rule and chooses per row between these and its static table. Network rows compare with the static
table's gemma_typical_usd_h, on the same ten-minute-window basis as the bins (Strategy Lab, Oct 1;
not the median of hourly means, which runs 5-75% higher), until the site publishes each class's
median ten-minute gemma $/h (WINDOW_TYPICAL_FIELD). A file without the field changes nothing.

Several models (B51; work/strategy-lab-2026-10-01/MULTI-MODEL-ROW-SPEC.md, user JMe, Oct 2):
the file's MULTI_FIELD, built on the site from ten-minute windows: Macs advertising 2 or more
models, per class x Gemma in the set (yes / no), optionally split by model count ('2' / '3+',
published only when both sides pass): {class index: [{'gemma', 'count', 'windows', 'macs',
'usd_h', 'usd_h_median', 'paid', 'top_model' (model index), 'top_model_share'}]}. Never the exact
model set. The view carries this Mac's exact class's rows (multi_rows; never chip|all, never the
stand-in's: the x0.6-1.7 rule does not apply), only the size of this Mac's own set and whether
Gemma is in it (own_set), and the hours the rows stand on (multi_span) so the page never claims
7 days before the file has them; lib/macs-like-yours.ts picks the row. A file without the field:
`multi` None, nothing new shows.

Loaded Macs only (Andrew, Oct 3: count only Macs that have the model loaded and can serve; BK
Release's file from Oct 3 10:28): each row of the file says how its Macs were counted, 'loaded'
(only Macs with the model loaded, serving without issues; their idle windows count as $0) or
'legacy' (the earlier figures, which also counted Macs advertising the model with nothing loaded,
as $0): hourly.series[].method per slot (loaded from >= 3 loaded Macs), zones_method[class][model],
gemma_typical_method[class] and multi rows' method (loaded from >= 50 windows). The view carries
them as each model's `method` per slot, class_zones' per-class `methods` and `typicalMethod`, and
each multi row's `method`, so the page labels its figures; `loaded_share[class]` (eligible / live
advertising Mac-windows since time.loaded_first_hour, published for classes with >= 3 live Macs)
as `loaded.share` for this Mac's class, its chip at any memory and its stand-in, with
`loaded.firstHour`. B33's own hours follow the same rule (local_hours): only the other Macs with
the model loaded once there are >= 3 of them, else the earlier count, marked the same way, with
`loadedMacs` (other Macs with it loaded per window). A file without these fields: method None,
no share, the page reads as before.

Pooled pay summaries (Andrew, Oct 22): the file's `pooled` field, built on the site from the weekly pay
summaries other Macs send ({schema 1, hardware: {'M5 Pro|33-64': {model: {level, exponent, range,
level_p25, level_p75, senders_min, hours, checked}}}}), is still published but no longer read here
(Oct 26: the Overview row's "shared" figure priced last week's market; see below).

Typical Mac now (Andrew, Oct 26: the Overview row's "shared" figure sat at $0.16 an hour beside this
Mac's $0.044 on Gemma): NetworkView.typical_now reads typical_mac.typical_now from this file's
hourly rows alone, the middle Mac of this Mac's class over the newest day or two, a figure only
where there are enough fresh hours at a similar load. The Overview row shows it in place of the
pooled curve. It is part of the file this app already fetches: no new request.
"""

import contextlib
import copy
import gzip
import io
import json
import logging
import math
import os
import random
import re
import statistics
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import network_cells10m
from demand_baselines import WORTH_EDGES
import similar_class
import typical_mac
import wave_check

log = logging.getLogger('bloom.network_view')

ENDPOINT = 'https://bloomformac.com/api/network/v1'  # BK Release, Oct 1 (app API paths stay here)
# Every Mac sends exactly these, and nothing else of its own (urllib adds Host and Connection).
HEADERS = {
    'Accept': 'application/json',
    'Accept-Encoding': 'gzip',
    'User-Agent': 'BloomGauge-NetworkView/1',
}
TIMEOUT = 30
MAX_COMPRESSED = 16 * 1024 * 1024
MAX_BYTES = 48 * 1024 * 1024
CACHE_NAME = 'network-view-v1.json'
SCHEMA = 1
FETCH_OFFSET = 15 * 60  # seconds past each UTC hour
JITTER = 300  # up to 5 minutes later, so Macs don't all ask at the same second
RETRY_SECONDS = 3600  # after a failure: hourly
MIN_MACS = 3
HOURLY_HOURS = 168
# The exact class needs at least this share of the hours the same chip has across memory sizes
# (chip|all); otherwise the chip|all row is shown, flagged.
CLASS_SHARE = 0.5
FINAL_SECONDS = 900  # a B33 hour is final (cached) this long after it ends
LOCAL_MIN_BUCKETS = 3  # an hour needs >= 30 minutes of ten-minute windows
CAPACITY_FRESH_SECONDS = 300  # the app's own capacity reading counts as "now" this long
VIEW_SECONDS = 60
HOURLY_FIELDS = ('macs', 'req_h', 'req_h_median', 'zero_share', 'usd_h', 'usd_h_next')
OUT_FIELDS = ('macs', 'reqH', 'reqMed', 'zero', 'usdH', 'usdNext')
USD_FIELDS = ('usdH', 'usdNext')
CLASS_RE = re.compile(r'M\d{1,2}( (Pro|Max|Ultra))?\|(\d+|all)')
ZONE_BINS = 8  # metric 5's pressure bins (strategylab/payzones.py BINS, lib/pay-zone-table.ts)
# The bins' lower edges, the last bin open: the file's `zone_edges` must match (null = open end) or
# its zones are not used, since the card reads them on these edges (PAY_ZONE_BIN_EDGES).
ZONE_EDGES = (0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2)
ZONES_STALE_SECONDS = 24 * 3600  # an older file's zones are not used (the card's static table is)
TYPICAL_MODEL = 'gemma-4-26b-qat-4bit'  # the zones' yardstick: the class's usual gemma $/h
# The site's median ten-minute gemma $/h per class (BK Release, Oct 1: `gemma_typical`, published
# from >= 50 windows, first in the 01:00 UTC build): the yardstick for network rows once it stands
# on 48 hours of windows (Strategy Lab; the card's LIVE_TYPICAL_MIN_WINDOWS), else the static table's
# gemma_typical_usd_h. Per class index, a dict keyed by it or a list aligned with `classes`; each
# [windows, $/h], a bare $/h (counted with the class's gemma windows in `zones`) or null. Read only
# when present and valid (window_typical); a missing or malformed field leaves the static yardstick.
WINDOW_TYPICAL_FIELD = 'gemma_typical'
MODEL_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/+-]{0,79}')
# Several models (Strategy Lab spec, Oct 2): the file's rows for Macs advertising >= 2 models. The
# site publishes only rows that pass the floors; these guard them here too.
MULTI_FIELD = 'multi'
MULTI_COUNTS = ('all', '2', '3+')
MULTI_MIN_WINDOWS = 50  # ten-minute windows with >= MIN_MACS Macs, per row
# How a row's Macs were counted (BK Release, Oct 3): only Macs with the model loaded and serving
# without issues, or the earlier figures that also counted Macs advertising it with none loaded.
METHODS = ('loaded', 'legacy')
LOADED_SHARE_FIELD = 'loaded_share'
# Per class and model (BK Release, Oct 3): single-model Macs of the class advertising the model,
# the share of their live windows with it loaded and serving without issues ({class index: {model
# index: share}}; cells under the site's floors left out). The Manager reads it as the chance a
# switch to that model loads here, once the site has counted it for LOAD_CHANCE_MIN_SECONDS
# (time.loaded_model_first_hour; the first hours read high).
LOADED_SHARE_MODEL_FIELD = 'loaded_share_model'
LOAD_CHANCE_MIN_SECONDS = 24 * 3600


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def chip_of(cell):
    """'M5 Pro|48' -> 'M5 Pro'."""
    return cell.rpartition('|')[0]


def fallback_of(cell):
    """'M5 Pro|48' -> 'M5 Pro|all': the same chip across memory sizes (never another chip)."""
    return chip_of(cell) + '|all'


def hour_of(t):
    return int(t // 3600) * 3600


def next_fetch(fetched_at):
    """The first FETCH_OFFSET past a UTC hour after `fetched_at`."""
    return (math.floor((fetched_at - FETCH_OFFSET) / 3600) + 1) * 3600 + FETCH_OFFSET


def parse_time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ')
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc).timestamp()


# -- the request ------------------------------------------------------------------------------


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request():
    """The one request, identical on every Mac: no query, fixed headers, no body."""
    return urllib.request.Request(ENDPOINT, headers=dict(HEADERS), method='GET')


def _transport(req, timeout=TIMEOUT):
    """(status, body bytes or None). Normal system TLS validation, no proxy, no redirects, no
    cookie store. Raises when there is no answer. Never log bodies, headers or raw errors."""
    if req.full_url != ENDPOINT or req.data is not None or req.get_method() != 'GET':
        raise ValueError('Invalid network view request.')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as response:
            raw = response.read(MAX_COMPRESSED + 1)
            if len(raw) > MAX_COMPRESSED:
                raise ValueError('The network view file is too large.')
            if (response.headers.get('Content-Encoding') or '').lower() == 'gzip':
                raw = _gunzip(raw)
            return response.status, raw
    except urllib.error.HTTPError as error:
        code = error.code
        error.close()
        return code, None


def _gunzip(raw):
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as f:
        out = f.read(MAX_BYTES + 1)
    if len(out) > MAX_BYTES:
        raise ValueError('The network view file is too large.')
    return out


# -- the file ---------------------------------------------------------------------------------


def _numbers(values, length):
    """A list of finite numbers or None of `length`, else None."""
    if not isinstance(values, list) or len(values) != length:
        return None
    return [v if finite(v) else None for v in values]


def _methods(values, length):
    """The file's per-slot `method` ('loaded', 'legacy' or null) as a list of `length`, or None
    when it is absent or not such a list (an older file: no label). Anything else reads None."""
    if not isinstance(values, list) or len(values) != length:
        return None
    return [v if v in METHODS else None for v in values]


def method_of(value):
    """'loaded' or 'legacy', else None."""
    return value if value in METHODS else None


def _by_class(field, classes):
    """A per-class field ({class index: value} or a list aligned with `classes`) as {index:
    value}; {} when it is neither."""
    if isinstance(field, list) and len(field) == len(classes):
        return dict(enumerate(field))
    return field if isinstance(field, dict) else {}


def check(blob):
    """The file's structure, checked: True when it can be used. A bad series is skipped later;
    a bad header rejects the whole file (the last good copy stays)."""
    if not isinstance(blob, dict) or blob.get('schema') != SCHEMA:
        return False
    t = blob.get('time')
    classes, models = blob.get('classes'), blob.get('models')
    hourly = blob.get('hourly')
    return (
        isinstance(t, dict)
        and parse_time(t.get('hour_start')) is not None
        and isinstance(t.get('hours'), int)
        and 1 <= t['hours'] <= 24 * 31
        and isinstance(classes, list)
        and all(isinstance(c, str) and CLASS_RE.fullmatch(c) for c in classes)
        and isinstance(models, list)
        and all(isinstance(m, str) and MODEL_RE.fullmatch(m) for m in models)
        and isinstance(hourly, dict)
        and isinstance(hourly.get('series'), list)
        and isinstance(blob.get('network', {}), dict)
    )


def index(blob, chip):
    """The parts of a checked file this view reads, for one chip: {'start', 'hours',
    'generatedAt', 'cells': {(class, model): {hour: {field: value}}}, 'network': {model:
    {hour: (pressure, warm)}}, 'pressureNow': {'at', 'models'} or None, 'zones': {class: {model:
    bins}} (memory-size classes; see class_zones), 'chipClass' / 'chipZones' / 'chipZoneMethods':
    the chip|all class's name, its rows {model: bins} and methods {model: method} (None, {}, {}
    when the file has none), 'multi': {class: rows} or None (multi_rows),
    'zoneMethods' / 'typicalMethods': {class: {model: method}} / {class: method}, 'loadedShare':
    {class: share} (memory sizes and chip|all), 'loadedFirstHour'}. Each hour's row carries the
    file's 'method' for it (None when the file has none). Hours where a class row has fewer than
    MIN_MACS Macs are left out (the site never publishes them; this only guards)."""
    t = blob['time']
    start, hours = parse_time(t['hour_start']), t['hours']
    classes, models = blob['classes'], blob['models']
    want = {i for i, c in enumerate(classes) if chip_of(c) == chip}
    cells = {}
    for s in blob['hourly']['series']:
        if not isinstance(s, dict):
            continue
        c, m, t0 = s.get('c'), s.get('m'), s.get('t0')
        if c not in want or not isinstance(m, int) or not 0 <= m < len(models):
            continue
        if not isinstance(t0, int) or t0 < 0 or not isinstance(s.get('macs'), list):
            continue
        n = len(s['macs'])
        if t0 + n > hours:
            continue
        cols = {f: _numbers(s.get(f), n) for f in HOURLY_FIELDS}
        if cols['macs'] is None or cols['req_h'] is None:
            continue
        methods = _methods(s.get('method'), n)
        rows = {}
        for i in range(n):
            macs = cols['macs'][i]
            if macs is None or macs < MIN_MACS:
                continue
            rows[start + (t0 + i) * 3600] = {
                **{
                    out: (cols[f][i] if cols[f] is not None else None)
                    for f, out in zip(HOURLY_FIELDS, OUT_FIELDS)
                },
                'method': methods[i] if methods else None,
            }
        if rows:
            cells[(classes[c], models[m])] = rows
    network = {}
    net = blob.get('network') or {}
    for s in net.get('series') if isinstance(net.get('series'), list) else ():
        if not isinstance(s, dict):
            continue
        m, t0 = s.get('m'), s.get('t0')
        if not isinstance(m, int) or not 0 <= m < len(models) or not isinstance(t0, int) or t0 < 0:
            continue
        pressure = s.get('pressure')
        if not isinstance(pressure, list) or t0 + len(pressure) > hours:
            continue
        pressure = _numbers(pressure, len(pressure))
        warm = _numbers(s.get('warm'), len(pressure)) or [None] * len(pressure)
        network[models[m]] = {
            start + (t0 + i) * 3600: (pressure[i], warm[i])
            for i in range(len(pressure))
            if pressure[i] is not None or warm[i] is not None
        }
    zones = {}
    # chip|all (the same chip across memory sizes): kept apart from the memory-size classes, which
    # the card compares among themselves. Only the 1.61 same-chip fallback and Analysis read it.
    chip_class, chip_zones, chip_methods = None, {}, {}
    field = blob.get('zones') if _zone_edges_ok(blob.get('zone_edges')) else None
    for ci, by_model in field.items() if isinstance(field, dict) else ():
        c = _position(ci, len(classes))
        if c not in want or not isinstance(by_model, dict):
            continue
        same_chip = not classes[c].rpartition('|')[2].isdigit()
        for mi, bins in by_model.items():
            m = _position(mi, len(models))
            bins = _zone_bins(bins)
            if m is None or bins is None:
                continue
            if same_chip:
                chip_class = classes[c]
                chip_zones[models[m]] = bins
            else:
                zones.setdefault(classes[c], {})[models[m]] = bins
    # zones_tokens (site, Oct 27): the same rows by demand per Mac (WORTH_EDGES), each window priced
    # at its model's own prompt tokens, not the network's. Read only with our edges.
    token_zones, chip_token_zones = {}, {}
    field = blob.get('zones_tokens') if _worth_edges_ok(blob.get('worth_edges')) else None
    for ci, by_model in field.items() if isinstance(field, dict) else ():
        c = _position(ci, len(classes))
        if c not in want or not isinstance(by_model, dict):
            continue
        same_chip = not classes[c].rpartition('|')[2].isdigit()
        for mi, bins in by_model.items():
            m = _position(mi, len(models))
            bins = _zone_bins(bins)
            if m is None or bins is None:
                continue
            if same_chip:
                chip_token_zones[models[m]] = bins
            else:
                token_zones.setdefault(classes[c], {})[models[m]] = bins
    zone_methods = {}
    for ci, by_model in _by_class(blob.get('zones_method'), classes).items():
        c = _position(ci, len(classes))
        if c not in want:
            continue
        same_chip = not classes[c].rpartition('|')[2].isdigit()
        for mi, value in by_model.items() if isinstance(by_model, dict) else ():
            m = _position(mi, len(models))
            if m is not None and method_of(value):
                if same_chip:
                    chip_methods[models[m]] = value
                else:
                    zone_methods.setdefault(classes[c], {})[models[m]] = value
    typicals = {}
    field = blob.get(WINDOW_TYPICAL_FIELD) if WINDOW_TYPICAL_FIELD else None
    if isinstance(field, list) and len(field) == len(classes):
        field = dict(enumerate(field))
    for ci, value in field.items() if isinstance(field, dict) else ():
        c = _position(ci, len(classes))
        found = window_typical(value)
        if c in want and classes[c].rpartition('|')[2].isdigit() and found is not None:
            typicals[classes[c]] = found
    typical_methods = {}
    for ci, value in _by_class(blob.get('gemma_typical_method'), classes).items():
        c = _position(ci, len(classes))
        if c in want and method_of(value):
            typical_methods[classes[c]] = value
    multi = multi_rows(blob, want)
    now = blob.get('pressure_now')
    pressure_now = None
    if isinstance(now, dict) and isinstance(now.get('models'), dict):
        at = parse_time(now.get('at'))
        if at is not None:
            pressure_now = {
                'at': at,
                'models': {
                    m: v for m, v in now['models'].items() if isinstance(m, str) and finite(v)
                },
            }
    return {
        'start': start,
        'hours': hours,
        'generatedAt': parse_time(blob.get('generated_at')),
        'cells': cells,
        'network': network,
        'pressureNow': pressure_now,
        'zones': zones,
        'typicals': typicals,
        'multi': multi,
        'span': multi_span(t),
        'zoneMethods': zone_methods,
        'chipClass': chip_class,
        'chipZones': chip_zones,
        'chipZoneMethods': chip_methods,
        'tokenZones': token_zones,
        'chipTokenZones': chip_token_zones,
        'typicalMethods': typical_methods,
        'loadedShare': loaded_shares(blob, want),
        'loadedFirstHour': parse_hour(t.get('loaded_first_hour')),
        'payEpoch': pay_epoch(blob),
    }


def pay_epoch(blob):
    """When the file's figures began to stand on the pay since a change (its `epoch.at`: the site
    sets one when pay per request moved, e.g. Darkbloom's Oct 25 stop of the tiny-request flood),
    or None. Averages that reach back past it would mix two kinds of pay."""
    e = blob.get('epoch')
    return parse_time(e.get('at')) if isinstance(e, dict) else None


EPOCH_RATIO_MAX = 10  # the site caps its ratios at 5; a larger one is not a measurement


def pay_rebase(blob, cell):
    """What demand_curves needs to put this Mac's pay from before the file's epoch on the pay since:
    {'at', 'models': {model: ratio}, 'default', 'scaleBefore'} or None (no epoch, a bad one, an unknown
    class). 'scaleBefore' is the file's epoch.skip_from (pay already falling, left out of its own
    before figures), else the epoch: only pay from before it is scaled.
    A ratio is the new-to-old pay of a model for the Mac's class (`cell`, 'M5 Pro|48'): its own
    figure for the model, else the same chip's all-sizes class, else the model-wide one. 'default'
    covers a model the file has no figure for: the class's (else chip's, else network's) Gemma
    ratio, since Gemma is what most Macs serve. A value that is not finite, 0 or below, or above
    EPOCH_RATIO_MAX is left out (a 0 would make a model's earlier pay count for nothing, and the
    Manager then favour leaving it; the next source stands in)."""
    e = blob.get('epoch') if isinstance(blob, dict) else None
    at = parse_time(e.get('at')) if isinstance(e, dict) else None
    classes, models = blob.get('classes'), blob.get('models')
    if at is None or not isinstance(cell, str) or not CLASS_RE.fullmatch(cell):
        return None
    if not isinstance(classes, list) or not isinstance(models, list):
        return None

    def ok(v):
        return finite(v) and 0 < v <= EPOCH_RATIO_MAX

    by_class = {}
    for ci, row in _by_class(e.get('ratio'), classes).items():
        c = _position(ci, len(classes))
        if c is None or not isinstance(row, dict):
            continue
        by_class[classes[c]] = {
            models[k]: v for mi, v in row.items() if (k := _position(mi, len(models))) is not None and ok(v)
        }
    wide = {}
    ratio_model = e.get('ratio_model')
    for mi, v in (ratio_model.items() if isinstance(ratio_model, dict) else ()):
        k = _position(mi, len(models))
        if k is not None and ok(v):
            wide[models[k]] = v
    chip = by_class.get(cell.split('|')[0] + '|all', {})
    own = by_class.get(cell, {})
    out = {}
    for m in (m for m in models if isinstance(m, str)):
        for source in (own, chip, wide):
            if m in source:
                out[m] = source[m]
                break
    default = None
    for source in (own, chip, wide):
        if TYPICAL_MODEL in source:
            default = source[TYPICAL_MODEL]
            break
    skip = parse_time(e.get('skip_from'))
    return {'at': at, 'models': out, 'default': default, 'scaleBefore': skip if skip is not None and skip <= at else at}


def loaded_shares(blob, want):
    """LOADED_SHARE_FIELD for the classes at positions `want` (memory sizes and chip|all): {class:
    share}, the share of live Mac-windows of Macs advertising models that counted as loaded (the
    model loaded and serving without issues) since time.loaded_first_hour. The site publishes it
    only for classes with >= MIN_MACS live Macs per window; a missing, malformed or out-of-range
    value is left out (no share known: the page reads as before)."""
    classes = blob['classes']
    out = {}
    for ci, value in _by_class(blob.get(LOADED_SHARE_FIELD), classes).items():
        c = _position(ci, len(classes))
        if c in want and finite(value) and 0 <= value <= 1:
            out[classes[c]] = round(value, 4)
    return out


def share_for(view, cls=None):
    """The loaded share (loaded_shares) of `cls`, by default this Mac's own class, from a built
    view (NetworkView.view); None when unknown (an older file, or a class under MIN_MACS live
    Macs)."""
    if not isinstance(view, dict):
        return None
    loaded = view.get('loaded') if isinstance(view.get('loaded'), dict) else {}
    shares = loaded.get('share') if isinstance(loaded.get('share'), dict) else {}
    value = shares.get(cls if cls is not None else view.get('cell'))
    return value if finite(value) and 0 <= value <= 1 else None


def discount_by_loaded_share(usd, share):
    """A "switch to model X pays $Y" figure counts only Macs with X loaded (Andrew, Oct 3); a Mac
    of the class is loaded and able to serve only `share` of its time (loaded_shares), so what
    switching can be expected to pay is usd x share. None when either is unknown or invalid: the
    caller decides (BK Main's Switch rules), never a silent full figure."""
    if not finite(usd) or usd < 0 or not finite(share) or not 0 <= share <= 1:
        return None
    return usd * share


def model_load_shares(blob):
    """LOADED_SHARE_MODEL_FIELD as {(class, model): share}; a missing, malformed or out-of-range
    value is left out."""
    classes, models = blob.get('classes') or [], blob.get('models') or []
    out = {}
    for ci, row in _by_class(blob.get(LOADED_SHARE_MODEL_FIELD), classes).items():
        c = _position(ci, len(classes))
        if c is None or not isinstance(row, dict):
            continue
        for mi, value in row.items():
            k = _position(mi, len(models))
            if k is not None and finite(value) and 0 <= value <= 1:
                out[(classes[c], models[k])] = round(value, 4)
    return out


def load_chances(blob, cell, models, now, min_seconds=LOAD_CHANCE_MIN_SECONDS):
    """The chance each of `models` loads and serves on a Mac of class `cell` that switches to it
    alone: {model: share}, the class's own share for that model (model_load_shares), once
    time.loaded_model_first_hour is min_seconds old. Never another class's (memory decides what
    loads) and never the class's share across models (loaded_shares): that mixes in models that
    never fit (M1 Max 32 GB: 0.337 overall, gemma near 1, qwen3.6 0), which model_fit already
    leaves out. A model without its own share is left out (no discount)."""
    t = blob.get('time') if isinstance(blob.get('time'), dict) else {}
    first = parse_hour(t.get('loaded_model_first_hour'))
    if first is None or now - first < min_seconds:
        return {}
    shares = model_load_shares(blob)
    return {m: shares[(cell, m)] for m in models if (cell, m) in shares}


def parse_hour(value):
    """An ISO UTC hour as the site writes it ('2026-10-02T20:00:00Z' or '2026-10-02T20:00Z'),
    floored to the hour; None for anything else."""
    at = parse_time(value)
    if at is None and isinstance(value, str):
        try:
            parsed = datetime.strptime(value, '%Y-%m-%dT%H:%MZ')
        except ValueError:
            return None
        at = parsed.replace(tzinfo=timezone.utc).timestamp()
    return None if at is None else hour_of(at)


def multi_span(t):
    """(first, end) of the hours the several-models rows stand on: the file's
    `time.multi_first_hour` (the hour of its oldest several-models window; BK Release, Oct 2) to
    the end of `time.last_hour`, or None. Never `time.first_hour` (several-models collection began
    a day after it) and never `hour_start` (always 7 days back): missing, null or invalid gives
    None, and the page then names no span."""
    first, last = parse_hour(t.get('multi_first_hour')), parse_hour(t.get('last_hour'))
    if first is None or last is None or last < first:
        return None
    return first, last + 3600


def multi_rows(blob, want):
    """MULTI_FIELD for the memory-size classes at positions `want`: {class: [row, ...]} (a class
    without rows is left out), or None when the file has no such field or it isn't an object (an
    older site: nothing new shows). Keys are class indexes ('3'), like `zones`. Rows are checked
    (multi_row); a repeated (gemma, count) keeps the first; '2' and '3+' rows stay only in pairs
    (both sides pass) for the same Gemma flag, as the site publishes them."""
    field = blob.get(MULTI_FIELD)
    if not isinstance(field, dict):
        return None
    classes, models = blob['classes'], blob['models']
    out = {}
    for ci, rows in field.items():
        c = _position(ci, len(classes))
        if c not in want or not classes[c].rpartition('|')[2].isdigit():
            continue
        if not isinstance(rows, list) or classes[c] in out:
            continue
        kept = {}
        for r in rows:
            r = multi_row(r, models)
            if r is not None:
                kept.setdefault((r['gemma'], r['count']), r)
        for gemma in (False, True):
            if not ((gemma, '2') in kept and (gemma, '3+') in kept):
                kept.pop((gemma, '2'), None)
                kept.pop((gemma, '3+'), None)
        if kept:
            out[classes[c]] = [
                kept[k] for k in sorted(kept, key=lambda k: (k[0], MULTI_COUNTS.index(k[1])))
            ]
    return out


def multi_row(r, models):
    """One row of MULTI_FIELD as the view sends it, or None when it is malformed or under the
    spec's floors (>= MIN_MACS Macs per window on average, >= MULTI_MIN_WINDOWS windows). The most
    served model is named only by its index into the file's models (unknown: None)."""
    if not isinstance(r, dict) or not isinstance(r.get('gemma'), bool):
        return None
    count, windows, macs = r.get('count'), r.get('windows'), r.get('macs')
    usd, paid = r.get('usd_h'), r.get('paid')
    if count not in MULTI_COUNTS:
        return None
    if not finite(windows) or windows < MULTI_MIN_WINDOWS or not finite(macs) or macs < MIN_MACS:
        return None
    if not finite(usd) or usd < 0 or not finite(paid) or not 0 <= paid <= 1:
        return None
    median = r.get('usd_h_median')
    top = r.get('top_model')
    top = _position(top, len(models)) if isinstance(top, int) else None
    share = r.get('top_model_share')
    share = share if top is not None and finite(share) and 0 < share <= 1 else None
    return {
        'gemma': r['gemma'],
        'count': count,
        'windows': int(windows),
        'macs': round(macs, 2),
        'usdH': round(usd, 6),
        'usdHMedian': round(median, 6) if finite(median) and median >= 0 else None,
        'paid': round(paid, 4),
        'topModel': models[top] if top is not None else None,
        'topModelShare': None if share is None else round(share, 4),
        'method': method_of(r.get('method')),
    }


def current_models(ctx):
    """The models this Mac advertises now (the view context's currentModels, plus
    currentModel), sorted; [] when unknown."""
    models = ctx.get('currentModels')
    names = set()
    if isinstance(models, (list, tuple, set)):
        names = {m for m in models if isinstance(m, str) and m}
    if isinstance(ctx.get('currentModel'), str) and ctx['currentModel']:
        names.add(ctx['currentModel'])
    return sorted(names)


def own_set(models):
    """{'models': how many models this Mac offers, 'gemma': whether one is a Gemma} from its
    advertised models (the multi rows' grouping: strategylab/multimodel.py's 'gemma' in the id),
    or None when unknown. Only these two facts go into the several-models part, never the list
    (the view's currentModels is for this Mac's own model rows)."""
    if not isinstance(models, (list, tuple, set)):
        return None
    names = {m for m in models if isinstance(m, str) and m}
    if not names:
        return None
    return {'models': len(names), 'gemma': any('gemma' in m.lower() for m in names)}


def _position(key, length):
    """An index into the file's classes or models, from a JSON object key ('3') or a number."""
    if isinstance(key, str) and key.isdigit():
        key = int(key)
    if isinstance(key, int) and not isinstance(key, bool) and 0 <= key < length:
        return key
    return None


def _zone_edges_ok(edges):
    """The file's `zone_edges` are ours (ZONE_EDGES then null or inf for the open end), or absent."""
    if edges is None:
        return True
    if not isinstance(edges, list) or len(edges) != ZONE_BINS + 1:
        return False
    last = edges[-1]
    open_end = last is None or (isinstance(last, float) and math.isinf(last) and last > 0)
    return open_end and all(
        finite(e) and math.isclose(e, want) for e, want in zip(edges, ZONE_EDGES)
    )


def _worth_edges_ok(edges):
    """The file's `worth_edges` are WORTH_EDGES then null for the open end. Required: a file
    without them has no zones_tokens to read."""
    if not isinstance(edges, list) or len(edges) != len(WORTH_EDGES) + 1 or edges[-1] is not None:
        return False
    return all(finite(e) and math.isclose(e, want) for e, want in zip(edges, WORTH_EDGES))


def window_typical(value):
    """One class's median ten-minute gemma $/h from WINDOW_TYPICAL_FIELD as (windows or None,
    $/h): [windows, $/h] or a bare $/h. None unless valid (windows >= 0, $/h > 0, both finite)."""
    windows, usd = value if isinstance(value, list) and len(value) == 2 else (None, value)
    if windows is not None and (not finite(windows) or windows < 0):
        return None
    if not finite(usd) or usd <= 0:
        return None
    return (None if windows is None else int(windows)), round(usd, 6)


def _zone_bins(bins):
    """One class x model row of the `zones` field as ZONE_BINS [windows, $/h or None]; a malformed
    bin is empty ([0, None]). None: not a row of ZONE_BINS, or no bin with both."""
    if not isinstance(bins, list) or len(bins) != ZONE_BINS:
        return None
    out = []
    for b in bins:
        windows, usd = (b[0], b[1]) if isinstance(b, list) and len(b) == 2 else (None, None)
        if not finite(windows) or windows < 0:
            out.append([0, None])
            continue
        out.append([int(windows), round(usd, 6) if finite(usd) and usd >= 0 else None])
    return out if any(w > 0 and u is not None for w, u in out) else None


# -- this Mac's own ten-minute data (B33) ------------------------------------------------------


def _n(value):
    return value if finite(value) else 0


def local_hours(history, chip, since, until, prices):
    """B33's buckets with since <= at < until rolled up to hours the way the public file is built.
    Returns (rows, covered):

    covered  {hour: windows}: the hours B33 stands behind, those with >= LOCAL_MIN_BUCKETS
             ten-minute windows recorded with the idle-Mac fields (B44 layout; hours from an
             older build lack them and stay the file's).
    rows     {(class, model): {hour: {'macs', 'reqH', 'usdH', 'usdNext', 'buckets', 'method',
             'loaded'}}} for the classes of `chip` and chip|all, covered hours only, rows with
             >= MIN_MACS Macs.

    As the file: dedicated Macs only. Loaded Macs only (Andrew, Oct 3; the file's 'loaded'
    method): when at least MIN_MACS other Macs had the model loaded (B33's `macs`: live with it
    loaded at every poll of the window), only they count, their idle windows as 0; method
    'loaded'. Under that, the earlier count (the file's 'legacy'): idle dedicated Macs (one model
    advertised, none loaded) counted as Macs with their requests. `loaded`: the other Macs with it
    loaded per window (mean), so the page can tell an hour with none. req/h = mean over
    Mac-windows; Macs = floor(Mac-windows / windows in the hour), the mean per window (chip|all adds
    the memory sizes); $/h = req/h x
    (the hour's network prompt tokens/request x input price + the class's completion
    tokens/request x output price). B33 leaves this Mac out, so these are the OTHER Macs: an
    hour with fewer than 3 of them is "too few Macs", as a missing row in the file.
    `prices`: {model: (input, output)} in micro-$ per million tokens (Darkbloom's own price
    only); a model without one gets no $."""
    data = network_cells10m.rows(history, since, until, max_seconds=None)
    bf = {f: i for i, f in enumerate(data['bucketFields'])}
    cf = {f: i for i, f in enumerate(data['cellFields'])}
    seconds, layout = {}, set()
    for b in data['buckets']:
        sec = b[bf['seconds']]
        if finite(sec) and sec > 0:
            seconds[b[bf['at']]] = sec
    for r in data['cells']:
        if r[cf['at']] in seconds and finite(r[cf['idle']]):
            layout.add(r[cf['at']])  # a window recorded with the idle-Mac fields
    windows = {}
    for at in layout:
        windows[hour_of(at)] = windows.get(hour_of(at), 0) + 1
    covered = {h: n for h, n in windows.items() if n >= LOCAL_MIN_BUCKETS}
    used = {at for at in layout if hour_of(at) in covered}
    prompt = {}
    for b in data['buckets']:
        at, req, pt = b[bf['at']], b[bf['requests']], b[bf['prompt_tokens']]
        if at in used and finite(req) and finite(pt) and req > 0 and pt >= 0:
            p = prompt.setdefault(hour_of(at), [0.0, 0.0])
            p[0] += pt
            p[1] += req
    ppr = {h: pt / req for h, (pt, req) in prompt.items() if req > 0}
    ppr_default = statistics.median(ppr.values()) if ppr else None
    # (class, model, hour) -> [rate sum, Mac-windows, requests, tokens] counting idle dedicated
    # Macs (legacy), then the same for the Macs with the model loaded only
    acc = {}
    model_ct = {}  # (model, hour) -> [tokens, requests] over every class
    for r in data['cells']:
        at, cell, model = r[cf['at']], r[cf['cell']], r[cf['model']]
        if at not in used or r[cf['dedicated']] != 1:
            continue
        obs = _n(r[cf['macs']]) + _n(r[cf['idle']])
        req = _n(r[cf['requests']]) + _n(r[cf['idle_requests']])
        tok = _n(r[cf['tokens']]) + _n(r[cf['idle_tokens']])
        if obs <= 0:
            continue
        h = hour_of(at)
        t = model_ct.setdefault((model, h), [0.0, 0.0])
        t[0] += tok
        t[1] += req
        if not isinstance(cell, str) or chip_of(cell) != chip:
            continue
        warm = _n(r[cf['macs']])
        warm_req, warm_tok = _n(r[cf['requests']]), _n(r[cf['tokens']])
        for cls in (cell, fallback_of(cell)):
            a = acc.setdefault((cls, model, h), [0.0, 0, 0.0, 0.0, 0.0, 0, 0.0, 0.0])
            a[0] += req * 3600 / seconds[at]
            a[1] += obs
            a[2] += req
            a[3] += tok
            a[4] += warm_req * 3600 / seconds[at]
            a[5] += warm
            a[6] += warm_req
            a[7] += warm_tok
    rows = {}
    for (cls, model, h), a in acc.items():
        loaded = a[5] / covered[h]
        method = 'loaded' if int(loaded) >= MIN_MACS else 'legacy'
        rate, obs, req, tok = a[4:] if method == 'loaded' else a[:4]
        macs = int(obs // covered[h])  # mean Macs per window, floored (the file's rule)
        if macs < MIN_MACS:
            continue  # too few other Macs: like a row missing from the file
        req_h = rate / obs
        ct = model_ct.get((model, h))
        ct_req = tok / req if req > 0 else ct[0] / ct[1] if ct and ct[1] > 0 else None
        price = prices.get(model)
        p = ppr.get(h, ppr_default)
        usd = None
        if price is not None and req_h == 0:
            usd = 0.0
        elif price is not None and p is not None and ct_req is not None:
            usd = req_h * (p * price[0] + ct_req * price[1]) / 1e12
        rows.setdefault((cls, model), {})[h] = {
            'macs': macs,
            'reqH': round(req_h, 3),
            'usdH': None if usd is None else round(usd, 6),
            'usdNext': None if usd is None else round(usd * macs / (macs + 1), 6),
            'buckets': covered[h],
            'method': method,
            'loaded': round(loaded, 1),
            # Output tokens per request on this class (expected_pay sizes a request by it).
            'ctReq': None if ct_req is None else round(ct_req, 1),
        }
    return rows, covered


# -- this Mac's own pay (metric 7; never sent) --------------------------------------------------


def own_hours(store, account, device, start, end, now, models):
    """{model: [[UTC hour, paid $, ready seconds], ...]}: this Mac's paid, ready (warm) minutes
    per hour, read from its own history (earnings_forecast.read_paid_evidence, the reader the
    outlook and R3 use). Only for this page; never sent anywhere."""
    if not account or not device or not models:
        return {}
    from demand_baselines import read_view
    from earnings_forecast import read_paid_evidence

    with read_view(store) as view:
        evidence = read_paid_evidence(view, account, device, start, end, now)
    out = {}
    for model, e in evidence.items():
        if model not in models:
            continue
        hours = {}
        for x in e.get('minutes') or ():
            if not finite(x.get('at')) or not finite(x.get('seconds')):
                continue
            a = hours.setdefault(hour_of(x['at']), [0.0, 0.0])
            a[0] += x['usd'] if finite(x.get('usd')) else 0
            a[1] += x['seconds']
        out[model] = [[h, round(u, 6), round(s)] for h, (u, s) in sorted(hours.items())]
    return out


# -- the view ---------------------------------------------------------------------------------


def own_prices(pricing):
    """{model: (input, output)} from Darkbloom's /v1/pricing as this app fetched it: each model's
    own price only, never the fallback (no price: no $ for that model)."""
    out = {}
    prices = pricing.get('prices') if isinstance(pricing, dict) else None
    for p in prices if isinstance(prices, list) else ():
        if not isinstance(p, dict) or not isinstance(p.get('model'), str):
            continue
        i, o = p.get('input_price'), p.get('output_price')
        if finite(i) and finite(o) and i >= 0 and o >= 0:
            out[p['model']] = (i, o)
    return out


def live_pressure(capacity, now):
    """{model: (active + queued) / warm} from the app's own capacity reading when fresh."""
    if not isinstance(capacity, dict) or not finite(capacity.get('updatedAt')):
        return {}
    if not 0 <= now - capacity['updatedAt'] <= CAPACITY_FRESH_SECONDS:
        return {}
    rows = (capacity.get('data') or {}).get('models')
    out = {}
    for r in rows if isinstance(rows, list) else ():
        if not isinstance(r, dict) or not isinstance(r.get('id'), str):
            continue
        a, q, w = r.get('active_requests'), r.get('queued_requests'), r.get('warm_providers')
        if finite(a) and finite(w) and w >= 1:
            out[r['id']] = (a + (q if finite(q) else 0)) / w
    return out


def fitting(catalog, memory_gb, chip, downloaded, serving=()):
    """[(model, None or why it doesn't fit)] for the catalog's active models, by Darkbloom's own
    rule plus 'load' for a model this Mac never has room to load (darkbloom_setup.fits_here),
    never for one in `serving` (it serves or has earned with it here). None when there is no
    catalog."""
    if not isinstance(catalog, list) or not catalog:
        return None
    from darkbloom_setup import fits_here as fits

    out, seen = [], set()
    for row in catalog:
        if not isinstance(row, dict) or not isinstance(row.get('id'), str) or row['id'] in seen:
            continue
        why = fits(row, memory_gb, chip, row['id'] in downloaded, row['id'] in serving)
        if why in ('invalid', 'status'):
            continue  # not offered at all: not listed
        seen.add(row['id'])
        out.append((row['id'], why))
    return out


def merged_rows(cls, model, hosted, local, covered):
    """One class x model by hour: B33's row for the hours it covers (none there: too few other
    Macs, never the file's), with the file's median and zero share for that hour when the file
    counted its Macs the same way (a file hour without a method is the earlier count), else none;
    the file's row for every other hour."""
    file_rows = hosted.get((cls, model)) or {}
    out = {h: r for h, r in file_rows.items() if h not in covered}
    for h, r in (local.get((cls, model)) or {}).items():
        f = file_rows.get(h) or {}
        if (f.get('method') or 'legacy') != r.get('method'):
            f = {}
        out[h] = {**r, 'reqMed': f.get('reqMed'), 'zero': f.get('zero'), 'local': True}
    return out


def choose_class(cell, model, hosted, local, covered=()):
    """(class, rows by hour, fallback?) for one model: the exact class when it is published in at
    least CLASS_SHARE of the hours chip|all is, else chip|all (flagged). Never another chip."""

    def rows(cls):
        return merged_rows(cls, model, hosted, local, covered)

    exact, wide = rows(cell), rows(fallback_of(cell))
    if wide and len(exact) < CLASS_SHARE * len(wide):
        return fallback_of(cell), wide, True
    return cell, exact, False


def class_data(blob):
    """{class: {model: {'windows', 'usdPerHour'}}} for every memory-size class of a checked file,
    for similar_class.has_data: ten-minute windows with >= MIN_MACS dedicated Macs, counted as
    WINDOWS_PER_HOUR per published hourly row (rows need a mean of >= 3 Macs per window), and the
    mean of those hours' $/h (None when the file prices none)."""
    classes, models = blob['classes'], blob['models']
    hours = blob['time']['hours']
    out = {}
    for s in blob['hourly']['series']:
        if not isinstance(s, dict):
            continue
        c, m, t0 = s.get('c'), s.get('m'), s.get('t0')
        if not isinstance(c, int) or not 0 <= c < len(classes):
            continue
        if not similar_class.parse(classes[c]):
            continue  # chip|all rows: not a class
        if not isinstance(m, int) or not 0 <= m < len(models) or not isinstance(t0, int) or t0 < 0:
            continue
        macs = s.get('macs')
        if not isinstance(macs, list) or t0 + len(macs) > hours:
            continue
        usd = _numbers(s.get('usd_h'), len(macs)) or [None] * len(macs)
        seen = [i for i, n in enumerate(macs) if finite(n) and n >= MIN_MACS]
        if not seen:
            continue
        priced = [usd[i] for i in seen if usd[i] is not None]
        e = out.setdefault(classes[c], {}).setdefault(models[m], {'windows': 0, 'usd': []})
        e['windows'] += len(seen) * similar_class.WINDOWS_PER_HOUR
        e['usd'] += priced
    return {
        c: {
            m: {
                'windows': e['windows'],
                'usdPerHour': sum(e['usd']) / len(e['usd']) if e['usd'] else None,
            }
            for m, e in by_model.items()
        }
        for c, by_model in out.items()
    }


def stand_in_for(cell, data):
    """similar_class.choose for `cell` among the file's other classes with data, or None."""
    if not similar_class.parse(cell):
        return None
    return similar_class.choose(cell, similar_class.with_data(data))


class NetworkView:
    """The hosted file (fetch, disk copy, last good copy) and the class view built from it."""

    def __init__(
        self,
        history,
        data_dir=None,
        network_enabled=True,
        context=None,
        transport=None,
        clock=time.time,
    ):
        """`context()` -> dict with this Mac's facts at view time: cell, memoryGB, chip (the
        hardware chip name, 'Apple M5 Pro'), catalog, downloaded, pricing, capacity,
        currentModel, store, account, device (see Collector.network_view_context)."""
        self.h = history
        self.path = Path(data_dir) / CACHE_NAME if data_dir else None
        self.enabled = network_enabled
        self.context = context or (lambda: {})
        self.transport = transport or _transport
        self.clock = clock
        self.lock = threading.Lock()
        self.blob = None  # the last good file
        self.fetched_at = None
        self.tried_at = None
        self.error = None  # the last failure: 'not_ready', 'http', 'unavailable', 'invalid'
        self.jitter = random.uniform(0, JITTER)
        self.indexed = None  # (fetched_at, {chip: index}): this chip's and a stand-in's
        self.data = None  # (fetched_at, class_data)
        self.memo = None  # (key, at, view)
        self.local_cache = None  # {'key', 'hours': {hour: (windows or None, rows)}}: final hours
        self._load()

    # -- disk copy

    def _load(self):
        if self.path is None:
            return
        try:
            doc = json.loads(self.path.read_bytes())
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            log.warning('The saved network view file is unreadable; fetching a new one')
            return
        if (
            isinstance(doc, dict)
            and doc.get('v') == 1
            and finite(doc.get('fetchedAt'))
            and check(doc.get('blob'))
        ):
            self.blob, self.fetched_at = doc['blob'], doc['fetchedAt']

    def _save(self, raw, fetched_at):
        """The file as fetched, wrapped with its fetch time; written atomically, private."""
        if self.path is None:
            return
        body = b'{"v":1,"fetchedAt":%s,"blob":%s}' % (repr(float(fetched_at)).encode(), raw)
        try:
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix='.network-view-', suffix='.tmp')
            try:
                with os.fdopen(fd, 'wb') as f:
                    f.write(body)
                os.chmod(tmp, 0o600)
                os.replace(tmp, self.path)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
                raise
        except OSError:
            log.warning('Could not save the network view file')

    # -- fetching

    def due(self, now):
        """When the next fetch is due (inf when fetching is off)."""
        if not self.enabled:
            return math.inf
        with self.lock:
            if self.error is not None and self.tried_at is not None:
                return self.tried_at + RETRY_SECONDS
            if self.fetched_at is None:
                return now
            return next_fetch(self.fetched_at) + self.jitter

    def refresh(self, now=None):
        """One fetch. True when a new file was taken; on any failure the last good copy stays."""
        now = self.clock() if now is None else now
        try:
            status, raw = self.transport(request())
        except Exception as e:  # no answer: offline, DNS, TLS, timeout
            log.info('Network view: no answer (%s)', type(e).__name__)
            return self._failed(now, 'unavailable')
        if status != 200 or not raw:
            log.info('Network view: HTTP %s', status)
            return self._failed(now, 'not_ready' if status == 503 else 'http')
        try:
            blob = json.loads(raw)
        except ValueError:
            blob = None
        if not check(blob):
            log.warning('Network view: the file failed its checks; keeping the last good copy')
            return self._failed(now, 'invalid')
        with self.lock:
            self.blob, self.fetched_at, self.tried_at, self.error = blob, now, now, None
            self.memo = None
        self._save(raw, now)
        return True

    def _failed(self, now, error):
        with self.lock:
            self.tried_at, self.error = now, error
        return False

    def loop(self, stop):
        """The fetch loop (its own thread: a slow or missing website never holds anything up)."""
        while not stop.is_set():
            now = self.clock()
            due = self.due(now)
            if due <= now:
                try:
                    self.refresh(now)
                except Exception:
                    log.exception('Network view refresh failed')
                    self._failed(now, 'unavailable')
                continue
            stop.wait(min(max(1.0, due - now), 600))

    def status(self, now=None):
        now = self.clock() if now is None else now
        with self.lock:
            generated = parse_time(self.blob.get('generated_at')) if self.blob else None
            out = {
                'ready': self.blob is not None,
                'generatedAt': generated,
                'fetchedAt': self.fetched_at,
                'error': self.error,
                'triedAt': self.tried_at,
            }
        due = self.due(now)
        out['nextTry'] = None if math.isinf(due) else round(max(now, due))
        return out

    # -- the view

    def _index(self, chip):
        with self.lock:
            blob, fetched = self.blob, self.fetched_at
            if self.indexed and self.indexed[0] == fetched and chip in self.indexed[1]:
                return self.indexed[1][chip]
        if blob is None:
            return None
        idx = index(blob, chip)
        with self.lock:
            if self.fetched_at == fetched:
                kept = self.indexed[1] if self.indexed and self.indexed[0] == fetched else {}
                # This Mac's chip and at most one stand-in's: drop the rest.
                kept = dict(list(kept.items())[-1:])
                kept[chip] = idx
                self.indexed = (fetched, kept)
        return idx

    def _class_data(self):
        """class_data of the current file, once per file ({} before the first)."""
        with self.lock:
            blob, fetched = self.blob, self.fetched_at
            if self.data and self.data[0] == fetched:
                return self.data[1]
        data = class_data(blob) if blob is not None else {}
        with self.lock:
            if self.fetched_at == fetched:
                self.data = (fetched, data)
        return data

    def stand_in(self, cell):
        """(this Mac's stand-in class from the file (stand_in_for) or None, class_data)."""
        try:
            data = self._class_data()
            return stand_in_for(cell, data), data
        except Exception:
            log.exception('Network view: stand-in class unavailable')
            return None, {}

    def load_chances(self, cell, models, now=None):
        """load_chances from the current file for this Mac's class `cell`; {} without a file, for
        one older than ZONES_STALE_SECONDS, or on any error (the Manager then ranks as before)."""
        now = self.clock() if now is None else now
        if not isinstance(cell, str) or not CLASS_RE.fullmatch(cell):
            return {}
        with self.lock:
            blob, fetched = self.blob, self.fetched_at
        if blob is None:
            return {}
        made = parse_time(blob.get('generated_at'))
        made = fetched if made is None else made
        if made is None or now - made > ZONES_STALE_SECONDS:
            return {}
        try:
            return load_chances(blob, cell, list(models), now)
        except Exception:
            log.exception('Network view: load chances unavailable')
            return {}

    def pooled_curves(self, hardware, now=None):
        """pooled_curves from the current file for this Mac's hardware class; {} without a file,
        for one older than ZONES_STALE_SECONDS, or on any error (the shipped curves stand)."""
        now = self.clock() if now is None else now
        with self.lock:
            blob, fetched = self.blob, self.fetched_at
        if blob is None:
            return {}
        made = parse_time(blob.get('generated_at'))
        made = fetched if made is None else made
        if made is None or now - made > ZONES_STALE_SECONDS:
            return {}
        try:
            return pooled_curves(blob, hardware)
        except Exception:
            log.exception('Network view: pooled curves unavailable')
            return {}

    def pay_rebase(self, cell):
        """pay_rebase from the current file, or None without a file, an epoch or on any error (the
        curves are then fitted on the pay as it was). A stale file still says when the pay
        changed and by how much, so no age limit applies."""
        with self.lock:
            blob = self.blob
        if blob is None:
            return None
        try:
            return pay_rebase(blob, cell)
        except Exception:
            log.exception('Network view: pay change unavailable')
            return None

    def waves(self, cell, now=None):
        """wave_check.waves from the current file for this Mac's class `cell` (small-request waves
        per model), or None: no file, a bad class, a file older than wave_check.STALE_SECONDS, or
        any error (every estimate then reads as before)."""
        now = self.clock() if now is None else now
        if not isinstance(cell, str) or not CLASS_RE.fullmatch(cell):
            return None
        with self.lock:
            blob = self.blob
        if blob is None:
            return None
        try:
            return wave_check.waves(blob, cell, now)
        except Exception:
            log.exception('Network view: small-request waves unavailable')
            return None

    def typical_now(self, cell, now=None):
        """typical_mac.typical_now from the current file for this Mac's class `cell` (what the
        middle Mac of the class earned lately on each model, by load), or None: no file, a bad
        class, a file older than wave_check.STALE_SECONDS, or any error (the row shows none)."""
        now = self.clock() if now is None else now
        if not isinstance(cell, str) or not CLASS_RE.fullmatch(cell):
            return None
        with self.lock:
            blob = self.blob
        if blob is None:
            return None
        try:
            return typical_mac.typical_now(blob, cell, now)
        except Exception:
            log.exception('Network view: typical Mac now unavailable')
            return None

    def typical_band(self, cell, now=None):
        """typical_mac.typical_band from the current file for this Mac's class `cell` (where the
        middle Mac of the class, else of its chip, landed 8 hours in 10 on each model), or None: no
        file, a bad class, a stale file, or any error (Pays now then keeps its own ranges)."""
        now = self.clock() if now is None else now
        if not isinstance(cell, str) or not CLASS_RE.fullmatch(cell):
            return None
        with self.lock:
            blob = self.blob
        if blob is None:
            return None
        try:
            return typical_mac.typical_band(blob, cell, now)
        except Exception:
            log.exception('Network view: typical Mac range unavailable')
            return None

    def class_zones(self, cell, now=None):
        """Metric 5 for the Model demand card (GET /api/optimizer?view=zones classZones), for the
        classes of this Mac's chip (memory sizes only): {'generatedAt', 'classes': {class:
        {'models': {model: [[windows, $/h] x ZONE_BINS]}, 'typical', 'typicalWindows', 'methods':
        {model: 'loaded' or 'legacy'} (the file's zones_method; a model without one is left out),
        'typicalMethod' (gemma_typical_method, or None)}}}. typical:
        the class's median ten-minute gemma $/h from the site (WINDOW_TYPICAL_FIELD) over
        typicalWindows windows, which the card uses from 48 hours of windows; None (and 0) until the
        site publishes it, so network rows use the static table's gemma_typical_usd_h. None: no
        class, no file, a file older than ZONES_STALE_SECONDS, or one without the `zones` field.
        The chip's `|all` row (the same chip across memory sizes) rides apart as 'chip': {'cell':
        'M5 Pro|all', 'models': {model: bins}, 'methods': {model: method}}, only when the file has
        one: the same-chip fallback for a model this Mac's class has no row for (1.61). It is
        never one of the `classes`, so the card's class rows are as before. 'tokens' (when the file
        has zones_tokens): {'edges': WORTH_EDGES, 'classes': {class: {model: bins}}, 'chip':
        {model: bins}}, the same rows by demand per Mac, each priced at its model's own prompt
        tokens (Analysis's Macs like yours reads only these)."""
        now = self.clock() if now is None else now
        if not isinstance(cell, str) or not CLASS_RE.fullmatch(cell):
            return None
        idx = self._index(chip_of(cell))
        if not idx or not (idx['zones'] or idx['chipZones']):
            return None
        with self.lock:
            fetched = self.fetched_at
        made = idx['generatedAt'] if idx['generatedAt'] is not None else fetched
        if made is None or now - made > ZONES_STALE_SECONDS:
            return None
        classes = {}
        for cls, models in idx['zones'].items():
            windows, typical = idx['typicals'].get(cls) or (0, None)
            if typical is not None and windows is None:
                # A bare median: counted with the class's gemma windows in `zones`.
                windows = sum(w for w, _ in models.get(TYPICAL_MODEL) or ())
            methods = idx['zoneMethods'].get(cls) or {}
            classes[cls] = {
                'models': copy.deepcopy(models),
                'typical': typical,
                'typicalWindows': windows,
                'methods': {m: methods[m] for m in models if m in methods},
                'typicalMethod': idx['typicalMethods'].get(cls) if typical is not None else None,
            }
        out = {'generatedAt': made, 'classes': classes}
        token_classes = {cls: copy.deepcopy(m) for cls, m in (idx.get('tokenZones') or {}).items()}
        if token_classes or idx.get('chipTokenZones'):
            out['tokens'] = {
                'edges': list(WORTH_EDGES),
                'classes': token_classes,
                **({'chip': copy.deepcopy(idx['chipTokenZones'])} if idx.get('chipTokenZones') else {}),
            }
        if idx['chipZones']:
            out['chip'] = {
                'cell': idx['chipClass'],
                'models': copy.deepcopy(idx['chipZones']),
                'methods': {
                    m: v for m, v in idx['chipZoneMethods'].items() if m in idx['chipZones']
                },
            }
        return out

    def _local(self, chip, prices, start, end, now):
        """B33 over [start, end) as (rows, covered) (local_hours). Hours FINAL_SECONDS past their
        end no longer change: rolled up once and cached; later ones every time."""
        key = (chip, tuple(sorted(prices.items())))
        with self.lock:
            cache = self.local_cache
        cached = cache['hours'] if cache and cache['key'] == key else {}
        final = {h: v for h, v in cached.items() if start <= h < end}
        hours = dict(final)
        missing = [h for h in range(start, end, 3600) if h not in final]
        if missing:
            rows, covered = local_hours(self.h, chip, missing[0], end, prices)
            for h in range(missing[0], end, 3600):
                entry = (covered.get(h), {k: r[h] for k, r in rows.items() if h in r})
                hours[h] = entry
                if h + 3600 + FINAL_SECONDS <= now:
                    final[h] = entry
            with self.lock:
                self.local_cache = {'key': key, 'hours': final}
        rows, covered = {}, {}
        for h, (windows, by_key) in hours.items():
            if windows is None:
                continue
            covered[h] = windows
            for k, r in by_key.items():
                rows.setdefault(k, {})[h] = r
        return rows, covered

    def view(self, now=None):
        """GET /api/network/view (cached VIEW_SECONDS)."""
        now = self.clock() if now is None else now
        ctx = self.context() or {}
        key = [ctx.get('cell'), ctx.get('currentModel'), current_models(ctx), self.fetched_at]
        key = json.dumps(key, default=str)
        with self.lock:
            if self.memo and self.memo[0] == key and 0 <= now - self.memo[1] < VIEW_SECONDS:
                return copy.deepcopy(self.memo[2])
        out = self.build(ctx, now)
        with self.lock:
            self.memo = (key, now, out)
        return copy.deepcopy(out)

    def build(self, ctx, now):
        cell = ctx.get('cell')
        end = hour_of(now) + 3600  # through the current hour
        start = end - (HOURLY_HOURS + 1) * 3600
        out = {
            'status': 'ok',
            'at': now,
            'cell': cell,
            'chip': chip_of(cell) if cell else None,
            'memoryGB': None,
            'hosted': self.status(now),
            'local': {'used': False, 'since': None},
            'catalog': False,
            'start': start,
            'hours': (end - start) // 3600,
            'currentModel': ctx.get('currentModel'),
            # Every model this Mac advertises now (currentModel is one only when it serves one).
            'currentModels': current_models(ctx),
            'standIn': None,
            'multi': None,
            # Loaded Macs only (Oct 3): when the site began it, and the loaded share of this Mac's
            # class, its chip at any memory and its stand-in (loaded_shares); {} when unknown.
            'loaded': {'firstHour': None, 'share': {}},
            # The time the hosted file's pay began to stand on a change (pay_epoch); None: none.
            'payEpoch': None,
            'models': [],
        }
        if not cell or '|' not in cell:
            out['status'] = 'no-class'
            return out
        chip = chip_of(cell)
        memory = cell.rpartition('|')[2]
        out['memoryGB'] = int(memory) if memory.isdigit() else None
        idx = self._index(chip)
        prices = own_prices(ctx.get('pricing'))
        # Each hour's source: B33 for the hours it covers (the other Macs of the class, this Mac
        # left out), the file for all others (see merged_rows); `local` marks the B33 hours.
        local, covered = {}, {}
        try:
            local, covered = self._local(chip, prices, start, end, now)
        except Exception:
            log.exception('Network view: ten-minute data unavailable')
        if covered:
            out['local'] = {'used': True, 'since': min(covered), 'hours': len(covered)}
        if idx is None and not covered:
            out['status'] = 'waiting'
            return out
        hosted = idx['cells'] if idx else {}
        network = idx['network'] if idx else {}
        if idx:
            out['payEpoch'] = idx['payEpoch']
            shares = idx['loadedShare']
            out['loaded'] = {
                'firstHour': idx['loadedFirstHour'],
                'share': {c: shares[c] for c in (cell, fallback_of(cell)) if c in shares},
            }
        if idx and idx.get('multi') is not None and similar_class.parse(cell):
            # Several models: this Mac's own class only (never chip|all or a stand-in's).
            since, until = idx.get('span') or (None, None)
            out['multi'] = {
                'cell': cell,
                'rows': copy.deepcopy(idx['multi'].get(cell) or []),
                'own': own_set(ctx.get('currentModels')),
                'since': since,  # what the rows stand on (multi_span), None when unknown
                'until': until,
            }
        # Models this class has under 50 windows on: the most similar class's, labelled.
        stand, data = self.stand_in(cell)
        mine = data.get(cell) or {}
        standin_rows = {}
        if stand:
            theirs = data.get(stand['cell']) or {}
            sidx = self._index(chip_of(stand['cell']))
            standin_rows = {
                m: rows
                for (c, m), rows in (sidx['cells'] if sidx else {}).items()
                if c == stand['cell']
                and similar_class.model_ok(m, cell, c)
                and similar_class.windows_of(theirs, m) >= similar_class.HAS_DATA_WINDOWS
                and similar_class.windows_of(mine, m) < similar_class.HAS_DATA_WINDOWS
            }
            if standin_rows and sidx and stand['cell'] in sidx['loadedShare']:
                out['loaded']['share'][stand['cell']] = sidx['loadedShare'][stand['cell']]
        memory_gb = ctx.get('memoryGB')
        if not finite(memory_gb):
            memory_gb = out['memoryGB']
        fit = fitting(
            ctx.get('catalog'),
            memory_gb,
            ctx.get('chip') or 'Apple ' + chip,
            set(ctx.get('downloaded') or ()),
            set(out['currentModels']),
        )
        if fit is None:
            # No catalog yet: only models Macs of this exact class run, which fit by definition,
            # and a stand-in's with no more memory than this Mac.
            names = {m for (c, m) in list(hosted) + list(local) if c == cell}
            if stand and similar_class.parse(stand['cell'])['gb'] <= (out['memoryGB'] or 0):
                names |= set(standin_rows)
            fit = [(m, None) for m in sorted(names)]
        else:
            out['catalog'] = True
        live = live_pressure(ctx.get('capacity'), now)
        pnow = idx['pressureNow'] if idx else None
        # This Mac's own pay, read for the models the load rule alone leaves out too: one it had
        # warm or was paid for here can load, so it is never "never has room to load".
        maybe = {m for m, why in fit if why in (None, 'load')}
        own = {}
        try:
            if ctx.get('store') is not None:
                account, device = ctx.get('account'), ctx.get('device')
                own = own_hours(ctx['store'], account, device, start, end, now, maybe)
        except Exception:
            log.exception("Network view: this Mac's own pay unavailable")
        earned = {m for m, hours in own.items() if any(u > 0 or s > 0 for _, u, s in hours)}
        fit = [(m, None if why == 'load' and m in earned else why) for m, why in fit]
        slots = range(start, end, 3600)
        for model, why in fit:
            if why is not None:
                out['models'].append({'id': model, 'fits': False, 'why': why})
                continue
            if model in standin_rows:
                # The stand-in's rows from the file (B33 hours are this chip's), $ scaled.
                cls, rows, fallback = stand['cell'], standin_rows[model], False
                scale = stand['ratio']
            else:
                cls, rows, fallback = choose_class(cell, model, hosted, local, covered)
                scale = 1
            priced = model in prices
            entry = {
                'id': model,
                'fits': True,
                'why': None,
                'priced': priced,
                'cls': cls if rows else None,
                'fallback': fallback,
                'standIn': model in standin_rows,
                'publishedHours': sum(1 for h in rows if start <= h < end),
            }
            for f in OUT_FIELDS:
                entry[f] = [
                    None if (f in USD_FIELDS and not priced) else (rows.get(h) or {}).get(f)
                    for h in slots
                ]
            if scale != 1:
                for f in USD_FIELDS:
                    entry[f] = [None if v is None else round(v * scale, 6) for v in entry[f]]
            # 1: a B33 hour (its value, or none for too few other Macs); 0: the file's hour.
            entry['local'] = [1 if h in covered and model not in standin_rows else 0 for h in slots]
            # How each hour's Macs were counted ('loaded', 'legacy'; None: unknown or no row),
            # and in B33 hours the other Macs with the model loaded per window.
            entry['method'] = [(rows.get(h) or {}).get('method') for h in slots]
            entry['loadedMacs'] = [(rows.get(h) or {}).get('loaded') for h in slots]
            # The class's output tokens per request in B33 hours (the file has none: None).
            entry['ctReq'] = [(rows.get(h) or {}).get('ctReq') for h in slots]
            net = network.get(model) or {}
            entry['pressure'] = [(net.get(h) or (None, None))[0] for h in slots]
            entry['warm'] = [(net.get(h) or (None, None))[1] for h in slots]
            # Demand now: the app's own capacity reading when fresh, else the file's.
            if model in live:
                current = (round(live[model], 4), now, 'live')
            elif pnow and model in pnow['models']:
                current = (pnow['models'][model], pnow['at'], 'file')
            else:
                current = (None, None, None)
            entry['pressureNow'], entry['pressureNowAt'], entry['pressureNowSource'] = current
            entry['own'] = own.get(model, []) if priced else []
            out['models'].append(entry)
        if any(m.get('standIn') for m in out['models']):
            own_data = similar_class.has_data(mine)
            out['standIn'] = {
                **stand,
                # Per model when this class has data on other models, else for the whole class.
                'label': (similar_class.model_label if own_data else similar_class.label)(stand),
                'ownData': own_data,
            }
        return out
