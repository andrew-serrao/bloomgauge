"""Runs the stall-recovery ladder (stall_recovery.py) inside automatic switching.

Steps are recorded as opt_events ('stall-probe', 'stall-restart', 'stall-escape',
'stall-hold'), so the ladder survives an app restart and never repeats a step
within one episode. Demand mode acts; outside it only the Guardian's scope does
(guardian_modes.py, "Keep this Mac earning": the owner's own model, no escape).
Queued picks, trials in progress and pending switches are left alone.

The nudge is a tiny request routed back to this Mac through Darkbloom's
coordinator ("X-Darkbloom-Route: self"), which providers report can restart
routing. It needs an API key from the owner's Darkbloom account in the login Keychain (service
bloom-darkbloom-api-key, account bloom), which the owner saves in the app: Control → Now
→ Nudge key (nudge_key.py; no Terminal). Without a key, the nudge is a one-token request to the
local engine instead. "Test my Mac" there sends one request through this same path on request
(USER_TEST_KIND): never to the local engine, recorded as a 'nudge-test' event.

The same request also goes out once right after BloomGauge's own start (a switch, a restore, a
restart) comes up warm and trusted (B15, switch_probe_due): Darkbloom routes deadline traffic
only to Macs it measured in the last 2 minutes (PR #1230), and a new session starts unmeasured
(on Sep 29 the first job came ~6 min after a switch). It is recorded as a 'switch-probe' event,
once per provider session, never repeated and never a keep-alive.

B23 (StallControl.base_check, stall_recovery.base_lost) rides on the ladder: when Darkbloom's own
verdict (guardian_verdict, private) says this Mac is not eligible and it went 3 epochs in a row
without the base reward while its model was loaded, with evidence Darkbloom's side lost it, one
restart through the same stall restart path (its gates and the restart budget), shared with the
ladder's; then a notice (a 'stall-hold') if the base reward isn't back ~25 min later.

B30 (stall_recovery.update_hold): when Darkbloom updated itself in the last 6 h and many Macs lost
work at the same time (network_health.fleet_drop on the public capacity feed), that restart can't
help: one notice naming the update instead, and B23's restart only once other Macs recover.

Starved home (StallControl.starved, stall_recovery.STARVED_SECONDS): with the Manager on, a model
Darkbloom paid only the base reward for 2 h of awake time gets one 'manager-notice' per spell,
unless a stall notice went out in it. A notice only: it is no ladder step.

Serving verification (hotfix, Oct 8; StallControl.verify_check, stall_recovery.verify_due): this
Mac's /v1/stats row says Darkbloom hasn't verified its session (App Attest pending, or
runtime_verified false) for 15 min with no paid job and no request in flight: one restart of the
same model. It reads only that row, daemon-state, this Mac's paid minutes and the serving-now hold,
never the ladder's own readiness (Optimizer.tracking stays "not counting" for a whole session
Darkbloom restarted itself, BK Main Oct 8), so Keep this Mac earning's Guardian runs it ahead of
the ladder in every mode (guardian_modes.Guardian.verify): `darkbloom restart` (no --model, the
same launch settings; the Autopilot stall restart's own path), through the restart budget and its
gates. At most two per episode (one for plain pending), then one ordinary notice, none for a day.

OpenRouter (beta 54, serving_health.py): while OpenRouter has this Mac's model marked degraded (it
then sends Darkbloom fewer requests for it), the ladder waits as for a Darkbloom outage: no restart
and no escape where it would become a hold (the Manager, the Guardian's scope; the old demand mode
still escapes), its test request still goes, the class drought's exit (the Manager's) still goes,
and one calm notice per episode (serving_notice, a 'serving-degraded' activity event).
"""

import copy
import logging
import math
import pathlib
import sqlite3
import uuid
import json
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
import autopilot as autopilot_module
import bloom_events
from model_combinations import members, selection_key
from model_readiness import session_key
from provider_reporting import state_fresh
from prewarm import prewarm, WarmupError
from stall_recovery import (
    steps_text,
    assess,
    aside_key,
    aside_text,
    shadow_key,
    EPISODE_LIMIT_SECONDS,
    BASELINE_SECONDS,
    PEER_NOTE,
)
from stall_recovery import base_lost, ready_since, BASE_NIGHT_SECONDS, BASE_HELD_SECONDS
from stall_recovery import BASE_RESTART_NOTE, UPDATE_HOLD_WORDS, UPDATE_RECENT_SECONDS
from stall_recovery import PEER_USUAL_DAYS, PEER_USUAL_READY_SECONDS
from stall_recovery import (
    STARVED_HOURS,
    STARVED_WORDS,
    STARVED_WORDS_BEFORE_B56,
    class_work,
    starved_spell,
    starved_text,
)
from stall_recovery import drought_text, same_models, stuck_grounds, stuck_probe_due
from stall_recovery import (
    verify_due,
    VERIFY_DAY,
    VERIFY_NOTICE_TOPIC,
    VERIFY_NOTICE_WORDS,
    VERIFY_REJECTED_WORDS,
    VERIFY_RESTART_NOTE,
    verify_notice_text,
)
from network_health import stall_wait, fleet_now, restart_spans
import serving_health
import manager
import serving_now
from excursions import finite

log = logging.getLogger('bloom.stall_control')

KEYCHAIN_ACCOUNT = 'bloom'
KEYCHAIN_SERVICE = 'bloom-darkbloom-api-key'
API_URL = 'https://api.darkbloom.dev/v1/chat/completions'
STEPS = ('probe', 'restart', 'unstarted', 'escape', 'hold')
FRESH_SECONDS = 60
# Beta 59 (BK Guardian's catch 6, Oct 8): no ladder step within 2 min of a mode change (Manual ·
# Manager · Autopilot, a Manual set, the pin → Manual move): what the change started settles first.
MODE_CHANGE_QUIET_SECONDS = 120
# b53 class drought (stall_recovery.class_drought): the move it asks for where BloomGauge may not
# pick the model (the Manager on its home, the Guardian's own model, Manager off) is this notice.
DROUGHT_MOVE_WORDS = ' To try another model, open Why not earning? in BloomGauge.'
DROUGHT_CHECK_SECONDS = 60  # Manager off: the drought is looked for at most once a minute
# Error words in a self-route reply, as providers and staff describe them.
# model_not_loaded: the coordinator's record of this Mac is wrong.
REPLY_CODES = (
    'model_not_loaded',
    'machine_busy',
    'no_available_provider',
    'no available provider',
    'unauthorized',
    'invalid_api_key',
    'insufficient',
)

# A stall restart the switch checks keep refusing (it never reaches confirm_restart) is tried
# at most once a minute, and after this long counts as a restart that could not start (step
# 'unstarted'), so the ladder moves on instead of retrying every tick. A brief refusal (a
# stale reading, a launchctl hiccup) doesn't cancel it.
RESTART_RETRY_SECONDS = 60
RESTART_REFUSED_SECONDS = 5 * 60
# B30: a feed that can't tell counts toward stall_recovery.UPDATE_UNKNOWN_SECONDS only between
# readings this close together (the ladder ticks every 15 s): a sleep, or BloomGauge closed, in
# between isn't counted (review R1: an unknown feed just before a sleep restarted at the wake).
FLEET_UNKNOWN_STEP_SECONDS = 120
# B23: G3's verdict says 'unknown' (switching) while BloomGauge's own restart is in flight, so the
# switch preflight's confirmation reads the verdict that called for the restart, this long.
BASE_CONFIRM_SECONDS = 150 + 60
# A notice goes out while it is this fresh (a busy push queue, no phone yet). A recovery that
# worked, held by quiet hours, goes out when they end if it is at most NOTICE_HELD_SECONDS old
# (quiet hours run up to ~9 h), saying when it happened.
NOTICE_FRESH_SECONDS = 900
NOTICE_HELD_SECONDS = 12 * 3600
# "Restart Darkbloom" from Why not earning? (ask_restart): the request waits this long for the
# ladder's next tick to take it through its own restart path (the restart budget and its gates).
ASK_SECONDS = 180
USER_RESTART_REASON = 'You asked BloomGauge to restart Darkbloom (Why not earning?).'
# 58: an 'own'-trigger test request waits while Darkbloom's per-process served counter moved this
# recently (the Oct 8 05:35 probe went out 31 s after work resumed: an earnings fetch had timed
# out, so the paid record still showed the 5.5-min silence).
SERVED_LATELY_SECONDS = 60
SERVED_LATELY_REASON = (
    'Darkbloom served a request in the last minute; waiting for it to show up as paid work.'
)
# This Mac's paid share of ready hours per model (usual_shares, the peer trigger's network level)
# is read again at most this often.
USUAL_CACHE_SECONDS = 600
# Cache key: {'after': the newest opt_events id when this code first ran on this Mac}. Only
# newer rows are pushed (StallControl.notice_start).
NOTICE_START_KEY = 'stall-notices-start'
# Serving now (Oct 2 hotfix): a long request is credited only when it finishes, so it looks
# like silence; on an M6 the ladder's test request failed against the busy engine and its
# restart then killed the paid request. While Darkbloom works on a request
# (serving_now.busy: in flight, with progress within serving_now.NO_PROGRESS_SECONDS) the ladder
# takes no step: no test request, restart, escape or hold notice, and no stall card. A restart
# you ask for is never held (person_restart). A test request that fails while Darkbloom is busy
# is 'busy', never a sign that routing broke, and its probe is no step. False: the ladder as
# before (Optimizer.guardian_check still holds its restart).
# Beta 57 (Oct 7, BK Main): one exception, the test request alone (stuck_probe). While the
# request shows no progress (serving_now.stuck: no GPU or counter progress for 10 min), this Mac
# has had no paid job for 10 min and Macs like this one are busy (stall_recovery.stuck_grounds),
# the probe goes, at most one per 15 min (NUDGE_REPEAT_SECONDS) as the repeat rule spaces them.
# It doesn't touch the request in flight. The restart, escape and hold still wait for it exactly
# as before (serving_now's NO_PROGRESS_SECONDS and MAX_REQUEST_SECONDS).
SERVING_NOW_HOLDS_LADDER = True
# The ladder's reading of that exception for G11 (guardian_shadow serving.probe), this fresh.
STUCK_READING_SECONDS = 30
# The restart you ask for is never held (BK Guardian and BK Main, Oct 2): once the ladder has
# confirmed it, the switch or restore that sends it is still yours for this long.
USER_RESTART_SECONDS = 10 * 60
# Beta 54 (adversary review): the restart you ask for waits until Darkbloom's current session on
# that model is this old: a restart (anyone's) that just finished gets a few minutes to get work.
USER_RESTART_FLOOR_SECONDS = 5 * 60


def restart_available_at(raw, now):
    """When the restart you ask for may go (USER_RESTART_FLOOR_SECONDS after the current
    provider session started), or None when it may go now or the start isn't known. 58: only
    from fresh daemon-state; a stale reading's start may be a session that has already ended
    (Darkbloom stopped or crashed), which shouldn't hold the restart."""
    if not state_fresh(raw, now):
        return None
    started = raw.get('started_at') if isinstance(raw, dict) else None
    if not isinstance(started, (int, float)) or isinstance(started, bool):
        return None
    if not math.isfinite(started) or started > now + 60:
        return None
    at = started + USER_RESTART_FLOOR_SECONDS
    return at if now < at else None


def restart_floor_words(raw):
    return (
        'Darkbloom restarted at %s. Give it a few minutes to get work before restarting again.'
        % manager.clock(raw['started_at'])
    )
# Serving verification (hotfix, Oct 8): the give-up notice's title (send_pending), and how long
# a verify restart's episode is read back (two of verify_due's days: an episode's first restart
# may be a day before its last).
VERIFY_NOTICE_TITLE = 'BloomGauge · serving verification'
VERIFY_LOOKBACK_SECONDS = 2 * VERIFY_DAY


def darkbloom_verify_check(raw, now):
    """HOOK (hotfix, Oct 8): before the first serving-verification restart, ask Darkbloom to
    check this Mac's verification itself. Darkbloom has no such command today (its "Check
    serving verification" button is only a link; a provider re-checks App Attest when it
    reconnects), so this returns None and the restart goes. When Darkbloom ships one, call it
    here and return a status line while that check runs: verify_check then waits instead of
    restarting (the next tick asks again)."""
    return None


# A test request whose reply says 'busy' (sent as the long request began) is not a ladder step:
# the probe it belongs to, recorded up to this long before it, doesn't count.
BUSY_PROBE_SECONDS = 3 * 60

# B15: one self-routed test request per provider session BloomGauge started, once it is warm and
# trusted. The session must have started from BloomGauge's own `darkbloom start` (a drain of up to
# 610 s, then the load) and come up within SWITCH_PROBE_SECONDS of it: a later session is someone
# else's (Darkbloom's watchdog, a Terminal start) or long since measured by its own work. Also once
# per BloomGauge `darkbloom switch` (1.64): the models it hosts are new to Darkbloom's measuring.
SWITCH_PROBE_KIND = 'switch-probe'
# "Test my Mac" (nudge_key.py): one self-routed test request the owner asked for. Its own event
# kind, so the ladder, B23's evidence and the stall card never count it as one of theirs.
USER_TEST_KIND = 'nudge-test'
SWITCH_PROBE_START_SECONDS = 20 * 60
SWITCH_PROBE_SECONDS = 30 * 60


def switch_probe_due(state, raw, now, app_started=None):
    """The provider session (model_readiness.session_key) that is owed its one test request
    after BloomGauge's own start, or None. Pure: `state` is the optimizer's saved state (its
    'providerCommand', BloomGauge's last `darkbloom start`/`stop`, and 'switchProbe', the last
    session probed); the caller checks that the session is warm and trusted.

    Beta 54 (A5, LADDER-B54.md): `app_started`, when BloomGauge itself started (Optimizer's
    launchedAt). A session that came up with it (the Mac's login starts Darkbloom and BloomGauge
    together: started at most SWITCH_PROBE_START_SECONDS before BloomGauge, or since) is owed the
    same one request within SWITCH_PROBE_SECONDS, as if BloomGauge had started it (a user waited
    70 minutes after a startup for the first job). Still once per session; a session that started
    long before BloomGauge (its relaunch) or later in its run (Darkbloom's watchdog) is not."""
    state = state if isinstance(state, dict) else {}
    raw = raw if isinstance(raw, dict) else {}
    command = state.get('providerCommand')
    command = command if isinstance(command, dict) else {}
    at, started = command.get('at'), raw.get('started_at')
    finite = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    if not finite(started):
        return None
    ours = bool(
        command.get('action') == 'start'
        and finite(at)
        # The command made this session: it started after the command, soon enough to be its own.
        and -1 <= started - at <= SWITCH_PROBE_START_SECONDS
        and 0 <= now - at <= SWITCH_PROBE_SECONDS
    )
    # 1.64: the same, after BloomGauge's own `darkbloom switch`. The process and session are the
    # ones that were running (it started before the command), now hosting the models the command
    # asked for; session_key counts the models, so the probe is owed once per switch.
    switched = bool(
        not ours
        and command.get('action') == 'switch'
        and finite(at)
        and started <= at
        and 0 <= now - at <= SWITCH_PROBE_SECONDS
        and selection_key(raw.get('advertised_models')) == command.get('model')
    )
    startup = bool(
        not ours
        and not switched
        and finite(app_started)
        and started >= app_started - SWITCH_PROBE_START_SECONDS
        and started <= app_started + SWITCH_PROBE_SECONDS
        and 0 <= now - max(started, app_started) <= SWITCH_PROBE_SECONDS
    )
    if not (ours or switched or startup):
        return None
    if not members(selection_key(raw.get('advertised_models'))):
        return None
    key = session_key(raw)
    return None if (state.get('switchProbe') or {}).get('session') == key else key


def api_key(runner=subprocess.run):
    try:
        result = runner(
            [
                '/usr/bin/security',
                'find-generic-password',
                '-a',
                KEYCHAIN_ACCOUNT,
                '-s',
                KEYCHAIN_SERVICE,
                '-w',
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    key = result.stdout.strip() if result.returncode == 0 else ''
    return key if key and len(key) <= 4096 and not any(c in key for c in '\r\n ') else None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect becomes an HTTP error (reported as http-3xx), never a resend."""

    def redirect_request(self, *args, **kwargs):
        return None


def self_route(model, key, timeout=90, opener=None):
    """One five-token request routed to this Mac. Returns codes only, never content or the key."""
    body = json.dumps(
        {
            'model': model,
            # A unique start keeps the prompt cold, so Darkbloom records a fresh speed sample
            # (a prefix-cache hit is not measured: EngineV2Bridge+Accounting isColdPrefillSample).
            'messages': [{'role': 'user', 'content': uuid.uuid4().hex[:12] + ' hi'}],
            'max_tokens': 5,
            'stream': False,
        }
    ).encode()
    request = urllib.request.Request(
        API_URL,
        data=body,
        method='POST',
        headers={
            'Content-Type': 'application/json',
            'Authorization': 'Bearer ' + key,
            'X-Darkbloom-Route': 'self',
            'User-Agent': 'BloomDashboard/1.1',
        },
    )
    try:
        # The key must never follow a redirect or pass through a system proxy.
        opener = opener or urllib.request.build_opener(
            urllib.request.ProxyHandler({}), NoRedirect()
        )
        with opener.open(request, timeout=timeout) as response:
            value = json.loads(response.read(65537))
        served = isinstance(value, dict) and bool(value.get('choices'))
        return {
            'kind': 'self-route',
            'ok': served,
            'httpStatus': 200,
            'code': 'served' if served else 'unexpected-response',
        }
    except urllib.error.HTTPError as error:
        try:
            text = error.read(4097).decode(errors='replace').lower()
        except Exception:
            text = ''
        code = next((c.replace(' ', '_') for c in REPLY_CODES if c in text), 'http-%d' % error.code)
        return {'kind': 'self-route', 'ok': False, 'httpStatus': error.code, 'code': code}
    except (socket.timeout, TimeoutError):
        return {'kind': 'self-route', 'ok': False, 'httpStatus': None, 'code': 'timeout'}
    except urllib.error.URLError as error:
        timed_out = isinstance(error.reason, (socket.timeout, TimeoutError))
        return {
            'kind': 'self-route',
            'ok': False,
            'httpStatus': None,
            'code': 'timeout' if timed_out else 'unreachable',
        }
    except (OSError, ValueError):
        return {'kind': 'self-route', 'ok': False, 'httpStatus': None, 'code': 'unreachable'}


NOTES = {
    'model_not_loaded': "Darkbloom's record of this Mac is out of date.",
    'machine_busy': 'Darkbloom reported this Mac as busy.',
    'no_available_provider': 'Darkbloom found no available provider for it.',
    'unauthorized': 'The stored API key was rejected.',
    'invalid_api_key': 'The stored API key was rejected.',
    'insufficient': 'The account has too little balance for the request.',
    'unreachable': 'Darkbloom could not be reached.',
    'timeout': 'No reply within 90 seconds; Darkbloom did not route it to this Mac in time.',
    'no-key': 'No API key is saved.',
    'busy': 'Darkbloom was working on a request, so this says nothing about routing.',
}
BUSY_DETAIL = 'failed (busy)'  # describe()'s words for it


def describe(outcome):
    """Activity-log sentence for a nudge result."""
    via = (
        'through Darkbloom'
        if outcome.get('kind') == 'self-route'
        else 'to the local engine (no API key stored)'
    )
    if outcome.get('ok'):
        return 'Test request ' + via + ' was served.'
    return (
        'Test request '
        + via
        + ' failed ('
        + str(outcome.get('code'))
        + '). '
        + NOTES.get(outcome.get('code'), '')
    ).strip()


class StallControl:
    def __init__(self, optimizer, keychain=api_key, route=self_route, local=prewarm):
        self.o = optimizer
        self.keychain, self.route, self.local = keychain, route, local
        self.clock = time.time  # busy_now's, and the test request's reply time
        self.lock = threading.RLock()
        self.status, self.status_at = {}, 0
        # mode_quiet: the mode this ladder last saw and when it changed (None: since it started).
        self.mode_seen, self.mode_at = None, None
        # served_lately: (session, requests_served, when it last moved, when read)
        self.served_seen = None
        self.nudging = False
        self.nudged_at = None  # when the last test request ended (own_request)
        self.user_test = None  # "Test my Mac": {'at', 'model', 'outcome'} (USER_TEST_KIND)
        self.notified = set()
        self.restart_tries = {}  # {'episode', 'first', 'last'}: stall restart dispatches
        self.shadowed = set()  # (episode, key): the 'stall-shadow' rows recorded (shadow_once)
        self.base_signal = None  # the verdict that called for B23's restart (BASE_CONFIRM_SECONDS)
        self.fleet_cache = (None, None)  # ((model, 30-s slot, update at), fleet_drop())
        self.fleet_unknown = {}  # model -> [seconds its feed couldn't tell, awake; last read]
        self.broken_logged = False  # guardian_release_guard present but unloadable: logged once
        self.usual_cache = (None, None)  # ((account, device, slot), usual_shares())
        self.starved_told = None  # the spell (its start) the starved-home notice is settled for
        self.serving_told = None  # the OpenRouter episode (model, since) its notice is settled for
        self.asked = None  # a restart you asked for: {'at', 'model', 'id'} (ask_restart)
        self.user_confirmed = None  # {'at', 'model'}: that restart, confirmed (person_restart)
        self.asked_answers = {}  # request id -> the answer it got (a retried request asks once)
        self.stuck_seen = None  # {'at', 'grounds'}: the test request through a stuck request
        self.verify_told = None  # the verify episode (its last restart) its notice is settled for
        # notice_start(): read before this run writes any activity, and saved on first use.
        self.started_after = self.notices_after = None
        try:
            self.started_after = self.newest_event()
            self.notice_start()
        except Exception:
            pass  # send_pending tries again


    def observations(self, account, device, now):
        start = now - EPISODE_LIMIT_SECONDS - BASELINE_SECONDS - 600
        db, lock = self.o.store.h.db, self.o.store.h.lock
        with lock:
            minutes = [
                dict(r)
                for r in db.execute(
                    """SELECT at,model,seconds,jobs FROM opt_ready_minutes
                WHERE account=? AND device=? AND at>=? ORDER BY at""",
                    (account, device, start),
                )
            ]
            models = sorted({m['model'] for m in minutes})
            network = {}
            if models:
                for r in db.execute(
                    'SELECT at,model,active,queued,warm FROM opt_network WHERE at>=? AND model IN ('
                    + ','.join('?' for _ in models)
                    + ')',
                    (start, *models),
                ):
                    network.setdefault(r['model'], []).append(dict(r))
            events = [
                dict(r)
                for r in db.execute(
                    """SELECT at,kind,model,detail FROM opt_events
                WHERE account=? AND device=? AND at>=? AND (kind LIKE 'stall-%' OR kind='switching') ORDER BY at""",
                    (account, device, now - 86400),
                )
            ]
        attempts = [
            {
                'at': e['at'],
                'step': e['kind'][6:],
                'model': e['model'],
                # B23's own restart (stall_recovery.base_lost tells it from the ladder's)
                **(
                    {'base': True}
                    if e['kind'] == 'stall-restart'
                    and str(e['detail'] or '').startswith(BASE_RESTART_NOTE)
                    else {}
                ),
                # A serving-verification restart (verify_check): its own limits, not the ladder's
                **(
                    {'verify': True}
                    if e['kind'] == 'stall-restart'
                    and str(e['detail'] or '').startswith(VERIFY_RESTART_NOTE)
                    else {}
                ),
                # The restart you asked for (ask_restart): no ladder spacing or day's cap (beta 54)
                **(
                    {'user': True}
                    if e['kind'] == 'stall-restart' and USER_RESTART_REASON in str(e['detail'] or '')
                    else {}
                ),
                # B30's notice instead of that restart (stall_recovery.update_hold)
                **(
                    {'update': True}
                    if e['kind'] == 'stall-hold' and UPDATE_HOLD_WORDS in str(e['detail'] or '')
                    else {}
                ),
            }
            for e in events
            if e['kind'].startswith('stall-') and e['kind'][6:] in STEPS
        ]
        switches = [e['at'] for e in events if e['kind'] == 'switching']
        # A probe whose test request came back 'busy' is no step: Darkbloom was working.
        busy = [
            e['at']
            for e in events
            if e['kind'] == 'stall-nudge' and BUSY_DETAIL in str(e['detail'] or '')
        ]
        # Beta 57: never the test request through a stuck request (serving_now.STUCK_WAITS):
        # Darkbloom is 'busy' by construction then, and dropping it re-arms the probe each tick.
        stuck = [
            e['at']
            for e in events
            if e['kind'] == 'stall-probe' and serving_now.STUCK_WAITS in str(e['detail'] or '')
        ]
        attempts = [
            a
            for a in attempts
            if a['step'] != 'probe'
            or a['at'] in stuck
            or not any(0 <= at - a['at'] <= BUSY_PROBE_SECONDS for at in busy)
        ]
        return minutes, network, attempts, switches

    def usual_shares(self, account, device, now):
        """{model: the share of this Mac's ready hours over PEER_USUAL_DAYS with a job on it}: an
        hour counts with PEER_USUAL_READY_SECONDS of readiness on the model (opt_ready_minutes).
        The peer trigger's network level needs it (stall_recovery.PEER_USUAL_SHARE). None when
        it can't be read; cached USUAL_CACHE_SECONDS."""
        key = (account, device, int(now // USUAL_CACHE_SECONDS))
        with self.lock:
            if self.usual_cache[0] == key:
                return self.usual_cache[1]
        try:
            with self.o.store.h.lock:
                rows = self.o.store.h.db.execute(
                    """SELECT model,SUM(seconds),SUM(jobs) FROM opt_ready_minutes
                    WHERE account=? AND device=? AND at>=? AND at<=? GROUP BY model,at/3600""",
                    (account, device, now - PEER_USUAL_DAYS * 86400, now),
                ).fetchall()
        except Exception:
            return None
        hours = {}
        for model, ready, jobs in rows:
            if model and (ready or 0) >= PEER_USUAL_READY_SECONDS:
                seen = hours.setdefault(model, [0, 0])
                seen[0] += 1
                seen[1] += (jobs or 0) >= 0.999
        shares = {m: paid / n for m, (n, paid) in hours.items()}
        with self.lock:
            self.usual_cache = (key, shares)
        return shares

    def starved(self, account, device, settings, raw, now):
        """The starved-home notice (stall_recovery.STARVED_SECONDS): with the Manager on, a model
        Darkbloom has paid only the base reward for 2 h of awake time gets one 'manager-notice'
        per spell (the problems alerts, send_pending), unless a stall notice ('stall-hold') or the
        update check's problem alert (update_alerted) went out in the spell already. Never a
        step: nothing restarts or switches for it.

        (The starved-home trip lane, which took the notice's turn while it ran, went with the
        home model.)"""
        if not manager.active(settings) or self.autopilot(raw):
            return
        model = selection_key(raw.get('advertised_models'))
        signal = self.verdict(now)
        since = key = spell = starved_spell(signal, model)
        with self.lock:
            if since is None or self.starved_told == key:
                return
        if not manager.loaded(raw, now)[0]:
            return
        h = self.o.store.h
        with h.lock:
            told = h.db.execute(
                """SELECT 1 FROM opt_events WHERE account=? AND device=? AND at>=? AND at<=?
                AND (kind='stall-hold' OR (kind='manager-notice'
                AND (instr(detail,?)>0 OR instr(detail,?)>0))) LIMIT 1""",
                (account, device, spell, now + 60, STARVED_WORDS, STARVED_WORDS_BEFORE_B56),
            ).fetchone()
        # The update check's problem alert in this spell already covers it (as for a hold).
        if not told and not self.update_alerted(spell, now):
            work = None
            evidence = getattr(self.o, 'network_evidence', None)
            if evidence is not None:
                try:
                    work = class_work(
                        evidence.table(hours=STARVED_HOURS, now=now),
                        evidence.self_percentile(hours=STARVED_HOURS, now=now),
                        model,
                    )
                except Exception:
                    log.debug('Macs like this one unavailable for the starved notice', exc_info=True)
            self.o.store.event(
                account, device, now, 'manager-notice', model, starved_text(model, work)
            )
        with self.lock:
            self.starved_told = key

    def peer_windows(self, now):
        """This Mac's recent public-counter windows with its peers' rates (network_evidence),
        or None: no evidence yet, or a network-wide outage (network_health), when Macs like
        this one are no guide and the peer trigger must stay quiet."""
        health = getattr(self.o, 'network_health', None)
        if health is not None:
            try:
                if health.outage(now):
                    return None
            except Exception:
                pass  # no outage information
        evidence = getattr(self.o, 'network_evidence', None)
        if evidence is None:
            return None
        try:
            windows = evidence.own_windows(now)
        except Exception:
            return None
        return windows if isinstance(windows, list) else None

    def evaluate(self, account, device, raw, now, confirming=False):
        minutes, network, attempts, switches = self.observations(account, device, now)
        peers, verdict = self.peer_windows(now), self.verdict(now)
        signal = verdict
        with self.lock:
            called = self.base_signal
        if (
            confirming
            and isinstance(verdict, dict)
            and verdict.get('code') == 'unknown'
            and 'switching' in (verdict.get('reasons') or ())
            and isinstance(called, dict)
            and 0 <= now - called['at'] <= BASE_CONFIRM_SECONDS
        ):
            signal = called  # our own restart's command is what the verdict sees
        result = assess(
            minutes,
            network,
            attempts,
            switches,
            raw.get('started_at'),
            now,
            peers=peers,
            verdict=verdict,
            usual=self.usual_shares(account, device, now) if peers else None,
            own_tests=self.own_tests(account, device, now) if peers else (),
        )
        return self.base_check(
            result, account, device, raw, now, minutes, attempts, peers, signal, switches
        )

    def verify_result(self, account, device, raw, now):
        """verify_check as a ladder result: {'step': 'restart', 'trigger': 'verify', 'model',
        'reason', 'episodeStart', 'verify'} for its restart, {'step': None, 'verify'} for its
        give-up notice, else None. Never raises (an extra: nothing else waits on it)."""
        try:
            verify = self.verify_check(account, device, raw, now)
        except Exception:
            log.exception('Serving verification check failed')
            return None
        if not verify:
            return None
        if verify['step'] != 'restart':
            return {'step': None, 'status': 'ok', 'reason': None, 'verify': verify}
        return {
            'step': 'restart',
            'status': 'stalled',
            'trigger': 'verify',
            'model': verify['model'],
            'reason': verify['reason'],
            'episodeStart': verify['since'],
            'verify': verify,
        }

    def confirm_verify(self, account, device, raw, target, now, models=None):
        """confirm_restart for the serving-verification restart (Guardian.run_pilot_restart,
        under its command lock): verify_check must still call for a restart of `target`'s
        models; then its 'stall-restart' step is recorded (its VERIFY_RESTART_NOTE words make
        it one of the episode's restarts). The decision, or None."""
        result = self.verify_result(account, device, raw, now)
        if not result or result['step'] != 'restart':
            return None
        allowed = set(models) if models else set(members(target))  # a Manual set: its models
        if not set(members(result['model'])) <= allowed:
            return None
        self.record(account, device, now, 'restart', result)
        return {'at': now, 'kind': 'recovery', 'currentModel': target, 'target': target,
                'reason': result['reason'], 'stall': {'trigger': 'verify',
                'model': result['model'], 'episodeStart': result['episodeStart']}}  # fmt: skip

    def verify_reading(self, now):
        """This Mac's /v1/stats row as the update check keeps it (guardian_release_guard,
        private builds: ReleaseGuard.verify_reading, which the collector attaches as
        optimizer.release_guard), or None without it or when it is stale."""
        guard = getattr(self.o, 'release_guard', None)
        reader = getattr(guard, 'verify_reading', None)
        if not callable(reader):
            return None
        seen = reader(now)
        return seen if isinstance(seen, dict) else None

    def verify_allowed(self, raw):
        """Not when you stopped Darkbloom (the Guardian's scope 'stopped': your Stop, its Pause,
        its availability schedule) or turned Keep this Mac earning off: then BloomGauge restarts
        nothing for this (in every mode, the Manager's too). Allowed without the Guardian's
        module (the public build has no reading to act on anyway)."""
        try:
            from guardian_modes import enabled
        except ImportError:
            return True
        with self.o.lock:
            state = copy.deepcopy(self.o.state) if isinstance(getattr(self.o, 'state', None), dict) else {}
        if not enabled(state):
            return False
        guardian = getattr(self.o, 'guardian', None)
        current = getattr(guardian, 'current', None)
        return not (isinstance(current, dict) and current.get('scope') == 'stopped')

    def verify_restarts(self, account, device, now):
        """Times of this Mac's serving-verification restarts (VERIFY_LOOKBACK_SECONDS)."""
        h = self.o.store.h
        with h.lock:
            return [
                r[0]
                for r in h.db.execute(
                    """SELECT at FROM opt_events WHERE account=? AND device=? AND kind='stall-restart'
                    AND at>=? AND instr(detail,?)=1 ORDER BY at""",
                    (account, device, now - VERIFY_LOOKBACK_SECONDS, VERIFY_RESTART_NOTE),
                )
            ]

    def served_lately(self, raw, now):
        """Whether daemon-state's per-process requests_served rose in this provider session
        within SERVED_LATELY_SECONDS (the readings this method saw; a new session or an
        unreadable counter starts over and says no)."""
        stats = raw.get('stats') if isinstance(raw, dict) else None
        served = stats.get('requests_served') if isinstance(stats, dict) else None
        if type(served) not in (int, float) or not finite(served) or not finite(now):
            return False
        key = session_key(raw)
        with self.lock:
            seen = self.served_seen
            if (
                seen is None
                or seen[0] != key
                or served < seen[1]
                or not 0 <= now - seen[3] <= SERVED_LATELY_SECONDS
            ):
                # First reading, a new session, or none for a while: a rise since then could be
                # old, so this reading is only the base for the next.
                self.served_seen = (key, served, None, now)
                return False
            moved = now if served > seen[1] else seen[2]
            self.served_seen = (key, served, moved, now)
        return moved is not None and 0 <= now - moved <= SERVED_LATELY_SECONDS

    def last_paid(self, account, device, now, raw=None):
        """This Mac's last paid job in the last day, or None: the newer of its own ready minutes
        with a job (opt_ready_minutes) and the account's paid credits (opt_credits). The minutes
        alone go blind after Darkbloom restarts itself (written only while tracking() counts;
        Fable review, Oct 8); a credit from another Mac on the account can only hold the restart
        back, never cause one. 58: when daemon-state's per-process stats say this session has
        served nothing (`raw`: requests_served 0), the account's credits since its start are
        another Mac's, so a shared account no longer holds this Mac's restart off for good;
        older credits, and every credit when the counter is unreadable, still count."""
        stats = raw.get('stats') if isinstance(raw, dict) else None
        served = stats.get('requests_served') if isinstance(stats, dict) else None
        started = raw.get('started_at') if isinstance(raw, dict) else None
        before = started if (
            type(served) in (int, float) and served == 0 and finite(started)) else None  # fmt: skip
        h = self.o.store.h
        with h.lock:
            row = h.db.execute(
                'SELECT MAX(at) FROM opt_ready_minutes WHERE account=? AND device=? AND at>=? '
                'AND jobs>=0.5',
                (account, device, now - 86400),
            ).fetchone()
            try:
                credit = h.db.execute(
                    "SELECT MAX(at) FROM opt_credits WHERE account=? AND at>=? AND at<? "
                    "AND provider<>''",
                    (account, now - 86400, before if before is not None else now + 86400),
                ).fetchone()
            except sqlite3.Error:
                credit = None
        # A minute row is stamped at its start: its job may have come up to a minute later.
        found = [row[0] + 60] if row and finite(row[0]) else []
        if credit and finite(credit[0]):
            found.append(credit[0])
        return max(found) if found else None

    def verify_check(self, account, device, raw, now):
        """The serving-verification restart (hotfix, Oct 8; stall_recovery.verify_due) or its
        give-up notice for this Mac now, with 'model' (the models loaded now), or None. Fresh
        daemon-state only. Never while a request is in flight (the
        serving-now hold), you stopped Darkbloom or Keep this Mac earning is off (verify_allowed).
        Before the first restart of an episode, Darkbloom's own check (darkbloom_verify_check, a
        hook returning None today)."""
        if not account or not device or not isinstance(raw, dict) or not state_fresh(raw, now):
            return None
        seen = self.verify_reading(now)
        if seen is None or not self.verify_allowed(raw):
            return None
        authorization = (raw.get('trust') or {}).get('authorization') if isinstance(
            raw.get('trust'), dict) else None  # fmt: skip
        session = authorization.get('session_id') if isinstance(authorization, dict) else None
        verify = verify_due(
            seen,
            raw.get('app_attest'),
            session,
            raw.get('started_at'),
            self.last_paid(account, device, now, raw),
            self.verify_restarts(account, device, now),
            now,
        )
        if not verify:
            return None
        if self.serving_hold(raw, now):
            return None  # Darkbloom works on a request: whatever the row says, it gets work
        # The models loaded now: the restart brings back the same ones (Guardian.verify_unsafe).
        warm = sorted({m for m in raw.get('warm_models') or [] if isinstance(m, str)})
        model = selection_key(warm) if warm else None
        if not model:
            return None  # nothing loaded: a restart of "the same model" means nothing
        if verify['step'] == 'restart' and verify.get('count') == 1:
            if darkbloom_verify_check(raw, now) is not None:
                return None
        return {**verify, 'model': model}

    def verify_notice(self, account, device, result, now):
        """The serving-verification give-up notice (result['verify'] step 'notice'): one
        'manager-notice' per episode (its last restart), pushed by send_pending as an ordinary
        notification (never urgent, VERIFY_NOTICE_TITLE). Never a step."""
        verify = result.get('verify') if isinstance(result, dict) else None
        if not isinstance(verify, dict) or verify.get('step') != 'notice':
            return False
        key = verify.get('last')
        with self.lock:
            if self.verify_told == key:
                return False
        after = key if finite(key) else now - VERIFY_DAY
        h = self.o.store.h
        with h.lock:
            told = h.db.execute(
                """SELECT 1 FROM opt_events WHERE account=? AND device=? AND kind='manager-notice'
                AND at>=? AND at<=? AND (instr(detail,?)>0 OR instr(detail,?)>0)
                AND instr(detail,?)>0 LIMIT 1""",
                (account, device, after, now + 60, VERIFY_NOTICE_WORDS, VERIFY_REJECTED_WORDS,
                 VERIFY_NOTICE_TOPIC),
            ).fetchone()
        if not told:
            self.o.store.event(
                account, device, now, 'manager-notice', result.get('model') or verify.get('model'),
                verify['reason'],
            )  # fmt: skip
        with self.lock:
            self.verify_told = key
        return not told

    def base_check(
        self, result, account, device, raw, now, minutes, attempts, peers, signal, switches=()
    ):
        """B23 (stall_recovery.base_lost) over the ladder's result: Darkbloom's verdict says not
        eligible and 3 epochs in a row went without base while the model was loaded, with
        evidence Darkbloom's side lost this Mac: one restart of the same model, the episode's
        only one (B22's or the ladder's counts too); a notice if the base isn't back ~25 min
        later. Meanwhile the ladder's own restart, escape and hold wait; its test requests go.
        Never under Darkbloom Autopilot (hands off); the stall restart path's gates and the
        restart budget apply to its restart as to the ladder's."""
        if not isinstance(signal, dict):
            return result
        model = selection_key(raw.get('advertised_models'))
        if not model or self.autopilot(raw):
            return result
        try:
            update = self.darkbloom_change(now)
            lost = base_lost(
                signal,
                attempts,
                self.test_requests(account, device, now),
                peers,
                model,
                manager.loaded(raw, now)[0],
                ready_since(minutes, model, now),
                minutes,
                raw.get('started_at'),
                now,
                switches,
                update=update,
                fleet=self.fleet(now, model, update) if update else None,
            )
        except Exception:
            return result  # B23 is an extra; the ladder goes on as before
        if not lost:
            return result
        # B23 acts on the verdict the aside would log: its restart or notice, or the ladder steps
        # it holds while its spell lasts. The verdict isn't standing aside then, so no
        # 'stall-shadow' aside row (assess can't tell: B23 decides after it).
        result = {k: v for k, v in result.items() if k not in ('verdictAside', 'verdictAsideArmed')}
        if lost['step'] == 'restart':
            with self.lock:
                self.base_signal = signal
        if lost['step'] in ('restart', 'hold'):
            starts = [t for t in (result.get('episodeStart'), lost['since']) if t is not None]
            return {
                **result,
                'step': lost['step'],
                'status': 'stalled',
                'trigger': 'base',
                'model': model,
                'reason': lost['reason'],
                # The earlier: after a Darkbloom outage, B23 waits from its end (after_wait).
                'episodeStart': min(starts) if starts else None,
                'base': lost,
            }
        if result.get('step') in lost.get('holds', ()) or (
            lost.get('update') and not result.get('step')
        ):
            # This spell's one restart is done, or B30 holds it: the ladder waits for the base or
            # B23's notice (the stall card says why).
            held = {**result, 'step': None, 'reason': lost['reason'], 'base': lost}
            if lost.get('update'):
                # The ladder goes quiet 3 h after work stopped (or never armed); B30's hold is
                # still this stall, so the card keeps saying BloomGauge waits for Darkbloom.
                starts = [t for t in (result.get('episodeStart'), lost.get('since')) if t is not None]
                held.update(status='stalled', episodeStart=min(starts) if starts else None)
            return held
        return {**result, 'base': lost}

    def darkbloom_change(self, now):
        """B30: the moment of the newest Darkbloom version this Mac moved to in the last
        UPDATE_RECENT_SECONDS, or up to a night (BASE_NIGHT_SECONDS) longer while its notice
        holds (stall_recovery.update_hold decides which), or None: none, or no Guardian in this
        build (B23 needs it too). guardian_report.update_moment: a version that failed, rolled
        back or was never promoted counts, from its first sign (Oct 1: 0.9.15 at 18:08, not its
        rollback at 18:25), from G9's record, else the restart budget's."""
        try:
            from guardian_report import update_moment
        except Exception:
            return None
        h = self.o.store.h

        def query(sql, args=()):
            try:
                with h.lock:
                    return h.db.execute(sql, args).fetchall()
            except sqlite3.OperationalError:
                return None  # G9's table isn't there yet

        try:
            return update_moment(query, h.cache, now, UPDATE_RECENT_SECONDS + BASE_NIGHT_SECONDS)
        except Exception:
            return None

    def fleet(self, now, model, update=None):
        """B30: network_health.fleet_drop() for `model` from the public capacity feed
        (opt_network: the last 15 minutes, and the half hour before Darkbloom's version change
        `update` within network_health.FLEET_SINCE_SECONDS of it, less the readings a coordinator
        restart touched (NetworkHealth.restart_spans), else this hour on the days before), or
        {'state': 'unknown', 'unknownSince'} while it can't tell: `now` less the awake time it
        couldn't (FLEET_UNKNOWN_STEP_SECONDS). Read once per 30-s capacity reading."""
        since = update.get('at') if isinstance(update, dict) else None
        key = (model, int(now // 30), since)
        with self.lock:
            if self.fleet_cache[0] == key:
                return self.fleet_cache[1]
        h = self.o.store.h

        def query(sql, args):
            with h.lock:
                return h.db.execute(sql, args).fetchall()

        try:
            skip = restart_spans(getattr(self.o, 'network_health', None), now)
            value = fleet_now(query, members(model), now, since, skip=skip)
        except Exception:
            value = None  # can't tell
        with self.lock:
            if value is None:
                # How long, awake (stall_recovery.UPDATE_UNKNOWN_SECONDS: a hold outlasts a gap).
                elapsed, last = self.fleet_unknown.get(model) or (0.0, None)
                if last is not None and 0 <= now - last <= FLEET_UNKNOWN_STEP_SECONDS:
                    elapsed += now - last
                self.fleet_unknown[model] = [elapsed, now]
                value = {
                    'state': 'unknown',
                    'models': members(model),
                    'unknownSince': now - elapsed,
                }
            else:
                self.fleet_unknown.pop(model, None)
            self.fleet_cache = (key, value)
        return value

    def test_requests(self, account, device, now):
        """This Mac's test requests of the last BASE_NIGHT_SECONDS [(at, kind, detail)]: the
        ladder's ('stall-nudge') and B15's after BloomGauge's own start ('switch-probe')."""
        h = self.o.store.h
        with h.lock:
            return [
                (r[0], r[1], r[2])
                for r in h.db.execute(
                    """SELECT at,kind,detail FROM opt_events WHERE account=? AND device=? AND at>=?
                AND kind IN ('stall-nudge',?) ORDER BY at""",
                    (account, device, now - BASE_NIGHT_SECONDS, SWITCH_PROBE_KIND),
                )
            ]

    def own_tests(self, account, device, now):
        """Times of this Mac's 'switch-probe' test requests (B15's) in
        the last EPISODE_LIMIT_SECONDS: the peer trigger allows for them (stall_recovery.assess)."""
        h = self.o.store.h
        with h.lock:
            return [
                r[0]
                for r in h.db.execute(
                    'SELECT at FROM opt_events WHERE account=? AND device=? AND at>=? AND kind=?',
                    (account, device, now - EPISODE_LIMIT_SECONDS, SWITCH_PROBE_KIND),
                )
            ]

    def autopilot(self, raw):
        """Darkbloom Autopilot owns this Mac's model selection: hands off. autopilot.py (enrolled
        in any phase per provider.toml or daemon-state, 0.9.15's and 0.9.16's snapshot keys, or an
        Autopilot command running), or guardian_modes' own reading (private builds)."""
        reader = getattr(self.o, 'autopilot_state', None)
        st = None
        if callable(reader):
            try:
                st = reader(raw)
            except Exception:
                st = None
        if isinstance(st, dict) and autopilot_module.blocks_models(st):
            return True
        try:
            from guardian_modes import autopilot
        except ImportError:
            return bool(autopilot_module.state(raw)['enrolled'])
        return bool(autopilot(raw))

    def verdict(self, now):
        """Darkbloom's own verdict for the stall ladder's verdict trigger (guardian_verdict, a
        private Guardian module the collector attaches as optimizer.guardian_verdict), or None
        without it. Never computes: the latest analysis, or None when it is stale."""
        guardian = getattr(self.o, 'guardian_verdict', None)
        if guardian is None:
            return None
        try:
            return guardian.stall_signal(now)
        except Exception:
            return None

    def tick(self, now, settings, live, raw, current, options, environment, scope=None):
        """Take the next step if one is due. Returns True when a restart was dispatched.

        `scope`: the Guardian's (guardian_modes.py, private builds) outside demand mode. The
        ladder then runs on the owner's own model, never escapes to another one, and restarts
        it through the manager's restore (ManagerControl.dispatch, purpose 'stall')."""
        account, device = live.get('account', ''), live.get('device', '')
        keeps = {'keepsModel': True} if scope else {}
        if self.mode_quiet(settings, scope, now):
            with self.lock:
                self.status, self.status_at = {'status': 'inactive', 'quiet': True, **keeps}, now
            return False
        if (
            settings.get('mode') == 'observe'
            and not scope
            and not settings.get('pending')
            and not settings.get('requestedModel')
            and account
            and device
        ):
            # Manager off: no step of its own, but a class drought gets its notice (b53).
            try:
                self.drought_notice(account, device, raw, now)
            except Exception:
                log.exception('Class drought check failed')
        if (
            (settings.get('mode') != 'demand' and not scope)
            or settings.get('pending')
            or settings.get('requestedModel')
            or not account
            or not device
            or not self.o.tracking(raw, now, cleared=False)['counting']
        ):
            with self.lock:
                self.status, self.status_at = {'status': 'inactive', **keeps}, now
            return False
        result = self.evaluate(account, device, raw, now)
        # A Darkbloom-wide outage: no restart or escape, wait (network_health.py).
        result = stall_wait(result, getattr(self.o, 'network_health', None), now)
        # OpenRouter steering requests away from this model: the same wait (serving_health.py).
        # Its escape waits only where it would become a hold below (leaving stays allowed).
        result = serving_health.stall_wait(
            result,
            getattr(self.o, 'serving_health', None),
            now,
            holds_escape=bool(scope or manager.active(settings)),
            catalog=getattr(self.o, 'catalog', None),
        )
        if (
            result['step'] == 'escape'
            and result.get('trigger') == 'drought'
            and (scope or manager.active(settings))
        ):
            # b53: a class drought. The Manager ends its own trip on this model (manager reads
            # drought(), excursion_end) and goes home; on its home, under the Guardian or with
            # your trial, BloomGauge doesn't pick the model: one notice offering the switch.
            if scope or not self.manager_trip(settings, result.get('model')):
                result = {**result, 'step': 'hold', 'reason': result['reason'].split(' A test')[0]
                          + DROUGHT_MOVE_WORDS}  # fmt: skip
        elif result['step'] == 'escape' and (scope or manager.active(settings)):
            # Neither the manager nor the Guardian escapes to another model. After a nudge or
            # restart the ladder stops (hold); when demand fell as well there is nothing to recover.
            taken = result.get('taken') or []
            note = PEER_NOTE + ' ' if result.get('trigger') == 'peers' else ''
            held = 'Keeping this model' if scope else 'Holding the Manager’s model'
            result = (
                {
                    **result,
                    'step': 'hold',
                    'reason': note
                    + 'No work after '
                    + steps_text(taken)
                    + '. %s; BloomGauge has stopped trying. Ask in Darkbloom’s Slack about a routing problem.'
                    % held,
                }
                if taken
                else {
                    **result,
                    'step': None,
                    'reason': 'Work stopped as this model’s network demand fell. %s.' % held,
                }
            )
        asked = self.asked_for(now, current)
        if asked and result['step'] != 'restart':
            # You asked for a restart: the ladder's own restart path takes it (its gates and the
            # restart budget), as one step of its own.
            result = {
                **result,
                'step': 'restart',
                'status': 'stalled',
                'trigger': 'user',
                'reason': USER_RESTART_REASON,
                'episodeStart': asked['at'],
            }
        lately = self.served_lately(raw, now)  # read every tick: it follows the counter
        if result.get('step') == 'probe' and result.get('trigger') == 'own' and lately:
            # 58 (Oct 8 05:35): Darkbloom's own counter moved within the minute, so work has
            # resumed and the paid record (credits, ready minutes) lags behind: no test request.
            result = {**result, 'step': None, 'reason': SERVED_LATELY_REASON}
        stuck = self.stuck_probe(raw, now, result) if result.get('trigger') != 'user' else None
        serving = (
            # The probe that goes through the hold isn't logged as a held step.
            self.serving_hold(raw, now, None if stuck and result.get('step') == 'probe' else result)
            if result.get('trigger') != 'user'
            and (result.get('step') or result.get('status') == 'stalled' or stuck)
            else None
        )
        if serving:
            # Work is going on: nothing to recover, and nothing logged as a stall (the verdict
            # trigger's would-be step and its aside are left out too). Beta 57: a request with no
            # progress gets the test request alone (stuck_probe); the restart still waits.
            would = result.get('step')
            result = {
                **{k: v for k, v in result.items() if k not in ('shadow', 'verdictAside')},
                'step': 'probe' if stuck else None,
                'status': 'serving',
                'reason': stuck or serving,
            }
            with self.lock:
                self.restart_tries = {}  # a restart refused meanwhile isn't one that couldn't start
            if would:
                with self.o.lock:
                    self.o.detail = result['reason']
        if scope:
            result = {**result, **keeps}  # the stall card: no "Try another model" step
        if result.get('servingHealth') and not serving:
            try:
                self.serving_notice(account, device, result, now)
            except Exception:
                log.exception('Serving health notice failed')  # a notice only: the ladder goes on
        with self.lock:
            self.status, self.status_at = result, now
        try:
            self.starved(account, device, settings, raw, now)
        except Exception:
            log.exception('Starved-home notice failed')  # a notice only: the ladder goes on
        if result.get('shadow'):
            self.shadow(account, device, now, result)
        if result.get('status') == 'stalled' and result.get('verdictAside'):
            # Logging only, also while the ladder waits or holds: what Guardian's verdict said
            # while another trigger owns the stall (never a step, never the budget, no notice).
            self.aside(account, device, now, result)
        step = result['step']
        if step == 'probe':
            # Recorded only once its request goes out: while B15's test request is still in
            # flight start_nudge refuses, and a probe recorded anyway would have the ladder leave
            # out a job the optimizer already left out for B15 (hiding a real one). The ladder
            # takes the step on a later tick.
            self.start_nudge(
                account,
                device,
                result['model'],
                raw,
                options,
                started=lambda: self.record(account, device, now, step, result),
            )
        elif step == 'restart':
            # The restart event is recorded by confirm_restart, inside the
            # guarded switch preflight, once every check has passed (see RESTART_RETRY_SECONDS).
            # The Guardian (scope) restarts the owner's model through the manager's guarded
            # restore instead, where confirm_restart records it the same way.
            if scope and len(members(current)) != 1:
                return False
            if len(members(current)) != 1:
                # Two models held at once: the guarded restart is for one model
                # (Optimizer.dispatch_stall_restart refuses anything else, silently). Without this
                # the ladder asked for that restart every tick for good, with no restart, no
                # reason and no next step (Nov 9). It counts as a restart that couldn't start, so
                # the ladder says so once and moves on.
                self.record(
                    account,
                    device,
                    now,
                    'unstarted',
                    {
                        **result,
                        'reason': 'No restart was sent: BloomGauge restarts one model at a time, '
                        'and this Mac holds two at once.',
                    },
                )
                return False
            base = result.get('trigger') == 'base'
            # B23's restart is its spell's own: the ladder's earlier tries in the same episode
            # don't count against it.
            episode = (
                ('base', (result.get('base') or {}).get('since'))
                if base
                else result.get('episodeStart')
            )
            with self.lock:
                tries = self.restart_tries
                if tries.get('episode') != episode:
                    tries = {'episode': episode, 'first': None, 'last': None}
            first, last, held = tries['first'], tries['last'], tries.get('held')
            if first is not None and now - first >= RESTART_REFUSED_SECONDS:
                self.record(
                    account,
                    device,
                    now,
                    'unstarted',
                    {
                        **result,
                        'reason': 'The restart could not start for %d minutes (%s).'
                        % (RESTART_REFUSED_SECONDS // 60, self.o.detail or 'the switch checks refused it'),
                    },
                )
                return False
            if held is not None and now - held >= BASE_HELD_SECONDS:
                # B23's restart held back all this time (the restart budget, an update, a drain):
                # it counts as one that couldn't start, so the notice goes out (base_lost).
                self.record(
                    account,
                    device,
                    now,
                    'unstarted',
                    {
                        **result,
                        'reason': 'The restart was held back for %d minutes (%s).'
                        % (BASE_HELD_SECONDS // 60, self.o.detail or 'a safety check held it'),
                    },
                )
                return False
            if last is not None and now - last < RESTART_RETRY_SECONDS:
                return False
            if scope:
                started = self.o.manager.dispatch(
                    now,
                    current,
                    'stall',
                    settings,
                    live,
                    raw,
                    current,
                    'Darkbloom paid this Mac no base reward for %d epochs'
                    % ((result.get('base') or {}).get('missedEpochs') or 3)
                    if result.get('trigger') == 'base'
                    else 'You asked for a restart'
                    if result.get('trigger') == 'user'
                    else 'No work reached %s in %d min while demand for it held'
                    % (current, max(1, round((result.get('silenceSeconds') or 0) / 60))),
                )
            else:
                started = self.o.dispatch_stall_restart(
                    now, live, raw, current, options, environment, result
                )
            if not started and result.get('trigger') == 'user':
                with self.lock:
                    self.asked = None  # refused now (its reason is the status line): not later
            if started:
                with self.lock:
                    self.restart_tries = {'episode': episode, 'first': first or now, 'last': now}
            elif base:
                with self.lock:
                    self.restart_tries = {**tries, 'held': held or now}
            return started
        elif step in ('escape', 'hold'):
            self.record(account, device, now, step, result)
        if step:
            with self.o.lock:
                self.o.detail = result['reason']
        return False

    def serving_notice(self, account, device, result, now):
        """One calm notice per OpenRouter episode (serving_health.stall_wait held a step for it):
        a 'serving-degraded' activity event, pushed by send_pending as an alert that isn't urgent,
        so quiet hours drop it (it goes only while NOTICE_FRESH_SECONDS fresh). Never a step. Kept
        once per episode across relaunches by the activity log itself: a relaunch's new reader
        dates the episode from its own first reading when the site gives no degraded_since, so the
        log is read back at least serving_health.LATCH_SECONDS, for this model."""
        view = result.get('servingHealth')
        if not isinstance(view, dict) or not account or not device:
            return
        model, since = view.get('model'), view.get('degradedSince')
        key = (model, since)
        with self.lock:
            if self.serving_told == key:
                return
        floor = now - serving_health.LATCH_SECONDS
        after = min(since, floor) if finite(since) else floor
        h = self.o.store.h
        with h.lock:
            told = h.db.execute(
                'SELECT 1 FROM opt_events WHERE account=? AND device=? AND kind=? AND model=? '
                'AND at>=? AND at<=? LIMIT 1',
                (account, device, serving_health.EVENT_KIND, model, after, now + 60),
            ).fetchone()
        text = serving_health.notice_text(view, getattr(self.o, 'catalog', None))
        if not told and text:
            self.o.store.event(account, device, now, serving_health.EVENT_KIND, model, text)
        with self.lock:
            self.serving_told = key

    def manager_trip(self, settings, model):
        """The Manager runs an excursion (not your trial) on `model` (b53 class drought)."""
        excursion = (settings.get('manager') or {}).get('excursion')
        return bool(
            isinstance(excursion, dict)
            and not manager.is_trial(excursion)
            and not excursion.get('endReason')
            and model
            and excursion.get('target')
            and same_models(excursion['target'], model)
        )

    def drought(self, now):
        """The ladder's latest class drought (stall_recovery.class_drought) while it is fresh:
        {'model', 'since', 'level', 'peers', 'reason'}, else None. The Manager reads it to end an
        excursion on that model (manager.excursion_end)."""
        with self.lock:
            status, at = self.status, self.status_at
        found = status.get('drought') if isinstance(status, dict) else None
        if not (
            isinstance(found, dict)
            and status.get('trigger') == 'drought'
            and status.get('status') == 'stalled'
            and 0 <= now - at <= FRESH_SECONDS
        ):
            return None
        return {
            'model': status.get('model'),
            'since': found.get('since'),
            'level': found.get('level'),
            'peers': found.get('peers'),
            'reason': drought_text(status.get('model'), found),
        }

    def drought_notice(self, account, device, raw, now):
        """Manager off (b53): one notice per class drought, never while a request is in flight
        and never a command. The ladder's own reading (evaluate), at most once a minute."""
        if now - getattr(self, 'drought_at', -1e18) < DROUGHT_CHECK_SECONDS:
            return
        self.drought_at = now
        if not self.o.tracking(raw, now, cleared=False)['counting']:
            return
        result = self.evaluate(account, device, raw, now)
        if result.get('trigger') != 'drought' or result.get('step') != 'escape':
            return
        if self.serving_hold(raw, now) is not None:
            return
        text = result['reason'].split(' A test')[0] + DROUGHT_MOVE_WORDS
        self.record(account, device, now, 'hold', {**result, 'reason': text})

    def busy_spell(self, raw, now):
        """The request Darkbloom is working on, when it holds a repair (serving_now.busy), else
        None: also without the collector's reading (a test's stand-in optimizer)."""
        tracker = getattr(self.o, 'serving_now', None)
        if tracker is None:
            return None
        try:
            return serving_now.busy(raw, tracker.latest(now), now)
        except Exception:
            log.exception('Serving-now check failed')
            return None  # the ladder as before

    def busy_now(self):
        """Darkbloom is working on a request right now (a fresh daemon-state read)."""
        if getattr(self.o, 'serving_now', None) is None:
            return False
        try:
            raw = self.o.read_state()
        except Exception:
            raw = getattr(self.o, 'raw', None)
        return self.busy_spell(raw, self.clock()) is not None

    def serving_hold(self, raw, now, result=None):
        """Why the ladder waits for the request in flight, or None (SERVING_NOW_HOLDS_LADDER).
        A step it would have taken is logged as a held decision ('stall.<step>', code 'busy'),
        and the cap that lets it go once ('busy-cap')."""
        if not SERVING_NOW_HOLDS_LADDER:
            return None
        tracker = getattr(self.o, 'serving_now', None)
        if tracker is None:
            return None
        try:
            spell, code = serving_now.check(raw, tracker.latest(now), now)
        except Exception:
            log.exception('Serving-now check failed')
            return None  # the ladder as before
        step = (result or {}).get('step')
        args = ('stall.%s' % step, 'recovery', step, (result or {}).get('model'),
                (result or {}).get('reason') or '')  # fmt: skip
        if code == serving_now.CAP_CODE and step:
            serving_now.log_cap(self.o, *args, spell, now)
        if code != serving_now.HOLD_CODE:
            return None
        text = serving_now.reason(spell, now)
        if step:
            serving_now.log_hold(self.o, *args, text, spell, now)
        return text

    def stuck_probe(self, raw, now, result):
        """Beta 57: the test request's words when it goes through the hold now, else None. The
        request in flight holds the ladder (serving_now.check) but has shown no progress
        (serving_now.stuck), this Mac has had no paid job for 10 min and Macs like this one are
        busy (stall_recovery.stuck_grounds), and the spacing allows one (stuck_probe_due). The
        grounds are kept for G11 (stuck_reading) whatever the spacing says."""
        if not SERVING_NOW_HOLDS_LADDER:
            return None
        tracker = getattr(self.o, 'serving_now', None)
        if tracker is None:
            return None
        try:
            spell, code = serving_now.check(raw, tracker.latest(now), now)
            grounds = bool(
                code == serving_now.HOLD_CODE
                and serving_now.stuck(spell, now)
                and stuck_grounds(result)
            )
        except Exception:
            log.exception('Stuck-request check failed')
            return None  # the hold as before
        with self.lock:
            self.stuck_seen = {'at': now, 'grounds': grounds}
        if not grounds or not stuck_probe_due(result, now):
            return None
        repeat = 'probe' in (result.get('taken') or ())
        return serving_now.stuck_text(spell, now, result['silenceSeconds'], repeat)

    def stuck_reading(self, now):
        """G11's copy of the ladder's grounds for the test request through a stuck request
        (guardian_shadow serving.probe): True or False while fresh (STUCK_READING_SECONDS),
        else None."""
        with self.lock:
            seen = self.stuck_seen
        if not seen or not 0 <= now - seen['at'] <= STUCK_READING_SECONDS:
            return None
        return seen['grounds']

    def held(self, now, reason):
        """The restart budget (guardian_budget) holds the ladder's restart this tick: its status
        says why instead of "restarting". Nothing is taken; the ladder asks again later."""
        with self.lock:
            if self.status.get('step') == 'restart' and self.status_at == now:
                self.status = {**self.status, 'step': None, 'reason': reason, 'held': True}

    def shadow(self, account, device, now, result):
        """The verdict trigger is probe-only for the Guardian soak (stall_recovery
        VERDICT_PROBE_ONLY): record, once per episode and step, the step it would have taken
        ('stall-shadow', which the ladder never counts as taken), for the go/no-go summary."""
        step = result.get('shadow')
        self.shadow_once(account, device, now, result, step, shadow_key(step), result['reason'])

    def aside(self, account, device, now, result):
        """Another trigger owns the stall and Guardian's verdict says base_only or not_eligible
        (stall_recovery VERDICT_ASIDE_CODES): record it once per episode and code, as a
        'stall-shadow' the ladder never counts as taken (Sep 30 lock-out)."""
        code = result['verdictAside']
        self.shadow_once(
            account, device, now, result, ('aside', code), aside_key(code), aside_text(result)
        )

    def shadow_once(self, account, device, now, result, key, words, detail):
        """One 'stall-shadow' per episode and key, across app restarts: the database check
        matches `words`, the fixed part of the detail that names the key (shadow_key,
        aside_key), never the rest of the text."""
        episode = result.get('episodeStart')
        with self.lock:
            if (episode, key) in self.shadowed:
                return
            self.shadowed.add((episode, key))
        h = self.o.store.h
        with h.lock:
            done = h.db.execute(
                """SELECT 1 FROM opt_events WHERE account=? AND device=? AND kind='stall-shadow'
                AND at>=? AND instr(detail, ?)>0 LIMIT 1""",
                (account, device, episode if isinstance(episode, (int, float)) else now, words),
            ).fetchone()
        if not done:
            self.o.store.event(account, device, now, 'stall-shadow', result.get('model'), detail)

    def record(self, account, device, now, step, result):
        self.o.store.event(
            account, device, now, 'stall-' + step, result.get('model'), result['reason']
        )
        bloom_events.emit('stall.step', step=step, model=result.get('model'), result='ok')
        with self.lock:
            self.status = {**self.status, 'taken': [*self.status.get('taken', []), step]}

    def own_request(self):
        """(in flight, ended at): BloomGauge's own test request now, and when the last one
        ended. serving_now counts neither, nor that request's counter move just after (beta 57,
        Fable review: a served stuck probe renewed the hold and the restart never came)."""
        with self.lock:
            return self.nudging, self.nudged_at

    def start_nudge(self, account, device, model, raw, options, kind='stall-nudge', started=None):
        """Send the test request in the background; False when one is already in flight.
        `started` runs once this request has the slot, before it goes out (the ladder records
        its probe step there, so only a request that went out counts as one)."""
        with self.lock:
            if self.nudging:
                return False
            self.nudging = True
        if started:
            try:
                started()
            except BaseException:
                with self.lock:
                    self.nudging = False
                raise
        target = members(model)[0] if model else None
        worker = threading.Thread(
            target=self.nudge,
            args=(account, device, target, copy.deepcopy(raw), list(options), kind),
            daemon=True,
        )
        worker.start()
        return True

    def may_reach_real(self):
        """Whether a test request may go out from this optimizer. A test's Optimizer (a stand-in
        runner or a temporary HOME) never reaches the real Keychain, Darkbloom's API or the
        provider on 127.0.0.1 unless the test replaced all three (as fake_darkbloom does)."""
        stubs = (self.keychain, self.route, self.local)
        if all(a is not b for a, b in zip(stubs, (api_key, self_route, prewarm))):
            return True
        try:
            home = pathlib.Path(self.o.home).resolve() == pathlib.Path.home().resolve()
        except (OSError, RuntimeError, TypeError):
            return False
        return getattr(self.o, 'runner', None) is subprocess.run and home

    def nudge(self, account, device, model, raw, options, kind='stall-nudge'):
        # The daemon counts B15's request and Test my Mac's as served work; the optimizer leaves
        # them out of the jobs it records (Optimizer.expect_test_job). The ladder discounts its
        # own probes itself.
        own = kind in (SWITCH_PROBE_KIND, USER_TEST_KIND)
        expect = getattr(self.o, 'expect_test_job', None) if own else None
        try:
            if expect:
                expect(raw)
            key = self.keychain()
            if kind == USER_TEST_KIND:
                # The owner tests the key: through Darkbloom only, never the local engine.
                outcome = (
                    self.route(model, key)
                    if key
                    else {'kind': 'self-route', 'ok': False, 'httpStatus': None, 'code': 'no-key'}
                )
                if expect and not outcome.get('ok'):
                    expect(raw, served=False)
                at = time.time()
                with self.lock:
                    self.user_test = {'at': at, 'model': model, 'outcome': dict(outcome)}
                self.o.store.event(
                    account,
                    device,
                    at,
                    USER_TEST_KIND,
                    model,
                    'You asked BloomGauge to test this Mac (Nudge key). %s' % describe(outcome),
                )
                return
            if key:
                outcome = self.route(model, key)
            else:
                try:
                    self.local(self.o.home, raw, options, model, timeout=60)
                    outcome = {'kind': 'local', 'ok': True, 'code': 'served'}
                except WarmupError as error:
                    outcome = {'kind': 'local', 'ok': False, 'code': error.code}
            if not outcome.get('ok') and self.busy_now():
                # Darkbloom was working on a request: busy, not a sign that routing broke.
                outcome = {**outcome, 'code': 'busy'}
            if kind == SWITCH_PROBE_KIND:
                if expect and not outcome.get('ok'):
                    expect(raw, served=False)
                # a `darkbloom switch` keeps the session; a start makes a new one
                sent = (getattr(self.o, 'state', None) or {}).get('providerCommand') or {}
                opened = 'Switched to' if sent.get('action') == 'switch' else 'New session on'
                self.o.store.event(
                    account,
                    device,
                    time.time(),
                    kind,
                    model,
                    f'{opened} {model}: one test request so Darkbloom measures this Mac '
                    f'right away. {describe(outcome)}',
                )
                return
            self.o.store.event(
                account, device, self.clock(), 'stall-nudge', model, describe(outcome)
            )
            with self.lock:
                self.status = {**self.status, 'nudge': outcome}
        except Exception:
            pass
        finally:
            with self.lock:
                self.nudging = False
                self.nudged_at = self.clock()

    def confirm_restart(self, account, device, raw, target, rules, now):
        """Inside the switch preflight: the stall must still call for this restart, or you
        asked for it (ask_restart)."""
        asked = self.asked_for(now, target)
        if asked:
            result = {'step': 'restart', 'model': target, 'trigger': 'user',
                      'reason': USER_RESTART_REASON, 'episodeStart': asked['at']}  # fmt: skip
        elif self.serving_hold(raw, now):
            return None  # a request started since the tick: it waits for it (SERVING_NOW_...)
        else:
            result = self.evaluate(account, device, raw, now, confirming=True)
            result = stall_wait(result, getattr(self.o, 'network_health', None), now)
            result = serving_health.stall_wait(
                result,
                getattr(self.o, 'serving_health', None),
                now,
                catalog=getattr(self.o, 'catalog', None),
            )
            if result['step'] != 'restart' or result['model'] not in members(target):
                return None
        self.record(account, device, now, 'restart', result)
        with self.lock:
            self.restart_tries = {}  # done: a later restart (another spell) starts afresh
            if asked:
                self.asked = None
                self.user_confirmed = {'at': now, 'model': target}
        return {
            'at': now,
            'kind': 'recovery',
            'currentModel': target,
            'target': target,
            'policy': dict(rules),
            'reason': result['reason'],
            'stall': {
                k: result.get(k)
                for k in (
                    'model',
                    'silenceSeconds',
                    'baselineJobsPerMinute',
                    'demandHeld',
                    'episodeStart',
                    'taken',
                    'trigger',
                    'peers',
                )
            },
        }

    def set_served(self, account, device, now, window, raw=None):
        """A Manual set (Guardian.unstick_set): whether THIS Mac had paid work in the last `window`
        seconds (the ladder's silence, which starts at the last job of the model its evidence is
        about): its ready minutes under any key (a pair's too) and the credits of its own provider
        ids (opt_identity; never another Mac's on the same account, which would keep a stuck set
        'serving' for ever: Fable pass, Oct 10), or Darkbloom's own per-process counter rising
        (served_lately keeps it). BK Guardian's catch 3: a set is stuck only when nothing served. A
        pair's minutes are written only while both models are loaded, and a set of 3+ has none, so
        its evidence can't rest on the ladder's minutes alone."""
        window = window if isinstance(window, (int, float)) and window > 0 else 900
        since = now - window
        h = self.o.store.h
        with h.lock:
            row = h.db.execute(
                'SELECT MAX(at) FROM opt_ready_minutes WHERE account=? AND device=? AND at>=? '
                'AND jobs>=0.5',
                (account, device, since - 60),
            ).fetchone()
            try:
                credit = h.db.execute(
                    "SELECT MAX(at) FROM opt_credits WHERE account=? AND at>=? AND at<=? "
                    "AND provider<>'' AND provider IN (SELECT provider FROM opt_identity WHERE device=?)",
                    (account, since, now + 60, device),
                ).fetchone()
            except sqlite3.Error:
                credit = None
        # A minute row is stamped at its start: its job may have come up to a minute later.
        found = [row[0] + 60] if row and finite(row[0]) else []
        if credit and finite(credit[0]):
            found.append(credit[0])
        if found and max(found) > since + 1:
            return True  # (the silence starts at the last job of the model the evidence is about)
        with self.lock:
            seen = self.served_seen
        return bool(seen and seen[2] is not None and 0 <= now - seen[2] <= window)

    def confirm_set_restart(self, account, device, raw, models, now):
        """confirm_restart for a Manual set (Guardian.run_pilot_restart, kind 'set'): inside the
        command lock the stall must still call for a restart of one of the set's models, with
        none of them serving. The decision (truthy), or None."""
        if self.serving_hold(raw, now):
            return None  # a request started since the tick
        result = self.evaluate(account, device, raw, now, confirming=True)
        result = stall_wait(result, getattr(self.o, 'network_health', None), now)
        result = serving_health.stall_wait(
            result,
            getattr(self.o, 'serving_health', None),
            now,
            catalog=getattr(self.o, 'catalog', None),
        )
        if result['step'] != 'restart' or not set(members(result['model'])) <= set(models):
            return None
        self.served_lately(raw, now)  # keep the counter's reading current
        if self.set_served(account, device, now, result.get('silenceSeconds'), raw):
            return None
        self.record(account, device, now, 'restart', result)
        with self.lock:
            self.restart_tries = {}  # done: a later restart (another spell) starts afresh
        return {'at': now, 'kind': 'recovery', 'reason': result['reason'],
                'stall': {k: result.get(k) for k in ('model', 'silenceSeconds', 'trigger',
                          'episodeStart', 'taken')}}  # fmt: skip

    def person_restart(self, now, model, why=''):
        """The restart of `model` under way is the one you asked for (Why not earning?): its
        request, the ladder's step for it, or the switch or restore that sends it. Never held
        for a request in flight (serving_now.hold_command)."""
        if why == USER_RESTART_REASON or self.asked_for(now, model):
            return True
        with self.lock:
            done = self.user_confirmed
        return bool(
            done
            and model
            and 0 <= now - done['at'] <= USER_RESTART_SECONDS
            and members(model) == members(done['model'])
        )

    def asked_for(self, now, model):
        """The restart you asked for (ask_restart) while it is fresh and `model` is still the
        one it was asked for, else None."""
        with self.lock:
            asked = self.asked
        if not asked or not 0 <= now - asked['at'] <= ASK_SECONDS:
            return None
        return asked if model and members(model) == members(asked['model']) else None

    def ask_restart(self, request_id, model, now=None):
        """"Restart Darkbloom" from Why not earning?: {'ok': True} when the ladder takes it on
        its next tick, through its own restart path (the Manager's guarded switch, or Keep this
        Mac earning's restore: the restart budget, 3 an hour and 6 a day shared with every
        automatic restart, and its gates: a drain, Darkbloom updating, your stop, a problem on
        Darkbloom's side); else {'ok': False, 'reason'} in the budget's own words. A preview
        here, the real check at the restart. A retried request ID gets the same answer."""
        now = time.time() if now is None else now
        with self.lock:
            if request_id in self.asked_answers:
                return self.asked_answers[request_id]
        o = self.o
        with o.lock:
            raw = copy.deepcopy(o.raw) if isinstance(getattr(o, 'raw', None), dict) else {}
            state = o.state if isinstance(getattr(o, 'state', None), dict) else {}
            busy = bool(state.get('pending') or state.get('requestedModel'))
        if self.autopilot(raw):
            reason, current = self.ask_restart_pilot(model, raw, busy, now)
            answer = {'ok': reason is None, 'reason': reason, 'at': now}
            with self.lock:
                if reason is None:
                    self.asked = {'at': now, 'model': current, 'id': request_id, 'autopilot': True}
                self.asked_answers = {
                    **dict(list(self.asked_answers.items())[-15:]),
                    request_id: answer,
                }
            return answer
        current = selection_key(raw.get('advertised_models'))
        with self.lock:
            status, at = self.status, self.status_at
        reason = None
        if (
            not current
            or not isinstance(model, str)
            or len(members(current)) != 1
            or members(current) != members(model)
        ):
            reason = 'Darkbloom no longer serves that model; check again.'
        elif busy:
            reason = 'BloomGauge is already changing the model.'
        elif restart_available_at(raw, now) is not None:
            reason = restart_floor_words(raw)
        elif status.get('status') in (None, 'inactive') or not 0 <= now - at <= FRESH_SECONDS:
            reason = (
                'BloomGauge restarts Darkbloom only while it looks after this Mac’s model (the '
                'Manager, or Keep this Mac earning). Use Stop and Start in Model controls.'
            )
        elif callable(getattr(o, 'guardian_check', None)):
            reason = o.guardian_check(
                'stall.restart', 'manual', USER_RESTART_REASON, target=current, raw=raw,
                down=False, person=True,
            )  # fmt: skip
        answer = {'ok': reason is None, 'reason': reason, 'at': now}
        with self.lock:
            if reason is None:
                self.asked = {'at': now, 'model': current, 'id': request_id}
            self.asked_answers = {**dict(list(self.asked_answers.items())[-15:]), request_id: answer}
        return answer

    def ask_restart_pilot(self, model, raw, busy, now):
        """ask_restart under Darkbloom Autopilot: (why not, or None; the loaded models' key).
        Keep this Mac earning's Guardian (guardian_modes.Guardian.unstick) takes it on its next
        tick as `darkbloom restart` (Optimizer.restart_service: the same settings and models,
        Autopilot stays on), through the restart budget; not while Autopilot is moving models."""
        warm = sorted({m for m in raw.get('warm_models') or [] if isinstance(m, str)})
        current = selection_key(warm) if warm else None
        if not current:
            return 'No model is loaded right now, so a restart wouldn’t help.', None
        if not isinstance(model, str) or not set(members(model) or [model]) <= set(warm):
            return 'Darkbloom no longer serves that model; check again.', current
        if busy:
            return 'BloomGauge is already changing the model.', current
        if restart_available_at(raw, now) is not None:
            return restart_floor_words(raw), current
        try:
            from guardian_modes import USER_RESTART_POLICIES, autopilot_policy
        except Exception:
            return 'BloomGauge can’t restart Darkbloom while Autopilot is on in this build.', current
        if autopilot_policy(raw, now) not in USER_RESTART_POLICIES:
            return (
                'Darkbloom Autopilot is changing the models on this Mac; try again when it '
                'finishes.',
                current,
            )
        guardian = getattr(self.o, 'guardian', None)
        unsafe = getattr(guardian, 'restart_unsafe', None)
        unsafe = unsafe(raw) if callable(unsafe) else None
        if unsafe:
            return 'BloomGauge doesn’t restart Darkbloom under Autopilot here: %s.' % unsafe, current
        if callable(getattr(self.o, 'guardian_check', None)):
            reason = self.o.guardian_check(
                'stall.restart', 'manual', USER_RESTART_REASON, target=current, raw=raw,
                down=False, plain='user', person=True,
            )  # fmt: skip
            if reason:
                return reason, current
        return None, current

    def mode_quiet(self, settings, scope, now):
        """True within MODE_CHANGE_QUIET_SECONDS of a mode change: the Manager turned on or off
        (settings' mode, as this ladder saw it change), or one the settings name (modeChangedAt:
        a Manual set, the 59 pin move). The Guardian's scope is not compared: it can blink
        between readings, and Autopilot never runs this ladder."""
        mode = settings.get('mode')
        if self.mode_seen is not None and mode != self.mode_seen:
            self.mode_at = now
        self.mode_seen = mode
        marks = [t for t in (self.mode_at, settings.get('modeChangedAt')) if isinstance(t, (int, float))]
        return any(0 <= now - t < MODE_CHANGE_QUIET_SECONDS for t in marks)

    def snapshot(self, now):
        with self.lock:
            status, at = copy.deepcopy(self.status), self.status_at
        status['at'] = at
        status['fresh'] = 0 <= now - at <= FRESH_SECONDS
        # Beta 54: when Restart Darkbloom may be asked for again (None: now), for the button.
        try:
            with self.o.lock:
                raw = copy.deepcopy(self.o.raw) if isinstance(getattr(self.o, 'raw', None), dict) else {}
            status['restartAvailableAt'] = restart_available_at(raw, now)
        except Exception:
            status['restartAvailableAt'] = None
        return status

    def newest_event(self):
        """The newest opt_events id (0 for none). opt_events rows are never deleted."""
        with self.o.store.h.lock:
            value = self.o.store.h.db.execute('SELECT MAX(id) FROM opt_events').fetchone()[0]
        if value is not None and type(value) is not int:
            raise ValueError('unexpected opt_events id')
        return value or 0

    def notice_start(self):
        """Only activity rows newer than this id are pushed: the newest one when this code first
        ran on this Mac, saved in the cache then and kept for good. An older build retried a
        notice for 15 minutes only, so after the update the recoveries it dropped (quiet hours)
        must not arrive hours late (BK Main's review of Wave 2, Sep 29). A notice this code held
        itself is newer, so it still goes out after a relaunch (a restart overnight)."""
        if self.notices_after is None:
            h = self.o.store.h
            saved = h.cache(NOTICE_START_KEY)
            after = saved.get('after') if isinstance(saved, dict) else None
            if type(after) is not int or after < 0:
                after = self.started_after
                if after is None:  # unreadable at start: from now on
                    after = self.started_after = self.newest_event()
                h.cache(NOTICE_START_KEY, {'after': after})
            self.notices_after = after
        return self.notices_after

    def update_alerted(self, since, until):
        """Whether the update check (guardian_release_guard, private builds) sent this Mac a
        problem alert in [since, until] that still stands: one incident, one alert (Review W2-B
        N3). False without the module, or when it can't tell."""
        if not isinstance(since, (int, float)) or since > until:
            return False
        try:
            from guardian_release_guard import problem_alerted
        except Exception as error:
            # Not in this build (the public tree): quietly. Present but broken: logged once,
            # and the notice goes out as it would without the module.
            absent = isinstance(error, ModuleNotFoundError) and (
                error.name == 'guardian_release_guard'
            )
            if not absent and not self.broken_logged:
                self.broken_logged = True
                log.exception(
                    'Hold notices skip the update check: guardian_release_guard could not load'
                )
            return False
        try:
            return bool(problem_alerted(self.o.store.h, since, until))
        except Exception:
            return False

    def send_pending(self, account, device, push, now):
        """Push a notice when BloomGauge stops trying (the 'hold' step), and the manager's notices.
        A notice of a recovery that worked (the manager writes a 'recovered' event at the same
        instant: ManagerControl.restored, switch_failed) is good news, so quiet hours hold it
        like any alert that isn't urgent (Andrew, Sep 29), when the owner turned them on (off by
        default, Andrew Sep 30: without them it goes at once). Problems still come through quiet
        hours, as the user's settings say. A held one goes out once quiet hours end (at most
        NOTICE_HELD_SECONDS later, with the time it happened); others while NOTICE_FRESH_SECONDS
        fresh. A hold isn't sent when the update check (guardian_release_guard, private builds)
        already sent this Mac a problem alert that still stands since this silence began: one
        incident, one alert (Review W2-B N3). Nothing written before this code first ran on
        this Mac is sent (notice_start). The one notice of an OpenRouter episode
        (serving_notice) is news, not a problem: quiet hours drop it (it goes only while
        NOTICE_FRESH_SECONDS fresh, never late; BK Guardian, Oct 4)."""
        with self.lock:
            episode = self.status.get('episodeStart')

        def told(until):
            return self.update_alerted(episode, until)

        after = self.notice_start()
        with self.o.store.h.lock:
            rows = [
                dict(r)
                for r in self.o.store.h.db.execute(
                    """SELECT e.id,e.at,e.kind,e.model,e.detail,EXISTS(SELECT 1 FROM opt_events r
                WHERE r.account=e.account AND r.device=e.device AND r.kind='recovered'
                AND r.at=e.at) AS good FROM opt_events e WHERE e.account=? AND e.device=?
                AND e.kind IN ('stall-hold','manager-notice',?) AND e.at>=? AND e.id>?
                ORDER BY e.at""",
                    (account, device, serving_health.EVENT_KIND, now - NOTICE_HELD_SECONDS, after),
                )
            ]
        for row in rows:
            hold = row['kind'] == 'stall-hold'
            calm = row['kind'] == serving_health.EVENT_KIND  # OpenRouter: news, not urgent
            # The serving-verification give-up (verify_notice): an ordinary notification, never
            # urgent; held by quiet hours, it still goes when they end (NOTICE_HELD_SECONDS).
            verify = row['kind'] == 'manager-notice' and verify_notice_text(row['detail'])
            key = (
                'stall-hold-' if hold else 'serving-degraded-' if calm else 'manager-notice-'
            ) + str(row['id'])
            if key in self.notified:
                continue
            good = bool(row['good']) and not hold
            late = now - row['at'] > NOTICE_FRESH_SECONDS
            if late and not good and not verify:
                continue
            if hold and told(row['at']):
                self.notified.add(key)  # the update check's alert already covers this spell
                continue
            quiet = {'urgent': False} if good or calm or verify else {}
            body = (
                row['detail']
                or 'This Mac stopped getting jobs. Check Darkbloom for a routing or verification problem.'
            )
            if late:  # held by quiet hours: say when it happened
                body = '%s (at %s)' % (body.rstrip(), manager.clock(row['at']))
            if push.enqueue_notice(
                account,
                key,
                ('BloomGauge · Darkbloom update' if UPDATE_HOLD_WORDS in (row['detail'] or '')
                 else 'BloomGauge · no base reward' if 'no base reward' in (row['detail'] or '')
                 else 'BloomGauge · no work arriving')
                if hold
                else serving_health.NOTICE_TITLE
                if calm
                else VERIFY_NOTICE_TITLE
                if verify
                else 'BloomGauge · Idle %d h' % STARVED_HOURS
                if STARVED_WORDS in (row['detail'] or '')
                or STARVED_WORDS_BEFORE_B56 in (row['detail'] or '')
                else 'BloomGauge · model recovery',
                body,
                **quiet,
            ) or push.has_event(account, key):
                self.notified.add(key)
