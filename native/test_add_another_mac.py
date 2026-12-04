"""Add another Mac, phase A: the one-time card's timing and stored choice, its routes, the QR
route, the static link and App.swift's share sheet. Temporary history only; no provider,
network or website traffic."""

import ast
from datetime import datetime
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

import add_another_mac
from add_another_mac import ACTIONS, KEY, LINK, AddAnotherMac
import collector as collector_module
from history import History
from optimizer_store import OptimizerStore
from star_prompt import EARNING_DAYS, KEY as STAR_KEY, StarPrompt
from swift_harness import compile_swift
import test_remote

NATIVE = Path(__file__).resolve().parent
TOKEN = 'a' * 36 + '-' + 'b' * 36
PNG = b'\x89PNG\r\n\x1a\nnot really a QR code'


def noon(day, hour=12):
    """A local time on 2026-09-`day`, so each day is its own local calendar day in any zone."""
    return datetime(2026, 9, day, hour).timestamp()


def block(source, name):
    policy = source.split(f'// BEGIN {name}')[1].split(f'// END {name}.')[0]
    return policy[policy.index('\n') :]


class AddAnotherMacCardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.history = History(Path(self.tmp.name) / 'history.sqlite3')
        self.store = OptimizerStore(self.history)
        self.wall, self.mono = noon(20), 1000.0
        self.c = SimpleNamespace(
            history=self.history,
            account='acct',
            optimizer=SimpleNamespace(
                lock=threading.RLock(),
                live={'account': 'acct', 'device': 'this-mac'},
                store=self.store,
            ),
        )
        self.store.identity('this-mac', 'provider-1')
        self.store.identity('other-mac', 'provider-9')
        self.history.cache('setup-v1', {'completed': True, 'completedAt': noon(1, 8)})
        self.serial = 0
        self.star(closed_on=None)

    def tearDown(self):
        self.history.close()
        self.tmp.cleanup()

    def make(self, **kwargs):
        return AddAnotherMac(self.c, now=lambda: self.wall, monotonic=lambda: self.mono, **kwargs)

    def star(self, closed_on=None, action='dismiss', **kwargs):
        """The GitHub star card, open or closed at `closed_on` (a time)."""
        with self.history.lock:
            self.history.db.execute('DELETE FROM cache WHERE key=?', (STAR_KEY,))
            self.history.db.commit()
        if closed_on is not None:
            self.history.cache(
                STAR_KEY,
                {'schema': 1, 'closed': True, 'closedBy': action, 'closedAt': closed_on},
            )
        self.c.star_prompt = StarPrompt(
            self.c, now=lambda: self.wall, monotonic=lambda: self.mono, **kwargs
        )

    def credit(self, at, provider='provider-1', model='gemma', micro_usd=1200):
        self.serial += 1
        with self.history.lock:
            self.history.db.execute(
                'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                ('acct', self.serial, provider, at, model, micro_usd, 10),
            )
            self.history.db.commit()

    def earned(self, days=(2, 3, 4)):
        for day in days:
            self.credit(noon(day))

    def test_three_separate_earning_days_since_setup_like_the_star_card(self):
        self.star(closed_on=noon(10))
        self.assertEqual(
            self.make().status(),
            {
                'schema': 1,
                'available': True,
                'setupComplete': True,
                'earningDays': 0,
                'waiting': False,
                'closed': False,
            },
        )
        self.credit(noon(2, 9))
        self.credit(noon(2, 15))  # the same day twice
        self.credit(noon(1, 7))  # before setup finished
        self.credit(noon(3), model='base_reward')  # account-wide
        self.credit(noon(5), provider='provider-9')  # another Mac
        self.credit(noon(6), micro_usd=0)
        self.assertEqual(self.make().status()['earningDays'], 1)
        self.credit(noon(7))
        self.credit(noon(8))
        self.assertEqual(self.make().status()['earningDays'], EARNING_DAYS)
        self.assertEqual(EARNING_DAYS, 3)
        for day in (11, 12):
            self.credit(noon(day))
        self.assertEqual(self.make().status()['earningDays'], EARNING_DAYS)  # capped
        # Nothing counts until setup finishes, or without this Mac's verified identity.
        self.history.cache('setup-v1', {'completed': False, 'completedAt': None})
        self.assertEqual(self.make().status()['setupComplete'], False)
        self.assertEqual(self.make().status()['earningDays'], 0)
        self.history.cache('setup-v1', {'completed': True, 'completedAt': noon(1, 8)})
        self.c.optimizer.live = {'account': 'old-account', 'device': 'this-mac'}
        self.assertEqual(self.make().status()['earningDays'], 0)

    def test_never_on_the_star_cards_day(self):
        self.earned()
        # The star card is open: it is ahead in line, on any day this card could show.
        self.assertTrue(self.make().status()['waiting'])
        for action in ('star', 'dismiss'):
            with self.subTest(action=action):
                # Closed this morning: the rest of today is still the star card's.
                self.star(closed_on=noon(20, 9), action=action)
                self.wall = noon(20, 23)
                self.assertTrue(self.make().status()['waiting'])
                # From midnight on, it is this card's turn.
                self.wall = noon(21, 0)
                self.assertFalse(self.make().status()['waiting'])
                self.wall = noon(25)
                self.assertFalse(self.make().status()['waiting'])
        # Closed on an earlier day (from About, before the third earning day): no wait.
        self.star(closed_on=noon(3), action='star')
        self.wall = noon(20)
        self.assertFalse(self.make().status()['waiting'])

    def test_a_star_card_that_never_shows_again_is_not_waited_for(self):
        self.earned()
        # Its saved choice is unreadable: it stays away for good, so this card doesn't wait.
        self.history.cache(STAR_KEY, {'schema': 2})
        self.c.star_prompt = StarPrompt(self.c, now=lambda: self.wall)
        self.assertFalse(self.c.star_prompt.status()['available'])
        self.assertFalse(self.make().status()['waiting'])
        self.c.star_prompt = StarPrompt(self.c, enabled=False)
        self.assertFalse(self.make().status()['waiting'])
        del self.c.star_prompt
        self.assertFalse(self.make().status()['waiting'])

    def test_add_or_not_now_closes_it_for_good_across_restarts(self):
        self.earned()
        self.star(closed_on=noon(10))
        for action in ACTIONS:
            with self.subTest(action=action):
                with self.history.lock:
                    self.history.db.execute('DELETE FROM cache WHERE key=?', (KEY,))
                    self.history.db.commit()
                card = self.make()
                self.assertFalse(card.status()['closed'])
                self.assertTrue(card.action({'action': action})['closed'])
                self.assertEqual(
                    self.history.cache(KEY),
                    {'schema': 1, 'closed': True, 'closedBy': action, 'closedAt': self.wall},
                )
                # A new launch reads the same choice; nothing reopens it.
                restarted = self.make()
                self.assertEqual(
                    restarted.status(),
                    {
                        'schema': 1,
                        'available': True,
                        'setupComplete': True,
                        'earningDays': 0,
                        'waiting': False,
                        'closed': True,
                    },
                )
                other = 'dismiss' if action == 'add' else 'add'
                restarted.action({'action': other})
                self.assertEqual(self.history.cache(KEY)['closedBy'], action)  # first one kept
        self.assertEqual(ACTIONS, ('add', 'dismiss'))

    def test_strict_payload_preview_and_off(self):
        card = self.make()
        for data in (
            {},
            {'action': 'open'},
            {'action': 'add', 'extra': 1},
            {'action': ['add']},
            {'action': 'add', 'link': 'https://example.com'},
            ['add'],
            'add',
            None,
        ):
            with self.assertRaises(ValueError):
                card.action(data)
        with self.assertRaises(PermissionError):
            card.action({'action': 'add'}, preview=True)
        quiet = {
            'schema': 1,
            'available': False,
            'setupComplete': False,
            'earningDays': 0,
            'waiting': False,
            'closed': True,
        }
        self.assertEqual(card.status(preview=True), quiet)
        off = self.make(enabled=False)
        self.assertEqual(off.status(), quiet)
        with self.assertRaises(PermissionError):
            off.action({'action': 'dismiss'})
        self.assertIsNone(self.history.cache(KEY))

    def test_a_bad_saved_choice_is_kept_and_the_card_stays_away(self):
        for saved in (
            {'schema': 2},
            {'schema': 1, 'closed': False, 'closedBy': 'add', 'closedAt': None},
            {'schema': 1, 'closed': True, 'closedBy': None, 'closedAt': 1.0},
            {'schema': 1, 'closed': True, 'closedBy': 'star', 'closedAt': 1.0},
            {'schema': 1, 'closed': 'no', 'closedBy': None, 'closedAt': None},
        ):
            with self.subTest(saved=saved):
                self.history.cache(KEY, saved)
                card = self.make()
                self.assertFalse(card.status()['available'])
                self.assertTrue(card.status()['closed'])
                with self.assertRaises(RuntimeError):
                    card.action({'action': 'dismiss'})
                self.assertEqual(self.history.cache(KEY), saved)

    def test_a_failed_read_hides_the_card_instead_of_failing_the_request(self):
        card = self.make()
        self.c.optimizer.store = None  # the query raises
        self.assertFalse(card.status()['available'])


class StaticLinkTests(unittest.TestCase):
    """One link everywhere: the website's download section, with nothing added to it."""

    def test_the_link_is_exactly_the_static_download_link(self):
        self.assertEqual(LINK, 'https://bloomgauge.io/#release')
        swift = (NATIVE / 'App.swift').read_text()
        self.assertIn('let bloomAddAnotherMacLink="https://bloomgauge.io/#release"\n', swift)
        web = (NATIVE.parent / 'lib/add-another-mac.ts').read_text()
        self.assertIn("export const addAnotherMacLink = 'https://bloomgauge.io/#release';", web)

    def test_the_qr_code_gets_only_the_link(self):
        run = SimpleNamespace(stdout=PNG)
        with patch('add_another_mac.subprocess.run', return_value=run) as call:
            self.assertEqual(add_another_mac.qr_png('/bundle/qr'), PNG)
        call.assert_called_once_with(
            ['/bundle/qr', 'https://bloomgauge.io/#release'],
            capture_output=True,
            timeout=5,
            check=True,
        )

    def test_no_network_code(self):
        """Local only: the module imports no network library and names no other address."""
        source = (NATIVE / 'add_another_mac.py').read_text()
        imported = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module.split('.')[0])
        self.assertEqual(
            imported, {'math', 'subprocess', 'threading', 'time', 'one_time_cards', 'star_prompt'}
        )
        self.assertEqual(
            [line for line in source.splitlines() if 'http' in line],
            ["LINK = 'https://bloomgauge.io/#release'"],
        )


class AddAnotherMacHTTPTests(test_remote.RemoteHTTPBase):
    def setUp(self):
        super().setUp()
        self.c = self.local.RequestHandlerClass.collector
        self.write = {'Content-Type': 'application/json', 'X-Bloom-Action': 'add-another-mac'}
        self.body = json.dumps({'action': 'dismiss'}).encode()

    def tearDown(self):
        self.local.RequestHandlerClass.session_token = ''
        self.c.close()
        super().tearDown()
        self.c.history.close()

    def status(self, server, headers=None):
        with self.read(server, '/api/add-another-mac', headers) as response:
            return json.load(response)

    def test_post_needs_the_session_cookie_and_its_own_action_header(self):
        self.local.RequestHandlerClass.session_token = TOKEN
        cookie = {'Cookie': 'bloom_session=' + TOKEN}
        with self.assertRaises(urllib.error.HTTPError) as refused:
            self.read(self.local, '/api/add-another-mac', self.write, self.body)
        self.assertEqual(refused.exception.code, 403)
        self.assertEqual(json.load(refused.exception)['status'], 'session')
        self.denied(
            self.local,
            '/api/add-another-mac',
            {**self.write, 'Cookie': 'bloom_session=wrong'},
            self.body,
        )
        self.denied(
            self.local,
            '/api/add-another-mac',
            {'Content-Type': 'application/json', **cookie},
            self.body,
        )
        self.denied(
            self.local,
            '/api/add-another-mac',
            {**self.write, 'X-Bloom-Action': 'star-prompt', **cookie},
            self.body,
        )
        self.assertFalse(self.status(self.local)['closed'])  # reads stay open
        for bad in (b'{"action":"open"}', b'[]', b'{', b'{"action":"add","x":' + b'1' * 64 + b'}'):
            with self.assertRaises(urllib.error.HTTPError) as invalid:
                self.read(self.local, '/api/add-another-mac', {**self.write, **cookie}, bad)
            self.assertEqual(invalid.exception.code, 400)
        self.assertFalse(self.status(self.local)['closed'])
        with self.read(
            self.local, '/api/add-another-mac', {**self.write, **cookie}, self.body
        ) as response:
            self.assertTrue(json.load(response)['closed'])
        self.assertEqual(self.c.history.cache(KEY)['closedBy'], 'dismiss')
        # The star card's choice is its own.
        self.assertIsNone(self.c.history.cache(STAR_KEY))

    def test_mac_and_phone_share_the_choice(self):
        self.assertFalse(self.status(self.local)['closed'])
        self.assertFalse(self.status(self.phone, self.headers)['closed'])
        self.denied(self.phone, '/api/add-another-mac', {**self.headers, **self.write}, self.body)
        phone = {**self.headers, **self.write, 'Origin': 'https://' + self.headers['Host']}
        add = json.dumps({'action': 'add'}).encode()
        with self.read(self.phone, '/api/add-another-mac', phone, add) as response:
            self.assertTrue(json.load(response)['closed'])
        self.assertTrue(self.status(self.local)['closed'])
        self.assertEqual(self.c.history.cache(KEY)['closedBy'], 'add')

    def test_setup_preview_refuses_changes_and_shows_nothing(self):
        handler = self.local.RequestHandlerClass
        handler.setup_preview = True
        self.addCleanup(setattr, handler, 'setup_preview', False)
        self.assertEqual(
            self.status(self.local),
            {
                'schema': 1,
                'available': False,
                'setupComplete': False,
                'earningDays': 0,
                'waiting': False,
                'closed': True,
            },
        )
        self.denied(self.local, '/api/add-another-mac', self.write, self.body)
        self.assertIsNone(self.c.history.cache(KEY))

    def test_qr_code_of_the_static_link_on_the_mac_only(self):
        calls = []

        def fake(args, **kwargs):
            calls.append(args)
            return SimpleNamespace(stdout=PNG)

        with patch('add_another_mac.subprocess.run', side_effect=fake):
            # Nothing in the request goes into the code.
            for path in (
                '/api/add-another-mac/qr.png',
                '/api/add-another-mac/qr.png?url=https://evil.example/',
            ):
                with self.read(self.local, path) as response:
                    self.assertEqual(response.headers['Content-Type'], 'image/png')
                    self.assertEqual(response.headers['Cache-Control'], 'no-store')
                    self.assertEqual(response.read(), PNG)
            # The phone is what scans it: no code there.
            with self.assertRaises(urllib.error.HTTPError) as phone:
                self.read(self.phone, '/api/add-another-mac/qr.png', self.headers)
            self.assertEqual(phone.exception.code, 404)
        helper = str(collector_module.ROOT / 'qr')
        self.assertEqual(calls, [[helper, LINK], [helper, LINK]])
        with patch(
            'add_another_mac.subprocess.run',
            side_effect=subprocess.CalledProcessError(1, 'qr'),
        ):
            with self.assertRaises(urllib.error.HTTPError) as failed:
                self.read(self.local, '/api/add-another-mac/qr.png')
            self.assertEqual(failed.exception.code, 503)


@unittest.skipUnless(shutil.which('swiftc'), 'Swift compiler required')
class ShareSheetPolicyTests(unittest.TestCase):
    def test_commands_are_exact_and_the_sheet_opens_beside_the_button(self):
        harness = """
let ok = BloomShareCommand(["action": "add-another-mac", "x": 120, "y": 340.5, "width": 96, "height": 44])
precondition(ok?.x == 120 && ok?.y == 340.5 && ok?.width == 96 && ok?.height == 44)
precondition(BloomShareCommand(["action": "add-another-mac", "x": -12, "y": 0, "width": 0, "height": 0]) != nil)
let rejected: [Any] = [
    ["action": "add-another-mac", "x": 1, "y": 2, "width": 3],
    ["action": "add-another-mac", "x": 1, "y": 2, "width": 3, "height": 4, "url": "https://evil.test"],
    ["action": "add-another-mac", "x": 1, "y": 2, "width": 3, "height": 4, "text": "hello"],
    ["action": "share", "x": 1, "y": 2, "width": 3, "height": 4],
    ["action": "https://evil.test", "x": 1, "y": 2, "width": 3, "height": 4],
    ["x": 1, "y": 2, "width": 3, "height": 4],
    ["action": "add-another-mac", "x": "1", "y": 2, "width": 3, "height": 4],
    ["action": "add-another-mac", "x": true, "y": 2, "width": 3, "height": 4],
    ["action": "add-another-mac", "x": Double.nan, "y": 2, "width": 3, "height": 4],
    ["action": "add-another-mac", "x": 1, "y": Double.infinity, "width": 3, "height": 4],
    ["action": "add-another-mac", "x": 1, "y": 2, "width": 3, "height": 1e9],
    ["action": "add-another-mac", "x": 1, "y": 2, "width": -3, "height": 4],
    "add-another-mac",
    ["add-another-mac"],
]
for body in rejected { precondition(BloomShareCommand(body) == nil) }
precondition(bloomAddAnotherMacLink == "https://bloomgauge.io/#release")
precondition(URL(string: bloomAddAnotherMacLink)?.query == nil)
let bounds = CGRect(x: 0, y: 0, width: 1000, height: 800)
let button = BloomShareCommand(["action": "add-another-mac", "x": 100, "y": 200, "width": 80, "height": 40])!
precondition(bloomShareAnchor(button, zoom: 1, bounds: bounds, flipped: true) == CGRect(x: 100, y: 200, width: 80, height: 40))
precondition(bloomShareAnchor(button, zoom: 1.5, bounds: bounds, flipped: true) == CGRect(x: 150, y: 300, width: 120, height: 60))
// An unflipped view counts up from the bottom.
precondition(bloomShareAnchor(button, zoom: 1, bounds: bounds, flipped: false) == CGRect(x: 100, y: 560, width: 80, height: 40))
precondition(bloomShareAnchor(button, zoom: .nan, bounds: bounds, flipped: true) == CGRect(x: 100, y: 200, width: 80, height: 40))
// Partly outside: kept inside the view. Outside: the top middle.
let edge = BloomShareCommand(["action": "add-another-mac", "x": 960, "y": -10, "width": 80, "height": 40])!
precondition(bloomShareAnchor(edge, zoom: 1, bounds: bounds, flipped: true) == CGRect(x: 960, y: 0, width: 40, height: 30))
let away = BloomShareCommand(["action": "add-another-mac", "x": 5000, "y": 5000, "width": 80, "height": 40])!
precondition(bloomShareAnchor(away, zoom: 1, bounds: bounds, flipped: true) == CGRect(x: 499.5, y: 0, width: 1, height: 1))
precondition(bloomShareAnchor(away, zoom: 1, bounds: bounds, flipped: false) == CGRect(x: 499.5, y: 799, width: 1, height: 1))
print("Share link policy passed")
"""
        source = (NATIVE / 'App.swift').read_text()
        exe = compile_swift(
            'import Foundation\nimport CoreGraphics\n' + block(source, 'share link policy') + harness
        )
        result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)


class ShareSheetSourceTests(unittest.TestCase):
    def test_the_bridge_accepts_only_the_local_dashboard_and_shares_only_its_own_link(self):
        source = (NATIVE / 'App.swift').read_text()
        self.assertIn('add(self,name:"bloomShare")', source)
        handler = source.split('if message.name=="bloomShare" {')[1].split('return\n        }')[0]
        for check in (
            'message.webView === webView',
            'message.frameInfo.isMainFrame',
            'url.scheme=="http"',
            'url.host=="127.0.0.1"',
            'url.port==localURL?.port',
            'BloomShareCommand(message.body)',
            'shareAddAnotherMacLink(command)',
        ):
            self.assertIn(check, handler)
        share = source.split('func shareAddAnotherMacLink(_ command:BloomShareCommand){')[1].split(
            '\n    }\n'
        )[0]
        self.assertIn('guard let link=URL(string:bloomAddAnotherMacLink)', share)
        self.assertIn('NSSharingServicePicker(items:[link])', share)
        self.assertIn('picker.show(relativeTo:anchor,of:webView', share)
        # The command says only where the button is; nothing else reaches the share sheet.
        self.assertNotIn('message', share)
        self.assertEqual(source.count('NSSharingServicePicker('), 1)


@unittest.skipUnless(shutil.which('swiftc'), 'Swift compiler required')
class QRHelperTests(unittest.TestCase):
    def test_the_bundled_helper_encodes_exactly_the_link(self):
        """native/qr.swift, as bundled, then read back with Core Image's QR detector."""
        helper = compile_swift((NATIVE / 'qr.swift').read_text())
        reader = compile_swift(
            """
import AppKit
import CoreImage
let data = FileHandle.standardInput.readDataToEndOfFile()
guard let image = CIImage(data: data),
      let detector = CIDetector(ofType: CIDetectorTypeQRCode, context: nil,
                                options: [CIDetectorAccuracy: CIDetectorAccuracyHigh]) else { exit(2) }
let codes = detector.features(in: image).compactMap { ($0 as? CIQRCodeFeature)?.messageString }
print(codes.joined(separator: "\\n"), terminator: "")
"""
        )
        png = add_another_mac.qr_png(helper, timeout=20)
        self.assertTrue(png.startswith(b'\x89PNG'))
        read = subprocess.run([str(reader)], input=png, capture_output=True, timeout=20)
        self.assertEqual(read.returncode, 0, read.stderr)
        self.assertEqual(read.stdout.decode(), 'https://bloomgauge.io/#release')


if __name__ == '__main__':
    unittest.main()
