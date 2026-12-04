"""Guardian G7, offline notices (code name: the outside alarm): an opt-in heartbeat to the
BloomGauge website (private).

A sleeping, crashed, unplugged or offline Mac can't send a notification itself. With offline
notices on, this Mac checks in with https://bloomformac.com/api/alarm/v1 about every 5 minutes.
When the check-ins stop and the Mac didn't say beforehand that the quiet is deliberate, the
website sends the owner's phones an ordinary notification ("{Mac} is offline"), 15-25 minutes
after the Mac went quiet (grace 15 min by default). Design and contract:
work/reliability-research-2026-09-29/G7-OUTSIDE-ALARM-DESIGN.md (§4.2 states, §6 API). Andrew,
Sep 29 3:10 PM: "just notifications are fine": no alarm, so every sealed push is an ordinary
BloomGauge push (Urgency normal, no Topic, TTL 600 s like web_push.send_webpush), it follows the
Notifications list's "Offline notices" switches (notify_settings kind 'offline': the phone switch
gates sealing, the Mac switch only the Mac copy of the "back" note) and it waits for the owner's
quiet hours unless they chose "Also during quiet hours" (settings.duringQuiet). Quiet hours are
off by default (Andrew, Sep 30: notices go out as soon as they can), so by default nothing waits.

Sealed notices. The Mac builds the finished Web Push itself: encrypted (aes128gcm) for each phone
subscription it already has (web_push.py, at most 4, newest first) and signed with its own VAPID
key (sub https://bloomgauge.io, exp at most 22 h ahead). The website stores those bytes and
forwards them unchanged when a Mac goes offline: it holds no private key and no phone push
secrets, and can't read, change or invent a notice. The standing notice ("is offline") is sealed
again about every 8 h (tokens are re-signed with less than 14 h left), when the phones, the phone
switch or the Mac's name change and when the website asks; a context notice ("went to sleep at
8:49 PM when its lid closed") rides on the check-in sent as the Mac sleeps, restarts or updates.

A check-in carries a random ID (made for these notices only) with its bearer secret, a sequence
number, the app version, one status word (STATES), when to expect the next check-in (None: quiet
on purpose), the notice settings and, now and then, sealed notices and an incident ack. Never
earnings, account or device IDs, model names, hardware details or logs (the tests check the
serialized body). After a notice the Mac itself sends the "back" note (alerts.py).

Sleep. A check-in means "this Mac is up", so none goes out while it sleeps: after a sleep (the
shell's will-sleep, or kern.sleeptime moving while the loop was stopped) regular check-ins wait
for the shell's did-wake, which macOS posts only for a full wake, or for AWAKE_CONFIRM of running
without a gap; a maintenance DarkWake (about 45 s, with network) never checks in (Review A1).

Consent. Building this object or ticking it creates no credentials and uses no network until
the owner turns offline notices on from the Mac. Turning them off deletes the website's copy
(DELETE, retried every minute for 30 min, then after 30 min, 6 h and 24 h) before the credentials
are forgotten.

Threads. One loop thread (start) schedules check-ins, registration, deletion and tests, woken
early by the page's actions. Lifecycle check-ins (sleep, power off, quit) go out on the calling
request thread within one end-to-end deadline (LIFECYCLE_BUDGET; the shell waits 3 s at sleep and
power off, 2 s at quit), and final() lets a quit check-in that is still on its way finish
(bounded). Nothing here runs on, or waits for, the collector's loops. Shared files reach this
module only through optional imports (collector.py, notify_settings.py); it imports alerts and
notify_settings only inside functions, never at import (notify_settings imports this module).
"""

import ast
import base64
import copy
import datetime
import hashlib
import hmac
import importlib
import json
import logging
import math
import os
import pathlib
import plistlib
import random
import re
import secrets
import ssl
import stat
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

import web_push

log = logging.getLogger('bloom.guardian.alarm')

ROOT = pathlib.Path(__file__).resolve().parent
ENDPOINT = 'https://bloomformac.com/api/alarm/v1'  # BK Release, Sep 29: same origin as the feed
# BK Release's staging Worker (own D1 and sweeper), kept here only as the SHA-256 of its URL so
# the bundle doesn't name it (Review A N1; the tests and guardian_alarm_e2e.py have the URL).
# Only personal builds and runs from source may use it, through OVERRIDE_FILENAME in the data
# folder; beta and release packaging fails if the override is enabled or reachable
# (release_guard, in release-manifest.py and release_check.py).
STAGING_SHA256 = 'ca2efd764ffa4b258124e21a9f31296f13cca304499a6875a30d9e40a302a852'
# Release switch (BK Release). Offline notices ship in a beta or release build only once BK
# Release's production Worker answers at ENDPOINT and Andrew's iPhone test passed (plan for
# Thu Oct 1; otherwise it moves to the next release). False: such a build has no offline notices
# at all (available() is False: no card, no routes, no check-ins, no 'offline' notification
# kind; the Swift lifecycle hooks get {"ok": true} and nothing is sent). Personal (local) builds
# and runs from source keep them either way. On for release 1 (BK Release, Sep 30: iPhone test
# passed 11:10; production Worker deployed and smoke-tested Thu morning before the app publish).
RELEASE_ENABLED = True
OVERRIDE_FILENAME = 'outside-alarm-endpoint.txt'
PRIVACY_URL = 'https://bloomgauge.io/privacy'  # its #outside-alarm section (BK Release)
# The sealed alerts' VAPID sub: BloomGauge's contact in the origin form py_vapid accepts
# (web_push.validate_contact keeps only an https contact's origin, next-45 acd5db4). It must
# equal ALARM_VAPID_SUB on the production and staging Workers.
CONTACT = web_push.validate_contact('https://bloomgauge.io/support')
STATE_FILENAME = 'outside-alarm.json'
USER_AGENT = 'BloomAlarm/1.0'
SCHEMA = 1
BEAT_SECONDS = 300
JITTER_SECONDS = 30
EXPECT_SECONDS = 330  # a check-in every 300 s +- 30 s
GRACES = (600, 900, 1800, 3600)
GRACE_SECONDS = 900
UPDATE_EXPECT = 600  # BloomGauge relaunching for an update: a notice only if it isn't back
RESTART_EXPECT = 900  # the Mac restarting: a notice only if it isn't back
MAX_EXPECT = 86400
TOKEN_LIFE = 22 * 3600  # Apple rejects a VAPID exp more than a day ahead
TOKEN_RESIGN_BELOW = 14 * 3600  # so a token is re-signed about every 8 h
# Every sealed push is an ordinary BloomGauge push (Andrew, Sep 29 3:10 PM): Urgency normal and
# no Topic like web_push.send_webpush, and its TTL (600 s), so a phone that was offline never
# gets "is offline" after the "is back" note (also 600 s) has expired.
ALERT_TTL = 600
TEST_TTL = 600
URGENCY = 'normal'
MAX_PHONES = 4
TIMEOUT = 8
LIFECYCLE_TIMEOUT = 2.0  # at most, per socket operation of a lifecycle check-in
# One end-to-end deadline for a lifecycle check-in, from its request's arrival (Review A N2):
# the Swift shell waits 3 s at sleep and power off, 2 s at quit.
LIFECYCLE_BUDGET = 2.5
LIFECYCLE_MIN = 0.5  # the network timeout a lifecycle check-in gets even when it is late
FINAL_JOIN = 2.5  # final() waits at most this for a quit check-in on its way, and for its own
READ_TIMEOUT = 0.5  # ioreg, pmset and sysctl answer in ~30 ms; sleep waits for the check-in
MAX_RESPONSE = 4096
MAX_BEAT = 16384
RETRY_DELAYS = (30, 60, 120, 240, 300)  # the last repeats: the regular 5 minutes
# Turned off while offline: the website's row stays armed until the DELETE lands, so it is
# retried every minute for the first 30 minutes (Review A N6), then after 30 min, 6 h and 24 h.
DELETE_DELAYS = (60,) * 30 + (1800, 21600, 86400)
CHANGE_GAP = 60  # a check-in for a changed state waits this long after the previous one
WAKE_GAP = 30  # the loop paused this long on the wall clock: the Mac slept (or the process stalled)
HOLD_SLEEP = 90  # regular check-ins wait this long after a sleep check-in (a cancelled sleep)
HOLD_QUIT = 120
# After a sleep, regular check-ins wait for the shell's did-wake (a full wake) or this long of
# running without a gap: a maintenance DarkWake runs about 45 s (guardian_power.DARK_WAKE_MAX).
AWAKE_CONFIRM = 600
SLEEP_SLACK = 60  # kern.sleeptime this soon before the loop's last pass still counts (as G5)
# The IOPMrootDomain "Last Sleep Reason" after a maintenance DarkWake (guardian_power's
# DARK_SLEEPS): read at will-sleep it is the previous sleep's, not this one's (Review A N9).
DARK_SLEEPS = ('Maintenance Sleep', 'Sleep Service Back to Sleep')
PAUSE_ON_INVALID = 3600  # a 400: this build and the website disagree on the contract
BARE_SECONDS = 3600  # after a whole-request 400 for sealed notices: check in without them
ALERT_HOLD_AFTER_PAUSE = 65 * 60  # the website holds notices this long after its kill switch
TEST_MINUTE = 120  # a /test 429 asking to wait longer is the daily cap (until UTC midnight)
REREGISTER_EVERY = 3600
UNAVAILABLE_RETRY = 3600  # register answered 404: the website has no offline notices (yet)
# The loop's times on the wall clock, moved together when the clock steps back (Review A N4).
SCHEDULE_KEYS = (
    'nextBeatAt',
    'retryAt',
    'pauseUntil',
    'holdUntil',
    'bareUntil',
    'lastAttemptAt',
    'lastBeatAt',
    'reregisterAt',
    'testBlockedUntil',
)
STALE_LIMIT = 3
TEST_EVERY = 60
BACK_FRESH = 1800  # a "back" note that can't be delivered within this is dropped
# ... unless quiet hours held it: good news waits for them to end (Wave 1, Andrew Sep 29, as
# stall_control.NOTICE_HELD_SECONDS), then goes out if it is at most this old.
BACK_HELD = 12 * 3600
KEEP_INCIDENTS = 10
MAX_STATE = 65536
MAX_DELETIONS = 4
STATES = ('earning', 'ready', 'stopped', 'paused', 'updating', 'sleeping-soon', 'shutting-down')
QUIET_STATES = ('paused', 'sleeping-soon', 'shutting-down')  # may say "no deadline" (None)
CONTEXT_STATES = ('updating', 'sleeping-soon', 'shutting-down')
EVENTS = ('will-sleep', 'did-wake', 'will-power-off', 'will-quit')
QUIT_REASONS = ('user', 'restart', 'shutdown', 'logout', 'update')
SNOOZES = {'1h': 3600, '4h': 4 * 3600, '8am': None, 'off': 0}
# IOPMrootDomain "Last Sleep Reason": sleep someone asked for is quiet on purpose.
DELIBERATE_SLEEP = frozenset(('Software Sleep', 'Power Button Sleep'))
VERSION = re.compile(r'\d{1,3}\.\d{1,3}\.\d{1,4}(?:-beta\d{1,3})?')
HEX = re.compile(r'[0-9a-f]+')
CAUSES = {
    'lid': 'the lid was closed',
    'battery': 'the battery ran out',
    'thermal': 'it got too hot',
    'sleep': 'it was asleep',
    'restart': 'the Mac restarted',
    'update': 'BloomGauge was updating',
}
# The context notice per kind: the title's end and the body ({mac}, {at}).
CONTEXT_TEXT = {
    'lid': (
        'went to sleep',
        '{mac} went to sleep at {at} when its lid closed and hasn’t woken up, so it isn’t '
        'earning. Open the lid or connect a display.',
    ),
    'battery': (
        'went to sleep',
        '{mac} went to sleep at {at} when its battery ran out and hasn’t woken up. Plug it in '
        'to start earning again.',
    ),
    'thermal': (
        'went to sleep',
        '{mac} went to sleep at {at} because it got too hot and hasn’t woken up.',
    ),
    'sleep': (
        'went to sleep',
        '{mac} went to sleep at {at} and hasn’t woken up, so it isn’t earning.',
    ),
    'restart': (
        'hasn’t come back',
        '{mac} restarted at {at} and hasn’t come back. If FileVault is on, it’s waiting for '
        'someone to log in.',
    ),
    'update': (
        'hasn’t come back',
        'BloomGauge on {mac} started updating at {at} and hasn’t come back. Open BloomGauge '
        'on the Mac.',
    ),
}
# The card's problem lines (status()['problem']['text']); {host}: the website's host name.
PROBLEMS = {
    'unreachable': 'BloomGauge can’t reach {host} to check in, so offline notices may not reach '
    'you.',
    'server': 'BloomGauge’s website couldn’t record the last check-ins.',
    'paused': 'Offline notices are paused while {host} is under maintenance.',
    'update': 'Offline notices need a newer BloomGauge. Update BloomGauge.',
    'credentials': 'The website no longer accepts this Mac’s check-ins. Turn offline notices off '
    'and on again.',
    'full': 'The website can’t take more Macs right now. Try again later.',
    'phones': 'Can’t notify your phone: no phone gets BloomGauge notifications now. Turn them on '
    'again on your phone.',
    'gone': 'Can’t notify one of your phones: its notifications expired. Turn them on again on '
    'that phone.',
    'rejected': 'The website couldn’t use the notifications this Mac prepared. If this keeps '
    'happening, send a problem report.',
    'clock': 'Your Mac’s clock is off by more than an hour, so notifications can’t be prepared.',
    'storage': 'BloomGauge couldn’t save the offline notice settings on this Mac.',
    'switch': 'Phone is off for Offline notices in Notifications, so no notice can reach your '
    'phone.',
    'unavailable': '{host} doesn’t offer offline notices yet. BloomGauge tries again later.',
}
# The page's errors (enable and test).
NEEDS_PHONE = (
    'First turn on phone notifications (This phone or browser, above). Offline notices use them.'
)
SWITCH_OFF = 'First turn on Phone for Offline notices in the list above.'
UNAVAILABLE = 'Offline notices are unavailable. Try again.'
ONLY_WEBSITE = 'Offline notices check in only with bloomformac.com.'


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def clock_label(at):
    return time.strftime('%I:%M %p', time.localtime(at)).lstrip('0')


def duration_text(seconds):
    minutes = max(1, int(round(seconds / 60)))
    if minutes < 90:
        return '%d min' % minutes
    hours, rest = divmod(minutes, 60)
    return '%d h %d min' % (hours, rest) if rest else '%d h' % hours


def mac_name(value):
    """The My Macs name for alert texts; the default 'This Mac' reads 'Your Mac' on a phone."""
    name = re.sub(r'[\x00-\x1f\x7f]', '', value if isinstance(value, str) else '').strip()[:48]
    return 'Your Mac' if not name or name == 'This Mac' else name


def alert_title(name, rest):
    text = 'BloomGauge · %s %s' % (name, rest)
    if len(text) <= 60:
        return text
    room = max(1, 60 - len('BloomGauge ·  ' + rest) - 1)
    return 'BloomGauge · %s… %s' % (name[:room].rstrip(), rest)


def utc_offset_minutes(now):
    local = datetime.datetime.fromtimestamp(now).astimezone()
    return int(local.utcoffset().total_seconds() // 60)


def next_local_hour(now, hour=8):
    moment = datetime.datetime.fromtimestamp(now)
    target = moment.replace(hour=hour, minute=0, second=0, microsecond=0)
    if target <= moment:
        target += datetime.timedelta(days=1)
    return target.timestamp()


def clock_minutes(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{2}:\d{2}', value):
        return None
    hours, minutes = int(value[:2]), int(value[3:])
    return hours * 60 + minutes if hours < 24 and minutes < 60 else None


def b64url(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip('=')


def safe_reason(value):
    """A reason the website or a push service gave ('token', 'BadJwtToken'...), shown only
    when it is a short plain word, never free text."""
    ok = isinstance(value, str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,39}', value)
    return value if ok else None


def _optional(name):
    """A sibling Guardian module when this build has it (G1/G3/G5), else None."""
    try:
        return importlib.import_module(name)
    except ImportError:
        return None


# --- the notice texts (sealed on the Mac; the website never sees them) --------------------


def standing_payload(name, tag):
    return {
        'title': alert_title(name, 'is offline'),
        'body': (
            '%s stopped checking in with BloomGauge. It may be asleep, unplugged, crashed or '
            'without internet, so it may not be earning. You’ll get a note when it’s back.' % name
        )[:240],
        'tag': 'bloom-switch-' + tag,
        'screen': 'overview',
    }


def context_payload(kind, name, at, tag, battery=None):
    """The notice for the silence right after a sleep, restart or update check-in. battery:
    {'onBattery', 'percent'} when known."""
    rest, text = CONTEXT_TEXT[kind]
    body = text.format(mac=name, at=clock_label(at))
    battery = battery or {}
    percent = battery.get('percent')
    if kind in ('lid', 'thermal', 'sleep') and battery.get('onBattery') and finite(percent):
        extra = ' It was on battery at %d%%.' % round(percent)
        if len(body) + len(extra) <= 240:
            body += extra
    return {
        'title': alert_title(name, rest),
        'body': body[:240],
        'tag': 'bloom-switch-' + tag,
        'screen': 'overview',
    }


def trial_payload(name):
    return {
        'title': 'BloomGauge · test notification',
        'body': (
            'This is how BloomGauge tells you %s is offline. It came through BloomGauge’s '
            'website, so everything works.' % name
        )[:240],
        # Not the standing notice's tag: a test never replaces a real notice on the phone.
        'tag': 'bloom-switch-' + secrets.token_hex(12),
        'screen': 'overview',
    }


def back_text(
    name, back_at, silent_since, alerted_at, cause=None, website_fault=None, refused=None
):
    """The "back" note after an offline notice: (title, body). website_fault: (start, end) while
    the Mac was up but the website answered its check-ins with server errors. refused: the push
    service's HTTP code when the website's notice reached no phone."""
    if website_fault:
        body = (
            '%s was fine: BloomGauge’s website couldn’t record its check-ins from %s to %s. '
            'Sorry for the false notice.'
            % (name, clock_label(website_fault[0]), clock_label(website_fault[1]))
        )
    else:
        body = 'Back at %s after %s offline%s. ' % (
            clock_label(back_at),
            duration_text(back_at - silent_since),
            ' (%s)' % CAUSES[cause] if cause in CAUSES else '',
        )
        if refused is None:
            body += 'You were notified at %s.' % clock_label(alerted_at)
        else:
            body += (
                'BloomGauge tried to notify your phone at %s, but the phone’s push service '
                'refused it (HTTP %d).' % (clock_label(alerted_at), refused)
            )
    return alert_title(name, 'is back'), body[:240]


# --- what the Mac says in a check-in --------------------------------------------------------


def sleep_kind(reason, lid_closed=None, battery=None, lid_sleeps=None):
    """'deliberate', 'lid', 'battery', 'thermal', 'idle' or 'unknown' for the sleep macOS just
    announced. reason: IOPMrootDomain 'Last Sleep Reason' read at will-sleep (to be confirmed
    on hardware that it is already current then); lid_closed: AppleClamshellState, and
    lid_sleeps: AppleClamshellCausesSleep (False while a display keeps a closed Mac awake), both
    read live.

    A reason that can't be this sleep's is the previous one's (stale): a DarkWake's own
    (DARK_SLEEPS: 73 of 73 of Andrew's sleeps followed one, Review A N9), or a lid sleep with the
    lid open. A closed lid that sleeps the Mac is the cause, whatever an older reason says."""
    if reason in DARK_SLEEPS or (reason == 'Clamshell Sleep' and lid_closed is False):
        reason = None
    if lid_closed is True and lid_sleeps is True:
        return 'lid'
    if reason in DELIBERATE_SLEEP:
        return 'deliberate'
    if reason == 'Clamshell Sleep' or lid_closed is True:
        return 'lid'
    if reason == 'Low Power Sleep':
        return 'battery'
    if reason == 'Thermal Emergency Sleep':
        return 'thermal'
    if reason == 'Idle Sleep':
        return 'idle'
    battery = battery or {}
    if battery.get('onBattery') and finite(battery.get('percent')) and battery['percent'] <= 2:
        return 'battery'
    return 'unknown'


def plan(ctx, lifecycle, settings, now):
    """(state, expectWithinSec, context kind or None) for a check-in now. Pure (§4.2).

    ctx: collector_context(); lifecycle: the pending lifecycle record (event, reason, kind) or
    None; settings: the notice settings. expectWithinSec None tells the website the quiet is on
    purpose (only with QUIET_STATES).

    Deliberate quiet comes first (Review A2): a pause (BloomGauge's Stop, Darkbloom's Pause) has
    no deadline and Darkbloom's availability schedule one at its next window. A sleep, power
    off or quit then may only lengthen that deadline, never shorten it, and carries no context
    notice: a paused Mac that sleeps is still paused."""
    ctx = ctx if isinstance(ctx, dict) else {}
    settings = settings if isinstance(settings, dict) else {}
    scope, until, verdict = ctx.get('scope'), ctx.get('scheduleUntil'), ctx.get('verdict')
    deliberate, quiet = False, None
    if scope == 'stopped':
        # Darkbloom's availability schedule has it off: back by the window, or a notice.
        deliberate = True
        quiet = (
            int(min(MAX_EXPECT, max(0, math.ceil(until - now))))
            if finite(until) and until > now
            else None
        )
    elif verdict == 'paused':
        deliberate = True
    state, expect, kind = None, EXPECT_SECONDS, None
    event = (lifecycle or {}).get('event')
    if event == 'will-quit':
        reason = lifecycle.get('reason')
        if reason == 'update':
            state, expect, kind = 'updating', UPDATE_EXPECT, 'update'
        elif reason == 'restart':
            state, expect, kind = 'shutting-down', RESTART_EXPECT, 'restart'
        else:  # Shut Down, Log Out, the person's Quit: the card says notices are off then
            state, expect = 'shutting-down', None
    elif event == 'will-power-off':
        # Restart, shut down or log out, not yet known which: the quit that follows says so.
        state, expect, kind = 'shutting-down', RESTART_EXPECT, 'restart'
    elif event == 'terminated':  # stopped with no reason given (SIGTERM without a lifecycle)
        state, expect = 'shutting-down', EXPECT_SECONDS
    elif event == 'will-sleep':
        sleep = lifecycle.get('kind')
        state = 'sleeping-soon'
        if sleep == 'deliberate':
            expect = None
        elif sleep == 'lid':
            lid = settings.get('lidAlert') is not False
            expect, kind = (0, 'lid') if lid else (None, None)
        elif sleep in ('battery', 'thermal'):
            expect, kind = 0, sleep
        else:  # idle sleep or an unknown reason: unexpected
            expect, kind = 0, 'sleep'
    elif deliberate:
        state, expect = 'paused', quiet
    elif verdict in ('earning', 'base_only'):
        state = 'earning'
    elif verdict in ('offline', 'not_eligible'):
        state = 'stopped'  # nobody paused it; Guardian is working on it
    elif verdict in ('asleep', 'unknown'):
        state = 'ready'
    else:
        state = 'earning' if ctx.get('earningNow') else 'ready'
    if deliberate and event:
        expect = None if quiet is None or expect is None else max(quiet, expect)
        kind = None
        if expect is None and state not in QUIET_STATES:
            state = 'paused'  # an update while paused: 'updating' can't say "no deadline"
    snooze = settings.get('snoozeUntil')
    if expect is not None and finite(snooze) and snooze > now:
        expect = int(min(MAX_EXPECT, max(expect, math.ceil(snooze - now))))
    return state, expect, kind


def quiet_setting(quiet_hours, hold, now):
    """settings.quiet for a check-in: the Notifications quiet hours when offline notices wait
    for them (hold: settings.duringQuiet is False, the default, like other notifications), else
    None. A window over 12 h can't hold (the sealed token's life)."""
    if not hold or not isinstance(quiet_hours, dict) or not quiet_hours.get('enabled'):
        return None
    start, end = clock_minutes(quiet_hours.get('start')), clock_minutes(quiet_hours.get('end'))
    if start is None or end is None or start == end or (end - start) % 1440 > 720:
        return None
    offset = utc_offset_minutes(now)
    if not -720 <= offset <= 840:
        return None
    return {'start': start, 'end': end, 'tzOffsetMin': offset}


def held_for_quiet(held_until, quiet):
    """Whether the website held a notice for the quiet hours this Mac sent (settings.quiet): it
    holds one until they end, rather than for an hour after the last notice."""
    if not finite(held_until) or not isinstance(quiet, dict) or type(quiet.get('end')) is not int:
        return False
    local = time.localtime(held_until)
    minute = local.tm_hour * 60 + local.tm_min
    return abs((minute - quiet['end'] + 720) % 1440 - 720) <= 2


# --- sealing -------------------------------------------------------------------------------


class _Captured:
    status_code = 201
    text = ''


class _Capture:
    """pywebpush's requests_session: keeps the finished request instead of sending it."""

    def __init__(self):
        self.request = None

    def post(self, url, data=None, headers=None, timeout=None, **_):
        self.request = (url, bytes(data or b''), dict(headers or {}))
        return _Captured()


class Sealer:
    """Sealed notices for the account's phones, built with web_push's keys and subscriptions and
    the vendored pywebpush encryption. Nothing here sends anything or creates push keys."""

    def __init__(self, push):
        self.push = push
        self.tokens = {}  # (VAPID public key, aud) -> (exp, Authorization header)
        self.lock = threading.Lock()

    def phones(self, account, limit=MAX_PHONES):
        """([(subscription id, subscription)] newest first, private key PEM, public key)."""
        push = self.push
        if push is None or not account:
            return [], None, None
        try:
            if not push.ready(account):  # never creates push keys
                return [], None, None
            with push.lock:
                state = push.state or {}
                scope = web_push.digest(account)
                records = [
                    r
                    for r in (state.get('subscriptions') or {}).values()
                    if isinstance(r, dict)
                    and r.get('account') == scope
                    and r.get('status') != 'expired'
                ]
                records.sort(
                    key=lambda r: (r.get('createdAt') or 0, r.get('id') or ''), reverse=True
                )
                chosen = [(r['id'], copy.deepcopy(r['subscription'])) for r in records[:limit]]
                return chosen, state.get('privateKey'), state.get('publicKey')
        except Exception as error:  # never log keys or addresses
            log.warning('Outside alarm: phone subscriptions unavailable (%s)', type(error).__name__)
            return [], None, None

    def count(self, account):
        return len(self.phones(account)[0])

    def token(self, vapid, public, aud, server_now):
        with self.lock:
            cached = self.tokens.get((public, aud))
            if cached and cached[0] - server_now >= TOKEN_RESIGN_BELOW:
                return cached
            exp = int(server_now) + TOKEN_LIFE
            header = vapid.sign({'aud': aud, 'exp': exp, 'sub': CONTACT})['Authorization']
            self.tokens = {k: v for k, v in self.tokens.items() if v[0] > server_now}
            self.tokens[(public, aud)] = (exp, header)
            return exp, header

    def seal(self, account, payload, server_now, ttl=ALERT_TTL, limit=MAX_PHONES):
        """(sealed notices, {ref: subscription id}, earliest token expiry or None). Each is an
        ordinary push: Urgency normal, no Topic (so two Macs' notices never collapse into one)."""
        phones, private, public = self.phones(account, limit)
        if not phones or not private or not public:
            return [], {}, None
        web_push.libraries()  # puts the vendored packages on sys.path
        from py_vapid import Vapid
        from pywebpush import WebPusher

        vapid = Vapid.from_pem(private.encode())  # py_vapid checks the claims (strict)
        data = json.dumps(payload, separators=(',', ':'))
        out, refs, earliest = [], {}, None
        for sub_id, subscription in phones:
            try:
                subscription = web_push.validate_subscription(subscription)
                aud = 'https://' + urlsplit(subscription['endpoint']).hostname
                exp, authorization = self.token(vapid, public, aud, server_now)
                headers = {'Authorization': authorization, 'Urgency': URGENCY}
                capture = _Capture()
                WebPusher(subscription, requests_session=capture).send(
                    data, headers, ttl=ttl, content_encoding='aes128gcm', timeout=TIMEOUT
                )
                url, body, sent = capture.request
                sent = {k.lower(): str(v) for k, v in sent.items()}
                if sent.get('content-encoding') != 'aes128gcm' or not 103 <= len(body) <= 4096:
                    raise ValueError('Unexpected sealed notice.')
            except Exception as error:
                log.warning('Outside alarm: could not seal one alert (%s)', type(error).__name__)
                continue
            sealed = {
                'authorization': sent['authorization'],
                'content-encoding': 'aes128gcm',
                'ttl': str(ttl),
                'urgency': URGENCY,
            }
            ref = next(
                (sub_id[i : i + 8] for i in range(0, 64, 8) if sub_id[i : i + 8] not in refs), None
            )
            if ref is None:
                continue
            refs[ref] = sub_id
            out.append({'ref': ref, 'endpoint': url, 'headers': sealed, 'body': b64url(body)})
            earliest = exp if earliest is None else min(earliest, exp)
        return out, refs, earliest

    def fingerprint(self, account, name, tag, switch=True):
        """Changes when the standing notice's recipients or text change, or the Offline notices
        phone switch (off: the website gets an empty set)."""
        phones, _, public = self.phones(account)
        text = json.dumps([sorted(p[0] for p in phones), public, name, tag, switch is not False])
        return hashlib.sha256(text.encode()).hexdigest()[:16]

    def mark_gone(self, account, sub_id):
        """A push service said this phone's subscription is gone (404/410), like web_push does
        after its own delivery: the phone must turn notifications on again."""
        push = self.push
        if push is None or not account or not isinstance(sub_id, str):
            return False
        try:
            with push.lock:
                record = ((push.state or {}).get('subscriptions') or {}).get(sub_id)
                if (
                    not isinstance(record, dict)
                    or record.get('account') != web_push.digest(account)
                    or record.get('status') == 'expired'
                ):
                    return False
                record.update(
                    status='expired',
                    lastError='Browser subscription expired. Enable notifications again on this '
                    'device.',
                    lastStatusCode=410,
                    retryAfter=0,
                )
                push.save()
                return True
        except Exception as error:
            log.warning('Outside alarm: could not mark a subscription (%s)', type(error).__name__)
            return False


# --- transport and system reads -------------------------------------------------------------


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def routes(base):
    return {
        'register': base + '/register',
        'beat': base + '/beat',
        'test': base + '/test',
        'delete': base,
    }


def loopback(base):
    """A local mock of the website (tests only): http://127.0.0.1:<port>/..."""
    parts = urlsplit(base)
    return parts.scheme == 'http' and parts.hostname == '127.0.0.1' and parts.port is not None


def build_channel(resources=ROOT):
    """'source' for a run from the source tree, else the app bundle's BloomReleaseChannel
    (release-manifest.py: 'local' for personal builds, 'beta'), or None when unreadable."""
    resources = pathlib.Path(resources)
    contents = resources.parent
    if not (
        resources.name == 'Resources'
        and contents.name == 'Contents'
        and contents.parent.suffix == '.app'
    ):
        return 'source'
    try:
        channel = plistlib.loads((contents / 'Info.plist').read_bytes()).get('BloomReleaseChannel')
    except Exception:
        return None
    return channel if isinstance(channel, str) else None


def override_allowed(resources=ROOT):
    """Whether this build may talk to another offline notice endpoint: a run from source, or the
    maintainer's personal build (channel 'local' and the personal edition). Never a beta or
    release build."""
    channel = build_channel(resources)
    if channel == 'source':
        return True
    from installation import personal_edition

    return channel == 'local' and personal_edition(pathlib.Path(resources) / 'product-config.json')


def available(resources=ROOT):
    """Whether this build has offline notices at all: every build once RELEASE_ENABLED, before
    that personal builds and runs from source. attach() and notify_settings' 'offline' kind
    both ask this, so a beta or release build before the release has neither."""
    try:
        return bool(RELEASE_ENABLED or override_allowed(resources))
    except Exception:
        return False


def staging(base):
    """Whether `base` is BK Release's staging Worker (by the SHA-256 of its URL, N1)."""
    if not isinstance(base, str):
        return False
    digest = hashlib.sha256(base.encode('utf-8', 'surrogatepass')).hexdigest()
    return hmac.compare_digest(digest, STAGING_SHA256)


def overridable(base):
    """The only endpoints an override may name: BK Release's staging Worker, or a local mock."""
    return staging(base) or loopback(base)


def endpoint_override(data_dir, resources=ROOT):
    """The endpoint named in <data folder>/outside-alarm-endpoint.txt when this build may use
    one (override_allowed) and it is overridable(); else None (bloomformac.com)."""
    if data_dir is None:
        return None
    path = pathlib.Path(data_dir) / OVERRIDE_FILENAME
    if not os.path.lexists(path):
        return None
    if not override_allowed(resources):
        log.warning('Outside alarm: endpoint override ignored in this build')
        return None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, 'r', encoding='utf-8') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError('Not a file.')
            value = stream.read(512).strip()
    except (OSError, ValueError, UnicodeError):
        return None
    if value == ENDPOINT:
        return None
    if not overridable(value):
        log.warning('Outside alarm: endpoint override not accepted')
        return None
    log.warning('Outside alarm: development endpoint %s', urlsplit(value).hostname)
    return value


class ReleaseGuardError(AssertionError):
    """A beta or release bundle failed the offline notices' packaging check. An AssertionError,
    so callers written for the old asserts still catch it; raised explicitly, so `python -O`
    (which drops asserts) can't skip the check (Review A B3)."""


def _require(condition, message):
    if not condition:
        raise ReleaseGuardError(message)


def bundled_endpoint(module):
    """The address a module file gives ENDPOINT, read with ast (never imported, never matched as
    text, so a comment can't pass): its one top-level `ENDPOINT = '<text>'`. ReleaseGuardError
    when there is no such line, or anything else binds the name."""
    try:
        tree = ast.parse(pathlib.Path(module).read_bytes(), filename=str(module))
    except (OSError, SyntaxError, ValueError) as error:
        raise ReleaseGuardError(
            'Outside alarm: the bundled module is unreadable (%s).' % type(error).__name__
        ) from None
    found = [
        node
        for node in tree.body
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == 'ENDPOINT'
    ]
    bindings = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            bindings += node.id == 'ENDPOINT' and not isinstance(node.ctx, ast.Load)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            bindings += 'ENDPOINT' in node.names
        elif isinstance(node, ast.alias):
            bindings += (node.asname or node.name) == 'ENDPOINT'
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bindings += node.name == 'ENDPOINT'
        elif isinstance(node, ast.ExceptHandler):
            bindings += node.name == 'ENDPOINT'
    _require(
        len(found) == 1 and bindings == 1,
        'Outside alarm: the bundled module must set ENDPOINT exactly once.',
    )
    value = found[0].value
    _require(
        isinstance(value, ast.Constant) and isinstance(value.value, str),
        'Outside alarm: the bundled endpoint is not a fixed address.',
    )
    return value.value


def release_guard(app, endpoint):
    """For beta and release packaging (release-manifest.py, release_check.py): the bundled
    module checks in only with `endpoint`, the caller's own literal production address (compared
    by value, never with this module's ENDPOINT, which a bad merge could change too), and the
    endpoint override is neither enabled nor reachable in this app bundle. ReleaseGuardError (an
    AssertionError) otherwise."""
    parts = urlsplit(endpoint) if isinstance(endpoint, str) else None
    _require(
        parts is not None and parts.scheme == 'https' and parts.hostname == 'bloomformac.com',
        'Outside alarm: the release check needs the bloomformac.com endpoint.',
    )
    app = pathlib.Path(app)
    resources = app / 'Contents' / 'Resources'
    channel = build_channel(resources)
    _require(channel not in (None, 'source'), 'Outside alarm: not a readable app bundle.')
    _require(channel != 'local', 'Outside alarm: a personal (local) build is never released.')
    _require(
        not override_allowed(resources),
        'Outside alarm: the endpoint override is reachable in this %s build.' % channel,
    )
    bundled = sorted(str(p.relative_to(app)) for p in app.rglob(OVERRIDE_FILENAME))
    _require(not bundled, 'Outside alarm: an endpoint override is bundled: ' + ', '.join(bundled))
    module = resources / 'guardian_heartbeat.py'
    value = bundled_endpoint(module) if os.path.lexists(module) else None
    _require(
        value is None or value == endpoint,
        'Outside alarm: the bundled endpoint is not bloomformac.com.',
    )
    return {'channel': channel, 'endpointOverride': 'unreachable', 'endpoint': value}


def tls_context():
    """Certificate-verified TLS with certifi's roots, like web_push's own transport (Review A
    N12): the app's runtime sets SSL_CERT_FILE, a run from source may not."""
    try:
        return ssl.create_default_context(cafile=web_push.libraries()[4].where())
    except Exception:
        return ssl.create_default_context()


def make_transport(base=ENDPOINT, resources=ROOT):
    """transport(method, url, body, headers, timeout) -> (status or None, body bytes or None,
    {'retry-after', 'date'}). Fixed destinations, no redirects, no proxy, at most 4 KB read;
    response bodies, headers and raw errors are never logged. Only bloomformac.com, plus in
    development builds the staging Worker, and a local mock for tests."""
    if not (base == ENDPOINT or loopback(base) or (staging(base) and override_allowed(resources))):
        raise ValueError(ONLY_WEBSITE)
    allowed = {('POST', routes(base)[k]) for k in ('register', 'beat', 'test')}
    allowed.add(('DELETE', routes(base)['delete']))
    secure = urlsplit(base).scheme == 'https'
    contexts = []  # made at the first request, then shared

    def transport(method, url, body, headers, timeout):
        if (method, url) not in allowed or len(body or b'') > MAX_BEAT:
            raise ValueError(ONLY_WEBSITE)
        handlers = [urllib.request.ProxyHandler({}), _NoRedirect()]
        if secure:
            if not contexts:
                contexts.append(tls_context())
            handlers.append(urllib.request.HTTPSHandler(context=contexts[0]))
        opener = urllib.request.build_opener(*handlers)
        request = urllib.request.Request(
            url, data=body, headers={**headers, 'User-Agent': USER_AGENT}, method=method
        )
        try:
            with opener.open(request, timeout=timeout) as response:
                return response.status, response.read(MAX_RESPONSE + 1), _kept(response.headers)
        except urllib.error.HTTPError as error:
            try:
                payload = error.read(MAX_RESPONSE + 1)
            except OSError:
                payload = None
            kept = _kept(error.headers)
            error.close()
            return error.code, payload, kept

    return transport


def _kept(headers):
    try:
        return {k: headers.get(k) for k in ('Retry-After', 'Date') if headers.get(k)}
    except Exception:
        return {}


def _run(runner, args):
    try:
        result = runner(args, capture_output=True, timeout=READ_TIMEOUT, check=True)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    out = getattr(result, 'stdout', None)
    return out.encode() if isinstance(out, str) else out if isinstance(out, bytes) else None


def read_root(runner=subprocess.run):
    """IOPMrootDomain's last sleep reason and lid state (read-only ioreg, like guardian_power):
    lidClosed (AppleClamshellState) and lidSleeps (AppleClamshellCausesSleep: False while a
    display keeps a closed Mac awake)."""
    out = _run(runner, ('/usr/sbin/ioreg', '-a', '-r', '-n', 'IOPMrootDomain', '-d', '1'))
    try:
        entry = plistlib.loads(out)[0]
        reason, closed = entry.get('Last Sleep Reason'), entry.get('AppleClamshellState')
        sleeps = entry.get('AppleClamshellCausesSleep')
    except Exception:
        return {'sleepReason': None, 'lidClosed': None, 'lidSleeps': None}
    return {
        'sleepReason': reason.strip()[:80] if isinstance(reason, str) and reason.strip() else None,
        'lidClosed': closed if type(closed) is bool else None,
        'lidSleeps': sleeps if type(closed) is bool and type(sleeps) is bool else None,
    }


def read_battery(runner=subprocess.run):
    """{'onBattery', 'percent'} from `pmset -g batt`, when the power module has no reading."""
    out = _run(runner, ('/usr/bin/pmset', '-g', 'batt'))
    text = out.decode('utf-8', 'replace') if out else ''
    source = re.search(r"Now drawing from '([^']+)'", text)
    percent = re.search(r'(\d{1,3})%', text)
    return {
        'onBattery': source.group(1) == 'Battery Power' if source else None,
        'percent': int(percent.group(1)) if percent and int(percent.group(1)) <= 100 else None,
    }


def read_boot(runner=subprocess.run):
    """When the Mac last booted (kern.boottime), or None."""
    out = _run(runner, ('/usr/sbin/sysctl', '-n', 'kern.boottime'))
    found = re.search(rb'sec\s*=\s*(\d+)', out or b'')
    return float(found.group(1)) if found else None


def read_sleep(runner=subprocess.run):
    """When the Mac last went to sleep (kern.sleeptime, on the wall clock; a maintenance DarkWake
    moves it to its own sleep, as guardian_power reads it), or None: never slept, unreadable."""
    out = _run(runner, ('/usr/sbin/sysctl', '-n', 'kern.sleeptime'))
    found = re.search(rb'sec\s*=\s*(\d+),\s*usec\s*=\s*(\d+)', out or b'')
    value = int(found.group(1)) + int(found.group(2)) / 1e6 if found else 0
    return value if value > 0 else None


SYSTEM = {'root': read_root, 'battery': read_battery, 'boot': read_boot, 'sleep': read_sleep}


# --- offline notices (the alarm) ------------------------------------------------------------


def _website_error(reply):
    """Whether a reply is the website's own error body (§6.1: a JSON object with a string
    message). Only such a 401/403/404 says something about this Mac's check-ins: an HTML page
    from a firewall or a missing route is a server problem (Review A B2). The text itself never
    matters (it changes: "Offline notices paused", "Unknown device")."""
    return isinstance(reply, dict) and isinstance(reply.get('message'), str)


def _push_gone(item):
    """Whether one phone's entry in the website's reply is its push service's own answer that
    the subscription is gone: HTTP 404 or 410 in the entry's code, which the website fills only
    from the push service's reply (a delivery, or a 'gone' problem). Only that marks the phone
    expired for all of BloomGauge's pushes; the website's own errors answer the whole request
    (_failed) and leave every phone alone (BK Main's review of Wave 2)."""
    return isinstance(item, dict) and type(item.get('code')) is int and item['code'] in (404, 410)


def _hex(value, length):
    return isinstance(value, str) and len(value) == length and bool(HEX.fullmatch(value))


def _default_settings():
    """duringQuiet False: offline notices wait for the owner's quiet hours to end, like other
    notifications (Andrew, Sep 29), when the owner turned them on (off by default: nothing
    waits, Andrew Sep 30); lid notices on (Andrew agreed earlier)."""
    return {'graceSec': GRACE_SECONDS, 'duringQuiet': False, 'lidAlert': True, 'snoozeUntil': None}


def _clean_settings(value):
    """The saved settings over the defaults. The Wave 2 'quietHold' (the opposite default) is
    dropped: everyone starts with notices that wait for quiet hours, if they turn them on."""
    out = _default_settings()
    value = value if isinstance(value, dict) else {}
    if value.get('graceSec') in GRACES:
        out['graceSec'] = value['graceSec']
    for key in ('duringQuiet', 'lidAlert'):
        if type(value.get(key)) is bool:
            out[key] = value[key]
    if finite(value.get('snoozeUntil')):
        out['snoozeUntil'] = value['snoozeUntil']
    return out


def _json(payload):
    if not payload or len(payload) > MAX_RESPONSE:
        return None
    try:
        value = json.loads(payload)
    except (ValueError, TypeError, UnicodeError):
        return None
    return value if isinstance(value, dict) else None


def _retry_after(headers, default):
    try:
        value = int(str((headers or {}).get('Retry-After', '')).strip())
        return value if 0 <= value <= 86400 else default
    except (ValueError, TypeError):
        return default


class OutsideAlarm:
    """One per collector. Thread-safe; see the module docstring.

    context(now) -> collector_context(); push: web_push.WebPush; alerts: alerts.Alerts (the
    "back" note). transport, clock, random_hex, jitter and system are injected by tests."""

    def __init__(
        self,
        data_dir,
        push=None,
        alerts=None,
        context=None,
        version='0.0.0',
        transport=None,
        base=ENDPOINT,
        clock=time.time,
        random_hex=secrets.token_hex,
        jitter=None,
        system=None,
        stop=None,
    ):
        self.path = pathlib.Path(data_dir) / STATE_FILENAME if data_dir is not None else None
        self.push, self.alerts = push, alerts
        self.sealer = Sealer(push)
        self.context = context or (lambda now: {})
        valid = isinstance(version, str) and VERSION.fullmatch(version)
        self.version = version if valid else '0.0.0'
        self.base = base
        self.routes = routes(base)
        self.transport = transport or make_transport(base)
        self.clock, self.random_hex = clock, random_hex
        self.jitter = jitter or (lambda spread: random.uniform(-spread, spread))
        self.system = {**SYSTEM, **(system or {})}
        self.stop = stop if stop is not None else threading.Event()
        self.wake = threading.Event()
        self.lock = threading.RLock()
        self.thread = None
        self.saved = self._load()
        self.run = self._fresh_run()

    # --- persisted state (outside-alarm.json, 0600) ---

    @staticmethod
    def _empty():
        return {
            'schema': 1,
            'enabled': False,
            'settings': _default_settings(),
            'deletions': [],
            'deletedAt': None,
            'incidents': [],
            'backPending': [],
            'seq': 0,
        }

    def _load(self):
        state = self._empty()
        if self.path is None or not os.path.lexists(self.path):
            return state
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, 'r', encoding='utf-8') as stream:
                details = os.fstat(stream.fileno())
                if not stat.S_ISREG(details.st_mode) or details.st_size > MAX_STATE:
                    raise ValueError('Invalid alarm state.')
                saved = json.load(stream)
            if not isinstance(saved, dict) or saved.get('schema') != 1:
                raise ValueError('Invalid alarm state.')
        except (OSError, ValueError, TypeError):
            log.warning('Outside alarm state unreadable; starting off')
            return state
        state['settings'] = _clean_settings(saved.get('settings'))
        state['seq'] = saved['seq'] if type(saved.get('seq')) is int and saved['seq'] > 0 else 0
        state['deletedAt'] = saved['deletedAt'] if finite(saved.get('deletedAt')) else None
        for item in (saved.get('deletions') or [])[:MAX_DELETIONS]:
            if isinstance(item, dict) and _hex(item.get('id'), 32) and _hex(item.get('secret'), 64):
                state['deletions'].append(
                    {
                        'id': item['id'],
                        'secret': item['secret'],
                        'attempts': item['attempts']
                        if type(item.get('attempts')) is int
                        and 0 <= item['attempts'] <= len(DELETE_DELAYS) + 1
                        else 0,
                        'nextAttemptAt': item['nextAttemptAt']
                        if finite(item.get('nextAttemptAt'))
                        else 0,
                    }
                )
        incidents = saved.get('incidents') if isinstance(saved.get('incidents'), list) else []
        state['incidents'] = [
            i for i in incidents[:KEEP_INCIDENTS] if isinstance(i, dict) and _hex(i.get('id'), 16)
        ]
        pending = saved.get('backPending') if isinstance(saved.get('backPending'), list) else []
        state['backPending'] = [
            b
            for b in pending[:KEEP_INCIDENTS]
            if isinstance(b, dict) and _hex(b.get('id'), 16) and isinstance(b.get('body'), str)
        ]
        if (
            saved.get('enabled') is True
            and _hex(saved.get('id'), 32)
            and _hex(saved.get('secret'), 64)
            and _hex(saved.get('tag'), 24)
        ):
            state.update(
                enabled=True,
                id=saved['id'],
                secret=saved['secret'],
                tag=saved['tag'],
                base=self.base,
                # Another endpoint (a development build switched): register there first.
                registered=saved.get('registered') is True and saved.get('base') == self.base,
                enabledAt=saved.get('enabledAt') if finite(saved.get('enabledAt')) else None,
                ack=saved['ack'] if _hex(saved.get('ack'), 16) else None,
                lastContext=saved['lastContext']
                if isinstance(saved.get('lastContext'), dict)
                and saved['lastContext'].get('kind') in CAUSES
                and finite(saved['lastContext'].get('at'))
                else None,
                refs={
                    k: v
                    for k, v in (saved.get('refs') or {}).items()
                    if isinstance(k, str) and _hex(v, 64)
                }
                if isinstance(saved.get('refs'), dict)
                else {},
            )
        return state

    def _save(self):
        """Atomic 0600 write; False when it could not be made durable."""
        if self.path is None:
            return True
        temporary = None
        try:
            encoded = json.dumps(self.saved, separators=(',', ':'), allow_nan=False).encode()
            if len(encoded) > MAX_STATE:
                raise ValueError('Alarm state too large.')
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, temporary = tempfile.mkstemp(
                prefix='.outside-alarm-', suffix='.tmp', dir=str(self.path.parent)
            )
            with os.fdopen(fd, 'wb') as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            if os.path.islink(self.path):
                raise OSError('Alarm state must not be a symbolic link.')
            os.replace(temporary, self.path)
            temporary = None
            return True
        except (OSError, ValueError, TypeError):
            log.warning('Outside alarm state could not be saved')
            return False
        finally:
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass

    @staticmethod
    def _fresh_run():
        return {
            'lastTick': None,
            'lastAttemptAt': None,
            'lastBeatAt': None,  # last accepted check-in (local clock)
            'nextBeatAt': 0,
            'beatNow': True,
            'retryAt': None,
            'pauseUntil': None,
            'failures': 0,
            'problem': None,
            'problemAt': None,
            'lastKey': None,
            'lastState': None,
            'lastExpect': None,
            'alertAt': None,
            'armed': None,
            'offset': None,  # server clock - Mac clock
            'standing': None,  # {'envelopes', 'refs', 'exp', 'fp', 'limit'} not yet accepted
            'standingExp': None,
            'standingFp': None,
            'standingAt': None,
            'standingCount': None,
            'refresh': True,
            'limitPhones': MAX_PHONES,
            'dropContext': False,
            'stale': 0,
            'seqFloor': 0,
            'acceptedSeq': 0,
            'again': False,  # retry this check-in at once (smaller, or without sealed notices)
            'bareUntil': None,  # check in without sealed notices until then
            'pausedSince': None,  # the website's kill switch answered 503 (Retry-After >= 1 h)
            'resumeBy': None,  # after a pause the website may hold notices until then
            'testBlockedUntil': None,
            'lifecycle': None,
            'holdUntil': None,
            # The Mac slept: {'since', 'awakeSince'} (the loop's last pass before the sleep, and
            # the first after its latest gap) until a full wake; no regular check-in meanwhile.
            'asleep': None,
            'wakes': 0,  # the shell's did-wake notices so far
            'finalSent': False,
            'reregisterAt': 0,
            'newCredentials': False,
            'blocked': False,
            'serverErrors': [],  # (at, 5xx or None for a network error)
            'test': None,
            'gone': 0,
            'rejected': 0,
        }

    # --- helpers ---

    def _server_now(self, now):
        offset = self.run['offset']
        return now + offset if finite(offset) else now

    def _local(self, server_at):
        if not finite(server_at):
            return None
        offset = self.run['offset']
        return server_at - offset if finite(offset) else server_at

    def _text(self, code):
        """A problem line, with the website's host name ({host})."""
        return PROBLEMS[code].format(host=urlsplit(self.base).hostname or 'bloomformac.com')

    def _problem(self, code, now, retry_at=None, detail=None):
        text = self._text(code) + (' (%s)' % detail if detail else '')
        self.run['problem'] = {'code': code, 'text': text, 'retryAt': retry_at}
        self.run['problemAt'] = now

    def _clear_problem(self, *codes):
        problem = self.run['problem']
        if problem and (not codes or problem['code'] in codes):
            self.run['problem'] = None

    def _next_seq(self, now):
        seq = max(int(now * 1000), self.saved.get('seq', 0) + 1, self.run['seqFloor'])
        self.saved['seq'] = seq
        return seq

    def _account(self, ctx):
        account = ctx.get('account') if isinstance(ctx, dict) else None
        return account if isinstance(account, str) else ''

    def _ctx(self, now):
        try:
            ctx = self.context(now)
        except Exception:
            log.exception('Outside alarm context unavailable')
            ctx = {}
        return ctx if isinstance(ctx, dict) else {}

    def _credentials(self):
        ids = self.random_hex(16), self.random_hex(32), self.random_hex(12)
        if not (_hex(ids[0], 32) and _hex(ids[1], 64) and _hex(ids[2], 24)):
            raise ValueError('Invalid credentials.')
        return ids

    # --- the page's actions ---

    def status(self, remote=False, now=None):
        """The card's view (GET /api/guardian/alarm). phoneReady/phones: subscribed phones that
        can receive; phoneSwitch: the Notifications list's Offline notices phone switch, which
        gates every sealed notice."""
        now = self.clock() if now is None else now
        ctx = self._ctx(now)
        account = self._account(ctx)
        phones = self.sealer.count(account) if self.push is not None else 0
        switch = ctx.get('offlinePhone') is not False
        quiet = ctx.get('quietHours') if isinstance(ctx.get('quietHours'), dict) else {}
        with self.lock:
            saved, run = self.saved, self.run
            enabled = saved['enabled']
            settings = dict(saved['settings'])
            if not (finite(settings.get('snoozeUntil')) and settings['snoozeUntil'] > now):
                settings['snoozeUntil'] = None
            problem = copy.deepcopy(run['problem']) if enabled else None
            if enabled and not switch and problem is None:
                problem = {'code': 'switch', 'text': self._text('switch'), 'retryAt': None}
            if enabled and phones == 0 and problem is None:
                problem = {'code': 'phones', 'text': self._text('phones'), 'retryAt': None}
            deletions = saved['deletions']
            next_delete = min(
                (d['nextAttemptAt'] for d in deletions if d['attempts'] <= len(DELETE_DELAYS)),
                default=None,
            )
            test = copy.deepcopy(run['test'])
            phase = (
                ('on' if run['lastBeatAt'] is not None else 'starting')
                if enabled
                else ('turning-off' if deletions else 'off')
            )
            start, end = clock_minutes(quiet.get('start')), clock_minutes(quiet.get('end'))
            return {
                'available': True,
                'remote': bool(remote),
                'enabled': enabled,
                'phase': phase,
                'phoneReady': phones > 0,
                'phones': phones,
                'phoneSwitch': switch,
                'state': run['lastState'] if enabled else None,
                'expectWithinSec': run['lastExpect'] if enabled else None,
                'armed': run['armed'] if enabled else None,
                'lastCheckInAt': run['lastBeatAt'] if enabled else None,
                'alertAt': run['alertAt'] if enabled and run['armed'] else None,
                'nextCheckInAt': self._next_at() if enabled else None,
                'settings': settings,
                'graces': list(GRACES),
                'quietHours': {
                    'enabled': quiet.get('enabled') is True,
                    'start': quiet.get('start') if start is not None else None,
                    'end': quiet.get('end') if end is not None else None,
                    'usable': bool(
                        quiet.get('enabled') is True
                        and start is not None
                        and end is not None
                        and start != end
                        and (end - start) % 1440 <= 720
                    ),
                },
                'sealed': {
                    'phones': run['standingCount'] if enabled else None,
                    'expiresAt': self._local(run['standingExp']) if enabled else None,
                },
                'problem': problem,
                'deletion': {
                    'pending': bool(deletions),
                    'nextAttemptAt': next_delete,
                    'paused': bool(deletions) and next_delete is None,
                    'deletedAt': saved.get('deletedAt'),
                },
                'test': test,
                'incidents': [
                    {
                        k: i.get(k)
                        for k in ('id', 'state', 'silentSince', 'resolvedAt', 'alertedAt', 'note')
                    }
                    for i in saved['incidents'][:5]
                ],
                'resumeBy': run['resumeBy']
                if enabled and finite(run['resumeBy']) and run['resumeBy'] > now
                else None,
                'alarmId': saved['id'][:8] if enabled else None,
                'privacyUrl': PRIVACY_URL,
                'host': urlsplit(self.base).hostname,
                'development': self.base != ENDPOINT,
            }

    def _next_at(self):
        run = self.run
        if run['pauseUntil']:
            return run['pauseUntil']
        if run['retryAt']:
            return run['retryAt']
        return run['nextBeatAt'] or None

    def enable(self, consent, settings=None, now=None):
        """Turn offline notices on (from the Mac only; the route checks that): with the owner's
        consent, a phone that gets notifications and the Offline notices phone switch on."""
        now = self.clock() if now is None else now
        if consent is not True:
            raise ValueError('Tick the box to agree to the check-ins first.')
        ctx = self._ctx(now)
        if self.sealer.count(self._account(ctx)) == 0:
            raise ValueError(NEEDS_PHONE)
        if ctx.get('offlinePhone') is False:
            raise ValueError(SWITCH_OFF)
        change = self._settings_change(settings) if settings is not None else {}
        with self.lock:
            already = self.saved['enabled']
        if already:
            return self.status(now=now)
        with self.lock:
            try:
                alarm_id, secret, tag = self._credentials()
            except Exception:
                raise ValueError(self._text('storage')) from None
            previous = copy.deepcopy(self.saved)
            self.saved.update(
                enabled=True,
                id=alarm_id,
                secret=secret,
                tag=tag,
                base=self.base,
                registered=False,
                enabledAt=now,
                ack=None,
                lastContext=None,
                refs={},
                incidents=[],
                backPending=[],
                deletedAt=None,
            )
            self.saved['settings'].update(change)
            self.saved['settings']['snoozeUntil'] = None
            if not self._save():
                self.saved = previous
                raise ValueError(self._text('storage'))
            self.run = self._fresh_run()
        self.wake.set()
        return self.status(now=now)

    def disable(self, now=None):
        """Stop checking in and delete the website's copy (retried until it confirms)."""
        now = self.clock() if now is None else now
        with self.lock:
            if self.saved['enabled']:
                alarm_id, secret = self.saved['id'], self.saved['secret']
                deletions = self.saved['deletions']
                settings = self.saved['settings']
                self.saved = self._empty()
                self.saved.update(settings={**settings, 'snoozeUntil': None}, deletions=deletions)
                self._queue_deletion(alarm_id, secret, now)
                self.run = self._fresh_run()
                self._save()
        self.wake.set()
        return self.status(now=now)

    def _queue_deletion(self, alarm_id, secret, now):
        """The website's copy under these credentials is deleted (DELETE, retried), then they
        are forgotten. At most MAX_DELETIONS wait; the newest win."""
        keep = [d for d in self.saved['deletions'] if d['id'] != alarm_id]
        self.saved['deletions'] = keep[-(MAX_DELETIONS - 1) :] + [
            {'id': alarm_id, 'secret': secret, 'attempts': 0, 'nextAttemptAt': now}
        ]

    def retry_delete(self, now=None):
        now = self.clock() if now is None else now
        with self.lock:
            for item in self.saved['deletions']:
                item.update(attempts=0, nextAttemptAt=now)
            self._save()
        self.wake.set()
        return self.status(now=now)

    @staticmethod
    def _settings_change(change):
        """The settings the page may change: exactly graceSec, duringQuiet and lidAlert."""
        if not isinstance(change, dict) or set(change) - {'graceSec', 'duringQuiet', 'lidAlert'}:
            raise ValueError('Unknown request.')
        if 'graceSec' in change and (
            type(change['graceSec']) is not int or change['graceSec'] not in GRACES
        ):
            raise ValueError('Choose 10, 15, 30 or 60 minutes.')
        for key in ('duringQuiet', 'lidAlert'):
            if key in change and type(change[key]) is not bool:
                raise ValueError('Choose on or off.')
        return dict(change)

    def update_settings(self, change, now=None):
        now = self.clock() if now is None else now
        change = self._settings_change(change)
        with self.lock:
            self.saved['settings'].update(change)
            if not self._save():
                raise ValueError(self._text('storage'))
            self.run['beatNow'] = True
        self.wake.set()
        return self.status(now=now)

    def snooze(self, choice, now=None):
        """The card's Pause (1 hour, 4 hours, until 8 AM; 'off' resumes)."""
        now = self.clock() if now is None else now
        if choice not in SNOOZES:
            raise ValueError('Choose 1 hour, 4 hours or until 8 AM.')
        with self.lock:
            if not self.saved['enabled']:
                raise ValueError('Offline notices are off.')
            seconds = SNOOZES[choice]
            if seconds is None:
                until = next_local_hour(now)
            else:
                until = now + seconds if seconds else None
            if until is not None:
                until = min(until, now + MAX_EXPECT)
            self.saved['settings']['snoozeUntil'] = until
            if not self._save():
                raise ValueError(self._text('storage'))
            self.run['beatNow'] = True
        self.wake.set()
        return self.status(now=now)

    def test(self, now=None):
        """Queue a test notification through the website (sent by the loop within seconds).
        Refused while the Offline notices phone switch is off."""
        now = self.clock() if now is None else now
        switch = self._ctx(now).get('offlinePhone') is not False
        with self.lock:
            if not self.saved['enabled'] or not self.saved.get('registered'):
                raise ValueError('Wait until offline notices are on.')
            if not switch:
                raise ValueError(self._text('switch'))
            last = (self.run['test'] or {}).get('requestedAt')
            if finite(last) and 0 <= now - last < TEST_EVERY:
                raise ValueError('Wait a minute before sending another test.')
            blocked = self.run['testBlockedUntil']
            if finite(blocked) and now < blocked:
                raise ValueError(
                    'The website’s daily test limit is reached. Try again after %s.'
                    % clock_label(blocked)
                )
            self.run['test'] = {
                'pending': True,
                'requestedAt': now,
                'at': None,
                'phones': 0,
                'delivered': 0,
                'refused': 0,
                'reason': None,
                'retryAt': None,
                'error': None,
            }
        self.wake.set()
        return self.status(now=now)

    def timeline(self):
        """Incidents seen after silences, newest first (for Guardian's screen, G8)."""
        with self.lock:
            return copy.deepcopy(self.saved['incidents'])

    # --- the loop ---

    def start(self):
        with self.lock:
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(
                    target=self._loop, daemon=True, name='bloom-outside-alarm'
                )
                self.thread.start()

    def _loop(self):
        while not self.stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception('Outside alarm check failed')
            self.wake.wait(5)
            self.wake.clear()

    def tick(self, now=None):
        """One pass: due deletions, "back" notes, registration, the check-in and a test.
        Network calls run here, on the loop thread, one at a time and bounded.

        A gap in the loop (the process didn't run for WAKE_GAP) is a sleep or a stall. After a
        sleep check-in, or when kern.sleeptime says the Mac went to sleep during the gap, it
        slept: only deletions run until it is fully awake (_awake), so a maintenance DarkWake
        (about 45 s, with network) neither tells the website this Mac is up nor sends a "back"
        note while it sleeps on (Review A1). A stall checks in at once, as before."""
        now = self.clock() if now is None else now
        with self.lock:
            run = self.run
            idle = not self.saved['enabled'] and not self.saved['deletions']
            last = run['lastTick']
            run['lastTick'] = now
            if last is not None and now < last - 1:
                self._clock_back(now - last)
            gap = last is not None and now - last > WAKE_GAP
            pending = run['lifecycle'] or {}
            sleeping = pending.get('event') == 'will-sleep' and run['holdUntil'] is not None
            wakes = run['wakes']
        if idle:
            return
        if gap:
            slept = True if sleeping else self._slept(last)
            with self.lock:
                run = self.run
                if run['wakes'] != wakes:
                    pass  # the shell's did-wake came meanwhile: it scheduled the check-in
                elif slept:
                    if run['asleep'] is None:
                        log.info('Outside alarm: this Mac slept; check-ins wait for a full wake')
                    since = run['asleep']['since'] if run['asleep'] else last
                    run.update(asleep={'since': since, 'awakeSince': now}, holdUntil=None)
                elif run['asleep'] is None:
                    # The process stalled (or the clock jumped) and the Mac didn't sleep.
                    run.update(lifecycle=None, holdUntil=None, beatNow=True)
        self._deletions(now)
        if not self._awake(now):
            return
        self._back_notes(now)
        with self.lock:
            if not self.saved['enabled'] or self.run['blocked']:
                return
            registered = self.saved.get('registered')
        if not registered:
            if self._due(now, registration=True):
                self._register(now)
            return
        ctx = self._ctx(now)
        if self._beat_due(now, ctx):
            self._beat(now, ctx)
        with self.lock:
            test = self.run['test']
            pending = bool(test and test.get('pending'))
        if pending:
            self._test(now, ctx)

    def _read(self, name):
        """A system reading (SYSTEM: bounded, read-only commands), None when it fails."""
        try:
            return self.system[name]()
        except Exception:
            return None

    def _slept(self, last):
        """Whether the Mac went to sleep while the loop was stopped (since `last`, its last pass):
        kern.sleeptime is after it (SLEEP_SLACK for the moments macOS takes to go to sleep).
        False: the process only stalled, or the clock jumped. None: unreadable (then as a
        stall, as before)."""
        at = self._read('sleep')
        if not finite(at):
            return None
        return at >= last - SLEEP_SLACK

    def _awake(self, now):
        """Whether regular work (check-ins, "back" notes, registration, tests) may run. After a
        sleep the shell's did-wake ends the hold (macOS posts it only for a full wake); without
        it, AWAKE_CONFIRM of running without a gap does (a maintenance DarkWake lasts about
        45 s), unless the lid is closed and closing it sleeps this Mac."""
        with self.lock:
            asleep = self.run['asleep']
            if asleep is None:
                return True
            if now - asleep['awakeSince'] < AWAKE_CONFIRM:
                return False
        root = self._read('root') or {}
        with self.lock:
            asleep = self.run['asleep']
            if asleep is None:
                return True
            if root.get('lidClosed') is True and root.get('lidSleeps') is True:
                asleep['awakeSince'] = now  # still a DarkWake: look again later
                return False
            self.run.update(asleep=None, lifecycle=None, beatNow=True)
        log.info('Outside alarm: awake without a wake notice; checking in again')
        return True

    def _clock_back(self, step):
        """The wall clock went back (step < 0): the schedule moves with it (Review A N4), so a
        check-in due in a minute doesn't wait for the clock to catch up (a false notice)."""
        run = self.run
        for key in SCHEDULE_KEYS:
            if finite(run[key]) and run[key]:
                run[key] += step
        if run['asleep']:
            run['asleep'] = {k: v + step for k, v in run['asleep'].items()}
        for item in self.saved['deletions']:
            if item['nextAttemptAt']:
                item['nextAttemptAt'] += step

    def _due(self, now, registration=False):
        run = self.run
        if run['pauseUntil'] and now < run['pauseUntil']:
            return False
        if run['retryAt'] is not None:
            return now >= run['retryAt']
        return registration or run['beatNow'] or now >= run['nextBeatAt']

    def _beat_due(self, now, ctx):
        with self.lock:
            run = self.run
            if run['asleep'] is not None:
                return False
            if run['holdUntil'] and now < run['holdUntil']:
                return False
            if run['holdUntil']:
                # The sleep or quit didn't happen (cancelled): back to the regular schedule.
                run.update(holdUntil=None, lifecycle=None, finalSent=False)
            if run['pauseUntil'] and now < run['pauseUntil']:
                return False
            if run['retryAt'] is not None:
                return now >= run['retryAt']
            if run['beatNow'] or now >= run['nextBeatAt']:
                return True
            state, expect, _ = plan(ctx, None, self.saved['settings'], now)
            key = self._key(state, expect, ctx, now)
            last = run['lastAttemptAt']
            return key != run['lastKey'] and (last is None or now - last >= CHANGE_GAP)

    def _key(self, state, expect, ctx, now):
        settings = self.saved['settings']
        return (
            state,
            expect is None,
            settings['graceSec'],
            json.dumps(quiet_setting(ctx.get('quietHours'), not settings['duringQuiet'], now)),
            finite(settings.get('snoozeUntil')) and settings['snoozeUntil'] > now,
            ctx.get('offlinePhone') is not False,
        )

    # --- check-ins ---

    def _beat(self, now, ctx, lifecycle=None, timeout=TIMEOUT, deadline=None):
        """Send one check-in; True when the website accepted it. A check-in the website
        refused for its size (413) or its sealed notices (400) goes again at once, smaller.
        deadline: time.monotonic() by which a lifecycle check-in is done; the network timeout
        is what is left (at least LIFECYCLE_MIN for the first try, none for another)."""
        for attempt in range(3):
            prepared = self._prepare_beat(now, ctx, lifecycle)
            if prepared is None:
                return False
            body, secret, info = prepared
            wait = timeout
            if deadline is not None:
                left = deadline - time.monotonic()
                if attempt and left < LIFECYCLE_MIN:
                    return False
                wait = max(LIFECYCLE_MIN, min(LIFECYCLE_TIMEOUT, left))
            try:
                status, payload, headers = self.transport(
                    'POST',
                    self.routes['beat'],
                    body,
                    {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + secret},
                    wait,
                )
            except Exception:
                status, payload, headers = None, None, {}
            del body
            ok = self._after_beat(now, info, status, _json(payload), headers)
            with self.lock:
                again, self.run['again'] = self.run['again'], False
            if ok or not again:
                return ok
        return False

    def _prepare_beat(self, now, ctx, lifecycle=None):
        """(body, secret, info) for a check-in now, or None: off, not registered, or a regular
        check-in while a sleep or quit holds them (it would overtake the lifecycle check-in with
        a later sequence number and a 330-second deadline: Review A N3)."""
        account = self._account(ctx)
        name = mac_name(ctx.get('name'))
        # The Offline notices phone switch: off, nothing is sealed and the website's set is
        # cleared (an empty set), so it has nothing to send.
        switch = ctx.get('offlinePhone') is not False
        with self.lock:
            saved, run = self.saved, self.run
            if not saved['enabled'] or not saved.get('registered'):
                return None
            if lifecycle is None and (
                run['asleep'] is not None or (run['holdUntil'] and now < run['holdUntil'])
            ):
                return None
            settings = saved['settings']
            state, expect, kind = plan(ctx, lifecycle, settings, now)
            server_now = self._server_now(now)
            tag = saved['tag']
            if run['bareUntil'] is not None and now >= run['bareUntil']:
                run.update(bareUntil=None, refresh=True)  # seal again after the bare hour
            bare = run['bareUntil'] is not None
            phones = self.sealer.count(account) if switch else 0
            # The standing notice: sealed again when missing, old or out of date.
            fp = self.sealer.fingerprint(account, name, tag, switch)
            pending = run['standing']
            if pending is not None and (
                pending['fp'] != fp
                or pending['limit'] != run['limitPhones']
                or (finite(pending['exp']) and pending['exp'] - server_now < TOKEN_RESIGN_BELOW)
            ):
                pending = None
            # No phone (or the switch off) and the empty set already went up: nothing to seal.
            empty = run['standingAt'] is not None and run['standingFp'] == fp and not phones
            if bare:
                pending = None
            elif (
                pending is None
                and not empty
                and (
                    run['refresh']
                    or run['standingAt'] is None
                    or run['standingFp'] != fp
                    or (
                        finite(run['standingExp'])
                        and run['standingExp'] - server_now < TOKEN_RESIGN_BELOW
                    )
                )
            ):
                envelopes, refs, exp = (
                    self.sealer.seal(
                        account,
                        standing_payload(name, tag),
                        server_now,
                        limit=run['limitPhones'],
                    )
                    if phones
                    else ([], {}, None)
                )
                if envelopes or not phones:
                    pending = {
                        'envelopes': envelopes,  # [] clears the website's set: no phone left
                        'refs': refs,
                        'exp': exp,
                        'fp': fp,
                        'limit': run['limitPhones'],
                    }
                    run['standing'] = pending
                # else sealing failed with phones there: the website keeps its current set
            context = None
            if kind and state in CONTEXT_STATES and phones and not run['dropContext'] and not bare:
                battery = (lifecycle or {}).get('battery') or ctx.get('battery')
                sealed, refs, _ = self.sealer.seal(
                    account,
                    context_payload(kind, name, now, tag, battery),
                    server_now,
                    limit=run['limitPhones'],
                )
                context = sealed or None
                if refs:
                    saved['refs'] = {**saved.get('refs', {}), **refs}
            quiet = quiet_setting(ctx.get('quietHours'), not settings['duringQuiet'], now)
            body = {
                'schema': SCHEMA,
                'id': saved['id'],
                'seq': self._next_seq(now),
                'appVersion': self.version,
                'state': state,
                'expectWithinSec': expect,
                'settings': {'graceSec': settings['graceSec'], 'quiet': quiet},
            }
            if pending is not None:
                body['envelopes'] = pending['envelopes']
            if context:
                body['contextEnvelopes'] = context
            if saved.get('ack'):
                body['ack'] = saved['ack']
            encoded = json.dumps(body, separators=(',', ':'), allow_nan=False).encode()
            if len(encoded) > MAX_BEAT and context:
                body.pop('contextEnvelopes')
                context = None
                encoded = json.dumps(body, separators=(',', ':'), allow_nan=False).encode()
            run['lastAttemptAt'] = now
            self._save()  # the sequence number survives a restart
            info = {
                'id': saved['id'],
                'seq': body['seq'],
                'state': state,
                'expect': expect,
                'kind': kind if context else None,
                'contextSent': bool(context),
                'sealed': pending is not None or bool(context),
                'standing': pending,
                'lifecycle': lifecycle,
                'key': self._key(state, expect, ctx, now),
                'ack': saved.get('ack'),
                'account': account,
                'name': name,
                'phones': phones,  # phones sealed for (0 while the phone switch is off)
                'quiet': quiet,
            }
            return encoded, saved['secret'], info

    def _after_beat(self, now, info, status, reply, headers):
        with self.lock:
            saved, run = self.saved, self.run
            if not saved['enabled'] or saved.get('id') != info['id']:
                return False  # turned off (or new credentials) meanwhile
            if status == 200 and isinstance(reply, dict) and reply.get('status') == 'stale':
                if finite(reply.get('serverTime')):
                    run['offset'] = reply['serverTime'] - now
                run['stale'] += 1
                last = reply.get('lastSeq')
                if run['stale'] >= STALE_LIMIT and type(last) is int and last > 0:
                    # This Mac's clock went back, or its state was restored: continue after it.
                    run['seqFloor'] = last + 1
                    run['stale'] = 0
                    run['retryAt'] = now + 5
                else:
                    run['retryAt'] = None
                    run['nextBeatAt'] = now + BEAT_SECONDS + self.jitter(JITTER_SECONDS)
                run['beatNow'] = False
                return False
            if status == 200 and isinstance(reply, dict) and reply.get('status') == 'ok':
                self._accepted(now, info, reply)
                return True
            self._failed(now, status, headers, info, reply)
            return False

    def _accepted(self, now, info, reply):
        saved, run = self.saved, self.run
        server_time = reply.get('serverTime')
        if finite(server_time):
            run['offset'] = server_time - now
        if info['seq'] < run['acceptedSeq']:
            # An older check-in answered after a newer one (a lifecycle check-in overtook it):
            # the newer one's state stands.
            self._problems(now, info, (reply.get('envelopes') or {}).get('problems'))
            return
        run['acceptedSeq'] = info['seq']
        run.update(
            failures=0,
            retryAt=None,
            pauseUntil=None,
            stale=0,
            beatNow=False,
            dropContext=False,
            lastBeatAt=now,
            lastKey=info['key'],
            lastState=info['state'],
            lastExpect=info['expect'],
            nextBeatAt=now + BEAT_SECONDS + self.jitter(JITTER_SECONDS),
        )
        run['newCredentials'] = False
        self._resumed(now)
        self._clear_problem(
            'unreachable', 'server', 'paused', 'update', 'full', 'credentials', 'unavailable'
        )
        due = reply.get('dueAt')
        run['armed'] = finite(due)
        run['alertAt'] = self._local(due) if finite(due) else None
        if info['standing'] is not None:
            standing = info['standing']
            run.update(
                standing=None,
                standingFp=standing['fp'],
                standingExp=standing['exp'],
                standingAt=now,
                standingCount=len(standing['envelopes']),
                refresh=False,
            )
            saved['refs'] = {**standing['refs']}
        envelopes = reply.get('envelopes') if isinstance(reply.get('envelopes'), dict) else {}
        if envelopes.get('refresh') is True:
            run['refresh'] = True
        if type(envelopes.get('count')) is int:
            run['standingCount'] = envelopes['count']
            if envelopes['count'] == 0 and info['phones']:
                run['refresh'] = True
                run['nextBeatAt'] = min(run['nextBeatAt'], now + 30)
        if finite(envelopes.get('expiresAt')):
            run['standingExp'] = envelopes['expiresAt']
        self._problems(now, info, envelopes.get('problems'))
        if info['standing'] is not None and not envelopes.get('problems'):
            # A fresh set went up cleanly: earlier gone phones or rejected alerts are dealt with.
            self._clear_problem('gone', 'rejected', 'clock')
            run['rejected'] = 0
        incident = reply.get('incident')
        if isinstance(incident, dict) and _hex(incident.get('id'), 16):
            self._incident(now, info, incident)  # before the context below is replaced
        elif info['ack']:
            saved['ack'] = None  # the website no longer reports it: acknowledged
        # A context applies only to the silence right after the check-in that carried it.
        if info['contextSent']:
            saved['lastContext'] = {'kind': info['kind'], 'at': now}
        elif info['lifecycle'] is None:
            saved['lastContext'] = None
        self._save()

    def _resumed(self, now):
        """The website answers again after its kill switch: it may hold notices for 65 min."""
        if self.run['pausedSince'] is not None:
            self.run.update(pausedSince=None, resumeBy=now + ALERT_HOLD_AFTER_PAUSE)

    def _paused(self, now, wait):
        """A 503 with Retry-After of an hour or more is the website's kill switch."""
        if wait >= 3600:
            if self.run['pausedSince'] is None:
                self.run['pausedSince'] = now
            self.run['resumeBy'] = None
            self._problem('paused', now, now + min(wait, 3600))
            return True
        return False

    def _problems(self, now, info, problems):
        if not isinstance(problems, list):
            return
        refs = self.saved.get('refs') or {}
        for problem in problems[:8]:
            if not isinstance(problem, dict):
                continue
            if problem.get('status') == 'gone':
                if not _push_gone(problem):  # not the push service's 404/410: phone left alone
                    continue
                self.run['gone'] += 1
                self.sealer.mark_gone(info['account'], refs.get(problem.get('ref')))
                self.run['refresh'] = True
                self._problem('gone', now)
            elif problem.get('status') == 'rejected':
                # The website's own checks (a reason like 'token' or 'expiry') or the push
                # service's refusal (its reason and HTTP code): seal again; say so if it repeats.
                self.run['rejected'] += 1
                self.run['refresh'] = True
                reason = safe_reason(problem.get('reason'))
                if reason == 'clock':
                    self._problem('clock', now)
                elif self.run['rejected'] >= 2:
                    self._problem('rejected', now, detail=reason)

    def _failed(self, now, status, headers, info, reply=None):
        """A check-in (or registration) the website didn't accept. A 401, 403 or 404 counts
        only as the website's own JSON answer (_website_error); any other answer, such as a
        firewall's page, backs off like a server error (Review A B2)."""
        run = self.run
        run['beatNow'] = False
        website = _website_error(reply)
        if status == 400 and info.get('sealed') and run['bareUntil'] is None:
            # The website refuses a whole check-in for a bad sealed set (duplicate refs, a
            # context with another state): check in without sealed notices for an hour.
            run.update(bareUntil=now + BARE_SECONDS, again=True, standing=None)
            self._problem('rejected', now)
        elif status == 400:
            run['pauseUntil'] = now + PAUSE_ON_INVALID
            self._problem('update', now, run['pauseUntil'])
        elif status in (401, 403) and website:
            if not run['newCredentials']:
                # Once: new credentials, registered again (the website rejected these).
                self._renew(now)
            else:
                run['blocked'] = True
                self._problem('credentials', now)
        elif status == 404 and website:
            # The website cleaned this ID up (30 days without a check-in): register it again.
            if now - run['reregisterAt'] >= REREGISTER_EVERY:
                run['reregisterAt'] = now
                self.saved['registered'] = False
                run['retryAt'] = None
                self._save()
            else:
                run['retryAt'] = now + BEAT_SECONDS
        elif status == 413:
            if info.get('contextSent') and not run['dropContext']:
                run.update(dropContext=True, again=True)
            elif info.get('standing') is not None and run['limitPhones'] > 2:
                run.update(limitPhones=2, standing=None, refresh=True, again=True)
            else:
                run['pauseUntil'] = now + PAUSE_ON_INVALID
                self._problem('update', now, run['pauseUntil'])
        elif status == 429:
            run['retryAt'] = now + min(BEAT_SECONDS, _retry_after(headers, 60))
        elif status == 503:
            wait = _retry_after(headers, 300)
            run['retryAt'] = now + min(wait, 3600)
            run['serverErrors'].append((now, 503))
            if not self._paused(now, wait):
                self._problem('server', now, run['retryAt'])
        else:
            # No answer (the network), or one the website didn't mean for this Mac: a 5xx, a
            # firewall's or a missing route's page (the website's side, for the "back" note).
            run['failures'] += 1
            delay = RETRY_DELAYS[min(run['failures'], len(RETRY_DELAYS)) - 1]
            delay = min(BEAT_SECONDS, delay) + self.jitter(min(5, delay / 10))
            run['retryAt'] = now + delay
            server = type(status) is int
            run['serverErrors'].append((now, status if server else None))
            if server:
                self._problem('server', now, run['retryAt'])
            elif run['failures'] >= 2:
                self._problem('unreachable', now, run['retryAt'])
        run['serverErrors'] = [e for e in run['serverErrors'] if now - e[0] < 86400][-200:]

    def _renew(self, now):
        """New credentials after the website rejected these. The old ID is deleted first (a
        DELETE the website refuses for dead credentials is forgotten), so its row can't send a
        notice while this Mac checks in under the new one (Review A B2)."""
        try:
            alarm_id, secret, tag = self._credentials()
        except Exception:
            self.run['blocked'] = True
            self._problem('storage', now)
            return
        self._queue_deletion(self.saved['id'], self.saved['secret'], now)
        self.saved.update(id=alarm_id, secret=secret, tag=tag, registered=False, ack=None, refs={})
        self.run.update(newCredentials=True, retryAt=None, standing=None, refresh=True)
        self._save()

    # --- incidents and the "back" note ---

    def _incident(self, now, info, incident):
        saved = self.saved
        iid = incident['id']
        entries = saved['incidents']
        entry = next((e for e in entries if e.get('id') == iid), None)
        if entry is None:
            entry = {'id': iid, 'seen': 0, 'back': False, 'firstSeenAt': now}
            entries.insert(0, entry)
            del entries[KEEP_INCIDENTS:]
        entry['seen'] += 1
        for key in ('silentSince', 'heldUntil', 'alertedAt', 'resolvedAt'):
            value = incident.get(key)
            entry[key] = self._local(value) if finite(value) else entry.get(key)
        state = incident.get('state')
        entry['state'] = state if isinstance(state, str) and len(state) <= 16 else None
        deliveries = incident.get('deliveries')
        deliveries = deliveries if isinstance(deliveries, list) else []
        refs = saved.get('refs') or {}
        for delivery in deliveries[:8]:
            if _push_gone(delivery):
                self.sealer.mark_gone(info['account'], refs.get(delivery.get('ref')))
                self.run['refresh'] = True
        silent = entry.get('silentSince') or now
        back_at = entry.get('resolvedAt') or now
        if entry.get('alertedAt') and not entry['back']:
            entry['back'] = True
            fault = self._website_fault(silent, back_at)
            cause = None if fault else self._cause(silent, back_at)
            # The website sets alertedAt when it sent the notice, even if every push service
            # refused it (staging, Sep 29): say so rather than "you were notified".
            codes = [
                d['code']
                for d in deliveries[:8]
                if isinstance(d, dict) and type(d.get('code')) is int
            ]
            refused = (
                codes[0] if codes and not any(200 <= c <= 202 for c in codes) else None
            )
            title, body = back_text(
                info['name'], back_at, silent, entry['alertedAt'], cause, fault, refused
            )
            entry['note'] = body
            saved['backPending'] = (
                saved['backPending']
                + [{'id': iid, 'title': title, 'body': body, 'at': now}]
            )[-KEEP_INCIDENTS:]
        elif not entry.get('alertedAt'):
            # Once resolved, the website reports 'resolved'; heldUntil says it was held: until
            # the quiet hours this Mac sent ended, or an hour after the last notice.
            if entry.get('heldUntil'):
                quiet = held_for_quiet(entry['heldUntil'], info.get('quiet'))
                why = 'quiet hours' if quiet else 'at most one an hour'
            else:
                why = {
                    'suppressed': 'at most six a day',
                    'undeliverable': 'no phone could receive it',
                }.get(entry.get('state'))
            entry['note'] = 'Offline %s–%s; %s.' % (
                clock_label(silent),
                clock_label(back_at),
                'no notification (%s)' % why if why else 'no notification was sent',
            )
        # Acknowledge once the notice is known, or on the second sighting (a send may still have
        # been in flight when the first check-in resolved it).
        if entry.get('alertedAt') or entry['seen'] >= 2:
            saved['ack'] = iid
        self._send_back_notes(now, info['account'])

    def _cause(self, silent, back_at):
        context = self.saved.get('lastContext')
        if context and abs(context['at'] - silent) <= 180:
            return context['kind']
        boot = self._read('boot')
        if finite(boot) and silent < boot <= back_at + 60:
            return 'restart'
        return None

    def _website_fault(self, silent, back_at):
        """(first, last) server-error answers inside the silence when every failed check-in
        then was the website's fault, else None."""
        inside = [e for e in self.run['serverErrors'] if silent <= e[0] <= back_at]
        if len(inside) < 2 or any(e[1] is None for e in inside):
            return None
        return inside[0][0], inside[-1][0]

    def _back_notes(self, now):
        with self.lock:
            if not self.saved['backPending']:
                return
        account = self._account(self._ctx(now))
        with self.lock:
            self._send_back_notes(now, account)

    def _send_back_notes(self, now, account):
        """The Mac itself says it's back (alerts.py fan-out: the Mac and the phones, as the
        owner's Offline notices switches say; 'problems' in a build without that kind), once per
        incident. It is good news, so quiet hours hold it like a recovery that worked
        (urgent=False; Wave 1, Andrew Sep 29) and it goes out when they end, up to BACK_HELD
        later; a note that can't go out for another reason is dropped after BACK_FRESH. Its text
        says when the Mac came back."""
        if self.alerts is None:
            self.saved['backPending'] = []
            return
        try:
            from alerts import OFF, QUIET, SENT
            import notify_settings

            kind = 'offline' if 'offline' in notify_settings.KINDS else 'problems'
        except Exception:
            return
        remaining = []
        for note in self.saved['backPending']:
            limit = BACK_HELD if note.get('held') is True else BACK_FRESH
            if not 0 <= now - note.get('at', now) <= limit:
                continue
            try:
                result = self.alerts.send(
                    account,
                    kind,
                    'alarm-back-' + note['id'],
                    note['title'],
                    note['body'],
                    screen='overview',
                    now=now,
                    urgent=False,
                )
            except Exception:
                log.exception('Outside alarm back note failed')
                result = None
            if result == QUIET:
                note = {**note, 'held': True}
            if result not in (SENT, OFF):
                remaining.append(note)
        if remaining != self.saved['backPending']:
            self.saved['backPending'] = remaining
            self._save()

    # --- registration, deletion and tests ---

    def _request(self, route, body, secret, timeout=TIMEOUT, method='POST'):
        encoded = json.dumps(body, separators=(',', ':')).encode()
        try:
            return self.transport(
                method,
                self.routes[route],
                encoded,
                {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + secret},
                timeout,
            )
        except Exception:
            return None, None, {}

    def _register(self, now):
        with self.lock:
            if not self.saved['enabled']:
                return
            alarm_id, secret = self.saved['id'], self.saved['secret']
            self.run['lastAttemptAt'] = now
        status, payload, headers = self._request(
            'register', {'schema': SCHEMA, 'id': alarm_id, 'appVersion': self.version}, secret
        )
        with self.lock:
            run = self.run
            if not self.saved['enabled'] or self.saved.get('id') != alarm_id:
                return
            date = (headers or {}).get('Date')
            if date and not finite(run['offset']):
                try:
                    stamp = datetime.datetime.strptime(date, '%a, %d %b %Y %H:%M:%S GMT')
                    run['offset'] = stamp.replace(tzinfo=datetime.timezone.utc).timestamp() - now
                except ValueError:
                    pass
            reply = _json(payload)
            ready = False
            if status in (200, 201):
                self.saved['registered'] = True
                run.update(retryAt=None, failures=0, beatNow=True, refresh=True, standing=None)
                self._resumed(now)
                self._clear_problem(
                    'full', 'unreachable', 'server', 'paused', 'update', 'unavailable'
                )
                self._save()
                ready = True
            elif status == 429:
                wait = _retry_after(headers, 60)
                run['retryAt'] = now + wait
                if wait >= 3600:  # the website's install or daily cap (never its message text)
                    self._problem('full', now, run['retryAt'])
            elif status == 404:
                # This website has no offline notices (yet): say so, and ask again later
                # rather than every 5 minutes behind a "starting" card (Review A N5).
                run['retryAt'] = now + UNAVAILABLE_RETRY
                self._problem('unavailable', now, run['retryAt'])
            elif status == 403 and _website_error(reply) and not run['newCredentials']:
                self._renew(now)  # that ID was taken or deleted lately: a new one, once
            else:
                self._failed(now, status, headers, {'contextSent': False}, reply)
        if ready:
            self._beat(now, self._ctx(now))

    def _deletions(self, now):
        with self.lock:
            due = [
                dict(d)
                for d in self.saved['deletions']
                if d['attempts'] <= len(DELETE_DELAYS) and d['nextAttemptAt'] <= now
            ]
        for item in due:
            status, payload, _ = self._request(
                'delete', {'schema': SCHEMA, 'id': item['id']}, item['secret'], method='DELETE'
            )
            website = _website_error(_json(payload))
            with self.lock:
                current = next(
                    (d for d in self.saved['deletions'] if d['id'] == item['id']), None
                )
                if current is None:
                    continue
                if status == 204 or (status in (404, 403) and website):
                    # Deleted, nothing to delete, or not ours to delete: forget the credentials.
                    # (A firewall's 403 page deletes nothing: tried again, as for no answer.)
                    self.saved['deletions'].remove(current)
                    self.saved['deletedAt'] = now
                else:
                    # Every minute for 30 minutes, then after 30 min, 6 h and 24 h, then the
                    # card's Retry now.
                    current['attempts'] += 1
                    current['nextAttemptAt'] = (
                        now + DELETE_DELAYS[current['attempts'] - 1]
                        if current['attempts'] <= len(DELETE_DELAYS)
                        else 0
                    )
                self._save()

    def _test(self, now, ctx):
        account = self._account(ctx)
        name = mac_name(ctx.get('name'))
        with self.lock:
            if not self.saved['enabled']:
                return
            alarm_id, secret = self.saved['id'], self.saved['secret']
            server_now = self._server_now(now)
            if ctx.get('offlinePhone') is False:  # switched off since the test was asked for
                if self.run['test'] is not None:
                    self.run['test'].update(pending=False, error=self._text('switch'))
                return
        envelopes, refs, _ = self.sealer.seal(
            account, trial_payload(name), server_now, ttl=TEST_TTL
        )
        if not envelopes:
            with self.lock:
                if self.run['test'] is not None:
                    self.run['test'].update(pending=False, error=self._text('phones'))
            return
        status, payload, headers = self._request(
            'test', {'schema': SCHEMA, 'id': alarm_id, 'envelopes': envelopes}, secret, timeout=12
        )
        reply = _json(payload) or {}
        with self.lock:
            test = self.run['test']
            if test is None or self.saved.get('id') != alarm_id:
                return
            test.update(pending=False, phones=len(envelopes))
            if status == 200:
                self._test_result(now, account, refs, test, reply)
            elif status == 429:
                wait = _retry_after(headers, 60)
                test['retryAt'] = now + wait
                if wait > TEST_MINUTE:  # the daily cap, until UTC midnight
                    self.run['testBlockedUntil'] = test['retryAt']
                    test['error'] = 'The website’s daily test limit is reached.'
                else:
                    test['error'] = 'The website allows one test a minute.'
            elif status == 503:
                wait = _retry_after(headers, 300)
                self._paused(now, wait)
                test['error'] = (
                    'Tests are paused while BloomGauge’s website is under maintenance.'
                )
            elif status == 413:
                test['error'] = 'The test notification was too large for the website.'
            elif status == 404:
                test['error'] = (
                    'The website doesn’t know this Mac’s check-ins yet. Try again in a minute.'
                )
            elif status is None:
                test['error'] = 'BloomGauge couldn’t reach %s. Try again.' % urlsplit(
                    self.base
                ).hostname
            else:
                test['error'] = 'The website couldn’t send the test (HTTP %d).' % status

    def _test_result(self, now, account, refs, test, reply):
        """A 200 from /test: the push services' answers (deliveries) and the website's problems
        (the same shape as a check-in's: gone phones, refused notices with a reason)."""
        deliveries = reply.get('deliveries')
        deliveries = deliveries if isinstance(deliveries, list) else []
        problems = reply.get('problems')
        problems = problems if isinstance(problems, list) else []
        accepted = (200, 201, 202)
        delivered = [
            d for d in deliveries if isinstance(d, dict) and d.get('code') in accepted
        ]
        refused = [
            p for p in problems if isinstance(p, dict) and p.get('status') == 'rejected'
        ] + [
            d
            for d in deliveries
            if isinstance(d, dict)
            and type(d.get('code')) is int
            and d['code'] not in accepted + (404, 410)
            and not any(isinstance(p, dict) and p.get('ref') == d.get('ref') for p in problems)
        ]
        gone = [d for d in deliveries if _push_gone(d)]
        for item in gone:
            self.sealer.mark_gone(account, refs.get(item.get('ref')))
            self.run['refresh'] = True
        for problem in problems[:8]:
            if _push_gone(problem) and problem.get('status') == 'gone':
                self.sealer.mark_gone(account, refs.get(problem.get('ref')))
                self.run['refresh'] = True
        reason = next((safe_reason(r.get('reason')) for r in refused if r.get('reason')), None)
        test.update(at=now, delivered=len(delivered), refused=len(refused), reason=reason)
        test['error'] = (
            None
            if delivered
            else 'The website sent the test, but no phone accepted it.'
        )

    # --- lifecycle (the Swift shell: sleep, wake, power off, quit) ---

    def lifecycle(self, event, reason=None, now=None):
        """A lifecycle event from the Swift shell. Sleep, power-off and quit check-ins go out
        here within LIFECYCLE_BUDGET of the request's arrival (the caller waits 3 s at sleep and
        power off, 2 s at quit); a wake only schedules one. NSWorkspace posts these only from a
        full wake, never in a maintenance DarkWake."""
        started = time.monotonic()
        if event not in EVENTS:
            raise ValueError('Unknown lifecycle event.')
        if event == 'will-quit' and reason not in QUIT_REASONS:
            reason = 'user'
        now = self.clock() if now is None else now
        with self.lock:
            active = self.saved['enabled'] and self.saved.get('registered')
            if event == 'did-wake':
                # Fully awake: check in at once. lastTick moves too, so the loop's first pass
                # after the sleep isn't taken for another sleep.
                self.run.update(
                    lifecycle=None, holdUntil=None, asleep=None, beatNow=True, lastTick=now
                )
                self.run['wakes'] += 1
        if event == 'did-wake':
            self.wake.set()
            return {'ok': True}
        if not active:
            return {'ok': True}
        record = {
            'event': event,
            'reason': reason,
            'at': now,
            'deadline': started + LIFECYCLE_BUDGET,
            'done': threading.Event(),  # set once this check-in is over (final() waits for it)
            'inflight': True,
        }
        # Held from here on, before the readings below: no regular check-in overtakes this one
        # and final() waits for it.
        with self.lock:
            self.run['lifecycle'] = record
            self.run['asleep'] = None  # the shell says this only from a full wake
            self.run['holdUntil'] = now + (HOLD_SLEEP if event == 'will-sleep' else HOLD_QUIT)
            if event != 'will-sleep':
                self.run['finalSent'] = True
        ok = False
        try:
            ctx = self._ctx(now)
            if event == 'will-sleep':
                record.update(self._sleep_details(ctx))
            ok = self._beat(now, ctx, lifecycle=record, deadline=record['deadline'])
        finally:
            with self.lock:
                record.update(sent=ok, inflight=False)
            record['done'].set()
        return {'ok': True}

    def _sleep_details(self, ctx):
        """The sleep macOS announced (sleep_kind), read at will-sleep and logged: whether the
        reason is already this sleep's then is to be checked on hardware (Review A N9)."""
        root = self._read('root') or {}
        battery = ctx.get('battery') if isinstance(ctx.get('battery'), dict) else None
        if not battery or battery.get('onBattery') is None:  # G5 has no reading: pmset
            battery = self._read('battery') or {}
        reason, lid = root.get('sleepReason'), root.get('lidClosed')
        kind = sleep_kind(reason, lid, battery, root.get('lidSleeps'))
        log.info(
            'Outside alarm: going to sleep (macOS reason %s, lid %s): %s',
            reason or 'none',
            {True: 'closed', False: 'open'}.get(lid, 'unknown'),
            kind,
        )
        return {
            'kind': kind,
            'sleepReason': reason,
            'battery': {'onBattery': battery.get('onBattery'), 'percent': battery.get('percent')},
        }

    def final(self, now=None):
        """The collector is stopping (SIGTERM): the last check-in, unless a quit or power-off
        check-in already went out for this stop (a failed one is tried once more). One still
        on its way is waited for (at most FINAL_JOIN), not abandoned: cut off, a person's Quit
        or Shut Down would leave the website's earlier deadline armed (Review A B1)."""
        now = self.clock() if now is None else now
        with self.lock:
            if not self.saved['enabled'] or not self.saved.get('registered'):
                return
            pending = self.run['lifecycle']
            quitting = bool(pending) and pending.get('event') in ('will-quit', 'will-power-off')
            done = pending.get('done') if quitting and pending.get('inflight') else None
        if done is not None:
            done.wait(FINAL_JOIN)
        with self.lock:
            pending = self.run['lifecycle']
            quitting = bool(pending) and pending.get('event') in ('will-quit', 'will-power-off')
            if quitting and any(pending.get(k) for k in ('sent', 'retried', 'inflight')):
                return
            if self.run['finalSent'] and not quitting:
                return
            self.run['finalSent'] = True
            if quitting:
                pending['retried'] = True
        record = pending if quitting else {'event': 'terminated', 'at': now}
        deadline = time.monotonic() + LIFECYCLE_BUDGET

        def last():
            self._beat(now, self._ctx(now), lifecycle=record, deadline=deadline)

        # Bounded: the app is quitting, and a name lookup on a dead network ignores timeouts.
        worker = threading.Thread(target=last, daemon=True, name='bloom-outside-alarm-final')
        worker.start()
        worker.join(FINAL_JOIN)


# --- collector wiring (optional imports in collector.py) -----------------------------------


def collector_context(collector, now):
    """What offline notices need from the running collector, read defensively and without
    waiting on analysis: the account (phones), Darkbloom's state, G3's verdict, G1's scope, G5's
    power reading, the My Macs name, the quiet hours and the Notifications list's Offline notices
    phone switch (offlinePhone; absent without such a kind, which counts as on)."""
    c = collector
    out = {'account': getattr(c, 'account', '') or ''}
    raw, settings = {}, {}
    o = getattr(c, 'optimizer', None)
    if o is not None:
        try:
            with o.lock:
                raw = copy.deepcopy(o.raw) if isinstance(o.raw, dict) else {}
                settings = dict(o.state) if isinstance(o.state, dict) else {}
        except Exception:
            pass
    power = _optional('guardian_power')
    try:
        out['earningNow'] = bool(
            power.earning_now(raw, now) if power is not None else earning_now(raw, now)
        )
    except Exception:
        out['earningNow'] = False
    verdict = getattr(c, 'guardian_verdict', None) or getattr(o, 'guardian_verdict', None)
    if verdict is not None:
        try:
            signal = verdict.stall_signal(now)  # never computes or waits
            out['verdict'] = signal.get('code') if isinstance(signal, dict) else None
        except Exception:
            pass
    modes = _optional('guardian_modes')
    if modes is not None and callable(getattr(modes, 'scope', None)):
        try:
            scope = modes.scope(settings)
            if isinstance(scope, dict):
                out['scope'] = scope.get('scope')
                schedule = scope.get('schedule') if isinstance(scope.get('schedule'), dict) else {}
                out['scheduleUntil'] = schedule.get('until')
        except Exception:
            pass
    reading = getattr(c, 'power', None)
    if reading is not None:
        try:
            view = reading.view(now)
            source = view.get('source')
            out['battery'] = {
                'onBattery': source in ('battery', 'draining', 'ups') if source else None,
                'percent': view.get('percent'),
            }
        except Exception:
            pass
    try:
        out['name'] = c.machines.name
    except Exception:
        pass
    try:
        notify = c.notify_settings.get()
        out['quietHours'] = notify.get('quietHours')
        offline = (notify.get('kinds') or {}).get('offline')
        if isinstance(offline, dict):
            out['offlinePhone'] = offline.get('phone') is not False
    except Exception:
        pass
    return out


def earning_now(raw, now):
    """The provider is online with a model loaded (guardian_power.earning_now without G5)."""
    from provider_reporting import state_fresh

    if not isinstance(raw, dict) or not state_fresh(raw, now):
        return False
    trust, warm = raw.get('trust'), raw.get('warm_models')
    return (
        isinstance(trust, dict)
        and trust.get('status') == 'online'
        and isinstance(warm, list)
        and any(isinstance(m, str) and m for m in warm)
    )


def attach(collector, network_enabled=True, resources=ROOT):
    """The collector's OutsideAlarm, or None (setup preview, a beta or release build before
    RELEASE_ENABLED, or it can't be set up)."""
    if not network_enabled:
        return None
    try:
        if not available(resources):
            log.info('Outside alarm: not in this release yet')
            return None
        push = getattr(collector, 'web_push', None)
        directory = push.path.parent if push is not None and push.path is not None else None
        usage = getattr(collector, 'usage', None)
        return OutsideAlarm(
            directory,
            base=endpoint_override(directory, resources) or ENDPOINT,
            push=push,
            alerts=getattr(collector, 'alerts', None),
            context=lambda now: collector_context(collector, now),
            version=getattr(usage, 'version', '0.0.0'),
            stop=collector.stop,
        )
    except Exception:
        log.exception('Outside alarm unavailable')
        return None


# --- HTTP routes (collector.Handler calls these first; they answer only their paths) ---------

LIFECYCLE_PATH = '/api/lifecycle/native'
ALARM_PATH = '/api/guardian/alarm'


def handle_get(handler, path):
    if path != ALARM_PATH:
        return False
    alarm = getattr(handler.collector, 'outside_alarm', None)
    if alarm is None:
        handler.send_error(404)
        return True
    try:
        handler.respond_json(alarm.status(remote=handler.remote_view))
    except Exception:
        log.exception('Request failed: %s', path)
        handler.respond_json({'error': UNAVAILABLE}, 503)
    return True


def handle_post(handler):
    path = urlsplit(handler.path).path
    if path == LIFECYCLE_PATH:
        _lifecycle_route(handler)
        return True
    if path == ALARM_PATH:
        _alarm_route(handler)
        return True
    return False


def _native(handler, action):
    """The Swift shell's token, as for /api/notifications/native (Mac listener only)."""
    token = handler.collector.reputation.native_token
    supplied = handler.headers.get_all('X-Bloom-Native', [])
    return (
        not handler.remote_view
        and handler.permitted()
        and bool(token)
        and len(supplied) == 1
        and hmac.compare_digest(supplied[0].encode(), token.encode())
        and handler.headers.get_all('X-Bloom-Action', []) == [action]
    )


def _lifecycle_route(handler):
    if not _native(handler, 'lifecycle'):
        handler.send_error(403)
        return
    try:
        data = handler.small_json(256)
        event, reason = data.get('event'), data.get('reason')
        if (
            event not in EVENTS
            or set(data) - {'event', 'reason'}
            or (reason is not None and (event != 'will-quit' or reason not in QUIT_REASONS))
        ):
            raise ValueError('Invalid lifecycle event.')
    except (ValueError, TypeError):
        handler.respond_json({'error': 'Invalid lifecycle event.'}, 400)
        return
    alarm = getattr(handler.collector, 'outside_alarm', None)
    try:
        if alarm is not None:
            alarm.lifecycle(event, reason)
    except Exception:
        log.exception('Lifecycle check-in failed')
    handler.respond_json({'ok': True})


def _alarm_route(handler):
    if not handler.session_ok():
        handler.session_refused()
        return
    origins = handler.headers.get_all('Origin', [])
    if (
        handler.setup_preview
        or not handler.permitted()
        or handler.headers.get_all('X-Bloom-Action', []) != ['guardian-alarm']
        or len(origins) > 1
        or (handler.remote_view and origins != ['https://' + handler.headers.get('Host', '')])
    ):
        handler.send_error(403)
        return
    alarm = getattr(handler.collector, 'outside_alarm', None)
    if alarm is None:
        handler.send_error(404)
        return
    try:
        data = handler.small_json(1024)
        action = data.get('action')
        remote = handler.remote_view
        if action == 'enable' and set(data) <= {'action', 'consent', 'settings'}:
            if remote:
                handler.respond_json(
                    {'error': 'Turn on offline notices from BloomGauge on the Mac.'}, 403
                )
                return
            result = alarm.enable(data.get('consent'), data.get('settings'))
        elif action == 'disable' and set(data) == {'action'}:
            result = alarm.disable()
        elif action == 'settings' and set(data) == {'action', 'settings'}:
            if remote:
                handler.respond_json({'error': 'Change these settings on the Mac.'}, 403)
                return
            result = alarm.update_settings(data['settings'])
        elif action == 'snooze' and set(data) == {'action', 'choice'}:
            result = alarm.snooze(data['choice'])
        elif action == 'test' and set(data) == {'action'}:
            result = alarm.test()
        elif action == 'retry-delete' and set(data) == {'action'}:
            result = alarm.retry_delete()
        else:
            raise ValueError('Unknown request.')
        handler.respond_json({**result, 'remote': remote})
    except (ValueError, TypeError) as error:
        handler.respond_json({'error': str(error) or 'Invalid request.'}, 400)
    except Exception:
        log.exception('Request failed: %s', ALARM_PATH)
        handler.respond_json({'error': UNAVAILABLE}, 503)
