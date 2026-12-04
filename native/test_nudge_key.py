"""The nudge key (nudge_key.py): saving, removing and testing the stall test request's Darkbloom
key from the Mac's window. A fake `security` and stubbed requests only: nothing here reaches the
real Keychain, Darkbloom's API or a provider."""

import ast
import io
import json
import logging
from pathlib import Path
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import urllib.error
import urllib.parse
import urllib.request

import bloom_log
from collector import Collector
from diagnostics import build_report
from history import History
import nudge_key
from nudge_key import NudgeKey, SaveFailed, SECURITY, TEST_GAP_SECONDS, result, test_model
from optimizer_store import OptimizerStore
import stall_control
from stall_control import StallControl, USER_TEST_KIND, self_route
import test_remote

NATIVE = Path(__file__).resolve().parent
KEY = 'sk-db-' + '0123456789abcdef' * 4
OTHER = 'sk-db-' + 'fedcba9876543210' * 4
FIND = [SECURITY, 'find-generic-password', '-a', 'bloom', '-s', 'bloom-darkbloom-api-key']
SESSION = 'a' * 36 + '-' + 'b' * 36


class FakeSecurity:
    """/usr/bin/security over an in-memory keychain. Records every call (argv, stdin)."""

    def __init__(self, add=0, stored=None, delete=None):
        self.items = {}
        self.calls = []
        self.add, self.stored, self.delete = add, stored, delete

    def __call__(self, args, input=None, capture_output=False, text=False, timeout=None):
        self.calls.append((list(args), input))
        assert capture_output and text and timeout
        if args == [SECURITY, '-i']:
            words = input.split()
            assert input.endswith('\n') and input.count('\n') == 1
            assert words[:6] == ['add-generic-password', '-U', '-a', 'bloom', '-s',
                                 'bloom-darkbloom-api-key'] and words[6] == '-w'  # fmt: skip
            if self.add:
                # A failing security may echo what it was given: none of it may reach a log.
                return SimpleNamespace(returncode=self.add, stdout=input, stderr=input)
            self.items[(words[3], words[5])] = self.stored or words[7]
            return SimpleNamespace(returncode=0, stdout='', stderr='')
        item = (args[args.index('-a') + 1], args[args.index('-s') + 1])
        if args[1] == 'find-generic-password':
            if item not in self.items:
                return SimpleNamespace(returncode=44, stdout='', stderr='not found')
            secret = self.items[item] + '\n' if '-w' in args else 'keychain: "login"\n'
            return SimpleNamespace(returncode=0, stdout=secret, stderr='')
        if args[1] == 'delete-generic-password':
            if self.delete is not None:
                return SimpleNamespace(returncode=self.delete, stdout='', stderr='')
            found = self.items.pop(item, None)
            return SimpleNamespace(returncode=0 if found else 44, stdout='', stderr='')
        raise AssertionError(args)


class FakeStore:
    def __init__(self, h):
        self.h = h
        self.events = []

    def event(self, account, device, at, kind, model, detail, downtime=0):
        self.events.append((kind, model, detail))
        OptimizerStore.event(self, account, device, at, kind, model, detail, downtime)


def wait_idle(stall):
    deadline = time.monotonic() + 5
    while stall.nudging and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not stall.nudging


class NudgeKeyTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        OptimizerStore(self.h)
        self.store = FakeStore(self.h)
        self.now = time.time()
        self.o = SimpleNamespace(
            store=self.store,
            home='/tmp',
            runner=Mock(),  # never subprocess.run: only the injected `security` runs
            lock=threading.RLock(),
            live={'account': 'acct', 'device': 'mac', 'provider': {'online': True}},
            raw={
                'started_at': 1,
                'pid': 2,
                'advertised_models': ['gemma', 'qwen'],
                'warm_models': ['qwen'],
            },
            state={},
            expect_test_job=Mock(),
        )
        self.route = Mock(
            return_value={'kind': 'self-route', 'ok': True, 'httpStatus': 200, 'code': 'served'}
        )
        self.o.stall = StallControl(
            self.o, keychain=lambda: self.security.items.get(('bloom',
            'bloom-darkbloom-api-key')), route=self.route, local=Mock()  # fmt: skip
        )
        self.security = FakeSecurity()
        self.nudge = NudgeKey(self.o, runner=self.security)

    def tearDown(self):
        self.h.close()

    def text(self, value):
        return json.dumps(value)

    def save(self, key=KEY):
        return self.nudge.action({'action': 'save', 'key': key, 'confirmed': True})

    def ask(self, request_id='6f1c1a0e-0000-4000-8000-000000000001'):
        return self.nudge.action({'action': 'test', 'requestId': request_id, 'confirmed': True})

    # ---- the Keychain ------------------------------------------------------------------------

    def test_status_looks_up_attributes_only_and_never_reads_the_key(self):
        self.assertFalse(self.nudge.status()['saved'])
        self.security.items[('bloom', 'bloom-darkbloom-api-key')] = KEY
        self.assertFalse(self.nudge.status()['saved'])  # cached for STATUS_SECONDS
        self.assertTrue(self.nudge.saved(fresh=True))
        for args, stdin in self.security.calls:
            self.assertEqual(args, FIND)  # no -w or -g: never the secret
            self.assertIsNone(stdin)
        self.assertNotIn(KEY, self.text(self.nudge.status()))

    def test_save_writes_the_item_stall_control_reads_without_the_key_on_a_command_line(self):
        view = self.save('  ' + KEY + '\n')  # pasted with spaces and a line break
        self.assertEqual(view['saved'], True)
        self.assertNotIn(KEY, self.text(view))
        self.assertEqual(
            self.security.calls[0],
            (
                [SECURITY, '-i'],
                'add-generic-password -U -a bloom -s bloom-darkbloom-api-key -w %s\n' % KEY,
            ),
        )
        # Read back exactly as the ladder reads it (stall_control.api_key).
        self.assertEqual(self.security.calls[1], (FIND + ['-w'], None))
        for args, _ in self.security.calls:
            self.assertNotIn(KEY, ' '.join(args))
        self.assertEqual(stall_control.api_key(self.security), KEY)
        self.assertEqual(
            (stall_control.KEYCHAIN_ACCOUNT, stall_control.KEYCHAIN_SERVICE),
            ('bloom', 'bloom-darkbloom-api-key'),
        )
        # Saving again replaces it (-U).
        self.save(OTHER)
        self.assertEqual(stall_control.api_key(self.security), OTHER)

    def test_a_key_that_does_not_fit_is_refused_before_the_keychain_without_echoing_it(self):
        bad = [
            None,
            123,
            '',
            'sk-db-short',
            KEY[:10] + ' ' + KEY[10:],
            KEY + '"; delete-generic-password -a bloom',
            KEY[:20] + '\n' + KEY[20:],
            '-w' + KEY,
            'x' * 300,
            'eigeninference-pt-' + 'a' * 40,  # this Mac's Darkbloom login, not an API key
            'sk-db-' + 'é' * 30,
        ]
        for key in bad:
            with self.subTest(key=key):
                with self.assertRaises(ValueError) as refused:
                    self.save(key)
                if isinstance(key, str) and key:
                    self.assertNotIn(key.strip(), str(refused.exception))
        self.assertEqual(self.security.calls, [])
        # Older keys (eigeninference-…) still fit.
        self.assertTrue(self.save('eigeninference-' + 'a1b2' * 10)['saved'])

    def test_every_change_needs_its_confirmation_and_exact_fields(self):
        for data in (
            {'action': 'save', 'key': KEY},
            {'action': 'save', 'key': KEY, 'confirmed': 'yes'},
            {'action': 'save', 'key': KEY, 'confirmed': True, 'extra': 1},
            {'action': 'remove'},
            {'action': 'test', 'confirmed': True},
            {'action': 'test', 'confirmed': True, 'requestId': 'not-a-uuid'},
            {'action': 'show', 'confirmed': True},
            [KEY],
            KEY,
        ):
            with self.subTest(data=data):
                with self.assertRaises(ValueError) as refused:
                    self.nudge.action(data)
                self.assertNotIn(KEY, str(refused.exception))
        self.assertEqual(self.security.calls, [])

    def test_a_failed_save_says_so_and_logs_nothing_of_the_key(self):
        recent = bloom_log._Recent()
        logging.getLogger('bloom').addHandler(recent)
        self.addCleanup(logging.getLogger('bloom').removeHandler, recent)
        cases = (
            FakeSecurity(add=1),  # security refuses (and echoes its input)
            FakeSecurity(stored=OTHER),  # a different key comes back
        )
        for security in cases:
            with self.subTest(security=security):
                self.nudge.runner = security
                with self.assertLogs('bloom', level='DEBUG') as logs:
                    with self.assertRaises(SaveFailed) as failed:
                        self.save()
                self.assertIn('couldn’t save the key', str(failed.exception))
                for line in logs.output:
                    self.assertNotIn(KEY, line)
        for raised in (subprocess.TimeoutExpired([SECURITY, '-i'], 60), OSError('no security')):
            self.nudge.runner = Mock(side_effect=raised)
            with self.assertLogs('bloom', level='DEBUG') as logs:
                with self.assertRaises(SaveFailed):
                    self.save()
            self.assertNotIn(KEY, '\n'.join(logs.output))
        self.assertNotIn(KEY, json.dumps(bloom_log.recent_warnings()))

    def test_remove_deletes_that_item(self):
        self.save()
        self.security.calls.clear()
        view = self.nudge.action({'action': 'remove', 'confirmed': True})
        self.assertIs(view['saved'], False)
        self.assertEqual(
            self.security.calls[0][0],
            [SECURITY, 'delete-generic-password', '-a', 'bloom', '-s', 'bloom-darkbloom-api-key'],
        )
        self.assertIsNone(stall_control.api_key(self.security))
        # Nothing saved: removing is fine too.
        self.assertIs(self.nudge.action({'action': 'remove', 'confirmed': True})['saved'], False)
        # The Keychain refuses (locked, denied): it says so.
        self.save()
        self.nudge.runner = self.security = FakeSecurity(delete=1)
        self.security.items[('bloom', 'bloom-darkbloom-api-key')] = KEY
        with self.assertRaises(SaveFailed):
            self.nudge.action({'action': 'remove', 'confirmed': True})

    def test_outside_the_app_nothing_touches_the_keychain(self):
        """The app's own optimizer only (this user's home and its real runner), else nothing."""
        o = SimpleNamespace(home=tempfile.gettempdir(), runner=subprocess.run, stall=self.o.stall)
        nudge = NudgeKey(o)
        with patch('nudge_key.subprocess.run', side_effect=AssertionError('no Keychain')):
            with patch('stall_control.subprocess.run', side_effect=AssertionError('no Keychain')):
                self.assertFalse(nudge.status()['available'])
                with self.assertRaises(PermissionError):
                    nudge.save(KEY)
                with self.assertRaises(PermissionError):
                    nudge.remove()
                with self.assertRaises(PermissionError):
                    nudge.test('6f1c1a0e-0000-4000-8000-000000000001')
        app = SimpleNamespace(home=str(Path.home()), runner=subprocess.run)
        self.assertTrue(NudgeKey(app).real())
        self.assertFalse(NudgeKey(SimpleNamespace(home=str(Path.home()), runner=Mock())).real())

    # ---- "Test my Mac" -----------------------------------------------------------------------

    def test_one_test_request_through_the_ladder_s_own_path_to_a_loaded_model(self):
        self.save()
        answer, served = threading.Event(), self.route.return_value
        self.route.side_effect = lambda *a: answer.wait(5) and served
        view = self.ask()
        self.assertEqual(view['test']['state'], 'sending')
        self.assertTrue(self.o.stall.nudging)  # the ladder's own slot: its requests wait
        answer.set()
        wait_idle(self.o.stall)
        self.route.assert_called_once_with('qwen', KEY)  # the loaded one, never a load
        self.o.stall.local.assert_not_called()
        # Darkbloom counts it as served: the optimizer leaves it out of the jobs it records.
        self.o.expect_test_job.assert_called_once()
        view = self.nudge.status()
        self.assertEqual(
            {k: view['test'][k] for k in ('state', 'result', 'label', 'model')},
            {'state': 'done', 'result': 'worked', 'label': 'Worked', 'model': 'qwen'},
        )
        self.assertEqual([e[0] for e in self.store.events], [USER_TEST_KIND])
        self.assertIn('You asked BloomGauge to test this Mac', self.store.events[0][2])
        self.assertNotIn(KEY, self.text(view) + self.text(self.store.events))
        # Its own kind: the ladder's stall card never counts it as a step.
        self.assertEqual(self.o.stall.status.get('taken'), None)
        self.assertNotIn('nudge', self.o.stall.status)

    def test_rate_limits(self):
        self.save()
        self.ask()
        wait_idle(self.o.stall)
        # A retried request is the same test, not another.
        self.ask()
        self.assertEqual(self.route.call_count, 1)
        # Another one within TEST_GAP_SECONDS is refused, and says when to try again.
        with self.assertRaises(ValueError) as soon:
            self.ask('6f1c1a0e-0000-4000-8000-000000000002')
        self.assertIn('in the last 2 minutes', str(soon.exception))
        self.assertGreater(self.nudge.status()['nextTestAt'], time.time())
        self.assertEqual(self.route.call_count, 1)
        # The ladder's own test requests count as well (persisted: survives a restart).
        later = NudgeKey(self.o, runner=self.security, clock=lambda: time.time() + 3600)
        self.store.event('acct', 'mac', time.time() + 3600 - 60, 'stall-nudge', 'qwen', 'x')
        with self.assertRaises(ValueError):
            later.test('6f1c1a0e-0000-4000-8000-000000000003')
        self.assertEqual(self.route.call_count, 1)
        # One already in flight (the ladder's): refused, nothing sent.
        free = NudgeKey(self.o, runner=self.security, clock=lambda: time.time() + 7200)
        self.o.stall.nudging = True
        with self.assertRaises(ValueError) as flying:
            free.test('6f1c1a0e-0000-4000-8000-000000000004')
        self.assertIn('already on its way', str(flying.exception))
        self.assertIsNone(free.testing)
        self.o.stall.nudging = False
        # After the gap: one more goes out.
        free.test('6f1c1a0e-0000-4000-8000-000000000005')
        wait_idle(self.o.stall)
        self.assertEqual(self.route.call_count, 2)
        self.assertEqual(TEST_GAP_SECONDS, 120)

    def test_refusals_send_nothing(self):
        def offline():
            self.o.live = {**self.o.live, 'provider': {'online': False}}

        def cold():
            self.o.raw = {**self.o.raw, 'warm_models': []}

        def switching():
            self.o.state = {'pending': {'target': 'gemma'}}

        def unread():
            self.o.live = None

        for name, change, words in (
            ('no key', lambda: None, 'Save a key first.'),
            ('offline', offline, 'isn’t running'),
            ('cold', cold, 'No model is loaded'),
            ('switching', switching, 'changing the model'),
            ('unread', unread, 'hasn’t read'),
        ):
            with self.subTest(name):
                saved = dict(live=self.o.live, raw=self.o.raw, state=self.o.state)
                self.security.items.clear()
                if name != 'no key':
                    self.save()
                change()
                with self.assertRaises(ValueError) as refused:
                    self.ask()
                self.assertIn(words, str(refused.exception))
                for k, v in saved.items():
                    setattr(self.o, k, v)
        self.route.assert_not_called()
        self.assertEqual(self.store.events, [])

    def test_a_test_s_stand_ins_must_replace_every_real_path(self):
        """With the real keychain, route or local engine still in place (a test's optimizer in a
        temporary home), no test request goes out."""
        self.save()
        self.o.stall = StallControl(self.o, route=self.route, local=Mock())  # real api_key
        with self.assertRaises(PermissionError):
            self.ask()
        self.route.assert_not_called()

    def test_plain_results(self):
        cases = {
            'served': 'worked',
            'machine_busy': 'busy',
            'no_available_provider': 'busy',
            'model_not_loaded': 'busy',
            'timeout': 'busy',
            'http-429': 'busy',
            'http-500': 'busy',
            'unexpected-response': 'busy',
            'unauthorized': 'rejected',
            'invalid_api_key': 'rejected',
            'http-401': 'rejected',
            'http-403': 'rejected',
            'insufficient': 'rejected',
            'no-key': 'rejected',
            'unreachable': 'network',
        }
        for code, expected in cases.items():
            with self.subTest(code=code):
                kind, text = result({'kind': 'self-route', 'ok': code == 'served', 'code': code})
                self.assertEqual(kind, expected)
                self.assertTrue(text.endswith('.'))
                self.assertNotRegex(text, r'Terminal|darkbloom |security ')
        self.assertEqual(result({'ok': False, 'code': 'x' * 400})[0], 'busy')
        self.assertNotIn('x' * 41, result({'ok': False, 'code': 'x' * 400})[1])

    def test_a_rejected_key_and_a_lost_answer(self):
        self.save()
        self.route.return_value = {
            'kind': 'self-route', 'ok': False, 'httpStatus': 401, 'code': 'http-401'}  # fmt: skip
        self.ask()
        wait_idle(self.o.stall)
        test = self.nudge.status()['test']
        self.assertEqual((test['result'], test['label']), ('rejected', 'Key rejected'))
        self.o.expect_test_job.assert_called_with(self.o.raw, served=False)  # withdrawn
        # No answer at all (the request crashed): the page stops waiting after a while.
        self.o.stall.user_test = None
        nudge = NudgeKey(self.o, runner=self.security, clock=lambda: time.time() + 600)
        nudge.testing = {'id': 'x', 'at': time.time(), 'model': 'qwen'}
        self.assertEqual(nudge.status()['test']['result'], 'network')

    def test_the_test_model(self):
        self.assertEqual(test_model({'advertised_models': ['a', 'b'], 'warm_models': ['b']}), 'b')
        self.assertIsNone(test_model({'advertised_models': ['a'], 'warm_models': []}))
        # Loaded but not offered.
        self.assertIsNone(test_model({'advertised_models': [], 'warm_models': ['a']}))
        self.assertIsNone(test_model({}))

    # ---- where the key may go ----------------------------------------------------------------

    def test_the_key_goes_only_to_api_darkbloom_dev(self):
        url = urllib.parse.urlsplit(stall_control.API_URL)
        self.assertEqual((url.scheme, url.hostname, url.port), ('https', 'api.darkbloom.dev', None))
        sent = []

        def open_(request, timeout):
            sent.append(request)
            return io.BytesIO(b'{"choices": [{}]}')

        self.assertTrue(self_route('qwen', KEY, opener=SimpleNamespace(open=open_))['ok'])
        self.assertEqual(sent[0].full_url, stall_control.API_URL)
        self.assertEqual(sent[0].get_header('Authorization'), 'Bearer ' + KEY)
        self.assertNotIn(KEY.encode(), sent[0].data)
        # This module sends nothing itself: no network library, no address.
        source = (NATIVE / 'nudge_key.py').read_text()
        imported = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module.split('.')[0])
        self.assertEqual(
            imported,
            {'copy', 'hmac', 'logging', 'pathlib', 're', 'subprocess', 'threading', 'time',
             'uuid', 'urllib', 'stall_control', 'model_combinations'},
        )  # fmt: skip
        self.assertNotIn('http://', source)
        self.assertNotIn('https://', source)


class NudgeKeyHTTPTests(test_remote.RemoteHTTPBase):
    """The routes: Mac only, the window's session cookie and own action header for changes."""

    def setUp(self):
        super().setUp()
        self.c = self.local.RequestHandlerClass.collector
        self.security = FakeSecurity()
        self.c.nudge_key.runner = self.security
        self.write = {'Content-Type': 'application/json', 'X-Bloom-Action': 'nudge-key'}

    def tearDown(self):
        self.local.RequestHandlerClass.session_token = ''
        self.c.close()
        super().tearDown()
        self.c.history.close()

    def body(self, **data):
        return json.dumps({'confirmed': True, **data}).encode()

    def test_the_phone_runs_test_my_mac_but_never_touches_the_key(self):
        # 1.60 (Andrew, Oct 14): Test my Mac works from the owner's phone; saving or removing
        # the key stays on the Mac.
        phone = {**self.headers, **self.write, 'Origin': 'https://' + self.headers['Host']}
        with self.read(self.phone, '/api/nudge-key', self.headers) as response:
            view = json.loads(response.read())
        self.assertIs(view['remote'], True)
        for data in (self.body(action='save', key=KEY), self.body(action='remove')):
            with self.subTest(data=data):
                with self.assertRaises(urllib.error.HTTPError) as refused:
                    self.read(self.phone, '/api/nudge-key', phone, data)
                self.assertEqual(refused.exception.code, 403)
                answer = refused.exception.read()
                self.assertEqual(json.loads(answer)['status'], 'mac_only')
                self.assertNotIn(KEY.encode(), answer)
        self.assertEqual(self.security.items, {})
        test = self.body(action='test', requestId='6f1c1a0e-0000-4000-8000-000000000001')
        # Another Origin, or none, is refused before anything runs.
        for origin in ('https://evil.example', None):
            headers = {**phone, 'Origin': origin} if origin else {
                k: v for k, v in phone.items() if k != 'Origin'
            }
            with self.subTest(origin=origin):
                self.denied(self.phone, '/api/nudge-key', headers, test)
        # With the key saved on the Mac, the phone's test goes out and its result reads back.
        self.read(self.local, '/api/nudge-key', self.write, self.body(action='save', key=KEY))
        stall = self.c.optimizer.stall
        stall.keychain = lambda: stall_control.api_key(self.security)
        stall.route = Mock(return_value={'kind': 'self-route', 'ok': True, 'httpStatus': 200,
                                         'code': 'served'})  # fmt: skip
        stall.local = Mock()
        o = self.c.optimizer
        with o.lock:
            o.live = {'account': 'acct', 'device': 'mac', 'provider': {'online': True}}
            o.raw = {'started_at': 1, 'pid': 2, 'advertised_models': ['m'], 'warm_models': ['m']}
        with self.read(self.phone, '/api/nudge-key', phone, test) as response:
            answer = response.read()
        self.assertIn(json.loads(answer)['test']['state'], ('sending', 'done'))
        self.assertNotIn(KEY.encode(), answer)
        wait_idle(stall)
        with self.read(self.phone, '/api/nudge-key', self.headers) as response:
            self.assertEqual(json.load(response)['test']['result'], 'worked')

    def test_mac_changes_need_the_session_cookie_and_the_action_header(self):
        handler = self.local.RequestHandlerClass
        handler.session_token = SESSION
        cookie = {'Cookie': 'bloom_session=' + SESSION}
        save = self.body(action='save', key=KEY)
        with self.assertRaises(urllib.error.HTTPError) as refused:
            self.read(self.local, '/api/nudge-key', self.write, save)
        self.assertEqual(json.load(refused.exception)['status'], 'session')
        self.denied(self.local, '/api/nudge-key', {**self.write, 'Cookie': 'bloom_session=x'}, save)
        bare = {'Content-Type': 'application/json', **cookie}
        self.denied(self.local, '/api/nudge-key', bare, save)
        other = {**self.write, 'X-Bloom-Action': 'contact', **cookie}
        self.denied(self.local, '/api/nudge-key', other, save)
        self.denied(
            self.local,
            '/api/nudge-key',
            {**self.write, **cookie, 'Origin': 'https://evil.example'},
            save,
        )
        # The status needs the cookie too.
        with self.assertRaises(urllib.error.HTTPError) as unread:
            self.read(self.local, '/api/nudge-key')
        self.assertEqual(unread.exception.code, 403)
        self.assertEqual(self.security.calls, [])
        with self.read(self.local, '/api/nudge-key', {**self.write, **cookie}, save) as response:
            answer = response.read()
        self.assertTrue(json.loads(answer)['saved'])
        self.assertNotIn(KEY.encode(), answer)
        with self.read(self.local, '/api/nudge-key', cookie) as response:
            answer = response.read()
        self.assertEqual(json.loads(answer)['saved'], True)
        self.assertNotIn(KEY.encode(), answer)
        self.assertEqual(stall_control.api_key(self.security), KEY)

    def test_the_menu_bar_s_native_token_stands_in_for_the_cookie_on_this_route_only(self):
        # The app's own Test my Mac (App.swift testMyMac) has no window cookie: its native
        # token opens the status and the test action, nothing else, and nowhere else.
        handler = self.local.RequestHandlerClass
        handler.session_token = SESSION
        self.c.reputation.native_token = 'native-only'
        self.addCleanup(setattr, self.c.reputation, 'native_token', '')
        native = {'X-Bloom-Native': 'native-only'}
        counts = Mock()
        self.c.feature_counts = counts
        with self.read(self.local, '/api/nudge-key', native) as response:
            self.assertEqual(json.load(response)['saved'], False)
        self.denied(self.local, '/api/nudge-key', {'X-Bloom-Native': 'wrong'})
        # A change the route doesn't know is refused in words (400), not as a stranger (403).
        test = self.body(action='test', requestId='6f1c1a0e-0000-4000-8000-000000000002')
        with self.assertRaises(urllib.error.HTTPError) as refused:
            self.read(self.local, '/api/nudge-key', {**self.write, **native}, self.body(action='x'))
        self.assertEqual(refused.exception.code, 400)
        self.assertEqual(json.load(refused.exception)['error'], 'Choose Save, Remove or Test my Mac.')
        counts.record.assert_not_called()
        # A wrong token is a stranger, and the right one opens no other session-gated route.
        self.denied(self.local, '/api/nudge-key', {**self.write, 'X-Bloom-Native': 'x'}, test)
        with self.assertRaises(urllib.error.HTTPError) as other:
            self.read(
                self.local,
                '/api/remote',
                {'Content-Type': 'application/json', 'X-Bloom-Action': 'remote-access', **native},
                b'{"action":"disable"}',
            )
        self.assertEqual(other.exception.code, 403)
        # On the phone the native token adds nothing: the key still can't be saved there.
        with self.assertRaises(urllib.error.HTTPError) as phone_save:
            self.read(
                self.phone,
                '/api/nudge-key',
                {**self.headers, **self.write, **native, 'Origin': 'https://' + self.headers['Host']},
                self.body(action='save', key=KEY),
            )
        self.assertEqual(phone_save.exception.code, 403)
        # An accepted test counts once, as the page's button does.
        stall = self.c.optimizer.stall
        self.read(self.local, '/api/nudge-key', {**self.write, **native}, self.body(action='save', key=KEY))
        route = Mock(return_value={'kind': 'self-route', 'ok': True, 'httpStatus': 200,
                                   'code': 'served'})  # fmt: skip
        stall.keychain = lambda: stall_control.api_key(self.security)
        stall.route, stall.local = route, Mock()
        o = self.c.optimizer
        with o.lock:
            o.live = {'account': 'acct', 'device': 'mac', 'provider': {'online': True}}
            o.raw = {'started_at': 1, 'pid': 2, 'advertised_models': ['m'], 'warm_models': ['m']}
        with self.read(self.local, '/api/nudge-key', {**self.write, **native}, test) as response:
            self.assertIn(json.load(response)['test']['state'], ('sending', 'done'))
        wait_idle(stall)
        counts.record.assert_called_once_with({'action.test_my_mac': 1})
        with self.read(self.local, '/api/nudge-key', native) as response:
            self.assertEqual(json.load(response)['test']['result'], 'worked')

    def test_a_refused_key_is_not_echoed(self):
        bad = KEY[:30] + ' ' + KEY[30:]
        with self.assertRaises(urllib.error.HTTPError) as refused:
            self.read(self.local, '/api/nudge-key', self.write, self.body(action='save', key=bad))
        self.assertEqual(refused.exception.code, 400)
        answer = refused.exception.read()
        self.assertNotIn(KEY[:30].encode(), answer)
        self.assertNotIn(KEY[30:].encode(), answer)
        # Not JSON, or too long: a fixed answer.
        cut = b'{"action": "save", "key": "' + KEY.encode()
        for data in (cut, b'{"k":"' + b'a' * 2000 + b'"}'):
            with self.assertRaises(urllib.error.HTTPError) as invalid:
                self.read(self.local, '/api/nudge-key', self.write, data)
            self.assertEqual(json.load(invalid.exception), {'error': 'Invalid request.'})
        self.assertEqual(self.security.calls, [])

    def test_setup_preview_shows_nothing_and_changes_nothing(self):
        handler = self.local.RequestHandlerClass
        handler.setup_preview = True
        self.addCleanup(setattr, handler, 'setup_preview', False)
        with self.read(self.local, '/api/nudge-key') as response:
            self.assertFalse(json.load(response)['available'])
        self.denied(self.local, '/api/nudge-key', self.write, self.body(action='save', key=KEY))
        self.assertEqual(self.security.calls, [])

    def test_a_test_from_the_window_and_the_collector_s_own_stall(self):
        # The collector's stall control in a temporary home: its stand-ins must replace the real
        # Keychain read, the route and the local engine, or nothing goes out.
        stall = self.c.optimizer.stall
        test = self.body(action='test', requestId='6f1c1a0e-0000-4000-8000-000000000001')
        self.read(self.local, '/api/nudge-key', self.write, self.body(action='save', key=KEY))
        self.denied(self.local, '/api/nudge-key', self.write, test)
        route = Mock(return_value={'kind': 'self-route', 'ok': True, 'httpStatus': 200,
                                   'code': 'served'})  # fmt: skip
        stall.keychain = lambda: stall_control.api_key(self.security)
        stall.route, stall.local = route, Mock()
        o = self.c.optimizer
        with o.lock:
            o.live = {'account': 'acct', 'device': 'mac', 'provider': {'online': True}}
            o.raw = {'started_at': 1, 'pid': 2, 'advertised_models': ['m'], 'warm_models': ['m']}
        with self.read(self.local, '/api/nudge-key', self.write, test) as response:
            self.assertIn(json.load(response)['test']['state'], ('sending', 'done'))
        wait_idle(stall)
        route.assert_called_once_with('m', KEY)
        with self.read(self.local, '/api/nudge-key') as response:
            self.assertEqual(json.load(response)['test']['result'], 'worked')


class NudgeKeyReportTests(unittest.TestCase):
    """Nothing BloomGauge keeps or reports holds the key: the history, diagnostics, problem
    reports, the in-memory warnings and the log."""

    def test_the_key_is_nowhere_but_the_keychain(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        c = Collector(home=tmp.name, data_path=Path(tmp.name) / 'history.sqlite3')
        self.addCleanup(c.history.close)
        self.addCleanup(c.close)
        recent = bloom_log._Recent()
        logging.getLogger('bloom').addHandler(recent)
        self.addCleanup(logging.getLogger('bloom').removeHandler, recent)
        security = FakeSecurity()
        c.nudge_key.runner = security
        stall = c.optimizer.stall
        route = Mock(return_value={'kind': 'self-route', 'ok': False, 'httpStatus': 401,
                                   'code': 'http-401'})  # fmt: skip
        stall.keychain = lambda: stall_control.api_key(security)
        stall.route, stall.local = route, Mock()
        c.account = 'acct'
        with c.optimizer.lock:
            c.optimizer.live = {'account': 'acct', 'device': 'mac', 'provider': {'online': True}}
            c.optimizer.raw = {'started_at': 1, 'pid': 2, 'advertised_models': ['m'],
                               'warm_models': ['m']}  # fmt: skip
        with self.assertLogs('bloom', level='DEBUG') as logs:
            c.nudge_key.action({'action': 'save', 'key': KEY, 'confirmed': True})
            c.nudge_key.runner = FakeSecurity(add=1)
            with self.assertRaises(SaveFailed):
                c.nudge_key.action({'action': 'save', 'key': OTHER, 'confirmed': True})
            c.nudge_key.runner = security
            c.nudge_key.action(
                {'action': 'test', 'requestId': '6f1c1a0e-0000-4000-8000-000000000001',
                 'confirmed': True}  # fmt: skip
            )
            wait_idle(stall)
            logging.getLogger('bloom.test').warning('a line so assertLogs has one')
        route.assert_called_once_with('m', KEY)
        status = c.nudge_key.status()
        self.assertEqual(status['test']['result'], 'rejected')
        kept = [
            json.dumps(status),
            json.dumps(build_report(c, include_earnings=True)),
            json.dumps(c.support_reports.preview(
                {'category': 'manual', 'context': 'help', 'description': '', 'contact': ''})),
            json.dumps(bloom_log.recent_warnings()),
            '\n'.join(logs.output),
            '\n'.join(c.history.db.iterdump()),
            json.dumps(c.usage.status(False)),
        ]  # fmt: skip
        for text in kept:
            self.assertNotIn(KEY, text)
            self.assertNotIn(OTHER, text)
        self.assertIn(USER_TEST_KIND, kept[5])  # the test itself is in the activity log


if __name__ == '__main__':
    unittest.main()
