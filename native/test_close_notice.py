"""Closing the window only hides it: the first close says once that BloomGauge keeps running (Slack, Oct 1).

A Mac notification when its banners show, else a note under the flower icon in the menu bar.
"""

from swift_harness import compile_swift
from pathlib import Path
import shutil, subprocess, unittest

SOURCE = Path(__file__).with_name('App.swift').read_text()


@unittest.skipUnless(shutil.which('swiftc'), 'Swift compiler required')
class CloseNoticePolicyTests(unittest.TestCase):
    def test_once_as_a_notification_or_at_the_leaf_never_in_preview(self):
        policy = SOURCE.split('// BEGIN close notice policy')[1].split('// END close notice policy.')[0]
        policy = policy[policy.index('\n') :]
        harness = """
precondition(bloomCloseNotice(shown:false,preview:false,banners:true) == .notification)
// Notifications off, quiet, or not yet allowed: the note under the menu bar icon instead.
precondition(bloomCloseNotice(shown:false,preview:false,banners:false) == .menuBar)
for banners in [true, false] {
    precondition(bloomCloseNotice(shown:true,preview:false,banners:banners) == nil)
    precondition(bloomCloseNotice(shown:false,preview:true,banners:banners) == nil)
}
precondition(bloomCloseNoticeTitle == "BloomGauge is still running")
precondition(bloomCloseNoticeText == "Your Mac keeps earning, and BloomGauge keeps recording. Open it again from the flower icon in the menu bar.")
precondition(closeNoticeDefaultsKey == "BloomCloseNoticeShown")
print("Close notice policy passed")
"""
        exe = compile_swift('import Foundation\n' + policy + harness)
        result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Close notice policy passed', result.stdout)


class CloseNoticeSourceTests(unittest.TestCase):
    def test_the_first_close_posts_it_once(self):
        self.assertIn(
            'if sender === window{sender.orderOut(nil);syncDockIcon();noticeFirstClose();return false}', SOURCE
        )
        notice = SOURCE.split('func noticeFirstClose(){')[1].split('\n    }\n')[0]
        for check in (
            'guard !setupPreview,!UserDefaults.standard.bool(forKey:closeNoticeDefaultsKey)',
            'getNotificationSettings',
            'settings.authorizationStatus == .authorized && settings.alertStyle != .none',
            'bloomCloseNotice(',
            'content.title=bloomCloseNoticeTitle;content.body=bloomCloseNoticeText',
            'identifier:"bloom-close-notice"',
            'guard self.showCloseNoticeAtLeaf() else{return}',
            'UserDefaults.standard.set(true,forKey:closeNoticeDefaultsKey)',
        ):
            self.assertIn(check, notice)
        leaf = SOURCE.split('func showCloseNoticeAtLeaf()->Bool{')[1].split('\n    }\n')[0]
        for check in (
            'guard let button=statusItem?.button,button.window != nil else{return false}',
            'NSTextField(labelWithString:bloomCloseNoticeTitle)',
            'NSTextField(wrappingLabelWithString:bloomCloseNoticeText)',
            'popover.behavior = .transient',
            'popover.show(relativeTo:button.bounds,of:button,preferredEdge:.minY)',
            'asyncAfter(deadline:.now()+8)',
        ):
            self.assertIn(check, leaf)
        # The app keeps running after its last window closes; the menu bar icon's menu says so too.
        # The icon is the Bloom Dial mark (logo option A, Oct 1), drawn by BloomMark.swift.
        self.assertIn('applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication)->Bool{false}', SOURCE)
        self.assertIn('statusItem?.button?.image=bloomMenuBarImage()', SOURCE)
        self.assertNotIn('systemSymbolName:"leaf"', SOURCE)


if __name__ == '__main__':
    unittest.main()
