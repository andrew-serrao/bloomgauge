"""Guardian G9: the release guard. Darkbloom and macOS updates, checked end to end (private).

Why. Darkbloom updates its provider on its own (a check every 30 minutes; 11 versions promoted
on Andrew's Mac in 21 days, Sep 7-28), and roughly every other September release broke
something for part of the fleet: attestation after 0.9.7, 0.9.9, 0.9.10 and 0.9.11, routing
after 0.9.0, auto-select loading every model after 0.9.10, a `switch` hang in 0.9.11.
Darkbloom's own update watchdog only checks that the new version heartbeats: 600 s of fresh
daemon-state ("[..Z] watchdog: v0.9.11 passed 600s stabilization; promoted"), and a rollback
after 3 failed starts. It never looks at trust, routing or pay. macOS updates can install and
restart overnight; with FileVault on, the Mac then waits at the login window and earns nothing.

What it does. Read-only everywhere: it never runs a command that changes anything.
1. Records every change as an event (table guardian_release_events, below): the running
   provider's version (daemon-state `version`; its `started_at` is the change time), Darkbloom's
   own update gate in ~/.darkbloom/watchdog.log (promotions, failed starts, rollbacks), and the
   macOS version (SystemVersion.plist, or `sw_vers`; the boot time is the change time).
2. After each change, a check window of WINDOW_SECONDS awake time (sleep and a deliberate stop
   don't count). The links: Darkbloom runs the new version, is connected, is authorized to
   serve (trust, and an authorization path other than `none`), runtime_verified for this Mac's
   session in the public /v1/stats the app already fetches (a network.py listener, no extra
   polling), a model loaded, a base reward settled, and a paid job when the model has network
   demand (guardian_verdict's demand when that module runs, else opt_network). The base reward
   counts only where it means something, as the verdict judges eligibility (Review W2-B B1):
   Darkbloom pays none below 24 GB, and pool rationing (#878) zeroes busy Macs under 48 GB or
   over 96 GB. So 'base' is unknown (None, like 'runtime') unless base rewards are known for
   this Mac (the verdict's ledger baseReward, or a base_reward credit in the 24 h before the
   change) or other Macs share the account (this Mac's own records stand in, below); paid work
   after the change passes it too. It reports "Darkbloom 0.9.12 installed at 03:10 —
   verified, serving, paid work resumed at 03:24", or the first link that failed with the fix
   in plain words, and sends a 'problems' alert (once per change; at most ALERT_DAILY_CAP
   alerts a day from this module). A Darkbloom-wide problem (network_health) stops the
   window's clock, as a deliberate stop does: it is neither the Mac's nor the update's fault.
   A failed check stays watched for RECOVERY_SECONDS: once its links hold again it is
   'recovered' at that time, and the route's status follows the current links. Under Darkbloom
   Autopilot (autopilot_on: G1's scope or daemon-state) the advice never goes through Model
   controls, whose Start picks a model, and never promises BloomGauge's test request or
   restart, which step back then: Restart Darkbloom in Why not earning? (Review W2-C S3).
3. Version floor: a provider below the coordinator's minimum (MIN_PROVIDER_VERSION) stays
   connected but gets no work and no base reward. Darkbloom's CLI warnings (`darkbloom
   --version` prints them on stderr) are passed on, without backticks. Its update banner never
   prints here (DARKBLOOM_NO_UPDATE_CHECK); restart-pending covers an installed update.
4. macOS 26 -> 27: App Attest (macOS 27+) replaces Darkbloom's MDM verification, which Darkbloom
   is switching off. Uses daemon-state `app_attest.availability_reason`, the authorization's
   `mdm_removal_ready` and the CLI's own notice. It never suggests removing the Darkbloom MDM
   profile before `darkbloom unenroll` says migration is ready.
5. A pending automatic macOS update with FileVault on: one heads-up per update, outside quiet
   hours. guardian_power's readings when that module runs, else the same preference file and
   `fdesetup status` (daily). A managed preference (a device profile setting
   AutomaticallyInstallMacOSUpdates) wins over both.
Darkbloom's own update history (watchdog promotions) is summarized from the credits BloomGauge
recorded: did base rewards and paid work carry on across each restart.

Events (guardian_release_events; `release_events(history, start, end)` reads them):
  id INTEGER PRIMARY KEY, at REAL, kind TEXT, version TEXT, previous TEXT, status TEXT,
  detail TEXT (JSON)
  kind 'darkbloom' | 'macos': a version change seen here, `at` = when the new version started
      (the provider's started_at; the boot time for macOS), `previous` the version before.
      status 'checking' | 'passed' | 'failed' | 'recovered' (failed, then its links held again:
      detail recoveredAt) | 'incomplete' | 'superseded', or 'recorded' (no Darkbloom on this
      Mac, or a Darkbloom change seen only after it happened: detail firstRun, previousFrom, and
      atUnknown when it came at an earlier restart than the one seen, so `at` is only "by then");
      detail: the check (links, times, awake seconds, problem, alert, alertAt, baseKnown).
      Another start of the same version while its check is open (Darkbloom relaunching it after
      a failed start; Oct 1, 0.9.15 at 18:08 and 18:14) continues that check and is noted in
      detail restarts; after the check closed it records nothing. Only another version
      supersedes an open check.
      A self-update from before this module first ran (or while its saved version already
      named the new one) is still recorded when the provider started in the last day: the
      version before it comes from the restart budget's live record or the newest version
      recorded here (missed_change). The update view lists such a change, and any Darkbloom
      change without a watchdog line, as kind 'version-change'; its headline ('latest') never
      names a Darkbloom version other than the running one.
  kind 'promoted' | 'failed-start' | 'rollback' | 'rollback-refused' | 'quarantined' |
      'installed' | 'update-refused': a line of Darkbloom's watchdog.log (UTC), status ''.
  Rows older than KEEP_SECONDS are deleted.

Readings (guardian_release_readings; `release_readings(history, start, end)` reads them): at REAL,
  data TEXT (JSON): Darkbloom's status as read here, when its key fields change and every
  READING_EVERY: this Mac's /v1/stats row (verified, trust, the model the network lists for it,
  the last challenge), daemon-state (version, start, models loaded here, connection) and the
  verdict's code and link. So a lost base reward can be named afterwards. Pruned like the
  events, at most READINGS_LIMIT rows.

API: ReleaseGuard.view() is GET /api/guardian/updates. Private (native/guardian_*.py): the
collector imports this module optionally, and every Guardian module it uses (guardian_verdict,
guardian_power, guardian_modes) is optional here too.

Several Macs on one account (guardian_verdict.account_shared, checked hourly): credits carry no
device, so another Mac's base reward or job must never pass this Mac's check (Wave 1, Review A5 and
B2). This Mac's own records stand in, as for the verdict and the restart budget: a minute it was
verified ready for 'base', a request its own daemon served for 'paid' (opt_ready_minutes); the
retro summary says it can't tell. One incident, one alert: a failed check isn't alerted when the
stall ladder, the manager or the restart budget already sent this Mac a problem notice since the
change (opt_events 'stall-hold', or a 'manager-notice' that isn't a recovery that worked), nor,
for "no paid work", while the stall ladder works on it (its steps since the change: it sends its
own notice if it stops trying); the check stays in the view with alert 'covered'. The other way
round, the ladder's hold notice is skipped when this module's problem alert (a failed check that
hasn't recovered, or the version floor) went out since that silence began (problem_alerted).
"""

import copy
import json
import logging
import math
import os
import pathlib
import plistlib
import re
import sqlite3
import subprocess
import threading
import time
from datetime import datetime, timezone

from model_combinations import members, selection_key
from notify_settings import KINDS, quiet_now
from optimizer_store import device_id
from provider_reporting import observed_models, state_fresh
from serving_trust import daemon_authorized, stats_authorized

log = logging.getLogger('bloom.guardian.release')

# The coordinator's version floor: EIGENINFERENCE_MIN_PROVIDER_VERSION, 0.9.5 in d-inference
# deploy/environments/prod.env:36 since #1208 (Sep 28). A provider below it (or reporting no
# version) keeps its connection but is marked runtime-unverified: no work, no base reward, and
# the provider isn't told (coordinator/api/provider.go:534-551). The live value is public only
# in /v1/me/providers (a browser session), so this is the floor we know; a human raises it.
MIN_PROVIDER_VERSION = '0.9.5'
APP_ATTEST_MACOS = 27  # App Attest needs macOS 27 (ProviderOnboardingPolicy.usesAppAttest)

LOOP_SECONDS = 15
WAKE_GAP = 45  # the loop paused this long: the Mac slept (or BloomGauge wasn't running)
WINDOW_SECONDS = 30 * 60  # awake time after a change for the Mac to get back to paid work
# After a macOS restart the coordinator re-checks an MDM Mac at 2-4 min, 6-12 min, then every
# 15-30 min (d-inference coordinator/api/mdm_scheduler.go:31-38), so verification that is only
# pending (trust self_signed) gets longer before it counts as failed. Darkbloom's own restarts
# are short enough to reuse the trust (trust_reuse.go: offline <= 90 s).
VERIFY_WINDOW_SECONDS = 60 * 60
CHECK_EVERY = 30
WATCHDOG_EVERY = 60
OS_EVERY = 600
OS_RETRY = 60
CLI_EVERY = 3600
PREFS_EVERY = 3600
FILEVAULT_EVERY = 86400
FILEVAULT_RETRY = 3600
RETRO_EVERY = 60
SETTLE_LAG = 90  # a base row settled this long after a restart reflects the new process
STATS_LAG = 90  # a /v1/stats snapshot fetched this long after a restart shows the new session
STATS_FRESH = 300  # an older /v1/stats reading no longer describes this Mac
RUNTIME_STRIKES = 2  # /v1/stats fetches in a row with runtime_verified false: a standing warning
GIVE_UP_SECONDS = 24 * 3600  # a check that can't finish (asleep or stopped all along) closes
RECOVERY_SECONDS = 24 * 3600  # a failed check is watched this long for its links to hold again
BASE_BEFORE_SECONDS = 24 * 3600  # a base_reward credit this close before a change: base is known
RESTART_PENDING_SECONDS = 15 * 60  # the installed CLI newer than the running provider this long
LOGIN_WAIT_SHOWN = 10 * 60  # a wait at the login window at least this long is mentioned
DEMAND_SECONDS = 600
DEMAND_SAMPLES = 3
MIN_DEMAND_LOAD = 1.0  # active + queued requests on the model (network_health MIN_MODEL_ACTIVE)
VERDICT_FRESH = 150  # guardian_verdict refreshes every 60 s
ALERT_DAILY_CAP = 3
ALERT_FRESH = 6 * 3600  # a check alert that couldn't go out within this is dropped
ALERT_LENGTH = 300  # alerts.queue_mac keeps this much of a body
RETRO_DAYS = 60
RETRO_RECHECK = 3 * 3600  # a promotion this recent is summarized again as credits arrive
RETRO_CONTEXT = 3600  # credits this close before a restart: BloomGauge was recording then
SHARED_EVERY = 3600  # whether other Macs earn on the account (guardian_verdict.account_shared)
# The stall ladder's steps (stall_control opt_events): while it works on a Mac that gets no paid
# work, it owns that incident's notice.
LADDER_STEPS = ('stall-probe', 'stall-nudge', 'stall-restart', 'stall-unstarted', 'stall-escape')
READY_SECONDS = 30  # verified-ready seconds that make a minute this Mac's own "base" evidence
EPOCH_SECONDS = 300
KEEP_SECONDS = 180 * 86400
PRUNE_EVERY = 86400
READ_LIMIT = 512 * 1024
JSON_LIMIT = 256 * 1024
READ_TIMEOUT = 5
CHANGES_SHOWN = 20
EVENTS_SHOWN = 30
STATE_KEY = 'guardian-release'
TOLD_LIMIT = 20
# A self-update this module didn't see happen (it first ran after it, Sep 30): recorded when the
# provider's process started this recently (FIRST_RUN_SECONDS), from the version before it that
# the restart budget saw live (G4's cache, BUDGET_KEY: "v0.9.12 replaced v0.9.11") or the newest
# one recorded here (a change row, a watchdog promotion or rollback).
FIRST_RUN_SECONDS = 24 * 3600
BUDGET_KEY = 'guardian-budget-v1'  # guardian_budget.KEY (read only; that module is optional)
BUDGET_REPLACED = re.compile(r'^v(\S+) replaced v(\S+)$')
SAME_START = 120  # the budget's change time and daemon-state's started_at for one start
# Restarts of a version during its own open check (Darkbloom relaunching it after a failed
# start, a model switch) are kept on that check (detail restarts), at most this many.
RESTARTS_KEPT = 10
# A change recorded with no promotion line yet (seen during Darkbloom's 10-min stabilization)
# waits this long for one to settle its time (settle_time, Review N4).
PROMOTION_WAIT = 3600
# Darkbloom's status as BloomGauge reads it (this Mac's /v1/stats row and daemon-state), saved
# so a lost base reward can be named afterwards (Sep 30: 6 h of it, reasoned by elimination).
# One row when a reading's key fields change (at most every READING_MIN_GAP) and every
# READING_EVERY; pruned like the events (KEEP_SECONDS), at most READINGS_LIMIT rows.
READING_EVERY = 15 * 60
READING_MIN_GAP = 60
READINGS_LIMIT = 20000
READING_KEYS = ('runtimeVerified', 'status', 'trustLevel', 'authorized', 'currentModel')

CHANGE_KINDS = ('darkbloom', 'macos')
WATCHDOG_KINDS = (
    'promoted',
    'failed-start',
    'rollback',
    'rollback-refused',
    'quarantined',
    'installed',
    'update-refused',
)
LINKS = ('running', 'connected', 'authorized', 'runtime', 'model', 'base', 'paid')
OPEN = 'checking'
SYSTEM_VERSION = '/System/Library/CoreServices/SystemVersion.plist'
UPDATE_PREFS = '/Library/Preferences/com.apple.SoftwareUpdate.plist'
# A device profile's settings (read-only): they win over the local preference.
MANAGED_PREFS = '/Library/Managed Preferences/com.apple.SoftwareUpdate.plist'
SW_VERS = ('/usr/bin/sw_vers',)
BOOT_READ = ('/usr/sbin/sysctl', '-n', 'kern.boottime')
FILEVAULT_READ = ('/usr/bin/fdesetup', 'status')
# G1's scope reader in guardian_modes.py (read-only); the other names are accepted while G1
# settles on one, as guardian_verdict does.
SCOPE_READERS = ('scope', 'guardian_scope', 'current_scope', 'read_scope')

# Everything a user reads is plain (Review W2-C S6): no backticks, no snake_case, no internal
# terms, and no commands to type (Andrew, Oct 1 19:25: no Terminal for users): Start and Stop
# live in Model controls, Restart in Why not earning?; what has no button is said in words.
RESTART = 'restart Darkbloom (Stop, then Start in Model controls)'
UPDATE = 'update Darkbloom to its latest version'
# Under Darkbloom Autopilot BloomGauge never picks a model; its own restart (Restart Darkbloom
# in Why not earning?, Optimizer.restart_service: `darkbloom restart`) keeps Autopilot on and
# its model set (Review W2-C S3).
RESTART_AUTOPILOT = 'restart Darkbloom (Restart Darkbloom in Why not earning?; Autopilot stays on)'
# Why App Attest can't run, in words (daemon-state app_attest.availability_reason).
ATTEST_REASONS = {
    'is_supported_false': "macOS says it isn't available in this session",
    'not_app_bundle': "Darkbloom isn't running as its signed app",
}
# The link a failed check stopped at, for its "recovered" summary.
LINK_WORDS = {
    'running': "Darkbloom wasn't running",
    'connected': "Darkbloom wasn't connected",
    'authorized': "this Mac wasn't verified",
    'runtime': "this Mac's software wasn't counted as verified",
    'model': 'no model was loaded',
    'base': 'no base reward',
    'paid': 'no paid work',
}


# The runtime-unverified warning's fix (hotfix, Oct 8): BloomGauge's own restart comes first
# (StallControl.verify_check, stall_recovery.verify_due), then Darkbloom's own check, which is a
# button on this Mac's page on Darkbloom's website (there is no command for it). No Terminal, no
# restart steps to do. "Provider page" is Darkbloom's name for it, but this module's words stay
# plain (PlainWordsTests: no "provider"), so it names the page by what it is.
VERIFY_FIX = (
    'BloomGauge restarts Darkbloom automatically for a fresh session when this lasts 15 minutes. '
    "If that doesn't clear it, press Check serving verification on this Mac's page on "
    "Darkbloom's website."
)


def sentence(text):
    """'restart Darkbloom …' at the start of a sentence."""
    return text[:1].upper() + text[1:]


def restart_words(autopilot):
    """How to restart Darkbloom on this Mac: Model controls, or Why not earning?'s Restart
    under Autopilot."""
    return RESTART_AUTOPILOT if autopilot else RESTART


def no_command(raw, fix):
    """`fix` unless this Darkbloom can't take commands from other apps (0.9.15,
    autopilot.cant_take_commands): then only BK Main's sentence, no restart or start advice."""
    try:
        import autopilot as autopilot_core

        version = autopilot_core.cant_take_commands(raw if isinstance(raw, dict) else {})
    except Exception:
        return fix
    return autopilot_core.CANT_TAKE_TEXT % version if version and fix else fix


def update_after(autopilot):
    """Updating Darkbloom after that restart."""
    return UPDATE


def attest_fix(reason, autopilot=False):
    """Darkbloom's own fix for App Attest's `reason`, shortened (provider-swift
    AppAttestLocalDiagnosis.swift)."""
    if reason == 'is_supported_false':
        return (
            'Log in at the Mac (or with Screen Sharing), then %s, so it runs in a logged-in '
            'session; automatic login keeps that session after a restart. Also check that System '
            'Integrity Protection is on and Startup Security is set to Full Security.'
            % restart_words(autopilot)
        )
    return 'On macOS 27 or later, %s to get its signed app, then %s.' % (
        UPDATE,
        restart_words(autopilot),
    )


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


# --- versions and times -------------------------------------------------------------------

VERSION = re.compile(r'^v?(\d+(?:\.\d+){0,3})(-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$')
VERSION_TOKEN = re.compile(r'\bv?(\d+\.\d+(?:\.\d+){0,2}(?:-[0-9A-Za-z.-]+)?)\b')


def version_key(value):
    """A comparable key for '0.9.12', '0.9.12-rc1' (below 0.9.12) or '26.7.1'; None otherwise."""
    if not isinstance(value, str):
        return None
    match = VERSION.match(value.strip())
    if not match:
        return None
    numbers = [int(part) for part in match.group(1).split('.')]
    return tuple(numbers + [0] * (4 - len(numbers))) + (0 if match.group(2) else 1,)


def below(version, floor):
    a, b = version_key(version), version_key(floor)
    return a is not None and b is not None and a < b


def major(version):
    key = version_key(version)
    return key[0] if key else None


def clock(at):
    return time.strftime('%H:%M', time.localtime(at))


def when(at, now):
    """'03:10' today, 'Sep 27 22:56' on another day (local time)."""
    if not finite(at):
        return 'an unknown time'
    local = time.localtime(at)
    if finite(now) and time.localtime(now)[:3] == local[:3]:
        return clock(at)
    return '%s %d %s' % (time.strftime('%b', local), local.tm_mday, clock(at))


def duration(seconds):
    if not finite(seconds) or seconds < 0:
        return 'an unknown time'
    minutes = int(round(seconds / 60))
    if minutes < 1:
        return 'under a minute'
    if minutes < 60:
        return '%d min' % minutes
    hours, rest = divmod(minutes, 60)
    return '%d h %d min' % (hours, rest) if rest else '%d h' % hours


def iso_time(value):
    try:
        moment = datetime.strptime(value[:19], '%Y-%m-%dT%H:%M:%S')
    except (TypeError, ValueError):
        return None
    return moment.replace(tzinfo=timezone.utc).timestamp()


def names_of(model):
    return ' + '.join(members(model)) if model else 'your model'


# --- readers (pure parsers; every command they parse is read-only) --------------------------

WATCHDOG_LINE = re.compile(r'^\[(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z)\] watchdog: (.*)$')
# The formats Darkbloom's watchdog writes (provider-swift WatchdogRecoveryService.swift and
# WatchdogCommand.swift, 0.9.11).
WATCHDOG_EVENTS = (
    ('promoted', re.compile(r'^v(\S+) passed (\d+)s stabilization; promoted')),
    ('failed-start', re.compile(r'^v(\S+) failed start (\d+)/(\d+)')),
    ('rollback', re.compile(r'^quarantined v(\S+) and restored verified predecessor v(\S+)')),
    ('rollback-refused', re.compile(r'^rollback refused; current install preserved')),
    ('quarantined', re.compile(r'^v(\S+) remains quarantined')),
    ('installed', re.compile(r'^installed signed v(\S+) before restart')),
    ('update-refused', re.compile(r'^update (?:artifact|install) refused')),
)


def parse_watchdog(text):
    """Darkbloom's update gate from watchdog.log: [{'at', 'kind', 'version', 'detail'}], oldest
    first. Other lines (restarts of a provider that was down, the CLI's notices) are skipped."""
    out = []
    for line in (text or '').splitlines():
        match = WATCHDOG_LINE.match(line.strip())
        if not match:
            continue
        at = iso_time(match.group(1))
        if at is None:
            continue
        message = match.group(2).strip()
        for kind, pattern in WATCHDOG_EVENTS:
            hit = pattern.match(message)
            if not hit:
                continue
            version, detail = '', {}
            if kind == 'promoted':
                version, detail = hit.group(1), {'stabilization': int(hit.group(2))}
            elif kind == 'failed-start':
                version = hit.group(1)
                detail = {'attempt': int(hit.group(2)), 'limit': int(hit.group(3))}
            elif kind == 'rollback':
                version, detail = hit.group(1), {'restored': hit.group(2)}
            elif kind in ('quarantined', 'installed'):
                version = hit.group(1)
            if kind in ('rollback-refused', 'quarantined', 'update-refused'):
                detail['message'] = message[:200]
            out.append({'at': at, 'kind': kind, 'version': version, 'detail': detail})
            break
    return out


BOX = re.compile('[\u2500-\u257f]')


def parse_cli(stdout, stderr):
    """`darkbloom --version`: the installed CLI's version (the first stdout line) and its notices,
    [{'id', 'text', ...}]: 'mdm-phase-out' (the macOS upgrade notice every CLI command prints
    before macOS 27), 'update-available' (the update banner: recognized so it never shows as a
    'cli-warning', and not passed on, since read_cli runs without the CLI's update check),
    'cli-warning' (anything else)."""
    lines = (stdout or '').strip().splitlines()
    found = VERSION_TOKEN.search(lines[0]) if lines else None
    version = found.group(1) if found and version_key(found.group(1)) else None
    groups = []
    for line in lines[1:] + (stderr or '').splitlines():
        line = BOX.sub('', line).strip()
        if not line:
            continue
        if line.startswith(('Warning:', 'Update available')) or not groups:
            groups.append([line])
        else:
            groups[-1].append(line)
    notices = []
    for group in groups:
        text = ' '.join(group)[:600]
        if text.startswith('Warning: This Mac is running macOS'):
            shown = re.search(r'running macOS (\d+(?:\.\d+)*)', text)
            notices.append(
                {'id': 'mdm-phase-out', 'text': text, 'macos': shown.group(1) if shown else None}
            )
        elif text.startswith('Update available'):
            versions = VERSION_TOKEN.findall(group[0])
            latest = versions[-1] if versions else None
            notices.append({'id': 'update-available', 'text': text, 'version': latest})
        else:
            notices.append({'id': 'cli-warning', 'text': text})
    return {'version': version, 'notices': notices}


def system_version(version, build, extra=None):
    if not version_key(version):
        return None
    return {
        'version': version.strip(),
        'build': build.strip() if isinstance(build, str) and build.strip() else None,
        'extra': extra.strip() if isinstance(extra, str) and extra.strip() else None,
    }


def parse_sw_vers(text):
    """`sw_vers`: {'version', 'build', 'extra'} or None."""
    fields = {}
    for line in (text or '').splitlines():
        key, sep, value = line.partition(':')
        if sep:
            fields[key.strip()] = value.strip()
    return system_version(
        fields.get('ProductVersion'), fields.get('BuildVersion'), fields.get('ProductVersionExtra')
    )


def shown_macos(reading):
    """'26.7.1', or '26.3.1 (a)' with a Rapid Security Response."""
    if not isinstance(reading, dict) or not reading.get('version'):
        return None
    return reading['version'] + (' ' + reading['extra'] if reading.get('extra') else '')


def parse_boottime(text):
    """`sysctl -n kern.boottime`: '{ sec = 1789129248, usec = 598154 } Thu Sep 10 ...'."""
    found = re.search(r'sec\s*=\s*(\d+)', text or '')
    return float(found.group(1)) if found else None


def parse_filevault(text):
    if not isinstance(text, str):
        return None
    if text.startswith('FileVault is On'):
        return True
    if text.startswith('FileVault is Off'):
        return False
    return None


def pending_macos(prefs, os_major, managed=None):
    """macOS updates waiting in Software Update (com.apple.SoftwareUpdate.plist): the first
    within the running major version (automatic installs stay within it) and the first major
    upgrade offered, and whether macOS installs updates on its own. `managed`: the same
    preference set by a device profile (/Library/Managed Preferences), which wins when it sets
    AutomaticallyInstallMacOSUpdates ('managed' True): a missing local key isn't "off" then."""
    out = {'minor': None, 'minorVersion': None, 'major': None, 'majorVersion': None}
    out['autoInstall'] = (
        prefs.get('AutomaticallyInstallMacOSUpdates') is True if isinstance(prefs, dict) else None
    )
    enforced = (
        managed.get('AutomaticallyInstallMacOSUpdates') if isinstance(managed, dict) else None
    )
    out['managed'] = isinstance(enforced, bool)
    if out['managed']:
        out['autoInstall'] = enforced
    updates = prefs.get('RecommendedUpdates') if isinstance(prefs, dict) else None
    for update in updates if isinstance(updates, list) else []:
        if not isinstance(update, dict) or update.get('MobileSoftwareUpdate') is not True:
            continue
        name, version = update.get('Display Name'), update.get('Display Version')
        if not isinstance(name, str) or not name.strip() or major(version) is None:
            continue
        if os_major is None:
            continue
        if major(version) == os_major and out['minor'] is None:
            out['minor'], out['minorVersion'] = name.strip()[:60], version
        elif major(version) > os_major and out['major'] is None:
            out['major'], out['majorVersion'] = name.strip()[:60], version
    return out


def parse_auto_update(text):
    """provider.toml `[provider] auto_update` (Darkbloom's default is on); None if unreadable."""
    if not isinstance(text, str):
        return None
    section, value = '', None
    for line in text.splitlines():
        line = line.split('#', 1)[0].strip()
        if not line:
            continue
        if line.startswith('['):
            section = line.strip('[] ').strip()
            continue
        key, sep, raw = line.partition('=')
        key = key.strip()
        if sep and (
            (section == 'provider' and key == 'auto_update')
            or (not section and key == 'provider.auto_update')
        ):
            raw = raw.strip().lower()
            if raw in ('true', 'false'):
                value = raw == 'true'
    return True if value is None else value


def read_json(path, limit=JSON_LIMIT):
    """A small JSON object from one of Darkbloom's files, or None (read-only)."""
    try:
        with open(path, 'rb') as handle:
            data = handle.read(limit + 1)
        if len(data) > limit:
            return None
        value = json.loads(data)
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def read_plist(path):
    try:
        with open(path, 'rb') as handle:
            value = plistlib.load(handle)
    except Exception:
        return None
    return value if isinstance(value, dict) else None


def run(runner, args, env=None):
    """A read-only command's CompletedProcess (text), or None when it can't run in time."""
    try:
        return runner(
            list(args),
            capture_output=True,
            text=True,
            errors='replace',
            timeout=READ_TIMEOUT,
            stdin=subprocess.DEVNULL,
            env=env,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def read_macos(runner=subprocess.run, path=SYSTEM_VERSION):
    """The running macOS: SystemVersion.plist (what `sw_vers` reads), else `sw_vers` itself."""
    data = read_plist(path)
    if data:
        reading = system_version(
            data.get('ProductVersion'),
            data.get('ProductBuildVersion'),
            data.get('ProductVersionExtra'),
        )
        if reading:
            return reading
    result = run(runner, SW_VERS)
    return parse_sw_vers(result.stdout) if result is not None and result.returncode == 0 else None


# --- daemon-state -------------------------------------------------------------------------


def trust_of(raw):
    trust = raw.get('trust') if isinstance(raw, dict) else None
    return trust if isinstance(trust, dict) else {}


def authorization_of(raw):
    authorization = trust_of(raw).get('authorization')
    return authorization if isinstance(authorization, dict) else {}


def attest_of(raw):
    attest = raw.get('app_attest') if isinstance(raw, dict) else None
    return attest if isinstance(attest, dict) else {}


def serving_authorized(raw):
    """daemon_authorized, and never with the authorization path 'none': a legacy-verified Mac
    lost its authorization that way on 0.9.7 (#1163) while its console said all was well."""
    return daemon_authorized(raw) and authorization_of(raw).get('path') != 'none'


def attest_pending(row):
    """Darkbloom's "Serving verification pending" for a /v1/stats row as on_network keeps it
    (d-inference e3575b9, Oct 8): trust_level self_signed and the App Attest state anything but
    verified (pending, unsupported, revoked, expired, or none), while the row is online or
    serving. A legacy-verified Mac (legacy state verified) still serves, so it isn't pending."""
    return bool(
        isinstance(row, dict)
        and row.get('trustLevel') == 'self_signed'
        and row.get('appAttest') != 'verified'
        and row.get('legacy') != 'verified'
        and row.get('status') in ('online', 'serving')
    )


def session_id(raw):
    value = authorization_of(raw).get('session_id')
    return value if isinstance(value, str) and value else None


def stopped_on_purpose(raw, marker, now):
    """Darkbloom isn't running and its last process ended on a lifecycle command (`darkbloom
    stop`, the Darkbloom app's Pause) rather than a crash or an update."""
    if state_fresh(raw, now) or not isinstance(marker, dict):
        return False
    return marker.get('state') == 'clean' and marker.get('exit_cause') == 'lifecycle_command'


def start_reason(raw):
    """Why daemon-state says this provider process started, or None."""
    process = attest_of(raw).get('process')
    reason = process.get('start_reason') if isinstance(process, dict) else None
    return reason if isinstance(reason, str) else None


def model_of(raw):
    if not isinstance(raw, dict):
        return None
    return selection_key(observed_models(raw.get('advertised_models'))) or (
        raw.get('current_model') if isinstance(raw.get('current_model'), str) else None
    )


# --- advice -------------------------------------------------------------------------------


def attest_readiness(raw, macos, notice=None, major_offer=None, filevault=None, autopilot=False):
    """The macOS 26 -> 27 App Attest outlook for this Mac, as a warning, or None.

    Never suggests removing Darkbloom's MDM profile unless the coordinator reports
    mdm_removal_ready on an App Attest authorization (what `darkbloom unenroll` checks).
    `autopilot`: Darkbloom Autopilot chooses this Mac's models (autopilot_on), so a restart is
    Terminal's, never Model controls'."""
    if not isinstance(raw, dict) or not raw:
        return None
    authorization = authorization_of(raw)
    path = authorization.get('path')
    ready = authorization.get('mdm_removal_ready') is True
    reason = attest_of(raw).get('availability_reason')
    reason = reason if isinstance(reason, str) and reason else None
    os_major = major(macos)
    quote = notice.get('text') if isinstance(notice, dict) else None
    if reason == 'os_below_27' or (os_major is not None and os_major < APP_ATTEST_MACOS):
        shown = macos or (notice or {}).get('macos')
        shown = 'macOS %s' % shown if shown else 'an older macOS'
        relies = (
            'is verified through'
            if path == 'legacy' or trust_of(raw).get('trust_level') == 'hardware'
            else 'relies on'
        )
        fix = (
            'Upgrade to macOS 27 when you can be at the Mac: the upgrade restarts it'
            + (', and with FileVault on it waits for your login' if filevault is True else '')
            + '. Keep the Darkbloom profile installed, also after the upgrade, until Darkbloom '
            'says the move to App Attest is ready.'
        )
        if major_offer:
            fix += ' %s is already offered in Software Update.' % major_offer
        return {
            'id': 'mdm-phase-out',
            'level': 'warn',
            'title': 'macOS 27 needed to keep earning',
            'text': 'Darkbloom is retiring its profile check (MDM), which this Mac %s. Its '
            "replacement, Apple's App Attest, needs macOS 27, and this Mac runs %s. Once the "
            'profile check ends, a Mac on macOS 26 gets no work and no base reward.'
            % (relies, shown),
            'fix': fix,
            'quote': quote,  # Darkbloom's own words, as the CLI prints them (not shown)
            'source': 'darkbloom-cli' if quote else 'daemon-state',
        }
    if reason:
        serving = serving_authorized(raw)
        why = ATTEST_REASONS.get(reason)
        return {
            'id': 'app-attest-unavailable',
            'level': 'warn' if serving else 'problem',
            'title': "App Attest isn't available on this Mac",
            'text': "Darkbloom can't use Apple's App Attest on this Mac%s. %s"
            % (
                ': %s' % why if why else '',
                'This Mac still serves through the Darkbloom profile (MDM), which Darkbloom is '
                'retiring.'
                if serving
                else "Until it can, Darkbloom doesn't let this Mac serve: no work and no base "
                'reward.',
            ),
            'fix': attest_fix(reason, autopilot) + ' Keep the Darkbloom profile installed.',
            'quote': None,
            'source': 'daemon-state',
        }
    if os_major is None:
        return None
    if path == 'app_attest':
        if not ready:
            return None  # serving through App Attest: nothing to do
        return {
            'id': 'mdm-removal-ready',
            'level': 'info',
            'title': 'The Darkbloom profile is no longer needed',
            'text': 'This Mac is verified through App Attest, and Darkbloom says its profile '
            "isn't needed here anymore.",
            'fix': 'Optional: the profile can be removed now. Nothing changes for earning while '
            'it stays.',
            'quote': None,
            'source': 'daemon-state',
        }
    if path == 'legacy':
        return {
            'id': 'app-attest-pending',
            'level': 'warn',
            'title': 'Still verified through the Darkbloom profile',
            'text': 'This Mac runs macOS %s but is still verified through the Darkbloom profile '
            "(MDM), which Darkbloom is retiring; App Attest hasn't taken over yet." % macos,
            'fix': 'Keep the Darkbloom profile installed. App Attest needs someone logged in at '
            'the Mac, and automatic login keeps that after a restart.',
            'quote': None,
            'source': 'daemon-state',
        }
    return None


def restart_heads_up(pending, filevault):
    """A macOS update installs on its own and FileVault is on: the Mac will wait at the login
    window after that restart. A warning, or None."""
    pending = pending or {}
    name = pending.get('minor')
    if not name or pending.get('autoInstall') is not True or filevault is not True:
        return None
    return {
        'id': 'macos-restart-filevault',
        'level': 'warn',
        'title': 'A macOS update will restart this Mac',
        'text': '%s is set to install by itself, which restarts this Mac. With FileVault on, '
        'this Mac then waits for your login and earns nothing until you log in.' % name,
        'fix': "Install it yourself while you're at the Mac (System Settings → General → "
        'Software Update), and log in right after the restart.',
        'quote': None,
        'source': 'macos',
        'update': name,
    }


def problem_for(link, raw, change, watchdog, model, now=None, autopilot=False):
    """(text, fix) for the first link that failed after a change, in plain words: what happened
    and what to do (Review W2-C S6). With other Macs on the account, 'base' is this Mac's own
    readiness, not a base reward. `autopilot`: Darkbloom Autopilot chooses this Mac's models
    (autopilot_on), so no advice goes through Model controls, where a Start picks a model, and
    none promises BloomGauge's test request or restart, which step back then (Review W2-C S3)."""
    darkbloom = change['kind'] == 'darkbloom'
    since = 'since the update' if darkbloom else 'since the macOS update'
    after = 'after the update' if darkbloom else 'after the macOS update'
    restart = restart_words(autopilot)
    # Under Autopilot, Model controls' Start is refused while enrolled (Optimizer.command's
    # guard) and Why not earning?'s Restart needs a running Darkbloom: no button to name yet.
    start = 'ask in Darkbloom’s Slack' if autopilot else 'start it in Model controls'
    if link == 'running':
        failed = [e for e in watchdog if e['kind'] == 'failed-start']
        if failed:
            last = failed[-1]['detail']
            return (
                "Darkbloom isn't running %s: the new version failed to start (try %s of %s)."
                % (after, last.get('attempt', '?'), last.get('limit', 3)),
                'Darkbloom tries again by itself and goes back to the previous version after 3 '
                'failed starts. If it stays down, %s.' % start,
            )
        return ("Darkbloom isn't running %s." % after, 'If it stays down, %s.' % start)
    if link == 'connected':
        return (
            "Darkbloom isn't connected to its network %s." % after,
            "Check this Mac's internet connection. If it stays offline, %s." % restart,
        )
    if link == 'authorized':
        level = trust_of(raw).get('trust_level')
        reason = attest_of(raw).get('availability_reason')
        attest = (
            attest_fix(reason, autopilot)
            if isinstance(reason, str) and reason and reason != 'os_below_27'
            else None
        )
        if level == 'self_signed':
            # Secure Enclave verified, the MDM check or App Attest lease still to come.
            later = 'at %s' % when(now + 1800, now) if finite(now) else 'in 30 minutes'
            return (
                "Darkbloom hasn't finished verifying this Mac %s, so it gets no work or base "
                'reward.' % after,
                attest
                or "Keep the Darkbloom profile installed. If it's still waiting %s, %s."
                % (later, restart),
            )
        if authorization_of(raw).get('path') == 'none':
            return (
                "Darkbloom hasn't cleared this Mac to serve %s, so it gets no work or base reward."
                % after,
                attest
                or "%s. If that doesn't help in 10 minutes, %s."
                % (sentence(restart), update_after(autopilot)),
            )
        return (
            "Darkbloom doesn't let this Mac serve %s, so it gets no work or base reward." % after,
            attest
            or '%s; that clears most causes. If it doesn’t, ask in Darkbloom’s Slack.'
            % sentence(restart),
        )
    if link == 'runtime':
        return (
            "Darkbloom's network doesn't count this Mac's software as verified, so it gets no "
            'work or base reward.',
            "%s. If that doesn't clear it, %s." % (sentence(restart), update_after(autopilot)),
        )
    if link == 'model':
        return (
            'No model is loaded %s, so this Mac earns nothing.' % after,
            "With Darkbloom Autopilot on, BloomGauge can't start a model here. If it stays "
            "empty, check Autopilot's model set."
            if autopilot
            else 'Start your model in Model controls.',
        )
    if link == 'base':
        if (change.get('detail') or {}).get('accountShared'):
            return (
                "BloomGauge hasn't seen this Mac ready to serve %s, though Darkbloom runs with a "
                'model loaded.' % since,
                'Darkbloom may not count this Mac as ready yet. If this lasts, %s.' % restart,
            )
        return (
            "Darkbloom hasn't paid this Mac a base reward %s, though BloomGauge's other checks "
            'pass.' % since,
            # Under Autopilot BloomGauge can't change its models (or their memory).
            'Darkbloom may not count this Mac as ready yet. If this lasts, %s.' % restart
            if autopilot
            else 'Darkbloom may not count this Mac as ready yet (its memory may be too full). If '
            'this lasts, %s.' % restart,
        )
    return (
        'No paid work %s, though %s has demand.' % (since, names_of(model)),
        "Darkbloom Autopilot is on for this Mac, so BloomGauge doesn't step in. If "
        'this lasts, %s.' % restart
        if autopilot
        else 'With Keep this Mac earning on, BloomGauge tries a test request, then a restart, if '
        'this lasts. Or restart Darkbloom yourself: Stop, then Start in Model controls.',
    )


def alert_body(text, fix):
    body = ('%s %s' % (text, fix or '')).strip()
    if len(body) <= ALERT_LENGTH:
        return body
    body = '%s Open BloomGauge for the fix.' % text
    return body if len(body) <= ALERT_LENGTH else text[: ALERT_LENGTH - 1] + '…'


def watched(detail, now):
    """A failed check is still current: watched for recovery, and the route's 'problem'."""
    settled = detail.get('settledAt')
    return finite(settled) and 0 <= now - settled <= RECOVERY_SECONDS


# --- the table ------------------------------------------------------------------------------


def ensure_table(history):
    with history.lock:
        history.db.executescript("""
            CREATE TABLE IF NOT EXISTS guardian_release_events(
                id INTEGER PRIMARY KEY, at REAL, kind TEXT, version TEXT, previous TEXT,
                status TEXT, detail TEXT);
            CREATE UNIQUE INDEX IF NOT EXISTS guardian_release_event_key
                ON guardian_release_events(kind, version, at);
            CREATE INDEX IF NOT EXISTS guardian_release_event_time
                ON guardian_release_events(at);
            CREATE TABLE IF NOT EXISTS guardian_release_readings(
                at REAL PRIMARY KEY, data TEXT);
        """)
        history.db.commit()


COLUMNS = 'id,at,kind,version,previous,status,detail'


def row_dict(row):
    try:
        detail = json.loads(row[6]) if row[6] else {}
    except ValueError:
        detail = {}
    return {
        'id': row[0],
        'at': row[1],
        'kind': row[2],
        'version': row[3] or '',
        'previous': row[4] or None,
        'status': row[5] or '',
        'detail': detail if isinstance(detail, dict) else {},
    }


def check_start(row):
    """When this change's check began observing: its `at`, unless that moved earlier to the
    update's promotion (detail checkFrom, Review N4), which BloomGauge didn't watch."""
    start = row['detail'].get('checkFrom')
    return start if finite(start) else row['at']


def release_events(history, start, end, kinds=None):
    """Release events with start <= at < end, oldest first (for the verdict and the report card)."""
    kinds = tuple(kinds or CHANGE_KINDS + WATCHDOG_KINDS)
    with history.lock:
        rows = history.db.execute(
            'SELECT %s FROM guardian_release_events WHERE at>=? AND at<? AND kind IN (%s) '
            'ORDER BY at,id' % (COLUMNS, ','.join('?' * len(kinds))),
            (start, end, *kinds),
        ).fetchall()
    return [row_dict(r) for r in rows]


def release_readings(history, start, end):
    """Saved Darkbloom status readings with start <= at < end, oldest first: [{'at', ...}] (see
    ReleaseGuard.save_reading). Read-only; [] when there are none or the table is missing."""
    try:
        with history.lock:
            rows = history.db.execute(
                'SELECT at,data FROM guardian_release_readings WHERE at>=? AND at<? ORDER BY at',
                (start, end),
            ).fetchall()
    except sqlite3.Error:
        return []
    out = []
    for at, text in rows:
        try:
            data = json.loads(text) if text else {}
        except ValueError:
            continue
        if isinstance(data, dict):
            out.append({**data, 'at': at})
    return out


def problem_alerted(history, since, until):
    """Whether this module sent this Mac a problem alert in [since, until] about a problem that
    still stands: a check that failed and hasn't recovered, or the version floor. The stall
    ladder skips its hold notice for such a no-work spell (stall_control.send_pending, Review
    W2-B N3): one incident, one alert. Read-only; False when it can't tell."""
    if not (finite(since) and finite(until)) or since > until:
        return False
    try:
        with history.lock:
            rows = history.db.execute(
                'SELECT detail FROM guardian_release_events WHERE status=? AND kind IN (?,?) AND '
                'at>=? AND at<=?',
                ('failed', *CHANGE_KINDS, since - GIVE_UP_SECONDS - ALERT_FRESH, until),
            ).fetchall()
        saved = history.cache(STATE_KEY)
    except (sqlite3.Error, ValueError, TypeError):
        return False
    for (text,) in rows:
        try:
            detail = json.loads(text) if text else {}
        except ValueError:
            continue
        at = detail.get('alertAt') if isinstance(detail, dict) else None
        if detail.get('alert') == 'sent' and finite(at) and since <= at <= until:
            return True
    told = saved.get('toldAt') if isinstance(saved, dict) else None
    at = told.get('below-minimum') if isinstance(told, dict) else None
    return finite(at) and since <= at <= until


# --- wiring helpers -------------------------------------------------------------------------


MODES = []  # guardian_modes, or None without it: looked up once, not on every pass


def modes_module():
    if not MODES:
        try:
            import guardian_modes
        except ImportError:
            guardian_modes = None
        MODES.append(guardian_modes)
    return MODES[0]


def guardian_scope(settings):
    """G1's Guardian scope (guardian_modes.py, private) from the optimizer's saved settings, or
    None without G1. 'stopped': the user wants Darkbloom to stay stopped."""
    guardian_modes = modes_module()
    if guardian_modes is None:
        return None
    for name in SCOPE_READERS:
        read = getattr(guardian_modes, name, None)
        if not callable(read):
            continue
        try:
            try:
                value = read(settings)
            except TypeError:
                value = read()
        except Exception:
            log.debug('Guardian scope unavailable', exc_info=True)
            return None
        value = value.get('scope') if isinstance(value, dict) else value
        return value if isinstance(value, str) else None
    return None


def autopilot_on(raw, scope=None):
    """Darkbloom Autopilot chooses this Mac's models: G1's scope says so, or daemon-state does
    (guardian_modes.autopilot with G1; without it the same lenient read, as guardian_fit does).
    BloomGauge then sends no model command, and its advice never goes through Model controls."""
    if scope == 'autopilot':
        return True
    guardian_modes = modes_module()
    read = getattr(guardian_modes, 'autopilot', None) if guardian_modes is not None else None
    if callable(read):
        try:
            return bool(read(raw))
        except Exception:
            log.debug('Autopilot reading unavailable', exc_info=True)
    if not isinstance(raw, dict):
        return False
    snapshot = raw.get('autopilot_state', raw.get('autopilot'))  # 0.9.16 renamed it
    if isinstance(snapshot, dict) and isinstance(snapshot.get('enabled'), bool):
        return snapshot['enabled']
    if isinstance(snapshot, bool):
        return snapshot
    phase = raw.get('autopilot_phase', raw.get('autopilotPhase'))
    return isinstance(phase, str) and phase.strip().lower() not in ('', 'off', 'disabled', 'none')


def verdict_now(verdict, now):
    """guardian_verdict's latest verdict without computing one (it refreshes itself every minute),
    or None when that module isn't running or its result is stale."""
    result = getattr(verdict, 'result', None) if verdict is not None else None
    if not isinstance(result, dict) or not isinstance(result.get('verdict'), dict):
        return None
    at = result.get('at', result['verdict'].get('at'))
    if not finite(at) or not -5 <= now - at <= VERDICT_FRESH:
        return None
    return result['verdict']


def verdict_base(verdict, now):
    """Whether Darkbloom pays this account base rewards, from the same fresh verdict: its
    ledger's baseReward (any base row in 30 days; Macs under 24 GB never get one). None when
    unknown."""
    if verdict_now(verdict, now) is None:
        return None
    ledger = verdict.result.get('ledger')
    value = ledger.get('baseReward') if isinstance(ledger, dict) else None
    return value if isinstance(value, bool) else None


def power_now(power):
    """guardian_power's FileVault and pending-update readings, or None without that module."""
    if power is None:
        return None
    prefs = getattr(power, 'prefs', None)
    prefs = prefs if isinstance(prefs, dict) else {}
    filevault = getattr(power, 'filevault', None)
    update, automatic = prefs.get('update'), prefs.get('autoInstall')
    return {
        'fileVault': filevault if isinstance(filevault, bool) else None,
        'update': update if isinstance(update, str) else None,
        'autoInstall': automatic if isinstance(automatic, bool) else None,
    }


# --- the guard ----------------------------------------------------------------------------


class ReleaseGuard:
    """Darkbloom and macOS changes, their post-change checks, standing warnings and alerts.

    context(now) -> {'account', 'device' (this Mac's device key when the account's live
    identity matches), 'raw' (daemon-state; read from home when missing), 'marker'
    (provider-run.json; likewise), 'scope' (G1), 'verdict' (guardian_verdict's latest
    verdict), 'baseReward' (its ledger: the account gets base rewards), 'outage'
    (network_health), 'power' (the GuardianPower object)}; missing keys mean unknown. It is
    called without this object's lock held."""

    def __init__(
        self,
        history,
        alerts=None,
        home=None,
        context=None,
        runner=subprocess.run,
        clock=time.time,
        os_reader=None,
        update_prefs=UPDATE_PREFS,
        self_ids=None,
        managed_prefs=MANAGED_PREFS,
    ):
        self.h, self.alerts = history, alerts
        self.home = pathlib.Path(home) if home else None
        self.context = context or (lambda now: {})
        self.runner, self.clock = runner, clock
        self.os_reader = os_reader or (lambda: read_macos(self.runner))
        self.update_prefs = update_prefs
        self.managed_prefs = managed_prefs
        self.self_ids = self_ids
        self.lock = threading.RLock()
        self.born = clock()
        self.last_tick = None
        self.awake_pending = 0.0
        self.due_at = {}
        self.watchdog_key = None
        self.macos = None  # the latest reading
        self.cli = None  # parse_cli() plus 'at'
        self.cli_ahead_since = None
        self.prefs = None  # pending_macos() plus 'at'
        self.auto_update = None
        self.filevault = None
        self.session = None  # this Mac's current session id (daemon-state)
        self.stats = None  # this Mac's /v1/stats row: {'at', 'id', 'runtimeVerified', ...}
        self.runtime_strikes = 0
        # Hotfix (Oct 8): Darkbloom's "Serving verification pending" (d-inference e3575b9): the
        # row's trust_level self_signed with its App Attest state anything but verified, while
        # online. Counted like runtime_strikes; since: the first fetch of the current streak.
        self.pending_strikes = 0
        self.unverified_since = None
        self.retro = {}  # promotion event id -> summary
        self.shared_cache = (None, None, False)  # (checked at, (account, device), shared)
        self.snapshot = None
        self.caught_up = None  # (version, started_at) missed_change last looked at
        self.reading = None  # the last saved status reading: (at, its key fields)
        ensure_table(history)
        self.state = self.load_state()

    # --- persisted state ---

    def load_state(self):
        try:
            saved = self.h.cache(STATE_KEY)
        except (ValueError, TypeError):
            saved = None
        saved = saved if isinstance(saved, dict) else {}
        told = saved.get('told') if isinstance(saved.get('told'), dict) else {}
        told_at = saved.get('toldAt') if isinstance(saved.get('toldAt'), dict) else {}

        def part(name):
            return saved.get(name) if isinstance(saved.get(name), dict) else None

        return {
            'darkbloom': part('darkbloom'),
            'macos': part('macos'),
            'told': {
                k: [x for x in v if isinstance(x, str)][-TOLD_LIMIT:]
                for k, v in told.items()
                if isinstance(k, str) and isinstance(v, list)
            },
            # When each standing warning's alert last went out (problem_alerted, N3).
            'toldAt': {k: v for k, v in told_at.items() if isinstance(k, str) and finite(v)},
            'day': saved.get('day') if isinstance(saved.get('day'), str) else None,
            'count': saved.get('count') if type(saved.get('count')) is int else 0,
            'prunedAt': saved.get('prunedAt') if finite(saved.get('prunedAt')) else None,
        }

    def save_state(self):
        with self.h.lock:
            self.h.cache(STATE_KEY, self.state)

    def due(self, name, every, now):
        at = self.due_at.get(name)
        if at is None or not 0 <= now - at < every:
            self.due_at[name] = now
            return True
        return False

    # --- the /v1/stats listener ---

    def on_network(self, key, data, at):
        """Network.listeners hook: this Mac's session in every successful /v1/stats fetch."""
        if key != 'stats' or not isinstance(data, dict):
            return
        providers = data.get('providers')
        if not isinstance(providers, list):
            return
        with self.lock:
            session = self.session
        ids = {session} if session else set()
        if self.self_ids is not None:
            try:
                ids.update(i for i in self.self_ids() or () if isinstance(i, str) and i)
            except Exception:
                log.debug('Own provider ids unavailable', exc_info=True)
        mine = [p for p in providers if isinstance(p, dict) and p.get('id') in ids] if ids else []
        if not mine:
            return
        # The current session when it is listed, else the most recently challenged of this Mac's.
        mine.sort(
            key=lambda p: (p.get('id') == session, str(p.get('last_challenge_verified') or ''))
        )
        p = mine[-1]
        verification = p.get('verification') if isinstance(p.get('verification'), dict) else {}

        def state(name):
            part = verification.get(name)
            return part.get('state') if isinstance(part, dict) else None

        def text(name):
            return p.get(name) if isinstance(p.get(name), str) else None

        row = {
            'at': at,
            'id': p.get('id'),
            'runtimeVerified': p.get('runtime_verified')
            if isinstance(p.get('runtime_verified'), bool)
            else None,
            'status': text('status'),
            'trustLevel': text('trust_level'),
            'failedChallenges': p.get('failed_challenges')
            if finite(p.get('failed_challenges'))
            else None,
            'lastChallengeVerified': text('last_challenge_verified'),
            'osVersion': text('os_version'),
            'appAttest': state('app_attest'),
            'legacy': state('legacy'),
            # The model Darkbloom's network lists for this Mac: its own view of "model loaded",
            # which can differ from the local one (Sep 30: loaded here, not routable there).
            'currentModel': (text('current_model') or '')[:200] or None,
            'authorized': stats_authorized(p),
        }
        with self.lock:
            same = (self.stats or {}).get('id') == row['id']
            if row['runtimeVerified'] is False:
                self.runtime_strikes = self.runtime_strikes + 1 if same else 1
            else:
                self.runtime_strikes = 0
            if attest_pending(row):
                self.pending_strikes = self.pending_strikes + 1 if same else 1
            else:
                self.pending_strikes = 0
            unverified = row['runtimeVerified'] is False or attest_pending(row)
            if not unverified:
                self.unverified_since = None
            elif not same or self.unverified_since is None:
                self.unverified_since = at
            self.stats = row

    def verify_reading(self, now):
        """This Mac's /v1/stats row for the stall ladder's serving-verification restart
        (StallControl.verify_check), or None when there is none or it is older than STATS_FRESH:
        a copy of the row with 'runtimeStrikes' and 'pendingStrikes' (fetches in a row, same
        session, with runtime_verified false / App Attest pending), 'since' (the first fetch of
        that streak) and 'macos' (the major macOS version read here, or None). Read only."""
        with self.lock:
            stats = copy.deepcopy(self.stats)
            if not stats or not finite(stats.get('at')) or not 0 <= now - stats['at'] <= STATS_FRESH:
                return None
            stats.update(
                runtimeStrikes=self.runtime_strikes,
                pendingStrikes=self.pending_strikes,
                since=self.unverified_since,
                macos=major((self.macos or {}).get('version')),
            )
        return stats

    # --- the loop ---

    def loop(self, stop, first_delay=20):
        delay = first_delay
        while not stop.wait(delay):
            delay = LOOP_SECONDS
            try:
                self.tick()
            except Exception:
                log.exception('Release guard check failed')

    def tick(self, now=None):
        now = self.clock() if now is None else now
        with self.lock:
            last, self.last_tick = self.last_tick, now
        gap = now - last if last is not None else None
        awake = gap if gap is not None and 0 < gap <= WAKE_GAP else 0
        try:
            ctx = self.context(now) or {}
        except Exception:
            log.exception('Release guard context unavailable')
            ctx = {}
        raw = ctx.get('raw') if isinstance(ctx.get('raw'), dict) else self.read_raw()
        marker = ctx['marker'] if 'marker' in ctx else self.read_marker()
        with self.lock:
            self.session = session_id(raw) or self.session
        installed = bool(raw) or self.binary_exists()
        if self.due('watchdog', WATCHDOG_EVERY, now):
            self.read_watchdog(now)
            self.settle_time(now)
        changed = self.detect_darkbloom(now, raw)
        if self.due('os', OS_EVERY if self.macos else OS_RETRY, now):
            self.detect_macos(now, raw, installed)
        if installed and (changed or self.due('cli', CLI_EVERY, now)):
            self.read_cli(now, raw)
        if self.due('prefs', PREFS_EVERY, now):
            self.read_prefs(now)
        power = power_now(ctx.get('power'))
        every = FILEVAULT_EVERY if self.filevault is not None else FILEVAULT_RETRY
        if power is None and installed and self.due('filevault', every, now):
            self.read_filevault()
        paused = (
            ctx.get('scope') == 'stopped'
            or (ctx.get('verdict') or {}).get('code') == 'paused'
            or stopped_on_purpose(raw, marker, now)
        )
        # A Darkbloom-wide problem (network_health) isn't this Mac's or the update's: the check
        # waits it out, as the watchdog and the restart budget do.
        outage = ctx.get('outage') if isinstance(ctx.get('outage'), dict) else None
        if not paused and not outage:
            self.awake_pending += awake
        if changed or self.due('check', CHECK_EVERY, now):
            self.evaluate(now, raw, ctx, paused, outage)
        self.save_reading(now, raw, ctx)
        if self.due('retro', RETRO_EVERY, now):
            self.refresh_retro(now, ctx.get('account') or '', ctx.get('device') or '')
        self.refresh_snapshot(now, raw, power, autopilot_on(raw, ctx.get('scope')))
        self.send_alerts(now, raw, ctx)
        if self.state['prunedAt'] is None or not 0 <= now - self.state['prunedAt'] < PRUNE_EVERY:
            self.prune(now)

    # --- reads ---

    def read_raw(self):
        if not self.home:
            return {}
        return read_json(self.home / '.darkbloom' / 'daemon-state.json') or {}

    def read_marker(self):
        return read_json(self.home / '.darkbloom' / 'provider-run.json') if self.home else None

    def binary(self):
        return self.home / '.darkbloom' / 'bin' / 'darkbloom' if self.home else None

    def binary_exists(self):
        binary = self.binary()
        return binary is not None and binary.exists()

    def read_watchdog(self, now):
        """New lines of Darkbloom's watchdog.log (its last READ_LIMIT bytes, re-read only when the
        file changed), recorded once each."""
        if not self.home:
            return
        path = self.home / '.darkbloom' / 'watchdog.log'
        try:
            stat = path.stat()
            key = (stat.st_mtime, stat.st_size)
            if key == self.watchdog_key:
                return
            with open(path, 'rb') as handle:
                if stat.st_size > READ_LIMIT:
                    handle.seek(-READ_LIMIT, 2)
                text = handle.read(READ_LIMIT).decode('utf-8', 'replace')
        except OSError:
            return
        self.watchdog_key = key
        events = [e for e in parse_watchdog(text) if e['at'] >= now - KEEP_SECONDS]
        if not events:
            return
        with self.h.lock:
            self.h.db.executemany(
                'INSERT OR IGNORE INTO guardian_release_events(at,kind,version,previous,status,'
                "detail) VALUES(?,?,?,NULL,'',?)",
                [(e['at'], e['kind'], e['version'], json.dumps(e['detail'])) for e in events],
            )
            self.h.db.commit()

    def read_cli(self, now, raw):
        """`darkbloom --version`: the installed CLI's version and its own warnings (stderr). No
        update check (DARKBLOOM_NO_UPDATE_CHECK) and no side effects; about 0.03 s."""
        if not self.binary_exists():
            return
        result = run(
            self.runner,
            (str(self.binary()), '--version'),
            env={**os.environ, 'DARKBLOOM_NO_UPDATE_CHECK': '1'},
        )
        if result is not None and result.returncode == 0:
            parsed = parse_cli(result.stdout, result.stderr)
            parsed['at'] = now
            with self.lock:
                self.cli = parsed
        config = raw.get('config_path') if isinstance(raw, dict) else None
        path = (
            pathlib.Path(config)
            if isinstance(config, str) and config
            else self.home / '.config' / 'darkbloom' / 'provider.toml'
        )
        try:
            with open(path, 'r', encoding='utf-8', errors='replace') as handle:
                self.auto_update = parse_auto_update(handle.read(64 * 1024))
        except OSError:
            self.auto_update = None

    def read_prefs(self, now):
        os_major = major((self.macos or {}).get('version'))
        prefs = read_plist(self.update_prefs) if self.update_prefs else None
        managed = read_plist(self.managed_prefs) if self.managed_prefs else None
        pending = pending_macos(prefs, os_major, managed)
        with self.lock:
            self.prefs = {**pending, 'at': now, 'readable': prefs is not None}

    def read_filevault(self):
        result = run(self.runner, FILEVAULT_READ)
        value = parse_filevault(result.stdout) if result is not None else None
        if value is not None or self.filevault is None:
            self.filevault = value

    def boot_time(self, raw):
        result = run(self.runner, BOOT_READ)
        ok = result is not None and result.returncode == 0
        boot = parse_boottime(result.stdout) if ok else None
        if boot is None:
            value = attest_of(raw).get('boot_time')
            boot = float(value) if finite(value) else None
        return boot

    # --- changes ---

    def detect_darkbloom(self, now, raw):
        """A new provider version in daemon-state: record it and open its check. True if so."""
        if not state_fresh(raw, now) or not version_key(raw.get('version')):
            return False
        version = raw['version'].strip()
        started = raw.get('started_at') if finite(raw.get('started_at')) else None
        previous = (self.state['darkbloom'] or {}).get('version')
        if previous == version:
            return self.missed_change(now, raw, version, started)
        self.state['darkbloom'] = {'version': version, 'startedAt': started, 'seenAt': now}
        self.save_state()
        if version_key(previous) is None:
            # The first reading, or a saved version that doesn't parse (a corrupt or hand-edited
            # cache): a new baseline, not a change (Review W2-B N2), unless the provider started
            # recently on a version other than the one before it (missed_change).
            return self.missed_change(now, raw, version, started)
        at = started if started is not None and started <= now + 5 else now
        self.read_watchdog(now)  # a rollback line lands just before its restart
        detail = {
            'source': 'daemon-state',
            'startReason': start_reason(raw),
            'model': model_of(raw),
        }
        # Updated while BloomGauge was closed, and restarted since (a model switch): the update's
        # start is its promotion's (Review N4). Never later; no line yet waits for one.
        began = self.promoted_start(version, now)
        if began is not None and began < at - SAME_START:
            detail['checkFrom'], at = at, began  # the check still starts now
        elif began is None:
            detail['promotionWaitUntil'] = now + PROMOTION_WAIT
        detail['change'] = self.change_kind(version, previous, at, now)
        self.open_change('darkbloom', version, previous, at, now, detail)
        return True

    def change_kind(self, version, previous, at, now):
        """'update', 'rollback' (Darkbloom's watchdog restored `version`) or 'downgrade'."""
        if version_key(version) > version_key(previous):
            return 'update'
        rollbacks = self.watchdog_rows(('rollback',), at - 3 * 3600, now + 60)
        if any(
            r['version'] == previous and r['detail'].get('restored') == version for r in rollbacks
        ):
            return 'rollback'
        return 'downgrade'

    def budget_change(self, version):
        """The restart budget's record of the change to `version` (it watches daemon-state live
        and keeps its newest change: "v0.9.12 replaced v0.9.11"): (previous, at) or None."""
        try:
            saved = self.h.cache(BUDGET_KEY)
        except (ValueError, TypeError, sqlite3.Error):
            return None
        seen = saved.get('version') if isinstance(saved, dict) else None
        change = seen.get('change') if isinstance(seen, dict) else None
        what = change.get('what') if isinstance(change, dict) else None
        match = BUDGET_REPLACED.match(what.strip()) if isinstance(what, str) else None
        if not match or match.group(1) != version or not finite(change.get('at')):
            return None
        if not version_key(match.group(2)) or match.group(2) == version:
            return None
        return match.group(2), change['at']

    def version_before(self, at):
        """The newest version recorded here as running before `at`: a change row, a watchdog
        promotion, or the version a watchdog rollback restored. None when there is none."""
        with self.h.lock:
            found = self.h.db.execute(
                'SELECT %s FROM guardian_release_events WHERE at<=? AND kind IN (?,?,?) '
                'ORDER BY at DESC,id DESC LIMIT 1' % COLUMNS,
                (at, 'darkbloom', 'promoted', 'rollback'),
            ).fetchone()
        if not found:
            return None
        row = row_dict(found)
        version = row['detail'].get('restored') if row['kind'] == 'rollback' else row['version']
        return version if version_key(version) else None

    def promoted_start(self, version, now):
        """When `version` started, from Darkbloom's promotion of it in the last FIRST_RUN_SECONDS
        ("v0.9.12 passed 600s stabilization; promoted" at 05:13:44Z: started 05:03:44Z), or
        None. A later restart of the same version (a model switch) leaves no line of its own."""
        rows = self.watchdog_rows(('promoted',), now - FIRST_RUN_SECONDS, now + 60)
        starts = [
            r['at'] - r['detail']['stabilization']
            for r in rows
            if r['version'] == version and finite(r['detail'].get('stabilization'))
        ]
        return max(starts) if starts else None

    def settle_time(self, now):
        """A Darkbloom change recorded before Darkbloom promoted its version (during the 10-min
        stabilization after a self-update, Review N4) waits up to PROMOTION_WAIT for the
        promotion line. A first-run record of unknown time then takes the update's start from it
        (promoted_start); a live record moves to it when it is over SAME_START earlier (updated
        before BloomGauge saw it, restarted since). Never later. Without a line, it stays."""
        rows = release_events(self.h, now - FIRST_RUN_SECONDS - PROMOTION_WAIT, now + 60,
                              ('darkbloom',))  # fmt: skip
        for row in rows:
            detail, at = row['detail'], row['at']
            if not finite(detail.get('promotionWaitUntil')):
                continue
            began = self.promoted_start(row['version'], now)
            if began is not None and began <= at + SAME_START:
                if detail.pop('atUnknown', None):
                    at = began
                elif began < at - SAME_START:
                    detail.setdefault('checkFrom', at)  # a live check keeps its own start
                    at = began
            elif now < detail['promotionWaitUntil']:
                continue
            del detail['promotionWaitUntil']
            with self.h.lock:
                self.h.db.execute(
                    'UPDATE OR IGNORE guardian_release_events SET at=?,detail=? WHERE id=?',
                    (at, json.dumps(detail), row['id']),
                )
                self.h.db.commit()

    def missed_change(self, now, raw, version, started):
        """A self-update this module didn't see: it first ran after it, or its saved version was
        already the new one (Sep 30: 0.9.12 at 00:02, first read at 10:23 and taken as the
        baseline, so the update view kept naming 0.9.11). Looked at once per provider start.
        When the restart budget saw the change to this version in the last FIRST_RUN_SECONDS, it
        is recorded at that time (the start, when it is the same one). Else, when this provider
        started in the last FIRST_RUN_SECONDS and the newest version recorded here before that
        start is another one, the change is recorded at the update's start: from Darkbloom's
        promotion of this version (promoted_start), else this start when its start reason says
        update. Otherwise it may have come at an earlier restart (a model switch since), so its
        time is unknown (detail atUnknown, `at` is only "by then"; B30 skips it, Review N4) until
        a promotion line names it (settle_time). Status 'recorded': the check window has passed,
        or its start can't be watched. True if a change was recorded."""
        key = (version, started)
        if self.caught_up == key:
            return False
        self.caught_up = key
        if self.restart_in_check(version, started, now):
            return False
        self.read_watchdog(now)  # its promotions say which version ran before
        budget = self.budget_change(version)
        at = previous = None
        unknown = False
        if budget and 0 <= now - budget[1] <= FIRST_RUN_SECONDS:
            previous = budget[0]
            same = started is not None and abs(budget[1] - started) <= SAME_START
            at, source = (started if same else budget[1]), 'restart budget'
        elif started is not None and 0 <= now - started <= FIRST_RUN_SECONDS:
            promoted = self.promoted_start(version, now)
            began = promoted if promoted is not None else started
            before = self.version_before(began + 5)
            if before and before != version:
                at, previous, source = began, before, 'update history'
                unknown = promoted is None and 'update' not in (start_reason(raw) or '').lower()
        if at is None or self.recorded_restart(version, at):
            return False
        with self.h.lock:
            known = self.h.db.execute(
                'SELECT 1 FROM guardian_release_events WHERE kind=? AND version=? AND at>=? '
                'LIMIT 1',
                ('darkbloom', version, at - SAME_START),
            ).fetchone()
        if known:
            return False
        detail = {
            'change': self.change_kind(version, previous, at, now),
            'source': 'daemon-state (first run)',
            'previousFrom': source,
            'firstRun': True,
            'startReason': (
                start_reason(raw)
                if not unknown and started is not None and abs(at - started) <= SAME_START
                else None
            ),
            'model': model_of(raw),
        }
        if unknown:
            detail.update(atUnknown=True, promotionWaitUntil=now + PROMOTION_WAIT)
        self.open_change('darkbloom', version, previous, at, now, detail, 'recorded')
        log.info('Darkbloom %s replaced %s at %s (seen after it happened)', version, previous, at)
        return True

    def restart_in_check(self, version, started, now):
        """A start of `version` while its own check is open (Oct 1: 0.9.15 installed at 18:08,
        relaunched by Darkbloom's watchdog after a failed start at 18:14) is that check going
        on, not a change of its own: the check keeps its time and links, and the start is noted
        (detail restarts). The same after BloomGauge restarts during the check. True if a check
        of `version` is open."""
        rows = [r for r in self.open_rows('darkbloom') if r['version'] == version]
        if not rows:
            return False
        row = rows[-1]
        detail = row['detail']
        restarts = [t for t in detail.get('restarts') or () if finite(t)]
        if (
            started is not None
            and started > check_start(row) + SAME_START
            and started <= now + 5
            and all(abs(started - t) > SAME_START for t in restarts)
        ):
            detail['restarts'] = sorted(restarts + [started])[-RESTARTS_KEPT:]
            self.write_row(row)
            log.info('Darkbloom %s restarted at %s during its check', version, started)
        return True

    def recorded_restart(self, version, at):
        """A start of `version` at `at` after its change was recorded here, with no other version
        since (a relaunch or model switch after its check closed): nothing new to record."""
        if self.version_before(at + 5) != version:
            return False
        with self.h.lock:
            found = self.h.db.execute(
                'SELECT 1 FROM guardian_release_events WHERE kind=? AND version=? AND at<=? '
                'LIMIT 1',
                ('darkbloom', version, at + 5),
            ).fetchone()
        return found is not None

    # --- Darkbloom's status, saved ---

    def save_reading(self, now, raw, ctx):
        """Darkbloom's status as BloomGauge reads it now, saved when its key fields change (at
        most every READING_MIN_GAP) and every READING_EVERY: this Mac's row in the public
        /v1/stats (verified, its trust, the model the network lists, the last challenge) and
        daemon-state (version, start, the model loaded here, the connection), with the
        verdict's code and first broken link when it runs. Enough to name which base-reward
        condition failed afterwards; small (a few hundred bytes)."""
        fresh = state_fresh(raw, now)
        with self.lock:
            stats = copy.deepcopy(self.stats)
        if stats and not 0 <= now - stats.get('at', 0) <= STATS_FRESH:
            stats = None
        if not fresh and not stats:
            return
        verdict = ctx.get('verdict') if isinstance(ctx.get('verdict'), dict) else {}
        warm = observed_models(raw.get('warm_models')) if fresh else []
        reading = {
            'version': raw.get('version') if fresh and version_key(raw.get('version')) else None,
            'startedAt': raw.get('started_at') if fresh and finite(raw.get('started_at')) else None,
            'connection': trust_of(raw).get('status') if fresh else None,
            'authorized': bool(serving_authorized(raw)) if fresh else None,
            'warm': sorted(warm)[:4],
            'stats': {
                k: stats.get(k)
                for k in (
                    'at',
                    'runtimeVerified',
                    'status',
                    'trustLevel',
                    'authorized',
                    'currentModel',
                    'failedChallenges',
                    'lastChallengeVerified',
                    'appAttest',
                    'legacy',
                )
            }
            if stats
            else None,
            'verdict': {'code': verdict.get('code'), 'link': verdict.get('link')}
            if verdict.get('code')
            else None,
        }
        stats_key = reading['stats'] or {}
        key = json.dumps(
            [
                reading['version'],
                reading['startedAt'],
                reading['connection'],
                reading['authorized'],
                reading['warm'],
                [stats_key.get(k) for k in READING_KEYS],
                reading['verdict'],
            ],
            sort_keys=True,
        )
        last = self.reading
        if last is not None:
            gap = now - last[0]
            if 0 <= gap < READING_MIN_GAP or (key == last[1] and 0 <= gap < READING_EVERY):
                return
        try:
            with self.h.lock:
                self.h.db.execute(
                    'INSERT OR REPLACE INTO guardian_release_readings VALUES(?,?)',
                    (now, json.dumps(reading)),
                )
                self.h.db.commit()
        except sqlite3.Error:
            log.exception('Could not save a Darkbloom status reading')
            return
        self.reading = (now, key)

    def detect_macos(self, now, raw, installed=True):
        reading = self.os_reader()
        if not reading:
            return False
        with self.lock:
            self.macos = reading
        saved = self.state['macos'] or {}
        if all(saved.get(k) == reading.get(k) for k in ('version', 'build', 'extra')):
            return False
        self.state['macos'] = dict(reading)
        self.save_state()
        if version_key(saved.get('version')) is None:
            return False  # the first reading (or one that doesn't parse): a baseline
        boot = self.boot_time(raw)
        at = boot if boot is not None and boot <= now else now
        started = raw.get('started_at') if isinstance(raw, dict) else None
        back = [t for t in (started, self.born) if finite(t) and t >= at]
        self.open_change(
            'macos',
            shown_macos(reading),
            shown_macos(saved),
            at,
            now,
            {
                'change': 'update'
                if version_key(reading['version']) >= version_key(saved['version'])
                else 'downgrade',
                'source': 'sw_vers',
                'build': reading.get('build'),
                'previousBuild': saved.get('build'),
                'bootAt': boot,
                'loginAt': min(back) if back else None,
                'model': model_of(raw),
            },
            OPEN if installed else 'recorded',
        )
        return True

    def open_change(self, kind, version, previous, at, now, detail, status=OPEN):
        detail = {
            **detail,
            'seen': now,
            'awake': 0.0,
            'links': {},
            'times': {},
            'problem': None,
            'settledAt': None if status == OPEN else now,
            'alert': None,
        }
        with self.h.lock:
            for row in self.open_rows(kind):
                if row['version'] == version and row['at'] == at:
                    continue
                row['detail'].update(settledAt=now, supersededBy=version)
                self.write_row(row, 'superseded')
            self.h.db.execute(
                'INSERT OR IGNORE INTO guardian_release_events(at,kind,version,previous,status,'
                'detail) VALUES(?,?,?,?,?,?)',
                (at, kind, version, previous, status, json.dumps(detail)),
            )
            self.h.db.commit()

    def open_rows(self, kind=None):
        kinds = (kind,) if kind else CHANGE_KINDS
        with self.h.lock:
            rows = self.h.db.execute(
                'SELECT %s FROM guardian_release_events WHERE status=? AND kind IN (%s) ORDER BY at'
                % (COLUMNS, ','.join('?' * len(kinds))),
                (OPEN, *kinds),
            ).fetchall()
        return [row_dict(r) for r in rows]

    def write_row(self, row, status=None):
        if status:
            row['status'] = status
        with self.h.lock:
            self.h.db.execute(
                'UPDATE guardian_release_events SET status=?,detail=? WHERE id=?',
                (row['status'], json.dumps(row['detail']), row['id']),
            )
            self.h.db.commit()

    def watchdog_rows(self, kinds, start, end):
        return release_events(self.h, start, end, kinds)

    # --- the post-change check ---

    def query(self, sql, args=()):
        """Rows, or None for a table this history doesn't have (a preview, an older version)."""
        try:
            with self.h.lock:
                return self.h.db.execute(sql, args).fetchall()
        except sqlite3.Error:
            return None

    def shared(self, account, device, now):
        """Another Mac earns on this account (guardian_verdict.account_shared), checked at most
        hourly. False without guardian_verdict or a device."""
        if not account or not device:
            return False
        at, key, value = self.shared_cache
        if key == (account, device) and finite(at) and 0 <= now - at < SHARED_EVERY:
            return value
        try:
            from guardian_verdict import account_shared
        except ImportError:
            return False
        try:
            value = bool(account_shared(self.query, account, device, now))
        except Exception:
            log.exception('Release guard: could not tell whether the account has other Macs')
            value = False
        self.shared_cache = (now, (account, device), value)
        return value

    def first_own(self, account, device, after, jobs):
        """This Mac's own first minute after `after` it was verified ready, or with `jobs` one in
        which its daemon served a request (opt_ready_minutes, as the verdict and the budget read
        it on an account with several Macs)."""
        if not account or not device:
            return None
        rows = self.query(
            'SELECT MIN(at) FROM opt_ready_minutes WHERE account=? AND device=? AND at>? AND '
            + ('jobs>=0.5' if jobs else 'seconds>=?'),
            (account, device, int(after)) + (() if jobs else (READY_SECONDS,)),
        )
        found = rows[0][0] if rows else None
        return found if finite(found) else None

    def covered(self, account, device, since, now, link=None):
        """Another path already has this incident: a problem notice to this Mac since `since`
        (the stall ladder's hold; the manager's or the restart budget's notices, except a
        recovery that worked, which the manager writes with a 'recovered' event), or, when no
        paid work is the problem, the stall ladder working on it (its steps; it sends its own
        notice if it stops trying)."""
        if not account or not device:
            return False
        rows = self.query(
            """SELECT 1 FROM opt_events e WHERE e.account=? AND e.device=? AND e.at>=? AND e.at<=?
            AND (e.kind IN (%s) OR (e.kind IN ('stall-hold','manager-notice') AND NOT EXISTS(
            SELECT 1 FROM opt_events r WHERE r.account=e.account AND r.device=e.device AND
            r.kind='recovered' AND r.at=e.at))) LIMIT 1"""
            % ','.join('?' * len(LADDER_STEPS)),
            (account, device, since, now + 60)
            + (LADDER_STEPS if link == 'paid' else ('',) * len(LADDER_STEPS)),
        )
        return bool(rows)

    def first_credit(self, account, after, base):
        if not account:
            return None
        with self.h.lock:
            found = self.h.db.execute(
                'SELECT MIN(at) FROM credits WHERE account=? AND at>? AND model%s?'
                % ('=' if base else '!='),
                (account, after, 'base_reward'),
            ).fetchone()
        return found[0] if found and finite(found[0]) else None

    def demand(self, model, ctx, now):
        """The model's network demand now: True, False, or None when unknown. guardian_verdict's
        reading when that module runs, else opt_network over the last 10 minutes."""
        verdict = ctx.get('verdict') if isinstance(ctx.get('verdict'), dict) else None
        seen = verdict.get('demand') if verdict else None
        if isinstance(seen, dict) and isinstance(seen.get('present'), bool):
            return seen['present']
        names = members(model)
        if not names:
            return None
        try:
            with self.h.lock:
                rows = self.h.db.execute(
                    'SELECT active,queued FROM opt_network WHERE at>=? AND at<=? AND model IN (%s)'
                    % ','.join('?' * len(names)),
                    (now - DEMAND_SECONDS, now, *names),
                ).fetchall()
        except Exception:
            return None  # no optimizer tables (a preview history)
        loads = [a + q for a, q in rows if finite(a) and finite(q)]
        if len(loads) < DEMAND_SAMPLES:
            return None
        return sum(loads) / len(loads) >= MIN_DEMAND_LOAD

    def base_known(self, row, account, shared, base_reward):
        """Whether a missing base reward counts against this Mac, as the verdict judges
        eligibility (Review W2-B B1): with other Macs on the account, this Mac's own verified-ready
        minutes stand in ('local'), which don't depend on base rewards; otherwise only when
        Darkbloom pays this Mac base rewards: the verdict's baseReward (`base_reward`), or a
        base_reward credit in the BASE_BEFORE_SECONDS before the change. Darkbloom pays none
        below 24 GB, and pool rationing (#878) zeroes busy Macs under 48 GB or over 96 GB, so
        for those no base row means nothing."""
        detail = row['detail']
        known = shared or base_reward is True or detail.get('baseBefore') is True
        if not known and account:
            rows = self.query(
                "SELECT 1 FROM credits WHERE account=? AND model='base_reward' AND at>=? AND at<? "
                'LIMIT 1',
                (account, check_start(row) - BASE_BEFORE_SECONDS, check_start(row)),
            )
            if rows:
                detail['baseBefore'] = known = True
        detail['baseKnown'] = bool(known)
        return detail['baseKnown']

    def links(self, row, now, raw, account, device='', base_reward=None):
        """Each link of the earning chain for this change: True, False, or None (unknown). With
        several Macs on the account, 'base' and 'paid' come from this Mac's own records. 'base'
        is None where a missing base reward means nothing (base_known), and paid work after the
        change passes it."""
        detail, since = row['detail'], check_start(row)
        times = detail.setdefault('times', {})
        running = state_fresh(raw, now) and (
            row['kind'] != 'darkbloom' or raw.get('version') == row['version']
        )
        connected = running and trust_of(raw).get('status') == 'online'
        authorized = connected and serving_authorized(raw)
        with self.lock:
            stats = copy.deepcopy(self.stats)
        runtime = None
        if (
            running
            and stats
            and stats.get('id') == (session_id(raw) or stats.get('id'))
            and stats.get('at', 0) >= since + STATS_LAG
            and 0 <= now - stats['at'] <= STATS_FRESH
        ):
            runtime = stats.get('runtimeVerified')
        model = running and bool(observed_models(raw.get('warm_models')))
        shared = self.shared(account, device, now)
        detail['accountShared'] = shared
        if times.get('baseAt') is None:
            times['baseAt'] = (
                self.first_own(account, device, since + SETTLE_LAG, False)
                if shared
                else self.first_credit(account, since + SETTLE_LAG, True)
            )
        if times.get('paidAt') is None:
            times['paidAt'] = (
                self.first_own(account, device, since, True)
                if shared
                else self.first_credit(account, since, False)
            )
        started = raw.get('started_at') if finite(raw.get('started_at')) else None
        if running and times.get('backAt') is None:
            times['backAt'] = max(since, started) if started is not None else now
        if authorized and runtime is not False and times.get('verifiedAt') is None:
            received = trust_of(raw).get('received_at')
            times['verifiedAt'] = (
                received if finite(received) and since <= received <= now + 5 else now
            )
        if model and authorized and times.get('servingAt') is None:
            times['servingAt'] = now
        detail['model'] = model_of(raw) or detail.get('model')
        paid = times.get('paidAt') is not None
        if times.get('baseAt') is not None or paid:
            base = True
        else:
            base = False if self.base_known(row, account, shared, base_reward) else None
        return {
            'running': bool(running),
            'connected': bool(connected),
            'authorized': bool(authorized),
            'runtime': runtime,
            'model': bool(model),
            'base': base,
            'paid': paid,
        }

    def evaluate(self, now, raw, ctx, paused, outage=None):
        account = ctx.get('account') or ''
        device = ctx.get('device') or ''
        base_reward = ctx.get('baseReward')
        pilot = autopilot_on(raw, ctx.get('scope'))
        awake, self.awake_pending = self.awake_pending, 0.0
        for row in self.open_rows():
            detail = row['detail']
            detail['awake'] = detail.get('awake', 0.0) + awake
            links = self.links(row, now, raw, account, device, base_reward)
            detail['links'], detail['paused'] = links, bool(paused)
            detail['outage'] = (
                {'since': outage.get('since'), 'scope': outage.get('scope')} if outage else None
            )
            # Only a link known to be down fails the check: 'runtime' and 'base' may be unknown.
            broken = [name for name in LINKS[:-1] if links[name] is False]
            pending = (
                row['kind'] == 'macos'
                and broken[:1] == ['authorized']
                and trust_of(raw).get('status') == 'online'
                and trust_of(raw).get('trust_level') == 'self_signed'
            )
            detail['window'] = VERIFY_WINDOW_SECONDS if pending else WINDOW_SECONDS
            if not broken and links['paid']:
                self.settle(row, 'passed', now, raw)
            elif detail['awake'] >= detail['window']:
                if broken:
                    self.settle(row, 'failed', now, raw, broken[0], pilot)
                else:
                    detail['demand'] = self.demand(detail.get('model'), ctx, now)
                    if detail['demand'] is True:
                        self.settle(row, 'failed', now, raw, 'paid', pilot)
                    else:
                        self.settle(row, 'passed', now, raw)
            elif now - detail.get('seen', row['at']) >= GIVE_UP_SECONDS:
                self.settle(row, 'incomplete', now, raw)
            else:
                self.write_row(row)
        self.watch_failures(now, raw, account, device, base_reward)

    def latest_changes(self):
        """The newest change of each kind: a newer one makes an older check history."""
        out = []
        with self.h.lock:
            for kind in CHANGE_KINDS:
                found = self.h.db.execute(
                    'SELECT %s FROM guardian_release_events WHERE kind=? ORDER BY at DESC,id DESC '
                    'LIMIT 1' % COLUMNS,
                    (kind,),
                ).fetchone()
                if found:
                    out.append(row_dict(found))
        return out

    def watch_failures(self, now, raw, account, device, base_reward):
        """A failed check whose links hold again is 'recovered' at that time (Review W2-B N1):
        the newest change of each kind, for RECOVERY_SECONDS after it failed. Its links then show
        the current state; the route's status follows them (view)."""
        for row in self.latest_changes():
            detail = row['detail']
            if row['status'] != 'failed' or not watched(detail, now):
                continue
            before = json.dumps(detail, sort_keys=True)
            links = detail['links'] = self.links(row, now, raw, account, device, base_reward)
            link = (detail.get('problem') or {}).get('link')
            broken = [name for name in LINKS[:-1] if links[name] is False]
            if not broken and (link != 'paid' or links['paid']):
                detail['recoveredAt'] = now
                self.write_row(row, 'recovered')
            elif json.dumps(detail, sort_keys=True) != before:
                self.write_row(row)

    def settle(self, row, status, now, raw, link=None, autopilot=False):
        detail = row['detail']
        detail['settledAt'] = now
        if status == 'failed':
            watchdog = [
                e
                for e in self.watchdog_rows(('failed-start',), row['at'] - 900, now + 60)
                if e['version'] == row['version']
            ]
            text, fix = problem_for(
                link, raw, row, watchdog, detail.get('model'), now, autopilot=autopilot
            )
            fix = no_command(raw, fix)
            # autopilot: the fix was written for a Mac whose models Darkbloom Autopilot chooses.
            detail['problem'] = {'link': link, 'text': text, 'fix': fix, 'autopilot': autopilot}
        self.write_row(row, status)

    def name_of(self, row):
        return ('macOS %s' if row['kind'] == 'macos' else 'Darkbloom %s') % row['version']

    def headline(self, row, now):
        change = row['detail'].get('change')
        at = when(row['at'], now)
        if row['kind'] == 'darkbloom' and change == 'rollback':
            return 'Darkbloom rolled back to %s at %s' % (row['version'], at)
        if change == 'downgrade':
            return '%s (was %s) since %s' % (self.name_of(row), row['previous'] or '?', at)
        if row['kind'] == 'darkbloom' and row['detail'].get('firstRun'):
            return 'Darkbloom updated itself to %s %s %s (was %s)' % (
                row['version'],
                'by' if row['detail'].get('atUnknown') else 'at',
                at,
                row['previous'] or '?',
            )
        return '%s installed at %s' % (self.name_of(row), at)

    def summary(self, row, now):
        """One sentence for the change and its check."""
        detail, status = row['detail'], row['status']
        times, links = detail.get('times') or {}, detail.get('links') or {}
        head = self.headline(row, now)
        wait = ''
        login, boot = detail.get('loginAt'), detail.get('bootAt')
        macos = row['kind'] == 'macos'
        if macos and finite(login) and finite(boot) and login - boot >= LOGIN_WAIT_SHOWN:
            wait = '; this Mac waited %s for a login after the restart' % duration(login - boot)
        restarts = [t for t in detail.get('restarts') or () if finite(t)]
        if restarts and status not in ('recorded', 'incomplete'):
            # Restarts of this version during its check (restart_in_check): noted, not a change.
            wait += (
                '; it restarted at %s during the check' % when(restarts[0], now)
                if len(restarts) == 1
                else '; it restarted %d times during the check (last at %s)'
                % (len(restarts), when(restarts[-1], now))
            )
        if status == 'passed':
            if times.get('paidAt') is not None:
                tail = 'verified, serving, paid work resumed at %s' % when(times['paidAt'], now)
            elif detail.get('demand') is False:
                tail = 'verified, serving; no paid work yet (no demand for %s)' % names_of(
                    detail.get('model')
                )
            else:
                tail = 'verified, serving; no paid work yet'
            return '%s — %s%s%s' % (head, 'Darkbloom ' if macos else '', tail, wait)
        if status == 'failed':
            problem = (detail.get('problem') or {}).get('text') or 'the check failed'
            return '%s — %s%s' % (head, problem.rstrip('.') if wait else problem, wait)
        if status == 'recovered':
            link = (detail.get('problem') or {}).get('link')
            return '%s — recovered at %s after the check failed (%s)%s' % (
                head,
                when(detail.get('recoveredAt'), now),
                LINK_WORDS.get(link, 'a problem'),
                wait,
            )
        if status == 'incomplete':
            return '%s — not checked: Darkbloom was stopped or this Mac asleep all along' % head
        if status == 'superseded':
            return '%s — replaced by %s before its check finished%s' % (
                head,
                detail.get('supersededBy') or 'a newer version',
                wait,
            )
        if status == 'recorded':
            if row['detail'].get('firstRun'):
                return '%s — seen after it happened, so BloomGauge didn’t check it' % head
            return head
        if detail.get('paused'):
            progress = 'paused while Darkbloom is stopped'
        elif detail.get('outage'):
            progress = 'waiting out a Darkbloom-wide problem'
        elif not links.get('running'):
            progress = 'waiting for Darkbloom to start'
        elif not links.get('authorized') or links.get('runtime') is False:
            progress = 'waiting for verification'
        elif not links.get('model'):
            progress = 'verified, waiting for a loaded model'
        elif links.get('base') is False:
            progress = 'verified, serving, waiting for a base reward'
        else:
            progress = 'verified, serving, waiting for paid work'
        window = detail.get('window') or WINDOW_SECONDS
        return '%s — checking (%d of %d min): %s%s' % (
            head,
            min(int(detail.get('awake', 0) // 60), window // 60),
            window // 60,
            progress,
            wait,
        )

    # --- Darkbloom's own update history, summarized from BloomGauge's credits ---

    def refresh_retro(self, now, account, device=''):
        """For each promotion in watchdog.log: did base rewards and paid work carry on across
        the restart? From the credits BloomGauge recorded (nothing when it wasn't running; not
        on an account with several Macs, whose credits can't be told apart)."""
        if not account:
            return
        shared = self.shared(account, device, now)
        for event in self.watchdog_rows(('promoted',), now - RETRO_DAYS * 86400, now + 60):
            with self.lock:
                known = self.retro.get(event['id'])
            if known is not None and (known['complete'] or now - event['at'] > RETRO_RECHECK):
                continue
            if shared:
                start = event['at'] - (event['detail'].get('stabilization') or 600)
                summary = {
                    'start': start,
                    'baseAfter': None,
                    'paidAfter': None,
                    'text': 'other Macs earn on this account, so its credits can’t show this '
                    'Mac’s pay across the restart',
                    'complete': True,
                }
            else:
                summary = self.retro_summary(account, event, now)
            with self.lock:
                self.retro[event['id']] = summary

    def retro_summary(self, account, event, now):
        start = event['at'] - (event['detail'].get('stabilization') or 600)

        def one(sql, args):
            with self.h.lock:
                found = self.h.db.execute(sql, args).fetchone()
            return found[0] if found and finite(found[0]) else None

        base_before = one(
            "SELECT MAX(at) FROM credits WHERE account=? AND model='base_reward' AND at<=? "
            'AND at>?',
            (account, start, start - RETRO_CONTEXT),
        )
        base_after = one(
            "SELECT MIN(at) FROM credits WHERE account=? AND model='base_reward' AND at>?",
            (account, start),
        )
        paid_before = one(
            "SELECT MAX(at) FROM credits WHERE account=? AND model!='base_reward' AND at<=? "
            'AND at>?',
            (account, start, start - RETRO_CONTEXT),
        )
        paid_after = one(
            "SELECT MIN(at) FROM credits WHERE account=? AND model!='base_reward' AND at>?",
            (account, start),
        )
        out = {'start': start, 'baseAfter': base_after, 'paidAfter': paid_after}
        old = now - event['at'] > RETRO_RECHECK
        if base_before is None:
            out.update(text='no BloomGauge records from then', complete=old)
            return out
        parts = []
        if base_after is not None and base_before < start - 1.5 * EPOCH_SECONDS:
            # Base had already stopped before the restart (an idle unload, say): not the update's.
            parts.append(
                'base reward back %s after the restart (it had paused before)'
                % duration(max(0, base_after - start))
            )
        elif base_after is not None:
            missed = max(0, int(round((base_after - base_before) / EPOCH_SECONDS)) - 1)
            out['baseMissedEpochs'] = missed
            parts.append(
                'base reward kept paying'
                if missed == 0
                else 'base reward paused for %s' % duration(missed * EPOCH_SECONDS)
            )
        if paid_after is not None:
            gap = max(0, paid_after - start)
            if paid_before is None:
                parts.append(
                    'first paid work %s after the restart (none in the hour before it)'
                    % duration(gap)
                )
            else:
                parts.append(
                    'paid work back within a minute of the restart'
                    if gap < 60
                    else 'paid work back %s after the restart' % duration(gap)
                )
        out['text'] = '; '.join(parts) or 'no base reward or paid work recorded after it yet'
        out['complete'] = (base_after is not None and paid_after is not None) or old
        return out

    # --- the standing picture ---

    def refresh_snapshot(self, now, raw, power, autopilot=False):
        """The standing picture: versions and warnings. `autopilot` (autopilot_on): Darkbloom
        Autopilot chooses this Mac's models, so no fix goes through Model controls."""
        fresh = state_fresh(raw, now)
        running = raw.get('version') if fresh and version_key(raw.get('version')) else None
        with self.lock:
            cli = copy.deepcopy(self.cli) or {}
            stats = copy.deepcopy(self.stats)
            strikes = self.runtime_strikes
            prefs = copy.deepcopy(self.prefs) or {}
            macos = copy.deepcopy(self.macos)
        installed = cli.get('version')
        if running and installed and version_key(installed) > version_key(running):
            self.cli_ahead_since = self.cli_ahead_since or now
        else:
            self.cli_ahead_since = None
        filevault = (
            power['fileVault'] if power and power.get('fileVault') is not None else self.filevault
        )
        pending = dict(prefs)
        if power and power.get('update'):
            pending['minor'] = power['update']
            # A device profile's setting wins over G5's reading of the local preference (N6).
            if power.get('autoInstall') is not None and not prefs.get('managed'):
                pending['autoInstall'] = power['autoInstall']
        version = running or (raw.get('version') if version_key(raw.get('version')) else None)
        stats_fresh = bool(stats) and 0 <= now - stats.get('at', 0) <= STATS_FRESH
        warnings = []
        if version and below(version, MIN_PROVIDER_VERSION):
            warnings.append(
                {
                    'id': 'below-minimum',
                    'level': 'problem',
                    'title': 'Darkbloom is out of date',
                    'text': 'Darkbloom %s is below the minimum version the network accepts (%s): '
                    'this Mac stays connected but gets no work and no base reward.'
                    % (version, MIN_PROVIDER_VERSION),
                    'fix': sentence(UPDATE)
                    + '.'
                    + (
                        ' Then turn its automatic updates back on.'
                        if self.auto_update is False
                        else ''
                    ),
                    'quote': None,
                    'source': 'version-floor',
                    'version': version,
                }
            )
        if (
            fresh
            and stats_fresh
            and stats.get('runtimeVerified') is False
            and strikes >= RUNTIME_STRIKES
            and stats.get('id') == (session_id(raw) or stats.get('id'))
        ):
            warnings.append(
                {
                    'id': 'runtime-unverified',
                    'level': 'problem',
                    'title': "Darkbloom doesn't count this Mac as verified",
                    'text': "Darkbloom's public stats show that its network doesn't count this "
                    "Mac's software as verified. This Mac stays online but gets no work and no "
                    'base reward.',
                    # Hotfix (Oct 8): BloomGauge restarts Darkbloom itself for this now
                    # (StallControl.verify_check, in every mode, a few tries with a backoff), so the
                    # fix says so; Darkbloom's own check is a button on its website.
                    'fix': no_command(raw, VERIFY_FIX),
                    'quote': None,
                    'source': 'v1-stats',
                }
            )
        notices = cli.get('notices') or []
        mdm_notice = next((n for n in notices if n['id'] == 'mdm-phase-out'), None)
        # The CLI's update banner ('update-available') is left out (Review W2-B N5): read_cli
        # runs it without its update check, so the banner never prints, and restart-pending
        # covers an update that is installed but not running yet.
        for notice in notices:
            if notice['id'] == 'cli-warning':
                warnings.append(
                    {
                        'id': 'cli-warning',
                        'level': 'info',
                        'title': 'Darkbloom says',
                        'text': notice['text'].replace('`', ''),  # Darkbloom's own words
                        'fix': None,
                        'quote': notice['text'],
                        'source': 'darkbloom-cli',
                    }
                )
        ahead = self.cli_ahead_since
        if ahead is not None and now - ahead >= RESTART_PENDING_SECONDS:
            warnings.append(
                {
                    'id': 'restart-pending',
                    'level': 'info',
                    'title': 'A Darkbloom update is waiting for a restart',
                    'text': 'Darkbloom %s is installed, but this Mac still runs %s.'
                    % (installed, running),
                    'fix': "Darkbloom switches to it at its next restart, when it isn't busy. "
                    'BloomGauge checks the new version after that.',
                    'quote': None,
                    'source': 'darkbloom-cli',
                }
            )
        attest = attest_readiness(
            raw,
            (macos or {}).get('version'),
            mdm_notice,
            pending.get('major'),
            filevault,
            autopilot,
        )
        if attest and attest.get('id') == 'app-attest-unavailable':
            attest = {**attest, 'fix': no_command(raw, attest.get('fix'))}  # its fix restarts
        if attest:
            warnings.append(attest)
        heads_up = restart_heads_up(pending, filevault) if raw or self.binary_exists() else None
        if heads_up:
            warnings.append(heads_up)
        if self.auto_update is False:
            warnings.append(
                {
                    'id': 'auto-update-off',
                    'level': 'info',
                    'title': "Darkbloom's automatic updates are off",
                    'text': 'New Darkbloom versions, fixes included, install only when you update '
                    'it yourself.',
                    'fix': "Turn Darkbloom's automatic updates back on, or update often, before "
                    "Darkbloom's network stops accepting this version.",
                    'quote': None,
                    'source': 'provider.toml',
                }
            )
        authorization = authorization_of(raw)
        started = raw.get('started_at') if fresh and finite(raw.get('started_at')) else None
        snapshot = {
            'darkbloom': {
                'running': running,
                'installed': installed,
                'startedAt': started,
                'autoUpdate': self.auto_update,
                'minimum': MIN_PROVIDER_VERSION,
                'minimumSource': 'known floor (coordinator #1208, Sep 28); the live value is '
                'not public',
                'belowMinimum': bool(version and below(version, MIN_PROVIDER_VERSION)),
                'runtimeVerified': stats.get('runtimeVerified') if stats_fresh else None,
                'runtimeCheckedAt': stats.get('at') if stats else None,
            },
            'macos': {
                'version': shown_macos(macos),
                'build': (macos or {}).get('build'),
                'pendingUpdate': pending.get('minor'),
                'pendingUpgrade': pending.get('major'),
                'autoInstall': pending.get('autoInstall'),
                'autoInstallManaged': bool(prefs.get('managed')),
                'fileVault': filevault,
            },
            'appAttest': {
                'availabilityReason': attest_of(raw).get('availability_reason'),
                'authorizationPath': authorization.get('path'),
                'mdmRemovalReady': authorization.get('mdm_removal_ready')
                if isinstance(authorization.get('mdm_removal_ready'), bool)
                else None,
                'trustLevel': trust_of(raw).get('trust_level'),
                'cliNotice': mdm_notice['text'] if mdm_notice else None,
            },
            'warnings': warnings,
        }
        with self.lock:
            self.snapshot = snapshot

    # --- alerts ---

    def mine(self, raw, ctx):
        """The account whose alerts these are, when its live identity is this Mac."""
        account, device = ctx.get('account') or '', ctx.get('device') or ''
        if not account or not device or device_id(raw or {}) != device:
            return ''
        return account

    def deliver(self, account, kind, event_id, title, body, now):
        """alerts.send's result, or None when it can't go now (daily cap, no alerts, no kind)."""
        if self.alerts is None or not account or kind not in KINDS:
            return None
        day = time.strftime('%Y-%m-%d', time.localtime(now))
        if self.state['day'] != day:
            self.state.update(day=day, count=0)
        if self.state['count'] >= ALERT_DAILY_CAP:
            return None
        try:
            status = self.alerts.send(
                account, kind, event_id, title, body, screen='overview', now=now
            )
        except Exception:
            log.exception('Release guard alert failed')
            return None
        if status == 'sent':
            self.state['count'] += 1
            self.save_state()
        return status

    def send_alerts(self, now, raw, ctx):
        account = self.mine(raw, ctx)
        if not account:
            return
        with self.h.lock:
            rows = self.h.db.execute(
                'SELECT %s FROM guardian_release_events WHERE status=? AND kind IN (?,?) AND at>=? '
                'ORDER BY at' % COLUMNS,
                ('failed', *CHANGE_KINDS, now - 7 * 86400),
            ).fetchall()
        for row in (row_dict(r) for r in rows):
            detail = row['detail']
            if detail.get('alert') in ('sent', 'off', 'expired', 'covered'):
                continue
            if not 0 <= now - (detail.get('settledAt') or now) <= ALERT_FRESH:
                detail['alert'] = 'expired'
                self.write_row(row)
                continue
            link = (detail.get('problem') or {}).get('link')
            if self.covered(account, ctx.get('device') or '', row['at'], now, link):
                detail['alert'] = 'covered'  # told once already in this incident; still shown
                self.write_row(row)
                continue
            problem = detail.get('problem') or {}
            status = self.deliver(
                account,
                'problems',
                'release-check-%d' % row['id'],
                'BloomGauge · after the %s update'
                % ('macOS' if row['kind'] == 'macos' else 'Darkbloom'),
                alert_body(
                    '%s (installed %s): %s'
                    % (self.name_of(row), when(row['at'], now), problem.get('text', '')),
                    problem.get('fix'),
                ),
                now,
            )
            if status in ('sent', 'off'):
                detail['alert'] = status
                if status == 'sent':
                    detail['alertAt'] = now
                self.write_row(row)
        with self.lock:
            warnings = list((self.snapshot or {}).get('warnings') or [])
        told = self.state['told']
        for warning in warnings:
            if warning['id'] == 'below-minimum':
                key, kind = warning['version'], 'problems'
                title = 'BloomGauge · Darkbloom is out of date'
            elif warning['id'] == 'macos-restart-filevault':
                key, title = warning['update'], 'BloomGauge · a macOS update will restart this Mac'
                kind = 'power' if 'power' in KINDS else 'problems'
                if self.alerts is not None and quiet_now(self.alerts.settings.get(), now):
                    continue  # a heads-up, not an emergency: after quiet hours
            else:
                continue
            if key in told.get(warning['id'], []):
                continue
            status = self.deliver(
                account,
                kind,
                'release-%s-%s' % (warning['id'], key),
                title,
                alert_body(warning['text'], warning.get('fix')),
                now,
            )
            if status in ('sent', 'off'):
                told[warning['id']] = (told.get(warning['id'], []) + [key])[-TOLD_LIMIT:]
                if status == 'sent':
                    self.state['toldAt'][warning['id']] = now
                self.save_state()

    # --- housekeeping ---

    def prune(self, now):
        with self.h.lock:
            self.h.db.execute(
                'DELETE FROM guardian_release_events WHERE at<? AND status!=?',
                (now - KEEP_SECONDS, OPEN),
            )
            self.h.db.execute(
                'DELETE FROM guardian_release_readings WHERE at<? OR at<=(SELECT at FROM '
                'guardian_release_readings ORDER BY at DESC LIMIT 1 OFFSET ?)',
                (now - KEEP_SECONDS, READINGS_LIMIT),
            )
            self.h.db.commit()
        self.state['prunedAt'] = now
        self.save_state()

    # --- the view ---

    def rows(self, kinds, limit):
        with self.h.lock:
            found = self.h.db.execute(
                'SELECT %s FROM guardian_release_events WHERE kind IN (%s) '
                'ORDER BY at DESC,id DESC LIMIT ?' % (COLUMNS, ','.join('?' * len(kinds))),
                (*kinds, limit),
            ).fetchall()
        return [row_dict(r) for r in found]

    def view(self, now=None):
        """GET /api/guardian/updates: the versions now, recent changes with their checks,
        Darkbloom's own update history and the standing warnings."""
        now = self.clock() if now is None else now
        with self.lock:
            snapshot = copy.deepcopy(self.snapshot) or {}
            retro = copy.deepcopy(self.retro)
            ticked = self.last_tick
        events = self.rows(WATCHDOG_KINDS, EVENTS_SHOWN)
        changes = []
        for row in self.rows(CHANGE_KINDS, CHANGES_SHOWN):
            detail = row['detail']
            related = [
                e
                for e in events
                if row['kind'] == 'darkbloom'
                and e['version'] == row['version']
                and row['at'] - 900 <= e['at'] <= row['at'] + 6 * 3600
            ]
            changes.append(
                {
                    'id': row['id'],
                    'component': row['kind'],
                    'version': row['version'],
                    'previous': row['previous'],
                    'change': detail.get('change'),
                    'at': row['at'],
                    'seenAt': detail.get('seen'),
                    'source': detail.get('source'),
                    'status': row['status'],
                    'summary': self.summary(row, now),
                    'problem': detail.get('problem'),
                    'settledAt': detail.get('settledAt'),
                    'recoveredAt': detail.get('recoveredAt'),
                    'links': detail.get('links') or {},
                    'baseKnown': detail.get('baseKnown'),
                    'times': detail.get('times') or {},
                    'awakeMinutes': round((detail.get('awake') or 0) / 60, 1),
                    'outage': detail.get('outage'),
                    'demand': detail.get('demand'),
                    'bootAt': detail.get('bootAt'),
                    'loginAt': detail.get('loginAt'),
                    'startReason': detail.get('startReason'),
                    'restarts': [t for t in detail.get('restarts') or () if finite(t)],
                    'promotedAt': next((e['at'] for e in related if e['kind'] == 'promoted'), None),
                    'failedStarts': sum(1 for e in related if e['kind'] == 'failed-start'),
                    'rolledBackTo': next(
                        (e['detail'].get('restored') for e in related if e['kind'] == 'rollback'),
                        None,
                    ),
                    'alert': detail.get('alert'),
                }
            )
        updates = []
        for event in events:
            item = {
                'at': event['at'],
                'kind': event['kind'],
                'version': event['version'] or None,
                'detail': event['detail'],
            }
            if event['kind'] == 'promoted':
                summary = retro.get(event['id']) or {}
                item.update(
                    startedAbout=summary.get('start'),
                    afterRestart=summary.get('text'),
                    baseMissedEpochs=summary.get('baseMissedEpochs'),
                )
            updates.append(item)
        # A Darkbloom version change with no line of its own in watchdog.log (0.9.12 on Sep 30
        # left none, or this module saw it only after it happened): listed from its change row.
        for c in changes:
            if c['component'] != 'darkbloom' or c['status'] == 'superseded':
                continue
            if c['promotedAt'] is not None or c['failedStarts'] or c['rolledBackTo']:
                continue
            if any(
                e['version'] == c['version'] and c['at'] - 900 <= e['at'] <= c['at'] + 6 * 3600
                for e in events
            ):
                continue
            updates.append(
                {
                    'at': c['at'],
                    'kind': 'version-change',
                    'version': c['version'],
                    'previous': c['previous'],
                    'detail': {'change': c['change'], 'source': c['source'], 'status': c['status']},
                }
            )
        updates.sort(key=lambda u: -u['at'])
        updates = updates[:EVENTS_SHOWN]
        with self.h.lock:
            counted = dict(
                self.h.db.execute(
                    'SELECT kind,COUNT(*) FROM guardian_release_events WHERE at>=? AND at<=? '
                    "AND kind IN ('promoted','failed-start','rollback') GROUP BY kind",
                    (now - 21 * 86400, now + 60),
                ).fetchall()
            )
        counts = {kind: counted.get(kind, 0) for kind in ('promoted', 'failed-start', 'rollback')}
        checking = next((c for c in changes if c['status'] == OPEN), None)
        warnings = snapshot.get('warnings') or []
        levels = {w['level'] for w in warnings}
        # A problem only while the newest check of a kind is still failing (Review W2-B N1):
        # one that recovered, or that a newer change replaced, is history.
        newest = {}
        for c in changes:
            newest.setdefault(c['component'], c)
        failed = any(c['status'] == 'failed' and watched(c, now) for c in newest.values())
        if 'problem' in levels or failed:
            status = 'problem'
        elif checking:
            status = 'checking'
        else:
            status = 'warn' if 'warn' in levels else 'ok'
        latest = changes[0]['summary'] if changes else None
        newest = changes[0] if changes else None
        about = newest['version'] if newest and newest['component'] == 'darkbloom' else None
        # The headline never names a Darkbloom version other than the running one (Sep 30: it
        # said 0.9.11 while 0.9.12 ran).
        db = snapshot.get('darkbloom') or {}
        running = db.get('running')
        promoted = next(
            (
                u
                for u in updates
                if u['kind'] == 'promoted' and (not running or u['version'] == running)
            ),
            None,
        )
        if promoted and (not changes or promoted['at'] > changes[0]['at'] + 6 * 3600):
            started = promoted.get('startedAbout')
            latest = 'Darkbloom updated itself to %s at %s%s' % (
                promoted['version'],
                when(started if finite(started) else promoted['at'], now),
                ' — %s' % promoted['afterRestart'] if promoted.get('afterRestart') else '',
            )
            about = promoted['version']
        elif not changes and any(u['kind'] == 'promoted' for u in updates):
            about = ''  # only promotions of other versions: say what runs instead
        if running and about is not None and about != running:
            started = db.get('startedAt')
            latest = 'Darkbloom %s is running%s' % (
                running,
                ' (since %s)' % when(started, now) if finite(started) else '',
            )
        return {
            'at': now,
            'ready': ticked is not None,
            'status': status,
            'latest': latest,
            'darkbloom': snapshot.get('darkbloom') or {},
            'macos': snapshot.get('macos') or {},
            'appAttest': snapshot.get('appAttest') or {},
            'check': checking,
            'changes': changes,
            'darkbloomUpdates': updates,
            'counts21d': counts,
            'warnings': warnings,
            'windowMinutes': WINDOW_SECONDS // 60,
        }


# --- wiring ---------------------------------------------------------------------------------


def collector_context(collector, now):
    """What the release guard needs from the running collector, read defensively."""
    c = collector
    out = {'account': getattr(c, 'account', '') or ''}
    try:
        account, device = c.demand_identity()
        if account and account == out['account']:
            out['device'] = device
    except Exception:
        pass
    o = getattr(c, 'optimizer', None)
    if o is not None:
        try:
            with o.lock:
                settings = dict(o.state) if isinstance(o.state, dict) else {}
            out['scope'] = guardian_scope(settings)
        except Exception:
            pass
    guardian = getattr(c, 'guardian_verdict', None)
    verdict = verdict_now(guardian, now)
    if verdict is not None:
        out['verdict'] = verdict
    base = verdict_base(guardian, now)
    if base is not None:
        out['baseReward'] = base
    try:  # a Darkbloom-wide problem concerning this Mac (network_health), or None
        out['outage'] = c.network_health.outage(now)
    except Exception:
        pass
    power = getattr(c, 'power', None)
    if power is not None:
        out['power'] = power
    return out


def attach(collector):
    """The collector's ReleaseGuard, listening to its /v1/stats fetches, or None when it can't be
    set up. Never raises."""
    try:
        guard = ReleaseGuard(
            collector.history,
            alerts=collector.alerts,
            home=collector.home,
            context=lambda now: collector_context(collector, now),
            self_ids=collector.network_self_ids,
        )
        collector.network.listeners.append(guard.on_network)
        return guard
    except Exception:
        log.exception('Guardian release guard unavailable')
        return None
