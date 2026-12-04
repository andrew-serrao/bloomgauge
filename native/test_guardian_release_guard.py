"""Guardian G9, the release guard: Darkbloom and macOS updates checked end to end."""

import json
import pathlib
import plistlib
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import guardian_release_guard as g
import test_remote
from alerts import Alerts
from history import History
from notify_settings import KINDS, NotificationSettings
from optimizer_store import OptimizerStore, device_id

ACCOUNT = 'acct'
MODEL = 'gemma-4-26b-qat-4bit'
KEY = 'attestation-key'
SESSION = '98815dbd-09c7-45da-80bd-a41da4da2b97'
T0 = time.mktime((2026, 9, 30, 3, 9, 0, 0, 0, -1))  # local time, like the summaries
BOOT = T0 + 60  # 03:10
# Words no user should read (Review W2-C S6 and T2, COMMON-RULES): backticked commands,
# snake_case, and Darkbloom's or BloomGauge's internal terms.
JARGON = re.compile(
    r'`|\b[A-Za-z0-9]+_[A-Za-z0-9_]+\b|coordinator|probe|epoch|verdict|\btrust|self.signed|'
    r'runtime|authoriz|App Attest[^.]*\(\w+\)|\bSLI\b|launch agent|watchdog|\bprovider|drain',
    re.IGNORECASE,
)


def at(hour, minute, second=0):
    return time.mktime((2026, 9, 30, hour, minute, second, 0, 0, -1))


def utc(moment):
    return datetime.fromtimestamp(moment, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


# Lines as Darkbloom's watchdog writes them: the first block is from Andrew's Mac
# (~/.darkbloom/watchdog.log, Sep 2026), the rollback block follows the 0.9.11 source formats.
WATCHDOG_LOG = """\
[2026-09-02T00:28:35Z] watchdog: update check/download failed; restarting current install: update check failed: The Internet connection appears to be offline.
[2026-09-07T08:06:46Z] watchdog: v0.9.0 passed 600s stabilization; promoted
[2026-09-09T22:10:53Z] watchdog: new version has no fresh heartbeat 526s after launch — treating it as a failed start
[2026-09-09T22:10:53Z] watchdog: v0.9.1 failed start 1/3
[2026-09-09T22:12:40Z] watchdog: provider appears down — will restart in 300s if it stays down
[2026-09-09T22:23:21Z] watchdog: v0.9.1 passed 600s stabilization; promoted
Warning: This Mac is running macOS 26.6.0. Upgrade to macOS 27 or later.
Darkbloom MDM will be deactivated soon. macOS 27 supports App Attest without Darkbloom MDM.
Existing MDM verification remains supported during the transition. Keep your Darkbloom profile installed until `darkbloom unenroll` confirms App Attest migration is ready.
[2026-09-28T04:06:11Z] watchdog: v0.9.11 passed 600s stabilization; promoted
"""
ROLLBACK_LOG = """\
[{t1}] watchdog: v0.9.12 failed start 1/3
[{t2}] watchdog: v0.9.12 failed start 2/3
[{t3}] watchdog: v0.9.12 failed start 3/3
[{t3}] watchdog: quarantined v0.9.12 and restored verified predecessor v0.9.11
[{t4}] watchdog: rollback refused; current install preserved; retry after 300s: disk full
[{t4}] watchdog: v0.9.12 remains quarantined; not reinstalling it: rolled back
[{t4}] watchdog: installed signed v0.9.13 before restart
[{t4}] watchdog: update artifact refused (bundle hash expected aa, got bb); restarting current install
"""
CLI_STDERR = (
    'Warning: This Mac is running macOS 26.6.0. Upgrade to macOS 27 or later.\n'
    'Darkbloom MDM will be deactivated soon. macOS 27 supports App Attest without Darkbloom MDM.\n'
    'Existing MDM verification remains supported during the transition. Keep your Darkbloom '
    'profile installed until `darkbloom unenroll` confirms App Attest migration is ready.\n'
)
BANNER = """
  ╭──────────────────────────────────────────────╮
  │  Update available: 0.9.11 → 0.9.12           │
  │  feat(provider): recover dangling symlinks   │
  │                                              │
  │  Run: darkbloom update                       │
  ╰──────────────────────────────────────────────╯
"""
SW_VERS_26_6 = 'ProductName:\t\tmacOS\nProductVersion:\t\t26.6\nBuildVersion:\t\t25G72\n'
SW_VERS_RSR = (
    'ProductName:\t\tmacOS\nProductVersion:\t\t26.3.1\nProductVersionExtra:\t(a)\n'
    'BuildVersion:\t\t25D771280a\n'
)
# com.apple.SoftwareUpdate.plist on Andrew's Mac (Sep 29), the fields this module reads.
UPDATE_PREFS = {
    'AutomaticallyInstallMacOSUpdates': True,
    'RecommendedUpdates': [
        {'Display Name': 'Safari', 'Display Version': '27.0', 'Identifier': 'Safari27.0TahoeAuto'},
        {
            'Display Name': 'Command Line Tools for Xcode 27.0',
            'Display Version': '27.0',
            'Identifier': 'Command Line Tools for Xcode 27.0',
        },
        {
            'Display Name': 'macOS Tahoe 26.7.1',
            'Display Version': '26.7.1',
            'MobileSoftwareUpdate': True,
            'Identifier': 'MSU_UPDATE_25G241_patch_26.7.1_minor',
        },
        {
            'Display Name': 'macOS 27.0.1',
            'Display Version': '27.0.1',
            'MobileSoftwareUpdate': True,
            'Identifier': 'MSU_UPDATE_26A434_patch_27.0.1_major',
        },
    ],
}
READ_ONLY = (
    ('--version',),
    ('/usr/sbin/sysctl', '-n', 'kern.boottime'),
    ('/usr/bin/fdesetup', 'status'),
    ('/usr/bin/sw_vers',),
)


def daemon_state(
    version='0.9.11',
    started=None,
    level='hardware',
    path='legacy',
    status='online',
    warm=True,
    availability='os_below_27',
    ready=False,
    session=SESSION,
    pilot=False,
):
    raw = {
        'pid': 100,
        'schema': 1,
        'version': version,
        'started_at': started if started is not None else T0 - 86400,
        'current_model': MODEL,
        'advertised_models': [MODEL],
        'warm_models': [MODEL] if warm else [],
        'attestation_public_key': KEY,
        'lifecycle': {'outcome': 'serving'},
        'app_attest': {
            'availability_reason': availability,
            'boot_time': BOOT - 3600,
            'process': {'start_reason': 'update'},
        },
    }
    if level is not None:
        reasons = {'legacy': 'legacy_verification_active', 'app_attest': 'app_attest_verified'}
        raw['trust'] = {
            'trust_level': level,
            'status': status,
            'received_at': (started or T0) + 30,
            'authorization': {
                'protocol': 1,
                'session_id': session,
                'path': path,
                'mdm_removal_ready': ready,
                'app_attest_available': True,
                'reason': reasons.get(path, 'app_attest_qualification_required'),
            },
        }
    if pilot:  # Darkbloom Autopilot chooses the models (as test_guardian_modes shapes it)
        raw['autopilot'] = {'enabled': True, 'active': True, 'revision': 'r1'}
        raw['autopilot_phase'] = 'active'
    return raw


def stats(runtime=True, session=SESSION):
    return {
        'providers': [
            {'id': 'someone-else', 'runtime_verified': True, 'status': 'serving'},
            {
                'id': session,
                'runtime_verified': runtime,
                'status': 'online',
                'trust_level': 'hardware',
                'failed_challenges': 0,
                'last_challenge_verified': '2026-09-30T08:10:00Z',
                'os_version': '26.6.0',
                'verification': {'app_attest': {'state': 'pending'}, 'legacy': {'state': 'verified'}},
            },
        ]
    }


class Runner:
    """Answers the read-only commands the guard may run; records every call."""

    def __init__(self):
        self.calls = []
        self.version, self.stderr = '0.9.11', CLI_STDERR
        self.boot = BOOT
        self.filevault = 'FileVault is Off.'
        self.sw_vers = SW_VERS_26_6

    def __call__(self, args, **kwargs):
        self.calls.append(tuple(args))
        out, err = '', ''
        if args[-1] == '--version':
            out, err = self.version + '\n', self.stderr
        elif args[0].endswith('sysctl'):
            out = '{ sec = %d, usec = 0 } Wed Sep 30 03:10:00 2026\n' % self.boot
        elif args[0].endswith('fdesetup'):
            out = self.filevault + '\n'
        elif args[0].endswith('sw_vers'):
            out = self.sw_vers
        return SimpleNamespace(returncode=0, stdout=out, stderr=err)


def fake_push():
    push = Mock()
    push.enqueue_notice.return_value = True
    push.has_event.return_value = False
    push.ready.return_value = False  # Mac notifications only
    return push


class Harness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = pathlib.Path(self.tmp.name)
        (self.home / '.darkbloom' / 'bin').mkdir(parents=True)
        (self.home / '.darkbloom' / 'bin' / 'darkbloom').write_text('#!/bin/sh\n')
        self.prefs = self.home / 'SoftwareUpdate.plist'
        self.managed = self.home / 'Managed SoftwareUpdate.plist'  # never this Mac's real one
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        OptimizerStore(self.h)  # opt_network and the other optimizer tables
        self.settings = NotificationSettings(self.h)
        self.push = fake_push()
        self.now = T0
        self.alerts = Alerts(self.h, self.settings, self.push, clock=lambda: self.now)
        self.runner = Runner()
        self.os = g.system_version('26.6', '25G72')
        self.raw = daemon_state()
        self.running = True
        self.marker = None
        self.ctx = {'account': ACCOUNT, 'device': device_id({'attestation_public_key': KEY})}
        self.guard = self.make_guard()

    def make_guard(self):
        return g.ReleaseGuard(
            self.h,
            alerts=self.alerts,
            home=self.home,
            context=self.context,
            runner=self.runner,
            clock=lambda: self.now,
            os_reader=lambda: self.os,
            update_prefs=str(self.prefs),
            managed_prefs=str(self.managed),
        )

    def context(self, now):
        out = dict(self.ctx)
        written = now if self.running else now - 600
        out['raw'] = {**self.raw, 'written_at': written} if self.raw is not None else {}
        out['marker'] = self.marker
        return out

    def tick(self, seconds=30):
        self.now += seconds
        self.guard.tick(self.now)

    def run_for(self, minutes, step=30):
        for _ in range(int(minutes * 60 // step)):
            self.tick(step)

    def credit(self, moment, model=MODEL, micro=1000):
        with self.h.lock:
            count = self.h.db.execute('SELECT COUNT(*) FROM credits').fetchone()[0]
            self.h.db.execute(
                'INSERT INTO credits VALUES(?,?,?,?,?,?)', (ACCOUNT, count + 1, moment, model, micro, 10)
            )
            self.h.db.commit()

    def changes(self):
        return self.guard.view(self.now)['changes']

    def notifications(self):
        with self.h.lock:
            return self.h.db.execute(
                'SELECT kind,title,body FROM native_notifications ORDER BY at'
            ).fetchall()

    def update_to(self, version='0.9.12', started=None, **state):
        """Darkbloom restarts into `version` at `started` (03:10 unless given)."""
        started = at(3, 10) if started is None else started
        self.raw = daemon_state(version, started=started, **state)
        self.now = max(self.now, started + 5)
        self.guard.tick(self.now)

    def warning(self, name):
        return next((w for w in self.guard.view(self.now)['warnings'] if w['id'] == name), None)


# --- parsers ----------------------------------------------------------------------------------


class ParserTests(unittest.TestCase):
    def test_versions_order_releases_candidates_and_the_floor(self):
        k = g.version_key
        self.assertGreater(k('0.9.12'), k('0.9.12-rc1'))
        self.assertGreater(k('0.9.12-rc1'), k('0.9.11'))
        self.assertGreater(k('0.9.10'), k('0.9.9'))
        self.assertEqual(k('v0.9.5'), k('0.9.5'))
        self.assertEqual(k('26.7.1'), k('26.7.1+build7'))
        for bad in (None, '', 'garbage', '1.2.3.4.5', 7):
            self.assertIsNone(k(bad))
        self.assertTrue(g.below('0.9.4', g.MIN_PROVIDER_VERSION))
        self.assertFalse(g.below('0.9.5', g.MIN_PROVIDER_VERSION))
        self.assertFalse(g.below('garbage', g.MIN_PROVIDER_VERSION))
        self.assertEqual(g.major('26.7.1'), 26)

    def test_watchdog_log_gives_the_update_gate_and_skips_the_rest(self):
        events = g.parse_watchdog(WATCHDOG_LOG)
        self.assertEqual(
            [(e['kind'], e['version']) for e in events],
            [('promoted', '0.9.0'), ('failed-start', '0.9.1'), ('promoted', '0.9.1'), ('promoted', '0.9.11')],
        )
        self.assertEqual(events[0]['at'], datetime(2026, 9, 7, 8, 6, 46, tzinfo=timezone.utc).timestamp())
        self.assertEqual(events[0]['detail'], {'stabilization': 600})
        self.assertEqual(events[1]['detail'], {'attempt': 1, 'limit': 3})
        times = ('2026-09-30T08:01:00Z', '2026-09-30T08:06:00Z', '2026-09-30T08:11:00Z')
        log = ROLLBACK_LOG.format(t1=times[0], t2=times[1], t3=times[2], t4='2026-09-30T08:20:00Z')
        rollback = g.parse_watchdog(log)
        self.assertEqual(
            [e['kind'] for e in rollback],
            ['failed-start'] * 3
            + ['rollback', 'rollback-refused', 'quarantined', 'installed', 'update-refused'],
        )
        self.assertEqual(rollback[3]['version'], '0.9.12')
        self.assertEqual(rollback[3]['detail'], {'restored': '0.9.11'})
        self.assertIn('disk full', rollback[4]['detail']['message'])
        self.assertEqual(rollback[6]['version'], '0.9.13')
        self.assertEqual(g.parse_watchdog(None), [])

    def test_cli_output_gives_its_version_and_its_own_warnings(self):
        out = g.parse_cli('0.9.11\n', CLI_STDERR)
        self.assertEqual(out['version'], '0.9.11')
        self.assertEqual(len(out['notices']), 1)
        notice = out['notices'][0]
        self.assertEqual((notice['id'], notice['macos']), ('mdm-phase-out', '26.6.0'))
        self.assertIn('Keep your Darkbloom profile installed until `darkbloom unenroll`', notice['text'])
        banner = g.parse_cli('0.9.11\n', BANNER + 'Warning: something new happened.\n')
        self.assertEqual([n['id'] for n in banner['notices']], ['update-available', 'cli-warning'])
        self.assertEqual(banner['notices'][0]['version'], '0.9.12')
        self.assertEqual(banner['notices'][1]['text'], 'Warning: something new happened.')
        self.assertIsNone(g.parse_cli('', '')['version'])

    def test_system_version_readers(self):
        self.assertEqual(g.parse_sw_vers(SW_VERS_26_6), {'version': '26.6', 'build': '25G72', 'extra': None})
        self.assertEqual(g.shown_macos(g.parse_sw_vers(SW_VERS_RSR)), '26.3.1 (a)')
        self.assertIsNone(g.parse_sw_vers('ProductVersion: soon\n'))
        runner = Runner()
        runner.sw_vers = SW_VERS_RSR
        # No SystemVersion.plist: sw_vers answers.
        reading = g.read_macos(runner, path='/nonexistent/SystemVersion.plist')
        self.assertEqual(reading['build'], '25D771280a')
        self.assertEqual(runner.calls, [('/usr/bin/sw_vers',)])
        with tempfile.NamedTemporaryFile(suffix='.plist') as handle:
            handle.write(plistlib.dumps({'ProductVersion': '26.7.1', 'ProductBuildVersion': '25G241'}))
            handle.flush()
            self.assertEqual(g.read_macos(runner, handle.name)['version'], '26.7.1')
        boot = '{ sec = 1789129248, usec = 598154 } Thu Sep 10 07:20:48 2026'
        self.assertEqual(g.parse_boottime(boot), 1789129248.0)
        self.assertIsNone(g.parse_boottime('nope'))
        self.assertTrue(g.parse_filevault('FileVault is On.\n'))
        self.assertFalse(g.parse_filevault('FileVault is Off.\n'))
        self.assertIsNone(g.parse_filevault('Error: unknown'))

    def test_pending_updates_keep_automatic_installs_within_the_major_version(self):
        out = g.pending_macos(UPDATE_PREFS, 26)
        self.assertEqual(out['minor'], 'macOS Tahoe 26.7.1')
        self.assertEqual(out['major'], 'macOS 27.0.1')  # an upgrade, never installed on its own
        self.assertTrue(out['autoInstall'])
        on_27 = g.pending_macos(UPDATE_PREFS, 27)
        self.assertEqual((on_27['minor'], on_27['major']), ('macOS 27.0.1', None))
        self.assertFalse(g.pending_macos({'RecommendedUpdates': []}, 26)['autoInstall'])
        self.assertIsNone(g.pending_macos(None, 26)['autoInstall'])

    def test_provider_toml_auto_update(self):
        self.assertTrue(g.parse_auto_update('[backend]\nenabled_models = [ "a" ]\n'))
        self.assertFalse(g.parse_auto_update('[provider]\nauto_update = false # Pieh0\n[backend]\n'))
        self.assertFalse(g.parse_auto_update('provider.auto_update = false\n'))
        self.assertTrue(g.parse_auto_update('[backend]\nauto_update = false\n'))  # another table
        self.assertIsNone(g.parse_auto_update(None))


# --- advice -----------------------------------------------------------------------------------


class AdviceTests(unittest.TestCase):
    NOTICE = g.parse_cli('0.9.11', CLI_STDERR)['notices'][0]

    def never_early_removal(self, warning):
        words = ('%s %s' % (warning['text'], warning['fix'])).lower()
        self.assertNotIn('remove', words)
        self.assertNotIn('delete', words)
        if 'unenroll' in words:
            self.assertIn('until darkbloom says the move to app attest is ready', words)

    def test_macos_26_is_told_to_upgrade_and_keep_the_profile(self):
        w = g.attest_readiness(daemon_state(), '26.6', self.NOTICE, 'macOS 27.0.1', True)
        self.assertEqual((w['id'], w['level']), ('mdm-phase-out', 'warn'))
        self.assertEqual(w['quote'], self.NOTICE['text'])  # the CLI's own words
        self.assertEqual(w['source'], 'darkbloom-cli')
        self.assertIn('macOS 26.6', w['text'])
        self.assertIn('no work and no base reward', w['text'])
        self.assertIn('Keep the Darkbloom profile installed', w['fix'])
        self.assertIn('with FileVault on it waits for your login', w['fix'])
        self.assertIn('macOS 27.0.1 is already offered', w['fix'])
        self.never_early_removal(w)
        # Without the CLI (and before the macOS reading): the daemon-state reason alone.
        bare = g.attest_readiness(daemon_state(), None)
        self.assertEqual((bare['id'], bare['source']), ('mdm-phase-out', 'daemon-state'))
        self.never_early_removal(bare)

    def test_profile_removal_is_offered_only_when_darkbloom_says_it_is_ready(self):
        attest = dict(availability=None, level='self_signed', path='app_attest')
        self.assertIsNone(g.attest_readiness(daemon_state(**attest, ready=False), '27.0.1'))
        ready = g.attest_readiness(daemon_state(**attest, ready=True), '27.0.1')
        self.assertEqual((ready['id'], ready['level']), ('mdm-removal-ready', 'info'))
        self.assertIn('the profile can be removed now', ready['fix'])
        # Ready is only meaningful on an App Attest authorization (what unenroll checks).
        legacy = g.attest_readiness(daemon_state(availability=None, ready=True), '27.0.1')
        self.assertEqual(legacy['id'], 'app-attest-pending')
        self.never_early_removal(legacy)
        self.assertIn('Keep the Darkbloom profile installed', legacy['fix'])
        blocked = g.attest_readiness(
            daemon_state(availability='is_supported_false', level='self_signed', path='none'),
            '27.0.1',
        )
        self.assertEqual((blocked['id'], blocked['level']), ('app-attest-unavailable', 'problem'))
        self.assertIn('logged-in session', blocked['fix'])
        self.never_early_removal(blocked)
        self.assertEqual(blocked['title'], "App Attest isn't available on this Mac")
        self.assertIn("Darkbloom doesn't let this Mac serve", blocked['text'])
        other = g.attest_readiness(daemon_state(availability='not_app_bundle'), '27.0.1')
        self.assertEqual(other['level'], 'warn')  # still serving through MDM
        self.assertIn('update Darkbloom to its latest version', other['fix'])
        self.assertIn("Darkbloom isn't running as its signed app", other['text'])
        self.assertIsNone(g.attest_readiness(daemon_state(availability=None), None))
        self.assertIsNone(g.attest_readiness({}, '26.6'))

    def test_the_filevault_heads_up_needs_an_automatic_update_and_filevault(self):
        pending = g.pending_macos(UPDATE_PREFS, 26)
        w = g.restart_heads_up(pending, True)
        self.assertEqual(
            w['text'],
            'macOS Tahoe 26.7.1 is set to install by itself, which restarts this Mac. With '
            'FileVault on, this Mac then waits for your login and earns nothing until you log in.',
        )
        self.assertIsNone(g.restart_heads_up(pending, False))
        self.assertIsNone(g.restart_heads_up({**pending, 'autoInstall': False}, True))
        self.assertIsNone(g.restart_heads_up({**pending, 'minor': None}, True))

    def test_alert_bodies_fit_a_notification(self):
        short = g.alert_body('It broke.', 'Restart Darkbloom.')
        self.assertEqual(short, 'It broke. Restart Darkbloom.')
        long = g.alert_body('x' * 200, 'y' * 200)
        self.assertLessEqual(len(long), g.ALERT_LENGTH)
        self.assertTrue(long.endswith('Open BloomGauge for the fix.'))
        self.assertLessEqual(len(g.alert_body('z' * 400, None)), g.ALERT_LENGTH)


# --- changes and checks -------------------------------------------------------------------------


class DarkbloomCheckTests(Harness):
    def test_the_first_reading_is_a_baseline(self):
        self.tick()
        self.assertEqual(self.changes(), [])
        self.assertEqual(self.guard.state['darkbloom']['version'], '0.9.11')
        self.assertEqual(self.guard.state['macos']['version'], '26.6')
        again = self.make_guard()  # a relaunch reads the same versions: still no change
        self.now += 30
        again.tick(self.now)
        self.assertEqual(again.view(self.now)['changes'], [])

    def test_an_update_that_comes_back_passes_with_its_times(self):
        self.tick()
        # 03:10: 0.9.12 starts; the coordinator hasn't answered yet (no trust block).
        self.update_to('0.9.12', level=None)
        [change] = self.changes()
        self.assertEqual(
            (change['component'], change['previous'], change['version']),
            ('darkbloom', '0.9.11', '0.9.12'),
        )
        self.assertEqual(
            (change['status'], change['change'], change['startReason']),
            ('checking', 'update', 'update'),
        )
        self.assertEqual(change['at'], at(3, 10))
        self.assertIn('checking (0 of 30 min): waiting for verification', change['summary'])
        self.raw = daemon_state('0.9.12', started=at(3, 10))
        self.credit(at(3, 15), 'base_reward')
        self.run_for(5)
        self.assertEqual(self.changes()[0]['status'], 'checking')
        self.assertIn('verified, serving, waiting for paid work', self.changes()[0]['summary'])
        self.credit(at(3, 24))
        self.run_for(1)
        [change] = self.changes()
        self.assertEqual(change['status'], 'passed')
        self.assertEqual(
            change['summary'],
            'Darkbloom 0.9.12 installed at 03:10 — verified, serving, paid work resumed at 03:24',
        )
        self.assertEqual(change['times']['verifiedAt'], at(3, 10, 30))  # trust received_at
        self.assertEqual(self.notifications(), [])  # good news isn't an alert
        self.assertEqual(self.guard.view(self.now)['status'], 'warn')  # the macOS 27 warning stays

    def test_authorization_path_none_fails_after_30_awake_minutes_with_one_alert(self):
        self.tick()
        self.update_to('0.9.12', path='none')  # hardware trust, but no serving authorization (#1163)
        self.credit(at(3, 30), 'base_reward')  # another Mac's row can't pass the local links
        self.run_for(29)
        self.assertEqual(self.changes()[0]['status'], 'checking')
        self.assertEqual(self.notifications(), [])
        self.run_for(2)
        [change] = self.changes()
        self.assertEqual(change['status'], 'failed')
        self.assertEqual(change['problem']['link'], 'authorized')
        self.assertEqual(
            change['problem']['text'],
            "Darkbloom hasn't cleared this Mac to serve after the update, so it gets no work or "
            'base reward.',
        )
        self.assertEqual(
            change['problem']['fix'],
            "Restart Darkbloom (Stop, then Start in Model controls). If that doesn't help in 10 "
            'minutes, update Darkbloom to its latest version.',
        )
        self.assertTrue(
            change['summary'].startswith(
                "Darkbloom 0.9.12 installed at 03:10 — Darkbloom hasn't cleared this Mac"
            )
        )
        [(kind, title, body)] = self.notifications()
        self.assertEqual((kind, title), ('problems', 'BloomGauge · after the Darkbloom update'))
        self.assertTrue(body.startswith("Darkbloom 0.9.12 (installed 03:10): Darkbloom hasn't"))
        # The whole fix fits in the notification.
        self.assertTrue(body.endswith('update Darkbloom to its latest version.'))
        self.assertLessEqual(len(body), g.ALERT_LENGTH)
        self.run_for(10)
        self.assertEqual(len(self.notifications()), 1)
        self.assertEqual(self.changes()[0]['alert'], 'sent')
        self.assertEqual(self.guard.view(self.now)['status'], 'problem')

    def test_a_darkbloom_wide_problem_does_not_use_up_the_window(self):
        """A network-wide problem (network_health) is neither the Mac's nor the update's fault:
        the check waits it out, as the watchdog and the budget do, then judges the Mac."""
        self.tick()
        self.update_to('0.9.12', path='none')
        self.ctx['outage'] = {'since': at(3, 12), 'scope': 'network', 'dropPct': 60}
        self.run_for(45)
        [change] = self.changes()
        self.assertEqual(change['status'], 'checking')
        self.assertEqual(change['outage'], {'since': at(3, 12), 'scope': 'network'})
        self.assertIn('waiting out a Darkbloom-wide problem', change['summary'])
        self.assertEqual(self.notifications(), [])
        del self.ctx['outage']
        self.run_for(29)
        self.assertEqual(self.changes()[0]['status'], 'checking')
        self.run_for(2)
        [change] = self.changes()
        self.assertEqual((change['status'], change['problem']['link']), ('failed', 'authorized'))
        self.assertEqual(len(self.notifications()), 1)

    def test_sleep_and_a_deliberate_stop_do_not_use_up_the_window(self):
        self.tick()
        self.update_to('0.9.12', level=None)
        self.run_for(10)
        for _ in range(6):  # asleep: the loop resumes an hour later each time
            self.tick(3600)
        self.assertEqual(self.changes()[0]['status'], 'checking')
        self.assertAlmostEqual(self.changes()[0]['awakeMinutes'], 10.0, delta=1)
        # Darkbloom stopped on purpose (`darkbloom stop`, the Darkbloom app's Pause).
        self.running = False
        self.marker = {'state': 'clean', 'exit_cause': 'lifecycle_command', 'exited_at': self.now}
        self.run_for(60)
        [change] = self.changes()
        self.assertEqual(change['status'], 'checking')
        self.assertIn('paused while Darkbloom is stopped', change['summary'])
        self.assertLess(change['awakeMinutes'], 12)
        # A day later with no answer: closed, no alert.
        self.now += g.GIVE_UP_SECONDS
        self.tick()
        self.assertEqual(self.changes()[0]['status'], 'incomplete')
        self.assertEqual(self.notifications(), [])

    def test_a_crashed_update_names_darkbloom_s_own_failed_starts(self):
        self.tick()
        self.update_to('0.9.12')
        log = ROLLBACK_LOG.format(t1=utc(at(3, 12)), t2=utc(at(3, 17)), t3=utc(at(9, 0)), t4=utc(at(9, 5)))
        (self.home / '.darkbloom' / 'watchdog.log').write_text(log.splitlines()[0] + '\n')
        self.running = False  # not a lifecycle stop: a failed start
        self.run_for(31)
        [change] = self.changes()
        self.assertEqual((change['status'], change['problem']['link']), ('failed', 'running'))
        self.assertEqual(
            change['problem']['text'],
            "Darkbloom isn't running after the update: the new version failed to start (try 1 "
            'of 3).',
        )
        self.assertIn(
            'goes back to the previous version after 3 failed starts', change['problem']['fix']
        )
        self.assertIn('start it in Model controls', change['problem']['fix'])
        self.assertEqual(change['failedStarts'], 1)

    def fetch_stats(self, minutes, runtime):
        """The app's /v1/stats fetch runs every minute."""
        for _ in range(minutes):
            self.tick()
            self.tick()
            self.guard.on_network('stats', stats(runtime=runtime), self.now)

    def test_runtime_unverified_in_public_stats_fails_the_check_and_warns(self):
        self.tick()
        self.update_to('0.9.12')
        self.credit(at(3, 15), 'base_reward')
        self.fetch_stats(1, False)
        self.assertIsNone(self.warning('runtime-unverified'))  # one reading is not enough
        self.fetch_stats(2, False)
        self.assertEqual(self.warning('runtime-unverified')['level'], 'problem')
        self.assertIs(self.guard.view(self.now)['darkbloom']['runtimeVerified'], False)
        self.fetch_stats(29, False)
        [change] = self.changes()
        self.assertEqual((change['status'], change['problem']['link']), ('failed', 'runtime'))
        self.assertIn(
            "Darkbloom's network doesn't count this Mac's software as verified",
            change['problem']['text'],
        )
        self.assertTrue(change['problem']['fix'].startswith('Restart Darkbloom (Stop, then Start'))
        self.assertIs(change['links']['runtime'], False)

    def test_runtime_verified_passes_and_other_sessions_do_not_count(self):
        self.tick()
        self.update_to('0.9.12')
        self.guard.on_network('stats', stats(runtime=False, session='another-mac'), self.now)
        self.guard.on_network('stats', {'providers': 'garbage'}, self.now)
        self.guard.on_network('capacity', stats(runtime=False), self.now)
        self.assertIsNone(self.guard.stats)
        self.fetch_stats(2, True)
        self.credit(self.now + 60, 'base_reward')
        self.credit(self.now + 120)
        self.fetch_stats(3, True)
        [change] = self.changes()
        self.assertEqual(change['status'], 'passed')
        self.assertIs(change['links']['runtime'], True)
        self.assertIsNone(self.warning('runtime-unverified'))

    def test_runtime_readings_from_before_the_restart_do_not_count(self):
        self.tick()
        self.guard.on_network('stats', stats(runtime=False), self.now)  # the old session's row
        self.update_to('0.9.12')
        self.tick()
        self.assertIsNone(self.changes()[0]['links']['runtime'])

    def test_no_paid_work_fails_only_when_the_model_has_demand(self):
        self.tick()
        self.update_to('0.9.12')
        self.credit(at(3, 15), 'base_reward')
        with self.h.lock:
            self.h.db.executemany(
                'INSERT INTO opt_network VALUES(?,?,?,?,?,?)',
                [(int(at(3, 30) + 60 * i), MODEL, 3.0, 1.0, 20.0, 20.0) for i in range(12)],
            )
            self.h.db.commit()
        self.run_for(31)
        [change] = self.changes()
        self.assertEqual((change['status'], change['problem']['link']), ('failed', 'paid'))
        self.assertIn('gemma-4-26b-qat-4bit has demand', change['problem']['text'])
        self.assertTrue(change['demand'])

    def test_no_paid_work_passes_without_demand(self):
        self.tick()
        self.update_to('0.9.12')
        self.credit(at(3, 15), 'base_reward')
        # guardian_verdict's reading wins over opt_network when that module runs.
        self.ctx['verdict'] = {'code': 'base_only', 'demand': {'present': False}}
        self.run_for(31)
        [change] = self.changes()
        self.assertEqual(change['status'], 'passed')
        self.assertEqual(
            change['summary'],
            'Darkbloom 0.9.12 installed at 03:10 — verified, serving; no paid work yet (no demand '
            'for gemma-4-26b-qat-4bit)',
        )

    def test_a_rollback_is_recorded_and_checked(self):
        self.tick()
        self.update_to('0.9.12')
        log = ROLLBACK_LOG.format(t1=utc(at(3, 12)), t2=utc(at(3, 17)), t3=utc(at(3, 22)), t4=utc(at(3, 40)))
        (self.home / '.darkbloom' / 'watchdog.log').write_text(log)
        self.run_for(13)
        self.update_to('0.9.11', started=at(3, 23))
        changes = self.changes()
        self.assertEqual([c['version'] for c in changes], ['0.9.11', '0.9.12'])
        back, broken = changes
        self.assertEqual((back['change'], back['previous'], back['status']), ('rollback', '0.9.12', 'checking'))
        self.assertTrue(back['summary'].startswith('Darkbloom rolled back to 0.9.11 at 03:23'))
        self.assertEqual(broken['status'], 'superseded')
        self.assertEqual((broken['failedStarts'], broken['rolledBackTo']), (3, '0.9.11'))
        self.assertIn('replaced by 0.9.11', broken['summary'])
        kinds = [u['kind'] for u in self.guard.view(self.now)['darkbloomUpdates']]
        self.assertEqual(kinds.count('rollback'), 1)
        self.assertEqual(self.guard.view(self.now)['counts21d']['rollback'], 1)

    def test_watchdog_lines_are_recorded_once(self):
        path = self.home / '.darkbloom' / 'watchdog.log'
        path.write_text(WATCHDOG_LOG)
        self.tick()
        rows = g.release_events(self.h, 0, T0 + 86400, g.WATCHDOG_KINDS)
        self.assertEqual(len(rows), 4)
        path.write_text(WATCHDOG_LOG + '\n')  # rewritten, nothing new
        self.run_for(2)
        self.assertEqual(len(g.release_events(self.h, 0, T0 + 86400, g.WATCHDOG_KINDS)), 4)
        with open(path, 'a') as handle:
            handle.write('[%s] watchdog: v0.9.12 passed 600s stabilization; promoted\n' % utc(at(4, 0)))
        self.run_for(2)
        promoted = g.release_events(self.h, 0, T0 + 86400, ('promoted',))
        self.assertEqual([r['version'] for r in promoted], ['0.9.0', '0.9.1', '0.9.11', '0.9.12'])

    def test_darkbloom_s_update_history_is_summarized_from_credits(self):
        promoted = at(2, 0)
        start = promoted - 600
        (self.home / '.darkbloom' / 'watchdog.log').write_text(
            '[%s] watchdog: v0.9.11 passed 600s stabilization; promoted\n' % utc(promoted)
        )
        for offset in (-900, -600, -300, 600, 900):
            self.credit(start + offset, 'base_reward')
        self.credit(start - 100)
        self.credit(start + 300)
        self.tick()
        view = self.guard.view(self.now)
        [update] = view['darkbloomUpdates']
        self.assertEqual(
            update['afterRestart'],
            'base reward paused for 10 min; paid work back 5 min after the restart',
        )
        self.assertEqual(update['baseMissedEpochs'], 2)
        self.assertEqual(update['startedAbout'], start)
        self.assertEqual(
            view['latest'],
            'Darkbloom updated itself to 0.9.11 at 01:50 — base reward paused for 10 min; paid '
            'work back 5 min after the restart',
        )

    def test_gaps_that_began_before_the_restart_are_not_blamed_on_the_update(self):
        promoted = at(2, 0)
        start = promoted - 600
        (self.home / '.darkbloom' / 'watchdog.log').write_text(
            '[%s] watchdog: v0.9.11 passed 600s stabilization; promoted\n' % utc(promoted)
        )
        self.credit(start - 2400, 'base_reward')  # idle-unloaded 40 min before the update
        self.credit(start + 240, 'base_reward')
        self.credit(start + 1800)  # and no paid work in the hour before it
        self.tick()
        [update] = self.guard.view(self.now)['darkbloomUpdates']
        self.assertEqual(
            update['afterRestart'],
            'base reward back 4 min after the restart (it had paused before); first paid work '
            '30 min after the restart (none in the hour before it)',
        )
        self.assertIsNone(update['baseMissedEpochs'])

    def test_a_promotion_without_records_says_so(self):
        (self.home / '.darkbloom' / 'watchdog.log').write_text(WATCHDOG_LOG)
        self.tick()
        updates = self.guard.view(self.now)['darkbloomUpdates']
        texts = {u['version']: u['afterRestart'] for u in updates if u['kind'] == 'promoted'}
        self.assertEqual(texts['0.9.0'], 'no BloomGauge records from then')

    def ready_minute(self, moment, seconds=60.0, jobs=0.0):
        with self.h.lock:
            self.h.db.execute(
                'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                (ACCOUNT, self.ctx['device'], int(moment // 60 * 60), MODEL, seconds, jobs, 0, 0),
            )
            self.h.db.commit()

    def test_another_mac_s_credits_never_pass_this_mac_s_check(self):
        """Several Macs on one account (Wave 1, Review A5/B2): another Mac's base reward and jobs
        can't pass this Mac's check; its own verified-ready minutes and served requests do."""
        self.guard.shared = lambda account, device, now: True
        self.tick()
        self.update_to('0.9.12')
        self.credit(at(3, 15), 'base_reward')  # another Mac's
        self.credit(at(3, 16))  # another Mac's job
        self.run_for(5)
        [change] = self.changes()
        self.assertEqual(change['status'], 'checking')
        self.assertFalse(change['links']['base'])
        self.assertFalse(change['links']['paid'])
        self.ready_minute(at(3, 20))  # this Mac verified ready
        self.run_for(1)
        self.assertTrue(self.changes()[0]['links']['base'])
        self.assertEqual(self.changes()[0]['status'], 'checking')
        self.ready_minute(at(3, 22), jobs=2)  # its own daemon served requests
        self.run_for(1)
        [change] = self.changes()
        self.assertEqual(change['status'], 'passed')
        self.assertEqual(change['times']['paidAt'], at(3, 22))

    def test_a_shared_account_s_update_history_says_it_can_t_tell(self):
        self.guard.shared = lambda account, device, now: True
        promoted = at(2, 0)
        (self.home / '.darkbloom' / 'watchdog.log').write_text(
            '[%s] watchdog: v0.9.11 passed 600s stabilization; promoted\n' % utc(promoted)
        )
        self.credit(promoted - 900, 'base_reward')
        self.credit(promoted, 'base_reward')
        self.tick()
        [update] = self.guard.view(self.now)['darkbloomUpdates']
        self.assertIn('other Macs earn on this account', update['afterRestart'])

    def test_one_incident_one_alert_after_a_stall_or_manager_notice(self):
        """A failed check isn't alerted when this Mac already got a problem notice since the
        change (the stall ladder's hold, the manager's or the budget's notices). A recovery that
        worked (a notice with its 'recovered' event) doesn't count."""
        from optimizer_store import OptimizerStore

        store = OptimizerStore(self.h)
        device = self.ctx['device']
        self.tick()
        self.update_to('0.9.12', path='none')
        store.event(ACCOUNT, device, at(3, 12), 'recovered', MODEL, 'Restored.')
        store.event(ACCOUNT, device, at(3, 12), 'manager-notice', MODEL, 'Restored.')  # good news
        self.run_for(31)
        [change] = self.changes()
        self.assertEqual(change['status'], 'failed')
        self.assertEqual(change['alert'], 'sent')
        self.assertEqual(len(self.notifications()), 1)
        # The next update: a hold already told the owner no work arrives.
        self.update_to('0.9.13', path='none', started=self.now + 60)
        store.event(ACCOUNT, device, self.now + 120, 'stall-hold', MODEL, 'No work arriving.')
        self.run_for(31)
        change = self.changes()[0]
        self.assertEqual((change['version'], change['status']), ('0.9.13', 'failed'))
        self.assertEqual(change['alert'], 'covered')
        self.assertEqual(len(self.notifications()), 1)  # still one
        # Another Mac's notice (another device) doesn't cover this one.
        self.assertFalse(self.guard.covered(ACCOUNT, 'other-device', at(3, 0), self.now))

    def test_no_paid_work_is_left_to_the_stall_ladder_while_it_works_on_it(self):
        """The stall ladder owns a no-paid-work incident once it takes a step (a test request, a
        restart): it sends its own notice if it stops trying, so the check isn't alerted too.
        A step doesn't cover a different broken link."""
        from optimizer_store import OptimizerStore

        store = OptimizerStore(self.h)
        device = self.ctx['device']
        self.tick()
        self.update_to('0.9.12')
        self.credit(at(3, 15), 'base_reward')
        with self.h.lock:
            self.h.db.executemany(
                'INSERT INTO opt_network VALUES(?,?,?,?,?,?)',
                [(int(at(3, 30) + 60 * i), MODEL, 3.0, 1.0, 20.0, 20.0) for i in range(12)],
            )
            self.h.db.commit()
        store.event(ACCOUNT, device, at(3, 25), 'stall-probe', MODEL, 'A test request.')
        self.run_for(31)
        [change] = self.changes()
        self.assertEqual((change['status'], change['problem']['link']), ('failed', 'paid'))
        self.assertEqual(change['alert'], 'covered')
        self.assertEqual(self.notifications(), [])
        self.assertTrue(self.guard.covered(ACCOUNT, device, at(3, 10), self.now, 'paid'))
        self.assertFalse(self.guard.covered(ACCOUNT, device, at(3, 10), self.now, 'authorized'))

    def test_alerts_go_only_to_this_mac_s_account(self):
        self.ctx['device'] = 'another-mac'
        self.tick()
        self.update_to('0.9.12', path='none')
        self.run_for(31)
        self.assertEqual(self.changes()[0]['status'], 'failed')
        self.assertEqual(self.notifications(), [])


class MacosCheckTests(Harness):
    def test_a_macos_update_after_a_wait_at_the_login_window_is_checked(self):
        self.tick()  # baseline: macOS 26.6
        # 03:10 the update restarts the Mac; FileVault holds it at the login window until 07:45,
        # when BloomGauge starts again.
        self.now = at(7, 45)
        self.os = g.system_version('26.7.1', '25G241')
        self.raw = daemon_state('0.9.11', started=at(7, 45, 20))
        self.guard = self.make_guard()
        self.guard.tick(self.now)
        [change] = self.changes()
        self.assertEqual(
            (change['component'], change['previous'], change['version']), ('macos', '26.6', '26.7.1')
        )
        self.assertEqual((change['at'], change['bootAt'], change['loginAt']), (BOOT, BOOT, at(7, 45)))
        self.credit(at(7, 50), 'base_reward')
        self.credit(at(7, 58))
        self.run_for(1)
        [change] = self.changes()
        self.assertEqual(change['status'], 'passed')
        self.assertEqual(
            change['summary'],
            'macOS 26.7.1 installed at 03:10 — Darkbloom verified, serving, paid work resumed at '
            '07:58; this Mac waited 4 h 35 min for a login after the restart',
        )
        self.assertIn(('/usr/sbin/sysctl', '-n', 'kern.boottime'), self.runner.calls)

    def test_mdm_verification_after_a_macos_restart_gets_an_hour(self):
        self.tick()
        self.now = at(7, 45)
        self.os = g.system_version('26.7.1', '25G241')
        # Secure Enclave verified, the MDM check still to come: path none until it passes.
        self.raw = daemon_state('0.9.11', started=at(7, 45), level='self_signed', path='none')
        self.guard = self.make_guard()
        self.guard.tick(self.now)
        self.run_for(31)
        [change] = self.changes()
        self.assertEqual(change['status'], 'checking')
        self.assertIn('checking (31 of 60 min): waiting for verification', change['summary'])
        self.run_for(30)
        [change] = self.changes()
        self.assertEqual((change['status'], change['problem']['link']), ('failed', 'authorized'))
        self.assertEqual(
            change['problem']['text'],
            "Darkbloom hasn't finished verifying this Mac after the macOS update, so it gets no "
            'work or base reward.',
        )
        self.assertEqual(
            change['problem']['fix'],
            "Keep the Darkbloom profile installed. If it's still waiting at %s, restart Darkbloom "
            '(Stop, then Start in Model controls).' % g.when(change['settledAt'] + 1800, self.now),
        )
        [(kind, title, body)] = self.notifications()
        self.assertEqual((kind, title), ('problems', 'BloomGauge · after the macOS update'))
        self.assertTrue(body.startswith("macOS 26.7.1 (installed 03:10): Darkbloom hasn't"))
        self.assertTrue(body.endswith('(Stop, then Start in Model controls).'))

    def test_a_darkbloom_update_gets_no_verification_grace(self):
        self.tick()
        self.update_to('0.9.12', level='self_signed', path='none')
        self.run_for(31)
        [change] = self.changes()
        self.assertEqual((change['status'], change['problem']['link']), ('failed', 'authorized'))

    def test_a_mac_without_darkbloom_records_but_does_not_check(self):
        self.raw = None
        (self.home / '.darkbloom' / 'bin' / 'darkbloom').unlink()
        self.tick()
        self.os = g.system_version('26.7.1', '25G241')
        self.guard.due_at.pop('os')
        self.tick()
        [change] = self.changes()
        self.assertEqual((change['status'], change['summary']), ('recorded', 'macOS 26.7.1 installed at 03:10'))
        self.assertNotIn(('/usr/bin/fdesetup', 'status'), self.runner.calls)
        self.assertEqual([c for c in self.runner.calls if c[-1] == '--version'], [])


class WarningTests(Harness):
    def test_below_the_version_floor_warns_and_alerts_once(self):
        self.raw = daemon_state('0.9.4')
        self.run_for(2)
        w = self.warning('below-minimum')
        self.assertEqual(w['level'], 'problem')
        self.assertIn('Darkbloom 0.9.4 is below the minimum version the network accepts (0.9.5)', w['text'])
        self.assertTrue(self.guard.view(self.now)['darkbloom']['belowMinimum'])
        self.run_for(5)
        [(kind, title, body)] = self.notifications()
        self.assertEqual((kind, title), ('problems', 'BloomGauge · Darkbloom is out of date'))
        self.assertIn('Update Darkbloom to its latest version', body)
        self.make_guard().tick(self.now + 30)  # a relaunch remembers it was told
        self.assertEqual(len(self.notifications()), 1)
        self.raw = daemon_state('0.9.5')
        self.run_for(1)
        self.assertIsNone(self.warning('below-minimum'))

    def test_turning_off_darkbloom_s_updates_is_shown(self):
        config = self.home / 'provider.toml'
        config.write_text('[provider]\nauto_update = false\n')
        self.raw = {**daemon_state('0.9.4'), 'config_path': str(config)}
        self.tick()
        self.assertFalse(self.guard.view(self.now)['darkbloom']['autoUpdate'])
        self.assertEqual(self.warning('auto-update-off')['level'], 'info')
        self.assertIn('turn its automatic updates back on', self.warning('below-minimum')['fix'])

    def test_the_cli_s_notices_and_a_waiting_restart(self):
        self.runner.stderr = CLI_STDERR + BANNER + 'Warning: `darkbloom doctor` found one thing.\n'
        self.runner.version = '0.9.12'  # installed, while 0.9.11 still runs
        self.tick()
        view = self.guard.view(self.now)
        self.assertEqual(view['darkbloom']['installed'], '0.9.12')
        self.assertEqual(view['appAttest']['cliNotice'], g.parse_cli('', CLI_STDERR)['notices'][0]['text'])
        # Review W2-B N5: the update banner can't print without the CLI's update check (read_cli
        # turns it off), so it is never passed on; the CLI's other warnings are, without backticks.
        self.assertIsNone(self.warning('update-available'))
        said = self.warning('cli-warning')
        self.assertEqual(said['text'], 'Warning: darkbloom doctor found one thing.')
        self.assertEqual(said['quote'], 'Warning: `darkbloom doctor` found one thing.')
        self.assertIsNone(self.warning('restart-pending'))
        self.run_for(16)
        self.assertEqual(
            self.warning('restart-pending')['text'],
            'Darkbloom 0.9.12 is installed, but this Mac still runs 0.9.11.',
        )
        self.assertEqual(self.guard.view(self.now)['darkbloom']['running'], '0.9.11')

    def test_filevault_heads_up_goes_at_once_with_quiet_hours_off(self):
        """Andrew, Sep 30: quiet hours are off by default, so the heads-up doesn't wait (03:10)."""
        prefs = {'update': 'macOS Tahoe 26.7.1', 'autoInstall': True, 'autoLogin': False}
        self.ctx['power'] = SimpleNamespace(filevault=True, prefs=prefs)
        self.run_for(5)
        [(_, title, _)] = self.notifications()
        self.assertEqual(title, 'BloomGauge · a macOS update will restart this Mac')

    def test_filevault_heads_up_goes_once_and_waits_for_quiet_hours(self):
        self.ctx['power'] = SimpleNamespace(
            filevault=True, prefs={'update': 'macOS Tahoe 26.7.1', 'autoInstall': True, 'autoLogin': False}
        )
        self.settings.save({'quietHours': {'enabled': True, 'start': '00:00', 'end': '08:00'}})
        self.run_for(5)
        w = self.warning('macos-restart-filevault')
        self.assertIn('With FileVault on, this Mac then waits for your login', w['text'])
        self.assertEqual(self.notifications(), [])  # 03:10: quiet hours
        self.now = at(8, 5)
        self.run_for(2)
        [(kind, title, body)] = self.notifications()
        self.assertEqual(kind, 'power' if 'power' in KINDS else 'problems')
        self.assertEqual(title, 'BloomGauge · a macOS update will restart this Mac')
        self.assertEqual(
            body,
            'macOS Tahoe 26.7.1 is set to install by itself, which restarts this Mac. With '
            'FileVault on, this Mac then waits for your login and earns nothing until you log in. '
            "Install it yourself while you're at the Mac (System Settings → General → Software "
            'Update), and log in right after the restart.',
        )
        self.run_for(5)
        self.make_guard().tick(self.now + 30)
        self.assertEqual(len(self.notifications()), 1)
        self.assertNotIn(('/usr/bin/fdesetup', 'status'), self.runner.calls)  # G5 read it
        self.assertEqual(self.guard.view(self.now)['macos']['fileVault'], True)

    def test_filevault_is_read_here_without_the_power_module(self):
        with open(self.prefs, 'wb') as handle:
            plistlib.dump(UPDATE_PREFS, handle)
        self.runner.filevault = 'FileVault is On.'
        self.now = at(9, 0)
        self.run_for(2)
        view = self.guard.view(self.now)
        self.assertEqual(
            (view['macos']['pendingUpdate'], view['macos']['pendingUpgrade'], view['macos']['fileVault']),
            ('macOS Tahoe 26.7.1', 'macOS 27.0.1', True),
        )
        self.assertIsNotNone(self.warning('macos-restart-filevault'))
        self.assertIn(
            'macOS 27.0.1 is already offered in Software Update', self.warning('mdm-phase-out')['fix']
        )
        self.assertEqual(len(self.notifications()), 1)
        self.assertEqual(self.runner.calls.count(('/usr/bin/fdesetup', 'status')), 1)  # daily

    def test_the_daily_cap_holds_further_alerts_until_tomorrow(self):
        today = time.strftime('%Y-%m-%d', time.localtime(self.now))
        self.guard.state.update(day=today, count=g.ALERT_DAILY_CAP)
        self.raw = daemon_state('0.9.4')
        self.run_for(2)
        self.assertEqual(self.notifications(), [])
        self.now = at(23, 59) + 120  # the next day
        self.run_for(1)
        self.assertEqual(len(self.notifications()), 1)

    def test_every_command_is_read_only(self):
        self.runner.filevault = 'FileVault is On.'
        self.tick()
        self.update_to('0.9.12')
        self.os = g.system_version('26.7.1', '25G241')
        self.guard.due_at.pop('os')
        self.run_for(35)
        self.assertTrue(self.runner.calls)
        for call in self.runner.calls:
            self.assertTrue(
                any(call[-len(allowed):] == allowed for allowed in READ_ONLY), call
            )
        darkbloom = [c for c in self.runner.calls if c[-1] == '--version']
        self.assertTrue(all(c[0].endswith('/.darkbloom/bin/darkbloom') for c in darkbloom))


class ViewTests(Harness):
    def test_the_view_before_and_after_the_first_pass(self):
        early = self.guard.view(self.now)
        self.assertFalse(early['ready'])
        self.assertEqual(early['changes'], [])
        self.tick()
        view = self.guard.view(self.now)
        self.assertLessEqual(
            {
                'at',
                'ready',
                'status',
                'latest',
                'darkbloom',
                'macos',
                'appAttest',
                'check',
                'changes',
                'darkbloomUpdates',
                'counts21d',
                'warnings',
                'windowMinutes',
            },
            set(view),
        )
        self.assertTrue(view['ready'])
        self.assertEqual(view['darkbloom']['running'], '0.9.11')
        self.assertEqual(view['darkbloom']['minimum'], '0.9.5')
        self.assertEqual(view['macos']['version'], '26.6')
        self.assertEqual(view['appAttest']['availabilityReason'], 'os_below_27')
        self.assertEqual(view['appAttest']['authorizationPath'], 'legacy')
        self.assertIs(view['appAttest']['mdmRemovalReady'], False)
        self.assertEqual([w['id'] for w in view['warnings']], ['mdm-phase-out'])
        json.dumps(view)  # served as JSON

    def test_the_daemon_state_file_is_read_when_the_context_has_none(self):
        (self.home / '.darkbloom' / 'daemon-state.json').write_text(
            json.dumps({**daemon_state('0.9.11'), 'written_at': self.now + 30})
        )
        guard = g.ReleaseGuard(
            self.h,
            home=self.home,
            runner=self.runner,
            clock=lambda: self.now,
            os_reader=lambda: self.os,
            update_prefs=None,  # not this Mac's real preferences
            managed_prefs=None,
        )
        guard.tick(self.now + 30)
        self.assertEqual(guard.view(self.now + 30)['darkbloom']['running'], '0.9.11')

    def test_old_rows_are_pruned(self):
        (self.home / '.darkbloom' / 'watchdog.log').write_text(WATCHDOG_LOG)
        self.tick()
        self.assertEqual(len(g.release_events(self.h, 0, T0 + 1, g.WATCHDOG_KINDS)), 4)
        self.guard.prune(T0 + g.KEEP_SECONDS)
        self.assertEqual(len(g.release_events(self.h, 0, T0 + 1, g.WATCHDOG_KINDS)), 0)

    def test_a_saved_version_that_does_not_parse_is_a_new_baseline(self):
        """Review W2-B N2: a corrupt or hand-edited cache is a new baseline, never a TypeError on
        every tick; the next real update is checked as usual."""
        self.h.cache(g.STATE_KEY, {'darkbloom': {'version': 'garbage'}, 'macos': {'version': 7}})
        self.guard = self.make_guard()
        self.tick()
        self.tick()
        self.assertEqual(self.changes(), [])
        self.assertEqual(self.guard.state['darkbloom']['version'], '0.9.11')
        self.assertEqual(self.guard.state['macos']['version'], '26.6')
        self.update_to('0.9.12')
        [change] = self.changes()
        self.assertEqual((change['previous'], change['status']), ('0.9.11', 'checking'))


class FirstRunTests(Harness):
    """Sep 30: Darkbloom updated itself to 0.9.12 at 00:02; G9 first ran at 10:23 (1.36.63
    installed) and took 0.9.12 as its baseline. No change row, an update list of watchdog
    promotions only (0.9.12 left none) and a headline naming 0.9.11 while 0.9.12 ran."""

    SEP_30_LOG = WATCHDOG_LOG  # promotions up to 0.9.11 (Sep 28 04:06 UTC); none for 0.9.12

    def first_run(self, started=None, budget=None, saved=None):
        (self.home / '.darkbloom' / 'watchdog.log').write_text(self.SEP_30_LOG)
        if budget is not None:
            self.h.cache(g.BUDGET_KEY, {'version': budget})
        if saved is not None:
            self.h.cache(g.STATE_KEY, {'darkbloom': {'version': saved}})
        self.raw = daemon_state('0.9.12', started=at(0, 2) if started is None else started)
        self.now = at(10, 23, 55)
        self.guard = self.make_guard()
        self.guard.tick(self.now)

    def test_the_sep_30_update_is_recorded_on_the_first_run(self):
        self.first_run()
        [change] = self.changes()
        self.assertEqual(
            (change['component'], change['version'], change['previous'], change['change']),
            ('darkbloom', '0.9.12', '0.9.11', 'update'),
        )
        self.assertEqual((change['at'], change['status']), (at(0, 2), 'recorded'))
        self.assertEqual(change['source'], 'daemon-state (first run)')
        self.assertEqual(
            change['summary'],
            'Darkbloom updated itself to 0.9.12 at 00:02 (was 0.9.11) — seen after it happened, '
            'so BloomGauge didn’t check it',
        )
        row = g.release_events(self.h, at(0, 0), at(1, 0), ('darkbloom',))[0]
        self.assertEqual(row['detail']['previousFrom'], 'update history')
        view = self.guard.view(self.now)
        self.assertEqual(view['latest'], change['summary'])
        self.assertEqual(view['darkbloom']['running'], '0.9.12')
        self.assertIsNone(view['check'])  # nothing to check eight hours on
        first = view['darkbloomUpdates'][0]
        self.assertEqual(
            (first['kind'], first['version'], first['previous'], first['at']),
            ('version-change', '0.9.12', '0.9.11', at(0, 2)),
        )
        self.assertEqual([u['kind'] for u in view['darkbloomUpdates'][1:]].count('promoted'), 3)
        self.run_for(40)
        self.assertEqual(self.changes()[0]['status'], 'recorded')
        self.assertEqual(self.notifications(), [])  # history, not an alert
        again = self.make_guard()  # a relaunch records nothing twice
        self.now += 30
        again.tick(self.now)
        self.assertEqual(len(again.view(self.now)['changes']), 1)

    def test_the_restart_budget_s_live_record_names_the_version_before(self):
        # G4 saw it live: {value: 0.9.12, change: {at: 00:02:00.35, what: v0.9.12 replaced
        # v0.9.11}}; daemon-state's started_at is the same start.
        self.SEP_30_LOG = ''
        self.first_run(
            started=at(0, 2),
            budget={
                'value': '0.9.12',
                'change': {'at': at(0, 2) + 0.35, 'what': 'v0.9.12 replaced v0.9.11'},
            },
        )
        [change] = self.changes()
        self.assertEqual((change['previous'], change['at']), ('0.9.11', at(0, 2)))
        row = g.release_events(self.h, at(0, 0), at(1, 0), ('darkbloom',))[0]
        self.assertEqual(row['detail']['previousFrom'], 'restart budget')

    def test_a_later_restart_of_the_new_version_keeps_the_update_s_time(self):
        # Darkbloom restarted on 0.9.12 at 08:00 (a model switch); the budget kept the 00:02 update.
        self.first_run(
            started=at(8, 0),
            budget={
                'value': '0.9.12',
                'change': {'at': at(0, 2), 'what': 'v0.9.12 replaced v0.9.11'},
            },
        )
        [change] = self.changes()
        self.assertEqual((change['previous'], change['at']), ('0.9.11', at(0, 2)))

    # Darkbloom's promotions on Andrew's Mac, Sep 30 (watchdog.log, exactly as written).
    SEP_30_PROMOTIONS = (
        '[2026-09-30T05:13:44Z] watchdog: v0.9.12 passed 600s stabilization; promoted\n',
        '[2026-09-30T18:56:41Z] watchdog: v0.9.13 passed 600s stabilization; promoted\n',
        '[2026-09-30T20:51:18Z] watchdog: v0.9.14 passed 600s stabilization; promoted\n',
    )

    def promoted_run(self, version, lines, started, now, reason='manual'):
        """G9's first run with no restart-budget record (a first install of a Guardian build),
        Darkbloom on `version` since `started` (daemon-state keeps only that start's reason)."""
        self.setUp()
        (self.home / '.darkbloom' / 'watchdog.log').write_text(WATCHDOG_LOG + ''.join(lines))
        self.raw = daemon_state(version, started=started)
        self.raw['app_attest']['process']['start_reason'] = reason
        self.now = now
        self.guard = self.make_guard()
        self.guard.tick(self.now)
        [change] = self.changes()
        return change

    def update_seen(self):
        """What B30's hold and the screen read (guardian_report.darkbloom_change), or None."""
        import guardian_report

        return guardian_report.darkbloom_change(self.guard.query, self.h.cache, self.now)

    def test_the_update_time_comes_from_darkbloom_s_promotion(self):
        # Review N4: Darkbloom restarted on the new version later (a model switch, start reason
        # 'manual'); the update's time is its promotion less the stabilization it passed.
        lines = self.SEP_30_PROMOTIONS
        for version, previous, shown, promoted in (
            ('0.9.12', '0.9.11', 1, '2026-09-30T05:13:44Z'),
            ('0.9.13', '0.9.12', 2, '2026-09-30T18:56:41Z'),
            ('0.9.14', '0.9.13', 3, '2026-09-30T20:51:18Z'),
        ):
            began = g.iso_time(promoted) - 600
            change = self.promoted_run(version, lines[:shown], began + 3 * 3600, began + 4 * 3600)
            self.assertEqual((change['version'], change['previous']), (version, previous))
            self.assertEqual((change['at'], change['status']), (began, 'recorded'))
            self.assertIn('updated itself to %s at %s' % (version, g.when(began, self.now)),
                          change['summary'])  # fmt: skip
            row = g.release_events(self.h, began - 60, began + 60, ('darkbloom',))[0]
            self.assertNotIn('atUnknown', row['detail'])
            self.assertIsNone(row['detail']['startReason'])  # the model switch's, not the update's
            found = self.update_seen()
            self.assertEqual((found['at'], found['version']), (began, version))
        # 0.9.12 started at 05:03:44Z (00:03:44 CDT), the ~00:02 self-update the handoff names.
        self.assertEqual(utc(g.iso_time('2026-09-30T05:13:44Z') - 600), '2026-09-30T05:03:44Z')

    def test_the_stabilization_seconds_are_read_from_the_line(self):
        line = '[2026-09-30T20:51:18Z] watchdog: v0.9.14 passed 900s stabilization; promoted\n'
        promoted = g.iso_time('2026-09-30T20:51:18Z')
        change = self.promoted_run(
            '0.9.14', self.SEP_30_PROMOTIONS[:2] + (line,), promoted + 3600, promoted + 7200
        )
        self.assertEqual((change['at'], change['previous']), (promoted - 900, '0.9.13'))

    def test_without_a_promotion_line_the_update_s_time_is_unknown(self):
        # No promotion for 0.9.12 (it may have come at an earlier restart than this 08:00 one):
        # recorded "by 08:00", and B30 and the screen don't take it as 08:00.
        change = self.promoted_run('0.9.12', (), at(8, 0), at(10, 23, 55))
        self.assertEqual((change['version'], change['previous']), ('0.9.12', '0.9.11'))
        self.assertEqual(change['at'], at(8, 0))
        self.assertTrue(change['summary'].startswith('Darkbloom updated itself to 0.9.12 by 08:00'))
        row = g.release_events(self.h, at(0, 0), at(11, 0), ('darkbloom',))[0]
        self.assertTrue(row['detail']['atUnknown'])
        self.assertIsNone(self.update_seen())
        # A start that says it was the update is the update's own.
        change = self.promoted_run('0.9.12', (), at(8, 0), at(10, 23, 55), reason='update')
        self.assertEqual(self.update_seen()['at'], at(8, 0))

    def test_a_record_made_before_the_promotion_waits_for_it(self):
        # G9 first ran 3 min after a self-update, during Darkbloom's 10-min stabilization: no
        # promotion line yet, so the time is pending. The line at +10 min sets it to the restart.
        restart = at(8, 0)
        promotion = '[%s] watchdog: v0.9.12 passed 600s stabilization; promoted\n'
        for promoted, settled in ((restart + 600, restart), (None, None)):
            change = self.promoted_run('0.9.12', (), restart, restart + 180)
            log = self.home / '.darkbloom' / 'watchdog.log'
            self.assertEqual(change['at'], restart)
            row = g.release_events(self.h, restart - 60, restart + 60, ('darkbloom',))[0]
            self.assertTrue(row['detail']['atUnknown'])
            self.assertEqual(row['detail']['promotionWaitUntil'], restart + 180 + g.PROMOTION_WAIT)
            self.assertIsNone(self.update_seen())
            if promoted is not None:
                log.write_text(WATCHDOG_LOG + promotion % utc(promoted))
            for minutes in range(4, 70, 2):
                self.now = restart + minutes * 60
                self.guard.tick(self.now)
            [row] = g.release_events(self.h, 0, self.now, ('darkbloom',))
            self.assertNotIn('promotionWaitUntil', row['detail'])
            if settled is not None:
                self.assertEqual(row['at'], settled)
                self.assertNotIn('atUnknown', row['detail'])
                self.assertEqual(self.update_seen()['at'], settled)
            else:  # nothing by +60 min: it stays unknown, even if the line comes later
                self.assertTrue(row['detail']['atUnknown'])
                log.write_text(WATCHDOG_LOG + promotion % utc(self.now))
                self.now += 120
                self.guard.tick(self.now)
                self.assertIsNone(self.update_seen())

    def test_a_baseline_that_already_named_the_new_version_is_caught_up(self):
        # 1.36.63 saved 0.9.12 as its baseline at 10:23; this build reads the same state later.
        self.first_run(saved='0.9.12')
        [change] = self.changes()
        self.assertEqual((change['version'], change['previous']), ('0.9.12', '0.9.11'))

    def test_no_change_without_a_recent_start_or_another_version_before(self):
        self.first_run(started=at(10, 23, 55) - g.FIRST_RUN_SECONDS - 60)  # over a day ago
        self.assertEqual(self.changes(), [])
        # A restart of the version the watchdog last promoted is no update.
        self.setUp()
        self.SEP_30_LOG = WATCHDOG_LOG
        (self.home / '.darkbloom' / 'watchdog.log').write_text(WATCHDOG_LOG)
        self.raw = daemon_state('0.9.11', started=at(8, 0))
        self.now = at(10, 23)
        self.guard = self.make_guard()
        self.guard.tick(self.now)
        self.assertEqual(self.changes(), [])
        # Nothing recorded before it: a new install, not an update.
        self.setUp()
        self.raw = daemon_state('0.9.12', started=at(8, 0))
        self.now = at(10, 23)
        self.guard = self.make_guard()
        self.guard.tick(self.now)
        self.assertEqual(self.changes(), [])

    def test_the_headline_names_the_running_version(self):
        # Older than a day: not recorded, and the only promotion is 0.9.11's.
        self.first_run(started=at(10, 23, 55) - g.FIRST_RUN_SECONDS - 3600)
        view = self.guard.view(self.now)
        self.assertEqual(view['changes'], [])
        self.assertTrue(view['latest'].startswith('Darkbloom 0.9.12 is running (since Sep 29'))
        self.assertNotIn('0.9.11', view['latest'])

    def test_a_later_update_seen_live_is_checked_as_usual(self):
        self.first_run()
        self.update_to('0.9.13', started=at(11, 0))
        changes = self.changes()
        self.assertEqual([c['version'] for c in changes], ['0.9.13', '0.9.12'])
        self.assertEqual((changes[0]['previous'], changes[0]['status']), ('0.9.12', 'checking'))



def oct1(hour, minute, second=0.0):
    return time.mktime((2026, 10, 1, hour, minute, 0, 0, 0, -1)) + second


class SameVersionRetryTests(Harness):
    """Oct 1 on Andrew's Mac (guardian_release_events #19-#26): Darkbloom updated itself
    0.9.14 -> 0.9.15 at 18:08:56; its watchdog relaunched 0.9.15 after a failed start at
    18:14:19 (the restart budget moved its change time to that start), and rolled back to
    0.9.14 at 18:25:11 after 3 failed starts. The relaunch went down the first-run path while
    BloomGauge was running: #19's check was 'superseded' ("replaced by 0.9.15") and #21 said
    "seen after it happened, so BloomGauge didn't check it". A start of the same version while
    its check is open continues that check; only another version supersedes it."""

    UPDATE = oct1(18, 8, 56.35)
    RELAUNCH = oct1(18, 14, 19.57)
    ROLLBACK = oct1(18, 25, 11.42)

    def setUp(self):
        super().setUp()
        self.raw = daemon_state('0.9.14', started=oct1(15, 41))
        self.now = oct1(18, 0)
        self.guard.tick(self.now)  # 0.9.14, the baseline

    def budget(self, at, version='0.9.15', before='0.9.14'):
        """G4's live record, as guardian_budget.track_version keeps it (a relaunch of the new
        version within its hold moves the change's time to that start)."""
        self.h.cache(
            g.BUDGET_KEY,
            {
                'version': {
                    'value': version,
                    'change': {'at': at, 'what': 'v%s replaced v%s' % (version, before)},
                }
            },
        )

    def watchdog(self, *lines):
        text = ''.join('[%s] watchdog: %s\n' % (utc(t), line) for t, line in lines)
        (self.home / '.darkbloom' / 'watchdog.log').write_text(WATCHDOG_LOG + text)

    def install(self):
        self.update_to('0.9.15', started=self.UPDATE)
        self.budget(self.UPDATE)
        self.run_for(5)

    def relaunch(self, started=None):
        started = self.RELAUNCH if started is None else started
        self.watchdog((started - 4.57, 'v0.9.15 failed start 1/3'))
        self.budget(started)
        self.raw = daemon_state('0.9.15', started=started)
        self.now = max(self.now, started + 11)
        self.guard.tick(self.now)

    def darkbloom_rows(self):
        return g.release_events(self.h, 0, self.now + 60, ('darkbloom',))

    def test_the_oct_1_relaunch_continues_the_check_and_the_rollback_supersedes_it(self):
        self.install()
        [first] = [c for c in self.changes() if c['version'] == '0.9.15']
        self.relaunch()
        changes = [c for c in self.changes() if c['version'] == '0.9.15']
        self.assertEqual(len(changes), 1)  # no first-run row
        [check] = changes
        self.assertEqual((check['id'], check['at'], check['status']), (first['id'], self.UPDATE, 'checking'))
        self.assertEqual(check['source'], 'daemon-state')
        self.assertEqual(check['restarts'], [self.RELAUNCH])
        self.assertEqual(check['times']['backAt'], self.UPDATE)  # the timeline stands
        self.assertTrue(check['summary'].startswith('Darkbloom 0.9.15 installed at 18:08 — checking ('))
        self.assertTrue(check['summary'].endswith('; it restarted at 18:14 during the check'))
        self.assertNotIn('didn’t check', self.guard.view(self.now)['latest'])
        self.assertNotIn('replaced', self.guard.view(self.now)['latest'])
        self.tick()  # the same start again records nothing more
        self.assertEqual(self.changes()[0]['restarts'], [self.RELAUNCH])
        # 18:25: 3 failed starts, rolled back to 0.9.14: another version supersedes, as before.
        self.watchdog(
            (oct1(18, 14, 15), 'v0.9.15 failed start 1/3'),
            (oct1(18, 19, 37), 'v0.9.15 failed start 2/3'),
            (oct1(18, 25, 2), 'v0.9.15 failed start 3/3'),
            (oct1(18, 25, 6), 'quarantined v0.9.15 and restored verified predecessor v0.9.14'),
        )
        self.now = oct1(18, 25)
        self.update_to('0.9.14', started=self.ROLLBACK)
        back, broken = self.changes()
        self.assertEqual((back['version'], back['change'], back['status']), ('0.9.14', 'rollback', 'checking'))
        self.assertEqual((broken['id'], broken['status']), (first['id'], 'superseded'))
        self.assertEqual((broken['failedStarts'], broken['rolledBackTo']), (3, '0.9.14'))
        self.assertEqual(
            broken['summary'],
            'Darkbloom 0.9.15 installed at 18:08 — replaced by 0.9.14 before its check finished; '
            'it restarted at 18:14 during the check',
        )
        self.assertEqual(len(self.darkbloom_rows()), 2)  # 0.9.15 and the rollback; no first-run row
        self.assertEqual(self.notifications(), [])

    def test_another_version_during_the_check_still_supersedes_it(self):
        self.install()
        self.update_to('0.9.16', started=oct1(18, 20))
        new, old = self.changes()
        self.assertEqual((new['version'], new['status'], new['previous']), ('0.9.16', 'checking', '0.9.15'))
        self.assertEqual((old['version'], old['status']), ('0.9.15', 'superseded'))
        self.assertIn('replaced by 0.9.16 before its check finished', old['summary'])
        self.assertEqual(old['restarts'], [])

    def test_several_restarts_are_counted_on_the_one_check(self):
        self.install()
        self.relaunch()
        self.run_for(4)
        self.relaunch(oct1(18, 19, 41))
        [check] = [c for c in self.changes() if c['version'] == '0.9.15']
        self.assertEqual(check['restarts'], [self.RELAUNCH, oct1(18, 19, 41)])
        self.assertTrue(
            check['summary'].endswith('; it restarted 2 times during the check (last at 18:19)')
        )
        self.credit(oct1(18, 22))  # paid work: the check passes, the restarts still noted
        self.tick()
        [check] = [c for c in self.changes() if c['version'] == '0.9.15']
        self.assertEqual(check['status'], 'passed')
        self.assertEqual(
            check['summary'],
            'Darkbloom 0.9.15 installed at 18:08 — verified, serving, paid work resumed at 18:22; '
            'it restarted 2 times during the check (last at 18:19)',
        )

    def test_a_relaunch_after_the_check_closed_records_nothing(self):
        self.install()
        self.credit(oct1(18, 12))
        self.tick()
        [check] = [c for c in self.changes() if c['version'] == '0.9.15']
        self.assertEqual(check['status'], 'passed')
        self.relaunch(oct1(18, 40))  # the budget moves its change to this start too
        self.run_for(2)
        changes = [c for c in self.changes() if c['version'] == '0.9.15']
        self.assertEqual(len(changes), 1)
        self.assertEqual((changes[0]['id'], changes[0]['status']), (check['id'], 'passed'))
        self.assertEqual(changes[0]['restarts'], [])  # a closed check is history
        self.assertEqual(changes[0]['summary'], check['summary'])
        self.assertIsNone(self.guard.view(self.now)['check'])

    def test_an_incomplete_check_does_not_mention_its_restarts(self):
        self.install()
        self.relaunch()
        self.running = False  # stopped from here on: the window's clock waits
        self.now += g.GIVE_UP_SECONDS
        self.guard.tick(self.now)
        [check] = [c for c in self.changes() if c['version'] == '0.9.15']
        self.assertEqual((check['status'], check['restarts']), ('incomplete', [self.RELAUNCH]))
        self.assertTrue(
            check['summary'].endswith(
                '— not checked: Darkbloom was stopped or this Mac asleep all along'
            )
        )
        self.assertNotIn('restarted', check['summary'])

    def test_bloomgauge_restarting_during_the_check_resumes_it(self):
        self.install()
        [before] = [c for c in self.changes() if c['version'] == '0.9.15']
        # BloomGauge quits and opens again 3 minutes later; Darkbloom kept running.
        self.now += 180
        self.guard = self.make_guard()
        self.guard.tick(self.now)
        self.run_for(2)
        [check] = [c for c in self.changes() if c['version'] == '0.9.15']
        self.assertEqual((check['id'], check['status'], check['restarts']), (before['id'], 'checking', []))
        self.assertGreater(check['awakeMinutes'], before['awakeMinutes'])  # its clock goes on
        self.assertIn('— checking (', check['summary'])

    def test_bloomgauge_restarting_across_a_relaunch_resumes_the_check(self):
        # Closed over the 18:14 relaunch: the first run after it sees a new start of 0.9.15.
        self.install()
        [before] = [c for c in self.changes() if c['version'] == '0.9.15']
        self.watchdog((self.RELAUNCH - 4.57, 'v0.9.15 failed start 1/3'))
        self.budget(self.RELAUNCH)
        self.raw = daemon_state('0.9.15', started=self.RELAUNCH)
        self.now = self.RELAUNCH + 60
        self.guard = self.make_guard()
        self.guard.tick(self.now)
        changes = [c for c in self.changes() if c['version'] == '0.9.15']
        self.assertEqual(len(changes), 1)
        [check] = changes
        self.assertEqual((check['id'], check['status']), (before['id'], 'checking'))
        self.assertEqual(check['restarts'], [self.RELAUNCH])
        self.credit(self.RELAUNCH + 120)
        self.run_for(1)
        self.assertEqual(self.changes()[0]['status'], 'passed')

class LivePromotionTests(Harness):
    """Review N4, live path: a change BloomGauge sees is recorded at daemon-state's started_at,
    or at its promotion less the stabilization when that is over 2 min earlier (updated while
    BloomGauge was closed, and Darkbloom restarted since). Never later."""

    UPDATE = at(3, 10)

    def promote(self, promoted, seconds=600):
        line = '[%s] watchdog: v0.9.12 passed %ds stabilization; promoted\n'
        line %= (utc(promoted), seconds)
        (self.home / '.darkbloom' / 'watchdog.log').write_text(WATCHDOG_LOG + line)

    def reopen(self, started, now):
        """BloomGauge opens again at `now`, Darkbloom on 0.9.12 since `started`."""
        self.raw = daemon_state('0.9.12', started=started)
        self.now = now
        self.guard = self.make_guard()
        self.guard.tick(self.now)

    def row(self):
        [row] = g.release_events(self.h, 0, self.now + 60, ('darkbloom',))
        return row

    def update_seen(self):
        import guardian_report

        return guardian_report.darkbloom_change(self.guard.query, self.h.cache, self.now)

    def test_running_during_the_update_keeps_started_at(self):
        self.tick()  # 0.9.11, the baseline
        self.update_to('0.9.12', started=self.UPDATE)
        self.assertEqual(self.row()['at'], self.UPDATE)
        self.assertIn('promotionWaitUntil', self.row()['detail'])  # stabilizing: no line yet
        self.promote(self.UPDATE + 600)
        self.run_for(15)
        row = self.row()
        self.assertEqual(
            (row['at'], row['previous'], row['status']), (self.UPDATE, '0.9.11', 'checking')
        )
        self.assertNotIn('promotionWaitUntil', row['detail'])
        self.assertEqual(self.update_seen()['at'], self.UPDATE)

    def test_closed_during_the_update_takes_the_promotion_s_time(self):
        self.tick()
        self.guard = None  # BloomGauge closed at 03:09:30; Darkbloom updates at 03:10
        self.promote(self.UPDATE + 600)
        # A model switch restarted 0.9.12 at 03:50; BloomGauge opens again at 04:00.
        self.reopen(self.UPDATE + 2400, self.UPDATE + 3000)
        row = self.row()
        self.assertEqual(
            (row['at'], row['version'], row['previous']), (self.UPDATE, '0.9.12', '0.9.11')
        )
        self.assertEqual(row['detail']['change'], 'update')
        self.assertEqual(self.update_seen()['at'], self.UPDATE)
        # Restarted during the stabilization (03:15) and seen at 03:17: moved once the line comes.
        self.setUp()
        self.tick()
        self.reopen(self.UPDATE + 300, self.UPDATE + 420)
        self.assertEqual(self.row()['at'], self.UPDATE + 300)
        self.promote(self.UPDATE + 600, seconds=600)
        self.run_for(10)
        self.assertEqual(self.row()['at'], self.UPDATE)
        self.assertEqual(self.update_seen()['at'], self.UPDATE)

    def test_the_sep_30_update_seen_live_is_recorded_at_its_restart(self):
        # BloomGauge running: 0.9.12 started 05:03:44Z, promoted 05:13:44Z (the real line).
        started = g.iso_time('2026-09-30T05:03:44Z')
        self.now = started - 120
        self.tick()
        self.update_to('0.9.12', started=started)
        (self.home / '.darkbloom' / 'watchdog.log').write_text(
            WATCHDOG_LOG
            + '[2026-09-30T05:13:44Z] watchdog: v0.9.12 passed 600s stabilization; promoted\n'
        )
        self.run_for(15)
        row = self.row()
        self.assertEqual(utc(row['at']), '2026-09-30T05:03:44Z')
        self.assertNotIn('promotionWaitUntil', row['detail'])
        self.assertNotIn('checkFrom', row['detail'])
        self.assertEqual(self.update_seen()['at'], started)  # B30's window starts here

    def test_a_moved_update_time_leaves_the_check_its_own_start(self):
        # BloomGauge closed during the 03:10 update; 0.9.12 served a job at 03:30 and restarted
        # for a model switch at 03:50; BloomGauge opens again at 03:52 on a healthy Mac.
        self.tick()
        self.guard = None
        self.promote(self.UPDATE + 600)
        self.credit(self.UPDATE + 1200)
        self.reopen(self.UPDATE + 2400, self.UPDATE + 2520)
        row = self.row()
        self.assertEqual((row['at'], row['detail']['checkFrom']), (self.UPDATE, self.UPDATE + 2400))
        self.assertEqual(self.update_seen()['at'], self.UPDATE)
        self.run_for(5)
        [change] = self.changes()
        self.assertEqual(change['status'], 'checking')  # judged only on what it watched
        self.assertIsNone(change['times']['paidAt'])  # 03:30 was before this check began
        self.assertEqual(change['times']['backAt'], self.UPDATE + 2400)
        self.assertEqual(change['awakeMinutes'], 5.0)
        self.assertEqual(self.notifications(), [])
        self.credit(self.now + 30)
        self.run_for(1)
        [change] = self.changes()
        self.assertEqual((change['status'], change['at']), ('passed', self.UPDATE))
        self.assertEqual(self.notifications(), [])

    def test_without_a_promotion_line_started_at_stands(self):
        self.tick()
        self.reopen(self.UPDATE + 2400, self.UPDATE + 3000)
        self.assertEqual(self.row()['at'], self.UPDATE + 2400)
        self.run_for(65, step=60)
        row = self.row()
        self.assertEqual(row['at'], self.UPDATE + 2400)
        self.assertNotIn('promotionWaitUntil', row['detail'])
        self.assertEqual(self.update_seen()['at'], self.UPDATE + 2400)
        # A line that would move it later never does.
        self.setUp()
        self.tick()
        self.update_to('0.9.12', started=self.UPDATE)
        self.promote(self.UPDATE + 3000)  # its start would be 03:50
        self.run_for(15)
        self.assertEqual(self.row()['at'], self.UPDATE)


class StatusReadingTests(Harness):
    """G9 keeps Darkbloom's status readings, so a lost base reward can be named afterwards."""

    def minutes(self, count, runtime=True):
        """Ticks with the app's /v1/stats fetch every minute."""
        for _ in range(count):
            self.tick()
            self.tick()
            self.guard.on_network('stats', stats(runtime=runtime), self.now)

    def test_readings_are_saved_on_change_and_every_15_minutes(self):
        self.ctx['verdict'] = {'code': 'not_eligible', 'link': 'unknown'}
        self.minutes(4)
        readings = g.release_readings(self.h, 0, self.now + 1)
        self.assertEqual(len(readings), 2)  # the first, then one with the network's reading
        last = readings[-1]
        self.assertEqual(
            (last['version'], last['connection'], last['warm']), ('0.9.11', 'online', [MODEL])
        )
        self.assertEqual(
            {k: last['stats'][k] for k in ('runtimeVerified', 'trustLevel', 'authorized')},
            {'runtimeVerified': True, 'trustLevel': 'hardware', 'authorized': True},
        )
        self.assertIsNone(last['stats']['currentModel'])  # the fixture lists none
        self.assertEqual(last['verdict'], {'code': 'not_eligible', 'link': 'unknown'})
        self.minutes(10)
        self.assertEqual(len(g.release_readings(self.h, 0, self.now + 1)), 2)
        self.minutes(4)
        self.assertEqual(len(g.release_readings(self.h, 0, self.now + 1)), 3)  # 15 minutes on
        self.guard.on_network('stats', stats(runtime=False), self.now)
        self.tick()  # changed: saved
        readings = g.release_readings(self.h, 0, self.now + 1)
        self.assertEqual(len(readings), 4)
        self.assertIs(readings[-1]['stats']['runtimeVerified'], False)
        self.assertLess(len(json.dumps(readings[-1])), 800)
        self.guard.on_network('stats', stats(runtime=True), self.now)
        self.tick()  # changed back, but within a minute of the last row
        self.assertEqual(len(g.release_readings(self.h, 0, self.now + 1)), 4)
        self.tick()
        self.assertEqual(len(g.release_readings(self.h, 0, self.now + 1)), 5)

    def test_the_network_s_model_for_this_mac_is_kept(self):
        data = stats()
        data['providers'][1]['current_model'] = MODEL
        self.tick()
        self.guard.on_network('stats', data, self.now)
        self.run_for(2)
        last = g.release_readings(self.h, 0, self.now + 1)[-1]
        self.assertEqual(last['stats']['currentModel'], MODEL)

    def test_readings_are_pruned_like_the_events(self):
        self.tick()
        self.assertEqual(len(g.release_readings(self.h, 0, self.now + 1)), 1)
        self.guard.prune(self.now + g.KEEP_SECONDS + 1)
        self.assertEqual(g.release_readings(self.h, 0, self.now + 1), [])
        with self.h.lock:
            self.h.db.executemany(
                'INSERT INTO guardian_release_readings VALUES(?,?)',
                [(float(i), '{}') for i in range(g.READINGS_LIMIT + 5)],
            )
        self.guard.prune(float(g.READINGS_LIMIT + 10))
        with self.h.lock:
            count = self.h.db.execute(
                'SELECT COUNT(*) FROM guardian_release_readings'
            ).fetchone()[0]
        self.assertEqual(count, g.READINGS_LIMIT)

    def test_nothing_is_saved_without_a_reading(self):
        self.running = False  # daemon-state stale, no network reading
        self.tick()
        self.assertEqual(g.release_readings(self.h, 0, self.now + 1), [])


class BaseRewardTests(Harness):
    """Review W2-B B1: Darkbloom pays no base reward below 24 GB (tier 0), and pool rationing
    (#878) zeroes busy Macs under 48 GB or over 96 GB. A missing base row then means nothing, so
    the check counts 'base' only where base rewards are known for this Mac, and paid work after
    the change passes it. Real failures still fail, with one alert."""

    def demand(self, load=4.0):
        with self.h.lock:
            self.h.db.executemany(
                'INSERT INTO opt_network VALUES(?,?,?,?,?,?)',
                [(int(at(3, 30) + 60 * i), MODEL, load, 0.0, 20.0, 20.0) for i in range(12)],
            )
            self.h.db.commit()

    def test_paid_work_with_no_base_row_ever_passes(self):
        self.tick()
        self.update_to('0.9.12')
        self.credit(at(3, 14))  # paid work; no base_reward row, ever
        self.run_for(5)
        [change] = self.changes()
        self.assertEqual(change['status'], 'passed')
        self.assertIs(change['links']['base'], True)
        self.assertIsNone(change['times']['baseAt'])
        self.assertEqual(
            change['summary'],
            'Darkbloom 0.9.12 installed at 03:10 — verified, serving, paid work resumed at 03:14',
        )
        self.assertEqual(self.notifications(), [])

    def test_a_16_gb_mac_with_its_model_loaded_passes_without_an_alert(self):
        """No base reward below 24 GB: no base row before or after the update, no paid work in
        the window and no known demand. The check ends passed, not failed on 'base'."""
        self.tick()
        self.update_to('0.9.12')
        self.run_for(5)
        [change] = self.changes()
        self.assertIsNone(change['links']['base'])
        self.assertIs(change['baseKnown'], False)
        self.assertIn(
            'checking (5 of 30 min): verified, serving, waiting for paid work', change['summary']
        )
        self.run_for(26)
        [change] = self.changes()
        self.assertEqual(change['status'], 'passed')
        self.assertIsNone(change['problem'])
        self.assertEqual(
            change['summary'],
            'Darkbloom 0.9.12 installed at 03:10 — verified, serving; no paid work yet',
        )
        self.run_for(10)
        self.assertEqual(self.notifications(), [])
        self.assertEqual(self.guard.view(self.now)['status'], 'warn')  # only the macOS 27 warning

    def test_the_verdict_saying_no_base_rewards_leaves_base_unknown(self):
        self.ctx['baseReward'] = False  # guardian_verdict's ledger: no base row in 30 days
        self.ctx['verdict'] = {'code': 'unknown', 'demand': {'present': False}}
        self.tick()
        self.update_to('0.9.12')
        self.run_for(31)
        [change] = self.changes()
        self.assertEqual((change['status'], change['links']['base']), ('passed', None))
        self.assertIn('no demand for gemma-4-26b-qat-4bit', change['summary'])
        self.assertEqual(self.notifications(), [])

    def test_a_rationed_busy_mac_that_had_base_before_passes_on_paid_work(self):
        for minute in (0, 5):  # base rewards before the update: known for this Mac
            self.credit(at(3, minute), 'base_reward')
        self.tick()
        self.update_to('0.9.12')
        self.run_for(3)
        [change] = self.changes()
        self.assertIs(change['baseKnown'], True)
        self.assertIs(change['links']['base'], False)  # none yet
        self.assertIn('verified, serving, waiting for a base reward', change['summary'])
        # Busy again at 03:14, and pool rationing zeroes its base reward: paid work passes it.
        self.credit(at(3, 14))
        self.credit(at(3, 15))
        self.run_for(3)
        [change] = self.changes()
        self.assertEqual(change['status'], 'passed')
        self.assertIs(change['links']['base'], True)
        self.assertIsNone(change['times']['baseAt'])
        self.assertEqual(self.notifications(), [])

    def test_a_real_verification_failure_still_fails_with_one_alert(self):
        self.ctx['baseReward'] = False
        self.tick()
        self.update_to('0.9.12', path='none')
        self.run_for(31)
        [change] = self.changes()
        self.assertEqual((change['status'], change['problem']['link']), ('failed', 'authorized'))
        self.assertIsNone(change['links']['base'])
        self.run_for(10)
        [(kind, title, _)] = self.notifications()
        self.assertEqual((kind, title), ('problems', 'BloomGauge · after the Darkbloom update'))

    def test_no_paid_work_while_the_model_has_demand_still_fails(self):
        self.tick()
        self.update_to('0.9.12')
        self.demand()
        self.run_for(31)
        [change] = self.changes()
        self.assertEqual((change['status'], change['problem']['link']), ('failed', 'paid'))
        self.assertIsNone(change['links']['base'])
        self.assertEqual(len(self.notifications()), 1)

    def test_no_base_reward_fails_where_base_rewards_are_known(self):
        """The verdict's ledger says this account gets base rewards: none for 30 awake minutes
        after the update, with every other link holding, is a real failure."""
        self.ctx['baseReward'] = True
        self.tick()
        self.update_to('0.9.12')
        self.run_for(31)
        [change] = self.changes()
        self.assertEqual((change['status'], change['problem']['link']), ('failed', 'base'))
        self.assertEqual(
            change['problem']['text'],
            "Darkbloom hasn't paid this Mac a base reward since the update, though BloomGauge's "
            'other checks pass.',
        )
        [(_, _, body)] = self.notifications()
        self.assertTrue(body.endswith('restart Darkbloom (Stop, then Start in Model controls).'))

    def test_a_base_row_in_the_day_before_the_change_makes_it_known(self):
        """Without the verdict: a base_reward credit in the 24 h before the change."""
        self.credit(at(3, 10) - 25 * 3600, 'base_reward')  # too old to count
        self.tick()
        self.update_to('0.9.12')
        self.run_for(1)
        self.assertIsNone(self.changes()[0]['links']['base'])
        self.credit(at(3, 10) - 20 * 3600, 'base_reward')
        self.run_for(1)
        [change] = self.changes()
        self.assertIs(change['baseKnown'], True)
        self.assertIs(change['links']['base'], False)


class RecoveryTests(Harness):
    """Review W2-B N1: a failed check whose links hold again is 'recovered' at that time, and
    the route's status follows the current links, not a day of 'problem'."""

    def test_a_failed_check_that_recovers_is_marked_and_the_route_follows(self):
        self.tick()
        self.update_to('0.9.12', path='none')
        self.run_for(31)
        [change] = self.changes()
        self.assertEqual(change['status'], 'failed')
        self.assertEqual(self.guard.view(self.now)['status'], 'problem')
        self.run_for(20)
        self.assertEqual(self.changes()[0]['status'], 'failed')  # still broken: still a problem
        # The owner restarts Darkbloom: cleared to serve again.
        self.raw = daemon_state('0.9.12', started=at(3, 10))
        self.tick()
        [change] = self.changes()
        self.assertEqual((change['status'], change['recoveredAt']), ('recovered', self.now))
        self.assertTrue(change['links']['authorized'])
        self.assertEqual(change['problem']['link'], 'authorized')  # what failed stays shown
        self.assertEqual(
            change['summary'],
            'Darkbloom 0.9.12 installed at 03:10 — recovered at %s after the check failed (this '
            "Mac wasn't verified)" % g.when(self.now, self.now),
        )
        view = self.guard.view(self.now)
        self.assertEqual(view['status'], 'warn')  # the macOS 27 warning, no longer a problem
        self.run_for(5)
        self.assertEqual(len(self.notifications()), 1)  # the failure's alert only

    def test_no_paid_work_recovers_when_paid_work_arrives(self):
        self.tick()
        self.update_to('0.9.12')
        self.credit(at(3, 15), 'base_reward')
        with self.h.lock:
            self.h.db.executemany(
                'INSERT INTO opt_network VALUES(?,?,?,?,?,?)',
                [(int(at(3, 30) + 60 * i), MODEL, 3.0, 1.0, 20.0, 20.0) for i in range(12)],
            )
            self.h.db.commit()
        self.run_for(31)
        self.assertEqual(self.changes()[0]['status'], 'failed')
        self.run_for(5)
        self.assertEqual(self.changes()[0]['status'], 'failed')  # every link holds, but no work
        self.credit(self.now + 10)
        self.run_for(1)
        self.assertEqual(self.changes()[0]['status'], 'recovered')

    def test_a_check_that_recovers_before_its_alert_could_go_sends_none(self):
        self.settings.save({'kinds': {'problems': {'mac': False, 'phone': True}}})  # no phone yet
        self.tick()
        self.update_to('0.9.12', path='none')
        self.run_for(31)
        self.assertEqual(self.changes()[0]['status'], 'failed')
        self.raw = daemon_state('0.9.12', started=at(3, 10))
        self.tick()
        self.assertEqual(self.changes()[0]['status'], 'recovered')
        self.push.ready.return_value = True  # a phone subscribes: nothing is left to tell it
        self.run_for(5)
        self.push.enqueue_notice.assert_not_called()

    def test_a_newer_change_makes_an_old_failure_history(self):
        self.tick()
        self.update_to('0.9.12', path='none')
        self.run_for(31)
        self.update_to('0.9.13', started=self.now + 60)
        self.credit(self.now + 120)
        self.run_for(3)
        newer, older = self.changes()
        self.assertEqual((newer['status'], older['status']), ('passed', 'failed'))
        self.assertNotEqual(self.guard.view(self.now)['status'], 'problem')

    def test_a_failure_older_than_a_day_is_no_longer_watched(self):
        self.tick()
        self.update_to('0.9.12', path='none')
        self.run_for(31)
        self.now += g.RECOVERY_SECONDS + 60
        self.raw = daemon_state('0.9.12', started=at(3, 10))
        self.tick()
        self.assertEqual(self.changes()[0]['status'], 'failed')  # history now
        self.assertNotEqual(self.guard.view(self.now)['status'], 'problem')


class ManagedPreferenceTests(Harness):
    def test_a_device_profile_s_automatic_install_setting_wins(self):
        """Review W2-B N6: the local preference has no AutomaticallyInstallMacOSUpdates (read as
        off), but a device profile turns automatic installs on: the heads-up still comes, also
        when G5 reads the local preference as off."""
        local = {k: v for k, v in UPDATE_PREFS.items() if k != 'AutomaticallyInstallMacOSUpdates'}
        self.assertFalse(g.pending_macos(local, 26)['autoInstall'])
        with open(self.prefs, 'wb') as handle:
            plistlib.dump(local, handle)
        with open(self.managed, 'wb') as handle:
            plistlib.dump({'AutomaticallyInstallMacOSUpdates': True}, handle)
        self.runner.filevault = 'FileVault is On.'
        self.now = at(9, 0)
        self.run_for(2)
        view = self.guard.view(self.now)
        self.assertEqual(
            (view['macos']['autoInstall'], view['macos']['autoInstallManaged']), (True, True)
        )
        self.assertIsNotNone(self.warning('macos-restart-filevault'))
        self.ctx['power'] = SimpleNamespace(
            filevault=True, prefs={'update': 'macOS Tahoe 26.7.1', 'autoInstall': False}
        )
        self.run_for(1)
        self.assertIsNotNone(self.warning('macos-restart-filevault'))
        managed_off = g.pending_macos(UPDATE_PREFS, 26, {'AutomaticallyInstallMacOSUpdates': False})
        self.assertEqual((managed_off['autoInstall'], managed_off['managed']), (False, True))
        self.assertFalse(g.pending_macos(UPDATE_PREFS, 26, {'Other': 1})['managed'])


class OneAlertPerIncidentTests(Harness):
    """Review W2-B N3: the stall ladder's hold notice is skipped for a no-work spell this module
    already alerted (a failed check that hasn't recovered, or the version floor)."""

    def paid_failure(self):
        self.tick()
        self.update_to('0.9.12')
        self.credit(at(3, 5), 'base_reward')
        self.credit(at(3, 15), 'base_reward')
        with self.h.lock:
            self.h.db.executemany(
                'INSERT INTO opt_network VALUES(?,?,?,?,?,?)',
                [(int(at(3, 30) + 60 * i), MODEL, 3.0, 1.0, 20.0, 20.0) for i in range(12)],
            )
            self.h.db.commit()
        self.run_for(31)
        [change] = self.changes()
        self.assertEqual((change['problem']['link'], change['alert']), ('paid', 'sent'))

    def test_problem_alerted_names_a_standing_alert_since_a_time(self):
        self.paid_failure()
        self.assertTrue(g.problem_alerted(self.h, at(3, 0), self.now))
        self.assertFalse(g.problem_alerted(self.h, self.now + 1, self.now + 600))  # later spell
        self.assertFalse(g.problem_alerted(self.h, self.now, at(3, 0)))
        self.credit(self.now + 10)  # paid work: recovered, so it no longer stands
        self.run_for(1)
        self.assertEqual(self.changes()[0]['status'], 'recovered')
        self.assertFalse(g.problem_alerted(self.h, at(3, 0), self.now))

    def test_the_version_floor_alert_counts(self):
        self.raw = daemon_state('0.9.4')
        self.run_for(2)
        self.assertEqual(len(self.notifications()), 1)
        self.assertTrue(g.problem_alerted(self.h, T0, self.now))
        self.assertFalse(g.problem_alerted(self.h, self.now + 1, self.now + 60))
        empty = History(':memory:')
        self.addCleanup(empty.close)
        self.assertFalse(g.problem_alerted(empty, T0, self.now))  # no table: it can't tell

    def test_the_stall_ladder_s_hold_after_this_alert_sends_nothing(self):
        import stall_control

        self.paid_failure()
        store = OptimizerStore(self.h)
        device = self.ctx['device']
        control = stall_control.StallControl(
            SimpleNamespace(store=store, lock=threading.RLock()),
            keychain=lambda: None,
            route=Mock(),
            local=Mock(),
        )
        # The ladder's test request and restart didn't bring work back; it stops trying.
        hold = self.now + 1200
        store.event(ACCOUNT, device, hold, 'stall-hold', MODEL, 'No work after a test request.')
        control.status = {'status': 'stalled', 'episodeStart': at(3, 5), 'taken': ['hold']}
        push = Mock()
        push.enqueue_notice.return_value = True
        push.has_event.return_value = False
        control.send_pending(ACCOUNT, device, push, hold + 5)
        push.enqueue_notice.assert_not_called()
        # A spell that began after the alert is another incident: its hold is told.
        store.event(ACCOUNT, device, hold + 3600, 'stall-hold', MODEL, 'No work after a restart.')
        control.status = {**control.status, 'episodeStart': hold + 1800}
        control.send_pending(ACCOUNT, device, push, hold + 3605)
        push.enqueue_notice.assert_called_once()


class AutopilotTests(Harness):
    """Review W2-C S3 for the update check: under Darkbloom Autopilot a Stop and Start in Model
    controls picks a model over Autopilot's choice, and BloomGauge itself sends no test request
    or restart (G1's pilot(): Keep this Mac earning and the stall ladder step back). The advice
    restarts Darkbloom from Terminal and promises nothing BloomGauge won't do; outside Autopilot
    it stays as it was."""

    def advice(self, link, pilot, raw=None, events=(), shared=False):
        change = {'kind': 'darkbloom', 'detail': {'accountShared': shared}}
        raw = raw or daemon_state()
        return g.problem_for(link, raw, change, list(events), MODEL, at(3, 40), autopilot=pilot)[1]

    def test_each_link_s_advice_under_autopilot(self):
        failed_start = [{'kind': 'failed-start', 'detail': {'attempt': 1, 'limit': 3}}]
        verifying = daemon_state(level='self_signed', path='none')
        cleared = daemon_state(path='none')
        terminal = g.RESTART_AUTOPILOT
        down = 'ask in Darkbloom’s Slack'
        expected = {
            'running': 'If it stays down, %s.' % down,
            'failed start': 'Darkbloom tries again by itself and goes back to the previous '
            'version after 3 failed starts. If it stays down, %s.' % down,
            'connected': "Check this Mac's internet connection. If it stays offline, %s."
            % terminal,
            'verifying': "Keep the Darkbloom profile installed. If it's still waiting at 04:10, "
            '%s.' % terminal,
            'not cleared': "%s. If that doesn't help in 10 minutes, update Darkbloom to its "
            'latest version.' % g.sentence(terminal),
            'runtime': "%s. If that doesn't clear it, update Darkbloom to its latest version."
            % g.sentence(terminal),
            'model': "With Darkbloom Autopilot on, BloomGauge can't start a model here. If it stays "
            'empty, '
            "check Autopilot's model set.",
            'base': 'Darkbloom may not count this Mac as ready yet. If this lasts, %s.' % terminal,
            'paid': "Darkbloom Autopilot is on for this Mac, so BloomGauge doesn't "
            'step in. If this lasts, %s.' % terminal,
        }
        got = {
            'running': self.advice('running', True),
            'failed start': self.advice('running', True, events=failed_start),
            'connected': self.advice('connected', True),
            'verifying': self.advice('authorized', True, verifying),
            'not cleared': self.advice('authorized', True, cleared),
            'runtime': self.advice('runtime', True),
            'model': self.advice('model', True),
            'base': self.advice('base', True),
            'paid': self.advice('paid', True),
        }
        self.assertEqual(got, expected)
        self.assertNotIn('test request', got['paid'])  # no promise BloomGauge won't keep
        self.assertNotIn('Keep this Mac earning', got['paid'])
        self.assertIn(terminal, self.advice('base', True, shared=True))
        refused = daemon_state(level='none', path='self_route')
        self.assertIn('R' + terminal[1:], self.advice('authorized', True, refused))
        # App Attest's own fixes restart from Terminal too.
        attest = daemon_state(level='self_signed', path='none', availability='is_supported_false')
        self.assertIn(terminal, self.advice('authorized', True, attest))
        other = daemon_state(level='self_signed', path='none', availability='not_app_bundle')
        self.assertEqual(
            self.advice('authorized', True, other),
            'On macOS 27 or later, update Darkbloom to its latest version to get its signed app, '
            'then %s.' % terminal,
        )
        # Outside Autopilot the advice is as before.
        self.assertEqual(
            self.advice('running', False), 'If it stays down, start it in Model controls.'
        )
        self.assertEqual(self.advice('model', False), 'Start your model in Model controls.')
        self.assertTrue(self.advice('paid', False).startswith('With Keep this Mac earning on'))
        self.assertIn('Stop, then Start in Model controls', self.advice('connected', False))

    def test_an_autopilot_mac_s_alert_restarts_darkbloom_from_terminal(self):
        self.tick()
        self.update_to('0.9.12', path='none', pilot=True)
        self.run_for(31)
        [change] = self.changes()
        problem = change['problem']
        self.assertEqual((problem['link'], problem['autopilot']), ('authorized', True))
        [(_, _, body)] = self.notifications()
        self.assertIn('Restart Darkbloom (Restart Darkbloom in Why not earning?; Autopilot stays on).', body)
        self.assertNotIn('Model controls', body)

    def test_g1_s_autopilot_scope_is_enough(self):
        self.ctx['scope'] = 'autopilot'  # G1 says so; this daemon-state has no Autopilot fields
        self.tick()
        self.update_to('0.9.12', path='none')
        self.run_for(31)
        problem = self.changes()[0]['problem']
        self.assertTrue(problem['autopilot'])
        self.assertTrue(problem['fix'].startswith('Restart Darkbloom (Restart Darkbloom in Why not earning?'))

    def test_no_paid_work_under_autopilot_promises_no_test_request(self):
        self.tick()
        self.update_to('0.9.12', pilot=True)
        with self.h.lock:
            self.h.db.executemany(
                'INSERT INTO opt_network VALUES(?,?,?,?,?,?)',
                [(int(at(3, 30) + 60 * i), MODEL, 3.0, 1.0, 20.0, 20.0) for i in range(12)],
            )
            self.h.db.commit()
        self.run_for(31)
        problem = self.changes()[0]['problem']
        self.assertEqual(problem['link'], 'paid')
        self.assertTrue(problem['fix'].startswith('Darkbloom Autopilot is on for this Mac'))
        [(_, _, body)] = self.notifications()
        self.assertNotIn('test request', body)
        self.assertNotIn('Model controls', body)

    def test_the_runtime_warning_says_bloomgauge_restarts_then_the_button(self):
        # Hotfix (Oct 8): BloomGauge restarts Darkbloom itself (StallControl.verify_check) in
        # every mode, Autopilot too; then Darkbloom's own button on its provider page.
        for pilot in (True, False):
            self.raw = daemon_state(pilot=pilot)
            for _ in range(3):
                self.tick()
                self.guard.on_network('stats', stats(runtime=False), self.now)
            fix = self.warning('runtime-unverified')['fix']
            self.assertEqual(fix, g.VERIFY_FIX)
            self.assertIn('BloomGauge restarts Darkbloom automatically', fix)
            self.assertIn('press Check serving verification', fix)
            self.assertNotIn('Model controls', fix)

    def test_verify_reading_counts_pending_and_runtime_streaks(self):
        self.tick()
        self.assertIsNone(self.guard.verify_reading(self.now))  # no row yet
        row = stats(runtime=False)
        self.guard.on_network('stats', row, self.now)
        first = self.now
        self.tick()
        self.guard.on_network('stats', row, self.now)
        seen = self.guard.verify_reading(self.now)
        self.assertEqual(seen['runtimeStrikes'], 2)
        self.assertEqual(seen['since'], first)
        self.assertIsNone(self.guard.verify_reading(self.now + g.STATS_FRESH + 1))  # stale
        self.guard.on_network('stats', stats(), self.now)
        seen = self.guard.verify_reading(self.now)
        self.assertEqual((seen['runtimeStrikes'], seen['since']), (0, None))
        self.assertEqual(seen['pendingStrikes'], 0)  # hardware trust: never pending
        pending = stats()
        mine = pending['providers'][1]
        mine.update(trust_level='self_signed', verification={'app_attest': {'state': 'pending'}})
        for _ in range(2):
            self.guard.on_network('stats', pending, self.now)
        seen = self.guard.verify_reading(self.now)
        self.assertEqual((seen['pendingStrikes'], seen['runtimeStrikes']), (2, 0))
        self.assertEqual(seen['appAttest'], 'pending')
        mine['verification'] = {'app_attest': {'state': 'verified'}}
        self.guard.on_network('stats', pending, self.now)
        self.assertEqual(self.guard.verify_reading(self.now)['pendingStrikes'], 0)

    def test_autopilot_is_read_from_daemon_state_or_g1(self):
        for raw, on in (
            ({'autopilot': {'enabled': True}}, True),
            ({'autopilot': {'enabled': False}, 'autopilot_phase': 'active'}, False),
            ({'autopilot': True}, True),
            ({'autopilot_phase': 'active'}, True),
            ({'autopilot_phase': 'off'}, False),
            ({}, False),
            (None, False),
        ):
            self.assertIs(g.autopilot_on(raw), on, raw)
            saved = list(g.MODES)
            g.MODES[:] = [None]  # a build without G1: the same lenient read
            try:
                self.assertIs(g.autopilot_on(raw), on, raw)
            finally:
                g.MODES[:] = saved
        self.assertTrue(g.autopilot_on({}, 'autopilot'))  # G1's scope
        self.assertFalse(g.autopilot_on({}, 'manual'))


class PlainWordsTests(Harness):
    """Review W2-C S6 and T2: nothing this module shows or sends has a backtick, a snake_case
    word or an internal term: every link failure (all links, both kinds, a shared account, with
    and without Darkbloom Autopilot), every warning (version floor, FileVault, App Attest, the
    CLI), every summary and every alert body (a check that failed, also after an outage and
    under Autopilot; the version floor; FileVault)."""

    def assertPlain(self, texts):
        texts = [t for t in texts if t]
        self.assertTrue(texts)
        for text in texts:
            found = JARGON.search(text)
            self.assertIsNone(found, '%r in: %s' % (found and found.group(0), text))

    def warning_texts(self, warnings):
        return [w[k] for w in warnings for k in ('title', 'text', 'fix')]  # not Darkbloom's quote

    def test_every_link_failure_is_plain(self):
        failed_start = [{'kind': 'failed-start', 'detail': {'attempt': 2, 'limit': 3}}]
        states = [
            daemon_state(),
            daemon_state(status='offline'),
            daemon_state(level=None),
            daemon_state(level='self_signed', path='none'),
            daemon_state(level='self_signed', path='none', availability='is_supported_false'),
            daemon_state(level='self_signed', path='app_attest', availability='not_app_bundle'),
            daemon_state(level='hardware', path='none'),
            daemon_state(level='none', path='legacy', availability=None),
        ]
        # Darkbloom's long App Attest fixes may need "Open BloomGauge for the fix." instead.
        attest = {
            g.attest_fix(reason, pilot)
            for reason in ('is_supported_false', 'not_app_bundle')
            for pilot in (False, True)
        }
        texts, autopilot = [], []
        for kind in g.CHANGE_KINDS:
            # The longest name and date an alert names (send_alerts), with the whole fix.
            name = 'macOS 26.7.1 (a)' if kind == 'macos' else 'Darkbloom 0.9.12-rc1'
            prefix = '%s (installed Sep 27 22:56): ' % name
            for shared in (False, True):
                change = {'kind': kind, 'detail': {'accountShared': shared}}
                for link in g.LINKS:
                    for raw in states:
                        for events in ([], failed_start):
                            for now, pilot in ((T0, False), (None, False), (T0, True)):
                                text, fix = g.problem_for(
                                    link, raw, change, events, MODEL, now, autopilot=pilot
                                )
                                texts += [text, fix, g.alert_body(prefix + text, fix)]
                                if pilot:
                                    autopilot += [text, fix]
                                if fix not in attest:
                                    self.assertLessEqual(
                                        len('%s%s %s' % (prefix, text, fix)), g.ALERT_LENGTH, fix
                                    )
        self.assertPlain(texts)
        self.assertPlain(g.LINK_WORDS.values())
        # Under Autopilot nothing goes through Model controls (Review W2-C S3).
        self.assertEqual([t for t in autopilot if 'Model controls' in t], [])

    def test_every_warning_is_plain(self):
        notice = g.parse_cli('0.9.11', CLI_STDERR)['notices'][0]
        warnings = [
            g.attest_readiness(daemon_state(), '26.6', notice, 'macOS 27.0.1', True),
            g.attest_readiness(
                daemon_state(level='self_signed', path='none'), None, None, None, False
            ),
            g.attest_readiness(daemon_state(availability='is_supported_false'), '27.0.1'),
            g.attest_readiness(
                daemon_state(availability='is_supported_false', level='self_signed', path='none'),
                '27.0.1',
            ),
            g.attest_readiness(daemon_state(availability='not_app_bundle', path='none'), '27.0.1'),
            g.attest_readiness(
                daemon_state(availability=None, level='self_signed', path='app_attest', ready=True),
                '27.0.1',
            ),
            g.attest_readiness(daemon_state(availability=None), '27.0.1'),
            g.restart_heads_up(g.pending_macos(UPDATE_PREFS, 26), True),
        ]
        piloted = [
            g.attest_readiness(
                daemon_state(availability=reason, path=path), '27.0.1', autopilot=True
            )
            for reason in ('is_supported_false', 'not_app_bundle')
            for path in ('legacy', 'none')
        ]
        warnings += piloted
        self.assertEqual(sum(1 for w in warnings if w), len(warnings))
        self.assertPlain(self.warning_texts(warnings))
        self.assertFalse(any('Model controls' in w['fix'] for w in piloted))
        # The standing warnings of a Mac below the version floor with its updates off, runtime
        # unverified, an update waiting for its restart, a CLI warning and FileVault.
        config = self.home / 'provider.toml'
        config.write_text('[provider]\nauto_update = false\n')
        self.raw = {**daemon_state('0.9.4'), 'config_path': str(config)}
        self.runner.version = '0.9.12'
        self.runner.stderr = CLI_STDERR + 'Warning: something new happened.\n'
        self.ctx['power'] = SimpleNamespace(
            filevault=True, prefs={'update': 'macOS Tahoe 26.7.1', 'autoInstall': True}
        )
        for _ in range(17):
            self.tick(60)
            self.guard.on_network('stats', stats(runtime=False), self.now)
        shown = self.guard.view(self.now)['warnings']
        self.assertEqual(
            {w['id'] for w in shown},
            {
                'below-minimum',
                'runtime-unverified',
                'cli-warning',
                'restart-pending',
                'mdm-phase-out',
                'macos-restart-filevault',
                'auto-update-off',
            },
        )
        self.assertPlain(self.warning_texts(shown))

    def test_every_alert_and_summary_is_plain(self):
        texts, bodies = [], set()

        def collect():
            view = self.guard.view(self.now)
            texts.extend(c['summary'] for c in view['changes'])
            texts.append(view['latest'])
            texts.extend(u.get('afterRestart') for u in view['darkbloomUpdates'])
            texts.extend(t for row in self.notifications() for t in row[1:])
            bodies.update(body for _, _, body in self.notifications())

        # A Darkbloom update that fails after a Darkbloom-wide problem, then recovers, then
        # one replaced before its check finished, with Darkbloom's own update history.
        (self.home / '.darkbloom' / 'watchdog.log').write_text(WATCHDOG_LOG)
        self.tick()
        self.update_to('0.9.12', path='none')
        self.ctx['outage'] = {'since': at(3, 12), 'scope': 'network'}
        self.run_for(5)
        self.assertIn('waiting out a Darkbloom-wide problem', self.changes()[0]['summary'])
        collect()
        del self.ctx['outage']
        self.run_for(31)
        collect()
        self.raw = daemon_state('0.9.12', started=at(3, 10))
        self.tick()
        self.assertEqual(self.changes()[0]['status'], 'recovered')
        collect()
        self.update_to('0.9.13', started=self.now + 60)
        self.update_to('0.9.14', started=self.now + 60)
        self.assertEqual(self.changes()[1]['status'], 'superseded')
        collect()
        # A self-update seen only after it happened (Sep 30), and a headline naming the running
        # version when an older promotion is all there is.
        self.setUp()
        (self.home / '.darkbloom' / 'watchdog.log').write_text(WATCHDOG_LOG)
        self.raw = daemon_state('0.9.12', started=at(0, 2))
        self.now = at(10, 23)
        self.guard = self.make_guard()
        self.guard.tick(self.now)
        self.assertEqual(self.changes()[0]['status'], 'recorded')
        collect()
        self.setUp()
        (self.home / '.darkbloom' / 'watchdog.log').write_text(WATCHDOG_LOG)
        self.raw = daemon_state('0.9.12')
        self.tick()
        self.assertIn('is running', self.guard.view(self.now)['latest'])
        collect()
        # Each link failing, in turn, on its own Mac.
        for state, link in (
            ({'level': None}, 'connected'),
            ({'status': 'offline'}, 'connected'),
            ({'level': 'self_signed', 'path': 'none'}, 'authorized'),
            ({'level': 'none', 'path': 'self_route'}, 'authorized'),
            ({'warm': False}, 'model'),
        ):
            self.setUp()
            self.tick()
            self.update_to('0.9.12', **state)
            self.run_for(31)
            self.assertEqual(self.changes()[0]['problem']['link'], link)
            collect()
        # Darkbloom down after the update; its software not counted as verified; no paid work
        # while the model has demand.
        self.setUp()
        self.tick()
        self.update_to('0.9.12')
        self.running = False
        self.run_for(31)
        self.assertEqual(self.changes()[0]['problem']['link'], 'running')
        collect()
        self.setUp()
        self.tick()
        self.update_to('0.9.12')
        for _ in range(62):
            self.tick()
            self.guard.on_network('stats', stats(runtime=False), self.now)
        self.assertEqual(self.changes()[0]['problem']['link'], 'runtime')
        collect()
        self.setUp()
        self.tick()
        self.update_to('0.9.12')
        with self.h.lock:
            self.h.db.executemany(
                'INSERT INTO opt_network VALUES(?,?,?,?,?,?)',
                [(int(at(3, 30) + 60 * i), MODEL, 3.0, 1.0, 20.0, 20.0) for i in range(12)],
            )
            self.h.db.commit()
        self.run_for(31)
        self.assertEqual(self.changes()[0]['problem']['link'], 'paid')
        collect()
        # Under Darkbloom Autopilot: not cleared to serve, and no model loaded.
        for state, link in (({'path': 'none'}, 'authorized'), ({'warm': False}, 'model')):
            self.setUp()
            self.tick()
            self.update_to('0.9.12', pilot=True, **state)
            self.run_for(31)
            self.assertEqual(self.changes()[0]['problem']['link'], link)
            collect()
            [(_, _, body)] = self.notifications()
            self.assertNotIn('Model controls', body)
        # No base reward where it is known; the same on a shared account (its own readiness).
        for shared in (False, True):
            self.setUp()
            self.ctx['baseReward'] = True
            if shared:
                self.guard.shared = lambda account, device, now: True
            self.tick()
            self.update_to('0.9.12')
            self.run_for(31)
            self.assertEqual(self.changes()[0]['problem']['link'], 'base')
            collect()
        # A macOS update that waited at the login window and then isn't verified in time; a
        # Mac without Darkbloom; the version floor; the FileVault heads-up.
        self.setUp()
        self.tick()
        self.now = at(7, 45)
        self.os = g.system_version('26.7.1', '25G241')
        self.raw = daemon_state('0.9.11', started=at(7, 45), level='self_signed', path='none')
        self.guard = self.make_guard()
        self.guard.tick(self.now)
        self.run_for(62)
        collect()
        self.setUp()
        self.raw = daemon_state('0.9.4')
        self.ctx['power'] = SimpleNamespace(
            filevault=True, prefs={'update': 'macOS Tahoe 26.7.1', 'autoInstall': True}
        )
        self.run_for(2)
        collect()
        self.assertEqual(
            {title for _, title, _ in self.notifications()},
            {
                'BloomGauge · Darkbloom is out of date',
                'BloomGauge · a macOS update will restart this Mac',
            },
        )
        self.assertPlain(texts)
        # Every alert above (the two 'connected' failures read alike): 13 checks covering every
        # link, two of them under Autopilot, the version floor and FileVault.
        self.assertEqual(len(bodies), 15)


# --- wiring ------------------------------------------------------------------------------------


class WiringTests(unittest.TestCase):
    def test_collector_context_reads_defensively(self):
        class Broken:
            account = ACCOUNT

            def demand_identity(self):
                raise RuntimeError('not yet')

        self.assertEqual(g.collector_context(Broken(), T0), {'account': ACCOUNT})
        now = T0
        verdict = SimpleNamespace(result={'at': now - 30, 'verdict': {'code': 'paused', 'at': now - 30}})
        collector = SimpleNamespace(
            account=ACCOUNT,
            demand_identity=lambda: (ACCOUNT, 'device-1'),
            optimizer=SimpleNamespace(lock=threading.RLock(), state={'mode': 'demand'}),
            guardian_verdict=verdict,
            power=SimpleNamespace(filevault=True, prefs={'update': 'macOS 26.7.1', 'autoInstall': True}),
        )
        ctx = g.collector_context(collector, now)
        self.assertEqual((ctx['account'], ctx['device']), (ACCOUNT, 'device-1'))
        self.assertEqual(ctx['verdict']['code'], 'paused')
        self.assertNotIn('baseReward', ctx)  # no ledger: unknown
        # The verdict's ledger: whether Darkbloom pays this account base rewards (Review W2-B B1).
        verdict.result['ledger'] = {'baseReward': False, 'accountShared': False}
        self.assertIs(g.collector_context(collector, now)['baseReward'], False)
        verdict.result['ledger']['baseReward'] = True
        self.assertIs(g.collector_context(collector, now)['baseReward'], True)
        # G1 (guardian_modes) is in this build: its scope for these settings.
        import guardian_modes

        self.assertEqual(ctx['scope'], guardian_modes.scope({'mode': 'demand'})['scope'])
        saved = list(g.MODES)
        g.MODES[:] = [None]  # a build without G1
        try:
            self.assertIsNone(g.collector_context(collector, now)['scope'])
        finally:
            g.MODES[:] = saved
        self.assertEqual(
            g.power_now(ctx['power']),
            {'fileVault': True, 'update': 'macOS 26.7.1', 'autoInstall': True},
        )
        verdict.result['at'] = now - 3600  # stale: not used
        self.assertNotIn('verdict', g.collector_context(collector, now))
        self.assertNotIn('baseReward', g.collector_context(collector, now))
        self.assertIsNone(g.power_now(None))
        self.assertEqual(
            g.power_now(SimpleNamespace()), {'fileVault': None, 'update': None, 'autoInstall': None}
        )

    def test_attach_never_raises(self):
        self.assertIsNone(g.attach(SimpleNamespace()))


class CollectorRouteTests(test_remote.RemoteHTTPBase):
    def setUp(self):
        super().setUp()
        self.c = self.local.RequestHandlerClass.collector

    def tearDown(self):
        super().tearDown()
        self.c.close()
        self.c.history.close()

    def test_route_serves_the_updates_on_the_mac_and_the_phone(self):
        guard = self.c.guardian_release_guard
        self.assertIsNotNone(guard)
        self.assertIn(guard.on_network, self.c.network.listeners)
        with self.read(self.local, '/api/guardian/updates') as response:
            value = json.load(response)
        self.assertLessEqual({'status', 'darkbloom', 'macos', 'changes', 'warnings'}, set(value))
        with self.read(self.phone, '/api/guardian/updates', self.headers) as response:
            self.assertIn('changes', json.load(response))
        self.denied(self.phone, '/api/guardian/updates')

    def test_route_is_absent_without_the_module(self):
        self.c.guardian_release_guard = None
        with self.assertRaises(urllib.error.HTTPError) as failure:
            self.read(self.local, '/api/guardian/updates')
        self.assertEqual(failure.exception.code, 404)


class PublicBuildTests(unittest.TestCase):
    def test_the_public_build_imports_without_the_release_guard(self):
        native = pathlib.Path(__file__).resolve().parent
        script = (
            'import sys; sys.modules["guardian_release_guard"] = None; import collector; '
            'assert collector.guardian_release_guard is None; print("ok")'
        )
        result = subprocess.run(
            [sys.executable, '-c', script], cwd=native, capture_output=True, text=True, timeout=120
        )
        self.assertEqual(result.stdout.strip(), 'ok', result.stderr[-2000:])


if __name__ == '__main__':
    unittest.main()
