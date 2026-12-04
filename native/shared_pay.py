"""What Macs like this one were really paid (Andrew, Oct 27 19:35Z: real shared paid amounts in
place of list prices in expected pay). BloomGauge's service builds one public file from the
detailed usage data Macs share (activity_sharing.py; bloom-storefront lib/activity-store.ts
buildSharedPay): for each Mac type (chip and exact memory, 'M5 Pro|48') and model, each whole
hour of the last 26, what the Macs whose pay that hour was covered were paid per loaded hour.
Groups of 5+ Macs only, test builds left out, no IDs. From Oct 28 (Andrew: wider groups, floor 3)
the file also has the same by chip alone, any memory ('M5 Max'), groups of 3+; an hour with no
group for this exact type uses its chip's. From Oct 30 (Andrew: "scrap that 3 minimum") groups of
any size come in `few`, read the same way. Once a day it also gives, by chip and model, how far one
Mac's hour strayed from that figure (`spread`: the x/÷ that held 8 hours in 10, from 5+ Macs and
40+ Mac-hours), which sizes the figure's range in place of a fixed x/÷4 (Andrew, Oct 28). From
Oct 30 (Andrew: show users BloomGauge's own accuracy) it also scores BloomGauge itself once a day,
by type (5+ Macs) and by chip (3+ Macs), from 40+ scored hours (`accuracy`): how often the top
estimate was the model that paid most next hour, and how often pay landed in the range shown.
From Nov 2 (Andrew: the M5 Pro Gemma range read 0.5-35c/h) it also gives `range`: the low and high
multipliers of the figure that held 8 in 10 of one Mac's 3-hour stretches (their 10% and 90%
points), which the figure's range takes in place of the x/÷ where the file has one.

The fetch is the same for every Mac, like the network view: GET ENDPOINT with fixed headers, no
query, no cookies, so the request says nothing about this Mac; its own type is picked here. It
is asked about every 5 minutes (the service rebuilds the file within 5 minutes of new data) with the file's
ETag, and the last good file is kept in the history cache across restarts. A Mac that can't
send (network_enabled False, the setup preview) never asks.

From Oct 30 (Andrew: "the faster the updates, the better for the picking") the file also has
`live`: each Mac's last 60 minutes, sent about every 5 minutes, by type and by chip. `hours` puts
the newest under LIVE_AGE old in as one more "hour" keyed by its start (not on the hour), so the
figure starts from minutes ago (expected_pay.shared_figure leaves out the whole hours it overlaps;
a reader that looks up whole hours, like advice.hour_rates, never sees it).

expected_pay.gather reads `hours(cell, model)`: {hour: (USD per loaded hour, Macs, loaded hours)},
`spread(cell, model)`: the x/÷ or None, and `range(cell, model)`: (low, high) or None. The accuracy card (/api/accuracy) reads `accuracy(cell)`.
"""

import json
import logging
import math
import random
import re
import threading
import time
import urllib.error
import urllib.request

log = logging.getLogger('bloom.shared_pay')

ENDPOINT = 'https://bloomformac.com/api/activity/v1/pay'
HEADERS = {'Accept': 'application/json', 'User-Agent': 'BloomGauge-SharedPay/1'}
TIMEOUT = 20
MAX_BYTES = 4 * 1024 * 1024
CACHE_KEY = 'shared-pay-v1'
EVERY_SECONDS = 300
JITTER = 60
FIRST_SECONDS = 120
HOUR = 3600
LIVE_AGE = 1200  # a live row whose 60 minutes ended longer ago than this is not used
MIN_MACS = 5  # the service's own floor; a file that claims less is not used
FEW_MIN_MACS = 1  # groups under the floors above (`few`, from Oct 30): any size, never 0
CHIP_MIN_MACS = 3  # chip groups' floor; chips under a file that claims less are not used
SPREAD_MIN_MACS = 5  # the service's floor for a spread; one from fewer Macs is not used
SPREAD_RANGE = (1.2, 20.0)  # a spread outside this is not used
RANGE_BOUNDS = (0.02, 20.0)  # a range end outside this is not used; low <= 1 <= high, high / low >= 1.2
ACCURACY_MIN_HOURS = 40  # the service's floor for a score; a file that claims less has none used
NETWORK_MIN_MACS = 3  # the service's floor for the `network` counts; a file that claims less is not used
CHIP = r'(?:M\d{1,2}(?: Pro| Max| Ultra)?|Other)'
CELL = re.compile(CHIP + r'\|\d{1,4}')
CHIP = re.compile(CHIP)
MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+-]{0,119}(?:/[A-Za-z0-9][A-Za-z0-9._+-]{0,119})?')


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def cell_of(hardware):
    """This Mac's type as the service keys it, 'M5 Pro|48' (activity_sharing.mac's chip and
    memoryGb), or None while the hardware isn't read."""
    if not isinstance(hardware, dict):
        return None
    chip, memory = hardware.get('chip'), hardware.get('memoryTotalGB')
    chip = chip.removeprefix('Apple ') if isinstance(chip, str) else ''
    if not finite(memory) or not 0 < memory <= 1024:
        return None
    cell = '%s|%d' % (chip, round(memory))
    return cell if CELL.fullmatch(cell) else None


def _rows(groups, key, floor, out):
    """Adds {key: {model: {hour: row}}} from one of the file's group maps; rows that don't fit are
    left out one by one."""
    for name, models in groups.items():
        if not isinstance(name, str) or not key.fullmatch(name) or not isinstance(models, dict):
            continue
        for model, rows in models.items():
            if (
                not isinstance(model, str)
                or not MODEL.fullmatch(model)
                or not isinstance(rows, list)
            ):
                continue
            hours = {}
            for row in rows:
                if not isinstance(row, list) or len(row) != 4 or not all(finite(v) for v in row):
                    continue
                hour, macs, usd, loaded = row
                if hour % HOUR or macs < floor or usd < 0 or loaded <= 0:
                    continue
                hours[int(hour)] = (float(usd), int(macs), float(loaded))
            if hours:
                out.setdefault(name, {}).setdefault(model, {}).update(hours)


def _score(row, floor, min_hours):
    """One accuracy score as the file gives it, {'pick': {...}, 'range': {...}}, keeping each half
    that fits (shares 0-1, cents 0+, from `floor`+ Macs and `min_hours`+ hours); None when neither."""
    if not isinstance(row, dict):
        return None
    out = {}
    for half, shares, cents in (
        ('pick', ('hit', 'stay'), ('lost', 'best')),
        ('range', ('held',), ()),
    ):
        part = row.get(half)
        if not isinstance(part, dict):
            continue
        keys = (*shares, *cents, 'macs', 'hours')
        if not all(finite(part.get(k)) for k in keys):
            continue
        if not all(0 <= part[k] <= 1 for k in shares) or not all(part[k] >= 0 for k in cents):
            continue
        if part['macs'] < floor or part['hours'] < min_hours:
            continue
        out[half] = {k: float(part[k]) for k in (*shares, *cents)}
        out[half].update(macs=int(part['macs']), hours=int(part['hours']))
    return out or None


def _accuracy(data):
    """{'since', 'until', 'types': {cell: score}, 'chips': {chip: score}} from the file's
    `accuracy`, or None when it has none that fits."""
    block = data.get('accuracy')
    if not isinstance(block, dict) or not all(
        finite(block.get(k)) for k in ('since', 'until', 'minMacs', 'chipMinMacs', 'minHours')
    ):
        return None
    if (
        block['minMacs'] < MIN_MACS
        or block['chipMinMacs'] < CHIP_MIN_MACS
        or block['minHours'] < ACCURACY_MIN_HOURS
    ):
        return None
    out = {'since': int(block['since']), 'until': int(block['until']), 'types': {}, 'chips': {}}
    for group, key, floor in (
        ('types', CELL, block['minMacs']),
        ('chips', CHIP, block['chipMinMacs']),
    ):
        rows = block.get(group)
        if not isinstance(rows, dict):
            continue
        for name, row in rows.items():
            score = (
                _score(row, floor, block['minHours'])
                if isinstance(name, str) and key.fullmatch(name)
                else None
            )
            if score:
                out[group][name] = score
    return out


def _counts(groups, key, floor, out):
    """Adds {key: (Macs sharing paid hours, Macs whose estimate used a shared figure)} from one of
    the `network` maps; each count None when the file left it out or it doesn't fit."""
    if not isinstance(groups, dict):
        return
    for name, row in groups.items():
        if not isinstance(name, str) or not key.fullmatch(name) or not isinstance(row, list) or len(row) != 2:
            continue
        pair = tuple(int(v) if finite(v) and v >= floor and v == int(v) else None for v in row)
        if pair != (None, None):
            out[name] = pair


def _network(block, out):
    """The file's `network` counts into `out`: {'types', 'chips', 'solid', 'hours'}."""
    if (
        not isinstance(block, dict)
        or not finite(block.get('minMacs'))
        or block['minMacs'] < NETWORK_MIN_MACS
        or not finite(block.get('solid'))
        or not finite(block.get('hours'))
    ):
        return
    types, chips = {}, {}
    _counts(block.get('types'), CELL, block['minMacs'], types)
    _counts(block.get('chips'), CHIP, block['minMacs'], chips)
    out.update(types=types, chips=chips, solid=int(block['solid']), hours=int(block['hours']))


def parse(raw, spread=None, accuracy=None, network=None):
    """{cell or chip: {model: {hour: (usd per loaded hour, macs, loaded hours)}}} from the file's
    bytes, or None when it isn't the file. Types are keyed 'M5 Pro|48', chips 'M5 Pro'. A dict
    `spread` gets {chip: {model: x/÷}} from the file's spreads that fit; a dict `accuracy` gets
    the file's accuracy scores that fit (_accuracy), when it has any; a dict `network` gets the
    file's sharing counts (_network)."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if (
        not isinstance(data, dict)
        or data.get('schema') != 1
        or not isinstance(data.get('types'), dict)
    ):
        return None
    if not finite(data.get('minMacs')) or data['minMacs'] < MIN_MACS:
        return None
    out = {}
    _rows(data['types'], CELL, MIN_MACS, out)
    chips = data.get('chips')
    floor = data.get('chipMinMacs')
    if isinstance(chips, dict) and finite(floor) and floor >= CHIP_MIN_MACS:
        _rows(chips, CHIP, floor, out)
    few = data.get('few')
    if isinstance(few, dict) and data.get('fewMinMacs') == FEW_MIN_MACS:
        if isinstance(few.get('types'), dict):
            _rows(few['types'], CELL, FEW_MIN_MACS, out)
        if isinstance(few.get('chips'), dict):
            _rows(few['chips'], CHIP, FEW_MIN_MACS, out)
    groups = data.get('spread')
    if spread is not None and isinstance(groups, dict):
        for chip, models in groups.items():
            if (
                not isinstance(chip, str)
                or not CHIP.fullmatch(chip)
                or not isinstance(models, dict)
            ):
                continue
            for model, row in models.items():
                if (
                    isinstance(model, str)
                    and MODEL.fullmatch(model)
                    and isinstance(row, list)
                    and len(row) == 3
                    and all(finite(v) for v in row)
                    and SPREAD_RANGE[0] <= row[0] <= SPREAD_RANGE[1]
                    and row[1] >= SPREAD_MIN_MACS
                ):
                    spread.setdefault(chip, {})[model] = float(row[0])
    if accuracy is not None:
        accuracy.update(_accuracy(data) or {})
    if network is not None:
        _network(data.get('network'), network)
    return out


def parse_live(raw):
    """{cell or chip: {model: (until, Macs, USD per loaded hour, loaded hours, USD per loaded hour
    without each Mac's largest job)}} from the file's `live` part; rows that don't fit are left
    out one by one, {} when there is none."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    live = data.get('live') if isinstance(data, dict) else None
    if not isinstance(live, dict) or live.get('window') != HOUR:
        return {}
    out = {}
    for part, key in (('chips', CHIP), ('types', CELL)):
        groups = live.get(part)
        if not isinstance(groups, dict):
            continue
        for name, models in groups.items():
            if not isinstance(name, str) or not key.fullmatch(name) or not isinstance(models, dict):
                continue
            for model, row in models.items():
                if (
                    not isinstance(model, str)
                    or not MODEL.fullmatch(model)
                    or not isinstance(row, list)
                    or len(row) != 5
                    or not all(finite(v) for v in row)
                ):
                    continue
                until, macs, usd, loaded, less = row
                if macs < 1 or usd < 0 or less < 0 or less > usd or loaded <= 0:
                    continue
                out.setdefault(name, {})[model] = (int(until), int(macs), float(usd), float(loaded), float(less))
    return out


def parse_range(raw):
    """{chip: {model: (low, high)}} from the file's `range` part: rows of [low, high, Macs,
    stretches] from SPREAD_MIN_MACS+ Macs whose ends hold the figure itself; rows that don't fit are
    left out one by one, {} when there is none."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    groups = data.get('range') if isinstance(data, dict) else None
    if not isinstance(groups, dict):
        return {}
    out = {}
    for chip, models in groups.items():
        if not isinstance(chip, str) or not CHIP.fullmatch(chip) or not isinstance(models, dict):
            continue
        for model, row in models.items():
            if (
                not isinstance(model, str)
                or not MODEL.fullmatch(model)
                or not isinstance(row, list)
                or len(row) != 4
                or not all(finite(v) for v in row)
            ):
                continue
            low, high, macs, _ = row
            if (
                macs >= SPREAD_MIN_MACS
                and RANGE_BOUNDS[0] <= low <= 1 <= high <= RANGE_BOUNDS[1]
                and high / low >= SPREAD_RANGE[0]
            ):
                out.setdefault(chip, {})[model] = (float(low), float(high))
    return out


def generated_at(raw):
    """The file's generatedAt (the service's clock), or None."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    value = data.get('generatedAt') if isinstance(data, dict) else None
    return int(value) if finite(value) else None


def without(row, usd, loaded):
    """A group row (USD per loaded hour, Macs, loaded hours) with one Mac's `usd` over `loaded`
    hours taken out, or None when that Mac was all of it."""
    rate, macs, hours = row
    rest = hours - loaded
    if macs <= 1 or rest <= 0.01:
        return None
    return max(0.0, rate * hours - usd) / rest, macs - 1, round(rest, 2)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _transport(etag, timeout=TIMEOUT):
    """(status, body bytes or None, ETag or None). No proxy, no redirects, no cookies. Raises when
    there is no answer."""
    headers = dict(HEADERS)
    if etag:
        headers['If-None-Match'] = etag
    req = urllib.request.Request(ENDPOINT, headers=headers, method='GET')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as response:
            raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError('The shared pay file is too large.')
            return response.status, raw, response.headers.get('ETag')
    except urllib.error.HTTPError as error:
        code = error.code
        error.close()
        return code, None, None


class SharedPay:
    """One per collector. Tests inject `transport` (etag) -> (status, body, etag) and `now`."""

    def __init__(self, history, network_enabled=True, transport=None, now=None):
        self.history = history
        self.network_enabled = network_enabled is True
        self.transport = transport or _transport
        self.now = now or time.time
        self.lock = threading.Lock()
        self.data = {}
        self.spreads = {}
        self.lives = {}
        self.ranges = {}
        self.scores = {}
        self.counts = {}
        self.generated = None
        # (model, file generatedAt) -> ({hour: (USD, loaded hours)}, (USD, loaded hours) or None):
        # this Mac's own part of the file (activity_sharing.own_shared), so Macs like yours leaves
        # this Mac out; None: nothing taken out.
        self.own = None
        self.etag = None
        self.fetched_at = None
        self.failures = 0
        saved = self._cached()
        if saved:
            self.data, self.spreads, self.scores, self.counts, self.etag, self.fetched_at = saved
            body = self.history.cache(CACHE_KEY)['body']
            self.lives, self.generated = parse_live(body), generated_at(body)
            self.ranges = parse_range(body)

    def _cached(self):
        try:
            saved = self.history.cache(CACHE_KEY)
        except Exception:
            return None
        if not isinstance(saved, dict) or not isinstance(saved.get('body'), str):
            return None
        spreads, scores, counts = {}, {}, {}
        data = parse(saved['body'], spreads, accuracy=scores, network=counts)
        if data is None:
            return None
        etag = saved.get('etag') if isinstance(saved.get('etag'), str) else None
        return data, spreads, scores, counts, etag, saved.get('at') if finite(saved.get('at')) else None

    def refresh(self):
        """Ask for the file once. True when it answered (new, or unchanged). Never raises."""
        if not self.network_enabled:
            return False
        try:
            status, raw, etag = self.transport(self.etag)
        except Exception:
            status, raw, etag = None, None, None
        now = self.now()
        if status == 304:
            with self.lock:
                self.fetched_at, self.failures = now, 0
            return True
        spreads, scores, counts = {}, {}, {}
        data = parse(raw, spreads, accuracy=scores, network=counts) if status == 200 and raw else None
        if data is None:
            with self.lock:
                self.failures += 1
            if self.failures == 1 or self.failures % 24 == 0:
                log.info('Shared pay file unavailable (%s)', status)
            return False
        lives, generated, ranges = parse_live(raw), generated_at(raw), parse_range(raw)
        with self.lock:
            self.data, self.spreads, self.scores, self.counts = data, spreads, scores, counts
            self.lives, self.generated, self.ranges = lives, generated, ranges
            self.etag, self.fetched_at, self.failures = etag, now, 0
        try:
            self.history.cache(CACHE_KEY, {'body': raw.decode('utf-8'), 'etag': etag, 'at': now})
        except Exception:
            pass
        return True

    def loop(self, stop):
        if stop.wait(FIRST_SECONDS + random.uniform(0, JITTER)):
            return
        while True:
            self.refresh()
            if stop.wait(EVERY_SECONDS + random.uniform(0, JITTER)):
                return

    def hours(self, cell, model):
        """{hour: (USD per loaded hour, Macs, loaded hours)} for Macs of `cell` on `model`: each
        hour from the exact type's group, unless it has fewer than CHIP_MIN_MACS Macs and its chip's
        has more; {} when neither. Groups can be a single Mac from Oct 30 (`few`), which may be
        this Mac itself when it ran the model that hour: `own` takes this Mac's part out, and an
        hour that was only this Mac goes. Plus the live 60 minutes (type's, else chip's) under
        LIVE_AGE old, keyed by their start, with this Mac's part out the same way."""
        if not isinstance(cell, str):
            return {}
        with self.lock:
            chip = dict((self.data.get(cell.split('|')[0]) or {}).get(model) or {})
            exact = (self.data.get(cell) or {}).get(model) or {}
            live = (self.lives.get(cell) or {}).get(model) or (self.lives.get(cell.split('|')[0]) or {}).get(model)
            generated, own = self.generated, self.own
        for hour, row in exact.items():
            if hour not in chip or row[1] >= min(chip[hour][1], CHIP_MIN_MACS):
                chip[hour] = row
        mine, mine_live = {}, None
        if own:
            try:
                mine, mine_live = own(model, generated)
            except Exception:
                log.exception('Own shared pay unavailable')
        for hour, (usd, loaded) in (mine or {}).items():
            if hour in chip:
                rest = without(chip[hour], usd, loaded)
                if rest:
                    chip[hour] = rest
                else:
                    del chip[hour]
        if live and self.now() - live[0] <= LIVE_AGE:
            row = (live[2], live[1], live[3])
            if mine_live:
                row = without(row, *mine_live)
            if row:
                start = live[0] - HOUR
                chip[start if start % HOUR else start + 1] = row  # never on the hour
        return chip

    def live(self, cell, model):
        """(until, Macs, USD per loaded hour, loaded hours, the same without each Mac's largest job)
        of Macs of `cell` (else its chip) on `model` over their last 60 minutes, or None when there
        is none under LIVE_AGE old."""
        if not isinstance(cell, str):
            return None
        with self.lock:
            live = (self.lives.get(cell) or {}).get(model) or (self.lives.get(cell.split('|')[0]) or {}).get(model)
        return live if live and self.now() - live[0] <= LIVE_AGE else None

    def spread(self, cell, model):
        """The x/÷ that held 8 in 10 of one Mac's hours around its chip's figure on `model`, or None
        when the file has none for this Mac's chip."""
        if not isinstance(cell, str):
            return None
        with self.lock:
            return (self.spreads.get(cell.split('|')[0]) or {}).get(model)

    def range(self, cell, model):
        """(low, high): the multipliers of its chip's figure on `model` that held 8 in 10 of one
        Mac's 3-hour stretches, or None when the file has none for this Mac's chip."""
        if not isinstance(cell, str):
            return None
        with self.lock:
            return (self.ranges.get(cell.split('|')[0]) or {}).get(model)

    def accuracy(self, cell):
        """How often BloomGauge was right for Macs like this one: the score for its exact type
        (5+ Macs), else its chip's (3+ Macs), as {'scope': 'type' or 'chip', 'name', 'since',
        'until', 'pick', 'range'} (pick or range None when the file has no score for it); scope
        None when neither has a score. None while the file has no scores at all (or no type)."""
        if not isinstance(cell, str):
            return None
        with self.lock:
            scores = self.scores
            if not scores:
                return None
            chip = cell.split('|')[0]
            scope, name, score = None, None, {}
            if cell in scores['types']:
                scope, name, score = 'type', cell, scores['types'][cell]
            elif chip in scores['chips']:
                scope, name, score = 'chip', chip, scores['chips'][chip]
            return {
                'scope': scope,
                'name': name,
                'since': scores['since'],
                'until': scores['until'],
                'pick': score.get('pick'),
                'range': score.get('range'),
            }

    def network(self, cell):
        """What this Mac's shared data feeds, from the file's `network` counts: {'feeds': 'type' when
        the file has a figure for this Mac's exact type, 'chip' when only its chip's, None when
        neither; 'type'/'chip': (Macs sharing paid hours, Macs whose estimate used a shared figure),
        each None when left out; 'solid', 'hours'}. None without the counts or the hardware."""
        if not isinstance(cell, str):
            return None
        chip = cell.split('|')[0]
        with self.lock:
            if not self.counts:
                return None
            feeds = 'type' if self.data.get(cell) else 'chip' if self.data.get(chip) else None
            return {
                'feeds': feeds,
                'type': self.counts['types'].get(cell, (None, None)),
                'chip': self.counts['chips'].get(chip, (None, None)),
                'solid': self.counts['solid'],
                'hours': self.counts['hours'],
            }
