"""Test my Mac in the menu bar (beta 55; Slack, Oct 5: "can the nudge button also have a
shortcut in the taskbar menu dropdown?"): the status menu item, its states, and that it sends
the same one request as Control → Now → Nudge key's button (nudge_key.py, native token)."""

import pathlib
import shutil
import subprocess
import unittest

from swift_harness import compile_swift

NATIVE = pathlib.Path(__file__).resolve().parent
APP = (NATIVE / 'App.swift').read_text()
RELAY = (NATIVE / 'NotificationRelay.swift').read_text()
POLICY = RELAY.split('// BEGIN nudge menu policy')[1].split('// END nudge menu policy.')[0]
POLICY = POLICY[POLICY.index('\n') :]


class NudgeMenuSourceTests(unittest.TestCase):
    def test_the_status_menu_item_and_its_states(self):
        self.assertIn(
            'testMyMacItem=statusMenu.addItem(withTitle:bloomTestMyMacTitle,action:#selector(testMyMac),keyEquivalent:"")',
            APP,
        )
        # Hidden until the collector says this is the Mac's own app; never in the setup preview.
        self.assertIn('for item in [testMyMacItem,testMyMacNoteItem,testMyMacSeparator] {item?.isHidden=true}', APP)
        self.assertIn('statusMenu.delegate=self', APP)
        # The status menu is popped up under the flower, never kept on the status item (1.62, the panel).
        self.assertIn('if menu === statusMenu {refreshTestMyMac()}', APP)
        # The View menu carries the shortcut (⌘T): a status menu's key equivalent never fires.
        self.assertIn(
            'view.addItem(withTitle:bloomTestMyMacTitle,action:#selector(testMyMac),keyEquivalent:"t")', APP
        )
        self.assertEqual(RELAY.count('let bloomTestMyMacTitle="Test my Mac"'), 1)
        self.assertEqual(RELAY.count('let bloomTestMyMacSetupTitle="Set up Test my Mac…"'), 1)
        self.assertEqual(RELAY.count('let bloomTestMyMacTestingTitle="Testing…"'), 1)

    def test_the_same_request_as_the_dashboard_s_button_and_no_timer_of_its_own(self):
        action = APP.split('@objc func testMyMac(){')[1].split('\n    }\n')[0]
        self.assertIn(
            'nativeRequest("/api/nudge-key",action:"nudge-key",body:["action":"test","requestId":id,"confirmed":true],limit:4096)',
            action,
        )
        # Without a key the dashboard opens at the nudge key section instead.
        self.assertIn('case .setup: openScreen("now",section:"nudge-key");return', action)
        self.assertIn('case .testing: return', action)
        # Not asked yet (⌘T right after launch, adversary Oct 6): ask the collector first, then
        # act on its answer (test with a key, the section without one, nothing if unavailable),
        # never the section by default.
        hidden = action.split('case .hidden:')[1].split('case .setup:')[0]
        self.assertIn('refreshTestMyMac{[weak self] state in', hidden)
        self.assertIn('guard let self=self,let state=state,state != .hidden else{return}', hidden)
        self.assertIn('self.testMyMac()', hidden)
        self.assertNotIn('openScreen', hidden)
        # The state is asked for once at startup (with the notification relay) as well.
        relay = APP.split('func startNotificationRelay(){')[1].split('\n    }\n')[0]
        self.assertIn('refreshTestMyMac()', relay)
        # The items are usable only once the collector has answered, and not mid-test.
        self.assertIn(
            'if item.action == #selector(testMyMac) {return !setupPreview && (nudgeMenu == .ready || nudgeMenu == .setup)}',
            APP,
        )
        # Polls only while its own test is on its way; the result goes to the note line and one
        # notification, in the collector's words. No repeating timer anywhere in this feature.
        watch = APP.split('func watchTestMyMac(')[1].split('\n    }\n')[0]
        self.assertIn('Timer.scheduledTimer(withTimeInterval:3,repeats:false)', watch)
        self.assertIn('notifyTestMyMac(title:done.label,text:done.text)', watch)
        self.assertNotIn('repeats:true', APP.split('func menuWillOpen(')[1].split('func bloomClockTime(')[0])
        self.assertIn('parts.fragment=section', RELAY)

    def test_the_route_takes_the_app_s_token_only_on_this_path(self):
        python = (NATIVE / 'nudge_key.py').read_text()
        self.assertIn("if handler.remote_view or urlsplit(handler.path).path != PATH:", python)
        self.assertIn('if not handler.session_ok() and not native_ok(handler):', python)
        self.assertIn('or not (handler.session_ok() or native)', python)
        collector = (NATIVE / 'collector.py').read_text()
        self.assertIn('if not self.session_ok() and not nudge_key.native_ok(self):', collector)


@unittest.skipUnless(shutil.which('swiftc'), 'Swift compiler required')
class NudgeMenuPolicyTests(unittest.TestCase):
    def test_states_titles_and_the_result_line(self):
        harness = """
func check(_ ok:Bool,_ what:String){if !ok {print("FAIL: "+what);exit(1)}}
let clock:(Double)->String={_ in "9:41 AM"}
check(bloomNudgeMenuState(nil)==nil,"no reply keeps the last state")
check(bloomNudgeMenuState(["saved":true])==nil,"a reply without available is not one")
check(bloomNudgeMenuState(["available":false,"saved":NSNull()])==BloomNudgeMenu.hidden,"unavailable hides")
check(bloomNudgeMenuState(["available":true,"saved":false])==BloomNudgeMenu.setup,"no key: set up")
check(bloomNudgeMenuState(["available":true,"saved":NSNull()])==BloomNudgeMenu.setup,"unknown key: set up")
check(bloomNudgeMenuState(["available":true,"saved":true])==BloomNudgeMenu.ready,"key: ready")
check(bloomNudgeMenuState(["available":true,"saved":true,"test":["state":"sending","at":1.0,"model":"m"]])==BloomNudgeMenu.testing,"sending: testing")
check(bloomNudgeMenuTitle(.ready)=="Test my Mac","ready title")
check(bloomNudgeMenuTitle(.setup)=="Set up Test my Mac…","setup title")
check(bloomNudgeMenuTitle(.testing)=="Testing…","testing title")
let done:[String:Any]=["available":true,"saved":true,"test":["state":"done","at":1790000000,"model":"m","result":"worked","label":"Worked","text":"Darkbloom sent the test request to this Mac, and it answered."]]
check(bloomNudgeResultLine(done,clock:clock)=="Worked · 9:41 AM · Darkbloom sent the test request to this Mac, and it answered.","the line as testLine words it")
check(bloomNudgeDone(done)?.label=="Worked","done label")
check(bloomNudgeResultLine(["available":true,"saved":true,"test":["state":"sending","at":1.0,"model":"m"]],clock:clock)==bloomNudgeSendingLine,"sending line")
check(bloomNudgeResultLine(["available":true,"saved":true,"test":NSNull()],clock:clock)==nil,"no test: no line")
check(bloomNudgeDone(["test":["state":"done","at":1.0,"label":"","text":"x"]])==nil,"an empty label is not a result")
check(bloomNudgeDone(["test":["state":"done","at":1.0,"label":"L","text":String(repeating:"x",count:401)]])==nil,"an overlong text is not a result")
print("Nudge menu policy passed")
"""
        exe = compile_swift('import Foundation\n' + POLICY + harness)
        result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn('Nudge menu policy passed', result.stdout)


if __name__ == '__main__':
    unittest.main()
