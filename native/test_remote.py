import email.message
import json
import pathlib
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import Mock, patch

from cache_permission import cache_permission
from collector import Collector, Handler, ThreadingHTTPServer
from remote import (
    PORT_CHOICE,
    REFUSED_SECONDS,
    Remote,
    allowed_port,
    consent_url,
    identity,
    known_logins,
    serve_slot,
)

HOST = 'bloom.example.ts.net'
OWNER = 'owner@example.com'
TARGET = 'http://127.0.0.1:8766'
STATUS = {
    'BackendState': 'Running',
    'Self': {'DNSName': HOST + '.', 'UserID': 42},
    'User': {'42': {'LoginName': OWNER}},
}


def serve_for(target):
    return {
        'TCP': {'8443': {'HTTPS': True}},
        'Web': {HOST + ':8443': {'Handlers': {'/': {'Proxy': target}}}},
    }


# Phone access as set up before the secret prefix (1.36.53 and earlier).
SERVE = serve_for(TARGET)


class RemoteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = pathlib.Path(self.tmp.name) / 'remote-access.json'
        self.calls, self.serve = [], {}
        self.status = STATUS
        self.failure = False

        def runner(args):
            self.calls.append(args)
            if self.failure:
                return 1, '', 'disconnected'
            if args == ['status', '--json']:
                return 0, json.dumps(self.status), ''
            if args == ['serve', 'status', '--json']:
                return 0, json.dumps(self.serve), ''
            if args[-1] == 'off':
                self.serve = {}
                return 0, '', ''
            if args[-1].startswith(TARGET + '/'):
                self.serve = serve_for(args[-1])
                return 0, '', ''
            raise AssertionError(args)

        self.remote = Remote(self.path, runner=runner, binary=lambda: '/fake/tailscale')

    def tearDown(self):
        self.tmp.cleanup()

    def headers(self, owner=OWNER):
        h = email.message.Message()
        h['Host'] = HOST + ':8443'
        h['X-Forwarded-Proto'] = 'https'
        if owner:
            h['Tailscale-User-Login'] = owner
        return h

    def test_explicit_enable_persists_and_only_owner_can_read(self):
        self.assertFalse(self.remote.authorize(self.headers()))
        state = self.remote.action('enable')
        self.assertEqual(state['url'], 'https://' + HOST + ':8443')
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.remote.authorize(self.headers()))
        self.assertFalse(self.remote.authorize(self.headers('friend@example.com')))
        self.assertFalse(
            self.remote.authorize(self.headers(None))
        )  # Funnel and tagged nodes lack identity.
        h = self.headers()
        h['Tailscale-User-Login'] = OWNER
        self.assertFalse(self.remote.authorize(h))
        self.assertFalse(any('funnel' in call for call in self.calls))

    def test_serve_target_carries_a_private_secret(self):
        self.remote.action('enable')
        target = self.serve['Web'][HOST + ':8443']['Handlers']['/']['Proxy']
        secret = target.removeprefix(TARGET + '/')
        self.assertRegex(secret, r'^[A-Za-z0-9_-]{32}$')
        self.assertEqual(json.loads(self.path.read_text())['secret'], secret)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(secret, json.dumps(self.remote.snapshot()))
        self.assertNotIn(secret, json.dumps(self.remote.snapshot(remote=True)))
        self.assertEqual(self.remote.phone_path(f'/{secret}/api/snapshot?x=1'), '/api/snapshot?x=1')
        self.assertEqual(self.remote.phone_path(f'/{secret}/'), '/')
        for path in ('/', '/api/snapshot', f'/{secret}', f'/{secret}x/', f'/x{secret}/', '', None):
            self.assertIsNone(self.remote.phone_path(path))
        # A restart keeps the secret, so Serve stays pointed at the listener.
        restarted = Remote(self.path, runner=self.remote.runner, binary=self.remote.binary)
        self.assertEqual(restarted.target, target)
        self.assertEqual(restarted.refresh()['status'], 'enabled')

    def test_disable_and_enable_again_uses_a_new_secret(self):
        self.remote.action('enable')
        first = self.remote.target
        self.remote.action('disable')
        self.assertEqual(self.serve, {})
        self.assertNotIn('secret', json.loads(self.path.read_text()))
        self.remote.action('enable')
        self.assertNotEqual(self.remote.target, first)
        self.assertEqual(self.remote.refresh()['status'], 'enabled')

    def test_phone_access_from_before_the_secret_moves_to_it(self):
        self.path.write_text(json.dumps({'host': HOST, 'owner': OWNER, 'enabled': True}))
        self.serve = SERVE
        remote = Remote(self.path, runner=self.remote.runner, binary=self.remote.binary)
        saved = json.loads(self.path.read_text())
        self.assertEqual(remote.target, TARGET + '/' + saved['secret'])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertFalse(remote.authorize(self.headers()))
        self.assertEqual(remote.refresh()['status'], 'enabled')
        self.assertEqual(self.serve, serve_for(remote.target))
        self.assertTrue(remote.authorize(self.headers()))
        self.assertIn(['serve', '--bg', '--https=8443', '--yes', remote.target], self.calls)

    def test_failed_move_is_retried_after_a_minute_not_every_scan(self):
        self.path.write_text(json.dumps({'host': HOST, 'owner': OWNER, 'enabled': True}))
        self.serve = SERVE
        runner = self.remote.runner

        def refusing(args):
            if '--bg' in args:
                self.calls.append(args)
                return 1, '', 'busy'
            return runner(args)

        remote = Remote(self.path, runner=refusing, binary=self.remote.binary)
        for _ in range(3):
            self.assertEqual(remote.refresh()['status'], 'off')
        self.assertFalse(remote.authorize(self.headers()))
        self.assertEqual(sum('--bg' in call for call in self.calls), 1)
        remote.repointed -= 61
        remote.runner = runner
        self.assertEqual(remote.refresh()['status'], 'enabled')

    def test_older_slots_move_only_for_the_same_account_and_listener(self):
        self.path.write_text(
            json.dumps({'host': HOST, 'owner': 'old@example.com', 'enabled': True})
        )
        self.serve = SERVE
        remote = Remote(self.path, runner=self.remote.runner, binary=self.remote.binary)
        self.assertEqual(remote.refresh()['status'], 'changed')
        self.assertEqual(self.serve, SERVE)
        self.assertFalse(any('--bg' in call for call in self.calls))
        old = TARGET + '/' + 'a' * 32
        self.assertEqual(serve_slot(serve_for(old), HOST, remote.target, TARGET), 'stale')
        self.assertEqual(serve_slot(serve_for(TARGET), HOST, remote.target, TARGET), 'stale')
        self.assertEqual(serve_slot(serve_for(old), HOST, remote.target), 'conflict')
        for other in (
            TARGET + '/other',
            TARGET + '/' + 'a' * 32 + '/x',
            'http://127.0.0.1:8767',
            'http://127.0.0.1:87660',
            'http://localhost:8766',
        ):
            self.assertEqual(serve_slot(serve_for(other), HOST, remote.target, TARGET), 'conflict')
        self.assertEqual(
            serve_slot(
                {**serve_for(TARGET), 'AllowFunnel': {HOST + ':8443': True}},
                HOST,
                remote.target,
                TARGET,
            ),
            'conflict',
        )
        two = serve_for(TARGET)
        two['Web'][HOST + ':8443']['Handlers']['/api'] = {'Proxy': 'http://127.0.0.1:3000'}
        self.assertEqual(serve_slot(two, HOST, remote.target, TARGET), 'conflict')

    def test_disable_also_removes_an_older_slot(self):
        self.path.write_text(json.dumps({'host': HOST, 'owner': OWNER, 'enabled': True}))
        self.serve = SERVE
        remote = Remote(self.path, runner=self.remote.runner, binary=self.remote.binary)
        remote.action('disable')
        self.assertEqual(self.serve, {})

    def test_other_services_and_public_funnel_are_never_overwritten(self):
        for config in [
            {**SERVE, 'AllowFunnel': {HOST + ':8443': True}},
            {'TCP': {'8443': {'TCPForward': 'localhost:8888'}}},
            {'Foreground': {'session': SERVE}},
            {'Web': {HOST + ':8443': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:3000'}}}}},
        ]:
            self.serve = config
            with self.assertRaises(ValueError):
                self.remote.action('enable')
            self.assertFalse(any('--bg' in call for call in self.calls))

    def test_different_port_configuration_is_preserved(self):
        self.assertEqual(serve_slot({'TCP': {'443': {'HTTPS': True}}}, HOST, TARGET), 'empty')

    def test_account_change_and_stale_identity_revoke_access(self):
        self.remote.action('enable')
        self.remote.checked = time.monotonic() - 60
        self.assertFalse(self.remote.authorize(self.headers()))
        self.remote.refresh()
        self.status = {**STATUS, 'User': {'42': {'LoginName': 'new@example.com'}}}
        self.assertEqual(self.remote.refresh()['status'], 'changed')
        self.assertFalse(self.remote.authorize(self.headers('new@example.com')))
        self.assertFalse(self.remote.authorize(self.headers()))

    def test_disable_revokes_even_when_tailscale_is_unreachable(self):
        self.remote.action('enable')
        self.failure = True
        self.remote.action('disable')
        self.assertFalse(self.remote.authorize(self.headers()))
        self.assertEqual(json.loads(self.path.read_text()), {'enabled': False})

    def test_restart_revalidates_saved_settings_before_trusting(self):
        self.remote.action('enable')
        restarted = Remote(self.path, runner=self.remote.runner, binary=self.remote.binary)
        self.assertNotEqual(
            restarted.snapshot()['statusInstance'], self.remote.snapshot()['statusInstance']
        )
        self.assertEqual(restarted.snapshot()['statusRevision'], 0)
        self.assertFalse(restarted.authorize(self.headers()))
        restarted.refresh()
        self.assertGreater(restarted.snapshot()['statusRevision'], 0)
        self.assertTrue(restarted.authorize(self.headers()))
        self.serve = {**SERVE, 'AllowFunnel': {HOST + ':8443': True}}
        restarted.refresh()
        self.assertFalse(restarted.authorize(self.headers()))

    def test_https_onboarding_timeout_has_actionable_verified_link(self):
        base_runner = self.remote.runner

        def runner(args):
            if '--bg' in args:
                return 124, 'Enable here: https://login.tailscale.com/f/serve?node=123\n', ''
            return base_runner(args)

        self.remote.runner = runner
        state = self.remote.action('enable')
        self.assertEqual(state['status'], 'needs_https')
        self.assertEqual(state['authURL'], 'https://login.tailscale.com/f/serve?node=123')
        self.assertFalse(self.remote.authorize(self.headers()))
        self.assertIsNone(consent_url('https://login.tailscale.com.evil.example/foo'))
        self.assertIsNone(
            identity({**STATUS, 'Self': {'DNSName': 'foreign.example', 'UserID': 42}})
        )

    def test_pending_action_is_visible_without_reporting_cached_state_as_completed(self):
        baseline = self.remote.refresh()
        entered, release = threading.Event(), threading.Event()
        original = self.remote.runner
        result, failures = [], []

        def runner(args):
            if '--bg' in args:
                entered.set()
                if not release.wait(3):
                    raise AssertionError('test did not release synthetic operation')
            return original(args)

        self.remote.runner = runner

        def change():
            try:
                result.append(self.remote.action('enable'))
            except Exception as error:
                failures.append(error)

        thread = threading.Thread(target=change)
        thread.start()
        try:
            self.assertTrue(entered.wait(2))
            pending = self.remote.snapshot()
            self.assertTrue(pending['operationPending'])
            self.assertEqual(pending['operationRevision'], baseline['operationRevision'])
            self.assertEqual(pending['status'], 'off')
        finally:
            release.set()
            thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(failures, [])
        finished = result[0]
        self.assertFalse(finished['operationPending'])
        self.assertEqual(finished['operationRevision'], baseline['operationRevision'] + 1)
        self.assertGreater(finished['statusRevision'], baseline['statusRevision'])
        self.assertEqual(finished['status'], 'enabled')

    def test_queued_actions_and_failures_clear_pending_and_advance_revision(self):
        failures = []

        def invalid_action():
            try:
                self.remote.action('invalid')
            except ValueError:
                failures.append('expected')

        with self.remote.operations:
            threads = [threading.Thread(target=invalid_action) for _ in range(2)]
            for thread in threads:
                thread.start()
            deadline = time.monotonic() + 2
            while self.remote.pending_operations < 2 and time.monotonic() < deadline:
                time.sleep(0.001)
            self.assertEqual(self.remote.pending_operations, 2)
            self.assertTrue(self.remote.snapshot()['operationPending'])
            self.assertEqual(self.remote.snapshot()['operationRevision'], 0)
        for thread in threads:
            thread.join(2)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(failures, ['expected', 'expected'])
        self.assertFalse(self.remote.snapshot()['operationPending'])
        self.assertEqual(self.remote.snapshot()['operationRevision'], 2)

    def test_status_scans_advance_status_revision_without_counting_as_actions(self):
        initial = self.remote.snapshot()
        first = self.remote.refresh()
        self.failure = True
        second = self.remote.refresh()
        self.assertGreater(first['statusRevision'], initial['statusRevision'])
        self.assertGreater(second['statusRevision'], first['statusRevision'])
        self.assertEqual(second['operationRevision'], 0)
        self.assertFalse(second['operationPending'])

    def test_a_blocked_phone_port_keeps_access_off_and_turn_off_still_works(self):
        """Another app holds the phone listener's port: no trust, no Serve change, and Enable
        says why."""
        self.remote.action('enable')
        restarted = Remote(self.path, runner=self.remote.runner, binary=self.remote.binary)
        notice = 'Phone access is off: port 8766 is used by another app on this Mac.'
        self.calls.clear()
        state = restarted.block(notice)
        self.assertEqual(
            (state['status'], state['detail'], state['canEnable'], state['url'], state['enabled']),
            ('blocked', notice, False, None, True),
        )
        self.assertEqual(restarted.refresh()['status'], 'blocked')
        self.assertFalse(restarted.authorize(self.headers()))
        self.assertEqual(self.calls, [])  # Tailscale is never asked while blocked
        with self.assertRaises(ValueError) as raised:
            restarted.action('enable')
        self.assertEqual(str(raised.exception), notice)
        self.assertFalse(any('--bg' in call for call in self.calls))
        # Turning it off still removes BloomGauge's own Serve slot.
        self.assertEqual(restarted.action('disable')['status'], 'blocked')
        self.assertEqual(self.serve, {})
        self.assertEqual(json.loads(self.path.read_text()), {'enabled': False})


# A Mac tagged tag:homelab (1.36.73 report): Self.UserID is Tailscale's tagged-devices placeholder,
# whose LoginName is no person's (the report saw the node's own name). OWNER's phone and FRIEND's
# laptop are untagged peers; CREATOR only appears through a tagged server.
PLACEHOLDER = 2147455555
FRIEND = 'friend@example.com'
TAGGED = {
    'BackendState': 'Running',
    'Self': {'DNSName': HOST + '.', 'UserID': PLACEHOLDER, 'Tags': ['tag:homelab']},
    'Peer': {
        'phone': {'DNSName': 'phone.example.ts.net.', 'UserID': 42},
        'laptop': {'DNSName': 'laptop.example.ts.net.', 'UserID': 7},
        'server': {'DNSName': 'server.example.ts.net.', 'UserID': 99, 'Tags': ['tag:server']},
        'nas': {'DNSName': 'nas.example.ts.net.', 'UserID': PLACEHOLDER, 'Tags': ['tag:nas']},
    },
    'User': {
        str(PLACEHOLDER): {'ID': PLACEHOLDER, 'LoginName': HOST},
        '42': {'ID': 42, 'LoginName': OWNER},
        '7': {'ID': 7, 'LoginName': FRIEND},
        '99': {'ID': 99, 'LoginName': 'creator@example.com'},
    },
}


class TaggedMacTests(unittest.TestCase):
    """Phone access on a Tailscale-tagged Mac: no owner, an explicit login list, exact matches
    only, and a tag change after setup refuses until it is set up again."""

    tearDown = RemoteTests.tearDown
    headers = RemoteTests.headers

    def setUp(self):
        RemoteTests.setUp(self)
        self.status = TAGGED

    def enabled(self, login=OWNER):
        state = self.remote.action('enable', login=login)
        self.assertEqual(state['status'], 'enabled')
        return state

    def test_a_tagged_mac_has_no_owner_and_the_1_36_73_setup_is_refused(self):
        self.assertEqual(identity(TAGGED), {'host': HOST, 'owner': None, 'tagged': True})
        # What 1.36.73 saved: the placeholder's LoginName as "owner", Serve pointed at us.
        self.path.write_text(
            json.dumps({'host': HOST, 'owner': HOST, 'enabled': True, 'secret': 'a' * 32})
        )
        remote = Remote(self.path, runner=self.remote.runner, binary=self.remote.binary)
        self.serve = serve_for(remote.target)
        state = remote.refresh()
        self.assertEqual(state['status'], 'changed')
        self.assertEqual(
            state['detail'],
            'Phone access needs your Tailscale login on this tagged Mac. Enter it below, then '
            'enable phone access again.',
        )
        self.assertTrue(state['tagged'])
        self.assertNotIn('owner', state)
        self.assertTrue(state['canEnable'])
        for login in (OWNER, HOST, 'tagged-devices', None):
            self.assertFalse(remote.authorize(self.headers(login)))
        # Fresh setup on a tagged Mac asks for the login first.
        state = self.remote.refresh()
        self.assertEqual(state['status'], 'off')
        self.assertTrue(state['tagged'])  # the login field says why
        self.assertEqual(state['detail'], 'Ready to connect your phone.')

    def test_enable_needs_a_login_tailscale_knows_for_a_person(self):
        for login, words in (
            (None, 'enter the Tailscale login your phone uses'),
            ('   ', 'enter the Tailscale login your phone uses'),
            ('tagged-devices', 'isn’t a Tailscale login'),
            (HOST, 'isn’t a Tailscale login'),
            ('two words@example.com', 'isn’t a Tailscale login'),
            ('stranger@example.com', 'doesn’t know that login in your tailnet'),
            # Only seen through a tagged server: never a person's device here.
            ('creator@example.com', 'doesn’t know that login in your tailnet'),
        ):
            with self.subTest(login=login):
                with self.assertRaises(ValueError) as raised:
                    self.remote.action('enable', login=login)
                self.assertIn(words, str(raised.exception))
        self.assertFalse(any('--bg' in call for call in self.calls))
        self.assertFalse(self.path.exists())
        self.assertEqual(known_logins(TAGGED), {OWNER, FRIEND})
        # Untagged, the Mac's own owner counts as a person too.
        self.assertEqual(known_logins(STATUS), {OWNER})

    def test_only_the_exact_listed_login_passes(self):
        state = self.enabled(' Owner@Example.COM ')  # saved as Tailscale spells it
        self.assertEqual(state['logins'], [OWNER])
        self.assertIn('signed in to Tailscale as ' + OWNER, state['detail'])
        saved = json.loads(self.path.read_text())
        self.assertEqual(
            {k: saved[k] for k in ('host', 'owner', 'tagged', 'logins', 'enabled')},
            {'host': HOST, 'owner': None, 'tagged': True, 'logins': [OWNER], 'enabled': True},
        )
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.remote.authorize(self.headers()))
        # Another person in the tailnet, other spellings, tagged identities, no login: refused.
        for login in (FRIEND, 'OWNER@EXAMPLE.COM', OWNER + ' ', HOST, 'tagged-devices', '', None):
            with self.subTest(login=login):
                self.assertFalse(self.remote.authorize(self.headers(login)))
        two = self.headers()
        two['Tailscale-User-Login'] = OWNER
        self.assertFalse(self.remote.authorize(two))
        # The other checks still apply.
        wrong = self.headers()
        wrong.replace_header('Host', 'other.example.ts.net:8443')
        self.assertFalse(self.remote.authorize(wrong))
        plain = self.headers()
        plain.replace_header('X-Forwarded-Proto', 'http')
        self.assertFalse(self.remote.authorize(plain))
        self.remote.checked -= 60
        self.assertFalse(self.remote.authorize(self.headers()))
        # A restart re-checks before trusting, and keeps the list.
        restarted = Remote(self.path, runner=self.remote.runner, binary=self.remote.binary)
        self.assertFalse(restarted.authorize(self.headers()))
        self.assertEqual(restarted.refresh()['status'], 'enabled')
        self.assertTrue(restarted.authorize(self.headers()))
        self.assertFalse(restarted.authorize(self.headers(FRIEND)))

    def test_a_tampered_or_empty_list_never_widens(self):
        self.enabled()
        saved = json.loads(self.path.read_text())
        for logins in ([], None, 'owner@example.com', [''], ['tagged-devices'], [OWNER, 5]):
            with self.subTest(logins=logins):
                self.path.write_text(json.dumps(dict(saved, logins=logins)))
                remote = Remote(self.path, runner=self.remote.runner, binary=self.remote.binary)
                self.assertEqual(remote.refresh()['status'], 'changed')
                for login in (OWNER, 'o', FRIEND, None):
                    self.assertFalse(remote.authorize(self.headers(login)))

    def test_tagging_after_setup_refuses_until_set_up_again(self):
        self.status = STATUS
        self.remote.action('enable')
        self.assertTrue(self.remote.authorize(self.headers()))
        self.status = TAGGED
        state = self.remote.refresh()
        self.assertEqual(state['status'], 'changed')
        self.assertIn('your Tailscale login on this tagged Mac', state['detail'])
        self.assertFalse(self.remote.authorize(self.headers()))
        self.enabled()
        self.assertTrue(self.remote.authorize(self.headers()))
        self.assertFalse(self.remote.authorize(self.headers(FRIEND)))

    def test_untagging_after_setup_refuses_until_set_up_again(self):
        self.enabled(FRIEND)
        self.assertTrue(self.remote.authorize(self.headers(FRIEND)))
        self.status = STATUS  # untagged again, owned by OWNER
        state = self.remote.refresh()
        self.assertEqual(state['status'], 'changed')
        self.assertIn('no longer tagged', state['detail'])
        for login in (OWNER, FRIEND):
            self.assertFalse(self.remote.authorize(self.headers(login)))
        state = self.remote.action('enable', login=FRIEND)  # ignored: the owner rules again
        self.assertEqual(state['status'], 'enabled')
        self.assertNotIn('logins', json.loads(self.path.read_text()))
        self.assertTrue(self.remote.authorize(self.headers()))
        self.assertFalse(self.remote.authorize(self.headers(FRIEND)))

    def test_a_failed_check_after_a_tag_change_keeps_no_trust(self):
        self.status = STATUS
        self.remote.action('enable')
        self.status = TAGGED
        runner = self.remote.runner
        self.remote.runner = lambda args: (1, '', 'busy') if args[0] == 'serve' else runner(args)
        self.remote.refresh()
        self.assertIsNone(self.remote.trusted)
        self.assertFalse(self.remote.authorize(self.headers()))

    def test_a_refused_login_is_shown_on_the_mac_by_its_domain_only(self):
        self.enabled()
        with self.assertLogs('bloom.remote', 'WARNING') as logs:
            self.assertFalse(self.remote.authorize(self.headers('pat@other.example'), '/api/x'))
        self.assertIn('Refused a phone request to /api/x: not an allowed login.', logs.output[0])
        self.assertNotIn('other.example', logs.output[0])
        self.assertEqual(self.remote.snapshot()['refused'], {'domain': 'other.example'})
        self.assertNotIn('refused', self.remote.snapshot(remote=True))
        self.assertNotIn('pat', json.dumps(self.remote.snapshot()))
        # No login (a tagged device or Funnel) isn't a person to name.
        self.remote.refused_login = None
        self.assertFalse(self.remote.authorize(self.headers(None)))
        self.assertNotIn('refused', self.remote.snapshot())
        self.assertFalse(self.remote.authorize(self.headers('no-domain@')))
        self.assertEqual(self.remote.snapshot()['refused'], {'domain': None})
        self.remote.refused_login = ('other.example', time.monotonic() - REFUSED_SECONDS - 1)
        self.assertNotIn('refused', self.remote.snapshot())
        self.assertFalse(self.remote.authorize(self.headers(FRIEND)))
        self.remote.action('disable')
        self.assertNotIn('refused', self.remote.snapshot())


class UntaggedRefusedTests(unittest.TestCase):
    setUp = RemoteTests.setUp
    tearDown = RemoteTests.tearDown
    headers = RemoteTests.headers

    def test_an_untagged_mac_names_the_refused_domain_and_keeps_the_owner_rule(self):
        state = self.remote.action('enable', login='friend@example.com')  # no list untagged
        self.assertEqual(state['owner'], OWNER)
        self.assertNotIn('logins', state)
        self.assertNotIn('tagged', state)
        saved = json.loads(self.path.read_text())
        self.assertEqual(set(saved), {'host', 'owner', 'enabled', 'secret', 'port'})
        self.assertFalse(self.remote.authorize(self.headers('friend@example.com')))
        self.assertEqual(self.remote.snapshot()['refused'], {'domain': 'example.com'})
        self.assertTrue(self.remote.authorize(self.headers()))


class PortTests(unittest.TestCase):
    """Phone access on another Tailscale Serve port (a user's own service holds 8443): 8443 by
    default, 443, 10000 or a custom 1024-65535; another service's port is said, never taken."""

    tearDown = RemoteTests.tearDown
    headers = RemoteTests.headers

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = pathlib.Path(self.tmp.name) / 'remote-access.json'
        self.calls, self.serve, self.status = [], {}, STATUS

        def runner(args):
            # Tailscale Serve, one HTTPS port per call.
            self.calls.append(args)
            if args == ['status', '--json']:
                return 0, json.dumps(self.status), ''
            if args == ['serve', 'status', '--json']:
                return 0, json.dumps(self.serve), ''
            port = next(a for a in args if a.startswith('--https=')).split('=')[1]
            tcp, web = self.serve.setdefault('TCP', {}), self.serve.setdefault('Web', {})
            if args[-1] == 'off':
                tcp.pop(port, None)
                web.pop(f'{HOST}:{port}', None)
                return 0, '', ''
            if args[-1].startswith(TARGET + '/'):
                tcp[port] = {'HTTPS': True}
                web[f'{HOST}:{port}'] = {'Handlers': {'/': {'Proxy': args[-1]}}}
                return 0, '', ''
            raise AssertionError(args)

        self.runner = runner
        self.remote = self.new()

    def new(self):
        return Remote(self.path, runner=self.runner, binary=lambda: '/fake/tailscale')

    def at(self, host):
        h = self.headers()
        h.replace_header('Host', host)
        return h

    def test_8443_stays_the_default_and_setups_from_before_keep_it(self):
        state = self.remote.action('enable')
        self.assertEqual(state['url'], 'https://' + HOST + ':8443')
        self.assertEqual(state['port'], 8443)
        self.assertEqual(json.loads(self.path.read_text())['port'], 8443)
        self.assertIn(['serve', '--bg', '--https=8443', '--yes', self.remote.target], self.calls)
        # Saved before the port choice: no 'port', still 8443, no migration.
        saved = json.loads(self.path.read_text())
        del saved['port']
        self.path.write_text(json.dumps(saved))
        restarted = self.new()
        state = restarted.refresh()
        self.assertEqual((state['status'], state['url']), ('enabled', 'https://' + HOST + ':8443'))
        self.assertNotIn('port', json.loads(self.path.read_text()))
        self.assertTrue(restarted.authorize(self.headers()))
        self.assertFalse(restarted.authorize(self.at(HOST)))

    def test_each_offered_port_and_a_custom_one(self):
        for port in (443, 10000, 12345, 1024, 65535):
            with self.subTest(port=port):
                self.serve = {'TCP': {'8443': {'HTTPS': True}}}  # someone else's 8443
                state = self.remote.action('enable', port=port)
                self.assertEqual(state['status'], 'enabled')
                self.assertEqual(state['url'], f'https://{HOST}:{port}')
                self.assertEqual(json.loads(self.path.read_text())['port'], port)
                hosts = [HOST, HOST + ':443'] if port == 443 else [f'{HOST}:{port}']
                for host in hosts:
                    self.assertTrue(self.remote.authorize(self.at(host)), host)
                for host in {HOST + ':8443', HOST, f'{HOST}:{port + 1}'} - set(hosts):
                    self.assertFalse(self.remote.authorize(self.at(host)), host)
                self.remote.action('disable')
                # Only BloomGauge's own slot went; the other 8443 service stays.
                self.assertEqual(self.serve['TCP'], {'8443': {'HTTPS': True}})
                self.assertNotIn(f'{HOST}:{port}', self.serve['Web'])

    def test_ports_outside_the_explicit_set_are_refused_before_tailscale(self):
        self.assertEqual(
            [p for p in (443, 8443, 10000, 1024, 5251, 5253, 65535) if allowed_port(p)],
            [443, 8443, 10000, 1024, 5251, 5253, 65535],
        )
        for port in (0, -1, 22, 80, 444, 1023, 5252, 65536, 99999, '8443', 8443.0, True):
            with self.subTest(port=port):
                self.assertFalse(allowed_port(port))
                with self.assertRaises(ValueError) as raised:
                    self.remote.action('enable', port=port)
                self.assertEqual(str(raised.exception), PORT_CHOICE)
        self.assertFalse(any('--bg' in call for call in self.calls))
        self.assertFalse(self.path.exists())

    def test_a_port_another_serve_config_uses_is_said_and_left_alone(self):
        theirs = {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:3000'}}}
        self.serve = {
            'TCP': {'8443': {'HTTPS': True}, '12345': {'TCPForward': '127.0.0.1:22'}},
            'Web': {HOST + ':8443': theirs},
            'AllowFunnel': {HOST + ':443': True},
        }
        state = self.remote.refresh()
        self.assertEqual((state['status'], state['canEnable']), ('off', True))
        self.assertEqual(state['portsInUse'], [8443, 443])
        self.assertIsNone(state['port'])
        self.assertIn('port 8443 is already used by another service', state['detail'])
        self.assertIn('Pick another port', state['detail'])
        for port in (None, 8443, 443, 12345):
            with self.subTest(port=port), self.assertRaises(ValueError) as raised:
                self.remote.action('enable', port=port)
            self.assertEqual(
                str(raised.exception),
                f'Tailscale port {port or 8443} on this Mac is already used by another service. '
                'BloomGauge left it alone. Pick another port.',
            )
        self.assertFalse(any('--bg' in call for call in self.calls))
        self.assertEqual(self.remote.action('enable', port=10000)['status'], 'enabled')
        self.assertEqual(self.serve['Web'][HOST + ':8443'], theirs)
        self.assertEqual(self.serve['TCP']['12345'], {'TCPForward': '127.0.0.1:22'})
        # On 10000 and its slot gone (Serve reset): the words are about 10000's setup, not 8443.
        del self.serve['TCP']['10000'], self.serve['Web'][HOST + ':10000']
        state = self.remote.refresh()
        self.assertEqual((state['status'], state['port']), ('off', 10000))
        self.assertEqual(state['detail'], 'Ready to connect your phone.')
        self.remote.action('enable', port=10000)
        self.remote.action('disable')
        self.assertEqual(self.serve['Web'], {HOST + ':8443': theirs})
        self.assertEqual(self.serve['AllowFunnel'], {HOST + ':443': True})
        # A foreground Serve session on a port counts too.
        self.assertEqual(
            serve_slot({'Foreground': {'s': serve_for(TARGET)}}, HOST, TARGET, port=8443),
            'conflict',
        )
        self.assertEqual(
            serve_slot({'Foreground': {'s': serve_for(TARGET)}}, HOST, TARGET, port=10000),
            'empty',
        )

    def test_tailscales_own_peer_api_port_is_refused(self):
        self.status = {
            **STATUS,
            'Self': {**STATUS['Self'], 'PeerAPIURL': ['http://100.64.0.1:45678']},
        }
        with self.assertRaises(ValueError) as raised:
            self.remote.action('enable', port=45678)
        self.assertIn('Tailscale uses port 45678 on this Mac for itself', str(raised.exception))
        self.assertFalse(any('--bg' in call for call in self.calls))

    def test_the_saved_port_taken_by_another_service_pauses_and_a_new_port_leaves_it(self):
        self.remote.action('enable', port=10000)
        theirs = {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:3000'}}}
        self.serve['Web'][HOST + ':10000'] = theirs
        state = self.remote.refresh()
        self.assertEqual(state['status'], 'conflict')
        self.assertIn('Tailscale port 10000 is already configured', state['detail'])
        self.assertTrue(state['canEnable'])
        self.assertFalse(self.remote.authorize(self.at(HOST + ':10000')))
        self.assertEqual(self.remote.action('enable', port=443)['status'], 'enabled')
        self.assertEqual(self.serve['Web'][HOST + ':10000'], theirs)
        self.assertTrue(self.remote.authorize(self.at(HOST)))

    def test_moving_to_another_port_removes_only_bloomgauges_old_slot(self):
        self.remote.action('enable')
        self.status = {**STATUS, 'User': {'42': {'LoginName': 'new@example.com'}}}
        self.assertEqual(self.remote.refresh()['status'], 'changed')
        self.assertEqual(self.remote.action('enable', port=10000)['status'], 'enabled')
        self.assertEqual(set(self.serve['Web']), {HOST + ':10000'})
        self.assertIn(['serve', '--bg', '--https=8443', 'off'], self.calls)

    def test_a_saved_port_outside_the_set_never_trusts(self):
        self.remote.action('enable', port=10000)
        saved = json.loads(self.path.read_text())
        for port in (80, 5252, '10000', None):
            with self.subTest(port=port):
                self.path.write_text(json.dumps(dict(saved, port=port)))
                remote = self.new()
                self.assertEqual(remote.refresh()['status'], 'changed')
                self.assertFalse(remote.authorize(self.at(HOST + ':10000')))
                self.assertFalse(remote.authorize(self.at(f'{HOST}:{port}')))

class RemoteHTTPBase(unittest.TestCase):
    """Servers and helpers only. Other modules subclass this, not RemoteHTTPTests,
    so they don't re-run every phone test."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name).resolve()
        (self.root / 'index.html').write_text('private dashboard')
        # Never ask this Mac's real Tailscale or sudo: no Tailscale, and purge needs approval.
        self.remote = Remote(self.root / 'remote.json', binary=lambda: None)
        permission = patch(
            'manual_selection.cache_permission',
            lambda runner: cache_permission(Mock(return_value=Mock(returncode=1, stdout=''))),
        )
        permission.start()
        self.addCleanup(permission.stop)
        self.remote.trusted = {'host': HOST, 'owner': OWNER}
        self.remote.checked = time.monotonic()

        class LocalHandler(Handler):
            pass

        LocalHandler.collector = Collector(self.root)
        LocalHandler.collector.collect(time.time())
        LocalHandler.static_root = self.root
        LocalHandler.remote = self.remote
        LocalHandler.dev = False

        class PhoneHandler(LocalHandler):
            remote_view = True

        self.local = ThreadingHTTPServer(('127.0.0.1', 0), LocalHandler)
        self.phone = ThreadingHTTPServer(('127.0.0.1', 0), PhoneHandler)
        for server in (self.local, self.phone):
            threading.Thread(
                target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True
            ).start()
        self.headers = {
            'Host': HOST + ':8443',
            'Tailscale-User-Login': OWNER,
            'X-Forwarded-Proto': 'https',
        }

    def tearDown(self):
        for server in (self.local, self.phone):
            server.shutdown()
            server.server_close()
        self.tmp.cleanup()

    def read(self, server, path, headers=None, data=None):
        if server is self.phone:
            # Tailscale Serve adds the phone secret to every path.
            path = f'/{self.remote.secret}' + path
        return urllib.request.urlopen(
            urllib.request.Request(
                f'http://127.0.0.1:{server.server_port}' + path, headers=headers or {}, data=data
            )
        )

    def denied(self, server, path, headers=None, data=None):
        with self.assertRaises(urllib.error.HTTPError) as result:
            self.read(server, path, headers, data)
        self.assertEqual(result.exception.code, 403)


class RemoteHTTPTests(RemoteHTTPBase):
    def test_pulse_history_on_local_and_authenticated_phone(self):
        collector = self.local.RequestHandlerClass.collector
        with collector.lock:
            collector.account = 'one'
            collector.snapshot['pulse'] = {'sessionId': 4}
            collector.pulse.record_rate(
                'one',
                {
                    'at': 100,
                    'sessionId': 4,
                    'status': 'live',
                    'windows': {'60': {'ratePerHour': 0.15}},
                },
            )
        for server, headers in ((self.local, {}), (self.phone, self.headers)):
            with self.read(
                server, '/api/pulse-history?session=4&from=0&to=200', headers
            ) as response:
                self.assertEqual(json.load(response)['samples'][0]['rate60'], 0.15)
            for query in ('session=5', 'from=NaN', 'from=200&to=100'):
                with self.assertRaises(urllib.error.HTTPError) as result:
                    self.read(server, '/api/pulse-history?' + query, headers)
                self.assertEqual(result.exception.code, 400)
        self.denied(
            self.phone, '/api/pulse-history', {**self.headers, 'Origin': 'https://foreign.example'}
        )

    def test_phone_listener_needs_the_secret_that_serve_adds(self):
        url = f'http://127.0.0.1:{self.phone.server_port}'
        for path in ('/api/snapshot', '/', f'/{"a" * 32}/api/snapshot', f'/{self.remote.secret}'):
            with self.assertRaises(urllib.error.HTTPError) as result:
                urllib.request.urlopen(urllib.request.Request(url + path, headers=self.headers))
            self.assertEqual(result.exception.code, 404)
            self.assertNotIn(self.remote.secret.encode(), result.exception.read())
        with self.read(self.phone, '/api/snapshot', self.headers) as response:
            self.assertIn('provider', json.load(response))
        with self.read(self.phone, '/api/remote', self.headers) as response:
            self.assertNotIn(self.remote.secret.encode(), response.read())
        # The Mac's own listener is unaffected, and never accepts the phone's paths.
        with self.read(self.local, '/api/snapshot') as response:
            self.assertIn('provider', json.load(response))
        with self.read(self.local, '/api/remote') as response:
            self.assertNotIn(self.remote.secret.encode(), response.read())

    def test_all_remote_routes_require_the_owner_identity(self):
        self.denied(self.phone, '/api/pulse-history', {'Host': HOST + ':8443'})
        for path in (
            '/',
            '/api/snapshot',
            '/api/sessions',
            '/api/remote',
            '/api/history',
            '/api/reputation',
            '/api/network/models',
            '/api/optimizer',
            '/api/model-control',
            '/api/optimizer/history?model=test',
            '/api/model-history',
            '/api/workload',
        ):
            self.denied(self.phone, path)
            self.denied(
                self.phone, path, {**self.headers, 'Tailscale-User-Login': 'other@example.com'}
            )
        with self.read(self.phone, '/api/snapshot', self.headers) as response:
            self.assertIn('provider', json.load(response))
        with self.read(self.phone, '/api/sessions', self.headers) as response:
            self.assertEqual(json.load(response)['recent'], [])

    def test_model_demand_is_readable_on_phone_and_validates_ranges(self):
        for server, headers in ((self.local, {}), (self.phone, self.headers)):
            with self.read(server, '/api/network/models?from=0', headers) as response:
                result = json.load(response)
                self.assertEqual(result['models'], [])
                self.assertIn('comparison', result)
            for query in ('from=nan', 'from=-1', 'from=20&to=10', 'to=inf'):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    self.read(server, '/api/network/models?' + query, headers)
                self.assertEqual(error.exception.code, 400)

    def test_passive_model_history_on_phone_needs_no_running_test_and_validates_input(self):
        c = self.local.RequestHandlerClass.collector
        c.optimizer.live.update(account='private-account', device='private-device')
        c.history.db.execute(
            'INSERT INTO opt_minutes VALUES(?,?,?,?,?,?,?,?)',
            ('private-account', 'private-device', 600, 'old-model', 60, 1, 10, 0),
        )
        c.history.db.commit()
        for server, headers in ((self.local, {}), (self.phone, self.headers)):
            with self.read(
                server, '/api/model-history?from=0&model=old-model', headers
            ) as response:
                result = json.load(response)
                self.assertEqual(response.headers['Cache-Control'], 'no-store')
                self.assertEqual(result['switchingMode'], 'observe')
                self.assertFalse(result['historyResetsOnTestStart'])
                self.assertEqual(result['models'][0]['earlierHours'], 1 / 60)
                # Display only: this Mac's starting curves (b52), no identity in them.
                self.assertIsInstance(result['startingCurves'], dict)
                self.assertNotIn('private-device', json.dumps(result))
                self.assertNotIn('private-account', json.dumps(result))
            for query in ('from=nan', 'from=-1', 'from=20&to=10', 'to=inf', 'model=' + 'x' * 513):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    self.read(server, '/api/model-history?' + query, headers)
                self.assertEqual(error.exception.code, 400)

    def test_workload_is_owner_scoped_and_validates_ranges(self):
        for server, headers in ((self.local, {}), (self.phone, self.headers)):
            with self.read(server, '/api/workload?from=0', headers) as response:
                result = json.load(response)
                self.assertEqual(result['totals']['requests'], 0)
                self.assertEqual(response.headers['Cache-Control'], 'no-store')
            for query in ('from=nan', 'from=-1', 'from=20&to=10', 'to=inf', 'model=' + 'x' * 513):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    self.read(server, '/api/workload?' + query, headers)
                self.assertEqual(error.exception.code, 400)

    def test_reputation_ingest_requires_native_secret_and_phone_is_read_only(self):
        self.local.RequestHandlerClass.collector.reputation.native_token = 'native-only'
        data = b'{"sequence":1,"status":"connecting"}'
        action = {'Content-Type': 'application/json', 'X-Bloom-Native': 'native-only'}
        self.denied(
            self.local, '/api/reputation/native', {'Content-Type': 'application/json'}, data
        )
        self.denied(
            self.local,
            '/api/reputation/native',
            {**action, 'Origin': 'https://foreign.example'},
            data,
        )
        self.denied(self.phone, '/api/reputation/native', {**self.headers, **action}, data)
        with self.read(self.local, '/api/reputation/native', action, data) as response:
            self.assertEqual(json.load(response)['status'], 'connecting')
        with self.read(self.phone, '/api/reputation', self.headers) as response:
            result = json.load(response)
            self.assertFalse(result['nativeAvailable'])
            self.assertNotIn('native-only', json.dumps(result))

    def test_remote_and_csrf_requests_cannot_change_settings(self):
        payload = b'{"action":"disable"}'
        action = {'Content-Type': 'application/json', 'X-Bloom-Action': 'remote-access'}
        self.denied(self.phone, '/api/remote', {**self.headers, **action}, payload)
        self.denied(self.local, '/api/remote', {'Content-Type': 'application/json'}, payload)
        self.denied(
            self.local, '/api/remote', {**action, 'Origin': 'https://foreign.example'}, payload
        )
        self.denied(self.local, '/api/remote', {**self.headers, **action}, payload)
        with self.read(self.local, '/api/remote', action, payload) as response:
            self.assertFalse(json.load(response)['enabled'])

    def test_enable_carries_a_tagged_macs_login_and_nothing_else(self):
        action = {'Content-Type': 'application/json', 'X-Bloom-Action': 'remote-access'}
        with patch.object(self.remote, 'action', return_value={'enabled': True}) as change:
            body = b'{"action":"enable","login":"owner@example.com"}'
            with self.read(self.local, '/api/remote', action, body) as response:
                self.assertTrue(json.load(response)['enabled'])
            change.assert_called_once_with('enable', login='owner@example.com', port=None)
            for body in (
                b'{"action":"enable","login":5}',
                b'{"action":"disable","login":"owner@example.com"}',
                b'{"action":"enable","owner":"owner@example.com"}',
                b'["enable"]',
            ):
                with self.assertRaises(urllib.error.HTTPError) as refused:
                    self.read(self.local, '/api/remote', action, body)
                self.assertEqual(refused.exception.code, 400)
            self.denied(
                self.phone,
                '/api/remote',
                {**self.headers, **action},
                b'{"action":"enable","login":"owner@example.com"}',
            )
            self.assertEqual(change.call_count, 1)

    def test_enable_carries_the_port_and_refuses_other_types(self):
        action = {'Content-Type': 'application/json', 'X-Bloom-Action': 'remote-access'}
        with patch.object(self.remote, 'action', return_value={'enabled': True}) as change:
            with self.read(
                self.local, '/api/remote', action, b'{"action":"enable","port":10000}'
            ) as response:
                self.assertTrue(json.load(response)['enabled'])
            change.assert_called_once_with('enable', login=None, port=10000)
            for body in (
                b'{"action":"enable","port":"8443"}',
                b'{"action":"enable","port":8443.0}',
                b'{"action":"enable","port":true}',
                b'{"action":"disable","port":8443}',
            ):
                with self.assertRaises(urllib.error.HTTPError) as refused:
                    self.read(self.local, '/api/remote', action, body)
                self.assertEqual(refused.exception.code, 400)
            self.assertEqual(change.call_count, 1)
        with self.assertRaises(urllib.error.HTTPError) as refused:
            self.read(self.local, '/api/remote', action, b'{"action":"enable","port":80}')
        self.assertEqual(refused.exception.code, 400)
        self.assertEqual(json.load(refused.exception)['error'], PORT_CHOICE)

    def test_a_phone_on_port_443_uses_the_bare_host_and_origin(self):
        self.remote.trusted = {'host': HOST, 'owner': OWNER, 'port': 443}
        bare = {**self.headers, 'Host': HOST}
        with self.read(self.phone, '/api/snapshot', bare) as response:
            self.assertIn('provider', json.load(response))
        self.denied(self.phone, '/api/snapshot', self.headers)  # :8443
        payload = b'{"action":"switch","model":"model-b"}'
        manual = {'Content-Type': 'application/json', 'X-Bloom-Action': 'manual-model'}
        optimizer = self.local.RequestHandlerClass.collector.optimizer
        with patch.object(optimizer, 'manual_action', return_value={'queuedModel': 'b'}):
            with self.read(
                self.phone,
                '/api/model-control',
                {**bare, **manual, 'Origin': 'https://' + HOST},
                payload,
            ) as response:
                self.assertEqual(json.load(response)['queuedModel'], 'b')
            self.denied(
                self.phone,
                '/api/model-control',
                {**bare, **manual, 'Origin': 'https://' + HOST + ':8443'},
                payload,
            )

    def test_optimizer_is_available_on_phone_and_rejects_csrf(self):
        optimizer = self.local.RequestHandlerClass.collector.optimizer
        payload = json.dumps(
            {'action': 'pause', 'expectedControl': optimizer.control_version()}
        ).encode()
        action = {'Content-Type': 'application/json', 'X-Bloom-Action': 'optimizer'}
        self.denied(self.phone, '/api/optimizer', {**self.headers, **action}, payload)
        self.denied(self.local, '/api/optimizer', {'Content-Type': 'application/json'}, payload)
        self.denied(
            self.local, '/api/optimizer', {**action, 'Origin': 'https://foreign.example'}, payload
        )
        self.denied(
            self.local, '/api/optimizer', {**action, 'Sec-Fetch-Site': 'cross-site'}, payload
        )
        with self.read(self.phone, '/api/optimizer', self.headers) as response:
            value = json.load(response)
            self.assertTrue(value['canManage'])
            self.assertTrue(value['remote'])
        phone = {**self.headers, **action, 'Origin': 'https://' + HOST + ':8443'}
        with self.read(self.phone, '/api/optimizer', phone, payload) as response:
            value = json.load(response)
            self.assertEqual(value['mode'], 'observe')
            self.assertTrue(value['remote'])
        payload = json.dumps(
            {'action': 'pause', 'expectedControl': optimizer.control_version()}
        ).encode()
        with self.read(self.local, '/api/optimizer', action, payload) as response:
            self.assertEqual(json.load(response)['mode'], 'observe')

    def test_optimizer_phone_commands_require_owner_https_origin_and_valid_bodies(self):
        optimizer = self.local.RequestHandlerClass.collector.optimizer
        from unittest.mock import Mock

        optimizer.control_action = Mock(return_value={'mode': 'demand'})
        payload = b'{"action":"start","mode":"demand","models":["a","b"],"expectedControl":"latest"}'
        headers = {
            **self.headers,
            'Content-Type': 'application/json',
            'X-Bloom-Action': 'optimizer',
            'Origin': 'https://' + HOST + ':8443',
        }
        for changes in (
            {'Origin': 'https://foreign.example'},
            {'Origin': 'null'},
            {'Tailscale-User-Login': 'other@example.com'},
            {'X-Forwarded-Proto': 'http'},
            {'Sec-Fetch-Site': 'cross-site'},
            {'X-Bloom-Action': 'manual-model'},
        ):
            self.denied(self.phone, '/api/optimizer', {**headers, **changes}, payload)
        for key in ('Origin', 'Tailscale-User-Login', 'X-Bloom-Action'):
            self.denied(
                self.phone,
                '/api/optimizer',
                {k: v for k, v in headers.items() if k != key},
                payload,
            )
        for body in (b'[]', b'null', b'not json', b' ' * 4097):
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.read(self.phone, '/api/optimizer', headers, body)
            self.assertEqual(e.exception.code, 400)
        optimizer.control_action.assert_not_called()
        with self.read(self.phone, '/api/optimizer', headers, payload) as response:
            self.assertEqual(json.load(response)['mode'], 'demand')
        optimizer.control_action.assert_called_once_with(json.loads(payload), 'phone')

    def test_optimizer_rejects_stale_views_and_unrelated_actions(self):
        headers = {
            **self.headers,
            'Content-Type': 'application/json',
            'X-Bloom-Action': 'optimizer',
            'Origin': 'https://' + HOST + ':8443',
        }
        for body in (
            {'action': 'pause'},
            {'action': 'pause', 'expectedControl': 'stale'},
            {'action': 'disable'},
            {'action': 'switch', 'model': 'a'},
        ):
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.read(self.phone, '/api/optimizer', headers, json.dumps(body).encode())
            self.assertEqual(e.exception.code, 400)

    def test_manual_control_is_available_to_local_mac_and_authenticated_owner_phone(self):
        from unittest.mock import Mock

        optimizer = self.local.RequestHandlerClass.collector.optimizer
        optimizer.manual_action = Mock(
            return_value={'queuedModel': 'model-b', 'requestId': 'request', 'canCancel': True}
        )
        payload = b'{"action":"switch","model":"model-b"}'
        action = {'Content-Type': 'application/json', 'X-Bloom-Action': 'manual-model'}
        with self.read(self.local, '/api/model-control', action, payload) as response:
            self.assertTrue(json.load(response)['canCancel'])
        optimizer.manual_action.assert_called_with({'action': 'switch', 'model': 'model-b'}, 'mac')
        phone = {**self.headers, **action, 'Origin': 'https://' + HOST + ':8443'}
        with self.read(self.phone, '/api/model-control', phone, payload) as response:
            self.assertEqual(json.load(response)['queuedModel'], 'model-b')
        optimizer.manual_action.assert_called_with(
            {'action': 'switch', 'model': 'model-b'}, 'phone'
        )
        with self.read(self.phone, '/api/model-control', self.headers) as response:
            self.assertIn('models', json.load(response))

    def test_a_busy_refusal_is_409_with_its_code_and_other_refusals_stay_400(self):
        # B26: the page shows a busy refusal and doesn't report it as a problem.
        import manager

        optimizer = self.local.RequestHandlerClass.collector.optimizer
        busy = 'The Manager is switching to b. You can pick a model when it finishes.'
        routes = (
            ('/api/model-control', 'manual-model', optimizer, 'manual_action'),
            ('/api/optimizer/control', 'optimizer', optimizer.automatic_control, 'action'),
        )
        for path, action, owner, name in routes:
            headers = {'Content-Type': 'application/json', 'X-Bloom-Action': action}
            for error, code, body in (
                (manager.Busy(busy), 409, {'error': busy, 'code': 'busy'}),
                (ValueError('Select a model.'), 400, {'error': 'Select a model.'}),
            ):
                with self.subTest(path=path, code=code):
                    setattr(owner, name, Mock(side_effect=error))
                    with self.assertRaises(urllib.error.HTTPError) as refused:
                        self.read(self.local, path, headers, b'{"action":"select"}')
                    self.assertEqual(refused.exception.code, code)
                    self.assertEqual(json.load(refused.exception), body)

    def test_phone_manual_control_rejects_wrong_identity_cross_site_and_missing_origin(self):
        from unittest.mock import Mock

        optimizer = self.local.RequestHandlerClass.collector.optimizer
        optimizer.manual_action = Mock()
        payload = b'{"action":"switch","model":"b"}'
        headers = {
            **self.headers,
            'Content-Type': 'application/json',
            'X-Bloom-Action': 'manual-model',
            'Origin': 'https://' + HOST + ':8443',
        }
        for changes in (
            {'Origin': 'https://foreign.example'},
            {'Origin': 'null'},
            {'Tailscale-User-Login': 'other@example.com'},
            {'X-Forwarded-Proto': 'http'},
            {'Sec-Fetch-Site': 'cross-site'},
            {'X-Bloom-Action': 'optimizer'},
        ):
            self.denied(self.phone, '/api/model-control', {**headers, **changes}, payload)
        self.denied(
            self.phone,
            '/api/model-control',
            {k: v for k, v in headers.items() if k != 'Origin'},
            payload,
        )
        self.denied(
            self.phone,
            '/api/model-control',
            {k: v for k, v in headers.items() if k != 'Tailscale-User-Login'},
            payload,
        )
        self.denied(self.local, '/api/model-control', {'Content-Type': 'application/json'}, payload)
        self.denied(
            self.local,
            '/api/model-control',
            {
                'Content-Type': 'application/json',
                'X-Bloom-Action': 'manual-model',
                'Origin': 'https://foreign.example',
            },
            payload,
        )
        optimizer.manual_action.assert_not_called()

    def test_provider_actions_use_same_owner_origin_guards_and_source(self):
        from unittest.mock import Mock

        optimizer = self.local.RequestHandlerClass.collector.optimizer
        optimizer.manual_action = Mock(return_value={'accepted': True})
        headers = {
            **self.headers,
            'Content-Type': 'application/json',
            'X-Bloom-Action': 'manual-model',
            'Origin': 'https://' + HOST + ':8443',
        }
        for action in ('provider-start', 'provider-stop', 'provider-endpoint'):
            payload = json.dumps(
                {'action': action, 'requestId': 'fixture', 'expectedProvider': 'fixture'}
            ).encode()
            for change in (
                {'Origin': 'null'},
                {'Tailscale-User-Login': 'foreign@example.com'},
                {'X-Bloom-Action': 'optimizer'},
            ):
                self.denied(self.phone, '/api/model-control', {**headers, **change}, payload)
            with self.read(self.phone, '/api/model-control', headers, payload) as response:
                self.assertTrue(json.load(response)['accepted'])
            optimizer.manual_action.assert_called_with(json.loads(payload), 'phone')

    def test_manual_endpoint_rejects_unrelated_actions_and_bad_bodies(self):
        headers = {
            **self.headers,
            'Content-Type': 'application/json',
            'X-Bloom-Action': 'manual-model',
            'Origin': 'https://' + HOST + ':8443',
        }
        for payload in (
            b'[]',
            b'{"action":"start","mode":"demand"}',
            b'{"action":"disable"}',
            b'{"action":"switch","model":"a"}',
            b'not json',
            b' ' * 2049,
        ):
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.read(self.phone, '/api/model-control', headers, payload)
            self.assertEqual(e.exception.code, 400)
        self.denied(self.phone, '/api/optimizer', headers, b'{"action":"pause"}')

    def test_remote_origin_checks_allow_opening_links_but_block_cross_site_api_reads(self):
        self.denied(
            self.phone, '/api/snapshot', {**self.headers, 'Origin': 'https://foreign.example'}
        )
        self.denied(self.phone, '/api/snapshot', {**self.headers, 'Sec-Fetch-Site': 'cross-site'})
        with self.read(
            self.phone,
            '/',
            {**self.headers, 'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'navigate'},
        ) as response:
            self.assertEqual(response.read(), b'private dashboard')
        with self.read(self.phone, '/api/remote', self.headers) as response:
            self.assertFalse(json.load(response)['canManage'])


if __name__ == '__main__':
    unittest.main()
