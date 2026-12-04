"""Setup as separate flows (lib/setup-flow.ts; work/onboarding-2026-09-30/SPEC-TWO-FLOWS.md).

Flow A, an existing provider: the one press completes BloomGauge's setup and changes nothing
in Darkbloom (provider.toml, the launch agent, the model folder, no command run). Step 0's
"Move and reopen" (App.swift moveToApplications): the plan is safe before anything is copied.
"""

import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from cache_permission import cache_permission
from collector import Collector, Handler, ThreadingHTTPServer
from darkbloom_setup import LABEL
from history import History
from setup import FLOWS, Setup
from setup_manager import KEY as MANAGER_KEY
from swift_harness import compile_swift

APP = pathlib.Path(__file__).with_name('App.swift').read_text()


class CompleteFlowTests(unittest.TestCase):
    def test_the_flow_is_optional_and_recorded(self):
        h = History(':memory:')
        s = Setup(h, pathlib.Path('/nonexistent'))
        state = s.complete({'action': 'complete', 'understood': True, 'flow': 'existing'})
        self.assertTrue(state['completed'])
        self.assertEqual(h.cache('setup-v1')['flow'], 'existing')
        h.close()
        h = History(':memory:')
        s = Setup(h, pathlib.Path('/nonexistent'))
        state = s.complete({'action': 'complete', 'understood': True, 'manager': True})
        self.assertNotIn('flow', state)  # an older page
        h.close()

    def test_only_the_three_flows(self):
        self.assertEqual(FLOWS, ('existing', 'new', 'viewer'))
        h = History(':memory:')
        s = Setup(h, pathlib.Path('/nonexistent'))
        for flow in ('chooser', '', None, 1, 'EXISTING'):
            with self.assertRaises(ValueError):
                s.complete({'action': 'complete', 'understood': True, 'flow': flow})
        self.assertFalse(h.cache('setup-v1')['completed'])
        h.close()


def tree_digest(root):
    """Every file under root: path -> (sha256, mode, mtime_ns)."""
    out = {}
    for path in sorted(pathlib.Path(root).rglob('*')):
        if path.is_file() or path.is_symlink():
            stat = path.lstat()
            data = path.read_bytes() if path.is_file() else os.readlink(path).encode()
            out[str(path.relative_to(root))] = (
                hashlib.sha256(data).hexdigest(),
                stat.st_mode,
                stat.st_mtime_ns,
            )
    return out


class ExistingProviderNoChangeTests(unittest.TestCase):
    """A Mac with Darkbloom: flow A's press over the real route, with a real home folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name).resolve()
        self.home = self.root / 'home'
        darkbloom = self.home / '.darkbloom'
        (darkbloom / 'bin').mkdir(parents=True)
        command = darkbloom / 'bin/darkbloom'
        command.write_text('#!/bin/sh\necho never run\n')
        command.chmod(0o755)
        (darkbloom / 'provider.toml').write_text(
            '[backend]\nenabled_models = ["gemma-4-26b-qat-4bit"]\nmax_model_slots = 1\n'
        )
        (darkbloom / 'auth_token').write_text('token')
        (darkbloom / 'models/gemma-4-26b-qat-4bit').mkdir(parents=True)
        (darkbloom / 'models/gemma-4-26b-qat-4bit/weights.bin').write_bytes(b'\x00' * 64)
        agents = self.home / 'Library/LaunchAgents'
        agents.mkdir(parents=True)
        (agents / (LABEL + '.plist')).write_text('<plist><dict><key>Label</key></dict></plist>')
        (self.root / 'index.html').write_text('private dashboard')
        permission = patch(
            'manual_selection.cache_permission',
            lambda runner: cache_permission(Mock(return_value=Mock(returncode=1, stdout=''))),
        )
        permission.start()
        self.addCleanup(permission.stop)

        class LocalHandler(Handler):
            pass

        LocalHandler.collector = Collector(self.home)
        LocalHandler.collector.collect(time.time())
        LocalHandler.static_root = self.root
        LocalHandler.remote = None
        LocalHandler.dev = False
        self.collector = LocalHandler.collector
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), LocalHandler)
        threading.Thread(
            target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True
        ).start()
        # Let the collector settle before the digest, so only the press is measured.
        time.sleep(0.2)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def request(self, path, body=None, headers=None):
        import urllib.request

        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            f'http://127.0.0.1:{self.server.server_port}{path}', data=data, headers=headers or {}
        )
        with urllib.request.urlopen(request) as response:
            return json.load(response)

    def test_the_press_changes_nothing_in_darkbloom(self):
        status = self.request('/api/setup')
        self.assertFalse(status['completed'])
        self.assertTrue(status['providerInstalled'])  # the routing table's input: flow A
        self.assertIn('providerModel', status)
        before = tree_digest(self.home)
        self.assertIn('.darkbloom/provider.toml', before)
        self.assertIn('Library/LaunchAgents/' + LABEL + '.plist', before)
        headers = {'Content-Type': 'application/json', 'X-Bloom-Action': 'setup'}
        body = {'action': 'complete', 'understood': True, 'manager': False, 'flow': 'existing'}
        never = Mock(side_effect=AssertionError('flow A ran a command'))
        with patch('subprocess.run', never), patch('subprocess.Popen', never), patch(
            'subprocess.check_output', never
        ):
            reply = self.request('/api/setup', body, headers)
            time.sleep(0.3)  # anything the press queued for a worker would run by now
        self.assertTrue(reply['completed'])
        self.assertEqual(reply['flow'], 'existing')
        never.assert_not_called()
        self.assertEqual(tree_digest(self.home), before)
        # Manager off: the saved choice is "declined" (setup_manager.py), never pending.
        self.assertEqual(self.collector.history.cache(MANAGER_KEY)['status'], 'declined')
        # No in-app setup consent was recorded: nothing for the setup worker to do.
        darkbloom_setup = getattr(self.collector, 'darkbloom_setup', None)
        if darkbloom_setup is not None:
            with darkbloom_setup.lock:
                self.assertIsNone(darkbloom_setup.memory.get('consent'))


@unittest.skipUnless(shutil.which('swiftc'), 'Swift compiler required')
class MoveToApplicationsPlanTests(unittest.TestCase):
    def test_the_plan_is_safe_before_anything_is_copied(self):
        block = APP.split('// BEGIN move to applications')[1].split('// END move to applications.')[0]
        block = block[block.index('\n') :]
        harness = r'''
let home = "/Users/me"
// From the disk image into /Applications when it is writable.
let plan = bloomMovePlan(source: "/Volumes/BloomGauge/BloomGauge.app", home: home, canWrite: { $0 == "/Applications" })
precondition(plan?.destination == "/Applications/BloomGauge.app" && plan?.folder == "/Applications")
// Else into ~/Applications.
let user = bloomMovePlan(source: "/Users/me/Downloads/BloomGauge.app", home: home, canWrite: { $0 == home + "/Applications" })
precondition(user?.destination == "/Users/me/Applications/BloomGauge.app")
// Neither writable: no plan (the screen says to drag it in Finder).
precondition(bloomMovePlan(source: "/Volumes/BloomGauge/BloomGauge.app", home: home, canWrite: { _ in false }) == nil)
// Already in an Applications folder, not a .app, an empty name, or no home: no plan.
for source in ["/Applications/BloomGauge.app", "/Users/me/Applications/BloomGauge.app", "/Volumes/BloomGauge/BloomGauge", "/Volumes/BloomGauge/.app", "/Volumes/x/BloomGauge.app/Contents/MacOS/BloomGauge"] {
    precondition(bloomMovePlan(source: source, home: home, canWrite: { _ in true }) == nil, source)
}
precondition(bloomMovePlan(source: "/Volumes/BloomGauge/BloomGauge.app", home: "", canWrite: { _ in true }) == nil)
// A test build keeps its own name.
precondition(bloomMovePlan(source: "/Volumes/x/BloomGauge Test.app", home: home, canWrite: { _ in true })?.destination == "/Applications/BloomGauge Test.app")
// Safety: the destination is a .app directly inside an Applications folder, never the source or around it.
precondition(bloomMoveIsSafe(source: "/Volumes/x/BloomGauge.app", destination: "/Applications/BloomGauge.app"))
precondition(!bloomMoveIsSafe(source: "/Applications/BloomGauge.app", destination: "/Applications/BloomGauge.app"))
precondition(!bloomMoveIsSafe(source: "/Volumes/x/BloomGauge.app", destination: "/Applications/Utilities/BloomGauge.app"))
precondition(!bloomMoveIsSafe(source: "/Volumes/x/BloomGauge.app", destination: "/Applications/.app"))
precondition(!bloomMoveIsSafe(source: "/Volumes/x/BloomGauge.app", destination: "/Applications/BloomGauge"))
precondition(!bloomMoveIsSafe(source: "/Volumes/x", destination: "/Volumes/x/BloomGauge.app"))
precondition(!bloomMoveIsSafe(source: "/Applications/BloomGauge.app/Contents/x.app", destination: "/Applications/BloomGauge.app"))
// Only a mounted image under /Volumes is ever detached.
precondition(bloomEjectableVolume("/Volumes/BloomGauge") == "/Volumes/BloomGauge")
for bad in ["/", "/Volumes", "/Volumes/", "/Volumes/Macintosh HD/Users", "/Users/me", "", nil] as [String?] { precondition(bloomEjectableVolume(bad) == nil) }
// The helper: the paths are arguments, never part of the script.
let args = bloomReopenArguments(pid: 123, destination: "/Applications/Blo om\"; rm -rf ~.app", volume: "/Volumes/x")
precondition(args[0] == "-c" && args[2] == "bloom-reopen" && args[3] == "123" && args[4] == "/Applications/Blo om\"; rm -rf ~.app" && args[5] == "/Volumes/x")
precondition(!args[1].contains("Applications") && !args[1].contains("rm ") && args[1].contains("/usr/bin/open \"$2\"") && !args[1].contains("open -n") && args[1].contains("hdiutil detach \"$3\"") && args[1].contains("kill -0 \"$1\""))
// Still running after the wait (a refused or slow quit): nothing opens, so never a second copy.
precondition(args[1].contains("if kill -0 \"$1\" 2>/dev/null; then exit 0; fi; /usr/bin/open"))
precondition(bloomReopenArguments(pid: 1, destination: "/Applications/B.app", volume: nil)[5] == "")
// Restart BloomGauge (1.60): the same rules; the bundle is an argument; a refused quit opens nothing.
let again = bloomRelaunchArguments(pid: 77, bundle: "/Applications/Blo om\"; rm -rf ~.app")
precondition(again.count == 5 && again[0] == "-c" && again[2] == "bloom-relaunch" && again[3] == "77" && again[4] == "/Applications/Blo om\"; rm -rf ~.app")
precondition(!again[1].contains("Applications") && !again[1].contains("rm ") && !again[1].contains("open -n") && again[1].contains("/usr/bin/open \"$2\"") && again[1].contains("-lt 180"))
precondition(again[1].contains("if kill -0 \"$1\" 2>/dev/null; then exit 0; fi; sleep 1; /usr/bin/open"))
print("Move plan passed")
'''
        exe = compile_swift('import Foundation\n' + block + harness)
        result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)


class MoveToApplicationsSourceTests(unittest.TestCase):
    def test_earnings_page_opens_in_the_browser(self):
        self.assertIn('"/guide","/earnings"].contains(url.path)', APP)

    def test_the_move_guards_every_path_and_never_deletes(self):
        move = APP.split('func moveToApplications()->Bool{')[1].split('\n    }\n')[0]
        self.assertIn('guard !setupPreview,appLocation != .applications', move)
        self.assertIn('bloomMovePlan(source:source,home:NSHomeDirectory()', move)
        # A copy in the way goes to the Trash (never removeItem, never rm), and only the planned one.
        self.assertIn('files.trashItem(at:destination', move)
        self.assertNotIn('removeItem', move)
        self.assertNotIn('rm ', move)
        self.assertIn('files.copyItem(at:URL(fileURLWithPath:source),to:destination)', move)
        self.assertIn('bloomReopenArguments(pid:ProcessInfo.processInfo.processIdentifier', move)
        # The copy loses the download's quarantine flag (else macOS translocates it again), from
        # the bundle path only, after a successful copy.
        self.assertIn('removexattr(plan.destination,"com.apple.quarantine",0)', move)
        self.assertLess(move.index('files.copyItem('), move.index('removexattr('))
        # A translocated app whose copy is in Applications already: the Finder steps, no loop.
        self.assertIn('if appLocation == .temporary {showLocationNotice();return false}', move)
        # ~/Applications is made (that exact path) for an account without a writable /Applications.
        self.assertIn('createDirectory(atPath:userApplications,withIntermediateDirectories:false)', move)
        self.assertIn('let userApplications=NSHomeDirectory()+"/Applications"', move)
        self.assertIn('helper.executableURL=URL(fileURLWithPath:"/bin/sh")', move)
        self.assertIn('NSApp.terminate(nil)', move)
        # The bridge: one more exact action, answered with `moved`.
        self.assertIn('["status","software-update","finish","move-to-applications","watch","stop-watching"].contains(action)', APP)
        self.assertIn('if command.action=="move-to-applications" {moved=moveToApplications()}', APP)
        self.assertIn('"moved":moved,"watching":watching]', APP)


@unittest.skipUnless(shutil.which('swiftc'), 'Swift compiler required')
class WatchHomePolicyTests(unittest.TestCase):
    def test_only_an_exact_private_dashboard_and_a_plain_name(self):
        peer = APP.split('// BEGIN peer dashboard policy')[1].split('// END peer dashboard policy.')[0]
        peer = peer[peer.index('\n') :]
        block = APP.split('// BEGIN watch home policy')[1].split('// END watch home policy.')[0]
        block = block[block.index('\n') :]
        harness = r'''
let home = bloomWatchHome(url: "https://studio.test.ts.net:8443", name: "  Studio Mac ")
precondition(home?.url.absoluteString == "https://studio.test.ts.net:8443/?screen=overview" && home?.name == "Studio Mac")
precondition(bloomWatchHome(url: "https://studio.test.ts.net:8443/", name: "S")?.url.absoluteString == "https://studio.test.ts.net:8443/?screen=overview")
// Phone access's other ports: 443 (with or without the port), 10000, a custom one.
for url in ["https://studio.test.ts.net", "https://studio.test.ts.net:443", "https://studio.test.ts.net:10000", "https://studio.test.ts.net:12345/"] {
    precondition(bloomWatchHome(url: url, name: "S") != nil, url)
}
precondition(bloomWatchHome(url: "https://studio.test.ts.net:10000", name: "S")?.url.absoluteString == "https://studio.test.ts.net:10000/?screen=overview")
for url in ["http://studio.test.ts.net:8443", "https://studio.test.ts.net:80", "https://studio.test.ts.net:5252", "https://studio.test.ts.net:1023", "https://user@studio.test.ts.net:8443", "https://studio.test.ts.net:8443/api", "https://studio.test.ts.net:8443/?x=1", "https://127.0.0.1:8443", "https://studio.test.ts.net.evil.com:8443", "", "not a url", String(repeating: "a", count: 230)] {
    precondition(bloomWatchHome(url: url, name: "Studio") == nil, url)
}
for name in ["", "   ", String(repeating: "n", count: 49), "bad\u{0007}name", "two\nlines"] { precondition(bloomWatchHome(url: "https://studio.test.ts.net:8443", name: name) == nil) }
precondition(bloomWatchHeader("Studio Mac") == "Watching Studio Mac" && bloomWatchChangeTitle == "Change" && watchHomeDefaultsKey == "BloomWatchHome")
precondition(bloomWatchUnreachable("Studio Mac") == "Can’t reach Studio Mac. Keep it awake and on Tailscale.")
// That Mac's page stays on its own origin.
precondition(bloomPeerNavigationAllowed(URL(string: "https://studio.test.ts.net:8443/?screen=charts")!, host: "studio.test.ts.net", port: 8443))
for text in ["https://other.test.ts.net:8443/", "http://studio.test.ts.net:8443/", "https://studio.test.ts.net/", "https://studio.test.ts.net:10000/", "https://user@studio.test.ts.net:8443/", "https://bloomgauge.io/support"] {
    precondition(!bloomPeerNavigationAllowed(URL(string: text)!, host: "studio.test.ts.net", port: 8443), text)
}
precondition(!bloomPeerNavigationAllowed(URL(string: "https://studio.test.ts.net:8443/")!, host: "", port: 8443))
precondition(!bloomPeerNavigationAllowed(URL(string: "https://studio.test.ts.net:8443/")!, host: "studio.test.ts.net", port: nil))
// On 443 the page's own links drop the port; any other port on that Mac is still elsewhere.
let home443 = bloomWatchHome(url: "https://studio.test.ts.net:443", name: "S")!.url
precondition(bloomPeerPort(home443) == 443)
for text in ["https://studio.test.ts.net/?screen=charts", "https://studio.test.ts.net:443/"] {
    precondition(bloomPeerNavigationAllowed(URL(string: text)!, host: "studio.test.ts.net", port: bloomPeerPort(home443)), text)
}
for text in ["https://studio.test.ts.net:8443/", "https://studio.test.ts.net:4443/"] {
    precondition(!bloomPeerNavigationAllowed(URL(string: text)!, host: "studio.test.ts.net", port: 443), text)
}
precondition(bloomPeerNavigationAllowed(URL(string: "https://studio.test.ts.net:10000/x")!, host: "studio.test.ts.net", port: 10000))
print("Watch home policy passed")
'''
        exe = compile_swift('import Foundation\n' + peer + block + harness)
        result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)


class WatchHomeSourceTests(unittest.TestCase):
    def test_the_other_macs_page_is_boxed_in_and_home_is_checked_again(self):
        start = APP.split('func startWatching(url:String,name:String,remember:Bool)->Bool{')[1].split('\n    }\n')[0]
        self.assertIn('guard !setupPreview,let home=bloomWatchHome(url:url,name:name)', start)
        self.assertIn('view.navigationDelegate=navigation', start)
        self.assertIn(
            'BloomPeerNavigation(host:home.url.host ?? "",port:bloomPeerPort(home.url),unreachable:unreachable)',
            start,
        )
        self.assertIn('view.load(URLRequest(url:home.url))', start)
        self.assertIn('if remember {UserDefaults.standard.set(["url":url,"name":home.name],forKey:watchHomeDefaultsKey)}', start)
        # The peer view never gets this app's message handlers or its session cookie store.
        self.assertNotIn('userContentController', start)
        self.assertNotIn('dashboardStoreID', start)
        # A page that can't load shows "Can't reach {name}" with Change still there; home is kept
        # (only a cancelled load, ours or a replaced one, is not a failure).
        navigation = APP.split('final class BloomPeerNavigation:NSObject,WKNavigationDelegate {')[1].split('\n}\n')[0]
        self.assertIn('didFailProvisionalNavigation navigation:WKNavigation!,withError error:Error){failed(webView,error)}', navigation)
        self.assertIn('didFail navigation:WKNavigation!,withError error:Error){failed(webView,error)}', navigation)
        self.assertIn('if (error as NSError).code == NSURLErrorCancelled {return}', navigation)
        self.assertIn('webView.isHidden=true;unreachable.isHidden=false', navigation)
        self.assertNotIn('removeObject', navigation)
        self.assertNotIn('watchHomeDefaultsKey', navigation)
        self.assertIn('content.addSubview(bar);content.addSubview(unreachable);content.addSubview(view)', start)
        restore = APP.split('func restoreWatchHome(){')[1].split('\n    }\n')[0]
        self.assertIn('if !startWatching(url:url,name:name,remember:false) {UserDefaults.standard.removeObject(forKey:watchHomeDefaultsKey)}', restore)
        handle = APP.split('func handleSetup(_ command:BloomSetupCommand){')[1].split('\n    }\n')[0]
        self.assertIn('if command.action=="watch",let url=command.watchURL,let name=command.watchName {watching=startWatching(url:url,name:name,remember:true)}', handle)
        self.assertIn('if command.action=="stop-watching" {stopWatching()}', handle)
        self.assertIn('"watching":watching]', handle)


if __name__ == '__main__':
    unittest.main()
