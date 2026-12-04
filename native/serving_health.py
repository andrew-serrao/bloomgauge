"""'OpenRouter is sending fewer requests': OpenRouter's status for Darkbloom's endpoint per model.

Why (BK Guardian, BK Main, BK Release and BK Strategy Lab, Oct 4; work/strategy-lab-2026-10-01/
OR-STATUS-SPEC.md). OpenRouter (OR) checks every provider endpoint and, when one looks bad, marks it
degraded (endpoint status -2) and steers traffic to other providers. Darkbloom is one OR provider,
so every Mac serving that model gets far fewer requests until OR lifts the mark. Nothing on a Mac
can change that: a restart starts a new session on a model OR still avoids, and moving Macs onto
the model makes it worse for everyone on it. Darkbloom's own feeds don't show it: demand held or
rose (queued requests), Macs like this one kept getting some work, so the stall ladder took it for
this Mac's problem.

Evidence (BK Strategy Lab's poll of OR's endpoint list every 10 minutes, routewatch/
or_endpoints.csv, Oct 3 00:05 - Oct 4 10:40 CDT, 215 polls x 9 models):
- Sun Oct 4, OR marked Darkbloom's Qwen3.8 (EigenLabs/Qwen3.8-27B-4bit-mtp) degraded three times:
  03:52-05:12, 06:12-07:12 and 09:32-ongoing (status -2, uptime over 30 min 84-94%). Darkbloom-wide
  completed Qwen3.8 requests fell 50-70% (1.4k-3.0k an hour against 4.0k-6.0k on Oct 3) while the
  requests in flight per Mac fell (90-170 Oct 3, 17-38 Oct 4): fewer requests ARRIVED; serving
  wasn't slow (priors/slow-serving-v1.md: a slow-serving signal had recall 0 on all three).
- The rule below fired on exactly those 24 polls and on no other model; no model had up30m < 95
  with status 0. OR often gives up30m null for endpoints with little traffic (Bonsai): no signal.

Source (BK Release, live Wed Oct 7): GET ENDPOINT, rebuilt on the site every 5 minutes from OR's
public endpoint list, Cache-Control ~60 s:
  {schema: 1, read_at, source: 'openrouter',
   models: {<Darkbloom model id>: {or_slug, status (OR's raw value, null: not listed), up5m, up30m,
            up1d, read_at, degraded_since (null), ok}}}
The fetch follows network_view.py's rules: the same request on every Mac (fixed headers, no query,
no cookie, no id, no version, no proxy, no redirects, normal TLS), its own thread, about every 5
minutes with this install's jitter. Nothing is written to disk and nothing about this Mac is sent:
the reading is kept in memory only, and a failed fetch keeps the last good one until it goes stale.
Times may come as epoch seconds (or milliseconds) or ISO 8601; both are read.

Rules (agreed with BK Release and BK Main, Oct 4), per model:
- 'unknown', never a hold: the file's or the model's read_at more than STALE_SECONDS (15 min) old
  (or more than FUTURE_SECONDS ahead), schema != 1, the model missing, status null, the switch off.
- 'unhealthy': status != 0, or up30m < UP30M_MIN (95). up30m null never makes a model unhealthy.
- 'ok': status == 0 and up30m >= 95 (or null).
- Hysteresis: once unhealthy, a model is 'ok' again only after CLEAR_READINGS (2) healthy readings
  in a row with distinct read_at values (the model's own read_at, so the site republishing the same
  OR reading doesn't count twice), so one good poll doesn't flap it. A latch whose last unhealthy
  reading is LATCH_SECONDS (1 h) older than the current one is dropped (a long gap).
- A pair (model_combinations '@combo:[...]') is 'unhealthy' when any member is, 'ok' only when
  every member is, else 'unknown'.
The site's own `ok` and `degraded_since` are not the rule: `degraded_since` is shown when given,
else the first unhealthy reading's time.

What it is for (BK Guardian; BK Main imports the same reader for the Manager's moves, demand alerts
and the Demand tab): the stall ladder waits (stall_wait): no restart while this Mac's model is
unhealthy, a test request still goes (it costs nothing and shows whether routing to this Mac
works), and leaving the model stays allowed (the escape is held only where it would become a hold
anyway; the Manager's drought exit and trip ends go).
It is never a reason to move a Mac OFF a model on its own. After an episode ends, a restart or
escape for a silence that began before its end waits AFTER_SECONDS plus this install's jitter
(0-AFTER_JITTER_SECONDS), so the Macs that were quiet on it don't all restart the minute OR lifts
the mark (as network_health does after a Darkbloom outage). One calm notice per episode
(notice_text), only when it held a step. It is news, not a problem: quiet hours drop it (it goes
only while fresh, stall_control.NOTICE_FRESH_SECONDS; a notice hours late about an episode that
may be over is worse than none).

Release switch: SERVING_HEALTH_ENABLED, the convention for new lanes (starved_excursions'
STARVED_RELEASE_ENABLED, the deleted spike lane's SPIKE_RELEASE_ENABLED, guardian_shadow's
SHADOW_RELEASE_ENABLED): False makes release and beta builds neither fetch nor hold (state() is
'unknown'), while personal builds and runs from source still do (guardian_heartbeat.
override_allowed). On by default: it only ever makes BloomGauge wait, and an unknown reading never
holds anything.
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
from datetime import datetime, timedelta, timezone

from model_combinations import members
from site_post import NoRedirect

log = logging.getLogger('bloom.serving_health')

SERVING_HEALTH_ENABLED = True
_build_allows = None

ENDPOINT = 'https://bloomformac.com/api/serving-health/v1'  # BK Release, live Wed Oct 7
# Every Mac sends exactly these, and nothing else of its own (urllib adds Host and Connection).
HEADERS = {'Accept': 'application/json', 'User-Agent': 'BloomGauge-ServingHealth/1'}
TIMEOUT = 20
MAX_BYTES = 1024 * 1024
SCHEMA = 1
POLL_SECONDS = 300  # the site rebuilds the file every 5 minutes
POLL_JITTER = 30  # +- this much on every poll, so Macs drift apart
FIRST_JITTER = 60  # the first fetch 0-60 s after launch
NOT_READY_SECONDS = 1800  # 404 / 503: the site doesn't serve it yet (before Wed Oct 7)
STALE_SECONDS = 15 * 60
FUTURE_SECONDS = 5 * 60  # a read_at this far ahead of this Mac's clock is not trusted either
UP30M_MIN = 95.0
CLEAR_READINGS = 2
LATCH_SECONDS = 3600
# After an episode: the stall ladder's restart or escape waits this long past its end, plus this
# install's jitter, for a silence that began before it ended (G11 mirrors it).
AFTER_SECONDS = 10 * 60
AFTER_JITTER_SECONDS = 300
ENDED_SECONDS = 3600  # ended episodes are remembered this long
OK, UNHEALTHY, UNKNOWN = 'ok', 'unhealthy', 'unknown'
# The activity event and its notice (stall_control.serving_notice, send_pending).
EVENT_KIND = 'serving-degraded'
NOTICE_TITLE = 'BloomGauge · fewer requests'
NOTICE_WORDS = 'BloomGauge is waiting rather than restarting Darkbloom.'

ISO = re.compile(
    r'(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d)(?::(\d\d)(\.\d+)?)?\s*(Z|[+-]\d\d:?\d\d)?$', re.I
)


def build_allows():
    """This build may read serving health: SERVING_HEALTH_ENABLED, or a personal build or a run
    from source (guardian_heartbeat.override_allowed). Unknown counts as a release build."""
    global _build_allows
    if SERVING_HEALTH_ENABLED is True:
        return True
    if _build_allows is None:
        try:
            from guardian_heartbeat import override_allowed

            _build_allows = bool(override_allowed())
        except Exception:
            _build_allows = False
    return _build_allows


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def parse_time(value):
    """Epoch seconds from epoch seconds, epoch milliseconds (> 1e11) or an ISO 8601 string
    ('2026-10-04T14:32:00Z', with or without fractions or an offset; no offset: UTC). None for
    anything else."""
    if finite(value):
        value = float(value)
        return value / 1000.0 if value > 1e11 else value
    if not isinstance(value, str) or len(value) > 64:
        return None
    text = value.strip()
    try:
        return parse_time(float(text))
    except ValueError:
        pass
    found = ISO.match(text)
    if not found:
        return None
    y, mo, d, h, mi, s, frac, zone = found.groups()
    try:
        at = datetime(int(y), int(mo), int(d), int(h), int(mi), int(s or 0), tzinfo=timezone.utc)
    except ValueError:
        return None
    if zone and zone.upper() != 'Z':
        sign = -1 if zone[0] == '-' else 1
        digits = zone[1:].replace(':', '')
        at -= sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
    return at.timestamp() + (float(frac) if frac else 0.0)


def number(v):
    return float(v) if finite(v) else None


def status_of(v):
    """OR's endpoint status as an int, or None (null, missing, not a whole number)."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if finite(v) and float(v).is_integer():
        return int(v)
    return None


def bad(reading):
    """A single reading's own verdict: True unhealthy, False healthy, None unknown (status null)."""
    status = reading.get('status')
    if status is None:
        return None
    up30m = reading.get('up30m')
    return status != 0 or (up30m is not None and up30m < UP30M_MIN)


def clock_time(at):
    """The app's clock words (manager.clock: '9:32 AM'), as the notices' '(at ...)' suffix."""
    try:
        from manager import clock
    except Exception:
        if not finite(at):
            return 'later'
        return datetime.fromtimestamp(at).strftime('%I:%M %p').lstrip('0')
    return clock(at)


_UPPER = {'gpt', 'oss', 'vl', 'mtp', 'moe', 'it', 'glm'}
_QUANT_TAIL = re.compile(r'-(qat-)?\d+bit$|-mx?fp\d+$|-(bf|fp)16$', re.I)
_QUANT_WORD = re.compile(r'^(qat|\d+bit|mx?fp\d+|bf16|fp16)$', re.I)
_SIZE_WORD = re.compile(r'^\d+(\.\d+)?[bm]$|^a\d+b$|^e\d+b$', re.I)


def model_name(name):
    """The family word spaced from its version, as lib/model-label.ts modelName: 'Qwen3.5 35B
    A3B' -> 'Qwen 3.5 35B A3B'; 'Gemma 3n', 'GPT-OSS 20B' stay."""
    return re.sub(r'^([A-Za-z]{2,})(\d+(?:\.\d+)?)(?=\s|$)', r'\1 \2', name)


def id_label(model):
    """The name made from the id alone, as lib/model-label.ts idLabel: gemma-4-26b-qat-4bit ->
    'Gemma 4 26B', qwen3.5-35b-a3b -> 'Qwen 3.5 35B A3B', gpt-oss-20b -> 'GPT-OSS 20B'.
    Quantization and an org prefix are dropped; the size stays."""
    text = str(model or '')
    parts = [
        p for p in _QUANT_TAIL.sub('', text.split('/')[-1]).split('-') if p and not _QUANT_WORD.match(p)
    ]
    words = [
        p.upper() if p.lower() in _UPPER or _SIZE_WORD.match(p) else p[:1].upper() + p[1:]
        for p in parts
    ]
    return model_name(re.sub(r'^GPT OSS\b', 'GPT-OSS', ' '.join(words))) or text


def label(model, catalog=None):
    """A model in copy, the app's one name for it (lib/model-label.ts modelLabel): the catalog's
    display name ('Qwen 3.8 27B', Optimizer.catalog rows' display_name or name, the family word spaced
    as optimizer.spaced_catalog does when it reads the catalog), else id_label ('Gemma 4 26B')."""
    for row in catalog if isinstance(catalog, (list, tuple)) else ():
        if isinstance(row, dict) and row.get('id') == model:
            name = row.get('display_name') or row.get('name')
            if isinstance(name, str) and name.strip() and name != model:
                return model_name(name.strip())  # as optimizer.spaced_catalog and the app
    return id_label(model)


# -- the request ------------------------------------------------------------------------------


def request():
    """The one request, identical on every Mac: no query, fixed headers, no body."""
    return urllib.request.Request(ENDPOINT, headers=dict(HEADERS), method='GET')


def _transport(req, timeout=TIMEOUT):
    """(status, body bytes or None), by network_view's rules: normal system TLS validation, no
    proxy, no redirects, no cookie store, a size cap. Raises when there is no answer. Never log
    bodies, headers or raw errors."""
    if req.full_url != ENDPOINT or req.data is not None or req.get_method() != 'GET':
        raise ValueError('Invalid serving health request.')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as response:
            raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError('The serving health file is too large.')
            return response.status, raw
    except urllib.error.HTTPError as error:
        code = error.code
        error.close()
        return code, None


# -- the reader -------------------------------------------------------------------------------


class ServingHealth:
    """The last good reading per model (memory only), its hysteresis, and the fetch loop."""

    def __init__(self, network_enabled=True, transport=None, clock=time.time, rng=None):
        rng = rng or random.Random()
        self.enabled = bool(network_enabled) and build_allows()
        self.transport = transport or _transport
        self.clock = clock
        self.rng = rng
        self.lock = threading.Lock()
        self.read_at = None  # the file's own read_at
        self.readings = {}  # model -> {status, up5m, up30m, up1d, readAt, degradedSince}
        self.track = {}  # model -> {latched, since, healthy, lastAt, lastBad}
        self.ended = []  # [{'model', 'since', 'end'}], newest last
        self.fetched_at = self.tried_at = self.error = None
        self.next_at = None
        self.jitter = rng.uniform(0, AFTER_JITTER_SECONDS)

    # -- readings

    def ingest(self, doc, now=None):
        """Take one file. False (the last good reading stays) when it isn't schema 1 with a
        models object; the readings of models it no longer lists are dropped (unknown), and so is
        their hysteresis unless it is latched."""
        now = self.clock() if now is None else now
        if not isinstance(doc, dict) or doc.get('schema') != SCHEMA:
            return False
        models = doc.get('models')
        if not isinstance(models, dict):
            return False
        top = parse_time(doc.get('read_at'))
        readings = {}
        for model, entry in models.items():
            if not isinstance(model, str) or not model or not isinstance(entry, dict):
                continue
            own = parse_time(entry.get('read_at'))
            readings[model] = {
                'status': status_of(entry.get('status')),
                'up5m': number(entry.get('up5m')),
                'up30m': number(entry.get('up30m')),
                'up1d': number(entry.get('up1d')),
                'readAt': own if own is not None else top,
                'degradedSince': parse_time(entry.get('degraded_since')),
            }
        with self.lock:
            self.read_at, self.readings = top, readings
            for model, reading in readings.items():
                self._step(model, reading, now)
            self.track = {
                m: tr for m, tr in self.track.items() if m in readings or tr['latched']
            }
        return True

    def _step(self, model, reading, now):
        """The hysteresis, once per distinct read_at of a fresh reading (under the lock)."""
        at = reading['readAt']
        if at is None or not self._fresh(at, now):
            return
        tr = self.track.setdefault(
            model,
            {'latched': False, 'since': None, 'healthy': 0, 'lastAt': None, 'lastBad': None,
             'clearAt': None},
        )  # fmt: skip
        if tr['lastAt'] is not None and at <= tr['lastAt']:
            return  # the same reading again (or an older one): not a new poll
        tr['lastAt'] = at
        verdict = bad(reading)
        if verdict is None:
            return  # status null: no evidence either way
        if tr['latched'] and at - tr['lastBad'] > LATCH_SECONDS:
            tr.update(latched=False, healthy=0, clearAt=None)  # a long gap: start over
        if verdict:
            if not tr['latched']:
                since = reading['degradedSince']
                tr['since'] = since if since is not None and since <= at else at
            tr.update(latched=True, healthy=0, lastBad=at, clearAt=None)
        elif tr['latched']:
            tr['healthy'] += 1
            if tr['healthy'] == 1:
                tr['clearAt'] = at  # OpenRouter's reading is healthy again: the settle starts
            if tr['healthy'] >= CLEAR_READINGS:
                self.ended = [e for e in self.ended if now - e['end'] <= ENDED_SECONDS][-31:]
                self.ended.append({'model': model, 'since': tr['since'], 'end': at})
                tr.update(latched=False, healthy=0, since=None, clearAt=None)

    @staticmethod
    def _fresh(at, now):
        return at is not None and -FUTURE_SECONDS <= now - at <= STALE_SECONDS

    def _one(self, model, now):
        """(state, reading, track) of one model (under the lock)."""
        reading = self.readings.get(model)
        if (
            not self.enabled
            or not self._fresh(self.read_at, now)
            or reading is None
            or not self._fresh(reading['readAt'], now)
            or reading['status'] is None
        ):
            return UNKNOWN, reading, None
        tr = self.track.get(model)
        if tr and tr['latched'] and reading['readAt'] - tr['lastBad'] <= LATCH_SECONDS:
            return UNHEALTHY, reading, tr
        return (UNHEALTHY if bad(reading) else OK), reading, tr

    def _members(self, model):
        return (members(model) or [model]) if isinstance(model, str) and model else []

    def state(self, model, now=None):
        """'ok', 'unhealthy' or 'unknown' for a model id or a pair key: a pair is unhealthy
        when any member is, ok only when every member is."""
        now = self.clock() if now is None else now
        names = self._members(model)
        if not names:
            return UNKNOWN
        with self.lock:
            states = [self._one(m, now)[0] for m in names]
        if UNHEALTHY in states:
            return UNHEALTHY
        return OK if all(s == OK for s in states) else UNKNOWN

    def view(self, model, now=None):
        """For copy: {'state', 'status', 'up30m', 'degradedSince', 'clearedAt', 'readAt',
        'model'}, or None without any reading of it. A pair speaks for its unhealthy member, else
        an unknown one, else the first; 'state' is always the pair's (state()). 'clearedAt': while
        the model is held only by the hysteresis (OpenRouter's current reading is healthy again,
        CLEAR_READINGS not yet reached), the time of the first healthy reading; else None."""
        now = self.clock() if now is None else now
        names = self._members(model)
        if not names:
            return None
        with self.lock:
            rows = [(m,) + self._one(m, now) for m in names]
        if all(r[2] is None for r in rows):
            return None
        states = [r[1] for r in rows]
        pick = next((r for r in rows if r[1] == UNHEALTHY), None) or next(
            (r for r in rows if r[1] == UNKNOWN and r[2] is not None), None
        ) or rows[0]  # fmt: skip
        name, state, reading, tr = pick
        reading = reading or {}
        since = cleared = None
        if state == UNHEALTHY:
            since = (tr or {}).get('since') or reading.get('degradedSince') or reading.get('readAt')
            if bad(reading) is False and (tr or {}).get('latched'):
                cleared = tr.get('clearAt') or reading.get('readAt')
        return {
            'state': UNHEALTHY
            if UNHEALTHY in states
            else OK
            if all(s == OK for s in states)
            else UNKNOWN,
            'status': reading.get('status'),
            'up30m': reading.get('up30m'),
            'degradedSince': since,
            'clearedAt': cleared,
            'readAt': reading.get('readAt'),
            'model': name,
        }

    def ended_episode(self, model, now=None):
        """The latest episode of this model (or a pair member) that ended in the last
        ENDED_SECONDS: {'model', 'since', 'end'}, or None."""
        now = self.clock() if now is None else now
        names = set(self._members(model))
        with self.lock:
            found = [
                dict(e)
                for e in self.ended
                if e['model'] in names and 0 <= now - e['end'] <= ENDED_SECONDS
            ]
        return max(found, key=lambda e: e['end']) if found else None

    # -- fetching

    def due(self, now):
        """When the next fetch is due (inf when off)."""
        if not self.enabled:
            return math.inf
        with self.lock:
            if self.next_at is None:
                self.next_at = now + self.rng.uniform(0, FIRST_JITTER)
            return self.next_at

    def refresh(self, now=None):
        """One fetch. True when a new file was taken; on any failure the last good one stays
        (and goes stale by its own read_at)."""
        now = self.clock() if now is None else now
        try:
            status, raw = self.transport(request())
        except Exception as e:  # no answer: offline, DNS, TLS, timeout
            log.info('Serving health: no answer (%s)', type(e).__name__)
            return self._done(now, 'unavailable')
        if status != 200 or not raw:
            log.info('Serving health: HTTP %s', status)
            return self._done(now, 'not_ready' if status in (404, 503) else 'http')
        try:
            doc = json.loads(raw)
        except ValueError:
            doc = None
        if not self.ingest(doc, now):
            log.warning('Serving health: the file failed its checks; keeping the last good one')
            return self._done(now, 'invalid')
        return self._done(now, None)

    def _done(self, now, error):
        wait = NOT_READY_SECONDS if error == 'not_ready' else POLL_SECONDS
        with self.lock:
            self.tried_at, self.error = now, error
            if error is None:
                self.fetched_at = now
            self.next_at = now + wait + self.rng.uniform(-POLL_JITTER, POLL_JITTER)
        return error is None

    def loop(self, stop):
        """The fetch loop (its own thread: a slow or missing website never holds anything up)."""
        while not stop.is_set():
            now = self.clock()
            due = self.due(now)
            if due <= now:
                try:
                    self.refresh(now)
                except Exception:
                    log.exception('Serving health refresh failed')
                    self._done(now, 'unavailable')
                continue
            stop.wait(min(max(1.0, due - now), 600))

    def status(self, now=None):
        now = self.clock() if now is None else now
        with self.lock:
            return {
                'enabled': self.enabled,
                'readAt': self.read_at,
                'fresh': self._fresh(self.read_at, now),
                'fetchedAt': self.fetched_at,
                'triedAt': self.tried_at,
                'error': self.error,
            }


# -- words ------------------------------------------------------------------------------------


def settling(view):
    """True while `view` is held only by the hysteresis: OpenRouter's current reading is healthy
    again and BloomGauge waits for one more healthy reading (view's 'clearedAt')."""
    return isinstance(view, dict) and view.get('state') == UNHEALTHY and finite(
        view.get('clearedAt'))


def describe(view, catalog=None, action='restarting anything'):
    """One sentence for the stall card, the activity log and the notice, or None unless `view`
    (ServingHealth.view) says 'unhealthy'. catalog: Optimizer.catalog, for the display name.
    While it settles (settling()), the sentence says when the mark ended and that BloomGauge
    waits a few minutes before `action`."""
    if not isinstance(view, dict) or view.get('state') != UNHEALTHY:
        return None
    name = label(view.get('model'), catalog)
    since = view.get('degradedSince')
    at = ' since %s' % clock_time(since) if finite(since) else ''
    status, up30m = view.get('status'), view.get('up30m')
    if settling(view):
        return 'OpenRouter marked Darkbloom’s %s as degraded%s until %s; BloomGauge is waiting a ' \
            'few minutes to be sure it’s back before %s.' % (
                name, ' from %s' % clock_time(since) if finite(since) else '',
                clock_time(view['clearedAt']), action)  # fmt: skip
    if status == 0 and finite(up30m) and up30m < UP30M_MIN:
        return (
            'OpenRouter shows Darkbloom’s %s answering only %d%% of its requests over the last '
            '30 minutes%s, so it is sending fewer requests.' % (name, math.floor(up30m), at)
        )
    return 'OpenRouter has marked Darkbloom’s %s as degraded%s, so it is sending fewer ' \
        'requests.' % (name, at)  # fmt: skip


def notice_text(view, catalog=None):
    """The one calm notice of an episode (stall_control.serving_notice), or None unless `view`
    says 'unhealthy'."""
    text = describe(view, catalog)
    if text and settling(view):
        return '%s Nothing on this Mac needs fixing.' % text  # it already says BloomGauge waits
    return '%s %s Nothing on this Mac needs fixing.' % (text, NOTICE_WORDS) if text else None


# -- the stall ladder's wait ------------------------------------------------------------------

# Steps the wait holds, and the triggers it never holds: your own restart (Why not earning?), and
# B23's restart for a lost base reward (Darkbloom's eligibility, not OpenRouter's traffic).
# stall_recovery.REPEAT_PROBE_WORDS (this module imports none of the ladder's; a test pins it).
REPEAT_WORDS = 'Sending another test request while waiting for the restart.'
HELD_STEPS = ('restart', 'escape')
FREE_TRIGGERS = ('user', 'base')


def stall_wait(result, health, now, holds_escape=False, catalog=None):
    """Stall ladder (stall_control.py, guardian_modes' Autopilot path), after network_health's
    wait: while OpenRouter has this model marked unhealthy, no restart, since it doesn't bring
    OR's traffic back; wait with a reason naming it. A test request still goes (free, and it shows
    whether routing to this Mac works). Leaving the model stays allowed: the escape is held only
    where the caller would turn it into a hold anyway (`holds_escape`: the Manager on, the
    Guardian's scope, Autopilot), so that hold's "stopped trying" notice doesn't go out for
    OpenRouter's traffic; in the old demand mode the escape goes as before, and the class
    drought's escape always goes (the Manager's trip ends and goes home). After an episode ends, a
    held step for a silence that began before its end waits AFTER_SECONDS plus this install's
    jitter, so the Macs that were quiet on it don't all restart the minute it clears. catalog:
    Optimizer.catalog, for the model's display name."""
    step = result.get('step') if isinstance(result, dict) else None
    # Beta 54: the ladder waiting for its restart (stall_recovery: 'waiting' with a 'restartAt',
    # its test requests still going) is held as the restart itself would be, so its status line
    # never promises a restart OpenRouter's state would hold.
    waiting = bool(
        isinstance(result, dict) and result.get('waiting') and step in (None, 'probe')
    )
    if (
        (step not in HELD_STEPS and not waiting)
        or health is None
        or result.get('trigger') in FREE_TRIGGERS
    ):
        return result
    if step == 'escape' and (result.get('trigger') == 'drought' or not holds_escape):
        return result
    model = result.get('model')
    try:
        # One reading: the fetch thread can change the state between two calls (describe() is
        # None unless the view itself says unhealthy).
        action = 'restarting' if step == 'restart' or waiting else 'switching models'
        view = health.view(model, now)
        text = (
            describe(view, catalog, 'restarting anything' if action == 'restarting' else action)
            if view
            else None
        )
        view = view if text else None
        ended = None if view else health.ended_episode(model, now)
    except Exception:
        log.exception('Serving health unavailable to the stall ladder')
        return result
    if view:
        probe = waiting and step == 'probe'
        reason = (
            # Settling: the sentence already says BloomGauge waits a few minutes.
            text
            if settling(view)
            else text
            + ' Not %s: nothing to fix on this Mac. Waiting for OpenRouter to send requests '
            'again.' % action
        )
        if probe and REPEAT_WORDS in (result.get('reason') or ''):
            # 58: a repeat test request keeps stall_recovery's marker, which G11 excludes by.
            reason = REPEAT_WORDS + ' ' + reason
        return {
            **result,
            'step': 'probe' if probe else None,
            'restartAt': None,
            'servingHealth': view,
            'reason': reason,
        }
    start = result.get('episodeStart')
    if not ended or not finite(start) or start >= ended['end']:
        return result
    due = ended['end'] + AFTER_SECONDS + (getattr(health, 'jitter', 0) or 0)
    if now >= due:
        return result
    return {
        **result,
        'step': 'probe' if waiting and step == 'probe' else None,
        'restartAt': (
            max(due, result['restartAt']) if finite(result.get('restartAt')) else due
        ) if step == 'restart' or waiting else result.get('restartAt'),
        'servingEnded': ended,
        'reason': 'OpenRouter sent fewer requests to Darkbloom’s %s from %s to %s. Not %s yet: '
        'waiting until %s to see whether work comes back by itself.'
        % (
            label(ended['model'], catalog),
            clock_time(ended['since']) if finite(ended.get('since')) else 'earlier',
            clock_time(ended['end']),
            action,
            clock_time(due),
        ),
    }


def shadow_input(health, model, now):
    """G11's network.servingHealth (guardian_shadow_plan): {'state', 'since', 'end', 'jitter'}
    for the serving selection, or None without a reader. 'end' is the latest ended episode's
    end, while the state isn't unhealthy."""
    if health is None or not model:
        return None
    state = health.state(model, now)
    view = health.view(model, now) if state == UNHEALTHY else None
    ended = None if state == UNHEALTHY else health.ended_episode(model, now)
    return {
        'state': state,
        'since': (view or {}).get('degradedSince'),
        'end': (ended or {}).get('end'),
        'jitter': number(getattr(health, 'jitter', None)),
    }
