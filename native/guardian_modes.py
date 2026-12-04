"""Guardian G1, "Keep this Mac earning": keep the owner's model running in every mode.

What should run and who keeps it running are separate questions. Until now every repair ran
only while the Manager was on (demand mode): a model picked by hand (Manual) or a Mac under
Darkbloom Autopilot was watched, never recovered. Sep 28 22:25 Andrew picked gpt-oss by hand;
Darkbloom later unloaded it for idleness and the Mac sat dark. Sep 29 a session locked out of
paid work (base reward, no jobs) went unnoticed.

scope() says who owns the model choice now and what the Guardian may do (decide()):

  manager    demand mode: BloomGauge's automatic control picks the model and keeps it running
             itself (manager.py, stall_control.py), exactly as before. Legacy strategies and
             test plans count here too ('owner': 'optimizer').
  manual     Manual mode: the model the user chose (BloomGauge's model controls, `darkbloom
             start`, Darkbloom's own app), as Darkbloom's launch settings name it.
  schedule   a model schedule's model (B8, not built yet: the SCHEDULES hook).
  autopilot  Darkbloom Autopilot runs the models (daemon-state `autopilot` / `autopilot_phase`):
             no model command at all, only loading Darkbloom's launch agent again after a
             failed relaunch. Automatic control steps back too (Andrew, Sep 28).
  stopped    the user stopped Darkbloom (`darkbloom stop`, Darkbloom's Pause, BloomGauge's
             Stop), or Darkbloom's own availability schedule (provider.toml [schedule]) has it
             off now: it stays off and nothing is automatic, in any mode. Logged as
             'user-stop' and 'user-resume' so the health ledger (G3) counts it as paused.

In the manual and schedule scopes the Guardian runs the manager's own keep-warm and restore on
the owner's selection (ManagerControl: the idle reload, the readiness watchdog, a provider
BloomGauge's own command left stopped, a launch agent a relaunch left unloaded) and the stall
ladder (StallControl, with BK Main's H1 session trigger and its limits: 3 restarts a day, an
hour apart). It never picks a model: no demand switching, excursions, trials, learning or
pair fallback, and the ladder's escape becomes a hold. A restart waits while a Darkbloom-wide
or model-wide problem lasts (network_health), while OpenRouter has the model marked degraded
(serving_health: the stall ladder's restart), while the coordinator verifies a new session,
just after Darkbloom updated itself, and for the shared restart budget (guardian/budget, once
merged; permissive without it; holds() is its per-scope rule). Each action is logged as a
'guardian' event with its scope, reason and evidence.

With the setting off (it is on by default) BloomGauge behaves as it did before this module.
Private for now (work/open-source-2026-09-25/private-paths.txt): shared modules reach it only
through Optimizer.guardian, which is None when this file is absent.
"""

import copy
import hashlib
import json
import logging
import math
import subprocess
import threading
import time
import uuid
from datetime import datetime, timedelta

import autopilot as autopilot_core
import manager
import network_health
import serving_health
from stall_recovery import steps_text
from model_combinations import members, same_selection, selection_key, selection_label
from model_readiness import session_key
from serving_trust import daemon_verifying

try:  # Python 3.11+ (the app's bundled runtime); the development Python 3.9 has none
    import tomllib
except ImportError:
    tomllib = None

log = logging.getLogger('bloom.guardian')

SCOPES = ('manager', 'manual', 'schedule', 'autopilot', 'stopped')
SETTING = 'keepEarning'  # optimizer settings: {'enabled': bool, 'at', 'source'}; absent: on
KEY = 'guardian-modes-v1'  # history cache: request receipts and the logged user stop
REQUESTS_KEPT = 32
LABEL = 'Keep this Mac earning'
# True in every scope: with the Manager on, the Manager chooses (Review C2).
EXPLAIN = (
    'When the Manager is off, BloomGauge restarts or reloads the model you chose if Darkbloom '
    'stops serving it. If a pair you picked can’t load, it goes back to the model that was '
    'serving before. It never picks any other model.'
)
# The only parts of the manager's saved state the keep-warm reads for the Guardian: the
# watchdog's attempts and back-off, a restore waiting to retry, the hourly idle-reload limit.
# Never the manager's home, pins, blocked targets, excursions, pair fallback or recovery.
KEEP_KEYS = ('watchdog', 'restoreAt', 'restoreBlocker', 'idleReload')
# The coordinator verifies a new session before it routes work to it, within one 16-minute
# challenge-freshness window (darkbloom-code.md §2.3, scheduler.go:33). A restart meanwhile
# starts that over.
VERIFY_GRACE_SECONDS = 16 * 60
UPDATE_HOLD_SECONDS = 10 * 60  # Darkbloom's version changed: it updated itself and relaunched
STOP_CONFIRM_SECONDS = 10  # a stop is logged once a later control tick (15 s) still sees it
# Andrew (Sep 29, dashboard 12:49): a Mac with the Manager off gets ONE Mac notification (never
# the phone) after this update, pointing to the What's new card, since it now gets reloads
# and restarts nobody chose. Once per install and never for a new one: only a Mac the card
# itself treats as updated (whats_changed `returning`) that hasn't closed the card, with Keep
# this Mac earning on. It waits for quiet hours to end and for the Mac's notification relay
# (the Swift app) to be polling; after NOTICE_DAYS it is old news.
NOTICE_KEY = 'guardian-update-notice-v1'  # history cache: {'firstAt', 'done', 'why', 'at'}
# lib/whats-changed.ts earlierChangedId: the beta 47-48 card, whose sections a Mac that never
# closed it still sees after beta 52's (whatsChangedId is beta 52's own).
NOTICE_NOTE = 'keep-earning-2026-10'
NOTICE_KIND = 'guardianUpdate'  # native_notifications.kind (the relay ignores it)
NOTICE_DAYS = 7
NOTICE_TITLE = 'BloomGauge now keeps your model running'
NOTICE_BODY = (
    'With the Manager off, BloomGauge now reloads or restarts the model you chose if Darkbloom '
    'stops serving it. It never picks another model. See What’s new in Control → '
    'Now for more, and where to turn it off.'
)
# Model schedules (B8, not built): functions (settings, now) -> the schedule in force (a dict,
# e.g. {'name': ...}) or None. The scheduled model is kept running like a manual pick.
SCHEDULES = []
# Darkbloom's availability windows (ProviderCore/Scheduling/Schedule.swift DayOfWeek.parse).
DAYS = {
    'mon': 0, 'monday': 0, 'tue': 1, 'tuesday': 1, 'wed': 2, 'wednesday': 2,
    'thu': 3, 'thursday': 3, 'fri': 4, 'friday': 4, 'sat': 5, 'saturday': 5,
    'sun': 6, 'sunday': 6,
}  # fmt: skip
DAY_NAMES = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')

# Said when Darkbloom is online with no model loaded (pilot's card, and calm's for a 3+ list).
NOT_LOADED = (
    ' No model is loaded right now (Darkbloom unloads one after an idle spell), '
    'and Darkbloom pays the base reward only while one is loaded.'
)

TEXT = {
    'paused': 'BloomGauge has paused Darkbloom and starts it again by itself.',
    'manager': 'BloomGauge’s automatic control chooses the model and keeps it running.',
    'optimizer': 'A test plan chooses the model; its own checks keep it running.',
    'manual': 'Keeping your model %s running.',
    'schedule': 'Keeping the scheduled model %s running.',
    'off': (
        'While the Manager is off, BloomGauge doesn’t restart or reload your model when '
        'Darkbloom stops serving it.'
    ),
    'unreadable': (
        'Darkbloom’s launch settings can’t be read, so BloomGauge doesn’t know your model. '
        'It only starts Darkbloom’s background service again if a relaunch fails.'
    ),
    # Darkbloom runs a list of 3+ models itself (provider.toml, the launch agent's --model
    # picks or its advertised list: manager.many_models). Nothing is wrong; BloomGauge only
    # loads Darkbloom's launch agent again after a failed relaunch, which keeps every model.
    'many': (
        'Darkbloom runs your %d models itself. BloomGauge watches and won’t change the list.'
    ),
    # A Manual set BloomGauge started itself (owned_set, beta 59): the same list, kept running.
    # Two models: the stall ladder has their minutes (BloomGauge records ready minutes for a
    # selection of one or two models). Three or more: it has none, so it can't tell when work
    # stops; it still loads the first model again after an idle unload and restarts for a
    # failed verification.
    'set': (
        'Keeping your %d models running. If work stops with both loaded, BloomGauge restarts '
        'Darkbloom with the same list.'
    ),
    'set3': (
        'Keeping one of your %d models loaded. BloomGauge starts Darkbloom again with the same '
        'list if it stops or won’t verify; it can’t tell when work stops across this many models.'
    ),
    'autopilot': (
        'Darkbloom Autopilot is on for this Mac, so BloomGauge sends no model commands (Darkbloom '
        'won’t accept them). It only starts Darkbloom’s background service again if a relaunch fails.'
    ),
    'autopilot-off': 'Darkbloom Autopilot is on for this Mac.',
    # Darkbloom 0.9.15 Autopilot phases (AUTOPILOT_POLICY; work/reliability-research-2026-09-29/
    # AUTOPILOT-GUARDIAN.md). Enrolled in any phase, Darkbloom refuses `start --model` and
    # `switch`, so BloomGauge never sends a model change.
    'autopilot-ordinary': (
        'Darkbloom Autopilot is on in %s mode: it doesn’t change your models yet. While it’s '
        'on, Darkbloom won’t accept model changes, so BloomGauge keeps your current model '
        'working: a test request when work stops, then a restart of the same model if needed.'
    ),
    'autopilot-owns': (
        'Darkbloom Autopilot manages which models are loaded on this Mac, so BloomGauge sends no model '
        'commands. If no paid work arrives while Macs like yours get work, it sends Darkbloom a '
        'test request to get work flowing again.'
    ),
    'autopilot-paused': (
        'Darkbloom Autopilot is paused: the models stay as they are, and BloomGauge leaves them '
        'alone. It only starts Darkbloom’s background service again if a relaunch fails.'
    ),
    'autopilot-settling': (
        'Darkbloom Autopilot is changing the models on this Mac; BloomGauge waits until it '
        'finishes.'
    ),
    'stopped': (
        'Darkbloom was stopped (Darkbloom’s Pause, a stop, or Stop in BloomGauge). '
        'BloomGauge leaves it stopped until you start it.'
    ),
    # Review A1: a stop whose drain timed out (Darkbloom still runs, admission closed).
    'stuck': (
        'Darkbloom was stopped, but its drain timed out, so it is still running and isn’t '
        'accepting work. BloomGauge leaves it that way: use Stop Darkbloom in Model controls to '
        'try the stop again, or pick a model there to start it again.'
    ),
    'unavailable': (
        'Darkbloom’s availability schedule (%s) has this Mac off until %s. BloomGauge leaves '
        'it off.'
    ),
}
ACTIONS = {'idle': 'reload', 'stopped': 'start', 'stall': 'restart'}

_UNSET = object()
_latest = {}  # the latest tick's readings (Guardian.tick), for scope(settings)
_latest_lock = threading.Lock()


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def enabled(settings):
    """Keep this Mac earning is on (the default) in these optimizer settings."""
    value = settings.get(SETTING) if isinstance(settings, dict) else None
    return not (isinstance(value, dict) and value.get('enabled') is False)


def autopilot_state(raw, now=None, home=None, options=()):
    """autopilot.state() (BK Main's public-safe reader: daemon-state `autopilot_state` from
    0.9.16, else `autopilot`, `autopilot_phase`, and provider.toml when `home` is given), or a
    not-enrolled reading when it fails."""
    try:
        return autopilot_core.state(raw if isinstance(raw, dict) else {}, home, options, now=now)
    except Exception:
        log.exception('Autopilot state unavailable')
        return {'enrolled': False, 'phase': None, 'owner': None, 'commandRunning': False}


def autopilot(raw, now=None):
    """Darkbloom Autopilot holds this Mac's model selection (autopilot.blocks_models): enrolled in
    any phase, or an Autopilot command still running. No model command then: `start --model`
    rewrites an enrolled Mac's models (0.9.16) or is refused (0.9.15), `switch` is busy."""
    if not isinstance(raw, dict):
        return False
    return autopilot_core.blocks_models(autopilot_state(raw, now))


# Darkbloom 0.9.15 Autopilot (provider-swift ProviderLoop+AutopilotControl.swift:29-35 writes
# daemon-state `autopilot_phase`): who owns which models are loaded, phase by phase.
#   ordinary  shadow (an observe-only lease: Autopilot plans but changes nothing) and waiting
#             (consent, no valid lease): Darkbloom's ordinary loading and idle unloads apply
#             (modelAutopilotEnabled is false, ProviderLoop+Autopilot.swift:4-6).
#   owns      active (a live lease: Autopilot loads and unloads models).
#   frozen    paused (the owner paused Autopilot: residency is kept as it is, idle unloads off,
#             autopilotManagesResidency, ...Control.swift:12-14): left alone but for a revive.
#   settling  transitioning (a live command in flight) and recovering (an accepted command still
#             settling after the lease ended); 'unknown': enrolled, phase unreadable or new.
# Every enrolled phase refuses `darkbloom start --model` and `switch` (cli-reference.md
# "darkbloom start", "darkbloom autopilot"), so BloomGauge never sends one while enrolled.
AUTOPILOT_PHASES = ('off', 'paused', 'shadow', 'active', 'waiting', 'transitioning', 'recovering')
AUTOPILOT_POLICY = {
    'shadow': 'ordinary',
    'waiting': 'ordinary',
    'active': 'owns',
    'paused': 'frozen',
    'transitioning': 'settling',
    'recovering': 'settling',
    'unknown': 'settling',
}
# The no-work nudge under Autopilot (Guardian.unstick): after the ladder's own test request, one
# more at most every AUTOPILOT_NUDGE_GAP_SECONDS (2 an hour) while the stall lasts, where
# BloomGauge doesn't restart a running Darkbloom (Autopilot owns the models).
AUTOPILOT_NUDGE_GAP_SECONDS = 30 * 60
# Where Autopilot owns the models, a running Darkbloom is never restarted (BK Main, Oct 1
# evening): only the test request. False keeps it so; True would allow one same-model
# `darkbloom restart` through the budget there too.
AUTOPILOT_OWNS_RESTART = False
PILOT_PENDING_KIND = 'autopilot-restart'  # the optimizer's pending marker while it runs
# "Restart Darkbloom" you ask for in Why not earning? under Autopilot (StallControl.ask_restart):
# `darkbloom restart` keeps Autopilot on, so it is offered in these policies, not while Autopilot
# is moving models (settling).
USER_RESTART_POLICIES = ('ordinary', 'owns', 'frozen')
# Shadow and waiting (Guardian.keep_saved): a local reload of the saved models at most every
# RELOAD_GAP_SECONDS, not in a session's first RELOAD_SETTLE_SECONDS (its own startup preload),
# each waiting up to RELOAD_SECONDS for the load and its token.
RELOAD_GAP_SECONDS = 15 * 60
RELOAD_SETTLE_SECONDS = 5 * 60
RELOAD_SECONDS = 240


def pilot_who(user=False, verify=False, pilot=True, kind=None):
    """The restart budget's name for a `darkbloom restart` (guardian_decisions `who`): yours, the
    serving-verification one (hotfix, Oct 8, under Autopilot or not; G11 reads 'verify' in it and
    leaves it out: guardian_shadow.VERIFY_WHO_MARK), or Autopilot's no-work one."""
    if user:
        return 'stall.restart'
    if verify:
        return 'guardian.autopilot-verify' if pilot else 'guardian.verify'
    if kind == 'set':
        return 'guardian.set-stall'  # a Manual set's no-work restart (beta 59)
    return 'guardian.autopilot-stall'


class PilotDeferred(Exception):
    """The Autopilot restart didn't go out: something changed, or a gate held it."""


def pilot_loaded(raw, now):
    """manager.loaded() for the models loaded now: enrolled in Autopilot, Darkbloom advertises
    every model Autopilot selected (Darkbloom.swift:153-155) while only some are loaded."""
    raw = raw if isinstance(raw, dict) else {}
    warm = sorted({m for m in raw.get('warm_models') or [] if isinstance(m, str)})
    if not warm:
        return False
    return bool(manager.loaded({**raw, 'advertised_models': warm}, now)[0])


def set_loaded(raw, now):
    """manager.loaded() for a Manual set (beta 59): Darkbloom's state is fresh, trust online,
    admission open, and one of the models is loaded or a request is running. manager.loaded()
    reads only a 1-2 model selection; a set of 3+ has none."""
    from optimizer import drained_idle
    from provider_reporting import admission_closed

    raw = raw if isinstance(raw, dict) else {}
    warm = [m for m in raw.get('warm_models') or [] if isinstance(m, str) and m]
    written = raw.get('written_at')
    return bool(
        finite(written)
        and -5 < now - written < 15
        and not drained_idle(raw)
        and not admission_closed(raw)
        and (raw.get('trust') or {}).get('status') == 'online'
        and (warm or raw.get('inference_active') is True)
    )


SET_MIN, SET_MAX = 2, 8  # manual_selection.MAX_SET


def set_text(models):
    """The Keep this Mac earning row's sentence for a Manual set of these models."""
    return (TEXT['set'] if len(models) == 2 else TEXT['set3']) % len(models)


def recorded_set(settings):
    """The Manual set BloomGauge started (settings['manualSet'], manual_selection.admit_set):
    its models, sorted, or None (no set, or one that isn't 2 to 8 distinct models)."""
    value = settings.get('manualSet') if isinstance(settings, dict) else None
    models = value.get('models') if isinstance(value, dict) else None
    if (
        isinstance(models, list)
        and SET_MIN <= len(models) <= SET_MAX
        and all(isinstance(m, str) and m for m in models)
        and len(set(models)) == len(models)
    ):
        return sorted(models)
    return None


def pilot_live(o, raw, now, loaded=None):
    """The Autopilot ladder's gate (58): Darkbloom's own session is live and serving-capable,
    without the ladder's readiness (Optimizer.tracking), which needs BloomGauge's own pre-warm
    proof and one or two selected models. Under Autopilot neither comes reliably: BloomGauge
    sends no model commands, Autopilot advertises every model it selected, and after a
    Darkbloom self-restart an unserved session never gets the passive record (BK Main 7439efa
    needs served work), so tracking stayed "not counting" and the ladder stayed off on exactly
    the Mac that needed it. Here: tracking counts, or fresh daemon-state, this provider session
    (pid, start) verified as this Mac within 3 min, trust online, admission open, no warm-up of
    BloomGauge's own running, and the models loaded now (pilot_loaded)."""
    from optimizer_store import device_id
    from provider_reporting import admission_closed, state_fresh

    if not (loaded or pilot_loaded)(raw, now):
        return False
    try:
        if o.tracking(raw, now, cleared=False)['counting']:
            return True
    except Exception:
        log.exception('Readiness unavailable')
    if not isinstance(raw, dict) or not state_fresh(raw, now) or not device_id(raw):
        return False
    pid, started = raw.get('pid'), raw.get('started_at')
    if type(pid) is not int or pid <= 0 or not finite(started):
        return False
    if (raw.get('trust') or {}).get('status') != 'online' or admission_closed(raw):
        return False
    with o.lock:
        verified = (
            getattr(o, 'identity_ok', False) is True
            and finite(getattr(o, 'identity_at', None))
            and 0 <= now - o.identity_at < 180
            and getattr(o, 'identity_session', None) == (started, pid)
        )
        warming = (getattr(o, 'warmup', None) or {}).get('status') == 'warming'
    return verified and not warming


def backend_list(home, options, key):
    """`[backend] <key>` from provider.toml as a list (manager.toml_models' reading, for another
    key such as preload_models), or None when absent or unreadable."""
    try:
        text = manager.config_path(home, options).read_text()
    except (OSError, ValueError, AttributeError):
        return None
    section = ''
    lines = iter(text.splitlines())
    for line in lines:
        line = line.split('#', 1)[0].strip()
        if line.startswith('['):
            section = line.strip('[] ')
        elif section == 'backend' and line.split('=', 1)[0].strip() == key:
            value = line.split('=', 1)[1].strip() if '=' in line else ''
            if not value.startswith('['):
                return None
            while not value.endswith(']'):
                more = next(lines, None)
                if more is None:
                    return None
                value += ' ' + more.split('#', 1)[0].strip()
            return [m.strip().strip('"\'') for m in value[1:-1].split(',') if m.strip()]
    return None


def phase_of(st):
    """'off' when Autopilot holds nothing (autopilot.blocks_models), else its phase from an
    autopilot.state() reading, 'unknown' when it has none."""
    if not autopilot_core.blocks_models(st):
        return 'off'
    phase = st.get('phase')
    return phase if phase in AUTOPILOT_POLICY else 'unknown'


def autopilot_phase(raw, now=None):
    """Darkbloom Autopilot's phase from daemon-state (autopilot.state): 'off' when not enrolled,
    else one of AUTOPILOT_POLICY's keys ('unknown': a phase this BloomGauge doesn't know)."""
    return phase_of(autopilot_state(raw, now))


def autopilot_policy(raw_or_phase, now=None):
    """'off', 'ordinary', 'owns', 'frozen' or 'settling' (AUTOPILOT_POLICY) for daemon-state
    or a phase."""
    if isinstance(raw_or_phase, str):
        phase = raw_or_phase
    else:
        phase = autopilot_phase(raw_or_phase, now)
    return 'off' if phase == 'off' else AUTOPILOT_POLICY.get(phase, 'settling')


def own_stop(settings, started=None):
    """BloomGauge's Stop (provider-stop in the model controls) was the last provider command
    and no Darkbloom session started after it (`started`: the latest session's start, from
    daemon-state), whatever its result: a Stop whose drain timed out 'failed', yet you asked
    for a stop (Review A1)."""
    settings = settings if isinstance(settings, dict) else {}
    requests = settings.get('providerRequests') or []
    last = requests[-1] if requests and isinstance(requests[-1], dict) else {}
    result = settings.get('providerResult') or {}
    return bool(
        last.get('action') == 'provider-stop'
        and last.get('id')
        and result.get('id') == last.get('id')
        and not (finite(started) and finite(result.get('at')) and started > result['at'])
    )


def user_stopped(settings, online, disabled, was=False, started=None, stuck=False):
    """The user stopped Darkbloom and it stays stopped: nothing runs and its launch agent is
    disabled. `darkbloom stop` disables it, and Darkbloom's Pause and BloomGauge's Stop both run
    it. A relaunch that failed leaves the agent enabled (manager.unloaded: never a user's stop),
    and launchd relaunches a crash. BloomGauge's own Stop counts whatever launchctl says, and
    `disabled` None (launchctl could not tell) keeps the last answer.

    A stop whose drain timed out leaves Darkbloom running with admission closed and its launch
    agent disabled (darkbloom-code §3 B7): `stuck` (ManagerControl.stuck_owner: closed, and no
    BloomGauge command or On of yours explains it) makes that a stop too (Review A1)."""
    if online:
        return bool(stuck and (disabled is True or own_stop(settings, started)))
    if disabled is True or own_stop(settings, started):
        return True
    return bool(disabled is None and was)


# ---- Darkbloom's availability schedule (provider.toml [schedule]) ----


def _uncomment(line):
    quote = None
    for i, c in enumerate(line):
        if quote:
            quote = None if c == quote else quote
        elif c in '\'"':
            quote = c
        elif c == '#':
            return line[:i]
    return line


def _depth(text):
    depth, quote = 0, None
    for c in text:
        if quote:
            quote = None if c == quote else quote
        elif c in '\'"':
            quote = c
        elif c in '[{':
            depth += 1
        elif c in ']}':
            depth -= 1
    return depth


def _value(text, i=0):
    """One TOML value at text[i]: (value, next index). Strings, booleans, integers, arrays and
    inline tables, what Darkbloom's [schedule] holds. Raises ValueError on anything else."""
    while i < len(text) and text[i] in ' \t\n\r':
        i += 1
    if i >= len(text):
        raise ValueError('value expected')
    c = text[i]
    if c in '\'"':
        end = text.index(c, i + 1)
        return text[i + 1 : end], end + 1
    if c in '[{':
        closing, items, table = (']', [], None) if c == '[' else ('}', None, {})
        i += 1
        while True:
            while i < len(text) and text[i] in ' \t\n\r,':
                i += 1
            if i >= len(text):
                raise ValueError('unclosed')
            if text[i] == closing:
                return (items if table is None else table), i + 1
            if table is None:
                item, i = _value(text, i)
                items.append(item)
            else:
                key_end = text.index('=', i)
                key = text[i:key_end].strip().strip('\'"')
                table[key], i = _value(text, key_end + 1)
    for word, value in (('true', True), ('false', False)):
        if text.startswith(word, i):
            return value, i + len(word)
    j = i
    while j < len(text) and (text[j].isdigit() or text[j] in '+-_'):
        j += 1
    if j == i:
        raise ValueError('unsupported value')
    return int(text[i:j].replace('_', '')), j


def _schedule_table(text):
    """provider.toml's `schedule` table: tomllib when there is one, else a reader for the
    shapes Darkbloom writes ([schedule] with windows inline or as [[schedule.windows]])."""
    if tomllib is not None:
        data = tomllib.loads(text)
        return data.get('schedule') if isinstance(data, dict) else None
    table, windows, target = None, [], None
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = _uncomment(lines[i]).strip()
        i += 1
        if line.startswith('[['):
            name = line.strip('[] \t')
            target = {} if name == 'schedule.windows' else None
            if target is not None:
                windows.append(target)
            continue
        if line.startswith('['):
            if line.strip('[] \t') == 'schedule':
                table = target = table if table is not None else {}
            else:
                target = None
            continue
        if target is None or '=' not in line:
            continue
        key, _, value = line.partition('=')
        while _depth(value) > 0 and i < len(lines):
            value += ' ' + _uncomment(lines[i]).strip()
            i += 1
        target[key.strip().strip('\'"')] = _value(value)[0]
    if windows:
        table = table if table is not None else {}
        table['windows'] = list(table.get('windows') or []) + windows
    return table


def _clock_time(text):
    parts = text.split(':') if isinstance(text, str) else []
    if len(parts) != 2 or not all(p.strip().isdigit() for p in parts):
        return None
    hour, minute = int(parts[0]), int(parts[1])
    return hour * 3600 + minute * 60 if 0 <= hour <= 23 and 0 <= minute <= 59 else None


def availability(text):
    """Darkbloom's availability schedule from provider.toml text: its windows
    [(weekdays, start, end)] (seconds after midnight, Monday 0) when one is on, None when
    Darkbloom is always available: no schedule, not enabled, no valid window (as
    Schedule.from), or text this reader doesn't know (the fallback)."""
    try:
        table = _schedule_table(text or '')
    except Exception:
        return None
    if not isinstance(table, dict) or table.get('enabled') is not True:
        return None
    windows = []
    for window in table.get('windows') or []:
        if not isinstance(window, dict) or not isinstance(window.get('days'), list):
            continue
        days = {DAYS[d.lower()] for d in window['days'] if isinstance(d, str) and d.lower() in DAYS}
        start, end = _clock_time(window.get('start')), _clock_time(window.get('end'))
        if days and start is not None and end is not None:
            windows.append((frozenset(days), start, end))
    return windows or None


def available(windows, at):
    """Darkbloom serves at local time `at` under these windows (Schedule.isActive): a window
    ending at or before its start runs overnight into the next day."""
    moment = datetime.fromtimestamp(at)
    day, seconds = moment.weekday(), moment.hour * 3600 + moment.minute * 60
    for days, start, end in windows:
        if end <= start:
            if (day in days and seconds >= start) or ((day - 1) % 7 in days and seconds < end):
                return True
        elif day in days and start <= seconds < end:
            return True
    return False


def next_window(windows, at):
    """When the next window opens after `at` (local time), or None."""
    moment = datetime.fromtimestamp(at)
    midnight = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    starts = [
        midnight + timedelta(days=offset, seconds=start)
        for days, start, _ in windows
        for offset in range(8)
        if (moment.weekday() + offset) % 7 in days
    ]
    later = [s.timestamp() for s in starts if s.timestamp() > at]
    return min(later) if later else None


def describe_windows(windows):
    """'Mon,Tue 22:00-08:00' (as `darkbloom status` says it)."""
    text = lambda s: '%02d:%02d' % (s // 3600, s % 3600 // 60)
    return ' | '.join(
        '%s %s-%s' % (','.join(DAY_NAMES[d] for d in sorted(days)), text(start), text(end))
        for days, start, end in windows
    )


def unavailable(home, options, now):
    """{'until', 'windows'} while Darkbloom's availability schedule has it off now, else None
    (always available, or a provider.toml that can't be read or understood)."""
    try:
        text = manager.config_path(home, options or []).read_text()
    except (OSError, ValueError):
        return None
    windows = availability(text)
    if not windows or available(windows, now):
        return None
    return {'until': next_window(windows, now), 'windows': describe_windows(windows)}


def scheduled(settings, now):
    """The model schedule in force (SCHEDULES), or None."""
    for hook in list(SCHEDULES):
        try:
            entry = hook(settings, now)
        except Exception:
            log.exception('A model schedule hook failed')
            continue
        if entry:
            return entry
    return None


# ---- the scope ----


def decide(
    settings,
    online=True,
    disabled=None,
    selection=None,
    pilot=False,
    schedule=None,
    was_stopped=False,
    off=None,
    started=None,
    stuck=False,
    many=0,
    paused=None,
):
    """Who owns the model choice now and what the Guardian may do. Pure.

    settings: the optimizer's saved settings. online: Darkbloom runs, with fresh readings.
    disabled: launchctl reports its launch agent disabled (True/False, None: unknown). selection:
    the serving selection Darkbloom's launch settings name (Optimizer.read_options), None when
    unreadable. pilot: Darkbloom Autopilot is on (autopilot()). schedule: a model schedule in
    force (scheduled()). was_stopped: the last answer was 'stopped'. off: Darkbloom's
    availability schedule has it off now (unavailable()). started: the latest Darkbloom
    session's start (daemon-state), which ends BloomGauge's own Stop. stuck: Darkbloom runs
    with admission closed and no BloomGauge command (or On of yours) explains it
    (ManagerControl.stuck_owner): with its agent disabled or after your Stop, that is a stop
    whose drain timed out (Review A1). many: Darkbloom runs a list of that many (3+) models
    itself (Guardian.many), else 0: the Guardian watches and never keeps a model of it warm
    (a restart with --model would replace the list), and says so plainly. paused: Darkbloom
    is held on purpose (guardian_pause.PauseOnBattery.scope_input: {'reason', 'log', 'how', 'by',
    'since'}, else None): BloomGauge's own pause or a Darkbloom add-on's hold. Like a stop, it
    holds every automatic command, in the pause's own words; unlike one, it ends by itself.

    Darkbloom Autopilot always makes automatic control (the manager) step back, whatever the
    setting: no model command under Autopilot (Andrew, Sep 28; Review C). The setting decides
    only whether the Guardian keeps a Manual model running.

    Returns {'scope': one of SCOPES, 'owner': 'manager' | 'optimizer' | 'you' | 'schedule' |
    'autopilot' | None, 'selection', 'enabled': the setting, 'keepWarm': the Guardian keeps
    `selection` running (it may reload or restart it), 'repairs': it may load Darkbloom's launch
    agent again, 'autopilot', 'reason': one plain sentence}."""
    settings = settings if isinstance(settings, dict) else {}
    mode = settings.get('mode') or 'observe'
    on = enabled(settings)
    # `pilot`: Autopilot's phase (autopilot_phase) or a bool (True: enrolled, phase unknown).
    phase = (pilot if pilot in AUTOPILOT_POLICY else 'unknown') if pilot else None
    policy = AUTOPILOT_POLICY[phase] if phase else None
    base = {
        'owner': None,
        'selection': selection,
        'enabled': on,
        'keepWarm': False,
        'repairs': False,
        'autopilot': bool(pilot),
        'autopilotPhase': phase,
        'autopilotPolicy': policy,
    }
    pilot_text = None
    if policy == 'ordinary':
        pilot_text = TEXT['autopilot-ordinary'] % ('shadow' if phase == 'shadow' else 'waiting')
    elif policy:
        pilot_text = TEXT['autopilot-paused' if policy == 'frozen' else 'autopilot-' + policy]
    if off:
        until = manager.clock(off.get('until')) if finite(off.get('until')) else 'its next window'
        reason = TEXT['unavailable'] % (off.get('windows') or 'set in provider.toml', until)
        return {**base, 'scope': 'stopped', 'reason': reason, 'schedule': off}
    if paused:
        reason = paused.get('reason') or TEXT['paused']
        return {**base, 'scope': 'stopped', 'reason': reason, 'paused': dict(paused)}
    if user_stopped(settings, online, disabled, was_stopped, started, stuck):
        if online:  # running with admission closed: a stop whose drain timed out
            return {**base, 'scope': 'stopped', 'reason': TEXT['stuck'], 'stuck': True}
        return {**base, 'scope': 'stopped', 'reason': TEXT['stopped']}
    if mode != 'observe':
        if pilot:
            # Automatic control steps back for Autopilot: no model commands (DESIGN.md), with
            # the setting off too. Loading Darkbloom's launch agent again after a failed
            # relaunch stays (the manager's own repair, H2).
            return {**base, 'scope': 'autopilot', 'owner': 'autopilot', 'repairs': True,
                    'reason': pilot_text}  # fmt: skip
        legacy = mode != 'demand' or not manager.enabled(settings.get('demandPolicy'))
        return {**base, 'scope': 'manager', 'owner': 'optimizer' if legacy else 'manager',
                'reason': TEXT['optimizer' if legacy else 'manager']}  # fmt: skip
    if pilot:
        return {**base, 'scope': 'autopilot', 'owner': 'autopilot', 'repairs': on,
                'reason': pilot_text if on else TEXT['autopilot-off']}  # fmt: skip
    name = 'schedule' if schedule else 'manual'
    owner = 'schedule' if schedule else 'you'
    if not on:
        return {**base, 'scope': name, 'owner': owner, 'reason': TEXT['off']}
    if many:
        # Darkbloom's own list of 3+ models: the launch agent only (MULTIMODEL-KEEP-EARNING.md).
        return {**base, 'scope': name, 'owner': owner, 'repairs': True, 'many': many,
                'reason': TEXT['many'] % many}  # fmt: skip
    if not selection:
        return {**base, 'scope': name, 'owner': owner, 'repairs': True,
                'reason': TEXT['unreadable']}  # fmt: skip
    return {**base, 'scope': name, 'owner': owner, 'keepWarm': True, 'repairs': True,
            'reason': manager.readable(TEXT[name] % selection)}  # fmt: skip


def scope(
    settings,
    online=_UNSET,
    disabled=_UNSET,
    selection=_UNSET,
    pilot=_UNSET,
    schedule=_UNSET,
    was_stopped=_UNSET,
    off=_UNSET,
    started=_UNSET,
    stuck=_UNSET,
    many=_UNSET,
    paused=_UNSET,
):
    """The Guardian scope for these optimizer settings: decide()'s dict, with 'scope' one of
    SCOPES. Read only. Readings left out come from the Guardian's latest control tick, so the
    health ledger (G3) can call scope(settings) with a copy of the saved settings; before any
    tick Darkbloom counts as running, always available and without Autopilot."""
    with _latest_lock:
        seen = dict(_latest)
    pick = lambda value, key, default: seen.get(key, default) if value is _UNSET else value
    return decide(
        settings,
        pick(online, 'online', True),
        pick(disabled, 'disabled', None),
        pick(selection, 'selection', None),
        pick(pilot, 'pilot', False),
        scheduled(settings, time.time()) if schedule is _UNSET else schedule,
        pick(was_stopped, 'stopped', False),
        pick(off, 'off', None),
        pick(started, 'started', None),
        pick(stuck, 'stuck', False),
        pick(many, 'many', 0),
        pick(paused, 'paused', None),
    )


def latest_inputs():
    """A copy of the latest control tick's readings (Guardian.tick): online, disabled (launchctl:
    True/False, None unknown), selection, pilot, stopped, off, started, stuck, many. Read only,
    for the shadow loop (G11); {} before the first tick."""
    with _latest_lock:
        return copy.deepcopy(_latest)


def holds(scope, kind):
    """The per-scope rule for automatic provider commands (the shared restart budget, G4, at
    integration): True when a command of `kind` must not run now. `scope`: a scope() dict or
    its name. `kind`: 'voluntary' (a switch, an excursion, a pair return: the manager only),
    'recovery' (restoring, restarting or reloading the owner's model: the manager, and Keep
    this Mac earning in the manual and schedule scopes) or 'repair' (loading Darkbloom's launch
    agent again: no model command). A stop (or an off-hour of Darkbloom's schedule) holds
    everything; Autopilot every model command. An unknown scope holds nothing."""
    name = scope.get('scope') if isinstance(scope, dict) else scope
    if name == 'stopped':
        return True
    if kind == 'repair':
        return False
    if name == 'autopilot':
        return True
    if kind == 'voluntary':
        return name != 'manager'
    return bool(
        isinstance(scope, dict) and name in ('manual', 'schedule') and not scope.get('keepWarm')
    )


def budget(o, who, target, raw, purpose):
    """The shared restart budget (guardian_budget, through Optimizer.guardian_check): its reason
    to wait, or None. Permissive without it or when it fails; the floor stays the stall
    ladder's own limit (3 restarts a day, an hour apart) and the watchdog's back-off. This is
    the keep-warm's one budget check before dispatch (ManagerControl.dispatch); the restore
    records the restart just before its command (ManagerControl.restore)."""
    check = getattr(o, 'guardian_check', None)
    if not callable(check):
        return None
    try:
        refused = check(
            who,
            'recovery',
            'Keep this Mac earning: %s.' % purpose,
            target=target,
            raw=raw,
            # Starting a provider BloomGauge's own command left stopped is a 'start': no hold
            # for a Darkbloom outage (a stopped process can't reconnect; Review A2).
            action='start' if purpose == 'stopped' else 'restart',
            # A keep-warm restart repairs a provider that is down or dark, as the manager's own
            # restores do; a stall restart (no paid work reaches a warm Mac) counts against the
            # same caps with no pass past the hourly one (BK Main, Sep 29: G4's original rule).
            down=purpose != 'stall',
        )
    except Exception:
        log.exception('The restart budget is unavailable to Keep this Mac earning')
        return None
    return refused if isinstance(refused, str) and refused else None


def rotation(o, now=None):
    """Models held at once (model_slots.ModelSlots.rotation, through the optimizer): {'slots',
    'selected'} while Darkbloom holds fewer of the selected models than there are, so they take
    turns; None otherwise, under Darkbloom Autopilot, or without the setting."""
    slots = getattr(o, 'model_slots', None)
    if slots is None:
        return None
    try:
        return slots.rotation(now)
    except Exception:
        log.exception('Models held at once unavailable for the card')
        return None


def owner_words(s, model=None):
    """'your model gpt-oss-20b (Manual)' for the activity log."""
    label = selection_label(model or s.get('selection'))
    if s.get('owner') == 'schedule':
        return 'the scheduled model %s (Schedule)' % label
    if s.get('owner') == 'autopilot':
        return 'Darkbloom Autopilot’s models (Autopilot)'
    if s.get('owner') in ('manager', 'optimizer'):  # the serving-verification restart (Oct 8)
        return 'the model %s (Manager)' % label
    if s.get('many'):  # Darkbloom's own list of 3+ models, not one model of it
        return 'your %d models (Manual)' % s['many']
    return 'your model %s (Manual)' % label


class Guardian:
    """Optimizer.guardian: decides the scope every control tick (Optimizer._tick) and keeps the
    owner's model running in the manual and schedule scopes; the Optimizer card shows its
    setting (OptimizerControl 'keepEarning'); the manager's restore worker asks applies()."""

    def __init__(self, optimizer):
        self.o = optimizer
        saved = optimizer.h.cache(KEY)
        saved = saved if isinstance(saved, dict) else {}
        requests = saved.get('requests') if isinstance(saved.get('requests'), list) else []
        stopped = saved.get('stopped')
        requests = [r for r in requests if isinstance(r, dict) and r.get('id')]
        self.memory = {
            'requests': requests[-REQUESTS_KEPT:],
            'stopped': stopped if isinstance(stopped, dict) else None,
        }
        self.current = None  # the latest decide(), with 'at'
        self.last = None  # the latest action: {'at', 'action', 'scope', 'model', 'detail'}
        self.stop_seen = None  # when a stop was first seen (logged on a later tick)
        self.version = None  # (Darkbloom's version, when it changed; None: as first seen)
        self.notice = None  # the one notification after the update (NOTICE_KEY), once read
        self.reload_at = None  # the last local reload of the saved models under Autopilot
        self.set_said = None  # the status line keep_set last wrote (cleared when it no longer holds)

    def save(self):
        """Caller holds the optimizer's lock."""
        self.o.h.cache(KEY, copy.deepcopy(self.memory))

    # ---- the control tick ----

    def tick(self, now, settings, live, raw, watch_manual=False):
        """Optimizer._tick, just before its Manual-mode return. True: the Guardian owned this
        tick and nothing after it may run (keep-warm in Manual; automatic control stepping back
        for a stop or Autopilot). False: the tick goes on exactly as before."""
        o = self.o
        live = live if isinstance(live, dict) else {}
        raw = raw if isinstance(raw, dict) else {}
        if not live.get('provider'):
            # No provider reading yet (the first ticks after BloomGauge opens): nothing to
            # decide, and scope() keeps its before-any-tick answer. Deciding now read Darkbloom
            # as offline with no session start, so an old Stop of yours counted (own_stop) and the
            # first verdict said 'paused' while Darkbloom was earning (Oct 1 14:08:38).
            return False
        online = bool((live.get('provider') or {}).get('online'))
        mode = settings.get('mode') or 'observe'
        pending = bool(settings.get('pending'))
        # Manual with nothing queued: a queued pick, or the 10 minutes after one completed
        # (the optimizer's watch for a failed load), belong to that pick.
        own = mode == 'observe' and not settings.get('requestedModel') and not watch_manual
        # Darkbloom runs with admission closed and no BloomGauge command (or On of yours)
        # explains it: a stop whose drain timed out, if its launch agent is disabled (Review A1).
        mc = o.manager
        stuck = bool(online and not pending and mc.stuck_owner(raw) is not False)
        # launchctl only while Darkbloom isn't running (or is stuck like that): a user's stop
        # leaves its launch agent disabled. Not while BloomGauge's own command runs: its restart
        # leaves Darkbloom stopped and disabled for a moment, which is never your stop (A11).
        disabled = None
        if not pending and (not online or stuck):
            disabled = o.service_disabled()
        try:
            selection, options, environment = o.read_options()
        except Exception:
            selection, options, environment = None, [], {}  # the owner's model is unknown
        many = self.model_list(selection, options, raw) if mode == 'observe' else 0
        off = unavailable(o.home, options, now)
        reader = getattr(o, 'autopilot_state', None)
        try:
            st = reader(raw, options, now) if callable(reader) else autopilot_state(raw, now)
        except Exception:
            log.exception('Autopilot state unavailable to Keep this Mac earning')
            st = autopilot_state(raw, now)
        phase = phase_of(st)
        with o.lock:
            was = bool(self.memory.get('stopped')) or self.stop_seen is not None
        paused = None
        pausing = getattr(o, 'pause_on_battery', None)
        if pausing is not None:
            try:
                paused = pausing.scope_input(now)
            except Exception:
                log.exception('Pause on battery unavailable to Keep this Mac earning')
        s = decide(
            settings,
            online,
            disabled,
            selection if mode == 'observe' else None,
            phase if phase != 'off' else False,
            scheduled(settings, now),
            was,
            off,
            raw.get('started_at'),
            stuck,
            many,
            paused,
        )
        if s.get('stuck') and mc.stop_finishing(raw, now):
            s = {**s, 'reason': TEXT['stopped']}  # your Stop's last state, not a stuck drain
        if mode == 'observe' and s['scope'] == 'manual' and s['enabled']:
            # A Manual set BloomGauge started (beta 59): kept running with a plain restart.
            try:
                owned = self.owned_set(settings, raw, options, now)
            except Exception:
                log.exception('Manual set check failed')
                owned = None
            if owned:
                s = {**s, 'set': owned, 'reason': set_text(owned)}
        with _latest_lock:
            _latest.update(
                online=online,
                disabled=disabled,
                selection=selection,
                pilot=s['autopilotPhase'] or False,
                stopped=s['scope'] == 'stopped' and not off and not paused,
                paused=paused,
                off=off,
                started=raw.get('started_at'),
                stuck=stuck,
                many=many,
            )
        if not pending:
            self.stops(now, settings, live, raw, s)
        self.watch_version(raw, now)
        with o.lock:
            self.current = {**s, 'at': now}
        if pending or settings.get('requestedModel'):
            return False
        if online and s['scope'] != 'stopped':
            # Serving verification (hotfix, Oct 8): ahead of everything else this tick, in every
            # mode, and never behind the ladder's readiness gates (verify).
            try:
                if self.verify(now, settings, live, raw, s):
                    return True  # its restart is under way (the worker slot's pending marker)
            except Exception:
                log.exception('Serving verification restart failed')  # an extra; never fatal
        if s['scope'] == 'autopilot' and mode != 'observe':
            # Automatic control steps back for Autopilot whatever the setting (Review C).
            return self.pilot(now, settings, live, raw, s, online)
        if not s['enabled']:
            return False
        if s['scope'] == 'stopped':
            if mode != 'observe' and not s.get('schedule'):
                # A user's stop: automatic control already leaves it alone (manager.stopped,
                # and manager.stuck for one whose drain timed out).
                return False
            # It stays off: nothing automatic, the manager included (it would restore a
            # provider that Darkbloom's availability schedule runs drained). The dark clock
            # starts again after it, as the manager's own stopped() does.
            mc.dark_since = mc.dark_text = mc.offline_since = None
            if s.get('stuck'):
                return mc.stuck(now, live, raw)  # says so, and tells you once
            with o.lock:
                if mode != 'observe':
                    o.status = 'waiting'
                o.detail = s['reason']
            return True
        if s['scope'] == 'autopilot' and own:
            return self.pilot(now, settings, live, raw, s, online)
        if s['scope'] in ('manual', 'schedule') and own:
            return self.keep(now, settings, live, raw, s, online, options, environment)
        return False

    def model_list(self, selection, options, raw):
        """How many models Darkbloom runs as a list of its own when that is 3 or more, else 0
        (manager.many_models): provider.toml's enabled_models, else the launch agent's --model
        picks. Daemon-state's advertised list counts only while the launch settings name no
        selection; a 1-2 model selection Darkbloom hasn't followed yet is keep()'s to hold."""
        o = self.o
        args = options
        # No selection: the launch agent's 3+ --model picks with no 1-2 model provider.toml list
        # to stand for them (read_options takes that list instead since BK Main's 9f82d8b), so
        # the launch agent's own picks count.
        if not selection:
            try:
                args = o.read_agent().get('ProgramArguments')
            except Exception:
                args = options
        try:
            advertised = None if selection else raw.get('advertised_models')
            downloaded = manager.downloaded_models(o, raw)  # only downloaded models count
            return manager.many_models(o.home, args, advertised, downloaded)
        except Exception:
            return 0

    def calm(self, text, raw, count=None):
        """Darkbloom runs its own list of 3+ models: `text` is the status, and nothing is wrong,
        so the card shows no "Working on it" (its attention is the manager's dark_text), except
        that it says so when no model is loaded (base reward only while one is: BK Guardian).
        `count`: found only now (keep's hold)."""
        o, mc = self.o, self.o.manager
        if not (raw or {}).get('warm_models'):
            text += NOT_LOADED
        with o.lock:
            o.detail = text
            mc.dark_text = None
            # The card's sentence: the list (found now by keep's hold: `count`), and whether a
            # model is loaded.
            self.current = {**(self.current or {}), 'reason': text}
            if count:
                # keep's hold: the Guardian keeps no model of the list warm, and the card says
                # so (a list counted as written, models still downloading: B52)
                self.current.update(many=count, keepWarm=False)

    def keep(self, now, settings, live, raw, s, online, options, environment):
        """Manual or schedule: keep the owner's selection running with the manager's own
        keep-warm and restore (ManagerControl.tick, scoped to the selection), and once it
        serves, the stall ladder (StallControl.tick, which never escapes to another model)."""
        o, mc = self.o, self.o.manager
        account, device = live.get('account', ''), live.get('device', '')
        if not raw or not account or not device:
            return True  # waiting for complete readings; Manual has nothing else to run
        if s.get('set'):
            try:
                ready, failed = manager.loaded(raw, now)
                mc.pick_settled(s['selection'], raw, ready and not failed, now)
            except Exception:
                log.exception('Could not close a pick that loaded')  # an extra; never fatal
            return self.keep_set(now, settings, live, raw, s, online)
        selection = s['selection']
        if not s['keepWarm']:
            if not online:
                self.repair(now, live, s)  # the owner's model is unknown: the launch agent only
            elif s.get('many'):
                self.calm(s['reason'], raw)
            return True
        downloaded = manager.downloaded_models(o, raw, now)
        # A list counts as written here too (models still downloading stay in it): a restart
        # could replace it (manager.many_models for_commands).
        held = manager.many_models(o.home, options, None, downloaded, for_commands=True)
        if held or (
            online and not same_selection(raw, selection) and not manager.provider_busy(raw)
        ):
            # Darkbloom serves something its launch settings don't name (provider.toml lists
            # 3+ models, or it hasn't followed them yet): a restart would replace that choice.
            # (decide() already holds a list it saw; this catches one that changed meanwhile.)
            if not online:
                self.repair(now, live, s)  # no model command: the launch agent only
                return True
            advertised, least = raw.get('advertised_models'), 2 if held else 3
            # What it runs: the downloaded models (two or more of a list it holds), else the list
            many = manager.many_models(o.home, options, advertised, downloaded, least=least) or held
            if many:  # Darkbloom's own list (provider.toml, or what it advertises): say so
                self.calm(TEXT['many'] % many, raw, many)
                return True
            text = manager.readable(
                'Darkbloom serves %s while its launch settings name %s. BloomGauge waits until '
                'they agree; it never changes your model choice.'
                % (selection_key(raw.get('advertised_models')) or 'no model', selection)
            )
            with o.lock:
                o.detail = mc.dark_text = text
            return True
        if o.warmup_worker and o.warmup_worker.is_alive():
            return True  # a warm-up is checking this session (tick_prewarm)
        m = settings.get('manager') or {}
        guarded = {
            **settings,
            'account': account,
            'device': device,
            'manager': {k: copy.deepcopy(m[k]) for k in KEEP_KEYS if k in m},
        }
        with o.lock:
            before = copy.deepcopy(o.state.get('pending'))
        bootstrap = getattr(mc, 'bootstrap_at', None)
        mc.scope = {'scope': s['scope'], 'owner': s['owner'], 'selection': selection}
        try:
            ready, failed = manager.loaded(raw, now)
            if failed and mc.loaded_since_error(guarded, raw):
                failed = False  # an old error: the model loaded and served after it (B21)
            mc.pick_settled(selection, raw, ready and not failed, now)  # a pick on file is over
            if ready and not failed:
                self.settled()
                # Ready in this session: an idle unload later is resting, even with nothing
                # served (the manager's warm_session; its own tick sets it under the manager).
                mc.warm_session = manager.session_key(raw)
                mc.dark_since = mc.dark_text = mc.offline_since = None
                mc.unloaded_since = mc.bootstrap_at = None
                mc.running_again()
                try:
                    o.stall.tick(
                        now, guarded, live, raw, selection, options, environment, scope=mc.scope
                    )
                except Exception:
                    # The ladder is an extra; a failure there never stops the keep-warm.
                    log.exception('Stall recovery failed under Keep this Mac earning')
            else:
                mc.tick(now, guarded, live, raw, selection, options, environment)
        finally:
            mc.scope = None
        self.journal(now, live, s, before, bootstrap)
        return True

    def verify(self, now, settings, live, raw, s):
        """Serving verification (hotfix, Oct 8): Darkbloom hasn't verified this Mac's session for
        15 min, so it gets no work (StallControl.verify_check: its /v1/stats row, daemon-state,
        this Mac's paid minutes, the serving-now hold, your stop and this setting; nothing of the
        ladder's readiness, which stays "not counting" after Darkbloom restarts itself). One
        `darkbloom restart` (pilot_restart, verify: no --model, the same launch settings and
        models) through the restart budget and its gates, in every mode: the Manager's and Manual
        (whose own restart path, a switch or restore with --model, sits behind the readiness
        gates), and Darkbloom Autopilot, where it is the one restart Darkbloom accepts (active and
        paused too, as the restart you ask for; not while Autopilot is moving models). It runs
        from BloomGauge, in your login session, so Darkbloom's launch agent starts again in your
        launchd GUI domain (gui/<uid>): the cure for an App Attest check that ran outside it.
        Its give-up notice once the episode's restarts are spent (verify_notice). True while its
        restart is under way."""
        o = self.o
        stall = getattr(o, 'stall', None)
        account, device = live.get('account', ''), live.get('device', '')
        if stall is None or not account or not device:
            return False
        policy = s.get('autopilotPolicy')
        if policy and policy not in USER_RESTART_POLICIES:
            return False  # Autopilot is moving models: Darkbloom refuses work meanwhile anyway
        if settings.get('mode') == 'demand' and (settings.get('manager') or {}).get('takeover'):
            return False  # the Manager's takeover is about to start the models that will serve
        result = stall.verify_result(account, device, raw, now)
        if not result:
            # Verified again (or no longer due): drop this check's held line, which in Manual
            # nothing else replaces (the ladder's own tick sets the card only under the Manager).
            with stall.lock:
                held = stall.status or {}
                if held.get('held') and held.get('trigger') == 'verify':
                    stall.status, stall.status_at = {'status': 'inactive'}, now
            return False
        if result['step'] != 'restart':
            stall.verify_notice(account, device, result, now)
            return False
        self.pilot_restart(now, settings, live, raw, s, {
            **result, 'keepsModel': True, 'autopilot': s.get('autopilotPhase'),
        }, verify=True)  # fmt: skip
        with o.lock:
            return (o.state.get('pending') or {}).get('kind') == PILOT_PENDING_KIND

    def verify_unsafe(self, raw, s):
        """Why the serving-verification restart could bring back other models than the ones
        loaded now, or None. Under Autopilot restart_unsafe; otherwise Darkbloom's launch
        settings (Optimizer.read_options: the launch agent's --model picks or provider.toml) must
        name exactly the 1-2 models loaded now, which `darkbloom restart` then starts again."""
        if s.get('autopilotPolicy'):
            return self.restart_unsafe(raw)
        if s.get('set'):
            return self.set_restart_unsafe(raw, s['set'])
        warm = sorted(set(m for m in raw.get('warm_models') or [] if isinstance(m, str)))
        if not 1 <= len(warm) <= 2:
            return 'more than two models are loaded'
        if s.get('many'):
            return 'Darkbloom runs your list of %d models' % s['many']
        try:
            selection = self.o.read_options()[0]
        except Exception:
            return 'Darkbloom’s launch settings can’t be read'
        named = sorted(set(members(selection) or []))
        if named != warm:
            return 'Darkbloom’s launch settings name %s, not the loaded %s' % (
                ', '.join(named) or 'no model',
                ', '.join(warm),
            )
        return None

    def pilot(self, now, settings, live, raw, s, online):
        """Darkbloom Autopilot is enrolled: no model command at all (Darkbloom refuses `start
        --model` and `switch` in every phase), and automatic control steps back. The repairs:
        Darkbloom's launch agent, enabled but not loaded after a failed relaunch, is loaded again
        (manager.unloaded, BK Main's H2), and no paid work while Macs like this one get it gets
        a test request, then where Autopilot doesn't own the models (shadow, waiting) a restart
        of the same models (unstick). Autopilot changing models (transitioning, recovering) is
        waited out."""
        o = self.o
        if not online and live.get('account'):
            if self.repair(now, live, s):
                return True
        text = s['reason']
        if online and not raw.get('warm_models') and s.get('autopilotPolicy') != 'settling':
            text += (
                ' Autopilot has no model loaded right now, and Darkbloom pays the base reward '
                'only while one is loaded.'
                if s.get('autopilotPolicy') in ('owns', 'frozen')
                else NOT_LOADED
            )
        if online and s.get('autopilotPolicy') == 'ordinary' and not raw.get('warm_models'):
            try:
                said = self.keep_saved(now, settings, live, raw, s)
            except Exception:
                log.exception('Reload under Autopilot (shadow) failed')
                said = None
            if said:
                text = said
        if online:
            try:
                said = self.unstick(now, settings, live, raw, s)
            except Exception:
                log.exception('No-work recovery under Autopilot failed')  # an extra; never fatal
                said = None
            if said:
                text = said
        with o.lock:
            if (settings.get('mode') or 'observe') != 'observe':
                o.status = 'waiting'
            o.detail = text
        return True

    # ---- shadow, waiting: Darkbloom's ordinary idle unload, its saved models loaded again ----

    def keep_saved(self, now, settings, live, raw, s):
        """Autopilot in shadow or waiting changes nothing, so Darkbloom's idle policy unloads as
        before (ProviderLoop+IdleTimeout.swift:36-39) and the Mac then earns no base reward.
        With nothing loaded at all, one local request (the stall ladder's local warm-up,
        prewarm.prewarm through Darkbloom's authenticated local endpoint, which loads a selected
        cold model in any phase: LocalEndpoint.swift:113-118) loads the saved selection
        (`[backend] enabled_models`, 1-2 models) again: no CLI, no --model, nothing evicted. Not
        when you chose Darkbloom's "free when idle" policy, while it updates, verifies or drains,
        or within RELOAD_GAP_SECONDS of the last try. Returns the status line, or None."""
        o = self.o
        stall = getattr(o, 'stall', None)
        account, device = live.get('account', ''), live.get('device', '')
        if stall is None or not account or not device or not s.get('repairs'):
            return None
        if s.get('autopilotPolicy') != 'ordinary' or autopilot_policy(raw, now) != 'ordinary':
            return None  # Autopilot owns, keeps or is changing the models
        if raw.get('warm_models') or settings.get('pending') or settings.get('requestedModel'):
            return None  # something is loaded: a local request could evict it
        try:
            options = o.read_options()[1]
        except Exception:
            return None
        saved = manager.toml_models(o.home, options) or []
        saved = sorted(dict.fromkeys(m for m in saved if isinstance(m, str) and m))
        advertised = set(raw.get('advertised_models') or [])
        if not 1 <= len(saved) <= 2 or (advertised and not set(saved) <= advertised):
            return None
        if manager.idle_unload_chosen(o.home, options):
            return None  # your choice: Darkbloom frees the memory when idle
        started = raw.get('started_at')
        written = raw.get('written_at')
        if (
            not (finite(written) and -5 < now - written < 15)
            or (raw.get('trust') or {}).get('status') != 'online'
            or manager.closed(raw)
            or raw.get('inference_active') is True
            or raw.get('load_transition_active') is True
            or daemon_verifying(raw)
            or not (finite(started) and now - started >= RELOAD_SETTLE_SECONDS)
        ):
            return None
        updating = getattr(o, 'darkbloom_updating', None)
        updating = updating(now) if callable(updating) else None
        if isinstance(updating, str) and updating:
            return None
        with o.lock:
            last = self.reload_at
            if finite(last) and 0 <= now - last < RELOAD_GAP_SECONDS:
                return None
            if (
                o.state.get('pending')
                or (o.worker and o.worker.is_alive())
                or (o.warmup_worker and o.warmup_worker.is_alive())
                or o.command_lock.locked()
                or o.stop.is_set()
            ):
                return None
            self.reload_at = now
            target = saved[0]
            why = (
                'Darkbloom unloaded %s while idle (Autopilot is in %s mode and changes nothing '
                'yet). Loading it again with one local request, so the base reward continues.'
                % (target, s.get('autopilotPhase'))
            )
            o.worker = threading.Thread(
                target=self.run_keep_saved,
                args=(target, session_key(raw), options, account, device, s, now, time.time()),
                daemon=False,
            )
            o.worker.start()
        return manager.readable(why)

    def run_keep_saved(self, target, key, options, account, device, s, at, sent):
        """Worker: the local request under the command lock, after the same checks again."""
        o = self.o
        detail = None
        try:
            with o.command_lock:
                raw = o.read_state()
                if (
                    o.stop.is_set()
                    or session_key(raw) != key
                    or autopilot_policy(raw, at + max(0.0, time.time() - sent))
                    != ('off' if s.get('set') else 'ordinary')
                    or raw.get('warm_models')
                    or raw.get('inference_active') is True
                ):
                    return
                via = 'a local request'
                try:
                    o.stall.local(o.home, raw, options, target, timeout=RELOAD_SECONDS)
                except Exception as error:
                    # No local endpoint: the test request through Darkbloom (the stall ladder's
                    # key path) loads a cold model as well in shadow and waiting.
                    key = o.stall.keychain() if getattr(error, 'code', None) == (
                        'endpoint-configuration') else None  # fmt: skip
                    if not key:
                        raise
                    outcome = o.stall.route(target, key)
                    if not outcome.get('ok'):
                        raise PilotDeferred(outcome.get('code') or 'not served') from None
                    via = 'a test request through Darkbloom'
                detail = 'Loaded %s again with %s (%s).' % (
                    target,
                    via,
                    'your Manual set' if s.get('set') else 'Autopilot %s' % s.get('autopilotPhase'),
                )
        except Exception as error:
            code = getattr(error, 'code', None) or (
                str(error) if isinstance(error, PilotDeferred) else None
            )
            detail = 'Could not load %s again%s.' % (
                target,
                ' (%s)' % code if isinstance(code, str) and code else '',
            )
            log.info('Reload under Autopilot (shadow) failed', exc_info=True)
        if detail:
            self.acted(at + max(0.0, time.time() - sent), {'account': account, 'device': device},
                       s, 'reload', target, detail)  # fmt: skip

    def reload_set(self, now, settings, live, raw, s):
        """keep_saved() for a Manual set (beta 59): Darkbloom's idle unload left nothing loaded
        (the Mac then earns no base reward), so one local request loads the set's first model
        again (no CLI, no --model, nothing evicted; the other models load on demand). Not when
        you chose Darkbloom's "free when idle" policy, while it updates, verifies or drains, in a
        session's first RELOAD_SETTLE_SECONDS, or within RELOAD_GAP_SECONDS of the last try.
        Returns the status line, or None."""
        o = self.o
        stall = getattr(o, 'stall', None)
        account, device = live.get('account', ''), live.get('device', '')
        models = s.get('set')
        if stall is None or not account or not device or not models:
            return None
        if raw.get('warm_models') or settings.get('pending') or settings.get('requestedModel'):
            return None  # something is loaded: a local request could evict it
        args = self.launch_args(None)
        if self.launch_list(None) != sorted(models) or manager.idle_unload_chosen(o.home, args):
            return None  # not the set's list, or your choice: Darkbloom frees the memory when idle
        started = raw.get('started_at')
        written = raw.get('written_at')
        if (
            not (finite(written) and -5 < now - written < 15)
            or (raw.get('trust') or {}).get('status') != 'online'
            or manager.closed(raw)
            or raw.get('inference_active') is True
            or raw.get('load_transition_active') is True
            or daemon_verifying(raw)
            or not (finite(started) and now - started >= RELOAD_SETTLE_SECONDS)
        ):
            return None
        updating = getattr(o, 'darkbloom_updating', None)
        updating = updating(now) if callable(updating) else None
        if isinstance(updating, str) and updating:
            return None
        with o.lock:
            last = self.reload_at
            if finite(last) and 0 <= now - last < RELOAD_GAP_SECONDS:
                return None
            if (
                o.state.get('pending')
                or (o.worker and o.worker.is_alive())
                or (o.warmup_worker and o.warmup_worker.is_alive())
                or o.command_lock.locked()
                or o.stop.is_set()
            ):
                return None
            order = [m for m in (settings.get('manualSet') or {}).get('models') or [] if m in models]
            failure = raw.get('last_model_load_error') or {}
            fits = getattr(o, 'guardian_doesnt_fit', None)
            target = next(
                (
                    m
                    for m in order or models
                    if not (
                        failure.get('model') == m
                        and finite(failure.get('at'))
                        and failure['at'] >= (started or 0)
                    )
                    and not (callable(fits) and fits(m, now))
                ),
                None,
            )  # the user's first model that has not failed to load or been refused for memory
            if target is None:
                return None
            self.reload_at = now
            why = (
                'Darkbloom unloaded your models while idle. Loading %s again with one local '
                'request, so the base reward continues.' % target
            )
            o.worker = threading.Thread(
                target=self.run_keep_saved,
                args=(target, session_key(raw), args, account, device, s, now, time.time()),
                daemon=False,
            )
            o.worker.start()
        return manager.readable(why)

    # ---- no paid work under Autopilot: a test request, then (shadow, waiting) a restart ----

    def unstick(self, now, settings, live, raw, s):
        """The stall ladder's evidence (StallControl.evaluate: this Mac's own work, Macs like it
        on the same model, cell then chip then network, its session) under Autopilot, with
        Autopilot-safe steps only. Returns the status line while it acts or waits, else None.

        settling (transitioning, recovering, unknown): wait; Darkbloom refuses work meanwhile.
        A 'probe': the test request routed to this Mac (StallControl.start_nudge, its stored
        API key), at most one per AUTOPILOT_NUDGE_GAP_SECONDS. A 'restart': in shadow or waiting
        one `darkbloom restart` (same launch settings, never --model) through the restart
        budget, when it would load the models loaded now (restart_unsafe); where Autopilot owns
        the models (active, paused) another test request instead (AUTOPILOT_OWNS_RESTART).
        Never another model: an 'escape' becomes a hold."""
        o = self.o
        stall = getattr(o, 'stall', None)
        account, device = live.get('account', ''), live.get('device', '')
        policy = s.get('autopilotPolicy')
        if stall is None or not account or not device or not s.get('repairs') or not policy:
            return None
        quiet = stall.mode_quiet(settings, s, now)  # read every tick: it follows the mode
        warm_key = selection_key(sorted({m for m in raw.get('warm_models') or [] if isinstance(m, str)}))
        asked = stall.asked_for(now, warm_key) if warm_key else None
        if asked and policy in USER_RESTART_POLICIES and pilot_loaded(raw, now):
            # You asked for it in Why not earning? (StallControl.ask_restart): the same
            # `darkbloom restart`, which keeps Autopilot on, also while it is active or paused.
            from stall_control import USER_RESTART_REASON

            return self.pilot_restart(now, settings, live, raw, s, {
                'step': 'restart', 'status': 'stalled', 'trigger': 'user', 'model': warm_key,
                'reason': USER_RESTART_REASON, 'episodeStart': asked['at'],
            }, user=True)  # fmt: skip
        if policy in ('settling', 'frozen'):
            # Changing models (Darkbloom refuses work meanwhile), or paused by you: wait.
            self.pilot_status(now, {'status': 'inactive', 'reason': s['reason']})
            return s['reason']
        if quiet:
            # Two minutes after a mode change (Autopilot on or off, a Manual pick): what it started
            # settles first (BK Guardian's catch 6); the restart you ask for above isn't held.
            self.pilot_status(now, {'status': 'inactive', 'quiet': True})
            return None
        if (
            settings.get('pending')
            or settings.get('requestedModel')
            or not pilot_live(o, raw, now)
        ):
            self.pilot_status(now, {'status': 'inactive'})
            return None
        result = stall.evaluate(account, device, raw, now)
        result = network_health.stall_wait(result, getattr(o, 'network_health', None), now)
        # OpenRouter steering requests away from this model: wait too (serving_health.py).
        result = serving_health.stall_wait(
            result,
            getattr(o, 'serving_health', None),
            now,
            holds_escape=True,  # never another model under Autopilot: its escape is a hold
            catalog=getattr(o, 'catalog', None),
        )
        if result.get('servingHealth'):
            try:
                stall.serving_notice(account, device, result, now)
            except Exception:
                log.exception('Serving health notice failed')
        result = {**result, 'keepsModel': True, 'autopilot': s.get('autopilotPhase')}
        step = result.get('step')
        # The test request goes to a loaded model: Darkbloom refuses a cold one while Autopilot
        # owns the models (InferenceHandler.swift:495-500).
        warm = [m for m in raw.get('warm_models') or [] if isinstance(m, str)]
        model = result.get('model')
        if not model or not set(members(model)) <= set(warm):
            model = sorted(warm)[0]
        restart = step == 'restart' and (policy == 'ordinary' or AUTOPILOT_OWNS_RESTART)
        if step == 'escape' or (step == 'hold' and policy == 'owns'):
            # Never another model. Where Autopilot owns them it decides: no hold notice. In
            # shadow or waiting, after a test request or restart, the ladder's hold (as
            # Keep this Mac earning's own scope does).
            taken = result.get('taken') or []
            if policy == 'ordinary' and taken:
                result = {**result, 'step': 'hold', 'reason': 'No work after %s. Keeping this '
                          'model; BloomGauge has stopped trying. Ask in Darkbloom’s Slack '
                          'about a routing problem.' % steps_text(taken)}  # fmt: skip
                stall.record(account, device, now, 'hold', result)
            else:
                result = {**result, 'step': None, 'reason': (
                    'Work stopped as this model’s network demand fell.' if not taken else
                    'No paid work after a test request. Darkbloom Autopilot is on for this Mac, so '
                    'BloomGauge doesn’t restart or switch anything.')}  # fmt: skip
            self.pilot_status(now, result)
            return result['reason']
        if step == 'probe' or (step == 'restart' and not restart):
            wait = self.nudge_wait(stall, account, device, now)
            if wait:
                result = {**result, 'step': None, 'reason': wait}
                self.pilot_status(now, result)
                return wait
            first = step == 'probe'
            why = self.no_work_words(result)
            try:
                options = o.read_options()[1]  # the local fallback without a stored API key
            except Exception:
                options = []
            sent = stall.start_nudge(
                account,
                device,
                model,
                raw,
                options,
                # The ladder's probe step, recorded once the request goes out: its own job is
                # then not counted as work (stall_recovery.assess, peer_stall).
                started=lambda: stall.record(account, device, now, 'probe', {
                    **result, 'model': model, 'reason': result.get('reason') if first else (
                        'Still no paid work. Sending another test request; Darkbloom Autopilot '
                        'keeps its models, so BloomGauge doesn’t restart it.')}),  # fmt: skip
            )
            if not sent:
                return None  # a test request is still in flight
            text = 'BloomGauge sent Darkbloom a test request to get work flowing again (%s).' % why
            self.acted(now, live, s, 'test request', model, text)
            self.pilot_status(now, {**result, 'step': 'probe', 'reason': text,
                                    'repeat': not first})  # fmt: skip
            return text
        if restart:
            return self.pilot_restart(now, settings, live, raw, s, result)
        if step == 'hold':
            stall.record(account, device, now, 'hold', result)
        self.pilot_status(now, result)
        return result.get('reason') if step else None

    def keep_set(self, now, settings, live, raw, s, online):
        """A Manual set BloomGauge started (s['set']): never another model, and never --model.
        Offline: Darkbloom's launch agent again (repair). Online: the stall ladder's evidence
        with a test request to a loaded model of the set, then one plain `darkbloom restart`
        (the same list) when none of the models got work. True: the Guardian owned the tick."""
        o = self.o
        if not online:
            self.repair(now, live, s)
            return True
        try:
            said = None
            if not raw.get('warm_models'):
                said = self.reload_set(now, settings, live, raw, s)
            if not said:
                said = self.unstick_set(now, settings, live, raw, s)
        except Exception:
            log.exception('Recovery for a Manual set failed')  # an extra; never fatal
            said = None
        with o.lock:
            if said:
                o.detail = self.set_said = said
            elif self.set_said and o.detail == self.set_said:
                # Work resumed (or the step is over): a hold or test-request line of ours must not
                # stay as the status for hours (Oct 9 soak: the 21:47 hold stayed until the next).
                o.detail, self.set_said = s['reason'], None
        return True

    def unstick_set(self, now, settings, live, raw, s):
        """unstick() for a Manual set (beta 59; BK Guardian's catches 2, 3 and 6): the ladder's
        evidence (StallControl.evaluate) counts only while it is about a model of the set and
        none of its models had paid work (StallControl.set_served): stuck means no member
        served. Steps: a test request to a loaded member, then `darkbloom restart` through the
        restart budget (pilot_restart: no --model, the list stays). Quiet for two minutes after
        a mode change (StallControl.mode_quiet). An 'escape' is a hold. Returns the status line
        while it acts or waits, else None."""
        o = self.o
        stall = getattr(o, 'stall', None)
        account, device = live.get('account', ''), live.get('device', '')
        models = s.get('set')
        if stall is None or not account or not device or not models:
            return None
        if stall.mode_quiet(settings, s, now):
            self.pilot_status(now, {'status': 'inactive', 'quiet': True})
            return None
        if (
            settings.get('pending')
            or settings.get('requestedModel')
            or not pilot_live(o, raw, now, set_loaded)
        ):
            self.pilot_status(now, {'status': 'inactive'})
            return None
        stall.served_lately(raw, now)  # every tick: it follows Darkbloom's own counter
        result = stall.evaluate(account, device, raw, now)
        result = network_health.stall_wait(result, getattr(o, 'network_health', None), now)
        result = serving_health.stall_wait(
            result,
            getattr(o, 'serving_health', None),
            now,
            holds_escape=True,  # never another model: its escape is a hold
            catalog=getattr(o, 'catalog', None),
        )
        if result.get('servingHealth'):
            try:
                stall.serving_notice(account, device, result, now)
            except Exception:
                log.exception('Serving health notice failed')
        result = {**result, 'keepsModel': True}
        step = result.get('step')
        mine = set(models)
        model = result.get('model')
        if step in ('probe', 'restart'):
            if not model or not set(members(model)) <= mine:
                # Evidence about a model outside the set (an older session's): not ours to act on.
                self.pilot_status(now, {**result, 'step': None, 'status': 'quiet', 'reason': None})
                return None
            if stall.set_served(account, device, now, result.get('silenceSeconds'), raw):
                # Another model of the set got paid work: this Mac isn't stuck.
                self.pilot_status(now, {**result, 'step': None, 'status': 'serving', 'reason': None})
                return None
        if step in ('escape', 'hold'):
            taken = result.get('taken') or []
            if taken:
                fell = result.get('demandHeld') is False  # demand fell too: not a routing matter
                result = {**result, 'step': 'hold', 'reason': (
                    'Work stopped as demand for your models fell. Keeping them; BloomGauge has '
                    'stopped trying.' if fell else
                    'No work after %s. Keeping your models; BloomGauge has stopped trying. Ask '
                    'in Darkbloom’s Slack about a routing problem.' % steps_text(taken)
                )}  # fmt: skip
                stall.record(account, device, now, 'hold', result)
            else:
                result = {**result, 'step': None, 'reason': 'Work stopped as demand for your '
                          'models fell. Keeping them.'}  # fmt: skip
            self.pilot_status(now, result)
            return result['reason']
        if step == 'probe':
            warm = sorted(m for m in raw.get('warm_models') or [] if isinstance(m, str) and m in mine)
            if not warm:
                self.pilot_status(now, {**result, 'step': None, 'reason': None})
                return None  # nothing loaded: a test request would only load a model
            target = model if model in warm else warm[0]
            try:
                options = o.read_options()[1]  # the local fallback without a stored API key
            except Exception:
                options = []
            sent = stall.start_nudge(
                account,
                device,
                target,
                raw,
                options,
                started=lambda: stall.record(
                    account, device, now, 'probe', {**result, 'model': target}
                ),
            )
            if not sent:
                return None  # a test request is still in flight
            text = 'BloomGauge sent Darkbloom a test request to get work flowing again (%s).' % (
                self.no_work_words(result)
            )
            self.acted(now, live, s, 'test request', target, text)
            self.pilot_status(now, {**result, 'step': 'probe', 'reason': text})
            return text
        if step == 'restart':
            return self.pilot_restart(now, settings, live, raw, s, result)
        self.pilot_status(now, result)
        return result.get('reason') if step else None

    def no_work_words(self, result):
        """'no paid work for 12 min while 6 similar Macs got work' for the activity line."""
        minutes = max(1, round((result.get('silenceSeconds') or 0) / 60))
        peer = result.get('peers') if isinstance(result.get('peers'), dict) else None
        if peer and peer.get('peers'):
            try:
                from stall_recovery import peer_words

                return 'no paid work for %d min while %s got work' % (minutes, peer_words(peer))
            except Exception:
                pass
        return 'no paid work for %d min while demand for this model held' % minutes

    def nudge_wait(self, stall, account, device, now):
        """Why the next test request under Autopilot waits, or None: one in flight, or one in
        the last AUTOPILOT_NUDGE_GAP_SECONDS (at most two an hour, whatever the episode)."""
        with stall.lock:
            if stall.nudging:
                return 'A test request is in flight.'
        h = self.o.store.h
        with h.lock:
            row = h.db.execute(
                """SELECT max(at) FROM opt_events WHERE account=? AND device=? AND at>? AND at<=?
                AND kind IN ('stall-probe','stall-nudge')""",
                (account, device, now - AUTOPILOT_NUDGE_GAP_SECONDS, now + 60),
            ).fetchone()
        recent = [row[0]] if row and finite(row[0]) else []
        if not recent:
            return None
        return (
            'No paid work yet; BloomGauge sent Darkbloom a test request at %s and sends the next '
            'one at %s at the earliest.'
            % (manager.clock(max(recent)), manager.clock(max(recent) + AUTOPILOT_NUDGE_GAP_SECONDS))
        )

    def pilot_status(self, now, result):
        """The stall card's status under Autopilot (StallControl.snapshot)."""
        stall = getattr(self.o, 'stall', None)
        if stall is None:
            return
        base = {'step': None, 'status': 'ok', 'reason': None, 'taken': [], 'keepsModel': True}
        with stall.lock:
            stall.status, stall.status_at = {**base, **result}, now

    def launch_args(self, options):
        """Darkbloom's launch arguments: the optimizer's read options, else the launch agent's
        own (read_options raises for a list of 3+ models)."""
        args = options
        if not args:
            try:
                args = self.o.read_agent().get('ProgramArguments')
            except Exception:
                args = options
        return [a for a in args or [] if isinstance(a, str)]

    def launch_list(self, options):
        """The models Darkbloom's launch settings name: provider.toml's enabled_models, else the
        launch agent's --model picks (what a plain `darkbloom restart` starts), sorted; [] when
        none are named or they can't be read."""
        o = self.o
        args = self.launch_args(options)
        listed = manager.toml_models(o.home, args)
        if listed is None:
            listed = [args[i + 1] for i, v in enumerate(args[:-1]) if v == '--model']
        return sorted({m for m in listed if isinstance(m, str) and m})

    def owned_set(self, settings, raw, options, now=None):
        """The Manual set BloomGauge started, while Darkbloom still runs exactly it: recorded
        (recorded_set), advertised and named by the launch settings alike. Else None: a list you
        changed yourself in Darkbloom stays the user's (the Guardian only watches it).

        `now`: a pair you picked again that has not loaded since (its pick is still on file and
        none of it is loaded) is not kept as it is. The watchdog may take the Mac back to the
        model before (manager.pick_back); the plain restart of a set would wait for the pair."""
        models = recorded_set(settings)
        if not models or not isinstance(raw, dict):
            return None
        from provider_reporting import observed_models

        if sorted(set(observed_models(raw.get('advertised_models')))) != models:
            return None
        if self.launch_list(options) != models:
            return None
        warm = raw.get('warm_models')
        if (
            now is not None
            and len(models) == 2
            and not set(models) & set(warm if isinstance(warm, list) else ())
            and self.o.manager.pick_on_file(selection_key(models), now)
        ):
            return None
        return models

    def set_restart_unsafe(self, raw, models):
        """Why a plain `darkbloom restart` could bring back other models than your Manual set,
        or None: Darkbloom's launch settings must name exactly the set. It starts up to its own
        slot count of them and loads the rest on demand; the list itself stays."""
        from provider_reporting import observed_models

        if sorted(set(observed_models(raw.get('advertised_models')))) != sorted(models):
            return 'Darkbloom serves other models than your set'
        named = self.launch_list(None)
        if named != sorted(models):
            return 'Darkbloom’s settings name %s, not your set' % (', '.join(named) or 'no model')
        return None

    def restart_unsafe(self, raw):
        """Why a `darkbloom restart` under Autopilot (shadow, waiting) could load other models
        than the ones loaded now, or None. Enrolled, a start loads `preload_models`, else up to
        three models filtered to `enabled_models` (ProviderLoop+StartupPreload.swift:122-140);
        0.9.15-0.9.16 also advertise every model Autopilot selected, 0.9.17 only the ordinary
        selection (its cached inventory is reported apart, d-inference #1311). Either way only a
        restart whose list names exactly the 1-2 models loaded now reloads just those."""
        warm = sorted(set(raw.get('warm_models') or []))
        if not 1 <= len(warm) <= 2:
            return 'more than two models are loaded'
        try:
            options = self.o.read_options()[1]
        except Exception:
            return 'Darkbloom’s launch settings can’t be read'
        preload = backend_list(self.o.home, options, 'preload_models')
        listed = preload or manager.toml_models(self.o.home, options)
        if not listed:
            return 'Darkbloom’s settings name no models, so a restart could load several'
        if sorted(set(listed)) != warm:
            return 'Darkbloom’s settings name %s, not the loaded %s' % (
                ', '.join(sorted(set(listed))),
                ', '.join(warm),
            )
        return None

    def pilot_restart(self, now, settings, live, raw, s, result, user=False, verify=False):
        """One `darkbloom restart` (never --model: same launch settings, same models) in the
        optimizer's worker slot, after the restart budget (G4: caps, back-off, quarantine, a
        Darkbloom outage or update, a drain, a verification) and restart_unsafe. The ladder's
        restart step is recorded by StallControl.confirm_restart inside the worker, once every
        check has passed. Returns the status line."""
        o, stall = self.o, self.o.stall
        account, device = live['account'], live['device']
        models = s.get('set')  # a Manual set (beta 59): the list stays, no key stands for it
        warm = None if models else selection_key(sorted(set(raw.get('warm_models') or [])))
        pilot = bool(s.get('autopilotPolicy'))
        if models:
            unsafe = self.set_restart_unsafe(raw, models)
        else:
            unsafe = self.verify_unsafe(raw, s) if verify else self.restart_unsafe(raw)
        if unsafe and user:
            with stall.lock:
                stall.asked = None
            text = 'BloomGauge doesn’t restart Darkbloom under Autopilot here: %s.' % unsafe
            self.pilot_status(now, {**result, 'step': None, 'reason': text, 'held': True})
            return text
        if unsafe:
            text = (
                'Darkbloom hasn’t verified this Mac’s session, but BloomGauge doesn’t restart '
                'Darkbloom here: %s.' % unsafe
                if verify
                else 'No paid work while your models should get it, and a test request didn’t '
                'help. BloomGauge doesn’t restart Darkbloom with your set here: %s.' % unsafe
                if models
                else 'No paid work while Macs like this one get it, and a test request didn’t '
                'help. BloomGauge doesn’t restart Darkbloom under Autopilot here: %s.' % unsafe
            )
            self.pilot_status(now, {**result, 'step': None, 'reason': text, 'held': True})
            return text
        with o.lock:
            busy = bool(
                o.state.get('pending')
                or (o.worker and o.worker.is_alive())
                or (o.warmup_worker and o.warmup_worker.is_alive())
                or o.command_lock.locked()
                or o.stop.is_set()
                or o.update_guard.active()
            )
        if busy:
            return None
        why = (
            result['reason']  # "Darkbloom hasn't verified this Mac's session since 3:12 PM, ..."
            if verify
            else 'Restarting Darkbloom with your %d models: %s.'
            % (len(models), self.no_work_words(result))
            if models
            else 'Restarting Darkbloom on the same models (Autopilot %s): %s.'
            % (s.get('autopilotPhase'), 'you asked for it' if user else self.no_work_words(result))
        )
        who = pilot_who(user, verify, pilot, 'set' if models else None)
        # The restart you asked for is yours (beta 54): 'manual' in the budget, gates still hold.
        refused = o.guardian_check(
            who,
            'manual' if user else 'recovery', why, target=warm, raw=raw, action='restart',
            down=False, plain='user' if user else 'verify' if verify else True,
            **({'person': True} if user else {}),
        )  # fmt: skip
        if refused and user:
            with stall.lock:
                stall.asked = None  # refused now (its reason is the status line): not later
        if refused:
            self.pilot_status(now, {**result, 'step': None, 'reason': refused, 'held': True})
            return refused
        key = session_key(raw)
        with o.lock:
            if o.state.get('pending') or (o.worker and o.worker.is_alive()):
                return None
            o.state['pending'] = {
                'kind': PILOT_PENDING_KIND,
                'model': models[0] if models else warm,
                'previous': models[0] if models else warm,
                'at': now,
                'session': key,
            }
            o.save()
            o.status = 'switching'
            o.detail = manager.readable(why)
            o.worker = threading.Thread(
                target=self.run_pilot_restart,
                args=(warm, key, account, device, s, why, now, time.time(), user, verify),
                kwargs={'pilot': pilot},
                daemon=False,
            )
            o.worker.start()
        self.pilot_status(now, {**result, 'step': 'restart', 'reason': why})
        return why

    def run_pilot_restart(
        self, warm, key, account, device, s, why, at, sent, user=False, verify=False, pilot=True
    ):
        """Worker: `darkbloom restart` under the command lock, after the same checks again: the
        session, Autopilot still in shadow or waiting with the same models loaded, the ladder
        still calling for it (confirm_restart records its step), the budget (recorded)."""
        o = self.o
        models = s.get('set')  # a Manual set (beta 59): Autopilot is off, the list stays
        outcome, detail = 'deferred', None
        try:
            with o.command_lock:
                raw = o.read_state()
                with o.lock:
                    ours = (o.state.get('pending') or {}).get('kind') == PILOT_PENDING_KIND
                now = at + max(0.0, time.time() - sent)  # the tick's clock, plus the lock wait
                if (
                    o.stop.is_set()
                    or not ours
                    or session_key(raw) != key
                    # The serving-verification restart keeps the mode it was dispatched in.
                    or autopilot_policy(raw, now)
                    not in (
                        ('off',)
                        if models
                        else (USER_RESTART_POLICIES if pilot else ('off',))
                        if verify
                        else USER_RESTART_POLICIES
                        if user
                        else ('ordinary',)
                    )
                    or (
                        self.set_restart_unsafe(raw, models)
                        if models
                        else selection_key(sorted(set(raw.get('warm_models') or []))) != warm
                        or (self.verify_unsafe(raw, s) if verify else self.restart_unsafe(raw))
                    )
                ):
                    raise PilotDeferred('Darkbloom changed before the restart; nothing was sent.')
                if models and verify:
                    confirmed = o.stall.confirm_verify(account, device, raw, None, now, models)
                elif models:
                    confirmed = o.stall.confirm_set_restart(account, device, raw, models, now)
                elif verify:
                    confirmed = o.stall.confirm_verify(account, device, raw, warm, now)
                else:
                    confirmed = o.stall.confirm_restart(account, device, raw, warm, {}, now)
                if not confirmed:
                    raise PilotDeferred('Work resumed or the stall changed before the restart.')
                refused = o.guardian_check(
                    pilot_who(user, verify, pilot, 'set' if models else None),
                    'manual' if user else 'recovery', why, target=warm, raw=raw, record=True,
                    action='restart', down=False,
                    plain='user' if user else 'verify' if verify else True,
                    **({'person': True} if user else {}),
                )  # fmt: skip
                if refused:
                    raise PilotDeferred(refused)
                try:
                    _, options, environment = o.read_options()
                except Exception:
                    options, environment = None, None
                # Optimizer.restart_service: `darkbloom restart` (no --model, never --force),
                # noted as BloomGauge's own command; refused before anything is sent on 0.9.15
                # or while an Autopilot command runs (autopilot.refusal).
                o.restart_service(
                    pilot_who(user, verify, pilot, 'set' if models else None), why, raw=raw,
                    options=options, environment=environment,
                )  # fmt: skip
                outcome = 'sent'
                named = (
                    'your %d models' % len(models) if models else 'the same models (%s)'
                    % selection_label(warm)
                )
                detail = (
                    'BloomGauge restarted Darkbloom on %s for a fresh session, '
                    'so Darkbloom verifies this Mac again%s.'
                    % (named, '; Darkbloom Autopilot stays on' if pilot else '')
                    if verify
                    else 'BloomGauge restarted Darkbloom with your %d models (the same list) to '
                    'get work flowing again.' % len(models)
                    if models
                    else 'BloomGauge restarted Darkbloom on the same models (%s) to get work '
                    'flowing again; Darkbloom Autopilot stays on.' % selection_label(warm)
                )
        except (PilotDeferred, autopilot_core.NothingSent) as error:
            detail = str(error)  # nothing was sent: no failure, no retry storm
        except subprocess.TimeoutExpired:
            outcome, detail = 'failed', 'The Darkbloom restart did not finish in time.'
            log.warning('Autopilot no-work restart timed out')
        except Exception:
            outcome, detail = 'failed', 'The Darkbloom restart did not work.'
            log.exception('Autopilot no-work restart failed')
        finally:
            with o.lock:
                if (o.state.get('pending') or {}).get('kind') == PILOT_PENDING_KIND:
                    o.state.pop('pending', None)
                o.status = 'waiting' if (o.state.get('mode') or 'observe') != 'observe' else 'observing'
                o.detail = manager.readable(detail or why)
                if models:
                    self.set_said = o.detail  # keep_set puts the row's sentence back later
                o.next_identity = 0  # verify the new session soon
                o.save()
        if outcome != 'deferred':
            self.acted(at + max(0.0, time.time() - sent), {'account': account, 'device': device}, s,
                       'restart' if outcome == 'sent' else 'restart failed',
                       ', '.join(models) if models else warm, detail)  # fmt: skip
        return outcome

    def repair(self, now, live, s):
        """Load Darkbloom's launch agent again if a relaunch left it enabled but not loaded
        (ManagerControl.unloaded: 90 s grace, then at most every 5 min). True while it applies."""
        mc = self.o.manager
        before = getattr(mc, 'bootstrap_at', None)
        handled = mc.unloaded(now, live)
        if handled and getattr(mc, 'bootstrap_at', None) == now and before != now:
            self.acted(now, live, s, 'bootstrap', None, self.o.detail)
        return handled

    def settled(self):
        """The owner's model is ready: the watchdog's attempts and back-off end (as the
        manager's settle does)."""
        o = self.o
        with o.lock:
            m = o.state.get('manager')
            if isinstance(m, dict) and m.get('watchdog'):
                m.pop('watchdog')
                o.save()

    def journal(self, now, live, s, before, bootstrap):
        """Log what this tick started as a 'guardian' event: the scope, what and why."""
        o, mc = self.o, self.o.manager
        with o.lock:
            pending = copy.deepcopy(o.state.get('pending')) or {}
            detail = o.detail
        if pending.get('guardian') and pending != (before or {}):
            purpose = pending.get('purpose')
            action = ACTIONS.get(purpose) or ('reload' if pending.get('reload') else 'restart')
            self.acted(now, live, s, action, pending.get('model'), detail)
            return
        if getattr(mc, 'bootstrap_at', None) == now and bootstrap != now:
            self.acted(now, live, s, 'bootstrap', None, detail)
            return
        status = o.stall.snapshot(now)
        if status.get('at') == now and status.get('step') in ('probe', 'hold'):
            action = 'test request' if status['step'] == 'probe' else 'hold'
            self.acted(now, live, s, action, status.get('model'), status.get('reason'))

    def acted(self, now, live, s, action, model, why):
        o = self.o
        model = model or (None if s.get('many') else s.get('selection'))
        # Display names, as the event log has them (OptimizerStore.event): the card shows this.
        detail = manager.event_text(
            o,
            manager.readable(
                '%s · %s: %s' % (LABEL, owner_words(s, model), (why or action).strip())
            ),
            model,
        )
        with o.lock:
            self.last = {
                'at': now,
                'action': action,
                'scope': s['scope'],
                'model': model,
                'detail': detail,
            }
        account, device = live.get('account', ''), live.get('device', '')
        o.store.event(account, device, now, 'guardian', model, detail)

    # ---- never fight Darkbloom ----

    def hold(self, scope, purpose, target, reload, raw, now):
        """ManagerControl.dispatch asks before each keep-warm step in the manual and schedule
        scopes: why it must wait, or None. A local reload restarts nothing. A restart waits
        while a Darkbloom problem concerns this Mac (network_health: nothing to fix here),
        while the coordinator is still verifying a new session, just after Darkbloom updated
        itself, and for the shared restart budget. Darkbloom's own drain already holds every
        step (dispatch). Starting a provider BloomGauge's own command left stopped doesn't wait
        for an outage: a stopped process can't reconnect when it ends (Review A2)."""
        if reload:
            return None
        o = self.o
        raw = raw if isinstance(raw, dict) else {}
        health = getattr(o, 'network_health', None) if purpose != 'stopped' else None
        if health is not None:
            try:
                outage = health.outage(now, model=target)
                signal = health.signal(now, model=target) if outage else None
            except Exception:
                log.exception('Network health unavailable to Keep this Mac earning')
                outage = None
            if outage:
                return network_health.describe(outage, signal) + (
                    ' Not restarting: nothing to fix on this Mac. Waiting for Darkbloom to recover.'
                )
        # Darkbloom updating itself, until its watchdog promotes the new version (the restart
        # budget's update_hold, B19); without the budget, the version change below.
        updating = getattr(o, 'darkbloom_updating', None)
        updating = updating(now) if callable(updating) else None
        if isinstance(updating, str) and updating:
            return updating
        started = raw.get('started_at')
        if (
            purpose != 'stopped'
            and daemon_verifying(raw)
            and finite(started)
            and 0 <= now - started < VERIFY_GRACE_SECONDS
        ):
            return (
                'Darkbloom is still verifying this session (started %s); a restart would start '
                'that over. Waiting until %s.'
                % (manager.clock(started), manager.clock(started + VERIFY_GRACE_SECONDS))
            )
        with o.lock:
            changed = (self.version or (None, None))[1]
        if finite(changed) and 0 <= now - changed < UPDATE_HOLD_SECONDS:
            return (
                'Darkbloom updated itself at %s; BloomGauge waits until %s before restarting it.'
                % (manager.clock(changed), manager.clock(changed + UPDATE_HOLD_SECONDS))
            )
        return budget(o, 'guardian.' + purpose, target, raw, purpose)

    def watch_version(self, raw, now):
        """Remember when Darkbloom's version changed (a self-update relaunches it), and when the
        new version started again while that hold ran (its watchdog relaunching it after a
        failed first start: the 600-s stabilization starts over, and so does the hold)."""
        version = raw.get('version')
        if not isinstance(version, str) or not version:
            return
        started = raw.get('started_at')
        with self.o.lock:
            if self.version is None:
                self.version = (version, None)
            elif self.version[0] != version:
                self.version = (version, now)
            elif (
                finite(self.version[1])
                and finite(started)
                and 0 < started - self.version[1] < UPDATE_HOLD_SECONDS
                and started <= now
            ):
                self.version = (version, started)

    def applies(self, state, name):
        """For a keep-warm restore's worker (ManagerControl.restore): the scope `name` it was
        dispatched for still holds (Manual, the setting on, no pick queued, Autopilot off). The
        worker then checks the provider again itself (a user's stop, another session)."""
        if name not in ('manual', 'schedule') or not isinstance(state, dict):
            return False
        with self.o.lock:
            raw = self.o.raw
        return bool(
            state.get('mode') == 'observe'
            and enabled(state)
            and not state.get('requestedModel')
            and not autopilot(raw)
        )

    # ---- stops and resumes, for the health ledger ----

    def stops(self, now, settings, live, raw, s):
        """Log a stop ('user-stop': the user's, at Darkbloom's last state write, or an off-hour
        of its availability schedule) once a later tick still sees it, and the end of it
        ('user-resume'), in opt_events: the health ledger (G3) counts those minutes as paused,
        not dark. The logged stop is saved, so a relaunch of BloomGauge while it lasts logs
        nothing new. Observation only: it runs with the setting off too."""
        o = self.o
        account = live.get('account') or settings.get('account') or ''
        device = live.get('device') or settings.get('device') or ''
        stopped = s['scope'] == 'stopped'
        online = bool((live.get('provider') or {}).get('online'))
        with o.lock:
            logged = self.memory.get('stopped')
            if stopped and not logged:
                if self.stop_seen is None:
                    self.stop_seen = now
                    return
                if now - self.stop_seen < STOP_CONFIRM_SECONDS or not account or not device:
                    return
                written = raw.get('written_at')
                at = (
                    written
                    if not online and finite(written) and now - 86400 <= written <= now
                    else self.stop_seen
                )
                model = selection_key(raw.get('advertised_models')) or settings.get('expectedModel')
                paused = s.get('paused') or {}
                self.memory['stopped'] = {
                    'at': at,
                    'account': account,
                    'device': device,
                    'model': model,
                    'schedule': bool(s.get('schedule')),
                    'pause': paused.get('by'),  # guardian_pause: 'battery', 'user' or 'addon'
                }
                self.save()
                event = (account, device, at, 'user-stop', model, paused.get('log') or s['reason'])
            elif not stopped:
                self.stop_seen = None
                if not logged:
                    return
                self.memory['stopped'] = None
                self.save()
                event = (
                    logged.get('account') or account,
                    logged.get('device') or device,
                    now,
                    'user-resume',
                    selection_key(raw.get('advertised_models')) or logged.get('model'),
                    (
                        'Darkbloom’s availability window opened'
                        if logged.get('schedule')
                        else 'The pause on battery ended'
                        if logged.get('pause') == 'battery'
                        else 'The Darkbloom add-on let go'
                        if logged.get('pause') == 'addon'
                        else 'Darkbloom is running again'
                        if online
                        else 'Darkbloom is no longer stopped'
                    )
                    + ' (off since %s).' % manager.clock(logged.get('at')),
                )
            else:
                return
        if event[0] and event[1]:
            o.store.event(*event)

    # ---- the setting ----

    # ---- the one Mac notification after the update ----

    def update_notice(self, now, alerts, notes, account):
        """Queue the one Mac notification after this update (NOTICE_*), called by the
        collector's notification loop every few seconds. `alerts`: its Alerts (settings, the
        relay's last poll, the Mac queue); `notes`: its WhatsChanged. Returns 'sent', the
        reason it never will be sent, or None while it waits."""
        o = self.o
        with o.lock:
            if self.notice is None:
                saved = o.h.cache(NOTICE_KEY)
                if isinstance(saved, dict) and finite(saved.get('firstAt')):
                    self.notice = saved
                else:  # the first run of this version
                    self.notice = o.h.cache(NOTICE_KEY, {'firstAt': now})
            state = dict(self.notice)
            on = enabled(o.state)
            scope = (self.current or {}).get('scope')
        if state.get('done'):
            return state.get('why')
        status = notes.status() if notes is not None else None
        status = status if isinstance(status, dict) and status.get('available') else None
        settings = alerts.settings.get() if alerts is not None else None
        relay = dict(getattr(alerts, 'relay', None) or {})
        why = None
        if not 0 <= now - state['firstAt'] <= NOTICE_DAYS * 86400:
            why = 'old news'
        elif status and status.get('returning') is not True:
            why = 'a new install'
        elif status and NOTICE_NOTE in (status.get('seen') or []):
            why = 'the card was closed'
        elif not on:
            why = 'Keep this Mac earning is off'
        elif settings and not any(v.get('mac') for v in settings['kinds'].values()):
            why = 'Mac notifications are off'
        elif relay.get('permission') == 'denied':
            why = 'Mac notifications are not allowed'
        if why:
            return self.notice_done(now, why)
        from alerts import RELAY_FRESH, event_key
        from notify_settings import quiet_now

        polled = relay.get('polledAt')
        if (
            status is None
            or scope not in ('manual', 'schedule')
            or not account
            or settings is None
            or quiet_now(settings, now)
            or not (finite(polled) and 0 <= now - polled <= RELAY_FRESH)
        ):
            return None  # a Manual Mac, the end of quiet hours, a running relay
        key = event_key(account, NOTICE_KIND, NOTICE_NOTE)
        alerts.queue_mac(key, account, NOTICE_KIND, NOTICE_TITLE, NOTICE_BODY, 'test', now)
        return self.notice_done(now, 'sent')

    def notice_done(self, now, why):
        """The notification is settled for this install: sent, or never will be."""
        o = self.o
        with o.lock:
            self.notice = {**(self.notice or {}), 'done': True, 'why': why, 'at': now}
            o.h.cache(NOTICE_KEY, dict(self.notice))
        return why

    def view(self, now=None):
        """The Optimizer card (OptimizerControl view 'keepEarning')."""
        now = time.time() if now is None else now
        o = self.o
        with o.lock:
            on = enabled(o.state)
            mode = o.state.get('mode') or 'observe'
            current = copy.deepcopy(self.current) or {}
            last = copy.deepcopy(self.last)
            requests = list(self.memory['requests'])
            keeping = on and current.get('scope') in ('manual', 'schedule')
            attention = o.manager.dark_text if keeping else None
        name = current.get('scope') or ('manual' if mode == 'observe' else 'manager')
        paused = (current.get('paused') or {}).get('by')
        return {
            'enabled': on,
            'scope': name,
            'owner': current.get('owner'),
            'selection': current.get('selection'),
            'autopilot': bool(current.get('autopilot')),
            'autopilotPhase': current.get('autopilotPhase'),
            # The 'stopped' scope of a pause on purpose (guardian_pause): who holds Darkbloom,
            # 'battery' (the battery rule), 'user' (Pause now) or 'addon' (a Darkbloom add-on);
            # None for your own Stop and Darkbloom's availability schedule.
            'paused': paused if paused in ('battery', 'user', 'addon') else None,
            # A Manual set BloomGauge started is kept running too (keep_set), though no one-model
            # selection stands for it.
            'keepWarm': bool(current.get('keepWarm') or current.get('set')),
            'label': LABEL,
            'explain': EXPLAIN,
            # Before its first control tick: what the setting does in this scope (never the
            # Manager's sentence on a Manual Mac).
            'detail': current.get('reason')
            or (TEXT['off'] if not on else TEXT['manager'] if name == 'manager' else EXPLAIN),
            'attention': manager.readable(attention) if attention else None,
            'last': last if last and 0 <= now - last['at'] < 86400 else None,
            # Darkbloom holds fewer of your models than you selected: the card names it and
            # points to Model controls → Models held at once (BK Guardian, Oct 2).
            'rotation': rotation(o, now),
            'canChange': True,
            'lastRequestId': requests[-1]['id'] if requests else None,
            'at': now,
        }

    def action(self, data, source='mac'):
        """{'action': 'keep-earning', 'requestId', 'enabled': bool} turns the setting on or off.
        A retried request ID answers again without acting twice."""
        if not isinstance(data, dict) or data.get('action') != 'keep-earning':
            raise ValueError('Unsupported setting.')
        if set(data) != {'action', 'requestId', 'enabled'} or type(data['enabled']) is not bool:
            raise ValueError('Keep this Mac earning takes on or off and a request ID.')
        try:
            request_id = str(uuid.UUID(data['requestId']))
        except (ValueError, TypeError, AttributeError):
            raise ValueError('A valid request ID is required.') from None
        signature = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        now = time.time()
        o = self.o
        with o.lock:
            old = next((r for r in self.memory['requests'] if r['id'] == request_id), None)
            if old:
                if old.get('signature') != signature:
                    raise ValueError('This request ID was already used for another action.')
                return self.view(now)
            changed = enabled(o.state) != data['enabled']
            before = copy.deepcopy(o.state)
            o.state[SETTING] = {
                'enabled': data['enabled'],
                'at': now,
                'source': 'phone' if source == 'phone' else 'mac',
            }
            m = o.state.get('manager')
            if not data['enabled'] and o.state.get('mode') == 'observe' and isinstance(m, dict):
                for key in ('watchdog', 'restoreAt', 'restoreBlocker'):
                    m.pop(key, None)  # the Guardian's own restore state; the manager's is kept
            try:
                o.save()
            except Exception:
                o.state = before
                raise
            self.memory['requests'] = (
                self.memory['requests'] + [{'id': request_id, 'signature': signature}]
            )[-REQUESTS_KEPT:]
            self.save()
            live = o.live or {}
            account = live.get('account') or o.state.get('account') or ''
            device = live.get('device') or o.state.get('device') or ''
        if changed and account and device:
            where = 'phone' if source == 'phone' else 'Mac'
            state = 'on' if data['enabled'] else 'off'
            turned = '%s turned %s from the %s.' % (LABEL, state, where)
            o.store.event(account, device, now, 'guardian', None, turned)
        return self.view(now)
