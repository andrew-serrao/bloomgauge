"""Setup screen → Mac app: Open at Login and the Software Update button (App.swift bloomSetup)."""

from swift_harness import compile_swift
from pathlib import Path
import shutil, subprocess, unittest

SOURCE = Path(__file__).with_name('App.swift').read_text()


def block(name):
    policy = SOURCE.split(f'// BEGIN {name}')[1].split(f'// END {name}.')[0]
    return policy[policy.index('\n') :]


@unittest.skipUnless(shutil.which('swiftc'), 'Swift compiler required')
class SetupBridgePolicyTests(unittest.TestCase):
    def test_commands_are_exact(self):
        harness = """
let id = "3F2504E0-4F89-41D3-9A0C-0305E82C3301"
for action in ["status", "software-update", "move-to-applications", "stop-watching"] {
    let command = BloomSetupCommand(["action": action, "requestId": id])
    precondition(command?.action == action && command?.requestId == id)
}
let finish = BloomSetupCommand(["action": "finish", "requestId": id, "openAtLogin": true, "notifications": false])
precondition(finish?.action == "finish" && finish?.openAtLogin == true && finish?.notifications == false)
let untouched = BloomSetupCommand(["action": "finish", "requestId": id, "openAtLogin": false, "notifications": false])
precondition(untouched?.openAtLogin == false && untouched?.notifications == false)
precondition(BloomSetupCommand(["action": "status", "requestId": id])?.openAtLogin == false)
let watch = BloomSetupCommand(["action": "watch", "requestId": id, "url": "https://studio.test.ts.net:8443", "name": "Studio"])
precondition(watch?.action == "watch" && watch?.watchURL == "https://studio.test.ts.net:8443" && watch?.watchName == "Studio")
precondition(finish?.watchURL == nil && BloomSetupCommand(["action": "status", "requestId": id])?.watchName == nil)
let rejected: [Any] = [
    ["action": "watch", "requestId": id],
    ["action": "watch", "requestId": id, "url": "https://studio.test.ts.net:8443"],
    ["action": "watch", "requestId": id, "url": 1, "name": "Studio"],
    ["action": "watch", "requestId": id, "url": "https://studio.test.ts.net:8443", "name": "Studio", "remember": true],
    ["action": "watch", "requestId": id, "url": String(repeating: "a", count: 221), "name": "Studio"],
    ["action": "stop-watching", "requestId": id, "url": "https://studio.test.ts.net:8443"],
    ["action": "finish", "requestId": id],
    ["action": "finish", "requestId": id, "openAtLogin": true],
    ["action": "finish", "requestId": id, "openAtLogin": 1, "notifications": 0],
    ["action": "finish", "requestId": id, "openAtLogin": "true", "notifications": true],
    ["action": "finish", "requestId": id, "openAtLogin": true, "notifications": true, "unregister": true],
    ["action": "status", "requestId": id, "openAtLogin": true],
    ["action": "move-to-applications", "requestId": id, "destination": "/tmp/x.app"],
    ["action": "status"],
    ["action": "status", "requestId": "not-a-uuid"],
    ["action": "status", "requestId": id, "extra": true],
    ["action": "register", "requestId": id],
    ["action": "unregister", "requestId": id],
    ["action": "open", "requestId": id, "url": "https://evil.test"],
    ["action": 1, "requestId": id],
    "status",
    [id],
]
for body in rejected { precondition(BloomSetupCommand(body) == nil) }
precondition(bloomSoftwareUpdateURL.absoluteString == "x-apple.systempreferences:com.apple.Software-Update-Settings.extension")
precondition(bloomLoginItemState(enabled: true, requiresApproval: false, preview: false) == "on")
precondition(bloomLoginItemState(enabled: false, requiresApproval: true, preview: false) == "approval")
precondition(bloomLoginItemState(enabled: false, requiresApproval: false, preview: false) == "off")
precondition(bloomLoginItemState(enabled: true, requiresApproval: false, preview: true) == "preview")
print("Setup bridge policy passed")
"""
        exe = compile_swift('import Foundation\n' + block('setup bridge policy') + harness)
        result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)


class SetupBridgeSourceTests(unittest.TestCase):
    def test_bridge_accepts_only_the_local_dashboard(self):
        self.assertIn('add(self,name:"bloomSetup")', SOURCE)
        handler = SOURCE.split('if message.name=="bloomSetup" {')[1].split('return\n        }')[0]
        for check in (
            'message.webView === webView',
            'message.frameInfo.isMainFrame',
            'url.host=="127.0.0.1"',
            'url.port==localURL?.port',
            'BloomSetupCommand(message.body)',
        ):
            self.assertIn(check, handler)

    def test_preview_changes_nothing_and_setup_never_turns_login_off(self):
        enable = SOURCE.split('func enableOpenAtLogin(){')[1].split('\n    }\n')[0]
        self.assertIn('guard !setupPreview', enable)
        self.assertIn('SMAppService.mainApp.register()', enable)
        self.assertNotIn('unregister', enable)
        handle = SOURCE.split('func handleSetup(_ command:BloomSetupCommand){')[1].split(
            '\n    }\n'
        )[0]
        self.assertNotIn('unregister', handle)
        self.assertIn('if command.openAtLogin {enableOpenAtLogin()}', handle)
        self.assertIn('if command.notifications {askNotificationPermission()}', handle)
        ask = SOURCE.split('func askNotificationPermission(){')[1].split('\n    }\n')[0]
        self.assertIn('guard !setupPreview', ask)
        self.assertIn('.notDetermined', ask)
        self.assertIn('if !setupPreview {opened=NSWorkspace.shared.open(bloomSoftwareUpdateURL)}', handle)
        # Open at Login first, so BloomGauge opens again after the macOS restart.
        self.assertLess(handle.index('enableOpenAtLogin()'), handle.index('NSWorkspace.shared.open'))


if __name__ == '__main__':
    unittest.main()
