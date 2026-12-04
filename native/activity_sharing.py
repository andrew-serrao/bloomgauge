"""Detailed usage data (Andrew, Oct 27: "way more detailed tracking/logs of both my mac and other
users' bloomgauge ... every single action that bloomgauge takes ... connected to the users' mac
chip, amount of memory"): this Mac's event log (bloom_events.py) and an hourly summary of its
work, pay and readings, sent about once an hour to BloomGauge's own service so expected-pay
forecasts, and so switching decisions, get better for everyone. Design:
https://claude.ai/artifact/AhEw1g7bjhaBtfySfsikZh (Layer 2).

PSEUDONYMOUS, NOT ANONYMOUS, and every word in the app and on the privacy page says so: a random
ID links one Mac's log over time, and Darkbloom publishes each Mac's chip, memory and current
model, so a timed log can usually be matched to one public Darkbloom row.

    POST ENDPOINT  Authorization: Bearer <secret>
    {"schema": 1, "activityId": "<32 hex>", "mac": MAC, "events": [EVENT, ...], "hours": [HOUR, ...]}
    MAC    {"chip": "M5 Pro", "memoryGb": 48, "modelId": "Mac17,8" | null, "gpuCores": 20 | null,
            "formFactor": "laptop" | "desktop" | "unknown", "osMajor": 26, "appVersion": "1.65.0",
            "darkbloomVersion": "0.10.3" | null, "test": false}
    EVENT  {"t": <unix seconds>, "n": <0.. index within that second>, "e": "manager.decide",
            "f": {<field>: <word, model name or whole number>}}  (bloom_events.events_between:
            the guarded codes only, request IDs left out)
    HOUR   one hourly snapshot (activity_hours.py, #129), its column names as they are:
           {"hour": <unix seconds at the hour's start>, "schema": <its SCHEMA>, <HOUR_SENT: minutes
            awake/ready/serving/loading, CPU/GPU/memory/temperature, power and battery, first
            token, disk writes, base and paid micro-dollars, each a number or null>,
            "models": [{"model": <name>, <MODEL_SENT: ready/loaded/serving minutes, requests,
            prompt and output tokens and their p50/p90, paid jobs and micro-dollars, the
            network's active/queued/warm/routable for it>}]}
           A snapshot is sent again whenever it is rebuilt (credits arrive late), so the service
           replaces it whole.
    DELETE ENDPOINT  Authorization: Bearer <secret>  {"schema": 1, "activityId": "<32 hex>"}

Never: name, email, Darkbloom account or device ID, balances, the Mac's name or serial number,
prompts or replies, file paths, request IDs or anything typed. At most MAX_BODY a batch.

Consent (Andrew, Oct 27 14:39, cmsg_01Bjtdomw759pi5EBiprct2U1xEcnDHu7CK6P7HvHQR1pq; on by
default for everyone, Oct 28 01:38-01:39, cmsg_01Bjtdomw759pi5EBiprct2UDLdjZz8X4SuwcuUTgKhu6g and
cmsg_01Bjtdomw759pi5EBiprct2U3q2aY9wEiuyfYuAPjMELjs: "turn everyone on"):
- A new install: on with the setup screen's Agree (its consent line says so, with the privacy
  notice link; /api/setup's complete, collector.py) is `agree`. Nothing before setup finishes.
- An install updated from an older build: on by default once setup is done (`apply_default`),
  sending what happens from then on at once (Andrew's pick B, Oct 28 01:54), and told once by a
  notice on Overview (first of the one-time cards after "Earn more") with Turn off, a link to
  the switch and to what is sent; the page reports it seen (`notice`).
- A Mac that already said no to an older kind of sharing (`declined_before`: anonymous usage
  data, pay summaries or beta usage reports off) is on by default too while DEFAULT_AFTER_NO is
  True, but sends nothing until its notice, which says plainly that something changed
  (`noticeKind` 'changed'), has been on screen; then only what happens from then on.
- The switch in More → Settings → Privacy ("Share detailed usage data", `action`). The phone may
  turn it off, never on.
- Test builds send too, marked `test` (the design: Andrew's own Mac is included, and test rows
  can be filtered out). The setup preview (enabled=False) keeps and sends nothing.

Sending, from the collector's own thread (`loop`): about once an hour, as soon as an hour with its
pay covered is built (EARLY_GAP_SECONDS after the last send at the soonest); a failure tries again
after 1, 5 and 30 minutes, then hourly. Only events and hours after the moment of consent go
(`since`), and only what the service accepted moves the cursors, so nothing is sent twice in
the normal case and a retry replaces the same rows (the service keys them). Off stops sending at
once, even offline, and deletes this Mac's rows on the service: tried at once, then hourly until
it confirms (204, or 404: already gone); only then are the ID and secret forgotten. A new "on"
makes a new ID.

Answers (site_post.outcome): 2xx took it; 413 or another 4xx (but 404, 408 and 429) refuses this
batch for good, so the cursors move past it rather than sending it forever; 401/403 also forget
the ID, and the next send makes a new one; 404, 408, 429, 5xx, a redirect or no answer: later.
"""

import json
import logging
import math
import os
import platform
import re
import secrets
import subprocess
import threading
import time

import activity_hours
import bloom_events
import feature_counts
import installation
import one_time_cards
import site_post

log = logging.getLogger('bloom.activity_sharing')
# On by default for a Mac that said no to an older kind of sharing too (Andrew's call, asked Oct 28).
DEFAULT_AFTER_NO = True

ENDPOINT = 'https://bloomformac.com/api/activity/v1'
PRIVACY_URL = 'https://bloomgauge.io/privacy#detailed-usage-data'
CACHE_KEY = 'activity-sharing-v1'
ACTION_PATH = '/api/activity-sharing'
USER_AGENT = 'BloomActivitySharing/1.0'
TIMEOUT = 15
MAX_BODY = 64 * 1024
MAX_EVENTS = 400  # a batch; a longer backlog goes over the next sends
MAX_HOURS = 24
MAX_LIVE_MODELS = 32  # lib/activity-protocol.ts MAX_MODELS
# Turning it on also sends the hourly snapshots of the week before (Andrew, Oct 29), never from
# before Darkbloom's Oct 25 pay epoch. The service takes hours up to 8 days old
# (lib/activity-protocol.ts ACCEPT_PAST_SECONDS), so a batch never reaches back past 7.
PAST_SECONDS = 7 * 86400
PAST_EPOCH = 1792958400  # 2026-10-25 20:00 UTC (expected_pay.EPOCH)
SETTLE_SECONDS = 5  # events this new may still have a neighbour in the same second
SEND_SECONDS = 3600
# A newly paid hour goes as soon as it is built, not at this Mac's next hourly send, so Macs like
# yours sees it within minutes (Andrew, Oct 30: "make the lag less laggy"); never sooner than this
# after the last send. Builds land on each Mac's own 10-minute pass, so the fleet doesn't send at once.
EARLY_GAP_SECONDS = 300
# Live pay (Andrew, Oct 30): about every 5 minutes, this Mac's last 60 minutes per model loaded 30+
# minutes of it (activity_hours.ActivityHours.live), to LIVE_ENDPOINT with the same ID and secret,
# once a batch has made this ID known to the service. Never retried: the next one is 5 minutes away.
LIVE_ENDPOINT = ENDPOINT + '/live'
LIVE_SECONDS = 300
LIVE_UNKNOWN_SECONDS = 3600  # after a 404 (a service without it yet) or a refusal
LIVE_KEEP_SENT = 6  # live sends remembered, so this Mac's part of the pay file can be left out
LIVE_MAX_AGE = 900  # lib/activity-protocol.ts: the file uses a Mac's newest send this new
RETRY_SECONDS = (60, 300, 1800)
LOOP_SECONDS = 60
HOUR = 3600
ID = re.compile(r'[0-9a-f]{32}')
SECRET = re.compile(r'[0-9a-f]{64}')
VERSION = re.compile(r'\d{1,3}\.\d{1,3}\.\d{1,4}')
CHIP = re.compile(r'M\d{1,2}(?: Pro| Max| Ultra)?')
MODEL_ID = re.compile(r'[A-Za-z]{3,20}\d{1,3},\d{1,3}')
MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+-]{0,99}(?:/[A-Za-z0-9][A-Za-z0-9._+-]{0,99})?')
MAC_ONLY = 'Turn this on in BloomGauge on your Mac.'


class SharingError(Exception):
    """A switch change the Mac refused: 'phone' (the phone may only turn it off),
    'unavailable' (the setup preview)."""

    def __init__(self, status):
        super().__init__(MAC_ONLY if status == 'phone' else 'Not available here.')
        self.status = status
        self.http_status = 403 if status == 'phone' else 409


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _command(args):
    """The text a short system command prints, or '' (never raises)."""
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=5, check=False)
        return done.stdout if done.returncode == 0 else ''
    except Exception:
        return ''


def read_machine():
    """{'modelId', 'gpuCores', 'formFactor'} from the system, each None/'unknown' when unread:
    hw.model (e.g. Mac17,8), the GPU's core count, and laptop when a battery is present."""
    model = _command(['/usr/sbin/sysctl', '-n', 'hw.model']).strip()
    cores = re.search(r'"gpu-core-count"\s*=\s*(\d{1,3})', _command(
        ['/usr/sbin/ioreg', '-rd1', '-c', 'AGXAccelerator']))
    battery = _command(['/usr/bin/pmset', '-g', 'batt'])
    return {
        'modelId': model if MODEL_ID.fullmatch(model) else None,
        'gpuCores': int(cores.group(1)) if cores and 0 < int(cores.group(1)) <= 256 else None,
        'formFactor': ('laptop' if 'InternalBattery' in battery else 'desktop') if battery else 'unknown',
    }


# The snapshot columns sent: all but `built` (local), `hour` and `schema` (sent apart) and the
# Mac's context (chip, memory, macOS, version), which the batch's MAC holds once.
CONTEXT_COLUMNS = ('built', 'hour', 'schema', 'chip', 'memory_gb', 'os_major', 'app_version')
HOUR_SENT = tuple(n for n in activity_hours.HOUR_FIELDS if n not in CONTEXT_COLUMNS)
MODEL_SENT = tuple(n for n in activity_hours.MODEL_FIELDS if n not in ('hour', 'model'))


def _value(value):
    return value if _number(value) else None


def snapshot_rows(store, hour_from, cursor, limit):
    """Up to `limit` hourly snapshots (activity_hours.py) of hours from `hour_from` that were
    built after `cursor` (built, hour), in the order they were built: [(built, HOUR)]. Never
    raises; [] when the tables aren't there (the setup preview, a build without them)."""
    try:
        built, hour = int(cursor[0]), int(cursor[1])
        with store.h.lock:
            db = store.h.db
            rows = db.execute(
                'SELECT * FROM activity_hours WHERE hour>=? AND (built>? OR (built=? AND hour>?)) '
                'ORDER BY built,hour LIMIT ?',
                (int(hour_from), built, built, hour, int(limit)),
            ).fetchall()
            models = {}
            for row in rows:
                models[row['hour']] = db.execute(
                    'SELECT * FROM activity_hour_models WHERE hour=? ORDER BY ready_min DESC,model',
                    (row['hour'],),
                ).fetchall()
    except Exception:
        return []
    found = []
    for row in rows:
        if not _number(row['built']) or not _number(row['hour']):
            continue
        hourly = {'hour': int(row['hour']), 'schema': int(row['schema'] or 0)}
        hourly.update((n, _value(row[n])) for n in HOUR_SENT)
        hourly['models'] = [
            {'model': m['model'], **{n: _value(m[n]) for n in MODEL_SENT}}
            for m in models[row['hour']]
            if isinstance(m['model'], str) and MODEL.fullmatch(m['model'])
        ]
        found.append((int(row['built']), hourly))
    return found


def _transport(method, url, body, headers, timeout):
    return site_post.send(method, url, body, headers, timeout, USER_AGENT)


class ActivitySharing:
    """One per collector. `enabled` False (the setup preview): nothing kept or sent, no switch
    or ask. `network_enabled` False: nothing sent. Tests inject `transport` (method, url, body,
    headers, timeout) -> status, `now`, `events` (after, until, limit) -> bloom_events rows,
    `hours` (hour_from, cursor, limit) -> snapshot_rows, `paid_hour` () -> the newest hour built with
    its pay covered, `live` (now) -> ActivityHours.live and `machine` () -> read_machine()."""

    def __init__(
        self,
        collector,
        enabled=True,
        network_enabled=True,
        transport=None,
        now=None,
        events=None,
        hours=None,
        machine=None,
        paid_hour=None,
        live=None,
    ):
        self.collector = collector
        self.enabled = enabled is True
        self.network_enabled = network_enabled is True
        self.transport = transport or _transport
        self.now = now or time.time
        self.events = events or bloom_events.events_between
        self.hours = hours or self._own_hours
        self.paid_hour = paid_hour or self._newest_paid_hour
        self.live = live or self._own_live
        self.live_at = None  # when the next live send is due (not kept across restarts)
        self.live_sent = []  # [(sent at, until, {model: (USD, loaded hours)})] the service took
        self.machine = machine or read_machine
        self.test = installation.test_build()
        self.lock = threading.Lock()
        self._machine = None
        self.logged = None
        self.backlog = False

    # -- consent ----------------------------------------------------------------------------

    def _record(self):
        saved = self.collector.history.cache(CACHE_KEY)
        return saved if type(saved) is dict and saved.get('schema') == 1 else None

    def _save(self, record):
        self.collector.history.cache(CACHE_KEY, {**record, 'schema': 1})

    def choice(self):
        """'on', 'off', or None (never answered: an updated install not asked yet). Fails
        closed: a record that isn't a valid "on" is off."""
        saved = self._record()
        if saved is None:
            return None
        if saved.get('choice') == 'on' and self._identity(saved):
            return 'on'
        return 'off' if saved.get('choice') in ('on', 'off') else None

    @staticmethod
    def _identity(saved):
        return (
            type(saved) is dict
            and isinstance(saved.get('id'), str)
            and ID.fullmatch(saved['id'])
            and isinstance(saved.get('secret'), str)
            and SECRET.fullmatch(saved['secret'])
        )

    def on(self):
        return self.enabled and self.choice() == 'on'

    def undecided(self):
        """No answer yet, on a copy that can share: the Overview notice may show."""
        return self.enabled and self.choice() is None

    def declined_before(self):
        """The person already said no to another kind of sharing: anonymous usage data (No thanks
        or the switch), pay summaries (their own off) or beta usage reports (declined, or turned
        off). Such a Mac is never turned on by the notice. Fails closed: unreadable is a no."""
        try:
            counts = getattr(self.collector, 'feature_counts', None)
            if counts is not None and counts.state.get('choice') == 'off':
                return True
            pay = getattr(getattr(self.collector, 'pay_sharing', None), 'choice', None)
            if callable(pay) and pay() == 'off':
                return True
            invitation = self.collector.history.cache(feature_counts.USAGE_INVITATION_KEY) or {}
            if invitation.get('state') == 'declined':
                return True
            chose = getattr(getattr(self.collector, 'usage', None), 'invitation_path', None)
            return chose is not None and os.path.lexists(chose)
        except Exception:
            return True

    @staticmethod
    def _past_from(now):
        """The first hour a yes sends: a week back, never before the pay epoch."""
        return max(PAST_EPOCH, (int(now) - PAST_SECONDS) // HOUR * HOUR)

    def _fresh(self, now):
        return {
            'choice': 'on',
            'id': secrets.token_hex(16),
            'secret': secrets.token_hex(32),
            'since': now,
            'eventsAfter': now,
            'hoursAfter': self._past_from(now),  # the week before a yes, then on from there
            'past': True,
            'hoursCursor': [0, 0],  # (built, hour) of the last snapshot the service took
            'changedAt': now,
            'nextAt': now,
            'failures': 0,
            'lastSentAt': None,
            'lastError': None,
        }

    def _catch_up(self, saved):
        """A Mac sharing since before 1.65.2 (no 'past' in its record) sends the week before once
        (Andrew, Oct 29), unless it said no to sharing before. Hours it already sent go again and
        the service replaces them whole."""
        if 'past' in saved:
            return saved
        if saved.get('afterNo'):
            saved = {**saved, 'past': False}
        else:
            saved = {**saved, 'past': True, 'hoursCursor': [0, 0],
                     'hoursAfter': min(int(saved.get('hoursAfter') or 0) or 2 ** 62, self._past_from(self.now()))}
        self._save(saved)
        return saved

    def _owed(self, saved):
        """The IDs whose rows the service may still hold and must delete, oldest first."""
        owed = saved.get('owed') if saved else None
        return [o for o in owed if self._identity(o)][-3:] if isinstance(owed, list) else []

    def _turn_on(self):
        """On, with a new random ID and secret (nothing is sent here: `tick` sends). Deletions
        still owed for older IDs stay owed."""
        saved = self._record()
        if saved and saved.get('choice') == 'on' and self._identity(saved):
            return
        self._save({**self._fresh(self.now()), 'owed': self._owed(saved)})

    def _turn_off(self):
        """Off at once, even offline: nothing more is sent. This Mac's rows on the service are
        deleted from `tick` (within a minute when online), retried until it confirms."""
        saved, now = self._record(), self.now()
        owed = self._owed(saved)
        # Owed once a send was tried, not only once one was confirmed: a send that timed out (or
        # answered 5xx) may still have been stored (pay_sharing's `tried`, the same case).
        if (
            saved
            and saved.get('choice') == 'on'
            and self._identity(saved)
            and (saved.get('lastSentAt') or saved.get('tried'))
        ):
            owed.append({'id': saved['id'], 'secret': saved['secret']})
        self._save({'choice': 'off', 'changedAt': now, 'owed': owed[-3:]})

    def agree(self):
        """A new install's Agree on the setup screen: on, unless the person already chose. Not in
        a test build, whose setup screen leaves the usage line out (lib/setup-flow.ts): there
        only the card or the switch turns it on."""
        if self.enabled and not self.test and self.choice() is None:
            with self.lock:
                if self.choice() is None:
                    self._turn_on()
        return self.status()

    def answer(self, on):
        """The Overview card's Share (on) or No thanks (off), only while there is no answer."""
        if type(on) is not bool:
            raise ValueError('Choose on or off.')
        if self.enabled and self.choice() is None:
            with self.lock:
                if self.choice() is None:
                    self._turn_on() if on else self._turn_off()
        return self.status()

    def apply_default(self):
        """On by default for an updated install once setup is done, unless the person already
        chose, or said no to sharing before (DEFAULT_AFTER_NO). Marked `defaulted`, so the
        Overview notice says so once."""
        try:
            if not self.enabled or self.choice() is not None:
                return
            if (self.collector.history.cache('setup-v1') or {}).get('completed') is not True:
                return
            after_no = self.declined_before()
            if after_no and not DEFAULT_AFTER_NO:
                return
            with self.lock:
                if self.choice() is None:
                    self._save({**self._fresh(self.now()), 'defaulted': True, 'noticedAt': None,
                                'afterNo': after_no, 'owed': self._owed(self._record())})
        except Exception:
            log.debug('Detailed usage data default not applied', exc_info=True)

    @staticmethod
    def _held(saved):
        """On by default after an earlier no, its notice not yet seen: nothing is read or sent."""
        return bool(saved and saved.get('afterNo') and saved.get('defaulted')
                    and not _number(saved.get('noticedAt')))

    def _notice_due(self, saved):
        return bool(saved and saved.get('defaulted') and saved.get('choice') == 'on'
                    and not _number(saved.get('noticedAt')))

    def notice(self):
        """The Overview notice was on screen: it never shows again. A Mac held after an earlier no
        starts sending with what happens from now on, never the week before. Its Turn off is the switch."""
        with self.lock:
            saved, now = self._record(), self.now()
            if self._held(saved):
                self._save({**saved, 'noticedAt': now, 'since': now, 'eventsAfter': now,
                            'hoursAfter': (int(now) // HOUR + 1) * HOUR, 'past': False, 'nextAt': now})
            elif self._notice_due(saved):
                self._save({**saved, 'noticedAt': now})
        return self.status()

    def set_on(self, on):
        """The switch in More → Settings → Privacy, the person's own choice either way."""
        if type(on) is not bool:
            raise ValueError('Choose on or off.')
        if not self.enabled:
            raise SharingError('unavailable')
        with self.lock:
            self._turn_on() if on else self._turn_off()
        return self.status()

    def action(self, data, remote=False):
        """POST /api/activity-sharing {"enabled": bool} (the switch), {"notice": true} (the
        notice was on screen) or {"answer": bool} (the older ask card). The phone may turn it
        off, never on, and never answers for the Mac."""
        if not isinstance(data, dict) or len(data) != 1:
            raise ValueError('Choose on or off.')
        (key, value), = data.items()
        if key not in ('enabled', 'answer', 'notice') or type(value) is not bool:
            raise ValueError('Choose on or off.')
        if key == 'notice' and value is not True:
            raise ValueError('Choose on or off.')
        if remote and (value or key != 'enabled'):
            raise SharingError('phone')
        if key == 'notice':
            return self.notice()
        return self.answer(value) if key == 'answer' else self.set_on(value)

    def status(self, remote=False):
        """GET /api/activity-sharing: the switch, and whether the notice shows (`ask`)."""
        self.apply_default()
        saved = self._record() or {}
        return {
            'schema': 1,
            'available': self.enabled,
            'on': self.on(),
            'ask': False if remote else self.show(),
            # The notice's words: 'new' (on by default) or 'changed' (it said no to sharing before).
            'noticeKind': 'changed' if saved.get('afterNo') else 'new',
            # It sends the week before the yes (a Mac turned on before 1.65.2 doesn't).
            'past': bool(saved.get('past')) and not saved.get('afterNo'),
            'lastSentAt': saved.get('lastSentAt') if self.on() else None,
            'test': self.test,
            'privacyUrl': PRIVACY_URL,
        }

    # -- the Overview card (one_time_cards.ORDER: activity_sharing) ------------------------------

    @property
    def available(self):
        return self.enabled

    @property
    def state(self):
        """one_time_cards reads this: the notice seen (or a choice made) closes it for the rest of
        that day; on by default with the notice still due is open."""
        saved = self._record()
        if saved is None or self._notice_due(saved):
            return {'closed': False, 'closedAt': None}
        at = saved.get('noticedAt') if _number(saved.get('noticedAt')) else saved.get('changedAt')
        return {'closed': _number(at), 'closedAt': at if _number(at) else None}

    def retired(self):
        """Never shows again: no notice due, and none can come (a choice made, or a Mac that
        said no to sharing before and won't be turned on by default)."""
        saved = self._record()
        if self._notice_due(saved):
            return False
        return saved is not None or (not DEFAULT_AFTER_NO and self.declined_before())

    def show(self):
        """The notice shows: on by default and not yet seen, setup finished, its turn in line."""
        try:
            self.apply_default()
            if not (self.enabled and self._notice_due(self._record())):
                return False
            if (self.collector.history.cache('setup-v1') or {}).get('completed') is not True:
                return False
            return not one_time_cards.waiting(self.collector, 'activity_sharing', self.now())
        except Exception:
            return False

    # -- sending ------------------------------------------------------------------------------

    def _own_hours(self, hour_from, cursor, limit):
        hours = getattr(self.collector, 'activity_hours', None)
        if hours is None or not hours.enabled:
            return []
        return snapshot_rows(hours.store, hour_from, cursor, limit)

    def _own_live(self, now):
        hours = getattr(self.collector, 'activity_hours', None)
        if hours is None or not hours.enabled:
            return None
        return hours.live(now)

    def _newest_paid_hour(self):
        hours = getattr(self.collector, 'activity_hours', None)
        if hours is None or not hours.enabled:
            return None
        try:
            with hours.store.h.lock:
                row = hours.store.h.db.execute(
                    'SELECT max(hour) FROM activity_hours WHERE paid_micro IS NOT NULL'
                ).fetchone()
        except Exception:
            return None
        return row[0] if row and _number(row[0]) else None

    def _early(self, saved, now):
        """True when an hour with its pay covered was built since the last send, which went over
        EARLY_GAP_SECONDS ago and didn't fail."""
        if saved.get('failures') or not _number(saved.get('lastSentAt')):
            return False
        if now < saved['lastSentAt'] + EARLY_GAP_SECONDS:
            return False
        newest = self.paid_hour()
        return _number(newest) and newest > (saved.get('paidHourSent') or 0)

    def mac(self):
        if self._machine is None:
            try:
                self._machine = self.machine()
            except Exception:
                self._machine = {'modelId': None, 'gpuCores': None, 'formFactor': 'unknown'}
        with self.collector.lock:
            hardware = dict(self.collector.hardware or {})
        chip = hardware.get('chip')
        chip = chip.removeprefix('Apple ') if isinstance(chip, str) else ''
        memory = hardware.get('memoryTotalGB')
        try:
            os_major = int(platform.mac_ver()[0].split('.')[0])
        except (ValueError, IndexError):
            os_major = 0
        version = getattr(getattr(self.collector, 'usage', None), 'version', None)
        darkbloom = None
        try:
            darkbloom = self.collector.pay_sharing.darkbloom_version()
        except Exception:
            pass
        return {
            'chip': chip if CHIP.fullmatch(chip) else 'Other',
            'memoryGb': round(memory) if _number(memory) and 0 < memory <= 1024 else None,
            'modelId': self._machine.get('modelId'),
            'gpuCores': self._machine.get('gpuCores'),
            'formFactor': self._machine.get('formFactor') or 'unknown',
            'osMajor': os_major if 14 <= os_major <= 99 else 0,
            'appVersion': version if isinstance(version, str) and VERSION.fullmatch(version) else '0.0.0',
            'darkbloomVersion': darkbloom if isinstance(darkbloom, str) and VERSION.fullmatch(darkbloom) else None,
            'test': self.test,
        }

    @staticmethod
    def _encode(payload):
        return json.dumps(payload, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode()

    def batch(self, saved, now):
        """(payload, events cursor, hours cursor) for the next send: the oldest settled events
        after the cursor and the hourly snapshots built after its cursor (MAX_HOURS at most),
        kept under MAX_BODY. A batch only ever ends between two seconds, so a cursor never splits
        one."""
        settled = now - SETTLE_SECONDS
        events, seen = [], {}
        for seconds, name, fields in self.events(saved['eventsAfter'], settled, MAX_EVENTS):
            n = seen.get(seconds, 0)
            seen[seconds] = n + 1
            events.append({'t': int(seconds), 'n': n, 'e': name, 'f': fields})
        complete = len(events) < MAX_EVENTS  # everything up to `settled` is here
        if not complete and events[0]['t'] != events[-1]['t']:
            last = events[-1]['t']  # the limit may have cut this second: leave it for next time
            events = [e for e in events if e['t'] != last]
        cursor = saved.get('hoursCursor')
        cursor = cursor if type(cursor) is list and len(cursor) == 2 and all(map(_number, cursor)) else [0, 0]
        # Hours the service would refuse (past its 8 days, after a long time offline) are skipped.
        hour_from = max(int(saved['hoursAfter']), self._past_from(now))
        found = self.hours(hour_from, cursor, MAX_HOURS + 1)
        more = len(found) > MAX_HOURS
        found = found[:MAX_HOURS]
        hours = [hourly for _, hourly in found]
        payload = {'schema': 1, 'activityId': saved['id'], 'mac': self.mac(), 'events': events,
                   'hours': hours}
        while len(self._encode(payload)) > MAX_BODY:
            kept = payload['events']
            cut = kept[len(kept) // 2]['t'] if len(kept) > 1 else None
            if cut is not None and any(e['t'] < cut for e in kept):
                payload['events'] = [e for e in kept if e['t'] < cut]
                complete = False
            elif len(payload['hours']) > 1:
                payload['hours'] = payload['hours'][: len(payload['hours']) // 2]
            else:
                break  # one second or one hour over the limit: the service refuses it, and it moves on
        sent = payload['events']
        events_after = max(saved['eventsAfter'], settled) if complete else sent[-1]['t'] if sent else saved['eventsAfter']
        kept = len(payload['hours'])
        hours_cursor = [found[kept - 1][0], found[kept - 1][1]['hour']] if kept else cursor
        self.backlog = more or kept < len(found)  # the past week goes over the next sends
        return payload, events_after, hours_cursor

    def tick_live(self):
        """One live send, when one is due. Never raises."""
        if not (self.enabled and self.network_enabled):
            return
        try:
            now = self.now()
            if self.live_at is not None and now < self.live_at:
                return
            with self.lock:
                saved = self._record()
                if (
                    not saved
                    or saved.get('choice') != 'on'
                    or not self._identity(saved)
                    or self._held(saved)
                    or not saved.get('lastSentAt')  # the service doesn't know this ID yet
                ):
                    return
            self.live_at = now + LIVE_SECONDS
            found = self.live(now)
            if not found:
                return
            until, models = found
            models = [
                {'model': m['model'], 'loaded_min': m['loaded_min'], 'paid_micro': m['paid_micro'],
                 'paid_jobs': m['paid_jobs'], 'max_job_micro': max(0, min(m['max_job_micro'], m['paid_micro']))}
                for m in models
                if isinstance(m.get('model'), str) and MODEL.fullmatch(m['model'])
            ][:MAX_LIVE_MODELS]
            payload = {'schema': 1, 'activityId': saved['id'], 'mac': self.mac(), 'until': int(until),
                       'models': models}
            status = self._send('POST', payload, saved['secret'], LIVE_ENDPOINT)
            if site_post.outcome(status) == site_post.COUNTED:
                sent = {m['model']: (m['paid_micro'] / 1e6, m['loaded_min'] / 60) for m in models}
                with self.lock:
                    self.live_sent = (self.live_sent + [(now, int(until), sent)])[-LIVE_KEEP_SENT:]
            if site_post.outcome(status) == site_post.REFUSED or status == 404:
                self.live_at = now + LIVE_UNKNOWN_SECONDS
        except Exception:
            log.exception('Live pay could not be sent')

    def own_shared(self, model, generated):
        """This Mac's own part of the shared pay file on `model` (shared_pay.SharedPay.own), so
        Macs like yours leaves this Mac out: ({hour: (USD, loaded hours)} of the hourly snapshots
        the service took, (USD, loaded hours) of the live send the file built at `generated` used
        or None). Nothing while sharing is off, and nothing of a test build (the file leaves those
        out)."""
        with self.lock:
            saved = self._record()
            if self.test or not saved or saved.get('choice') != 'on' or not self._identity(saved):
                return {}, None
            cursor = saved.get('hoursCursor')
            after = saved.get('hoursAfter')
            sent = list(self.live_sent)
        live = None
        if _number(generated):
            took = [s for s in sent if s[0] <= generated and s[1] >= generated - LIVE_MAX_AGE]
            if took:
                live = took[-1][2].get(model)
        hours = {}
        built = cursor[0] if type(cursor) is list and len(cursor) == 2 and _number(cursor[0]) else 0
        store = getattr(getattr(self.collector, 'activity_hours', None), 'store', None)
        if built and store is not None:
            try:
                with store.h.lock:
                    rows = store.h.db.execute(
                        'SELECT m.hour,m.paid_micro,m.loaded_min FROM activity_hour_models m JOIN '
                        'activity_hours h ON h.hour=m.hour WHERE m.model=? AND m.paid_micro IS NOT '
                        'NULL AND m.loaded_min>0 AND h.built<=? AND h.hour>=?',
                        # Only hours a send could carry (batch's hour_from): a Mac that started
                        # sharing "from now on" never sent the hours before its hoursAfter.
                        (model, built, max(int(self.now()) - 27 * HOUR, int(after) if _number(after) else 0)),
                    ).fetchall()
                hours = {int(r[0]): (r[1] / 1e6, r[2] / 60) for r in rows}
            except Exception:
                hours = {}
        return hours, live

    def _send(self, method, payload, secret, url=ENDPOINT):
        try:
            return self.transport(
                method,
                url,
                self._encode(payload),
                {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + secret},
                TIMEOUT,
            )
        except Exception:
            return None

    def _note(self, method, status, now):
        if self.logged is None or self.logged[:2] != (method, status) or now - self.logged[2] > 86400:
            log.info('Detailed usage data %s answered %s', method, status)
            self.logged = (method, status, now)

    def _settle_deletions(self):
        """Ask the service to delete each owed ID's rows (the requests go out without the lock);
        forget those it confirms (2xx, or 404: already gone)."""
        with self.lock:
            owed = self._owed(self._record())
        for item in owed:
            status = self._send('DELETE', {'schema': 1, 'activityId': item['id']}, item['secret'])
            if status == 404 or site_post.outcome(status) == site_post.COUNTED:
                with self.lock:
                    saved = self._record() or {}
                    self._save({**saved, 'owed': [o for o in self._owed(saved) if o['id'] != item['id']]})
            else:
                self._note('DELETE', status, self.now())

    def tick(self):
        """One send, when one is due. Never raises."""
        if not (self.enabled and self.network_enabled):
            return
        try:
            self._settle_deletions()
            self.apply_default()
            with self.lock:
                saved = self._record()
                if not saved or saved.get('choice') != 'on' or not self._identity(saved):
                    return
                if self._held(saved):  # after an earlier no: nothing before its notice
                    return
                saved = self._catch_up(saved)
                now = self.now()
                if _number(saved.get('nextAt')) and now < saved['nextAt'] and not self._early(saved, now):
                    return
                payload, events_after, hours_cursor = self.batch(saved, now)
                if not payload['events'] and not payload['hours']:
                    newest = self.paid_hour()  # already sent: no early send for it again
                    self._save({**saved, 'eventsAfter': events_after, 'hoursCursor': hours_cursor,
                                'nextAt': now + SEND_SECONDS,
                                'paidHourSent': max(saved.get('paidHourSent') or 0, newest if _number(newest) else 0)})
                    return
                if not saved.get('tried'):  # before it leaves: Turn off then owes a deletion
                    saved = {**saved, 'tried': True}
                    self._save(saved)
            status = self._send('POST', payload, saved['secret'])  # never under the lock
            with self.lock:
                current = self._record()
                if not current or current.get('id') != saved['id'] or current.get('choice') != 'on':
                    # Turned off while sending: rows this send made are owed a deletion too.
                    if current and site_post.outcome(status) == site_post.COUNTED:
                        owed = [x for x in self._owed(current) if x.get('id') != saved['id']]
                        owed.append({'id': saved['id'], 'secret': saved['secret']})
                        self._save({**current, 'owed': owed[-3:]})
                    return
                verdict = site_post.outcome(status)
                if verdict == site_post.COUNTED:
                    paid = [h['hour'] for h in payload['hours'] if _number(h.get('paid_micro'))]
                    paid_sent = max([current.get('paidHourSent') or 0] + paid)
                    self._save({**current, 'eventsAfter': events_after, 'hoursCursor': hours_cursor,
                                'lastSentAt': now, 'failures': 0, 'lastError': None,
                                'paidHourSent': paid_sent,
                                # A backlog (the batch stopped short) goes on after a minute.
                                'nextAt': now + (60 if events_after < now - SETTLE_SECONDS or self.backlog
                                                 else SEND_SECONDS)})
                elif verdict == site_post.REFUSED:
                    self._note('POST', status, now)
                    record = {**current, 'eventsAfter': events_after, 'hoursCursor': hours_cursor,
                              'failures': 0, 'lastError': {'status': status, 'at': now},
                              'nextAt': now + SEND_SECONDS}
                    if status in (401, 403):  # the service doesn't know this ID: a new one
                        fresh = self._fresh(now)
                        record = {**fresh, 'since': current.get('since', now), 'owed': self._owed(current),
                                  'eventsAfter': events_after, 'hoursAfter': current.get('hoursAfter', fresh['hoursAfter']),
                                  'hoursCursor': hours_cursor}
                    self._save(record)
                else:
                    self._note('POST', status, now)
                    failures = int(current.get('failures') or 0)
                    wait = RETRY_SECONDS[failures] if failures < len(RETRY_SECONDS) else SEND_SECONDS
                    self._save({**current, 'failures': failures + 1, 'nextAt': now + wait,
                                'lastError': {'status': status, 'at': now}})
        except Exception:
            log.exception('Detailed usage data could not be sent')

    def loop(self, stop):
        while not stop.is_set():
            self.tick()
            self.tick_live()
            stop.wait(LOOP_SECONDS)

