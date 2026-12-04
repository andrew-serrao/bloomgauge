"""Daily reliability counts (beta 55; Andrew OK'd the field Tue Oct 6; wire format "DAILY-ONLY
v1" by BK Release and Strategy Lab, work/reliability/WIRE-FORMAT.md; method:
work/strategy-lab-2026-10-01/RELIABILITY-METHOD.md §5). In the app they are part of "anonymous
usage data", with a link to the privacy notice for the details: no new wording.

What is counted, from this Mac's OWN row in Darkbloom's public /v1/stats (the collector fetches
it every 60 s; the listener `on_network` reads each fetch, as guardian_report.PeerWarmth does):
per 10-minute window of the US Central day, per model, from the window's two ends (its first
and last fetch; WIRE-FORMAT "DECIDED Oct 6"):
- a window counts only when the row is listed live (status online or serving) at both ends
  with the same public `current_model`; a window where the model changed, or the Mac came or
  went, is dropped from all three counts;
- online: such a window. With nothing loaded at both ends it goes under the model "none",
  online only;
- eligible: online with a model, `runtime_verified` not False and `trust_level` not
  "untrusted" at both ends, and no rise in `failed_challenges` or
  `generation_errors_after_output` from the first end to the last (public fields only);
- serving: eligible, and `requests_served` rose across the window or a fetch said serving.
The day's windows are summed per model: 0-144 of each count, eligible <= online, serving <=
eligible. Only those daily sums are kept, plus the two end readings of the window still open;
nothing per hour, per minute, per request or per id is kept for long or sent, and provider ids
are compared in memory only.

    POST ENDPOINT  {"schema": 1, "day", "dedupe", "appVersion", "class": {"chipFamily",
                    "memoryBand"}, "mode", "models": [{"model", "online", "eligible",
                    "serving"}, ...]}

Exactly those keys (the site refuses unknown ones with 400), at most MAX_ROWS rows (each model
once, "none" among them; the models with the most eligible windows stay), at most 8 KB.
`dedupe` is HMAC-SHA256 with the app's random daily update code (Updates.swift, UserDefaults
BloomDailyUpdateCode) as the key over "reliability-v1": never the code itself; a copy without
one (a run from source, or no update check yet today) makes a random code of its own. The code
is fixed when a day's report is first built and kept until that day is done, so every retry
carries the same `dedupe` (the site's 409 then catches a stored report whose answer was lost).
`mode`: "managed" when BloomGauge ran the model most of the day's online windows (the Manager,
Only my rules, or Autopilot), else "unmanaged" (manual, a schedule, or stopped). `class`: the
same chip family and memory band as pay summaries; nothing goes out before both are known.

Sending (`tick`, from the collector's opportunity loop like pay summaries): once per Central day,
for the day before, from a random moment in the first hours of the day (SEND_DELAY: not every
Mac at midnight); a day older than that (the site accepts yesterday and the day before) is
dropped. Answers: 201 stored and 409 already received are both done for that day (409 is never
retried); 400 is logged and dropped; 413 drops the rows without eligible windows and tries once
more, then drops the day; 429, 503, other 5xx or no answer wait (RETRY_DELAYS, then daily).

Consent: the one "Share anonymous usage data" switch (feature_counts.FeatureCounts.on: a new
install's Agree, the switch, or optional usage sharing on an updated install). Off: nothing is
counted, and the day being counted and anything waiting are deleted at once (the switch calls
`sync`) or at the next fetch or minute. The setup preview (enabled=False) and a test build
(installation.test_build) keep and send nothing. State: FILE next to the history (atomic
writes), two or three days of sums at most.
"""

import datetime
import hmac
import json
import logging
import os
from pathlib import Path
import plistlib
import re
import secrets
import subprocess
import tempfile
import threading
import time

import installation
import site_post

log = logging.getLogger('bloom.reliability_counts')

ENDPOINT = 'https://bloomgauge.io/api/reliability/v1'
FILE = 'reliability-counts-v1.json'
USER_AGENT = 'BloomReliability/1.0'
TIMEOUT = 15
MAX_BODY = 8 * 1024
MAX_ROWS = 11  # ten models and "none"
MAX_WINDOWS = 144  # a day of 10-minute windows
WINDOWS_PER_HOUR = 6
WINDOW_SECONDS = 600
SCHEMA = 1
DEDUPE_MESSAGE = b'reliability-v1'
DAILY_CODE_KEY = 'BloomDailyUpdateCode'
NONE_MODEL = 'none'  # an online window with nothing loaded (counts toward the rows cap)
# From midnight Central: not before SEND_DELAY[0], at a random moment up to SEND_DELAY[1].
SEND_DELAY = (15 * 60, 3 * 3600)
RETRY_DELAYS = (300, 1800, 7200)  # 429, 503, other 5xx or no answer; then once a day
RETRY_DAILY = 86400
LIVE = ('online', 'serving')
# What the Guardian's scope says now. 'kept' (beta 59, Andrew Oct 9: "keep this Mac earning is
# essentially a BloomGauge feature, not just the manager"): Manual with Keep this Mac earning
# keeping the model running. From 59 on those days count as managed: a one-time step in the
# managed/unmanaged series (before 59 they were 'manual', so unmanaged).
MODES = ('manager', 'rules', 'manual', 'autopilot', 'kept')
MANAGED = ('manager', 'rules', 'autopilot', 'kept')  # BloomGauge chose or kept the model
WIRE_MODES = ('managed', 'unmanaged')
# feature_counts.ZONE: US Central days, as the owner page and the daily code count them.
try:
    from zoneinfo import ZoneInfo

    ZONE = ZoneInfo('America/Chicago')
except Exception:
    ZONE = datetime.timezone.utc

ROOT = Path(__file__).resolve().parent
MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/+-]{0,199}')
HEX32 = re.compile(r'[0-9a-f]{32}')


def central(at):
    return datetime.datetime.fromtimestamp(at, ZONE)


def central_day(at):
    """The US Central calendar day of a time.time() value, as YYYY-MM-DD."""
    return central(at).date().isoformat()


def day_before(day):
    return (datetime.date.fromisoformat(day) - datetime.timedelta(days=1)).isoformat()


def day_start(day):
    """When the Central day `day` begins, as Unix seconds."""
    return datetime.datetime.combine(
        datetime.date.fromisoformat(day), datetime.time(), tzinfo=ZONE
    ).timestamp()


def window_of(at):
    """(Central day, hour 0..23, window 0..5) of a time."""
    t = central(at)
    return t.date().isoformat(), t.hour, min(WINDOWS_PER_HOUR - 1, t.minute // 10)


def dedupe(code):
    """HMAC-SHA256 keyed with the daily code over "reliability-v1", lowercase hex: what the site
    gets instead of the code (it hashes this again under a key that rotates daily, 48 h)."""
    return hmac.new(code.encode('ascii'), DEDUPE_MESSAGE, 'sha256').hexdigest()


def mode_of(scope, kept=False):
    """The Guardian's scope (guardian_modes.SCOPES) as one of MODES. `kept`: Keep this Mac
    earning is on and the Guardian keeps the model (or a set it started) running, which makes a
    Manual Mac 'kept'. 'rules' (Only my rules) was retired in beta 58 and is never returned; it
    stays in MODES so stored days still read."""
    if scope == 'autopilot':
        return 'autopilot'
    if scope == 'manager':
        return 'manager'
    if scope == 'manual' and kept:
        return 'kept'
    return 'manual'  # manual without it, schedule, stopped, or no reading yet


def wire_mode(mode):
    """The wire's mode for one of MODES."""
    return 'managed' if mode in MANAGED else 'unmanaged'


def bundle_id(resources=ROOT):
    """The app's CFBundleIdentifier (local.bloom.dashboard[.beta]), or None from source."""
    try:
        value = plistlib.loads((Path(resources).parent / 'Info.plist').read_bytes()).get(
            'CFBundleIdentifier'
        )
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9.-]{1,120}', value):
        return value
    return None


def app_daily_code(day, domain=None):
    """The app's random daily update code for `day` (Updates.swift keeps {day, code} in its
    UserDefaults, made new with each US Central day), read with `defaults export`; None when
    there is none for that day, from source, or on any error."""
    domain = bundle_id() if domain is None else domain
    if not domain:
        return None
    try:
        out = subprocess.run(
            ['/usr/bin/defaults', 'export', domain, '-'],
            capture_output=True,
            timeout=5,
            check=False,
        ).stdout
        saved = plistlib.loads(out).get(DAILY_CODE_KEY)
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
        return None
    if (
        isinstance(saved, dict)
        and set(saved) == {'day', 'code'}
        and saved['day'] == day
        and isinstance(saved['code'], str)
        and HEX32.fullmatch(saved['code'])
    ):
        return saved['code']
    return None


def _transport(url, body, headers, timeout):
    """One POST to ENDPOINT (site_post.post: no proxy, no redirects, only the status read)."""
    if url != ENDPOINT or not isinstance(body, bytes) or len(body) > MAX_BODY:
        raise ValueError('Invalid reliability counts request.')
    return site_post.post(url, body, headers, timeout, USER_AGENT)


def _time(value):
    return value if type(value) in (int, float) and 0 <= value < 1e11 else None


def _day(value):
    if not isinstance(value, str):
        return None
    try:
        return value if datetime.date.fromisoformat(value).isoformat() == value else None
    except ValueError:
        return None


def _flag(value):
    return 1 if value is True or value == 1 else 0


def _counter(value):
    return value if type(value) in (int, float) and value >= 0 else None


def _count(value):
    return value if type(value) is int and 0 <= value <= MAX_WINDOWS else 0


def reading(row):
    """One fetch's reading of this Mac's row, kept for a window's ends: [live, model or None,
    healthy, failed_challenges, generation_errors_after_output, requests_served]. healthy:
    runtime_verified not False and trust_level not "untrusted". row None: not listed."""
    if not isinstance(row, dict):
        return [0, None, 0, None, None, None]
    model = row.get('current_model')
    model = model if isinstance(model, str) and MODEL.fullmatch(model) else None
    healthy = row.get('runtime_verified') is not False and row.get('trust_level') != 'untrusted'
    return [
        int(row.get('status') in LIVE),
        model,
        int(healthy),
        _counter(row.get('failed_challenges')),
        _counter(row.get('generation_errors_after_output')),
        _counter(row.get('requests_served')),
    ]


def _reading(value):
    """A saved reading, checked, or None."""
    if type(value) is not list or len(value) != 6:
        return None
    model = value[1]
    if model is not None and not (isinstance(model, str) and MODEL.fullmatch(model)):
        return None
    return [_flag(value[0]), model, _flag(value[2])] + [_counter(v) for v in value[3:6]]


def _rose(first, last):
    return first is not None and last is not None and last > first


def window_counts(entry):
    """(model, online, eligible, serving) of one window from its two ends (the same fetch when
    it has one), or None when it doesn't count: not listed live at both ends, or a different
    model at each. model is NONE_MODEL for nothing loaded (online only)."""
    first, last = entry['a'], entry['z']
    if not (first[0] and last[0]) or first[1] != last[1]:
        return None
    model = first[1]
    if model is None:
        return NONE_MODEL, 1, 0, 0
    eligible = int(
        bool(first[2] and last[2])
        and not _rose(first[3], last[3])
        and not _rose(first[4], last[4])
    )
    serving = int(eligible and (_rose(first[5], last[5]) or entry.get('s') == 1))
    return model, 1, eligible, serving


def fresh():
    return {
        'schema': SCHEMA,
        # day -> {'models': {model: [online, eligible, serving]} (the day's closed windows,
        #         summed), 'modes': {mode: windows}, 'open': the window still being read
        #         ({'k': 'H-W', 'a': first reading, 'z': last reading, 's': said serving}) or
        #         None}
        'days': {},
        'sentFor': None,  # the last day a report went out for (201 or 409)
        'sendAt': None,  # the earliest moment today's report (for the day before) may go
        'retryAt': None,
        'attempts': 0,
        'trimmed': False,  # a 413: the rows were trimmed once; a second one drops the day
        'codes': {},  # report day -> the daily code its dedupe is keyed with, until it is done
    }


def _empty_day():
    return {'models': {}, 'modes': {}, 'open': None}


def clean(value):
    """A saved state, checked; ValueError when it can't be trusted."""
    if type(value) is not dict or value.get('schema') != SCHEMA:
        raise ValueError('Invalid reliability counts state.')
    state = fresh()
    days = value.get('days')
    if type(days) is dict:
        for day, saved in days.items():
            if not _day(day) or type(saved) is not dict:
                continue
            entry = _empty_day()
            models = saved.get('models') if type(saved.get('models')) is dict else {}
            for model, counts in models.items():
                if not (
                    isinstance(model, str)
                    and (model == NONE_MODEL or MODEL.fullmatch(model))
                    and type(counts) is list
                    and len(counts) == 3
                ):
                    continue
                online = _count(counts[0])
                eligible = 0 if model == NONE_MODEL else min(online, _count(counts[1]))
                entry['models'][model] = [online, eligible, min(eligible, _count(counts[2]))]
            modes = saved.get('modes') if type(saved.get('modes')) is dict else {}
            entry['modes'] = {
                m: n for m, n in modes.items() if m in MODES and type(n) is int and n > 0
            }
            open_ = saved.get('open')
            if type(open_) is dict:
                key = open_.get('k')
                first, last = _reading(open_.get('a')), _reading(open_.get('z'))
                if (
                    isinstance(key, str)
                    and re.fullmatch(r'\d{1,2}-[0-5]', key)
                    and int(key.split('-')[0]) <= 23
                    and first is not None
                    and last is not None
                ):
                    entry['open'] = {'k': key, 'a': first, 'z': last, 's': _flag(open_.get('s'))}
            state['days'][day] = entry
    state['sentFor'] = _day(value.get('sentFor'))
    state['sendAt'] = _time(value.get('sendAt'))
    state['retryAt'] = _time(value.get('retryAt'))
    attempts = value.get('attempts')
    state['attempts'] = attempts if type(attempts) is int and 0 <= attempts <= 1000 else 0
    state['trimmed'] = value.get('trimmed') is True
    codes = value.get('codes') if type(value.get('codes')) is dict else {}
    state['codes'] = {
        day: code
        for day, code in codes.items()
        if _day(day) and isinstance(code, str) and HEX32.fullmatch(code)
    }
    return state


def close_window(day_state):
    """Add the open window's counts (window_counts) to the day's sums and forget its readings.
    True when something changed."""
    entry = day_state.get('open')
    if entry is None:
        return False
    day_state['open'] = None
    counted = window_counts(entry)
    if counted is None:
        return True
    model, online, eligible, serving = counted
    counts = day_state['models'].setdefault(model, [0, 0, 0])
    counts[0] = min(MAX_WINDOWS, counts[0] + online)
    counts[1] = min(counts[0], counts[1] + eligible)
    counts[2] = min(counts[1], counts[2] + serving)
    return True


def model_rows(day_state):
    """The wire's `models` rows for one day: per model the day's windows online, eligible and
    serving (0-MAX_WINDOWS, eligible <= online, serving <= eligible), at most MAX_ROWS rows
    (the most eligible stay; "none" is a model here), each model once. The open window is
    not in them (close_window first for a day that is over)."""
    kept = sorted(
        day_state.get('models', {}).items(), key=lambda kv: (-kv[1][1], -kv[1][2], kv[0])
    )
    rows = []
    for model, (online, eligible, serving) in kept[:MAX_ROWS]:
        online = min(MAX_WINDOWS, online)
        eligible = 0 if model == NONE_MODEL else min(online, eligible)
        rows.append(
            {
                'model': model,
                'online': online,
                'eligible': eligible,
                'serving': min(eligible, serving),
            }
        )
    return rows


def day_mode(day_state):
    """The wire's mode: "managed" when a managed mode (MANAGED) ran most of the day's online
    windows, else "unmanaged" (none counted too)."""
    modes = day_state.get('modes') or {}
    if not modes:
        return 'unmanaged'
    return wire_mode(max(sorted(modes), key=lambda m: modes[m]))


def payload(day, code, version, meta, mode, rows):
    """The request body exactly as the wire format has it (every key, nothing more), at most
    MAX_BODY bytes: should the rows not fit, the ones with the fewest eligible windows are left
    out. ValueError when the version is unreadable, the code isn't a daily code, the class is
    unknown, or there is nothing to send."""
    if not isinstance(version, str) or not site_post.VERSION.fullmatch(version):
        raise ValueError('The app version is unreadable.')
    if not isinstance(code, str) or not HEX32.fullmatch(code):
        raise ValueError('No daily code.')
    if mode not in WIRE_MODES:
        raise ValueError('Invalid mode.')
    if not class_known(meta):
        raise ValueError('The class is not known.')
    order = sorted(rows, key=lambda r: (r['eligible'], r['online'], r['model']))  # smallest first
    while rows:
        body = json.dumps(
            {
                'schema': SCHEMA,
                'day': day,
                'dedupe': dedupe(code),
                'appVersion': version,
                'class': {'chipFamily': meta['chipFamily'], 'memoryBand': meta['memoryBand']},
                'mode': mode,
                'models': sorted(rows, key=lambda r: r['model']),
            },
            separators=(',', ':'),
            allow_nan=False,
        ).encode('utf-8')
        if len(body) <= MAX_BODY:
            return body
        smallest = order.pop(0)
        rows = [r for r in rows if r is not smallest]
    raise ValueError('Nothing to send.')


def class_known(meta):
    """The usage metadata names this Mac's chip family and memory band (never the fallbacks
    'Other' / 'unknown')."""
    return (
        isinstance(meta, dict)
        and isinstance(meta.get('chipFamily'), str)
        and meta['chipFamily'] not in ('', 'Other')
        and isinstance(meta.get('memoryBand'), str)
        and meta['memoryBand'] not in ('', 'unknown')
    )


class ReliabilityCounts:
    """One per collector. `directory`: where FILE lives (None: memory only, as in tests).
    `sharing`: () -> True while the "Share anonymous usage data" switch is on (anything else, or
    an error: off). `self_ids`: () -> this Mac's provider ids (collector.network_self_ids).
    `mode`: () -> one of MODES now. `metadata`: () -> {'chipFamily', 'memoryBand'}
    (usage_integration.metadata). `enabled` False (the setup preview), or a test build
    (installation.test_build): nothing is kept or sent. `network_enabled` False: counts may be
    kept, nothing is sent. Tests inject `transport` (url, body, headers, timeout) -> status,
    `now`, `version`, `daily_code` (day) -> the app's code or None, and `random_delay` () ->
    seconds in SEND_DELAY."""

    def __init__(
        self,
        directory,
        sharing=None,
        self_ids=None,
        mode=None,
        metadata=None,
        enabled=True,
        network_enabled=True,
        transport=None,
        now=None,
        version=None,
        daily_code=None,
        random_delay=None,
    ):
        self.path = Path(directory) / FILE if directory else None
        self.sharing = sharing
        self.self_ids = self_ids
        self.mode = mode
        self.metadata = metadata
        self.enabled = enabled is True and not installation.test_build()
        self.network_enabled = network_enabled is True
        self.transport = transport or _transport
        self.now = now or time.time
        self.version = site_post.app_version() if version is None else version
        self.daily_code = daily_code or app_daily_code
        self.random_delay = random_delay or (
            lambda: SEND_DELAY[0] + secrets.randbelow(SEND_DELAY[1] - SEND_DELAY[0])
        )
        self.lock = threading.RLock()
        self.sending = threading.Lock()
        self.closed = False
        self.save_failed = False
        self.state = fresh()
        if not self.enabled or self.path is None:
            return
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return
        except OSError:
            raw = None
        try:
            self.state = clean(json.loads(raw))
        except (ValueError, TypeError, UnicodeError):
            log.warning('Reliability counts start over: their file could not be read')
            self.state = fresh()

    # -- state ------------------------------------------------------------------------------

    def on(self):
        try:
            return self.enabled and self.sharing is not None and self.sharing() is True
        except Exception:
            return False

    def counting(self):
        with self.lock:
            return not self.closed and self.on()

    def _save(self):
        if self.path is None:
            return
        data = json.dumps(self.state, separators=(',', ':'), allow_nan=False).encode()
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            handle, temporary = tempfile.mkstemp(
                prefix='.reliability-counts-', dir=self.path.parent
            )
            with os.fdopen(handle, 'wb') as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, self.path)
            temporary = None
            self.save_failed = False
        except OSError:
            if not self.save_failed:
                log.warning('Reliability counts could not be saved; they stay in memory')
            self.save_failed = True
        finally:
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass

    def _discard(self):
        """Under the lock, while off: nothing counted or waiting is kept (FILE is deleted)."""
        if self.closed or not self.enabled:
            return
        if self.state == fresh():
            return
        self.state = fresh()
        if self.path is None:
            return
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            log.warning('Reliability counts could not be deleted; they are not sent')

    def sync(self):
        """The switch may have changed (feature_counts.set_on, usage_integration): off deletes
        what isn't sent."""
        with self.lock:
            if not self.counting():
                self._discard()

    def _keep_days(self, now):
        """Under the lock: only today, the day before (the report) and, while its report is
        still allowed, the day before that; a pinned code goes with its day. The open window
        of a day that is over is closed into its sums."""
        today = central_day(now)
        allowed = {today, day_before(today), day_before(day_before(today))}
        days = self.state['days']
        for day in list(days):
            if day not in allowed:
                del days[day]
            elif day != today:
                close_window(days[day])
        for day in list(self.state['codes']):
            if day not in days:
                del self.state['codes'][day]

    # -- the /v1/stats listener -------------------------------------------------------------

    def own_row(self, providers):
        """This Mac's row in a /v1/stats provider list (a live one first), or None."""
        try:
            found = self.self_ids() if self.self_ids else ()
            ids = frozenset(i for i in found if isinstance(i, str) and i)
        except Exception:
            return None
        if not ids or not isinstance(providers, list):
            return None
        mine = [p for p in providers if isinstance(p, dict) and p.get('id') in ids]
        if not mine:
            return None
        mine.sort(key=lambda p: (p.get('status') in LIVE, p.get('status') == 'serving'))
        return mine[-1]

    def on_network(self, key, data, at):
        """Network.listeners hook; runs on the /v1/stats fetch thread. One reading per fetch."""
        if key != 'stats' or not isinstance(data, dict) or type(at) not in (int, float):
            return
        if not self.counting():
            with self.lock:
                self._discard()
            return
        row = self.own_row(data.get('providers'))
        self.record(at, reading(row), isinstance(row, dict) and row.get('status') == 'serving')

    def record(self, at, read, serving_now=False):
        """One reading into its 10-minute window: the first fetch of a window is its first end
        and every later one replaces its last end; the window before it is closed into the
        day's sums (close_window)."""
        day, hour, window = window_of(at)
        key = '%d-%d' % (hour, window)
        # The mode first, outside this lock: it takes the optimizer's (collector.reliability_mode),
        # which the opportunity loop may hold while it ticks other senders.
        mode = self._mode_now()
        with self.lock:
            if not self.counting():
                self._discard()
                return
            self._keep_days(at)
            days = self.state['days']
            state = days.setdefault(day, _empty_day())
            entry = state['open']
            changed = True
            if entry is None or entry['k'] != key:
                close_window(state)
                state['open'] = {'k': key, 'a': read, 'z': read, 's': 0}
                entry = state['open']
                if read[0]:
                    state['modes'][mode] = state['modes'].get(mode, 0) + 1
            elif entry['z'] != read:
                entry['z'] = read
            else:
                changed = False
            if serving_now and not entry['s']:
                entry['s'], changed = 1, True
            if changed:
                self._save()

    def _mode_now(self):
        try:
            mode = self.mode() if self.mode else None
        except Exception:
            mode = None
        return mode if mode in MODES else 'manual'

    # -- sending ----------------------------------------------------------------------------

    def _app_code(self, now):
        """The app's daily code for the sending day, or None. Outside the lock: it runs
        `defaults export`."""
        try:
            code = self.daily_code(central_day(now))
        except Exception:
            return None
        return code if isinstance(code, str) and HEX32.fullmatch(code) else None

    def _pin_code(self, day, app_code, now):
        """Under the lock: the code `day`'s dedupe is keyed with, fixed at its first attempt
        until the day is done: the app's for the day before's report, a random one of this
        copy's own otherwise (no app code, or a late report, so two reports sent on one day
        never share a dedupe)."""
        codes = self.state['codes']
        if day not in codes:
            own = app_code if day == day_before(central_day(now)) else None
            codes[day] = own or secrets.token_hex(16)
        return codes[day]

    def tick(self, now=None):
        """Send the day before's report when it is due: at most one request. Returns its status
        (None: nothing sent, or no answer). The collector's opportunity loop and tests call it."""
        if not self.sending.acquire(blocking=False):
            return None
        try:
            return self._tick(self.now() if now is None else now)
        finally:
            self.sending.release()

    def _due(self, now):
        """Under the lock: (day, its state) to report now, or None. Days already sent for, or
        too old for the site, are dropped."""
        state = self.state
        today = central_day(now)
        report_day = day_before(today)
        oldest = day_before(report_day)
        self._keep_days(now)
        if state['sentFor'] is not None and state['sentFor'] >= report_day:
            # Yesterday's went out already; older days have nothing left to say.
            for day in list(state['days']):
                if day <= state['sentFor']:
                    del state['days'][day]
            return None
        days = [
            d
            for d in sorted(state['days'])
            if d in (report_day, oldest) and state['days'][d]['models']
        ]
        if not days:
            return None
        day = days[0]  # the older first, while the site still accepts it
        start = day_start(today)
        if state['sendAt'] is None or not start <= state['sendAt'] < start + SEND_DELAY[1]:
            # A new sending day: its random moment, and yesterday's tries start over.
            state['sendAt'] = start + self.random_delay()
            state['retryAt'], state['attempts'], state['trimmed'] = None, 0, False
            self._save()
        if now < state['sendAt']:
            return None
        if state['retryAt'] is not None and state['retryAt'] > now + RETRY_DAILY:
            state['retryAt'] = now + RETRY_DAILY  # the clock was set back
            self._save()
        if state['retryAt'] is not None and now < state['retryAt']:
            return None
        return day, state['days'][day]

    def _tick(self, now):
        with self.lock:
            if not self.counting():
                self._discard()
                return None
            if not self.network_enabled or self.version is None:
                return None
            due = self._due(now)
            if due is None:
                return None
            pinned = due[0] in self.state['codes']
        # Outside the lock: the collector's own locks (usage metadata), then `defaults export`
        # only once the class is known (no shell-out every minute before hardware is read).
        try:
            meta = self.metadata() if self.metadata else {}
        except Exception:
            meta = {}
        if not class_known(meta):
            return None  # this Mac's class isn't known yet: later (never the fallbacks)
        app_code = None if pinned else self._app_code(now)
        with self.lock:
            if not self.counting():
                self._discard()
                return None
            due = self._due(now)
            if due is None:
                return None
            day, day_state = due
            code = self._pin_code(day, app_code, now)
            rows = model_rows(day_state)
            if self.state['trimmed']:
                rows = [r for r in rows if r['eligible'] or r['serving']] or rows[: len(rows) // 2]
            try:
                body = payload(day, code, self.version, meta, day_mode(day_state), rows)
            except ValueError:
                log.info('Reliability counts for %s not sent: nothing to send', day)
                self._done(day, sent=False)
                return None
            self.state['attempts'] += 1
            count = self.state['attempts']
            self.state['retryAt'] = now + (
                RETRY_DELAYS[count - 1] if count <= len(RETRY_DELAYS) else RETRY_DAILY
            )
            self._save()
        try:
            status = self.transport(ENDPOINT, body, {'Content-Type': 'application/json'}, TIMEOUT)
            status = status if type(status) is int else None
        except Exception:
            status = None
        del body
        with self.lock:
            if not self.counting():
                self._discard()
                return status
            if status in (201, 409):
                self._done(day, sent=True)
            elif status == 413:
                if self.state['trimmed']:
                    log.info('Reliability counts for %s too large twice; dropped', day)
                    self._done(day, sent=False)
                else:
                    self.state['trimmed'] = True
                    self.state['retryAt'] = now + RETRY_DELAYS[0]
                    self._save()
            elif status is not None and 400 <= status < 500 and status not in (408, 429):
                log.warning('Reliability counts for %s refused (%s); dropped', day, status)
                self._done(day, sent=False)
            else:
                log.info(
                    'Reliability counts for %s not stored yet (%s); trying again later',
                    day,
                    status or 'no answer',
                )
                self._save()
        return status

    def _done(self, day, sent):
        """Under the lock: that day is finished with, sent (201, 409) or dropped (400, 413 twice,
        nothing to send); its counts go, and the next day starts over."""
        state = self.state
        state['days'].pop(day, None)
        state['codes'].pop(day, None)
        if sent:
            state['sentFor'] = max(state['sentFor'] or '', day)
        state['retryAt'], state['attempts'], state['trimmed'] = None, 0, False
        self._save()

    def close(self):
        with self.lock:
            self.closed = True
