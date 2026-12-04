"""BloomGauge's own Quit items ask first (JMe, Oct 26: quit it without realizing, and $6 of a $8.07 day was never recorded).

Only the app menu's Quit (⌘Q) and the menu bar menu's Quit ask. A quit that arrives as an Apple event
(Sparkle's update, a restart or logout, the Dock, a script) never reaches the dialog: it would hang
waiting for a click nobody sees.
"""

from swift_harness import compile_swift
from pathlib import Path
import shutil, subprocess, unittest

SOURCE = Path(__file__).with_name('App.swift').read_text()


def function_body(name, nxt):
    """The source between `name` and the next declaration `nxt`."""
    return SOURCE.split(name)[1].split(nxt)[0]


@unittest.skipUnless(shutil.which('swiftc'), 'Swift compiler required')
class QuitConfirmationPolicyTests(unittest.TestCase):
    def test_asks_only_when_something_is_being_recorded_and_nothing_else_is_in_the_way(self):
        policy = SOURCE.split('// BEGIN quit confirmation policy')[1].split('// END quit confirmation policy.')[0]
        policy = policy[policy.index('\n') :]
        harness = """
precondition(bloomQuitAsks(preview:false,collectorRunning:true,quitUnderway:false,sheetOpen:false))
// The setup preview, a local service that is already down, a quit under way, another sheet
// (a second Cmd-Q goes straight through): no dialog.
precondition(!bloomQuitAsks(preview:true,collectorRunning:true,quitUnderway:false,sheetOpen:false))
precondition(!bloomQuitAsks(preview:false,collectorRunning:false,quitUnderway:false,sheetOpen:false))
precondition(!bloomQuitAsks(preview:false,collectorRunning:true,quitUnderway:true,sheetOpen:false))
precondition(!bloomQuitAsks(preview:false,collectorRunning:true,quitUnderway:false,sheetOpen:true))
precondition(bloomQuitAskTitle == "Quit BloomGauge?")
precondition(bloomQuitAskText == "Your Mac keeps earning, but BloomGauge stops recording until you open it again.")
precondition(bloomQuitAskKeep == "Keep running")
precondition(bloomQuitAskQuit == "Quit")
print("Quit confirmation policy passed")
"""
        exe = compile_swift('import Foundation\n' + policy + harness)
        result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Quit confirmation policy passed', result.stdout)


class QuitConfirmationSourceTests(unittest.TestCase):
    def test_both_quit_items_ask_first(self):
        self.assertIn(
            'appMenu.addItem(withTitle: "Quit BloomGauge", action: #selector(confirmQuit(_:)), keyEquivalent: "q")',
            SOURCE,
        )
        self.assertIn(
            'statusMenu.addItem(withTitle:"Quit BloomGauge",action:#selector(confirmQuit(_:)),keyEquivalent:"")',
            SOURCE,
        )
        # Nothing else in the app menus quits straight away.
        self.assertNotIn('action: #selector(NSApplication.terminate(_:))', SOURCE)
        self.assertNotIn('action:#selector(NSApplication.terminate(_:))', SOURCE)

    def test_the_dialog_is_a_sheet_and_quit_goes_through_a_run_loop_timer(self):
        action = function_body('@objc func confirmQuit(_ sender:Any?){', '\n    }\n')
        for check in (
            'guard bloomQuitAsks(preview:setupPreview,collectorRunning:collector?.isRunning == true,',
            'quitUnderway:quitting || pendingTermination,sheetOpen:window.attachedSheet != nil) else{NSApp.terminate(sender);return}',
            'showDashboard()',
            'alert.messageText=bloomQuitAskTitle;alert.informativeText=bloomQuitAskText',
            # The safe choice is the first (Return) button.
            'alert.addButton(withTitle:bloomQuitAskKeep);alert.addButton(withTitle:bloomQuitAskQuit)',
            'alert.beginSheetModal(for:window){response in',
            'guard response == .alertSecondButtonReturn else{return}',
            '_ = Timer.scheduledTimer(withTimeInterval:0.5,repeats:false){_ in NSApp.terminate(nil)}',
        ):
            self.assertIn(check, action)
        # Never from a main-queue block (a chosen Quit hangs there), and no app-modal loop: the
        # timers (notifications, update checks) keep running while the question waits.
        self.assertNotIn('DispatchQueue.main', action)
        self.assertNotIn('runModal', action)

    def test_other_quits_are_never_asked(self):
        # An update, a restart, logout, the Dock and scripts quit through applicationShouldTerminate.
        should = function_body('func applicationShouldTerminate(_ sender:NSApplication)->NSApplication.TerminateReply {', '\n    func beginCollectorTermination')
        # (Its own "Update postponed" sheet is the installer's, not a question about quitting.)
        self.assertNotIn('confirmQuit', should)
        self.assertNotIn('bloomQuitAsk', should)
        # The programmatic quits (Restart, Move and reopen) call terminate themselves.
        self.assertNotIn('confirmQuit', SOURCE.split('func relaunchBloomGauge')[1].split('\n    }\n')[0])


if __name__ == '__main__':
    unittest.main()
