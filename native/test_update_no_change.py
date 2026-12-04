"""Existing users see no change (onboarding release, Oct 2026).

A Mac that finished setup on an earlier BloomGauge, with Darkbloom running and signed in,
updates to the build with the one-screen setup and in-app Darkbloom setup. The site promises
"updates never turn it on for you", so after the update:

- no setup screen (setup-v1 stays completed: FirstLaunch shows only while it isn't);
- no card on Overview: not the consent ("a Mac that skipped setup"), not the checklist, not
  Getting ready. The card shows only while darkbloom-card-v1 has no servedAt, and this Mac
  counts as served from the build's first run; the consent also needs a setup phase only a
  consent can start (lib/getting-ready.ts cardFor, tested in getting-ready.test.mjs);
- Manager on/off, Keep my model loaded and Open at Login stay as they were: no Darkbloom
  command but read-only ones, no Manager request, no Keep-loaded default, and Open at Login is
  only ever changed by the setup screen's own buttons (App.swift handleSetup).

The Mac is fake_darkbloom.SetupDarkbloom('running') (a temporary HOME with a signed fake
Darkbloom, its sign-in token, a model, the launch agent and a fresh, approved daemon state);
the history database is written the way the earlier release left it. The collector,
Optimizer, Guardian's KeepLoaded, setup, the checklist card and setup's Manager line are this
build's own. Nothing reaches the real ~/.darkbloom, launchd or the network.
"""

import copy
import json
import pathlib
import re
import subprocess
import time
import unittest
from unittest import mock

import darkbloom_setup as ds
import manager
from collector import Collector
from demand_optimizer import POLICY_REVISION
from demand_optimizer import policy as demand_policy
from fake_darkbloom import GEMMA, SETUP_CATALOG, FakeOpener, SetupDarkbloom, make_bundle
from history import History

GIB = 1024**3
ROOT = pathlib.Path(__file__).resolve().parent.parent
LONG_AGO = 1_758_000_000  # mid-September 2025: the earlier release's own timestamps
# The only Darkbloom commands reading this Mac may run (nothing that changes anything).
READ_ONLY = (
    ('/usr/bin/sw_vers',),
    ('/usr/bin/codesign', '--verify'),
    ('darkbloom', 'models', 'list', '--json'),
    ('darkbloom', 'idle', 'status', '--json'),
)
# How earlier releases left setup-v1 on a Mac that finished it.
SET_UP_BEFORE_SETUP_EXISTED = {'completed': True, 'existingInstall': True, 'completedAt': LONG_AGO}
SET_UP_ON_THE_OLD_SCREEN = {'completed': True, 'existingInstall': False, 'completedAt': LONG_AGO}
KEEP_LOADED_ON = {
    'enabled': True,
    'previous': {'minutes': 60, 'pinned': False},
    'changedAt': LONG_AGO,
    'appliedAt': LONG_AGO,
    'result': {'status': 'done', 'detail': 'On.', 'at': LONG_AGO},
}


def optimizer_settings(manager_on):
    rules = demand_policy()
    assert manager.enabled(rules)
    return {
        'mode': 'demand' if manager_on else 'observe',
        'models': [GEMMA],
        'blockHours': 2,
        'startedAt': LONG_AGO if manager_on else None,
        'endsAt': None,
        'lastSwitchAt': 0,
        'originalModel': GEMMA,
        'expectedModel': GEMMA,
        'demandPolicy': rules,
        'demandPolicyRevision': POLICY_REVISION,
        'account': 'acct',
        'device': 'device-1',
    }


class UpdatingMacTests(unittest.TestCase):
    def update(self, setup_record, manager_on, keep_loaded, darkbloom_running=True):
        """The earlier release's database on a Mac serving through Darkbloom, then this build's
        collector opening it (the first launch after the update)."""
        mac = SetupDarkbloom('running')
        self.addCleanup(mac.close)
        mac.idle = (
            {'idleTimeoutMins': 0, 'pinned': True}
            if keep_loaded
            else {'idleTimeoutMins': 60, 'pinned': False}
        )
        if not darkbloom_running:  # stopped for a moment (a model switch) at the update
            (mac.dark / 'daemon-state.json').unlink()
        data = mac.home.parent / 'Bloom Dashboard' / 'history.sqlite3'
        data.parent.mkdir()
        old = History(data)
        old.cache('account', 'acct')
        old.cache('setup-v1', dict(setup_record))
        old.cache('optimizer-settings', optimizer_settings(manager_on))
        if keep_loaded:
            old.cache('guardian-keep-loaded', copy.deepcopy(KEEP_LOADED_ON))
        with old.lock:
            old.db.execute(
                'INSERT INTO samples(at,tokens,cpu,gpu,memory,cpu_temp,gpu_temp) VALUES (?,?,?,?,?,?,?)',
                (LONG_AGO, 1200.0, 20.0, 90.0, 60.0, 55.0, 60.0),
            )
            old.db.commit()
        old.close()
        self.before = {
            'tree': mac.tree(),
            'plist': mac.plist.read_bytes(),
            'idle': dict(mac.idle),
        }

        real_run, real_popen = subprocess.run, subprocess.Popen
        darkbloom_calls = []

        def darkbloom_argv(argv):
            text = ' '.join(str(a) for a in argv) if isinstance(argv, (list, tuple)) else str(argv)
            return str(mac.home) in text or 'darkbloom' in text or 'launchctl' in text

        def run(argv, *args, **kwargs):
            if darkbloom_argv(argv):
                darkbloom_calls.append([str(a) for a in argv])
                return mac.run(argv, **kwargs)
            return real_run(argv, *args, **kwargs)

        def popen(argv, *args, **kwargs):
            if darkbloom_argv(argv):
                darkbloom_calls.append([str(a) for a in argv])
                return mac.popen(argv, **kwargs)
            return real_popen(argv, *args, **kwargs)

        # This build opens the database. Every Darkbloom command it could run goes to the fake.
        with mock.patch('subprocess.run', run), mock.patch('subprocess.Popen', popen):
            c = Collector(home=mac.home, data_path=data)
        self.addCleanup(self.close, c)
        self.assertEqual(darkbloom_calls, [], 'nothing runs while BloomGauge opens')
        self.assertFalse(c.history.fresh)
        # In-app setup as the collector attaches it, with the fake's commands and catalog.
        data_bundle, release = make_bundle(mac.home.parent / 'src')
        c.optimizer.runner = mac.run
        setup = ds.DarkbloomSetup(
            c.history,
            mac.home,
            optimizer=c.optimizer,
            runner=mac.run,
            popen=mac.popen,
            opener=FakeOpener(release, data_bundle),
            catalog=lambda: copy.deepcopy(SETUP_CATALOG),
            hardware=lambda: {'chip': 'Apple M5 Pro'},
            manager_owner=c.setup_manager,
            stop=c.stop,
            real_home=mac.home,
            poll_seconds=0.02,
            handoff_poll=0.02,
        )
        setup.facts = {
            'arch': 'arm64',
            'memoryBytes': 48 * GIB,
            'macOS': '27.0',
            'freeDiskBytes': None,
        }
        self.addCleanup(setup.close)
        if c.darkbloom_setup is not None:
            c.darkbloom_setup.close()
        c.darkbloom_setup = setup
        setup.start()  # at launch: staging cleanup, and a resume only after a consent
        self.mac, self.c, self.setup, self.data = mac, c, setup, data
        return c

    @staticmethod
    def close(c):
        if getattr(c, 'closed_by_test', False):
            return
        c.closed_by_test = True
        c.close()
        c.history.close()

    def settle(self):
        for _ in range(300):
            self.setup.state()
            threads = [self.setup.refresher, self.setup.fetcher]
            if (
                all(t is None or not t.is_alive() for t in threads)
                and self.setup.installed() != 'checking'
            ):
                return self.setup.state()
            time.sleep(0.01)
        self.fail('the setup state never settled')

    def first_minutes(self, running=True):
        """What the app does in its first minutes after the update: the Overview's reads,
        the setup Manager loop, the checklist card's snapshot and Keep-loaded's loop tick."""
        c, mac = self.c, self.mac
        now = time.time()
        setup_view = c.setup.status(c)
        state = self.settle()
        raw = json.loads((mac.dark / 'daemon-state.json').read_text()) if running else {}
        rows = [{'id': GEMMA, 'size_bytes': 15 * GIB}]
        card = c.darkbloom_card.observe(raw, running, rows, now)
        with mock.patch.object(c.optimizer.automatic_control, 'action') as manager_request:
            manager_status = c.setup_manager.tick(now, True, True)  # as if due: it must not act
        keep = c.optimizer.keep_loaded
        if keep is not None:
            keep.tick(copy.deepcopy(c.optimizer.state), {}, raw, now)
            if keep.applier is not None:
                keep.applier.join(5)
        return setup_view, state, card, manager_status, manager_request

    def assert_no_change(self, setup_record, manager_on, keep_loaded, running=True):
        c, mac = self.c, self.mac
        setup_view, state, card, manager_status, manager_request = self.first_minutes(running)

        # No setup screen: FirstLaunch shows only while setup-v1 isn't completed.
        self.assertIs(setup_view['completed'], True)
        self.assertEqual(c.history.cache('setup-v1'), setup_record)

        # No card on Overview: the checklist card counts this Mac as served from the first run.
        self.assertTrue(c.darkbloom_card.served())
        self.assertIs(card['show'], False)
        self.assertIsNotNone(c.history.cache('darkbloom-card-v1')['servedAt'])
        # ...and the setup state has no consent and no phase that shows a card by itself
        # (cardFor: working, failed, paused and removing come only after a consent or Remove).
        self.assertIsNone(state['consent'])
        self.assertNotIn(state['phase'], ('working', 'failed', 'paused', 'removing'))
        self.assertEqual(state['mode'], 'keep-earning' if running else 'continue')
        self.assertIsNone((c.history.cache(ds.CACHE_KEY) or {}).get('consent'))

        # Manager on/off as it was: no setup choice, no Manager request.
        self.assertIsNone(manager_status)
        self.assertIsNone(c.setup_manager.status())
        self.assertIsNone(c.history.cache('setup-manager-v1'))
        manager_request.assert_not_called()
        self.assertEqual(c.optimizer.state['mode'], 'demand' if manager_on else 'observe')
        self.assertEqual(manager.active(c.optimizer.state), manager_on)
        self.assertEqual(
            c.history.cache('optimizer-settings')['mode'], 'demand' if manager_on else 'observe'
        )

        # Keep my model loaded as it was: no new-install default, nothing written.
        keep = c.optimizer.keep_loaded
        if keep is not None:
            self.assertIs(keep.memory['enabled'], keep_loaded)
            self.assertIs(keep.memory['byDefault'], False)
            saved = c.history.cache('guardian-keep-loaded')
            self.assertEqual(bool(saved and saved.get('enabled')), keep_loaded)
            self.assertFalse(saved and saved.get('byDefault'))
        self.assertEqual(mac.idle, self.before['idle'])

        # No anonymous setup counts (setup_counts.py): an updated Mac never counts or sends
        # anything, and never sees the setup line or the switch in More → Help.
        self.assertEqual(c.history.cache('setup-counts-v1'), {'schema': 1, 'eligible': False})
        self.assertEqual(c.setup_counts.view(), {'available': False, 'on': False})
        self.assertFalse(c.setup_counts.record('app_first_launch'))
        self.assertIsNone(c.setup_counts.tick())

        # Darkbloom untouched: read-only commands only, nothing spawned, no file changed.
        for argv in mac.commands:
            shown = tuple(['darkbloom'] + argv[1:] if argv[0] == str(mac.bin) else argv)
            self.assertTrue(
                any(shown[: len(prefix)] == prefix for prefix in READ_ONLY),
                'not read-only: %s' % ' '.join(shown),
            )
        self.assertEqual(mac.spawned, [])
        self.assertEqual(mac.unexpected, [])
        self.assertEqual(mac.plist.read_bytes(), self.before['plist'])
        self.assertEqual(mac.tree(), self.before['tree'])

    def test_updating_macs_see_no_change(self):
        for setup_record in (SET_UP_BEFORE_SETUP_EXISTED, SET_UP_ON_THE_OLD_SCREEN):
            for manager_on in (False, True):
                for keep_loaded in (False, True):
                    with self.subTest(setup=setup_record, manager=manager_on, keep=keep_loaded):
                        self.update(setup_record, manager_on, keep_loaded)
                        self.assert_no_change(setup_record, manager_on, keep_loaded)

    def test_darkbloom_stopped_for_a_moment_at_the_update(self):
        # A model switch, or Darkbloom restarting itself: installed, signed in, launch agent
        # there, not running. Still no consent card ("a Mac that skipped setup" is only a Mac
        # that never served), and nothing starts.
        for setup_record in (SET_UP_BEFORE_SETUP_EXISTED, SET_UP_ON_THE_OLD_SCREEN):
            with self.subTest(setup=setup_record):
                self.update(
                    setup_record, manager_on=True, keep_loaded=False, darkbloom_running=False
                )
                self.assert_no_change(setup_record, True, False, running=False)

    def test_a_later_launch_still_changes_nothing(self):
        self.update(SET_UP_ON_THE_OLD_SCREEN, manager_on=False, keep_loaded=False)
        self.assert_no_change(SET_UP_ON_THE_OLD_SCREEN, False, False)
        self.setup.close()
        self.close(self.c)  # BloomGauge quits
        again = Collector(home=self.mac.home, data_path=self.data)
        try:
            self.assertTrue(again.darkbloom_card.served())
            self.assertIs(again.setup.status(again)['completed'], True)
            self.assertIsNone(again.setup_manager.status())
            if again.optimizer.keep_loaded is not None:
                self.assertIs(again.optimizer.keep_loaded.memory['enabled'], False)
            self.assertEqual(again.optimizer.state['mode'], 'observe')
            self.assertIs(again.setup_counts.available(), False)
        finally:
            again.close()
            again.history.close()


class OpenAtLoginTests(unittest.TestCase):
    """Open at Login changes only from the setup screen's own buttons, which an updated Mac
    never sees (setup completed, no checklist card)."""

    def test_only_setup_commands_turn_open_at_login_on(self):
        swift = (ROOT / 'native/App.swift').read_text()
        body = swift.split('func handleSetup(', 1)[1].split('\n    }\n', 1)[0]
        calls = len(re.findall(r'\benableOpenAtLogin\(\)', swift))
        definition = len(re.findall(r'func enableOpenAtLogin\(\)', swift))
        in_setup = len(re.findall(r'\benableOpenAtLogin\(\)', body))
        self.assertEqual(calls - definition, in_setup)
        self.assertGreater(in_setup, 0)
        self.assertEqual(
            swift.count('handleSetup('), 2
        )  # its definition and the bloomSetup message

    @unittest.skipUnless(
        (ROOT / 'components/dashboard/first-launch.tsx').exists(), 'web sources are not in this copy'
    )
    def test_the_web_sends_them_only_from_the_setup_screen_and_its_update_button(self):
        senders = {}
        for folder in ('app', 'components', 'lib'):
            for path in (ROOT / folder).rglob('*.ts*'):
                if '.test.' in path.name:
                    continue
                for action in re.findall(r"sendSetup\(\s*'([a-z-]+)'", path.read_text()):
                    senders.setdefault(action, set()).add(path.name)
        self.assertEqual(senders.get('finish'), {'first-launch.tsx'})
        self.assertEqual(senders.get('software-update'), {'software-update.tsx'})
        users = {
            path.name
            for folder in ('app', 'components')
            for path in (ROOT / folder).rglob('*.tsx')
            if re.search(r'<SoftwareUpdate\b', path.read_text())
        }
        # The setup screen, the checklist card (hidden once this Mac has served), and the
        # macOS 27 base-reward card (macos27.tsx, behind BASE_REWARD_NOTICE_27; Darkbloom 0.9.18):
        # Open at Login goes on there too, so BloomGauge reopens after the update's restart.
        self.assertEqual(users, {'first-launch.tsx', 'darkbloom-setup.tsx', 'macos27.tsx'})


if __name__ == '__main__':
    unittest.main()
